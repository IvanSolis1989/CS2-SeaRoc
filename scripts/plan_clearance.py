#!/usr/bin/env python3
"""plan_clearance.py — 高架、匝道、桥和隧道与设施的竖向净距，地铁站与地缆，轨道末端与车辆段接轨口，净空不足时坡度凑不凑得够。

由 city_plan.validate 调用。未实机验证：预制件的高度是 /prefabs/info 给的外形尺寸。桥墩落点另由 plan_piers.py 推算。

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
from typing import Any, Callable, Iterator

import plan_completeness
import plan_footpath
from _common import CELL_M, dist, r1

# 以下是项目初值，待市长确认。
FACILITY_CLEAR_M = 2.0    # 桥底到楼顶、洞顶到地下室底不足这么多就提醒
CHAIN_MAX_M = 300.0       # 沿线找定死标高的端点，找这么远为止
PORT_EDGE_M = 1.0         # 自带轨道的端头伸到占地边线内 1 m 以外，才算接轨口
INNER_REACH_M = 10.0      # 自带轨道最多伸出占地这么远；再远的是别的线
FACING_MIN = 0.7          # 端点朝车站中心的夹角余弦，约 45 度以内算正对着；初值
STATION_HALF_M = 5.0      # 地下站台段轨道的半宽：双线轨道 8 m，加站台每侧多 1 m；读自原版预制件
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
    """离地和入地的路、轨道、步道从设施占地上下穿过。设施不分先后都查：先建桥后建学校同样要返工。两边都已建成的不查。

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
        if piece.net in ("road", "track", "path") and max(abs(piece.e1), abs(piece.e2)) >= cp.LEVEL_GAP_M:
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

    path_ends = plan_footpath.dead_ends(pieces)

    def crossing(key: tuple[str, int], box: Any, top: float, low: float, doors: list[tuple[float, float]]) -> tuple[float, float, bool] | None:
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
            if half[key] - cp._segment_gap(box, a, b) <= cp.ROAD_PRESS_TOLERANCE_M or any(
                    min(dist(a, end), dist(b, end)) < cp.SNAP_M for end in doors):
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
            if (not fresh and no is None or piece and piece.base in hung.get(key, ()) or serves(net, used, prefab)):
                continue
            doors = plan_footpath.station_doors(path_ends, prefab, box) if net == "path" else []
            gaps = crossing(line, box, *(size or (0.0, 0.0)), doors)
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
        pier = "；桥墩也可能落在占地里，看有没有 PIER_ON_FACILITY" if above else ""
        if level == "hit":
            cp._judge(report, phase, no)("ROAD_HITS_FACILITY", f"{source} {way}，高度撞上：{text}{pier}。改线、挪设施，或把路"
                                         f"{'抬高' if above else '压低'}到净距 {FACILITY_CLEAR_M:g} m 以上（初值，待市长确认）",
                                         ids, no, count=len(rows), **extra)
        else:
            report.warn("FACILITY_CLEARANCE_LOW", f"{source} {way}，净距不足 {FACILITY_CLEAR_M:g} m（初值，待市长确认）：{text}{rough}{pier}。"
                        "先建一头、预演不过另一头就要返工，最好平面上错开", ids, no, count=len(rows), **extra)
    for no, pairs in sorted(spans.items()):
        report.warn("ROAD_OVER_FACILITY", f"第 {no} 期有 {len(pairs)} 处高架从设施占地上方过，高度够，但桥墩可能落在占地里（推算会落进去的另报 PIER_ON_FACILITY）："
                    + "、".join(f"{a} 过 {b}" for a, b in pairs[:5]) + "。预演确认，不行就错开",
                    [i for pair in pairs for i in pair if i in planned or i in facilities], no, count=len(pairs))
    if unknown:
        report.warn("FACILITY_HEIGHT_UNKNOWN", "读不到这些设施的高度，高架或隧道从占地里穿过够不够高没有核："
                    + "、".join(f"{name}（{'、'.join(sorted(who)[:3])}）" for name, who in sorted(unknown.items()))
                    + "。把它们的 /prefabs/info 响应补进 prefabs", sorted({i for who in unknown.values() for i in who if i in planned}),
                    field="prefabs[].geometry")


# ------------------------------------------------------------------ 车辆段接轨口

def check_reworks(plan: dict[str, Any], pieces: list[Any], existing: list[dict[str, Any]], tracks: list[dict[str, Any]] | None,
                  terrain: dict[str, Any] | None, built: dict[int, set[int]], reworked: Any, phase: int | None, report: Any) -> None:
    """现状路换宽以后，路面会不会压到上下错开的别的路或轨道，每对只提醒一次，以预演为准（市长 2026-12-31 同意加，不拦施工）。

    和被改的路段共用节点的、接在它身上或与它同层相交的新路不算：那是路口，本来就连在一起。没有变宽的不查。
    """
    import city_plan as cp

    works = [w for w in plan.get("roadworks") or [] if w["action"] == "replace" and w.get("net", "road") == "road"
             and w["id"] not in reworked and not (phase is not None and w["phase"] < phase)]
    if not works:
        return

    def half(prefab: Any) -> float:
        try:
            return cp._prefab_number(plan, prefab, "network", "width") / 2
        except cp.DataMissing:
            return CELL_M  # 现有道路的宽度不在方案里，按 16 m 宽估算

    def wider(old: str, new: str) -> bool:
        """换完会不会变宽。方案里没有旧路的宽度时按车道数或道路等级比，都比不出就当会变宽。"""
        try:
            return cp._prefab_number(plan, new, "network", "width") > cp._prefab_number(plan, old, "network", "width")
        except cp.DataMissing:
            lanes = [re.search(r"- (\d+) lanes?$", name, re.I) for name in (old, new)]
            sizes = [int(m[1]) for m in lanes if m] if all(lanes) else [cp.CLASS_ORDER[cp._road_rank(name)] for name in (new, old)]  # 数越小等级越高
            return sizes[1] > sizes[0]

    current = {"road": existing, "rail": tracks or []}
    lines = cp._Nearby()
    for what, items in current.items():
        for k, road in enumerate(items):
            lines.add((what, k), cp._road_points(road))
    for i, piece in enumerate(pieces):
        if piece.net in ("road", "track") and i not in built:
            lines.add(("piece", i), piece.points)
    widest = max([half(r.get("prefab")) for items in current.values() for r in items]
                 + [half(p.prefab) for p in pieces if p.net in ("road", "track")], default=0.0)
    for work in works:
        found: dict[str, tuple[float, float, tuple[float, float], bool]] = {}  # 另一条路 → 高差、至少要多少、位置、是不是现有的
        wide = half(work["prefab"])
        for seg in work["segments"]:
            if not wider(str(seg["prefab"]), work["prefab"]):
                continue
            hit = [road for rows in cp.roadwork_state(cp.roadwork_expect(work, seg), existing)[1:] for road, _ in rows]
            mine = {id(road) for road in hit}
            for road in hit:
                points, ends = cp._road_points(road), {road["startNode"], road["endNode"]}
                steps = max(1, math.ceil(cp.polyline_length(points) / 4.0))
                for n in range(steps + 1):
                    p = cp._along(points, n / steps)
                    height = cp._road_height(road, n / steps)
                    if height is None:
                        continue
                    for (what, k), apart, at in lines.within(p, wide + widest):
                        if what == "piece":
                            other, name = pieces[k], pieces[k].source
                            theirs = None if terrain is None else cp._deck(terrain, other, at, cp._along(other.points, at))
                            touching = min(cp._nearest(line, end)[0] for line, ends_of in ((points, other.points), (other.points, points))
                                           for end in (ends_of[0], ends_of[-1])) < cp.SNAP_M or (
                                theirs is not None and abs(height - theirs) < cp.LEVEL_GAP_M)
                        else:
                            other = current[what][k]
                            name, theirs = cp._road_name(other), cp._road_height(other, at)
                            touching = id(other) in mine or bool(ends & {other["startNode"], other["endNode"]})
                        prefab = other.prefab if what == "piece" else other.get("prefab")
                        if touching or theirs is None or apart >= wide + half(prefab):
                            continue
                        kind = cp._net_kind(plan, "road" if what == "road" or what == "piece" and other.net == "road" else "track", str(prefab))
                        # 高架还是地面读不出来：上面那条一律按桥面算，偏严。
                        upper, lower = (("road", work["prefab"]), kind) if height > theirs else ((kind, str(prefab)), "road")
                        need, gap = cp._clearance((lower, 0.0, ""), (upper[0], cp.LEVEL_GAP_M, upper[1])), abs(height - theirs)
                        if gap < need and (name not in found or gap < found[name][0]):
                            found[name] = gap, need, p, what != "piece"
        for name, (gap, need, p, old) in found.items():
            why = (f"会压到旁边的 {name}，两条路几乎同高（差约 {gap:.1f} m）" if gap < cp.LEVEL_GAP_M else
                   f"和 {name} 上下只差约 {gap:.1f} m，错开至少要 {need:.1f} m")
            report.warn("REWORK_CLEARANCE", f"只提醒：{work['id']} 换成 {work['prefab']} 后{why}；可能换不成，以预演为准，不行就去掉挨着的那一段",
                        [work["id"]] if old else [work["id"], name], work["phase"], gap_m=r1(gap), at=[r1(p[0]), r1(p[1])],
                        **({"existing": [name]} if old else {}))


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


# ------------------------------------------------------------------ 地铁站与地缆

def station_tracks(snapshot: dict[str, Any], tracks: list[dict[str, Any]] | None,
                   terrain: dict[str, Any] | None) -> dict[str, tuple[tuple[float, float], tuple[float, float], float, str]]:
    """车站预制件（小写）→ 它自带的那段轨道：两端相对中心、未旋转的坐标，离地高度，轨道预制件。从快照里已建的同款学，离地高度取中位。"""
    import city_plan as cp
    own = [(t, cp._road_points(t)) for t in tracks or [] if t.get("partOfBuilding")]
    found: dict[str, list[Any]] = defaultdict(list)
    for item in plan_completeness._buildings(snapshot) if own and terrain is not None else ():
        name, lot = str(item.get("prefab")), item.get("lotMeters") or {}
        if not re.search(plan_completeness.RAIL_DEPOT["metro"][1], name, re.I) or not lot.get("width"):
            continue
        at = item["position"]["x"], item["position"]["z"]
        box, ground = cp._box(at, float(item.get("facingDegrees") or 0), lot["width"], lot["depth"]), cp._surface(terrain, at, 0.0)
        for track, line in own:
            middle = cp._along(line, 0.5)
            if cp._point_gap(box, middle) == 0 and None not in (ground, y := cp._road_height(track, 0.5)):
                found[name.casefold()].append((y - ground, _local(box, line[0]), _local(box, line[-1]), str(track["prefab"])))
    return {name: (a, b, depth, prefab) for name, rows in found.items() for depth, a, b, prefab in [sorted(rows)[len(rows) // 2]]}


def check_station_cables(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], snapshot: dict[str, Any],
                         tracks: list[dict[str, Any]] | None, cables: list[dict[str, Any]], terrain: dict[str, Any] | None,
                         standing: dict[str, Any], phase: int | None, report: Any, raised: dict[str, Any] | None = None) -> None:
    """还没建的地铁站与地缆：自带的站台轨道按净空查；占地压在地缆上的只提醒；碰到方案里没有的现有地缆，提醒没有核。

    游戏把没写标高的建筑只当地面物体，不碰隧道状态的地缆，出入口下到站厅的楼梯是隐形路，也不算；其他设施压在地缆上因此不报
    [实测: 单城 30 多座设施压在埋深 10 m 以上的地缆上都建成了，其中没有地铁站]。
    """
    import city_plan as cp
    lines = [p for p in pieces if p.net == "power" and p.prefab.casefold().endswith("high-voltage ground cable")]
    stations = [f for f in plan.get("facilities", []) if f["id"] in sites and f["id"] not in standing and f["place"] not in ("stop", "interchange")
                and re.search(plan_completeness.RAIL_DEPOT["metro"][1], str(f.get("prefab")), re.I)]
    if not stations or terrain is None:
        return
    shapes = station_tracks(snapshot, tracks, terrain)
    known = {k for found in cp._built(pieces, "power", cables, None).values() for k in found}
    strange = [cp._road_points(e) for k, e in enumerate(cables) if k not in known and str(e.get("prefab")).casefold().startswith("high")]
    unread: dict[int, list[str]] = defaultdict(list)
    for f in stations:
        box, own = cp._lot_box(f, sites[f["id"]]), shapes.get(f["prefab"].casefold())
        ground = cp._surface(terrain, box[0], 0.0)
        platform = own and [_world(box, own[0]), _world(box, own[1])]
        if any(cp._point_gap(box, p) < cp.CELL_M / 2 or platform and cp._nearest(platform, p)[0] < cp.CELL_M / 2 + STATION_HALF_M
               for line in strange for p, _ in cp._samples(line, 2.0)):
            unread[f["phase"]].append(f["id"])
        for wire in lines:
            half, no = cp._half_width(plan, wire.prefab), max(f["phase"], wire.phase)
            if own and ground is not None:
                depth, prefab = own[2:]
                low: tuple[float, float, tuple[float, float], bool] | None = None
                for p, at in cp._samples(wire.points, 2.0):
                    if cp._nearest(platform, p)[0] >= half + STATION_HALF_M or (y := cp._deck(terrain, wire, at, p)) is None:
                        continue
                    above = y - ground - depth
                    pair = ("subway", depth, prefab), ("cable", wire.elevation(at), wire.prefab)
                    need = cp._clearance(*(pair if above > 0 else pair[::-1]))
                    if low is None or abs(above) - need < low[0] - low[1]:
                        top = cp._deck(terrain, loose, at, p) if (loose := (raised or {}).get(wire.op_id)) else y
                        low = abs(above), need, p, top - ground - depth < need - cp.DECK_BLUR_M  # 线头变浅后仍然不够
                if low and low[0] < low[1] + cp.CABLE_SPARE_M:
                    gap, need, p, still = low
                    bad = need - gap > cp.DECK_BLUR_M and still
                    (cp._judge(report, phase, no) if bad else report.warn)(
                        "CLEARANCE_TOO_LOW", f"{f['id']} 自带的站台轨道（离地 {depth:.0f} m，按城里已建的同款推）与地缆 {wire.source} 上下只差 {gap:.1f} m，"
                        f"至少要 {need:.1f} m；" + ("站台不会让，" if bad else "地缆线头接在电力设施或架空线上，实际可能更浅，以现场高程和预演为准。" if gap < need else f"够了，但余量不到 {cp.CABLE_SPARE_M:g} m（初值，待市长确认），以预演为准。") + "挪站，或改地缆埋深", [f["id"], wire.source], no,
                        gap_m=r1(gap), need_m=r1(need), at=[r1(v) for v in p])
                    continue
            over = [(cp._point_gap(box, p), wire.elevation(at)) for p, at in cp._samples(wire.points, 2.0)]
            gap, elev = min(over)
            if gap < half:
                report.warn("STATION_OVER_CABLE", f"{f['id']} 的占地压着地缆 {wire.source}（埋深约 {-elev:.0f} m，中线离占地 {gap:.1f} m）。按游戏程序，站房只算地面建筑，"
                            "不碰地下的地缆，但地铁站还没有实机样本。预演原位能过就不用挪", [f["id"], wire.source], no, gap_m=r1(gap), depth_m=r1(-elev))
    for no, names in sorted(unread.items()):
        report.warn("CABLE_DEPTH_UNKNOWN", f"第 {no} 期的地铁站 {'、'.join(names[:6])} 的占地或站台轨道碰到方案里没有的现有地缆，读不到它埋多深，净空没有核。以预演为准",
                    names, no, count=len(names))


# ------------------------------------------------------------------ 轨道两头接的是哪座车站

def rail_sites(plan: dict[str, Any]) -> dict[str, str]:
    """方案里的轨道车站和车辆段（路边站牌不算）→ 轨道制式 tram、subway、train。"""
    names = {"tram": "tram", "metro": "subway", "train": "train"}
    refs = {ref: names[line["type"]] for line in plan.get("transit") or [] if line["type"] in names
            for ref in (*line["stops"], line.get("depot"))}
    rules = {**{names[kind]: rule for kind, (_, rule) in plan_completeness.RAIL_DEPOT.items()}, "tram": plan_completeness.DEPOTS["tram"]}
    found = {}
    for f in plan.get("facilities") or []:
        kind = refs.get(f["id"]) or next((k for k, rule in rules.items() if re.search(rule, str(f.get("prefab")), re.I)), None)
        if kind and f["place"] not in ("stop", "interchange"):
            found[f["id"]] = kind
    return found


def _rail_boxes(plan: dict[str, Any], sites: dict[str, Any]) -> list[tuple[str, str, Any, bool]]:
    """[(车站或车辆段, 制式, 占地, 是不是车辆段)]。"""
    import city_plan as cp
    facilities = {f["id"]: f for f in plan.get("facilities") or []}
    return [(name, kind, cp._lot_box(facilities[name], sites[name]), any(
        re.search(rule, str(facilities[name].get("prefab")), re.I) for key, rule in plan_completeness.DEPOTS.items() if key != "bus"))
        for name, kind in rail_sites(plan).items()]


def _walk_ends(plan: dict[str, Any], tracks: list[Any], sites: dict[str, Any]) -> Iterator[tuple[int, int, float, list[int], bool, str | None]]:
    """逐个端点给出 (轨道段下标, 0 起点 1 终点, 标高, 同类同层在此相接的轨道段, 前面有没有轨道接着走, 接着哪座车站或车辆段)。

    端点在车站占地边或里面就算接着它。车站自带的轨道伸出占地很远，方案的轨道常停在伸出的端头上：前面没有别的轨道接着走、
    正对着 TRACK_REACH_M 以内一座车站的端点，也算接着那座站。
    """
    import city_plan as cp
    kinds = [cp._net_kind(plan, "track", piece.prefab) for piece in tracks]
    stations, lines = _rail_boxes(plan, sites), cp._Nearby()
    for i, piece in enumerate(tracks):
        lines.add(i, piece.points)
    for i, piece in enumerate(tracks):
        for side, end, elev in ((0.0, piece.path[0], piece.e1), (1.0, piece.path[2], piece.e2)):
            x, z = cp._heading(piece.points, side)
            out = (x, z) if side else (-x, -z)  # 从端点继续往外走的方向
            others = [(j, f) for j, _, f in lines.close(end)
                      if j != i and kinds[j] == kinds[i] and abs(tracks[j].elevation(f) - elev) < cp.LEVEL_GAP_M]
            onward = False
            for j, f in others:
                (u, v), size = cp._heading(tracks[j].points, f), cp._length(tracks[j].path)
                ahead = u * out[0] + v * out[1]
                onward |= ahead > 0 and (1 - f) * size > cp.SNAP_M or ahead < 0 and f * size > cp.SNAP_M
            near = []
            for name, kind, box, depot in stations:
                if kind != kinds[i] or depot and abs(elev) >= DEPOT_DEPTH_M:  # 更深的是从车辆段底下过
                    continue
                gap, away = cp._point_gap(box, end), dist(box[0], end)
                facing = ((box[0][0] - end[0]) * out[0] + (box[0][1] - end[1]) * out[1]) / away if away else 1.0
                if gap < cp.SNAP_M or not onward and away <= plan_completeness.TRACK_REACH_M and facing >= FACING_MIN:
                    near.append((gap >= cp.SNAP_M, -facing, name))
            yield i, int(side), elev, [j for j, _ in others], onward, min(near)[2] if near else None


def station_ends(plan: dict[str, Any], tracks: list[Any], sites: dict[str, Any]) -> dict[str, dict[int, str]]:
    """轨道段 → {第几端（0 起点，1 终点）: 它该接上的车站或车辆段}，用步骤编号。tracks 要给全部分期的，才看得出前面有没有轨道接着走。

    车站占地里、前面还有轨道接着走的端点不算：可能只是从站下面过，它本来就接着前面那段。
    """
    found: dict[str, dict[int, str]] = defaultdict(dict)
    for i, side, _, _, onward, site in _walk_ends(plan, tracks, sites):
        if site and not onward:
            found[tracks[i].op_id][side] = site
    return dict(found)


def track_ends(plan: dict[str, Any], tracks: list[Any], sites: dict[str, Any]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """（轨道段 → 同类同层、与它首尾相接的轨道段, 轨道段 → 它的端点接着的车站和车辆段），都用步骤编号。

    端点怎么算接着车站见 _walk_ends；到了车站这一串就断开。
    中段从同类车站占地里穿过、站上没有节点的，也算接着它；知道那座站的轨道在哪一层时，只认同一层的。
    """
    import city_plan as cp
    kinds, stations = [cp._net_kind(plan, "track", piece.prefab) for piece in tracks], _rail_boxes(plan, sites)
    joined: dict[str, set[str]] = {piece.op_id: set() for piece in tracks}
    touching: dict[str, set[str]] = {piece.op_id: set() for piece in tracks}
    levels: dict[str, list[float]] = {name: [] for name, *_ in stations}
    for i, _, elev, others, _, site in _walk_ends(plan, tracks, sites):
        if site:
            touching[tracks[i].op_id].add(site)
            levels[site].append(elev)
            continue
        for j in others:
            joined[tracks[i].op_id].add(tracks[j].op_id)
            joined[tracks[j].op_id].add(tracks[i].op_id)
    for i, piece in enumerate(tracks):
        spans = [(min(axis), max(axis)) for axis in zip(*piece.points)]
        for name, kind, box, depot in stations:
            if kind != kinds[i] or name in touching[piece.op_id] or any(
                    not low - box[2] - box[3] <= at <= high + box[2] + box[3] for (low, high), at in zip(spans, box[0])):
                continue
            if cp._box_gap(box, piece.points) > 0:
                continue
            _, at = min((cp._point_gap(box, p), f) for p, f in cp._samples(piece.points, cp.SNAP_M / 2))
            elev = piece.elevation(at)
            if not (depot and abs(elev) >= DEPOT_DEPTH_M) and (
                    not levels[name] or any(abs(elev - level) < cp.LEVEL_GAP_M for level in levels[name])):
                touching[piece.op_id].add(name)
    return joined, touching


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
