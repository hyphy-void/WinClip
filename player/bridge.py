"""WinClip desktop transport. Only this process owns the WinUSB session.

stdout carries little-endian u16 words: first the negotiated MTU, then the
controller's ACL backlog after each packet. stdin carries a u16 byte length
and one RTP packet. Closing stdin releases the adapter, even on desktop exit.
In --shared --resident mode each session starts with u16 1 (96 kHz) or 2
(48 kHz). A zero length suspends playback and receives a zero acknowledgment
after SUSPEND. Length 3 disconnects the headset. Length 4 cancels START:
before MTU it gets only the terminal START reply, after MTU it acts as
SUSPEND. The USB radio stays until
EOF, while the audio output lasts from START until Bluetooth disconnects.
0xfffd asks the desktop to request a Windows connection,
0xfffe reports a real disconnection, and 0xffff a media-only failure.
In resident packet acknowledgments bits 0..7 report backlog, bit 8 marks
FreeClip voice, and bit 9 counts a skipped frame on its first fragment.
An optional 0x8000..0x807f word before a resident RTP length requests
absolute volume. Replies may prefix the ACK with one AVRCP volume event.
"""

import argparse
import asyncio
import logging
import msvcrt
import struct
import sys
import time
from contextlib import AsyncExitStack, nullcontext, redirect_stdout

import launch
import mt6639
import play
import pywintypes
import usb1
import usb_session
import win32pipe
import winerror
from bumble import avdtp, core, l2cap

REQUEST_WINDOWS = 0xFFFD
WINDOWS_DOWN = 0xFFFE
MEDIA_LOST = 0xFFFF
DISCONNECT = 3
CANCEL_START = 4
VOICE = 0x100
SKIPPED_FRAME = 0x200
MEDIA_ERRORS = (
    core.BaseBumbleError,
    TimeoutError,
    RuntimeError,
    asyncio.CancelledError,
)


def peek_pipe(src, size=0):
    # Cancellation during process startup or UAC closes the desktop's writer.
    # Check without consuming packets or starting a blocking read before START.
    try:
        return win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(src.fileno()), size)
    except pywintypes.error as error:
        if error.winerror in (
            winerror.ERROR_BROKEN_PIPE,
            winerror.ERROR_PIPE_NOT_CONNECTED,
        ):
            return None
        raise


def desktop_present(src):
    return peek_pipe(src) is not None


def start_cancelled(src):
    if src is not sys.stdin.buffer:
        return False
    peek = peek_pipe(src, 2)
    return peek is None or peek[0] == struct.pack("<H", CANCEL_START)


async def start_step(src, operation):
    # A peer can stop responding in DISCOVER, OPEN or START. Give an
    # in-flight exchange a short grace period, then unwind only that task.
    # Never cancel a USB attach, a driver operation or the resident radio.
    if src is not sys.stdin.buffer:
        return await operation
    task = asyncio.ensure_future(operation)
    try:
        while not task.done():
            if start_cancelled(src):
                done, _ = await asyncio.wait({task}, timeout=0.2)
                if not done:
                    task.cancel()
                break
            await asyncio.wait({task}, timeout=0.05)
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def read_word(src):
    # Blocking BufferedReader.read fills the request unless EOF intervenes.
    header = src.read(2)
    if not header:
        return None
    if len(header) != 2:
        raise EOFError("Truncated packet length")
    return struct.unpack("<H", header)[0]


def read_start(src, allow_cancel=False):
    # Do not buffer a following CANCEL or START behind PeekNamedPipe.
    header = src.read1(2)
    if len(header) == 1:
        header += src.read(1)
        if len(header) != 2:
            raise EOFError("Truncated packet length")
    command = int.from_bytes(header, "little") if header else None
    if allow_cancel and command == CANCEL_START:
        return CANCEL_START
    if command is None:
        return None
    if command not in (1, 2):
        raise ValueError("Expected START_96 or START_48")
    return 96000 if command == 1 else 48000


async def wait_start(src, check_link=None, *, failed_start=False):
    # The desktop sends one word only after receiving the previous ACK.
    # Don't leave an executor thread blocked in read() if HCI detaches while
    # idle. With no pending request the desktop may not write again for hours.
    while True:
        if check_link is not None:
            await check_link()
        available = 2
        if src is sys.stdin.buffer:
            peek = peek_pipe(src)
            if peek is None:
                return None
            available = peek[1]
            if not available:
                await asyncio.sleep(0.05)
                continue
        # A torn command can remain readable after the desktop exits.
        if available == 1:
            rate = await asyncio.to_thread(read_start, src, failed_start)
        else:
            rate = read_start(src, failed_start)
        if rate != CANCEL_START:
            return rate
        # The terminal START reply may have crossed CANCEL in the pipe.
        # It already completed the attempt. Never ACK this word twice.
        failed_start = False


def send_word(dst, value):
    dst.write(struct.pack("<H", value))
    dst.flush()


def read_packet(src, mtu, resident=False):
    size = read_word(src)
    if size is None:
        return None
    volume = None
    if resident and 0x8000 <= size <= 0x807F:
        volume = size & 127
        size = read_word(src)
        if size is None or size < 14:
            raise ValueError("Expected RTP after volume")
    if resident and size in (0, DISCONNECT, CANCEL_START):
        return bytes([DISCONNECT]) if size == DISCONNECT else b""
    if not 14 <= size <= mtu:
        raise ValueError(f"Invalid RTP size {size} for MTU {mtu}")
    packet = src.read(size)
    if len(packet) != size:
        raise EOFError("Truncated packet")
    if packet[:2] != b"\x80\x60" or packet[12] not in (0, 1):
        raise ValueError("Invalid L2HC RTP header")
    return packet if volume is None else (packet, volume)


async def forward(conn, stream, src, dst, endpoint=None, *, resident=False, link=None):
    channel = stream.rtp_channel
    acl = conn.device.host.acl_packet_queue
    volume = link.volume if resident and link is not None else None
    if volume:
        volume.resume()
    send_word(dst, channel.peer_mtu)
    packets = peak = 0
    skipping = False
    skipped = 0
    last_pending = 0
    last_progress = 0.0
    # Keep the event loop free to process USB completions between packets.
    while packet := await asyncio.to_thread(
        read_packet, src, channel.peer_mtu, resident
    ):
        if packet == bytes([DISCONNECT]):
            return DISCONNECT
        request = None
        if isinstance(packet, tuple):
            packet, request = packet
        if endpoint and endpoint.closed.is_set():
            raise RuntimeError("Virtual USB audio detached")
        if (
            stream.state != avdtp.State.STREAMING
            or conn.device.connections.get(conn.handle) is not conn
            or (resident and channel.state != l2cap.ClassicChannel.State.OPEN)
        ):
            if resident:
                return MEDIA_LOST
            raise RuntimeError("Bluetooth stream ended")
        # Keep the resident radio alive when Windows also needs airtime.
        # Decide once per codec frame, even if credits arrive between its
        # fragments. Keep replying so the encoder can lower the bitrate.
        voice = link is not None and bool(link.voice_handles)
        if resident and packet[12]:
            pending = acl.pending
            # Keep call latency bounded when voice consumes most airtime.
            low, high = (9, 10) if voice else (8, 40)
            if pending <= low:
                skipping = False
            elif skipping or pending >= high:
                now = time.monotonic()
                if not skipping or pending < last_pending:
                    last_progress = now
                elif now - last_progress >= 5:
                    print(f"Media stalled: {pending} pending")
                    return MEDIA_LOST
                skipping = True
                last_pending = pending
                skipped += 1
        if not skipping:
            channel.write(packet)
            packets += 1
        pending = acl.pending
        if not resident and pending > 100:
            raise RuntimeError(f"Congested: {pending} pending")
        # 100 is the largest backlog value in the desktop protocol.
        status = min(pending, 100)
        if voice:
            status |= VOICE
        if skipping and packet[12]:
            status |= SKIPPED_FRAME
        if volume:
            report = volume.poll(conn, request, voice)
            if report is not None:
                send_word(dst, report)
        send_word(dst, status)
        peak = max(peak, pending)
    # The final batch can take longer than 150 ms while Windows reconnects
    # other devices. A completion can wake drain() and refill all six slots
    # in the same callback. Recheck the queue before closing the stream.
    try:
        async with asyncio.timeout(2):
            while acl.pending and conn.device.connections.get(conn.handle) is conn:
                await acl.drain(conn.handle)
            if conn.device.connections.get(conn.handle) is not conn:
                if resident:
                    return MEDIA_LOST if packet is not None else None
                raise RuntimeError("Bluetooth disconnected during ACL drain")
    except TimeoutError as exc:
        if resident:
            return MEDIA_LOST if packet is not None else None
        raise RuntimeError(f"ACL drain timed out: {acl.pending} pending") from exc
    finally:
        print(
            f"Sent {packets} packets, peak ACL pending {peak}, remaining {acl.pending}, "
            f"skipped {skipped} frames"
        )
    return 0 if packet is not None else None


async def resident_audio(peer, rate, src, dst):
    from usb_audio import UsbAudio
    from virtual_usb import attach
    from windows_media import windows_radio

    async with windows_radio(peer) as radio, AsyncExitStack() as audio:
        link = radio.media
        dev = link.device
        conn = media = endpoint = None

        def cancelled():
            return start_cancelled(src)

        async def check_link():
            nonlocal conn, media, endpoint
            # A suspended stream can sit idle indefinitely. Check the actual
            # connection object because Windows can reuse a handle on reconnect.
            if conn is None or dev.connections.get(conn.handle) is not conn:
                conn = media = None
                if endpoint is not None:
                    await audio.aclose()
                    endpoint = None

        while rate:
            reply = MEDIA_LOST
            stage = "link"
            failed_start = True
            try:
                current = await link.wait_connected(
                    lambda: send_word(dst, REQUEST_WINDOWS), cancelled
                )
                if current is not conn or media is None:
                    fresh = current is not conn
                    conn = current
                    media = None
                    stage = "negotiate"
                    async with asyncio.timeout(25):
                        result = await start_step(
                            src,
                            conn.cancel_on_disconnection(
                                play.negotiate_media(conn, responsive=fresh)
                            ),
                        )
                    media = play.MediaSession(*result)
                if cancelled():
                    raise RuntimeError("START cancelled")
                stage = "stream"
                stream = await start_step(
                    src, conn.cancel_on_disconnection(media.start(rate))
                )
                if (
                    dev.connections.get(conn.handle) is not conn
                    or stream.rtp_channel is None
                    or stream.rtp_channel.state != l2cap.ClassicChannel.State.OPEN
                ):
                    raise RuntimeError("Media channel closed during START")
            except MEDIA_ERRORS as exc:
                if asyncio.current_task().cancelling():
                    raise
                print(
                    f"Resident START failed: {stage} {type(exc).__name__}", flush=True
                )
            else:
                if endpoint is None and not cancelled():
                    endpoint = await audio.enter_async_context(attach(UsbAudio()))
                # USB enumeration can outlive the Bluetooth connection.
                if dev.connections.get(conn.handle) is conn and not cancelled():
                    failed_start = False
                    reply = await forward(
                        conn, stream, src, dst, endpoint, resident=True, link=link
                    )
                if reply == DISCONNECT:
                    # The physical teardown is also reported to the Windows
                    # controller, including when it races a system disconnect.
                    try:
                        await play.disconnect_headset(conn)
                        reply = WINDOWS_DOWN
                    except MEDIA_ERRORS as exc:
                        if asyncio.current_task().cancelling():
                            raise
                        print(f"Windows disconnect failed: {type(exc).__name__}")
                        reply = MEDIA_LOST
                elif reply == 0:
                    try:
                        await conn.cancel_on_disconnection(media.suspend())
                    except MEDIA_ERRORS as exc:
                        if asyncio.current_task().cancelling():
                            raise
                        print(f"Resident SUSPEND failed: {type(exc).__name__}")
                        reply = MEDIA_LOST
            if reply is None:
                break
            # A timeout before wait_connected returns leaves conn unset.
            # The Windows ACL can still be up, including a new generation.
            if link.handle is None:
                reply = WINDOWS_DOWN
            elif conn is not None and dev.connections.get(conn.handle) is not conn:
                conn = media = None
            if reply == WINDOWS_DOWN:
                conn = media = None
            elif reply == MEDIA_LOST and media is not None:
                try:
                    await conn.cancel_on_disconnection(media.close())
                except MEDIA_ERRORS:
                    if asyncio.current_task().cancelling():
                        raise
                await play.release_signaling(conn, media.proto)
                media = None
            if failed_start and src is sys.stdin.buffer and not desktop_present(src):
                break
            print(
                f"Resident STOP Windows ACL sent {radio.windows_packets}, "
                f"links {len(radio.windows_links)}, disconnects {radio.windows_disconnects}",
                flush=True,
            )
            send_word(dst, reply)
            # ACK first so the desktop can release WASAPI before USB removal.
            rate = await wait_start(src, check_link, failed_start=failed_start)
        if media is not None and dev.connections.get(conn.handle) is conn:
            await media.close()


async def stream_audio(peer, rate, src, dst, shared=False):
    audio = nullcontext()
    if shared:
        from usb_audio import UsbAudio
        from virtual_usb import attach

        # Always expose the 96 kHz endpoint. Capture downsamples for 48 kHz.
        audio = attach(UsbAudio())
    async with (
        play.connection(peer, shared=shared) as (conn, proto, ep, info),
        audio as endpoint,
        play.media_stream(proto, ep, info, rate) as stream,
    ):
        await forward(conn, stream, src, dst, endpoint)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--shared", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--restore", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--rate", type=int, choices=(48000, 96000))
    mode.add_argument("--resident", action="store_true")
    args = parser.parse_args()
    if args.resident and not args.shared:
        parser.error("--resident requires --shared")
    if args.resident:
        args.rate = read_start(sys.stdin.buffer)
        if args.rate is None:
            return
    with launch.exclusive():
        if args.shared:
            usb_session.use_installed_task()
        if args.restore:
            launch.restore()
            return
        # Load the native library before changing any device binding.
        print("libusb", usb1.getVersion())
        if args.shared:
            from virtual_usb import CLIENT

            if not CLIENT.is_file():
                raise RuntimeError("Install USBip client for shared operation")
        if args.check:
            launch.preflight()
            print("WinUSB preflight OK")
            return
        src = sys.stdin.buffer
        if not desktop_present(src):
            return
        with launch.winusb(settle=not args.resident) as peer:
            if not desktop_present(src):
                return
            mt6639.start(wait_ready=args.resident)
            if not desktop_present(src):
                return
            if args.resident:
                asyncio.run(resident_audio(peer, args.rate, src, sys.__stdout__.buffer))
                return
            asyncio.run(
                stream_audio(peer, args.rate, src, sys.__stdout__.buffer, args.shared)
            )


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    logging.getLogger("usb_voice").setLevel(logging.INFO)
    with redirect_stdout(sys.stderr):
        main()
