#!/usr/bin/env python3
"""check_table.py — 按清单放地时自动填体检核对表（zone_release.py 调用，没有命令行）。口径见 docs/manual/05-zoning-and-housing.md §3.6。

A 组：由常规体检按当前游戏和桥版本的对表记录判断。仍属盲区的指标，有对应严重项就填异常，其余按人工核对结果填。
B 组：变电站告警和已划用地对账失败可由程序据实填异常。仍属盲区的指标（含维护费）须人工确认。
C 组：骨架是否贯通、逐线客流、货运走哪条路、资源边界。程序不下结论，只读主控写在 plans/<方案>-verdicts.json 里的结论；
      条件没变时沿用上次人看过的正常结论。口径由市长 2026-12-26 答复「可以」。
其余盲区（含交通和地表取水口）只认当前快照的人工结论。有新快照就重核，即使 revision 没变。
读不到、过期、越线的一律不放行。程序填的行 proxy=true，checked_by 写明是程序。

verdicts.json：{"save_id": …, "items": [{"metric", "conclusion": 已确认|异常, "basis", "checked_by", "revision", "proxy"}]}，
每条和核对表的一行同格式，revision 须是本轮快照的。C 组之外每条须填写命令给出的 "snapshot_id"。
资源边界可另写 "batches": [批号…]，表示看过这几批的新地块；不写只算眼下这一批。
每看一次另加一条，不改旧的。程序第一次读到一条时，把它和快照身份、路网、工业分区及水务指纹记进账本（looked.json）；看的时刻按再往前一次读这份文件时算，
时限从那一刻起，只会算早。资源边界那条记的是框号和矩形，不是批号：换了清单，或清单后来加了框，都不算看过。
人工结论在同轮内的有效期最长为 ROUND_H 游戏小时。C 组同轮可包含为重编工单增加的 revision。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple

import audit_city_systems
import city_facts
import plan_executor as pe
import run_audit
from _common import load_json, now_iso

DAY_FRAMES = 262144
RIDERS_DAYS = 5  # 逐线客流人工看一次管几个游戏日（市长 2026-12-26）
ROUND_H = pe.SNAPSHOT_STALE_H  # 每轮都要看的项，看一次最多管几个游戏小时（项目初值，和快照的有效期相同）
PROGRAM = "程序自动填（zone_release）"
FINE, BAD, OPEN = "已确认", "异常", "未核"

RESOURCES = "aquifer_fertile_fishing_zones"
# C 组：指标 → (叫什么, 在哪个面板看)
PEOPLE = {
    "infrastructure_skeleton_flags": ("骨架是否贯通", "电力、道路和轨交信息视图"),
    "transit_daily_riders_capacity": ("逐线客流是否合理", "交通概览面板的线路页"),
    "freight_flow_paths": ("货运走哪条路", "道路信息视图，点选货车看路线"),
    RESOURCES: ("含水层、沃土、渔场边界", "自然资源信息视图和地下水图层"),
}
WATER, TRAFFIC, LAND = "water_intake_sewage_flow", run_audit.TRAFFIC_METRIC, "zoning_landuse_polygons"
SUBSTATION, UPKEEP = "substation_loads_hv_ring_40mw", "maintenance_cost_exact"
EACH_ROUND = {
    WATER: ("地表取水口是否都在排污口上游", "水务信息视图，看水流方向"),
    TRAFFIC: ("路口通畅、排队和车道", "交通信息视图"),
}
MODE_METRIC = "game_economy_mode_unlock_all"
GROUP_A = frozenset(city_facts.METRIC_EVIDENCE) - {MODE_METRIC}
# 严重项的代码 → 归哪个指标。没列到的严重项归不了类，A 组整组不填。
CODES = {
    "UTILITY_ELECTRICITY_CRITICAL": "winter_peak_solar_split", "ELECTRICITY_WINTER_SHORTAGE": "winter_peak_solar_split",
    "SOLAR_CLOUDY_WINTER_SHORTFALL": "winter_peak_solar_split",
    "SUBSTATION_PRESSURE": SUBSTATION, "SUBSTATION_CAPACITY_SHORTAGE": SUBSTATION,
    "UTILITY_WATER_CRITICAL": WATER, "UTILITY_SEWAGE_CRITICAL": WATER, "WATER_CONTAMINATED": WATER, "SEWAGE_BACKUP": WATER,
    "WATER_SERVICE_GAP": WATER, "WATER_PUMP_POLLUTED": WATER, "WATER_INTAKE_CONTAMINATION_RISK": WATER,
    "UTILITY_GARBAGE_CRITICAL": "garbage_processing_backlog", "GARBAGE_OVERFLOW_SECONDARY_POLLUTION": "garbage_processing_backlog",
    "EDUCATION_SEAT_SHORTAGE": "education_capacity_enrollment", "EDUCATION_CAPACITY_OVERFLOW": "education_capacity_enrollment",
    "SERVICE_COVERAGE_LOW": "service_actual_coverage_capacity",
    "POLLUTION_BUFFER_VIOLATION": "pollution_source_inventory", "NOISE_BUFFER_VIOLATION": "pollution_source_inventory",
    "AQUIFER_OR_RESOURCE_POLLUTION_RISK": "pollution_source_inventory",
    "NONRENEWABLE_DEPLETION_WARNING": "nonrenewable_remaining_depletion",
}


# ------------------------------------------------------------------ 指纹

def _digest(rows: Iterable[Any]) -> str:
    return hashlib.sha256("\n".join(sorted(map(repr, rows))).encode()).hexdigest()


def roads_digest(snapshot: dict[str, Any]) -> str | None:
    """道路和轨道的位置、路型、方向和连接。节点全换号但接法相同，指纹仍相同。"""
    rows = []
    for block in ("road_graph", "rail_graph"):
        graph = snapshot.get(block)
        roads = graph.get("roads") if isinstance(graph, dict) else None
        if (not isinstance(roads, list) or graph.get("truncated") is True
                or graph.get("roadsMatched", len(roads)) != len(roads)):
            return None
        try:
            degree = Counter(road[end] for road in roads for end in ("startNode", "endNode"))
            incident: dict[int, list[tuple]] = defaultdict(list)
            coincident: dict[tuple, set[int]] = defaultdict(set)
            for road in roads:
                nodes = road["startNode"], road["endNode"]
                positions = tuple(tuple(road[end][k] for k in "xyz") for end in ("start", "end"))
                controls = road.get("controls") or ()
                if (not all(type(node) is int and node > 0 for node in nodes) or not road["prefab"]
                        or not all(pe.city_plan._is_num(v) for point in positions for v in point)
                        or not all(map(pe.city_plan._is_num, controls))):
                    return None
                positions = tuple(tuple(round(v, 1) for v in point) for point in positions)
                edge = (block, road["prefab"], *positions, tuple(round(v, 1) for v in controls),
                        *(degree[node] for node in nodes))
                rows.append(edge)
                for side, (node, position) in enumerate(zip(nodes, positions)):
                    incident[node].append((side, edge))
                    coincident[position].add(node)
            # 同一坐标、相同度数的两座节点才可能在旧指纹中互换接法。只为这种情况补入完整分组。
            for nodes in coincident.values():
                counts = Counter(degree[node] for node in nodes)
                rows.extend((block, "coincident_node", tuple(sorted(incident[node], key=repr)))
                            for node in nodes if degree[node] > 1 and counts[degree[node]] > 1)
        except (KeyError, TypeError, ValueError):
            return None
    return _digest(rows)


HUB_LEVEL = re.compile(r"(?<=Hub)\d+_L\d+$")  # 开采区主楼自己升级时换名，如 IndustrialAgricultureHub03_L3 变 …Hub01_L4


GROWN_WORKS = re.compile(r"Extractor[A-Z]")  # 开采区自己长出的附属楼，如 ExtractorOreDriftMine01；桥报 service/other，不是人放的


def facilities_digest(snapshot: dict[str, Any]) -> str | None:
    """手工放的设施：不是自长建筑的都算。开采区主楼会自己升级，不看等级和变体；占位建筑照算，自己长的附属楼不算。"""
    listed = (snapshot.get("buildings") or {}).get("buildings")
    try:
        return _digest((HUB_LEVEL.sub("", b["prefab"]), round(b["position"]["x"], 1), round(b["position"]["z"], 1), round(b.get("facingDegrees") or 0, 1))
                       for b in listed if not pe.city_plan.is_growable(b.get("prefab"), b.get("kind")) and not GROWN_WORKS.match(b["prefab"]))
    except (KeyError, TypeError):
        return None


def industry_digest(cells: dict[str, Any] | None, without: Iterable[list[float]] = ()) -> str | None:
    """工业分区占了哪些格，without 里的矩形不算。cells 是 /city/zoning/cells 的回执。"""
    try:
        names = [str(name or "") for name in cells["zones"]]
        return _digest((x, z, names[zone]) for x, z, zone, _ in cells["cells"] if zone >= 0 and "industrial" in names[zone].casefold()
                       and not any(pe._inside(x, z, rect) for rect in without))
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _water_digest(snapshot: dict[str, Any]) -> str | None:
    points = city_facts.water_surface_points(city_facts.sections(snapshot).get("water"))
    if points is None:
        return None
    pumps, outfalls = points
    rows = []
    for name, point_key, items in (("pumps", "intakePosition", pumps), ("outlets", "outfallPosition", outfalls)):
        for row in items:
            prefab = row.get("prefab")
            if not isinstance(prefab, str) or not prefab:
                return None
            rows.append((name, row.get("source"), prefab, *(float(row[point_key][axis]) for axis in "xyz")))
    return _digest(rows)


def on_resources(snapshot: dict[str, Any], rects: dict[str, list[float]]) -> dict[str, list[str]] | None:
    """这些框压到哪些资源。图或任一框内的格读不全时返回 None。"""
    out: dict[str, list[str]] = {}
    try:
        sheets = (("含水层", snapshot["gridmaps"]["groundWater"], "textureSize"),
                  ("沃土", snapshot["resource_maps"]["fertility"], "resolution"),
                  ("渔场", snapshot["resource_maps"]["fish"], "resolution"))
        for name, sheet, size_key in sheets:
            values, low, size = sheet["values"], sheet["worldMin"], sheet["cellSize"]
            if not isinstance(values, list) or not all(map(pe.city_plan._is_num, (low, size))) or size <= 0:
                return None
            side = math.isqrt(len(values))
            if side * side != len(values) or not side or sheet.get(size_key, side) != side:
                return None
            grid_end = low + side * size
            high = sheet.get("worldMax", grid_end)
            if not pe.city_plan._is_num(high) or not math.isclose(high, grid_end, rel_tol=0.0, abs_tol=1e-3):
                return None

            def span(a: float, b: float) -> range:
                return range(math.floor((a - low) / size), min(side, math.ceil((b - low) / size)))

            hit = []
            for op, (x0, z0, x1, z1) in rects.items():
                if (not all(map(pe.city_plan._is_num, (x0, z0, x1, z1))) or not low <= x0 < x1 <= high
                        or not low <= z0 < z1 <= high):
                    return None
                cells = [values[row * side + col] for row in span(z0, z1) for col in span(x0, x1)]
                if not cells or any(not pe.city_plan._is_num(value) or value < 0 for value in cells):
                    return None
                if any(value > 0 for value in cells):
                    hit.append(op)
            if hit:
                out[name] = hit
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return None
    return out


# ------------------------------------------------------------------ 人看过的结论

def snapshot_id(snapshot: dict[str, Any]) -> str:
    """和采集回执一致的快照内容 SHA-256。同一 revision 的新快照也会有自己的值。"""
    return pe.city_plan._snapshot_sha256(snapshot)


class Now(NamedTuple):
    """眼下的条件，和人看的那一刻比。"""
    save_id: str
    synthetic: bool
    revision: int
    frame: int
    game_time: str
    roads: str | None
    industry: str | None
    water: str | None
    batch: str
    resources: dict[str, list[str]] | None  # 本批的框压到的资源
    since: int | None = None  # 这一轮从哪个 revision 开始；中途只为重编工单加一的，仍是同一轮
    rects: dict[str, list[float]] = {}  # 本批还没放的框
    zones: str = ""  # 清单文件名
    listed: dict[str, dict[str, list[float]]] = {}  # 这张清单各批的框
    industry_after: Callable[[int], str | None] | None = None  # 从某一帧起，本次运行在本批里自己放的工业不算，工业分区是什么样
    snapshot_id: str | None = None  # 原始快照的内容指纹，随 Now 的现场帧更新也不变


def conditions(snapshot: dict[str, Any], cells: dict[str, Any] | None, batch: str, rects: dict[str, list[float]], since: int | None = None, *,
               zones: str = "", listed: dict[str, dict[str, list[float]]] | None = None, own: Iterable[tuple[int, list[float]]] = ()) -> Now:
    """own：本次运行在本批里自己放的工业（发出的帧, 矩形）。"""
    own = list(own)
    return Now(snapshot["save_id"], snapshot["synthetic"], int(snapshot["revision"]), snapshot["state"]["simulation"]["frameIndex"],
               str((snapshot.get("city_overview") or {}).get("gameDateTime")), roads_digest(snapshot), industry_digest(cells),
               _water_digest(snapshot), batch, on_resources(snapshot, rects), since, rects, zones, listed or {},
               (lambda frame: industry_digest(cells, [rect for sent, rect in own if sent >= frame])) if own else None,
               snapshot_id(snapshot))


def _marks(rects: dict[str, list[float]]) -> list[str]:
    """框号加矩形。"""
    return [f"{op}@{','.join(f'{v:g}' for v in rect)}" for op, rect in rects.items()]


def _this_round(item: dict[str, Any], now: Now) -> bool:
    return (now.since or now.revision) <= item["revision"] <= now.revision and 0 <= now.frame - item["frame"] <= ROUND_H * pe.FRAMES_PER_HOUR


def _verdict_error(item: dict[str, Any]) -> str | None:
    wrong = [name for name in ("basis", "checked_by") if not isinstance(item.get(name), str) or not item[name].strip()]
    if type(item.get("proxy")) is not bool:
        wrong.append("proxy")
    if item.get("conclusion") not in (FINE, BAD):
        wrong.append("conclusion")
    if wrong:
        return f"{'、'.join(wrong)} 没写对"
    if item["checked_by"].strip().startswith("程序"):
        return "核对人写的是程序，不算人看过"
    return None


class Verdicts:
    """主控写的结论和账本。账本里的结论只加不改，每条记下人看时的条件；读回旧档后只在作废的那几条上加 void。"""

    def __init__(self, path: Path, ledger: Path, floor: int = 0, readonly: bool = False) -> None:
        self.path, self.ledger, self.floor = path, ledger, floor  # floor：回过档的城市，更早 revision 属于放弃的时间线
        self.readonly = readonly  # 别的进程正在放地时只看不写
        self.errors: list[str] = []
        book = load_json(str(ledger)) if ledger.is_file() else {}
        self.looked: list[dict[str, Any]] = book.get("items", [])
        self.read: dict[str, Any] | None = book.get("read")  # 上次读结论文件时游戏走到哪
        self.asked: dict[str, Any] | None = book.get("asked")  # 上次请人看资源边界时，问的是哪张清单、哪几批的哪些框
        self.given: list[dict[str, Any]] = []
        if path.is_file():
            doc = load_json(str(path))
            if isinstance(doc, dict) and isinstance(doc.get("items"), list):
                self.save_id, self.given = doc.get("save_id"), [i for i in doc["items"] if isinstance(i, dict)]
            else:
                self.errors.append(f"{path.name} 格式不对：须是带 save_id 和 items 的对象")

    def _write(self) -> None:
        if not self.readonly:
            pe._save(self.ledger, {"items": self.looked, "read": self.read, "asked": self.asked})

    def rolled_back(self, city: tuple[str, bool], frame: int, revision: int | None = None) -> None:
        """现场走到 frame。时刻比它还晚的结论是放弃的时间线上看的，永久作废：以后时钟再走过去也不能用。

        给了 revision 时，frame 是那一版快照的时刻，只作废更早几版里看的：同一版里，看面板本来就在采集之后。
        """
        mine = lambda item: (item["save_id"], item["synthetic"]) == city and item["frame"] > frame
        gone = [item for item in self.looked if mine(item) and "void" not in item and (revision is None or int(item["revision"]) < revision)]
        for item in gone:
            item["void"] = (f"现场读到更早的帧 {frame}" if revision is None else f"第 {revision} 版快照的帧 {frame} 比它早") + "，读回过旧档"
        if stray := revision is None and self.read is not None and mine(self.read):
            self.read = None
        if gone or stray:
            self._write()

    def absorb(self, now: Now, live: tuple[int, str] | None = None) -> None:
        """本轮新写的结论记进账本；now 是这一轮快照的条件，也就是人看的时候的条件。live 是现场这时的（帧, 游戏时间）。

        没读过的结论一定是上次读这份文件之后写的，所以看的时刻按上次读的那一刻算，不比快照早，也不晚于现场。
        """
        city = {"save_id": now.save_id, "synthetic": now.synthetic}
        at, read = {"frame": now.frame, "game_time": now.game_time}, self.read
        if live and read and {k: read[k] for k in city} == city and now.frame <= read["frame"] <= live[0]:
            at = {k: read[k] for k in at}
        known, times, before = {item["key"] for item in self.looked}, Counter(), len(self.looked)
        for item in self.given:
            metric = str(item.get("metric") or "").strip()
            text = json.dumps(item, ensure_ascii=False, sort_keys=True)
            times[text] += 1  # 一字不差又加了一条，也是又看了一次
            key = hashlib.sha256((text + (f"#{times[text]}" if times[text] > 1 else "")).encode()).hexdigest()
            if key in known or str(item.get("revision")) != str(now.revision):  # 以前读过的，或不是这一轮写的
                continue
            if metric not in PEOPLE:
                if not item.get("snapshot_id"):
                    self.errors.append(f"{self.path.name} 的 {metric} 缺少 snapshot_id，这条不算")
                    continue
                if item["snapshot_id"] != now.snapshot_id:
                    continue  # 历史结论留在原快照上，不把首次读到的旧结论登记到新快照
            if self.save_id != now.save_id:
                self.errors.append(f"{self.path.name} 的 save_id 不是 {now.save_id}")
                return
            if invalid := _verdict_error(item):
                self.errors.append(f"{self.path.name} 的 {metric}：{invalid}，这条不算")
            elif stale := run_audit._stale_reading(item["basis"], now.game_time):
                self.errors.append(f"{self.path.name} 的 {metric}：{stale}，这条不算")
            else:
                self.looked.append({"conclusion": item["conclusion"], "basis": item["basis"].strip(), "checked_by": item["checked_by"].strip(),
                                    "proxy": item["proxy"], "metric": metric, "key": key, "read_at": now_iso(),
                                    **{k: getattr(now, k) for k in ("save_id", "synthetic", "revision", "roads", "industry", "water", "snapshot_id")}, **at,
                                    **({"frames": self._frames_of(item, now)} if metric == RESOURCES else {})})
                known.add(key)
        if any(item["metric"] == RESOURCES for item in self.looked[before:]):  # 问过的已经答了
            self.asked = None
        if live or len(self.looked) > before:
            self.read = {**city, "frame": live[0], "game_time": live[1]} if live else read
            self._write()

    def times(self, now: Now) -> list[int]:
        """本存档同一个 revision 里人看过的时刻。只看文件时不知道现场走到哪，但不会早于这些。"""
        return [i["frame"] for i in self.looked if (i["save_id"], i["synthetic"], i["revision"]) == (now.save_id, now.synthetic, now.revision) and "void" not in i]

    def _frames_of(self, item: dict[str, Any], now: Now) -> list[str]:
        """这条结论看的是哪些框：程序问过的按问的那张清单认，没问过的按眼下这张清单。"""
        asked = self.asked or {"zones": now.zones, "first": now.batch, "batches": {}}
        numbers = item["batches"] if isinstance(item.get("batches"), list) else [asked["first"]]
        here = {**now.listed, now.batch: {**now.listed.get(now.batch, {}), **now.rects}} if asked["zones"] == now.zones else {}
        return sorted({mark for no in map(str, numbers) for mark in asked["batches"].get(no) or _marks(here.get(no, {}))})

    def ask(self, zones: str, batches: dict[str, dict[str, list[float]]]) -> None:
        """记下正请人看哪张清单、哪几批的哪些框的资源边界。"""
        self.asked = {"zones": zones, "first": next(iter(batches)), "batches": {no: _marks(rects) for no, rects in batches.items()}}
        self._write()

    def answer(self, metric: str, now: Now) -> tuple[dict[str, Any] | None, str]:
        """(能用的那条结论, 为什么能用)；不能用时返回 (None, 为什么要重新看)。只看最近一次，不往前翻。"""
        ours = [item for item in self.looked if item["metric"] == metric and (item["save_id"], item["synthetic"]) == (now.save_id, now.synthetic)]
        if not ours:
            return None, "本存档还没有人看过"
        last = ours[-1]
        if invalid := _verdict_error(last):
            return None, f"最新核对记录无效：{invalid}，要重新看"
        ago = f"上次是 r{last['revision']}、游戏 {last['game_time']} 看的"
        if last["revision"] > now.revision:
            return None, f"{ago}，结论来自比当前更晚的 revision"
        if "void" in last or now.frame < last["frame"] or last["revision"] < self.floor:
            return None, f"{ago}，之后读回了旧档"
        if metric not in PEOPLE and (not now.snapshot_id or last.get("snapshot_id") != now.snapshot_id or last["revision"] != now.revision):
            return None, f"{ago}，这一项只认当前快照，要重新看"
        this_round = _this_round(last, now)
        if last["conclusion"] == BAD:
            return (last, "本轮看过") if this_round else (None, f"{ago}，结论是异常，要重新看")
        same = lambda key: last[key] is not None and last[key] == getattr(now, key)
        if metric == "infrastructure_skeleton_flags":
            return (last, "路网没变") if same("roads") else (None, f"{ago}，之后路网变了，或读不出来")
        if metric == "freight_flow_paths":
            if same("roads") and same("industry"):
                return last, "路网和工业分区都没变"
            if same("roads") and this_round and now.industry_after and last["industry"] and now.industry_after(last["frame"]) == last["industry"]:
                return last, "路网没变，工业分区只多了这次运行在本批里放的，看的时候已经知道要放"
            return None, f"{ago}，之后路网或工业分区变了，或读不出来"
        if metric == "transit_daily_riders_capacity":
            fresh = now.frame - last["frame"] <= RIDERS_DAYS * DAY_FRAMES
            return (last, f"没超过 {RIDERS_DAYS} 个游戏日") if fresh else (None, f"{ago}，已超过 {RIDERS_DAYS} 个游戏日")
        if metric == RESOURCES:
            if now.resources == {}:
                return last, "本批新地块没压到含水层、沃土和渔场"
            hit = now.rects if now.resources is None else {op: now.rects[op] for ops in now.resources.values() for op in ops}
            seen: set[str] = set()  # 这一轮专门看过的框，几条结论合起来算，遇到异常就不再往前
            for item in reversed(ours):
                if _verdict_error(item) is not None or item["conclusion"] == BAD or "void" in item or not _this_round(item, now):
                    break
                seen |= set(item.get("frames", []))
            if hit and set(_marks(hit)) <= seen:
                return last, "压到资源区的这几框本轮专门看过"
            what = "本批的框读不出压没压到资源区" if now.resources is None else "本批新地块压到" + "、".join(
                f"{name} {len(ops)} 框（{'、'.join(ops[:3])}{'…' if len(ops) > 3 else ''}）" for name, ops in now.resources.items())
            return None, f"{ago}，{what}，这几框本轮没有人专门看过"
        if not this_round:
            return None, f"{ago}，这一项每轮都要看，看一次最多管 {ROUND_H:g} 游戏小时"
        if metric == WATER and not same("water"):
            return None, f"{ago}，之后取水口或排污口变了，或读不出来"
        return last, "本轮看过"

    def upkeep(self, save_id: str) -> dict[str, Any] | None:
        """市长说过不考虑维护费的那条，长期有效。"""
        return next((i for i in reversed(self.given) if i.get("metric") == UPKEEP and i.get("conclusion") == FINE
                     and "原话" in str(i.get("basis")) and self.save_id == save_id), None)


def label(metric: str) -> tuple[str, str]:
    return PEOPLE.get(metric) or EACH_ROUND.get(metric) or (metric, "体检结果 observability 里这一项的提示")


# ------------------------------------------------------------------ 填表

def _reading(evidence: dict[str, Any]) -> str:
    def short(value: Any) -> str:
        if isinstance(value, dict):
            return f"{value['rows']} 行" if "rows" in value else f"{value.get('totalMatches', len(value))} 项"
        return f"{value:.1f}" if isinstance(value, float) else str(value)
    return "，".join(f"{path.split('.', 1)[1]} {short(value)}" for path, value in evidence.items())


class Filler:
    """给 run_audit 当 manual_check_file：各项算完后只收到还盲的那些，返回核对表。"""

    def __init__(self, snapshot: dict[str, Any], now: Now, verdicts: Verdicts, mode: str, unmatched: list[str] | None, zoned: int) -> None:
        self.snapshot, self.now, self.verdicts, self.mode = snapshot, now, verdicts, mode
        self.unmatched, self.zoned = unmatched, zoned  # 上次放成的框里现场对不上的；None 是没核成
        self.missing: list[dict[str, str]] = []  # 要人看的
        self.table: dict[str, Any] = {}

    def __call__(self, blind: list[dict[str, Any]]) -> dict[str, Any]:
        stamp = f"桥读数 {self.now.game_time[5:16]}："
        observed = city_facts.observe(self.snapshot)
        issues = audit_city_systems.audit(self.snapshot, mode=self.mode)["issues"]
        severe = [i for i in issues if any(run_audit._item_critical_or_t1(i))]
        rows = []
        for entry in blind:
            metric = str(entry["metric"])
            conclusion, basis, who = self.judge(metric, stamp, observed, severe)
            if conclusion == OPEN and who != PROGRAM:
                name, where = label(metric)
                self.missing.append({"metric": metric, "name": name, "where": where, "why": basis})
            rows.append({"metric": metric, "domain": entry.get("domain"), "conclusion": conclusion, "basis": basis,
                         "checked_by": who or "", "revision": str(self.now.revision), "proxy": self.proxy(metric, who)})
        reminders = Counter(i["code"] for i in issues if i.get("severity") == "high")  # 不拦，但要让看表的人知道
        self.table = {"save_id": self.now.save_id, "revision": str(self.now.revision), "snapshot_id": self.now.snapshot_id, "filled_at": now_iso(),
                      "note": "同一套规则另报的较重提醒（不拦）：" + ("、".join(f"{code} {n} 条" for code, n in reminders.most_common()) or "无"), "items": rows}
        return self.table

    def proxy(self, metric: str, who: str) -> bool | None:
        if not who:
            return None
        item, _ = self.verdicts.answer(metric, self.now)
        return who == PROGRAM or item is None or not _this_round(item, self.now) or item["proxy"]

    def judge(self, metric: str, stamp: str, observed: dict[str, Any], severe: list[dict[str, Any]]) -> tuple[str, str, str]:
        """沿用常规体检的对表结果。仍属盲区的正常结论由有效人工记录提供。"""
        mine = [i for i in severe if CODES.get(i["code"]) == metric]
        if mine:
            bad = "；".join(f"{i['code']}：{str(i.get('detail'))[:80]}" for i in mine[:3])
            return BAD, f"{stamp}常规体检发现 {bad}", PROGRAM
        if metric == LAND and self.unmatched:
            return BAD, f"{stamp}分区格与回执不符：{'、'.join(self.unmatched[:5])}", PROGRAM
        if metric == SUBSTATION:
            power = city_facts.sections(self.snapshot).get("electricity") or {}
            out, tight = power.get("buildingsWithoutPower"), power.get("buildingsWithBottleneckWarning")
            if type(out) is int and type(tight) is int and (out > 0 or tight > 0):
                return BAD, f"{stamp}缺电楼 {out}、瓶颈告警 {tight}", PROGRAM
        item, why = self.verdicts.answer(metric, self.now)
        if item is not None:
            return item["conclusion"], _quoted(item, why, self.now), _by(item, self.now)
        reading = observed.get(metric) or {}
        if needed := reading.get("unconfirmed_sections"):
            why += f"。桥分区 {'、'.join(needed)} 还需按当前游戏和桥版本对表"
        if question := reading.get("open_question"):
            why += f"。{question}"
        return OPEN, why, ""


def _by(item: dict[str, Any], now: Now) -> str:
    return item["checked_by"] if _this_round(item, now) else f"程序沿用（原核对人：{item['checked_by']}）"


def _quoted(item: dict[str, Any], why: str, now: Now) -> str:
    """沿用的写明是哪一轮的结论、为什么仍有效，不写成本轮看过。原依据里的旧读数改称“当时读数”，免得当成本轮的。"""
    basis = str(item["basis"]).replace("桥读数", "当时读数")
    if _this_round(item, now):
        return f"{item['checked_by']} 在 r{item['revision']}、游戏 {item['game_time']} 看：{basis}" + ("" if why == "本轮看过" else f"（{why}）")
    return f"沿用 r{item['revision']} 的结论（{item['checked_by']}，游戏 {item['game_time']} 看），本轮没有重看；仍有效是因为{why}。原依据：{basis}"


def to_look(snapshot: dict[str, Any], now: Now, verdicts: Verdicts) -> list[dict[str, str]]:
    """不跑体检，先列出这一批要人看的：C 组、取水口那一问，和路况平稳时的交通项（读数越线时由体检认定异常，人写了也不算）。"""
    asked = list(PEOPLE)
    jam = run_audit._traffic_readings(snapshot)
    if not jam["abnormal"]:
        asked.append(TRAFFIC)
    if ((now.water is None and "water" in city_facts.sections(snapshot))
            or (city_facts.observe(snapshot).get(WATER) or {}).get("open_question")):
        asked.append(WATER)
    out = []
    for metric in asked:
        item, why = verdicts.answer(metric, now)
        if item is None or item["conclusion"] == BAD:
            name, where = label(metric)
            out.append({"metric": metric, "name": name, "where": where, "why": why if item is None else f"本轮看过，结论是异常：{item['basis']}"})
    return out
