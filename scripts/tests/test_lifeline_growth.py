import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_growth_check
from healthy_fixture import build_healthy_snapshot


class TestGrowthLifelines(unittest.TestCase):
    def test_source_underdelivery_blocks_at_eighty_percent_local_load(self):
        data = build_healthy_snapshot()
        data["city_overview"]["money"] = 200000
        electricity = data["services"]["electricity"]
        electricity.update(production=100, consumption=80, fulfilledConsumption=80)
        electricity["import"] = 40
        self.assertIn("zone_residential_small", city_growth_check.check(data, mode="finite")["allowed_actions"])

        electricity["fulfilledConsumption"] = 40
        for mode in ("finite", "unlimited"):
            with self.subTest(mode=mode):
                result = city_growth_check.check(data, mode=mode)
                priorities = {item["code"]: item for item in result["priorities"]}
                self.assertIn("UTILITY_ELECTRICITY_CRITICAL", priorities)
                self.assertEqual(priorities["UTILITY_ELECTRICITY_CRITICAL"]["priority"], "P0")
                self.assertFalse(result["health_ok"])
                self.assertNotIn("zone_residential_small", result["allowed_actions"])

    def test_source_full_delivery_preserves_local_load_thresholds(self):
        data = build_healthy_snapshot()
        data["services"]["electricity"].update(
            production=100, consumption=80, fulfilledConsumption=80
        )
        data["services"]["electricity"]["import"] = 0
        result = city_growth_check.check(data, mode="unlimited")
        self.assertTrue(result["health_ok"])
        self.assertIn("UTILITY_ELECTRICITY_EXPAND_SOON", {item["code"] for item in result["priorities"]})

        data["services"]["electricity"].update(consumption=95, fulfilledConsumption=95)
        result = city_growth_check.check(data, mode="unlimited")
        self.assertFalse(result["health_ok"])
        self.assertIn("UTILITY_ELECTRICITY_CRITICAL", {item["code"] for item in result["priorities"]})

    def test_source_fully_supplied_by_external_power_reports_reliance(self):
        for production in (0, 40):
            with self.subTest(production=production):
                data = build_healthy_snapshot()
                data["city_overview"]["money"] = 200000
                electricity = data["services"]["electricity"]
                electricity.update(production=production, consumption=80, fulfilledConsumption=80, export=0)
                electricity["import"] = 80 - production
                result = city_growth_check.check(data, mode="finite")
                priorities = {item["code"]: item for item in result["priorities"]}
                self.assertTrue(result["health_ok"])
                self.assertEqual(priorities["UTILITY_ELECTRICITY_IMPORT_RELIANCE"]["priority"], "P1")
                self.assertNotIn("UTILITY_ELECTRICITY_CRITICAL", priorities)
                self.assertIsNone(result["summary"]["utilities"]["electricity"]["load_pct"])
                self.assertNotIn("zone_residential_small", result["allowed_actions"])

    def test_source_external_power_does_not_excuse_shortage_or_missing_evidence(self):
        for overrides in (
            {"fulfilledConsumption": 40},
            {"fulfilledConsumption": None},
            {"production": None},
            {"import": None},
            {"export": None},
            {"export": 80},
            {"consumption": 0, "fulfilledConsumption": 0},
        ):
            with self.subTest(overrides=overrides):
                data = build_healthy_snapshot()
                electricity = data["services"]["electricity"]
                electricity.update(production=0, consumption=80, fulfilledConsumption=80, export=0)
                electricity["import"] = 80
                electricity.update(overrides)
                result = city_growth_check.check(data, mode="unlimited")
                codes = {item["code"] for item in result["priorities"]}
                self.assertFalse(result["health_ok"])
                self.assertIn("UTILITY_ELECTRICITY_CRITICAL", codes)
                self.assertNotIn("UTILITY_ELECTRICITY_IMPORT_RELIANCE", codes)

    def test_source_missing_fulfillment_does_not_imply_zero_delivery(self):
        data = build_healthy_snapshot()
        data["services"]["electricity"].pop("fulfilledConsumption")
        result = city_growth_check.check(data, mode="unlimited")
        self.assertNotIn("UTILITY_ELECTRICITY_CRITICAL", {item["code"] for item in result["priorities"]})

    def test_no_installed_lifelines_still_blocks_empty_city_growth(self):
        data = {
            "city": {"population": 0},
            "utilities": {
                name: {"capacity": 0, "consumption": 0}
                for name in ("electricity", "water", "sewage")
            },
        }
        result = city_growth_check.check(data, mode="unlimited")
        self.assertFalse(result["health_ok"])
        self.assertEqual(
            {item["code"] for item in result["priorities"] if item["priority"] == "P0"},
            {"UTILITY_ELECTRICITY_CRITICAL", "UTILITY_WATER_CRITICAL", "UTILITY_SEWAGE_CRITICAL"},
        )
