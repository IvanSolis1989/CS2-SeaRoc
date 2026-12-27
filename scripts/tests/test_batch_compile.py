"""一次编几期（compile --phases）和换方案沿用旧工单（refresh）的离线测试，沿用执行器的假桥。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_campaign  # noqa: E402
import city_plan  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_rework  # noqa: E402
import work_order_lock  # noqa: E402
import zone_release  # noqa: E402
from test_build_campaign import CampaignCase  # noqa: E402
from test_city_plan import _old_road, rework_plan, sample  # noqa: E402
from test_plan_executor import ExecutorCase  # noqa: E402
from test_rework import ReworkCase, SCHOOL, crossing, placed, removal, ring, with_prefabs  # noqa: E402


def zone(name: str, phase: int, x: float = 0, kind: str = "Commercial Low", density: str = "low") -> dict:
    return {"id": name, "phase": phase, "zone": kind, "density": density, "rect": [x, 0, x + 96, 48]}


class BatchCase(ExecutorCase):
    """第 1 期两条相接的路；其余分期由各用例加。"""

    def plan(self, last: int = 3, **changes) -> dict:
        plan = self.small_plan(**changes)
        plan["phases"] = [{"no": no, "name": f"第 {no} 期", "growth_window_hours": 0, "population_add_max": 500} for no in range(1, last + 1)]
        return plan

    @staticmethod
    def hall(plan: dict, phase: int, flags: str = "RequireRoad") -> dict:
        """门口没有路的停车楼。"""
        plan["prefabs"]["ParkingHall04"] = {"building": {"lotMeters": {"width": 24, "depth": 24}, "flags": flags}, "service": {}}
        plan["facilities"].append({"id": "PK", "phase": phase, "service": "parking", "prefab": "ParkingHall04", "place": "free",
                                   "x": 200, "z": 300, "rotation": 0})
        return plan

    def lay(self, *names: str) -> None:
        """这几条路已经在现场。"""
        plan = city_plan.load_plan(self.plan_path)
        for spec in plan["phases"]:
            for step in pe._plan_steps(plan, spec["no"]):
                if step["expect"]["kind"] == "net" and step["source"] in names:
                    self.city.build(step["route"], {k: str(v) for k, v in step["params"].items()})

    def batch(self, *phases: int, **options):
        return pe.compile_orders(self.plan_path, None, phases, self.city.snapshot(self.revision), **options)

    def refresh(self, *phases: int, **options) -> dict:
        return pe.refresh(self.plan_path, None, phases or None, options.pop("snapshot", None) or self.city.snapshot(self.revision), **options)

    def files(self) -> dict:
        return {file.name: json.loads(file.read_text(encoding="utf-8")) for file in (self.dir / "work-orders").glob("*.json")}

    def written(self) -> list[int]:
        return sorted(order["phase"] for order in self.files().values())


class OldErrorTests(BatchCase):
    """整城校验换成给定的错误：错误写成 {条目编号: 错误所在的期}，方案裁掉那个条目就没有。"""

    def judge(self, phases: tuple, errors: list[tuple], plan: dict) -> list:
        """errors: (代码, 期, 编号, 出现条件)；返回仍拦下的 (代码, 期)。"""
        asked = []

        def validate(part, snapshot, phase, reworked, done):
            have = {item["id"] for name in city_plan.PHASED for item in part.get(name) or []}
            asked.append(max((p["no"] for p in part["phases"]), default=0))
            return {"errors": [{"code": code, "phase": no, "ids": ids, "message": code} for code, no, ids, when in errors if when(have)],
                    "warnings": [], "stats": {}, "review_first": []}
        self.write_plan(plan, tuple(p["no"] for p in plan["phases"]))
        with patch.object(city_plan, "validate", validate):
            batch = pe._Batch(self.plan_path, None, phases, self.city.snapshot(self.revision))
            try:
                batch.check(phases)
            except pe.Halt as halt:
                return [(e["code"], e["phase"]) for e in halt.reason]
            finally:
                self.asked = asked
        return []

    def zones(self) -> dict:
        return self.plan(6, zones=[zone(f"Z{no}", no, 100 * no) for no in range(2, 7)])

    def test_an_old_error_between_skipped_phases_does_not_stop_the_batch(self):
        """选 2、4、6，错误在第 3 期：第 2 期比它早，照旧规则会被误拦。"""
        self.assertEqual(self.judge((2, 4, 6), [("BAD", 3, ["Z3"], lambda have: "Z3" in have)], self.zones()), [])

    def test_an_error_of_a_chosen_phase_stops_the_batch(self):
        self.assertEqual(self.judge((2, 4, 6), [("BAD", 4, ["Z4"], lambda have: "Z4" in have)], self.zones()), [("BAD", 4)])

    def test_an_old_looking_error_that_names_chosen_content_still_stops(self):
        """记在第 3 期，却牵涉第 2 期的条目；裁到第 4 期之前的方案里也有，仍要拦。"""
        self.assertEqual(self.judge((2, 4), [("BAD", 3, ["Z3", "Z2#1"], lambda have: "Z3" in have)], self.zones()), [("BAD", 3)])

    def test_an_error_brought_in_by_a_chosen_phase_is_not_old(self):
        """记在第 3 期，但要到第 4 期建了才有：裁到第 4 期之前没有它。"""
        self.assertEqual(self.judge((4, 6), [("BAD", 3, ["Z3"], lambda have: "Z4" in have)], self.zones()), [("BAD", 3)])

    def test_an_error_cured_by_a_later_road_stops_until_that_road_is_there(self):
        """第 2 期单独看有错，第 3 期接上路才好：路没修就拦，已经在现场就不算。另有一条旧错误，才会裁开看。"""
        plan = self.plan(4, zones=[zone("Z2", 2), zone("Z4", 4, 200)])
        plan["nodes"].append({"id": "N9", "x": 480, "z": 300})
        plan["links"].append({"id": "L3", "phase": 3, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N9"})
        old = ("OLD", 1, ["L1"], lambda have: "L1" in have)
        cured = ("ALONE", 2, ["Z2"], lambda have: "Z2" in have and "L3" not in have)
        self.assertEqual(self.judge((2, 4), [old, cured], plan), [("ALONE", 2)])
        self.lay("L1", "L2", "L3")
        self.assertEqual(self.judge((2, 4), [old, cured], plan), [])

    def test_a_missing_building_in_between_only_matters_while_this_phase_has_roads_to_build(self):
        """第 1 期单独看有错，第 2 期的楼才压住它：第 1 期的路没修完就拦；路都在现场了，只剩楼没建，和后一期共用一次。"""
        plan = self.hall(self.plan(4, zones=[zone("Z4", 4, 200)]), 2)
        old = ("OLD", None, ["旧"], lambda have: True)
        cured = ("ALONE", 1, ["L2"], lambda have: "L2" in have and "PK" not in have)
        self.assertEqual(self.judge((1, 4), [old, cured], plan), [("ALONE", 1)])
        self.lay("L1", "L2")
        self.assertEqual(self.judge((1, 4), [old, cured], plan), [])

    def test_the_same_input_is_validated_once(self):
        """第 2 到 6 期都只划区：整份（裁到第 6 期和它一样）和裁到第 2 期之前，各一次。"""
        self.judge((2, 3, 4, 5, 6), [("OLD", 1, ["L1"], lambda have: "L1" in have)], self.zones())
        self.assertEqual(self.asked, [6, 1])


class BatchCompileTests(BatchCase):
    def test_batch_writes_the_same_orders_as_one_by_one(self):
        plan = self.plan(4, zones=[zone("Z2", 2), zone("Z4", 4, 200)])
        plan["phases"][1]["growth_window_hours"] = 5
        plan["nodes"].append({"id": "N9", "x": 480, "z": 300})
        plan["links"].append({"id": "L3", "phase": 4, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N9"})
        self.write_plan(plan, (1, 2, 3, 4))
        self.lay("L1", "L2")
        self.city.frame = 5000
        for no in (1, 2, 4):
            self.compile(no)
        single = self.files()
        for name in single:
            (self.dir / "work-orders" / name).unlink()
        with patch.object(city_plan, "validate", wraps=city_plan.validate) as validate:
            self.assertEqual(self.batch(1, 2, 4).done, [1, 2, 4])
        self.assertEqual(validate.call_count, 1)
        bare = lambda files: {name: {k: v for k, v in order.items() if k != "compiled_at"} for name, order in files.items()}
        self.assertEqual(bare(self.files()), bare(single))
        self.assertTrue(self.order(4)["joints"]["meet"])

    def test_one_unapproved_phase_does_not_hold_up_the_rest(self):
        self.write_plan(self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)]), (1, 3))
        self.lay("L1", "L2")
        told = pe.told(self.batch(2, 3))
        self.assertEqual((told["ok"], told["compiled"], told["not_compiled"], self.written()), (False, [3], {2: "PHASE_NOT_APPROVED"}, [3]))
        first, second = told["list"]
        self.assertEqual((first["ready"], first["problems"][0]["who"], second["ready"]), ("不能开工", "市长定，主控登记", "可以开工"))
        self.assertIn("approve --plan", first["problems"][0]["next"])

    def test_an_unbuilt_earlier_road_is_still_refused_phase_by_phase(self):
        """第 1 期也在这一批里，但路还没修：后面的期照旧编不了，和逐期编一样。"""
        self.write_plan(self.plan(2, zones=[zone("Z2", 2)]), (1, 2))
        batch = self.batch(1, 2)
        self.assertEqual((batch.done, batch.halts[2].code), ([1], "EARLIER_PHASE_INCOMPLETE"))

    def test_a_plan_error_writes_nothing_and_names_the_phases_that_can_go(self):
        plan = self.hall(self.plan(3, zones=[zone("Z2", 2)]), 3)
        self.write_plan(plan, (1, 2, 3))
        self.lay("L1", "L2")
        told = pe.told(self.batch(2, 3))
        self.assertEqual((told["code"], told["compiled"], self.written()), ("PLAN_INVALID", [], []))
        good, bad = told["list"]
        self.assertEqual((good["problems"][0]["code"], bad["problems"][0]["code"]), ("BATCH_BLOCKED", "FACILITY_NO_ROAD"))
        self.assertIn("--phases 2 ", good["problems"][0]["next"])

    def test_each_phase_takes_up_what_the_earlier_ones_built_before_it_starts(self):
        """两座贴着的同名设施分在两期、一次编好：先建的落点偏了 14 m，后一期不能把它认成自己的。"""
        plan = self.plan(2)
        plan["prefabs"]["SewageOutlet01"] = {"building": {"lotMeters": {"width": 24, "depth": 32}}, "placement": {"offset": {"z": -4}},
                                             "service": {"sewageCapacity": 1}}
        plan["facilities"] = [{"id": f"S{i}", "phase": i, "service": "sewage", "prefab": "SewageOutlet01", "place": "shoreline", "rotation": 0,
                               "x": 100 + i * 24, "z": -500} for i in (1, 2)]
        self.write_plan(plan)
        self.city.drift = 14
        batch = self.batch(1, 2, campaign_from=1, campaign_to=2)
        self.assertEqual((batch.done, self.order(2)["neighbours"], self.order(2)["foundation"]), ([1, 2], [], None))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.buildings), 2)
        self.assertEqual(([s["op_id"] for s in self.order(2)["neighbours"]], self.order(2)["foundation"]["op_id"]), (["S1"], "L2#1"))

    def test_a_road_still_owed_by_an_earlier_phase_stops_the_later_one(self):
        self.write_plan(self.plan(2, zones=[zone("Z2", 2)]))
        self.batch(1, 2, campaign_from=1, campaign_to=2)
        self.lay("L1", "L2")
        self.edit_order(lambda order: order.update(outside_before=1, lines_before=[], restore=[
            {"op": "L1#1", "kind": "road", "prefab": "Medium Road", "at": [9000, 9000],
             "line": [[9000, 9000], [9100, 9000]], "at_grade": []}]))
        self.assertEqual(self.run_order(2)["code"], "RESTORE_PENDING")
        self.assertEqual([r["op"] for r in self.order(2)["restore"]], ["L1#1"])

    def owing(self) -> None:
        """第 1 期欠着一条路，连同当时的公交线路；这时一次编好第 2、3 期。"""
        self.write_plan(self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)]), (1, 2, 3))
        self.compile()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.owe(1, "L1#1", [["旧线", "bus", 3]])
        self.assertEqual(self.batch(2, 3).done, [2, 3])
        self.assertEqual((self.owed(3), self.order(3)["lines_before"]), (["L1#1"], [["旧线", "bus", 3]]))

    def owe(self, phase: int, op: str, lines: list, z: float = 0) -> None:
        """z 为 0 的这条路其实接得好好的，只差核对；别处的没有接回。"""
        order = self.order(phase)
        order.update(outside_before=0, lines_before=lines, restore=[*order.get("restore", []), {
            "op": op, "kind": "road", "prefab": "Large Road", "at": [-300, z], "line": [[-400, z], [-200, z]], "at_grade": [], "entity": op}])
        self.put(order)

    def put(self, order: dict) -> None:
        (self.dir / "work-orders" / f"{order['wo_id']}.json").write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")

    def clear(self, phase: int) -> None:
        """这一期核对通过，同 _require_restored 写下的样子。"""
        order = self.order(phase)
        order["restore"] = [{**record, "ok": True} for record in order["restore"]]
        del order["lines_before"]
        self.put(order)

    def owed(self, phase: int) -> list[str]:
        return [record["op"] for record in self.order(phase).get("restore", [])]

    def test_a_debt_cleared_by_the_earlier_phase_no_longer_stops_the_later_one(self):
        """第 1 期核清以后，市长撤了那条公交线：第 3 期照常开工，重编也不再带着它。"""
        self.owing()
        self.clear(1)
        waiting = self.order(3)  # 还没开工，也不拦放开游戏
        self.assertEqual(pe._restore_gaps(pe._Site(pe._Bridge("builder-ops", None, self.city), waiting), waiting), [])
        done = self.run_order(3)
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual((self.owed(3), "lines_before" in self.order(3), "outside_before" in self.order(3)), ([], False, False))
        self.compile(2)
        self.assertEqual((self.owed(2), "lines_before" in self.order(2)), ([], False))

    def test_only_the_cleared_debt_goes_and_what_this_phase_tore_down_stays(self):
        self.owing()
        self.owe(2, "本期拆的", [["旧线", "bus", 3]], z=900)
        job = object.__new__(pe._Run)
        job.__dict__.update(order=self.order(2), bridge=None, demolished=[], save=lambda: self.put(job.order), pending=[
            {"kind": "road", "prefab": "Large Road", "at": [-300, 900], "entity": "本期拆的"}])
        job.note_demolished()  # 动手拆的时候，带来的公交线路基数就算本期的了
        self.clear(1)
        self.assertEqual(self.run_order(2)["code"], "RESTORE_PENDING")
        self.assertEqual((self.owed(2), "lines_before" in self.order(2)), (["本期拆的"], True))
        self.assertEqual(self.run_order(3)["code"], "RESTORE_PENDING")  # 第 1 期的没了，第 2 期的带过来
        self.assertEqual(self.owed(3), ["本期拆的"])

    def test_a_broken_line_keeps_stopping_until_the_earlier_phase_is_checked(self):
        """路接好了、公交线还断着：条目已经记 ok，再跑几次、重编都照样停。"""
        self.owing()
        self.assertEqual([self.run_order(3)["code"] for _ in range(2)], ["RESTORE_PENDING"] * 2)
        self.next_revision(3)
        self.assertEqual(self.run_order(3)["code"], "RESTORE_PENDING")
        order = self.order(1)
        order["restore"][0]["ok"] = True  # 第 1 期自己也还停在公交线上，不算核清
        self.put(order)
        self.assertEqual(self.run_order(3)["code"], "RESTORE_PENDING")

    def test_zoning_only_phase_skips_the_joints_and_anything_else_does_not(self):
        plan = self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)])
        plan["junctions"] = [{"id": "J", "phase": 3, "at": [0, 0], "mode": "lights"}]
        self.write_plan(plan, (1, 2, 3))
        batch = pe._Batch(self.plan_path, None, (2, 3), self.city.snapshot(1))
        with patch.object(city_plan, "road_joints", return_value={"meet": [], "apart": []}) as joints:
            batch.make(2)
            self.assertEqual(joints.call_count, 0)
            batch.make(3)
        self.assertEqual(joints.call_count, 1)

    def test_command_line_takes_a_list_of_phases(self):
        self.write_plan(self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)]), (1, 2, 3))
        self.lay("L1", "L2")
        shot = self.dir / "s.json"
        shot.write_text(json.dumps(self.city.snapshot(1), ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = pe.main(["compile", "--plan", str(self.plan_path), "--phases", "2-3", "--snapshot", str(shot)])
        told = json.loads(out.getvalue())
        self.assertEqual((code, told["compiled"], told["summary"]), (0, [2, 3], "2 期：可以开工 2"))


class ListTests(BatchCase):
    """编单时就列出施工时才会撞上的事。"""

    def rows(self, *phases: int) -> dict[int, dict]:
        return {row["phase"]: row for row in pe.rows(self.batch(*phases))}

    def ferry(self) -> dict:
        plan = self.plan(2)
        plan["prefabs"]["FerryStop01"] = {"building": {"lotMeters": {"width": 24, "depth": 24}}, "service": {}}
        plan["facilities"] = [{"id": name, "phase": 2, "service": "ferry", "prefab": "FerryStop01", "place": "free", "x": x, "z": 40, "rotation": 180}
                              for name, x in (("FT", 60), ("ISLE", 360))]
        plan["transit"] = [{"id": "FERRY", "phase": 2, "type": "ferry", "name": "轮渡", "stops": ["FT", "ISLE"]}]
        return plan

    def test_piers_without_a_ruling_and_the_line_that_needs_them(self):
        """特拉普第 112 期：两座轮渡站停 TIA_REQUIRED，后面的轮渡线必然预演失败。"""
        self.write_plan(self.ferry())
        self.lay("L1", "L2")
        found = {p["code"]: p for p in self.rows(2)[2]["problems"]}
        self.assertEqual(found["TIA_REQUIRED"]["ids"], ["FT", "ISLE"])
        self.assertEqual(found["TIA_REQUIRED"]["who"], "aviation-maritime-agent")
        self.assertIn("还没登记", found["TIA_REQUIRED"]["what"])
        self.assertEqual(found["DEPENDS_ON_BLOCKED"]["ids"], ["FERRY"])
        self.assertIn("FT 建不了", found["DEPENDS_ON_BLOCKED"]["what"])

    def test_a_ruling_made_before_the_pier_moved_says_so(self):
        plan = self.ferry()
        rows = [{"facility": f["id"], "agent": "aviation-maritime-agent", "agent_id": "a", "result": "NOT_APPLICABLE", "basis": "没有车流",
                 "date": "2026-01-02T10:00:00", "facility_sha256": pe.consultation.facility_digest(plan, f)} for f in plan["facilities"]]
        plan["facilities"][0]["x"] = 90
        self.write_plan(plan)
        self.lay("L1", "L2")
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"tia": rows}), encoding="utf-8")
        with patch.object(pe.consultation.agent_runs, "read", return_value=("aviation-maritime-agent", [(json.dumps(
                {"file_path": "plans/plan-a.parts/aviation-maritime-agent.json", "content": "{}"}), "")])):
            found = {p["code"]: p for p in self.rows(2)[2]["problems"]}
        self.assertEqual(found["TIA_REQUIRED"]["ids"], ["FT"])
        self.assertIn("认定以后设施改过", found["TIA_REQUIRED"]["what"])

    def test_a_building_without_a_road_at_its_door(self):
        """特拉普第 104 期 PK-N1：正面 8.4 m 内没有路。必须接路的是方案错误，编不了；不是必须的列为要先看。"""
        for flags, ready in (("RequireRoad", "不能开工"), ("", "能开工，有步骤做不成")):
            with self.subTest(flags=flags):
                self.write_plan(self.hall(self.plan(2), 2, flags))
                self.city.nets.clear()
                self.lay("L1", "L2")
                row = self.rows(2)[2]
                [hit] = [p for p in row["problems"] if p["code"] == "FACILITY_NO_ROAD"]
                self.assertEqual((row["ready"], hit["ids"], hit["who"]), (ready, ["PK"], "active-parking-agent"))

    def test_a_road_changed_on_site_is_reported_before_it_is_laid_twice(self):
        self.write_plan(self.plan(1), (1,))
        self.lay("L1", "L2")
        self.city.nets[1]["prefab"] = "Medium Road"  # 治堵时换过路型
        row = self.rows(1)[1]
        [hit] = [p for p in row["problems"] if p["code"] == "ROAD_TYPE_CHANGED"]
        self.assertEqual((row["ready"], hit["ids"], hit["who"]), ("不能开工", ["L2"], "road-network-agent"))
        self.assertIn("Medium Road", hit["what"])

    def test_partial_unregistered_different_type_still_shows_in_the_list(self):
        plan = self.plan(1)
        self.write_plan(plan, (1,))
        self.lay("L1")
        shot = self.city.snapshot(self.revision)
        step = next(s for s in pe._plan_steps(plan, 1) if s["op_id"] == "L2#1")
        a, b = pe._path(step)[::2]
        end = tuple(start + 0.8 * (finish - start) for start, finish in zip(a, b))
        graph = shot["road_graph"]
        graph["roads"].append(_old_road(200, "Medium Road", a, end, (200, 201)))
        graph["roadsMatched"] += 1

        batch = pe.compile_orders(self.plan_path, None, [1], shot)
        [row] = pe.rows(batch)
        [hit] = [p for p in row["problems"] if p["code"] == "ROAD_OVERLAP_UNVERIFIED"]
        self.assertEqual(batch.done, [1])
        self.assertNotEqual(row["ready"], "不能开工")
        self.assertEqual((hit["ids"], hit["level"]), (["L2#1"], "warning"))
        self.assertIn("过半线位", hit["what"])

    def test_declared_road_type_is_accepted_by_both_compiler_and_list(self):
        plan = self.plan(1)
        plan["links"][1]["changed_to"] = ["Medium Road"]
        plan["prefabs"]["Medium Road"] = {"name": "Medium Road", "network": {"width": 24, "maxSlope": 0.2}}
        self.write_plan(plan, (1,))
        self.lay("L1", "L2")
        self.city.nets[1]["prefab"] = "Medium Road"

        batch = self.batch(1)
        [row] = pe.rows(batch)
        self.assertEqual(batch.done, [1])
        self.assertFalse(any(p["code"] == "ROAD_TYPE_CHANGED" for p in row["problems"]), row)

    def test_same_code_keeps_each_location_and_suppresses_the_duplicate_warning(self):
        plan = self.hall(self.plan(2), 2)
        plan["prefabs"]["ParkingHall05"] = {"building": {"lotMeters": {"width": 24, "depth": 24}}, "service": {}}
        for name, x in (("PK-OPTIONAL", 260), ("PK-ALSO-OPTIONAL", 320)):
            plan["facilities"].append({**plan["facilities"][0], "id": name, "prefab": "ParkingHall05", "x": x})
        self.write_plan(plan)
        self.lay("L1", "L2")
        validate = city_plan.validate

        def with_duplicate(*args, **kwargs):
            result = validate(*args, **kwargs)
            repeated = [{**row, "level": "warning", "text": "已列为错误的重复提示"}
                        for row in result["review_first"] if row["level"] == "error" and row["code"] == "FACILITY_NO_ROAD"]
            return {**result, "review_first": [*result["review_first"], *repeated]}

        with patch.object(city_plan, "validate", with_duplicate):
            row = self.rows(2)[2]
        self.assertEqual(row["ready"], "不能开工")
        problems = [p for p in row["problems"] if p["code"] == "FACILITY_NO_ROAD"]
        self.assertCountEqual([p["ids"] for p in problems], [["PK"], ["PK-OPTIONAL"], ["PK-ALSO-OPTIONAL"]])
        for problem in problems:
            self.assertIn(f"{problem['ids'][0]} 的正面", problem["what"])


class ReplacementListTests(ReworkCase):
    def test_a_later_removal_lists_its_unbuilt_replacement(self):
        self.city.buildings.pop()
        plan = self.plan(
            removals=[removal("building", SCHOOL, (-500, 300), service="education", phase=2)],
            facilities=[{"id": "F1", "phase": 1, "service": "education", "place": "free",
                         "prefab": SCHOOL, "x": -500, "z": 100, "rotation": 0}])
        self.write_plan(plan, (1, 2))
        pending = self.city.snapshot(self.revision)

        batch = pe.compile_orders(self.plan_path, None, [1, 2], pending)
        self.assertEqual(batch.done, [1, 2])
        first, later = pe.rows(batch)
        code = "REMOVAL_WAITS_REPLACEMENT"
        self.assertFalse(any(problem["code"] == code for problem in first["problems"]))
        [wait] = [problem for problem in later["problems"] if problem["code"] == code]
        self.assertEqual(wait["ids"], ["RM1", "F1"])
        self.assertIn("F1 建成并重采后才轮到拆", wait["what"])
        self.assertIn("第 1 期的替代设施并重采", wait["do"])
        self.assertEqual(later["ready"], "能开工，有步骤做不成")

        with self.assertRaises(pe.Halt) as halted:
            pe.compile_order(self.plan_path, None, 2, pending)
        self.assertIn("REMOVAL_LAST_ONE", {error["code"] for error in halted.exception.reason})
        self.city.buildings.append(placed(2, SCHOOL, -500, 100))
        built = pe.compile_orders(self.plan_path, None, [2], self.city.snapshot(self.revision + 1))
        self.assertEqual(built.done, [2])
        self.assertFalse(any(problem["code"] == code for problem in pe.rows(built)[0]["problems"]))


class ReleaseCompileTests(BatchCase):
    """按清单放地重编过期的工单：有错的期扣下，不连累同一批的其他期。"""

    def test_a_later_facility_error_does_not_hold_back_an_earlier_release_phase(self):
        plan = self.hall(self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)]), 3)
        self.write_plan(plan, (1, 2, 3))
        self.lay("L1", "L2")
        batch = self.batch(2, 3)
        self.assertEqual((batch.invalid.code, batch.done, self.written()), ("PLAN_INVALID", [], []))

        failed = zone_release.compile_phases(self.plan_path, None, [3, 2], self.city.snapshot(self.revision))
        self.assertEqual({no: code for no, (code, _) in failed.items()}, {3: "PLAN_INVALID"})
        self.assertEqual([(e["code"], e["phase"], e["ids"]) for e in failed[3][1]], [("FACILITY_NO_ROAD", 3, ["PK"])])
        self.assertEqual(self.written(), [2])

    def test_a_later_error_reported_against_an_earlier_phase_is_rechecked(self):
        # 模拟 exp7 的错误归属：第 3 期加入时才报错，校验却把错误记在第 2 期。
        # 清单重编时，第 2 期通过，第 3 期仍拦；所选分期是否含第 2 期都要成立。
        self.write_plan(self.plan(3, zones=[zone("Z2", 2), zone("Z3", 3, 200)]), (1, 2, 3))
        self.lay("L1", "L2")
        validate = city_plan.validate
        error = {"code": "PHASE_NOT_CONNECTED", "phase": 2, "ids": ["Z2"], "message": "第 3 期内容触发"}

        def with_later_error(plan, *args, **kwargs):
            result = validate(plan, *args, **kwargs)
            if any(z["id"] == "Z3" for z in plan.get("zones", [])):
                result = {**result, "errors": [*result["errors"], error]}
            return result

        with patch.object(city_plan, "validate", with_later_error):
            for phases in ([1, 2, 3], [1, 3]):
                with self.subTest(phases=phases):
                    batch = self.batch(*phases)
                    self.assertEqual((batch.invalid.reason, batch.done, self.written()), ([error], [], []))

                    failed = zone_release.compile_phases(self.plan_path, None, phases, self.city.snapshot(self.revision))
                    self.assertEqual(failed, {3: ("PLAN_INVALID", [error])})
                    self.assertEqual(self.written(), phases[:-1])
                    for name in self.files():
                        (self.dir / "work-orders" / name).unlink()

    def test_a_later_roundabout_error_attributed_to_an_earlier_phase_does_not_block_it(self):
        shot = crossing()
        shot["revision"], shot["run_id"] = self.revision, "snap-1"
        roads = shot["road_graph"]["roads"]
        roads.append(_old_road(60, "Small Road", (300, 0), (300, 200), (21, 70)))
        shot["road_graph"]["roadsMatched"] = len(roads)
        legs = plan_rework.suggest_legs(shot, (0, 0), 40, city_plan)
        plan = with_prefabs(rework_plan(
            nodes=[{"id": "A", "x": 300, "z": 0}, {"id": "B", "x": 300, "z": 200}],
            links=[{"id": "K1", "phase": 1, "net": "road", "prefab": "Small Road", "from": "A", "to": "B"}],
            roundabouts=[ring(phase=3, legs=legs)],
            phases=self.plan(4)["phases"]))
        self.write_plan(plan, (1, 2, 3, 4))

        for later, expected in ((3, "PLAN_INVALID"), (4, "EARLIER_PHASE_INCOMPLETE")):
            with self.subTest(later=later):
                phases = [1, 2, later]
                batch = pe.compile_orders(self.plan_path, None, phases, shot)
                self.assertEqual([(e["code"], e["phase"], e["ids"]) for e in batch.invalid.reason],
                                 [("PHASE_NOT_CONNECTED", 1, ["K1"])])
                failed = zone_release.compile_phases(self.plan_path, None, phases, shot)
                self.assertEqual({no: code for no, (code, _) in failed.items()}, {later: expected})
                self.assertEqual(self.written(), [1, 2])
                for order in (self.dir / "work-orders").glob("*.json"):
                    order.unlink()


class RefreshTests(BatchCase):
    """第 1 期两条路已在现场；第 2 期划区，第 3 期一条路。"""

    def setUp(self) -> None:
        super().setUp()
        self.city.frame = 5000
        self.now = self.plan(3, zones=[zone("Z2", 2), zone("Z2B", 2, 200)])
        self.now["nodes"].append({"id": "N9", "x": 480, "z": 300})
        self.now["links"].append({"id": "L3", "phase": 3, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N9"})
        self.write_plan(self.now, (1, 2, 3))
        self.lay("L1", "L2")
        self.assertEqual(self.batch(2, 3).done, [2, 3])
        self.shot = self.city.snapshot(1)
        self.before = self.files()

    def change(self, change=lambda plan: None, phases: tuple = (1, 2, 3)) -> None:
        change(self.now)
        self.now["title"] = self.now.get("title", "") + "新版"  # 内容没变也算换了一版
        self.write_plan(self.now, phases)

    def actions(self, *phases: int, **options) -> dict[int, str]:
        self.told = self.refresh(*phases, **{"snapshot": self.shot, **options})
        return {row["phase"]: row["action"] for row in self.told["list"]}

    def untouched(self) -> None:
        self.assertEqual(self.files(), self.before)

    def test_an_unchanged_phase_keeps_its_progress_and_only_changes_the_plan_it_names(self):
        self.assertEqual(self.run_order(3)["code"], "PHASE_DONE")  # 动过工也能沿用
        self.before = self.files()
        old = {name: order["plan_sha256"] for name, order in self.before.items()}
        self.change()
        self.assertEqual((self.actions(), self.told["ok"]), ({2: "沿用", 3: "沿用"}, True))
        for name, order in self.files().items():
            self.assertEqual((order["plan_sha256"], order["refreshed_from"]), (city_plan.plan_sha256(self.now), [old[name]]))
            self.assertIn("refreshed_at", order)
            same = lambda o: {k: v for k, v in o.items() if k not in ("plan_sha256", "refreshed_from", "refreshed_at")}
            self.assertEqual(same(order), same(self.before[name]))
        sent = len(self.city.formal())
        self.assertEqual(self.run_order(3)["code"], "PHASE_DONE")  # 开工核对照过，建过的不重发
        self.assertEqual(len(self.city.formal()), sent)

    def test_only_the_changed_phase_is_recompiled(self):
        self.change(lambda plan: plan["zones"][0].update(rect=[0, 0, 160, 48]))
        self.assertEqual(self.actions(), {2: "重编", 3: "沿用"})
        self.assertIn([0, 0, 160, 48], [s["expect"].get("rect") for s in self.order(2)["steps"]])
        self.assertNotIn("refreshed_from", self.order(2))

    def test_a_changed_phase_already_under_way_needs_a_new_revision(self):
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.before = self.files()
        self.change(lambda plan: plan["zones"][0].update(rect=[0, 0, 160, 48]))
        self.assertEqual((self.actions(2), self.told["ok"]), ({2: "须升版"}, False))
        self.untouched()
        self.assertIn("revision 加一", self.told["list"][0]["why"])
        self.assertIn("--phases 2 ", self.told["next"])

    def test_a_station_moved_by_another_phase_changes_the_line_that_stops_there(self):
        """特拉普第 102 期：本期条目一个字没改，线路停的别期车站挪了位置。"""
        plan = self.now
        plan["prefabs"]["Hall"] = {"building": {"lotMeters": {"width": 24, "depth": 24}}, "service": {}}
        plan["facilities"] = [{"id": name, "phase": 1, "service": "garbage", "prefab": "Hall", "place": "free", "x": x, "z": 40, "rotation": 180}
                              for name, x in (("A", 60), ("B", 360))]
        plan["transit"] = [{"id": "LINE", "phase": 3, "type": "bus", "name": "线", "stops": ["A", "B"]}]
        self.write_plan(plan, (1, 2, 3))
        self.assertEqual(self.batch(2, 3).done, [2, 3])
        digest = pe.consultation.phase_digest(plan, 3)
        self.change(lambda plan: plan["facilities"][1].update(x=400))
        self.assertEqual(digest, pe.consultation.phase_digest(self.now, 3))
        self.assertEqual(self.actions(), {2: "沿用", 3: "重编"})

    def test_an_earlier_road_that_now_meets_this_phase_is_recompiled(self):
        """第 1 期多了一条路从第 3 期的路上穿过：第 3 期的步骤没变，要核对的接合处变了。"""
        def cross(plan):
            plan["nodes"] += [{"id": "X1", "x": 380, "z": 150}, {"id": "X2", "x": 580, "z": 150}]
            plan["links"].append({"id": "L4", "phase": 1, "net": "road", "prefab": "Small Road", "from": "X1", "to": "X2", "elev": [10, 10]})
        self.change(cross)
        self.city.nets.clear()
        self.lay("L1", "L2", "L4")
        old = self.order(3)
        self.edit(3, snapshot_sha256=city_plan._snapshot_sha256(self.city.snapshot(1)))  # 只看接合处这一条
        self.assertEqual(self.actions(3, snapshot=self.city.snapshot(1)), {3: "重编"})
        self.assertIn("变了", self.told["list"][0]["why"])
        self.assertNotEqual(self.order(3)["joints"], old["joints"])

    def edit(self, phase: int, **fields) -> None:
        file = self.dir / "work-orders" / f"plan-a-p{phase}.json"
        order = {**json.loads(file.read_text(encoding="utf-8")), **fields}
        file.write_text(json.dumps({k: v for k, v in order.items() if v is not None}, ensure_ascii=False), encoding="utf-8")

    def test_another_snapshot_never_just_renames_the_order(self):
        self.city.frame += 100
        self.change()
        self.assertEqual(self.actions(snapshot=self.city.snapshot(1)), {2: "重编", 3: "重编"})
        self.assertEqual(self.order(2)["snapshot_frame"], self.city.frame)

    def test_another_program_or_an_order_without_fingerprints_is_recompiled(self):
        self.edit(2, tool_sha256="别的程序编的")
        self.edit(3, tool_sha256=None, snapshot_sha256=None, laid_sha256=None)
        self.change()
        self.assertEqual(self.actions(), {2: "重编", 3: "重编"})
        self.assertIn("程序", self.told["list"][0]["why"])
        self.assertIn("没记", self.told["list"][1]["why"])

    def test_a_phase_dropped_from_the_approval_is_left_alone(self):
        self.change(phases=(1, 3))
        self.assertEqual((self.actions(), self.told["ok"]), ({2: "停下", 3: "沿用"}, False))
        self.assertEqual(self.order(2), self.before["plan-a-p2.json"])
        self.assertIn("PHASE_NOT_APPROVED", self.told["list"][0]["why"])

    def test_a_held_lock_refuses_the_whole_refresh(self):
        self.change()
        work_order_lock.acquire(save_id="s", run_id="r", wo_id="plan-a-p2", synthetic=True, revision=1, lock_path=self.lock_path)
        with self.assertRaises(pe.Halt) as caught:
            self.actions()
        self.assertEqual(caught.exception.code, "LOCK_HELD")
        self.untouched()

    def test_an_invalid_new_plan_changes_nothing(self):
        self.change(lambda plan: self.hall(plan, 2))
        self.assertEqual((self.actions(), self.told["code"]), ({2: "停下", 3: "停下"}, "PLAN_INVALID"))
        self.untouched()

    def test_a_save_rolled_back_since_needs_a_new_revision(self):
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir()
        ledger.write_text(json.dumps({"cities": {work_order_lock.city_key("sample-plan-save", True): {"revision_floor": 2}},
                                      "slots": {}, "pending": None, "history": []}), encoding="utf-8")
        self.change()
        self.assertEqual(self.actions(), {2: "须升版", 3: "须升版"})
        self.untouched()

    def test_the_old_tia_receipt_does_not_come_along(self):
        self.now["zones"].append(zone("H", 2, 300, "Residential High", "high"))
        self.write_plan(self.now, (1, 2, 3))
        self.assertEqual(self.batch(2).done, [2])
        order = self.order(2)
        receipt = {"wo_id": order["wo_id"], "proposal_id": "plan-a", "plan_sha256": order["plan_sha256"], "admission": "ALLOW",
                   "identity": {key: order[key] for key in ("save_id", "run_id", "synthetic", "revision")},
                   "proposal_types": ["high_density_housing"], "housing": {"population": 5000, "blocks": 1, "population_increment": 500},
                   "junction_site": {"polygons": [[[300, 0], [396, 0], [396, 48], [300, 48]]]}}
        self.change()
        self.assertEqual(self.actions(2), {2: "沿用"})
        stopped = self.run_order(2, tia_receipt=receipt)
        self.assertEqual((stopped["code"], stopped["op_id"]), ("TIA_PLAN_MISMATCH", "H"))


class CampaignTests(CampaignCase):
    def test_all_phases_are_compiled_together_and_again_once_the_snapshot_is_old(self):
        """两期骨架共用开工核对；结算后一起编；第 1 期放地走过一个游戏日，第 2 期的工单照新快照再编一次。"""
        self.prepare()
        made, sent = [], {}
        real, post = pe.compile_orders, self.city.post

        def compiled(*args, **options):
            made.append(tuple(args[2]))
            return real(*args, **options)

        def seen(path: str, q: dict):
            if path == "/build/zone":
                sent.setdefault(self.city.frame, [self.order(no)["snapshot_frame"] for no in (1, 2)])
            return post(path, q)
        self.city.post = seen
        with patch.object(pe, "compile_orders", compiled), patch.object(city_plan, "validate", wraps=city_plan.validate) as validate:
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertEqual((made, validate.call_count), ([(1, 2), (1, 2), (2,)], 3))
        self.assertEqual({r[0] for r in self.refreshes}, {2})  # 重编不换版
        frame, taken = max(sent.items())
        self.assertGreater(taken[1], taken[0])
        self.assertTrue((self.dir / "campaign" / "plan-a" / "checklist.json").is_file())

    def stopped_in_zoning(self) -> dict:
        self.prepare()
        self.city.driving = 1525
        self.assertEqual(self.campaign()["code"], "RELEASE_WAIT")
        self.city.driving = 100
        return self.state()

    def test_a_new_plan_that_changes_nothing_here_goes_on_where_it_stopped(self):
        before = self.stopped_in_zoning()
        sent, stamps = len(self.built_requests()), [self.order(no)["compiled_at"] for no in (1, 2)]
        plan = {**sample(), "title": "只改了名字"}
        self.write_plan(plan)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.built_requests())), ("CAMPAIGN_DONE", sent), done)
        self.assertEqual(({r[0] for r in self.refreshes}, before["stage"]), ({2}, "zoning"))
        self.assertEqual(self.order(1)["compiled_at"], stamps[0])
        self.assertEqual(self.order(1)["plan_sha256"], city_plan.plan_sha256(plan))

    def test_a_new_plan_that_changes_work_already_begun_starts_over_from_the_skeleton(self):
        self.stopped_in_zoning()
        plan = sample()
        plan["zones"][0]["rect"][2] -= 8  # 第 1 期已经动过工
        self.write_plan(plan)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertGreater(max(r[0] for r in self.refreshes), 2)

    def new_road(self) -> dict:
        """第 2 期多一排路：停在划区时还没走到它。"""
        plan = sample()
        plan["grids"][1]["zs"] = [0, 160, 320, 480]
        self.write_plan(plan)
        return plan

    def light(self, allowed: bool) -> None:
        """开工前那份体检的红绿灯。"""
        summary = {**json.loads(self.summary_path.read_text(encoding="utf-8")), "build_allowed": allowed,
                   "build_blockers": [] if allowed else [{"code": "RED"}]}
        self.summary_path.write_text(json.dumps(summary), encoding="utf-8")

    def started_over(self) -> None:
        done = self.campaign()
        self.assertEqual((done["code"], sorted({r[0] for r in self.refreshes})), ("CAMPAIGN_DONE", [2, 3, 4]), done)  # 换版重采，建完再结算

    def test_a_red_light_after_a_new_plan_with_new_roads_stops_every_time(self):
        self.stopped_in_zoning()
        self.new_road()
        self.light(False)
        sent, frame = len(self.built_requests()), self.city.frame
        self.assertEqual([self.campaign()["code"] for _ in range(2)], ["AUDIT_BLOCKED"] * 2)
        self.assertEqual((len(self.built_requests()), self.city.frame), (sent, frame))
        self.light(True)
        self.started_over()

    def only_changed(self, change, by_hand: bool = False) -> None:
        """快照和路都没变，只有第 2 期还没走到的一处变了：红灯每次都停、什么也不做，转绿后换版重采。"""
        self.stopped_in_zoning()
        plan = sample()
        change(plan)
        self.write_plan(plan)
        self.light(False)
        if by_hand:
            told = pe.refresh(self.plan_path, None, None, json.loads(self.raw.read_text(encoding="utf-8")))
            self.assertEqual((told["kept"], told["recompiled"]), ([1], [2]))
        sent, frame = len(self.built_requests()), self.city.frame
        self.assertEqual([self.campaign()["code"] for _ in range(2)], ["AUDIT_BLOCKED"] * 2)
        self.assertEqual((len(self.built_requests()), self.city.frame), (sent, frame))
        self.light(True)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertIn(3, {r[0] for r in self.refreshes})

    @staticmethod
    def move_depot(plan: dict) -> None:
        next(f for f in plan["facilities"] if f["id"] == "F5")["t"] = 0.7

    def test_a_red_light_after_only_a_building_moved_stops_every_time(self):
        self.only_changed(self.move_depot)

    def test_a_refresh_by_hand_does_not_hide_a_moved_building(self):
        self.only_changed(self.move_depot, by_hand=True)

    def test_a_red_light_after_only_a_line_changed_stops_every_time(self):
        self.only_changed(lambda plan: plan["transit"][0].update(name="改了名的线"))

    def test_killed_between_refresh_and_saving_progress_still_starts_over(self):
        self.stopped_in_zoning()
        self.new_road()
        with patch.object(build_campaign.Campaign, "campaign_lock", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.campaign()
        self.started_over()

    def test_a_refresh_by_hand_does_not_hide_new_roads(self):
        self.stopped_in_zoning()
        plan = self.new_road()
        pe.refresh(self.plan_path, None, None, json.loads(self.raw.read_text(encoding="utf-8")))
        self.assertEqual({self.order(no)["plan_sha256"] for no in (1, 2)}, {city_plan.plan_sha256(plan)})
        self.started_over()

    def test_a_plan_changed_and_changed_back_goes_on_where_it_stopped(self):
        before = self.stopped_in_zoning()
        self.new_road()
        self.light(False)
        self.assertEqual(self.campaign()["code"], "AUDIT_BLOCKED")
        self.write_plan(sample())
        self.light(True)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertEqual(self.order(1)["plan_sha256"], before["plan_sha256"])

    def test_phases_compiled_hours_apart_are_each_compared_with_their_own_snapshot(self):
        """放地走过 12 小时又编过一次以后停下：只改标题全部沿用，只改第 3 期的分区就只重编它，都接着做。"""
        plan = sample()
        plan["phases"].append({"no": 3, "name": "第 3 期", "growth_window_hours": 0, "population_add_max": 500})
        plan["zones"].append(zone("Z9", 3, 500))
        self.prepare(plan, (1, 2, 3))
        walk = build_campaign.Campaign.walk

        def stop_at_three(job, phase, revision):
            if phase == 3:
                raise pe.Halt("RELEASE_WAIT", "停在第 3 期")
            return walk(job, phase, revision)
        with patch.object(build_campaign.Campaign, "walk", stop_at_three):
            self.assertEqual((self.campaign()["code"], self.state()["done"]), ("RELEASE_WAIT", [1, 2]))
            shots = {self.order(no)["snapshot_sha256"] for no in (1, 2, 3)}
            self.assertEqual((len(shots), {file.stem for file in (self.dir / "campaign" / "plan-a" / "snapshots").iterdir()}), (2, shots))
            plan["title"] = "只改了名字"
            self.write_plan(plan, (1, 2, 3))
            self.assertEqual(self.campaign()["code"], "RELEASE_WAIT")
        stamps = {no: self.order(no)["snapshot_frame"] for no in (1, 2)}
        plan["zones"][-1]["rect"][2] += 8
        self.write_plan(plan, (1, 2, 3))
        done = self.campaign()
        self.assertEqual((done["code"], {r[0] for r in self.refreshes}), ("CAMPAIGN_DONE", {2}), done)
        self.assertEqual({no: self.order(no)["snapshot_frame"] for no in (1, 2)}, stamps)
        self.assertEqual({s["state"] for s in self.order(3)["steps"]}, {"ok"})


if __name__ == "__main__":
    unittest.main()
