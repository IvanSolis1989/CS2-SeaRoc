"""补核原方案路段在当前路网里的连续线位，只用于按清单放地。"""
from __future__ import annotations

import functools
import math
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable

import city_plan as cp
import source_contract as sc


NODE_AGREEMENT_M = 1.0  # 两条边的同一现场节点，坐标及高度也须一致
SAMPLE_M = 4.0


def road_ref(road: dict[str, Any]) -> tuple[int, int] | None:
    ref = road.get("road")
    if not isinstance(ref, dict):
        return None
    index, version = ref.get("index"), ref.get("version")
    return (index, version) if all(type(v) is int and v > 0 for v in (index, version)) else None


@dataclass(frozen=True)
class _Curve:
    points: list[cp.Point]
    distance: list[float]
    ys: tuple[float, float, float, float]

    def height(self, at: float) -> float:
        length = self.distance[-1] * at
        before = min(len(self.distance) - 2, max(0, bisect_right(self.distance, length) - 1))
        lo, hi = self.distance[before:before + 2]
        t = (before + ((length - lo) / (hi - lo) if hi > lo else 0)) / (len(self.distance) - 1)
        u = 1.0 - t
        a, b, c, d = self.ys
        return u ** 3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t ** 3 * d


@dataclass(frozen=True)
class _Span:
    index: int
    entry: str
    exit: str
    first: float
    last: float


@dataclass(frozen=True)
class Match:
    reason: str
    roads: tuple[int, ...] = ()
    candidates: tuple[int, ...] = ()


def legacy_overlap(piece: cp.Piece, roads: list[dict[str, Any]]) -> bool:
    """同一连通分量也可能含完全重合的两条边。共享端点本身不算重合。"""
    if len(roads) < 2:
        return False
    ranges = []
    for road in roads:
        line = cp._road_points(road)
        ranges.append(sorted(cp._nearest(piece.points, p)[1] for p in (line[0], line[-1])))
    length = cp.polyline_length(piece.points)
    tail = 0.0
    for first, last in sorted(ranges):
        if (min(tail, last) - first) * length > NODE_AGREEMENT_M:
            return True
        tail = max(tail, last)
    return False


class Readback:
    def __init__(self, pieces: list[cp.Piece], roads: list[dict[str, Any]], terrain: dict[str, Any],
                 approved: Callable[[int], bool]) -> None:
        self.pieces, self.roads, self.terrain, self.approved = pieces, roads, terrain, approved
        self.current, self.planned = cp._Nearby(), cp._Nearby()
        self.lines = [cp._road_points(road) for road in roads]
        self.touching: dict[int, list[tuple[int, str]]] = defaultdict(list)
        self.native = functools.cache(self._native_curve)
        for i, road in enumerate(roads):
            self.current.add(i, self.lines[i])
            for end in ("start", "end"):
                node = road.get(end + "Node")
                if type(node) is int and node > 0:
                    self.touching[node].append((i, end))
        for i, piece in enumerate(pieces):
            self.planned.add(i, piece.points)

    def _native_curve(self, index: int) -> _Curve | None:
        road = self.roads[index]
        start, end, controls = road["start"], road["end"], road.get("controls")
        if road_ref(road) is None or road.get("partOfBuilding") is not False or sc.road_curve_points(road) is None:
            return None
        if not all(cp._is_num(v) for v in (start["y"], end["y"], controls[1], controls[4])):
            return None
        nodes = (road["startNode"], road["endNode"])
        if not all(type(n) is int and n > 0 for n in nodes) or nodes[0] == nodes[1]:
            return None
        path = (start["x"], start["z"]), ((controls[0], controls[2]), (controls[3], controls[5])), (end["x"], end["z"])
        points = cp._polyline(path)
        marks = [0.0]
        for a, b in zip(points, points[1:]):
            marks.append(marks[-1] + math.dist(a, b))
        return _Curve(points, marks, (start["y"], controls[1], controls[4], end["y"])) if marks[-1] else None

    def _fits(self, piece: cp.Piece, p: cp.Point, at: float, curve: _Curve, f: float) -> bool:
        deck = cp._deck(self.terrain, piece, at, p)
        actual = curve.height(f)
        if deck is None or abs(actual - deck) >= cp.LEVEL_GAP_M:
            return False
        if abs(piece.elevation(at)) < cp.LEVEL_GAP_M:
            return True
        ground = cp._surface(self.terrain, p, 0.0)
        return ground is not None and abs(actual - deck) < abs(actual - ground)

    def _span(self, i: int, piece: cp.Piece, length: float, snap: float) -> _Span | None:
        if (curve := self.native(i)) is None:
            return None
        road, line = self.roads[i], piece.points
        ends = [cp._nearest(line, p)[1] for p in (curve.points[0], curve.points[-1])]
        forward = ends[0] < ends[1]
        first, last = sorted(ends)
        if (last - first) * length < min(1.0, length / 4):
            return None
        directed = cp._is_oneway(road["prefab"]) or cp._is_ramp(road["prefab"]) or cp._is_oneway(piece.prefab) or cp._is_ramp(piece.prefab)
        if (directed and not forward
                or piece.toward and math.dist(curve.points[0], piece.toward) < math.dist(curve.points[-1], piece.toward)):
            return None
        divisions = max(2, math.ceil((last - first) * length / SAMPLE_M))
        stations = {first + (last - first) * k / divisions for k in range(divisions + 1)}
        if first <= 0.5 <= last:
            stations.add(0.5)
        prior = None
        for at in sorted(stations):
            p = cp._along(line, at)
            gap, f = cp._nearest(curve.points, p)
            if gap > cp._reach(at, snap) or not self._fits(piece, p, at, curve, f):
                return None
            if cp._aligned(line, curve.points, at, f) != (1 if forward else -1):
                return None
            if prior is not None and ((f < prior) if forward else (f > prior)):
                return None
            prior = f
        # 对照现场曲线中投影落在方案内的部分，取样空隙里的弯出去又折回也算偏离。
        for p, f in cp._samples(curve.points, SAMPLE_M):
            gap, at = cp._nearest(line, p)
            if first < at < last and (gap > cp._reach(at, snap) or not self._fits(piece, cp._along(line, at), at, curve, f)):
                return None
        return _Span(i, "start" if forward else "end", "end" if forward else "start", first, last)

    def _same_node(self, i: int, end: str, other: int, side: str) -> bool:
        a, b = self.roads[i][end], self.roads[other][side]
        return math.dist(tuple(a[c] for c in ("x", "y", "z")), tuple(b[c] for c in ("x", "y", "z"))) <= NODE_AGREEMENT_M

    def _joined_anchor(self, piece: cp.Piece, i: int, end: str, p: cp.Point) -> bool:
        """现场共节点的邻边还须对上原方案在该点的接入线，不能只凭一个近处路口。"""
        for j, gap, at in self.planned.close(p):
            neighbor = self.pieces[j]
            if neighbor is piece or neighbor.phase > piece.phase or gap > NODE_AGREEMENT_M or not self.approved(neighbor.phase):
                continue
            nominal_y = piece.e1 if p == piece.path[0] else piece.e2
            if abs(neighbor.elevation(at) - nominal_y) >= cp.LEVEL_GAP_M - 1:
                continue
            node = self.roads[i][end + "Node"]
            for other, side in self.touching[node]:
                if other == i or not self._same_node(i, end, other, side):
                    continue
                if self.roads[other]["prefab"].casefold() not in neighbor.prefabs or (curve := self.native(other)) is None:
                    continue
                # 从原规划接点分别查可能的两个去向，只认真实邻边向外延伸的那一侧。
                length = cp.polyline_length(neighbor.points)
                for target in (0.0, 1.0):
                    reach = min(abs(at - target) * length, 32.0)
                    if reach < cp.SNAP_M:
                        continue
                    direction = 1 if target > at else -1
                    interior = at + direction * reach / length
                    sample = cp._along(neighbor.points, interior)
                    offset, f = cp._nearest(curve.points, sample)
                    if (offset <= cp.BUILT_OFFSET_M and self._fits(neighbor, sample, interior, curve, f)
                            and cp._aligned(neighbor.points, curve.points, interior, f) == direction * (1 if side == "start" else -1)
                            and abs(f - (0.0 if side == "start" else 1.0)) * curve.distance[-1] >= cp.SNAP_M / 2):
                        return True
        return False

    def _anchor(self, piece: cp.Piece, span: _Span, first: bool, snap: float) -> bool | None:
        """False 为几何原位，True 为有实证的吸附偏移，None 为不可确认。"""
        p = piece.path[0 if first else 2]
        curve = self.native(span.index)
        gap, f = cp._nearest(curve.points, p)
        if not self._fits(piece, p, 0.0 if first else 1.0, curve, f):
            return None
        if gap <= min(cp.BUILT_OFFSET_M, snap):
            return False
        end = span.entry if first else span.exit
        if math.dist(curve.points[0 if end == "start" else -1], p) <= snap and self._joined_anchor(piece, span.index, end, p):
            return True
        return None

    def _overlaps(self, piece: cp.Piece, length: float, index: int) -> bool:
        line = self.lines[index]
        at = [cp._nearest(piece.points, p)[1] for p in (line[0], cp._along(line, 0.5), line[-1])]
        return (max(at) - min(at)) * length >= min(1.0, length / 4)

    def proves_forks(self, piece: cp.Piece, route: tuple[int, ...], competing: set[int]) -> bool:
        """排除仅一端与已证路线共节点、另一端明确分开的竞争边。全程唯一由 find 先判。"""
        distance = cp.polyline_length(piece.points)
        snap = min(cp.SNAP_M, distance / 4)
        selected = set(route)
        for index in competing - selected:
            if (curve := self.native(index)) is None:
                return False
            road = self.roads[index]
            shared = [side for side in ("start", "end")
                      if any(other in selected and self._same_node(index, side, other, end)
                             for other, end in self.touching[road[side + "Node"]])]
            if len(shared) != 1:
                return False
            tip = curve.points[-1 if shared[0] == "start" else 0]
            if (min(math.dist(tip, p) for p in (piece.path[0], piece.path[2])) <= snap
                    or min(cp._nearest(self.native(other).points, tip)[0] for other in route) <= cp.BUILT_OFFSET_M):
                return False
        return True

    def find(self, piece: cp.Piece, aliases: set[int], *, competing: set[int] | None = None) -> Match:
        length = cp.polyline_length(piece.points)
        snap = min(cp.SNAP_M, length / 4)
        candidates = set()
        # 同一整条路线只读一次，收集靠近方案且同向或反向沿线的候选；横穿道路不是候选。
        for p, at in cp._samples(piece.points, min(16.0, length / 4)):
            for i, _, f in self.current.close(p):
                if cp._aligned(piece.points, self.lines[i], at, f):
                    candidates.add(i)
        # 只碰到端点的同向续段并未占据这段方案的路幅。
        candidates = {i for i in candidates if self._overlaps(piece, length, i)} | (competing or set())
        if not candidates:
            return Match("NO_COMPATIBLE_ROAD")
        compatible = [i for i in sorted(candidates) if self.roads[i].get("partOfBuilding") is not True
                      and (self.roads[i]["prefab"].casefold() in piece.prefabs or i in aliases)]
        refs = tuple(sorted(candidates)[:8])
        if not compatible:
            return Match("NO_ELIGIBLE_CURRENT_ROAD", candidates=refs)
        if any(self.native(i) is None for i in compatible):
            return Match("GEOMETRY_UNAVAILABLE", candidates=refs)

        spans = {i: span for i in compatible if (span := self._span(i, piece, length, snap)) is not None}
        next_edges = defaultdict(list)
        for span in spans.values():
            next_edges[self.roads[span.index][span.entry + "Node"]].append(span)
        threshold = snap / length
        start = [(span, self._anchor(piece, span, True, snap)) for span in spans.values() if span.first <= threshold]
        end = {span.index: self._anchor(piece, span, False, snap) for span in spans.values() if span.last >= 1.0 - threshold}

        routes, pending = [], [(span, (span.index,), shift) for span, shift in start if shift is not None]
        histories: dict[tuple[int, bool], int] = defaultdict(int)
        # 每步沿原方案前进。超过一条能走通的线路时没有唯一证据。
        while pending:
            span, path, shifted = pending.pop()
            key = span.index, shifted
            if histories[key] == 2:
                continue  # 相同尾段、相同端点状态的两条来路已足够证明歧义。
            histories[key] += 1
            if span.index in end and end[span.index] is not None and not (shifted and end[span.index]):
                routes.append((path, shifted or end[span.index]))
                if len(routes) > 1:
                    return Match("AMBIGUOUS_CURRENT_PATH", candidates=refs)
                continue
            node = self.roads[span.index][span.exit + "Node"]
            for after in next_edges[node]:
                if (after.last > span.last and abs(after.first - span.last) * length <= NODE_AGREEMENT_M
                        and self._same_node(span.index, span.exit, after.index, after.entry)):
                    pending.append((after, (*path, after.index), shifted))

        if routes:
            path, shifted = routes[0]
            return Match("ANCHORED_ENDPOINT_SHIFT" if shifted else "CONNECTED_CURRENT_PATH", roads=path)
        if any(shift is None for _, shift in start) or None in end.values():
            return Match("UNVERIFIED_ENDPOINT_JOIN", candidates=refs)
        return Match("NO_VERIFIED_CONTINUOUS_PATH", candidates=refs)
