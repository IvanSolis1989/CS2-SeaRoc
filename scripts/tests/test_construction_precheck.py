import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_guard
import construction_precheck as precheck
import rollback_slots
import work_order_lock
from test_definition_evidence import UI_CLEAR, handoff_handshake, native_window, recovered_tool_status, stable_handshake, tool_status, ui_tool_status


class ConstructionPrecheckTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.lock_path = Path(temp) / "work-order.lock"
        self.ledger_path = work_order_lock.ledger_path(self.lock_path)
        self.identity = {"save_id": "city", "synthetic": False, "revision": 119, "run_id": "run", "wo_id": "p104"}
        self.lock = work_order_lock.acquire(lock_path=self.lock_path, **self.identity)
        self.token = self.lock["token"]
        self.guid = "b676006e-85b8-4e23-8a9f-a44f83bbc1d2"
        self.ledger = {"schema_version": 1, "slots": {}, "cities": {
            "city|false": {"session_guid": self.guid, "city_name": "Test City", "revision_floor": 119}},
            "pending": None, "history": []}
        (Path(temp) / "save-profile.json").write_text(json.dumps({
            "save_id": "city", "synthetic": False, "economy_mode": "unlimited"}), encoding="utf-8")
        self.state = {"cityName": "Test City", "cityLoaded": True, "isLoading": False,
                      "session": {"sessionGuid": self.guid, "loadGeneration": 3, "editsSinceCheckpoint": 0,
                                  "loadedFrameIndex": 24561346, "instigatorGuid": None,
                                  "options": {"unlimitedMoney": True}, "lastSave": None,
                                  "lastLoad": {"slot": "test", "guid": self.guid, "startedGeneration": 2}},
                      "simulation": {"paused": False, "selectedSpeed": 4, "effectiveSpeed": 4,
                                     "frameIndex": 24563651, "autoPauseTargetFrame": 0,
                                     "forcedPause": None, "forcedPauseKnown": True}}
        self.after = None
        self.calls = []
        self.ping = {"ok": True, "version": precheck.BRIDGE_VERSION, "isLoading": False, "loadGeneration": 3}
        self.tools = {"activeTool": "DefaultToolSystem",
                      "tools": [{"tool": name, "stage": "Idle", "active": False} for name in sorted(precheck.TOOLS)],
                      "residue": dict.fromkeys(precheck.RESIDUE, 0),
                      **dict.fromkeys(precheck.CLEANUP, False)}
        self.catalog = {"count": 0, "saves": []}

    def transport(self, *, method, url, timeout, **kwargs):
        path = urlsplit(url).path
        self.assertEqual(method, "GET")
        self.assertEqual(timeout, precheck.READ_TIMEOUT_S)
        self.calls.append(path)
        if path == "/state":
            value = self.after if self.calls.count(path) == 2 and self.after is not None else self.state
        else:
            value = {"/ping": self.ping, "/game/saves": self.catalog, "/build/tools/status": self.tools}[path]
        return {"status": 200, "body": json.dumps(value)}

    def check(self, *, paused=False, token=None, transport=None):
        self.ledger_path.write_text(json.dumps(self.ledger), encoding="utf-8")
        before = {path: path.read_bytes() for path in (self.ledger_path, self.lock_path)}
        self.calls.clear()
        report = precheck.check(self.token if token is None else token, require_paused=paused,
                                lock_path=self.lock_path, transport=transport or self.transport)
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        self.assertFalse(report["authorization"])
        self.assertTrue(report["read_only"])
        self.assertGreaterEqual(report["wall_seconds"], 0)
        self.assertEqual([entry["path"] for entry in report["reads"]], self.calls)
        self.assertNotIn(self.token, json.dumps(report, ensure_ascii=False))
        return report

    def codes(self, report):
        return {item["code"] for item in report["checks"]}

    def running_definitions(self, *, count=19, mode="None", scope="SCOPED_PREFLIGHT_REQUIRES_STABLE_PAUSE",
                            updated=0, deleted=0, temporary=0):
        self.ping.update(stable_handshake())
        self.tools["residue"]["definitions"] = count
        observation = self.tools["definitionObservation"] = {
            "status": "OBSERVED_NATIVE_DEFINITION_COMPONENTS", "scopePrecheck": scope,
            "sameFrame": True, "paused": False,
            "defaultTool": {"state": "Default", "applyMode": mode, "stateKnown": True,
                            "applyModeKnown": mode is not None, "lastRaycastFieldKnown": True, "lastRaycastEntity": None},
            "evidence": {"total": count, "updated": updated, "deleted": deleted, "temporary": temporary, "complete": True},
        }
        return observation

    def test_all_clear_while_running_then_stopped_externally(self):
        self.after = copy.deepcopy(self.state)
        self.after["simulation"]["frameIndex"] += 300
        first = self.check()
        self.assertEqual(first["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY")
        self.assertEqual(first["work_order"], self.identity)
        self.assertEqual(first["candidate_slot"], "pre_wo_slot_1")
        self.assertEqual(first["before"]["frames_since_load"], 2305)
        self.assertEqual(self.calls, ["/ping", "/state", "/build/tools/status", "/game/saves", "/state"])
        self.assertIn("PAUSED_FRAME_UNVERIFIED", self.codes(self.check(paused=True)))
        self.state = self.after
        self.after = None
        self.state["simulation"].update(paused=True, effectiveSpeed=0, selectedSpeed=0)
        second = self.check(paused=True)
        self.assertEqual(second["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY")

    def test_native_definitions_remain_a_blocker_under_default_tool(self):
        for value in (22, 225, 744):
            with self.subTest(definitions=value):
                self.tools["residue"]["definitions"] = value
                report = self.check()
                self.assertEqual(report["checks"], [{"code": "RESIDUE_PRESENT", "source": "/build/tools/status",
                                                     "field": "definitions", "count": value}])
                self.assertEqual(report["candidate_slot"], "pre_wo_slot_1")

    def test_15_defers_running_definitions_then_accepts_a_same_frame_paused_baseline(self):
        definitions = precheck.definition_evidence
        self.running_definitions(count=874, deleted=11)
        report = self.check()
        self.assertEqual(report["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", report)
        self.assertEqual(report["tools"]["definition_baseline"], {
            "status": "REQUIRES_PAUSED_BASELINE", "native_status": None, "scene": None})
        self.state["simulation"].update(paused=True, selectedSpeed=0, effectiveSpeed=0)
        unverified = self.check(paused=True)
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(unverified))
        stamp = definitions.scene_stamp(self.state)
        self.tools = tool_status(stamp, count=874, terminal=True)
        waiting = self.check(paused=True)
        self.assertIn("DEFINITION_RECOVERY_INCOMPLETE", self.codes(waiting), waiting)
        self.assertEqual(waiting["tools"]["definition_baseline"]["passive_terminal_count"], 874)
        self.assertIsNone(waiting["tools"]["definition_baseline"]["scene"])
        self.tools = recovered_tool_status(stamp)
        self.tools["definitionBaseline"]["isolation"] = definitions.STABLE_ISOLATION
        report = self.check(paused=True)
        self.assertEqual(report["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", report)
        self.assertEqual(report["tools"]["definition_baseline"]["scene"]["count"], 0)
        self.assertEqual(report["tools"]["definition_baseline"]["retired_count"], 874)
        self.assertEqual(report["reads"][2]["sample"], "cleanup")
        self.tools["definitionBaseline"]["scene"]["frameIndex"] -= 1
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(self.check(paused=True)))

    def test_r120_running_nonzero_clear_reports_same_native_block_without_short_pause(self):
        observation = self.running_definitions(mode="Clear", scope="NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE")
        report = self.check()
        self.assertEqual(report["status"], "PRECHECK_BLOCKED", report)
        reason, = report["checks"]
        self.assertEqual((reason["code"], reason["definition_count"], reason["default_state"], reason["apply_mode"]),
                         ("NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE", 19, "Default", "Clear"))
        self.assertEqual((reason["updated"], reason["temporary"]), (0, 0))
        self.assertIn("不要为这张单暂停", reason["advice"])
        self.assertIn("无需等定义总数归零", reason["advice"])
        self.assertEqual(report["tools"]["definition_baseline"]["status"], "RUNNING_PREREQUISITE_BLOCKED")
        self.assertEqual(report["candidate_slot"], "pre_wo_slot_1")
        self.assertEqual(self.calls, ["/ping", "/state", "/build/tools/status", "/game/saves", "/state"])

        observation["paused"] = True
        self.state["simulation"].update(paused=True, effectiveSpeed=0, selectedSpeed=0)
        self.tools["definitionBaseline"] = {"schemaVersion": 1, "status": "UNVERIFIED", "reason": "DEFINITION_BASELINE_DEFAULT_ACTIVITY"}
        stopped, = self.check(paused=True)["checks"]
        self.assertEqual((stopped["code"], stopped["reason"]), ("DEFINITION_BASELINE_UNVERIFIED", "DEFINITION_BASELINE_DEFAULT_ACTIVITY"))

    def test_running_nonzero_native_activity_or_uncertainty_is_reported(self):
        cases = (
            ({"mode": None, "scope": "NATIVE_DEFAULT_OUTPUT_NOT_IDLE"}, "NATIVE_DEFAULT_OUTPUT_NOT_IDLE"),
            ({"mode": "Apply", "scope": "NATIVE_DEFAULT_OUTPUT_NOT_IDLE"}, "NATIVE_DEFAULT_OUTPUT_NOT_IDLE"),
            ({"scope": "NATIVE_DEFAULT_INPUT_NOT_VERIFIED"}, "NATIVE_DEFAULT_INPUT_NOT_VERIFIED"),
            ({"updated": 1, "scope": "FOREIGN_DEFINITION_ACTIVE"}, "FOREIGN_DEFINITION_ACTIVE"),
            ({"temporary": 1}, "NATIVE_MATERIAL_RESIDUE_PRESENT"),
            ({"scope": None}, "NATIVE_DEFINITION_OBSERVATION_UNVERIFIED"),
        )
        for options, expected in cases:
            with self.subTest(options=options):
                self.running_definitions(**options)
                report = self.check()
                self.assertEqual(report["status"], "PRECHECK_BLOCKED", report)
                reason, = report["checks"]
                self.assertEqual(reason["code"], expected)
                self.assertIn("不要为这张单暂停", reason["advice"])
        del self.tools["definitionObservation"]
        self.assertEqual(self.codes(self.check()), {"NATIVE_DEFINITION_OBSERVATION_UNVERIFIED"})

    def test_ui_clear_candidate_remains_read_only_until_native_paused_proof(self):
        definitions = precheck.definition_evidence
        observation = self.running_definitions(mode="Clear", scope=definitions.UI_HANDOFF_CANDIDATE)
        observation["defaultTool"].update(UI_CLEAR)
        self.assertIn("NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE", self.codes(self.check()))
        self.ping.update(handoff_handshake())
        running = self.check()
        self.assertFalse(running["authorization"])
        self.assertEqual(running["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", running)
        self.assertEqual(running["tools"]["definition_baseline"]["status"], "REQUIRES_PAUSED_BASELINE")
        self.assertEqual(running["tools"]["definition_observation"]["defaultTool"]["raycastFlags"], 514)
        self.assertIn("/build/tools/status", self.calls)
        observation["defaultTool"]["controlOverWorld"] = True
        self.assertIn("NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE", self.codes(self.check()))
        self.state["simulation"].update(paused=True, selectedSpeed=0, effectiveSpeed=0)
        self.tools = ui_tool_status(definitions.scene_stamp(self.state), count=19)
        verified = self.check(paused=True)
        self.assertEqual(verified["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", verified)
        self.assertEqual(verified["tools"]["definition_baseline"]["scene"]["isolationVariant"], definitions.UI_HANDOFF_VARIANT)
        self.tools["hubPreviewCleanupPending"] = True
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(self.check(paused=True)))
        self.ping["capabilities"].remove(definitions.UI_HANDOFF_CAPABILITY)
        self.assertEqual(self.codes(self.check(paused=True)), {"BRIDGE_VERSION_UNVERIFIED"})

    def test_17_reports_the_exact_window_field_and_requires_real_stopped_proof(self):
        definitions = precheck.definition_evidence
        observation = self.running_definitions(count=68, mode="Clear", scope="NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE")
        observation["defaultTool"].update(UI_CLEAR)
        observation["evidence"]["groups"] = {"PERMANENT_FLAG_WITHOUT_UPDATED": 68}
        self.ping.update(handoff_handshake())
        self.assertEqual(self.codes(self.check()), {"NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE"})
        self.ping.update(handoff_handshake(window=True))
        report = self.check()
        self.assertEqual(self.codes(report), {"NATIVE_DEFINITION_WINDOW_UNVERIFIED"})
        observation["windowProof"] = native_window("running", status="BLOCKED", field="creationDefinition.componentTypes",
                                                   reason="FOREIGN_DEFINITION_UNKNOWN_COMPONENT", component="Fixture.UnknownComponent")
        report = self.check()
        self.assertEqual(self.codes(report), {"FOREIGN_DEFINITION_UNKNOWN_COMPONENT"})
        self.assertEqual(report["checks"][0]["native_window_proof"], observation["windowProof"])
        observation["windowProof"] = native_window("running")
        self.assertEqual(self.codes(self.check()), {"NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE"})
        observation["scopePrecheck"] = definitions.UI_HANDOFF_CANDIDATE
        running = self.check()
        self.assertEqual(running["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY")
        self.assertFalse(running["authorization"])
        self.state["simulation"].update(paused=True, selectedSpeed=0, effectiveSpeed=0)
        self.tools = ui_tool_status(definitions.scene_stamp(self.state), count=68, window=True)
        verified = self.check(paused=True)
        self.assertEqual(verified["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", verified)
        self.assertEqual(verified["tools"]["definition_baseline"]["scene"]["windowProofSchemaVersion"], 1)
        stopped_window = native_window("stopped", status="BLOCKED", field="definitions.stableWindow",
                                       reason="FOREIGN_DEFINITION_UNKNOWN_COMPONENT", component="Fixture.UnknownComponent")
        self.tools["definitionBaseline"].update(status="UNVERIFIED", windowProof=stopped_window)
        stopped = self.check(paused=True)
        self.assertEqual(stopped["checks"][0]["native_window_proof"], stopped_window)
        self.assertEqual(stopped["tools"]["definition_observation"]["windowProof"]["status"], "PASS")
        self.tools["definitionBaseline"].update(status="OBSERVED", windowProof=native_window("stopped"))
        self.tools["definitionObservation"]["windowProof"]["phase"] = "running"
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(self.check(paused=True)))

    def test_15_only_new_attested_2088_definition_set_passes_paused_precheck(self):
        definitions = precheck.definition_evidence
        self.ping.update(stable_handshake())
        self.state["simulation"].update(paused=True, selectedSpeed=0, effectiveSpeed=0)
        self.tools = tool_status(definitions.scene_stamp(self.state), count=2088, isolated=True)
        verified = self.check(paused=True)
        self.assertEqual(verified["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", verified)
        observed = verified["tools"]["definition_baseline"]["scene"]
        self.assertEqual((observed["count"], observed["isolation"]), (2088, definitions.STABLE_ISOLATION))
        self.tools["residue"]["errorMarkers"] = 1
        dirty = self.check(paused=True)
        self.assertIn("RESIDUE_PRESENT", self.codes(dirty), dirty)
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(dirty), dirty)
        self.tools["residue"]["errorMarkers"] = 0
        self.ping["capabilities"].remove(definitions.STABLE_CAPABILITY)
        unlicensed = self.check(paused=True)
        self.assertIn("DEFINITION_BASELINE_UNVERIFIED", self.codes(unlicensed), unlicensed)

    def test_zero_definition_clear_keeps_original_path_with_bounded_advisory_fields(self):
        observation = self.running_definitions(count=0, mode="Clear", scope="NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW")
        ref = {"index": 1234, "version": 2, "exists": True}
        observation["defaultTool"]["lastRaycastEntity"] = {**ref, "unlisted": "excluded-bulk-data"}
        observation["evidence"].update(groups={"OTHER_DEFINITION": 0, "excluded-bulk-data": 1,
                                               "TEMP_COMPONENT_PRESENT": False}, samples=["excluded-bulk-data"])
        report = self.check()
        self.assertEqual(report["status"], "CHECKS_CLEAR_DIAGNOSTIC_ONLY", report)
        diagnostic = report["tools"]["definition_observation"]
        self.assertTrue(diagnostic["diagnostic_only"])
        self.assertEqual(diagnostic["scopePrecheck"], "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW")
        self.assertEqual(diagnostic["defaultTool"], {**observation["defaultTool"], "lastRaycastEntity": ref})
        self.assertEqual(diagnostic["evidence"]["groups"], {"OTHER_DEFINITION": 0})
        self.assertNotIn("excluded-bulk-data", str(report))
        self.assertEqual(self.calls.count("/build/tools/status"), 1)

    def test_native_tool_http_refusal_retains_reason_without_another_read(self):
        self.ping.update(stable_handshake())
        self.state["simulation"].update(paused=True, selectedSpeed=0, effectiveSpeed=0)

        def refused(**kwargs):
            response = self.transport(**kwargs)
            if urlsplit(kwargs["url"]).path == "/build/tools/status":
                return {"status": 409, "body": json.dumps({"error": "native_cleanup_window_busy",
                        "reason": "STABLE_FOREIGN_DEFINITION_WINDOW_CHANGED", "unlisted": "excluded-bulk-data"})}
            return response

        report = self.check(paused=True, transport=refused)
        refusal, = [row for row in report["checks"] if row["code"] == "BRIDGE_HTTP_ERROR"]
        self.assertEqual((refusal["http_status"], refusal["native_error"], refusal["native_reason"]),
                         (409, "native_cleanup_window_busy", "STABLE_FOREIGN_DEFINITION_WINDOW_CHANGED"))
        self.assertNotIn("excluded-bulk-data", str(report))
        self.assertEqual(self.calls.count("/build/tools/status"), 1)

    def occupy(self, *, pinned):
        rows = []
        for index, name in enumerate(rollback_slots.SLOTS):
            changed = f"2026-12-0{index + 1}T01:00:00+00:00"
            self.ledger["slots"][name] = (dict.fromkeys((*rollback_slots.RECORD, "saved_at", "save_options"))
                                          | self.identity | {"backup": f"{name}/119", "saved_at": changed,
                                                             "pinned_by": "old-work" if pinned else None,
                                                             "abandoned": False, "city_name": "Test City", "frame": index})
            rows.append({"name": name, "local": True, "lastModified": changed, "valid": True})
        self.catalog = {"count": len(rows), "saves": rows}

    def test_five_files_may_rotate_until_all_eligible_slots_are_pinned(self):
        self.occupy(pinned=False)
        self.assertEqual(self.check()["candidate_slot"], rollback_slots.SLOTS[0])
        self.occupy(pinned=True)
        self.tools["residue"]["temp"] = 2
        report = self.check()
        self.assertEqual(self.codes(report), {"NO_FREE_SLOT", "RESIDUE_PRESENT"})
        self.assertIsNone(report["candidate_slot"])

    def test_unknown_catalog_or_mismatched_slot_never_looks_free(self):
        self.catalog = {"saves": []}
        self.assertIn("SAVE_CATALOG_UNVERIFIED", self.codes(self.check()))
        self.occupy(pinned=False)
        for row in self.catalog["saves"]:
            row["lastModified"] = "2026-12-12T00:00:00+00:00"
        report = self.check()
        self.assertIn("SLOT_APPROVAL_REQUIRED", self.codes(report))
        self.assertIsNotNone(report["candidate_slot"])

    def test_player_or_bridge_tool_and_incomplete_cleanup(self):
        self.tools["activeTool"] = "ZoneToolSystem"
        self.tools["tools"][0].update(stage="Apply", active=True)
        self.tools["tools"][1].pop("active")
        self.tools["tools"].pop()
        self.tools["residue"].update(definitions=None, temp=2, errorMarkers=1)
        self.tools.update(hubPreviewCleanupPending=True)
        self.tools.pop("hubPreviewCleanupNeedsReload")
        report = self.check()
        self.assertEqual(self.codes(report), {"ACTIVE_TOOL_BUSY", "TOOL_BUSY", "TOOL_STAGE_UNVERIFIED",
                                              "TOOL_LIST_UNVERIFIED", "RESIDUE_PRESENT", "RESIDUE_UNVERIFIED",
                                              "CLEANUP_REQUIRED", "CLEANUP_UNVERIFIED"})

    def test_incomplete_simulation_and_cold_load_are_not_clean(self):
        self.state["simulation"]["frameIndex"] = self.state["session"]["loadedFrameIndex"] + 100
        self.state["simulation"].pop("forcedPauseKnown")
        self.state["session"]["lastSave"] = {"status": "queued"}
        self.state["session"]["lastLoad"]["startedGeneration"] = 3
        report = self.check()
        self.assertEqual(self.codes(report), {"LOAD_NOT_SETTLED", "FORCED_PAUSE_UNVERIFIED", "SAVE_LOAD_BUSY"})
        self.assertEqual(report["after"]["frames_since_load"], 100)

    def test_wrong_version_lock_and_city_fail_before_site_reads(self):
        self.ping["version"] = "0.9.0-searoc.12"
        self.assertEqual(self.codes(self.check()), {"BRIDGE_VERSION_UNVERIFIED"})
        self.assertEqual(self.calls, ["/ping"])
        self.assertEqual(self.codes(self.check(token=uuid4().hex)), {"BRIDGE_LOCK_TOKEN_MISMATCH"})
        self.assertEqual(self.calls, [])
        self.ping["version"] = precheck.BRIDGE_VERSION
        self.state["session"]["sessionGuid"] = "a-different-city-guid"
        self.assertEqual(self.codes(self.check()), {"CITY_MISMATCH"})
        self.assertEqual(self.calls, ["/ping", "/state"])

    def test_paused_check_rejects_changed_frame_and_edit_counter(self):
        self.state["simulation"].update(paused=True, effectiveSpeed=0, selectedSpeed=0)
        self.after = copy.deepcopy(self.state)
        self.after["session"]["editsSinceCheckpoint"] += 1
        self.after["simulation"]["frameIndex"] += 1
        self.assertEqual(self.codes(self.check(paused=True)), {"PAUSED_FRAME_UNVERIFIED", "SCENE_CHANGED"})

    def test_running_check_rejects_speed_transition_and_frame_regression(self):
        for updates, reject in (
                ({"paused": True, "selectedSpeed": 0, "effectiveSpeed": 0}, "RUNNING_SPEED_UNVERIFIED"),
                ({"effectiveSpeed": 0}, "RUNNING_SPEED_UNVERIFIED"),
                ({"selectedSpeed": 1, "effectiveSpeed": 1}, "RUNNING_SPEED_UNVERIFIED"),
                ({"frameIndex": self.state["simulation"]["frameIndex"] - 1}, "FRAME_REGRESSED")):
            with self.subTest(updates=updates):
                self.after = copy.deepcopy(self.state)
                self.after["simulation"].update(updates)
                self.assertEqual(self.codes(self.check()), {reject})

    def test_read_error_does_not_hide_other_observed_blockers(self):
        def fail_tools(**request):
            if urlsplit(request["url"]).path == "/build/tools/status":
                self.calls.append("/build/tools/status")
                raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "mock timeout")
            return self.transport(**request)

        self.occupy(pinned=True)
        self.assertEqual(self.codes(self.check(transport=fail_tools)), {"BRIDGE_TIMEOUT", "NO_FREE_SLOT"})


if __name__ == "__main__":
    unittest.main()
