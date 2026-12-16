"""FreeClip 2 A2DP source. See README for hardware and driver requirements."""

import argparse
import asyncio
import json
import logging
import struct
from contextlib import asynccontextmanager
from pathlib import Path

import mt6639
from bonds import HOME, Bonds
from bumble import a2dp, avdtp, core, device, l2cap, sdp
from bumble.transport import open_transport

V2 = bytes.fromhex("7d 02 00 00 37 4c")
PROFILE = bytes.fromhex("00 01 5a 81 e8 03 01 02 05")
SERVICES = bytes(range(1, 11))


def crc(data):
    value = 0
    for b in data:
        value ^= b << 8
        for _ in range(8):
            value = ((value << 1) ^ (0x8005 if value & 0x8000 else 0)) & 0xFFFF
    return struct.pack("<H", value)


def tlv(kind, data):
    return struct.pack("<BH", kind, len(data)) + data


def frame(svc, cmd, payload, magic=0x3F):
    data = bytes([magic, svc, cmd]) + payload
    return data + crc(data)


def fields(data):
    items = {}
    while len(data) >= 3:
        key, n = struct.unpack_from("<BH", data)
        if n > len(data) - 3:
            return {}
        items[key] = data[3 : 3 + n]
        data = data[3 + n :]
    return {} if data else items


def response(data):
    if len(data) < 8 or data[0] != 0x3F or crc(data[:-2]) != data[-2:]:
        return None
    svc, cmd = data[1:3]
    values = fields(data[3:-2])
    if not values:
        return None
    kind = next(iter(values))
    val = values[kind]
    if (svc, cmd) == (1, 1):
        payload = tlv(1, SERVICES)
    elif (svc, cmd) == (5, 1):
        payload = tlv(9, PROFILE)
    elif (svc, cmd) == (8, 10):
        audio = b"".join(values.get(i, b"") for i in range(1, 5))
        if len(audio) != 13:
            return None
        payload = tlv(45, audio)
    elif (svc, cmd) == (4, 3) and val.startswith(b"AT+HUAWEIBATTERY"):
        payload = tlv(kind, b"+HUAWEIBATTERY=OK")
    elif (svc, cmd) == (4, 3) and val.startswith(b"AT+XSHUAWEIF"):
        payload = tlv(kind, b"+XSHUAWEIF:3,1")
    elif svc == 9 or (svc, cmd) == (4, 2) or len(val) == 1:
        payload = tlv(127, b"\0")
    else:
        return None
    return frame(svc, cmd, payload, 0xF3)


def configure(dev):
    de = sdp.DataElement
    dev.sdp_service_records[0x10001] = a2dp.make_audio_source_service_sdp_records(
        0x10001
    )
    dev.sdp_service_records[0x10002] = [
        sdp.ServiceAttribute(0, de.unsigned_integer_32(0x10002)),
        sdp.ServiceAttribute(1, de.sequence([de.uuid(core.UUID.from_16_bits(0xFE35))])),
        sdp.ServiceAttribute(5, de.sequence([de.uuid(core.UUID.from_16_bits(0x1002))])),
        sdp.ServiceAttribute(0xFFFF, de.unsigned_integer_8(1)),
    ]
    manager = dev.l2cap_channel_manager
    default = manager.on_l2cap_echo_request

    def request(conn, cid, req):
        reply = response(req.data)
        print("Echo request", req.data[:3].hex(), "reply", bool(reply))
        if reply is None:
            return default(conn, cid, req)
        manager.send_control_frame(
            conn, cid, l2cap.L2CAP_Echo_Response(identifier=req.identifier, data=reply)
        )

    def received(conn, cid, rsp):
        data = rsp.data
        print(
            "Echo response",
            data[:3].hex(),
            len(data),
            "crc",
            crc(data[:-2]) == data[-2:],
        )

    manager.on_l2cap_echo_request = request
    manager.on_l2cap_echo_response = received


async def exchange_echo(conn, svc, cmd, payload, delay, *, responsive=True):
    manager = conn.device.l2cap_channel_manager
    request = l2cap.L2CAP_Echo_Request(
        identifier=manager.next_identifier(conn), data=frame(svc, cmd, payload)
    )
    if not responsive:
        manager.send_control_frame(conn, 1, request)
        await asyncio.sleep(delay)
        return False

    # Only one media negotiation runs per radio. Install the waiter before
    # sending and restore the normal handler even on disconnect or timeout.
    received = asyncio.Event()
    original = manager.on_l2cap_echo_response

    def response_received(peer, cid, rsp):
        original(peer, cid, rsp)
        data = rsp.data
        if (
            peer is conn
            and cid == 1
            and rsp.identifier == request.identifier
            and data[:3] == bytes((0xF3, svc, cmd))
            and crc(data[:-2]) == data[-2:]
            and fields(data[3:-2])
        ):
            received.set()

    manager.on_l2cap_echo_response = response_received
    try:
        manager.send_control_frame(conn, 1, request)
        try:
            await asyncio.wait_for(received.wait(), delay)
        except TimeoutError:
            return False
        return True
    finally:
        manager.on_l2cap_echo_response = original


async def negotiate(conn):
    await conn.authenticate()
    await conn.encrypt()
    print("Authenticated and encrypted")
    return await negotiate_media(conn)


async def release_signaling(conn, proto):
    channel = proto.l2cap_channel
    if (
        conn.device.connections.get(conn.handle) is conn
        and channel.state == l2cap.ClassicChannel.State.OPEN
    ):
        try:
            await asyncio.wait_for(channel.disconnect(), 2)
        except (core.BaseBumbleError, TimeoutError, RuntimeError):
            pass


async def negotiate_media(conn, *, responsive=False):
    async def echo(svc, cmd, payload, delay):
        nonlocal responsive
        # A missing or unrecognized reply selects the original timing for
        # the remainder of the sequence.
        responsive = await exchange_echo(
            conn, svc, cmd, payload, delay, responsive=responsive
        )

    await echo(1, 1, tlv(1, SERVICES), 0.08)
    await echo(5, 1, tlv(9, PROFILE), 0.1)
    await echo(9, 1, tlv(35, b"\1"), 0.06)
    await echo(
        8,
        10,
        tlv(1, struct.pack("<I", 19))
        + tlv(2, b"\1")
        + tlv(3, struct.pack("<H", 385))
        + tlv(4, struct.pack("<HHH", 280, 280, 280)),
        0.3,
    )
    proto = await avdtp.Protocol.connect(conn)
    try:
        await echo(5, 1, tlv(9, PROFILE), 0.2)
        endpoints = await proto.discover_remote_endpoints()
    except (Exception, asyncio.CancelledError):
        await release_signaling(conn, proto)
        raise
    match = None
    for ep in endpoints:
        for cap in ep.capabilities:
            if isinstance(cap, avdtp.MediaCodecCapabilities):
                info = bytes(cap.media_codec_information)
                print(
                    "SEID", ep.seid, "type", cap.media_codec_type, "CIE", info.hex(" ")
                )
                if ep.tsep == avdtp.AVDTP_TSEP_SNK and info.startswith(V2):
                    match = (proto, ep, info)
    if not match:
        await release_signaling(conn, proto)
        raise RuntimeError("No L2HC 2.0 sink offered")
    return match


def media_packets(frame, mtu, sequence, timestamp):
    # Only the first fragment starts a codec frame. All parts share a timestamp.
    room = mtu - 13
    if room <= 0:
        raise ValueError("No room for RTP payload")
    # Balance a two-packet frame to avoid a full MTU burst.
    if room < len(frame) <= room * 2:
        room = (len(frame) + 1) // 2
    for offset in range(0, len(frame), room):
        yield (
            struct.pack(
                ">BBHIIB",
                128,
                96,
                sequence & 65535,
                timestamp & 0xFFFFFFFF,
                1,
                int(offset == 0),
            )
            + frame[offset : offset + room]
        )
        sequence += 1


class AdaptiveBitrate:
    """Sample ACL backlog once per 10 ms frame, after all fragments are queued."""

    def __init__(self, warmup_frames):
        self.warmup = warmup_frames
        self.rate = 640 if self.warmup else 960
        self.busy = self.clean = self.drops = self.recoveries = 0
        self.high_frames = self.low_frames = self.hold = 0

    @property
    def remaining(self):
        """Minimum frames to promotion assuming the queue stays clean."""
        if self.rate == 960:
            return 0
        clean_target = 1500 if self.drops else 200
        return max(self.warmup, self.hold - self.low_frames, clean_target - self.clean)

    def observe(self, pending):
        if self.rate == 960:
            self.high_frames += 1
            if self.high_frames >= 4500:
                self.hold = 0
            self.busy = self.busy + 1 if pending >= 12 else 0
            if pending >= 24 or self.busy >= 5:
                self.rate = 640
                self.drops += 1
                # Penalize short-lived recoveries, never delay a safety downshift.
                self.hold = min(6000, self.hold + 1500)
                self.low_frames = self.high_frames = 0
                self.clean = self.busy = 0
        else:
            self.low_frames += 1
            self.clean = self.clean + 1 if pending <= 5 else 0
            if self.warmup:
                self.warmup -= 1
            if not self.remaining:
                self.rate = 960
                if self.drops:
                    self.recoveries += 1
                self.clean = 0
        return self.rate


def media_source(proto, info, rate):
    rate_mask = 4 if rate == 48000 else 16
    if len(info) < 10 or info[6] != 2 or not info[7] & rate_mask or not info[8] & 1:
        raise RuntimeError("Requested format not offered")
    chosen = V2 + bytes([2, rate_mask, 1, info[9]]) + info[10:]
    caps = avdtp.MediaCodecCapabilities(
        avdtp.MediaType.AUDIO, a2dp.CodecType.NON_A2DP, chosen
    )
    return proto.add_source(caps, None), chosen


class MediaSession:
    """A suspended AVDTP stream stays OPEN on the original signaling link."""

    def __init__(self, proto, ep, info):
        self.proto = proto
        self.ep = ep
        self.info = info
        self.sources = {}
        self.stream = None
        self.rate = None

    async def start(self, rate):
        async with asyncio.timeout(20):
            if self.stream and self.rate != rate:
                await self.close()
            if not self.stream:
                # Bumble retains each source and indexes its stream by local
                # SEID. Reuse the IDLE stream after CLOSE instead of allocating
                # another SEID on every change of sample rate.
                if rate not in self.sources:
                    self.sources[rate] = media_source(self.proto, self.info, rate)
                source, chosen = self.sources[rate]
                self.stream = await self.proto.create_stream(source, self.ep)
                print("SET_CONFIGURATION accepted", chosen.hex())
                await self.stream.open()
                self.rate = rate
                channel = self.stream.rtp_channel
                print("OPEN accepted MTU", channel.peer_mtu)
                if channel.peer_mtu < 14:
                    raise RuntimeError("Insufficient MTU")
            await self.stream.start()
            print("START accepted")
            return self.stream

    async def suspend(self):
        async with asyncio.timeout(5):
            await self.stream.stop()
            print("SUSPEND accepted")

    async def close(self):
        if self.stream:
            async with asyncio.timeout(5):
                await self.stream.close()
                self.stream = None
                print("CLOSE accepted")


@asynccontextmanager
async def media_stream(proto, ep, info, rate):
    media = MediaSession(proto, ep, info)
    stream = await media.start(rate)
    yield stream
    async with asyncio.timeout(5):
        await media.suspend()
        await media.close()


async def stream_audio(conn, proto, ep, info, args):
    from contextlib import AsyncExitStack, closing

    from audio import Encoder, frames

    async with AsyncExitStack() as stack:
        encoder = stack.enter_context(closing(Encoder(args.rate, args.bitrate)))
        stream = await stack.enter_async_context(
            media_stream(proto, ep, info, args.rate)
        )
        channel = stream.rtp_channel
        loop = asyncio.get_running_loop()
        print(
            f"PCM {args.rate} Hz 24 bit stereo, {args.bitrate} kbps, {encoder.frame_bytes} bytes/frame"
        )
        ramp = args.warmup * 100
        adaptive = AdaptiveBitrate(ramp) if args.adaptive else None
        current = 640 if ramp else args.bitrate
        if args.bitrate > 320:
            print("Experimental payload rate above the advertised 320 kbps.")
        if ramp:
            encoder.set_bitrate(current)
            print(f"Starting at 640 kbps for {args.warmup} seconds")
        if adaptive:
            print("Adaptive 960/640 kbps enabled")
        by_rate = {}
        target_start = None
        target_bytes = 0
        count = nonzero = packets = max_pending = stalls = total_bytes = 0
        stats = {"capture_drops": 0}
        first = last = None
        max_gap = 0
        acl = conn.device.host.acl_packet_queue
        pending = acl.pending
        deadline = loop.time()
        from contextlib import aclosing

        async with aclosing(frames(args, stats)) as source_frames:
            async for pcm in source_frames:
                if adaptive and count:
                    adaptive.observe(pending)
                desired = (
                    adaptive.rate
                    if adaptive
                    else (640 if count < ramp else args.bitrate)
                )
                if desired != current:
                    encoder.set_bitrate(desired)
                    current = desired
                    print(
                        "Switched to",
                        current,
                        "kbps at frame",
                        count,
                        "pending",
                        pending,
                    )
                by_rate[current] = by_rate.get(current, 0) + 1
                encoded = encoder.encode(pcm)
                await asyncio.sleep(max(0, deadline - loop.time()))
                if (
                    stream.state != avdtp.State.STREAMING
                    or conn.handle not in conn.device.connections
                ):
                    raise RuntimeError(f"stream ended at frame {count}")
                now = loop.time()
                if first is None:
                    first = deadline = now
                else:
                    gap = now - last
                    max_gap = max(max_gap, gap)
                    stalls += gap > 0.03
                if now - deadline > 0.04:
                    deadline = now
                if count >= ramp:
                    if target_start is None:
                        target_start = now
                    target_bytes += len(encoded)
                last = now
                for data in media_packets(
                    encoded, channel.peer_mtu, packets, count * encoder.samples
                ):
                    if data[12] == 0:
                        await asyncio.sleep(max(0, deadline + 0.004 - loop.time()))
                    channel.write(data)
                    packets += 1
                total_bytes += len(encoded)
                pending = acl.pending
                max_pending = max(max_pending, pending)
                if count % 100 == 0 and acl.pending > 10:
                    print(
                        "Queue at frame",
                        count,
                        "pending",
                        acl.pending,
                        "completed",
                        acl.completed,
                    )
                if acl.pending > 100:
                    raise RuntimeError(
                        f"Congested at frame {count}, {acl.pending} pending, {acl.completed} completed"
                    )
                count += 1
                nonzero += pcm.count(0) < len(pcm)
                deadline += 0.01
                if count % 500 == 0:
                    print(
                        "L2HC streaming",
                        count,
                        "frames,",
                        current,
                        "kbps,",
                        nonzero,
                        "non-silent, pending",
                        acl.pending,
                    )
                if args.stop_file and count % 10 == 0 and args.stop_file.exists():
                    break
        elapsed = last - first + 0.01 if count else 0
        await asyncio.sleep(0.15)
        print(
            "Sent", packets, "packets, non-silent", nonzero, "state", stream.state.name
        )
        print(
            "RESULT",
            json.dumps(
                dict(
                    stats,
                    frames=count,
                    non_silent=nonzero,
                    frames_by_kbps=by_rate,
                    adaptive_down=adaptive.drops if adaptive else 0,
                    adaptive_up=adaptive.recoveries if adaptive else 0,
                    target_frames=max(0, count - ramp),
                    target_kbps=round(
                        target_bytes * 0.008 / (last - target_start + 0.01), 2
                    )
                    if target_start is not None
                    else 0,
                    packets=packets,
                    payload_bytes=total_bytes,
                    elapsed=round(elapsed, 3),
                    payload_kbps=round(total_bytes * 0.008 / elapsed, 2)
                    if elapsed
                    else 0,
                    max_gap_ms=round(max_gap * 1000, 2),
                    gaps_over_30ms=stalls,
                    peak_acl_pending=max_pending,
                    remaining_acl_pending=acl.pending,
                )
            ),
        )


async def connect_headset(dev, address):
    # Bumble's timeout starts a page cancellation, which in turn waits for
    # a controller event. Keep that second wait bounded on desktop shutdown.
    async with asyncio.timeout(16):
        return await dev.connect(
            address, transport=core.PhysicalTransport.BR_EDR, timeout=12
        )


async def disconnect_headset(conn):
    if conn and conn.device.connections.get(conn.handle) is conn:
        await asyncio.wait_for(conn.disconnect(), 4)


@asynccontextmanager
async def connection(address, sync=False, *, shared=False):
    config = device.DeviceConfiguration(
        name="L2HC Windows",
        class_of_device=0x20010C,
        le_enabled=False,
        classic_enabled=True,
        classic_smp_enabled=False,
        classic_accept_any=False,
        discoverable=False,
    )

    async with await open_transport("usb:0489:e110") as usb:
        dev = device.Device.from_config_with_hci(config, usb.source, usb.sink)
        configure(dev)
        await dev.power_on()
        dev.keystore = Bonds(str(dev.public_address))
        print("Controller ready")
        try:
            conn = await connect_headset(dev, address)
            print("ACL connected")
            try:
                result = await asyncio.wait_for(negotiate(conn), 25)
                if sync:
                    path = HOME / "restore.json"
                    record = json.loads(path.read_bytes())
                    if record["peer"] != address:
                        raise ValueError("unexpected sync target")
                    record.update(
                        sync=True, radio=str(dev.public_address).removesuffix("/P")
                    )
                    temp = path.with_suffix(".tmp")
                    temp.write_text(json.dumps(record), encoding="utf8")
                    temp.replace(path)
                print("L2HC offer confirmed", result[2].hex())
                if shared:
                    from shared_radio import share

                    async with share(usb, conn):
                        yield conn, *result
                else:
                    yield conn, *result
            finally:
                await disconnect_headset(conn)
        finally:
            # Bumble flush waits on the command semaphore, even if a vanished
            # controller can no longer complete the pending HCI command.
            await asyncio.wait_for(dev.power_off(), 5)


async def run(args):
    async with connection(args.address, args.sync) as link:
        if args.source != "probe":
            await stream_audio(*link, args)


def options(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("--rate", type=int, choices=(48000, 96000))
    parser.add_argument(
        "--bitrate", choices=("320", "640", "960", "auto"), default="320"
    )
    parser.add_argument(
        "--warmup",
        type=int,
        help="Initial seconds at 640 kbps within total duration (96 kHz / 960 only)",
    )
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument(
        "--source",
        choices=("probe", "tone", "system", "wav", "silence"),
        default="system",
    )
    parser.add_argument("--gain", type=float)
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--sync", action="store_true")
    args = parser.parse_args(argv)
    args.adaptive = args.bitrate == "auto"
    args.bitrate = 960 if args.adaptive else int(args.bitrate)
    if args.rate is None:
        args.rate = 96000 if args.adaptive else 48000
    if args.adaptive and args.rate != 96000:
        parser.error("Adaptive playback requires 96000 Hz")
    if args.warmup is None:
        args.warmup = 10 if args.adaptive else 0
    if args.gain is None:
        args.gain = 0.30 if args.source == "tone" else 0.25
    if args.warmup and (
        args.warmup < 0
        or args.rate != 96000
        or args.bitrate != 960
        or (args.seconds and args.seconds <= args.warmup)
    ):
        parser.error(
            "Warmup requires 96 kHz / 960 kbps and must be shorter than playback"
        )
    if args.seconds < 0 or not 0 <= args.gain <= 1:
        parser.error("Invalid duration or gain")
    if args.source == "wav" and not args.wav:
        parser.error("--wav FILE required")
    if args.wav and (args.source != "wav" or not args.wav.is_file()):
        parser.error("Use --source wav --wav FILE with an existing file")
    return args


if __name__ == "__main__":
    args = options()
    logging.basicConfig(level=logging.ERROR)
    mt6639.start()
    asyncio.run(run(args))
