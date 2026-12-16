"""One ephemeral, loopback-only USB/IP 1.1.1 export per virtual device.

Wire format: https://docs.kernel.org/usb/usbip_protocol.html
Windows ISO layout: usbip-win2 v.0.9.8.1 drivers/ude/device_ioctl.cpp (repack,
prepare_wsk_buf) and drivers/ude/wsk_receive.cpp (fill_isoc_data).
"""

import asyncio
import logging
import re
import socket
import struct
from dataclasses import dataclass

VERSION = 0x0111
IMPORT, DEVLIST = 3, 5
SUBMIT, UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4
OP = struct.Struct("!HHI")
RECORD = struct.Struct("!256s32sIIIHHH6B")
COMMAND = struct.Struct("!6I4i8s")
REPLY = struct.Struct("!II12x5i8x")
ISO = struct.Struct("!IIIi")
MAX_PENDING = 128
MAX_TRANSFER = 65536
MAX_PACKETS = 1024
LOG = logging.getLogger(__name__)


class Stall(Exception):
    """A device callback can reject an unsupported request with a USB stall."""


@dataclass
class IsoPackets:
    """IN packet boundaries from a physical USB pipe. None means a lost packet."""

    packets: tuple[bytes | None, ...]


class Device:
    """Implement transfer and delegate standard control requests to this class."""

    def __init__(self, device: bytes, config: bytes, strings, *, speed=2):
        # Physical isochronous pipes need multiple URBs scheduled in advance.
        # A software-clocked endpoint instead handles a single URB at a time.
        self.pipeline = {}
        if len(device) != 18 or device[:2] != b"\x12\x01" or device[17] != 1:
            raise ValueError("Expected a single-configuration USB device")
        self.device = device
        self.speed = speed
        self._descriptors = {0x100: device, 0x300: b"\x04\x03\x09\x04"}
        for i, text in enumerate(strings, 1):
            raw = text.encode("utf-16-le")
            self._descriptors[0x300 + i] = bytes([len(raw) + 2, 3]) + raw
        self._configure(config)

    def _configure(self, config):
        """Resolve available alternate settings before exporting the device."""
        if (
            len(config) < 9
            or config[:2] != b"\x09\x02"
            or int.from_bytes(config[2:4], "little") != len(config)
        ):
            raise ValueError("Invalid configuration descriptor")
        self.config = config
        self._configuration = config[5]
        self._alts = set()
        self._selected = {}
        self._interfaces = bytearray()
        pos = 9
        while pos < len(config):
            size = config[pos]
            if size < 2 or pos + size > len(config):
                raise ValueError("Malformed USB descriptor")
            if config[pos + 1] == 4:
                if size < 9:
                    raise ValueError("Truncated interface descriptor")
                number, alt = config[pos + 2 : pos + 4]
                self._alts.add((number, alt))
                if alt == 0:
                    self._interfaces.extend(config[pos + 5 : pos + 8] + b"\0")
            pos += size
        if len(self._interfaces) != 4 * config[4]:
            raise ValueError("Unexpected interface count")
        self._descriptors[0x200] = config

    def record(self, busid, bus, dev):
        vendor, product, release = struct.unpack_from("<HHH", self.device, 8)
        return RECORD.pack(
            b"/local/winclip/" + busid,
            busid,
            bus,
            dev,
            self.speed,
            vendor,
            product,
            release,
            *self.device[4:7],
            self.config[5],
            1,
            self.config[4],
        )

    async def control(self, setup: bytes, data: bytes) -> bytes:
        """Setup is the eight USB little-endian bytes. Return b'' for OUT."""
        kind, request, value, index, length = struct.unpack("<BBHHH", setup)
        match (kind, request):
            case (0x80, 6) if value in self._descriptors:
                return self._descriptors[value][:length]
            case (0x80 | 0x81 | 0x82, 0):  # GET_STATUS
                return b"\0\0"[:length]
            case (0x80, 8):
                return bytes([self._configuration])[:length]
            case (0x81, 10) if (index, 0) in self._alts:
                return bytes([self._selected.get(index, 0)])[:length]
            case (0, 9) if value in (0, self.config[5]):
                self._configuration = value
                self._selected.clear()
            case (1, 11) if (index, value) in self._alts:
                self._selected[index] = value
            case (0, 5) | (2, 1):  # SET_ADDRESS, clear endpoint halt
                pass
            case _:
                raise Stall
        return b""

    async def transfer(
        self, endpoint: int, length: int, data: bytes, iso: tuple[int, ...]
    ) -> bytes | IsoPackets:
        """The endpoint includes its direction bit. ISO data is compact.

        Return b'' to acknowledge OUT, up to length bytes on IN, or individual
        ISO IN packets. Cancellation means unlink or disconnect.
        """
        raise Stall


@dataclass
class _Transfer:
    seq: int
    incoming: bool
    ep: int
    length: int
    frame: int
    setup: bytes
    data: bytes
    packets: list[tuple[int, int]]

    @classmethod
    async def read(cls, reader, header):
        _, seq, _, direction, ep, _, length, frame, count, _, setup = header
        # usbip-win2 sends -1 for non-isochronous transfers.
        if not (
            0 <= length <= MAX_TRANSFER
            and -1 <= count <= MAX_PACKETS
            and direction <= 1
            and ep <= 15
            and (ep or count <= 0)
        ):
            raise ValueError("Invalid USB/IP transfer")
        data = b"" if direction else await reader.readexactly(length)
        packets = []
        if count > 0:
            desc = await reader.readexactly(count * ISO.size)
            end = 0
            for offset, size, _, _ in ISO.iter_unpack(desc):
                if offset < end or offset + size > length:
                    raise ValueError("Invalid ISO packet range")
                end = offset + size
                packets.append((offset, size))
            if not direction:
                data = b"".join(data[pos : pos + n] for pos, n in packets)
            length = sum(n for _, n in packets)
        return cls(seq, bool(direction), ep, length, frame, setup, data, packets)

    @property
    def endpoint(self):
        # The default control pipe is bidirectional and must stay serialized.
        return self.ep | (0x80 if self.ep and self.incoming else 0)

    async def execute(self, device):
        status = 0
        frames = None
        try:
            if self.ep:
                sizes = tuple(n for _, n in self.packets)
                result = await device.transfer(
                    self.endpoint, self.length, self.data, sizes
                )
            else:
                result = await device.control(self.setup, self.data)
            if isinstance(result, IsoPackets):
                frames = result.packets
                if (
                    not self.incoming
                    or not self.packets
                    or len(frames) != len(self.packets)
                    or any(
                        buf and len(buf) > n
                        for buf, (_, n) in zip(frames, self.packets, strict=True)
                    )
                ):
                    raise Stall
                payload = b"".join(buf or b"" for buf in frames)
            else:
                payload = result[: self.length] if self.incoming else b""
            actual = len(payload) if self.incoming else self.length
        except Stall:
            status, actual, payload, frames = -32, 0, b"", None
        # OUT replies carry descriptors only. IN payloads precede descriptors,
        # without the gaps of the client's original transfer buffer.
        count = len(self.packets)
        reply = bytearray(
            REPLY.pack(
                RET_SUBMIT,
                self.seq,
                status,
                actual,
                self.frame if count else 0,
                count,
                count if status else (frames.count(None) if frames else 0),
            )
        )
        reply.extend(payload)
        for i, (offset, size) in enumerate(self.packets):
            used = len(frames[i] or b"") if frames else min(actual, size)
            packet_status = -84 if frames and frames[i] is None else status
            reply.extend(ISO.pack(offset, size, used, packet_status))
            actual -= used
        return reply


class _Connection:
    # The Windows USB/IP client detaches by resetting TCP. Python 3.14's
    # Proactor stream transport can throw WSAECONNRESET from shutdown() and
    # leave Server.wait_closed() blocked forever. Own these sockets directly.
    def __init__(self, sock):
        self.sock = sock
        self.loop = asyncio.get_running_loop()
        self.buffer = bytearray()
        self.writing = asyncio.Lock()

    async def readexactly(self, length):
        while len(self.buffer) < length:
            data = await self.loop.sock_recv(self.sock, 65536)
            if not data:
                raise ConnectionError("USB/IP detached")
            self.buffer.extend(data)
        data = bytes(self.buffer[:length])
        del self.buffer[:length]
        return data

    async def send(self, data):
        async with asyncio.timeout(5):
            await self.loop.sock_sendall(self.sock, data)


async def _serve(device, peer, devid):
    pending = {}
    locks = {}

    async def submit(urb):
        if urb.endpoint not in locks:
            locks[urb.endpoint] = asyncio.Semaphore(
                device.pipeline.get(urb.endpoint, 1)
            )
        async with locks[urb.endpoint]:
            result = await urb.execute(device)
            # Commit the reply under the send lock so UNLINK can never
            # interrupt a partial write, or suppress a committed completion.
            async with peer.writing:
                if pending.get(urb.seq) is asyncio.current_task():
                    del pending[urb.seq]
                    await peer.send(result)

    async with asyncio.TaskGroup() as group:
        try:
            while True:
                header = COMMAND.unpack(await peer.readexactly(COMMAND.size))
                cmd, seq, target, _, _, unlink = header[:6]
                if target != devid or seq in pending:
                    raise ValueError("Unexpected device or duplicate sequence")
                if cmd == UNLINK:
                    task = pending.pop(unlink, None)
                    if task:
                        task.cancel()
                    async with peer.writing:
                        await peer.send(
                            REPLY.pack(RET_UNLINK, seq, -104 if task else 0, 0, 0, 0, 0)
                        )
                elif cmd == SUBMIT and len(pending) < MAX_PENDING:
                    urb = await _Transfer.read(peer, header)
                    pending[seq] = group.create_task(submit(urb))
                else:
                    raise ValueError("Unknown command or full request queue")
        except ConnectionError:
            pass
        finally:
            for task in pending.values():
                task.cancel()


class Server:
    """One successful import closes the listener. Use a fresh instance to reconnect."""

    def __init__(self, device: Device, busid="1-1", *, advertise=True):
        if not re.fullmatch(r"[1-9][0-9]{0,4}-[1-9][0-9]{0,8}", busid):
            raise ValueError("Expected a numeric bus-device ID")
        bus, dev = map(int, busid.split("-"))
        if bus > 65535:
            raise ValueError("USB/IP device ID out of range")
        # The opaque export name can have a long random suffix. Its address
        # on this single-device virtual USB bus still fits in seven bits.
        dev = (dev - 1) % 127 + 1
        self._devid = (bus << 16) | dev
        self._record = device.record(busid.encode("ascii"), bus, dev)
        self.device = device
        self.advertise = advertise
        self.busid = busid
        self.port = 0
        self.attached = asyncio.Event()
        self.closed = asyncio.Event()
        self._listener = None
        self._accepting = None
        self._clients = {}

    async def start(self):
        if self._listener or self.closed.is_set():
            raise RuntimeError("Cannot reuse a USB/IP export")
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._listener.setblocking(False)
            self._listener.bind(("127.0.0.1", 0))
            self._listener.listen(4)
            self.port = self._listener.getsockname()[1]
            self._accepting = asyncio.create_task(self._accept())
        except Exception:
            self._listener.close()
            raise
        return self.port

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *_):
        await self.close()

    def _release(self, task):
        self._clients.pop(task).close()

    async def _accept(self):
        loop = asyncio.get_running_loop()
        while True:
            sock, address = await loop.sock_accept(self._listener)
            if address[0] != "127.0.0.1" or len(self._clients) >= 4:
                sock.close()
                continue
            sock.setblocking(False)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            task = asyncio.create_task(self._client(_Connection(sock)))
            self._clients[task] = sock
            task.add_done_callback(self._release)

    def _stop_accepting(self):
        self._accepting.cancel()
        self._listener.close()

    async def _client(self, peer):
        owner = False
        try:
            async with asyncio.timeout(5):
                version, opcode, status = OP.unpack(await peer.readexactly(OP.size))
                if version != VERSION or status:
                    return
                if self.advertise and opcode == 0x8000 | DEVLIST:
                    await peer.send(
                        OP.pack(VERSION, DEVLIST, 0)
                        + struct.pack("!I", 1)
                        + self._record
                        + self.device._interfaces
                    )
                    return
                if opcode != 0x8000 | IMPORT:
                    return
                busid = (await peer.readexactly(32)).split(b"\0", 1)[0]
                if busid != self.busid.encode("ascii") or self.attached.is_set():
                    await peer.send(OP.pack(VERSION, IMPORT, 1))
                    return
                owner = True
                self._stop_accepting()
                self.attached.set()
                await peer.send(OP.pack(VERSION, IMPORT, 0) + self._record)
            try:
                await _serve(self.device, peer, self._devid)
            except* ConnectionError:
                pass
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            LOG.exception("USB/IP session failed on %s", self.busid)
        finally:
            if owner:
                self.closed.set()

    async def close(self):
        if self._accepting:
            self._stop_accepting()
            for task in self._clients:
                task.cancel()
            await asyncio.gather(
                self._accepting, *self._clients, return_exceptions=True
            )
        self.closed.set()
