"""plan_site.py — 从完整快照里取一小块现场给规划局看：排队位置清单、全图高速口子、框内路网、沿路取段。

plan_parts.py brief 的 --jams、--highways、--box、--along 调用，只读快照，不单独运行，也不判断能不能建。
每页压在 PAGE_BYTES 以内；坐标和高程是快照原值，"离地"是路面减地面，就是方案节点 elev 的口径。
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from typing import Any

import city_plan as cp
from _common import CLASS_CN

PAGE_BYTES = 4096
NEAR_M = 250.0  # 队首离得比这近的归成一处
LOOK_M = 400.0  # --jams 建议的框从队首往四边各取这么远
MAX_BOX_M = 1600.0  # 再大就看不过来，分几次取
FORK_LOOK_M = 3000.0  # 顺着高速找下一个口子，找到这么远为止


def _pages(head: dict[str, Any], rows: list[tuple[str, str]], page: int) -> dict[str, Any]:
    """rows 是（段名，一行）；按页装满，同一段跨页时段名重复。"""
    size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    room = PAGE_BYTES - size({**head, "page": "99/99"}) - 8
    pages: list[dict[str, list[str]]] = [{}]
    used = 0
    for section, row in rows:
        need = size([row]) + (0 if section in pages[-1] else size({section: []}))
        if used + need > room and pages[-1]:
            pages.append({})
            used, need = 0, size([row]) + size({section: []})
        pages[-1].setdefault(section, []).append(row)
        used += need
    if not 1 <= page <= len(pages):
        raise ValueError(f"PAGE_RANGE: 共 {len(pages)} 页")
    return {**head, "page": f"{page}/{len(pages)}", **pages[page - 1]}


def _roads(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    roads = cp._existing_roads(snapshot)
    if not roads:
        raise ValueError("DATA_MISSING: 快照缺 road_graph.roads")
    return roads


def _head(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {key: snapshot.get(key) for key in ("save_id", "run_id", "revision")}


def _highway(road: dict[str, Any]) -> bool:
    return "highway" in str(road.get("prefab")).lower()


def _lanes(prefab: str) -> int | None:
    found = re.search(r"- (\d+) lanes?$", prefab, re.I)
    return int(found[1]) if found else None


def _n(value: Any) -> str:
    return "?" if not cp._is_num(value) else f"{round(value, 1) + 0.0:.1f}".removesuffix(".0")


def _heads(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    block = snapshot.get("vehicles")
    rows = block.get("queueHeads") if isinstance(block, dict) else None
    return [r for r in rows if cp._is_num(((r.get("location") or {}).get("position") or {}).get("x"))] if isinstance(rows, list) else None


def _head_row(row: dict[str, Any]) -> str:
    at = row["location"]
    why = "、".join(f"{k}×{v}" for k, v in (row.get("headWaitingFor") or {}).items())
    kinds = "、".join(f"{k}×{v}" for k, v in (row.get("headVehicleTypes") or {}).items())
    light = "，有红绿灯" if at.get("trafficLights") else ""
    toward = f"，朝 {_n(row['heading'])}°" if cp._is_num(row.get("heading")) else ""
    return (f"({_n(at['position']['x'])},{_n(at['position']['z'])}) {at.get('prefab')} 压 {row.get('vehiclesQueued')} 辆"
            f"{toward}{light}，队首在等 {why or '未知'}（{kinds or '车型未知'}）")


def jams(snapshot: dict[str, Any], page: int = 1) -> dict[str, Any]:
    """排队位置归成一处一处，从重到轻，附离最近高速多远和建议的框。"""
    heads = _heads(snapshot)
    if heads is None:
        raise ValueError("DATA_MISSING: 快照缺 vehicles.queueHeads")
    fast = [cp._road_points(road) for road in _roads(snapshot) if _highway(road)]
    left = sorted(heads, key=lambda r: -(r.get("vehiclesQueued") or 0))
    rows = []
    while left:
        at = left[0]["location"]["position"]
        spot = (at["x"], at["z"])
        near = [r for r in left if cp.dist(spot, (r["location"]["position"]["x"], r["location"]["position"]["z"])) <= NEAR_M]
        left = [r for r in left if not any(r is one for one in near)]
        gap = min((cp._nearest(line, spot)[0] for line in fast), default=None)
        box = " ".join(str(round(v)) for v in (spot[0] - LOOK_M, spot[1] - LOOK_M, spot[0] + LOOK_M, spot[1] + LOOK_M))
        rows.append(("排队", f"共 {sum(r.get('vehiclesQueued') or 0 for r in near)} 辆／{len(near)} 处；最重 {_head_row(near[0])}；"
                           f"离高速 {'无' if gap is None else round(gap)} m；--box {box}"))
    how = f"按最重那处的压车数从多到少，{NEAR_M:.0f} m 内归成一处；快照最多给 100 个队首，没列出不等于不堵。用 --box 看其中一处"
    return _pages({**_head(snapshot), "how": how}, rows, page)


def _heading(line: list[Any], leaving: bool) -> float:
    """在线的起点驶离（leaving）或在终点驶入时的方位角：0 朝 +z，90 朝 +x。"""
    line = line if leaving else line[::-1]
    a, b = line[0], next((p for p in line[1:] if cp.dist(line[0], p) > 0.5), line[-1])
    if not leaving:
        a, b = b, a
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


class _Highways:
    """高速按行车方向连成的图。双向高速两个方向各算一条；桥给的单行路从起点驶向终点。"""

    def __init__(self, roads: list[dict[str, Any]], junctions: dict[Any, dict[str, Any]]) -> None:
        self.junctions = junctions
        self.places = {road[end + "Node"]: road[end] for road in roads for end in ("start", "end")}
        self.lines = [cp._road_points(road) for road in roads]
        self.roads = roads
        self.out: dict[Any, list[tuple[int, Any, bool]]] = defaultdict(list)   # 节点 → 驶离的（路段, 另一端, 是否逆着画线）
        self.into: dict[Any, list[tuple[int, Any, bool]]] = defaultdict(list)
        self.streets: dict[Any, list[int]] = defaultdict(list)                 # 节点 → 接着的地面路
        for i, road in enumerate(roads):
            a, b = road["startNode"], road["endNode"]
            if not _highway(road):
                self.streets[a].append(i)
                self.streets[b].append(i)
                continue
            for tail, head, back in ((a, b, False), (b, a, True)) if not cp._is_oneway(str(road["prefab"])) else ((a, b, False),):
                self.out[tail].append((i, head, back))
                self.into[head].append((i, tail, back))

    def nodes(self) -> set[Any]:
        return {*self.out, *self.into}

    def lanes(self, i: int, node: Any, leaving: bool) -> str:
        """这条路在这个节点驶离或驶入的车道数；双向的先取路口读数，没有就按两边对半，不对称的写 ?。"""
        road = self.roads[i]
        if cp._is_oneway(str(road["prefab"])):
            return str(_lanes(str(road["prefab"])) or "?")
        for way in (self.junctions.get(node) or {}).get("approaches") or []:
            if way.get("road") == road.get("road"):
                return str(way.get("lanesOut" if leaving else "lanesIn") or "?")
        total = None if "asymmetric" in str(road["prefab"]).lower() else _lanes(str(road["prefab"]))
        return str(total // 2) if total else "?"

    def kind(self, node: Any) -> str:
        """分流、合流只数不是同一条路来回的方向。"""
        if (self.junctions.get(node) or {}).get("outsideConnection"):
            return "通城外"
        if self.streets.get(node):
            return "接地面路"
        out, into = ({i for i, *_ in ways.get(node) or []} for ways in (self.out, self.into))
        if len(out | into) == 1:
            return "断头"
        # 有一条进路能驶向两条别的路就是分流；有一条出路能由两条别的路驶入就是合流。
        split = any(len(out - {i}) > 1 for i in into)
        join = any(len(into - {i}) > 1 for i in out)
        return "分合流口" if split and join else "分流口" if split else "合流口" if join else "中间点"

    def follow(self, i: int, node: Any, ahead: bool) -> str:
        """沿路段 i 驶到 node 再往前（ahead 为假是逆着车流往上游），走到第一个不是中间点的地方。"""
        gone, seen = cp.polyline_length(self.lines[i]), {i}
        ways = self.out if ahead else self.into
        while (kind := self.kind(node)) == "中间点" and gone < FORK_LOOK_M:
            step = next(((k, far) for k, far, _ in ways.get(node) or [] if k not in seen), None)
            if step is None:
                kind = "断头"
                break
            i, node = step
            seen.add(i)
            gone += cp.polyline_length(self.lines[i])
        if kind == "中间点":
            return f"{FORK_LOOK_M:.0f} m 内没有口子"
        at = self.places[node]
        return f"{gone:.0f} m 到{kind}({_n(at['x'])},{_n(at['z'])})"

    def row(self, node: Any, name: str, lift: str) -> str:
        """一个高速节点：在哪、多高、什么口，每条出路和来路各通到哪里。"""
        at, junction = self.places[node], self.junctions.get(node) or {}
        parts = [f"{name}({_n(at['x'])},{_n(at['z'])}) {self.kind(node)}，路面高 {_n(at.get('y'))} 离地 {lift}"]
        streets = Counter(str(self.roads[i]["prefab"]) for i in self.streets.get(node) or [])
        if streets:
            parts.append("地面路 " + "、".join(streets))
        parts += [text for text, on in (("红绿灯", junction.get("trafficLights")), ("环岛", junction.get("roundabout"))) if on]
        spot = junction.get("position") or {}
        if cp._is_num(spot.get("x")) and cp._is_num(spot.get("z")) and cp.dist((at["x"], at["z"]), (spot["x"], spot["z"])) > 1.0:
            parts.append(f"路口实体在({_n(spot['x'])},{_n(spot['z'])})，和路端对不齐，接这里以预演为准")
        for text, ways, ahead in (("往前", self.out, True), ("来自", self.into, False)):
            for i, far, back in ways.get(node) or []:
                if not ahead and not cp._is_oneway(str(self.roads[i]["prefab"])):
                    continue  # 双向高速来去同一条路，往前里写过了
                line = self.lines[i][::-1] if back else self.lines[i]
                parts.append(f"{text} 朝 {_heading(line, ahead):.0f}° {self.lanes(i, node, ahead)} 道 {self.follow(i, far, ahead)}")
        return "；".join(parts)


def _look(snapshot: dict[str, Any]) -> tuple[_Highways, dict[Any, dict[str, Any]], Any]:
    """高速图、路口读数和“路面离地多高”。水面上从水面起算，和方案节点 elev 一致。"""
    terrain = cp._usable_terrain(snapshot)
    junctions = {(j.get("node") or {}).get("index"): j for j in (snapshot["road_graph"].get("junctions") or [])}

    def lift(at: dict[str, Any]) -> str:
        level = cp.sc._terrain_height_at(terrain, at["x"], at["z"])[0] if terrain and cp._is_num(at.get("y")) else None
        return "?" if level is None else _n(at["y"] - level - cp._water_depth(terrain, (at["x"], at["z"])))

    return _Highways(_roads(snapshot), junctions), junctions, lift


def highways(snapshot: dict[str, Any], page: int = 1) -> dict[str, Any]:
    """全图高速的分合流口、接地面路的口子、断头和通城外的口子，挑立交位置用。"""
    net, _, lift = _look(snapshot)
    rows = [("高速口子", net.row(node, "", lift(net.places[node]))) for node in
            sorted(net.nodes(), key=lambda n: (net.places[n]["x"], net.places[n]["z"])) if net.kind(node) != "中间点"]
    how = "从西到东；往前、来自写的是顺着、逆着车流走到下一个口子的距离，两个口子隔得远的地方才放得下新立交。细看用 --box"
    return _pages({**_head(snapshot), "how": how}, rows, page)


def site(snapshot: dict[str, Any], box: list[float], page: int = 1) -> dict[str, Any]:
    """框内的路段、节点、可接高速的点、排队、轨道、建筑和地形。"""
    x0, x1 = sorted((box[0], box[2]))
    z0, z1 = sorted((box[1], box[3]))
    if not all(map(math.isfinite, box)) or not (0 < x1 - x0 <= MAX_BOX_M and 0 < z1 - z0 <= MAX_BOX_M):
        raise ValueError(f"BOX_RANGE: 框的每边要在 0 到 {MAX_BOX_M:.0f} m 之间，更大的分几次取")
    inside = lambda x, z: x0 <= x <= x1 and z0 <= z <= z1
    crosses = lambda line: any(inside(*p) for p, _ in cp._samples(line, 8.0)) or any(inside(*p) for p in line)
    net, junctions, lift = _look(snapshot)
    terrain = cp._usable_terrain(snapshot)
    mine = [i for i, line in enumerate(net.lines) if crosses(line)]
    mine.sort(key=lambda i: (not _highway(net.roads[i]), str(net.roads[i]["prefab"]), net.lines[i][0]))
    names: dict[Any, str] = {}
    for i in mine:
        for end in ("startNode", "endNode"):
            names.setdefault(net.roads[i][end], f"n{len(names) + 1}")
    kinds = {prefab: f"{'H' if 'highway' in prefab.lower() else 'R'}{i}" for i, prefab in
             enumerate(dict.fromkeys(str(net.roads[i]["prefab"]) for i in mine), 1)}

    rows: list[tuple[str, str]] = [("路型", f"{short}={prefab}（{CLASS_CN.get(cp.norm_class(prefab), '未分类')}）") for prefab, short in kinds.items()]
    fast = net.nodes()
    rows += [("高速节点", net.row(node, name, lift(net.places[node]))) for node, name in names.items() if node in fast]
    legs: dict[Any, list[int]] = defaultdict(list)
    for i, road in enumerate(net.roads):
        legs[road["startNode"]].append(round(_heading(net.lines[i], True)))
        legs[road["endNode"]].append(round((_heading(net.lines[i], False) + 180) % 360))
    for node, name in names.items():
        if node in fast:
            continue
        at, junction = net.places[node], junctions.get(node) or {}
        signs = [text for text, on in (("红绿灯", junction.get("trafficLights")), ("环岛", junction.get("roundabout")),
                                       ("通城外", junction.get("outsideConnection"))) if on]
        rows.append(("地面节点 x,z 路面高 离地 各条路朝向", " ".join([
            name, f"{_n(at['x'])},{_n(at['z'])}", _n(at.get("y")), lift(at), "/".join(map(str, sorted(legs[node]))), *signs])))
    for i in mine:
        road, line = net.roads[i], net.lines[i]
        marks = [text for text, on in (("弯", len(line) > 2), ("地图自带", road.get("native")), ("建筑自带", road.get("partOfBuilding"))) if on]
        rows.append(("路段 起>止 路型 长m 流量 流畅%", " ".join([
            f"{names[road['startNode']]}>{names[road['endNode']]}", kinds[str(road["prefab"])], f"{cp.polyline_length(line):.0f}",
            _n(road.get("volume")), _n(road.get("flowPercent")), *marks])))
    tracks = cp._existing_tracks(snapshot)
    if tracks is None:
        rows.append(("轨道", "快照没有轨道数据，不等于没有轨道"))
    for track in tracks or []:
        line = cp._road_points(track)
        if crosses(line):
            rows.append(("轨道", " ".join([str(track.get("prefab")), *(f"({_n(track[end]['x'])},{_n(track[end]['z'])}) 高 {_n(track[end].get('y'))} 离地 "
                                         f"{lift(track[end])}" for end in ("start", "end"))])))
    heads = _heads(snapshot)
    if heads is None:
        rows.append(("排队", "快照没有队首数据，不等于不堵"))
    for row in heads or []:
        if inside(row["location"]["position"]["x"], row["location"]["position"]["z"]):
            rows.append(("排队", _head_row(row)))

    frame = cp._box(((x0 + x1) / 2, (z0 + z1) / 2), 0.0, x1 - x0, z1 - z0)
    grown: Counter[tuple[int, int]] = Counter()
    for item, shape in cp._buildings(snapshot):
        wide, deep = shape[2] * 2, shape[3] * 2
        if not (cp._overlaps(frame, shape) or inside(*shape[0])):
            continue
        if cp.is_growable(item.get("prefab"), item.get("kind")):
            if inside(*shape[0]):
                grown[(int((shape[0][0] - x0) // 100), int((shape[0][1] - z0) // 100))] += 1
        else:
            rows.append(("设施和地标（要让开）", f"{item.get('prefab')} [{item.get('kind')}] 中心 {_n(shape[0][0])},{_n(shape[0][1])} "
                                          f"占地 {_n(wide)}×{_n(deep)} 朝向 {_n(item.get('facingDegrees'))}°" + ("" if wide else "（没有占地尺寸）")))
    for (i, k), count in sorted(grown.items()):
        rows.append(("自长楼 每 100 m 见方", f"{_n(x0 + i * 100)},{_n(z0 + k * 100)} 起：{count} 栋"))
    if terrain:
        step = max(float(terrain["cellSize"]), (x1 - x0) / 12, (z1 - z0) / 12)
        xs = [x0 + step * i for i in range(int((x1 - x0) // step) + 1)]
        title = f"地面高程，每 {step:.0f} m 一点，各列 x= " + " ".join(f"{x:.0f}" for x in xs)
        for i in range(int((z1 - z0) // step) + 1):
            z = z0 + step * i
            cells = [("?" if (h := cp.sc._terrain_height_at(terrain, x, z)[0]) is None else f"{h:.0f}")
                     + ("水" if cp._water_depth(terrain, (x, z)) > 0 else "") for x in xs]
            rows.append((title, f"z={z:.0f}: " + " ".join(cells)))
    else:
        rows.append(("地面高程", "快照缺完整地形，离地都是未知"))
    how = ("单行路 起>止 就是行车方向；方位角 0 朝 +z、90 朝 +x；离地就是方案节点 elev 的口径；流畅 100 是不堵。接现有路把方案节点放在节点坐标上。双向高速来去走同一条路，只写往前。"
           "弯道控制点和改建清单用 --along 取")
    return _pages({**_head(snapshot), "box": [x0, z0, x1, z1], "how": how}, rows, page)


def along(snapshot: dict[str, Any], start: list[float], end: list[float], page: int = 1) -> dict[str, Any]:
    """沿现状路从一点到另一点的路段，一行一段，原样填进 roadworks 或 upgrades 的 segments。"""
    if not all(map(math.isfinite, (*start, *end))):
        raise ValueError("BAD_ARGS: --along 要四个数")
    found = cp.existing_segments(snapshot, (start[0], start[1]), (end[0], end[1]))
    rows = [("segments", json.dumps(seg, ensure_ascii=False, separators=(",", ":"))) for seg in found]
    return _pages({**_head(snapshot), "count": len(found), "how": "每行是一段的 JSON，按行车方向排好；几页的接起来就是 segments"}, rows, page)
