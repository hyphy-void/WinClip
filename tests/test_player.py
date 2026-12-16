"""Offline player checks. These never change a driver or contact a headset."""

import asyncio
import contextlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
import audio
import bonds
import bridge
import launch
import mt6639
import play
import usb_session


def setUpModule():
    # Keep real Win32 contention semantics without locking a live radio.
    create = launch.win32event.CreateMutex

    def test_mutex(security, owned, name):
        if name == r"Global\WinClip.WinUSB":
            name = rf"Local\WinClip.Test.WinUSB.{os.getpid()}"
        return create(security, owned, name)

    unittest.enterModuleContext(
        patch.object(launch.win32event, "CreateMutex", new=test_mutex)
    )


class BridgeTests(unittest.TestCase):
    def test_shared_usb_waits_only_until_controller_is_readable(self):
        ctx = Mock()
        device = Mock()
        busy, ready = Mock(), Mock()
        ctx.getByVendorIDAndProductID.side_effect = [None, device, device]
        device.open.side_effect = [busy, ready]
        busy.claimInterface.side_effect = mt6639.usb1.USBErrorBusy()
        ready.controlRead.return_value = bytes.fromhex("39660000")
        ready.interruptRead.return_value = bytes.fromhex("000000011000")
        with (
            patch.object(mt6639.usb1, "USBContext") as usb,
            patch.object(mt6639.time, "sleep") as sleep,
        ):
            usb.return_value.__enter__.return_value = ctx
            mt6639.start(wait_ready=True)
        self.assertEqual(sleep.call_count, 2)
        busy.close.assert_called_once()
        busy.controlWrite.assert_not_called()
        ready.controlWrite.assert_called_once()
        ready.close.assert_called_once()

    def test_shared_usb_never_retries_identity_mismatch_or_a_write(self):
        for mismatch in (True, False):
            with (
                self.subTest(mismatch=mismatch),
                patch.object(mt6639.usb1, "USBContext") as usb,
            ):
                device = usb.return_value.__enter__.return_value.getByVendorIDAndProductID.return_value
                handle = device.open.return_value
                handle.controlRead.return_value = (
                    bytes(4) if mismatch else bytes.fromhex("39660000")
                )
                handle.controlWrite.side_effect = mt6639.usb1.USBErrorBusy()
                with self.assertRaises(
                    RuntimeError if mismatch else mt6639.usb1.USBErrorBusy
                ):
                    mt6639.start(wait_ready=True)
                device.open.assert_called_once()
                self.assertEqual(handle.controlWrite.call_count, int(not mismatch))
                handle.close.assert_called_once()

    @patch.object(launch.subprocess, "check_output")
    def test_freeclip_generations(self, probe):
        for name in (b"HUAWEI FreeClip", b"Huawei FreeClip 1", b"HUAWEI FREECLIP 2"):
            with self.subTest(name=name):
                probe.return_value = (
                    b"0011223344ab  remembered   " + name + b"\r\n"
                    b"0011223344AB  connected    " + name + b"\r\n"
                    b"112233445566  connected    HUAWEI FreeClip 20\r\n"
                )
                self.assertEqual(launch.paired(), "00:11:22:33:44:AB")

    @patch.object(launch.subprocess, "check_output")
    def test_freeclip_requires_one_unambiguous_peer(self, probe):
        for output in (
            b"001122334455  connected    HUAWEI FreeClip 2 (L2HC)\n",
            (
                b"001122334455  remembered   HUAWEI FreeClip\n"
                b"112233445566  connected    HUAWEI FreeClip 2\n"
            ),
        ):
            probe.return_value = output
            with self.assertRaisesRegex(RuntimeError, "exactly one"):
                launch.paired()

    def test_installed_task_releases_on_failure_and_can_restore_only(self):
        import threading

        import win32event as event

        transitions = []
        workers = []

        def task():
            name = usb_session.PREFIX
            lease = event.OpenMutex(0x100000, False, name + "Lease")
            ready = event.OpenEvent(2, False, name + "Ready")
            done = event.OpenEvent(2, False, name + "Done")
            if event.WaitForSingleObject(lease, 0) == event.WAIT_TIMEOUT:
                transitions.append("assign")
                event.SetEvent(ready)
                if event.WaitForSingleObject(lease, 5000) != event.WAIT_OBJECT_0:
                    return
            transitions.append("restore")
            event.SetEvent(done)

        def start(verb):
            self.assertEqual(verb, "run")
            workers.append(threading.Thread(target=task))
            workers[-1].start()

        with (
            patch.object(usb_session, "PREFIX", f"Local\\WinClip.Test.{os.getpid()}."),
            patch.object(usb_session, "invoke", side_effect=start),
            patch.object(launch, "admin") as admin,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "link lost"),
                usb_session.session(),
            ):
                with (
                    self.assertRaisesRegex(RuntimeError, "already active"),
                    usb_session.session(),
                ):
                    self.fail("concurrent lease")
                raise RuntimeError("link lost")
            workers[-1].join()
            with usb_session.session(restore_only=True):
                pass
            workers[-1].join()
            admin.assert_not_called()
        self.assertEqual(transitions, ["assign", "restore", "restore"])

    def setUp(self):
        self.packets = list(play.media_packets(bytes(1200), 895, 65535, 960))
        self.src = io.BytesIO(
            b"".join(struct.pack("<H", len(p)) + p for p in self.packets)
        )
        self.dst = io.BytesIO()
        self.acl = SimpleNamespace(pending=0)
        self.conn = SimpleNamespace(
            handle=7,
            device=SimpleNamespace(
                connections={}, host=SimpleNamespace(acl_packet_queue=self.acl)
            ),
        )
        self.conn.device.connections[7] = self.conn
        self.stream = Mock(
            state=play.avdtp.State.STREAMING,
            rtp_channel=Mock(peer_mtu=895),
            open=AsyncMock(),
            start=AsyncMock(),
            stop=AsyncMock(),
            close=AsyncMock(),
        )

    def test_desktop_handshake_and_eof(self):
        sent = []

        async def complete(handle):
            self.assertEqual(handle, self.conn.handle)
            self.acl.pending -= 3

        self.acl.drain = AsyncMock(side_effect=complete)

        def send(data):
            self.stream.start.assert_awaited_once()
            self.assertEqual(self.dst.getvalue()[:2], struct.pack("<H", 895))
            sent.append(data)
            self.acl.pending += 3

        self.stream.rtp_channel.write.side_effect = send
        proto = Mock(create_stream=AsyncMock(return_value=self.stream))
        info = play.V2 + bytes.fromhex("02140160")
        link = (self.conn, proto, object(), info)
        with patch.object(
            play, "connection", return_value=contextlib.nullcontext(link)
        ):
            asyncio.run(bridge.stream_audio("peer", 96000, self.src, self.dst))
        self.assertEqual(sent, self.packets)
        self.assertEqual(self.acl.drain.await_count, 2)
        self.assertEqual(self.acl.pending, 0)
        self.assertEqual(self.dst.getvalue(), struct.pack("<HHH", 895, 3, 6))
        self.stream.stop.assert_awaited_once()
        self.stream.close.assert_awaited_once()

    def test_stalled_final_packets_are_reported(self):
        self.acl.pending = 3
        self.acl.drain = AsyncMock(side_effect=TimeoutError)
        with self.assertRaisesRegex(RuntimeError, "ACL drain timed out: 3 pending"):
            asyncio.run(bridge.forward(self.conn, self.stream, self.src, self.dst))

    def test_invalid_packets(self):
        self.assertIsNone(bridge.read_packet(io.BytesIO(), 895))
        for data in [b"\x01", self.src.getvalue()[:20]]:
            with self.assertRaises(EOFError):
                bridge.read_packet(io.BytesIO(data), 895)
        for data in [b"\0\0", struct.pack("<H", 896), b"\x0e\0" + bytes(14)]:
            with self.assertRaises(ValueError):
                bridge.read_packet(io.BytesIO(data), 895)

    def test_desktop_cancellation_before_connection(self):
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as src:
            with os.fdopen(writer, "wb"):
                self.assertTrue(bridge.desktop_present(src))
            self.assertFalse(bridge.desktop_present(src))

    def test_resident_survives_transient_congestion(self):
        # Two-fragment frames. Credits stop temporarily then recover between
        # fragments. Never send a continuation without its first fragment.
        self.stream.rtp_channel.state = bridge.l2cap.ClassicChannel.State.OPEN
        self.acl.pending = 101
        self.src = io.BytesIO(self.src.getvalue() * 2 + b"\0\0")
        self.stream.rtp_channel.write.side_effect = lambda _: setattr(
            self.acl, "pending", self.acl.pending + 1
        )

        def reply(dst, value):
            bridge_reply(dst, value)
            if dst.tell() in (4, 10):
                self.acl.pending = 0

        bridge_reply = bridge.send_word
        with patch.object(bridge, "send_word", side_effect=reply):
            result = asyncio.run(
                bridge.forward(
                    self.conn, self.stream, self.src, self.dst, resident=True
                )
            )
        self.assertEqual(result, 0)
        self.assertEqual(
            self.dst.getvalue(),
            struct.pack("<5H", 895, 100 | bridge.SKIPPED_FRAME, 0, 1, 2),
        )
        self.assertEqual(
            [c.args[0] for c in self.stream.rtp_channel.write.call_args_list],
            self.packets,
        )

    def test_resident_recovers_only_media_on_stall_or_link_loss(self):
        self.stream.rtp_channel.state = bridge.l2cap.ClassicChannel.State.OPEN
        self.acl.pending = 40
        self.src = io.BytesIO(self.src.getvalue() * 2)
        with patch.object(bridge, "time", Mock(monotonic=Mock(side_effect=[0, 5]))):
            result = asyncio.run(
                bridge.forward(
                    self.conn, self.stream, self.src, self.dst, resident=True
                )
            )
        self.assertEqual(result, bridge.MEDIA_LOST)
        self.assertEqual(
            self.dst.getvalue(), struct.pack("<3H", 895, 40 | bridge.SKIPPED_FRAME, 40)
        )
        self.conn.device.connections.clear()
        self.src.seek(0)
        self.assertEqual(
            asyncio.run(
                bridge.forward(
                    self.conn, self.stream, self.src, self.dst, resident=True
                )
            ),
            bridge.MEDIA_LOST,
        )
        self.stream.rtp_channel.write.assert_not_called()

    def test_no_ack_on_link_loss_or_congestion(self):
        self.conn.device.connections.clear()
        with self.assertRaisesRegex(RuntimeError, "stream ended"):
            asyncio.run(bridge.forward(self.conn, self.stream, self.src, self.dst))
        self.stream.rtp_channel.write.assert_not_called()
        self.conn.device.connections[7] = self.conn
        self.acl.pending = 101
        with self.assertRaisesRegex(RuntimeError, "Congested"):
            asyncio.run(bridge.forward(self.conn, self.stream, self.src, self.dst))
        self.assertEqual(self.dst.getvalue(), struct.pack("<HH", 895, 895))

    def test_check_is_read_only_and_restore_is_exclusive(self):
        with (
            patch.object(launch, "admin") as admin,
            patch.object(launch, "preflight") as preflight,
            patch.object(launch, "restore") as restore,
            patch.object(sys, "argv", ["bridge.py", "--check"]),
        ):
            bridge.main()
            preflight.assert_called_once()
            sys.argv[-1] = "--restore"
            with (
                launch.exclusive(),
                self.assertRaisesRegex(RuntimeError, "already running"),
            ):
                bridge.main()
            admin.assert_not_called()
            restore.assert_not_called()

    def test_crashed_bridge_waits_for_the_old_task_without_taking_over(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launch, "RECOVERY", Path(tmp) / "restore.json"),
            patch.object(usb_session, "installed", return_value=True),
            patch.object(
                usb_session,
                "session",
                side_effect=[
                    usb_session.SessionBusy(),
                    contextlib.nullcontext(),
                ],
            ) as session,
            patch.object(launch, "verify_restored") as verify,
            patch.object(launch.time, "sleep"),
        ):
            launch.RECOVERY.write_text("{}")
            launch.restore()
            self.assertEqual(session.call_count, 2)
            self.assertTrue(
                all(c.kwargs == {"restore_only": True} for c in session.call_args_list)
            )
            verify.assert_called_once_with({})

    def test_exit_only_accepts_the_original_running_driver_and_stops_there(self):
        previous = {
            "service": "BTHUSB",
            "inf_name": "oem9.inf",
            "inf_section": "Vendor.NT",
            "version": "1.2",
            "provider": "Vendor",
            "description": "Bluetooth",
        }
        record = {
            "instance_id": launch.TARGET + "TEST",
            "previous": previous,
            "peer": "test",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launch, "RECOVERY", Path(tmp) / "restore.json"),
            patch.object(launch, "read") as read,
            patch.object(launch.subprocess, "run") as probe,
            patch.object(launch.time, "sleep"),
        ):
            launch.RECOVERY.touch()
            for key in ("service", "inf_name", "inf_section", "provider", "version"):
                with self.subTest(key=key):
                    read.return_value = {
                        "state": {
                            "driver": previous | {key: "other"},
                            "status": {"started": True},
                        }
                    }
                    with self.assertRaises(RuntimeError):
                        launch.verify_restored(record)
                    self.assertTrue(launch.RECOVERY.exists())
            read.side_effect = [
                subprocess.CalledProcessError(1, "state"),
                {"state": {"status": {"started": False}}},
                {"state": {"driver": previous, "status": {"started": True}}},
            ]
            launch.verify_restored(record)
            self.assertFalse(launch.RECOVERY.exists())
            probe.assert_not_called()

    def test_failure_after_assignment_restores_original_driver(self):
        instance = launch.TARGET + "TEST"
        previous = {"service": "BTHUSB", "inf_name": "test.inf", "description": "test"}
        record = {
            "instance_id": instance,
            "previous": previous,
            "peer": "peer",
            "sync": False,
        }
        active = {"state": {"kind": "winusb"}}
        restored = {"state": {"driver": previous, "status": {"started": True}}}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launch, "HOME", Path(tmp)),
            patch.object(launch, "RECOVERY", Path(tmp) / "restore.json"),
            patch.object(launch, "preflight", return_value=record),
            patch.object(launch, "admin", return_value=0) as admin,
            patch.object(launch, "read", side_effect=[active, active, restored]),
            patch.object(
                launch.subprocess, "run", return_value=Mock(stdout=b"peer  connected")
            ),
            patch.object(launch.time, "sleep"),
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "USB lost"),
                launch.winusb() as peer,
            ):
                self.assertEqual(peer, "peer")
                self.assertEqual(json.loads(launch.RECOVERY.read_bytes()), record)
                raise RuntimeError("USB lost")
            self.assertFalse(launch.RECOVERY.exists())
            self.assertEqual(admin.call_count, 2)
            admin.assert_called_with(
                "restore", instance, "--previous", "@" + str(launch.RECOVERY)
            )


class PlayerTests(unittest.TestCase):
    def test_echo(self):
        self.assertEqual(play.crc(b"123456789"), bytes.fromhex("e8fe"))
        request = play.frame(5, 1, play.tlv(9, play.PROFILE))
        self.assertEqual(
            play.response(request), play.frame(5, 1, play.tlv(9, play.PROFILE), 0xF3)
        )
        self.assertIsNone(play.response(request[:-1]))
        self.assertIsNone(play.response(play.frame(5, 1, b"\x09\xff\xff")))
        self.assertEqual(
            play.fields(play.tlv(1, b"one") + play.tlv(2, b"two")),
            {1: b"one", 2: b"two"},
        )

    def test_loopback_layout_and_encoder(self):
        stereo = np.asfortranarray(np.array([[0.5, -0.5]] * 480))
        pcm = audio.pcm24(stereo)
        self.assertEqual(pcm[:6], bytes.fromhex("ffff3f0100c0"))
        with contextlib.closing(audio.Encoder(48000)) as enc:
            self.assertEqual(len(enc.encode(pcm)), 400)
            with self.assertRaises(RuntimeError):
                enc.encode(pcm[:-1])

    def test_v2_stereo_boundary(self):
        for kbps in (320, 640, 960):
            bits = kbps * 10
            right = 7 + (bits - 7) // 2
            with contextlib.closing(audio.Encoder(96000, kbps)) as enc:
                for i in (0, 52, 53):
                    data = enc.encode(audio.test_frame(i, 96000, True))
                    self.assertEqual(len(data), bits // 8)
                    frame = "".join(f"{byte:08b}" for byte in data)
                    self.assertEqual(frame[:7], "0111111")
                    # Identical channels must have matching control and scale factors.
                    self.assertEqual(frame[7:87], frame[right : right + 80])
                    if i == 0:
                        self.assertEqual(data[:8].hex(), "7e00107fffffffff")

    def test_adaptive(self):
        args = play.options(["peer", "--bitrate", "auto"])
        self.assertEqual((args.rate, args.bitrate, args.warmup), (96000, 960, 10))
        self.assertTrue(args.adaptive)
        self.assertFalse(play.options(["peer"]).adaptive)
        abr = play.AdaptiveBitrate(1000)
        for _ in range(999):
            self.assertEqual(abr.observe(2), 640)
        self.assertEqual(abr.observe(2), 960)
        for pending in [12, 14, 11, 12, 13, 14, 15]:
            self.assertEqual(abr.observe(pending), 960)
        self.assertEqual(abr.observe(16), 640)
        for pending in [2] * 1499 + [6] + [1] * 1499:
            self.assertEqual(abr.observe(pending), 640)
        self.assertEqual(abr.observe(1), 960)
        self.assertEqual(abr.observe(24), 640)
        self.assertEqual((abr.drops, abr.recoveries), (2, 1))

    def test_repeat_congestion(self):
        abr = play.AdaptiveBitrate(0)
        # First two short high-rate intervals from the FreeClip 2 soak.
        for high, hold in [
            (0, 1500),
            (1790, 3000),
            (395, 4500),
            (1, 6000),
            (1, 6000),
            (4500, 1500),
        ]:
            for _ in range(high):
                self.assertEqual(abr.observe(2), 960)
            self.assertEqual(abr.observe(24), 640)
            self.assertEqual(abr.remaining, hold)
            for _ in range(hold - 1):
                self.assertEqual(abr.observe(2), 640)
            self.assertEqual(abr.observe(2), 960)
        self.assertEqual((abr.drops, abr.recoveries), (6, 6))

    def test_clustered_bursts(self):
        # Use the six observed downshift times, with synthetic five-frame bursts.
        # The measured 5 s snapshots cannot reconstruct per-frame queue depths.
        bursts = (158235, 161532, 164246, 171909, 175305, 180977)
        busy = {t - i for t in bursts for i in range(5)}
        abr = play.AdaptiveBitrate(0)
        changes = []
        for frame in range(bursts[0] - 4, bursts[-1] + 6001):
            rate = abr.rate
            if abr.observe(13 if frame in busy else 2) < rate:
                changes.append(frame)
        self.assertEqual(changes, [158235, 161532, 171909, 175305, 180977])
        self.assertEqual(abr.rate, 960)

    def test_adaptive_packets(self):
        # Exercise a full congestion/recovery cycle with the real DLL.
        abr = play.AdaptiveBitrate(0)
        sequence = 65534
        with contextlib.closing(audio.Encoder(96000, 960)) as enc:
            for i, (pending, expected) in enumerate(
                [(2, 960), (24, 640), (1, 640), (1, 960)]
            ):
                if i == 3:
                    for _ in range(1498):
                        self.assertEqual(abr.observe(1), 640)
                previous = abr.rate
                rate = abr.observe(pending)
                self.assertEqual(rate, expected)
                if rate != previous:
                    enc.set_bitrate(rate)
                data = enc.encode(audio.test_frame(60 + i, 96000, True))
                packets = list(play.media_packets(data, 895, sequence, i * 960))
                self.assertEqual(len(packets), 2 if expected == 960 else 1)
                self.assertEqual(len(data), expected * 10 // 8)
                for packet in packets:
                    self.assertEqual(
                        int.from_bytes(packet[2:4], "big"), sequence % 65536
                    )
                    self.assertEqual(int.from_bytes(packet[4:8], "big"), i * 960)
                    sequence += 1

    def test_source_gain(self):
        self.assertEqual(play.options(["peer"]).gain, 0.25)
        self.assertEqual(play.options(["peer", "--source", "tone"]).gain, 0.30)
        self.assertEqual(
            play.options(["peer", "--source", "tone", "--gain", "0"]).gain, 0
        )

    def test_rate_switch_preserves_overlap(self):
        pcm = audio.test_frame(60, 96000, True, 0.30)
        self.assertEqual(audio.test_frame(60, 96000, True, 0), bytes(5760))
        with (
            contextlib.closing(audio.Encoder(96000, 640)) as enc,
            contextlib.closing(audio.Encoder(96000, 960)) as ref,
        ):
            self.assertEqual(len(enc.encode(pcm)), 800)
            ref.encode(pcm)
            enc.set_bitrate(960)
            self.assertEqual(enc.encode(bytes(5760)), ref.encode(bytes(5760)))

    def test_rtp_fragments(self):
        for size, lengths in ((800, [813]), (880, [893]), (1200, [613, 613])):
            data = bytes(i % 256 for i in range(size))
            packets = list(play.media_packets(data, 895, 65535, 2**32 + 960))
            self.assertEqual(list(map(len, packets)), lengths)
            self.assertEqual(b"".join(p[13:] for p in packets), data)
            for i, packet in enumerate(packets):
                self.assertEqual(packet[:2], bytes.fromhex("8060"))
                self.assertEqual(
                    int.from_bytes(packet[2:4], "big"), (65535 + i) % 65536
                )
                self.assertEqual(int.from_bytes(packet[4:8], "big"), 960)
                self.assertEqual(packet[12], int(i == 0))
        with self.assertRaises(ValueError):
            list(play.media_packets(b"x", 13, 0, 0))

    def test_wave_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            for width in (2, 3, 4):
                p = Path(tmp) / "tone.wav"
                with wave.open(str(p), "wb") as w:
                    w.setparams((1, width, 48000, 0, "NONE", ""))
                    w.writeframes((b"\0" * (width - 1) + b"\x40") * 481)
                packets = list(audio.wave_input(p, 48000, 1))
                self.assertEqual(len(packets), 2)
                self.assertEqual(
                    packets[1], bytes.fromhex("ffff3fffff3f") + bytes(479 * 6)
                )

    def test_restore_on_error(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(launch, "HOME", Path(tmp)))
            stack.enter_context(
                patch.object(launch, "RECOVERY", Path(tmp) / "restore.json")
            )
            stack.enter_context(
                patch.object(launch, "paired", return_value="00:11:22:33:44:55")
            )
            stack.enter_context(patch.object(launch, "target", return_value="test"))
            stack.enter_context(
                patch.object(
                    launch,
                    "read",
                    return_value={
                        "state": {
                            "driver": {"service": "BTHUSB"},
                            "status": {"started": True},
                        }
                    },
                )
            )
            stack.enter_context(
                patch.object(
                    launch, "admin", side_effect=RuntimeError("mock interruption")
                )
            )
            restore = stack.enter_context(patch.object(launch, "restore"))
            with self.assertRaisesRegex(RuntimeError, "mock interruption"):
                launch.run(type("Test", (), {"restore": False}), [])
            restore.assert_called_once()

    def test_bond_scope(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(bonds, "DB", Path(tmp) / "test.dpapi"),
            patch.object(bonds, "HOME", Path(tmp)),
        ):
            store = bonds.Bonds("radio/P")
            data = {"radio/P": {"peer/P": {"link_key": {"value": "test-only"}}}}
            asyncio.run(store.save(data))
            self.assertNotIn(b"test-only", bonds.DB.read_bytes())
            self.assertEqual(bonds.read_db(), data)
            self.assertIsNone(bonds.sync_record("RADIO", "OTHER"))
            self.assertIsNone(bonds.sync_record("OTHER", "PEER"))
            self.assertEqual(len(bonds.sync_record("RADIO", "PEER")["keys"]), 1)


if __name__ == "__main__":
    unittest.main()
