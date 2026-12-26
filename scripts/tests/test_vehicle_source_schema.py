"""Full snapshot coverage with and without an observable stopped vehicle count."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from healthy_fixture import load_base_sample
import validate_snapshot_schema as schema


class VehicleSourceSchemaTests(unittest.TestCase):
    def test_stopped_count_unavailable_preserves_coverage_and_raw_evidence(self):
        for value in (None, True, -1, "12"):
            with self.subTest(value=value):
                data = load_base_sample()
                data["vehicles"]["stoppedVehicles"] = value
                result = schema.validate(data, scope="full")
                self.assertTrue(result["full_city_coverage"], result["errors"])
                self.assertTrue(any("vehicles.stoppedVehicles unavailable" in warning
                                    for warning in result["warnings"]))
                self.assertIs(data["vehicles"]["stoppedVehicles"], value)

        data = load_base_sample()
        del data["vehicles"]["stoppedVehicles"]
        result = schema.validate(data, scope="full")
        self.assertTrue(result["full_city_coverage"], result["errors"])
        self.assertTrue(any("vehicles.stoppedVehicles unavailable" in warning
                            for warning in result["warnings"]))
        self.assertNotIn("stoppedVehicles", data["vehicles"])

    def test_observed_zero_remains_available(self):
        data = load_base_sample()
        data["vehicles"]["stoppedVehicles"] = 0
        result = schema.validate(data, scope="full")
        self.assertTrue(result["full_city_coverage"], result["errors"])
        self.assertFalse(any("vehicles.stoppedVehicles unavailable" in warning
                             for warning in result["warnings"]))

    def test_other_vehicle_evidence_is_still_required(self):
        for field in ("drivingVehicles", "byType", "deadlocks"):
            with self.subTest(field=field):
                data = load_base_sample()
                del data["vehicles"][field]
                result = schema.validate(data, scope="full")
                self.assertFalse(result["full_city_coverage"])
                self.assertIn(f"vehicles missing field {field}", result["errors"])

        data = load_base_sample()
        del data["vehicles"]
        result = schema.validate(data, scope="full")
        self.assertFalse(result["full_city_coverage"])
        self.assertIn("vehicles", result["missing_blocks"])


if __name__ == "__main__":
    unittest.main()
