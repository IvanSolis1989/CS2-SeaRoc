"""放地前的道路回读及清单两条入口的离线回归。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan  # noqa: E402
import plan_executor as pe  # noqa: E402
from test_city_plan import _old_road, rework_plan, sample, seg, snapshot, work  # noqa: E402
from test_zone_release import ZoneCase  # noqa: E402


class RoadReadbackTests(unittest.TestCase):
    def setUp(self):
        self.points = [(-600, 0), (-600, 200), (-400, 200), (-400, 400)]
        self.plan = rework_plan(
            nodes=[{"id": f"N{i}", "x": x, "z": z} for i, (x, z) in enumerate(self.points)],
            links=[{"id": f"L{i}", "phase": 1 if i < 3 else 2, "net": "road", "prefab": "Small Road",
                    "from": f"N{i-1}", "to": f"N{i}"} for i in range(1, 4)],
        )
        self.shot = snapshot()
        self.graph = self.shot["road_graph"]
        self.roads = self.graph["roads"]
        self.roads.extend(_old_road(i + 2, "Small Road", a, b, (i + 2, i + 3))
                          for i, (a, b) in enumerate(zip(self.points, self.points[1:])))

    def check(self, *phases, **options):
        return pe.check_zoning_roads(self.plan, self.shot, phases, **options)

    def test_complete_roads_and_missing_only_in_an_unselected_later_phase(self):
        self.assertEqual(self.check(1, 2), {})
        self.roads.pop()
        self.assertEqual(self.check(1), {})
        self.assertEqual(self.check(2)[2].code, "ROAD_PHASE_INCOMPLETE")
        self.assertIn("L3#1", self.check(2)[2].reason)

    def test_a_missing_road_is_reported_for_its_phase_and_dependent_later_phases(self):
        self.roads.pop(2)
        blocked = self.check(1, 2)
        self.assertEqual({no: h.code for no, h in blocked.items()}, {1: "ROAD_PHASE_INCOMPLETE", 2: "EARLIER_PHASE_INCOMPLETE"})
        self.assertTrue(all("L2#1" in h.reason for h in blocked.values()), blocked)

    def test_parallel_xy_readback_at_the_wrong_level_does_not_count(self):
        for end in ("start", "end"):
            self.roads[2][end]["y"] += 20
        self.assertIn("L2#1", self.check(1)[1].reason)

    def test_reversed_oneway_does_not_count(self):
        name = "Small Road Oneway"
        self.plan["prefabs"][name] = self.plan["prefabs"]["Small Road"]
        self.plan["links"][1]["prefab"] = self.roads[2]["prefab"] = name
        self.assertEqual(self.check(1), {})
        self.roads[2]["start"], self.roads[2]["end"] = self.roads[2]["end"], self.roads[2]["start"]
        self.roads[2]["startNode"], self.roads[2]["endNode"] = self.roads[2]["endNode"], self.roads[2]["startNode"]
        self.assertIn("L2#1", self.check(1)[1].reason)

    def test_touching_coordinates_cannot_substitute_for_a_shared_road_node(self):
        self.roads[2]["startNode"] = 99
        self.assertEqual(self.check(1)[1].code, "ROAD_PHASE_INCOMPLETE")

    def test_splitting_a_road_preserves_readback_only_when_the_segments_join(self):
        mid = (-500, 200)
        a, b = self.points[1:3]
        self.roads[2:3] = [_old_road(8, "Small Road", a, mid, (3, 8)), _old_road(9, "Small Road", mid, b, (8, 4))]
        self.assertEqual(self.check(1), {})
        self.roads[3]["startNode"] = 99
        self.assertIn("L2#1", self.check(1)[1].reason)

    def test_clipped_road_graph_cannot_be_used_to_confirm_the_skeleton(self):
        self.graph["roadsMatched"] = len(self.roads) + 1
        self.assertEqual(self.check(1)[1].code, "ROAD_READBACK_INCOMPLETE")

    def test_only_approved_and_completed_replacement_counts(self):
        change = work("RW1", "replace", seg("Small Road", *self.points[1:3], y=[100, 100]), phase=2, prefab="Medium Road")
        self.plan["roadworks"] = [change]
        approved = city_plan.approve(self.plan, [1, 2], "市长", "批准换型")
        self.assertIn("RW1", self.check(2, approval=approved)[2].reason)
        self.roads[2]["prefab"] = "Medium Road"
        self.assertIn("L2#1", self.check(1)[1].reason)
        self.assertEqual(self.check(1, 2, approval=approved), {})

    def test_absent_road_needs_both_approval_and_same_timeline_demolition_evidence(self):
        segment = seg("Small Road", *self.points[1:3], y=[100, 100])
        change = work("RW1", "demolish", segment, phase=2)
        self.plan["roadworks"] = [change]
        approval = city_plan.approve(self.plan, [1, 2], "市长", "批准拆这段")
        vanished = self.roads.pop(2)
        self.shot["revision"] = 2
        self.shot["state"]["simulation"] = {"frameIndex": 100}

        with tempfile.TemporaryDirectory() as folder:
            order_folder = Path(folder)
            options = {"approval": approval, "order_folder": order_folder}
            self.assertIn("L2#1", self.check(1, **options)[1].reason)
            step = {"op_id": "RW1", "route": "/build/demolish", "expect": city_plan.roadwork_expect(change, segment),
                    "state": "ok", "result": {}}
            order = {"wo_id": "plan-a-p2", "phase": 2, "save_id": self.shot["save_id"], "synthetic": self.shot["synthetic"], "steps": [step]}
            out = order_folder / "plan-a-p2.json"
            out.write_text(json.dumps(order), encoding="utf-8")
            self.assertIn("L2#1", self.check(1, **options)[1].reason)
            step["result"] = {"sent_revision": 1, "sent_frame": 101, "response": {"status": 200, "body": {"demolished": True}}}
            out.write_text(json.dumps(order), encoding="utf-8")
            self.assertIn("L2#1", self.check(1, **options)[1].reason)
            step["result"]["sent_frame"] = 90
            out.write_text(json.dumps(order), encoding="utf-8")
            self.assertEqual(self.check(1, **options), {})
            self.assertIn("L2#1", self.check(1, **options, revision_floor=2)[1].reason)
            step["result"].pop("response")
            step.update(state="pending", was_built=True)
            order["removed"] = [{"op": "RW1", "prefab": "Small Road", "kind": "road", "at": [-500, 200], "entity": vanished["road"]}]
            out.write_text(json.dumps(order), encoding="utf-8")
            self.assertEqual(self.check(1, **options), {})
            order["save_id"] = "另一个存档"
            out.write_text(json.dumps(order), encoding="utf-8")
            self.assertIn("L2#1", self.check(1, **options)[1].reason)

    def test_control_point_height_confirms_a_real_ground_road_over_a_grade(self):
        self.plan["nodes"][1]["z"] = 400
        self.plan["links"] = self.plan["links"][:1]
        self.shot = snapshot(lambda x, z: 100 + max(0, 4 * 8 * (z / 400) * (1 - z / 400)))
        road = _old_road(2, "Small Road", (-600, 0), (-600, 400), (2, 3),
                         controls=[-600, 100 + 8 * 4 / 3, 400 / 3, -600, 100 + 8 * 4 / 3, 800 / 3])
        self.shot["road_graph"]["roads"].append(road)
        self.assertEqual(self.check(1), {})


class ZoneRoadEntryTests(ZoneCase):
    def erase(self, op_id, phase=1):
        plan = city_plan.load_plan(self.plan_path)
        step = next(s for s in pe._plan_steps(plan, phase) if s["op_id"] == op_id)
        a, _, b = pe._path(step)
        [road] = [r for r in self.city.nets if tuple((r[end]["x"], r[end]["z"]) for end in ("start", "end")) == (a, b)]
        self.city.nets.remove(road)
        self.raw.write_text(json.dumps(self.taken(1)), encoding="utf-8")

    def test_same_phase_missing_grid_frontage_blocks_both_entry_points(self):
        self.build_city(frames=1)
        self.zone_list(["A000"])
        self.erase("G1/x0/0#1")
        with contextlib.redirect_stderr(io.StringIO()):
            check = self.job().check(snapshot_path=self.raw)
        self.assertIn(("ROAD_PHASE_INCOMPLETE", ["A000"]), [(p["code"], p["ops"]) for p in check["problems"] if p["when"] == "现在"])
        result = self.release()
        self.assertEqual((result["code"], self.zoned()), ("NOTHING_TO_SEND", []), result)
        self.assertIn("ROAD_PHASE_INCOMPLETE", result["reason"])

    def test_a_later_phase_identifies_the_missing_earlier_link(self):
        self.build_city(frames=1)
        self.zone_list(["Z3"])
        self.erase("L2#1")
        with contextlib.redirect_stderr(io.StringIO()):
            check = self.job().check(snapshot_path=self.raw)
        [problem] = [p for p in check["problems"] if p["when"] == "现在" and p["code"] == "EARLIER_PHASE_INCOMPLETE"]
        self.assertEqual(problem["ops"], ["Z3"])
        self.assertIn("L2#1", problem["what"])

    def test_a_missing_later_road_does_not_hold_the_complete_earlier_phase(self):
        self.build_city(frames=1)
        self.zone_list(["A000", "Z3"])
        self.erase("L5#1", phase=2)
        with contextlib.redirect_stderr(io.StringIO()):
            check = self.job().check(snapshot_path=self.raw)
        [problem] = [p for p in check["problems"] if p["when"] == "现在" and p["code"] == "ROAD_PHASE_INCOMPLETE"]
        self.assertEqual(problem["ops"], ["Z3"])
        self.assertIn("L5#1", problem["what"])
        result = self.release()
        self.assertEqual((result["code"], self.states(), len(self.zoned())), ("LIST_PARTIAL", {"A000": "已划", "Z3": "挡住"}, 1), result)
        self.assertIn("ROAD_PHASE_INCOMPLETE", result["reason"])

    def test_endpoint_only_snapshot_requests_curve_evidence_without_sending(self):
        self.build_city(frames=1)
        self.zone_list(["A000"])
        taken = self.taken

        def endpoints_only(revision):
            shot = taken(revision)
            for road in shot["road_graph"]["roads"]:
                road.pop("controls", None)
            return shot

        self.taken = endpoints_only
        self.raw.write_text(json.dumps(self.taken(1)), encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            check = self.job().check()
        [issue] = [p for p in check["problems"] if p["when"] == "现在" and p["code"] == "ROAD_READBACK_INCOMPLETE"]
        self.assertEqual(issue["ops"], ["A000"])
        self.assertIn("曲线控制点", issue["what"])
        self.assertIn("L2#1", issue["what"])
        result = self.release()
        self.assertIn("ROAD_READBACK_INCOMPLETE", result["reason"])
        self.assertEqual(self.zoned(), [])

    def build_with_hub(self, phase):
        plan = sample()
        plan["facilities"].append({"id": "X1", "phase": phase, "service": "road", "place": "interchange",
                                   "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0})
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}
        self.build_city(frames=1, facilities=plan["facilities"], prefabs=plan["prefabs"])
        self.zone_list(["A000"])

    def test_pending_same_phase_interchange_blocks_check_and_run(self):
        self.build_with_hub(1)
        with contextlib.redirect_stderr(io.StringIO()):
            check = self.job().check()
        [issue] = [p for p in check["problems"] if p["when"] == "现在" and p["code"] == "ROAD_PHASE_INCOMPLETE"]
        self.assertIn("X1", issue["what"])
        self.assertEqual(issue["ops"], ["A000"])
        result = self.release()
        self.assertIn("ROAD_PHASE_INCOMPLETE", result["reason"])
        self.assertEqual(self.zoned(), [])

    def test_pending_unselected_later_interchange_does_not_block_current_phase(self):
        self.build_with_hub(2)
        result = self.release()
        self.assertEqual((result["code"], len(self.zoned())), ("LIST_DONE", 1), result)

    def test_completed_interchange_must_still_have_its_reported_road_ends(self):
        self.build_with_hub(1)
        order = self.order(1)
        hub = next(step for step in order["steps"] if step["op_id"] == "X1")
        body = self.city.post(hub["route"], hub["params"])  # 假桥实际生成路段并回报路端
        hub.update(state="ok", result={"sent_revision": 1, "sent_frame": self.city.frame, "response": {"status": 200, "body": body}})
        pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)
        plan = city_plan.load_plan(self.plan_path)
        checked = lambda: pe.check_zoning_roads(plan, self.taken(1), [1], order_folder=self.dir / "work-orders")
        self.assertEqual(checked(), {})
        self.city.nets.pop()
        self.assertIn("X1", checked()[1].reason)


if __name__ == "__main__":
    unittest.main()
