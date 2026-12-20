"""Keep snapshot occupancy separate from daily line demand and capacity."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).with_name("fixtures") / "source_aligned_sample.json"
sys.path.insert(0, str(SCRIPTS))

import audit_multimodal_transit


class TransitOccupancyTests(unittest.TestCase):
    def test_full_and_traffic_read_only_instantaneous_load_from_source(self):
        sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
        transit = sample["transit_lines"]
        bus = transit["lines"][1]
        transit["lines"].extend([
            dict(bus, entity={"index": 23, "version": 1}, passengersOnBoard=0, usage=0),
            dict(bus, entity={"index": 24, "version": 1}, passengersOnBoard=7, usage=None),
            dict(bus, entity={"index": 25, "version": 1}, passengersOnBoard=42, usage=0.5, isCargo=True),
        ])
        transit["totalMatches"] = transit["returned"] = len(transit["lines"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshot = root / "synthetic-transit.json"
            snapshot.write_text(json.dumps(sample), encoding="utf-8")
            for profile in ("traffic", "full"):
                with self.subTest(profile=profile):
                    out = root / profile
                    result = subprocess.run([
                        sys.executable, "-B", str(SCRIPTS / "run_audit.py"), "--profile", profile,
                        "--input", str(snapshot), "--save-id", "synthetic-transit", "--run-id", profile,
                        "--revision", "1", "--synthetic", "true", "--state-profile", str(out / "mode.json"),
                        "--timeseries", str(out / "timeseries.jsonl"), "--out", str(out / "summary.json"),
                        "--out-dir", str(out / "details"),
                    ], capture_output=True, text=True)
                    detail = out / "details" / "audit_multimodal_transit.json"
                    self.assertTrue(detail.exists(), result.stderr or result.stdout)
                    audit = json.loads(detail.read_text(encoding="utf-8"))
                    self.assertTrue(audit["ok"])
                    blind = {item["metric"]: item["status"] for item in audit["observability"]}
                    self.assertEqual(blind["transit_daily_riders_capacity"], "UNOBSERVABLE_MANUAL_CHECK")
                    lines = {line["id"]: line for line in audit["lines"]}
                    for key, on_board, load_pct in (("20:3", 920, 92.0), ("21:1", 22, 18.0),
                                                    ("23:1", 0, 0.0), ("24:1", 7, None)):
                        line = lines[f"line:{key}"]
                        self.assertEqual(line["passengers_on_board"], on_board)
                        self.assertEqual(line["utilization_pct"], load_pct)
                    cargo = lines["line:25:1"]
                    self.assertEqual(cargo["cargo_on_board"], 42)
                    self.assertNotIn("passengers_on_board", cargo)
                    for line in lines.values():
                        self.assertEqual(line["utilization_basis"], "instantaneous")
                        self.assertIsNone(line["riders"])
                        self.assertIsNone(line["capacity"])
                        self.assertIsNone(line.get("suggested_extra_vehicles"))
                    line_issues = {issue["entities"]["line_id"]: issue for issue in audit["issues"]
                                   if issue["code"].startswith("LINE_")}
                    self.assertEqual(line_issues["line:20:3"]["code"], "LINE_HIGH_LOAD")
                    self.assertEqual(line_issues["line:21:1"]["code"], "LINE_LOW_UTILIZATION")
                    self.assertNotIn("line:24:1", line_issues)
                    for issue in line_issues.values():
                        self.assertIn("瞬时", issue["detail"])
                        self.assertIn("复核", issue["fix"])

    def test_older_normalized_snapshot_still_reports_on_board_load(self):
        audit = audit_multimodal_transit.audit({"_source_aligned": True, "lines": [{
            "id": "B1", "type": "bus", "vehicles": 2, "utilization": 0.2, "passengers": 16,
        }]})
        line = audit["lines"][0]
        self.assertEqual(line["passengers_on_board"], 16)
        self.assertEqual(line["utilization_pct"], 20.0)
        self.assertIsNone(line["riders"])
        self.assertIsNone(line["capacity"])

    def test_legacy_daily_inputs_keep_capacity_and_vehicle_calculation(self):
        audit = audit_multimodal_transit.audit({"lines": [{
            "id": "M1", "type": "metro", "vehicles": 4,
            "daily_riders": 960, "daily_capacity": 1000, "capacity_per_vehicle": 50, "trips_per_day": 5,
        }]})
        line = audit["lines"][0]
        self.assertEqual(line["riders"], 960)
        self.assertEqual(line["capacity"], 1000)
        self.assertEqual(line["utilization_pct"], 96.0)
        self.assertEqual(line["suggested_extra_vehicles"], 1)
