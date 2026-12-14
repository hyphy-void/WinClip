"""Only the local player's own Bumble bonds, protected for this Windows user."""

import json
import os
from pathlib import Path

import win32crypt
from bumble.keys import JsonKeyStore

HOME = Path(os.environ["LOCALAPPDATA"]) / "L2HC"
DB = HOME / "pairing.dpapi"


class Bonds(JsonKeyStore):
    def __init__(self, namespace):
        super().__init__(namespace, str(DB))

    async def load(self):
        db = read_db()
        return db, db.setdefault(self.namespace, {})

    async def save(self, db):
        HOME.mkdir(parents=True, exist_ok=True)
        data = win32crypt.CryptProtectData(
            json.dumps(db).encode(), "L2HC", None, None, None, 1
        )
        tmp = DB.with_suffix(".new")
        tmp.write_bytes(data)
        tmp.replace(DB)


def read_db():
    if not DB.exists():
        return {}
    return json.loads(
        win32crypt.CryptUnprotectData(DB.read_bytes(), None, None, None, 1)[1]
    )


def sync_record(radio, peer):
    def normalized(addr):
        return addr.removesuffix("/P").upper()

    for local, devices in read_db().items():
        if normalized(local) != radio:
            continue
        for remote, data in devices.items():
            if normalized(remote) == peer and "link_key" in data:
                return {
                    "radio": radio,
                    "keys": [{"address": peer, "key": data["link_key"]["value"]}],
                }
    return None
