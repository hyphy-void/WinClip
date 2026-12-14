"""The soak report must compare counters from one continuous session."""

import unittest

from .soak import block, sample, summary


class CounterTests(unittest.TestCase):
    def test_difference(self):
        row = sample(
            "Native L2HC 1000 frames, 640 kbps, pending 2, high=0 nonzero=900 peak=5 late=1 drops=2"
        )
        end = dict(row, frames=1500, high=450, nonzero=1400, drops=3)
        totals = summary(row, end)
        self.assertEqual(totals["high_percent"], 90)
        self.assertEqual(totals["low"], 50)
        self.assertEqual(totals["drops"], 1)
        self.assertEqual(totals["late"], 0)
        with self.assertRaises(ValueError):
            summary(end, row)

    def test_disconnect(self):
        self.assertIsNone(
            sample(
                "Native L2HC 1000 frames, 640 kbps, pending 2, high=0 nonzero=900 peak=5 late=1 drops=2\nSession unavailable"
            )
        )

    def test_stereo(self):
        samples = block(bytes.fromhex("000080000040"))
        self.assertEqual(samples.tolist(), [[-1, 0.5]])
