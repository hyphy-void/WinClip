"""Chinese desktop and compact notification-area controls."""

import logging
import os
import subprocess
import threading
import time
from pathlib import Path

import win32con
import win32gui
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from native.audio import endpoint
from native.desktop import monitor, preferences


def box(vertical=False, gap=12):
    layout = QVBoxLayout() if vertical else QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(gap)
    return layout


def label(text="", name=""):
    obj = QLabel(text)
    obj.setObjectName(name)
    return obj


def button(text, callback, name=""):
    obj = QPushButton(text)
    obj.setObjectName(name)
    obj.setCursor(Qt.PointingHandCursor)
    obj.clicked.connect(lambda: callback())
    return obj


def card(name="panel", vertical=True):
    obj = QFrame()
    obj.setObjectName(name)
    layout = box(vertical)
    layout.setContentsMargins(20, 15, 20, 15)
    obj.setLayout(layout)
    return obj, layout


def style(dark):
    bg, paper, ink, sub, edge, blue, hover, hero = (
        (
            "#151d28",
            "#202a38",
            "#f0f5ff",
            "#b2c1d6",
            "#364454",
            "#85c4ff",
            "#32465e",
            "#243951",
        )
        if dark
        else (
            "#f1f5fa",
            "#ffffff",
            "#10243d",
            "#52647b",
            "#dfe6ef",
            "#075bbd",
            "#e5effc",
            "#e1edfc",
        )
    )
    return f"""
    QWidget {{ color:{ink}; font:14px "Microsoft YaHei UI"; }}
    QWidget#base, QComboBox QAbstractItemView {{background:{bg};}}
    QFrame#panel, QFrame#hero {{background:{paper}; border:1px solid {edge}; border-radius:15px;}}
    QFrame#hero {{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {paper},stop:1 {hero});}}
    QLabel#title {{font-size:25px; font-weight:700;}}
    QLabel#brand {{font:700 20px "Segoe UI";}}
    QLabel#tagline {{color:{sub}; font-size:12px;}}
    QLabel#number {{font:600 19px "Segoe UI";}}
    QLabel#rate {{font:600 23px "Segoe UI";color:{blue};}}
    QLabel#muted {{color:{sub}; font-size:13px;}}
    QLabel#heading {{font-size:16px;font-weight:600;}}
    QLabel#status {{color:{blue};font-weight:600;}}
    QPushButton, QComboBox {{background:{paper}; border:1px solid {edge}; border-radius:7px; padding:6px 13px; min-height:20px;}}
    QPushButton#flat {{background:transparent;color:{blue};border-color:transparent;}}
    QPushButton:hover, QPushButton#flat:hover, QComboBox:hover {{background:{hover};}}
    QPushButton#primary {{background:#1465ce;color:white;border-color:#1465ce;}}
    QPushButton#primary:hover {{background:#0954b7;}}
    QPushButton:focus, QComboBox:focus {{border:1px solid {blue};}}
    QPushButton:disabled, QPushButton#primary:disabled {{color:{sub};background:{bg};border-color:{edge};}}
    QComboBox QAbstractItemView {{selection-background-color:{hover};selection-color:{ink};}}
    QSlider:horizontal {{background:transparent;}}
    QSlider::groove:horizontal {{height:5px;border-radius:2px;background:{edge};}}
    QSlider::sub-page:horizontal {{background:{blue};border-radius:2px;}}
    QSlider::handle:horizontal {{background:{blue};width:17px;margin:-6px 0;border-radius:8px;}}
    QSlider::handle:horizontal:focus {{border:2px solid {ink};}}
    QSlider::handle:horizontal:disabled {{background:{edge};}}
    """


class Volume(QWidget):
    def __init__(self, tray):
        super().__init__()
        self.tray = tray
        row = box()
        self.setLayout(row)
        self.mute = button("静音", self.toggle)
        self.bar = QSlider(Qt.Horizontal)
        self.bar.setFixedHeight(28)
        self.bar.setRange(0, 100)
        self.bar.setAccessibleName("L2HC Audio 音量")
        self.bar.valueChanged.connect(self.set_volume)
        self.value = label("—")
        self.value.setMinimumWidth(44)
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.mute)
        row.addWidget(self.bar, 1)
        row.addWidget(self.value)

    def toggle(self):
        try:
            vol = endpoint._volume(endpoint.speaker(self.tray.output_id))
            vol.SetMute(not vol.GetMute(), None)
        except Exception:
            logging.getLogger(__name__).exception("Mute control unavailable")
            self.setEnabled(False)

    def set_volume(self, value):
        try:
            endpoint._volume(
                endpoint.speaker(self.tray.output_id)
            ).SetMasterVolumeLevelScalar(value / 100, None)
            self.value.setText(f"{value}%")
        except Exception:
            logging.getLogger(__name__).exception("Volume control unavailable")
            self.setEnabled(False)

    def sync(self, volume):
        self.setEnabled(volume is not None)
        if self.bar.isSliderDown():
            return
        level, muted = volume or (0, False)
        self.bar.blockSignals(True)
        self.bar.setValue(level)
        self.bar.blockSignals(False)
        self.value.setText(f"{level}%" if volume else "—")
        self.mute.setText("取消静音" if muted else "静音")


class Dashboard:
    def __init__(self, tray, tool, login):
        self.tray, self.tool, self.login = tray, tool, login
        self.power = None
        self.next_read = 0
        self.reading = False
        self.dark = None
        self.main = QWidget()
        self.main.setWindowTitle("WinClip")
        self.main.setWindowIcon(QIcon(str(Path(tray.icon_path))))
        self.quick = QWidget(None, Qt.Popup | Qt.FramelessWindowHint)
        self.quick.setFixedWidth(360)
        self.quick.setWindowTitle("WinClip 快捷控制")
        self.quick.setObjectName("base")
        self.main.setObjectName("base")
        root = box(True, 14)
        root.setContentsMargins(22, 14, 22, 20)
        self.main.setLayout(root)
        head = box()
        logo = QLabel()
        logo.setPixmap(self.main.windowIcon().pixmap(40, 40))
        head.addWidget(logo)
        brand = box(True, 0)
        brand.addWidget(label("WinClip", "brand"))
        brand.addWidget(label("L2HC 协议补丁", "tagline"))
        head.addLayout(brand)
        head.addStretch()
        self.nav = button("音质与设置", self.flip, "flat")
        head.addWidget(self.nav)
        root.addLayout(head)
        self.pages = QStackedWidget()
        root.addWidget(self.pages)
        self.home()
        self.settings()
        self.compact()
        self.main.resize(780, 650)
        self.theme()
        self.timer = QTimer(self.main)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)

    def home(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = box(True, 14)
        page.setLayout(layout)
        hero, col = card("hero")
        row = box()
        left = box(True, 6)
        self.state = label("", "status")
        self.battery = label("", "muted")
        info = box()
        info.addWidget(self.state)
        info.addWidget(self.battery)
        info.addStretch()
        left.addWidget(label("FreeClip 2", "title"))
        left.addLayout(info)
        self.profile = label("", "muted")
        left.addWidget(self.profile)
        left.addSpacing(4)
        self.connect = button("", self.toggle, "primary")
        left.addWidget(self.connect, 0, Qt.AlignLeft)
        row.addLayout(left, 1)
        row.addWidget(monitor.ClipArt())
        col.addLayout(row)
        self.volume = Volume(self.tray)
        col.addWidget(self.volume)
        layout.addWidget(hero)
        panel, content = card()
        top = box()
        top.addWidget(label("实时码率", "heading"))
        self.session_hint = label("", "muted")
        top.addWidget(self.session_hint)
        top.addStretch()
        self.rate = label("", "rate")
        top.addWidget(self.rate)
        content.addLayout(top)
        self.chart = monitor.Chart(self.tray.history)
        content.addWidget(self.chart, 1)
        stats = box(gap=6)
        self.metrics = []
        for name in [
            "960 占比",
            "均值 kbps",
            "降档 / 回升",
            "待发 / 峰值",
            "调度迟到",
            "回采丢帧",
        ]:
            column = box(True, 2)
            val = label("—", "number")
            self.metrics.append(val)
            column.addWidget(val)
            column.addWidget(label(name, "muted"))
            stats.addLayout(column, 1)
        content.addLayout(stats)
        layout.addWidget(panel, 1)

    def compact(self):
        layout = box(True)
        layout.setContentsMargins(18, 16, 18, 16)
        self.quick.setLayout(layout)
        top = box()
        top.addWidget(label("FreeClip 2", "heading"))
        top.addStretch()
        self.quick_power = label("", "muted")
        top.addWidget(self.quick_power)
        layout.addLayout(top)
        self.quick_state = label("", "status")
        layout.addWidget(self.quick_state)
        self.small_volume = Volume(self.tray)
        layout.addWidget(self.small_volume)
        row = box()
        self.quick_connect = button("", self.toggle, "primary")
        row.addWidget(self.quick_connect)
        row.addStretch()
        row.addWidget(button("打开主界面", self.show, "flat"))
        layout.addLayout(row)

    def settings(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = box(True, 12)
        page.setLayout(layout)
        panel, content = card()
        content.addWidget(label("播放音质", "heading"))
        row = box()
        self.sample = QComboBox()
        self.bitrate = QComboBox()
        for rate in preferences.PROFILES:
            self.sample.addItem(f"{rate // 1000} kHz", rate)
        for name, widget in [("采样率", self.sample), ("码率", self.bitrate)]:
            row.addWidget(label(name))
            widget.setAccessibleName(name)
            row.addWidget(widget, 1 if widget == self.sample else 2)
        content.addLayout(row)
        self.note = label("", "muted")
        content.addWidget(self.note)
        self.apply_button = button("应用音质", self.apply, "primary")
        content.addWidget(self.apply_button, 0, Qt.AlignRight)
        self.sample.currentIndexChanged.connect(self.populate)
        self.bitrate.currentIndexChanged.connect(self.explain)
        layout.addWidget(panel)
        panel, content = card()
        row = box()
        row.addWidget(label("外观", "heading"))
        row.addStretch()
        self.appearance = QComboBox()
        self.appearance.setAccessibleName("外观")
        self.appearance.addItems(preferences.THEMES)
        self.appearance.setCurrentText(self.tray.settings.theme)
        self.appearance.currentTextChanged.connect(self.apply_theme)
        row.addWidget(self.appearance)
        content.addLayout(row)
        self.autostart = QCheckBox("登录 Windows 后在后台启动")
        self.autostart.clicked.connect(lambda: self.command(2))
        content.addWidget(self.autostart)
        layout.addWidget(panel)
        panel, content = card()
        content.addWidget(label("设备与驱动", "heading"))
        self.output_status = label("", "muted")
        content.addWidget(self.output_status)
        self.device_note = label("", "muted")
        self.device_note.setWordWrap(True)
        content.addWidget(self.device_note)
        actions = box()
        actions.addWidget(
            button("蓝牙设置", lambda: os.startfile("ms-settings:bluetooth"))
        )
        actions.addWidget(button("打开日志", lambda: self.tray.command(3)))
        actions.addStretch()
        self.driver = button("", self.driver_action)
        actions.addWidget(self.driver)
        content.addLayout(actions)
        layout.addWidget(panel)
        layout.addStretch()

    def populate(self):
        self.bitrate.clear()
        for v in preferences.PROFILES[self.sample.currentData()]:
            self.bitrate.addItem(
                "自适应 · 优先 960 kbps" if v == "auto" else f"固定 {v} kbps", v
            )
        self.explain()

    def explain(self):
        mode = self.bitrate.currentData()
        tip = (
            "自动在 960 与 640 kbps 之间切换。"
            if mode == "auto"
            else "固定档位不自动降档。"
        )
        if self.sample.currentData() == 48000:
            tip = "48 kHz 仅开放 320 kbps 固定档。"
        self.note.setText(tip + "  播放中应用音质会短暂重连。")
        self.apply_button.setEnabled(
            bool(mode)
            and (self.sample.currentData(), mode)
            != (self.tray.settings.rate, self.tray.settings.bitrate)
        )

    def flip(self):
        index = 1 - self.pages.currentIndex()
        self.pages.setCurrentIndex(index)
        self.nav.setText("返回设备" if index else "音质与设置")
        if index:
            self.sample.setCurrentIndex(self.sample.findData(self.tray.settings.rate))
            self.populate()
            self.bitrate.setCurrentIndex(
                self.bitrate.findData(self.tray.settings.bitrate)
            )
        self.refresh()

    def apply_theme(self, theme):
        s = self.tray.settings
        self.save(preferences.Settings(s.rate, s.bitrate, theme))
        self.theme()

    def save(self, setting):
        try:
            setting.save()
        except OSError as exc:
            QMessageBox.warning(self.main, "无法保存设置", str(exc))
            return False
        self.tray.settings = setting
        return True

    def apply(self):
        if self.tray.next_action:
            return
        if self.save(
            preferences.Settings(
                self.sample.currentData(),
                self.bitrate.currentData(),
                self.tray.settings.theme,
            )
        ):
            if self.tray.running():
                self.tray.stop("restart")
            self.flip()

    def theme(self):
        choice = self.tray.settings.theme
        dark = choice == "深色" or (
            choice == "跟随系统"
            and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        )
        if dark != self.dark:
            self.dark = self.chart.dark = dark
            for widget in (self.main, self.quick):
                widget.setStyleSheet(style(dark))

    def toggle(self):
        self.quick.hide()
        if self.tray.snapshot[0] in ("stock", "endpoint"):
            self.show()
            if not self.pages.currentIndex():
                self.flip()
        else:
            self.command(1)

    def command(self, choice):
        try:
            self.tray.command(choice)
        except Exception as exc:
            logging.getLogger(__name__).exception("Desktop command failed")
            QMessageBox.warning(self.main, "无法完成操作", str(exc))

    def driver_action(self):
        self.command(4 if self.installed else 5)

    def show(self):
        self.quick.hide()
        self.main.showNormal()
        # A launcher can request SW_HIDE for the process' first normal window.
        if not self.main.testAttribute(Qt.WA_DontShowOnScreen):
            hwnd = int(self.main.winId())
            if not win32gui.IsWindowVisible(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        self.main.raise_()
        self.main.activateWindow()
        self.refresh()

    def popup(self):
        pos = QCursor.pos()
        rect = (
            QApplication.screenAt(pos) or QApplication.primaryScreen()
        ).availableGeometry()
        self.quick.adjustSize()
        self.quick.move(
            max(rect.left(), min(pos.x() - 165, rect.right() - self.quick.width() - 8)),
            max(
                rect.top(),
                min(
                    pos.y() - self.quick.height() - 10,
                    rect.bottom() - self.quick.height() - 8,
                ),
            ),
        )
        self.quick.show()
        self.refresh()

    def read_power(self):
        try:
            self.power = preferences.battery(self.tool)
        except (OSError, subprocess.SubprocessError, ValueError):
            self.power = None
        finally:
            self.reading = False

    def refresh(self):
        if not (self.main.isVisible() or self.quick.isVisible()):
            return
        self.theme()
        now = time.monotonic()
        if now >= self.next_read and not self.reading:
            self.reading = True
            self.next_read = now + 60
            threading.Thread(target=self.read_power, daemon=True).start()
        tray = self.tray
        state = tray.snapshot[0]
        self.state.setText(tray.status().split("   ·")[0])
        self.quick_state.setText(tray.status())
        power = self.power if state == "streaming" else None
        for label in (self.battery, self.quick_power):
            label.setText(f"耳机电量 {power}%" if power is not None else "")
            label.setVisible(power is not None)
        self.profile.setText(tray.settings.label)
        for b in (self.connect, self.quick_connect):
            b.setText(
                "配置设备"
                if state in ("stock", "endpoint")
                else "取消自动连接"
                if tray.running()
                else "自动连接"
            )
            b.setEnabled(not tray.next_action)
        try:
            v = endpoint._volume(endpoint.speaker(tray.output_id))
            volume = (round(v.GetMasterVolumeLevelScalar() * 100), bool(v.GetMute()))
        except Exception:
            logging.getLogger(__name__).debug("Volume unavailable", exc_info=True)
            volume = None
        self.volume.sync(volume)
        self.small_volume.sync(volume)
        if self.pages.currentIndex():
            self.output_status.setText(
                "音频输出   L2HC Audio" if volume else "L2HC Audio 虚拟耳机未就绪"
            )
            self.installed = bool(tray.devices())
            self.driver.setText("恢复原厂驱动…" if self.installed else "安装驱动…")
            self.driver.setEnabled(self.tool.is_file() and not tray.next_action)
            note = (
                "恢复后会移除虚拟耳机，FreeClip 2 将使用 Windows 蓝牙音频。"
                if self.installed
                else "先在 Windows 配对 FreeClip 2，再选择耳机并安装驱动。"
            )
            if not self.tool.is_file():
                note = "当前是独立托盘程序。请使用完整安装包配置设备。"
            self.device_note.setText(note)
            self.autostart.setChecked(self.login())
        _, last = tray.history.view(now)
        detail, rate = monitor.status(last, state, now)
        self.session_hint.setText(detail)
        self.rate.setText(rate)
        self.chart.live = rate != "—"
        self.chart.update()
        for val, text in zip(self.metrics, monitor.metrics(last)):
            val.setText(text)
