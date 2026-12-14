"""Exercise tray actions without changing the real registry or audio endpoint."""

import unittest
from unittest.mock import MagicMock, patch

from native.desktop import tray


class TrayTests(unittest.TestCase):
    def test_deploy_and_revert_without_existing_endpoint(self):
        with (
            patch.object(tray, "TOOL"),
            patch.object(tray, "endpoint") as audio,
            patch.object(
                tray.shell, "ShellExecuteEx", return_value={"hProcess": MagicMock()}
            ) as launch,
            patch.object(tray.win32event, "WaitForSingleObject"),
            patch.object(tray.win32process, "GetExitCodeProcess", return_value=0),
        ):
            self.assertEqual(tray.drivers("revert"), 0)
            self.assertEqual(launch.call_args.kwargs["lpParameters"], "revert")
            self.assertEqual(tray.drivers("deploy", "010203040506"), 0)
            self.assertEqual(
                launch.call_args.kwargs["lpParameters"], "deploy 010203040506"
            )
            audio.speaker.assert_not_called()

    def test_wait_for_audio_after_deploy(self):
        ui = tray.Tray.__new__(tray.Tray)
        ui.thread = ui.next_action = None
        ui.update = MagicMock()
        with (
            patch.object(tray.session, "devices", return_value=["profile"]),
            patch.object(tray, "endpoint") as audio,
            patch.object(tray.threading, "Thread") as thread,
        ):
            audio.speaker.side_effect = [RuntimeError(), MagicMock(id="mix")]
            ui.start()
            self.assertEqual(ui.snapshot[0], "waiting")
            thread.assert_not_called()
            ui.tick()
            self.assertEqual(ui.output_id, "mix")
            thread.return_value.start.assert_called_once()

    def test_live_state(self):
        ui = tray.Tray.__new__(tray.Tray)
        ui.report("streaming", 960)
        self.assertIn("960 kbps", ui.status())
        ui.report("streaming", 640)
        self.assertIn("640 kbps", ui.status())
        self.assertNotIn("kbps", tray.describe("streaming", 960, 4))
        ui.report("retry")
        self.assertNotIn("kbps", ui.status())

    def test_tray_mute_preserves_volume(self):
        ui = tray.Tray.__new__(tray.Tray)
        device = object()
        with (
            patch.object(tray.endpoint, "speaker", return_value=device),
            patch.object(tray.endpoint, "_volume") as open_volume,
        ):
            volume = open_volume.return_value
            volume.GetMute.return_value = 0
            ui.command(10)
            open_volume.assert_called_once_with(device)
            volume.SetMute.assert_called_once_with(True, None)
            volume.GetMute.return_value = 1
            ui.command(10)
            volume.SetMute.assert_called_with(False, None)
            volume.SetMasterVolumeLevelScalar.assert_not_called()

    def test_login_matches_own_command_only(self):
        with patch.object(tray, "winreg") as reg:
            reg.QueryValueEx.return_value = ("legacy player", 1)
            with self.assertRaises(RuntimeError):
                tray.login(True)
            tray.login(False)
            reg.DeleteValue.assert_not_called()
            reg.QueryValueEx.return_value = (tray.COMMAND, 1)
            self.assertTrue(tray.login())
            tray.login(False)
            reg.DeleteValue.assert_called_once()

    def test_restore_waits_for_worker(self):
        ui = tray.Tray.__new__(tray.Tray)
        ui.thread = MagicMock()
        ui.next_action = "revert"
        ui.update = MagicMock()
        with (
            patch.object(tray.session, "STOP"),
            patch.object(tray, "drivers", return_value=0) as drivers,
            patch.object(tray, "login") as login,
        ):
            ui.thread.is_alive.return_value = True
            ui.tick()
            drivers.assert_not_called()
            ui.thread.is_alive.return_value = False
            ui.tick()
            drivers.assert_called_once_with("revert")
            login.assert_called_once_with(False)
            self.assertEqual(ui.snapshot[0], "stock")
