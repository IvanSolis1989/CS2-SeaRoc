"""现有设施加建件（building_upgrades）的编案、施工和回读。假桥的应答照 RequestHandlers.BuildingActions.cs 和 Facts.Social.cs。"""
from __future__ import annotations

import copy
import unittest

from test_plan_executor import ExecutorCase, FakeCity, city_plan, pe, xz
import consultation  # noqa: E402  test_plan_executor 把 scripts 放进了 sys.path
import plan_parts  # noqa: E402

SCHOOL, WING, PLAYGROUND = "ElementarySchool01", "ElementarySchool01 Extension Wing", "ElementarySchool01 Playground"
ROUTE = "/build/building-upgrade"
ONE_ONLY = "only one per building and it is already installed"
CLEAN = {"preview": True, "applied": False, "unchanged": {
    "status": "PASS", "changed": [], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0}}}


def wing(item: str, x: float, **extra) -> dict:
    return {"id": item, "phase": 1, "host": {"prefab": SCHOOL, "at": [x, 60]}, "upgrade": WING, **extra}


class SchoolCity(FakeCity):
    """有几所现成小学的城。wings 是主体编号 → 已装的加建件；refusals 是桥对某一所的拒绝原话。"""

    def __init__(self, xs=(100, 280, 460)) -> None:
        super().__init__()
        self.buildings = [{"entity": {"index": 40 + i, "version": 1}, "prefab": SCHOOL, "kind": "service/other", "position": xz(x, 60),
                           "facingDegrees": 90, "lotMeters": {"width": 64, "depth": 48}} for i, x in enumerate(xs)]
        self.wings: dict[int, list[dict]] = {}
        self.refusals: dict[int, str] = {}
        self.preview = {"verdict": "pass", **CLEAN}
        self.owned: set[int] = set()  # 现场有归属的附属对象

    def snapshot(self, revision: int) -> dict:
        return {**super().snapshot(revision), "buildings": {"buildings": copy.deepcopy(self.buildings)}}

    def install(self, host: int, name: str, position: dict) -> None:
        self.wings.setdefault(host, []).append({
            "entity": {"index": 600 + sum(map(len, self.wings.values())), "version": 1}, "prefab": name, "title": name,
            "kind": "extension" if name == WING else "building", "enabled": True, "removable": True, "position": position})

    def get(self, path: str, q: dict):
        if path == "/buildings/upgrades":
            host = int(q["index"])
            mine = self.wings.get(host, [])
            reason = self.refusals.get(host) or (ONE_ONLY if any(u["prefab"] == WING for u in mine) else None)
            return {"building": {"entity": {"index": host, "version": 1}, "prefab": SCHOOL}, "canTakeUpgrades": True, "installed": mine,
                    "available": [
                        {"prefab": WING, "placement": "fixed", "installable": reason is None, "reason": reason, "onlyOne": True},
                        {"prefab": PLAYGROUND, "placement": "free", "installable": True, "reason": None, "onlyOne": False}]}
        if path == "/entity/inspect":
            return {"entity": q, "prefab": "Walking Area", "flags": ["hasOwner"] if int(q["index"]) in self.owned else []}
        if path == "/city/facts" and "education" in q.get("sections", ""):
            rows = [{"entity": b["entity"], "prefab": SCHOOL, "level": "elementary", "students": 0,
                     "capacity": 1000 + 500 * sum(u["prefab"] == WING for u in self.wings.get(b["entity"]["index"], []))}
                    for b in self.buildings if b["prefab"] == SCHOOL]
            return {"schemaVersion": 1, "stalenessWarning": "loaded recently", "sections": {
                "education": {"ok": True, "data": {"levels": [], "facilities": {"totalMatches": len(rows), "items": rows}}}}}
        return super().get(path, q)

    def build(self, path: str, q: dict):
        if path != ROUTE:
            return super().build(path, q)
        host = next(b for b in self.buildings if str(b["entity"]["index"]) == q["index"])
        self.install(int(q["index"]), q["upgrade"], xz(float(q["x"]), float(q["z"])) if "x" in q else host["position"])
        return {"installed": True, "upgrade": q["upgrade"], "building": host["entity"], "placement": "free" if "x" in q else "fixed",
                "before": {"installedUpgrades": []}, "note": "committed this frame; verify via /buildings/upgrades", "cost": 9}


class OfflineTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = SchoolCity()

    def found(self, *items: dict) -> tuple[set[str], set[str]]:
        """这些条目报的（错误, 警告）。"""
        result = city_plan.validate(self.small_plan(building_upgrades=list(items)), self.city.snapshot(1))
        ids = {item["id"] for item in items}
        return tuple({e["code"] for e in result[level] if ids & set(e["ids"])} for level in ("errors", "warnings"))

    def test_only_entries_that_are_written_wrong_block_the_plan(self):
        self.assertEqual(self.found(wing("A", 100), wing("P", 100, upgrade=PLAYGROUND, offset=[60, 0])), (set(), set()))
        for code, item in (("UPGRADE_HOST_MISMATCH", wing("A", 100, upgrade="HighSchool01 Library")),
                           ("BAD_FIELD", wing("A", 100, offset=[60, 0])),  # 位置固定
                           ("BAD_FIELD", wing("A", 100, upgrade=PLAYGROUND)),  # 要给位置
                           ("BAD_FIELD", wing("A", 100, action="remove"))):  # 不能当成加装去做
            with self.subTest(item=item):
                self.assertEqual(self.found(item)[0], {code})
        self.assertEqual(self.found(wing("A", 100), wing("B", 101))[0], {"UPGRADE_DUPLICATE"})
        self.assertEqual(self.found(wing("A", 900)), (set(), {"BUILDING_NOT_FOUND"}))
        self.assertEqual(self.found(wing("A", 100, upgrade="New Pack Wing")), (set(), {"UPGRADE_UNKNOWN"}))

    def test_bureaus_holds_and_phase_fingerprint_know_the_field(self):
        for prefab, agent in ((SCHOOL, plan_parts.PUBLIC), ("CoalPowerPlant01", plan_parts.UTILITY), ("BusDepot01", plan_parts.TRANSIT),
                              ("PoliceStation01", plan_parts.SAFETY), ("ParkMaintenanceDepot01", plan_parts.PUBLIC)):
            self.assertEqual(plan_parts.owner("building_upgrades", {"host": {"prefab": prefab}}), agent, prefab)
        self.assertIn("building_upgrades", plan_parts.COLLECTIONS)
        self.assertIn("building_upgrades", consultation.HOLD_KINDS)
        plan = self.small_plan()
        self.assertEqual(consultation.phase_digest(plan, 1), consultation.phase_digest({**plan, "building_upgrades": []}, 1))  # 老分期不受影响
        self.assertNotEqual(consultation.phase_digest(plan, 1), consultation.phase_digest({**plan, "building_upgrades": [wing("A", 100)]}, 1))


class RunTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = SchoolCity()

    def upgrade(self) -> dict:
        """只办加建件，同点名施工。"""
        return self.run_order(wanted=lambda step: step["expect"]["kind"] == "building_upgrade")

    def sent(self) -> list[dict]:
        return [q for path, q in self.city.formal() if path == ROUTE]

    def result(self, op: str) -> dict:
        return next(s for s in self.order()["steps"] if s["op_id"] == op)["result"]

    def test_wing_is_previewed_installed_and_read_back_with_the_new_capacity(self):
        self.start(self.small_plan(building_upgrades=[wing("A", 102)]))
        self.upgrade()
        self.assertEqual(self.states()["A"], "ok")
        self.assertEqual([q for path, q in self.city.posts if path.endswith("building-upgrade")],
                         [{"upgrade": WING, "index": "40", "version": "1"}] * 2)  # 先预演再发，参数相同
        self.assertEqual(self.result("A")["capacity"], {"before": 1000, "after": 1500})
        self.next_revision()
        self.upgrade()
        self.assertEqual((self.states()["A"], len(self.sent())), ("ok", 1))
        self.assertEqual(self.result("A")["capacity"], {"before": 1000, "after": 1500})

    def test_the_hosts_own_paving_is_not_a_demolition_but_anything_else_unreadable_still_stops(self):
        """实机 r126：加盖预演把学校自带的步行面列进 deleted，只有名字，没有位置。"""
        paving = {"index": 1409966, "version": 1, "prefab": "Walking Area", "position": None, "building": False}
        none = {"count": 0, "buildings": 0, "items": [], "truncated": False}
        self.start(self.small_plan(building_upgrades=[wing("A", 100)]))
        for owned, forced, building in ((False, False, False), (True, True, False), (True, False, True), (True, False, False)):
            with self.subTest(owned=owned, forced=forced, building=building):
                self.city.owned = {1409966} if owned else set()
                item = {**paving, "building": building}
                self.city.preview = {"verdict": "pass", **CLEAN, "result": {"deleted": [item], "deletedCount": 1},
                                     "willDemolish": {**none, "count": 1, "items": [item]} if forced else none}
                stop = self.upgrade()["code"]
                if not owned or forced or building:
                    self.assertEqual((stop, self.states()["A"], self.sent()), ("DEMOLISH_UNREADABLE", "pending", []))
        self.assertEqual((self.states()["A"], self.result("A")["capacity"]), ("ok", {"before": 1000, "after": 1500}))
        self.assertEqual([part["prefab"] for part in self.result("A")["preview"]["host_parts"]], ["Walking Area"])
        self.assertEqual(self.result("A").get("removed", []), [])

    def test_wing_already_on_site_is_recorded_without_sending(self):
        self.city.install(40, WING, xz(100, 60))
        self.start(self.small_plan(building_upgrades=[wing("A", 100)]))
        self.upgrade()
        self.assertEqual((self.states()["A"], self.sent()), ("ok", []))
        self.assertEqual(self.result("A")["capacity"], {"before": None, "after": 1500})

    def test_free_standing_upgrade_is_placed_beside_the_host_by_its_facing(self):
        self.start(self.small_plan(building_upgrades=[wing("P", 100, upgrade=PLAYGROUND, offset=[0, 60], rotation=90)]))
        self.upgrade()
        self.assertEqual(self.states()["P"], "ok")
        self.assertEqual([float(self.sent()[0][key]) for key in ("x", "z", "rotation")], [160, 60, 180])  # 主体朝东

    def test_free_standing_upgrade_that_lands_elsewhere_is_not_recorded(self):
        build = self.city.build
        self.city.build = lambda path, q: build(path, {**q, "x": str(float(q["x"]) + 8)} if path == ROUTE else q)
        self.start(self.small_plan(building_upgrades=[wing("P", 100, upgrade=PLAYGROUND, offset=[0, 60])]))
        self.assertEqual(self.upgrade()["code"], "READBACK_MISMATCH")
        self.assertEqual((self.states()["P"], len(self.sent())), ("failed", 1))

    def test_wing_waits_for_a_host_placed_in_the_same_phase(self):
        self.start(self.small_plan(
            facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": SCHOOL, "place": "free", "x": 700, "z": 60, "rotation": 0}],
            building_upgrades=[wing("A", 700)]))
        only = lambda op: lambda step: step["op_id"] == op
        self.assertEqual(self.run_order(wanted=only("A"))["blocked"], {"A": "DEPENDENCY_PENDING"})
        self.run_order(wanted=only("F"))
        self.run_order(wanted=only("A"))
        self.assertEqual((self.states()["A"], len(self.sent())), ("ok", 1))

    def test_wing_dropped_from_the_plan_is_listed_as_left_behind(self):
        self.start(self.small_plan(building_upgrades=[wing("A", 100), wing("B", 280)]))
        self.upgrade()
        self.write_plan(self.small_plan(building_upgrades=[wing("B", 280)]))
        self.assertEqual([op.split("@")[0] for op in self.next_revision()["orphaned"]], ["A"])


if __name__ == "__main__":
    unittest.main()
