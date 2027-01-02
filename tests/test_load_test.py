"""Load test helper statistics (ops/load_test.py)."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("load_test", REPO_ROOT / "ops" / "load_test.py")
load_test = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(load_test)


class TickStatsTests(unittest.TestCase):
    def test_empty_and_invalid_samples(self):
        self.assertEqual(
            load_test.tick_stats([]),
            {"samples": 0, "max_s": None, "p95_s": None, "mean_s": None},
        )
        self.assertEqual(
            load_test.tick_stats(None),
            {"samples": 0, "max_s": None, "p95_s": None, "mean_s": None},
        )
        self.assertEqual(
            load_test.tick_stats([True, "0.5", None, float("nan")])["samples"], 0,
        )

    def test_stats_values(self):
        out = load_test.tick_stats([0.001, 0.002, 0.003, 0.010])
        self.assertEqual(out["samples"], 4)
        self.assertEqual(out["max_s"], 0.01)
        self.assertEqual(out["mean_s"], 0.004)
        self.assertEqual(out["p95_s"], 0.01)
        self.assertEqual(load_test.tick_stats([0.004])["p95_s"], 0.004)

    def test_filters_non_numeric_entries(self):
        out = load_test.tick_stats([0.002, None, "x", False, 0.006])
        self.assertEqual(out["samples"], 2)
        self.assertEqual(out["max_s"], 0.006)
        self.assertEqual(out["mean_s"], 0.004)


if __name__ == "__main__":
    unittest.main()
