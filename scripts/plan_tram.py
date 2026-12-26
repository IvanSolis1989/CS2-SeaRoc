#!/usr/bin/env python3
"""plan_tram.py — 沿道路加的电车轨（upgrades 里的 tram）能不能加、连不连得到站牌和车辆段。由 city_plan.validate 调用。

机制读自原版道路预制件（resources.assets，2026-12）和 Game.dll 反编译结果，除注明的以外没有实机验证：
  - tram 是 CompositionFlags.Side.PrimaryTrack，左右各一股，同一侧车道的行车方向就是电车的方向；两侧都加就是双线。
    能不能加看预制件有没有 TramTrack 车道，名单见 TRAM_ROADS、NO_TRAM_ROADS。高架和隧道状态不影响。
    Medium Road 能加，与单城候选桥读回的 inPrefabMask 一致。
  - 单行路的轨都在右侧车道那一半，写 left 只存标志、不长轨。
  - Divided 型和步行街的轨在路中，两侧内侧车道让给轨；其余道路铺在靠边的车道里，和汽车共用。
  - 相邻两段都有轨，节点由 LaneSystem.CreateNodeTrackLanes 自动接通各方向（折得过急的除外），但不接回同一段路：
    电车在断头和路口都不能原地掉头，线路两头要绕圈。
  - 路边电车站牌的 RouteTrackType 是 Tram，挂的那段路要有轨；站台标志由站牌自己带上。车辆段靠门口那段路的轨出入，
    按坐标放的看正面，同 FACILITY_NO_ROAD。
  - WaypointConnectionSystem 给站牌找 10 m 内最近的电车轨，不分在路的哪一侧。只有对面一侧有轨时，窄路可能接到对面那股，
    宽路可能接不上。
  - 换型（Replace）照搬这段路原有的升级标志：原来没有轨的，换成什么路型都不会带出轨。
  - tramSecondary 是 SecondaryTrack，道路预制件没有用到它；桥的 tramStop 是 PrimaryStop，即公交站标志，电车站牌用的是
    SecondaryStop。两种都不收。
快照的 roadTypes 只按路型说有没有轨。同一路型有的有、有的没有时，方案的 upgrades 和已有的电车站牌能认出一部分，其余按“没法核对”提醒。
没有查的：环岛里的接轨、车站建筑自带的轨、现状路上的轨是单侧还是两侧。
"""
from __future__ import annotations

import heapq
import math
import re
from collections import defaultdict
from typing import Any, Iterable

import city_facts

NAME = "tram"
# 带 TramTrack 车道的原版道路。
TRAM_ROADS = re.compile(
    r"(small|medium|large|xl) road\b|pedestrian street\b|(double|oneway) public transport lane$|quay(medium|large)0[1-3]$"
    r"|cable-stayed bridge - xl road|extradosed bridge - large road|truss arch bridge - small road|tied arch bridge\b"
    r"|wooden covered bridge\b|grand bridge$|(extradosed|suspension)bridge0[34]$|extradosedbridge02\b|suspensionbridge01$"
    r"|trussarchbridge02$", re.I)
# 没有的：高速、巷道、砂石路、港区路和部分桥。
NO_TRAM_ROADS = re.compile(
    r"(highway|alley|gravel road|golden gate|service vehicle road)\b|(suspension|truss arch) bridge - highway\b"
    r"|harbor(gate|quay|road)|(draw|lift)bridge\d|extradosedbridge01$|suspensionbridge02\b", re.I)
# 只有一股轨的路：单行路，以及只在右半边有轨道车道的几种。
ONE_TRACK = re.compile(r"oneway|pedestrian street small$|(extradosed|suspension)bridge04$", re.I)
ON_ROAD_M = 3.0  # 站牌、车辆段的挂点离路中线这么近，算在这段路上；同 city_plan.BUILT_OFFSET_M

Node = Any


def supports(prefab: Any) -> bool | None:
    """这种路能不能加电车轨；名单里没有的（模组、以后的新路型）返回 None。"""
    return True if TRAM_ROADS.match(str(prefab)) else False if NO_TRAM_ROADS.match(str(prefab)) else None


def check_upgrades(plan: dict[str, Any], pieces: list[Any], phase: int | None, report: Any) -> None:
    """加轨的路型和侧别。"""
    import city_plan as cp  # 放在这里：city_plan 也要用本模块
    unread: dict[int, tuple[list[str], set[str]]] = {}
    for item in _items(plan):
        name, no = item["id"], item["phase"]
        prefabs = {p.prefab for p in pieces if p.source in (item.get("links") or [])}
        prefabs |= {cp.upgrade_prefabs(plan, seg, no)[-1] for seg in item.get("segments") or []}
        bad = cp._judge(report, phase, no)
        if refused := sorted(p for p in prefabs if supports(p) is False):
            bad("UPGRADE_NOT_SUPPORTED", f"{name}：{'、'.join(refused)} 没有电车轨车道，加不了轨；换路型或改走别的路", [name], no,
                prefabs=refused)
        single = sorted(p for p in prefabs if ONE_TRACK.search(p))
        if single and item.get("side", "both") != "both":
            bad("BAD_FIELD", f"{name}：{'、'.join(single)} 只有一股轨，side 写 both 或不写", [name], no)
        if odd := sorted(p for p in prefabs if supports(p) is None):
            ids, names = unread.setdefault(no, ([], set()))
            ids.append(name)
            names.update(odd)
    for no, (ids, names) in unread.items():
        report.warn("UPGRADE_SUPPORT_UNKNOWN", f"{'、'.join(sorted(names))} 不在已知路型里，能不能加电车轨没法核对；"
                    "施工预演说做不出效果时会停下", ids, no)


def check_lines(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], roads: dict[str, Any], snapshot: dict[str, Any],
                existing: list[dict[str, Any]], tracks: list[dict[str, Any]] | None, graph: tuple[Any, ...], phase: int | None,
                report: Any) -> None:
    """电车站牌脚下、线路沿途和车辆段门口有没有轨。

    snapshot 是改建前的快照，existing、tracks、graph（city_plan._merged_graph 的结果）是改建后的；tracks 是 None 时不知道现有的独立轨道，
    只有直接挂在路上的站牌、车辆段才报缺轨。
    """
    import city_plan as cp
    facilities = {f["id"]: f for f in plan.get("facilities") or []}
    lines = [line for line in plan.get("transit") or [] if line["type"] == NAME and line.get("existing") is None]
    stops = [f for f in facilities.values() if f["place"] == "stop" and f["service"] == NAME]
    if not lines and not stops:
        return
    net = _Rails(plan, pieces, sites, roads, snapshot, existing, tracks, graph, phase)
    unread: dict[int, tuple[dict[str, None], set[str]]] = {}
    blind: set[int] = set()  # 因为没有现有轨道数据才没法核对的分期

    def unknown(no: int, ids: Iterable[str], what: Iterable[str]) -> None:
        who, spots = unread.setdefault(no, ({}, set()))
        who.update(dict.fromkeys(ids))
        spots.update(what)

    def host_ok(f: dict[str, Any], no: int, ids: list[str], what: str) -> bool:
        spots = net.hosts(f, no)
        states = [net.state(e, no) for e in spots]
        if True in states:
            return True
        if not spots or None in states:
            unknown(no, ids, [net.label(e) for e in spots] or [f"{f['id']} 旁边"])
            return bool(spots)
        if tracks is None and not f.get("link"):  # 旁边可能有没读到的独立轨
            blind.add(no)
            unknown(no, ids, [net.label(spots[0])])
            return False
        cp._judge(report, phase, no)(
            "TRAM_TRACK_MISSING", f"{what} {f['id']} 挂的路没有电车轨：{net.label(spots[0])}；先给它加轨（upgrades 写 tram，不晚于第 {no} 期）",
            ids, no)
        return False

    across: dict[int, list[str]] = defaultdict(list)
    for f in stops:
        if host_ok(f, f["phase"], [f["id"]], "电车站牌") and net.far_side(f):
            across[f["phase"]].append(f["id"])
    for no, ids in across.items():
        report.warn("TRAM_STOP_FAR_SIDE", f"{'、'.join(ids)} 站在没有轨的一侧，接不接得上没法核对：游戏给站牌找 10 m 内最近的轨，窄路可能接到对面那股、"
                    "行车方向反过来，宽路可能接不上（未实机验证）。站牌换到有轨的一侧，或两侧都加轨", ids, no)
    for line in lines:
        name, no = line["id"], line["phase"]
        refs = [ref for ref in line["stops"] if ref in facilities]
        fine = all([host_ok(f, no, [name, f["id"]], "电车站") for ref in dict.fromkeys(refs) if (f := facilities[ref])["place"] != "stop"])
        fine &= all(any(net.state(e, no) is not False for e in net.hosts(facilities[ref], no)) for ref in refs)
        depot = facilities.get(line.get("depot"))
        if depot:
            fine &= host_ok(depot, no, [name, depot["id"]], "电车车辆段")
        if not fine or len(refs) < 2:
            continue  # 站牌、车辆段自己缺轨的上面已经报了
        legs = list(dict.fromkeys(tuple(sorted(pair)) for pair in zip(refs, refs[1:] + refs[:1]) if pair[0] != pair[1]))
        sure = True
        for a, b in [*legs, *([(depot["id"], refs[0])] if depot else [])]:
            way = net.way(net.hosts(facilities[a], no), net.hosts(facilities[b], no), no)
            gaps = [e for e in way or [] if net.state(e, no) is False]
            if (way is None or gaps) and tracks is None:
                sure = False
                blind.add(no)
                unknown(no, [name, a, b], map(net.label, gaps) if gaps else [f"{a} 到 {b} 之间"])
            elif way is None or gaps:
                sure = False
                what = f"{name} 的车辆段 {a} 接不到站点 {b}" if depot and a == depot["id"] else f"{name} 从 {a} 到 {b} 的电车轨不连续"
                cp._judge(report, phase, no)(
                    "TRAM_TRACK_MISSING", what + (f"，缺轨的是 {net.labels(gaps)}" if gaps else "，两头之间没有连通的路"), [name, a, b], no,
                    gaps=[net.label(e) for e in gaps])
            elif holes := [e for e in way if net.state(e, no) is None]:
                sure = False
                unknown(no, [name], map(net.label, holes))
        if sure and (stuck := net.stuck([facilities[ref] for ref in refs], no)):
            report.warn("TRAM_NO_TURNBACK", f"{name} 按轨道方向从 {stuck[0]} 开不到 {stuck[1]}：电车在断头和路口都不能原地掉头，"
                        "两头要用轨绕一个街坊（未实机验证）", [name, *stuck], no)
    for no, (ids, spots) in unread.items():
        report.warn("TRAM_TRACK_UNKNOWN", f"这几处有没有电车轨没法核对：{'、'.join(sorted(spots)[:6])}"
                    + (f" 等 {len(spots)} 处" if len(spots) > 6 else "")
                    + ("。快照没有 rail_graph，不知道现有的独立电车轨接没接上，先重新采集" if no in blind else "")
                    + "。请 snapshot-analyst 用 /city/road-upgrades 读 lanes.hasTram，或到游戏里看", list(ids), no)


def _items(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [u for u in plan.get("upgrades") or [] if NAME in u["upgrades"] and not u.get("remove")]


class _Rails:
    """合并路网里哪几段有轨。路段下标指向 self.edges，(路段, 方向) 的 1 是起点到终点、-1 相反。"""

    def __init__(self, plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], roads: dict[str, Any], snapshot: dict[str, Any],
                 existing: list[dict[str, Any]], tracks: list[dict[str, Any]] | None, graph: tuple[Any, ...], phase: int | None) -> None:
        import city_plan as cp
        self.cp, self.plan, self.pieces, self.existing, self.sites, self.roads = cp, plan, pieces, existing, sites, roads
        merged, new, split, _ = graph
        index = {f"road:{cp._road_name(road)}": k for k, road in enumerate(existing)}
        self.edges: list[tuple[Any, Any, Any, list[Any], str, float]] = []  # (归属, 起点, 终点, 折线, 预制件, 长度)
        self.lines = cp._Nearby()
        self.at: dict[Node, list[int]] = defaultdict(list)
        shapes: dict[Any, tuple[list[Any], str]] = {}
        for road in merged:
            edge = f"road:{cp._road_name(road)}"
            owner = ("piece", new[edge]) if edge in new else ("road", index[split[edge][0] if edge in split else edge])
            shapes[owner] = (pieces[owner[1]].points if owner[0] == "piece" else cp._road_points(existing[owner[1]]), road["prefab"])
            self._add(owner, road["startNode"], road["endNode"], cp._road_points(road), road["prefab"])
        before = {cp._road_name(road): road.get("prefab") for road in cp._existing_roads(snapshot) or []}
        self.swapped = {k: old for k, road in enumerate(existing)  # 要换型的现状路 → 原来的路型
                        if (old := before.get(cp._road_name(road), road.get("prefab"))) != road.get("prefab")}
        self.base, self.laid = self._facts(snapshot, existing), defaultdict(list)
        self._plan_rails(plan, pieces, existing, shapes, phase)
        self.loose = self._own_tracks(plan, pieces, tracks or [])

    def _add(self, owner: Any, a: Node, b: Node, points: list[Any], prefab: str) -> None:
        i = len(self.edges)
        self.edges.append((owner, a, b, points, prefab, self.cp.polyline_length(points)))
        self.lines.add(i, points)
        for node in {a, b}:
            self.at[node].append(i)

    def _facts(self, snapshot: dict[str, Any], existing: list[dict[str, Any]]) -> dict[int, bool | None]:
        """现状路有没有轨：先看路型，同一路型不一致的再看上面有没有电车站牌。

        方案要换型的按原来的路型认；原来有轨的，换完还在不在没有实机证据，算没法核对。
        """
        rows = {}
        for row in city_facts.sections(snapshot).get("roadTypes", {}).get("types") or []:
            seen = {r.get("hasTramTrack") for r in (row, *(row.get("laneLayouts") or []))}
            rows[str(row.get("prefab")).casefold()] = seen.pop() if len(seen) == 1 else None
        held = {self.cp._road_name(s) for s in (snapshot.get("transit_stops") or {}).get("stops") or []
                if s.get("type") == NAME and s.get("road")}
        found: dict[int, bool | None] = {}
        for k, road in enumerate(existing):
            old = self.swapped.get(k, road.get("prefab"))
            found[k] = (True if self.cp._road_name(road) in held else
                        False if supports(old) is False else rows.get(str(old).casefold()))
            if k in self.swapped:
                found[k] = False if supports(road.get("prefab")) is False or found[k] is False else None
        return found

    def _plan_rails(self, plan: dict[str, Any], pieces: list[Any], existing: list[dict[str, Any]], shapes: dict[Any, Any],
                    phase: int | None) -> None:
        """方案加的轨 → self.laid[归属] = [(分期, 方向)]。更早分期该加上、快照却说这种路全城都没有轨的，不算。"""
        cp = self.cp
        for item in _items(plan):
            no, side = item["phase"], item.get("side", "both")
            mine = [p for p in pieces if p.source in (item.get("links") or [])]
            # 建成的新路两端可能被吸到节点上，按吸附距离认，同执行器。
            spans = [(p.points, {n.casefold() for n in p.prefabs}, None, max(cp.BUILT_OFFSET_M, min(cp.SNAP_M, cp.polyline_length(p.points) / 4)))
                     for p in mine]
            spans += [(cp._polyline(cp._segment_path(seg)), {n.casefold() for n in cp.upgrade_prefabs(plan, seg, None)}, seg.get("y"),
                       cp.BUILT_OFFSET_M) for seg in item.get("segments") or []]
            for owner, (points, prefab) in shapes.items():
                if owner[0] == "piece":
                    sign = 1 if pieces[owner[1]] in mine else 0
                else:
                    sign = next((s for line, names, y, ends in spans if str(prefab).casefold() in names
                                 and (s := cp.road_along(line, points, cp.level_with(y, existing[owner[1]]), ends))), 0)
                    if phase is not None and no < phase and self.base[owner[1]] is False:
                        sign = 0
                if sign:
                    self.laid[owner].append((no, {1} if ONE_TRACK.search(str(prefab)) else
                                             {1, -1} if side == "both" else {sign if side == "right" else -sign}))

    def _own_tracks(self, plan: dict[str, Any], pieces: list[Any], tracks: list[dict[str, Any]]) -> bool:
        """独立电车轨并进来，端点接到最近的路口或另一条轨上。有它们时只看连不连得上，不看方向。"""
        cp = self.cp
        own = [(p.points, p.prefab, p.phase) for p in pieces if p.net == "track" and cp._net_kind(plan, "track", p.prefab) == NAME]
        own += [(cp._road_points(t), str(t.get("prefab")), 0) for t in tracks if cp._net_kind({}, "track", str(t.get("prefab"))) == NAME]
        spots = {node: self.edges[i][3][0 if self.edges[i][1] == node else -1] for node, near in self.at.items() for i in near}
        for n, (points, prefab, no) in enumerate(own):
            ends = []
            for side, end in enumerate((points[0], points[-1])):
                near = min(((cp.dist(end, p), str(node), node) for node, p in spots.items()), default=(math.inf, "", None))
                met = [i for i, gap, _ in self.lines.close(end) if gap < cp.SNAP_M]
                ends.append(near[2] if near[0] < cp.SNAP_M else self.edges[met[0]][1] if met else ("track", n, side))
                spots.setdefault(ends[-1], end)
            self.laid["track", n].append((no, {1, -1}))
            self._add(("track", n), *ends, points, prefab)
        return bool(own)

    def state(self, i: int, no: int) -> bool | None:
        """第 no 期建完时这段有没有轨；None 是没法核对。"""
        owner = self.edges[i][0]
        return any(at <= no for at, _ in self.laid[owner]) or (self.base[owner[1]] if owner[0] == "road" else False)

    def _ways(self, i: int, no: int) -> set[int]:
        owner, *_, prefab, _ = self.edges[i]
        found = set().union(*(ways for at, ways in self.laid[owner] if at <= no))
        return found or ({1} if ONE_TRACK.search(str(prefab)) else {1, -1})

    def label(self, i: int) -> str:
        owner, _, _, points, prefab, _ = self.edges[i]
        a, b = ([round(v) for v in p] for p in (points[0], points[-1]))
        return f"{prefab} {a}→{b}" + (f"（由 {self.swapped[owner[1]]} 换型）" if owner[0] == "road" and owner[1] in self.swapped else "")

    def labels(self, found: list[int]) -> str:
        return "、".join(map(self.label, found[:4])) + (f" 等 {len(found)} 段" if len(found) > 4 else "")

    def hosts(self, f: dict[str, Any], no: int) -> list[int]:
        """站牌、车站或车辆段挨着的路段。挂在路上的取那一段；按坐标放的，车辆段看正面，车站取占地旁边有轨的，没有就取最近的。"""
        cp, site = self.cp, self.sites.get(f["id"])
        if f.get("link"):
            path = self.roads[f["link"]][2]
            p, heading = cp._frame(path, float(f["t"]))
            near = sorted((gap, i) for i, gap, at in self.lines.close(p)
                          if gap < ON_ROAD_M and abs(sum(u * v for u, v in zip(heading, cp._heading(self.edges[i][3], at)))) > cp.PARALLEL_COS)
            return [i for _, i in near[:1]]
        if site is None:
            return []
        if f["service"] == "tramdepot" and f["place"] == "free":
            return self._door(site.front, no)
        box = cp._lot_box(f, site)
        near = sorted((gap, i) for i, _, _ in self.lines.within(site.at, math.hypot(*site.size) / 2 + 3 * cp.CELL_M)
                      if (gap := cp._box_gap(box, self.edges[i][3])) <= cp._half_width(self.plan, self.edges[i][4]) + cp.SNAP_M)
        return [i for _, i in near if self.state(i, no)] or [i for _, i in near[:1]]

    def _door(self, front: Any, no: int) -> list[int]:
        """正面中点接得上的路里最近的一条，口径同 FACILITY_NO_ROAD；门口另有独立电车轨的也算。"""
        cp, found = self.cp, []
        for i, gap, _ in self.lines.within(front, cp.ROAD_ACCESS_M + 4 * cp.CELL_M):
            (kind, k), *_, prefab, _ = self.edges[i]
            if kind == "piece" and (self.pieces[k].phase > no or max(abs(self.pieces[k].e1), abs(self.pieces[k].e2)) >= cp.LEVEL_GAP_M):
                continue
            if kind != "track" and cp._is_expressway(prefab) or kind == "road" and self.existing[k].get("partOfBuilding"):
                continue
            if (gap := gap - cp._half_width(self.plan, prefab)) <= cp.ROAD_ACCESS_M + 0.01:
                found.append((round(gap, 1), not self.state(i, no), i, kind))
        found.sort()
        roads = [i for *_, i, kind in found if kind != "track"][:1]
        near = [i for *_, i, kind in found if kind == "track"] + roads
        return [i for i in near if self.state(i, no)] or roads

    def far_side(self, f: dict[str, Any]) -> bool:
        """站牌那一侧没有轨、只有对面一侧有。只看方案加的轨；现状的轨分不出单侧两侧。"""
        i = self.hosts(f, f["phase"])[0]
        laid = set().union(*(ways for at, ways in self.laid[self.edges[i][0]] if at <= f["phase"]))
        if not laid or not f.get("link"):
            return False
        p, heading = self.cp._frame(self.roads[f["link"]][2], float(f["t"]))
        along = self.cp._heading(self.edges[i][3], self.cp._nearest(self.edges[i][3], p)[1])
        return (1 if sum(u * v for u, v in zip(heading, along)) > 0 else -1) * (1 if f["side"] == "right" else -1) not in laid

    def way(self, starts: list[int], goals: list[int], no: int) -> list[int] | None:
        """两头之间缺轨最少的走法，不分方向；连路都不通返回 None。"""
        if set(starts) & set(goals):
            return []
        aim = {node for i in goals for node in self.edges[i][1:3]}
        queue = [((0.0, 0.0, 0.0), n, node, ()) for n, node in enumerate(sorted({v for i in starts for v in self.edges[i][1:3]}, key=str))]
        done, serial = set(), len(queue)
        while queue:
            cost, _, node, came = heapq.heappop(queue)
            if node in aim:
                path: list[int] = []
                while came:
                    i, came = came
                    path.append(i)
                return [i for i in reversed(path) if i not in starts and i not in goals]
            if node in done:
                continue
            done.add(node)
            for i in self.at[node]:
                _, a, b, _, _, size = self.edges[i]
                after = b if a == node else a
                if after not in done:
                    has = self.state(i, no)
                    extra = (0.0 if has is not False else size, size if has is None else 0.0, size)
                    heapq.heappush(queue, (tuple(x + y for x, y in zip(cost, extra)), serial, after, (i, came)))
                    serial += 1
        return None

    def stuck(self, stops: list[dict[str, Any]], no: int) -> tuple[str, str] | None:
        """按轨道方向、不掉头依次开过各站再回到第一站；开不过去时返回卡在哪两站之间。"""
        if self.loose or any(f["place"] != "stop" for f in stops):
            return None
        spots = []
        for f in stops:
            i = self.hosts(f, no)[0]
            spots.append((i, self.cp._nearest(self.edges[i][3], self.cp._frame(self.roads[f["link"]][2], float(f["t"]))[0])[1]))
        worst = 0
        for first in self._ways(spots[0][0], no):
            here = {first}
            for n in range(1, len(spots) + 1):
                (i, at), (j, to) = spots[n - 1], spots[n % len(spots)]
                here = {d for d in self._ways(j, no) if any(
                    i == j and d == e and (to - at) * d > 0 or (j, d) in self._reached(i, e, no) for e in here)}
                if n == len(spots) and first in here:
                    return None
                if not here or n == len(spots):
                    worst = max(worst, n)
                    break
        return stops[worst - 1]["id"], stops[worst % len(stops)]["id"]

    def _reached(self, start: int, heading: int, no: int) -> set[tuple[int, int]]:
        """从这段路按这个方向开出去，能开到哪些 (路段, 方向)。"""
        seen: set[tuple[int, int]] = set()
        todo = [(start, heading)]
        while todo:
            i, d = todo.pop()
            node = self.edges[i][2 if d > 0 else 1]
            for j in self.at[node]:
                if j != i and self.state(j, no):
                    for way in self._ways(j, no):
                        if self.edges[j][1 if way > 0 else 2] == node and (j, way) not in seen:
                            seen.add((j, way))
                            todo.append((j, way))
        return seen
