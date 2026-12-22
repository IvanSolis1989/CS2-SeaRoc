#!/usr/bin/env python3
"""city_facts.py — /city/facts 分区读数的对表、登记，以及盲区解除和体检接入。

候选桥的 /city/facts 返回游戏自己信息面板的数字。原来由人完成的核对包含两件事，解除盲区时
两件都要有着落：

  1. 数字读得准：人在游戏里对过一次表，按「游戏版本 + 桥接版本」登记；
  2. 数字好不好：由既有体检规则或本文件的 findings() 判断并报问题。

用法：
  python scripts/city_facts.py table   --input logs/snapshot/raw_latest.json [--section education ...] [--out 清单.md]
  python scripts/city_facts.py confirm --input logs/snapshot/raw_latest.json --section education --section garbage \\
      --checked-by 市长 --evidence <截图或填好的清单位置>

table 列出每个面板上应看到的数字，由人逐项比对；confirm 把一致的分区登记到
logs/city-facts-verification.json。登记后同版本快照的对应盲区输出 BRIDGE_OBSERVED，读数进入
体检规则。游戏或桥一更新，登记自动失效，盲区恢复人工核对。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, dump_json, load_json, now_iso  # noqa: E402

BLOCK = "city_facts"
SCHEMA_VERSION = 1
OBSERVED = "BRIDGE_OBSERVED"
REGISTRY_PATH = REPO_ROOT / "logs" / "city-facts-verification.json"
# 游戏界面的 Power 格式化函数：原始值 / 1e4 = MW。
POWER_UNITS_PER_MW = 10_000
# 阴天光伏折减，与 audit_city_systems 的双压校核一致。
CLOUDY_SOLAR_FACTOR = 0.75
# 冬季至少留两成余量，与手册 07 和 audit_city_systems 的 elec_reserve_min 一致。
WINTER_RESERVE = 0.20
NO_PANEL = "没有面板，按游戏代码计算"


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _at(data: Any, path: str) -> Any:
    for key in path.split("."):
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _mw(value: Any) -> float | None:
    return value / POWER_UNITS_PER_MW if _num(value) else None


def _truncated(value: Any) -> bool:
    return isinstance(value, dict) and bool(value.get("truncated"))


def _rows(value: Any) -> list[dict[str, Any]]:
    items = value.get("items") if isinstance(value, dict) else value
    return [r for r in items if isinstance(r, dict)] if isinstance(items, list) else []


def sections(snapshot: Any) -> dict[str, dict[str, Any]]:
    """快照里读取成功的分区：名称 -> data。读档后模拟还没跑够时计数可能是旧值，一律不采用。"""
    block = snapshot.get(BLOCK) if isinstance(snapshot, dict) else None
    if not isinstance(block, dict) or block.get("schemaVersion") != SCHEMA_VERSION or block.get("stalenessWarning"):
        return {}
    raw = block.get("sections")
    return {name: s["data"] for name, s in (raw.items() if isinstance(raw, dict) else ())
            if isinstance(s, dict) and s.get("ok") is True and isinstance(s.get("data"), dict)}


def validate_block(block: Any) -> list[str]:
    """快照契约检查；分区自身失败（ok=false）是允许的，只是不解除盲区。"""
    if not isinstance(block, dict):
        return [f"{BLOCK} must be object"]
    errors = []
    if block.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(f"{BLOCK}.schemaVersion must be {SCHEMA_VERSION} (got {block.get('schemaVersion')!r})")
    for key in ("gameVersion", "bridgeVersion"):
        if not isinstance(block.get(key), str) or not block[key].strip():
            errors.append(f"{BLOCK}.{key} must be non-empty string")
    raw = block.get("sections")
    if not isinstance(raw, dict):
        return errors + [f"{BLOCK}.sections must be object"]
    for name, section in raw.items():
        if not isinstance(section, dict) or type(section.get("ok")) is not bool:
            errors.append(f"{BLOCK}.sections.{name} must be object with boolean ok")
        elif section["ok"] and not isinstance(section.get("data"), dict):
            errors.append(f"{BLOCK}.sections.{name}.data must be object when ok")
    return errors


# ---------------------------------------------------------------- 登记

class RegistryError(ValueError):
    """登记文件存在但读不出来；按未登记处理，并把原因报给人。"""


def versions(snapshot: Any) -> tuple[str, str] | None:
    block = snapshot.get(BLOCK) if isinstance(snapshot, dict) else None
    if not isinstance(block, dict):
        return None
    pair = tuple(str(block.get(key) or "").strip() for key in ("gameVersion", "bridgeVersion"))
    return pair if all(pair) else None


def _registry(path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(path or REGISTRY_PATH)
    if not target.is_file():
        return []
    try:
        records = json.loads(target.read_text(encoding="utf-8"))["records"]
        if not all(isinstance(r["sections"], dict) for r in records):
            raise TypeError("sections 不是对象")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RegistryError(f"对表登记文件 {target} 无法读取（{exc}），移走后重新对表") from exc
    return records


def registry_error(path: Path | None = None) -> str | None:
    try:
        _registry(path)
    except RegistryError as exc:
        return str(exc)
    return None


def confirmed_sections(snapshot: Any, path: Path | None = None) -> set[str]:
    """当前快照的游戏与桥接版本下，人已经对过表的分区。"""
    current = versions(snapshot)
    if not current or registry_error(path):
        return set()
    return {name for r in _registry(path) if (r.get("game_version"), r.get("bridge_version")) == current
            for name in r["sections"]}


# 对表时必须非零的读数：都是 0 的空白地图对得上，也证明不了单位和口径。
_MUST_HAVE: dict[str, tuple[str, ...]] = {
    "climate": ("electricityMultiplierNow", "year.electricityMultiplierPeak", "averageSurfaceWind.speed"),
    "population": ("births", "deaths"),
    "electricity": ("production", "consumption"),
    "water": ("pumps.capacity", "outlets.capacity", "freshConsumption"),
    "garbage": ("accumulationRate", "processingRate"),
    "education": ("levels",),
    "healthcare": ("patientCapacity",),
    "safety": ("fire.engines",),
    "serviceCoverage": ("services",),
    "housing": ("total.homes", "total.households"),
    "workplaces": ("total", "filled"),
    "companies": ("bySector.commercial.companies",),
    "happiness": ("averageHappiness", "factors"),
    "trade": ("resources",),
    "naturalResources": ("resources",),
    "leisure": ("facilities",),
    "pollutionSources": ("topSources",),
    "roadTypes": ("types",),
}


def _nonzero(value: Any) -> bool:
    if isinstance(value, (list, dict)):
        return any(_num(v) and v != 0 for row in _rows(value) for v in row.values())
    return _num(value) and value != 0


def confirm(snapshot: dict[str, Any], names: list[str], *, checked_by: str, evidence: str,
            path: Path | None = None) -> dict[str, Any]:
    """登记市长比对一致的分区。checked_by 是核对人，evidence 是面板截图或记录的位置。"""
    if not checked_by.strip() or not evidence.strip():
        raise ValueError("登记必须写明核对人和证据位置")
    current, available = versions(snapshot), sections(snapshot)
    unknown = [n for n in names if n not in available]
    if not current or not names or unknown:
        raise ValueError(f"无法登记：版本={current}，未读到或未列出的分区={unknown or '（未指定分区）'}")
    if snapshot.get("synthetic") is not False:
        raise ValueError("只能用真机快照（synthetic=false）登记对表结果")
    target = Path(path or REGISTRY_PATH)
    records = _registry(target)
    shown: dict[str, dict[str, str]] = {}
    for name in names:
        shown[name] = {f"{r['panel']}｜{r['label']}": r["reading"] for r in comparison_table(snapshot, [name], path)}
        zero = [p for p in _MUST_HAVE.get(name, ()) if not _nonzero(_at(available[name], p))]
        if zero or not shown[name]:
            raise ValueError(f"{name} 的 {'、'.join(zero) or '读数'} 为 0 或没有内容，对上也说明不了口径。"
                             f"换一座这方面有实际数据的城市再对表")
    record = next((r for r in records if (r.get("game_version"), r.get("bridge_version")) == current), None)
    if record is None:
        record = {"game_version": current[0], "bridge_version": current[1], "sections": {}}
        records.append(record)
    for name in names:
        record["sections"][name] = {"confirmed_at": now_iso(), "save_id": snapshot.get("save_id"),
                                    "run_id": snapshot.get("run_id"), "frame": _at(snapshot, f"{BLOCK}.frameIndex"),
                                    "checked_by": checked_by.strip(), "evidence": evidence.strip(),
                                    "no_panel": sorted(p for p in _no_panel_paths() if p.split(".", 1)[0] == name),
                                    "readings": shown[name]}
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"schema_version": 1, "records": records}, handle, ensure_ascii=False, indent=2)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return record


# ---------------------------------------------------------------- 盲区 -> 分区证据

# 每项列出解除该盲区所需的分区和必须有值的字段。只收录引擎给出全部含义、且读数有规则判断好坏的
# 指标；v/c、高压环网、逐线日客流、货运 OD、用地多边形等引擎没有的内容不在此表，仍走人工核对。
METRIC_EVIDENCE: dict[str, tuple[str, ...]] = {
    "game_economy_mode_unlock_all": ("settings.unlimitedMoney", "settings.unlockAll"),
    "downwind_weather_temperature": ("climate.temperature", "climate.averageSurfaceWind.towardDegrees", "climate.season"),
    "winter_peak_solar_split": ("electricity.production", "electricity.consumption", "electricity.fulfilledConsumption",
                                "electricity.import", "electricity.export",
                                "electricity.producersByType.solar.nominalCapacity", "electricity.mixedSolarMax",
                                "electricity.destroyedPlants.capacity",
                                "climate.electricityMultiplierNow", "climate.year.electricityMultiplierPeak"),
    "water_intake_sewage_flow": ("water.pumps.capacity", "water.pumps.polluted", "water.pumps.items",
                                 "water.outlets.capacity", "water.outlets.items", "water.buildingsWithoutWater",
                                 "water.buildingsWithDirtyWater", "water.buildingsWithSewageBackup"),
    "garbage_processing_backlog": ("garbage.accumulationRate", "garbage.processingRate",
                                   "garbage.industrialOnlyProcessingRate", "garbage.landfill.stored",
                                   "garbage.landfill.capacity", "garbage.uncollected.buildingsOverWarning"),
    "education_capacity_enrollment": ("education.levels",),
    "births_deaths_counts": ("population.births", "population.deaths"),
    "company_rent_profit_complaints": ("companies.bySector", "housing.highRent.buildingsWithWarning"),
    "import_dependence_exact_share": ("trade.resources",),
    "wellbeing_factor_breakdown": ("happiness.averageHappiness", "happiness.factors"),
    "nonrenewable_remaining_depletion": ("naturalResources.resources",),
    "leisure_venue_capacity_visitors": ("leisure.facilities",),
    "service_actual_coverage_capacity": ("serviceCoverage.services", "healthcare.sick", "healthcare.patientCapacity",
                                         "healthcare.deathcare.waitingForTransport", "education.levels"),
    "building_occupancy_households": ("housing.total.homes", "housing.total.households", "housing.abandonedBuildings",
                                      "workplaces.total", "workplaces.filled"),
    "pollution_source_inventory": ("pollutionSources.topSources",),
    "highway_opening_exact_attributes": ("roadTypes.types", "roadTypes.unreadableSegments"),
}


def winter_supply(power: Any, climate: Any) -> dict[str, Any] | None:
    """冬季峰值（游戏自己的温度—用电曲线）与本地出力、净购电的关系，单位 MW；缺任一读数返回 None。"""
    now, peak = _at(climate, "electricityMultiplierNow"), _at(climate, "year.electricityMultiplierPeak")
    production, destroyed = _mw(_at(power, "production")), _mw(_at(power, "destroyedPlants.capacity"))
    consumption, solar_mixed = _mw(_at(power, "consumption")), _mw(_at(power, "mixedSolarMax"))
    solar_now, solar_rated = (_mw(_at(power, f"producersByType.solar.{k}")) for k in ("capacity", "nominalCapacity"))
    if not (_num(now) and _num(peak) and now > 0) or None in (production, destroyed, consumption, solar_mixed,
                                                              solar_now, solar_rated):
        return None
    # 面板仍把被毁电厂按被毁前的能力计入发电；风光混合电站分不开，按光伏可能占的最大值扣。
    non_solar = max(0.0, production - destroyed - solar_now - solar_mixed)
    # 光伏按额定的阴天出力计，不用当前读数，白天和夜里采集的结论才一致。
    available = non_solar + solar_rated * CLOUDY_SOLAR_FACTOR
    demand = consumption * peak / now
    gap = demand - available
    net_import = (_mw(_at(power, "import")) or 0.0) - (_mw(_at(power, "export")) or 0.0)
    backed = gap > 0 and net_import > 0 and _at(power, "fulfilledConsumption") == _at(power, "consumption")
    enough = available + net_import >= demand * (1 + WINTER_RESERVE)
    return {"demand": demand, "available": available, "non_solar": non_solar, "solar_rated": solar_rated,
            "net_import": net_import,
            # 夜里没有光伏；净购电仍按眼下送进来的量算。
            "night_gap": demand - non_solar - max(0.0, net_import) if solar_rated > 0 else 0.0,
            # 购电线路的上限读不到：加上眼下已经送进来的净购电还有两成余量，才算有保障。
            "import_backing": None if not backed else "proven" if enough else "unproven"}


def _winter_question(facts: dict[str, dict[str, Any]], _: Any) -> str | None:
    supply = winter_supply(facts.get("electricity"), facts.get("climate"))
    if supply is None or supply["import_backing"] == "unproven":
        return "冬季缺口靠当前净购电补不出两成余量，外部连接能不能送足读不到，请在电力视图核对线路容量"
    if supply["night_gap"] > 0:
        return (f"冬季夜间没有光伏，按峰值还差 {supply['night_gap']:.0f} MW，储能够不够撑一夜读不出来，"
                "请核对电池面板的容量和放电能力")
    return None


def _water_question(facts: dict[str, dict[str, Any]], _: Any) -> str | None:
    """取水口是否在排污口上游，要看整条水系的走向，单点流向推不出来，只要两者都有就留给人看。"""
    pumps = [p for p in _rows(_at(facts, "water.pumps.items")) if p.get("source") in ("surface", "both")]
    outfalls = [o for o in _rows(_at(facts, "water.outlets.items")) if isinstance(o.get("outfallPosition"), dict)]
    if not pumps or not outfalls:
        return None
    pairs = [(math.hypot(p["intakePosition"]["x"] - o["outfallPosition"]["x"],
                         p["intakePosition"]["z"] - o["outfallPosition"]["z"]), p, o)
             for p in pumps if isinstance(p.get("intakePosition"), dict) for o in outfalls]
    hint = ""
    if pairs:
        distance, pump, outlet = min(pairs, key=lambda pair: pair[0])
        toward = outlet.get("flowTowardDegrees")
        hint = (f"最近的一对相距 {distance:.0f} m：取水口 {_place({**pump, 'position': pump['intakePosition']})}，"
                f"排污口 {_place({**outlet, 'position': outlet['outfallPosition']})}，"
                f"排污口处水流朝 {toward if _num(toward) else '未知'} 度（0 北，90 东）")
    return f"请在水务视图核对地表取水口都在排污口上游。{hint}"


def _road_question(facts: dict[str, dict[str, Any]], snapshot: Any) -> str | None:
    known = {str(t.get("prefab")) for t in _rows(_at(facts, "roadTypes.types"))}
    odd = [r for r in _rows(_at(snapshot, "road_graph.roads"))
           if str(r.get("prefab")) not in known and not r.get("partOfBuilding")]
    if odd or _at(facts, "roadTypes.unreadableSegments"):
        return "有路段还没生成车道数据，高速开口判断不完整，请重新采集或人工核对"
    return None


# 读数齐全也未必能下结论的指标：返回还需要人回答的问题。
_OPEN_QUESTIONS: dict[str, Callable[[dict[str, dict[str, Any]], Any], str | None]] = {
    "water_intake_sewage_flow": _water_question,
    "winter_peak_solar_split": _winter_question,
    "highway_opening_exact_attributes": _road_question,
}


def _summary(value: Any) -> Any:
    """列表和带 items 的列表对象只留条数，证据里不塞整份明细。"""
    if isinstance(value, list):
        return {"rows": len(value)}
    if isinstance(value, dict) and "items" in value:
        return {k: value.get(k) for k in ("totalMatches", "returned", "truncated")}
    return value


def _reading(facts: dict[str, dict[str, Any]], metric: str) -> dict[str, Any] | None:
    evidence = {}
    for path in METRIC_EVIDENCE[metric]:
        value = _at(facts, path)
        if value is None or _truncated(value):
            return None
        evidence[path] = _summary(value)
    return evidence


def observe(snapshot: Any, path: Path | None = None) -> dict[str, dict[str, Any]]:
    """每个能由本轮读数回答的盲区：证据、所需分区、是否已对过表、是否还有读数答不了的问题。"""
    facts = sections(snapshot)
    if not facts:
        return {}
    done = confirmed_sections(snapshot, path)
    out = {}
    for metric, paths in METRIC_EVIDENCE.items():
        evidence = _reading(facts, metric)
        if evidence is not None:
            needed = sorted({p.split(".", 1)[0] for p in paths})
            question = _OPEN_QUESTIONS.get(metric)
            out[metric] = {"evidence": evidence, "sections": needed,
                           "derived_inputs": [p for p in paths if p in _no_panel_paths()],
                           "unconfirmed_sections": [n for n in needed if n not in done],
                           "open_question": question(facts, snapshot) if question else None}
    return out


def apply_observation(entry: dict[str, Any], observed: dict[str, dict[str, Any]], unobservable: str) -> dict[str, Any]:
    """把桥接读数写进一条盲区记录。没对过表或读数答不了的，只附读数，状态不变。"""
    reading = observed.get(str(entry.get("metric")))
    if reading is None or entry.get("status") != unobservable:
        return entry
    entry["bridge_reading"] = reading["evidence"]
    if reading["unconfirmed_sections"]:
        entry["bridge_unconfirmed_sections"] = reading["unconfirmed_sections"]
        entry["manual_check_hint"] = (
            f"桥已读到这些数字。用 city_facts.py table 与游戏面板对一次表，再登记分区 "
            f"{'、'.join(reading['unconfirmed_sections'])}，同版本以后不必再逐项确认。")
    elif reading["open_question"]:
        entry["manual_check_hint"] = reading["open_question"]
    else:
        entry["status"] = OBSERVED
        entry["confirmed_by"] = f"{BLOCK}:{','.join(reading['sections'])}"
        if reading["derived_inputs"]:
            entry["derived_inputs"] = reading["derived_inputs"]  # 没有面板可比，按游戏代码计算
        entry.pop("manual_check_hint", None)
    return entry


# ---------------------------------------------------------------- 读数好坏

def _widespread(buildings: int) -> int:
    """影响面门槛：全城建筑的 1%，至少 5 栋。零星几栋是局部接管问题。"""
    return max(5, math.ceil(buildings * 0.01))


def _garbage_state(garbage: dict[str, Any], buildings: int) -> dict[str, Any] | None:
    produced, processed, industrial_only = (garbage.get(k) for k in (
        "accumulationRate", "processingRate", "industrialOnlyProcessingRate"))
    if not (_num(produced) and _num(processed) and _num(industrial_only)):
        return None
    over = _at(garbage, "uncollected.buildingsOverWarning") or 0
    # 危废场的车只收工业垃圾。产生量没有分类，大面积积压才说明普通垃圾处理不过来。
    if over >= _widespread(buildings):
        processed -= industrial_only
    stored, capacity = _at(garbage, "landfill.stored"), _at(garbage, "landfill.capacity")
    room = max(0, capacity - stored) if _num(stored) and _num(capacity) else 0
    growth = produced - processed
    months = room / growth if growth > 0 else None
    room_months = room / produced if produced > 0 else None
    return {"produced": produced, "processed": processed, "over_warning": over, "landfill_months_left": months,
            "landfill_room_months": room_months,
            # 填埋余量不足时才拿处理能力算负载；一座处理设施都没有时没有负载率可言。
            "load_applies": processed > 0 and room_months is not None and room_months < 3,
            # 刚有几户人家时处理能力总是 0；垃圾真正大面积堆起来才算溢流。
            "overflow": months is not None and months < 1 and over >= _widespread(buildings),
            "uncollected_severity": ("critical" if over >= max(20, buildings * 0.1)
                                     else "high" if over >= _widespread(buildings) else "medium")}


def findings(facts: dict[str, dict[str, Any]], buildings: int) -> list[dict[str, Any]]:
    """既有体检规则没覆盖的读数在这里判断，替代原来由人看面板下的结论。"""
    out: list[dict[str, Any]] = []
    wide = _widespread(buildings)

    def add(code: str, severity: str, detail: str, entities: dict[str, Any], fix: str) -> None:
        out.append({"code": code, "severity": severity, "detail": detail, "entities": entities, "fix": fix})

    for path, code, what, fix in (
            ("water.buildingsWithDirtyWater", "WATER_CONTAMINATED", "喝到超过污染上限的水",
             "停用或迁移受污染的取水口，再核对上游排污口和地面污染"),
            ("water.buildingsWithSewageBackup", "SEWAGE_BACKUP", "污水排不出去", "核对排污能力和管网接通"),
            ("water.buildingsWithoutWater", "WATER_SERVICE_GAP", "缺水", "核对供水能力和管网接通")):
        count = _at(facts, path)
        if _num(count) and count > 0:
            add(code, "critical" if count >= wide else "high", f"{count} 栋建筑{what}",
                {"buildings": count, "city_buildings": buildings}, fix)
    polluted = _at(facts, "water.pumps.polluted")
    if _num(polluted) and polluted > 0:
        add("WATER_PUMP_POLLUTED", "critical", f"{polluted} 座泵站取水超过污染上限", {"pumps": polluted},
            "迁移取水口或先治理水源，避免脏水入网")

    sick, beds = _at(facts, "healthcare.sick"), _at(facts, "healthcare.patientCapacity")
    if _num(sick) and _num(beds) and sick > beds:
        add("HEALTHCARE_BED_SHORTAGE", "high", f"患病市民 {sick} 人 > 床位 {beds}", {"sick": sick, "beds": beds},
            "按病人分布补建诊所或医院，并核对污染与供水是否致病")
    waiting = _at(facts, "healthcare.deathcare.waitingForTransport")
    if _num(waiting) and waiting >= wide:
        add("DEATHCARE_BACKLOG", "high", f"{waiting} 具遗体等待接运", {"waiting": waiting}, "补殡葬设施和灵车，核对道路可达")
    for row in _rows(_at(facts, "serviceCoverage.services")):
        name, homes, share = row.get("service"), row.get("residentialBuildings"), row.get("coveredPercent")
        if name in ("Healthcare", "Education", "FireRescue", "Police", "Park") and _num(homes) and homes >= 20 \
                and _num(share) and share < 50:
            essential = name in ("Healthcare", "Education") and share == 0 and homes >= 100
            add("SERVICE_COVERAGE_LOW", "critical" if essential else "high",
                f"{name} 只覆盖 {share}% 的住宅楼（{row.get('coveredBuildings')} / {homes}）",
                {"service": name, "covered_pct": share, "residential_buildings": homes}, "在未覆盖的住宅集中处补点")

    for sector, data in (_at(facts, "companies.bySector") or {}).items():
        count, losing = _at(data, "companies"), _at(data, "unprofitablePercent")
        if _num(count) and count >= 10 and _num(losing) and losing >= 50:
            add("COMPANY_LOSSES", "high", f"{sector} 有 {losing}% 的企业亏损", {"sector": sector, "companies": count},
                "核对税率、原料与顾客来源、用工和租金")
    abandoned, homes, occupancy = (_at(facts, f"housing.{p}") for p in (
        "abandonedBuildings", "total.homes", "total.occupancyPercent"))
    if _num(abandoned) and abandoned >= wide:
        add("ABANDONED_HOUSING", "high", f"{abandoned} 栋住宅被弃置", {"buildings": abandoned}, "先查断供、污染和高租金，再拆除重建")
    if _num(homes) and homes >= 100 and _num(occupancy) and occupancy < 70:
        add("HOUSING_VACANCY", "medium", f"住宅入住率 {occupancy}%", {"homes": homes}, "暂停新增住宅分区，核对需求与通勤")
    jobs, filled = _at(facts, "workplaces.total"), _at(facts, "workplaces.filledPercent")
    if _num(jobs) and jobs >= 100 and _num(filled) and filled < 70:
        add("JOBS_UNFILLED", "medium", f"岗位在岗率 {filled}%", {"workplaces": jobs}, "核对学历结构与通勤，暂停新增产业分区")

    for row in _rows(_at(facts, "naturalResources.resources")):
        name, left = row.get("resource"), row.get("remainingPercent")
        if name in ("fertility", "fish", "groundWater") and _num(left) and left < 30:
            add("RENEWABLE_RESOURCE_LOW", "medium", f"已购地块内 {name} 只剩 {left}%", {"resource": name, "remaining_pct": left},
                "降低开采或抽取强度，等待恢复")
        available, dirty = row.get("available"), row.get("polluted")
        if name == "groundWater" and _num(available) and available > 0 and _num(dirty) and dirty >= available * 0.05:
            add("GROUNDWATER_POLLUTED", "high", f"已购地块内 {dirty / available * 100:.0f}% 的地下水受污染",
                {"polluted": dirty, "available": available}, "污染源迁离含水层，泵站改用地表水或迁址")

    garbage = _garbage_state(facts.get("garbage") or {}, buildings)
    months = garbage and garbage["landfill_months_left"]
    if months is not None and months < 3 and not garbage["overflow"]:
        add("GARBAGE_CAPACITY_SHORT", "high", f"垃圾处理能力低于产生量，填埋余量只够 {months:.1f} 个月",
            {"months_left": round(months, 1)}, "下一张工单就补填埋或处理设施，别等垃圾堆起来")
    return out


# ---------------------------------------------------------------- 读数 -> 体检输入

_POLLUTER_KINDS = (  # 市政设施按预制体名的单词细分；顺序即优先级
    ("landfill", "landfill"), ("incinerat", "incinerator"), ("recycl", "recycling"), ("sewage", "sewage"),
    ("wastewater", "sewage"), ("wind", "wind_turbine"), ("power", "power_plant"), ("coal", "power_plant"),
    ("harbor", "port"), ("port", "port"), ("cargo", "freight"),
)


def _polluter_kind(row: dict[str, Any]) -> str | None:
    if row.get("category") == "industrial":
        return "industry"
    if row.get("category") in ("cityService", "cityServiceUpgrade", "other"):
        # 按单词开头匹配，Transport 和 Airport 不算港口。
        words = [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", str(row.get("prefab") or ""))]
        kind = next((kind for key, kind in _POLLUTER_KINDS if any(w.startswith(key) for w in words)), None)
        # 只有噪声又认不出类别的（公园、学校等）不按工业污染源退界。
        return kind or ("industry" if (row.get("ground") or 0) > 0 or (row.get("air") or 0) > 0 else None)
    return None


def _entity_id(prefix: str, row: dict[str, Any]) -> str:
    entity = row.get("entity") or {}
    return f"{prefix}:{entity.get('index')}:{entity.get('version')}"


def _local_wind(climate: dict[str, Any], x: float, z: float) -> float | None:
    """污染源所在地的风吹向；最近的格子没有数据或风太弱时返回 None，由规则按风向未知处理。"""
    cells = [c for c in _rows(climate.get("windGrid")) if _num(c.get("x")) and _num(c.get("z"))]
    if not cells:
        return None
    wind = min(cells, key=lambda c: math.hypot(c["x"] - x, c["z"] - z)).get("wind") or {}
    speed, prevailing = wind.get("speed"), _at(climate, "prevailingWind.speed")
    if not _num(speed) or not _num(prevailing) or speed < prevailing * 0.1:
        return None
    return wind.get("towardDegrees")


def _apply_climate(view: dict[str, Any], climate: dict[str, Any]) -> None:
    view["temperature_c"] = climate.get("temperature")
    view["season"] = climate.get("season")
    # 污染随地表风飘移；prevailingWind 只是地图边界的来风，山谷里会偏。
    toward = _at(climate, "averageSurfaceWind.towardDegrees")
    if _num(toward):
        # 体检脚本的 downwind_deg 与桥同约定：0 = +z，90 = +x，指向污染飘去的方向。
        view["wind"] = {"downwind_deg": toward, "source": BLOCK}


def _apply_electricity(view: dict[str, Any], power: dict[str, Any], climate: dict[str, Any] | None) -> None:
    el, util = view["electricity"], view["utilities"]["electricity"]
    supply = winter_supply(power, climate)
    if supply:
        for target, key in ((el, "capacity_mw"), (el, "generation_mw"), (util, "capacity_mw"), (util, "production_mw")):
            target[key] = supply["available"]
        el.update(solar_capacity_mw=supply["solar_rated"], non_solar_capacity_mw=supply["non_solar"],
                  winter_peak_demand_mw=supply["demand"], winter_peak_basis="game_temperature_curve",
                  winter_import_backing=supply["import_backing"], winter_net_import_mw=supply["net_import"],
                  winter_night_gap_mw=supply["night_gap"],
                  battery_capacity_mwh=_mw(power.get("batteryCapacity")))
    items = _at(power, "transformers.items")
    if items is not None and not _truncated(items):
        el["substations"] = [
            {"id": _entity_id("transformer", row), "load_mw": _mw(row.get("throughput")),
             "capacity_mw": _mw(row.get("capacity")), "bottleneck": row.get("bottleneck") is True,
             "steps_down": row.get("stepsDown")}
            for row in _rows(items) if _num(row.get("throughput")) and _num(row.get("capacity"))]
        el["substations_measured"] = True
        view["infrastructure"]["substations"] = _at(power, "transformers.count")


def _apply_water(view: dict[str, Any], water: dict[str, Any]) -> None:
    """改用在役泵站和排污口的合计：面板数含已毁设施，且没有泵站时排污能力恒为 0。"""
    for key, group in (("water", "pumps"), ("sewage", "outlets")):
        capacity = _at(water, f"{group}.capacity")
        if _num(capacity) and key in view["utilities"]:
            view["utilities"][key]["capacity"] = capacity
    # 本地缺口由外部管道足额补上时，能力不足不等于停水；本地够用时的零星外购不算。
    for key, side, net in (("water", "fresh", (water.get("freshImport") or 0) - (water.get("freshExport") or 0)),
                           ("sewage", "sewage", water.get("sewageExport") or 0)):
        wanted, utility = water.get(f"{side}Consumption"), view["utilities"].get(key)
        if utility and _num(wanted) and _num(utility.get("capacity")):
            utility["served_by_outside"] = (0 < wanted - utility["capacity"] <= net
                                            and water.get(f"{side}FulfilledConsumption") == wanted)
    pumps = _at(water, "pumps.items")
    if pumps is not None and not _truncated(pumps):
        # 用真实取水点代替按名字猜的取水口。
        intakes = [(p, p.get("intakePosition") or p.get("position")) for p in _rows(pumps)
                   if p.get("source") in ("ground", "surface", "both")]
        view["receptors"] = [r for r in view["receptors"] if r.get("kind") != "water_intake"] + [
            {"id": _entity_id("pump", p), "kind": "water_intake", "x": at["x"], "z": at["z"], "prefab": p.get("prefab")}
            for p, at in intakes if isinstance(at, dict)]


def _apply_education(view: dict[str, Any], education: dict[str, Any]) -> None:
    names = {"elementary": "elementary", "highSchool": "high_school", "college": "college", "university": "university"}
    levels = {}
    for row in _rows(education.get("levels")):
        key = names.get(str(row.get("level")))
        if key and _num(row.get("capacity")) and _num(row.get("students")):
            levels[key] = {"capacity": row["capacity"], "students": row["students"], "eligible": row.get("eligible"),
                           "provenance": OBSERVED}
    if levels:
        view["education"] = levels


def _apply_garbage(view: dict[str, Any], garbage: dict[str, Any], buildings: int) -> None:
    state = _garbage_state(garbage, buildings)
    if state is None:
        return
    if state["overflow"] or state["load_applies"]:
        view["utilities"]["garbage"] = {"consumption": state["produced"], "capacity": state["processed"],
                                        "unit": "kg/month"}
    view["garbage_backlog"] = {
        "uncollected_tons": (_at(garbage, "uncollected.total") or 0) / 1000.0,
        "buildings_over_warning": state["over_warning"], "uncollected_severity": state["uncollected_severity"],
        "landfill_months_left": state["landfill_months_left"], "landfill_room_months": state["landfill_room_months"],
        "overflow": state["overflow"],
    }


def _apply_resources(view: dict[str, Any], natural: dict[str, Any]) -> None:
    found = {str(r.get("resource")): r for r in _rows(natural.get("resources"))}
    deposits = {key: {"remaining_pct": found[key]["remainingPercent"]} for key in ("ore", "oil")
                if _num((found.get(key) or {}).get("remainingPercent"))}
    view["resources"] = {**(view.get("resources") or {}), **deposits}


def _apply_openings(view: dict[str, Any], road_types: dict[str, Any]) -> None:
    """高速与普通道路共用的节点就是开口；用引擎的高速标志判断，不看预制体名字。"""
    highway = {str(t.get("prefab")): bool(t.get("isHighway")) for t in _rows(road_types.get("types"))}
    # 建筑自带的内部路不在分区里，也不是高速开口。
    edges = [e for e in view.get("edges") or [] if str(e.get("prefab")) in highway or not e.get("part_of_building")]
    nodes = {n["id"]: n for n in view.get("nodes") or []}
    if not edges or any(str(e.get("prefab")) not in highway for e in edges):
        return
    touching: dict[str, set[bool]] = {}
    for edge in edges:
        for node in (edge["from"], edge["to"]):
            touching.setdefault(node, set()).add(highway[str(edge["prefab"])])
    view["highway_openings"] = [
        {"id": node, "x": nodes[node]["x"], "z": nodes[node]["z"], "class": "expressway", "corridor": "highway",
         "derived_from": "engine_highway_flag", "curve_geometry_verified": True}
        for node, kinds in touching.items() if len(kinds) == 2 and _num(nodes.get(node, {}).get("x"))]


def apply(view: dict[str, Any], snapshot: Any, path: Path | None = None) -> None:
    """把对过表的分区写进归一化视图的既有输入位，交给体检规则判断。"""
    done = confirmed_sections(snapshot, path)
    facts = {name: data for name, data in sections(snapshot).items() if name in done}
    if not facts:
        return
    buildings = len(view.get("buildings") or [])
    view["bridge_findings"] = findings(facts, buildings)
    if "climate" in facts:
        _apply_climate(view, facts["climate"])
    if "electricity" in facts:
        _apply_electricity(view, facts["electricity"], facts.get("climate"))
    if "water" in facts:
        _apply_water(view, facts["water"])
    if "education" in facts:
        _apply_education(view, facts["education"])
    if "garbage" in facts:
        _apply_garbage(view, facts["garbage"], buildings)
    if "population" in facts:
        view["demographics"].update({k: facts["population"].get(k) for k in ("births", "deaths")})
    if "naturalResources" in facts:
        _apply_resources(view, facts["naturalResources"])
    if "roadTypes" in facts:
        _apply_openings(view, facts["roadTypes"])
    # 残缺的污染源清单会让漏掉的源附近显得安全，截断时不写入。
    if "pollutionSources" in facts and not _truncated(facts["pollutionSources"].get("topSources")):
        view["pollution_sources"] = [
            {"id": _entity_id("polluter", row), "kind": _polluter_kind(row), "x": row["position"]["x"],
             "z": row["position"]["z"], "noise_only": not ((row.get("ground") or 0) > 0 or (row.get("air") or 0) > 0),
             **({"downwind_deg": _local_wind(facts["climate"], row["position"]["x"], row["position"]["z"])}
                if "climate" in facts else {})}
            for row in _rows(facts["pollutionSources"].get("topSources"))
            if _polluter_kind(row) and isinstance(row.get("position"), dict)]
    if "happiness" in facts:
        view["wellbeing"] = {str(r.get("factor")): r.get("value") for r in _rows(facts["happiness"].get("factors"))}
    if "trade" in facts:
        view["imports"] = [{"resource": r.get("resource"), "import_share": r["importSharePercent"] / 100.0,
                            "derived": True}
                           for r in _rows(facts["trade"].get("resources")) if _num(r.get("importSharePercent"))]
    if "leisure" in facts:
        view["leisure"] = {"venues": [
            {"id": _entity_id("venue", r), "name": r.get("prefab"), "capacity": r.get("capacity"),
             "visitors": r.get("visitors")}
            for r in _rows(facts["leisure"].get("facilities")) if _num(r.get("capacity")) and r["capacity"] > 0]}
    share = _at(facts, "housing.highRent.sharePercent")
    if _num(share):
        # 分母是可能亮高租金图标的多户住宅，大城市零星几个图标不算风险。
        view["micro"]["high_rent_pct"] = share


# ---------------------------------------------------------------- 对表

def _no_panel_paths() -> set[str]:
    return {f"{section}.{path}" for section, panel, _, path, _ in _table_rows() if panel == NO_PANEL}


def _table_rows() -> list[tuple[str, str, str, str, Callable[[Any], str]]]:
    """规则和盲区用到的每个字段都要有一行，否则人对过的是别的数字。"""
    plain = lambda v: f"{v:,}" if isinstance(v, int) else str(v)  # noqa: E731
    mw = lambda v: f"{v / POWER_UNITS_PER_MW:,.2f} MW"  # noqa: E731
    tons = lambda v: f"{v / 1000:,.2f} t"  # noqa: E731
    pct = lambda v: f"{v}%"  # noqa: E731
    derived = NO_PANEL
    icons = "数地图上的提示图标"
    return [
        ("settings", "选项或资金栏", "无限资金", "unlimitedMoney", plain),
        ("settings", "选项", "全部解锁", "unlockAll", plain),
        ("climate", "天气", "当前温度（°C）", "temperature", plain),
        ("climate", "天气", "季节", "season", plain),
        ("climate", "空气污染信息视图的风向箭头", "全图平均地表风吹向（0 北，90 东）", "averageSurfaceWind.towardDegrees", plain),
        ("climate", derived, "当前温度下的用电倍率", "electricityMultiplierNow", plain),
        ("climate", derived, "全年最高用电倍率", "year.electricityMultiplierPeak", plain),
        ("population", "人口信息视图", "出生", "births", plain),
        ("population", "人口信息视图", "死亡", "deaths", plain),
        ("population", "人口信息视图", "迁入", "movedIn", plain),
        ("population", "人口信息视图", "迁出", "movedAway", plain),
        ("electricity", "电力信息视图", "发电（含已毁电厂的旧值）", "production", mw),
        ("electricity", "电力信息视图", "用电", "consumption", mw),
        ("electricity", "电力信息视图", "实际供上的用电", "fulfilledConsumption", mw),
        ("electricity", "电力信息视图", "购电", "import", mw),
        ("electricity", "电力信息视图", "售电", "export", mw),
        ("electricity", "已毁未拆电厂的面板合计", "已毁电厂能力", "destroyedPlants.capacity", mw),
        ("electricity", "各光伏电站面板额定合计", "光伏额定", "producersByType.solar.nominalCapacity", mw),
        ("electricity", "带光伏升级的风机额定光伏合计", "混合电站光伏上限", "mixedSolarMax", mw),
        ("water", "水务信息视图", "供水能力（含已毁泵站的旧值）", "freshCapacity", plain),
        ("water", "水务信息视图", "用水量", "freshConsumption", plain),
        ("water", "水务信息视图", "排污能力（含已毁设施的旧值）", "sewageCapacity", plain),
        ("water", "水务信息视图", "污水量", "sewageConsumption", plain),
        ("water", "供水能力减去已毁泵站", "在役泵站能力", "pumps.capacity", plain),
        ("water", "排污能力减去已毁设施", "在役排污能力", "outlets.capacity", plain),
        ("water", "泵站面板的水质", "取水超标的泵站", "pumps.polluted", plain),
        ("water", icons, "缺水的楼", "buildingsWithoutWater", plain),
        ("water", icons, "脏水的楼", "buildingsWithDirtyWater", plain),
        ("water", icons, "污水倒灌的楼", "buildingsWithSewageBackup", plain),
        ("garbage", "垃圾信息视图", "每月产生量", "accumulationRate", tons),
        ("garbage", "垃圾信息视图", "每月处理能力", "processingRate", tons),
        ("garbage", "危废处理场面板合计", "其中只收工业垃圾的能力", "industrialOnlyProcessingRate", tons),
        ("garbage", "垃圾信息视图", "填埋已用", "landfill.stored", tons),
        ("garbage", "垃圾信息视图", "填埋容量", "landfill.capacity", tons),
        ("garbage", icons, "垃圾积压的楼", "uncollected.buildingsOverWarning", plain),
        ("healthcare", "医疗信息视图", "患病市民", "sick", plain),
        ("healthcare", "医疗信息视图", "住院", "patients", plain),
        ("healthcare", "医疗信息视图", "床位", "patientCapacity", plain),
        ("healthcare", "医疗信息视图", "墓地占用", "deathcare.cemeteryStored", plain),
        ("healthcare", icons, "等待灵车的遗体", "deathcare.waitingForTransport", plain),
        ("safety", "警务信息视图", "在押", "police.arrested", plain),
        ("safety", "警务信息视图", "拘留容量", "police.jailCapacity", plain),
        ("safety", "各消防站面板合计", "消防车", "fire.engines", plain),
        ("safety", "灾害信息视图", "避难容量", "shelters.capacity", plain),
        ("housing", "没有全城面板：抽查片区或建筑面板的住户数", "住宅套数", "total.homes", plain),
        ("housing", "没有全城面板：抽查片区或建筑面板的住户数", "入住户数", "total.households", plain),
        ("housing", icons, "高租金的住宅楼", "highRent.buildingsWithWarning", plain),
        ("housing", icons, "弃置的住宅楼", "abandonedBuildings", plain),
        ("workplaces", "就业信息视图", "岗位", "total", plain),
        ("workplaces", "就业信息视图", "在岗", "filled", plain),
        ("happiness", "幸福度提示框", "平均幸福度", "averageHappiness", plain),
        ("leisure", "旅游信息视图", "吸引力", "attractiveness", plain),
        ("parking", "道路信息视图（只有占用条，没有数字）", "停车占用", "usagePercent", pct),
        ("roadTypes", derived, "还没生成车道数据的路段", "unreadableSegments", plain),
    ]


def _place(row: dict[str, Any]) -> str:
    at = row.get("position") or {}
    return f"{row.get('prefab')}（x={at.get('x')}, z={at.get('z')}）"


def comparison_table(snapshot: Any, only: list[str] | None = None, path: Path | None = None) -> list[dict[str, Any]]:
    """逐项给出面板名、名称和读数，供人在游戏里比对。"""
    facts, done, rows = sections(snapshot), confirmed_sections(snapshot, path), []

    def add(section: str, panel: str, label: str, value: str) -> None:
        if not only or section in only:
            rows.append({"section": section, "panel": panel, "label": label, "reading": value,
                         "confirmed": section in done})

    for section, panel, label, field, show in _table_rows():
        value = _at(facts, f"{section}.{field}")
        if value is not None:
            add(section, panel, label, show(value))
    loaded = [t for t in _rows(_at(facts, "electricity.transformers.items")) if _num(t.get("loadPercent"))]
    for row in sorted(loaded, key=lambda t: -t["loadPercent"])[:3]:
        add("electricity", "选中该变电站", _place(row), f"负载 {row['loadPercent']}%")
    for row in _rows(_at(facts, "water.pumps.items"))[:3]:
        add("water", "选中该泵站", _place(row), f"水源 {row.get('source')} / 能力 {row.get('capacity')}")
    for row in _rows(_at(facts, "education.levels")):
        add("education", "教育信息视图", str(row.get("level")),
            f"在校 {row.get('students')} / 容量 {row.get('capacity')} / 预计就读需求 {row.get('eligible')}")
    for sector, data in (_at(facts, "companies.bySector") or {}).items():
        add("companies", "企业信息视图（盈利条）；亏损占比没有面板", sector,
            f"{_at(data, 'companies')} 家 / 平均盈利 {_at(data, 'averageProfitabilityPercent')}% / "
            f"亏损 {_at(data, 'unprofitablePercent')}%")
    for row in _rows(_at(facts, "naturalResources.resources")):
        add("naturalResources", "自然资源信息视图（地下水看水务视图）；剩余比例没有面板", str(row.get("resource")),
            f"可用 {row.get('availableWholeMap', row.get('available'))} / 剩余 {row.get('remainingPercent')}% / "
            f"受污染 {row.get('polluted', '—')}")
    for row in _rows(_at(facts, "leisure.facilities"))[:5]:
        add("leisure", "选中该建筑看访客", _place(row), f"{row.get('visitors')} / {row.get('capacity')}")
    for row in _rows(_at(facts, "transit.passengersByMode")):
        add("transit", "公共交通信息视图", str(row.get("mode")),
            f"市民 {row.get('citizensPerMonth')} / 游客 {row.get('touristsPerMonth')} 人次/月")
    for row in _rows(_at(facts, "happiness.factors"))[:10]:
        add("happiness", "幸福度提示框", str(row.get("factor")), f"{row.get('value')}")
    traded = _rows(_at(facts, "trade.resources"))
    for side, key in (("进口", "panelImportPercent"), ("出口", "panelExportPercent")):
        top = sorted((r for r in traded if _num(r.get(key)) and r[key] > 0), key=lambda r: -r[key])[:10]
        for row in top:
            extra = f"；占本城用量 {row.get('importSharePercent')}%（没有面板）" if side == "进口" else ""
            add("trade", f"外部连接信息视图（{side}前十）", str(row.get("resource")), f"占{side} {row[key]}%{extra}")
    for row in _rows(_at(facts, "pollutionSources.topSources"))[:5]:
        add("pollutionSources", "选中该建筑看污染", _place(row),
            f"地面 {row.get('ground')} / 空气 {row.get('air')} / 噪声 {row.get('noise')}")
    for row in _rows(_at(facts, "roadTypes.types"))[:8]:
        add("roadTypes", "没有面板：看路边限速牌和车道标线（北美主题牌面 25/30/35/45/55/65/70 对应 30/40/50/60/80/100/120）",
            str(row.get("prefab")),
            f"{row.get('carLanes')} 车道 / {row.get('speedLimitKmh')} km/h / 高速={row.get('isHighway')}")
    for row in _rows(_at(facts, "serviceCoverage.services")):
        add("serviceCoverage", "没有合计数字：抽查几栋住宅门前道路在该服务视图里的颜色", str(row.get("service")),
            f"{row.get('coveredBuildings')} / {row.get('residentialBuildings')} 栋住宅有覆盖")
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="/city/facts 读数对表与登记")
    sub = ap.add_subparsers(dest="command", required=True)
    for name, text in (("table", "列出要在游戏里比对的数字"), ("confirm", "登记已由人比对一致的分区")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--input", "-i", required=True, help="capture_snapshot.py 产出的快照")
        p.add_argument("--section", action="append", default=[], help="分区名，可重复；confirm 必填，不支持通配")
        if name == "table":
            p.add_argument("--out", help="另存一份 Markdown 对表清单，交给市长逐项填写")
        else:
            p.add_argument("--checked-by", required=True, help="核对人")
            p.add_argument("--evidence", required=True, help="面板截图或填好的对表清单的位置")
    args = ap.parse_args(argv)
    snapshot = load_json(args.input)
    stale = _at(snapshot, f"{BLOCK}.stalenessWarning")
    if stale:
        dump_json({"ok": False, "error": f"读档后模拟还没跑够，读数可能是旧值：{stale}",
                   "next": "在游戏里放开时间约 40 秒（1 倍速）再暂停，重新采集后对表"})
        return 2
    if args.command == "table":
        rows = comparison_table(snapshot, args.section)
        failed = {n: s.get("error") for n, s in (_at(snapshot, f"{BLOCK}.sections") or {}).items()
                  if isinstance(s, dict) and s.get("ok") is False}
        if args.out and rows:
            lines = ["| 分区 | 在哪里看 | 项目 | 桥的读数 | 面板读数 | 一致？ |", "|---|---|---|---|---|---|"]
            lines += [f"| {r['section']} | {r['panel']} | {r['label']} | {r['reading']} |  |  |" for r in rows]
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        dump_json({"ok": bool(rows), "versions": versions(snapshot), "rows": rows, "failed_sections": failed,
                   "registry_error": registry_error(),
                   "next": "逐项比对一致后：python scripts/city_facts.py confirm --input <同一快照> --section <分区> ... "
                           "--checked-by <核对人> --evidence <截图或清单位置>"
                   if rows else "快照里没有可对表的读数：旧桥没有 /city/facts，或分区读取失败"})
        return 0 if rows else 1
    try:
        record = confirm(snapshot, args.section, checked_by=args.checked_by, evidence=args.evidence)
    except ValueError as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json({"ok": True, "file": str(REGISTRY_PATH), "record": record})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
