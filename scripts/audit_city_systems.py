#!/usr/bin/env python3
"""audit_city_systems.py — 六大系统非交通确定性体检（精简 JSON，支持 --mode finite|unlimited）。

五项体检：
  1) 电力与冬季韧性：装机冗余（冬季取暖峰值安全裕度 ≥20%）、变电站负载（>85% 黄灯 / >95% 红灯）、40 MW 低压瓶颈风险
  2) 供应链与微观经济：进口依赖、本地闭环率、高租金/低盈利企业聚集；finite 追加 OPEX/破产倒计时，unlimited 输出补贴/减税/公交免票建议
  3) 教育与代际结构：小学/中学/学院/大学饱和度（>85% 黄灯，>100% 红灯）、老龄化/死亡潮/搬家潮预警（结合 logs/city-log.md）
  4) 噪声、污染与生命线安全：污染源/噪声源与住宅、学校、医院、水源取水口缓冲校验
  5) 模式双轨：--mode 或 logs/save-profile.json；未知模式退出码 2

输入（文件或 stdin，字段可缺省）见 scripts/tests/fixtures/city_systems_*.json 或 docs/manual/INDEX.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_CITY_LOG, DEFAULT_PROFILE, REPO_ROOT, ModeUnknown, clean_id, dump_json, identity_of, load_json,  # noqa: E402
                     num, parse_bool, parse_city_log_residential_added, point, r1, raw_identity_values,
                     resolve_mode, with_identity)
from finance_period import cash_runway_weeks, expense_ratio  # noqa: E402
import city_facts  # noqa: E402
import source_contract  # noqa: E402
from check_service_coverage import RULES_M  # noqa: E402

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_HEALTH_T1_KEYS = ("t1", "t1_redline", "t1_redline_override", "is_t1")


def _observed_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = num(value, default=math.nan)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _item_is_t1(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    for key in _HEALTH_T1_KEYS:
        if item.get(key) is True:
            return True
    sev = str(item.get("severity") or "").strip().lower()
    if sev in ("t1", "t1_redline", "t1_redline_override"):
        return True
    code = str(item.get("code") or "").upper()
    if "T1" in code.replace("-", "_").split("_"):
        return True
    ent = item.get("entities")
    if isinstance(ent, dict):
        for key in _HEALTH_T1_KEYS:
            if ent.get(key) is True:
                return True
    return False


def _health_ok_from_issues(items: list[dict]) -> bool:
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("severity") or "").strip().lower() == "critical" or _item_is_t1(item):
            return False
    return True
POLLUTION_BUFFER = {
    "industry": 400.0, "heavy_industry": 800.0, "landfill": 1000.0, "incinerator": 1000.0,
    "power_plant": 800.0, "recycling": 300.0, "sewage": 300.0, "substation": 100.0,
    "port": 500.0, "freight": 500.0, "wind_turbine": 300.0,
}
AIR_KINDS = {"industry", "heavy_industry", "landfill", "incinerator", "power_plant", "recycling", "sewage", "port", "freight"}
WATER_RISK_KINDS = {"industry", "heavy_industry", "landfill", "incinerator", "sewage", "power_plant"}
WATER_INTAKE_BUFFER_M = 500.0  # 不分上下游的红线
WATER_INTAKE_UPSTREAM_M = 1000.0  # 上游加看一段，参考 HJ 338-2018 河流一级保护区上游长度，只提示不拦
WIND_UNKNOWN_BUFFER_M = 1000.0  # 风向读不到时，空气污染源按 max(基础缓冲, 这个值)，见 09 册 §3.2
NOISE_BUFFER = {
    "expressway": 50.0, "highway": 50.0, "arterial": 50.0, "collector": 30.0, "local": 20.0,
    "rail": 50.0, "railway": 50.0, "train": 50.0, "wind_turbine": 300.0, "commercial": 30.0,
    "industrial": 100.0, "port": 150.0, "freight": 150.0,
}
NOISE_KINDS = {"expressway", "highway", "rail", "railway", "train", "port", "freight", "wind_turbine"}
SENSITIVE_TYPES = {"residential", "school", "hospital"}
# 引擎 CitizenHappinessSystem.HappinessFactor 的归口；费用类不是服务故障，单列为 fee。
HAPPINESS_FACTOR_GROUPS = {
    **dict.fromkeys(("healthcare", "airpollution", "groundpollution", "waterpollution", "water", "sewage", "garbage"),
                    "health"),
    **dict.fromkeys(("noisepollution", "crime", "mail", "welfare", "leisure", "entertainment", "education", "telecom",
                     "electricity", "apartment", "buildings", "consumption", "trafficpenalty", "deathpenalty",
                     "homelessness", "unemployment", "parkpride"), "wellbeing"),
    **dict.fromkeys(("tax", "electricityfee", "waterfee"), "fee"),
}
SCHOOL_RADIUS = {"fire": 1500.0, "police": 1500.0, "healthcare": 1500.0, "clinic": RULES_M["clinic"], "garbage": 1200.0}


def _pkey(kind: str) -> str:
    k = str(kind or "industry").strip().lower().replace("-", "_").replace(" ", "_")
    alias = {"factory": "industry", "general_industry": "industry", "重工业": "heavy_industry", "化工": "heavy_industry",
             "垃圾焚烧": "incinerator", "垃圾填埋": "landfill", "电厂": "power_plant", "火电": "power_plant",
             "污水厂": "sewage", "wastewater": "sewage", "rec": "recycling", "回收中心": "recycling",
             "变电": "substation", "substation": "substation", "port": "port", "货运站": "freight", "freight": "freight",
             "wind": "wind_turbine", "风机": "wind_turbine"}
    return alias.get(k, k)


def _nkey(kind: str) -> str:
    k = str(kind or "").lower().replace("-", "_").replace(" ", "_")
    alias = {"快速路": "expressway", "高速": "expressway", "highway": "expressway", "主干路": "arterial", "主干道": "arterial",
             "次干路": "collector", "次干道": "collector", "支路": "local", "铁路": "rail", "railway": "rail", "train": "rail",
             "轨交": "rail", "风机": "wind_turbine", "wind": "wind_turbine", "windturbine": "wind_turbine",
             "商业": "commercial", "工业": "industrial", "港口": "port"}
    return alias.get(k, k)


def _dist_point_seg(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    vx, vz = b[0] - a[0], b[1] - a[1]
    l2 = vx * vx + vz * vz
    if l2 <= 1e-12:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vz) / l2))
    return math.hypot(p[0] - (a[0] + t * vx), p[1] - (a[1] + t * vz))


def _segment_dist(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> float:
    # sample-based minimum distance between two segments (16 samples), deterministic and dependency-free
    best = min(_dist_point_seg(a, c, d), _dist_point_seg(b, c, d), _dist_point_seg(c, a, b), _dist_point_seg(d, a, b))
    for i in range(1, 16):
        t = i / 16.0
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        best = min(best, _dist_point_seg(p, c, d))
    return best


def _degree_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _receptor_kind(r: dict) -> str:
    k = str(r.get("kind", r.get("type", "residential"))).lower()
    if "water" in k or "intake" in k or k in ("水源", "取水口"):
        return "water_intake"
    if "school" in k or "学校" in k or "education" in k:
        return "school"
    if "hospital" in k or "clinic" in k or "医院" in k or "医疗" in k:
        return "hospital"
    return "residential"


def _auto_run_id(prefix: str = "audit") -> str:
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


def _attach_identity(res: dict, *, city: str | None, save_id: str | None, run_id: str | None,
                     synthetic: bool | str | None = None, revision: str | None = None) -> dict:
    """仅当显式传入身份参数时附加身份块；未传时保持旧纯函数返回不变。"""
    if save_id is None and run_id is None and synthetic is None and revision is None:
        return res
    syn_raw = parse_bool(synthetic) if synthetic is not None else None
    if synthetic is not None and syn_raw is None:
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
        "synthetic": syn_raw,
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
        "summary": {"status": status, "health_ok": False, "city_health_ok": False},
        "error": msg,
    }
    if diagnostic_only:
        payload["legacy_diagnostic"] = True
        payload["diagnostic_only"] = True
    return _with_identity_complete(payload, identity)


def _fidelity(obj: dict) -> str | None:
    """读取几何保真标记（ENDPOINTS_ONLY / UNOBSERVABLE / OBSERVED...），缺省返回 None。"""
    if not isinstance(obj, dict):
        return None
    raw = None
    for key in ("geometry_fidelity", "curve_fidelity", "centerline_fidelity", "road_centerline_geometry"):
        if obj.get(key) is not None:
            raw = obj.get(key)
            break
    if isinstance(raw, dict):
        for key in ("geometry_fidelity", "fidelity", "status", "centerline"):
            if raw.get(key) is not None:
                raw = raw.get(key)
                break
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if not s:
        return None
    if "ENDPOINT" in s or "CHORD" in s or "STRAIGHT" in s:
        return "ENDPOINTS_ONLY"
    if "UNOBSERV" in s or "UNKNOWN" in s:
        return "UNOBSERVABLE"
    return s


TIA_DEFAULT_MAX_BLOCKS = 2
TIA_DEFAULT_WARN_PCT = 0.10
TIA_DEFAULT_HARD_PCT = 0.15
TIA_DEFAULT_BOOTSTRAP_MAX_POP = 1200.0
TIA_DEFAULT_MAX_VC = 0.85
_TIA_TRUE_WORDS = {"true", "1", "yes", "y", "confirmed", "manual", "manual_confirmed", "user_confirmed",
                   "human_confirmed", "人工确认", "已确认", "已人工确认"}


def _tia_first(d: dict, keys: tuple[str, ...]) -> Any:
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def _tia_float(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, str):
            v = v.strip().replace(",", "").replace("%", "")
            if not v:
                return None
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return x


def _tia_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in _TIA_TRUE_WORDS
    return False


def evaluate_tia_admission(data: dict, *, max_blocks: int = TIA_DEFAULT_MAX_BLOCKS,
                           warn_pct: float = TIA_DEFAULT_WARN_PCT, hard_pct: float = TIA_DEFAULT_HARD_PCT,
                           bootstrap_max_population: float = TIA_DEFAULT_BOOTSTRAP_MAX_POP,
                           max_vc: float = TIA_DEFAULT_MAX_VC, housing_applicable: bool = True,
                           vc_applicable: bool = True) -> dict:
    """施工前 TIA 准入确定性判定（可复用纯函数）。

    规则：
      - 单次 ≤2 个完整街坊；
      - 新增人口 ≤ 现有人口 10%（警戒带起点）–15%（硬上限）；0 人口/白纸开荒走 bootstrap 固定上限；
      - v/c 必须经人工确认且 ≤0.85，未人工确认一律不得放行；
      - vc_applicable=False 仅用于所有受影响路口都已按“路口通畅核实”取证并通过的方案，此时不看 v/c。
    输入可为 {"tia": {...}, "city": {...}} 或直接传入 tia 字典。
    """
    raw = data if isinstance(data, dict) else {}
    tia = raw.get("tia") if isinstance(raw.get("tia"), dict) else raw
    violations: list[dict] = []
    warnings: list[dict] = []
    reasons: list[str] = []

    def violate(code: str, msg: str) -> None:
        violations.append({"code": code, "message": msg})
        reasons.append(f"{code}: {msg}")

    def warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": msg})
        reasons.append(f"{code}: {msg}")

    pop_raw = _tia_first(tia, ("population", "existing_population", "current_population", "base_population", "city_population"))
    if pop_raw is None:
        city = raw.get("city") if isinstance(raw.get("city"), dict) else {}
        pop_raw = _tia_first(city, ("population", "current_population"))
    if pop_raw is None:
        pop_raw = raw.get("population")
    pop = _tia_float(pop_raw)

    blocks_raw = _tia_first(tia, ("blocks", "full_blocks", "complete_blocks", "street_blocks", "blocks_count",
                                  "block_count", "num_blocks", "n_blocks", "superblocks", "full_block_count",
                                  "complete_block_count", "完整街坊"))
    blocks_val = _tia_float(blocks_raw)

    inc_raw = _tia_first(tia, ("population_increment", "pop_increment", "population_added", "pop_added",
                               "added_population", "residential_population_added", "residential_added",
                               "increment_population", "new_population", "新增人口"))
    inc = _tia_float(inc_raw)

    vc_raw = _tia_first(tia, ("v_c", "vc", "vc_ratio", "v_c_ratio", "v_over_c", "volume_capacity_ratio", "vc_value"))
    confirmed_raw = _tia_first(tia, ("v_c_confirmed", "vc_confirmed", "v_c_verified", "vc_verified",
                                     "manual_vc_confirmed", "manual_v_c_confirmed", "v_c_manual_confirmed",
                                     "vc_manual_confirmed", "manual_vc_check", "v_c_manual_check",
                                     "human_confirmed", "v_c_human_confirmed", "traffic_manual_confirmed",
                                     "manual_confirmed", "user_confirmed", "人工确认"))
    status_raw = _tia_first(tia, ("v_c_status", "vc_status", "v_c_confirmation", "vc_confirmation",
                                  "v_c_source", "vc_source"))
    for nk in ("manual_vc", "vc_manual", "v_c_manual", "vc_proof", "traffic_proof", "v_c_proof"):
        sub = tia.get(nk)
        if isinstance(sub, dict):
            if vc_raw is None:
                vc_raw = _tia_first(sub, ("v_c", "vc", "vc_ratio", "v_c_ratio", "value", "ratio"))
            if confirmed_raw is None:
                confirmed_raw = _tia_first(sub, ("confirmed", "verified", "manual_confirmed", "manual"))
            if status_raw is None:
                status_raw = _tia_first(sub, ("status", "source"))
        elif sub is not None and confirmed_raw is None:
            confirmed_raw = sub
    vc_val = _tia_float(vc_raw)
    vc_confirmed = _tia_bool(status_raw if confirmed_raw is None else confirmed_raw)

    # 1) 完整街坊 ≤2
    if housing_applicable:
        if blocks_raw is None or blocks_val is None:
            violate("TIA_BLOCKS_MISSING", "缺少完整街坊数量，无法证明 ≤2 个完整街坊")
        elif blocks_val < 0:
            violate("TIA_BLOCKS_INVALID", f"完整街坊数量 {blocks_raw} 非法")
        elif blocks_val > max_blocks + 1e-9:
            violate("TIA_BLOCKS_EXCEEDED", f"完整街坊 {r1(blocks_val)} 个 > 上限 {max_blocks} 个")

    # 2) 人口增量：10%–15% 或 0 人口 bootstrap
    bootstrap = bool(housing_applicable and pop is not None and pop <= 0)
    limit10 = None
    limit15 = None
    max_allowed = None
    if housing_applicable:
        if pop_raw is None or pop is None:
            violate("TIA_POPULATION_UNKNOWN", "缺少现有人口，无法计算 10%–15% 人口增量上限")
        elif pop < 0:
            violate("TIA_POPULATION_INVALID", f"现有人口 {pop_raw} 非法")
        elif bootstrap:
            max_allowed = bootstrap_max_population
        else:
            limit10 = pop * warn_pct
            limit15 = pop * hard_pct
            max_allowed = limit15

        if inc_raw is None or inc is None:
            violate("TIA_INCREMENT_MISSING", "缺少新增人口数量，无法校核 TIA 分期上限")
        elif inc <= 0:
            violate("TIA_INCREMENT_NONPOSITIVE", f"新增人口 {r1(inc)} 必须为正数")
        elif bootstrap and max_allowed is not None:
            if inc > max_allowed + 1e-9:
                violate("TIA_BOOTSTRAP_INCREMENT_EXCEEDED",
                        f"0 人口 bootstrap 新增人口 {r1(inc)} > 启动上限 {r1(max_allowed)}")
        elif limit15 is not None and limit10 is not None:
            if inc > limit15 + 1e-9:
                violate("TIA_POPULATION_INCREMENT_EXCEEDED",
                        f"新增人口 {r1(inc)} 超过现有人口 {r1(pop)} 的 {hard_pct*100:.0f}% 上限 {r1(limit15)}")
            elif inc > limit10 + 1e-9:
                warn("TIA_POPULATION_INCREMENT_ABOVE_10PCT",
                     f"新增人口 {r1(inc)} 位于 {warn_pct*100:.0f}%–{hard_pct*100:.0f}% 区间（>{r1(limit10)} 至 ≤{r1(limit15)}），需同步扩容学校/水电/垃圾并严格控制搬家潮")

    # 3) v/c 必须人工确认且 ≤0.85
    if vc_applicable:
        if not vc_confirmed:
            violate("TIA_VC_UNCONFIRMED", "v/c 未经人工确认，不得放行（需人工查看游戏内道路面板/提供人工证明）")
        if vc_val is None:
            violate("TIA_VC_MISSING", "缺少 v/c 数值，无法校核 ≤0.85")
        elif vc_val < 0:
            violate("TIA_VC_INVALID", f"v/c {vc_raw} 非法")
        elif vc_val > max_vc:
            violate("TIA_VC_EXCEEDED", f"v/c {vc_val} > 上限 {max_vc}")

    build_allowed = not violations
    if build_allowed:
        traffic = "人工确认 v/c " if vc_applicable else "路口通畅核实"
        reasons.append(f"TIA_ADMITTED: 完整街坊、人口增量与{traffic}均满足准入红线"
                       if housing_applicable else f"TIA_ADMITTED: {traffic}满足准入红线")
    blocks_out = None if blocks_val is None else (int(blocks_val) if float(blocks_val).is_integer() else r1(blocks_val))
    return {
        "applicable": True,
        "build_allowed": build_allowed,
        "admitted": build_allowed,
        "blocked": not build_allowed,
        "admission": "ALLOW" if build_allowed else "DENY",
        "status": "APPROVED" if build_allowed else "REJECTED",
        "bootstrap": bootstrap,
        "population": None if pop is None else r1(pop),
        "population_increment": None if inc is None else r1(inc),
        "blocks": blocks_out,
        "max_blocks": max_blocks,
        "population_limit_10pct": None if limit10 is None else r1(limit10),
        "population_limit_15pct": None if limit15 is None else r1(limit15),
        "max_allowed_increment": None if max_allowed is None else r1(max_allowed),
        "warn_pct": warn_pct,
        "hard_pct": hard_pct,
        "bootstrap_max_population": bootstrap_max_population,
        "v_c": vc_val,
        "v_c_confirmed": vc_confirmed,
        "max_v_c": max_vc if vc_applicable else None,
        "reasons": reasons,
        "violations": violations,
        "warnings": warnings,
    }


def audit(data: dict, *, mode: str | None = None, mode_source: str = "cli", reserve: float = 100000.0,
          winter_uplift: float = 1.25, elec_reserve_min: float = 0.20, city_log: str | Path = DEFAULT_CITY_LOG,
          max_issues: int = 60, save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None,
          road_geometry_not_applicable: bool = False, report_current_electricity: bool = True) -> dict:
    # 注意：run_audit 已锁定身份并直接传 mode，本函数内部绝不重读画像/重解析模式。
    raw_education = (data.get("education") if isinstance(data, dict) and isinstance(data.get("education"), dict) else {})
    raw_education_present = bool(raw_education)
    data = source_contract.normalize_snapshot(data)
    source_aligned = bool(data.get("_source_aligned"))
    raw_source = data.get("_source") if isinstance(data.get("_source"), dict) else {}
    issues: list[dict] = []
    advisories: list[dict] = []

    def add(code: str, severity: str, detail: str, entities: dict | None = None, fix: str = "") -> None:
        issues.append({"code": code, "severity": severity, "entities": entities or {}, "detail": detail, "fix": fix})

    def advise(code: str, detail: str, action: str) -> None:
        advisories.append({"code": code, "detail": detail, "action": action})

    city = data.get("city") or {}
    city_name = city.get("name", data.get("city_name", "未命名城市"))
    population = num(city.get("population", data.get("population", 0)))

    for finding in data.get("bridge_findings") or []:
        add(**{k: finding[k] for k in ("code", "severity", "detail", "entities", "fix")})
    for code, detail, action in data.get("bridge_advisories") or []:
        advise(code, detail, action)
    for key, reason in (data.get("capacity_untrusted") or {}).items():
        advise("UTILITY_CAPACITY_UNTRUSTED", f"{key}：{reason}", "拆除已毁设施后重采，或人工在面板上核对在役能力")
    # 能力读不准时时序不登记余量，预测判不了红线；含已毁设施的上限都接不住用量（与增长检查同一条 95% 线）仍按严重项报。
    for key, suffix, label in (("water", "", "供水"), ("electricity", "_mw", "电力")):
        ceiling = (data.get("utilities") or {}).get(key)
        if key not in (data.get("capacity_untrusted") or {}) or not ceiling or ceiling.get("served_by_outside"):
            continue
        cap, use = ceiling.get(f"capacity{suffix}"), ceiling.get(f"consumption{suffix}")
        if not (type(cap) in (int, float) and type(use) in (int, float) and use > 0 and use >= cap * 0.95):
            continue
        if key == "electricity":
            met, bought, sold = (ceiling.get(k) for k in ("fulfilled_consumption", "import", "export"))
            # 增长检查或下面的欠供项已报过就不重复；足额外购电时本地上限不代表缺电。
            if not report_current_electricity or (type(met) in (int, float) and (
                    met < use or (met == use and type(bought) in (int, float) and type(sold) in (int, float)
                                  and bought > sold))):
                continue
        add(f"UTILITY_{key.upper()}_CRITICAL", "critical",
            f"{label}用量 {use:g} 已达含已毁设施的能力上限 {cap:g} 的 95%，在役能力只会更低",
            {"capacity_upper_bound": cap, "consumption": use}, "先拆除已毁设施后重采核对在役能力，并扩容")

    # ---------------- 1) electricity & winter resilience ----------------
    el = data.get("electricity") or data.get("power") or {}
    cap_mw = num(el.get("capacity_mw", el.get("installed_mw", el.get("production_mw", 0))))
    generation_mw = num(el.get("generation_mw", el.get("available_mw", cap_mw)))
    peak = num(el.get("peak_demand_mw", el.get("demand_mw", el.get("consumption_mw", 0))))
    measured_winter_raw = el.get("winter_peak_demand_mw")
    measured_winter_peak = None
    if isinstance(measured_winter_raw, (int, float)) and not isinstance(measured_winter_raw, bool) and float(measured_winter_raw) > 0:
        measured_winter_peak = float(measured_winter_raw)
    winter_peak_estimated_raw = peak * winter_uplift if peak > 0 else None
    winter_peak: float | None
    if measured_winter_peak is not None:
        winter_peak = measured_winter_peak
        winter_peak_estimated = False
        winter_peak_status = "GAME_CURVE" if el.get("winter_peak_basis") == "game_temperature_curve" else "MEASURED"
    elif source_aligned:
        # source-aligned 无实测冬季峰值：不输出可用于确定绿灯的 winter_peak/reserve 字段
        winter_peak = None
        winter_peak_estimated = True
        winter_peak_status = source_contract.UNOBSERVABLE
    else:
        # legacy 夹具保持既有估算行为（x1.25 并参与阈值判定）
        winter_peak = winter_peak_estimated_raw if winter_peak_estimated_raw is not None else 0.0
        winter_peak_estimated = True
        winter_peak_status = "ESTIMATED"
    winter_reserve = ((cap_mw - winter_peak) / winter_peak) if (winter_peak is not None and winter_peak > 0) else None
    gen_reserve = ((generation_mw - winter_peak) / winter_peak) if (winter_peak is not None and winter_peak > 0) else None
    est_reserve = (((cap_mw - winter_peak_estimated_raw) / winter_peak_estimated_raw)
                   if winter_peak_estimated_raw and winter_peak_estimated_raw > 0 else None)
    est_gen_reserve = (((generation_mw - winter_peak_estimated_raw) / winter_peak_estimated_raw)
                       if winter_peak_estimated_raw and winter_peak_estimated_raw > 0 else None)
    if source_aligned and measured_winter_peak is None:
        elec_summary = {
            "capacity_mw": r1(cap_mw), "generation_mw": r1(generation_mw), "peak_demand_mw": r1(peak),
            "winter_peak_demand_mw": None, "winter_reserve_pct": None, "generation_reserve_pct": None,
            "estimated_winter_peak_demand_mw": None if winter_peak_estimated_raw is None else r1(winter_peak_estimated_raw),
            "estimated_winter_reserve_pct": None if est_reserve is None else r1(est_reserve * 100),
            "estimated_generation_reserve_pct": None if est_gen_reserve is None else r1(est_gen_reserve * 100),
            "winter_peak_estimated": True, "winter_peak_status": winter_peak_status,
            "winter_peak_basis": f"estimated_current_peak_x{winter_uplift}",
        }
    else:
        elec_summary = {"capacity_mw": r1(cap_mw), "generation_mw": r1(generation_mw), "peak_demand_mw": r1(peak),
                        "winter_peak_demand_mw": r1(winter_peak) if winter_peak is not None else None,
                        "winter_reserve_pct": None if winter_reserve is None else r1(winter_reserve * 100),
                        "generation_reserve_pct": None if gen_reserve is None else r1(gen_reserve * 100),
                        "winter_peak_estimated": winter_peak_estimated,
                        "winter_peak_status": winter_peak_status}
    ceiling_tight = False
    if "electricity" in (data.get("capacity_untrusted") or {}):
        ceiling_tight = est_reserve is not None and est_reserve < elec_reserve_min
        est_reserve = None  # 能力读不准时不给任何估算余量
        elec_summary.update(estimated_winter_reserve_pct=None, estimated_generation_reserve_pct=None)
        if el.get("capacity_mw") is None:
            elec_summary.update(capacity_mw=None, generation_mw=None)
    if source_aligned:
        demand = el.get("consumption_mw")
        fulfilled = el.get("fulfilled_consumption_mw")
        current_supply = {"demand": demand, "fulfilled": fulfilled,
                          "import": el.get("import_mw"), "export": el.get("export_mw"),
                          "basis": "cs2_city_services.electricity"}
        elec_summary["current_supply"] = current_supply
        # Both counters are native readings from this same snapshot. Trade is
        # reported separately because fulfilled consumption already measures service delivered.
        short_supply = (type(demand) in (int, float) and type(fulfilled) in (int, float)
                        and 0 <= fulfilled < demand < math.inf)
        if report_current_electricity and short_supply:
            add("UTILITY_ELECTRICITY_CRITICAL", "critical",
                f"电力欠供（实供 {fulfilled:g} / 需求 {demand:g} MW）", current_supply,
                "核对断电片区线路、变电站及外部连接。恢复供电前不要新增住宅/工业分区")
    temp = el.get("temperature_c", data.get("temperature_c"))
    season = str(data.get("season", el.get("season", ""))).lower()
    if source_aligned and measured_winter_peak is None:
        est_pct = None if est_reserve is None else r1(est_reserve * 100)
        risk_note = ""
        if est_reserve is not None and est_reserve < elec_reserve_min:
            risk_note = f"；估算备用 {est_pct}% < {elec_reserve_min*100:.0f}%，立即人工核对游戏内电力面板"
        elif ceiling_tight:
            risk_note = "；含已毁设施的能力上限对估算冬季峰值也偏紧，立即人工核对游戏内电力面板"
        advise("ELECTRICITY_WINTER_PEAK_UNOBSERVABLE",
               f"无实测冬季峰值；直接流量峰值 {r1(peak)} MW × {winter_uplift} 估算 {r1(winter_peak_estimated_raw) if winter_peak_estimated_raw is not None else 'N/A'} MW"
               f"（估算备用 {est_pct if est_pct is not None else 'N/A'}%）仅供参考，不得当作实测绿灯{risk_note}",
               "请人工查看游戏内电力/冬季取暖峰值面板并记录实测值后复核；估算值不作为 T1 实测放行依据")
    # 正在足额购电时，本地出力低于冬季峰值不等于会断电（判定见 city_facts.winter_supply）。
    import_backing = el.get("winter_import_backing")
    if import_backing == "proven":
        advise("ELECTRICITY_WINTER_IMPORT_RELIANCE",
               f"按游戏温度曲线推算的冬季峰值 {r1(winter_peak)} MW，本地可用 {r1(generation_mw)} MW，"
               f"差额在当前净购电 {r1(num(el.get('winter_net_import_mw')))} MW 以内",
               "入冬前核对外部连接线路容量，或补足本地电源")
    elif import_backing == "unproven":
        add("ELECTRICITY_WINTER_IMPORT_UNPROVEN", "high",
            f"冬季峰值 {r1(winter_peak)} MW，本地可用 {r1(generation_mw)} MW，加上当前净购电 "
            f"{r1(num(el.get('winter_net_import_mw')))} MW 仍凑不出两成余量",
            {"winter_peak_mw": r1(winter_peak), "generation_mw": r1(generation_mw),
             "net_import_mw": r1(num(el.get("winter_net_import_mw")))},
            "人工核对外部连接线路能否送足差额；不能确认就先补本地电源")
    elif winter_reserve is not None and not (source_aligned and measured_winter_peak is None):
        if elec_summary["generation_reserve_pct"] < 0:
            add("ELECTRICITY_WINTER_SHORTAGE", "critical",
                f"冬季峰值 {r1(winter_peak)} MW 超过可用发电 {r1(generation_mw)} MW（缺口 {r1(winter_peak-generation_mw)} MW）",
                {"winter_peak_mw": r1(winter_peak), "generation_mw": r1(generation_mw)},
                "扩容发电/储能或建跨区购电通道；开启节电政策并暂停高耗能新分区")
        elif winter_reserve < 0:
            add("ELECTRICITY_WINTER_SHORTAGE", "critical",
                f"冬季峰值 {r1(winter_peak)} MW 超过装机容量 {r1(cap_mw)} MW", elec_summary,
                "在取暖季前新增装机，保留 ≥20% 冬季备用裕度")
        elif winter_reserve < elec_reserve_min:
            add("ELECTRICITY_RESERVE_LOW", "high" if winter_reserve < elec_reserve_min / 2 else "medium",
                f"冬季装机备用裕度仅 {r1(winter_reserve*100)}%（<{elec_reserve_min*100:.0f}%）", elec_summary,
                "按冬季取暖峰值预留 ≥20% 备用裕度；规划第二电源/跨区购电")
        elif winter_reserve >= elec_reserve_min:
            pass
    if temp is not None and (num(temp) <= 0 or num(temp) >= 32 or season in ("winter", "summer", "冬", "夏")):
        advise("SEASONAL_PEAK_ALERT", f"季节/温度触发峰值预警（temperature_c={temp}, season={season or '未知'}）",
               "每 1 个游戏周期复查电力负载；预留 20% 冬季取暖/夏季制冷峰值裕度")

    subs_raw = el.get("substations", data.get("substations"))
    subs = subs_raw if isinstance(subs_raw, list) else []
    sub_out = []
    sub_pressure = 0
    total_sub_cap = 0.0
    for i, s in enumerate(subs):
        if not isinstance(s, dict):
            continue
        load = num(s.get("load_mw", s.get("demand_mw", 0)))
        scap = num(s.get("capacity_mw", s.get("capacity", 0)))
        ratio = (load / scap) if scap > 0 else (1.0 if load > 0 else 0.0)
        total_sub_cap += scap
        sub_out.append({"id": s.get("id", f"s{i}"), "load_mw": r1(load), "capacity_mw": r1(scap), "load_pct": r1(ratio * 100)})
        observed = "bottleneck" in s
        if observed and not s["bottleneck"] and s.get("steps_down") is False:
            # 升压外售把余电送满是常态，不影响供电，只提示。
            if ratio > 0.95:
                advise("SUBSTATION_EXPORT_FULL", f"升压站 {sub_out[-1]['id']} 满载 {r1(ratio * 100)}%，游戏未标瓶颈",
                       "余电外送受限时再扩容；本地供电不受影响")
            continue
        if ratio > 0.95:
            sub_pressure += 1
            # 游戏逐站送满再用下一站，满载不等于缺电；桥读到的以游戏自己的瓶颈标志为准。
            add("SUBSTATION_PRESSURE", "high" if observed and not s["bottleneck"] else "critical", f"变电站 {s.get('id', i)} 负载 {r1(ratio*100)}%（>95%）",
                {"substation": s.get("id", f"s{i}"), "load_pct": r1(ratio * 100)}, "分片转供/新建变电站与高压环网，避免单站过载连锁停电")
        elif ratio > 0.85:
            sub_pressure += 1
            add("SUBSTATION_PRESSURE", "medium", f"变电站 {s.get('id', i)} 负载 {r1(ratio*100)}%（>85%）",
                {"substation": s.get("id", f"s{i}"), "load_pct": r1(ratio * 100)}, "规划第二变电站或高压环网联络，分流高密片区负荷")
    hv_ring = el.get("high_voltage_ring", (data.get("infrastructure") or {}).get("high_voltage_ring"))
    if peak > 40.0:
        if not isinstance(subs_raw, list) or len(sub_out) != len(subs) or not isinstance(hv_ring, bool):
            advise("LOW_VOLTAGE_40MW_TOPOLOGY_UNOBSERVABLE",
                   "变电站数量或高压环网未获证实，需核对 40 MW 低压线路瓶颈风险",
                   "在电力面板查看受影响线路的负载、容量、高压接入及转供路径")
        elif len(subs) < 2 or not hv_ring:
            add("LOW_VOLTAGE_40MW_BOTTLENECK_RISK", "high",
                f"总峰值 {r1(peak)} MW > 40 MW，但变电站仅 {len(subs)} 座 / 高压环网={hv_ring}",
                {"peak_demand_mw": r1(peak), "substations": len(subs), "high_voltage_ring": hv_ring},
                "高密度 CBD/工业区必须布设高压环网 + 多点变电站分片降压，防止道路内置低压电缆 40 MW 输电瓶颈")
    # 已逐站读到实际吞吐时以负载率为准；低压直供的电厂不经变电站，总容量比较会误报。
    if not el.get("substations_measured") and peak > 0 and total_sub_cap > 0 and peak > total_sub_cap * 0.9:
        add("SUBSTATION_CAPACITY_SHORTAGE", "critical", f"峰值 {r1(peak)} MW 超过变电站总容量 90%",
            {"peak_demand_mw": r1(peak), "substation_capacity_mw": r1(total_sub_cap)}, "扩容变电站与高压进线")

    # ---------------- 2) supply chain & micro economy ----------------
    sc = data.get("supply_chain") or data.get("supply") or {}
    proxy_basis = "deficit_proxy_from_balance_over_consumption"
    import_rows = data.get("imports")
    if not source_aligned:
        import_rows = sc.get("imports") or data.get("imports", sc.get("imports"))
    # Native production can contribute tagged estimates only. A legacy input may
    # contain measured shares alongside explicitly tagged estimates.
    source_proxies = sc.get("imports") if source_aligned else None
    imports_observed = isinstance(import_rows, list)
    imports = []
    import_proxies = []
    imports_derived = False  # 游戏外部连接面板的口径：需求减产量，不是逐笔进口
    for i, it in enumerate(import_rows if isinstance(import_rows, list) else []):
        if not isinstance(it, dict):
            imports_observed = False
            continue
        basis = it.get("basis")
        share = _observed_number(it.get("import_share", it.get("import_pct")))
        if basis == proxy_basis:
            import_proxies.append(it)
        if basis is not None or share is None or not 0 <= share <= 100:
            imports_observed = False
            continue
        if share > 1.0:
            share /= 100.0
        local_share = _observed_number(it.get("local_share")) if it.get("local_share") is not None else 1.0 - share
        if local_share is not None and not 0 <= local_share <= 1:
            local_share = None
        imports_derived = imports_derived or it.get("derived") is True
        imports.append({"resource": str(it.get("resource", it.get("name", f"item{i}"))),
                        "import_share": share, "local_share": local_share})
    share_label = "进口依赖（按需求减产量推导）" if imports_derived else "进口占比"
    high_imports = [x for x in imports if x["import_share"] > 0.5]
    severe_imports = [x for x in imports if x["import_share"] > 0.75]
    for x in severe_imports:
        add("IMPORT_DEPENDENCE_HIGH", "high", f"{x['resource']} {share_label} {r1(x['import_share']*100)}%（>75%）",
            {"resource": x["resource"], "import_share_pct": r1(x["import_share"] * 100)},
            "建立本地特产原料→加工→商业闭环，补贴/减税本地生产，降低外部货运压力与高价进口")
    for x in high_imports:
        if x not in severe_imports:
            add("IMPORT_DEPENDENCE_MEDIUM", "medium", f"{x['resource']} {share_label} {r1(x['import_share']*100)}%（>50%）",
                {"resource": x["resource"], "import_share_pct": r1(x["import_share"] * 100)}, "扩展本地替代产能或签订稳定供应")
    closure = None
    if imports_observed and not imports_derived and imports and all(x["local_share"] is not None for x in imports):
        closure = r1(100.0 * sum(x["local_share"] for x in imports) / len(imports))
    if isinstance(source_proxies, list):
        import_proxies.extend(source_proxies)
    proxy_shares = []
    for it in import_proxies:
        if not isinstance(it, dict) or it.get("basis") != proxy_basis:
            continue
        share = _observed_number(it.get("import_share"))
        if share is None or not 0 <= share <= 1:
            continue
        proxy_shares.append(share)
        if share > 0.50:
            resource = it.get("resource", it.get("name", "未知资源"))
            advise("PRODUCTION_DEFICIT_PROXY", f"{resource} 生产缺口代理值 {r1(share * 100)}%",
                   "人工核对资源产耗与实际进出口，再评估本地供应替代和货运压力")

    companies = data.get("companies") or sc.get("companies", data.get("companies"))
    if source_aligned and not companies:
        raw_companies = raw_source.get("companies")
        if not raw_companies and isinstance(raw_source.get("supply_chain"), dict):
            raw_companies = raw_source["supply_chain"].get("companies")
        if isinstance(raw_companies, list) and raw_companies:
            companies = raw_companies
    companies_observed = isinstance(companies, list) and (bool(companies) or not source_aligned)
    bad_by_district: dict[str, dict] = {}
    for c in companies if isinstance(companies, list) else []:
        if not isinstance(c, dict):
            companies_observed = False
            continue
        rb = _observed_number(c.get("rent_burden", c.get("rent_burden_pct")))
        if rb is not None and rb > 1.0:
            rb /= 100.0
        pm = _observed_number(c.get("profit_margin", c.get("profit_margin_pct")))
        if rb is None or pm is None:
            companies_observed = False
        high_rent = rb is not None and rb >= 0.40
        low_profit = pm is not None and pm <= 0.0
        if high_rent or low_profit:
            d = str(c.get("district", c.get("area", "unknown")))
            rec = bad_by_district.setdefault(d, {"district": d, "count": 0, "high_rent": 0, "low_profit": 0})
            rec["count"] += 1
            rec["high_rent"] += int(high_rent)
            rec["low_profit"] += int(low_profit)
    if bad_by_district:
        worst = sorted(bad_by_district.values(), key=lambda r: -r["count"])
        for rec in worst[:4]:
            add("HIGH_RENT_LOW_PROFIT_CLUSTER", "high" if rec["count"] >= 3 else "medium",
                f"片区 {rec['district']} 发现 {rec['count']} 家企业高租金/低盈利（已观测高租金 {rec['high_rent']}，低利润 {rec['low_profit']}）",
                rec, "控地价与租金：增加住房/商业用地供给、混合用途与交通可达性；对本地供应链精准减税/补贴，避免高租金挤走蓝领与小企业")

    finance = data.get("finance") or data.get("budget") or {}
    income = _observed_number(finance.get("income", finance.get("weekly_income", city.get("income"))))
    expenses = _observed_number(finance.get("expenses", finance.get("weekly_expenses", city.get("expenses"))))
    maintenance = _observed_number(finance.get("maintenance", finance.get("maintenance_cost")))
    money = _observed_number(city.get("money", data.get("money", finance.get("money"))))
    balance = _observed_number(finance.get("balance")) if source_aligned else None
    if balance is None and income is not None and expenses is not None:
        balance = income - expenses
    runway = None if source_aligned else _observed_number(finance.get("weeks_to_bankruptcy"))
    if runway is None and money is not None and balance is not None:
        runway = cash_runway_weeks(money, balance, source_aligned=source_aligned)
    opex_ratio = expense_ratio(expenses, income) if income is not None and expenses is not None else None
    maintenance_ratio = expense_ratio(maintenance, income) if income is not None and maintenance is not None else None
    fin_out = {"income": None if income is None else r1(income),
               "expenses": None if expenses is None else r1(expenses),
               "maintenance": None if maintenance is None else r1(maintenance),
               "maintenance_known": maintenance is not None,
               "opex_ratio_pct": None if opex_ratio is None else r1(opex_ratio * 100),
               "maintenance_ratio_pct": None if maintenance_ratio is None else r1(maintenance_ratio * 100),
               "weeks_to_bankruptcy": None if runway is None else r1(runway)}
    if mode == "finite":
        if money is not None and money < reserve:
            add("FINITE_CASH_RESERVE_LOW", "high", f"现金 {money:,.0f} < 储备 {reserve:,.0f}", {"money": r1(money)}, "冻结高维护费 CAPEX")
        if runway is not None and runway < 8:
            limit = 4 if runway < 4 else 8
            add("FINITE_BANKRUPTCY_COUNTDOWN", "critical" if runway < 4 else "high",
                f"现金预计可支撑不足 {limit} 周（约 {fin_out['weeks_to_bankruptcy']} 周）", fin_out,
                "立即削减 OPEX、提高税基/税率，暂停扩张与高维护费项目")
        if source_contract.has_no_residents(data):
            pass  # 没有居民就没有税收，支出比例没有意义；能撑多久看上面的现金周数
        elif income is not None and income <= 0 and expenses is not None and expenses > 0:
            add("FINITE_OPEX_RATIO_HIGH", "critical", f"收入 {income:g}，支出 {expenses:g}，无法计算支出/收入比例",
                fin_out, "核对预算并暂停新增高维护费项目")
        elif opex_ratio is not None and opex_ratio > 0.85:
            limit = 100 if opex_ratio > 1.0 else 85
            add("FINITE_OPEX_RATIO_HIGH", "high" if opex_ratio <= 1.0 else "critical",
                f"支出/收入超过 {limit}%（约 {fin_out['opex_ratio_pct']}%）", fin_out,
                "精简高 OPEX 服务，优先低成本分期发育")
        if maintenance_ratio is not None and maintenance_ratio > 0.35:
            add("FINITE_MAINTENANCE_HIGH", "medium", f"维护费/收入超过 35%（约 {fin_out['maintenance_ratio_pct']}%）", fin_out,
                "新增项目先算维护费；分期建设，避免维护费吞噬预算")
    else:
        advise("UNLIMITED_MICRO_POLICY", "无限金钱已解除国库破产拦截；保留并强化微观健康告警",
               "对低利润/高租金片区精准减税或补贴；公交低票价/免票提高分担率；监测站台满载率避免爆满")
        if bad_by_district:
            advise("UNLIMITED_SUBSIDY_TARGET", "存在高租金/低盈利企业聚集区",
                   "用负税/补贴精准扶持本地供应链与低利润企业，同时增加住房供给平抑地价；不要盲目全城免税")

    # ---------------- 3) education & demographics ----------------
    edu_raw = data.get("education") or {}
    edu_out = {}
    education_unverified = False
    MANUAL_SUPPLIED_UNVERIFIED = "MANUAL_SUPPLIED_UNVERIFIED"
    for level in ("elementary", "high_school", "college", "university"):
        e = edu_raw.get(level) if isinstance(edu_raw, dict) else None
        if not isinstance(e, dict):
            continue
        # education capacity/enrollment is a contract blind field; legacy/manual supplied
        # values are diagnostic only and must never masquerade as source_direct green.
        provenance = (city_facts.OBSERVED if e.get("provenance") == city_facts.OBSERVED
                      else MANUAL_SUPPLIED_UNVERIFIED)
        education_unverified = education_unverified or provenance == MANUAL_SUPPLIED_UNVERIFIED
        cap = num(e.get("capacity", 0))
        stu = num(e.get("students", e.get("enrollment", 0)))
        sat = (stu / cap) if cap > 0 else (None if stu <= 0 else 99.0)
        edu_out[level] = {
            "capacity": r1(cap), "students": r1(stu),
            "saturation_pct": None if sat is None else r1(sat * 100),
            "provenance": provenance,
            "status": provenance,
        }
        edu_ent = {
            "level": level, "saturation_pct": None if sat is None else r1(sat * 100),
            "provenance": provenance, "status": provenance,
        }
        eligible = _observed_number(e.get("eligible"))
        if provenance == city_facts.OBSERVED and eligible is not None and eligible > cap:
            # 游戏不会让在校生超过容量，缺口体现在预计就读需求（在读加预期申请）上，与教育面板的供需条同口径。
            # 刚入住的几个孩子还不值得停工；成规模又一个学位都没有才算严重。
            severe = level == "elementary" and cap <= 0 and eligible >= 100
            add("EDUCATION_SEAT_SHORTAGE", "critical" if severe else "high", f"{level} 预计就读需求 {r1(eligible)} 人 > 学位 {r1(cap)}",
                {**edu_ent, "eligible": r1(eligible)}, "按片区补建或扩建对应学段，先核对通学可达性")
        if sat is not None and sat > 1.0:
            add("EDUCATION_CAPACITY_OVERFLOW", "critical" if level in ("elementary", "high_school") else "high",
                f"{level} 学位饱和度 {r1(sat*100)}% > 100%", edu_ent,
                "立即扩建学校/校区或增加相应阶段学位；小学容量优先保障，防止后续中学/大学断档")
        elif sat is not None and sat > 0.85:
            add("EDUCATION_SATURATION_WARN", "medium", f"{level} 学位饱和度 {r1(sat*100)}%（>85% 黄灯）",
                edu_ent, "纳入下一期 CAPEX 计划，提前规划新校区用地")
        elif sat is not None and sat < 0.30 and cap > 0 and stu > 0 and level in ("college", "university"):
            advise("EDUCATION_UNDERUSED", f"{level} 利用率仅 {r1(sat*100)}%", "检查入学链路/学费/交通可达性，避免高阶学位不足或空置")
    if raw_education_present and not education_unverified:
        # Source-aligned strict allowlist dropped an unregistered supplemental education block;
        # record that it was present but unverified instead of silently treating it as green.
        education_unverified = True
        for level in ("elementary", "high_school", "college", "university"):
            if isinstance(raw_education.get(level), dict):
                edu_out[level] = {
                    "provenance": MANUAL_SUPPLIED_UNVERIFIED,
                    "status": MANUAL_SUPPLIED_UNVERIFIED,
                }
        edu_out["provenance"] = MANUAL_SUPPLIED_UNVERIFIED
        edu_out["status"] = MANUAL_SUPPLIED_UNVERIFIED
    if education_unverified:
        edu_out.setdefault("provenance", MANUAL_SUPPLIED_UNVERIFIED)
        edu_out.setdefault("status", MANUAL_SUPPLIED_UNVERIFIED)
        advise("EDUCATION_MANUAL_SUPPLIED_UNVERIFIED",
               "education 字段来自 legacy/manual_supplied_unverified 数据，仅供诊断，不得作为 source_direct 绿灯",
               "正式 build 前以游戏内教育面板实测人工确认；run_audit 必须阻断未核验补充字段")

    demo = data.get("demographics") or data.get("population_details") or {}
    cohorts = demo.get("age_cohorts") or demo.get("age_groups") or {}
    age_counts = {}
    for group, raw_count in cohorts.items() if isinstance(cohorts, dict) else []:
        count = _observed_number(raw_count)
        if count is not None and count >= 0:
            age_counts[str(group)] = count
    total_age = sum(age_counts.values())
    age_share = {group: r1(count / total_age * 100) for group, count in age_counts.items()} if total_age > 0 else {}
    game_age_groups = ("children", "teens", "adults", "seniors")
    game_age_total = 0
    if all(group in age_counts for group in game_age_groups):
        game_age_total = sum(age_counts[group] for group in game_age_groups)
    senior_ratio = age_counts["seniors"] / game_age_total if game_age_total > 0 else None
    senior_share = r1(senior_ratio * 100) if senior_ratio is not None else None
    aging_pressure = senior_ratio is not None and senior_ratio > 0.18
    births = demo.get("births")
    deaths = demo.get("deaths")
    demo_out = {"age_share_pct": age_share, "senior_share_pct": senior_share,
                "births": births, "deaths": deaths}
    if aging_pressure:
        add("AGING_PRESSURE", "medium", f"游戏老年组占比超过 18%（约 {senior_share}%）", demo_out,
            "核对老年组居住分布及医疗、殡葬容量")
    if deaths is not None and births is not None and num(deaths) > num(births) * 1.2:
        add("DEATH_WAVE_RISK", "high" if aging_pressure else "medium",
            f"死亡数 {deaths} 超过出生数 {births} 的 1.2 倍", demo_out, "增加墓园/火葬/医疗容量；分期开发平滑年龄队列，避免集中老龄死亡潮")

    # The legacy history and log do not bind the addition, unit, and save revision.
    zh = [] if source_aligned else data.get("zoning_history") or []
    log_res = {"entries": [], "last": None, "max": None} if source_aligned else parse_city_log_residential_added(city_log)
    added_vals = []
    if isinstance(zh, list):
        for h in zh[-6:]:
            if isinstance(h, dict):
                v = h.get("capacity_added", h.get("residential_units_added", h.get("residential_added")))
                observed = _observed_number(v)
                if observed is not None and observed >= 0:
                    added_vals.append(observed)
    last_added = added_vals[-1] if added_vals else log_res["last"]
    max_added = max(added_vals) if added_vals else log_res["max"]
    wave_thr_warn = max(1200.0, 0.20 * population)
    wave_thr_crit = max(2400.0, 0.35 * population)
    demo_out.update({"last_residential_added": None if last_added is None else r1(last_added),
                     "max_residential_added": None if max_added is None else r1(max_added),
                     "city_log_entries": log_res["entries"][-6:], "moving_wave_threshold": r1(wave_thr_warn)})
    if source_aligned:
        demo_out["moving_wave_status"] = source_contract.UNOBSERVABLE
        demo_out["moving_wave_manual_check_hint"] = "核对本存档当前版本的新增人口、单位及对应工单。"
    if last_added is not None and last_added >= wave_thr_crit:
        add("MOVING_WAVE_RISK", "critical",
            f"单期住宅新增 {r1(last_added)} ≥ 危机阈值 {r1(wave_thr_crit)}（人口 {r1(population)}）", demo_out,
            "立即停止一次性大批量高密度住宅划区，改为分期小批量；同步扩容水/电/学校/垃圾，防搬家潮与死亡潮")
    elif last_added is not None and last_added >= wave_thr_warn:
        add("MOVING_WAVE_RISK", "medium",
            f"单期住宅新增 {r1(last_added)} ≥ 预警阈值 {r1(wave_thr_warn)}（人口 {r1(population)}）", demo_out,
            "下一期拆分为 2–3 个小批次，并同步补学校/诊所/公交；观察 1 个模拟周期再决定下一批")
    if len(added_vals) >= 3 and added_vals[-1] > 0 and max(added_vals[:-1]) > 0 and added_vals[-1] > 2.5 * max(added_vals[:-1]):
        if last_added >= wave_thr_warn:
            advise("PHASED_ZONING_SUGGESTION", f"单期住宅新增较前期峰值放大 {r1(added_vals[-1]/max(added_vals[:-1]))} 倍",
                   "采用 Phased Zoning：每期住宅增量 ≤ 现有人口 10%–15%，平滑年龄队列")

    # ---------------- 4) noise, pollution & lifeline safety ----------------
    receptors_raw = data.get("receptors") or (data.get("pollution") or {}).get("sensitive_receptors") or data.get("sensitive_receptors") or []
    receptors = []
    for i, r in enumerate(receptors_raw):
        if not isinstance(r, dict):
            continue
        p = point(r)
        if p:
            flow = r.get("flow_toward_deg")
            readable = isinstance(flow, (int, float)) and not isinstance(flow, bool) and math.isfinite(flow)
            receptors.append({"id": str(r.get("id", f"r{i}")), "x": p[0], "z": p[1], "kind": _receptor_kind(r),
                              "flow_toward_deg": flow if readable else None, "groundwater": r.get("intake_source") == "ground"})
    sources_raw = (data.get("pollution") or {}).get("sources") or data.get("pollution_sources") or []
    wind_raw = ((data.get("wind") or {}).get("downwind_deg", (data.get("pollution") or {}).get("wind_downwind_deg")))
    wind = None
    if wind_raw is not None and not isinstance(wind_raw, bool):
        try:
            wind = float(wind_raw)
        except (TypeError, ValueError):
            wind = None
    wind_unknown = wind is None
    wide_buffer_sources = 0
    pollution_violations = 0
    checked_pairs = 0
    upstream_sources: list[dict] = []
    unknown_flow: list[dict] = []
    for i, s in enumerate(sources_raw):
        if not isinstance(s, dict):
            continue
        p = point(s)
        if not p:
            continue
        kind = _pkey(s.get("kind", s.get("type", "industry")))
        base_buf = float(s.get("radius_m", POLLUTION_BUFFER.get(kind, 400.0)))
        noise_only = s.get("noise_only") is True  # 水坝、核电站这类只有噪声，不污染水和空气
        source_wind = s.get("downwind_deg", wind)  # 桥给出污染源所在地的风时用它，山谷里和全图平均不同
        conservative_wind_unknown = bool(source_wind is None and kind in AIR_KINDS and not noise_only)
        effective_buf = max(base_buf, WIND_UNKNOWN_BUFFER_M) if conservative_wind_unknown else base_buf
        wide_buffer_sources += conservative_wind_unknown
        for r in receptors:
            checked_pairs += 1
            d = math.hypot(p[0] - r["x"], p[1] - r["z"])
            if r["kind"] == "water_intake":
                if kind not in WATER_RISK_KINDS or noise_only or d >= WATER_INTAKE_UPSTREAM_M:
                    continue
                flow = r["flow_toward_deg"]
                upstream = (_degree_diff(math.degrees(math.atan2(p[0] - r["x"], p[1] - r["z"])), flow) > 90.0
                            if flow is not None and not r["groundwater"] else None)
                ents = {"source": s.get("id", f"p{i}"), "receptor": r["id"], "distance_m": r1(d), "upstream": upstream}
                if d < WATER_INTAKE_BUFFER_M:
                    pollution_violations += 1
                    side = "" if upstream is None else "，在水流来向一侧" if upstream else "，在水流去向一侧"
                    add("WATER_INTAKE_CONTAMINATION_RISK", "critical",
                        f"水源取水口 {r['id']} 距 {kind} 仅 {r1(d)} m（<{WATER_INTAKE_BUFFER_M:.0f} m{side}）", ents,
                        "取水口周边 500 m 内不论上下游都不放污染源；排污口放在取水口下游，污水厂按退界核")
                elif upstream:
                    upstream_sources.append(ents)
                elif upstream is None and not r["groundwater"]:
                    unknown_flow.append(ents)
                continue
            if d < effective_buf:
                pollution_violations += 1
                sev = "critical" if (kind in ("landfill", "incinerator", "heavy_industry", "power_plant") and not noise_only
                                     and r["kind"] in ("school", "hospital")) else "high"
                ents = {"source": s.get("id", f"p{i}"), "kind": kind, "receptor": r["id"],
                        "distance_m": r1(d), "buffer_m": effective_buf}
                if conservative_wind_unknown:
                    ents.update({"base_buffer_m": base_buf, "wind_unknown": True,
                                 "buffer_basis": f"wind_unknown_max_base_{WIND_UNKNOWN_BUFFER_M:.0f}m"})
                    detail = (f"{kind} 污染源至 {r['kind']} {r['id']} 距离 {r1(d)} m < 风向未知保守缓冲 {effective_buf:.0f} m"
                              f"（基础缓冲 {base_buf:.0f} m）")
                    fix = "风向未知按 max(基础缓冲,1000 m) 保守退界；人工核对主导风向后可复核，但禁止先按基础半径放行住宅/学校/医院"
                else:
                    detail = f"{kind} 污染源至 {r['kind']} {r['id']} 距离 {r1(d)} m < 缓冲红线 {effective_buf:.0f} m"
                    fix = "按手册防污染缓冲距离外扩隔离带/迁址；缓冲带只允许绿地、道路与市政走廊，不得划住宅/学校/医院"
                add("POLLUTION_BUFFER_VIOLATION", sev, detail, ents, fix)
            elif source_wind is not None and kind in AIR_KINDS and not noise_only and d < base_buf * 1.25:
                ang = math.degrees(math.atan2(r["x"] - p[0], r["z"] - p[1])) % 360.0
                if _degree_diff(ang, float(source_wind)) <= 35.0:
                    pollution_violations += 1
                    add("DOWNWIND_POLLUTION_RISK", "high",
                        f"{r['kind']} {r['id']} 位于 {kind} 下风向 {r1(d)} m（< 下风向红线 {base_buf*1.25:.0f} m）",
                        {"source": s.get("id", f"p{i}"), "kind": kind, "receptor": r["id"], "distance_m": r1(d), "downwind_buffer_m": r1(base_buf * 1.25)},
                        "污染源移至主导风向居住区下游，或在更远下风侧重新选址")

    for code, found, where, action in (
            ("WATER_INTAKE_UPSTREAM_SOURCE", upstream_sources, "在水流来向一侧",
             "人工看是否排入同一水体；新设施改放下游，已有的由市长定迁污染源还是移取水口"),
            ("WATER_INTAKE_FLOW_UNKNOWN", unknown_flow, "读不到水流方向", "人工看水流，确认它们不在取水口上游")):
        if found:
            nearest = min(found, key=lambda e: e["distance_m"])
            advise(code, f"取水口外 500–1000 m 有 {len(found)} 处污染源，{where}；"
                         f"最近的是 {nearest['source']}，距 {nearest['receptor']} {nearest['distance_m']} m",
                   f"{action}。1000 m 是标准参考，不拦施工")

    noise_sources_raw = data.get("noise_sources") or []
    if not noise_sources_raw and sources_raw and data.get("noise") is not None:
        noise_sources_raw = (data.get("noise") or {}).get("sources") or []
    noise_violations = 0
    noise_fidelities: set[str] = set()
    top_geom_fid = _fidelity(data)
    # This exemption comes from run_audit's full-snapshot empty-road proof.
    empty_road_noise_geometry = source_aligned and road_geometry_not_applicable and not noise_sources_raw
    if empty_road_noise_geometry and top_geom_fid == source_contract.GEOMETRY_FIDELITY_ENDPOINTS_ONLY:
        top_geom_fid = None
    if top_geom_fid:
        noise_fidelities.add(top_geom_fid)
    noise_unverified_sources = 0
    noise_endpoints_only = False
    sensitive_receptors = [(r, (r["x"], r["z"])) for r in receptors if r["kind"] in SENSITIVE_TYPES]
    for i, ns in enumerate(noise_sources_raw):
        if not isinstance(ns, dict):
            continue
        p = point(ns)
        if not p:
            continue
        ns_fid = _fidelity(ns)
        if ns_fid is None and ("x2" in ns and "z2" in ns) and not (ns.get("curve") or ns.get("points")):
            ns_fid = "ENDPOINTS_ONLY"
        if ns_fid:
            noise_fidelities.add(ns_fid)
        endpoints_only = ns_fid in ("ENDPOINTS_ONLY", "UNOBSERVABLE")
        if endpoints_only:
            noise_unverified_sources += 1
            noise_endpoints_only = True
        kind = _nkey(ns.get("kind", ns.get("type", "commercial")))
        buf = float(ns.get("buffer_m", NOISE_BUFFER.get(kind, 50.0)))
        p2 = None
        if "x2" in ns and "z2" in ns:
            p2 = (float(ns["x2"]), float(ns["z2"]))
        elif isinstance(ns.get("to"), (list, dict)):
            p2 = point(ns.get("to"))
        curve = [q for q in (point(v) for v in ns.get("points") or []) if q]
        bounds = curve if len(curve) >= 2 else [p]
        if len(bounds) == 1 and p2:
            bounds.append(p2)
        segments = list(zip(bounds, bounds[1:]))
        xs, zs = zip(*bounds)
        # A source cannot reach outside its expanded bounding box. Round outward
        # to cover the float arithmetic of the original segment projection.
        pad = buf + 4 * math.ulp(max(map(abs, (*xs, *zs, buf))))
        min_x, max_x = min(xs) - pad, max(xs) + pad
        min_z, max_z = min(zs) - pad, max(zs) + pad
        for r, (x, z) in sensitive_receptors:
            if x < min_x or x > max_x or z < min_z or z > max_z:
                continue
            d = (min(_dist_point_seg((x, z), a, b) for a, b in segments) if segments
                 else math.hypot(p[0] - x, p[1] - z))
            if d < buf:
                noise_violations += 1
                ents = {"source": ns.get("id", f"n{i}"), "kind": kind, "receptor": r["id"], "distance_m": r1(d), "buffer_m": buf}
                detail = f"{kind} 噪声源距 {r['kind']} {r['id']} 仅 {r1(d)} m < 退界 {buf:.0f} m"
                if endpoints_only:
                    ents.update({"geometry_fidelity": ns_fid or "ENDPOINTS_ONLY", "requires_manual_review": True,
                                 "distance_basis": "straight_chord_endpoints"})
                    detail += "（端点弦线近似，弯道/曲线段需人工截图复核）"
                add("NOISE_BUFFER_VIOLATION", "high" if r["kind"] in ("school", "hospital") else "medium",
                    detail, ents,
                    "按 GB 3096 声环境退界布置隔音屏障/绿化带，或调整住宅/学校/医院用地；高噪声源远离 1/2 类声环境敏感区")
    noise_geometry_unverified = bool(
        noise_endpoints_only
        or top_geom_fid in ("ENDPOINTS_ONLY", "UNOBSERVABLE")
        or (source_aligned and not noise_sources_raw and not empty_road_noise_geometry
            and top_geom_fid != source_contract.GEOMETRY_FIDELITY_OBSERVED)
    )
    if noise_geometry_unverified:
        advise("NOISE_GEOMETRY_ENDPOINTS_ONLY",
               f"{noise_unverified_sources} 个噪声源仅有端点/弦线几何（ENDPOINTS_ONLY），直线距离无冲突不代表真实曲线段满足退界",
               "人工截图/游戏内道路面板复核弯道与曲线段噪声退界；保真不足时不得按直线绿灯光放行")

    # optional municipal service coverage (fire/police/healthcare/garbage)
    svc_gaps: int | None = None  # None 表示一类设施都没查过，不能写成 0 缺口
    services = data.get("services") or {}
    # 原生快照的住宅按建筑清单的类别认：受体按名字分类时，仓库和消防分队（名字带 house）会混进住宅。
    covered = receptors
    if data.get("built_sites") is not None:
        covered = [{**site, "kind": "residential"} for site in data["built_sites"] if site["kind"] == "residential"]
        covered += [r for r in receptors if r["kind"] in ("school", "hospital")]
    # 游戏自己按道路算的覆盖率，和直线筛查一起给出。
    road_coverage = {str(row.get("service")): row.get("coveredPercent")
                     for row in ((city_facts.sections(raw_source).get("serviceCoverage") or {}).get("services") or [])
                     if isinstance(row, dict)}
    if isinstance(services, dict):
        for svc, spec in services.items():
            sk = _nkey(svc)
            if sk not in SCHOOL_RADIUS and svc not in SCHOOL_RADIUS:
                continue
            radius = float(spec.get("radius_m", SCHOOL_RADIUS.get(svc, 1000.0))) if isinstance(spec, dict) else SCHOOL_RADIUS[svc]
            stations = []
            if isinstance(spec, dict):
                for st in spec.get("stations") or []:
                    p = point(st)
                    if p:
                        stations.append(p)
            # 建筑清单完整时，一座站都没有就是全城未覆盖，不是“没有可查的”。
            if not stations and not source_aligned:
                continue
            destroyed = spec.get("destroyed") if isinstance(spec, dict) else None
            destroyed = destroyed or 0
            targets = [r for r in covered if r["kind"] == "residential"
                       or r["kind"] in ("school", "hospital") and svc in ("fire", "healthcare")]
            if not targets:
                continue
            far: list[tuple[float, dict]] = []
            for r in targets:
                nearest = min((math.hypot(r["x"] - s[0], r["z"] - s[1]) for s in stations), default=math.inf)
                if nearest > radius:
                    far.append((nearest, r))
            # 垃圾车按路网全城收运，原生快照上直线半径只作提示，不算缺口；一座处理设施都没有时照缺口报。
            truck_served = source_aligned and svc == "garbage" and bool(stations)
            if not truck_served:
                svc_gaps = (svc_gaps or 0) + len(far)
            if not far:
                continue
            # 每类设施一条：按 500 m 网格给出缺口最集中的位置。
            cells: dict[tuple[int, int], list[dict]] = {}
            for _, r in far:
                cells.setdefault((int(r["x"] // 500), int(r["z"] // 500)), []).append(r)
            clusters = [{"x": round(sum(r["x"] for r in members) / len(members)),
                         "z": round(sum(r["z"] for r in members) / len(members)), "count": len(members)}
                        for members in sorted(cells.values(), key=len, reverse=True)[:3]]
            worst_d, worst = max(far, key=lambda pair: pair[0])
            where = "、".join(f"({c['x']},{c['z']}) {c['count']} 栋" for c in clusters)
            detail = (f"{svc}：{len(far)} / {len(targets)} 栋住宅等离最近站点超过 {radius:.0f} m（直线距离），集中在 {where}"
                      if stations else
                      f"{svc}：建筑清单里没有{'在用' if destroyed else '认得出'}的设施，{len(targets)} 栋住宅等全部未覆盖")
            if destroyed:
                detail += f"；{destroyed} 座设施挂着已毁图标，未计入覆盖"
            if truck_served:
                advise("GARBAGE_RADIUS_SCREEN", detail + "；垃圾车按路网收运，是否缺处理看垃圾读数和告警图标",
                       "核对垃圾信息视图的覆盖和积压")
                continue
            share = road_coverage.get({"fire": "FireRescue", "police": "Police", "healthcare": "Healthcare"}.get(svc, ""))
            if share is not None:
                detail += f"；游戏按道路算的覆盖读数 {share}%（以服务视图为准）"
            add("EMERGENCY_SERVICE_COVERAGE_GAP", "medium", detail,
                {"service": svc, "count": len(far), "checked": len(targets), "facilities": len(stations),
                 "destroyed": destroyed, "clusters": clusters, "receptor": worst["id"],
                 "nearest_m": None if math.isinf(worst_d) else r1(worst_d), "radius_m": radius},
                "分布式多点布设并绑定片区；消防/医疗/环卫按服务半径补点；实际覆盖以服务视图为准")
    if data.get("wrecked_unlisted"):
        advise("EMERGENCY_COVERAGE_UNCHECKED",
               f"有 {data['wrecked_unlisted']} 个已毁图标的对象不在告警清单里，覆盖结论可能把毁损站点算作在用",
               "在画面里核对消防、警局、医院和垃圾设施是否完好")
    if source_aligned and not services and population > 0:
        advise("EMERGENCY_COVERAGE_UNCHECKED", "建筑清单缺失或截断，消防、警务、医疗、环卫覆盖没有检查",
               "补采完整建筑清单，或在各服务信息视图里核对")

    # ---------------- 5) v1.7: 五维污染/含水层资源、健康vs福祉、光伏阴天、非可再生资源、休闲与冷门公交 ----------------
    res_in = data.get("resources") or {}
    pollution_zones = []
    for i, s in enumerate(sources_raw):
        if isinstance(s, dict):
            p = point(s)
            if p:
                pollution_zones.append({"id": str(s.get("id", f"p{i}")), "kind": _pkey(s.get("kind", "industry")), "x": p[0], "z": p[1],
                                        "radius_m": float(s.get("radius_m", POLLUTION_BUFFER.get(_pkey(s.get("kind", "industry")), 400.0)))})
    for i, pz in enumerate(data.get("pollution_zones") or []):
        if isinstance(pz, dict):
            p = point(pz)
            if p:
                pollution_zones.append({"id": str(pz.get("id", f"pz{i}")), "kind": _pkey(pz.get("kind", "industry")), "x": p[0], "z": p[1],
                                        "radius_m": float(pz.get("radius_m", 300.0))})
    resource_sensitivity = []
    for key, label, minbuf in (("aquifer", "aquifer", 300.0), ("groundwater_aquifers", "aquifer", 300.0),
                               ("fertile_land", "fertile_land", 150.0), ("fertile", "fertile_land", 150.0),
                               ("fishing_grounds", "fishing_ground", 300.0), ("fishery", "fishing_ground", 300.0)):
        for i, pt in enumerate(res_in.get(key) or []):
            if isinstance(pt, dict):
                p = point(pt)
                if p:
                    resource_sensitivity.append({"id": str(pt.get("id", f"{label}{i}")), "kind": label, "x": p[0], "z": p[1],
                                                 "radius_m": float(pt.get("radius_m", minbuf)), "minbuf": minbuf})
    five_dim_hits = 0
    for pz in pollution_zones:
        for rs in resource_sensitivity:
            d = math.hypot(pz["x"] - rs["x"], pz["z"] - rs["z"])
            buf = max(pz["radius_m"] * 0.5, rs["minbuf"])
            if d < buf:
                five_dim_hits += 1
                add("AQUIFER_OR_RESOURCE_POLLUTION_RISK", "critical" if rs["kind"] == "aquifer" else "high",
                    f"{pz['kind']} 污染源距 {rs['kind']} {rs['id']} 仅 {r1(d)} m（< {buf:.0f} m）",
                    {"source": pz["id"], "kind": pz["kind"], "resource": rs["id"], "resource_kind": rs["kind"], "distance_m": r1(d), "buffer_m": buf},
                    "严禁工业/垃圾/污水紧邻地下含水层、沃土或渔场；重污染源迁至上风向/上游之外并留隔离带")
    garbage_backlog = data.get("garbage_backlog") or res_in.get("garbage_backlog") or {}
    util = data.get("utilities") or {}
    garbage_overflow = bool(garbage_backlog.get("overflow") or garbage_backlog.get("uncollected_tons", 0) > garbage_backlog.get("safe_storage_tons", 1e9) or data.get("garbage_secondary_pollution"))
    if garbage_overflow or (isinstance(util.get("garbage"), dict) and num(util["garbage"].get("consumption", 0)) > num(util["garbage"].get("capacity", 1e18))):
        garbage_overflow = True
        add("GARBAGE_OVERFLOW_SECONDARY_POLLUTION", "critical" if garbage_backlog.get("overflow") else "high",
            "垃圾积压/未清运触发地表与空气二次污染" + (f"（积压 {r1(num(garbage_backlog.get('uncollected_tons', 0)))} t）" if garbage_backlog else ""),
            garbage_backlog or {"garbage_overflow": True},
            "立即扩容垃圾处理/清运，禁止在溢流解除前启用高级工业污染治理或扩大工业/商业；监测地表/空气污染层")

    if (garbage_backlog.get("buildings_over_warning") or 0) > 0 and not garbage_overflow:
        add("GARBAGE_UNCOLLECTED", garbage_backlog.get("uncollected_severity") or "medium", f"{garbage_backlog['buildings_over_warning']} 栋建筑垃圾超过告警线",
            garbage_backlog, "核对垃圾车数量与到达路径，再判断是否缺处理能力")

    # Health vs Well-being split
    wf = data.get("wellbeing") or data.get("happiness_factors") or (data.get("services") or {}).get("happiness_factors") or {}
    health_keys = {"healthcare", "health", "pollution", "sickness", "water", "sewage", "medical"}
    well_keys = {"noise", "mail", "post", "leisure", "entertainment", "welfare", "wellbeing", "parks", "recreation", "crime", "traffic"}
    health_score = well_score = non_crime_well_score = 0.0
    if isinstance(wf, dict):
        for k, v in wf.items():
            val = _observed_number(v)
            if val is None or val >= 0:
                continue
            kl = str(k).lower()
            group = HAPPINESS_FACTOR_GROUPS.get(kl)
            if source_aligned and val > -0.5:
                continue  # 游戏提示框四舍五入到整数，不足 1 点的不显示
            if group == "health" or group is None and any(h in kl for h in health_keys):
                health_score += abs(val)
            elif group == "wellbeing" or group is None and any(w in kl for w in well_keys):
                well_score += abs(val)
                if "crime" not in kl:
                    non_crime_well_score += abs(val)
    diag = "none"
    mapped = []
    if source_aligned and not wf:
        diag = "manual_check"
    elif health_score > 0 or well_score > 0:
        if health_score > 0 and well_score > 0:
            diag = "mixed"
        else:
            diag = "health" if health_score > 0 else "wellbeing"
    if diag in ("health", "mixed"):
        mapped.append("utilities-grid-agent")
        add("HEALTH_DEFICIT", "high", f"健康类因子负分合计 {r1(health_score)}（污染/医疗/给排水）", {"health_score": r1(health_score)},
            "归口 utilities-grid-agent：先治污染源与给排水，再补医疗；不要用加公园/商业掩盖健康问题")
    if diag in ("wellbeing", "mixed"):
        mapped.extend(["active-parking-agent", "public-services-agent", "eco-resilience-agent"])
        add("WELLBEING_DEFICIT", "high", f"福祉类因子负分合计 {r1(well_score)}（噪声/邮政/休闲/福利/犯罪）", {"wellbeing_score": r1(well_score)},
            "核对出现负分的因子及其分布，再按已证问题评估邮政、噪声、休闲、福利和治安服务")
    crime_rate = _observed_number(data.get("crime_rate"))
    if crime_rate is not None and crime_rate >= 40.0 and non_crime_well_score > 0:
        mapped.append("public-services-agent")
        add("LOW_WELLBEING_CRIME_LINK", "high",
            f"非犯罪福祉因子负分合计 {r1(non_crime_well_score)}，同时观测到犯罪率 {crime_rate:g}%",
            {"crime_rate": crime_rate, "non_crime_wellbeing_score": r1(non_crime_well_score)},
            "结合空间分布和时序分别核对福祉、就业及治安证据，再评估对应服务")

    # Solar cloudy derating + winter peak
    solar_cap = num(el.get("solar_capacity_mw", 0))
    non_solar = num(el.get("non_solar_capacity_mw", 0))
    if non_solar <= 0 and solar_cap > 0:
        non_solar = max(0.0, cap_mw - solar_cap)
    solar_eff = solar_cap * 0.75  # 阴天 -25%
    winter_peak_for_solar = winter_peak if winter_peak is not None else winter_peak_estimated_raw
    if solar_cap > 0 or el.get("cloudy") or el.get("weather") == "cloudy":
        effective = non_solar + solar_eff
        solar_reserve = ((effective - winter_peak_for_solar) / winter_peak_for_solar * 100.0) if (winter_peak_for_solar and winter_peak_for_solar > 0) else None
        elec_summary.update({"solar_capacity_mw": r1(solar_cap), "solar_cloudy_effective_mw": r1(solar_eff),
                             "effective_capacity_cloudy_mw": r1(effective), "cloudy_winter_reserve_pct": None if solar_reserve is None else r1(solar_reserve)})
        if source_aligned and measured_winter_peak is None:
            elec_summary["estimated_cloudy_winter_reserve_pct"] = None if solar_reserve is None else r1(solar_reserve)
            elec_summary["cloudy_winter_reserve_status"] = source_contract.UNOBSERVABLE
            if solar_reserve is not None and (solar_reserve < elec_reserve_min * 100.0 or effective < winter_peak_for_solar):
                advise("SOLAR_CLOUDY_WINTER_ESTIMATE_SHORTFALL",
                       f"按估算冬季峰值计算的阴天折减后净装机 {r1(effective)} MW、估算备用 {r1(solar_reserve)}% 偏低，需人工核对冬季峰值面板",
                       "补非光电源/跨区购电通道或储能；冬季峰值须人工实测确认后再判定 T1")
        elif winter_peak_status == "GAME_CURVE":
            # 上面的冬季判断已按阴天光伏折减，这里只提醒夜里没有光伏。
            night_gap = num(el.get("winter_night_gap_mw"))
            if night_gap + winter_peak * elec_reserve_min > 0:
                advise("ELECTRICITY_WINTER_NIGHT",
                       (f"冬季夜间没有光伏，按峰值还差 {r1(night_gap)} MW，要靠储能"
                        f"（容量 {r1(num(el.get('battery_capacity_mwh')))} MWh）或外购" if night_gap > 0 else
                        "冬季夜间没有光伏，按峰值供得上，但不足两成余量"),
                       "核对储能一夜的放电量；不够就补非光伏电源")
        elif solar_reserve is not None and (solar_reserve < elec_reserve_min * 100.0 or effective < winter_peak_for_solar):
            add("SOLAR_CLOUDY_WINTER_SHORTFALL", "critical" if effective < winter_peak_for_solar else "high",
                f"阴天 -25% 折减后净装机 {r1(effective)} MW（光伏 {r1(solar_cap)}→{r1(solar_eff)} MW），冬季备用 {r1(solar_reserve)}%",
                {"solar_capacity_mw": r1(solar_cap), "effective_mw": r1(effective), "winter_peak_mw": r1(winter_peak_for_solar)},
                "按光伏阴天 -25% 出力 + 冬季取暖峰值双压校核；补非光电源/跨区购电通道或储能，保持 ≥20% 备用")

    # Non-renewable resources (ore/oil)
    res_summary = {}
    for rk in ("ore", "oil", "coal"):
        rv = res_in.get(rk)
        if not isinstance(rv, dict):
            continue
        rem_pct = _observed_number(rv.get("remaining_pct"))
        if rv.get("remaining_pct") is None:
            remaining = _observed_number(rv.get("remaining_units"))
            total = _observed_number(rv.get("total_units"))
            if remaining is not None and total is not None and total > 0 and 0 <= remaining <= total:
                rem_pct = remaining / total * 100.0
        if rem_pct is None or not 0 <= rem_pct <= 100:
            continue
        rate = _observed_number(rv.get("depletion_rate_pct_per_period"))
        periods_left = rem_pct / rate if rate is not None and rate > 0 else None
        res_summary[rk] = {"remaining_pct": r1(rem_pct),
                           "depletion_rate_pct_per_period": r1(rate) if rate is not None and rate >= 0 else None,
                           "periods_left": r1(periods_left) if periods_left is not None and math.isfinite(periods_left) else None}
        if rem_pct < 10.0:
            # 桥读到的是自然开采的结果，不可逆，按严重处理会让城市永远不能再施工。
            add("NONRENEWABLE_DEPLETION_WARNING", "high" if source_aligned else "critical", f"{rk} 剩余储量 {r1(rem_pct)}%（<10%）", res_summary[rk],
                "立即启动产业转型：从资源开采转向加工/旅游/办公/高教；提前重构货运走廊并向 economy-fiscal-agent 发预警")
        elif rem_pct < 25.0:
            add("NONRENEWABLE_DEPLETION_WARNING", "medium", f"{rk} 剩余储量 {r1(rem_pct)}%（<25%）", res_summary[rk],
                "制定 2–3 期转型预案：限制新开采分区、发展替代产业与货运重构")

    # Leisure capacity & cold transit lines
    leisure = data.get("leisure") or res_in.get("leisure", data.get("leisure"))
    venues = leisure
    if isinstance(leisure, dict):
        venue_lists = [leisure[k] for k in ("venues", "attractions", "parks") if isinstance(leisure.get(k), list)]
        venues = next((items for items in venue_lists if items), [] if venue_lists else None)
    leisure_observed = isinstance(venues, list)
    leisure_over = leisure_idle = 0
    for i, v in enumerate(venues if isinstance(venues, list) else []):
        if not isinstance(v, dict):
            leisure_observed = False
            continue
        capv = _observed_number(v.get("capacity"))
        vis = _observed_number(v.get("visitors", v.get("visitor_count")))
        if capv is None or capv <= 0 or vis is None or vis < 0:
            leisure_observed = False
            continue
        ratio = vis / capv
        ratio_pct = ratio * 100
        if not math.isfinite(ratio_pct):
            leisure_observed = False
            continue
        vid = str(v.get("id", v.get("name", f"v{i}")))
        if ratio > 0.90:
            leisure_over += 1
            add("LEISURE_OVERCROWDED", "medium", f"休闲场所 {vid} 使用率 {r1(ratio_pct)}% >90%", {"venue": vid, "ratio_pct": r1(ratio_pct)},
                "扩容或分流；晴雨天在户外公园与室内商业之间平衡休闲容量，避免单点爆满")
        elif ratio < 0.10:
            leisure_idle += 1
            add("LEISURE_UNDERUSED", "low", f"休闲场所 {vid} 使用率 {r1(ratio_pct)}% <10%", {"venue": vid, "ratio_pct": r1(ratio_pct)},
                "检查步行/公交可达性与吸引力；避免盲目新建同质公园/景点，先提升可达性或改为其他用途")
    transit_lines = data.get("transit_lines") or (data.get("transit") or {}).get("lines") or res_in.get("transit_lines") or []
    cold_candidates = []
    for i, ln in enumerate(transit_lines):
        if not isinstance(ln, dict):
            continue
        if ln.get("active") is False or ln.get("isCargo", ln.get("cargo")) is True:
            continue
        typ = str(ln.get("type", ln.get("mode", "bus"))).lower()
        vehicle_value = ln.get("vehicles", ln.get("vehicle_count"))
        vehicles = _observed_number(vehicle_value)
        riders = _observed_number(ln.get("daily_riders"))
        if typ in ("metro", "rail", "train", "cargo", "freight") or vehicles is None or vehicles <= 1 or riders is None or riders < 0:
            continue
        cap_veh = _observed_number(ln.get("capacity_per_vehicle"))
        trips = _observed_number(ln.get("trips_per_day"))
        if cap_veh is None or cap_veh <= 0 or trips is None or trips <= 0:
            continue
        one_vehicle_cap = cap_veh * trips
        if math.isfinite(one_vehicle_cap) and riders <= one_vehicle_cap:
            lid = str(ln.get("id", f"line{i}"))
            cold_candidates.append({"line_id": lid, "type": typ, "vehicles": vehicle_value,
                                    "daily_riders": r1(riders), "one_vehicle_capacity": r1(one_vehicle_cap)})
            add("COLD_TRANSIT_SINGLE_VEHICLE_CANDIDATE", "low",
                f"冷门接驳线 {lid} 日客流 {r1(riders)} ≤ 估算单车日运力 {r1(one_vehicle_cap)}", cold_candidates[-1],
                "人工核对高峰、替代线路及覆盖，再决定是否试行单车运营并复测候车与服务水平")

    # TIA pre-construction admission (driven by optional data['tia'])
    tia_raw = data.get("tia")
    tia_res = evaluate_tia_admission(data) if isinstance(tia_raw, dict) else None
    if tia_res is not None and not tia_res["build_allowed"]:
        add("TIA_ADMISSION_BLOCKED", "high",
            "施工前 TIA 准入未通过：" + "；".join(tia_res["reasons"][:4]),
            {"build_allowed": False, "admission": tia_res["admission"], "violations": tia_res["violations"]},
            "缩小单次批次至 ≤2 个完整街坊、人口增量 ≤现有人口 10%–15%（0 人口走 bootstrap 上限），并人工确认 v/c≤0.85 后重跑")
    tia_summary = None
    if tia_res is not None:
        tia_summary = {k: tia_res[k] for k in (
            "build_allowed", "admitted", "admission", "status", "bootstrap", "population",
            "population_increment", "blocks", "max_blocks", "population_limit_10pct",
            "population_limit_15pct", "max_allowed_increment", "v_c", "v_c_confirmed",
            "max_v_c", "reasons", "warnings", "violations")}

    # sort & output
    issues.sort(key=lambda x: (SEV.get(x["severity"], 9), x["code"]))
    counts: dict[str, int] = {}
    for it in issues:
        counts[it["severity"]] = counts.get(it["severity"], 0) + 1
    imports_high_out = len(high_imports) if imports_observed else None
    estimated_imports_high = sum(share > 0.50 for share in proxy_shares) if proxy_shares else None
    estimated_local_closure = r1(100.0 * (1.0 - sum(proxy_shares) / len(proxy_shares))) if proxy_shares else None
    bad_company_clusters_out = len(bad_by_district) if companies_observed else None
    imports_status = (source_contract.UNOBSERVABLE if not imports_observed
                      else "DERIVED_BY_GAME_FORMULA" if imports_derived else "OBSERVED")
    companies_status = "OBSERVED" if companies_observed else source_contract.UNOBSERVABLE
    leisure_status = "OBSERVED" if leisure_observed else source_contract.UNOBSERVABLE
    if noise_endpoints_only or top_geom_fid == source_contract.GEOMETRY_FIDELITY_ENDPOINTS_ONLY:
        noise_geometry_fidelity = "ENDPOINTS_ONLY"
    elif top_geom_fid == "UNOBSERVABLE":
        noise_geometry_fidelity = "UNOBSERVABLE"
    elif "OBSERVED" in noise_fidelities:
        noise_geometry_fidelity = "OBSERVED"
    elif noise_sources_raw and not source_aligned:
        noise_geometry_fidelity = "OBSERVED"
    else:
        noise_geometry_fidelity = None
    noise_violations_status = (source_contract.UNOBSERVABLE
                               if noise_geometry_unverified
                               else ("OBSERVED" if noise_sources_raw else None))
    noise_geometry_status = (source_contract.UNOBSERVABLE if noise_geometry_unverified
                             else ("OBSERVED" if noise_sources_raw else None))
    health_ok = _health_ok_from_issues(issues)
    unverified_manual_fields = ["education"] if education_unverified else []
    education_status = MANUAL_SUPPLIED_UNVERIFIED if education_unverified else None
    pollution_source_inventory = (source_contract.UNOBSERVABLE if (source_aligned and not sources_raw)
                                  else ("OBSERVED" if sources_raw else None))
    result = {
        "ok": True, "city": city_name, "mode": mode, "mode_source": mode_source,
        "health_ok": health_ok, "city_health_ok": health_ok,
        "manual_review_required": noise_geometry_unverified,
        "geometry_unverified": noise_geometry_unverified,
        "geometry_fidelity": noise_geometry_fidelity,
        "road_centerline_geometry": noise_geometry_fidelity,
        "geometry_status": noise_geometry_status,
        "manual_supplied_unverified": unverified_manual_fields,
        "education_status": education_status,
        "education_provenance": education_status,
        "summary": {
            "issues_total": len(issues), "issues_shown": min(len(issues), max_issues), "by_severity": counts,
            "health_ok": health_ok, "city_health_ok": health_ok,
            "manual_review_required": noise_geometry_unverified,
            "geometry_unverified": noise_geometry_unverified,
            "geometry_status": noise_geometry_status,
            "road_centerline_geometry": noise_geometry_fidelity,
            "manual_supplied_unverified": unverified_manual_fields,
            "education_status": education_status,
            "education_provenance": education_status,
            "electricity": elec_summary, "substation_pressure_events": sub_pressure,
            "imports_high": imports_high_out, "local_closure_pct": closure,
            "imports_status": imports_status,
            "estimated_imports_high": estimated_imports_high,
            "estimated_local_closure_pct": estimated_local_closure,
            "estimated_imports_basis": proxy_basis if proxy_shares else None,
            "bad_company_clusters": bad_company_clusters_out, "companies_status": companies_status,
            "finance": fin_out, "education": edu_out,
            "demographics": demo_out,
            "pollution_pairs_checked": checked_pairs if not source_aligned else (checked_pairs or None),
            "pollution_violations": pollution_violations if not source_aligned or sources_raw else None,
            "pollution_source_inventory": pollution_source_inventory,
            "wind_downwind_deg": wind,
            "wind_status": source_contract.UNOBSERVABLE if wind_unknown else "OBSERVED",
            "wind_unknown_conservative_buffer_applied": wide_buffer_sources > 0,
            "wind_unknown_sources": wide_buffer_sources,
            "noise_violations": noise_violations if not source_aligned or noise_sources_raw else None,
            "noise_violations_status": noise_violations_status,
            "noise_geometry_fidelity": noise_geometry_fidelity,
            "noise_geometry_unverified_sources": noise_unverified_sources,
            "noise_manual_review_required": noise_geometry_unverified,
            "service_gaps": svc_gaps, "garbage_accumulation_rate": data.get("garbage_accumulation_rate"),
            "gridmaps": data.get("gridmaps_summary") or {},
            "five_dim_pollution_hits": five_dim_hits if not source_aligned or resource_sensitivity else None,
            "garbage_overflow": garbage_overflow if not source_aligned or garbage_backlog or (isinstance(util.get("garbage"), dict)) else None,
            "diagnosis": {"root_cause": source_contract.UNOBSERVABLE if diag == "manual_check" else diag,
                          "health_score": None if diag == "manual_check" else r1(health_score),
                          "wellbeing_score": None if diag == "manual_check" else r1(well_score),
                          "mapped_agents": sorted(set(mapped))},
            "resources": res_summary,
            "leisure_overcrowded": leisure_over if leisure_observed else None,
            "leisure_underused": leisure_idle if leisure_observed else None,
            "leisure_status": leisure_status,
            "cold_transit_candidates": None if source_aligned else cold_candidates[:8],
            "tia_admission": tia_summary,
        },
        "observability": source_contract.observability_for_script("audit_city_systems"),
        "tia_admission": tia_res,
        "build_allowed": None if tia_res is None else tia_res["build_allowed"],
        "admission": None if tia_res is None else tia_res["admission"],
        "noise_geometry_fidelity": noise_geometry_fidelity,
        "issues": issues[:max_issues],
        "advisories": advisories,
    }
    return _attach_identity(result, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def _tia_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _check_junction_records(data: dict, records: list[dict], vc_ids: list[str], identity: dict) -> dict:
    """核对“路口通畅核实”证据：核对单未被改动、身份与范围相符，再由原始读数重算每个路口。"""
    import junction_review as jr  # 只有这种证据才需要；它反过来复用本文件的几何函数

    violations: list[dict] = []
    reference = data.get("junction_review")
    scope = data["affected_intersection_ids"]

    def add(code: str, message: str) -> dict:
        violations.append({"code": code, "message": message})
        return {"violations": violations}

    if (not isinstance(reference, dict) or reference.keys() != {"path", "sha256"}
            or not all(_tia_text(value) for value in reference.values())):
        return add("TIA_JUNCTION_REVIEW_INVALID", "须以 path 和 sha256 指明市长签字所依据的核对单")
    try:
        raw = (REPO_ROOT / reference["path"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != reference["sha256"].lower():
            return add("TIA_JUNCTION_REVIEW_INVALID", "核对单内容与签字时不同，须重新核对签字")
        review = jr.validate_review(json.loads(raw))
    except (OSError, ValueError) as exc:
        return add("TIA_JUNCTION_REVIEW_INVALID", f"核对单不可用：{exc}")
    mismatched = [key for key, value in identity.items()
                  if type(review.get(key)) is not type(value) or review[key] != value]
    if review["samples"][-1]["run_id"] != identity["run_id"]:
        mismatched.append("samples[-1].run_id")
    if mismatched:
        return add("TIA_IDENTITY_MISMATCH", "核对单与当前工单不一致：" + "、".join(mismatched))

    for code, message in jr.review_problems(review):
        add(code, message)
    last_sample = jr.aware_time(review["samples"][-1]["sampled_at"])

    def signed(record: Any) -> bool:
        moment = jr.aware_time(record.get("confirmed_at")) if isinstance(record, dict) else None
        return (moment is not None and moment >= last_sample and record.get("confirmed") is True
                and all(_tia_text(record.get(key)) for key in ("confirmed_by", "evidence_ref")))

    signing = f"须由市长在最后一次取样（{review['samples'][-1]['sampled_at']}）之后明确签字，并附签字人、带时区的时间和证据"
    readings = {junction["intersection_id"]: junction["readings"] for junction in review["junctions"]}

    def judge(name: str, checks: dict | None = None) -> dict:
        return jr.evaluate_junction(readings[name], review["samples"], review["basis"], checks)

    missing = set(review["required_intersection_ids"]) - set(scope)
    if missing:
        add("TIA_JUNCTION_SCOPE_INCOMPLETE", "方案漏报受影响路口：" + "、".join(sorted(missing)))
    indexes: dict[str, float] = {}
    for record in records:
        name = record["intersection_id"]
        if not signed(record):
            add("TIA_JUNCTION_UNCONFIRMED", f"路口 {name} {signing}")
        if name not in readings:
            add("TIA_JUNCTION_SCOPE_INCOMPLETE", f"核对单里没有路口 {name} 的读数")
            continue
        checks = record.get("checks")
        verdict = judge(name, checks if isinstance(checks, dict) else {})
        indexes[name] = verdict["index"]
        for code, message in verdict["violations"]:
            add(code, f"路口 {name}：{message}")
    for name in vc_ids:
        # 核对单已读到堵塞时，改报 v/c 不能绕过；取样次数只约束路口通畅核实。
        verdict = judge(name) if name in readings else {"violations": (), "queue_check": False}
        for code, message in verdict["violations"]:
            if code != "TIA_JUNCTION_SAMPLES_INSUFFICIENT":
                add(code, f"路口 {name}（改报 v/c）：{message}")
        if verdict["queue_check"]:
            add("TIA_JUNCTION_CHECK_FAILED", f"路口 {name} 须看排队能否清空，不能改报 v/c；请改用 game_traffic_view 并签 queue_clears")
    passed = [name for name in review["pass_through_intersection_ids"] if name not in scope]
    for name in passed:
        verdict = judge(name)
        if verdict["loaded"] or verdict["queue_check"]:
            add("TIA_JUNCTION_SCOPE_INCOMPLETE", f"途经路口 {name} 有车或有排队，须列入受影响路口单独签字")
            continue
        for code, message in verdict["violations"]:
            add(code, f"途经路口 {name}：{message}")
    if passed and not signed(data.get("pass_through_confirmed")):
        add("TIA_JUNCTION_UNCONFIRMED", f"途经的 {len(passed)} 个空路口（pass_through_confirmed）{signing}")
    warnings = []
    if review["basis"] == "segment":
        warnings.append({"code": "TIA_JUNCTION_DIRECTION_UNSPLIT",
                         "message": "当前桥不分行车方向、读不到路口内部，且车流已取整；单向拥堵看颜色看不出来，"
                                    "须逐个进口看 3 次放行是否清空"})
    return {"violations": violations, "warnings": warnings, "indexes": indexes, "basis": review["basis"], "passed": passed,
            "note": jr.NOTE, "recheck_frames": jr.FRAMES_PER_DAY, "site": review.get("site")}


def _evaluate_tia_proposal(data: Any, args: argparse.Namespace, snapshot: Any = None) -> dict:
    """Check an explicit work-order proposal before applying the existing TIA thresholds."""
    result = {"admission": "DENY", "applicable": None, "violations": []}

    def deny(code: str, message: str) -> dict:
        result["violations"].append({"code": code, "message": message})
        return result

    if not isinstance(data, dict):
        return deny("TIA_INPUT_INVALID", "TIA 输入必须为 JSON 对象")

    id_fields = ("save_id", "run_id", "wo_id", "proposal_id")
    allowed_fields = {*id_fields, "synthetic", "revision", "proposal_types",
                      "affected_intersection_ids", "observations", "junction_review",
                      "pass_through_confirmed", "housing", "plan_sha256"}
    if data.keys() - allowed_fields:
        return deny("TIA_INPUT_INVALID", "TIA 输入含未定义字段")
    for field in id_fields:
        if not _tia_text(data.get(field)) or data[field] != getattr(args, field):
            return deny("TIA_IDENTITY_MISMATCH", f"{field} 缺失、无效或与当前工单不一致")
    revision = data.get("revision")
    if type(revision) is not int or revision < 1 or str(revision) != args.revision:
        return deny("TIA_IDENTITY_MISMATCH", "revision 须为与当前工单一致的正整数")
    synthetic = data.get("synthetic")
    if type(synthetic) is not bool or ("true" if synthetic else "false") != args.synthetic:
        return deny("TIA_IDENTITY_MISMATCH", "synthetic 须为与当前工单一致的布尔值")

    result.update({"wo_id": data["wo_id"], "proposal_id": data["proposal_id"],
                   "identity": {"save_id": data["save_id"], "run_id": data["run_id"],
                                "synthetic": synthetic, "revision": revision}})
    if "plan_sha256" in data:
        if not isinstance(data["plan_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", data["plan_sha256"]):
            return deny("TIA_INPUT_INVALID", "plan_sha256 须为总规哈希的 64 位小写十六进制")
        result["plan_sha256"] = data["plan_sha256"]
    proposal_types = data.get("proposal_types")
    supported_types = {"other", "high_density_housing", "landmark", "hub", "commercial_intensification"}
    if (not isinstance(proposal_types, list) or not proposal_types
            or any(not isinstance(kind, str) or kind not in supported_types for kind in proposal_types)
            or len(proposal_types) != len(set(proposal_types))
            or "other" in proposal_types and len(proposal_types) != 1):
        return deny("TIA_PROPOSAL_TYPES_INVALID", "须明确且无冲突地列出工单方案类型")
    result["proposal_types"] = proposal_types
    if proposal_types == ["other"]:
        if {"affected_intersection_ids", "observations", "junction_review", "pass_through_confirmed",
                "housing"} & data.keys():
            return deny("TIA_PROPOSAL_TYPES_INVALID", "other 类型与 TIA 证据字段并存，须核对触发类别")
        return {**result, "admission": "NOT_APPLICABLE", "applicable": False}
    result["applicable"] = True

    scope = data.get("affected_intersection_ids")
    if (not isinstance(scope, list) or not scope or any(not _tia_text(item) for item in scope)
            or len(scope) != len(set(scope))):
        return deny("TIA_INTERSECTION_SCOPE_INVALID", "须明确列出受影响路口，且不得重复")
    observations = data.get("observations")
    if not isinstance(observations, list):
        return deny("TIA_OBSERVATIONS_INCOMPLETE", "缺少逐路口证据记录")
    observations_by_id: dict[str, dict] = {}
    observation_fields = {"intersection_id", "v_c", "confirmed", "source", "evidence_ref"}
    junction_fields = {"intersection_id", "source", "confirmed", "confirmed_by", "confirmed_at", "checks", "evidence_ref"}
    check_fields = {"no_jam_icon", "colors_match_sheet", "queue_clears"}
    vc_records: list[dict] = []
    junction_records: list[dict] = []
    for record in observations:
        by_junction = isinstance(record, dict) and record.get("source") == "game_traffic_view"
        if not isinstance(record, dict) or record.keys() - (junction_fields if by_junction else observation_fields):
            return deny("TIA_OBSERVATION_INVALID", "路口记录格式无效或含未定义字段")
        intersection_id = record.get("intersection_id")
        if not _tia_text(intersection_id) or intersection_id in observations_by_id:
            return deny("TIA_OBSERVATION_INVALID", "路口记录缺少标识或标识重复")
        if by_junction:
            checks = record.get("checks")
            if isinstance(checks, dict) and checks.keys() - check_fields:
                return deny("TIA_OBSERVATION_INVALID", f"路口 {intersection_id} 的 checks 含未定义项")
            observations_by_id[intersection_id] = record
            junction_records.append(record)
            continue
        if record.get("confirmed") is not True:
            return deny("TIA_VC_UNCONFIRMED", f"路口 {intersection_id} 须明确人工确认")
        if record.get("source") != "game_road_panel" or not _tia_text(record.get("evidence_ref")):
            return deny("TIA_VC_EVIDENCE_REQUIRED", f"路口 {intersection_id} 缺道路面板证据来源或引用")
        vc = record.get("v_c")
        if type(vc) not in (int, float) or _tia_float(vc) is None or vc < 0:
            return deny("TIA_VC_INVALID", f"路口 {intersection_id} 须提供非负有限的 v/c 比值")
        observations_by_id[intersection_id] = record
        vc_records.append(record)
    if observations_by_id.keys() != set(scope):
        return deny("TIA_OBSERVATIONS_INCOMPLETE", "实测路口与方案声明的影响范围不一致")
    worst = max(vc_records, key=lambda record: record["v_c"], default=None)
    result.update({"affected_intersection_ids": scope, "observations": observations,
                   "evidence_basis": ["v_c"] * bool(vc_records) + ["junction_flow"] * bool(junction_records),
                   "worst_intersection_id": worst and worst["intersection_id"], "v_c": worst and worst["v_c"]})
    junction_result = None
    if junction_records or "junction_review" in data:
        identity = {**result["identity"], "wo_id": data["wo_id"], "proposal_id": data["proposal_id"]}
        junction_result = _check_junction_records(data, junction_records, [r["intersection_id"] for r in vc_records],
                                                  identity)
        if junction_result["violations"]:
            result["violations"] = junction_result["violations"]
            return result
        lowest = min(junction_result["indexes"], key=junction_result["indexes"].__getitem__, default=None)
        result.update({"junction_review": data["junction_review"], "junction_site": junction_result["site"],
                       "basis": junction_result["basis"],
                       "worst_junction_index": None if lowest is None else r1(junction_result["indexes"][lowest]),
                       "evidence_note": junction_result["note"]})
        if junction_result["passed"]:
            result.update(pass_through_intersection_ids=junction_result["passed"],
                          pass_through_confirmed=data["pass_through_confirmed"])
        if worst is None:
            result["worst_intersection_id"] = lowest
    elif "pass_through_confirmed" in data:
        return deny("TIA_INPUT_INVALID", "没有附 junction_review 时不得附 pass_through_confirmed")

    housing_applicable = "high_density_housing" in proposal_types
    housing = data.get("housing")
    numeric_fields = ("blocks", "population", "population_increment")
    evaluator_input = {"v_c": worst["v_c"], "v_c_confirmed": True} if worst else {}
    if housing_applicable:
        if (not isinstance(housing, dict) or housing.keys() - {*numeric_fields, "population_evidence_ref"}
                or not _tia_text(housing.get("population_evidence_ref"))
                or any(type(housing.get(field)) is not int for field in numeric_fields)):
            return deny("TIA_HOUSING_INVALID", "高密住宅须提供完整街坊数、人口和同批城市人口证据引用")
        evaluator_input.update({field: housing[field] for field in numeric_fields})
        result["housing"] = housing
        if not args.snapshot:
            return deny("TIA_POPULATION_UNVERIFIED", "高密住宅须用 --snapshot 附同次快照，核对现有人口")
        overview = snapshot.get("city_overview") if isinstance(snapshot, dict) else None
        population = overview.get("population") if isinstance(overview, dict) else None
        taken = identity_of(snapshot)
        if any(taken[key] != (str(value) if key == "revision" else value) for key, value in result["identity"].items()):
            return deny("TIA_IDENTITY_MISMATCH", "--snapshot 不是当前工单同轮次的快照")
        if type(population) not in (int, float) or population != housing["population"]:
            return deny("TIA_POPULATION_MISMATCH",
                        f"housing.population 填 {housing['population']}，同次快照为 {population}，须一致")
    elif "housing" in data:
        return deny("TIA_HOUSING_INVALID", "方案包含住宅证据时须核对是否触发高密住宅判定")

    decision = evaluate_tia_admission(evaluator_input, housing_applicable=housing_applicable,
                                      vc_applicable=worst is not None)
    result.update({field: decision[field] for field in ("admission", "max_v_c", "violations", "warnings")})
    if junction_result is None:
        result["warnings"] = [*result["warnings"], {
            "code": "TIA_SCOPE_UNVERIFIED", "message": "只有 v/c 记录，没有附路口取样；路口有没有列全、现在堵不堵由审批人核对"}]
    else:
        result["warnings"] = [*junction_result["warnings"], *result["warnings"]]
        if result["admission"] == "ALLOW" and junction_records:
            result["post_build_recheck"] = {
                "required": True, "intersection_ids": [record["intersection_id"] for record in junction_records],
                "min_frames_after_occupancy": junction_result["recheck_frames"], "action": "复测不过则暂停下一批"}
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="六大系统非交通体检：电力/供应链/教育代际/噪声污染/生命线（双轨 finite|unlimited，精简 JSON）")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON（默认 stdout）")
    ap.add_argument("--mode", choices=["finite", "unlimited"], default=None, help="经济模式（缺省按 --save-id 读 --profile）")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE), help="画像文件（默认 logs/save-profile.json）")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示；live 画像按 save_id 匹配）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（画像/审计身份主键）")
    ap.add_argument("--run-id", default=None, help="本轮运行 ID（缺省自动生成）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；必填）")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与输入快照核对并原样输出）")
    ap.add_argument("--allow-legacy", action="store_true",
                    help="仅诊断：缺省身份场景显式放行旧画像/旧快照，输出 diagnostic_only=true")
    ap.add_argument("--city-log", default=str(DEFAULT_CITY_LOG), help="施工台账路径（默认 logs/city-log.md）")
    ap.add_argument("--reserve", type=float, default=100000.0, help="有限模式现金储备红线（默认 100000）")
    ap.add_argument("--winter-uplift", type=float, default=1.25, help="无冬季峰值数据时峰值放大系数（默认 1.25）")
    ap.add_argument("--max-issues", type=int, default=60, help="最多输出问题条数（默认 60）")
    ap.add_argument("--tia-only", action="store_true", help="独立施工前 TIA 判定，输入方案证据而非城市快照")
    ap.add_argument("--wo-id", help="当前工单 ID（--tia-only 必填）")
    ap.add_argument("--proposal-id", help="当前方案 ID（--tia-only 必填）")
    ap.add_argument("--snapshot", help="--tia-only 时核对现有人口用的同次快照 JSON；高密住宅须给")
    args = ap.parse_args(argv)
    if args.tia_only:
        try:
            proposal = load_json(args.input)
            snapshot = load_json(args.snapshot) if args.snapshot else None
        except (ValueError, OSError) as exc:
            result = {"admission": "DENY", "applicable": None, "violations": [
                {"code": "TIA_INPUT_INVALID", "message": str(exc)}]}
        else:
            result = _evaluate_tia_proposal(proposal, args, snapshot)
        dump_json(result, args.out)
        return 2 if result["admission"] == "DENY" else 0

    raw = load_json(args.input)
    ident_info = _resolve_cli_identity(raw, args, auto_prefix="audit")
    identity = ident_info["identity"]
    city_name = identity["city"]
    save_id = identity["save_id"]
    run_id = identity["run_id"]
    synthetic = identity["synthetic"]
    revision = identity["revision"]
    missing_only = bool(ident_info["missing"]) and not ident_info["conflicts"]
    legacy_bypass = bool(missing_only and args.allow_legacy)
    if ident_info["status"] != "OK" and not legacy_bypass:
        err = _identity_error_payload(identity, ident_info["errors"], ident_info["details"],
                                      ident_info["status"], diagnostic_only=bool(args.allow_legacy))
        err["mode"] = args.mode
        dump_json(err, args.out)
        return 2
    data = source_contract.normalize_snapshot(raw)
    try:
        mode, source, _k, _e = resolve_mode(args.mode, args.profile, city=city_name, save_id=save_id,
                                           synthetic=synthetic, allow_legacy=args.allow_legacy)
    except ModeUnknown as exc:
        err = {"ok": False, "status": "NEEDS_MODE_CONFIRMATION", "error": str(exc),
               "needs_user_confirmation": True, "health_ok": False, "city_health_ok": False,
               "manual_review_required": False, "geometry_unverified": False,
               "hint": "先运行 detect_game_mode.py --save-id ... 确认并落盘，或传 --mode finite|unlimited"}
        if args.allow_legacy:
            err["legacy_diagnostic"] = True
            err["diagnostic_only"] = True
        out = _with_identity_complete(err, identity)
        if args.allow_legacy:
            out["legacy_diagnostic"] = True
            out["diagnostic_only"] = True
        dump_json(out, args.out)
        return 2
    res = audit(data, mode=mode, mode_source=source, reserve=args.reserve, winter_uplift=args.winter_uplift,
                city_log=args.city_log, max_issues=args.max_issues,
                save_id=save_id, run_id=run_id, synthetic=synthetic, revision=revision)
    if args.allow_legacy:
        res["legacy_diagnostic"] = True
        res["diagnostic_only"] = True
        res["identity"] = identity
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
