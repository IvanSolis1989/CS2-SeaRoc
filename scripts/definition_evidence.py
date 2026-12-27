"""Validate native .15 creation-definition evidence without treating all definitions as residue."""
from __future__ import annotations

import re
from typing import Any


BRIDGE_VERSION = "0.9.0-searoc.15"
CAPABILITY = "scopedCreationDefinitions"
STABLE_CAPABILITY = "scopedStableForeignDefinitions"
STABLE_ISOLATION = "STABLE_NATIVE_DEFINITION_BASELINE_V1"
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


def supports_stable_isolation(handshake: Any) -> bool:
    ping = _obj(handshake)
    capabilities = ping.get("capabilities")
    return (ping.get("ok") is True and ping.get("version") == BRIDGE_VERSION and isinstance(capabilities, list)
            and CAPABILITY in capabilities and STABLE_CAPABILITY in capabilities)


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
    return result


def _scoped_baseline(value: Any, isolation: str | None) -> dict[str, Any] | None:
    baseline = _baseline(value)
    if baseline is None or ("isolation" in baseline and baseline["isolation"] != isolation):
        return None
    if isolation == STABLE_ISOLATION and baseline["count"] <= MAX_STABLE_DEFINITIONS:
        return {**baseline, "isolation": isolation}
    return baseline if isolation is None and baseline["count"] == 0 else None


def same_baseline(before: Any, after: Any, *, edit_delta: int = 0) -> bool:
    """Compare the native set and its scene. Only an explicitly expected edit may advance."""
    first, last = _baseline(before), _baseline(after)
    return (first is not None and last is not None and type(edit_delta) is int and edit_delta in (0, 1)
            and first.get("isolation") == last.get("isolation")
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
    if handshake is not None:
        ping = _obj(handshake)
        capabilities = ping.get("capabilities")
        if (ping.get("ok") is not True or ping.get("version") != BRIDGE_VERSION
                or not isinstance(capabilities, list) or CAPABILITY not in capabilities):
            return None
    sample = _tool_sample(status, state)
    if sample is not None:
        proof, baseline = sample
        isolated = supports_stable_isolation(handshake)
        if (proof.get("status") != "OBSERVED"
                or isolated and (state is None or proof.get("isolation") != STABLE_ISOLATION)
                or not isolated and "isolation" in proof):
            return None
        baseline = _scoped_baseline(baseline, STABLE_ISOLATION if isolated else None)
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
    if (isolation is not None and scope.get("isolation") != isolation
            or isolation is None and "isolation" in scope):
        return None
    baseline, after = (_scoped_baseline(scope.get(key), isolation) for key in ("before", "after"))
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
    after = _scoped_baseline(recovery.get("after"), baseline.get("isolation"))
    retired = recovery.get("retiredCount")
    return ((baseline["count"] == 0 or baseline.get("isolation") == STABLE_ISOLATION)
            and recovery.get("source") == "NATIVE_CLEANUP_PASSIVE_ONLY"
            and prior is not None and baseline["count"] < prior["count"] <= MAX_STABLE_DEFINITIONS
            and _nat(retired) and retired == prior["count"] - baseline["count"]
            and all(prior[key] != baseline[key] for key in ("sha256", "definitionsSha256"))
            and scene_stamp(prior) == scene_stamp(baseline) and same_baseline(baseline, after))


def preview_scope(reply: Any, *, before: Any = None, state: Any = None) -> dict[str, Any] | None:
    """A preservation proof accompanies, but cannot replace, native preview cleanup."""
    raw = _obj(reply)
    unchanged = _obj(raw.get("unchanged"))
    residue = _obj(unchanged.get("residue"))
    baseline = preserved_scope(raw.get("definitionScope"), before=before, state=state)
    if (baseline is not None and unchanged.get("status") == "PASS" and _recovery_matches(raw, baseline)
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
    return baseline if baseline is not None and _recovery_matches(raw, baseline) else None
