"""User-mode L2HC source for an existing BthPort connection.

The caller advertises the SDP records and owns the radio. This module owns the
two AVDTP channels only. It never opens a USB controller or replaces a driver.
"""

import asyncio
import sys
from contextlib import AsyncExitStack, closing
from dataclasses import dataclass
from pathlib import Path

from native import hiecho
from player.audio import Encoder, frames

from .signaling import AVDTP_PSM, TIMEOUT, Signal, Signaling

# player/play.py also runs as a script and imports its siblings by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "player"))
try:
    from player.play import V2, AdaptiveBitrate, media_packets, options, response
finally:
    sys.path.pop(0)

__all__ = ["options", "response", "run"]


def choose(offer, rate):
    cie = bytes.fromhex(offer["cie"])
    mask = {48000: 4, 96000: 16}[rate]
    if (
        not offer["in_use"]
        and offer["transport"]
        and offer["codec"] == 255
        and len(cie) >= 10
        and cie.startswith(V2 + b"\x02")
        and cie[7] & mask
        and cie[8] & 1
    ):
        return cie[:7] + bytes([mask, 1]) + cie[9:]
    return None


class Sender:
    """Bounded, ordered SDU queue. Only one L2CAP write is in flight."""

    def __init__(self, channel):
        self.channel = channel
        self.queue = asyncio.Queue(maxsize=100)
        self.active = 0
        self.worker = asyncio.create_task(self._write())

    @property
    def pending(self):
        # Software backlog, not the WinUSB controller's HCI ACL counter.
        return self.queue.qsize() + self.active

    async def _write(self):
        while True:
            packet = await self.queue.get()
            if packet is None:
                return
            self.active = 1
            await self.channel.send(packet)
            self.active = 0

    def put(self, packet):
        if self.worker.done():
            self.worker.result()
            raise ConnectionError("L2CAP sender stopped")
        if self.pending >= 100:
            raise ConnectionError("L2CAP media backlog reached 100 packets")
        self.queue.put_nowait(packet)

    async def drain(self):
        self.put(None)
        await asyncio.wait_for(self.worker, TIMEOUT)

    async def close(self):
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)


async def stream(signaling, channel, args, pcm, stats):
    # A Windows render endpoint may remain idle indefinitely. Watch the peer
    # and the outstanding transfer independently from the next PCM block.
    sender = Sender(channel)
    pump = asyncio.create_task(_pump(sender, args, pcm, stats))
    try:
        done, _ = await asyncio.wait(
            (pump, sender.worker, signaling.reader),
            return_when=asyncio.FIRST_COMPLETED,
        )
        signaling.check()
        if sender.worker in done:
            sender.worker.result()
        await pump
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        await sender.close()


async def _interruptible(source, stop_file):
    """Allow Stop during idle render periods without polling the disk per block."""
    if stop_file is None:
        async for block in source:
            yield block
        return

    async def wait_for_stop():
        while not stop_file.exists():
            await asyncio.sleep(0.1)

    iterator = aiter(source)
    stopping = asyncio.create_task(wait_for_stop())
    pending = None
    try:
        while not stopping.done():
            pending = asyncio.ensure_future(anext(iterator))
            await asyncio.wait((pending, stopping), return_when=asyncio.FIRST_COMPLETED)
            if stopping.done():
                break
            try:
                block = pending.result()
            except StopAsyncIteration:
                return
            pending = None
            yield block
        stopping.result()
    finally:
        workers = [stopping] if pending is None else [stopping, pending]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


@dataclass(frozen=True)
class LinkSample:
    stamp: float
    frames: int
    rate: int
    high: int
    pending: int
    peak: int
    late: int
    drops: int
    down: int
    up: int
    remaining: int


async def _pump(sender, args, pcm, stats):
    """Feed exactly one 10 ms block per timestamp, preserving overlap at rate changes."""
    ramp = args.warmup * 100
    adaptive = AdaptiveBitrate(ramp) if args.adaptive else None
    rate = 640 if ramp else args.bitrate
    by_rate = {}
    count = packets = peak = total = nonzero = late = 0
    clock = asyncio.get_running_loop().time
    first = deadline = None
    report = getattr(args, "report", None)
    sample = getattr(args, "sample", None)
    last_rate = None
    async with AsyncExitStack() as stack:
        enc = stack.enter_context(closing(Encoder(args.rate, rate)))
        source = frames(args, stats) if pcm is None else pcm
        if hasattr(source, "aclose"):
            stack.push_async_callback(source.aclose)
        blocks = _interruptible(source, args.stop_file)
        stack.push_async_callback(blocks.aclose)
        async for block in blocks:
            desired = (
                adaptive.rate if adaptive else (640 if count < ramp else args.bitrate)
            )
            if desired != rate:
                enc.set_bitrate(desired)
                rate = desired
                print("Switched to", rate, "kbps at frame", count)
            encoded = enc.encode(block)
            if deadline is None:
                first = deadline = clock()
            await asyncio.sleep(max(0, deadline - clock()))
            now = clock()
            if now - deadline > 0.04:
                late += 1
                deadline = now
            for packet in media_packets(
                encoded, sender.channel.peer_mtu, packets, count * enc.samples
            ):
                if packet[12] == 0:
                    await asyncio.sleep(max(0, deadline + 0.004 - clock()))
                sender.put(packet)
                packets += 1
            pending = sender.pending
            if adaptive:
                adaptive.observe(pending)
            peak = max(peak, pending)
            total += len(encoded)
            count += 1
            nonzero += block.count(0) < len(block)
            by_rate[rate] = by_rate.get(rate, 0) + 1
            if rate != last_rate or count % 25 == 0:
                if report:
                    report("streaming", rate)
                if sample:
                    sample(
                        LinkSample(
                            clock(),
                            count,
                            rate,
                            by_rate.get(960, 0),
                            pending,
                            peak,
                            late,
                            stats["capture_drops"],
                            adaptive.drops if adaptive else 0,
                            adaptive.recoveries if adaptive else 0,
                            adaptive.remaining if adaptive else 0,
                        )
                    )
                last_rate = rate
            deadline += 0.01
            if count % 500 == 0:
                print(
                    f"Native L2HC {count} frames, {rate} kbps, pending {pending}, "
                    f"high={by_rate.get(960, 0)} nonzero={nonzero} peak={peak} "
                    f"late={late} drops={stats['capture_drops']}"
                )
            if args.seconds and count >= args.seconds * 100:
                break
        await sender.drain()
        if deadline is not None:
            await asyncio.sleep(max(0, deadline - clock()))
        elapsed = clock() - first if first is not None else 0
        stats.update(
            frames=count,
            non_silent=nonzero,
            packets=packets,
            frames_by_kbps=by_rate,
            peak_pending=peak,
            late_frames=late,
            payload_bytes=total,
            adaptive_down=adaptive.drops if adaptive else 0,
            adaptive_up=adaptive.recoveries if adaptive else 0,
            elapsed=round(elapsed, 3),
            payload_kbps=round(total * 0.008 / elapsed, 2) if elapsed else 0,
        )


async def _open_signaling(radio, stop):
    # The peer can answer Hiecho before accepting an outbound AVDTP channel.
    # Retry only the initial open, never a partially configured media channel.
    for delay in (0, 0.25, 0.5, 0.75, 1, 1, 1):
        if delay:
            await asyncio.sleep(delay)
        if stop and stop.exists():
            raise ConnectionAbortedError("Playback stopped")
        try:
            return await asyncio.wait_for(radio.open(AVDTP_PSM), TIMEOUT)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 71:
                raise
            busy = exc
    raise busy


async def run(radio, args, pcm=None, capture=None):
    """Open, negotiate, optionally stream, and release the remote audio SEP.

    With pcm=None, use player.audio's normal sources. An injected async iterator
    supplies gain-adjusted, packed 24-bit LE stereo blocks of 10 ms each.
    """
    echoes = await hiecho.negotiate(radio)
    local_cie = V2 + bytes.fromhex("02140160")
    raw = await _open_signaling(radio, args.stop_file)
    signal = Signaling(raw, local_cie)
    try:
        echoes = [*echoes, *await hiecho.refresh(radio)]
        stats = capture if capture is not None else {}
        stats.update(
            {
                "echo_ok": sum(echoes),
                "echo_total": len(echoes),
                "offers": [],
                "seid": None,
                "capture_drops": 0,
            }
        )
        chosen = None
        async for offer in signal.discover():
            stats["offers"].append(offer)
            print("AVDTP offer", offer)
            if not chosen:
                chosen = choose(offer, args.rate)
                if chosen:
                    stats["seid"] = offer["seid"]
        if args.source == "probe":
            return stats
        if not chosen:
            raise RuntimeError(
                f"No free L2HC V2 sink for {args.rate} Hz / 24 bit. Hiecho replies {sum(echoes)}/{len(echoes)}"
            )
        print("L2HC configuration", chosen.hex())
        try:
            media = await signal.open(radio, stats["seid"], chosen)
            try:
                if media.peer_mtu < 14:
                    raise ValueError("Insufficient L2CAP MTU")
                await signal.command(Signal.START, signal.remote)
                print("START accepted, media MTU", media.peer_mtu)
                await stream(signal, media, args, pcm, stats)
                await signal.command(Signal.SUSPEND, signal.remote)
                await signal.command(Signal.CLOSE, signal.remote)
                signal.configuration = None
            finally:
                await media.close()
        finally:
            await signal.abort()
        return stats
    finally:
        await signal.close()
