"""The frozen bridge must receive its device identities from the build.

Source checkouts use non-unique pid.codes IDs for private testing only.
"""

import json
import re
import sys
from pathlib import Path


def load_ids(path: Path) -> tuple[tuple[int, int], tuple[int, int]]:
    config = json.loads(path.read_bytes())
    values = config["bluetooth"], config["audio"]
    if not all(re.fullmatch(r"[0-9A-F]{4}:[0-9A-F]{4}", v) for v in values):
        raise ValueError("Invalid USB identity")
    if values[0] == values[1]:
        raise ValueError("Duplicate USB identity")
    return tuple((int(v[:4], 16), int(v[5:], 16)) for v in values)


if getattr(sys, "frozen", False):
    BLUETOOTH, AUDIO = load_ids(Path(__file__).with_name("usb-ids.json"))
else:
    BLUETOOTH, AUDIO = (0x1209, 1), (0x1209, 2)
