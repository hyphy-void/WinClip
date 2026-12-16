"""Build policy and descriptor injection without packaging or device access."""

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "player"))
import usb_ids


class IdentityTests(unittest.TestCase):
    def test_frozen_descriptors_require_the_packaged_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Isolate the PyInstaller-style module directory from the checkout.
            shutil.copy(ROOT / "player" / "usb_ids.py", tmp)
            code = (
                "import sys; sys.frozen = True; sys.path.append(sys.argv[1]); "
                "import usb_bluetooth, usb_audio; "
                "print((usb_bluetooth.DEVICE[8:12]+usb_audio.DEVICE[8:12]).hex())"
            )

            def probe():
                return subprocess.run(
                    [sys.executable, "-c", code, str(ROOT / "player")],
                    check=False,
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                )

            missing = probe()
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("usb-ids.json", missing.stderr)
            path = Path(tmp) / "usb-ids.json"
            # Synthetic values for this isolated fixture only.
            path.write_text('{"bluetooth":"ABCD:EF11","audio":"ABCD:EF12"}')
            result = probe()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                bytes.fromhex(result.stdout),
                struct.pack("<4H", 0xABCD, 0xEF11, 0xABCD, 0xEF12),
            )
            for value in ("ABCD:EF11", "ABCD:00000", "not-an-id"):
                path.write_text(json.dumps({"bluetooth": "ABCD:EF11", "audio": value}))
                with self.assertRaises(ValueError):
                    usb_ids.load_ids(path)

    @unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
    def test_build_policy(self):
        result = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(ROOT / "tests" / "usb-ids.ps1"),
            ],
            env={**os.environ, "WINCLIP_AUDIO_USB_ID": "untrusted"},
            check=False,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
