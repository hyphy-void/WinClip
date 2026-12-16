"""Share the physical controller with a virtual Windows HCI.

In system mode Windows owns all links and Bumble handles only the selected
headset's media channels. The standalone transport reserves a whole link.
"""

import asyncio
import logging
import struct
from collections import deque
from contextlib import asynccontextmanager

from usb_bluetooth import BluetoothDevice
from virtual_usb import attach

LOG = logging.getLogger(__name__)
# H4 event offsets of a classic link handle or peer address (Core Vol 4 E).
HANDLE_AT_4 = {
    0x05,
    0x06,
    0x08,
    0x09,
    0x0A,
    0x0B,
    0x0C,
    0x0D,
    0x14,
    0x1C,
    0x1D,
    0x21,
    0x23,
    0x2D,
    0x2E,
    0x30,
    0x59,
}
HANDLE_AT_3 = {0x11, 0x1B, 0x1E, 0x38, 0x39}
ADDRESS_AT_3 = {
    0x04,
    0x16,
    0x17,
    0x18,
    0x20,
    0x31,
    0x32,
    0x33,
    0x34,
    0x35,
    0x3B,
    0x3C,
    0x3D,
}
ADDRESS_AT_4 = {0x07, 0x12, 0x36}
SETUP_VOICE = (0x0407, 0x0428, 0x043D)
ACCEPT_VOICE = (0x0429, 0x043E)


def word(data, pos):
    return struct.unpack_from("<H", data, pos)[0]


def completion(opcode, status=0):
    return struct.pack("<BBBBHB", 4, 14, 4, 1, opcode, status)


class SharedRadio:
    def __init__(self, sink, host, handle, address, windows_slots, media=None):
        self.media = media
        self.sink = sink
        self.host = host
        self.handle = handle
        self.address = address
        self.windows_slots = windows_slots
        self.usb = BluetoothDevice(self.windows_command)
        self.commands = deque()
        self.busy = None
        self.attached = False
        self.ready = asyncio.Event()
        self.traffic = asyncio.Event()
        self.windows_links = set()
        self.windows_disconnects = 0
        self.windows_packets = 0
        self.events = 0

    def windows_command(self, packet):
        if packet[0] == 2:
            handle = word(packet, 1) & 0xFFF
            if handle in self.windows_links:
                self.traffic.set()
                self.windows_packets += 1
                self.send(packet, True)
            return
        opcode = word(packet, 1)
        LOG.debug("Windows HCI command %04x", opcode)
        if opcode == 0x0405:
            LOG.debug("Create connection, reserved=%s", packet[4:10] == self.address)
        # The physical reset took place before establishing the private link.
        # A virtual bus reset must not disconnect that link.
        if opcode == 0x0C03:
            self.usb.on_packet(completion(opcode))
            return
        if opcode in SETUP_VOICE or opcode in ACCEPT_VOICE:
            # Never route synchronous traffic to the private media link.
            if opcode in SETUP_VOICE:
                blocked = len(packet) < 6 or word(packet, 4) not in self.windows_links
            else:
                blocked = len(packet) < 10 or packet[4:10] == self.address
            if blocked or not self.usb.voice_available:
                status = 0x02 if blocked else 0x11
                self.usb.on_packet(struct.pack("<BBBBBH", 4, 15, 4, status, 1, opcode))
                return
        if opcode == 0x0405 and packet[4:10] == self.address:
            # Connection already exists. Do not expose its private handle.
            self.usb.on_packet(struct.pack("<BBBBBH", 4, 15, 4, 0x0B, 1, opcode))
            return
        if (
            opcode in (0x0406, 0x0411, 0x0413, 0x041D, 0x041F, 0x0803, 0x0804)
            and word(packet, 4) == self.handle
        ):
            self.usb.on_packet(struct.pack("<BBBBBH", 4, 15, 4, 2, 1, opcode))
            return
        if opcode == 0x0C01 and len(packet) == 12:
            # Keep disconnect, encryption and ACL credit notifications enabled.
            mask = (
                int.from_bytes(packet[4:], "little") | (1 << 4) | (1 << 7) | (1 << 18)
            )
            packet = packet[:4] + mask.to_bytes(8, "little")
        self.send(packet, True)

    def send(self, packet, windows=False):
        if self.media and packet[0] == 2:
            if word(packet, 1) & 0xFFF == self.media.handle:
                self.media.send(self, packet, windows)
                return
            if not windows:
                return
        if packet[0] != 1 or word(packet, 1) == 0x0C35:
            # Host Number Of Completed Packets has no command response.
            self.sink.on_packet(packet)
            return
        if len(self.commands) >= 32:
            raise RuntimeError("HCI command queue full")
        self.commands.append((packet, windows))
        self.pump()

    def pump(self):
        if self.busy is None and self.commands:
            packet, windows = self.commands.popleft()
            self.busy = (word(packet, 1), windows)
            self.sink.on_packet(packet)

    def deliver(self, packet, windows):
        if not windows:
            self.host.on_packet(packet)
        elif self.attached:
            self.usb.on_packet(packet)

    def credits(self, packet):
        records = (bytearray(), bytearray())
        for pos in range(4, len(packet), 4):
            if self.media and word(packet, pos) == self.media.handle:
                self.media.credits(records, word(packet, pos + 2))
                continue
            records[word(packet, pos) != self.handle].extend(packet[pos : pos + 4])
        for windows, record in enumerate(records):
            if record:
                self.deliver(
                    bytes([4, 0x13, len(record) + 1, len(record) // 4]) + record,
                    windows,
                )

    def on_packet(self, packet):
        # Physical controller -> selected host. Never log raw packets.
        if packet[0] == 2:
            if self.media and word(packet, 1) & 0xFFF == self.media.handle:
                owner = self.media.incoming(packet)
                if owner is not None:
                    self.deliver(packet, not owner)
                return
            self.deliver(packet, word(packet, 1) & 0xFFF != self.handle)
            return
        if packet[0] != 4:
            return
        code = packet[1]
        if code in (14, 15):
            opcode = word(packet, 4 if code == 14 else 5)
            if not self.busy or self.busy[0] != opcode:
                LOG.debug("Unsolicited HCI response %04x", opcode)
                return
            _, windows = self.busy
            self.busy = None
            if code == 15:
                LOG.debug("HCI status %04x=%02x", opcode, packet[3])
            if windows and code == 14 and opcode == 0x1005 and len(packet) == 14:
                packet = (
                    packet[:10] + struct.pack("<H", self.windows_slots) + packet[12:]
                )
            if windows and code == 14 and opcode == 0x0C1A and not packet[6]:
                # The Windows stack has configured the controller and enabled scanning.
                self.ready.set()
            if windows and code == 14 and opcode == 0x040B and self.media:
                self.media.bond_reply(packet)
            self.deliver(packet, windows)
            self.pump()
            return
        if code == 0x13:
            self.credits(packet)
            return
        if self.media:
            self.media.event(packet)
        private = False
        if code in (3, 0x2C):
            private = packet[6:12] == self.address
            LOG.debug(
                "Connection complete, reserved=%s status=%02x", private, packet[3]
            )
            if not packet[3] and code == 3 and packet[12] == 1:
                if private:
                    # A reconnect may allocate a different handle. Route even
                    # the first ACL packet on the new link to Bumble.
                    self.handle = word(packet, 4)
                else:
                    self.windows_links.add(word(packet, 4))
                    LOG.info("Windows BR/EDR connection established")
            elif not private and (code == 0x2C or packet[12] != 1):
                print(f"Windows voice connection status {packet[3]:02x}")
        elif code == 0x3E and packet[3] in (1, 10, 0x29) and not packet[4]:
            self.windows_links.add(word(packet, 5))
        elif code in HANDLE_AT_4:
            handle = word(packet, 4)
            private = handle == self.handle
            if code == 5 and not packet[3]:
                LOG.debug("Link lost private=%s reason=%02x", private, packet[6])
                if private:
                    self.handle = None
                elif handle in self.windows_links:
                    self.windows_disconnects += 1
                    self.windows_links.remove(handle)
        elif code in HANDLE_AT_3:
            private = word(packet, 3) == self.handle
        elif code in ADDRESS_AT_3:
            private = packet[3:9] == self.address
        elif code in ADDRESS_AT_4:
            private = packet[4:10] == self.address
        if not private:
            self.events += 1
        self.deliver(packet, not private)


class PrivateSink:
    def __init__(self, radio):
        self.radio = radio

    def on_packet(self, packet):
        self.radio.send(packet)


@asynccontextmanager
async def share(transport, conn=None, *, media=None):
    from bumble import hci

    host = (media or conn).device.host
    queue = host.acl_packet_queue
    total = queue.max_in_flight
    if total < 4 or host.pending_command is not None:
        raise RuntimeError("Bluetooth controller unavailable for sharing")
    # Bumble requests Encryption Change v2 (0x59) during initialization.
    # Windows expects the v1 event on a freshly reset generic controller.
    # Restore the page-2 notification mask before handing control to Windows.
    # Encryption and key negotiation stay on the physical controller.
    if host.supports_command(hci.HCI_SET_EVENT_MASK_PAGE_2_COMMAND):
        await host.send_sync_command(
            hci.HCI_Set_Event_Mask_Page_2_Command(event_mask_page_2=bytes(8))
        )
    windows_slots = max(2, total // 3)
    radio = SharedRadio(
        transport.sink,
        host,
        conn.handle if conn else None,
        bytes(conn.peer_address) if conn else None,
        windows_slots,
        media,
    )
    print(f"Sharing HCI, controller buffers: {total - windows_slots} + {windows_slots}")
    queue.max_in_flight = total - windows_slots
    transport.source.set_packet_sink(radio)
    host.set_packet_sink(PrivateSink(radio))
    try:
        print(f"USB voice transport available: {radio.usb.enable_voice(transport)}")
        radio.attached = True
        async with attach(radio.usb) as server:
            await asyncio.wait_for(radio.ready.wait(), timeout=10)
            print("Windows HCI ready")
            # With Windows owning the target link, waiting for unrelated ACL
            # traffic can hold up the very request that would generate it.
            # Still give automatic paging a short head start. Keep the full
            # second-headset window for the standalone, private-link path.
            try:
                await asyncio.wait_for(
                    radio.traffic.wait(), timeout=0.5 if media is not None else 3
                )
            except TimeoutError:
                pass
            yield radio, server
    finally:
        radio.attached = False
        await radio.usb.close_voice()
        # Keep filtering packets until the transport closes. Otherwise late
        # Windows completions could be delivered to Bumble during disconnect.
        print(f"Windows HCI events {radio.events}, ACL sent {radio.windows_packets}")
