import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_utils import acceptance_result, percentile, summarize_latencies


class BenchmarkUtilsTests(unittest.TestCase):
    def test_percentile_interpolates_values(self):
        result = percentile([10.0, 20.0, 30.0, 40.0], 0.95)
        self.assertAlmostEqual(result, 38.5)

    def test_summarize_latencies_returns_expected_statistics(self):
        summary = summarize_latencies([10.0, 20.0, 30.0, 40.0, 50.0])
        self.assertEqual(summary["runs"], 5)
        self.assertEqual(summary["min_ms"], 10.0)
        self.assertEqual(summary["max_ms"], 50.0)
        self.assertEqual(summary["average_ms"], 30.0)
        self.assertEqual(summary["median_ms"], 30.0)
        self.assertEqual(summary["p95_ms"], 48.0)

    def test_acceptance_result_max_1000(self):
        acceptance = acceptance_result(
            {"average_ms": 850.0, "p95_ms": 975.0},
            "max_1000",
        )
        self.assertTrue(acceptance["passed"])
        self.assertIn("PASSED", acceptance["statement"])

    def test_acceptance_result_range_500_to_1000(self):
        acceptance = acceptance_result(
            {"average_ms": 430.0, "p95_ms": 700.0},
            "range_500_to_1000",
        )
        self.assertFalse(acceptance["passed"])
        self.assertIn("FAILED", acceptance["statement"])


if __name__ == "__main__":
    unittest.main()
