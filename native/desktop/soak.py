"""Play a bounded stereo PCM24 reference through L2HC Audio and sample tray counters."""

import argparse
import json
import re
import time
import wave
from pathlib import Path

import numpy as np

from native.audio import endpoint
from native.session import HOME

SAMPLE = re.compile(
    r"Native L2HC (\d+) frames, (\d+) kbps, pending (\d+), "
    r"high=(\d+) nonzero=(\d+) peak=(\d+) late=(\d+) drops=(\d+)"
)
KEYS = ("frames", "rate", "pending", "high", "nonzero", "peak", "late", "drops")


def sample(text):
    found = None
    for line in text.splitlines():
        if (
            "Session unavailable" in line
            or "START accepted" in line
            or "INFO RESULT " in line
        ):
            found = None
        if match := SAMPLE.search(line):
            found = dict(zip(KEYS, map(int, match.groups()), strict=True))
    return found


def summary(start, end):
    delta = {
        k: end[k] - start[k] for k in ("frames", "high", "nonzero", "late", "drops")
    }
    if (
        delta["frames"] <= 0
        or min(delta.values()) < 0
        or max(delta["high"], delta["nonzero"]) > delta["frames"]
    ):
        raise ValueError("Invalid or reset counters")
    delta["high_percent"] = round(100 * delta["high"] / delta["frames"], 2)
    delta["low"] = delta["frames"] - delta["high"]
    return delta


def block(data):
    a = np.frombuffer(data, "u1").reshape(-1, 3).astype("i4")
    return (
        (((a[:, 2] << 24) | (a[:, 1] << 16) | (a[:, 0] << 8)) / 2147483648)
        .reshape(-1, 2)
        .astype("f")
    )


def run(path, seconds, output):
    log = HOME / "tray.log"
    pos = log.stat().st_size
    with endpoint._com(), wave.open(str(path)) as src:
        if (src.getframerate(), src.getsampwidth(), src.getnchannels()) != (
            96000,
            3,
            2,
        ) or not src.getnframes():
            raise ValueError("Expected 96 kHz stereo PCM24 WAV")
        speaker = endpoint.speaker()
        volume = endpoint._volume(speaker)
        if volume.GetMute() or volume.GetMasterVolumeLevelScalar() == 0:
            raise RuntimeError("L2HC Audio muted")
        with (
            output.open("x", encoding="utf8") as out,
            speaker.player(96000, channels=2, blocksize=960) as player,
        ):
            begin = time.monotonic()
            last = begin
            start = None
            end = None
            sent = 0
            while sent < seconds * 96000:
                data = src.readframes(min(96000, seconds * 96000 - sent))
                if not data:
                    src.rewind()
                    continue
                player.play(block(data))
                sent += len(data) // 6
                with log.open("rb") as f:
                    if f.seek(0, 2) < pos:
                        raise RuntimeError("Log rotated during measurement")
                    f.seek(pos)
                    text = f.read().decode("utf8", errors="replace")
                    pos = f.tell()
                if any(
                    s in text
                    for s in ("Session unavailable", "START accepted", "INFO RESULT ")
                ):
                    raise RuntimeError("Stream interrupted")
                now = time.monotonic()
                if row := sample(text):
                    row["seconds"] = round(now - begin, 3)
                    row["stamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    print(json.dumps(row), file=out, flush=True)
                    start = start or row
                    end = row
                    last = now
                if now - last > 12:
                    raise RuntimeError("No new encoder heartbeat")
                if sent % (60 * 96000) == 0:
                    print("Playback seconds", sent // 96000, end, flush=True)
            if start and end and start != end:
                print(
                    "Complete", round(time.monotonic() - begin, 2), summary(start, end)
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=1800)
    args = parser.parse_args()
    if args.seconds < 15:
        parser.error("Need at least 15 seconds for counter samples")
    run(args.wav, args.seconds, args.output)
