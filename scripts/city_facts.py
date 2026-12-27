#!/usr/bin/env python3
"""city_facts.py — /city/facts 分区读数的对表、登记，以及盲区解除和体检接入。

候选桥的 /city/facts 返回游戏自己信息面板的数字。原来由人完成的核对包含两件事，解除盲区时
两件都要有着落：

  1. 数字读得准：人在游戏里对过一次表，按「游戏版本 + 桥接版本」登记；
  2. 数字好不好：由既有体检规则或本文件的 findings() 判断并报问题。

用法：
  python scripts/city_facts.py table   --input logs/snapshot/raw_latest.json [--section education ...] [--out 清单.md]
  python scripts/city_facts.py confirm --input logs/snapshot/raw_latest.json --section education --section garbage \\
      --checked-by 市长 --evidence <截图或填好的清单位置> [--explain "<不符的行名>=<理由>" ...]
  python scripts/city_facts.py reconcile     --input <快照> [--section ...] [--out 清单.md] --evidence-out <对账.json>
  python scripts/city_facts.py confirm-batch --input <快照> --check <对账.json> --checked-by 市长 [--section ...]

table 列出每个面板上应看到的数字，由人逐项比对；confirm 把一致的分区登记到
logs/city-facts-verification.json。登记后同版本快照的对应盲区输出 BRIDGE_OBSERVED，读数进入
体检规则。游戏或桥一更新，登记自动失效，盲区恢复人工核对。

reconcile 用快照里的 panel_readings（桥直接读到的界面绑定值）代替人逐项比对，只列出不符和取不到的
行；它从不登记。confirm-batch 由核对人署名，登记全部对上的分区。体检和盲区解除都不读 panel_readings。
“数图标”的行改和快照的 notifications 比：那是另一个端点直接数图标实体，和这里按计数器算的数互相独立。

两边都是 0 的不算对上：图标名写错时也是 0，单独标出来。

没有面板、游戏里也看不到的行，另有一份对照游戏源码的核对结论（city_facts_source.py），默认不影响登记，市长同意后才算数。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, dump_json, load_json, now_iso  # noqa: E402

BLOCK = "city_facts"
SCHEMA_VERSION = 1
PANEL_BLOCK = "panel_readings"
READINGS_BLOCK = "bridge_readings"
# 块里的子项 -> (/ping 能力名, 中文名)
BRIDGE_READINGS = {
    "companies": ("companies", "公司缺料缺客"),
    "road_condition": ("roadCondition", "路面磨损"),
    "service_vehicles": ("serviceVehicles", "服务车辆出勤"),
    "taxes_detail": ("taxDetail", "分项税率"),
}
# 下面三个门槛是本项目自定的初值，待市长确认。
COMPANY_PROBLEM_FLOOR = 5
ROAD_WEAR_SHARE = 0.10
ROAD_WEAR_FLOOR = 5
# 游戏覆盖读数低于这条线算差；住宅楼太少时不判。check_service_coverage 共用。
COVERAGE_LOW_PCT = 50
COVERAGE_LOW_MIN_HOMES = 20
PANEL_SCHEMA_VERSION = 1
OBSERVED = "BRIDGE_OBSERVED"
REGISTRY_PATH = REPO_ROOT / "logs" / "city-facts-verification.json"
# 游戏界面的 Power 格式化函数：原始值 / 1e4 = MW。
POWER_UNITS_PER_MW = 10_000
# 阴天光伏折减，与 audit_city_systems 的双压校核一致。
CLOUDY_SOLAR_FACTOR = 0.75
# 冬季至少留两成余量，与手册 07 和 audit_city_systems 的 elec_reserve_min 一致。
WINTER_RESERVE = 0.20
NO_PANEL = "没有面板，按游戏代码计算"


def _source() -> Any:
    """源码核对模块，用到时才引入：权限钩子经 source_contract 引用本文件，多一个必需文件，缺了就会锁死会话。"""
    import city_facts_source
    return city_facts_source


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
    return _validate(block, BLOCK, SCHEMA_VERSION, "sections", "data")


def validate_panel_block(block: Any) -> list[str]:
    errors = _validate(block, PANEL_BLOCK, PANEL_SCHEMA_VERSION, "views", "values")
    if isinstance(block, dict) and not isinstance(block.get("resourceIds"), dict):
        errors.append(f"{PANEL_BLOCK}.resourceIds must be object")
    return errors


def _validate(block: Any, label: str, version: int, group: str, payload: str) -> list[str]:
    if not isinstance(block, dict):
        return [f"{label} must be object"]
    errors = []
    if block.get("schemaVersion") != version:
        errors.append(f"{label}.schemaVersion must be {version} (got {block.get('schemaVersion')!r})")
    for key in ("gameVersion", "bridgeVersion"):
        if not isinstance(block.get(key), str) or not block[key].strip():
            errors.append(f"{label}.{key} must be non-empty string")
    raw = block.get(group)
    if not isinstance(raw, dict):
        return errors + [f"{label}.{group} must be object"]
    for name, section in raw.items():
        if not isinstance(section, dict) or type(section.get("ok")) is not bool:
            errors.append(f"{label}.{group}.{name} must be object with boolean ok")
        elif section["ok"] and not isinstance(section.get(payload), dict):
            errors.append(f"{label}.{group}.{name}.{payload} must be object when ok")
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
    """当前快照的游戏与桥接版本下，已经对过表的分区。

    含源码核对行的登记、以及沿用旧桥版本的登记，都要开关开着才算（见 city_facts_source.py）。
    """
    current = versions(snapshot)
    if not current or registry_error(path):
        return set()
    available = sections(snapshot)
    accepted, out = _source().accepted(), set()
    for record in _registry(path):
        if record.get("game_version") != current[0]:
            continue
        bridge = str(record.get("bridge_version"))
        for name, entry in record["sections"].items():
            if name not in available:
                continue
            keys = entry.get("source_keys") if isinstance(entry, dict) else None
            reading = snapshot[BLOCK]["sections"][name]
            # 旧人工登记可使用没有该字段的早期快照。已明确报缺或字段非法时，旧登记不能补足当次读数。
            if (keys or "unknownPrefabCount" in reading) and not _no_unknown_assets(reading):
                continue
            if (keys or bridge != current[1]) and not accepted:
                continue
            if bridge != current[1] and not _source().same_code(name, bridge, current[1]):
                continue
            if keys:
                known = _source().verdicts(*current, name)
                if not all((known.get(key) or {}).get("verdict") in accepted for key in keys):
                    continue
            out.add(name)
    return out


def _standing(snapshot: Any, path: Path | None = None) -> set[str]:
    """当前版本下已有的、不靠源码核对的登记；开关关掉后只剩它们，靠源码核对的登记不能盖掉。"""
    return {name for r in _registry(path) if (r.get("game_version"), r.get("bridge_version")) == versions(snapshot)
            for name, entry in r["sections"].items() if not (isinstance(entry, dict) and entry.get("source_keys"))}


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


def _hollow(name: str, data: Any) -> list[str]:
    return [p for p in _MUST_HAVE.get(name, ()) if not _nonzero(_at(data, p))]


def _failed(snapshot: Any) -> dict[str, Any]:
    raw = _at(snapshot, f"{BLOCK}.sections")
    return {n: s.get("error") for n, s in (raw.items() if isinstance(raw, dict) else ())
            if isinstance(s, dict) and s.get("ok") is False}


def confirm(snapshot: dict[str, Any], names: list[str], *, checked_by: str, evidence: str,
            path: Path | None = None, explain: dict[str, str] | None = None,
            method: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """登记市长比对一致的分区。checked_by 是核对人，evidence 是面板截图或记录的位置。

    explain 是 {不符的行名: 仍然登记的理由}。method 只由 confirm_batch 传入，它已经重算过对账。
    """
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
        zero = _hollow(name, available[name])
        if zero or not shown[name]:
            raise ValueError(f"{name} 的 {'、'.join(zero) or '读数'} 为 0 或没有内容，对上也说明不了口径。"
                             f"换一座这方面有实际数据的城市再对表")
    if method is None:
        method = _manual_method(snapshot, names, explain or {})
    record = next((r for r in records if (r.get("game_version"), r.get("bridge_version")) == current), None)
    if record is None:
        record = {"game_version": current[0], "bridge_version": current[1], "sections": {}}
        records.append(record)
    for name in names:
        record["sections"][name] = {"confirmed_at": now_iso(), "save_id": snapshot.get("save_id"),
                                    "run_id": snapshot.get("run_id"), "frame": _at(snapshot, f"{BLOCK}.frameIndex"),
                                    "bridge_source_tree": _source().source_tree(current[1]),
                                    "checked_by": checked_by.strip(), "evidence": evidence.strip(),
                                    "no_panel": sorted(p for p in _no_panel_paths() if p.split(".", 1)[0] == name),
                                    "readings": shown[name], **method[name]}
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


def water_surface_points(water: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """完整列表中的地表取水与排污点。None 表示桥证据不足，空列表才表示没有。"""
    pumps, outfalls = [], []
    for name, point_key, points in (("pumps", "intakePosition", pumps), ("outlets", "outfallPosition", outfalls)):
        listed = _at(water, f"{name}.items")
        if not isinstance(listed, dict) or listed.get("truncated") is not False:
            return None
        items = listed.get("items")
        counts = (_at(water, f"{name}.count"), listed.get("totalMatches"), listed.get("returned"))
        if not isinstance(items, list) or any(type(count) is not int or count != len(items) for count in counts):
            return None
        for row in items:
            if not isinstance(row, dict):
                return None
            if name == "pumps":
                source = row.get("source")
                if source in ("ground", "purifiedSewage", "none") and row.get(point_key) is None:
                    continue
                if source not in ("surface", "both"):
                    return None
            elif point_key in row and row[point_key] is None:  # 桥明确记录处理厂等没有排污出水点
                continue
            position = row.get(point_key)
            if not isinstance(position, dict) or any(not _num(position.get(axis)) for axis in "xyz"):
                return None
            points.append(row)
    return pumps, outfalls


def _water_question(facts: dict[str, dict[str, Any]], _: Any) -> str | None:
    """取水口是否在排污口上游，要看整条水系的走向，单点流向推不出来，只要两者都有就留给人看。"""
    points = water_surface_points(facts.get("water"))
    if points is None:
        return "取水口或排污口的清单、类型或位置缺证，请补采并在水务视图核对"
    pumps, outfalls = points
    if not pumps or not outfalls:
        return None
    pairs = ((math.hypot(p["intakePosition"]["x"] - o["outfallPosition"]["x"],
                         p["intakePosition"]["z"] - o["outfallPosition"]["z"]), p, o)
             for p in pumps for o in outfalls)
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
        if name in ("Healthcare", "Education", "FireRescue", "Police", "Park", "PostService") and _num(homes) \
                and homes >= COVERAGE_LOW_MIN_HOMES and _num(share) and share < COVERAGE_LOW_PCT:
            essential = name in ("Healthcare", "Education") and share == 0 and homes >= 100
            add("SERVICE_COVERAGE_LOW", "critical" if essential else "medium" if name == "PostService" else "high",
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


def flag_safety(view: dict[str, Any], snapshot: Any, path: Path | None = None) -> None:
    """拘留、监狱和消防车占用。只会多报提醒、从不放行，分区没对过表也用，并在结论里写明。"""
    safety = sections(snapshot).get("safety")
    advisories = view.setdefault("bridge_advisories", [])
    police, fire = _at(safety, "police"), _at(safety, "fire")
    if not isinstance(police, dict) or not isinstance(fire, dict):
        advisories.append(("SAFETY_CAPACITY_UNCHECKED", "读不到治安和消防分区，拘留占用、监狱和消防车占用没有检查",
                           "看警察信息视图的拘留与监狱条、消防信息视图的消防车"))
        return
    note = "" if "safety" in confirmed_sections(snapshot, path) else "（桥读数，safety 分区未对表）"
    findings_ = view.setdefault("bridge_findings", [])

    def add(code: str, detail: str, entities: dict[str, Any], fix: str) -> None:
        findings_.append({"code": code, "severity": "medium", "detail": detail + note, "entities": entities, "fix": fix})

    def number(block: Any, key: str) -> float | None:
        value = _at(block, key)
        return value if _num(value) else None

    arrested, jailed, jail_cap = (number(police, k) for k in ("arrested", "jailed", "jailCapacity"))
    crowded = [r for r in _rows(police.get("stationFacilities"))
               if _num(r.get("occupied")) and _num(r.get("capacity")) and 0 < r["capacity"] <= r["occupied"]]
    held = max((n for n in (arrested, jailed) if n is not None), default=None)
    if crowded or (held is not None and jail_cap is not None and 0 < jail_cap <= held):
        add("JAIL_FULL", f"拘留所占用已满：全城 {held} / {jail_cap}，已满的警局 {len(crowded)} 座",
            {"held": held, "capacity": jail_cap, "full_stations": [_place(r) for r in crowded[:5]]}, "补警局或监狱")
    prisoners, prisons, prison_cap = (number(police, k) for k in ("prisoners", "prisons", "prisonCapacity"))
    if prisoners and prisons == 0:
        add("PRISON_MISSING", f"有 {prisoners} 名囚犯而城里没有监狱（有囚犯即提示，门槛为本次自定）",
            {"prisoners": prisoners}, "建监狱")
    elif prisoners is not None and prison_cap and prisoners >= prison_cap:
        add("PRISON_FULL", f"监狱已满：囚犯 {prisoners} / 容量 {prison_cap}",
            {"prisoners": prisoners, "capacity": prison_cap}, "扩建或新建监狱")
    engines, available = number(fire, "engines"), number(fire, "enginesAvailable")
    if engines and available == 0:
        add("FIRE_ENGINES_ALL_OUT", f"{engines} 辆消防车全部出勤，再起火没有车可派", {"engines": engines},
            "补消防站或给现有消防站加车")
    hazard = number(fire, "averageFireHazard")
    missing = [what for what, values in (
        ("拘留占用", (arrested, jailed, jail_cap)), ("监狱", (prisoners, prisons, prison_cap)),
        ("消防车占用", (engines, available)), ("火险", (hazard,))) if None in values]
    if missing:
        advisories.append(("SAFETY_CAPACITY_UNCHECKED", f"治安或消防读数不全，没有检查完：{'、'.join(missing)}",
                           "看警察信息视图的拘留与监狱条、消防信息视图的消防车和火险"))
    if hazard is not None:
        advisories.append(("FIRE_HAZARD_NOT_JUDGED",
                           f"全城平均火险 {hazard}（0–100），项目没有火险阈值，未按位置检查",
                           "看消防信息视图的火险着色"))


# 地图储量 -> 它能开采出的货物（11 册 §1.1）。畜牧不靠沃土，不在表里。
_DEPOSIT_PRODUCTS = {"fertility": ("沃土", ("Grain", "Vegetables", "Cotton")), "forest": ("森林", ("Wood",)),
                     "ore": ("矿石", ("Ore", "Coal", "Stone")), "oil": ("石油", ("Oil",)), "fish": ("鱼类水域", ("Fish",))}
# 需求到这个数才提缺地，与 city_growth_check 分步划区的门槛一致。
DEMAND_STEP = 60


def flag_readings(view: dict[str, Any], snapshot: Any, path: Path | None = None) -> None:
    """已经采到、体检规则还没用的读数。全部是提醒级，只会多报、从不解除盲区或放行，没对过表的分区在结论里注明。"""
    advisories = view.setdefault("bridge_advisories", [])
    facts = sections(snapshot)
    if not facts:
        advisories.append(("CITY_READINGS_UNCHECKED", "快照没有城市事实分区，迁出原因、闲置资源、殡葬、污染住户、停车等没有检查",
                           "看人口、自然资源、医疗、污染和道路信息视图"))
        return
    found = view.setdefault("bridge_findings", [])
    done = confirmed_sections(snapshot, path)
    unread: list[str] = []

    def note(*names: str) -> str:
        open_ = [n for n in names if n not in done]
        return f"（桥读数，{'、'.join(open_)} 分区未对表）" if open_ else ""

    def add(code: str, detail: str, entities: dict[str, Any], fix: str) -> None:
        found.append({"code": code, "severity": "medium", "detail": detail, "entities": entities, "fix": fix})

    def need(what: str, *values: Any) -> bool:
        if all(v is not None for v in values):
            return True
        unread.append(what)
        return False

    population = _at(facts, "population.population")

    # 迁出原因与住房紧张
    short, moved = _at(facts, "population.movedAwayByReason.NoSuitableProperty"), _at(facts, "population.movedAway")
    homeless, households = _at(facts, "housing.homelessHouseholds"), _at(facts, "housing.total.households")
    if need("迁出原因与住房", short, population, homeless, households):
        if (short >= _widespread(population)) or (households and homeless >= _widespread(households)):
            occupancy, vacant = _at(facts, "housing.total.occupancyPercent"), _at(facts, "housing.total.vacant")
            add("HOUSING_SHORTAGE",
                f"本月迁出 {moved} 人，其中 {short} 人因为没有合适的房产；无家可归住户 {homeless}；"
                f"住宅入住率 {occupancy}%（空置 {vacant} 套）；门槛为影响面 1%、至少 5，本次自定"
                + note("population", "housing"),
                {"moved_away": moved, "no_suitable_property": short, "homeless_households": homeless,
                 "occupancy_pct": occupancy}, "按 05 册分批补住宅（高密另走 TIA），先看各密度需求和空地块")

    # 需求高而没有可长的地块
    zones = _rows(_at(facts, "landUse.zones"))
    wanted, blind = [], []
    for label, demand, area, density, office, stock in (
            ("低密住宅", "residential.buildingDemand.lowDensity", "Residential", "Low", False, "low"),
            ("中密住宅", "residential.buildingDemand.mediumDensity", "Residential", "Medium", False, "medium"),
            ("高密住宅", "residential.buildingDemand.highDensity", "Residential", "High", False, "high"),
            ("商业", "commercial.buildingDemand", "Commercial", None, False, None),
            ("工业", "industrial.buildingDemand", "Industrial", None, False, None),
            ("办公", "office.buildingDemand", "Industrial", None, True, None)):
        level = _at(snapshot, f"demand.{demand}")
        if not _num(level):
            blind.append(f"{label}需求")
            continue
        if level < DEMAND_STEP or not zones:
            continue
        lots = sum(z.get("vacantLots") or 0 for z in zones if z.get("areaType") == area
                   and bool(z.get("office")) == office and density in (None, z.get("density")))
        vacant = _at(facts, f"housing.byDensity.{stock}.vacantOnMarket") if stock else 0
        if not lots and vacant is None:
            blind.append(f"{label}在售空房")
        elif not lots and vacant == 0:
            wanted.append(f"{label} {level}")
    if wanted:
        advisories.append(("DEMAND_WITHOUT_LOTS",
                           f"需求 {'、'.join(wanted)}，而对应分区没有可长的空地块（住宅另无在售空房）" + note("landUse", "housing"),
                           "确认是否该补划区；高密住宅先走 TIA"))
    if not zones:
        blind.append("分区空地块")
    if blind:
        unread.append(f"分区需求与空地块（{'、'.join(blind)}）")

    # 有储量、进口依赖重、却没开采
    deposits, traded = _at(facts, "naturalResources.resources"), _at(facts, "trade.resources")
    if need("储量与进出口", deposits, traded):
        shares = {r.get("resource"): r.get("importSharePercent") for r in _rows(traded)}
        idle = {}
        for row in _rows(deposits):
            label, products = _DEPOSIT_PRODUCTS.get(row.get("resource"), (None, ()))
            # 与体检的进口依赖严重线一致：超过 75%。
            bought = {p: shares[p] for p in products if _num(shares.get(p)) and shares[p] > 75}
            if bought and _num(row.get("available")) and row["available"] > 0 and row.get("extractionPerMonth") == 0:
                idle[row["resource"]] = {"label": label, "available": row["available"], "imports": bought}
        if idle:
            add("RESOURCE_IDLE_WITH_IMPORTS",
                "有储量、没开采、同类货物主要靠进口：" + "；".join(
                    f"{v['label']}（储量读数 {v['available']:,.0f}）对应 " + "、".join(f"{p} {s:g}%" for p, s in v["imports"].items())
                    for v in idle.values()) + note("naturalResources", "trade"),
                {"resources": idle}, "按 11 册划专门化开采区并接货运道路；决定不开发要在总规写明原因")

    # 货运方式
    cargo = {r.get("mode"): r.get("amountPerMonth") for r in _rows(_at(facts, "transit.cargoByMode"))}
    if cargo.get("Truck") and all(v == 0 for k, v in cargo.items() if k != "Truck"):
        advisories.append(("FREIGHT_ALL_TRUCK",
                           f"货运 100% 走卡车（{cargo['Truck'] / 1000:,.0f} t/月），铁路、水运、航空为 0" + note("transit"),
                           "按 04 册评估铁路或港口货运站"))
    elif not cargo:
        unread.append("货运方式")

    # 殡葬
    death, speed = (_at(facts, f"healthcare.deathcare.{k}") for k in ("deathRate", "processingRate"))
    stored, room = (_at(facts, f"healthcare.deathcare.{k}") for k in ("cemeteryStored", "cemeteryCapacity"))
    if need("殡葬能力", death, speed, stored, room):
        gap, left = death - speed, max(0, room - stored)
        # 墓位能吸收差额的月数；与垃圾填埋同样按不足 3 个月判。
        if gap > 0 and left < gap * 3:
            add("DEATHCARE_CAPACITY_SHORT",
                f"每月死亡 {death}，火化与处理能力 {speed:g}，墓位余 {left}" + note("healthcare"),
                {"death_rate": death, "processing_rate": speed, "cemetery_left": left}, "补火葬场或墓地，核对灵车可达")

    # 年龄结构对学位和墓位的前瞻
    seats = {r.get("level"): r.get("capacity") for r in _rows(_at(facts, "education.levels"))}
    ahead = [f"{who} {count} 人 > {school}学位 {seats[key]}" for who, field, key, school in (
        ("儿童", "children", "elementary", "小学"), ("青少年", "teens", "highSchool", "高中"))
        if _num(count := _at(facts, f"population.{field}")) and _num(seats.get(key)) and count > seats[key]]
    if ahead:
        seniors = _at(facts, "population.seniors")
        later = ("" if None in (seniors, death, speed, room)
                 else f"；老年 {seniors} 人，每月死亡 {death}、处理能力 {speed:g}、墓位 {room}")
        advisories.append(("DEMOGRAPHIC_OUTLOOK",
                           f"{'；'.join(ahead)}，全部入学就不够{later}"
                           + note("population", "education", *(["healthcare"] if later else [])),
                           "分期预留学校和殡葬用地，跟踪就读需求"))

    # 受污染住宅
    hit = _at(facts, "pollutionSources.affected")
    if need("受污染住宅", _at(hit, "residentialBuildings")) and hit["residentialBuildings"] > 0:
        add("POLLUTED_HOMES",
            f"{hit['residentialBuildings']} / {hit.get('totalResidentialBuildings')} 栋住宅受污染"
            f"（地面 {hit.get('ground')}、空气 {hit.get('air')}、噪声 {hit.get('noise')}）" + note("pollutionSources"),
            {k: hit.get(k) for k in ("residentialBuildings", "ground", "air", "noise")},
            "按污染介质移走污染源、加隔离带或声屏障")

    # 停车
    spaces, lots_built = _at(facts, "parking.capacity"), _rows(_at(facts, "parking.facilities"))
    if need("停车", spaces):
        if spaces == 0 and population:
            advisories.append(("PARKING_NONE", "全城停车场、停车楼车位为 0（路侧车位不计）" + note("parking"),
                               "按 03 册给枢纽和商业区定停车方案，或写明不建"))
        big = [r for r in lots_built if _num(r.get("capacity")) and r["capacity"] > 500]  # 03 册单处上限
        if big:
            advisories.append(("PARKING_LOT_OVERSIZE",
                               f"{len(big)} 处停车设施超过 500 车位：{'、'.join(_place(r) for r in big[:3])}" + note("parking"),
                               "拆成几处，接到不同的次干路或支路"))

    # 出租车场在但没有客量
    taxi = next((r for r in _rows(_at(facts, "transit.passengersByMode")) if r.get("mode") == "Taxi"), None)
    depots = [b for b in _rows(_at(snapshot, "buildings.buildings")) if "TaxiDepot" in str(b.get("prefab"))]
    if depots and taxi and not (taxi.get("citizensPerMonth") or taxi.get("touristsPerMonth")):
        advisories.append(("TAXI_DEPOT_IDLE", f"建了 {len(depots)} 座出租车场，本月出租车客量为 0" + note("transit"),
                           "核对车场是否运行、道路是否接通"))

    # 旅游：项目没有吸引力阈值，只报读数
    appeal = _at(facts, "leisure.attractiveness")
    if need("旅游读数", appeal) and population:
        used, total = _at(facts, "leisure.lodging.used"), _at(facts, "leisure.lodging.total")
        full = "；客房已住满" if _num(used) and _num(total) and 0 < total <= used else ""
        advisories.append(("TOURISM_READING",
                           f"吸引力 {appeal}，当前游客 {_at(facts, 'leisure.touristCount')}，住宿 {used} / {total}{full}"
                           + note("leisure"), "项目没有吸引力阈值；要做旅游按 12 册评估"))

    # 在采森林而没有瞭望塔
    cut = next((r.get("extractionPerMonth") for r in _rows(deposits) if r.get("resource") == "forest"), None)
    rows = _at(snapshot, "buildings.buildings")
    if cut and rows is not None and not any("FirewatchTower" in str(b.get("prefab")) for b in _rows(rows)):
        advisories.append(("WATCHTOWER_MISSING", "林业在开采，城里没有森林瞭望塔" + note("naturalResources"),
                           "按 13 册在林区附近建瞭望塔"))

    # 电厂空转、电池放空、泵站无水
    supply = winter_supply(facts.get("electricity"), facts.get("climate"))
    plants = _at(facts, "electricity.producers")
    if _truncated(plants):
        unread.append("电厂出力（清单截断）")
    elif need("电厂出力", supply, plants):
        idle = sorted(r["capacity"] / POWER_UNITS_PER_MW for r in _rows(plants)
                      if r.get("type") == "fuel" and r.get("lastProduction") == 0 and _num(r.get("capacity"))
                      and r["capacity"] > 0)
        floor = supply["demand"] * (1 + WINTER_RESERVE)
        # 白天按阴天光伏、夜里不算光伏，两头都留够两成才算可停。
        spare = supply["available"] - floor
        if supply["solar_rated"] > 0:
            spare = min(spare, supply["non_solar"] - floor)
        count, freed = 0, 0.0
        for mw in idle:
            if freed + mw > spare:
                break
            count, freed = count + 1, freed + mw
        if count:
            advisories.append(("POWER_PLANTS_IDLE",
                               f"{len(idle)} 座燃料电厂本次出力为 0，其中 {count} 座（{freed:.0f} MW）停掉后仍够冬季峰值加两成"
                               + note("electricity", "climate"), "在电力视图多看几个时段，确认空转后停用或拆除省维护费"))
    charge, cell = _at(facts, "electricity.batteryCharge"), _at(facts, "electricity.batteryCapacity")
    if need("电池电量", charge, cell) and cell and charge == 0:
        advisories.append(("BATTERY_EMPTY", "电池已放空" + note("electricity"), "核对发电余量和低谷充电"))
    pumps = _at(facts, "water.pumps.items")
    dry = [r for r in _rows(pumps) if r.get("capacity") == 0]
    if need("泵站能力", pumps) and _truncated(pumps) and not dry:
        unread.append("泵站能力（清单截断）")
    if dry:
        advisories.append(("WATER_PUMP_DRY",
                           f"{len(dry)} 座泵站当前能力为 0：{'、'.join(_place(r) for r in dry[:3])}" + note("water"),
                           "查水源是否枯竭、断电或停用"))

    # 站点候车超过一辆车装得下的人数
    lines = _at(snapshot, "transit_lines.lines")
    if need("站点候车", lines):
        seats_per_vehicle = {}
        for r in _rows(_at(facts, "transit.passengersByMode")):
            if r.get("lineVehicles") and _num(r.get("vehicleCapacityNow")) and r["vehicleCapacityNow"] > 0:
                mode = str(r.get("mode")).lower()
                # 客运方式叫 Subway，线路类型叫 metro，其余两边同名。
                seats_per_vehicle["metro" if mode == "subway" else mode] = r["vehicleCapacityNow"] / r["lineVehicles"]
        waits = [(s.get("waitingPassengers"), line, s) for line in _rows(lines) for s in _rows(line.get("stopList"))]
        blind = sorted({str(line.get("type")) for n, line, _ in waits
                        if _num(n) and n > 0 and str(line.get("type")).lower() not in seats_per_vehicle})
        if blind:
            unread.append(f"站点候车（读不到 {'、'.join(blind)} 每车载客量）")
        if any(not _num(n) for n, _, _ in waits):
            unread.append("站点候车（部分站点没有候车数）")
        queues = sorted(((n, line, s) for n, line, s in waits
                         if _num(n) and n > seats_per_vehicle.get(str(line.get("type")).lower(), math.inf)),
                        key=lambda q: -q[0])
        if queues:
            add("STOP_QUEUE",
                f"{len(queues)} 个站的候车人数超过一辆车的载客量（单次读数）：" + "、".join(
                    f"{line.get('name')} {n} 人" + (f" ({at['x']:.0f},{at['z']:.0f})" if (at := s.get("position")) else "")
                    for n, line, s in queues[:3]) + note("transit"),
                {"stops": len(queues), "longest": queues[0][0],
                 "lines": sorted({str(q[1].get("name")) for q in queues})[:10]},
                "同一时段复采确认后，按 02 册加车或分线")

    if unread:
        advisories.append(("CITY_READINGS_UNCHECKED", f"读数缺失，没有检查：{'、'.join(unread)}", "看对应的信息视图"))


def flag_bridge_readings(view: dict[str, Any], snapshot: Any) -> None:
    """补充读数的提醒。只产出 medium 结论和提醒，不解除盲区、不影响开工门禁。"""
    if not isinstance(snapshot, dict):
        return
    block = snapshot.get(READINGS_BLOCK)
    block = block if isinstance(block, dict) else {}
    if not block and not sections(snapshot):
        return  # 没有城市读数时 CITY_READINGS_UNCHECKED 已经说明没检查
    advisories = view.setdefault("bridge_advisories", [])
    found = view.setdefault("bridge_findings", [])
    missing = [label for name, (_, label) in BRIDGE_READINGS.items() if not isinstance(block.get(name), dict)]
    # searoc.6 及更早的桥没有这些读数，采集时也不问，不每次都提。
    version = re.search(r"-searoc\.(\d+)$", str((snapshot.get("city_facts") or {}).get("bridgeVersion") or ""))
    if missing and version and int(version[1]) >= 7:
        advisories.append(("BRIDGE_READINGS_UNCHECKED", f"{'、'.join(missing)}没有查（桥没有这项读数，或本次没读到）",
                           "需要时看公司、道路、服务建筑和税收面板"))

    def add(code: str, severity: str, detail: str, entities: dict[str, Any], fix: str) -> None:
        found.append({"code": code, "severity": severity, "detail": detail, "entities": entities, "fix": fix})

    companies = block.get("companies") if isinstance(block.get("companies"), dict) else {}
    for key, flag, label in (("noInputs", "COMPANY_NO_INPUTS", "缺原料"),
                             ("noCustomers", "COMPANY_NO_CUSTOMERS", "缺顾客")):
        row = companies.get(key) if isinstance(companies.get(key), dict) else {}
        count = row.get("count")
        if not _num(count) or count < COMPANY_PROBLEM_FLOOR:
            continue
        outputs = row.get("byOutput") if isinstance(row.get("byOutput"), dict) else {}
        top = "、".join(f"{name} {n}" for name, n in sorted(
            ((k, v) for k, v in outputs.items() if _num(v)), key=lambda item: -item[1])[:3])
        detail = f"{count} 家公司带{label}图标"
        if key == "noInputs":
            # 图标看的是单位运费，不是库存：分开报，免得把运费高当成断货
            detail += (f"；其中 {row.get('shortOfStock')} 家库存不够做 1 个产品，{row.get('costOnly')} 家只是买货运费高，"
                       f"{row.get('noRoad')} 家所在建筑没接道路")
        if top:
            detail += f"；按产出：{top}"
        if row.get("summarised") != count:
            detail += f"（只汇总了 {row.get('summarised')} 家）"
        detail += f"；达到 {COMPANY_PROBLEM_FLOOR} 家才报，初值，待市长确认"
        add(flag, "medium", detail, {key: row}, "按 11 册核对供应链和货运，用公司查询看具体几家")

    road = block.get("road_condition") if isinstance(block.get("road_condition"), dict) else {}
    segments, needing = road.get("segments"), road.get("needingMaintenance")
    if (_num(segments) and _num(needing) and segments > 0
            and needing >= ROAD_WEAR_FLOOR and needing >= segments * ROAD_WEAR_SHARE):
        add("ROAD_WEAR", "medium",
            f"{segments} 段路里 {needing} 段到了游戏的养护优先级；达到 {ROAD_WEAR_SHARE:.0%} 且不少于 "
            f"{ROAD_WEAR_FLOOR} 段才报，初值，待市长确认",
            {"segments": segments, "needing_maintenance": needing, "worst": road.get("worst")},
            "看道路养护车辆出勤和道路服务预算")

    vehicles = block.get("service_vehicles") if isinstance(block.get("service_vehicles"), dict) else {}
    by_service = vehicles.get("byService") if isinstance(vehicles.get("byService"), dict) else {}
    # 逗号连起来的是多类型设施：桥的 usable 只数第一种车位，away 数全部车辆，两者不能比。
    busy = [f"{name}（{row.get('away')}/{row.get('usable')}）" for name, row in sorted(by_service.items())
            if "," not in name and isinstance(row, dict) and _num(row.get("usable")) and _num(row.get("away"))
            and row["usable"] > 0 and row["away"] >= row["usable"]]
    if busy:
        advisories.append(("SERVICE_VEHICLES_ALL_OUT",
                           f"这一刻车辆全部在外：{'、'.join(busy)}（在外/可出动）。只是单帧读数",
                           "隔一段时间再采一次，仍然全部在外再考虑加车位或设施"))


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
            {"id": _entity_id("pump", p), "kind": "water_intake", "x": at["x"], "z": at["z"], "prefab": p.get("prefab"),
             "intake_source": p["source"], "flow_toward_deg": p.get("flowTowardDegrees")}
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
    plain = lambda v: ("是" if v else "否") if isinstance(v, bool) else f"{v:,}" if isinstance(v, int) else str(v)  # noqa: E731
    mw = lambda v: f"{v / POWER_UNITS_PER_MW:,.2f} MW"  # noqa: E731
    tons = lambda v: f"{v / 1000:,.2f} t"  # noqa: E731
    derived = NO_PANEL
    icons = "数地图上的提示图标"
    return [
        ("settings", "选项或资金栏", "无限资金", "unlimitedMoney", plain),
        ("settings", "里程碑面板（是否开局就全部解锁）", "全部解锁", "unlockAll", plain),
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
        ("water", "水务信息视图的供水能力，减去已毁泵站面板上的能力", "在役泵站能力", "pumps.capacity", plain),
        ("water", "水务信息视图的排污能力，减去已毁排污设施面板上的能力", "在役排污能力", "outlets.capacity", plain),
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
        ("parking", "道路信息视图", "停放车辆", "parkedCars", plain),
        ("parking", "道路信息视图", "停车位", "capacity", plain),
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
    for section, panel, label, reading, _ in _reading_rows(facts):
        add(section, panel, label, reading)
    return rows


def _reading_rows(facts: dict[str, dict[str, Any]]) -> list[tuple[str, str, str, str, Any]]:
    """随城市内容增减的行：分区、面板、名称、读数，以及这一行的原始数据。"""
    out: list[tuple[str, str, str, str, Any]] = []

    def add(section: str, panel: str, label: str, value: str, data: Any) -> None:
        out.append((section, panel, label, value, data))

    loaded = [t for t in _rows(_at(facts, "electricity.transformers.items")) if _num(t.get("loadPercent"))]
    for row in sorted(loaded, key=lambda t: -t["loadPercent"])[:3]:
        add("electricity", "选中该变电站", _place(row), f"负载 {row['loadPercent']}%", row)
    for row in _rows(_at(facts, "water.pumps.items"))[:3]:
        add("water", "选中该泵站", _place(row), f"水源 {row.get('source')} / 能力 {row.get('capacity')}", row)
    for row in _rows(_at(facts, "education.levels")):
        add("education", "教育信息视图", str(row.get("level")),
            f"在校 {row.get('students')} / 容量 {row.get('capacity')} / 预计就读需求 {row.get('eligible')}", row)
    for sector, data in (_at(facts, "companies.bySector") or {}).items():
        add("companies", "企业信息视图（盈利条）；亏损占比没有面板", sector,
            f"{_at(data, 'companies')} 家 / 平均盈利 {_at(data, 'averageProfitabilityPercent')}% / "
            f"亏损 {_at(data, 'unprofitablePercent')}%", (sector, data))
    for row in _rows(_at(facts, "naturalResources.resources")):
        add("naturalResources", "自然资源信息视图（地下水看水务视图）；剩余比例没有面板", str(row.get("resource")),
            f"可用 {row.get('availableWholeMap', row.get('available'))} / 剩余 {row.get('remainingPercent')}% / "
            f"受污染 {row.get('polluted', '—')}", row)
    for row in _rows(_at(facts, "leisure.facilities"))[:5]:
        add("leisure", "选中该建筑看访客", _place(row), f"访客 {row.get('visitors')} / 容量 {row.get('capacity')}", row)
    for row in _rows(_at(facts, "transit.passengersByMode")):
        add("transit", "公共交通信息视图", str(row.get("mode")),
            f"市民 {row.get('citizensPerMonth')} / 游客 {row.get('touristsPerMonth')} 人次/月", row)
    for row in _rows(_at(facts, "happiness.factors")):
        add("happiness", "幸福度提示框", str(row.get("factor")), f"{row.get('value')}", row)
    traded = _rows(_at(facts, "trade.resources"))
    for side, key in (("进口", "panelImportPercent"), ("出口", "panelExportPercent")):
        top = sorted((r for r in traded if _num(r.get(key)) and r[key] > 0), key=lambda r: -r[key])[:10]
        for row in top:
            extra = f"；占本城用量 {row.get('importSharePercent')}%（没有面板）" if side == "进口" else ""
            add("trade", f"外部连接信息视图（{side}前十）", f"{side} {row.get('resource')}", f"占{side} {row[key]}%{extra}",
                (side, row))
    for row in _rows(_at(facts, "pollutionSources.topSources"))[:5]:
        add("pollutionSources", "选中该建筑看污染", _place(row),
            f"地面 {row.get('ground')} / 空气 {row.get('air')} / 噪声 {row.get('noise')}", row)
    for row in _rows(_at(facts, "roadTypes.types"))[:8]:
        add("roadTypes", "没有面板：看路边限速牌和车道标线（北美主题牌面 25/30/35/45/55/65/70 对应 30/40/50/60/80/100/120）",
            str(row.get("prefab")),
            f"{row.get('carLanes')} 车道 / {row.get('speedLimitKmh')} km/h / 高速={'是' if row.get('isHighway') else '否'}", row)
    for row in _rows(_at(facts, "serviceCoverage.services")):
        add("serviceCoverage", "没有合计数字：抽查几栋住宅门前道路在该服务视图里的颜色", str(row.get("service")),
            f"{row.get('coveredBuildings')} / {row.get('residentialBuildings')} 栋住宅有覆盖", row)
    return out


# ---------------------------------------------------------------- 面板自动对账

# 判定规则有变就加一，没用掉的对账文件随之作废；已有登记不受影响，因为 Facts 读数没有变。
RECONCILE_RULES_VERSION = 3
NOT_LIVE = "不是真机快照"

REASONS = {
    "NO_PANEL": "没有面板", "ICON_ONLY": "只有图标或箭头", "ICON_ZERO": "图标也是 0，证明不了口径",
    "ICON_UNREAD": "图标个数这次不能用", "NEEDS_SELECTION": "要逐座选中建筑",
    "SCOPE_DIFFERS": "面板合计含已毁设施", "BINDING_MISSING": "面板读数缺失或配不上", "VIEW_FAILED": "面板读取失败",
    "FACT_MISSING": "桥没读到", "TOP10_CUT": "面板只列前十", "NO_RULE": "没有登记对账规则",
}


class _Check(NamedTuple):
    """一个数字在界面上的来源。origin：S 两边读同一个缓存，只证明取对了项；R 各自重算；H 上游相同、公式各写一份。"""
    view: str
    binding: str
    origin: str = "S"
    tolerance: tuple[float, float] = (0, 0)  # 绝对值、相对 Facts 读数的比例，取大者
    key: str | None = None


class _Icon(NamedTuple):
    """这个数等于地图上某种图标的个数，要一个不差：图标和计数器由游戏同一段任务同时更新，停着时不会错开。

    图标名取自游戏资产里各参数预制体引用的图标（资产包 resources.assets，游戏 1.7.0f1）。
    """
    name: str
    others: tuple[str, ...] = ()  # 同一种图标还挂在这些楼上，先减掉；其中读不出住宅与否的必须为 0
    wider: str = ""  # 图标可能多出来的正当原因；多了不算不符，但也证明不了读数


# _table_rows() 每一行都要在这里登记检查规则或取不到的原因；漏登记的一律按取不到处理。
_PANEL_CHECKS: dict[str, _Check | _Icon | str] = {
    "settings.unlimitedMoney": _Check("toolbar", "toolbarBottom.unlimitedMoney"),
    "settings.unlockAll": _Check("milestone", "milestone.unlockAll"),
    # 面板读上次更新的字段，Facts 按当前日期重采样后留一位小数。
    "climate.temperature": _Check("climate", "climate.temperature", "R", (0.11, 0)),
    "climate.season": _Check("climate", "climate.seasonName"),
    "climate.averageSurfaceWind.towardDegrees": "ICON_ONLY",
    "climate.electricityMultiplierNow": "NO_PANEL",
    "climate.year.electricityMultiplierPeak": "NO_PANEL",
    "population.births": _Check("population", "populationInfo.birthRate"),
    "population.deaths": _Check("population", "populationInfo.deathRate"),
    "population.movedIn": _Check("population", "populationInfo.movedIn"),
    "population.movedAway": _Check("population", "populationInfo.movedAway"),
    "electricity.production": _Check("electricity", "electricityInfo.electricityProduction"),
    "electricity.consumption": _Check("electricity", "electricityInfo.electricityConsumption"),
    "electricity.fulfilledConsumption": _Check("electricity", "electricityInfo.electricityTransmitted"),
    "electricity.import": _Check("electricity", "electricityInfo.electricityImport"),
    "electricity.export": _Check("electricity", "electricityInfo.electricityExport"),
    "electricity.destroyedPlants.capacity": "NEEDS_SELECTION",
    "electricity.producersByType.solar.nominalCapacity": "NEEDS_SELECTION",
    "electricity.mixedSolarMax": "NEEDS_SELECTION",
    "water.freshCapacity": _Check("water", "waterInfo.waterCapacity"),
    "water.freshConsumption": _Check("water", "waterInfo.waterConsumption"),
    "water.sewageCapacity": _Check("water", "waterInfo.sewageCapacity"),
    "water.sewageConsumption": _Check("water", "waterInfo.sewageConsumption"),
    "water.pumps.capacity": "SCOPE_DIFFERS",
    "water.outlets.capacity": "SCOPE_DIFFERS",
    "water.pumps.polluted": "NEEDS_SELECTION",
    # DispatchWaterSystem：缺水、倒灌的冷却计数到 kAlertCooldown 时挂图标、清零时摘，桥用同一门槛；脏水按同一污染上限。
    "water.buildingsWithoutWater": _Icon("Water Notification"),
    "water.buildingsWithDirtyWater": _Icon("Dirty Water"),
    "water.buildingsWithSewageBackup": _Icon("Sewage Notification"),
    # 面板把这几项转成 float 再累加，按单精度误差留余量。
    "garbage.accumulationRate": _Check("garbage", "garbageInfo.productionRate", "S", (1, 1e-6)),
    "garbage.processingRate": _Check("garbage", "garbageInfo.processingRate", "R", (1, 1e-4)),
    "garbage.industrialOnlyProcessingRate": "NEEDS_SELECTION",
    "garbage.landfill.stored": _Check("garbage", "garbageInfo.storedGarbage", "R", (1, 1e-4)),
    "garbage.landfill.capacity": _Check("garbage", "garbageInfo.capacity", "R", (1, 1e-4)),
    # GarbageAccumulationSystem 超过警戒量时挂，GarbageTruckAISystem 收到警戒量以下时摘。
    "garbage.uncollected.buildingsOverWarning": _Icon("Garbage Notification"),
    "healthcare.sick": _Check("healthcare", "healthcareInfo.sickCount", "R"),
    "healthcare.patients": _Check("healthcare", "healthcareInfo.patientCount", "R"),
    "healthcare.patientCapacity": _Check("healthcare", "healthcareInfo.patientCapacity", "R"),
    "healthcare.deathcare.cemeteryStored": _Check("healthcare", "healthcareInfo.cemeteryUse", "R"),
    # 灵车图标要等够 m_TransportWarningTime 才挂，刚去世的没有，个数只会比等待的少，比不出读数对不对。
    "healthcare.deathcare.waitingForTransport": "ICON_ONLY",
    "safety.police.arrested": _Check("police", "policeInfo.arrestedCriminals", "R"),
    "safety.police.jailCapacity": _Check("police", "policeInfo.jailCapacity", "R"),
    "safety.fire.engines": "NEEDS_SELECTION",
    "safety.shelters.capacity": _Check("disaster", "disasterInfo.shelterCapacity", "R"),
    "housing.total.homes": "NO_PANEL",
    "housing.total.households": "NO_PANEL",
    # 图标和 HighRentWarning 标志由 RentAdjustSystem 等同时改。
    "housing.highRent.buildingsWithWarning": _Icon("Rent Too High", wider="多户的非住宅楼也会挂这个图标"),
    "housing.abandonedBuildings": _Icon("Abandoned", ("abandonedNonResidentialBuildings", "unknownPrefab.abandonedBuildings")),
    "workplaces.total": _Check("workplaces", "workplaces.workplaces", "R"),
    "workplaces.filled": _Check("workplaces", "workplaces.employees", "R"),
    "happiness.averageHappiness": _Check("cityInfo", "cityInfo.happiness"),
    "leisure.attractiveness": _Check("tourism", "tourismInfo.attractiveness", key="current"),
    "parking.parkedCars": _Check("roads", "roadsInfo.parkedCars", "R"),
    "parking.capacity": _Check("roads", "roadsInfo.parkingCapacity", "R"),
    "roadTypes.unreadableSegments": "NO_PANEL",
}
# 这些视图的数字只在 PerformUpdate 时更新；桥没有刷新过就是旧值或 0。
_REFRESHED_VIEWS = {"population", "garbage", "healthcare", "police", "disaster", "workplaces", "education",
                    "naturalResources", "outsideConnections", "tourism", "roads"}


class _Panel:
    """panel_readings 的查询入口：给出 (读数, 取不到的原因码, 桥报的说明)。"""

    def __init__(self, block: dict[str, Any]) -> None:
        self._views = block["views"]
        self.resource_ids = block["resourceIds"]

    def read(self, check: _Check) -> tuple[Any, str | None, str | None]:
        view = self._views.get(check.view)
        if not isinstance(view, dict):
            return None, "VIEW_FAILED", f"没有 {check.view} 视图"
        if view["ok"] is not True:
            return None, "VIEW_FAILED", str(view.get("error"))
        if check.view in _REFRESHED_VIEWS and view.get("refreshed") is not True:
            return None, "VIEW_FAILED", f"{check.view} 视图没有刷新"
        value = view["values"].get(check.binding)
        if check.key and value is not None:
            value = value.get(check.key) if isinstance(value, dict) else None
        if value is None:
            return None, "BINDING_MISSING", str((view.get("missing") or {}).get(check.binding) or f"{check.binding} 没有读数")
        return value, None, None

    def top_ten(self, side: str) -> tuple[list[tuple[str, str | None, Any]], Any, str | None, str | None]:
        """外部连接视图一侧的前十：[(预制体名, 资源枚举名, 数量)]、合计、原因码、说明。"""
        stem = f"outsideInfo.top{'Import' if side == '进口' else 'Export'}"
        names, reason, detail = self.read(_Check("outsideConnections", f"{stem}Names"))
        if not reason:
            chart, reason, detail = self.read(_Check("outsideConnections", f"{stem}Data"))
        if reason:
            return [], None, reason, detail
        values = _at(chart, "values")
        if not isinstance(names, list) or not isinstance(values, list) or len(names) != len(values) \
                or not all(_num(v) for v in values):
            return [], None, "BINDING_MISSING", f"{stem} 的名称和数量对不上"
        return [(str(n), self.resource_ids.get(str(n)), v) for n, v in zip(names, values)], _at(chart, "total"), None, None


def _part(name: str, fact: Any, panel: Any = None, reason: str | None = None, detail: str | None = None, *,
          binding: str | None = None, tolerance: tuple[float, float] = (0, 0)) -> dict[str, Any]:
    """比一个数字。任何一边没有读数、或类型不同，都算取不到。"""
    limit = None
    if reason is None and fact is None:
        reason = "FACT_MISSING"
    if reason is None:
        if _num(fact) and _num(panel):
            limit = max(tolerance[0], tolerance[1] * abs(fact))
            same = abs(fact - panel) <= limit
        elif isinstance(fact, (bool, str)) and type(fact) is type(panel):
            same = fact == panel
        else:
            reason, detail = "BINDING_MISSING", f"读数类型对不上：{fact!r} 与 {panel!r}"
    return {"name": name, "fact": fact, "panel": panel, "binding": binding, "tolerance": limit,
            "status": "unavailable" if reason else "match" if same else "mismatch", "reason": reason,
            **({"detail": detail} if detail else {})}


def _compare(name: str, fact: Any, check: _Check, panel: _Panel) -> dict[str, Any]:
    return _part(name, fact, *panel.read(check), binding=check.binding, tolerance=check.tolerance)


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _no_unknown_assets(section: dict[str, Any]) -> bool:
    unknown = section.get("unknownPrefabCount")
    return _count(unknown) and unknown == 0


def _icon_counts(snapshot: dict[str, Any]) -> tuple[dict[str, int], str | None]:
    """(各种图标的个数, 不能用的原因)。个数是桥逐个数图标实体得来的，不受清单条数上限影响。"""
    block = snapshot.get("notifications")
    counts = block.get("countsByType") if isinstance(block, dict) else None
    if not isinstance(counts, dict) or not all(_count(n) for n in counts.values()):
        return {}, "快照里没有图标计数"
    total, unknown = block.get("total"), block.get("unknownPrefabCount")
    if not _count(total) or total != sum(counts.values()) or not _count(unknown) or unknown != 0 or "<unknown>" in counts:
        return {}, "有图标认不出种类，个数不全"
    frame = _at(snapshot, f"{BLOCK}.frameIndex")
    if not _num(frame) or any(_at(snapshot, f"coverage.{key}") != frame for key in ("start_frame", "end_frame")):
        return {}, "图标和城市读数不是同一帧"
    return counts, None


def _icon_part(name: str, value: Any, check: _Icon, data: Any, snapshot: dict[str, Any]) -> dict[str, Any]:
    counts, why = _icon_counts(snapshot)
    others = [_at(data, path) for path in check.others]
    if not why and not all(_count(n) for n in others):
        why = "同一种图标还挂在别的楼上，那部分没读到"
    if not why and any(n for n, path in zip(others, check.others) if path.startswith("unknownPrefab.")):
        why = "有的楼读不出是不是住宅"
    if why or value is None:
        return _part(name, value, reason="ICON_UNREAD" if value is not None else None, detail=why)
    if value == 0 and not sum(others) and not counts.get(check.name):
        return _part(name, value, reason="ICON_ZERO")
    shown = counts.get(check.name, 0) - sum(others)
    if check.wider and _num(value) and shown > value:
        return _part(name, value, reason="ICON_ONLY", detail=f"图标有 {shown} 个，比读数多：{check.wider}，分不开")
    part = _part(name, value, shown, binding=f"notifications.countsByType.{check.name}")
    if part["status"] == "mismatch" and shown > value:
        part["detail"] = "图标刚摘掉时有一小段消失动画，仍会被数到；停住几秒后重新采集再对"
    return part


def _education_parts(row: dict[str, Any], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    stem = f"educationInfo.{row.get('level')}"
    return "R", [_compare("students", row.get("students"), _Check("education", f"{stem}StudentCount"), panel),
                 _compare("capacity", row.get("capacity"), _Check("education", f"{stem}Capacity"), panel),
                 _compare("eligible", row.get("eligible"),
                          _Check("education", f"{stem}Eligible", tolerance=(2, 1e-3)), panel)]


def _company_parts(row: tuple[str, Any], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    sector, data = row
    return "H", [_compare("averageProfitabilityRaw", _at(data, "averageProfitabilityRaw"),
                          _Check("company", f"companyInfoview.{sector}Profitability", tolerance=(0.06, 0), key="current"), panel),
                 *(_part(key, _at(data, key), reason="NO_PANEL") for key in ("companies", "unprofitablePercent"))]


def _resource_parts(row: dict[str, Any], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    name = str(row.get("resource"))
    if name == "groundWater":
        return "R", [_part(key, row.get(key), reason="NO_PANEL") for key in ("available", "remainingPercent", "polluted")]
    # 面板的木材统计全图的树，其余只算已购地块。
    key = "availableWholeMap" if name == "forest" else "available"
    return "R" if name == "forest" else "H", [
        _compare(key, row.get(key), _Check("naturalResources", f"naturalResourceInfo.available{name[:1].upper()}{name[1:]}",
                                           tolerance=(1, 1e-3)), panel),
        _part("remainingPercent", row.get("remainingPercent"), reason="NO_PANEL")]


_TRANSIT = _Check("transport", "transportInfo.summaries", key="passengerSummaries")


def _transit_parts(row: dict[str, Any], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    shown, reason, detail = panel.read(_TRANSIT)
    found = next((s for s in _rows(shown) if s.get("id") == row.get("mode")), None)
    if not reason and found is None:
        reason, detail = "BINDING_MISSING", f"面板没有名为 {row.get('mode')} 的公交方式"
    return "S", [_part(key, row.get(key), _at(found, shown_key), reason, detail, binding=f"{_TRANSIT.binding}.{shown_key}")
                 for key, shown_key in (("citizensPerMonth", "citizenCount"), ("touristsPerMonth", "touristCount"))]


_FACTORS = _Check("cityInfo", "cityInfo.happinessFactors", tolerance=(0.51, 0))  # 面板取整，Facts 留两位小数


def _factor_parts(row: dict[str, Any], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    shown, reason, detail = panel.read(_FACTORS)
    value, weight = row.get("value"), None
    if not reason and not isinstance(shown, list):
        reason = "BINDING_MISSING"
    if not reason:
        # 取整为 0 的项面板不显示，按 0 比。
        weight = next((s.get("weight") for s in _rows(shown) if s.get("factor") == row.get("factor")), 0)
        last = min((abs(s["weight"]) for s in _rows(shown) if _num(s.get("weight"))), default=0)
        if weight == 0 and len(shown) >= 10 and _num(value) and _FACTORS.tolerance[0] < abs(value) <= last + _FACTORS.tolerance[0]:
            weight, reason = None, "TOP10_CUT"
    return "S", [_part("value", value, weight, reason, detail, binding=_FACTORS.binding, tolerance=_FACTORS.tolerance)]


_TRADE_FIELDS = {"进口": ("monthlyImport", "panelTopImportTotal", "panelImportPercent"),
                 "出口": ("monthlyExport", "panelTopExportTotal", "panelExportPercent")}


def _trade_parts(row: tuple[str, dict[str, Any]], facts: dict[str, Any], panel: _Panel) -> tuple[str, list[dict[str, Any]]]:
    side, data = row
    amount_key, total_key, share_key = _TRADE_FIELDS[side]
    top, total, reason, detail = panel.top_ten(side)
    amount, lost, note = None, reason, detail
    if not reason:
        amount = next((v for _, resource, v in top if resource == data.get("resource")), None)
        unmapped = [name for name, resource, v in top if resource is None and v]
        if amount is None and unmapped:
            lost, note = "BINDING_MISSING", f"resourceIds 没有 {'、'.join(unmapped)} 的映射"
        elif amount is None and len(top) >= 10 and _num(data.get(amount_key)) and data[amount_key] <= min(v for _, _, v in top):
            lost = "TOP10_CUT"
        elif amount is None:
            amount = 0
    share = amount / total * 100 if _num(amount) and _num(total) and total > 0 else None
    parts = [_part(amount_key, data.get(amount_key), amount, lost, note),
             _part(total_key, _at(facts, f"trade.{total_key}"), total, reason, detail),
             _part(share_key, data.get(share_key), share, lost, note, tolerance=(0.1, 0))]
    if side == "进口":
        parts.append(_part("importSharePercent", data.get("importSharePercent"), reason="NO_PANEL"))
    return "H", parts


# _reading_rows() 各分区的检查函数或取不到的原因；没登记的分区一律取不到。
_ROW_CHECKS: dict[str, Callable[[Any, dict[str, Any], _Panel], tuple[str, list[dict[str, Any]]]] | str] = {
    "education": _education_parts, "companies": _company_parts, "naturalResources": _resource_parts,
    "transit": _transit_parts, "happiness": _factor_parts, "trade": _trade_parts,
    "electricity": "NEEDS_SELECTION", "water": "NEEDS_SELECTION", "leisure": "NEEDS_SELECTION",
    "pollutionSources": "NEEDS_SELECTION", "roadTypes": "NO_PANEL", "serviceCoverage": "NO_PANEL",
}
# 上面整行没有规则的分区，这一行显示的数在源码核对结论里对应的字段；其余分区按数字名对应。
_SOURCE_FIELDS = {"electricity": ("transformers.items",), "water": ("pumps.items",), "leisure": ("facilities",),
                  "pollutionSources": ("topSources",), "serviceCoverage": ("services",),
                  "roadTypes": ("types.carLanes", "types.speedLimitKmh", "types.isHighway")}
# 只有这几种“取不到”是游戏本来就没有可比的数，才轮得到源码核对；面板或图标该有而没读到的不算。
_SOURCE_REASONS = {"NO_PANEL", "ICON_ONLY", "ICON_ZERO", "NEEDS_SELECTION", "SCOPE_DIFFERS"}
# 从差到好；一行取最差的。empty 是桥没给出数，unchecked 是没有结论或结论已失效。
_GRADES = ("empty", "unchecked", "differs", "unknown", "own_total", "same")


def _source_check(parts: list[dict[str, Any]], keys: list[tuple[str, ...]],
                  known: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """这一行取不到的数字在源码核对里的结论；取最差的一个。有不符的、或本该读到却没读到的行返回 None。

    keys 和 parts 一一对应：每个数字对应的结论，一个数字可以有几条。
    """
    need = [(p, key) for p, mine in zip(parts, keys) if p["status"] != "match" for key in mine]
    if not need or any(p["reason"] not in _SOURCE_REASONS for p, _ in need):
        return None
    found = [known.get(key) or {} for _, key in need]
    empty = any(p["fact"] is None and not row.get("null_ok") or "None" in str(p["fact"] or "")
                for (p, _), row in zip(need, found))
    graded = ["empty"] if empty else [row.get("verdict") or "unchecked" for row in found]
    return {"keys": [key for _, key in need], "verdict": min(graded, key=_GRADES.index)}


def _panel_only_rows(facts: dict[str, Any], panel: _Panel, listed: set[tuple[str, str]],
                     ) -> list[tuple[str, str, str, str, Any]]:
    """该有而 Facts 没给、或面板上有而清单没列的行。少了这些，漏读的项会因为没有行而放行。"""
    out = []

    def add(section: str, where: str, label: str, data: Any) -> None:
        if section in facts and (section, label) not in listed:
            out.append((section, where, label, "没读到", data))

    for level in ("elementary", "highSchool", "college", "university"):
        add("education", "教育信息视图", level, {"level": level})
    for shown in _rows(panel.read(_TRANSIT)[0]):
        if shown.get("citizenCount") or shown.get("touristCount"):
            add("transit", "公共交通信息视图", str(shown.get("id")), {"mode": shown.get("id")})
    # Facts 列出全部非零因素和有产销的资源，清单里没有就等于 0。
    known = {r.get("factor"): r for r in _rows(_at(facts, "happiness.factors"))}
    for shown in _rows(panel.read(_FACTORS)[0]):
        name = shown.get("factor")
        add("happiness", "幸福度提示框", str(name), known.get(name) or {"factor": name, "value": 0})
    known = {r.get("resource"): r for r in _rows(_at(facts, "trade.resources"))}
    for side, (amount_key, _, share_key) in _TRADE_FIELDS.items():
        for name, resource, amount in panel.top_ten(side)[0]:
            if amount:
                add("trade", f"外部连接信息视图（{side}前十）", f"{side} {resource or name}",
                    (side, known.get(resource) or {"resource": resource, amount_key: 0, share_key: 0}))
    return out


def _landfill_hint(garbage: dict[str, Any], part: dict[str, Any]) -> str | None:
    """面板的 UpdateGarbageJob 在循环里不清零单座存量：每座填埋场记入时，带着同一数据块里排在它前面的运营中设施。"""
    listed = garbage.get("facilities")
    running = [r for r in _rows(listed) if (r.get("efficiencyPercent") or 0) > 0]
    if part["status"] != "mismatch" or part["panel"] <= part["fact"] or len(running) < 2 or _truncated(listed):
        return None
    # 能显示的最大值：焚烧厂等全排在填埋场前面，填埋场按存量从大到小排。
    stores = sorted((r.get("stored") or 0 for r in running if r.get("longTermStorage") is True), reverse=True)
    others = sum(r.get("stored") or 0 for r in running if r.get("longTermStorage") is not True)
    if not stores:
        return None
    # 效率按整数给，接近 0 的填埋场桥的合计里可能算、也可能没算。
    whole = sum(r.get("stored") or 0 for r in _rows(listed) if r.get("longTermStorage") is True)
    if not sum(stores) - part["tolerance"] <= part["fact"] <= whole + part["tolerance"]:
        return (f"桥自己的合计与各填埋场存量之和（{sum(stores) / 1000:,.2f} t）对不上，请当作桥的读数错误核对，"
                "不要按游戏面板的已知问题放过")
    most = others * len(stores) + sum(value * (len(stores) - i) for i, value in enumerate(stores))
    if part["panel"] > most + part["tolerance"]:
        return f"差额超出游戏面板重复累加能解释的范围（按各设施存量最多显示 {most / 1000:,.2f} t），请当作读数错误核对"
    return (f"游戏面板有已知问题：多座垃圾设施时，填埋已用会重复计算而偏大（本城最多显示 {most / 1000:,.2f} t）；"
            "请逐座点开填埋场，把存量加起来核对")


def _refuse_reason(snapshot: Any) -> str | None:
    """两块读数不是同一版本、同一座城市、同一个暂停时刻时，逐行比没有意义。"""
    facts, panel = ((snapshot.get(name) if isinstance(snapshot, dict) else None) for name in (BLOCK, PANEL_BLOCK))
    if panel is None:
        return f"快照里没有 {PANEL_BLOCK}：旧桥没有 /city/panels，或这次没读到"
    errors = validate_block(facts) + validate_panel_block(panel)
    if errors:
        return "；".join(errors)
    for key in ("gameVersion", "bridgeVersion", "cityName", "frameIndex", "framesSinceLoad"):
        if facts.get(key) is None or facts.get(key) != panel.get(key):
            return f"两块读数的 {key} 不同或缺失：{facts.get(key)!r} 与 {panel.get(key)!r}"
    for block in (facts, panel):
        if block.get("simulationPaused") is not True:
            return "读数时没有暂停，请暂停后重新采集"
        if block.get("stalenessWarning"):
            return f"读档后模拟还没跑够：{block['stalenessWarning']}"
    return None


def reconcile(snapshot: Any, only: list[str] | None = None) -> dict[str, Any]:
    """逐行比对桥的读数和界面绑定。只给结论，从不写登记；拒绝对账时抛 ValueError。"""
    refused = _refuse_reason(snapshot)
    if refused:
        raise ValueError(f"不能对账：{refused}")
    names = [n for n in snapshot[BLOCK]["sections"] if not only or n in only]
    unknown = sorted(set(only or ()) - set(names))
    if unknown:
        raise ValueError(f"快照里没有这些分区：{'、'.join(unknown)}")
    facts, panel, rows = sections(snapshot), _Panel(snapshot[PANEL_BLOCK]), []
    source = _source()
    accepted = source.accepted()
    # 源码核对只能确定算法。原生分区没有明确读到未知资产为 0 时，不能据此补证。
    known = {name: source.verdicts(*versions(snapshot), name) if _no_unknown_assets(snapshot[BLOCK]["sections"][name]) else {}
             for name in names}

    def add(section: str, where: str, label: str, reading: str, origin: str | None, parts: list[dict[str, Any]],
            keys: list[tuple[str, ...]], hint: str | None = None) -> None:
        # 取最差的一个数字；没有任何数字可比的行不能算一致。
        worst = next((p for status in ("mismatch", "unavailable") for p in parts if p["status"] == status), None)
        if not parts:
            worst = {"status": "unavailable", "reason": "NO_RULE"}
        rows.append({"section": section, "panel": where, "label": label, "reading": reading,
                     "status": worst["status"] if worst else "match", "reason": worst["reason"] if worst else None,
                     "origin": origin, "parts": parts, "hint": hint or (worst or {}).get("detail"),
                     "source": _source_check(parts, keys, known[section])})

    for section, where, label, field, show in _table_rows():
        if section not in names:
            continue
        value, check = _at(facts, f"{section}.{field}"), _PANEL_CHECKS.get(f"{section}.{field}", "NO_RULE")
        part = (_compare(field, value, check, panel) if isinstance(check, _Check)
                else _icon_part(field, value, check, facts.get(section), snapshot) if isinstance(check, _Icon)
                else _part(field, value, reason="FACT_MISSING" if value is None else check))
        add(section, where, label, "没读到" if value is None else show(value), getattr(check, "origin", None), [part],
            [(f"{section}.{field}",)], _landfill_hint(facts[section], part) if (section, field) == ("garbage", "landfill.stored") and section in facts else None)
    listed = [r for r in _reading_rows(facts) if r[0] in names]
    listed += [r for r in _panel_only_rows(facts, panel, {(r[0], r[2]) for r in listed}) if r[0] in names]
    for section, where, label, reading, data in listed:
        check = _ROW_CHECKS.get(section, "NO_RULE")
        origin, parts = check(data, facts, panel) if callable(check) else (None, [_part(label, reading, reason=check)])
        stem = f"{section}.{label}." if section == "naturalResources" else f"{section}."
        add(section, where, label, reading, origin, parts,
            [tuple(stem + field for field in _SOURCE_FIELDS.get(section, (part["name"],))) for part in parts])

    summary, failed = {}, _failed(snapshot)
    fields = {f"{section}.{field}": label for section, _, label, field, _ in _table_rows()}
    for name in names:
        mine = [r for r in rows if r["section"] == name]
        rest = _unchecked(mine, accepted)
        blockers = [f"{r['label']}：{'不符' if r['status'] == 'mismatch' else REASONS[r['reason']]}" for r in rest]
        if name in failed:
            blockers.append(f"桥读取失败：{failed[name]}")
        else:
            if not mine:
                blockers.append("没有可对的行")
            zero = _hollow(name, facts.get(name))
            if name not in _MUST_HAVE and name != "settings" and not any(
                    _nonzero(p["fact"]) for r in mine for p in r["parts"]):
                zero = ["全部读数"]
            if zero:
                named = "、".join(fields.get(f"{name}.{p}", _FIELD_NAMES.get(p, p)) for p in zero)
                blockers.append(f"{named} 为 0 或没有内容，对上也说明不了口径")
        if snapshot.get("synthetic") is not False:
            blockers.append(NOT_LIVE)
        summary[name] = {**{s: sum(r["status"] == s for r in mine) for s in ("match", "mismatch", "unavailable")},
                         "registrable": not blockers, "blockers": blockers, "row_blockers": len(rest),
                         # 市长同意源码核对后能不能登记：前一项只认 same，后一项连 own_total 也认。
                         "registrable_with_source": not blockers[len(rest):] and not _unchecked(mine, {source.SAME}),
                         "registrable_with_own_totals":
                             not blockers[len(rest):] and not _unchecked(mine, {source.SAME, source.OWN_TOTAL})}
    canonical = json.dumps({key: snapshot.get(key) for key in (BLOCK, PANEL_BLOCK, "notifications", "coverage")},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"schema_version": 1, "rules_version": RECONCILE_RULES_VERSION, "ok": True, "versions": list(versions(snapshot)),
            "source_accepted": sorted(accepted), "save_id": snapshot.get("save_id"), "run_id": snapshot.get("run_id"), "frame": snapshot[BLOCK]["frameIndex"],
            "blocks_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(), "rows": rows, "sections": summary}


def _unchecked(rows: list[dict[str, Any]], accepted: Any) -> list[dict[str, Any]]:
    """没对上、源码核对也不算数的行。"""
    return [r for r in rows if r["status"] != "match" and not (r["source"] and r["source"]["verdict"] in accepted)]


def _same_source(report: dict[str, Any], section: str | None = None) -> int:
    return sum(r["status"] == "match" and r["origin"] == "S" and section in (None, r["section"]) for r in report["rows"])


def confirm_batch(snapshot: dict[str, Any], check: str | Path, names: list[str], *, checked_by: str,
                  path: Path | None = None) -> dict[str, Any]:
    """登记全部对上的分区。对账文件只证明核对人看过哪一次结果，能不能登记以现算的为准。"""
    if not checked_by.strip():
        raise ValueError("登记必须写明核对人")
    try:
        raw = Path(check).read_bytes()
    except OSError as exc:
        raise ValueError(f"读不到对账文件 {check}：{exc}") from exc
    claimed = json.loads(raw)
    if not isinstance(claimed, dict) or not isinstance(claimed.get("sections"), dict):
        raise ValueError(f"{check} 不是 reconcile 产出的对账文件")
    report = json.loads(json.dumps(reconcile(snapshot, list(claimed["sections"]))))
    if claimed != report:
        different = sorted(k for k in {*claimed, *report} if claimed.get(k) != report.get(k))
        raise ValueError(f"对账文件与这份快照重算的结果不同（{'、'.join(different)}），请重新对账")
    ready = [n for n, s in report["sections"].items() if s["registrable"]]
    blocked = {n: _at(report["sections"].get(n), "blockers") or ["不在这次对账范围"] for n in names if n not in ready}
    if blocked or not ready:
        raise ValueError("没有登记任何分区：" + ("；".join(f"{n}（{'；'.join(why)}）" for n, why in blocked.items())
                                         or "没有一个分区全部对上"))
    method = {n: _batch_method(report, n) for n in names or ready}
    # 已有的登记不靠开关，换成靠源码核对的，关掉开关就连它也没了。
    kept = [n for n in method if n in _standing(snapshot, path) and method[n].get("source_keys")]
    names = names or [n for n in method if n not in kept]
    if not names or set(names) & set(kept):
        raise ValueError(f"没有登记任何分区：{'、'.join(kept)} 在这个版本下已有不靠源码核对的登记，不用再登，也不能盖掉")
    return confirm(snapshot, names, checked_by=checked_by, path=path,
                   evidence=f"{check} sha256={hashlib.sha256(raw).hexdigest()}", method=method)


def _batch_method(report: dict[str, Any], section: str) -> dict[str, Any]:
    """登记里写明每一行凭什么算数：panel 和面板对上，icon 和图标个数对上，source 按源码核对，
    source_own_total 是源码核对里合计或门槛由桥自己定的。"""
    mine = [r for r in report["rows"] if r["section"] == section]
    keys = sorted({key for r in mine if r["status"] != "match" for key in r["source"]["keys"]})
    basis = {f"{r['panel']}｜{r['label']}":
             ("source" if r["source"]["verdict"] == _source().SAME else "source_own_total") if r["status"] != "match" else
             "icon" if str(r["parts"][0]["binding"]).startswith("notifications.") else "panel" for r in mine}
    return {"method": "panel_and_source" if keys else "panel_reconcile", "rules_version": report["rules_version"],
            "same_source_rows": _same_source(report, section), "row_basis": basis,
            **({"source_keys": keys} if keys else {})}


def _manual_method(snapshot: dict[str, Any], names: list[str], explain: dict[str, str]) -> dict[str, dict[str, Any]]:
    """人工登记的附加记录：快照自己就能看出的不符，核对人要逐行写明为什么仍然登记。"""
    out: dict[str, dict[str, Any]] = {name: {"method": "manual"} for name in names}
    off: list[dict[str, Any]] = []
    if PANEL_BLOCK in snapshot:
        try:
            off = [r for r in reconcile(snapshot, names)["rows"] if r["status"] == "mismatch"]
        except ValueError as exc:
            for record in out.values():
                record["panel_check"] = str(exc)
    given: dict[int, list[str]] = {}
    unknown, shared = [], []
    for key, reason in explain.items():
        hits = [i for i, r in enumerate(off) if key.strip().replace("|", "｜") in _explain_names(r)]
        if len(hits) != 1:
            (shared if hits else unknown).append(key)
        elif reason.strip():
            given.setdefault(hits[0], []).append(reason.strip())
    shown = [_shown(r["section"], r["label"]) for r in off]
    missing = [f"--explain \"{name if shown.count(name) == 1 else _ZH_SECTIONS.get(r['section'], r['section']) + '｜' + name}"
               "=<理由>\"" for i, (r, name) in enumerate(zip(off, shown)) if i not in given]
    if missing or unknown or shared:
        raise ValueError("；".join(text for text in (
            missing and f"这些行与面板不符，每行都要写明理由，复制后填上理由：{' '.join(missing)}",
            shared and f"这些写法对上了几个分区的行，请加“分区｜”前缀：{'、'.join(shared)}",
            unknown and f"没有这些不符行，不必解释：{'、'.join(unknown)}") if text))
    for i, row in enumerate(off):
        out[row["section"]].setdefault("explanations", {})[row["label"]] = "；".join(dict.fromkeys(given[i]))
    return out


_PART_NAMES = {  # 一行含多个数字时，清单里对每个数字的称呼
    "students": "在校", "capacity": "容量", "eligible": "预计就读", "averageProfitabilityRaw": "平均盈利",
    "available": "可用", "availableWholeMap": "可用", "citizensPerMonth": "市民", "touristsPerMonth": "游客",
    "monthlyImport": "进口量", "panelTopImportTotal": "前十合计", "panelImportPercent": "占进口",
    "monthlyExport": "出口量", "panelTopExportTotal": "前十合计", "panelExportPercent": "占出口",
}
# 清单里的中文称呼。幸福度因素、货物、建筑、道路和服务的游戏译名没有核实，保留内部名。
_ZH_SECTIONS = {
    "settings": "设置", "climate": "气候", "population": "人口", "electricity": "电力", "water": "供水排污",
    "garbage": "垃圾", "healthcare": "医疗殡葬", "safety": "治安消防", "housing": "住房", "workplaces": "就业",
    "happiness": "幸福度", "leisure": "休闲旅游", "parking": "停车", "transit": "公共交通", "trade": "进出口贸易",
    "education": "教育", "companies": "企业", "naturalResources": "自然资源", "pollutionSources": "污染源",
    "roadTypes": "道路类型", "serviceCoverage": "服务覆盖",
}
_ZH_LABELS = {
    "education": {"elementary": "小学", "highSchool": "高中", "college": "学院", "university": "大学"},
    "companies": {"commercial": "商业", "industrial": "工业", "office": "办公"},
    "transit": {"Bus": "公交车", "Train": "火车", "Taxi": "出租车", "Tram": "有轨电车", "Ship": "轮船",
                "Airplane": "飞机", "Subway": "地铁", "Ferry": "渡轮"},
    "naturalResources": {"fertility": "肥沃土地", "ore": "矿石", "oil": "石油", "fish": "鱼类", "forest": "森林",
                         "groundWater": "地下水"},
}
# _MUST_HAVE 里没有单独清单行的字段。
_FIELD_NAMES = {"levels": "各级学校人数", "factors": "幸福度因素", "resources": "资源列表", "facilities": "休闲设施",
                "topSources": "污染源列表", "types": "道路类型", "services": "服务覆盖",
                "bySector.commercial.companies": "商业企业数", "averageSurfaceWind.speed": "地表风速"}


def _shown(section: str, label: str) -> str:
    return _ZH_LABELS.get(section, {}).get(label, label)


def _explain_names(row: dict[str, Any]) -> set[str]:
    """--explain 认的写法：内部名或清单里的中文名，可带清单里的数字称呼和分区前缀。"""
    section = row["section"]
    labels = {row["label"], _shown(section, row["label"])}
    if len(row["parts"]) > 1:
        labels |= {f"{label}（{_PART_NAMES.get(p['name'], p['name'])}）" for label in labels for p in row["parts"]}
    return labels | {f"{s}｜{label}" for s in (section, _ZH_SECTIONS.get(section, section)) for label in labels}


def _blocked(report: dict[str, Any]) -> dict[str, list[str]]:
    """逐行结果之外还拦着登记的原因；blockers 前 row_blockers 条与拦着登记的行一一对应。"""
    out = {}
    for name, summary in report["sections"].items():
        why = [b for b in summary["blockers"][summary["row_blockers"]:] if b != NOT_LIVE]
        if why:
            out[name] = why
    return out


def _checklist(report: dict[str, Any], snapshot: dict[str, Any]) -> str:
    """交给市长的清单：只列还要人看的行，已对上的折成一句。"""
    shows = {(section, label): show for section, _, label, _, show in _table_rows()}

    def cells(row: dict[str, Any], part: dict[str, Any]) -> tuple[str, str, str]:
        """桥的读数、面板读数、差，按屏幕上的单位写。"""
        fact, panel = part["fact"], part["panel"]
        show = shows.get((row["section"], row["label"]), str)
        if not _num(fact):
            return show(fact), show(panel), "—"
        if part["name"] == "averageProfitabilityRaw":  # 内部刻度 0–255，屏幕上是盈利条
            a, b, gap = (v * 100 / 255 for v in (fact, panel, panel - fact))
            digits = 1 if f"{a:.1f}" != f"{b:.1f}" else 3
            return f"{a:.{digits}f}%", f"{b:.{digits}f}%", f"{gap:.{digits}f} 个百分点"
        gap = round(panel - fact, 4)
        if show(fact) != show(panel):
            return show(fact), show(panel), show(gap)
        # 换算后看不出差别时给原始值。
        return (*(str(round(v, 3) if isinstance(v, float) else v) for v in (fact, panel)), str(gap))

    def title(name: str) -> str:
        return f"{_ZH_SECTIONS.get(name, name)}（{name}）"

    def table(head: tuple[str, ...], body: list[tuple[Any, ...]]) -> list[str]:
        if not body:
            return ["无。", ""]
        return [f"| {' | '.join(head)} |", "|" + "---|" * len(head),
                *(f"| {' | '.join(str(cell) for cell in line)} |" for line in body), ""]

    groups = {status: [r for r in report["rows"] if r["status"] == status] for status in ("match", "mismatch", "unavailable")}
    ready = [n for n, s in report["sections"].items() if s["registrable"]]
    waiting = _unchecked(groups["unavailable"], report["source_accepted"])
    sourced = len(groups["unavailable"]) - len(waiting)
    off = []
    for row in groups["mismatch"]:
        for part in (p for p in row["parts"] if p["status"] == "mismatch"):
            label = _shown(row["section"], row["label"])
            if len(row["parts"]) > 1:
                label += f"（{_PART_NAMES[part['name']]}）"
            hint = row["hint"] or ""
            if part["name"] in ("monthlyImport", "monthlyExport", "panelTopImportTotal", "panelTopExportTotal"):
                hint = "面板不显示数量，只看占比"
            off.append((_ZH_SECTIONS.get(row["section"], row["section"]), row["panel"], label, *cells(row, part), hint, ""))
    facts, failed, blocked = sections(snapshot), _failed(snapshot), _blocked(report)
    # 读取失败或读数为 0 的分区，手工登记同样会被拒，不让人白抄它们取不到的行。
    dead = {n for n in report["sections"] if n in failed or _hollow(n, facts.get(n))}
    look = [(_ZH_SECTIONS.get(r["section"], r["section"]), r["panel"], _shown(r["section"], r["label"]), r["reading"],
             REASONS[r["reason"]], "、".join(_PART_NAMES[p["name"]] for p in r["parts"] if p["status"] == "match"), "", "")
            for r in waiting if r["section"] not in dead]
    notes = ["这份不是真机快照，任何分区都不能登记。", ""] if snapshot.get("synthetic") is not False else []
    if blocked:
        notes += ["下面这些分区即使逐行对上也不能批量登记，换到有实际数据的城市或重新采集后再对：", "",
                  *table(("分区", "原因"), [(title(n), "；".join(why).replace("|", "/").replace("\n", " ")
                                          + ("（手工登记也会被拒，第 3 段不列它的行）" if n in dead else ""))
                                         for n, why in blocked.items()])]
    units = [(where, name, "没读到" if value is None else show(value), "", "") for where, name, value, show in (
        ("电力信息视图", "发电", _at(facts, "electricity.production"), lambda v: f"{v / POWER_UNITS_PER_MW:,.2f} MW"),
        ("垃圾信息视图", "每月产生量", _at(facts, "garbage.accumulationRate"), lambda v: f"{v / 1000:,.2f} t/月"),
        ("水务信息视图", "用水量", _at(facts, "water.freshConsumption"), lambda v: f"{v:,} m³/月"))]
    lines = ["## 1 可批量登记的分区", "", "、".join(title(n) for n in ready) or "无。", "",
             f"已对上 {len(groups['match'])} 行，不再列出；其中 {_same_source(report)} 行两边读的是游戏同一个缓存，"
             "只证明取对了项，不证明口径。", "",
             *([f"另有 {sourced} 行按市长同意的源码核对算数，不再列出。", ""] if sourced else []), *notes,
             "## 2 不符，请市长判断", "",
             "按“在哪里看”打开游戏里对应的画面。在“市长判断”栏写屏幕上实际是哪个数（桥的、面板的，或另写看到的数）；"
             "仍要登记这个分区时，把理由也写在这一栏。", "",
             *table(("分区", "在哪里看", "项目", "桥的读数", "面板读数", "差（面板−桥）", "提示", "市长判断"), off),
             "## 3 自动取不到，请人看", "",
             "“面板读数”栏抄屏幕上看到的数（没有同样的数字就写看到的情况），“一致？”栏填 是 / 否 / 看不到。", "",
             "- 原因是“没有面板”或“面板只列前十”的，游戏里不一定显示得出来，找不到就填“看不到”。",
             "- “已对上的部分”里列出的数字不用再看。",
             "- 原因是“图标也是 0”的：看一眼地图，没有这种提示图标就填“是”。",
             "- 项目里带 x、z 坐标的：游戏界面不显示坐标，请让助手把镜头移过去，再点选那座建筑。",
             "- 仍是英文的名字（幸福度因素、货物、建筑、道路、服务等）是游戏内部名，没有自行翻译；"
             "认不出时把游戏语言临时切成英文对照。", "",
             *table(("分区", "在哪里看", "项目", "桥的读数", "原因", "已对上的部分", "面板读数", "一致？"), look),
             "## 4 单位抽看", "",
             "对账比的是原始值，屏幕上的单位请各看一眼：“面板读数”栏抄屏幕上的数和单位，“一致？”栏填 是 / 否。", "",
             *table(("在哪里看", "项目", "桥的读数", "面板读数", "一致？"), units)]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="/city/facts 读数对表与登记")
    sub = ap.add_subparsers(dest="command", required=True)
    for name, text in (("table", "列出要在游戏里比对的数字"), ("confirm", "登记已由人比对一致的分区"),
                       ("reconcile", "用桥读到的界面读数自动对账，只列要人看的行，不登记"),
                       ("confirm-batch", "登记自动对账全部对上的分区")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--input", "-i", required=True, help="capture_snapshot.py 产出的快照")
        p.add_argument("--section", action="append", default=[], help="分区名，可重复；confirm 必填，不支持通配")
        if name in ("table", "reconcile"):
            p.add_argument("--out", help="另存一份 Markdown 对表清单，交给市长逐项填写")
        else:
            p.add_argument("--checked-by", required=True, help="核对人")
        if name == "reconcile":
            p.add_argument("--evidence-out", required=True, help="对账结果 JSON 的保存位置，交给 confirm-batch")
        elif name == "confirm-batch":
            p.add_argument("--check", required=True, help="reconcile 对同一快照产出的对账 JSON")
        elif name == "confirm":
            p.add_argument("--evidence", required=True, help="面板截图或填好的对表清单的位置")
            p.add_argument("--explain", action="append", default=[], metavar="行名=理由",
                           help="自动对账不符的行仍要登记时，逐行写明理由")
    args = ap.parse_args(argv)
    snapshot = load_json(args.input)
    stale = _at(snapshot, f"{BLOCK}.stalenessWarning")
    if stale:
        dump_json({"ok": False, "error": f"读档后模拟还没跑够，读数可能是旧值：{stale}",
                   "next": "在游戏里放开时间约 40 秒（1 倍速）再暂停，重新采集后对表"})
        return 2
    if args.command == "table":
        rows = comparison_table(snapshot, args.section)
        failed = _failed(snapshot)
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
        if args.command == "reconcile":
            return _reconcile_command(snapshot, args)
        if args.command == "confirm-batch":
            record = confirm_batch(snapshot, args.check, args.section, checked_by=args.checked_by)
        else:
            explain = dict(text.split("=", 1) if "=" in text else (text, "") for text in args.explain)
            record = confirm(snapshot, args.section, checked_by=args.checked_by, evidence=args.evidence, explain=explain)
    except ValueError as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json({"ok": True, "file": str(REGISTRY_PATH), "record": record})
    return 0


def _reconcile_command(snapshot: dict[str, Any], args: argparse.Namespace) -> int:
    report = reconcile(snapshot, args.section)
    for target, text in ((args.evidence_out, json.dumps(report, ensure_ascii=False, indent=1)),
                         (args.out, _checklist(report, snapshot))):
        if target:
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).write_text(text + "\n", encoding="utf-8")
    off = [f"{r['section']}｜{r['label']}" for r in report["rows"] if r["status"] == "mismatch"]
    ready = [n for n, s in report["sections"].items() if s["registrable"]]
    more, own = ([n for n, s in report["sections"].items() if s[key] and n not in ready]
                 for key in ("registrable_with_source", "registrable_with_own_totals"))
    dump_json({"ok": True, "evidence": args.evidence_out, "checklist": args.out, "versions": report["versions"],
               "counts": {s: sum(r["status"] == s for r in report["rows"]) for s in ("match", "mismatch", "unavailable")},
               "registrable": ready, "mismatches": off,
               "blocked": _blocked(report), "failed_sections": _failed(snapshot),
               "source_check": {"accepted": report["source_accepted"], "error": _source().approval()[1],
                                "registrable_if_open": more,
                                "registrable_only_with_own_totals": [n for n in own if n not in more]},
               "next": "市长看过清单后：python scripts/city_facts.py confirm-batch --input <同一快照> --check <对账.json> "
                       "--checked-by <核对人>；其余分区按清单人工核对后用 confirm 登记（读取失败或读数为 0 的会被拒）"})
    return 1 if off else 0


if __name__ == "__main__":
    raise SystemExit(main())
