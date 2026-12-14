"""Link history is bounded and never joins two streams."""

import unittest

from native.desktop import monitor
from native.protocol import LinkSample


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.history = monitor.History()

    def add(self, frame, stamp):
        self.history.append(LinkSample(stamp, frame, 960, frame, 2, 5, 0, 0, 0, 0, 0))

    def test_window_and_reconnect(self):
        for i in range(1000):
            self.add(i + 1, i / 4)
        points, last = self.history.view(250)
        self.assertEqual(len(points), 480)
        self.assertEqual(last.frames, 1000)
        self.assertEqual(self.history.view(400), ((), last))
        self.add(1, 251)
        self.assertEqual(len(self.history.view(251)[0]), 1)

    def test_live_rate_without_countdown(self):
        self.assertEqual(monitor.status(None, "streaming", 11), ("", "—"))
        for down in (0, 1):
            sample = LinkSample(10, 500, 640, 0, 2, 5, 0, 0, down, 0, 500)
            self.assertEqual(monitor.status(sample, "streaming", 11), ("", "640 kbps"))

    def test_no_old_rate_after_stall_or_stop(self):
        self.add(1000, 10)
        _, last = self.history.view(11)
        self.assertIn("960 kbps", monitor.status(last, "streaming", 11))
        self.assertNotIn("960 kbps", monitor.status(last, "streaming", 13))
        self.assertIn("上次会话", monitor.status(last, "retry", 11))
        self.assertEqual(
            monitor.metrics(LinkSample(10, 100, 320, 0, 2, 5, 0, 0, 0, 0, 0))[1],
            "320.0",
        )
