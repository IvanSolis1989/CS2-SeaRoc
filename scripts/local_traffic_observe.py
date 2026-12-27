#!/usr/bin/env python3
"""同一暂停帧读取一处现状短段。现场证据不签发工单准入。"""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable, Iterable
from typing import Any

import bridge_guard
import city_facts
import city_plan
import road_utility_evidence
import source_contract as sc
from _common import dump_json, load_json
from capture_snapshot import CaptureError, BridgeUnavailable, Collector


Read = Callable[..., dict[str, Any]]
STOP_FIELDS = ("deadlocks", "no_water", "no_power", "sewage_backup")
# 端点来自 Unity float。容差只处理坐标表示误差，不做道路吸附。
POSITION_M = 0.01


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _nat(value: Any) -> bool:
    return type(value) is int and value >= 0


def _finite(value: Any) -> bool:
    return type(value) is int and value.bit_length() <= 53 or type(value) is float and math.isfinite(value)


def _ref(value: Any) -> tuple[int, int] | None:
    return sc.voltage_edge_key(value)


def _xyz(value: Any) -> dict[str, float] | None:
    coords = {axis: _dict(value).get(axis) for axis in "xyz"}
    return coords if all(_finite(v) for v in coords.values()) else None


def _point(value: Any) -> tuple[float, float] | None:
    if isinstance(value, (tuple, list)) and len(value) == 2 and all(_finite(v) for v in value):
        return value[0], value[1]
    return None


def _identity_valid(identity: Any) -> bool:
    source = _dict(identity)
    return (all(isinstance(source.get(k), str) and bool(source[k].strip()) for k in ("save_id", "run_id"))
            and type(source.get("synthetic")) is bool and _nat(source.get("revision")) and source["revision"] > 0)


def _xz(position: dict[str, float]) -> tuple[float, float]:
    return position["x"], position["z"]


def _same_xyz(a: dict[str, float], b: dict[str, float]) -> bool:
    return math.dist([a[k] for k in "xyz"], [b[k] for k in "xyz"]) <= POSITION_M


def _length_upper_bound(road: dict[str, Any], controls: list[float]) -> float:
    """每段贝塞尔曲线的弧长不超过它的控制多边形长度。桥自报 length 取整。"""
    ends = (tuple(road[key][axis] for axis in "xyz") for key in ("start", "end"))
    start, end = ends
    parts = [(start, tuple(controls[:3]), tuple(controls[3:]), end)]

    def mid(left: tuple, right: tuple) -> tuple:
        return tuple((a + b) / 2 for a, b in zip(left, right))

    def split(part: tuple) -> tuple:
        a, b, c, d = part
        ab, bc, cd = mid(a, b), mid(b, c), mid(c, d)
        left, right = mid(ab, bc), mid(bc, cd)
        center = mid(left, right)
        return (a, ab, left, center), (center, right, cd, d)

    for _ in range(5):
        parts = [half for part in parts for half in split(part)]
    return math.fsum(math.dist(a, b) for part in parts for a, b in zip(part, part[1:]))


def _path_order(road: dict[str, Any], path: list[tuple[float, float]], tolerance: float = POSITION_M) -> int:
    a, b = _xyz(road.get("start")), _xyz(road.get("end"))
    if a is None or b is None:
        return 0
    orders = [order for order, points in ((1, (_xz(a), _xz(b))), (-1, (_xz(b), _xz(a))))
              if all(math.dist(p, q) <= tolerance for p, q in zip(points, path))]
    return orders[0] if len(orders) == 1 else 0


def _scene(state: dict[str, Any]) -> dict[str, Any]:
    session, sim = (_dict(state.get(key)) for key in ("session", "simulation"))
    return {"city_name": state.get("cityName"), "city_loaded": state.get("cityLoaded"),
            "loading": state.get("isLoading"), "paused": sim.get("paused"), "frame": sim.get("frameIndex"),
            "identity": {key: session.get(key) for key in sc.CAPTURE_SESSION_FIELDS}}


def _scene_ready(scene: dict[str, Any]) -> bool:
    verified, _ = sc.compare_capture_sessions(scene["identity"], scene["identity"])
    return (verified and _nat(scene["identity"]["editsSinceCheckpoint"]) and _nat(scene["frame"])
            and scene["city_loaded"] is True and scene["loading"] is False and scene["paused"] is True
            and isinstance(scene["city_name"], str) and bool(scene["city_name"].strip()))


def _read_stop_lines(read: Read, start: dict[str, Any], report: dict[str, Any]) -> bool:
    vehicles = read("/city/vehicles", limit=1)
    deadlocks = _dict(vehicles.get("deadlocks"))
    stops = report["stop_lines"]
    if "area" in vehicles and vehicles["area"] is None and _nat(deadlocks.get("count")):
        stops["deadlocks"] = deadlocks["count"]
    if stops["deadlocks"]:
        report["deadlock_sample"] = deadlocks.get("items")
        return False

    return _read_outages(read, start, report) and stops["deadlocks"] == 0


def _read_outages(read: Read, start: dict[str, Any], report: dict[str, Any]) -> bool:
    """Read the three raw outage counts without interpreting the vehicle count."""
    stops = report["stop_lines"]
    facts = read("/city/facts", sections="water,electricity")
    report["game_version"], report["bridge_version"] = facts.get("gameVersion"), facts.get("bridgeVersion")
    if (not _nat(facts.get("frameIndex")) or facts["frameIndex"] != start["frame"] or facts.get("cityName") != start["city_name"]
            or facts.get("simulationPaused") is not True or "stalenessWarning" not in facts
            or facts["stalenessWarning"] is not None or city_facts.validate_block(facts)):
        report["issues"].append("OUTAGE_FACTS_UNAVAILABLE")
        return False
    data = city_facts.sections({city_facts.BLOCK: facts})
    for key, section, field in (("no_water", "water", "buildingsWithoutWater"),
                                ("no_power", "electricity", "buildingsWithoutPower"),
                                ("sewage_backup", "water", "buildingsWithSewageBackup")):
        value = data.get(section, {}).get(field)
        if _nat(value):
            stops[key] = value
    return all(stops[key] == 0 for key in STOP_FIELDS if key != "deadlocks")


def _junction(raw: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    node = _ref(raw.get("node"))
    adjacent = [r for r in rows if node is not None and node[0] in (r.get("startNode"), r.get("endNode"))]
    edges = {_ref(r.get("road")) for r in adjacent}
    road_edges = {_ref(r.get("road")) for r in adjacent if _finite(r.get("flowPercent"))}
    road_count, segment_count = raw.get("roadsConnected"), raw.get("segmentsConnected")
    # RoadGraph populates flowPercent for Road components even with no vehicles.
    # Match the explicit adjacency counts for both physical edge and road-only sets.
    topology_complete = (_nat(segment_count) and segment_count == len(adjacent) == len(edges) and None not in edges
                         and _nat(road_count) and road_count == len(road_edges) and road_count > 0
                         and all("flowPercent" in r and (r["flowPercent"] is None or _finite(r["flowPercent"])) for r in adjacent))

    approaches = []
    raw_arms = raw.get("approaches")
    for arm in raw_arms if isinstance(raw_arms, list) else ():
        if not isinstance(arm, dict):
            continue
        approach = {"road": arm.get("road"), "crosswalk": arm.get("crosswalk"), "end": arm.get("end"),
                    "bearing": arm.get("bearing"), "ban": arm.get("ban"), "turns": arm.get("turns"),
                    "unsafe_turns": arm.get("unsafeTurns"), "crosswalk_setting": arm.get("crosswalkSetting"),
                    "lanes_in": arm.get("lanesIn"), "lanes_out": arm.get("lanesOut")}
        approaches.append(approach)
    arm_refs = {_ref(a["road"]) for a in approaches}
    by_ref = {_ref(row["road"]): row for row in adjacent if _ref(row.get("road")) is not None}
    arms_complete = (len(approaches) == len(arm_refs) == road_count and bool(approaches) and None not in arm_refs
                     and arm_refs == road_edges and all(a["end"] in ("start", "end")
                                                        and by_ref[_ref(a["road"])].get(a["end"] + "Node") == node[0]
                                                        for a in approaches))
    control_gaps = []
    if type(raw.get("trafficLights")) is not bool:
        control_gaps.append("traffic_lights")
    if raw.get("control") not in ("default", "lights", "nolights", "stop"):
        control_gaps.append("control")
    if not arms_complete:
        control_gaps.append("approaches")
    elif any(type(a["crosswalk"]) is not bool for a in approaches):
        control_gaps.append("crosswalks")
    return {"node": raw.get("node"), "position": raw.get("position"), "traffic_lights": raw.get("trafficLights"),
            "control": raw.get("control"), "roundabout": raw.get("roundabout"),
            "part_of_building": raw.get("partOfBuilding"), "outside_connection": raw.get("outsideConnection"),
            "roads_connected": road_count, "segments_connected": segment_count, "approaches": approaches,
            "adjacent": [{"road": r["road"], "prefab": r.get("prefab"), "start_node": r.get("startNode"),
                          "end_node": r.get("endNode"), "is_road": _finite(r.get("flowPercent"))}
                         for r in adjacent if _ref(r.get("road")) is not None],
            "topology_complete": topology_complete, "control_gaps": control_gaps,
            "complete": topology_complete and not control_gaps and _xyz(raw.get("position")) is not None}


def _road_graph(read: Read, path: list[tuple[float, float]], target: dict[str, Any], after: bool,
                report: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[float]] | None:
    center = tuple((path[0][axis] + path[1][axis]) / 2 for axis in range(2))
    radius_m = min(sc.ROAD_GRAPH_RADIUS_M, max(128.0, math.dist(*path) / 2 + 64))
    old = _ref(target["road"])
    new_prefab = target["prefab"] if after else target["from_prefab"]
    claimed_path = target.get("native_path")
    native_path = list(map(_point, claimed_path)) if isinstance(claimed_path, list) else []
    if after and (len(native_path) != 2 or not all(native_path)):
        report["issues"].append("PRE_REPLACEMENT_PATH_MISSING")
        return None
    installed_path = list(reversed(native_path)) if target["invert"] else native_path
    radii = sorted(set((math.ceil(radius_m), max(512, math.ceil(radius_m)), int(sc.ROAD_GRAPH_RADIUS_M))))
    for radius in radii:
        graph = read(sc.ROAD_GRAPH_PATH, x=center[0], z=center[1], radius=radius, limit=sc.ROAD_GRAPH_LIMIT,
                     nets="all", curves=True)
        rows, nodes, curves = (graph.get(key) for key in ("roads", "junctions", "curves"))
        area = {"x": center[0], "z": center[1], "radius": radius}
        report["graph_queries"].append({**area, "roads_matched": graph.get("roadsMatched"),
                                        "returned": len(rows) if isinstance(rows, list) else None})
        if (not sc.sweep_area_matches(graph.get("area"), area) or not sc.voltage_graph_declaration(graph.get("note"))
                or not all(isinstance(x, list) for x in (rows, nodes, curves))
                or not _nat(graph.get("roadsMatched")) or not graph["roadsMatched"] == len(rows) == len(curves)
                or not all(isinstance(r, dict) and _ref(r.get("road")) is not None for r in rows)
                or len({_ref(r["road"]) for r in rows}) != len(rows)):
            break
        # Find the single expected entity before, and the single road at that exact path after.
        # Another deck at the same coordinates is ambiguous unless the expected 3D endpoints match.
        if after:
            at = [_xyz(target.get(name)) for name in ("start", "end")]
            possible = [i for i, r in enumerate(rows) if r.get("prefab") == new_prefab and _path_order(r, installed_path) == 1]
            if all(p is not None for p in at):
                if target.get("invert"):
                    at.reverse()
                possible = [i for i in possible if all((p := _xyz(rows[i].get(k))) is not None and _same_xyz(p, v)
                                                       for k, v in zip(("start", "end"), at))]
        else:
            possible = [i for i, row in enumerate(rows) if _ref(row["road"]) == old]
        old_row = next((r for r in rows if _ref(r["road"]) == old), None)
        report["old_entity"] = {"road": old_row["road"], "prefab": old_row.get("prefab")} if old_row else None
        if len(possible) != 1:
            continue
        index = possible[0]
        road, control_points = rows[index], curves[index]
        order = _path_order(road, path, city_plan.SNAP_M)
        if (road.get("prefab") != new_prefab or order == 0 or not sc.voltage_edge_endpoints_valid(road)
                or not isinstance(control_points, list) or len(control_points) != 6 or not all(map(_finite, control_points))):
            break
        selected = []
        for end in ("start", "end"):
            candidates = [node for node in nodes if isinstance(node, dict) and (key := _ref(node.get("node")))
                          and key[0] == road[end + "Node"] and (pos := _xyz(node.get("position"))) is not None
                          and _same_xyz(pos, road[end])]
            if len(candidates) != 1:
                break
            selected.append(_junction(candidates[0], rows))
        if len(selected) != 2 or not all(junction["topology_complete"] for junction in selected):
            continue
        if order < 0:
            selected.reverse()
        return road, selected, control_points
    report["issues"].append("ROAD_OR_JUNCTION_COVERAGE_UNVERIFIED")
    return None


def _read_road(read: Read, report: dict[str, Any], path: list[tuple[float, float]], target: dict[str, Any], after: bool) -> None:
    observed = _road_graph(read, path, target, after, report)
    if observed is None:
        return
    road, junctions, controls = observed
    report["junctions"] = junctions
    order = _path_order(road, path, city_plan.SNAP_M)
    if not after and target.get("invert") is not (city_plan.direction_matters(target["from_prefab"], target["prefab"]) and order < 0):
        report["issues"].append("ROAD_DIRECTION_CHANGED")
    if not all(j["complete"] for j in junctions):
        report["issues"].append("JUNCTION_CONTROL_UNVERIFIED")

    widths = {}
    for name in dict.fromkeys((target["from_prefab"], target["prefab"])):
        material = read("/prefabs/info", name=name)
        network = _dict(material.get("network"))
        width = network.get("width")
        if material.get("name") == name and _finite(width) and width > 0:
            widths[name] = width
            report["prefab_readback"][name] = {"type": material.get("type"), "width_m": width,
                                                "layers": network.get("layers"), "connects_to": network.get("connectsTo")}
    if len(widths) != len(set((target["from_prefab"], target["prefab"]))):
        report["issues"].append("PREFAB_WIDTH_UNVERIFIED")
    native_junctions = junctions if order > 0 else list(reversed(junctions))
    lanes = set()
    for end, junction in zip(("start", "end"), native_junctions):
        for arm in junction["approaches"]:
            if arm["road"] != road["road"] or arm["end"] != end:
                continue
            pair = (arm["lanes_out"], arm["lanes_in"]) if end == "start" else (arm["lanes_in"], arm["lanes_out"])
            if all(map(_nat, pair)) and sum(pair) > 0:
                lanes.add(pair)
    forward, backward = next(iter(lanes)) if len(lanes) == 1 else (None, None)
    if forward is None:
        report["issues"].append("ROAD_LANES_UNVERIFIED")
    if not _finite(road.get("length")) or road["length"] <= 0 or road.get("partOfBuilding") is not False or road.get("native") is not False:
        report["issues"].append("ROAD_LENGTH_OR_PROTECTION_UNVERIFIED")
    report["observed_road"] = {"road": road["road"], "prefab": road["prefab"], "start": road["start"], "end": road["end"],
                              "native_path": [list(_xz(road[k])) for k in ("start", "end")],
                              "start_node": native_junctions[0]["node"], "end_node": native_junctions[1]["node"],
                              "width_m": widths.get(road["prefab"]), "length_m": road.get("length"), "controls": controls,
                              "length_upper_bound_m": _length_upper_bound(road, controls),
                              "part_of_building": road.get("partOfBuilding"), "native": road.get("native"),
                              "lanes_forward": forward, "lanes_backward": backward,
                              "one_way": (forward == 0 or backward == 0) if forward is not None else None}
    if not after:
        report["target"].update(native_path=report["observed_road"]["native_path"], length_m=road.get("length"),
                                width_m=widths.get(target["from_prefab"]), target_width_m=widths.get(target["prefab"]))


def _read_protected(read: Read, protected: Iterable[dict[str, Any]], report: dict[str, Any]) -> None:
    for item in protected:
        entity = _ref(_dict(item).get("entity"))
        if entity is None:
            report["issues"].append("PROTECTED_ENTITY_INVALID")
            continue
        result = read("/entity/inspect", index=entity[0], version=entity[1])
        actual, expected = _xyz(result.get("position")), _xyz(item.get("position"))
        flags = result.get("flags")
        if (_ref(result.get("entity")) != entity or not isinstance(item.get("prefab"), str)
                or result.get("prefab") != item["prefab"] or not isinstance(flags, list) or actual is None
                or expected is not None and not _same_xyz(actual, expected)
                or "destroyed" in flags or "condemned" in flags):
            report["issues"].append("PROTECTED_ENTITY_UNVERIFIED")
        report["protected_readback"].append({k: result.get(k) for k in ("entity", "prefab", "position", "flags")})


def observe(read: Read, target: dict[str, Any], *, identity: dict[str, Any],
            protected: Iterable[dict[str, Any]] = (), after: bool = False,
            utility_read: Read | None = None) -> dict[str, Any]:
    """`read` 必须是调用角色经桥接守卫授权的只读请求函数。"""
    target = _dict(target)
    report = {"kind": "local_traffic_observation", "identity": identity, "target": dict(target), "after": after,
              "status": "OBSERVATION_INCOMPLETE", "same_frame": False, "session": None, "issues": [],
              "stop_lines": dict.fromkeys(STOP_FIELDS), "junctions": [], "graph_queries": [],
              "observed_road": None, "old_entity": None, "prefab_readback": {}, "protected_readback": [],
              "continuity": {name: {"continuous": None, "preserved": None, "status": "UNOBSERVABLE_MANUAL_CHECK"}
                             for name in ("electricity", "water", "sewage")}}
    if not _identity_valid(identity):
        report["issues"].append("ORDER_IDENTITY_INVALID")
        return report
    path = list(map(_point, target.get("path") or ())) if isinstance(target.get("path"), list) else []
    if (len(path) != 2 or not all(path) or path[0] == path[1] or _ref(target.get("road")) is None
            or type(target.get("invert")) is not bool or any(not isinstance(target.get(name), str) or not target[name].strip()
                                                            for name in ("from_prefab", "prefab"))):
        report["issues"].append("TARGET_INVALID")
        return report

    start = _scene(read("/state"))
    report["session"] = {"session_guid": start["identity"]["sessionGuid"],
                         "load_generation": start["identity"]["loadGeneration"], "frame": start["frame"]}
    report["edits_since_checkpoint"] = start["identity"]["editsSinceCheckpoint"]
    report["scene_before"] = start
    if not _scene_ready(start):
        report["issues"].append("PAUSED_SESSION_UNVERIFIED")
        return report

    if _read_stop_lines(read, start, report):
        _read_road(read, report, path, target, after)
        _read_protected(read, protected, report)
        if utility_read is not None and not report["issues"]:
            try:
                road_utility_evidence.validate_target_binding(report)
                entity = report["observed_road"]["road"]
                report["road_utility_observation"] = utility_read(
                    bridge_guard.ROAD_UTILITY_EVIDENCE, index=entity["index"], version=entity["version"])
            except (OSError, ValueError, CaptureError, BridgeUnavailable, bridge_guard.BridgeGuardError) as exc:
                report["road_utility_error"] = str(exc)
                report["issues"].append("ROAD_UTILITY_READ_FAILED")
    elif any(_nat(v) and v > 0 for v in report["stop_lines"].values()):
        report["status"] = "STOP_LINE"
        report["issues"].append("STOP_LINE")
    else:
        report["issues"].append("STOP_LINES_UNVERIFIED")

    end = _scene(read("/state"))
    report["scene_after"] = end
    report["same_frame"] = _scene_ready(end) and start == end
    if not report["same_frame"]:
        report["issues"].append("FRAME_OR_SESSION_CHANGED")
    if not report["issues"]:
        report["status"] = "OBSERVED"
        report["junction_source"] = {"kind": "bridge", "reference": sc.ROAD_GRAPH_PATH}
        report["stop_line_source"] = {"kind": "bridge", "reference": "/city/vehicles + /city/facts"}
        if utility_read is not None:
            try:
                road_utility_evidence.validate_readback(report["road_utility_observation"], report)
            except ValueError as exc:
                report["road_utility_error"] = str(exc)
                report["issues"].append("ROAD_UTILITY_READBACK_UNVERIFIED")
                report["status"] = "OBSERVATION_INCOMPLETE"
            else:
                if not after:
                    report["target"].update({end: report["observed_road"][end] for end in ("start", "end")})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="JSON 含工单 identity、target 及待回读 protected 对象列表。")
    parser.add_argument("--road-utilities", action="store_true", help="同时采集 .9 原生管线回执，仅 snapshot-analyst。")
    parser.add_argument("--after", action="store_true", help="按旧目标的原生路径和三维端点回读唯一换型道路。")
    args = parser.parse_args(argv)
    try:
        source = load_json(args.input)
        if not isinstance(source, dict) or not isinstance(source.get("identity"), dict):
            raise ValueError("input 缺工单 identity")
        protected = source.get("protected", [])
        if not isinstance(protected, list):
            raise ValueError("protected 必须为待回读对象列表")
        collector = Collector()
        report = observe(collector.get, source.get("target"), identity=source["identity"], protected=protected,
                         after=args.after, utility_read=collector.get if args.road_utilities else None)
        if args.after and not args.road_utilities and report["status"] == "OBSERVED":
            try:
                road_utility_evidence.validate_target_binding(report)
            except ValueError as exc:
                report["error"] = str(exc)
                report["issues"].append("ROAD_REPLACEMENT_UNVERIFIED")
                report["status"] = "OBSERVATION_INCOMPLETE"
    except (OSError, ValueError, CaptureError, BridgeUnavailable, bridge_guard.BridgeGuardError) as exc:
        report = {"kind": "local_traffic_observation", "status": "READ_FAILED", "error": str(exc)}
    dump_json(report)
    return 0 if report["status"] == "OBSERVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
