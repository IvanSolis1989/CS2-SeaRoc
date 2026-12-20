"""Regressions for full-city coverage of the vendor's traffic road query."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from healthy_fixture import build_healthy_snapshot, load_base_sample
import run_audit
import validate_snapshot_schema as schema


class FullRoadCoverageTests(unittest.TestCase):
    def assert_road_coverage_blocked(self, data):
        result = schema.validate(data, scope="full")
        self.assertFalse(result["full_city_coverage"])
        self.assertEqual(result["coverage_status"], "COVERAGE_INCOMPLETE")
        self.assertTrue(any(issue.get("block") == "road_graph"
                            for issue in result["coverage"]["issues"]), result["errors"])

    def test_source_fixture_and_zero_traffic_roads(self):
        data = load_base_sample()
        self.assertTrue(schema.validate(data, scope="full")["full_city_coverage"])

        data["roads"].update(roads=[], returned=0, totalMatches=0)
        data["road_graph"].update(roads=[], junctions=[], roadsMatched=0)
        data["traffic"].update(roadsInArea=0, roadsWithTraffic=0, cityRoadsAveraged=0, worstRoads=[])
        self.assertTrue(schema.validate(data, scope="full")["full_city_coverage"])

    def test_graph_count_can_match_local_query_and_still_miss_city_roads(self):
        data = load_base_sample()
        data["road_graph"]["roads"].pop()
        data["road_graph"]["roadsMatched"] -= 1
        self.assert_road_coverage_blocked(data)

        for scope in ("area", "sample"):
            with self.subTest(scope=scope):
                data["coverage"]["scope"] = scope
                result = schema.validate(data, scope=scope)
                self.assertTrue(result["schema_ok"])
                self.assertTrue(result["diagnostic_only"])
                self.assertFalse(result["full_city_coverage"])
                self.assertFalse(any(issue.get("block") == "road_graph"
                                     for issue in result["coverage"]["issues"]))

    def test_traffic_total_requires_unrestricted_area_and_an_integer_count(self):
        for field, value in (("area", {"x": 0, "z": 0, "radius": 600}),
                             ("area", None), ("roadsInArea", None), ("roadsInArea", True)):
            with self.subTest(field=field, value=value):
                data = load_base_sample()
                traffic = data["traffic"]
                if value is None:
                    del traffic[field]
                else:
                    traffic[field] = value
                self.assert_road_coverage_blocked(data)

    def test_graph_requires_distinct_entities_and_counts_only_traffic_roads(self):
        data = load_base_sample()
        graph = data["road_graph"]
        original = copy.deepcopy(graph["roads"][-1])
        graph["roads"][-1]["road"] = graph["roads"][0]["road"]
        self.assert_road_coverage_blocked(data)

        graph["roads"][-1] = original
        non_road = dict(original, road={"index": 9000, "version": 1}, prefab="Train Track",
                        flowPercent=None, volume=None)
        graph["roads"][-1] = non_road
        self.assert_road_coverage_blocked(data)

        graph["roads"].append(original)
        graph["roadsMatched"] += 1
        self.assertTrue(schema.validate(data, scope="full")["full_city_coverage"])

        graph["roads"][-1]["volume"] = None
        self.assert_road_coverage_blocked(data)

    def test_full_audit_cannot_resume_with_a_self_consistent_partial_graph(self):
        identity = {"save_id": "road-coverage", "run_id": "road-coverage-test",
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
            self.assertTrue(normal["build_allowed"], normal["build_blockers"])
            mode = normal["steps"]["mode"]
            self.assertIsNone(mode["unlock_all"])
            self.assertEqual(mode["unlock_all_status"], "UNOBSERVABLE_MANUAL_CHECK")
            self.assertTrue(mode["unlock_all_manual_check_hint"])
            details = json.loads((root / "audit" / "audit_mode.json").read_text(encoding="utf-8"))
            self.assertIsNone(details["unlock_all"])
            self.assertEqual(details["unlock_all_status"], mode["unlock_all_status"])

            data["road_graph"]["roads"].pop(0)
            data["road_graph"]["roadsMatched"] -= 1
            partial = run_audit.run(data=data, manual_confirmed_metrics=manual, **kwargs)
            self.assertEqual(partial["coverage_status"], "COVERAGE_INCOMPLETE")
            self.assertFalse(partial["build_allowed"])

    def test_only_complete_empty_network_has_no_existing_curves_to_review(self):
        data = load_base_sample()
        original = copy.deepcopy(data["road_graph"])
        data["roads"].update(roads=[], returned=0, totalMatches=0)
        data["road_graph"].update(roads=[], junctions=[], roadsMatched=0)
        data["traffic"].update(roadsInArea=0, roadsWithTraffic=0, cityRoadsAveraged=0, worstRoads=[])
        non_road = dict(original["roads"][0], prefab="Train Track", flowPercent=None, volume=None)
        track = copy.deepcopy(data)
        track["road_graph"].update(roads=[non_road], roadsMatched=1)
        partial = copy.deepcopy(data)
        partial["traffic"]["roadsInArea"] = 1
        contradictory = copy.deepcopy(data)
        contradictory["traffic"]["cityRoadsAveraged"] = 1
        flagged = copy.deepcopy(data)
        flagged["road_graph"]["manual_review_required"] = True
        explicit_geometry = copy.deepcopy(data)
        explicit_geometry["road_graph"]["geometry_status"] = "UNOBSERVABLE_MANUAL_CHECK"

        identity = {"save_id": "road-coverage", "run_id": "geometry", "synthetic": False, "revision": 1}
        cases = (("complete empty", data, "full", "OK", "NOT_APPLICABLE"),
                 ("non-road curve", track, "full", "OK", "UNOBSERVABLE_MANUAL_CHECK"),
                 ("partial graph", partial, "full", "COVERAGE_INCOMPLETE", "UNOBSERVABLE_MANUAL_CHECK"),
                 ("contradictory traffic", contradictory, "full", "OK", "UNOBSERVABLE_MANUAL_CHECK"),
                 ("explicit review", flagged, "full", "OK", "UNOBSERVABLE_MANUAL_CHECK"),
                 ("explicit geometry", explicit_geometry, "full", "OK", "UNOBSERVABLE_MANUAL_CHECK"),
                 ("diagnostic", data, "probe", "OK", "UNOBSERVABLE_MANUAL_CHECK"))
        for label, snapshot, suite, coverage, status in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                result = run_audit.run(data=dict(snapshot, **identity), suite=suite, mode_arg="unlimited",
                                       state_profile=root / "profile.json", timeseries=root / "empty.jsonl",
                                       out_dir=root / "audit", **identity)
                geometry = next(item for item in result["observability"]
                                if item["metric"] == "road_centerline_geometry")
                self.assertEqual(geometry["status"], status, result["steps"])
                self.assertEqual(result["coverage_status"], coverage)
                needs_review = status == "UNOBSERVABLE_MANUAL_CHECK"
                self.assertEqual(result["geometry_manual_review_required"], needs_review)
                self.assertEqual("road_centerline_geometry" in result["runtime_blind_metrics"], needs_review)
                if not needs_review:
                    self.assertEqual(result["steps"]["forecast"]["status"], "NO_DATA")
                    self.assertFalse(result["build_allowed"])

    def test_live_full_cli_cannot_supply_missing_snapshot_identity(self):
        identity = {"save_id": "road-coverage", "run_id": "live-capture", "synthetic": False, "revision": 1}
        data = dict(build_healthy_snapshot(), **identity)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "snapshot.json"
            summary = root / "summary.json"
            out_dir = root / "audit"
            args = ["--input", str(source), "--out", str(summary), "--out-dir", str(out_dir),
                    "--mode", "finite", "--state-profile", str(root / "profile.json"),
                    "--timeseries", str(root / "empty.jsonl"), "--save-id", identity["save_id"],
                    "--run-id", identity["run_id"], "--synthetic", "false", "--revision", "1"]
            for key in identity:
                with self.subTest(missing=key):
                    snapshot = dict(data)
                    del snapshot[key]
                    source.write_text(json.dumps(snapshot), encoding="utf-8")
                    self.assertEqual(run_audit.main(args), 1)
                    result = json.loads(summary.read_text(encoding="utf-8"))
                    self.assertEqual(result["status"], "IDENTITY_REQUIRED")
                    self.assertIn(f"MISSING_{key.upper()}", result["identity_errors"])
                    self.assertFalse(result["build_allowed"])
                    self.assertFalse(out_dir.exists())

            for key, value, code in (("synthetic", "false", "INVALID_SYNTHETIC"),
                                     ("revision", 0, "INVALID_REVISION"),
                                     ("save_id", {}, "INVALID_SAVE_ID"),
                                     ("run_id", "older-capture", "RUN_ID_MISMATCH")):
                with self.subTest(invalid=key):
                    source.write_text(json.dumps(dict(data, **{key: value})), encoding="utf-8")
                    self.assertEqual(run_audit.main(args), 1)
                    result = json.loads(summary.read_text(encoding="utf-8"))
                    self.assertEqual(result["status"], "IDENTITY_MISMATCH")
                    self.assertIn(code, result["identity_errors"])
                    self.assertFalse(result["build_allowed"])
                    self.assertFalse(out_dir.exists())

            source.write_text(json.dumps(data), encoding="utf-8")
            run_audit.main(args)
            result = json.loads(summary.read_text(encoding="utf-8"))
            self.assertTrue(result["identity_ok"], result["identity_errors"])
            self.assertTrue(result["steps"]["schema"]["ok"])

    def test_diagnostic_and_synthetic_compatibility_with_older_unbound_inputs(self):
        data = load_base_sample()
        cases = (("probe", False, data, "source_aligned"),
                 ("full", True, data, "source_aligned"),
                 ("full", False, {"city": {"name": "Legacy"}, "roads": []}, "legacy"))
        for suite, synthetic, snapshot, schema_kind in cases:
            with self.subTest(suite=suite, synthetic=synthetic, schema_kind=schema_kind), \
                    tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                result = run_audit.run(data=snapshot, suite=suite, mode_arg="unlimited",
                                       state_profile=root / "profile.json", timeseries=root / "empty.jsonl",
                                       out_dir=root / "audit", save_id="road-coverage", run_id="older-setup",
                                       synthetic=synthetic, revision="1")
                self.assertTrue(result["identity_ok"], result["identity_errors"])
                self.assertEqual(result["steps"]["schema"]["schema_kind"], schema_kind)

    def test_probe_retains_explicit_false_unlock_from_confirmed_profile(self):
        data = load_base_sample()
        identity = {"save_id": "road-coverage", "run_id": "confirm-unlock", "synthetic": True, "revision": 1}
        data.update(identity)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / "profile.json"
            confirmation = run_audit.detect_game_mode.detect(data, confirm="finite", unlock_all=False,
                                                            profile_path=profile, save=True, **identity)
            self.assertIs(confirmation["unlock_all"], False)
            result = run_audit.run(data=data, suite="probe", state_profile=profile,
                                   timeseries=root / "empty.jsonl", out_dir=root / "audit", **identity)
            mode = result["steps"]["mode"]
            self.assertEqual(mode["economy_mode"], "finite")
            self.assertIs(mode["unlock_all"], False)
            self.assertNotIn("unlock_all_manual_check_hint", mode)


if __name__ == "__main__":
    unittest.main()
