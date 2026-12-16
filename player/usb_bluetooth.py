"""Bluetooth HCI USB transport for the local USB/IP device (Core Vol 4, Part B).

The shared controller supplies complete H4 packets on this asyncio loop.
The USB endpoint determines the packet type on the Windows side. The SCO
interface is present for BTHUSB enumeration only. Voice traffic is unsupported.
"""

import asyncio
import logging
import struct
from collections.abc import Callable

if __package__:
    from .usbip_server import Device, Stall
else:
    from usbip_server import Device, Stall


LOG = logging.getLogger(__name__)
# https://pid.codes/1209/0001/ is non-unique and for private testing only.
# Replace with an allocated ID before distributing a device. Use
# Windows' USB\Class_E0&SubClass_01&Prot_01 match, not the physical radio ID.
VID, PID = 0x1209, 0x0001
EVENT_IN, ACL_IN, ACL_OUT = 0x81, 0x82, 0x02
# fmt: off
DEVICE = struct.pack(
    "<BBHBBBBHHHBBBB",
    18, 1, 0x0200, 0xE0, 1, 1, 64, VID, PID, 0x0100, 1, 2, 3, 1,
)
HCI = bytes([
    9, 4, 0, 0, 3, 0xE0, 1, 1, 0,
    7, 5, EVENT_IN, 3, 16, 0, 1,
    7, 5, ACL_IN, 2, 64, 0, 0,
    7, 5, ACL_OUT, 2, 64, 0, 0,
])
SCO = b"".join(
    bytes([
        9, 4, 1, alt, 2, 0xE0, 1, 1, 0,
        7, 5, 0x83, 1, size, 0, 1,
        7, 5, 0x03, 1, size, 0, 1,
    ])
    for alt, size in enumerate((0, 9, 17, 25, 33, 49))
)
# fmt: on
CONFIG = (
    struct.pack("<BBHBBBBB", 9, 2, 9 + len(HCI) + len(SCO), 2, 1, 0, 0x80, 50)
    + HCI
    + SCO
)


class _Input:
    """One pending USB read per endpoint. A short read ends at a packet boundary."""

    def __init__(self):
        self.packets = asyncio.Queue(maxsize=256)
        self.tail = b""

    async def read(self, length):
        if not length:
            return b""
        # No await after dequeue. A cancelled URB waiting for a packet leaves
        # it available to the next read. Each URB can span many USB transactions.
        if not self.tail:
            self.tail = await self.packets.get()
        data, self.tail = self.tail[:length], self.tail[length:]
        return data


class BluetoothDevice(Device):
    def __init__(self, send: Callable[[bytes], None]):
        super().__init__(
            DEVICE,
            CONFIG,
            ["WinClip", "WinClip Bluetooth HCI", "WinClipHCI01"],
            speed=2,
        )
        self.send = send
        self.inputs = {EVENT_IN: _Input(), ACL_IN: _Input()}
        self.acl = bytearray()

    def on_packet(self, packet: bytes) -> None:
        """Enqueue a controller-to-host H4 event or ACL packet without its type."""
        if packet[:1] == b"\x04":
            if len(packet) < 3 or len(packet) != 3 + packet[2]:
                raise ValueError("Invalid HCI event length")
            endpoint = EVENT_IN
        elif packet[:1] == b"\x02":
            if len(packet) < 5 or len(packet) != 5 + int.from_bytes(
                packet[3:5], "little"
            ):
                raise ValueError("Invalid HCI ACL length")
            endpoint = ACL_IN
        else:
            raise ValueError("Expected an H4 event or ACL packet")
        # Never silently drop a command completion or a flow-control credit.
        self.inputs[endpoint].packets.put_nowait(bytes(packet[1:]))

    async def control(self, setup: bytes, data: bytes) -> bytes:
        if len(setup) != 8:
            raise Stall()
        kind, request, value, index, length = struct.unpack("<BBHHH", setup)
        LOG.debug(
            "HCI USB setup type=%02x request=%02x value=%04x index=%04x length=%d",
            kind,
            request,
            value,
            index,
            length,
        )
        if kind in (0x20, 0x21):  # class OUT, device or interface zero
            if request or value or index or len(data) != length:
                raise Stall()
            if length < 3 or length != 3 + data[2]:
                raise Stall()
            if data == b"\x03\x0c\x00":  # HCI Reset
                self.acl.clear()
            self.send(b"\x01" + data)
            return b""
        result = await super().control(setup, data)
        clear_out = (kind, request, index) == (2, 1, ACL_OUT)
        if (
            (kind, request) == (0, 9)
            or (kind, request, index) == (1, 11, 0)
            or clear_out
        ):
            # A new configuration, alternate setting or clear-halt abandons
            # fragments from the previous bulk pipe.
            self.acl.clear()
        return result

    async def transfer(
        self, endpoint: int, length: int, data: bytes, iso: tuple[int, ...]
    ) -> bytes:
        if iso or length < 0:
            raise Stall()
        if endpoint in self.inputs and not data:
            return await self.inputs[endpoint].read(length)
        if endpoint != ACL_OUT or len(data) != length:
            raise Stall()

        # Usually one ACL packet per URB. Handle split headers and coalesced
        # writes too. The HCI length field excludes the four-byte ACL header.
        self.acl.extend(data)
        offset = 0
        while len(self.acl) - offset >= 4:
            size = struct.unpack_from("<H", self.acl, offset + 2)[0] + 4
            if len(self.acl) - offset < size:
                break
            self.send(b"\x02" + self.acl[offset : offset + size])
            offset += size
        del self.acl[:offset]
        return b""
