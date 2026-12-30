"""Scoped unsafe U-turn removal through the real offline construction entry points."""
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import traffic_control_draft as draft
import traffic_execute as traffic
import traffic_rules
import test_traffic_offline_chain as chain
import test_traffic_execute as existing


NODE = "502:3"


class AuthorizedRightCity(chain.SameRootTrafficReplay):
    def __init__(self):
        super().__init__()
        before = self.native_rows[NODE]
        left, right = before["connections"]
        right["turn"] = "right"
        source = left["from"]
        source_lane = before["lanes"][0]
        uturn_target = {"edge": source["edge"], "lane": 4}
        before["lanes"].append({
            **source_lane, **uturn_target, "laneEntity": "2204:1",
            "incoming": False, "outgoing": True, "lateralOrderIncoming": None, "lateralOrderOutgoing": 1,
        })
        uturn = {"from": source, "to": uturn_target, "turn": "uturn", "forbidden": False, "unsafeConnection": True,
                 "laneEntity": "2215:1", "path": [[-3.0, 0.0], [-2.0, 1.0], [-3.0, 2.0]],
                 "pathMethodMask": traffic_rules.SHARED, "nativePriority": "default", "hasTrafficSignal": False}
        before["connections"].append(uturn)

        def binding(row):
            return {**row["to"], "laneEntity": row["laneEntity"], "path": row["path"]}

        self.change = {"kind": "turn", "fromEdge": source["edge"], "fromLane": source["lane"], "turn": "right",
                       "approvedUnsafeRemoval": {"node": NODE, "sourceLane": source_lane["laneEntity"],
                                                 "keep": binding(right), "left": binding(left), "unsafeUturn": binding(uturn)}}
        self.expected[NODE] = ("lanes", self.change)

    def right_only(self):
        before = self.native_rows[NODE]
        return traffic_rules.write(before, self.change, traffic_rules.plan(before, self.change))


class AuthorizedRightTests(existing.ExecutorCase):
    order_path = chain.SameRootOfflineTrafficChain.order_path
    _traffic_lock = chain.SameRootOfflineTrafficChain._traffic_lock
    _rollback = chain.SameRootOfflineTrafficChain._rollback
    _protected_rows = chain.SameRootOfflineTrafficChain._protected_rows
    _write = staticmethod(chain.OfflineTrafficChain._write)
    report = {}

    def _draft(self, change):
        packet = self.city.get("/next/traffic/lanes", {"node": NODE})
        self._write(self.dir / "right.json", packet)
        case = {"id": "APPROVED-RIGHT", "phase": 1, "node": NODE, "changes": change, "observation": "right.json"}
        plan = self.small_plan(synthetic=False)
        candidate = draft.make_draft(plan, self.plan_path, {"schema_version": 1, "cases": [case]}, self.dir / "cases.json")
        plan.update(candidate["part"]["set"])
        return plan, candidate

    def test_only_explicitly_bound_three_movements_allow_the_test_right_turn(self):
        self.city = AuthorizedRightCity()
        plan, candidate = self._draft(self.city.change)
        witness = candidate["cases"][0]["difference"]
        self.assertEqual({"left", "right", "uturn"}, {row["turn"] for row in witness["before"]["effectiveConnections"]})
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)
        execute = lambda: chain.SameRootOfflineTrafficChain._run_case(self, "APPROVED-RIGHT")
        result = execute()
        self.assertEqual(("PHASE_PARTIAL", 1), (result["code"], result["sent"]), result)
        self.assertEqual(0, execute()["sent"])
        self.assertEqual(1, len(self.city.formal()))
        self.assertEqual(["right"], [row["turn"] for row in self.city.native_rows[NODE]["connections"]])
        self.assertEqual(self.protected_saves, self._protected_rows())

    def test_already_right_shaped_different_source_does_not_complete_without_dispatch(self):
        self.city = AuthorizedRightCity()
        plan, _ = self._draft(self.city.change)
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)
        current = self.city.right_only()
        current["lanes"][0]["laneEntity"] = "2200:999"
        self.city.native_rows[NODE] = current
        result = chain.SameRootOfflineTrafficChain._run_case(self, "APPROVED-RIGHT")
        self.assertEqual(("PREVIEW_UNAVAILABLE", 0), (result["code"], result["sent"]), result)
        step = next(step for step in self.order()["steps"] if step["op_id"] == "APPROVED-RIGHT")
        self.assertEqual("pending", step["state"])
        self.assertFalse(self.city.formal())

    def test_new_source_version_is_read_only_after_a_verified_original_dispatch(self):
        self.city = AuthorizedRightCity()
        plan, _ = self._draft(self.city.change)
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)
        def renumbered(kind, params):
            def change(row):
                row["lanes"][0]["laneEntity"] = "2200:999"
                return row
            return self.city.commit(kind, params, change)
        self.city.after_dispatch = renumbered
        result = chain.SameRootOfflineTrafficChain._run_case(self, "APPROVED-RIGHT")
        self.assertEqual(("PHASE_PARTIAL", 1), (result["code"], result["sent"]), result)
        self.assertEqual(1, len(self.city.formal()))

    def test_verify_cannot_reuse_preview_from_before_a_zero_send_observation(self):
        self.city = AuthorizedRightCity()
        plan, _ = self._draft(self.city.change)
        self.start(plan)
        chain.SameRootOfflineTrafficChain._baseline(self)
        order = self.order()
        step = next(step for step in order["steps"] if step["op_id"] == "APPROVED-RIGHT")
        old_preview = self.city.post("/build/preview/traffic/lanes", {
            **step["params"], "scene": self.city.bridge_scene,
        })
        step["result"]["traffic_preview"] = {"body": old_preview}
        self._write(self.order_path, order)
        self.city.native_rows[NODE] = self.city.right_only()
        result = chain.SameRootOfflineTrafficChain._run_case(self, "APPROVED-RIGHT")
        self.assertEqual(0, result["sent"])
        step = next(step for step in self.order()["steps"] if step["op_id"] == "APPROVED-RIGHT")
        self.assertEqual(("ok", 0, "observed_existing"),
                         (step["state"], step["attempts"], step["result"]["traffic_readback"]["found"]))
        self.city.native_rows[NODE]["lanes"][0]["laneEntity"] = "2200:999"
        result = self.verify()
        self.assertNotIn("APPROVED-RIGHT", result["built"])
        self.assertFalse(self.city.formal())

    def test_changed_native_path_and_wrong_version_cannot_form_the_authorized_request(self):
        self.city = AuthorizedRightCity()
        for field, value in (("laneEntity", "2215:2"), ("path", [[-3.0, 0.0], [-2.0, 1.2], [-3.0, 2.0]])):
            with self.subTest(field=field):
                wrong = deepcopy(self.city.change)
                wrong["approvedUnsafeRemoval"]["unsafeUturn"][field] = value
                with self.assertRaisesRegex(ValueError, "LANE_OBSERVATION_UNVERIFIED"):
                    self._draft(wrong)
        self.assertFalse(self.city.formal())

    def test_old_approval_or_other_isolation_mode_cannot_gain_the_exception(self):
        self.city = AuthorizedRightCity()
        self._draft(self.city.change)
        record = {"node": NODE, "kind": "lanes", "changes": self.city.change}
        self.assertFalse(traffic.valid_plan_control(record))
        fake_scene = traffic.Scene(chain.SCENE, self.city.frame, 2, self.city.session["sessionGuid"], traffic.ISOLATED_PROFILE)
        expect = {"node": NODE, "control": "lanes", "changes": self.city.change, "isolated_test": True}
        body = {"schema": 1, "node": NODE, "kind": "lanes", "scene": fake_scene.token, "frame": fake_scene.frame,
                "loadGeneration": 2, "sessionGuid": fake_scene.session_guid, "runtimeProfile": traffic.ISOLATED_PROFILE,
                "isolatedStorage": True, "state": "pass", "cleanupVerified": True, "applied": False,
                "previewKind": "configuration_diff", "status": "CONFIGURATION_DIFF_VERIFIED", "previewToken": "opaque-fixture",
                "data": {}}
        self.assertIsNone(traffic.preview_token(200, body, expect, fake_scene))
