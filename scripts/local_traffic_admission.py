"""Issue an offline admission receipt for one explicitly approved road replacement."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any
import uuid

from _common import identity_of
import city_plan
import road_utility_evidence


EVIDENCE_KIND = "local_traffic_evidence"
RECEIPT_KIND = "local_traffic_admission"
PREVIEW_ROUTE = "/build/preview/road/replace"
REPLACE_ROUTE = "/build/road/replace"
MAX_LENGTH_M = 100.0
MAX_PREVIEW_IMPACT_ENTRIES = 64
NATIVE_UTILITY_GAME_RELEASE = "1.7.0f1"
NATIVE_UTILITY_BRIDGE_VERSION = road_utility_evidence.BRIDGE_VERSION
NATIVE_UTILITY_BRIDGE_VERSIONS = road_utility_evidence.NATIVE_BRIDGE_VERSIONS
PREVIEW_IMPACT_BRIDGE_VERSION = road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSION
PREVIEW_IMPACT_BRIDGE_VERSIONS = road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSIONS
IDENTITY_KEYS = ("save_id", "run_id", "synthetic", "revision")
STOP_LINES = ("deadlocks", "no_water", "no_power", "sewage_backup")
NETWORKS = ("electricity", "water", "sewage")
FLOW_DIRECTIONS = {"Forward": 1, "Backward": 2, "Both": 3}
SHA256 = re.compile(r"[0-9a-f]{64}")


class Denied(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def _require(condition: bool, code: str, detail: str) -> None:
    if not condition:
        raise Denied(code, detail)


def _obj(value: Any, code: str, label: str) -> dict:
    _require(isinstance(value, dict), code, f"缺少或无法识别 {label} 对象")
    return value


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _int(value: Any, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _zero(value: Any) -> bool:
    return type(value) is int and value == 0


def _number(value: Any) -> bool:
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def _entity(value: Any) -> bool:
    return (isinstance(value, dict) and value.keys() == {"index", "version"}
            and all(_int(value[key], 1) for key in ("index", "version")))


def _entity_key(value: dict) -> tuple[int, int]:
    return value["index"], value["version"]


def _identity(value: Any) -> bool:
    return (isinstance(value, dict) and value.keys() == set(IDENTITY_KEYS)
            and _text(value["save_id"]) and _text(value["run_id"])
            and type(value["synthetic"]) is bool and _int(value["revision"], 1))


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


def _source(value: Any, label: str, *, manual_only: bool = False) -> None:
    source = _obj(value, "LOCAL_SOURCE_REQUIRED", label)
    kinds = ("manual",) if manual_only else ("manual", "bridge")
    _require(source.get("kind") in kinds and _text(source.get("reference"))
             and (source["kind"] != "manual" or _text(source.get("checked_by"))),
             "LOCAL_SOURCE_REQUIRED", f"{label} 须有可追溯来源，人工核对须写明核对人")


def _approved_step(order: dict, *, after: bool) -> tuple[dict, dict, dict]:
    # Keep the common approval and T0 checks in the ordinary executor. The offline
    # CLI uses the same source files as execution, without making any bridge calls.
    import plan_executor

    code = "LOCAL_ORDER_SCOPE"
    identity = {key: order.get(key) for key in IDENTITY_KEYS}
    steps = order.get("steps")
    _require(_identity(identity) and _int(order.get("schema_version"), 1) and order["schema_version"] == 1
             and _text(order.get("proposal_id")) and _int(order.get("phase"), 1)
             and all(_text(order.get(key)) for key in ("plan", "approval"))
             and _text(order.get("plan_sha256")) and bool(SHA256.fullmatch(order["plan_sha256"]))
             and order.get("wo_id") == f"{order['proposal_id']}-p{order['phase']}"
             and isinstance(steps, list) and len(steps) == 1 and order.get("orphaned") == [],
             code, "须用正常入口编制单独的一步工单，且无遗留工作")
    step = _obj(steps[0], code, "工单步骤")
    expect = _obj(step.get("expect"), code, "施工目标")
    _require(step.get("route") == REPLACE_ROUTE and expect.get("kind") == "roadwork_replace"
             and expect.get("net") == step.get("work") == "road" and step.get("tia") is None
             and not step.get("demolish_approval") and _text(step.get("op_id"))
             and step.get("params") == {"prefab": expect.get("prefab")} and step.get("resolve") == {"kind": "cover"},
             code, "局部准入仅限一项原位现状换型，禁止拆除、划区、强制参数或其他操作")
    if not after:
        _require(step.get("state") == "pending" and _zero(step.get("attempts")) and step.get("result") == {}
                 and step.get("was_sent", False) is False and "sent_at" not in step and "was_built" not in step,
                 "LOCAL_ORDER_ALREADY_USED", "局部准入只用于未尝试、未发出的待办工单")
    try:
        _read_json(order["plan"])
        approval = _obj(_read_json(order["approval"]), "LOCAL_APPROVAL_INVALID", "正式批准文件")
        plan, held = plan_executor._check_order(order)
    except plan_executor.Halt as exc:
        raise Denied(exc.code, str(exc.reason)) from exc
    except Denied:
        raise
    except (OSError, TypeError, KeyError, ValueError) as exc:
        raise Denied("LOCAL_APPROVAL_INVALID", f"无法核对工单、方案与批准文件：{exc}") from exc
    if refused := city_plan.check_approval(plan, approval, order["phase"]):
        raise Denied(*refused.split(": ", 1))
    plan_who = identity_of(plan)
    same_plan = plan.get("proposal_id") == order["proposal_id"] and plan.get("phases")
    _require(same_plan and len(plan["phases"]) == 1 and not held and order["phase"] in approval["phases"]
             and approval.get("proposal_id") == order["proposal_id"] and approval.get("save_id") == identity["save_id"]
             and approval.get("synthetic") is plan_who["synthetic"] is identity["synthetic"]
             and plan_who["save_id"] == identity["save_id"], code,
             "本方案须仅含本次点名修段的一期，批准身份须一致且无扣留")
    ranks = {city_plan._road_rank(expect.get(key)) for key in ("from_prefab", "prefab")}
    _require(not ranks & {"expressway", "unknown"}, code, "局部准入不开放高速、匝道或道路等级未认定的换型")
    return step, identity, approval


def _approve(order: dict, target: dict, approval: dict) -> None:
    named = _obj(approval.get("local_traffic"), "LOCAL_MAYOR_APPROVAL", "正式批准文件中的市长点名局部批准")
    _require(named.get("op_id") == target["op_id"] and named.get("scope") == "single_road_replacement"
             and _text(approval.get("approved_by")) and _text(named.get("evidence"))
             and named["evidence"] == approval.get("evidence"),
             "LOCAL_MAYOR_APPROVAL", f"正式批准须记录市长对 {order['wo_id']} / {target['op_id']} 的点名局部授权原话或出处")
    approved = _obj(named.get("target"), "LOCAL_MAYOR_APPROVAL", "市长点名批准的道路实体和动作")
    keys = ("road", "path", "from_prefab", "prefab", "invert")
    _require(_entity(approved.get("road")) and _path(approved.get("path")) and approved.get("invert") is target["invert"]
             and approved == {key: target[key] for key in keys}, "LOCAL_MAYOR_APPROVAL",
             "局部批准须绑定同一段现有实体编号及版本、有序方案端点、原/目标预制件和换型方向")


def _tia(tia: Any, order: dict, identity: dict) -> None:
    code = "LOCAL_TIA_REQUIRED"
    tia = _obj(tia, code, "独立 TIA 准入回执")
    _require(_identity(tia.get("identity")) and tia["identity"] == identity and all(
        tia.get(key) == order[key] for key in ("wo_id", "proposal_id", "plan_sha256")), code,
        "TIA 回执须按正式工单、批准方案指纹和本轮存档身份重出")
    _require(tia.get("admission") == "NOT_APPLICABLE" and tia.get("applicable") is False
             and tia.get("violations") == [] and tia.get("proposal_types") == ["other"], code,
             "独立 TIA 回执须明确判定本单不适用且无违规")


def _path(value: Any) -> bool:
    return (isinstance(value, list) and len(value) == 2 and all(
        isinstance(point, list) and len(point) == 2 and all(_number(n) for n in point) for point in value)
            and value[0] != value[1])


def _matches_path(path: list, native: list) -> bool:
    return all(math.dist(a, b) <= city_plan.SNAP_M for a, b in zip(path, native))


def _local_length(value: Any) -> bool:
    return _number(value) and 0 < value <= MAX_LENGTH_M


def _target(value: Any, step: dict, *, native_utility: bool) -> dict:
    code = "LOCAL_TARGET_MISMATCH"
    target = _obj(value, code, "道路实体与目标")
    expect = step["expect"]
    _require(target.get("op_id") == step["op_id"] and _entity(target.get("road"))
             and _path(target.get("path")) and _path(target.get("native_path")) and target["path"] == expect["path"]
             and all(_text(target.get(key)) and target[key] == expect[key] for key in ("prefab", "from_prefab"))
             and target["from_prefab"] != target["prefab"], code,
             "须核对正式方案的一段实体、有序端点、现有及目标预制件")
    widths = [target.get(key) for key in ("width_m", "target_width_m")]
    length = target.get("length_m")
    _require(all(_number(width) and width > 0 for width in widths) and widths[0] == widths[1]
             and _number(length) and length > 0 and (native_utility or _local_length(length))
             and all(0 < math.dist(*target[key]) <= MAX_LENGTH_M for key in ("path", "native_path")), code,
             f"现有和目标道路须同宽，现场实长及方案/现场端点间距均须不超过 {MAX_LENGTH_M:g} 米")
    direct = _matches_path(target["path"], target["native_path"])
    reverse = _matches_path(target["path"], target["native_path"][::-1])
    invert = city_plan.direction_matters(target["from_prefab"], target["prefab"]) and reverse
    _require(direct != reverse and target.get("invert") is invert, code,
             "现场道路方向应能唯一对应到方案，且换型请求的 invert 须一致")
    return target


def _session(value: Any, snapshot_frame: Any) -> dict:
    code = "LOCAL_SESSION_MISMATCH"
    session = _obj(value, code, "同一读档暂停帧")
    guid = session.get("session_guid")
    try:
        valid_guid = _text(guid) and bool(uuid.UUID(guid).int)
    except ValueError:
        valid_guid = False
    _require(session.keys() == {"session_guid", "load_generation", "frame"} and valid_guid
             and _int(session.get("load_generation")) and _int(session.get("frame")) and _int(snapshot_frame)
             and session["frame"] >= snapshot_frame, code, "采集须明确 sessionGuid、loadGeneration 和工单快照后的暂停帧")
    return session


def check_stop_lines(value: Any) -> None:
    stop_lines = _obj(value, "LOCAL_STOP_LINE", "四条停手线")
    for key in STOP_LINES:
        _require(_zero(stop_lines.get(key)), "LOCAL_STOP_LINE", f"{key} 须实测为整数 0，当前为 {stop_lines.get(key)!r}")


def replacement_params(target: dict) -> dict:
    index, version = _entity_key(target["road"])
    return {"roads": f"{index}:{version}", "prefab": target["prefab"], "invert": target["invert"]}


def _only_target(entries: Any, target: dict) -> bool:
    road = target["road"]
    return isinstance(entries, list) and (not entries or len(entries) == 1 and isinstance(entries[0], dict)
        and all(_int(entries[0].get(key), 1) and entries[0][key] == road[key] for key in ("index", "version"))
        and entries[0].get("building") is False and entries[0].get("prefab") == target["from_prefab"])


def _flow_direction(value: Any) -> int:
    return FLOW_DIRECTIONS.get(value, 0) if isinstance(value, str) else 0


def _preview_utility(body: dict, target: dict, original_road: dict, frame: int | None) -> None:
    code = "LOCAL_PREVIEW_UTILITY_UNVERIFIED"
    structure = _obj(body.get("roadUtilityStructure"), code, "换型预演的原生三网结构")
    target_prefab = structure.get("targetPrefab")
    _require(structure.get("status") == "STRUCTURE_OBSERVED" and structure.get("continuity") == "UNKNOWN"
             and _int(structure.get("observedFrame")) and structure["observedFrame"] == frame
             and structure.get("invert") is target["invert"] and _entity(structure.get("originalRoad"))
             and structure["originalRoad"] == target["road"] and _entity(target_prefab)
             and target_prefab != original_road["prefabEntity"], code,
             "原生预演须绑定同帧、原道路、目标预制件和换型方向，并保留换后接续未知")
    length = original_road["nativeCurveLengthM"]
    native_ends = ("start", "end")
    for name in ("original", "target"):
        row = _obj(structure.get(name), code, f"{name} 预演道路")
        is_target = name == "target"
        expected_prefab = target_prefab if is_target else original_road["prefabEntity"]
        _require(_entity(row.get("road")) and (row["road"] != target["road"]) is is_target
                 and _entity(row.get("prefab")) and row["prefab"] == expected_prefab, code,
                 "预演须有唯一的原路和目标临时边，两者预制件须对应实际原资产和请求目标")
        measured = row.get("nativeCurveLengthM")
        _require(_local_length(measured) and measured == length, code,
                 f"{name} 的原生 Curve 长须和本段实测一致，且在 (0, {MAX_LENGTH_M:g}] 米内")
        expected_ends = native_ends[::-1] if is_target and target["invert"] else native_ends
        nodes = set()
        for end, original_end in zip(native_ends, expected_ends):
            endpoint = _obj(row.get(end), code, f"{name}.{end} 端点")
            expected = original_road[original_end]
            position = _obj(endpoint.get("position"), code, f"{name}.{end} 三维坐标")
            _require(_entity(endpoint.get("node")) and _entity(endpoint.get("liveNode"))
                     and endpoint["liveNode"] == expected["entity"]
                     and (is_target or endpoint["node"] == endpoint["liveNode"])
                     and all(_number(position.get(axis)) and position[axis] == expected["position"][axis] for axis in "xyz"),
                     code, f"{name}.{end} 必须对应批准方向的同一原生节点与坐标")
            nodes.add(_entity_key(endpoint["node"]))
        _require(len(nodes) == 2, code, f"{name} 两端必须为不同的原生节点")
        electricity = _obj(row.get("electricity"), code, f"{name} 原生低压结构")
        water = _obj(row.get("water"), code, f"{name} 原生给排水结构")
        water_source = "Game.Prefabs.WaterPipeConnectionData" if is_target else "Game.Net.WaterPipeConnection"
        _require(electricity.get("hasNativeComponent") is True and electricity.get("voltage") == "Low"
                 and _int(electricity.get("capacity"), 1) and _flow_direction(electricity.get("direction")) > 0
                 and electricity.get("capacitySource") == "Game.Prefabs.ElectricityConnectionData"
                 and water.get("hasNativeComponent") is True and water.get("capacitySource") == water_source
                 and all(_int(water.get(key), 1) for key in ("freshCapacity", "sewageCapacity")), code,
                 f"{name} 缺少原生低压、给水或污水的有效组件、方向或容量来源")


def _exclusive_lane_path(value: Any, owner: dict) -> bool:
    return (isinstance(value, dict)
            and all(_int(value.get(key), 1) and value[key] == owner["index"]
                    for key in ("startOwnerIndex", "middleOwnerIndex", "endOwnerIndex"))
            and _zero(value.get("connectedStartCount")) and _zero(value.get("connectedEndCount"))
            and type(value.get("ownerBufferMatches")) is int and value["ownerBufferMatches"] == 1)


def _preview_impact(outcome: dict, target_road: dict, structure: dict, frame: int | None) -> None:
    code = "LOCAL_PREVIEW_INVALID"
    impact = _obj(outcome.get("roadReplaceImpact"), code, "原生修改对象明细 roadReplaceImpact")
    _require(type(impact.get("schemaVersion")) is int and impact["schemaVersion"] == 1
             and _int(impact.get("observedFrame")) and impact["observedFrame"] == frame
             and _entity(impact.get("targetRoad")) and impact["targetRoad"] == target_road, code,
             "修改明细须绑定本次暂停帧和已批准道路的实体与版本")
    _require(_entity(impact.get("targetPrefab")) and impact["targetPrefab"] == structure["targetPrefab"], code,
             "修改明细的目标预制件与原生三网结构的目标资产不一致")
    temporary_road = structure["target"]["road"]
    entries = impact.get("entries")
    _require(impact.get("coverage") == "ECS_TEMP_QUERY" and "reason" in impact and impact["reason"] is None, code,
             "修改明细须由完整的原生临时实体查询提供，且没有读取失败原因")
    _require(impact.get("complete") is True and impact.get("truncated") is False
             and isinstance(entries, list) and len(entries) <= MAX_PREVIEW_IMPACT_ENTRIES, code,
             "修改明细不完整、已截断或超出原生记录上限")
    modified, additional = impact.get("modifiedCount"), impact.get("additionalCount")
    _require(_int(modified) and _int(additional) and _int(outcome.get("modified"))
             and modified == outcome["modified"] and modified + additional == len(entries), code,
             "修改明细数量与原生汇总或明细行数不符")

    refs = ("original", "tempOwner", "originalOwner")
    required = {"countsAsModified", "classification", "reason", "temp", "tempType", "originalType", "tempFlags",
                "tempDeleted", "tempLane", "originalLane", *refs}
    seen_temps = set()
    for entry in entries:
        _require(isinstance(entry, dict) and required <= entry.keys() and _entity(entry["temp"])
                 and all(entry[key] is None or _entity(entry[key]) for key in refs)
                 and entry["temp"] != entry["original"]
                 and all(_text(entry[key]) for key in ("classification", "reason", "tempType"))
                 and (entry["originalType"] is None or _text(entry["originalType"]))
                 and type(entry["countsAsModified"]) is bool and _int(entry["tempFlags"]), code,
                 "修改明细缺少有效临时实体、原实体、归属或计数标志")
        temp_key = _entity_key(entry["temp"])
        _require(temp_key not in seen_temps, code, f"修改明细重复记录临时实体 {temp_key[0]}:{temp_key[1]}")
        seen_temps.add(temp_key)
        # The bridge checks the game's TempFlags allowlist before issuing either accepted classification.
        if entry["classification"] not in ("TARGET_ROAD", "TARGET_DERIVED"):
            original = entry["original"]
            original_id = f"{original['index']}:{original['version']}" if original is not None else "无"
            raise Denied(code, f"临时实体 {temp_key[0]}:{temp_key[1]}、原实体 {original_id} 的影响需核实"
                               f"（{entry['classification'][:40]!r}，{entry['reason'][:80]!r}）")
        _require(entry["tempDeleted"] is False, code, f"临时实体 {temp_key[0]}:{temp_key[1]} 缺少明确的未删除标志")
    _require(sum(entry["countsAsModified"] for entry in entries) == modified, code,
             "逐行修改标志与原生修改总数不符")

    targets = [entry for entry in entries if entry["classification"] == "TARGET_ROAD"]
    _require(len(targets) == 1, code, "修改明细须包含唯一一行已批准正式道路")
    road, = targets
    _require(road["reason"] == "exact_target_road" and road["countsAsModified"]
             and road["temp"] == temporary_road and road["original"] == target_road
             and road["tempType"] == road["originalType"] == "ROAD_EDGE"
             and all(road[key] is None for key in ("tempOwner", "originalOwner", "tempLane", "originalLane")), code,
             "正式道路修改与批准实体或原生三网结构的预演道路实体不符")
    for entry in entries:
        if entry is road:
            continue
        if entry["original"] is None:
            original_proven = (all(entry[key] is None for key in ("originalType", "originalOwner", "originalLane"))
                               and not entry["countsAsModified"])
        else:
            original_proven = (entry["originalType"] == "EDGE_LANE" and entry["originalOwner"] == target_road
                               and _exclusive_lane_path(entry["originalLane"], target_road))
        _require(entry["reason"] == "target_edge_lane" and entry["tempType"] == "EDGE_LANE"
                 and entry["tempOwner"] == temporary_road and _exclusive_lane_path(entry["tempLane"], temporary_road)
                 and original_proven, code,
                 f"临时实体 {entry['temp']['index']}:{entry['temp']['version']} 缺少仅归属本段道路的原生车道证明")


def validate_preview(value: Any, target: dict, *, native_road: dict | None = None, frame: int | None = None,
                     bridge_version: str | None = None) -> None:
    """Accept native replace_road preview only when the edit has no collateral effects."""
    code = "LOCAL_PREVIEW_INVALID"
    body = _obj(value, code, "原始换型预演回执")
    coverage = _obj(body.get("coverage"), code, "预演覆盖范围")
    integrity = _obj(body.get("unchanged"), code, "预演无写入核验")
    _require(body.get("preview") is True and body.get("applied") is False and body.get("ok") is True
             and body.get("operation") == "replace_road" and body.get("verdict") == "pass" and not body.get("error")
             and coverage.get("gameValidated") is True and integrity.get("status") == "PASS"
             and body.get("ignoreErrorsEnabled") is False
             and all(body.get(key) == [] for key in ("errors", "warnings"))
             and all(_zero(body.get(key)) for key in ("errorCount", "warningCount", "willHide")),
             code, "须为游戏实际校验、未写入、不忽略错误且无警告的换型预演")
    will = _obj(body.get("willDemolish"), code, "预演拆除清单")
    demolition = _obj(body.get("demolition"), code, "预演拆改分类")
    outcome = _obj(body.get("result"), code, "预演实体变更清单")
    zoning = _obj(body.get("zoning"), code, "预演区划变化清单")
    rebuilt, deleted = demolition.get("rebuiltRoads"), outcome.get("deleted")
    _require(will.get("items") == [] and will.get("truncated") is False
             and _zero(will.get("count")) and _zero(will.get("buildings"))
             and demolition.get("target") == [] and demolition.get("collateral") == []
             and demolition.get("truncated") is False and _zero(demolition.get("collateralCount"))
             and _zero(demolition.get("collateralBuildings"))
             and _only_target(rebuilt, target) and _int(demolition.get("rebuiltRoadCount"))
             and demolition["rebuiltRoadCount"] == len(rebuilt)
             and _only_target(deleted, target) and _int(outcome.get("deletedCount"))
             and outcome["deletedCount"] == len(deleted) and outcome.get("deletedTruncated") is False
             and (not deleted or bool(rebuilt)), code, "拆改清单须完整，且只能含原位重建的本段道路")
    no_creation = (outcome.get("created") == [] and _zero(outcome.get("createdCount"))
                   and outcome.get("createdTruncated") is False)
    modified = outcome.get("modified")
    impact_required = bridge_version in PREVIEW_IMPACT_BRIDGE_VERSIONS
    if impact_required:
        _require(no_creation, code, "原位换型不得预报新增对象，新增清单须完整")
        _require(native_road is not None, code, "修改明细须有同一暂停帧的原生道路证据")
    else:
        _require(no_creation and _int(modified) and modified <= 1 and modified + len(deleted) > 0,
                 code, "原位换型不得预报新增对象或修改多于一个独立实体")
    _require(all(_zero(zoning.get(key)) for key in ("changedCells", "occupiedCells")), code, "局部换型不得改变或占用划区格")
    if native_road is not None:
        _preview_utility(body, target, native_road, frame)
    if impact_required:
        _preview_impact(outcome, target["road"], body["roadUtilityStructure"], frame)


def _preview(value: Any, target: dict, session: dict, edits: int, native_road: dict | None = None, *,
             bridge_version: str) -> None:
    code = "LOCAL_PREVIEW_INVALID"
    preview = _obj(value, code, "有原始回执的同帧换型预演")
    captured = _session(preview.get("session"), session["frame"])
    params = _obj(preview.get("params"), code, "预演实际发送参数")
    _require(captured == session and preview.get("route") == PREVIEW_ROUTE and preview.get("status") == 200
             and type(preview["status"]) is int and params.get("invert") is target["invert"]
             and params == replacement_params(target) and _int(preview.get("edits_since_checkpoint"))
             and preview["edits_since_checkpoint"] == edits, code,
             "预演须与本段道路、目标预制件、换型方向、暂停帧及桥编辑计数完全一致")
    validate_preview(preview.get("body"), target, native_road=native_road, frame=session["frame"], bridge_version=bridge_version)


def _junctions(value: Any, target: dict) -> None:
    code = "LOCAL_JUNCTION_UNVERIFIED"
    _require(isinstance(value, list) and len(value) == 2, code, "须按方案顺序核对两端节点及全部道口")
    nodes = set()
    for i, entry in enumerate(value, 1):
        junction = _obj(entry, code, f"第 {i} 端节点")
        _require(_entity(junction.get("node")) and junction.get("complete") is True
                 and type(junction.get("traffic_lights")) is bool and isinstance(junction.get("approaches"), list),
                 code, f"第 {i} 端节点须完整读回接续、信号灯和过街")
        nodes.add(_entity_key(junction["node"]))
        approaches = set()
        for leg in junction["approaches"]:
            _require(isinstance(leg, dict) and _entity(leg.get("road")) and type(leg.get("crosswalk")) is bool,
                     code, f"第 {i} 端的道口实体或过街状态未核实")
            approaches.add(_entity_key(leg["road"]))
        _require(_entity_key(target["road"]) in approaches and len(approaches) == len(junction["approaches"]),
                 code, f"第 {i} 端接续须包含待换型实体且无重复项")
    _require(len(nodes) == 2, code, "两端须为两个不同节点")


def utility_attachment_refs(raw: Any, *, code: str = "LOCAL_CONTINUITY_UNVERIFIED") -> dict[str, list[dict]]:
    """Read the complete, versioned inventory of buildings and physical taps attached to the road."""
    observation = _obj(raw, code, "原生附属对象回读")
    inventory = _obj(observation.get("attachments"), code, "原生附属对象清单")
    result = {}
    for kind in ("roadBuildings", "roadPhysicalTaps"):
        group = _obj(inventory.get(kind), code, kind)
        rows = group.get("items")
        _require(group.get("complete") is True and "reason" in group and group["reason"] is None
                 and isinstance(rows, list) and _int(group.get("count")) and group["count"] == len(rows),
                 code, f"{kind} 附属对象清单不完整或计数不符")
        refs = []
        seen = set()
        for value in rows:
            row = _obj(value, code, f"{kind} 条目")
            entity = row.get("entity")
            _require(_entity(entity) and _entity_key(entity) not in seen, code,
                     f"{kind} 附属对象实体身份缺失或重复")
            seen.add(_entity_key(entity))
            if kind == "roadBuildings":
                _require(row.get("bound") is True, code, f"{kind} 建筑与本段道路的直连未核实")
            else:
                location = _obj(row.get("position"), code, f"{kind} 接点坐标")
                curve = row.get("curvePosition")
                _require(all(_number(location.get(axis)) for axis in "xyz") and _number(curve) and 0 <= curve <= 1,
                         code, f"{kind} 接点的三维位置或本段曲线位置无效")
            refs.append(entity)
        result[kind] = refs
    return result


def _attachment_proof(proof: dict, network: str, expected: set[tuple[str, int, int]], code: str) -> None:
    rows = proof.get("attachments", [] if not expected else None)
    _require(isinstance(rows, list), code, f"{network} 缺少建筑和物理接点的逐项保留证据")
    confirmed = set()
    for value in rows:
        row = _obj(value, code, f"{network} 附属对象保留条目")
        kind, entity = row.get("kind"), row.get("entity")
        _require(kind in ("roadBuildings", "roadPhysicalTaps") and _entity(entity), code,
                 f"{network} 附属对象种类或实体身份无效")
        ref = (kind, *_entity_key(entity))
        _require(ref in expected and ref not in confirmed, code,
                 f"{network} 附属对象 {kind} {ref[1]}:{ref[2]} 超出同帧清单、版本不符或重复")
        _require(row.get("status") in ("PRESERVED", "NOT_APPLICABLE")
                 and all(_text(row.get(key)) for key in ("reference", "detail")), code,
                 f"{network} 附属对象 {kind} {ref[1]}:{ref[2]} 须有保留或不适用的独立原证")
        confirmed.add(ref)
    missing = expected - confirmed
    if missing:
        kind, index, version = min(missing)
        raise Denied(code, f"{network} 缺 {len(missing)} 项附属对象的保留证据，包括 {kind} {index}:{version}")


def _continuity(value: Any, target: dict, session: dict, edits: int, *,
                attachments: dict[str, list[dict]] | None = None) -> None:
    code = "LOCAL_CONTINUITY_UNVERIFIED"
    items = _obj(value, code, "附属供电、供水、排污连续性")
    scope = {**{key: target[key] for key in ("road", "path", "from_prefab", "prefab")}, "session": session,
             "edits_since_checkpoint": edits}
    expected = ({(kind, *_entity_key(entity)) for kind, refs in attachments.items() for entity in refs}
                if attachments is not None else None)
    for network in NETWORKS:
        item = _obj(items.get(network), code, f"{network} 接续证据")
        _require(item.get("continuous") is True and item.get("preserved") is True, code,
                 f"{network} 须独立确认现状接续和换型后保留")
        known = _obj(item.get("scope"), code, f"{network} 证据范围")
        _require(_entity(known.get("road")) and _path(known.get("path")) and _int(known.get("edits_since_checkpoint"))
                 and _session(known.get("session"), session["frame"]) == session and known == scope, code,
                 f"{network} 证据与本段、两种预制件或同一读档暂停帧不一致")
        # Current flow and preview structure cannot establish continuity after replacement.
        _source(item.get("source"), f"{network} 的独立实地核查", manual_only=True)
        proof = _obj(item.get("proof"), code, f"{network} 具体接续原证")
        joins = proof.get("connections")
        _require(proof.get("method") in ("independent_route", "verified_asset_network")
                 and isinstance(joins, list) and len(joins) == 2 and all(_text(ref) for ref in joins)
                 and joins[0].strip() != joins[1].strip() and all(_text(proof.get(k)) for k in ("reference", "detail")),
                 code, f"{network} 缺上游/下游定位、真实接续及目标资产保留的原证")
        if expected is not None:
            _attachment_proof(proof, network, expected, code)


def _protected(value: Any, target: dict) -> None:
    code = "LOCAL_PROTECTION_UNVERIFIED"
    protected = _obj(value, code, "相邻设施与保护对象基线")
    objects = protected.get("objects")
    _require(protected.get("complete") is True and protected.get("unaffected") is True
             and isinstance(objects, list), code, "须完整核对相邻手工设施、保护对象及其出入口均不受影响")
    keys = {_entity_key(target["road"])}
    for item in objects:
        _require(isinstance(item, dict) and _entity(item.get("entity")) and _text(item.get("prefab"))
                 and _entity_key(item["entity"]) not in keys, code, "保护清单含身份不明、重复或错误的对象")
        keys.add(_entity_key(item["entity"]))
    _source(protected.get("source"), "保护对象与出入口基线")


def validate_connected_utility(network: Any, name: str) -> None:
    """Verify the native three-anchor and two reciprocal half-edge evidence for CONNECTED."""
    code = "LOCAL_CONTINUITY_UNVERIFIED"
    network = _obj(network, code, name)
    electricity = name == "electricity"
    source = ("ElectricityNodeConnection/ConnectedFlowEdge/ElectricityFlowEdge" if electricity
              else "WaterPipeNodeConnection/ConnectedFlowEdge/WaterPipeEdge")
    _require(network.get("status") == "CONNECTED" and network.get("source") == source, code, f"{name} 缺少原生接续来源")
    anchors = [_obj(network.get(key), code, f"{name}.{key}") for key in ("start", "middle", "end")]
    nodes = set()
    for anchor in anchors:
        incident = anchor.get("incidentEdges")
        count = anchor.get("incidentCount")
        node = anchor.get("flowNode")
        _require(_entity(node) and anchor.get("complete") is True and anchor.get("reason") is None
                 and isinstance(incident, list) and _int(count, 1) and count == len(incident)
                 and all(isinstance(edge, dict) and _entity(edge.get("entity")) for edge in incident)
                 and len({_entity_key(edge["entity"]) for edge in incident}) == count, code, f"{name} 锚点未完整读取")
        nodes.add(_entity_key(node))
    _require(len(nodes) == len(anchors), code, f"{name} 三个流节点须互不相同")

    through = FLOW_DIRECTIONS["Both"]
    edge_ids = set()
    for key, start, end in zip(("startHalf", "endHalf"), anchors, anchors[1:]):
        half = _obj(network.get(key), code, f"{name}.{key}")
        edge = _obj(half.get("edge"), code, f"{name}.{key}.edge")
        edge_id, edge_start, edge_end = (edge.get(field) for field in ("entity", "startFlowNode", "endFlowNode"))
        a, b = start["flowNode"], end["flowNode"]
        direction = _flow_direction(edge.get("nativeDirection"))
        flags = edge.get("flags")
        blocking = (4 | 16) if electricity else (1 | 4) if name == "water" else (2 | 8)
        _require(all(map(_entity, (edge_id, edge_start, edge_end))) and ((edge_start, edge_end) in ((a, b), (b, a)))
                 and half.get("status") == "CONNECTED" and half.get("reason") is None
                 and edge.get("systemSink") is False and edge.get("disconnected") is False and edge.get("adverse") is False
                 and _int(edge.get("capacity"), 1) and type(edge.get("flow")) is int and _int(flags) and not flags & blocking
                 and direction > 0 and (flags & 3 == direction if electricity else direction == FLOW_DIRECTIONS["Both"]),
                 code, f"{name}.{key} 缺少有效方向、容量、接续或无告警的原生半边")
        for anchor, opposite in ((start, b), (end, a)):
            same_pair = [candidate for candidate in anchor["incidentEdges"] if opposite in (
                candidate.get("startFlowNode"), candidate.get("endFlowNode"))]
            _require(same_pair == [edge], code, f"{name}.{key} 未在两端读到唯一互证的同一条原生边")
        edge_ids.add(_entity_key(edge_id))
        along = direction if edge_start == a else ((direction & 1) << 1) | ((direction & 2) >> 1)
        _require(_flow_direction(half.get("roadDirection")) == along, code, f"{name}.{key} 原生方向与道路方向不符")
        through &= along
    _require(len(edge_ids) == 2 and through > 0 and _flow_direction(network.get("roadDirection")) == through, code,
             f"{name} 两半接续必须为不同边，且有原生读数确认的共同通过方向")


def _native_observation(evidence: dict, scope: dict, *, preview_only: bool) -> dict:
    code = "LOCAL_UTILITY_OBSERVATION_UNVERIFIED"
    observation = _obj(evidence.get("observation"), code, "采数专员同帧原始局部观察")
    raw = observation.get("road_utility_observation")
    try:
        road_utility_evidence.validate_readback(raw, observation)
    except ValueError as exc:
        raise Denied(code, str(exc)) from exc
    _require(observation.get("after") is False and all(observation.get(key) == scope[key] for key in (
        "identity", "session", "edits_since_checkpoint", "game_version", "bridge_version")), code,
        "原始现场观察须与本工单身份、版本和桥编辑计数一致，且发生在换型前")
    check_stop_lines(observation.get("stop_lines"))
    target = scope["target"]
    site_target = observation["target"]
    _require(site_target.get("invert") is target["invert"] and all(site_target.get(key) == target[key] for key in (
        "op_id", "road", "path", "native_path", "from_prefab", "prefab", "width_m", "target_width_m", "length_m")), code,
        "原始现场观察的实体、端点、预制件、方向、宽度或长度与批准段不一致")
    length = raw["road"]["nativeCurveLengthM"]
    _require(_local_length(length), "LOCAL_LENGTH_UNVERIFIED", f"原生 Curve 长 {length!r} 须在 (0, {MAX_LENGTH_M:g}] 米内")
    for network in NETWORKS:
        current = raw["networks"][network]
        status = current["status"]
        _require(status == "CONNECTED" or (preview_only and status == "UNOBSERVABLE"),
                 "LOCAL_CONTINUITY_UNVERIFIED", f"{network} 的原生接续状态为 {status}")
        if status == "CONNECTED":
            validate_connected_utility(current, network)
    return raw["road"]


def _validated(order: Any, tia_receipt: Any, evidence: Any, *, after: bool, preview_only: bool = False) -> tuple[dict, dict]:
    order = _obj(order, "LOCAL_ORDER_SCOPE", "工单")
    step, identity, approval = _approved_step(order, after=after)
    evidence = _obj(evidence, "LOCAL_EVIDENCE_REQUIRED", "局部安全证据")
    _require(evidence.get("kind") == EVIDENCE_KIND and _identity(evidence.get("identity"))
             and evidence["identity"] == identity
             and all(evidence.get(key) == order[key] for key in ("wo_id", "proposal_id", "plan_sha256")),
             "LOCAL_EVIDENCE_REQUIRED", "须提供正式工单、方案指纹和同一轮次的局部安全证据")
    versions = {key: evidence.get(key) for key in ("game_version", "bridge_version")}
    _require(all(map(_text, versions.values())), "LOCAL_EVIDENCE_REQUIRED", "局部证据须记录现场游戏与桥版本")
    native_utility = versions["bridge_version"] in NATIVE_UTILITY_BRIDGE_VERSIONS
    if native_utility:
        _require(versions["game_version"].split()[0] == NATIVE_UTILITY_GAME_RELEASE, "LOCAL_UTILITY_OBSERVATION_UNVERIFIED",
                 "原生三网局部证据只适用于已核对的游戏版本")
    _tia(tia_receipt, order, identity)
    session = _session(evidence.get("session"), order.get("snapshot_frame"))
    edits = evidence.get("edits_since_checkpoint")
    _require(_int(edits), "LOCAL_EVIDENCE_REQUIRED", "局部证据须记录同帧原生桥编辑计数")
    target = _target(evidence.get("target"), step, native_utility=native_utility)
    _approve(order, target, approval)
    check_stop_lines(evidence.get("stop_lines"))
    _source(evidence.get("stop_line_source"), "四条停手线")
    _junctions(evidence.get("junctions"), target)
    _source(evidence.get("junction_source"), "信号、过街与接续")
    _protected(evidence.get("protected"), target)
    scope = {"target": target, "session": session, "identity": identity, "edits_since_checkpoint": edits, **versions}
    if native_utility:
        scope["native_utility_road"] = _native_observation(evidence, scope, preview_only=preview_only)
        if preview_only:
            return scope, approval
    attachments = (utility_attachment_refs(evidence["observation"]["road_utility_observation"])
                   if versions["bridge_version"] in PREVIEW_IMPACT_BRIDGE_VERSIONS else None)
    _continuity(evidence.get("continuity"), target, session, edits, attachments=attachments)
    return scope, approval


def validate_for_preview(order: Any, tia_receipt: Any, evidence: Any) -> dict:
    """Check the local work order and prerequisite evidence before capturing a true preview."""
    scope, _ = _validated(order, tia_receipt, evidence, after=False, preview_only=True)
    return scope


def _order_binding(order: dict) -> dict:
    step, = order["steps"]
    fixed = {key: val for key, val in step.items() if key not in ("state", "attempts", "result", "was_sent", "sent_at")}
    return {**{key: val for key, val in order.items() if key not in ("steps", "last_stop")}, "steps": [fixed]}


def _receipt(order: dict, tia_receipt: dict, evidence: dict, *, after: bool) -> dict:
    scope, approval = _validated(order, tia_receipt, evidence, after=after)
    _preview(evidence.get("preview"), scope["target"], scope["session"], scope["edits_since_checkpoint"],
             scope.get("native_utility_road"), bridge_version=scope["bridge_version"])
    if "native_utility_road" in scope:
        scope["utility_target_prefab"] = evidence["preview"]["body"]["roadUtilityStructure"]["targetPrefab"]
    receipt = {"kind": RECEIPT_KIND, "schema_version": 1, "admission": "ALLOW",
               **{key: order[key] for key in ("wo_id", "proposal_id", "plan_sha256")}, **scope,
               "hashes": {label: _digest(value) for label, value in (("order", _order_binding(order)), ("approval", approval),
                         ("tia_receipt", tia_receipt), ("evidence", evidence))}}
    return {**receipt, "sha256": _digest(receipt)}


def admit(order: Any, tia_receipt: Any, evidence: Any) -> dict:
    """Validate explicit evidence without opening any game connection."""
    return _receipt(order, tia_receipt, evidence, after=False)


def verify_receipt(receipt: Any, order: Any, tia_receipt: Any, evidence: Any, *, after: bool = False) -> dict:
    """Recompute admission with the original files before using the receipt."""
    expected = _receipt(order, tia_receipt, evidence, after=after)
    _require(isinstance(receipt, dict) and _digest(receipt) == _digest(expected), "LOCAL_RECEIPT_MISMATCH",
             "局部准入回执与当前工单、批准、TIA 或现场证据不一致，须重新出具")
    return expected


def _read_json(path: str) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 对象含重复字段")
        return result

    def invalid_number(value: str) -> None:
        raise ValueError(f"JSON 含无效数值 {value}")

    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid_number)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("admit", help="离线核对并签发单段道路局部准入回执")
    for flag in ("--wo", "--tia-receipt", "--evidence"):
        command.add_argument(flag, required=True)
    command.add_argument("--out")
    args = parser.parse_args(argv)

    try:
        order = _read_json(args.wo)
        if args.out:
            sources = [args.wo, args.tia_receipt, args.evidence]
            if isinstance(order, dict):
                sources.extend(order[key] for key in ("plan", "approval") if _text(order.get(key)))
            destination = Path(args.out)
            output_paths = {destination.resolve(), destination.with_suffix(".tmp").resolve()}
            _require(not output_paths.intersection(Path(item).resolve() for item in sources),
                     "LOCAL_INPUT_OUTPUT_COLLISION", "回执文件路径不得覆盖工单、方案、批准、TIA 或来源证据")
        output = admit(order, _read_json(args.tia_receipt), _read_json(args.evidence))
    except Denied as exc:
        output = {"kind": RECEIPT_KIND, "admission": "DENY", "code": exc.code, "detail": exc.detail}
    except (OSError, ValueError, TypeError) as exc:
        output = {"kind": RECEIPT_KIND, "admission": "DENY", "code": "LOCAL_INPUT_INVALID", "detail": str(exc)}
    if args.out and output.get("admission") == "ALLOW":
        import plan_executor

        try:
            plan_executor._save(Path(args.out), output)
        except OSError as exc:
            output = {"kind": RECEIPT_KIND, "admission": "DENY", "code": "LOCAL_OUTPUT_FAILED", "detail": str(exc)}
    print(json.dumps(output, ensure_ascii=False))
    return 0 if output["admission"] == "ALLOW" else 2


if __name__ == "__main__":
    sys.exit(main())
