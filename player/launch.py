"""Temporary WinUSB ownership for one supported Bluetooth function."""

import argparse
import json
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import usb_session
import win32api
import win32event
import win32process
import winerror
from bonds import HOME, sync_record
from win32com.shell import shell, shellcon

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DRIVER = BUILD / "bluecaster/target/release/bluecaster-driver.exe"
PROBE = BUILD / "msvc/Release/l2hc-probe.exe"
if getattr(sys, "frozen", False):
    DRIVER = Path(sys.executable).with_name("bluecaster-driver.exe")
    PROBE = Path(sys.executable).with_name("l2hc-probe.exe")
RECOVERY = HOME / "restore.json"
TARGET = "USB\\VID_0489&PID_E110&MI_00\\"


@contextmanager
def exclusive():
    # Guard both the adapter and the recovery file across CLI and desktop.
    lock = win32event.CreateMutex(None, False, r"Global\WinClip.WinUSB")
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            raise RuntimeError("WinUSB session already running")
        yield
    finally:
        lock.Close()


def read(*args):
    return json.loads(
        subprocess.check_output(
            [DRIVER, *args], creationflags=subprocess.CREATE_NO_WINDOW
        )
    )


def admin(*args):
    process = shell.ShellExecuteEx(
        fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
        lpVerb="runas",
        lpFile=str(DRIVER),
        lpParameters=subprocess.list2cmdline(args),
        nShow=0,
    )["hProcess"]
    try:
        win32event.WaitForSingleObject(process, win32event.INFINITE)
        return win32process.GetExitCodeProcess(process)
    finally:
        process.Close()


def target():
    devices = read("list", "--all")["adapters"]
    ids = [
        f["instance_id"]
        for d in devices
        for f in d.get("functions", [])
        if f["instance_id"].upper().startswith(TARGET) and f["kind"] == "bluetooth"
    ]
    if len(ids) != 1:
        raise RuntimeError(
            "Expected one 0489:E110 MI_00 Bluetooth adapter on the OEM driver"
        )
    return ids[0]


def paired():
    output = subprocess.check_output(
        [PROBE, "--list"], creationflags=subprocess.CREATE_NO_WINDOW
    ).decode("ascii", errors="replace")
    # Match radio::freeclip_model and count a paired address only once.
    device = re.compile(
        r"([0-9a-f]{12})\s+(?:remembered|connected)\s+HUAWEI FreeClip(?: [12])?\s*",
        re.IGNORECASE,
    )
    peers = {
        match[1].upper()
        for line in output.splitlines()
        if (match := device.fullmatch(line))
    }
    if len(peers) != 1:
        raise RuntimeError(
            "Pair exactly one FreeClip or FreeClip 2 in Windows before starting"
        )
    return ":".join(re.findall("..", peers.pop()))


def restore():
    if usb_session.installed():
        # A crashed bridge releases exclusive() before the scheduled task
        # has finished recovering the original driver. Never assign again.
        deadline = time.monotonic() + 15
        while True:
            try:
                with usb_session.session(restore_only=True):
                    break
            except usb_session.SessionBusy:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        if not RECOVERY.exists():
            return
        verify_restored(json.loads(RECOVERY.read_bytes()))
        return
    if not RECOVERY.exists():
        print("No pending restore.")
        return
    record = json.loads(RECOVERY.read_bytes())
    instance = record["instance_id"]
    if (
        not instance.upper().startswith(TARGET)
        or record["previous"]["service"] != "BTHUSB"
    ):
        raise RuntimeError("Unexpected recovery record")
    current = read("state", instance)["state"]
    if current["kind"] == "winusb":
        with tempfile.TemporaryDirectory(dir=HOME) as tmp:
            args = ["restore", instance, "--previous", "@" + str(RECOVERY)]
            if record.get("sync"):
                try:
                    bond = sync_record(record["radio"], record["peer"])
                    if bond:
                        transfer = Path(tmp) / "transfer.json"
                        transfer.write_text(json.dumps(bond), encoding="utf8")
                        args.extend(["--keys", str(transfer)])
                except Exception:  # noqa: BLE001 - never let optional sync prevent driver recovery
                    print("Pairing sync unavailable. Restoring driver without it.")
            print("Restoring original Bluetooth driver...")
            code = admin(*args)
            if code:
                raise RuntimeError(f"Restore helper returned {code}")
    verify_restored(record)


def verify_restored(record):
    instance = record["instance_id"]
    previous = record["previous"]
    fields = ("inf_name", "inf_section", "version", "provider", "class_guid")
    for _ in range(20):
        # A PnP re-enumeration can briefly remove the instance entirely.
        try:
            state = read("state", instance)["state"]
        except subprocess.CalledProcessError:
            state = {}
        driver = state.get("driver") or {}
        if (
            previous.get("inf_name")
            and driver.get("service") == "BTHUSB"
            and all(
                (driver.get(key) or "").casefold() == previous[key].casefold()
                for key in fields
                if previous.get(key)
            )
            and state["status"]["started"]
        ):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Original driver not active. Retry L2HC.cmd --restore")
    RECOVERY.unlink()
    print("Restored:", driver.get("description", "Bluetooth"), driver["inf_name"])


def preflight():
    if RECOVERY.exists():
        raise RuntimeError("Previous session needs recovery. Run with --restore")
    peer = paired()
    instance = target()
    if usb_session.installed():
        usb_session.invoke("check")
    before = read("state", instance)["state"]
    if before["driver"]["service"] != "BTHUSB" or not before["status"]["started"]:
        raise RuntimeError("OEM Bluetooth driver not active")
    return {
        "instance_id": instance,
        "previous": before["driver"],
        "peer": peer,
        "sync": False,
    }


@contextmanager
def portable_session(instance):
    try:
        if admin("assign", instance):
            raise RuntimeError("Could not assign WinUSB")
        yield
    finally:
        restore()


@contextmanager
def winusb(*, settle=True):
    """Caller holds exclusive() through the final OEM driver verification."""
    record = preflight()
    instance = record["instance_id"]
    HOME.mkdir(parents=True, exist_ok=True)
    installed = usb_session.installed()
    with RECOVERY.open("x", encoding="utf8") as f:
        json.dump(record, f)
    print("Switching the MediaTek Bluetooth function to WinUSB...")
    try:
        with usb_session.session() if installed else portable_session(instance):
            if read("state", instance)["state"]["kind"] != "winusb":
                raise RuntimeError("WinUSB is not active")
            if settle:
                time.sleep(1)
            yield record["peer"]
    finally:
        if installed:
            verify_restored(record)


@exclusive()
def run(opts, extra):
    if opts.restore:
        restore()
        return 0
    from play import options

    options(["00:00:00:00:00:00", *extra])
    if not (BUILD / "dll/Release/l2hc_native.dll").is_file():
        raise RuntimeError("Run setup.cmd before starting")
    done = HOME / "stop"
    done.unlink(missing_ok=True)
    with winusb() as peer:
        cmd = [
            sys.executable,
            "-u",
            str(ROOT / "player/play.py"),
            peer,
            "--stop-file",
            str(done),
            *extra,
        ]
        if opts.sync:
            cmd.append("--sync")
        print("Press Q to stop and restore Windows Bluetooth.")
        import msvcrt

        proc = subprocess.Popen(cmd)
        try:
            while proc.poll() is None:
                if (
                    sys.stdin.isatty()
                    and msvcrt.kbhit()
                    and msvcrt.getwch().lower() == "q"
                ):
                    done.touch()
                time.sleep(0.15)
        finally:
            if proc.poll() is None:
                done.touch()
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait()
        return proc.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--sync", action="store_true")
    opts, extra = parser.parse_known_args()
    if opts.stop:
        if RECOVERY.exists():
            (HOME / "stop").touch()
            print("Stop requested. Allow the restore prompt if shown.")
        else:
            print("No running session.")
        sys.exit(0)
    if not extra and not opts.restore and (HOME / "adaptive-default").is_file():
        extra = ["--bitrate", "auto", "--gain", "0.10"]
    if "--help" in extra or "-h" in extra:
        print(
            "L2HC.cmd [--sync] [--source system|tone|wav|probe] [--seconds N] [--gain 0..1] [--rate 48000|96000] [--bitrate 320|640|960|auto] [--warmup N] [--wav FILE]\nL2HC.cmd --stop\nL2HC.cmd --restore"
        )
        sys.exit(0)
    signal.signal(signal.SIGINT, lambda *_: (HOME / "stop").touch())
    sys.exit(run(opts, extra))
