"""USB Audio Class 1 control and playback tests. No driver or hardware access."""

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
            self.assertEqual(struct.unpack_from("<HH", device, 8), (0x1209, 2))
            self.assertEqual(
                (await descriptor(0x302))[2:].decode("utf-16le"), "WinClip L2HC"
            )
            self.assertEqual(
                (await descriptor(0x303))[2:].decode("utf-16le"), "WinClipAudio01"
            )
            self.assertEqual((await descriptor(0x600))[:2], bytes([10, 6]))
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
                _, control, ac, src, sink, idle, active, link, fmt, ep, cs = pieces
                self.assertEqual(control[2:8], bytes([0, 0, 0, 1, 1, 0]))
                self.assertEqual(
                    int.from_bytes(ac[5:7], "little"), len(ac + src + sink)
                )
                self.assertEqual(src[3:6], bytes([1, 1, 1]))
                self.assertEqual(sink[4:8], bytes([2, 3, 0, 1]))
                self.assertEqual(idle[2:5], bytes([1, 0, 0]))
                self.assertEqual(active[2:8], bytes([1, 1, 1, 1, 2, 0]))
                self.assertEqual(link[3], src[3])
                self.assertEqual(fmt[3:8], bytes([1, 2, 3, 24, 1]))
                self.assertEqual(int.from_bytes(fmt[8:], "little"), rate)
                self.assertEqual(
                    struct.unpack("<BBBBHBBB", ep),
                    (9, 5, 1, 9, rate // 1000 * 6, interval, 0, 0),
                )
                self.assertEqual(cs[:4], bytes([7, 0x25, 1, 1]))

    async def test_controls(self):
        dev = UsbAudio()
        with self.assertRaises(ValueError):
            UsbAudio(44100)
        alt = setup(0x81, 10, 0, 1, 1)
        self.assertEqual(await dev.control(alt, b""), b"\0")
        await dev.control(setup(1, 11, 1, 1), b"")
        self.assertEqual(await dev.control(alt, b""), b"\1")
        frequency = (96000).to_bytes(3, "little")
        write = setup(0x22, 1, 0x100, OUT, 3)
        await dev.control(write, frequency)
        for request in [0x81, 0x82, 0x83]:
            self.assertEqual(
                await dev.control(setup(0xA2, request, 0x100, OUT, 3), b""), frequency
            )
        for command, payload in [
            (write, (48000).to_bytes(3, "little")),
            (setup(0x22, 1, 0x100, 0x81, 3), frequency),
            (setup(1, 11, 2, 1), b""),
            (setup(0xA2, 0x81, 0x100, OUT, 2), b""),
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
