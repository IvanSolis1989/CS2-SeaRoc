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
    def test_a_line_that_never_carried_anyone_is_reported_with_the_likely_cause(self):
        hour = audit_multimodal_transit.FRAMES_PER_MONTH / 24
        line = {"type": "metro", "number": 3, "name": "3 号线", "stopList": [
            {"isStop": True, "position": {"x": x, "z": 0}} for x in (0, 2000)]}

        def run(houses=(0, 2000), readings=3, hours=12, most=0, **changed):
            rows = [{"kind": "residential", "position": {"x": x + i, "z": 390}} for x in houses for i in range(5)]
            snapshot = {"state": {"simulation": {"frameIndex": 1000 + hours * hour}}, "transit_lines": {"lines": [{**line, **changed}]},
                        "buildings": {"buildings": rows, "returned": len(rows), "totalMatches": len(rows)}}
            seen = {"vehicles": 6, "on_board": 0, "since": 1000, "readings": readings, "max_on_board": most, "max_vehicles": 6}
            found = audit_multimodal_transit.empty_lines(snapshot, {"metro 3 3 号线": seen})
            crowd = [{"id": n, "name": f"L{n}", "type": "bus", "daily_riders": 1, "daily_capacity": 100} for n in range(60)]
            report = audit_multimodal_transit.audit({"lines": crowd}, empty_lines=found)
            self.assertTrue(report["health_ok"])
            shown = [i["code"] for i in report["issues"]]
            self.assertEqual(len(shown), 40)  # 客流偏低的线很多，清单装满了
            self.assertEqual(shown.count("LINE_NO_PASSENGERS"), len(found))
            return [(i["entities"]["cause"], i["fix"][:4]) for i in found]

        self.assertEqual(run(), [("SUSPECTED_FAULT", "疑似故障")])
        self.assertEqual(run(houses=(0,)), [("NO_SOURCE", "没客源，")])  # 只有一头有人，没有去处
        self.assertEqual(run(stopList=[{"isStop": True}])[0][0], "UNKNOWN")
        for quiet in ({"readings": 2}, {"hours": 11}, {"most": 3}):
            with self.subTest(quiet):
                self.assertEqual(run(**quiet), [])

    def test_running_lines_with_no_vehicle_are_one_reminder_per_type(self):
        hour = audit_multimodal_transit.FRAMES_PER_MONTH / 24

        def line(number, vehicles, usage=0.5, **extra):
            return {"type": "bus", "number": number, "name": f"{number} 线", "stops": 3, "vehicles": vehicles, "usage": usage,
                    "active": True, **extra}

        lines = [line(1, 0), line(2, 20, 0.1), line(3, 30, 0.9), line(4, 0, active=False), line(5, 0, isCargo=True)]

        def run(depots=2, prefab="BusDepot01", load=None, changed=lines):
            rows = [{"prefab": prefab} for _ in range(depots)]
            snapshot = {"state": {"simulation": {"frameIndex": 100 * hour}}, "transit_lines": {"lines": changed},
                        "buildings": {"buildings": rows, "returned": depots, "totalMatches": depots}}
            idle = audit_multimodal_transit.lines_without_vehicles(snapshot, load or {})
            if idle:  # 没车的线不再报没客
                self.assertEqual(audit_multimodal_transit.empty_lines(snapshot, {"bus 1 1 线": {
                    "vehicles": 0, "since": 0, "readings": 9, "max_on_board": 0, "max_vehicles": 0}}), [])
            crowd = [{"id": n, "name": f"L{n}", "type": "bus", "daily_riders": 1, "daily_capacity": 100} for n in range(60)]
            report = audit_multimodal_transit.audit({"lines": crowd}, idle_lines=idle)
            self.assertTrue(report["health_ok"])
            if idle:
                self.assertEqual(report["issues"][0]["code"], "LINE_NO_VEHICLES")
                self.assertEqual(len(report["summary"]["lines_without_vehicles"]), len(idle))
                self.assertEqual(idle[0]["entities"]["lines"], ["1 线"])
            return [(i["entities"]["full"], i["detail"] + i["fix"]) for i in idle]

        def check(result, full, *words):
            self.assertEqual([f for f, _ in result], [full])
            for word in words:
                self.assertIn(word, result[0][1])

        check(run(), True, "按基础容量估共 50 辆", "已满", "2 线（20 辆，载客率 10%）、3 线", "若是刚开的线")
        check(run(depots=3), False, "还空 25 个车位")
        check(run(depots=1), None, "应是装过扩建件")
        check(run(depots=0), None, "没有公交车库")
        check(run(prefab="CompactBusDepot01"), None, "容量认不出")
        seen = {"vehicles": 0, "on_board": 0, "readings": 2, "max_on_board": 0, "max_vehicles": 0}
        self.assertEqual(run(load={"bus 1 1 线": {**seen, "since": 99 * hour}}), [])  # 刚开
        old = run(load={"bus 1 1 线": {**seen, "since": 90 * hour}})
        self.assertNotIn("若是刚开的线", old[0][1])
        for quiet in ([line(1, 2)], [line(1, 0, active=False)], [line(1, 0, isCargo=True)], [line(1, 0, stops=1)],
                      [{"type": "bus", "name": "1 线", "stops": 3}]):
            with self.subTest(quiet):
                self.assertEqual(run(changed=quiet), [])

    def test_full_and_traffic_read_only_instantaneous_load_from_source(self):
        sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
        transit = sample["transit_lines"]
        bus = transit["lines"][1]
        transit["lines"].extend([
            dict(bus, entity={"index": 23, "version": 1}, passengersOnBoard=0, usage=0),
            dict(bus, entity={"index": 24, "version": 1}, passengersOnBoard=7, usage=None),
            dict(bus, entity={"index": 25, "version": 1}, passengersOnBoard=42, usage=0.98, isCargo=True),
            dict(bus, entity={"index": 26, "version": 1}, passengersOnBoard=0, usage=0, vehicles=0, active=False),
        ])
        transit["totalMatches"] = transit["returned"] = len(transit["lines"])
        stops = sample["transit_stops"]
        train = stops["stops"][2]
        stops["stops"].extend([
            dict(train, entity={"index": 31, "version": 1}, position={"x": 2000, "z": 2000},
                 cargo=True, passenger=False),
            dict(train, entity={"index": 32, "version": 1}, position={"x": 3000, "z": 3000},
                 cargo=True, passenger=True),
        ])
        stops["totalMatches"] = stops["returned"] = len(stops["stops"])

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
                    self.assertEqual(cargo["utilization_pct"], 98.0)
                    self.assertNotIn("passengers_on_board", cargo)
                    inactive = lines["line:26:1"]
                    self.assertFalse(inactive["active"])
                    self.assertEqual(inactive["passengers_on_board"], 0)
                    self.assertEqual(inactive["utilization_pct"], 0.0)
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
                    self.assertNotIn("line:25:1", line_issues)
                    self.assertNotIn("line:26:1", line_issues)
                    feeder_gaps = {issue["entities"]["stop_id"] for issue in audit["issues"]
                                   if issue["code"] == "RAIL_STOP_FEEDER_GAP"}
                    self.assertNotIn("stop:31:1", feeder_gaps)
                    self.assertIn("stop:32:1", feeder_gaps)
                    self.assertEqual(audit["summary"]["freight_residential_check_status"],
                                     "UNOBSERVABLE_MANUAL_CHECK")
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

    def test_vehicle_estimate_reaches_target_using_daily_utilization(self):
        audit = audit_multimodal_transit.audit({"lines": [{
            "id": "B1", "vehicles": 1, "daily_riders": 270, "capacity_per_vehicle": 10,
            "trips_per_day": 10, "utilization": 0.5,
        }]})
        line = audit["lines"][0]
        self.assertEqual(line["capacity"], 100)
        self.assertEqual(line["utilization_pct"], 270.0)
        self.assertEqual(line["suggested_extra_vehicles"], 3)
        self.assertLessEqual(270 / (100 + 3 * 100), 0.85)
        self.assertGreater(270 / (100 + 2 * 100), 0.85)

    def test_incomplete_daily_inputs_keep_load_review_without_vehicle_estimate(self):
        inputs = (
            ({"daily_riders": 270, "daily_capacity": 100, "capacity_per_vehicle": 10}, 100),
            ({"daily_riders": 270, "capacity_per_vehicle": 10, "trips_per_day": 0}, None),
            ({"daily_riders": 270}, None),
            ({"passengers": 270, "daily_capacity": 100, "capacity_per_vehicle": 10, "trips_per_day": 10}, 100),
        )
        for fields, expected_capacity in inputs:
            with self.subTest(fields=fields):
                audit = audit_multimodal_transit.audit({"lines": [{
                    "id": "B1", "vehicles": 1, "utilization": 0.95, **fields,
                }]})
                line = audit["lines"][0]
                self.assertEqual(line["capacity"], expected_capacity)
                self.assertIsNone(line["suggested_extra_vehicles"])
                issue = next(issue for issue in audit["issues"] if issue["code"] == "LINE_HIGH_LOAD")
                self.assertIn("复核", issue["fix"])
                self.assertNotIn("加车", issue["fix"])

    def test_legacy_passenger_access_excludes_cargo_and_inactive_stops(self):
        audit = audit_multimodal_transit.audit({
            "stops": [
                {"id": "legacy-rail", "type": "train", "x": 0, "z": 0},
                {"id": "closed-bus", "type": "bus", "x": 5, "z": 0, "active": False},
                {"id": "cargo-rail", "type": "train", "x": 0, "z": 0, "cargo": True},
                {"id": "public-bus", "type": "bus", "x": 250, "z": 0},
            ],
            "transfers": [
                {"from": "cargo-rail", "to": "public-bus", "walk_m": 250},
                {"from": "closed-bus", "to": "public-bus", "walk_m": 245},
                {"from": "legacy-rail", "to": "public-bus", "walk_m": 250},
            ],
        })
        gaps = [issue["entities"] for issue in audit["issues"] if issue["code"] == "RAIL_STOP_FEEDER_GAP"]
        self.assertEqual(gaps, [{"stop_id": "legacy-rail", "nearest_feeder_m": 250.0}])
        too_far = [issue["entities"]["from"] for issue in audit["issues"]
                   if issue["code"] == "TRANSFER_WALK_TOO_LONG"]
        self.assertEqual(too_far, ["legacy-rail"])

    def test_observed_freight_route_allows_scoped_zero_conflicts(self):
        data = {
            "zones": [{"kind": "residential", "polygon": [[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]}],
            "industrial_flows": [{"path": [[0, 200], [100, 200]], "vehicles_per_day": 60}],
        }
        summary = audit_multimodal_transit.audit(data)["summary"]
        self.assertEqual(summary["freight_residential_conflicts"], 0)
        self.assertEqual(summary["freight_residential_checked_routes"], 1)
        self.assertEqual(summary["freight_residential_check_status"], "OBSERVED")

        data["industrial_flows"].append({"from": [0, 300], "to": [100, 300], "vehicles_per_day": 70})
        summary = audit_multimodal_transit.audit(data)["summary"]
        self.assertEqual(summary["freight_residential_conflicts"], 0)
        self.assertEqual(summary["freight_residential_checked_routes"], 1)
        self.assertEqual(summary["freight_residential_unverified_routes"], 1)
        self.assertEqual(summary["freight_residential_check_status"], "UNOBSERVABLE_MANUAL_CHECK")

    def test_unreadable_geometry_cannot_count_as_observed(self):
        zone = {"kind": "residential", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]]}
        path = {"vehicles_per_day": 50, "path": [[-20, -20], [20, -20]]}
        for extra in (
            {"industrial_flows": [path, None]},
            {"industrial_flows": path},
            {"industrial_flows": [dict(path, path=[[-20, 5], None, [20, 5]])]},
            {"industrial_flows": [dict(path, path=42)]},
            {"industrial_flows": [dict(path, path=[["x", 0], [20, -20]])]},
            {"industrial_flows": [dict(path, path=[[float("inf"), 0], [20, -20]])]},
            {"edges": [{"freight_flow": 50, "start": ["x", 0], "end": [20, -20]}]},
            {"edges": [{"freight_flow": 50, "curve": [[-20, -20], None, [20, -20]]}]},
            {"zones": [zone, dict(zone, polygon=[[0, 0], [10, 0], None, [0, 10]])]},
            {"zones": [dict(zone, polygon=[[0, 0], [10, 0], [20, 0]])]},
            {"zones": [dict(zone, polygon=[[0, 0], [10, 10], [0, 10], [10, 0], [12, 4]])]},
        ):
            with self.subTest(extra=extra):
                summary = audit_multimodal_transit.audit({
                    "zones": [zone], "industrial_flows": [path], **extra,
                })["summary"]
                self.assertEqual(summary["freight_residential_check_status"], "UNOBSERVABLE_MANUAL_CHECK")
                self.assertEqual(summary["freight_residential_unverified_routes"], 1)
                self.assertEqual(summary["freight_residential_conflicts"], 0)
