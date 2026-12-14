"""Windows Bluetooth namespace support. No driver installation is needed here."""

import ctypes as C
from contextlib import contextmanager
from uuid import UUID

DWORD = C.c_uint32
PTR = C.c_void_p
WS = C.WinDLL("ws2_32")
NS_BTH = 16
LUP_RETURN_BLOB = 0x0200
LUP_FLUSHCACHE = 0x1000
REGISTER = 0
DELETE = 2

# The handle is assigned by Windows. No protocol descriptor: Hiecho uses
# L2CAP signaling, never an RFCOMM port or an independently registered PSM.
RECORD = bytes.fromhex(
    "35 15 09 0001 35 03 19 FE35 09 0005 35 03 19 1002 09 FFFF 08 01"
)


class _Blob(C.Structure):
    _fields_ = [("size", DWORD), ("data", PTR)]


class _Query(C.Structure):
    _fields_ = [
        ("size", DWORD),
        ("name", PTR),
        ("service", PTR),
        ("version", PTR),
        ("comment", PTR),
        ("namespace", DWORD),
        ("provider", PTR),
        ("context", C.c_wchar_p),
        ("protocol_count", DWORD),
        ("protocols", PTR),
        ("query", PTR),
        ("address_count", DWORD),
        ("addresses", PTR),
        ("flags", DWORD),
        ("blob", C.POINTER(_Blob)),
    ]


class _Service(C.Structure):
    # BTH_SET_SERVICE from ws2bth.h has one-byte alignment.
    _pack_ = 1
    _fields_ = [
        ("version", C.POINTER(DWORD)),
        ("handle", C.POINTER(PTR)),
        ("cod", DWORD),
        ("reserved", DWORD * 5),
        ("length", DWORD),
        ("record", C.c_ubyte * len(RECORD)),
    ]


class _Radio(C.Structure):
    _fields_ = [
        ("size", DWORD),
        ("address", C.c_uint64),
        ("name", C.c_wchar * 248),
        ("cod", DWORD),
        ("subversion", C.c_uint16),
        ("vendor", C.c_uint16),
    ]


def _check(status):
    if status:
        raise C.WinError(WS.WSAGetLastError())


@contextmanager
def _winsock():
    # Balance startup/cleanup independently of Python's socket module.
    rc = WS.WSAStartup(0x0202, C.create_string_buffer(512))
    if rc:
        raise C.WinError(rc)
    try:
        yield
    finally:
        WS.WSACleanup()


@contextmanager
def advertise():
    """Publish a process-scoped FE35 SDP record until the session ends."""
    version, handle = DWORD(1), PTR()
    service = _Service(
        version=C.pointer(version), handle=C.pointer(handle), length=len(RECORD)
    )
    service.record[:] = RECORD
    blob = _Blob(C.sizeof(service), C.addressof(service))
    query = _Query(size=C.sizeof(_Query), namespace=NS_BTH, blob=C.pointer(blob))
    with _winsock():
        _check(WS.WSASetServiceW(C.byref(query), REGISTER, 0))
        try:
            yield
        finally:
            _check(WS.WSASetServiceW(C.byref(query), DELETE, 0))


def local_address():
    """Address of the Windows radio for a local SDP query."""
    bt = C.WinDLL("bthprops.cpl", use_last_error=True)
    bt.BluetoothFindFirstRadio.restype = PTR
    radio = PTR()
    find = bt.BluetoothFindFirstRadio(C.byref(DWORD(4)), C.byref(radio))
    if not find:
        raise C.WinError(C.get_last_error())
    try:
        info = _Radio(size=C.sizeof(_Radio))
        rc = bt.BluetoothGetRadioInfo(radio, C.byref(info))
        if rc:
            raise C.WinError(rc)
        return info.address
    finally:
        C.windll.kernel32.CloseHandle(radio)
        bt.BluetoothFindRadioClose(PTR(find))


def lookup(address, service):
    """Perform a live SDP lookup of a 16-bit Bluetooth service UUID."""
    if not 0 <= address < 2**48 or not 0 <= service <= 0xFFFF:
        raise ValueError("Invalid Bluetooth address or service UUID")
    identity = UUID(f"0000{service:04x}-0000-1000-8000-00805f9b34fb")
    guid = C.create_string_buffer(identity.bytes_le)
    context = "(" + ":".join(f"{v:02X}" for v in address.to_bytes(6, "big")) + ")"
    query = _Query(
        size=C.sizeof(_Query),
        namespace=NS_BTH,
        service=C.addressof(guid),
        context=context,
    )
    search = PTR()
    records = []
    with _winsock():
        _check(
            WS.WSALookupServiceBeginW(
                C.byref(query), LUP_RETURN_BLOB | LUP_FLUSHCACHE, C.byref(search)
            )
        )
        try:
            buffer = C.create_string_buffer(65536)
            while True:
                size = DWORD(C.sizeof(buffer))
                if WS.WSALookupServiceNextW(
                    search, LUP_RETURN_BLOB, C.byref(size), buffer
                ):
                    err = WS.WSAGetLastError()
                    if err in (10102, 10110):  # WSAENOMORE, WSA_E_NO_MORE
                        break
                    if err == 10014 and C.sizeof(buffer) < size.value <= 1024 * 1024:
                        buffer = C.create_string_buffer(size.value)
                        continue
                    raise C.WinError(err)
                result = _Query.from_buffer(buffer)
                if result.blob:
                    blob = result.blob.contents
                    records.append(C.string_at(blob.data, blob.size))
        finally:
            WS.WSALookupServiceEnd(search)
    return records
