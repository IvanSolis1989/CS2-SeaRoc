"""Exercise postchecks using the formal runner and the guarded synthetic bridge."""
from __future__ import annotations

from copy import deepcopy
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from test_local_traffic_run import RunFixture, evidence_fixture, local
from test_local_traffic_observe import entity
from test_road_utility_evidence import native_readback

import local_traffic_finalize as closing


def attachment_buffers(building, taps):
    buildings = [{"entity": building, "bound": True}]
    nodes = [{"entity": tap, "position": {"x": 20.0 * offset, "y": 0.0, "z": 0.0},
              "curvePosition": 0.2 * offset, "bindings": None} for offset, tap in enumerate(taps, 1)]
    return {kind: {"complete": True, "reason": None, "count": len(items), "items": items}
            for kind, items in (("roadBuildings", buildings), ("roadPhysicalTaps", nodes))}


class FinalizeTests(RunFixture):
    def sent_with_proof(self, *, drop_reply=False):
        self.game.drop_reply = drop_reply
        result = self.execute()
        self.assertEqual(result["code"], "UTILITY_POSTCHECK_REQUIRED", result)
        describe = self.finish(None)
        self.assertEqual(describe["code"], "UTILITY_POSTCHECK_TEMPLATE", describe)
        self.utility_observation_input = describe.get("utility_observation_input")
        proof = describe["evidence_template"]
        for name, check in proof["checks"].items():
            check.update(continuous=True, preserved=True)
            check["source"].update(checked_by="独立现场核对人", reference=f"修后核验记录：{name}")
            check["proof"]["detail"] = "在暂停现场沿该网络逐端查证实接，原有两端均连续且保持供给"
        self.post_path = self.root / "post.json"
        evidence_fixture.write(self.post_path, proof)
        return proof

    def finish(self, post_path, *, transport=None, utility_observation_path=None):
        roads_posts = self.sent_routes
        bridge = self.game if transport is None else transport
        result = closing.finalize(*self.inputs, post_path, transport=bridge,
                                  utility_observation_path=utility_observation_path)
        self.assertEqual(self.sent_routes, roads_posts)
        self.assertFalse(self.lock_path.exists())
        return result

    def reject_unchanged(self, code=None, *, transport=None, utility_observation_path=None):
        before = self.fixture.wo.read_bytes()
        result = self.finish(self.post_path, transport=transport, utility_observation_path=utility_observation_path)
        self.assertFalse(result["ok"], result)
        if code is not None:
            self.assertEqual(result["code"], code, result)
        self.assertEqual(self.fixture.wo.read_bytes(), before)
        self.assertEqual(self.saved_step["state"], "unknown")
        return result

    def native_post_observation(self, *, connected=True, attachments=None):
        trace = self.saved_step["result"]["local_traffic"]
        native = native_readback(trace["after"], connected=connected)
        native["road"]["prefabEntity"] = trace["preview"]["body"]["roadUtilityStructure"]["targetPrefab"]
        if attachments is not None:
            native["attachments"].update(attachments)

        def transport(**request):
            url = urlsplit(request["url"])
            if url.path == "/city/road-utility-evidence":
                self.assertEqual(request["method"], "GET")
                self.assertEqual(parse_qs(url.query), {key: [str(value)] for key, value in native["road"]["entity"].items()})
                return {"status": 200, "body": json.dumps(native)}
            return self.game(**request)

        read = closing.pe._Bridge("snapshot-analyst", None, transport).read
        observation = local.observe.observe(read, **self.utility_observation_input, after=True, utility_read=read)
        self.assertEqual(observation["status"], "OBSERVED", observation)
        self.assertEqual(observation["road_utility_observation"], native)
        path = self.root / "after-utility.json"
        evidence_fixture.write(path, observation)
        return path, observation

    def test_native_finalize_retains_manual_checks_and_analyst_original(self):
        self.use_native_utility()
        proof = self.sent_with_proof()
        self.assertTrue(all("attachments" not in check["proof"] for check in proof["checks"].values()))
        trace = self.saved_step["result"]["local_traffic"]
        self.assertEqual(proof["scope"]["road_after"], trace["after"]["observed_road"]["road"])
        self.assertEqual(proof["scope"]["session"], trace["after"]["session"])
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        self.reject_unchanged("UTILITY_POSTCHECK_READBACK_REQUIRED", transport=never_call)
        path, observation = self.native_post_observation()

        missing = deepcopy(proof)
        missing["checks"].pop("sewage")
        evidence_fixture.write(self.post_path, missing)
        self.reject_unchanged("UTILITY_POSTCHECK_EVIDENCE_INVALID", transport=never_call, utility_observation_path=path)
        evidence_fixture.write(self.post_path, proof)
        water = self.game.scene.facts["sections"]["water"]["data"]
        water["buildingsWithSewageBackup"] = 1
        self.reject_unchanged("LOCAL_STOP_LINE", utility_observation_path=path)
        water["buildingsWithSewageBackup"] = 0
        original_instigator = self.game.instigator
        self.game.instigator = "33333333-3333-3333-3333-333333333333"
        self.reject_unchanged("LOCAL_UTILITY_OBSERVATION_CHANGED", utility_observation_path=path)
        self.game.instigator = original_instigator
        self.game.gets.clear()
        closed = self.finish(self.post_path, utility_observation_path=path)
        self.assertEqual(closed["code"], "LOCAL_TRAFFIC_DONE", closed)
        self.assertEqual(self.saved_step["attempts"], 1)
        self.assertNotIn("/city/road-utility-evidence", {route for route, _ in self.game.gets})
        verified = self.saved_step["result"]["utility_postcheck"]
        self.assertEqual(verified["utility_observation"], observation)
        self.assertEqual(verified["evidence"], proof)
        raw = verified["utility_observation"]["road_utility_observation"]
        self.assertEqual(raw["solverFreshness"]["status"], "UNOBSERVABLE")
        self.assertEqual(raw["preservation"]["status"], "UNOBSERVABLE")

    def test_candidate_finalize_rechecks_impact_scope_and_readback_version(self):
        self.use_native_utility(bridge_version=closing.road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSION)
        proof = self.sent_with_proof()
        self.assertTrue(all(check["proof"]["attachments"] == [] for check in proof["checks"].values()))
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        self.reject_unchanged("UTILITY_POSTCHECK_READBACK_REQUIRED", transport=never_call)
        path, observation = self.native_post_observation()

        original_order = self.fixture.wo.read_bytes()
        changed_order = json.loads(original_order)
        changed_trace = changed_order["steps"][0]["result"]
        impact = changed_trace["local_traffic"]["preview"]["body"]["result"]["roadReplaceImpact"]
        impact["entries"][1]["originalOwner"]["index"] += 1
        changed_trace["trace_sha256"] = local.trace_digest(changed_trace)
        evidence_fixture.write(self.fixture.wo, changed_order)
        self.reject_unchanged("LOCAL_PREVIEW_INVALID", transport=never_call, utility_observation_path=path)
        self.fixture.wo.write_bytes(original_order)

        earlier = deepcopy(observation)
        earlier["road_utility_observation"]["bridgeVersion"] = closing.road_utility_evidence.BRIDGE_VERSION
        evidence_fixture.write(path, earlier)
        self.reject_unchanged("UTILITY_POSTCHECK_READBACK_INVALID", transport=never_call, utility_observation_path=path)
        evidence_fixture.write(path, observation)
        result = self.finish(self.post_path, utility_observation_path=path)
        self.assertEqual(result["code"], "LOCAL_TRAFFIC_DONE", result)

    def test_joint_bridge_attachment_postcheck_requires_independent_proof_and_exact_correspondence(self):
        before = self.use_native_utility(bridge_version=closing.road_utility_evidence.HUB_JOINT_BRIDGE_VERSION)
        building, tap, other_tap = entity(901), entity(902), entity(903)
        rebuilt, other_rebuilt = {**tap, "version": 2}, entity(904)
        before["road_utility_observation"]["attachments"].update(attachment_buffers(building, (tap, other_tap)))
        for network, check in self.fixture.evidence["continuity"].items():
            check["proof"]["attachments"] = [
                {"kind": kind, "entity": ref, "status": "NOT_APPLICABLE" if ref == other_tap else "PRESERVED",
                 "reference": f"施工前台账 {network} {ref['index']}", "detail": f"原现场接入逐项核对 {ref['index']}"}
                for kind, ref in (("roadBuildings", building), ("roadPhysicalTaps", tap), ("roadPhysicalTaps", other_tap))
            ]
        self.fixture.evidence["continuity"]["metadata"] = {"note": "三网附属对象按同一现场记录"}
        self.write_scope()
        proof = self.sent_with_proof()
        path, observation = self.native_post_observation(attachments=attachment_buffers(building, (rebuilt, other_rebuilt)))
        for network, check in proof["checks"].items():
            original = self.fixture.evidence["continuity"][network]["proof"]["attachments"]
            for row, old, current in zip(check["proof"]["attachments"], original, (building, rebuilt, other_rebuilt), strict=True):
                self.assertEqual(row, {"kind": old["kind"], "entity": old["entity"], "current_entity": old["entity"],
                                       "status": None, "reference": "", "detail": ""})
                row.update(current_entity=current, status=old["status"], reference=f"施工后册 {network} {current['index']}",
                           detail=f"按原接点逐项核对实际接入 {current['index']}:{current['version']}")

        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        for case in ("missing_tap", "wrong_status", "reused_reference", "different_mapping"):
            with self.subTest(case=case):
                changed = deepcopy(proof)
                water = changed["checks"]["water"]["proof"]["attachments"]
                if case == "missing_tap":
                    water.pop()
                elif case == "wrong_status":
                    water[2]["status"] = "PRESERVED"
                elif case == "reused_reference":
                    water[1]["reference"] = self.fixture.evidence["continuity"]["water"]["proof"]["attachments"][1]["reference"]
                else:
                    water[1]["current_entity"], water[2]["current_entity"] = other_rebuilt, rebuilt
                evidence_fixture.write(self.post_path, changed)
                self.reject_unchanged("UTILITY_POSTCHECK_EVIDENCE_INVALID", transport=never_call, utility_observation_path=path)

        evidence_fixture.write(self.post_path, proof)
        incomplete = deepcopy(observation)
        incomplete["road_utility_observation"]["attachments"]["roadPhysicalTaps"]["complete"] = False
        evidence_fixture.write(path, incomplete)
        self.reject_unchanged("UTILITY_POSTCHECK_READBACK_INVALID", transport=never_call, utility_observation_path=path)

        old_version = deepcopy(observation)
        old_version["road_utility_observation"]["bridgeVersion"] = closing.road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSION
        evidence_fixture.write(path, old_version)
        self.reject_unchanged("UTILITY_POSTCHECK_READBACK_INVALID", transport=never_call, utility_observation_path=path)

        missing = deepcopy(observation)
        missing["road_utility_observation"]["attachments"].update(attachment_buffers(building, (rebuilt,)))
        evidence_fixture.write(path, missing)
        self.reject_unchanged("UTILITY_POSTCHECK_EVIDENCE_INVALID", transport=never_call, utility_observation_path=path)

        relocated = deepcopy(observation)
        new_building = {**building, "version": 2}
        relocated["road_utility_observation"]["attachments"]["roadBuildings"]["items"][0]["entity"] = new_building
        changed = deepcopy(proof)
        for check in changed["checks"].values():
            check["proof"]["attachments"][0]["current_entity"] = new_building
        evidence_fixture.write(self.post_path, changed)
        evidence_fixture.write(path, relocated)
        self.reject_unchanged("UTILITY_POSTCHECK_EVIDENCE_INVALID", transport=never_call, utility_observation_path=path)

        evidence_fixture.write(self.post_path, proof)
        evidence_fixture.write(path, observation)
        result = self.finish(self.post_path, utility_observation_path=path)
        self.assertEqual(result["code"], "LOCAL_TRAFFIC_DONE", result)
        self.assertEqual(self.saved_step["result"]["utility_postcheck"]["evidence"], proof)
        self.assertEqual(self.saved_step["result"]["utility_postcheck"]["utility_observation"], observation)

    def test_finalize_rejects_unknown_bridge_before_live_readback(self):
        self.sent_with_proof()
        version = "0.9.0-searoc.11"
        self.fixture.evidence["bridge_version"] = version
        self.write_scope()
        order = json.loads(self.fixture.wo.read_bytes())
        result = order["steps"][0]["result"]
        trace = result["local_traffic"]
        trace["admission_sha256"] = json.loads(self.receipt_file.read_bytes())["sha256"]
        for phase in ("before", "after"):
            trace[phase]["bridge_version"] = version
        result["trace_sha256"] = local.trace_digest(result)
        evidence_fixture.write(self.fixture.wo, order)
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        self.reject_unchanged("LOCAL_VERSION_UNSUPPORTED", transport=never_call)

    def test_native_finalize_rejects_prework_packet_and_mismatched_edit_or_ordered_endpoint(self):
        self.use_native_utility()
        self.sent_with_proof()
        path, observation = self.native_post_observation()
        original = self.saved_step["result"]["local_traffic"]["before"]
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        for case in ("before_observation", "before_packet", "entity_version", "prefab_entity", "ordered_nodes",
                     "load", "frame", "native_edit", "reciprocal_edges"):
            with self.subTest(case=case):
                changed = deepcopy(observation)
                native = changed["road_utility_observation"]
                if case == "before_observation":
                    changed["after"] = False
                elif case == "before_packet":
                    changed["road_utility_observation"] = native_readback(original, connected=True)
                elif case == "entity_version":
                    native["road"]["entity"]["version"] += 1
                elif case == "prefab_entity":
                    native["road"]["prefabEntity"]["version"] += 1
                elif case == "ordered_nodes":
                    native["road"]["start"], native["road"]["end"] = native["road"]["end"], native["road"]["start"]
                elif case == "load":
                    changed["session"]["load_generation"] += 1
                elif case == "frame":
                    native["frameIndex"] += 1
                elif case == "native_edit":
                    native["editsSinceCheckpoint"] -= 1
                else:
                    native["networks"]["water"]["end"].update(incidentEdges=[], incidentCount=0)
                evidence_fixture.write(path, changed)
                self.reject_unchanged("UTILITY_POSTCHECK_READBACK_INVALID", transport=never_call, utility_observation_path=path)

    def test_native_finalize_rejects_unconfirmed_network_and_tracks_original_file_changes(self):
        self.use_native_utility()
        self.sent_with_proof()
        path, _ = self.native_post_observation(connected=False)
        never_call = lambda **request: self.fail(f"unexpected request: {request}")
        rejected = self.reject_unchanged("UTILITY_POSTCHECK_NETWORK_UNCONFIRMED", transport=never_call,
                                         utility_observation_path=path)
        self.assertEqual(set(rejected["reason"]), {"electricity", "water", "sewage"})

        path, observation = self.native_post_observation()
        for status, reason in (("DISCONNECTED", "NATIVE_DISCONNECT_FLAG"), ("ADVERSE", "NATIVE_CHANNEL_WARNING")):
            with self.subTest(status=status):
                blocked = deepcopy(observation)
                blocked["road_utility_observation"]["networks"]["water"].update(status=status, reason=reason)
                evidence_fixture.write(path, blocked)
                rejected = self.reject_unchanged("UTILITY_POSTCHECK_NETWORK_UNCONFIRMED", transport=never_call,
                                                 utility_observation_path=path)
                self.assertEqual(rejected["reason"], {"water": {"status": status, "reason": reason}})
        evidence_fixture.write(path, observation)

        def changed(**request):
            observation["road_utility_observation"]["frameIndex"] += 1
            evidence_fixture.write(path, observation)
            return self.game(**request)

        self.reject_unchanged("LOCAL_INPUT_CHANGED", transport=changed, utility_observation_path=path)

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
