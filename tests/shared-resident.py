r"""Observe an externally started WinClip --test-resident session.

  build\venv\Scripts\python.exe -u tests\shared-resident.py --seconds 40

Emits JSON lines, exits 0 only on a confirmed continuous run. Measures
delivery to the Windows render endpoint, not reception inside the headset.
No default-device, volume, driver or connection changes. Never writes audio.
"""

import argparse
import ctypes
import itertools
import json
import os
import re
import subprocess
import threading
import time
import warnings
from pathlib import Path

import numpy as np

RATE = 48000
BLOCK = 960  # 20 ms
HZ = 3350
# Differentiate stereo channels to suppress common-mode system sounds.
PHASE = np.arange(BLOCK) * (2 * np.pi * HZ / RATE)
TONE = np.sin(PHASE).astype("float32") * 0.002  # -54 dBFS peak
PILOT = np.column_stack((TONE, -TONE))
REFERENCE = np.exp(-1j * PHASE) / BLOCK
USBIP = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "USBip/usbip.exe"
START = time.monotonic()
DEVICE_ERRORS = (
    RuntimeError,
    OSError,
    subprocess.SubprocessError,
    LookupError,
    StopIteration,
    AssertionError,
    ValueError,
)


def emit(event, **values):
    print(
        json.dumps(dict(event=event, at=round(time.monotonic() - START, 3), **values)),
        flush=True,
    )


def ports(text, vid_pid):
    result = []
    for number, details in re.findall(r"(?ms)^Port (\d+):(.*?)(?=^Port \d+:|\Z)", text):
        if f"({vid_pid.lower()})" not in details.lower():
            continue
        match = re.search(r"usbip://127\.0\.0\.1:\d+/\d+-\d+(?=\s|$)", details)
        if match:
            result.append((int(number), match.group()))
    return sorted(result)


def snapshot(sc, args):
    speakers = sc.all_speakers()  # active eRender endpoints only
    bose, winclip = [], []
    for device in speakers:
        name = device.name.casefold()
        if (
            re.fullmatch(r"huawei freeclip(?: [12])? \((?:\d+- )?l2hc\)", name)
            and device.channels == 2
        ):
            winclip.append(device.id)
        if (
            "bose quietcomfort 45" in name
            and "hands-free" not in name
            and device.channels == 2
            and (not args.speaker_id or args.speaker_id == device.id)
        ):
            bose.append(device.id)
    report = subprocess.check_output(
        [USBIP, "port"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=3
    )
    return (
        sorted(bose),
        sorted(winclip),
        ports(report.decode("utf8", "replace"), args.bluetooth_id),
        ports(report.decode("utf8", "replace"), args.audio_id),
        sc.default_speaker().id,
    )


class Devices:
    def __init__(self):
        self.first = None
        self.previous = None
        self.restarts = self.polls = 0
        self.idle = False
        self.stable = True

    def log(self, lines):
        for line in lines:
            if b"USB engine idle pid=" in line:
                self.idle = True
            elif b"Audio route ready in " in line and self.idle:
                self.idle = False
                self.restarts += 1
                emit("resume", count=self.restarts)

    def observe(self, state):
        bose, winclip, usb, audio, default = state
        if state != self.previous:
            emit(
                "devices",
                bose=bose,
                winclip=winclip,
                bluetooth=usb,
                audio=audio,
                default=default,
            )
        self.previous = state
        if self.first is None:
            if len(bose) == len(usb) == len(winclip) == len(audio) == 1:
                self.first = state
        else:
            self.polls += 1
            self.stable &= state == self.first


def projection(block):
    # Take one projection, never retain samples from the loopback.
    return REFERENCE @ (block[:, 0] - block[:, 1])


def analyze(projections):
    # Skip the first 300 ms of engine startup and calibrate against the
    # following 500 ms. Windows volume/processing can attenuate the pilot.
    levels = np.abs(projections)
    if len(levels) < 50:
        raise RuntimeError("Insufficient loopback data")
    baseline = float(np.median(levels[15:40]))
    if not np.isfinite(baseline) or baseline < 1e-6:
        raise RuntimeError("No stable pilot during calibration (muted or downmixed?)")
    # The pilot has exactly 67 cycles per block. Random stereo content can
    # match the frequency but will not maintain a coherent phase.
    phase = np.angle(projections[15:])
    if abs(np.mean(np.exp(1j * phase[:25]))) < 0.8:
        raise RuntimeError("Incoherent pilot during calibration (other stereo audio?)")
    low_level = ~np.isfinite(levels) | (levels < baseline / 4)
    jumps = (
        np.flatnonzero(
            (np.cos(np.diff(phase)) < 0.5) & ~low_level[15:-1] & ~low_level[16:]
        )
        + 16
    )
    gaps = []
    for low, group in itertools.groupby(
        enumerate(low_level[15:], 15), lambda item: item[1]
    ):
        if low:
            start, _ = next(group)
            count = 1 + sum(1 for _ in group)
            gaps.append((start * 20, count * 20))
    return {
        "pilot_level": round(baseline, 8),
        "blocks": len(levels),
        "phase_jumps": len(jumps),
        "phase_jump_ms": (jumps[:20] * 20).tolist(),
        "gap_count": len(gaps),
        "longest_gap_ms": max((size for _, size in gaps), default=0),
        "gaps_start_duration_ms": gaps[:20],
    }


def playback(sc, device_id, seconds, errors, pilot=PILOT):
    ole = ctypes.windll.ole32
    hr = ole.CoInitializeEx(None, 0)
    try:
        if hr < 0:
            raise OSError(f"COM error {hr}")
        # Never let SoundCard's fuzzy name resolver redirect playback.
        speaker = next(d for d in sc.all_speakers() if d.id == device_id)
        with speaker.player(RATE, channels=2, blocksize=RATE // 10) as player:
            player.play(np.tile(pilot, (50 * seconds, 1)))
            time.sleep(0.12)
    except DEVICE_ERRORS as exc:
        errors.append(f"Playback: {exc!r}")
    finally:
        if hr >= 0:
            ole.CoUninitialize()


def monitor(sc, args, devices, stop, errors):
    ole = ctypes.windll.ole32
    hr = ole.CoInitializeEx(None, 0)
    try:
        if hr < 0:
            raise OSError(f"COM error {hr}")
        while not stop.wait(0.15):
            try:
                state = snapshot(sc, args)
                if not stop.is_set():
                    devices.observe(state)
            except DEVICE_ERRORS as exc:
                errors.append(f"Observation: {exc!r}")
                emit("observation_error", error=str(exc))
    except OSError as exc:
        errors.append(str(exc))
    finally:
        if hr >= 0:
            ole.CoUninitialize()


def run(args):
    import soundcard as sc

    devices = Devices()
    deadline = time.monotonic() + args.wait
    while not devices.first:
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Need active Bose and WinClip outputs and both local USB/IP ports"
            )
        try:
            devices.observe(snapshot(sc, args))
        except (RuntimeError, subprocess.SubprocessError) as exc:
            emit("waiting", reason=str(exc))
        if not devices.first:
            time.sleep(0.2)
    device_id = devices.first[0][0]
    loopback = sc.get_microphone(device_id, include_loopback=True)
    if not loopback.isloopback or loopback.id != device_id:
        raise RuntimeError("No exact WASAPI render loopback match")

    errors, projections = [], []
    stop = threading.Event()
    poll = threading.Thread(
        target=monitor, args=(sc, args, devices, stop, errors), daemon=True
    )
    play = threading.Thread(
        target=playback, args=(sc, device_id, args.seconds + 1, errors), daemon=True
    )
    outputs = [play]
    if args.feed_winclip:
        low = np.sin(np.arange(BLOCK) * (2 * np.pi * 450 / RATE)) * 0.001
        stereo = np.column_stack((low, low)).astype("float32")
        outputs.append(
            threading.Thread(
                target=playback,
                args=(sc, devices.first[1][0], args.seconds + 1, errors, stereo),
                daemon=True,
            )
        )
    emit("start", seconds=args.seconds, pilot_hz=HZ, endpoint=device_id)
    notices = []
    max_delay = 0
    log = Path(os.environ["LOCALAPPDATA"]) / "L2HC/rust.log"
    offset = log.stat().st_size
    poll.start()
    try:
        with (
            warnings.catch_warnings(record=True) as notices,
            loopback.recorder(RATE, channels=2, blocksize=RATE // 10) as recorder,
        ):
            warnings.simplefilter("always")
            for thread in outputs:
                thread.start()
            start = last = time.monotonic()
            while last - start < args.seconds:
                projections.append(projection(recorder.record(BLOCK)))
                now = time.monotonic()
                max_delay = max(max_delay, now - last)
                last = now
                if len(projections) % 250 == 0:
                    emit(
                        "progress",
                        seconds=round(now - start, 2),
                        blocks=len(projections),
                    )
                if errors and not play.is_alive():
                    break
    except DEVICE_ERRORS as exc:
        errors.append(f"Loopback: {exc!r}")
    finally:
        stop.set()
        end = log.stat().st_size
        poll.join(4)
        for thread in outputs:
            if thread.ident is not None:
                thread.join(2)
    with log.open("rb") as report:
        report.seek(offset)
        devices.log(report.read(max(0, end - offset)).splitlines())
    discontinuities = sum("discontinuity" in str(n.message) for n in notices)
    stats = {}
    try:
        stats = analyze(projections)
    except RuntimeError as exc:
        errors.append(str(exc))
    ok = (
        not errors
        and not poll.is_alive()
        and not any(thread.is_alive() for thread in outputs)
        and devices.polls >= args.seconds
        and devices.stable
        and devices.restarts >= args.min_restarts
        and not discontinuities
        and not stats["gap_count"]
        and not stats["phase_jumps"]
        and len(projections) >= args.seconds * 50 - 5
        and max_delay < 0.15
    )
    emit(
        "result",
        ok=ok,
        **stats,
        discontinuities=discontinuities,
        max_read_ms=round(max_delay * 1000, 2),
        endpoints_ports_and_default_stable=devices.stable,
        polls=devices.polls,
        restarts_during_pilot=devices.restarts,
        errors=errors[:5],
    )
    return 0 if ok else (1 if stats else 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=40)
    parser.add_argument("--wait", type=int, default=45)
    parser.add_argument("--min-restarts", type=int, default=1)
    parser.add_argument(
        "--feed-winclip",
        action="store_true",
        help="also play a quiet 450 Hz signal into WinClip",
    )
    parser.add_argument(
        "--bluetooth-id", default="1209:0001", help="virtual HCI VID:PID"
    )
    parser.add_argument("--audio-id", default="1209:0002", help="USB speaker VID:PID")
    parser.add_argument(
        "--speaker-id",
        help="exact Bose endpoint ID to disambiguate multiple active pairs",
    )
    args = parser.parse_args()
    if not 3 <= args.seconds <= 180 or args.wait < 1 or args.min_restarts < 0:
        parser.error(
            "Expected 3..180 seconds, positive wait and non-negative restart count"
        )
    for value in (args.bluetooth_id, args.audio_id):
        if not re.fullmatch(r"[\da-fA-F]{4}:[\da-fA-F]{4}", value):
            parser.error("Expected VID:PID")
    try:
        return run(args)
    except DEVICE_ERRORS as exc:
        emit("error", ok=False, error=str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
