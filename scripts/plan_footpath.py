#!/usr/bin/env python3
"""plan_footpath.py — 步道、人行天桥和地道（links 里 net=path 的路段）：跨路净空、平着穿过、两端接没接上、天桥绕不绕。

由 city_plan.validate 调用。机制读自本机游戏程序集和原版预制件；天桥实机建过一座（见 03 册 §4.1），地道没有。

  - 净空用 city_plan.NET_HEIGHTS_M 与 _clearance，按步道压到对方路面的整段宽度量，不只看中线交点。坡度由 city_plan._check_pieces 查；离地不到
    半层的部分压到设施、遗迹由 _check_road_press、_check_scenery 查，更高更低的由 plan_clearance 查。
  - 高差够所需的一半，游戏会自己把步道抬高或压低到够；不到一半就把两条拉平并成路口：道路切开、加斑马线。铁路不能这样过。
  - 桥墩：长过 38 m 的高架段由游戏自动分段，分段点先放在被跨道路的两侧（CourseSplitSystem）；路面连步道宽超过 38 m 时放不开，提醒。
  - 没有查：穿过分区框（步道占不占格子没有依据）、方案自己的节点落在桥下路面里、抬升是否超出预制件的工具范围、专用步道桥的段长限制、
    快照里没有的现有步道、端头接上以后有没有人走。
"""
from __future__ import annotations

import heapq
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from _common import dist, norm_class, r1

STATION = re.compile(r"(subway|metro|train|tram|bus|rail\w*)[ _]?(station|terminal)|airport|harbor", re.I)
FLAT_M = 1.0        # 高差、离地在 1 m 以内算贴地，与 city_plan._deck 一致
# 建成路口会自动装灯的路型（道路预制件的 m_TrafficLights），看路型，不看道路等级。
LIT = re.compile(r"(medium|large|xl) road|small road (asymmetric|oneway - 3)|quaylarge|trussarchbridge|tied arch", re.I)
SNAP_RISE_M = 2.0   # 步道离地到 2 m 才算抬起（步道预制件的 m_ElevationLimit）；低于它的，被吸到路面上也无妨
# 端头不接路口时，游戏把断头接到最近的人行道：离路缘不超过半个步道宽加 4 m，高差 8 m 内，朝向与指向道路的方向夹角 45 度内
#（NetInitializeSystem 的 LocalConnectData、ReferencesSystem.ValidateConnection）。
# 悬在半空的断头程序也会接，能不能走没有核实，所以离路面 2 m 以内才算接上。
JOIN_M, JOIN_HEIGHT_M, JOIN_COS = 4.0, 8.0, 0.7071
PIER_RISE_M, PIER_SPAN_M = 4.0, 38.0  # 离地 4 m 起才有桥墩；一跨最长 40 m 的 0.95 倍
TUNNEL_M = 6.0      # 地道最深处要到 6 m
# 行人寻路的代价（PathUtils.CalculateCost、PedestrianPathfind）：步行 6 km/h，人行道每米舒适代价 1、步道 0.5，过一次斑马线 20。
# 权重取市民的中值（时间 5.625、舒适 2），真实市民各不相同，所以只提醒。初值，待市长确认。
WALK_MPS, TIME_WEIGHT, COMFORT_WEIGHT = 6 / 3.6, 5.625, 2.0
PATH_COST = TIME_WEIGHT / WALK_MPS + COMFORT_WEIGHT * 0.5
SIDEWALK_COST = TIME_WEIGHT / WALK_MPS + COMFORT_WEIGHT * 1.0
CROSSWALK_COST = COMFORT_WEIGHT * 20.0


@dataclass(frozen=True)
class _Line:
    """步道会碰到的一条道路或轨道。"""
    name: str
    prefab: str
    kind: str              # city_plan._net_kind 的类别
    rank: str              # rail、fast（快速路和匝道）、main（主干路）、lit（路口会装灯的其他路）或空
    half: float
    phase: int | None      # 现有的为 None
    piece: Any             # 现有的为 None
    road: dict[str, Any] | None
    points: list[tuple[float, float]]
    edges: frozenset[str]  # 现场已有的路段编号


def dead_ends(pieces: list[Any]) -> dict[tuple[int, int], tuple[float, float]]:
    """步道的断头，即没接着另一段步道的端点：(路段序号, 0 起点或 1 终点) → 坐标。游戏只把断头接到人行道上。"""
    import city_plan as cp  # 放在这里：city_plan 也要用本模块
    walks, found = cp._Nearby(), {}
    for i, piece in enumerate(pieces):
        if piece.net == "path":
            walks.add(i, piece.points)
    for i, piece in enumerate(pieces):
        if piece.net == "path":
            reach = min(cp.SNAP_M, dist(piece.path[0], piece.path[2]) / 2)  # 短段下发时吸附距离也是半长
            for side, end, elev in ((0, piece.path[0], piece.e1), (1, piece.path[2], piece.e2)):
                if not any(j != i and abs(pieces[j].elevation(at) - elev) < cp.LEVEL_GAP_M for j, _, at in walks.within(end, reach)):
                    found[i, side] = end
    return found


def station_doors(ends: dict[tuple[int, int], tuple[float, float]], prefab: Any, box: Any) -> list[tuple[float, float]]:
    """搭到这座车站占地上的断头。只有断头附近那一小段是去站点的，不算压占；从车站里穿过去的照查。出入口的位置读不到，按占地边算。"""
    import city_plan as cp
    return [end for end in ends.values() if cp._point_gap(box, end) < cp.SNAP_M] if STATION.search(str(prefab)) else []


def _equal_length(across: float, along: float) -> float:
    """天桥连坡道走多长，就和“沿路走 along 米到平面过街处、过 across 米宽的路、再走回来”一样费劲。"""
    return ((2 * along + across) * SIDEWALK_COST + CROSSWALK_COST) / PATH_COST


def check(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], existing: list[dict[str, Any]],
          tracks: list[dict[str, Any]] | None, terrain: dict[str, Any] | None, laid: dict[int, set[int]],
          others: list[dict[str, Any]] | None, ramps: set[str], junctions: Any, phase: int | None, report: Any) -> None:
    """laid 是现场已按方案修好的路和轨道；junctions 是全部建完后的路口（_junction_map），缺现状路网时为 None。"""
    import city_plan as cp
    paths = [i for i, piece in enumerate(pieces) if piece.net == "path"]
    if not paths:
        return

    def rank(prefab: str, road_class: str, ramp: bool) -> str:
        return "fast" if ramp or road_class == "expressway" or cp._is_expressway(prefab) or cp._is_ramp(prefab) else \
            "main" if road_class == "arterial" else "lit" if LIT.search(prefab) else ""

    rows: list[_Line] = []
    standing = {"road": existing, "track": tracks or []}
    for i, piece in enumerate(pieces):
        if piece.net in standing:
            rows.append(_Line(piece.source, piece.prefab, cp._net_kind(plan, piece.net, piece.prefab),
                              "rail" if piece.net == "track" else rank(piece.prefab, piece.road_class, piece.base in ramps),
                              cp._half_width(plan, piece.prefab), piece.phase, piece, None, piece.points,
                              frozenset(cp._road_name(standing[piece.net][k]) for k in laid.get(i, ()))))
    for net, items in standing.items():
        own = {k for i, found in laid.items() if pieces[i].net == net for k in found}  # 就是方案路段自己
        for k, road in enumerate(items):
            if k not in own:
                prefab, name = str(road.get("prefab")), cp._road_name(road)
                rows.append(_Line(name, prefab, cp._net_kind(plan, net, prefab), "rail" if net == "track" else rank(prefab, norm_class(prefab), False),
                                  cp._half_width(plan, prefab), None, None, road, cp._road_points(road), frozenset([name])))
    lines, free = cp._Nearby(), dead_ends(pieces)
    for n, line in enumerate(rows):
        lines.add(n, line.points)
    widest = max((line.half for line in rows), default=0.0)

    def above(piece: Any, at: float, line: _Line, theirs: float, p: tuple[float, float]) -> tuple[float, float] | None:
        """对方比步道高多少（可为负）和误差。方案里的路按 elev 相减和按完工路面各算一次，取小的。读不到返回 None。"""
        if line.piece is None:
            return cp._above(terrain, line.road, theirs, p, piece, at)
        told = line.piece.elevation(theirs) - piece.elevation(at)
        return min(told, cp._rise(terrain, piece, at, line.piece, theirs, p), key=abs), 0.0

    stations = [(cp._lot_box(f, sites[f["id"]]), f["phase"]) for f in plan.get("facilities", [])
                if f["id"] in sites and f["place"] not in ("stop", "interchange") and STATION.search(f["prefab"])]
    stations += [(cp._box((item["position"]["x"], item["position"]["z"]), float(item.get("facingDegrees") or 0), lot["width"], lot["depth"]), 0)
                 for item in others or [] if STATION.search(str(item.get("prefab")))
                 and cp._is_num((lot := item.get("lotMeters") or {}).get("width")) and cp._is_num(lot.get("depth"))]

    # (步道, 对方) → 最差的一处：(高差, 所需高差, 结论, 位置, 分期)。结论 warn 是游戏能自己凑够，error 是凑不够
    low: dict[tuple[str, str], tuple[float, float, str, tuple[float, float], int]] = {}
    flat: dict[tuple[str, str], tuple[bool, _Line, tuple[float, float], int]] = {}  # 平着碰上的：是否确定
    pulled: dict[tuple[str, str], tuple[float, tuple[float, float], int]] = {}
    ground: dict[int, list[float]] = defaultdict(list)  # 道路序号 → 步道平着过街的位置（长度比例）
    clear: list[tuple[int, float, int, float]] = []     # 立体跨过一般道路的：(步道, 位置, 道路序号, 位置)
    exits: set[tuple[int, int]] = set()
    # (步道, 分期, 原因) → 端头。原因：""没有可接的，"high"悬在半空，数字是要等哪一期的路
    loose: dict[tuple[str, int, str | int], list[tuple[float, float]]] = defaultdict(list)
    shallow: dict[tuple[str, str], tuple[float, tuple[float, float], int]] = {}
    piers: dict[tuple[str, str], tuple[float, tuple[float, float], int]] = {}

    def note_flat(piece: Any, n: int, sure: bool, p: tuple[float, float]) -> None:
        line, key = rows[n], (piece.source, rows[n].name)
        if line.rank and (key not in flat or sure > flat[key][0]):
            flat[key] = sure, line, p, max(piece.phase, line.phase or 0)

    for i in paths:
        piece, joined = pieces[i], set()
        for side, end, inner in ((0, piece.path[0], piece.points[1]), (1, piece.path[2], piece.points[-2])):
            near = [(n, gap, theirs, *found) for n, gap, theirs in lines.within(end, widest + cp._half_width(plan, piece.prefab) + JOIN_M)
                    if (found := above(piece, float(side), rows[n], theirs, end))]
            met = [(n, theirs) for n, gap, theirs, rise, blur in near if gap < cp.SNAP_M and rows[n].kind not in ("subway", "tram")
                   and (rows[n].phase or 0) <= piece.phase and abs(rise) - blur < SNAP_RISE_M]
            for n, gap, theirs, rise, blur in near:
                if gap < cp.SNAP_M and rows[n].kind not in ("subway", "tram") and (rows[n].phase or 0) <= piece.phase and abs(rise) - blur >= SNAP_RISE_M:
                    pulled[piece.source, rows[n].name] = abs(rise), end, piece.phase
                    joined.add(n)
            # 接在现成的路口上，不另外切开路、不多装灯。
            node = cp._node_near(junctions, end) if junctions else None
            corner = len(met) > 1 if junctions is None else node is not None and sum(
                arm.piece is None or arm.piece.phase <= piece.phase for arm in junctions[1][node]) >= 3
            for n, theirs in met:
                joined.add(n)
                ground[n].append(theirs)
                if rows[n].rank in ("rail", "fast") or not corner:
                    note_flat(piece, n, True, end)
            size = dist(end, inner) or 1.0
            toward = (end[0] - inner[0]) / size, (end[1] - inner[1]) / size

            def beside(n: int, gap: float, theirs: float) -> bool:
                """平面上够不够游戏把断头接到这条路的人行道上。"""
                q = cp._along(rows[n].points, theirs)
                return (rows[n].kind == "road" and rows[n].rank != "fast"
                        and gap <= rows[n].half + cp._half_width(plan, piece.prefab) + JOIN_M
                        and ((q[0] - end[0]) * toward[0] + (q[1] - end[1]) * toward[1]) >= JOIN_COS * gap)

            alone = (i, side) in free
            ways = [(rows[n].phase or 0, abs(rise) - blur) for n, gap, theirs, rise, blur in near  # (哪一期起有, 高差)
                    if gap < cp.SNAP_M and rows[n].kind not in ("subway", "tram") or alone and beside(n, gap, theirs)]
            ways += [(no, abs(piece.e2 if side else piece.e1)) for box, no in stations if alone and cp._point_gap(box, end) < cp.SNAP_M]
            opens = min((no for no, high in ways if high < SNAP_RISE_M), default=None)
            if opens is not None:
                exits.add((i, side))
            if alone and (opens is None or opens > piece.phase) and (piece.source, end) not in {(a, p) for (a, _), (_, p, _) in pulled.items()}:
                loose[piece.source, piece.phase, opens or ("high" if any(high <= JOIN_HEIGHT_M for _, high in ways) else "")].append(end)

        half, size = cp._half_width(plan, piece.prefab), cp._length(piece.path)
        hits = {n: (at, theirs) for n, at, theirs in lines.crossings(piece.points)}
        worst: dict[int, tuple[str, float, float, tuple[float, float]]] = {}
        order = {"clear": 0, "warn": 1, "error": 2, "maybe": 3, "flat": 4}
        spots = [(p, at) for p, at in cp._samples(piece.points, 2.0)] + [(cp._along(piece.points, at), at) for at, _ in hits.values()]
        for p, at in spots:
            for n, gap, theirs in lines.within(p, widest + half):
                line = rows[n]
                if n in joined or gap >= line.half + half or not (found := above(piece, at, line, theirs, p)):
                    continue
                rise, blur = found
                me, it = ("path", piece.elevation(at), piece.prefab), (line.kind, piece.elevation(at) + rise, line.prefab)
                need, have = cp._clearance(me, it) if rise > 0 else cp._clearance(it, me), abs(rise)
                low_path = line.piece is None and abs(piece.elevation(at)) <= FLAT_M  # 贴地的步道碰现有的路，高差多半是地形误差
                state = ("flat" if have <= FLAT_M or low_path and have <= need / 2 else "maybe" if low_path and have < need / 2 + blur else
                         "clear" if have >= need else "warn" if need - have < have + blur else "error")
                if n not in worst or (order[state], -have) > (order[worst[n][0]], -worst[n][1]):
                    worst[n] = state, have, need, p
        for n, (state, have, need, p) in worst.items():
            line, no = rows[n], max(piece.phase, rows[n].phase or 0)
            if state in ("flat", "maybe"):
                note_flat(piece, n, state == "flat" and n in hits, p)  # 只是蹭到路面、没有穿过去的，会不会并成路口是推断
                if n in hits:
                    ground[n].append(hits[n][1])
            elif state != "clear":
                key = piece.source, line.name
                if key not in low or (state == "error", -have) > (low[key][2] == "error", -low[key][0]):
                    low[key] = have, need, state, p, no
            if state not in ("clear", "warn") or n not in hits:
                continue
            at, theirs = hits[n]
            if line.kind == "road" and line.rank != "fast":
                clear.append((i, at, n, theirs))
            p, elev = cp._along(piece.points, at), piece.elevation(at)
            rise = found[0] if (found := above(piece, at, line, theirs, p)) else 0.0
            if rise > 0 and -TUNNEL_M < elev <= -SNAP_RISE_M and elev + rise < SNAP_RISE_M:
                shallow[piece.source, line.name] = -elev, p, no
            if rise < 0 and elev >= PIER_RISE_M and size > PIER_SPAN_M:
                (ux, uz), (vx, vz) = cp._heading(piece.points, at), cp._heading(line.points, theirs)
                across = 2 * line.half / max(abs(ux * vz - uz * vx), 0.1) + 2 * half
                if across > PIER_SPAN_M:
                    piers[piece.source, line.name] = across, p, no

    planned = {piece.source for piece in pieces}

    def ids(a: str, b: str) -> tuple[list[str], dict[str, Any]]:
        return ([a, b], {}) if b in planned else ([a], {"existing": [b]})

    for (a, b), (rise, p, no) in pulled.items():
        who, extra = ids(a, b)
        cp._judge(report, phase, no)("SNAP_CONFLICT", f"{a} 的端点离 {b} 的中线不到 {cp.SNAP_M:.0f} m，高差却有 {rise:.0f} m；桥的吸附不看高度，"
                                     "会把它接到那条路的路面上。把节点移到路边线外", who, no, at=[r1(v) for v in p], **extra)
    for (a, b), (have, need, state, p, no) in low.items():
        if (a, b) in flat or (a, b) in pulled:
            continue
        who, extra = ids(a, b)
        text = f"{a} 与 {b} 上下只差 {have:.1f} m，步道净空至少要 {need:.1f} m；"
        if state == "warn":
            report.warn("CLEARANCE_TOO_LOW", text + "游戏会自动抬高或压低步道来凑，坡道先建好就凑不动，预演会失败。把跨越段两端节点的 elev 调到够",
                        who, no, gap_m=r1(have), need_m=r1(need), at=[r1(v) for v in p], **extra)
        else:
            cp._judge(report, phase, no)(
                "CLEARANCE_TOO_LOW", text + "差得太多，游戏会把步道拉回路面并成平面路口，或拒绝。把跨越段两端节点的 elev 调到够，坡道起点放在路边线外",
                who, no, gap_m=r1(have), need_m=r1(need), at=[r1(v) for v in p], why="步道自己的高度", **extra)
    for (a, b), (sure, line, p, no) in flat.items():
        who, extra = ids(a, b)
        if line.rank == "lit":
            report.warn("PATH_AT_GRADE", f"{a} 在路段中间平着接到或穿过 {b}（{line.prefab}）：这种路型的路口自带红绿灯，会多装一处，车多停一次。"
                        "过街放到现有路口；确实要在这里过街，就接受多一处灯，或那条路改用不带灯的路型", who, no, at=[r1(v) for v in p], **extra)
            continue
        if line.rank == "main":
            report.warn("PATH_AT_GRADE", f"{a} 平着接到或穿过主干路 {b}：游戏会在这里把路切开、加斑马线，带红绿灯的路型还会装灯，主路多停一次。"
                        "过街放到现有路口，或抬到净空够再跨过去", who, no, at=[r1(v) for v in p], **extra)
            continue
        what, result = (("快速路", "游戏不拦，会切开快速路变成过街口") if line.rank == "fast" else
                        ("铁路轨道", "会建成平交道口" if line.kind == "train" else "游戏不让它们相接，会报碰撞"))
        (cp._judge(report, phase, no) if sure else report.warn)(
            "PATH_AT_GRADE", f"{a} 平着接到或穿过{what} {b}，{result}；改成天桥或地道，抬升或下沉到净空够，端头停在路边线外"
            + ("" if sure else "。端头只是伸进路面，或高差没超出地形误差，拿不准，施工前用预演核对"), who, no, at=[r1(v) for v in p], **extra)
    for (a, b), (deep, p, no) in shallow.items():
        who, extra = ids(a, b)
        report.warn("PATH_TUNNEL_SHALLOW", f"{a} 从 {b} 下面过，只压到地面以下 {deep:.1f} m：不到 {TUNNEL_M:.0f} m 可能建成露天的沟，不是地道（未实机验证）。"
                    f"跨越段两端节点的 elev 压到 -{TUNNEL_M:.0f} 以下", who, no, depth_m=r1(deep), at=[r1(v) for v in p], **extra)
    for (a, b), (across, p, no) in piers.items():
        who, extra = ids(a, b)
        report.warn("PATH_PIER_ON_ROAD", f"{a} 跨 {b} 时，路面连步道宽有 {across:.0f} m，超过一跨的 {PIER_SPAN_M:.0f} m，自动加的桥墩可能落在路上或贴着路边"
                    "（未实机验证）。改成垂直跨过，或换路面窄的一段跨", who, no, across_m=r1(across), at=[r1(v) for v in p], **extra)
    half_of = {piece.source: cp._half_width(plan, piece.prefab) for piece in (pieces[i] for i in paths)}
    for (source, no, why), ends in loose.items():
        spots = "、".join(f"({x:.0f}, {z:.0f})" for x, z in ends[:4])
        away = f"端头朝着路停在路边线外 {half_of[source] + 1:g}–{half_of[source] + 3:g} m（按这条步道的宽度算），游戏会接到这一侧人行道"
        text = (f"悬在半空，没落地：程序上可能接到旁边的路或站点，能不能走没有核实。坡道降到地面再接，{away}" if why == "high" else
                f"要接的路或站点第 {why} 期才建，在那之前没人能上去。步道挪到第 {why} 期，或把那条路提前" if why else
                f"没接到能走人的路、别的步道或站点，建成没人能上去。{away}；与路平行的不接。快照不含现有步道，本来就接现有步道的不用改")
        report.warn("PATH_END_LOOSE", f"{source} 的端头 {spots} {text}", [source], no, at=[[r1(x), r1(z)] for x, z in ends])

    if junctions is None:
        return
    spots_at, arms_at = junctions
    removed = [cp._xz(item["at"]) for item in plan.get("junctions") or []
               if any(row.get("crosswalk") == "remove" for row in item.get("approaches") or [])]

    def to_exit(i: int, side: int, walked: float) -> float | None:
        """从这一端沿步道走到最近一处能下到街上的端头，共多少米。"""
        queue, seen = [(walked, i, side)], {i}
        while queue:
            total, j, s = heapq.heappop(queue)
            if (j, s) in exits:
                return total
            end, elev = pieces[j].path[2 if s else 0], (pieces[j].e2 if s else pieces[j].e1)
            for k in paths:
                # 末端朝向路的那一小段可能短过吸附距离，两头都在附近，取近的一头。
                gap, t, e = min((dist(pieces[k].path[0], end), 0, pieces[k].e1), (dist(pieces[k].path[2], end), 1, pieces[k].e2))
                if k not in seen and gap < cp.SNAP_M and abs(e - elev) < cp.LEVEL_GAP_M:
                    seen.add(k)
                    heapq.heappush(queue, (total + cp._length(pieces[k].path), k, 1 - t))
        return None

    def to_crossing(n: int, theirs: float) -> float | None:
        """沿被跨的路走到最近一处平面过街的地方有多远。路口按有斑马线算，方案里取消了斑马线的不算；找不到返回 None。"""
        line, size = rows[n], cp.polyline_length(rows[n].points)
        found = [abs(f - theirs) * size for f in ground[n]]
        for sign in (1, -1):
            nodes = []
            for node, p in spots_at.items():
                gap, f = cp._nearest(line.points, p)
                if gap < cp.SNAP_M and sign * (f - theirs) > 0 and any(
                        arm.piece is not None and line.piece is not None and arm.piece.op_id == line.piece.op_id
                        or arm.edge.removeprefix("road:").split("~")[0] in line.edges for arm in arms_at[node]):
                    nodes.append((abs(f - theirs) * size, str(node), node, p))
            if not nodes:
                continue
            along, _, node, p = min(nodes)
            if len(arms_at[node]) == 2:  # 只是同一条路的分段点，接着往外走
                here = cp._along(line.points, theirs)
                outward = max(arms_at[node], key=lambda arm: math.sin(math.radians(arm.bearing)) * (p[0] - here[0])
                              + math.cos(math.radians(arm.bearing)) * (p[1] - here[1]))
                more, node = cp._walk(junctions, outward)
                along += more
            if len(arms_at[node]) >= 3 and all(dist(spots_at[node], q) > cp.SNAP_M for q in removed):
                found.append(along)
        return min(found, default=None)

    told: set[tuple[str, str]] = set()
    for i, at, n, theirs in clear:
        size, line = cp._length(pieces[i].path), rows[n]
        a, b, along = to_exit(i, 0, at * size), to_exit(i, 1, (1 - at) * size), to_crossing(n, theirs)
        if a is None or b is None or along is None or (pieces[i].source, line.name) in told:
            continue
        limit = _equal_length(2 * line.half, along)
        if a + b > limit:
            told.add((pieces[i].source, line.name))
            who, extra = ids(pieces[i].source, line.name)
            report.warn("PATH_DETOUR", f"{pieces[i].source} 跨 {line.name} 连上下坡要走 {a + b:.0f} m，最近的平面过街只隔 {along:.0f} m；从路边走，"
                        f"超过约 {limit:.0f} m 多半没人走天桥（初值，待市长确认）。挪到离路口更远的地方，或留地面过街；"
                        "两端直接连后街、站点或学校的可以不管", who, max(pieces[i].phase, line.phase or 0),
                        walk_m=r1(a + b), limit_m=r1(limit), crossing_m=r1(along), **extra)
