"""Overlapped client of the two-channel KMDF Audio Sink profile."""

import asyncio
import ctypes as c
import uuid
from ctypes import wintypes as w

GUID = uuid.UUID("f71e4674-837e-440c-8678-7771ab1787b3")
PEER, PING, OPEN, SEND, RECV, CLOSE = range(6)
LIMIT = 2048
MAX_ECHO = 44


def devices():
    """Only active interfaces published by our own profile driver."""
    cm = c.WinDLL("cfgmgr32")
    guid = c.create_string_buffer(GUID.bytes_le)
    n = w.ULONG()
    for _ in range(4):
        rc = cm.CM_Get_Device_Interface_List_SizeW(c.byref(n), guid, None, 0)
        if rc:
            raise OSError(f"CM interface count: {rc:#x}")
        buf = c.create_unicode_buffer(n.value)
        rc = cm.CM_Get_Device_Interface_ListW(guid, None, buf, n.value, 0)
        if rc == 0:
            return [s for s in buf[:].split("\0") if s]
        if rc != 0x1A:  # CR_BUFFER_SMALL on hot-plug
            raise OSError(f"CM interface list: {rc:#x}")
    raise OSError("Bluetooth device list changed during enumeration")


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", c.c_uint64),
        ("event", w.HANDLE),
    ]


def function(name, result, *params):
    f = getattr(c.WinDLL("kernel32", use_last_error=True), name)
    f.argtypes, f.restype = params, result
    return f


create = function(
    "CreateFileW",
    w.HANDLE,
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    c.c_void_p,
    w.DWORD,
    w.DWORD,
    w.HANDLE,
)
event = function("CreateEventW", w.HANDLE, c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR)
close = function("CloseHandle", w.BOOL, w.HANDLE)
ctl = function(
    "DeviceIoControl",
    w.BOOL,
    w.HANDLE,
    w.DWORD,
    c.c_void_p,
    w.DWORD,
    c.c_void_p,
    w.DWORD,
    c.POINTER(w.DWORD),
    c.POINTER(Overlapped),
)
result = function(
    "GetOverlappedResult",
    w.BOOL,
    w.HANDLE,
    c.POINTER(Overlapped),
    c.POINTER(w.DWORD),
    w.BOOL,
)


def ioctl(handle, op, data, capacity):
    # Keep both buffers and event alive until GetOverlappedResult completes.
    ov = Overlapped()
    ov.event = event(None, True, False, None)
    if not ov.event:
        raise c.WinError(c.get_last_error())
    try:
        out = c.create_string_buffer(capacity) if capacity else None
        used = w.DWORD()
        code = (0x22 << 16) | (3 << 14) | ((0x800 + op) << 2)
        if not ctl(
            handle, code, data, len(data), out, capacity, c.byref(used), c.byref(ov)
        ):
            error = c.get_last_error()
            if error != 997:
                raise c.WinError(error)
            if not result(handle, c.byref(ov), c.byref(used), True):
                raise c.WinError(c.get_last_error())
        if used.value > capacity:
            raise OSError("Invalid KMDF response size")
        return out.raw[: used.value] if out else b""
    finally:
        close(ov.event)


class Radio:
    def __init__(self, path):
        self.path = path
        self.handle = None
        self.slots = set()

    async def __aenter__(self):
        h = create(self.path, 0xC0000000, 0, None, 3, 0x40000000, None)
        if h == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        self.handle = h
        try:
            raw = await self.call(PEER, b"", 8)
            if len(raw) != 8 or not 0 < int.from_bytes(raw, "little") < 1 << 48:
                raise OSError("Invalid Bluetooth peer")
            self.peer = raw[:6][::-1].hex(":").upper()
            return self
        except BaseException:
            close(h)
            self.handle = None
            raise

    async def __aexit__(self, *exc):
        if self.handle is not None:
            close(
                self.handle
            )  # EvtFileCleanup releases even a partially opened channel.
            self.handle = None
            self.slots.clear()

    async def call(self, op, data, capacity):
        if self.handle is None:
            raise ConnectionError("Radio closed")
        task = asyncio.create_task(
            asyncio.to_thread(ioctl, self.handle, op, data, capacity)
        )
        try:
            # wait leaves the worker running on cancellation. Collect its
            # result ourselves, including an idle read racing shutdown.
            await asyncio.wait((task,))
            return task.result()
        except asyncio.CancelledError:
            # A cancelled asyncio await must not release an in-flight WDM buffer.
            await asyncio.gather(task, return_exceptions=True)
            raise

    async def echo(self, data):
        if not 0 < len(data) <= MAX_ECHO:
            raise ValueError("Hiecho request must fit BthPort ping")
        return await self.call(PING, data, MAX_ECHO)

    async def open(self, psm):
        if psm != 25 or len(self.slots) >= 2:
            raise ValueError("Only two AVDTP channels permitted")
        slot = bytes([0 if b"\0" not in self.slots else 1])
        self.slots.add(slot)
        try:
            raw = await self.call(OPEN, slot, 2)
            mtu = int.from_bytes(raw, "little")
            if len(raw) != 2 or not 48 <= mtu <= LIMIT:
                raise OSError("Invalid AVDTP MTU")
            return Channel(self, slot, mtu)
        except BaseException:
            self.slots.discard(slot)
            raise


class Channel:
    def __init__(self, radio, slot, mtu):
        self.radio = radio
        self.slot = slot
        self.peer_mtu = mtu
        self.closed = False

    async def recv(self):
        while not self.closed:
            try:
                data = await self.radio.call(RECV, self.slot, LIMIT)
            except OSError as error:
                if getattr(error, "winerror", None) in (121, 258, 1460):
                    # BthPort can report an idle read immediately.
                    await asyncio.sleep(0.01)
                    continue
                raise
            if not data:
                raise ConnectionError("AVDTP channel disconnected")
            return data
        raise ConnectionError("AVDTP channel closed")

    async def send(self, packet):
        if self.closed:
            raise ConnectionError("AVDTP channel closed")
        if not 0 < len(packet) <= self.peer_mtu:
            raise ValueError("Invalid L2CAP SDU length")
        await self.radio.call(SEND, self.slot + packet, 0)

    async def close(self):
        if not self.closed:
            self.closed = True
            await self.radio.call(CLOSE, self.slot, 0)
            self.radio.slots.discard(self.slot)
