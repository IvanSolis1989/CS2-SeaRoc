#!/usr/bin/env python3
"""plan_completeness.py — 总规必查清单和名称校验，由 city_plan.validate 调用。未实机验证。

必查清单：每一类要么方案里有安排（或快照里已经建成），要么在总规的可选字段 category_use 里写明不做的理由：
    "category_use": [{"id": "CU-1", "type": "prison", "use": "none", "reason": "……"}]
type 是下面 FACILITY、OTHER 的键；use 是 hold（留给以后）或 none（不做）；reason 不能空。农林矿渔油仍写 resource_use。
带 name 的一条是点名的一条线路或一个项目，不算整类说明过；它和走廊留地有没有排进某一期由 unscheduled 查（NOT_SCHEDULED）。
缺项只给警告，且只查大范围总规（分区合计到 consultation.LARGE_PLAN_HA；沿用的项目初值，待市长确认）。

名称校验只补 city_plan 没做过的部分。快照里有权威目录的才报错，没有目录的只说没法核对。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any, Callable

import city_facts
import consultation
import source_contract as sc
from _common import CELL_M, dist, point_in_polygon

PUBLIC, SAFETY, UTILITY = "public-services-agent", "public-safety-agent", "utilities-grid-agent"
TRAFFIC, PARKING, FREIGHT = "traffic-control-agent", "active-parking-agent", "freight-logistics-agent"
AVIATION, TRANSIT, URBAN = "aviation-maritime-agent", "transit-rail-agent", "urban-design-perf-agent"
INDUSTRY = "industry-resources-agent"

# 靠建筑认的类别：键 → (叫法, 归哪个局, 预制件名, 能单凭它认定的 service)
FACILITY: dict[str, tuple[str, str, str, str | None]] = {
    "healthcare": ("医疗", PUBLIC, r"clinic|hospital|medical", "healthcare"),
    "cemetery": ("墓地", PUBLIC, r"cemetery|columbarium", None),
    "crematorium": ("火葬场", PUBLIC, r"crematori", None),
    "elementary": ("小学", PUBLIC, r"elementary", None),
    "highschool": ("高中", PUBLIC, r"high ?school", None),
    "college": ("学院", PUBLIC, r"college", None),
    "university": ("大学", PUBLIC, r"university", None),
    "welfare": ("福利", PUBLIC, r"welfare", "welfare"),
    "park": ("公园", PUBLIC, r"park(?!ing|maintenance)|plaza|playground", "park"),
    "fire": ("消防", SAFETY, r"fire ?(house|station)", None),
    "police": ("警务和拘留", SAFETY, r"police ?(station|headquarters)", None),
    "prison": ("监狱", SAFETY, r"prison", None),
    "post": ("邮政", UTILITY, r"post ?(office|sorting|box)|mailbox", "post"),
    "telecom": ("电信", UTILITY, r"telecom|radio ?mast|server ?farm|satellite", "telecom"),
    "garbage": ("垃圾", UTILITY, r"landfill|incineration|recycling|hazardous ?waste", "garbage"),
    "electricity": ("供电", UTILITY, r"power ?(plant|station)|wind ?turbine|geothermal|hydroelectric", "electricity"),
    "water": ("供水", UTILITY, r"water ?pumping|water ?tower|desalination", "water"),
    "sewage": ("排污", UTILITY, r"sewage|wastewater", "sewage"),
    "road_maintenance": ("道路养护", TRAFFIC, r"road ?maintenance", "road_maintenance"),
    "freight": ("货运站场", FREIGHT, r"cargo|freight", None),
    "airport": ("机场", AVIATION, r"airport|airfield", None),
    "harbor": ("海港", AVIATION, r"harbou?r|seaport|ferry|cruise|marina", None),
}
OTHER = {"slow_network": ("步行和自行车网", PARKING), "transit": ("公交轨道和车场", TRANSIT), "district": ("行政区", URBAN)}
CATEGORIES = {**{key: (label, agent) for key, (label, agent, _, _) in FACILITY.items()}, **OTHER}
USES = ("hold", "none")
DEPOTS = {"bus": r"bus ?(depot|garage)", "tram": r"tram ?depot", "metro": r"subway ?(yard|depot)",
          "train": r"rail ?yard|train ?(depot|yard)"}
RAIL_DEPOT = {"metro": (r"subway|metro", r"subway ?(yard|depot|station)"), "train": (r"train|rail", r"rail ?yard|train ?(depot|yard|station)")}
# 车站、车场自带的轨道伸出占地很远，预制件响应里又没有端头坐标：accept02-a 的地铁站轨端离中心 100 m，这里放到 150 m
# （初值，待市长确认），只抓“根本没画接轨”。
TRACK_REACH_M = 150.0
ZONED_SHARE_MIN = 0.5  # 分区总面积不到现有可划路边的一半就提醒；初值，待市长确认
USED_SHARE = 0.5  # 一条线顺着走廊走过的长度达到走廊最长处的一半，算用掉了；初值，待市长确认
MOVABLE = re.compile(r"draw ?bridge|lift ?bridge|bascule", re.I)


def owner(kind: str) -> str | None:
    """category_use 的一条归哪个局。"""
    return CATEGORIES.get(str(kind), (None, None))[1]


def _buildings(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    block = snapshot.get("buildings")
    items = block.get("buildings") if isinstance(block, dict) else None
    return [b for b in items or [] if isinstance(b, dict)]


def _listed(snapshot: dict[str, Any], block: str, key: str) -> list[dict[str, Any]]:
    found = snapshot.get(block)
    return [row for row in (found.get(key) if isinstance(found, dict) else None) or [] if isinstance(row, dict)]


def _lines(plan: dict[str, Any], snapshot: dict[str, Any]) -> list[tuple[str, bool]]:
    """(类型, 是否货运)：方案里的和现有的线路。"""
    return ([(str(t.get("type")), bool(t.get("cargo"))) for t in plan.get("transit") or []]
            + [(str(t.get("type")), bool(t.get("isCargo"))) for t in _listed(snapshot, "transit_lines", "lines")])


def _explained(plan: dict[str, Any]) -> set[str]:
    return {item["type"] for item in plan.get("category_use") or []
            if not item.get("name") and str(item.get("reason") or "").strip()}


def _present(plan: dict[str, Any], snapshot: dict[str, Any]) -> set[str]:
    """方案里有安排、或快照里已经建成的类别。"""
    seen = [(str(f.get("service") or ""), str(f.get("prefab") or "")) for f in plan.get("facilities") or []]
    seen += [("park" if b.get("kind") == "park" else "", str(b.get("prefab") or "")) for b in _buildings(snapshot)]
    found = {key for key, (_, _, names, service) in FACILITY.items()
             if any(service and kind == service or re.search(names, prefab, re.I) for kind, prefab in seen)}
    lines = _lines(plan, snapshot)
    if any(cargo for _, cargo in lines):
        found.add("freight")
    types = {kind for kind, _ in lines}
    if "airplane" in types:
        found.add("airport")
    if types & {"ship", "ferry"}:
        found.add("harbor")
    facts = city_facts.sections(snapshot)
    if ((facts.get("safety") or {}).get("police") or {}).get("prisons"):
        found.add("prison")
    roads = facts.get("roadTypes") or {}
    if (any(link.get("net") == "path" for link in plan.get("links") or [])
            or any("bikeLane" in (u.get("upgrades") or []) and not u.get("remove") for u in plan.get("upgrades") or [])
            or roads.get("pathLengthMeters")
            or any(t.get("hasBikeLane") and t.get("lengthMeters") for t in roads.get("types") or [])):
        found.add("slow_network")
    districts = snapshot.get("districts")
    if plan.get("districts") or isinstance(districts, dict) and districts.get("count"):
        found.add("district")
    served = {kind for kind, cargo in lines if kind in DEPOTS and not (kind == "train" and cargo)}
    if served and all(any(re.search(DEPOTS[kind], prefab, re.I) for _, prefab in seen) for kind in served):
        found.add("transit")
    return found


def status(plan: dict[str, Any], snapshot: dict[str, Any], agent: str, resources: dict[str, str]) -> dict[str, str]:
    """这个局该回答的类别 → 有、已说明、缺。resources 是资源类型 → 叫法，归产业局。"""
    present, explained = _present(plan, snapshot), _explained(plan)
    out = {f"{label}({key})": "有" if key in present else "已说明" if key in explained else "缺"
           for key, (label, who) in CATEGORIES.items() if who == agent}
    if agent == INDUSTRY:
        dug = {e.get("type") for e in plan.get("extractions") or []}
        declared = {r.get("type") for r in plan.get("resource_use") or []}
        out.update({f"{label}({key})": "有" if key in dug else "已说明" if key in declared else "缺"
                    for key, label in resources.items()})
    return out


def check(plan: dict[str, Any], snapshot: dict[str, Any], report: Any, *, phase: int | None, pieces: list[Any],
          sites: dict[str, Any], standing: dict[str, Any], graph: tuple[Any, ...] | None,
          tracks: list[dict[str, Any]] | None,
          cover: dict[str, Any], stats: list[dict[str, Any]], estimate: Callable[..., dict[str, Any]],
          reached: set[str] | frozenset[str] = frozenset()) -> None:
    """往 report 里追加必查清单和名称校验的结论。前面已有的结论不动。"""
    blank = [item["id"] for item in plan.get("category_use") or []
             if not item.get("name") and not str(item.get("reason") or "").strip()]
    if blank:
        report.warn("CATEGORY_REASON_MISSING", "category_use 没写 reason，不算说明过；补上为什么不做或留到以后", blank,
                    field="category_use")
    if consultation._zone_ha(plan.get("zones") or []) >= consultation.LARGE_PLAN_HA:
        _check_categories(plan, snapshot, report)
        _check_floors(plan, snapshot, report, standing, sites, cover, estimate)
        _check_zoned_share(plan, snapshot, report, cover)
    _check_estimate(plan, stats, report)
    _check_zone_names(plan, snapshot, phase, report)
    _check_districts(plan, snapshot, report)
    _check_unique(plan, snapshot, phase, sites, standing, report)
    _check_gateways(plan, snapshot, report)
    _check_depot_tracks(plan, pieces, sites, standing, tracks, (snapshot.get("buildings") or {}).get("buildings"), report,
                        reached)
    if graph is not None:
        _check_movable_bridges(pieces, graph[0], graph[1], report)


def _used(reserve: dict[str, Any], pieces: list[Any], sites: dict[str, Any], plan: dict[str, Any],
          level_gap: float) -> bool:
    """走廊或留地上有一条同层的道路、轨道顺着它走（只是横穿不算）；地面的还算放了设施。

    别的层、管线和电缆不算：地下线的走廊上面有地面路，不等于这条线排上了。
    """
    polygon = [(float(x), float(z)) for x, z in reserve["polygon"]]
    level = sc.Z_LAYER_OFFSETS_M[reserve.get("z_layer") or "0m"]
    if abs(level) < level_gap and any(f.get("place") != "stop" and f["id"] in sites
                                      and point_in_polygon(sites[f["id"]].at, polygon)
                                      for f in plan.get("facilities") or []):
        return True
    longest = max(dist(a, b) for a in polygon for b in polygon)
    xs, zs = [p[0] for p in polygon], [p[1] for p in polygon]
    x0, z0, x1, z1 = min(xs), min(zs), max(xs), max(zs)
    along: dict[str, float] = defaultdict(float)
    for piece in pieces:
        if piece.net not in ("road", "track"):
            continue
        total, walked = sum(map(dist, piece.points, piece.points[1:])) or 1.0, 0.0
        for a, b in zip(piece.points, piece.points[1:]):
            size = dist(a, b)
            middle, walked = (walked + size / 2) / total, walked + size
            if abs(piece.elevation(middle) - level) >= level_gap:
                continue
            if max(a[0], b[0]) < x0 or min(a[0], b[0]) > x1 or max(a[1], b[1]) < z0 or min(a[1], b[1]) > z1:
                continue
            steps = max(1, math.ceil(dist(a, b) / CELL_M))
            inside = sum(point_in_polygon((a[0] + (b[0] - a[0]) * (i + 0.5) / steps, a[1] + (b[1] - a[1]) * (i + 0.5) / steps),
                                          polygon) for i in range(steps))
            along[piece.source] += dist(a, b) * inside / steps
    return any(length >= longest * USED_SHARE for length in along.values())


def unscheduled(plan: dict[str, Any], report: Any, *, phase: int | None, pieces: list[Any],
                sites: dict[str, Any], level_gap: float) -> list[dict[str, Any]] | None:
    """走廊留地和点名的线路里还没排进任何一期的。没写去向的合成一条警告。

    走廊只在大范围总规里查。返回全部还没编出施工图的条目（带期次或原因）；总规没用这些字段时返回 None。
    """
    corridors = [r for r in plan.get("reserves") or [] if r.get("kind") == "corridor"]
    named = [item for item in plan.get("category_use") or [] if item.get("name")]
    if consultation._zone_ha(plan.get("zones") or []) < consultation.LARGE_PLAN_HA:
        corridors_asked = []
    else:
        corridors_asked = corridors
    numbers = {p["no"] for p in plan["phases"]}
    drawn = {line.get("name") for line in plan.get("transit") or []}
    waiting, silent = [], []
    for item, is_line in [(r, False) for r in corridors] + [(item, True) for item in named]:
        no, name = item.get("phase"), str(item.get("name") or item["id"])
        if is_line and name in drawn:
            continue
        if not is_line and _used(item, pieces, sites, plan, level_gap):
            continue
        reason = str(item.get("reason") or "").strip() if item.get("use") else ""
        known, late = no in numbers, no in numbers and phase is not None and no <= phase
        row = {"id": item["id"], "name": name, "line": is_line, "due_phase": no if known else None,
               "reason": None if known else reason or None}
        waiting.append(row)
        if known and not late:  # 写了期次、还没到期：只列在统计里，汇报进度时看得到
            continue
        if (late or no is not None or not reason) and (is_line or item in corridors_asked):
            wrong = f"（写的第 {no} 期不存在）" if no is not None and not late else ""
            silent.append({**row, "name": name + wrong})
    if silent:
        parts = []
        for is_line, label, unit in ((False, "走廊和留地", "处"), (True, "线路或项目", "条")):
            counts = Counter(row["name"] for row in silent if row["line"] is is_line and row["due_phase"] is None)
            if counts:
                names = "、".join(name if n == 1 else f"{name}×{n}" for name, n in counts.items())
                parts.append(f"{label} {sum(counts.values())} {unit}（{names}）")
        due = Counter((row["name"], row["due_phase"]) for row in silent if row["due_phase"] is not None)
        if due:
            parts.append(f"写了期次、到期却还没编施工图的 {sum(due.values())} 处（"
                         + "、".join(f"{name} 第 {no} 期" for name, no in due) + "）")
        report.warn("NOT_SCHEDULED", f"还没排进任何一期：{'；'.join(parts)}。排在哪一期建就写 phase；先不建写 use=hold 或 none 和 reason；"
                    "走廊已经编出施工图的删掉这条留地", [row["id"] for row in silent], items=silent)
    used_fields = named or any(r.get(key) is not None for r in corridors for key in ("phase", "use", "reason"))
    return waiting if used_fields else None


def _check_categories(plan: dict[str, Any], snapshot: dict[str, Any], report: Any) -> None:
    """每个局缺的类别合成一条。"""
    answered = _present(plan, snapshot) | _explained(plan)
    missing: dict[str, list[str]] = defaultdict(list)
    for key, (label, agent) in CATEGORIES.items():
        if key not in answered:
            missing[agent].append(f"{label}({key})")
    unread = [name for name, ok in (("建筑清单", isinstance((snapshot.get("buildings") or {}).get("buildings"), list)),
                                    ("城市事实", city_facts.sections(snapshot)),
                                    ("行政区清单", isinstance(snapshot.get("districts"), dict))) if not ok]
    note = f"（快照缺{'、'.join(unread)}，城里已建成的没核对全）" if unread else ""
    for agent, names in missing.items():
        report.warn("CATEGORY_MISSING", f"总规缺 {'、'.join(names)}：{agent} 补上，或在 category_use 写 use=none/hold 和 reason；只写在 note 里不算{note}",
                    agent=agent, field="category_use", categories=[n.split("(")[1][:-1] for n in names])


def _check_floors(plan: dict[str, Any], snapshot: dict[str, Any], report: Any, standing: dict[str, Any],
                  sites: dict[str, Any], cover: dict[str, Any], estimate: Callable[..., dict[str, Any]]) -> None:
    """按现状城市的比例外推学位和墓位下限。比例取自快照的游戏读数，外推本身是初值，待市长确认。"""
    facts = city_facts.sections(snapshot)
    now = (snapshot.get("city_overview") or {}).get("population")
    if not facts or not isinstance(now, (int, float)) or now <= 0:
        return
    if not isinstance((snapshot.get("buildings") or {}).get("buildings"), list):
        report.warn("SERVICE_FLOOR", "快照缺建筑清单，分不出哪些分区已经建成，学位和墓位下限没法估", agent=PUBLIC, added_population=None)
        return
    # 公园、遗迹、市政建筑不算房子，框里只有它们的分区照样会添人口。
    homes = [b.get("position") or {} for b in _buildings(snapshot)
             if b.get("kind") in ("residential", "commercial", "industrial", "office")]
    fresh = []  # 框里还没有房子的分区
    for zone in plan.get("zones") or []:
        x0, z0, x1, z1 = zone["rect"]
        if not any(min(x0, x1) <= p.get("x", math.nan) <= max(x0, x1) and min(z0, z1) <= p.get("z", math.nan) <= max(z0, z1)
                   for p in homes):
            fresh.append((zone, cover[zone["id"]].usable))
    guess = estimate(fresh, 0)
    added = guess["population"][0]
    skipped = "、".join(f"{name} {ha:.1f} ha" for name, ha in guess["unestimated_zone_ha"].items()
                       if re.search(r"residential|housing|mixed|low ?rent", name, re.I))
    if not added:
        if skipped:
            report.warn("SERVICE_FLOOR", f"学位和墓位下限没法估：新区住宅分区没有实测密度（{skipped}），不是不增加人口",
                        agent=PUBLIC, added_population=None)
        return
    grown = (now + added) / now
    unbuilt = [f for f in plan.get("facilities") or [] if f["id"] in sites and f["id"] not in standing]
    seats: dict[int, float] = defaultdict(float)
    for f in unbuilt:
        service = (plan.get("prefabs", {}).get(f.get("prefab")) or {}).get("service") or {}
        if service.get("educationLevel") and service.get("studentCapacity"):
            seats[service["educationLevel"]] += service["studentCapacity"]
    short = []
    rows = {row.get("level"): row for row in (facts.get("education") or {}).get("levels") or []}
    for level, (key, label) in enumerate((("elementary", "小学"), ("highSchool", "高中"), ("college", "学院"),
                                          ("university", "大学")), 1):
        row = rows.get(key) or {}
        if isinstance(row.get("eligible"), (int, float)) and isinstance(row.get("capacity"), (int, float)):
            need, have = round(row["eligible"] * grown), round(row["capacity"] + seats[level])
            if need > have:
                short.append(f"{label}学位要 {need}、现有加待建 {have}")
    death = (facts.get("healthcare") or {}).get("deathcare") or {}
    speed, rate = death.get("processingRate"), death.get("deathRate")
    new = sum(bool(re.search(FACILITY["crematorium"][2], str(f.get("prefab")), re.I)) for f in unbuilt)
    nominal = next((row["nominalProcessingRate"] for row in (death.get("facilities") or {}).get("items") or []
                    if row.get("nominalProcessingRate")), None)
    dug = any(re.search(FACILITY["cemetery"][2], str(f.get("prefab")), re.I) for f in unbuilt)
    if isinstance(speed, (int, float)) and isinstance(rate, (int, float)) and not dug and (not new or nominal):
        gap = rate * grown - speed - new * (nominal or 0)
        room = max(0, (death.get("cemeteryCapacity") or 0) - (death.get("cemeteryStored") or 0))
        if gap > 0 and room < gap * 3:
            short.append(f"墓位至少再要 {math.ceil(gap * 3 - room)}（按 3 个月的处理缺口）")
    if short or skipped:
        text = "；".join(short) or "按这些人没查出缺口"
        if skipped:
            text += f"。未含没有实测密度的住宅分区（{skipped}），实际要得更多"
        report.warn("SERVICE_FLOOR", f"新区建成约增 {added} 人，按现状比例外推（初值，待市长确认）：{text}",
                    agent=PUBLIC, added_population=added)


def _check_zoned_share(plan: dict[str, Any], snapshot: dict[str, Any], report: Any, cover: dict[str, Any]) -> None:
    """全部分期的分区只占现有可划路边的几成。

    分母只有已建成的路，方案里新修的路还没算，真实占比只会更低；分母含设施脚下、绿地和留白，所以只提醒。
    """
    zoning = snapshot.get("zoning")
    cells = zoning.get("zonableCells") if isinstance(zoning, dict) else None
    if not sc._finite_num(cells) or cells <= 0:
        return
    planned, room = sum(cover[z["id"]].usable for z in plan.get("zones") or []), cells * CELL_M ** 2 / 1e4
    if planned < room * ZONED_SHARE_MIN:
        report.warn("ZONED_SHARE_LOW", f"方案全部分区共 {planned:.0f} ha，只占现有可划路边 {room:.0f} ha 的 {planned / room:.0%}"
                    "（新修的路还没算进去；可划路边含设施脚下、绿地和留白）。路两边都要有用途：补编分区，不放的写明留给什么",
                    agent="landuse-housing-agent", planned_ha=round(planned), zonable_ha=round(room))


def _check_estimate(plan: dict[str, Any], stats: list[dict[str, Any]], report: Any) -> None:
    """没有实测密度的分区在估算里是空缺，不是 0。"""
    names: dict[str, float] = defaultdict(float)
    phases = []
    for row in stats:
        missing = row["estimate"]["unestimated_zone_ha"]
        if missing:
            phases.append(row["phase"])
        for name, ha in missing.items():
            names[name] += ha
    if names:
        ids = [z["id"] for z in plan.get("zones") or [] if z["zone"] in names and z["phase"] in phases]
        listed = "、".join(f"{name} {ha:.1f} ha" for name, ha in sorted(names.items()))
        report.warn("ESTIMATE_MISSING", f"未估算（不是 0）：{listed}，户数、人口、岗位里都不含它们", ids, phases=phases)


def _check_zone_names(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None, report: Any) -> None:
    uses = [(z["zone"], z["id"], z["phase"]) for z in plan.get("zones") or []]
    uses += [(name, d["id"], d["phase"]) for d in plan.get("dezones") or [] for name in d["from"]]
    catalog = {str(row.get("name")).casefold(): row for row in _listed(snapshot, "zone_types", "zones")}
    if catalog:
        found: dict[tuple[str, str, int], list[str]] = defaultdict(list)
        for name, item_id, no in uses:
            row = catalog.get(name.casefold())
            if row is None:
                found["ZONE_UNKNOWN", name, no].append(item_id)
            elif row.get("locked"):
                found["ZONE_LOCKED", name, no].append(item_id)
        for (code, name, no), ids in found.items():
            past = phase is not None and no < phase
            if code == "ZONE_UNKNOWN":
                (report.downgrade if past else report.error)(code, f"快照的区划目录里没有 {name}，划区会被拒绝", ids, no)
            else:
                report.warn(code, f"区划 {name} 尚未解锁，施工到第 {no} 期前须达到里程碑", ids, no)
        return
    zoning = snapshot.get("zoning")
    seen = {str(name).casefold() for name in (zoning.get("byZone") if isinstance(zoning, dict) else None) or {}}
    seen |= {str(row.get("zone")).casefold() for row in (city_facts.sections(snapshot).get("landUse") or {}).get("zones") or []}
    unsure = [(name, item_id) for name, item_id, _ in uses if name.casefold() not in seen]
    if unsure:
        report.warn("ZONE_UNVERIFIED", f"快照没有区划目录，这些区划名城里也还没用过，没法核对：{'、'.join(sorted({n for n, _ in unsure}))}",
                    [item_id for _, item_id in unsure])


def _check_districts(plan: dict[str, Any], snapshot: dict[str, Any], report: Any) -> None:
    named = [(d["id"], sorted(p["name"] for p in d["policies"])) for d in plan.get("districts") or [] if d.get("policies")]
    if named:
        report.warn("DISTRICT_POLICY_UNVERIFIED", "快照没有分区政策目录，这些政策名没法核对，写错了施工时桥会拒绝："
                    + "、".join(sorted({name for _, names in named for name in names})), [item_id for item_id, _ in named])
    block = snapshot.get("districts")
    if not isinstance(block, dict) or block.get("count") != 0:
        return
    made = [d["phase"] for d in plan.get("districts") or [] if not d.get("existing")]
    lost = [item["id"] for item in [*(d for d in plan.get("districts") or [] if d.get("existing")),
                                    *(r for r in plan.get("removals") or [] if r["kind"] == "district")]
            if not any(no < item["phase"] for no in made)]
    if lost:
        report.warn("TARGET_NOT_FOUND", "快照里一个行政区都没有，改名、改界、删除会找不到目标；先确认名字和分期", lost)


def _check_unique(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None, sites: dict[str, Any],
                  standing: dict[str, Any], report: Any) -> None:
    """预制件放置标志带 Unique 的全城只能有一座。"""
    wanted: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in plan.get("facilities") or []:
        info = plan.get("prefabs", {}).get(f.get("prefab")) or {}
        if "Unique" in str((info.get("placement") or {}).get("flags")).split(", "):
            wanted[f["prefab"]].append(f)
    for prefab, items in wanted.items():
        new = [f for f in items if f["id"] not in standing]
        taken = [standing[f["id"]] for f in items if f["id"] in standing]
        others = [b for b in _buildings(snapshot)
                  if str(b.get("prefab")).casefold() == prefab.casefold() and b not in taken]
        if not new or len(items) + len(others) < 2:
            continue
        no = max(f["phase"] for f in new)
        where = f"，城里已经有 {len(others) + len(taken)} 座" if others or taken else ""
        add = report.downgrade if phase is not None and no < phase else report.error
        add("DUPLICATE_UNIQUE", f"{prefab} 全城只能建一座，方案排了 {len(items)} 处{where}", [f["id"] for f in new], no)


def _check_gateways(plan: dict[str, Any], snapshot: dict[str, Any], report: Any) -> None:
    """标了外部接入点的节点是否真在同类外部连接旁。类型写错由 GATEWAY_NOT_FOUND 报。"""
    listed = _listed(snapshot, "outside_connections", "items")
    for node in plan.get("nodes") or []:
        same = [i["position"] for i in listed if node.get("gateway") in (i.get("types") or [])]
        if same and all(dist((node["x"], node["z"]), (p["x"], p["z"])) > 50.0 for p in same):
            report.warn("GATEWAY_FAR", f"{node['id']} 标为 {node['gateway']} 外部接入点，50 m 内却没有这类外部连接，接不到外面",
                        [node["id"]])


def _check_depot_tracks(plan: dict[str, Any], pieces: list[Any], sites: dict[str, Any], standing: dict[str, Any],
                        tracks: list[dict[str, Any]] | None, built: Any, report: Any,
                        reached: set[str] | frozenset[str] = frozenset()) -> None:
    """线路用到的地铁、铁路车场和车站，近旁要有同类轨道端头接得上。已建成的、轨道末端已经伸到占地边的（reached）不查。tracks 为 None 是快照没有轨道清单。"""
    facilities = {f["id"]: f for f in plan.get("facilities") or []}
    need: dict[str, str] = {}
    for line in plan.get("transit") or []:
        if line["type"] not in RAIL_DEPOT:
            continue
        for ref in [*line["stops"], line.get("depot")]:
            f = facilities.get(ref or "")
            if f and re.search(RAIL_DEPOT[line["type"]][1], str(f.get("prefab")), re.I):
                need[ref] = line["type"]
    # 车场即使没有线路引用也要接轨。
    need.update({f["id"]: kind for kind in RAIL_DEPOT for f in facilities.values()
                 if re.search(DEPOTS[kind], str(f.get("prefab")), re.I)})
    loose = []
    for item_id, kind in need.items():
        if item_id in standing or item_id in reached or item_id not in sites:
            continue
        site, names = sites[item_id], RAIL_DEPOT[kind][0]
        ends = [p for piece in pieces if piece.net == "track" and re.search(names, piece.prefab, re.I)
                for p in (piece.path[0], piece.path[2])]
        ends += [(p["x"], p["z"]) for road in tracks or [] if re.search(names, str(road.get("prefab")), re.I)
                 and not road.get("partOfBuilding") for p in (road.get("start"), road.get("end")) if p]
        if not any(dist(site.at, p) <= TRACK_REACH_M for p in ends):
            loose.append(item_id)
    lacking = [name for name, ok in (("轨道清单", tracks is not None), ("建筑清单", isinstance(built, list))) if not ok]
    if loose and lacking:
        report.warn("DEPOT_UNVERIFIED", f"快照缺{'、'.join(lacking)}，这些车场、车站接不接得到现有轨道没法核对", loose)
    elif loose:
        report.warn("DEPOT_NO_TRACK", f"这些车场、车站 {TRACK_REACH_M:.0f} m 内没有同类轨道端头，多半没画接轨，车进不去", loose)


def _check_movable_bridges(pieces: list[Any], graph: list[dict[str, Any]], new: dict[str, int], report: Any) -> None:
    """新修的开启桥、升降桥如果是两岸唯一的路，开桥时交通会断。new 是新路段编号到 pieces 序号。"""
    parent: dict[Any, Any] = {}

    def find(node: Any) -> Any:
        while parent.setdefault(node, node) != node:
            parent[node] = node = parent[parent[node]]
        return node

    fixed = [road for road in graph if not MOVABLE.search(str(road.get("prefab")))]
    for road in fixed:
        parent[find(road["startNode"])] = find(road["endNode"])
    anchored = {road[end] for road in fixed for end in ("startNode", "endNode")}
    moving = [road for road in graph if MOVABLE.search(str(road.get("prefab")))]
    spans: dict[Any, Any] = {}

    def chain(node: Any) -> Any:
        while spans.setdefault(node, node) != node:
            spans[node] = node = spans[spans[node]]
        return node

    for road in moving:
        spans[chain(road["startNode"])] = chain(road["endNode"])
    shores: dict[Any, set[Any]] = defaultdict(set)  # 一座桥 → 两端各接在哪一片固定路网上
    for road in moving:
        shores[chain(road["startNode"])] |= {find(road[end]) for end in ("startNode", "endNode") if road[end] in anchored}
    only = {key for key, sides in shores.items() if len(sides) > 1}
    ids = []  # 只点名自己所在的那座桥是唯一通道的规划路段
    for road in moving:
        name = road.get("road") or {}
        piece = new.get(f"road:{name.get('index')}:{name.get('version')}")
        if piece is not None and chain(road["startNode"]) in only:
            ids.append(pieces[piece].source)
    if ids:
        report.warn("MOVABLE_BRIDGE_ONLY", "开启桥、升降桥是两边唯一的路，开桥放船时交通会断；另留一条固定通道或换固定桥",
                    list(dict.fromkeys(ids)))
