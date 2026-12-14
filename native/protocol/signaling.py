"""AVDTP 1.3 source signaling over a pair of Windows-owned L2CAP channels."""

import asyncio
from contextlib import suppress

from bumble.avdtp import AVDTP_PSM
from bumble.avdtp import SignalIdentifier as Signal

# AVDTP 1.3 sections 8.4–8.6. Single local Audio Source SEP (SEID 1).
LOCAL = 1 << 2
COMMAND, GENERAL_REJECT, ACCEPT, REJECT = range(4)
SINGLE, START, CONTINUE, END = range(4)
TIMEOUT = 5


class Rejected(RuntimeError):
    pass


def capabilities(data):
    """Decode transport and audio codec service categories, checking all lengths."""
    transport = False
    codecs = []
    while data:
        if len(data) < 2 or 2 + data[1] > len(data):
            raise ValueError("Truncated AVDTP service capability")
        kind, size = data[:2]
        body, data = data[2 : 2 + size], data[2 + size :]
        if kind == 1 and not body:
            transport = True
        elif kind == 7 and size >= 2 and body[0] >> 4 == 0:
            codecs.append((body[1], body[2:]))
    return transport, codecs


def services(cie):
    # Media Transport, then Media Codec (audio, vendor-specific).
    return bytes([1, 0, 7, 2 + len(cie), 0, 255]) + cie


async def receive(channel):
    packet = await channel.recv()
    if len(packet) < 2:
        raise ConnectionError("Empty/truncated AVDTP signal")
    header = packet[0]
    kind = header >> 2 & 3
    if kind == SINGLE:
        return header >> 4, header & 3, packet[1] & 63, packet[2:]
    if kind != START or len(packet) < 3 or packet[1] < 2:
        raise ValueError("Invalid AVDTP START")
    data = bytearray(packet[3:])
    for index in range(1, packet[1]):
        part = await asyncio.wait_for(channel.recv(), TIMEOUT)
        packet_type = END if index == packet[1] - 1 else CONTINUE
        if not part or part[0] != (header & 0xF3) | packet_type << 2:
            raise ValueError("Invalid AVDTP continuation")
        data.extend(part[1:])
        if len(data) > 65535:
            raise ValueError("AVDTP signal too large")
    return header >> 4, header & 3, packet[2] & 63, bytes(data)


class Signaling:
    """One locally initiated transaction at a time, plus asynchronous peer commands."""

    def __init__(self, channel, local_cie):
        self.channel = channel
        self.local_cie = local_cie
        self.configuration = None
        self.lock = asyncio.Lock()
        self.label = 0
        self.reply = None
        self.reader = asyncio.create_task(self._read())

    async def _write(self, packet):
        if len(packet) > self.channel.peer_mtu:
            raise ValueError("AVDTP signal exceeds negotiated MTU")
        async with self.lock:
            await asyncio.wait_for(self.channel.send(packet), TIMEOUT)

    async def close(self):
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.channel.close()

    def check(self):
        if self.reader.done():
            self.reader.result()
            raise ConnectionError("AVDTP signaling closed")

    async def command(self, signal, payload=b""):
        self.check()
        self.label = (self.label + 1) % 16
        self.reply = asyncio.get_running_loop().create_future()
        try:
            await self._write(bytes([self.label << 4, signal]) + payload)
            done, _ = await asyncio.wait(
                (self.reader, self.reply),
                timeout=TIMEOUT,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if self.reply not in done:
                self.check()
                raise TimeoutError(f"AVDTP {signal.name} response timeout")
            kind, received, data = self.reply.result()
            if received != signal:
                raise ValueError(f"AVDTP mismatched signal for {signal.name}")
            if kind != ACCEPT:
                raise Rejected(f"AVDTP {signal.name} rejected ({data.hex()})")
            return data
        finally:
            self.reply = None

    async def _read(self):
        while True:
            label, kind, signal, data = await receive(self.channel)
            if kind != COMMAND:
                if self.reply and not self.reply.done() and label == self.label:
                    self.reply.set_result((kind, signal, data))
                continue
            result, body = self._respond(signal, data)
            await self._write(bytes([label << 4 | result, signal]) + body)
            if result == ACCEPT and signal in (
                Signal.ABORT,
                Signal.CLOSE,
                Signal.SUSPEND,
            ):
                self.configuration = (
                    None if signal != Signal.SUSPEND else self.configuration
                )
                raise ConnectionError(f"Peer stopped stream: {Signal(signal).name}")

    def _respond(self, signal, data):
        if signal == Signal.DISCOVER:
            return ACCEPT, bytes([LOCAL | (2 if self.configuration else 0), 0])
        if not 1 <= signal <= Signal.DELAYREPORT:
            return GENERAL_REJECT, b""
        if not data or data[0] != LOCAL:
            return REJECT, b"\x12"
        if signal in (Signal.GET_CAPABILITIES, Signal.GET_ALL_CAPABILITIES):
            return ACCEPT, services(self.local_cie)
        if self.configuration:
            if signal == Signal.GET_CONFIGURATION:
                return ACCEPT, services(self.configuration)
            if signal in (Signal.ABORT, Signal.CLOSE, Signal.SUSPEND) or (
                signal == Signal.DELAYREPORT and len(data) == 3
            ):
                return ACCEPT, b""
        return REJECT, b"\x31"

    async def discover(self):
        endpoints = await self.command(Signal.DISCOVER)
        if len(endpoints) % 2:
            raise ValueError("Truncated AVDTP endpoint list")
        for first, second in zip(endpoints[::2], endpoints[1::2]):
            seid = first >> 2
            if not 1 <= seid <= 62 or second & 0xF8 != 8:
                continue  # only audio sinks
            ident = bytes([seid << 2])
            try:
                raw = await self.command(Signal.GET_ALL_CAPABILITIES, ident)
            except Rejected:
                try:
                    raw = await self.command(Signal.GET_CAPABILITIES, ident)
                except Rejected:
                    continue
            transport, codecs = capabilities(raw)
            for codec, cie in codecs:
                yield {
                    "seid": seid,
                    "in_use": bool(first & 2),
                    "codec": codec,
                    "cie": cie.hex(),
                    "transport": transport,
                }

    async def open(self, radio, seid, cie):
        self.remote = bytes([seid << 2])
        await self.command(
            Signal.SET_CONFIGURATION, self.remote + bytes([LOCAL]) + services(cie)
        )
        self.configuration = cie
        await self.command(Signal.OPEN, self.remote)
        return await asyncio.wait_for(radio.open(AVDTP_PSM), TIMEOUT)

    async def abort(self):
        if self.configuration and not self.reader.done():
            with suppress(Exception):
                await self.command(Signal.ABORT, self.remote)
