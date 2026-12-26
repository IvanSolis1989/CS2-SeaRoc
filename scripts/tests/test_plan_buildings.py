"""加建件、设施开关、已有线路和现有行政区的设置、道路升级件拆除、弹窗。全部用假桥。"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_city_plan as offline  # noqa: E402
import test_plan_executor as ex  # noqa: E402  它把 scripts 放进了 sys.path
import city_plan  # noqa: E402
import consultation  # noqa: E402
import plan_parts  # noqa: E402
import popups  # noqa: E402

pe = ex.pe
SCHOOL, WING, PLAYGROUND = "ElementarySchool01", "ElementarySchool01 Extension Wing", "ElementarySchool01 Playground"
PUMP, EXTRA_PUMP = "WaterPumpingStation01", "WaterPumpingStation01 Extra Pump"
AT = [-300.0, 400.0]  # 样例方案网格以西的空地
HOST = {"prefab": SCHOOL, "at": AT}
TARGET = {"prefab": SCHOOL, "at": AT}


def school(at: list = AT, **extra) -> dict:
    return {"entity": {"index": 40, "version": 1}, "prefab": SCHOOL, "kind": "service/other", "position": ex.xz(*at),
            "facingDegrees": 0, "lotMeters": {"width": 64, "depth": 48}, **extra}


def upgrade(item: str = "U", name: str = WING, **extra) -> dict:
    return {"id": item, "phase": 1, "host": dict(HOST), "upgrade": name, **extra}


def installed(index: int, at: list = AT, name: str = PLAYGROUND) -> dict:
    return {"entity": {"index": index, "version": 1}, "prefab": name, "position": ex.xz(*at), "removable": True}


def one_only():
    """把操场当成每座只能装一个的加建件。"""
    return mock.patch.object(city_plan.plan_buildings, "catalog", return_value={
        PLAYGROUND.casefold(): {"one": True, "hosts": [SCHOOL], "kind": "lot", "lot_m": [48, 32], "name": PLAYGROUND}})


ROW = "EU_ResidentialMediumRow01_L1_1x4"  # 联排楼，一格宽


def house(index: int, x: float, prefab: str = ROW) -> dict:
    return {"entity": {"index": index, "version": 1}, "prefab": prefab, "kind": "residential", "position": ex.xz(x, 400),
            "facingDegrees": 0, "lotMeters": {"width": 8, "depth": 32}}


class OfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot = {**offline.snapshot(), "buildings": {"buildings": [school()]},
                        "transit_lines": {"lines": [{"name": "旧线", "type": "bus"}]}}

    def found(self, level: str = "errors", **sections) -> set[str]:
        """只看这次加进去的条目报了什么。"""
        plan = offline.sample()
        plan.update(sections)
        result = city_plan.validate(plan, self.snapshot)
        mine = {item["id"] for items in sections.values() for item in items}
        return {entry["code"] for entry in result[level] if mine & set(entry["ids"])}

    def test_upgrade_that_fits_passes(self):
        self.assertEqual(self.found(building_upgrades=[upgrade(), upgrade("P", PLAYGROUND, offset=[60, 0])]), set())

    def test_upgrade_written_wrong_is_reported(self):
        cases = (("UPGRADE_UNKNOWN", upgrade(name="Nothing")),
                 ("UPGRADE_HOST_MISMATCH", upgrade(name="HighSchool01 Library")),
                 ("BUILDING_NOT_FOUND", {**upgrade(), "host": {"prefab": SCHOOL, "at": [900, 900]}}),
                 ("BAD_FIELD", upgrade(offset=[60, 0])),  # 位置固定
                 ("BAD_FIELD", upgrade(name=PLAYGROUND)))  # 要给位置
        for code, item in cases:
            with self.subTest(code=code, item=item):
                self.assertIn(code, self.found(building_upgrades=[item]))
        self.assertIn("UPGRADE_DUPLICATE", self.found(building_upgrades=[upgrade(), upgrade("V")]))

    def test_upgrade_footprint_on_a_road_or_a_facility_is_reported(self):
        onto_highway = {**upgrade(name=PLAYGROUND, offset=[0, -40]), "host": {"prefab": SCHOOL, "at": [-1000, 40]}}
        data = {**self.snapshot, "buildings": {"buildings": [school([-1000, 40])]}}
        plan = {**offline.sample(), "building_upgrades": [onto_highway]}
        self.assertIn("UPGRADE_OVERLAP", {e["code"] for e in city_plan.validate(plan, data)["errors"] if "U" in e["ids"]})
        fire = school([-240, 400], prefab="FireStation01", entity={"index": 41, "version": 1})
        data = {**self.snapshot, "buildings": {"buildings": [school(), fire]}}
        plan["building_upgrades"] = [upgrade(name=PLAYGROUND, offset=[60, 0])]
        self.assertIn("UPGRADE_OVERLAP", {e["code"] for e in city_plan.validate(plan, data)["errors"] if "U" in e["ids"]})

    def test_removing_an_upgrade_must_be_named_at_approval(self):
        plan = offline.sample()
        plan["building_upgrades"] = [upgrade(action="remove")]
        without = city_plan.approve(plan, [1], "市长", "对话")
        self.assertIn("T0_APPROVAL_MISSING", city_plan.check_approval(plan, without, 1))
        self.assertIsNone(city_plan.check_approval(plan, city_plan.approve(plan, [1], "市长", "对话", t0=["U"]), 1))
        plan["building_upgrades"] = [upgrade()]
        self.assertIsNone(city_plan.check_approval(plan, city_plan.approve(plan, [1], "市长", "对话"), 1))

    def test_existing_line_entry(self):
        entry = {"id": "T", "phase": 1, "type": "bus", "existing": "旧线", "stops": [], "fare": 5, "suspended": False}
        self.assertEqual(self.found(transit=[entry]), set())
        for code, change in (("TARGET_NOT_FOUND", {"existing": "没这条"}), ("BAD_FIELD", {"stops": ["B1", "B2"]}),
                             ("BAD_FIELD", {"name": "新名"}), ("BAD_FIELD", {"fare": None, "suspended": None})):
            with self.subTest(change=change):
                self.assertIn(code, self.found(transit=[{**entry, **change}]))

    def test_building_setting_entry(self):
        entry = {"id": "S", "phase": 1, "target": dict(TARGET), "out_of_service": True, "service_districts": []}
        self.assertEqual(self.found(building_settings=[entry]), set())
        self.assertIn("BAD_FIELD", self.found(building_settings=[{"id": "S", "phase": 1, "target": dict(TARGET)}]))
        self.assertIn("DUPLICATE_SETTING", self.found(building_settings=[entry, {**entry, "id": "S2"}]))
        self.assertIn("BAD_FIELD", self.found(building_settings=[{**entry, "historical": True}]))  # 学校不是自长建筑

    def test_existing_district_policy_changes_remain_outside_plan(self):
        plan = offline.sample()
        plan["districts"] = [{"id": "D", "phase": 1, "existing": "老城", "policies": [{"name": "Recycling"}]}]
        with self.assertRaisesRegex(ValueError, "不带 policies"):
            city_plan.phase_steps(plan, 1)

    def test_setting_target_is_matched_exactly_unless_the_plan_places_it(self):
        entry = {"id": "S", "phase": 1, "target": {"prefab": SCHOOL, "at": [-292.0, 400.0]}, "out_of_service": True}
        self.assertIn("BUILDING_NOT_FOUND", self.found(building_settings=[entry]))
        step = city_plan.plan_buildings.setting_steps({}, entry, {})[0]
        self.assertNotIn("placed", step["expect"])
        plan = {"facilities": [{"id": "F", "phase": 1, "prefab": SCHOOL}]}
        sites = {"F": mock.Mock(at=(-300.0, 400.0))}
        self.assertTrue(city_plan.plan_buildings.setting_steps(plan, entry, sites)[0]["expect"]["placed"])

    def test_expanding_a_university_or_airport_needs_a_tia_ruling(self):
        plan = {"proposal_id": "p", "building_upgrades": [
            {"id": "U", "phase": 1, "host": {"prefab": "CN_University", "at": AT}, "upgrade": "CN_University_Sub02", "offset": [200, 0]},
            {"id": "W", "phase": 1, "host": {"prefab": "Airport01", "at": AT}, "upgrade": "Airport01 Business Terminal"},
            upgrade("E"), {"id": "R", "phase": 1, "host": {"prefab": "CN_University", "at": AT}, "upgrade": "x", "action": "remove"}]}
        self.assertEqual(consultation.tia_due(plan, Path("无此目录") / "p.json", [1]), ["U", "W"])
        items = consultation.tia_items(plan)
        self.assertEqual([consultation.tia_owner(items[i]) for i in ("U", "W")], [plan_parts.PUBLIC, plan_parts.AVIATION])
        for agent, refusals in ((plan_parts.PUBLIC, 0), (plan_parts.TRANSIT, 1)):
            refused = plan_parts._Refusals()
            part = {"tia": [{"facilities": ["U"], "result": "NOT_APPLICABLE", "basis": "扩建很小"}]}
            plan_parts._check_tia(agent, part, plan, refused, Path("无此目录") / "p.json")
            self.assertEqual(len(refused), refusals, refused)

    def test_parts_owner_follows_the_host(self):
        for prefab, agent in ((SCHOOL, plan_parts.PUBLIC), ("CoalPowerPlant01", plan_parts.UTILITY),
                              ("PoliceStation01", plan_parts.SAFETY)):
            self.assertEqual(plan_parts.owner("building_upgrades", {"host": {"prefab": prefab}}), agent)


class BuildingCity(ex.ChangeCity):
    """再加上加建件、建筑开关、服务区、道路升级读回和弹窗。"""

    def __init__(self) -> None:
        super().__init__()
        self.buildings.append(school())
        self.capabilities = ["buildingUpgrades", "buildingPolicies", "buildingHistorical", "serviceDistricts"]
        self.installed: list[dict] = []
        self.options = {"outOfService": [False, None], "paidParking": [False, 10.0]}
        self.served: list[dict] = []
        self.refusal = None  # 设置类 dryRun 的拒绝原因
        self.refused_upgrade = None
        self.milestone, self.unknown_popup = False, False

    def snapshot(self, revision: int) -> dict:
        return {**super().snapshot(revision), "buildings": {"buildings": copy.deepcopy(self.buildings)}}

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"capabilities": self.capabilities}
        if path == "/buildings/upgrades":
            return {"installed": copy.deepcopy(self.installed), "available": [
                {"prefab": name, "placement": placement, "installable": self.refused_upgrade is None, "reason": self.refused_upgrade}
                for name, placement in ((WING, "fixed"), (PLAYGROUND, "free"))]}
        if path == "/buildings/policies":
            return {"options": [{"option": k, "active": a, "adjustment": v, "locked": False,
                                 "slider": None if v is None else {"min": 0, "max": 50}} for k, (a, v) in self.options.items()],
                    "historical": {"supported": False, "value": False, "reason": "only zoned buildings"}}
        if path == "/buildings/service-districts":
            return {"supported": True, "districts": [{"entity": e} for e in self.served]}
        if path == "/ui/popups":
            return {"pendingMilestonePopup": {"index": 1, "version": 1} if self.milestone else None,
                    "pendingSignaturePopups": 0}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path == "/ui/popups/dismiss":
            self.posts.append((path, q))
            self.milestone, self.forced = False, "popup" if self.unknown_popup else None
            return {"dismissed": 1}
        if q.get("dryRun") == "true" and path.startswith(("/buildings/", "/build/building-upgrade/remove")):
            self.posts.append((path, q))
            return {"dryRun": True, "applied": False, "valid": self.refusal is None, "reason": self.refusal}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/building-upgrade":
            at = ex.xz(float(q["x"]), float(q["z"])) if "x" in q else ex.xz(*AT)
            self.installed.append({"entity": {"index": 60 + len(self.installed), "version": 1}, "prefab": q["upgrade"],
                                   "position": at, "removable": True})
        elif path == "/build/building-upgrade/remove":
            self.installed = [u for u in self.installed if str(u["entity"]["index"]) != q["index"]]
        elif path == "/buildings/policies/set":
            row = self.options[q["option"]]
            row[0] = q["active"] == "true"
            if "adjustment" in q:
                row[1] = float(q["adjustment"])
        elif path == "/buildings/service-districts/set":
            refs = [] if q["districts"] == "none" else q["districts"].split(",")
            self.served = [{"index": int(r.split(":")[0]), "version": int(r.split(":")[1])} for r in refs]
        else:
            return super().build(path, q)
        return {"done": True}


class RunTests(ex.ChangeTests):
    """沿用 ChangeTests 的方案和续办辅助；父类的用例不在这里重跑。"""

    def setUp(self) -> None:
        super().setUp()
        self.city = BuildingCity()

    def test_upgrade_is_previewed_placed_beside_the_host_and_not_resent(self):
        self.start(self.plan(building_upgrades=[upgrade(), upgrade("P", PLAYGROUND, offset=[60, 0], rotation=90)]))
        result = self.finish()
        self.assertEqual(result["code"], "PHASE_DONE", result)
        sent = self.sent("/build/building-upgrade")
        self.assertEqual(sent[0], {"upgrade": WING, "index": "40", "version": "1"})
        self.assertEqual([sent[1][k] for k in ("x", "z", "rotation")], ["-240.0", "400.0", "90.0"])
        self.assertEqual(len([p for p, _ in self.city.posts if p == "/build/preview/building-upgrade"]), 2)
        self.next_revision()
        self.city.posts.clear()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.city.formal(), [])
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_one_only_upgrade_already_installed_elsewhere_is_not_resent_nor_counted(self):
        self.city.installed = [installed(60, [-360, 400])]
        with one_only():
            self.start(self.plan(building_upgrades=[upgrade("P", PLAYGROUND, offset=[60, 0])]))
            result = self.finish()
        self.assertEqual((result["code"], self.sent("/build/building-upgrade")), ("UPGRADE_ELSEWHERE", []), result)
        self.assertIn("（-360, 400）", str(result["reason"]))

    def approved(self, plan: dict, t0: tuple = (), **options) -> dict:
        self.plan_path.write_text(ex.json.dumps(plan), encoding="utf-8")
        approval = city_plan.approve(plan, [1, 2], "市长", "对话", t0=list(t0))
        self.plan_path.with_name("plan-a.approval.json").write_text(ex.json.dumps(approval), encoding="utf-8")
        self.compile()
        return self.finish(**options)

    def test_one_only_upgrade_is_not_added_before_the_old_one_is_removed(self):
        self.city.installed, self.city.refusal = [installed(60, [-360, 400])], "built in"
        items = [upgrade("U", PLAYGROUND, action="remove"), upgrade("V", PLAYGROUND, offset=[60, 0])]
        with one_only():
            result = self.approved(self.plan(building_upgrades=items), ("U",), keep_going=True)
            self.assertEqual(result["blocked"], {"U": "BUILDING_SETTING_REFUSED", "V": "DEPENDENCY_PENDING"}, result)
            self.assertEqual(self.sent("/build/building-upgrade"), [])
            self.city.refusal = None
            self.next_revision()
            self.assertEqual(self.finish()["code"], "PHASE_DONE")
        self.assertEqual([u["position"] for u in self.city.installed], [ex.xz(-240, 400)])

    def test_second_upgrade_right_beside_the_first_is_placed(self):
        items = [upgrade("U", PLAYGROUND, offset=[50, 0]), upgrade("V", PLAYGROUND, offset=[58, 0])]
        with mock.patch.object(city_plan.plan_buildings, "check"):  # 这里只看认装偏，不看离线占地
            self.start(self.plan(building_upgrades=items))
            self.assertEqual(self.finish()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/build/building-upgrade")), 2)

    def test_upgrade_that_lands_off_its_spot_is_reported(self):
        build = self.city.build

        def shifted(path: str, q: dict):
            return build(path, {**q, "x": str(float(q["x"]) + 8)} if path == "/build/building-upgrade" else q)

        self.city.build = shifted
        self.start(self.plan(building_upgrades=[upgrade("P", PLAYGROUND, offset=[60, 0])]))
        result = self.finish()
        self.assertEqual((result["code"], len(self.sent("/build/building-upgrade"))), ("READBACK_MISMATCH", 1), result)

    def test_removal_with_an_offset_never_takes_the_other_one(self):
        self.city.installed = [installed(61, [-360, 400])]
        east = upgrade("U", PLAYGROUND, action="remove", offset=[60, 0])
        result = self.approved(self.plan(building_upgrades=[east]), ("U",))
        self.assertEqual((result["code"], self.sent("/build/building-upgrade/remove")), ("UPGRADE_NOT_INSTALLED", []), result)
        self.assertEqual(len(self.city.installed), 1)

    def test_removal_that_takes_effect_late_does_not_remove_a_second_one(self):
        self.city.installed = [installed(60, [-240, 400]), installed(61, [-360, 400])]
        get, build, late = self.city.get, self.city.build, []

        def slow_get(path: str, q: dict):
            body = get(path, q)
            if path == "/buildings/upgrades" and late == ["pending"]:  # 这次回读还看得到，之后才真正拆掉
                late.append("done")
                self.city.installed = [u for u in self.city.installed if u["entity"]["index"] != 60]
            return body

        def lost(path: str, q: dict):
            if path == "/build/building-upgrade/remove" and not late:
                late.append("pending")
                raise pe.bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "t")
            return build(path, q)

        self.city.get, self.city.build = slow_get, lost
        east = upgrade("U", PLAYGROUND, action="remove", offset=[60, 0])
        result = self.approved(self.plan(building_upgrades=[east]), ("U",))
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual([u["entity"]["index"] for u in self.city.installed], [61])
        self.assertEqual([q["index"] for p, q in self.city.posts if p.endswith("upgrade/remove")], ["60", "60"])

    def test_removal_is_not_redone_after_a_later_phase_adds_it_back(self):
        self.city.installed = [installed(60, AT, WING)]
        plan = self.plan(building_upgrades=[upgrade("U", action="remove"), upgrade("V", phase=2)])
        self.assertEqual(self.approved(plan, ("U",))["code"], "PHASE_DONE")
        self.compile(2)
        self.assertEqual(self.run_order(phase=2, without_preview=ex.BASIS)["code"], "PHASE_DONE")
        self.next_revision()
        self.city.posts.clear()
        self.assertEqual(self.run_order(without_preview=ex.BASIS)["code"], "PHASE_DONE")
        self.assertEqual((self.city.formal(), len(self.city.installed)), ([], 1))
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_upgrade_dropped_from_the_plan_is_listed_as_left_behind(self):
        self.approved(self.plan(building_upgrades=[upgrade(), upgrade("P", PLAYGROUND, offset=[60, 0])]))
        plan = self.plan(building_upgrades=[upgrade("P", PLAYGROUND, offset=[60, 0])])
        self.plan_path.write_text(ex.json.dumps(plan), encoding="utf-8")
        approval = city_plan.approve(plan, [1, 2], "市长", "对话")
        self.plan_path.with_name("plan-a.approval.json").write_text(ex.json.dumps(approval), encoding="utf-8")
        self.next_revision()
        self.assertEqual([s["op_id"] for s in self.order()["orphaned"]], ["U@r2"])

    def test_switch_the_mayor_turned_back_is_not_read_as_an_old_save(self):
        self.assertEqual(self.settings(out_of_service=True)["code"], "PHASE_DONE")
        self.city.options["outOfService"][0] = False
        self.assertEqual(self.run_order(without_preview=ex.BASIS)["code"], "PHASE_DONE")

    def lock_row_house(self, renamed: bool) -> dict:
        self.city.buildings += [house(80, -300), house(81, -292)]
        locked: dict[int, bool] = {80: False, 81: False}
        get, build = self.city.get, self.city.build

        def policies(path: str, q: dict):
            if path == "/buildings/policies":
                return {"options": [], "historical": {"supported": True, "value": locked[int(q["index"])]}}
            return get(path, q)

        def lock(path: str, q: dict):
            if path == "/buildings/historical/set":
                locked[int(q["index"])] = q["historical"] == "true"
                return {"applied": True}
            return build(path, q)

        self.city.get, self.city.build = policies, lock
        self.start(self.plan(building_settings=[{"id": "S", "phase": 1, "target": {"prefab": ROW, "at": [-300, 400]},
                                                 "historical": True}]))
        if renamed:  # 目标升级改了名，隔壁同名的一栋离它 8 m
            self.city.buildings[-2]["prefab"] = ROW.replace("L1", "L2")
        return {"code": self.finish()["code"], "locked": locked}

    def test_historical_lock_hits_the_row_house_at_that_spot(self):
        self.assertEqual(self.lock_row_house(False), {"code": "PHASE_DONE", "locked": {80: True, 81: False}})

    def test_historical_lock_never_moves_to_the_neighbour(self):
        self.assertEqual(self.lock_row_house(True), {"code": "BUILDING_NOT_FOUND", "locked": {80: False, 81: False}})

    def test_university_or_airport_expansion_is_held_without_a_ruling(self):
        self.city.buildings = [school(prefab="Airport01")]
        self.start(self.plan(building_upgrades=[{"id": "W", "phase": 1, "host": {"prefab": "Airport01", "at": AT},
                                                 "upgrade": "Airport01 Business Terminal"}]))
        result = self.finish()
        self.assertEqual((result["code"], self.sent("/build/building-upgrade")), ("TIA_REQUIRED", []), result)

    def test_upgrade_the_game_refuses_is_not_sent(self):
        self.city.refused_upgrade = "the upgrade is locked"
        self.start(self.plan(building_upgrades=[upgrade()]))
        self.assertEqual(self.finish()["code"], "UPGRADE_REFUSED")
        self.assertEqual(self.sent("/build/building-upgrade"), [])

    def test_missing_capability_is_reported_not_guessed(self):
        self.city.capabilities = []
        self.start(self.plan(building_upgrades=[upgrade()]))
        result = self.finish()
        self.assertEqual((result.get("blocked"), self.city.installed), ({"U": "BRIDGE_UNSUPPORTED"}, []), result)

    def remove(self, item: dict | None = None) -> dict:
        plan = self.plan(building_upgrades=[item or upgrade(action="remove")])
        self.plan_path.write_text(ex.json.dumps(plan), encoding="utf-8")
        approval = city_plan.approve(plan, [1, 2], "市长", "对话", t0=["U"])
        self.plan_path.with_name("plan-a.approval.json").write_text(ex.json.dumps(approval), encoding="utf-8")
        self.compile()
        return self.finish()

    def test_upgrade_removal_is_dry_run_first_and_recorded(self):
        self.city.installed = [{"entity": {"index": 60, "version": 1}, "prefab": WING, "position": ex.xz(*AT), "removable": True}]
        result = self.remove()
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual((self.city.installed, self.results()["U"]["removed"]["prefab"]), ([], WING))
        self.assertEqual([q.get("dryRun") for p, q in self.city.posts if p == "/build/building-upgrade/remove"], ["true", None])

    def test_upgrade_removal_without_the_upgrade_stops(self):
        result = self.remove()
        self.assertEqual(result["code"], "UPGRADE_NOT_INSTALLED", result)
        self.assertEqual(self.sent("/build/building-upgrade/remove"), [])

    def water_supply(self, *, backup: int = 0) -> dict:
        host = self.city.buildings[-1]
        host["prefab"] = PUMP
        pumps = [{**host, "capacity": 100}]
        if backup:
            reserve = {**host, "entity": {"index": 41, "version": 1}, "position": ex.xz(-500, 400)}
            pumps.append({**reserve, "capacity": backup})
            self.city.buildings.append(reserve)
        water = {"freshConsumption": 80, "pumps": {"items": {"items": pumps, "truncated": False}}}
        normal = self.city.get

        def get(path: str, params: dict):
            if path == "/city/facts":
                return {"schemaVersion": 1, "sections": {"water": {"ok": True, "data": water}}}
            return normal(path, params)

        self.city.get = get
        return {"prefab": PUMP, "at": AT}

    def test_do_not_switch_off_the_only_working_water_pump(self):
        for backup, wanted in ((0, "REMOVAL_LAST_ONE"), (60, "REMOVAL_LAST_ONE"), (100, "PHASE_DONE")):
            with self.subTest(backup=backup):
                self.setUp()
                target = self.water_supply(backup=backup)
                self.start(self.plan(building_settings=[{"id": "S", "phase": 1, "target": target, "out_of_service": True}]))
                result = self.finish()
                self.assertEqual(result["code"], wanted, result)
                self.assertEqual([q.get("dryRun") for q in self.sent("/buildings/policies/set")],
                                 ["true", None] if wanted == "PHASE_DONE" else [])

    def test_removing_a_pump_upgrade_needs_independent_supply_unless_already_disabled(self):
        for backup, enabled, wanted in ((0, True, "REMOVAL_UNREADABLE"), (0, False, "PHASE_DONE"), (100, True, "PHASE_DONE")):
            with self.subTest(backup=backup, enabled=enabled):
                self.setUp()
                host = self.water_supply(backup=backup)
                self.city.installed = [{**installed(60, name=EXTRA_PUMP), "enabled": enabled}]
                result = self.remove(upgrade(name=EXTRA_PUMP, host=host, action="remove"))
                self.assertEqual(result["code"], wanted, result)
                self.assertEqual([q.get("dryRun") for q in self.sent("/build/building-upgrade/remove")],
                                 ["true", None] if wanted == "PHASE_DONE" else [])

    def test_giving_a_water_pump_a_parking_fee_does_not_read_supply(self):
        target = self.water_supply()
        normal = self.city.get

        def get(path: str, params: dict):
            self.assertNotEqual(path, "/city/facts")
            return normal(path, params)

        self.start(self.plan(building_settings=[{"id": "S", "phase": 1, "target": target, "parking_fee": 20}]))
        self.city.get = get
        result = self.finish()
        self.assertEqual((result["code"], self.city.options["paidParking"]), ("PHASE_DONE", [True, 20.0]), result)

    def settings(self, **fields) -> dict:
        self.city.add_district("老城", [(-600, 300), (-400, 300), (-400, 500), (-600, 500)])
        self.start(self.plan(building_settings=[{"id": "S", "phase": 1, "target": dict(TARGET), **fields}]))
        return self.finish()

    def test_building_settings_are_sent_once_and_read_back(self):
        result = self.settings(out_of_service=True, emptying=None, parking_fee=20, service_districts=["老城"])
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual((self.city.options["outOfService"][0], self.city.options["paidParking"], len(self.city.served)),
                         (True, [True, 20.0], 1))
        self.city.posts.clear()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.city.posts, [])
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_setting_already_as_wanted_sends_nothing(self):
        result = self.settings(out_of_service=False)
        self.assertEqual((result["code"], self.sent("/buildings/policies/set")), ("PHASE_DONE", []), result)

    def test_setting_the_dry_run_refuses_is_not_sent(self):
        self.city.refusal = "locked"
        result = self.settings(out_of_service=True)
        self.assertEqual((result["code"], self.city.options["outOfService"][0]), ("BUILDING_SETTING_REFUSED", False), result)

    def test_existing_line_is_set_without_redrawing(self):
        self.city.add_line("旧线", [(-500, 0), (-200, 0)])
        self.city.lines[0]["policies"].append({"name": pe.SUSPEND_POLICY, "active": False, "adjustment": 0.0, "slider": None})
        self.start(self.plan(transit=[{"id": "T", "phase": 1, "type": "bus", "existing": "旧线", "stops": [], "fare": 5,
                                       "suspended": True}]))
        result = self.finish()
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual(self.sent("/transit/lines/create"), [])
        on = {p["name"]: p["adjustment"] for p in self.city.lines[0]["policies"] if p["active"]}
        self.assertEqual(on, {pe.TICKET_POLICY: 5.0, pe.SUSPEND_POLICY: 0.0})

    def test_existing_line_with_two_of_the_name_stops(self):
        self.city.add_line("旧线", [(-500, 0), (-200, 0)])
        self.start(self.plan(transit=[{"id": "T", "phase": 1, "type": "bus", "existing": "旧线", "stops": [], "fare": 5}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.add_line("旧线", [(-500, 40), (-200, 40)])  # 编完工单又多出一条同名的
        self.assertEqual(self.run_order()["code"], "LINE_AMBIGUOUS")
        self.assertEqual(self.sent("/transit/lines/policies/set"), [])

    def test_milestone_popup_is_closed_and_written_to_the_receipt(self):
        self.city.milestone, self.city.forced = True, "popup"
        self.start(self.plan(building_settings=[{"id": "S", "phase": 1, "target": dict(TARGET), "out_of_service": True}]))
        result = self.finish()
        self.assertIsNone(self.city.forced)
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertIn("/ui/popups/dismiss", [p for p, _ in self.city.posts])

    def test_popup_that_stays_is_left_for_the_mayor(self):
        self.city.forced, self.city.unknown_popup = "popup", True
        self.start(self.plan())
        result = self.run_order()
        self.assertEqual((result["code"], self.city.formal()), ("POPUP_NEEDS_MAYOR", []), result)

    def test_popup_during_growth_is_closed_and_the_run_goes_on(self):
        self.city.milestone = True
        self.start(self.plan())
        sent = self.city.post

        def post(path: str, q: dict):
            reply = sent(path, q)
            if path == "/sim/run" and self.city.milestone:
                self.city.forced, self.city.speed = "popup", 0
            if path == "/ui/popups/dismiss":
                self.city.speed = 4  # 弹窗记着原来在跑，关掉就接着走
            return reply

        who = {key: self.order()[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        record = ex.work_order_lock.acquire(**who, lock_path=self.lock_path)
        with mock.patch.object(self.city, "post", post):
            result = pe.observe(self.dir / "work-orders" / "plan-a-p1.json", record["token"], self.dir / "watch.json",
                                hours=1, transport=self.city)
        ex.work_order_lock.release(record["token"], lock_path=self.lock_path)
        self.assertEqual(result["code"], "OBSERVE_DONE", result)
        self.assertEqual([p["milestones"] for p in result["popups"]], [1])

    def test_nothing_is_dismissed_without_a_blocking_popup(self):
        self.city.milestone = True  # 有待看的弹窗，但没按住游戏（市长关了阻塞弹窗）
        bridge = pe._Bridge(pe.bridge_guard.WRITER_ROLE, "x", self.city)
        with mock.patch.object(bridge, "read", return_value={"simulation": {"forcedPause": None}}):
            self.assertIsNone(popups.clear(bridge, keep_paused=True))


class TrimCity(ex.RoadworkCity):
    """再会拆道路升级件。"""

    def edited(self, q: dict) -> dict[str, set]:
        if "remove" not in q:
            return super().edited(q)
        have, gone = self.upgrades.get(int(q["index"]), {}), set(q["remove"].split(","))
        sides = ("left", "right") if q["side"] == "both" else (q["side"],)
        return {side: set(have.get(side, ())) - (gone if side in sides else set()) for side in ("left", "right", "general")}

    def ineffective(self, q: dict, place: str) -> list[str]:
        return [] if "remove" in q else super().ineffective(q, place)


class PartlyRemovedRoadUpgradeTests(ex.RoadworkCase):
    """第 1 期两侧装草和树，第 2 期只拆左侧的树：第 1 期再跑只管还归它的部分。"""

    def setUp(self) -> None:
        super().setUp()
        self.city = TrimCity()
        self.city.capabilities = ["roadUpgradeEdit"]
        readable = mock.patch.object(pe.bridge_guard, "READ_ONLY_GET_PATHS",
                                     pe.bridge_guard.READ_ONLY_GET_PATHS | {"/city/road-upgrades"})
        readable.start()
        self.addCleanup(readable.stop)
        base = {"segments": [ex.SIDE_SEG]}
        plan = self.plan(upgrades=[{"id": "UP1", "phase": 1, "upgrades": ["grass", "trees"], "side": "both", **base},
                                   {"id": "UP2", "phase": 2, "upgrades": ["trees"], "side": "left", "remove": True, **base}])
        for phase in plan["phases"]:
            phase["growth_window_hours"] = 0
        ex.write_signed_plan(self, plan, (1, 2))
        self.compile()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.compile(2)
        self.assertEqual(self.run_order(phase=2)["code"], "PHASE_DONE")
        self.next_revision()
        self.have = self.city.upgrades[5]
        self.city.posts.clear()

    def test_removed_side_is_neither_checked_nor_put_back(self) -> None:
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.sent("/build/upgrade"), [])
        self.assertEqual(sorted(len(self.have[s]) for s in ("left", "right")), [1, 2])
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_the_rest_is_still_built_and_checked(self) -> None:
        for side in ("left", "right"):
            self.have[side].clear()
        self.assertFalse(self.verify()["complete"])
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(sorted((q["upgrades"], q["side"] == "both") for q in self.sent("/build/upgrade")),
                         [("grass", True), ("trees", False)])
        self.assertEqual(sorted(len(self.city.upgrades[5][s]) for s in ("left", "right")), [1, 2])


class UpgradeRemovalTests(ex.NewBridgeCase):
    """upgrades[].remove 只在带 roadUpgradeEdit 的桥上做。"""

    def test_remove_is_sent_as_remove_or_refused_by_an_old_bridge(self):
        item = {"id": "G", "phase": 1, "upgrades": ["soundBarrier"], "links": ["L1"], "remove": True}
        steps = city_plan.phase_steps(self.small_plan(upgrades=[item]), 1)
        [step] = [s for s in steps if s["source"] == "G"]
        self.assertEqual(step["params"], {"remove": "soundBarrier", "side": "both"})
        self.assertTrue(step["expect"]["remove"])


# 父类的用例在各自的文件里跑过了，这里只跑本文件写的。
for _case in (RunTests, UpgradeRemovalTests):
    for _name in [n for n in dir(_case) if n.startswith("test") and n not in vars(_case)]:
        setattr(_case, _name, None)
del _case


if __name__ == "__main__":
    unittest.main()
