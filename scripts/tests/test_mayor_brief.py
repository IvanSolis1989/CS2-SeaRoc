"""开局：本图承载力现算、市长意向书、总规的 target，以及市长没答的重大事项扣住相关步骤。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import city_capacity as cap  # noqa: E402
import city_plan  # noqa: E402
import consultation as cs  # noqa: E402
import mayor_brief as mb  # noqa: E402

RES, CELL, LOW = 40, 56.0, -1120.0
DAY = "2026-01-02"


def terrain_snapshot(wet_cols: int = 0, steep_cols: int = 0, **extra) -> dict:
    """平地；西侧 wet_cols 列是水，东侧 steep_cols 列是约 36% 的陡坡。"""
    heights = [20.0 * max(0, col - (RES - steep_cols - 1)) for _ in range(RES) for col in range(RES)]
    depths = [5.0 if col < wet_cols else 0.0 for _ in range(RES) for col in range(RES)]
    return {"save_id": "s1", "synthetic": True, "run_id": "r1", "revision": 1,
            "terrain": {"resolution": RES, "worldMin": LOW, "cellSize": CELL, "heights": heights, "waterDepths": depths},
            "buildings": {"buildings": []}, "outside_connections": {"items": []}, **extra}


def plan(**extra) -> dict:
    # 一块 1120×1120 的高层住宅（125 ha）过了开局门槛
    return {"proposal_id": "p", "save_id": "s1", "synthetic": True, "run_id": "r1", "revision": 1,
            "phases": [{"no": 1}, {"no": 2}], "facilities": [], "transit": [], "links": [], "grids": [],
            "zones": [{"id": "Z", "phase": 1, "zone": "EU Residential High", "density": "high", "rect": [0, -560, 1120, 560]}],
            **extra}


class CapacityTests(unittest.TestCase):
    def test_water_steep_and_kept_land_are_not_buildable(self):
        flat = cap.compute(terrain_snapshot())
        cut = cap.compute(terrain_snapshot(wet_cols=10, steep_cols=10))
        cell_ha = CELL * CELL / 1e4
        self.assertAlmostEqual(cut["land"]["water_ha"], 10 * RES * cell_ha, delta=1)
        self.assertGreater(cut["land"]["steep_ha"], 9 * RES * cell_ha)
        self.assertLess(cut["population"][1], flat["population"][1])
        kept = cap.compute(terrain_snapshot(), {"keeps": [{"kind": "landscape", "rect": [LOW, LOW, 0, 1120]}]})
        self.assertLess(kept["population"][1], 0.6 * flat["population"][1])

    def test_capacity_is_one_tier_with_jobs_matched_to_workers(self):
        result = cap.compute(terrain_snapshot())
        labor = sum(city_plan.LABOR_SHARE) / 2
        people, jobs = result["population"][1], result["jobs"][1]
        self.assertAlmostEqual(jobs / (people * labor), 1.0, delta=0.05)
        self.assertFalse({"limit", "balanced"} & set(result))
        self.assertIn("高层住宅", result["extrapolated"])
        self.assertIn("先放一小块高层住宅", result["advice"])
        low, middle, high = result["population"]
        self.assertTrue(0 < low < middle < high)

    def test_each_residential_class_folds_to_full_level_by_its_own_buildings(self):
        ok = lambda data: {"ok": True, "data": data}
        zones = [{"zone": f"EU Residential {d}", "density": d, "areaType": "Residential", "office": False,
                  "occupiedCells": 1000} for d in ("Low", "Medium", "High")]
        facts = {"schemaVersion": 1, "sections": {
            "landUse": ok({"zones": zones}), "population": ok({"population": 3000}),
            "housing": ok({"byDensity": {"low": {"homes": 80}, "medium": {"homes": 1280}, "high": {"homes": 3200}},
                           "total": {"households": 1500}})}}

        def rates(low_level: int, high: bool = True) -> dict:
            names = [f"EU_ResidentialLow01_L{low_level}_2x3"] * 20 + ["EU_ResidentialMedium01_L3_4x4"]
            names += ["EU_ResidentialHigh01_L5_4x4"] if high else []
            return cap.densities(terrain_snapshot(city_facts=facts, buildings={"buildings": [
                {"prefab": name, "kind": "residential"} for name in names]}))

        young, grown = rates(1), rates(5)
        self.assertGreater(young["homes_low"]["value"][1], grown["homes_low"]["value"][1])
        for key in ("homes_medium", "homes_high"):
            self.assertEqual(young[key], grown[key])
        self.assertFalse(grown["homes_high"]["extrapolated"])
        unsampled = rates(5, high=False)["homes_high"]  # 有户数但没有本类楼的等级：给区间，标外推
        self.assertTrue(unsampled["extrapolated"])
        self.assertLess(unsampled["value"][0], unsampled["value"][1])
        self.assertAlmostEqual(unsampled["value"][2], 2 * unsampled["value"][0], delta=0.1)

    def test_adding_a_little_high_density_does_not_discard_the_job_reading(self):
        ok = lambda data: {"ok": True, "data": data}
        office = lambda density, cells: {"zone": f"Office {density}", "density": density, "areaType": "Industrial",
                                         "office": True, "occupiedCells": cells}

        def city(*zones):
            return terrain_snapshot(city_facts={"schemaVersion": 1, "sections": {
                "landUse": ok({"zones": list(zones)}),
                "workplaces": ok({"bySector": {"office": {"workplaces": 1800}}})}})

        alone, both = city(office("Low", 1000)), city(office("Low", 1000), office("High", 40))
        self.assertAlmostEqual(cap.measured(both)["jobs_office_low"], 1800 / (6.4 + 2.5 * 0.256), delta=0.1)
        rate = cap.densities(both)["jobs_office_low"]
        self.assertIn("高低层混在一起推算", rate["source"])
        self.assertAlmostEqual(cap.compute(both)["population"][1] / cap.compute(alone)["population"][1], 1.0, delta=0.1)
        self.assertEqual(cap.measured(city(office("Low", 100), office("High", 100))), {})  # 合计 1.3 ha 不算实测

    def test_labor_share_is_read_from_the_snapshot_when_it_is_there(self):
        borrowed = cap.densities(terrain_snapshot())["labor_share"]
        self.assertTrue(borrowed["extrapolated"])
        self.assertEqual(borrowed["value"][::2], list(city_plan.LABOR_SHARE)[::-1])
        working = terrain_snapshot(labor={"employed": 4500, "unemploymentRate": 10.0, "jobs": {"free": 0}},
                                   city_overview={"population": 10000})
        own = cap.densities(working)["labor_share"]
        self.assertFalse(own["extrapolated"])
        self.assertEqual(own["value"], [0.55, 0.5, 0.45])
        result = cap.compute(working)
        self.assertAlmostEqual(result["jobs"][1] / result["population"][1], 0.5, delta=0.02)
        self.assertTrue(any("劳动力占人口 45.0%–55.0%" in line for line in result["assumptions"]))

    def test_snapshot_taken_before_the_city_was_counted_is_refused(self):
        stale = terrain_snapshot(city_facts={"schemaVersion": 1, "stalenessWarning": "刚读档", "sections": {}})
        partial = terrain_snapshot(coverage={"complete": False, "problems": ["采集期间模拟在推进"]})
        for snapshot in (stale, partial):
            with self.assertRaisesRegex(ValueError, "放开游戏约 40 秒后重采"):
                cap.compute(snapshot)
            with self.assertRaisesRegex(ValueError, "SNAPSHOT_NOT_READY"):
                mb.new(snapshot, "p", "none.json")
        self.assertTrue(cap.compute(terrain_snapshot(coverage={"complete": True, "problems": []}))["ok"])

    def test_missing_terrain_is_reported_not_guessed(self):
        result = cap.compute({"save_id": "s1", "synthetic": True})
        self.assertFalse(result["ok"])
        self.assertNotIn("limit", result)

    def test_readings_from_this_save_replace_borrowed_density(self):
        def facts(data):
            return {"ok": True, "data": data}
        snapshot = terrain_snapshot(city_facts={"schemaVersion": 1, "sections": {
            "landUse": facts({"zones": [{"zone": "EU Residential Medium", "density": "Medium", "areaType": "Residential",
                                         "office": False, "occupiedCells": 1000}]}),
            "housing": facts({"byDensity": {"medium": {"homes": 1920}}, "total": {"households": 1920}}),
            "population": facts({"population": 3840})}},
            buildings={"buildings": [{"prefab": "EU_ResidentialMedium01_L5_4x4", "kind": "residential"}]})
        rates = cap.densities(snapshot)
        # 1000 格 = 6.4 ha，1920 户 = 300 户/ha；现有全是 5 级，不再往上乘
        self.assertFalse(rates["homes_medium"]["extrapolated"])
        self.assertAlmostEqual(rates["homes_medium"]["value"][1], 300.0, delta=0.1)
        self.assertAlmostEqual(rates["persons_per_home"]["value"][1], 2.0)
        self.assertTrue(rates["homes_low"]["extrapolated"])


class BriefTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "plans"
        self.folder.mkdir()
        self.path = self.folder / "p.json"
        self.snapshot = terrain_snapshot()

    def brief(self, **picks) -> dict:
        brief = mb.new(self.snapshot, "p", self.folder / "none.json")
        mb.answer(brief, "都按默认", DAY, picks)
        return brief

    def save(self, brief: dict) -> None:
        (self.folder / "p.brief.json").write_text(json.dumps(brief, ensure_ascii=False), encoding="utf-8")

    def test_defaults_and_answers_are_recorded_apart(self):
        brief = mb.new(self.snapshot, "p", self.folder / "none.json")
        self.assertTrue(mb.check(brief, plan()))  # 没问过市长
        mb.answer(brief, "高层按方案来", DAY, {"housing": "A"})
        self.assertEqual(mb.check(brief, plan()), [])
        self.assertEqual(brief["answers"]["housing"],
                         {"status": "答复", "choice": ["A"], "quote": "高层按方案来", "date": DAY})
        self.assertEqual(brief["answers"]["pace"]["status"], "未答，按默认")
        for bad in ({"housing": "Z"}, {"pace": "A,B"}, {"nothing": "A"}):
            with self.assertRaisesRegex(ValueError, "ANSWER_INVALID"):
                mb.answer(brief, "改一下", DAY, bad)
        with self.assertRaisesRegex(ValueError, "QUOTE_INVALID"):
            mb.answer(brief, "待确认", DAY)

    def test_prompt_is_one_line_per_question_and_batches_fit_the_tool(self):
        brief = mb.new(self.snapshot, "p", self.folder / "none.json")
        lines = mb.text(brief).splitlines()
        for number in range(1, len(brief["questions"]) + 1):
            self.assertEqual(sum(line.startswith(f"{number}. ") for line in lines), 1)
        for batch in mb.batches(brief):
            self.assertLessEqual(len(batch["questions"]), 4)
            self.assertTrue(all(2 <= len(q["options"]) <= 4 for q in batch["questions"]))

    def test_facts_already_in_the_save_are_not_asked_again(self):
        settings = {"schemaVersion": 1, "sections": {"settings": {"ok": True, "data": {
            "unlimitedMoney": True, "naturalDisasters": False}}}}
        ids = lambda snapshot: {q["id"] for q in mb.new(snapshot, "p", self.folder / "none.json")["questions"]}
        self.assertNotIn("switches", ids(terrain_snapshot(city_facts=settings)))
        self.assertIn("switches", ids(self.snapshot))

    def test_at_most_fifteen_questions_in_four_batches_and_defaults_come_first(self):
        brief = mb.new(terrain_snapshot(outside_connections={"items": [{"types": ["Road", "ElectricityLine"]}]}),
                       "p", self.folder / "none.json")
        self.assertLessEqual(len(brief["questions"]), 15)
        self.assertLessEqual(len(mb.batches(brief)), 4)
        text = mb.text(brief)
        self.assertIn("都按默认", text.splitlines()[0])
        self.assertIn("都按默认", mb.batches(brief)[0]["hint"])
        self.assertIn("电力线 1", text)
        self.assertNotIn("ElectricityLine", text)
        self.assertIn(f"约 {CELL:.0f} 米宽", text)
        self.assertNotIn("极限", text)

    def test_population_above_what_the_map_holds_is_said_out_loud(self):
        brief = mb.new(self.snapshot, "p", self.folder / "none.json")
        most = brief["capacity"]["population"][2]
        for wanted, over in ((most // 2, False), (most * 3, True)):
            mb.answer(brief, "人口按这个数", DAY, {"scale": "B"}, population=wanted)
            self.assertEqual(any("放不下" in line for line in mb.listing(brief)), over)
            self.assertEqual(any("放不下" in w for w in mb.target(brief, self.snapshot).get("warnings", [])), over)

    def test_saying_no_ports_does_not_cancel_rail_freight(self):
        brief = self.brief(hubs="A,B,D", hub_site="D")
        self.assertEqual({k: v for k, v in mb.choices(brief).items() if k in mb.FACILITIES.values()},
                         {"airport": False, "cargo_port": False, "passenger_port": False, "rail_freight": True})

    def gap(self, data: dict) -> list[tuple[str, str]]:
        result = city_plan.validate(data, self.snapshot, plan_path=self.path)
        return [(level, item["code"]) for level in ("errors", "warnings") for item in result[level]
                if item["code"] in ("BRIEF_MISSING", "DENSIFY_LATER")]

    def test_opening_plan_needs_brief_and_target_but_a_building_city_only_warns(self):
        big = plan()
        self.assertEqual(self.gap(big), [("errors", "BRIEF_MISSING")])
        brief = self.brief()
        self.save(brief)
        self.assertEqual(self.gap(big), [("errors", "BRIEF_MISSING")])  # 还没写 target
        self.assertEqual(self.gap({**big, "target": mb.target(brief, self.snapshot)}), [])
        small = plan(zones=[{"id": "Z", "phase": 1, "zone": "EU Residential High", "density": "high", "rect": [0, 0, 560, 560]}])
        (self.folder / "p.brief.json").unlink()
        self.assertEqual(self.gap(small), [])
        # 同一存档别的方案已经批过：在施工的城市只提醒
        (self.folder / "old.approval.json").write_text(json.dumps({"save_id": "s1", "phases": [1]}), encoding="utf-8")
        self.assertEqual(self.gap(big), [("warnings", "BRIEF_MISSING")])

    def test_low_density_on_flat_land_is_flagged_unless_the_mayor_keeps_it(self):
        brief = self.brief()
        low = plan(zones=[{"id": "Z", "phase": 1, "zone": "EU Residential Low", "density": "low", "rect": [0, 0, 400, 400]}])
        low["target"] = mb.target(brief, self.snapshot)
        self.save(brief)
        self.assertAlmostEqual(mb.densify_ha(low, self.path, self.snapshot), 16.0)
        self.assertIn(("warnings", "DENSIFY_LATER"), self.gap(low))
        brief["keep"] = [{"kind": "low_density", "rect": [0, 0, 400, 400]}]
        self.save(brief)
        self.assertEqual(mb.densify_ha(low, self.path, self.snapshot), 0.0)
        self.assertEqual(mb.densify_ha({**low, "target": {**low["target"], "basis": "population"}}, self.path, self.snapshot), 0.0)

    def test_malformed_target_is_rejected(self):
        result = city_plan.validate({**json.loads((Path(__file__).resolve().parents[2] / "docs/examples/city-plan.sample.json")
                                                  .read_text(encoding="utf-8")), "target": {"basis": "capacity"}}, self.snapshot)
        self.assertTrue(any("target" in e["message"] for e in result["errors"]))


class MajorItemTests(unittest.TestCase):
    brief, save = BriefTests.brief, BriefTests.save

    def setUp(self) -> None:
        BriefTests.setUp(self)
        # 本图有航空连接，默认就要机场
        self.snapshot = terrain_snapshot(outside_connections={"items": [{"types": ["Air"]}]})

    def airport(self) -> dict:
        return plan(zones=[], facilities=[{"id": "F1", "phase": 2, "service": "airport", "prefab": "Airport01",
                                           "place": "free", "x": 0, "z": 0, "rotation": 0}])

    def holds(self, data: dict, approval: dict | None = None) -> dict:
        return cs.active_holds(data, self.path, 2, approval or {})

    def test_unanswered_major_item_is_listed_and_held_until_the_mayor_answers(self):
        data = self.airport()
        self.assertEqual(self.holds(data), {})  # 没有意向书的方案不受影响
        brief = self.brief()
        self.save(brief)
        self.assertEqual(list(self.holds(data)), ["F1"])
        self.assertTrue(any("机场港口位置" in line and "F1" in line for line in cs.pending(data, self.path)))
        self.assertEqual(cs.check(data, [2], self.path)["mayor_problems"], [])  # 扣住就可以登记，其余照做
        for choice, held in (("B", []), ("D", ["F1"]), ("A", ["F1"])):
            mb.answer(brief, "机场的事这样定", DAY, {"hub_site": choice})
            self.save(brief)
            self.assertEqual(list(self.holds(data)), held, choice)

    def test_answer_after_registration_releases_the_recorded_hold(self):
        data = self.airport()
        brief = self.brief()
        self.save(brief)
        record = {"phases": [2], "mayor_hold": cs.registered_holds(data, self.path)}
        approval = {"phases": [2], "approved_phases": {"2": "x"}, "records": [record]}
        (self.folder / "p.approval.json").write_text(json.dumps(approval, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(list(self.holds(data, approval)), ["F1"])
        mb.answer(brief, "按方案的位置建", DAY, {"hub_site": "B"})
        self.save(brief)
        self.assertEqual(self.holds(data, approval), {})

    def test_zone_over_rich_land_is_found_from_the_snapshot(self):
        values = [100.0 if col >= 20 else 0.0 for _ in range(RES) for col in range(RES)]
        snapshot = terrain_snapshot(resource_maps={"fertility": {"resolution": RES, "worldMin": LOW, "cellSize": CELL,
                                                                 "values": values}})
        self.save(self.brief())
        data = plan(zones=[{"id": "Z", "phase": 1, "zone": "EU Residential Low", "density": "low", "rect": [100, 0, 300, 200]}])
        held = cs.registered_holds(data, self.path, snapshot)
        self.assertEqual(list(held), ["Z"])
        self.assertIn("占不可恢复资源", held["Z"])

    def test_two_topics_on_one_item_both_have_to_be_released(self):
        values = [100.0] * (RES * RES)
        layer = {"resolution": RES, "worldMin": LOW, "cellSize": CELL, "values": values}
        snapshot = terrain_snapshot(resource_maps={"fertility": layer, "oil": layer},
                                    resources={"resource": "ore", **layer})
        brief = self.brief(housing="B")
        self.save(brief)
        data = plan()
        record = {"phases": [1], "mayor_hold": cs.registered_holds(data, self.path, snapshot)}
        approval = {"phases": [1], "approved_phases": {"1": "x"}, "records": [record]}
        (self.folder / "p.approval.json").write_text(json.dumps(approval, ensure_ascii=False), encoding="utf-8")
        for picks, held in (({"housing": "A"}, ["Z"]), ({"resource_use": "C"}, ["Z"]), ({"resource_use": "B"}, [])):
            mb.answer(brief, "这件事这样定", DAY, picks)
            self.save(brief)
            self.assertEqual(list(cs.active_holds(data, self.path, 1, approval)), held, picks)

    def test_facility_type_the_mayor_did_not_pick_is_held(self):
        data = self.airport()
        brief = self.brief(hubs="B", hub_site="B")
        self.save(brief)
        record = {"phases": [2], "mayor_hold": cs.registered_holds(data, self.path)}
        approval = {"phases": [2], "approved_phases": {"2": "x"}, "records": [record]}
        (self.folder / "p.approval.json").write_text(json.dumps(approval, ensure_ascii=False), encoding="utf-8")
        self.assertIn("市长没要这个设施", self.holds(data, approval)["F1"])
        mb.answer(brief, "机场还是要的", DAY, {"hubs": "A,B"})
        self.save(brief)
        self.assertEqual(self.holds(data, approval), {})

    def test_groundwater_pump_builds_but_polluting_projects_over_groundwater_wait(self):
        lot = {"building": {"lotMeters": {"width": 32, "depth": 32}}}
        place = lambda ident, service, prefab: {"id": ident, "phase": 2, "service": service, "prefab": prefab,
                                                "place": "free", "x": 0, "z": 0, "rotation": 0}
        data = plan(zones=[{"id": "I", "phase": 2, "zone": "Industrial Manufacturing", "density": "low",
                            "rect": [0, 0, 200, 200]},
                           {"id": "O", "phase": 2, "zone": "Office Low", "density": "low", "rect": [0, 0, 200, 200]}],
                    prefabs={"Pump": {**lot, "service": {"waterCapacity": 100}}, "CoalPowerPlant01": lot, "Landfill01": lot},
                    facilities=[place("W", "water", "Pump"), place("C", "electricity", "CoalPowerPlant01"),
                                place("L", "garbage", "Landfill01")])
        layer = {"textureSize": RES, "worldMin": LOW, "cellSize": CELL, "values": [1.0] * (RES * RES)}
        wet = terrain_snapshot(gridmaps={"groundWater": layer})
        self.save(self.brief())
        held = cs.registered_holds(data, self.path, wet)
        self.assertEqual(sorted(held), ["C", "I", "L"])
        self.assertIn("占不可恢复资源", held["C"])
        dry = terrain_snapshot(gridmaps={"groundWater": {**layer, "values": [0.0] * (RES * RES)}})
        self.assertEqual(cs.registered_holds(data, self.path, dry), {})
        self.assertEqual(self.holds(data), {})  # 没有地下水数据：不扣，清单里写没查
        self.assertTrue(any("地下水：没查" in line for line in cs.pending(data, self.path)))

    def test_default_answers_only_remind_and_explicit_refusals_hold(self):
        data = plan(facilities=[{"id": ident, "phase": 2, "service": service, "prefab": prefab, "place": "free",
                                 "x": 0, "z": 0, "rotation": 0}
                                for ident, service, prefab in (("R", "cargo_rail", "CargoTrainTerminal01"),
                                                               ("C", "electricity", "CoalPowerPlant01"),
                                                               ("U", "education", "University01"))])
        brief = self.brief()  # 本图没有铁路接口，货运站默认没选
        self.save(brief)
        self.assertEqual(self.holds(data), {})  # 高楼分区、燃煤、大学、没选的货运站都不因默认扣住
        self.assertTrue(any("默认没选" in line and "R" in line for line in cs.pending(data, self.path)))
        mb.answer(brief, "煤电大学货运站都不要，高楼先看图", DAY,
                  {"hubs": "A", "dirty": "C", "services": "A,D", "housing": "B"})
        self.save(brief)
        self.assertEqual(sorted(self.holds(data)), ["C", "R", "U", "Z"])
        mb.answer(brief, "都可以建", DAY, {"hubs": "A,D", "dirty": "A", "services": "A", "housing": "A"})
        self.save(brief)
        self.assertEqual(self.holds(data), {})

    def test_no_towers_holds_high_zones_and_sizes_the_city_without_them(self):
        brief = self.brief(housing="D")
        self.save(brief)
        data = plan()
        self.assertEqual(mb.choices(brief)["residential"], "low_mid")
        self.assertIn("市长不要高楼", self.holds_phase_one(data)["Z"])
        towers = self.brief()
        towers["answers"]["skyline"] = {"status": "答复", "choice": ["A"], "quote": "看图", "date": DAY}  # 旧题，忽略
        self.save(towers)
        self.assertEqual(mb.check(towers), [])
        self.assertEqual(self.holds_phase_one(data), {})
        self.assertLess(mb.target(brief, self.snapshot)["max_population"][1],
                        mb.target(towers, self.snapshot)["max_population"][1])

    def holds_phase_one(self, data: dict) -> dict:
        return cs.active_holds(data, self.path, 1, {})

    def test_city_already_building_without_target_is_not_held_by_a_new_brief(self):
        data = self.airport()
        (self.folder / "p.approval.json").write_text(json.dumps(
            {"save_id": "s1", "synthetic": True, "phases": [1], "approved_phases": {"1": "x"}}), encoding="utf-8")
        brief = self.brief()
        self.save(brief)
        self.assertEqual(self.holds(data), {})
        self.assertEqual(cs.pending(data, self.path), [])
        self.assertEqual(list(self.holds({**data, "target": mb.target(brief, self.snapshot)})), ["F1"])

    def test_registration_cannot_skip_the_resource_check(self):
        brief = self.brief()
        self.save(brief)
        data = plan()
        self.assertTrue(mb.unchecked_resources(data, self.path, None))
        self.assertTrue(mb.unchecked_resources(data, self.path, self.snapshot))  # 快照缺资源图层
        self.assertTrue(any("没查" in line for line in cs.pending(data, self.path)))
        real = {**data, "synthetic": False, "schema_version": 1}
        brief = mb.new({**self.snapshot, "synthetic": False}, "p", self.folder / "none.json")
        mb.answer(brief, "都按默认", DAY)
        self.save(brief)
        real["target"] = mb.target(brief, self.snapshot)
        self.path.write_text(json.dumps(real, ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = city_plan.main(["approve", "--plan", str(self.path), "--phases", "1", "--approved-by", "市长",
                                   "--evidence", "开工吧"])
        self.assertNotEqual(code, 0)
        self.assertIn("BRIEF_RESOURCE_UNCHECKED", out.getvalue())


class ReviewTests(unittest.TestCase):
    setUp = BriefTests.setUp
    brief, save, gap = BriefTests.brief, BriefTests.save, BriefTests.gap

    def test_target_never_rewrites_an_approved_plan_and_is_stable(self):
        brief = self.brief()
        self.save(brief)
        self.path.write_text(json.dumps(plan(), ensure_ascii=False), encoding="utf-8")
        (self.folder / "snap.json").write_text(json.dumps(self.snapshot), encoding="utf-8")
        argv = ["target", "--brief", str(self.folder / "p.brief.json"), "--snapshot", str(self.folder / "snap.json"),
                "--into", str(self.path)]
        digests = []
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(mb.main(argv), 0)
            digests.append(city_plan.plan_sha256(json.loads(self.path.read_text(encoding="utf-8"))))
        self.assertEqual(digests[0], digests[1])
        (self.folder / "p.approval.json").write_text(
            json.dumps({"save_id": "s1", "synthetic": True, "phases": [1], "plan_sha256": digests[0]}), encoding="utf-8")
        before = self.path.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(mb.main(argv), 2)
        self.assertIn("OUT_IS_APPROVED", out.getvalue())
        self.assertEqual(self.path.read_bytes(), before)

    def test_target_must_still_match_the_brief(self):
        brief = self.brief()
        self.save(brief)
        data = plan(target=mb.target(brief, self.snapshot))
        self.assertEqual(self.gap(data), [])
        self.assertEqual(self.gap({**data, "target": {**data["target"], "mayor": "原话「随便」"}}),
                         [("errors", "BRIEF_MISSING")])
        for picks, population in (({"scale": "B"}, 20000), ({"scale": "A", "housing": "D"}, None)):
            mb.answer(brief, "目标改一下", DAY, picks, population=population)
            self.save(brief)
            self.assertEqual(self.gap(data), [("errors", "BRIEF_MISSING")], picks)
            data = plan(target=mb.target(brief, self.snapshot))
            self.assertNotIn(("errors", "BRIEF_MISSING"), self.gap(data))

    def test_drill_approval_does_not_count_for_a_real_city(self):
        (self.folder / "drill.approval.json").write_text(
            json.dumps({"save_id": "s1", "synthetic": False, "phases": [1]}), encoding="utf-8")
        self.assertEqual(self.gap(plan()), [("errors", "BRIEF_MISSING")])

    def test_capacity_says_what_it_could_not_do(self):
        self.assertEqual(cap.compute(terrain_snapshot())["warnings"], [])
        terraces = terrain_snapshot()
        terraces["terrain"]["heights"] = [col * CELL * 0.09 for _ in range(RES) for col in range(RES)]
        self.assertIn("配不平", "".join(cap.compute(terraces)["warnings"]))
        islet = terrain_snapshot(outside_connections={"items": [{"types": ["Air", "Ship", "Train"]}]})
        islet["terrain"]["waterDepths"] = [0.0 if row < 6 else 5.0 for row in range(RES) for _ in range(RES)]
        result = cap.compute(islet)
        self.assertIn("放不下", "".join(result["warnings"]))
        self.assertFalse(result["land"]["facilities_reserved"]["airport"])

    def test_empty_map_tells_the_mayor_the_range_is_borrowed(self):
        ok = lambda data: {"ok": True, "data": data}
        empty = terrain_snapshot(city_facts={"schemaVersion": 1, "sections": {
            "landUse": ok({"zones": []}), "population": ok({"population": 0}),
            "housing": ok({"byDensity": {}, "total": {"households": 0}})}})
        lines = mb.text(mb.new(empty, "p", self.folder / "none.json")).splitlines()
        at = next(n for n, line in enumerate(lines) if line.startswith("1. "))
        self.assertIn("本城还没有实测，数是外推的", lines[at])
        self.assertEqual(lines[at].count("实测"), 1)
        self.assertTrue(lines[at + 1].startswith("   A "))

    def test_industrial_reading_that_includes_extractors_is_widened(self):
        ok = lambda data: {"ok": True, "data": data}
        mined = terrain_snapshot(city_facts={"schemaVersion": 1, "sections": {
            "landUse": ok({"zones": [{"zone": "Industrial Manufacturing", "areaType": "Industrial", "density": "Low",
                                      "occupiedCells": 6400}]}),
            "workplaces": ok({"bySector": {"industrial": {"workplaces": 12288}}})}})  # 41 ha，300 岗/ha
        low, mid, high = cap.densities(mined)["jobs_industrial"]["value"]
        self.assertAlmostEqual(high, 300.0)
        self.assertEqual(low, city_plan.JOBS_PER_HA[("industrial", "low")][0])
        self.assertLess(mid, 250.0)

    def test_kept_landscape_overlap_and_priority_order_are_shown(self):
        brief = self.brief(role="C,B")
        brief["keep"] = [{"kind": "landscape", "rect": [0, 0, 400, 400]}]
        self.save(brief)
        result = city_plan.validate(plan(target=mb.target(brief, self.snapshot)), self.snapshot, plan_path=self.path)
        self.assertEqual([w["ids"] for w in result["warnings"] if w["code"] == "KEEP_OVERLAP"], [["Z"]])
        self.assertTrue(any("旅游、工业港口" in line for line in mb.listing(brief)))


if __name__ == "__main__":
    unittest.main()
