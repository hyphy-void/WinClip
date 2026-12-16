"""Multiplex L2HC and Windows profiles on one Windows-owned BR/EDR link."""

import asyncio
import struct
from collections import deque
from contextlib import asynccontextmanager

import play
from avrcp_volume import AbsoluteVolume
from bumble import hci
from bumble.host import Host
from shared_radio import share, word


class MediaHost(Host):
    """Leave the controller's legacy/extended advertising choice to Windows."""

    def supports_command(self, op_code: int) -> bool:
        # Even these read-only extended advertising probes in Host.reset()
        # select extended mode until a physical reset. Windows starts with
        # legacy LE Read Advertising Physical Channel Tx Power (0x2007).
        # Limit only Bumble's probes, never Windows' HCI command bitmap.
        if op_code in (
            hci.HCI_LE_READ_NUMBER_OF_SUPPORTED_ADVERTISING_SETS_COMMAND,
            hci.HCI_LE_READ_MAXIMUM_ADVERTISING_DATA_LENGTH_COMMAND,
        ):
            return False
        return super().supports_command(op_code)


def media_cid(channels):
    # Allocate from the opposite end to BTHPORT's ascending channel IDs.
    return next(cid for cid in range(0xFFFF, 0xF000, -1) if cid not in channels)


class WindowsMedia:
    def __init__(self, device, address):
        self.device = device
        self.address = address
        self.handle = None
        self.ready = asyncio.Event()
        self.windows_bond = False
        self.security_failed = False
        self.voice_handles = set()
        self.volume = AbsoluteVolume()
        self.generation = 0
        self.owners = deque()
        self.waiting = deque()
        self.remaining = 0
        self.fragment_owner = None
        self.incoming_media = False
        device.l2cap_channel_manager.find_free_br_edr_cid = media_cid

    def secure_connection(self):
        if self.handle is None or self.security_failed:
            return None
        conn = self.device.connections.get(self.handle)
        # With peer-initiated authentication Windows can supply its existing
        # bond and enable E0 encryption without a local Authentication Complete.
        # Bumble doesn't set authenticated on E0. Never mutate its state or
        # treat an ACL, a paired device, or AVRCP traffic alone as sufficient.
        if conn and conn.encryption and (conn.authenticated or self.windows_bond):
            return conn
        return None

    def refresh_ready(self):
        if self.secure_connection() is not None:
            if not self.ready.is_set():
                conn = self.device.connections[self.handle]
                print(
                    f"FreeClip media ready: encrypted={int(conn.encryption)} "
                    f"auth_event={bool(conn.authenticated)} windows_bond={self.windows_bond}",
                    flush=True,
                )
            self.ready.set()
        else:
            self.ready.clear()

    def bond_reply(self, packet):
        # Command Complete contains status and address only. Pairing and
        # handling key material stay exclusively with Windows.
        if self.handle is not None and len(packet) == 13 and packet[7:] == self.address:
            self.windows_bond = packet[6] == 0
            self.refresh_ready()

    async def wait_connected(self, request, cancelled=None):
        # Don't page a headset after Windows deliberately dropped it during
        # authentication. Only request a link for a new START on an idle radio.
        generation = self.generation
        requested = False
        try:
            async with asyncio.timeout(18):
                while self.generation == generation:
                    if cancelled is not None and cancelled():
                        raise RuntimeError("START cancelled")
                    if (conn := self.secure_connection()) is not None:
                        return conn
                    if self.handle is None and not requested:
                        request()
                        requested = True
                    await asyncio.sleep(0.05)
                raise RuntimeError("Windows disconnected during START")
        except TimeoutError:
            conn = self.device.connections.get(self.handle)
            print(
                f"FreeClip link timeout: acl={self.handle is not None} "
                f"connection={conn is not None} encrypted={bool(conn and conn.encryption)} "
                f"authenticated={bool(conn and conn.authenticated)} "
                f"windows_bond={self.windows_bond} security_failed={self.security_failed}",
                flush=True,
            )
            raise

    def event(self, packet):
        # Windows is the sole owner of pairing, security and link control.
        # Bumble needs the actual connection lifetime and security state.
        code = packet[1]
        if code in (3, 0x2C) and not packet[3] and packet[12] in (0, 2):
            if self.handle is not None and packet[6:12] == self.address:
                self.voice_handles.add(word(packet, 4))
            return
        if code == 5 and not packet[3]:
            self.voice_handles.discard(word(packet, 4))
        if code == 3:
            if packet[3] or packet[6:12] != self.address or packet[12] != 1:
                return
            self.handle = word(packet, 4)
            self.windows_bond = self.security_failed = False
            self.ready.clear()
            self.device.l2cap_channel_manager.identifiers[self.handle] = 0xA0
            print("FreeClip Windows link up", flush=True)
        elif code not in (5, 6, 8, 0x59) or word(packet, 4) != self.handle:
            return
        self.device.host.on_packet(packet)
        if code == 5 and not packet[3]:
            self.generation += 1
            self.volume.reset()
            self.handle = None
            self.windows_bond = self.security_failed = False
            self.ready.clear()
            self.voice_handles.clear()
            self.owners.clear()
            self.waiting.clear()
            self.remaining = 0
            self.incoming_media = False
            print(f"FreeClip Windows link down reason={packet[6]:02x}", flush=True)
        elif code in (8, 0x59, 6):
            if packet[3]:
                self.security_failed = True
                self.windows_bond = False
            elif code == 6:
                self.security_failed = False
            self.refresh_ready()

    def incoming(self, packet):
        if (packet[2] >> 4) & 3 != 1:
            if self.volume.observe(packet, False):
                return None
            self.incoming_media = self._media_pdu(packet)
        return self.incoming_media

    def _media_pdu(self, packet):
        if len(packet) < 9 or not self.ready.is_set():
            return False
        cid = word(packet, 7)
        if cid == 1:
            if len(packet) < 15:
                return False
            code = packet[9]
            if code in (8, 9):
                # Huawei HiEcho requests and replies. Ordinary echo is Windows'.
                return packet[13] in (0x3F, 0xF3)
            if code == 2:
                return word(packet, 13) == 0x19
            if code in (3, 7) and len(packet) >= 17:
                cid = word(packet, 15)
            elif code in (4, 5, 6):
                cid = word(packet, 13)
            else:
                return False
        return (
            self.device.l2cap_channel_manager.find_channel(self.handle, cid) is not None
        )

    def send(self, radio, packet, windows):
        # Fragments on one handle have no channel ID after the first. Finish
        # the current PDU before admitting any traffic from the other host.
        if self.remaining and self.fragment_owner != windows:
            self.waiting.append((packet, windows))
            return
        self._send(radio, packet, windows)
        while self.waiting and (
            not self.remaining or self.waiting[0][1] == self.fragment_owner
        ):
            self._send(radio, *self.waiting.popleft())

    def _send(self, radio, packet, windows):
        if (packet[2] >> 4) & 3 != 1:
            if windows:
                self.volume.observe(packet, True)
            # The headset can have only one AVDTP signaling session. Refuse
            # BthA2dp's competing PSM while leaving HFP, SDP and AVRCP intact.
            if (
                windows
                and len(packet) == 17
                and word(packet, 7) == 1
                and packet[9] == 2
                and word(packet, 13) == 0x19
            ):
                radio.usb.on_packet(struct.pack("<BBBBHH", 4, 19, 5, 1, self.handle, 1))
                radio.usb.on_packet(
                    struct.pack(
                        "<BHHHHBBHHHHH",
                        2,
                        self.handle | 0x2000,
                        16,
                        12,
                        1,
                        3,
                        packet[10],
                        8,
                        0,
                        word(packet, 15),
                        4,
                        0,
                    )
                )
                return
            self.fragment_owner = windows
            self.remaining = word(packet, 5) + 4 if len(packet) >= 7 else 0
        self.remaining = max(0, self.remaining - (len(packet) - 5))
        self.owners.append(windows)
        radio.sink.on_packet(packet)

    def credits(self, records, count):
        # A single Number Of Completed Packets entry can cover both queues.
        # Flush on link loss, never credit another device using a recycled ID.
        counts = [0, 0]
        for _ in range(min(count, len(self.owners))):
            counts[self.owners.popleft()] += 1
        for record, n in zip(records, counts):
            if n:
                record.extend(struct.pack("<HH", self.handle, n))


@asynccontextmanager
async def windows_radio(peer):
    config = play.device.DeviceConfiguration(
        name="L2HC Windows",
        le_enabled=False,
        classic_enabled=True,
        classic_accept_any=False,
        discoverable=False,
    )
    async with await play.open_transport("usb:0489:e110") as usb:
        host = MediaHost(controller_source=usb.source, controller_sink=usb.sink)
        dev = play.device.Device(config=config, host=host)
        play.configure(dev)
        await dev.power_on()
        try:
            media = WindowsMedia(dev, bytes(hci.Address(peer + "/P")))
            async with share(usb, media=media) as (radio, _):
                yield radio
        finally:
            await asyncio.wait_for(dev.power_off(), 5)
