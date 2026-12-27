"""拆设施、搬迁、环岛：离线校验、展开、批准点名，以及用假桥施工到一半断掉再续。"""
from __future__ import annotations

import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_campaign  # noqa: E402
import city_plan  # noqa: E402
import plan_buildings  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_parts  # noqa: E402
import plan_review  # noqa: E402
import plan_rework  # noqa: E402
from test_build_campaign import CampaignCase, CampaignCity  # noqa: E402
from test_city_plan import _old_road, house, old_town, rework_plan  # noqa: E402
from test_plan_buildings import PLAYGROUND, WING  # noqa: E402
from test_plan_executor import ExecutorCase, RoadworkCity, killed, timeout, xz  # noqa: E402

SCHOOL, PUMP, TOWER, GROWN, ONEWAY = "ElementarySchool01", "WaterPumpingStation01", "NationalTower01", "EU_ResidentialLow01_L1_2x2", "Small Road Oneway"
INCINERATOR = "IncinerationPlant01"


def info(name: str, unique: bool = False, **service) -> dict:
    return {"name": name, "building": {"lotMeters": {"width": 32, "depth": 32}}, "service": service,
            "placement": {"flags": "RoadSide, OnGround" + (", Unique" if unique else "")}}


def with_prefabs(plan: dict) -> dict:
    plan["prefabs"].update({SCHOOL: info(SCHOOL, studentCapacity=1000, educationLevel=1), TOWER: info(TOWER, True), PUMP: info(PUMP, waterCapacity=100),
                            ONEWAY: {"name": ONEWAY, "network": {"width": 16, "maxSlope": 0.2}},
                            **{name: {"name": name, "network": {"width": width, "maxSlope": 0.2}} for name, width in (
                                ("Medium Road", 24), ("Large Road", 32), ("Small Road", 16))}})
    return plan


def removal(kind: str, name: str, at: tuple = (), item_id: str = "RM1", phase: int = 1, **extra) -> dict:
    return {"id": item_id, "phase": phase, "kind": kind, "name": name, **({"at": list(at)} if at else {}), **extra}


def placed(index: int, prefab: str, x: float, z: float, kind: str = "service/other") -> dict:
    return {"entity": {"index": index, "version": 1}, **house(x, z, prefab, kind), "lotMeters": {"width": 32, "depth": 32}}


def city_facts(buildings: list[dict]) -> dict:
    """按现有建筑现算的城市事实：水泵每座 100，用 80；小学清单。"""
    def rows(prefab: str, **values) -> dict:
        found = [{"entity": b["entity"], "prefab": prefab, "position": b["position"], "efficiencyPercent": 100, **values}
                 for b in buildings if b["prefab"] == prefab]
        return {"items": found, "truncated": False}
    empty = {"items": [], "truncated": False}
    return {"water": {"freshConsumption": 80, "sewageConsumption": 0, "pumps": {"items": rows(PUMP, capacity=100, lastProduction=40)},
                      "outlets": {"items": empty}, "buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0},
            "electricity": {"consumption": 0, "producers": empty, "transformers": {"throughput": 0, "items": empty}, "buildingsWithoutPower": 0},
            "garbage": {"facilities": empty}, "education": {"facilities": rows(SCHOOL, level="elementary", capacity=1000)},
            "healthcare": {}, "safety": {}}


def garbage_facts(old: dict, new: dict, **capacity) -> dict:
    def plant(building: dict) -> dict:
        return {**building, "processingCapacity": 100, "efficiencyPercent": 100, "industrialWasteOnly": False, "processingRate": 0}

    backup = {**plant(new), **capacity}
    if backup.get("industrialWasteOnly") is None:
        del backup["industrialWasteOnly"]
    return {"accumulationRate": 50, "facilities": {"truncated": False, "items": [plant(old), backup]}}


# ------------------------------------------------------------------ 离线

class RemovalPlanTests(unittest.TestCase):
    def data(self, *buildings: dict, stops: list | None = None) -> dict:
        data = old_town(buildings=list(buildings), stops=stops or [])
        data["city_facts"] = {"schemaVersion": 1, "stalenessWarning": None,
                              "sections": {name: {"ok": True, "data": body} for name, body in city_facts(list(buildings)).items()}}
        return data

    def found(self, plan: dict, data: dict, level: str = "errors", **options) -> set[str]:
        return {e["code"] for e in city_plan.validate(with_prefabs(plan), data, **options)[level]}

    def test_facility_is_removed_when_another_remains(self) -> None:
        plan = rework_plan(removals=[removal("building", SCHOOL, (-500, 300), service="education")])
        two = placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, -500, 100)
        self.assertEqual(self.found(plan, self.data(*two)), set())
        self.assertIn("REMOVAL_LAST_ONE", self.found(plan, self.data(two[0])))
        later = rework_plan(removals=[removal("building", SCHOOL, (-500, 300), service="education", phase=2)],
                            facilities=[{"id": "F1", "phase": 1, "service": "education", "place": "free", "prefab": SCHOOL, "x": -500, "z": 100, "rotation": 0}])
        for phase, wanted in ((None, "warnings"), (plan_review.Phases([1, 2]), "warnings"), (2, "errors")):  # 替代还没建，轮到拆才拦
            code = "REMOVAL_WAITS_REPLACEMENT" if wanted == "warnings" else "REMOVAL_LAST_ONE"
            self.assertIn(code, self.found(later, self.data(two[0]), wanted, phase=phase))

    def test_offline_refusals(self) -> None:
        at = (-500, 300)
        for code, item, buildings in (
                ("REMOVAL_NOT_FOUND", removal("building", SCHOOL, (-500, 310), service="education"), [placed(1, SCHOOL, *at)]),
                ("DEMOLISH_PROTECTED", removal("building", "RuinsStoneCairns01", at, service="landmark"), [placed(1, "RuinsStoneCairns01", *at)]),
                ("REMOVAL_ORIGIN_UNKNOWN", removal("building", "CN_LandmarkTower", at, service="landmark"), [placed(1, "CN_LandmarkTower", *at)]),
                ("REMOVAL_NOT_GROWABLE", removal("building", "Depot_2x2", at), [placed(1, "Depot_2x2", *at)]),
                ("BAD_FIELD", removal("building", SCHOOL, at), [placed(1, SCHOOL, *at)]),
                ("BAD_FIELD", removal("net", "Water Pipe", net="road", segments=[{"prefab": "Water Pipe", "from": [0, 0], "to": [9, 0]}]), [])):
            with self.subTest(code=code, item=item["name"]):
                self.assertIn(code, self.found(rework_plan(removals=[item]), self.data(*buildings)))
        built = removal("building", "CN_LandmarkTower", at, service="landmark", player_built="市长 12-20 批准后自己放的")
        self.assertEqual(self.found(rework_plan(removals=[built]), self.data(placed(1, "CN_LandmarkTower", *at))), set())

    def test_net_must_really_be_what_the_plan_calls_it(self) -> None:
        def codes(name: str, net: str, **prefabs) -> set[str]:
            plan = rework_plan(removals=[removal("net", name, net=net, segments=[{"prefab": name, "from": [0, 500], "to": [90, 500]}])])
            plan["prefabs"].update(prefabs)
            return self.found(plan, self.data())
        for name, net in (("Highway", "path"), ("Large Road", "path"), ("Double Train Track", "path"), ("Small Water Pipe", "path"),
                          ("High-voltage Line", "pipe"), ("没见过的路", "path")):
            self.assertIn("BAD_FIELD", codes(name, net), name)
        self.assertIn("BAD_FIELD", codes("Concrete Path", "path", **{"Concrete Path": {"type": "RoadPrefab"}}))  # 名字像步道，其实是道路
        for name, net in (("Concrete Pathway Small", "path"), ("TwoWayBikePath", "path"), ("Small Water Pipe", "pipe"), ("High-voltage Line", "power")):
            self.assertEqual(codes(name, net), set(), name)
        self.assertEqual(codes("没见过的路", "path", 没见过的路={"type": "PathwayPrefab"}), set())

    def test_same_thing_cannot_be_claimed_twice(self) -> None:
        data = self.data(placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900))
        torn = removal("building", SCHOOL, (-500, 300), service="education")
        other = {**move(to={"place": "free", "x": -300, "z": 100, "rotation": 0}), "id": "MV2"}
        for fields in ({"removals": [torn], "relocations": [move()]}, {"relocations": [move(), other]}, {"removals": [torn, {**torn, "id": "RM2"}]}):
            self.assertIn("REMOVAL_DUPLICATE", self.found(rework_plan(**fields), data))
        self.assertNotIn("REMOVAL_DUPLICATE", self.found(rework_plan(removals=[removal("tree", "PineTree01", (0, 0)), removal("tree", "PineTree01", (1.5, 0), "RM2")]), data))

    def test_same_facility_is_not_rebuilt_on_the_cleared_spot(self) -> None:
        data = self.data(placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900))
        for phase, x, refused in ((1, -500, True), (2, -500, True), (1, -440, False)):
            plan = rework_plan(removals=[removal("building", SCHOOL, (-500, 300), service="education")], facilities=[
                {"id": "F1", "phase": phase, "service": "education", "place": "free", "prefab": SCHOOL, "x": x, "z": 300, "rotation": 90}])
            self.assertEqual("REMOVAL_REBUILT" in self.found(plan, data), refused, (phase, x))

    def test_an_extra_garage_is_not_another_depot(self) -> None:
        depot, plan = placed(30, "BusDepot01", -500, 300), rework_plan(removals=[removal("building", "BusDepot01", (-500, 300), service="transit")])
        for other, refused in (("BusDepot01 Extra Garage", True), ("BusDepot01", False)):
            data = self.data(depot, placed(31, other, -460, 300))
            data["transit_lines"] = {"lines": [{"type": "bus", "name": "一路", "stops": 4}]}
            self.assertEqual("REMOVAL_LAST_ONE" in self.found(plan, data), refused, other)

    def test_water_that_would_run_short_is_refused(self) -> None:
        plan = rework_plan(removals=[removal("building", PUMP, (-500, 300), service="water")])
        data = self.data(placed(1, PUMP, -500, 300), placed(2, PUMP, -500, 100))
        self.assertNotIn("REMOVAL_LAST_ONE", self.found(plan, data))
        data["city_facts"]["sections"]["water"]["data"]["freshConsumption"] = 150
        self.assertIn("REMOVAL_LAST_ONE", self.found(plan, data))
        del data["city_facts"]
        self.assertIn("DATA_MISSING", self.found(plan, data))

    def test_an_already_built_replacement_cannot_add_future_capacity(self) -> None:
        replacement = {"id": "F1", "phase": 1, "service": "water", "place": "free", "prefab": PUMP,
                       "x": -500, "z": 100, "rotation": 0}
        plan = rework_plan(removals=[removal("building", PUMP, (-500, 300), service="water", phase=2)], facilities=[replacement])
        old, new = placed(1, PUMP, -500, 300), placed(2, PUMP, -500, 100)
        phase = plan_review.Phases([1, 2])
        before = self.data(old)
        before["city_facts"]["sections"]["water"]["data"]["freshConsumption"] = 150
        self.assertIn("REMOVAL_WAITS_REPLACEMENT", self.found(plan, before, "warnings", phase=phase))
        after = self.data(old, new)
        self.assertNotIn("REMOVAL_LAST_ONE", self.found(plan, after, phase=phase))
        after["city_facts"]["sections"]["water"]["data"]["freshConsumption"] = 150
        self.assertIn("REMOVAL_LAST_ONE", self.found(plan, after, phase=phase))
        self.assertNotIn("REMOVAL_WAITS_REPLACEMENT", self.found(plan, after, "warnings", phase=phase))

    def test_garbage_replacement_needs_usable_general_waste_capacity(self) -> None:
        old, new = placed(1, INCINERATOR, -500, 300), placed(2, INCINERATOR, -500, 100)
        plan = rework_plan(removals=[removal("building", INCINERATOR, (-500, 300), service="garbage")])
        data = self.data(old, new)
        section = data["city_facts"]["sections"]["garbage"]
        for fields, wanted in (({"efficiencyPercent": 0}, "REMOVAL_LAST_ONE"), ({"efficiencyPercent": 40}, "REMOVAL_LAST_ONE"),
                               ({"industrialWasteOnly": True}, "REMOVAL_LAST_ONE"),
                               ({"industrialWasteOnly": None}, "DATA_MISSING"), ({}, None)):
            with self.subTest(fields=fields):
                section["data"] = garbage_facts(old, new, **fields)
                codes = self.found(plan, data)
                self.assertEqual(codes & {"REMOVAL_LAST_ONE", "DATA_MISSING"}, {wanted} if wanted else set(), codes)

    def test_line_must_go_before_its_station_or_stop(self) -> None:
        stop = {"entity": {"index": 9, "version": 1}, "type": "bus", "prefab": "BusStop01", "position": {"x": -500, "z": 208},
                "lines": [{"name": "一路"}]}
        plan = rework_plan(removals=[removal("stop", "BusStop01", (-500, 208), type="bus")])
        self.assertIn("REMOVAL_IN_USE", self.found(plan, self.data(stops=[stop])))
        plan["removals"].append({"id": "RM2", "phase": 1, "kind": "line", "type": "bus", "name": "一路"})
        self.assertNotIn("REMOVAL_IN_USE", self.found(plan, self.data(stops=[stop])))
        stop["station"] = {"index": 1, "version": 1, "prefab": SCHOOL}
        self.assertIn("REMOVAL_STOP_OWNED", self.found(plan, self.data(stops=[stop])))

    def test_a_protected_prefab_cannot_be_removed_as_an_ordinary_tree(self) -> None:
        plan = rework_plan(removals=[removal("tree", "RuinsStoneCairns01", (-450, 100))])
        self.assertIn("DEMOLISH_PROTECTED", self.found(plan, self.data()))

    def test_widening_onto_a_site_not_yet_vacated_is_refused(self) -> None:
        data = self.data(placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900))
        data["road_graph"]["roads"].append(_old_road(50, "Small Road", (-700, 274), (-300, 274), (90, 91)))
        data["road_graph"]["roadsMatched"] = len(data["road_graph"]["roads"])
        for phase, prefab, refused in ((1, "Large Road", True), (2, "Large Road", False), (1, "Small Road Oneway", False)):
            plan = rework_plan(relocations=[move()], roadworks=[widen(phase=phase, prefab=prefab)])
            self.assertEqual("DEPENDS_ON_LATER_PHASE" in self.found(plan, data), refused, (phase, prefab))

    def test_widening_only_waits_for_a_named_removal_in_a_later_phase(self) -> None:
        data = self.data(placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900))
        data["road_graph"]["roads"].append(_old_road(50, "Small Road", (-700, 274), (-300, 274), (90, 91)))
        data["road_graph"]["roadsMatched"] = len(data["road_graph"]["roads"])
        for remove, widen_phase, refused in ((2, 1, True), (1, 1, False), (1, 2, False)):
            with self.subTest(remove=remove, widen=widen_phase):
                school = removal("building", SCHOOL, (-500, 300), service="education", phase=remove)
                plan = rework_plan(removals=[school], roadworks=[widen(phase=widen_phase)])
                self.assertEqual("DEPENDS_ON_LATER_PHASE" in self.found(plan, data, phase=widen_phase), refused)

    def test_a_kit_is_judged_by_what_still_stands_in_its_phase(self) -> None:
        lot = placed(3, "ParkingLot01", -440, 300)
        data = self.data(placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900), lot)
        gone = lambda phase: {"removals": [removal("building", "ParkingLot01", (-440, 300), service="parking", phase=phase)]}  # noqa: E731
        for phase, refused in ((2, True), (1, False)):  # 后期才拆的还压着；同期先拆后装的不算
            errors = self.found(rework_plan(building_upgrades=[kit(PLAYGROUND, offset=[60, 0])], **gone(phase)), data)
            self.assertEqual("DEPENDS_ON_LATER_PHASE" in errors, refused, errors)
        self.assertIn("UPGRADE_OVERLAP", self.found(rework_plan(building_upgrades=[kit(PLAYGROUND, offset=[60, 0])]), data))
        out = {"id": "S", "target": {"prefab": SCHOOL, "at": [-500, 300]}, "out_of_service": True}
        torn = removal("building", SCHOOL, (-500, 300), service="education")
        for name, later, own, wanted in (
                ("后期拆", {"removals": [{**torn, "phase": 2}]}, 1, set()), ("后期搬", {"relocations": [move(phase=2)]}, 1, set()),
                ("拆了再装", {"removals": [torn]}, 2, {"U", "S"}), ("搬走再装", {"relocations": [move()]}, 2, {"U", "S"}),
                ("同期拆", {"removals": [torn]}, 1, {"U", "S"}), ("同期搬，开关排在期末", {"relocations": [move()]}, 1, {"S"})):
            plan = with_prefabs(rework_plan(building_upgrades=[kit(phase=own)], building_settings=[{**out, "phase": own}], **later))
            found = {i for e in city_plan.validate(plan, data)["errors"] if e["code"] == "BUILDING_NOT_FOUND" for i in e["ids"]}
            self.assertEqual(found, wanted, name)

    def test_only_facilities_need_naming_and_unique_moves_need_a_second_consent(self) -> None:
        plan = with_prefabs(rework_plan(removals=[removal("building", SCHOOL, (0, 0), service="education"), removal("building", GROWN, (9, 9), "RM2"),
                                                  removal("tree", "PineTree01", (5, 5), "RM3")],
                                        relocations=[move(prefab=TOWER)]))
        bare = city_plan.approve(plan, [1], "市长", "对话")
        self.assertRegex(city_plan.check_approval(plan, bare, 1), "DEMOLISH_NOT_NAMED: RM1、MV1 ")
        named = city_plan.approve(plan, [1], "市长", "对话", t0=["RM1", "MV1"])
        self.assertIn("GAP_APPROVAL_MISSING: MV1", city_plan.check_approval(plan, named, 1))
        self.assertIsNone(city_plan.check_approval(plan, city_plan.approve(plan, [1], "市长", "对话", named, gap=["MV1"]), 1))
        with self.assertRaisesRegex(ValueError, "UNKNOWN_GAP"):
            city_plan.approve(plan, [1], "市长", "对话", gap=["RM1"])

    def test_steps_build_first_unless_only_one_is_allowed(self) -> None:
        for prefab, wanted in ((SCHOOL, ["MV1", "checkpoint", "rework#settle", "MV1#ready", "MV1#old", "rework#after", "MV1#closed"]),
                               (TOWER, ["checkpoint", "MV1#ready", "MV1#old", "MV1", "rework#after", "MV1#closed"])):
            plan = with_prefabs(rework_plan(relocations=[move(prefab=prefab)]))
            steps = [s["op_id"] for s in city_plan.phase_steps(plan, 1)]
            self.assertEqual([s for s in steps if s != "checkpoint"], [s for s in wanted if s != "checkpoint"])
            self.assertEqual(city_plan.plan_sha256(plan_rework.expanded(plan)), city_plan.plan_sha256(plan))

    def test_new_site_on_the_old_one_is_refused_and_owners_are_found(self) -> None:
        close = rework_plan(relocations=[move(to={"place": "free", "x": -490, "z": 300, "rotation": 0})])
        data = self.data(placed(1, SCHOOL, -500, 300))
        self.assertIn("RELOCATION_TOO_CLOSE", self.found(close, data))
        self.assertNotIn("RELOCATION_TOO_CLOSE", self.found(rework_plan(relocations=[move()]), data))
        self.assertEqual([plan_parts.owner(*pair) for pair in (("relocations", move()), ("roundabouts", {"id": "RB"}),
                                                               ("removals", removal("net", "Water Pipe", net="pipe")), ("removals", removal("stop", "B")))],
                         [plan_parts.PUBLIC, plan_parts.ROAD, plan_parts.UTILITY, plan_parts.TRANSIT])


    def test_a_line_can_stop_at_the_new_site(self) -> None:
        plan = with_prefabs(rework_plan(relocations=[move()], facilities=[{"id": "F1", "phase": 1, "service": "subway", "place": "free", "prefab": SCHOOL,
                                                                            "x": 0, "z": 100, "rotation": 0}],
                                        transit=[{"id": "T1", "phase": 1, "type": "metro", "stops": ["MV1", "F1"]}]))
        steps = {s["op_id"]: s for s in city_plan.phase_steps(plan, 1)}
        self.assertEqual(steps["T1"]["expect"]["stops"], [[-500, 100], [0, 100]])
        self.assertLess(steps["T1"]["seq"], steps["MV1#old"]["seq"])  # 新线先开，再拆旧站


def move(prefab: str = SCHOOL, **extra) -> dict:
    return {"id": "MV1", "phase": 1, "service": "education", "from": {"prefab": prefab, "at": [-500, 300]},
            "to": {"place": "free", "x": -500, "z": 100, "rotation": 0}, **extra}


def widen(phase: int = 1, prefab: str = "Large Road", z: float = 274) -> dict:
    """旧校舍门前 16 m 宽的路换宽。"""
    return {"id": "W1", "phase": phase, "action": "replace", "prefab": prefab, "segments": [{"prefab": "Small Road", "from": [-700, z], "to": [-300, z]}]}


def kit(name: str = WING, phase: int = 1, at: tuple = (-500, 300), prefab: str = SCHOOL, **extra) -> dict:
    return {"id": "U", "phase": phase, "host": {"prefab": prefab, "at": list(at)}, "upgrade": name, **extra}


def crossing(prefab: str = "Medium Road") -> dict:
    data = old_town(_old_road(10, prefab, (-600, 0), (0, 0), (2, 20)), _old_road(11, prefab, (0, 0), (300, 0), (20, 21)),
                    _old_road(12, "Medium Road", (0, 0), (0, 300), (20, 22)), _old_road(13, prefab, (0, -300), (0, 0), (23, 20)))
    data["road_graph"]["roadsMatched"] = len(data["road_graph"]["roads"])
    return data


def ring(**extra) -> dict:
    return {"id": "RB1", "phase": 1, "at": [0, 0], "radius": 40, "prefab": ONEWAY, **extra}


class RoundaboutPlanTests(unittest.TestCase):
    def result(self, data: dict, **extra) -> dict:
        return city_plan.validate(with_prefabs(rework_plan(roundabouts=[ring(**extra)])), data)

    def test_validate_hands_out_the_legs_and_then_passes(self) -> None:
        first = [e for e in self.result(crossing())["errors"] if e["code"] == "ROUNDABOUT_LEGS"]
        self.assertEqual(sorted(tuple(leg["to"]) for leg in first[0]["legs"]), [(-40, 0), (0, -40), (0, 40), (40, 0)])
        done = self.result(crossing(), legs=first[0]["legs"])
        self.assertEqual(done["errors"], [])
        self.assertIn("ROUNDABOUT_NOT_NATIVE", {w["code"] for w in done["warnings"]})
        moved = [{**leg, "to": [leg["to"][0] * 0.99, leg["to"][1]]} if leg["to"][0] > 0 else leg for leg in first[0]["legs"]]
        moved[0] = {**moved[0], "prefab": "Small Road"}
        self.assertIn("ROUNDABOUT_LEGS", {e["code"] for e in self.result(crossing(), legs=moved)["errors"]})

    def test_ring_is_eight_arcs_laid_before_the_stubs_are_cut(self) -> None:
        legs = plan_rework.suggest_legs(crossing(), (0, 0), 40, city_plan)
        plan = with_prefabs(rework_plan(roundabouts=[ring(legs=legs)]))
        steps = city_plan.phase_steps(plan, 1)
        self.assertEqual([s["expect"]["kind"] for s in steps], ["net"] * 8 + ["roadwork_demolish"] * 4 + ["junction"] * 4 + ["ring_ready"])
        for step in steps[:8]:
            (x1, z1), (x2, z2), (x, z) = step["expect"]["from"], step["expect"]["to"], step["expect"]["mid"]
            turn = math.degrees(math.atan2(z2, x2) - math.atan2(z1, x1)) % 360
            self.assertAlmostEqual(turn, 45, places=3)  # 右侧通行：角度递增
            self.assertAlmostEqual(math.hypot(x, z), 40, delta=0.3)
        self.assertEqual({s["params"]["mode"] for s in steps[12:16]}, {"nolights"})
        left = city_plan.phase_steps(with_prefabs(rework_plan(roundabouts=[ring(legs=legs, left_hand=True)])), 1)
        self.assertEqual(left[0]["expect"]["from"], steps[0]["expect"]["to"])

    def test_trunks_and_expressways(self) -> None:
        data = crossing("Large Road")
        legs = plan_rework.suggest_legs(data, (0, 0), 40, city_plan)
        plan = with_prefabs(rework_plan(roundabouts=[ring(legs=legs)]))
        self.assertEqual(city_plan.t0_items(plan), [("RB1", 1)] * len(city_plan.t0_items(plan)))
        self.assertTrue(city_plan.t0_items(plan))  # 拆主干路仍要点名、附对比图
        self.assertIn("T0_APPROVAL_MISSING: RB1", city_plan.check_approval(plan, city_plan.approve(plan, [1], "市长", "对话"), 1))
        self.assertIn("ROUNDABOUT_ARTERIALS", {e["code"] for e in self.result(data, legs=legs)["errors"]})
        named = {**city_plan.approve(plan, [1], "市长", "对话"), "t0": ["RB1"]}
        self.assertIn("COMPARE_MISSING: RB1", city_plan.check_approval(plan, {**named, "compare": {"RB1": ["旧"]}}, 1))  # 手改的批准文件也要图
        self.assertIsNone(city_plan.check_approval(plan, {**named, "compare": {"RB1": ["旧", "新"]}}, 1))
        allowed = self.result(data, legs=legs, reason="市长 12-26 指定")
        self.assertEqual({e["code"] for e in allowed["errors"]}, set())
        self.assertIn("ROUNDABOUT_ARTERIALS", {w["code"] for w in allowed["warnings"]})
        for road in data["road_graph"]["roads"][5:7]:
            road["prefab"] = "Highway"
        legs = plan_rework.suggest_legs(data, (0, 0), 40, city_plan)
        self.assertIn("ROUNDABOUT_EXPRESSWAY", {e["code"] for e in self.result(data, legs=legs)["errors"]})

    def test_hand_must_match_the_city(self) -> None:
        data = crossing()
        data["city_facts"] = {"schemaVersion": 1, "stalenessWarning": None, "sections": {"settings": {"ok": True, "data": {"leftHandTraffic": True}}}}
        legs = plan_rework.suggest_legs(data, (0, 0), 40, city_plan)
        self.assertIn("ROUNDABOUT_HAND", {e["code"] for e in self.result(data, legs=legs)["errors"]})
        self.assertNotIn("ROUNDABOUT_HAND", {e["code"] for e in self.result(data, legs=legs, left_hand=True)["errors"]})


# ------------------------------------------------------------------ 施工

class ReworkCity(RoadworkCity):
    """能拆设施、树、路段的假桥。全城只能放一座的塔、按现有建筑现算的水和学校、线路站点、加建件和服务区都有。"""

    def __init__(self) -> None:
        super().__init__()
        self.buildings = [placed(1, SCHOOL, -500, 300), placed(2, SCHOOL, 1500, 900)]
        self.trees = [{"entity": {"index": 70, "version": 1}, "prefab": "PineTree01", "position": xz(-450, 100)}]
        self.upgrades_of: dict[int, list[str]] = {}
        self.serves: dict[int, list[dict]] = {}
        self.collateral: list[dict] = []
        self.new_errors: list[dict] = []  # 预演新址时的错误
        self.outage = 0
        self.no_stop_demolition = True

    def snapshot(self, revision: int) -> dict:
        data = super().snapshot(revision)
        data["buildings"] = {"buildings": [dict(b) for b in self.buildings]}
        data["transit_stops"] = {"stops": [dict(s) for s in self.stops]}
        data["city_facts"] = self.get("/city/facts", {})
        return data

    def get(self, path: str, q: dict):
        if path == "/city/facts":
            self.facts = {**city_facts(self.buildings), "settings": {"leftHandTraffic": False}}
            self.facts["water"]["buildingsWithoutWater"] = self.outage if len([b for b in self.buildings if b["prefab"] == PUMP]) < 2 else 0
        if path == "/city/objects":
            return {"objects": [t for t in self.trees if math.dist((float(q["x"]), float(q["z"])), (t["position"]["x"], t["position"]["z"])) <= 2]}
        if path == "/city/buildings":
            return {"buildings": [b for b in self.buildings if q["query"] in b["prefab"].casefold()]}
        if path == "/transit/stops":
            return {"stops": [s for s in self.stops if q.get("type") in (None, s["type"]) and math.dist(
                (float(q["x"]), float(q["z"])), (s["position"]["x"], s["position"]["z"])) <= float(q["radius"])]}
        if path == "/buildings/upgrades":
            return {"installed": [{"prefab": name} for name in self.upgrades_of.get(int(q["index"]), [])]}
        if path == "/buildings/service-districts":
            return {"districts": self.serves.get(int(q["index"]), [])}
        if path == "/buildings/policies":
            return {"options": [{"option": "paidParking", "active": q["index"] == "1"}]}
        return super().get(path, q)

    def thing(self, index: str) -> dict | None:
        return next((item for item in (*self.buildings, *self.trees, *self.stops) if str(item["entity"]["index"]) == index), None)

    def post(self, path: str, q: dict):
        if path == "/build/preview/demolish":
            self.posts.append((path, q))
            thing = self.thing(q["index"]) or next(e for e in self.edges() if str(e["road"]["index"]) == q["index"])
            if thing in self.stops and self.no_stop_demolition:
                return 400, {"error": "entity is not a building, road segment, tree/plant or district; refusing to delete"}
            at = thing.get("position") or xz(*((thing["start"][k] + thing["end"][k]) / 2 for k in "xz"))
            gone = [{**(thing.get("entity") or thing["road"]), "prefab": thing["prefab"], "position": at, "building": "facingDegrees" in thing}]
            return {"verdict": "needs_approval" if "facingDegrees" in thing else "pass", "zoning": {"occupiedCells": 0},
                    "result": {"deletedCount": 1 + len(self.collateral), "deleted": gone + self.collateral}}
        if path == "/build/preview/place":
            self.posts.append((path, q))
            errors = [{"type": "AlreadyExists"}] if q["prefab"] == TOWER and any(b["prefab"] == TOWER for b in self.buildings) else []
            errors += self.new_errors
            return {"verdict": "blocked" if errors else "pass", "errors": errors, "errorCount": len(errors)}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/demolish":
            if self.sticky:
                return {"demolished": True}
            if (thing := self.thing(q["index"])) is not None:
                for listed in (self.buildings, self.trees, self.stops):
                    if thing in listed:
                        listed.remove(thing)
                return {"demolished": True}
            parts = [e for e in self.edges() if e["road"]["index"] // 1000 == int(q["index"]) // 1000] if int(q["index"]) >= 1000 else []
            whole = int(q["index"]) // 1000 if parts else int(q["index"])
            self.nets = [n for n in self.nets if n["road"]["index"] != whole]
            for part in parts:
                if str(part["road"]["index"]) != q["index"]:
                    self.nets.append({**part, "road": {"index": max(n["road"]["index"] for n in self.nets) + 1, "version": 1}})
            return {"demolished": True}
        if path == "/buildings/service-districts/set":
            self.serves[int(q["index"])] = [{"entity": dict(zip(("index", "version"), map(int, ref.split(":"))))} for ref in q["districts"].split(",")]
            return {"applied": True}
        if path == "/build/place":
            self.buildings.append(placed(900 + len(self.buildings), q["prefab"], float(q["x"]), float(q["z"])))
            return {"placed": True, "position": xz(float(q["x"]), float(q["z"]))}
        return super().build(path, q)

    def sites(self, prefab: str) -> list[tuple]:
        return sorted((b["position"]["x"], b["position"]["z"]) for b in self.buildings if b["prefab"] == prefab)


class ReworkCase(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = ReworkCity()

    def write_plan(self, plan: dict, phases: tuple = (1,)) -> None:
        self.plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        pictured = sorted({item for item, _ in city_plan.t0_items(plan)})
        images = [self.dir / "old.png", self.dir / "new.png"]
        for image in images:
            image.write_bytes(image.stem.encode())
        named = sorted({*pictured, *(item for item, _ in plan_rework.named_items(plan))})
        approval = city_plan.approve(plan, list(phases), "市长", "对话", t0=named, compare_files={i: list(map(str, images)) for i in pictured},
                                     gap=[item for item, _ in plan_rework.gap_items(plan)])
        self.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")

    def plan(self, **fields) -> dict:
        plan = with_prefabs(self.small_plan(nodes=[], links=[], **fields))
        plan["phases"][0].pop("population_add_max", None)
        return plan

    def build_all(self, **options) -> dict:
        """到检查点就重采重编再接着建。"""
        out = self.run_order(**options)
        if out["code"] == "CHECKPOINT":
            self.next_revision()
            out = self.run_order(**options)
        return out

    def torn(self) -> list[str]:
        return [q["index"] for path, q in self.city.posts if path == "/build/demolish"]


class RemovalRunTests(ReworkCase):
    def school(self, **extra) -> dict:
        return removal("building", SCHOOL, (-500, 300), service="education", **extra)

    def test_widening_cannot_advance_a_later_removal_listed_by_the_bridge(self) -> None:
        self.city.add_net("Small Road", [(-700, 250), (-300, 250)])
        self.start(self.plan(removals=[self.school(phase=2)], roadworks=[widen(z=250)]))
        # 快照几何没判出压占，真预演仍可能列出旧校舍。
        old = self.city.thing("1")
        self.city.condemned = [{**old["entity"], "prefab": SCHOOL, "position": old["position"], "building": True}]
        done = self.run_order()
        self.assertEqual((done["code"], done["op_id"], self.city.formal()), ("DEPENDS_ON_LATER_PHASE", "W1", []), done)

    def test_second_segment_cannot_advance_a_later_removal(self) -> None:
        specs = [((-700, 250), (-600, 250)), ((-600, 250), (-300, 250))]
        for a, b in specs:
            self.city.add_net("Small Road", [a, b])
        road = {**widen(z=250), "segments": [{"prefab": "Small Road", "from": a, "to": b} for a, b in specs]}
        self.start(self.plan(removals=[self.school(phase=2)], roadworks=[road]))
        old = self.city.thing("1")
        hazard = {**old["entity"], "prefab": SCHOOL, "position": old["position"], "building": True}
        post = self.city.post

        def dry(path: str, params: dict):
            if path == "/build/preview/road/replace":
                ids = [params["index"]] if "index" in params else [entry.split(":")[0] for entry in params["roads"].split(";")]
                self.city.condemned = [hazard] if any(self.city.net(int(i))["start"]["x"] == -600 for i in ids) else []
            return post(path, params)

        self.city.post = dry
        done = self.run_order()
        self.assertEqual((done["code"], done["op_id"], self.city.thing("1")), ("DEPENDS_ON_LATER_PHASE", "W1#2", old), done)
        self.assertEqual(len([p for p, _ in self.city.formal() if p == "/build/road/replace"]), 1)

    def test_garbage_supply_is_checked_again_at_the_point_of_removal(self) -> None:
        old, new = placed(1, INCINERATOR, -500, 300), placed(2, INCINERATOR, -500, 100)
        self.city.buildings = [old, new]
        current = garbage_facts(old, new)
        read = self.city.get

        def get(path: str, params: dict):
            body = read(path, params)
            if path == "/city/facts":
                body["sections"]["garbage"]["data"] = current
            return body

        self.city.get = get
        self.start(self.plan(removals=[removal("building", INCINERATOR, (-500, 300), service="garbage")]))
        for fields, code in (({"efficiencyPercent": 0}, "REMOVAL_LAST_ONE"), ({"industrialWasteOnly": True}, "REMOVAL_LAST_ONE"),
                             ({"industrialWasteOnly": None}, "REMOVAL_UNREADABLE")):
            with self.subTest(fields=fields):
                current = garbage_facts(old, new, **fields)
                self.assertEqual((self.run_order()["code"], self.torn()), (code, []))
        current = garbage_facts(old, new)
        self.assertEqual((self.build_all()["code"], self.torn()), ("PHASE_DONE", ["1"]))

    def test_named_school_is_torn_down_and_the_city_checked_afterwards(self) -> None:
        self.start(self.plan(removals=[self.school()]))
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual((self.torn(), self.city.sites(SCHOOL)), (["1"], [(1500, 900)]))
        self.assertEqual(self.states(), {"RM1": "ok", "rework#after": "ok", "RM1#closed": "ok"})
        self.assertGreater(self.city.frame, 1000 + 0.9 * pe.FRAMES_PER_HOUR)  # 走过一小时才核对
        self.assertEqual([(d["kind"], d["prefab"]) for d in out["demolished"]], [("critical", SCHOOL)])
        self.assertTrue(self.verify()["complete"])

    def test_the_site_is_read_again_before_anything_is_sent(self) -> None:
        cases = {"REMOVAL_LAST_ONE": lambda c: c.buildings.pop(1),
                 "REMOVAL_IN_USE": lambda c: c.stops.append({"entity": {"index": 60, "version": 1}, "type": "bus", "prefab": "S", "position": xz(-480, 300),
                                                             "station": {"index": 1}, "lines": [{"name": "一路"}]}),
                 "REMOVAL_UNREADABLE": lambda c: setattr(c, "schools_hidden", True),
                 "REMOVAL_COLLATERAL": lambda c: c.collateral.append({"index": 5, "version": 1, "prefab": "Small Road", "position": xz(0, 0)})}
        for code, spoil in cases.items():
            with self.subTest(code=code):
                self.setUp()
                self.start(self.plan(removals=[self.school()]))
                spoil(self.city)
                if code == "REMOVAL_UNREADABLE":
                    normal = self.city.get
                    self.city.get = lambda path, q: (404, {"error": "unknown endpoint"}) if path == "/city/facts" else normal(path, q)
                self.assertEqual(self.run_order()["code"], code)
                self.assertEqual(self.torn(), [])

    def test_a_grown_house_goes_unnamed_but_a_facility_with_that_name_does_not(self) -> None:
        self.city.buildings.append(placed(3, GROWN, -500, 100, "residential"))
        plan = self.plan(removals=[removal("building", GROWN, (-500, 100))])
        self.assertEqual(plan_rework.named_items(plan), [])
        self.start(plan)
        self.city.buildings[-1]["kind"] = "service/other"
        self.assertEqual(self.run_order()["code"], "REMOVAL_NOT_NAMED")
        self.city.buildings[-1]["kind"] = "residential"
        self.city.buildings[-1]["prefab"] = GROWN.replace("L1", "L3")  # 编单以后升级换了名字，仍是这一栋
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.torn(), ["3"])
        self.city.buildings.append(placed(4, GROWN, -500, 100, "residential"))  # 原地又长出一栋，不算读回旧档
        self.assertEqual((self.run_order()["code"], self.torn()), ("PHASE_DONE", ["3"]))

    def test_another_building_on_the_spot_is_not_taken_for_a_finished_removal(self) -> None:
        self.start(self.plan(removals=[self.school()]))
        self.city.buildings[0]["prefab"] = "FireHouse01"
        self.assertEqual((self.run_order()["code"], self.torn()), ("REMOVAL_TARGET_NOT_FOUND", []))

    def test_tree_goes_and_a_stop_is_listed_as_unsupported(self) -> None:
        self.city.stops = [{"entity": {"index": 80, "version": 1}, "type": "bus", "prefab": "BusStop01", "position": xz(-480, 208), "lines": []}]
        plan = self.plan(removals=[removal("tree", "PineTree01", (-450, 100)), removal("stop", "BusStop01", (-480, 208), "RM2", type="bus")])
        self.assertEqual(plan_rework.named_items(plan), [("RM2", 1)])
        self.assertIn("DEMOLISH_NOT_NAMED", city_plan.check_approval(plan, city_plan.approve(plan, [1], "市长", "对话"), 1))
        self.start(plan)
        out = self.run_order()
        self.assertEqual((out["code"], out["blocked"], self.torn(), self.city.trees), ("PHASE_DONE", {"RM2": "BRIDGE_UNSUPPORTED"}, ["70"], []), out)
        self.assertEqual(self.verify()["missing"], ["RM2"])

    def test_the_station_owned_stop_is_never_sent_for_standalone_demolition(self) -> None:
        stop = {"entity": {"index": 80, "version": 1}, "type": "bus", "prefab": "BusStop01", "position": xz(-480, 208), "lines": []}
        self.city.stops = [stop]
        self.start(self.plan(removals=[removal("stop", "BusStop01", (-480, 208), type="bus")]))
        stop["station"] = {"index": 1, "version": 1, "prefab": SCHOOL}
        done = self.run_order()
        self.assertEqual((done["code"], self.torn()), ("REMOVAL_STOP_OWNED", []), done)
        self.assertNotIn("/build/preview/demolish", [path for path, _ in self.city.posts])

    def test_historical_grown_building_requires_a_clear_read_before_removal(self) -> None:
        self.city.buildings.append(placed(3, GROWN, -500, 100, "residential"))
        self.start(self.plan(removals=[removal("building", GROWN, (-500, 100))]))
        normal = self.city.get
        policy: dict = {"historical": {"value": True}}

        def read(path: str, params: dict):
            if path == "/ping":
                return {"capabilities": ["buildingHistorical"]}
            if path == "/buildings/policies":
                self.assertEqual((params["index"], params["version"]), ("3", "1"))
                return policy
            return normal(path, params)

        self.city.get = read
        self.assertEqual((self.run_order()["code"], self.torn()), ("DEMOLISH_PROTECTED", []))
        policy.clear()
        self.assertEqual((self.run_order()["code"], self.torn()), ("BRIDGE_READ_FAILED", []))
        policy.update(historical={"value": False})
        self.assertEqual((self.run_order()["code"], self.torn()), ("PHASE_DONE", ["3"]))

    def test_pipe_is_found_by_name_and_line(self) -> None:
        self.city.add_net("Water Pipe", [(-600, 500), (-400, 500)], flowPercent=None)
        self.start(self.plan(removals=[removal("net", "Water Pipe", net="pipe", segments=[{"prefab": "Water Pipe", "from": [-600, 500], "to": [-400, 500]}])]))
        out = self.build_all()
        self.assertEqual((out["code"], self.torn()), ("PHASE_DONE", ["6"]), out)

    def pipe(self, z: float = 500, net: str = "pipe", name: str = "Small Water Pipe", **extra) -> dict:
        return removal("net", name, net=net, segments=[{"prefab": name, "from": [-600, z], "to": [-400, z]}], **extra)

    def test_a_road_on_site_is_never_torn_as_a_path(self) -> None:
        self.city.add_net("Concrete Pathway Small", [(-600, 500), (-400, 500)])  # 带车流读数，是道路
        self.start(self.plan(removals=[self.pipe(net="path", name="Concrete Pathway Small")]))
        self.assertEqual((self.run_order()["code"], self.torn()), ("REMOVAL_KIND_MISMATCH", []))

    def test_wrong_spot_is_not_taken_for_a_finished_removal(self) -> None:
        self.city.add_net("Small Water Pipe", [(-600, 500), (-400, 500)], flowPercent=None)
        for item, code in ((removal("tree", "PineTree01", (-450, 110)), "REMOVAL_TARGET_NOT_FOUND"), (self.pipe(520), "ROADWORK_TARGET_NOT_FOUND")):
            self.start(self.plan(removals=[item]))
            self.assertEqual((self.run_order()["code"], self.torn()), (code, []))
            self.assertEqual((self.verify()["complete"], self.verify()["missing"]), (False, ["RM1"]))

    def test_the_tree_next_to_the_target_stays(self) -> None:
        self.city.trees.append({"entity": {"index": 71, "version": 1}, "prefab": "PineTree01", "position": xz(-448.5, 100)})
        self.start(self.plan(removals=[removal("tree", "PineTree01", (-449.3, 100))]))  # 离两棵都差不多远
        self.assertEqual((self.run_order()["code"], self.torn()), ("REMOVAL_AMBIGUOUS", []))
        self.start(self.plan(removals=[removal("tree", "PineTree01", (-450, 100))]))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.torn()), ("PHASE_DONE", ["70"]))
        self.assertTrue(self.verify()["complete"])

    def test_a_rebuilt_school_is_left_alone_but_an_old_save_is_redone(self) -> None:
        self.start(self.plan(removals=[self.school()]))
        frame = self.city.frame
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.city.buildings.append(placed(950, SCHOOL, -500, 300))
        self.assertEqual(self.run_order()["code"], "REMOVAL_REBUILT")
        self.assertEqual(self.verify()["deviated"], ["RM1"])
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.torn()), ("REMOVAL_REBUILT", ["1"]))
        self.city.frame = frame - 1  # 读回了开工前的档：旧楼原样回来，编号也变了
        self.next_revision()
        self.city.frame = frame + 10 * pe.FRAMES_PER_HOUR  # 编单以后又走过了当时拆除的那一刻
        self.assertEqual((self.build_all()["code"], self.torn()), ("PHASE_DONE", ["1", "950"]))

    def test_buildings_already_dry_before_a_pipe_goes_are_not_blamed_on_it(self) -> None:
        for later, code in ((3, "PHASE_DONE"), (4, "REMOVAL_BROKE")):
            self.setUp()
            self.city.add_net("Small Water Pipe", [(-600, 500), (-400, 500)], flowPercent=None)
            self.city.outage = 3
            self.start(self.plan(removals=[self.pipe()]))
            self.edit_order(lambda order: [s["stop_lines"].update(no_water_max=9) for s in order["steps"] if s.get("stop_lines")])
            real = self.city.build
            self.city.build = lambda path, q: (real(path, q), setattr(self.city, "outage", later))[0] if path == "/build/demolish" else real(path, q)
            self.assertEqual(self.run_order()["code"], code)
        self.edit_order(lambda order: order.pop("outages_before"))  # 没有基数就不能当 0 比
        self.assertEqual(self.run_order()["code"], "REMOVAL_UNVERIFIED")

    def test_more_buildings_without_water_afterwards_holds_the_game(self) -> None:
        self.city.buildings += [placed(4, PUMP, -500, 100), placed(5, PUMP, 1500, 100)]
        self.city.outage = 3
        self.start(self.plan(removals=[removal("building", PUMP, (-500, 100), service="water")]))
        out = self.build_all()
        self.assertEqual((out["code"], out["op_id"]), ("STOP_LINE", "rework#after"), out)
        self.edit_order(lambda order: next(s for s in order["steps"] if s["op_id"] == "rework#after")["stop_lines"].update(no_water_max=9))
        out = self.run_order()  # 人放宽了停手线，也要和拆之前比
        self.assertEqual((out["code"], out["reason"]["worse"]), ("REMOVAL_BROKE", {"no_water": [0, 3]}), out)
        self.assertEqual(self.city.speed, 0)

    def test_lost_reply_and_dead_process_do_not_tear_twice(self) -> None:
        for reply in (timeout(True), killed(True)):
            self.setUp()
            self.start(self.plan(removals=[self.school()]))
            self.city.next = [reply]
            try:
                self.run_order()
            except KeyboardInterrupt:
                self.assertEqual(self.states()["RM1"], "sent")
            self.assertEqual(self.build_all()["code"], "PHASE_DONE")
            self.assertEqual(self.torn(), ["1"])


class RelocationRunTests(ReworkCase):
    def test_new_school_is_proven_before_the_old_one_goes(self) -> None:
        self.city.serves[1] = [{"entity": {"index": 40, "version": 2}}]
        self.start(self.plan(relocations=[move()]))
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        order = [path for path, _ in self.city.formal() if path != "/sim/run"]
        self.assertEqual(order, ["/build/place", "/buildings/service-districts/set", "/build/demolish"])
        self.assertEqual(self.city.sites(SCHOOL), [(-500, 100), (1500, 900)])
        new = next(b for b in self.city.buildings if b["position"]["z"] == 100)["entity"]["index"]
        self.assertEqual(self.city.serves[new], self.city.serves[1])
        self.assertEqual(out["relocations"], [{"id": "MV1", "text": "新址能用，旧址已拆", "not_carried": ["开关 paidParking"]}])
        self.assertTrue(self.verify()["complete"])
        self.next_revision()  # 重编以后不重复建、不重复拆
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.torn()), 1)

    def test_old_one_stays_while_the_new_one_does_not_work_or_lacks_an_upgrade(self) -> None:
        def unplugged(city: ReworkCity) -> None:
            new = next(b["entity"] for b in city.buildings if b["position"]["z"] == 100)
            city.icons = [{"type": "Electricity Not Connected", "target": new}]
        for code, prepare in (("RELOCATION_NOT_READY", unplugged), ("RELOCATION_NOT_CARRIED", lambda city: city.upgrades_of.update({1: ["School Wing"]}))):
            with self.subTest(code=code):
                self.setUp()
                self.start(self.plan(relocations=[move()]))
                self.assertEqual(self.run_order(max_ops=1)["code"], "LIMIT_REACHED")  # 新的建好
                prepare(self.city)
                out = self.run_order(keep_going=True)  # 连续施工也只是记下，旧的不拆
                self.assertEqual((out["blocked"].get("MV1#ready"), out["blocked"].get("MV1#old")), (code, "DEPENDENCY_PENDING"), out)
                self.assertEqual((self.torn(), len(self.city.sites(SCHOOL))), ([], 3))
                self.assertNotIn("relocation_open", out)
        self.setUp()
        self.city.upgrades_of[1] = ["School Wing"]
        self.start(self.plan(relocations=[move(leave=["School Wing"])]))
        out = self.build_all()
        self.assertEqual((out["code"], out["relocations"][0]["not_carried"][0]), ("PHASE_DONE", "加建件 School Wing"), out)

    def test_old_one_stays_when_its_service_districts_cannot_be_read(self) -> None:
        for reply, code in (((500, {"error": "boom"}), "RELOCATION_UNREADABLE"), ((404, {"error": "unknown endpoint: /buildings/service-districts"}), "PHASE_DONE")):
            self.setUp()
            self.start(self.plan(relocations=[move()]))
            normal = self.city.get
            self.city.get = lambda path, q: reply if path == "/buildings/service-districts" else normal(path, q)
            out = self.build_all()
            self.assertEqual((out["code"], self.torn()), (code, [] if reply[0] == 500 else ["1"]), out)
        self.assertIn("服务哪些行政区没有读到，拆后在新址核对", out["relocations"][0]["not_carried"])

    def tower(self) -> None:
        self.city.buildings.append(placed(6, TOWER, -500, 300))
        self.city.buildings.pop(0)
        self.start(self.plan(relocations=[move(prefab=TOWER)]))

    def test_the_only_tower_is_torn_first_and_the_gap_reported(self) -> None:
        self.tower()
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([path for path, _ in self.city.formal() if path != "/sim/run"], ["/build/demolish", "/build/place"])
        self.assertEqual(self.city.sites(TOWER), [(-500, 100)])
        self.assertAlmostEqual(out["relocations"][0]["gap_hours"], 2.0, delta=0.1)
        self.assertNotIn("relocation_open", out)

    def test_tower_stays_when_its_new_site_would_be_refused(self) -> None:
        self.tower()
        self.city.new_errors = [{"type": "OverlapExisting"}]
        self.assertEqual(self.build_all()["code"], "RELOCATION_NEW_BLOCKED")
        self.assertEqual((self.torn(), self.city.sites(TOWER)), ([], [(-500, 300)]))

    def test_half_done_swap_never_runs_on_and_is_always_reported(self) -> None:
        """旧的拆了、新的没建成：建不下、断线、杀进程、额度用完、连续施工，都要停着并报出来，再跑能接着建完。"""
        def refuse_new(city: ReworkCity) -> None:
            real = city.build
            city.build = lambda path, q: (real(path, q), city.new_errors.append({"type": "OverlapExisting"}))[0] if path == "/build/demolish" else real(path, q)
        for name in ("blocked", "campaign", "killed", "timeout", "limit"):
            with self.subTest(name=name):
                self.setUp()
                self.tower()
                out = None
                if name in ("blocked", "campaign"):
                    refuse_new(self.city)
                elif name in ("killed", "timeout"):
                    self.city.next = [lambda build: build(), killed(False) if name == "killed" else timeout(False), timeout(False)]
                try:
                    out = self.run_order(keep_going=name == "campaign", brief=name == "limit", **({"max_ops": 1} if name == "limit" else {}))
                except KeyboardInterrupt:
                    pass
                self.assertEqual(self.city.sites(TOWER), [])
                self.assertEqual(self.city.speed, 0)
                frame = self.city.frame
                self.assertEqual(pe.status(self.order())["relocation_open"]["ids"], ["MV1"])
                if out:
                    self.assertEqual(out["relocation_open"]["ids"], ["MV1"], out)
                    self.assertNotEqual(out["code"], "PHASE_DONE")
                    self.assertFalse(out.get("simulation", {}).get("released", False))
                self.assertFalse(self.verify()["complete"])
                watch = self.watch_city()
                self.assertEqual((watch["code"], self.city.frame), ("RESTORE_PENDING", frame), watch)
                self.city.new_errors, self.city.next = [], []
                self.city.build = type(self.city).build.__get__(self.city)
                self.next_revision()  # 重编也不丢这一条
                self.assertIn("relocation_open", pe.status(self.order()))
                out = self.run_order()
                self.assertEqual((out["code"], self.city.sites(TOWER)), ("PHASE_DONE", [(-500, 100)]), out)
                self.assertNotIn("relocation_open", out)

    def test_named_run_does_not_send_an_unselected_half_done_swap(self) -> None:
        self.tower()
        self.run_order(max_ops=1)
        self.assertEqual(self.city.sites(TOWER), [])
        self.assertEqual(pe.status(self.order())["relocation_open"]["ids"], ["MV1"])
        posts, frame = list(self.city.posts), self.city.frame
        result = self.run_order(keep_going=True, wanted=lambda step: step["expect"]["kind"] == "checkpoint")
        self.assertEqual((result["code"], result["sent"], self.city.posts, self.city.frame),
                         ("RESTORE_PENDING", 0, posts, frame), result)
        self.assertEqual(result["reason"]["unselected_restoration"], ["MV1"])
        self.assertEqual(self.city.speed, 0)
        # The public skip validation already rejects this relocation. Exercise the execution fence independently.
        with patch.object(pe, "_check_skip"):
            result = self.run_order(wanted=lambda step: True, skip={"MV1"}, skip_reason="复验明确排除")
        self.assertEqual((result["code"], result["sent"], self.city.posts, self.city.frame),
                         ("RESTORE_PENDING", 0, posts, frame), result)
        result = self.run_order(wanted=lambda step: step["source"] == "MV1" and step["expect"]["kind"] != "rework_closed")
        self.assertEqual(self.city.sites(TOWER), [(-500, 100)], result)
        self.assertEqual([path for path, _ in self.city.posts[len(posts):] if not path.startswith("/build/preview/")], ["/build/place"])

    def test_recompiled_missing_relocation_destination_blocks_an_unrelated_send(self) -> None:
        self.tower()
        self.run_order(max_ops=1)
        self.assertEqual(self.city.sites(TOWER), [])
        self.write_plan(self.plan(facilities=[{"id": "F1", "phase": 1, "service": "education", "place": "free",
                                              "prefab": SCHOOL, "x": -500, "z": 100, "rotation": 0}]))
        self.next_revision()
        order = self.order()
        self.assertEqual(pe.status(order)["relocation_open"]["ids"], ["MV1"])
        self.assertFalse(any(step["op_id"] == "MV1" for step in order["steps"]))
        posts = list(self.city.posts)
        result = self.run_order(wanted=lambda step: step["op_id"] == "F1")
        self.assertEqual((result["code"], result["sent"], self.city.posts), ("RESTORE_PENDING", 0, posts), result)
        self.assertEqual(result["reason"]["unresolved_restoration"], ["MV1"])

    def watch_city(self) -> dict:
        """拿着锁推进：半截时不许走。"""
        order = self.order()
        record = pe.work_order_lock.acquire(**{key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}, lock_path=self.lock_path)
        try:
            return pe.observe(self.dir / "work-orders" / "plan-a-p1.json", record["token"], self.dir / "watch.json", hours=1, transport=self.city)
        finally:
            pe.work_order_lock.release(record["token"], lock_path=self.lock_path)

    def test_a_new_site_approved_midway_closes_the_same_swap(self) -> None:
        """新址建不下，改版换了位置再批：认得出是同一处搬迁，建在新位置就算接上。"""
        self.tower()
        self.city.next = [lambda build: build(), lambda build: (409, {"error": "blocked"}), lambda build: (409, {"error": "blocked"})]
        self.assertEqual(self.run_order()["code"], "RETRY_LIMIT")
        self.write_plan(self.plan(relocations=[move(prefab=TOWER, to={"place": "free", "x": -300, "z": 100, "rotation": 0}, leave=["别的"])]))
        self.next_revision()
        self.assertEqual(pe.status(self.order())["relocation_open"]["ids"], ["MV1"])
        out = self.run_order()
        self.assertEqual((out["code"], self.city.sites(TOWER)), ("PHASE_DONE", [(-300, 100)]), out)

    def test_earlier_phase_no_longer_expects_a_facility_that_was_moved(self) -> None:
        plan = self.plan()
        plan["facilities"] = [{"id": "F1", "phase": 1, "service": "education", "place": "free", "prefab": SCHOOL, "x": -500, "z": 300, "rotation": 0}]
        self.start(plan)
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        plan["relocations"] = [move(phase=2)]
        plan["phases"][1].update(growth_window_hours=0)
        self.write_plan(plan, (1, 2))
        self.next_revision(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual(self.verify(1)["missing"], [])

    def test_nothing_is_sent_that_would_take_the_old_site_down_first(self) -> None:
        """离线看不出、预演才列出旧址的：换路先停下；连续施工记下跳过，搬完再做。"""
        self.city.add_net("Small Road", [(-700, 250), (-300, 250)])
        self.start(self.plan(relocations=[move()], roadworks=[widen(z=250)]))
        post = self.city.post

        def listing(path: str, q: dict):
            old = self.city.thing("1") if path == "/build/preview/road/replace" else None
            self.city.condemned = [{**old["entity"], "prefab": SCHOOL, "position": old["position"], "building": True}] if old else []
            return post(path, q)
        self.city.post = listing
        out = self.run_order()
        self.assertEqual((out["code"], out["op_id"], self.city.formal()), ("RELOCATION_PENDING", "W1", []), out)
        self.assertNotIn("restore", self.order())
        for _ in range(2):
            out = self.run_order(keep_going=True)
            if out["code"] == "CHECKPOINT":
                self.next_revision()
        self.assertEqual((out["blocked"], self.torn()), ({"W1": "RELOCATION_PENDING"}, ["1"]), out)
        self.next_revision()
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.assertEqual([p for p, _ in self.city.formal() if p != "/sim/run"], ["/build/place", "/build/demolish", "/build/road/replace"])

    def test_campaign_leaves_the_swap_for_after_the_first_walk(self) -> None:
        plan = plan_rework.expanded(self.plan(relocations=[move()]))
        early = [s["op_id"] for s in pe._plan_steps(plan, 1) if build_campaign._skeleton(s)]
        self.assertEqual(early, ["MV1"])
        plan = plan_rework.expanded(self.plan(relocations=[move(prefab=TOWER)]))
        self.assertEqual([s["op_id"] for s in pe._plan_steps(plan, 1) if build_campaign._skeleton(s)], [])


class KitCity(ReworkCity):
    """每座建筑各有自己的加建件和开关。"""

    def __init__(self) -> None:
        super().__init__()
        self.kits: dict[int, list[dict]] = {}
        self.fees: dict[int, float] = {}

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"capabilities": ["buildingUpgrades", "buildingPolicies"]}
        if path == "/buildings/upgrades":
            return {"installed": list(self.kits.get(int(q["index"]), [])), "available": [{"prefab": n, "placement": "fixed", "installable": True} for n in (WING, "Annex")]}
        if path == "/buildings/policies":
            fee = self.fees.get(int(q["index"]))
            return {"options": [{"option": "paidParking", "active": fee is not None, "adjustment": fee}]}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if q.get("dryRun") == "true" and path.startswith("/buildings/"):
            return {"dryRun": True, "applied": False, "valid": True}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/building-upgrade":
            self.kits.setdefault(int(q["index"]), []).append({"entity": {"index": 600 + len(self.kits), "version": 1}, "prefab": q["upgrade"],
                                                               "position": self.thing(q["index"])["position"], "removable": True})
            return {"done": True}
        if path == "/buildings/policies/set":
            self.fees[int(q["index"])] = float(q["adjustment"])
            return {"done": True}
        return super().build(path, q)


class KitRunTests(ReworkCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = KitCity()

    def both(self, **fields) -> dict:
        plan = self.plan(**fields)
        plan["phases"][1].update(growth_window_hours=0)
        self.write_plan(plan, (1, 2))
        return plan

    def test_kit_and_switch_are_taken_over_once_the_host_is_gone(self) -> None:
        fee = {"id": "S", "phase": 1, "target": {"prefab": SCHOOL, "at": [-500, 300]}, "parking_fee": 20}
        for later in ({"relocations": [move(phase=2, leave=["*"])]}, {"removals": [removal("building", SCHOOL, (-500, 300), service="education", phase=2)]}):
            with self.subTest(later=list(later)):
                self.setUp()
                self.both(building_upgrades=[kit()], building_settings=[fee], **later)
                for no in (1, 2):
                    self.next_revision(no)
                    if (out := self.run_order(no, without_preview="市长同意"))["code"] == "CHECKPOINT":
                        self.next_revision(no)
                        out = self.run_order(no, without_preview="市长同意")
                    self.assertEqual(out["code"], "PHASE_DONE", out)
                seen = self.verify(1)
                self.assertEqual((seen["complete"], seen["missing"], seen["unverifiable"]), (True, [], []))
                sent, now = len(self.city.formal()), self.revision
                self.revision = self.order(1)["revision"]
                self.audit()
                self.assertEqual(self.run_order(1)["code"], "PHASE_DONE")  # 不当成读回旧档
                self.revision = now
                self.next_revision(1)
                out = self.run_order(1)
                if out["code"] == "CHECKPOINT":
                    self.next_revision(1)
                    out = self.run_order(1)
                self.assertEqual(out["code"], "PHASE_DONE", out)
                self.assertEqual(len(self.city.formal()), sent)
                self.city.buildings.append(placed(1, SCHOOL, -500, 300))  # 主体还在、件不见了：照样报缺，不当成已接管
                self.city.kits.clear()
                self.assertEqual(self.verify(1)["missing"], ["U"])

    def test_kit_for_the_new_tower_goes_on_after_the_tower(self) -> None:
        self.city.buildings[0] = placed(6, TOWER, -500, 300)
        rows = {**plan_buildings.catalog(), "annex": {"one": True, "hosts": [TOWER], "kind": "extension", "name": "Annex"}}
        with patch.object(plan_buildings, "catalog", return_value=rows):
            self.start(self.plan(relocations=[move(prefab=TOWER)], building_upgrades=[kit("Annex", at=(-500, 100), prefab=TOWER)]))
            steps = self.order()["steps"]
            self.assertEqual([s["op_id"] for s in steps][-5:], ["MV1#old", "MV1", "U", "rework#after", "MV1#closed"])
            self.assertFalse(any(map(build_campaign._skeleton, steps)))
            out = self.run_order(without_preview="市长同意")
        self.assertEqual((out["code"], self.states()["U"], len(self.city.kits)), ("PHASE_DONE", "ok", 1), out)


class CampaignReworkCity(ReworkCity, CampaignCity):
    pass


class CampaignKitCity(KitCity, CampaignCity):
    pass


class CampaignReworkTests(CampaignCase):
    """连续施工里的搬迁：新的随骨架建好，走过模拟才拆旧的。"""
    write_plan, plan = ReworkCase.write_plan, ReworkCase.plan

    def setUp(self) -> None:
        super().setUp()
        self.city = CampaignReworkCity()

    def paths(self) -> list[str]:
        return [path for path, _ in self.city.formal()]

    def test_school_moves_within_one_campaign(self) -> None:
        self.prepare(self.plan(relocations=[move()]), (1,))
        done = self.campaign()
        self.assertEqual((done["code"], done["relocations"][0]["text"]), ("CAMPAIGN_DONE", "新址能用，旧址已拆"), done)
        paths = self.paths()
        self.assertLess(paths.index("/build/place"), paths.index("/sim/run"))
        self.assertLess(paths.index("/sim/run"), paths.index("/build/demolish"))
        self.assertTrue(any(line.startswith("搬迁：MV1") for line in build_campaign.receipt(done)))

    def test_zoning_resume_explicitly_selects_only_the_unfinished_relocation(self) -> None:
        job = MagicMock(spec=build_campaign.Campaign)
        order = {"phase": 1, "restore": [{"kind": "swap", "op": "MV1#old"}],
                 "steps": [{"op_id": op, "source": source, "state": state, "expect": {"kind": kind}} for op, source, state, kind in (
                     ("MV1#old", "MV1", "ok", "removal"), ("MV1", "MV1", "pending", "building"),
                     ("MV1#closed", "MV1", "pending", "rework_closed"), ("Z1", "Z1", "pending", "zone"))]}
        job.compile.return_value = order
        job.recapture.return_value = ({}, {})
        job.wanted.side_effect = lambda predicate: lambda s: predicate(s) and s["op_id"] == "MV1"
        path = self.dir / "resumed-order.json"
        job.order_path.return_value = path
        finished = {**order, "steps": [{**step, "state": "ok"} if step["op_id"] == "MV1" else step for step in order["steps"]]}

        def restore(_order, _slot, predicate):
            self.assertEqual([s["op_id"] for s in order["steps"] if s["state"] != "ok" and predicate(s)], ["MV1"])
            path.write_text(json.dumps(finished), encoding="utf-8")

        job.run_steps.side_effect = restore
        job.recover_half_open.side_effect = lambda current, slot: build_campaign.Campaign.recover_half_open(job, current, slot)
        build_campaign.Campaign.phase_zoning(job, 1, 9)
        job.run_steps.assert_called_once()
        job.watch.assert_not_called()
        job.zone.assert_not_called()

    def test_road_over_the_old_site_waits_for_the_move(self) -> None:
        self.city.add_net("Small Road", [(-700, 274), (-300, 274)])
        plan = self.plan(relocations=[move()], roadworks=[widen(phase=2)])
        plan["phases"][1].update(growth_window_hours=0)
        self.prepare(plan, (1, 2))
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertEqual([p for p in self.paths() if p.startswith("/build/")], ["/build/place", "/build/demolish", "/build/road/replace"])

    def test_campaign_verifies_same_phase_upgrade_after_the_host_is_moved(self) -> None:
        self.city = CampaignKitCity()
        self.city.add_net("Small Road", [(-700, 274), (-300, 274)])
        plan = self.plan(relocations=[move(leave=["*"])], building_upgrades=[kit()], roadworks=[widen(phase=2)])
        plan["phases"][1].update(growth_window_hours=0)
        self.prepare(plan, (1, 2))
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        paths = [p for p in self.paths() if p.startswith("/build/")]
        self.assertEqual(paths, ["/build/place", "/build/building-upgrade", "/build/demolish", "/build/road/replace"])
        self.assertEqual(self.steps()["U"]["state"], "ok")
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")
        self.assertEqual([p for p in self.paths() if p.startswith("/build/")], paths)

    def test_what_waits_for_a_move(self) -> None:
        plan = plan_rework.expanded(self.plan(relocations=[move()], roadworks=[
            widen(phase=2), {**widen(phase=2, z=900), "id": "W2", "with": ["L1"]}, {**widen(phase=2, z=900), "id": "W3"}]))
        plan["nodes"] = [{"id": i, "x": x, "z": z} for i, x, z in (("A", -700, 300), ("B", -300, 300), ("C", -700, 900), ("D", -300, 900))]
        plan["links"] = [{"id": i, "phase": no, "net": "road", "prefab": prefab, "from": a, "to": b} for i, no, prefab, a, b in (
            ("L1", 2, "Highway", "A", "B"), ("L2", 2, "Highway", "C", "D"), ("L3", 2, "Small Road", "C", "D"), ("L4", 3, "Highway", "C", "D"))]
        pieces, snapshot = city_plan._base_network(plan)[0], self.city.snapshot(1)
        self.assertEqual(plan_rework.after_moves(plan, snapshot, pieces, city_plan), dict.fromkeys(("L1", "L2", "W1", "W2"), "MV1"))
        self.city.buildings.pop(0)  # 旧的已经拆掉
        self.assertEqual(plan_rework.after_moves(plan, self.city.snapshot(1), pieces, city_plan), {})

    def test_half_done_swap_stops_the_campaign_and_the_same_command_finishes_it(self) -> None:
        self.city.buildings[0]["prefab"] = TOWER
        self.prepare(self.plan(relocations=[move(prefab=TOWER)]), (1,))
        real = self.city.build
        self.city.build = lambda path, q: (real(path, q), self.city.new_errors.append({"type": "OverlapExisting"}))[0] \
            if path == "/build/demolish" else real(path, q)
        done = self.campaign()
        self.assertEqual((done["code"], done["relocation_open"]["ids"], done["simulation"]["released"]), ("PREVIEW_BLOCKED", ["MV1"], False), done)
        self.assertTrue(any("旧的已拆、新的没建成：MV1" in line for line in build_campaign.receipt(done)))
        frame = self.city.frame
        self.assertEqual(self.campaign()["code"], "PREVIEW_BLOCKED")  # 没修好之前再跑也不推进
        self.assertEqual(self.city.frame, frame)
        self.city.new_errors.clear()
        done = self.campaign()
        self.assertEqual((done["code"], self.city.sites(TOWER)), ("CAMPAIGN_DONE", [(-500, 100)]), done)


class RoundaboutRunTests(ReworkCase):
    def setUp(self) -> None:
        super().setUp()
        for points in ([(-600, 0), (0, 0)], [(0, 0), (300, 0)], [(0, 0), (0, 300)], [(0, -300), (0, 0)]):
            self.city.add_net("Medium Road", points)

    def ring_plan(self, **extra) -> dict:
        legs = plan_rework.suggest_legs(self.city.snapshot(1), (0, 0), 40, city_plan)
        return self.plan(roundabouts=[ring(legs=legs, **extra)])

    def inside(self) -> list[str]:
        return [e["prefab"] for e in self.city.edges() if all(math.hypot(e[end]["x"], e[end]["z"]) < 39 for end in ("start",)) or
                math.hypot(e["end"]["x"], e["end"]["z"]) < 39]

    def reach(self) -> bool:
        """四条腿的外端是不是仍连在一起。"""
        edges = self.city.edges()
        ends = [(-600, 0), (300, 0), (0, 300), (0, -300)]
        return all(pe._linked(edges, ends[0], end, directed=False) for end in ends[1:])

    def test_ring_goes_in_and_every_leg_stays_connected_at_every_moment(self) -> None:
        self.start(self.ring_plan())
        real, seen = self.city.build, []

        def watched(path: str, q: dict):
            reply = real(path, q)
            seen.append(self.reach())
            return reply
        self.city.build = watched
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertTrue(all(seen) and len(seen) == 16, seen)  # 8 段弧、4 段拆除、4 处控制
        self.assertEqual(self.inside(), [])
        self.assertEqual({self.city.controls[p] for p in ((40, 0), (0, 40), (-40, 0), (0, -40))}, {"nolights"})
        self.assertIn("观察", next(s for s in self.order()["steps"] if s["op_id"] == "RB1#ready")["result"]["watch"])
        self.assertTrue(self.verify()["complete"], self.verify())
        self.next_revision()
        sent = len(self.city.formal())
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.formal()), sent)

    def test_interrupted_ring_holds_the_game_and_finishes_after_recompiling(self) -> None:
        for cut_at in (3, 9):  # 铺到一半、拆到一半
            with self.subTest(cut_at=cut_at):
                self.setUp()
                plan = self.ring_plan()
                self.start(plan)
                out = self.run_order(max_ops=cut_at, brief=True)
                self.assertEqual((out["code"], out["simulation"]["released"]), ("LIMIT_REACHED", False), out)
                self.assertIn("RB1", out["simulation"]["why"])
                self.assertTrue(self.reach())
                self.next_revision()
                self.assertEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual(self.inside(), [])

    def test_stubs_are_kept_when_an_arc_cannot_be_laid(self) -> None:
        self.start(self.ring_plan())
        self.city.preview = {"verdict": "blocked", "errors": [{"type": "OverlapExisting"}]}
        out = self.run_order(keep_going=True)
        self.assertEqual(self.torn(), [])
        self.assertEqual(out["blocked"]["RB1/cut"], "DEPENDENCY_PENDING")
        self.assertTrue(self.reach())

    def test_a_facility_in_the_way_stops_the_ring_before_it_is_torn(self) -> None:
        for prefab in ("ParkingLot01", "FireHouse01"):
            self.setUp()
            self.city.buildings.append(placed(60, prefab, 30, 30))
            self.start(self.ring_plan())
            self.city.collateral = [{"index": 60, "version": 1, "prefab": prefab, "position": xz(30, 30), "building": True}]
            for options in ({}, {"keep_going": True}):
                out = self.run_order(brief=True, **options)
                self.assertEqual((out["code"], out["op_id"], out["simulation"]["released"]), ("RING_COLLATERAL", "RB1/cut", False), out)
            self.assertEqual((self.torn(), self.reach()), ([], True))

    def test_lost_line_keeps_the_game_paused(self) -> None:
        self.city.lines = [{"type": "bus", "name": "一路", "stops": 4}]
        self.start(self.ring_plan())
        real = self.city.build

        def breaking(path: str, q: dict):
            if path == "/build/demolish":
                self.city.lines[0]["stops"] = 3
            return real(path, q)
        self.city.build = breaking
        out = self.run_order()
        self.assertEqual(out["code"], "RESTORE_PENDING", out)
        self.assertEqual(self.city.speed, 0)

    def test_ring_replaces_a_crossing_the_plan_built_itself(self) -> None:
        self.city = ReworkCity()
        spots = {"W": (-600, 0), "C": (0, 0), "E": (300, 0), "N": (0, 300), "S": (0, -300)}
        plan = self.plan()
        plan["nodes"] = [{"id": i, "x": x, "z": z} for i, (x, z) in spots.items()]
        plan["links"] = [{"id": f"L{i}", "phase": 1, "net": "road", "prefab": "Medium Road", "from": i, "to": "C"} for i in "WENS"]
        plan["phases"][1].update(growth_window_hours=0)
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.revision = 2
        self.audit()
        plan["roundabouts"] = [ring(phase=2, legs=plan_rework.suggest_legs(self.city.snapshot(2), (0, 0), 40, city_plan))]
        self.write_plan(plan, (1, 2))
        self.compile(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual(self.inside(), [])
        self.assertEqual(self.verify(1)["missing"], [])
        self.next_revision(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")


if __name__ == "__main__":
    unittest.main()
