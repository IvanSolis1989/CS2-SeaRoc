#!/usr/bin/env python3
"""从已保存的全量暂停快照读面板盲区的旁证，只向 stdout 输出 JSON。"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path
from typing import Any

import city_facts
import validate_snapshot_schema
from _common import dump_json, identity_of, load_json, raw_identity_values, validate_identity
from source_contract import (
    CAPTURE_SESSION_FIELDS, HIGH_VOLTAGE_EDGES_BLOCK, HIGH_VOLTAGE_PREFABS, UNOBSERVABLE,
    compare_capture_sessions, high_voltage_scan_error,
)


_ANGLE_UNIT = "degrees_toward_0_north_90_east"
_UNKNOWN = "UNAVAILABLE"
_VOLTAGE_PREFABS = {name.casefold() for name in HIGH_VOLTAGE_PREFABS}
_METRICS = {
    "downwind_weather_temperature": "游戏信息视图中可见的风向箭头仍需核对。",
    "substation_loads_hv_ring_40mw": "完整高压环网、备用供电通路和低压瓶颈仍需核对。",
    "water_intake_sewage_flow": "取水口与排污口在同一水系的上下游关系仍需核对。",
}


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _number(value: Any, low: float | None = None, high: float | None = None) -> bool:
    if type(value) not in (int, float) or isinstance(value, float) and not math.isfinite(value):
        return False
    return (low is None or value >= low) and (high is None or value <= high)


def _position(value: Any) -> dict | None:
    point = _object(value)
    if all(_number(point.get(axis)) for axis in "xyz"):
        return {axis: point[axis] for axis in "xyz"}
    return None


def _identity_errors(snapshot: dict, identity: dict, city: Any) -> list[str]:
    errors = validate_identity(identity, require_revision=True)
    for field in ("save_id", "run_id", "synthetic", "revision"):
        for path, value in raw_identity_values(snapshot, field):
            if field == "synthetic":
                agrees = type(value) is bool and value == identity[field]
            elif field == "revision":
                agrees = type(value) in (int, str) and str(value).strip() == identity[field]
            else:
                agrees = isinstance(value, str) and value.strip() == identity[field]
            if not agrees:
                errors.append(f"存档身份矛盾或格式错误：{path}")
    if not re.fullmatch(r"[0-9]*[1-9][0-9]*", identity.get("revision") or ""):
        errors.append("revision 须为正整数")
    cities = (snapshot.get("city"), _object(snapshot.get("identity")).get("city"),
              _object(snapshot.get("city_overview")).get("cityName"))
    if not isinstance(city, str) or not city.strip() or any(name != city for name in cities if name is not None):
        errors.append("state、存档身份与城市总览的城市名称缺失或不一致")
    return errors


def _session(value: Any) -> dict:
    return {key: _object(value).get(key) for key in CAPTURE_SESSION_FIELDS}


def _capture(snapshot: dict, identity: dict, versions: tuple[str, str] | None) -> dict:
    state = _object(snapshot.get("state"))
    simulation = _object(state.get("simulation"))
    coverage = _object(snapshot.get("coverage"))
    facts = _object(snapshot.get(city_facts.BLOCK))
    frame = simulation.get("frameIndex")
    errors = _identity_errors(snapshot, identity, state.get("cityName"))
    if identity["synthetic"] is True:
        return {"status": "SYNTHETIC_ONLY", "reasons": ["合成快照无现场读数", *errors]}

    version_match = re.fullmatch(r"0\.9\.0-searoc\.([0-9]+)", versions[1]) if versions else None
    if not facts:
        errors.append("未取得 /city/facts，可能为旧桥或本次未采到")
    elif not version_match or int(version_match[1]) < 2:
        errors.append("快照未提供支持该字段契约的候选桥版本")
    if coverage.get("scope") != "full" or coverage.get("complete") is not True or coverage.get("problems"):
        errors.append("快照未证明全城覆盖完整")
    if state.get("isLoading") is not False or state.get("cityLoaded") is not True:
        errors.append("state 未证明已进入目标城市")
    pause_flags = (simulation.get("paused"), facts.get("simulationPaused"),
                   coverage.get("start_paused"), coverage.get("end_paused"))
    if any(paused is not True for paused in pause_flags):
        errors.append("采集首尾、state 与 /city/facts 未共同证明暂停")
    frames = (frame, coverage.get("start_frame"), coverage.get("end_frame"), facts.get("frameIndex"))
    if any(type(value) is not int or value < 0 or value != frame for value in frames):
        errors.append("采集首尾、state 与 /city/facts 帧号缺失或不一致")
    if facts.get("cityName") != state.get("cityName"):
        errors.append("/city/facts 与 state 的城市名称不一致")
    if snapshot.get("game_version") is not None and snapshot["game_version"] != facts.get("gameVersion"):
        errors.append("快照游戏版本与 /city/facts 的游戏版本不一致")
    before, after = (_session(coverage.get(key)) for key in ("session_start", "session_end"))
    verified, changes = compare_capture_sessions(before, after)
    if not verified or changes or before != _session(state.get("session")):
        errors.append("桥原生的首尾载入身份缺失或不一致，需重采全量暂停快照")

    panels = snapshot.get(city_facts.PANEL_BLOCK)
    if isinstance(panels, dict):
        keys = ("gameVersion", "bridgeVersion", "cityName", "frameIndex", "framesSinceLoad")
        if (any(panels.get(key) is None or panels[key] != facts.get(key) for key in keys)
                or type(panels.get("frameIndex")) is not int or panels.get("simulationPaused") is not True):
            errors.append("/city/panels 与 /city/facts 的版本、城市或暂停帧缺失或不一致")
    for name, block in snapshot.items():
        if isinstance(block, dict) and block.get("stalenessWarning") is not None:
            errors.append(f"{name}.stalenessWarning: {block['stalenessWarning']}")
    if not errors:
        validation = validate_snapshot_schema.validate(snapshot, scope="full")
        if not validation["full_city_coverage"]:
            errors.extend(validation["errors"] or ["快照未通过全量结构校验"])

    if errors:
        status = "UNQUALIFIED_FRAME"
        if not facts:
            status = "MISSING_CITY_FACTS"
        elif not version_match or int(version_match[1]) < 2:
            status = "UNSUPPORTED_BRIDGE"
        return {"status": status, "reasons": errors}
    game_time = simulation.get("gameDateTime")
    return {"status": "QUALIFIED_PAUSED_FRAME", "frame_index": frame,
            "game_time": game_time if isinstance(game_time, str) else None, "coverage": "full",
            "bridge_session": {"source": "/state.session 首尾读数", "start": before, "end": after,
                               "limits": "桥编辑计数覆盖桥受理的操作。采集期间请勿手动施工。"}}


def _vector(block: Any, direction_key: str, speed_key: str) -> dict:
    vector = _object(block)
    if direction_key not in vector or speed_key not in vector:
        return {"status": _UNKNOWN}
    speed, direction = vector[speed_key], vector[direction_key]
    if _number(speed, 0) and _number(direction, 0, 360):
        return {"status": "OBSERVED", "speed": speed, "toward_degrees": direction}
    if direction is None and _number(speed, 0):
        status = "STILL_OR_BELOW_RESOLUTION" if speed == 0 else "DIRECTION_UNAVAILABLE"
        return {"status": status, "speed": speed, "toward_degrees": None}
    if direction is None and speed is None:
        return {"status": "NO_FLOW_READING", "speed": None, "toward_degrees": None}
    return {"status": _UNKNOWN}


def _wind(climate: dict) -> dict:
    readings = {}
    for key, label, scope in (("averageSurfaceWind", "map_surface_mean", "全图地表风矢量的平均值"),
                              ("prevailingWind", "map_edge_inflow", "地图边缘的入流风矢量")):
        readings[label] = {"field": key, "scope": scope, **_vector(climate.get(key), "towardDegrees", "speed")}

    grid = {"field": "windGrid", "scope": "已读地表风采样点", "status": _UNKNOWN}
    samples = climate.get("windGrid")
    if isinstance(samples, list):
        points = []
        for sample in samples:
            point = _object(sample)
            if not _number(point.get("x")) or not _number(point.get("z")):
                break
            wind = _vector(point.get("wind"), "towardDegrees", "speed")
            if wind["status"] == _UNKNOWN:
                break
            points.append({"x": point["x"], "z": point["z"], **wind})
        if len(samples) == len(points) == 64 and len({(p["x"], p["z"]) for p in points}) == 64:
            grid.update(status="OBSERVED", sample_count=len(points), samples=points)
        else:
            grid.update(status="INCOMPLETE", received_count=len(samples))
    return {"source": "/city/facts sections.climate.data (WindSystem, WindSimulationSystem)",
            "units": {"x_z": "m", "speed": "raw_game_units", "toward_degrees": _ANGLE_UNIT},
            **readings, "surface_sample_grid": grid}


def _complete_list(block: dict) -> str:
    listed = _object(block.get("items"))
    if listed.get("truncated") is True:
        return "TRUNCATED"
    rows = listed.get("items")
    if listed.get("truncated") is not False or not isinstance(rows, list):
        return _UNKNOWN
    counts = (block.get("count"), listed.get("totalMatches"), listed.get("returned"))
    if any(type(count) is not int or count != len(rows) for count in counts):
        return "INCOMPLETE"
    return "COMPLETE" if rows else "EMPTY"


def _entity(value: Any) -> dict | None:
    entity = _object(value)
    if all(type(entity.get(key)) is int and entity[key] > 0 for key in ("index", "version")):
        return {key: entity[key] for key in ("index", "version")}
    return None


def _unique_entities(rows: list[dict]) -> bool:
    return len({(row["entity"]["index"], row["entity"]["version"]) for row in rows}) == len(rows)


def _transformers(electricity: dict) -> dict:
    block = _object(electricity.get("transformers"))
    report = {"source": "/city/facts sections.electricity.data.transformers (ReadTransformers)",
              "scope": "全城变压器清单的逐设备读数",
              "network_role": "transformer_operating_readings",
              "units": {"position": "m", "capacity_mw": "MW", "throughput_mw": "MW", "load_percent": "%"},
              "status": _complete_list(block)}
    if report["status"] not in ("COMPLETE", "EMPTY"):
        return report
    rows = []
    for item in block["items"]["items"]:
        row = _object(item)
        entity = _entity(row.get("entity"))
        if entity is None:
            return {**report, "status": "INCOMPLETE"}
        capacity, throughput = row.get("capacity"), row.get("throughput")
        capacity_mw = capacity / city_facts.POWER_UNITS_PER_MW if _number(capacity, 0, 2**31 - 1) else None
        throughput_mw = throughput / city_facts.POWER_UNITS_PER_MW if _number(throughput, 0, 2**31 - 1) else None
        load = row.get("loadPercent")
        load_observed = capacity_mw is not None and capacity_mw > 0 and throughput_mw is not None and _number(load, 0)
        steps_down = row.get("stepsDown")
        direction = None
        if throughput_mw is not None and throughput_mw > 0 and type(steps_down) is bool:
            direction = "high_to_low" if steps_down else "low_to_high"
        direction_status = "OBSERVED" if direction else "NO_FLOW" if throughput_mw == 0 else _UNKNOWN
        rows.append({"entity": entity, "position": _position(row.get("position")),
                     "capacity_mw": capacity_mw, "throughput_mw": throughput_mw,
                     "load_percent": load if load_observed else None,
                     "load_status": "OBSERVED" if load_observed else _UNKNOWN,
                     "flow_direction": direction, "direction_status": direction_status})
    if not _unique_entities(rows):
        return {**report, "status": "INCOMPLETE"}
    return {**report, "count": len(rows), "items": rows}


def _high_voltage(value: Any, identity: dict, capture: dict) -> dict:
    block = _object(value)
    result = {"source": "/city/road-graph (nets=all, query=High-voltage)",
              "network_role": "high_voltage_physical_edges", "status": UNOBSERVABLE,
              "limits": "物理边对应圆扫范围内的已知高压预制件。供电环网、方向和冗余仍需核对。"}
    if block.get("status") != "OBSERVED":
        error = block.get("error")
        return {**result, "reason": error if isinstance(error, str) else "快照缺合格的高压物理边扫描"}

    observation = _object(block.get("observation"))
    observed_identity = _object(observation.get("snapshot"))
    matching_identity = (observed_identity.get("synthetic") is identity["synthetic"]
                         and observed_identity.get("save_id") == identity["save_id"]
                         and observed_identity.get("run_id") == identity["run_id"]
                         and str(observed_identity.get("revision")) == identity["revision"])
    clocks = [_object(observation.get(key)) for key in ("start", "end")]
    if (not matching_identity or observation.get("load_identity_verified") is not True
            or any(clock.get("paused") is not True or clock.get("city_name") != identity["city"]
                   or type(clock.get("frame")) is not int or clock["frame"] != capture["frame_index"]
                   or _session(clock.get("load_identity")) != capture["bridge_session"][key]
                   for clock, key in zip(clocks, ("start", "end")))):
        return {**result, "reason": "扫描与快照的存档参数、载入身份或暂停帧不一致"}

    error = high_voltage_scan_error(block)
    if error:
        return {**result, "reason": error}
    circles = [{"area": {key: page["area"][key] for key in ("x", "z", "radius")}, "returned": page["returned"]}
               for page in block["queries"][0]["pages"] if page["used"]]
    rows = []
    for item in block["edges"]:
        edge = _object(item)
        entity, prefab = _entity(edge.get("road")), edge.get("prefab")
        start, end = _position(edge.get("start")), _position(edge.get("end"))
        nodes = {key: edge.get(key) for key in ("startNode", "endNode")}
        if (entity is None or not isinstance(prefab, str)
                or prefab.casefold() not in _VOLTAGE_PREFABS
                or start is None or end is None or any(type(node) is not int or node <= 0 for node in nodes.values())):
            return {**result, "reason": "高压物理边缺有效实体、已知预制件、节点或端点坐标"}
        rows.append({"entity": entity, "prefab": prefab, **nodes, "start": start, "end": end})
    return {**result, "status": "OBSERVED" if rows else "EMPTY", "units": {"position": "m"},
            "scope": {"selection": block["scope"]["selection"], "used_scan_circles": circles},
            "count": len(rows), "items": rows}


def _water(water: dict) -> dict:
    report = {"source": "/city/facts sections.water.data.{pumps,outlets} (WaterSystem)",
              "scope": "全城取排水设施及桥能定位的取水点或排放点的单点地表水速",
              "units": {"position": "m", "speed": "raw_game_units", "toward_degrees": _ANGLE_UNIT},
              "limits": "排口读数含排口自身出水。单点读数无法证明河道上下游或管网流向。"
                        "流向为空可能是静止、无水或桥未读到采样值。"}
    readings = {}
    for name, block_key, point_key in (("intakes", "pumps", "intakePosition"),
                                      ("outfalls", "outlets", "outfallPosition")):
        block = _object(water.get(block_key))
        status = _complete_list(block)
        readings[name] = {"status": status}
        if status not in ("COMPLETE", "EMPTY"):
            continue
        rows = []
        for item in block["items"]["items"]:
            row = _object(item)
            position = _position(row.get(point_key))
            entity = _entity(row.get("entity"))
            if entity is None:
                break
            prefab = row.get("prefab")
            source = row.get("source")
            flow = (_vector(row, "flowTowardDegrees", "flowSpeed") if position
                    else {"status": _UNKNOWN, "speed": None, "toward_degrees": None})
            rows.append({"entity": entity, "prefab": prefab if isinstance(prefab, str) else None,
                         "source_type": source if isinstance(source, str) else None,
                         "position": position, "position_status": "OBSERVED" if position else _UNKNOWN,
                         "flow": flow})
        if len(rows) != block["count"] or not _unique_entities(rows):
            readings[name]["status"] = "INCOMPLETE"
            continue
        readings[name].update(inventory_count=len(rows), positions_observed=sum(r["position"] is not None for r in rows),
                              items=rows)
    return {**report, **readings}


def report(snapshot: Any, panel_error: str | None = None) -> dict:
    snapshot = _object(snapshot)
    identity = identity_of(snapshot, city=_object(snapshot.get("state")).get("cityName"))
    versions = city_facts.versions(snapshot)
    capture = _capture(snapshot, identity, versions)
    metrics = {key: {"status": UNOBSERVABLE, "reason": reason} for key, reason in _METRICS.items()}
    evidence = {"schema_version": 1, "kind": "panel_evidence_report", "identity": identity,
                "identity_source": "采集时提供的存档参数及 /state.cityName",
                "versions": dict(zip(("game", "bridge"), versions)) if versions else None,
                "capture": capture, "metrics": metrics}
    if panel_error is not None:
        evidence["panel_error_text"] = panel_error
    if capture["status"] != "QUALIFIED_PAUSED_FRAME":
        return evidence

    sections = city_facts.sections(snapshot)
    metrics["downwind_weather_temperature"]["bridge_evidence"] = _wind(sections.get("climate", {}))
    metrics["substation_loads_hv_ring_40mw"]["bridge_evidence"] = {
        "transformers": _transformers(sections.get("electricity", {})),
        "high_voltage_network": _high_voltage(snapshot.get(HIGH_VOLTAGE_EDGES_BLOCK), identity, capture),
    }
    metrics["water_intake_sewage_flow"]["bridge_evidence"] = _water(sections.get("water", {}))
    raw_sections = snapshot[city_facts.BLOCK]["sections"]
    for key, name in (("downwind_weather_temperature", "climate"), ("substation_loads_hv_ring_40mw", "electricity"),
                      ("water_intake_sewage_flow", "water")):
        raw = _object(raw_sections.get(name))
        if raw.get("ok") is False:
            metrics[key]["bridge_section_failure"] = {field: raw[field] for field in ("source", "error")
                                                      if isinstance(raw.get(field), str)}
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="已保存的全量暂停快照 JSON")
    parser.add_argument("--panel-error", type=Path, help="可选的 UTF-8 面板操作错误记录")
    args = parser.parse_args(argv)
    try:
        snapshot = load_json(args.input)
        panel_error = args.panel_error.read_bytes().decode("utf-8") if args.panel_error else None
    except (OSError, ValueError) as exc:
        dump_json({"schema_version": 1, "kind": "panel_evidence_report", "input_error": str(exc)})
        return 2
    dump_json(report(snapshot, panel_error))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
