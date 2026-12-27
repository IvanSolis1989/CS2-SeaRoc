"""Validate native creation-definition isolation and explicit UI tool handoff evidence."""
from __future__ import annotations

import re
from typing import Any


BRIDGE_VERSION = "0.9.0-searoc.15"
UI_HANDOFF_BRIDGE_VERSION = "0.9.0-searoc.16"
NATIVE_WINDOW_BRIDGE_VERSION = "0.9.0-searoc.17"
BUILDING_PREVIEW_BRIDGE_VERSION = "0.9.0-searoc.18"
BUILDING_REGENERATION_BRIDGE_VERSION = "0.9.0-searoc.19"
CONSTRUCTION_SCOPE_BRIDGE_VERSION = "0.9.0-searoc.20"
BUILDING_PREVIEW_BRIDGE_VERSIONS = (BUILDING_PREVIEW_BRIDGE_VERSION, BUILDING_REGENERATION_BRIDGE_VERSION)
NATIVE_WINDOW_BRIDGE_VERSIONS = (NATIVE_WINDOW_BRIDGE_VERSION, *BUILDING_PREVIEW_BRIDGE_VERSIONS, CONSTRUCTION_SCOPE_BRIDGE_VERSION)
UI_HANDOFF_BRIDGE_VERSIONS = (UI_HANDOFF_BRIDGE_VERSION, *NATIVE_WINDOW_BRIDGE_VERSIONS)
BRIDGE_VERSIONS = (BRIDGE_VERSION, *UI_HANDOFF_BRIDGE_VERSIONS)
CAPABILITY = "scopedCreationDefinitions"
STABLE_CAPABILITY = "scopedStableForeignDefinitions"
UI_HANDOFF_CAPABILITY = "scopedNativeUiClearHandoff"
NATIVE_WINDOW_CAPABILITY = "nativeDefinitionWindowProof"
BUILDING_PREVIEW_CAPABILITY = "scopedBuildingPreviewMaterial"
BUILDING_REGENERATION_CAPABILITY = "scopedBuildingRegenerationEvidence"
CONSTRUCTION_SCOPE_CAPABILITY = "nativeConstructionScope"
CONSTRUCTION_ATTACHMENT_CAPABILITY = "nativeConstructionFrontageAttachment"
CONSTRUCTION_FOUR_CHECKS_CAPABILITY = "nativeConstructionFourChecks"
UI_HANDOFF_CAPABILITIES = (CAPABILITY, STABLE_CAPABILITY, UI_HANDOFF_CAPABILITY)
NATIVE_WINDOW_CAPABILITIES = (*UI_HANDOFF_CAPABILITIES, NATIVE_WINDOW_CAPABILITY)
BUILDING_PREVIEW_CAPABILITIES = (*NATIVE_WINDOW_CAPABILITIES, BUILDING_PREVIEW_CAPABILITY)
BUILDING_REGENERATION_CAPABILITIES = (*BUILDING_PREVIEW_CAPABILITIES, BUILDING_REGENERATION_CAPABILITY)
CONSTRUCTION_SCOPE_CAPABILITIES = (*BUILDING_PREVIEW_CAPABILITIES, CONSTRUCTION_SCOPE_CAPABILITY)
CAPABILITIES = (*BUILDING_REGENERATION_CAPABILITIES, CONSTRUCTION_SCOPE_CAPABILITY)
_REQUIRED_CAPABILITIES = {
    BRIDGE_VERSION: (CAPABILITY,),
    UI_HANDOFF_BRIDGE_VERSION: UI_HANDOFF_CAPABILITIES,
    NATIVE_WINDOW_BRIDGE_VERSION: NATIVE_WINDOW_CAPABILITIES,
    BUILDING_PREVIEW_BRIDGE_VERSION: BUILDING_PREVIEW_CAPABILITIES,
    BUILDING_REGENERATION_BRIDGE_VERSION: BUILDING_REGENERATION_CAPABILITIES,
    CONSTRUCTION_SCOPE_BRIDGE_VERSION: CONSTRUCTION_SCOPE_CAPABILITIES,
}
STABLE_ISOLATION = "STABLE_NATIVE_DEFINITION_BASELINE_V1"
UI_HANDOFF_VARIANT = "NATIVE_UI_CLEAR_HANDOFF_V1"
UI_HANDOFF_CANDIDATE = "NATIVE_UI_CLEAR_HANDOFF_CANDIDATE"
MAX_STABLE_DEFINITIONS = 8192
PASSIVE_STATUS = "NONZERO_DEFAULT_RESTORE_UNVERIFIED"
CLOCK = ("sessionGuid", "loadGeneration", "frameIndex", "editsSinceCheckpoint")
WATCHED_TOOLS = {"BridgeToolSystem", "BridgeRoadToolSystem", "BridgeTransitToolSystem", "BridgeAreaToolSystem"}
RESIDUE = ("temp", "errorMarkers", "definitions")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _nat(value: Any) -> bool:
    return type(value) is int and value >= 0


def _zero(value: Any) -> bool:
    return type(value) is int and value == 0


def supports_definitions(handshake: Any) -> bool:
    ping = _obj(handshake)
    version, capabilities = ping.get("version"), ping.get("capabilities")
    required = _REQUIRED_CAPABILITIES.get(version) if isinstance(version, str) else None
    return (ping.get("ok") is True and isinstance(capabilities, list) and required is not None
            and all(capability in capabilities for capability in required)
            and (version == CONSTRUCTION_SCOPE_BRIDGE_VERSION or not any(capability in capabilities for capability in
                (CONSTRUCTION_ATTACHMENT_CAPABILITY, CONSTRUCTION_FOUR_CHECKS_CAPABILITY)))
            and not any(capability in capabilities for capability in CAPABILITIES[2:] if capability not in required))


def supports_stable_isolation(handshake: Any) -> bool:
    return supports_definitions(handshake) and STABLE_CAPABILITY in handshake["capabilities"]


def supports_ui_handoff(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] in UI_HANDOFF_BRIDGE_VERSIONS


def supports_native_window(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] in NATIVE_WINDOW_BRIDGE_VERSIONS


def supports_building_preview(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] in BUILDING_PREVIEW_BRIDGE_VERSIONS


def supports_building_regeneration(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] == BUILDING_REGENERATION_BRIDGE_VERSION


def supports_construction_scope(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] == CONSTRUCTION_SCOPE_BRIDGE_VERSION


def supports_construction_attachment(handshake: Any) -> bool:
    return supports_construction_scope(handshake) and CONSTRUCTION_ATTACHMENT_CAPABILITY in handshake["capabilities"]


def supports_construction_four_checks(handshake: Any) -> bool:
    return supports_construction_attachment(handshake) and CONSTRUCTION_FOUR_CHECKS_CAPABILITY in handshake["capabilities"]


def window_proof(value: Any, *, phase: str | None = None) -> dict[str, Any] | None:
    """Project the bounded native verdict without treating diagnostic details as authorization."""
    raw = _obj(value)
    keys = ("schemaVersion", "phase", "status", "field", "reason", "component")
    if (type(raw.get("schemaVersion")) is not int or raw["schemaVersion"] != 1
            or raw.get("phase") not in ("running", "stopped", "acquire", "handback")
            or phase is not None and raw["phase"] != phase or raw.get("status") not in ("PASS", "BLOCKED")):
        return None
    for key, limit in (("field", 128), ("reason", 128), ("component", 256)):
        text = raw.get(key)
        if text is not None and (not isinstance(text, str) or not text.strip() or len(text) > limit or not text.isprintable()):
            return None
    if raw["status"] == "PASS" and any(raw.get(key) is not None for key in ("field", "reason", "component")):
        return None
    if raw["status"] == "BLOCKED" and not raw.get("reason"):
        return None
    return {key: raw.get(key) for key in keys}


def tool_window_proof(status: Any) -> dict[str, Any] | None:
    raw = _obj(status)
    baseline = window_proof(_obj(raw.get("definitionBaseline")).get("windowProof"), phase="stopped")
    if baseline is not None and baseline["status"] == "BLOCKED":
        return baseline
    return window_proof(_obj(raw.get("definitionObservation")).get("windowProof"))


def ui_clear_observed(observation: Any) -> bool:
    """Validate the native input reason; a generic Default/Clear is active or unknown."""
    default = _obj(_obj(observation).get("defaultTool"))
    flags = default.get("raycastFlags")
    return (default.get("state") == "Default" and default.get("applyMode") == "Clear"
            and _nat(flags) and flags & 3 == 2
            and ("raycastDisableFlags" not in default or type(default["raycastDisableFlags"]) is int
                 and default["raycastDisableFlags"] == 2)
            and default.get("controlOverWorld") is False and default.get("clearOrigin") == "UI_DISABLED")


def ui_clear_candidate(observation: Any, *, handshake: Any = None, phase: str | None = None) -> bool:
    raw = _obj(observation)
    if raw.get("scopePrecheck") != UI_HANDOFF_CANDIDATE or not ui_clear_observed(raw):
        return False
    if supports_native_window(handshake):
        return _obj(window_proof(raw.get("windowProof"), phase=phase)).get("status") == "PASS"
    return True


def scene_stamp(state: Any) -> dict[str, Any] | None:
    """Project a native /state, local observer scene, or expected native clock to the same stamp."""
    state = _obj(state)
    if "simulation" in state or "session" in state:
        session, simulation = _obj(state.get("session")), _obj(state.get("simulation"))
        if state.get("cityLoaded") is not True or state.get("isLoading") is not False:
            return None
        raw = {**session, "frameIndex": simulation.get("frameIndex")}
    elif "identity" in state:
        raw = {**_obj(state.get("identity")), "frameIndex": state.get("frame")}
    else:
        raw = state
    guid = raw.get("sessionGuid")
    if not isinstance(guid, str) or not guid.strip("0- \t\n\r") or not all(_nat(raw.get(key)) for key in CLOCK[1:]):
        return None
    return {key: raw[key] for key in CLOCK}


def _baseline(value: Any) -> dict[str, Any] | None:
    raw = _obj(value)
    stamp = scene_stamp(raw)
    digests = {key: raw.get(key) for key in ("sha256", "definitionsSha256")}
    if (stamp is None or not _nat(raw.get("count"))
            or not all(isinstance(digest, str) and _DIGEST.fullmatch(digest) for digest in digests.values())):
        return None
    result = {**stamp, "count": raw["count"], **digests}
    if "isolation" in raw:
        if raw["isolation"] != STABLE_ISOLATION or raw["count"] > MAX_STABLE_DEFINITIONS:
            return None
        result["isolation"] = STABLE_ISOLATION
    if "isolationVariant" in raw:
        if raw["isolationVariant"] != UI_HANDOFF_VARIANT or result.get("isolation") != STABLE_ISOLATION:
            return None
        result["isolationVariant"] = UI_HANDOFF_VARIANT
    if "windowProofSchemaVersion" in raw:
        if type(raw["windowProofSchemaVersion"]) is not int or raw["windowProofSchemaVersion"] != 1 or "isolationVariant" not in result:
            return None
        result["windowProofSchemaVersion"] = 1
    return result


def _scoped_baseline(value: Any, isolation: str | None, variant: str | None = None,
                     window_version: int | None = None) -> dict[str, Any] | None:
    raw = _obj(value)
    if not raw or ("isolation" in raw and raw["isolation"] != isolation) or (
            "isolationVariant" in raw and raw["isolationVariant"] != variant) or (
            "windowProofSchemaVersion" in raw and (type(raw["windowProofSchemaVersion"]) is not int
                                                   or raw["windowProofSchemaVersion"] != window_version)):
        return None
    if isolation == STABLE_ISOLATION:
        return _baseline({**raw, "isolation": isolation,
                          **({"isolationVariant": variant} if variant is not None else {}),
                          **({"windowProofSchemaVersion": window_version} if window_version is not None else {})})
    baseline = _baseline(raw)
    return baseline if isolation is None and variant is None and baseline and baseline["count"] == 0 else None


def same_baseline(before: Any, after: Any, *, edit_delta: int = 0) -> bool:
    """Compare the native set and its scene. Only an explicitly expected edit may advance."""
    first, last = _baseline(before), _baseline(after)
    return (first is not None and last is not None and type(edit_delta) is int and edit_delta in (0, 1)
            and first.get("isolation") == last.get("isolation")
            and first.get("isolationVariant") == last.get("isolationVariant")
            and first.get("windowProofSchemaVersion") == last.get("windowProofSchemaVersion")
            and (first.get("isolation") == STABLE_ISOLATION or first["count"] == last["count"] == 0)
            and last["editsSinceCheckpoint"] == first["editsSinceCheckpoint"] + edit_delta
            and all(first[key] == last[key] for key in ("sessionGuid", "loadGeneration", "frameIndex", "count", "definitionsSha256"))
            and ((first["sha256"] == last["sha256"]) if edit_delta == 0 else (first["sha256"] != last["sha256"])))


def _tool_sample(status: Any, state: Any) -> tuple[dict[str, Any], dict[str, Any]] | None:
    raw = _obj(status)
    proof, residue = _obj(raw.get("definitionBaseline")), _obj(raw.get("residue"))
    baseline = _baseline(proof.get("scene"))
    tools = raw.get("tools")
    if (raw.get("samplePhase") != "cleanup" or not _nat(raw.get("updateSequence"))
            or raw.get("activeTool") != "DefaultToolSystem"
            or not isinstance(tools, list) or len(tools) != len(WATCHED_TOOLS)
            or not all(isinstance(tool, dict) and isinstance(tool.get("tool"), str)
                       and tool.get("stage") == "Idle" and tool.get("active") is False for tool in tools)
            or {tool["tool"] for tool in tools} != WATCHED_TOOLS
            or any(raw.get(key) is not False for key in ("hubPreviewCleanupPending", "hubPreviewCleanupNeedsReload"))
            or not all(_zero(residue.get(key)) for key in ("temp", "errorMarkers"))
            or type(proof.get("schemaVersion")) is not int or proof["schemaVersion"] != 1
            or not all(_zero(proof.get(key)) for key in ("activeUpdated", "ownedRemaining"))
            or baseline is None or not _nat(residue.get("definitions")) or baseline["count"] != residue["definitions"]):
        return None
    if state is not None:
        if scene_stamp(state) != scene_stamp(baseline):
            return None
        if isinstance(state, dict) and "simulation" in state:
            sim = _obj(state["simulation"])
            if sim.get("paused") is not True or not all(type(sim.get(key)) in (int, float) and sim[key] == 0
                                                        for key in ("selectedSpeed", "effectiveSpeed")):
                return None
    return proof, baseline


def tool_baseline(status: Any, *, state: Any = None, handshake: Any = None) -> dict[str, Any] | None:
    """Return a zero baseline, or an explicitly attested stable set from the new bridge."""
    if handshake is not None and not supports_definitions(handshake):
        return None
    sample = _tool_sample(status, state)
    if sample is not None:
        proof, baseline = sample
        isolated = supports_stable_isolation(handshake)
        variant = proof.get("isolationVariant")
        observation = _obj(_obj(status).get("definitionObservation"))
        default = _obj(observation.get("defaultTool"))
        window_variant = variant == UI_HANDOFF_VARIANT and supports_native_window(handshake)
        if window_variant:
            stamp = scene_stamp(baseline)
            if (observation.get("sameFrame") is not True or observation.get("paused") is not True
                    or scene_stamp(observation.get("before")) != stamp or scene_stamp(observation.get("after")) != stamp
                    or _obj(window_proof(proof.get("windowProof"), phase="stopped")).get("status") != "PASS"):
                return None
        classic = (default.get("state") == "Default" and
                   (default.get("applyMode") == "None" or default.get("applyMode") == "Clear" and baseline["count"] == 0
                    and observation.get("scopePrecheck") == "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW"))
        if (proof.get("status") != "OBSERVED"
                or isolated and (state is None or proof.get("isolation") != STABLE_ISOLATION)
                or not isolated and "isolation" in proof
                or "isolationVariant" in proof and (variant != UI_HANDOFF_VARIANT or not supports_ui_handoff(handshake)
                    or not ui_clear_candidate(observation, handshake=handshake, phase="stopped"))
                or supports_ui_handoff(handshake) and variant is None
                and (not classic or observation.get("scopePrecheck") == UI_HANDOFF_CANDIDATE)):
            return None
        window_version = 1 if window_variant else None
        baseline = _scoped_baseline(baseline, STABLE_ISOLATION if isolated else None, variant, window_version)
        if baseline is not None and _recovery_matches(_obj(status), baseline):
            return baseline
    return None


def passive_cleanup_sample(status: Any, *, state: Any) -> dict[str, Any] | None:
    """Diagnose a still-unretired terminal sample; it authorizes no preview, apply, or handoff."""
    sample = _tool_sample(status, state) if state is not None else None
    if sample is not None:
        proof, baseline = sample
        terminal = proof.get("terminalRecoverableCount")
        if (proof.get("status") == PASSIVE_STATUS and "isolation" not in proof and "isolation" not in baseline
                and "isolationVariant" not in proof and "isolationVariant" not in baseline
                and proof.get("passiveNativeCleanupOnly") is True
                and _nat(terminal) and terminal == baseline["count"] and terminal > 0):
            return baseline
    return None


def newer_sample(before: Any, after: Any) -> bool:
    first, last = (_obj(status).get("updateSequence") for status in (before, after))
    return _nat(first) and _nat(last) and last > first


def preserved_scope(value: Any, *, before: Any = None, state: Any = None) -> dict[str, Any] | None:
    """Validate a native per-request definitionScope, independent of the route verdict."""
    scope = _obj(value)
    if (type(scope.get("schemaVersion")) is not int or scope["schemaVersion"] != 1 or scope.get("status") != "PRESERVED"
            or scope.get("baselineUnchanged") is not True
            or not all(_zero(scope.get(key)) for key in ("activeUpdatedBefore", "activeUpdatedAfter", "ownedRemaining"))):
        return None
    expected = _baseline(before)
    isolation = expected.get("isolation") if expected is not None else None
    variant = expected.get("isolationVariant") if expected is not None else None
    window_version = expected.get("windowProofSchemaVersion") if expected is not None else None
    if (isolation is not None and scope.get("isolation") != isolation
            or isolation is None and "isolation" in scope
            or variant is not None and scope.get("isolationVariant") != variant
            or variant is None and "isolationVariant" in scope):
        return None
    baseline, after = (_scoped_baseline(scope.get(key), isolation, variant, window_version) for key in ("before", "after"))
    if (baseline is None or not same_baseline(baseline, after)
            or before is not None and not same_baseline(before, baseline)
            or state is not None and scene_stamp(baseline) != scene_stamp(state)):
        return None
    return baseline


def _recovery_matches(reply: dict[str, Any], baseline: dict[str, Any]) -> bool:
    if "definitionRecovery" not in reply:
        return True  # The game may have retired the candidates before the POST started.
    recovery = _obj(reply["definitionRecovery"])
    prior = _baseline(recovery.get("before"))
    after = _scoped_baseline(recovery.get("after"), baseline.get("isolation"), baseline.get("isolationVariant"),
                             baseline.get("windowProofSchemaVersion"))
    retired = recovery.get("retiredCount")
    return ((baseline["count"] == 0 or baseline.get("isolation") == STABLE_ISOLATION)
            and recovery.get("source") == "NATIVE_CLEANUP_PASSIVE_ONLY"
            and prior is not None and baseline["count"] < prior["count"] <= MAX_STABLE_DEFINITIONS
            and _nat(retired) and retired == prior["count"] - baseline["count"]
            and all(prior[key] != baseline[key] for key in ("sha256", "definitionsSha256"))
            and scene_stamp(prior) == scene_stamp(baseline) and same_baseline(baseline, after))


def _receipt_handoff_matches(reply: dict[str, Any], baseline: dict[str, Any]) -> bool:
    if baseline.get("isolationVariant") == UI_HANDOFF_VARIANT:
        if baseline.get("windowProofSchemaVersion") == 1:
            if _obj(window_proof(reply.get("windowProof"), phase="handback")).get("status") != "PASS":
                return False
        return (reply.get("isolationVariant") == UI_HANDOFF_VARIANT
                and reply.get("nativeToolHandoffVerified") is True and reply.get("nativeDefaultContinuity") is False)
    return "isolationVariant" not in reply and "nativeToolHandoffVerified" not in reply


def preview_scope(reply: Any, *, before: Any = None, state: Any = None) -> dict[str, Any] | None:
    """A preservation proof accompanies, but cannot replace, native preview cleanup."""
    raw = _obj(reply)
    unchanged = _obj(raw.get("unchanged"))
    residue = _obj(unchanged.get("residue"))
    baseline = preserved_scope(raw.get("definitionScope"), before=before, state=state)
    if (baseline is not None and unchanged.get("status") == "PASS" and _recovery_matches(raw, baseline)
            and _receipt_handoff_matches(raw, baseline)
            and _zero(residue.get("temp")) and _zero(residue.get("errorMarkers"))
            and _nat(residue.get("definitions")) and residue["definitions"] == baseline["count"]):
        return baseline
    return None


def operation_scope(reply: Any, *, before: Any) -> dict[str, Any] | None:
    """Validate the apply response bound to the preview baseline; the caller separately proves apply and live readback."""
    if before is None:
        return None
    raw = _obj(reply)
    baseline = preserved_scope(raw.get("definitionScope"), before=before)
    return baseline if baseline is not None and _recovery_matches(raw, baseline) and _receipt_handoff_matches(raw, baseline) else None
