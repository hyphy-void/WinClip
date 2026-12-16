"""Local USB Audio Class 1.0 render-only headphones for the USB/IP experiment.

Windows renders to this silent sink. The player samples the endpoint via
WASAPI loopback, so the USB server discards PCM after clocking each transfer.
"""

import asyncio
import struct
import time

if __package__:
    from .usb_ids import AUDIO
    from .usbip_server import Device, Stall
else:
    from usb_ids import AUDIO
    from usbip_server import Device, Stall


# https://pid.codes/1209/0002/ is non-unique and for private testing only.
# Replace with an allocated ID before distributing a device.
VID, PID = AUDIO
PRODUCT, SERIAL = "WinClip L2HC", "WinClipAudio01"
OUT = 0x01
FRAME_BYTES = 6  # stereo, packed signed 24-bit PCM
DEVICE = struct.pack(
    "<BBHBBBBHHHBBBB",
    18,
    1,
    0x0200,
    0,
    0,
    0,
    64,
    VID,
    PID,
    0x0100,
    1,
    2,
    3,
    1,
)
QUALIFIER = bytes([10, 6, 0, 2, 0, 0, 0, 64, 1, 0])


def configuration(rate: int, *, other_speed: bool = False) -> bytes:
    # High speed bInterval=4 and full speed bInterval=1 both service the
    # endpoint once per millisecond. One discrete rate per device prevents
    # the audio engine picking 48 kHz by default on a 96 kHz stream.
    interval = 1 if other_speed else 4
    samples = rate // 1000
    # No hardware volume or mute. Leave attenuation to the Windows mixer.
    # fmt: off
    terminals = bytes([
        12, 0x24, 2, 1, 1, 1, 0, 2, 3, 0, 0, 0,  # USB input #1, front L/R
        9, 0x24, 3, 2, 2, 3, 0, 1, 2,             # headphones #2 from #1
    ])
    body = (
        bytes([
            9, 4, 0, 0, 0, 1, 1, 0, 2,  # AudioControl, no interrupt pipe
            9, 0x24, 1, 0, 1, 9 + len(terminals), 0, 1, 1,
        ]) + terminals + bytes([
            9, 4, 1, 0, 0, 1, 2, 0, 0,  # AudioStreaming alt 0, idle
            9, 4, 1, 1, 1, 1, 2, 0, 0,  # AudioStreaming alt 1, playback
            7, 0x24, 1, 1, 1, 1, 0,     # link terminal #1, PCM
            11, 0x24, 2, 1, 2, 3, 24, 1,
        ])
        + rate.to_bytes(3, "little")
        + struct.pack("<BBBBHBBB", 9, 5, OUT, 0x09, samples * FRAME_BYTES, interval, 0, 0)
        + bytes([7, 0x25, 1, 1, 0, 0, 0])  # sampling frequency control
    )
    # fmt: on
    kind = 7 if other_speed else 2
    return struct.pack("<BBHBBBBB", 9, kind, len(body) + 9, 2, 1, 0, 0x80, 50) + body


def _wait_until(deadline):
    # Python 3.11+ uses a high-resolution Windows waitable timer here.
    # Proactor's normal asyncio.sleep can round a 10 ms URB to 15.6 ms.
    remaining = deadline - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)


class UsbAudio(Device):
    def __init__(self, rate: int = 96000):
        if rate not in (48000, 96000):
            raise ValueError("Expected 48000 or 96000 Hz")
        super().__init__(
            DEVICE, configuration(rate), ["WinClip", PRODUCT, SERIAL], speed=3
        )
        self.rate = rate
        self.max_packet = rate // 1000 * FRAME_BYTES
        self.deadline = None
        self.packets = 0
        self.bytes_received = 0

    async def control(self, setup: bytes, data: bytes) -> bytes:
        if len(setup) != 8:
            raise Stall()
        kind, request, value, index, length = struct.unpack("<BBHHH", setup)
        if (kind, request, index) == (0x80, 6, 0):
            if value == 0x0600:
                return QUALIFIER[:length]
            if value == 0x0700:
                return configuration(self.rate, other_speed=True)[:length]
        if kind in (0x22, 0xA2):  # class endpoint request, sampling frequency
            if (value, index, length) != (0x0100, OUT, 3):
                raise Stall()
            frequency = self.rate.to_bytes(3, "little")
            if kind == 0x22 and request == 1 and data == frequency:
                return b""
            if kind == 0xA2 and not data:
                if request in (0x81, 0x82, 0x83):  # CUR, MIN, MAX
                    return frequency
                if request == 0x84:  # RES
                    return b"\x01\x00\x00"
            raise Stall()
        reply = await super().control(setup, data)
        if (kind, request) == (0, 9) or (kind, request, index) == (1, 11, 1):
            self.deadline = None
        return reply

    async def transfer(
        self, endpoint: int, length: int, data: bytes, iso: tuple[int, ...]
    ) -> bytes:
        if (
            endpoint != OUT
            or not iso
            or length != len(data)
            or sum(iso) != length
            or any(n < 0 or n > self.max_packet or n % FRAME_BYTES for n in iso)
        ):
            raise Stall()
        # One packet per USB frame, including zero-length packets. The server
        # serializes requests for this endpoint. Advance a single clock instead
        # of compounding scheduler jitter by sleeping a full URB each time.
        now = time.monotonic()
        if self.deadline is None or now - self.deadline > 0.020:
            self.deadline = now
        self.deadline += len(iso) / 1000
        try:
            await asyncio.to_thread(_wait_until, self.deadline)
        except asyncio.CancelledError:
            self.deadline = None
            raise
        self.packets += len(iso)
        self.bytes_received += length
        return b""
