"""Local USB Audio Class 2.0 render-only headphones for the USB/IP experiment.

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
# Windows combines the Bluetooth endpoint label with this USB product in
# parentheses. Use a fresh serial to avoid the previous numbered adapter.
# Keep the product and serial in sync with mirror.rs.
PRODUCT, SERIAL = "L2HC", "WinClipAudio04"
OUT = 0x01
CLOCK = 3
FRAME_BYTES = 6  # stereo, packed signed 24-bit PCM
DEVICE = struct.pack(
    "<BBHBBBBHHHBBBB",
    18,
    1,
    0x0200,
    0xEF,  # composite device with an interface association descriptor
    2,
    1,
    64,
    VID,
    PID,
    0x0100,
    1,
    2,
    3,
    1,
)
QUALIFIER = bytes([10, 6, 0, 2, 0xEF, 2, 1, 64, 1, 0])


def configuration(rate: int, *, other_speed: bool = False) -> bytes:
    # High speed bInterval=4 and full speed bInterval=1 both service the
    # endpoint once per millisecond. One discrete rate per device prevents
    # the audio engine picking 48 kHz by default on a 96 kHz stream.
    interval = 1 if other_speed else 4
    samples = rate // 1000
    # No hardware volume or mute. Leave attenuation to the Windows mixer.
    # UAC2 keeps the headphone terminal without the UAC1 driver's system
    # effects. Both terminals use one fixed clock synchronized to USB SOF.
    # fmt: off
    entities = bytes([
        8, 0x24, 10, CLOCK, 5, 1, 0, 0,  # read-only frequency
        17, 0x24, 2, 1, 1, 1, 0, CLOCK, 2, 3, 0, 0, 0, 0, 0, 0, 0,  # USB input
        12, 0x24, 3, 2, 2, 3, 0, 1, CLOCK, 0, 0, 2,  # headphones from #1
    ])
    body = (
        bytes([
            8, 11, 0, 2, 1, 0, 0x20, 2,  # one UAC2 function, two interfaces
            9, 4, 0, 0, 0, 1, 1, 0x20, 2,  # AudioControl
            9, 0x24, 1, 0, 2, 4, 9 + len(entities), 0, 0,
        ]) + entities + bytes([
            9, 4, 1, 0, 0, 1, 2, 0x20, 0,  # AudioStreaming alt 0, idle
            9, 4, 1, 1, 1, 1, 2, 0x20, 0,  # AudioStreaming alt 1, playback
            16, 0x24, 1, 1, 0, 1, 1, 0, 0, 0, 2, 3, 0, 0, 0, 0,  # PCM, L/R
            6, 0x24, 2, 1, 3, 24,  # Type I, packed 24-bit
        ])
        + struct.pack("<BBBBHB", 7, 5, OUT, 0x0D, samples * FRAME_BYTES, interval)
        + bytes([8, 0x25, 1, 0, 0, 0, 0, 0])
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
        if (kind, value, index) == (0xA1, 0x0100, CLOCK << 8) and not data:
            if request == 1 and length == 4:  # CUR
                return struct.pack("<I", self.rate)
            if request == 2:  # RANGE, one discrete frequency
                return struct.pack("<HIII", 1, self.rate, self.rate, 0)[:length]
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
