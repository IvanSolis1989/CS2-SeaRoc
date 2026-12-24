"""Regression coverage for lifeline evidence in source-aligned snapshots."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import audit_city_systems
import record_metrics
from healthy_fixture import build_healthy_snapshot, load_base_sample
import run_audit
import source_contract as sc
import validate_snapshot_schema as schema


# GetServices emits every field in all three objects in one response.
LIFELINE_FIELDS = {
    "electricity": ("production", "consumption", "fulfilledConsumption", "batteryCharge",
                    "batteryCapacity", "import", "export"),
    "water": ("freshCapacity", "freshConsumption", "sewageCapacity", "sewageConsumption",
              "freshImport", "freshExport", "sewageExport"),
    "garbage": ("accumulationRate",),
}


class DestroyedSupplyTests(unittest.TestCase):
    @staticmethod
    def wrecked(*, capacity=80_000):
        """旧桥：只有图标指出泵站已毁，读不到它占多少能力（图标行的形状取自实机快照）。"""
        data = build_healthy_snapshot()
        data["services"]["water"]["freshCapacity"] = capacity
        data["notifications"]["notifications"].append(
            {"type": "Water Destroyed", "priority": 250, "location": {"x": -153.0, "y": 327.7, "z": 317.5},
             "target": {"index": 61849, "version": 35, "prefab": "WaterPumpingStation01"}})
        return data

    def test_unreadable_loss_gives_no_water_margin(self):
        intact = record_metrics.metrics_of(build_healthy_snapshot())[0]
        self.assertIn("water_reserve_pct", intact)
        metrics, skipped = record_metrics.metrics_of(self.wrecked())
        self.assertNotIn("water_reserve_pct", metrics)
        self.assertIn("不可信", skipped["water_reserve_pct"])
        self.assertEqual(metrics["cash"], intact["cash"])
        view = sc.normalize_snapshot(self.wrecked())
        self.assertNotIn("water", view["utilities"])
        self.assertIn("sewage", view["utilities"])

    def test_a_shortage_already_visible_in_the_panel_total_is_still_reported(self):
        # 面板合计是上限：上限都不够用时保留读数，缺口照报。
        for capacity in (60_000, 0):
            with self.subTest(capacity=capacity):
                view = sc.normalize_snapshot(self.wrecked(capacity=capacity))
                self.assertEqual(view["utilities"]["water"]["capacity"], capacity)

    def test_a_tight_upper_bound_is_only_a_hint_and_a_short_one_stays_critical(self):
        use = build_healthy_snapshot()["services"]["water"]["freshConsumption"]
        # 上限偏紧（约 89%）判不出在役够不够；上限本身接不住（约 97%、0）照旧报严重项。两种都不登记余量。
        for capacity, short in ((int(use * 1.12), False), (int(use * 1.03), True), (0, True)):
            with self.subTest(capacity=capacity):
                data = self.wrecked(capacity=capacity)
                metrics, skipped = record_metrics.metrics_of(data)
                self.assertNotIn("water_reserve_pct", metrics)
                self.assertIn("不可信", skipped["water_reserve_pct"])
                result = audit_city_systems.audit(data, mode="unlimited", city_log=Path("no-city-log"))
                codes = [i["code"] for i in result["issues"] if i["severity"] == "critical"]
                self.assertEqual("UTILITY_WATER_CRITICAL" in codes, short, codes)

    def test_unreadable_loss_gives_no_power_margin(self):
        data = build_healthy_snapshot()
        data["notifications"]["notifications"].append(
            {"type": "Destroyed", "priority": 250, "location": {"x": 0, "y": 0, "z": 0},
             "target": {"index": 902, "version": 1, "prefab": "CoalPowerPlant01"}})
        result = audit_city_systems.audit(sc.normalize_snapshot(data), mode="unlimited",
                                          city_log=Path("no-city-log"))
        power = result["summary"]["electricity"]
        self.assertIsNone(power["capacity_mw"])
        self.assertIsNone(power["estimated_winter_reserve_pct"])
        self.assertIn("UTILITY_CAPACITY_UNTRUSTED", [a["code"] for a in result["advisories"]])

    def test_a_city_without_residents_is_still_in_its_first_phase(self):
        data = build_healthy_snapshot()
        data["notifications"]["notifications"].append(
            {"type": "Water Notification", "priority": 2, "location": {"x": 0, "y": 0, "z": 0},
             "target": {"index": 901, "version": 1, "prefab": "SmallCoalPowerPlant01"}})
        codes = lambda d: [f["code"] for f in sc.normalize_snapshot(d).get("bridge_findings") or []]
        self.assertIn("WATER_SERVICE_GAP", codes(data))
        data["city_overview"].update(population=0, populationWithMoveIn=0)
        self.assertNotIn("WATER_SERVICE_GAP", codes(data))


class LifelineSourceSchemaTests(unittest.TestCase):
    def assert_schema_rejects(self, data, error):
        result = schema.validate(data, scope="full")
        self.assertFalse(result["schema_ok"], result["errors"])
        self.assertFalse(result["coverage_complete"])
        self.assertIn(error, result["errors"])

    def test_requires_all_lifeline_service_objects(self):
        for service in LIFELINE_FIELDS:
            for value in (None, []):
                with self.subTest(service=service, value=value):
                    data = load_base_sample()
                    data["services"][service] = value
                    self.assert_schema_rejects(data, f"services.{service} must be object")
            with self.subTest(service=service, value="absent"):
                data = load_base_sample()
                del data["services"][service]
                self.assert_schema_rejects(data, f"services.{service} must be object")

    def test_validates_every_lifeline_field_and_preserves_zero_numbers(self):
        data = load_base_sample()
        for service, fields in LIFELINE_FIELDS.items():
            service_data = data["services"][service]
            for field in fields:
                with self.subTest(service=service, field=field, value="absent"):
                    del service_data[field]
                    self.assert_schema_rejects(data, f"services.{service} missing field {field}")
                for value in (None, False, "0", [], float("nan"), float("inf"), -float("inf"), 10**400):
                    with self.subTest(service=service, field=field, value=value):
                        service_data[field] = value
                        self.assert_schema_rejects(data, f"services.{service}.{field} must be finite number")
                service_data[field] = 0.0 if service == "garbage" else 0
        self.assertTrue(schema.validate(data, scope="full")["coverage_complete"])

    def test_area_sample_can_omit_endpoint_but_must_validate_its_shape_if_present(self):
        data = load_base_sample()
        data["coverage"] = {"scope": "area", "complete": True}
        services = data.pop("services")
        result = schema.validate(data, scope="area")
        self.assertTrue(result["schema_ok"], result["errors"])
        self.assertTrue(result["diagnostic_only"])
        self.assertFalse(result["coverage_complete"])

        data["services"] = {"electricity": services["electricity"]}
        result = schema.validate(data, scope="area")
        self.assertFalse(result["schema_ok"])
        self.assertIn("services.water must be object", result["errors"])
        self.assertIn("services.garbage must be object", result["errors"])

    def test_full_coverage_needs_ground_pollution_grid_even_if_all_cells_are_zero(self):
        data = load_base_sample()
        ground = data["gridmaps"]["groundPollution"]
        ground["values"] = [0] * len(ground["values"])
        self.assertTrue(schema.validate(data, scope="full")["coverage_complete"])

        data["gridmaps"] = {"landValue": data["gridmaps"]["landValue"]}
        result = schema.validate(data)
        self.assertFalse(result["ok"])
        self.assertFalse(result["coverage_complete"])
        self.assertTrue(any(issue["block"] == "gridmaps" and "groundPollution" in issue["detail"]
                            for issue in result["coverage"]["issues"]))

        for field, invalid in (("layer", "landValue"), ("textureSize", False), ("textureSize", 0),
                               ("worldMin", None), ("worldMax", ground["worldMin"]), ("cellSize", 0),
                               ("worldMax", ground["worldMax"] / 2),
                               ("values", {}), ("values", []),
                               ("values", [None, *ground["values"][1:]]),
                               ("values", [float("nan"), *ground["values"][1:]])):
            with self.subTest(field=field, value=type(invalid).__name__):
                data["gridmaps"]["groundPollution"] = dict(ground, **{field: invalid})
                result = schema.validate(data, scope="full")
                self.assertFalse(result["coverage_complete"])
                self.assertTrue(any(issue["block"] == "gridmaps" and "groundPollution" in issue["detail"]
                                    for issue in result["coverage"]["issues"]))

        del data["gridmaps"]["groundPollution"]
        for scope in ("area", "sample"):
            with self.subTest(scope=scope):
                data["coverage"]["scope"] = scope
                result = schema.validate(data, scope=scope)
                self.assertTrue(result["schema_ok"])
                self.assertTrue(result["diagnostic_only"])
                self.assertFalse(result["coverage_complete"])
                self.assertFalse(any(issue["block"] == "gridmaps" for issue in result["coverage"]["issues"]))

    def test_full_audit_rejects_unobserved_water_and_garbage(self):
        identity = {"save_id": "lifeline-schema", "run_id": "lifeline-schema-test",
                    "synthetic": True, "revision": 1}
        data = build_healthy_snapshot()
        data.update(identity)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            series = root / "timeseries.jsonl"
            series.write_text("".join(json.dumps(dict(identity, t=f"2027-0{month}", metrics={
                "cash": 100000, "power_reserve_pct": 40, "water_reserve_pct": 40,
                "garbage_load_pct": 30, "elementary_saturation_pct": 60,
            })) + "\n" for month in (1, 2, 3)), encoding="utf-8")
            kwargs = dict(suite="full", mode_arg="finite", state_profile=root / "profile.json",
                          timeseries=series, out_dir=root / "audit", **identity)
            initial = run_audit.run(data=data, **kwargs)
            manual = [item["metric"] for item in initial["observability"]
                      if item["status"] == "UNOBSERVABLE_MANUAL_CHECK"]
            normal = run_audit.run(data=data, manual_confirmed_metrics=manual, **kwargs)
            self.assertTrue(normal["coverage_complete"])
            self.assertTrue(normal["build_allowed"], normal["build_blockers"])

            del data["services"]["water"]
            del data["services"]["garbage"]
            incomplete = run_audit.run(data=data, manual_confirmed_metrics=manual, **kwargs)
            self.assertFalse(incomplete["coverage_complete"])
            self.assertEqual(incomplete["coverage_status"], "COVERAGE_INCOMPLETE")
            self.assertFalse(incomplete["build_allowed"])


if __name__ == "__main__":
    unittest.main()
