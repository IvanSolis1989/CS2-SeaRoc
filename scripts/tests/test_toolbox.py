#!/usr/bin/env python3
"""Unit/CLI smoke tests for the CS2-SeaRoc deterministic toolbox (stdlib unittest only)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parents[1]
SCRIPTS = REPO / "scripts"
FIXTURES = TESTS_DIR / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import audit_city_systems  # noqa: E402
import audit_multimodal_transit  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import check_service_coverage  # noqa: E402
import city_growth_check  # noqa: E402
import detect_game_mode  # noqa: E402
import find_buildable_zone  # noqa: E402
import render_planning_map  # noqa: E402

ALL_SCRIPTS = [
    "find_buildable_zone.py", "audit_road_hierarchy.py", "check_service_coverage.py",
    "city_growth_check.py", "detect_game_mode.py", "audit_multimodal_transit.py",
    "render_planning_map.py", "audit_city_systems.py", "kb_query.py",
]


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def run_cli(script: str, *args: str, stdin: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], input=stdin, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout, cwd=str(REPO))


class HelpAndCliContract(unittest.TestCase):
    def test_all_scripts_support_help(self) -> None:
        for s in ALL_SCRIPTS:
            cp = run_cli(s, "--help")
            self.assertEqual(cp.returncode, 0, f"{s} --help failed: {cp.stderr[:200]}")
            self.assertIn("usage", cp.stdout.lower())

    def test_json_compact_from_stdin_and_file(self) -> None:
        raw = (FIXTURES / "road_graph.json").read_text(encoding="utf-8")
        cp = run_cli("audit_road_hierarchy.py", "--save-id", "tb-save", "--synthetic", "true",
                     stdin=raw)
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        out = json.loads(cp.stdout)
        self.assertTrue(out["ok"])
        self.assertLess(len(cp.stdout), 40000, "输出过大，可能刷爆轻量模型上下文")
        self.assertNotIn("\n", cp.stdout.strip())


class BuildableZoneTests(unittest.TestCase):
    def test_filters_water_slope_pollution_and_returns_rectangles(self) -> None:
        res = find_buildable_zone.find_buildable(load_fixture("find_buildable.json"))
        self.assertTrue(res["ok"])
        self.assertLess(len(json.dumps(res, ensure_ascii=False)), 12000)
        self.assertGreaterEqual(res["summary"]["candidates_found"], 1)
        self.assertGreater(res["summary"]["rejected"]["water"], 0)
        self.assertGreater(res["summary"]["rejected"]["slope"], 0)
        self.assertGreater(res["summary"]["rejected"]["pollution_buffer"], 0)
        # top candidate must be far enough from pollution source (320,480) and inside grid
        src = (320.0, 480.0)
        import math
        for c in res["candidates"]:
            self.assertGreaterEqual(c["cols"], 8)
            self.assertGreaterEqual(c["rows"], 8)
            self.assertLessEqual(c["max_slope_pct"], 8.0 + 1e-6)
            # rectangle corners/center outside pollution radius 160
            cx, cz = c["centroid_m"]
            self.assertGreaterEqual(math.hypot(cx - src[0], cz - src[1]), 160.0)
        # CLI stdin works and respects --top-k
        cp = run_cli("find_buildable_zone.py", "--top-k", "1", "--min-side", "6",
                     "--save-id", "tb-save", "--synthetic", "true",
                     stdin=(FIXTURES / "find_buildable.json").read_text(encoding="utf-8"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        self.assertEqual(len(json.loads(cp.stdout)["candidates"]), 1)


class RoadHierarchyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.res = audit_road_hierarchy.audit(load_fixture("road_graph.json"))

    def test_required_violations_detected(self) -> None:
        codes = {i["code"] for i in self.res["issues"]}
        expected = {"ARTERIAL_INTERSECTION_SPACING_LOW", "LOCAL_DIRECTLY_CONNECTS_ARTERIAL",
                    "LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY", "DEAD_END_ROAD", "SHORT_LINK_SPILLBACK_RISK",
                    "SINGLE_POINT_OF_FAILURE_BRIDGE", "ARTICULATION_POINT_RISK", "THROUGH_TRAFFIC_SHORTCUT"}
        self.assertTrue(expected.issubset(codes), f"missing: {expected - codes}")
        bridge_ids = [i["entities"]["edge_id"] for i in self.res["issues"] if i["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"]
        self.assertIn("arterial_bridge", bridge_ids)
        self.assertIn("Z1", [i["entities"].get("isolated_zones") for i in self.res["issues"]
                             if i["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE" and i["entities"]["edge_id"] == "arterial_bridge"][0])
        spill = [i for i in self.res["issues"] if i["code"] == "SHORT_LINK_SPILLBACK_RISK"]
        self.assertIn("short_collector", [i["entities"]["edge_id"] for i in spill])
        short = [i for i in self.res["issues"] if i["code"] == "ARTERIAL_INTERSECTION_SPACING_LOW"]
        self.assertTrue(any(i["entities"]["edge_id"] == "art_h0_1" for i in short))

    def test_bends_in_a_road_are_not_intersections(self) -> None:
        def audit(spans: list[int], joints: int = 2) -> list[tuple]:
            """两个路口之间的主干路拆成几段；joints 是中间接头实际连着的道路数。"""
            marks = [sum(spans[:n]) for n in range(len(spans) + 1)]
            last = len(spans)
            nodes = [{"id": f"p{n}", "x": x, "z": 0, "roadsConnected": 3 if n in (0, last) else joints} for n, x in enumerate(marks)]
            nodes += [{"id": f"{side}{n}", "x": marks[n], "z": z} for n in (0, last) for side, z in (("n", 600), ("s", -600))]
            edges = [{"id": f"e{n}", "from": f"p{n}", "to": f"p{n + 1}", "class": "arterial", "length_m": size} for n, size in enumerate(spans)]
            edges += [{"id": f"{side}{n}", "from": f"p{n}", "to": f"{side}{n}", "class": "arterial", "length_m": 600} for n in (0, last) for side in "ns"]
            found = audit_road_hierarchy.audit({"nodes": nodes, "edges": edges})["issues"]
            return sorted((i["code"], i["entities"]["length_m"]) for i in found
                          if i["code"] in ("ARTERIAL_INTERSECTION_SPACING_LOW", "SHORT_LINK_SPILLBACK_RISK"))
        low, short = "ARTERIAL_INTERSECTION_SPACING_LOW", "SHORT_LINK_SPILLBACK_RISK"
        self.assertEqual(audit([315, 70, 315]), [])  # 直路中间加一段弧
        self.assertEqual(audit([100, 100, 100]), [(low, 300.0)])  # 两个真路口只隔 300 m，拆成几段也要报，只报一次
        self.assertEqual(audit([30, 30]), [(low, 60.0), (short, 30.0), (short, 30.0)])
        ring = {"nodes": [{"id": n, "x": x, "z": z} for n, x, z in (("a", 0, 0), ("b", 70, 0), ("c", 70, 70), ("d", 0, 70))],
                "edges": [{"id": a + b, "from": a, "to": b, "class": "arterial", "length_m": 70} for a, b in ("ab", "bc", "cd", "da")]}
        self.assertNotIn(low, {i["code"] for i in audit_road_hierarchy.audit(ring)["issues"]})  # 自成一圈，没有路口
        self.assertEqual(audit([315, 70, 315], joints=3), [(low, 70.0), (low, 315.0), (low, 315.0), (short, 70.0)])  # 图里少采了支路，仍是路口

    def test_space_syntax_outputs(self) -> None:
        syn = self.res["space_syntax"]
        self.assertGreaterEqual(len(syn["high_betweenness_arteries"]), 1)
        self.assertGreaterEqual(len(syn["high_integration_centers"]), 1)
        for e in syn["high_betweenness_arteries"]:
            self.assertGreaterEqual(e["betweenness"], 0.0)
            self.assertLessEqual(e["betweenness"], 1.0 + 1e-6)
            self.assertIn("advice", e)
        for n in syn["high_integration_centers"]:
            self.assertGreater(n["closeness"], 0.0)
            self.assertIn("closeness", n)
        self.assertIn(self.res["summary"]["syntax_top_betweenness_edge"],
                      [e["edge_id"] for e in syn["high_betweenness_arteries"]])
        self.assertIn(self.res["summary"]["syntax_top_integration_node"],
                      [n["node_id"] for n in syn["high_integration_centers"]])


class ServiceCoverageTests(unittest.TestCase):
    def test_base_game_education_uses_elementary_and_high_school(self) -> None:
        data = load_fixture("source_aligned_sample.json")
        res = check_service_coverage.check(data)
        self.assertNotIn("kindergarten", res["services"])
        self.assertEqual(res["services"]["primary_school"]["facility_count"], 1)
        self.assertEqual(res["services"]["middle_school"]["facility_count"], 1)

        schools = data["buildings"]["buildings"]
        schools[:] = [building for building in schools if building["prefab"] != "High School"]
        self.assertIn("middle_school", check_service_coverage.check(data)["summary"]["critical_services"])
        res = check_service_coverage.check(data, required=["high_school"])
        self.assertEqual(res["services"]["middle_school"]["status"], "missing_service")
        self.assertFalse(res["health_ok"])

    def test_legacy_kindergarten_remains_an_explicit_coverage_check(self) -> None:
        data = {"demand_points": [{"x": 0, "z": 0}], "required_services": ["幼儿园"]}
        res = check_service_coverage.check(data)
        self.assertEqual(res["services"]["kindergarten"]["status"], "missing_service")

        data["facilities"] = [{"type": "kindergarten", "x": 0, "z": 0}]
        res = check_service_coverage.check(data)
        self.assertEqual(res["services"]["kindergarten"]["radius_m"], 300.0)
        self.assertEqual(res["services"]["kindergarten"]["status"], "ok")

    def test_default_geometry_checks_shared_services_without_specialized_assets(self) -> None:
        data = load_fixture("source_aligned_sample.json")
        buildings = data["buildings"]["buildings"]
        home = next(b for b in buildings if b["prefab"] == "Low Density Residential")
        facilities = {"Elementary School", "High School", "Hospital"}
        buildings[:] = [home] + [b for b in buildings if b["prefab"] in facilities]
        for index, prefab in enumerate(("Large City Park", "Small Parking Lot"), start=313):
            buildings.append({"entity": {"index": index, "version": 1}, "prefab": prefab,
                              "position": home["position"], "isSubBuilding": False})
        for building in buildings:
            building["position"] = home["position"]
        stops = data["transit_stops"]["stops"]
        stops[:] = [stop for stop in stops if stop["type"] == "Bus"]
        for stop in stops:
            stop["position"] = home["position"]

        result = check_service_coverage.check(data)
        self.assertTrue(result["health_ok"], result["summary"])
        self.assertEqual(result["summary"]["coverage_basis"], "planning_radius_proxy")
        self.assertEqual(set(result["services"]), {"primary_school", "middle_school", "clinic",
                                                   "small_park", "bus_stop", "bus_stop_500"})
        self.assertEqual(result["services"]["clinic"]["facility_types"], ["hospital"])
        self.assertEqual(result["services"]["small_park"]["facility_types"], ["district_park"])

        result = check_service_coverage.check(data, required=["clinic", "hospital", "small_park",
                                                              "community_park", "district_park"])
        self.assertEqual(result["summary"]["critical_services"], ["clinic", "small_park", "community_park"])
        self.assertEqual(result["summary"]["ok_services"], ["hospital", "district_park"])

    def test_explicit_metro_uses_source_metro_not_train(self) -> None:
        data = load_fixture("source_aligned_sample.json")
        result = check_service_coverage.check(data, required=["metro"])
        self.assertEqual(result["services"]["metro"]["facility_count"], 1)

        data["buildings"]["buildings"] = data["buildings"]["buildings"][:6]
        stops = data["transit_stops"]["stops"]
        stops[:] = [stop for stop in stops if stop["type"] == "Train"]
        result = check_service_coverage.check(data, required=["metro"])
        self.assertEqual(result["services"]["metro"]["status"], "missing_service")

        legacy = {"demand_points": [{"x": 0, "z": 0}], "facilities": [{"type": "train", "x": 0, "z": 0}]}
        result = check_service_coverage.check(legacy, required=["metro"])
        self.assertEqual(result["services"]["metro"]["status"], "ok")

    def test_coverage_and_suggestions(self) -> None:
        res = check_service_coverage.check(load_fixture("service_coverage.json"),
                                           required=["primary_school", "clinic", "district_park", "bus_stop", "metro"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"]["demand_points"], 169)
        self.assertIn("primary_school", res["summary"]["critical_services"])
        self.assertGreater(res["services"]["bus_stop"]["coverage_pct"], res["services"]["metro"]["coverage_pct"])
        self.assertGreater(len(res["suggestions"]), 0)
        for s in res["suggestions"]:
            self.assertEqual(s["x"] % 8.0, 0.0)
            self.assertEqual(s["z"] % 8.0, 0.0)
            self.assertIn("service", s)
        # smaller required list still works via CLI
        cp = run_cli("check_service_coverage.py", "--required", "primary_school,bus_stop",
                     "--save-id", "tb-save", "--synthetic", "true",
                     "--input", str(FIXTURES / "service_coverage.json"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        self.assertLess(len(cp.stdout), 20000)


class GrowthAndModeTests(unittest.TestCase):
    def test_detect_mode_three_layers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prof = Path(td) / "save-profile.json"
            state = load_fixture("state_unknown.json")
            r = detect_game_mode.detect(state, city="未知存档", profile_path=prof, save_id="U-1",
                                        synthetic=True)
            self.assertTrue(r["needs_user_confirmation"])
            self.assertIsNone(r["economy_mode"])
            self.assertEqual(r["suggested_mode"], "finite")
            self.assertFalse(prof.exists())
            r_api = detect_game_mode.detect(load_fixture("state_api_unlimited.json"), city="沙盒存档",
                                            profile_path=prof, save=True, save_id="A-1", synthetic=True)
            self.assertEqual(r_api["economy_mode"], "unlimited")
            self.assertEqual(r_api["layer"], "api")
            self.assertTrue(r_api["unlock_all"])
            self.assertTrue(prof.exists())
            r_conf = detect_game_mode.detect(load_fixture("state_heuristic_unlimited.json"), city="疑似无限",
                                             profile_path=prof, confirm="finite", unlock_all=False, save=True,
                                             save_id="A-2", synthetic=True)
            self.assertEqual(r_conf["economy_mode"], "finite")
            r_reuse = detect_game_mode.detect({}, city="疑似无限", profile_path=prof, save_id="A-2",
                                              synthetic=True)
            self.assertEqual(r_reuse["economy_mode"], "finite")
            self.assertEqual(r_reuse["layer"], "profile")
            self.assertEqual(r_reuse["confidence"], "confirmed")
            # 同名不同 save 不得继承画像（身份绑定，不按城市名复用）
            r_other = detect_game_mode.detect({}, city="疑似无限", profile_path=prof, save_id="A-3",
                                              synthetic=True)
            self.assertTrue(r_other["needs_user_confirmation"])
            self.assertIsNone(r_other["economy_mode"])

    def test_growth_dual_track(self) -> None:
        fin = city_growth_check.check(load_fixture("city_growth_finite.json"), mode="finite")
        unl = city_growth_check.check(load_fixture("city_growth_unlimited.json"), mode="unlimited")
        fin_codes = {p["code"] for p in fin["priorities"]}
        unl_codes = {p["code"] for p in unl["priorities"]}
        self.assertIn("CASH_RESERVE_LOW", fin_codes)
        self.assertIn("OPEX_EXCEEDS_INCOME", fin_codes)
        self.assertIn("BANKRUPTCY_RISK", fin_codes)
        self.assertTrue(any(c.startswith("UTILITY_") for c in fin_codes))
        self.assertGreater(len(fin["blocked_actions"]), 0)
        self.assertFalse(any("BANKRUPTCY" in c or "OPEX" in c or c.startswith("CASH_") for c in unl_codes), unl_codes)
        for skeleton in ("SKELETON_RING_EXPRESSWAY", "SKELETON_SUBSTATION_RING", "SKELETON_RAIL_TRANSIT"):
            self.assertIn(skeleton, unl_codes)
        for micro in ("MICRO_HIGH_RENT_RISK", "MICRO_IMPORT_DEPENDENCE", "MICRO_FARE_FREE_TRANSIT_SUGGESTION"):
            self.assertIn(micro, unl_codes)
        self.assertEqual(unl["blocked_actions"], [])
        self.assertEqual(unl["mode"], "unlimited")
        # mode resolution from profile
        with tempfile.TemporaryDirectory() as td:
            prof = Path(td) / "save-profile.json"
            detect_game_mode.detect({}, city="测试市", confirm="finite", unlock_all=False, profile_path=prof,
                                    save=True, save_id="G-1", synthetic=True)
            mode, source, key, entry = city_growth_check.resolve_mode(None, prof, save_id="G-1",
                                                                      synthetic=True)
            self.assertEqual(mode, "finite")
            self.assertIn("profile", source)
            # 无 save_id 时不得按城市名读画像
            with self.assertRaises(city_growth_check.ModeUnknown):
                city_growth_check.resolve_mode(None, prof, city="测试市")
            with self.assertRaises(city_growth_check.ModeUnknown):
                city_growth_check.resolve_mode(None, prof, city="不存在的城市")
            cp = run_cli("city_growth_check.py", "--input", str(FIXTURES / "city_growth_finite.json"),
                         "--profile", str(prof), "--city", "不存在的城市",
                         "--save-id", "G-2", "--synthetic", "true")
            self.assertEqual(cp.returncode, 2)
            self.assertTrue(json.loads(cp.stdout)["needs_user_confirmation"])


class MultimodalAndSystemsTests(unittest.TestCase):
    def test_multimodal_transit(self) -> None:
        res = audit_multimodal_transit.audit(load_fixture("multimodal_transit.json"))
        codes = {i["code"] for i in res["issues"]}
        for c in ("LINE_HIGH_LOAD", "LINE_LOW_UTILIZATION", "RAIL_STOP_FEEDER_GAP", "DENSE_HIGHWAY_OPENING",
                  "FREIGHT_THROUGH_RESIDENTIAL"):
            self.assertIn(c, codes)
        high = [i for i in res["issues"] if i["code"] == "LINE_HIGH_LOAD"][0]
        self.assertEqual(high["entities"]["line_id"], "M1")
        self.assertGreaterEqual(high["entities"]["utilization_pct"], 90.0)
        # hub H1 stops 150m apart exactly -> no explicit hub issue; H2 rail feeder 400m -> gap
        self.assertGreaterEqual(res["summary"]["rail_feeder_gaps"], 1)

    def test_both_scripts_judge_clinic_distance_the_same(self) -> None:
        for distance, covered in ((299.0, True), (301.0, False)):
            coverage = check_service_coverage.check({
                "facilities": [{"id": "c", "type": "clinic", "x": 0, "z": 0}],
                "demand_points": [{"id": "r", "x": distance, "z": 0, "population": 100}]}, required=["clinic"])
            systems = audit_city_systems.audit({
                "receptors": [{"id": "r", "kind": "residential", "x": distance, "z": 0}],
                "services": {"clinic": {"stations": [{"x": 0, "z": 0}]}}},
                mode="unlimited", city_log=REPO / "logs" / "does-not-exist.md")
            gaps = [i for i in systems["issues"] if i["code"] == "EMERGENCY_SERVICE_COVERAGE_GAP"]
            self.assertEqual((coverage["services"]["clinic"]["coverage_pct"] == 100.0, not gaps), (covered, covered), distance)

    def test_city_systems_dual_mode(self) -> None:
        fin = audit_city_systems.audit(load_fixture("city_systems_finite.json"), mode="finite",
                                       city_log=REPO / "logs" / "does-not-exist.md")
        unl = audit_city_systems.audit(load_fixture("city_systems_unlimited.json"), mode="unlimited",
                                       city_log=REPO / "logs" / "does-not-exist.md")
        fcodes = {i["code"] for i in fin["issues"]}
        ucodes = {i["code"] for i in unl["issues"]}
        common = {"ELECTRICITY_WINTER_SHORTAGE", "SUBSTATION_PRESSURE", "LOW_VOLTAGE_40MW_BOTTLENECK_RISK",
                  "EDUCATION_CAPACITY_OVERFLOW", "EDUCATION_SATURATION_WARN", "DEATH_WAVE_RISK", "MOVING_WAVE_RISK",
                  "IMPORT_DEPENDENCE_HIGH", "HIGH_RENT_LOW_PROFIT_CLUSTER", "WATER_INTAKE_CONTAMINATION_RISK",
                  "POLLUTION_BUFFER_VIOLATION", "NOISE_BUFFER_VIOLATION"}
        self.assertTrue(common.issubset(fcodes), f"finite missing {common - fcodes}")
        self.assertTrue(common.issubset(ucodes), f"unlimited missing {common - ucodes}")
        self.assertIn("FINITE_BANKRUPTCY_COUNTDOWN", fcodes)
        self.assertIn("FINITE_OPEX_RATIO_HIGH", fcodes)
        self.assertFalse(any(c.startswith("FINITE_") for c in ucodes))
        self.assertEqual(unl["mode"], "unlimited")
        self.assertIn("UNLIMITED_MICRO_POLICY", {a["code"] for a in unl["advisories"]})
        self.assertGreaterEqual(fin["summary"]["electricity"]["winter_reserve_pct"], 0)
        # v1.7 deep checks: five-dim pollution, health vs wellbeing, solar cloudy winter, non-renewable, leisure/cold lines
        deep = {"AQUIFER_OR_RESOURCE_POLLUTION_RISK", "GARBAGE_OVERFLOW_SECONDARY_POLLUTION", "HEALTH_DEFICIT",
                "WELLBEING_DEFICIT", "LOW_WELLBEING_CRIME_LINK", "SOLAR_CLOUDY_WINTER_SHORTFALL",
                "NONRENEWABLE_DEPLETION_WARNING", "LEISURE_OVERCROWDED", "LEISURE_UNDERUSED",
                "COLD_TRANSIT_SINGLE_VEHICLE_CANDIDATE"}
        self.assertTrue(deep.issubset(fcodes), f"v1.7 missing {deep - fcodes}")
        self.assertEqual(fin["summary"]["diagnosis"]["root_cause"], "mixed")
        self.assertIn("public-services-agent", fin["summary"]["diagnosis"]["mapped_agents"])
        self.assertIn("ore", fin["summary"]["resources"])
        self.assertEqual(fin["summary"]["leisure_overcrowded"], 1)
        self.assertEqual(fin["summary"]["leisure_underused"], 1)
        self.assertGreaterEqual(len(fin["summary"]["cold_transit_candidates"]), 1)
        self.assertIn("cloudy_winter_reserve_pct", fin["summary"]["electricity"])
        # simulation speed/temperature advisory only when triggered
        # CLI with --mode and 2 modes output compact；独立 CLI 必须显式身份
        cp = run_cli("audit_city_systems.py", "--input", str(FIXTURES / "city_systems_finite.json"), "--mode", "finite",
                     "--save-id", "tb-save", "--run-id", "tb-run", "--synthetic", "true",
                     "--city-log", str(REPO / "logs" / "does-not-exist.md"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        out = json.loads(cp.stdout)
        self.assertEqual(out["mode"], "finite")
        self.assertEqual(out["save_id"], "tb-save")
        self.assertLess(len(cp.stdout), 40000)
        # 缺 save_id / 缺 synthetic：即使给了 --mode 也必须 fail-closed（rc2）
        with tempfile.TemporaryDirectory() as td:
            cp_nosave = run_cli("audit_city_systems.py", "--input", str(FIXTURES / "city_systems_finite.json"),
                                "--mode", "finite", "--city-log", str(REPO / "logs" / "does-not-exist.md"),
                                "--out", str(Path(td) / "acs-nosave.json"))
            self.assertEqual(cp_nosave.returncode, 2, cp_nosave.stdout[:300])
            cp_nosyn = run_cli("audit_city_systems.py", "--input", str(FIXTURES / "city_systems_finite.json"),
                               "--mode", "finite", "--save-id", "tb-save", "--run-id", "tb-run",
                               "--city-log", str(REPO / "logs" / "does-not-exist.md"),
                               "--out", str(Path(td) / "acs-nosyn.json"))
            self.assertEqual(cp_nosyn.returncode, 2, cp_nosyn.stdout[:300])


class RenderTests(unittest.TestCase):
    def test_render_png_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rec_path = Path(td) / "receipt.json"
            cp = run_cli("render_planning_map.py", "--input", str(FIXTURES / "planning_map.json"),
                         "--out-dir", td, "--name", "unit_demo", "--dpi", "110", "--out", str(rec_path),
                         "--save-id", "tb-save", "--run-id", "tb-run", "--synthetic", "true")
            self.assertEqual(cp.returncode, 0, cp.stderr[:400])
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["renderer"], "lightweight_matplotlib_fallback")
            p = Path(rec["map_path"])
            self.assertTrue(p.is_file())
            self.assertGreater(p.stat().st_size, 20000)
            self.assertEqual(rec["counts"]["roads"], 12)
            try:
                from PIL import Image
                with Image.open(p) as im:
                    self.assertGreaterEqual(im.size[0], 900)
                    self.assertGreaterEqual(im.size[1], 600)
            except ImportError:
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
