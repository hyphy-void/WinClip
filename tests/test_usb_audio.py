"""USB Audio Class 2 control and playback tests. No driver or hardware access."""

import asyncio
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
from usb_audio import OUT, Stall, UsbAudio


def setup(kind, request, value, index=0, length=0):
    return struct.pack("<BBHHH", kind, request, value, index, length)


class AudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_enumeration(self):
        for rate in [96000, 48000]:
            dev = UsbAudio(rate)

            async def descriptor(value, length=255, dev=dev):
                return await dev.control(setup(0x80, 6, value, 0, length), b"")

            self.assertEqual(dev.speed, 3)
            device = await descriptor(0x100)
            self.assertEqual(device[4:7], bytes([0xEF, 2, 1]))
            self.assertEqual(struct.unpack_from("<HH", device, 8), (0x1209, 2))
            self.assertEqual((await descriptor(0x302))[2:].decode("utf-16le"), "L2HC")
            self.assertEqual(
                (await descriptor(0x303))[2:].decode("utf-16le"), "WinClipAudio04"
            )
            self.assertEqual(
                (await descriptor(0x600))[:8], bytes([10, 6]) + device[2:8]
            )
            for kind, interval in [(2, 4), (7, 1)]:
                header = await descriptor(kind << 8, 9)
                self.assertEqual(header[1], kind)
                self.assertEqual(header[4], 2)
                size = int.from_bytes(header[2:4], "little")
                config = await descriptor(kind << 8, size)
                self.assertEqual(len(config), size)
                pieces = []
                while config:
                    n = config[0]
                    self.assertTrue(2 <= n <= len(config))
                    pieces.append(config[:n])
                    config = config[n:]
                (
                    _,
                    iad,
                    control,
                    ac,
                    clock,
                    src,
                    sink,
                    idle,
                    active,
                    link,
                    fmt,
                    ep,
                    cs,
                ) = pieces
                self.assertEqual(iad[1:7], bytes([11, 0, 2, 1, 0, 0x20]))
                self.assertEqual(control[2:8], bytes([0, 0, 0, 1, 1, 0x20]))
                self.assertEqual(ac[3:6], bytes([0, 2, 4]))
                self.assertEqual(
                    int.from_bytes(ac[6:8], "little"), len(ac + clock + src + sink)
                )
                self.assertEqual(clock[2:6], bytes([10, 3, 5, 1]))
                self.assertEqual(src[7], clock[3])
                self.assertEqual(sink[8], clock[3])
                self.assertEqual(src[3:6], bytes([1, 1, 1]))
                self.assertEqual(int.from_bytes(sink[4:6], "little"), 0x0302)
                self.assertEqual(sink[6:8], bytes([0, src[3]]))
                self.assertEqual(idle[2:8], bytes([1, 0, 0, 1, 2, 0x20]))
                self.assertEqual(active[2:8], bytes([1, 1, 1, 1, 2, 0x20]))
                self.assertEqual(link[3], src[3])
                self.assertEqual(link[5:12], bytes([1, 1, 0, 0, 0, 2, 3]))
                self.assertEqual(fmt[3:], bytes([1, 3, 24]))
                self.assertEqual(
                    struct.unpack("<BBBBHB", ep),
                    (7, 5, 1, 13, rate // 1000 * 6, interval),
                )
                self.assertEqual(cs[:4], bytes([8, 0x25, 1, 0]))

            current = await dev.control(setup(0xA1, 1, 0x100, 0x300, 4), b"")
            self.assertEqual(current, struct.pack("<I", rate))
            for length in (2, 14, 256):
                ranges = await dev.control(setup(0xA1, 2, 0x100, 0x300, length), b"")
                self.assertEqual(
                    ranges, struct.pack("<HIII", 1, rate, rate, 0)[:length]
                )

    async def test_controls(self):
        dev = UsbAudio()
        with self.assertRaises(ValueError):
            UsbAudio(44100)
        alt = setup(0x81, 10, 0, 1, 1)
        self.assertEqual(await dev.control(alt, b""), b"\0")
        await dev.control(setup(1, 11, 1, 1), b"")
        self.assertEqual(await dev.control(alt, b""), b"\1")
        for command, payload in [
            (setup(0x21, 1, 0x100, 0x300, 4), struct.pack("<I", 48000)),
            (setup(0xA1, 1, 0x100, 0x301, 4), b""),
            (setup(0xA1, 1, 0x100, 0x300, 3), b""),
            (setup(0xA1, 2, 0x200, 0x300, 14), b""),
            (setup(1, 11, 2, 1), b""),
            (setup(0xA2, 0x81, 0x100, OUT, 3), b""),
            (b"\0", b""),
        ]:
            with self.assertRaises(Stall):
                await dev.control(command, payload)

    async def test_playback_clock(self):
        dev = UsbAudio()
        await dev.control(setup(1, 11, 1, 1), b"")
        # One batched URB of 10 ms. A zero-length packet occupies its slot.
        iso = (576,) * 9 + (0,)
        size = sum(iso)
        now = 1.0
        delays = []

        with patch("usb_audio.time") as clock:
            clock.monotonic.side_effect = lambda: now
            clock.sleep.side_effect = delays.append
            for now in (1.0, 1.012, 1.100):
                self.assertEqual(await dev.transfer(OUT, size, bytes(size), iso), b"")
        self.assertEqual([round(d * 1000) for d in delays], [10, 8, 10])
        self.assertEqual((dev.packets, dev.bytes_received), (30, 3 * size))
        await dev.control(setup(1, 11, 0, 1), b"")
        self.assertIsNone(dev.deadline)

    async def test_unlink_and_reject_malformed_transfers(self):
        dev = UsbAudio()
        await dev.control(setup(1, 11, 1, 1), b"")
        pending = asyncio.create_task(dev.transfer(OUT, 0, b"", (0,) * 100))
        await asyncio.sleep(0)
        self.assertFalse(pending.done())
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertIsNone(dev.deadline)
        for ep, length, iso in [
            (0x81, 6, (6,)),
            (OUT, 6, ()),
            (OUT, 582, (582,)),
            (OUT, 5, (5,)),
            (OUT, 6, (12,)),
        ]:
            with self.assertRaises(Stall):
                await dev.transfer(ep, length, bytes(length), iso)
        self.assertEqual(dev.packets, 0)


if __name__ == "__main__":
    unittest.main()
