"""Run WAV end-to-end tests, optionally comparing raw Linux outputs too."""
import hashlib
from pathlib import Path
from struct import pack
import subprocess
import sys
import tempfile

from vectors import vectors


def chunk(tag, data):
    return tag + pack("<I", len(data)) + data + bytes(len(data) % 2)


def wave_file(rate, bits, channels, pcm, tag=1):
    align = channels * bits // 8
    fmt = pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    if tag == 0xfffe:
        fmt += pack("<HHI", 22, bits, 3) + bytes.fromhex("0100000000001000800000aa00389b71")
    body = (b"WAVE" + chunk(b"JUNK", b"abc") + chunk(b"fmt ", fmt)
            + chunk(b"data", pcm) + chunk(b"LIST", b"INFO"))
    return b"RIFF" + pack("<I", len(body)) + body


def run(directory):
    exe = Path(sys.argv[1]).resolve()
    reference = Path(__file__).with_name("linux_fast.sha256")
    hashes = {name: digest for digest, name in
              (line.split() for line in reference.read_text().splitlines())}
    wav = directory / "测试 输入.wav"
    out = directory / "输出.l2hc"
    for name, pcm in vectors():
        rate, bits, channels, kbps = map(int, name.split("-"))
        wav.write_bytes(wave_file(rate, bits, channels, pcm, 0xfffe if bits == 32 else 1))
        options = [] if kbps == 320 else ["-b", str(kbps)]
        subprocess.run([exe, *options, wav, out], check=True)
        actual = out.read_bytes()
        filename = name + ".l2hc"
        if len(sys.argv) > 2:
            expected = (Path(sys.argv[2]) / filename).read_bytes()
            if actual != expected:
                offset = next((i for i, (a, b) in enumerate(zip(actual, expected))
                               if a != b), min(len(actual), len(expected)))
                raise AssertionError(f"{name}: Linux mismatch at byte {offset}")
        if hashlib.sha256(actual).hexdigest() != hashes.pop(filename):
            raise AssertionError(f"{name}: Linux SHA-256 mismatch")
        print(name, len(actual), "bytes OK")
        out.unlink()
    if hashes:
        raise AssertionError(f"Missing cases: {hashes}")

    def reject(*options):
        result = subprocess.run([exe, *options, wav, out], capture_output=True)
        if result.returncode not in (1, 2) or not result.stderr:
            raise AssertionError(result)

    valid = wave_file(48000, 16, 2, bytes(1920))
    wav.write_bytes(valid)
    out.write_bytes(b"keep")
    reject()
    if out.read_bytes() != b"keep":
        raise AssertionError("Existing output changed")
    out.unlink()
    reject("--bitrate", "123")
    for bad in (b"bad", valid[:-20], wave_file(48000, 32, 2, bytes(8), 3),
                wave_file(22050, 16, 1, bytes(2)), wave_file(48000, 16, 2, bytes(3))):
        wav.write_bytes(bad)
        reject()
        if out.exists():
            raise AssertionError("Partial output left behind")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
