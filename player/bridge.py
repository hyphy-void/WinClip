"""WinClip desktop transport. Only this process owns the WinUSB session.

stdout carries little-endian u16 words: first the negotiated MTU, then the
controller's ACL backlog after each packet. stdin carries a u16 byte length
and one RTP packet. Closing stdin releases the adapter, even on desktop exit.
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
from bumble import avdtp


def desktop_present(src):
    # Cancellation during process startup or UAC closes the desktop's writer.
    # Check without consuming packets or starting a blocking read before START.
    try:
        win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(src.fileno()), 0)
    except pywintypes.error as error:
        if error.winerror in (
            winerror.ERROR_BROKEN_PIPE,
            winerror.ERROR_PIPE_NOT_CONNECTED,
        ):
            return False
        raise
    return True


def read_packet(src, mtu):
    # Blocking BufferedReader.read fills the request unless EOF intervenes.
    header = src.read(2)
    if not header:
        return None
    if len(header) != 2:
        raise EOFError("Truncated packet length")
    (size,) = struct.unpack("<H", header)
    if not 14 <= size <= mtu:
        raise ValueError(f"Invalid RTP size {size} for MTU {mtu}")
    packet = src.read(size)
    if len(packet) != size:
        raise EOFError("Truncated packet")
    if packet[:2] != b"\x80\x60" or packet[12] not in (0, 1):
        raise ValueError("Invalid L2HC RTP header")
    return packet


async def forward(conn, stream, src, dst, endpoint=None):
    def send(value):
        dst.write(struct.pack("<H", value))
        dst.flush()

    channel = stream.rtp_channel
    acl = conn.device.host.acl_packet_queue
    send(channel.peer_mtu)
    packets = peak = 0
    # Keep the event loop free to process USB completions between packets.
    while (
        packet := await asyncio.to_thread(read_packet, src, channel.peer_mtu)
    ) is not None:
        if (
            stream.state != avdtp.State.STREAMING
            or conn.handle not in conn.device.connections
            or (endpoint and endpoint.closed.is_set())
        ):
            raise RuntimeError("Bluetooth stream ended")
        channel.write(packet)
        pending = acl.pending
        if pending > 100:
            raise RuntimeError(f"Congested: {pending} pending")
        send(pending)
        peak = max(peak, pending)
        packets += 1
    # The final batch can take longer than 150 ms while Windows reconnects
    # other devices. A completion can wake drain() and refill all six slots
    # in the same callback. Recheck the queue before closing the stream.
    try:
        async with asyncio.timeout(2):
            while acl.pending:
                await acl.drain(conn.handle)
            if conn.handle not in conn.device.connections:
                raise RuntimeError("Bluetooth disconnected during ACL drain")
    except TimeoutError as exc:
        raise RuntimeError(f"ACL drain timed out: {acl.pending} pending") from exc
    finally:
        print(
            f"Sent {packets} packets, peak ACL pending {peak}, remaining {acl.pending}"
        )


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
    args = parser.parse_args()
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
            asyncio.run(
                stream_audio(peer, args.rate, src, sys.__stdout__.buffer, args.shared)
            )


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    logging.getLogger("usb_voice").setLevel(logging.WARNING)
    with redirect_stdout(sys.stderr):
        main()
