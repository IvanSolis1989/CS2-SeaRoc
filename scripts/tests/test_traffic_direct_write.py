"""Direct Traffic/TLE writes judged on real junction readings, with the after-state projected from the mods' rules."""
from __future__ import annotations

from copy import deepcopy
import json
import unittest

from test_plan_executor import bridge_guard, pe
import test_traffic_execute as existing
import test_traffic_offline_chain as chain
import traffic_control_draft as draft
import traffic_execute as traffic
import traffic_rules as rules


R129 = {name: row["data"] for name, row in rules.REAL["r129"]["lanes"].items()}
CONNECTION = {"kind": "connection", "fromEdge": "432619:1", "fromLane": 5, "toEdge": "432636:1", "toLane": 5, "enabled": False}
RIGHT_ROWS = {"kind": "rows", "edge": "432728:1", "lane": 3,
              "targets": [{"edge": "434162:1", "lane": 2, "methods": 16386, "unsafe": False}]}
YIELD = {"kind": "priority", "edge": "432358:1", "lane": 3, "priority": "yield"}


def right_turn():
    def binding(edge):
        row, = (row for row in rules.exits(R129["right"], ("432728:1", 3)) if row["to"]["edge"] == edge)
        return {**row["to"], "laneEntity": row["laneEntity"], "path": row["path"]}
    return {"kind": "turn", "fromEdge": "432728:1", "fromLane": 3, "turn": "right", "approvedUnsafeRemoval": {
        "node": "991081:1", "sourceLane": rules.lane(R129["right"], ("432728:1", 3))["laneEntity"],
        "keep": binding("434162:1"), "left": binding("432658:1"), "unsafeUturn": binding("432728:1")}}


def judge(data, change, *, fault=None, **options):
    planned = rules.plan(data, change, **options)
    after = rules.write(data, change, planned)
    if fault:
        fault(after)
    return traffic.lane_verdict(data, after, {"data": planned}, change), after


class LaneVerdictTests(unittest.TestCase):
    def test_three_field_items_pass_on_the_state_traffic_really_generates(self):
        for data, change, source, wanted in (
                (R129["connection"], CONNECTION, ("432619:1", 5), {("434024:1", 2)}),
                (R129["right"], RIGHT_ROWS, ("432728:1", 3), {("434162:1", 2)}),
                (R129["right"], right_turn(), ("432728:1", 3), {("434162:1", 2)}),
                (R129["yield"], YIELD, ("432358:1", 3), {("432663:1", 2), ("432358:1", 2), ("432732:1", 3)})):
            with self.subTest(change=change["kind"]):
                self.assertTrue(traffic.isolated_change("lanes", change))
                verdict, after = judge(data, change)
                self.assertEqual({"passed": True, "failures": []}, verdict)
                self.assertEqual(wanted, {rules.ref(row["to"]) for row in rules.exits(after, source)})
        self.assertEqual({"yield"}, {row["nativePriority"] for row in rules.exits(after, source)})
        self.assertEqual(["Yield"], [row["priority"] for row in after["trafficSavedPriorities"]])

    def test_old_write_that_keeps_a_bicycle_row_must_fail(self):
        """Traffic turns a saved bicycle-only row of a shared lane back into a car and bicycle movement."""
        for data, change in ((R129["connection"], CONNECTION), (R129["right"], right_turn())):
            with self.subTest(change=change["kind"]):
                verdict, after = judge(data, change, legacy_bicycle_row=True)
                self.assertFalse(verdict["passed"], verdict)
                self.assertEqual({16386}, {row["pathMethodMask"] for row in rules.exits(after, rules.source_of(change))})
        planned = rules.plan(R129["connection"], CONNECTION)  # even if the preview promised a full removal
        stale = rules.write(R129["connection"], CONNECTION, rules.plan(R129["connection"], CONNECTION, legacy_bicycle_row=True))
        self.assertFalse(traffic.lane_verdict(R129["connection"], stale, {"data": planned}, CONNECTION)["passed"])

    def test_yield_must_reach_every_movement_of_the_lane_including_the_unsafe_uturn(self):
        def uturn_left_out(after):
            row, = (row for row in rules.exits(after, ("432358:1", 3)) if row["turn"] == "uturn")
            self.assertTrue(row["unsafeConnection"])
            row["nativePriority"] = "default"

        def signalled(after):
            rules.exits(after, ("432358:1", 3))[0]["hasTrafficSignal"] = True

        def other_lane_changed(after):
            rules.exits(after, ("432732:1", 2))[0]["nativePriority"] = "yield"

        for fault in (uturn_left_out, signalled, other_lane_changed):
            with self.subTest(fault=fault.__name__):
                self.assertFalse(judge(R129["yield"], YIELD, fault=fault)[0]["passed"])

    def test_priority_rows_of_the_far_road_end_are_not_mistaken_for_this_junction(self):
        planned = rules.plan(R129["yield"], YIELD)
        after = rules.write(R129["yield"], YIELD, planned)
        far = {"lane": 2, "group": 0, "carriageway": 0, "isEnd": False, "priority": "Stop"}  # listed by the preview only
        planned.update(savedBefore=[far], savedAfter=[far, *planned["savedAfter"]])
        self.assertTrue(traffic.lane_verdict(R129["yield"], after, {"data": planned}, YIELD)["passed"])
        planned["savedAfter"][0] = {**far, "isEnd": True}
        self.assertFalse(traffic.lane_verdict(R129["yield"], after, {"data": planned}, YIELD)["passed"])

    def test_any_change_outside_the_named_lane_or_a_cleared_junction_fails(self):
        def other_exit_gone(after):
            row, = rules.exits(after, ("432619:1", 4))[:1]
            after["connections"].remove(row)

        def other_mode_changed(after):
            rules.exits(after, ("432619:1", 4))[0]["pathMethodMask"] = 2

        def lane_gone(after):
            after["lanes"].pop()

        def wiped_by_traffic(after):
            after["trafficSavedConnections"] = []

        def unreadable(after):
            after["connections"][0].pop("pathMethodMask")

        for fault in (other_exit_gone, other_mode_changed, lane_gone, wiped_by_traffic, unreadable):
            with self.subTest(fault=fault.__name__):
                verdict, _ = judge(R129["connection"], CONNECTION, fault=fault)
                self.assertFalse(verdict["passed"], verdict)

    def test_new_entity_numbers_and_curves_after_regeneration_do_not_matter(self):
        def renumbered(after):
            for i, row in enumerate(after["connections"]):
                row.update(laneEntity=f"{700000 + i}:1", path=[[0.0, 0.0], [9.0, 9.0]])
            for i, row in enumerate(after["lanes"]):
                row["laneEntity"] = f"{800000 + i}:1"

        self.assertTrue(judge(R129["connection"], CONNECTION, fault=renumbered)[0]["passed"])

    def test_retained_unsafe_left_keeps_its_original_flag(self):
        data = deepcopy(R129["right"])
        left, = (row for row in rules.exits(data, ("432728:1", 3)) if row["turn"] == "left")
        left["unsafeConnection"] = True
        drop_right = {"kind": "connection", "fromEdge": "432728:1", "fromLane": 3, "toEdge": "434162:1", "toLane": 2, "enabled": False}

        def made_safe(after):
            next(row for row in rules.exits(after, ("432728:1", 3)) if row["turn"] == "left")["unsafeConnection"] = False

        self.assertTrue(judge(data, drop_right)[0]["passed"])
        self.assertFalse(judge(data, drop_right, fault=made_safe)[0]["passed"])

    def test_rows_form_rejects_no_safe_exit_duplicates_and_rail(self):
        row, = RIGHT_ROWS["targets"]
        for targets in ([], [{**row, "unsafe": True}], [{**row, "methods": 16384}], [row, dict(row)], [{**row, "methods": 16}],
                        [{**row, "extra": 1}]):
            with self.subTest(targets=targets):
                self.assertFalse(traffic.isolated_change("lanes", {**RIGHT_ROWS, "targets": targets}))


class RealJunctionCity(chain.SameRootTrafficReplay):
    """The three r129 junctions behind the simulated direct-write bridge."""

    def __init__(self):
        super().__init__()
        self.start_direct({row["node"]: deepcopy(row["data"]) for row in rules.REAL["r129"]["lanes"].values()})
        self.expected = {row["node"]: ("lanes", None) for row in rules.REAL["r129"]["lanes"].values()}

    def post(self, path, params):
        if "/traffic/" in path:
            self.expected[params["node"]] = ("lanes", params.get("changes"))
        if path.endswith("/refresh"):
            self.posts.append((path, deepcopy(params)))
            return self.direct(path, params)
        return super().post(path, params)


class DirectWriteCase(existing.ExecutorCase):
    order_path = chain.SameRootOfflineTrafficChain.order_path
    _traffic_lock = chain.SameRootOfflineTrafficChain._traffic_lock
    _rollback = chain.SameRootOfflineTrafficChain._rollback
    _protected_rows = chain.SameRootOfflineTrafficChain._protected_rows
    _write = staticmethod(chain.OfflineTrafficChain._write)
    CASES = (("CONNECT", "215297:1", CONNECTION), ("RIGHT", "991081:1", RIGHT_ROWS), ("YIELD", "990414:1", YIELD))

    def setUp(self):
        super().setUp()
        self.report = {}
        self.city = RealJunctionCity()
        cases = []
        for op, node, change in self.CASES:
            self._write(self.dir / f"{op}.json", self.city.get("/next/traffic/lanes", {"node": node}))
            cases.append({"id": op, "phase": 1, "node": node, "changes": change, "observation": f"{op}.json"})
        plan = self.small_plan(synthetic=False)
        plan.update(draft.make_draft(plan, self.plan_path, {"schema_version": 1, "cases": cases}, self.dir / "cases.json")["part"]["set"])
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)

    def execute(self, op):
        return chain.SameRootOfflineTrafficChain._run_case(self, op)

    def action(self, op, name):
        with self._traffic_lock() as token:
            return pe.traffic_action(self.order_path, token, op, name, transport=self.city)

    def step(self, op):
        return next(step for step in self.order()["steps"] if step["op_id"] == op)


class DirectWriteFlowTests(DirectWriteCase):
    def test_preview_write_verdict_undo_and_write_again(self):
        original = deepcopy(self.city.native_rows)
        for op, node, _ in self.CASES:
            with self.subTest(op=op):
                self.assertEqual(1, self.execute(op)["sent"])
                self.assertEqual("ok", self.step(op)["state"])
                self.assertIn(op, self.verify()["built"])
                written = deepcopy(self.city.native_rows[node])
                undone = self.action(op, "undo")
                self.assertEqual((True, "UNDONE", "pending"), (undone["ok"], undone["code"], undone["step_state"]), undone)
                self.assertEqual(original[node], self.city.native_rows[node])
                again = self.execute(op)
                self.assertEqual((1, "ok"), (again["sent"], self.step(op)["state"]), again)
                self.assertEqual(written, self.city.native_rows[node])
                self.assertEqual(["undone"], [row["outcome"] for row in self.step(op)["result"]["traffic_attempts"]])
        self.assertEqual(self.protected_saves, self._protected_rows())
        self.assertFalse(self.lock_path.exists())

    def test_old_bicycle_row_write_is_undone_at_once_and_a_corrected_preview_passes(self):
        original = deepcopy(self.city.native_rows["215297:1"])
        self.city.legacy_bicycle_row = True
        first = self.execute("CONNECT")
        self.assertEqual(("TRAFFIC_NOT_EFFECTIVE", 1, "pending"), (first["code"], first["sent"], self.step("CONNECT")["state"]), first)
        self.assertEqual(original, self.city.native_rows["215297:1"])
        self.assertTrue(first["reason"]["restored"])
        self.city.legacy_bicycle_row = False
        self.assertEqual(1, self.execute("CONNECT")["sent"])
        self.assertEqual("ok", self.step("CONNECT")["state"])

    def test_refused_previews_and_writes_leave_the_junction_and_the_step_reusable(self):
        original = deepcopy(self.city.native_rows)
        normal = self.city.preview_reply
        for http, status, state in ((409, "NATIVE_PREVIEW_UNSUPPORTED", "refused"), (400, "INVALID_CHANGES", "refused"),
                                    (409, "NATIVE_PREVIEW_UNVERIFIED", "refused"), (200, "NO_CHANGE", "refused")):
            self.city.preview_reply = lambda kind, params: (http, self.city.envelope(
                kind, params, status=status, state=state, previewKind="configuration_diff", previewToken=None, applied=False,
                writeFenceActive=False, cleanupVerified=True, data={"reason": "roundabout"}))
            with self.subTest(preview=status):
                result = self.execute("CONNECT")
                self.assertEqual((0, "pending"), (result["sent"], self.step("CONNECT")["state"]), result)
        self.assertFalse(self.city.formal())
        self.city.preview_reply = normal
        for status, reason in (("REFUSED", "saved_value_changed"), ("REFUSED", "native_simulation_not_paused"),
                               ("REFUSED", "native_test_profile_unverified"), ("PREVIEW_STALE_OR_MISSING", None),
                               ("ISOLATED_TRAFFIC_PROFILE_REQUIRED", None), ("SCENE_CHANGED", None)):
            self.city.after_dispatch = lambda kind, params: (409, self.city._write_reply(kind, params, status, False, {"reason": reason}))
            with self.subTest(write=status, reason=reason):
                result = self.execute("CONNECT")
                self.assertEqual(("REQUEST_REFUSED", "pending"), (result["code"], self.step("CONNECT")["state"]), result)
                self.assertEqual(reason, result["reason"]["reason"])
        self.assertFalse([path for path, _ in self.city.posts if path.endswith("/undo")])
        self.assertEqual(original, self.city.native_rows)
        self.city.after_dispatch = None
        self.assertEqual(1, self.execute("CONNECT")["sent"])

    def test_unrelated_tool_activity_does_not_turn_a_good_write_into_an_unknown_one(self):
        self.city.busy = True  # hovering or a growing building keeps other definitions alive
        result = self.execute("YIELD")
        self.assertEqual((1, "ok"), (result["sent"], self.step("YIELD")["state"]), result)

    def test_refresh_only_recalculates_and_leaves_the_step_unsent(self):
        before = deepcopy(self.city.native_rows)
        result = self.action("CONNECT", "refresh")
        self.assertEqual((True, "REFRESHED", []), (result["ok"], result["code"], result["refreshed_differences"]), result)
        self.assertEqual([("/build/traffic/lanes/refresh", {"node": "215297:1", "scene": self.city.bridge_scene})], self.city.posts)
        self.assertEqual((before, "pending", 0), (self.city.native_rows, self.step("CONNECT")["state"], self.step("CONNECT")["attempts"]))
        self.assertEqual(1, self.execute("CONNECT")["sent"])

    def test_bridge_side_undo_is_read_back_before_the_step_reopens(self):
        def undone_by_bridge(kind, params):
            body = self.city.commit(kind, params)
            self.city.undo_reply(kind, {**params, "undoId": params["previewToken"]})
            return 409, {**body, "status": "APPLY_UNDONE", "applied": False, "data": {**body["data"], "reason": "readback_timeout"}}

        self.city.after_dispatch = undone_by_bridge
        first = self.execute("YIELD")
        self.assertEqual(("TRAFFIC_NOT_EFFECTIVE", "pending"), (first["code"], self.step("YIELD")["state"]), first)
        self.assertFalse([path for path, _ in self.city.posts if path.endswith("/undo")])

        def not_really_undone(kind, params):
            body = self.city.commit(kind, params)
            return 409, {**body, "status": "APPLY_UNDONE", "applied": False}

        self.city.after_dispatch = not_really_undone
        second = self.execute("YIELD")
        self.assertEqual(("STEP_UNKNOWN", "unknown"), (second["code"], self.step("YIELD")["state"]), second)

    def test_bridge_error_without_a_status_is_undone_by_the_issued_token(self):
        self.city.after_dispatch = lambda kind, params: (409, {"error": "traffic write gate is busy"})
        first = self.execute("RIGHT")
        self.assertEqual(("TRAFFIC_NOT_EFFECTIVE", "pending"), (first["code"], self.step("RIGHT")["state"]), first)
        self.assertEqual("undo_record_missing", self.step("RIGHT")["result"]["traffic_attempts"][0]["traffic_undo"]["body"]["data"]["reason"])

    def test_failed_undo_locks_the_step_until_the_test_save_is_restored(self):
        def broken_undo(kind, params):
            return 503, self.city._write_reply(kind, params, "UNDO_UNVERIFIED", None, {"reason": None},
                                               writeFenceActive=True, cleanupVerified=False)

        self.city.legacy_bicycle_row, self.city.after_undo = True, broken_undo
        first = self.execute("CONNECT")
        self.assertEqual(("STEP_UNKNOWN", 1, "unknown"), (first["code"], first["sent"], self.step("CONNECT")["state"]), first)
        posts = len(self.city.posts)
        second = self.execute("CONNECT")
        self.assertEqual(("STEP_UNKNOWN", 0, posts), (second["code"], second["sent"], len(self.city.posts)), second)

    def test_undo_and_refresh_need_the_right_lock_a_pause_and_a_dispatched_step(self):
        with self.assertRaisesRegex(pe.Halt, "TRAFFIC_NOT_DISPATCHED"):
            self.action("YIELD", "undo")
        with self.assertRaises(bridge_guard.BridgeGuardError):
            pe.traffic_action(self.order_path, "wrong", "YIELD", "refresh", transport=self.city)
        self.city.speed = 1
        with self.assertRaisesRegex(pe.Halt, "GAME_NOT_PAUSED"):
            self.action("YIELD", "refresh")
        self.assertFalse(self.city.posts)


class SharedJunctionTests(DirectWriteCase):
    CASES = (("FIRST", "215297:1", CONNECTION), ("SECOND", "215297:1", {**CONNECTION, "fromLane": 4, "toLane": 4}))

    def test_undoing_the_older_of_two_writes_at_one_junction_changes_nothing(self):
        self.assertEqual([1, 1], [self.execute(op)["sent"] for op in ("FIRST", "SECOND")])
        now = deepcopy(self.city.native_rows["215297:1"])
        refused = self.action("FIRST", "undo")
        self.assertEqual((False, "UNDO_REFUSED", "saved_value_not_ours", "ok"),
                         (refused["ok"], refused["code"], refused["undo"]["reason"], self.step("FIRST")["state"]), refused)
        self.assertEqual(now, self.city.native_rows["215297:1"])
        self.assertEqual([True, True], [self.action(op, "undo")["ok"] for op in ("SECOND", "FIRST")])


class SignalVerdictTests(unittest.TestCase):
    """Phase plans built from the real junction's movements and curves with TLE's own grouping rules."""

    def setUp(self):
        self.junction = rules.PanelJunction()

    def verdict(self, operation, *, protected, exclusive, change_plan=None, change_pairs=None):
        before, _ = self.junction.generated(protected=False, exclusive=exclusive and operation == "protectedTurn")
        plan, notes = self.junction.generated(protected=protected, exclusive=exclusive)
        if change_plan:
            change_plan(plan)
        pairs = self.junction.concurrent(plan)
        if change_pairs:
            change_pairs(pairs)
        config = {"patternFlags": 18 if protected else 16, "pattern": "ProtectedTurns" if protected else "PermittedTurns",
                  "mode": 2**32 - 1, "pedestrianMode": "Exclusive" if exclusive else "WithTraffic"}
        impact = self.junction.data["phaseImpact"]
        expect = {"control": "signals", "node": "215375:1", "isolated_test": True,
                  "changes": {"operation": operation, "enabled": True},
                  "configuration_diff": {"proposed": config, "impact": impact, "beforeGenerated": before}}
        reading = {"phaseConfiguration": config, "phaseImpact": impact, "generatedPhasePlan": plan, "concurrentGreen": pairs}
        return traffic.verdict({"phaseInitialization": {"generationNotes": notes}}, reading, None, expect)

    def test_projection_reproduces_the_plan_tle_really_saved(self):
        plan, _ = self.junction.generated(protected=False, exclusive=False)
        real = {row["lane"]["index"]: (row["goMask"], row["yieldMask"]) for row in self.junction.moves}
        self.assertEqual(real, {row["lane"]["index"]: (row["goMask"], row["yieldMask"]) for row in plan["movements"]})

    def test_exclusive_pedestrian_needs_one_common_vehicle_free_phase(self):
        self.assertEqual([], self.verdict("exclusivePedestrian", protected=False, exclusive=True)["failures"])

        def vehicle_in_walk_phase(plan):
            row = next(row for row in plan["movements"] if row["kind"] == "KerbTurn")
            row.update(goMask=row["goMask"] | 4, signalMask=row["signalMask"] | 4)

        def one_crossing_missing(plan):
            next(row for row in plan["movements"] if row["kind"] == "Crosswalk").update(goMask=1, signalMask=1)

        for fault in (vehicle_in_walk_phase, one_crossing_missing):
            with self.subTest(fault=fault.__name__):
                self.assertFalse(self.verdict("exclusivePedestrian", protected=False, exclusive=True, change_plan=fault)["passed"])

    def test_protected_left_fails_while_left_lanes_still_go_straight_and_passes_after_step_five(self):
        demoted = self.verdict("protectedTurn", protected=True, exclusive=True)
        self.assertFalse(demoted["passed"])
        self.assertIn("LeftDemotedToPermissive", "".join(demoted["failures"]))
        self.assertEqual([922296, 922299, 924795, 927236], self.junction.shared_left_sources())
        self.junction.without_shared_straights()
        self.assertEqual({"passed": True, "failures": []}, self.verdict("protectedTurn", protected=True, exclusive=True))

    def test_protected_left_rejects_opposing_through_yield_only_and_real_crossings(self):
        self.junction.without_shared_straights()

        def merged_through_phase(plan):
            for row in plan["movements"]:
                if row["kind"] == "Straight" and row["goMask"] == 1:
                    row.update(goMask=3, signalMask=3)

        def yields_only(plan):
            for row in plan["movements"]:
                if row["kind"] == "CentreTurn":
                    row.update(goMask=0, yieldMask=row["goMask"], nativeYieldMask=row["goMask"])

        def crossing(pairs):
            next(row for row in pairs if row["peerKind"] == "UTurn" and not row["sameSource"]).update(geometryForward="Cross")

        def evidence_lost(pairs):
            pairs.remove(next(row for row in pairs if row["peerKind"] == "UTurn"))

        for faults in ({"change_plan": merged_through_phase}, {"change_plan": yields_only}, {"change_pairs": crossing},
                       {"change_pairs": evidence_lost}):
            with self.subTest(fault=next(iter(faults.values())).__name__):
                self.assertFalse(self.verdict("protectedTurn", protected=True, exclusive=True, **faults)["passed"])

    def test_uturns_beside_the_left_are_accepted_by_source_or_geometry_not_by_the_unsafe_flag(self):
        self.junction.without_shared_straights()

        def flagged_unsafe(pairs):
            rows = [row for row in pairs if row["peerKind"] == "UTurn"]
            self.assertEqual({True, False}, {row["sameSource"] for row in rows})
            for row in rows:
                row.update(unsafeOverlap=True, nativeForward="Cross")
                if row["sameSource"]:
                    row["geometryForward"] = "Cross"

        self.assertTrue(self.verdict("protectedTurn", protected=True, exclusive=True, change_pairs=flagged_unsafe)["passed"])

    def test_first_preset_from_the_real_default_plan_and_its_undo(self):
        data = deepcopy(rules.REAL["r127"]["signals"]["data"])
        approved = data["bootstrapProposal"]
        control = {"operation": traffic.TLE_BOOTSTRAP}
        self.assertTrue(traffic.valid_signal_test_difference(approved, "215375:1", control))
        expect = {"control": "signals", "changes": control, "isolated_test": True, "configuration_diff": approved}
        movements = [{"lane": row["lane"], "sourceLane": None, "kind": "Crosswalk" if row["role"] == "Crosswalk" else "Straight",
                      "goMask": row["signalMask"] & ~row["nativeYieldMask"], "yieldMask": row["nativeYieldMask"],
                      "signalMask": row["signalMask"], "nativeYieldMask": row["nativeYieldMask"], "yieldRespectsPriority": 0}
                     for row in approved["beforeGenerated"]["nativeLanes"] if row["role"] != "Master"]
        plan = {"groupCount": 2, "pedestrianSignalGroupMask": 0, "nativeInitializationPending": False, "movements": movements,
                "timings": [{"phase": i, "maximumSteps": 20, "clearanceSteps": 10} for i in (1, 2)]}
        after = {**data, "phaseConfiguration": approved["proposed"], "configuration": approved["proposed"],
                 "phaseImpact": approved["impact"], "generatedPhasePlan": plan, "bootstrapProposal": None}
        self.assertEqual([], traffic.verdict({}, after, None, expect)["failures"])
        self.assertFalse(traffic.restored(after, {}, None, expect))
        self.assertTrue(traffic.restored(data, {}, None, expect))
        plan["movements"].pop()
        self.assertFalse(traffic.verdict({}, after, None, expect)["passed"])


if __name__ == "__main__":
    unittest.main()
