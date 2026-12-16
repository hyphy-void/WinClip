"""Offline Bluetooth USB tests. No hardware or local ports required."""

import asyncio
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
from usb_bluetooth import ACL_IN, ACL_OUT, EVENT_IN, BluetoothDevice, Stall


def setup(kind, request, length=0, value=0, index=0):
    return struct.pack("<BBHHH", kind, request, value, index, length)


RESET = bytes.fromhex("03 0c 00")
COMPLETE = bytes.fromhex("04 0e 04 01 03 0c 00")
ACL = bytes.fromhex("02 0b 20 00 01") + bytes(range(256))


class BluetoothTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = []
        self.device = BluetoothDevice(self.sent.append)

    async def read(self, endpoint, size=1024):
        return await asyncio.wait_for(self.device.transfer(endpoint, size, b"", ()), 1)

    async def test_enumerate(self):
        async def descriptor(kind, length):
            return await self.device.control(setup(0x80, 6, length, kind << 8), b"")

        device = await descriptor(1, 18)
        self.assertEqual(device[4:8], bytes.fromhex("e0 01 01 40"))
        self.assertEqual(struct.unpack_from("<HH", device, 8), (0x1209, 1))
        header = await descriptor(2, 9)
        config = await descriptor(2, int.from_bytes(header[2:4], "little"))
        self.assertEqual(len(config), 177)
        self.assertEqual(header, config[:9])
        self.assertEqual(header[4], 2)
        self.assertEqual(config[9:18], bytes.fromhex("09 04 00 00 03 e0 01 01 00"))
        self.assertEqual(
            [struct.unpack_from("<BBBBHB", config, i) for i in (18, 25, 32)],
            [(7, 5, 0x81, 3, 16, 1), (7, 5, 0x82, 2, 64, 0), (7, 5, 0x02, 2, 64, 0)],
        )
        for alt, size in enumerate((0, 9, 17, 25, 33, 49)):
            pos = 39 + 23 * alt
            self.assertEqual(
                config[pos : pos + 9], bytes([9, 4, 1, alt, 2, 0xE0, 1, 1, 0])
            )
            for offset, addr in ((9, 0x83), (16, 3)):
                self.assertEqual(
                    struct.unpack_from("<BBBBHB", config, pos + offset),
                    (7, 5, addr, 1, size, 1),
                )
            await self.device.control(setup(1, 11, value=alt, index=1), b"")
            self.assertEqual(
                await self.device.control(setup(0x81, 10, 1, index=1), b""),
                bytes([alt]),
            )
        self.assertFalse(self.sent)

    async def test_debug_only_logs_setup(self):
        with self.assertLogs("usb_bluetooth", "DEBUG") as log:
            await self.device.control(setup(0x20, 0, 7), b"\x34\x12\x04test")
        self.assertEqual(len(log.output), 1)
        self.assertIn("length=7", log.output[0])
        self.assertNotIn("test", log.output[0])
        self.assertNotIn("74657374", log.output[0])

    async def test_commands(self):
        for kind in (0x20, 0x21):
            await self.device.control(setup(kind, 0, 3), RESET)
            self.assertEqual(self.sent.pop(), b"\x01" + RESET)
        for req in (setup(0x20, 1, 3), setup(0x21, 0, 3, index=1), setup(0x20, 0, 2)):
            with self.assertRaises(Stall):
                await self.device.control(req, RESET)
        with self.assertRaises(Stall):
            await self.device.control(setup(0x20, 0, 3), b"\x03\x0c\x01")
        self.assertFalse(self.sent)

    async def test_endpoint_order_and_short_reads(self):
        self.device.on_packet(ACL)
        self.device.on_packet(COMPLETE)
        self.device.on_packet(COMPLETE)
        self.assertEqual(await self.read(EVENT_IN, 0), b"")
        self.assertEqual(await self.read(EVENT_IN, 2), COMPLETE[1:3])
        self.assertEqual(await self.read(ACL_IN, 64), ACL[1:65])
        self.assertEqual(await self.read(EVENT_IN), COMPLETE[3:])
        self.assertEqual(await self.read(EVENT_IN), COMPLETE[1:])
        self.assertEqual(await self.read(ACL_IN), ACL[65:])

    async def test_cancelled_interrupt_does_not_consume_event(self):
        read = asyncio.create_task(self.device.transfer(EVENT_IN, 16, b"", ()))
        await asyncio.sleep(0)
        self.assertFalse(read.done())
        self.device.on_packet(COMPLETE)
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        self.assertEqual(await self.read(EVENT_IN), COMPLETE[1:])

    async def test_acl_out(self):
        async def write(data):
            await self.device.transfer(ACL_OUT, len(data), data, ())

        await write(ACL[1:3])
        await write(ACL[3:80])
        self.assertFalse(self.sent)
        await write(ACL[80:] + ACL[1:] + ACL[1:5])
        self.assertEqual(self.sent, [ACL, ACL])
        await self.device.control(setup(0x20, 0, 3), RESET)
        await write(ACL[1:])
        self.assertEqual(self.sent, [ACL, ACL, b"\x01" + RESET, ACL])

    async def test_malformed_traffic(self):
        for packet in (b"", COMPLETE[:-1], ACL[:-1], b"\x03"):
            with self.assertRaises(ValueError):
                self.device.on_packet(packet)
        for addr, data in ((3, b""), (0x83, b""), (ACL_IN, b"x"), (ACL_OUT, b"x")):
            with self.assertRaises(Stall):
                await self.device.transfer(addr, 0, data, ())
        self.assertFalse(self.sent)


if __name__ == "__main__":
    unittest.main()
