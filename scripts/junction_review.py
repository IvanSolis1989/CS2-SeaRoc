#!/usr/bin/env python3
"""junction_review.py — 路口通畅核实：取样、机器判断、生成市长核对单（TIA 第二种证据）。

依据游戏显示指数与堵塞图标判断当前通畅，不是 v/c，也不表示剩余通行能力。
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
import stat
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import capture_snapshot as cap  # noqa: E402
import city_plan  # noqa: E402
import city_facts  # noqa: E402
import local_traffic_observe as local  # noqa: E402
import pilot_continuity as pc  # noqa: E402
import sim_hold  # noqa: E402
import source_contract as sc  # noqa: E402
import work_order_lock  # noqa: E402
from _common import (REPO_ROOT, clean_id, dump_json, load_json, point, polyline_intersects_polygon,  # noqa: E402
                     r1)
from audit_city_systems import _dist_point_seg, _segment_dist  # noqa: E402

DEFAULT_OUT = REPO_ROOT / "logs" / "snapshot" / "junction_review.json"
KIND = "tia_junction_review"
PREFLIGHT_KIND = "tia_junction_preflight"
NOTE = "依据游戏显示指数与堵塞图标判断当前通畅，不是 v/c，也不表示剩余通行能力。"

MIN_INDEX = 50.0            # 游戏交通配色的中点，也是桥 below50Percent 的分界
MIN_INBOUND_INDEX = 25.0    # 桥 below25Percent 的分界。50 线是双向混算的配色中点，驶入方向含红灯等待，不能照用
ROUNDING = 0.5              # 整段口径的车流已取整，真值最多低这么多
MIN_VOLUME = 1.0            # 桥 /city/traffic 的 minVolume 默认值：低于它算没车
QUEUE_RATIO = 0.8           # 与 audit_road_hierarchy 的短路段回溢线相同
FRAMES_PER_DAY = 262144     # TimeSystem.kTicksPerDay
SITE_REACH_M = 48.0         # 最大可生长地块 6 格 × 8 m
MAP_EDGE_M = 7168.0 - 64    # 旧桥的 outsideConnection 恒为 false，贴着地图边的路头按外部连接认
PERIOD_HOURS = (0, 6, 12, 18)
CHECKS = {"no_jam_icon": "路口和相连道路都没有“交通堵塞”图标",
          "colors_match_sheet": "画面颜色与核对单的指数相符",
          "queue_clears": "最差时段逐个进口看 3 次放行，每个进口的排队每次都能清空"}
EPS = 1e-9
FileVersion = tuple[tuple[int, ...], bytes]


class ReviewError(ValueError):
    """核对单或桥读数不完整、对不上；不补值，直接报错。"""


class BriefError(ReviewError):
    def __init__(self, code: str, reason: Any, observation: dict | None = None) -> None:
        super().__init__(str(reason))
        self.code, self.reason, self.observation = code, reason, observation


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


def _approach_state(approach: dict, floor: float) -> tuple[str, float]:
    both = display_index(approach["flow_by_period"])
    flow = approach.get("inbound_flow_by_period")
    inbound = both if flow is None else display_index(flow)
    index = min(both, inbound)
    if approach["volume"] < MIN_VOLUME:
        # 没有车时引擎给 100%；没有交通量却偏低，是有车停在那里不动。
        return ("STUCK" if index < floor - EPS else "NO_LOAD"), index
    if both < floor - EPS or inbound < MIN_INBOUND_INDEX - EPS:
        return "CONGESTED", index
    return ("SLOW_INBOUND" if inbound < MIN_INDEX - EPS else "OK"), index


def evaluate_junction(readings: list[dict], samples: list[dict], basis: str, checks: dict | None = None) -> dict:
    """按原始四时段判定一个路口。checks 为 None 时只做机器判断。

    返回 {"violations": [(错误码, 说明)], "queue_check": 是否须人看排队, "index": 最低指数, "loaded": 是否有车}。
    """
    found: dict[str, list[str]] = {}
    loaded = queue_check = False
    worst = 100.0
    floor = _index_floor(basis)
    for number, reading in enumerate(readings, 1):
        def fail(code: str, text: str, number: int = number) -> None:
            found.setdefault(code, []).append(f"第 {number} 次取样{text}")

        busy = reading.get("node_volume", 0) >= MIN_VOLUME
        for approach in reading["approaches"]:
            state, index = _approach_state(approach, floor)
            has_cars = approach["volume"] >= MIN_VOLUME
            busy |= has_cars
            worst = min(worst, index)
            name = f"{approach['side']}侧 {approach['prefab']}"
            if state == "CONGESTED":
                fail("TIA_JUNCTION_INDEX_LOW", f"{name} 指数 {r1(index)} 过低（双向须 ≥{floor:g}，驶入须 ≥{MIN_INBOUND_INDEX:g}）")
            elif state == "STUCK":
                fail("TIA_JUNCTION_STUCK", f"{name} 没有交通量，指数却只有 {r1(index)}")
            queue = approach["queue_m"]
            # 读不到排队不等于没有排队，整段口径又看不出单向拥堵：有车就交给人看。
            queue_check |= (state == "SLOW_INBOUND" or has_cars and (queue is None or basis == "segment")
                            or queue is not None and queue > QUEUE_RATIO * approach["length_m"])
        loaded |= busy
        if reading["node_flow_by_period"] is not None:
            index = display_index(reading["node_flow_by_period"])
            worst = min(worst, index)
            if index < floor - EPS:
                fail("TIA_JUNCTION_INDEX_LOW" if busy else "TIA_JUNCTION_STUCK", f"路口内部指数 {r1(index)} < {floor:g}")
        if reading["jam_icon"]:
            fail("TIA_JUNCTION_JAM_ICON", "有交通堵塞标记")
        if reading["deadlock"]:
            fail("TIA_JUNCTION_DEADLOCK", "有车辆互相锁死")
    if loaded and samples[-1]["frame_index"] - samples[0]["frame_index"] < FRAMES_PER_DAY:
        found["TIA_JUNCTION_SAMPLES_INSUFFICIENT"] = [f"有车的路口须取两次样，间隔至少 {FRAMES_PER_DAY} 帧（1 游戏日）"]
    if checks is not None:
        required = [key for key in CHECKS if key != "queue_clears" or queue_check]
        failed = [key for key in CHECKS if (key in required or key in checks) and checks.get(key) is not True]
        if failed:
            found["TIA_JUNCTION_CHECK_FAILED"] = ["人工核对未通过或未填写：" + "、".join(CHECKS[k] for k in failed)]
    return {"violations": [(code, "；".join(texts)) for code, texts in found.items()],
            "queue_check": queue_check, "index": worst, "loaded": loaded}


def review_problems(review: dict) -> list[tuple[str, str]]:
    """整份核对单共有的问题，与单个路口无关。"""
    problems = []
    if review["open_ends"]:
        problems.append(("TIA_JUNCTION_SCOPE_INCOMPLETE",
                         "影响范围没有走到头：" + "、".join(review["open_ends"][:5])))
    if len({sample["network"] for sample in review["samples"]}) > 1:
        problems.append(("TIA_JUNCTION_NETWORK_CHANGED", "两次取样之间路口相连道路有改动，须重新取两次样"))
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
            node = reading.get("node_flow_by_period", 0)
            need(_flows(node) or node is None and basis == "segment", where + "路口内部车流无效")
            if "node_volume" in reading:
                need(_number(reading["node_volume"]), where + "路口内部交通量无效")
            approaches = reading.get("approaches")
            need(isinstance(approaches, list) and bool(approaches), where + "缺相连路段读数")
            for a in approaches:
                need(isinstance(a, dict) and _flows(a.get("flow_by_period")) and _number(a.get("volume"))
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


def affected_junctions(road_graph: dict, site: dict, extra: Iterable[str] = (), *,
                       route_nodes: set[int] | None = None) -> tuple[dict[str, int], set[str], list[str]]:
    """从地块旁的路段向外走，返回 ({路口编号: 节点索引}, 须逐个签字的编号, 没走到头的位置)。

    须签字的是地块旁道路两端的路口、每个方向第一个有车的路口，以及 extra；其余是途经的空路口。
    遇到有车的路口、外部连接或断头路，该方向停止。两路节点只是道路的分段点，不算道路的一端。
    """
    if len(site.get("polygons") or ()) > 1:
        # 分开走：一块地接通了，不能替另一块没接通的地作证。
        parts = [affected_junctions(road_graph, {"polygon": polygon}, extra, route_nodes=route_nodes)
                 for polygon in site["polygons"]]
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
        if route_nodes is not None:
            route_nodes.add(index)
        node = nodes.get(index)
        if node is None:
            open_ends.append(f"节点 {index}")
            continue
        if node["outsideConnection"] or (node["roadsConnected"] == 1 and max(
                abs(node["position"]["x"]), abs(node["position"]["z"])) >= MAP_EDGE_M):
            connected = True
            continue
        # 建筑自带道路可能只搭在城市道路中段，连接数本来就多于端点数。
        if (len(edges[index]) != node["roadsConnected"] if route_nodes is not None else
                len(edges[index]) < node["roadsConnected"]) and not node["partOfBuilding"]:
            open_ends.append(junction_id(node["position"]))
        onward = pending if beside_site else beyond
        if _is_junction(node):
            if route_nodes is not None and any(not _number(road.get("volume")) for road in edges[index].values()):
                raise ReviewError(f"路口 {junction_id(node['position'])} 缺确定影响范围用的道路交通量")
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


def _strict_network(nodes: dict, edges: dict, route: list[int]) -> str:
    if any(index not in nodes or index not in edges for index in route):
        raise BriefError("TIA_JUNCTION_NETWORK_CHANGED", "首次取样的路网节点已无法定位")
    roads = {key: road for index in route for key, road in edges[index].items()}
    topology = [
        [[index, nodes[index]["node"], nodes[index]["position"], nodes[index]["trafficLights"],
          nodes[index]["roundabout"], nodes[index]["outsideConnection"], nodes[index].get("control")]
         for index in route],
        [[key, road["prefab"], road["startNode"], road["endNode"], road["start"], road["end"],
          road["length"], road.get("controls")] for key, road in sorted(roads.items())],
    ]
    return hashlib.sha256(json.dumps(topology, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


# ---------- 取数 ----------

def _side(node: dict, road: dict) -> str:
    far = road["end"] if road["startNode"] == node["node"]["index"] else road["start"]
    bearing = math.degrees(math.atan2(far["x"] - node["position"]["x"], far["z"] - node["position"]["z"]))
    return ("北", "东北", "东", "东南", "南", "西南", "西", "西北")[round(bearing / 45) % 8]


def _fact_rows(block: Any, label: str) -> list[dict]:
    items = block.get("items") if isinstance(block, dict) else None
    if (not isinstance(items, list) or any(not isinstance(row, dict) for row in items)
            or block.get("truncated") is not False
            or any(type(block.get(key)) is not int or block[key] != len(items) for key in ("returned", "totalMatches"))):
        raise ReviewError(f"{label} 原生明细不完整或被截断")
    return items


def _native_rows(rows: list[dict], field: str, label: str) -> dict[tuple[int, int], dict]:
    by_ref = {}
    for row in rows:
        ref = row.get(field)
        if (not isinstance(ref, dict) or any(type(ref.get(k)) is not int or ref[k] <= 0 for k in ("index", "version"))):
            raise ReviewError(f"{label} 缺 {field} 实体身份")
        key = ref["index"], ref["version"]
        if key in by_ref:
            raise ReviewError(f"{label} 重复实体 {key[0]}:{key[1]}")
        by_ref[key] = row
    return by_ref


def _queues(fetch: Callable[..., dict], strict_scene: dict | None = None) -> dict[tuple[int, int], float] | None:
    """各路段排队米数；只有候选桥有这个读数，读不到返回 None。"""
    try:
        facts = fetch("/city/facts", sections="traffic", lists="true", limit=5000)
    except cap.CaptureError:
        if strict_scene is not None:
            raise
        return None
    if strict_scene is not None:
        if (facts.get("cityName") != strict_scene["city_name"] or type(facts.get("frameIndex")) is not int
                or facts["frameIndex"] != strict_scene["frame"] or facts.get("simulationPaused") is not True
                or "stalenessWarning" not in facts or facts["stalenessWarning"] is not None
                or city_facts.validate_block(facts)):
            raise ReviewError("排队事实缺少同城、同暂停帧的新鲜证据")
        traffic = city_facts.sections({city_facts.BLOCK: facts}).get("traffic", {})
        rows = _native_rows(_fact_rows(traffic.get("queues"), "排队"), "road", "排队")
        count = traffic.get("roadsWithQueue")
        if type(count) is not int or count != len(rows) or any(not _number(row.get("queueMeters")) for row in rows.values()):
            raise ReviewError("排队事实计数或长度无效")
        # 桥仅枚举队列；只有完整列表才可将缺席道路解释为该帧没有队列。
        return {key: row["queueMeters"] for key, row in rows.items()}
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


def _strict_approaches(detail: dict, node: dict, roads: dict[tuple[int, int], dict], name: str) -> dict:
    approaches = detail.get("approaches")
    if (not _flows(detail.get("flowByPeriod")) or not _number(detail.get("volume"))
            or type(detail.get("jamIcon")) is not bool or type(detail.get("roadsConnected")) is not int
            or detail["roadsConnected"] != node["roadsConnected"] or detail["roadsConnected"] != len(roads)
            or not isinstance(approaches, list) or any(not isinstance(row, dict) for row in approaches)):
        raise ReviewError(f"路口 {name} 缺原生路口读数或相连道路未采全")
    rows = _native_rows(approaches, "road", f"路口 {name} 的进口道")
    if rows.keys() != roads.keys():
        raise ReviewError(f"路口 {name} 的进口道与路网图对不上")
    for key, row in rows.items():
        inbound = row.get("inboundLanes")
        if (not _number(row.get("length"), EPS) or not _number(row.get("volume")) or not _flows(row.get("flowByPeriod"))
                or type(row.get("jamIcon")) is not bool or type(inbound) is not int or inbound < 0
                or row.get("nodeIsEnd") is not (roads[key]["endNode"] == node["node"]["index"])
                or "inboundFlowByPeriod" not in row
                or (not _flows(row["inboundFlowByPeriod"]) if inbound else row["inboundFlowByPeriod"] is not None)):
            raise ReviewError(f"路口 {name} 的道路 {key[0]}:{key[1]} 缺有效驶入方向、车流、长度、交通量或图标")
    return rows


def read_junctions(fetch: Callable[..., dict], road_graph: dict, junctions: dict[str, int], *,
                   strict_scene: dict | None = None) -> tuple[dict[str, dict], str]:
    """读取各路口一次取样的读数，返回 ({路口编号: 读数}, basis)。桥不认识 junctions 参数时退回整段口径。"""
    nodes, edges = _index_graph(road_graph)
    queues = _queues(fetch, strict_scene)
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
            if strict_scene is not None:
                details = _native_rows(_fact_rows(page.get("junctions"), f"路口 {name}"), "node", f"路口 {name}")
                detail = details.get(key)
                if detail is None:
                    raise ReviewError(f"桥没有返回路口 {name} 的原生逐进口读数")
            elif "junctions" in page:
                detail = next((j for j in page["junctions"]["items"] if cap._entity_key(j, "node") == key), None)
                if detail is None:
                    raise ReviewError(f"桥没有返回路口 {name} 的读数")
            else:
                basis = "segment"
                # 不带坐标才会返回全城的堵塞标记；按小圆取会漏掉相连路段远端的。
                page = fetch("/city/traffic", limit=1, minVolume=0)
                marked = {cap._entity_key(item, "owner") for item in page["bottlenecks"]["items"]}
        if detail is not None:
            rows = (_strict_approaches(detail, node, roads, name) if strict_scene is not None
                    else {cap._entity_key(a, "road"): a for a in detail["approaches"]})
            if rows.keys() != roads.keys():
                raise ReviewError(f"路口 {name} 的进口道与路网图对不上")
            if any(a["inboundLanes"] and a["inboundFlowByPeriod"] is None for a in rows.values()):
                raise ReviewError(f"路口 {name} 有驶入车道却没有驶入方向车流")
            jam = detail["jamIcon"] or any(a["jamIcon"] for a in rows.values())
        else:
            rows = _segment_flows(fetch, node, roads)
            jam = bool(marked & {key, *roads})
        approaches = []
        for road_key, road in roads.items():
            row = rows[road_key]
            approach = {
                "road": road["road"], "prefab": road["prefab"], "side": _side(node, road),
                "length_m": row["length"], "volume": row["volume"], "flow_by_period": row["flowByPeriod"],
                "inbound_flow_by_period": row.get("inboundFlowByPeriod"),
                "queue_m": None if queues is None else queues.get(road_key, 0.0),
            }
            inbound = approach["inbound_flow_by_period"]
            flows = approach["flow_by_period"]
            approach.update(display_index=r1(display_index(flows)),
                            inbound_index=None if inbound is None else r1(display_index(inbound)),
                            worst_period=PERIOD_HOURS[flows.index(min(flows))], state=_approach_state(approach, _index_floor(basis))[0])
            if strict_scene is not None:
                approach.update(node_is_end=row["nodeIsEnd"], inbound_lanes=row["inboundLanes"], jam_icon=row["jamIcon"])
            approaches.append(approach)
        reading = {"node_flow_by_period": detail and detail["flowByPeriod"], "jam_icon": jam,
                   "deadlock": bool(locked & {key, *roads}), "approaches": approaches}
        if strict_scene is not None:
            reading.update(node_volume=detail["volume"], node_jam_icon=detail["jamIcon"], roads_connected=detail["roadsConnected"])
        readings[name] = reading
    return readings, basis


def take_sample(collector: cap.Collector, identity: dict, *, site: dict | None = None, extra: Iterable[str] = (),
                previous: dict | None = None, screenshot_dir: str = "", strict_scene: dict | None = None,
                continuity_nodes: Iterable[pc.Ref] = ()) -> dict:
    """取一次样。previous 给出时追加到该核对单，沿用其地块与路口清单。"""
    state = cap._live_state(collector)
    graph = collector.road_graph()
    nodes, edges = _index_graph(graph)
    route_nodes = set() if strict_scene is not None else None
    continuity = []
    try:
        if continuity_nodes:
            if strict_scene is None or previous is not None:
                raise BriefError(pc.ContinuityError.code, "二度节点只用于首次原帧前置取样")
            continuity = pc.read_nodes(collector.get, continuity_nodes)
            covered, _ = pc.verify(continuity, nodes, edges, strict_scene, expected=continuity_nodes)
            route_nodes.update(covered)
        if previous is None:
            junctions, required, open_ends = affected_junctions(graph, site, extra, route_nodes=route_nodes)
        else:
            validate_review(previous)
            if any(previous.get(k) != identity[k] for k in ("save_id", "synthetic")):
                raise ReviewError("追加取样的存档与首次取样不同")
            # 车流会涨落，范围不重算；路网有没有改动由 network 指纹判断。
            site, open_ends = previous["site"], previous["open_ends"]
            required = set(previous["required_intersection_ids"])
            junctions = _locate(_index_graph(graph)[0], (j["intersection_id"] for j in previous["junctions"]))
        readings, basis = read_junctions(collector.get, graph, junctions, strict_scene=strict_scene)
    except (KeyError, TypeError) as exc:
        raise ReviewError(f"桥返回的结构与约定不符：{exc!r}") from exc
    frame = cap._frame(state)
    if type(frame) is not int or frame != cap._frame(cap._live_state(collector)):
        raise ReviewError("取样期间模拟在推进，请先在游戏里暂停再重采")

    sample = {"run_id": identity["run_id"], "frame_index": frame,
              "sampled_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "game_datetime": (state.get("simulation") or {}).get("gameDateTime"),
              "network": network_fingerprint({k: road for index in junctions.values()
                                              for k, road in edges[index].items()}.values())}
    if strict_scene is not None:
        if previous is None:
            route = sorted(route_nodes | set(junctions.values()))
        else:
            original = set(previous["samples"][0]["route_nodes"])
            # Newly connected site roads can introduce a direction even outside the first route.
            adjacent = {road[end] for road in graph["roads"] if _site_distance(road, site) <= SITE_REACH_M
                        for end in ("startNode", "endNode")}
            route = sorted(original | adjacent)
        sample["network"] = _strict_network(nodes, edges, route)
        sample["route_nodes"] = route
        sample["scene"] = strict_scene
        sample["revision"] = identity["revision"]
        if continuity:
            sample[pc.FIELD] = continuity
    before = {j["intersection_id"]: j["readings"] for j in previous["junctions"]} if previous else {}
    samples = [*(previous["samples"] if previous else []), sample]
    if previous and previous["basis"] == "segment":
        basis = "segment"
    history = {name: [*before.get(name, []), {"sample": len(samples) - 1, **readings[name]}] for name in junctions}
    for name, rows in history.items():
        # 途经路口一旦有车或有排队，就不再是空路口，须单独签字。
        result = evaluate_junction(rows, samples, basis)
        if result["loaded"] or result["queue_check"]:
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


# ---------- 汇总与核对单 ----------

def summarize(review: dict) -> dict:
    """机器判断汇总。有任何不过项就不交给人签字。"""
    results = {j["intersection_id"]: evaluate_junction(j["readings"], review["samples"], review["basis"])
               for j in review["junctions"]}
    problems = [{"code": code, "message": text} for code, text in review_problems(review)]
    waiting = False
    for name, result in results.items():
        for code, text in result["violations"]:
            if code == "TIA_JUNCTION_SAMPLES_INSUFFICIENT":
                waiting = True
            else:
                problems.append({"code": code, "message": f"路口 {name}：{text}"})
    status = "BLOCKED" if problems else "NEEDS_SECOND_SAMPLE" if waiting else "READY_FOR_SIGNOFF"
    return {"status": status, "problems": problems, "results": results,
            "next_sample_from_frame": review["samples"][0]["frame_index"] + FRAMES_PER_DAY if waiting else None}


def observation_template(review: dict, results: dict[str, dict]) -> list[dict]:
    """待市长答复后由体检员填写的记录，默认全部未确认。"""
    return [{"intersection_id": name, "source": "game_traffic_view", "confirmed": False, "confirmed_by": "",
             "confirmed_at": "", "evidence_ref": "",
             "checks": {key: False for key in CHECKS if key != "queue_clears" or results[name]["queue_check"]}}
            for name in review["required_intersection_ids"]]


def render_sheet(review: dict, summary: dict, out: Path) -> str:
    esc = html.escape
    results = summary["results"]
    required, passed = set(review["required_intersection_ids"]), review["pass_through_intersection_ids"]
    ranked = sorted(review["junctions"], key=lambda j: results[j["intersection_id"]]["index"])
    ready = summary["status"] == "READY_FOR_SIGNOFF"
    watch = [name for name, result in results.items() if result["queue_check"]]
    parts = [f"<p class=note>{esc(NOTE)}</p>",
             f"<p>存档 {esc(review['save_id'])} · 工单 {esc(review['wo_id'])} · 方案 {esc(review['proposal_id'])}"
             f" · 逐个签字 {len(required)} 个路口 · 途经空路口 {len(passed)} 个 · 取样 {len(review['samples'])} 次</p>",
             "<p>指数最低：" + "；".join(f"{esc(j['intersection_id'])}（{r1(results[j['intersection_id']]['index'])}）"
                                    for j in ranked[:3]) + "</p>"]
    if review["basis"] == "segment":
        parts.append("<p class=note>当前桥不分行车方向，也读不到路口内部。游戏的路段颜色本来就是双向合计，单向拥堵看颜色看不出来，"
                     "有车的路口须逐个进口看 3 次放行是否清空。路口本体的颜色请看画面。</p>")
    if ready:
        parts.append("<p>要看排队的路口：" + (esc("、".join(watch)) or "无") + "</p>"
                     "<ol><li>打开信息视图 → 交通，确认“车流”已勾选。</li>"
                     "<li>按坐标找到路口，看路口本体和每条道路靠路口这一端的颜色。指数 50–75 应为黄到黄绿，75 以上应偏绿；"
                     "画面偏橙红就签“不一致”。驶入指数低于 50 可能只是在等红灯，以看排队为准。</li><li>看路口和相连道路有没有“交通堵塞”图标。</li>"
                     "<li>标了“看排队”的路口，在标注的最差时段附近逐个进口看 3 次放行，确认每个进口每次都能清空。</li>"
                     "<li>道路面板的曲线是整条路的平均，比路口乐观属正常，不以它判定。</li></ol>")
    else:
        reasons = [p["message"] for p in summary["problems"]] or [
            f"有车的路口还差一次取样，模拟到第 {summary['next_sample_from_frame']} 帧之后再采"]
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
            parts.append(f"<tr><td>{esc(a['side'])}<td>{esc(a['prefab'])}<td>{r1(display_index(flows))}"
                         f"<td>{'—' if inbound is None else r1(display_index(inbound))}"
                         f"<td>{PERIOD_HOURS[flows.index(min(flows))]} 时<td>{queue} / {r1(a['length_m'])}</tr>")
        parts.append("</table>")
        picture = REPO_ROOT / junction["screenshot"]
        if picture.is_file():
            parts.append(f"<img alt='{esc(name)}' src='{esc(Path(os.path.relpath(picture, out.parent)).as_posix())}'>")
        if ready:
            items = [text for key, text in CHECKS.items() if key != "queue_clears" or result["queue_check"]]
            parts.append("<ul class=sign>" + "".join(f"<li>□ {esc(t)}</li>" for t in items)
                         + "<li>□ 一致　□ 不一致　签字：＿＿＿＿　时间：＿＿＿＿</li></ul>")
        parts.append("</section>")
    if passed:
        parts.append("<section><h2>途经的空路口</h2><p>这些路口没有车，已由机器核对图标、锁死和指数，只需整体确认一次。</p>"
                     "<table><tr><th>路口<th>坐标 x, z<th>指数</tr>"
                     + "".join(f"<tr><td>{esc(j['intersection_id'])}<td>{r1(j['position']['x'])}, {r1(j['position']['z'])}"
                               f"<td>{r1(results[j['intersection_id']]['index'])}</tr>"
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


_LOCK_FIELDS = ("save_id", "run_id", "wo_id", "synthetic", "revision")


def _check_brief_lock(token: str, identity: dict) -> dict:
    lock = bridge_guard.validate_work_order_lock(token)
    if any(lock.get(field) != identity[field] for field in _LOCK_FIELDS):
        raise BriefError("LOCK_MISMATCH", "工作锁与本次 TIA 取样的存档、采集轮次、工单、合成标记或 revision 不一致")
    if work_order_lock.LOCAL_TRAFFIC_FIX in lock:
        raise BriefError("LOCK_SCOPE_MISMATCH", "单段治堵施工锁不能用于 TIA 取样")
    if blocked := work_order_lock.rollback_block(lock, work_order_lock.ledger_path(lock["lock_path"])):
        raise BriefError("ROLLBACK_PENDING", blocked)
    return lock


def _brief_binding(identity: dict, lock: dict | None) -> dict:
    path = work_order_lock.ledger_path(lock["lock_path"] if lock else bridge_guard.DEFAULT_LOCK_PATH)
    try:
        ledger = work_order_lock.read_ledger(path)
    except work_order_lock.LockError as exc:
        raise BriefError("CITY_UNREGISTERED", str(exc)) from exc
    city = ((ledger or {}).get("cities") or {}).get(work_order_lock.city_key(identity["save_id"], False))
    if not city or not city.get("session_guid") or not city.get("city_name"):
        raise BriefError("CITY_UNREGISTERED", "回滚台账没有可核对的存档会话与城市名称")
    if lock is None and identity["revision"] < city["revision_floor"]:
        raise BriefError("CITY_REVISION_STALE", "取样 revision 属于已回滚的时间线")
    return city


def _verify_brief_state(state: dict, binding: dict, *, paused: bool, read_only: bool = False) -> dict:
    scene = local._scene(state)
    sim = state.get("simulation") or {}
    if (scene["city_loaded"] is not True or scene["loading"] is not False
            or scene["city_name"] != binding["city_name"] or scene["identity"]["sessionGuid"] != binding["session_guid"]):
        raise BriefError("TIA_BRIEF_SCENE_CHANGED", "当前城市未就绪或与登记的存档会话不一致")
    speed = sim.get("selectedSpeed") if isinstance(sim, dict) else None
    if read_only:
        effective = sim.get("effectiveSpeed") if isinstance(sim, dict) else None
        if (scene["paused"] is not True or not _number(speed, 0, 0) or not _number(effective, 0, 0)):
            raise BriefError("TIA_BRIEF_PAUSE_UNVERIFIED", "原帧只读取样要求实际暂停，设定和生效倍速均为 0")
    elif (type(scene["paused"]) is not bool or not _number(speed) or sim.get("forcedPause")
          or (scene["paused"] != (speed == 0))):
        raise BriefError("TIA_BRIEF_PAUSE_UNVERIFIED", "桥未证实实际的暂停或原模拟倍速")
    session = scene["identity"]
    verified, _ = sc.compare_capture_sessions(session, session)
    if (not verified or not local._nat(scene["frame"]) or not local._nat(session["editsSinceCheckpoint"])
            or paused and not scene["paused"]):
        raise BriefError("TIA_BRIEF_PAUSE_UNVERIFIED", "桥未证实模拟帧、读档会话及桥施工计数")
    return scene


def _brief_sample(args: argparse.Namespace, identity: dict, site: dict | None, previous: dict | None,
                  pictures: str, scope: dict) -> tuple[dict, dict]:
    read_only = args.paused_read_only
    continuity_nodes = getattr(args, "continuity_node", ())
    continuity_keys = {"continuityNodeIndex", "continuityNodeVersion"}
    lock = _check_brief_lock(args.lock_token, identity) if args.lock_token is not None else None
    binding = _brief_binding(identity, lock)
    short = None if read_only else cap.ShortPause(args.lock_token, identity["save_id"])
    observation = {"identity": identity, "scope": scope, "stop_lines": {},
                   "sources": {"stop_lines": ["/city/vehicles", "/city/facts"],
                               "junctions": [sc.ROAD_GRAPH_PATH, "/city/traffic", "/city/facts"]}}
    if read_only:
        observation["expected_frame"] = args.expected_frame
        observation["sources"]["bridge_role"] = bridge_guard.WRITER_ROLE if lock else cap.ROLE
    started, pause_started = time.monotonic(), None

    def fetch(path: str, params: dict) -> dict:
        continuity_request = path == sc.ROAD_GRAPH_PATH and not continuity_keys.isdisjoint(params)
        if continuity_request:
            ref = params.get("continuityNodeIndex"), params.get("continuityNodeVersion")
            if (not read_only or scope.get("status") != "PREFLIGHT" or previous is not None
                    or params.keys() != continuity_keys or any(type(part) is not int for part in ref)
                    or ref not in continuity_nodes):
                raise BriefError(pc.ContinuityError.code, "定向二度节点只接受首次原帧前置中已指定的精确实体")
        if read_only:
            data = cap.guarded_fetch(path, params, role=bridge_guard.WRITER_ROLE if lock else cap.ROLE,
                                     lock_token=args.lock_token)
        else:
            data = short.fetch(path, params)
        if read_only and path == "/state":
            sim = data.get("simulation")
            sim = sim if isinstance(sim, dict) else {}
            observation["last_simulation"] = {key: sim.get(key) for key in ("paused", "selectedSpeed", "effectiveSpeed", "forcedPause")}
            scene = _verify_brief_state(data, binding, paused=True, read_only=True)
            if scene["frame"] != args.expected_frame or (observation.get("before") is not None and scene != observation["before"]):
                observation["changed_scene"] = scene
                raise BriefError("TIA_BRIEF_SCENE_CHANGED", "原帧或已载入城市发生变化")
        elif path == "/city/vehicles":
            reported = data.get("deadlocks")
            count = reported.get("count") if isinstance(reported, dict) else None
            if type(count) is int and count > 0:
                observation["deadlocks"] = data
                raise BriefError("TIA_BRIEF_STOP_LINE", "桥检测到车辆锁死，已停止取样")
            if "area" not in data or data["area"] is not None or type(count) is not int or count != 0 or reported.get("items") != []:
                observation["deadlocks"] = data
                raise BriefError("TIA_BRIEF_STOP_LINES_UNAVAILABLE", "车辆锁死读数缺少完整的全城证据")
        elif path == sc.ROAD_GRAPH_PATH and not continuity_request:
            roads = data.get("roads")
            nodes = data.get("junctions")
            count = data.get("roadsMatched")
            if (type(count) is not int or not isinstance(roads, list) or count < len(roads)
                    or not isinstance(nodes, list) or any(not isinstance(row, dict) for row in [*roads, *nodes])):
                raise ReviewError("路网明细或分页计数无效")
            _native_rows(roads, "road", "路网分页")
            _native_rows(nodes, "node", "路网节点分页")
        return data

    collector = cap.Collector(fetch)

    def stops(stage: str) -> None:
        report = {"stop_lines": dict.fromkeys(local.STOP_FIELDS), "issues": []}
        observation["stop_lines"][stage] = report

        def read(path: str, **params: Any) -> dict:
            data = collector.get(path, **params)
            if path == "/city/facts":
                report["facts"] = data
            return data

        if local._read_stop_lines(read, observation["before"], report):
            return
        if any(type(value) is int and value > 0 for value in report["stop_lines"].values()):
            raise BriefError("TIA_BRIEF_STOP_LINE", "桥检测到缺水、缺电或倒灌，已停止取样")
        raise BriefError("TIA_BRIEF_STOP_LINES_UNAVAILABLE", "桥未证实四项停手线均为 0")

    try:
        state = cap._live_state(collector)
        if read_only:
            sim = state["simulation"]
            before = observation["before"] = local._scene(state)
            observation["simulation"] = {"paused_before": True, "restored": False, "read_only": True,
                                         "selectedSpeed": sim["selectedSpeed"], "effectiveSpeed": sim["effectiveSpeed"],
                                         "forcedPause": sim.get("forcedPause"), "popup_name": "UNKNOWN"}
        else:
            initial = _verify_brief_state(state, binding, paused=False)
            observation["simulation"] = {"paused_before": initial["paused"], "restored": False}
            pause_started = time.monotonic()
            short.hold.pause(state["simulation"])
            before = observation["before"] = _verify_brief_state(cap._live_state(collector), binding, paused=True)
            if not sc.compare_capture_sessions(initial["identity"], before["identity"])[0]:
                raise BriefError("TIA_BRIEF_SCENE_CHANGED", "暂停时读档实例或桥施工计数发生变化")
        stops("before")
        if previous:
            prior = previous["samples"][0]
            if before["frame"] - prior["frame_index"] < FRAMES_PER_DAY:
                raise BriefError("TIA_BRIEF_SECOND_SAMPLE_TOO_EARLY", f"取样间隔须至少 {FRAMES_PER_DAY} 帧")
            # Saves reset editsSinceCheckpoint. Keep the loaded instance and the network comparison separate.
            old = {key: value for key, value in prior["scene"]["identity"].items() if key != "editsSinceCheckpoint"}
            if not sc.compare_capture_sessions(old, before["identity"])[0]:
                raise BriefError("TIA_BRIEF_SCENE_CHANGED", "两次取样之间读档实例发生变化")
        if continuity_nodes and not pc.native_version(observation["stop_lines"]["before"].get("facts")):
            raise BriefError(pc.ContinuityError.code, "当前原生桥没有已核的 .13 二度节点取证能力")
        review = take_sample(collector, identity, site=site, extra=args.add_junction, previous=previous,
                             screenshot_dir=pictures, strict_scene=before,
                             **({"continuity_nodes": continuity_nodes} if continuity_nodes else {}))
        stops("after")
        if continuity_nodes and not pc.native_version(observation["stop_lines"]["after"].get("facts")):
            raise BriefError(pc.ContinuityError.code, "二度节点原帧取样后没有同版 .13 原生事实")
        final_state = cap._live_state(collector)
        after = observation["after"] = _verify_brief_state(final_state, binding, paused=True, read_only=read_only)
        if before != after or review["samples"][-1]["frame_index"] != before["frame"]:
            raise BriefError("TIA_BRIEF_SCENE_CHANGED", "采样首尾的暂停帧、载入身份或桥施工计数不一致")
        if problems := review_problems(review):
            raise BriefError(problems[0][0], problems)
        if lock is not None and _check_brief_lock(args.lock_token, identity) != lock:
            raise BriefError("LOCK_MISMATCH", "采样期间工作锁发生变化")
        if read_only:
            observation["simulation"].update(paused=True, forcedPause_after=final_state["simulation"].get("forcedPause"))
        elif not initial["paused"]:
            observation["paused_seconds"] = round(time.monotonic() - pause_started, 3)
            observation["simulation"].update(short.hold.restore())
            observation["simulation"]["restored"] = observation["simulation"]["paused"] is False
            if not observation["simulation"]["restored"]:
                raise BriefError("TIA_BRIEF_RESTORE_FAILED", "未能恢复取样前的模拟倍速")
        else:
            observation["paused_seconds"] = round(time.monotonic() - pause_started, 3)
            observation["simulation"]["paused"] = True
    except (BriefError, sim_hold.HoldError, bridge_guard.BridgeGuardError, cap.BridgeUnavailable,
            cap.CaptureError, OSError, ValueError, KeyError, TypeError) as exc:
        if pause_started is not None and "paused_seconds" not in observation:
            observation["paused_seconds"] = round(time.monotonic() - pause_started, 3)
        observation["elapsed_seconds"] = round(time.monotonic() - started, 3)
        raise BriefError(getattr(exc, "code", "REVIEW_FAILED"), getattr(exc, "reason", str(exc)), observation) from exc
    observation["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return review, observation


def _brief_scope(args: argparse.Namespace, identity: dict, site: dict | None, previous: dict | None,
                 out: Path) -> tuple[dict, dict]:
    if args.preflight:
        return {"status": "PREFLIGHT"}, site

    # Reuse the approved plan/order validation and the executor's required facility footprint.
    import consultation
    import plan_executor as pe

    path = Path(args.work_order).resolve()
    order = load_json(str(path))
    if not isinstance(order, dict) or any(type(order.get(key)) is not type(value) or order[key] != value
                                          for key, value in identity.items()):
        raise BriefError("WORK_ORDER_MISMATCH", "正式工单与取样身份不一致")
    refs = [order.get("plan"), order.get("approval")]
    if any(not isinstance(ref, str) or not ref for ref in refs):
        raise BriefError("WORK_ORDER_INVALID", "正式工单缺方案或批准记录的路径")
    if any(out == Path(ref).resolve() for ref in refs):
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "取样输出不能覆盖已登记的方案或批准记录")
    try:
        plan, _ = pe._check_order(order)
    except pe.Halt as exc:
        raise BriefError("WORK_ORDER_INVALID", str(exc)) from exc
    except (KeyError, TypeError) as exc:
        raise BriefError("WORK_ORDER_INVALID", "正式工单结构不完整") from exc
    phase = order["phase"]
    scope = {"status": "REGISTERED", "plan_sha256": order["plan_sha256"], "phase": phase,
             "work_order": str(path), "facilities": sorted(set(args.facility))}
    if previous:
        original = previous["brief_scope"]
        expected = {key: original[key] for key in ("plan_sha256", "phase", "facilities")}
        scope["facilities"] = expected["facilities"]
        if any(scope[key] != value for key, value in expected.items()):
            raise BriefError("WORK_ORDER_MISMATCH", "追加取样须沿用原获批方案和分期")
        return scope, previous["site"]
    if args.plan and (args.phase != phase or city_plan.plan_sha256(city_plan.load_plan(args.plan)) != scope["plan_sha256"]):
        raise BriefError("WORK_ORDER_MISMATCH", "--plan 或 --phase 与正式编单不一致")
    if not args.plan and not scope["facilities"]:
        raise BriefError("SITE_UNREGISTERED", "正式地块须按获批方案选定高密分区或点名已登记的 --facility")
    if scope["facilities"]:
        facilities = consultation.tia_items(plan)
        eligible = set(consultation.tia_due(plan, order["plan"], [phase]))
        roads = consultation.tia_roads(plan)
        rects = []
        for name in scope["facilities"]:
            if name not in eligible or facilities[name].get("upgrade"):
                raise BriefError("SITE_UNREGISTERED", f"{name} 缺少本期可离线定位的 TIA 设施范围")
            rects.append(city_plan._bbox(city_plan._site(plan, facilities[name], roads).cells))
        if site is not None and not args.plan:
            if not all(pe._site_covers(site, rect) for rect in rects):
                raise BriefError("SITE_UNREGISTERED", "手填地块没有覆盖已登记设施的完整范围")
        else:
            polygons = (site or {}).get("polygons", [])
            site = {"polygons": [*polygons, *[[[x0, z0], [x1, z0], [x1, z1], [x0, z1]] for x0, z0, x1, z1 in rects]]}
    return scope, site


def _file_version(path: Path) -> FileVersion | None:
    def signature(info: os.stat_result) -> tuple[int, ...]:
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    try:
        before = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode):
        raise BriefError("REVIEW_OUTPUT_CONFLICT", f"取样文件不是普通文件：{path}")
    expected = signature(before)
    try:
        with path.open("rb") as handle:
            raw = handle.read()
            observed = signature(os.fstat(handle.fileno()))
        current = signature(path.lstat())
    except FileNotFoundError as exc:
        raise BriefError("REVIEW_OUTPUT_CONFLICT", f"取样文件刚刚发生变化：{path}") from exc
    # Windows exposes different st_ctime semantics for a path and an open handle.
    if expected[:-1] != observed[:-1] or expected != current:
        raise BriefError("REVIEW_OUTPUT_CONFLICT", f"取样文件刚刚发生变化：{path}")
    return expected, raw


def _prepare_output(out: Path, previous_path: Path | None, original: FileVersion | None, identity: dict,
                    site: dict | None, scope: dict | None) -> FileVersion | None:
    existing = _file_version(out)
    if out == previous_path:
        if existing == original:
            return existing
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "首次样本已变化，须重读后再追加")
    if existing is None:
        return None
    if previous_path is not None:
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "追加到其他路径时请选择尚未存在的输出文件")
    wanted_status = scope and scope["status"]
    kind = PREFLIGHT_KIND if wanted_status == "PREFLIGHT" else KIND
    try:
        review = json.loads(existing[1].decode("utf-8-sig"))
        if not isinstance(review, dict) or review.get("kind") != kind:
            raise ValueError
        validate_review({**review, "kind": KIND})
    except ValueError as exc:
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "输出已存在，且不是同类别路口样本") from exc
    prior_scope = review.get("brief_scope") or {}
    if (not isinstance(prior_scope, dict) or prior_scope.get("status") != wanted_status
            or any(prior_scope.get(k) != scope.get(k) for k in ("plan_sha256", "phase", "facilities") if scope)
            or any(review.get(k) != identity[k] for k in ("save_id", "synthetic", "wo_id", "proposal_id"))
            or scope is not None and review.get("site") != site):
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "输出已存在，且取样类别、工单或场址与本次不同")
    return existing


def _write_sample(review: dict, output: Path, out: Path, expected: FileVersion | None,
                  previous_path: Path | None, original: FileVersion | None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=out.parent, delete=False) as handle:
            temp = Path(handle.name)
            json.dump(review, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
        if previous_path is not None and previous_path != out and _file_version(previous_path) != original:
            raise BriefError("REVIEW_OUTPUT_CONFLICT", "采样期间首次样本发生变化，须重读后再追加")
        if output.is_symlink() or output.resolve() != out or _file_version(out) != expected:
            raise BriefError("REVIEW_OUTPUT_CONFLICT", "采样期间输出文件发生变化，已保留该文件")
        if expected is None:
            try:
                os.link(temp, out)
            except FileExistsError as exc:
                raise BriefError("REVIEW_OUTPUT_CONFLICT", "采样期间输出文件已被创建，已保留该文件") from exc
        else:
            os.replace(temp, out)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _sample(args: argparse.Namespace) -> dict:
    default = DEFAULT_OUT.with_name("junction_preflight.json") if args.preflight else DEFAULT_OUT
    output = Path(args.out or args.append or default)
    out = output.resolve()
    locked = bridge_guard.DEFAULT_LOCK_PATH
    protected = (locked, work_order_lock.ledger_path(locked), args.plan, args.site_polygon, args.work_order)
    if output.is_symlink() or any(out == Path(path).resolve() for path in protected if path):
        raise BriefError("REVIEW_OUTPUT_CONFLICT", "取样输出不能使用符号链接或覆盖施工锁、回滚台账或已有输入")
    pictures = out.parent / "junctions"
    if pictures.is_relative_to(REPO_ROOT):
        pictures = pictures.relative_to(REPO_ROOT)
    identity = {"save_id": args.save_id, "run_id": args.run_id, "synthetic": False, "revision": args.revision,
                "wo_id": args.wo_id, "proposal_id": args.proposal_id}
    previous_path = Path(args.append).resolve() if args.append else None
    original = _file_version(previous_path) if previous_path else None
    if previous_path is not None and original is None:
        raise ReviewError(f"找不到首次路口样本：{previous_path}")
    previous = json.loads(original[1].decode("utf-8-sig")) if original else None
    site = _parse_site(args) if args.plan or args.site or args.site_polygon else None
    pictures = pictures.as_posix() + "/"
    strict = args.brief or args.paused_read_only
    if strict:
        if previous_path is not None:
            kind = PREFLIGHT_KIND if args.preflight else KIND
            if (not isinstance(previous, dict) or previous.get("kind") != kind
                    or (previous.get("brief_scope") or {}).get("status") != ("PREFLIGHT" if args.preflight else "REGISTERED")):
                raise BriefError("SAMPLE_SCOPE_MISMATCH", "追加时须使用同种短暂停取证结果")
            previous = validate_review({**previous, "kind": KIND})
            if (any(previous.get(key) != identity[key] for key in ("save_id", "synthetic", "wo_id", "proposal_id"))
                    or type(previous.get("revision")) is not int or previous["revision"] >= identity["revision"]
                    or previous.get("run_id") == identity["run_id"] or len(previous["samples"]) != 1
                    or previous["basis"] != "approach" or not isinstance(previous["samples"][0].get("scene"), dict)):
                raise BriefError("SAMPLE_SCOPE_MISMATCH", "追加须沿用已有同一项目首次短暂停样本，并使用新 run_id 与 revision")
        scope, site = _brief_scope(args, identity, site, previous, out)
        expected = _prepare_output(out, previous_path, original, identity, site, scope)
        review, observation = _brief_sample(args, identity, site, previous, pictures, scope)
        review.update(brief_scope=scope, kind=PREFLIGHT_KIND if args.preflight else KIND)
        review["samples"][-1]["observation"] = observation
    else:
        if previous_path is not None:
            previous = validate_review(previous)
        expected = _prepare_output(out, previous_path, original, identity, site, None)
        review = take_sample(cap.Collector(), identity, site=site, extra=args.add_junction, previous=previous,
                             screenshot_dir=pictures)
    summary = summarize(review)
    _write_sample(review, output, out, expected, previous_path, original)
    status = summary["status"]
    receipt = {"ok": status != "BLOCKED", "status": status, "file": str(out),
            "basis": review["basis"], "intersection_ids": review["required_intersection_ids"],
            "pass_through_count": len(review["pass_through_intersection_ids"]),
            "problems": summary["problems"], "next_sample_from_frame": summary["next_sample_from_frame"]}
    if strict:
        receipt["observation"] = observation
        if args.preflight and status != "BLOCKED":
            receipt["status"] = "PREFLIGHT" if status == "READY_FOR_SIGNOFF" else "PREFLIGHT_NEEDS_SECOND_SAMPLE"
    return receipt


def _sheet(args: argparse.Namespace) -> dict:
    data = Path(args.input).read_bytes()
    review = validate_review(json.loads(data))
    summary = summarize(review)
    out = Path(args.out or Path(args.input).with_suffix(".html")).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_sheet(review, summary, out), encoding="utf-8")
    ready = summary["status"] == "READY_FOR_SIGNOFF"
    receipt = {"ok": ready, "status": summary["status"], "file": str(out), "problems": summary["problems"]}
    if ready:
        receipt["junction_review"] = {"path": args.input, "sha256": hashlib.sha256(data).hexdigest()}
        receipt["observations"] = observation_template(review, summary["results"])
        if review["pass_through_intersection_ids"]:
            receipt["pass_through_confirmed"] = {"confirmed": False, "confirmed_by": "", "confirmed_at": "", "evidence_ref": ""}
    return receipt


def _continuity_id(value: str) -> pc.Ref:
    parts = value.split(":")
    if len(parts) != 2 or any(not p.isascii() or not p.isdecimal() or int(p) <= 0 for p in parts):
        raise argparse.ArgumentTypeError("二度节点写成正整数 index:version")
    return int(parts[0]), int(parts[1])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="路口通畅核实：取样与市长核对单。" + NOTE)
    commands = ap.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("sample", help="只读取样；有车的路口隔 1 游戏日用 --append 再取一次")
    where = sample.add_mutually_exclusive_group()
    where.add_argument("--site", help="地块“x,z,半径”；x 为负时写成 --site=-100,20,30")
    where.add_argument("--site-polygon", help="地块多边形 JSON 文件，[[x, z], ...]")
    where.add_argument("--plan", help="总规文件；与 --phase 合用，取该期全部高密分区作为地块")
    where.add_argument("--append", help="已有的首次取样文件，沿用其地块和路口清单")
    mode = sample.add_mutually_exclusive_group()
    mode.add_argument("--brief", action="store_true", help="builder-ops 持现有观察锁，停在同一帧取样")
    mode.add_argument("--paused-read-only", action="store_true", help="保持原帧，只读前置调查，不能改变模拟状态")
    sample.add_argument("--expected-frame", type=int, help="--paused-read-only 要求的原始模拟帧")
    sample.add_argument("--lock-token", help="--brief 必填；--paused-read-only 可用有效工单锁令牌读取")
    scope = sample.add_mutually_exclusive_group()
    scope.add_argument("--preflight", action="store_true", help="未登记场址的前置读数，不能出签字表或 TIA 回执")
    scope.add_argument("--work-order", help="--brief 正式取样的已批准编单文件")
    sample.add_argument("--facility", type=clean_id, action="append", default=[], help="正式工单内的 TIA 设施，可重复")
    sample.add_argument("--phase", type=int, help="--plan 的分期号")
    sample.add_argument("--add-junction", action="append", default=[], help="在自动清单之外追加的路口编号，可重复")
    sample.add_argument("--continuity-node", action="append", default=[], type=_continuity_id,
                        help="首次 --paused-read-only --preflight 的 .13 二度节点 index:version，可重复")
    for name in ("--save-id", "--run-id", "--wo-id", "--proposal-id"):
        sample.add_argument(name, required=True, type=clean_id)
    sample.add_argument("--revision", required=True, type=int)
    sample.add_argument("--out", help="输出文件；缺省写回 --append 文件或 logs/snapshot/junction_review.json")
    sheet = commands.add_parser("sheet", help="生成市长核对单网页")
    sheet.add_argument("--input", default=str(DEFAULT_OUT))
    sheet.add_argument("--out", help="缺省与输入同名，扩展名 .html")
    args = ap.parse_args(argv)
    if args.command == "sample" and (args.revision < 1 or not all(
            (args.save_id, args.run_id, args.wo_id, args.proposal_id))):
        ap.error("身份与工单参数不能为空，--revision 须为正整数")
    if args.command == "sample" and bool(args.plan) != (args.phase is not None):
        ap.error("--plan 与 --phase 须一起给出")
    if args.command == "sample":
        if args.continuity_node and (not args.paused_read_only or not args.preflight or args.append
                                    or len(args.continuity_node) != len(set(args.continuity_node))):
            ap.error("--continuity-node 仅用于首次 --paused-read-only --preflight，节点不得重复")
        if args.paused_read_only:
            if not args.preflight or args.expected_frame is None or args.expected_frame < 0:
                ap.error("--paused-read-only 须同时设置 --preflight 和非负整数 --expected-frame")
        elif args.expected_frame is not None:
            ap.error("--expected-frame 仅用于 --paused-read-only")
        elif args.brief != bool(args.lock_token) or args.brief != bool(args.preflight or args.work_order):
            ap.error("--brief 同时需要 --lock-token 及 --work-order 或 --preflight")
        if not any((args.site, args.site_polygon, args.plan, args.append, args.facility)):
            ap.error("须提供 --site、--site-polygon、--plan、--append 或 --facility")
        if args.facility and (not args.work_order or args.append or any(not name for name in args.facility)):
            ap.error("--facility 仅用于已批准工单的首次正式取样")
        if (args.brief or args.paused_read_only) and args.append and args.add_junction:
            ap.error("追加取样须沿用首次取样的路口清单")
    try:
        receipt = _sample(args) if args.command == "sample" else _sheet(args)
    except BriefError as exc:
        receipt = {"ok": False, "status": exc.code, "error": str(exc), "reason": exc.reason}
        if isinstance(exc.reason, list):
            receipt["problems"] = [{"code": code, "message": message} for code, message in exc.reason]
        if exc.observation is not None:
            receipt["observation"] = exc.observation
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
