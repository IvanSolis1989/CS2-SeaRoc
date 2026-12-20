"""Regression coverage for lifeline evidence in source-aligned snapshots."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from healthy_fixture import build_healthy_snapshot, load_base_sample
import run_audit
import validate_snapshot_schema as schema


# GetServices emits every field in all three objects in one response.
LIFELINE_FIELDS = {
    "electricity": ("production", "consumption", "fulfilledConsumption", "batteryCharge",
                    "batteryCapacity", "import", "export"),
    "water": ("freshCapacity", "freshConsumption", "sewageCapacity", "sewageConsumption",
              "freshImport", "freshExport", "sewageExport"),
    "garbage": ("accumulationRate",),
}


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
