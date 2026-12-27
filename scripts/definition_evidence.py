"""Validate native creation-definition isolation and explicit UI tool handoff evidence."""
from __future__ import annotations

import re
from typing import Any


BRIDGE_VERSION = "0.9.0-searoc.15"
UI_HANDOFF_BRIDGE_VERSION = "0.9.0-searoc.16"
BRIDGE_VERSIONS = (BRIDGE_VERSION, UI_HANDOFF_BRIDGE_VERSION)
CAPABILITY = "scopedCreationDefinitions"
STABLE_CAPABILITY = "scopedStableForeignDefinitions"
UI_HANDOFF_CAPABILITY = "scopedNativeUiClearHandoff"
CAPABILITIES = (CAPABILITY, STABLE_CAPABILITY, UI_HANDOFF_CAPABILITY)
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
    if ping.get("ok") is not True or not isinstance(capabilities, list) or CAPABILITY not in capabilities:
        return False
    if version == BRIDGE_VERSION:
        return UI_HANDOFF_CAPABILITY not in capabilities
    return version == UI_HANDOFF_BRIDGE_VERSION and all(capability in capabilities for capability in CAPABILITIES)


def supports_stable_isolation(handshake: Any) -> bool:
    return supports_definitions(handshake) and STABLE_CAPABILITY in handshake["capabilities"]


def supports_ui_handoff(handshake: Any) -> bool:
    return supports_definitions(handshake) and handshake["version"] == UI_HANDOFF_BRIDGE_VERSION


def ui_clear_observed(observation: Any) -> bool:
    """Validate the native input reason; a generic Default/Clear is active or unknown."""
    default = _obj(_obj(observation).get("defaultTool"))
    flags = default.get("raycastFlags")
    return (default.get("state") == "Default" and default.get("applyMode") == "Clear"
            and _nat(flags) and flags & 3 == 2
            and ("raycastDisableFlags" not in default or type(default["raycastDisableFlags"]) is int
                 and default["raycastDisableFlags"] == 2)
            and default.get("controlOverWorld") is False and default.get("clearOrigin") == "UI_DISABLED")


def ui_clear_candidate(observation: Any) -> bool:
    return _obj(observation).get("scopePrecheck") == UI_HANDOFF_CANDIDATE and ui_clear_observed(observation)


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
    return result


def _scoped_baseline(value: Any, isolation: str | None, variant: str | None = None) -> dict[str, Any] | None:
    raw = _obj(value)
    if not raw or ("isolation" in raw and raw["isolation"] != isolation) or (
            "isolationVariant" in raw and raw["isolationVariant"] != variant):
        return None
    if isolation == STABLE_ISOLATION:
        return _baseline({**raw, "isolation": isolation, **({"isolationVariant": variant} if variant is not None else {})})
    baseline = _baseline(raw)
    return baseline if isolation is None and variant is None and baseline and baseline["count"] == 0 else None


def same_baseline(before: Any, after: Any, *, edit_delta: int = 0) -> bool:
    """Compare the native set and its scene. Only an explicitly expected edit may advance."""
    first, last = _baseline(before), _baseline(after)
    return (first is not None and last is not None and type(edit_delta) is int and edit_delta in (0, 1)
            and first.get("isolation") == last.get("isolation")
            and first.get("isolationVariant") == last.get("isolationVariant")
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
        classic = (default.get("state") == "Default" and
                   (default.get("applyMode") == "None" or default.get("applyMode") == "Clear" and baseline["count"] == 0
                    and observation.get("scopePrecheck") == "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW"))
        if (proof.get("status") != "OBSERVED"
                or isolated and (state is None or proof.get("isolation") != STABLE_ISOLATION)
                or not isolated and "isolation" in proof
                or "isolationVariant" in proof and (variant != UI_HANDOFF_VARIANT or not supports_ui_handoff(handshake)
                                                       or not ui_clear_candidate(observation))
                or supports_ui_handoff(handshake) and variant is None
                and (not classic or observation.get("scopePrecheck") == UI_HANDOFF_CANDIDATE)):
            return None
        baseline = _scoped_baseline(baseline, STABLE_ISOLATION if isolated else None, variant)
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
    if (isolation is not None and scope.get("isolation") != isolation
            or isolation is None and "isolation" in scope
            or variant is not None and scope.get("isolationVariant") != variant
            or variant is None and "isolationVariant" in scope):
        return None
    baseline, after = (_scoped_baseline(scope.get(key), isolation, variant) for key in ("before", "after"))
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
    after = _scoped_baseline(recovery.get("after"), baseline.get("isolation"), baseline.get("isolationVariant"))
    retired = recovery.get("retiredCount")
    return ((baseline["count"] == 0 or baseline.get("isolation") == STABLE_ISOLATION)
            and recovery.get("source") == "NATIVE_CLEANUP_PASSIVE_ONLY"
            and prior is not None and baseline["count"] < prior["count"] <= MAX_STABLE_DEFINITIONS
            and _nat(retired) and retired == prior["count"] - baseline["count"]
            and all(prior[key] != baseline[key] for key in ("sha256", "definitionsSha256"))
            and scene_stamp(prior) == scene_stamp(baseline) and same_baseline(baseline, after))


def _receipt_handoff_matches(reply: dict[str, Any], baseline: dict[str, Any]) -> bool:
    if baseline.get("isolationVariant") == UI_HANDOFF_VARIANT:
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
