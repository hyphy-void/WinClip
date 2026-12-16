"""Offline fixtures for the USB source archive gate. No device or network access."""

import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native/rust"))
import usb_sources as sources


class SourceTests(unittest.TestCase):
    def test_verified_cache_only_when_offline(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(sources, "BUILD", Path(temp)),
            patch.object(sources.subprocess, "run") as download,
        ):
            with self.assertRaises(FileNotFoundError):
                sources.archive(sources.LIBUSB, offline=True)
            download.assert_not_called()
            path = Path(temp) / sources.LIBUSB
            path.write_bytes(b"wrong version")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                sources.archive(sources.LIBUSB, offline=True)
            sources.verify(path, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_wrapper_matches_the_frozen_modules(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / sources.WRAPPER
            toc = folder / "PYZ-00.toc"
            records = []
            with tarfile.open(source, "w:gz") as archive:
                for name in ("__init__", "_libusb1", "_version"):
                    data = name.encode()
                    path = folder / (name + ".py")
                    path.write_bytes(data)
                    module = "usb1" if name == "__init__" else "usb1." + name
                    records.append((module, str(path), "PYMODULE"))
                    member = tarfile.TarInfo("libusb1-3.4.0/usb1/" + path.name)
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
            toc.write_text(repr((None, records)), encoding="utf8")
            sources.verify_wrapper(toc, source)
            (folder / "_libusb1.py").write_bytes(b"different")
            with self.assertRaisesRegex(ValueError, "differs"):
                sources.verify_wrapper(toc, source)
            toc.write_text(repr((None, records[:1])), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Missing"):
                sources.verify_wrapper(toc, source)


if __name__ == "__main__":
    unittest.main()
