"""Offline, packet-level FreeClip 2 peer. Never opens a Bluetooth device."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from native.bth import radio as driver
from player import audio

from . import _open_signaling, options, response, run, signaling
from .signaling import Rejected, capabilities, receive

OFFER = bytes.fromhex("01 00 07 0c 00 ff 7d020000374c02140160")
CONFIG = bytes.fromhex("68 04 01 00 07 0c 00 ff 7d020000374c02100160")


class Channel:
    peer_mtu = 895

    def __init__(self):
        self.rx = asyncio.Queue()
        self.tx = []
        self.closed = False
        self.fail = False

    async def send(self, packet):
        if self.fail:
            raise OSError("simulated transport failure")
        self.tx.append(packet)

    async def recv(self):
        return await self.rx.get()

    async def close(self):
        self.closed = True


class Headset(Channel):
    endpoints = bytes.fromhex("0808 6808")
    reject = None
    abort = False

    async def send(self, packet):
        await super().send(packet)
        if packet[0] & 3:
            return
        label, signal = packet[:2]
        reply = bytes([label | 2, signal])
        if self.reject == signal:
            reply = bytes([label | 3, signal, 0x31])
        elif signal == 1:
            # A remote Discover during our request, then an unrelated reply.
            self.rx.put_nowait(bytes.fromhex("f0 01"))
            self.rx.put_nowait(bytes.fromhex("e2 01"))
            reply += self.endpoints
        elif signal in (2, 12):
            if packet[2] == 8:
                reply += bytes.fromhex("0100 0706 0000 3fff0235")
            else:
                # START, END for the complete V2 capabilities.
                self.rx.put_nowait(bytes([label | 6, 2, signal]) + OFFER[:5])
                reply = bytes([label | 14]) + OFFER[5:]
        self.rx.put_nowait(reply)
        if signal == 7 and self.abort:
            self.rx.put_nowait(bytes.fromhex("20 0a 04"))


class Radio(driver.Radio):
    """Use the native radio and slot management, mocking only kernel I/O."""

    def __init__(self):
        super().__init__("offline")
        self.control = Headset()
        self.media = Channel()
        self.opened = []
        self.echoes = []

    async def call(self, op, data, capacity):
        if op == driver.PING:
            self.echoes.append(data[1:3].hex())
            reply = response(data) or data
            if len(reply) > capacity:
                raise OSError("response does not fit BthPort")
            return reply
        channel = (self.control, self.media)[data[0]]
        if op == driver.OPEN:
            self.opened.append(channel)
            return channel.peer_mtu.to_bytes(2, "little")
        if op == driver.SEND:
            await channel.send(data[1:])
            return b""
        if op == driver.RECV:
            return await channel.recv()
        if op == driver.CLOSE:
            await channel.close()
            return b""
        raise AssertionError(f"unexpected IOCTL {op}")


async def blocks(n):
    for i in range(n):
        yield audio.test_frame(65 + i, 96000, True)


class TestProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_busy_after_wake(self):
        busy = OSError("busy")
        busy.winerror = 71
        radio = Mock(open=AsyncMock(side_effect=[busy, busy, "channel"]))
        with patch("native.protocol.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertEqual(await _open_signaling(radio, None), "channel")
            self.assertEqual([c.args[0] for c in sleep.await_args_list], [0.25, 0.5])
            radio.open = AsyncMock(side_effect=busy)
            with self.assertRaises(OSError):
                await _open_signaling(radio, None)
            self.assertEqual(radio.open.await_count, 7)
            radio.open = AsyncMock(side_effect=ConnectionError("down"))
            with self.assertRaises(ConnectionError):
                await _open_signaling(radio, None)
            self.assertEqual(radio.open.await_count, 1)

    def setUp(self):
        self.radio = Radio()
        self.args = options(["peer", "--bitrate", "auto", "--warmup", "0"])
        self.control = self.radio.control
        self.media = self.radio.media

    def tearDown(self):
        self.assertFalse(self.radio.slots)

    async def test_fixed_48khz(self):
        async def pcm():
            for _ in range(3):
                yield bytes(480 * 6)

        args = options(["peer", "--rate", "48000", "--bitrate", "320"])
        stats = await run(self.radio, args, pcm())
        self.assertEqual(stats["frames_by_kbps"], {320: 3})
        self.assertEqual(stats["payload_bytes"], 1200)
        self.assertTrue(
            any(p.endswith(bytes.fromhex("374c02040160")) for p in self.control.tx)
        )

    async def test_session(self):
        stats = await run(self.radio, self.args, blocks(4))
        self.assertTrue(self.control.closed and self.media.closed)
        self.assertEqual(stats["seid"], 26)
        self.assertEqual(stats["frames_by_kbps"], {960: 4})
        self.assertEqual(stats["non_silent"], 4)
        self.assertEqual(stats["echo_ok"], 4)
        self.assertEqual(self.radio.echoes, ["0101", "0501", "080a", "0501"])
        self.assertEqual(stats["payload_bytes"], 4800)
        self.assertIn(bytes.fromhex("f201 0400"), self.control.tx)
        commands = [p for p in self.control.tx if not p[0] & 3]
        self.assertEqual([p[1] for p in commands], [1, 12, 12, 3, 6, 7, 9, 8])
        self.assertEqual(commands[3][2:], CONFIG)
        self.assertTrue(all(p[2:] == b"\x68" for p in commands[4:]))
        self.assertEqual(len(self.media.tx), 8)
        for i, p in enumerate(self.media.tx):
            self.assertEqual(len(p), 613)
            self.assertEqual(int.from_bytes(p[2:4], "big"), i)
            self.assertEqual(int.from_bytes(p[4:8], "big"), i // 2 * 960)
            self.assertEqual(p[12], 1 - i % 2)
            if not i % 2:
                self.assertEqual(p[13], 0x7E)

    async def test_probe_in_use(self):
        self.args.source = "probe"
        self.control.endpoints = bytes.fromhex("6a08")
        stats = await run(self.radio, self.args)
        self.assertIsNone(stats["seid"])
        self.assertTrue(stats["offers"][0]["in_use"])
        self.assertEqual(self.radio.opened, [self.control])
        self.assertTrue(self.control.closed)

    async def test_missing_vendor_codec(self):
        self.control.endpoints = bytes.fromhex("0808")
        with self.assertRaisesRegex(RuntimeError, "No free L2HC"):
            await run(self.radio, self.args, blocks(1))
        self.assertEqual(self.radio.opened, [self.control])

    async def test_legacy_caps(self):
        self.args.source = "tone"
        self.args.seconds = 1
        self.args.adaptive = False
        self.args.bitrate = 640
        self.control.reject = 12
        stats = await run(self.radio, self.args)
        self.assertEqual(stats["frames_by_kbps"], {640: 100})
        self.assertTrue(all(len(p) == 813 for p in self.media.tx))

    async def test_abort_on_media_error(self):
        self.media.fail = True
        with self.assertRaisesRegex(OSError, "transport"):
            await run(self.radio, self.args, blocks(4))
        self.assertEqual(self.control.tx[-1][1:], bytes.fromhex("0a68"))
        self.assertTrue(self.control.closed and self.media.closed)

    async def test_abort_on_start_rejected(self):
        self.control.reject = 7
        with self.assertRaises(Rejected):
            await run(self.radio, self.args, blocks(1))
        self.assertEqual(self.control.tx[-1][1:], bytes.fromhex("0a68"))
        self.assertTrue(self.control.closed and self.media.closed)

    async def test_peer_abort(self):
        self.control.abort = True
        with self.assertRaisesRegex(ConnectionError, "Peer stopped"):
            await run(self.radio, self.args, blocks(4))
        self.assertIn(bytes.fromhex("220a"), self.control.tx)
        self.assertTrue(self.control.closed and self.media.closed)

    async def test_signaling_timeout(self):
        async def blackhole(packet):
            pass

        self.control.send = blackhole
        with (
            patch.object(signaling, "TIMEOUT", 0.1),
            self.assertRaisesRegex(TimeoutError, "DISCOVER"),
        ):
            await run(self.radio, self.args, blocks(1))
        self.assertTrue(self.control.closed)
        self.assertEqual(self.radio.opened, [self.control])

    async def test_stop_while_pcm_is_idle(self):
        released = asyncio.Event()

        async def idle():
            try:
                yield bytes(5760)
                self.args.stop_file.touch()
                await asyncio.Event().wait()
            finally:
                released.set()

        with tempfile.TemporaryDirectory() as folder:
            self.args.stop_file = Path(folder) / "stop"
            stats = await asyncio.wait_for(run(self.radio, self.args, idle()), 3)
        self.assertEqual(stats["frames"], 1)
        self.assertTrue(released.is_set())
        self.assertTrue(self.control.closed and self.media.closed)
        self.assertEqual([p[1] for p in self.control.tx if not p[0] & 3][-2:], [9, 8])

    async def test_disconnect_while_pcm_is_idle(self):
        released = asyncio.Event()

        async def idle():
            try:
                yield bytes(5760)
                self.control.rx.put_nowait(b"")
                await asyncio.Event().wait()
            finally:
                released.set()

        with self.assertRaisesRegex(ConnectionError, "channel disconnected"):
            await asyncio.wait_for(run(self.radio, self.args, idle()), 3)
        self.assertTrue(released.is_set())
        self.assertTrue(self.control.closed and self.media.closed)

    async def test_stalled_media_is_bounded(self):
        async def stall(packet):
            await asyncio.Event().wait()

        self.media.send = stall
        with self.assertRaisesRegex(ConnectionError, "backlog"):
            await asyncio.wait_for(run(self.radio, self.args, blocks(130)), 4)
        self.assertTrue(self.control.closed and self.media.closed)
        self.assertEqual(self.control.tx[-1][1:], bytes.fromhex("0a68"))

    async def test_adaptive_transport(self):
        # Delay one SDU long enough to trigger a genuine queue buildup. Run the
        # unmodified 15-second recovery window against a real monotonic clock.
        send = self.media.send

        async def stall(packet):
            if len(self.media.tx) == 4:
                await asyncio.sleep(0.16)
            await send(packet)

        self.media.send = stall
        rates = []
        samples = []
        self.args.sample = samples.append
        self.args.report = lambda state, rate: rates.append(rate)
        result = await run(self.radio, self.args, blocks(1680))
        self.assertEqual(rates[0], 960)
        self.assertIn(640, rates)
        self.assertIn(960, rates[rates.index(640) + 1 :])
        self.assertGreaterEqual(result["adaptive_down"], 1)
        self.assertGreaterEqual(result["adaptive_up"], 1)
        self.assertGreaterEqual(result["frames_by_kbps"][640], 1500)
        self.assertEqual(result["frames"], 1680)
        self.assertEqual([s.rate for s in samples], rates)
        self.assertTrue(any(s.remaining and s.rate == 640 for s in samples))
        self.assertEqual(samples[-1].up, result["adaptive_up"])
        self.assertEqual(samples[-1].peak, result["peak_pending"])
        self.assertEqual(len(self.media.tx), result["packets"])
        index = -1
        last_size = 0
        for i, packet in enumerate(self.media.tx):
            self.assertEqual(int.from_bytes(packet[2:4], "big"), i)
            if packet[12]:
                if index >= 0:
                    self.assertIn(last_size, (800, 1200))
                last_size = 0
                index += 1
            self.assertEqual(int.from_bytes(packet[4:8], "big"), index * 960)
            last_size += len(packet) - 13
        self.assertEqual(index + 1, result["frames"])
        self.assertEqual(last_size, 1200)
        self.assertTrue(self.control.closed and self.media.closed)

    async def test_malformed(self):
        with self.assertRaises(ValueError):
            capabilities(OFFER[:-1])
        self.media.rx.put_nowait(bytes.fromhex("16020c"))
        self.media.rx.put_nowait(bytes.fromhex("2e"))
        with self.assertRaises(ValueError):
            await receive(self.media)
