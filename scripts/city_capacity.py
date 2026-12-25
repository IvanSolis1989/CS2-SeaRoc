#!/usr/bin/env python3
"""city_capacity.py — 从本图快照现算承载力：住的人和岗位配得上时，本图最多能住多少人。

用法
  python scripts/city_capacity.py --snapshot logs/snapshot/raw_latest.json [--brief logs/plans/<id>.brief.json] [--out F]

算法（每张图现算，不沿用任何别的城市的总数）
  1. 地形格按水深和坡度分成水面、>12% 陡坡、6–12% 台地、≤6% 平地（选址口径同 find_buildable_zone）。
  2. 可建格里扣掉市长要保留的地、水边公共带、（市长要留做开采时）富集沃土和矿油；再按面积扣遗迹占地、机场港口货运站、
     污染与高速防护带。
  3. 剩下的地乘净地率（扣公建、道路、公园），得净地公顷。
  4. 台地做低密住宅；平地一部分给产业和生活服务，其余做最高密度住宅，防护带的一半只放产业。再配平岗位：岗位不够时把
     平地的高层住宅改成高层办公（还不够就拿台地放低层办公），岗位富余时反过来。仍配不上的部分不算进人口。
  5. 只给一档，低、中、高三个值，岗位数一起给。密度系数先用本存档实测（city_facts 的区划格数、户数、岗位数），没有实测的
     用 city_plan 的估算口径或按倍数外推，并标明。同一行业低、高两种密度混在一起时按倍数拆出低层密度。
     劳动力占人口按本快照的在岗人数、失业率和人口现算，读不到才借别处读数。
读档后数据还没算完的快照（city_facts 带 stalenessWarning，或 coverage.complete 为 false）直接报错，重采再来。
道路轨道走廊、枢纽、水电厂、学校、墓地、垃圾等用地按高值留，实际建设按中值推。缺数据就写在 missing 里；缺地形时不算。
系数都是初值，待市长确认；未实机验证。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import city_facts  # noqa: E402
import city_plan  # noqa: E402
from _common import CELL_M, dump_json, identity_of, load_json, now_iso  # noqa: E402
from find_buildable_zone import _map_tiles, _slope_grid  # noqa: E402

CORE_SLOPE_PCT, TERRACE_SLOPE_PCT = 6.0, 12.0  # AGENTS.md §5 地形分级
# 以下系数都是初值，待市长确认；每组是（低、中、高）。
NET_FLAT = (0.45, 0.50, 0.55)     # 平地净地率：扣掉道路、公建、公园后能划区的比例
NET_TERRACE = (0.35, 0.40, 0.45)  # 台地：顺坡布置，浪费更多
JOB_LAND_SHARE = 0.15             # 平地里给产业和生活服务商业的比例（配平之前）
BELT_SHARE = 0.10                 # 平地里污染与高速防护带的比例；其中一半只放产业
# 承载力按住宅全部升满级算。户数 ∝ 1 + 0.25×(等级−1)（05 册 §3.5 的中密实测式），满级约为首日的 2 倍。
FULL_LEVEL, PER_LEVEL = 5, 0.25
READING_SPREAD = (0.9, 1.0, 1.1)  # 本存档实测读数的余量
EXTRAPOLATED_SPREAD = (0.8, 1.0, 1.2)  # 借别的存档的岗位密度时放宽
HIGH_OVER_MEDIUM = (1.5, 2.0, 3.0)     # 高密住宅相对中密的户密度倍数（没实测）
HIGH_OVER_LOW_JOBS = (1.5, 2.5, 4.0)   # 高层商业、办公相对低层的岗位密度倍数（没实测）
MIN_SAMPLE_HA = 2.0               # 本存档某类区划占用地不足这么多，不当实测
SCENERY_CLEAR_M = city_plan.SCENERY_CLEAR_M
FACILITY_HA = {"airport": 200.0, "cargo_port": 40.0, "passenger_port": 10.0, "rail_freight": 10.0}  # 连同让开的空地
EXTRACTIVE = ("agriculture", "forestry", "ore", "oil", "aquaculture", "fishing")
PERFORMANCE_NOTE = ("人口越多游戏越慢。从多少人开始明显变慢，没有实测依据，这里不给门槛；建设中对比本机读数复核。")
USE_NOTE = ("道路轨道走廊、枢纽、水电厂、学校、墓地、垃圾等用地按高值留（多留的地以后放开就行，不够才要拆），"
            "实际建设按中值推")
TRIAL_HIGH_NOTE = "建议第一期先放一小块高层住宅，长满实测后重算承载力，把区间收窄（建议步骤，不是开工条件）"
KINDS = {"homes_low": "低密住宅", "homes_medium": "中密住宅", "homes_high": "高层住宅", "jobs_office_low": "低层办公",
         "jobs_office_high": "高层办公"}
DEFAULT_CHOICES: dict[str, Any] = {"waterfront_cells": 1, "keep_resources": False, "residential": "high", "keeps": [],
                                   "airport": None, "cargo_port": None, "passenger_port": None, "rail_freight": None}


def outside_types(snapshot: dict[str, Any]) -> dict[str, int] | None:
    block = snapshot.get("outside_connections")
    items = block.get("items") if isinstance(block, dict) else None
    if not isinstance(items, list):
        return None
    found: dict[str, int] = {}
    for item in items:
        for kind in item.get("types") or []:
            found[str(kind)] = found.get(str(kind), 0) + 1
    return found


def scenery(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    """地图自带的遗迹、奇石和地标；快照没有建筑清单返回 None。"""
    block = snapshot.get("buildings")
    items = block.get("buildings") if isinstance(block, dict) else None
    if not isinstance(items, list):
        return None
    return [b for b in items if str(b.get("prefab")).casefold().startswith(city_plan.SCENERY_PREFIX)]


def not_ready(snapshot: dict[str, Any]) -> str | None:
    """快照的城市数据还没算完时返回说明；不能当成本城没有实测。空图数据完整，不拦。"""
    facts, coverage = snapshot.get(city_facts.BLOCK), snapshot.get("coverage")
    partial = isinstance(coverage, dict) and coverage.get("complete") is False
    if not (partial or isinstance(facts, dict) and facts.get("stalenessWarning")):
        return None
    problems = "；".join(str(p) for p in coverage.get("problems") or []) if partial else ""
    return ("SNAPSHOT_NOT_READY: 刚读档，城市数据还没算完；放开游戏约 40 秒后重采再来"
            + (f"（快照记的问题：{problems}）" if problems else ""))


def labor_share(snapshot: dict[str, Any]) -> float | None:
    """本快照的劳动力（在岗加失业）占人口；读不到返回 None。"""
    slack = city_plan._city_slack(snapshot)
    people = ((city_facts.sections(snapshot).get("population") or {}).get("population")
              or (snapshot.get("city_overview") or {}).get("population"))
    if slack is None or not people:
        return None
    workers = snapshot["labor"]["employed"] + slack[1]
    return workers / people if workers > 0 else None


def measured(snapshot: dict[str, Any], mixed: set[str] | None = None) -> dict[str, float]:
    """本存档读得到的密度：每公顷占用区划地的户数、岗位，和户均人数。读不到的键不给。

    mixed 收高低层混在一起推算出来的键。
    """
    facts = city_facts.sections(snapshot)
    zones = (facts.get("landUse") or {}).get("zones")
    if not isinstance(zones, list):
        return {}
    cell_ha = CELL_M * CELL_M / 1e4
    area: dict[tuple[str, str], float] = {}
    for zone in zones:
        name, kind = str(zone.get("zone")).lower(), str(zone.get("areaType"))
        if zone.get("office"):
            kind = "Office"
        elif kind == "Industrial" and any(word in name for word in EXTRACTIVE):
            continue
        key = (kind, str(zone.get("density")).lower())
        area[key] = area.get(key, 0.0) + float(zone.get("occupiedCells") or 0) * cell_ha
    out: dict[str, float] = {}
    housing = facts.get("housing") or {}
    for density, row in (housing.get("byDensity") or {}).items():
        ha = area.get(("Residential", density), 0.0)
        if ha >= MIN_SAMPLE_HA and row.get("homes"):
            out[f"homes_{density}"] = row["homes"] / ha
    households = (housing.get("total") or {}).get("households")
    people = (facts.get("population") or {}).get("population")
    if households and people:
        out["persons_per_home"] = people / households
    sectors = (facts.get("workplaces") or {}).get("bySector") or {}
    for sector, kind in (("industrial", "Industrial"), ("commercial", "Commercial"), ("office", "Office")):
        jobs = (sectors.get(sector) or {}).get("workplaces")
        held = {density: ha for (k, density), ha in area.items() if k == kind and ha > 0}
        # 岗位按行业给总数：只有一种密度时直接除；低、高都有时按高层是低层的倍数拆出低层密度。
        both = set(held) == {"low", "high"}
        if not jobs or not (len(held) == 1 or both) or sum(held.values()) < MIN_SAMPLE_HA:
            continue
        density = "low" if both else next(iter(held))
        ha = held["low"] + HIGH_OVER_LOW_JOBS[1] * held["high"] if both else held[density]
        key = f"jobs_{sector}" if sector == "industrial" else f"jobs_{sector}_{density}"
        out[key] = jobs / ha
        if both and mixed is not None:
            mixed.add(key)
    return out


def _spread(value: float, factors: tuple[float, float, float]) -> list[float]:
    return [value * f for f in factors]


def full_level_factors(snapshot: dict[str, Any]) -> dict[str, float]:
    """每类住宅（low/medium/high）现有楼升到满级，户数还能乘几倍。只认本类自己的楼；没有样本的类不给。"""
    block = snapshot.get("buildings")
    items = block.get("buildings") if isinstance(block, dict) else None
    levels: dict[str, list[int]] = {}
    for item in items or []:
        # 类名后面只能是编号：LowRent 之类别的区划不算进低密。
        if item.get("kind") == "residential" and (
                found := re.search(r"Residential(Low|Medium|High)\d*_L([1-5])_", str(item.get("prefab")))):
            levels.setdefault(found[1].lower(), []).append(int(found[2]))
    top = 1 + PER_LEVEL * (FULL_LEVEL - 1)
    return {density: top / (1 + PER_LEVEL * (sum(got) / len(got) - 1)) for density, got in levels.items()}


def densities(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """每类每公顷净地的系数 [低, 中, 高] 和出处。"""
    mixed: set[str] = set()
    own = measured(snapshot, mixed)
    out: dict[str, dict[str, Any]] = {}

    def borrowed(pair: tuple[float, float], factors: tuple[float, float, float]) -> list[float]:
        values = (pair[0], sum(pair) / 2, pair[1])
        return [v * f for v, f in zip(values, factors)]

    def put(key: str, value: list[float], source: str, extrapolated: bool) -> None:
        out[key] = {"value": [round(v, 2) for v in value], "source": source, "extrapolated": extrapolated}

    other = "别的存档实测（city_plan 估算口径），用到本图是外推"
    if persons := own.get("persons_per_home"):
        put("persons_per_home", _spread(persons, READING_SPREAD), "本存档实测", False)
    else:
        put("persons_per_home", borrowed(city_plan.PERSONS_PER_HOME, (1.0, 1.0, 1.0)), other, True)
    top = 1 + PER_LEVEL * (FULL_LEVEL - 1)
    full = full_level_factors(snapshot)
    for density in ("low", "medium", "high"):
        key = f"homes_{density}"
        if value := own.get(key):
            if density in full:
                put(key, _spread(value, tuple(full[density] * f for f in READING_SPREAD)),
                    "本存档实测，按本类住宅现有平均等级折到满级", False)
            else:
                put(key, _spread(value, (1.0, (1 + top) / 2, top)),
                    "本存档实测，读不到这一类现有等级，区间按首日到满级（外推）", True)
        elif density == "high":
            put(key, [v * f for v, f in zip(out["homes_medium"]["value"], HIGH_OVER_MEDIUM)],
                "没有实测，按中密的倍数外推", True)
        else:
            put(key, borrowed(city_plan.HOMES_PER_HA[density], (top,) * 3), other + "，按满级", True)
    for key, sector in (("jobs_industrial", ("industrial", "low")), ("jobs_commercial_low", ("commercial", "low")),
                        ("jobs_office_low", ("office", "low"))):
        value = own.get(key)
        if value and key == "jobs_industrial":
            # 行业读数把开采和仓储岗位也算进来，面积里却没有开采区划，分不开：和借用口径合成区间。
            low, high = city_plan.JOBS_PER_HA[sector]
            put(key, [min(value, low), (value + (low + high) / 2) / 2, max(value, high)],
                "本存档实测含开采和仓储岗位、分不开，和别的存档的口径合成区间（初值，待市长确认）", True)
        elif value and key in mixed:
            put(key, _spread(value, READING_SPREAD),
                f"本存档实测，高低层混在一起推算（高层按低层的 {HIGH_OVER_LOW_JOBS[1]:g} 倍拆）", True)
        elif value:
            put(key, _spread(value, READING_SPREAD), "本存档实测", False)
        else:
            put(key, borrowed(city_plan.JOBS_PER_HA[sector], EXTRAPOLATED_SPREAD), other, True)
    for key, base in (("jobs_commercial_high", "jobs_commercial_low"), ("jobs_office_high", "jobs_office_low")):
        if value := own.get(key):
            put(key, _spread(value, READING_SPREAD), "本存档实测", False)
        else:
            put(key, [v * f for v, f in zip(out[base]["value"], HIGH_OVER_LOW_JOBS)], "没有实测，按低层的倍数外推", True)
    # 按人口低、中、高三套排：低值配高占比（要的岗位多），高值配低占比。
    share = labor_share(snapshot)
    low, high = city_plan.LABOR_SHARE
    values = [share * f for f in reversed(READING_SPREAD)] if share else [high, (low + high) / 2, low]
    out["labor_share"] = {"value": [round(v, 3) for v in values], "extrapolated": not share,
                          "source": f"本快照现算 {share:.1%}" if share else other}
    return out


def land(snapshot: dict[str, Any], choices: dict[str, Any]) -> dict[str, Any] | None:
    """地的账（公顷）。缺地形返回 None。"""
    terrain = city_plan._usable_terrain(snapshot)
    if terrain is None:
        return None
    res, cell, origin = terrain["resolution"], float(terrain["cellSize"]), float(terrain["worldMin"])
    slope = _slope_grid([terrain["heights"][n * res:(n + 1) * res] for n in range(res)], cell)
    wet = [[terrain["waterDepths"][row * res + col] > city_plan.WATER_DEPTH_M for col in range(res)] for row in range(res)]
    cell_ha = cell * cell / 1e4
    missing: list[str] = []
    rich: dict[str, Any] = {}
    for kind in ("agriculture", "ore", "oil"):
        layer = city_plan._resource_layer(snapshot, kind)
        if layer is None:
            missing.append(f"缺{city_plan.RESOURCE_LABELS[kind]}图层，没有列出和扣除这类富集地")
        else:
            rich[kind] = layer[0]

    def centre(row: int, col: int) -> tuple[float, float]:
        return origin + (col + 0.5) * cell, origin + (row + 0.5) * cell

    def inside(p: tuple[float, float], rect: list[float]) -> bool:
        x0, z0, x1, z1 = city_plan._rect(rect)
        return x0 <= p[0] <= x1 and z0 <= p[1] <= z1

    totals = dict.fromkeys(("total", "water", "steep", "flat", "terrace"), 0.0)
    cut = {name: [0.0, 0.0] for name in ("市长要保留的地", "水边公共带", "留做开采的富集地")}
    usable, low_keep = [0.0, 0.0], 0.0  # [平地, 台地]
    rich_ha = dict.fromkeys(rich, 0.0)
    band = int(choices["waterfront_cells"])
    for row in range(res):
        for col in range(res):
            totals["total"] += cell_ha
            if wet[row][col]:
                totals["water"] += cell_ha
                continue
            steep = slope[row][col] or 0.0
            if steep > TERRACE_SLOPE_PCT:
                totals["steep"] += cell_ha
                continue
            grade = 0 if steep <= CORE_SLOPE_PCT else 1
            totals[("flat", "terrace")[grade]] += cell_ha
            p = centre(row, col)
            found = [kind for kind, test in rich.items() if test(p)]
            for kind in found:
                rich_ha[kind] += cell_ha
            kept = next((k for k in choices["keeps"] if inside(p, k["rect"])), None)
            if kept and kept["kind"] != "low_density":
                cut["市长要保留的地"][grade] += cell_ha
            elif any(wet[r][c] for r in range(max(0, row - band), min(res, row + band + 1))
                     for c in range(max(0, col - band), min(res, col + band + 1))):
                cut["水边公共带"][grade] += cell_ha
            elif found and choices["keep_resources"]:
                cut["留做开采的富集地"][grade] += cell_ha
            elif kept and grade == 0:
                low_keep += cell_ha
            else:
                usable[grade] += cell_ha

    def take(name: str, ha: float) -> float:
        """从可建平地里扣；返回扣不够的公顷数。"""
        got = min(ha, usable[0])
        usable[0] -= got
        if got:
            cut[name] = [got, 0.0]
        return ha - got

    ruins = scenery(snapshot)
    if ruins is None:
        missing.append("缺建筑清单，没有扣地图遗迹占地")
    else:
        area = 0.0
        for item in ruins:
            lot = item.get("lotMeters") or {}
            area += (float(lot.get("width") or 0) + 2 * SCENERY_CLEAR_M) * (float(lot.get("depth") or 0) + 2 * SCENERY_CLEAR_M)
        take("地图遗迹和地标（含让开的 3 格）", area / 1e4)
    outside = outside_types(snapshot)
    if outside is None:
        missing.append("缺外部连接清单，机场和港口没有按连接预留")
    wanted = {}
    for key, needs in (("airport", "Air"), ("cargo_port", "Ship"), ("passenger_port", "Ship"), ("rail_freight", "Train")):
        wanted[key] = choices[key] if choices[key] is not None else bool((outside or {}).get(needs))
    short: dict[str, float] = {}
    reserved = dict(wanted)
    for key, name in (("airport", "机场"), ("cargo_port", "货运港"), ("passenger_port", "客运港"), ("rail_freight", "铁路货运站")):
        if wanted[key] and (lack := take(name, FACILITY_HA[key])) >= 0.5:
            short[name], reserved[key] = lack, False
    warnings = [] if not short else ["本图平地放不下这些设施：" + "、".join(f"{k}缺约 {v:.0f} 公顷" for k, v in short.items())
                                     + "。要另找地方或不建"]
    belt = usable[0] * BELT_SHARE
    take("污染和高速防护带（一半仍可放产业）", belt)
    tiles = _map_tiles(snapshot)
    return {"total_ha": totals["total"], "water_ha": totals["water"], "steep_ha": totals["steep"], "flat_ha": totals["flat"],
            "terrace_ha": totals["terrace"], "deductions": [{"item": k, "flat_ha": v[0], "terrace_ha": v[1]}
                                                            for k, v in cut.items() if any(v)],
            "usable_flat_ha": usable[0], "usable_terrace_ha": usable[1], "low_density_keep_ha": low_keep, "belt_ha": belt,
            "rich_ha": rich_ha, "facilities_reserved": reserved, "terrain_cell_m": cell,
            "unowned_tiles": None if tiles is None else sum(not t["owned"] for t in tiles), "missing": missing,
            "warnings": warnings}


def scenarios(ground: dict[str, Any], rates: dict[str, dict[str, Any]], residential: str) -> dict[str, Any]:
    """住的人和岗位配得上时的人口、岗位、户数，低、中、高成套给（按人口从小到大）。

    residential=low_mid 时平地住宅按中密、办公按低层算。breakdown 是中值那套的净地和密度；unmatched 是住得下但没有
    岗位配、没算进人口的人数；terrace_jobs_ha 是台地改放办公的净地公顷。
    """
    top, office = ("homes_medium", "jobs_office_low") if residential == "low_mid" else ("homes_high", "jobs_office_high")
    rows: list[dict[str, Any]] = []
    for i, share in enumerate(rates["labor_share"]["value"]):
        pph, industry = rates["persons_per_home"]["value"][i], rates["jobs_industrial"]["value"][i]
        dense, sparse = rates[top]["value"][i] * pph, rates["homes_low"]["value"][i] * pph
        white, low_white = rates[office]["value"][i], rates["jobs_office_low"]["value"][i]
        flat = ground["usable_flat_ha"] * NET_FLAT[i]
        job_land = flat * JOB_LAND_SHARE
        homes_land = flat - job_land
        belt_jobs_land = ground["belt_ha"] / 2 * NET_FLAT[i]
        terrace = ground["usable_terrace_ha"] * NET_TERRACE[i]
        kept = ground["low_density_keep_ha"] * NET_FLAT[i]
        jobs = (job_land + belt_jobs_land) * industry
        office_land = converted = 0.0
        people = homes_land * dense + sparse * (terrace + kept)
        short = share * people - jobs
        if short > 0:  # 岗位不够：高层住宅改办公，还不够拿台地放低层办公
            office_land = min(short / (white + share * dense), homes_land)
            homes_land -= office_land
            people, jobs = people - office_land * dense, jobs + office_land * white
            if (short := share * people - jobs) > 0:
                converted = min(short / (low_white + share * sparse), terrace)
                people, jobs = people - converted * sparse, jobs + converted * low_white
        else:  # 岗位富余：产业地改住宅
            moved = min(-short / (industry + share * dense), job_land)
            job_land, homes_land = job_land - moved, homes_land + moved
            people, jobs = people + moved * dense, jobs - moved * industry
        unmatched = max(0.0, people - jobs / share)
        people -= unmatched
        low_land = terrace - converted + kept
        job_total = job_land + belt_jobs_land + office_land + converted
        rows.append({"population": people, "jobs": jobs, "households": people / pph, "unmatched": unmatched,
                     "terrace_jobs_ha": converted,
                     "breakdown": {"net_flat_ha": round(flat), "net_terrace_ha": round(terrace),
                                   "dense_homes_ha": round(homes_land), "dense_persons_per_ha": round(dense),
                                   "low_homes_ha": round(low_land), "low_persons_per_ha": round(sparse),
                                   "job_land_ha": round(job_total),
                                   "jobs_per_ha": round(jobs / job_total) if job_total else 0}})
    rows.sort(key=lambda row: row["population"])
    out: dict[str, Any] = {key: [int(round(row[key], -2)) for row in rows]
                           for key in ("population", "jobs", "households", "unmatched")}
    out["terrace_jobs_ha"] = [round(row["terrace_jobs_ha"]) for row in rows]
    out["breakdown"] = rows[1]["breakdown"]
    return out


def snapshot_digest(snapshot: dict[str, Any]) -> str:
    text = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute(snapshot: dict[str, Any], choices: dict[str, Any] | None = None) -> dict[str, Any]:
    if why := not_ready(snapshot):
        raise ValueError(why)
    choices = {**DEFAULT_CHOICES, **(choices or {})}
    ident = identity_of(snapshot)
    out: dict[str, Any] = {"ok": False, "save_id": ident["save_id"], "synthetic": ident["synthetic"],
                           "revision": ident["revision"], "captured_at": snapshot.get("captured_at"),
                           "snapshot_sha256": snapshot_digest(snapshot), "computed_at": now_iso(), "choices": choices}
    ground = land(snapshot, choices)
    if ground is None:
        return {**out, "error": "DATA_MISSING: 快照缺地形高程或水深，算不了承载力", "missing": ["snapshot.terrain"]}
    rates = densities(snapshot)
    assumptions = [
        f"地形采样格 {ground['terrain_cell_m']:g} m，格内起伏看不出，可建面积偏乐观",
        f"净地率：平地 {NET_FLAT[0]}–{NET_FLAT[2]}，台地 {NET_TERRACE[0]}–{NET_TERRACE[2]}（道路、公建、公园合扣）",
        f"台地做低密住宅（平地岗位不够时才放低层办公）；平地 {JOB_LAND_SHARE:.0%} 给产业和生活服务，"
        f"防护带 {BELT_SHARE:.0%}（一半放产业）",
        "按全图地块都能买算" + (f"，现有 {ground['unowned_tiles']} 块未购" if ground["unowned_tiles"] else ""),
        "开采区、机场、港口自带的岗位没有计入",
    ]
    workers = rates["labor_share"]
    assumptions.append(f"劳动力占人口 {workers['value'][2]:.1%}–{workers['value'][0]:.1%}（{workers['source']}）；"
                       "人口低值配高占比，高值配低占比")
    assumptions += [f"{key}：{row['source']}" for key, row in rates.items() if row["extrapolated"] and key != "labor_share"]
    missing, warnings = ground.pop("missing"), ground.pop("warnings")
    if all(rates[key]["extrapolated"] for key in ("homes_low", "homes_medium", "homes_high")):
        missing.append("本存档没有实测，区间是外推（住宅密度全是借用的），误差很大"
                       + ("" if city_facts.sections(snapshot) else "；没读到区划和户数（city_facts）"))
    result = scenarios(ground, rates, choices["residential"])
    unmatched, converted = result.pop("unmatched"), result.pop("terrace_jobs_ha")
    if max(converted) > 0:
        warnings.append(f"本图平地配不平：台地要拿约 {min(converted)}–{max(converted)} 公顷放低层办公，岗位才配得上")
    if max(unmatched) > 0:
        warnings.append(f"本图配不平：岗位放不下，另有约 {min(unmatched) / 1e4:.1f}–{max(unmatched) / 1e4:.1f} 万人的住宅地"
                        "配不上岗位，没有算进人口")
    used = ("homes_medium", "jobs_office_low") if choices["residential"] == "low_mid" else ("homes_high", "jobs_office_high")
    extrapolated = [KINDS[key] for key in (*used, "homes_low") if rates[key]["extrapolated"]]
    rounded = {k: ({n: round(v) for n, v in val.items()} if k == "rich_ha" else
                   [{**d, "flat_ha": round(d["flat_ha"]), "terrace_ha": round(d["terrace_ha"])} for d in val]
                   if k == "deductions" else round(val) if isinstance(val, float) and k != "terrain_cell_m" else val)
               for k, val in ground.items()}
    rounded["deductions"].append({"item": "公建、道路、公园（按中值净地率）",
                                  "flat_ha": round(ground["usable_flat_ha"] * (1 - NET_FLAT[1])),
                                  "terrace_ha": round(ground["usable_terrace_ha"] * (1 - NET_TERRACE[1]))})
    return {**out, "ok": True, "land": rounded, "densities": rates, **result, "warnings": warnings,
            "extrapolated": extrapolated, "advice": TRIAL_HIGH_NOTE if KINDS["homes_high"] in extrapolated else None,
            "use": USE_NOTE, "assumptions": assumptions, "missing": missing, "performance": PERFORMANCE_NOTE}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按本图快照现算承载力（岗位配得上时最多能住多少人）", allow_abbrev=False)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--brief", help="市长意向书；按其中的取向扣地和选密度")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        choices = None
        if args.brief:
            import mayor_brief
            choices = mayor_brief.choices(load_json(args.brief))
        result = compute(load_json(args.snapshot), choices)
    except (OSError, ValueError, KeyError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json(result, args.out)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
