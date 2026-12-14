"""Temporary WinUSB ownership for one supported Bluetooth function."""

import argparse
import json
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import win32event
import win32process
from bonds import HOME, sync_record
from win32com.shell import shell, shellcon

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DRIVER = BUILD / "bluecaster/target/release/bluecaster-driver.exe"
PROBE = BUILD / "msvc/Release/l2hc-probe.exe"
RECOVERY = HOME / "restore.json"
TARGET = "USB\\VID_0489&PID_E110&MI_00\\"


def read(*args):
    return json.loads(subprocess.check_output([DRIVER, *args]))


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
    output = subprocess.check_output([PROBE, "--list"]).decode(
        "ascii", errors="replace"
    )
    peers = re.findall(
        r"(?im)^([0-9a-f]{12})\s+(?:remembered|connected)\s+HUAWEI FreeClip 2\s*$",
        output,
    )
    if len(peers) != 1:
        raise RuntimeError("Pair exactly one FreeClip 2 in Windows before starting")
    return ":".join(re.findall("..", peers[0])).upper()


def restore():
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
    for _ in range(20):
        state = read("state", instance)["state"]
        if (state.get("driver") or {}).get("inf_name") == record["previous"][
            "inf_name"
        ] and state["status"]["started"]:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Original driver not active. Retry L2HC.cmd --restore")
    RECOVERY.unlink()
    print("Restored:", state["driver"]["description"], state["driver"]["inf_name"])
    for _ in range(12):
        devices = subprocess.run(
            [PROBE, "--list"], capture_output=True, check=False
        ).stdout
        if record["peer"].replace(":", "").encode() + b"  connected" in devices:
            print("FreeClip 2 reconnected to Windows.")
            return
        time.sleep(1)
    print("Windows Bluetooth restored. FreeClip 2 not yet connected.")


def run(opts, extra):
    if opts.restore:
        restore()
        return 0
    if RECOVERY.exists():
        raise RuntimeError("Previous session needs recovery. Run L2HC.cmd --restore")
    from play import options

    options(["00:00:00:00:00:00", *extra])
    if not (BUILD / "dll/Release/l2hc_native.dll").is_file():
        raise RuntimeError("Run setup.cmd before starting")
    peer = paired()
    instance = target()
    before = read("state", instance)["state"]
    if before["driver"]["service"] != "BTHUSB" or not before["status"]["started"]:
        raise RuntimeError("OEM Bluetooth driver not active")
    HOME.mkdir(parents=True, exist_ok=True)
    done = HOME / "stop"
    done.unlink(missing_ok=True)
    record = {
        "instance_id": instance,
        "previous": before["driver"],
        "peer": peer,
        "sync": False,
    }
    # Store recovery information before changing the driver, even for a power loss.
    with RECOVERY.open("x", encoding="utf8") as f:
        json.dump(record, f)
    try:
        print("Switching the MediaTek Bluetooth function to WinUSB...")
        if admin("assign", instance):
            raise RuntimeError("Could not assign WinUSB")
        if read("state", instance)["state"]["kind"] != "winusb":
            raise RuntimeError("WinUSB is not active")
        time.sleep(1)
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
    finally:
        restore()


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
