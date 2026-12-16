"""Real localhost TCP, fake USB device. No system drivers or devices touched."""

import asyncio
import socket
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
import usbip_server as usbip

DEVICE = bytes.fromhex("12 01 00 02 00 00 00 40 11 22 33 44 00 01 01 00 00 01")
CONFIG = bytes.fromhex(
    "09 02 1b 00 01 01 00 80 32 09 04 00 00 00 01 02 03 00 09 04 00 01 00 01 02 03 00"
)


class FakeDevice(usbip.Device):
    def __init__(self):
        super().__init__(DEVICE, CONFIG, ["WinClip"], speed=3)
        self.calls = []
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def transfer(self, endpoint, length, data, iso):
        self.calls.append((endpoint, length, data, iso))
        if endpoint == 0x81:
            self.started.set()
            try:
                await asyncio.Future()
            finally:
                self.cancelled.set()
        if endpoint == 0x82:
            return b"abc"
        if endpoint == 2:
            return b""
        raise usbip.Stall


def submit(seq, endpoint, length, *, setup=b"", count=-1, frame=0):
    return struct.pack(
        "!6I4i8s",
        1,
        seq,
        0x10001,
        endpoint >> 7,
        endpoint & 15,
        0,
        length,
        frame,
        count,
        0,
        setup,
    )


def reply(seq, actual, *, status=0, frame=0, count=0):
    return struct.pack("!II12x4i12x", 3, seq, status, actual, frame, count)


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.device = FakeDevice()
        self.server = await self.enterAsyncContext(usbip.Server(self.device))

    async def connect(self, server=None):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", (server or self.server).port
        )
        self.addAsyncCleanup(writer.wait_closed)
        self.addCleanup(writer.close)
        return reader, writer

    async def read(self, reader, length):
        return await asyncio.wait_for(reader.readexactly(length), 2)

    async def attach(self, server=None):
        server = server or self.server
        reader, writer = await self.connect(server)
        writer.write(struct.pack("!HHI32s", 0x111, 0x8003, 0, server.busid.encode()))
        response = await self.read(reader, 320)
        self.assertEqual(response[:8], bytes.fromhex("0111 0003 00000000"))
        self.assertTrue(server.attached.is_set())
        return reader, writer

    async def test_private_export_does_not_disclose_its_bus_id(self):
        async with usbip.Server(
            FakeDevice(), busid="1234-567890123", advertise=False
        ) as server:
            reader, writer = await self.connect(server)
            writer.write(bytes.fromhex("0111 8005 00000000"))
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            self.assertFalse(server.attached.is_set())
            await self.attach(server)

    async def test_list_then_import_two_independent_devices(self):
        reader, writer = await self.connect()
        writer.write(bytes.fromhex("0111 8005 00000000"))
        response = await self.read(reader, 328)
        self.assertEqual(response[:12], bytes.fromhex("0111 0005 00000000 00000001"))
        self.assertEqual(response[268:300], b"1-1".ljust(32, b"\0"))
        self.assertEqual(response[300:312], struct.pack("!III", 1, 1, 3))
        self.assertEqual(
            response[312:], bytes.fromhex("2211 4433 0100 000000 010101 01020300")
        )
        self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
        reader, writer = await self.connect()
        writer.write(struct.pack("!HHI32s", 0x111, 0x8003, 0, b"1-2"))
        self.assertEqual(
            await self.read(reader, 8), bytes.fromhex("0111 0003 00000001")
        )
        self.assertFalse(self.server.attached.is_set())
        async with usbip.Server(FakeDevice(), busid="1-123456") as second:
            self.assertNotEqual(second.port, self.server.port)
            await self.attach(second)
            _, writer = await self.attach()
            writer.close()
            await asyncio.wait_for(self.server.closed.wait(), 2)
            self.assertFalse(second.closed.is_set())
            with self.assertRaises(RuntimeError):
                await self.server.start()

    async def test_control_short_descriptor_alt_setting_and_stall(self):
        reader, writer = await self.attach()
        for seq, (setup, result) in enumerate(
            [
                ("80 06 0001 0000 0800", DEVICE[:8]),
                ("80 06 0103 0904 ff00", b"\x10\x03" + "WinClip".encode("utf-16-le")),
                ("01 0b 0100 0000 0000", b""),
                ("81 0a 0000 0000 0100", b"\1"),
                ("00 09 0100 0000 0000", b""),
                ("81 0a 0000 0000 0100", b"\0"),
                ("80 06 ee03 0000 ff00", None),
            ],
            1,
        ):
            raw = bytes.fromhex(setup)
            writer.write(submit(seq, raw[0] & 0x80, raw[6], setup=raw))
            expected = (
                reply(seq, 0, status=-32)
                if result is None
                else reply(seq, len(result)) + result
            )
            self.assertEqual(await self.read(reader, len(expected)), expected)

    async def test_iso_out_and_short_in_windows_format(self):
        reader, writer = await self.attach()
        # OUT has the transfer buffer first and then (offset, size, 0, 0)
        # for each packet, calculated by usbip-win2 from adjacent offsets.
        desc = struct.pack("!8I", 0, 2, 0, 0, 2, 3, 0, 0)
        writer.write(submit(1, 2, 5, count=2, frame=25) + b"abcde" + desc)
        self.assertEqual(
            await self.read(reader, 80),
            reply(1, 5, count=2, frame=25) + struct.pack("!8I", 0, 2, 2, 0, 2, 3, 3, 0),
        )
        self.assertEqual(self.device.calls, [(2, 5, b"abcde", (2, 3))])
        writer.write(submit(2, 0x82, 5, count=2) + desc)
        self.assertEqual(
            await self.read(reader, 83),
            reply(2, 3, count=2) + b"abc" + struct.pack("!8I", 0, 2, 2, 0, 2, 3, 1, 0),
        )

    async def test_unlink_independent_pipes_and_disconnect(self):
        reader, writer = await self.attach()
        writer.write(submit(1, 0x81, 16) + submit(2, 2, 3) + b"acl")
        await asyncio.wait_for(self.device.started.wait(), 2)
        self.assertEqual(await self.read(reader, 48), reply(2, 3))
        for seq, status in [(3, -104), (4, 0)]:
            writer.write(struct.pack("!6I24x", 2, seq, 0x10001, 0, 0, 1))
            self.assertEqual(
                await self.read(reader, 48), struct.pack("!II12xi24x", 4, seq, status)
            )
        await asyncio.wait_for(self.device.cancelled.wait(), 2)
        self.device.started.clear()
        self.device.cancelled.clear()
        writer.write(submit(5, 0x81, 16) + submit(6, 0x82, 64))
        self.assertEqual(await self.read(reader, 51), reply(6, 3) + b"abc")
        await asyncio.wait_for(self.device.started.wait(), 2)
        writer.close()
        await asyncio.wait_for(self.server.closed.wait(), 2)
        self.assertTrue(self.device.cancelled.is_set())

    async def test_windows_reset_during_pending_read(self):
        # usbip-win2 tears down its WSK connection with a TCP reset. An
        # outstanding event read must not hold up device or server cleanup.
        loop = asyncio.get_running_loop()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.setblocking(False)
            client.setsockopt(
                socket.SOL_SOCKET,
                socket.SO_LINGER,
                struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0),
            )
            await loop.sock_connect(client, ("127.0.0.1", self.server.port))
            await loop.sock_sendall(
                client,
                struct.pack("!HHI32s", 0x111, 0x8003, 0, b"1-1") + submit(1, 0x81, 16),
            )
            await asyncio.wait_for(self.device.started.wait(), 2)
        await asyncio.wait_for(self.server.closed.wait(), 2)
        await asyncio.wait_for(self.server.close(), 2)
        self.assertTrue(self.device.cancelled.is_set())

    async def test_reject_bad_iso_ranges_and_excess_requests(self):
        for data in [
            submit(1, 2, 1, count=1) + b"x" + struct.pack("!4I", 1, 1, 0, 0),
            submit(1, 0x82, 65537),
            submit(1, 0x82, 5, count=1025),
            b"".join(submit(i, 0x81, 1) for i in range(usbip.MAX_PENDING + 1)),
        ]:
            async with usbip.Server(FakeDevice()) as server:
                reader, writer = await self.attach(server)
                with self.assertLogs("usbip_server", "ERROR"):
                    writer.write(data)
                    await asyncio.wait_for(server.closed.wait(), 2)
                self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")


if __name__ == "__main__":
    unittest.main()
