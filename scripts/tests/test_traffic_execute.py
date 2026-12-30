"""Exercise traffic through the real plan compiler, lock and executor with a simulated bridge."""
from __future__ import annotations

import hashlib
import json
import unittest

from test_plan_executor import ExecutorCase, FakeCity, SLOT, bridge_guard, city_plan, now, pe, work_order_lock
import consultation
import plan_parts
import traffic_execute
import traffic_rules


NODE = "501:3"
CHANGE = {"kind": "connection", "fromEdge": "611:2", "fromLane": 0,
          "toEdge": "612:1", "toLane": 1, "enabled": True}
TEST_SOURCE = {"scene": "traffic-bridge.2", "sessionGuid": "traffic-city", "loadGeneration": 2, "frame": 950}
LANE = {"id": "TC1", "phase": 1, "kind": "lanes", "node": NODE, "changes": CHANGE,
        "isolated_test": True, "configuration_source": TEST_SOURCE}
GROUP = {"group": {"index": 81, "version": 1}, "cycle": 42.0, "autoCycle": False, "state": "Running",
         "direction": "TwoWay", "targetSpeedKmh": 40, "reference": None, "route": None,
         "members": [{"node": {"index": 502, "version": 1}, "leader": {"index": 502, "version": 1},
                      "isLeader": True, "offsetSteps": 0, "offsetLocked": False, "fit": "Fit",
                      "pinnedPhase": 1, "phaseCount": 3, "localCycleSteps": 42},
                     {"node": {"index": 501, "version": 3}, "leader": {"index": 502, "version": 1},
                      "isLeader": False, "offsetSteps": 2, "offsetLocked": False, "fit": "Fit",
                      "pinnedPhase": 1, "phaseCount": 3, "localCycleSteps": 42}]}
SIGNAL = {"id": "TC2", "phase": 1, "kind": "signals", "node": NODE,
          "changes": {"operation": "greenWaveMemberOffset", "offsetSteps": 7},
          "configuration_source": {"scene": "traffic-bridge.2", "sessionGuid": "traffic-city",
                                   "loadGeneration": 2, "frame": 950},
          "configuration_diff": traffic_execute.signal_proposal(
              {"kind": "signals", "node": NODE, "status": "OK", "data": {"coordination": GROUP}}, NODE, 7)}
LANE_PREVIEW = "/build/preview/traffic/lanes"
LANE_APPLY = "/build/traffic/lanes"


class TrafficCity(traffic_rules.DirectBridge, FakeCity):
    def __init__(self):
        super().__init__()
        self.session = {"loadGeneration": 2, "loadedFrameIndex": 600, "sessionGuid": "traffic-city",
                        "instigatorGuid": "traffic-save", "nextTrafficScene": "traffic-bridge.2",
                        "trafficRuntimeProfile": traffic_execute.ISOLATED_PROFILE}
        self.saves = [{"name": SLOT, "cityName": self.saves[0]["cityName"], "local": True, "lastModified": now(days=1)}]
        self.bridge_scene = "traffic-bridge.2"
        self.start_direct({NODE: basic_junction()})
        self.group = json.loads(json.dumps(GROUP))
        self.preview_kind = "native"
        self.preview_changes = {}
        self.observation_complete = True

    def snapshot(self, revision):
        return {**super().snapshot(revision), "synthetic": False}

    def envelope(self, kind, query, **fields):
        return {"schema": 1, "kind": kind, "node": query["node"], "scene": self.bridge_scene,
                "frame": self.frame, "loadGeneration": self.session["loadGeneration"],
                "sessionGuid": self.session["sessionGuid"], "runtimeProfile": self.session.get("trafficRuntimeProfile"),
                "isolatedStorage": self.session.get("trafficRuntimeProfile") == traffic_execute.ISOLATED_PROFILE,
                **fields}

    def get(self, path, query):
        if not path.startswith("/next/traffic/"):
            return super().get(path, query)
        kind = path.rsplit("/", 1)[1]
        return self.envelope(kind, query, status="OK", data=self.observation(kind, query["node"]) if self.observation_complete else {})

    def observation(self, kind, node=NODE):
        if kind == "signals":
            return {"coordination": self.group}
        return self.native_rows[node]

    def post(self, path, params):
        if "/traffic/" not in path:
            return super().post(path, params)
        self.posts.append((path, json.loads(json.dumps(params))))
        if "/lanes" in path:
            if "/preview/" in path and self.preview_kind == "diagnostic":
                return 409, self.envelope("lanes", params, status="NATIVE_PREVIEW_UNSUPPORTED", state="unsupported",
                                          previewKind="diagnostic", previewToken=None, applied=False, cleanupVerified=None)
            reply = self.direct(path, params)
            return {**reply, **self.preview_changes} if "/preview/" in path else reply
        if "/preview/" in path:
            prior = self.envelope("signals", params, status="OK", data={"coordination": self.group})
            projected = traffic_execute.signal_proposal(prior, params["node"], params["changes"]["offsetSteps"])
            return self.envelope("signals", params, **{**dict(
                state="pass", previewKind="configuration_diff", previewToken="offset", applied=False, cleanupVerified=True,
                status="CONFIGURATION_DIFF_VERIFIED", data=projected), **self.preview_changes})
        assert params["previewToken"] == "offset"
        if self.after_dispatch:
            return self.after_dispatch("signals", params)
        self.group = SIGNAL["configuration_diff"]["proposed"]
        return self.envelope("signals", params, status="APPLIED_VERIFIED", applied=True, cleanupVerified=True)


def basic_junction():
    """One incoming lane without exits and the lane it can be connected to."""
    def lane(edge, number, incoming):
        return {"edge": edge, "lane": number, "incoming": incoming, "outgoing": not incoming, "use": "general",
                "nativePriority": "default", "pathMethodMask": traffic_rules.SHARED}
    return {"node": NODE, "scope": "road_car_lanes", "lanes": [lane("611:2", 0, True), lane("612:1", 1, False)],
            "connections": [], "trafficSavedConnections": [], "trafficSavedPriorities": []}


class TrafficExecutionTests(ExecutorCase):
    def setUp(self):
        super().setUp()
        self.city = TrafficCity()
        self.start(self.small_plan(synthetic=False, traffic_controls=[LANE, SIGNAL]))
        self.register_baseline()

    def register_baseline(self):
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(exist_ok=True)
        saved = {key: self.order()[key] for key in ("save_id", "synthetic", "wo_id", "revision")}
        saved.update(saved_at=self.city.saves[0]["lastModified"], session_guid=self.city.session["sessionGuid"])
        ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: saved}, "pending": None, "history": []}), encoding="utf-8")
        self.audit(synthetic=False, build_allowed=False, health_blockers=["FORECAST_BREACHED"])

    def recompile(self):
        self.revision += 1
        self.compile()
        self.register_baseline()

    def target(self):
        return next(s for s in self.order()["steps"] if s["op_id"] == LANE["id"])

    def writes(self):
        return [params for path, params in self.city.posts if path == LANE_APPLY]

    def lose_the_write_reply(self, *, committed, undo_lost=False, unreadable=False):
        """The request leaves, the reply never arrives; optionally the undo and the readings are lost as well."""
        def lost(*_):
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "injected")

        def after_write(kind, params):
            if committed:
                self.city.commit(kind, params)
            self.city.observation_complete = not unreadable
            lost()
        self.city.after_dispatch = after_write
        self.city.after_undo = lost if undo_lost else None

    def run_traffic(self, op=LANE["id"], **options):
        return self.run_order(wanted=lambda s: s["op_id"] == op, max_ops=1, **options)

    def test_approved_scoped_work_uses_normal_compile_run_and_readback_once(self):
        calls = []
        result = self.run_traffic(after_confirmed=lambda step: calls.append(step["state"]))
        self.assertEqual((result["code"], result["sent"]), ("PHASE_PARTIAL", 1), result)
        self.assertEqual([path for path, _ in self.city.posts], [LANE_PREVIEW, LANE_APPLY])
        self.assertEqual(self.city.posts[1][1], {"node": NODE, "changes": CHANGE, "scene": self.city.bridge_scene,
                                               "previewToken": self.target()["result"]["traffic_preview"]["body"]["previewToken"]})
        self.assertEqual(self.target()["result"]["traffic_readback"]["found"], "built")
        self.assertTrue(self.target()["result"]["traffic_verdict"]["passed"])
        self.assertEqual(calls, ["ok"])
        self.assertEqual(self.states()["L1#1"], "pending")
        self.assertEqual(self.states()["TC2"], "pending")
        self.assertIn("TC1", self.verify()["built"])
        self.assertEqual(self.run_traffic()["sent"], 0)
        self.recompile()
        self.assertEqual(self.states()["TC1"], "ok")
        self.assertEqual(self.run_traffic()["sent"], 0)
        self.assertEqual(len(self.city.formal()), 1)
        self.assertFalse(self.lock_path.exists())

    def test_signal_uses_same_path_without_touching_lane_or_road(self):
        result = self.run_traffic(op="TC2")
        self.assertEqual(result["sent"], 1, result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/traffic/signals", "/build/traffic/signals"])
        self.assertEqual(self.states()["TC1"], "pending")
        self.assertEqual(self.states()["TC2"], "ok")

    def test_live_contract_diagnostic_preview_cannot_be_used_as_permission(self):
        self.city.preview_kind = "diagnostic"
        result = self.run_traffic(without_preview="ignored for Traffic")
        self.assertEqual((result["code"], result["sent"]), ("PREVIEW_UNAVAILABLE", 0), result)
        self.assertEqual(result["reason"]["reason"], "NATIVE_PREVIEW_UNSUPPORTED")
        self.assertEqual(self.target()["attempts"], 0)
        self.assertFalse(self.city.formal())
        self.assertFalse(self.lock_path.exists())

    def test_no_approval_or_no_token_or_wrong_work_order_refuses_before_transport(self):
        blocked = self.run_traffic(token="wrong")
        self.assertEqual(blocked["code"], "BRIDGE_LOCK_TOKEN_MISMATCH", blocked)
        blocked = self.run_traffic(lock={"wo_id": "another"})
        self.assertEqual(blocked["code"], "LOCK_MISMATCH", blocked)
        blocked = self.run_traffic(baseline="pre_wo_slot_2")
        self.assertEqual(blocked["code"], "BASELINE_NOT_FOUND", blocked)
        self.plan_path.with_name("plan-a.approval.json").unlink()
        blocked = self.run_traffic()
        self.assertEqual(blocked["code"], "APPROVAL_MISSING", blocked)
        self.assertEqual(self.city.posts, [])
        self.assertFalse(self.lock_path.exists())

    def test_no_unverified_before_wrong_scene_or_unresolved_preview_can_send(self):
        for bad in ({"scene": "other"}, {"frame": self.city.frame + 1}, {"loadGeneration": 9},
                    {"cleanupVerified": None}, {"data": {}}):
            with self.subTest(bad=bad):
                self.city.preview_changes = bad
                result = self.run_traffic()
                self.assertEqual(result["sent"], 0, result)
                self.assertFalse(self.city.formal())
                self.assertEqual(self.states()["TC1"], "pending")
        self.city.preview_changes = {}
        self.city.observation_complete = False
        result = self.run_traffic()
        self.assertEqual(result["reason"]["reason"], "TRAFFIC_BEFORE_OR_IMPACT_UNVERIFIED")
        self.assertFalse(self.city.formal())

    def test_lost_write_reply_is_undone_with_the_saved_token_and_may_be_previewed_again(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                before = json.dumps(self.city.native_rows[NODE], sort_keys=True)
                self.lose_the_write_reply(committed=committed)
                first = self.run_traffic()
                self.assertEqual((first["code"], first["sent"], self.states()["TC1"]), ("TRAFFIC_NOT_EFFECTIVE", 1, "pending"), first)
                undo = self.city.posts[-1]
                attempt = self.target()["result"]["traffic_attempts"][-1]
                self.assertEqual((undo[0], undo[1]["undoId"]), (LANE_APPLY + "/undo", self.writes()[-1]["previewToken"]))
                self.assertEqual((attempt["outcome"], attempt["traffic_undo"]["body"]["status"]),
                                 ("undone", "UNDONE" if committed else "UNDO_REFUSED"))
                self.assertEqual(json.dumps(self.city.native_rows[NODE], sort_keys=True), before)
                self.assertNotIn("sent_at", self.target()["result"])
        self.recompile()
        self.city.after_dispatch = None
        self.assertEqual(len(self.target()["result"]["traffic_attempts"]), 2)
        again = self.run_traffic()
        self.assertEqual((again["code"], again["sent"], self.states()["TC1"]), ("PHASE_PARTIAL", 1, "ok"), again)
        self.assertEqual(len(self.writes()), 3)

    def test_unconfirmed_undo_stays_unknown_and_is_only_undone_again_never_rewritten(self):
        self.lose_the_write_reply(committed=True, undo_lost=True, unreadable=True)
        first = self.run_traffic()
        self.assertEqual((first["code"], first["sent"], self.states()["TC1"]), ("STEP_UNKNOWN", 1, "unknown"), first)
        self.recompile()
        second = self.run_traffic()
        self.assertEqual((second["code"], second["sent"], len(self.writes())), ("STEP_UNKNOWN", 0, 1), second)
        self.city.observation_complete, self.city.after_undo = True, None
        third = self.run_traffic()
        self.assertEqual((third["code"], third["sent"], self.states()["TC1"], len(self.writes())),
                         ("TRAFFIC_NOT_EFFECTIVE", 0, "pending", 1), third)
        self.assertFalse(self.lock_path.exists())

    def test_unverified_native_application_is_never_undone_or_resent_by_the_script(self):
        def stuck(kind, params):
            self.city.commit(kind, params)
            return 503, self.city.envelope(kind, params, status="APPLY_UNVERIFIED", applied=None, cleanupVerified=False,
                                           writeFenceActive=True, data={"reason": "readback_timeout"})
        self.city.after_dispatch = stuck
        for expected_sent in (1, 0):
            result = self.run_order(wanted=lambda step: step["op_id"] in ("TC1", "TC2"), keep_going=True)
            self.assertEqual((result["code"], result["sent"], self.states()["TC1"]), ("STEP_UNKNOWN", expected_sent, "unknown"), result)
        self.assertEqual(self.states()["TC2"], "pending")
        self.assertEqual([path for path, _ in self.city.formal()], [LANE_APPLY])

    def test_refusal_without_a_write_returns_the_step_to_pending(self):
        self.city.after_dispatch = lambda kind, params: (409, self.city.envelope(
            kind, params, status="REFUSED", applied=False, cleanupVerified=True, writeFenceActive=False,
            data={"reason": "active_tool_not_default"}))
        first = self.run_traffic()
        self.assertEqual((first["code"], first["sent"], first["reason"]["reason"]),
                         ("REQUEST_REFUSED", 1, "active_tool_not_default"), first)
        self.assertEqual((self.states()["TC1"], self.target()["attempts"]), ("pending", 0))
        self.assertEqual([item["outcome"] for item in self.target()["result"]["traffic_attempts"]], ["refused"])
        self.assertEqual([path for path, _ in self.city.formal()], [LANE_APPLY])
        self.recompile()
        self.city.after_dispatch = None
        self.assertEqual(self.run_traffic()["sent"], 1)
        self.assertEqual(self.states()["TC1"], "ok")

    def test_a_later_same_load_frame_reuses_normal_related_four_line_reading(self):
        self.city.frame += 8
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"entity": {"index": 501, "version": 3}}]}]
        blocked = self.run_traffic(op="TC2")
        self.assertEqual((blocked["code"], blocked["sent"]), ("STOP_LINE", 0), blocked)
        self.assertFalse(self.city.posts)
        self.city.deadlock_items = [{"locations": [{"entity": {"index": 991, "version": 3}}]}]
        other = self.run_traffic(op="TC2")
        self.assertEqual((other["code"], other["sent"]), ("PHASE_PARTIAL", 1), other)

    def test_current_fault_on_affected_native_edge_stops_formal_send(self):
        fault = {"deadlocks": 1, "deadlock_items": [{"locations": [{"entity": {"index": 611, "version": 2}}]}]}
        self.edit_order(lambda order: order["construction_snapshot"].update(faults=fault))
        first = self.run_traffic()
        self.assertEqual((first["code"], first["sent"]), ("STOP_LINE", 0), first)
        self.assertEqual([path for path, _ in self.city.posts], [LANE_PREVIEW])

    def test_frozen_tle_configuration_rejects_member_drift_before_sending(self):
        self.city.group["members"][0]["offsetSteps"] = 1
        blocked = self.run_traffic(op="TC2")
        self.assertEqual((blocked["code"], blocked["sent"]), ("PREVIEW_FAILED", 0), blocked)
        self.assertEqual(self.states()["TC2"], "pending")
        self.assertFalse(self.city.formal())

    def test_phase_configuration_rejects_another_members_change_after_native_ack(self):
        def other_member_changed(kind, params):
            self.city.group = json.loads(json.dumps(SIGNAL["configuration_diff"]["proposed"]))
            self.city.group["members"][0]["offsetSteps"] = 1
            return self.city.envelope(kind, params, status="APPLIED_VERIFIED", applied=True, cleanupVerified=True)

        self.city.after_dispatch = other_member_changed
        finished = self.run_traffic(op="TC2")
        self.assertEqual((finished["code"], finished["sent"], self.states()["TC2"]), ("STEP_UNKNOWN", 1, "unknown"), finished)
        self.assertEqual(self.run_traffic(op="TC2")["sent"], 0)
        self.assertEqual(len(self.city.formal()), 1)

    def test_old_entity_versions_cannot_be_reused_on_another_load_or_bridge_instance(self):
        self.city.session["nextTrafficScene"] = self.city.bridge_scene = "other-bridge.2"
        blocked = self.run_traffic(op="TC2")
        self.assertEqual((blocked["code"], blocked["sent"]), ("PREVIEW_UNAVAILABLE", 0), blocked)
        self.assertFalse(self.city.posts)
        self.assertIn("TC2", self.verify()["unverifiable"])

    def test_a_proposal_generated_on_the_wrong_load_or_a_future_frame_does_not_compile(self):
        target = self.dir / "work-orders" / "plan-a-p1.json"
        original = target.read_bytes()
        for bad in ({"scene": "different-bridge.2"}, {"sessionGuid": "other-city"},
                    {"loadGeneration": 3}, {"frame": self.city.frame + 1}):
            with self.subTest(bad=bad):
                forged = {**SIGNAL, "configuration_source": {**SIGNAL["configuration_source"], **bad}}
                self.write_plan(self.small_plan(synthetic=False, traffic_controls=[LANE, forged]))
                with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"):
                    self.compile()
                self.assertEqual(target.read_bytes(), original)
                self.assertFalse(self.city.posts)

    def test_same_phase_alias_does_not_resend_an_unresolved_control(self):
        alias = {**LANE, "id": "TC3"}
        self.write_plan(self.small_plan(synthetic=False, traffic_controls=[LANE, SIGNAL, alias]))
        self.compile()

        self.lose_the_write_reply(committed=True, undo_lost=True, unreadable=True)
        self.assertEqual(self.run_traffic()["code"], "STEP_UNKNOWN")
        second = self.run_traffic(op="TC3")
        self.assertEqual((second["code"], second["sent"]), ("STEP_UNKNOWN", 0), second)
        self.assertEqual(len(self.writes()), 1)

    def test_renamed_unknown_control_is_preserved_and_cannot_send_again(self):
        self.lose_the_write_reply(committed=True, undo_lost=True, unreadable=True)
        self.assertEqual(self.run_traffic()["code"], "STEP_UNKNOWN")
        rewritten = {**LANE, "id": "TC3", "changes": {**CHANGE, "enabled": False}}
        self.write_plan(self.small_plan(synthetic=False, traffic_controls=[rewritten, SIGNAL]))
        self.recompile()
        self.assertEqual([s["op_id"] for s in self.order()["orphaned"]], ["TC1@r1"])
        second = self.run_traffic(op="TC3")
        self.assertEqual((second["code"], second["sent"]), ("STEP_UNKNOWN", 0), second)
        self.assertEqual(len(self.writes()), 1)

    def test_same_logical_unknown_control_cannot_be_reissued_with_new_native_versions(self):
        self.lose_the_write_reply(committed=True, undo_lost=True, unreadable=True)
        self.assertEqual(self.run_traffic()["code"], "STEP_UNKNOWN")
        rewritten = {**LANE, "node": "9888:5", "changes": {**CHANGE, "fromEdge": "611:3", "toEdge": "612:2"}}
        self.write_plan(self.small_plan(synthetic=False, traffic_controls=[rewritten, SIGNAL]))
        self.recompile()
        self.assertEqual([step["op_id"] for step in self.order()["orphaned"]], ["TC1@r1"])
        result = self.run_traffic()
        self.assertEqual(("STEP_UNKNOWN", 0, ["TC1@r1"]),
                         (result["code"], result["sent"], result["reason"]["previous_controls"]), result)
        self.assertEqual(1, len(self.writes()))

    def test_reordering_traffic_collection_does_not_reorder_work_at_a_shared_target(self):
        second = {**LANE, "id": "TC3", "changes": {**CHANGE, "enabled": False}}
        one = self.small_plan(traffic_controls=[LANE, second])
        two = {**one, "traffic_controls": [second, LANE]}
        self.assertEqual(consultation.phase_digest(one, 1), consultation.phase_digest(two, 1))
        self.assertEqual(city_plan.frozen_differences(one, two, [1]), [])
        self.assertEqual(pe._plan_steps(one, 1), pe._plan_steps(two, 1))

    def test_live_dto_saved_lane_and_effective_timing_are_distinct(self):
        lane = {"control": "lanes", "node": NODE, "changes": {**CHANGE, "enabled": False}}
        data = self.city.observation("lanes")
        data["trafficSavedConnections"] = [{"fromEdge": "611:2", "fromLane": 0, "targets": [
            {"edge": "612:1", "lane": 1, "pathMethodMask": 16386, "unsafeConnection": True}]}]
        self.assertEqual(traffic_execute.control_state({"status": "OK", "data": data}, lane), "missing")
        data["trafficSavedConnections"][0]["targets"] = []
        self.assertEqual(traffic_execute.control_state({"status": "OK", "data": data}, lane), "built")
        data["trafficSavedConnections"][0]["targets"] = [{"edge": "612:1", "lane": 1}]
        self.assertIsNone(traffic_execute.control_state({"status": "OK", "data": data}, lane))
        signal = {"control": "signals", "node": NODE,
                  "changes": {"operation": "phaseTiming", "phase": 1, "durationSteps": 24}}
        reading = {"status": "OK", "data": {"configuration": {"phaseBufferPresent": True, "pattern": "ProtectedTurns",
                   "phases": [{"phase": 1, "maximumSteps": 24, "effectiveGreenSteps": 20, "clearanceSteps": 4}]}}}
        self.assertEqual(traffic_execute.control_state(reading, signal), "built")
        signal["changes"]["durationSteps"] = 20
        self.assertEqual(traffic_execute.control_state(reading, signal), "missing")
        reading["status"] = "READBACK_UNVERIFIED"
        self.assertIsNone(traffic_execute.control_state(reading, signal))

    def test_legacy_hash_approvals_and_steps_are_unchanged_without_traffic_collection(self):
        legacy = self.small_plan()
        old_sha = hashlib.sha256(json.dumps({k: v for k, v in legacy.items() if k not in ("run_id", "revision")},
                                           ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        old_steps = pe._plan_steps(legacy, 1)
        old_phase = consultation.phase_digest(legacy, 1)
        approved = city_plan.approve(legacy, [1], "mayor", "record")
        self.assertEqual((approved["plan_sha256"], city_plan.check_approval(legacy, approved, 1)), (old_sha, None))
        with_controls = {**legacy, "traffic_controls": [LANE]}
        self.assertIsNotNone(city_plan.check_approval(with_controls, approved, 1))
        self.assertNotEqual(old_phase, consultation.phase_digest(with_controls, 1))
        self.assertEqual(old_steps, [s for s in pe._plan_steps(with_controls, 1) if s["op_id"] != "TC1"])
        self.assertTrue(city_plan.frozen_differences(legacy, with_controls, [1]))
        self.assertEqual(plan_parts.owner("traffic_controls", LANE), plan_parts.TRAFFIC)


if __name__ == "__main__":
    unittest.main()
