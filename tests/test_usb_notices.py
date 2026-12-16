"""Notice generation from synthetic PyInstaller and wheel records, offline."""

import io
import sys
import tempfile
import unittest
from importlib import metadata
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native/rust"))
import usb_notices


class NoticeTests(unittest.TestCase):
    def test_frozen_only_and_unmatched_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / "site-packages"
            site.mkdir()
            for name in ("fixture", "unused"):
                (site / f"{name}.py").touch()
                info = site / f"{name}-1.0.dist-info"
                info.mkdir()
                (info / "METADATA").write_text(f"Name: {name}\nVersion: 1.0\n")
                (info / "LICENSE").write_text(f"Terms for {name}")
                (info / "RECORD").write_text(f"{name}.py,,\n{info.name}/LICENSE,,\n")
            for table, filename in (("PYZ", "fixture.py"), ("COLLECT", "orphan.pyd")):
                entries = [(filename, str(site / filename), "BINARY")]
                (root / f"{table}-00.toc").write_text(
                    repr((None, entries)), encoding="utf8"
                )
            stream, review = io.StringIO(), []
            distributions = list(metadata.distributions(path=[str(site)]))
            with patch.object(metadata, "distributions", return_value=distributions):
                self.assertEqual(usb_notices.python_notices(root, stream, review), 1)
            self.assertIn("Terms for fixture", stream.getvalue())
            self.assertNotIn("Terms for unused", stream.getvalue())
            self.assertIn("orphan.pyd", str(review))
            self.assertNotIn(tmp, stream.getvalue() + str(review))

    def test_missing_license_is_reported(self):
        review = []
        usb_notices.collect(io.StringIO(), "example 2.0", [], review)
        self.assertIn("example 2.0", str(review))


if __name__ == "__main__":
    unittest.main()
