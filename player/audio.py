"""PCM sources and the native encoder ABI."""

import ctypes as ct
from pathlib import Path

import numpy as np


class Encoder:
    def __init__(self, rate, bitrate=320):
        self.samples = rate // 100
        self.dll = dll = ct.CDLL(
            str(
                Path(__file__).resolve().parents[1]
                / "build/dll/Release/l2hc_native.dll"
            )
        )
        dll.l2hc_native_create.restype = ct.c_void_p
        configure = (
            dll.l2hc_native_set_v2_96k if rate == 96000 else dll.l2hc_native_set_param
        )
        configure.argtypes = [ct.c_void_p, ct.c_char_p]
        dll.l2hc_native_encode.argtypes = [
            ct.c_void_p,
            ct.c_char_p,
            ct.c_uint32,
            ct.c_void_p,
            ct.POINTER(ct.c_uint32),
        ]
        dll.l2hc_native_destroy.argtypes = [ct.c_void_p]
        self.handle = dll.l2hc_native_create()
        self.rate = rate
        self.configure = configure
        try:
            self.set_bitrate(bitrate)
        except Exception:
            self.close()
            raise
        self.buffer = ct.create_string_buffer(1320)

    def set_bitrate(self, bitrate):
        import struct

        if not self.handle or self.configure(
            self.handle, struct.pack("<Ihhhh", self.rate, 24, 2, self.samples, bitrate)
        ):
            raise RuntimeError("encoder init failed")
        self.frame_bytes = bitrate * 10 // 8

    def encode(self, pcm):
        length = ct.c_uint32()
        if (
            len(pcm) != self.samples * 6
            or self.dll.l2hc_native_encode(
                self.handle, pcm, len(pcm), self.buffer, ct.byref(length)
            )
            or length.value != self.frame_bytes
        ):
            raise RuntimeError("bad L2HC frame")
        return self.buffer.raw[: length.value]

    def close(self):
        if self.handle:
            self.dll.l2hc_native_destroy(self.handle)
            self.handle = None


def pcm24(audio):
    return (
        (np.clip(audio, -1, 1) * 8388607)
        .astype("<i4", order="C")
        .view("u1")
        .reshape(-1, 4)[:, :3]
        .tobytes()
    )


def test_frame(index, rate, tone, gain=0.14):
    n = rate // 100
    if not tone or index % 250 < 50 or index % 250 >= 200:
        return bytes(n * 6)
    note = (index % 250 - 50) // 50
    t = ((index % 50) * n + np.arange(n)) / rate
    env = np.clip(np.minimum(t, 0.4 - t) * 30, 0, 1)
    y = 0.25 * gain * env * np.sin(2 * np.pi * (330, 440, 554)[note] * t)
    return pcm24(np.column_stack((y, y)))


def loopback(rate, gain, stop):
    # The COM endpoint, recorder and imports all belong to the capture thread.
    import warnings

    import soundcard as sc

    # WASAPI may repeat this warning for every silent buffer.
    warnings.filterwarnings(
        "once", message="data discontinuity in recording", category=RuntimeWarning
    )

    speaker = sc.default_speaker()
    mic = sc.get_microphone(speaker.id, include_loopback=True)
    if not mic.isloopback:
        raise RuntimeError("Expected a WASAPI loopback endpoint")
    print("Windows loopback:", speaker.name, flush=True)
    with mic.recorder(rate, channels=2, blocksize=rate // 100) as recorder:
        while not stop.is_set():
            audio = recorder.record(rate // 100)
            yield pcm24(audio * gain)


def wave_input(path, rate, gain):
    import wave

    with wave.open(str(path), "rb") as f:
        width, channels = f.getsampwidth(), f.getnchannels()
        if f.getframerate() != rate or width not in (2, 3, 4) or channels not in (1, 2):
            raise ValueError(f"Expected {rate} Hz PCM, 16/24/32 bit, mono/stereo")
        while raw := f.readframes(rate // 100):
            raw = raw.ljust(rate // 100 * width * channels, b"\0")
            if width == 3:
                u = np.frombuffer(raw, "u1").reshape(-1, 3).astype(np.int32)
                x = ((u[:, 2] << 24) | (u[:, 1] << 16) | (u[:, 0] << 8)) / 2147483648
            else:
                x = np.frombuffer(raw, f"<i{width}") / (1 << (8 * width - 1))
            yield pcm24(
                np.broadcast_to(x.reshape(-1, channels), (rate // 100, 2)) * gain
            )


async def frames(args, stats):
    import asyncio
    import queue
    import threading

    if args.source == "system":
        stop = threading.Event()
        q = queue.Queue(maxsize=8)

        def capture():
            try:
                for pcm in loopback(args.rate, args.gain, stop):
                    if q.full():
                        try:
                            q.get_nowait()
                            stats["capture_drops"] += 1
                        except queue.Empty:
                            pass
                    q.put_nowait(pcm)
            except Exception as exc:  # noqa: BLE001 - relay capture errors to the streaming task
                q.put(exc)

        worker = threading.Thread(target=capture, daemon=True)
        worker.start()
    elif args.source == "wav":
        wav = wave_input(args.wav, args.rate, args.gain)

    i = 0
    try:
        while not args.seconds or i < args.seconds * 100:
            if args.source == "system":
                try:
                    data = await asyncio.to_thread(q.get, True, 3)
                except queue.Empty:
                    raise TimeoutError("No loopback data for three seconds") from None
                if isinstance(data, Exception):
                    raise data
            elif args.source == "wav":
                data = next(wav, None)
                if data is None:
                    break
            else:
                data = test_frame(i, args.rate, args.source == "tone", args.gain)
            yield data
            i += 1
    finally:
        if args.source == "system":
            stop.set()
            worker.join(timeout=1)
        elif args.source == "wav":
            wav.close()
