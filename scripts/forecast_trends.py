#!/usr/bin/env python3
"""forecast_trends.py — 时序一阶斜率、击穿倒计时与干预冷却期防震荡（前馈预警）。

输入 JSON:
{"thresholds":{"elementary_saturation_pct":{"limit":100,"direction":"above"}, "power_reserve_pct":{"limit":20,"direction":"below"}, "cash":{"limit":0,"direction":"below"}, "garbage_load_pct":{"limit":95,"direction":"above"}},
 "series":[{"t":"2026-Q1","metrics":{...},"interventions":[{"type":"tax_fare","name":"住宅税+2%","t":"2026-Q1"}]}]}
或 `--timeseries logs/metrics/timeseries.jsonl`（每行 {t, metrics, interventions?}）。
身份口径：显式 --run-id 时严格只取该 run 的历史样本；缺省 --run-id 才允许同 save/synthetic/revision
多 run 历史参与预测。顶层字段与 identity 嵌套字段冲突（含 revision）一律硬阻断。
严格模式下，干预事件必须位于通过身份校验的时序行；独立 interventions 仅用于 Python 诊断。
冷却窗口（防 PID 震荡）：tax_fare 2 月、transit_grade 3 月、school 6 月、road_grade（道路/桥梁/立交）3 月、
facility（市政设施）2 月（可用 cooldown_months 覆盖）。一个月就是一个游戏日，按模拟帧算。
行内 trend 读数没有红线：地下水污染量与待收垃圾连升两次输出 warning，只提醒，不参与健康判定。
冷却按干预类型与指标域映射；事件可用显式 `metrics` 覆盖作用域；未识别类别不全局冻结。
冷却期内受影响指标输出 status="IN_COOLDOWN" 且 rollback_blocked=true；T1 存亡红线
（power_reserve_pct/water_reserve_pct/electricity_reserve_pct/cash/garbage_load_pct 等）
输出 T1_REDLINE_OVERRIDE 允许立即处置。执行态由 pipeline_ok 表达，ok/health_ok 表达健康门禁。
已确认 unlimited 时，cash 仅显示绩效趋势；没有其他可判定阈值的指标则输出 NO_DATA。
"""
from __future__ import annotations
import argparse, json, math, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (clean_id, dump_json, identity_of, load_json, parse_bool, r2,  # noqa: E402
                     raw_identity_values, validate_identity)
import source_contract as sc  # noqa: E402

DEFAULT_TH = {
    "elementary_saturation_pct": {"limit": 100, "direction": "above"},
    "power_reserve_pct": {"limit": 20, "direction": "below"},
    "water_reserve_pct": {"limit": 20, "direction": "below"},
    "cash": {"limit": 0, "direction": "below"},
    "garbage_load_pct": {"limit": 95, "direction": "above"},
    "land_value_index": {"limit": 150, "direction": "above"},
    "high_rent_pct": {"limit": 35, "direction": "above"},
}
FRAMES_PER_MONTH = 262144  # TimeSystem.kTicksPerDay，一天即一个月
COOLDOWN_DEFAULTS = {"tax_fare": 2, "transit_grade": 3, "school": 6, "road_grade": 3, "facility": 2}
# Cooldown domain mapping: an intervention only freezes the indicators it can disturb.
CATEGORY_METRICS = {
    "tax_fare": {"cash", "land_value_index", "high_rent_pct"},
    "transit_grade": {"land_value_index", "high_rent_pct"},
    "school": {"elementary_saturation_pct"},
    "road_grade": {"traffic_flow_pct", "land_value_index", "high_rent_pct"},
    "facility": {"power_reserve_pct", "water_reserve_pct", "garbage_load_pct"},
}
# 没有红线、只看走势的读数（record_metrics 写在行的 trend 里）。
TREND_ALERT_METRICS = ("groundwater_polluted", "groundwater_polluted_at_pumps", "garbage_uncollected_kg")
TREND_METRICS = (*TREND_ALERT_METRICS, "traffic_flow_pct")
T1_REDLINE_METRICS = {
    "power_reserve_pct", "water_reserve_pct", "electricity_reserve_pct", "cash",
    "garbage_load_pct", "garbage_overflow_pct", "pollution_index", "air_pollution",
    "water_pollution", "ground_pollution", "noise_pollution",
}


def slope(vals):
    n = len(vals)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(vals) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, vals)) / den if den else 0.0


def _steps_to_reserve_limit(reserves: list[float], limit: float) -> float | None:
    """余量还要几步跌破红线；按负载率（用量/能力）外推，不会跌破时返回 None。

    余量 =（能力 − 用量）/ 用量，用量从很小起步时呈双曲线下降，直接对余量做线性外推会把
    几十倍富余的新城判成即将断供。能力不变时负载率才随用量线性变化。
    """
    loads = [100.0 / (100.0 + r) for r in reserves]
    rate = slope(loads)
    return max(0.0, (100.0 / (100.0 + limit) - loads[-1]) / rate) if rate > 1e-9 else None


def _raw_identity_conflict_errors(obj, ident) -> list[str]:
    """Reject top-level/identity nested conflicts before identity_of can mask them."""
    errs: list[str] = []
    for field in ("save_id", "run_id", "synthetic", "revision"):
        raw_vals = []
        for label, raw in raw_identity_values(obj, field):
            if field == "synthetic":
                pv = parse_bool(raw)
                if pv is None:
                    if raw is not None and not (isinstance(raw, str) and not raw.strip()):
                        errs.append(f"{label} invalid synthetic={raw!r}")
                    continue
                raw_vals.append(pv)
            else:
                cv = clean_id(raw)
                if cv is not None:
                    raw_vals.append(cv)
        if len({str(v) for v in raw_vals}) > 1:
            errs.append(f"{field} top/identity conflict={raw_vals!r}")
            continue
        if raw_vals:
            id_val = ident.get(field)
            if field == "synthetic":
                id_val = parse_bool(id_val)
            if id_val is None or any(v != id_val for v in raw_vals):
                errs.append(f"{field} masked raw={raw_vals!r} resolved={id_val!r}")
    return errs


def _cooldown_category(kind: str) -> str | None:
    k = str(kind or "").lower()
    if any(x in k for x in ("school", "edu", "大学", "小学", "中学", "学校")):
        return "school"
    if any(x in k for x in ("tax", "fare", "ticket", "rate", "税", "票价")):
        return "tax_fare"
    if any(x in k for x in ("transit", "rail", "metro", "轨交", "新线")):
        return "transit_grade"
    if any(x in k for x in ("overpass", "interchange", "road", "bridge", "立交", "高架", "桥", "道路")):
        return "road_grade"
    if "facility" in k or "设施" in k:
        return "facility"
    return None


def game_month(text: Any) -> str | None:
    """游戏日期 → 年-月。游戏一年 12 天，一天就是面板上的一个月；桥把第几天写成 1 月几日。"""
    m = re.match(r"^\s*(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", str(text or ""))
    if not m:
        return None
    month = int(m[3]) if m[3] and int(m[2]) == 1 and int(m[3]) <= 12 else int(m[2])
    return f"{m[1]}-{month:02d}"


def months_since(event: dict, t: Any, frame: Any) -> float | None:
    """干预到现在过了几个游戏月。有帧号按帧算，没有才比日期；都读不到返回 None。"""
    if all(isinstance(f, (int, float)) and not isinstance(f, bool) for f in (event.get("frame"), frame)):
        return max(0.0, (frame - event["frame"]) / FRAMES_PER_MONTH)
    started, now = _month_ord(event.get("t")), _month_ord(t)
    return None if started is None or now is None else max(0, now - started)


def _month_ord(t: str) -> int | None:
    s = str(t or "")
    m = re.match(r"^\s*(\d{4})[-/]?Q([1-4])\s*$", s, re.I)
    if m:
        return int(m.group(1)) * 12 + (int(m.group(2)) - 1) * 3
    month = game_month(s)
    return int(month[:4]) * 12 + int(month[5:]) - 1 if month else None


def _event_metric_scope(ev: dict) -> set[str]:
    raw = ev.get("metrics")
    if raw is None:
        raw = ev.get("metric")
    if raw is None:
        raw = ev.get("affected_metrics")
    if raw is None:
        raw = ev.get("scope")
    out: set[str] = set()
    if isinstance(raw, str):
        parts = re.split(r"[,;\s]+", raw.strip())
        out.update(p for p in parts if p)
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.add(item.strip())
    elif isinstance(raw, dict):
        out.update(str(k) for k in raw.keys() if str(k).strip())
    return out


def _collect_interventions(series: list[dict], interventions: list[dict] | None) -> list[dict]:
    found: list[dict] = []
    row_t = [str(r.get("t")) for r in series if isinstance(r, dict)]
    for i, row in enumerate(series):
        if not isinstance(row, dict):
            continue
        for ev in row.get("interventions") or []:
            if isinstance(ev, dict):
                d = dict(ev)
                if "t" not in d and "frame" not in d:
                    d["frame"] = row.get("frame")
                d.setdefault("t", row.get("t"))
                d["_row_index"] = i
                found.append(d)
    for ev in interventions or []:
        if isinstance(ev, dict):
            d = dict(ev)
            if "_row_index" not in d and d.get("t") in row_t:
                d["_row_index"] = row_t.index(str(d.get("t")))
            found.append(d)
    return found


def _active_cooldowns(series: list[dict], interventions: list[dict] | None) -> list[dict]:
    if not series:
        return []
    last_idx = len(series) - 1
    last_t = series[-1].get("t") if isinstance(series[-1], dict) else None
    last_frame = series[-1].get("frame") if isinstance(series[-1], dict) else None
    out = []
    for ev in _collect_interventions(series, interventions):
        raw_type = ev.get("type") or ev.get("category") or ev.get("kind") or ev.get("event") or ""
        cat = _cooldown_category(raw_type)
        explicit_scope = _event_metric_scope(ev)
        affected = explicit_scope if explicit_scope else set(CATEGORY_METRICS.get(cat, set()) if cat else set())
        default_months = COOLDOWN_DEFAULTS.get(cat, 2)
        months = ev.get("cooldown_months")
        months = int(months) if isinstance(months, (int, float)) else default_months
        if months <= 0:
            continue
        start_idx = ev.get("_row_index")
        if start_idx is None and ev.get("step") is not None:
            start_idx = int(ev.get("step"))
        elapsed = months_since(ev, last_t, last_frame)
        if elapsed is None and start_idx is None and ev.get("t") in [r.get("t") for r in series if isinstance(r, dict)]:
            elapsed = last_idx - [r.get("t") for r in series if isinstance(r, dict)].index(ev.get("t"))
        elif elapsed is None:
            elapsed = max(0, last_idx - int(start_idx if start_idx is not None else last_idx))
        if elapsed < months:
            rec = {
                "category": cat or str(raw_type or "custom"),
                "type": raw_type or cat or "custom",
                "name": ev.get("name") or ev.get("label") or "",
                "started_t": ev.get("t"),
                "cooldown_months": months,
                "elapsed_steps": int(elapsed),
                "remaining_steps": math.ceil(months - elapsed),
                "status": "IN_COOLDOWN",
                "affected_metrics": sorted(affected),
            }
            if not affected:
                rec["scope"] = "unmapped"
                rec["warning"] = "UNMAPPED_INTERVENTION_SCOPE: no metric frozen (provide explicit metrics[])"
            out.append(rec)
    return out


def identity_blocked(errors, *, samples=0, revision=None, run_id=None):
    return {
        "ok": False,
        "pipeline_ok": True,
        "health_ok": False,
        "city_health_ok": False,
        "status": "IDENTITY_BLOCKED",
        "samples": samples,
        "summary": {"breached": 0, "critical": 0, "warning": 0, "in_cooldown": 0,
                    "t1_redline_override": 0},
        "cooldowns": [],
        "policy": "时序身份校验失败：必须核对 save_id、run_id、synthetic 与当前 revision 后才能预测。",
        "forecasts": [],
        "identity_errors": list(errors),
        "identity_ok": False,
        "revision": clean_id(revision),
        "requested_run_id": clean_id(run_id),
        "run_id_filter_applied": clean_id(run_id) is not None,
    }


def forecast(series, thresholds=None, warn_steps=3, interventions=None, allow_t1_override=True,
             save_id=None, run_id=None, synthetic=None, revision=None, strict_identity=False, *, mode=None):
    series = list(series or [])
    parsed_syn = None
    if synthetic is not None:
        parsed_syn = parse_bool(synthetic)
        if parsed_syn is None:
            return identity_blocked([f"INVALID_SYNTHETIC:{synthetic!r}"], samples=0, revision=revision)
    sid = clean_id(save_id)
    rid = clean_id(run_id)
    rev = clean_id(revision)
    identity_errors: list[str] = []
    identity_filter_applied = (sid is not None or rid is not None or parsed_syn is not None
                               or rev is not None or strict_identity)
    if strict_identity:
        if sid is None:
            identity_errors.append("MISSING_SAVE_ID")
        if parsed_syn is None:
            identity_errors.append("MISSING_SYNTHETIC")
        if rev is None and (series or interventions):
            identity_errors.append("MISSING_REVISION")
        if interventions:
            identity_errors.append("UNBOUND_INTERVENTIONS: place events in their identity-bound timeseries rows")
        if identity_errors:
            return identity_blocked(identity_errors, revision=rev, run_id=rid)
    if identity_filter_applied:
        kept = []
        for idx, row in enumerate(series, start=1):
            if not isinstance(row, dict):
                if strict_identity:
                    identity_errors.append(f"TIMESERIES_NOT_OBJECT:index={idx}")
                continue
            ident = identity_of(row)
            raw_conflicts = _raw_identity_conflict_errors(row, ident)
            if raw_conflicts:
                identity_errors.append(
                    f"TIMESERIES_IDENTITY_MISMATCH:index={idx}:top/identity conflict: "
                    f"{'; '.join(raw_conflicts)}")
                continue
            missing = validate_identity(ident, require_revision=rev is not None)
            if missing:
                if strict_identity or sid is not None or parsed_syn is not None or rev is not None:
                    identity_errors.append(
                        f"TIMESERIES_IDENTITY_UNKNOWN:index={idx}:{','.join(missing)}")
                continue
            save_bad = sid is not None and ident.get("save_id") != sid
            syn_bad = parsed_syn is not None and ident.get("synthetic") != parsed_syn
            rev_bad = rev is not None and ident.get("revision") != rev
            if save_bad or syn_bad or rev_bad:
                if strict_identity or sid is not None or parsed_syn is not None or rev is not None:
                    identity_errors.append(
                        f"TIMESERIES_IDENTITY_MISMATCH:index={idx}:save_id={ident.get('save_id')!r}"
                        f":synthetic={ident.get('synthetic')!r}:revision={ident.get('revision')!r}")
                continue
            if rid is not None and ident.get("run_id") != rid:
                # Explicit run_id strictly filters to that run's history; multi-run history
                # participates only when run_id is omitted.
                continue
            kept.append(row)
        if strict_identity and identity_errors:
            return identity_blocked(identity_errors, samples=len(kept), revision=revision, run_id=rid)
        series = kept
    th = dict(DEFAULT_TH)
    for k, v in (thresholds or {}).items():
        th[k] = v
    keys = th.keys()
    vals = {k: [] for k in keys}
    for row in series:
        m = row.get("metrics", row)
        if not isinstance(m, dict):
            continue
        for k in keys:
            value = m.get(k)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                vals[k].append(float(value))
    out = []
    health_data_available = False
    for k in keys:
        arr = vals[k]
        if not arr:
            continue
        cur = arr[-1]
        s = slope(arr)
        if mode == "unlimited" and k == "cash":
            out.append({"metric": k, "current": r2(cur), "slope_per_step": r2(s), "limit": None,
                        "direction": None, "time_to_breach_steps": None, "severity": "informational"})
            continue
        health_data_available = True
        spec = th[k]
        lim = float(spec["limit"])
        direction = spec.get("direction", "above")
        tte = None
        if direction == "above" and cur >= lim:
            tte = 0
        elif direction == "below" and cur <= lim:
            tte = 0
        elif s > 1e-9 and direction == "above":
            tte = max(0.0, (lim - cur) / s)
        elif s < -1e-9 and direction == "below":
            tte = (_steps_to_reserve_limit(arr, lim) if k.endswith("_reserve_pct") and min(arr) > -100
                   else max(0.0, (lim - cur) / s))
        sev = "ok"
        if tte is not None and tte <= 0:
            sev = "breached"
        elif tte is not None and tte <= warn_steps:
            sev = "critical" if tte <= 1 else "warning"
        elif s != 0 and ((direction == "above" and s > 0) or (direction == "below" and s < 0)):
            sev = "watch"
        out.append({"metric": k, "current": r2(cur), "slope_per_step": r2(s), "limit": lim,
                    "direction": direction, "time_to_breach_steps": None if tte is None else r2(tte),
                    "severity": sev})
    # 归档旧行的读数由 record_metrics 带在 trend_history 里；按帧号合并，同一帧只算一次。
    points: dict = {}
    for i, row in enumerate(series):
        if not isinstance(row, dict):
            continue
        own = {"frame": row.get("frame"), **(row.get("trend") or {})}
        for j, item in enumerate([*(row.get("trend_history") or []), own]):
            if isinstance(item, dict):
                frame = item.get("frame")
                points.setdefault((i, j) if frame is None else frame, {}).update(item)
    for k in TREND_METRICS:
        arr = [float(v) for point in points.values() for v in [point.get(k)]
               if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)]
        if not arr:
            continue
        rising = k in TREND_ALERT_METRICS and len(arr) >= 3 and arr[-3] < arr[-2] < arr[-1]
        out.append({"metric": k, "current": r2(arr[-1]), "slope_per_step": r2(slope(arr)), "limit": None,
                    "direction": None, "time_to_breach_steps": None,
                    "severity": "warning" if rising else "informational"})
    active = _active_cooldowns(series, interventions)
    for x in out:
        metric = x["metric"]
        spec = th.get(metric) or {}
        sev = x["severity"]
        is_t1 = sev != "informational" and (metric in T1_REDLINE_METRICS or bool(spec.get("t1_redline")))
        applicable = [c for c in active if metric in (c.get("affected_metrics") or [])]
        if is_t1 and sev in ("breached", "critical"):
            x["t1_redline"] = True
        # T1 redline always overrides cooldown: breached T1 is immediate, critical T1
        # overrides whenever any cooldown regime is active; never frozen by unrelated events.
        if is_t1 and allow_t1_override and (sev == "breached" or (sev == "critical" and active)):
            x["status"] = "T1_REDLINE_OVERRIDE"
            x["rollback_blocked"] = False
            x["cooldown_overridden"] = bool(applicable)
        elif applicable:
            x["status"] = "IN_COOLDOWN"
            x["rollback_blocked"] = True
            x["cooldown_remaining_steps"] = max(c["remaining_steps"] for c in applicable)
            x["cooldown_categories"] = sorted({str(c.get("category")) for c in applicable})
        else:
            x["status"] = "PERFORMANCE_ONLY" if sev == "informational" else "OK"
            x["rollback_blocked"] = False
    order = {"breached": 0, "critical": 1, "warning": 2, "watch": 3, "ok": 4, "informational": 5}
    out.sort(key=lambda x: (order[x["severity"]], x["metric"]))
    summary = {
        "breached": sum(1 for x in out if x["severity"] == "breached"),
        "critical": sum(1 for x in out if x["severity"] == "critical"),
        "warning": sum(1 for x in out if x["severity"] == "warning"),
        "in_cooldown": sum(1 for x in out if x.get("status") == "IN_COOLDOWN"),
        "t1_redline_override": sum(1 for x in out if x.get("status") == "T1_REDLINE_OVERRIDE"),
    }
    health_ok = bool(health_data_available and summary["breached"] == 0 and summary["critical"] == 0
                     and summary["t1_redline_override"] == 0)
    if identity_errors:
        health_ok = False
    if not health_data_available:
        status = "NO_DATA"
    elif identity_errors:
        status = "IDENTITY_BLOCKED"
    elif summary["t1_redline_override"] > 0:
        status = "T1_REDLINE_OVERRIDE"
    elif summary["breached"] > 0:
        status = "BREACHED"
    elif summary["critical"] > 0:
        status = "CRITICAL"
    elif summary["warning"] > 0:
        status = "WARNING"
    else:
        status = "OK"
    result = {
        "ok": bool(health_ok and not identity_errors),
        "pipeline_ok": True,
        "health_ok": health_ok,
        "city_health_ok": health_ok,
        "status": status,
        "samples": len(series),
        "summary": summary,
        "cooldowns": active,
        "policy": "冷却仅作用于事件声明的指标域（或按干预类别映射）；未识别类别不全局冻结。"
                  "T1 存亡红线（含垃圾/污染生命线）输出 T1_REDLINE_OVERRIDE 立即处置。",
        "forecasts": out,
        "identity_ok": not identity_errors,
        "identity_errors": identity_errors,
        "revision": rev,
        "requested_run_id": rid,
        "run_id_filter_applied": rid is not None,
    }
    if not identity_filter_applied:
        # Explicit pure-function legacy diagnostic path: anonymous series are
        # allowed only here; run_audit / dashboard / CLI always validate identities.
        result["legacy_diagnostic"] = True
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="KPI 时序一阶斜率 + 击穿倒计时前馈预警 + 干预冷却期防震荡")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON 文件（或 stdin）")
    ap.add_argument("--timeseries", default=None, help="jsonl 文件（每行 {t, metrics, interventions?}）")
    ap.add_argument("--threshold", action="append", default=[], help="KEY=LIMIT[:above|below]")
    ap.add_argument("--mode", choices=["finite", "unlimited"], default=None,
                    help="当前存档已确认的经济模式（unlimited 下现金仅显示绩效趋势）")
    ap.add_argument("--save-id", default=None, help="时序身份绑定 save_id（CLI 严格必填）")
    ap.add_argument("--run-id", default=None,
                    help="显式筛选 run_id（严格只取该 run 历史；缺省才允许多 run 历史参与）")
    ap.add_argument("--revision", default=None, help="当前存档 revision（CLI 严格必填，每行须与之相同）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 true/false（CLI 严格必填，禁止默认匿名/混合参与）")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    args = ap.parse_args(argv)
    # Standalone CLI is strict by default: anonymous or mixed timeseries rows
    # must never silently participate, and invalid --synthetic fails closed.
    if args.save_id is None or clean_id(args.save_id) is None:
        dump_json(identity_blocked(["MISSING_SAVE_ID"]), args.out)
        return 2
    if args.synthetic is None:
        dump_json(identity_blocked(["MISSING_SYNTHETIC"]), args.out)
        return 2
    if parse_bool(args.synthetic) is None:
        dump_json(identity_blocked([f"INVALID_SYNTHETIC:{args.synthetic!r}"]), args.out)
        return 2
    if clean_id(args.revision) is None:
        dump_json(identity_blocked(["MISSING_REVISION"], run_id=args.run_id), args.out)
        return 2
    interventions = None
    try:
        if args.timeseries:
            raw_rows = [l for l in Path(args.timeseries).read_text(encoding="utf-8").splitlines() if l.strip()]
            series = []
            load_errors = []
            for lineno, line in enumerate(raw_rows, start=1):
                try:
                    series.append(json.loads(line))
                except Exception as exc:
                    load_errors.append(f"TIMESERIES_MALFORMED:line={lineno}:{type(exc).__name__}")
            if load_errors:
                dump_json(identity_blocked(load_errors, revision=args.revision), args.out)
                return 2
        else:
            payload = load_json(args.input)
            if isinstance(payload, list):
                series = payload
            elif isinstance(payload, dict):
                series = payload.get("series", [])
                interventions = payload.get("interventions")
            else:
                dump_json(identity_blocked(["INVALID_INPUT_ROOT"], revision=args.revision), args.out)
                return 2
    except Exception as exc:
        dump_json(identity_blocked([f"INPUT_ERROR:{type(exc).__name__}:{exc}"], revision=args.revision),
                  args.out)
        return 2
    th = {}
    for s in args.threshold:
        if "=" in s:
            k, v = s.split("=", 1)
            lim, _, dr = v.partition(":")
            th[k] = {"limit": float(lim), "direction": dr or "above"}
    res = forecast(series, th, interventions=interventions, save_id=args.save_id,
                   run_id=args.run_id, synthetic=args.synthetic, revision=args.revision,
                   strict_identity=True, mode=args.mode)
    dump_json(res, args.out)
    if res.get("identity_errors"):
        return 2
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
