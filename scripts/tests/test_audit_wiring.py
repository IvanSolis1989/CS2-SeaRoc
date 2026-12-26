"""原生快照接进体检：缺键的规则要么算出来，要么写看不到。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit_city_systems  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import record_metrics  # noqa: E402
import city_facts  # noqa: E402
import city_growth_check  # noqa: E402
import source_contract as sc  # noqa: E402


def building(prefab, x, z, kind=None, depth=32):
    return {"entity": {"index": int(x * 7 + z), "version": 1}, "prefab": prefab, "position": {"x": x, "y": 0, "z": z},
            "lotMeters": {"width": 16, "depth": depth}, **({"kind": kind} if kind else {})}


def buildings(*rows, returned=None):
    return {"totalMatches": len(rows), "returned": len(rows) if returned is None else returned, "buildings": list(rows)}


def road_graph(nodes, roads, gateways=()):
    ids = {name: i for i, name in enumerate(nodes, start=1)}
    return {
        "roads": [{"road": {"index": i, "version": 1}, "prefab": prefab, "startNode": ids[a], "endNode": ids[b],
                   "start": {"x": nodes[a][0], "y": 0, "z": nodes[a][1]},
                   "end": {"x": nodes[b][0], "y": 0, "z": nodes[b][1]}, "length": 500}
                  for i, (a, b, prefab) in enumerate(roads, start=1)],
        "junctions": [{"node": {"index": ids[n], "version": 1}, "position": {"x": x, "y": 0, "z": z},
                       "outsideConnection": n in gateways} for n, (x, z) in nodes.items()],
    }


def snapshot(**blocks):
    return {"schema_version": 2, "coverage": {"scope": "full", "complete": True},
            "city_overview": {"population": 1000, "populationWithMoveIn": 1000}, **blocks}


def systems(data):
    res = audit_city_systems.audit(data, mode="unlimited", city_log="no-such-log.md", max_issues=200)
    return res, {i["code"]: i for i in res["issues"]}, {a["code"]: a for a in res["advisories"]}


class Unconfirmed(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(city_facts, "REGISTRY_PATH", Path(__file__).with_name("no-registry.json"))
        patcher.start()
        self.addCleanup(patcher.stop)


class EmergencyCoverageTests(Unconfirmed):
    homes = [building("EU_ResidentialLow01", x, 0, "residential") for x in (0, 40, 4000, 4040, 4080)]

    def gaps(self, *stations, **extra):
        res, issues, advisories = systems(snapshot(buildings=buildings(*self.homes, *stations, **extra)))
        found = [i for i in res["issues"] if i["code"] == "EMERGENCY_SERVICE_COVERAGE_GAP"]
        return res["summary"]["service_gaps"], {i["entities"]["service"]: i for i in found}, advisories

    def test_far_homes_are_one_line_per_service_and_near_homes_are_quiet(self):
        _, found, _ = self.gaps(building("FireHouse01", 0, 100), building("PoliceStation01", 2600, 0))
        self.assertEqual(found["fire"]["entities"]["count"], 3)
        self.assertEqual(found["fire"]["entities"]["clusters"], [{"x": 4040, "z": 0, "count": 3}])
        self.assertEqual(found["fire"]["severity"], "medium")
        self.assertEqual(found["fire"]["entities"]["checked"], 5)  # 消防分队和仓库不算住宅
        self.assertEqual(found["police"]["entities"]["count"], 2)
        _, found, _ = self.gaps(building("FireStation01", 1000, 0), building("FireStation02", 3000, 0),
                                building("PoliceStation01", 1000, 0), building("PoliceStation02", 3000, 0))
        self.assertNotIn("fire", found)
        self.assertNotIn("police", found)

    def test_no_station_at_all_is_reported_and_a_watchtower_is_not_a_station(self):
        _, found, _ = self.gaps(building("FirewatchTower01", 0, 0),
                                building("IndustrialManufacturingWarehouse01", 9000, 0, "industrial"))
        self.assertEqual(found["fire"]["entities"]["count"], 5)
        self.assertEqual(found["fire"]["entities"]["facilities"], 0)

    def test_a_destroyed_station_covers_nobody(self):
        station = building("FireStation01", 0, 100)

        def run(kind, listed=True):
            rows = [{"type": kind, "target": {**station["entity"], "prefab": station["prefab"]}}] if listed else []
            res, issues, advisories = systems(snapshot(
                buildings=buildings(*self.homes, station, building("FireStation02", 4040, 0)),
                notifications={"countsByType": {kind: 1}, "notifications": rows}))
            return {i["entities"]["service"]: i for i in res["issues"]
                    if i["code"] == "EMERGENCY_SERVICE_COVERAGE_GAP"}, advisories

        found, _ = run("Water Destroyed")
        self.assertEqual((found["fire"]["entities"]["count"], found["fire"]["entities"]["destroyed"]), (2, 1))
        self.assertIn("1 座设施挂着已毁图标", found["fire"]["detail"])
        found, advisories = run("Water Damage")
        self.assertNotIn("fire", found)
        self.assertNotIn("EMERGENCY_COVERAGE_UNCHECKED", advisories)
        self.assertIn("EMERGENCY_COVERAGE_UNCHECKED", run("Water Destroyed", listed=False)[1])

    def test_no_garbage_facility_at_all_is_a_gap(self):
        def run(*rows):
            res, _, advisories = systems(snapshot(buildings=buildings(*self.homes, *rows)))
            return [i["severity"] for i in res["issues"] if i["code"] == "EMERGENCY_SERVICE_COVERAGE_GAP"
                    and i["entities"]["service"] == "garbage"], advisories

        severities, advisories = run()
        self.assertEqual(severities, ["medium"])
        self.assertNotIn("GARBAGE_RADIUS_SCREEN", advisories)
        severities, advisories = run(building("Landfill01", 0, 100))
        self.assertEqual(severities, [])
        self.assertIn("GARBAGE_RADIUS_SCREEN", advisories)

    def test_truncated_building_list_is_unchecked_not_zero(self):
        gaps, found, advisories = self.gaps(returned=2)
        self.assertIsNone(gaps)
        self.assertEqual(found, {})
        self.assertIn("EMERGENCY_COVERAGE_UNCHECKED", advisories)


class RoadWiringTests(unittest.TestCase):
    nodes = {"G1": (-3000, 0), "A": (-500, 0), "B": (500, 0), "G2": (3000, 0)}

    def audit(self, middle, **blocks):
        graph = road_graph(self.nodes, [("G1", "A", "Highway"), ("A", "B", middle), ("B", "G2", "Highway")],
                           gateways=("G1", "G2"))
        return audit_road_hierarchy.audit(snapshot(road_graph=graph, **blocks))

    def test_shortcut_is_computed_from_buildings(self):
        city = buildings(building("EU_CommercialLow01", -100, 30, "commercial"),
                         building("EU_ResidentialLow01", 100, 30, "residential"))
        for middle, expected in (("Large Road", 1), ("Highway", 0)):
            with self.subTest(middle=middle):
                self.assertEqual(self.audit(middle, buildings=city)["summary"]["shortcut_routes"], expected)

    def test_shortcut_follows_one_way_roads_and_stays_a_reminder_while_the_center_is_derived(self):
        city = buildings(building("EU_CommercialLow01", -100, 30, "commercial"),
                         building("EU_ResidentialLow01", 100, 30, "residential"))

        def run(*legs):
            graph = road_graph(self.nodes, legs, gateways=("G1", "G2"))
            res = audit_road_hierarchy.audit(snapshot(road_graph=graph, buildings=city))
            return res["summary"]["shortcut_routes"], [i for i in res["issues"]
                                                       if i["code"] == "THROUGH_TRAFFIC_SHORTCUT"]

        ends = [("G1", "A", "Highway Oneway"), ("B", "G2", "Highway Oneway")]
        routes, found = run(*ends, ("A", "B", "Large Road Oneway"))
        self.assertEqual((routes, found[0]["severity"]), (1, "medium"))
        self.assertIn("是推算的", found[0]["detail"])
        self.assertEqual(run(*ends, ("B", "A", "Large Road Oneway")), (0, []))  # 中段逆向，走不通
        routes, found = run(("G2", "B", "Highway Oneway"), ("B", "A", "Large Road Oneway"),
                            ("A", "G1", "Highway Oneway"))
        self.assertEqual(found[0]["entities"]["gateway_pairs"], [["n4", "n1"]])

    def test_center_skips_industry_and_warehouses_are_not_homes(self):
        view = sc.normalize_snapshot(snapshot(buildings=buildings(
            building("EU_ResidentialLow01", 100, 30, "residential"), building("OfficeLow01", 300, 30, "office"),
            building("IndustrialManufacturingWarehouse01", 9000, 30, "industrial"), building("FireHouse01", 50, 30, "service/other"))))
        self.assertEqual(view["city_center_m"], [200, 30])
        self.assertEqual([r["prefab"] for r in view["receptors"]], ["EU_ResidentialLow01"])

    def test_without_buildings_the_counts_are_unknown_not_zero(self):
        summary = self.audit("Large Road")["summary"]
        for key in ("shortcut_routes", "freight_conflicts", "freight_forced_buildings", "opening_spacing_issues"):
            self.assertIsNone(summary[key], key)

    def freight(self, *extra_roads):
        nodes = {"G": (0, 0), "H": (500, 0), "F": (1000, 0)}
        roads = [("G", "H", "Small Road"), ("H", "F", "Small Road"), *extra_roads]
        city = buildings(building("EU_ResidentialLow01", 250, 30, "residential"),
                         building("IndustrialManufacturing01", 750, 30, "industrial"))
        return audit_road_hierarchy.audit(snapshot(road_graph=road_graph(nodes, roads, gateways=("G",)),
                                                   buildings=city))

    def test_industry_with_no_way_around_homes(self):
        res = self.freight()
        issue = next(i for i in res["issues"] if i["code"] == "FREIGHT_THROUGH_RESIDENTIAL")
        self.assertEqual((issue["severity"], issue["entities"]["buildings"]), ("medium", 1))
        self.assertIsNone(res["summary"]["freight_conflicts"])  # 实际货运流量仍然读不到
        res = self.freight(("F", "G", "Highway"))  # 工业区另有直达外联的路
        self.assertEqual(res["summary"]["freight_forced_buildings"], 0)
        self.assertNotIn("FREIGHT_THROUGH_RESIDENTIAL", {i["code"] for i in res["issues"]})

    def test_bridge_reports_cut_off_buildings_without_raising_severity(self):
        nodes = {"G": (0, 0), "A": (500, 0), "B": (1000, 0), "C": (1500, 0), "D": (2000, 0)}
        graph = road_graph(nodes, [("G", "A", "Medium Road"), ("A", "B", "Medium Road"),
                                   ("B", "C", "Medium Road"), ("C", "D", "Medium Road")], gateways=("G",))
        res = audit_road_hierarchy.audit(snapshot(
            road_graph=graph, buildings=buildings(building("EU_ResidentialLow01", 1900, 30, "residential"))))
        issue = next(i for i in res["issues"] if i["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"
                     and i["entities"]["edge_id"] == "road:2:1")
        self.assertEqual((issue["severity"], issue["entities"]["isolated_buildings"]), ("high", 1))


class GameIconTests(Unconfirmed):
    def icons(self, counts, **extra):
        rows = [{"type": kind, "location": {"x": i, "y": 0, "z": 0}, "target": {"prefab": f"P{i}"}}
                for i, kind in enumerate(counts)]
        block = {"total": sum(counts.values()), "countsByType": counts, "notifications": rows}
        return systems(snapshot(notifications=block, **extra))

    def test_icons_are_grouped_and_never_block(self):
        res, issues, _ = self.icons({"Powerline Not Connected": 2, "Pipeline Not Connected": 1, "No Inputs": 4,
                                     "Fire Notification": 1, "Hearse Notification": 1, "Leveling Building": 3,
                                     "Something New": 1})
        found = {c: i for c, i in issues.items() if c.startswith("GAME_ICON_")}
        self.assertEqual(set(found), {f"GAME_ICON_{name}" for name in (
            "NOT_CONNECTED", "NO_INPUTS", "FIRE", "WAITING_TRANSPORT", "OTHER")})
        self.assertEqual(found["GAME_ICON_NOT_CONNECTED"]["entities"]["count"], 3)
        self.assertIn("位置不全", found["GAME_ICON_NOT_CONNECTED"]["detail"])
        self.assertTrue(res["health_ok"])

    def test_icons_already_judged_red_are_not_listed_twice(self):
        _, issues, _ = self.icons({"Water Notification": 2})
        self.assertIn("WATER_SERVICE_GAP", issues)
        self.assertNotIn("GAME_ICON_NO_WATER", issues)

    def test_dirty_water_is_pollution_and_the_water_red_light_is_not_repeated(self):
        _, issues, _ = self.icons({"Dirty Water Notification": 1, "Air Pollution Notification": 1})
        self.assertEqual(issues["GAME_ICON_POLLUTION"]["entities"]["count"], 2)
        self.assertNotIn("GAME_ICON_NO_WATER", issues)
        short = "Water Not Enough Production Notification"
        _, issues, _ = self.icons({"Water Notification": 1, short: 1})
        self.assertNotIn("GAME_ICON_NO_WATER", issues)
        _, issues, _ = self.icons({short: 1})
        self.assertIn("GAME_ICON_NO_WATER", issues)

    def test_no_icons_is_quiet_and_no_icon_block_is_unchecked(self):
        _, issues, advisories = self.icons({})
        self.assertFalse([c for c in issues if c.startswith("GAME_ICON_")])
        self.assertNotIn("GAME_ICONS_UNCHECKED", advisories)
        self.assertIn("GAME_ICONS_UNCHECKED", systems(snapshot())[2])


class SafetyCapacityTests(Unconfirmed):
    def safety(self, police=None, fire=None):
        data = {"police": {"arrested": 1, "jailed": 1, "jailCapacity": 80, "prisoners": 0, "prisons": 0,
                           "prisonCapacity": 0, **(police or {})},
                "fire": {"engines": 4, "enginesAvailable": 4, "averageFireHazard": 7.0, **(fire or {})}}
        facts = {"schemaVersion": 1, "gameVersion": "g", "bridgeVersion": "b",
                 "sections": {"safety": {"ok": True, "data": data}}}
        return systems(snapshot(city_facts=facts))

    codes = ("JAIL_FULL", "PRISON_MISSING", "PRISON_FULL", "FIRE_ENGINES_ALL_OUT")

    def test_capacity_findings(self):
        cases = (
            ({}, {}, set()),
            ({"arrested": 80}, {}, {"JAIL_FULL"}),
            ({"stationFacilities": {"items": [{"prefab": "PoliceStation01", "occupied": 25, "capacity": 25}]}}, {},
             {"JAIL_FULL"}),
            ({"prisoners": 3}, {}, {"PRISON_MISSING"}),
            ({"prisoners": 3, "prisons": 1, "prisonCapacity": 100}, {}, set()),
            ({"prisoners": 100, "prisons": 1, "prisonCapacity": 100}, {}, {"PRISON_FULL"}),
            ({}, {"enginesAvailable": 0}, {"FIRE_ENGINES_ALL_OUT"}),
        )
        for police, fire, expected in cases:
            with self.subTest(police=police, fire=fire):
                res, issues, _ = self.safety(police, fire)
                self.assertEqual(set(issues) & set(self.codes), expected)
                self.assertTrue(res["health_ok"])
                for code in expected:
                    self.assertIn("未对表", issues[code]["detail"])

    def test_a_missing_reading_is_named_not_passed(self):
        for police, fire, what in (({"prisons": None}, {}, "监狱"), ({"prisonCapacity": None}, {}, "监狱"),
                                   ({"prisoners": None}, {}, "监狱"), ({"jailed": None}, {}, "拘留占用"),
                                   ({}, {"enginesAvailable": None}, "消防车占用"),
                                   ({}, {"averageFireHazard": None}, "火险")):
            with self.subTest(police=police, fire=fire):
                advisories = self.safety(police, fire)[2]
                self.assertIn(what, advisories["SAFETY_CAPACITY_UNCHECKED"]["detail"])

    def test_unreadable_section_is_unchecked(self):
        self.assertIn("SAFETY_CAPACITY_UNCHECKED", systems(snapshot())[2])
        self.assertNotIn("SAFETY_CAPACITY_UNCHECKED", self.safety()[2])


class GrowthInputTests(unittest.TestCase):
    def test_bridge_scale_happiness_is_a_hint_and_the_compat_scale_keeps_its_threshold(self):
        def run(data):
            found = city_growth_check.check(data, mode="unlimited", mode_source="cli")["priorities"]
            return {p["code"]: (p["priority"], p["severity"]) for p in found}

        bridge = {"_source_aligned": True, "city": {"population": 1000}, "wellbeing": {"Garbage": -1.0}}
        self.assertEqual(run(bridge)["SERVICE_DEFICIT_GARBAGE"], ("P2", "medium"))
        compat = {"city": {"population": 1000}, "services": {"happiness_factors": {"Garbage": -1.0}}}
        self.assertEqual(run(compat)["SERVICE_DEFICIT_GARBAGE"], ("P1", "high"))

    def test_happiness_factors_from_the_bridge_reach_growth_and_missing_ones_are_named(self):
        base = {"_source_aligned": True, "city": {"population": 1000}}
        res = city_growth_check.check(dict(base, wellbeing={"Crime": -2.0}), mode="unlimited", mode_source="cli")
        self.assertIn("SERVICE_DEFICIT_CRIME", {p["code"] for p in res["priorities"]})
        self.assertNotIn("service_deficit", res["summary"]["micro_unobserved"])
        res = city_growth_check.check(base, mode="unlimited", mode_source="cli")
        self.assertIn("service_deficit", res["summary"]["micro_unobserved"])


def facts(demand=None, lines=None, rows=(), **sections):
    return {"city_facts": {"schemaVersion": 1, "gameVersion": "g", "bridgeVersion": "b",
                           "sections": {k: {"ok": True, "data": v} for k, v in sections.items()}},
            **({"demand": demand} if demand else {}), **({"transit_lines": {"lines": lines}} if lines else {}),
            "buildings": buildings(*rows)}


class ReadingsTests(Unconfirmed):
    """每项一组应报和不应报的对照。"""

    def read(self, **kwargs):
        view = {}
        city_facts.flag_readings(view, facts(**kwargs))
        found = {f["code"]: f for f in view.get("bridge_findings", [])}
        self.assertLessEqual({f["severity"] for f in found.values()}, {"medium"})
        return found, {code: detail for code, detail, _ in view["bridge_advisories"]}

    def test_old_bridge_says_unchecked(self):
        view = {}
        city_facts.flag_readings(view, {})
        self.assertEqual([a[0] for a in view["bridge_advisories"]], ["CITY_READINGS_UNCHECKED"])
        self.assertNotIn("bridge_findings", view)
        found, advisories = self.read(climate={})
        self.assertEqual(found, {})
        for what in ("迁出原因与住房", "储量与进出口", "货运方式", "殡葬能力", "受污染住宅", "停车", "旅游读数", "电厂出力", "站点候车"):
            self.assertIn(what, advisories["CITY_READINGS_UNCHECKED"])

    def test_moving_away_for_lack_of_homes(self):
        def run(short, homeless):
            return self.read(population={"population": 10000, "movedAway": short,
                                         "movedAwayByReason": {"NoSuitableProperty": short}},
                             housing={"homelessHouseholds": homeless,
                                      "total": {"households": 4000, "occupancyPercent": 99, "vacant": 3}})[0]
        self.assertEqual(run(100, 0)["HOUSING_SHORTAGE"]["entities"]["no_suitable_property"], 100)
        self.assertIn("未对表", run(0, 40)["HOUSING_SHORTAGE"]["detail"])
        self.assertNotIn("HOUSING_SHORTAGE", run(99, 39))

    def test_demand_without_vacant_lots(self):
        demand = {"residential": {"buildingDemand": {"highDensity": 100, "lowDensity": 59}},
                  "commercial": {"buildingDemand": 80}}

        def run(shop_lots, high_on_market):
            return self.read(demand=demand, landUse={"zones": [
                {"areaType": "Commercial", "density": "Low", "office": False, "vacantLots": shop_lots}]},
                housing={"byDensity": {"high": {"vacantOnMarket": high_on_market}, "low": {"vacantOnMarket": 0}}})[1]
        text = run(0, 0)["DEMAND_WITHOUT_LOTS"]
        self.assertIn("高密住宅 100、商业 80", text)
        self.assertNotIn("低密", text)
        self.assertNotIn("DEMAND_WITHOUT_LOTS", run(3, 5))

    def test_too_little_land_zoned_is_reported_with_the_kinds_that_are_short(self):
        def run(homes_empty=0, wants=100, population=5000, industry=20, **zoning):
            level = {"lowDensity": wants, "mediumDensity": wants, "highDensity": 0}
            zones = {"EU Residential Low": [4000, homes_empty], "EU Residential Medium": [16000, homes_empty],
                     "Industrial Manufacturing": [10000, 100]}
            data = {"city_overview": {"population": population, "populationWithMoveIn": population},
                    "demand": {"residential": {"buildingDemand": level}, "commercial": {"buildingDemand": 0},
                               "industrial": {"buildingDemand": industry}, "office": {"buildingDemand": 0}},
                    "zoning": {"zonableCells": 200000, "zonedCells": 30000, "byZone": {
                        name: {"cells": n, "occupied": n - free, "empty": free} for name, (n, free) in zones.items()}, **zoning}}
            return city_growth_check.zoning_land(data)

        land = run()
        self.assertEqual((land["zoned_pct"], land["filled_pct"], land["unzoned_ha"]), (15.0, 99.7, 1088.0))
        self.assertEqual(land["short"], ["low", "medium"])  # 工业长满但需求低，不建议
        self.assertEqual(run(industry=100)["short"], ["low", "medium", "industrial"])
        self.assertIn("zoning_release", land["advice"])
        for name, quiet in {"需求低": run(wants=59), "刚放过一大批": run(homes_empty=2000), "没人": run(population=0),
                            "可划的不多": run(zonableCells=40000)}.items():
            with self.subTest(name):
                self.assertEqual(quiet["status"], "OBSERVED")
                self.assertNotIn("message", quiet)
        for name, unread in {"没给 byZone": run(byZone=None), "没给可划格数": run(zonableCells=None), "需求读不到": run(wants=None)}.items():
            with self.subTest(name):
                self.assertEqual(unread["status"], "UNOBSERVABLE_MANUAL_CHECK")
                self.assertNotIn("message", unread)

    def test_deposit_left_idle_while_goods_are_imported(self):
        def run(extraction, share):
            return self.read(naturalResources={"resources": [
                {"resource": "ore", "available": 50000, "extractionPerMonth": extraction}]},
                trade={"resources": [{"resource": "Coal", "importSharePercent": share}]})[0]
        idle = run(0, 100)["RESOURCE_IDLE_WITH_IMPORTS"]
        self.assertEqual(idle["entities"]["resources"]["ore"]["imports"], {"Coal": 100})
        self.assertIn("储量读数 50,000", idle["detail"])
        self.assertNotIn("格", idle["detail"])
        self.assertEqual(run(10, 100), {})
        self.assertEqual(run(0, 75), {})

    def test_all_freight_by_truck(self):
        def run(train):
            return self.read(transit={"cargoByMode": [{"mode": "Truck", "amountPerMonth": 5000},
                                                      {"mode": "Train", "amountPerMonth": train}]})[1]
        self.assertIn("FREIGHT_ALL_TRUCK", run(0))
        self.assertNotIn("FREIGHT_ALL_TRUCK", run(1))

    def test_deaths_outrun_disposal(self):
        def run(deaths, room):
            return self.read(healthcare={"deathcare": {"deathRate": deaths, "processingRate": 50.0,
                                                       "cemeteryStored": 0, "cemeteryCapacity": room}})[0]
        self.assertIn("DEATHCARE_CAPACITY_SHORT", run(80, 0))
        self.assertEqual(run(80, 90), {})
        self.assertEqual(run(50, 0), {})

    def test_more_children_than_seats(self):
        def run(children):
            return self.read(population={"population": 9, "children": children, "teens": 1, "seniors": 2},
                             education={"levels": [{"level": "elementary", "capacity": 100}]})[1]
        self.assertIn("儿童 101 人 > 小学学位 100", run(101)["DEMOGRAPHIC_OUTLOOK"])
        self.assertNotIn("None", run(101)["DEMOGRAPHIC_OUTLOOK"])
        self.assertNotIn("DEMOGRAPHIC_OUTLOOK", run(100))

    def test_polluted_homes(self):
        def run(count):
            return self.read(pollutionSources={"affected": {"residentialBuildings": count, "air": count,
                                                            "totalResidentialBuildings": 50}})[0]
        self.assertEqual(run(2)["POLLUTED_HOMES"]["entities"]["air"], 2)
        self.assertEqual(run(0), {})

    def test_parking_none_and_oversize(self):
        def run(capacity, lot):
            return self.read(population={"population": 10}, parking={"capacity": capacity, "facilities": {
                "items": [{"prefab": "ParkingHall01", "capacity": lot}]}})[1]
        self.assertIn("PARKING_NONE", run(0, 0))
        self.assertIn("PARKING_LOT_OVERSIZE", run(600, 501))
        self.assertEqual([c for c in run(500, 500) if c.startswith("PARKING")], [])

    def test_idle_taxi_depot(self):
        def run(trips):
            return self.read(rows=[building("TaxiDepot01", 0, 0)], transit={"passengersByMode": [
                {"mode": "Taxi", "citizensPerMonth": trips, "touristsPerMonth": 0}]})[1]
        self.assertIn("TAXI_DEPOT_IDLE", run(0))
        self.assertNotIn("TAXI_DEPOT_IDLE", run(2))

    def test_tourism_is_reported_without_a_verdict(self):
        def run(used):
            return self.read(population={"population": 10}, leisure={
                "attractiveness": 6, "touristCount": 3, "lodging": {"used": used, "total": 10}})
        found, advisories = run(10)
        self.assertEqual(found, {})
        self.assertIn("客房已住满", advisories["TOURISM_READING"])
        self.assertNotIn("住满", run(9)[1]["TOURISM_READING"])

    def test_forestry_without_watchtower(self):
        def run(*rows, cut=10):
            return self.read(rows=rows, naturalResources={"resources": [
                {"resource": "forest", "available": 1, "extractionPerMonth": cut}]})[1]
        self.assertIn("WATCHTOWER_MISSING", run())
        self.assertNotIn("WATCHTOWER_MISSING", run(building("FirewatchTower01", 0, 0)))
        self.assertNotIn("WATCHTOWER_MISSING", run(cut=0))

    def test_idle_plants_battery_and_dry_pump(self):
        def run(demand_mw, charge, capacity):
            mw = city_facts.POWER_UNITS_PER_MW
            plant = {"type": "fuel", "capacity": 20 * mw, "lastProduction": 0}
            return self.read(
                climate={"electricityMultiplierNow": 1.0, "year": {"electricityMultiplierPeak": 1.0}},
                electricity={"production": 100 * mw, "consumption": demand_mw * mw, "destroyedPlants": {"capacity": 0},
                             "mixedSolarMax": 0, "producersByType": {"solar": {"capacity": 0, "nominalCapacity": 0}},
                             "producers": {"items": [plant, plant]}, "batteryCharge": charge, "batteryCapacity": 5},
                water={"pumps": {"items": {"items": [{"prefab": "Pump", "capacity": capacity}]}}})[1]
        spare = run(50, 0, 0)
        self.assertIn("其中 2 座（40 MW）", spare["POWER_PLANTS_IDLE"])
        self.assertIn("BATTERY_EMPTY", spare)
        self.assertIn("WATER_PUMP_DRY", spare)
        self.assertIn("其中 1 座", run(60, 1, 1)["POWER_PLANTS_IDLE"])
        tight = run(80, 1, 1)
        self.assertEqual([c for c in ("POWER_PLANTS_IDLE", "BATTERY_EMPTY", "WATER_PUMP_DRY") if c in tight], [])

    def test_stop_queue_beyond_one_vehicle(self):
        def run(waiting):
            return self.read(lines=[{"name": "一号线", "type": "bus", "stopList": [
                {"waitingPassengers": waiting, "position": {"x": 1, "z": 2}}]}],
                transit={"passengersByMode": [{"mode": "Bus", "lineVehicles": 2, "vehicleCapacityNow": 100}]})[0]
        self.assertEqual(run(51)["STOP_QUEUE"]["entities"]["longest"], 51)
        self.assertEqual(run(50), {})

    def test_stop_queue_on_metro_uses_the_subway_capacity(self):
        def run(waiting, mode="Subway"):
            return self.read(lines=[{"name": "一号线", "type": "metro", "stopList": [{"waitingPassengers": waiting}]}],
                             transit={"passengersByMode": [
                                 {"mode": mode, "lineVehicles": 2, "vehicleCapacityNow": 2160}]})
        self.assertEqual(run(1081)[0]["STOP_QUEUE"]["entities"]["longest"], 1081)
        found, advisories = run(1080)
        self.assertNotIn("STOP_QUEUE", found)
        self.assertNotIn("站点候车", advisories["CITY_READINGS_UNCHECKED"])
        found, advisories = run(9, mode="Bus")  # 读不到地铁载客量
        self.assertNotIn("STOP_QUEUE", found)
        self.assertIn("读不到 metro 每车载客量", advisories["CITY_READINGS_UNCHECKED"])

    def test_missing_keys_are_named_unchecked(self):
        demand = {"residential": {"buildingDemand": {"lowDensity": 100}}, "commercial": {"buildingDemand": 80}}
        zones = {"zones": [{"areaType": "Commercial", "density": "Low", "office": False, "vacantLots": 3}]}
        stocked = {"byDensity": {"low": {"vacantOnMarket": 0}}}

        def unchecked(demand=demand, housing=stocked, **sections):
            return self.read(demand=demand, landUse=zones, housing=housing, **sections)[1]["CITY_READINGS_UNCHECKED"]

        full = unchecked()
        for name in ("低密住宅需求", "商业需求", "在售空房"):
            self.assertNotIn(name, full)
        self.assertIn("低密住宅需求", unchecked(demand={"commercial": demand["commercial"]}))
        self.assertIn("商业需求", unchecked(demand={"residential": demand["residential"]}))
        self.assertIn("低密住宅在售空房", unchecked(housing={}))
        plants = {"items": [], "truncated": True}
        self.assertIn("电厂出力（清单截断）", unchecked(electricity={"producers": plants}))
        for name in ("电池电量", "泵站能力"):
            self.assertIn(name, full)
        read = unchecked(electricity={"batteryCharge": 1, "batteryCapacity": 2}, water={"pumps": {"items": {"items": []}}})
        for name in ("电池电量", "泵站能力"):
            self.assertNotIn(name, read)

    def test_wired_into_the_audit_without_touching_health(self):
        res, issues, _ = systems(snapshot(**facts(pollutionSources={"affected": {"residentialBuildings": 1}})))
        self.assertEqual(issues["POLLUTED_HOMES"]["severity"], "medium")
        self.assertTrue(audit_city_systems._health_ok_from_issues([issues["POLLUTED_HOMES"]]))


class IconAndMailTests(Unconfirmed):
    def test_out_of_fuel_has_its_own_group(self):
        res, issues, _ = systems(snapshot(notifications={"countsByType": {"Out Of Fuel": 2}}))
        self.assertIn("GAME_ICON_NO_FUEL", issues)

    def test_thin_mail_coverage_is_a_reminder(self):
        def run(share):
            return city_facts.findings({"serviceCoverage": {"services": [
                {"service": "PostService", "residentialBuildings": 100, "coveredPercent": share}]}}, 100)
        self.assertEqual([f["severity"] for f in run(0)], ["medium"])
        self.assertEqual(run(50), [])


class HistoryTests(unittest.TestCase):
    def test_readings_are_kept_and_unread_ones_are_absent(self):
        data = facts(population={"homeless": 4, "movedAway": 9, "movedAwayByReason": {"NoSuitableProperty": 7}},
                     transit={"passengersByMode": [{"mode": "Bus", "citizensPerMonth": 3, "touristsPerMonth": 1}]},
                     lines=[{"stopList": [{"waitingPassengers": 8}]}],
                     rows=[building("EU_ResidentialLow01_L2_2x2", 0, 0, "residential"),
                           building("EU_ResidentialLow02_L5_2x2", 8, 0, "residential")])
        data["gridmaps"] = {"landValue": {"textureSize": 2, "worldMin": -10.0, "cellSize": 10.0,
                                          "values": [1, 2, 3, 40]}}
        found = record_metrics.trend_of(data)
        self.assertEqual({k: found[k] for k in ("homeless", "moved_away_no_property", "passengers_bus",
                                                "longest_stop_queue", "building_level_residential",
                                                "land_value_residential_median")},
                         {"homeless": 4, "moved_away_no_property": 7, "passengers_bus": 4, "longest_stop_queue": 8,
                          "building_level_residential": 3.5, "land_value_residential_median": 40})
        self.assertEqual(record_metrics.trend_of({}), {})


if __name__ == "__main__":
    unittest.main()
