import io
import unittest
from aggregate import summarize


class SummaryTest(unittest.TestCase):
    def test_mixed_status(self):
        stream = io.StringIO("ID,구역,상태\nT1,A,대기\nT2,A,\n")
        self.assertEqual(summarize(stream), ({"A": [0, 1]}, ["T2"]))
