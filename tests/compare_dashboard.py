"""Compare the displayed content and window sizes of both Qt dashboards."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QWidget

from native.desktop import dashboard, monitor, preferences, tray

app = QApplication([])
t = MagicMock()
t.icon_path = tray.Tray.icon_path
t.settings = preferences.Settings()
t.snapshot = ("streaming", 960, 0)
t.status.return_value = "L2HC 已启用   ·   960 kbps"
t.next_action = None
t.history = monitor.History()
t.devices.return_value = ["profile"]
v = MagicMock()
v.GetMasterVolumeLevelScalar.return_value = 0.56
v.GetMute.return_value = False
with (
    patch.object(dashboard.endpoint, "speaker"),
    patch.object(dashboard.endpoint, "_volume", return_value=v),
    patch.object(dashboard.time, "monotonic", return_value=200.0),
    patch.object(preferences.Settings, "save"),
):
    d = dashboard.Dashboard(t, Path(__file__), lambda: False)
    d.next_read = 999
    d.power = 80
    for w in [d.main, d.quick]:
        w.setAttribute(Qt.WA_DontShowOnScreen)
    for i in range(401):
        t.history.append(
            SimpleNamespace(
                stamp=100 + i / 4,
                frames=(i + 1) * 25,
                rate=640 if i < 40 or 160 <= i < 220 else 960,
                high=7519,
                down=1,
                up=1,
                peak=12,
                pending=2,
                late=0,
                drops=0,
                remaining=0,
            )
        )
    d.show()
    for dark in [False, True]:
        theme = ["light", "dark"][dark]
        # The Rust player exposes one Bluetooth action per surface.
        for page, button in [
            ("home", "断开耳机"),
            ("quick", "断开耳机"),
            ("disconnected", "连接耳机"),
            ("waiting", "连接耳机"),
        ]:
            labels = QImage(f"build/rust-{theme}-{page}.png").text("controls").splitlines()
            if labels.count(button) != 1 or any(t in labels for t in ("暂停 L2HC", "恢复 L2HC", "跟随系统蓝牙")):
                raise AssertionError(f"Unexpected connection action on {theme}-{page}: {labels}")
            if page in ("quick", "waiting") and "退出服务" in labels:
                raise AssertionError("Quick panel must not offer exit")
            if ("断开耳机" in labels) != (page in ("home", "quick")):
                raise AssertionError(f"Unexpected Bluetooth action on {theme}-{page}: {labels}")
        for page, expected_text in [("warmup", "640 kbps"), ("previous", "上次会话")]:
            image = QImage(f"build/rust-{theme}-{page}.png")
            labels = image.text("controls").splitlines()
            if expected_text not in labels or any(
                text in label
                for label in labels
                for text in ("秒后升档", "最近 2 分钟", "当前会话")
            ):
                raise AssertionError(f"Unexpected chart header on {theme}-{page}: {labels}")
        t.settings = preferences.Settings(theme=["浅色", "深色"][dark])
        d.appearance.setCurrentIndex(1 + int(dark))
        d.refresh()
        for part, w in [("home", d.main), ("settings", d.main)]:
            if part == "settings":
                d.flip()
            app.processEvents()
            key = f"{theme}-{part}"
            ref = w.grab()
            actual = QImage(f"build/rust-{key}.png")
            expected = ["卸载 WinClip"] if part == "settings" else []
            for child in w.findChildren(QWidget):
                if not child.isVisibleTo(w):
                    continue
                if isinstance(child, (QAbstractButton, QLabel)):
                    text = child.text()
                elif isinstance(child, QComboBox):
                    text = child.currentText()
                else:
                    continue
                if child == d.battery:
                    text = text.removeprefix("耳机电量 ")
                if child == d.connect:
                    text = "断开耳机"
                if text == "恢复原厂驱动…":
                    text = "退出服务"
                if text.startswith("恢复后会移除虚拟耳机"):
                    text = "耳机连接后自动启用 L2HC。退出服务后恢复 Windows 原厂驱动。"
                if text:
                    expected.append(" ".join(text.split()))
            if ref.isNull() or actual.isNull() or ref.size() != actual.size():
                raise AssertionError(f"Window size mismatch in {key}")
            controls = actual.text("controls").splitlines()
            if sorted(expected) != sorted(controls):
                raise AssertionError(f"{key}: {expected!r} != {controls!r}")
            print(f"{key}: {len(controls)} texts match ({ref.width()} x {ref.height()})")
        d.quick.hide()
        d.flip()
