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
        data["traffic"].update(roadsInArea=0, roadsWithTraffic=0, worstRoads=[])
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

            data["road_graph"]["roads"].pop(0)
            data["road_graph"]["roadsMatched"] -= 1
            partial = run_audit.run(data=data, manual_confirmed_metrics=manual, **kwargs)
            self.assertEqual(partial["coverage_status"], "COVERAGE_INCOMPLETE")
            self.assertFalse(partial["build_allowed"])


if __name__ == "__main__":
    unittest.main()
