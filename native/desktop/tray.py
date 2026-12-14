"""FreeClip 2 notification area controller. Only driver actions request UAC."""

import contextlib
import ctypes
import importlib
import logging
import os
import re
import subprocess
import sys
import threading
import time
import winreg
from logging.handlers import RotatingFileHandler
from pathlib import Path

import win32api
import win32con as c
import win32event
import win32gui as gui
import win32process
from win32com.shell import shell, shellcon

from native import session
from native.audio import endpoint
from native.desktop import preferences
from native.desktop.monitor import History

TITLE = "WinClip · FreeClip 2"
CLASS = "L2HC.Native.Tray"
CALLBACK = c.WM_APP + 1
SHOW = c.WM_APP + 2
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
ENTRY = "L2HCNative"
FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parents[2]
TOOL = ROOT / "build/native/install/l2hc-install.exe"
LEGACY_COMMAND = subprocess.list2cmdline(
    [sys.executable] + ([] if FROZEN else ["-m", "native.desktop.tray"])
)
COMMAND = LEGACY_COMMAND + " --background"
LOG = logging.getLogger(__name__)


def login(enable=None):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        try:
            value = winreg.QueryValueEx(key, ENTRY)[0]
        except FileNotFoundError:
            value = ""
        if enable:
            if value and value not in (COMMAND, LEGACY_COMMAND):
                raise RuntimeError("请先关闭旧版后台程序的登录自启动。")
            if len(COMMAND) > 260:
                raise RuntimeError("安装路径过长。")
            winreg.SetValueEx(key, ENTRY, 0, winreg.REG_SZ, COMMAND)
        elif enable is False and value in (COMMAND, LEGACY_COMMAND):
            winreg.DeleteValue(key, ENTRY)
        return value in (COMMAND, LEGACY_COMMAND)


def drivers(action, target=""):
    if target and (action != "deploy" or not re.fullmatch("[0-9A-Fa-f]{12}", target)):
        raise ValueError("Invalid FreeClip target")
    if action not in ("deploy", "revert"):
        raise ValueError(action)
    if not TOOL.is_file():
        return 2
    try:
        info = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            lpVerb="runas",
            lpFile=str(TOOL),
            lpParameters=f"{action} {target}".strip(),
            nShow=c.SW_HIDE,
        )
        process = info["hProcess"]
        try:
            win32event.WaitForSingleObject(process, win32event.INFINITE)
            code = win32process.GetExitCodeProcess(process)
        finally:
            process.Close()
    except win32api.error as exc:
        code = exc.winerror
    LOG.info("%s result %d", action, code)
    return code


def describe(state, rate, age):
    if state == "streaming":
        return f"已连接   ·   {rate} kbps" if age < 3 else "等待音频流恢复"
    return {
        "connecting": "正在连接…",
        "retry": "连接中断，正在重试…",
        "off": "已断开",
        "stock": "未启用 L2HC 驱动",
        "waiting": "正在等待 L2HC Audio…",
        "endpoint": "未找到 L2HC Audio 虚拟扬声器",
        "stopping": "正在停止…",
        "busy": "已有后台播放器",
        "error": "启动失败，请查看日志",
    }[state]


class Lines:
    def __init__(self):
        self.buf = ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                LOG.info("%s", line.rstrip())
        return len(text)

    def flush(self):
        if self.buf:
            self.write("\n")


class Tray:
    output_id = None
    devices = staticmethod(session.devices)
    icon_path = Path(__file__).with_name("winclip.ico")

    def __init__(self):
        self.thread = None
        self.wait_until = 0
        self.next_action = None
        self.snapshot = ("off", 0, 0)
        self.history = History()
        self.settings = preferences.Settings.load()
        self.target = ""
        self.dashboard = None
        self.icon = gui.LoadImage(
            0,
            str(self.icon_path),
            c.IMAGE_ICON,
            32,
            32,
            c.LR_LOADFROMFILE,
        )
        self.restarted = gui.RegisterWindowMessage("TaskbarCreated")
        wc = gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = CLASS
        wc.lpfnWndProc = self.dispatch
        gui.RegisterClass(wc)
        self.window = gui.CreateWindow(
            CLASS, TITLE, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None
        )
        self.update(gui.NIM_ADD)
        ctypes.windll.user32.SetTimer(ctypes.c_void_p(self.window), 1, 500, None)

    def report(self, state, rate=0):
        self.snapshot = state, rate, time.monotonic()

    def status(self):
        state, rate, stamp = self.snapshot
        return describe(state, rate, time.monotonic() - stamp)

    def update(self, op=gui.NIM_MODIFY):
        text = TITLE + "   |   " + self.status()
        if op == gui.NIM_MODIFY and gui.GetWindowText(self.window) == text:
            return
        gui.Shell_NotifyIcon(
            op,
            (
                self.window,
                1,
                gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP,
                CALLBACK,
                self.icon,
                text,
            ),
        )
        gui.SetWindowText(self.window, text)
        LOG.info("Tray %s", text)

    def worker(self):
        try:
            with (
                contextlib.redirect_stdout(Lines()),
                contextlib.redirect_stderr(Lines()),
            ):
                session.main(
                    self.settings.flags() + ["--endpoint-id", self.output_id],
                    report=self.report,
                    sample=self.history.append,
                )
            self.report("off")
        except Exception as exc:
            LOG.exception("Playback stopped")
            self.report("busy" if "already running" in str(exc) else "error")

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, *, retry=False):
        if self.running():
            return
        if not retry:
            # PnP can finish before the Windows audio service publishes the mix.
            self.wait_until = time.monotonic() + 8
        if not session.devices():
            self.report("stock")
            return
        # SoundCard initializes COM at import. Import on the STA tray thread
        # before the capture thread initializes its own MTA apartment.
        importlib.import_module("soundcard")
        self.output_id = None
        try:
            device = endpoint.speaker()
            endpoint._loopback(device)
            self.output_id = device.id
        except Exception:
            if time.monotonic() < self.wait_until:
                self.report("waiting")
                return
            LOG.warning("Cannot open L2HC Audio", exc_info=True)
            self.report("endpoint")
            return
        self.report("connecting")
        self.thread = threading.Thread(target=self.worker, name="L2HC")
        self.thread.start()

    def stop(self, action):
        self.next_action = action
        if self.snapshot[0] == "waiting":
            self.report("off")
        if self.running():
            session.STOP.touch()
            self.report("stopping")

    def tick(self):
        if self.next_action and self.running():
            session.STOP.touch()
        elif self.next_action:
            action, self.next_action = self.next_action, None
            if action == "exit":
                gui.DestroyWindow(self.window)
                return
            if action == "restart":
                self.start()
            if action in ("revert", "deploy"):
                code = (
                    drivers(action, self.target)
                    if action == "deploy"
                    else drivers(action)
                )
                if code:
                    message = {
                        3010: "驱动切换需要重新启动 Windows。",
                        1223: "操作已取消。",
                        1168: "请先在 Windows 中配对一副 FreeClip 2。",
                        52: "有多副耳机或多个虚拟扬声器，请检查设备列表。",
                    }.get(code, f"驱动操作失败（{code}），请检查驱动包和本次启动设置。")
                    gui.MessageBox(self.window, message, TITLE, c.MB_ICONWARNING)
                elif action == "revert":
                    login(False)
                    self.report("stock")
                else:
                    self.start()
        elif self.snapshot[0] == "waiting":
            self.start(retry=True)
        self.update()

    def popup(self):
        menu = gui.CreatePopupMenu()

        def add(i, label, enabled=True, checked=False):
            flags = (0 if enabled else c.MF_GRAYED) | (c.MF_CHECKED if checked else 0)
            gui.AppendMenu(menu, flags, i, label)

        def line():
            gui.AppendMenu(menu, c.MF_SEPARATOR, 0, "")

        try:
            add(0, "FreeClip 2   ·   " + self.status(), False)
            add(0, self.settings.label, False)
            add(7, "打开主界面")
            line()
            try:
                vol = endpoint._volume(endpoint.speaker(self.output_id))
                level = round(vol.GetMasterVolumeLevelScalar() * 100)
                muted = vol.GetMute()
            except Exception:
                LOG.debug("Endpoint unavailable", exc_info=True)
                add(0, "L2HC Audio 不可用", False)
            else:
                action = "取消静音" if muted else "静音"
                add(10, f"{action}   ·   音量 {level}%")
            line()
            add(
                1,
                "取消自动连接" if self.running() else "自动连接",
                not self.next_action,
            )
            add(2, "登录时自动启动", True, login())
            add(3, "打开日志")
            line()
            active = bool(session.devices())
            if active:
                add(4, "恢复原厂驱动…", TOOL.is_file() and not self.next_action)
            if not active or self.snapshot[0] == "endpoint":
                add(5, "安装 L2HC 驱动…", TOOL.is_file() and not self.next_action)
            add(6, "退出")
            with contextlib.suppress(win32api.error):
                gui.SetForegroundWindow(self.window)
            x, y = gui.GetCursorPos()
            choice = gui.TrackPopupMenu(
                menu, c.TPM_RETURNCMD | c.TPM_RIGHTBUTTON, x, y, 0, self.window, None
            )
            gui.PostMessage(self.window, c.WM_NULL, 0, 0)
            if choice:
                self.command(choice)
        finally:
            gui.DestroyMenu(menu)

    def command(self, choice):
        if choice == 1:
            self.stop("pause") if self.running() else self.start()
        elif choice == 2:
            login(not login())
        elif choice == 3:
            os.startfile(session.HOME / "tray.log")
        elif choice in (4, 5):
            if choice == 5:
                from PySide6.QtWidgets import QInputDialog

                ids = preferences.targets(TOOL)
                if not ids:
                    gui.MessageBox(
                        self.window,
                        "请在 Windows 中配对并连接 FreeClip 2 后重试。",
                        TITLE,
                        c.MB_ICONWARNING,
                    )
                    return
                selected, ok = QInputDialog.getItem(
                    None,
                    "选择耳机",
                    "仅为以下耳机启用 L2HC",
                    ["FreeClip 2   ·   " + s for s in ids],
                    0,
                    False,
                )
                if not ok:
                    return
                self.target = selected[-12:]
            msg = (
                "停止播放、恢复 FreeClip 2 的原厂驱动并移除 L2HC Audio？"
                if choice == 4
                else "为 FreeClip 2 安装 L2HC 驱动和虚拟扬声器？"
            )
            if (
                gui.MessageBox(self.window, msg, TITLE, c.MB_YESNO | c.MB_DEFBUTTON2)
                == c.IDYES
            ):
                self.stop("revert" if choice == 4 else "deploy")
        elif choice == 6:
            self.stop("exit")
        elif choice in (7, 8):
            if self.dashboard is None:
                from native.desktop.dashboard import Dashboard

                self.dashboard = Dashboard(self, TOOL, login)
            if choice == 7:
                self.dashboard.show()
            else:
                self.dashboard.popup()
        elif choice == 10:
            volume = endpoint._volume(endpoint.speaker(self.output_id))
            volume.SetMute(not volume.GetMute(), None)

    def dispatch(self, hwnd, msg, w, l):
        try:
            if msg == self.restarted:
                self.update(gui.NIM_ADD)
            elif msg == c.WM_TIMER:
                self.tick()
            elif msg == SHOW:
                self.command(7)
            elif msg == CALLBACK and l == c.WM_LBUTTONUP:
                self.command(8)
            elif msg == CALLBACK and l == c.WM_RBUTTONUP:
                self.popup()
            elif msg == c.WM_CLOSE:
                self.stop("exit")
            elif msg == c.WM_DESTROY:
                gui.Shell_NotifyIcon(gui.NIM_DELETE, (hwnd, 1))
                gui.DestroyIcon(self.icon)
                from PySide6.QtWidgets import QApplication

                QApplication.quit()
            else:
                return gui.DefWindowProc(hwnd, msg, w, l)
        except Exception as exc:
            LOG.exception("Tray action")
            if msg != c.WM_TIMER:
                gui.MessageBox(hwnd, str(exc), TITLE, c.MB_ICONERROR)
        return 0


def main():
    session.HOME.mkdir(exist_ok=True, parents=True)
    logging.basicConfig(
        level=logging.INFO,
        handlers=[
            RotatingFileHandler(
                session.HOME / "tray.log",
                maxBytes=1048576,
                backupCount=2,
                encoding="utf8",
            )
        ],
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if len(sys.argv) == 3 and sys.argv[1] == "--deploy":
        return drivers("deploy", sys.argv[2])
    if sys.argv[1:] in (["--deploy"], ["--remove"]):
        if sys.argv[1] == "--remove":
            login(False)
        return drivers("revert" if sys.argv[1] == "--remove" else "deploy")
    mutex = win32event.CreateMutex(None, False, r"Local\L2HC.Tray")
    if win32api.GetLastError() == 183:
        hwnd = gui.FindWindow(CLASS, None)
        if hwnd and "--background" not in sys.argv:
            gui.PostMessage(hwnd, SHOW, 0, 0)
        mutex.Close()
        return 0
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication([sys.argv[0]])
        app.setQuitOnLastWindowClosed(False)
        tray = Tray()
        tray.start()
        if "--background" not in sys.argv:
            tray.command(7)
        app.exec()
    finally:
        mutex.Close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        LOG.exception("Cannot start tray")
        raise
