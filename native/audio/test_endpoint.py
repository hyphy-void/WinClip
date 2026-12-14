"""Host-only tests. No driver installation or real device selection."""

import asyncio
import struct
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from native.audio import endpoint


class EndpointTests(unittest.TestCase):
    def test_windows_default_mix_format(self):
        inf = Path(__file__).with_name("L2hcAudio.inf").read_text()
        (line,) = (s for s in inf.splitlines() if "%OEMFormat%" in s)
        blob = bytes.fromhex(line.split("%OEMFormat%,1,")[1].replace(",", " "))
        self.assertEqual(len(blob), 48)
        self.assertEqual(
            struct.unpack_from("<IIHHIIHHHHI", blob),
            (65, 40, 65534, 2, endpoint.RATE, endpoint.RATE * 8, 8, 32, 22, 24, 3),
        )
        self.assertEqual(blob[32:], bytes.fromhex("0100000000001000800000aa00389b71"))

    def test_route_restores_after_failure_but_respects_user_switch(self):
        roles = endpoint.ERole
        defaults = {roles.eConsole: "a", roles.eMultimedia: "b"}

        def current(_, role):
            return SimpleNamespace(GetId=lambda: defaults[roles(role)])

        def change(device, selected):
            for role in selected:
                defaults[role] = device

        with patch.object(endpoint, "AudioUtilities") as api:
            api.GetDeviceEnumerator.return_value.GetDefaultAudioEndpoint.side_effect = (
                current
            )
            api.SetDefaultDevice.side_effect = change
            with self.assertRaises(ConnectionError), endpoint._route("virtual"):
                self.assertEqual(set(defaults.values()), {"virtual"})
                defaults[roles.eConsole] = "user"
                raise ConnectionError()
            self.assertEqual(defaults, {roles.eConsole: "user", roles.eMultimedia: "b"})

    def test_muted_loopback_can_contain_full_scale_pcm(self):
        volume = MagicMock()
        volume.GetMute.side_effect = [True] + [False] * 11
        volume.GetMasterVolumeLevelScalar.return_value = 1
        source = MagicMock()
        source.recorder.return_value.__enter__.return_value.record.return_value = (
            np.ones((960, 2))
        )
        with (
            patch.object(endpoint, "speaker"),
            patch.object(endpoint, "_volume", return_value=volume),
            patch.object(endpoint, "_loopback", return_value=source),
        ):
            stream = endpoint.frames(threading.Event())
            for _ in range(10):
                self.assertEqual(next(stream), bytes(5760))
            self.assertTrue(any(next(stream)))
            volume.GetMasterVolumeLevelScalar.return_value = 0
            self.assertFalse(any(next(stream)))
            stream.close()

    def test_select(self):
        first = SimpleNamespace(id="one", name="Speaker (L2HC Audio)")
        second = SimpleNamespace(id="two", name="L2HC Audio")
        real = SimpleNamespace(id="real", name="Desktop Audio")
        with patch("soundcard.all_speakers", return_value=[first, real]):
            self.assertIs(endpoint.speaker(), first)
            for name in ("real", "stale"):
                with self.assertRaises(RuntimeError):
                    endpoint.speaker(name)
        with patch("soundcard.all_speakers", return_value=[first, second]):
            with self.assertRaises(RuntimeError):
                endpoint.speaker()
            self.assertIs(endpoint.speaker("two"), second)
        localized = SimpleNamespace(id="cn", name="扬声器 (2- L2HC Audio)")
        with patch("soundcard.all_speakers", return_value=[localized]):
            self.assertIs(endpoint.speaker(), localized)
        with (
            patch("soundcard.all_speakers", return_value=[real]),
            self.assertRaises(RuntimeError),
        ):
            endpoint.speaker()
        for source in [
            SimpleNamespace(isloopback=False, id="one"),
            SimpleNamespace(isloopback=True, id="real"),
        ]:
            with (
                patch("soundcard.get_microphone", return_value=source),
                self.assertRaises(RuntimeError),
            ):
                endpoint._loopback(first)

    def test_pcm(self):
        mic = MagicMock()
        recorder = mic.recorder.return_value.__enter__.return_value
        recorder.record.return_value = np.array([[1, -1]] * 960, dtype="f")
        with (
            patch.object(endpoint, "speaker"),
            patch.object(
                endpoint,
                "_volume",
                return_value=SimpleNamespace(
                    GetMute=lambda: False, GetMasterVolumeLevelScalar=lambda: 0.5
                ),
            ),
            patch.object(endpoint, "_loopback", return_value=mic),
        ):
            it = endpoint.frames(threading.Event(), gain=0.5)
            self.assertEqual(next(it), bytes.fromhex("ffff3f0100c0") * 960)
            it.close()
        mic.recorder.assert_called_once_with(96000, channels=2, blocksize=960)
        mic.recorder.return_value.__exit__.assert_called_once()

    def test_half_rate(self):
        converter = endpoint.HalfRate()
        data = np.sin(
            2 * np.pi * np.arange(1920)[:, None] * np.array([1000, 30000]) / 96000
        )
        out = np.vstack([converter.convert(part) for part in np.split(data, 2)])
        self.assertEqual(out.shape, (960, 2))
        self.assertLess(abs(out[64:, 1]).max(), 0.001)
        np.testing.assert_allclose(out[64:, 0], data[64:-64:2, 0], atol=0.001)

    def test_async_source(self):
        done = threading.Event()

        def fake(stop, gain, endpoint_id, auto_route, rate):
            self.assertEqual(gain, 0.5)
            self.assertEqual(endpoint_id, "a")
            yield bytes(5760)
            stop.wait(1)
            done.set()

        async def run():
            source = endpoint.async_frames(0.5, "a")
            self.assertEqual(len(await anext(source)), 5760)
            await source.aclose()

        with patch.object(endpoint, "frames", fake):
            asyncio.run(run())
        self.assertTrue(done.is_set())

    def test_analyst(self):
        t = np.arange(96000)[:, None] / 96000
        signal = np.sin(2 * np.pi * t * np.array([440, 870])) * 0.025
        endpoint._check_tones(signal)
        for bad in (
            signal[:, ::-1],
            signal * 0,
            np.sin(2 * np.pi * t * np.array([3000, 3000])),
        ):
            with self.assertRaises(RuntimeError):
                endpoint._check_tones(bad)
