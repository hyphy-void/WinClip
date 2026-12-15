"""Copy notices directly from the pinned matching Qt source without extracting files."""
import re
import sys
import tarfile
from pathlib import PurePosixPath

count = 0
with tarfile.open(sys.argv[1], "r|xz") as archive, open(sys.argv[2], "wb") as output:
    for item in archive:
        path = PurePosixPath(item.name)
        if not item.isfile() or "/src/3rdparty/" not in item.name:
            continue
        if not re.search(r"LICEN[SC]E|COPYRIGHT|COPYING|NOTICE|FTL.TXT", path.name):
            continue
        output.write(f"\n=== {item.name} ===\n".encode())
        output.write(archive.extractfile(item).read())
        count += 1
if count < 30:
    raise ValueError("Unexpected Qt attribution files")
