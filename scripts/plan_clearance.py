#!/usr/bin/env python3
"""plan_clearance.py — 高架、匝道、桥和隧道与设施的竖向净距，轨道末端与车辆段接轨口，净空不足时坡度凑不凑得够。

由 city_plan.validate 调用。未实机验证：预制件的高度是 /prefabs/info 给的外形尺寸，桥墩落在哪里桥和快照都读不到。

  - 设施高度取方案 prefabs 里该预制件的 geometry.boundsMax.y（没有就用 geometry.size.y），地下部分取 boundsMin.y。快照的
    建筑清单不带高度，现有设施也按同名预制件到 prefabs 里查；查不到就警告“没核”。
  - 自长建筑不查（市长 2026-12-25：自长建筑照拆）；地图遗迹由 city_plan._check_scenery 按平面距离查；立交的占地是外接矩形，也不查。
  - 离地或入地不到半层的，方案里的路段由 city_plan._check_road_press 按平面压占查；新设施压住现有的地面道路或轨道没有查，以预演为准。
  - 车辆段接轨口从快照里已建的同款车辆段学：它自带的轨道伸出占地边线的端头就是接轨口。学不到就写明没核。
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Callable

import plan_completeness
from _common import CELL_M, dist, r1

# 以下是项目初值，待市长确认。
FACILITY_CLEAR_M = 2.0    # 桥底到楼顶、洞顶到地下室底不足这么多就提醒
CHAIN_MAX_M = 300.0       # 沿线找定死标高的端点，找这么远为止
PORT_EDGE_M = 1.0         # 自带轨道的端头伸到占地边线内 1 m 以外，才算接轨口
INNER_REACH_M = 10.0      # 自带轨道最多伸出占地这么远；再远的是别的线
DEPOT_DEPTH_M = 10.0      # 端头离地面不到一层，才是来接车辆段的；更深的是从下面过


def _heights(plan: dict[str, Any], prefab: Any) -> tuple[float, float] | None:
    """(楼顶, 地下最深处)，相对地面，米。读不到返回 None。"""
    info = next((p for name, p in (plan.get("prefabs") or {}).items() if name.casefold() == str(prefab).casefold()), None) or {}
    shape = info.get("geometry") or {}
    top = (shape.get("boundsMax") or {}).get("y")
    top = (shape.get("size") or {}).get("y") if top is None else top
    low = (shape.get("boundsMin") or {}).get("y")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return (float(top), min(0.0, float(low)) if number(low) else 0.0) if number(top) and top > 0 else None


def check_over_facilities(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], roads: dict[str, Any],
                          existing: list[dict[str, Any]], tracks: list[dict[str, Any]] | None,
                          terrain: dict[str, Any] | None, built: dict[int, set[int]],
                          standing: dict[str, dict[str, Any]], others: list[dict[str, Any]] | None,
                          phase: int | None, report: Any) -> None:
    """离地和入地的路、轨道从设施占地上下穿过。设施不分先后都查：先建桥后建学校同样要返工。两边都已建成的不查。

    existing、tracks 是现有道路和现有轨道；建筑自带的和方案自己已经修好的那几段不算。
    """
    import city_plan as cp  # 放在这里：city_plan 也要用本模块

    lots = []  # (叫法, 预制件, 占地框, 分期（已建成为 None）, 设施编号)
    names = {id(item): key for key, item in standing.items()}
    for item in [*(others or []), *standing.values()]:
        prefab, lot = str(item.get("prefab")), item.get("lotMeters") or {}
        if (cp.is_growable(prefab, item.get("kind")) or prefab.casefold().startswith(cp.SCENERY_PREFIX)
                or not (cp._is_num(lot.get("width")) and cp._is_num(lot.get("depth")))):
            continue
        at, key = (item["position"]["x"], item["position"]["z"]), names.get(id(item))
        lots.append((key or f"现有 {prefab}({at[0]:.0f}, {at[1]:.0f})", prefab,
                     cp._box(at, float(item.get("facingDegrees") or 0), lot["width"], lot["depth"]), None, key))
    facilities = {f["id"]: f for f in plan.get("facilities", [])}
    lots += [(key, f["prefab"], cp._lot_box(f, sites[key]), f["phase"], key) for key, f in facilities.items()
             if key in sites and key not in standing and f["place"] not in ("stop", "interchange")]
    hung = {key: {f["link"], cp.road_beside(roads, f)[0]} for key, f in facilities.items() if key in sites and f["place"] == "roadside"}

    nearby, half = cp._Nearby(), {}
    for i, piece in enumerate(pieces):
        if piece.net in ("road", "track") and max(abs(piece.e1), abs(piece.e2)) >= cp.LEVEL_GAP_M:
            nearby.add(("piece", i), piece.points)
            half["piece", i] = cp._half_width(plan, piece.prefab)
    standing_lines = {"road": existing, "rail": tracks or []}
    for what, net in (("road", "road"), ("rail", "track")):
        twins = {k for i, found in built.items() if pieces[i].net == net for k in found}
        for k, old in enumerate(standing_lines[what] if terrain is not None else []):
            if k not in twins and not old.get("partOfBuilding"):
                nearby.add((what, k), cp._road_points(old))
                half[what, k] = cp._half_width(plan, old.get("prefab"))
    if not half:
        return
    widest = max(half.values())

    def crossing(key: tuple[str, int], box: Any, top: float, low: float) -> tuple[float, float, bool] | None:
        """占地范围内最小的竖向净距，和净距最小处是不是从上面过；没有离地或入地的部分从占地里过，返回 None。

        坡地上设施会把占地整平到中心标高，也可能随路边标高走，读不准：前一个数取按中心标高和按当地地面算的较小值，后一个取较大值。
        """
        what, k = key
        piece = pieces[k] if what == "piece" else None
        old = None if piece else standing_lines[what][k]
        points = piece.points if piece else cp._road_points(old)
        prefab = piece.prefab if piece else str(old.get("prefab"))
        _, bottom, _, _, roof = cp.NET_HEIGHTS_M[cp._net_kind(plan, piece.net if piece else "road" if what == "road" else "track", prefab)]
        bottom = min(bottom, cp.DEEP_DECK_M.get(prefab, 0.0))
        ground = None if terrain is None else cp._surface(terrain, box[0], 0.0)
        worst = sure = math.inf
        above = True
        marks = list(cp._samples(points, 4.0))
        for (a, fa), (b, fb) in zip(marks, marks[1:]):
            if half[key] - cp._segment_gap(box, a, b) <= cp.ROAD_PRESS_TOLERANCE_M:
                continue
            f = (fa + fb) / 2
            p = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            if piece:
                elev, deck = piece.elevation(f), cp._deck(terrain, piece, f, p)
                if abs(elev) < cp.LEVEL_GAP_M:
                    continue
            else:
                deck, under = cp._road_height(old, f), cp._surface(terrain, p, 0.0)
                if deck is None or under is None or abs(deck - under) < cp.LEVEL_GAP_M + cp._relief(terrain, p):
                    continue
                elev = deck - under
            gaps = [level + bottom - top if elev > 0 else low - (level + roof)
                    for level in (elev, elev if deck is None or ground is None else deck - ground)]
            if min(gaps) < worst:
                worst, above = min(gaps), elev > 0
            sure = min(sure, max(gaps))
        return None if worst == math.inf else (worst, sure, above)

    def serves(net: str, line: str, prefab: str) -> bool:
        """轨道进自己这种车站、车辆段，不算穿过设施。"""
        rule = plan_completeness.RAIL_DEPOT.get({"subway": "metro", "train": "train"}.get(cp._net_kind(plan, net, line), ""))
        return net == "track" and (bool(rule and re.search(rule[1], prefab, re.I)) or "tram" in line.lower() and "tram" in prefab.lower())

    found: dict[tuple[str, int, bool, str], dict[str, tuple[float, float, str]]] = defaultdict(dict)
    unknown: dict[str, set[str]] = defaultdict(set)
    for name, prefab, box, no, key in lots:
        size = _heights(plan, prefab)
        for line, _, _ in nearby.within(box[0], math.hypot(box[2], box[3]) + widest):
            piece = pieces[line[1]] if line[0] == "piece" else None
            old = None if piece else standing_lines[line[0]][line[1]]
            fresh = piece is not None and line[1] not in built
            net, used = (piece.net, piece.prefab) if piece else ("road" if line[0] == "road" else "track", str(old.get("prefab")))
            if not fresh and no is None or piece and piece.base in hung.get(key, ()) or serves(net, used, prefab):
                continue
            gaps = crossing(line, box, *(size or (0.0, 0.0)))
            if gaps is None:
                continue
            gap, sure, above = gaps
            source = piece.source if piece else cp._road_name(old)
            if size is None:
                unknown[prefab].add(source)
                continue
            at_phase = max(n for n in (no, piece.phase if fresh else None) if n is not None)
            level = "hit" if sure < 0 else "near" if gap < FACILITY_CLEAR_M else "over" if above else ""
            if level:
                rows = found[source, at_phase, above, level]
                rows[name] = min(rows.get(name, (math.inf, 0.0, "")), (gap, size[0], prefab))
    spans: dict[int, list[tuple[str, str]]] = defaultdict(list)
    planned = {piece.source for piece in pieces}
    for (source, no, above, level), rows in sorted(found.items(), key=lambda row: (row[0][1], row[0][0], row[0][3])):
        ranked = sorted(rows.items(), key=lambda row: row[1][0])
        if level == "over":
            spans[no] += [(source, name) for name, _ in ranked]
            continue
        ids = [i for i in (source, *(name for name, _ in ranked)) if i in planned or i in facilities]
        extra = {"facilities": [{"name": name, "gap_m": r1(gap), "height_m": r1(top)} for name, (gap, top, _) in ranked[:30]]}
        text = "、".join(f"{name}（{'' if prefab in name else prefab + '，'}楼高 {top:.1f} m，" + (("桥底低过楼顶" if above else "洞顶高过设施的底") if gap < 0 else
                                                   "桥底只比楼顶高" if above else "洞顶只比设施的底低")
                        + f" {abs(gap):.1f} m）" for name, (gap, top, prefab) in ranked[:4])
        rough = "；占地坡大，按中心标高算撞上、按当地地面算够，读不准" if level == "near" and ranked[0][1][0] < 0 else ""
        way = "从设施占地正上方穿过" if above else "从设施占地正下方穿过"
        pier = "；桥墩也可能落在占地里，位置要看预演" if above else ""
        if level == "hit":
            cp._judge(report, phase, no)("ROAD_HITS_FACILITY", f"{source} {way}，高度撞上：{text}{pier}。改线、挪设施，或把路"
                                         f"{'抬高' if above else '压低'}到净距 {FACILITY_CLEAR_M:g} m 以上（初值，待市长确认）",
                                         ids, no, count=len(rows), **extra)
        else:
            report.warn("FACILITY_CLEARANCE_LOW", f"{source} {way}，净距不足 {FACILITY_CLEAR_M:g} m（初值，待市长确认）：{text}{rough}{pier}。"
                        "先建一头、预演不过另一头就要返工，最好平面上错开", ids, no, count=len(rows), **extra)
    for no, pairs in sorted(spans.items()):
        report.warn("ROAD_OVER_FACILITY", f"第 {no} 期有 {len(pairs)} 处高架从设施占地上方过，高度够，但桥墩可能落在占地里（位置桥读不到）："
                    + "、".join(f"{a} 过 {b}" for a, b in pairs[:5]) + "。预演确认，不行就错开",
                    [i for pair in pairs for i in pair if i in planned or i in facilities], no, count=len(pairs))
    if unknown:
        report.warn("FACILITY_HEIGHT_UNKNOWN", "读不到这些设施的高度，高架或隧道从占地里穿过够不够高没有核："
                    + "、".join(f"{name}（{'、'.join(sorted(who)[:3])}）" for name, who in sorted(unknown.items()))
                    + "。把它们的 /prefabs/info 响应补进 prefabs", sorted({i for who in unknown.values() for i in who if i in planned}),
                    field="prefabs[].geometry")


# ------------------------------------------------------------------ 车辆段接轨口

def _local(box: Any, p: tuple[float, float]) -> tuple[float, float]:
    (x, z), (ux, uz), _, _ = box
    return (p[0] - x) * ux + (p[1] - z) * uz, (p[1] - z) * ux - (p[0] - x) * uz


def _world(box: Any, p: tuple[float, float]) -> tuple[float, float]:
    (x, z), (ux, uz), _, _ = box
    return x + p[0] * ux - p[1] * uz, z + p[0] * uz + p[1] * ux


def depot_ports(snapshot: dict[str, Any], tracks: list[dict[str, Any]] | None) -> dict[str, list[tuple[float, float]]]:
    """车辆段预制件（小写）→ 接轨口相对中心、未旋转的坐标，从快照里已建的同款学。"""
    import city_plan as cp
    own = [cp._road_points(t) for t in tracks or [] if t.get("partOfBuilding")]
    ports: dict[str, list[tuple[float, float]]] = {}
    for item in plan_completeness._buildings(snapshot):
        name, lot = str(item.get("prefab")), item.get("lotMeters") or {}
        if not any(re.search(rule, name, re.I) for kind, rule in plan_completeness.DEPOTS.items() if kind != "bus") or not lot.get("width"):
            continue
        box = cp._box((item["position"]["x"], item["position"]["z"]), float(item.get("facingDegrees") or 0), lot["width"], lot["depth"])
        inner = [line for line in own if all(cp._point_gap(box, p) <= INNER_REACH_M for p in (line[0], line[-1]))]
        found = []
        for n, line in enumerate(inner):
            for end in (line[0], line[-1]):
                u, v = _local(box, end)
                if ((abs(u) >= box[2] - PORT_EDGE_M or abs(v) >= box[3] - PORT_EDGE_M)
                        and not any(m != n and cp._nearest(other, end)[0] < 1.0 for m, other in enumerate(inner))):
                    found.append((u, v))
        if len(found) > len(ports.get(name.casefold(), ())):
            ports[name.casefold()] = found
    return ports


def check_depot_ends(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], snapshot: dict[str, Any],
                     tracks: list[dict[str, Any]] | None, laid: dict[int, set[int]], standing: dict[str, Any],
                     phase: int | None, report: Any) -> set[str]:
    """新轨道的末端须落在车辆段接轨口上，伸进占地就会压住它自带的股道。返回有轨道末端伸到占地边的新车辆段。"""
    import city_plan as cp
    depots = [f for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop" and any(
        re.search(rule, str(f.get("prefab")), re.I) for kind, rule in plan_completeness.DEPOTS.items() if kind != "bus")]
    lines = [(i, p) for i, p in enumerate(pieces) if p.net == "track"]
    if not depots or not lines:
        return set()
    ports = depot_ports(snapshot, tracks)
    reached, unsure = set(), []
    for f in depots:
        item = standing.get(f["id"])
        at, turn = ((item["position"]["x"], item["position"]["z"]), float(item.get("facingDegrees") or 0)) if item else (
            sites[f["id"]].at, sites[f["id"]].rotation)
        box = cp._box(at, turn, *sites[f["id"]].size)
        kind = "tram" if "tram" in f["prefab"].lower() else "subway" if re.search(r"subway|metro", f["prefab"], re.I) else "train"
        known = [_world(box, p) for p in ports.get(f["prefab"].casefold(), ())]
        for i, piece in lines:
            if i in laid or cp._net_kind(plan, "track", piece.prefab) != kind:
                continue
            for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
                if cp._point_gap(box, end) >= cp.SNAP_M or abs(elev) >= DEPOT_DEPTH_M:
                    continue
                reached.add(f["id"])
                if not known:
                    unsure.append((f["id"], piece.source))
                    continue
                port = min(known, key=lambda p: dist(p, end))
                gap = dist(port, end)
                if gap < cp.SNAP_M or cp._point_gap(box, end) > 0:
                    continue
                no = piece.phase if item else max(piece.phase, f["phase"])
                cp._judge(report, phase, no)(
                    "TRACK_INTO_DEPOT", f"{piece.source} 的末端 ({end[0]:.0f}, {end[1]:.0f}) 伸进车辆段 {f['id']}，离最近的接轨口 "
                    f"({port[0]:.0f}, {port[1]:.0f}) {gap:.0f} m，会压住段内自带的股道。末端挪到接轨口上；接轨口按城里已建的同款车辆段换算，"
                    "先放车辆段、回读坐标再接最稳妥", [piece.source, f["id"]], no, port=[r1(v) for v in port], gap_m=r1(gap))
    if unsure:
        report.warn("DEPOT_PORT_UNKNOWN", "快照里没有已建的同款车辆段（或没有它自带的轨道），接轨口在哪里没有核："
                    + "、".join(f"{track} 接 {depot}" for depot, track in dict.fromkeys(unsure))
                    + "。先放车辆段，回读接轨口再定轨道末端", [i for pair in unsure for i in pair[::-1]])
    return reached - set(standing)


# ------------------------------------------------------------------ 净空不足时凑不凑得够

def short_of_run(plan: dict[str, Any], pieces: list[Any], lines: Any, sites: dict[str, Any], terrain: dict[str, Any] | None,
                 same_level: Callable[[int, float, tuple[str, int], float], bool], taken: Callable[[int, int], bool],
                 i: int, at: float, rise: float, reach: float) -> str | None:
    """路段 i 在 at 处要再抬高 rise 米（负数是压低），受定死标高的端点和坡度上限所限做不到时返回原因。

    reach 是对方的半宽：对方路面边上就得凑够。taken(j, i) 表示修 i 时 j 已经建好。端点标高没定死的往下接着找，找不到算做得到。
    """
    import city_plan as cp
    here, up = pieces[i], 1.0 if rise > 0 else -1.0

    def height(j: int, f: float) -> float:
        p = cp._along(pieces[j].points, f)
        deck = cp._deck(terrain, pieces[j], f, p)
        return pieces[j].elevation(f) if deck is None else deck

    def held(j: int, side: float) -> tuple[str | None, list[tuple[int, float]]]:
        """(端点标高为什么是定死的, 接下去的新路段和从哪一端接)。"""
        piece = pieces[j]
        end, onward = piece.path[2 if side else 0], []
        for key, _, f in lines.close(end):
            if key == ("piece", j) or not same_level(j, side, key, f):
                continue
            if key[0] == "piece":
                if pieces[key[1]].net != piece.net:
                    continue
                if taken(key[1], i):
                    return "接已建的路", []
                if min(f, 1 - f) < 0.01:
                    onward.append((key[1], round(f)))
            elif key[0] == ("road" if piece.net == "road" else "rail"):
                return "接现有的路" if piece.net == "road" else "接现有轨道", []
        if piece.net == "track" and not onward:
            kind = {"subway": "metro", "train": "train"}.get(cp._net_kind(plan, "track", piece.prefab))
            for f in plan.get("facilities", []):
                if kind and f["id"] in sites and re.search(plan_completeness.RAIL_DEPOT[kind][1], str(f.get("prefab")), re.I) \
                        and dist(end, sites[f["id"]].at) <= plan_completeness.TRACK_REACH_M:
                    return f"接车站 {f['id']}", []
        return None, onward

    want = height(i, at) + rise
    try:
        grade = cp._prefab_number(plan, here.prefab, "network", "maxSlope")
    except cp.DataMissing:
        return None  # 缺坡度上限由 validate 统一报
    size = cp._length(here.path)
    queue, seen = [(i, 0.0, at * size), (i, 1.0, (1 - at) * size)], {i}
    while queue:
        j, side, run = queue.pop()
        why, onward = held(j, side)
        if why:
            need, room = up * (want - height(j, side)), grade * max(0.0, run - reach)
            if need > room + 0.05:
                return f"{why}的端点离交点只有 {run:.0f} m，标高要差 {need:.1f} m，按坡度最多做到 {room:.1f} m"
            continue
        for k, f in onward:
            length = cp._length(pieces[k].path)
            if k not in seen and run < CHAIN_MAX_M:
                seen.add(k)
                queue.append((k, 1.0 - f, run + length))
    return None


def near_ruin(gap: float, hard: bool) -> bool:
    """路面或设施离遗迹不到一格，按压到处理（初值，待市长确认）。"""
    return hard and gap < CELL_M
