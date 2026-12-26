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

    @staticmethod
    def native(index, a, b, nodes, prefab="Small Road", height=100):
        controls = [((3 - t) * a[0] + t * b[0]) / 3 for t in (1, 2)]
        cross = [((3 - t) * a[1] + t * b[1]) / 3 for t in (1, 2)]
        return _old_road(index, prefab, a, b, nodes, controls=[controls[0], height, cross[0], controls[1], height, cross[1]],
                         start={"x": a[0], "y": height, "z": a[1]}, end={"x": b[0], "y": height, "z": b[1]})

    def checked(self, op, approval=True, phases=(1,), approved_phases=(1, 2), **options):
        self.graph["roadsMatched"] = len(self.roads)
        self.shot["state"]["simulation"] = {"frameIndex": 100}
        evidence = []
        approval = city_plan.approve(self.plan, list(approved_phases), "市长", "批准路线") if approval else None
        blocked = self.check(*phases, approval=approval, road_evidence=evidence, **options)
        return blocked, next(item for item in evidence if item["op_id"] == op)

    def merged_line(self, **kwargs):
        points = [(-600, 0), (-600, 70), (-600, 140), (-600, 300)]
        for node, (x, z) in zip(self.plan["nodes"], points):
            node.update(x=x, z=z)
        self.plan["links"][-1]["phase"] = 1
        self.roads[1:] = [self.native(7, points[0], points[-1], (2, 8), **kwargs)]
        return "L1#1"

    def shifted_start(self, joined=True):
        endpoint = (-600, 204)
        self.roads[1] = self.native(2, self.points[0], endpoint, (2, 3))
        self.roads[2] = self.native(3, endpoint, self.points[2], (3 if joined else 99, 4))
        return "L2#1"

    def test_current_full_curve_proves_a_coalesced_live_edge_inside_the_approved_corridor(self):
        op = self.merged_line()
        blocked, row = self.checked(op)
        self.assertEqual(blocked, {})
        self.assertEqual(row, {"phase": 1, "op_id": op, "status": "BUILT", "reason": "CONNECTED_CURRENT_PATH",
                               "road_refs": [{"index": 7, "version": 1}]})

    def test_readback_follows_one_current_path_across_resegmented_actual_edges(self):
        self.merged_line()
        self.roads[1:] = [self.native(7, (-600, 0), (-600, 100), (2, 7)),
                          self.native(8, (-600, 100), (-600, 300), (7, 8))]
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked, {})
        self.assertEqual(row["road_refs"], [{"index": 7, "version": 1}, {"index": 8, "version": 1}])
        self.roads[2]["startNode"] = 99
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "NO_VERIFIED_CONTINUOUS_PATH")

    def test_coalesced_current_edge_cannot_skip_an_approved_branch_connection(self):
        op = self.merged_line()
        self.plan["nodes"].append({"id": "BRANCH_END", "x": -470, "z": 70})
        self.plan["links"].append({"id": "branch", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N1", "to": "BRANCH_END"})
        self.roads.append(self.native(8, (-600, 70), (-470, 70), (71, 72)))
        blocked, row = self.checked(op)
        self.assertIn(op, blocked[1].reason)
        self.assertEqual(row["reason"], "JOINT_CHECK_FAILED")

    def test_coalesced_changed_prefab_requires_explicit_approved_registration(self):
        op = self.merged_line(prefab="Medium Road")
        self.assertEqual(self.checked(op)[1]["reason"], "NO_ELIGIBLE_CURRENT_ROAD")
        for link in self.plan["links"]:
            link["changed_to"] = ["Medium Road"]
        blocked, row = self.checked(op)
        self.assertEqual(blocked, {})
        self.assertEqual(row["road_refs"], [{"index": 7, "version": 1}])

    def test_coalesced_native_proof_requires_approval_capture_identity_and_curve(self):
        op = self.merged_line()
        self.assertEqual(self.checked(op, approval=False)[1]["reason"], "ORIGINAL_APPROVAL_UNVERIFIED")
        self.shot["coverage"] = {"start_frame": 100, "end_frame": 101}
        self.assertEqual(self.checked(op)[1]["reason"], "CAPTURE_IDENTITY_UNVERIFIED")
        self.shot["coverage"] = {"start_frame": 100, "end_frame": 100,
                                 "session_start": {"sessionGuid": "a", "loadGeneration": 1},
                                 "session_end": {"sessionGuid": "a", "loadGeneration": 2}}
        self.assertEqual(self.checked(op)[1]["reason"], "CAPTURE_IDENTITY_UNVERIFIED")
        self.shot.pop("coverage")
        self.roads[1].pop("controls")
        self.assertEqual(self.checked(op)[1]["reason"], "GEOMETRY_UNAVAILABLE")

    def test_reported_capture_changes_block_even_exact_already_recognized_roads(self):
        op = "L2#1"
        self.assertEqual(self.checked(op)[1]["reason"], "MATCHED")
        for coverage in (
                {"start_frame": 100, "end_frame": 101},
                {"session_start": {"sessionGuid": "s", "loadGeneration": 1},
                 "session_end": {"sessionGuid": "s", "loadGeneration": 2}},
                {"complete": False, "start_frame": 100, "end_frame": 100,
                 "problems": ["采集期间城市被改动（道路），请暂停施工后重采"]},
        ):
            with self.subTest(coverage=coverage):
                self.shot["coverage"] = coverage
                blocked, row = self.checked(op)
                self.assertEqual(blocked[1].code, "ROAD_READBACK_INCOMPLETE")
                self.assertEqual(row["reason"], "CAPTURE_IDENTITY_UNVERIFIED")

    def test_incomplete_claimed_session_fails_new_proof_while_unrelated_panel_issue_does_not(self):
        op = self.merged_line()
        self.shot["coverage"] = {"complete": False, "start_frame": 100, "end_frame": 100, "problems": ["缺一个非道路面板"],
                                 "session_start": {"sessionGuid": "s", "loadGeneration": 1},
                                 "session_end": {"sessionGuid": "s"}}
        blocked, row = self.checked(op)
        self.assertIn(op, blocked[1].reason)
        self.assertEqual(row["reason"], "CAPTURE_IDENTITY_UNVERIFIED")
        self.shot["coverage"]["session_end"]["loadGeneration"] = 1
        self.assertEqual(self.checked(op)[0], {})

    def fork(self, *, incoming=False, split=False):
        name = "Highway Oneway - 1 lane"
        self.plan["prefabs"][name] = self.plan["prefabs"]["Small Road"]
        self.plan["links"][1]["prefab"] = name
        a, b = self.points[1:3]
        middle = (-500, 200)
        self.roads[2:3] = ([self.native(3, a, middle, (3, 8), prefab=name), self.native(10, middle, b, (8, 4), prefab=name)]
                           if split else [self.native(3, a, b, (3, 4), prefab=name)])
        if incoming:
            branch = self.native(9, (b[0] - 35, b[1] + 5), b, (9, 4), prefab=name)
        elif split:
            branch = self.native(9, middle, (middle[0] + 35, middle[1] + 5), (8, 9), prefab=name)
        else:
            branch = self.native(9, a, (a[0] + 35, a[1] + 5), (3, 9), prefab=name)
        self.roads.append(branch)
        return branch

    def test_short_oneway_fork_is_not_a_second_path_for_its_whole_planned_road(self):
        self.fork()
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked, {})
        self.assertEqual((row["status"], row["reason"]), ("BUILT", "FORK_PATH_VERIFIED"))
        self.assertEqual(row["road_refs"], [{"index": 3, "version": 1}])

    def test_long_curved_fork_does_not_adopt_the_other_exit(self):
        branch = self.fork()
        a, b = self.points[1:3]
        tip = (b[0] - 15, b[1] + 18)
        branch.update(self.native(9, a, tip, (3, 9), prefab=branch["prefab"]))
        branch["controls"][2] = branch["controls"][5] = a[1]
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked, {})
        self.assertEqual(row["reason"], "FORK_PATH_VERIFIED")
        self.assertEqual(row["road_refs"], [{"index": 3, "version": 1}])

    def test_fork_readback_needs_a_current_approved_plan_and_the_planned_connection(self):
        self.fork()
        blocked, row = self.checked("L2#1", approval=False)
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["status"], "UNKNOWN")
        self.plan["links"][2]["phase"] = 1
        self.roads[3]["startNode"] = 99
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "JOINT_CHECK_FAILED")

    def test_oneway_merge_can_only_prove_the_real_inbound_road(self):
        self.fork(incoming=True)
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked, {})
        self.assertEqual(row["reason"], "FORK_PATH_VERIFIED")
        self.assertEqual(row["road_refs"], [{"index": 3, "version": 1}])

    def test_a_fork_cannot_displace_a_native_road_split_into_two_connected_edges(self):
        self.fork(split=True)
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked, {})
        self.assertEqual(row["reason"], "FORK_PATH_VERIFIED")
        self.assertEqual(row["road_refs"], [{"index": 3, "version": 1}, {"index": 10, "version": 1}])
        self.roads[3]["startNode"] = 99
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["status"], "UNKNOWN")

    def test_cannot_discard_a_fork_with_unreadable_curve_or_mismatched_level_at_its_shared_node(self):
        branch = self.fork()
        controls = branch.pop("controls")
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")
        branch["controls"] = controls
        branch["start"]["y"] += 2
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")

    def test_a_branch_with_an_unverified_end_inside_the_planned_snap_reach_remains_ambiguous(self):
        branch = self.fork()
        a, b = self.points[1:3]
        branch.update(self.native(9, a, (b[0], b[1] + 5), (3, 9), prefab=branch["prefab"]))
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")

    def test_full_length_alternative_at_the_same_nodes_or_disjoint_parallel_does_not_clear(self):
        branch = self.fork()
        a, b = self.points[1:3]
        for endpoints, nodes in (((a, b), (3, 4)), (((a[0], a[1] + 2), (b[0], b[1] + 2)), (90, 91))):
            with self.subTest(nodes=nodes):
                branch.update(self.native(9, *endpoints, nodes, prefab=branch["prefab"]))
                blocked, row = self.checked("L2#1")
                self.assertIn("L2#1", blocked[1].reason)
                self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")
                self.assertEqual({ref["index"] for ref in row["candidate_refs"]}, {3, 9})

    def test_two_overlapping_roads_in_one_current_component_do_not_pass_the_legacy_match(self):
        self.roads.append(self.native(8, *self.points[1:3], (3, 4)))
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")
        self.assertEqual(row["candidate_refs"], [{"index": 3, "version": 1}, {"index": 8, "version": 1}])

    def test_shallow_planned_curve_cannot_be_confirmed_using_only_a_readback_chord(self):
        self.plan["links"][1]["control"] = [-500, 204]
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked[1].code, "ROAD_READBACK_INCOMPLETE")
        self.assertEqual(row["reason"], "GEOMETRY_UNAVAILABLE")

    def test_endpoint_shift_cannot_borrow_an_unapproved_earlier_plan_join(self):
        op = self.shifted_start()
        self.plan["links"][1]["phase"] = 2
        self.assertEqual(self.checked(op, phases=(2,))[0], {})
        blocked, row = self.checked(op, phases=(2,), approved_phases=(2,))
        self.assertIn(op, blocked[2].reason)
        self.assertEqual(row["reason"], "UNVERIFIED_ENDPOINT_JOIN")

    def test_shift_needs_the_actual_shared_node_and_the_approved_join_line(self):
        op = self.shifted_start()
        blocked, row = self.checked(op)
        self.assertEqual(blocked, {})
        self.assertEqual(row["reason"], "ANCHORED_ENDPOINT_SHIFT")
        self.assertEqual(row["road_refs"], [{"index": 3, "version": 1}])
        self.shifted_start(joined=False)
        blocked, row = self.checked(op)
        self.assertIn(op, blocked[1].reason)
        self.assertEqual(row["reason"], "UNVERIFIED_ENDPOINT_JOIN")
        self.assertEqual(row["candidate_refs"], [{"index": 3, "version": 1}])
        self.assertEqual(row["road_refs"], [])

    def test_fallback_never_equates_an_offset_parallel_road_with_an_anchored_shift(self):
        a, b = self.points[1:3]
        self.roads[2] = self.native(3, (a[0], a[1] + 4), (b[0], b[1] + 4), (91, 92))
        blocked, row = self.checked("L2#1")
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertEqual(row["road_refs"], [])

    def test_two_collinear_current_paths_are_ambiguous(self):
        op = self.merged_line()
        self.roads.append(self.native(8, (-600, 0), (-600, 300), (32, 38)))
        blocked, row = self.checked(op)
        self.assertIn(op, blocked[1].reason)
        self.assertEqual(row["reason"], "AMBIGUOUS_CURRENT_PATH")
        self.assertEqual(row["candidate_refs"], [{"index": 7, "version": 1}, {"index": 8, "version": 1}])

    def test_coalesced_geometry_does_not_override_direction_building_ownership_or_layer(self):
        name = "Small Road Oneway"
        for problem in ("reverse", "building", "other level"):
            with self.subTest(problem=problem):
                op = self.merged_line(prefab=name if problem == "reverse" else "Small Road", height=120 if problem == "other level" else 100)
                if problem == "reverse":
                    self.plan["prefabs"][name] = self.plan["prefabs"]["Small Road"]
                    self.plan["links"][0]["prefab"] = name
                    self.roads[1] = self.native(7, (-600, 300), (-600, 0), (8, 2), prefab=name)
                else:
                    self.plan["links"][0]["prefab"] = "Small Road"
                    self.roads[1]["partOfBuilding"] = problem == "building"
                blocked, row = self.checked(op)
                self.assertIn(op, blocked[1].reason)
                self.assertEqual(row["status"], "UNKNOWN")
                self.assertEqual(row["road_refs"], [])

    def test_truncated_graph_reports_unknown_for_every_scanned_segment(self):
        self.graph["roadsMatched"] = len(self.roads) + 1
        evidence = []
        self.assertEqual(self.check(1, road_evidence=evidence)[1].code, "ROAD_READBACK_INCOMPLETE")
        self.assertEqual({row["op_id"] for row in evidence}, {"L1#1", "L2#1"})
        self.assertEqual({(row["status"], row["reason"]) for row in evidence}, {("UNKNOWN", "ROAD_GRAPH_INCOMPLETE")})

    def test_partial_scope_blocks_even_exact_current_matches(self):
        op = "L2#1"
        self.assertEqual(self.checked(op)[1]["reason"], "MATCHED")
        for coverage, legacy, area in (
                ({"scope": "full"}, None, {"x": -500, "z": 200, "radius": 400}),
                ({"scope": "area"}, None, None),
                (None, "sample", None),
                ({"scope": "full", "coverage_scope": "area"}, "full", None),
        ):
            with self.subTest(coverage=coverage, legacy=legacy, area=area):
                self.shot["coverage"] = coverage
                self.shot.pop("coverage_scope", None)
                if legacy is not None:
                    self.shot["coverage_scope"] = legacy
                self.graph["area"] = area
                blocked, row = self.checked(op)
                self.assertEqual(blocked[1].code, "ROAD_READBACK_INCOMPLETE")
                self.assertEqual((row["status"], row["reason"], row["road_refs"]), ("UNKNOWN", "ROAD_GRAPH_PARTIAL_SCOPE", []))

    def test_partial_road_graph_cannot_prove_a_coalesced_live_edge(self):
        op = self.merged_line()
        self.shot["coverage"] = {"scope": "full"}
        self.graph["area"] = None
        self.assertEqual(self.checked(op)[1]["reason"], "CONNECTED_CURRENT_PATH")
        self.graph["area"] = {"x": -600, "z": 150, "radius": 350}
        blocked, row = self.checked(op)
        self.assertEqual(blocked[1].code, "ROAD_READBACK_INCOMPLETE")
        self.assertEqual((row["status"], row["reason"], row["road_refs"]), ("UNKNOWN", "ROAD_GRAPH_PARTIAL_SCOPE", []))

    def test_malformed_row_stops_readback_without_using_a_partial_graph(self):
        self.roads[2]["start"] = [0, 1, 2]
        blocked, row = self.checked("L2#1")
        self.assertEqual(blocked[1].code, "ROAD_READBACK_INCOMPLETE")
        self.assertEqual(row["reason"], "ROAD_FIELDS_UNAVAILABLE")

    def test_old_road_result_cannot_reuse_a_missing_road(self):
        self.roads.pop(2)
        piece = next(p for p in pe._layout(self.plan)[0] if p.op_id == "L2#1")
        step = city_plan._net_step(piece)
        step.update(state="ok", result={"ends": [self.points[1], self.points[2]], "sent_frame": 90, "sent_revision": 1})
        receipt = {"wo_id": "plan-a-p1", "phase": 1, "save_id": self.shot["save_id"], "synthetic": self.shot["synthetic"], "steps": [step]}
        with tempfile.TemporaryDirectory() as folder:
            order_folder = Path(folder)
            (order_folder / "plan-a-p1.json").write_text(json.dumps(receipt), encoding="utf-8")
            blocked, row = self.checked("L2#1", order_folder=order_folder)
        self.assertIn("L2#1", blocked[1].reason)
        self.assertEqual(row["status"], "MISSING")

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
