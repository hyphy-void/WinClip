"""WinClip desktop transport. Only this process owns the WinUSB session.

stdout carries little-endian u16 words: first the negotiated MTU, then the
controller's ACL backlog after each packet. stdin carries a u16 byte length
and one RTP packet. Closing stdin releases the adapter, even on desktop exit.
In --shared --resident mode each session starts with u16 1 (96 kHz) or 2
(48 kHz). A zero length suspends playback and receives a zero acknowledgment
after SUSPEND. Both USB devices stay attached until EOF. A 0xffff
response means the headset was lost.
"""

import argparse
import asyncio
import logging
import msvcrt
import struct
import sys
from contextlib import nullcontext, redirect_stdout

import launch
import mt6639
import play
import pywintypes
import usb1
import usb_session
import win32pipe
import winerror
from bumble import avdtp, core, l2cap

MEDIA_LOST = 0xFFFF
MEDIA_ERRORS = (
    core.BaseBumbleError,
    TimeoutError,
    RuntimeError,
    asyncio.CancelledError,
)


def pipe_available(src):
    # Cancellation during process startup or UAC closes the desktop's writer.
    # Check without consuming packets or starting a blocking read before START.
    try:
        return win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(src.fileno()), 0)[1]
    except pywintypes.error as error:
        if error.winerror in (
            winerror.ERROR_BROKEN_PIPE,
            winerror.ERROR_PIPE_NOT_CONNECTED,
        ):
            return None
        raise


def desktop_present(src):
    return pipe_available(src) is not None


def read_word(src):
    # Blocking BufferedReader.read fills the request unless EOF intervenes.
    header = src.read(2)
    if not header:
        return None
    if len(header) != 2:
        raise EOFError("Truncated packet length")
    return struct.unpack("<H", header)[0]


def read_start(src):
    command = read_word(src)
    if command is None:
        return None
    if command not in (1, 2):
        raise ValueError("Expected START_96 or START_48")
    return 96000 if command == 1 else 48000


async def wait_start(src):
    # The desktop sends one word only after receiving the previous ACK.
    # Don't leave an executor thread blocked in read() if HCI detaches while
    # idle. With no pending request the desktop may not write again for hours.
    if src is sys.stdin.buffer:
        while True:
            available = pipe_available(src)
            if available is None:
                return None
            if available >= 2:
                break
            if available == 1:
                # A torn command can remain readable after the desktop exits.
                # Consume it so the second read observes EOF.
                return await asyncio.to_thread(read_start, src)
            await asyncio.sleep(0.05)
    return read_start(src)


def send_word(dst, value):
    dst.write(struct.pack("<H", value))
    dst.flush()


def read_packet(src, mtu, resident=False):
    size = read_word(src)
    if size is None:
        return None
    if resident and size == 0:
        return b""
    if not 14 <= size <= mtu:
        raise ValueError(f"Invalid RTP size {size} for MTU {mtu}")
    packet = src.read(size)
    if len(packet) != size:
        raise EOFError("Truncated packet")
    if packet[:2] != b"\x80\x60" or packet[12] not in (0, 1):
        raise ValueError("Invalid L2HC RTP header")
    return packet


async def forward(conn, stream, src, dst, endpoint=None, *, resident=False):
    channel = stream.rtp_channel
    acl = conn.device.host.acl_packet_queue
    send_word(dst, channel.peer_mtu)
    packets = peak = 0
    # Keep the event loop free to process USB completions between packets.
    while packet := await asyncio.to_thread(
        read_packet, src, channel.peer_mtu, resident
    ):
        if endpoint and endpoint.closed.is_set():
            raise RuntimeError("Virtual USB audio detached")
        if (
            stream.state != avdtp.State.STREAMING
            or conn.handle not in conn.device.connections
            or (resident and channel.state != l2cap.ClassicChannel.State.OPEN)
        ):
            if resident:
                return MEDIA_LOST
            raise RuntimeError("Bluetooth stream ended")
        channel.write(packet)
        pending = acl.pending
        if pending > 100:
            raise RuntimeError(f"Congested: {pending} pending")
        send_word(dst, pending)
        peak = max(peak, pending)
        packets += 1
    # The final batch can take longer than 150 ms while Windows reconnects
    # other devices. A completion can wake drain() and refill all six slots
    # in the same callback. Recheck the queue before closing the stream.
    try:
        async with asyncio.timeout(2):
            while acl.pending and conn.handle in conn.device.connections:
                await acl.drain(conn.handle)
            if conn.handle not in conn.device.connections:
                if resident:
                    return MEDIA_LOST if packet is not None else None
                raise RuntimeError("Bluetooth disconnected during ACL drain")
    except TimeoutError as exc:
        raise RuntimeError(f"ACL drain timed out: {acl.pending} pending") from exc
    finally:
        print(
            f"Sent {packets} packets, peak ACL pending {peak}, remaining {acl.pending}"
        )
    return 0 if packet is not None else None


async def resident_audio(peer, rate, src, dst):
    from usb_audio import UsbAudio
    from virtual_usb import attach

    async with play.connection(peer, shared=True, resident=True) as link:
        radio, conn, proto, ep, info = link
        dev = conn.device
        media = play.MediaSession(proto, ep, info)
        # Windows can change the system default whenever a USB speaker
        # appears, even when we never request a routing change.
        async with attach(UsbAudio()) as endpoint:
            while rate:
                reply = MEDIA_LOST
                try:
                    if dev.connections.get(conn.handle) is not conn:
                        conn = await play.connect_headset(dev, peer)
                        async with asyncio.timeout(25):
                            result = await conn.cancel_on_disconnection(
                                play.negotiate(conn)
                            )
                        media = play.MediaSession(*result)
                    stream = await conn.cancel_on_disconnection(media.start(rate))
                    if (
                        dev.connections.get(conn.handle) is not conn
                        or stream.rtp_channel is None
                        or stream.rtp_channel.state != l2cap.ClassicChannel.State.OPEN
                    ):
                        raise RuntimeError("Media channel closed during START")
                except MEDIA_ERRORS as exc:
                    if asyncio.current_task().cancelling():
                        raise
                    print(f"Resident START failed: {type(exc).__name__}")
                else:
                    # Only read_packet may advance the protocol after MTU.
                    # A disconnect between packets waits for the next request.
                    reply = await forward(
                        conn, stream, src, dst, endpoint, resident=True
                    )
                    if reply == 0:
                        try:
                            await conn.cancel_on_disconnection(media.suspend())
                        except MEDIA_ERRORS as exc:
                            if asyncio.current_task().cancelling():
                                raise
                            print(f"Resident SUSPEND failed: {type(exc).__name__}")
                            reply = MEDIA_LOST
                if reply == MEDIA_LOST:
                    await play.disconnect_headset(conn)
                print(
                    f"Resident STOP Windows ACL sent {radio.windows_packets}, "
                    f"links {len(radio.windows_links)}, disconnects {radio.windows_disconnects}",
                    flush=True,
                )
                if reply is None:
                    break
                send_word(dst, reply)
                rate = await wait_start(src)
        if dev.connections.get(conn.handle) is conn:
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
        with launch.winusb() as peer:
            if not desktop_present(src):
                return
            mt6639.start()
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
