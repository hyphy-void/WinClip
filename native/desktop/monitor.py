"""Playback history and scalable artwork for the Windows dashboard."""

import threading
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

WINDOW = 120


class History:
    def __init__(self):
        self.lock = threading.Lock()
        self.points = deque(maxlen=600)

    def append(self, sample):
        with self.lock:
            if self.points and sample.frames <= self.points[-1].frames:
                self.points.clear()
            self.points.append(sample)

    def view(self, now):
        with self.lock:
            data = tuple(self.points)
        if not data:
            return (), None
        return tuple(p for p in data if p.stamp >= now - WINDOW), data[-1]


def metrics(last):
    if not last:
        return ["—"] * 6
    share = last.high / last.frames
    avg = 320 if last.rate == 320 else 640 + 320 * share
    return [
        f"{share:.1%}",
        f"{avg:.1f}",
        f"{last.down} / {last.up}",
        f"{last.pending} / {last.peak}",
        str(last.late),
        str(last.drops),
    ]


def status(last, state, now):
    if not last or state != "streaming" or now - last.stamp >= 3:
        return "上次会话" if last else "", "—"
    return "", f"{last.rate} kbps"


class ClipArt(QWidget):
    """Twin open-ear clips rendered in logical pixels, including at fractional DPI."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(218, 126)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for x, y, angle, scale in [(153, 55, 22, -0.84), (69, 68, -19, 1)]:
            p.save()
            p.translate(x, y)
            p.rotate(angle)
            p.scale(scale, abs(scale))
            arc = QPainterPath(QPointF(11, -29))
            arc.cubicTo(-57, -46, -58, 38, 9, 31)
            for dy, size, color in [
                (6, 15, "#16032A58"),
                (0, 14, "#0d1e37"),
                (-2, 9, "#4e6b8b"),
                (-4, 2, "#bbdcf5"),
            ]:
                p.setPen(QPen(QColor(color), size))
                p.drawPath(arc.translated(0, dy))
            p.setPen(Qt.NoPen)
            for cx, cy, w, h, rot in [(7, -29, 56, 36, 21), (8, 30, 42, 41, 0)]:
                p.save()
                p.translate(cx, cy)
                p.rotate(rot)
                rect = QRectF(-w / 2, -h / 2, w, h)
                p.setBrush(QColor("#20052646"))
                p.drawRoundedRect(rect.translated(0, 5), h / 2, h / 2)
                g = QRadialGradient(-w * 0.14, -h * 0.28, w * 0.75)
                for at, col in [
                    (0, "#d3e6f7"),
                    (0.18, "#859fb9"),
                    (0.4, "#3f5776"),
                    (0.68, "#13243b"),
                    (0.84, "#081528"),
                    (1, "#7a95b0"),
                ]:
                    g.setColorAt(at, QColor(col))
                p.setBrush(g)
                p.drawRoundedRect(rect, h / 2, h / 2)
                p.setBrush(QColor("#7cffffff"))
                p.drawEllipse(QRectF(-w * 0.23, -h * 0.37, w * 0.22, 2.3))
                p.setBrush(QColor("#071629"))
                if cy > 0:
                    for i in range(5):
                        p.drawEllipse(QPointF(8 + i, 3 + i), 0.8, 0.8)
                else:
                    p.drawRoundedRect(QRectF(10, 1, 8, 2.8), 1, 1)
                p.restore()
            p.restore()
        p.end()


class Chart(QWidget):
    def __init__(self, history):
        super().__init__()
        self.history = history
        self.live = self.dark = False
        self.setMinimumHeight(140)
        self.setAccessibleName("最近两分钟的编码码率，单位 kbps")

    def paintEvent(self, event):
        now = time.monotonic()
        points, last = self.history.view(now)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            f = QFont("Segoe UI")
            f.setPixelSize(12)
            p.setFont(f)
            ink = QColor("#aebdd1" if self.dark else "#5a6b80")
            grid = QColor("#364353" if self.dark else "#dfe7f0")
            blue = QColor("#70baff" if self.dark else "#1467d8")
            amber = QColor("#ffba69" if self.dark else "#b4670a")
            right = self.width() - 23
            bottom = self.height() - 28

            def x(t):
                return right - (now - t) * (right - 42) / WINDOW

            rates = (960, 640, 320) if last and last.rate == 320 else (960, 640)

            def y(rate):
                return 13 + (960 - rate) * (bottom - 23) / (960 - rates[-1])

            for rate in rates:
                p.setPen(ink)
                p.drawText(QPointF(2, y(rate) + 4), str(rate))
                p.setPen(QPen(grid, 1, Qt.DashLine))
                p.drawLine(QPointF(42, y(rate)), QPointF(right, y(rate)))
            for sec in range(120, -1, -30):
                pos = x(now - sec)
                p.setPen(ink)
                p.drawText(
                    QRectF(pos - 22, bottom + 6, 44, 20),
                    Qt.AlignCenter,
                    f"−{sec}s" if sec else "现在",
                )
            if not points:
                return
            for i, point in enumerate(points):
                nxt = points[i + 1] if i + 1 < len(points) else None
                end = nxt.stamp if nxt else now if self.live else point.stamp
                if end - point.stamp >= 3:
                    continue
                a, b = x(point.stamp), x(end)
                top = y(point.rate)
                col = blue if point.rate == 960 else amber
                fill = QLinearGradient(0, top, 0, bottom)
                for t, alpha in [(0, 44), (1, 3)]:
                    tint = QColor(col)
                    tint.setAlpha(alpha)
                    fill.setColorAt(t, tint)
                p.fillRect(QRectF(a, top, b - a, bottom - top), fill)
                p.setPen(QPen(col, 2.6))
                p.drawLine(QPointF(a, top), QPointF(b, top))
                if nxt and nxt.rate != point.rate:
                    p.drawLine(QPointF(b, top), QPointF(b, y(nxt.rate)))
            if self.live:
                p.setPen(Qt.NoPen)
                p.setBrush(blue if last.rate == 960 else amber)
                p.drawEllipse(QPointF(right, y(last.rate)), 4.5, 4.5)
