"""Same-scene native definition baseline, cleanup and UI handoff contracts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import definition_evidence as evidence
import pilot_continuity
import sim_hold


STAMP = {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef", "loadGeneration": 2,
         "frameIndex": 321, "editsSinceCheckpoint": 3}


def stable_handshake():
    return {"ok": True, "version": evidence.BRIDGE_VERSION, "capabilities": [evidence.CAPABILITY, evidence.STABLE_CAPABILITY]}


def handoff_handshake(*, window=False, building_preview=False, building_regeneration=False, construction=False):
    if construction:
        version, capabilities = evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION, evidence.CONSTRUCTION_SCOPE_CAPABILITIES
    elif building_regeneration:
        version, capabilities = evidence.BUILDING_REGENERATION_BRIDGE_VERSION, evidence.BUILDING_REGENERATION_CAPABILITIES
    elif building_preview:
        version, capabilities = evidence.BUILDING_PREVIEW_BRIDGE_VERSION, evidence.BUILDING_PREVIEW_CAPABILITIES
    elif window:
        version, capabilities = evidence.NATIVE_WINDOW_BRIDGE_VERSION, evidence.NATIVE_WINDOW_CAPABILITIES
    else:
        version, capabilities = evidence.UI_HANDOFF_BRIDGE_VERSION, evidence.UI_HANDOFF_CAPABILITIES
    return {"ok": True, "version": version, "capabilities": list(capabilities)}


def native_window(phase, **kwargs):
    return {"schemaVersion": 1, "phase": phase, "status": "PASS", "field": None, "reason": None, "component": None, **kwargs}


UI_CLEAR = {"state": "Default", "applyMode": "Clear", "raycastFlags": 514, "raycastDisableFlags": 2,
            "controlOverWorld": False, "clearOrigin": "UI_DISABLED"}


def tool_status(stamp=STAMP, *, count=0, sha="a" * 64, set_sha=None, sequence=1, terminal=False, isolated=False):
    proof = {"status": evidence.PASSIVE_STATUS if count and not isolated else "OBSERVED", "schemaVersion": 1,
             "activeUpdated": 0, "ownedRemaining": 0, "scene": {**stamp, "count": count, "sha256": sha,
                                                               "definitionsSha256": sha if set_sha is None else set_sha}}
    if isolated:
        proof["isolation"] = evidence.STABLE_ISOLATION
    elif count:
        proof.update(passiveNativeCleanupOnly=terminal, terminalRecoverableCount=count if terminal else 0)
    return {"samplePhase": "cleanup", "updateSequence": sequence, "activeTool": "DefaultToolSystem",
            "tools": [{"tool": name, "stage": "Idle", "active": False} for name in sorted(evidence.WATCHED_TOOLS)],
            "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False,
            "residue": {"definitions": count, "temp": 0, "errorMarkers": 0},
            "definitionBaseline": proof}


def recovered_tool_status(stamp=STAMP, *, retired=874, sequence=1, sha="a" * 64):
    status = tool_status(stamp, sha=sha, sequence=sequence)
    before = tool_status(stamp, count=retired, sha="c" * 64, terminal=True)["definitionBaseline"]["scene"]
    status["definitionRecovery"] = {"source": "NATIVE_CLEANUP_PASSIVE_ONLY", "before": before,
                                    "after": dict(status["definitionBaseline"]["scene"]), "retiredCount": retired}
    return status


def ui_tool_status(stamp=STAMP, *, window=False, **kwargs):
    status = tool_status(stamp, isolated=True, **kwargs)
    status["definitionBaseline"]["isolationVariant"] = evidence.UI_HANDOFF_VARIANT
    status["definitionObservation"] = {"scopePrecheck": evidence.UI_HANDOFF_CANDIDATE, "defaultTool": dict(UI_CLEAR)}
    if window:
        status["definitionBaseline"]["windowProof"] = native_window("stopped")
        status["definitionObservation"].update(windowProof=native_window("stopped"), sameFrame=True, paused=True,
                                               before=dict(stamp), after=dict(stamp))
    return status


def preserved(baseline):
    native = {key: value for key, value in baseline.items() if key not in ("isolation", "isolationVariant", "windowProofSchemaVersion")}
    result = {"schemaVersion": 1, "status": "PRESERVED", "before": dict(native), "after": dict(native),
              "activeUpdatedBefore": 0, "activeUpdatedAfter": 0, "ownedRemaining": 0, "baselineUnchanged": True}
    for key in ("isolation", "isolationVariant"):
        if key in baseline:
            result[key] = baseline[key]
    return result


class DefinitionEvidenceTests(unittest.TestCase):
    def test_regeneration_version_requires_its_own_capability_without_affecting_18(self):
        old = handoff_handshake(building_preview=True)
        new = handoff_handshake(building_regeneration=True)
        self.assertTrue(evidence.supports_building_preview(old))
        self.assertFalse(evidence.supports_building_regeneration(old))
        self.assertTrue(evidence.supports_building_preview(new))
        self.assertTrue(evidence.supports_building_regeneration(new))
        self.assertFalse(evidence.supports_definitions({**new, "capabilities": old["capabilities"]}))
        self.assertFalse(evidence.supports_definitions({**old, "capabilities": new["capabilities"]}))
        self.assertFalse(evidence.supports_definitions({**new, "version": evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION}))

    def test_only_native_true_zero_is_clear_and_terminal_wait_is_diagnostic(self):
        tools = tool_status(count=874, terminal=True)
        self.assertFalse(sim_hold.tools_clear(tools))
        self.assertFalse(sim_hold.tools_clear(tools, bridge_version=evidence.BRIDGE_VERSION, state=STAMP))
        self.assertFalse(sim_hold.tools_clear(tools, bridge_version=evidence.BRIDGE_VERSION))
        self.assertIsNone(evidence.tool_baseline(tools, state=STAMP))
        self.assertEqual(evidence.passive_cleanup_sample(tools, state=STAMP), tools["definitionBaseline"]["scene"])
        self.assertIsNone(evidence.passive_cleanup_sample(tool_status(count=874), state=STAMP))
        tools["definitionBaseline"]["status"] = "OBSERVED"
        self.assertIsNone(evidence.tool_baseline(tools, state=STAMP))

        recovered = recovered_tool_status()
        self.assertTrue(sim_hold.tools_clear(recovered, bridge_version=evidence.BRIDGE_VERSION, state=STAMP))
        self.assertEqual(evidence.tool_baseline(recovered, state=STAMP)["count"], 0)
        recovered["definitionRecovery"]["retiredCount"] -= 1
        self.assertIsNone(evidence.tool_baseline(recovered, state=STAMP))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.BRIDGE_VERSION}))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.UI_HANDOFF_BRIDGE_VERSION}))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.NATIVE_WINDOW_BRIDGE_VERSION}))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.BUILDING_PREVIEW_BRIDGE_VERSION}))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.BUILDING_REGENERATION_BRIDGE_VERSION}))
        self.assertTrue(pilot_continuity.native_version({"bridgeVersion": evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION}))
        self.assertFalse(pilot_continuity.native_version({"bridgeVersion": "0.9.0-searoc.21"}))

    def test_ui_clear_baseline_requires_exact_version_flags_and_same_scene(self):
        ping = handoff_handshake()
        for count in (0, 19, 2088):
            with self.subTest(count=count):
                status = ui_tool_status(count=count)
                baseline = evidence.tool_baseline(status, state=STAMP, handshake=ping)
                self.assertEqual((baseline["isolationVariant"], baseline["count"]), (evidence.UI_HANDOFF_VARIANT, count))
                self.assertTrue(sim_hold.tools_clear(status, bridge_version=ping["version"], state=STAMP, handshake=ping))
                self.assertFalse(sim_hold.tools_clear(status, bridge_version=evidence.BRIDGE_VERSION, state=STAMP, handshake=ping))
                for unsupported in (None, stable_handshake(), {**ping, "version": evidence.BRIDGE_VERSION},
                                    {**ping, "version": evidence.NATIVE_WINDOW_BRIDGE_VERSION},
                                    {**ping, "version": evidence.BUILDING_PREVIEW_BRIDGE_VERSION},
                                    {**ping, "version": evidence.BUILDING_REGENERATION_BRIDGE_VERSION},
                                    {**ping, "version": evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION},
                                    {**ping, "version": "0.9.0-searoc.21"},
                                    {**ping, "capabilities": ping["capabilities"][:-1]}):
                    self.assertIsNone(evidence.tool_baseline(status, state=STAMP, handshake=unsupported))
        for key, value in (("raycastFlags", 515), ("raycastFlags", True), ("raycastDisableFlags", 3),
                           ("controlOverWorld", True), ("controlOverWorld", None), ("clearOrigin", "UNVERIFIED_CLEAR")):
            with self.subTest(field=key, value=value):
                status = ui_tool_status(count=19)
                status["definitionObservation"]["defaultTool"][key] = value
                self.assertIsNone(evidence.tool_baseline(status, state=STAMP, handshake=ping))
        self.assertIsNone(evidence.tool_baseline(ui_tool_status(count=19), state={**STAMP, "frameIndex": 322}, handshake=ping))
        status = ui_tool_status(count=19)
        del status["definitionBaseline"]["isolationVariant"]
        self.assertIsNone(evidence.tool_baseline(status, state=STAMP, handshake=ping))
        classic = tool_status(count=19, isolated=True)
        self.assertIsNone(evidence.tool_baseline(classic, state=STAMP, handshake=ping))
        classic["definitionObservation"] = {"defaultTool": {"state": "Default", "applyMode": "None"}}
        self.assertIsNotNone(evidence.tool_baseline(classic, state=STAMP, handshake=ping))
        empty = tool_status(isolated=True)
        empty["definitionObservation"] = {"scopePrecheck": "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW", "defaultTool": dict(UI_CLEAR)}
        self.assertIsNotNone(evidence.tool_baseline(empty, state=STAMP, handshake=ping))

    def test_ui_clear_native_receipts_report_verified_handoff_without_continuity(self):
        status = ui_tool_status(count=19, set_sha="d" * 64)
        baseline = evidence.tool_baseline(status, state=STAMP, handshake=handoff_handshake())
        response = {"definitionScope": preserved(baseline), "unchanged": {"status": "PASS", "residue": status["residue"]},
                    "isolationVariant": evidence.UI_HANDOFF_VARIANT, "nativeToolHandoffVerified": True, "nativeDefaultContinuity": False}
        self.assertEqual(evidence.preview_scope(response, before=baseline, state=STAMP), baseline)
        self.assertEqual(evidence.operation_scope(response, before=baseline), baseline)
        for key, invalid in (("nativeToolHandoffVerified", 1), ("nativeToolHandoffVerified", False),
                             ("nativeDefaultContinuity", True), ("isolationVariant", "UNKNOWN")):
            with self.subTest(field=key, value=invalid):
                reply = {**response, key: invalid}
                self.assertIsNone(evidence.preview_scope(reply, before=baseline))
                self.assertIsNone(evidence.operation_scope(reply, before=baseline))
        broken = deepcopy(response)
        del broken["definitionScope"]["isolationVariant"]
        self.assertIsNone(evidence.operation_scope(broken, before=baseline))
        changed = deepcopy(response)
        changed["definitionScope"]["after"]["definitionsSha256"] = "f" * 64
        self.assertIsNone(evidence.preview_scope(changed, before=baseline))
        after = {**baseline, "editsSinceCheckpoint": STAMP["editsSinceCheckpoint"] + 1, "sha256": "f" * 64}
        self.assertTrue(evidence.same_baseline(baseline, after, edit_delta=1))
        del after["isolationVariant"]
        self.assertFalse(evidence.same_baseline(baseline, after, edit_delta=1))

    def test_17_window_proof_binds_observed_stop_and_native_handback(self):
        ping = handoff_handshake(window=True)
        sample = ui_tool_status(count=68, window=True)
        baseline = evidence.tool_baseline(sample, state=STAMP, handshake=ping)
        self.assertEqual(baseline["windowProofSchemaVersion"], 1)
        self.assertIsNone(evidence.tool_baseline(ui_tool_status(count=68), state=STAMP, handshake=ping))
        invalid = deepcopy(sample)
        del invalid["definitionBaseline"]["windowProof"]
        self.assertIsNone(evidence.tool_baseline(invalid, state=STAMP, handshake=ping))
        invalid = deepcopy(sample)
        invalid["definitionObservation"]["after"]["frameIndex"] += 1
        self.assertIsNone(evidence.tool_baseline(invalid, state=STAMP, handshake=ping))
        invalid = deepcopy(sample)
        invalid["definitionObservation"]["windowProof"]["phase"] = "running"
        self.assertIsNone(evidence.tool_baseline(invalid, state=STAMP, handshake=ping))
        old = evidence.tool_baseline(ui_tool_status(count=68), state=STAMP, handshake=handoff_handshake())
        self.assertFalse(evidence.same_baseline(old, baseline))
        self.assertFalse(evidence.supports_definitions({**ping, "version": evidence.UI_HANDOFF_BRIDGE_VERSION}))
        reply = {"definitionScope": preserved(baseline), "unchanged": {"status": "PASS", "residue": sample["residue"]},
                 "isolationVariant": evidence.UI_HANDOFF_VARIANT, "nativeToolHandoffVerified": True, "nativeDefaultContinuity": False}
        self.assertIsNone(evidence.preview_scope(reply, before=baseline))
        self.assertIsNone(evidence.operation_scope({**reply, "windowProof": native_window("acquire")}, before=baseline))
        handback = {"schemaVersion": 1, "phase": "handback", "status": "PASS"}
        reply["windowProof"] = handback
        self.assertEqual(evidence.preview_scope(reply, before=baseline), baseline)
        self.assertEqual(evidence.operation_scope(reply, before=baseline), baseline)
        handback.update(status="BLOCKED", field="lastTool", reason="NATIVE_DEFAULT_LAST_TOOL_MISMATCH")
        self.assertIsNone(evidence.operation_scope(reply, before=baseline))

    def test_new_isolation_certifies_large_stable_sets_without_changing_legacy_zero_rules(self):
        ping = stable_handshake()
        old = {**ping, "capabilities": [evidence.CAPABILITY]}
        wrong_bridge = {**ping, "version": "0.9.0-searoc.14"}
        for count in (0, 2088, evidence.MAX_STABLE_DEFINITIONS):
            with self.subTest(count=count):
                data = tool_status(count=count, isolated=True)
                verified = evidence.tool_baseline(data, state=STAMP, handshake=ping)
                self.assertEqual((verified["count"], verified["isolation"]), (count, evidence.STABLE_ISOLATION))
                self.assertTrue(sim_hold.tools_clear(data, bridge_version=evidence.BRIDGE_VERSION, state=STAMP, handshake=ping))
                for handshake in (None, old, wrong_bridge, {**ping, "ok": False}, {**ping, "capabilities": [evidence.STABLE_CAPABILITY]}):
                    self.assertIsNone(evidence.tool_baseline(data, state=STAMP, handshake=handshake))
        self.assertIsNone(evidence.tool_baseline(tool_status(), state=STAMP, handshake=ping))
        self.assertIsNone(evidence.tool_baseline(tool_status(count=2088, isolated=True), handshake=ping))
        self.assertIsNone(evidence.tool_baseline(tool_status(count=evidence.MAX_STABLE_DEFINITIONS + 1, isolated=True), state=STAMP, handshake=ping))
        self.assertIsNotNone(evidence.tool_baseline(tool_status(), state=STAMP, handshake=old))

    def test_isolated_set_cannot_cover_active_residue_mixed_receipts_or_changed_fingerprints(self):
        ping = stable_handshake()
        status = tool_status(count=2088, isolated=True)
        baseline = evidence.tool_baseline(status, state=STAMP, handshake=ping)
        for field, value in (("temp", 1), ("errorMarkers", 1), ("definitions", 2087)):
            with self.subTest(field=field):
                dirty = {**status, "residue": {**status["residue"], field: value}}
                self.assertIsNone(evidence.tool_baseline(dirty, state=STAMP, handshake=ping))
        self.assertIsNone(evidence.tool_baseline(status, state={**STAMP, "frameIndex": 320}, handshake=ping))
        proof = {"definitionScope": preserved(baseline), "unchanged": {"status": "PASS", "residue": status["residue"]}}
        self.assertEqual(evidence.preview_scope(proof, before=baseline, state=STAMP), baseline)
        self.assertIsNone(evidence.preview_scope(proof, state=STAMP))
        self.assertEqual(evidence.operation_scope(proof, before=baseline), baseline)
        normal = evidence.tool_baseline(tool_status(), state=STAMP)
        self.assertFalse(evidence.same_baseline(normal, {**normal, "isolation": evidence.STABLE_ISOLATION}))
        mixed = deepcopy(proof)
        del mixed["definitionScope"]["isolation"]
        self.assertIsNone(evidence.preview_scope(mixed, before=baseline))
        forged = deepcopy(proof)
        forged["definitionScope"]["after"]["definitionsSha256"] = "b" * 64
        self.assertIsNone(evidence.operation_scope(forged, before=baseline))
        after_edit = {**baseline, "editsSinceCheckpoint": STAMP["editsSinceCheckpoint"] + 1, "sha256": "c" * 64}
        self.assertTrue(evidence.same_baseline(baseline, after_edit, edit_delta=1))
        self.assertFalse(evidence.same_baseline(baseline, {**after_edit, "definitionsSha256": "e" * 64}, edit_delta=1))

    def test_native_partial_retirement_requires_isolation_exact_scene_and_remaining_set(self):
        ping = stable_handshake()
        status = tool_status(count=2088, isolated=True)
        baseline = evidence.tool_baseline(status, state=STAMP, handshake=ping)
        native_after = status["definitionBaseline"]["scene"]
        status["definitionRecovery"] = {
            "source": "NATIVE_CLEANUP_PASSIVE_ONLY", "after": dict(native_after), "retiredCount": 3,
            "before": {**STAMP, "count": 2091, "sha256": "b" * 64, "definitionsSha256": "c" * 64},
        }
        self.assertEqual(evidence.tool_baseline(status, state=STAMP, handshake=ping), baseline)
        self.assertIsNone(evidence.tool_baseline(status, state=STAMP))
        reply = {"definitionScope": preserved(baseline), "definitionRecovery": status["definitionRecovery"],
                 "unchanged": {"status": "PASS", "residue": status["residue"]}}
        self.assertEqual(evidence.preview_scope(reply, before=baseline, state=STAMP), baseline)
        self.assertEqual(evidence.operation_scope(reply, before=baseline), baseline)
        for field, changed in (("retiredCount", 2091), ("retiredCount", True), ("source", "MANUAL_CLEANUP"),
                               ("before", {**reply["definitionRecovery"]["before"], "loadGeneration": 4}),
                               ("before", {**reply["definitionRecovery"]["before"], "definitionsSha256": baseline["definitionsSha256"]}),
                               ("after", {**native_after, "definitionsSha256": "d" * 64})):
            with self.subTest(field=field, changed=changed):
                invalid = {**reply["definitionRecovery"], field: changed}
                self.assertIsNone(evidence.tool_baseline({**status, "definitionRecovery": invalid}, state=STAMP, handshake=ping))
                self.assertIsNone(evidence.preview_scope({**reply, "definitionRecovery": invalid}, before=baseline, state=STAMP))

    def test_missing_stale_or_dangerous_native_evidence_cannot_be_clear(self):
        base = tool_status()
        for key, value in (("ownedRemaining", 1), ("activeUpdated", 1), ("status", "UNKNOWN"), ("schemaVersion", True)):
            with self.subTest(field=key):
                raw = deepcopy(base)
                raw["definitionBaseline"][key] = value
                self.assertIsNone(evidence.tool_baseline(raw, state=STAMP))
        for key, value in (("samplePhase", "request"), ("updateSequence", None), ("hubPreviewCleanupPending", True),
                           ("residue", {"definitions": 0, "temp": 1, "errorMarkers": 0})):
            with self.subTest(field=key):
                self.assertIsNone(evidence.tool_baseline({**base, key: value}, state=STAMP))
        self.assertIsNone(evidence.tool_baseline(base, state={**STAMP, "frameIndex": STAMP["frameIndex"] + 1}))
        malformed = tool_status(count=0)
        del malformed["definitionBaseline"]
        self.assertFalse(sim_hold.tools_clear(malformed, bridge_version=evidence.BRIDGE_VERSION, state=STAMP))
        malformed = tool_status()
        del malformed["definitionBaseline"]["scene"]["definitionsSha256"]
        self.assertIsNone(evidence.tool_baseline(malformed, state=STAMP))
        self.assertFalse(evidence.newer_sample(base, base))
        self.assertTrue(evidence.newer_sample(base, tool_status(sequence=2)))

    def test_preview_and_apply_require_exact_previous_set_and_edit_readback(self):
        tool_data = tool_status()
        baseline = evidence.tool_baseline(tool_data, state=STAMP)
        raw = {"definitionScope": preserved(baseline), "unchanged": {"status": "PASS", "residue": tool_data["residue"]}}
        self.assertEqual(evidence.preview_scope(raw, before=baseline, state=STAMP), baseline)
        self.assertEqual(evidence.operation_scope(raw, before=baseline), baseline)
        changed = {**baseline, "sha256": "b" * 64}
        self.assertIsNone(evidence.operation_scope(raw, before=changed))
        self.assertFalse(evidence.same_baseline(baseline, changed))
        self.assertTrue(evidence.same_baseline(baseline, {**changed, "editsSinceCheckpoint": 4}, edit_delta=1))
        self.assertFalse(evidence.same_baseline(baseline, {**baseline, "editsSinceCheckpoint": 4}, edit_delta=1))
        self.assertFalse(evidence.same_baseline(baseline, {**changed, "editsSinceCheckpoint": 4, "definitionsSha256": "b" * 64}, edit_delta=1))
        raw["unchanged"]["residue"] = {"temp": 0, "errorMarkers": 0, "definitions": 1}
        self.assertIsNone(evidence.preview_scope(raw, before=baseline, state=STAMP))
        scene = {"frame": STAMP["frameIndex"], "identity": {k: v for k, v in STAMP.items() if k != "frameIndex"}}
        self.assertEqual(sim_hold.validate_definition_scope(raw["definitionScope"], scene, baseline=baseline), baseline)
        with self.assertRaises(sim_hold.HoldError):
            sim_hold.validate_definition_scope(raw["definitionScope"], {**scene, "frame": 322}, baseline=baseline)


if __name__ == "__main__":
    unittest.main()
