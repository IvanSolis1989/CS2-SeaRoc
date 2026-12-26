#!/usr/bin/env python3
"""city_growth_check.py — 双轨（finite 有限资金 / unlimited 无限金钱）市政待办优先级（精简 JSON）。

必须提供 --mode finite|unlimited，或由 --profile（默认 logs/save-profile.json）读取已确认画像；无法确定时退出码 2 并提示人工确认。

输入（文件或 stdin，CS2MCP 诊断快照，字段可缺省）：
{
  "city": {"name":"...", "money":250000, "population":12000, "income":38000, "expenses":30000},
  "finance": {"income":38000, "expenses":30000, "maintenance":9000, "loan_payment":1000, "weeks_to_bankruptcy":null},
  "demand": {"residential":[60,45,20], "commercial":55, "industrial":40, "office":70},
  "utilities": {
    "electricity":{"capacity_mw":120,"consumption_mw":70,"production_mw":100},
    "water":{"capacity":80000,"consumption":50000},
    "sewage":{"capacity":70000,"consumption":45000},
    "garbage":{"capacity":120,"consumption":60}
  },
  "services": {"happiness_factors":{"Mail":-1.2,"Healthcare":0.5,"Education":0.2,"Entertainment":-0.2,"Crime":-0.4}},
  "micro": {"high_rent_complaints":0,"rent_burden_pct":32,"import_dependence_pct":25,"unemployment_pct":6,"education_mismatch":false},
  "infrastructure": {"ring_expressway":false,"underground_arterial":false,"high_voltage_ring":false,"substations":1,"rail_skeleton":false,"pr_parking":false}
}
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (CELL_M, DEFAULT_PROFILE, ModeUnknown, clean_id, dump_json, load_json, num, parse_bool, r1,  # noqa: E402
                     raw_identity_values, resolve_mode, with_identity)
from finance_period import cash_runway_weeks, expense_ratio  # noqa: E402
import city_facts  # noqa: E402
import source_contract as sc  # noqa: E402

# 连续施工每批默认的总量和住宅（ha），以及批准文件里 batch_ha 能写到的上限；build_campaign 用的是同一份。
BATCH_HA, HOUSING_HA, BATCH_HA_MAX = 15.0, 6.0, 100.0
# “地放得太少”的门槛，都是初值，待市长确认：需求沿用 city_facts.DEMAND_STEP；一类分区空格不超过一成算长满；
# 没划的格子还占三成以上算地还多。
LAND_EMPTY_MAX, LAND_UNZONED_MIN = 0.10, 0.30
HA_PER_CELL = CELL_M ** 2 / 1e4
LAND_CLASSES = (("low", "低密住宅", "residential.buildingDemand.lowDensity"),
                ("medium", "中密住宅", "residential.buildingDemand.mediumDensity"),
                ("high", "高密住宅", "residential.buildingDemand.highDensity"),
                ("commercial", "商业", "commercial.buildingDemand"),
                ("industrial", "工业", "industrial.buildingDemand"),
                ("office", "办公", "office.buildingDemand"))
HOMES = ("low", "medium", "high")

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _item_is_t1(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    for key in ("t1", "t1_redline", "t1_redline_override", "is_t1"):
        if item.get(key) is True:
            return True
    sev = str(item.get("severity") or "").strip().lower()
    if sev in ("t1", "t1_redline", "t1_redline_override"):
        return True
    code = str(item.get("code") or "").upper()
    if "T1" in code.replace("-", "_").split("_"):
        return True
    return False


def _health_ok_from_priorities(items: list[dict]) -> bool:
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("severity") or "").strip().lower() == "critical" or _item_is_t1(item):
            return False
    return True


def _auto_run_id(prefix: str = "growth") -> str:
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


def _pick(d: Any, *paths: str, default: Any = None) -> Any:
    for p in paths:
        cur = d
        ok = True
        for part in p.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                ok = False
                break
        if ok and cur is not None:
            return cur
    return default


def _rci(demand: dict) -> dict[str, float]:
    out = {}
    for k in ("residential", "commercial", "industrial", "office"):
        v = demand.get(k)
        if isinstance(v, (list, tuple)):
            vals = [num(x) for x in v if x is not None]
            out[k] = r1(max(vals)) if vals else 0.0
        elif v is not None:
            out[k] = r1(num(v))
    return out


def _zone_class(name: str, row: dict[str, Any]) -> str | None:
    """区划名归到哪一类需求。密度先看桥给的 landUse，没有再看名字；住宅认不出密度的记 residential。"""
    text = name.lower()
    if "residential" in text:
        given = str(row.get("density") or "").lower()
        if given in HOMES:
            return given
        return next((kind for kind, word in (("high", "lowrent"), ("low", " low"), ("medium", "medium"), ("high", "high"))
                     if word in text), "residential")
    return next((kind for kind in ("commercial", "office", "industrial") if kind in text), None)


def zoning_land(snapshot: Any) -> dict[str, Any]:
    """放出去的地够不够长：可划、已划、长满、各类需求和空格。只作提醒，不参与放行判断。

    地不够时带 message（现象）和 advice（怎么放）。读不到的列在 missing，不当成 0。
    zonable 是路边所有看得见的格子，设施脚下、绿地和留白也在里面，没划的不等于都能建。
    """
    number = sc._finite_num
    zoning, demand = (snapshot.get(key) if isinstance(snapshot, dict) else None for key in ("zoning", "demand"))
    zoning, demand = (block if isinstance(block, dict) else {} for block in (zoning, demand))
    zonable, by_zone = zoning.get("zonableCells"), zoning.get("byZone")
    wants = {kind: _pick(demand, path) for kind, _, path in LAND_CLASSES}
    missing = [name for name, ok in (
        ("可划格数", number(zonable) and zonable > 0),
        ("各类分区格数", isinstance(by_zone, dict) and all(
            isinstance(row, dict) and number(row.get("cells")) and number(row.get("occupied")) for row in by_zone.values())
         and (bool(by_zone) or zoning.get("zonedCells") == 0)),
        *((f"{label}需求", number(wants[kind])) for kind, label, _ in LAND_CLASSES)) if not ok]
    if missing:
        return {"status": sc.UNOBSERVABLE, "missing": missing}
    known = {row.get("zone"): row for row in (city_facts.sections(snapshot).get("landUse") or {}).get("zones") or []
             if isinstance(row, dict)}
    cells: dict[str | None, list[float]] = {}
    for name, row in by_zone.items():
        found = cells.setdefault(_zone_class(name, known.get(name) or {}), [0, 0])
        found[0] += row["cells"]
        found[1] += row["cells"] - row["occupied"]
    zoned, empty = (sum(pair[i] for pair in cells.values()) for i in (0, 1))
    spare = (zonable - zoned) * HA_PER_CELL
    out: dict[str, Any] = {
        "status": "OBSERVED", "zonable_cells": zonable, "zoned_cells": zoned, "zoned_pct": r1(zoned / zonable * 100),
        "filled_pct": r1((zoned - empty) / zoned * 100) if zoned else None,
        "unzoned_ha": r1(spare), "zoned_empty_ha": r1(empty * HA_PER_CELL),
        "classes": [{"kind": kind, "label": label, "demand": wants[kind], "zoned_cells": cells.get(kind, [0, 0])[0],
                     "empty_cells": cells.get(kind, [0, 0])[1]} for kind, label, _ in LAND_CLASSES]}
    if sc.has_no_residents(snapshot) or not zoned:
        return out

    def full(kinds: tuple[str, ...]) -> bool:
        total, free = (sum(cells.get(kind, [0, 0])[i] for kind in kinds) for i in (0, 1))
        return free <= total * LAND_EMPTY_MAX

    short = [row for row in out["classes"] if row["demand"] >= city_facts.DEMAND_STEP and full((row["kind"],))
             # 住宅各档互相顶替：刚放过一批、合起来还有空格时，不因为某一档没划过就催。
             and (row["kind"] not in HOMES or full((*HOMES, "residential")))]
    if not short or spare < max(BATCH_HA, zonable * HA_PER_CELL * LAND_UNZONED_MIN):
        return out
    out["short"] = [row["kind"] for row in short]
    out["message"] = (
        f"地放得太少：可划格只划了 {out['zoned_pct']:g}%，已划的长满 {out['filled_pct']:g}%，没划的还有 {out['unzoned_ha']:,.0f} ha"
        f"（含设施脚下、绿地和留白，不是都能建）。缺地的有 "
        + "、".join(f"{row['label']}（需求 {row['demand']:g}，空格 {row['empty_cells']}/{row['zoned_cells']}）" for row in short))
    out["advice"] = (
        "只放缺地的这几类，按批准的每批上限放满，长满就放下一批"
        + ("；高密住宅另走 TIA" if "high" in out["short"] else "")
        + "。车流停手线、学位和失业率照旧管着。加大放量要市长点头，写进批准文件的 zoning_release；"
        + f"已经放到上限（每批 {BATCH_HA_MAX:g} ha）还是长满的，是方案里编的分区不够，先补编")
    return out


def check(data: dict, *, mode: str, mode_source: str = "cli", reserve: float = 100000.0,
          save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None) -> dict:
    # 注意：run_audit 已锁定身份并直接传 mode，本函数内部绝不重读画像/重解析模式。
    land = zoning_land(data)  # 归一化会把住宅三档需求并成一个数，要在它前面算
    data = sc.normalize_snapshot(data)
    source_aligned = bool(data.get("_source_aligned"))
    prios: list[dict] = []
    blocked: list[str] = []
    allowed: list[str] = []

    def add(priority: str, code: str, severity: str, message: str, action: str) -> None:
        prios.append({"priority": priority, "code": code, "severity": severity, "message": message, "action": action})

    city = _pick(data, "city", default={}) or {}
    city_name = city.get("name", data.get("city_name", "未命名城市"))
    money = num(_pick(city, "money", "funds", "cash", default=_pick(data, "money", default=0.0)))
    pop = num(_pick(city, "population", default=_pick(data, "population", default=0.0)))
    income = num(_pick(data, "finance.income", "budget.income", "city.income", default=0.0))
    expenses = num(_pick(data, "finance.expenses", "budget.expenses", "city.expenses", default=0.0))
    maint_raw = _pick(data, "finance.maintenance", "budget.maintenance", default=None)
    maint_known = isinstance(maint_raw, (int, float)) and not isinstance(maint_raw, bool)
    maintenance = float(maint_raw) if maint_known else 0.0
    loan_payment = num(_pick(data, "finance.loan_payment", "budget.loan_payment", default=0.0))
    weeks_to_bankrupt = _pick(data, "finance.weeks_to_bankruptcy", "budget.weeks_to_bankruptcy", default=None)
    balance = income - expenses
    reported_balance = _pick(data, "finance.balance", "budget.balance")
    if reported_balance is not None:
        if source_aligned:
            balance = num(reported_balance)
        elif not income and not expenses:
            balance = num(reported_balance)
            income = max(income, abs(balance) if balance > 0 else 0.0)
    # Source budget rates are monthly. Preserve the legacy weekly fallback convention.
    weekly_balance = balance / sc.WEEKS_PER_MONTH if source_aligned else balance
    opex_ratio = expense_ratio(expenses, income)
    maint_ratio = expense_ratio(maintenance, income) if maint_known else None
    runway = cash_runway_weeks(
        money, balance, source_aligned=source_aligned,
        reported_weeks=num(weeks_to_bankrupt) if weeks_to_bankrupt is not None else None,
    )

    demand = _pick(data, "demand", "rci", "demand_raw", default={}) or {}
    rci = _rci(demand)

    # Utilities: expand at 80% load; critical at 95%; capacity 0 -> critical
    util = _pick(data, "utilities", default={}) or {}
    util_checks = {
        "electricity": ("electricity", "power", "electricity_mw", "mw", "80"),
        "water": ("water", "water_capacity", "water_units", "", "80"),
        "sewage": ("sewage", "sewage_capacity", "sewage_units", "", "80"),
        "garbage": ("garbage", "garbage_capacity", "garbage_units", "", "80"),
    }
    util_status: dict[str, dict] = {}
    utility_limits_zoning = False
    for name, (uk, cap_k, use_k, _suffix, _pct) in util_checks.items():
        u = util.get(uk)
        if not isinstance(u, dict):
            continue
        cap_raw = _pick(u, "capacity_mw", "capacity", "production_mw", "production")
        cap = num(cap_raw)
        use_raw = _pick(u, "consumption_mw", "consumption", "demand", "load")
        use = num(use_raw)
        load = (use / cap) if cap > 0 else (1.0 if use > 0 else 0.0)
        util_status[name] = {"capacity": r1(cap), "consumption": r1(use), "load_pct": r1(load * 100)}
        source_electricity = source_aligned and name == "electricity"
        fulfilled = u.get("fulfilled_consumption") if source_electricity else None
        # The game totals wanted and fulfilled consumption in the same simulation statistics.
        # Trade is a separate flow and does not get added to the already fulfilled total.
        short_supply = (type(use_raw) in (int, float) and type(fulfilled) in (int, float)
                        and 0 <= fulfilled < use_raw < float("inf"))
        local_limit = cap <= 0 or load >= 0.95
        if short_supply:
            utility_limits_zoning = True
            add("P0", "UTILITY_ELECTRICITY_CRITICAL", "critical",
                f"电力欠供（实供 {fulfilled:g} / 需求 {use_raw:g} MW）",
                "核对断电片区线路、变电站及外部连接。恢复供电前不要新增住宅/工业分区")
        elif local_limit:
            utility_limits_zoning = True
            if u.get("served_by_outside"):
                util_status[name]["load_pct"] = None
                add("P1", f"UTILITY_{name.upper()}_IMPORT_RELIANCE", "high",
                    f"{name} 当前全部接得上，但要靠外部连接（本地能力 {r1(cap)} / 用量 {r1(use)}）",
                    f"新增负荷前核对外部管道余量，或补本地 {name} 设施")
                continue
            imported, exported = u.get("import"), u.get("export")
            if (source_electricity
                    and all(type(v) in (int, float) for v in (cap_raw, use_raw, fulfilled, imported, exported))
                    and 0 <= cap_raw < float("inf")
                    and 0 < use_raw == fulfilled < float("inf")
                    and 0 <= exported < imported < float("inf")):
                util_status[name]["load_pct"] = None
                add("P1", "UTILITY_ELECTRICITY_IMPORT_RELIANCE", "high",
                    f"电力当前足额供应（实供 {fulfilled:g} / 需求 {use_raw:g}，净购电 {imported - exported:g} MW）",
                    "新增负荷前核对外联线路容量、备用供电与冬季峰值")
                continue
            supply_basis = "当期生产" if source_electricity else "容量"
            add("P0", f"UTILITY_{name.upper()}_CRITICAL", "critical",
                f"{name} 负载 {r1(load*100)}%（{supply_basis} {r1(cap)} / 用量 {r1(use)}）",
                f"立即扩容 {name} 或检修；在解决前不要新增住宅/工业分区")
        elif load >= 0.85:
            add("P1", f"UTILITY_{name.upper()}_HIGH", "high",
                f"{name} 负载 {r1(load*100)}%（≥85%）", f"在达到 80% 扩容红线后提前扩建 {name} 设施")
        elif load >= 0.80:
            add("P2", f"UTILITY_{name.upper()}_EXPAND_SOON", "medium",
                f"{name} 负载 {r1(load*100)}%（≥80% 扩容线）", f"规划下一处 {name} 扩容，避免满负荷")

    # 有限资金缺现金时不催放地；缺水缺电的红灯照旧排在前面。
    if land.get("message") and (mode != "finite" or cash_ok(money, reserve, runway, balance)):
        add("P2", "ZONING_LAND_SHORT", "medium", land["message"],
            ("先按上面水电排污那几条处理，再" if utility_limits_zoning else "") + land["advice"])

    # Service/happiness deficits (cheap, deterministic)
    hf = _pick(data, "services.happiness_factors", "happinessFactors", "wellbeing", default={}) or {}
    if isinstance(hf, dict):
        weights = {"Mail": "post", "Healthcare": "clinic", "Education": "school", "Entertainment": "park",
                   "Leisure": "park", "Crime": "police", "FireSafety": "fire", "Fire": "fire", "Garbage": "garbage"}
        for factor, val in hf.items():
            v = num(val, 0.0)
            if factor in weights and v < -0.3:
                act = weights[factor]
                if source_aligned:
                    # 桥读数是幸福度点数，-0.3 是按兼容输入定的（08 册），套在这个量级上没有依据。
                    add("P2", f"SERVICE_DEFICIT_{factor.upper()}", "medium",
                        f"幸福度因子 {factor}={v}（桥读数，单位是幸福度点数；项目没有这个量级的补建阈值，只作提示）",
                        "在幸福度面板和服务视图核对分布后再决定是否补建")
                else:
                    add("P1", f"SERVICE_DEFICIT_{factor.upper()}", "high",
                        f"幸福度因子 {factor}={v}（< -0.3）", f"优先在最大住宅集群附近补建低成本 {act} 设施")

    # Micro economy signals (used in both modes; emphasized in unlimited)
    micro = _pick(data, "micro", "micro_economy", "economy_micro", default={}) or {}
    rent_burden = num(_pick(micro, "rent_burden_pct", "high_rent_pct", default=0.0))
    high_rent_complaints = num(_pick(micro, "high_rent_complaints", "high_rent_buildings", default=0))
    import_dep = num(_pick(micro, "import_dependence_pct", "import_share_pct", default=0.0))
    unemployment = num(_pick(micro, "unemployment_pct", "unemployment_rate", default=0.0))
    mismatch = bool(_pick(micro, "education_mismatch", "skill_mismatch", default=False))
    high_rent_risk = rent_burden >= 35.0 or high_rent_complaints >= 5
    import_risk = import_dep >= 50.0

    infrastructure = _pick(data, "infrastructure", default={}) or {}
    def _flag(key: str) -> bool | None:
        v = infrastructure.get(key)
        return None if v is None else bool(v)
    hv_ring_raw = infrastructure.get("high_voltage_ring")
    subs_raw = infrastructure.get("substations")
    skeleton = {
        "ring_expressway": _flag("ring_expressway"),
        "underground_or_elevated_arterial": None if (infrastructure.get("underground_arterial") is None and infrastructure.get("elevated_arterial") is None)
        else bool(infrastructure.get("underground_arterial", infrastructure.get("elevated_arterial", False))),
        "high_voltage_ring": None if hv_ring_raw is None else bool(hv_ring_raw),
        "substations": None if subs_raw is None else int(num(subs_raw)),
        "rail_skeleton": _flag("rail_skeleton"),
        "pr_parking": _flag("pr_parking"),
    }
    # source-aligned 快照没有轨交骨架字段：线路存在性≠骨架完成，一律按 unknown 消费
    rail_lines_present = None
    if source_aligned:
        lines_raw = data.get("lines") or data.get("transit_lines") or []
        if isinstance(lines_raw, list):
            rail_lines_present = any(
                any(k in str(ln.get("type", "")).lower() for k in ("metro", "subway", "train", "rail", "地铁", "轻轨"))
                for ln in lines_raw if isinstance(ln, dict)
            )
        skeleton["rail_skeleton"] = None
    infra_unknown = [k for k, v in skeleton.items() if v is None]

    if mode == "finite":
        # ---- balance sheet & OPEX red lines ----
        if money < 0:
            add("P0", "CASH_NEGATIVE", "critical", f"国库为负（{money:,.0f}）", "立即停止所有非必要 CAPEX；检查贷款、税率与服务预算")
            blocked.extend(["new_high_density_district", "build_metro", "build_landmark", "build_university_hospital_big"])
        elif money < reserve:
            add("P0", "CASH_RESERVE_LOW", "high", f"现金 {money:,.0f} < 储备红线 {reserve:,.0f}", "暂停新增高维护费项目，优先低成本维护与扩容")
            blocked.extend(["build_metro", "build_landmark", "build_university_hospital_big"])
        if runway is not None:
            if runway < 4:
                add("P0", "BANKRUPTCY_RISK", "critical",
                    f"预计不到 4 周耗尽现金（周数显示 {r1(runway)}，周平衡 {weekly_balance:,.0f}）",
                    "立即冻结非关键支出、提高税率/削减高 OPEX 服务；禁止新的高维护费建设")
                blocked.extend(["new_high_density_district", "build_metro", "build_landmark", "build_university_hospital_big", "build_toll_free_transit"])
            elif runway < 8:
                add("P1", "CASH_RUNWAY_LOW", "high", f"现金预计仅够 4 至不足 8 周（周数显示 {r1(runway)}）",
                    "延期高维护费项目，只做低成本分期发育")
                blocked.extend(["build_metro", "build_landmark"])
        if sc.has_no_residents(data):
            pass  # 没有居民就没有税收，支出比例没有意义；能撑多久看上面的现金周数
        elif expenses > 0 and expenses > income:
            if opex_ratio is None:
                message = f"收入 {income:,.0f}，支出 {expenses:,.0f}，收入无正值，无法计算支出/收入比"
            else:
                message = f"支出/收入超过 100%（约 {r1(opex_ratio*100)}%）"
            add("P0", "OPEX_EXCEEDS_INCOME", "critical", message, "削减服务预算或提高税基；冻结所有扩张性支出")
        elif opex_ratio is not None:
            if opex_ratio > 0.85:
                add("P1", "OPEX_RATIO_HIGH", "high", f"支出/收入超过 85%（约 {r1(opex_ratio*100)}%）",
                    "停止新增高维护费设施，优先提高就业/税基")
            elif opex_ratio > 0.70:
                add("P2", "OPEX_RATIO_WATCH", "medium", f"支出/收入 = {r1(opex_ratio*100)}%", "监控月度现金流，保持 ≥15% 盈余")
        if maint_ratio is not None and income > 0:
            if maint_ratio > 0.5:
                add("P1", "MAINTENANCE_RATIO_CRITICAL", "high", f"维护费/收入 = {r1(maint_ratio*100)}%（>50%）", "关停/精简低效高维护设施，避免 OPEX 反噬")
            elif maint_ratio > 0.35:
                add("P2", "MAINTENANCE_RATIO_HIGH", "medium", f"维护费/收入 = {r1(maint_ratio*100)}%（>35%）", "新增项目必须先算 OPEX；优先低成本分期建设")
        # cheap phased growth suggestions
        if not utility_limits_zoning and cash_ok(money, reserve, runway, balance):
            if rci.get("residential", 0) >= 60:
                add("P2", "ZONE_RESIDENTIAL_STEP", "medium", f"住宅需求 {rci['residential']}", "在已通水电道路的 6×6 网格内小批量划住宅（单次 ≤2 个街坊）")
                allowed.append("zone_residential_small")
            if rci.get("commercial", 0) >= 60:
                add("P2", "ZONE_COMMERCIAL_STEP", "medium", f"商业需求 {rci['commercial']}", "沿次干路/公交站旁小批量划商业，避免主要交叉口")
                allowed.append("zone_commercial_small")
            if rci.get("industrial", 0) >= 60:
                add("P2", "ZONE_INDUSTRIAL_STEP", "medium", f"工业需求 {rci['industrial']}", "在已规划下风向工业组团内分期划工业，先通货运道路")
                allowed.append("zone_industrial_small")
            if rci.get("office", 0) >= 60:
                add("P2", "ZONE_OFFICE_STEP", "medium", f"办公需求 {rci['office']}", "结合受教育人口与公交可达性小批量划办公")
                allowed.append("zone_office_small")
        if not util_status:
            allowed.append("zone_by_demand_low_cost")
    else:  # unlimited
        # skeleton first
        sk = []
        if skeleton["ring_expressway"] is False:
            add("P1", "SKELETON_RING_EXPRESSWAY", "high", "外环/绕城高速骨架未完成", "先完成外环高速与对外出入口，避免过境车流穿城")
            sk.append("ring_expressway")
        if skeleton["underground_or_elevated_arterial"] is False:
            add("P2", "SKELETON_GRADE_SEPARATED_ARTERIAL", "medium", "地下/高架主干或立体主干走廊未完成", "规划 1 条全立交主干/地下或高架主干连接核心区与高速")
            sk.append("underground_or_elevated_arterial")
        if skeleton["high_voltage_ring"] is not None and skeleton["substations"] is not None and (not skeleton["high_voltage_ring"] or skeleton["substations"] < 2):
            add("P1", "SKELETON_SUBSTATION_RING", "high", f"高压环网/多变电站未就绪（substations={skeleton['substations']}）",
                "布设高压环网 + ≥2 处变电站分片降压，防止 40 MW 低压瓶颈")
            sk.append("high_voltage_ring+substations")
        if skeleton["rail_skeleton"] is False:
            add("P1", "SKELETON_RAIL_TRANSIT", "high", "轨交骨架未完成", "先建地铁/轻轨/铁路骨架并同步预埋枢纽、P+R 与公交接驳")
            sk.append("rail_skeleton")
        if skeleton["pr_parking"] is False:
            add("P2", "SKELETON_PR_PARKING", "medium", "P+R 换乘停车未预埋", "在郊区轨交/火车枢纽旁预留停车场用地（P+R）")
            sk.append("pr_parking")
        # micro economy health warnings retained
        if high_rent_risk:
            add("P1", "MICRO_HIGH_RENT_RISK", "high",
                f"高租金压力（rent_burden={rent_burden}% / 投诉={high_rent_complaints}）",
                "控地价防高租金逼走市民与蓝领：增加住房供给/小地块、提高土地用途混合、用税收与补贴精准调控，而非放任地价")
        if unemployment >= 10.0 or mismatch:
            add("P1", "MICRO_UNEMPLOYMENT_SKILL_MISMATCH", "high",
                f"失业 {unemployment}% / 技能错配={mismatch}", "按教育结构匹配商业/办公/工业分区；补中学/大学或调整产业")
        add("P2", "MICRO_FARE_FREE_TRANSIT_SUGGESTION", "medium", "无限模式引导建议",
            "对公交实行低票价/零票价并提高频次，降低小汽车出行；同步监测站台/车辆满载率避免爆满")
        add("P2", "MICRO_TARGETED_TAX_SUBSIDY_SUGGESTION", "medium", "按财政面板可调类目评估税率",
            "先核对相关类目的税基和财政影响。负税列为市政支出，调整后复测财政与供应变化")
    if high_rent_risk and mode == "finite":
        add("P1", "MICRO_HIGH_RENT_RISK", "high", f"高租金压力（rent_burden={rent_burden}%）", "增加中小户型/小地块供给，避免过早大面积推高密度豪宅")
    if import_risk:
        if source_aligned:
            message = f"可交易资源最高生产缺口率约 {import_dep}%（以供需缺口除以消耗量推算）"
            action = "先在生产面板核对缺口资源、仓储与贸易，再评估本地供应、替代原料和货运条件"
        else:
            message = f"人工提供的进口依赖度 {import_dep}%"
            action = "复核进口依赖的统计范围与成本，再评估本地加工链及货运条件"
        priority, severity = ("P2", "medium") if mode == "finite" else ("P1", "high")
        add(priority, "MICRO_IMPORT_DEPENDENCE", severity, message, action)

    def _order(p: dict) -> tuple:
        code = p["code"]
        group = 0 if code.startswith(("SKELETON", "UTILITY")) else 1
        return (SEV.get(p["severity"], 9), p["priority"], group, code)

    prios.sort(key=_order)
    counts: dict[str, int] = {}
    for p in prios:
        counts[p["severity"]] = counts.get(p["severity"], 0) + 1
    health_ok = _health_ok_from_priorities(prios)
    result = {
        "ok": True,
        "health_ok": health_ok,
        "city_health_ok": health_ok,
        "manual_review_required": False,
        "geometry_unverified": False,
        "mode": mode, "mode_source": mode_source, "city": city_name,
        "summary": {
            "population": r1(pop), "money": None if mode == "unlimited" else r1(money),
            "weekly_balance": r1(weekly_balance), "opex_ratio_pct": None if opex_ratio is None else r1(opex_ratio * 100),
            "maintenance_ratio_pct": None if maint_ratio is None else r1(maint_ratio * 100),
            "weeks_to_bankruptcy": None if runway is None else r1(runway),
            "rci": rci, "zoning_land": land, "utilities": util_status, "infrastructure_skeleton": skeleton,
            "infrastructure_unknown": infra_unknown,
            "rail_lines_present": rail_lines_present,
            "rail_skeleton_status": sc.UNOBSERVABLE if skeleton["rail_skeleton"] is None else "OBSERVED",
            "maintenance_known": maint_known,
            # 读不到输入的微观信号：上面没有告警不代表没问题。
            "micro_unobserved": [name for name, seen in (
                ("service_deficit", bool(hf)),
                ("high_rent", any(k in micro for k in ("rent_burden_pct", "high_rent_pct",
                                                       "high_rent_complaints", "high_rent_buildings"))),
                ("education_mismatch", any(k in micro for k in ("education_mismatch", "skill_mismatch"))),
            ) if not seen],
            "priorities_total": len(prios), "by_severity": counts,
            "health_ok": health_ok, "city_health_ok": health_ok,
            "manual_review_required": False, "geometry_unverified": False,
        },
        "priorities": prios,
        "blocked_actions": sorted(set(blocked)) if mode == "finite" else [],
        "allowed_actions": sorted(set(allowed)),
        "observability": sc.observability_for_script("city_growth_check"),
        "policy": ("finite: 严控 CAPEX/OPEX、正现金流保护、低成本分期；禁止税基不足时上高维护费轨交/地标"
                   if mode == "finite" else
                   "unlimited: 解除国库破产拦截、骨架先行；保留并强化租金/供应链/就业/公交票价微观健康告警"),
    }
    return _attach_identity(result, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def cash_ok(money: float, reserve: float, runway: float | None, balance: float) -> bool:
    if money < reserve:
        return False
    if runway is not None and runway < 8:
        return False
    if balance < 0 and money < reserve * 2:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="双轨城市增长/市政待办体检：--mode finite|unlimited 或按 save_id 读取 logs/save-profile.json")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON 路径；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    ap.add_argument("--mode", choices=["finite", "unlimited"], default=None, help="显式指定经济模式（缺省按 --save-id 读画像）")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE), help="画像文件（默认 logs/save-profile.json）")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示；live 画像按 save_id 匹配）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（画像/审计身份主键）")
    ap.add_argument("--run-id", default=None, help="本轮运行 ID（缺省自动生成）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；必填）")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与输入快照核对并原样输出）")
    ap.add_argument("--allow-legacy", action="store_true",
                    help="仅诊断：缺省身份场景显式放行旧画像/旧快照，输出 diagnostic_only=true")
    ap.add_argument("--reserve", type=float, default=100000.0, help="有限模式现金储备红线（默认 100000）")
    args = ap.parse_args(argv)
    raw = load_json(args.input)
    ident_info = _resolve_cli_identity(raw, args, auto_prefix="growth")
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
    data = sc.normalize_snapshot(raw)
    try:
        mode, source, _key, _entry = resolve_mode(args.mode, args.profile, city=city_name, save_id=save_id,
                                                 synthetic=synthetic, allow_legacy=args.allow_legacy)
    except ModeUnknown as exc:
        err = {"ok": False, "status": "NEEDS_MODE_CONFIRMATION", "error": str(exc),
               "needs_user_confirmation": True, "health_ok": False, "city_health_ok": False,
               "manual_review_required": False, "geometry_unverified": False,
               "hint": "先运行 detect_game_mode.py --save-id ... 确认并落盘，或传 --mode finite|unlimited"}
        out = _with_identity_complete(err, identity)
        if args.allow_legacy:
            out["legacy_diagnostic"] = True
            out["diagnostic_only"] = True
        dump_json(out, args.out)
        return 2
    res = check(data, mode=mode, mode_source=source, reserve=args.reserve,
                save_id=save_id, run_id=run_id, synthetic=synthetic, revision=revision)
    if args.allow_legacy:
        res["legacy_diagnostic"] = True
        res["diagnostic_only"] = True
        res["identity"] = identity
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
