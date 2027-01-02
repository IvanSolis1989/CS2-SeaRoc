"""体检有严重问题时的补缺口清单：哪些补得上、哪些不放、哪些门禁不能绕过。"""
import ast
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_service_coverage  # noqa: E402
import detect_game_mode  # noqa: E402
import forecast_trends  # noqa: E402
import gap_fill  # noqa: E402
import healthy_fixture  # noqa: E402
import render_dashboard  # noqa: E402
import run_audit  # noqa: E402
import source_contract as sc  # noqa: E402
import work_order_lock  # noqa: E402
from test_capture_snapshot import run as capture  # noqa: E402
from test_city_facts import (CityFactsCase, blank_map, facts_block, garbage, pump,  # noqa: E402
                             rows, water)

IDENTITY = {"save_id": "gap-save", "run_id": "gap-run", "synthetic": True, "revision": "1"}
COVERAGE = "service_actual_coverage_capacity"
METRICS = {"cash": 900_000, "power_reserve_pct": 40, "water_reserve_pct": 40, "garbage_load_pct": 30,
           "elementary_saturation_pct": 60, "high_rent_pct": 20, "land_value_index": 100}
HEALTHY = healthy_fixture.build_healthy_snapshot()


def city(*, school=True, facts=None, electricity=None, money=None):
    """健康城市上改几处：拆掉小学、换桥接读数、改供电（MW）、改成赤字并给定现金。"""
    data = copy.deepcopy(HEALTHY)
    if not school:
        for building in data["buildings"]["buildings"]:
            if "elementary" in building["prefab"].lower():
                building["prefab"] = "EU_OfficeLow01"
    if facts:
        data["city_facts"] = {**facts, "frameIndex": data["state"]["simulation"]["frameIndex"]}
    if electricity:
        made, wanted, supplied = electricity
        data["services"]["electricity"].update(
            production=made * 10_000, consumption=wanted * 10_000, fulfilledConsumption=supplied * 10_000)
    if money is not None:
        data["budget"].update(totalIncome=30_000, totalExpenses=52_000, balance=-22_000, moneyDelta=-22_000,
                              income={"TaxResidential": 30_000}, expenses={"ServiceUpkeep": 52_000})
        for block in ("city_overview", "budget"):
            if "money" in data[block]:
                data[block]["money"] = money
    return data


def highway_map(*extra, stub_native=True, **capacities):
    """只有自带高速的空白图：高速穿过已购地块中心通往两个外部连接，带 30 m 匝道和一条直接接上来的自带小路。

    extra 是后来新建的道路 (prefab, 起点, 终点)；stub_native=None 模拟不返回 native 的旧桥。
    """
    bridge = blank_map(**capacities)
    bridge.planning = True  # 已购地块为 0–623 m 见方
    nodes = {1: (-7168, 311), 2: (-3000, 311), 3: (0, 311), 4: (311, 311), 5: (3000, 311), 6: (7168, 311),
             7: (311, 341), 8: (0, 611), 9: (311, 541), 10: (511, 541)}
    ends = lambda n: {"x": nodes[n][0], "y": 10.0, "z": nodes[n][1]}  # noqa: E731
    motorway, ramp = "Highway Oneway - 3 lanes", "Highway Ramp - 1 lane"
    native = [(motorway, n, n + 1, True) for n in range(1, 6)] + [(ramp, 4, 7, True), ("Small Road", 3, 8, stub_native)]
    bridge.roads = [{"road": {"index": 500 + i, "version": 1}, "prefab": prefab, "startNode": a, "endNode": b,
                     "start": ends(a), "end": ends(b), "length": abs(sum(nodes[a]) - sum(nodes[b])),
                     "partOfBuilding": False, "flowPercent": 100, "volume": 0, **({} if own is None else {"native": own})}
                    for i, (prefab, a, b, own) in enumerate([*native, *((*road, False) for road in extra)])]
    answer = bridge.fetch

    def fetch(path, params):
        reply = answer(path, params)
        if path == "/city/road-graph":
            for junction in reply["junctions"]:
                index = junction["node"]["index"]
                junction.update(position=ends(index), outsideConnection=index in (1, 6))
        return reply

    bridge.fetch = fetch
    return bridge


def codes(entries):
    return [entry["code"] for entry in entries]


def facilities(result):
    return [name for item in result["gap_fill"] for name in item["facilities"]]


class GapFillTests(CityFactsCase):
    def setUp(self):
        super().setUp()
        self.confirm_all()

    def run_city(self, data, *, metrics=None, interventions=(), leave_blind=(), abnormal=(), confirm=(), **options):
        """登记一轮时序，把其余盲区逐项确认后体检；每一例都核对划区是否放行。"""
        series = self.dir / "series.jsonl"
        series.write_text(json.dumps({"t": "2027-03", **IDENTITY, "metrics": {**METRICS, **(metrics or {})},
                                      "interventions": list(interventions)}), encoding="utf-8")
        options = {"suite": "full", "mode_arg": "unlimited", "state_profile": self.dir / "profile.json",
                   "timeseries": series, "out_dir": self.dir / "out", **IDENTITY, **options}
        blind = {o["metric"] for o in run_audit.run(data=data, **options)["observability"]
                 if o["status"] == sc.UNOBSERVABLE}
        result = run_audit.run(data=data, manual_confirmed_metrics=sorted(
            {*blind} - {*leave_blind, *(name.split(":")[0] for name in abnormal)} | {*confirm}),
                               manual_abnormal_metrics=list(abnormal), **options)
        summary = self.dir / "summary.json"
        summary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(work_order_lock.zoning_block(IDENTITY, summary) is None,
                         result.get("build_scope") == "NORMAL" and result.get("audit_scope") == "full"
                         and result.get("coverage_complete") is True and result.get("mode") in ("finite", "unlimited"))
        self.assertEqual(result["summary"]["gap_fill_allowed"], result["gap_fill_allowed"])
        return result

    def test_clinic_radius_red_follows_the_game_reading_through_the_whole_audit(self):
        homes = 6

        def snapshot(covered):
            row = {"service": "Healthcare", "residentialBuildings": homes, "coveredBuildings": covered,
                   "coveredPercent": round(covered / homes * 100, 1), "coveredHouseholds": covered}
            data = city(facts=facts_block(
                serviceCoverage={"households": homes, "buildingsWithoutCoverageData": 0, "services": [row]},
                healthcare={"sick": 1, "patients": 1, "patientCapacity": 100, "hospitals": 2, "hospitalsInactive": 0,
                            "deathcare": {"waitingForTransport": 0}}))
            data["city_facts"]["cityName"] = data["state"]["cityName"]
            return data

        with patch.dict(check_service_coverage.RULES_M, clinic=20):  # 直线代理全不覆盖
            good, bad = self.run_city(snapshot(homes)), self.run_city(snapshot(4))
        self.assertTrue(good["build_allowed"] and good["city_health_ok"], good["build_blockers"])
        self.assertEqual((good["critical_service_steps"], good["gap_fill"]), ([], []))
        self.assertIn("SERVICE_COVERAGE_DOWNGRADED", [w["code"] for w in good["policy_warnings"]])
        self.assertFalse(bad["city_health_ok"] or bad["build_allowed"])
        self.assertEqual([g["key"] for g in bad["gap_fill"]], ["service:clinic"])
        self.assertIn("4/6 栋", bad["gap_fill"][0]["basis"])

    def test_dry_and_backed_up_buildings_turn_health_red_but_stay_fillable(self):
        def icons(kind):
            data = city()
            block = data["notifications"]
            block["notifications"].append(
                {"type": kind, "priority": 2, "location": {"x": 0, "y": 0, "z": 0},
                 "target": {"index": 900, "version": 1, "prefab": "EU_ResidentialLow01_L1_2x2"}})
            block["total"] = block["returned"] = len(block["notifications"])
            return data

        for data, code, facility in (
                (city(facts=facts_block(water=water(buildingsWithoutWater=1))), "WATER_SERVICE_GAP", "water"),
                (icons("Sewage Notification"), "SEWAGE_BACKUP", "sewage")):  # 旧桥只有告警图标
            with self.subTest(code=code):
                result = self.run_city(data)
                self.assertFalse(result["build_allowed"], result["build_blockers"])
                self.assertIn("CITY_HEALTH_NOT_OK", result["build_blockers"])
                self.assertIn(facility, facilities(result), result["gap_fill_blockers"])
                self.assertTrue(result["gap_fill_allowed"], result["gap_fill_blockers"])
        self.assertTrue(self.run_city(city(facts=facts_block(water=water())))["build_allowed"])

    def test_destroyed_pumps_no_longer_count_as_supply(self):
        # 面板合计 80000、用水 65000；毁掉的泵占 15000 后供不应求，毁 0 座则照常放行。
        def lost(capacity):
            return city(facts=facts_block(water=water(
                pumps={"count": 1, "capacity": 80_000 - capacity, "polluted": 0,
                       "destroyed": {"count": int(capacity > 0), "capacity": capacity}})))

        result = self.run_city(lost(15_000))
        self.assertFalse(result["build_allowed"], result["build_blockers"])
        self.assertIn("water", facilities(result), result["gap_fill_blockers"])
        self.assertTrue(self.run_city(lost(0))["build_allowed"])

    def test_missing_school_can_be_filled_while_the_build_gate_stays_shut(self):
        healthy = self.run_city(city())
        self.assertEqual((healthy["build_allowed"], healthy["gap_fill_allowed"], healthy["gap_fill"]), (True, False, []))
        result = self.run_city(city(school=False))
        self.assertEqual((result["ok"], result["build_allowed"], result["city_health_ok"]), (False, False, False))
        self.assertTrue(result["gap_fill_allowed"], result["gap_fill_blockers"])
        self.assertEqual(facilities(result), ["primary_school"])
        self.assertIn("ElementarySchool01", result["gap_fill"][0]["prefabs"])
        population = HEALTHY["city_overview"]["population"]
        self.assertGreater(population, 0)
        self.assertEqual((healthy["population"], result["population"]), (population, population))

    def test_evidence_validity_still_applies_and_unrelated_diagnostics_stay_visible(self):
        data = city(school=False)
        incomplete = copy.deepcopy(data)
        incomplete["coverage"]["complete"] = False
        high_density = copy.deepcopy(data)
        high_density["tia"] = {"population": 5000, "blocks": 3}
        gap_in_terrain = copy.deepcopy(data)
        gap_in_terrain["terrain"]["heights"][7] = None
        for label, snapshot, options in (
                ("模式未定", data, {"mode_arg": None}),
                ("非全城体检", data, {"suite": "utility"}),
                ("覆盖不全", incomplete, {}),
                ("身份冲突", {**data, "save_id": "other"}, {}),
                ("地形高程缺一格", gap_in_terrain, {}),
                ("TIA 不过", high_density, {})):
            with self.subTest(label):
                result = self.run_city(snapshot, **options)
                self.assertFalse(result["gap_fill_allowed"])
                self.assertFalse(result["build_allowed"])
        for label, options in (("盲区未确认", {"leave_blind": ["traffic_v_c_queue_lanes_speed"]}),
                               ("时序未登记", {"timeseries": self.dir / "none.jsonl"})):
            with self.subTest(label):
                result = self.run_city(data, **options)
                self.assertTrue(result["gap_fill_allowed"])
                self.assertEqual(facilities(result), ["primary_school"])
                self.assertFalse(result["build_allowed"])
        jam = ["traffic_v_c_queue_lanes_speed"]
        blocked_city = self.run_city(city(), abnormal=jam, leave_blind=["zoning_landuse_polygons"])
        self.assertTrue(blocked_city["traffic_fix_allowed"])
        self.assertFalse(blocked_city["build_allowed"])
        for label, snapshot, options in (("模式未定", city(), {"mode_arg": None}), ("非全城体检", city(), {"suite": "traffic"}),
                                         ("身份冲突", {**city(), "save_id": "other"}, {})):
            with self.subTest(label, kind="治堵"):
                self.assertFalse(self.run_city(snapshot, abnormal=jam, **options)["traffic_fix_allowed"])

    def test_a_person_can_register_a_blind_metric_as_abnormal(self):
        seats, traffic, mode = "education_capacity_enrollment", "traffic_v_c_queue_lanes_speed", "game_economy_mode_unlock_all"
        result = self.run_city(city(), abnormal=[seats])
        self.assertEqual((result["build_allowed"], result["build_blockers"]), (False, [f"MANUAL_ABNORMAL:{seats}"]))
        self.assertTrue(result["gap_fill_allowed"])
        self.assertEqual(facilities(result), ["primary_school", "middle_school"])
        jammed = self.run_city(city(), abnormal=[traffic])
        self.assertEqual((jammed["build_allowed"], jammed["gap_fill_allowed"]), (False, False))
        # 市长认定的堵点不是补设施，走治堵单。
        self.assertEqual((codes(jammed["traffic_fix"]), jammed["traffic_fix_allowed"]), ([traffic], True))
        for wrong, also_confirmed, error in (([seats], [seats], "CONFIRMED_AND_ABNORMAL"),
                                             (["no_such_metric"], [], "UNKNOWN_BLIND_METRIC"),
                                             ([mode], [], "MODE_MUST_BE_LOCKED")):
            with self.subTest(wrong):
                result = self.run_city(city(school=False), abnormal=wrong, confirm=also_confirmed)
                self.assertIn("MANUAL_CLEARANCE_INVALID", result["build_blockers"])
                self.assertIn(f"{error}:{wrong[0]}", result["manual_clearance_errors"])
                self.assertTrue(result["gap_fill_allowed"])
                self.assertFalse(result["build_allowed"])
                self.assertEqual(facilities(result), ["primary_school"])

    def test_a_coverage_gap_is_only_filled_for_the_named_service(self):
        for category, listed in (("clinic", ["clinic"]), ("small_park", ["small_park"]), ("middle_school", ["middle_school"]),
                                 ("fire", []), ("police", []), (None, [])):
            with self.subTest(category):
                result = self.run_city(city(), abnormal=[f"{COVERAGE}:{category}" if category else COVERAGE])
                self.assertEqual(result["build_blockers"], [f"MANUAL_ABNORMAL:{COVERAGE}"])
                self.assertEqual((facilities(result), result["gap_fill_allowed"]), (listed, bool(listed)))
                if not listed:
                    item, = result["gap_fill_not_fillable"]
                    self.assertIn(category or "clinic", item["reason"])
        both = self.run_city(city(), abnormal=[f"{COVERAGE}:clinic", f"{COVERAGE}:bus_stop", "education_capacity_enrollment:middle_school"])
        self.assertEqual(facilities(both), ["clinic", "bus_stop", "middle_school"])
        bad = self.run_city(city(), abnormal=[f"{COVERAGE}:"])
        self.assertEqual((bad["build_allowed"], bad["gap_fill_allowed"]), (False, False))
        self.assertEqual(bad["manual_clearance_errors"], [f"INVALID_BLIND_METRIC:{COVERAGE}:"])

    def test_solar_is_not_offered_for_a_winter_night_shortage(self):
        for key in ("SOLAR_CLOUDY_WINTER_SHORTFALL", "ELECTRICITY_WINTER_SHORTAGE", "manual:winter_peak_solar_split",
                    "UTILITY_ELECTRICITY_CRITICAL"):
            with self.subTest(key):
                item, = review(key)["gap_fill"]
                self.assertIn("CoalPowerPlant01", item["prefabs"])
                self.assertEqual("SolarPowerStation01" in item["prefabs"], key == "UTILITY_ELECTRICITY_CRITICAL")

    def test_deficit_is_diagnostic_and_the_actual_cash_gate_still_applies(self):
        short = (100, 140, 100)
        cases = (
            ("赤字缺小学", {"money": 900_000}, "finite", ["primary_school"], [], True),
            ("赤字又缺电", {"money": 900_000, "electricity": short}, "finite", ["electricity", "primary_school"], [], True),
            ("没钱又缺电", {"money": -5_000, "electricity": short}, "finite", ["electricity", "primary_school"], [], False),
            ("无限资金", {"money": 900_000}, "unlimited", ["primary_school"], [], True))
        for label, change, mode, listed, deferred, allowed in cases:
            with self.subTest(label):
                result = self.run_city(city(school=False, **change), mode_arg=mode, metrics={"cash": change["money"]})
                self.assertEqual((facilities(result), codes(result["gap_fill_deferred"]), result["gap_fill_allowed"]),
                                 (listed, deferred, allowed))
                self.assertEqual(result["gap_fill_finance_check"], mode == "finite")
                self.assertEqual("GAP_FILL_NO_CASH" in result["gap_fill_blockers"], change["money"] <= 0)

    def test_power_gap_tells_generation_from_delivery_and_goes_before_services(self):
        for electricity, facility, network in (((100, 140, 100), "electricity", False), ((190, 140, 138), "substation", True)):
            with self.subTest(facility):
                result = self.run_city(city(school=False, electricity=electricity))
                self.assertTrue(result["gap_fill_allowed"])
                self.assertEqual([(i["facilities"], i["check_network_first"]) for i in result["gap_fill"]],
                                 [([facility], network), (["primary_school"], False)])
                self.assertEqual(result["gap_fill_deferred"], [])
                self.assertTrue(any(note.startswith("LIFELINES_BEFORE_SERVICES") for note in result["gap_fill_diagnostics"]))

    def test_building_level_alarms_ask_to_check_the_network_first(self):
        for facts, facility in ((facts_block(water=water(buildingsWithSewageBackup=9)), "sewage"),
                                (facts_block(garbage=garbage(5000, 9000, over=60)), "garbage")):
            with self.subTest(facility):
                result = self.run_city(city(facts=facts))
                self.assertEqual([(i["facilities"], i["check_network_first"]) for i in result["gap_fill"]], [([facility], True)])

    def test_polluted_intake_is_not_answered_with_more_pumps(self):
        dirty = facts_block(water=water(pumps={"count": 1, "capacity": 100_000, "polluted": 2, "items": rows(pump())}))
        alone = self.run_city(city(facts=dirty))
        self.assertEqual((alone["gap_fill_allowed"], codes(alone["gap_fill_not_fillable"])), (False, ["WATER_PUMP_POLLUTED"]))
        with_gap = self.run_city(city(school=False, facts=dirty))
        self.assertTrue(with_gap["gap_fill_allowed"])
        self.assertEqual(facilities(with_gap), ["primary_school"])

    def test_a_school_built_recently_is_not_built_again(self):
        built = [{"type": "school", "name": "新小学", "t": "2027-03"}]
        for interventions, allowed in (([], True), (built, False)):
            with self.subTest(allowed=allowed):
                result = self.run_city(city(), metrics={"elementary_saturation_pct": 120}, interventions=interventions)
                self.assertEqual(result["gap_fill_allowed"], allowed)
                self.assertEqual(codes(result["gap_fill" if allowed else "gap_fill_deferred"]), ["elementary_saturation_pct"])
        # 冷却期内再人工登记学位不足：小学仍只观察，中学不在冷却期，照常可补。
        for seats, listed, deferred in (
                ("education_capacity_enrollment", ["middle_school"], ["elementary_saturation_pct"]),
                ("education_capacity_enrollment:primary_school", [],
                 ["elementary_saturation_pct", "education_capacity_enrollment"])):
            with self.subTest(seats):
                result = self.run_city(city(), metrics={"elementary_saturation_pct": 120}, interventions=built, abnormal=[seats])
                self.assertEqual((facilities(result), codes(result["gap_fill_deferred"])), (listed, deferred))
                self.assertFalse([p for i in result["gap_fill"] for p in i["prefabs"] if p.startswith("Elementary")])
                self.assertEqual(result["gap_fill_allowed"], bool(listed))

    def audit_map(self, bridge):
        snapshot = capture(bridge)[0]
        return self.audit(snapshot, manual_confirmed_metrics=self.blind(self.audit(snapshot)))

    def test_a_map_with_its_own_highway_goes_from_first_phase_to_normal(self):
        lifelines = {"native_power": {"production": 2_000_000, "consumption": 30_000, "fulfilledConsumption": 30_000},
                     "freshCapacity": 100_000, "sewageCapacity": 100_000}
        streets = (("Medium Road", 7, 9), ("Small Road", 9, 10))
        for label, bridge, scope in (("空白图", highway_map(), "LIFELINES_FIRST"),
                                     ("只修了路", highway_map(*streets), "LIFELINES_FIRST"),
                                     ("水电污已建", highway_map(*streets, **lifelines), "NORMAL")):
            with self.subTest(label):
                result = self.audit_map(bridge)
                self.assertEqual((result["build_blockers"], result["build_allowed"], result["build_scope"]), ([], True, scope))
                self.assertEqual((result["population"], result["gap_fill"]), (0, []))

    def test_a_partial_audit_does_not_open_zoning(self):
        """分项体检和缺块的 full 也写 build_scope=NORMAL；红灯不拦以后，划区要自己认出它们不算全城体检。"""
        for suite in ("full", "probe", "traffic"):
            with self.subTest(suite=suite):
                result = self.run_city(city(), suite=suite)
                self.assertEqual((result["build_scope"], work_order_lock.audit_input_ok(result)), ("NORMAL", suite == "full"))
        data = city()
        data.pop("production")
        self.assertFalse(work_order_lock.audit_input_ok(self.run_city(data)))

    def test_road_structure_failures_are_not_gap_filling(self):
        # 新建的支路直接接上高速；不知道是不是地图自带的，也照旧拦。
        for bridge in (highway_map(("Small Road", 4, 10)), highway_map(stub_native=None)):
            blocked = self.audit_map(bridge)
            self.assertEqual((blocked["build_allowed"], blocked["build_scope"], blocked["gap_fill_allowed"]),
                             (False, "LIFELINES_FIRST", True))
            self.assertEqual(facilities(blocked), ["electricity", "water", "sewage"])
            fix, = blocked["traffic_fix"]
            self.assertEqual((fix["code"], blocked["traffic_fix_allowed"]), ("LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY", True))
            self.assertTrue(fix["places"] and all(fix["places"]), "市长要看得到是哪几处")
        # 接口多到一次列不全时，说不清是哪几处，不放行。
        real = run_audit.audit_road_hierarchy.audit
        with patch.object(run_audit.audit_road_hierarchy, "audit", lambda data, **_: real(data, max_issues=0)):
            cut = self.audit_map(highway_map(("Small Road", 4, 10)))
        self.assertEqual((cut["traffic_fix_allowed"], cut["gap_fill_allowed"]), (False, True))
        self.assertFalse(cut["build_allowed"])
        self.assertIn("GAP_FILL_EVIDENCE:road_hierarchy:TRUNCATED", cut["gap_fill_diagnostics"])

    def test_one_frame_of_queueing_is_reported_but_never_stops_the_city(self):
        # 桥给的排队是单帧快照，等一次红灯也会排满；清单截断或读数过期时不用。
        for meters, truncated, stale, seen in ((30, False, None, 30), (30, True, None, None), (30, False, "old", None)):
            with self.subTest(meters=meters, truncated=truncated, stale=stale):
                snapshot = capture(highway_map())[0]
                ramp = next(r for r in snapshot["road_graph"]["roads"] if r["length"] == 30)
                snapshot["city_facts"] = facts_block(traffic={"queues": {"count": 1, "truncated": truncated, "items": [
                    {"road": ramp["road"], "queueMeters": meters}]}})
                if stale:
                    snapshot["city_facts"]["stalenessWarning"] = stale
                found = [i for i in run_audit.audit_road_hierarchy.audit(snapshot)["issues"] if i["code"] == "SHORT_LINK_SPILLBACK_RISK"]
                self.assertEqual([(i["severity"], i["entities"]["queue_m"], i["entities"]["queue_status"]) for i in found],
                                 [("high", seen, "SINGLE_FRAME" if seen else sc.UNOBSERVABLE)])

    def test_long_issue_lists_neither_hide_a_gap_nor_pass_when_cut(self):
        pollution = {"code": "AQUIFER_OR_RESOURCE_POLLUTION_RISK", "severity": "critical"}
        listed = run_audit._gap_sources("city_systems", {
            "issues": [pollution] * 25 + [{"code": "UTILITY_WATER_CRITICAL", "severity": "critical"}]})
        self.assertIn("UTILITY_WATER_CRITICAL", {src["key"] for src in listed})

        real = run_audit.audit_city_systems.audit

        def cut(*args, **kwargs):
            result = real(*args, **kwargs)
            result["issues"] = [pollution] * 60
            result["summary"]["by_severity"]["critical"] = 61
            return result

        with patch.object(run_audit.audit_city_systems, "audit", cut):
            result = self.run_city(city(school=False))
        self.assertTrue(result["gap_fill_allowed"])
        self.assertFalse(result["build_allowed"])
        self.assertEqual(result["gap_fill_diagnostics"], ["GAP_FILL_EVIDENCE:city_systems:TRUNCATED"])

    def test_road_works_keep_cost_checks_in_finite_mode(self):
        for mode, cash, allowed in (("unlimited", None, True), ("finite", 1, True), ("finite", -1, False)):
            with self.subTest(mode=mode, cash=cash):
                result = review("SINGLE_POINT_OF_FAILURE_BRIDGE", "CASH_NEGATIVE", mode=mode, cash=cash)
                self.assertEqual(result["traffic_fix_allowed"], allowed)
                self.assertEqual(codes(result["traffic_fix"]), ["SINGLE_POINT_OF_FAILURE_BRIDGE"])
                self.assertEqual(result["gap_fill_finance_check"], mode == "finite")
                self.assertEqual("GAP_FILL_NO_CASH" in result["gap_fill_blockers"], not allowed)

    def test_dashboard_shows_the_list_only_for_the_same_city(self):
        profile = self.dir / "profile.json"
        detect_game_mode.detect(None, confirm="unlimited", save=True, profile_path=profile, **IDENTITY)
        self.run_city(city(school=False, electricity=(100, 140, 100)))
        paths = {"profile_path": profile, "summary_path": self.dir / "summary.json",
                 "timeseries_path": self.dir / "series.jsonl", "maps_dir": self.dir / "maps",
                 "decisions_path": self.dir / "decisions.json"}
        ctx = render_dashboard.collect(**paths, **IDENTITY)
        self.assertTrue(ctx["gap_fill_allowed"], ctx["identity_issues"])
        page = render_dashboard.render_html(ctx)
        self.assertIn("补缺候选</span> electricity、primary_school。逐单批准并核当前影响。", page)
        self.assertIn("LIFELINES_BEFORE_SERVICES", page)
        other = render_dashboard.collect(**paths, **{**IDENTITY, "run_id": "other-run"})
        self.assertIs(other["gap_fill_allowed"], False)
        self.assertNotIn("补缺候选", render_dashboard.render_html(other))


def review(*keys, mode="unlimited", cash=None):
    return gap_fill.review([{"step": "x", "code": k, "key": k, "detail": ""} for k in keys],
                           build_allowed=False, mode=mode, cash=cash, blockers=[])


def critical_codes(path):
    """源码里可能以 critical 报出的代码；严重度静态上定不下来的也算。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assigned, looped = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for name in (n.id for n in ast.walk(node.targets[0]) if isinstance(n, ast.Name)):
                assigned.setdefault(name, []).append(node.value)
        elif isinstance(node, ast.For):
            texts = {n.value for n in ast.walk(node.iter) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
            for name in (n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)):
                looped.setdefault(name, set()).update(t for t in texts if t.isupper() and "_" in t)

    def may_be_critical(node):
        if isinstance(node, ast.Constant):
            return node.value == "critical"
        if isinstance(node, ast.IfExp):
            return may_be_critical(node.body) or may_be_critical(node.orelse)
        if isinstance(node, ast.Tuple):
            return any(map(may_be_critical, node.elts))
        if isinstance(node, ast.Name) and node.id in assigned:
            return any(map(may_be_critical, assigned[node.id]))
        return True

    # 只认带严重度的问题登记函数；TIA 回执、对表清单里也有叫 add 的，不进城市健康。
    reporters = [(outer, [a.arg for a in inner.args.args]) for outer in tree.body if isinstance(outer, ast.FunctionDef)
                 for inner in outer.body if isinstance(inner, ast.FunctionDef) and inner.name == "add"]
    found = set()
    for call, params in ((node, params) for outer, params in reporters if "severity" in params for node in ast.walk(outer)):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "add" and call.args):
            continue
        code, severity = (call.args[params.index(name)] for name in ("code", "severity"))
        if not may_be_critical(severity):
            continue
        if isinstance(code, ast.Constant):
            found.add(code.value)
        elif isinstance(code, ast.JoinedStr):  # UTILITY_{name}_…
            found.update("".join(part.value if isinstance(part, ast.Constant) else name for part in code.values)
                         for name in ("ELECTRICITY", "WATER", "SEWAGE", "GARBAGE"))
        else:
            found.update(looped[code.id])
    return found


class RegistrationTests(unittest.TestCase):
    def test_every_critical_code_is_either_fillable_or_explained(self):
        found = set().union(*(critical_codes(SCRIPTS / f"{name}.py") for name in (
            "city_facts", "city_growth_check", "audit_city_systems", "audit_road_hierarchy", "audit_multimodal_transit")))
        # 确认扫描器认得每一种写法：常量、变量、循环、拼接、取值。
        self.assertLessEqual({"WATER_PUMP_POLLUTED", "SHORT_LINK_SPILLBACK_RISK", "WATER_SERVICE_GAP",
                              "UTILITY_GARBAGE_CRITICAL", "GARBAGE_UNCOLLECTED"}, found)
        registered = {*gap_fill.FILLABLE, *gap_fill.NOT_FILLABLE, *gap_fill.TRAFFIC}
        self.assertEqual(found - {key.split(":")[0] for key in registered}, set())
        self.assertEqual({f"service:{s}" for s in check_service_coverage.REQUIRED_DEFAULT} - registered, set())
        self.assertEqual(set(forecast_trends.DEFAULT_TH) - registered, set())

    def test_an_unregistered_code_remains_diagnostic(self):
        self.assertTrue(review("service:clinic")["gap_fill_allowed"])
        blocked = review("service:clinic", "NEW_RISK")
        self.assertEqual((blocked["gap_fill_allowed"], blocked["gap_fill_blockers"], blocked["gap_fill_diagnostics"]),
                         (True, [], ["GAP_FILL_UNMAPPED:NEW_RISK"]))
        self.assertFalse(review("NEW_RISK")["gap_fill_allowed"])


if __name__ == "__main__":
    unittest.main()
