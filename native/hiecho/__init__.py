"""FreeClip 2 Hiecho startup using the Windows SDP namespace and BthPort."""

import asyncio
import logging
import struct
import sys
from pathlib import Path

from .sdp import advertise

# player/play.py also supports direct execution and imports siblings by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "player"))
try:
    from player.play import PROFILE, SERVICES, crc, fields, frame, tlv
finally:
    sys.path.pop(0)

__all__ = ["advertise", "negotiate", "refresh"]
LOG = logging.getLogger(__name__)

_PROFILE = frame(5, 1, tlv(9, PROFILE))
_STARTUP = (
    (frame(1, 1, tlv(1, SERVICES)), 0.08),
    # Omit 09/01: the FreeClip 2 response is 56 bytes, above BthPort's 44-byte limit.
    (_PROFILE, 0.16),
    (
        frame(
            8,
            10,
            tlv(1, struct.pack("<I", 19))
            + tlv(2, b"\x01")
            + tlv(3, struct.pack("<H", 385))
            + tlv(4, struct.pack("<HHH", 280, 280, 280)),
        ),
        0.30,
    ),
)


def _valid(request, response):
    return bool(
        len(response) >= 8
        and response[:3] == b"\xf3" + request[1:3]
        and crc(response[:-2]) == response[-2:]
        and fields(response[3:-2])
    )


async def _exchange(radio, messages):
    results = []
    for request, delay in messages:
        # A standard L2CAP echo can return the request itself. It is not a
        # Hiecho response. Let AVDTP determine support.
        command = request[1:3].hex()
        try:
            reply = await radio.echo(request)
        except OSError as error:
            # An unreachable FreeClip can consume about 13 s for each ping.
            # Restart from the first service request once the link returns.
            if (
                not results
                and messages is _STARTUP
                and getattr(error, "winerror", None) in (121, 1167)
            ):
                raise
            LOG.warning("Hiecho %s failed: %s", command, error)
            results.append(False)
        else:
            ok = _valid(request, reply)
            LOG.info("Hiecho %s response length=%s valid=%s", command, len(reply), ok)
            results.append(ok)
        await asyncio.sleep(delay)
    return results


async def negotiate(radio):
    """Call before opening AVDTP, with advertise() already active."""
    return await _exchange(radio, _STARTUP)


async def refresh(radio):
    """Refresh the profile after opening the AVDTP signaling channel."""
    return await _exchange(radio, [(_PROFILE, 0.2)])
