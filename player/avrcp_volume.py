"""Share Windows' existing AVRCP control channel on the FreeClip ACL.

Observe only the volume notification Windows already registers. Send our
own SetAbsoluteVolume with a free transaction label using Bumble's ACL
queue. Other transactions and all Windows notifications stay with Windows.
"""

import time

from bumble.core import BaseBumbleError
from shared_radio import word

INITIAL = 0x8000
CHANGED = 0x8100
ACCEPTED = 0x8200
UNAVAILABLE = 0x8300
AVCTP = 0x0017
VENDOR = bytes.fromhex("48 00 00 19 58")
SET = bytes.fromhex("11 0e 00 48 00 00 19 58 50 00 00 01")


class AbsoluteVolume:
    def __init__(self):
        self.local = self.remote = None
        self.level = self.report = self.wanted = self.pending = None
        self.labels = set()
        self.stale = set()
        self.notification = None
        self.next_send = 0.0
        self.blocked = False

    def reset(self):
        active = self.level is not None or self.pending is not None
        self.__init__()
        if active:
            self.report = UNAVAILABLE

    def signal(self, packet, outgoing):
        if len(packet) < 17:
            return
        code = packet[9]
        a, b = word(packet, 13), word(packet, 15)
        if code == 2 and a == AVCTP and b >= 64:
            if self.local is not None or self.remote is not None:
                return
            if outgoing:
                self.local = b
            else:
                self.remote = b
        elif code == 3 and len(packet) >= 21:
            if b != (self.remote if outgoing else self.local):
                return
            result = word(packet, 17)
            if result == 1:  # pending authentication
                return
            if result or a < 64:
                self.reset()
            elif outgoing:
                self.local = a
            else:
                self.remote = a
        elif code in (6, 7) and (a, b) in (
            (self.local, self.remote),
            (self.remote, self.local),
        ):
            self.reset()

    def observe(self, packet, outgoing):
        """Return True only for our own complete SetAbsoluteVolume reply."""
        if len(packet) < 9 or (packet[2] >> 4) & 3 == 1:
            return False
        cid = word(packet, 7)
        if cid == 1:
            self.signal(packet, outgoing)
            return False
        if cid != (self.remote if outgoing else self.local):
            return False
        p = packet[9:]
        if len(p) < 6 or p[1:3] != b"\x11\x0e" or p[0] & 15 != (0 if outgoing else 2):
            return False
        label, response = p[0] >> 4, p[3] & 15
        if outgoing:
            self.labels.add(label)
            if self.pending and label == self.pending[0]:
                # Windows reused our label. Never swallow its response.
                self.fail()
        elif response != 15:
            self.labels.discard(label)
        if (
            len(p) < 14
            or p[4:9] != VENDOR
            or p[10] != 0
            or len(p) != 13 + int.from_bytes(p[11:13], "big")
            or len(p) != word(packet, 5)
        ):
            return False
        if p[9] == 0x31 and p[13] == 13:
            if outgoing and response == 3 and len(p) == 18:
                self.notification = label
            elif (
                not outgoing
                and label == self.notification
                and len(p) == 15
                and response in (13, 15)
                and p[14] <= 127
            ):
                value = p[14]
                if response == 13:
                    self.notification = None
                # Only a notification registered by Windows can re-establish
                # the baseline after a failed write. INITIAL keeps the quieter
                # side and leaves protection muted above its limit.
                self.blocked = False
                if value != self.level:
                    kind = INITIAL if self.level is None else CHANGED
                    self.level = value
                    self.report = kind | value
                    self.wanted = None
                    print(
                        f"AVRCP {'initial' if kind == INITIAL else 'changed'} {value}/127",
                        flush=True,
                    )
        elif not outgoing and p[9] == 0x50 and len(p) == 14:
            if label in self.stale:
                self.stale.discard(label)
                return False
            own = self.pending is not None and label == self.pending[0]
            if own:
                self.pending = None
            if response == 9 and p[13] <= 127 and not self.blocked:
                self.level = p[13]
                if not own or self.wanted is None:
                    self.report = (ACCEPTED if own else CHANGED) | self.level
                print(
                    f"AVRCP {'accepted' if own else 'Windows'} {self.level}/127",
                    flush=True,
                )
            elif own:
                self.fail()
            return own
        return False

    def fail(self):
        if self.pending:
            # A late ACK must not confirm a new request or change the level.
            self.stale.add(self.pending[0])
        self.blocked = True
        self.level = self.wanted = self.pending = None
        self.report = UNAVAILABLE
        print("AVRCP volume unavailable, waiting for Windows notification", flush=True)

    def resume(self):
        if self.level is not None:
            self.report = INITIAL | self.level

    def poll(self, conn, request, voice):
        if self.level is not None:
            if request is not None:
                self.wanted = request
            if self.pending is not None:
                if time.monotonic() > self.pending[1]:
                    self.fail()
            elif (
                self.wanted is not None
                and not voice
                and time.monotonic() >= self.next_send
            ):
                label = next(
                    (
                        n
                        for n in reversed(range(16))
                        if n not in self.labels and n not in self.stale
                    ),
                    None,
                )
                if label is not None:
                    value, self.wanted = self.wanted, None
                    now = time.monotonic()
                    self.next_send = now + 0.055
                    self.pending = (label, now + 1.5)
                    try:
                        conn.send_l2cap_pdu(
                            self.remote, bytes([label << 4]) + SET + bytes([value])
                        )
                    except (BaseBumbleError, OSError, RuntimeError, ValueError):
                        # Optional volume control must never tear down playback.
                        self.fail()
        report, self.report = self.report, None
        return report
