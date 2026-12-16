"""Prepare source archives beside a shared USB build, never inside its installer."""

import argparse
import ast
import hashlib
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

BUILD = Path(__file__).resolve().parents[2] / "build"
QT = "qtbase-everywhere-src-6.10.2.tar.xz"
LIBUSB = "libusb-1.0.29.tar.bz2"
WRAPPER = "libusb1-3.4.0.tar.gz"
# Matched against VS2019/MS64/dll/libusb-1.0.dll in the upstream 1.0.29
# seven-zip release (SHA256 964a38152ca9a104cd00ec8d2f0617b89cd814f9b635e29763c68563d951521d).
DLL_SHA256 = "14d03b756ce311f341a009b695c38cf099da442e6674cd4460820512e04ea6fd"
SOURCES = {
    QT: (
        f"https://download.qt.io/archive/qt/6.10/6.10.2/submodules/{QT}",
        "aeb78d29291a2b5fd53cb55950f8f5065b4978c25fb1d77f627d695ab9adf21e",
    ),
    LIBUSB: (
        f"https://github.com/libusb/libusb/releases/download/v1.0.29/{LIBUSB}",
        "5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85",
    ),
    WRAPPER: (
        "https://files.pythonhosted.org/packages/89/35/f9d2a990d092d647b47540cd229e1d68432c0f51183484ca189612a4824c/"
        + WRAPPER,
        "9cf5638506d54f21bf36550d97ea63189111a23c4d8078f630103a2052135f45",
    ),
}


def verify(path, expected):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(f"Review source/version mismatch for {path.name}")


def archive(name, offline):
    url, expected = SOURCES[name]
    cached = BUILD / name
    if not cached.exists() and not offline:
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            new = Path(tmp) / name
            subprocess.run(
                [
                    "curl.exe",
                    "-fsSL",
                    "--proto",
                    "=https",
                    "--retry",
                    "2",
                    url,
                    "-o",
                    str(new),
                ],
                check=True,
            )
            verify(new, expected)
            new.replace(cached)
    verify(cached, expected)
    return cached


def verify_wrapper(toc, source):
    records = ast.literal_eval(toc.read_text(encoding="utf8"))[-1]
    inputs = {
        module: Path(path)
        for module, path, _ in records
        if module.split(".")[0] == "usb1"
    }
    if not {"usb1", "usb1._libusb1", "usb1._version"} <= inputs.keys():
        raise ValueError("Missing frozen usb1 modules")
    with tarfile.open(source) as package:
        for module, path in inputs.items():
            relative = module.replace(".", "/")
            if path.name == "__init__.py":
                relative += "/__init__"
            member = package.getmember(f"libusb1-3.4.0/{relative}.py")
            if (
                not member.isfile()
                or package.extractfile(member).read() != path.read_bytes()
            ):
                raise ValueError(f"Frozen {module} differs from source archive")


def prepare(payload, toc, offline):
    verify(payload / "usb/_internal/usb1/libusb-1.0.dll", DLL_SHA256)
    files = [archive(name, offline) for name in SOURCES]
    verify_wrapper(toc, BUILD / WRAPPER)
    # Ship upstream authors and terms alongside the DLL, even when the
    # wrapper's wheel only includes notices for the Python binding.
    with tarfile.open(BUILD / LIBUSB) as package:
        for name in ("AUTHORS", "COPYING"):
            member = package.getmember(f"libusb-1.0.29/{name}")
            if not member.isfile():
                raise ValueError(f"Unexpected libusb {name} entry")
            target = payload / "usb-notices" / f"libusb-{name}.txt"
            target.write_bytes(package.extractfile(member).read())
    destination = BUILD / "usb-sources" / payload.name
    destination.mkdir(parents=True, exist_ok=True)
    lines = []
    for path in files:
        expected = SOURCES[path.name][1]
        target = destination / path.name
        shutil.copyfile(path, target)
        verify(target, expected)
        lines.append(f"{expected}  {target.name}\n")
    (destination / "SHA256SUMS.txt").write_text(
        "".join(lines), encoding="ascii", newline="\n"
    )
    print(f"Verified source archives: {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("toc", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    prepare(args.payload, args.toc, args.offline)
