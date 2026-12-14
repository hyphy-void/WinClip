"""Compare two Release DLLs on identical streams. No audio device required."""

import argparse
import ctypes
import random
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from player.audio import Encoder  # noqa: E402


def compare(reference, candidate, rate, bitrate):
    timers = [[], []]
    encoders = []
    rng = random.Random(42)
    try:
        for dll in (reference, candidate):
            library = ctypes.CDLL(str(dll.resolve()))
            with patch("player.audio.ct.CDLL", return_value=library):
                encoders.append(Encoder(rate, bitrate))
        for frame in range(1000):
            pcm = rng.randbytes(rate * 6 // 100)
            outputs = []
            for index in (frame % 2, 1 - frame % 2):
                encoder = encoders[index]
                start = time.perf_counter_ns()
                outputs.append(encoder.encode(pcm))
                timers[index].append(time.perf_counter_ns() - start)
            if outputs[0] != outputs[1]:
                raise ValueError(f"Mismatch at {rate}/{bitrate}, frame {frame}")
        old, new = [statistics.median(t) / 1e6 for t in timers]
        print(f"{rate}/{bitrate}: 1000 matched, {old:.4f} -> {new:.4f} ms, {old/new:.2f}x")
    finally:
        for encoder in encoders:
            encoder.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.reference.samefile(args.candidate):
        parser.error("Expected two different DLLs")
    for mode in [(48000, 320), (96000, 640), (96000, 960)]:
        compare(args.reference, args.candidate, *mode)
