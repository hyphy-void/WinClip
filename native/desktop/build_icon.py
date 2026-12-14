"""Compile the WinClip vector mark to a multi-resolution Windows icon."""

from pathlib import Path
from struct import pack

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def build():
    source = Path(__file__).with_name("winclip.svg")
    mark = QSvgRenderer(str(source))
    if not mark.isValid():
        raise ValueError(source)
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    directory = bytearray(pack("<HHH", 0, 1, len(sizes)))
    offset = 6 + 16 * len(sizes)
    frames = bytearray()
    for size in sizes:
        image = QImage(size * 4, size * 4, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        with QPainter(image) as painter:
            mark.render(painter)
        data = QBuffer()
        data.open(QIODevice.WriteOnly)
        if not image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(data, "PNG"):
            raise RuntimeError(f"Cannot encode {size}px icon")
        dim = size % 256  # ICO stores 256 as zero.
        directory += pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, data.size(), offset + len(frames))
        frames.extend(bytes(data.data()))
    source.with_suffix(".ico").write_bytes(directory + frames)


if __name__ == "__main__":
    build()
