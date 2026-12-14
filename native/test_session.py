"""Exercise native launch, reconnect, capture and overlapped I/O without a driver."""

import asyncio
import contextlib
import ctypes as c
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from native import session
from native.bth import radio
from native.protocol.test_protocol import Radio, blocks


class FakeRadio(Radio):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        if self.slots:
            raise AssertionError("Leaked L2CAP channels")


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def test_background_defaults(self):
        _, args = session.parse(["watch"])
        self.assertTrue(args.auto_route and args.adaptive and args.virtual_endpoint)
        self.assertEqual((args.rate, args.bitrate, args.gain), (96000, 960, 1.0))
        self.assertEqual(session.parse(["watch", "--gain", "0.5"])[1].gain, 0.5)
        self.assertEqual(session.parse(["play"])[1].gain, 0.1)
        for flags in (
            ["watch", "--no-route"],
            ["watch", "--source", "system"],
            ["play"],
        ):
            self.assertFalse(session.parse(flags)[1].auto_route)

    async def test_native_session(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(session, "STOP", Path(tmp) / "stop"))
            stack.enter_context(patch.object(session, "devices", return_value=["fake"]))
            stack.enter_context(
                patch.object(session.hiecho, "advertise", contextlib.nullcontext)
            )
            stack.enter_context(
                patch.object(session, "Radio", side_effect=lambda _: FakeRadio())
            )
            capture = stack.enter_context(
                patch.object(
                    session.endpoint, "async_frames", side_effect=lambda **_: blocks(5)
                )
            )
            _, args = session.parse(["play", "--warmup", "0"])
            stats = await session.session(args)
            self.assertEqual(stats["frames_by_kbps"], {960: 5})
            capture.assert_called_once()
            self.assertEqual(stats["non_silent"], 5)
            _, probe = session.parse(["probe"])
            self.assertEqual((await session.session(probe))["seid"], 26)
            self.assertFalse(
                session.parse(["play", "--source", "system"])[1].virtual_endpoint
            )
            capture.assert_called_once()

    async def test_watch_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            stop = Path(tmp) / "stop"

            async def play(_):
                if mock.await_count == 1:
                    raise ConnectionError("lost")
                stop.touch()

            with (
                patch.object(session, "STOP", stop),
                patch.object(session, "session", side_effect=play) as mock,
                patch.object(session.asyncio, "sleep", AsyncMock()),
                self.assertLogs(session.__name__),
            ):
                self.assertEqual(await session.run(*session.parse(["watch"])), 0)
                self.assertEqual(mock.await_count, 2)

    async def test_device_selection(self):
        for paths in ([], ["a", "b"]):
            with (
                patch.object(session, "devices", return_value=paths),
                self.assertRaisesRegex(RuntimeError, "Expected one"),
            ):
                await session.session(session.parse(["play"])[1])

    async def test_ioctl(self):
        # Verify the actual CTL_CODE, buffered payload, and completion size.
        def submit(handle, code, data, n, out, cap, used, ov):
            self.assertEqual((handle, code, n, cap), (3, 0x22E008, 1, 2))
            self.assertEqual(data, b"\0")
            c.memmove(out, b"\x7f\x03", 2)
            c.cast(used, c.POINTER(c.c_ulong))[0] = 2
            return True

        with patch.object(radio, "ctl", side_effect=submit):
            self.assertEqual(radio.ioctl(3, radio.OPEN, b"\0", 2), b"\x7f\x03")

    async def test_idle_timeout(self):
        r = radio.Radio("fake")
        r.call = AsyncMock(side_effect=[c.WinError(121), b"ok"])
        link = radio.Channel(r, b"\0", 895)
        with patch.object(asyncio, "sleep", new_callable=AsyncMock) as pause:
            self.assertEqual(await link.recv(), b"ok")
            pause.assert_awaited_once_with(0.01)
        with self.assertRaises(ValueError):
            await link.send(bytes(896))
        with self.assertRaises(ValueError):
            await r.echo(bytes(45))
        with self.assertRaises(ValueError):
            await r.open(1)
        with self.assertRaises(OSError):
            async with radio.Radio(r"\\.\L2HC-missing-for-test"):
                self.fail()

    async def test_cancel_io(self):
        r = radio.Radio("fake")
        r.handle = 123
        import threading

        started, complete = threading.Event(), threading.Event()

        def io(*_):
            started.set()
            complete.wait(3)
            return b""

        with patch.object(radio, "ioctl", side_effect=io):
            task = asyncio.create_task(r.call(radio.RECV, b"\0", 2048))
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            complete.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
