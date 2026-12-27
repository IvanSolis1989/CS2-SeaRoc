"""持既有普通工单锁进行只读施工预检。回执只能用于安排短停。"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import time
from typing import Any

import bridge_guard
import definition_evidence
import rollback_slots
import source_contract
import work_order_lock
from _common import resolve_mode
from definition_evidence import RESIDUE
from sim_hold import BASE_NATIVE_PAUSE_VERSION as BRIDGE_VERSION


# 与原生 CityFacts 的 kFactsSettleFrames 同值；这里只检查载入后经过的帧。
SETTLE_FRAMES = 2304
READ_TIMEOUT_S = 2.0
TOOLS = {"BridgeToolSystem", "BridgeRoadToolSystem", "BridgeAreaToolSystem", "BridgeTransitToolSystem"}
CLEANUP = ("hubPreviewCleanupPending", "hubPreviewCleanupNeedsReload")
SIM_FIELDS = ("frameIndex", "paused", "selectedSpeed", "effectiveSpeed", "autoPauseTargetFrame",
              "forcedPause", "forcedPauseKnown")
READ_PATHS = {"/ping", "/state", "/build/tools/status", "/game/saves"}
DEFINITION_SAMPLE = "/build/tools/status?sample=cleanup"


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _natural(value: Any) -> bool:
    return type(value) is int and value >= 0


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _speed(value: Any) -> bool:
    return _natural(value) or (type(value) is float and math.isfinite(value) and value >= 0)


class _SlotCheck(rollback_slots.Rollback):
    """把已核完整的目录交给与正式存档相同的槽选择器。"""

    def __init__(self, lock_path: Path, catalog: dict) -> None:
        super().__init__(lock_path=lock_path)
        self.catalog = catalog

    def _read(self, path: str, *, timeout: float = READ_TIMEOUT_S) -> dict:
        if path != "/game/saves":
            raise AssertionError(path)
        return self.catalog

    def candidate(self, lock: dict) -> tuple[str, list[str]]:
        self.ledger = self._read_ledger()
        return self._pick(lock)


def _catalog_complete(catalog: dict) -> bool:
    rows = catalog.get("saves")
    count = catalog.get("count")
    return (isinstance(rows, list) and _natural(count) and count == len(rows)
            and all(isinstance(row, dict) and _text(row.get("name")) and type(row.get("local")) is bool
                    and (not row["local"] or row["name"] not in rollback_slots.SLOTS
                         or _text(row.get("lastModified"))) for row in rows))


def _state_evidence(raw: dict, city: dict, mode: str | None, add, label: str) -> dict:
    session, sim = (_object(raw.get(key)) for key in ("session", "simulation"))
    identity = {key: session.get(key) for key in source_contract.CAPTURE_SESSION_FIELDS}
    clock = {key: sim.get(key) for key in SIM_FIELDS}
    frame, loaded = clock["frameIndex"], identity["loadedFrameIndex"]
    frames_since_load = frame - loaded if all(map(_natural, (frame, loaded))) and frame >= loaded else None
    if raw.get("cityLoaded") is not True or raw.get("isLoading") is not False:
        add("CITY_NOT_READY", label, city_loaded=raw.get("cityLoaded"), is_loading=raw.get("isLoading"))
    guid = identity["sessionGuid"]
    if not source_contract.compare_capture_sessions(identity, identity)[0] or not _natural(identity["editsSinceCheckpoint"]):
        add("SESSION_UNVERIFIED", label)
    if city and (guid != city.get("session_guid") or raw.get("cityName") != city.get("city_name")):
        add("CITY_MISMATCH", label)
    native_mode = _object(session.get("options")).get("unlimitedMoney")
    if mode is not None and native_mode is not (mode == "unlimited"):
        add("MODE_MISMATCH" if type(native_mode) is bool else "MODE_UNVERIFIED", label)
    if frames_since_load is None:
        add("LOAD_AGE_UNVERIFIED", label)
    elif frames_since_load < SETTLE_FRAMES:
        add("LOAD_NOT_SETTLED", label, frames_since_load=frames_since_load, required=SETTLE_FRAMES)
    last_save = session.get("lastSave")
    save_status = _object(last_save).get("status")
    if "lastSave" not in session or (last_save is not None and save_status not in
                                    ("queued", "running", "completed", "failed")):
        add("SAVE_LOAD_STATUS_UNVERIFIED", label, field="lastSave")
    elif save_status in ("queued", "running"):
        add("SAVE_LOAD_BUSY", label, field="lastSave", status=save_status)
    last_load = session.get("lastLoad")
    started_generation = _object(last_load).get("startedGeneration")
    generation = identity["loadGeneration"]
    if "lastLoad" not in session or (last_load is not None and (
            not _natural(started_generation) or not _natural(generation) or started_generation > generation)):
        add("SAVE_LOAD_STATUS_UNVERIFIED", label, field="lastLoad")
    elif last_load is not None and started_generation == generation:
        add("SAVE_LOAD_BUSY", label, field="lastLoad", started_generation=started_generation)
    speeds = (clock["selectedSpeed"], clock["effectiveSpeed"])
    if type(clock["paused"]) is not bool or not all(map(_speed, speeds)):
        add("SIMULATION_UNVERIFIED", label)
    if clock["forcedPauseKnown"] is not True or "forcedPause" not in sim:
        add("FORCED_PAUSE_UNVERIFIED", label)
    elif clock["forcedPause"] is not None:
        add("FORCED_PAUSE_ACTIVE", label, forced_pause=clock["forcedPause"])
    if not _natural(clock["autoPauseTargetFrame"]):
        add("TIMED_RUN_UNVERIFIED", label)
    elif clock["autoPauseTargetFrame"]:
        add("TIMED_RUN_ACTIVE", label, target_frame=clock["autoPauseTargetFrame"])
    return {"city_name": raw.get("cityName"), "identity": identity, "simulation": clock,
            "frames_since_load": frames_since_load}


_DEFINITION_GROUPS = frozenset({
    "TEMP_COMPONENT_PRESENT", "DELETED_AND_UPDATED", "DELETED_WITHOUT_UPDATED", "PERMANENT_FLAG_WITH_UPDATED",
    "PERMANENT_FLAG_WITHOUT_UPDATED", "SELECTION_SHAPE_WITH_UPDATED", "SELECTION_SHAPE_WITHOUT_UPDATED",
    "OTHER_UPDATED_DEFINITION", "OTHER_DEFINITION",
})


def _definition_observation(raw: Any) -> dict:
    observation = _object(raw)
    default, evidence = (_object(observation.get(key)) for key in ("defaultTool", "evidence"))

    def fields(value: dict, allowed: dict) -> dict:
        return {key: value[key] for key, kind in allowed.items()
                if key in value and (value[key] is None or type(value[key]) is kind)}

    default_fields = fields(default, {"state": str, "applyMode": str,
                                     "controlOverWorld": bool, "clearOrigin": str, "raycastFlags": int, "raycastDisableFlags": int,
                                     **dict.fromkeys(("stateKnown", "applyModeKnown", "lastRaycastFieldKnown"), bool)})
    raycast = default.get("lastRaycastEntity")
    if isinstance(raycast, dict):
        default_fields["lastRaycastEntity"] = fields(raycast, {"index": int, "version": int, "exists": bool})
    elif "lastRaycastEntity" in default and raycast is None:
        default_fields["lastRaycastEntity"] = None
    evidence_fields = fields(evidence, {**dict.fromkeys(("total", "updated", "deleted", "temporary"), int), "complete": bool})
    if isinstance(evidence.get("groups"), dict):
        evidence_fields["groups"] = {name: count for name, count in evidence["groups"].items()
                                     if name in _DEFINITION_GROUPS and _natural(count)}
    window = definition_evidence.window_proof(observation.get("windowProof"))
    return {"diagnostic_only": True, **fields(observation, {
                **dict.fromkeys(("status", "reason", "scopePrecheck"), str), "sameFrame": bool, "paused": bool}),
            "defaultTool": default_fields, "evidence": evidence_fields, **({"windowProof": window} if window else {})}


_RUNNING_DEFINITION_REFUSALS = frozenset({
    "NATIVE_DEFINITION_OBSERVATION_UNVERIFIED", "NATIVE_DEFAULT_TOOL_NOT_ACTIVE", "NATIVE_DEFAULT_STATE_NOT_IDLE",
    "NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE", "NATIVE_DEFAULT_OUTPUT_NOT_IDLE", "NATIVE_MATERIAL_RESIDUE_PRESENT",
    "FOREIGN_DEFINITION_ACTIVE", "NATIVE_DEFAULT_INPUT_NOT_VERIFIED",
})


def _running_definition_refusal(observation: dict, count: int, handshake: dict | None) -> str | None:
    """Screen a live nonzero window using the native projection, without requesting a pause."""
    default = _object(observation.get("defaultTool"))
    evidence = _object(observation.get("evidence"))
    state, mode = default.get("state"), default.get("applyMode")
    native = observation.get("scopePrecheck")
    if _text(state) and state != "Default":
        return "NATIVE_DEFAULT_STATE_NOT_IDLE"
    if _text(mode) and mode not in ("None", "Clear"):
        return "NATIVE_DEFAULT_OUTPUT_NOT_IDLE"
    if mode == "Clear" and definition_evidence.supports_native_window(handshake):
        if count == 0 and native == "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW":
            return None
        window = definition_evidence.window_proof(observation.get("windowProof"), phase="running")
        if window is None:
            return "NATIVE_DEFINITION_WINDOW_UNVERIFIED"
        if window["status"] == "BLOCKED":
            return window["reason"]
    if isinstance(native, str) and native in _RUNNING_DEFINITION_REFUSALS:
        return native
    complete = (observation.get("status") == "OBSERVED_NATIVE_DEFINITION_COMPONENTS"
                and observation.get("sameFrame") is True and observation.get("paused") is False
                and evidence.get("complete") is True and _natural(evidence.get("total")) and evidence["total"] == count
                and all(_natural(evidence.get(key)) and evidence[key] <= count for key in ("updated", "temporary")))
    if complete and evidence["updated"]:
        return "FOREIGN_DEFINITION_ACTIVE"
    if complete and evidence["temporary"]:
        return "NATIVE_MATERIAL_RESIDUE_PRESENT"
    if mode == "Clear":
        if count == 0 and native == "NATIVE_EMPTY_BASELINE_CLASSIC_WINDOW":
            return None
        if (complete and definition_evidence.supports_ui_handoff(handshake)
                and definition_evidence.ui_clear_candidate(observation, handshake=handshake, phase="running")):
            return None
        return "NATIVE_DEFAULT_CLEAR_OUTPUT_ACTIVE"
    if not (complete and state == "Default" and mode == "None" and default.get("lastRaycastFieldKnown") is True
            and native == "SCOPED_PREFLIGHT_REQUIRES_STABLE_PAUSE"):
        return "NATIVE_DEFINITION_OBSERVATION_UNVERIFIED"
    return None


def _tools_evidence(raw: dict, add, *, scoped_definitions: bool = False, require_paused: bool = False,
                    state: dict | None = None, handshake: dict | None = None) -> dict:
    route = "/build/tools/status"
    tools = raw.get("tools")
    active_tool = raw.get("activeTool")
    names = [_object(tool).get("tool") for tool in tools] if isinstance(tools, list) else []
    known_names = {name for name in names if _text(name)}
    if len(known_names) != len(names) or not TOOLS <= known_names:
        add("TOOL_LIST_UNVERIFIED", route)
    if not _text(active_tool):
        add("ACTIVE_TOOL_UNVERIFIED", route)
    elif active_tool != "DefaultToolSystem":
        add("ACTIVE_TOOL_BUSY", route, tool=active_tool)
    for tool in tools if isinstance(tools, list) else []:
        row = _object(tool)
        stage, active = row.get("stage"), row.get("active")
        if not _text(stage) or type(active) is not bool:
            add("TOOL_STAGE_UNVERIFIED", route, tool=row.get("tool"))
        elif stage != "Idle" or active:
            add("TOOL_BUSY", route, tool=row.get("tool"), stage=stage, active=active)
    residue = {key: _object(raw.get("residue")).get(key) for key in RESIDUE}
    for key, value in residue.items():
        if not _natural(value):
            add("RESIDUE_UNVERIFIED", route, field=key)
        elif value and (key != "definitions" or not scoped_definitions):
            add("RESIDUE_PRESENT", route, field=key, count=value)
    cleanup = {key: raw.get(key) for key in CLEANUP}
    for key, value in cleanup.items():
        if type(value) is not bool:
            add("CLEANUP_UNVERIFIED", route, field=key)
        elif value:
            add("CLEANUP_REQUIRED", route, field=key)
    result = {"active_tool": active_tool, "tools": tools, "residue": residue, "cleanup": cleanup}
    if isinstance(raw.get("definitionObservation"), dict):
        result["definition_observation"] = _definition_observation(raw["definitionObservation"])
    if scoped_definitions:
        proof = _object(raw.get("definitionBaseline"))
        baseline = definition_evidence.tool_baseline(raw, state=state, handshake=handshake) if require_paused else None
        pending = definition_evidence.passive_cleanup_sample(raw, state=state) if require_paused and baseline is None else None
        running_refusal = None
        count = residue["definitions"]
        observation = result.get("definition_observation", {})
        window = (definition_evidence.tool_window_proof(raw) if require_paused else observation.get("windowProof")) if (
            definition_evidence.supports_native_window(handshake)) else None
        window_detail = {"native_window_proof": window} if window is not None else {}
        known_clear = _object(observation.get("defaultTool")).get("applyMode") == "Clear"
        if not require_paused and _natural(count) and (count > 0 or known_clear):
            running_refusal = _running_definition_refusal(observation, count, handshake)
            if running_refusal is not None:
                default, evidence = (_object(observation.get(key)) for key in ("defaultTool", "evidence"))
                add(running_refusal, route, definition_count=count, default_state=default.get("state"),
                    apply_mode=default.get("applyMode"), updated=evidence.get("updated"), temporary=evidence.get("temporary"),
                    native_scope_precheck=observation.get("scopePrecheck"),
                    advice="当前不要为这张单暂停。保持原速，等原生工具与定义读数证实可安排短停后再复核，无需等定义总数归零。",
                    **window_detail)
        if require_paused and baseline is None:
            add("DEFINITION_RECOVERY_INCOMPLETE" if pending is not None else "DEFINITION_BASELINE_UNVERIFIED", route,
                native_status=proof.get("status"), reason=proof.get("reason"), **window_detail)
        result["definition_baseline"] = {
            "status": ("OBSERVED" if baseline is not None else "UNVERIFIED" if require_paused else
                       "RUNNING_PREREQUISITE_BLOCKED" if running_refusal is not None else "REQUIRES_PAUSED_BASELINE"),
            "native_status": proof.get("status"), "scene": baseline,
        }
        if isinstance(proof.get("reason"), str):
            result["definition_baseline"]["native_reason"] = proof["reason"]
        if pending is not None:
            result["definition_baseline"]["passive_terminal_count"] = pending["count"]
        if baseline is not None and "definitionRecovery" in raw:
            result["definition_baseline"]["retired_count"] = raw["definitionRecovery"]["retiredCount"]
    return result


def check(lock_token: str, *, require_paused: bool = False, lock_path: Path | None = None,
          transport=None) -> dict:
    """先运行中筛查，再用 require_paused 在外部停稳后独立复读。"""
    started = time.monotonic()
    lock_path = lock_path or bridge_guard.DEFAULT_LOCK_PATH
    result = {"kind": "construction_precheck_diagnostic", "authorization": False, "read_only": True,
              "status": "PRECHECK_BLOCKED", "checks": [], "reads": [], "candidate_slot": None,
              "require_paused": require_paused,
              "save_load_scope": "BRIDGE_REQUEST_RECORDS_AND_ROLLBACK_LEDGER"}

    def add(code: str, source: str, **detail: Any) -> None:
        result["checks"].append({"code": code, "source": source, **detail})

    def read(path: str) -> dict | None:
        if path not in READ_PATHS and path != DEFINITION_SAMPLE:
            raise AssertionError(path)
        since = time.monotonic()
        entry = {"path": path.split("?", 1)[0]}
        if path == DEFINITION_SAMPLE:
            entry["sample"] = "cleanup"
        result["reads"].append(entry)
        try:
            reply = bridge_guard.guarded_request("GET", path, role=bridge_guard.WRITER_ROLE,
                                                 lock_token=lock_token, lock_path=lock_path,
                                                 timeout=READ_TIMEOUT_S, transport=transport, return_http_error=True)
            entry["http_status"] = reply["status"]
            if reply["status"] != 200:
                detail = {}
                if entry["path"] == "/build/tools/status":
                    try:
                        failed = _object(json.loads(reply["body"]))
                    except (TypeError, ValueError):
                        failed = {}
                    detail = {f"native_{key}": failed[key] for key in ("error", "reason") if isinstance(failed.get(key), str)}
                    window = definition_evidence.window_proof(failed.get("windowProof"))
                    if window is not None:
                        detail["native_window_proof"] = window
                    if isinstance(failed.get("definitionObservation"), dict):
                        detail["definition_observation"] = _definition_observation(failed["definitionObservation"])
                add("BRIDGE_HTTP_ERROR", path, http_status=reply["status"], **detail)
                return None
            body = json.loads(reply["body"])
            if isinstance(body, dict):
                return body
            add("BRIDGE_RESPONSE_INVALID", path)
        except bridge_guard.BridgeGuardError as exc:
            add(exc.code, path)
        except (TypeError, ValueError):
            add("BRIDGE_RESPONSE_INVALID", path)
        finally:
            entry["wall_seconds"] = round(time.monotonic() - since, 4)
        return None

    def finish() -> dict:
        result["wall_seconds"] = round(time.monotonic() - started, 4)
        if not result["checks"]:
            result["status"] = "CHECKS_CLEAR_DIAGNOSTIC_ONLY"
        return result

    try:
        lock = bridge_guard.validate_work_order_lock(lock_token, lock_path=lock_path)
    except bridge_guard.BridgeGuardError as exc:
        add(exc.code, "work_order_lock")
        return finish()
    if lock["synthetic"] or work_order_lock.LOCAL_TRAFFIC_FIX in lock:
        add("ORDINARY_LIVE_LOCK_REQUIRED", "work_order_lock")
        return finish()
    result["work_order"] = {key: lock[key] for key in rollback_slots.IDENTITY}
    ledger_path = work_order_lock.ledger_path(lock_path)
    try:
        ledger = work_order_lock.read_ledger(ledger_path)
    except work_order_lock.LockError as exc:
        add("LEDGER_CORRUPT", "rollback_ledger", detail=str(exc))
        return finish()
    blocked = work_order_lock.rollback_block(lock, ledger_path)
    if blocked:
        add("ROLLBACK_BLOCKED", "rollback_ledger", detail=blocked)
        return finish()
    city = _object((ledger or {}).get("cities", {}).get(work_order_lock.city_key(lock["save_id"], False)))
    if not _text(city.get("session_guid")) or not _text(city.get("city_name")):
        add("CITY_UNREGISTERED", "rollback_ledger")
        return finish()

    mode = None
    try:
        mode, _, _, _ = resolve_mode(None, profile_path=lock_path.parent / "save-profile.json",
                                     save_id=lock["save_id"], synthetic=False)
    except (OSError, ValueError, AttributeError) as exc:
        add("MODE_UNVERIFIED", "save_profile", detail=str(exc))
    result["mode"] = mode

    ping = read("/ping")
    result["bridge_version"] = (ping or {}).get("version")
    if ping is None:
        return finish()
    version = ping.get("version")
    scoped_definitions = version in definition_evidence.BRIDGE_VERSIONS
    allowed_versions = (BRIDGE_VERSION, *definition_evidence.BRIDGE_VERSIONS)
    if (ping.get("ok") is not True or version not in allowed_versions
            or scoped_definitions and not definition_evidence.supports_definitions(ping)):
        add("BRIDGE_VERSION_UNVERIFIED", "/ping", version=version, expected=list(allowed_versions))
        return finish()
    before_raw = read("/state")
    if before_raw is None:
        return finish()
    before = result["before"] = _state_evidence(before_raw, city, mode, add, "state_before")
    generation = ping.get("loadGeneration")
    if ping.get("isLoading") is not False or not _natural(generation) or generation != before["identity"]["loadGeneration"]:
        add("PING_LOAD_UNVERIFIED", "/ping", load_generation=generation, is_loading=ping.get("isLoading"))
    if any(item["code"] in {"CITY_MISMATCH", "SESSION_UNVERIFIED", "CITY_NOT_READY", "PING_LOAD_UNVERIFIED"}
           for item in result["checks"]):
        return finish()

    tools = read(DEFINITION_SAMPLE if scoped_definitions and require_paused else "/build/tools/status")
    if tools is not None:
        result["tools"] = _tools_evidence(tools, add, scoped_definitions=scoped_definitions,
                                          require_paused=require_paused, state=before_raw, handshake=ping)
    catalog = read("/game/saves")
    if catalog is not None:
        if not _catalog_complete(catalog):
            add("SAVE_CATALOG_UNVERIFIED", "/game/saves")
        else:
            try:
                slot, needs = _SlotCheck(lock_path, catalog).candidate(lock)
            except rollback_slots.Stop as exc:
                add(exc.code, "rollback_slots", detail=exc.reason)
            else:
                result["candidate_slot"] = slot
                if needs:
                    add("SLOT_APPROVAL_REQUIRED", "rollback_slots", reasons=needs)

    after_raw = read("/state")
    if after_raw is not None:
        after = result["after"] = _state_evidence(after_raw, city, mode, add, "state_after")
        first, last = before["simulation"], after["simulation"]
        if before["identity"] != after["identity"] or before["city_name"] != after["city_name"]:
            add("SCENE_CHANGED", "state_bracket")
        first_frame, last_frame = first["frameIndex"], last["frameIndex"]
        if all(map(_natural, (first_frame, last_frame))) and last_frame < first_frame:
            add("FRAME_REGRESSED", "state_bracket", first_frame=first_frame, last_frame=last_frame)
        clock = (first, last)
        if require_paused:
            if (first_frame != last_frame or not all(
                    sim["paused"] is True and sim["selectedSpeed"] == sim["effectiveSpeed"] == 0 for sim in clock)):
                add("PAUSED_FRAME_UNVERIFIED", "state_bracket", first_frame=first_frame, last_frame=last_frame)
        elif (first["selectedSpeed"] != last["selectedSpeed"] or not all(
                sim["paused"] is False and all(_speed(sim[key]) and sim[key] > 0
                                              for key in ("selectedSpeed", "effectiveSpeed")) for sim in clock)):
            add("RUNNING_SPEED_UNVERIFIED", "state_bracket",
                before={key: first[key] for key in ("paused", "selectedSpeed", "effectiveSpeed")},
                after={key: last[key] for key in ("paused", "selectedSpeed", "effectiveSpeed")})
    return finish()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock-token", required=True, help="当前已持普通工单锁的令牌")
    parser.add_argument("--require-paused", action="store_true", help="默认核同一选速的运行态；此参数改核首尾原生同帧零速")
    args = parser.parse_args(argv)
    report = check(args.lock_token, require_paused=args.require_paused)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["checks"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
