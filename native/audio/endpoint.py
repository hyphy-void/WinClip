"""WASAPI render loopback. Never fall back to an unrelated default device."""

import argparse
import asyncio
import contextlib
import logging
import re
import threading

import numpy as np
from pycaw.utils import AudioUtilities, ERole

from player.audio import pcm24

RATE = 96000
SAMPLES = RATE // 100
LOG = logging.getLogger(__name__)


@contextlib.contextmanager
def _com():
    # SoundCard initializes the importing thread only. The capture worker
    # and the optional verification worker each need their own apartment.
    import pythoncom

    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    except pythoncom.com_error as exc:
        if exc.hresult != -2147417850:  # RPC_E_CHANGED_MODE: already STA.
            raise
        yield
    else:
        try:
            yield
        finally:
            pythoncom.CoUninitialize()


def _is_l2hc(device):
    if not device.id.startswith("{0.0.0."):
        return bool(re.fullmatch(
            r"(?:.*\((?:\d+- )?L2HC Audio\)|L2HC Audio)", device.name, re.IGNORECASE
        ))
    import winreg
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path + "\\" + device.id.split(".")[-1] + r"\Properties") as key:
            value, _ = winreg.QueryValueEx(key, "{a8b865dd-2e3d-4094-ad97-e593a70c75d6},8")
            return value.casefold() == r"root\l2hcaudio"
    except OSError:
        return False


def speaker(endpoint_id=None):
    """Call in a COM-initialized thread. Match localized names and exact IDs."""
    import soundcard as sc

    matches = [
        device
        for device in sc.all_speakers()
        if (endpoint_id is None or device.id == endpoint_id)
        and _is_l2hc(device)
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected one active L2HC Audio endpoint, found {len(matches)}"
        )
    return matches[0]


def _loopback(device):
    import soundcard as sc

    # SoundCard can do fuzzy lookup. Verify the exact endpoint after lookup.
    source = sc.get_microphone(device.id, include_loopback=True)
    if not source.isloopback or source.id != device.id:
        raise RuntimeError("WASAPI source is not the requested L2HC render mix")
    return source


def _volume(device):
    raw = AudioUtilities.GetDeviceEnumerator().GetDevice(device.id)
    return AudioUtilities.CreateDevice(raw).EndpointVolume


def media_defaults():
    """Read only the two render roles managed by the player."""
    enum = AudioUtilities.GetDeviceEnumerator()
    return {
        role: enum.GetDefaultAudioEndpoint(0, role.value).GetId()
        for role in (ERole.eConsole, ERole.eMultimedia)
    }


def restore_media(previous, target):
    for role, old in previous.items():
        try:
            enum = AudioUtilities.GetDeviceEnumerator()
            if (
                old != target
                and enum.GetDefaultAudioEndpoint(0, role.value).GetId() == target
            ):
                AudioUtilities.SetDefaultDevice(old, [role])
        except Exception:
            LOG.exception("Cannot restore previous %s output", role)


@contextlib.contextmanager
def _route(target):
    """Select media only after START and WASAPI open. Respect manual switches."""
    previous = media_defaults()
    try:
        for role, current in previous.items():
            if current != target:
                AudioUtilities.SetDefaultDevice(target, [role])
        LOG.info("Virtual output ready for media")
        yield
    finally:
        restore_media(previous, target)


class HalfRate:
    """Continuous stereo 96 -> 48 kHz FIR decimation before PCM24 quantization."""

    def __init__(self):
        taps = np.arange(-64, 65)
        kernel = np.sinc(taps * 44 / 96) * np.kaiser(129, 8)
        self.kernel = kernel / kernel.sum()
        self.tail = np.zeros((128, 2))

    def convert(self, block):
        data = np.concatenate((self.tail, block))
        self.tail[:] = data[-128:]
        return np.column_stack(
            [np.convolve(channel, self.kernel, "valid")[::2] for channel in data.T]
        )


def frames(stop, gain=1.0, endpoint_id=None, auto_route=False, rate=RATE):
    """Yield 10 ms of stereo PCM24 LE per block on a dedicated capture thread."""
    if not 0 <= gain <= 1:
        raise ValueError("gain must be between 0 and 1")
    with _com():
        device = speaker(endpoint_id)
        source = _loopback(device)
        volume = _volume(device)
        convert = HalfRate() if rate == 48000 else None
        silent = bytes(rate // 100 * 6)
        hold = 0
        with (
            source.recorder(RATE, channels=2, blocksize=SAMPLES) as recorder,
            _route(device.id) if auto_route else contextlib.nullcontext(),
        ):
            while not stop.is_set():
                block = recorder.record(SAMPLES)
                if block.shape != (SAMPLES, 2):
                    raise RuntimeError("Unexpected L2HC loopback channel layout")
                # Windows applies the scalar to this software mix, but mute can
                # expose a pre-fader signal. Drain buffered audio on unmute.
                if volume.GetMute() or volume.GetMasterVolumeLevelScalar() <= 0:
                    hold = 10
                if hold:
                    hold -= 1
                    if convert:
                        convert.tail.fill(0)
                    yield silent
                else:
                    if convert:
                        block = convert.convert(block)
                    yield pcm24(block * gain)


async def async_frames(
    gain=1.0, endpoint_id=None, stats=None, auto_route=False, rate=RATE
):
    """Bound latency to eight blocks. Keep all COM operations on one thread."""
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue(maxsize=8)
    stop = threading.Event()

    def offer(item):
        if stop.is_set():
            return
        if queue.full():
            queue.get_nowait()
            if stats is not None:
                stats["capture_drops"] = stats.get("capture_drops", 0) + 1
        queue.put_nowait(item)

    def capture():
        try:
            for block in frames(stop, gain, endpoint_id, auto_route, rate):
                if stop.is_set():
                    break
                loop.call_soon_threadsafe(offer, block)
        except Exception as error:  # noqa: BLE001 - relay WASAPI exceptions to the consumer
            if not stop.is_set():
                loop.call_soon_threadsafe(
                    offer, RuntimeError(f"Audio endpoint: {error}")
                )

    thread = threading.Thread(target=capture, name="L2hcLoopback", daemon=True)
    thread.start()
    try:
        while True:
            item = await asyncio.wait_for(queue.get(), timeout=3)
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        stop.set()
        await asyncio.to_thread(thread.join, 2)
        if thread.is_alive():
            raise TimeoutError("L2HC loopback worker did not exit")


def _check_tones(data):
    # Ignore startup and drain. Select the loudest 200 ms interval.
    blocks = data.reshape(-1, RATE // 5, 2)
    block = blocks[np.argmax(np.mean(blocks**2, axis=(1, 2)))]
    peaks = np.argmax(np.abs(np.fft.rfft(block, axis=0)), axis=0) * 5
    if tuple(peaks) != (440, 870) or np.min(np.std(block, axis=0)) < 0.0001:
        raise RuntimeError(f"Expected 440/870 Hz stereo, measured {peaks} Hz")
    return peaks


def verify(endpoint_id=None):
    """Render quiet tones into the selected endpoint and verify actual loopback."""
    from concurrent.futures import ThreadPoolExecutor

    with _com():
        device = speaker(endpoint_id)
        endpoint_id = device.id
        source = _loopback(device)

        def play():
            with _com():
                t = np.arange(RATE)[:, None] / RATE
                tone = np.sin(2 * np.pi * t * np.array([440, 870])) * 0.025
                speaker(endpoint_id).play(tone.astype("float32"), RATE)

        with (
            ThreadPoolExecutor(max_workers=1) as worker,
            source.recorder(RATE, channels=2, blocksize=SAMPLES) as reader,
        ):
            future = worker.submit(play)
            data = reader.record(2 * RATE)
            future.result()
        print("Stereo loopback verified (Hz)", _check_tones(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Play a quiet one-second stereo identification signal",
    )
    parser.add_argument("--endpoint-id")
    opts = parser.parse_args()
    if opts.verify:
        verify(opts.endpoint_id)
    else:
        with _com():
            print(speaker(opts.endpoint_id).name)
