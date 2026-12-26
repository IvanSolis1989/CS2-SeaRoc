"""compare_map.py — 新旧对比图：现在和改后同框、同比例，给市长看图定夺用。只读离线文件，不联机。

能比的：道路和轨道（新建、换型、翻向、拆除）、路口进口加宽、设施（新建、拆除、搬迁）、划区（新划、改区、退区）。
现状一律从快照读：改动对不上现场就列出是哪一条、现场是什么、怎么改，不出图；现场已经建好的标“已建成”，不当拟建。
下面几种也不出图：改动文件里有不认识的顶层键；改后的路型不认识，或和 net 不是一类；坐标超出地图。

用法（两种来源二选一）
  compare_map.py --snapshot S --changes C.json --out x.jpg            改动写在改动文件里
  compare_map.py --snapshot S --plan P --ids RA2 F-BUS1 Z3-1a --title 标题 --out x.jpg
                                                                      直接取方案或分块里的条目
      --ids 认 roadworks、widens、links、grids、facilities、zones、dezones 的编号；roadworks 的 with（配套新路）自动带上
      也认 roundabouts（画铺环和拆环内短段，要先有 validate 给的 legs）、relocations（画旧址和新址）、removals 里拆设施的
      （画拆掉哪座）；拆线路、行政区、站牌、树、管线的画不了，会说原因
  可加 --bbox x0,z0,x1,z1（不给就按改动范围自动取，四周留出周边）、--effect 一句估算效果、
  --pair（另出 x-old.jpg 和 x-new.jpg 两张单图，city_plan.py approve --compare 要旧、新两张）

改动文件（全部是数据，条目写法同方案；用不到的字段整个不写）
  title       图的标题，必写
  effect      一句估算效果；notes 要写明的事，每条一行
  bbox        [x0, z0, x1, z1]，可省
  roadworks   [{id, action: "replace" | "demolish", prefab（换型后的路型）, net: "road"（默认）| "track",
                segments: [{prefab（现在的路型）, from: [x, z], to: [x, z], controls: [[x, z], [x, z]]（弯路要给）}]}]
              翻向：prefab 和现在一样，from → to 写改后的行车方向（只对单行、匝道、不对称路有意义）
  widens      [{id, at: [路口 x, z], bearing: 从路口往进口路段看的方位角（0 为 +z，90 为 +x）, prefab, length: 米}]
  nodes       [{id, x, z, elev（可省，米）}]，links 用
  links       [{id, net: "road" | "track", prefab, from: 节点编号, to: 节点编号, controls（弯路）}]
  grids       同方案
  facilities  [{id, prefab, name（图上的中文名，可省）, place: "free", x, z, rotation}]
              沿路的照方案写 place: "roadside", link, side, t
  demolish    [{id, prefab, at: [x, z]}]                       拆设施
  moves       [{id, prefab, from: [x, z], to: [x, z], rotation（可省）}]   搬设施
  zones       [{id, zone（游戏里的区划名）, rect: [x0, z0, x1, z1], from: ["现在的区划名"]（改区才写）}]
  dezones     [{id, rect, from: ["区划名"], demolish: [{prefab, at}]（框内要拆的长出来的楼）}]
  prefabs     新设施占地：现场没有同款时要给，格式即 prefab_info.py 的输出文件内容；
              也可在那一条设施上直接写 lot: [宽, 深]
  overview    [x0, z0, x1, z1]，另画一张全貌小图
  later       [{text, via: [[x, z], …], along_roads: true}]  后续打算，画虚线；along_roads 沿现有路走，否则直连
  names       {预制件名: 中文}                                 图上设施的中文名
  layout      "side" 左右放 或 "stack" 上下放；默认按范围形状定

能直接抄的样例（存成 C.json，换成自己的编号、路型和坐标）
  {
    "title": "西走廊：4 车道改 6 车道，并划一块住宅",
    "effect": "估算：傍晚少停 40–70 辆，不是实测。",
    "notes": ["改完变差就换回原来的路。"],
    "roadworks": [{"id": "RA2", "action": "replace", "prefab": "Large Road",
                   "segments": [{"prefab": "Medium Road", "from": [-1248, 336], "to": [-1248, 448]}]}],
    "widens": [{"id": "W1", "at": [5128, -3600], "bearing": 180, "prefab": "Medium Road Asymmetric", "length": 120}],
    "facilities": [{"id": "F1", "prefab": "BusDepot01", "name": "公交车库", "place": "free", "x": 5300, "z": -3400, "rotation": 90}],
    "demolish": [{"id": "D1", "prefab": "WaterTower01", "at": [4728, -3476]}],
    "moves": [{"id": "M1", "prefab": "TelecomTower01", "from": [4568, -3464], "to": [4568, -3330]}],
    "zones": [{"id": "Z1", "zone": "EU Residential Low", "rect": [5200, -3760, 5296, -3712]}],
    "dezones": [{"id": "DZ1", "rect": [4656, -3696, 4796, -3608], "from": ["Industrial Manufacturing"]}]
  }

划区的现状：快照带 zoning_cells 块（capture_snapshot.py --zoning-cells 采的）时按逐格区划核对；不带时只能按长出来的楼认，
空着的已划格子看不出来，改区和退区要框里有那种楼才肯画，图上会写明；新划的框里有目标区划的楼写“已划过”，没楼写“是否已划核不了”
（回执 zones[].now 为 partly、unknown，这两种的 area_ha 是整框面积，不等于新增）。
加宽、新路、新设施压到的设施自动量出来、标在“改后”那张；自长楼只报栋数。都是量图得出的，以施工预演为准。
新设施、搬来的设施占住现有道路也量（回执 touches_roads）；贴着路边 2 米以内、地下的路不算。
新路沿线现场已有路的，有几截标几截“已建成”：偏了几米的同型路见回执 off_plan，路型和方案不同的见 built_as_other。
路宽查不到的新路型不量（回执 width_unknown）；现场和 prefabs 里都没有的设施预制件名标“名字未核实”（unverified_name）。
回执 text_overlaps（字压字、引线穿字）和 text_off_frame 应为 0。
堵点取快照里排队最长的几处（队首位置和队伍里的车数），只画在“现在”那张；改后会怎样只写 effect，不画成已经不堵。
退出码：0 出图；2 输入对不上或读不了，stdout 的 JSON 里 mismatches 逐条列出。
"""
from __future__ import annotations

import argparse
import functools
import heapq
import io
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import city_plan  # noqa: E402
import plan_completeness  # noqa: E402
import plan_rework  # noqa: E402
import source_contract as sc  # noqa: E402
from _common import load_json  # noqa: E402
from audit_multimodal_transit import DEPOT_TYPES  # noqa: E402

Point = tuple[float, float]
# 颜色只有五类：墨色（字和虚线框）、中性灰（现状底图）、蓝（拟建）、浅蓝（现状里要改的）、红（只给堵点）。
INK, SOFT, ROAD, HIGHWAY, LOT, PAPER = "#1b1b1b", "#5c6066", "#cfd2d6", "#a3a9b1", "#ececea", "#fbfbfa"
CHANGE, BEFORE, JAM = "#257de0", "#a8cdf5", "#dc3c3d"
WIDTH_PX, DPI, MARGIN, MAX_BYTES = 1600, 100, 36, 1_500_000
MATCH_M = 8.0        # 方案端点和现场路段端点差多少以内算同一段
RUN_MIN_M = 24.0     # 新路沿线现场已有的路，不到这么长的一截不单独分
JAM_MIN, JAM_TOP = 10, 5
UNDERGROUND_M, ELEVATED_M = -8.0, 8.0
ZONE_DONE_SHARE = 0.9    # 框里可划格子这么多已是目标区划，算已建成
ZONE_OTHER_SHARE = 0.1   # 别的区划超过这个比例就是对不上
GROWN_DONE_SHARE = 0.4   # 没有逐格区划时：目标区划长出的楼占地到框面积这么多，算已建成
OTHER_KEYS = ("title", "effect", "notes", "bbox", "nodes", "prefabs", "overview", "later", "names", "layout")
BUILD_KEYS = ("roadworks", "widens", "links", "grids", "facilities", "demolish", "moves", "zones", "dezones")
PLAN_KEYS = ("roadworks", "widens", "links", "grids", "facilities", "zones", "dezones")
REWORK_KEYS = ("roundabouts", "relocations", "removals")
# 快照里没建过的路型没有车道数，用游戏里的名称补（资料见元素目录）
LANES = {"Large Road Asymmetric": 7, "Medium Road Asymmetric": 5, "Highway Oneway - 1 lane": 1, "Highway Oneway - 2 lanes": 2,
         "Highway Oneway - 3 lanes": 3, "Highway Oneway - 4 lanes": 4, "Small Road": 2, "Medium Road": 4, "Large Road": 6}
WIDTHS = {"Large Road Asymmetric": 32, "Medium Road Asymmetric": 24, "Highway Oneway - 1 lane": 8, "Highway Oneway - 2 lanes": 12,
          "Highway Oneway - 3 lanes": 16, "Highway Oneway - 4 lanes": 20, "Small Road": 16, "Medium Road": 24, "Large Road": 32,
          "Twoway Subway Track": 8}  # prefab_info.py 的实测值
for _name, _lanes, _width in (("Small Road Oneway", 2, 16), ("Small Road Oneway - 1 lane", 1, 16), ("Small Road Oneway - 3 lanes", 3, 16),
                              ("Medium Road Oneway", 4, 24), ("Large Road Oneway", 6, 32)):  # 环岛用的单行路，元素目录的值
    LANES[_name], WIDTHS[_name] = _lanes, _width
for _name, (_in, _out, _width) in city_plan.ASYM.items():
    LANES.setdefault(_name, _in + _out)
    WIDTHS.setdefault(_name, _width)


class Mismatch(ValueError):
    """改动和快照对不上，不能画。rows 是逐条的说明。"""

    def __init__(self, *rows: str) -> None:
        super().__init__("；".join(rows))
        self.rows = list(rows)


def _xz(p: dict[str, float]) -> Point:
    return p["x"], p["z"]


def _items(block: Any, key: str) -> list[dict[str, Any]]:
    """快照里的清单有的直接是列表，有的包在同名键里。"""
    return (block.get(key) if isinstance(block, dict) else block) or []


def _at(p: Any) -> str:
    return f"({p[0]:.0f}, {p[1]:.0f})"


def curve(road: dict[str, Any]) -> list[Point]:
    a, b, c = _xz(road["start"]), _xz(road["end"]), road.get("controls") or []
    if len(c) < 6:
        return [a, b]
    p, q = (c[0], c[2]), (c[3], c[5])
    return [tuple((1 - t) ** 3 * a[i] + 3 * (1 - t) ** 2 * t * p[i] + 3 * (1 - t) * t * t * q[i] + t ** 3 * b[i] for i in (0, 1))
            for t in (k / 16 for k in range(17))]  # type: ignore[misc]


def length(line: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def cut(line: list[Point], size: float) -> list[Point]:
    """从起点量 size 米的一截。"""
    out, left = [line[0]], size
    for a, b in zip(line, line[1:]):
        step = math.dist(a, b)
        if step >= left:
            f = left / step if step else 0
            return [*out, (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)]
        out.append(b)
        left -= step
    return out


def corners(box: Any) -> list[Point]:
    """占地框四角；框的写法同 city_plan.Box。"""
    (x, z), (ux, uz), wide, deep = box
    return [(x + i * ux * wide - j * uz * deep, z + i * uz * wide + j * ux * deep) for i, j in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def ribbon(line: list[Point], half: float) -> list[Any]:
    """路面占的框：逐段一个平头矩形，折点处补一块，端头以外不算。"""
    out = []
    for a, b in zip(line, line[1:]):
        size = math.dist(a, b)
        if size:
            out.append((((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), ((b[0] - a[0]) / size, (b[1] - a[1]) / size), size / 2, half))
    out += [(p, box[1], half * .7, half * .7) for p, box in zip(line[1:-1], out[1:])]
    return out


class City:
    def __init__(self, snapshot: dict[str, Any], prefabs: dict[str, Any] | None = None) -> None:
        self.snapshot, self.prefabs = snapshot, prefabs or {}
        self.nets = {net: (roads, [curve(road) for road in roads]) for net, roads in
                     (("road", snapshot["road_graph"]["roads"]), ("track", (snapshot.get("rail_graph") or {}).get("roads") or []))}
        self.roads, self.lines = self.nets["road"]
        facts = (((snapshot.get("city_facts") or {}).get("sections") or {}).get("roadTypes") or {}).get("data") or {}
        self.types = {t["prefab"]: t for t in facts.get("types") or []}
        terrain = snapshot.get("terrain")
        self.terrain = terrain if isinstance(terrain, dict) and terrain.get("heights") else None
        self.buildings = city_plan._buildings(snapshot)

    def is_track(self, prefab: str) -> bool:
        return "Track" in prefab and "Road" not in prefab

    def lane_count(self, prefab: str) -> int | None:
        return (self.types.get(prefab) or {}).get("carLanes") or LANES.get(prefab)

    def known_width(self, prefab: str) -> float | None:
        network = (self.prefabs.get(prefab) or {}).get("network") or {}
        return (self.types.get(prefab) or {}).get("widthMeters") or network.get("width") or WIDTHS.get(prefab)

    def width(self, prefab: str) -> float:
        """画图用；查不到时给个画得出的值，量压到什么要用 known_width。"""
        return float(self.known_width(prefab) or (8 if self.is_track(prefab) else 16))

    def net_of(self, prefab: str) -> str | None:
        """road、track；现状路网、路型表、内置表、输入的 prefabs 里都没有的返回 None。"""
        for net, (roads, _) in self.nets.items():
            if any(road["prefab"] == prefab for road in roads):
                return net
        if prefab in self.types or prefab in LANES:
            return "road"
        if (self.prefabs.get(prefab) or {}).get("network"):
            return "track" if self.is_track(prefab) else "road"
        return None

    def wrong_prefab(self, item_id: str, prefab: str, net: str) -> str | None:
        """改后的路型认不认得、和 net 是不是一类。"""
        kind = self.net_of(prefab)
        if kind == net:
            return None
        words = {"road": "道路", "track": "轨道"}
        if kind:
            return f"{item_id}：{prefab} 是{words[kind]}，这一条的 net 是 {net}；改 prefab 或 net"
        return (f"{item_id}：不认识路型 {prefab!r}（现状路网、路型表、内置表、输入的 prefabs 里都没有）；"
                "照游戏里的名称改，新路型在改动文件里带 prefabs（prefab_info.py 的输出）")

    def lane_text(self, prefab: str) -> str:
        if self.is_track(prefab):
            return next((word for key, word in (("Subway", "地铁"), ("Tram", "有轨电车"), ("Train", "铁路")) if key in prefab), "") + "轨道"
        n = self.lane_count(prefab)
        return f"{'单向' if 'Oneway' in prefab else '双向'} {int(n)} 车道" if n else prefab

    def heights(self, road: dict[str, Any]) -> list[float]:
        """两端离地多高；没有地形或高程时当作贴地。"""
        y = [end.get("y") for end in (road["start"], road["end"])]
        ground = [city_plan._surface(self.terrain, _xz(road[end]), 0) for end in ("start", "end")] if self.terrain else [None]
        return [0.0, 0.0] if None in y or None in ground else [y[0] - ground[0], y[1] - ground[1]]

    def underground(self, road: dict[str, Any]) -> bool:
        return max(self.heights(road)) <= UNDERGROUND_M

    def approach(self, at: Point, bearing: float) -> tuple[str, list[Point]]:
        """路口某一方向的进口路段：(路型, 从路口往外的线)。"""
        best = None
        for road, line in zip(self.roads, self.lines):
            for way in (line, line[::-1]):
                if math.dist(way[0], at) <= MATCH_M:
                    turn = abs((math.degrees(math.atan2(way[1][0] - way[0][0], way[1][1] - way[0][1])) - bearing + 180) % 360 - 180)
                    if turn <= 30 and (best is None or turn < best[0]):
                        best = (turn, road["prefab"], way)
        if best is None:
            arms = sorted({round(math.degrees(math.atan2(way[1][0] - way[0][0], way[1][1] - way[0][1])) % 360)
                           for line in self.lines for way in (line, line[::-1]) if math.dist(way[0], at) <= MATCH_M})
            raise Mismatch(f"{_at(at)} 处方位 {bearing:g} 没有进口路段，"
                           + (f"这个路口现有方位是 {'、'.join(map(str, arms))}" if arms else "这里没有路口，at 要写现有路口坐标"))
        return best[1], best[2]

    def route(self, via: list[Point]) -> list[Point]:
        """沿现有路依次经过 via 各点。"""
        nodes: dict[int, Point] = {}
        links: dict[int, list[tuple[int, int, bool]]] = {}
        for i, road in enumerate(self.roads):
            a, b = road["startNode"], road["endNode"]
            nodes[a], nodes[b] = self.lines[i][0], self.lines[i][-1]
            links.setdefault(a, []).append((b, i, False))
            links.setdefault(b, []).append((a, i, True))
        stops = [min(nodes, key=lambda n: math.dist(nodes[n], p)) for p in via]
        out: list[Point] = []
        for start, goal in zip(stops, stops[1:]):
            seen, back, heap = {start: 0.0}, {}, [(0.0, start)]
            while heap:
                d, n = heapq.heappop(heap)
                if n == goal:
                    break
                for m, i, flip in links[n] if d <= seen[n] else ():
                    cost = d + length(self.lines[i]) * (1 if self.width(self.roads[i]["prefab"]) >= 24 else 2)  # 宁走宽路
                    if cost < seen.get(m, math.inf):
                        seen[m], back[m] = cost, (n, i, flip)
                        heapq.heappush(heap, (cost, m))
            if goal not in seen:
                raise Mismatch(f"沿现有路从 {via[0]} 走不到 {via[-1]}")
            part: list[Point] = []
            while goal != start:
                goal, i, flip = back[goal]
                part = (self.lines[i][::-1] if flip else self.lines[i]) + part
            out += part
        return out


# ---------------------------------------------------------------- 现状核对

def _road(item_id: str, op: str, old: str | None, new: str | None, line: list[Point], **more: Any) -> dict[str, Any]:
    return {"kind": "road", "id": item_id, "op": op, "old": old, "new": new, "line": line, "after": line,
            "built": False, "low": False, "high": False, **more}


def _segment(city: City, item: dict[str, Any], seg: dict[str, Any]) -> list[dict[str, Any]]:
    """roadworks 的一段对到现场：换型、翻向、拆除，做过的标已建成。"""
    name, net, demolish = item["id"], item.get("net", "road"), item["action"] == "demolish"
    a, b, old = tuple(seg["from"]), tuple(seg["to"]), seg.get("prefab")
    new = None if demolish else item.get("prefab")
    if not old or not demolish and not new:
        raise Mismatch(f"{name}：缺 prefab（segments 里写现在的路型，条目上写改后的路型）")
    roads, lines = city.nets[net]
    op = "demolish" if demolish else "flip" if new == old else "replace"
    directional = not demolish and city_plan.direction_matters(old, new)
    if op == "flip" and not ("Oneway" in old or "Asymmetric" in old or city_plan._is_ramp(old)):
        raise Mismatch(f"{name}：{old} 是双向对称路，没有方向可翻；要换型就把 prefab 写成别的路型")
    near = [i for i, line in enumerate(lines)
            if min(max(math.dist(line[0], a), math.dist(line[-1], b)), max(math.dist(line[0], b), math.dist(line[-1], a))) <= MATCH_M]

    def made(i: int, forward: bool, built: bool) -> dict[str, Any]:
        line = lines[i]
        out = _road(name, op, old, new, line, built=built, low=city.underground(roads[i]))
        if not built and directional and not forward:
            out["after"] = line[::-1]
        return out

    if near:
        near.sort(key=lambda i: roads[i]["prefab"] not in (old, new))
        i = near[0]
        now, forward = roads[i]["prefab"], math.dist(lines[i][0], a) <= math.dist(lines[i][0], b)
        if now == old:
            return [made(i, forward, op == "flip" and forward)]
        if now == new:  # 换型后的路型已经在现场；单行路方向反了才还要翻
            if directional and not forward:
                out = made(i, forward, False)
                return [{**out, "op": "flip", "old": new}]
            return [made(i, forward, True)]
        raise Mismatch(f"{name}：{_at(a)}–{_at(b)} 现场是 {now}，不是 {old}；把这段 segments 的 prefab 改成现场的，或重取路段")
    # 端点对不上整段：游戏会在丁字口把原段切开，按整条线认。
    expect = city_plan.roadwork_expect({**item, "net": net}, seg)
    state, done, todo = city_plan.roadwork_state(expect, roads)
    index = {id(road): i for i, road in enumerate(roads)}
    if state != "deviated" and (done or todo):
        return [made(index[id(road)], sign > 0, built) for found, built in ((done, True), (todo, False)) for road, sign in found]
    ends = [p for p in (a, b) if any(math.dist(p, end) <= MATCH_M for line in lines for end in (line[0], line[-1]))]
    ring = plan_rework.parent(name) != name and any(math.dist(p, end) <= MATCH_M for s in item["segments"] for p in (s["from"], s["to"])
                                                    for line in lines for end in (line[0], line[-1]))  # 环岛的短段拆过，圆心就没有节点了
    if demolish and state == "built" and (len(ends) == 2 or ring):
        return [_road(name, op, old, None, city_plan._polyline(city_plan._segment_path(seg)), built=True)]
    line = city_plan._polyline(city_plan._segment_path(seg))
    if demolish and state == "built":  # 线上什么路都没有：拆过了和坐标写错分不出来
        raise Mismatch(f"{name}：{_at(a)}–{_at(b)} 现场没有 {old}；已经拆过就从输入里去掉这一条，坐标写错就用 city_plan.py segments 重取")
    there = sorted({road["prefab"] for road, other in zip(roads, lines) if city_plan.road_along(line, other)
                    or city_plan.road_along(other, line)})
    raise Mismatch(f"{name}：快照里没有 {_at(a)}–{_at(b)} 这段 {old}"
                   + (f"，现场这条线上是 {'、'.join(there)}，但对不满整段" if there else "")
                   + "；用 city_plan.py segments 重取端点（弯路要带 controls）")


def _widen(city: City, item: dict[str, Any]) -> dict[str, Any]:
    name, at, size, new = item["id"], tuple(item["at"]), item["length"], item["prefab"]
    try:
        old, way = city.approach(at, item["bearing"])
    except Mismatch as exc:
        raise Mismatch(f"{name}：{exc}") from None
    if old == new:
        return _road(name, "widen", old, new, cut(way, size), built=True, approach=True)
    have, want = city.lane_count(old), city.lane_count(new)
    if have and want and have > want:
        raise Mismatch(f"{name}：{_at(at)} 这个进口现场是 {old}（{have} 车道），比要加宽成的 {new}（{want} 车道）还宽")
    if length(way) < size - MATCH_M:
        raise Mismatch(f"{name}：{_at(at)} 方位 {item['bearing']:g} 的进口只有 {length(way):.0f} 米，不够 {size:g} 米；把 length 改小")
    return _road(name, "widen", old, new, cut(way, size), approach=True)


def _leveler(city: City, piece: Any) -> Any:
    """返回高差是否在容差内，以及抬升段更接近设计还是地面的高差优势（正数支持设计）。

    高差在盖住取样点的那一小段路上比：游戏把长路切成段，坡上拿整条新路两端的高程去比，远端那几段会被当成上下层。
    """
    line, ground = [tuple(p) for p in piece.points], city.terrain
    ends = [ground and city_plan._surface(ground, p, elev) for p, elev in ((line[0], piece.e1), (line[-1], piece.e2))]

    def level(road: dict[str, Any], at: float, p: Point, f: float) -> tuple[bool, float | None]:
        old, elev = city_plan._road_height(road, at), piece.elevation(f)
        if not ground or old is None:
            return elev < ELEVATED_M, None
        mine = city_plan._surface(ground, p, elev)
        if mine is None:
            return abs(elev) < city_plan.DECK_APART_M, None
        # 贴地段跟着地面走，过水时桥面在水面上；桥和隧道两端之间近似拉直，地面和直线两种高程对上一种就算同层
        deep = city_plan._water_depth(ground, p)
        if elev > 0 and mine <= old <= mine + deep:  # 桥过水时抬多高由游戏定，比推算的高出不到一个水深不算上下层
            return True, abs(old - (mine - elev - deep)) if elev >= ELEVATED_M else None
        wants = [mine, mine + deep]
        if elev > 0 and f in (0.0, 1.0):  # 端点接在现有路上时从地面起算，不从水面
            wants.append(mine - deep)
        if (piece.e1 or piece.e2) and None not in ends:
            wants.append(ends[0] + (ends[1] - ends[0]) * f)
        gap = min(abs(want - old) for want in wants)
        support = None
        if elev >= ELEVATED_M:
            ground_gap = abs(old - (mine - elev - deep))
            if gap or ground_gap:
                support = ground_gap - gap
        return gap < city_plan.DECK_APART_M, support
    return level


def _covered(city: City, piece: Any, names: set[str], torn: list[Any]) -> bool:
    """names 里这些路型的现有路，合起来是否在同一层盖住整条新路。torn 是这次要拆的路，不算。"""
    line, level = [tuple(p) for p in piece.points], _leveler(city, piece)
    near = [(road, other) for road, other in zip(*city.nets[piece.net]) if road["prefab"] in names and other not in torn
            and not city_plan._boxes_apart(line, other, city_plan.BUILT_OFFSET_M)]
    step = max(1.0, min(16.0, city_plan.polyline_length(line) / 4))
    samples = list(city_plan._samples(line, step))

    def reached(road: dict[str, Any], other: list[Point], p: Point, f: float, same: bool = True) -> bool:
        gap, at = city_plan._nearest(other, p)
        if gap > city_plan.BUILT_OFFSET_M:
            return False
        matches, support = level(road, at, p, f)
        return (matches or not same) and (support is None or support > 0)

    if all(any(reached(road, other, p, f) for road, other in near) for p, f in samples):
        return True
    # 高程近似不准时可沿两头同层的共节点路径核实，但中间不能借用更像地面路的段。
    start, end = ([i for i, (road, other) in enumerate(near) if reached(road, other, *samples[k])] for k in (0, -1))
    nodes = [{road.get("startNode"), road.get("endNode")} - {None} for road, _ in near]
    chain, todo = set(start), list(start)
    while todo:
        i = todo.pop()
        for j in range(len(near)):
            if j not in chain and nodes[i] & nodes[j]:
                chain.add(j)
                todo.append(j)
    return bool(chain & set(end)) and all(any(reached(*near[i], p, f, False) for i in chain) for p, f in samples)


def _runs(city: City, piece: Any, names: set[str], torn: list[Any]) -> list[tuple[str | None, list[Point], float]]:
    """没有整条盖住的新路，沿线切成几截：(现场的路型，同型写方案的，没有路为 None；这一截的线；同型路最多偏出几米)。

    同型的平行路中心线只差几米，两条路不可能并排放下，就是同一条，只是现场画偏了。
    """
    line, level, size = [tuple(p) for p in piece.points], _leveler(city, piece), length(piece.points)
    near = [(road, other) for road, other in zip(*city.nets[piece.net])
            if other not in torn and not city_plan._boxes_apart(line, other, MATCH_M)]
    samples = []
    profile: dict[int, float] = {}  # 各条现场路沿方案取样，累计它离设计相比离地面近多少
    for p, f in city_plan._samples(line, max(1.0, min(8.0, size / 4))):
        found = []
        for i, (road, other) in enumerate(near):
            (gap, at), mine = city_plan._nearest(other, p), road["prefab"] in names
            reach = min(MATCH_M, .75 * city.width(road["prefab"])) if mine and (0 < at < 1 or f in (0.0, 1.0)) else city_plan.BUILT_OFFSET_M
            if gap <= reach and city_plan._aligned(line, other, f, at):
                matches, support = level(road, at, p, f)
                if support is not None:
                    profile[i] = profile.get(i, 0.0) + support
                if matches and (support is None or support > 0):
                    found.append((not mine, gap, piece.prefab if mine else road["prefab"], i))
        samples.append((f, found))
    marks: list[tuple[float, str | None, float]] = []
    for f, found in samples:
        # 局部填方可能刚好进入高差容差。量过整段后偏向地面的现有路，不能只挑接近高架的一截。
        different, gap, prefab, _ = min((hit for hit in found if profile.get(hit[3], 1.0) > 0), default=(True, 0.0, None, -1))
        marks.append((f, prefab, gap if not different and 0 < f < 1 else 0.0))
    runs: list[list[Any]] = []  # [路型, 从, 到, 偏出]
    for k, (f, prefab, gap) in enumerate(marks):
        upto = (f + marks[k + 1][0]) / 2 if k + 1 < len(marks) else 1.0
        if runs and runs[-1][0] == prefab:
            runs[-1][2:] = [upto, max(runs[-1][3], gap)]
        else:
            runs.append([prefab, runs[-1][2] if runs else 0.0, upto, gap])

    def absorb(fits: Any) -> None:
        """太短的一截并进旁边那截：多半在路口，量到的是别的路或接头。"""
        k = 0
        while k < len(runs) and len(runs) > 1:
            beside = [j for j in (k - 1, k + 1) if 0 <= j < len(runs) and fits(runs[k], runs[j], (runs[k][2] - runs[k][1]) * size)]
            if not beside:
                k += 1
                continue
            j, run = beside[0], runs[k]
            runs[j][1:3] = [min(run[1], runs[j][1]), max(run[2], runs[j][2])]
            del runs[k]
            for i in range(len(runs) - 1, 0, -1):
                if runs[i][0] == runs[i - 1][0]:
                    runs[i - 1][2:] = [runs[i][2], max(runs[i][3], runs[i - 1][3])]
                    del runs[i]
            k = 0

    absorb(lambda run, other, m: run[0] not in (piece.prefab, None) and other[0] == piece.prefab and m < RUN_MIN_M)
    absorb(lambda run, other, m: run[0] is None and other[0] and m <= MATCH_M)
    absorb(lambda run, other, m: run[0] == piece.prefab and m < RUN_MIN_M)
    return [(prefab, cut(cut(line, b * size)[::-1], (b - a) * size)[::-1], gap) for prefab, a, b, gap in runs]


def _new_roads(city: City, given: dict[str, Any], errors: list[str], torn: list[Any]) -> tuple[list[dict[str, Any]], set[str]]:
    """links、grids 拆成段对现场；返回 (改动, 已经并进新路里的 widens 编号)。torn 是这次要拆的现有路。"""
    wanted = {item["id"] for key in ("links", "grids") for item in given.get(key) or []}
    if not wanted:
        return [], set()
    plan = {key: [{"phase": 1, **item} for item in given.get(key) or []] for key in ("links", "grids", "widens")}
    plan.update(nodes=given.get("nodes") or [], prefabs=city.prefabs)
    try:
        pieces, widened = city_plan._apply_widens(plan, city_plan._base_network(plan)[0])
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(f"links/grids：读不懂（{type(exc).__name__}: {exc}）；links 要带 net、prefab、from、to，节点写进 nodes")
        return [], set()
    out, said = [], set()
    for piece in pieces:
        if piece.source not in wanted:
            continue
        if piece.net not in city.nets:
            if piece.source not in said:
                errors.append(f"{piece.source}：是 {piece.net} 管线或步道，这里只画道路和轨道")
                said.add(piece.source)
            continue
        wrong = city.wrong_prefab(plan_rework.parent(piece.source), piece.prefab, piece.net)
        if wrong:
            if wrong not in errors:
                errors.append(wrong)
            continue
        line, roads = [tuple(p) for p in piece.points], city.nets[piece.net][0]
        names = {piece.prefab, *piece.alt}
        low, high = max(piece.e1, piece.e2) <= UNDERGROUND_M, max(piece.e1, piece.e2) >= ELEVATED_M
        built = _covered(city, piece, names, torn)
        if not built:
            others = [r for r in roads if r["prefab"] not in names]
            runs = _runs(city, piece, names, torn)
            now = {prefab for prefab, *_ in runs}
            full = _covered(city, piece, {r["prefab"] for r in others}, torn)
            if piece.prefab in now and not full:  # 现场已有的几截按现场的路型标已建成，只有缺的那几截算拟建
                out += [_road(piece.source, "new", None, prefab or piece.prefab, part, built=bool(prefab), low=low, high=high,
                              off=off if off > city_plan.BUILT_OFFSET_M else 0, planned=piece.prefab) for prefab, part, off in runs]
                continue
            if not full and None in now:
                spans = [f"{_at(part[0])}–{_at(part[-1])}（{prefab}）"
                         for prefab, part, _ in runs if prefab and length(part) >= RUN_MIN_M]
                if spans:
                    errors.append(f"{piece.source}：沿线下列区间现场已经有路：{'、'.join(spans)}；换型要写成 roadworks 的 replace")
            elif piece.source not in said:
                there = sorted({r["prefab"] for r in others if city_plan.road_along(line, curve(r))
                                or city_plan.road_along(curve(r), line)} or now - {None})
                if there:
                    errors.append(f"{piece.source}：{_at(line[0])}–{_at(line[-1])} 现场已经有路（{'、'.join(there)}），不是空地；"
                                  "换型要写成 roadworks 的 replace")
                    said.add(piece.source)
        out.append(_road(piece.source, "new", None, piece.prefab, line, built=built, low=low, high=high))
    return out, {key for key, value in widened.items() if value["new"]}


class Names:
    """设施中文名：调用方给的 > 方案里同一座 > 仓库里的车场和类别叫法 > 预制件原名。roads 是方案的路，用到才算。"""

    def __init__(self, given: dict[str, Any], plan: dict[str, Any]) -> None:
        self.given, self.plan = given.get("names") or {}, plan
        self.roads = functools.cache(lambda: city_plan._roads_by_id(plan))

    @functools.cached_property
    def planned(self) -> list[tuple[str, Point, str]]:
        out = []
        for facility in self.plan.get("facilities") or []:
            if facility.get("name") and facility.get("prefab"):
                try:
                    at = (city_plan._site(self.plan, facility, self.roads()).at if facility.get("place") == "roadside"
                          else (facility["x"], facility["z"]))
                except (KeyError, TypeError, ValueError):
                    continue
                out.append((facility["prefab"], at, facility["name"]))
        return out

    def __call__(self, prefab: str, at: Point | None = None, own: str | None = None) -> str:
        if prefab in self.given:
            return self.given[prefab]
        if own:
            return own
        for other, spot, name in self.planned:
            if at and other == prefab and math.dist(at, spot) <= city_plan.STATION_REACH_M:
                return name
        for _, word, pattern in DEPOT_TYPES.values():
            if re.search(pattern, prefab, re.I):
                return word
        for label, _, pattern, _ in plan_completeness.FACILITY.values():
            if re.search(pattern, prefab, re.I):
                return f"{label}（{prefab}）"
        return prefab


def _match(city: City, prefab: str, at: Point, reach: float = MATCH_M) -> tuple[dict[str, Any], Any] | None:
    same = [(math.dist(_xz(b["position"]), at), k) for k, (b, _) in enumerate(city.buildings)
            if str(b.get("prefab")).casefold() == prefab.casefold()]
    found = min(same, default=None)
    return city.buildings[found[1]] if found and found[0] <= reach else None


def _absent(city: City, prefab: str, at: Point) -> str:
    """现场对不上时说清那里是什么、同款最近在哪。"""
    here = [b["prefab"] for b, box in city.buildings if city_plan._overlaps(box, (at, (1.0, 0.0), 4.0, 4.0))]
    same = [_xz(b["position"]) for b, _ in city.buildings if str(b.get("prefab")).casefold() == prefab.casefold()]
    return (f"现场 {_at(at)} 没有 {prefab}" + (f"，这里是 {'、'.join(map(str, here[:3]))}" if here else "，这里是空地")
            + (f"；最近的同款在 {_at(min(same, key=lambda p: math.dist(p, at)))}" if same else "；全城没有这一款"))


def _lot(city: City, item: dict[str, Any], prefab: str, interchange: bool = False) -> tuple[float, float]:
    info = city.prefabs.get(prefab) or {}
    if item.get("lot"):
        return float(item["lot"][0]), float(item["lot"][1])
    size = (info.get("geometry") or {}).get("size") if interchange else (info.get("building") or {}).get("lotMeters")
    if size:
        return (float(size["x"]), float(size["z"])) if interchange else (float(size["width"]), float(size["depth"]))
    for b, _ in city.buildings:
        if str(b.get("prefab")).casefold() == prefab.casefold() and b.get("lotMeters"):
            return float(b["lotMeters"]["width"]), float(b["lotMeters"]["depth"])
    raise Mismatch(f"{item['id']}：不知道 {prefab} 占地多大（现场没有同款）；在改动文件里带 prefabs（prefab_info.py --names {prefab} 的输出），"
                   "或在这一条写 lot: [宽, 深]")


def _spot(city: City, item: dict[str, Any], plan: dict[str, Any], chosen: set[str], names: Names) -> tuple[Point, float, float, float]:
    """条目写的位置：(中心, 朝向, 宽, 深)；沿路的按挨着的路算。"""
    name, prefab, place = item["id"], item["prefab"], item.get("place", "free")
    wide, deep = _lot(city, item, prefab, place == "interchange")
    if place == "roadside":
        try:
            roads = names.roads()
            road = roads[item["link"]]
        except (KeyError, TypeError, ValueError):
            raise Mismatch(f"{name}：方案里找不到它挨着的路 {item.get('link')}；改动文件里沿路设施改写 place: \"free\" 加 x、z、rotation") from None
        _, road_prefab = city_plan.road_beside(roads, item)
        base = item["link"].split("/")[0]
        line = city_plan._polyline(road[2])
        if base not in chosen and not city_plan.covers_line(line, [other for r, other in zip(city.roads, city.lines) if r["prefab"] == road_prefab]):
            raise Mismatch(f"{name}：挨着的路 {base} 现场还没有，--ids 里带上 {base} 一起画")
        sizes = {**city.prefabs, prefab: {"building": {"lotMeters": {"width": wide, "depth": deep}}},
                 road_prefab: {"network": {"width": city.width(road_prefab)}}}
        site = city_plan._site({**plan, "prefabs": sizes}, item, roads)
        return site.at, site.rotation, wide, deep
    return (float(item["x"]), float(item["z"])), float(item.get("rotation") or 0), wide, deep


def _facility(city: City, item: dict[str, Any], plan: dict[str, Any], chosen: set[str], names: Names) -> dict[str, Any]:
    name, prefab = item["id"], item.get("prefab")
    if item.get("place") == "stop" or not prefab:
        raise Mismatch(f"{name}：站牌和没有 prefab 的条目不画")
    at, rotation, wide, deep = _spot(city, item, plan, chosen, names)
    there = _match(city, prefab, at, city_plan.STATION_REACH_M)
    box = there[1] if there else city_plan._box(at, rotation, wide, deep)
    known = prefab in city.prefabs or any(str(b.get("prefab")).casefold() == prefab.casefold() for b, _ in city.buildings)
    return {"kind": "facility", "id": name, "op": "add", "prefab": prefab, "at": at, "box": box, "built": bool(there),
            "name": names(prefab, at, item.get("name")), "unverified": not known}


def _demolish(city: City, item: dict[str, Any], names: Names) -> dict[str, Any]:
    prefab, at = item["prefab"], tuple(item["at"])
    there = _match(city, prefab, at)
    if not there:
        raise Mismatch(f"{item['id']}：{_absent(city, prefab, at)}。改成现场的坐标；已经拆了就从输入里删掉")
    at = _xz(there[0]["position"])
    return {"kind": "facility", "id": item["id"], "op": "remove", "prefab": prefab, "at": at, "box": there[1], "built": False,
            "name": names(prefab, at, item.get("name"))}


def _move(city: City, item: dict[str, Any], names: Names) -> dict[str, Any]:
    prefab, a, b = item["prefab"], tuple(item["from"]), tuple(item["to"])
    old, new = _match(city, prefab, a), _match(city, prefab, b)
    if old and new and old[0] is not new[0]:
        raise Mismatch(f"{item['id']}：新位置 {_at(b)} 已经有一座 {prefab}，旧位置 {_at(a)} 那座也还在；改 to，或改写成 demolish")
    name = names(prefab, a, item.get("name"))
    if new:
        return {"kind": "facility", "id": item["id"], "op": "move", "prefab": prefab, "at": b, "box": new[1], "built": True, "name": name}
    if not old:
        raise Mismatch(f"{item['id']}：{_absent(city, prefab, a)}。把 from 改成现场的坐标")
    lot = old[0].get("lotMeters") or {}
    rotation = float(item.get("rotation", old[0].get("facingDegrees") or 0))
    wide, deep = (lot.get("width"), lot.get("depth")) if lot else _lot(city, item, prefab)
    return {"kind": "facility", "id": item["id"], "op": "move", "prefab": prefab, "at": b, "box": city_plan._box(b, rotation, wide, deep),
            "from_box": old[1], "built": False, "name": name}


ZONE_USES = {"Residential": "住宅", "Commercial": "商业", "Office": "办公", "Industrial": "工业"}


def _relocate(city: City, item: dict[str, Any], plan: dict[str, Any], chosen: set[str], names: Names) -> list[dict[str, Any]]:
    """方案的 relocations：旧址照快照，新址照 to；可以换预制件。新的建好、旧的还没拆时，两座各写各的。"""
    name, old, to = item["id"], item["from"], item["to"]
    prefab, a = to.get("prefab") or old["prefab"], tuple(old["at"])
    if to.get("place") == "shoreline" and to.get("rotation") is None:
        raise Mismatch(f"{name}：搬到岸边没写 rotation，朝向要施工时才定，新址占地画不准")
    at, rotation, wide, deep = _spot(city, {**to, "id": name, "prefab": prefab}, plan, chosen, names)
    was, there = _match(city, old["prefab"], a), _match(city, prefab, at)
    if there and was and there[0] is was[0]:
        there = None
    if not was and not there:
        raise Mismatch(f"{name}：{_absent(city, old['prefab'], a)}。方案里 from 的坐标对不上现场")
    out = {"kind": "facility", "id": name, "op": "move", "prefab": prefab, "at": at, "name": names(old["prefab"], a),
           "becomes": names(prefab, at), "box": there[1] if there else city_plan._box(at, rotation, wide, deep), "built": bool(there)}
    if not there:
        return [{**out, "from_box": was[1]}]
    done = {**out, "name": out["becomes"]}
    return [done] if not was else [done, {**out, "op": "remove", "prefab": old["prefab"], "at": a, "box": was[1], "built": False}]


def zone_label(name: str) -> str:
    """游戏区划名 → 用途叫法。"""
    key = name.replace(" ", "")
    use = next((word for en, word in ZONE_USES.items() if en in key), None)
    if not use or use == "工业" and "Manufacturing" not in key and key != "Industrial":  # 农业、矿业等专业区没有叫法，写原名
        return name
    density = next((word for en, word in (("LowRent", "低租"), ("Mixed", "混合"), ("Low", "低密"), ("Medium", "中密"),
                                          ("High", "高密")) if en in key), "")
    return density + use


def _zone_of(prefab: str, zones: list[str]) -> str | None:
    """长出来的楼名字以区划名开头（如 EU_ResidentialLow01_…）。"""
    plain = re.sub(r"[ _]", "", str(prefab)).casefold()
    fits = [z for z in zones if plain.startswith(re.sub(r"[ _]", "", z).casefold())]
    return max(fits, key=len, default=None)


def _use(name: Any) -> str | None:
    """区划名或楼的种类（如 commercial）归到哪一大类。"""
    return next((word for en, word in ZONE_USES.items() if en.casefold() in str(name).casefold()), None)


def _zoning(city: City, item: dict[str, Any], dezone: bool) -> dict[str, Any]:
    name = item["id"]
    rect = x0, z0, x1, z1 = city_plan._rect(item["rect"])
    catalog = [z["name"] for z in _items(city.snapshot.get("zone_types"), "zones")]
    block = city.snapshot.get(sc.ZONING_CELLS_BLOCK)
    known = {z.casefold(): z for z in [*catalog, *((block or {}).get("zones") or [])] if z}

    def spelled(zone: str) -> str:
        if known and zone.casefold() not in known:
            raise Mismatch(f"{name}：游戏里没有 {zone!r} 这种区划；现有：{'、'.join(sorted(known.values()))}")
        return known.get(zone.casefold(), zone)

    target = None if dezone else spelled(item["zone"])
    was = [spelled(z) for z in item.get("from") or []]
    op = "off" if dezone else "change" if was else "new"
    if dezone and not was:
        raise Mismatch(f"{name}：退区要写 from（现在是什么区划）")
    if target in was:
        raise Mismatch(f"{name}：from 和 zone 都写了 {target}，不是改区；已经划过就去掉这一条，还要补划就不写 from")
    inside = lambda p: x0 <= p[0] <= x1 and z0 <= p[1] <= z1  # noqa: E731
    out = {"kind": "zone", "id": name, "op": op, "zone": target, "was": was, "rect": list(rect), "built": False, "cells": [], "now": None,
           "raze": [], "exact": bool(block)}
    for entry in item.get("demolish") or []:
        found = next((box for b, box in city.buildings if city_plan.same_building(entry, b)), None)
        if found:
            out["raze"].append((entry["prefab"], tuple(entry["at"]), found))
    grown = [(b, box) for b, box in city.buildings if inside(_xz(b["position"])) and city_plan.is_growable(b.get("prefab"), b.get("kind"))]
    sources = [z.casefold() for z in was]
    if block:
        names_ = block["zones"]
        cells = [((x, z), names_[i] if i >= 0 and str(names_[i]).casefold() not in ("", "unzoned", "none") else None, occupied)
                 for x, z, i, occupied in block["cells"] if inside((x, z))]
        count: dict[str, int] = {}
        for _, zone, _ in cells:
            if zone:
                count[zone] = count.get(zone, 0) + 1
        said = "、".join(f"{zone_label(z)}（{z}）{n} 格" for z, n in sorted(count.items(), key=lambda kv: -kv[1])) or "没有划任何区划"
        have = sum(n for z, n in count.items() if target and z.casefold() == target.casefold())
        from_cells = sum(n for z, n in count.items() if z.casefold() in sources)
        other = sum(count.values()) - have - from_cells
        if op == "new":
            fixed = sum(1 for _, zone, occupied in cells if zone and occupied and zone.casefold() != target.casefold())
            out["built"] = bool(have) and have >= ZONE_DONE_SHARE * (len(cells) - fixed)
            if not out["built"] and other > max(4, ZONE_OTHER_SHARE * len(cells)):
                raise Mismatch(f"{name}：框里现在划着{said}，不是空地；改区要写 from，或把框缩小")
            if have and not out["built"]:
                out["now"] = "partly"
        else:
            out["built"] = not from_cells and (bool(have) if op == "change" else not count)
            if not out["built"] and (not from_cells or op == "change" and other > ZONE_OTHER_SHARE * len(cells)):
                raise Mismatch(f"{name}：框里现场是{said}（from 写的是 {'、'.join(was)}）；改 from 或 rect")
        show = sources or ([target.casefold()] if (out["built"] or out["now"]) and target else [])
        out["cells"] = [p for p, zone, _ in cells if zone and zone.casefold() in show]
        return out
    kinds = [(box, _zone_of(b["prefab"], catalog), b) for b, box in grown]
    said = "、".join(sorted({zone_label(z) if z else f"{_use(b.get('kind')) or b.get('kind')}（认不出哪种区划）" for _, z, b in kinds}))
    # 加油站、旅馆、仓储楼的名字里没有区划名，只认得出大类：和目标同类的算目标长出来的，和 from 同类的算 from 的；两边同类就分不清，不算
    goal, origin = _use(target), {_use(z) for z in was}
    have = [box for box, zone, b in kinds if target and (zone == target or not zone and goal and _use(b.get("kind")) == goal and goal not in origin)]
    mine = [box for box, zone, b in kinds if zone and zone.casefold() in sources
            or not zone and _use(b.get("kind")) in origin - {None, goal}]
    if op == "new":
        if len(have) < len(kinds):
            raise Mismatch(f"{name}：框里已经长出{said}的楼，不是空地；改区要写 from，或把框缩小")
        out["built"] = sum(4 * box[2] * box[3] for box in have) >= GROWN_DONE_SHARE * (x1 - x0) * (z1 - z0)
        if not out["built"]:  # 空着的已划格子看不见：有目标区划的楼说明划过，一栋没有也不能说没划
            out["now"] = "partly" if have else "unknown"
    elif not mine:
        if op == "change" and have:
            out["built"] = True
        else:
            raise Mismatch(f"{name}：快照里没有逐格区划，框里也没长出 {'、'.join(was)} 的楼" + (f"（长的是{said}）" if said else "")
                           + "，现状核不了；请 snapshot-analyst 用 capture_snapshot.py --zoning-cells 重采")
    out["cells_boxes"] = have if out["built"] or out["now"] else mine
    return out


def _outside(city: City, given: dict[str, Any], items: list[dict[str, Any]]) -> list[str]:
    """超出地图的坐标多半是多写或少写了一位。"""
    terrain = city.snapshot.get("terrain") or {}
    if "worldMin" not in terrain or "worldMax" not in terrain:
        return []
    low, high = float(terrain["worldMin"]), float(terrain["worldMax"])
    places = [(i["id"], i["line"] if i["kind"] == "road" else [i["rect"][:2], i["rect"][2:]] if i["kind"] == "zone"
               else [i["at"]]) for i in items]
    for key in ("bbox", "overview"):
        if given.get(key):
            places.append((key, [given[key][:2], given[key][2:]]))
    places += [("later", later.get("via") or []) for later in given.get("later") or []]
    out: dict[str, str] = {}
    for name, points in places:
        for p in points:
            if not all(low <= v <= high for v in p):
                out.setdefault(name, f"{name}：坐标 {_at(p)} 超出地图范围（x、z 都在 {low:.0f} 到 {high:.0f}）；改成地图里的坐标")
    return list(out.values())


def resolve(city: City, given: dict[str, Any], plan: dict[str, Any]) -> tuple[list[dict[str, Any]], Names]:
    """逐条对现场；对不上的全部列完再拒。"""
    errors: list[str] = []
    items: list[dict[str, Any]] = []
    chosen = {entry["id"] for key in ("links", "grids") for entry in given.get(key) or []}
    full = {**plan, **{key: given[key] for key in ("links", "grids", "nodes") if given.get(key) and not plan.get(key)}}
    full = {key: [{"phase": 1, **e} for e in value] if key in ("links", "grids") else value for key, value in full.items()}
    names = Names(given, full)

    def attempt(entry: dict[str, Any], work: Any) -> None:
        try:
            made = work()
            items.extend(made if isinstance(made, list) else [made])
        except Mismatch as exc:
            errors.extend(exc.rows)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            errors.append(f"{entry.get('id', '?')}：字段缺了或写法不对（{type(exc).__name__}: {exc}），照 compare_map.py 开头的样例写")

    for item in given.get("roadworks") or []:
        if item.get("action") not in ("replace", "demolish") or item.get("net", "road") not in city.nets:
            errors.append(f"{item.get('id')}：action 只认 replace、demolish，net 只认 road、track")
            continue
        new = item.get("prefab") if item["action"] == "replace" else None
        wrong = new and city.wrong_prefab(item.get("id"), new, item.get("net", "road"))
        if wrong:
            errors.append(wrong)
            continue
        for seg in item.get("segments") or []:
            attempt(item, lambda: _segment(city, item, seg))
    refused = set()
    for item in given.get("widens") or []:
        wrong = item.get("prefab") and city.wrong_prefab(item.get("id"), item["prefab"], "road")
        if wrong:
            errors.append(wrong)
            refused.add(item.get("id"))
    pieces, merged = _new_roads(city, given, errors, [i["line"] for i in items if i["op"] == "demolish"])
    items += pieces
    for item in given.get("widens") or []:
        if item.get("id") not in merged | refused:
            attempt(item, lambda: _widen(city, item))
    for item in given.get("facilities") or []:
        attempt(item, lambda: _facility(city, item, full, chosen, names))
    for item in given.get("demolish") or []:
        attempt(item, lambda: _demolish(city, item, names))
    for item in given.get("relocations") or []:
        attempt(item, lambda: _relocate(city, item, full, chosen, names))
    for item in given.get("moves") or []:
        attempt(item, lambda: _move(city, item, names))
    for key in ("zones", "dezones"):
        for item in given.get(key) or []:
            attempt(item, lambda: _zoning(city, item, key == "dezones"))
    errors += _outside(city, given, items)
    if errors:
        raise Mismatch(*errors)
    if not items:
        raise Mismatch("没有要画的改动：改动文件要有 " + "、".join(BUILD_KEYS) + " 之一")
    return items, names


def touched(city: City, items: list[dict[str, Any]]) -> tuple[list[tuple[dict[str, Any], Any]], int]:
    """（加宽、新路、新设施会压到的设施，会压到的自长楼栋数）。只算拟建的；路只算比原来宽出去的。"""
    surfaces, gone = [], []
    for item in items:
        if item["built"]:
            continue
        if item["kind"] == "road" and item["new"] and not item["low"] and city.known_width(item["new"]):
            half = city.width(item["new"]) / 2
            if not item["old"] or half > (city.known_width(item["old"]) or 0) / 2:
                surfaces += ribbon(item["line"], half)
        elif item["kind"] == "facility":
            gone += [box for box in (item.get("from_box"), item["box"] if item["op"] == "remove" else None) if box]
            if item["op"] != "remove":
                surfaces.append(item["box"])
    hit, grown = [], 0
    for b, box in city.buildings:
        reach = math.hypot(box[2], box[3])
        if not reach or box in gone:
            continue
        if any(math.dist(box[0], s[0]) <= reach + math.hypot(s[2], s[3]) and city_plan._overlaps(box, s) for s in surfaces):
            if city_plan.is_growable(b.get("prefab"), str(b.get("kind", "")).split("/")[0]):
                grown += 1
            else:
                hit.append((b, box))
    return hit, grown


def occupied(city: City, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """新设施、搬来的设施占住的现有道路和轨道，按设施和路型合计。路边 2 米以内是贴着，不算；地下的、设施自带的、这次要拆的也不算。"""
    torn = [i["line"] for i in items if i["op"] == "demolish"]
    out: dict[tuple[str, str, bool], dict[str, Any]] = {}
    for item in items:
        if item["kind"] != "facility" or item["built"] or item["op"] == "remove":
            continue
        outline = corners(item["box"])
        for roads, lines in city.nets.values():
            for road, line in zip(roads, lines):
                width = city.width(road["prefab"])
                if road.get("partOfBuilding") or city_plan._boxes_apart(outline, line, width / 2) or line in torn or city.underground(road):
                    continue
                size, half = length(line), max(1.0, width / 2 - 2)
                ticks = [k * 2.0 + 1 for k in range(int(size / 2))]
                under = [d for d in ticks if any(city_plan._overlaps(box, item["box"]) for box in ribbon([cut(line, d - 1)[-1], cut(line, d + 1)[-1]], half))]
                if len(under) < 2:
                    continue
                high = min(city.heights(road)) >= ELEVATED_M
                found = out.setdefault((item["id"], road["prefab"], high), {"id": item["id"], "road": road["prefab"], "high": high, "size": 0.0, "parts": []})
                found["size"] += 2 * len(under)
                found["parts"].append(cut(cut(line, under[-1] + 1)[::-1], under[-1] - under[0] + 2)[::-1])
    return list(out.values())


def unmeasured(city: City, items: list[dict[str, Any]]) -> list[str]:
    """路宽查不到、没法量会压到什么的新路型。"""
    return sorted({i["new"] for i in items if i["kind"] == "road" and not i["built"] and not i["low"] and i["new"]
                   and i["new"] != i["old"] and not city.known_width(i["new"])})


def jams(snapshot: dict[str, Any], box: list[float], top: int = JAM_TOP) -> list[tuple[Point, int]]:
    out: list[tuple[Point, int]] = []
    apart = (box[2] - box[0] + box[3] - box[1]) / 24
    for head in sorted((snapshot.get("vehicles") or {}).get("queueHeads") or [], key=lambda h: -(h.get("vehiclesQueued") or 0)):
        n, where = head.get("vehiclesQueued") or 0, (head.get("location") or {}).get("position")
        if where and n >= JAM_MIN and box[0] <= where["x"] <= box[2] and box[1] <= where["z"] <= box[3] and len(out) < top \
                and all(math.dist(_xz(where), p) > apart for p, _ in out):
            out.append((_xz(where), n))
    return out


def _points(item: dict[str, Any]) -> list[Point]:
    if item["kind"] == "road":
        return item["line"]
    if item["kind"] == "zone":
        x0, z0, x1, z1 = item["rect"]
        return [(x0, z0), (x1, z1)]
    return [p for box in (item["box"], item.get("from_box")) if box for p in corners(box)]


def auto_box(points: list[Point]) -> list[float]:
    """按改动范围取框：四周留出周边，太扁太高的补一补。"""
    x0, z0 = (min(p[i] for p in points) for i in (0, 1))
    x1, z1 = (max(p[i] for p in points) for i in (0, 1))
    pad = max(80.0, .15 * max(x1 - x0, z1 - z0))
    wide, high = max(x1 - x0 + 2 * pad, 360.0), max(z1 - z0 + 2 * pad, 360.0)
    wide, high = max(wide, high * .75), max(high, wide / 2.4)
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    return [round(cx - wide / 2), round(cz - high / 2), round(cx + wide / 2), round(cz + high / 2)]


# ---------------------------------------------------------------- 画图

def _text_width(rows: list[str]) -> float:
    return max(sum(1 if ord(c) > 255 else .58 for c in row) for row in rows)


def _crosses(a: Point, b: Point, box: Any) -> bool:
    """线段穿不穿过矩形 (x0, y0, x1, y1)。"""
    return city_plan._hits_rect(a, b, box)


class Panel:
    def __init__(self, fig: Any, rect: tuple[float, float, float, float], box: list[float], city: City) -> None:
        w, h = fig.get_size_inches() * DPI
        self.ax = fig.add_axes((rect[0] / w, 1 - (rect[1] + rect[3]) / h, rect[2] / w, rect[3] / h))
        self.box, self.city, self.scale = box, city, rect[2] / (box[2] - box[0])  # 像素每米
        self.ax.set(xlim=(box[0], box[2]), ylim=(box[1], box[3]), xticks=[], yticks=[], facecolor=PAPER)
        for side in self.ax.spines.values():
            side.set(color="#c4c7cb", linewidth=1)
        self.texts: list[Any] = []
        self.words: list[tuple[float, float, float, float]] = []             # 放过的文字框（taken 里还有路和楼）
        self.leads: list[tuple[Point, Point]] = []                           # 拉出去的引线
        high = (box[3] - box[1]) * self.scale
        # 已放文字占的框，像素；左下角的比例尺和右上角的指北先占住
        self.taken: list[tuple[float, float, float, float]] = [(0, 0, rect[2] * .3 + 30, 62), (rect[2] - 62, high - 100, rect[2], high)]

    def road(self, line: list[Point], width: float, color: str, z: float, floor: float = 2.0, **style: Any) -> None:
        self.ax.plot(*zip(*line), color=color, lw=max(width * self.scale, floor) * 72 / DPI, zorder=z, solid_capstyle="butt",
                     solid_joinstyle="round", **style)

    def shape(self, points: list[Point], z: float, fill: str = "none", edge: str = "none", lw: float = 0, dashed: bool = False,
              alpha: float = 1.0) -> None:
        from matplotlib.patches import Polygon
        self.ax.add_patch(Polygon(points, facecolor=fill, edgecolor=edge, lw=lw, alpha=alpha, zorder=z,
                                  ls=(0, (2.5, 1.5)) if dashed else "solid"))

    def base(self, tracks: bool = False) -> None:
        x0, z0, x1, z1 = self.box
        for b, box in self.city.buildings:
            x, z = _xz(b["position"])
            if b.get("lotMeters") and x0 - 60 < x < x1 + 60 and z0 - 60 < z < z1 + 60:
                self.shape(corners(box), 1, LOT, "white", .6)
        near = lambda line: any(x0 - 200 < x < x1 + 200 and z0 - 200 < z < z1 + 200 for x, z in line)  # noqa: E731
        for road, line in zip(self.city.roads, self.city.lines):
            if near(line):
                fast, width = "Highway" in road["prefab"], self.city.width(road["prefab"])
                self.road(line, width + 3, "white", 2)
                self.road(line, width, HIGHWAY if fast else ROAD, 3 if not fast else 4)
        for line in self.city.nets["track"][1] if tracks else []:
            if near(line):
                self.ax.plot(*zip(*line), color=HIGHWAY, lw=1.6, ls=(0, (4, 2)), zorder=4.5)

    def px(self, p: Point) -> Point:
        return (p[0] - self.box[0]) * self.scale, (p[1] - self.box[1]) * self.scale

    def text(self, at: Point, words: str, *, dx: float = 0, dy: float = 0, size: float = 22, color: str = INK, edge: str = "#c4c7cb",
             ha: str = "center", va: str = "center", weight: str = "normal", leader: float = math.inf) -> None:
        """at 是米，dx、dy 是像素；挪得比 leader 像素远的拉一根引线。"""
        lead = {"arrowstyle": "-", "color": edge, "lw": 1.2, "shrinkA": 0, "shrinkB": 3} if math.hypot(dx, dy) > leader else None
        self.texts.append(self.ax.annotate(words, at, xytext=(dx * 72 / DPI, dy * 72 / DPI), textcoords="offset points", ha=ha, va=va, zorder=20,
                                           fontsize=size * 72 / DPI, color=color, weight=weight, linespacing=1.25, arrowprops=lead,
                                           bbox={"boxstyle": "round,pad=0.28", "fc": "white", "ec": edge, "lw": 1.2, "alpha": .95}))

    def place(self, at: Point, words: str, spots: list[tuple[float, float]], **style: Any) -> None:
        """依次试几个位置（像素偏移，指文字框中心），取第一个不压别的字、也不出框的。"""
        size, rows = style.get("size", 22), words.split("\n")
        w, h = _text_width(rows) * size + 20, len(rows) * size * 1.3 + 16
        x, y = self.px(at)
        wide, high = (self.box[2] - self.box[0]) * self.scale, (self.box[3] - self.box[1]) * self.scale

        def cost(spot: tuple[float, float]) -> float:
            a = (x + spot[0] - w / 2, y + spot[1] - h / 2, x + spot[0] + w / 2, y + spot[1] + h / 2)
            over = sum(max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])) for b in self.taken)
            struck = sum(_crosses(*lead, a) for lead in self.leads)
            if math.hypot(*spot) > style.get("leader", math.inf):
                struck += sum(_crosses((x, y), (x + spot[0], y + spot[1]), b) for b in self.words)
            return over + 1e4 * (struck + max(0, 4 - a[0]) + max(0, a[2] - wide + 4) + max(0, 4 - a[1]) + max(0, a[3] - high + 4))
        dx, dy = min(spots, key=lambda s: (cost(s) > 1, cost(s) if cost(s) > 1 else spots.index(s)))
        self.words.append((x + dx - w / 2, y + dy - h / 2, x + dx + w / 2, y + dy + h / 2))
        self.taken.append(self.words[-1])
        if math.hypot(dx, dy) > style.get("leader", math.inf):
            self.leads.append(((x, y), (x + dx, y + dy)))
        self.text(at, words, dx=dx, dy=dy, **style)

    def keep_clear(self, line: list[Point], half: float) -> None:
        """沿线留出不放字的地方。half 是像素。"""
        size, step = length(line), 24 / self.scale
        for k in range(int(size / step) + 1):
            x, y = self.px(cut(line, k * step)[-1])
            self.taken.append((x - half, y - half, x + half, y + half))

    def keep_box(self, points: list[Point]) -> None:
        xs, ys = zip(*map(self.px, points))
        self.taken.append((min(xs), min(ys), max(xs), max(ys)))

    def label_beside(self, line: list[Point], words: str, edge: str) -> None:
        """放在线的侧边，先试朝框里空的一侧。"""
        cx, cz = (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2
        rows, half = words.split("\n"), length(line) / 2
        w, h = _text_width(rows) * 11 + 10, len(rows) * 14.3 + 8
        mid, ahead = cut(line, half)[-1], cut(line, half + min(20.0, half))[-1]
        nx, nz = -(ahead[1] - mid[1]), ahead[0] - mid[0]
        size = math.hypot(nx, nz) or 1
        nx, nz = nx / size, nz / size
        if (cx - mid[0]) * nx + (cz - mid[1]) * nz < 0:
            nx, nz = -nx, -nz
        reach = 30 + abs(nx) * w + abs(nz) * h
        self.place(mid, words, [(nx * reach * k * s + slide * -nz, nz * reach * k * s + slide * nx)
                                for k in (1, 1.5, 2.1) for s in (1, -1) for slide in (0, 60, -60, 130, -130, 220, -220)], edge=edge, leader=170)

    def label_at(self, at: Point, words: str, edge: str, size: float = 20) -> None:
        self.place(at, words, [(0, 0)] + [(i, j) for r in (1, 2, 3) for i, j in (
            (0, 55 * r), (0, -55 * r), (130 * r, 0), (-130 * r, 0), (120 * r, 55 * r), (-120 * r, 55 * r),
            (120 * r, -55 * r), (-120 * r, -55 * r))], edge=edge, size=size, leader=90)

    def arrows(self, line: list[Point], z: float = 11) -> None:
        """单行路画行车方向。"""
        size = length(line)
        for f in (.3, .7):
            a, b = cut(line, size * f)[-1], cut(line, size * f + 4)[-1]
            self.ax.annotate("", b, xytext=a, zorder=z, arrowprops={"arrowstyle": "-|>,head_width=.45,head_length=.7", "color": "white", "lw": 0, "mutation_scale": 16})

    def furniture(self) -> None:
        x0, z0, x1, z1 = self.box
        unit = next(u for u in (5000, 2000, 1000, 500, 200, 100, 50, 20) if u * self.scale <= (x1 - x0) * self.scale * .3)
        px = 1 / self.scale
        a, z = x0 + 22 * px, z0 + 22 * px
        self.ax.plot([a, a + unit], [z, z], color=INK, lw=3, zorder=21, solid_capstyle="butt")
        halo = {"boxstyle": "square,pad=0.1", "fc": "white", "ec": "none", "alpha": .85}
        self.ax.text(a + unit / 2, z + 7 * px, f"{unit} 米", ha="center", va="bottom", fontsize=18 * 72 / DPI, color=INK, zorder=21, bbox=halo)
        n = (x1 - 30 * px, z1 - 66 * px)
        self.ax.annotate("北", (n[0], n[1] + 48 * px), xytext=n, ha="center", va="top", fontsize=18 * 72 / DPI, color=INK, zorder=21, bbox=halo,
                         arrowprops={"arrowstyle": "-|>", "color": INK, "lw": 2})

    def jam(self, spots: list[tuple[Point, int]]) -> None:
        for (x, z), n in spots:
            self.ax.plot([x], [z], "o", ms=(12 + min(n, 90) / 6) * 72 / DPI * 1.4, mfc=JAM, mec="white", mew=2, zorder=12)
            px, py = self.px((x, z))
            self.taken.append((px - 14, py - 14, px + 14, py + 14))
        for spot, n in spots:
            self.place(spot, f"排队 {n} 辆", [(s * 82, dy) for dy in (0, 30, -30, 58, -58) for s in (1, -1)], size=20, edge=JAM)


def _joined(lines: list[list[Point]]) -> list[list[list[Point]]]:
    """按连不连着分堆：一段的端点落在另一段上就算连着。"""
    def touch(a: list[Point], b: list[Point]) -> bool:
        return any(city_plan._nearest(other, end)[0] <= MATCH_M for one, other in ((a, b), (b, a)) for end in (one[0], one[-1]))

    parts: list[list[int]] = []
    for i, line in enumerate(lines):
        hit = [part for part in parts if any(touch(line, lines[j]) for j in part)]
        parts = [part for part in parts if part not in hit] + [[i, *(j for part in hit for j in part)]]
    return [[lines[j] for j in sorted(part)] for part in parts]  # 各段保持原顺序：标注挂在哪一段按它挑


def _groups(items: list[dict[str, Any]], merge_new: bool = False) -> list[dict[str, Any]]:
    """同一条目、同一对路型的几段并成一处写标注；merge_new 时新路不分编号，同路型同层的写一个总长。"""
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in items:
        if item["kind"] != "road":
            continue
        key = ((None if merge_new and item["op"] == "new" else item["id"]), item["op"], item["old"], item["new"], item["built"],
               merge_new and (item["low"], item["high"]))
        group = out.setdefault(key, {**item, "size": 0.0, "lines": []})
        group["size"] += length(item["line"])
        group["lines"].append(item["line"])
        group["low"] |= item["low"]
        group["high"] |= item["high"]
    groups = list(out.values())
    if merge_new:  # 图上的字：不相连的几段各标各的长度
        groups = [{**group, "lines": lines, "size": sum(map(length, lines))} for group in groups for lines in _joined(group["lines"])]
    for group in groups:
        group["line"] = (max(group["lines"], key=length) if len(group["lines"]) < 3 or group["op"] == "new"
                         else group["lines"][len(group["lines"]) // 2])
    return groups


def _lanes_in(city: City, prefab: str, widened: bool) -> int | None:
    """进路口方向几条车道。不对称路只有加宽成的才知道哪侧多（按方案规则朝路口建）；现状的不对称路和单行路分不清。"""
    if prefab in city_plan.ASYM:
        return city_plan.ASYM[prefab][0] if widened else None
    n = city.lane_count(prefab)
    if not n or n % 2 or any(word in prefab for word in ("Oneway", "Asymmetric", "Highway")):
        return None
    return int(n) // 2


def _kind_text(city: City, prefab: str) -> str:
    return city.lane_text(prefab) + ("" if city.is_track(prefab) or city.lane_count(prefab) is None else "的路")


def _road_words(city: City, g: dict[str, Any]) -> tuple[str | None, str]:
    """（现在那张写什么，改后那张写什么）。"""
    size = f"长约 {max(10, round(g['size'] / 10) * 10):.0f} 米"
    level = "\n地下" if g["low"] else "\n高架" if g["high"] else ""
    if g["built"]:
        done = "已拆除" if g["op"] == "demolish" else f"已建成 {city.lane_text(g['new'])}"
        return done, done
    if g["op"] == "new":
        return None, f"新建 {city.lane_text(g['new'])}\n{size}{level}"
    before = f"现在 {city.lane_text(g['old'])}"
    if g["op"] == "demolish":
        return before, f"拆除\n{size}"
    if g["op"] == "flip":
        return before, f"翻向（{city.lane_text(g['new'])}）\n{size}"
    have, want = (_lanes_in(city, g["old"], False), _lanes_in(city, g["new"], True)) if g.get("approach") else (None, None)
    extra = f"\n进路口多 {want - have} 条" if have and want and want > have else ""
    return before, f"改成 {city.lane_text(g['new'])}\n{size}{extra}"


def _area(rect: list[float]) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _area_text(square: float) -> str:
    return f"{square / 1e4:.1f} 公顷" if square >= 1e4 else f"{square:.0f} 平方米"


def _zone_groups(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], float, int]]:
    """同样改法的几块并成一处写：(最大那块, 总面积, 块数)。"""
    out: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for item in items:
        if item["kind"] == "zone":
            out.setdefault((item["op"], item["zone"], tuple(item["was"]), item["built"], item["now"]), []).append(item)
    return [(max(group, key=lambda z: _area(z["rect"])), sum(_area(z["rect"]) for z in group), len(group)) for group in out.values()]


def _zone_words(z: dict[str, Any], square: float, count: int) -> tuple[str, str]:
    size = _area_text(square) if count == 1 else f"{count} 块共 {_area_text(square)}"
    was = "、".join(dict.fromkeys(map(zone_label, z["was"])))
    if z["built"]:
        done = f"{'已退区' if z['op'] == 'off' else zone_label(z['zone']) + ' 已划好'}\n{size}"
        return done, done
    if z["now"] == "partly":
        return f"现在 已划过{zone_label(z['zone'])}\n只划或只长了一部分", f"补划 {zone_label(z['zone'])}\n框 {size}（含已划）"
    if z["now"] == "unknown":
        return "现在 没长楼\n是否已划核不了", f"划 {zone_label(z['zone'])}\n{size}"
    if z["op"] == "new":
        return "现在 未划区", f"新划 {zone_label(z['zone'])}\n{size}"
    if z["op"] == "off":
        return f"现在 {was}", f"退区\n{size}"
    return f"现在 {was}", f"改成 {zone_label(z['zone'])}\n{size}"


def _draw_zone(panel: Panel, z: dict[str, Any], after: bool) -> None:
    x0, z0, x1, z1 = z["rect"]
    frame = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    now = [corners(box) for box in z.get("cells_boxes", [])] + [
        [(x - 4, y - 4), (x + 4, y - 4), (x + 4, y + 4), (x - 4, y + 4)] for x, y in z["cells"]]
    if z["built"] or z["now"] == "partly":  # 现场就是这样，两张画得一样，不用蓝色
        for shape in now:
            panel.shape(shape, 1.7, HIGHWAY, alpha=.6)
        if after and not z["built"]:
            panel.shape(frame, 1.6, CHANGE, alpha=.22)
    elif not after:
        for shape in now:
            panel.shape(shape, 1.7, BEFORE, alpha=.85)
    elif z["op"] != "off":
        panel.shape(frame, 1.6, CHANGE, alpha=.22)
    panel.shape(frame, 5.5, edge=CHANGE if after and not z["built"] and z["op"] != "off" else SOFT, lw=1.8, dashed=True)


def _wrap(words: str, room: float, size: float) -> list[str]:
    """中文按字宽折行，英文单词不从中间断。"""
    rows, used = [""], 0.0
    for part in re.findall(r"[A-Za-z0-9_.\-]+|.", words):
        wide = size * len(part) if ord(part[0]) > 255 else size * .56 * len(part)
        if used + wide > room and part not in "，。；：、）":
            rows.append("")
            used = 0.0
        rows[-1] += part
        used += wide
    return rows


def _auto_notes(city: City, items: list[dict[str, Any]], called: list[str], grown: int, blind: list[str],
                blocked: list[dict[str, Any]]) -> list[str]:
    out = [f"{'、'.join(blind)} 的路宽查不到，这部分会压到什么没量。以施工预演为准。"] if blind else []
    planned = [i for i in items if not i["built"]]
    what = [word for word, fits in (("加宽", lambda i: i["kind"] == "road" and i["op"] in ("replace", "widen")),
                                    ("新路", lambda i: i["kind"] == "road" and i["op"] == "new" and not i["low"]),
                                    ("新设施", lambda i: i["kind"] == "facility" and i["op"] == "add"),
                                    ("搬过来的设施", lambda i: i["kind"] == "facility" and i["op"] == "move"))
            if any(map(fits, planned))]
    listed = "、".join(f"{n} {called.count(n)} 座" for n in dict.fromkeys(called))
    if called or grown:
        out.append(f"量图：{'、'.join(what)}会压到" + "，另有".join(filter(None, (listed, f"自长楼 {grown} 栋" if grown else "")))
                   + "。拆不拆以施工预演为准。")
    elif what and not blind:
        out.append(f"量图：{'、'.join(what)}没压到现有设施和楼{"，但占住了现有的路，见下条" if blocked else ""}。以施工预演为准。")
    for name in dict.fromkeys(b["id"] for b in blocked):
        out.append(f"量图：{next(i['name'] for i in items if i['id'] == name)}（{name}）占住现有" + "、".join(
            f"{'高架' if b['high'] else ''}{_kind_text(city, b['road'])}约 {b['size']:.0f} 米" for b in blocked if b["id"] == name)
            + "。放不放得下以施工预演为准，要么挪位置，要么先改路。")
    for item in items:
        if item.get("off"):
            out.append(f"{item['id']}：现场已有同型的路，最多偏方案 {item['off']:.0f} 米，按已建成标。")
        if item["built"] and item.get("planned") not in (None, item.get("new")):
            out.append(f"{item['id']}：有约 {length(item['line']):.0f} 米，现场是{_kind_text(city, item['new'])}（{item['new']}），"
                       f"方案写的是 {item['planned']}，按现场标。")
    if any(i["kind"] == "road" and i["low"] for i in planned):
        out.append("蓝色虚线是地下段，地面的楼不算压到。")
    if any(i["kind"] == "road" and i["high"] for i in planned):
        out.append("高架段按桥面量，桥墩落点以预演为准。")
    raze = sum(len(i.get("raze") or []) for i in planned)
    if raze:
        out.append(f"退区框里要拆长出来的楼 {raze} 栋。")
    if len(planned) < len(items) and planned:
        out.append("标“已建成”“已拆除”“已划好”的现场已经如此，不算拟建。")
    return out


def render(city: City, given: dict[str, Any], items: list[dict[str, Any]], names: Names, out: Path, only: str | None = None) -> dict[str, Any]:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import Rectangle
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Noto Sans SC", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    snapshot = city.snapshot
    hit, grown = touched(city, items)
    if given.get("bbox"):
        box = [float(v) for v in given["bbox"]]
        outside = [f"{i['id']} 不在 bbox 里；改 bbox 或不写" for i in items
                   if not any(box[0] <= x <= box[2] and box[1] <= z <= box[3] for x, z in _points(i))]
        if outside:
            raise Mismatch(*dict.fromkeys(outside))
    else:
        box = auto_box([p for i in items for p in _points(i)] + [box_[0] for _, box_ in hit])
    wide, high = box[2] - box[0], box[3] - box[1]
    side = only is None and given.get("layout", "side" if wide < 1.15 * high else "stack") == "side"
    room = WIDTH_PX - 2 * MARGIN
    pw = (room - MARGIN) / 2 if side else room
    ph = min(pw * high / wide, 1250 if side or only else 760)
    if ph < pw * high / wide:  # 太高就两侧多留一点，比例不变
        extra = (high * pw / ph - wide) / 2
        box = [box[0] - extra, box[1], box[2] + extra, box[3]]
    planned = [i for i in items if not i["built"]]
    views = [(label, after) for label, after in (("现在", False), ("改后（拟建）" if planned else "改后（现场已如此）", True))
             if only in (None, "new" if after else "old")]
    top, cap = 150, 46
    rows = ([(top + cap, MARGIN + k * (MARGIN + pw)) for k in range(len(views))] if side
            else [(top + cap + k * (cap + ph + 18), MARGIN) for k in range(len(views))])
    y = max(row for row, _ in rows) + ph + 30
    over = [float(v) for v in given["overview"]] if given.get("overview") else None
    ow = oh = 0.0
    if over:
        ratio = (over[2] - over[0]) / (over[3] - over[1])
        ow = min(room * .56, 620 * ratio)
        oh = ow / ratio
    text_x, text_w = MARGIN + (ow + 34 if over else 0), room - (ow + 34 if over else 0)
    spots = jams(snapshot, box)
    called = [names(b["prefab"], _xz(b["position"])) for b, _ in hit]
    zones = [i for i in items if i["kind"] == "zone"]
    blind = unmeasured(city, items)
    blocked = occupied(city, items)
    auto = _auto_notes(city, items, called, grown, blind, blocked)
    tail = []
    if zones:
        raw = dict.fromkeys(z for i in zones for z in [i["zone"], *i["was"]] if z)
        tail.append("区划原名：" + "；".join(f"{zone_label(z)} = {z}" for z in raw))
        if not all(i["exact"] for i in zones):
            tail.append("快照里没有逐格区划，现在划着什么只按长出来的楼认，空着的已划格子看不出来。")
    if given.get("later"):
        tail.append("虚线只是打算，没有批，也没有核。")
    if spots and only != "new":
        tail.append("红点是现在排队最长的几处，数字是跟在队首后面停住的车。")
    notes = [(row, 27, INK) for row in _wrap(given.get("effect") or "", text_w, 27) if row]
    for note in [*auto, *(given.get("notes") or []), *tail]:
        notes += [(("· " if k == 0 else "  ") + row, 22, SOFT) for k, row in enumerate(_wrap(note, text_w - 40, 22))]
    height = y + max(oh + cap if over else 0, sum(size * 1.55 for _, size, _ in notes) + (cap if over else 10)) + MARGIN
    fig = plt.figure(figsize=(WIDTH_PX / DPI, height / DPI), dpi=DPI, facecolor="white")

    def write(x: float, top_px: float, words: str, size: float, color: str = INK, weight: str = "normal") -> None:
        fig.text(x / WIDTH_PX, 1 - top_px / height, words, fontsize=size * 72 / DPI, color=color, weight=weight, va="top")
    title = given["title"]
    write(MARGIN, 30, title, min(42, room / max(1, _text_width([title]))), weight="bold")
    game = snapshot.get("game_time") or (snapshot.get("city_overview") or snapshot.get("overview") or {}).get("gameDateTime") or ""
    lead = "拟建，未施工。" if planned else "这些改动现场都已做完。"
    write(MARGIN, 98, lead + (f"现状取自游戏 {game}，" if game else "现状取自") + f"快照 r{snapshot.get('revision', '?')}。"
          + ("两张图同范围、同比例。" if only is None else ""), 23, SOFT)
    tracks = any(i["kind"] == "road" and city.is_track(i["new"] or i["old"]) for i in items)
    panels = []
    for (ptop, pleft), (label, after) in zip(rows, views):
        write(pleft, ptop - cap + 6, label, 28, CHANGE if after else INK, "bold")
        panel = Panel(fig, (pleft, ptop, pw, ph), box, city)
        panel.base(tracks)
        panels.append((panel, after))
    roads = [i for i in items if i["kind"] == "road"]
    facilities = [i for i in items if i["kind"] == "facility"]
    labels = _groups(items, merge_new=True)
    for panel, after in panels:
        for item in roads:
            panel.keep_clear(item["line"], city.width(item["new" if after else "old"] or item["new"] or item["old"]) * panel.scale / 2)
        for z in zones:
            _draw_zone(panel, z, after)
        for item in roads:
            old, new, line = item["old"], item["new"], item["after" if after else "line"]
            if item["built"]:
                if new:
                    panel.road(line, city.width(new), HIGHWAY, 6, floor=4)
                    panel.ax.plot(*zip(*line), color=INK, lw=1.4, ls=(0, (4, 3)), zorder=7)
            elif not after:
                if old:
                    panel.road(line, city.width(old), BEFORE, 6, floor=4)
            elif not new:  # 拆掉的路：抹白，留一根虚线
                panel.road(line, city.width(old) + 3, PAPER, 6)
                panel.ax.plot(*zip(*line), color=INK, lw=1.8, ls=(0, (3, 3)), zorder=7)
            elif item["low"]:
                panel.ax.plot(*zip(*line), color=CHANGE, lw=max(city.width(new) * panel.scale, 5) * 72 / DPI, ls=(0, (2.4, 1)), zorder=7)
            else:
                panel.road(line, city.width(new) + 4, "white", 6)
                panel.road(line, city.width(new), CHANGE, 7, floor=5)
            shown = new if after else old
            # 图太小时箭头会把线盖白；翻向的非画不可
            if shown and "Oneway" in shown and (item["op"] == "flip" or city.width(shown) * panel.scale >= 8
                                                and length(line) * panel.scale >= 40):
                panel.arrows(line)
    for panel, after in panels:
        blocks = {}  # 划区的块先占住，别的字躲开
        for z in zones:
            x0, z0, x1, z1 = z["rect"]
            panel.keep_box([(x0, z0), (x1, z1)])
            blocks[z["id"]] = panel.taken[-1]
        if not after:
            panel.jam(spots)
        for item in facilities:  # 先把这一张画得出的占地都占住，字不压任何一座
            if item.get("from_box"):
                panel.keep_box(corners(item["from_box"]))
            if after or item["op"] != "move" or item["built"]:
                panel.keep_box(corners(item["box"]))
        for item in facilities:
            op, shape = item["op"], corners(item["box"])
            moving = corners(item["from_box"]) if item.get("from_box") else None
            label = None
            if item["built"]:
                panel.shape(shape, 9, HIGHWAY, INK, 1.8)
                label, edge = f"{item['name']}\n已建成", INK
            elif op == "add" and after:
                panel.shape(shape, 9, CHANGE, CHANGE, 3)
                unsure = "\n名字未核实" if item["unverified"] else ""
                label, edge = f"新建 {item['name']}{unsure}", CHANGE
            elif op == "remove":
                panel.shape(shape, 9, "none" if after else BEFORE, INK if after else "white", 2.2 if after else 1.5, dashed=after)
                label, edge = (f"{item['name']}\n拆掉", INK) if after else (f"要拆 {item['name']}", BEFORE)
            elif op == "move" and after:
                panel.shape(shape, 9, CHANGE, "white", 1.5)
                panel.shape(moving, 9, edge=INK, lw=2.2, dashed=True)
                start, end = item["from_box"][0], item["box"][0]
                panel.ax.annotate("", end, xytext=start, zorder=10, arrowprops={"arrowstyle": "-|>", "color": CHANGE, "lw": 2.5, "ls": "--"})
                label, edge = f"{item.get('becomes', item['name'])}\n搬到这里", CHANGE
            elif op == "move":
                panel.shape(moving, 9, BEFORE, "white", 1.5)
                panel.label_at(item["from_box"][0], f"要搬走 {item['name']}", BEFORE)
            if label:
                panel.label_at(item["box"][0], label, edge)
        if after:
            for (b, spot), name in zip(hit, called):
                panel.shape(corners(spot), 10, edge=INK, lw=2.4, dashed=True)
                panel.label_at(spot[0], f"会压到{name}", INK)
            for row in blocked:
                for part in row["parts"]:
                    panel.ax.plot(*zip(*part), color=INK, lw=2.4, ls=(0, (2.5, 1.5)), zorder=10)
                panel.label_at(cut(row["parts"][0], length(row["parts"][0]) / 2)[-1], f"占住现有{_kind_text(city, row['road'])}", INK)
            for _, spot in hit:  # 会压到的虚线框再占住，后面路上的字不压它
                panel.keep_box(corners(spot))
        shown = _zone_groups(items)
        reach = 160 / panel.scale  # 划区的字可能挪到框外这么远
        for road, line in zip(city.roads, city.lines) if shown else []:  # 划区的字不压路
            xs, zs = zip(*line)
            if any(min(xs) < z["rect"][2] + reach and max(xs) > z["rect"][0] - reach
                   and min(zs) < z["rect"][3] + reach and max(zs) > z["rect"][1] - reach for z in zones):
                panel.keep_clear(line, city.width(road["prefab"]) * panel.scale / 2)
        for z, square, count in shown:
            x0, z0, x1, z1 = z["rect"]
            panel.taken.remove(blocks[z["id"]])  # 自己这一块可以写字
            panel.label_at(((x0 + x1) / 2, (z0 + z1) / 2), _zone_words(z, square, count)[after],
                           CHANGE if after and not z["built"] else SOFT, 22)
            panel.taken.append(blocks[z["id"]])
        for g in labels:
            words = _road_words(city, g)[after]
            if words:
                panel.label_beside(g["line"], words, INK if g["built"] else CHANGE if after else BEFORE)
        panel.furniture()
    drawn = [panel for panel, _ in panels]
    if over:
        write(MARGIN, y, "全貌和后续" if given.get("later") else "全貌", 24, INK, "bold")
        small = Panel(fig, (MARGIN, y + cap, ow, oh), over, city)
        small.base(tracks)
        small.ax.add_patch(Rectangle((box[0], box[1]), box[2] - box[0], box[3] - box[1], fill=False, ec=INK, lw=1.6, zorder=15))
        for item in planned:
            if item["kind"] == "road":
                small.road(item["line"], city.width(item["new"] or item["old"]), CHANGE, 9, floor=6)
        for later in given.get("later") or []:
            via = [tuple(p) for p in later["via"]]
            line = city.route(via) if later.get("along_roads") else via
            small.ax.plot(*zip(*line), color=CHANGE, lw=3, ls=(0, (3, 2)), zorder=8)
            small.keep_clear(line, 8)
            small.label_beside(line, later["text"], CHANGE)
        small.furniture()
        drawn.append(small)
        write(text_x, y, "估算和说明", 24, INK, "bold")
        y += cap
    for words, size, color in notes:
        write(text_x, y, words, size, color, "bold" if size > 24 else "normal")
        y += size * 1.55
    fig.canvas.draw()
    clash = off = 0
    for panel in drawn:
        frame = panel.ax.get_window_extent()
        boxes = [t.get_bbox_patch().get_window_extent() for t in panel.texts]
        clash += sum(a.overlaps(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
        for i, note in enumerate(panel.texts):  # 引线穿过别的字也算压字
            if note.arrow_patch:
                start, end = panel.ax.transData.transform(note.xy), (boxes[i].p0 + boxes[i].p1) / 2
                clash += sum(_crosses(tuple(start), tuple(end), (b.x0, b.y0, b.x1, b.y1)) for j, b in enumerate(boxes) if j != i)
        off += sum(b.x0 < frame.x0 or b.x1 > frame.x1 or b.y0 < frame.y0 or b.y1 > frame.y1 for b in boxes)
    from PIL import Image
    raw = io.BytesIO()
    fig.savefig(raw, dpi=DPI, format="png")
    plt.close(fig)
    picture = Image.open(raw).convert("RGB")
    out.parent.mkdir(parents=True, exist_ok=True)
    for quality in (90, 80, 70, 55):
        picture.save(out, quality=quality, optimize=True)
        if out.stat().st_size <= MAX_BYTES:
            break
    return {"ok": True, "out": str(out), "bytes": out.stat().st_size, "size": list(picture.size), "bbox": [round(v) for v in box],
            "text_overlaps": int(clash), "text_off_frame": int(off),
            "works": [{"id": g["id"], "old": g["old"], "new": g["new"], "length_m": round(g["size"])} for g in _groups(items) if not g["built"]],
            "facilities": [{"id": i["id"], "op": i["op"], "name": i["name"], "at": [round(v) for v in i["at"]],
                            **({"unverified_name": i["prefab"]} if i.get("unverified") else {})}
                           for i in facilities if not i["built"]],
            "zones": [{"id": i["id"], "op": i["op"], "zone": i["zone"], "was": i["was"], "area_ha": round(_area(i["rect"]) / 1e4, 2),
                       **({"now": i["now"]} if i["now"] else {})} for i in zones if not i["built"]],
            "built": list(dict.fromkeys(i["id"] for i in items if i["built"])),
            "touches_facilities": [{"prefab": b["prefab"], "at": [round(v) for v in _xz(b["position"])]} for b, _ in hit],
            "touches_grown": grown,
            "touches_roads": [{"id": b["id"], "road": b["road"], "length_m": round(b["size"]), "elevated": b["high"],
                               "at": [round(v) for v in cut(b["parts"][0], length(b["parts"][0]) / 2)[-1]]} for b in blocked],
            "off_plan": [{"id": i["id"], "m": round(i["off"], 1)} for i in roads if i.get("off")],
            "built_as_other": [{"id": i["id"], "now": i["new"], "plan": i["planned"], "length_m": round(length(i["line"]))}
                               for i in roads if i["built"] and i.get("planned") not in (None, i["new"])],
            **({"width_unknown": blind} if blind else {}),
            "jams": [{"at": [round(x), round(z)], "vehicles": n} for (x, z), n in spots]}


def _undrawable(plan: dict[str, Any], name: str) -> str | None:
    """编号在方案里、但不在 PLAN_KEYS 时，说在哪一类里、为什么画不了；画得了返回 None。"""
    key, item = next(((key, item) for key, items in plan.items() if isinstance(items, list) for item in items
                      if isinstance(item, dict) and item.get("id") == name), ("", {}))
    if not key:
        return f"方案的 {'、'.join((*PLAN_KEYS, *REWORK_KEYS))} 里没有 {name}"
    if key == "relocations":
        return None
    if key == "roundabouts":
        return None if len(plan_rework.ring_ends(item)) >= 3 else (
            f"{name}：环岛还没有 legs（接到环上的现状路），画不出来；先跑 city_plan.py validate，把它给出的 legs 原样填进方案")
    kind = item.get("kind") if key == "removals" else None
    if kind == "building":
        return None
    return f"{name}：在方案的 {key} 里，" + {
        "net": "拆的是管线或步道，这里只画道路和轨道", "stop": "拆的是站牌，快照里没有占地，画不了", "tree": "拆的是树，快照里没有占地，画不了",
        "line": "拆的是公交或轨道线路，地面上没有东西要拆，不用对比图", "district": "删的是行政区，地面上没有东西要拆，不用对比图",
    }.get(kind, "这一类不画对比图")


def from_plan(plan: dict[str, Any], ids: list[str]) -> dict[str, Any]:
    # 改建条目 with 里的配套新路一起画
    ids = [*ids, *(ref for item in plan.get("roadworks") or [] if item.get("id") in ids for ref in item.get("with") or [])]
    out = {key: [item for item in plan.get(key) or [] if item.get("id") in ids] for key in (*PLAN_KEYS, *REWORK_KEYS)}
    known = {item["id"] for key in PLAN_KEYS for item in out[key]}
    errors = [said for name in dict.fromkeys(ids) if name not in known and (said := _undrawable(plan, name))]
    if errors or not ids:
        raise Mismatch(*errors or ["--ids 是空的"])
    ring = plan_rework.expanded({"roundabouts": out["roundabouts"]})  # 环岛换成铺环的新路和拆环内短段
    for key in ("links", "roadworks"):
        out[key] += ring.get(key) or []
    out["demolish"] = [{"id": item["id"], "prefab": item["name"], "at": item["at"]} for item in out["removals"]]
    return {**out, "nodes": [*(plan.get("nodes") or []), *(ring.get("nodes") or [])], "prefabs": plan.get("prefabs") or {}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="新旧对比图（改动文件的写法见脚本开头）", allow_abbrev=False)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--changes", help="改动数据文件")
    parser.add_argument("--plan", help="方案或分块 JSON，配 --ids")
    parser.add_argument("--ids", nargs="+", default=[])
    parser.add_argument("--bbox", help="x0,z0,x1,z1；不给按改动范围自动取")
    parser.add_argument("--title")
    parser.add_argument("--effect")
    parser.add_argument("--pair", action="store_true", help="另出旧、新两张单图（approve --compare 用）")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        given = load_json(args.changes) if args.changes else {}
        unknown = [key for key in given if key not in (*BUILD_KEYS, *OTHER_KEYS)]
        if unknown:
            raise Mismatch(*(f"改动文件里不认识的键 {key!r}（会漏画）；只认 {'、'.join((*OTHER_KEYS, *BUILD_KEYS))}" for key in unknown))
        snapshot = load_json(args.snapshot)
        plan: dict[str, Any] = {}
        if args.plan:
            plan = load_json(args.plan)
            plan = {**plan, **(plan.get("set") or {})}  # 分块把条目放在 set 里
            if plan.get("save_id") and snapshot.get("save_id") and plan["save_id"] != snapshot["save_id"]:
                raise Mismatch(f"方案属于存档 {plan['save_id']}，快照是 {snapshot['save_id']}；换同一存档的快照")
            chosen = from_plan(plan, args.ids)
            merged = {key: [*chosen[key], *(given.get(key) or [])] for key in (*PLAN_KEYS, "demolish", "nodes")}
            snapshot = plan_rework.prepared({"roundabouts": chosen["roundabouts"]}, snapshot, city_plan)  # 腿先在环上切开，才对得上要拆的短段
            given = {**given, **merged, "relocations": chosen["relocations"], "prefabs": {**chosen["prefabs"], **(given.get("prefabs") or {})}}
        given.update({key: value for key, value in (("title", args.title), ("effect", args.effect)) if value})
        if args.bbox:
            given["bbox"] = [float(v) for v in args.bbox.split(",")]
        if not given.get("title") or given.get("bbox") and len(given["bbox"]) != 4:
            raise Mismatch("要写 title；bbox 要么不写，要么写 x0,z0,x1,z1 四个数")
        city = City(snapshot, given.get("prefabs"))
        items, names = resolve(city, given, plan)
        out = Path(args.out)
        report = render(city, given, items, names, out)
        if args.pair:
            report["pair"] = {side: str(out.with_name(f"{out.stem}-{side}{out.suffix}")) for side in ("old", "new")}
            for side, path in report["pair"].items():
                render(city, given, items, names, Path(path), side)
    except Mismatch as exc:
        print(json.dumps({"ok": False, "error": f"对不上现状或输入不全：{exc}", "mismatches": exc.rows}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
