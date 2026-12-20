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


def check(data: dict, *, rules_override: dict | None = None, grid_m: float | None = None,
          required: list[str] | None = None, max_suggestions: int = 12,
          save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None) -> dict:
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
            "status": "ok" if covered_pct >= 90.0 else ("warn" if covered_pct >= 70.0 else "critical") if fac_svc else "missing_service",
        }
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
