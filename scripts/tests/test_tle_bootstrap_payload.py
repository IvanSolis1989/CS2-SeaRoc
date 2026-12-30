"""First TLE setup through saved observation, real planner and injected bridge."""
import copy
import json

import test_traffic_execute as existing
import test_traffic_offline_chain as chain
import traffic_control_draft as draft
import traffic_execute as traffic
from test_traffic_control_draft import GENERATED, IMPACT
from test_traffic_execute import NODE


CHANGE = {"operation": traffic.TLE_BOOTSTRAP}
SELECTION = {"patternFlags": 16, "pattern": "PermittedTurns", "mode": 4294967295,
             "pedestrianMode": "WithTraffic"}
DIFF = {"operation": traffic.TLE_BOOTSTRAP, "nativeDryRun": False, "before": None,
        "proposed": SELECTION, "impact": IMPACT,
        "beforeGenerated": {"source": "native_mod_default", "groupCount": 2,
                            "effectiveDefault": {"pattern": "Vanilla", "pedestrianMode": "WithTraffic",
                                                 "turnOnRed": False},
                            "nativeLanes": [
                                {"lane": IMPACT["lanes"][0], "role": "Vehicle", "signalMask": 2, "nativeYieldMask": 0},
                                {"lane": IMPACT["lanes"][1], "role": "Crosswalk", "signalMask": 1, "nativeYieldMask": 0}],
                            "existingPatternPlan": None}}


class BootstrapCity(chain.SameRootTrafficReplay):
    def __init__(self):
        super().__init__()
        self.drop_movement = False
        original = {"configuration": None, "phaseConfiguration": None, "generatedPhasePlan": None,
                    "coordination": None, "phaseProposals": [], "phaseImpact": IMPACT,
                    "bootstrapProposal": copy.deepcopy(DIFF)}
        applied = {"configuration": SELECTION, "phaseConfiguration": SELECTION, "coordination": None,
                   "phaseImpact": IMPACT, "generatedPhasePlan": copy.deepcopy(GENERATED)}
        self.native_rows[NODE], self.signal_results[NODE] = original, applied
        self.expected[NODE] = ("signals", CHANGE)

    def commit(self, kind, params, change_result=None):
        def lose_one(row):
            row["generatedPhasePlan"]["movements"].pop()
            return row
        return super().commit(kind, params, lose_one if self.drop_movement else change_result)


class BootstrapExecutionTests(existing.ExecutorCase):
    order_path = chain.SameRootOfflineTrafficChain.order_path
    _traffic_lock = chain.SameRootOfflineTrafficChain._traffic_lock
    _rollback = chain.SameRootOfflineTrafficChain._rollback
    _protected_rows = chain.SameRootOfflineTrafficChain._protected_rows
    _write = staticmethod(chain.OfflineTrafficChain._write)
    report = {}

    def prepare(self):
        self.city = BootstrapCity()
        case = {"id": "INIT", "phase": 1, "node": NODE, "changes": CHANGE, "observation": "initial.json"}
        observation = self.city.get("/next/traffic/signals", {"node": NODE})
        (self.dir / "initial.json").write_text(json.dumps(observation), encoding="utf-8")
        plan = self.small_plan(synthetic=False)
        made = draft.make_draft(plan, self.plan_path, {"schema_version": 1, "cases": [case]}, self.dir / "cases.json")
        plan.update(made["part"]["set"])
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)
        return plan["traffic_controls"][0]

    def execute(self):
        return chain.SameRootOfflineTrafficChain._run_case(self, "INIT")

    def test_normal_compile_dispatch_once_and_confirm_from_native_generated_movements(self):
        entry = self.prepare()
        self.assertEqual(entry["configuration_diff"], DIFF)
        self.assertTrue(traffic.isolated_save_required(traffic.plan_step(entry)))
        first = self.execute()
        self.assertEqual((first["code"], first["sent"]), ("PHASE_PARTIAL", 1), first)
        self.assertEqual("built", next(step for step in self.order()["steps"]
                                       if step["op_id"] == "INIT")["result"]["traffic_readback"]["found"])
        self.assertEqual(self.execute()["sent"], 0)
        self.assertEqual(len(self.city.formal()), 1)
        self.assertFalse(self.lock_path.exists())

    def test_manually_present_first_preset_is_not_a_new_dispatch(self):
        self.prepare()
        self.city.native_rows[NODE] = copy.deepcopy(self.city.signal_results[NODE])
        result = self.execute()
        self.assertEqual(0, result["sent"])
        step = next(step for step in self.order()["steps"] if step["op_id"] == "INIT")
        self.assertEqual(0, step["attempts"])
        self.assertEqual("observed_existing", step["result"]["traffic_readback"]["found"])
        self.assertFalse(step["result"]["traffic_readback"]["applied_in_this_run"])
        self.assertFalse(self.city.formal())

    def test_same_root_formal_profile_never_dispatches(self):
        self.prepare()
        self.city.session["trafficRuntimeProfile"] = None
        result = self.execute()
        self.assertEqual((result["code"], result["sent"]), ("PREVIEW_UNAVAILABLE", 0), result)
        self.assertFalse(self.city.posts)

    def test_success_ack_without_full_native_generation_is_undone_to_no_configuration(self):
        self.prepare()
        self.city.drop_movement = True
        first = self.execute()
        self.assertEqual((first["code"], first["sent"]), ("TRAFFIC_NOT_EFFECTIVE", 1), first)
        self.assertEqual(["/build/traffic/signals", "/build/traffic/signals/undo"], [path for path, _ in self.city.formal()])
        self.assertIsNone(self.city.native_rows[NODE]["phaseConfiguration"])
        self.assertIsNone(self.city.native_rows[NODE]["generatedPhasePlan"])
        self.city.drop_movement = False
        self.assertEqual(self.execute()["sent"], 1)

    def test_bootstrap_requires_the_observed_native_source_and_movement_kind_when_known(self):
        applied = BootstrapCity().signal_results[NODE]
        approved = copy.deepcopy(DIFF)
        generated = applied["generatedPhasePlan"]
        approved["beforeGenerated"]["existingPatternPlan"] = {
            "movements": copy.deepcopy(generated["movements"]), "timings": copy.deepcopy(generated["timings"])}
        expect = {"control": "signals", "changes": CHANGE, "isolated_test": True, "configuration_diff": approved}
        self.assertEqual("built", traffic.control_state({"status": "OK", "data": applied}, expect))
        for field, wrong in (("kind", "KerbTurn"), ("sourceLane", {"index": 711, "version": 2})):
            changed = copy.deepcopy(applied)
            changed["generatedPhasePlan"]["movements"][0][field] = wrong
            self.assertIsNone(traffic.control_state({"status": "OK", "data": changed}, expect))

    def test_draft_refuses_group_existing_configuration_and_nonordinary_defaults(self):
        entry = self.prepare()
        pure = self.city.get("/next/traffic/signals", {"node": NODE})
        self.assertFalse(traffic.valid_plan_control({**entry, "isolated_test": False}))
        for field, value in (("coordination", {}), ("configuration", SELECTION), ("phaseConfiguration", SELECTION)):
            changed = copy.deepcopy(pure)
            changed["data"][field] = value
            self.assertIsNone(traffic.signal_test_proposal(changed, NODE, CHANGE))
        changed = copy.deepcopy(pure)
        changed["data"]["bootstrapProposal"]["beforeGenerated"]["effectiveDefault"]["pedestrianMode"] = "Exclusive"
        self.assertIsNone(traffic.signal_test_proposal(changed, NODE, CHANGE))
        self.assertFalse(traffic.isolated_change("signals", {**CHANGE, "enabled": True}))
