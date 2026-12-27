"""施工员入口。在暂停的同一现场按正式局部回执换型一次。"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

import bridge_guard
import city_facts
import definition_evidence as definitions
import local_traffic_admission as admission
import local_traffic_observe as observe
import plan_executor as pe
import rollback_slots
from source_contract import CAPTURE_SESSION_FIELDS
import work_order_lock
from _common import ModeUnknown, resolve_mode


ROUTE = "/build/road/replace"
PREVIEW_ROUTE = "/build/preview/road/replace"
IDENTITY = ("save_id", "run_id", "synthetic", "revision")
STOP_LINES = ("deadlocks", "no_water", "no_power", "sewage_backup")
LIFELINES = ("electricity", "water", "sewage")
TRACE_FIELDS = ("sent_revision", "sent_at", "sent_frame", "response", "local_traffic")
ASSET_GAME_RELEASE = admission.NATIVE_UTILITY_GAME_RELEASE
ASSET_BRIDGE_VERSION = "0.9.0-searoc.8"
ASSET_BRIDGE_VERSIONS = (ASSET_BRIDGE_VERSION, *admission.NATIVE_UTILITY_BRIDGE_VERSIONS)
ROAD_DEFINITION_CAPABILITY = "scopedRoadDefinitions"
# The locked native RoadReplacePreviewImpact labels have distinct fields.
_PREVIEW_ENTITY_TYPES = frozenset((
    "AREA", "ATTACHED_OBJECT", "BUILDING", "CONNECTION_LANE", "EDGE_LANE", "JUNCTION_CONTROL", "NET_AGGREGATE", "NET_EDGE",
    "NET_NODE", "OBJECT", "OTHER_LANE", "ROAD_EDGE", "ROUTE_ELEMENT", "TRANSPORT_STOP", "UNKNOWN", "WATER_SOURCE", "ZONE_BLOCK",
))
_PREVIEW_READ_FAILURES = frozenset((
    "simulation_frame_unavailable", "preview_frame_changed", "modified_count_mismatch", "native_read_unavailable",
))
_PREVIEW_ENTRY_REASONS = frozenset((
    "temp_entity_deleted", "original_not_live", "exact_target_road", "target_road_unverified", "outside_target_road",
    "native_type_unverified", "lane_owned_outside_target", "lane_temp_flags_unverified", "lane_scope_unverified",
    "target_edge_lane",
))


def _local_post(bridge: pe._Bridge, path: str, params: dict, *, definition_baseline: dict | None = None) -> tuple[int, Any]:
    request = {**params, "invert": str(params["invert"]).lower()}
    approved = definition_baseline["sha256"] if definition_baseline is not None else None
    if approved is not None:
        request["approvedDefinitionBaseline"] = approved
    query = urlencode(request)
    response = bridge_guard.guarded_request("POST", f"{path}?{query}", role=bridge.role, lock_token=bridge.token,
                                           transport=bridge.transport, return_http_error=True, local_traffic_execution=True,
                                           local_traffic_definition_baseline=approved)
    body = response.get("body")
    try:
        body = json.loads(body)
    except (TypeError, ValueError):
        pass  # 非 JSON 应答也要随结果保留
    return response["status"], body


def _mode(order: dict, lock_path: Path) -> None:
    try:
        mode, _, _, _ = resolve_mode(None, profile_path=lock_path.parent / "save-profile.json", save_id=order["save_id"],
                                     synthetic=order["synthetic"])
    except ModeUnknown as exc:
        raise pe.Halt("LOCAL_MODE_UNKNOWN", str(exc)) from exc
    if mode != "unlimited":
        raise pe.Halt("LOCAL_MODE_DENIED", "局部准入仅支持已锁定的无限资金存档")


def _load(path: Path) -> dict[str, Any]:
    value = pe.load_json(str(path))
    if not isinstance(value, dict):
        raise pe.Halt("LOCAL_INPUT_INVALID", f"须提供 JSON 对象：{path}")
    return value


def _validate(order: dict, receipt: dict | None, tia: dict, evidence: dict, *, synthetic_ok: bool, after: bool = False) -> dict:
    accepted = (admission.validate_for_preview(order, tia, evidence) if receipt is None
                else admission.verify_receipt(receipt, order, tia, evidence, after=after))
    _, held = pe._check_order(order)
    step, = order["steps"]
    if held.get(step["op_id"]) or held.get(step.get("source")):
        raise pe.Halt("CONSULTATION_HELD", held)
    if (order.get("synthetic") is not False and not synthetic_ok
            or step.get("route") != ROUTE or step.get("expect", {}).get("kind") != "roadwork_replace"):
        raise pe.Halt("LOCAL_ORDER_INVALID", "须是真实单段道路原位换型工单")
    if after:
        _sent(order, accepted)
        return accepted
    if (step.get("state") != "pending" or type(step.get("attempts")) is not int or step["attempts"] != 0
            or step.get("was_sent") or "local_traffic" in step["result"] or "sent_at" in step["result"]):
        raise pe.Halt("LOCAL_ORDER_ALREADY_USED", "只有未尝试的待办工单能接单，已发出的工单须人工核查")
    return accepted


def _sent(order: dict, accepted: dict) -> dict:
    step, = order["steps"]
    result = step["result"]
    local = result.get("local_traffic")
    if (step["state"] not in ("sent", "unknown") or type(step["attempts"]) is not int or step["attempts"] != 1
            or not isinstance(local, dict) or local.get("admission_sha256") != accepted["sha256"]
            or local.get("session") != accepted["session"] or local.get("params") != admission.replacement_params(accepted["target"])
            or result.get("sent_revision") != order["revision"] or result.get("sent_frame") != accepted["session"]["frame"]
            or not pe._text(result.get("sent_at")) or not isinstance(local.get("before"), dict)):
        raise pe.Halt("LOCAL_SENT_RECORD_INVALID", "工单没有与本次准入对应的单次发送记录")
    if "trace_sha256" in result and result["trace_sha256"] != trace_digest(result):
        raise pe.Halt("LOCAL_SENT_RECORD_INVALID", "原施工记录指纹不一致")
    return result


def trace_digest(result: dict) -> str:
    return admission._digest({key: result.get(key) for key in TRACE_FIELDS})


def _observed(bridge: pe._Bridge, order: dict, accepted: dict, evidence: dict, *, after: bool = False) -> dict:
    scene = observe.observe(bridge.read, accepted["target"], identity={key: order[key] for key in IDENTITY},
                            protected=evidence["protected"]["objects"], after=after)
    lines = scene.get("stop_lines") or {}
    if any(type(lines.get(key)) is int and lines[key] > 0 for key in STOP_LINES):
        raise pe.Halt("LOCAL_STOP_LINE", scene)
    if any(type(lines.get(key)) is not int or lines[key] != 0 for key in STOP_LINES):
        raise pe.Halt("LOCAL_STOP_LINES_UNKNOWN", scene)
    if scene.get("session") != accepted["session"]:
        raise pe.Halt("LOCAL_SESSION_CHANGED", scene)
    if scene.get("issues"):
        raise pe.Halt("LOCAL_READBACK_INCOMPLETE", scene)
    if any(scene.get(key) != accepted[key] for key in ("bridge_version", "game_version")):
        raise pe.Halt("LOCAL_VERSION_CHANGED", scene)
    upper = scene["observed_road"].get("length_upper_bound_m")
    # Native utility observations use the analyst's bound Curve reading and the native true preview.
    # After the send, _check_after still requires the same live geometry before the analyst's own recheck.
    if "native_utility_road" not in accepted and not admission._local_length(upper):
        raise pe.Halt("LOCAL_LENGTH_UNVERIFIED", {"length_upper_bound_m": upper, "observed_road": scene["observed_road"]})
    return scene


def _junctions(scene: dict, target_road: dict, *, controls: bool = False) -> list[dict]:
    junctions = []
    for node in scene["junctions"]:
        row = {key: node[key] for key in ("node", "traffic_lights", "complete")}
        approaches = []
        for arm in node["approaches"]:
            target = arm["road"] == target_road
            road = "target" if controls and target else arm["road"]
            reading = {"road": road, "crosswalk": arm["crosswalk"]}
            if controls:
                reading.update({key: arm.get(key) for key in ("crosswalk_setting", "ban")})
                # Lane counts, lane turns and edge orientation on the replaced road can legitimately change.
                if not target:
                    reading.update({key: arm.get(key) for key in ("end", "bearing", "lanes_in", "lanes_out", "turns", "unsafe_turns")})
            approaches.append(reading)
        row["approaches"] = sorted(approaches, key=lambda item: pe._sha256(item))
        if controls:
            row.update({key: node[key] for key in ("control", "position", "roads_connected", "segments_connected",
                                                  "roundabout", "part_of_building", "outside_connection")})
            adjacent = [item for item in node["adjacent"] if item["road"] != target_road]
            row["adjacent"] = sorted(adjacent, key=lambda item: pe._sha256(item))
        junctions.append(row)
    return junctions


def _check_native_identity(first: dict, current: dict, *, saved: bool) -> None:
    a, b = (scene["scene_before"]["identity"] for scene in (first, current))
    if any(a[key] != b[key] for key in CAPTURE_SESSION_FIELDS if not saved or key != "editsSinceCheckpoint"):
        raise pe.Halt("LOCAL_UTILITY_OBSERVATION_CHANGED", "读档身份已变化，须重新采证")


def _match_evidence(scene: dict, accepted: dict, evidence: dict, *, saved: bool = False) -> None:
    target = accepted["target"]
    road = scene["observed_road"]
    expected = {"road": target["road"], "prefab": target["from_prefab"], "native_path": target["native_path"],
                "width_m": target["width_m"], "length_m": target["length_m"]}
    if any(road.get(key) != value for key, value in expected.items()):
        raise pe.Halt("LOCAL_TARGET_CHANGED", {"expected": expected, "observed_road": road})
    if "native_utility_road" in accepted:
        observation = evidence["observation"]
        _check_native_identity(observation, scene, saved=saved)
        if road != observation["observed_road"]:
            raise pe.Halt("LOCAL_UTILITY_OBSERVATION_CHANGED", "实时道路几何或端点与采数专员的原始观察不一致")
    if _junctions(scene, target["road"]) != _junctions(evidence, target["road"]):
        raise pe.Halt("LOCAL_JUNCTION_CHANGED", scene["junctions"])
    protected = evidence["protected"]["objects"]
    fields = ("entity", "prefab", "position")
    readback = scene["protected_readback"]
    if len(readback) != len(protected) or any(wanted[key] != item.get(key) for wanted, item in zip(protected, readback)
                                              for key in fields if key in wanted):
        raise pe.Halt("LOCAL_PROTECTED_CHANGED", scene["protected_readback"])


def _same_before(first: dict, current: dict, *, saved: bool = False) -> None:
    fields = ["observed_road", "junctions", "protected_readback", "stop_lines", "bridge_version", "game_version"]
    if not saved:
        fields.append("edits_since_checkpoint")
    if changed := [key for key in fields if first[key] != current[key]]:
        raise pe.Halt("LOCAL_SITE_CHANGED", {"fields": changed, "observed": current})
    if first["bridge_version"] in admission.NATIVE_UTILITY_BRIDGE_VERSIONS:
        _check_native_identity(first, current, saved=saved)


def _state(bridge: pe._Bridge, order: dict, accepted: dict, *, edits: int | None = None) -> dict:
    state = pe._game_state(bridge, order)
    session, simulation = state.get("session"), state.get("simulation")
    if not isinstance(session, dict) or not isinstance(simulation, dict):
        raise pe.Halt("LOCAL_STATE_CHANGED", "桥未返回可核对的读档身份和暂停状态")
    clock = {"session_guid": session.get("sessionGuid"), "load_generation": session.get("loadGeneration"),
             "frame": simulation.get("frameIndex")}
    options = session.get("options")
    if not isinstance(options, dict) or options.get("unlimitedMoney") is not True:
        raise pe.Halt("LOCAL_MODE_MISMATCH", "实时载入会话未确认无限资金")
    if (clock != accepted["session"] or type(clock["load_generation"]) is not int or type(clock["frame"]) is not int
            or simulation.get("paused") is not True or type(session.get("editsSinceCheckpoint")) is not int
            or (edits is not None and session["editsSinceCheckpoint"] != edits)):
        raise pe.Halt("LOCAL_STATE_CHANGED", {"session": clock, "paused": simulation.get("paused"),
                                             "edits_since_checkpoint": session.get("editsSinceCheckpoint")})
    return state


def _definition_handshake(bridge: pe._Bridge, version: str) -> dict:
    handshake = bridge.read("/ping")
    if (not definitions.supports_stable_isolation(handshake)
            or handshake.get("version") != version
            or ROAD_DEFINITION_CAPABILITY not in handshake["capabilities"]):
        raise pe.Halt("LOCAL_ROAD_DEFINITION_CAPABILITY_UNVERIFIED", "当前桥版本与本单道路换型的原生定义隔离能力不匹配")
    return handshake


def _read_definition_baseline(bridge: pe._Bridge, order: dict, accepted: dict, edits: int) -> dict:
    handshake = _definition_handshake(bridge, accepted["bridge_version"])
    state = _state(bridge, order, accepted, edits=edits)
    status = bridge.read("/build/tools/status", sample="cleanup")
    sampled = definitions.tool_baseline(status, state=state, handshake=handshake)
    if sampled is None or sampled.get("isolation") != definitions.STABLE_ISOLATION:
        proof = status.get("definitionBaseline")
        native_status = proof.get("status") if isinstance(proof, dict) else None
        window = definitions.tool_window_proof(status)
        raise pe.Halt("LOCAL_DEFINITION_BASELINE_UNVERIFIED", {
            "reason": "当前暂停场景没有经稳定隔离认证的原生定义基线",
            "native_status": native_status if native_status in ("OBSERVED", definitions.PASSIVE_STATUS) else None,
            **({"native_window_proof": window} if window else {}),
        })
    _state(bridge, order, accepted, edits=edits)
    return sampled


def _baseline(bridge: pe._Bridge, order: dict, accepted: dict, lock_path: Path) -> dict:
    saved = rollback_slots.Rollback(bridge.token, lock_path=lock_path, transport=bridge.transport).save()
    if saved.get("ok") is not True or saved.get("code") != "SAVED":
        raise pe.Halt("LOCAL_BASELINE_FAILED", saved)
    slot = saved.get("slot")
    frame = accepted["session"]["frame"]
    if not work_order_lock.is_rollback_slot(slot) or type(saved.get("frame")) is not int or saved["frame"] != frame:
        raise pe.Halt("LOCAL_BASELINE_MISMATCH", saved)
    state = _state(bridge, order, accepted)
    saves = bridge.read("/game/saves")["saves"]
    pe._check_baseline(order, slot, saves)
    pe._check_registered(order, slot, saves, str(lock_path), state["session"])
    ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(lock_path))
    record = ledger["slots"][slot]
    if (record.get("run_id") != order["run_id"] or type(record.get("frame")) is not int or record["frame"] != frame
            or record.get("abandoned") is not False):
        raise pe.Halt("LOCAL_BASELINE_MISMATCH", saved)
    return saved


def _lane_counts(road: dict, *, reverse: bool = False) -> tuple[int, int]:
    lanes = (road.get("lanes_forward"), road.get("lanes_backward"))
    if any(type(value) is not int or value <= 0 for value in lanes):
        raise pe.Halt("LOCAL_LANES_UNKNOWN", road)
    return lanes[::-1] if reverse else lanes


def _planned_lanes(bridge: pe._Bridge, before: dict, accepted: dict) -> list[int]:
    facts = bridge.read("/city/facts", sections="settings")
    if (type(facts.get("frameIndex")) is not int or facts["frameIndex"] != accepted["session"]["frame"]
            or facts.get("simulationPaused") is not True or "stalenessWarning" not in facts or facts["stalenessWarning"] is not None
            or facts.get("bridgeVersion") != accepted["bridge_version"] or facts.get("gameVersion") != accepted["game_version"]):
        raise pe.Halt("LOCAL_ASSET_LANES_UNKNOWN", "当前道路通行设置与批准的暂停帧或版本不一致")
    settings = city_facts.sections({city_facts.BLOCK: facts}).get("settings", {})
    if (settings.get("leftHandTraffic") is not False or accepted["game_version"].split(maxsplit=1)[0] != ASSET_GAME_RELEASE
            or accepted["bridge_version"] not in ASSET_BRIDGE_VERSIONS):
        raise pe.Halt("LOCAL_ASSET_LANES_UNKNOWN", "目标车道基准只适用于已核版本的右侧通行原版资产")
    target = accepted["target"]
    expected_native = target["native_path"][::-1] if target["invert"] else target["native_path"]
    if any(math.dist(native, planned) >= pe.city_plan.SNAP_M for native, planned in zip(expected_native, target["path"])):
        raise pe.Halt("LOCAL_LANE_DIRECTION_CHANGED", "目标道路的顺向不能对应到批准的车道增加方向")
    layout = pe.city_plan.ASYM.get(target["prefab"])
    if layout is None or layout[2] != target["target_width_m"] or before["target"].get("target_width_m") != layout[2]:
        raise pe.Halt("LOCAL_ASSET_LANES_UNKNOWN", "目标资产缺少对应的车道基准或实测宽度不符")
    old = _lane_counts(before["observed_road"])
    forward, backward, _ = layout
    old_forward, old_backward = old[::-1] if target["invert"] else old
    if forward <= old_forward or forward <= backward or backward < old_backward:
        raise pe.Halt("LOCAL_LANE_DIRECTION_CHANGED", "目标资产不能按批准方向增加车道并保留反向原有车道")
    return [forward, backward]


def _check_after(before: dict, after: dict, target: dict) -> None:
    old, new = before["observed_road"], after["observed_road"]
    prior_entity = after.get("old_entity")
    expected_native = target["native_path"][::-1] if target["invert"] else target["native_path"]
    if (new.get("prefab") != target["prefab"] or new.get("native_path") != expected_native
            or new.get("width_m") != target["target_width_m"] or new.get("length_m") != target["length_m"]
            or prior_entity not in (None, {"road": new["road"], "prefab": new["prefab"]})):
        raise pe.Halt("LOCAL_REPLACEMENT_UNCONFIRMED", after)
    road_endpoints = ("start", "end", "start_node", "end_node")
    old_endpoints = ("end", "start", "end_node", "start_node") if target["invert"] else road_endpoints
    expected = tuple(old[key] for key in old_endpoints)
    controls = old["controls"]
    if target["invert"]:
        controls = controls[3:] + controls[:3]
    if (tuple(new[key] for key in road_endpoints) != expected or new["controls"] != controls
            or old["part_of_building"] != new["part_of_building"] or old["native"] != new["native"]):
        raise pe.Halt("LOCAL_GEOMETRY_CHANGED", {"before": old, "after": new})
    old_forward, old_backward = _lane_counts(old, reverse=target["invert"])
    forward, backward = _lane_counts(new)
    if [forward, backward] != before["planned_lanes"] or forward <= old_forward or forward <= backward or backward < old_backward:
        raise pe.Halt("LOCAL_LANE_DIRECTION_CHANGED", {"before": old, "after": new})
    if _junctions(before, old["road"], controls=True) != _junctions(after, new["road"], controls=True):
        raise pe.Halt("LOCAL_JUNCTION_CHANGED", after["junctions"])
    if before["protected_readback"] != after["protected_readback"]:
        raise pe.Halt("LOCAL_PROTECTED_CHANGED", after["protected_readback"])
    if any(before[key] != after[key] for key in ("bridge_version", "game_version")):
        raise pe.Halt("LOCAL_VERSION_CHANGED", after)


def _pause_if_running(bridge: pe._Bridge, order: dict, accepted: dict) -> dict:
    try:
        state = pe._game_state(bridge, order)
        session = state.get("session") or {}
        expected = accepted["session"]
        if (session.get("sessionGuid"), session.get("loadGeneration")) != (expected["session_guid"], expected["load_generation"]):
            return {"paused": None, "reason": "存档载入已变化"}
        if state["simulation"].get("paused") is True:
            return {"paused": True}
        status, body = bridge.call("POST", "/sim/control", {"paused": True})
        state = pe._game_state(bridge, order)
        return {"paused": state["simulation"].get("paused") is True, "response": {"status": status, "body": body}}
    except (pe.Halt, bridge_guard.BridgeGuardError, KeyError, TypeError) as exc:
        return {"paused": None, **_problem(exc)}


def _problem(exc: BaseException) -> dict:
    return {"code": getattr(exc, "code", "INTERRUPTED" if isinstance(exc, KeyboardInterrupt) else "LOCAL_RUN_FAILED"),
            "reason": getattr(exc, "reason", getattr(exc, "detail", str(exc)))}


class _PreviewFailure(pe.Halt):
    def __init__(self, cause: BaseException, diagnostic: dict) -> None:
        problem = _problem(cause)
        reason = problem["reason"]
        entries = diagnostic.get("native_impact", {}).get("entries", [])
        if isinstance(cause, admission.Denied) and any(
                isinstance(entry, dict) and not {"classification", "reason"} <= entry.keys() for entry in entries):
            # The admission error can include raw strings from those two fields.
            reason = "预演修改明细含缺失或无法识别的分类或原因，字段位置见诊断"
        super().__init__(problem["code"], reason)
        self.diagnostic = {**diagnostic, "failure_code": problem["code"]}


def _preview_fields(value: Any, fields: dict[str, type | frozenset[str]], path: str, issues: list[str], *,
                    nullable: tuple[str, ...] = ()) -> dict | None:
    """Project locked native scalars and attribute any projection loss to its field."""
    if not isinstance(value, dict):
        issues.append(f"{path}_not_object")
        return None
    result = {}
    for key, expected in fields.items():
        field = f"{path}.{key}"
        if key not in value:
            issues.append(f"{field}_missing")
            continue
        item = value[key]
        if item is None and key in nullable:
            result[key] = None
            continue
        if isinstance(expected, frozenset):
            if type(item) is not str:
                issues.append(f"{field}_invalid_type")
                continue
            if item not in expected:
                issues.append(f"{field}_unknown_label")
                continue
        elif type(item) is not expected:
            issues.append(f"{field}_invalid_type")
            continue
        elif expected is int and not -(2**31) <= item < 2**32:
            issues.append(f"{field}_out_of_bounds")
            continue
        result[key] = item
    return result


def _preview_entry(value: Any, path: str, issues: list[str]) -> dict | None:
    entry = _preview_fields(value, {
        "countsAsModified": bool, "classification": frozenset(("EXTERNAL", "TARGET_DERIVED", "TARGET_ROAD", "UNKNOWN")),
        "reason": _PREVIEW_ENTRY_REASONS, "tempType": _PREVIEW_ENTITY_TYPES, "originalType": _PREVIEW_ENTITY_TYPES,
        "tempFlags": int, "tempDeleted": bool,
    }, path, issues, nullable=("originalType",))
    if entry is None:
        return None
    refs = {"index": int, "version": int}
    lanes = dict.fromkeys(("startOwnerIndex", "middleOwnerIndex", "endOwnerIndex", "connectedStartCount",
                           "connectedEndCount", "ownerBufferMatches"), int)
    for fields, group in ((refs, ("temp", "original", "tempOwner", "originalOwner")), (lanes, ("tempLane", "originalLane"))):
        for key in group:
            field = f"{path}.{key}"
            if key not in value:
                issues.append(f"{field}_missing")
                continue
            if value[key] is None and key != "temp":
                entry[key] = None
            else:
                projected = _preview_fields(value[key], fields, field, issues, nullable=("ownerBufferMatches",))
                if projected is not None:
                    entry[key] = projected
    return entry


def _preview_diagnostic(stage: str, status: int, body: Any, order: dict, accepted: dict) -> dict:
    """Retain a failure-only projection of the exact response, without making a preview receipt."""
    frame = accepted["session"]
    diagnostic = {"kind": "local_traffic_preview_diagnostic", "usable_for_admission": False, "stage": stage,
                  "http_status": status, "wo_id": order["wo_id"], "identity": {key: order[key] for key in IDENTITY},
                  "expected_frame": frame["frame"], "load_generation": frame["load_generation"],
                  "expected_session_guid": frame["session_guid"],
                  "bridge_version": accepted["bridge_version"], "target_road": accepted["target"]["road"],
                  "projection_complete": False, "issues": []}
    issues = diagnostic["issues"]
    if not isinstance(body, dict):
        issues.append("response_not_json_object")
        return diagnostic
    diagnostic["native_coverage"] = _preview_fields(body.get("coverage"), {"gameValidated": bool}, "coverage", issues)
    outcome = body.get("result")
    if not isinstance(outcome, dict):
        issues.append("result_missing" if "result" not in body else "result_not_object")
        return diagnostic
    diagnostic["native_counts"] = _preview_fields(outcome, {
        "modified": int, "createdCount": int, "createdTruncated": bool, "deletedCount": int, "deletedTruncated": bool,
    }, "result", issues)
    impact = outcome.get("roadReplaceImpact")
    if not isinstance(impact, dict):
        issues.append("roadReplaceImpact_missing" if "roadReplaceImpact" not in outcome else "roadReplaceImpact_not_object")
        return diagnostic
    detail = _preview_fields(impact, {
        "schemaVersion": int, "coverage": frozenset(("ECS_TEMP_QUERY",)), "observedFrame": int, "modifiedCount": int,
        "additionalCount": int, "complete": bool, "truncated": bool, "reason": _PREVIEW_READ_FAILURES,
    }, "roadReplaceImpact", issues, nullable=("observedFrame", "reason"))
    for key in ("targetRoad", "targetPrefab"):
        if key in impact:
            detail[key] = _preview_fields(impact[key], {"index": int, "version": int}, f"roadReplaceImpact.{key}", issues)
        else:
            issues.append(f"roadReplaceImpact.{key}_missing")
    diagnostic["native_impact"] = detail
    entries = impact.get("entries")
    if isinstance(entries, list):
        detail["entries"] = [_preview_entry(item, f"roadReplaceImpact.entries[{index}]", issues)
                             for index, item in enumerate(entries[:admission.MAX_PREVIEW_IMPACT_ENTRIES])]
        diagnostic["received_entries"] = len(entries)
        diagnostic["retained_entries"] = len(detail["entries"])
        diagnostic["diagnostic_entries_truncated"] = len(entries) > len(detail["entries"])
        if diagnostic["diagnostic_entries_truncated"]:
            issues.append("roadReplaceImpact.entries_projection_truncated")
    else:
        issues.append("roadReplaceImpact.entries_missing" if "entries" not in impact else "roadReplaceImpact.entries_not_list")
    diagnostic["projection_complete"] = not issues
    if detail.get("complete") is False:
        issues.append("roadReplaceImpact_native_incomplete")
    if detail.get("truncated") is True:
        issues.append("roadReplaceImpact_native_truncated")
    return diagnostic


def _confirmed(response: dict, road: dict, target: dict) -> bool:
    body = response.get("body")
    if (response.get("status") != 200 or not isinstance(body, dict) or type(body.get("replaced")) is not int
            or body["replaced"] != 1 or body.get("prefab") != target["prefab"] or body.get("inverted") is not target["invert"]):
        return False
    roads = body.get("roads")
    return (isinstance(roads, list) and len(roads) == 1 and isinstance(roads[0], dict)
            and roads[0].get("road") == road["road"])


def acknowledgement_lost(response: dict) -> bool:
    status = response.get("status")
    return response.get("transport_error") is True or (type(status) is int and 500 <= status < 600)


def verify_after(bridge: pe._Bridge, order: dict, accepted: dict, evidence: dict, *, before: dict, response: dict) -> dict:
    """只读现场，核对换型、方向、节点、保护对象和四条停手线。保留三类连续性的实际可观测结果。"""
    after = _observed(bridge, order, accepted, evidence, after=True)
    _check_after(before, after, accepted["target"])
    acknowledged = _confirmed(response, after["observed_road"], accepted["target"])
    if not acknowledged and not acknowledgement_lost(response):
        raise pe.Halt("LOCAL_RESPONSE_UNCONFIRMED", {"response": response, "after": after})
    edits = after["edits_since_checkpoint"]
    if edits != before["edits_since_checkpoint"] + 1:
        raise pe.Halt("LOCAL_RESPONSE_UNCONFIRMED", {"response": response, "after": after})
    if accepted["bridge_version"] in definitions.BRIDGE_VERSIONS:
        step, = order["steps"]
        preview = (step["result"].get("local_traffic") or {}).get("preview") or {}
        saved = preview.get("definition_baseline")
        scoped_preview = definitions.preview_scope(preview.get("body"), before=saved, state=before["scene_before"])
        body = response.get("body")
        if (not isinstance(saved, dict) or saved.get("isolation") != definitions.STABLE_ISOLATION
                or scoped_preview != saved or preview.get("params") != admission.replacement_params(accepted["target"])
                or not acknowledged or body.get("applied") is not True or body.get("resultVerified") is not True
                or (saved.get("isolationVariant") is None and body.get("nativeDefaultContinuity") is not True)
                or definitions.operation_scope(body, before=saved) is None):
            raise pe.Halt("LOCAL_DEFINITION_APPLY_UNVERIFIED", {"response": response, "after": after})
        current = _read_definition_baseline(bridge, order, accepted, edits)
        if not definitions.same_baseline(saved, current, edit_delta=1):
            raise pe.Halt("LOCAL_DEFINITION_APPLY_UNVERIFIED", {
                "reason": "正式应用后原生定义集合、场景或操作计数不符", "after": after,
                "expected_baseline": saved, "observed_baseline": current,
            })
        after["definition_baseline"] = current
        after["response_status"] = "ACKNOWLEDGED"
        return after
    tools = bridge.read("/build/tools/status").get("tools")
    if not isinstance(tools, list) or not tools or any(not isinstance(tool, dict) or tool.get("stage") != "Idle" for tool in tools):
        raise pe.Halt("LOCAL_RESPONSE_UNCONFIRMED", {"response": response, "after": after, "tools": tools})
    _state(bridge, order, accepted, edits=edits)
    after["response_status"] = "ACKNOWLEDGED" if acknowledged else "NO_ACKNOWLEDGEMENT_SITE_CONFIRMED"
    return after


def utilities_confirmed(after: dict) -> bool:
    checks = after["continuity"]
    return all((checks.get(key) or {}).get("continuous") is True and (checks.get(key) or {}).get("preserved") is True
               for key in LIFELINES)


def _send(path: Path, order: dict, accepted: dict, evidence: dict, bridge: pe._Bridge,
          params: dict, baseline: dict, before: dict, preview: dict) -> dict:
    definition_baseline = preview.get("definition_baseline")
    if accepted["bridge_version"] in definitions.BRIDGE_VERSIONS:
        current = _read_definition_baseline(bridge, order, accepted, before["edits_since_checkpoint"])
        if not definitions.same_baseline(definition_baseline, current):
            raise pe.Halt("LOCAL_DEFINITION_BASELINE_CHANGED", {
                "reason": "原生定义基线在真预演与正式发送之间发生变化",
                "expected_baseline": definition_baseline, "observed_baseline": current,
            })
    step, = order["steps"]
    local = {"admission_sha256": accepted["sha256"], "session": accepted["session"], "baseline": baseline,
             "before": before, "preview": preview, "params": params}
    result = step["result"]
    result.update(local_traffic=local, sent_revision=order["revision"], sent_at=pe.now_iso(), sent_frame=accepted["session"]["frame"])
    step.update(state="sent", attempts=1)
    pe._save(path, order)

    try:
        _state(bridge, order, accepted, edits=before["edits_since_checkpoint"])
        status, body = _local_post(bridge, ROUTE, params, definition_baseline=definition_baseline)
        result["response"] = {"status": status, "body": body}
    except (pe.Halt, bridge_guard.BridgeGuardError, KeyboardInterrupt) as exc:
        result["response"] = {**_problem(exc), "transport_error": isinstance(exc, bridge_guard.BridgeTransportError)}

    stop = {"code": "LOCAL_TRAFFIC_DONE", "reason": "换型及局部安全项已完成回读"}
    try:
        after = local["after"] = verify_after(bridge, order, accepted, evidence, before=before, response=result["response"])
        if not utilities_confirmed(after):
            raise pe.Halt("UTILITY_POSTCHECK_REQUIRED", after["continuity"])
    except (pe.Halt, bridge_guard.BridgeGuardError, KeyboardInterrupt, ValueError, KeyError, TypeError) as exc:
        stop = _problem(exc)
        local["simulation"] = _pause_if_running(bridge, order, accepted)
    done = stop["code"] == "LOCAL_TRAFFIC_DONE"
    step["state"] = "ok" if done else "unknown"
    order["last_stop"] = stop
    result["trace_sha256"] = trace_digest(result)
    pe._save(path, order)
    return {"ok": done, **stop, "wo_id": order["wo_id"], "step_state": step["state"], "baseline": baseline["slot"],
            "paused": True if done else local["simulation"]["paused"]}


def _preview(bridge: pe._Bridge, order: dict, accepted: dict, evidence: dict, params: dict, before: dict) -> tuple[dict, dict]:
    baseline = None
    if accepted["bridge_version"] in definitions.BRIDGE_VERSIONS:
        baseline = _read_definition_baseline(bridge, order, accepted, before["edits_since_checkpoint"])
    try:
        status, preview = _local_post(bridge, PREVIEW_ROUTE, params)
    except (bridge_guard.BridgeGuardError, KeyboardInterrupt) as exc:
        try:
            _observed(bridge, order, accepted, evidence)
        except (pe.Halt, bridge_guard.BridgeGuardError) as after:
            raise pe.Halt(after.code, {"preview": _problem(exc), "readback": _problem(after)}) from exc
        raise
    try:
        checked = _observed(bridge, order, accepted, evidence)
    except (pe.Halt, bridge_guard.BridgeGuardError, KeyboardInterrupt) as exc:
        raise _PreviewFailure(exc, _preview_diagnostic("post_preview_readback_failed", status, preview, order, accepted)) from exc
    if status != 200:
        raise _PreviewFailure(pe.Halt("LOCAL_PREVIEW_FAILED", {"status": status}),
                              _preview_diagnostic("preview_http_failed", status, preview, order, accepted))
    try:
        admission.validate_preview(preview, accepted["target"], native_road=accepted.get("native_utility_road"),
                                   frame=accepted["session"]["frame"], bridge_version=accepted["bridge_version"])
        if "utility_target_prefab" in accepted and preview["roadUtilityStructure"]["targetPrefab"] != accepted["utility_target_prefab"]:
            raise pe.Halt("LOCAL_PREVIEW_ASSET_CHANGED", "持锁真预演的目标资产实体与局部准入回执不符")
        if baseline is not None and definitions.preview_scope(preview, before=baseline, state=checked["scene_before"]) is None:
            raise pe.Halt("LOCAL_DEFINITION_PREVIEW_UNVERIFIED", "持锁真预演未证明清除本单定义并保留原生定义集合")
    except (admission.Denied, pe.Halt) as exc:
        raise _PreviewFailure(exc, _preview_diagnostic("preview_rejected", status, preview, order, accepted)) from exc
    try:
        _same_before(before, checked)
    except pe.Halt as exc:
        raise _PreviewFailure(exc, _preview_diagnostic("post_preview_readback_failed", status, preview, order, accepted)) from exc
    report = {"session": accepted["session"], "edits_since_checkpoint": checked["edits_since_checkpoint"], "route": PREVIEW_ROUTE,
              "status": status, "params": params, "body": preview}
    if baseline is not None:
        report["definition_baseline"] = baseline
    return report, checked


def run(order_path: str | Path, receipt_path: str | Path | None, tia_path: str | Path, evidence_path: str | Path, *,
        preview_only: bool = False, verify_only: bool = False, transport: Callable[..., Any] | None = None) -> dict:
    """获取唯一施工锁，全程保持暂停，发送一次且即使应答丢失也先核现场。"""
    paths = tuple(Path(path) if path is not None else None for path in (order_path, receipt_path, tia_path, evidence_path))
    lock_path = bridge_guard.DEFAULT_LOCK_PATH
    try:
        if preview_only != (receipt_path is None) or (preview_only and verify_only):
            raise pe.Halt("LOCAL_INPUT_INVALID", "纯预演不带局部回执，正式施工及复核须带局部回执")
        order, receipt, tia, evidence = inputs = tuple(_load(path) if path is not None else None for path in paths)
        accepted = _validate(*inputs, synthetic_ok=transport is not None, after=verify_only)
        _mode(order, lock_path)
        params = admission.replacement_params(accepted["target"])
        lock = work_order_lock.acquire(owner=bridge_guard.WRITER_ROLE, wo_id=order["wo_id"], lock_path=lock_path,
                                       local_traffic_fix=params, **{key: order[key] for key in IDENTITY})
        token = lock["token"]
        holding_site = False
        bridge = pe._Bridge(bridge_guard.WRITER_ROLE, token, transport)
        try:
            if tuple(_load(path) if path is not None else None for path in paths) != inputs:
                raise pe.Halt("LOCAL_INPUT_CHANGED", "持锁后输入工单、回执或证据已变化")
            accepted = _validate(*inputs, synthetic_ok=transport is not None, after=verify_only)
            if verify_only:
                sent = _sent(order, accepted)
                after = verify_after(bridge, order, accepted, evidence, before=sent["local_traffic"]["before"],
                                     response=sent.get("response") or {})
                return {"ok": True, "code": "LOCAL_READBACK", "wo_id": order["wo_id"], "after": after,
                        "utility_postcheck_required": not utilities_confirmed(after)}
            _state(bridge, order, accepted, edits=accepted["edits_since_checkpoint"])
            holding_site = True
            initial = _observed(bridge, order, accepted, evidence)
            if initial["edits_since_checkpoint"] != accepted["edits_since_checkpoint"]:
                raise pe.Halt("LOCAL_SITE_CHANGED", "现场桥操作计数与局部证据不一致")
            _match_evidence(initial, accepted, evidence)
            _lane_counts(initial["observed_road"])
            before = initial
            if not preview_only:
                if accepted["bridge_version"] in definitions.BRIDGE_VERSIONS:
                    _definition_handshake(bridge, accepted["bridge_version"])
                baseline = _baseline(bridge, order, accepted, lock_path)
                before = _observed(bridge, order, accepted, evidence)
                _same_before(initial, before, saved=True)
            planned_lanes = _planned_lanes(bridge, before, accepted)
            preview, checked = _preview(bridge, order, accepted, evidence, params, before)
            if _planned_lanes(bridge, checked, accepted) != planned_lanes:
                raise pe.Halt("LOCAL_ASSET_LANES_CHANGED", "预演后目标资产车道读数发生变化")
            if tuple(_load(path) if path is not None else None for path in paths) != inputs:
                raise pe.Halt("LOCAL_INPUT_CHANGED", "预演后输入工单、回执或证据已变化")
            _validate(*inputs, synthetic_ok=transport is not None)
            _mode(order, lock_path)
            _state(bridge, order, accepted, edits=checked["edits_since_checkpoint"])
            if preview_only:
                return {"ok": True, "code": "LOCAL_PREVIEW_PASS", "wo_id": order["wo_id"], "preview": preview, "paused": True}
            checked["planned_lanes"] = planned_lanes
            return _send(paths[0], order, accepted, evidence, bridge, params, baseline, checked, preview)
        except (pe.Halt, admission.Denied, bridge_guard.BridgeGuardError, KeyboardInterrupt) as exc:
            result = {"ok": False, **_problem(exc), "wo_id": order["wo_id"]}
            if isinstance(exc, _PreviewFailure):
                result["diagnostic"] = exc.diagnostic
            if holding_site and result["code"] in ("LOCAL_STOP_LINE", "LOCAL_STOP_LINES_UNKNOWN", "LOCAL_STATE_CHANGED",
                                                    "LOCAL_SESSION_CHANGED", "LOCAL_READBACK_INCOMPLETE"):
                result.update(_pause_if_running(bridge, order, accepted))
            return result
        finally:
            work_order_lock.release(token, lock_path=lock_path, owner=bridge_guard.WRITER_ROLE)
    except (pe.Halt, admission.Denied, bridge_guard.BridgeGuardError, work_order_lock.LockError,
            OSError, ValueError, KeyError, TypeError, KeyboardInterrupt) as exc:
        return {"ok": False, **_problem(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--preview-only", action="store_true", help="取得局部回执所需的同帧候选桥原始预演")
    command.add_argument("--verify-only", action="store_true", help="只读核对已发出未结案的工单")
    parser.add_argument("--order", required=True, help="已编制的单段正式工单")
    parser.add_argument("--admission", help="正式局部准入回执，纯预演除外")
    parser.add_argument("--tia-receipt", required=True, help="此工单的 TIA 回执原件")
    parser.add_argument("--evidence", required=True, help="正式准入使用的局部证据原件")
    args = parser.parse_args(argv)
    result = run(args.order, args.admission, args.tia_receipt, args.evidence, preview_only=args.preview_only, verify_only=args.verify_only)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
