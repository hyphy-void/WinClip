"""Live Windows SDP checks. Uses the existing FreeClip 2 pairing."""

import argparse
import ctypes as C
import json
import re
import struct
import subprocess
from pathlib import Path

from .sdp import RECORD, WS, _winsock, advertise, local_address, lookup


def paired():
    probe = Path(__file__).resolve().parents[2] / "build/msvc/Release/l2hc-probe.exe"
    output = subprocess.check_output([probe, "--list"]).decode("ascii", "replace")
    matches = re.findall(
        r"(?im)^([0-9a-f]{12})\s+(?:remembered|connected)\s+HUAWEI FreeClip 2\s*$",
        output,
    )
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one paired FreeClip 2")
    return int(matches[0], 16)


def winsock_psm25(address):
    """Check the connect result, not merely the availability of a socket."""
    with _winsock():
        WS.socket.restype = C.c_size_t
        sock = C.c_size_t(WS.socket(32, 1, 0x100))  # AF_BTH, SOCK_STREAM, L2CAP
        if sock.value == C.c_size_t(-1).value:
            return {"socket_error": WS.WSAGetLastError()}
        try:
            addr = struct.pack("<HQ16sI", 32, address, bytes(16), 25)
            if WS.connect(sock, addr, len(addr)):
                return {"connect_error": WS.WSAGetLastError()}
            return {"connected": True}
        finally:
            WS.closesocket(sock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--connect",
        action="store_true",
        help="Also try a direct Winsock L2CAP connection to PSM 25; close immediately",
    )
    args = parser.parse_args()
    local = local_address()
    peer = paired()
    before = lookup(local, 0xFE35)
    with advertise():
        active = lookup(local, 0xFE35)
        report = {
            "local_audio_source": len(lookup(local, 0x110A)),
            "fe35_record": any(record.endswith(RECORD[2:]) for record in active),
            "peer_records": {
                f"{service:04x}": len(lookup(peer, service))
                for service in (0x110B, 0x110E, 0x111E, 0xFE35)
            },
        }
        if args.connect:
            report["winsock_psm25"] = winsock_psm25(peer)
    after = lookup(local, 0xFE35)
    report["fe35_counts"] = [len(before), len(active), len(after)]
    print(json.dumps(report, indent=2))
    if (
        len(active) != len(before) + 1
        or sorted(before) != sorted(after)
        or not report["fe35_record"]
        or not report["peer_records"]["110b"]
    ):
        raise SystemExit("SDP validation failed")


if __name__ == "__main__":
    main()
