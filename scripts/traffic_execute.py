"""Payloads and native evidence for approved Traffic and TLE work-order steps."""
from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

CONTROLS = ("lanes", "signals")
KIND = "traffic_control"
MEMBER_OFFSET = "greenWaveMemberOffset"
ISOLATED_PROFILE = "isolated_traffic_v1"
SAME_ROOT_ISOLATION = "same_root_three_saves_v1"
CITY_PROFILE = "city_traffic_v1"
# 条目和工步 expect 里的身份标记，只能写一个；都不写的是旧规则（只有组成员偏移能写进去）。
PROFILE_MARKS = {"isolated_test": ISOLATED_PROFILE, "live_city": CITY_PROFILE}
WRONG_BRIDGE = "现在装的桥不能写交通设置，要换成主城交通桥并重启游戏"
# 桥在结果未定后回的 409，和“正在写入”不同：等多久都不会放开，要重新载入城市。
_LOCKED = "traffic writes are locked for this load"
_BUSY = "a native traffic operation owns the bridge write slot"
TLE_BOOTSTRAP = "initializePermittedTurns"
ISOLATED_SIGNAL_OPERATIONS = ("protectedTurn", "exclusivePedestrian", TLE_BOOTSTRAP)
_ENTITY = re.compile(r"[1-9][0-9]{0,9}:[1-9][0-9]{0,9}")
PRIORITY_VALUES = {"default": "Default", "right_of_way": "RightOfWay", "yield": "Yield", "stop": "Stop"}
ROAD_PATH = 2
BICYCLE_PATH = 16384
PATH_MASKS = (ROAD_PATH, BICYCLE_PATH, ROAD_PATH | BICYCLE_PATH)
TURNS = ("left", "right", "straight", "uturn")
_NATIVE_GUID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def same_native_guid(left: Any, right: Any) -> bool:
    """Compare nonempty native GUIDs in either N or D form."""
    if not all(isinstance(value, str) and _NATIVE_GUID.fullmatch(value) for value in (left, right)):
        return False
    first, second = UUID(left), UUID(right)
    return first.int != 0 and first == second


def entity(value: Any) -> bool:
    return isinstance(value, str) and _ENTITY.fullmatch(value) is not None and all(
        int(part) <= 2**31 - 1 for part in value.split(":")
    )


def _entity_key(value: Any) -> str | None:
    if isinstance(value, dict) and all(type(value.get(key)) is int for key in ("index", "version")):
        value = f"{value['index']}:{value['version']}"
    return value if entity(value) else None


def _json(value: Any) -> str:
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _equal(left: Any, right: Any) -> bool:
    try:
        return _json(left) == _json(right)
    except (TypeError, ValueError, RecursionError):
        return False


def changes(value: Any) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    try:
        _json(value)
    except (ValueError, TypeError, RecursionError):
        return False
    return True


def write_profile(entry: dict[str, Any]) -> str | None:
    """这一条要写到哪种构建的桥上。没写标记、两个都写、写成别的值，都是 None。"""
    marks = {key: entry[key] for key in PROFILE_MARKS if entry.get(key) is not None}
    return PROFILE_MARKS[next(iter(marks))] if len(marks) == 1 and next(iter(marks.values())) is True else None


def profile_matches(entry: dict[str, Any], runtime_profile: Any, isolation_mode: Any) -> bool:
    """现场的桥是不是这一条要的那种。没写标记的条目不看身份。"""
    wanted = write_profile(entry)
    if wanted is None:
        return all(entry.get(key) is None for key in PROFILE_MARKS)
    return runtime_profile == wanted and isolation_mode in ((None, SAME_ROOT_ISOLATION) if wanted == ISOLATED_PROFILE else (None,))


def foreign_profile(entry: dict[str, Any], runtime_profile: Any) -> bool:
    """测试档的条目对着主城构建，或主城的条目对着测试档构建。"""
    wanted = write_profile(entry)
    return wanted is not None and runtime_profile not in (None, wanted)


def full_scope(runtime_profile: Any, isolation_mode: Any) -> bool:
    """灯口初始化和已批准的不安全掉头移除，只在同根测试档和主城构建放行。"""
    return isolation_mode == SAME_ROOT_ISOLATION or runtime_profile == CITY_PROFILE and isolation_mode is None


def writes_locked(body: Any) -> bool:
    return isinstance(body, dict) and _LOCKED in str(body.get("error"))


def write_in_progress(body: Any) -> bool:
    """桥正在写另一次交通设置，这次请求没有被处理。主城构建里和已锁是两句话。"""
    return isinstance(body, dict) and _BUSY in str(body.get("error"))


def _approved_unsafe_removal(control: dict[str, Any]) -> bool:
    proof = control.get("approvedUnsafeRemoval")
    if (control.get("turn") != "right" or not isinstance(proof, dict)
            or proof.keys() != {"node", "sourceLane", "keep", "left", "unsafeUturn"}
            or not entity(proof["node"]) or not entity(proof["sourceLane"])):
        return False
    exits = [proof[key] for key in ("keep", "left", "unsafeUturn")]
    for row in exits:
        if (not isinstance(row, dict) or row.keys() != {"edge", "lane", "laneEntity", "path"}
                or not entity(row["edge"]) or not entity(row["laneEntity"])
                or type(row["lane"]) is not int or not 0 <= row["lane"] <= 255):
            return False
        if (not isinstance(row["path"], list) or not 2 <= len(row["path"]) <= 33
                or not all(isinstance(point, list) and len(point) == 2
                           and all(type(number) in (float, int) and abs(number) <= 1_000_000
                                   and math.isfinite(number) for number in point)
                           for point in row["path"])):
            return False
    keep, left, uturn = exits
    return (len({keep["edge"], left["edge"], uturn["edge"]}) == 3
            and len({proof["sourceLane"], *(row["laneEntity"] for row in exits)}) == 4
            and uturn["edge"] == control.get("fromEdge") and uturn["lane"] != control.get("fromLane"))


def isolated_change(kind: str, value: Any) -> bool:
    """Validate the adapter request forms allowed for an isolated test save or the live city."""
    if not changes(value):
        return False
    if kind == "signals":
        if value.get("operation") == TLE_BOOTSTRAP:
            return value.keys() == {"operation"}
        return (value.keys() == {"operation", "enabled"} and value["operation"] in ISOLATED_SIGNAL_OPERATIONS
                and type(value["enabled"]) is bool)
    if kind != "lanes":
        return False

    def endpoint(edge: str, lane: str) -> bool:
        return entity(value.get(edge)) and type(index := value.get(lane)) is int and 0 <= index <= 255

    operation = value.get("kind")
    if operation == "priority":
        return (value.keys() == {"kind", "edge", "lane", "priority"} and endpoint("edge", "lane")
                and value["priority"] in ("default", "right_of_way", "yield", "stop"))
    if operation == "rows":
        targets = _rows(value.get("targets"))
        return (value.keys() == {"kind", "edge", "lane", "targets"} and endpoint("edge", "lane") and bool(targets)
                and all(row.keys() == {"edge", "lane", "methods", "unsafe"} and entity(row["edge"])
                        and type(row["lane"]) is int and 0 <= row["lane"] <= 255
                        and type(row["methods"]) is int and row["methods"] in PATH_MASKS and type(row["unsafe"]) is bool
                        for row in targets)
                and len({(row["edge"], row["lane"]) for row in targets}) == len(targets)
                and any(row["methods"] & ROAD_PATH and not row["unsafe"] for row in targets))
    if not endpoint("fromEdge", "fromLane"):
        return False
    if operation == "connection":
        return (value.keys() == {"kind", "fromEdge", "fromLane", "toEdge", "toLane", "enabled"}
                and endpoint("toEdge", "toLane") and type(value["enabled"]) is bool)
    if operation == "turn":
        fields = {"kind", "fromEdge", "fromLane", "turn"}
        if value.keys() == fields | {"approvedUnsafeRemoval"}:
            return _approved_unsafe_removal(value)
        return value.keys() == fields and value["turn"] in TURNS
    return False


def isolated_save_required(step: dict[str, Any]) -> bool:
    """主城的交通步骤用普通写锁和普通基准档，不算在内。"""
    if write_profile(step.get("expect") or {}) == CITY_PROFILE:
        return False
    route = step.get("route")
    if route == "/build/traffic/lanes":
        return True
    if route != "/build/traffic/signals":
        return False
    return any(isinstance(control, dict) and control.get("operation") in ISOLATED_SIGNAL_OPERATIONS
               for control in ((step.get("params") or {}).get("changes"), (step.get("expect") or {}).get("changes")))


def _rows(value: Any) -> list[dict[str, Any]] | None:
    return value if isinstance(value, list) and all(isinstance(row, dict) for row in value) else None


def signal_proposal(body: Any, node: str, offset_steps: int) -> dict[str, Any] | None:
    """Project the one supported TLE edit from a complete observation of an existing group."""
    if (not entity(node) or type(offset_steps) is not int or not 0 <= offset_steps <= 2**31 - 1
            or not isinstance(body, dict) or body.get("kind") != "signals" or body.get("status") != "OK"
            or body.get("node") != node):
        return None
    data = body.get("data")
    group = data.get("coordination") if isinstance(data, dict) else None
    fields = {"group", "cycle", "autoCycle", "state", "direction", "targetSpeedKmh", "reference", "route", "members"}
    if not changes(group) or not fields <= group.keys() or _entity_key(group.get("group")) is None:
        return None
    cycle = group.get("cycle")
    if (not isinstance(cycle, (int, float)) or isinstance(cycle, bool) or not math.isfinite(cycle)
            or not 0 <= offset_steps < max(1, round(cycle))):
        return None
    members = _rows(group.get("members"))
    member_fields = {"node", "leader", "isLeader", "offsetSteps", "offsetLocked", "fit", "pinnedPhase",
                     "phaseCount", "localCycleSteps"}
    if not members or any(not member_fields <= member.keys() for member in members):
        return None
    ids = [_entity_key(member.get("node")) for member in members]
    if None in ids or len(set(ids)) != len(ids) or node not in ids:
        return None
    index = ids.index(node)
    if (members[index].get("isLeader") is not False
            or any(type(member.get("offsetSteps")) is not int or type(member.get("offsetLocked")) is not bool
                   for member in members)):
        return None
    proposed = copy.deepcopy(group)
    proposed["members"][index].update(offsetSteps=offset_steps, offsetLocked=True)
    return {"operation": MEMBER_OFFSET, "before": group, "proposed": proposed}


def valid_plan_control(item: dict[str, Any]) -> bool:
    control = item["changes"]
    recorded, source = item.get("configuration_diff"), item.get("configuration_source")
    if "approvedUnsafeRemoval" in control and (
            write_profile(item) is None or item["kind"] != "lanes"
            or not _approved_unsafe_removal(control) or control["approvedUnsafeRemoval"]["node"] != item["node"]):
        return False
    if any(item.get(key) is not None for key in PROFILE_MARKS):
        if write_profile(item) is None or not isolated_change(item["kind"], control) or not valid_source(source):
            return False
        if write_profile(item) == CITY_PROFILE and not (
                valid_lane_evidence(item.get("lane_evidence"), control) if item["kind"] == "lanes" else item.get("lane_evidence") is None):
            return False
        if item["kind"] == "lanes":
            return recorded is None
        return (isinstance(recorded, dict) and valid_signal_test_difference(recorded, item["node"], control)
                and recorded["before"] != recorded["proposed"])
    if control.get("operation") == TLE_BOOTSTRAP:
        return False
    if item["kind"] != "signals" or control.get("operation") != MEMBER_OFFSET:
        return recorded is None and source is None
    if (set(control) != {"operation", "offsetSteps"} or not isinstance(recorded, dict)
            or not valid_source(source)):

        return False
    projected = signal_proposal({"kind": "signals", "status": "OK", "node": item["node"],
                                 "data": {"coordination": recorded.get("before")}}, item["node"], control["offsetSteps"])
    return projected is not None and changes(recorded) and _equal(recorded, projected)


def valid_source(source: Any) -> bool:
    return (isinstance(source, dict) and source.keys() == {"scene", "sessionGuid", "loadGeneration", "frame"}
            and all(isinstance(source[key], str) and source[key].strip() for key in ("scene", "sessionGuid"))
            and all(type(source[key]) is int and source[key] >= 0 for key in ("loadGeneration", "frame")))


def same_source(source: Any, native: tuple[Any, ...] | None, scene: Any, *, frames: bool = True) -> bool:
    """frames 为假时只核是不是同一次载入：主城编单时，读数可以比快照晚。"""
    return (valid_source(source) and native is not None and source["scene"] == scene
            and source["sessionGuid"] == native[0] and source["loadGeneration"] == native[-3]
            and (not frames or source["frame"] <= native[-1]))


def plan_step(item: dict[str, Any]) -> dict[str, Any]:
    control = item["kind"]
    params = {key: item[key] for key in ("node", "changes")}
    kept = ("configuration_diff", "configuration_source", *PROFILE_MARKS, *(("lane_evidence",) if write_profile(item) == CITY_PROFILE else ()))
    return {
        "op_id": item["id"], "source": item["id"], "route": f"/build/traffic/{control}",
        "params": params, "expect": {"kind": KIND, "control": control, **params,
                                  **{key: item[key] for key in kept if item.get(key) is not None}},
    }


def same_control(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return all(left.get(key) == right.get(key) for key in ("kind", "control", "node"))


def read_path(expect: dict[str, Any]) -> str:
    return f"/next/traffic/{expect['control']}"


def preview_path(expect: dict[str, Any]) -> str:
    return f"/build/preview/traffic/{expect['control']}"


def undo_path(expect: dict[str, Any]) -> str:
    return f"/build/traffic/{expect['control']}/undo"


REFRESH_PATH = "/build/traffic/lanes/refresh"
# 桥回这些状态时设置没有写进去（写入阶段）。
NOT_WRITTEN = frozenset({
    "REFUSED", "PREVIEW_STALE_OR_MISSING", "APPLY_REQUIRES_PAUSE", "ISOLATED_TRAFFIC_PROFILE_REQUIRED",
    "TRAFFIC_SAME_ROOT_SCOPE_REQUIRED", "TARGET_UNOBSERVABLE", "READBACK_UNVERIFIED", "API_UNSUPPORTED", "SCENE_CHANGED",
    "TARGET_NOT_FOUND", "MOD_UNAVAILABLE", "REQUEST_ABANDONED", "INVALID_CHANGES"})


def undoable(expect: dict[str, Any]) -> bool:
    """Member offsets keep the older one-way contract. Every marked control can be undone."""
    return expect["control"] == "lanes" or expect["changes"].get("operation") in ISOLATED_SIGNAL_OPERATIONS


@dataclass(frozen=True)
class Scene:
    token: str
    frame: int
    load_generation: int
    session_guid: str
    runtime_profile: str | None = None
    isolation_mode: str | None = None

    def matches(self, body: Any, expect: dict[str, Any]) -> bool:
        return (isinstance(body, dict) and type(body.get("schema")) is int and body["schema"] == 1
                and body.get("kind") == expect["control"] and body.get("node") == expect["node"]
                and body.get("scene") == self.token and body.get("sessionGuid") == self.session_guid
                and body.get("runtimeProfile") == self.runtime_profile and body.get("isolationMode") == self.isolation_mode
                and type(body.get("frame")) is int and body["frame"] == self.frame
                and type(body.get("loadGeneration")) is int and body["loadGeneration"] == self.load_generation)


def observed_scene(status: int, body: Any, expect: dict[str, Any], native: tuple[Any, ...] | None) -> Scene | None:
    if status != 200 or not isinstance(body, dict) or body.get("status") != "OK" or native is None:
        return None
    token = body.get("scene")
    if not isinstance(token, str) or not token.strip():
        return None
    profile = body.get("runtimeProfile")
    mode = body.get("isolationMode")
    scene = Scene(token, native[-1], native[-3], native[0], profile if isinstance(profile, str) else None,
                  mode if isinstance(mode, str) else None)
    return scene if scene.matches(body, expect) else None


def same_lane_curve(approved: Any, observed: Any) -> bool:
    """Use the already returned native path, with a quarter-metre readout tolerance."""
    def usable(path):
        return (isinstance(path, list) and 2 <= len(path) <= 33
                and all(isinstance(point, list) and len(point) == 2
                        and all(type(number) in (int, float) and abs(number) <= 1_000_000
                                and math.isfinite(number) for number in point) for point in path))
    return (usable(approved) and usable(observed) and len(approved) == len(observed)
            and all(math.dist(first, second) <= 0.25 for first, second in zip(approved, observed)))


Endpoint = tuple[str, int]


@dataclass(frozen=True)
class LaneReading:
    """One junction, keyed by road and lane only. Entity numbers of lanes, curves and holders do not matter."""
    lanes: dict[Endpoint, dict[str, Any]]
    moves: dict[tuple[Endpoint, Endpoint], dict[str, Any]]
    saved: dict[Endpoint, dict[Endpoint, tuple[int, bool]]]
    priorities: dict[str, dict[tuple[int, bool], str]]

    def exits(self, source: Endpoint) -> dict[Endpoint, dict[str, Any]]:
        return {end: move for (start, end), move in self.moves.items() if start == source and not move["forbidden"]}


class _Unreadable(ValueError):
    pass


def _need(condition: Any, reason: str) -> None:
    if not condition:
        raise _Unreadable(reason)


def _endpoint(row: Any, edge: str = "edge", lane: str = "lane") -> Endpoint:
    _need(isinstance(row, dict) and type(row.get(lane)) is int and 0 <= row[lane] <= 255, "lane number unreadable")
    ref = _entity_key(row.get(edge))
    _need(ref is not None, "road reference unreadable")
    return ref, row[lane]


def _target_rows(rows: Any) -> dict[Endpoint, tuple[int, bool]]:
    """Saved rows of one source lane. Traffic may split one exit into rows with disjoint path modes."""
    rows = _rows(rows)
    _need(rows is not None, "saved targets unreadable")
    out: dict[Endpoint, tuple[int, bool]] = {}
    for row in rows:
        end, mask, unsafe = _endpoint(row), row.get("pathMethodMask"), row.get("unsafeConnection")
        _need(type(mask) is int and mask in PATH_MASKS and type(unsafe) is bool, "saved target mode or safety unreadable")
        if end in out:
            _need(not out[end][0] & mask and out[end][1] is unsafe, "ambiguous saved target")
            mask |= out[end][0]
        out[end] = mask, unsafe
    return out


def _priority_rows(rows: Any) -> dict[tuple[int, bool], str]:
    rows = _rows(rows)
    _need(rows is not None, "saved priorities unreadable")
    out = {}
    for row in rows:
        key = row.get("lane"), row.get("isEnd")
        _need(type(key[0]) is int and type(key[1]) is bool and row.get("priority") in PRIORITY_VALUES.values()
              and key not in out, "saved priority unreadable")
        out[key] = row["priority"]
    return out


def lane_reading(data: Any) -> LaneReading:
    _need(isinstance(data, dict) and data.get("scope") == "road_car_lanes", "junction lane scope unreadable")
    _need(data.get("roadConnectionsComplete", True) is True,
          f"native road connections unresolved: {data.get('unresolvedRoadConnections')}")
    lanes, moves, saved, priorities = {}, {}, {}, {}
    tables = [_rows(data.get(key)) for key in ("lanes", "connections", "trafficSavedConnections", "trafficSavedPriorities")]
    _need(all(rows is not None for rows in tables), "junction lane inventory unreadable")
    for row in tables[0]:
        end = _endpoint(row)
        fields = {key: row.get(key) for key in ("incoming", "outgoing", "use", "pathMethodMask", "nativePriority")}
        _need(end not in lanes and type(fields["incoming"]) is bool and type(fields["outgoing"]) is bool
              and type(fields["pathMethodMask"]) is int and fields["pathMethodMask"] in PATH_MASKS
              and isinstance(fields["nativePriority"], str), "lane inventory ambiguous or incomplete")
        lanes[end] = fields
    for row in tables[1]:
        key = _endpoint(row.get("from")), _endpoint(row.get("to"))
        fields = {name: row.get(name) for name in ("pathMethodMask", "turn", "unsafeConnection", "forbidden",
                                                   "nativePriority", "hasTrafficSignal")}
        mask = fields["pathMethodMask"]
        _need(type(mask) is int and mask in PATH_MASKS and fields["turn"] in TURNS and isinstance(fields["nativePriority"], str)
              and all(type(fields[name]) is bool for name in ("unsafeConnection", "forbidden", "hasTrafficSignal")),
              "native movement incomplete")
        if key in moves:
            other = moves[key]
            _need(not other["pathMethodMask"] & mask
                  and all(other[name] == fields[name] for name in fields if name != "pathMethodMask"), "ambiguous native movement")
            fields["pathMethodMask"] = mask | other["pathMethodMask"]
        moves[key] = fields
    for row in tables[2]:
        source = _endpoint(row, "fromEdge", "fromLane")
        _need(source not in saved, "duplicate saved source lane")
        saved[source] = _target_rows(row.get("targets"))
    by_road: dict[str, list[dict[str, Any]]] = {}
    for row in tables[3]:
        by_road.setdefault(_endpoint(row)[0], []).append(row)
    priorities = {edge: _priority_rows(rows) for edge, rows in by_road.items()}
    return LaneReading(lanes, moves, saved, priorities)


def _reading(data: Any) -> LaneReading | None:
    try:
        return lane_reading(data)
    except _Unreadable:
        return None


def lane_source(control: dict[str, Any]) -> Endpoint:
    return ((control["edge"], control["lane"]) if control["kind"] in ("priority", "rows")
            else (control["fromEdge"], control["fromLane"]))


def _name(point: Endpoint) -> str:
    return f"{point[0]}#{point[1]}"


# 车道凭据：同一次载入里换路型、加宽或升级不改路段编号，同一个车道序号却会指向另一条车道。条目带上起草时的断面和去向位置，
# 发送前和现场比。只收改去向、改优先权都不会变的字段；nativePriority、pathMethods 和连接的 laneEntity 会随写入变，不收。
_SECTION = ("lane", "incoming", "outgoing", "use", "lateralOrder")
LANE_SHIFT_M = 0.5


def _wanted_exits(control: dict[str, Any]) -> list[Endpoint]:
    if control["kind"] == "connection":
        return [(control["toEdge"], control["toLane"])]
    return [(row["edge"], row["lane"]) for row in control["targets"]] if control["kind"] == "rows" else []


def _point(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(
        type(number) in (int, float) and math.isfinite(number) for number in value)


def _lane_layout(data: Any, source: Endpoint) -> tuple[dict[str, list[list[Any]]], dict[Endpoint, tuple[Any, Any] | None]]:
    """每条道路在这个路口的断面，和来源车道每个去向的起终点（读不出位置的是 None）。"""
    data = data if isinstance(data, dict) else {}
    lanes, connections = _rows(data.get("lanes")), _rows(data.get("connections"))
    _need(lanes is not None and connections is not None, "junction lane inventory unreadable")
    roads, moves = {}, {}
    for row in lanes:
        roads.setdefault(_endpoint(row)[0], []).append([row.get(key) for key in _SECTION])
    for row in connections:
        if _endpoint(row.get("from")) != source:
            continue
        path = row.get("path")
        placed = isinstance(path, list) and len(path) >= 2 and _point(path[0]) and _point(path[-1])
        moves[_endpoint(row.get("to"))] = (path[0], path[-1]) if placed else None
    return {edge: sorted(rows, key=lambda row: row[0]) for edge, rows in roads.items()}, moves


def _lane_legs(data: Any) -> list[str]:
    """接在这个路口上的全部道路。桥的 approaches 按路口的相连道路逐条列，没有机动车道的也在；lanes 只列读得到车道的。"""
    rows = _rows(data.get("approaches")) if isinstance(data, dict) else None
    _need(bool(rows) and all(entity(row.get("edge")) for row in rows), "junction road inventory unreadable")
    return sorted({row["edge"] for row in (*rows, *_rows(data.get("lanes")))})


def valid_lane_evidence(value: Any, control: dict[str, Any]) -> bool:
    if not isinstance(value, dict) or value.keys() != {"legs", "roads", "moves"} or not isinstance(value["roads"], dict):
        return False
    legs = value["legs"]
    if not isinstance(legs, list) or not all(map(entity, legs)) or len(set(legs)) != len(legs) or not value["roads"].keys() <= set(legs):
        return False
    moves, found = _rows(value["moves"]), {}
    if moves is None or not all(row.keys() == {"edge", "lane", "start", "end"} and _point(row["start"]) and _point(row["end"])
                                for row in moves):
        return False
    for edge, rows in value["roads"].items():
        if not entity(edge) or not isinstance(rows, list):
            return False
        for row in rows:
            if not (isinstance(row, list) and len(row) == len(_SECTION) and type(row[0]) is int and 0 <= row[0] <= 255
                    and type(row[1]) is bool and type(row[2]) is bool and (row[3] is None or isinstance(row[3], str))
                    and (row[4] is None or type(row[4]) is int) and (edge, row[0]) not in found):
                return False
            found[edge, row[0]] = row
    source, exits = lane_source(control), {*((row["edge"], row["lane"]) for row in moves), *_wanted_exits(control)}
    return (value["roads"].keys() == {source[0], *(edge for edge, _ in exits)} and source in found
            and found[source][1:3] == [True, False] and len({(row["edge"], row["lane"]) for row in moves}) == len(moves)
            and all(end in found and found[end][2] for end in exits)
            and (found[source][4] is not None or bool(moves))  # 横向次序和去向位置至少有一样能认出这条车道
            and all(found[end][4] is not None or any((row["edge"], row["lane"]) == end for row in moves) for end in _wanted_exits(control)))


def lane_evidence(data: Any, control: dict[str, Any]) -> dict[str, Any] | None:
    try:
        source = lane_source(control)
        roads, moves = _lane_layout(data, source)
        legs = _lane_legs(data)
        _need(None not in moves.values(), "movement position unreadable")
    except _Unreadable:
        return None
    edges = sorted({source[0], *(edge for edge, _ in (*moves, *_wanted_exits(control)))})
    value = {"legs": legs, "roads": {edge: roads.get(edge, []) for edge in edges},
             "moves": [{"edge": edge, "lane": lane, "start": start, "end": end}
                       for (edge, lane), (start, end) in sorted(moves.items())]}
    return value if valid_lane_evidence(value, control) else None


def lane_evidence_failures(data: Any, value: Any, control: dict[str, Any]) -> list[str]:
    """起草以后接在路口上的路多没多、少没少，这几条路还是不是原来的断面。前面的步骤去掉过去向不算不符。"""
    if not valid_lane_evidence(value, control):
        return ["没有起草时的车道凭据"]
    try:
        source = lane_source(control)
        roads, moves = _lane_layout(data, source)
        legs = _lane_legs(data)
    except _Unreadable as exc:
        return [f"车道读不出来：{exc}"]
    new, gone = (sorted(one - two) for one, two in ((set(legs), set(value["legs"])), (set(value["legs"]), set(legs))))
    failures = [f"接在这个路口上的路{said} {'、'.join(edges)}" for said, edges in (("多了", new), ("少了", gone)) if edges]
    failures += [f"道路 {edge} 的车道断面变了" for edge, rows in value["roads"].items() if not _equal(roads.get(edge), rows)]
    approved = {(row["edge"], row["lane"]): (row["start"], row["end"]) for row in value["moves"]}
    left = sorted(moves.keys() & approved.keys())
    failures += [f"去向 {_name(source)}→{_name(end)} {'挪了位置' if moves[end] else '读不出位置'}" for end in left
                 if moves[end] is None or any(math.dist(was, now) > LANE_SHIFT_M for was, now in zip(approved[end], moves[end]))]
    if not left and next(row for row in value["roads"][source[0]] if row[0] == source[1])[4] is None:
        failures.append(f"来源车道 {_name(source)} 没有横向次序，也没有原来的去向可比")
    return failures


def _request_failures(plan: dict[str, Any], control: dict[str, Any], source: Endpoint) -> list[str]:
    """Does the previewed final row set say what the approved request says?"""
    if _endpoint(plan.get("source")) != source:
        return ["预览的来源车道不是批准的那条"]
    if control["kind"] == "priority":
        before = _priority_rows(plan["savedBefore"]) if plan.get("savedBefore") is not None else {}
        after = _priority_rows(plan.get("savedAfter"))
        mine = [value for (lane, _), value in after.items() if lane == source[1]]
        others = [{key: value for key, value in rows.items() if key[0] != source[1]} for rows in (before, after)]
        wanted = [] if control["priority"] == "default" else [PRIORITY_VALUES[control["priority"]]]
        return [] if mine == wanted and others[0] == others[1] else ["预览的优先权保存行与批准的不一致"]
    after = _target_rows(plan.get("savedAfter"))
    if control["kind"] == "rows":
        wanted = {(row["edge"], row["lane"]): (row["methods"], row["unsafe"]) for row in control["targets"]}
        return [] if after == wanted else ["预览的保存行与直接给出的行不一致"]
    current = _target_rows(plan.get("effectiveBefore"))
    turns = {_endpoint(row): row.get("turn") for row in plan["effectiveBefore"]}
    if control["kind"] == "connection":
        target = control["toEdge"], control["toLane"]
        kept = {end: value for end, value in current.items() if end != target}
        rest = {end: value for end, value in after.items() if end != target}
        added = after.get(target)
        right = rest == kept and (added is not None and not added[1] if control["enabled"] else added is None)
        return [] if right else ["预览的保存行不是“原有去向只增减这一条”"]
    if "approvedUnsafeRemoval" in control:
        keep = _endpoint(control["approvedUnsafeRemoval"]["keep"])
        wanted = {end: value for end, value in current.items() if end == keep}
    else:
        wanted = {end: value for end, value in current.items() if turns[end] == control["turn"]}
    return [] if after and after == wanted else ["预览的保存行不是“只留所选转向”"]


def _priority_scope(reading: LaneReading, planned: dict[tuple[int, bool], str], edge: str, lane: int) -> bool:
    """A junction read lists only the road end at this junction, the preview lists both ends of the road."""
    seen = reading.priorities.get(edge, {})
    ends = {end for _, end in seen}
    expected = ({key: value for key, value in planned.items() if key[1] in ends} if ends
                else {key: value for key, value in planned.items() if key[0] == lane})
    return seen == expected


def lane_source_failures(reading: LaneReading, plan: dict[str, Any], control: dict[str, Any]) -> list[str]:
    """Saved and effective state of the approved source lane against the previewed final rows."""
    source = lane_source(control)
    failures = _request_failures(plan, control, source)
    lane = reading.lanes.get(source)
    if lane is None or not lane["incoming"] or lane["outgoing"]:
        return [*failures, f"来源车道 {_name(source)} 读不到"]
    exits = reading.exits(source)
    if control["kind"] == "priority":
        wanted = control["priority"]
        if not _priority_scope(reading, _priority_rows(plan.get("savedAfter")), *source):
            failures.append("保存的优先权不是目标值")
        if wanted != "default":
            if lane["nativePriority"] != wanted:
                failures.append(f"来源车道实际是 {lane['nativePriority']}")
            wrong = [f"{_name(end)} {move['nativePriority']}{'、有信号' if move['hasTrafficSignal'] else ''}"
                     for end, move in exits.items() if move["nativePriority"] != wanted or move["hasTrafficSignal"]]
            if wrong or not exits:
                failures.append("这些去向没有变成目标优先权：" + "，".join(wrong or ["没有去向"]))
        return failures
    after = _target_rows(plan.get("savedAfter"))
    if reading.saved.get(source) != after:
        failures.append("保存的去向不等于预览的写后集合")
    actual = {end: (move["pathMethodMask"], move["unsafeConnection"]) for end, move in exits.items()}
    if actual != after:
        extra, missing = (sorted(map(_name, group)) for group in (actual.keys() - after.keys(), after.keys() - actual.keys()))
        changed = sorted(_name(end) for end in actual.keys() & after.keys() if actual[end] != after[end])
        failures.append("实际去向不等于预览的写后集合：" + "；".join(
            f"{label} {'、'.join(names)}" for label, names in (("多出", extra), ("缺少", missing), ("通行方式或安全标志不同", changed)) if names))
    if control["kind"] == "turn" and (not exits or any(move["turn"] != control["turn"] for move in exits.values())):
        failures.append("剩下的去向不全是所选转向")
    return failures


def _changed(before: dict[Any, Any], after: dict[Any, Any]) -> list[Any]:
    return sorted((key for key in before.keys() | after.keys() if before.get(key) != after.get(key)), key=str)


def lane_other_failures(before: LaneReading, after: LaneReading, control: dict[str, Any]) -> list[str]:
    """Everything the request did not name must read exactly as it did right before the write."""
    source, priority = lane_source(control), control["kind"] == "priority"

    def lanes(reading):
        return {end: {**row, "nativePriority": None} if priority and end == source else row for end, row in reading.lanes.items()}

    def moves(reading):
        return {key: {**row, "nativePriority": None} if key[0] == source else row
                for key, row in reading.moves.items() if priority or key[0] != source}

    def priorities(reading):
        return {edge: rows for edge, rows in reading.priorities.items() if not priority or edge != source[0]}

    def saved(reading):
        return {start: rows for start, rows in reading.saved.items() if priority or start != source}

    failures = []
    if found := _changed(lanes(before), lanes(after)):
        failures.append("车道清单变了：" + "、".join(map(_name, found)))
    if found := _changed(moves(before), moves(after)):
        failures.append("不该动的去向变了：" + "、".join(f"{_name(start)}→{_name(end)}" for start, end in found))
    if found := _changed(saved(before), saved(after)):
        failures.append("其他来源车道的保存行变了：" + "、".join(map(_name, found)))
    if found := _changed(priorities(before), priorities(after)):
        failures.append("其他道路的优先权保存行变了：" + "、".join(found))
    return failures


def lane_verdict(before: Any, after: Any, preview: Any, control: dict[str, Any]) -> dict[str, Any]:
    """Judge one written lane control. before comes from the write reply, after from a separate read."""
    try:
        plan = preview.get("data") if isinstance(preview, dict) else None
        _need(isinstance(plan, dict), "preview plan missing")
        first, second = lane_reading(before), lane_reading(after)
        _need(_entity_key(before.get("node")) == _entity_key(after.get("node")), "readings are from different junctions")
        failures = [*lane_source_failures(second, plan, control), *lane_other_failures(first, second, control)]
    except _Unreadable as exc:
        failures = [f"读数含糊或不完整：{exc}"]
    return {"passed": not failures, "failures": failures}


def lane_restored(now: Any, before: Any, preview: Any, control: dict[str, Any]) -> bool:
    """Is the junction back? Without the pre-write reading only the saved rows of the approved lane can tell."""
    try:
        current = lane_reading(now)
        if isinstance(before, dict):
            return current == lane_reading(before)
        plan = preview.get("data") if isinstance(preview, dict) else None
        _need(isinstance(plan, dict) and "savedBefore" in plan, "saved baseline missing")
        source, rows = lane_source(control), plan["savedBefore"]
        if control["kind"] == "priority":
            planned = _priority_rows(rows) if rows is not None else {}
            return _priority_scope(current, planned, *source)
        return current.saved.get(source) == (None if rows is None else _target_rows(rows))
    except _Unreadable:
        return False


def _lane(data: dict[str, Any], control: dict[str, Any], preview: Any = None) -> str | None:
    """Is the requested lane state already there? With the issued preview its exact final rows decide."""
    reading = _reading(data)
    if reading is None:
        return None
    source = lane_source(control)
    lane = reading.lanes.get(source)
    if lane is None or not lane["incoming"] or lane["outgoing"] or not lane["pathMethodMask"] & ROAD_PATH:
        return None
    if isinstance(preview, dict) and isinstance(preview.get("data"), dict):
        try:
            return "missing" if lane_source_failures(reading, preview["data"], control) else "built"
        except _Unreadable:
            return None
    exits, saved = reading.exits(source), reading.saved.get(source)
    actual = {end: (move["pathMethodMask"], move["unsafeConnection"]) for end, move in exits.items()}
    if control["kind"] == "priority":
        wanted = control["priority"]
        stored = [value for (number, _), value in reading.priorities.get(source[0], {}).items() if number == source[1]]
        if stored != ([] if wanted == "default" else [PRIORITY_VALUES[wanted]]):
            return "missing"
        return "built" if wanted == "default" or lane["nativePriority"] == wanted and exits and all(
            move["nativePriority"] == wanted and not move["hasTrafficSignal"] for move in exits.values()) else "missing"
    if control["kind"] == "rows":
        wanted_rows = {(row["edge"], row["lane"]): (row["methods"], row["unsafe"]) for row in control["targets"]}
        if any(not (reading.lanes.get(end) or {}).get("outgoing") for end in wanted_rows):
            return None
        return "built" if saved == actual == wanted_rows else "missing"
    if control["kind"] == "connection":
        target = control["toEdge"], control["toLane"]
        if not (reading.lanes.get(target) or {}).get("outgoing"):
            return None
        if saved is None or saved != actual:
            return "missing"
        return "built" if (target in actual and not actual[target][1] if control["enabled"] else target not in actual) else "missing"
    if "approvedUnsafeRemoval" in control:
        proof = control["approvedUnsafeRemoval"]
        entities = {_endpoint(row): _entity_key(row.get("laneEntity")) for row in data["lanes"]}
        if entities[source] != proof["sourceLane"]:
            return None
        keep = _endpoint(proof["keep"])
        if saved != actual or actual.keys() != {keep}:
            return "missing"
        path, = (row.get("path") for row in data["connections"]
                 if _endpoint(row["from"]) == source and row["forbidden"] is False)
        return "built" if same_lane_curve(proof["keep"]["path"], path) else None
    return "built" if (exits and saved == actual and any(not move["unsafeConnection"] for move in exits.values())
                       and all(move["turn"] == control["turn"] for move in exits.values())) else "missing"


def lane_test_proposal(data: Any, control: dict[str, Any]) -> dict[str, Any] | None:
    """List the actual before-state and requested single lane override without predicting native effects."""
    if not isinstance(data, dict) or _lane(data, control) is None:
        return None
    edge, lane = source = lane_source(control)
    observed, = (row for row in data["lanes"] if _endpoint(row) == source)
    effective = [row for row in data["connections"] if _endpoint(row["from"]) == source]
    saved = [row for row in data["trafficSavedConnections"] if _endpoint(row, "fromEdge", "fromLane") == source]
    priority = [row for row in data["trafficSavedPriorities"] if _endpoint(row) == source]
    if control["kind"] == "turn" and not any(
            row["turn"] == control["turn"] and row["forbidden"] is False and row["unsafeConnection"] is False for row in effective):
        return None
    if "approvedUnsafeRemoval" in control:
        proof = control["approvedUnsafeRemoval"]
        if _entity_key(data.get("node")) != proof["node"] or not _approved_removal_matches_observation(effective, proof):
            return None
    return {"operation": control["kind"], "before": {"lane": observed, "effectiveConnections": effective,
                                                      "savedConnections": saved, "savedPriority": priority},
            "requested": control, "impact": {"edge": edge, "lane": lane}}


def _approved_removal_matches_observation(rows: list[dict[str, Any]], proof: dict[str, Any]) -> bool:
    observed = [row for row in rows if row["forbidden"] is False]
    if len(observed) != 3:
        return False
    for role, turn, unsafe in (("keep", "right", False), ("left", "left", False), ("unsafeUturn", "uturn", True)):
        desired = proof[role]
        matches = [row for row in observed if row["turn"] == turn and row["unsafeConnection"] is unsafe
                   and _entity_key(row["to"].get("edge")) == desired["edge"] and row["to"].get("lane") == desired["lane"]
                   and _entity_key(row.get("laneEntity")) == desired["laneEntity"]
                   and _equal(row.get("path"), desired["path"])]
        if len(matches) != 1:
            return False
    return True


def _phase_selection(value: Any) -> bool:
    return (isinstance(value, dict) and value.keys() == {"pattern", "patternFlags", "mode", "pedestrianMode"}
            and all(type(value[key]) is int and 0 <= value[key] <= 2**32 - 1 for key in ("patternFlags", "mode"))
            and all(isinstance(value[key], str) and value[key] for key in ("pattern", "pedestrianMode")))


def _phase_impact_edges(impact: Any, node: str | None = None) -> list[str]:
    if not isinstance(impact, dict) or not (target := _entity_key(impact.get("node"))) or node not in (None, target):
        return []
    edges, lanes = _rows(impact.get("edges")), impact.get("lanes")
    if not edges or not isinstance(lanes, list) or not lanes:
        return []
    lane_ids = list(map(_entity_key, lanes))
    if None in lane_ids or len(set(lane_ids)) != len(lane_ids):
        return []
    ids = []
    for row in edges:
        edge, start, end = (_entity_key(row.get(key)) for key in ("edge", "start", "end"))
        if not all((edge, start, end)) or start == end or target not in (start, end):
            return []
        ids.append(edge)
    return ids if len(set(ids)) == len(ids) else []


def _phase_coverage(movements: Any) -> set[tuple[str, str | None, str]] | None:
    rows = _rows(movements)
    if not rows:
        return None
    covered = set()
    for row in rows:
        lane, source, movement = _entity_key(row.get("lane")), row.get("sourceLane"), row.get("kind")
        from_lane = _entity_key(source)
        if (lane is None or "sourceLane" not in row
                or from_lane is None and source not in (None, {"index": 0, "version": 0})
                or not isinstance(movement, str) or not movement
                or type(row.get("yieldRespectsPriority")) is not int or not 0 <= row["yieldRespectsPriority"] <= 255):
            return None
        covered.add((lane, from_lane, movement))
    return covered if len({row[0] for row in covered}) == len(rows) else None


def exclusive_pedestrian_effect(plan: dict[str, Any]) -> bool:
    """Some phase lets every crosswalk go while no vehicle movement goes or yields."""
    free, crosswalks = (1 << plan["groupCount"]) - 1, 0
    for row in plan["movements"]:
        if row["kind"] == "Crosswalk":
            crosswalks += 1
            free &= row["goMask"]
        else:
            free &= ~(row["goMask"] | row["yieldMask"])
    return bool(crosswalks and free)


def _acceptable_pair(row: dict[str, Any], peer_kind: Any) -> bool:
    if row.get("sameSource") is True:
        return True
    prefix = "native" if peer_kind == "CentreTurn" else "geometry"
    return all(row.get(prefix + direction) in ("None", "Merge") for direction in ("Forward", "Reverse"))


def protected_left_failures(plan: dict[str, Any], concurrent: Any) -> list[str]:
    """Each left turn needs one phase where it goes, nothing yields and every other green is compatible."""
    items = {_entity_key(row["lane"]): row for row in plan["movements"]}
    turns = [lane for lane, row in items.items() if row["kind"] == "CentreTurn"]
    pairs: dict[frozenset, list[dict[str, Any]]] = {}
    for row in _rows(concurrent) or []:
        pairs.setdefault(frozenset((_entity_key(row.get("centreLane")), _entity_key(row.get("peerLane")))), []).append(row)

    def compatible(turn: str, lane: str, kind: Any) -> bool:
        evidence = pairs.get(frozenset((turn, lane)))  # 没有证据的同绿配对不算兼容
        return bool(evidence) and all(_acceptable_pair(row, kind) for row in evidence)

    if not turns:
        return ["没有左转车流"]
    if _rows(concurrent) is None:
        return ["没有同绿配对证据"]
    failures = []
    for turn in turns:
        reasons = []
        for phase in range(plan["groupCount"]):
            bit = 1 << phase
            if not items[turn]["goMask"] & bit:
                continue
            bad = [f"{lane} 让行" for lane, row in items.items() if row["yieldMask"] & bit]
            bad += [f"{lane}（{row['kind']}）同绿不兼容" for lane, row in items.items()
                    if lane != turn and row["goMask"] & bit and not compatible(turn, lane, row["kind"])]
            if not bad:
                break
            reasons.append(f"第 {phase + 1} 相 " + "、".join(bad[:4]))
        else:
            failures.append(f"左转 {turn} " + ("；".join(reasons) if reasons else "没有放行相位"))
    return failures


def _phase_masks(plan: Any, operation: str, enabled: bool, concurrent: Any = None) -> bool:
    """Verify the generated native phase topology using the adapter's public receipt fields."""
    if not isinstance(plan, dict):
        return False
    groups, pedestrian = plan.get("groupCount"), plan.get("pedestrianSignalGroupMask")
    timings, movements = _rows(plan.get("timings")), _rows(plan.get("movements"))
    if (type(groups) is not int or not 1 <= groups <= 16 or type(pedestrian) is not int or pedestrian < 0
            or timings is None or len(timings) != groups or not movements):
        return False
    if any(type(row.get("phase")) is not int or row["phase"] != index or row.get("maximumSteps") != 20
           or type(row.get("clearanceSteps")) is not int or row["clearanceSteps"] < 0 for index, row in enumerate(timings, 1)):
        return False
    if _phase_coverage(movements) is None:
        return False
    bounds = (1 << groups) - 1
    for row in movements:
        go, give_way, signal, native_yield = (row.get(key) for key in ("goMask", "yieldMask", "signalMask", "nativeYieldMask"))
        if any(type(mask) is not int or not 0 <= mask <= bounds for mask in (go, give_way, signal, native_yield)):
            return False
        if go & give_way or signal != go | give_way or native_yield != give_way:
            return False
    if plan.get("nativeInitializationPending") is not False:
        return False
    if operation == "exclusivePedestrian":
        return exclusive_pedestrian_effect(plan) if enabled else pedestrian == 0
    if operation == TLE_BOOTSTRAP:
        return pedestrian == 0 and all(row["kind"] in ("Straight", "CentreTurn", "KerbTurn", "UTurn", "Crosswalk")
                                       and row["goMask"] | row["yieldMask"] for row in movements)
    return operation == "protectedTurn" and (not enabled or not protected_left_failures(plan, concurrent))


def signal_test_proposal(body: Any, node: str, control: dict[str, Any]) -> dict[str, Any] | None:
    """Use the pinned adapter's detached projection rather than recreating its enum ABI."""
    if (not isolated_change("signals", control) or not isinstance(body, dict) or body.get("kind") != "signals"
            or body.get("node") != node or body.get("status") != "OK"):
        return None
    data = body.get("data")
    if not isinstance(data, dict) or data.get("coordination") is not None:
        return None
    operation = control["operation"]
    if operation == TLE_BOOTSTRAP:
        difference = data.get("bootstrapProposal")
        return (difference if full_scope(body.get("runtimeProfile"), body.get("isolationMode"))
                and data.get("configuration") is None and data.get("phaseConfiguration") is None
                and isinstance(difference, dict) and valid_signal_test_difference(difference, node, control) else None)
    enabled = control["enabled"]
    if operation == "protectedTurn" and data.get("leftHandTraffic") is not False:
        return None
    projections = _rows(data.get("phaseProposals")) or []
    selected = [row for row in projections if row.get("operation") == operation and row.get("enabled") is enabled]
    if len(selected) != 1:
        return None
    diff = {"operation": operation, "nativeDryRun": False, "before": data.get("phaseConfiguration"),
            "proposed": selected[0].get("proposed"), "impact": data.get("phaseImpact"),
            "beforeGenerated": data.get("generatedPhasePlan")}
    return diff if valid_signal_test_difference(diff, node, control) else None


def valid_signal_test_difference(difference: dict[str, Any], node: str, control: dict[str, Any]) -> bool:
    if (difference.keys() != {"operation", "nativeDryRun", "before", "proposed", "impact", "beforeGenerated"}
            or difference["operation"] != control["operation"] or difference["nativeDryRun"] is not False
            or not _phase_impact_edges(difference["impact"], node)):
        return False
    before, proposed = difference["before"], difference["proposed"]
    if control["operation"] == TLE_BOOTSTRAP:
        return (before is None and _phase_selection(proposed) and proposed["pattern"] == "PermittedTurns"
                and proposed["patternFlags"] == 16 and proposed["mode"] == 2**32 - 1
                and proposed["pedestrianMode"] == "WithTraffic"
                and _bootstrap_roles(difference["beforeGenerated"], difference["impact"]) is not None)
    if not _phase_selection(before) or not _phase_selection(proposed):
        return False
    operation, enabled = control["operation"], control["enabled"]
    if operation == "protectedTurn":
        field, active, inactive = "pattern", "ProtectedTurns", "PermittedTurns"
        if proposed["pedestrianMode"] != before["pedestrianMode"]:
            return False
    else:
        field, active, inactive = "pedestrianMode", "Exclusive", "WithTraffic"
        if any(proposed[key] != before[key] for key in ("pattern", "patternFlags", "mode")):
            return False
    if before[field] not in (active, inactive) or proposed[field] != (active if enabled else inactive):
        return False
    # The frozen before-plan carries no concurrent-green evidence, so an existing protected preset is only checked for shape.
    return _phase_masks(difference["beforeGenerated"], operation, operation != "protectedTurn" and before[field] == active)


def _bootstrap_roles(native: Any, impact: Any) -> dict[str, bool] | None:
    if (not isinstance(native, dict) or native.get("source") != "native_mod_default"
            or not isinstance(impact, dict) or not isinstance(impact.get("lanes"), list)):
        return None
    defaults = native.get("effectiveDefault")
    groups = native.get("groupCount")
    if (not isinstance(defaults, dict) or defaults.get("pattern") not in ("Vanilla", "PermittedTurns")
            or defaults.get("pedestrianMode") != "WithTraffic" or defaults.get("turnOnRed") is not False
            or type(groups) is not int or not 1 <= groups <= 16):
        return None
    rows = _rows(native.get("nativeLanes"))
    lane_keys = {_entity_key(ref) for ref in impact["lanes"]}
    if not rows or not lane_keys or None in lane_keys:
        return None
    roles, seen = {}, set()
    for row in rows:
        key = _entity_key(row.get("lane"))
        role = row.get("role")
        signal, yield_mask = row.get("signalMask"), row.get("nativeYieldMask")
        if (key not in lane_keys or key in seen or role not in ("Master", "Vehicle", "Crosswalk")
                or any(type(mask) is not int or not 0 <= mask <= 65535 for mask in (signal, yield_mask))
                or yield_mask & ~signal):
            return None
        seen.add(key)
        if role != "Master":
            roles[key] = role == "Crosswalk"
    existing = native.get("existingPatternPlan")
    if existing is not None:
        if not isinstance(existing, dict) or (coverage := _phase_coverage(existing.get("movements"))) is None:
            return None
        if {lane: kind == "Crosswalk" for lane, _, kind in coverage} != roles:
            return None
    return roles if False in roles.values() else None


def _bootstrap_state(data: dict[str, Any], approved: Any) -> str | None:
    if not isinstance(approved, dict) or data.get("coordination") is not None:
        return None
    if (data.get("configuration") is None and data.get("phaseConfiguration") is None
            and _equal(data.get("bootstrapProposal"), approved)):
        return "missing"
    if (not _equal(data.get("phaseConfiguration"), approved.get("proposed"))
            or not _equal(data.get("phaseImpact"), approved.get("impact"))):
        return None
    plan = data.get("generatedPhasePlan")
    if not _phase_masks(plan, TLE_BOOTSTRAP, False):
        return None
    before = approved.get("beforeGenerated")
    expected = _bootstrap_roles(before, approved.get("impact"))
    actual = {_entity_key(row["lane"]): row["kind"] == "Crosswalk" for row in plan["movements"]}
    if expected != actual or expected is None:
        return None
    existing = before.get("existingPatternPlan")
    if existing is not None and _phase_coverage(existing["movements"]) != _phase_coverage(plan["movements"]):
        return None
    return "built"


def _isolated_signal_state(data: dict[str, Any], expect: dict[str, Any]) -> str | None:
    approved = expect.get("configuration_diff")
    if expect["changes"]["operation"] == TLE_BOOTSTRAP:
        return _bootstrap_state(data, approved)
    if not approved or not _equal(data.get("phaseImpact"), approved["impact"]):
        return None
    configuration, generated = data.get("phaseConfiguration"), data.get("generatedPhasePlan")
    operation, enabled = expect["changes"]["operation"], expect["changes"]["enabled"]
    if (_equal(configuration, approved["proposed"])
            and _phase_masks(generated, operation, enabled, data.get("concurrentGreen"))
            and _phase_coverage(generated["movements"]) == _phase_coverage(approved["beforeGenerated"]["movements"])):
        return "built"
    if _equal(configuration, approved["before"]) and _equal(generated, approved["beforeGenerated"]):
        return "missing"
    return None


def _signals(data: dict[str, Any], expect: dict[str, Any]) -> str | None:
    control = expect["changes"]
    operation = control.get("operation")
    if write_profile(expect) is not None and operation in ISOLATED_SIGNAL_OPERATIONS:
        return _isolated_signal_state(data, expect)
    if operation == MEMBER_OFFSET and (approval := expect.get("configuration_diff")):
        coordination = data.get("coordination")
        if changes(coordination):
            if _equal(coordination, approval["proposed"]):
                return "built"
            if _equal(coordination, approval["before"]):
                return "missing"
        return None
    configuration = data.get("configuration")
    coordination = data.get("coordination")
    if operation == MEMBER_OFFSET and isinstance(coordination, dict):
        members = _rows(coordination.get("members")) or []
        matched = [row for row in members if _entity_key(row.get("node")) == expect["node"]]
        if len(matched) == 1 and type(matched[0].get("offsetSteps")) is int and type(matched[0].get("offsetLocked")) is bool:
            return "built" if matched[0]["offsetLocked"] and matched[0]["offsetSteps"] == control.get("offsetSteps") else "missing"
    if operation == "greenWaveCycleTiming" and isinstance(coordination, dict):
        cycle, auto = coordination.get("cycle"), coordination.get("autoCycle")
        if isinstance(cycle, (int, float)) and not isinstance(cycle, bool) and math.isfinite(cycle) and type(auto) is bool:
            return "built" if not auto and cycle == control.get("cycleSteps") else "missing"
    if not isinstance(configuration, dict):
        return None
    if operation in ("protectedTurn", "exclusivePedestrian") and type(control.get("enabled")) is bool:
        field, on, off = (("pattern", "ProtectedTurns", "PermittedTurns") if operation == "protectedTurn" else
                          ("pedestrianMode", "Exclusive", "WithTraffic"))
        if configuration.get(field) not in (on, off):
            return None
        return "built" if configuration[field] == (on if control["enabled"] else off) else "missing"
    if operation == "phaseTiming" and configuration.get("phaseBufferPresent") is True and configuration.get("pattern") != "CustomPhase":
        phases = _rows(configuration.get("phases")) or []
        selected = [row for row in phases if type(row.get("phase")) is int and row["phase"] == control.get("phase")]
        if len(selected) == 1 and type(selected[0].get("maximumSteps")) is int and type(control.get("durationSteps")) is int:
            return "built" if selected[0]["maximumSteps"] == control["durationSteps"] else "missing"
    return None


def signal_verdict(response: Any, reading: Any, expect: dict[str, Any]) -> dict[str, Any]:
    """Judge one written TLE preset from a separate read. The write reply only adds TLE's own notes."""
    data = reading if isinstance(reading, dict) else {}
    approved, change = expect.get("configuration_diff") or {}, expect["changes"]
    plan, failures = data.get("generatedPhasePlan"), []
    if not _equal(data.get("phaseConfiguration"), approved.get("proposed")):
        failures.append("保存的配置不是批准的配置")
    if not _equal(data.get("phaseImpact"), approved.get("impact")):
        failures.append("影响范围与批准时不同")
    if not _phase_masks(plan, "protectedTurn", False):
        failures.append("生成的相位读不完整")
    elif change["operation"] == TLE_BOOTSTRAP:
        if _bootstrap_state(data, approved) != "built":
            failures.append("初始化后的车流与批准时不同")
    else:
        before = approved.get("beforeGenerated") or {}
        if _phase_coverage(plan["movements"]) != _phase_coverage(before.get("movements")):
            failures.append("车流或过街集合与写入前不同")
        if change["operation"] == "exclusivePedestrian":
            if not _phase_masks(plan, "exclusivePedestrian", change["enabled"]):
                failures.append("没有一个所有过街同时放行、车流全停的相位" if change["enabled"] else "仍有独立行人相位")
        elif change["enabled"]:
            notes = ((response or {}).get("phaseInitialization") or {}).get("generationNotes")
            if "LeftDemotedToPermissive" in json.dumps(notes):
                failures.append("TLE 把左转降级为许可左转（LeftDemotedToPermissive）")
            failures += protected_left_failures(plan, data.get("concurrentGreen"))
    return {"passed": not failures, "failures": failures}


def verdict(response: Any, reading: Any, preview: Any, expect: dict[str, Any]) -> dict[str, Any]:
    """response is the data of the write reply, reading the data of the script's own later read."""
    if expect["control"] == "lanes":
        return lane_verdict(response.get("before") if isinstance(response, dict) else None, reading, preview, expect["changes"])
    return signal_verdict(response, reading, expect)


def restored(reading: Any, response: Any, preview: Any, expect: dict[str, Any]) -> bool:
    if not isinstance(reading, dict):
        return False
    if expect["control"] == "lanes":
        return lane_restored(reading, response.get("before") if isinstance(response, dict) else None, preview, expect["changes"])
    original = (expect.get("configuration_diff") or {}).get("before")
    if original is None:
        return ("phaseConfiguration" in reading and reading["phaseConfiguration"] is None
                and "configuration" in reading and reading["configuration"] is None)
    return _equal(reading.get("phaseConfiguration"), original)


def control_state(body: Any, expect: dict[str, Any], *, preview: Any = None) -> str | None:
    """Use actual saved and effective controls; absence of an observation is unknown."""
    data = body.get("data") if isinstance(body, dict) and body.get("status") == "OK" else None
    if not isinstance(data, dict):
        return None
    if expect["control"] != "lanes":
        return _signals(data, expect)
    return _lane(data, expect["changes"], preview)


def configuration_members(expect: dict[str, Any]) -> set[tuple[int, int]]:
    approved = expect.get("configuration_diff")
    if not approved or expect["changes"].get("operation") != MEMBER_OFFSET:
        return set()
    return {tuple(map(int, _entity_key(member["node"]).split(":"))) for member in approved["before"]["members"]}


def affected_edges(body: Any) -> list[tuple[int, int]]:
    data = body.get("data") if isinstance(body, dict) else None
    if (not isinstance(data, dict)
            or (body.get("previewKind"), body.get("status")) != ("configuration_diff", "CONFIGURATION_DIFF_VERIFIED")):
        return []
    rows = data.get("affectedEdges") if body.get("kind") == "lanes" else _phase_impact_edges(data.get("impact"), body.get("node"))
    if not isinstance(rows, list) or not rows or not all(map(entity, rows)):
        return []
    return [tuple(map(int, ref.split(":"))) for ref in rows]


def preview_token(status: int, body: Any, expect: dict[str, Any], scene: Scene) -> str | None:
    if (status != 200 or not scene.matches(body, expect) or body.get("state") != "pass"
            or body.get("cleanupVerified") is not True or body.get("applied") is not False
            or (body.get("previewKind"), body.get("status")) != ("configuration_diff", "CONFIGURATION_DIFF_VERIFIED")):
        return None
    token, control = body.get("previewToken"), expect["changes"]
    if not isinstance(token, str) or not token.strip():
        return None
    if control.get("operation") != MEMBER_OFFSET and not (
            write_profile(expect) is not None and profile_matches(expect, scene.runtime_profile, scene.isolation_mode)
            and isolated_change(expect["control"], control)
            and (full_scope(scene.runtime_profile, scene.isolation_mode)
                 or "approvedUnsafeRemoval" not in control and control.get("operation") != TLE_BOOTSTRAP)):
        return None
    if expect["control"] == "lanes":
        return token if isinstance(body.get("data"), dict) else None
    frozen, current = expect.get("configuration_diff"), body.get("data")
    if changes(frozen) and changes(current) and _equal(frozen, {key: current.get(key) for key in frozen}):
        return token
    return None


def diagnostic_preview(status: int, body: Any, expect: dict[str, Any], scene: Scene) -> bool:
    return (status in (200, 400, 409, 503) and scene.matches(body, expect) and body.get("previewKind") == "diagnostic"
            and body.get("state") == "unsupported" and body.get("applied") is False and body.get("previewToken") is None)
