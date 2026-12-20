"""Regression checks for service coverage when no demand point is available."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_service_coverage  # noqa: E402


class CoverageBootstrapTests(unittest.TestCase):
    def test_residents_with_unclassified_building_need_demand_data(self) -> None:
        building = {"prefab": "CustomRowhome01", "position": {"x": 16, "y": 0, "z": 24}}
        for population in (1, 5000):
            with self.subTest(population=population):
                result = check_service_coverage.check({
                    "schema_version": 2,
                    "city_overview": {"population": population},
                    "buildings": {"totalMatches": 1, "returned": 1, "buildings": [building]},
                })
                self.assertEqual(result["status"], "DATA_MISSING")
                self.assertEqual(result["reason"], "DEMAND_DATA_MISSING")
                self.assertFalse(result["health_ok"])
                self.assertEqual(result["summary"]["population"], population)
                self.assertEqual(result["summary"]["demand_points"], 0)

    def test_zero_current_population_allows_bootstrap_with_move_ins_pending(self) -> None:
        result = check_service_coverage.check({
            "schema_version": 2,
            "city_overview": {"population": 0, "populationWithMoveIn": 20},
            "buildings": {"totalMatches": 0, "returned": 0, "buildings": []},
        })
        self.assertEqual(result["status"], "BOOTSTRAP")
        self.assertEqual(result["reason"], "NOT_APPLICABLE")
        self.assertTrue(result["health_ok"])
        self.assertFalse(result["applicable"])
        self.assertEqual(result["services"], {})

    def test_unknown_population_does_not_count_as_zero(self) -> None:
        for payload in (
            {"schema_version": 2, "city_overview": {"populationWithMoveIn": 0}},
            {"city": {"population": "unknown"}},
            {"city": {"population": False}},
            {"population": 0.04},
        ):
            with self.subTest(payload=payload):
                result = check_service_coverage.check(payload)
                self.assertEqual(result["status"], "DATA_MISSING")
                self.assertFalse(result["health_ok"])
