"""Offline through the normal plan, approval, lock, baseline, guarded preview and readback path."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import traffic_control_draft as draft
import traffic_execute as traffic
import traffic_rules
import test_traffic_execute as executor_case
from test_traffic_execute import CHANGE, NODE, TrafficCity


LANE_SOURCE, LANE_EXIT = {"edge": "611:2", "lane": 0}, {"edge": "612:1", "lane": 1}
PRIORITY = {"kind": "priority", "edge": "611:2", "lane": 0, "priority": "yield"}
TURN = {"kind": "turn", "fromEdge": "611:2", "fromLane": 0, "turn": "left"}
PROTECTED = {"operation": "protectedTurn", "enabled": True}
PEDESTRIAN = {"operation": "exclusivePedestrian", "enabled": True}
CONFIG = {"patternFlags": 65552, "pattern": "PermittedTurns", "mode": 0, "pedestrianMode": "WithTraffic"}
SELECTIONS = {"protectedTurn": {**CONFIG, "patternFlags": 18, "pattern": "ProtectedTurns", "mode": 4294967295},
              "exclusivePedestrian": {**CONFIG, "pedestrianMode": "Exclusive"}}
IMPACT = {"node": {"index": 501, "version": 3},
          "lanes": [{"index": 771, "version": 1}, {"index": 772, "version": 1}],
          "edges": [{"edge": {"index": 611, "version": 2}, "start": {"index": 501, "version": 3},
                     "end": {"index": 599, "version": 1}}]}
GENERATED = {"groupCount": 2, "pedestrianSignalGroupMask": 0, "nativeInitializationPending": False,
             "protectedLeftProven": False, "exclusivePedestrianProven": False,
             "timings": [{"phase": 1, "maximumSteps": 20, "clearanceSteps": 3},
                         {"phase": 2, "maximumSteps": 20, "clearanceSteps": 4}],
             "movements": [{"lane": IMPACT["lanes"][0], "kind": "CentreTurn", "goMask": 2, "yieldMask": 0, "signalMask": 2,
                            "sourceLane": {"index": 700, "version": 2}, "yieldRespectsPriority": 1, "nativeYieldMask": 0},
                           {"lane": IMPACT["lanes"][1], "kind": "Crosswalk", "goMask": 1, "yieldMask": 0, "signalMask": 1,
                            "sourceLane": None, "yieldRespectsPriority": 0, "nativeYieldMask": 0}]}


class IsolatedAdapterFixture(TrafficCity):
    """An injected bridge fixture with native DTOs. It does not represent game execution."""

    def __init__(self, change):
        super().__init__()
        self.change = change
        self.committed = False
        self.generated_pending = False
        if "operation" not in change:
            junction = self.native_rows[NODE]
            move = {"from": LANE_SOURCE, "to": LANE_EXIT, "forbidden": False, "unsafeConnection": False, "turn": "left",
                    "pathMethodMask": traffic_rules.SHARED, "nativePriority": "default", "hasTrafficSignal": False}
            if change["kind"] == "turn":
                right = {"edge": "613:4", "lane": 1}
                junction["lanes"].append({**junction["lanes"][1], **right})
                junction["connections"] = [move, {**move, "to": right, "turn": "right"}]
            elif change["kind"] == "priority":
                junction["connections"] = [move]

    def observation(self, kind, node=NODE):
        if kind == "signals":
            operation = self.change["operation"]
            selected = SELECTIONS[operation] if self.committed else CONFIG
            generated = copy.deepcopy(GENERATED)
            if self.committed and operation == "protectedTurn":
                generated["protectedLeftProven"] = True
            if self.committed and operation == "exclusivePedestrian":
                generated.update(pedestrianSignalGroupMask=1, exclusivePedestrianProven=True)
            generated["nativeInitializationPending"] = self.generated_pending
            return {"leftHandTraffic": False, "coordination": None, "phaseConfiguration": selected,
                    "phaseProposals": [{"operation": operation, "enabled": True, "proposed": SELECTIONS[operation]}],
                    "phaseImpact": IMPACT, "generatedPhasePlan": generated,
                    "concurrentGreen": []}
        return super().observation(kind, node)

    def post(self, path, payload):
        if "/traffic/signals" not in path:
            return super().post(path, payload)
        self.posts.append((path, payload))
        if "/preview/" in path:
            diff = traffic.signal_test_proposal(self.get("/next/traffic/signals", payload), NODE, self.change)
            return self.envelope("signals", payload, status="CONFIGURATION_DIFF_VERIFIED", previewKind="configuration_diff",
                                 state="pass", previewToken="1" * 32, applied=False, cleanupVerified=True, data=diff)
        written = not path.endswith("/undo")
        if written and self.after_dispatch:
            return self.after_dispatch("signals", payload)
        self.committed = written
        return self._write_reply("signals", payload, "APPLIED_OBSERVED" if written else "UNDONE", written, {
            "reason": None, "phaseInitialization": {"generationNotes": []}})


class IsolatedTrafficExecutionTests(executor_case.ExecutorCase):
    def part_and_work_order(self, control):
        kind = "signals" if "operation" in control else "lanes"
        self.city = IsolatedAdapterFixture(control)
        case = {"id": "TEST", "phase": 1, "node": NODE, "changes": control, "observation": "observation.json"}
        (self.dir / "observation.json").write_text(json.dumps(self.city.get(f"/next/traffic/{kind}", {"node": NODE})), encoding="utf-8")
        plan = self.small_plan(synthetic=False)
        made = draft.make_draft(plan, self.plan_path, {"schema_version": 1, "cases": [case]}, self.dir / "cases.json")
        self.assertEqual(made["status"], "REVIEW_REQUIRED")
        self.assertFalse(made["cases"][0]["send_authorized"])
        plan.update(made["part"]["set"])
        self.start(plan)
        executor_case.TrafficExecutionTests.register_baseline(self)
        return made["part"]["set"]["traffic_controls"][0]

    def execute(self):
        return self.run_order(wanted=lambda step: step["op_id"] == "TEST", max_ops=1)

    def test_five_controls_each_use_normal_entry_points_and_persist_at_most_one_send(self):
        # Separate isolated work-order folders model independent exercises for the five cases.
        for control in (CHANGE, TURN, PRIORITY, PROTECTED, PEDESTRIAN):
            with self.subTest(control=control):
                folder = self.plan_path.parent.parent / ("case-" + control.get("operation", control.get("kind")))
                folder.mkdir()
                (folder / "plans").mkdir()
                original_dir, original_plan = self.dir, self.plan_path
                self.dir, self.plan_path = folder, folder / "plans" / original_plan.name
                try:
                    entry = self.part_and_work_order(control)
                    if "operation" in control:
                        self.assertEqual(entry["configuration_diff"]["proposed"], SELECTIONS[control["operation"]])
                        self.assertEqual(entry["configuration_diff"]["beforeGenerated"], GENERATED)
                    first = self.execute()
                    self.assertEqual((first["code"], first["sent"]), ("PHASE_PARTIAL", 1), first)
                    self.assertIn("TEST", self.verify()["built"])
                    self.assertEqual(self.execute()["sent"], 0)
                    self.assertEqual(len(self.city.formal()), 1)
                    self.assertFalse(self.lock_path.exists())
                finally:
                    self.dir, self.plan_path = original_dir, original_plan

    def test_wrong_profile_at_runtime_and_missing_projection_stay_read_only(self):
        self.part_and_work_order(PROTECTED)
        self.city.session["trafficRuntimeProfile"] = None
        first = self.execute()
        self.assertEqual((first["code"], first["sent"]), ("PREVIEW_UNAVAILABLE", 0), first)
        self.assertFalse(self.city.posts)
        evidence = self.city.get("/next/traffic/signals", {"node": NODE})
        evidence["runtimeProfile"] = traffic.ISOLATED_PROFILE
        evidence["data"].pop("phaseProposals")
        with self.assertRaisesRegex(ValueError, "SIGNAL_DIFFERENCE_UNVERIFIED"):
            draft.review(evidence, {"id": "TEST", "phase": 1, "node": NODE, "changes": PROTECTED}, "source")

    def test_native_ack_with_extra_same_lane_target_is_undone(self):
        self.part_and_work_order(CHANGE)

        def extra_target(kind, payload):
            def add(row):
                target = {"edge": "613:4", "lane": 1}
                row["trafficSavedConnections"][0]["targets"].append(
                    {**target, "pathMethodMask": traffic_rules.SHARED, "unsafeConnection": False})
                row["connections"].append({**row["connections"][0], "to": target, "turn": "right"})
                return row
            return self.city.commit(kind, payload, add)

        self.city.after_dispatch = extra_target
        result = self.execute()
        self.assertEqual((result["code"], result["sent"]), ("TRAFFIC_NOT_EFFECTIVE", 1), result)
        self.assertIn("613:4#1", " ".join(result["reason"]["failures"]))
        self.assertEqual(self.city.native_rows[NODE]["trafficSavedConnections"], [])

    def test_signal_readback_requires_every_native_movement_and_its_yield_mask(self):
        entry = self.part_and_work_order(PROTECTED)
        self.city.committed = True
        expect = traffic.plan_step(entry)["expect"]
        for defect in ("missing_row", "missing_source", "wrong_yield"):
            with self.subTest(defect=defect):
                data = self.city.get("/next/traffic/signals", {"node": NODE})
                rows = data["data"]["generatedPhasePlan"]["movements"]
                if defect == "missing_row":
                    rows.pop()
                elif defect == "missing_source":
                    del rows[1]["sourceLane"]
                else:
                    rows[0]["nativeYieldMask"] = 1
                self.assertIsNone(traffic.control_state(data, expect))

    def test_signal_ack_with_configuration_but_without_generated_result_is_unverified(self):
        self.part_and_work_order(PEDESTRIAN)

        def applied_without_native_generation(kind, payload):
            self.city.committed = True
            self.city.generated_pending = True
            return self.city.envelope(kind, payload, status="APPLIED_OBSERVED", applied=True, cleanupVerified=True, data={})

        self.city.after_dispatch = applied_without_native_generation
        result = self.execute()
        self.assertEqual((result["code"], result["sent"]), ("TRAFFIC_NOT_EFFECTIVE", 1), result)
        self.assertFalse(self.city.committed)
        self.assertNotIn("TEST", self.verify()["built"])


if __name__ == "__main__":
    unittest.main()
