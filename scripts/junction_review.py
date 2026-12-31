#!/usr/bin/env python3
"""junction_review.py — 路口通畅核实：取样、机器判断、生成市长核对单（TIA 第二种证据）。

依据真实堵塞和死锁证据核实当前通畅，显示指数只供参考，不代表 v/c 或剩余通行能力。
规则与签字要求见 docs/tia-admission.md。只读，取数只经 ``bridge_guard`` 的 GET 白名单。

用法：
  python scripts/junction_review.py sample --site x,z,半径 <身份与工单参数>
  python scripts/junction_review.py sample --append logs/snapshot/junction_review.json <身份与工单参数>
  python scripts/junction_review.py sheet --input logs/snapshot/junction_review.json
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import capture_snapshot as cap  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import source_contract as sc  # noqa: E402
from _common import (REPO_ROOT, clean_id, dump_json, load_json, point, polyline_intersects_polygon,  # noqa: E402
                     r1)
from audit_city_systems import _dist_point_seg, _segment_dist  # noqa: E402

DEFAULT_OUT = REPO_ROOT / "logs" / "snapshot" / "junction_review.json"
KIND = "tia_junction_review"
NOTE = "依据真实堵塞和死锁证据核实当前通畅，显示指数只供参考。这不是 v/c，也不表示剩余通行能力。"

MIN_INDEX = 50.0            # 游戏交通配色的中点，也是桥 below50Percent 的分界
MIN_INBOUND_INDEX = 25.0    # 桥 below25Percent 的分界。50 线是双向混算的配色中点，驶入方向含红灯等待，不能照用
ROUNDING = 0.5              # 整段口径的车流已取整，真值最多低这么多
MIN_VOLUME = 1.0            # 桥 /city/traffic 的 minVolume 默认值：低于它算没车
QUEUE_RATIO = 0.8           # 与 audit_road_hierarchy 的短路段回溢线相同
ROADSIDE_M = 25.0           # 楼的地块边到路中线：紧挨着路的一排，不含后排
AT_M = 8.0                  # turns 的坐标落在路口一格内就行
FRAMES_PER_DAY = 262144     # TimeSystem.kTicksPerDay
SITE_REACH_M = 48.0         # 最大可生长地块 6 格 × 8 m
MAP_EDGE_M = 7168.0 - 64    # 旧桥的 outsideConnection 恒为 false，贴着地图边的路头按外部连接认
PERIOD_HOURS = (0, 6, 12, 18)
DELEGATED = "市长委托代记"
CHECKS = {"no_jam_icon": "路口和相连道路都没有“交通堵塞”图标",
          "colors_match_sheet": "画面颜色与核对单的指数相符",
          "queue_clears": "实际排队能够清空"}
EPS = 1e-9


class ReviewError(ValueError):
    """核对单或桥读数不完整、对不上；不补值，直接报错。"""


# ---------- 判定（纯函数） ----------

def display_index(periods: Iterable[float]) -> float:
    """游戏交通视图的着色值：一半取四时段平均，一半取四时段最低。"""
    values = list(periods)
    return sum(values) / 8 + min(values) / 2


def aware_time(value: Any) -> datetime | None:
    """带时区的 ISO 时间；格式不对或没有时区返回 None。"""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else None


def _index_floor(basis: str) -> float:
    return MIN_INDEX + (ROUNDING if basis == "segment" else 0.0)


def _approach_state(approach: dict, floor: float) -> tuple[str, float | None]:
    flow, inbound_flow = approach["flow_by_period"], approach["inbound_flow_by_period"]
    both = None if flow is None else display_index(flow)
    inbound = None if inbound_flow is None else display_index(inbound_flow)
    index = min((value for value in (both, inbound) if value is not None), default=None)
    if index is None:
        return "UNKNOWN", None
    low = (both is not None and both < floor - EPS
           or inbound is not None and inbound < MIN_INBOUND_INDEX - EPS)
    if approach["volume"] < MIN_VOLUME:
        return ("LOW_INDEX_WITHOUT_VOLUME" if low else "NO_LOAD"), index
    if low:
        return "LOW_INDEX", index
    return ("SLOW_INBOUND" if inbound is not None and inbound < MIN_INDEX - EPS else "OK"), index


def evaluate_junction(readings: list[dict], samples: list[dict], basis: str, checks: dict | None = None) -> dict:
    """按原始四时段判定一个路口。checks 为 None 时只做机器判断。

    指数、队列抽查和取样间隔是提示。真实堵塞、死锁和人工明确未通过仍是拒绝项。
    """
    found: dict[str, list[str]] = {}
    warnings: dict[str, list[str]] = {}
    loaded = False
    indexes = []
    floor = _index_floor(basis)
    for number, reading in enumerate(readings, 1):
        for approach in reading["approaches"]:
            state, index = _approach_state(approach, floor)
            has_cars = approach["volume"] >= MIN_VOLUME
            loaded |= has_cars
            if index is not None:
                indexes.append(index)
            name = f"{approach['side']}侧 {approach['prefab']}"
            if state in {"LOW_INDEX", "LOW_INDEX_WITHOUT_VOLUME"}:
                warnings.setdefault("TIA_JUNCTION_INDEX_LOW", []).append(
                    f"第 {number} 次取样{name}指数 {r1(index)} 偏低（双向参考 {floor:g}，驶入参考 {MIN_INBOUND_INDEX:g}）")
            elif state == "UNKNOWN":
                warnings.setdefault("TIA_JUNCTION_INDEX_UNOBSERVABLE", []).append(f"第 {number} 次取样{name}指数未读到")
            queue = approach["queue_m"]
            if state == "SLOW_INBOUND" or has_cars and (queue is None or basis == "segment") \
                    or queue is not None and queue > QUEUE_RATIO * approach["length_m"]:
                warnings.setdefault("TIA_JUNCTION_QUEUE_REVIEW_SUGGESTED", []).append(
                    f"第 {number} 次取样{name}建议观察实际排队是否能清空")
        if reading["node_flow_by_period"] is not None:
            index = display_index(reading["node_flow_by_period"])
            indexes.append(index)
            if index < MIN_INDEX - EPS:
                warnings.setdefault("TIA_JUNCTION_INDEX_LOW", []).append(
                    f"第 {number} 次取样路口内部指数 {r1(index)} 低于参考值 {MIN_INDEX:g}")
        if reading["jam_icon"]:
            found.setdefault("TIA_JUNCTION_JAM_ICON", []).append(f"第 {number} 次取样有交通堵塞标记")
        if reading["deadlock"]:
            found.setdefault("TIA_JUNCTION_DEADLOCK", []).append(f"第 {number} 次取样有车辆互相锁死")
    if loaded and samples[-1]["frame_index"] - samples[0]["frame_index"] < FRAMES_PER_DAY:
        warnings["TIA_JUNCTION_SAMPLES_INSUFFICIENT"] = [
            f"有车的路口如需比较时段，可在约 {FRAMES_PER_DAY} 帧（1 游戏日）后补样"]
    if checks is not None:
        failed = []
        if checks.get("no_jam_icon") is not True:
            failed.append(CHECKS["no_jam_icon"])
        if "queue_clears" in checks and checks["queue_clears"] is not True:
            failed.append(CHECKS["queue_clears"])
        if failed:
            found["TIA_JUNCTION_CHECK_FAILED"] = ["人工核对未通过或未填写：" + "、".join(failed)]
    return {"violations": [(code, "；".join(texts)) for code, texts in found.items()],
            "warnings": [(code, "；".join(texts)) for code, texts in warnings.items()],
            "index": min(indexes, default=None), "loaded": loaded}


def review_problems(review: dict) -> list[tuple[str, str]]:
    """整份核对单共有的问题，与单个路口无关。"""
    problems = []
    if review["open_ends"]:
        problems.append(("TIA_JUNCTION_SCOPE_INCOMPLETE",
                         "影响范围没有走到头：" + "、".join(review["open_ends"][:5])))
    if len({sample["network"] for sample in review["samples"]}) > 1:
        problems.append(("TIA_JUNCTION_NETWORK_CHANGED", "取样之间路口相连道路有改动，请按当前路网重采"))
    return problems


def _number(value: Any, low: float = 0.0, high: float = math.inf) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _flows(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 4 and all(_number(v, 0.0, 100.0) for v in value)


def _ids(value: Any) -> bool:
    return (isinstance(value, list) and all(isinstance(v, str) and v for v in value)
            and len(value) == len(set(value)))


def validate_review(review: Any) -> dict:
    """核对结构与读数，不合格抛 ReviewError。文件里的 display_index、state 只供人看，不参与判定。"""
    def need(ok: bool, what: str) -> None:
        if not ok:
            raise ReviewError(f"核对单{what}")

    need(isinstance(review, dict) and review.get("schema_version") == 1 and review.get("kind") == KIND, "类型或版本不符")
    basis, samples, junctions = review.get("basis"), review.get("samples"), review.get("junctions")
    need(basis in ("approach", "segment"), " basis 无效")
    need(isinstance(samples, list) and bool(samples), "缺少取样记录")
    for sample in samples:
        need(isinstance(sample, dict) and type(sample.get("frame_index")) is int and sample["frame_index"] >= 0
             and all(isinstance(sample.get(k), str) and sample[k] for k in ("run_id", "network")) and aware_time(sample.get("sampled_at")), "取样记录无效")
    need(_ids(review.get("required_intersection_ids")) and bool(review["required_intersection_ids"]), "必需路口清单无效")
    need(_ids(review.get("pass_through_intersection_ids")), "途经路口清单无效")
    listed = [*review["required_intersection_ids"], *review["pass_through_intersection_ids"]]
    need(_ids(review.get("open_ends")), "缺少 open_ends")
    need(isinstance(junctions, list) and all(isinstance(j, dict) for j in junctions), "缺少路口读数")
    ids = [j.get("intersection_id") for j in junctions]
    need(_ids(ids) and _ids(listed) and set(listed) == set(ids), "路口读数与清单对不上，或编号重复")
    for junction in junctions:
        where = f"路口 {junction['intersection_id']} "
        readings = junction.get("readings")
        need(isinstance(readings, list) and len(readings) == len(samples), where + "读数次数与取样次数不同")
        for number, reading in enumerate(readings):
            need(isinstance(reading, dict) and reading.get("sample") == number, where + "取样序号无效")
            need(type(reading.get("jam_icon")) is bool and type(reading.get("deadlock")) is bool, where + "缺图标或锁死读数")
            node = reading.get("node_flow_by_period")
            need("node_flow_by_period" in reading and (node is None or _flows(node)), where + "路口内部车流无效")
            approaches = reading.get("approaches")
            need(isinstance(approaches, list) and bool(approaches), where + "缺相连路段读数")
            for a in approaches:
                need(isinstance(a, dict) and "flow_by_period" in a
                     and (a["flow_by_period"] is None or _flows(a["flow_by_period"])) and _number(a.get("volume"))
                     and _number(a.get("length_m"))
                     and all(isinstance(a.get(k), str) for k in ("prefab", "side"))
                     and (a.get("inbound_flow_by_period", 0) is None or _flows(a.get("inbound_flow_by_period")))
                     and (a.get("queue_m", -1) is None or _number(a.get("queue_m"))), where + "相连路段读数无效")
    return review


# ---------- 影响范围 ----------

def junction_id(position: dict) -> str:
    """实体编号读档后可能变化，跨次取样按坐标认路口。"""
    return "J" + "_".join(str(round(position[axis])) for axis in ("x", "z", "y"))


def _index_graph(road_graph: dict) -> tuple[dict[int, dict], dict[int, dict[tuple[int, int], dict]]]:
    nodes = {junction["node"]["index"]: junction for junction in road_graph["junctions"]}
    edges: dict[int, dict[tuple[int, int], dict]] = {}
    for road in road_graph["roads"]:
        for node in (road["startNode"], road["endNode"]):
            edges.setdefault(node, {})[cap._entity_key(road, "road")] = road
    return nodes, edges


def _is_junction(node: dict) -> bool:
    return node["roadsConnected"] >= 3 and not node["partOfBuilding"] and not node["outsideConnection"]


def _site_distance(road: dict, site: dict) -> float:
    points = sc.road_curve_points(road)
    slack = 0.0
    if points is None:
        # 旧桥没有控制点，只能按直线算；弯路按弧长与弦长之差放宽，宁可多列不漏列。
        points = [[road[end]["x"], road[end]["z"]] for end in ("start", "end")]
        chord = math.dist(*points)
        slack = math.sqrt(road["length"] ** 2 - chord ** 2) / 2 if road["length"] - chord > 1 else 0.0
    pieces = list(zip(points, points[1:]))
    if "radius" in site:
        return min(_dist_point_seg((site["x"], site["z"]), a, b) for a, b in pieces) - site["radius"] - slack
    return min(0.0 if polyline_intersects_polygon(points, polygon) else
               min(_segment_dist(a, b, c, d) for a, b in pieces for c, d in zip(polygon, polygon[1:] + polygon[:1]))
               for polygon in site.get("polygons") or [site["polygon"]]) - slack


def _locate(nodes: dict[int, dict], names: Iterable[str]) -> dict[str, int]:
    """按编号（坐标）在路网图里找路口，返回 {路口编号: 节点索引}。"""
    names = set(names)
    found = sorted((name, index) for name, index in ((junction_id(node["position"]), index)
                                                     for index, node in nodes.items() if _is_junction(node))
                   if name in names)
    unknown = names - {name for name, _ in found}
    if unknown:
        raise ReviewError("路网图里没有这些路口：" + "、".join(sorted(unknown)))
    if len(found) != len(names):
        raise ReviewError("清单内有两个路口坐标相同，无法区分")
    return dict(found)


def affected_junctions(road_graph: dict, site: dict, extra: Iterable[str] = ()) -> tuple[dict[str, int], set[str], list[str]]:
    """从地块旁的路段向外走，返回 ({路口编号: 节点索引}, 须逐个签字的编号, 没走到头的位置)。

    须签字的是地块旁道路两端的路口、每个方向第一个有车的路口，以及 extra；其余是途经的空路口。
    遇到有车的路口、外部连接或断头路，该方向停止。两路节点只是道路的分段点，不算道路的一端。
    """
    if len(site.get("polygons") or ()) > 1:
        # 分开走：一块地接通了，不能替另一块没接通的地作证。
        parts = [affected_junctions(road_graph, {"polygon": polygon}, extra) for polygon in site["polygons"]]
        found, signed, ends = zip(*parts)
        return ({name: index for part in found for name, index in part.items()}, set().union(*signed),
                list(dict.fromkeys(end for part in ends for end in part)))
    nodes, edges = _index_graph(road_graph)
    pending = [node for road in road_graph["roads"] if _site_distance(road, site) <= SITE_REACH_M
               for node in (road["startNode"], road["endNode"])]
    if not pending:
        raise ReviewError(f"地块 {SITE_REACH_M:.0f} m 内没有道路，无法确定受影响路口")
    seen: set[int] = set()
    signed: set[int] = set()
    passed: set[int] = set()
    beyond: list[int] = []
    open_ends: list[str] = []
    connected = False
    while pending or beyond:
        beside_site = bool(pending)
        index = pending.pop() if beside_site else beyond.pop()
        if index in seen:
            continue
        seen.add(index)
        node = nodes.get(index)
        if node is None:
            open_ends.append(f"节点 {index}")
            continue
        if node["outsideConnection"] or (node["roadsConnected"] == 1 and max(
                abs(node["position"]["x"]), abs(node["position"]["z"])) >= MAP_EDGE_M):
            connected = True
            continue
        # 建筑自带道路可能只搭在城市道路中段，连接数本来就多于端点数。
        if len(edges[index]) < node["roadsConnected"] and not node["partOfBuilding"]:
            open_ends.append(junction_id(node["position"]))
        onward = pending if beside_site else beyond
        if _is_junction(node):
            loaded = any((road.get("volume") or 0) >= MIN_VOLUME for road in edges[index].values())
            (signed if loaded or beside_site else passed).add(index)
            if loaded:
                connected = True
                continue
            onward = beyond
        onward.extend(end for road in edges[index].values() for end in (road["startNode"], road["endNode"]))
    if not connected and not open_ends:
        open_ends.append("整片路网没有接到任何有车的路口或外部连接")
    required = {junction_id(nodes[index]["position"]) for index in signed} | set(extra)
    if not required:
        raise ReviewError("影响范围内没有三岔以上的路口，无法用本方法取证")
    return _locate(nodes, required | {junction_id(nodes[index]["position"]) for index in passed}), required, open_ends


def network_fingerprint(roads: Iterable[dict]) -> str:
    rows = sorted([road["prefab"], *sorted([round(road[end][axis], 1) for axis in ("x", "y", "z")]
                                           for end in ("start", "end"))] for road in roads)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


# ---------- 取数 ----------

def _side(node: dict, road: dict) -> str:
    far = road["end"] if road["startNode"] == node["node"]["index"] else road["start"]
    bearing = math.degrees(math.atan2(far["x"] - node["position"]["x"], far["z"] - node["position"]["z"]))
    return ("北", "东北", "东", "东南", "南", "西南", "西", "西北")[round(bearing / 45) % 8]


def _approach_bearing(node: dict, road: dict) -> float | None:
    """Direction away from the junction along the observed near-end curve tangent."""
    controls = road.get("controls")
    if not isinstance(controls, list) or len(controls) != 6 or not sc.road_curve_points(road):
        return None
    at_start = road["startNode"] == node["node"]["index"]
    origin, other = (road["start"], road["end"]) if at_start else (road["end"], road["start"])
    near, far = ((controls[0], controls[2]), (controls[3], controls[5]))
    if not at_start:
        near, far = far, near
    for x, z in (near, far, (other["x"], other["z"])):
        dx, dz = x - origin["x"], z - origin["z"]
        if math.hypot(dx, dz) > EPS:
            return math.degrees(math.atan2(dx, dz)) % 360
    return None


def _queues(fetch: Callable[..., dict]) -> dict[tuple[int, int], float] | None:
    """各路段排队米数；只有候选桥有这个读数，读不到返回 None。"""
    try:
        facts = fetch("/city/facts", sections="traffic", lists="true", limit=5000)
    except cap.CaptureError:
        return None
    if facts.get("stalenessWarning"):
        raise ReviewError("读档后模拟还没跑够，排队读数可能是旧值；放开时间约 40 秒再暂停重采")
    section = (facts.get("sections") or {}).get("traffic") or {}
    rows = (section.get("data") or {}).get("queues")
    if not section.get("ok") or not rows or rows["truncated"]:
        return None
    return {cap._entity_key(row, "road"): row["queueMeters"] for row in rows["items"]}


def _segment_flows(fetch: Callable[..., dict], node: dict, roads: dict[tuple[int, int], dict]) -> dict:
    """旧桥回退：按路段中点落在圆内取数，再按实体对回相连路段。"""
    longest = max(road["length"] for road in roads.values())
    found: dict[tuple[int, int], dict] = {}
    # 圆心到路段中点一般不超过半长；弯路的参数中点可能更远，对不上时用全长再取一次。
    for radius in (longest / 2 + 1, longest + 1):
        # minVolume 必须为 0：默认值会滤掉完全堵死、交通量趋近 0 的路。
        page = fetch("/city/traffic", x=node["position"]["x"], z=node["position"]["z"], radius=radius,
                     limit=200, minVolume=0)
        found.update((cap._entity_key(road, "road"), road) for road in page["worstRoads"])
        if roads.keys() <= found.keys():
            return found
    raise ReviewError(f"路口 {junction_id(node['position'])} 有相连路段读不到车流，不补值")


def read_junctions(fetch: Callable[..., dict], road_graph: dict, junctions: dict[str, int]) -> tuple[dict[str, dict], str]:
    """读取各路口一次取样的读数，返回 ({路口编号: 读数}, basis)。桥不认识 junctions 参数时退回整段口径。"""
    nodes, edges = _index_graph(road_graph)
    queues = _queues(fetch)
    vehicles = fetch("/city/vehicles", limit=100)["deadlocks"]
    if vehicles["count"] > len(vehicles["items"]):
        raise ReviewError("锁死车队超过单次返回上限，无法逐路口核对；先治堵再重采")
    locked = {cap._entity_key(place, "entity") for item in vehicles["items"] for place in item["locations"]
              if place.get("entity")}
    basis = "approach"
    marked: set[tuple[int, int]] = set()
    readings = {}
    for name, index in junctions.items():
        node, roads = nodes[index], edges[index]
        key = cap._entity_key(node, "node")
        detail = None
        if basis == "approach":
            page = fetch("/city/traffic", junctions="true", x=node["position"]["x"], z=node["position"]["z"],
                         radius=5, junctionLimit=1000, limit=1, minVolume=0)
            if "junctions" in page:
                detail = next((j for j in page["junctions"]["items"] if cap._entity_key(j, "node") == key), None)
                if detail is None:
                    raise ReviewError(f"桥没有返回路口 {name} 的读数")
            else:
                basis = "segment"
                # 不带坐标才会返回全城的堵塞标记；按小圆取会漏掉相连路段远端的。
                page = fetch("/city/traffic", limit=1, minVolume=0)
                marked = {cap._entity_key(item, "owner") for item in page["bottlenecks"]["items"]}
        if detail is not None:
            rows = {cap._entity_key(a, "road"): a for a in detail["approaches"]}
            if rows.keys() != roads.keys():
                raise ReviewError(f"路口 {name} 的进口道与路网图对不上")
            jam = detail["jamIcon"] or any(a["jamIcon"] for a in rows.values())
        else:
            rows = _segment_flows(fetch, node, roads)
            jam = bool(marked & {key, *roads})
        approaches = []
        for road_key, road in roads.items():
            row = rows[road_key]
            approach = {
                "road": road["road"], "prefab": road["prefab"], "side": _side(node, road),
                    "length_m": row["length"], "volume": row["volume"], "flow_by_period": row.get("flowByPeriod"),
                "inbound_flow_by_period": row.get("inboundFlowByPeriod"),
                "queue_m": None if queues is None else queues.get(road_key, 0.0),
            }
            bearing = _approach_bearing(node, road)
            if bearing is not None:
                approach["bearing_degrees"] = bearing
            inbound = approach["inbound_flow_by_period"]
            flows = approach["flow_by_period"]
            approach.update(display_index=None if flows is None else r1(display_index(flows)),
                            inbound_index=None if inbound is None else r1(display_index(inbound)),
                            worst_period=None if flows is None else PERIOD_HOURS[flows.index(min(flows))],
                            state=_approach_state(approach, _index_floor(basis))[0])
            approaches.append(approach)
        readings[name] = {"node_flow_by_period": detail and detail.get("flowByPeriod"), "jam_icon": jam,
                          "deadlock": bool(locked & {key, *roads}), "approaches": approaches}
    return readings, basis


def take_sample(collector: cap.Collector, identity: dict, *, site: dict | None = None, extra: Iterable[str] = (),
                previous: dict | None = None, screenshot_dir: str = "") -> dict:
    """取一次样。previous 给出时追加到该核对单，沿用其地块与路口清单。"""
    state = cap._live_state(collector)
    graph = collector.road_graph()
    try:
        if previous is None:
            junctions, required, open_ends = affected_junctions(graph, site, extra)
        else:
            validate_review(previous)
            if any(previous.get(k) != identity[k] for k in ("save_id", "synthetic")):
                raise ReviewError("追加取样的存档与首次取样不同")
            # 车流会涨落，范围不重算；路网有没有改动由 network 指纹判断。
            site, open_ends = previous["site"], previous["open_ends"]
            required = set(previous["required_intersection_ids"])
            junctions = _locate(_index_graph(graph)[0], (j["intersection_id"] for j in previous["junctions"]))
        readings, basis = read_junctions(collector.get, graph, junctions)
    except (KeyError, TypeError) as exc:
        raise ReviewError(f"桥返回的结构与约定不符：{exc!r}") from exc
    frame = cap._frame(state)
    end_state = cap._live_state(collector)
    if type(frame) is not int or frame != cap._frame(end_state):
        raise ReviewError("取样期间模拟在推进，请先在游戏里暂停再重采")

    nodes, edges = _index_graph(graph)
    sample = {"run_id": identity["run_id"], "frame_index": frame,
              "sampled_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "game_datetime": (state.get("simulation") or {}).get("gameDateTime"),
              "network": network_fingerprint({k: road for index in junctions.values()
                                              for k, road in edges[index].items()}.values())}
    session = state.get("session") or {}
    end_session = end_state.get("session") or {}
    generation = session.get("loadGeneration")
    session_guid = session.get("sessionGuid")
    if (type(generation) is int and generation > 0 and isinstance(session_guid, str) and session_guid
            and type(end_session.get("loadGeneration")) is int and end_session["loadGeneration"] == generation
            and end_session.get("sessionGuid") == session_guid):
        sample.update(load_generation=generation, session_guid=session_guid)
        scene = session.get("nextTrafficScene")
        if isinstance(scene, str) and scene and end_session.get("nextTrafficScene") == scene:
            sample["native_traffic_scene"] = scene
    before = {j["intersection_id"]: j["readings"] for j in previous["junctions"]} if previous else {}
    samples = [*(previous["samples"] if previous else []), sample]
    if previous and previous["basis"] == "segment":
        basis = "segment"
    history = {name: [*before.get(name, []), {"sample": len(samples) - 1, **readings[name]}] for name in junctions}
    for name, rows in history.items():
        # 途经路口一旦实测有车，就不再是空路口。
        result = evaluate_junction(rows, samples, basis)
        if result["loaded"]:
            required.add(name)
    return validate_review({
        "schema_version": 1, "kind": KIND, "note": NOTE, **identity,
        "bridge_version": collector.get("/ping").get("version"), "basis": basis, "site": site,
        "required_intersection_ids": [name for name in junctions if name in required],
        "pass_through_intersection_ids": [name for name in junctions if name not in required],
        "open_ends": open_ends, "samples": samples,
        "junctions": [{
            "intersection_id": name, "position": nodes[index]["position"], "node": nodes[index]["node"],
            "traffic_lights": nodes[index]["trafficLights"], "roundabout": nodes[index]["roundabout"],
            "screenshot": f"{screenshot_dir}{name}.png",
            "readings": history[name],
        } for name, index in junctions.items()],
    })


# ---------- 转弯车流（只给治堵用，不进核对单） ----------


def _turn(came: float, leaves: float) -> str:
    """进口、出口都用从路口往外看的方位；相差约半圈是直行。"""
    turned = (leaves - came - 180) % 360
    return "直行" if turned <= 45 or turned >= 315 else "右转" if turned < 150 else "左转" if turned > 210 else "掉头"


def read_turns(fetch: Callable[..., dict], x: float, z: float) -> dict:
    """此刻路径经过该路口的车辆，按进口 × 出口计数。每条腿读一次“下一段去哪”，模拟不用停。"""
    graph = fetch("/city/road-graph", x=x, z=z, radius=250, limit=3000)
    found = [node for node in graph.get("junctions") or []
             if math.dist((node["position"]["x"], node["position"]["z"]), (x, z)) <= AT_M]
    if len(found) != 1:
        raise ReviewError(f"坐标 ({x:g},{z:g}) 周围 {AT_M:.0f} 米内要正好有一个路口，找到 {len(found)} 个")
    node = found[0]
    legs = {cap._entity_key(leg, "road"): leg for leg in node.get("approaches") or []}
    if len(legs) < 2:
        raise ReviewError("桥没有给出这个路口的各条进口，读不了转弯")
    sides = [("北", "东", "南", "西")[round(leg["bearing"] / 90) % 4] for leg in legs.values()]
    names = {key: side if sides.count(side) == 1 else f"{side}（{leg['bearing']:.0f}°）"
             for (key, leg), side in zip(legs.items(), sides)}
    turns, routed = [], {}
    for key, leg in legs.items():
        reading = fetch("/city/traffic-routes", index=key[0], version=key[1], limit=100)
        routed[names[key]] = _vehicles(reading["totals"].get("passing"))[0]
        for row in reading["goesTo"]:
            to = cap._entity_key(row, "entity")
            count, kinds = _vehicles(row)
            if to in legs and count:
                turns.append({"from": names[key], "to": names[to], "turn": _turn(leg["bearing"], legs[to]["bearing"]),
                              "count": count, "byKind": kinds})
    turns.sort(key=lambda row: -row["count"])
    total = sum(row["count"] for row in turns)
    for row in turns:
        row["share"] = round(row["count"] / total, 3)
    return {"ok": True, "status": "TURNS_READ", "node": node["node"], "position": node["position"],
            "trafficLights": node.get("trafficLights"), "vehicles": total, "turns": turns, "vehiclesUsingLeg": routed,
            "note": "此刻在路上、路径还要经过这个路口的车辆，不是日流量，也不是排队数（vehiclesUsingLeg 是双向合计）；不含行人和公交乘客，"
                    "已进到路口里面的车不算。各条腿先后读取，模拟在跑时相差几辆是正常的。样本少就隔一阵多读几次。"}


def _vehicles(tally: dict | None) -> tuple[int, dict[str, int]]:
    kinds = {kind: count for kind, count in ((tally or {}).get("byKind") or {}).items()
             if kind not in ("pedestrian", "transitPassenger")}
    return sum(kinds.values()), kinds


# ---------- 长队堵因（只给治堵用，不进核对单） ----------


def _grown(item: dict) -> bool:
    """划区自己长出来的楼：四类用途，名字以地块尺寸结尾。标志楼、开采中心和认不出的都按设施算。"""
    name = str(item.get("prefab"))
    return (item.get("kind") in ("residential", "commercial", "industrial", "office")
            and re.search(r"_\d+x\d+$", name) is not None and "Signature" not in name and "Hub" not in name)


def _snapshot_reader(snapshot: dict) -> Callable[..., dict]:
    """拿保存的完整快照顶替现场读数；车辆去向快照里没有。"""
    def fetch(path: str, **query: Any) -> dict:
        if path == "/city/vehicles":
            return snapshot["vehicles"]
        if path == "/city/road-graph":
            return snapshot["road_graph"]
        if path == "/city/buildings/near":
            return snapshot["buildings"]
        raise cap.CaptureError("快照里没有车辆去向")
    return fetch


def read_queues(fetch: Callable[..., dict], top: int) -> dict:
    """最长的几条队：队首在等什么，那段路两边有哪些楼，路上有多少货车正要去这些楼。"""
    heads = sorted(fetch("/city/vehicles", limit=100)["queueHeads"], key=lambda row: -row["vehiclesQueued"])
    queues = []
    for head in heads[:top]:
        place = head["location"]
        x, z = place["position"]["x"], place["position"]["z"]
        row = {"at": [round(x), round(z)], "queued": head["vehiclesQueued"], "headWaitingFor": head["headWaitingFor"],
               "headTypes": head["headVehicleTypes"], "heading": head.get("heading"), "road": place.get("prefab"),
               "entity": place.get("entity")}
        queues.append(row)
        if place["kind"] != "road":
            row["note"] = "队首在路口里或认不出路段，没有查两边的楼"
            continue
        key = cap._entity_key(place, "entity")
        page = fetch("/city/road-graph", x=x, z=z, radius=250, limit=3000, curves="true")
        for road, controls in zip(page["roads"], page.get("curves") or []):
            road["controls"] = controls
        road = next((road for road in page["roads"] if cap._entity_key(road, "road") == key), None)
        if road is None:
            row["note"] = "路网里找不到这段路，可能刚改过，重读一次"
            continue
        line = city_plan._road_points(road)
        reach = math.ceil(max(math.dist(end, (x, z)) for end in (line[0], line[-1])) + ROADSIDE_M + SITE_REACH_M)
        beside = []
        for item in fetch("/city/buildings/near", x=x, z=z, radius=reach, limit=300)["buildings"]:
            at, lot = item["position"], item.get("lotMeters") or {"width": 0, "depth": 0}
            gap = city_plan._nearest(line, (at["x"], at["z"]))[0] - min(lot["width"], lot["depth"]) / 2
            if gap <= ROADSIDE_M and not item.get("isSubBuilding"):
                beside.append({"entity": item["entity"], "prefab": item["prefab"], "at": [round(at["x"]), round(at["z"])],
                               "grown": _grown(item), "gap": round(gap)})
        try:
            routes = fetch("/city/traffic-routes", index=key[0], version=key[1], limit=100)
        except cap.CaptureError as exc:
            row["note"] = f"没有车辆去向：{exc}"
            beside.sort(key=lambda item: item["gap"])
        else:
            bound = {cap._entity_key(to, "entity"): to["byKind"].get("deliveryTruck", 0) for to in routes["destinations"]}
            row["trucksOnRoad"] = ((routes["totals"].get("passing") or {}).get("byKind") or {}).get("deliveryTruck", 0)
            for item in beside:
                item["trucksBound"] = bound.get(cap._entity_key(item, "entity"), 0)
            beside.sort(key=lambda item: (-item["trucksBound"], item["gap"]))
            row["trucksBoundBeside"] = sum(item["trucksBound"] for item in beside)
            if routes["destinationsTotal"] > len(routes["destinations"]):
                row["note"] = (f"目的地共 {routes['destinationsTotal']} 处，桥只列车最多的 {len(routes['destinations'])} 处，"
                               "没列到的楼按 0 计")
        row["besideTotal"], row["beside"] = len(beside), beside[:5]
    return {"ok": True, "status": "QUEUES_READ", "queuesListed": len(heads), "queues": queues,
            "note": "at 是队首那段路的中点，不是车停的位置，所以两边的楼按整段路找。heading 是队首行驶方向，0 北 90 东。"
                    "grown 为 true 是划区自长的楼，false 是设施、标志楼或认不出，不能当自长楼拆。trucksBound 是此刻路上"
                    "正要去这栋楼的货车，不是日流量；数多只说明它可能是堵因，拆前仍要核对实体。"}


# ---------- 汇总与核对单 ----------

def summarize(review: dict) -> dict:
    """机器判断汇总。有任何不过项就不交给人签字。"""
    results = {j["intersection_id"]: evaluate_junction(j["readings"], review["samples"], review["basis"])
               for j in review["junctions"]}
    problems = [{"code": code, "message": text} for code, text in review_problems(review)]
    warnings = []
    for name, result in results.items():
        for code, text in result["violations"]:
            problems.append({"code": code, "message": f"路口 {name}：{text}"})
        for code, text in result["warnings"]:
            warnings.append({"code": code, "message": f"路口 {name}：{text}"})
    return {"status": "BLOCKED" if problems else "READY_FOR_SIGNOFF", "problems": problems,
            "warnings": warnings, "results": results, "next_sample_from_frame": None}


def delegated_signature(review: dict, delegation: str, quote: str) -> dict:
    """市长授权代记时的签字栏：照实写代记和授权原话，不写成市长看过。"""
    if not re.search("代记|代签", quote) or not consultation.mandated(
            quote, REPO_ROOT / delegation, review["proposal_id"], review["save_id"]):
        raise ReviewError(f"{delegation} 里没有这句让代记的市长原话（要整句一致，委托书要属于本方案或同一存档），不能代记")
    return {"confirmed": True, "confirmed_by": DELEGATED,
            "evidence_ref": f"{delegation}：市长原话「{quote.strip()}」；依据 {review['samples'][-1]['sampled_at']} 那次取样的读数",
            "confirmed_at": datetime.now().astimezone().isoformat(timespec="seconds")}


def observation_template(review: dict, signature: dict) -> list[dict]:
    """逐路口记录。signature 是空签字栏时，待市长答复后由体检员填写。"""
    return [{"intersection_id": name, "source": "game_traffic_view", **signature,
             "checks": {"no_jam_icon": signature["confirmed"]}}
            for name in review["required_intersection_ids"]]


def render_sheet(review: dict, summary: dict, out: Path) -> str:
    esc = html.escape
    results = summary["results"]
    required, passed = set(review["required_intersection_ids"]), review["pass_through_intersection_ids"]
    ranked = sorted(review["junctions"], key=lambda j: (
        results[j["intersection_id"]]["index"] is None, results[j["intersection_id"]]["index"]))
    ready = summary["status"] == "READY_FOR_SIGNOFF"
    lowest = [j for j in ranked if results[j["intersection_id"]]["index"] is not None][:3]
    parts = [f"<p class=note>{esc(NOTE)}</p>",
             f"<p>存档 {esc(review['save_id'])} · 工单 {esc(review['wo_id'])} · 方案 {esc(review['proposal_id'])}"
             f" · 逐个签字 {len(required)} 个路口 · 途经空路口 {len(passed)} 个 · 取样 {len(review['samples'])} 次</p>",
             "<p>指数最低：" + ("；".join(f"{esc(j['intersection_id'])}（{r1(results[j['intersection_id']]['index'])}）"
                                     for j in lowest) or "未读到") + "</p>"]
    if review["basis"] == "segment":
        parts.append("<p class=note>当前桥不分行车方向，也读不到路口内部。游戏的路段颜色本来就是双向合计，单向拥堵看颜色看不出来，"
                     "可按现场需要观察排队能否清空。</p>")
    if summary["warnings"]:
        parts.append("<h2>参考提示</h2><ul>" + "".join(
            f"<li>{esc(warning['message'])}</li>" for warning in summary["warnings"]) + "</ul>")
    if ready:
        parts.append("<ol><li>打开信息视图 → 交通，确认“车流”已勾选。</li>"
                     "<li>按坐标找到路口，核对路口和相连道路有无交通堵塞、车辆互锁。</li>"
                     "<li>发现实际队列无法清空时，记下现场并签不通过。颜色、显示指数及补样时点供参考。</li></ol>")
    else:
        reasons = [p["message"] for p in summary["problems"]]
        parts.append("<h2>还不能签字</h2><ul>" + "".join(f"<li>{esc(r)}</li>" for r in reasons) + "</ul>")
    for junction in ranked:
        if junction["intersection_id"] not in required:
            continue
        name, result = junction["intersection_id"], results[junction["intersection_id"]]
        at = junction["position"]
        parts.append(f"<section><h2>{esc(name)}</h2><p>坐标 x {r1(at['x'])}，z {r1(at['z'])} · "
                     f"{'信号灯' if junction['traffic_lights'] else '无信号灯'}"
                     f"{' · 环岛' if junction['roundabout'] else ''}{'' if result['loaded'] else ' · 目前没有车'}</p>"
                     "<table><tr><th>方向<th>道路<th>指数<th>驶入指数<th>最差时段<th>排队 / 段长（米）</tr>")
        for a in junction["readings"][-1]["approaches"]:
            inbound = a["inbound_flow_by_period"]
            queue = "读不到" if a["queue_m"] is None else r1(a["queue_m"])
            flows = a["flow_by_period"]
            parts.append(f"<tr><td>{esc(a['side'])}<td>{esc(a['prefab'])}<td>{'—' if flows is None else r1(display_index(flows))}"
                         f"<td>{'—' if inbound is None else r1(display_index(inbound))}"
                         f"<td>{'—' if flows is None else str(PERIOD_HOURS[flows.index(min(flows))]) + ' 时'}"
                         f"<td>{queue} / {r1(a['length_m'])}</tr>")
        parts.append("</table>")
        picture = REPO_ROOT / junction["screenshot"]
        if picture.is_file():
            parts.append(f"<img alt='{esc(name)}' src='{esc(Path(os.path.relpath(picture, out.parent)).as_posix())}'>")
        if ready:
            parts.append(f"<ul class=sign><li>□ {esc(CHECKS['no_jam_icon'])}</li>"
                         "<li>□ 通畅　□ 不通过　签字：＿＿＿＿　时间：＿＿＿＿</li></ul>")
        parts.append("</section>")
    if passed:
        parts.append("<section><h2>途经的空路口</h2><p>这些路口没有车，已由机器核对图标和锁死，只需整体确认一次。</p>"
                     "<table><tr><th>路口<th>坐标 x, z<th>指数</tr>"
                     + "".join(f"<tr><td>{esc(j['intersection_id'])}<td>{r1(j['position']['x'])}, {r1(j['position']['z'])}"
                               f"<td>{'—' if results[j['intersection_id']]['index'] is None else r1(results[j['intersection_id']]['index'])}</tr>"
                               for j in ranked if j["intersection_id"] not in required) + "</table>")
        if ready:
            parts.append("<ul class=sign><li>□ 整体确认，路上确实空着　签字：＿＿＿＿　时间：＿＿＿＿</li></ul>")
        parts.append("</section>")
    return ("<!DOCTYPE html><html lang=zh-CN><meta charset=utf-8><title>路口通畅核对单</title><style>"
            "body{font:15px/1.6 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px}"
            "table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:4px 10px;text-align:left}"
            "section{border-top:2px solid #888;margin-top:24px}img{max-width:100%}.note{background:#fff3cd;padding:8px}"
            ".sign{list-style:none;padding:0}</style><h1>路口通畅核对单</h1>" + "".join(parts) + "</html>\n")


# ---------- 命令行 ----------

def _parse_site(args: argparse.Namespace) -> dict:
    if args.plan:
        plan = city_plan.load_plan(args.plan)
        if plan["proposal_id"] != args.proposal_id:
            raise ReviewError(f"方案文件是 {plan['proposal_id']}，与 --proposal-id 不一致")
        rects = [zone["rect"] for zone in city_plan.tia_zones(plan, args.phase)]
        if not rects:
            raise ReviewError(f"方案第 {args.phase} 期没有高密分区；地标、枢纽等设施请用 --site 或 --site-polygon 指定地块")
        return {"polygons": [[[x0, z0], [x1, z0], [x1, z1], [x0, z1]] for x0, z0, x1, z1 in rects]}
    try:
        if args.site is not None:
            x, z, radius = (float(v) for v in args.site.split(","))
            if not all(map(math.isfinite, (x, z, radius))) or radius <= 0:
                raise ValueError
            return {"x": x, "z": z, "radius": radius}
        polygon = [point(p) for p in load_json(args.site_polygon)]
        if len(polygon) < 3 or None in polygon:
            raise ValueError
        return {"polygon": [list(p) for p in polygon]}
    except (ValueError, TypeError, OSError) as exc:
        raise ReviewError("地块须为“x,z,半径”，或至少 3 个 [x, z] 顶点的 JSON 数组文件") from exc


def _sample(args: argparse.Namespace) -> dict:
    out = Path(args.out or args.append or DEFAULT_OUT).resolve()
    pictures = out.parent / "junctions"
    if pictures.is_relative_to(REPO_ROOT):
        pictures = pictures.relative_to(REPO_ROOT)
    identity = {"save_id": args.save_id, "run_id": args.run_id, "synthetic": False, "revision": args.revision,
                "wo_id": args.wo_id, "proposal_id": args.proposal_id}
    review = take_sample(cap.Collector(), identity, site=None if args.append else _parse_site(args),
                         extra=args.add_junction, previous=load_json(args.append) if args.append else None,
                         screenshot_dir=pictures.as_posix() + "/")
    dump_json(review, str(out))
    summary = summarize(review)
    return {"ok": summary["status"] != "BLOCKED", "status": summary["status"], "file": str(out),
            "basis": review["basis"], "intersection_ids": review["required_intersection_ids"],
            "pass_through_count": len(review["pass_through_intersection_ids"]),
            "problems": summary["problems"], "warnings": summary["warnings"],
            "next_sample_from_frame": summary["next_sample_from_frame"]}


def _turns(args: argparse.Namespace) -> dict:
    try:
        x, z = (float(part) for part in args.at.split(","))
    except ValueError:
        raise ReviewError("--at 要写成 x,z，负数写成 --at=x,z") from None
    try:
        result = read_turns(cap.Collector().get, x, z)
    except (KeyError, TypeError) as exc:
        raise ReviewError(f"桥返回的结构与约定不符：{exc!r}") from exc
    if args.out:
        dump_json(result, args.out)
    return result


def _queue_causes(args: argparse.Namespace) -> dict:
    fetch = _snapshot_reader(load_json(args.snapshot)) if args.snapshot else cap.Collector().get
    try:
        result = read_queues(fetch, args.top)
    except (KeyError, TypeError) as exc:
        raise ReviewError(f"读数的结构与约定不符：{exc!r}") from exc
    if args.out:
        dump_json(result, args.out)
    return result


def _sheet(args: argparse.Namespace) -> dict:
    data = Path(args.input).read_bytes()
    review = validate_review(json.loads(data))
    signature = ({"confirmed": False, "confirmed_by": "", "confirmed_at": "", "evidence_ref": ""}
                 if args.delegation is None else delegated_signature(review, args.delegation, args.quote))
    summary = summarize(review)
    out = Path(args.out or Path(args.input).with_suffix(".html")).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_sheet(review, summary, out), encoding="utf-8")
    ready = summary["status"] == "READY_FOR_SIGNOFF"
    receipt = {"ok": ready, "status": summary["status"], "file": str(out), "problems": summary["problems"],
               "warnings": summary["warnings"]}
    if ready:
        receipt["junction_review"] = {"path": args.input, "sha256": hashlib.sha256(data).hexdigest()}
        receipt["observations"] = observation_template(review, signature)
        if review["pass_through_intersection_ids"]:
            receipt["pass_through_confirmed"] = signature
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="路口通畅核实：取样与市长核对单。" + NOTE)
    commands = ap.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("sample", help="只读取样，可用 --append 补充同路网读数")
    where = sample.add_mutually_exclusive_group(required=True)
    where.add_argument("--site", help="地块“x,z,半径”；x 为负时写成 --site=-100,20,30")
    where.add_argument("--site-polygon", help="地块多边形 JSON 文件，[[x, z], ...]")
    where.add_argument("--plan", help="总规文件；与 --phase 合用，取该期全部高密分区作为地块")
    where.add_argument("--append", help="已有的首次取样文件，沿用其地块和路口清单")
    sample.add_argument("--phase", type=int, help="--plan 的分期号")
    sample.add_argument("--add-junction", action="append", default=[], help="在自动清单之外追加的路口编号，可重复")
    for name in ("--save-id", "--run-id", "--wo-id", "--proposal-id"):
        sample.add_argument(name, required=True, type=clean_id)
    sample.add_argument("--revision", required=True, type=int)
    sample.add_argument("--out", help="输出文件；缺省写回 --append 文件或 logs/snapshot/junction_review.json")
    sheet = commands.add_parser("sheet", help="生成市长核对单网页")
    sheet.add_argument("--input", default=str(DEFAULT_OUT))
    sheet.add_argument("--out", help="缺省与输入同名，扩展名 .html")
    sheet.add_argument("--delegation", help="市长授权代记时，登记授权原话的委托文件；与 --quote 合用")
    sheet.add_argument("--quote", help="委托文件里的市长授权原话，整句照抄。整张单没有堵塞标记和死锁才会填好代记")
    turns = commands.add_parser("turns", help="只读：某个路口此刻各进口去各出口的车辆数，不用工单，不停模拟")
    turns.add_argument("--at", required=True, help="路口坐标 x,z；x 为负时写成 --at=-100,20")
    turns.add_argument("--out", help="另存一份 JSON")
    queues = commands.add_parser("queues", help="只读：全城最长的几条队，队首在等什么，路边哪些楼在招货车；不用工单，不停模拟")
    queues.add_argument("--top", type=int, choices=range(1, 21), default=5, metavar="1-20", help="列几条，默认 5")
    queues.add_argument("--snapshot", help="改用保存的完整快照，不读现场；快照里没有车辆去向")
    queues.add_argument("--out", help="另存一份 JSON")
    args = ap.parse_args(argv)
    if args.command == "sample" and (args.revision < 1 or not all(
            (args.save_id, args.run_id, args.wo_id, args.proposal_id))):
        ap.error("身份与工单参数不能为空，--revision 须为正整数")
    if args.command == "sample" and bool(args.plan) != (args.phase is not None):
        ap.error("--plan 与 --phase 须一起给出")
    if args.command == "sheet" and (args.delegation is None) != (args.quote is None):
        ap.error("--delegation 与 --quote 须一起给出")
    try:
        receipt = {"sample": _sample, "sheet": _sheet, "turns": _turns, "queues": _queue_causes}[args.command](args)
    except cap.BridgeUnavailable as exc:
        receipt = {"ok": False, "status": "BRIDGE_OFFLINE", "error": str(exc)}
    except bridge_guard.BridgeGuardError as exc:
        receipt = {"ok": False, "status": exc.code, "error": str(exc)}
    except (cap.CaptureError, ValueError, OSError) as exc:
        receipt = {"ok": False, "status": "REVIEW_FAILED", "error": str(exc)}
    dump_json(receipt)
    return 0 if receipt["ok"] else 2 if "error" in receipt else 1


if __name__ == "__main__":
    raise SystemExit(main())
