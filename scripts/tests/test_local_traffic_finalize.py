"""Exercise postchecks using the formal runner and the guarded synthetic bridge."""
from __future__ import annotations

from copy import deepcopy
import json
import unittest

from test_local_traffic_run import RunFixture, evidence_fixture, local

import local_traffic_finalize as closing


class FinalizeTests(RunFixture):
    def sent_with_proof(self, *, drop_reply=False):
        self.game.drop_reply = drop_reply
        result = self.execute()
        self.assertEqual(result["code"], "UTILITY_POSTCHECK_REQUIRED", result)
        describe = self.finish(None)
        self.assertEqual(describe["code"], "UTILITY_POSTCHECK_TEMPLATE", describe)
        proof = describe["evidence_template"]
        for name, check in proof["checks"].items():
            check.update(continuous=True, preserved=True)
            check["source"].update(checked_by="独立现场核对人", reference=f"修后核验记录：{name}")
            check["proof"]["detail"] = "在暂停现场沿该网络逐端查证实接，原有两端均连续且保持供给"
        self.post_path = self.root / "post.json"
        evidence_fixture.write(self.post_path, proof)
        return proof

    def finish(self, post_path, *, transport=None):
        roads_posts = self.sent_routes
        bridge = self.game if transport is None else transport
        result = closing.finalize(*self.inputs, post_path, transport=bridge)
        self.assertEqual(self.sent_routes, roads_posts)
        self.assertFalse(self.lock_path.exists())
        return result

    def reject_unchanged(self, code=None, *, transport=None):
        before = self.fixture.wo.read_bytes()
        result = self.finish(self.post_path, transport=transport)
        self.assertFalse(result["ok"], result)
        if code is not None:
            self.assertEqual(result["code"], code, result)
        self.assertEqual(self.fixture.wo.read_bytes(), before)
        self.assertEqual(self.saved_step["state"], "unknown")
        return result

    def test_formal_ack_with_manual_utilities_closes_original_without_game_write(self):
        proof = self.sent_with_proof()
        old_result = deepcopy(self.saved_step["result"])
        authorization = {path: path.read_bytes() for path in self.inputs[1:]}
        self.game.gets.clear()
        closed = self.finish(self.post_path)
        self.assertEqual(closed["code"], "LOCAL_TRAFFIC_DONE", closed)
        self.assertEqual(closed["response_status"], "ACKNOWLEDGED")
        self.assertIn("/city/road-graph", {route for route, _ in self.game.gets})
        self.assertEqual(self.saved_step["attempts"], 1)
        self.assertEqual(self.saved_step["state"], "ok")
        final_result = self.saved_step["result"]
        self.assertEqual({key: final_result[key] for key in old_result}, old_result)
        self.assertEqual(final_result["utility_postcheck"]["evidence"], proof)
        self.assertEqual(final_result["utility_postcheck"]["after"]["stop_lines"], dict.fromkeys(local.STOP_LINES, 0))
        self.assertEqual({path: path.read_bytes() for path in self.inputs[1:]}, authorization)
        order_bytes = self.fixture.wo.read_bytes()
        self.assertFalse(self.finish(self.post_path)["ok"])
        self.assertEqual(self.fixture.wo.read_bytes(), order_bytes)

    def test_lost_reply_closes_from_independent_readback_without_inventing_ack(self):
        self.sent_with_proof(drop_reply=True)
        before = self.saved_step["result"]["response"]
        self.assertNotIn("status", before)
        self.game.gets.clear()
        closed = self.finish(self.post_path)
        self.assertEqual(closed["code"], "LOCAL_TRAFFIC_DONE", closed)
        self.assertEqual(closed["response_status"], "NO_ACKNOWLEDGEMENT_SITE_CONFIRMED")
        self.assertEqual(self.saved_step["result"]["response"], before)
        self.assertIn("/build/tools/status", {path for path, _ in self.game.gets})

    def test_missing_reused_unattributed_and_other_site_evidence_stays_unknown(self):
        proof = self.sent_with_proof()
        for case in ("missing", "same_example", "prior_reference", "anonymous", "other_site", "different_connection"):
            with self.subTest(case=case):
                changed = deepcopy(proof)
                water = changed["checks"]["water"]
                if case == "missing":
                    changed["checks"].pop("sewage")
                elif case == "same_example":
                    water["source"]["reference"] = changed["checks"]["electricity"]["source"]["reference"]
                elif case == "prior_reference":
                    water["source"]["reference"] = self.fixture.evidence["continuity"]["water"]["source"]["reference"]
                elif case == "anonymous":
                    water["source"]["checked_by"] = " "
                elif case == "other_site":
                    changed["scope"]["session"]["load_generation"] += 1
                else:
                    water["proof"]["connections"][0] = "另一路上游"
                evidence_fixture.write(self.post_path, changed)
                self.reject_unchanged(transport=lambda **request: self.fail(f"unexpected request: {request}"))

    def test_outdated_or_restored_site_and_changed_junction_stay_unknown(self):
        self.sent_with_proof()
        original = deepcopy(self.game.scene)
        for case in ("frame", "load", "traffic_signal", "utility", "restored", "edit_count", "protected"):
            with self.subTest(case=case):
                self.game.scene = deepcopy(original)
                if case == "frame":
                    self.game.world["frame"] += 1
                elif case == "load":
                    self.game.generation += 1
                elif case == "traffic_signal":
                    self.game.scene.nodes[0]["trafficLights"] ^= True
                elif case == "utility":
                    self.game.scene.facts["sections"]["water"]["data"]["buildingsWithSewageBackup"] = 1
                elif case == "restored":
                    self.game.scene = self.game.site(after=False)
                elif case == "edit_count":
                    self.game.edits += 1
                else:
                    self.game.scene.protected[0]["position"]["x"] += 3
                self.reject_unchanged("LOCAL_STOP_LINE" if case == "utility" else None)
                if case == "frame":
                    self.game.world["frame"] -= 1
                elif case == "load":
                    self.game.generation -= 1
                elif case == "edit_count":
                    self.game.edits -= 1

    def test_damaged_trace_and_unissued_order_are_rejected_before_bridge_request(self):
        initial = self.fixture.wo.read_bytes()
        self.sent_with_proof()
        changed = json.loads(self.fixture.wo.read_bytes())
        changed["steps"][0]["result"]["response"]["body"]["replaced"] = 0
        evidence_fixture.write(self.fixture.wo, changed)
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        self.reject_unchanged("LOCAL_SENT_RECORD_INVALID", transport=never_call)
        self.fixture.wo.write_bytes(initial)
        self.assertFalse(self.finish(self.post_path, transport=never_call)["ok"])
        self.assertEqual(self.fixture.wo.read_bytes(), initial)

    def test_post_evidence_is_preserved_when_it_collides_with_atomic_temp_path(self):
        proof = self.sent_with_proof()
        self.post_path = self.fixture.wo.with_suffix(".tmp")
        evidence_fixture.write(self.post_path, proof)
        before = self.post_path.read_bytes()
        self.reject_unchanged("LOCAL_INPUT_OUTPUT_COLLISION")
        self.assertEqual(self.post_path.read_bytes(), before)

    def test_changed_post_file_during_recheck_is_refused(self):
        proof = self.sent_with_proof()

        def changed(**request):
            if request["method"] == "GET":
                proof["checks"]["sewage"]["preserved"] = False
                evidence_fixture.write(self.post_path, proof)
            return self.game(**request)

        self.reject_unchanged("LOCAL_INPUT_CHANGED", transport=changed)

    def test_lost_reply_no_longer_at_exact_post_edit_count_stays_unknown(self):
        self.sent_with_proof(drop_reply=True)
        self.game.edits += 1
        self.reject_unchanged("LOCAL_RESPONSE_UNCONFIRMED")


if __name__ == "__main__":
    unittest.main()
