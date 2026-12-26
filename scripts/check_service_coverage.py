#!/usr/bin/env python3
"""check_service_coverage.py — 15 分钟生活圈服务盲区体检与补点建议（精简 JSON）。

项目几何筛查半径（m；见 docs/manual/08-society-and-services.md）：
  primary_school（Elementary School）500 | middle_school（High School，兼容键）1000
  clinic 300 | hospital 1000
  small_park/park 300 | community_park 500 | district_park/large_park/park_15min 1000
  bus_stop 300/500 | bus_hub 1000 | metro 800
  kindergarten 300（仅显式选用，如自定义资产）
默认以小学、高中、附近医疗、公园与地面公交候选站点筛查。医院、分级公园或地铁可按专项选查。
几何覆盖基于直线距离，无法判断游戏服务范围、运营或容量。
小学、附近医疗、小公园判红时，再看同一份快照里游戏自己的读数（city_facts）：齐全且良好就降为提醒，
游戏覆盖不到一半则判红；读数用不上时只按几何覆盖判（市长 2026-12-26，08 册 §4.2）。
输入（文件或 stdin）：
{
  "facilities": [{"id":"s1","type":"primary_school","x":0,"z":0}],
  "demand_points": [{"id":"d1","x":10,"z":10,"weight":1,"kind":"residential"}],   // 或 buildings: [{"x":..,"z":..,"type":"residential"}]
  "blind_spot_grid_m": 200,   // 盲区聚合网格，默认 200 m
  "rules_m": {"primary_school": 500}   // 可选覆盖
}
输出：各设施覆盖率、聚合盲区（质心坐标 + 缺失服务 + 覆盖需求点数量）、按缺口优先级的建议补点坐标（8 m 对齐）。
"""
from __future__ import annotations

import argparse
import math
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (clean_id, dump_json, load_json, num, parse_bool, point, r1,  # noqa: E402
                     raw_identity_values, with_identity)
import city_facts  # noqa: E402
import source_contract as sc  # noqa: E402

RULES_M = {
    "kindergarten": 300.0, "primary_school": 500.0, "middle_school": 1000.0,
    "clinic": 300.0, "hospital": 1000.0,
    "small_park": 300.0, "park": 300.0, "community_park": 500.0,
    "district_park": 1000.0, "large_park": 1000.0, "park_15min": 1000.0,
    "bus_stop": 300.0, "bus_stop_500": 500.0, "bus_hub": 1000.0, "metro": 800.0,
}
REQUIRED_DEFAULT = ["primary_school", "middle_school", "clinic", "small_park", "bus_stop", "bus_stop_500"]
DEFAULT_FACILITY_GROUPS = {
    "clinic": {"clinic", "hospital"},
    "small_park": {"small_park", "park", "community_park", "district_park", "large_park", "park_15min"},
}
OK_PCT = 90.0
WARN_PCT = 70.0
# 服务 -> (游戏里的服务名, 降为提醒要求的游戏覆盖率)。诊所、小学沿用本脚本的 90%；小公园 50%，
# 与 city_facts 的 SERVICE_COVERAGE_LOW 同一条线（市长 2026-12-26 定）。住宅楼和住户都要达到。
GAME_SERVICES = {"clinic": ("Healthcare", OK_PCT), "primary_school": ("Education", OK_PCT),
                 "small_park": ("Park", float(city_facts.COVERAGE_LOW_PCT))}
# 住宅清单与游戏统计对不上、或没有覆盖数据的住宅楼超过这个比例，读数不用。初值，待市长确认。
GAME_UNMATCHED_SHARE = 0.10
# 停用的诊所医院或小学超过这个比例，不降级。初值，待市长确认。
GAME_INACTIVE_SHARE = 0.10
FACILITY_ALIASES = {
    "elementary_school": "primary_school", "school": "primary_school", "小学": "primary_school",
    "high_school": "middle_school", "高中": "middle_school", "中学": "middle_school", "初中": "middle_school",
    "health_clinic": "clinic", "诊所": "clinic",
    "社区卫生服务站": "clinic", "医院": "hospital", "幼儿园": "kindergarten",
    "小游园": "small_park", "社区公园": "community_park", "居住区公园": "district_park",
    "公交站": "bus_stop", "bus": "bus_stop", "busstop": "bus_stop", "地铁": "metro", "地铁站": "metro",
    "subway": "metro", "train": "metro", "rail": "metro", "公交枢纽": "bus_hub",
}


def _norm_type(t: str) -> str:
    t = str(t or "").strip().lower().replace("-", "_").replace(" ", "_")
    return FACILITY_ALIASES.get(t, t)


def _snap(v: float) -> float:
    return round(round(v / 8.0) * 8.0, 1)


def _auto_run_id(prefix: str = "coverage") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _city_from_data(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    c = data.get("city")
    if isinstance(c, dict) and c.get("name") is not None:
        return clean_id(c.get("name"))
    if isinstance(c, str) and c.strip():
        return c.strip()
    cn = data.get("city_name")
    if isinstance(cn, str) and cn.strip():
        return cn.strip()
    for container_key, field in (("city_overview", "cityName"), ("state", "cityName")):
        block = data.get(container_key)
        if isinstance(block, dict) and block.get(field):
            return clean_id(block.get(field))
    return None


def _with_identity_complete(payload: Any, identity: dict[str, Any]) -> Any:
    out = with_identity(payload, identity)
    if isinstance(out, dict):
        rev = clean_id(identity.get("revision"))
        if "revision" not in out:
            out["revision"] = rev
        nested = out.get("identity")
        if isinstance(nested, dict) and "revision" not in nested:
            nested["revision"] = rev
    return out


def _attach_identity(res: dict, *, city: str | None = None, save_id: str | None = None,
                     run_id: str | None = None, synthetic: bool | str | None = None,
                     revision: str | None = None) -> dict:
    """仅当显式传入身份参数时附加身份块；未传时保持旧纯函数返回不变。"""
    if save_id is None and run_id is None and synthetic is None and revision is None:
        return res
    syn_parsed = parse_bool(synthetic) if synthetic is not None else None
    if synthetic is not None and syn_parsed is None:
        res = dict(res)
        res.update({
            "ok": False, "status": "IDENTITY_MISMATCH", "identity_ok": False,
            "identity_errors": ["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"],
            "health_ok": False, "city_health_ok": False,
        })
        summary = res.get("summary")
        if isinstance(summary, dict):
            summary = dict(summary)
            summary["health_ok"] = False
            summary["city_health_ok"] = False
            res["summary"] = summary
    ident = {
        "city": city if city is not None else res.get("city"),
        "save_id": clean_id(save_id),
        "run_id": clean_id(run_id),
        "synthetic": syn_parsed,
        "revision": clean_id(revision),
    }
    return _with_identity_complete(res, ident)


def _resolve_cli_identity(data: Any, args: argparse.Namespace, *, auto_prefix: str) -> dict[str, Any]:
    raw = data if isinstance(data, dict) else {}
    city = getattr(args, "city", None) or _city_from_data(raw)
    save_id = clean_id(getattr(args, "save_id", None))
    req_run_id = clean_id(getattr(args, "run_id", None))
    req_rev = clean_id(getattr(args, "revision", None))
    syn_arg = getattr(args, "synthetic", None)
    syn_parsed = parse_bool(syn_arg) if syn_arg is not None else None

    missing: list[str] = []
    conflicts: list[str] = []
    details: list[str] = []

    def issue(code: str, detail: str) -> None:
        if code not in conflicts:
            conflicts.append(code)
        details.append(f"{code}: {detail}")

    if not save_id:
        missing.append("MISSING_SAVE_ID")
    if syn_arg is None:
        missing.append("MISSING_SYNTHETIC")
    elif syn_parsed is None:
        issue("INVALID_SYNTHETIC", f"CLI --synthetic={syn_arg!r} 必须为明确 true/false")

    def _values(field: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for label, val in raw_identity_values(raw, field):
            v = clean_id(val)
            if v:
                out.append((label, v))
        return out

    sid_vals = _values("save_id")
    if len({v for _, v in sid_vals}) > 1:
        issue("SAVE_ID_MISMATCH", f"输入快照 save_id 自冲突: {sid_vals!r}")
    if save_id:
        for label, v in sid_vals:
            if v != save_id:
                issue("SAVE_ID_MISMATCH", f"{label}={v!r} != CLI save_id={save_id!r}")

    run_vals = _values("run_id")
    if len({v for _, v in run_vals}) > 1:
        issue("RUN_ID_MISMATCH", f"输入快照 run_id 自冲突: {run_vals!r}")
    if req_run_id:
        for label, v in run_vals:
            if v != req_run_id:
                issue("RUN_ID_MISMATCH", f"{label}={v!r} != CLI run_id={req_run_id!r}")
    eff_run_id = req_run_id or (run_vals[0][1] if run_vals else None) or _auto_run_id(auto_prefix)

    syn_vals: list[tuple[str, bool]] = []
    for label, val in raw_identity_values(raw, "synthetic"):
        parsed = parse_bool(val)
        if parsed is None:
            issue("INVALID_SYNTHETIC", f"{label}={val!r} 不是明确布尔值")
        else:
            syn_vals.append((label, parsed))
    if len({v for _, v in syn_vals}) > 1:
        issue("SYNTHETIC_MISMATCH", f"输入快照 synthetic 自冲突: {syn_vals!r}")
    if syn_parsed is not None:
        for label, v in syn_vals:
            if v != syn_parsed:
                issue("SYNTHETIC_MISMATCH", f"{label}={v} != CLI synthetic={syn_parsed}")

    rev_vals = _values("revision")
    if len({v for _, v in rev_vals}) > 1:
        issue("REVISION_MISMATCH", f"输入快照 revision 自冲突: {rev_vals!r}")
    if req_rev:
        for label, v in rev_vals:
            if v != req_rev:
                issue("REVISION_MISMATCH", f"{label}={v!r} != CLI revision={req_rev!r}")
    eff_rev = req_rev or (rev_vals[0][1] if rev_vals else None)

    if conflicts:
        errors = ["IDENTITY_MISMATCH", *conflicts, *missing]
    else:
        errors = list(missing)
    if conflicts:
        status = "IDENTITY_MISMATCH"
    elif missing:
        status = "IDENTITY_REQUIRED"
    else:
        status = "OK"
    identity = {
        "city": city,
        "save_id": save_id,
        "run_id": eff_run_id,
        "synthetic": syn_parsed,
        "revision": eff_rev,
    }
    return {"identity": identity, "errors": list(dict.fromkeys(errors)), "details": details,
            "status": status, "missing": missing, "conflicts": conflicts}


def _identity_error_payload(identity: dict[str, Any], errors: list[str], details: list[str],
                            status: str, *, diagnostic_only: bool = False) -> dict[str, Any]:
    if status == "IDENTITY_REQUIRED":
        msg = ("IDENTITY_REQUIRED: 独立 CLI 必须显式提供 --save-id 与 --synthetic true|false"
               "（run_id 可自动生成）；仅旧诊断场景可显式 --allow-legacy。")
    else:
        msg = "IDENTITY_MISMATCH: " + "; ".join(details or errors)
    payload: dict[str, Any] = {
        "ok": False, "status": status, "identity_ok": False,
        "identity_errors": errors,
        "pipeline_ok": False, "health_ok": False, "city_health_ok": False,
        "build_allowed": False, "manual_review_required": False, "geometry_unverified": False,
        "needs_user_confirmation": True,
        "summary": {
            "status": status, "health_ok": False, "city_health_ok": False,
            "critical_services": [], "warn_services": [], "ok_services": [],
            "manual_review_required": False, "geometry_unverified": False,
        },
        "error": msg,
    }
    if diagnostic_only:
        payload["legacy_diagnostic"] = True
        payload["diagnostic_only"] = True
    return _with_identity_complete(payload, identity)


def _count(value: Any) -> bool:
    return city_facts._num(value) and value >= 0


def _capacity_reading(facts: dict[str, Any], svc: str) -> tuple[str, list[str]]:
    """本级设施的容量和在用情况：（读数，不满足的条件）。小公园没有容量条件。"""
    if svc == "clinic":
        row, what = facts.get("healthcare") or {}, "医疗设施"
        need, seats, total, idle = (row.get(k) for k in ("sick", "patientCapacity", "hospitals", "hospitalsInactive"))
        text = f"患病 {need} 人 / 容量 {seats}（住院 {row.get('patients')}）"
    else:
        levels = [r for r in city_facts._rows((facts.get("education") or {}).get("levels"))
                  if r.get("level") == "elementary"]
        row, what = levels[0] if len(levels) == 1 else {}, "小学"
        need, seats, total, idle = (row.get(k) for k in ("eligible", "capacity", "schools", "schoolsInactive"))
        text = f"小学应读 {need} 人 / 学位 {seats}（在读 {row.get('students')}）"
    if not all(_count(v) for v in (need, seats, total, idle)):
        return "", [f"{what}的容量或在用数没读到"]
    problems = []
    if total - idle <= 0:
        problems.append(f"没有在用的{what}")
    elif idle > total * GAME_INACTIVE_SHARE:
        problems.append(f"{what}停用超过 {GAME_INACTIVE_SHARE:.0%}")
    # 线同 HEALTHCARE_BED_SHORTAGE、EDUCATION_SEAT_SHORTAGE：需求超过容量才算不够。
    if seats <= 0 or need > seats:
        problems.append("容量不够")
    return f"{text}，{what} {total} 处、停用 {idle} 处", problems


def _game_reading(raw: Any, svc: str, demand_points: int) -> dict[str, Any]:
    """游戏自己对这类服务的读数。state：good 可降为提醒，low 覆盖不到一半，short 不够降级，unusable 用不上。"""
    name, line = GAME_SERVICES[svc]
    out: dict[str, Any] = {"service": name, "required_pct": line}

    def unusable(why: str) -> dict[str, Any]:
        return {**out, "state": "unusable", "text": f"游戏读数用不上：{why}"}

    facts = city_facts.sections(raw)
    coverage = facts.get("serviceCoverage")
    if coverage is None:
        return unusable("快照没有可用的服务覆盖分区")
    # 采集期间游戏停着，城市事实和快照必是同一帧；不同帧就是别的快照的读数。
    frame = city_facts._at(raw, "state.simulation.frameIndex")
    if not _count(frame) or frame != raw[city_facts.BLOCK].get("frameIndex") \
            or city_facts._at(raw, "state.cityName") != raw[city_facts.BLOCK].get("cityName"):
        return unusable("城市或模拟帧与本快照不一致")
    block = raw.get("buildings")
    listed = block.get("buildings") if isinstance(block, dict) else None
    if city_facts._at(raw, "coverage.complete") is False or not isinstance(listed, list) \
            or block.get("totalMatches") != len(listed):
        return unusable("建筑清单或快照不完整")
    rows = [r for r in city_facts._rows(coverage.get("services")) if r.get("service") == name]
    row = rows[0] if len(rows) == 1 else {}
    homes, covered, families, covered_families, blank = (
        row.get("residentialBuildings"), row.get("coveredBuildings"), coverage.get("households"),
        row.get("coveredHouseholds"), coverage.get("buildingsWithoutCoverageData"))
    if not all(_count(v) for v in (homes, covered, families, covered_families, blank)) \
            or not 0 < homes >= covered or not 0 < families >= covered_families:
        return unusable(f"{name} 覆盖缺读数或分母为 0")
    if abs(demand_points - homes) + blank > demand_points * GAME_UNMATCHED_SHARE:
        return unusable(f"建筑清单有 {demand_points} 栋住宅，游戏统计了 {homes} 栋，其中 {blank} 栋没有覆盖数据，差得太多")

    share = min(100.0 * covered / homes, 100.0 * covered_families / families)
    text = (f"游戏 {name} 覆盖 {covered}/{homes} 栋（{r1(100.0 * covered / homes)}%）、"
            f"{covered_families}/{families} 户（{r1(100.0 * covered_families / families)}%）")
    out.update(covered_buildings_pct=r1(100.0 * covered / homes),
               covered_households_pct=r1(100.0 * covered_families / families))
    needed = ["serviceCoverage"]
    problems = [] if share >= line else [f"覆盖不到 {line:g}%"]
    if svc != "small_park":
        needed.append("healthcare" if svc == "clinic" else "education")
        capacity, short = _capacity_reading(facts, svc)
        text += f"；{capacity}" if capacity else ""
        problems += short
    unchecked = [n for n in needed if n not in city_facts.confirmed_sections(raw)]
    if unchecked:
        text += f"（桥读数，{'、'.join(unchecked)} 分区未对表）"
    low = share < city_facts.COVERAGE_LOW_PCT and homes >= city_facts.COVERAGE_LOW_MIN_HOMES
    return {**out, "state": "low" if low else "short" if problems else "good",
            "text": text + (f"；{'、'.join(problems)}" if problems else "")}


def _apply_game_reading(rec: dict[str, Any], svc: str, raw: Any) -> None:
    """代理判红而游戏读数良好时降为提醒；游戏覆盖不到一半时判红，代理好看也不放过。"""
    reading = _game_reading(raw, svc, rec["demand_points"])
    proxy = rec["status"]
    if proxy != "critical" and reading["state"] != "low":
        return
    measured = f"规划半径 {rec['radius_m']:g} m 的直线代理覆盖 {rec['coverage_pct']}%"
    if reading["state"] == "good":
        rec["status"] = "warn"
        far = "、".join(f"({c['x']:g},{c['z']:g}) {c['uncovered_points']} 栋" for c in rec["blind_clusters"][:3])
        advice = "跟着住宅补建小公园" if svc == "small_park" else "以后补点先看这些位置"
        note = (f"{svc}：{measured}，低于 {WARN_PCT:g}%；{reading['text']}。游戏读数良好，只提醒、不停工。"
                f"离得远的住宅集中在 {far}，{advice}")
    else:
        rec["status"] = "critical"
        note = f"{svc}：{measured}；{reading['text']}。" + (
            "游戏覆盖不到一半，判红" if reading["state"] == "low" else "不能降为提醒，照旧判红")
    rec.update(proxy_status=proxy, game_reading=reading, note=note)


def check(data: dict, *, rules_override: dict | None = None, grid_m: float | None = None,
          required: list[str] | None = None, max_suggestions: int = 12,
          save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None) -> dict:
    raw = data
    data = sc.normalize_snapshot(data)
    city_name = _city_from_data(data)
    rules = dict(RULES_M)
    for k, v in (data.get("rules_m") or {}).items():
        rules[_norm_type(k)] = float(v)
    for k, v in (rules_override or {}).items():
        rules[_norm_type(k)] = float(v)
    grid = float(grid_m if grid_m is not None else data.get("blind_spot_grid_m", 200.0))

    facilities_raw = data.get("facilities")
    if not facilities_raw and not data.get("_source_aligned"):
        facilities_raw = data.get("stops")
    facilities = []
    for i, f in enumerate(facilities_raw or []):
        if not isinstance(f, dict):
            continue
        p = point(f)
        if not p:
            continue
        facilities.append({"id": str(f.get("id", f"f{i}")), "type": _norm_type(f.get("type", f.get("kind", ""))),
                           "x": p[0], "z": p[1], "radius_m": f.get("radius_m")})

    demand = []
    raw_dp = data.get("demand_points")
    if raw_dp:
        for i, d in enumerate(raw_dp):
            p = point(d)
            if p:
                demand.append({"id": str(d.get("id", f"d{i}")), "x": p[0], "z": p[1], "weight": float(d.get("weight", 1) or 1)})
    else:
        for i, b in enumerate(data.get("buildings") or []):
            if not isinstance(b, dict):
                continue
            kind = _norm_type(b.get("type", b.get("kind", "residential")))
            if "resident" in kind or kind in {"residential", "house", "apartment"} or b.get("demand", True):
                p = point(b)
                if p:
                    demand.append({"id": str(b.get("id", f"b{i}")), "x": p[0], "z": p[1], "weight": float(b.get("weight", 1) or 1)})
    if required is None:
        required = data.get("required_services") or None
    use_default_groups = required is None
    required = [_norm_type(x) for x in (REQUIRED_DEFAULT if required is None else required)]
    if not demand:
        if data.get("_source_aligned"):
            # 直接读取现有人口，避开兼容视图的人口默认值及含待迁入人口的字段。
            overview = data.get("city_overview")
            pop_raw = overview.get("population") if isinstance(overview, dict) else None
        else:
            city = data.get("city") if isinstance(data.get("city"), dict) else {}
            pop_raw = city.get("population", data.get("population"))
        population = num(pop_raw, default=math.nan) if not isinstance(pop_raw, bool) else math.nan
        if not math.isfinite(population) or population < 0:
            population = None
        if population == 0:
            baseline = [
                {"step": "roads", "action": "最小路网骨架",
                 "detail": "先铺 1 条接入集散路/次干路（≥16 m 建议）+ 3×3 超级街区支路（8 m），形成可划区完整街坊"},
                {"step": "utilities", "action": "水电气三通",
                 "detail": "接通电网、供水、污水并预留 ≥20% 容量与 40 MW 低压瓶颈余量；垃圾处理先满足最小服务量"},
                {"step": "first_zoning", "action": "首块低密住宅 bootstrap",
                 "detail": "单次 ≤1 个完整街坊、低密度起步；形成首批入住后再按 ≤2 街坊且新增人口 ≤10%–15% 做 TIA"},
                {"step": "recheck", "action": "建立服务基线",
                 "detail": "产生首批需求点/住宅入住后重跑 check_service_coverage，核查小学、附近医疗与公交候选站点"},
            ]
            res = {
                "ok": True,
                "health_ok": True,
                "city_health_ok": True,
                "manual_review_required": False,
                "geometry_unverified": False,
                "status": "BOOTSTRAP",
                "applicable": False,
                "reason": "NOT_APPLICABLE",
                "summary": {
                    "status": "BOOTSTRAP", "applicable": False, "reason": "NOT_APPLICABLE",
                    "population": population,
                    "demand_points": 0, "facilities": len(facilities), "services_checked": 0,
                    "critical_services": [], "warn_services": [], "ok_services": [],
                    "suggestions_total": 0,
                    "health_ok": True, "city_health_ok": True,
                    "manual_review_required": False, "geometry_unverified": False,
                    "note": "现有人口为 0 且尚无可用需求点：服务覆盖 NOT_APPLICABLE，不得视为 100% 覆盖",
                },
                "services": {},
                "observability": sc.observability_for_script("check_service_coverage"),
                "suggestions": [],
                "baseline_suggestions": baseline,
            }
            return _attach_identity(res, city=city_name, save_id=save_id, run_id=run_id,
                                    synthetic=synthetic, revision=revision)
        res = {
            "ok": True,
            "health_ok": False,
            "city_health_ok": False,
            "manual_review_required": False,
            "geometry_unverified": False,
            "status": "DATA_MISSING",
            "applicable": False,
            "reason": "DEMAND_DATA_MISSING",
            "summary": {
                "status": "DATA_MISSING", "applicable": False, "reason": "DEMAND_DATA_MISSING",
                "population": population,
                "demand_points": 0, "facilities": len(facilities), "services_checked": 0,
                "critical_services": [], "warn_services": [], "ok_services": [],
                "suggestions_total": 0,
                "health_ok": False, "city_health_ok": False,
                "manual_review_required": False, "geometry_unverified": False,
                "note": ("没有可用需求点，且现有人口为正数、缺失或无效。"
                         "请核对现有人口并补采 demand_points/buildings 需求点数据后重跑 check_service_coverage"),
            },
            "services": {},
            "observability": sc.observability_for_script("check_service_coverage"),
            "suggestions": [],
        }
        return _attach_identity(res, city=city_name, save_id=save_id, run_id=run_id,
                                synthetic=synthetic, revision=revision)

    overall_suggestions: list[dict] = []
    services_out: dict[str, dict] = {}
    blind_cells: dict[str, dict[str, dict]] = defaultdict(dict)

    def nearest(fac_list: list[dict], x: float, z: float) -> tuple[float, dict | None]:
        best, bf = float("inf"), None
        for f in fac_list:
            d = math.hypot(f["x"] - x, f["z"] - z)
            if d < best:
                best, bf = d, f
        return best, bf

    for svc in required:
        base = svc
        radius = float(rules.get(base, 500.0))
        if svc == "bus_stop_500":
            base = "bus_stop"
            radius = float(rules.get("bus_stop_500", 500.0))
        group = DEFAULT_FACILITY_GROUPS.get(base, ()) if use_default_groups else ()
        fac_svc = [f for f in facilities if f["type"] == base or f["type"] in group or
                   (base == "small_park" and f["type"] == "park") or
                   (base == "district_park" and f["type"] in ("large_park", "park_15min"))]
        covered = 0
        total_w = 0.0
        cov_w = 0.0
        uncovered = []
        for d in demand:
            w = d["weight"]
            total_w += w
            dist, nf = nearest(fac_svc, d["x"], d["z"])
            eff_r = float(nf.get("radius_m")) if (nf and nf.get("radius_m")) else radius
            if nf is not None and dist <= eff_r:
                covered += 1
                cov_w += w
            else:
                uncovered.append((d, dist))
        # aggregate uncovered into grid cells
        cells: dict[tuple[int, int], dict] = {}
        for d, dist in uncovered:
            key = (int(math.floor(d["x"] / grid)), int(math.floor(d["z"] / grid)))
            c = cells.setdefault(key, {"x": 0.0, "z": 0.0, "n": 0, "weight": 0.0, "max_dist": 0.0, "nearest_m": None})
            c["x"] += d["x"] * d["weight"]
            c["z"] += d["z"] * d["weight"]
            c["n"] += 1
            c["weight"] += d["weight"]
            c["max_dist"] = max(c["max_dist"], dist if dist != float("inf") else 99999.0)
        clusters = []
        for key, c in sorted(cells.items(), key=lambda kv: (-kv[1]["weight"], -kv[1]["max_dist"])):
            cx, cz = c["x"] / c["weight"], c["z"] / c["weight"]
            nd, nf = nearest(fac_svc, cx, cz)
            clusters.append({
                "x": _snap(cx), "z": _snap(cz), "uncovered_points": c["n"], "weight": r1(c["weight"]),
                "nearest_facility_m": None if nf is None else r1(nd),
                "gap_m": r1(max(0.0, radius - (nd if nf is not None else 0.0))) if nf is not None else radius,
            })
        nearest_missing = fac_svc[0] if False else None
        need = max(0, len(uncovered))
        covered_pct = round(100.0 * covered / max(1, len(demand)), 1)
        weight_pct = round(100.0 * cov_w / max(1e-9, total_w), 1)
        rec = {
            "radius_m": radius, "facility_count": len(fac_svc),
            "facility_types": sorted({facility["type"] for facility in fac_svc}),
            "demand_points": len(demand), "covered_points": covered, "coverage_pct": covered_pct,
            "weighted_coverage_pct": weight_pct,
            "uncovered_points": need,
            "blind_clusters": clusters[:6],
            "status": "ok" if covered_pct >= OK_PCT else ("warn" if covered_pct >= WARN_PCT else "critical") if fac_svc else "missing_service",
        }
        if svc in GAME_SERVICES and fac_svc:
            _apply_game_reading(rec, svc, raw)
        services_out[svc] = rec
        # suggestions: for each uncovered cluster, suggest 1 new facility at centroid (rounded to 8m)
        if fac_svc:
            for cl in clusters[:max_suggestions]:
                if cl["uncovered_points"] <= 0:
                    continue
                overall_suggestions.append({
                    "service": svc, "x": cl["x"], "z": cl["z"], "serves_points": cl["uncovered_points"],
                    "reason": f"nearest {base} {cl['nearest_facility_m']} m > {radius:.0f} m",
                    "priority": "high" if cl["uncovered_points"] >= max(2, int(0.1 * len(demand))) else "medium",
                })

    # sort suggestions: missing service first, then serves_points
    overall_suggestions.sort(key=lambda s: (0 if services_out[s["service"]]["facility_count"] == 0 else 1, -s["serves_points"]))
    for s in overall_suggestions[:max_suggestions]:
        s["new_facility"] = s["service"]
    critical_services = [k for k, v in services_out.items() if v["status"] in ("critical", "missing_service")]
    warn_services = [k for k, v in services_out.items() if v["status"] == "warn"]
    ok_services = [k for k, v in services_out.items() if v["status"] == "ok"]
    health_ok = not critical_services
    res = {
        "ok": True,
        "health_ok": health_ok,
        "city_health_ok": health_ok,
        "manual_review_required": False,
        "geometry_unverified": False,
        "summary": {
            "status": "OK" if health_ok else "CRITICAL",
            "coverage_basis": "planning_radius_proxy",
            "demand_points": len(demand), "facilities": len(facilities),
            "services_checked": len(required),
            "critical_services": critical_services,
            "warn_services": warn_services,
            "ok_services": ok_services,
            "suggestions_total": len(overall_suggestions),
            "health_ok": health_ok, "city_health_ok": health_ok,
            "manual_review_required": False, "geometry_unverified": False,
        },
        "services": services_out,
        "observability": sc.observability_for_script("check_service_coverage"),
        "suggestions": overall_suggestions[:max_suggestions],
    }
    lowered = [v["note"] for v in services_out.values() if v["status"] == "warn" and v.get("proxy_status") == "critical"]
    if lowered:
        res["summary"]["proxy_downgrades"] = lowered
    return _attach_identity(res, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="15 分钟生活圈设施覆盖盲区体检与补点坐标建议（精简 JSON）")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON 路径；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    ap.add_argument("--grid-m", type=float, default=None, help="盲区聚合网格 m（默认 200）")
    ap.add_argument("--max-suggestions", type=int, default=12, help="最多输出补点建议数（默认 12）")
    ap.add_argument("--required", default=None, help="逗号分隔的必查服务列表，如 primary_school,clinic,park,bus_stop")
    ap.add_argument("--rule", action="append", default=[], help="覆盖半径规则 KEY=M，可重复")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（必填）")
    ap.add_argument("--run-id", default=None, help="本轮运行 ID（缺省自动生成）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；必填）")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与输入快照核对并原样输出）")
    ap.add_argument("--allow-legacy", action="store_true",
                    help="仅诊断：缺省身份场景显式放行，输出 diagnostic_only=true，不得作为正式审计成果")
    args = ap.parse_args(argv)
    data = load_json(args.input)
    ident_info = _resolve_cli_identity(data, args, auto_prefix="coverage")
    identity = ident_info["identity"]
    missing_only = bool(ident_info["missing"]) and not ident_info["conflicts"]
    legacy_bypass = bool(missing_only and args.allow_legacy)
    if ident_info["status"] != "OK" and not legacy_bypass:
        err = _identity_error_payload(identity, ident_info["errors"], ident_info["details"],
                                      ident_info["status"], diagnostic_only=bool(args.allow_legacy))
        dump_json(err, args.out)
        return 2
    over = {}
    for r in args.rule:
        if "=" in r:
            k, v = r.split("=", 1)
            over[k] = float(v)
    req = [x.strip() for x in args.required.split(",") if x.strip()] if args.required else None
    res = check(data, rules_override=over, grid_m=args.grid_m, required=req, max_suggestions=args.max_suggestions,
                save_id=identity["save_id"], run_id=identity["run_id"],
                synthetic=identity["synthetic"], revision=identity["revision"])
    if args.allow_legacy:
        res["legacy_diagnostic"] = True
        res["diagnostic_only"] = True
        res["identity"] = identity
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
