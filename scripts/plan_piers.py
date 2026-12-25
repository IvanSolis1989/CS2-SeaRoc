#!/usr/bin/env python3
"""plan_piers.py — 高架桥墩会立在哪、压不压路，现有高压铁塔，以及高压地缆的埋深。由 city_plan.validate 调用。

桥墩（读自游戏 Game.dll 反编译结果和原版预制件；分跨、墩位、横梁与单城 2026-12-25 的实机报错逐处对过）：
  - 墩只立在路段的分段节点上，节点两侧离地都满 8 m 才有。节点由游戏自己定：先把桥下的路和高压地缆在桥面宽度内占的沿线区间连起来，
    每个区间两头各放一个节点，能并就并，剩下每段按不超过 80 m 均分；城市道路的节点再对齐到 4 m。
  - 墩落在城市道路半宽以内时会自己挪到人行道上，另一根墩跟着移；挪不开的、压在高速路面上的，报 OverlapExisting。
  - 墩顶横梁比桥身厚，压着的路要低 8 m 以上。
  - 先建的高架，墩压着的路被新的一段牵动，那条路重新验算，新的一段就建不成。先建的墩按默认位置算，不按挪开后的位置：
    这是由单城几处实机报错的坐标反推的，源码里没有找到墩退回去的那一步。
没有查的：匝道中途接上来时多出的节点、原版特种桥自带的墩、竖墩碰地下管线、步道桥的墩（实机有一次压到诊所）；路口紧挨起点的短段，节点可能算错。
铁塔位置按架空线的分段点推算，快照没有塔的清单。
"""
from __future__ import annotations

import functools
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

from _common import dist, r1

Point = tuple[float, float]

PIER_RISE_M = 8.0      # 节点离地满这么多才立墩：道路 m_ElevationLimit 4 m 的两倍
PIER_RADIUS_M = 1.5
CAP_HALF_M = 1.8       # 横梁沿路方向的半宽
CAP_CLEAR_M = 8.0      # 横梁底在桥面下 3 m，路面上方要留 5 m
DECK_CLEAR_M = 7.0     # 桥身底在桥面下 2 m；够这么高才算从上面跨过去，见 city_plan.NET_HEIGHTS_M
SAME_DECK_M = 5.5      # 低于桥面不到这么多的是相接的路，不会让墩压到
SPAN_M, SPAN_USE = 80.0, 0.95  # m_ElevatedLength，CourseSplitSystem.CheckHeightRange 按它的 0.95 倍排节点
SPLIT_SLACK_M, SNAP_STEP_M = 0.16, 4.0
CORNER_M = 32.0
TOUCH_M = 0.1          # 碰到不足这么多的当作没碰到
STOP_HALF_M = 1.96     # 路边公交站模型的半长。[实测: 单城一处]
# 预制件（小写）→ 架空时的桥面宽。路面宽是分区用的 8 m 倍数，桥墩按架空宽排。
DECK_WIDTH_M = {
    "small road": 14.0, "medium road": 20.0, "large road": 26.0, "small road asymmetric": 17.0, "medium road asymmetric": 23.0,
    "large road asymmetric": 29.0, "highway oneway - 1 lane": 9.0, "highway oneway - 2 lanes": 13.0,
    "highway oneway - 3 lanes": 17.0, "highway oneway - 4 lanes": 21.0, "highway oneway - 5 lanes": 25.0,
    "highway twoway - 2 lanes": 13.0, "highway twoway - 3 lanes": 17.0, "highway twoway - 4 lanes": 21.0,
    "highway twoway asymmetric - 1+3 lanes": 21.0, "highway twoway asymmetric - 2+3 lanes": 25.0, "gravel road": 9.0, "alley": 9.0,
    "oneway public transport lane": 7.0, "double public transport lane": 9.0, "pedestrian street": 17.0}
# 原版横梁：(竖墩偏离梁中心的下限, 上限, 梁长)。下限小于 0 的只配一根居中的墩。
CAPS = ((-0.5, 0.5, 6.58), (-0.5, 1.5, 6.0), (-0.5, 2.5, 8.0), (-0.5, 0.5, 10.0), (-0.5, 3.5, 10.0), (-0.5, 4.5, 12.0), (-0.5, 0.5, 13.0),
        (-0.5, 5.0, 13.0), (3.5, 4.5, 16.0), (2.0, 6.5, 16.0), (5.5, 6.5, 19.0), (2.75, 8.0, 19.0), (3.0, 8.5, 20.0), (6.0, 7.0, 21.0),
        (3.25, 9.0, 21.0), (6.0, 7.0, 22.0), (3.5, 9.5, 22.0), (4.0, 10.5, 24.0), (9.5, 10.5, 25.0), (4.25, 11.0, 25.0),
        (9.5, 10.5, 27.0), (4.75, 12.0, 27.0), (9.5, 10.5, 28.0), (5.0, 12.5, 28.0), (9.5, 10.5, 33.0), (6.25, 15.0, 33.0),
        (7.5, 17.5, 38.0), (8.75, 20.0, 43.0))
# 城市道路上墩能站的人行道带，按路面宽：(带中心离路中线, 带宽, 墩靠向哪里, 靠的宽度)，前一组是墩所在一侧，后一组是另一侧。
WALKS = {16.0: ((5.75, 4.5, 4.0, 0.5), (6.5, 3.0, 5.5, 0.5)), 24.0: ((9.25, 5.5, 7.0, 0.5), (10.0, 4.0, 8.5, 0.5)),
         32.0: ((12.75, 6.5, 10.0, 0.5), (13.5, 5.0, 11.5, 0.5))}
WALK_USE = 0.51

TOWER_RADIUS_M = 7.1   # 原版铁塔 PowerLinePylon47m01、52m01 塔脚的碰撞圆半径（m_LegSize 14.2 m）
TOWER_LEG_M, TOWER_TOP_M = 19.0, 47.0  # 塔脚圆柱的高、全高
TOWER_DEEP_M = 8.0     # 实机在地面下约 5 m 的下穿段仍撞塔；全程是隧道的按源码不碰，没有实机样本
TOWER_CLEAR_M = 20.0  # 隧道深过这么多就不提醒：按源码隧道不碰地面上的东西，单城一例地铁从塔下 28 m 穿过，预演通过
CABLE_COVER_M = {"high": 6.0, "low": 8.0}  # 地缆上方不足这么厚，游戏就把地面抬起来盖住它；低压的只按预制件推算
POWER_SITE = re.compile(r"power|transformer|substation|battery", re.I)  # 自带接线点的电力设施
CABLE_APART_M = 12.0   # 地缆离架空线的建议距离，没有实机样本
CABLE_OUTLET_M = 100.0  # 出入地口附近有一截土堆是正常的，浅埋超过这么长才提醒；初值


# ------------------------------------------------------------------ 平面几何

def _ribbon(points: list[Point], half: float) -> list[tuple[float, float, Point, Point, list[Point]]]:
    """折线加宽后的四边形：(起点里程, 长, 起点, 单位向量, 四角)，拐角处相邻两块共用一条边。"""
    parts = [(a, b, dist(a, b)) for a, b in zip(points, points[1:]) if dist(a, b) > 1e-6]
    ways = [((b[0] - a[0]) / size, (b[1] - a[1]) / size) for a, b, size in parts]
    edges = []
    for k in range(len(parts) + 1):
        (ux, uz), (vx, vz) = ways[max(0, k - 1)], ways[min(k, len(parts) - 1)]
        nx, nz = -(uz + vz), ux + vx
        scale = half * 2 / max(1.0, nx * nx + nz * nz)  # 斜接：|n|=2cos(半转角)
        at = parts[k][0] if k < len(parts) else parts[-1][1]
        edges.append(((at[0] + nx * scale, at[1] + nz * scale), (at[0] - nx * scale, at[1] - nz * scale)))
    out, walked = [], 0.0
    for (a, _, size), way, (l0, r0), (l1, r1_) in zip(parts, ways, edges, edges[1:]):
        out.append((walked, size, a, way, [l0, r0, r1_, l1]))
        walked += size
    return out


def _area(poly: list[Point]) -> float:
    return sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(poly, poly[1:] + poly[:1])) / 2


def _overlap(a: list[Point], b: list[Point]) -> list[Point]:
    """两个凸多边形的公共部分；没有返回空表。"""
    if (max(p[0] for p in a) <= min(p[0] for p in b) or max(p[0] for p in b) <= min(p[0] for p in a)
            or max(p[1] for p in a) <= min(p[1] for p in b) or max(p[1] for p in b) <= min(p[1] for p in a)):
        return []
    sign = 1.0 if _area(b) > 0 else -1.0
    for p, q in zip(b, b[1:] + b[:1]):
        gaps = [sign * ((q[0] - p[0]) * (c[1] - p[1]) - (q[1] - p[1]) * (c[0] - p[0])) for c in a]
        kept = []
        for c, d, g, h in zip(a, a[1:] + a[:1], gaps, gaps[1:] + gaps[:1]):
            if g >= 0:
                kept.append(c)
            if g * h < 0:
                kept.append((c[0] + (d[0] - c[0]) * g / (g - h), c[1] + (d[1] - c[1]) * g / (g - h)))
        if not kept:
            return []
        a = kept
    return a if abs(_area(a)) > 0.01 else []


def _gap(poly: list[Point], p: Point) -> float:
    """点到凸多边形的距离，在里面为 0。"""
    import city_plan as cp
    ring = poly + poly[:1]
    sides = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for a, b in zip(ring, ring[1:])]
    return 0.0 if min(sides) >= 0 or max(sides) <= 0 else cp._nearest(ring, p)[0]


# ------------------------------------------------------------------ 分跨

def split_marks(length: float, width: float, spans: list[tuple[float, float]], snap: bool = True) -> list[float]:
    """一次修成的高架，游戏把节点放在离起点多远处（含两端）。spans 是桥下各条路占的沿线区间。"""
    most = SPAN_M * SPAN_USE
    marks: list[tuple[float, float, float] | tuple[float]] = [(0.0,)]  # (里程, 可后退, 可前移)，两端只有里程
    for lo, hi in spans:
        spare = (most - (hi - lo) - width) / 2
        free, back = max(0.0, spare), max(0.0, width / 2 + min(0.0, spare))
        if length - (at := max(0.0, lo - back)) > free:
            marks.append((at, -free, 0.0))
        if (at := min(length, hi + back)) > free:
            marks.append((at, 0.0, free))
    marks.append((length,))
    kept: list[Any] = []
    for mark in marks:  # 相邻两个可选节点够得着就并成一个
        if kept and len(mark) == 3 == len(kept[-1]):
            (at, back, ahead), gap = kept[-1], mark[0] - kept[-1][0]
            if gap <= 0:
                kept[-1] = ((at + mark[0]) / 2, 0.0, 0.0)
                continue
            if ahead - mark[1] >= gap:
                move = min(ahead, max(gap / 2, gap + mark[1]))
                kept[-1] = (at + move, min(0.0, max(back - move, mark[1] + gap - move)), max(0.0, min(mark[2] + gap - move, ahead - move)))
                continue
        kept.append(mark)
    while len(kept) > 2:  # 去掉后左右两跨并起来仍不超长的
        k = min(range(1, len(kept) - 1), key=lambda k: kept[k + 1][0] - kept[k - 1][0])
        if kept[k + 1][0] - kept[k - 1][0] > most:
            break
        del kept[k]
    for k in range(1, len(kept) - 1):  # 左右两跨尽量匀
        at, back, ahead = kept[k]
        before, after = at - kept[k - 1][0], kept[k + 1][0] - at
        low, high = min(0.0, max(back, after - most)), max(0.0, min(ahead, most - before))
        kept[k] = (at + min(max((after - before) / 2, low), high), back, ahead)
    step = SNAP_STEP_M if snap else 0.0
    stops = [mark[0] for mark in kept[1:-1] if 1.0 <= mark[0] <= length - 1.0]
    stops = [0.0, *(round(s / step) * step if step else s for s in stops), length]
    out = [0.0]
    for a, b in zip(stops, stops[1:]):
        n = max(1, math.ceil((b - a - SPLIT_SLACK_M) / SPAN_M))
        cuts = [(b - a) * k / n for k in range(1, n)]
        out += [a + (round((cut + SPLIT_SLACK_M) / step) * step if step else cut) for cut in cuts] + [b]
    return out


# ------------------------------------------------------------------ 立墩

@dataclass(eq=False)
class _Net:
    """平面上的一条路、轨道或高压地缆。"""
    name: str
    prefab: str
    points: list[Point]
    half: float
    kind: str                                    # road、rail、cable
    level: Callable[[float, Point], float | None]  # (长度比例, 位置) → 路面高程
    piece: int | None = None                     # 方案里还没建的那一段
    sure: bool = True                            # 宽度是不是查得到
    ends: tuple[tuple[int, int], ...] = field(init=False)

    def __post_init__(self) -> None:
        self.ends = tuple((round(p[0]), round(p[1])) for p in (self.points[0], self.points[-1]))

    @functools.cached_property
    def ribbon(self) -> list[tuple[float, float, Point, Point, list[Point]]]:
        return _ribbon(self.points, self.half)

    def side(self, p: Point) -> tuple[float, Point, Point, float]:
        """p 对着的位置：(有正负的横距, 中线上的点, 走向, 长度比例)。"""
        import city_plan as cp
        at = cp._nearest(self.points, p)[1]
        foot, (ux, uz) = cp._along(self.points, at), cp._heading(self.points, at)
        return (p[1] - foot[1]) * ux - (p[0] - foot[0]) * uz, foot, (ux, uz), at

    def walks(self, off: float, own: bool) -> list[tuple[float, float, float, float]]:
        """墩能站的带子：(带中心, 带宽, 靠向, 靠的宽度)，有正负。高速没有。"""
        bands = WALKS.get(self.half * 2) if self.kind == "road" and "highway" not in self.prefab.casefold() else None
        if not bands:
            return []
        near, far = bands
        sign = 1.0 if off >= 0 else -1.0
        first = near if own and abs(off) >= self.half / 3 else far
        return [(sign * first[0], first[1], sign * first[2], first[3]), (-sign * far[0], far[1], -sign * far[2], far[3])]

    def slide(self, off: float) -> float | None:
        """墩落在路面里时会挪到的横距；没有能站的地方返回 None。"""
        found = [(abs(mid - off), mid, wide, lean, leaning) for mid, wide, lean, leaning in self.walks(off, True) if wide * WALK_USE > PIER_RADIUS_M]
        if not found:
            return None
        _, mid, wide, lean, leaning = min(found)
        room = max(0.0, min(wide / 2, abs(lean - mid) + leaning / 2) - PIER_RADIUS_M)
        return mid + max(-room, min(room, lean - mid))


def _cap(target: float, first: tuple[float, float], second: tuple[float, float]) -> tuple[float, float, float]:
    """按 SelectHorizontalPillar 的打分选横梁。"""
    def score(cap: tuple[float, float, float]) -> float:
        low, high, size = cap
        value = 1 / (1 + abs(size - target)) + 0.01 / (1 + max(0.0, high))
        return value - sum(1 + max(a - high, low - b) for a, b in (first, second) if high < a or low > b)
    return max(CAPS, key=score)


def stand(p: Point, way: Point, width: float, under: Iterable[_Net]) -> tuple[list[tuple[Point, _Net | None]], tuple[Point, Point, float]]:
    """节点处的竖墩 [(中心, 它让进了哪条路的人行道)] 和横梁 (中心, 走向, 长)。under 是桥下贴地的路，空表给出默认墩位。"""
    normal, any_ = (-way[1], way[0]), (0.0, 1e6)
    moved: list[tuple[Point, _Net]] = []
    for sign in (1.0, -1.0):
        q = p[0] + normal[0] * sign * (width / 2 - PIER_RADIUS_M), p[1] + normal[1] * sign * (width / 2 - PIER_RADIUS_M)
        inside = [(deep, k, net) for k, net in enumerate(under) if (deep := abs(net.side(q)[0]) - net.half) < -1e-3
                  and any(_gap(part[4], q) == 0.0 for part in net.ribbon)]
        if inside:
            net = min(inside)[2]
            off, foot, (ux, uz), _ = net.side(q)
            to = net.slide(off)
            moved.append((q if to is None else (foot[0] - uz * to, foot[1] + ux * to), net))
    wide = width - 1
    if not moved:
        low, high, size = _cap(wide, any_, any_)
        if low <= 0:
            return [(p, None)], (p, normal, size)
        off = max((low + high) / 2, PIER_RADIUS_M)
        return [((p[0] + normal[0] * s * off, p[1] + normal[1] * s * off), None) for s in (1.0, -1.0)], (p, normal, size)
    a, net = moved[0]
    if len(moved) == 1:
        away = dist(a, p)
        if away < PIER_RADIUS_M:
            return [(a, net)], (p, normal, wide)
        ux, uz = (a[0] - p[0]) / away, (a[1] - p[1]) / away
        low, high = min(-wide / 2, -PIER_RADIUS_M), max(wide / 2, away + PIER_RADIUS_M)
        mid = (low + high) / 2
        cap = _cap(high - low, (abs(away - mid),) * 2, any_)
        off = max((cap[0] + cap[1]) / 2, 2 * PIER_RADIUS_M - away)
        centre = p[0] + ux * mid, p[1] + uz * mid
        return [(a, net), ((centre[0] - ux * off, centre[1] - uz * off), None)], (centre, (ux, uz), cap[2])
    b, other = moved[1]
    apart = dist(a, b)
    if apart < 2 * PIER_RADIUS_M:
        return [(a, net)], (p, normal, wide)
    ux, uz = (b[0] - a[0]) / apart, (b[1] - a[1]) / apart
    here = ux * (p[0] - a[0]) + uz * (p[1] - a[1])
    low, high = min(here - wide / 2, -PIER_RADIUS_M), max(here + wide / 2, apart + PIER_RADIUS_M)
    mid = (low + high) / 2
    cap = _cap(high - low, (abs(mid),) * 2, (abs(apart - mid),) * 2)
    return [(a, net), (b, other)], ((a[0] + ux * mid, a[1] + uz * mid), (ux, uz), cap[2])


def _pressed(net: _Net, at: Point, own: _Net | None) -> bool:
    """竖墩是不是压在这条路的路面上；整个站在人行道带里的不算。"""
    if min(_gap(r[4], at) for r in net.ribbon) >= PIER_RADIUS_M - TOUCH_M:
        return False
    off = net.side(at)[0]
    return not any(abs(mid - off) < wide * WALK_USE - PIER_RADIUS_M for mid, wide, _, _ in net.walks(off, own is net))


@dataclass
class Hit:
    """一根墩或一道横梁压到的东西。"""
    what: str       # pier、cap、stop；old 接头处先建的墩，near 不相接的现有高架的墩
    at: Point
    run: float      # 离起点多远
    span: int       # 第几个节点，从起点数，起点为 0
    net: _Net | None
    name: str
    gap: float      # 桥面高出下面路面多少
    level: str      # error、warn
    by: str = ""    # old、near：谁的墩


class Survey:
    """逐段算桥墩落点。"""

    def __init__(self, plan: dict[str, Any], pieces: list[Any], existing: list[dict[str, Any]], tracks: list[dict[str, Any]],
                 snapshot: dict[str, Any], terrain: dict[str, Any], laid: set[int]) -> None:
        import city_plan as cp
        self.cp, self.plan, self.pieces, self.terrain = cp, plan, pieces, terrain
        self.nets: list[_Net] = []
        self.lines = cp._Nearby()
        for kind, items in (("road", existing), ("rail", tracks)):
            for item in items:
                self._add(cp._road_name(item), str(item.get("prefab")), cp._road_points(item), kind, functools.partial(_built_level, item))
        for item in power_edges(snapshot, "ground cable"):
            self._add(str(item["prefab"]), item["prefab"], _ends(item), "cable", lambda f, p: None)
        for i, piece in enumerate(pieces):
            kind = {"road": "road", "track": "rail"}.get(piece.net) or ("cable" if "ground cable" in piece.prefab.casefold() else None)
            if kind and i not in laid:
                self._add(piece.source, piece.prefab, piece.points, kind,
                          functools.partial(lambda piece, f, p: cp._deck(terrain, piece, f, p), piece), i)
        self.widest = max((net.half for net in self.nets), default=0.0)
        self.nodes, self.joints, self.course = map(functools.cache, (self._nodes, self._joints, self._course))
        stops = (snapshot.get("transit_stops") or {}).get("stops") or []
        self.stops = [(s["position"]["x"], s["position"]["z"]) for s in stops
                      if isinstance(s.get("position"), dict) and "busstop" in str(s.get("prefab")).casefold()]

    def _add(self, name: str, prefab: str, points: list[Point], kind: str, level: Any, piece: int | None = None) -> None:
        family = re.match(r"(small|medium|large) road", prefab.casefold())
        try:
            half, sure = self.cp._prefab_number(self.plan, prefab, "network", "width") / 2, True
        except self.cp.DataMissing:
            half, sure = {"small": 8.0, "medium": 12.0, "large": 16.0}.get(family and family[1], 8.0 if kind == "road" else 4.0), bool(family)
        if dist(points[0], points[-1]) > 1e-6 or len(points) > 2:
            self.lines.add(len(self.nets), points)
            self.nets.append(_Net(name, prefab, points, half, kind, level, piece, sure))

    @functools.cached_property
    def _place(self) -> dict[str, int]:
        return self.cp._places(self.pieces)

    def before(self, j: int, i: int) -> bool:
        """第 j 段是不是先于第 i 段修。"""
        return self._place[self.pieces[j].op_id] < self._place[self.pieces[i].op_id]

    def ground(self, p: Point) -> float | None:
        return self.cp._surface(self.terrain, p, 0.0)

    def deck(self, piece: Any, run: float) -> tuple[Point, Point, float | None]:
        """(位置, 走向, 桥面高程)。"""
        size = self.cp._length(piece.path)
        f = min(1.0, run / size)
        p = self.cp._along(piece.points, f)
        return p, self.cp._heading(piece.points, f), self.cp._deck(self.terrain, piece, f, p)

    def _joints(self, i: int, j: int) -> list[Point]:
        """方案里两段首尾或丁字相接的地方。"""
        a, b = self.pieces[i], self.pieces[j]
        return [end for one, other in ((a, b), (b, a)) for end, elev in ((one.path[0], one.e1), (one.path[2], one.e2))
                for gap, at in [self.cp._nearest(other.points, end)] if gap < self.cp.SNAP_M and abs(other.elevation(at) - elev) < self.cp.LEVEL_GAP_M]

    def _linked(self, i: int, j: int, p: Point) -> bool:
        """同一条路，或就在 p 附近相接：接头处高度由游戏对齐，不算上下穿过。"""
        return self.pieces[i].base == self.pieces[j].base or any(dist(q, p) < self.cp.SHARED_NODE_M for q in self.joints(i, j))

    def _around(self, points: list[Point], reach: float) -> list[_Net]:
        found = {key for p, _ in self.cp._samples(points, 64.0) for key, _, _ in self.lines.within(p, 32.0 + reach + self.widest)}
        return [self.nets[k] for k in sorted(found)]

    def sunk(self, y: float, p: Point) -> bool:
        """这个高程的路面是不是在隧道里：不影响桥墩。"""
        ground = self.ground(p)
        return ground is not None and y < ground - self.cp.ELEVATION_LIMIT_M - self.cp._relief(self.terrain, p)

    def tall(self, p: Point, way: Point, width: float, deck: float | None) -> bool:
        """这个节点立不立墩。"""
        sides = [self.ground((p[0] - way[1] * k * width / 2, p[1] + way[0] * k * width / 2)) for k in (-1, 1)]
        return deck is not None and all(g is not None and deck - g >= PIER_RISE_M for g in sides)

    def _course(self, i: int) -> list[tuple[float, float, Point, Point, list[Point]]]:
        return _ribbon(self.pieces[i].points, self.cp._half_width(self.plan, self.pieces[i].prefab))

    def crossed(self, i: int, net: _Net) -> list[float]:
        """桥面宽度内压着这条路的地方，离起点多远；没有压着返回空表。"""
        return [start + min(max((c[0] - a[0]) * u[0] + (c[1] - a[1]) * u[1], 0.0), size) for start, size, a, u, poly in self.course(i)
                for part in net.ribbon for c in _overlap(poly, part[4])]

    def spans(self, i: int) -> list[tuple[float, float, list[str]]]:
        """桥下的路和地缆占的沿线区间，连在一起的并成一个：(起, 止, 名字)。只算修它时已经在的。"""
        piece = self.pieces[i]
        half = self.cp._half_width(self.plan, piece.prefab)
        found = []
        for net in self._around(piece.points, half):
            if net.piece is not None and (self.pieces[net.piece].base == piece.base or not self.before(net.piece, i)):
                continue
            runs = self.crossed(i, net)
            if not runs:
                continue
            p, _, deck = self.deck(piece, (min(runs) + max(runs)) / 2)
            if net.piece is not None and self._linked(i, net.piece, p):
                continue
            under = net.level(net.side(p)[3], p) if net.kind != "cable" else None
            if net.kind == "cable" or deck is not None and under is not None and deck - under >= DECK_CLEAR_M and not self.sunk(under, p):
                found.append((min(runs), max(runs), [net.name]))
        merged: list[tuple[float, float, list[str]]] = []
        for lo, hi, names in sorted(found, key=lambda row: row[:2]):
            if merged and lo <= merged[-1][1] + 0.05:
                merged[-1] = merged[-1][0], max(hi, merged[-1][1]), merged[-1][2] + [n for n in names if n not in merged[-1][2]]
            else:
                merged.append((lo, hi, names))
        return merged

    def _nodes(self, i: int) -> list[float]:
        piece = self.pieces[i]
        city = piece.net == "road" and "highway" not in piece.prefab.casefold()
        return split_marks(self.cp._length(piece.path), self.cp._half_width(self.plan, piece.prefab) * 2,
                           [(lo, hi) for lo, hi, _ in self.spans(i)], city)

    def _below(self, i: int, p: Point, deck: float, reach: float) -> list[tuple[_Net, float, bool]]:
        """节点附近从桥下过的路：(路, 桥面高出多少, 是不是贴着地面)。"""
        out, ground = [], self.ground(p)
        for key, _, at in self.lines.within(p, reach + self.widest):
            net = self.nets[key]
            if net.kind == "cable" or net.piece is not None and self._linked(i, net.piece, p):
                continue
            if net.piece is None and any(dist(p, end) < 1.0 and min(dist(end, q) for q in (net.points[0], net.points[-1])) < self.cp.SNAP_M
                                         for end in (self.pieces[i].path[0], self.pieces[i].path[2])):
                continue  # 端点接着的就是它，不是从它上面过；坡地上按地形估的高差会差出几米
            y = net.level(at, self.cp._along(net.points, at))
            if y is None or ground is None or deck - y <= SAME_DECK_M or self.sunk(y, p):
                continue
            out.append((net, deck - y, y - ground < self.cp.LEVEL_GAP_M + self.cp._relief(self.terrain, p)))
        return out

    def hits(self, i: int) -> tuple[list[Hit], list[tuple[float, int, Point]]]:
        """这一段的墩和横梁压到什么；以及全部墩位 (离起点多远, 第几个节点, 位置)。"""
        cp, piece = self.cp, self.pieces[i]
        width = DECK_WIDTH_M.get(piece.prefab.casefold())
        rail = piece.net == "track"
        if width is None and not rail:
            return [], []
        width = width or 7.0
        out: list[Hit] = []
        standing: list[tuple[float, int, Point]] = []
        for n, run in enumerate(self.nodes(i)):
            p, way, deck = self.deck(piece, run)
            if not self.tall(p, way, width, deck):
                continue
            below = self._below(i, p, deck, width / 2 + PIER_RADIUS_M + 12.0)
            first = [net for net, _, low in below if low and (net.piece is None or self.before(net.piece, i))
                     and cp._nearest(net.points, p)[0] <= net.half + width / 2 + 3.0]
            posts, cap = stand(p, way, width, first)
            if rail:  # 轨道的墩另有一套，只知道居中一根；让进人行道的情形没有实机样本
                posts = [(p, None)] if len(posts) == 1 or not any(own for _, own in posts) else []
            standing += [(run, n, at) for at, _ in posts]
            for at, own in posts:
                for net, gap, _ in below:
                    if own and own is not net and set(own.ends) & set(net.ends) and min(dist(at, end) for end in own.ends if end in net.ends) < CORNER_M:
                        continue  # 挪到路口转角的人行道上，那里没有相邻那条路的车道。[实测: 单城一处放行]
                    if _pressed(net, at, own):
                        out.append(Hit("pier", at, run, n, net, net.name, gap, "warn" if rail or not net.sure else "error"))
                for stop in self.stops:
                    if max(abs(stop[0] - at[0]), abs(stop[1] - at[1])) < PIER_RADIUS_M + STOP_HALF_M - TOUCH_M:
                        out.append(Hit("stop", at, run, n, None, f"公交站({stop[0]:.0f}, {stop[1]:.0f})", 0.0, "warn" if rail else "error"))
            if not rail:
                centre, (ux, uz), size = cap
                a, b = ((centre[0] + ux * s * size / 2, centre[1] + uz * s * size / 2) for s in (-1, 1))
                beam = _ribbon([a, b], CAP_HALF_M)[0][4]
                for net, _, _ in below:
                    shared = [q for part in net.ribbon for q in [_overlap(beam, part[4])] if q]
                    if shared:
                        c = tuple(sum(v[k] for q in shared for v in q) / sum(map(len, shared)) for k in (0, 1))
                        y = net.level(net.side(c)[3], c)
                        if y is not None and SAME_DECK_M < deck - y < CAP_CLEAR_M:
                            out.append(Hit("cap", c, run, n, net, net.name, deck - y, "error" if net.sure else "warn"))
        return out + self._left_behind(i), standing

    @functools.cached_property
    def resting(self) -> dict[int, list[tuple[Point, _Net, _Net, float]]]:
        """现有高架的墩按默认位置算压在哪条路上：id(路) → [(墩心, 哪座高架, 路, 桥面高出多少)]。站进人行道的不算。"""
        out: dict[int, list[tuple[Point, _Net, _Net, float]]] = defaultdict(list)
        for net in self.nets:
            if net.piece is not None or net.kind != "road":
                continue
            for f in (0.0, 1.0):
                p = net.points[int(f) and -1]
                for post, road, gap in self._astray(net, f, net.level(f, p)):
                    if all(dist(post, other) > TOUCH_M for other, *_ in out[id(road)]):  # 前后两段共用一个节点
                        out[id(road)].append((post, net, road, gap))
        return out

    def _astray(self, net: _Net, f: float, deck: float | None) -> list[tuple[Point, _Net, float]]:
        """这座高架在 f 处的墩按默认位置立，压到哪些路。"""
        width = DECK_WIDTH_M.get(net.prefab.casefold())
        p, way = self.cp._along(net.points, f), self.cp._heading(net.points, f)
        if width is None or not self.tall(p, way, width, deck):
            return []
        out = []
        for post, _ in stand(p, way, width, ())[0]:
            for key, _, at in self.lines.within(post, PIER_RADIUS_M + self.widest):
                road = self.nets[key]
                under = road.level(at, post) if road.kind == "road" and road is not net else None
                if under is not None and deck - under > SAME_DECK_M and _pressed(road, post, road):
                    out.append((post, road, deck - under))
        return out

    def stirred(self, i: int) -> set[int]:
        """本段会牵动的地面路：节点离地满 8 m 的，半个路宽内的路连同与它们首尾相连的，游戏都会重新生成、重新验算。

        取自 GenerateNodesSystem 的 AddEdgesForLocalConnectOrAttachment 和 AddConnectedEdges。
        """
        piece = self.pieces[i]
        half, near = self.cp._half_width(self.plan, piece.prefab), set()
        for run in self.nodes(i):
            p, _, deck = self.deck(piece, run)
            ground = self.ground(p)
            if None in (deck, ground) or deck - ground < PIER_RISE_M:
                continue
            for key, gap, at in self.lines.within(p, half + self.widest + 2 * TOUCH_M):
                net = self.nets[key]
                y = net.level(at, self.cp._along(net.points, at)) if net.kind == "road" and gap <= half + net.half + TOUCH_M else None
                if y is not None and abs(y - ground) < half:
                    near.add(key)
        ends = {end for key in near for end in self.nets[key].ends}
        return {id(net) for net in self.nets if net.kind == "road" and ends & set(net.ends)}

    def _left_behind(self, i: int) -> list[Hit]:
        """先建的高架的墩若压着本段要牵动的路，那条路重新验算时就会报错。

        只提醒，由预演判定：接着现有高架往下修的，实机有两处被拒，也有两处照样建成。
        """
        piece, out, stirred = self.pieces[i], [], self.stirred(i)
        joined: list[tuple[_Net, float]] = []
        for end, run in ((piece.path[0], 0.0), (piece.path[2], self.cp._length(piece.path))) if stirred else ():
            _, _, mine = self.deck(piece, run)
            for key, _, at in self.lines.close(end):
                net = self.nets[key]
                y = net.level(at, end)
                if (net.piece != i and net.kind == "road" and min(dist(end, net.points[0]), dist(end, net.points[-1])) < self.cp.SNAP_M
                        and (net.piece is None or self.before(net.piece, i)) and None not in (y, mine) and abs(y - mine) < self.cp.LEVEL_GAP_M):
                    joined.append((net, run))
        for key in stirred & set(self.resting):
            for post, net, road, gap in self.resting[key]:
                run = next((run for other, run in joined if other is net), None)
                out.append(Hit("near" if run is None else "old", post, run or 0.0, 0, road, road.name, gap, "warn", net.name))
        for net, run in joined:
            if net.piece is None:
                continue
            size, end = self.cp.polyline_length(net.points), self.cp._along(piece.points, 1.0 if run else 0.0)
            for s in sorted(self.nodes(net.piece), key=lambda s: dist(end, self.cp._along(net.points, s / size)))[:2]:
                out += [Hit("old", post, run, 0, road, road.name, gap, "warn", net.name)
                        for post, road, gap in self._astray(net, s / size, net.level(s / size, self.cp._along(net.points, s / size))) if id(road) in stirred]
        return sorted(out, key=lambda hit: hit.at)


def _built_level(road: dict[str, Any], f: float, p: Point) -> float | None:
    """现有道路某处的路面高程。快照带了控制点高程就按曲线算，没有按两端连线。"""
    import city_plan as cp
    c = road.get("controls")
    a, b = road["start"].get("y"), road["end"].get("y")
    if isinstance(c, list) and len(c) == 6 and all(map(cp._is_num, (a, b, c[1], c[4]))):
        u = 1 - f
        return u ** 3 * a + 3 * u * u * f * c[1] + 3 * u * f * f * c[4] + f ** 3 * b
    return cp._road_height(road, f)


# ------------------------------------------------------------------ 高压线

def power_edges(snapshot: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """快照道路清单里的电力线路；kind 是 line（架空线）或 ground cable。清单不带高程。"""
    items = (snapshot.get("roads") or {}).get("roads") if isinstance(snapshot.get("roads"), dict) else None
    return [e for e in items or [] if isinstance(e, dict) and re.fullmatch(rf"(high|low)-voltage {kind}", str(e.get("prefab")).casefold())]


def _ends(edge: dict[str, Any]) -> list[Point]:
    return [(float(edge[end]["x"]), float(edge[end]["z"])) for end in ("start", "end")]


# ------------------------------------------------------------------ 校验

def _lots(plan: dict[str, Any], sites: dict[str, Any], standing: dict[str, dict[str, Any]],
          others: list[dict[str, Any]] | None) -> list[tuple[str, Any, int | None]]:
    """设施占地：(叫法, 占地框, 分期（已建成为 None）)。自长建筑照拆，不算；立交、站牌不算。"""
    import city_plan as cp
    out = []
    names = {id(item): key for key, item in standing.items()}
    for item in [*(others or []), *standing.values()]:
        prefab, lot = str(item.get("prefab")), item.get("lotMeters") or {}
        if cp.is_growable(prefab, item.get("kind")) or not (cp._is_num(lot.get("width")) and cp._is_num(lot.get("depth"))):
            continue
        at = item["position"]["x"], item["position"]["z"]
        out.append((names.get(id(item)) or f"现有 {prefab}({at[0]:.0f}, {at[1]:.0f})",
                    cp._box(at, float(item.get("facingDegrees") or 0), lot["width"], lot["depth"]), None))
    return out + [(f["id"], cp._lot_box(f, sites[f["id"]]), f["phase"]) for f in plan.get("facilities", [])
                  if f["id"] in sites and f["id"] not in standing and f["place"] not in ("stop", "interchange")]


def _advice(survey: Survey, i: int, hit: Hit) -> str:
    """这一处怎么改。"""
    cp, piece = survey.cp, survey.pieces[i]
    if hit.what == "stop":
        return "把车站挪开十来米，或在前后空地上加一个节点把墩错开"
    p, way, _ = survey.deck(piece, hit.run)
    off, _, turn, _ = hit.net.side(p)
    lift = f"；或把那里的桥面抬到高出它 {CAP_CLEAR_M:.0f} m 以上（现在 {hit.gap:.2f} m）" if hit.what == "cap" else ""
    if abs(way[0] * turn[0] + way[1] * turn[1]) >= cp.PARALLEL_COS and abs(off) > hit.net.half:
        posts, cap = stand(p, way, DECK_WIDTH_M.get(piece.prefab.casefold(), 7.0), ())
        need = hit.net.half + max(cap[2] / 2 if hit.what == "cap" else 0.0, *(dist(q, p) + PIER_RADIUS_M for q, _ in posts))
        if need > abs(off):
            return f"与它平行，中线要离它 {math.ceil(need)} m 以上（现在 {abs(off):.0f} m），往外挪 {math.ceil(need - abs(off))} m{lift}"
    runs = survey.crossed(i, hit.net)
    size = cp._length(piece.path)
    lo, hi = (math.floor(min(runs)) - 2, math.ceil(max(runs)) + 2) if runs else (hit.run, hit.run)
    if hi - lo > SPAN_M:
        return f"斜着跨它要 {hi - lo:.0f} m，一跨过不去，改得更垂直，或往边上挪{lift}"
    inside = [f"{s:.0f} m" for s in (lo, hi) if 0 < s < size]
    return (f"在离起点 {'、'.join(inside)} 处加节点（被跨的路两侧、路面外），一跨过去{lift}" if len(inside) == 2 else
            f"在离起点 {inside[0]} 处加一个节点，端点也挪到它的路面外{lift}" if inside else f"把两端挪到它的路面外{lift}")


def check_piers(plan: dict[str, Any], pieces: list[Any], existing: list[dict[str, Any]], tracks: list[dict[str, Any]] | None,
                snapshot: dict[str, Any], terrain: dict[str, Any] | None, laid: Any, sites: dict[str, Any],
                standing: dict[str, dict[str, Any]], others: list[dict[str, Any]] | None, phase: int | None, report: Any) -> None:
    """还没建的高架路、匝道和高架轨道，墩和横梁会不会压到路、轨道、公交站、设施。"""
    import city_plan as cp
    todo = [i for i, p in enumerate(pieces) if i not in laid and p.net in ("road", "track") and max(p.e1, p.e2) >= cp.ELEVATION_LIMIT_M]
    if not todo or terrain is None:
        return
    survey = Survey(plan, pieces, existing, tracks or [], snapshot, terrain, laid)
    lots = _lots(plan, sites, standing, others)
    unknown: dict[str, list[str]] = defaultdict(list)
    left: dict[tuple[int, str], list[tuple[str, str, Hit]]] = defaultdict(list)
    for i in todo:
        piece = pieces[i]
        if piece.net == "road" and piece.prefab.casefold() not in DECK_WIDTH_M:
            unknown[piece.prefab].append(piece.source)
            continue
        hits, posts = survey.hits(i)
        levels: dict[tuple[str, int], list[Hit]] = defaultdict(list)
        for hit in hits:
            later = pieces[hit.net.piece].phase if hit.net and hit.net.piece is not None else piece.phase
            if hit.what in ("near", "old"):
                left[piece.phase, hit.what].append((piece.source, hit.by, hit))
            else:
                levels[hit.level, max(piece.phase, later)].append(hit)
        for (level, no), rows in levels.items():
            told: dict[str, Hit] = {}
            for hit in rows:
                told.setdefault(hit.name + hit.what, hit)
            text = "；".join(_describe(survey, i, hit) for hit in list(told.values())[:3])
            ids = list(dict.fromkeys([piece.source, *(hit.net.name for hit in rows if hit.net and hit.net.piece is not None)]))
            more = f"。另有 {len(told) - 3} 条路也压到" if len(told) > 3 else ""
            (cp._judge(report, phase, no) if level == "error" else report.warn)(
                "PIER_ON_ROAD", f"{piece.op_id} 的桥墩会压到桥下的路，预演报 OverlapExisting：{text}{more}。改完重跑校验，墩位会跟着重排"
                + ("" if level == "error" else "（按推算，没有实机样本，以预演为准）"), ids, no, count=len(rows), segment=piece.op_id,
                piers=[{"what": h.what, "run_m": r1(h.run), "span": h.span, "at": [r1(v) for v in h.at], "hits": h.name,
                        "prefab": h.net.prefab if h.net else "BusStop"} for h in rows[:20]])
        found: dict[tuple[str, int], tuple[float, int, Point]] = {}
        for run, n, at in posts:
            for name, box, no in lots:
                if cp._point_gap(box, at) < PIER_RADIUS_M - TOUCH_M and not (piece.net == "track" and "subway" in name.casefold()):
                    found.setdefault((name, max(piece.phase, no or 0)), (run, n, at))
        for (name, no), (run, n, at) in found.items():
            report.warn("PIER_ON_FACILITY", f"{piece.op_id} {_nth(n)}（离起点 {run:.0f} m，({at[0]:.0f}, {at[1]:.0f})）落在 {name} 的占地里，"
                        "碰到楼就过不了预演。在它两侧各加一个节点，或把线挪开", [piece.source, *([name] if name in sites else [])], no,
                        at=[r1(v) for v in at])
    for (no, what), rows in sorted(left.items()):
        pairs = list(dict.fromkeys((source, by, hit.name) for source, by, hit in rows))
        text, act = ((f"第 {no} 期有 {len(pairs)} 处新高架要牵动的路，被不相接的现有高架的墩压着，可能报 OverlapExisting（报错点在那根旧墩上，不在新路上）",
                      "。那座旧高架要拆就先拆，不拆就换个位置跨，以预演为准") if what == "near" else
                     (f"第 {no} 期有 {len(pairs)} 处高架分段接着修，接头附近先建那段的墩可能退回默认位置，压在平行或横穿的路上，后一段可能报 OverlapExisting",
                      "。能一次修成的合成一段，或把接头挪到墩不压路的地方，整条往外挪最省事。以预演为准"))
        spots = {(source, by, hit.name): hit.at for source, by, hit in rows}
        report.warn("PIER_LEFT_ON_ROAD", f"{text}："
                    + "；".join(f"{source} {'牵动' if what == 'near' else '接'} {f'{name}，旧墩属 {by}' if what == 'near' else f'{by}，压 {name}'}"
                               f"（{spots[source, by, name][0]:.0f}, {spots[source, by, name][1]:.0f}）" for source, by, name in pairs[:4]) + act,
                    [i for source, by, _ in pairs for i in ((source,) if what == "near" else (source, by))], no, count=len(pairs), at=[r1(v) for v in rows[0][2].at])
    if unknown:
        report.warn("PIER_NOT_CHECKED", "这些桥的墩位没有算（原版特种桥或模组路，墩形读不到），以预演为准："
                    + "、".join(f"{prefab}（{'、'.join(dict.fromkeys(who))}）" for prefab, who in sorted(unknown.items())),
                    [i for who in unknown.values() for i in who])


def _nth(n: int) -> str:
    return f"第 {n} 跨末端的墩" if n else "起点的墩"


def _describe(survey: Survey, i: int, hit: Hit) -> str:
    where = f"({hit.at[0]:.0f}, {hit.at[1]:.0f})"
    road = f"{hit.name} {hit.net.prefab}" if hit.net and hit.net.piece is None else hit.name
    what = {"pier": _nth(hit.span), "stop": _nth(hit.span), "cap": _nth(hit.span) + "顶的横梁"}[hit.what]
    return f"{what}（离起点 {hit.run:.0f} m，{where}）碰到 {road}：{_advice(survey, i, hit)}"


def check_power(plan: dict[str, Any], pieces: list[Any], snapshot: dict[str, Any], terrain: dict[str, Any] | None, laid: Any,
                sites: dict[str, Any], standing: dict[str, dict[str, Any]], others: list[dict[str, Any]] | None,
                phase: int | None, report: Any) -> None:
    """新路、匝道、下穿段、轨道、步道和设施压不压现有高压铁塔；高压地缆会不会吸到架空线上、埋得够不够深。"""
    import city_plan as cp
    cables = [i for i, p in enumerate(pieces) if p.net == "power" and p.prefab.casefold().endswith("voltage ground cable")]
    fresh = [i for i, p in enumerate(pieces) if i not in laid and p.net in ("road", "track", "path")]
    if not isinstance(snapshot.get("roads"), dict) or not isinstance(snapshot["roads"].get("roads"), list):
        if cables or fresh:
            report.warn("PYLON_NOT_CHECKED", "快照没有 roads 清单，读不到现有架空线和地缆：新路压不压铁塔、地下的路和轨道碰不碰地缆、地缆会不会吸到架空线上都没有查", field="snapshot.roads")
        overhead = []
    else:
        overhead = power_edges(snapshot, "line")
    lots = _lots(plan, sites, standing, others)
    inside = [box for _, box, no in lots if no is None]
    towers = sorted({p for e in overhead if e["prefab"].casefold().startswith("high") for p in _ends(e)
                     if all(cp._point_gap(box, p) > 0 for box in inside)})  # 线头接进变电站的没有塔
    near = cp._Nearby()
    for i in fresh if towers else ():
        near.add(i, pieces[i].points)
    widest = max((cp._half_width(plan, pieces[i].prefab) for i in fresh), default=0.0) if towers else 0.0
    for tower in towers:
        spot, told = f"({tower[0]:.0f}, {tower[1]:.0f})", set()
        for i, gap, f in near.within(tower, widest + TOWER_RADIUS_M):
            piece, half = pieces[i], cp._half_width(plan, pieces[i].prefab)
            short = half + TOWER_RADIUS_M - gap
            deck, ground = cp._deck(terrain, piece, f, cp._along(piece.points, f)), terrain and cp._surface(terrain, tower, 0.0)
            elev = piece.elevation(f) if deck is None or ground is None else deck - ground
            if short <= TOUCH_M or elev > TOWER_TOP_M or elev <= -TOWER_CLEAR_M or piece.source in told:
                continue
            told.add(piece.source)
            sure = elev > -TOWER_DEEP_M and elev < TOWER_LEG_M
            (cp._judge(report, phase, piece.phase) if sure else report.warn)(
                "PYLON_HIT", f"{piece.op_id} " + (
                    f"压到现有高压铁塔 {spot}，抬高压低几米都躲不开。往边上挪 {math.ceil(short)} m 以上，中线离塔至少 {math.ceil(half + TOWER_RADIUS_M)} m"
                    if sure else f"从现有高压铁塔 {spot} 正下方的浅层地下过，全程是隧道一般碰不到，这么浅的没有实机样本，以预演为准" if elev < 0 else
                    f"从现有高压铁塔 {spot} 的塔身中间穿过，没有实机样本，以预演为准") + "（塔位按架空线分段点推算）",
                [piece.source], piece.phase, at=[r1(v) for v in tower], short_m=r1(short), elev_m=r1(elev))
        for name, box, no in lots:
            if no is not None and cp._point_gap(box, tower) < TOWER_RADIUS_M - TOUCH_M:
                report.warn("PYLON_HIT", f"{name} 的占地碰到现有高压铁塔 {spot}（塔位按架空线分段点推算，塔脚半径约 {TOWER_RADIUS_M:g} m），"
                            "碰到楼就过不了预演。挪开设施，或先把这段架空线改成地缆", [name], no, at=[r1(v) for v in tower])
    if cables:
        _check_cables(plan, pieces, cables, overhead, snapshot, terrain, phase, report)


def _snaps_to_air(end: Point, air: list[list[Point]], ground: list[list[Point]]) -> tuple[float, Point] | None:
    """线头会不会被桥接到架空线上，会就返回离它多远、接到哪一点。桥只看平面 8 m：先找最近的节点，没有节点才找最近的线段
    （RequestHandlers.Roads.cs 的 ResolveBuildEnd）；先碰到现有地缆的就接地缆，标高跟着地缆走。"""
    import city_plan as cp
    near = [min((cp._nearest(line, end)[0] for line in lines), default=math.inf) for lines in (air, ground)]
    nodes = [min((dist(end, p) for line in lines for p in line), default=math.inf) for lines in (air, ground)]
    first = nodes if min(nodes) < cp.SNAP_M else near
    if first[0] >= cp.SNAP_M or first[0] > first[1] + TOUCH_M:
        return None
    if first is nodes:
        return near[0], min((p for line in air for p in line), key=lambda p: dist(end, p))
    line = min(air, key=lambda line: cp._nearest(line, end)[0])
    return near[0], cp._along(line, cp._nearest(line, end)[1])


def _pulled(piece: Any, lines: dict[str, list[list[Point]]], others: list[dict[str, Any]]) -> list[tuple[Point, float, Point]]:
    """会被接到架空线上的线头：(方案位置, 离架空线多远, 接到哪一点)。others 是别的现有地缆。"""
    kind = piece.prefab.casefold().split("-")[0]
    theirs = [_ends(e) for e in others if e["prefab"].casefold().startswith(kind)]
    return [(end, *snap) for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)) if elev
            and (snap := _snaps_to_air(end, lines.get(kind, []), theirs))]


def _air(overhead: list[dict[str, Any]]) -> dict[str, list[list[Point]]]:
    return {kind: [_ends(e) for e in overhead if e["prefab"].casefold().startswith(kind)] for kind in CABLE_COVER_M}


def raised_cables(plan: dict[str, Any], pieces: list[Any], snapshot: dict[str, Any], sites: dict[str, Any],
                  standing: dict[str, dict[str, Any]], others: list[dict[str, Any]] | None) -> dict[str, Any]:
    """线头写的标高可能作废的地缆：编号 → 把那一头改成贴地的同一段，也就是最浅的样子。

    线头落在电厂、变电站占地里，会接到建筑自带的接线点上，标高跟着它走；接到架空线上的也一样。
    [实测: 单城两条写 -10、接在燃煤电厂的地缆，线头实际只有 -1.4 m，沿线浅 6–9 m，往另一头逐渐变准；接变电站的有的准、有的不准]
    """
    import city_plan as cp
    keys = {f["id"] for f in plan.get("facilities", []) if f.get("service") == "electricity" or POWER_SITE.search(str(f.get("prefab")))}
    boxes = [box for name, box, _ in _lots(plan, sites, standing, others) if name in keys or name.startswith("现有 ") and POWER_SITE.search(name)]
    old = power_edges(snapshot, "ground cable")
    built, lines, out = cp._built(pieces, "power", old, None), _air(power_edges(snapshot, "line")), {}
    for i, piece in enumerate(pieces):
        if piece.net != "power" or not piece.prefab.casefold().endswith("voltage ground cable"):
            continue
        air = {end for end, *_ in _pulled(piece, lines, [e for k, e in enumerate(old) if k not in built.get(i, ())])}
        a, b = (0.0 if elev < 0 and (end in air or any(cp._point_gap(box, end) == 0 for box in boxes)) else elev
                for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)))
        if (a, b) != (piece.e1, piece.e2):
            out[piece.op_id] = replace(piece, e1=a, e2=b)
    return out


def _check_cables(plan: dict[str, Any], pieces: list[Any], cables: list[int], overhead: list[dict[str, Any]], snapshot: dict[str, Any],
                  terrain: dict[str, Any] | None, phase: int | None, report: Any) -> None:
    import city_plan as cp
    old = power_edges(snapshot, "ground cable")
    built = cp._built(pieces, "power", old, None)
    lines = _air(overhead)

    def pulled(i: int) -> list[tuple[Point, float, Point]]:
        return _pulled(pieces[i], lines, [e for k, e in enumerate(old) if k not in built.get(i, ())])

    # 线头真被接走的，建成后整条线偏离方案，按方案线形认不出来：换成接走以后的线形再认一次。
    moved = list(pieces)
    for i in cables:
        if i not in built:
            spots = {end: to for end, _, to in pulled(i)}
            a, bend, b = pieces[i].path
            moved[i] = replace(pieces[i], path=(spots.get(a, a), bend, spots.get(b, b)))
    built = {**cp._built(moved, "power", old, None), **built}
    for i in cables:
        piece = pieces[i]
        kind = piece.prefab.casefold().split("-")[0]
        air = lines.get(kind, [])
        ends = [(end, gap) for end, gap, _ in pulled(i)]
        size, beside = cp._length(piece.path), 0.0
        marks = list(cp._samples(piece.points, 4.0)) if air else []
        for (a, fa), (b, fb) in zip(marks, marks[1:]):
            way = cp._heading(piece.points, (fa + fb) / 2)
            beside += (fb - fa) * size * any(
                cp._nearest(line, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))[0] < cp.SNAP_M
                and abs(sum(u * v for u, v in zip(way, cp._heading(line, 0.5)))) >= cp.PARALLEL_COS for line in air) * bool(piece.elevation(fa))
        if ends:
            what = "、".join(f"({p[0]:.0f}, {p[1]:.0f}) 离架空线 {gap:.1f} m" for p, gap in ends)
            why = f"线头 {what}，桥会把它接到架空线上，标高跟着变成地面，写的 elev 作废也不报错"
            if i in built:
                report.warn("CABLE_SNAPS_TO_LINE", f"{piece.op_id} 已经建成，但{why}：现场多半埋得很浅，沿线会鼓起土棱。看一眼，要改就拆掉重埋",
                            [piece.source], piece.phase)
            else:
                cp._judge(report, phase, piece.phase)(
                    "CABLE_SNAPS_TO_LINE", f"{piece.op_id} {why}，整段浮在地表、鼓起土棱。要接架空线的那一头写 elev 0，60 m 内拐开再降到 -10；其余节点离架空线"
                    f" {CABLE_APART_M:.0f} m 以上，不要贴着它平行走", [piece.source], piece.phase,
                    ends=[{"at": [r1(v) for v in p], "gap_m": r1(gap)} for p, gap in ends])
            continue
        if beside >= cp.PARALLEL_MIN_M and i not in built:
            report.warn("CABLE_SNAPS_TO_LINE", f"{piece.op_id} 有约 {beside:.0f} m 贴着架空线走，离它不到 {cp.SNAP_M:.0f} m，可能接到架空线上。单城样本里线身贴着走的没有接上，"
                        f"接上的都是线头；拿不准就离开 {CABLE_APART_M:.0f} m 以上，建成后回读一次", [piece.source], piece.phase)
        across = [line for line in air if any(cp._cross(a, b, *line) for a, b in zip(piece.points, piece.points[1:]))]
        if across and i not in built and max(piece.e1, piece.e2) < 0:
            report.warn("CABLE_SNAPS_TO_LINE", f"{piece.op_id} 从架空线下面横穿，会不会被接上去没有实机样本；建成后回读一次，看沿线有没有鼓起土棱",
                        [piece.source], piece.phase)
        if i in built or terrain is None:
            continue
        need, shallow, top = CABLE_COVER_M[kind], 0.0, max(piece.e1, piece.e2)
        if top < -1:  # 两端都在地下：中间跟着地面走，埋深取较浅的一头
            shallow = size if -top < need else 0.0
        else:  # 有一头在地面：按两端连线走，地面低于连线的地方就贴着地面
            a, b = cp._surface(terrain, piece.path[0], piece.e1), cp._surface(terrain, piece.path[2], piece.e2)
            for (p, fa), (_, fb) in zip(marks := list(cp._samples(piece.points, 4.0)), marks[1:]):
                ground = cp._surface(terrain, p, 0.0)
                if None not in (a, b, ground) and ground - min(ground, a + (b - a) * fa) < need:
                    shallow += (fb - fa) * size
        if shallow > (0.0 if top < -1 else CABLE_OUTLET_M):
            report.warn("CABLE_SHALLOW", f"{piece.op_id} 约有 {shallow:.0f} m 埋深不到 {need:.0f} m，游戏会把地面抬起来盖住它，沿线鼓起土棱。"
                        "出地口 60 m 内加一个节点降到 -10，其余走平", [piece.source], piece.phase, length_m=r1(shallow))
