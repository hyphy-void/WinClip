"""Offline player checks. These never change a driver or contact a headset."""

import asyncio
import contextlib
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
import audio
import bonds
import launch
import play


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
