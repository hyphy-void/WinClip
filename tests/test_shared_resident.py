"""Offline fixtures for the resident observer. No device enumeration or audio I/O."""

import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

probe = runpy.run_path(Path(__file__).with_name("shared-resident.py"))
USB = [(2, "usbip://127.0.0.1:64017/1856-123456789")]


class ResidentTests(unittest.TestCase):
    def test_bluetooth_output_label(self):
        devices = [
            SimpleNamespace(id=i, name=name, channels=2)
            for i, name in enumerate(
                [
                    "HUAWEI FreeClip 2 (L2HC)",
                    "耳机 (HUAWEI FreeClip 2 Hands-Free)",
                    "Other (L2HC)",
                    "HUAWEI FreeClip 2 (2- L2HC)",
                    "HUAWEI FreeClip (L2HC)",
                    "HUAWEI FreeClip 1 (L2HC)",
                    "HUAWEI FreeClip 20 (L2HC)",
                ]
            )
        ]
        sc = SimpleNamespace(
            all_speakers=lambda: devices, default_speaker=lambda: devices[0]
        )
        args = SimpleNamespace(bluetooth_id="1209:0001", audio_id="1209:0002")
        with (
            patch("subprocess.check_output", return_value=b""),
            patch("subprocess.CREATE_NO_WINDOW", 0, create=True),
        ):
            self.assertEqual(probe["snapshot"](sc, args)[1], [0, 3, 4, 5])

    def test_only_local_matching_hci(self):
        report = """Imported USB devices
====================
Port 01: device in use at High Speed(480Mbps)
         unknown vendor : unknown product (1209:0002)
           -> usbip://127.0.0.1:64016/1855-123456788
Port 02: device in use at Full Speed(12Mbps)
         unknown vendor : unknown product (1209:0001)
           -> usbip://127.0.0.1:64017/1856-123456789
           -> remote bus/dev: 1856/123456789
Port 03: device in use at Full Speed(12Mbps)
         unknown vendor : unknown product (1209:0001)
           -> usbip://192.0.2.3:64017/1856-123456789
"""
        self.assertEqual(probe["ports"](report.replace("\n", "\r\n"), "1209:0001"), USB)

    @patch("builtins.print")
    def test_restarts_only_counted_during_pilot(self, _):
        devices = probe["Devices"]()
        active = ["bose"], ["winclip"], USB, [(1, "audio")], "bose"
        devices.observe(([], ["winclip"], USB, [], "other"))
        self.assertIsNone(devices.first)
        devices.observe(active)
        devices.observe(active)
        ready = b"Audio route ready in 150 ms"
        devices.log([ready, b"USB engine idle pid=100", ready, ready])
        self.assertTrue(devices.stable)
        self.assertEqual(devices.restarts, 1)
        for state in [
            ([], *active[1:]),
            (["other"], *active[1:]),
            (active[0], [], *active[2:]),
            (*active[:2], [(3, USB[0][1])], *active[3:]),
            (*active[:2], [(2, USB[0][1] + "0")], *active[3:]),
            (*active[:3], [], "bose"),
            (*active[:4], "winclip"),
        ]:
            devices = probe["Devices"]()
            devices.observe(active)
            devices.observe(state)
            devices.observe(active)
            self.assertFalse(devices.stable)

    def test_pilot_gaps_and_phase(self):
        common = np.random.default_rng(11).normal(0, 0.05, (probe["BLOCK"], 1))
        projection = probe["projection"](probe["PILOT"] + common)
        self.assertAlmostEqual(abs(projection), 0.002)
        signal = [0j] * 10 + [projection] * 90
        stats = probe["analyze"](signal)
        self.assertEqual((stats["phase_jumps"], stats["gap_count"]), (0, 0))
        signal[50:53] = [0j] * 3
        signal[60] *= 0.1
        signal[80:] = [-projection] * 20
        stats = probe["analyze"](signal)
        self.assertEqual(stats["gaps_start_duration_ms"], [(1000, 60), (1200, 20)])
        self.assertEqual(stats["phase_jump_ms"], [1600])

    def test_no_unconfirmed_pass(self):
        for invalid in [[], [0j] * 100, [1j, -1j] * 50]:
            with self.assertRaises(RuntimeError):
                probe["analyze"](invalid)


if __name__ == "__main__":
    unittest.main()
