"""Per-user playback settings and read-only Windows battery query."""

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from native import session

PROFILES = {96000: ("auto", "960", "640", "320"), 48000: ("320",)}
THEMES = ("跟随系统", "浅色", "深色")


@dataclass(frozen=True)
class Settings:
    rate: int = 96000
    bitrate: str = "auto"
    theme: str = THEMES[0]

    def __post_init__(self):
        if (
            type(self.rate) is not int
            or self.bitrate not in PROFILES.get(self.rate, ())
            or self.theme not in THEMES
        ):
            raise ValueError("Invalid settings")

    @property
    def label(self):
        mode = "自适应" if self.bitrate == "auto" else f"固定 {self.bitrate} kbps"
        return f"{self.rate // 1000} kHz   /   24 bit   ·   {mode}"

    def flags(self):
        return ["watch", "--rate", str(self.rate), "--bitrate", self.bitrate]

    def save(self):
        dest = session.HOME / "preferences.json"
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self)), encoding="utf-8")
        tmp.replace(dest)

    @classmethod
    def load(cls):
        try:
            return cls(
                **json.loads(
                    (session.HOME / "preferences.json").read_text(encoding="utf-8")
                )
            )
        except (ValueError, TypeError, OSError):
            return cls()


def targets(tool):
    if not tool.is_file():
        return []
    output = subprocess.check_output(
        [str(tool), "targets"], timeout=8, creationflags=subprocess.CREATE_NO_WINDOW
    )
    return [
        s
        for s in output.decode("ascii").strip().split("|")
        if re.fullmatch("[0-9a-fA-F]{12}", s)
    ]


def battery(tool):
    candidates = targets(tool)
    if tool.is_file() and len(candidates) != 1:
        return None
    # The hands-free service remains on the Microsoft driver during playback.
    command = r"""
    $item = @(Get-PnpDevice -PresentOnly -FriendlyName 'HUAWEI FreeClip 2 Hands-Free AG' |
        Where-Object { $_.InstanceId -like '*&ADDRESS_*' })
    if ($item.Count -eq 1) {
        (Get-PnpDeviceProperty -InstanceId $item[0].InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2').Data
    }
    """.replace("ADDRESS", candidates[0] if candidates else "?" * 12)
    exe = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    value = subprocess.check_output(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", command],
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).strip()
    return int(value) if value.isdigit() and int(value) <= 100 else None
