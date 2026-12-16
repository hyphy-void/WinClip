"""Exercise the resident protocol with Bumble's state machine and no radio."""

import asyncio
import io
import os
import struct
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
import bridge
import play
from shared_radio import SharedRadio


def words(*values):
    return struct.pack(f"<{len(values)}H", *values)


PACKET = next(play.media_packets(b"test", 895, 0, 0))
SEND = words(len(PACKET)) + PACKET


class ResidentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []
        self.acl = SimpleNamespace(pending=0)
        self.dev = Mock(connections={}, host=Mock(acl_packet_queue=self.acl))
        self.radio = SharedRadio(Mock(), self.dev.host, 7, b"target", 2)
        self.conn = self.link(7)
        self.proto = play.avdtp.Protocol(Mock(connection=self.conn))
        self.ep = Mock(
            seid=1,
            set_configuration=AsyncMock(),
            open=AsyncMock(),
            start=AsyncMock(),
            stop=AsyncMock(),
            close=AsyncMock(),
        )
        self.info = play.V2 + bytes.fromhex("02140160")
        self.radio.media = SimpleNamespace(
            handle=7,
            device=self.dev,
            volume=None,
            wait_connected=AsyncMock(return_value=self.conn),
            voice_handles=set(),
        )
        self.enterContext(patch("windows_media.windows_radio", self.connection))
        self.negotiate = self.enterContext(
            patch(
                "play.negotiate_media",
                AsyncMock(return_value=(self.proto, self.ep, self.info)),
            )
        )
        self.enterContext(patch("virtual_usb.attach", self.attach))

    def link(self, handle):
        channel = Mock(
            peer_mtu=895,
            state=play.l2cap.ClassicChannel.State.OPEN,
            disconnect=AsyncMock(),
        )
        conn = Mock(
            device=self.dev,
            handle=handle,
            cancel_on_disconnection=lambda coro: coro,
            create_l2cap_channel=AsyncMock(return_value=channel),
            disconnect=AsyncMock(side_effect=lambda: self.dev.connections.pop(handle)),
        )
        self.dev.connections[handle] = conn
        return conn

    @asynccontextmanager
    async def connection(self, peer):
        self.events.append("HCI up")
        try:
            yield self.radio
        finally:
            self.events.append("HCI down")

    @asynccontextmanager
    async def attach(self, device):
        self.events.append("audio up")
        try:
            yield SimpleNamespace(closed=asyncio.Event())
        finally:
            self.events.append("audio down")

    async def run_commands(self, data):
        src = io.BytesIO(data)
        dst = Mock(
            write=lambda data: self.events.append(bridge.read_word(io.BytesIO(data)))
        )
        await bridge.resident_audio("peer", bridge.read_start(src), src, dst)
        self.assertEqual(src.read(), b"")
        return [event for event in self.events if isinstance(event, int)]

    async def test_resume_switch_and_reuse_seid(self):
        def send(packet):
            self.assertEqual(packet, PACKET)
            self.acl.pending += 1

        def drain(handle):
            self.assertEqual(handle, 7)
            self.acl.pending = 0

        self.conn.create_l2cap_channel.return_value.write.side_effect = send
        self.acl.drain = AsyncMock(side_effect=drain)
        await self.run_commands(
            b"".join(words(cmd) + SEND + words(0) for cmd in (1, 1, 2, 1))
        )
        self.assertEqual(
            self.events,
            ["HCI up", "audio up"] + [895, 1, 0] * 4 + ["audio down", "HCI down"],
        )
        self.assertEqual(self.acl.drain.await_count, 4)
        self.assertEqual(self.ep.stop.await_count, 4)
        self.assertEqual(self.ep.open.await_count, 3)
        self.assertEqual(self.ep.close.await_count, 3)
        self.assertEqual(len(self.proto.local_endpoints), 2)
        self.assertEqual(
            [call.args[0] for call in self.ep.set_configuration.await_args_list],
            [1, 2, 1],
        )
        self.conn.disconnect.assert_not_called()

    async def test_eof_during_playback_has_no_stop_response(self):
        self.assertEqual(await self.run_commands(words(1) + SEND), [895, 0])
        self.assertEqual(self.events[-2:], ["audio down", "HCI down"])
        self.ep.close.assert_awaited_once()

    async def test_absolute_volume_prefix_does_not_replace_or_modify_rtp(self):
        volume = self.radio.media.volume = Mock()
        volume.poll.side_effect = [0x8025, 0x8212, None]
        data = words(1) + SEND + words(0x8012) + SEND + SEND + words(0)
        self.assertEqual(
            await self.run_commands(data), [895, 0x8025, 0, 0x8212, 0, 0, 0]
        )
        self.assertEqual(
            [a.args[1] for a in volume.poll.call_args_list], [None, 18, None]
        )
        channel = self.conn.create_l2cap_channel.return_value
        self.assertEqual(
            [a.args[0] for a in channel.write.call_args_list], [PACKET] * 3
        )
        for invalid in [words(0x8080), words(0x8000, 0), words(0x8002)]:
            with self.assertRaises(ValueError):
                bridge.read_packet(io.BytesIO(invalid), 895, True)

    async def test_credit_stall_resumes_without_restarting_shared_devices(self):
        # No completions for 120 frames, then the controller catches up.
        # Without backpressure the 101st write used to kill the session.
        def enqueue(_):
            self.acl.pending += 1

        def complete(_):
            self.acl.pending = 0

        channel = self.conn.create_l2cap_channel.return_value
        channel.write.side_effect = enqueue
        self.acl.drain = AsyncMock(side_effect=complete)
        reply = bridge.send_word
        packets = 0

        def ack(dst, word):
            nonlocal packets
            reply(dst, word)
            if 0 < (word & ~bridge.SKIPPED_FRAME) <= 100:
                packets += 1
                if packets == 120:
                    complete(self.conn.handle)

        with patch.object(bridge, "send_word", side_effect=ack):
            replies = await self.run_commands(words(1) + SEND * 123 + words(0))
        self.assertEqual(
            replies,
            [895, *range(1, 41), *([40 | bridge.SKIPPED_FRAME] * 80), 1, 2, 3, 0],
        )
        self.assertEqual(channel.write.call_count, 43)
        self.assertEqual(self.events.count("HCI up"), 1)
        self.assertEqual(self.events.count("audio up"), 1)
        self.conn.disconnect.assert_not_called()

    async def test_voice_flags_and_one_skip_per_complete_frame(self):
        self.radio.media.voice_handles.add(18)
        self.acl.pending = 10
        self.acl.drain = AsyncMock(
            side_effect=lambda _: setattr(self.acl, "pending", 0)
        )
        fragment = words(len(PACKET)) + PACKET[:12] + b"\0" + PACKET[13:]
        replies = await self.run_commands(words(1) + SEND + fragment + words(0))
        self.assertEqual(
            replies,
            [895, 10 | bridge.VOICE | bridge.SKIPPED_FRAME, 10 | bridge.VOICE, 0],
        )
        self.conn.create_l2cap_channel.return_value.write.assert_not_called()

    async def test_lost_start_only_acknowledges_start(self):
        self.ep.start.side_effect = TimeoutError
        self.assertEqual(await self.run_commands(words(1)), [0xFFFF])
        self.assertNotIn("audio up", self.events)
        self.conn.disconnect.assert_not_called()

    async def test_retry_on_same_link_uses_conservative_echo_timing(self):
        self.negotiate.side_effect = [TimeoutError(), (self.proto, self.ep, self.info)]
        self.assertEqual(
            await self.run_commands(words(1, 1, 0)), [bridge.MEDIA_LOST, 895, 0]
        )
        self.assertEqual(
            [c.kwargs["responsive"] for c in self.negotiate.await_args_list],
            [True, False],
        )
        self.assertEqual(self.events.count("HCI up"), 1)
        self.conn.disconnect.assert_not_called()

    async def test_timeout_with_live_windows_link_does_not_report_disconnect(self):
        self.radio.media.handle = self.conn.handle
        self.radio.media.wait_connected.side_effect = TimeoutError()
        self.assertEqual(await self.run_commands(words(1)), [bridge.MEDIA_LOST])
        self.conn.disconnect.assert_not_called()

    async def test_lost_stop_only_acknowledges_stop(self):
        self.ep.stop.side_effect = asyncio.CancelledError
        self.assertEqual(await self.run_commands(words(1, 0)), [895, 0xFFFF])
        self.assertEqual(self.events[-3:], [0xFFFF, "audio down", "HCI down"])

    async def test_disconnect_during_drain_then_absent_on_retry(self):
        self.acl.pending = 1
        self.acl.drain = AsyncMock(side_effect=lambda _: self.dev.connections.clear())
        self.radio.media.handle = None
        self.radio.media.wait_connected.side_effect = [self.conn, TimeoutError()]
        replies = await self.run_commands(words(1, 0, 2))
        self.assertEqual(replies, [895, bridge.WINDOWS_DOWN, bridge.WINDOWS_DOWN])
        self.ep.stop.assert_not_called()
        self.assertEqual(self.events.count("HCI up"), 1)
        self.assertEqual(self.events.count("HCI down"), 1)

    async def test_cancelled_owner_does_not_receive_a_spurious_ack(self):
        started = asyncio.Event()

        async def stall():
            started.set()
            await asyncio.Future()

        self.ep.start.side_effect = stall
        task = asyncio.create_task(self.run_commands(words(1)))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.events, ["HCI up", "HCI down"])

    async def test_lost_packet_then_reconnect_without_hci_detach(self):
        def reconnect(request, cancelled):
            if self.dev.connections:
                return self.conn
            self.radio.media.handle = 8
            return self.link(8)

        def negotiate(conn, **kwargs):
            return play.avdtp.Protocol(Mock(connection=conn)), self.ep, self.info

        self.conn.create_l2cap_channel.return_value.write.side_effect = lambda _: (
            self.drop_link()
        )
        self.radio.media.wait_connected.side_effect = reconnect
        self.negotiate.side_effect = negotiate
        replies = await self.run_commands(
            words(1) + SEND * 2 + words(2) + SEND + words(0)
        )
        self.assertEqual(replies, [895, 0, bridge.WINDOWS_DOWN, 895, 0, 0])
        self.assertEqual(
            [event for event in self.events if isinstance(event, str)],
            ["HCI up", "audio up", "audio down", "audio up", "audio down", "HCI down"],
        )
        self.assertEqual(self.negotiate.await_count, 2)
        self.dev.connect.assert_not_called()
        self.assertEqual(self.events.count("HCI up"), 1)
        self.assertEqual(self.events.count("HCI down"), 1)

    async def test_desktop_disconnect_removes_output_before_next_start(self):
        self.radio.media.wait_connected.side_effect = [self.conn, TimeoutError()]
        self.conn.disconnect.side_effect = self.drop_link
        replies = await self.run_commands(words(1, bridge.DISCONNECT, 1))
        self.assertEqual(replies, [895, bridge.WINDOWS_DOWN, bridge.WINDOWS_DOWN])
        self.assertEqual(
            self.events,
            [
                "HCI up",
                "audio up",
                895,
                bridge.WINDOWS_DOWN,
                "audio down",
                bridge.WINDOWS_DOWN,
                "HCI down",
            ],
        )

    def drop_link(self):
        self.radio.media.handle = None
        self.dev.connections.clear()

    async def test_windows_disconnect_while_suspended_removes_output_without_start(
        self,
    ):
        reader, writer = os.pipe()
        with (
            os.fdopen(reader, "rb") as src,
            os.fdopen(writer, "wb", buffering=0) as out,
            patch.object(sys, "stdin", Mock(buffer=src)),
        ):
            out.write(words(0))
            dst = Mock(
                write=lambda data: self.events.append(
                    bridge.read_word(io.BytesIO(data))
                )
            )
            task = asyncio.create_task(bridge.resident_audio("peer", 96000, src, dst))
            try:
                async with asyncio.timeout(2):
                    while 0 not in self.events:
                        await asyncio.sleep(0.01)
                    self.drop_link()
                    while "audio down" not in self.events:
                        await asyncio.sleep(0.01)
                self.assertEqual(
                    self.events, ["HCI up", "audio up", 895, 0, "audio down"]
                )
            finally:
                out.close()
                await asyncio.wait_for(task, 2)

    async def test_desktop_disconnect_releases_only_the_headset(self):
        replies = await self.run_commands(words(1) + SEND + words(bridge.DISCONNECT))
        self.assertEqual(replies, [895, 0, bridge.WINDOWS_DOWN])
        self.conn.disconnect.assert_awaited_once()
        self.ep.stop.assert_not_called()

    def test_reused_handle_and_windows_disconnects(self):
        self.radio.media = None
        self.radio.attached = True
        self.radio.usb = Mock()
        self.radio.on_packet(bytes.fromhex("04 05 04 00 07 00 13"))
        self.assertIsNone(self.radio.handle)
        self.radio.on_packet(bytes.fromhex("04 03 0b 00 07 00") + b"second\x01\x00")
        self.radio.on_packet(bytes.fromhex("04 03 0b 00 08 00") + b"target\x01\x00")
        self.assertEqual(self.radio.handle, 8)
        for handle in (7, 8):
            self.radio.on_packet(bytes([2, handle, 32, 1, 0, 99]))
        self.radio.usb.on_packet.assert_called_with(bytes.fromhex("02 07 20 01 00 63"))
        self.dev.host.on_packet.assert_called_with(bytes.fromhex("02 08 20 01 00 63"))
        self.radio.on_packet(bytes.fromhex("04 05 04 01 07 00 13"))
        self.assertEqual(self.radio.windows_links, {7})
        self.assertEqual(self.radio.windows_disconnects, 0)
        self.radio.on_packet(bytes.fromhex("04 05 04 00 07 00 13"))
        self.assertEqual(self.radio.windows_disconnects, 1)
        self.assertFalse(self.radio.windows_links)

    async def test_cancel_during_link_wait_keeps_radio_and_next_start_aligned(self):
        reader, writer = os.pipe()
        with (
            os.fdopen(reader, "rb") as src,
            os.fdopen(writer, "wb", buffering=0) as out,
            patch.object(sys, "stdin", Mock(buffer=src)),
        ):
            from windows_media import WindowsMedia

            link = self.radio.media = WindowsMedia(self.dev, b"target")
            replies = asyncio.Queue()
            dst = Mock(
                write=lambda data: replies.put_nowait(
                    bridge.read_word(io.BytesIO(data))
                )
            )
            async with asyncio.timeout(2):
                task = asyncio.create_task(
                    bridge.resident_audio("peer", 96000, src, dst)
                )
                try:
                    self.assertEqual(await replies.get(), bridge.REQUEST_WINDOWS)
                    out.write(words(4))
                    self.assertEqual(await replies.get(), bridge.WINDOWS_DOWN)
                    self.negotiate.assert_not_awaited()
                    link.handle = 7
                    self.conn.authenticated = self.conn.encryption = True
                    out.write(words(1))
                    self.assertEqual(await replies.get(), 895)
                    out.write(words(0))
                    self.assertEqual(await replies.get(), 0)
                finally:
                    out.close()
                    await task
            self.assertEqual(self.events.count("HCI up"), 1)
            self.conn.disconnect.assert_not_called()

    async def test_cancel_stalled_media_stage_does_not_wait_for_timeout(self):
        await self.check_stalled_stage("negotiate")
        await self.check_stalled_stage("start")
        self.conn.disconnect.assert_not_called()

    async def check_stalled_stage(self, stage):
        started = asyncio.Event()
        finished = asyncio.Event()

        async def stall(*args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                finished.set()

        self.negotiate.side_effect = stall if stage == "negotiate" else None
        self.ep.start.side_effect = stall if stage == "start" else None
        reader, writer = os.pipe()
        with (
            os.fdopen(reader, "rb") as src,
            os.fdopen(writer, "wb", buffering=0) as out,
            patch.object(sys, "stdin", Mock(buffer=src)),
        ):
            replies = asyncio.Queue()
            dst = Mock(
                write=lambda data: replies.put_nowait(
                    bridge.read_word(io.BytesIO(data))
                )
            )
            task = asyncio.create_task(bridge.resident_audio("peer", 96000, src, dst))
            try:
                await asyncio.wait_for(started.wait(), 1)
                out.write(words(4))
                self.assertEqual(
                    await asyncio.wait_for(replies.get(), 2), bridge.MEDIA_LOST
                )
                self.assertTrue(finished.is_set())
                self.assertNotIn("audio up", self.events)
            finally:
                out.close()
                if not finished.is_set():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_cancel_racing_mtu_or_failed_start(self):
        self.radio.media.wait_connected.side_effect = [
            TimeoutError(),
            self.conn,
            self.conn,
        ]
        replies = await self.run_commands(words(1, 4, 1, 4, 1, 0))
        self.assertEqual(replies, [bridge.MEDIA_LOST, 895, 0, 895, 0])
        self.conn.disconnect.assert_not_called()

    async def test_idle_pipe_wait_is_cancellable_and_detects_eof(self):
        reader, writer = os.pipe()
        with (
            os.fdopen(reader, "rb") as src,
            patch.object(sys, "stdin", Mock(buffer=src)),
        ):
            with os.fdopen(writer, "wb", buffering=0) as out:
                waiting = asyncio.create_task(bridge.wait_start(src))
                await asyncio.sleep(0)
                waiting.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiting
                out.write(words(2))
                self.assertEqual(await bridge.wait_start(src), 48000)
            self.assertIsNone(await asyncio.wait_for(bridge.wait_start(src), 1))

    def test_stop_is_invalid_while_idle(self):
        with self.assertRaises(ValueError):
            bridge.read_start(io.BytesIO(words(0)))

    async def test_partial_idle_start_cannot_hide_eof(self):
        reader, writer = os.pipe()
        with (
            os.fdopen(reader, "rb") as src,
            patch.object(sys, "stdin", Mock(buffer=src)),
        ):
            with os.fdopen(writer, "wb") as out:
                out.write(b"\1")
            with self.assertRaises(EOFError):
                await asyncio.wait_for(bridge.wait_start(src), 1)


if __name__ == "__main__":
    unittest.main()
