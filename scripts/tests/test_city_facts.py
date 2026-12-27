"""桥接读数的登记、盲区解除与体检接入，以及空白地图的首期放行。"""
import copy
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import audit_city_systems  # noqa: E402
import city_facts  # noqa: E402
import city_facts_source  # noqa: E402
import city_growth_check  # noqa: E402
import detect_game_mode  # noqa: E402
import record_metrics  # noqa: E402
import run_audit  # noqa: E402
import source_contract as sc  # noqa: E402
import validate_snapshot_schema  # noqa: E402
from test_capture_snapshot import FakeBridge, run as capture  # noqa: E402

BLIND = sc.UNOBSERVABLE
CHECKED = {"checked_by": "市长", "evidence": "截图 1"}


def rows(*items):
    return {"totalMatches": len(items), "returned": len(items), "truncated": False, "items": list(items)}


def at(index, x=0.0, z=0.0, **fields):
    return {"entity": {"index": index, "version": 1}, "position": {"x": x, "y": 0.0, "z": z}, **fields}


def power(production, consumption, **fields):
    """电力分区；功率是游戏原始刻度，10000 = 1 MW。"""
    return {"production": production, "consumption": consumption, "fulfilledConsumption": consumption,
            "import": 0, "export": 0, "mixedSolarMax": 0, "destroyedPlants": {"count": 0, "capacity": 0},
            "producersByType": {"solar": {"capacity": 0, "nominalCapacity": 0}},
            "transformers": {"count": 0, "items": rows()}, **fields}


def outlet(x=6000.0, z=1000.0):
    return at(6, x, z, prefab="SewageOutlet01", outfallPosition={"x": x, "y": 0.0, "z": z},
              flowTowardDegrees=180.0, flowSpeed=0.5)


def pump(source="ground", **fields):
    return at(3, 6000.0, 6000.0, prefab="WaterPumpingStation01", source=source, capacity=100_000, **fields)


def water(capacity=100_000, **fields):
    return {"freshConsumption": 50_000, "pumps": {"count": 1, "capacity": capacity, "polluted": 0, "items": rows(pump())},
            "outlets": {"count": 1, "capacity": capacity, "items": rows(outlet())}, "buildingsWithoutWater": 0,
            "buildingsWithDirtyWater": 0, "buildingsWithSewageBackup": 0, **fields}


def garbage(produced, processed, *, industrial=0, stored=0, capacity=0, over=0):
    return {"accumulationRate": produced, "processingRate": processed, "industrialOnlyProcessingRate": industrial,
            "landfill": {"stored": stored, "capacity": capacity},
            "uncollected": {"total": over * 5000, "buildingsOverWarning": over}}


def coverage(percent, homes=1000):
    return {"services": [{"service": "Healthcare", "residentialBuildings": homes, "coveredPercent": percent,
                          "coveredBuildings": int(homes * percent / 100)}]}


def facts_block(**sections):
    """一座各方面都有数据的健康城市；字段名与 RequestHandlers.Facts.*.cs 的输出一致。"""
    data = {
        "settings": {"unlimitedMoney": True, "moneyComponentUnlimited": True, "unlockAll": True},
        "climate": {"temperature": 12.0, "season": "Spring", "electricityMultiplierNow": 1.0,
                    "averageSurfaceWind": {"towardDegrees": 45.0, "speed": 0.3}, "prevailingWind": {"speed": 0.3},
                    "windGrid": [{"x": 0.0, "z": 0.0, "wind": {"towardDegrees": 45.0, "speed": 0.3}}], "year": {"electricityMultiplierPeak": 1.5}},
        "population": {"births": 40, "deaths": 30},
        "electricity": power(2_000_000, 1_000_000, transformers={"count": 1, "items": rows(
            at(1, prefab="TransformerStation01", throughput=100_000, capacity=400_000, loadPercent=25.0))}),
        "water": water(), "garbage": garbage(5000, 9000),
        "education": {"levels": [{"level": "elementary", "students": 300, "capacity": 500, "eligible": 310}]},
        "healthcare": {"sick": 20, "patients": 15, "patientCapacity": 100, "deathcare": {"waitingForTransport": 0}},
        "safety": {"fire": {"engines": 4}}, "serviceCoverage": coverage(90),
        "housing": {"total": {"homes": 1000, "households": 900, "occupancyPercent": 90.0}, "abandonedBuildings": 0,
                    "unknownPrefab": {"abandonedBuildings": 0},
                    "highRent": {"buildingsWithWarning": 0, "sharePercent": 0.0}},
        "workplaces": {"total": 1000, "filled": 900, "filledPercent": 90.0},
        "companies": {"bySector": {s: {"companies": 20, "unprofitablePercent": 5.0}
                                   for s in ("commercial", "industrial", "office")}},
        "happiness": {"averageHappiness": 60, "factors": [{"factor": "Leisure", "value": 3.0}]},
        "trade": {"resources": [{"resource": "Food", "importSharePercent": 20.0, "panelImportPercent": 100.0,
                                 "panelExportPercent": 0.0}]},
        "naturalResources": {"resources": [{"resource": "ore", "available": 900, "remainingPercent": 80.0}]},
        "leisure": {"facilities": rows(at(4, prefab="CityPark01", capacity=100, visitors=40))},
        "pollutionSources": {"topSources": rows(at(5, -6000.0, -6000.0, prefab="IndustrialManufacturing01",
                                                   category="industrial", ground=5, air=0, noise=0))},
        "roadTypes": {"unreadableSegments": 0, "types": [
            {"prefab": "Small Road", "carLanes": 2, "speedLimitKmh": 40, "isHighway": False},
            {"prefab": "Highway Oneway - 3 lanes", "carLanes": 3, "speedLimitKmh": 120, "isHighway": True}]},
    }
    data.update(sections)
    return {"schemaVersion": 1, "gameVersion": "1.7.0f1", "bridgeVersion": "0.9.0-searoc.2", "frameIndex": 5000,
            "cityName": "Test City", "framesSinceLoad": 9000, "simulationPaused": True, "stalenessWarning": None,
            "sections": {name: {"ok": True, "unknownPrefabCount": 0, "data": value} for name, value in data.items()}}


def blank_facts():
    return facts_block(
        population={"births": 0, "deaths": 0}, electricity=power(0, 0), garbage=garbage(0, 0),
        water=water(0, freshConsumption=0, pumps={"count": 0, "capacity": 0, "polluted": 0, "items": rows()},
                    outlets={"count": 0, "capacity": 0, "items": rows()}),
        education={"levels": [{"level": "elementary", "students": 0, "capacity": 0, "eligible": 0}]},
        housing={"total": {"homes": 0, "households": 0, "occupancyPercent": None}, "abandonedBuildings": 0,
                 "highRent": {"buildingsWithWarning": 0, "sharePercent": None}})


def blank_map(facts=None, *, native_power=None, **capacities):
    """只有地图自带高速的新图：零居民、零分区，无限资金。capacities 给出已建成的水、污水能力。"""
    built = bool(native_power or capacities)
    bridge = FakeBridge(buildings=4 if built else 0, roads=60, stops=0, facts=facts)
    for building in bridge.buildings:
        building["prefab"] = "GasPowerPlant01"
    for road in bridge.roads:
        road.update(prefab="Highway Oneway - 3 lanes", volume=0, flowPercent=100)
    b = bridge.blocks
    b["city_overview"].update(population=0, populationWithMoveIn=0, money=2_000_000_000)
    for group in b["services"].values():
        if isinstance(group, dict):
            group.update(dict.fromkeys(group, 0))
    b["services"]["electricity"].update(native_power or {})
    b["services"]["water"].update(capacities)
    b["budget"].update(totalIncome=0, totalExpenses=0, balance=0, income={}, expenses={})
    b["production"].update(count=0, resources=[], topDeficits=[], topSurpluses=[])
    b["notifications"].update(total=0, returned=0, countsByType={}, notifications=[])
    b["transit_lines"].update(totalMatches=0, returned=0, lines=[])
    b["zoning"].update(zonableCells=0, zonedCells=0, byZone={})
    b["labor"]["ageStructure"] = {"children": 0, "teens": 0, "adults": 0, "seniors": 0, "totalCitizens": 0}
    return bridge


class CityFactsCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.registry = self.dir / "verified.json"
        for change in (patch.object(city_facts, "REGISTRY_PATH", self.registry),
                       patch.object(city_facts_source, "APPROVAL_PATH", self.dir / "approval.json")):
            change.start()
            self.addCleanup(change.stop)

    def audit(self, snapshot, mode="unlimited", timeseries=None, **kwargs):
        return run_audit.run(data=snapshot, suite="full", mode_arg=mode, save_id="save-1", synthetic=False,
                             revision="1", state_profile=self.dir / "profile.json",
                             timeseries=timeseries or self.dir / "none.jsonl", out_dir=self.dir / "out", **kwargs)

    def confirm_all(self):
        """用一座有数据的城市对表；登记按版本生效，别的存档共用。"""
        reference = capture(FakeBridge(30, 30, 3, facts=facts_block()))[0]
        city_facts.confirm(reference, list(city_facts.sections(reference)), **CHECKED)

    def systems(self, buildings=30, **sections):
        """登记后跑城市系统体检，返回 {问题代码: 问题} 和提示代码。"""
        self.confirm_all()
        snapshot = capture(FakeBridge(buildings, 30, 3, facts=facts_block(**sections)))[0]
        result = audit_city_systems.audit(snapshot, mode="unlimited", city_log=self.dir / "none.md")
        return {i["code"]: i for i in result["issues"]}, {a["code"] for a in result["advisories"]}

    @staticmethod
    def blind(result):
        return {o["metric"] for o in result["observability"] if o["status"] == BLIND}


class RegistryTests(CityFactsCase):
    def snapshot(self, **sections):
        snapshot = capture(FakeBridge(30, 30, 3, facts=facts_block(**sections)))[0]
        # 假桥样本带瓶颈，体检会按读数直接判交通异常；这组只验桥接读数和人工盲区。
        snapshot["traffic"]["bottlenecks"] = {"count": 0, "lanes": 0, "items": []}
        return snapshot

    def test_readings_clear_blind_spots_only_after_a_human_comparison(self):
        snapshot = self.snapshot()
        before = {o["metric"]: o for o in self.audit(snapshot)["observability"]}
        self.assertEqual(before["garbage_processing_backlog"]["status"], BLIND)
        self.assertEqual(before["garbage_processing_backlog"]["bridge_reading"]["garbage.processingRate"], 9000)
        self.assertEqual(before["garbage_processing_backlog"]["bridge_unconfirmed_sections"], ["garbage"])

        record = city_facts.confirm(snapshot, ["garbage"], **CHECKED)["sections"]["garbage"]
        self.assertEqual((record["checked_by"], record["evidence"]), ("市长", "截图 1"))
        with self.assertRaises(ValueError):
            city_facts.confirm(snapshot, ["garbage"], checked_by="市长", evidence=" ")
        self.confirm_all()
        winter = next(o for o in self.audit(snapshot)["observability"] if o["metric"] == "winter_peak_solar_split")
        self.assertIn("climate.year.electricityMultiplierPeak", winter["derived_inputs"])
        self.registry.unlink()
        city_facts.confirm(snapshot, ["garbage"], **CHECKED)
        after = {o["metric"]: o["status"] for o in self.audit(snapshot)["observability"]}
        self.assertEqual(after["garbage_processing_backlog"], city_facts.OBSERVED)
        self.assertEqual(after["education_capacity_enrollment"], BLIND)

    def test_values_the_engine_does_not_have_stay_manual(self):
        self.confirm_all()
        self.assertEqual(self.blind(self.audit(self.snapshot())), {
            "traffic_v_c_queue_lanes_speed", "transit_daily_riders_capacity", "freight_flow_paths",
            "zoning_landuse_polygons", "substation_loads_hv_ring_40mw", "infrastructure_skeleton_flags",
            "maintenance_cost_exact", "aquifer_fertile_fishing_zones"})

    def test_game_or_bridge_update_revokes_the_confirmation(self):
        self.confirm_all()
        for key, value in (("gameVersion", "1.7.1f1"), ("bridgeVersion", "0.9.0-searoc.3")):
            updated = self.snapshot()
            updated["city_facts"][key] = value
            self.assertIn("garbage_processing_backlog", self.blind(self.audit(updated)))

    def test_every_number_the_rules_use_is_on_the_comparison_table(self):
        shown = {f"{section}.{path}" for section, _, _, path, _ in city_facts._table_rows()}
        listed = {row["section"] for row in city_facts.comparison_table(self.snapshot())}
        for paths in city_facts.METRIC_EVIDENCE.values():
            for path in paths:
                value = city_facts._at(city_facts.sections(self.snapshot()), path)
                self.assertTrue(path in shown or isinstance(value, (list, dict)) and path.split(".")[0] in listed, path)

    def test_readings_that_prove_nothing_cannot_be_registered(self):
        zero = self.snapshot(electricity=power(0, 0), companies={"bySector": {}})
        failed = self.snapshot()
        failed["city_facts"]["sections"]["garbage"] = {"ok": False, "error": "InvalidOperationException: x"}
        for snapshot, names in ((zero, ["electricity"]), (zero, ["companies"]), (failed, ["garbage"]), (zero, ["all"]),
                                (zero, []), ({**self.snapshot(), "synthetic": True}, ["garbage"])):
            with self.assertRaises(ValueError):
                city_facts.confirm(snapshot, names, **CHECKED)
        self.assertFalse(self.registry.exists())

    def test_a_damaged_registry_counts_as_not_registered(self):
        self.confirm_all()
        self.registry.write_text(self.registry.read_text(encoding="utf-8")[:50], encoding="utf-8")
        result = self.audit(self.snapshot())
        self.assertIn("garbage_processing_backlog", self.blind(result))
        self.assertIn("移走后重新对表", result["bridge_registry_error"])
        with self.assertRaises(ValueError):
            city_facts.confirm(self.snapshot(), ["garbage"], **CHECKED)

    def test_truncated_lists_are_not_evidence(self):
        self.confirm_all()
        cut = {"topSources": {**rows(at(1)), "totalMatches": 900, "truncated": True}}
        self.assertIn("pollution_source_inventory", self.blind(self.audit(self.snapshot(pollutionSources=cut))))

    def test_a_save_that_has_not_run_since_loading_is_not_evidence(self):
        facts = {**facts_block(), "stalenessWarning": "only 3 frames simulated since this save was loaded"}
        snapshot, receipt = capture(FakeBridge(30, 30, 3, facts=facts))
        self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
        self.assertIn("city_facts", receipt["problems"][0])
        self.assertEqual(city_facts.observe(snapshot), {})
        with self.assertRaises(ValueError):
            city_facts.confirm(snapshot, ["garbage"], **CHECKED)

    def test_readings_from_another_frame_are_rejected(self):
        snapshot = self.snapshot()
        snapshot["city_facts"]["frameIndex"] = 4000
        errors = validate_snapshot_schema.validate(snapshot, scope="full")["errors"]
        self.assertTrue(any("frameIndex" in e for e in errors), errors)


def panel_view(**values):
    return {"ok": True, "refreshed": True, "panelOpen": False, "values": values, "missing": {}}


def level(name, students, capacity, eligible):
    return {"level": name, "students": students, "capacity": capacity, "eligible": eligible}


# 一座能自动对账的城市：Facts 一侧按 RequestHandlers.Facts.*.cs 的字段写，面板一侧按界面收到的绑定值另写一份。
CITY = {
    "population": {"births": 40, "deaths": 30, "movedIn": 90, "movedAway": 0},
    "education": {"levels": [level("elementary", 300, 500, 3100), level("highSchool", 90, 200, 95),
                             level("college", 20, 0, 21), level("university", 0, 0, 0)]},
    "garbage": {**garbage(120_000, 90_000.0, stored=700_000, capacity=2_000_000), "facilities": rows(
        at(1, stored=700_000, efficiencyPercent=100.0))},
    "happiness": {"averageHappiness": 60, "factors": [{"factor": "Leisure", "value": 3.4}, {"factor": "Tax", "value": -0.4}]},
    "parking": {"parkedCars": 120, "capacity": 400, "usagePercent": 30.0, "facilitiesWithoutFixedSlots": 0},
    "transit": {"passengersByMode": [{"mode": "Bus", "citizensPerMonth": 800, "touristsPerMonth": 20},
                                     {"mode": "Subway", "citizensPerMonth": 0, "touristsPerMonth": 0}]},
    "trade": {"panelTopImportTotal": 1000, "panelTopExportTotal": 500, "resources": [
        {"resource": "Food", "monthlyImport": 1000, "monthlyExport": 0, "importSharePercent": 20.0,
         "panelImportPercent": 100.0, "panelExportPercent": 0.0},
        {"resource": "Wood", "monthlyImport": 0, "monthlyExport": 500, "importSharePercent": 0.0,
         "panelImportPercent": 0.0, "panelExportPercent": 100.0}]},
    "companies": {"bySector": {"office": {"companies": 20, "averageProfitabilityRaw": 130.0, "unprofitablePercent": 5.0}}},
}
VIEWS = {
    "toolbar": {**panel_view(**{"toolbarBottom.unlimitedMoney": True}), "refreshed": False},
    "milestone": {**panel_view(**{"milestone.unlockAll": True}), "refreshed": False},
    "climate": {**panel_view(**{"climate.temperature": 12.04, "climate.seasonName": "Spring"}), "refreshed": False},
    "cityInfo": {**panel_view(**{"cityInfo.happiness": 60, "cityInfo.happinessFactors": [{"factor": "Leisure", "weight": 3}]}),
                 "refreshed": False},
    "population": panel_view(**{"populationInfo.birthRate": 40, "populationInfo.deathRate": 30,
                                "populationInfo.movedIn": 90, "populationInfo.movedAway": 0}),
    "garbage": panel_view(**{"garbageInfo.productionRate": 120_000.0, "garbageInfo.processingRate": 90_000.3,
                             "garbageInfo.storedGarbage": 700_000, "garbageInfo.capacity": 2_000_000}),
    "workplaces": panel_view(**{"workplaces.workplaces": 1000, "workplaces.employees": 900}),
    "education": panel_view(**{f"educationInfo.{name}{key}": value for name, row in (
        ("elementary", (300, 500, 3103)), ("highSchool", (90, 200, 97)), ("college", (20, 0, 21)), ("university", (0, 0, 0)))
        for key, value in zip(("StudentCount", "Capacity", "Eligible"), row)}),
    "roads": panel_view(**{"roadsInfo.parkedCars": 120, "roadsInfo.parkingCapacity": 400.0}),
    "transport": {**panel_view(**{"transportInfo.summaries": {"cargoSummaries": [], "passengerSummaries": [
        {"id": "Subway", "citizenCount": 0, "touristCount": 0}, {"id": "Bus", "citizenCount": 800, "touristCount": 20}]}}),
        "refreshed": False},
    "outsideConnections": panel_view(**{
        "outsideInfo.topImportNames": ["ResourceFood", "ResourceWood"], "outsideInfo.topImportData": {"values": [1000, 0], "total": 1000},
        "outsideInfo.topExportNames": ["ResourceWood", "ResourceFood"], "outsideInfo.topExportData": {"values": [500, 0], "total": 500}}),
    "company": {**panel_view(**{"companyInfoview.officeProfitability": {"min": 0, "max": 255, "current": 130.04}}), "refreshed": False},
}
BATCH = {"settings", "population", "education", "workplaces", "happiness", "parking", "transit"}


class ReconcileCase(CityFactsCase):
    @classmethod
    def setUpClass(cls):
        cls.base = capture(FakeBridge(5, 5, 1, facts=facts_block(**CITY), panels={
            **{k: v for k, v in facts_block().items() if k != "sections"}, "views": VIEWS,
            "resourceIds": {"ResourceFood": "Food", "ResourceWood": "Wood"}}))[0]

    def city(self, facts=None, views=None):
        """facts 与 views 各给 {名称: 要改的字段}；路径用点分隔。"""
        snapshot = copy.deepcopy(self.base)
        for name, change in (facts or {}).items():
            for path, value in change.items():
                *parents, last = path.split(".")
                target = snapshot["city_facts"]["sections"][name]["data"]
                for key in parents:
                    target = target[key]
                target[last] = value
        for name, change in (views or {}).items():
            snapshot["panel_readings"]["views"][name]["values"].update(change)
        return snapshot

    @staticmethod
    def status(snapshot, section, label):
        found = [r for r in city_facts.reconcile(snapshot)["rows"] if (r["section"], r["label"]) == (section, label)]
        assert len(found) == 1, (section, label, found)
        return found[0]

    def cli(self, *args):
        text = io.StringIO()
        with redirect_stdout(text):
            code = city_facts.main(list(args))
        return code, json.loads(text.getvalue())

    def write(self, name, data):
        target = self.dir / name
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(target)


class ReconcileTests(ReconcileCase):
    def test_every_static_row_has_a_rule_and_a_new_row_never_passes_by_default(self):
        found = {}
        for row in city_facts._table_rows():
            check = city_facts._PANEL_CHECKS[f"{row[0]}.{row[3]}"]
            key = check if isinstance(check, str) else getattr(check, "origin", "图标")
            found[key] = found.get(key, 0) + 1
        # 方案第 3.1 节逐行核过界面绑定：54 行里 33 行可对，停车拆成两行后是 34 行；另有 6 行和图标个数比。
        self.assertEqual((found["S"], found["R"], found["图标"], sum(found.values())), (19, 15, 6, 55))
        rows_now = city_facts._table_rows()
        added = [*rows_now, ("population", "人口信息视图", "新加的一行", "births", str)]
        with patch.object(city_facts, "_table_rows", lambda: added), \
                patch.dict(city_facts._PANEL_CHECKS), patch.dict(city_facts._ROW_CHECKS):
            del city_facts._PANEL_CHECKS["population.births"], city_facts._ROW_CHECKS["education"]
            report = city_facts.reconcile(self.base)
        reasons = {(r["section"], r["label"]): (r["status"], r["reason"]) for r in report["rows"]}
        for key in (("population", "新加的一行"), ("education", "elementary")):
            self.assertEqual(reasons[key], ("unavailable", "NO_RULE"))
        self.assertFalse(report["sections"]["population"]["registrable"] or report["sections"]["education"]["registrable"])

    def test_only_sections_that_match_in_full_may_be_registered_in_a_batch(self):
        report = city_facts.reconcile(self.base)
        self.assertEqual({n for n, s in report["sections"].items() if s["registrable"]}, BATCH)
        self.assertEqual([r for r in report["rows"] if r["status"] == "mismatch"], [])
        self.assertEqual((report["sections"]["garbage"]["match"], report["sections"]["garbage"]["unavailable"]), (4, 2))
        self.assertTrue(report["sections"]["garbage"]["blockers"])
        self.assertFalse(city_facts.reconcile({**self.base, "synthetic": True})["sections"]["population"]["registrable"])
        self.assertFalse(self.registry.exists())

    def test_numbers_are_compared_within_the_stated_tolerance_only(self):
        for section, label, view, binding, value, expected in (
                ("workplaces", "岗位", "workplaces", "workplaces.workplaces", 1001, "mismatch"),
                ("garbage", "每月处理能力", "garbage", "garbageInfo.processingRate", 90.0, "mismatch"),
                ("garbage", "每月处理能力", "garbage", "garbageInfo.processingRate", 90_009.0, "match"),
                ("garbage", "每月处理能力", "garbage", "garbageInfo.processingRate", 90_009.1, "mismatch"),
                ("climate", "当前温度（°C）", "climate", "climate.temperature", 12.1, "match"),
                ("climate", "当前温度（°C）", "climate", "climate.temperature", 12.2, "mismatch"),
                ("climate", "季节", "climate", "climate.seasonName", "Summer", "mismatch"),
                ("settings", "全部解锁", "milestone", "milestone.unlockAll", False, "mismatch"),
                ("settings", "全部解锁", "milestone", "milestone.unlockAll", 1, "unavailable"),
                ("education", "elementary", "education", "educationInfo.elementaryEligible", 3104, "mismatch"),
                ("education", "elementary", "education", "educationInfo.elementaryStudentCount", 301, "mismatch"),
                ("transit", "Bus", "transport", "transportInfo.summaries",
                 {"passengerSummaries": [{"id": "Bus", "citizenCount": 800, "touristCount": 21},
                                         {"id": "Subway", "citizenCount": 0, "touristCount": 0}]}, "mismatch"),
                ("companies", "office", "company", "companyInfoview.officeProfitability", {"current": 130.1}, "mismatch")):
            snapshot = self.city(views={view: {binding: value}})
            self.assertEqual(self.status(snapshot, section, label)["status"], expected, (label, value))
            if expected != "match":
                self.assertFalse(city_facts.reconcile(snapshot)["sections"][section]["registrable"], label)

    def test_a_reading_that_is_missing_on_either_side_is_never_a_match(self):
        renamed, failed, stale = self.city(), self.city(), self.city()
        del renamed["panel_readings"]["views"]["population"]["values"]["populationInfo.birthRate"]
        failed["panel_readings"]["views"]["workplaces"] = {"ok": False, "error": "InvalidOperationException: x"}
        stale["panel_readings"]["views"]["workplaces"]["refreshed"] = False  # 面板关着又没刷新，读到的是旧值
        for name, snapshot, section, label, reason in (
                ("绑定改名", renamed, "population", "出生", "BINDING_MISSING"),
                ("视图失败", failed, "workplaces", "岗位", "VIEW_FAILED"),
                ("没有刷新", stale, "workplaces", "在岗", "VIEW_FAILED"),
                ("桥漏读一项", self.city({"population": {"movedIn": None}}), "population", "迁入", "FACT_MISSING"),
                ("桥少一级学校", self.city({"education": {"levels": CITY["education"]["levels"][:3]}}),
                 "education", "university", "FACT_MISSING"),
                ("公交方式配不上", self.city({"transit": {"passengersByMode": [
                    {"mode": "Metro", "citizensPerMonth": 5, "touristsPerMonth": 0}]}}), "transit", "Metro", "BINDING_MISSING"),
                ("桥漏了一种公交", self.city({"transit": {"passengersByMode": CITY["transit"]["passengersByMode"][1:]}}),
                 "transit", "Bus", "FACT_MISSING")):
            row = self.status(snapshot, section, label)
            self.assertEqual((row["status"], row["reason"]), ("unavailable", reason), name)
            sections = city_facts.reconcile(snapshot)["sections"]
            self.assertFalse(sections[section]["registrable"], name)
            self.assertEqual({n for n, s in sections.items() if s["registrable"]}, BATCH - {section}, name)
        self.assertIn("InvalidOperationException", self.status(failed, "workplaces", "岗位")["hint"])

    def test_zeroes_that_agree_prove_nothing(self):
        for section, facts, views in (
                ("population", {"births": 0, "deaths": 0}, {"population": {"populationInfo.birthRate": 0, "populationInfo.deathRate": 0}}),
                ("parking", {"parkedCars": 0, "capacity": 0}, {"roads": {"roadsInfo.parkedCars": 0, "roadsInfo.parkingCapacity": 0.0}})):
            result = city_facts.reconcile(self.city({section: facts}, views))["sections"][section]
            self.assertEqual((result["mismatch"], result["unavailable"], result["registrable"]), (0, 0, False), section)

    def test_landfill_total_that_the_panel_counts_twice_is_reported_with_the_reason(self):
        two = rows(*(at(i, stored=s, efficiencyPercent=100.0, longTermStorage=True) for i, s in ((1, 700_000), (2, 300_000))))
        facts ={"garbage": {"landfill.stored": 1_000_000, "facilities": two}}
        row = self.status(self.city(facts, {"garbage": {"garbageInfo.storedGarbage": 1_700_000}}), "garbage", "填埋已用")
        self.assertEqual(row["status"], "mismatch")
        self.assertIn("重复", row["hint"])
        self.assertEqual({k: row["parts"][0][k] for k in ("fact", "panel", "binding", "tolerance")}, {
            "fact": 1_000_000, "panel": 1_700_000, "binding": "garbageInfo.storedGarbage", "tolerance": 100})
        # 只有一座时面板不会重复累加，这个理由解释不了差额；面板偏小时也一样。
        alone = self.status(self.city(views={"garbage": {"garbageInfo.storedGarbage": 1_400_000}}), "garbage", "填埋已用")
        less = self.status(self.city(facts, {"garbage": {"garbageInfo.storedGarbage": 900_000}}), "garbage", "填埋已用")
        self.assertEqual([(r["status"], r["hint"]) for r in (alone, less)], [("mismatch", None)] * 2)

    def test_happiness_factors_allow_for_rounding_and_the_ten_row_cut(self):
        def case(factors, shown):
            snapshot = self.city({"happiness": {"factors": [{"factor": k, "value": v} for k, v in factors.items()]}},
                                 {"cityInfo": {"cityInfo.happinessFactors": [{"factor": k, "weight": w} for k, w in shown.items()]}})
            return {r["label"]: r["status"] for r in city_facts.reconcile(snapshot, ["happiness"])["rows"] if r["label"] != "平均幸福度"}

        ten = {f"F{i}": 20.0 - i for i in range(9)}
        shown = {k: round(v) for k, v in ten.items()}
        for name, factors, panel, label, expected in (
                ("取整", {"Leisure": 2.5}, {"Leisure": 2}, "Leisure", "match"),
                ("差一点", {"Leisure": 2.5}, {"Leisure": 4}, "Leisure", "mismatch"),
                ("取整为零被隐藏", {"Leisure": 3.0, "Tax": 0.5}, {"Leisure": 3}, "Tax", "match"),
                ("该显示却没显示", {"Leisure": 3.0, "Tax": -2.0}, {"Leisure": 3}, "Tax", "mismatch"),
                ("并列第十被截断", {**ten, "Tie": 1.5}, {**shown, "Other": 2}, "Tie", "unavailable"),
                ("满十项但不该被截断", {**ten, "Tie": 9.0}, {**shown, "Other": 2}, "Tie", "mismatch"),
                ("面板多一项", {"Leisure": 3.0}, {"Leisure": 3, "Crime": -1}, "Crime", "mismatch")):
            self.assertEqual(case(factors, panel)[label], expected, name)

    def test_trade_rows_pair_by_the_games_own_names(self):
        self.assertEqual(self.status(self.base, "trade", "出口 Wood")["status"], "match")
        # 进口行还有“占本城用量”，没有面板，对上其余数字也只能算取不到。
        imported = self.status(self.base, "trade", "进口 Food")
        self.assertEqual((imported["status"], imported["reason"]), ("unavailable", "NO_PANEL"))
        self.assertEqual([p["status"] for p in imported["parts"]], ["match", "match", "match", "unavailable"])
        unmapped = self.city()
        del unmapped["panel_readings"]["resourceIds"]["ResourceWood"]
        for name, snapshot, label, expected in (
                ("数量不同", self.city(views={"outsideConnections": {"outsideInfo.topExportData": {"values": [400, 0], "total": 500}}}),
                 "出口 Wood", "mismatch"),
                ("合计不同", self.city(views={"outsideConnections": {"outsideInfo.topExportData": {"values": [500, 9], "total": 509}}}),
                 "出口 Wood", "mismatch"),
                ("没有映射", unmapped, "出口 Wood", "unavailable"),
                ("面板多一项", self.city(views={"outsideConnections": {"outsideInfo.topImportData": {"values": [1000, 7], "total": 1007}}}),
                 "进口 Wood", "mismatch"),
                ("名称和数量条数不同", self.city(views={"outsideConnections": {"outsideInfo.topExportNames": ["ResourceWood"]}}),
                 "出口 Wood", "unavailable")):
            self.assertEqual(self.status(snapshot, "trade", label)["status"], expected, name)

    def test_parking_shows_two_counts_that_hold_with_kerbside_lots_too(self):
        self.assertEqual([r[2] for r in city_facts._table_rows() if r[0] == "parking"], ["停放车辆", "停车位"])
        kerb = {"parkedCars": 150, "capacity": 400, "usagePercent": 30.0, "facilitiesWithoutFixedSlots": 1}
        for facts, cars, expected in ((CITY["parking"], 120, "match"), (kerb, 150, "match"), (kerb, 120, "mismatch")):
            snapshot = self.city({"parking": facts}, {"roads": {"roadsInfo.parkedCars": cars}})
            self.assertEqual((self.status(snapshot, "parking", "停放车辆")["status"],
                              self.status(snapshot, "parking", "停车位")["status"]), (expected, "match"))

    def test_blocks_that_are_not_the_same_paused_moment_are_refused_outright(self):
        cases = [(block, {key: value}) for key, value in (
            ("gameVersion", "1.7.1f1"), ("bridgeVersion", "0.9.0-searoc.9"), ("cityName", "别的城市"), ("frameIndex", 5001),
            ("framesSinceLoad", 9001), ("simulationPaused", False), ("stalenessWarning", "only 3 frames"), ("schemaVersion", 2))
            for block in ("city_facts", "panel_readings")]
        for block, change in cases:
            snapshot = self.city()
            snapshot[block].update(change)
            with self.assertRaises(ValueError, msg=(block, change)):
                city_facts.reconcile(snapshot)
        both = self.city()
        for block in ("city_facts", "panel_readings"):
            del both[block]["framesSinceLoad"]  # 两边都没有不等于相同
        for snapshot in (both, {k: v for k, v in self.base.items() if k != "panel_readings"}):
            with self.assertRaises(ValueError):
                city_facts.reconcile(snapshot)
        with self.assertRaises(ValueError):
            city_facts.reconcile(self.base, ["popluation"])

    def test_command_line_reports_counts_and_folds_what_already_matches(self):
        out, evidence = self.dir / "清单.md", self.dir / "对账.json"
        clean = self.write("clean.json", self.base)
        code, receipt = self.cli("reconcile", "--input", clean, "--out", str(out), "--evidence-out", str(evidence))
        self.assertEqual((code, set(receipt["registrable"])), (0, BATCH))
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("| 迁入 |", text)
        self.assertIn("| 垃圾积压的楼 |", text)
        self.assertEqual(text.count("单位抽看"), 1)
        self.assertEqual(json.loads(evidence.read_text(encoding="utf-8")), json.loads(json.dumps(city_facts.reconcile(self.base))))
        off = self.write("off.json", self.city(views={"workplaces": {"workplaces.workplaces": 1001}}))
        code, receipt = self.cli("reconcile", "--input", off, "--out", str(out), "--evidence-out", str(evidence))
        self.assertEqual((code, receipt["mismatches"]), (1, ["workplaces｜岗位"]))
        self.assertIn("1,001", out.read_text(encoding="utf-8"))
        moved = self.city()
        moved["panel_readings"]["frameIndex"] = 5001
        fresh = self.dir / "不该出现.json"
        code, receipt = self.cli("reconcile", "--input", self.write("moved.json", moved), "--evidence-out", str(fresh))
        self.assertEqual((code, receipt["ok"], fresh.exists(), self.registry.exists()), (2, False, False, False))


class IconTests(ReconcileCase):
    """数图标的行和 /city/notifications 比；那边是逐个数图标实体，和计数器互相独立。"""
    def icons(self, counts, facts=None, **block):
        snapshot = self.city(facts)
        snapshot["notifications"] = {"total": sum(counts.values()), "unknownPrefabCount": 0, "countsByType": counts, **block}
        return snapshot

    def test_every_icon_row_must_equal_its_own_icon_count(self):
        for section, field, label, icon in (
                ("water", "buildingsWithoutWater", "缺水的楼", "Water Notification"),
                ("water", "buildingsWithDirtyWater", "脏水的楼", "Dirty Water"),
                ("water", "buildingsWithSewageBackup", "污水倒灌的楼", "Sewage Notification"),
                ("garbage", "uncollected.buildingsOverWarning", "垃圾积压的楼", "Garbage Notification"),
                ("housing", "highRent.buildingsWithWarning", "高租金的住宅楼", "Rent Too High"),
                ("housing", "abandonedBuildings", "弃置的住宅楼", "Abandoned")):
            extra = {"abandonedNonResidentialBuildings": 0} if field == "abandonedBuildings" else {}
            for shown, expected in ((3, "match"), (2, "mismatch"), (0, "mismatch")):
                counts = {"No Inputs": 9, **({icon: shown} if shown else {})}
                row = self.status(self.icons(counts, {section: {field: 3, **extra}}), section, label)
                self.assertEqual(row["status"], expected, (label, shown))

    def test_more_icons_than_the_reading_only_count_where_the_game_explains_them(self):
        fading = self.status(self.icons({"Water Notification": 4}, {"water": {"buildingsWithoutWater": 3}}), "water", "缺水的楼")
        self.assertEqual(fading["status"], "mismatch")
        self.assertIn("重新采集", fading["hint"])
        # 高租金图标也挂在非住宅楼上：多了说明不了什么，既不算对上也不算不符。
        rent = self.status(self.icons({"Rent Too High": 4}, {"housing": {"highRent.buildingsWithWarning": 3}}), "housing", "高租金的住宅楼")
        self.assertEqual((rent["status"], rent["reason"]), ("unavailable", "ICON_ONLY"))
        # 弃置图标减去弃置的非住宅楼；有楼读不出是不是住宅就不比。
        for others, expected in (({"abandonedNonResidentialBuildings": 2}, "match"), ({"abandonedNonResidentialBuildings": 1}, "mismatch"), ({}, "unavailable"),
                                 ({"abandonedNonResidentialBuildings": 2, "unknownPrefab": {}}, "unavailable"),
                                 ({"abandonedNonResidentialBuildings": 1, "unknownPrefab": {"abandonedBuildings": 1}}, "unavailable")):
            snapshot = self.icons({"Abandoned": 5}, {"housing": {"abandonedBuildings": 3, **others}})
            self.assertEqual(self.status(snapshot, "housing", "弃置的住宅楼")["status"], expected, others)

    def test_icon_counts_are_used_only_when_complete_and_from_the_same_frame(self):
        good = self.icons({"No Inputs": 9, "Water Notification": 3}, {"water": {"buildingsWithoutWater": 3}})
        self.assertEqual(self.status(good, "water", "缺水的楼")["status"], "match")
        moved = copy.deepcopy(good)
        moved["coverage"]["end_frame"] += 1
        missing_count = copy.deepcopy(good)
        del missing_count["notifications"]["unknownPrefabCount"]
        for name, snapshot in (("不是同一帧", moved), ("没有图标", {k: v for k, v in good.items() if k != "notifications"}),
                               ("个数不全", self.icons({"No Inputs": 9}, total=10)),
                               ("没读到未知个数", missing_count),
                               ("负数计数", self.icons({"No Inputs": -1, "Water Notification": 1})),
                               ("有不认识的图标", self.icons({"No Inputs": 9}, unknownPrefabCount=1))):
            row = self.status(snapshot, "water", "缺水的楼")
            self.assertEqual((row["status"], row["reason"]), ("unavailable", "ICON_UNREAD"), name)
        # 灵车图标要等久了才挂，个数对得上也不算。
        hearse = self.icons({"Hearse Notification": 2}, {"healthcare": {"deathcare.waitingForTransport": 2}})
        self.assertEqual(self.status(hearse, "healthcare", "等待灵车的遗体")["status"], "unavailable")

    def test_no_icons_and_a_zero_reading_prove_nothing_about_the_icon_name(self):
        snapshot = self.icons({"No Inputs": 9}, {"water": {"buildingsWithoutWater": 0}, "housing": {
            "abandonedBuildings": 0, "abandonedNonResidentialBuildings": 2}})
        row = self.status(snapshot, "water", "缺水的楼")
        self.assertEqual((row["status"], row["reason"]), ("unavailable", "ICON_ZERO"))
        # 图标都挂在非住宅楼上：图标名认得出来，减完是 0 就是真对上了。
        snapshot["notifications"] = {"total": 2, "unknownPrefabCount": 0, "countsByType": {"Abandoned": 2}}
        self.assertEqual(self.status(snapshot, "housing", "弃置的住宅楼")["status"], "match")
        snapshot["notifications"] = {"total": 0, "unknownPrefabCount": 0, "countsByType": {}}  # 非住宅楼该有的图标却没有
        self.assertEqual(self.status(snapshot, "housing", "弃置的住宅楼")["status"], "mismatch")

    def test_a_check_file_goes_stale_when_the_icons_change(self):
        report = city_facts.reconcile(self.icons({"No Inputs": 9}))
        self.assertNotEqual(report["blocks_sha256"], city_facts.reconcile(self.icons({"No Inputs": 8, "Water Notification": 1}))["blocks_sha256"])


class SourceCheckTests(ReconcileCase):
    """没有面板可比的行按游戏源码核对：默认不算数，开了也只认 same，桥代码或游戏一变就失效。"""
    HOUSING = "housing.total.homes"

    def setUp(self):
        super().setUp()
        verdict = {"verdict": "same", "bridge": "桥", "game": "游戏", "why": "一致"}
        self.table = {"checked": {"game_version": "1.7.0f1", "sections": {"housing": "h1", "population": "p1"}},
                      "rows": {self.HOUSING: dict(verdict), "housing.total.households": dict(verdict)},
                      "bridges": {"0.9.0-searoc.2": {"housing": "h1", "population": "p1", "workplaces": "w1"},
                                  "0.9.0-searoc.3": {"housing": "h1", "population": "p2", "workplaces": "w1"}}}
        path = self.dir / "table.json"
        self.save = lambda: path.write_text(json.dumps(self.table), encoding="utf-8")
        self.save()
        change = patch.object(city_facts_source, "TABLE_PATH", path)
        change.start()
        self.addCleanup(change.stop)
        self.snapshot = self.city({"housing": {"abandonedBuildings": 3, "abandonedNonResidentialBuildings": 0,
                                               "highRent.buildingsWithWarning": 2}})
        self.snapshot["notifications"] = {"total": 5, "unknownPrefabCount": 0, "countsByType": {"Abandoned": 3, "Rent Too High": 2}}

    def open(self, quote="没有面板的按源码核对就行", *extra):
        text = io.StringIO()
        with redirect_stdout(text):
            return city_facts_source.main(["open", "--quote", quote, "--date", "2026-12-26", *extra])

    def close(self):
        with redirect_stdout(io.StringIO()):
            city_facts_source.main(["close"])

    def register(self, snapshot, names):
        return city_facts.confirm_batch(snapshot, self.write("check.json", city_facts.reconcile(snapshot)), names, checked_by="市长")

    def on_bridge(self, version, snapshot=None):
        moved = copy.deepcopy(snapshot or self.snapshot)
        for block in ("city_facts", "panel_readings"):
            moved[block]["bridgeVersion"] = version
        return moved

    def test_it_is_closed_until_the_mayor_says_so_in_his_own_words(self):
        summary = city_facts.reconcile(self.snapshot)["sections"]["housing"]
        self.assertEqual((summary["registrable"], summary["registrable_with_source"]), (False, True))
        with self.assertRaises(ValueError):
            self.register(self.snapshot, ["housing"])
        for quote in ("", "TODO", "市长已同意"):
            self.assertEqual(self.open(quote), 2, quote)
        self.assertFalse(city_facts.reconcile(self.snapshot)["sections"]["housing"]["registrable"])
        # 手写的文件没有原话也不算开。
        city_facts_source.APPROVAL_PATH.write_text('{"quote": "", "date": "2026-12-26"}', encoding="utf-8")
        self.assertFalse(city_facts.reconcile(self.snapshot)["source_accepted"])
        self.assertTrue(city_facts_source.approval()[1])

    def test_explicit_refusals_cannot_open_the_source_check(self):
        for quote in ("不同意。", "请勿开启", "我不批准源码核对", "不能用源码核对",
                      "I do not approve source checks.", "Please don't enable source checks.", "No, keep it closed."):
            with self.subTest(quote=quote):
                self.assertEqual(self.open(quote), 2)
                self.assertFalse(city_facts_source.APPROVAL_PATH.exists())
                city_facts_source.APPROVAL_PATH.write_text(json.dumps({"quote": quote, "date": "2026-12-26"}), encoding="utf-8")
                self.assertEqual(city_facts_source.accepted(), set())
                self.close()
        self.assertEqual(self.open("可以；也算", "--own-totals"), 0)
        self.assertEqual(city_facts_source.accepted(), {"same", "own_total"})

    def test_open_and_close_require_a_fresh_audit_summary(self):
        for command in (["open", "--quote", "可以", "--date", "2026-12-26"], ["close"]):
            with redirect_stdout(io.StringIO()) as text:
                self.assertEqual(city_facts_source.main(command), 0)
            receipt = json.loads(text.getvalue())
            self.assertTrue(receipt["audit_refresh_required"])
            for word in ("record_metrics.py", "--profile full", "不能继续使用"):
                self.assertIn(word, receipt["next"])

    def test_open_registers_by_source_and_says_which_rows_rest_on_it(self):
        self.assertEqual(self.open(), 0)
        entry = self.register(self.snapshot, ["housing"])["sections"]["housing"]
        self.assertEqual((entry["method"], entry["source_keys"]), ("panel_and_source", [self.HOUSING, "housing.total.households"]))
        self.assertEqual(sorted(entry["row_basis"].values()), ["icon", "icon", "source", "source"])
        lock = json.loads((city_facts.REPO_ROOT / "docs" / "upstream-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(entry["bridge_source_tree"], lock["source_ports"]["cs2_city_facts"]["candidate_source_tree"])
        self.assertIn("housing", city_facts.confirmed_sections(self.snapshot))
        self.close()  # 关掉立刻失效
        self.assertNotIn("housing", city_facts.confirmed_sections(self.snapshot))

    def test_only_same_counts_and_a_mismatch_is_never_excused(self):
        self.open()
        for verdict in ("differs", "unknown", None):
            self.table["rows"][self.HOUSING]["verdict"] = verdict
            self.save()
            summary = city_facts.reconcile(self.snapshot)["sections"]["housing"]
            self.assertFalse(summary["registrable"] or summary["registrable_with_source"], verdict)
        self.table["rows"][self.HOUSING]["verdict"] = "same"
        self.save()
        off = copy.deepcopy(self.snapshot)
        off["notifications"] = {"total": 6, "unknownPrefabCount": 0, "countsByType": {"Abandoned": 4, "Rent Too High": 2}}
        blind = copy.deepcopy(self.snapshot)
        blind["city_facts"]["sections"]["housing"]["unknownPrefabCount"] = 2
        unobserved = copy.deepcopy(self.snapshot)
        del unobserved["city_facts"]["sections"]["housing"]["unknownPrefabCount"]
        gone = copy.deepcopy(self.snapshot)
        del gone["city_facts"]["sections"]["housing"]["data"]["total"]["households"]
        for name, snapshot in (("图标不符", off), ("有缺资产的楼", blind), ("资产未知计数缺失", unobserved), ("桥没读到", gone)):
            self.assertFalse(city_facts.reconcile(snapshot)["sections"]["housing"]["registrable"], name)

    def test_an_all_zero_icon_row_needs_its_own_verdict(self):
        self.open()
        self.snapshot["city_facts"]["sections"]["housing"]["data"]["abandonedBuildings"] = 0
        self.snapshot["notifications"] = {"total": 2, "unknownPrefabCount": 0, "countsByType": {"Rent Too High": 2}}
        self.assertFalse(city_facts.reconcile(self.snapshot)["sections"]["housing"]["registrable"])
        self.table["rows"]["housing.abandonedBuildings"] = dict(self.table["rows"][self.HOUSING])
        self.save()
        entry = self.register(self.snapshot, ["housing"])["sections"]["housing"]
        self.assertIn("housing.abandonedBuildings", entry["source_keys"])
        self.assertEqual(sorted(entry["row_basis"].values()), ["icon", "source", "source", "source"])

    def test_totals_the_bridge_made_up_need_a_separate_yes(self):
        self.table["rows"][self.HOUSING]["verdict"] = "own_total"
        self.save()
        self.open()
        summary = city_facts.reconcile(self.snapshot)["sections"]["housing"]
        self.assertEqual((summary["registrable"], summary["registrable_with_source"], summary["registrable_with_own_totals"]),
                         (False, False, True))
        self.open("合计是桥自己加的也算", "--own-totals")
        entry = self.register(self.snapshot, ["housing"])["sections"]["housing"]
        self.assertEqual(sorted(entry["row_basis"].values()), ["icon", "icon", "source", "source_own_total"])
        self.assertIn("housing", city_facts.confirmed_sections(self.snapshot))
        self.open()  # 市长收回这一类，靠它的登记跟着失效
        self.assertNotIn("housing", city_facts.confirmed_sections(self.snapshot))
        # 同一行里还有更差的结论时，own_total 不能把它遮住。
        parts = [city_facts._part(name, 1, reason="NO_PANEL") for name in "ab"]
        known = {"a": {"verdict": "own_total"}, "b": {"verdict": "differs"}}
        self.assertEqual(city_facts._source_check(parts, [("a",), ("b",)], known)["verdict"], "differs")

    def test_a_source_registration_never_replaces_a_manual_one(self):
        city_facts.confirm(self.snapshot, ["housing"], checked_by="市长", evidence="shot.png")
        self.open()
        entries = self.register(self.snapshot, [])["sections"]
        self.assertEqual((entries["housing"]["method"], entries["housing"]["evidence"]), ("manual", "shot.png"))
        self.assertIn("population", entries)
        with self.assertRaises(ValueError):
            self.register(self.snapshot, ["housing"])
        self.close()
        self.assertIn("housing", city_facts.confirmed_sections(self.snapshot))

    def test_a_known_bridge_version_is_never_given_another_fingerprint(self):
        def write(version, sections):
            with patch.object(city_facts_source, "tree_fingerprints", return_value=(version, sections)), \
                    redirect_stdout(io.StringIO()) as text:
                code = city_facts_source.main(["fingerprints", "--tree", "x", "--write"])
            return code, json.loads(text.getvalue())
        same = self.table["bridges"]["0.9.0-searoc.2"]
        self.assertEqual(write("0.9.0-searoc.2", same)[0], 0)
        code, receipt = write("0.9.0-searoc.2", {**same, "housing": "h2"})
        self.assertEqual((code, receipt["ok"]), (2, False))
        self.assertIn("housing", receipt["error"])
        self.assertEqual(city_facts_source.table()["bridges"], self.table["bridges"])
        self.assertEqual(write("0.9.0-searoc.4", {"housing": "h2"})[0], 0)
        self.assertEqual(city_facts_source.fingerprint("0.9.0-searoc.4", "housing"), "h2")

    def test_verdicts_follow_the_code_and_the_game_not_the_bridge_version(self):
        self.open()
        self.register(self.snapshot, ["housing", "population"])
        # 桥换版本：算住房的代码没变，仍有效；算人口的变了，失效。没登记过指纹的版本一律失效。
        self.assertEqual(city_facts.confirmed_sections(self.on_bridge("0.9.0-searoc.3")), {"housing"})
        self.assertTrue(city_facts.reconcile(self.on_bridge("0.9.0-searoc.3"))["sections"]["housing"]["registrable"])
        self.assertEqual(city_facts.confirmed_sections(self.on_bridge("0.9.0-searoc.9")), set())
        game = copy.deepcopy(self.snapshot)
        for block in ("city_facts", "panel_readings"):
            game[block]["gameVersion"] = "1.8.0f1"
        self.assertEqual(city_facts.confirmed_sections(game), set())
        self.assertFalse(city_facts.reconcile(game)["sections"]["housing"]["registrable"])
        # 结论后来改成不一致，已有登记跟着失效。
        self.table["rows"][self.HOUSING]["verdict"] = "differs"
        self.save()
        self.assertEqual(city_facts.confirmed_sections(self.snapshot), {"population"})

    def test_an_old_registration_carries_over_only_while_open(self):
        self.register(self.snapshot, ["population", "workplaces"])
        moved = self.on_bridge("0.9.0-searoc.3")
        self.assertEqual(city_facts.confirmed_sections(moved), set())
        self.open()
        self.assertEqual(city_facts.confirmed_sections(moved), {"workplaces"})

    def test_source_check_keeps_wind_direction_manual(self):
        table = city_facts.REPO_ROOT / "docs" / "city-facts-source-check.json"
        with patch.object(city_facts_source, "TABLE_PATH", table):
            self.open("按已核源码处理，合计也算", "--own-totals")
            doc = city_facts_source.table()
            snapshot = self.on_bridge("0.9.0-searoc.19")
            for block in ("city_facts", "panel_readings"):
                snapshot[block]["gameVersion"] = doc["checked"]["game_version"]
            report = city_facts.reconcile(snapshot, ["climate"])
        row = next(row for row in report["rows"]
                   if row["parts"][0]["name"] == "averageSurfaceWind.towardDegrees")
        self.assertEqual((row["status"], row["reason"], row["source"]["verdict"]), ("unavailable", "ICON_ONLY", "unchecked"))
        self.assertFalse(report["sections"]["climate"]["registrable"])

    def test_current_pollution_section_requires_complete_asset_evidence(self):
        table = city_facts.REPO_ROOT / "docs" / "city-facts-source-check.json"
        with patch.object(city_facts_source, "TABLE_PATH", table):
            self.open()
            snapshot = self.on_bridge("0.9.0-searoc.19")
            for block in ("city_facts", "panel_readings"):
                snapshot[block]["gameVersion"] = city_facts_source.table()["checked"]["game_version"]
            self.register(snapshot, ["pollutionSources"])
            metric = "pollution_source_inventory"
            self.assertEqual(city_facts.observe(snapshot)[metric]["unconfirmed_sections"], [])
            section = snapshot["city_facts"]["sections"]["pollutionSources"]
            for unknown in (1, None, False, -1):
                section["unknownPrefabCount"] = unknown
                with self.subTest(unknown=unknown):
                    self.assertEqual(city_facts.observe(snapshot)[metric]["unconfirmed_sections"], ["pollutionSources"])
                    view = {}
                    city_facts.apply(view, snapshot)
                    self.assertNotIn("pollution_sources", view)
            del section["unknownPrefabCount"]
            self.assertEqual(city_facts.observe(snapshot)[metric]["unconfirmed_sections"], ["pollutionSources"])

    def test_legacy_manual_confirmation_can_read_a_section_without_the_count(self):
        self.register(self.snapshot, ["population"])
        del self.snapshot["city_facts"]["sections"]["population"]["unknownPrefabCount"]
        self.assertIn("population", city_facts.confirmed_sections(self.snapshot))


class SourceTableTests(unittest.TestCase):
    """仓库里那份结论表，以及桥代码指纹的算法。"""

    def test_the_table_covers_every_row_without_a_panel_and_the_newest_bridge(self):
        doc = city_facts_source.table()
        icons = {key: check.name for key, check in city_facts._PANEL_CHECKS.items() if isinstance(check, city_facts._Icon)}
        static = {key for key, check in city_facts._PANEL_CHECKS.items() if isinstance(check, str)} | set(icons)
        # 风向箭头留给人看，没有源码结论。
        self.assertEqual(static - set(doc["rows"]), {"climate.averageSurfaceWind.towardDegrees"})
        self.assertLessEqual({f"{s}.{f}" for s, fields in city_facts._SOURCE_FIELDS.items() for f in fields}, set(doc["rows"]))
        self.assertEqual({key for key, name in icons.items() if f"（{name}）" not in doc["rows"][key]["game"]}, set())
        for key, row in doc["rows"].items():
            self.assertIn(row["verdict"], city_facts._GRADES[2:], key)
            self.assertTrue(row["bridge"] and row["game"] and row["why"], key)
        checked = doc["checked"]
        self.assertEqual(checked["sections"], {s: doc["bridges"][checked["bridge_version"]][s] for s in checked["sections"]})
        lock = json.loads((city_facts.REPO_ROOT / "docs" / "upstream-lock.json").read_text(encoding="utf-8"))
        newest = [port["bridge_version"] for port in lock["source_ports"].values() if "bridge_version" in port][-1]
        # 源码树换了而版本号没换，结论就不知道是核对哪一份的了。
        self.assertEqual(checked["bridge_source_tree"], city_facts_source.source_tree(checked["bridge_version"]))
        self.assertIn(newest, doc["bridges"], "桥出了新版本：跑 city_facts_source.py fingerprints --tree <源码> --write")

    def test_bridge_19_and_20_preserve_all_24_facts_fingerprints(self):
        bridges = city_facts_source.table()["bridges"]
        baseline = bridges["0.9.0-searoc.8"]
        self.assertEqual(len(baseline), 24)
        for version in ("0.9.0-searoc.19", "0.9.0-searoc.20"):
            with self.subTest(version=version):
                self.assertEqual(bridges[version], baseline)

    def test_numbers_the_game_counts_differently_or_not_at_all_are_not_called_the_same(self):
        rows = city_facts_source.table()["rows"]
        # 车道：游戏不去掉自行车道和停靠湾；覆盖栋数：“大于 0 就算”是桥定的门槛；
        # 入住户数：全城合计是桥加的，游戏的空置只计挂牌的楼，总套数减空置推不出它。
        self.assertEqual({key: rows[key]["verdict"] for key in ("roadTypes.types.carLanes", "roadTypes.types.speedLimitKmh",
                                                                "serviceCoverage.services", "housing.total.households")},
                         {"roadTypes.types.carLanes": "differs", "roadTypes.types.speedLimitKmh": "same",
                          "serviceCoverage.services": "own_total", "housing.total.households": "own_total"})

    def tree(self, **change):
        parts = {"version": "0.9.0-x.1", "helper": "a + b", "other": "1", "note": "", "extension": "x * 2", **change}
        with tempfile.TemporaryDirectory() as temp:
            for name, text in (
                    ("Mod.cs", 'namespace N { public class Mod { public const string Version = "%(version)s"; } }'),
                    ("Ext.cs", "namespace N { static class Ext { public static int Twice(this int x) => %(extension)s; } }"),
                    ("Facts.cs", """namespace N { public sealed partial class RequestHandlers {
                        // %(note)s
                        private readonly (int First, int Second) m_Pair = (1, 2);
                        partial void RegisterMainFacts() {
                            AddFacts("water", "p", "s", ReadWater);
                            AddFacts("power", "p", "s", ReadPower);
                        }
                        private object ReadWater(int c) { return new { sum = Sum(c, m_Pair.First), v = Mod.Version }; }
                        private object ReadPower(int c) { var Other = new List<int>(); return Pick<int>(c.Twice()); }
                        private T Pick<T>(T v) where T : struct { return v; }
                        private int Other() { return %(other)s; }
                    } }"""),
                    ("More.cs", "namespace N { public sealed partial class RequestHandlers { int Sum(int a, int b) => %(helper)s; } }")):
                (Path(temp) / name).write_text(text % parts, encoding="utf-8")
            return city_facts_source.tree_fingerprints(Path(temp))

    def test_a_fingerprint_follows_what_the_section_uses_and_nothing_else(self):
        version, base = self.tree()
        self.assertEqual((version, set(base)), ("0.9.0-x.1", {"water", "power"}))
        self.assertEqual(self.tree(version="0.9.0-x.2", note="改了注释", other="2")[1], base)
        for change, moved in (({"helper": "a - b"}, {"water"}), ({"extension": "x * 3"}, {"power"})):
            now = self.tree(**change)[1]
            self.assertEqual({name for name in base if now[name] != base[name]}, moved, change)


class ChecklistTests(ReconcileCase):
    """给市长的清单：漏核的项、登记不了的分区、读数写法和理由写法。"""

    def checklist(self, snapshot):
        out = self.dir / "清单.md"
        _, receipt = self.cli("reconcile", "--input", self.write("s.json", snapshot), "--out", str(out),
                              "--evidence-out", str(self.dir / "e.json"))
        return out.read_text(encoding="utf-8"), receipt

    @staticmethod
    def part(text, number):
        return text.split(f"\n## {number} ")[1].split("\n## ")[0]

    def test_every_happiness_factor_is_compared_not_just_the_ten_on_the_panel(self):
        factors = [*({"factor": f"F{i}", "value": 20.0 - i} for i in range(10)),
                   {"factor": "AirPollution", "value": -1.6}, {"factor": "MailSupply", "value": 0.9},
                   {"factor": "Tiny", "value": 0.3}]
        shown = [{"factor": f["factor"], "weight": round(f["value"])} for f in factors[:10]]
        snapshot = self.city({"happiness": {"factors": factors}}, {"cityInfo": {"cityInfo.happinessFactors": shown}})
        report = city_facts.reconcile(snapshot, ["happiness"])
        found = {r["label"]: (r["status"], r["reason"]) for r in report["rows"]}
        self.assertEqual([found.get(n) for n in ("AirPollution", "MailSupply", "Tiny")],
                         [("unavailable", "TOP10_CUT"), ("unavailable", "TOP10_CUT"), ("match", None)])
        self.assertFalse(report["sections"]["happiness"]["registrable"])
        self.assertIn("MailSupply", [r["label"] for r in city_facts.comparison_table(snapshot, ["happiness"])])

    def test_sections_that_cannot_be_registered_are_named_with_the_reason(self):
        snapshot = self.city({"population": {"births": 0, "deaths": 0},
                              "garbage": {"accumulationRate": 0, "processingRate": 0}},
                             {"population": {"populationInfo.birthRate": 0, "populationInfo.deathRate": 0},
                              "garbage": {"garbageInfo.productionRate": 0.0, "garbageInfo.processingRate": 0.0}})
        for name in ("trade", "education"):
            snapshot["city_facts"]["sections"][name] = {"ok": False, "error": f"InvalidOperationException: {name} boom"}
        text, receipt = self.checklist(snapshot)
        head = self.part("\n" + text, 1)
        for expected in ("人口（population）", "出生、死亡 为 0", "进出口贸易（trade）", "trade boom", "教育（education）",
                         "education boom", "垃圾（garbage）"):
            self.assertIn(expected, head)
        # 登记不了的分区不再让人抄数字。
        self.assertNotIn("垃圾积压的楼", self.part(text, 3))
        self.assertNotIn("小学", self.part(text, 3))
        self.assertEqual(sorted(receipt["failed_sections"]), ["education", "trade"])
        self.assertIn("出生、死亡", "".join(receipt["blocked"]["population"]))
        synthetic, _ = self.checklist({**self.base, "synthetic": True})
        self.assertIn("不是真机快照", self.part("\n" + synthetic, 1))
        self.assertIn("垃圾积压的楼", self.part(synthetic, 3))

    def test_landfill_reason_is_offered_only_for_a_gap_that_double_counting_can_produce(self):
        def at_most(panel, *facilities, truncated=False, share=1):
            listed = {**rows(*(at(i, stored=s, efficiencyPercent=e, longTermStorage=long)
                               for i, (s, e, long) in enumerate(facilities))), "truncated": truncated}
            fact = sum(s for s, e, long in facilities if e and long) // share
            snapshot = self.city({"garbage": {"landfill.stored": fact, "facilities": listed}},
                                 {"garbage": {"garbageInfo.storedGarbage": panel}})
            return self.status(snapshot, "garbage", "填埋已用")["hint"] or ""

        two = ((300_000, 100.0, True), (2_000_000, 80.0, True))
        self.assertIn("重复", at_most(4_300_000, *two))
        for panel, facilities in ((4_301_000, two), (2_300_000_000, two), (4_300_000, ((300, 100.0, True), (2_000, 80.0, True)))):
            hint = at_most(panel, *facilities)
            self.assertIn("超出", hint, panel)
            self.assertNotIn("重复计算而偏大", hint, panel)
        # 运营中的焚烧厂存量也会被加进后面的填埋场；停运设施面板直接跳过。
        burner = (500_000, 100.0, False)
        self.assertIn("重复", at_most(5_300_000, burner, *two))
        self.assertIn("超出", at_most(5_300_000, (500_000, 0.0, False), *two))
        self.assertNotIn("重复", at_most(4_300_000, *two, truncated=True))
        # 桥自己的合计小一千倍，跟各填埋场存量对不上：是桥读错了，不能推给游戏面板。
        self.assertIn("桥的读数错误", at_most(4_300_000, *two, share=1000))
        self.assertNotIn("重复", at_most(4_300_000, *two, share=1000))
        # 一座填埋场都没标出来时算不出上限，不给任何说法。
        self.assertEqual(at_most(10, (300, 100.0, False), (2_000, 80.0, False)), "")

    def test_explain_accepts_what_the_checklist_shows_and_the_error_can_be_copied(self):
        off = self.city(views={"education": {"educationInfo.elementaryStudentCount": 310},
                               "garbage": {"garbageInfo.capacity": 1}})
        args = ["confirm", "--input", self.write("off.json", off), "--section", "education", "--section", "garbage",
                "--checked-by", "市长", "--evidence", "截图 1"]
        code, receipt = self.cli(*args)
        self.assertEqual(code, 2)
        copied = re.findall(r'--explain "([^"]+)=<理由>"', receipt["error"])
        self.assertEqual(len(copied), 2, receipt["error"])
        garbage_key = "填埋容量"
        for keys in (copied, ["小学（在校）", garbage_key], ["elementary（在校）", "garbage｜填埋容量"],
                     ["education｜elementary", "垃圾|填埋容量"], ["教育｜小学", garbage_key], ["elementary", garbage_key]):
            code, receipt = self.cli(*args, *(a for k in keys for a in ("--explain", f"{k}=看过了")))
            self.assertEqual(code, 0, (keys, receipt))
            self.assertEqual(receipt["record"]["sections"]["education"]["explanations"], {"elementary": "看过了"}, keys)
        code, receipt = self.cli(*args, "--explain", "大学=x", "--explain", f"{garbage_key}=x")
        self.assertEqual(code, 2)
        self.assertIn("大学", receipt["error"])

    def test_checklist_uses_words_and_units_that_can_be_found_on_screen(self):
        snapshot = self.city(views={
            "milestone": {"milestone.unlockAll": False},
            "company": {"companyInfoview.officeProfitability": {"current": 100.0}},
            "education": {"educationInfo.elementaryStudentCount": 310},
            "outsideConnections": {"outsideInfo.topExportData": {"values": [400, 0], "total": 500}},
            "garbage": {"garbageInfo.capacity": 2_500_000}})
        text, _ = self.checklist(snapshot)
        off = self.part(text, 2)
        lines = {tuple(c.strip() for c in line.split("|")[1:4:2]): line for line in off.splitlines() if line.startswith("|")}
        self.assertIn("| 是 | 否 |", lines["设置", "全部解锁"])
        self.assertIn("| 51.0% | 39.2% | -11.8 个百分点 |", lines["企业", "办公（平均盈利）"])
        self.assertIn("面板不显示数量，只看占比", lines["进出口贸易", "出口 Wood（出口量）"])
        self.assertIn("| 2,000.00 t | 2,500.00 t | 500.00 t |", lines["垃圾", "填埋容量"])
        self.assertIn(("教育", "小学（在校）"), lines)
        for expected in ("看不到", "镜头", "内部名"):
            self.assertIn(expected, self.part(text, 3))
        self.assertIn("市长判断", off.split("|")[0])
        self.assertEqual(city_facts.comparison_table(self.base, ["settings"])[0]["reading"], "是")
        parks = {"facilities": rows(at(1, prefab="CityPark01", visitors=30, capacity=100))}
        self.assertIn("访客 30 / 容量 100", [r[3] for r in city_facts._reading_rows({"leisure": parks})])


class ConfirmBatchTests(ReconcileCase):
    def evidence(self, snapshot, **change):
        return self.write("check.json", {**city_facts.reconcile(snapshot), **change})

    def test_matching_sections_are_registered_in_one_go_and_expire_with_the_version(self):
        snapshot = self.write("snapshot.json", self.base)
        code, receipt = self.cli("confirm-batch", "--input", snapshot, "--check", self.evidence(self.base), "--checked-by", "市长")
        self.assertEqual((code, set(receipt["record"]["sections"])), (0, BATCH))
        record = json.loads(self.registry.read_text(encoding="utf-8"))["records"][0]["sections"]["population"]
        self.assertEqual((record["checked_by"], record["method"], record["same_source_rows"]), ("市长", "panel_reconcile", 4))
        self.assertIn("check.json sha256=", record["evidence"])
        self.assertEqual(city_facts.confirmed_sections(self.base), BATCH)
        updated = self.city()
        for block in ("city_facts", "panel_readings"):
            updated[block]["bridgeVersion"] = "0.9.0-searoc.3"
        self.assertEqual(city_facts.confirmed_sections(updated), set())
        with self.assertRaises(ValueError):  # 旧版本的对账文件也不能再用
            city_facts.confirm_batch(updated, self.evidence(self.base), [], checked_by="市长")

    def test_nothing_is_registered_unless_the_whole_request_holds_up(self):
        city_facts.confirm(self.base, ["garbage"], **CHECKED)
        before = self.registry.read_bytes()
        off = self.city(views={"workplaces": {"workplaces.workplaces": 1001}})
        forged = json.loads(json.dumps(city_facts.reconcile(off)))
        for row in forged["rows"]:
            row.update(status="match", reason=None)
        forged["sections"]["workplaces"] = {**forged["sections"]["workplaces"], "match": 2, "mismatch": 0,
                                            "registrable": True, "blockers": []}
        clean = city_facts.reconcile(self.base)
        zero = self.city({"population": {"births": 0, "deaths": 0}},
                         {"population": {"populationInfo.birthRate": 0, "populationInfo.deathRate": 0}})
        blank = {**self.base, "synthetic": True}
        for name, snapshot, check, names, by in (
                ("伪造状态", off, self.write("a.json", forged), ["workplaces"], "市长"),
                ("别的快照", off, self.write("b.json", clean), ["population"], "市长"),
                ("改过哈希", self.base, self.write("c.json", {**clean, "blocks_sha256": "0" * 64}), [], "市长"),
                ("旧规则", self.base, self.write("d.json", {**clean, "rules_version": 0}), [], "市长"),
                ("别的轮次", self.base, self.write("e.json", {**clean, "run_id": "run-0"}), [], "市长"),
                ("夹带不可登记的分区", self.base, self.write("f.json", clean), ["population", "garbage"], "市长"),
                ("不在对账范围", self.base, self.write("g.json", city_facts.reconcile(self.base, ["population"])), ["workplaces"], "市长"),
                ("没有可登记的分区", self.base, self.write("h.json", city_facts.reconcile(self.base, ["garbage"])), [], "市长"),
                ("没有核对人", self.base, self.write("i.json", clean), ["population"], " "),
                ("读数为零", zero, self.write("j.json", city_facts.reconcile(zero)), ["population"], "市长"),
                ("合成快照", blank, self.write("k.json", city_facts.reconcile(blank)), ["population"], "市长"),
                ("不是对账文件", self.base, self.write("l.json", []), [], "市长"),
                ("文件不存在", self.base, str(self.dir / "none.json"), [], "市长")):
            with self.assertRaises(ValueError, msg=name):
                city_facts.confirm_batch(snapshot, check, names, checked_by=by)
            self.assertEqual(self.registry.read_bytes(), before, name)
        code, receipt = self.cli("confirm-batch", "--input", self.write("s.json", self.base), "--check", str(self.dir / "f.json"),
                                 "--checked-by", "")
        self.assertEqual((code, receipt["ok"]), (2, False))

    def test_a_person_must_explain_every_mismatch_before_signing(self):
        off = self.city(views={"garbage": {"garbageInfo.storedGarbage": 1_400_000, "garbageInfo.capacity": 1}})
        reasons = {"填埋已用": "面板重复累加", "填埋容量": "抽查过设施面板"}
        for explain in (None, {"填埋已用": "面板重复累加"}, {**reasons, "填埋容量": " "}, {**reasons, "写错的行名": "x"}):
            with self.assertRaises(ValueError):
                city_facts.confirm(off, ["garbage"], explain=explain, **CHECKED)
        self.assertFalse(self.registry.exists())
        args = ["confirm", "--input", self.write("off.json", off), "--section", "garbage", "--checked-by", "市长", "--evidence", "截图 1"]
        self.assertEqual(self.cli(*args)[0], 2)
        self.assertEqual(self.cli(*args, "--explain", "填埋已用")[0], 2)
        code, receipt = self.cli(*args, *(a for k, v in reasons.items() for a in ("--explain", f"{k}={v}")))
        record = receipt["record"]["sections"]["garbage"]
        self.assertEqual((code, record["method"], record["explanations"]), (0, "manual", reasons))
        # 不符只拦它所在的分区。
        self.assertNotIn("explanations", city_facts.confirm(off, ["workplaces"], **CHECKED)["sections"]["workplaces"])

    def test_old_bridge_keeps_the_manual_flow(self):
        old = {k: v for k, v in self.base.items() if k != "panel_readings"}
        record = city_facts.confirm(old, ["garbage"], **CHECKED)["sections"]["garbage"]
        self.assertEqual((record["method"], "panel_check" in record), ("manual", False))
        # 有面板块却对不了账时照旧由人登记，但要留下没对账的原因。
        moved = self.city()
        moved["panel_readings"]["frameIndex"] = 5001
        self.assertIn("frameIndex", city_facts.confirm(moved, ["garbage"], **CHECKED)["sections"]["garbage"]["panel_check"])

    def test_panel_readings_change_neither_the_audit_nor_the_blind_spots(self):
        self.confirm_all()
        wild = self.city(views={"garbage": {"garbageInfo.storedGarbage": 1, "garbageInfo.capacity": 1, "garbageInfo.processingRate": 0.0}})
        none = {k: v for k, v in self.base.items() if k != "panel_readings"}
        keys = ("observability", "build_blockers", "build_allowed", "gap_fill_allowed")
        with patch.object(run_audit, "now_iso", lambda: "2026-12-24T12:00:00+09:00"):  # 三次体检可能跨秒
            results = [self.audit(snapshot) for snapshot in (self.base, wild, none)]
        self.assertEqual([[r[k] for k in keys] for r in results[1:]], [[results[0][k] for k in keys]] * 2)
        self.assertEqual(city_facts.observe(wild), city_facts.observe(none))


class JudgementTests(CityFactsCase):
    # 每个可由读数解除的盲区，对应一组异常读数和必须报出的问题。人不再逐项看面板，规则就得接手。
    ABNORMAL = {
        "winter_peak_solar_split": ({"electricity": power(1_200_000, 1_000_000)}, "ELECTRICITY_WINTER_SHORTAGE"),
        "water_intake_sewage_flow": ({"water": water(buildingsWithDirtyWater=9)}, "WATER_CONTAMINATED"),
        "garbage_processing_backlog": ({"garbage": garbage(9000, 5000, over=9)}, "GARBAGE_OVERFLOW_SECONDARY_POLLUTION"),
        "education_capacity_enrollment": ({"education": {"levels": [
            {"level": "elementary", "students": 500, "capacity": 500, "eligible": 900}]}}, "EDUCATION_SEAT_SHORTAGE"),
        "births_deaths_counts": ({"population": {"births": 40, "deaths": 90}}, "DEATH_WAVE_RISK"),
        "company_rent_profit_complaints": ({"companies": {"bySector": {
            "office": {"companies": 40, "unprofitablePercent": 70.0}}}}, "COMPANY_LOSSES"),
        "import_dependence_exact_share": ({"trade": {"resources": [
            {"resource": "Food", "importSharePercent": 90.0}]}}, "IMPORT_DEPENDENCE_HIGH"),
        "wellbeing_factor_breakdown": ({"happiness": {"averageHappiness": 40, "factors": [
            {"factor": "NoisePollution", "value": -4.0}]}}, "WELLBEING_DEFICIT"),
        "nonrenewable_remaining_depletion": ({"naturalResources": {"resources": [
            {"resource": "ore", "remainingPercent": 5.0}]}}, "NONRENEWABLE_DEPLETION_WARNING"),
        "leisure_venue_capacity_visitors": ({"leisure": {"facilities": rows(at(4, capacity=100, visitors=99))}},
                                            "LEISURE_OVERCROWDED"),
        "service_actual_coverage_capacity": ({"serviceCoverage": coverage(0)}, "SERVICE_COVERAGE_LOW"),
        "building_occupancy_households": ({"housing": {"total": {
            "homes": 1000, "households": 300, "occupancyPercent": 30.0}}}, "HOUSING_VACANCY"),
        "pollution_source_inventory": ({"pollutionSources": {"topSources": rows(
            at(5, 600.0, 0.0, prefab="WindTurbine01", category="cityService", ground=0, air=0, noise=20_000))}},
            "POLLUTION_BUFFER_VIOLATION"),
    }
    # 这三项是规则的输入条件，本身没有好坏：模式、风向季节、开口位置。
    INPUTS = {"game_economy_mode_unlock_all", "downwind_weather_temperature", "highway_opening_exact_attributes"}

    def test_every_clearable_blind_spot_has_a_rule_that_reports_bad_values(self):
        self.assertEqual(set(self.ABNORMAL) | self.INPUTS, set(city_facts.METRIC_EVIDENCE))
        healthy = set(self.systems()[0])
        for metric, (sections, code) in self.ABNORMAL.items():
            with self.subTest(metric):
                self.assertNotIn(code, healthy)
                self.assertIn(code, self.systems(**sections)[0])

    def test_dirty_water_blocks_construction_when_it_is_more_than_a_local_fault(self):
        self.confirm_all()
        polluted = water(pumps={**water()["pumps"], "polluted": 1})
        for data, blocked in ((water(), False), (water(buildingsWithDirtyWater=1), False),
                              (water(buildingsWithDirtyWater=9), True), (polluted, True)):
            snapshot = capture(FakeBridge(30, 30, 3, facts=facts_block(water=data)))[0]
            systems = self.audit(snapshot)["steps"]["city_systems"]
            self.assertEqual(systems["health_critical"] > 0, blocked, data)

    def test_surface_intakes_and_outfalls_are_left_for_a_person_to_compare(self):
        self.confirm_all()
        intake = {"intakePosition": {"x": 6000.0, "y": 0.0, "z": 6100.0}}
        # 排污口处的流向、距离都证明不了取水口在上游：河会拐弯，静水里的流速来自排污口自己。
        for name, item, outfalls, asks in (
                ("地表水，近处有排污口", pump("surface", **intake), rows(outlet(z=5000.0)), True),
                ("地表水，排污口在 5 km 外", pump("surface", **intake), rows(outlet()), True),
                ("地表水，没读到取水点", pump("surface"), rows(outlet()), True),
                ("地下水", pump("ground"), rows(outlet()), False),
                ("没有排放点的污水处理厂", pump("surface", **intake),
                 rows(at(6, prefab="WastewaterTreatmentPlant01", outfallPosition=None)), False)):
            data = water(pumps={"count": 1, "capacity": 100_000, "polluted": 0, "items": rows(item)},
                         outlets={"count": 1, "capacity": 100_000, "items": outfalls})
            snapshot = capture(FakeBridge(30, 30, 3, facts=facts_block(water=data)))[0]
            self.assertEqual("water_intake_sewage_flow" in self.blind(self.audit(snapshot)), asks, name)

    def test_winter_shortage_and_what_bought_power_can_excuse(self):
        def case(imported, **fields):
            issues, advisories = self.systems(electricity=power(1_200_000, 1_000_000, **{"import": imported, **fields}))
            found = {c for c in issues if "WINTER" in c} | {c for c in advisories if "RELIANCE" in c}
            snapshot = capture(FakeBridge(30, 30, 3, facts=facts_block(electricity=power(
                1_200_000, 1_000_000, **{"import": imported, **fields}))))[0]
            return found, "winter_peak_solar_split" in self.blind(self.audit(snapshot))

        # 100 MW 用电 × 曲线倍率 1.5 = 150 MW，留两成余量要 180 MW；本地 120 MW。
        self.assertEqual(case(0), ({"ELECTRICITY_WINTER_SHORTAGE"}, False))
        self.assertEqual(case(600_000), ({"ELECTRICITY_WINTER_IMPORT_RELIANCE"}, False))
        for thin in (1, 300_000):
            self.assertEqual(case(thin), ({"ELECTRICITY_WINTER_IMPORT_UNPROVEN"}, True))
        self.assertEqual(case(600_000, export=600_000), ({"ELECTRICITY_WINTER_SHORTAGE"}, False))
        # 多一块 0.1 MW 的光伏不能让结论变差。
        tiny = {"producersByType": {"solar": {"capacity": 0, "nominalCapacity": 1000}}}
        self.assertEqual(case(600_000, **tiny), ({"ELECTRICITY_WINTER_IMPORT_RELIANCE"}, False))

    def test_garbage_is_judged_by_how_long_the_landfill_lasts_and_how_wide_the_backlog_is(self):
        cases = (
            (garbage(9000, 0, stored=0, capacity=900_000), None),             # 还能填 100 个月
            (garbage(9000, 0, stored=0, capacity=18_000), "GARBAGE_CAPACITY_SHORT"),
            (garbage(500, 0), "GARBAGE_CAPACITY_SHORT"),                      # 首批居民，还没有垃圾设施，也没堆起来
            (garbage(5_000_000, 0, stored=999_999, capacity=1_000_000, over=800), "GARBAGE_OVERFLOW_SECONDARY_POLLUTION"),
            (garbage(9000, 50_002_000, industrial=50_000_000, over=1), "GARBAGE_UNCOLLECTED"),
            (garbage(9800, 10_000), None),                                    # 负载 98%：由增长检查和时序按 95% 红线报
            (garbage(9000, 50_002_000, industrial=50_000_000, over=12), "GARBAGE_OVERFLOW_SECONDARY_POLLUTION"),
        )
        for data, expected in cases:
            issues = {c: i for c, i in self.systems(garbage=data)[0].items() if "GARBAGE" in c}
            self.assertEqual(set(issues), {expected} - {None})
            self.assertEqual([i["severity"] for i in issues.values()] == ["critical"],
                             expected == "GARBAGE_OVERFLOW_SECONDARY_POLLUTION")

    def test_no_school_at_all_is_severe_only_once_there_are_enough_children(self):
        def severity(capacity, eligible):
            return self.systems(education={"levels": [{"level": "elementary", "students": 0, "capacity": capacity,
                                                       "eligible": eligible}]})[0]["EDUCATION_SEAT_SHORTAGE"]["severity"]

        self.assertEqual((severity(0, 900), severity(500, 900), severity(0, 1)), ("critical", "high", "high"))

    def test_winter_verdict_does_not_depend_on_the_hour_of_the_capture(self):
        # 非光伏 60 MW、光伏额定 200 MW，用电 100 MW × 1.5 = 150 MW；阴天可用 60 + 150 = 210 MW。
        found = []
        for sun in (0, 2_000_000):
            data = power(600_000 + sun, 1_000_000, producersByType={"solar": {"capacity": sun, "nominalCapacity": 2_000_000}})
            issues, advisories = self.systems(electricity=data)
            found.append(({c for c in issues if "WINTER" in c}, "ELECTRICITY_WINTER_NIGHT" in advisories))
        self.assertEqual(found, [(set(), True), (set(), True)])
        # 夜里只剩 60 MW，储能够不够读不出来，盲区留给人。
        snapshot = capture(FakeBridge(30, 30, 3, facts=facts_block(electricity=data)))[0]
        self.assertIn("winter_peak_solar_split", self.blind(self.audit(snapshot)))

    def test_small_or_misfiled_happiness_factors_are_not_health_problems(self):
        def codes(**factors):
            found, _ = self.systems(happiness={"averageHappiness": 50, "factors": [
                {"factor": k, "value": v} for k, v in factors.items()]})
            return {c for c in found if c in ("HEALTH_DEFICIT", "WELLBEING_DEFICIT")}

        self.assertEqual(codes(AirPollution=-0.1, WaterFee=-5.0), set())
        self.assertEqual(codes(NoisePollution=-3.0), {"WELLBEING_DEFICIT"})
        self.assertEqual(codes(AirPollution=-3.0), {"HEALTH_DEFICIT"})

    def test_a_full_transformer_is_severe_only_where_the_game_sees_a_bottleneck(self):
        def severity(**fields):
            issues, _ = self.systems(electricity=power(2_000_000, 1_000_000, transformers={"count": 2, "items": rows(
                at(7, throughput=None, capacity=400_000, bottleneck=False),
                at(8, throughput=399_000, capacity=400_000, **fields))}))
            return issues.get("SUBSTATION_PRESSURE", {}).get("severity")

        self.assertEqual(severity(bottleneck=True, stepsDown=True), "critical")
        self.assertEqual(severity(bottleneck=False, stepsDown=True), "high")
        self.assertIsNone(severity(bottleneck=False, stepsDown=False))

    def test_water_piped_in_from_outside_is_reliance_not_a_failure(self):
        self.confirm_all()
        for local, served, imported, code in (
                (0, 50_000, 50_000, "UTILITY_WATER_IMPORT_RELIANCE"), (0, 20_000, 20_000, "UTILITY_WATER_CRITICAL"),
                (51_000, 50_000, 1, "UTILITY_WATER_CRITICAL")):  # 本地够用但几乎没有余量，零星外购不能证明外部有余力
            facts = facts_block(water=water(local, freshFulfilledConsumption=served, freshImport=imported, freshExport=0))
            view = sc.normalize_snapshot(capture(FakeBridge(30, 30, 3, facts=facts))[0])
            view["utilities"]["water"]["consumption"] = 50_000
            found = {p["code"] for p in city_growth_check.check(view, mode="unlimited")["priorities"] if "WATER" in p["code"]}
            self.assertEqual(found, {code})


class RuleInputTests(CityFactsCase):
    def view(self, bridge):
        self.confirm_all()
        return sc.normalize_snapshot(capture(bridge)[0])

    def test_destroyed_and_mixed_solar_plants_are_not_winter_capacity(self):
        facts = facts_block(electricity=power(
            3_000_000, 1_000_000, mixedSolarMax=200_000, destroyedPlants={"count": 1, "capacity": 1_000_000},
            producersByType={"solar": {"capacity": 300_000, "nominalCapacity": 700_000}}))
        view = self.view(FakeBridge(5, 5, 1, facts=facts))["electricity"]
        # 300 MW 面板发电 − 100 MW 已毁 − 30 MW 光伏 − 20 MW 混合站可能的光伏；光伏再按额定 70 MW 的阴天出力计。
        self.assertEqual((view["non_solar_capacity_mw"], view["solar_capacity_mw"], view["capacity_mw"]), (150.0, 70.0, 202.5))

    def test_only_real_pumps_are_water_intakes(self):
        factory = {"topSources": rows(at(9, 300.0, 0.0, prefab="IndustrialManufacturing01", category="industrial",
                                         ground=9, air=9, noise=0))}
        plant = {"topSources": rows(at(9, 0.0, 0.0, prefab="WastewaterTreatmentPlant01", category="cityService",
                                       ground=9, air=0, noise=0))}
        near = water(pumps={"count": 1, "capacity": 100_000, "polluted": 0, "items": rows(
            at(3, 0.0, 0.0, prefab="GroundwaterPumpingStation01", source="ground", capacity=100_000))})
        for sources, prefab, pumps, expected in (
                (plant, "WastewaterTreatmentPlant01", water(), False), (factory, "NA_ResidentialLowWaterfront01", water(), False),
                (factory, "WaterTower01", water(), False), (factory, "GroundwaterPumpingStation01", near, True)):
            self.confirm_all()
            bridge = FakeBridge(1, 5, 1, facts=facts_block(pollutionSources=sources, water=pumps))
            bridge.buildings[0].update(prefab=prefab, position={"x": 0.0, "z": 0.0})
            result = audit_city_systems.audit(capture(bridge)[0], mode="unlimited", city_log=self.dir / "x")
            self.assertEqual("WATER_INTAKE_CONTAMINATION_RISK" in {i["code"] for i in result["issues"]}, expected, prefab)

    def test_noise_only_facilities_keep_their_buffers_but_parks_do_not_become_factories(self):
        def kinds(*prefabs):
            facts = facts_block(pollutionSources={"topSources": rows(*(
                at(i, prefab=p, category="cityService", ground=0, air=0, noise=9) for i, p in enumerate(prefabs)))})
            return [s["kind"] for s in self.view(FakeBridge(5, 5, 1, facts=facts))["pollution_sources"]]

        self.assertEqual(kinds("WindTurbine01", "CargoHarbor01", "CargoTrainTerminal01"), ["wind_turbine", "port", "freight"])
        self.assertEqual(kinds("CityPark01", "PublicTransportHub01"), [])

    def test_air_pollution_uses_the_wind_at_the_source_and_keeps_the_wide_buffer_without_it(self):
        self.confirm_all()
        source = {"topSources": rows(at(9, 4000.0, 0.0, prefab="IndustrialManufacturing01", category="industrial",
                                        ground=0, air=9, noise=0))}
        # 住宅在污染源以东 450 m：基础缓冲 400 m，下风向 500 m，风向未知 1000 m。
        for toward, speed, found in ((90.0, 0.3, "DOWNWIND_POLLUTION_RISK"), (270.0, 0.3, None),
                                     (270.0, 0.001, "POLLUTION_BUFFER_VIOLATION")):
            climate = {**facts_block()["sections"]["climate"]["data"], "windGrid": [
                {"x": 0.0, "z": 0.0, "wind": {"towardDegrees": 270.0, "speed": 0.3}},
                {"x": 4000.0, "z": 0.0, "wind": {"towardDegrees": toward, "speed": speed}}]}
            bridge = FakeBridge(1, 5, 1, facts=facts_block(pollutionSources=source, climate=climate))
            bridge.buildings[0]["position"] = {"x": 4450.0, "z": 0.0}
            result = audit_city_systems.audit(capture(bridge)[0], mode="unlimited", city_log=self.dir / "x")
            codes = {i["code"] for i in result["issues"]} & {"DOWNWIND_POLLUTION_RISK", "POLLUTION_BUFFER_VIOLATION"}
            self.assertEqual(codes, {found} - {None}, (toward, speed))

    def test_a_dam_beside_a_pump_is_not_a_polluted_intake(self):
        self.confirm_all()
        for ground, expected in ((0, False), (9, True)):
            dam = {"topSources": rows(at(9, 6000.0, 6000.0, prefab="HydroelectricPowerPlant01", category="cityService",
                                         ground=ground, air=0, noise=50_000))}
            snapshot = capture(FakeBridge(5, 5, 1, facts=facts_block(pollutionSources=dam)))[0]
            result = audit_city_systems.audit(snapshot, mode="unlimited", city_log=self.dir / "x")
            self.assertEqual("WATER_INTAKE_CONTAMINATION_RISK" in {i["code"] for i in result["issues"]}, expected)

    def test_sources_upstream_of_an_intake_are_reported_beyond_the_all_round_red_line(self):
        self.confirm_all()

        def found(x, flow, source="surface"):
            factory = {"topSources": rows(at(9, x, 0.0, prefab="IndustrialManufacturing01", category="industrial",
                                             ground=9, air=0, noise=0))}
            intake = water(pumps={"count": 1, "capacity": 100_000, "polluted": 0, "items": rows(
                at(3, 0.0, 0.0, prefab="WaterPumpingStation01", source=source, capacity=100_000,
                   intakePosition={"x": 0.0, "y": 0.0, "z": 0.0}, flowTowardDegrees=flow))})
            result = audit_city_systems.audit(
                capture(FakeBridge(5, 5, 1, facts=facts_block(pollutionSources=factory, water=intake)))[0],
                mode="unlimited", city_log=self.dir / "x")
            return {i["code"]: i.get("severity") for i in result["issues"] + result["advisories"]
                    if i["code"].startswith("WATER_INTAKE")}

        red, upstream = {"WATER_INTAKE_CONTAMINATION_RISK": "critical"}, {"WATER_INTAKE_UPSTREAM_SOURCE": None}
        # 水往东流（90 度），上游在西边（x 为负）。500 m 内不论上下游都是红线。
        for x, flow, source, expected in (
                (-499.0, 90.0, "surface", red), (499.0, 90.0, "surface", red),
                (-500.0, 90.0, "surface", upstream), (-999.0, 90.0, "surface", upstream), (800.0, 90.0, "surface", {}),
                (-800.0, 270.0, "surface", {}), (-1001.0, 90.0, "surface", {}),
                (-800.0, 90.0, "ground", {}),
                (-800.0, None, "surface", {"WATER_INTAKE_FLOW_UNKNOWN": None}), (-800.0, None, "ground", {}),
                (-800.0, "east", "surface", {"WATER_INTAKE_FLOW_UNKNOWN": None}), (-499.0, "east", "surface", red)):
            self.assertEqual(found(x, flow, source), expected, (x, flow, source))

    def test_openings_follow_the_engine_highway_flag_not_the_name(self):
        def bridge(extra):
            bridge = FakeBridge(5, 2, 0, facts=facts_block(roadTypes={"unreadableSegments": 0, "types": [
                {"prefab": "Custom Expressway X", "isHighway": True}, {"prefab": "Small Road", "isHighway": False}]}))
            bridge.roads[0].update(prefab="Custom Expressway X", startNode=1, endNode=2)
            bridge.roads[1].update(prefab="Small Road", startNode=2, endNode=3)
            bridge.roads.append({**bridge.roads[1], "road": {"index": 59_999, "version": 1}, "startNode": 1, "endNode": 9, **extra})
            return bridge

        driveway = bridge({"prefab": "Parking Lot Driveway", "partOfBuilding": True})
        self.assertEqual([o["id"] for o in self.view(driveway)["highway_openings"]], ["n2"])
        self.assertNotIn("highway_opening_exact_attributes", self.blind(self.audit(capture(driveway)[0])))
        unknown = bridge({"prefab": "Road Not Listed"})
        self.assertNotIn("highway_openings", self.view(unknown))
        self.assertIn("highway_opening_exact_attributes", self.blind(self.audit(capture(unknown)[0])))

    def test_mode_is_read_only_after_comparison_and_never_overrules_a_person(self):
        profile = self.dir / "mode.json"

        def detect(confirm=None, **settings):
            snapshot = capture(FakeBridge(5, 5, 1, facts=facts_block(settings=settings)))[0]
            return detect_game_mode.detect(snapshot, save_id="save-1", run_id="run-1", revision="1",
                                           profile_path=profile, confirm=confirm, save=bool(confirm))

        unlimited = {"unlimitedMoney": True, "moneyComponentUnlimited": True, "unlockAll": False}
        unchecked = detect(**unlimited)
        self.assertEqual((unchecked["economy_mode"], unchecked["suggested_mode"]), (None, "unlimited"))
        self.confirm_all()
        checked = detect(**unlimited)
        self.assertEqual((checked["economy_mode"], checked["unlock_all"], checked["status"]), ("unlimited", False, "SOURCE_DIRECT"))
        self.assertTrue(detect(unlimitedMoney=True, moneyComponentUnlimited=False)["needs_user_confirmation"])
        detect(confirm="finite", **unlimited)
        self.assertTrue(detect(**unlimited)["needs_user_confirmation"])


class RoadGeometryTests(CityFactsCase):
    def test_bezier_controls_give_the_real_centerline(self):
        # 直弦 100 m，两个控制点同时向 +z 偏 40 m：曲线在中点达到最大偏移 3/4 × 40 = 30 m。
        road = {"start": {"x": 0, "z": 0}, "end": {"x": 100, "z": 0}, "controls": [33, 0, 40, 67, 0, 40]}
        points = sc.road_curve_points(road)
        self.assertAlmostEqual(max(z for _, z in points), 30.0, delta=0.5)
        self.assertEqual((points[0], points[-1]), ([0, 0], [100, 0]))
        self.assertEqual(sc.road_curve_points({**road, "controls": [33, 0, 0, 67, 0, 0]}), [[0, 0], [100, 0]])
        self.assertIsNone(sc.road_curve_points({**road, "controls": None}))

    def test_noise_distance_follows_the_curve(self):
        bridge = FakeBridge(1, 1, 0, facts=facts_block())
        bridge.roads[0].update(prefab="Highway Oneway - 3 lanes", start={"x": 0, "y": 0, "z": 0},
                               end={"x": 200, "y": 0, "z": 0}, length=230)
        bridge.buildings[0].update(prefab="EU_ResidentialLow01", position={"x": 100, "z": 110})
        with patch.object(FakeBridge, "_controls", staticmethod(lambda road: [66, 0, 100, 134, 0, 100])):
            curved = capture(bridge)[0]
        straight = copy.deepcopy(curved)
        straight["road_graph"]["roads"][0].pop("controls")
        codes = [{i["code"] for i in audit_city_systems.audit(s, mode="unlimited", city_log=self.dir / "x")["issues"]}
                 for s in (curved, straight)]
        # 住宅离直弦 110 m，离鼓出 75 m 的真实曲线只有约 35 m，低于高速 50 m 退界。
        self.assertIn("NOISE_BUFFER_VIOLATION", codes[0])
        self.assertNotIn("NOISE_BUFFER_VIOLATION", codes[1])

    def test_geometry_check_is_manual_only_without_curves(self):
        with_curves = capture(FakeBridge(5, 20, 1, facts=facts_block()))[0]
        self.assertNotIn("road_centerline_geometry", {o["metric"] for o in self.audit(with_curves)["observability"]})
        partial = copy.deepcopy(with_curves)
        partial["road_graph"]["roads"][3].pop("controls")
        for snapshot in (partial, capture(FakeBridge(5, 20, 1))[0]):
            self.assertIn("road_centerline_geometry", self.blind(self.audit(snapshot)))


class BlankMapTests(CityFactsCase):
    LIFELINES = {"native_power": {"production": 2_000_000, "consumption": 30_000, "fulfilledConsumption": 30_000},
                 "freshCapacity": 100_000, "sewageCapacity": 100_000}

    def test_new_map_can_start_with_roads_and_lifelines(self):
        self.confirm_all()
        snapshot = capture(blank_map(blank_facts()))[0]
        self.assertEqual(self.blind(self.audit(snapshot)), {"aquifer_fertile_fishing_zones"})
        result = self.audit(snapshot, manual_confirmed_metrics=["aquifer_fertile_fishing_zones"])
        self.assertEqual(result["build_blockers"], [])
        self.assertTrue(result["build_allowed"])
        self.assertEqual(result["build_scope"], "LIFELINES_FIRST")
        self.assertEqual(result["bootstrap_requirements"], ["electricity", "sewage", "water"])

    def test_old_bridge_leaves_only_checks_that_apply_to_an_empty_map(self):
        self.assertEqual(self.blind(self.audit(capture(blank_map())[0])), {
            "downwind_weather_temperature", "nonrenewable_remaining_depletion", "aquifer_fertile_fishing_zones",
            "highway_opening_exact_attributes", "road_centerline_geometry"})

    def test_lifelines_may_be_built_in_any_order(self):
        pump_only = blank_map(native_power={"production": 0, "consumption": 30_000, "fulfilledConsumption": 0},
                              freshCapacity=100_000)
        result = self.audit(capture(pump_only)[0])
        self.assertEqual((result["build_scope"], result["bootstrap_requirements"]), ("LIFELINES_FIRST", ["electricity", "sewage"]))
        self.assertNotIn("CITY_HEALTH_NOT_OK", result["build_blockers"])

    def test_finished_lifelines_lead_on_to_zoning_in_both_modes(self):
        bridge = blank_map(**self.LIFELINES)
        bridge.blocks["budget"].update(totalExpenses=4000, balance=-4000, expenses={"ServiceUpkeep": 4000})
        bridge.blocks["city_overview"]["money"] = 5_000_000
        snapshot = capture(bridge)[0]
        series = self.dir / "series.jsonl"
        self.assertIn("FORECAST_NOT_HEALTHY", self.audit(snapshot, mode="finite")["build_blockers"])
        record_metrics.record(snapshot, series)
        for mode in ("unlimited", "finite"):
            result = self.audit(snapshot, mode=mode, timeseries=series if mode == "finite" else None)
            self.assertEqual((result["build_scope"], result["build_blockers"]), ("NORMAL", ["UNOBSERVABLE_MANUAL_CHECK"]), mode)
            # 泵站和排污口已经建好，没人用水也要核上下游。
            self.assertIn("water_intake_sewage_flow", self.blind(result))

    def test_residents_without_power_are_still_a_failure(self):
        bridge = blank_map(blank_facts())
        bridge.blocks["city_overview"].update(population=300, populationWithMoveIn=300)
        result = self.audit(capture(bridge)[0])
        self.assertEqual(result["build_scope"], "NORMAL")
        self.assertIn("NON_FORECAST_CRITICAL", result["build_blockers"])
        self.assertIn("births_deaths_counts", self.blind(result))

    def test_an_emptied_city_does_not_get_a_new_maps_exemptions(self):
        bridge = blank_map(**self.LIFELINES)
        bridge.blocks["zoning"].update(zonableCells=900, zonedCells=900, byZone={"EU Low": {"cells": 900, "occupied": 0, "empty": 900}})
        snapshot = capture(bridge)[0]
        self.assertIn("FORECAST_NOT_HEALTHY", self.audit(snapshot)["build_blockers"])
        series = self.dir / "series.jsonl"
        series.write_text("".join(json.dumps({"t": f"2027-0{m}", "save_id": "save-1", "run_id": "run-0", "synthetic": False,
                                              "revision": "1", "metrics": {"power_reserve_pct": v}}) + "\n"
                                  for m, v in ((1, 11), (2, 2), (3, -7))), encoding="utf-8")
        self.assertIn("FORECAST_NOT_HEALTHY", self.audit(snapshot, timeseries=series, run_id="run-1")["build_blockers"])

    def test_unread_or_partial_zeroes_do_not_count_as_absent(self):
        snapshot = capture(blank_map())[0]
        self.assertIn("births_deaths_counts", sc.not_applicable_metrics(snapshot))
        unread = copy.deepcopy(snapshot)
        del unread["city_overview"]["populationWithMoveIn"]
        self.assertNotIn("births_deaths_counts", sc.not_applicable_metrics(unread))
        partial = copy.deepcopy(snapshot)
        partial["coverage"]["complete"] = False
        result = self.audit(partial)
        self.assertFalse(result["build_allowed"])
        self.assertNotIn("NOT_APPLICABLE", {o["status"] for o in result["observability"]})


if __name__ == "__main__":
    unittest.main()
