#!/usr/bin/env python3
"""只读核对 plan_executor.py preview 的已保存结果。2 表示仍缺机场联合预演证据。"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

import definition_evidence
from _common import dump_json, load_json


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value: Any) -> list:
    return value if isinstance(value, list) else []


def _codes(items: list) -> set[str]:
    values = [item.get("type") if isinstance(item, dict) else item for item in items]
    return {value for value in values if isinstance(value, str)}


def _origin(path: Path, data: dict) -> dict:
    return {"file": str(path), "fingerprint": data.get("fingerprint"),
            "proposal_id": data.get("proposal_id"), "plan": data.get("plan"),
            **{key: data.get(key) for key in ("save_id", "run_id", "revision", "synthetic")},
            "game_time": data.get("game_time"), "stop": data.get("stop")}


def _mode(row: dict, finished: bool) -> str:
    notes = _items(row.get("notes"))
    if row.get("state") == "不过":
        return "REPORTED_BLOCKED"
    if row.get("state") == "要批准" or _items(row.get("demolish")):
        return "REPORTED_IMPACT"
    if not finished or row.get("state") != "过":
        return "INCOMPLETE_OR_UNKNOWN"
    if "现场已建成" in notes or "现场已经是这样" in notes:
        return "EXISTING_OBJECT_NOT_PREVIEWED"
    if notes:
        return "CONDITIONAL_OR_HEURISTIC"
    return "REPORTED_INDIVIDUAL_OR_ROAD_BATCH_PASS"


def _read_variant(entry: dict, base: dict, origin: dict, op: str) -> dict | None:
    row = _object(_object(entry.get("rows")).get(op))
    if row.get("op") != op or op not in _items(entry.get("steps")):
        return None
    params = _object(_object(entry.get("params")).get(op))
    params_variant = entry["no"]
    # plan_preview only saves changed parameters on nonzero variants.
    if not params and op in _items(base.get("steps")):
        params = _object(_object(base.get("params")).get(op))
        params_variant = 0
    captures = [item for item in _items(entry.get("access_evidence"))
                if isinstance(item, dict) and item.get("diagnostic_only") is True
                and op in _items(item.get("op_ids"))]
    return {
        "source": {**origin, "variant": entry["no"], "variant_label": entry.get("label"),
                   "operation": op, "params_variant": params_variant, "finished": entry.get("finished")},
        "requested_params": params or None,
        "reported_result": _mode(row, entry.get("finished") is True),
        "row_state": row.get("state"),
        "why": _items(row.get("why")), "notes": _items(row.get("notes")),
        "errors": row.get("errors"), "warnings": row.get("warnings"),
        "joins": row.get("joins"), "demolish": row.get("demolish"),
        "native_calls": captures,
    }


def _collect(path: Path, data: Any, facility: str, road: str, road_no: int) -> dict:
    if not isinstance(data, dict) or data.get("kind") != "plan_preview":
        raise ValueError(f"{path} 不是 plan_executor.py preview 保存的结果")
    entries = {}
    for entry in _items(data.get("variants")):
        number = _object(entry).get("no")
        if type(number) is not int or number < 0 or number in entries:
            raise ValueError(f"{path} 的变体编号缺失、重复或非法")
        entries[number] = entry
    if not entries:
        raise ValueError(f"{path} 缺少变体记录")
    base, origin = entries.get(0, {}), _origin(path, data)
    return {
        "source": origin,
        "facility": [_read_variant(entry, base, origin, facility) for entry in entries.values()],
        "road": _read_variant(entries[road_no], base, origin, road) if road_no in entries else None,
    }


def _identity(facilities: list[dict], roads: list[dict]) -> str:
    if not facilities or not roads:
        return "MISSING_OPERATION_EVIDENCE"
    identities = set()
    for source in (row["source"] for row in (*facilities, *roads)):
        save, run, revision, synthetic = (source[k] for k in ("save_id", "run_id", "revision", "synthetic"))
        if not (isinstance(save, str) and save.strip() and isinstance(run, str) and run.strip()
                and type(revision) is int and revision > 0 and type(synthetic) is bool):
            return "UNVERIFIED"
        identities.add((save, run, revision, synthetic))
    return "MATCH_REPORTED_IDENTITY_ONLY" if len(identities) == 1 else "MISMATCH"


def _issues(row: dict, field: str) -> list:
    results = _items(row[field]).copy()
    for capture in row["native_calls"]:
        for issue in _items(_object(capture.get("reply")).get(field)):
            if issue not in results:
                results.append(issue)
    return results


def _track_overlaps(rows: list[dict]) -> list:
    # Preserve the native error; only label a known track name, without using the error
    # to decide the relative geometry or to infer clearance in another variant.
    return [{"source": row["source"], "error": error}
            for row in rows for error in _issues(row, "errors")
            if isinstance(error, dict) and error.get("type") == "OverlapExisting"
            and isinstance(error.get("previewPrefab"), str)
            and "train track" in error["previewPrefab"].casefold()]


def _road_joins(roads: list[dict]) -> list:
    return [{"source": road["source"], "endpoints": _items(road["joins"])}
            for road in roads if road["joins"] is not None]


def _native_road_segments(roads: list[dict]) -> list:
    results = []
    for row in roads:
        for call in row["native_calls"]:
            reply = _object(call.get("reply"))
            if call.get("route") != "/build/preview/network" or reply.get("operation") != "build_network":
                continue
            segments = [segment for segment in _items(reply.get("segments"))
                        if isinstance(segment, dict) and segment.get("id") == row["source"]["operation"]]
            if len(segments) == 1:
                results.append({"source": row["source"], "segment": segments[0],
                                "projection_incomplete": call.get("projection_incomplete")})
    return results


def _warning_rows(rows: list[dict], types: set[str]) -> list[dict]:
    return [{"source": row["source"], "codes": sorted(found)}
            for row in rows if (found := (_codes(_issues(row, "errors")) | _codes(_issues(row, "warnings"))) & types)]


def _actual_facility_positions(rows: list[dict]) -> list:
    results = []
    for row in rows:
        prefab = _object(row["requested_params"]).get("prefab")
        if not isinstance(prefab, str) or not prefab:
            continue
        for call in row["native_calls"]:
            reply = _object(call.get("reply"))
            outcome = _object(reply.get("result"))
            created = _items(outcome.get("created"))
            if call.get("op_ids") != [row["source"]["operation"]] or call.get("http_status") != 200 or (
                call.get("route") != "/build/preview/place" or reply.get("operation") != "place_building"
                or reply.get("preview") is not True or reply.get("applied") is not False
                or _object(reply.get("coverage")).get("gameValidated") is not True
                or outcome.get("createdTruncated") is not False
                or type(outcome.get("createdCount")) is not int or outcome["createdCount"] != len(created)
                or call.get("projection_incomplete") is True
            ):
                continue
            positions = [_object(item.get("position")) for item in created
                         if isinstance(item, dict) and item.get("prefab") == prefab]
            if len(positions) == 1 and all(_coordinate(positions[0].get(axis)) for axis in ("x", "y", "z")):
                results.append({"source": row["source"], "prefab": prefab, "position": positions[0],
                                "requested_native_input": reply.get("input")})
    return results


def _coordinate(value: Any) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _per_call_definition_baseline(call: dict, reply: dict) -> dict | None:
    """Use the retained native proof for one call only; there is no independent apply baseline here."""
    ping, observed = _object(call.get("bridge_handshake")), _object(call.get("observed_pause"))
    stamp = definition_evidence.scene_stamp(observed)
    if (call.get("scope") != "single_native_request" or type(call.get("http_status")) is not int
            or call["http_status"] != 200 or call.get("projection_incomplete") is not False
            or call.get("route") != "/build/preview/place" or reply.get("operation") != "place_building"
            or len(_items(call.get("op_ids"))) != 1
            or not definition_evidence.supports_definitions(ping)
            or observed.get("source") != "state_before_previews" or stamp is None or observed.get("paused") is not True
            or not all(_coordinate(observed.get(field)) and observed[field] == 0 for field in ("selectedSpeed", "effectiveSpeed"))):
        return None
    scope = _object(reply.get("definitionScope"))
    if definition_evidence.supports_stable_isolation(ping):
        if scope.get("isolation") != definition_evidence.STABLE_ISOLATION:
            return None
        baseline = {**_object(scope.get("before")), "isolation": definition_evidence.STABLE_ISOLATION}
        if "isolationVariant" in scope:
            if not definition_evidence.supports_ui_handoff(ping) or scope["isolationVariant"] != definition_evidence.UI_HANDOFF_VARIANT:
                return None
            baseline["isolationVariant"] = definition_evidence.UI_HANDOFF_VARIANT
            if definition_evidence.supports_native_window(ping):
                baseline["windowProofSchemaVersion"] = 1
        return definition_evidence.preview_scope(reply, before=baseline, state=stamp)
    return definition_evidence.preview_scope(reply, state=stamp)


def _native_cleanup(rows: list[dict]) -> list:
    cleanup = []
    for row in rows:
        for call in row["native_calls"]:
            reply = _object(call.get("reply"))
            unchanged = _object(reply.get("unchanged"))
            residue = _object(unchanged.get("residue"))
            eligible = (
                reply.get("preview") is True and reply.get("applied") is False
                and unchanged.get("status") == "PASS" and unchanged.get("changed") == []
                and (call.get("projection_incomplete") is None or call["projection_incomplete"] is False)
            )
            version = _object(call.get("bridge_handshake")).get("version")
            scoped = ("definitionScope" in reply or "definitionRecovery" in reply
                      or version in definition_evidence.BRIDGE_VERSIONS and call.get("route") == "/build/preview/place")
            baseline = _per_call_definition_baseline(call, reply) if eligible and scoped else None
            status = "PER_CALL_UNVERIFIED"
            if baseline is not None:
                status = "PER_CALL_BRIDGE_ISOLATED" if baseline.get("isolation") else "PER_CALL_BRIDGE_CLEAN"
            elif eligible and not scoped and all(type(residue.get(k)) is int and residue[k] == 0
                                                  for k in ("temp", "errorMarkers", "definitions")):
                status = "PER_CALL_BRIDGE_CLEAN"
            elif unchanged.get("status") in ("CHANGED", "RESIDUE"):
                status = "PER_CALL_BRIDGE_CHANGED_OR_RESIDUE"
            item = {"source": row["source"], "route": call.get("route"), "status": status, "native_unchanged": unchanged or None}
            if baseline is not None:
                item["native_definition_baseline"] = baseline
            cleanup.append(item)
    return cleanup


def check(paths: list[Path], facility: str, facility_no: int, road: str, road_no: int) -> dict:
    collected = [_collect(path, load_json(str(path)), facility, road, road_no) for path in paths]
    facilities = [row for doc in collected for row in doc["facility"] if row]
    chosen = [row for row in facilities if row["source"]["variant"] == facility_no]
    roads = [doc["road"] for doc in collected if doc["road"]]
    other_variants = [row for row in facilities if row["source"]["variant"] != facility_no]
    same_variant = any(a["source"]["file"] == b["source"]["file"] and
                       a["source"]["variant"] == b["source"]["variant"] for a in chosen for b in roads)
    selected_overlaps = _track_overlaps(chosen)
    warnings = _warning_rows(chosen, {"NoRoadAccess", "NoCarAccess"})
    stops = [doc["source"] for doc in collected if doc["source"]["stop"] is not None]
    impact = [row["source"] for row in (*chosen, *roads)
              if _items(row["demolish"]) or row["reported_result"] == "REPORTED_IMPACT"]
    joins = _road_joins(roads)
    positions = _actual_facility_positions(chosen)
    native_segments = _native_road_segments(roads)
    return {
        "kind": "airport_access_preflight_diagnostic",
        "status": "JOINT_NATIVE_EVIDENCE_MISSING",
        "admission_evidence": False,
        "facility_selection": {"operation": facility, "variant": facility_no, "rows": chosen},
        "road_selection": {"operation": road, "variant": road_no, "rows": roads},
        "other_facility_variants": other_variants,
        "input_files": [doc["source"] for doc in collected],
        "checks": {
            "facility_actual_pose": {
                "status": "TEMP_POSITION_ONLY" if positions else "UNVERIFIED",
                "native_temp_positions": positions,
                "reason": "原生 result.created.position 可证明单个临时落点；params 和 input.rotationDegrees 是请求/计算输入，实际朝向仍待证。",
            },
            "road_network_snap": {
                "status": "REPORTED_ROAD_PREVIEW_ENDPOINTS_ONLY" if joins or native_segments else "UNVERIFIED",
                "evidence": joins,
                "native_segments": native_segments,
                "reason": "joins.at 是拟建位置；原生段的 position 也可能回退到拟建值，须对照 generated、joined 与实际吸附对象。",
            },
            "facility_vehicle_access": {
                "status": "REPORTED_ACCESS_FAILURE" if warnings else "UNVERIFIED",
                "evidence": warnings,
                "reason": "需要同一联合场景的原生车行入口、绑定道路/车道与现网接续；没有缺路警告或道路单独吸附均不足。",
            },
            "built_in_track_conflicts": {
                "status": "REPORTED_TRACK_OVERLAP" if selected_overlaps else "UNVERIFIED",
                "selected_variant_overlaps": selected_overlaps,
                "other_variant_overlaps": _track_overlaps(other_variants),
                "reason": "原有道路重叠错误可复查；未报错时仍需游戏用实际子轨道和同场新增道路校验。其他变体单列。",
            },
            "native_joint_scene": {
                "status": "UNAVAILABLE_IN_PLAN_PREVIEW",
                "same_report_and_variant": same_variant,
                "reason": "plan_preview 分开调设施预演和道路预演（可组纯道路批次）；现装桥在每次返回前清除该操作的临时对象。",
            },
            "save_load_frame_edit": {
                "status": "UNVERIFIED", "reported_identity": _identity(chosen, roads),
                "reason": "报告的 save/run/revision 或 game_time 不证明原生同载入、同帧、同编辑计数；可选捕获的 observed_pause 是调用侧读数。",
            },
            "protected_objects_and_cleanup": {
                "status": "REPORTED_IMPACT_OR_STOP" if impact or stops else "UNVERIFIED",
                "reported_impacts": impact, "reported_stops": stops,
                "native_cleanup": _native_cleanup([*chosen, *roads]),
                "reason": "单调用可复核本次清场和经原生证明保全的定义；同场仍须核完整影响、保护对象、四项停手线及清场。",
            },
        },
        "required_native_evidence": [
            "同一原生临时场景同时存在指定道路、设施和内置轨道；原生校验、实际姿态、车行绑定和冲突逐项输出。",
            "同一场景前后记录实际存档及载入、暂停模拟帧、编辑计数、四项停手线和完整影响对象。",
            "仅清除不落地，清除后读回零残留与受影响保护对象仍在原位；失败和截断原样保留。",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facility-id", required=True)
    parser.add_argument("--road-id", required=True, help="使用预演 steps 中的步骤编号，例如带 #1")
    parser.add_argument("--facility-variant", type=int, default=0)
    parser.add_argument("--road-variant", type=int, default=0)
    parser.add_argument("previews", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.facility_id == args.road_id or min(args.facility_variant, args.road_variant) < 0:
        parser.error("设施、道路步骤必须不同，变体编号必须为非负整数")
    try:
        report = check(args.previews, args.facility_id, args.facility_variant, args.road_id, args.road_variant)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    dump_json(report)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
