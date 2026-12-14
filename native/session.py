"""Per-user native player. No USB ownership, pairing or driver changes."""

import argparse
import asyncio
import json
import logging
import os
import signal
import threading
from pathlib import Path

import win32api
import win32event
import winerror

from . import hiecho, protocol
from .audio import endpoint
from .bth.radio import Radio, devices

HOME = Path(os.environ["LOCALAPPDATA"]) / "L2HC"
STOP = HOME / "native.stop"
MUTEX = r"Local\L2HC.Native.Session"


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["status", "stop", "probe", "play", "watch"],
        nargs="?",
        default="status",
    )
    parser.add_argument(
        "--source",
        choices=["endpoint", "system", "tone", "wav"],
        default="endpoint",
    )
    parser.add_argument("--endpoint-id")
    parser.add_argument(
        "--bitrate", choices=["auto", "960", "640", "320"], default="auto"
    )
    parser.add_argument("--warmup", type=int)
    parser.add_argument("--rate", type=int, choices=(48000, 96000), default=96000)
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--gain", type=float)
    parser.add_argument(
        "--no-route", action="store_true", help="Keep the current default output"
    )
    parser.add_argument("--wav", type=Path)
    cli = parser.parse_args(argv)
    virtual = cli.source == "endpoint"
    watch_endpoint = cli.action == "watch" and virtual
    if cli.gain is None:
        # The virtual speaker mix already includes Windows volume adjustments.
        cli.gain = 1.0 if watch_endpoint else 0.1
    if cli.action == "watch" and (
        cli.seconds or not (virtual or cli.source == "system")
    ):
        parser.error("watch requires continuous endpoint playback")
    source = "probe" if cli.action == "probe" else ("system" if virtual else cli.source)
    flags = [
        "native",
        "--rate",
        str(cli.rate),
        "--source",
        source,
        "--bitrate",
        cli.bitrate,
        "--gain",
        str(cli.gain),
        "--seconds",
        str(cli.seconds),
        "--stop-file",
        str(STOP),
    ]
    if cli.wav:
        flags += ["--wav", str(cli.wav)]
    if cli.warmup is not None:
        flags += ["--warmup", str(cli.warmup)]
    args = protocol.options(flags)
    args.virtual_endpoint = virtual and cli.action != "probe"
    args.endpoint_id = cli.endpoint_id
    args.auto_route = watch_endpoint and not cli.no_route
    return cli.action, args


async def session(args):
    paths = devices()
    if len(paths) != 1:
        raise RuntimeError(
            f"Expected one native L2HC profile interface, found {len(paths)}"
        )
    capture = {"capture_drops": 0}
    pcm = None
    if args.virtual_endpoint:
        # Refuse to capture any ordinary speaker. Explicitly select the virtual render mix.
        pcm = endpoint.async_frames(
            gain=args.gain,
            stats=capture,
            auto_route=args.auto_route,
            rate=args.rate,
            endpoint_id=args.endpoint_id,
        )
    async with Radio(paths[0]) as radio:
        with hiecho.advertise():
            stats = await protocol.run(radio, args, pcm=pcm, capture=capture)
    print("RESULT", json.dumps(stats), flush=True)
    return stats


async def run(action, args):
    if action != "watch":
        stats = await session(args)
        return 0 if stats["seid"] is not None else 2
    delay = 0.5
    while not STOP.exists():
        report = getattr(args, "report", None)
        if report:
            report("connecting", 0)
        try:
            await session(args)
            delay = 0.5
        except (RuntimeError, OSError, ValueError) as exc:
            if report:
                report("retry", 0)
            if getattr(exc, "winerror", None) in (21, 31, 71):
                delay = 0.5
            logging.getLogger(__name__).warning(
                "Session unavailable: %s. Retry in %gs",
                str(exc) or type(exc).__name__,
                delay,
            )
        for _ in range(int(delay * 4)):
            if STOP.exists():
                break
            await asyncio.sleep(0.25)
        delay = min(5, delay * 2)
    return 0


def main(argv=None, report=None, sample=None):
    action, args = parse(argv)
    args.report = report
    args.sample = sample
    handle = win32event.CreateMutex(None, False, MUTEX)
    running = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
    try:
        if action == "status":
            print(
                json.dumps(
                    {
                        "running": running,
                        "profile_interfaces": len(devices()),
                        "encoder": (
                            Path(__file__).resolve().parents[1]
                            / "build/dll/Release/l2hc_native.dll"
                        ).is_file(),
                    }
                )
            )
            return 0
        if action == "stop":
            if running:
                STOP.touch()
            return 0
        if running:
            raise RuntimeError("Native player is already running")
        HOME.mkdir(parents=True, exist_ok=True)
        STOP.unlink(missing_ok=True)
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, lambda *_: STOP.touch())
        return asyncio.run(run(action, args))
    finally:
        handle.Close()
