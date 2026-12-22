"""桥接读数的登记、盲区解除与体检接入，以及空白地图的首期放行。"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import audit_city_systems  # noqa: E402
import city_facts  # noqa: E402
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
            "sections": {name: {"ok": True, "data": value} for name, value in data.items()}}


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
        registry = patch.object(city_facts, "REGISTRY_PATH", self.registry)
        registry.start()
        self.addCleanup(registry.stop)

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
        return capture(FakeBridge(30, 30, 3, facts=facts_block(**sections)))[0]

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
                ("没有排放点的污水处理厂", pump("surface", **intake), rows(at(6, prefab="WastewaterTreatmentPlant01")), False)):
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
