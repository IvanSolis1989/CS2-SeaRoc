#!/usr/bin/env python3
"""同帧预演枢纽原生端口及与现有路网的联合接入，输出诊断证据。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import bridge_guard
import definition_evidence
import city_plan
import local_traffic_observe as local
import plan_preview
import sim_hold
import work_order_lock
from _common import identity_of, load_json, resolve_mode


BRIDGE_VERSION = sim_hold.BASE_NATIVE_PAUSE_VERSION
CAPABILITY = "hubJointPreview"
IDENTITY = ("save_id", "run_id", "wo_id", "synthetic", "revision")
EXPECTED = ("sessionGuid", "loadGeneration", "frameIndex", "editsSinceCheckpoint")
SCHEMA = 1
MAX_SEGMENTS = 12
RESIDUE = definition_evidence.RESIDUE
FACILITIES = {"seaway": "CargoHarbor01", "airport-road": "InternationalAirport01"}
PROOF_SCOPE = {"probe": "facility_only_native_temp_port_probe",
               "joint": "facility_and_local_access_in_one_native_temp_scene"}
SEA_NAVIGATION = "UNVERIFIED_VESSEL_CLEARANCE_CROSSINGS_OUTSIDE_ROUTE_AND_BERTH"
SEA_STOP_SOURCE = "TransportStop + TransportStopData.Ship/CargoTransport + AccessLane"
SEA_STOP_OBSERVED = "NATIVE_CARGO_SHIP_STOP_LANE_OBSERVED"
SEA_STOP_UNKNOWN = "NATIVE_CARGO_SHIP_STOP_BINDING_UNOBSERVABLE"
RAIL_SEPARATED = "SEPARATED_NATIVE_LANE_ENVELOPES"


class PreviewError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


def _check(condition: bool, code: str, detail: str) -> None:
    if not condition:
        raise PreviewError(code, detail)


def _fields(value: Any, required: set[str], optional: tuple[str, ...] = ()) -> bool:
    return isinstance(value, dict) and required <= set(value) <= required.union(optional)


def _text(value: Any, limit: int = 120) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value == value.strip() and value.isprintable()


def _number(value: Any, lo: float, hi: float) -> bool:
    return local._finite(value) and lo <= value <= hi


def _zero(value: Any) -> bool:
    return type(value) is int and value == 0


def _entity(value: Any) -> bool:
    return (_fields(value, {"index", "version"})
            and all(type(value[key]) is int and 0 < value[key] <= 2147483647 for key in ("index", "version")))


def _clock(value: Any) -> bool:
    if not _fields(value, set(EXPECTED)) or not _text(value["sessionGuid"]):
        return False
    try:
        nonempty = UUID(value["sessionGuid"]).int != 0
    except ValueError:
        return False
    return nonempty and all(type(value[key]) is int and 0 <= value[key] <= limit for key, limit in (
        ("loadGeneration", 2147483647), ("frameIndex", 4294967295), ("editsSinceCheckpoint", 2147483647)))


def _point(value: Any, *, endpoint: bool = False) -> bool:
    return (_fields(value, {"x", "z"}, ("elev", "node") if endpoint else ())
            and all(_number(value[key], -100000, 100000) for key in ("x", "z"))
            and ("elev" not in value or _number(value["elev"], -30, 60)))


def _xyz(value: Any) -> bool:
    return isinstance(value, dict) and all(_number(value.get(key), -100000, 100000) for key in "xyz")


def _observed_pose(building: dict, facility: dict) -> bool:
    actual, planned, rotation = building.get("position"), facility.get("position"), local._dict(building.get("rotation"))
    flags = building.get("tempFlags")
    if (not _xyz(actual) or not _xyz(planned) or not _text(flags, 200) or "owner" not in building
            or building["owner"] is not None or "Create" not in {flag.strip() for flag in flags.split(",")}
            or not all(_number(rotation.get(axis), -1.001, 1.001) for axis in "xyzw")):
        return False
    # 原生用 Transform 比对 5 cm，回执现在给实际 Temp pose，非重复打印输入点。
    return (math.dist([actual[axis] for axis in "xyz"], [planned[axis] for axis in "xyz"]) <= 0.050001
            and abs(sum(rotation[axis] ** 2 for axis in "xyzw") - 1) <= 0.001001)


def _end_key(end: dict) -> tuple:
    return end["x"], end["z"], end.get("elev")


def _chain(segments: Any, anchor: Any, kind: str) -> None:
    code = "HUB_PREVIEW_SCOPE"
    _check(_entity(anchor), code, "联合预演须指定有版本的现有末端节点")
    _check(isinstance(segments, list) and 1 <= len(segments) <= MAX_SEGMENTS, code, "只接收一条有界的连续接入链")
    anchor_ref = f"{anchor['index']}:{anchor['version']}"
    previous, seen, points = None, set(), set()
    for index, segment in enumerate(segments):
        _check(_fields(segment, {"id", "prefab", "start", "end"}, ("controls", "snap")), code, "接入段字段超出预演范围")
        label, prefab = segment["id"], segment["prefab"]
        _check(_text(label, 80) and label not in seen and _text(prefab) and prefab == segments[0]["prefab"],
               code, "接入段编号无效，或同链使用不同资产")
        _check((kind == "seaway" and prefab == "Medium Seaway") or
               (kind == "airport-road" and "seaway" not in prefab.casefold() and "boatway" not in prefab.casefold()),
               code, "货港链仅接收 Medium Seaway，机场链须交原生分型核验车行道路")
        start, end = segment["start"], segment["end"]
        required_node = {"node": anchor_ref} if index == len(segments) - 1 else {}
        _check(_point(start, endpoint=True) and _point(end, endpoint=True) and "node" not in start
               and {key: end[key] for key in ("node",) if key in end} == required_node,
               code, "仅链尾可明确吸附所报现有节点；链首须等设施原生临时端口")
        start_key, end_key = _end_key(start), _end_key(end)
        _check(start_key[:2] != end_key[:2] and (previous is None or start_key == previous)
               and end_key[:2] not in points, code, "接入链断开、折返或含零长度段")
        if kind == "seaway":
            _check("controls" not in segment and not (start.get("elev", 0) or end.get("elev", 0)),
                   code, "Medium Seaway 仅接收无高差的原生直线段")
        controls = segment.get("controls")
        if "controls" in segment:
            _check(isinstance(controls, list) and 1 <= len(controls) <= 2 and all(_point(p) for p in controls),
                   code, "曲线控制点无效")
        if "snap" in segment:
            _check(_number(segment["snap"], 0, 50), code, "吸附距离须在 0 至 50 米之间")
        seen.add(label)
        points.add(start_key[:2])
        previous = end_key


def _facility(plan: dict, facility_id: str, kind: str) -> dict:
    matches = [row for row in plan.get("facilities", []) if row.get("id") == facility_id]
    _check(len(matches) == 1, "HUB_PREVIEW_FACILITY", "方案或草稿须唯一标识预演设施")
    facility = matches[0]
    # 港口实际朝向由桥的岸线放置工具回读；输入的角度仅供对照。
    rotation = facility.get("rotation", 0)
    _check(facility.get("place") not in ("roadside", "stop", "interchange") and _text(facility.get("prefab"))
           and facility["prefab"] == FACILITIES[kind]
           and all(_number(facility.get(key), -100000, 100000) for key in ("x", "z"))
           and _number(rotation, -360, 360), "HUB_PREVIEW_FACILITY", "设施须来自方案或草稿的明确坐标、资产和朝向")
    return {"prefab": facility["prefab"], "x": facility["x"], "z": facility["z"], "rotationDegrees": rotation}


def prepare(mode: str, plan_path: Path, draft_path: Path | None, request: Any) -> tuple[dict, dict]:
    code = "HUB_PREVIEW_SCOPE"
    joint = mode == "joint"
    fields = {"identity", "expected", "facility_id", "kind"} | ({"segments", "anchor"} if joint else set())
    _check(mode in ("probe", "joint") and _fields(request, fields), code, "请求须单独指定 probe 或 joint 预演字段")
    identity = request["identity"]
    _check(_fields(identity, set(IDENTITY)) and all(_text(identity[key]) for key in ("save_id", "run_id", "wo_id"))
           and identity["synthetic"] is False and type(identity["revision"]) is int and identity["revision"] > 0,
           code, "请求须绑定正式存档、采集轮次、工单及正整数 revision")
    kind, facility_id = request["kind"], request["facility_id"]
    _check(kind in ("seaway", "airport-road") and _text(facility_id) and _clock(request["expected"]), code,
           "请求须提供设施编号、预演类别及确切原生载入身份、帧和编辑计数")
    if joint:
        _chain(request["segments"], request["anchor"], kind)
    plan = city_plan.load_plan(plan_path)
    who = identity_of(plan)
    _check(who["save_id"] == identity["save_id"] and who["synthetic"] is False and _text(plan.get("proposal_id")),
           code, "方案须属于当前正式存档")
    base_sha = city_plan.plan_sha256(plan)
    if draft_path is not None:
        plan, chosen = plan_preview.merge_draft(plan, load_json(str(draft_path)))
        _check(facility_id in chosen, code, "使用 --draft 时应在草稿内明确本次设施")
    evidence = {"identity": identity, "proposal_id": plan["proposal_id"], "plan_sha256": base_sha,
                "preview_plan_sha256": city_plan.plan_sha256(plan), "facility_id": facility_id}
    body = {"schemaVersion": SCHEMA, "mode": mode, "kind": kind, "expected": request["expected"],
            "facility": _facility(plan, facility_id, kind)}
    if joint:
        body.update(segments=request["segments"], anchor=request["anchor"])
    return evidence, body


def _binding(identity: dict, token: str, lock_path: Path, summary_path: Path) -> tuple[dict, str]:
    lock = bridge_guard.validate_work_order_lock(token, lock_path=lock_path)
    _check(all(lock[key] == identity[key] for key in IDENTITY) and work_order_lock.LOCAL_TRAFFIC_FIX not in lock,
           "HUB_PREVIEW_LOCK_MISMATCH", "预演须使用相同身份的普通施工锁")
    ledger_path = work_order_lock.ledger_path(lock_path)
    blocked = work_order_lock.rollback_block(lock, ledger_path)
    _check(blocked is None, "HUB_PREVIEW_ROLLBACK_PENDING", str(blocked))
    summary_id = identity_of(load_json(str(summary_path)))
    _check(all(summary_id[key] == identity[key] for key in ("run_id", "save_id", "synthetic"))
           and summary_id["revision"] == str(identity["revision"]), "HUB_PREVIEW_AUDIT_IDENTITY",
           "当前体检摘要与工单的存档、采集轮次或 revision 不同")
    ledger = work_order_lock.read_ledger(ledger_path)
    city = (ledger or {}).get("cities", {}).get(work_order_lock.city_key(identity["save_id"], False), {})
    _check(_text(city.get("city_name")) and _text(city.get("session_guid")), "HUB_PREVIEW_CITY_UNREGISTERED",
           "回滚台账须登记当前存档的城市名称及原生会话")
    mode, _, _, _ = resolve_mode(None, profile_path=lock_path.parent / "save-profile.json",
                                save_id=identity["save_id"], synthetic=False)
    return city, mode


def _scene(state: dict, expected: dict, city: dict, mode: str) -> dict:
    scene = local._scene(state)
    sim, session = local._dict(state.get("simulation")), local._dict(state.get("session"))
    actual = {key: (sim if key == "frameIndex" else session).get(key) for key in EXPECTED}
    _check(_clock(actual) and actual == expected and local._scene_ready(scene)
           and scene["city_name"] == city["city_name"] and actual["sessionGuid"] == city["session_guid"],
           "HUB_PREVIEW_SCENE_CHANGED", "当前城市、载入身份、原生帧或编辑计数与预演输入不同")
    _check(all(_number(sim.get(key), 0, 0) for key in ("selectedSpeed", "effectiveSpeed"))
           and local._dict(session.get("options")).get("unlimitedMoney") is (mode == "unlimited"),
           "HUB_PREVIEW_PAUSE_OR_MODE", "须证实设定和实际均为零速且与登记经济模式一致")
    return {**scene, "forcedPause": sim.get("forcedPause"), "clock": actual}


def _idle(data: dict) -> bool:
    tools, residue = data.get("tools"), local._dict(data.get("residue"))
    return (isinstance(tools, list) and bool(tools) and all(local._dict(tool).get("stage") == "Idle" for tool in tools)
            and data.get("hubPreviewCleanupPending") is False and data.get("hubPreviewCleanupNeedsReload") is False
            and all(_zero(residue.get(key)) for key in RESIDUE))


def _check_idle(data: dict, *, before: bool) -> None:
    _check(data.get("hubPreviewCleanupNeedsReload") is not True, "HUB_PREVIEW_CLEANUP_RELOAD_REQUIRED",
           "原生桥记录清场需要重新载入，由施工总控另行处理")
    if before:
        _check(_idle(data), "HUB_PREVIEW_TOOLS_BUSY", "工具须空闲且没有待清场、Temp、定义或警告残留")
    else:
        _check(_idle(data), "HUB_PREVIEW_CLEANUP_UNVERIFIED", "预演后工具或 Temp 等残留未证实已清空")


def _stops(read: Any, scene: dict, report: dict, bridge_version: str = BRIDGE_VERSION) -> None:
    def read_stop(path: str, **params: Any) -> dict:
        value = read(path, **params)
        if path == "/city/vehicles":
            reported = local._dict(value.get("deadlocks"))
            report["deadlock_reading"] = reported
            count = reported.get("count")
            if local._nat(count) and count > 0:
                report["stop_lines"]["deadlocks"] = count
                raise PreviewError("HUB_PREVIEW_STOP_LINE", "桥实读车辆死锁，停止预演流程")
            _check("area" in value and value["area"] is None and _zero(count) and reported.get("items") == [],
                   "HUB_PREVIEW_STOP_LINES_UNAVAILABLE", "车辆死锁读数缺少完整的全城证据")
            if "frameIndex" in value:
                _check(type(value["frameIndex"]) is int and value["frameIndex"] == scene["frame"],
                       "HUB_PREVIEW_SCENE_CHANGED", "车辆死锁读取的原生帧与预演帧不同")
        return value

    report.update(stop_lines=dict.fromkeys(local.STOP_FIELDS), issues=[])
    if local._read_stop_lines(read_stop, scene, report):
        _check(report["bridge_version"] == bridge_version, "HUB_PREVIEW_BRIDGE_CAPABILITY", "停手线读取的桥版本发生变化")
        return
    if any(local._nat(value) and value > 0 for value in report["stop_lines"].values()):
        raise PreviewError("HUB_PREVIEW_STOP_LINE", "桥实读缺水、缺电或倒灌，停止预演流程")
    raise PreviewError("HUB_PREVIEW_STOP_LINES_UNAVAILABLE", "桥未证实四项停手线全为 0")


def inspect_native(status: int, reply: Any, request: dict, *, definition_baseline: dict | None = None) -> list[str]:
    """只认可完整同场证据；保留拒绝回执供诊断。"""
    reply = local._dict(reply)
    hub = local._dict(reply.get("hubJoint"))
    unchanged = local._dict(reply.get("unchanged"))
    coverage = local._dict(reply.get("coverage"))
    demolition = local._dict(reply.get("willDemolish"))
    facility = local._dict(hub.get("facility"))
    site = request["facility"]
    errors = []
    if status != 200:
        errors.append("HUB_NATIVE_HTTP_REFUSED")
    if (type(hub.get("schemaVersion")) is not int or hub["schemaVersion"] != SCHEMA
            or any(hub.get(key) != request.get(key) for key in ("mode", "kind", "anchor"))
            or facility.get("prefab") != site["prefab"]
            or any(not _number(facility.get(key), -100000, 100000) or abs(facility[key] - site[key]) > 0.01
                   for key in ("x", "z", "rotationDegrees"))):
        errors.append("HUB_NATIVE_SCOPE_MISMATCH")
    if not _xyz(facility.get("position")) or not _number(facility.get("appliedRotationDegrees"), -360, 360):
        errors.append("HUB_NATIVE_FACILITY_POSE_UNVERIFIED")
    if any(not _clock(hub.get(key)) or hub[key] != request["expected"] for key in ("before", "after")):
        errors.append("HUB_NATIVE_SCENE_CHANGED")
    if (reply.get("preview") is not True or reply.get("applied") is not False or hub.get("applied") is not False
            or hub.get("formalSendAuthorized") is not False):
        errors.append("HUB_NATIVE_PREVIEW_ONLY_UNVERIFIED")
    scope = PROOF_SCOPE[request["mode"]]
    if (hub.get("proofScope") != scope or coverage.get("scope") != scope
            or coverage.get("sameTempScene") is not (request["mode"] == "joint")
            or request["kind"] == "seaway" and hub.get("navigationStatus") != SEA_NAVIGATION):
        errors.append("HUB_NATIVE_PROOF_SCOPE_UNVERIFIED")
    cleanup = (definition_evidence.preview_scope(reply, before=definition_baseline, state=request["expected"]) is not None
               if definition_baseline is not None else unchanged.get("status") == "PASS"
               and all(_zero(local._dict(unchanged.get("residue")).get(key)) for key in RESIDUE))
    if not cleanup or hub.get("cleanupVerified") is not True:
        errors.append("HUB_NATIVE_CLEANUP_UNVERIFIED")
    if (coverage.get("gameValidated") is not True or reply.get("verdict") != "pass" or hub.get("ok") is not True
            or reply.get("ok") is not True):
        errors.append("HUB_NATIVE_VALIDATION_REFUSED")
    if (not all(_zero(reply.get(key)) for key in ("warningCount", "errorCount"))
            or any(reply.get(key) != [] for key in ("warnings", "errors"))):
        errors.append("HUB_NATIVE_ERRORS_OR_WARNINGS")
    if not _zero(demolition.get("count")) or not _zero(demolition.get("buildings")) or demolition.get("items") != []:
        errors.append("HUB_NATIVE_DEMOLITION_UNVERIFIED")
    if request["kind"] == "airport-road" and request["mode"] == "joint":
        if (hub.get("airportRoadBindingStatus") != "OBSERVED_ON_CANDIDATE_TEMP_ROAD"
                or hub.get("airportExistingRoadProbeVerified") is not False):
            errors.append("HUB_NATIVE_AIRPORT_TEMP_ROAD_BINDING_UNVERIFIED")
    return errors + _proof_errors(hub, request)


def _ref(value: Any) -> tuple[int, int] | None:
    return (value["index"], value["version"]) if _entity(value) else None


def _lanes(value: Any) -> bool:
    if not isinstance(value, list) or not value:
        return False
    for lane in value:
        lane = local._dict(lane)
        curve = lane.get("curve")
        if (not _ref(lane.get("entity")) or not _ref(lane.get("prefab")) or not _text(lane.get("pathMethods"), 200)
                or not _number(lane.get("width"), 0, 100000) or lane["width"] <= 0
                or not isinstance(curve, list) or len(curve) != 4 or not all(_xyz(point) for point in curve)
                or not all(local._nat(lane.get(key)) for key in ("startOwnerIndex", "endOwnerIndex"))):
            return False
    return True


def _span(value: Any) -> tuple | None:
    row = local._dict(value)
    span = tuple(_ref(row.get(key)) for key in ("edge", "startNode", "endNode"))
    return span if None not in span and len(set(span)) == 3 else None


def _airport_existing_road(hub: dict, ports: dict) -> bool:
    status, verified = hub.get("airportRoadBindingStatus"), hub.get("airportExistingRoadProbeVerified")
    if (type(verified) is not bool or status not in ("OBSERVED_LIVE_ROAD", "UNOBSERVABLE")
            or ports.get("existingRoadBindingStatus") != status):
        return False
    if status == "UNOBSERVABLE":
        return verified is False and ports.get("existingRoad") is None
    existing = local._dict(ports.get("existingRoad"))
    road = local._dict(existing.get("road"))
    binding = local._dict(ports.get("buildingRoad"))
    curve = existing.get("curve")
    if (not _span(road) or not _lanes(road.get("lanes")) or not _ref(existing.get("prefab"))
            or not isinstance(curve, list) or len(curve) != 4 or not all(_xyz(point) for point in curve)
            or not _number(existing.get("curvePosition"), 0, 1) or not _number(binding.get("curvePosition"), 0, 1)
            or abs(binding["curvePosition"] - existing["curvePosition"]) > 1e-6
            or _ref(binding.get("edge")) != _ref(road.get("edge")) or binding.get("source") != "Game.Buildings.Building.m_RoadEdge"):
        return False
    return verified is (ports.get("trackRoadClearance") == RAIL_SEPARATED and ports.get("trackRoadConflict") is None)


def _cargo_ship_stop(value: Any, building: tuple) -> bool:
    stop = local._dict(value)
    status, rows = stop.get("status"), stop.get("stops")
    if stop.get("source") != SEA_STOP_SOURCE or status not in (SEA_STOP_OBSERVED, SEA_STOP_UNKNOWN) or not isinstance(rows, list):
        return False
    has_binding = False
    for row in rows:
        row = local._dict(row)
        if (not all(_ref(row.get(key)) for key in ("entity", "prefab")) or type(row.get("ownedWatercraftLane")) is not bool
                or "owner" not in row or not (_ref(row["owner"]) or row["owner"] is None and _ref(row["entity"]) == building)):
            return False
        if row["ownedWatercraftLane"]:
            if not _ref(row.get("accessLane")) or not _number(row.get("accessPosition"), 0, 1):
                return False
            has_binding = True
    return has_binding == (status == SEA_STOP_OBSERVED)


def _matching_link(link: Any, where: tuple, edges: set[tuple], anchor: Any = None) -> bool:
    link = local._dict(link)
    first, second = _ref(link.get("first")), _ref(link.get("second"))
    forward, reverse = link.get("forwardTransferCount"), link.get("reverseTransferCount")
    if (_ref(link.get("node")) != where or None in (first, second) or first == second
            or link.get("source") != "Node.ConnectedEdge + SubLane + CarLane + Lane.PathNode"
            or not all(local._nat(count) and count > 0 for count in (forward, reverse))
            or type(link.get("matchingLaneCount")) is not int or link["matchingLaneCount"] != forward + reverse):
        return False
    if anchor is None:
        return {first, second} == edges and link.get("pinned") is None and link.get("externalOriginal") is None
    existing = _ref(link.get("externalOriginal"))
    return (_ref(link.get("pinned")) == anchor and existing is not None and existing not in edges
            and len({first, second} & edges) == 1)


def _water_site(value: Any, planned: list[dict], anchor: tuple) -> tuple | None:
    water = local._dict(value)
    asset, tail, crossings = (local._dict(water.get(key)) for key in ("asset", "tail", "crossings"))
    existing_edge, route = _ref(tail.get("edge")), water.get("route")
    if (water.get("status") != "READY_FOR_NATIVE_PREVIEW" or water.get("gameValidated") is not False
            or asset.get("name") != "Medium Seaway" or asset.get("layers") != "Waterway" or asset.get("connectsTo") != "Waterway"
            or asset.get("locked") is not False or _ref(tail.get("node")) != anchor or existing_edge is None
            or not _xyz(tail.get("position")) or not isinstance(route, list) or len(route) != len(planned)
            or not all(_text(water.get(key), 250) for key in ("waterScope", "ownershipScope"))
            or crossings.get("status") != "HORIZONTAL_CANDIDATES_ONLY" or not _zero(crossings.get("count"))
            or crossings.get("truncated") is not False or crossings.get("candidates") != []):
        return None
    for observed, segment in zip(route, planned):
        observed = local._dict(observed)
        if (observed.get("id") != segment["id"] or not _number(observed.get("minimumDepthMeters"), 0, 100000)
                or observed["minimumDepthMeters"] <= 0):
            return None
        for key in ("start", "end"):
            point = observed.get(key)
            if not _point(point) or any(abs(point[axis] - segment[key][axis]) > 0.01 for axis in ("x", "z")):
                return None
    return existing_edge


def _protected_impact(impact: Any, anchor: Any, terminal: Any) -> bool:
    impact = local._dict(impact)
    affected, count = impact.get("existingAffected"), impact.get("existingAffectedCount")
    if (impact.get("complete") is not True or impact.get("safe") is not True or not _zero(impact.get("issueCount"))
            or impact.get("nativeIssues") != [] or type(count) is not int or count not in (0, 1)
            or not isinstance(affected, list) or len(affected) != count):
        return False
    return not affected or bool(anchor and terminal and all(
        local._dict(row).get("classification") == "same_pinned_node" and _ref(row.get("original")) == anchor
        and _ref(row.get("temporary")) == terminal and isinstance(row.get("originalEntity"), dict) for row in affected))


def _directed_lane(value: Any) -> tuple | None:
    value = local._dict(value)
    lane, reverse = _ref(value.get("lane")), value.get("reverse")
    return (lane, reverse) if lane is not None and type(reverse) is bool else None


def _continuous_lanes(path: Any, expected: list[tuple], lane_owners: dict[tuple, set[tuple]]) -> bool:
    path = local._dict(path)
    if path.get("status") != "CONTINUOUS_NATIVE_BIDIRECTIONAL":
        return False
    reverse = [(node, last, first) for node, first, last in reversed(expected)]
    for direction, sequence in (("forward", expected), ("reverse", reverse)):
        steps = path.get(direction)
        if not isinstance(steps, list) or len(steps) != len(sequence):
            return False
        previous = None
        for step, (node, first, last) in zip(steps, sequence):
            step = local._dict(step)
            start, end = (_directed_lane(step.get(key)) for key in ("from", "to"))
            via = _ref(step.get("via"))
            if (tuple(_ref(step.get(key)) for key in ("node", "fromEdge", "toEdge")) != (node, first, last)
                    or None in (via, start, end) or via in {start[0], end[0]}
                    or previous is not None and start != previous
                    or first in lane_owners and start[0] not in lane_owners[first]
                    or last in lane_owners and end[0] not in lane_owners[last]):
                return False
            previous = end
    return True


def _proof_errors(hub: dict, request: dict) -> list[str]:
    ports = local._dict(hub.get("temporaryPorts"))
    building = local._dict(ports.get("building"))
    water = request["kind"] == "seaway"
    port_rows = ports.get("waterPorts") if water else ports.get("trackLanes")
    source = "Temp+PrefabRef+Transform+Owner"
    if (ports.get("complete") is not True or not _ref(building.get("entity")) or not _ref(building.get("prefab"))
            or building.get("source") != source or not _observed_pose(building, local._dict(hub.get("facility")))
            or not isinstance(port_rows, list) or not port_rows):
        return ["HUB_NATIVE_PORTS_UNVERIFIED"]
    if water:
        if not _cargo_ship_stop(ports.get("cargoShipStop"), _ref(building["entity"])):
            return ["HUB_NATIVE_CARGO_STOP_PROOF_INVALID"]
        for row in port_rows:
            row = local._dict(row)
            edge = local._dict(row.get("internalEdge"))
            if (row.get("role") != "NATIVE_WATERWAY_TERMINAL_CANDIDATE" or not _ref(row.get("node"))
                    or not _xyz(row.get("position")) or not _span(edge) or not _lanes(edge.get("lanes"))
                    or _ref(row["node"]) not in _span(edge)[1:]):
                return ["HUB_NATIVE_WATER_PORT_UNVERIFIED"]
    elif not any(_span(row) and _lanes(row.get("lanes")) and len({_ref(lane["entity"]) for lane in row["lanes"]}) >= 2
                 for row in port_rows):
        return ["HUB_NATIVE_DOUBLE_TRACK_UNVERIFIED"]

    if request["mode"] == "probe":
        if (ports.get("connected") is not False or ports.get("reason") != "NATIVE_PORTS_OBSERVED"
                or ports.get("accessEdges") != [] or ports.get("links") != [] or hub.get("segments") is not None):
            return ["HUB_NATIVE_PROBE_SCOPE_MISMATCH"]
        if not _protected_impact(hub.get("impact"), None, None):
            return ["HUB_NATIVE_PROTECTED_IMPACT_UNVERIFIED"]
        return [] if water or _airport_existing_road(hub, ports) else ["HUB_NATIVE_AIRPORT_LIVE_ROAD_PROOF_INVALID"]

    planned, found, access = request["segments"], hub.get("segments"), ports.get("accessEdges")
    anchor = _ref(request["anchor"])
    if (ports.get("connected") is not True or ports.get("reason") != "NATIVE_SAME_SCENE_ACCESS_PROVED"
            or _ref(hub.get("anchor")) != anchor or not isinstance(found, list) or not isinstance(access, list)
            or len(found) != len(planned) or len(access) != len(planned)):
        return ["HUB_NATIVE_JOINT_UNVERIFIED"]
    spans, access_spans = [_span(row) for row in found], {_span(row) for row in access}
    if (None in spans or len(set(spans)) != len(spans) or set(spans) != access_spans
            or not all(_lanes(row.get("lanes")) for row in access)
            or [_ref(row.get("endNode")) for row in found[:-1]] != [_ref(row.get("startNode")) for row in found[1:]]
            or any(row.get("id") != segment["id"] or row.get("joined") is not True or row.get("originalAnchor") is not None
                   for row, segment in zip(found[:-1], planned[:-1]))
            or found[-1].get("id") != planned[-1]["id"] or found[-1].get("joined") is not True
            or _ref(found[-1].get("originalAnchor")) != anchor):
        return ["HUB_NATIVE_ACCESS_CHAIN_UNVERIFIED"]
    head, terminal = spans[0][1], spans[-1][2]
    if not _protected_impact(hub.get("impact"), anchor, terminal):
        return ["HUB_NATIVE_PROTECTED_IMPACT_UNVERIFIED"]
    links = ports.get("links")
    if not isinstance(links, list) or len(links) != len(spans) + int(water):
        return ["HUB_NATIVE_LANE_LINKS_UNVERIFIED"]
    path = []
    for current, onward in zip(spans, spans[1:]):
        if sum(_matching_link(link, current[2], {current[0], onward[0]}) for link in links) != 1:
            return ["HUB_NATIVE_LANE_LINKS_UNVERIFIED"]
        path.append((current[2], onward[0], current[0]))
    outer = [link for link in links if _matching_link(link, terminal, {spans[-1][0]}, anchor)]
    if len(outer) != 1 or _ref(outer[0]["externalOriginal"]) in {span[0] for span in spans}:
        return ["HUB_NATIVE_EXTERNAL_ANCHOR_UNVERIFIED"]
    outer_edge, = {_ref(outer[0]["first"]), _ref(outer[0]["second"])} - {spans[-1][0]}
    path = [(terminal, outer_edge, spans[-1][0]), *reversed(path)]
    lane_owners = {_ref(row["edge"]): {_ref(lane["entity"]) for lane in row["lanes"]} for row in access}
    if water:
        if ports.get("facilityBinding") != "OWNED_WATERWAY_NODE":
            return ["HUB_NATIVE_WATER_PORT_LINK_UNVERIFIED"]
        existing = _water_site(hub.get("waterway"), planned, anchor)
        if existing is None or _ref(outer[0]["externalOriginal"]) != existing:
            return ["HUB_NATIVE_WATER_SITE_UNVERIFIED"]
        same_port = [row for row in port_rows if _ref(row.get("node")) == head]
        if len(same_port) != 1 or sum(_matching_link(link, head, {spans[0][0], _ref(same_port[0]["internalEdge"]["edge"])})
                                       for link in links) != 1:
            return ["HUB_NATIVE_WATER_PORT_LINK_UNVERIFIED"]
        port_edge = same_port[0]["internalEdge"]
        port_ref = _ref(port_edge["edge"])
        path.append((head, spans[0][0], port_ref))
        lane_owners[port_ref] = {_ref(lane["entity"]) for lane in port_edge["lanes"]}
    else:
        road = local._dict(ports.get("buildingRoad"))
        if (_ref(road.get("edge")) != spans[0][0] or not _number(road.get("curvePosition"), 0, 1)
                or road.get("source") != "Game.Buildings.Building.m_RoadEdge"
                or ports.get("facilityBinding") != "BUILDING_ROAD_EDGE"
                or ports.get("trackRoadClearance") != RAIL_SEPARATED or ports.get("trackRoadConflict") is not None):
            return ["HUB_NATIVE_AIRPORT_ROAD_OR_TRACK_UNVERIFIED"]
    return [] if _continuous_lanes(ports.get("lanePath"), path, lane_owners) else ["HUB_NATIVE_CONTINUOUS_LANES_UNVERIFIED"]


def inspect(mode: str, plan_path: Path, draft_path: Path | None, request: Any, token: str, report: dict, *,
            lock_path: Path | None = None, summary_path: Path | None = None, transport: Any = None) -> None:
    """只用现持工单锁；不改变锁、时速、工单、方案或批准。"""
    lock_path = lock_path or bridge_guard.DEFAULT_LOCK_PATH
    summary_path = summary_path or work_order_lock.DEFAULT_AUDIT_SUMMARY
    evidence, body = prepare(mode, plan_path, draft_path, request)
    report.update(evidence, request=body)
    identity = evidence["identity"]
    city, economy_mode = _binding(identity, token, lock_path, summary_path)
    report["economy_mode"] = economy_mode

    def call(method: str, path: str, *, payload: dict | None = None, timeout: int = 12) -> tuple[int, Any]:
        extra = {"hub_joint_preview": True, "hub_joint_identity": identity} if method == "POST" else {}
        result = bridge_guard.guarded_request(method, path, role=bridge_guard.WRITER_ROLE, lock_token=token,
                                              lock_path=lock_path, body=payload, timeout=timeout, transport=transport,
                                              return_http_error=True, **extra)
        value = result.get("body")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        return result["status"], value

    def read(path: str, **params: Any) -> dict:
        query = f"?{urlencode(params)}" if params else ""
        status, value = call("GET", path + query)
        _check(status == 200 and isinstance(value, dict), "HUB_PREVIEW_BRIDGE_READ", f"{path} 无可用读回，HTTP {status}")
        return value

    ping = read("/ping")
    caps = ping.get("capabilities")
    version = ping.get("version")
    cleanup_window = version == sim_hold.CLEANUP_WINDOW_VERSION
    scoped_definitions = version in definition_evidence.BRIDGE_VERSIONS
    report["handshake"] = {"version": ping.get("version"), "capability": CAPABILITY,
                           "advertised": isinstance(caps, list) and CAPABILITY in caps}
    _check(version in sim_hold.NATIVE_PAUSE_VERSIONS and report["handshake"]["advertised"]
           and (not cleanup_window or sim_hold.CLEANUP_WINDOW_CAPABILITY in caps)
           and (not scoped_definitions or definition_evidence.supports_definitions(ping)),
           "HUB_PREVIEW_BRIDGE_CAPABILITY", "现用桥未明确声明本版原生枢纽联合预演")
    expected = body["expected"]
    before = report["before"] = _scene(read("/state"), expected, city, economy_mode)
    report["stop_lines_before"] = {}
    _stops(read, before, report["stop_lines_before"], version)
    sample = {"sample": "cleanup"} if cleanup_window or scoped_definitions else {}
    report["tools_before"] = read("/build/tools/status", **sample)
    baseline = None
    if scoped_definitions:
        _check(report["tools_before"].get("hubPreviewCleanupNeedsReload") is not True, "HUB_PREVIEW_CLEANUP_RELOAD_REQUIRED",
               "原生桥记录清场需要重新载入，由施工总控另行处理")
        baseline = definition_evidence.tool_baseline(report["tools_before"], state=expected, handshake=ping)
        report["definition_baseline"] = baseline
        _check(baseline is not None, "HUB_PREVIEW_TOOLS_BUSY", "没有与预演暂停帧绑定的原生定义基线或工具尚未清场")
    elif cleanup_window and report["tools_before"].get("hubPreviewCleanupNeedsReload") is not True:
        _check(sim_hold.preview_can_wait_for_cleanup(report["tools_before"], expected),
               "HUB_PREVIEW_TOOLS_BUSY", "原生后置清理窗未证实，同帧零残留前桥不会生成")
    else:
        _check_idle(report["tools_before"], before=True)
    ready = _scene(read("/state"), expected, city, economy_mode)
    _check(ready["identity"] == before["identity"], "HUB_PREVIEW_SCENE_CHANGED", "预演发送前原生载入身份发生变化")
    route = bridge_guard.HUB_JOINT_PREVIEW
    report["preview_request_attempted"] = True
    errors = []
    try:
        status, reply = call("POST", route, payload=body, timeout=45)
    except bridge_guard.BridgeGuardError as exc:
        report["native"] = {"code": exc.code, "detail": str(exc), "result_received": False}
        errors.append("HUB_NATIVE_OUTCOME_UNKNOWN")
    else:
        report["native"] = {"http_status": status, "body": reply, "result_received": True}
        errors.extend(inspect_native(status, reply, body, definition_baseline=baseline))
    report["native_validation_errors"] = errors

    # 即使 HTTP 异常或证明不全，正常清场后也需要读回，且任一阳性立即停止取证。
    after = report["after"] = _scene(read("/state"), expected, city, economy_mode)
    _check(after["identity"] == before["identity"], "HUB_PREVIEW_SCENE_CHANGED", "清场读回的原生载入身份发生变化")
    report["stop_lines_after"] = {}
    _stops(read, after, report["stop_lines_after"], version)
    report["tools_after"] = read("/build/tools/status", **sample)
    if scoped_definitions:
        _check(report["tools_after"].get("hubPreviewCleanupNeedsReload") is not True, "HUB_PREVIEW_CLEANUP_RELOAD_REQUIRED",
               "原生桥记录清场需要重新载入，由施工总控另行处理")
        after_baseline = definition_evidence.tool_baseline(report["tools_after"], state=expected, handshake=ping)
        report["definition_after"] = after_baseline
        _check(definition_evidence.same_baseline(baseline, after_baseline)
               and definition_evidence.newer_sample(report["tools_before"], report["tools_after"]),
               "HUB_PREVIEW_CLEANUP_UNVERIFIED", "预演后缺新鲜同帧定义基线，或基线／清场状态已变")
    else:
        _check_idle(report["tools_after"], before=False)
    if cleanup_window:
        _check(sim_hold.cleanup_sample_matches(report["tools_after"], expected),
               "HUB_PREVIEW_CLEANUP_UNVERIFIED", "原生后置清理窗与预演现场不一致")
    final = _scene(read("/state"), expected, city, economy_mode)
    _check(final["identity"] == before["identity"], "HUB_PREVIEW_SCENE_CHANGED", "末次读回时原生载入身份发生变化")
    _check(not errors, "HUB_PREVIEW_NATIVE_UNVERIFIED", "联合预演的原生证据未通过，请查看同一回执内的校验原因")
    report["status"] = "PROBE_OBSERVED" if mode == "probe" else "JOINT_PREVIEW_OBSERVED"
    report["observed_scope"] = PROOF_SCOPE[mode]
    joint = report["native"]["body"]["hubJoint"]
    if body["kind"] == "seaway":
        report["navigation_status"] = SEA_NAVIGATION
        report["cargo_ship_stop_status"] = joint["temporaryPorts"]["cargoShipStop"]["status"]
    else:
        report["airport_road_binding_status"] = joint["airportRoadBindingStatus"]
        report["airport_existing_road_probe_verified"] = joint["airportExistingRoadProbeVerified"]
        if mode == "probe" and joint["airportExistingRoadProbeVerified"]:
            report["status"] = "AIRPORT_EXISTING_ROAD_PROBE_OBSERVED"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("probe", "joint"):
        command = sub.add_parser(mode, help="读取设施原生临时端口" if mode == "probe" else "同场核设施和连续接入链")
        command.add_argument("--plan", required=True, type=Path)
        command.add_argument("--draft", type=Path)
        command.add_argument("--request", required=True, type=Path,
                             help="JSON 含 identity、expected、facility_id、kind，joint 另含由设施至现有节点的 segments 和 anchor")
        command.add_argument("--lock-token", required=True)
        command.add_argument("--out", required=True, type=Path, help="新的诊断 JSON 路径；不得覆盖现有记录")
    args = parser.parse_args(argv)
    report: dict[str, Any] = {"kind": "hub-joint-preview-diagnostic", "status": "DENY", "construction_release": False,
                              "preview_request_attempted": False}
    lock = bridge_guard.DEFAULT_LOCK_PATH
    protected = (args.plan, args.draft, args.request, lock, work_order_lock.DEFAULT_AUDIT_SUMMARY,
                 work_order_lock.ledger_path(lock), lock.parent / "save-profile.json")
    try:
        if any(args.out.resolve() == Path(path).resolve() for path in protected if path is not None):
            raise OSError("诊断路径与预演输入或存档身份文件相同")
        # 必须能保留这一份预演证据才发请求；独占创建也防止覆盖批准或先前回执。
        with args.out.open("x", encoding="utf-8") as output:
            try:
                inspect(args.mode, args.plan, args.draft, load_json(str(args.request)), args.lock_token, report)
            except (ValueError, OSError, KeyError, TypeError, AttributeError, bridge_guard.BridgeGuardError,
                    plan_preview.Stop, work_order_lock.LockError) as exc:
                report.update(code=getattr(exc, "code", "HUB_PREVIEW_INPUT_OR_READ"), detail=str(exc))
            json.dump(report, output, ensure_ascii=False, separators=(",", ":"))
            output.write("\n")
    except OSError as exc:
        parser.exit(1, f"HUB_PREVIEW_OUTPUT: {exc}\n")
    return int(report["status"] == "DENY")


if __name__ == "__main__":
    raise SystemExit(main())
