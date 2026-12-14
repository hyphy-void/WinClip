import math
from pathlib import Path


CASES = [(48000, 24, 2, 320), (48000, 16, 1, 480),
         (44100, 16, 2, 640), (88200, 24, 2, 960), (96000, 32, 2, 960)]


def vectors():
    for rate, bits, channels, kbps in CASES:
        samples = 960 if rate > 48000 else 480
        pcm = bytearray()
        for i in range(samples * 4 + 17):
            for ch in range(channels):
                # Integer triangle waves plus an impulse and a silent interval.
                v = abs((i * (907 + ch * 456)) % 65536 - 32768) - 16384
                if i < samples:
                    v = 12000 if i == 5 else 0
                pcm.extend((v << (bits - 16)).to_bytes(bits // 8, "little", signed=True))
        yield f"{rate}-{bits}-{channels}-{kbps}", bytes(pcm)

    # A longer, frame-aligned stereo tone with different frequencies per channel.
    pcm = bytearray()
    for i in range(480 * 50):
        for freq in (440, 661):
            v = round(6000000 * math.sin(2 * math.pi * freq * i / 48000))
            pcm.extend(v.to_bytes(3, "little", signed=True))
    yield "48000-24-2-640", bytes(pcm)


if __name__ == "__main__":
    for name, pcm in vectors():
        Path(name + ".pcm").write_bytes(pcm)
