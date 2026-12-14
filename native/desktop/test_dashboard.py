"""Run real Qt controls without exposing a window or touching user settings."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from native import session
from native.desktop import dashboard, monitor, preferences, tray


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_settings(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(session, "HOME", Path(folder)),
        ):
            for rate, choices in preferences.PROFILES.items():
                for mode in choices:
                    s = preferences.Settings(rate, mode, "深色")
                    s.save()
                    self.assertEqual(s, preferences.Settings.load())
                    _, args = session.parse(s.flags())
                    self.assertEqual(args.gain, 1.0)
                    self.assertEqual((args.rate, args.adaptive), (rate, mode == "auto"))
            (session.HOME / "preferences.json").write_text(
                '{"rate":48000,"bitrate":"auto"}'
            )
            self.assertEqual(preferences.Settings.load(), preferences.Settings())

    def test_window(self):
        controller = MagicMock()
        controller.icon_path = tray.Tray.icon_path
        controller.settings = preferences.Settings()
        controller.snapshot = ("stock", 0, 0)
        controller.status.return_value = "未启用 L2HC 驱动"
        controller.next_action = None
        controller.history = monitor.History()
        with (
            patch.object(dashboard.endpoint, "speaker", side_effect=RuntimeError),
            patch.object(preferences.Settings, "save"),
        ):
            view = dashboard.Dashboard(controller, Path("missing.exe"), lambda: False)
            view.next_read = time.monotonic() + 600
            for w in (view.main, view.quick):
                w.setAttribute(Qt.WA_DontShowOnScreen)
                self.addCleanup(w.deleteLater)
                self.addCleanup(w.hide)
            view.show()
            self.assertFalse(view.volume.isEnabled())
            view.flip()
            self.assertFalse(view.driver.isEnabled())
            controller.devices.return_value = []
            view.tool = Path(__file__)
            view.refresh()
            self.assertTrue(view.driver.isEnabled())
            self.assertEqual(view.driver.text(), "安装驱动…")
            view.appearance.setCurrentText("深色")
            self.assertTrue(view.dark)
            view.sample.setCurrentIndex(view.sample.findData(48000))
            self.assertEqual(view.bitrate.count(), 1)
            self.assertEqual(view.bitrate.currentData(), "320")
            view.apply_button.click()
            self.assertEqual(
                controller.settings, preferences.Settings(48000, "320", "深色")
            )
            controller.stop.assert_called_once_with("restart")
            self.assertFalse(view.main.grab().isNull())
            view.popup()
            self.assertTrue(view.quick.isVisible())

    def test_selection(self):
        with self.assertRaises(ValueError):
            tray.drivers("deploy", "0123456789AB extra")
        with (
            patch.object(preferences, "targets", return_value=["a", "b"]),
            patch.object(preferences.subprocess, "check_output") as call,
        ):
            self.assertIsNone(preferences.battery(Path(__file__)))
            call.assert_not_called()
