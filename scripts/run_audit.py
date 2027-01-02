#!/usr/bin/env python3
"""run_audit.py — 一键体检总控：契约校验 + 模式画像 + 全套专项体检 + 时序前馈，输出精简总索引。

用法：
  python scripts/run_audit.py --input raw.json --profile full --save-id <id> --revision <revision> [--run-id <id>] [--synthetic]
  python scripts/run_audit.py --input raw.json --profile traffic|economy|utility|probe --save-id <id>
  python scripts/run_audit.py --bridge-offline --save-id <id> --run-id <id>
  python scripts/run_audit.py --manual-check-template check.json [--out audit_summary.json]
参数：
  --profile 体检套餐（full / traffic / economy / utility / probe）
  --manual-check-abnormal METRIC 人已看过面板、结论是异常的盲区指标（可重复）：不再算未确认，build_allowed 仍为 false
  --manual-check-file 逐项结论表（JSON），每条含指标、结论、依据、核对人、revision、是否代核
  --approval 批准文件：读它的 jam_tolerance（市长容许的堵点）；不给就看 logs/plans（演练 logs/demo/plans）
  --manual-check-template 从 --out 指向的本轮体检结果生成待填核对表（结论一律“未核”），不做体检；目标表里已有结论时不覆盖
  --mode finite|unlimited 显式模式（否则读 --state-profile 中同一 save_id 的已确认画像）
  --save-id 存档唯一 ID（必填；画像/时序/快照身份主键）
  --run-id 本次运行 ID（缺省采用快照的 run_id；full 要求当前 run_id）。显式提供时严格筛选单轮历史；
           缺省时允许同 save/synthetic/revision 多 run 历史参与预测。
  --synthetic 显式声明离线合成演示数据（demo 必须 true + save_id；默认 live=false）
  --bridge-offline 返回最小 BRIDGE_OFFLINE 结果：build_allowed=false、UNOBSERVABLE、禁止旧数据接力
  --state-profile 画像路径（默认 logs/save-profile.json）
  --timeseries 时序路径（默认 logs/metrics/timeseries.jsonl）
  --out 总索引路径（默认 logs/snapshot/audit_summary.json）
  --out-dir 单项体检 JSON 输出目录（默认 logs/snapshot）

门禁契约：
  pipeline_ok     脚本/步骤是否完整执行（无 ERROR/SCHEMA_ERROR/IDENTITY_*/BRIDGE_OFFLINE）
  city_health_ok  是否无红灯（forecast breached/critical/T1 override，或任何专项显式
                  res.health_ok/city_health_ok=false、critical_services 非空、或步骤健康失败；
                  触发 health_blockers=NON_FORECAST_HEALTH_FAIL）
  build_allowed   pipeline_ok + city_health_ok + 身份绑定 + 模式确认 + 无 UNOBSERVABLE 人工盲区阻断 + 无人工认定异常
  gap_fill_allowed 全城证据本身有效，且识别出可补的缺口（见 gap_fill.py）；
  traffic_fix_allowed 全城证据本身有效，且识别出可修的堵点；两项仍需市长批准和工单核验；
                  只说明哪些设施补得上，不改上面几项，每单仍要市长批准
  ok              总门禁 = build_allowed（禁止把 T1/breached/盲区包装成绿灯）
快照不完整或结构不合格时，city_health_ok 等健康结论为 null（未评估），只报采数类阻断。
快照里有瓶颈、死锁或低流畅长排队时，交通盲区项直接记 MANUAL_ABNORMAL，不接受“已确认”。
低流畅长排队要连续两次读数都在同一处才算（或没有可比的上一次读数）；只出现这一次的列为待观察。
每次的读数记在总索引的 traffic_history 里，下一次体检从 --out 指向的旧结果读回。
批准文件写了 jam_tolerance 时（判断在 jam_tolerance.py）：只因堵点拦、死锁为 0、瓶颈不超上限也没涨过头，
原全城条件都满足则保留 MAYOR_TOLERATED。适用工单独立按原批准核当前数量和已观测涨幅，不等固定时长。
"""
from __future__ import annotations
import argparse, json, math, re, sys, time, traceback, uuid
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_PROFILE, REPO_ROOT, clean_id, dump_json, identity_of, load_json, load_profile,  # noqa: E402
                     now_iso, parse_bool, raw_identity_values, validate_identity, with_identity)
import city_facts  # noqa: E402
import source_contract as source_contract  # noqa: E402
import validate_snapshot_schema  # noqa: E402
import detect_game_mode  # noqa: E402
import find_buildable_zone  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import check_service_coverage  # noqa: E402
import city_growth_check  # noqa: E402
import audit_multimodal_transit  # noqa: E402
import audit_city_systems  # noqa: E402
import forecast_trends  # noqa: E402
import record_metrics  # noqa: E402
import gap_fill  # noqa: E402
import jam_tolerance  # noqa: E402

DEFAULT_TIMESERIES = REPO_ROOT / "logs" / "metrics" / "timeseries.jsonl"
DEFAULT_SUMMARY = REPO_ROOT / "logs" / "snapshot" / "audit_summary.json"
DEFAULT_OUT_DIR = REPO_ROOT / "logs" / "snapshot"
SUITES: dict[str, list[str]] = {
    "probe": ["schema", "mode"],
    "full": ["schema", "mode", "buildable", "road_hierarchy", "service_coverage", "city_growth",
             "multimodal_transit", "city_systems", "forecast"],
    "traffic": ["schema", "mode", "road_hierarchy", "multimodal_transit", "forecast"],
    "economy": ["schema", "mode", "city_growth", "city_systems", "forecast"],
    "utility": ["schema", "mode", "buildable", "service_coverage", "city_systems", "forecast"],
}
STEP_FILES = {
    "schema": "audit_schema.json", "mode": "audit_mode.json", "buildable": "audit_buildable.json",
    "road_hierarchy": "audit_road_hierarchy.json", "service_coverage": "audit_service_coverage.json",
    "city_growth": "audit_city_growth.json", "multimodal_transit": "audit_multimodal_transit.json",
    "city_systems": "audit_city_systems.json", "forecast": "audit_forecast.json",
}
MODE_REQUIRED = {"city_growth", "city_systems"}
FATAL_STEP_STATUSES = {"ERROR", "SCHEMA_ERROR", "BLOCKED_BY_SCHEMA", "UNKNOWN_STEP"}
BRIDGE_HINT = "CS2MCP.dll 失联：请人工提供游戏画面截图（经济模式/预算/服务面板），只记录可见事实；禁止施工、写时序或复用旧 JSON/旧画像/旧地图回执。"
PROFILE_REVISION_POLICY = (
    "profile_cross_revision_reuse: economy_mode 画像按 save_id+synthetic 持久复用，可跨 revision；"
    "profile.revision 只记录最近一次确认；current summary/map/timeseries/decisions 必须同 revision；"
    "profile 与 current/summary revision 不同只记录 policy/warning，不阻断；"
    "但 CLI/input revision 与当前产物冲突、或当前产物之间 revision 混合仍硬阻断。"
)


def _raw_identity_conflict_errors(obj: Any, ident: dict[str, Any]) -> list[str]:
    """Detect top-level vs nested identity conflicts using raw_identity_values."""
    errs: list[str] = []
    for field in ("save_id", "run_id", "synthetic", "revision"):
        raw_vals: list[Any] = []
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
            id_val: Any = ident.get(field)
            if field == "synthetic":
                id_val = parse_bool(id_val)
            if id_val is None or any(v != id_val for v in raw_vals):
                errs.append(f"{field} masked raw={raw_vals!r} resolved={id_val!r}")
    return errs


def _auto_run_id() -> str:
    return f"run-{uuid.uuid4().hex[:12]}"


def _validate_schema_scoped(data: Any) -> dict[str, Any]:
    """Call validate() with explicit scope=full when supported by the schema sentinel."""
    try:
        return validate_snapshot_schema.validate(data, scope="full")
    except TypeError:
        pass
    try:
        return validate_snapshot_schema.validate(data, coverage_scope="full")
    except TypeError:
        pass
    return validate_snapshot_schema.validate(data)


def _coverage_from_schema(res: dict[str, Any]) -> tuple[str, bool, str]:
    cov = res.get("coverage") if isinstance(res.get("coverage"), dict) else {}
    scope = res.get("coverage_scope") or cov.get("scope") or cov.get("coverage_scope")
    complete = res.get("coverage_complete")
    if complete is None:
        complete = cov.get("complete")
    status = res.get("status") or res.get("coverage_status") or cov.get("status") or ""
    kind = res.get("schema_kind")
    if scope is None:
        if kind == "legacy":
            scope = "legacy"
        elif kind == "source_aligned" and complete is True:
            scope = "full"
        else:
            scope = "unknown"
    if not status:
        status = "LEGACY_UNVERIFIED" if scope == "legacy" else (
            "OK" if complete else "COVERAGE_INCOMPLETE")
    if str(status).upper() == "LEGACY_UNVERIFIED":
        scope = "legacy"
        complete = False
    elif str(status).upper() in ("COVERAGE_INCOMPLETE", "INCOMPLETE"):
        complete = False
    return str(scope), complete is True, str(status)


def _item_critical_or_t1(item: dict[str, Any]) -> tuple[bool, bool]:
    """Classify a specialty issue/priority as (critical, T1 redline)."""
    sev = str(item.get("severity") or item.get("level") or "").strip().lower()
    prio = str(item.get("priority") or item.get("tier") or "").strip().upper()
    code = str(item.get("code") or item.get("id") or "").strip().upper()
    tags = [str(item.get(k) or "").strip().upper() for k in ("category", "type", "kind", "tier")]
    t1 = (bool(item.get("t1_redline") or item.get("t1") or item.get("redline"))
          or sev in {"t1", "t1_redline", "redline"}
          or prio in {"T1", "T1_REDLINE"}
          or any(t in {"T1", "T1_REDLINE", "REDLINE"} or t.startswith("T1_") for t in tags)
          or code.startswith("T1") or "_T1" in code)
    critical = (sev in {"critical", "fatal", "severe"} or prio in {"CRITICAL", "FATAL"}
                or str(item.get("priority") or "").strip().lower() == "critical"
                or any(t in {"CRITICAL", "FATAL"} or t.startswith("CRITICAL") for t in tags))
    return bool(critical and not t1), bool(t1)


def _scan_specialty_health(payload: Any) -> dict[str, Any]:
    """Aggregate critical/T1 findings from specialty findings and explicit health summaries."""
    crit: list[dict[str, Any]] = []
    t1: list[dict[str, Any]] = []
    critical_services: list[dict[str, Any]] = []
    seen_services: set[str] = set()

    def _add_service(name: Any, source: str, status: str | None = None) -> None:
        if isinstance(name, dict):
            name = name.get("service") or name.get("type") or name.get("name") or name.get("id")
        text = str(name or "").strip()
        if not text or text in seen_services:
            return
        seen_services.add(text)
        rec: dict[str, Any] = {"kind": "critical_services", "service": text, "source": source}
        if status:
            rec["status"] = status
        critical_services.append(rec)

    if isinstance(payload, dict):
        for list_key in ("issues", "priorities"):
            items = payload.get(list_key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                is_crit, is_t1 = _item_critical_or_t1(item)
                if not (is_crit or is_t1):
                    continue
                rec = {"kind": list_key, "code": item.get("code") or item.get("id"),
                       "severity": item.get("severity") or item.get("level"),
                       "priority": item.get("priority") or item.get("tier")}
                if item.get("detail") or item.get("message"):
                    rec["detail"] = str(item.get("detail") or item.get("message"))[:200]
                (t1 if is_t1 else crit).append(rec)
        # Explicit critical-service summaries (notably check_service_coverage) must
        # also fail closed even when ok=true (execution succeeded but health is red).
        for holder_label, holder in (("top", payload),
                                     ("summary", payload.get("summary") if isinstance(payload.get("summary"), dict) else None)):
            if not isinstance(holder, dict):
                continue
            for key in ("critical_services", "critical_service"):
                raw = holder.get(key)
                if isinstance(raw, list):
                    for item in raw:
                        _add_service(item, f"{holder_label}.{key}")
                elif isinstance(raw, (str, int)) and str(raw).strip():
                    _add_service(raw, f"{holder_label}.{key}")
            services_map = holder.get("services")
            if isinstance(services_map, dict):
                for svc, rec in services_map.items():
                    if isinstance(rec, dict) and str(rec.get("status") or "").lower() in (
                            "critical", "missing_service"):
                        _add_service(svc, f"{holder_label}.services", str(rec.get("status")))
    return {
        "health_critical": len(crit),
        "health_t1_redline": len(t1),
        "health_critical_services": len(critical_services),
        "health_findings": {"critical": crit[:20], "t1_redline": t1[:20],
                            "critical_services": critical_services[:20]},
    }


def _payload_geometry_review(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    for record in (payload, payload.get("summary")):
        if not isinstance(record, dict):
            continue
        if any(record.get(key) is True for key in ("manual_review_required",
                                                  "geometry_manual_review_required",
                                                  "noise_manual_review_required")):
            return True
        if any(str(record.get(key) or "").upper() in (
                source_contract.GEOMETRY_FIDELITY_ENDPOINTS_ONLY, "UNOBSERVABLE", source_contract.UNOBSERVABLE)
                for key in ("geometry_fidelity", "road_centerline_geometry", "noise_geometry_fidelity",
                            "geometry_status")):
            return True
    return False


def _verified_empty_road_network(data: dict[str, Any], schema: dict[str, Any]) -> bool:
    if schema.get("schema_ok") is not True or schema.get("full_city_coverage") is not True:
        return False
    blocks = (schema.get("coverage") or {}).get("blocks") or {}
    # These counts already passed the schema's type and coverage checks. roadsMatched
    # includes every returned edge, including rail and other non-traffic networks.
    roads = blocks.get("roads") or {}
    graph = blocks.get("road_graph") or {}
    traffic = data["traffic"]
    return (roads.get("array_len") == graph.get("roadsMatched") == graph.get("city_traffic_roads") == 0
            and data["road_graph"]["junctions"] == [] and traffic["worstRoads"] == []
            and all(key not in traffic or type(traffic[key]) is int and traffic[key] == 0
                    for key in ("cityRoadsAveraged", "roadsWithTraffic")))


# 零居民城市缺这些设施时，它们是首期工单的内容，不是城市故障。
LIFELINE_GAPS = {"UTILITY_ELECTRICITY_CRITICAL": "electricity", "ELECTRICITY_WINTER_SHORTAGE": "electricity",
                 "SOLAR_CLOUDY_WINTER_SHORTFALL": "electricity", "UTILITY_WATER_CRITICAL": "water",
                 "UTILITY_SEWAGE_CRITICAL": "sewage"}


def _missing_lifelines(res: dict[str, Any], health: dict[str, Any], *, undeveloped: bool) -> list[str]:
    """零居民城市的严重项是否只是水电污还没配齐；是则列出缺项，否则返回空。

    没有分区时用量只来自泵站、电厂自身，先建哪一项都会让另一项显得欠供，缺口仍是首期要补的内容。
    已经划了区，就只豁免还没有任何用量的项。
    """
    if health["health_t1_redline"] or health.get("health_critical_services"):
        return []
    gaps = [LIFELINE_GAPS.get(str(f.get("code"))) for f in health["health_findings"]["critical"]]
    if not gaps or not all(gaps) or len(gaps) != health["health_critical"]:
        return []
    utilities = (res.get("summary") or {}).get("utilities") or {}
    unused = all((utilities.get(name) or {}).get("consumption") == 0 for name in gaps)
    return sorted(set(gaps)) if undeveloped or unused else []


def _unrecorded_metrics(data: dict[str, Any], mode: Any) -> list[str]:
    """快照里能算、却没有登记进时序的指标；无限资金下现金不参与判断。"""
    return sorted(set(record_metrics.metrics_of(data)[0]) - ({"cash"} if mode == "unlimited" else set()))


def _gap_sources(step: str, res: dict[str, Any]) -> list[dict[str, Any]]:
    """该步骤让城市不健康的每一项，供补缺口判断；同一键只留第一条。

    直接读原始返回值：health_findings 只留前 20 条，会把排在后面的缺口挤掉。
    """
    out: dict[str, dict[str, Any]] = {}
    for item in [*(res.get("issues") or []), *(res.get("priorities") or [])]:
        if any(_item_critical_or_t1(item)):
            key = gap_fill.key_of(item)
            src = {"step": step, "code": item.get("code"), "key": key,
                   "detail": item.get("detail") or item.get("message")}
            if key == "UTILITY_ELECTRICITY_CRITICAL" and gap_fill.electricity_is_network(res):
                src["facilities"] = ["substation"]
            kept = out.setdefault(key, src)
            if key in gap_fill.TRAFFIC:
                kept.setdefault("places", []).append(item.get("entities") or {})
    for row in _scan_specialty_health(res)["health_findings"]["critical_services"]:
        name = row["service"]
        rec = (res.get("services") or {}).get(name) or {}
        out.setdefault(f"service:{name}", {
            "step": step, "code": name, "key": f"service:{name}",
            "detail": rec.get("note") or f"{rec.get('status')}，覆盖 {rec.get('coverage_pct')}%"})
    for row in res.get("forecasts") or []:
        if row["severity"] in ("breached", "critical"):
            out[row["metric"]] = {
                "step": step, "code": row["metric"], "key": row["metric"], "cooldown": row["status"] == "IN_COOLDOWN",
                "detail": f"当前 {row['current']}，红线 {row['limit']}，{row['severity']}"}
    return list(out.values())


def _metric_tokens(raw: Any) -> tuple[list[str], list[str]]:
    """逐项解析人工登记的盲区指标，返回（指标，错误）。"""
    tokens: list[str] = []
    errors: list[str] = []
    for item in (raw.split(",") if isinstance(raw, str) else list(raw or [])):
        if not isinstance(item, str):
            errors.append(f"INVALID_BLIND_METRIC:<{type(item).__name__}>")
        elif item.strip():
            tokens.append(item.strip())
        else:
            errors.append("INVALID_BLIND_METRIC:<empty>")
    return list(dict.fromkeys(tokens)), errors


# 交通读数超线：瓶颈、死锁有一处就算；低流畅路段要同时排着长队，且上一次可比读数同一处也堵才算。
TRAFFIC_METRIC = "traffic_v_c_queue_lanes_speed"
JAM_FLOW_PERCENT = 25   # 流畅度低于此值
JAM_QUEUE_VEHICLES = 10  # 排队不少于此数
JAM_SAME_PLACE_M = 60  # 实体号（含版本）相同，或水平距离不超过此值，算同一处；初值，待市长确认
JAM_REPEAT_HOURS = (0.5, 6.0)  # 上一次读数早这么多游戏小时才可比；初值，待市长确认
FRAMES_PER_HOUR = forecast_trends.FRAMES_PER_MONTH / 24


def _xz(spot: dict[str, Any]) -> tuple[float, float] | None:
    position = spot.get("position")
    if not isinstance(position, dict):
        return None
    x, z = position.get("x"), position.get("z")
    return (x, z) if source_contract._finite_num(x) and source_contract._finite_num(z) else None


def _same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """改路会换实体号，所以位置相近也算。"""
    if isinstance(a.get("entity"), dict) and a["entity"] == b.get("entity"):
        return True
    p, q = _xz(a), _xz(b)
    return p is not None and q is not None and math.dist(p, q) <= JAM_SAME_PLACE_M


def _clock(data: Any) -> dict[str, Any]:
    """快照的模拟帧和读档身份；读不到帧号时 frame 为 None，本次不比较也不记录。"""
    state = data.get("state") if isinstance(data, dict) else None
    state = state if isinstance(state, dict) else {}
    sim = state.get("simulation") if isinstance(state.get("simulation"), dict) else {}
    session = state.get("session") if isinstance(state.get("session"), dict) else {}
    load = [session.get("sessionGuid"), session.get("loadGeneration")]
    frame, loaded = sim.get("frameIndex"), session.get("loadedFrameIndex")
    return {"frame": frame if source_contract._finite_num(frame) else None,
            "game_time": sim.get("gameDateTime"),
            "load": None if None in load else load,
            "loaded_frame": loaded if source_contract._finite_num(loaded) else None}


def _traffic_history(path: Path) -> dict[str, Any]:
    """上一份总索引里的读数记录。读不出就当没有，长排队按没有可比读数算红灯。"""
    try:
        history = load_json(str(path))["traffic_history"] if path.is_file() else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return history if isinstance(history, dict) else {}


def _comparable(entries: Any, clock: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """返回（仍要保留的记录，可比的上一次读数）。

    读过旧档后，存档帧之后的旧记录作废；没有读档身份时，帧号比本次大的一律作废。
    同一次读档里帧号比本次大，说明本次用的是旧快照，记录不动。
    """
    frame = clock["frame"]
    entries = [e for e in entries if isinstance(e, dict) and source_contract._finite_num(e.get("frame"))
               and isinstance(e.get("jammed"), list)] if isinstance(entries, list) else []
    if frame is None:
        return entries, None
    low, high = (hours * FRAMES_PER_HOUR for hours in JAM_REPEAT_HOURS)

    def abandoned(e: dict[str, Any]) -> bool:
        if clock["load"] is None or e.get("load") is None or clock["loaded_frame"] is None:
            return e["frame"] > frame
        return e["load"] != clock["load"] and e["frame"] > clock["loaded_frame"]

    entries = [e for e in entries if not abandoned(e)]
    prior = max((e for e in entries if low <= frame - e["frame"] <= high), key=lambda e: e["frame"], default=None)
    # 相隔太近的几次全留着：它们以后才可比，也不能顶掉现在这一条。
    return ([prior] if prior else []) + [e for e in entries if frame - e["frame"] < low], prior


def _remember(entries: list[dict[str, Any]], clock: dict[str, Any],
              jammed: list[dict[str, Any]], extra: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """记下本次读数。同一帧的两次合并，暂停时重跑不会抹掉堵过的地方。"""
    same = [spot for e in entries if e["frame"] == clock["frame"] for spot in e["jammed"]]
    merged = jammed + [spot for spot in same if spot not in jammed]
    return [e for e in entries if e["frame"] != clock["frame"]] + [
        {**{key: clock[key] for key in ("frame", "game_time", "load")}, "jammed": merged, **(extra or {})}]


def _previous_bottlenecks(entries: Any, clock: dict[str, Any], terms: dict[str, Any]) -> dict[str, Any] | None:
    """区分同次载入较早的真实读数、同帧重跑和其它载入。"""
    if clock["frame"] is None or clock["load"] is None or not isinstance(entries, list):
        return None
    return max((entry for entry in entries if isinstance(entry, dict) and entry.get("load") == clock["load"]
                and entry.get("jam_terms") == terms and source_contract._finite_num(entry.get("bottlenecks"))
                and source_contract._finite_num(entry.get("frame")) and entry["frame"] < clock["frame"]),
               key=lambda entry: entry["frame"], default=None)


def _unpowered(data: dict[str, Any]) -> int:
    """缺电建筑数，取法同施工停手线：城市事实分区读不到就数告警图标（图标缺了或没给全，覆盖检查另行拦）。"""
    count = (city_facts.sections(data).get("electricity") or {}).get("buildingsWithoutPower")
    if type(count) is int:
        return count
    return len({str(r.get("target")) for r in source_contract._notification_rows(data)
                if r.get("type") == "Electricity Notification"})


def _water_damage(data: dict[str, Any]) -> list[dict[str, Any]]:
    """被水淹的建筑：正在受损的和已经毁掉的。从受损到毁掉可能不到几分钟，两次采集之间就过去了，所以毁掉的也列。"""
    states = {"Water Damage": "受损", "Water Destroyed": "已毁"}
    return [{"prefab": (r.get("target") or {}).get("prefab"), "at": _xz({"position": r.get("location")}), "state": states[r["type"]]}
            for r in source_contract._notification_rows(data) if r.get("type") in states]


def _power_bottlenecks(data: dict[str, Any]) -> dict[str, Any] | None:
    """带电力瓶颈图标的线段，取自电力分区的全量清单，不受通知条数上限影响。图标比线段多时，多出的挂在瓶颈后方的用电建筑上。读不到记 None。"""
    edges = (city_facts.sections(data).get("electricity") or {}).get("bottleneckEdges") or {}
    found = (edges.get("items") or {}).get("items")
    if not isinstance(found, list):
        return None
    roads = {(r["entity"]["index"], r["entity"]["version"]): r
             for r in (data.get("roads") or {}).get("roads") or [] if r.get("entity")}
    segments = []
    for item in found:
        entity = item["entity"]
        road = roads.get((entity["index"], entity["version"])) or {}
        segments.append({"entity": entity, "prefab": item.get("prefab"), "middle": _xz(item),
                         "start": road.get("start"), "end": road.get("end"), "length": road.get("length")})
    counts = (data.get("notifications") or {}).get("countsByType")
    return {"icons": counts.get("Electricity Bottleneck Notification", 0) if isinstance(counts, dict) else None,
            "count": edges.get("count"), "segments": segments}


def _watch_text(watch: list[dict[str, Any]]) -> str:
    def place(row: dict[str, Any]) -> str:
        where = _xz(row)
        at = f" ({where[0]:.0f},{where[1]:.0f})" if where else ""
        return (f"{row.get('prefab') or row.get('kind')}{at} 排队 {row['vehiclesQueued']} 辆、"
                f"流畅度 {row['flowPercent']:g}%")

    last = watch[0]["previous_reading"]
    more = f"等 {len(watch)} 处" if len(watch) > 5 else ""
    return (f"待观察（本次未算红灯，也不算正常）：{'；'.join(map(place, watch[:5]))}{more}。"
            f"上一次可比读数在 {last['hours_ago']:g} 游戏小时前（{last['game_time'] or '游戏时间未读到'}），"
            f"同一处没堵；下一次还堵就算红灯。")


def _traffic_readings(data: Any, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """游戏自己报的瓶颈、死锁和长排队。没读到的项记 None，不当 0；abnormal 只凭读到的数。

    previous 是可比的上一次读数；它没记着同一处时，这次的低流畅长排队进 watch，不计数。
    jammed 是本次要记下来给下一次比的地点，队首没读到时为 None。
    """
    def block(holder: Any, name: str) -> dict[str, Any]:
        value = holder.get(name) if isinstance(holder, dict) else None
        return value if isinstance(value, dict) else {}

    def rows(value: Any) -> list[dict[str, Any]]:
        return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []

    def number(value: Any) -> Any:
        return value if source_contract._finite_num(value) else None

    def entity_id(entity: Any) -> tuple[Any, Any] | None:
        return (entity.get("index"), entity.get("version")) if isinstance(entity, dict) else None

    traffic, vehicles = block(data, "traffic"), block(data, "vehicles")
    bottlenecks, deadlocks = block(traffic, "bottlenecks"), block(vehicles, "deadlocks")
    places: list[dict[str, Any]] = []
    marked: set[tuple[Any, Any]] = set()
    for item in rows(bottlenecks.get("items")):
        marked.add(entity_id(item.get("owner")))
        places.append({"source": "bottleneck", "entity": item.get("owner"),
                       **{k: item.get(k) for k in ("kind", "prefab", "position", "lanes", "flowPercent")}})
    places += [{"source": "deadlock", **{k: item.get(k) for k in ("vehiclesInLoop", "vehiclesQueued", "locations")}}
               for item in rows(deadlocks.get("items"))]
    flows: dict[Any, Any] = {}
    node_flows: dict[Any, Any] = {}  # 路口节点号 -> 接入路段里最低的流畅度
    graph_roads = rows(block(data, "road_graph").get("roads"))
    for road in graph_roads + rows(traffic.get("worstRoads")):
        if number(road.get("flowPercent")) is not None:
            flows.setdefault(entity_id(road.get("road")), road["flowPercent"])
    for road in graph_roads:  # worstRoads 不带两端节点，路口只能从 road_graph 查
        flow = number(road.get("flowPercent"))
        if flow is None:
            continue
        for node in (road.get("startNode"), road.get("endNode")):
            if isinstance(node, int):
                node_flows[node] = min(flow, node_flows.get(node, flow))
    # 瓶颈和死锁现在就算堵；长排队落在这些地方不用再等第二次。
    hard = [{"kind": item.get("kind"), "entity": item.get("owner"), "position": item.get("position")}
            for item in rows(bottlenecks.get("items"))]
    hard += [{k: spot.get(k) for k in ("kind", "entity", "position")}
             for item in rows(deadlocks.get("items")) for spot in rows(item.get("locations"))]
    jammed_now = list(hard)
    watch: list[dict[str, Any]] = []
    long_queues: list[dict[str, Any]] = []
    low_flow: int | None = None
    unread = False  # 有长队查不到流畅度
    if isinstance(vehicles.get("queueHeads"), list):
        low_flow = 0
        for head in rows(vehicles["queueHeads"]):
            queued = number(head.get("vehiclesQueued"))
            if queued is None or queued < JAM_QUEUE_VEHICLES:
                continue
            where = block(head, "location")
            key = entity_id(where.get("entity"))
            kind, flow = where.get("kind"), None
            if kind == "road":
                flow = flows.get(key)
            elif kind == "junction" and key is not None:  # 节点表只记实体号，不带版本
                flow = node_flows.get(key[0])
            unread = unread or (flow is None and kind in ("road", "junction"))
            row = {**{k: where.get(k) for k in ("kind", "entity", "prefab", "position")},
                   "vehiclesQueued": queued, "flowPercent": flow}
            jammed = flow is not None and flow < JAM_FLOW_PERCENT
            spot = {k: where.get(k) for k in ("kind", "entity", "position")}
            if jammed or (flow is None and kind in ("road", "junction")):  # 没读到流畅度的，下次按堵过算
                jammed_now.append(spot)
            listed = key is None or key not in marked  # 瓶颈表里没有的长排队单独列出
            if listed:
                long_queues.append(row)
            if not jammed:
                continue
            identified = isinstance(spot["entity"], dict) or _xz(spot) is not None
            if previous is None or not identified or any(
                    _same_place(spot, seen) for seen in [*hard, *rows(previous["jammed"])]):
                low_flow += 1
                if listed:
                    places.append({"source": "low_flow_queue", **row})
            else:
                row["watch"] = True
                watch.append({**row, "previous_reading": {k: previous.get(k)
                                                          for k in ("frame", "game_time", "hours_ago")}})
        if unread and not low_flow:  # 一条超线的都没认出来，又有长队没读到流畅度：不能报 0
            low_flow = None
    counts = {"bottlenecks": number(bottlenecks.get("count")), "deadlocks": number(deadlocks.get("count")),
              "low_flow_queues": low_flow}
    return {"abnormal": any(counts.values()), **counts, "places": places,
            "long_queues_outside_bottlenecks": long_queues,
            **({"low_flow_watch": watch} if watch else {}),
            "jammed": jammed_now if isinstance(vehicles.get("queueHeads"), list) else None}


# 核对表里的结论 -> 处理方式；没写结论与“未核”相同。
MANUAL_CONCLUSIONS = {"已确认": "confirm", "异常": "abnormal", "未核": None, "": None}


def _stale_reading(basis: str, now: Any) -> str | None:
    """依据写的是桥读数时，时刻要写明，且不早于本份快照的游戏时间；抄上一轮的数会被认出来。快照没给游戏时间时不查。"""
    if "桥读数" not in basis or not (current := re.match(r"(\d{4})-(\d\d-\d\d \d\d:\d\d)", str(now or ""))):
        return None
    stamps = re.findall(r"桥读数\D{0,3}(\d\d-\d\d \d\d:\d\d)", basis)
    if len(stamps) < basis.count("桥读数"):
        return "桥读数没写时刻（写成“桥读数 月-日 时:分”）"
    year, at = int(current[1]), datetime.strptime(f"{current[1]}-{current[2]}", "%Y-%m-%d %H:%M")
    for stamp in stamps:
        try:
            read = datetime.strptime(f"{year}-{stamp}", "%Y-%m-%d %H:%M")
        except ValueError:
            return f"桥读数的时刻认不出：{stamp}"
        # 没写年份：比现在晚半年以上的是上一年的，早半年以上的是跨年后刚读的。
        ahead = (read - at).total_seconds() / 86400
        if -183 < ahead < 0 or ahead > 183:
            return f"桥读数是 {stamp} 的，早于本份快照 {current[2]}"
    return None


def _manual_file(doc: Any, *, save_id: str, revision: str | None,
                 now: Any = None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """解析逐项核对表，返回（指标 -> 记录，错误）。被拒的条目不进记录，对应指标保持盲区。"""
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return {}, ["MANUAL_FILE_INVALID"]
    if clean_id(doc.get("save_id")) != save_id:  # 不同存档的 revision 会重号，缺存档号也无法核对
        return {}, ["MANUAL_FILE_SAVE_ID_MISMATCH"]
    records: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for number, item in enumerate(doc["items"], start=1):
        token = str(item.get("metric") or "").strip() if isinstance(item, dict) else ""
        metric = token.partition(":")[0].strip()
        if not metric:
            errors.append(f"MANUAL_FILE_INVALID_ITEM:{number}")
            continue
        conclusion = str(item.get("conclusion") or "").strip()
        if conclusion not in MANUAL_CONCLUSIONS:
            errors.append(f"MANUAL_FILE_INVALID_CONCLUSION:{metric}:{conclusion}")
            continue
        verdict = MANUAL_CONCLUSIONS[conclusion]
        record = {"verdict": verdict, "tokens": [token]}
        if verdict:
            if revision is None or clean_id(item.get("revision")) != revision:
                errors.append(f"MANUAL_FILE_REVISION_MISMATCH:{metric}:file={item.get('revision')}:current={revision}")
                continue
            missing = [key for key in ("basis", "checked_by") if not str(item.get(key) or "").strip()]
            if type(item.get("proxy")) is not bool:
                missing.append("proxy")
            if missing:
                errors.append(f"MANUAL_FILE_MISSING_FIELD:{metric}:{','.join(missing)}")
                continue
            if stale := _stale_reading(str(item["basis"]), now):
                errors.append(f"MANUAL_FILE_STALE_READING:{metric}:{stale}")
                continue
            record.update(basis=str(item["basis"]).strip(), checked_by=str(item["checked_by"]).strip(),
                          proxy=item["proxy"])
        kept = records.setdefault(metric, record)
        if kept is not record:  # 同一指标可按缺口类别写多行，结论必须一致
            if kept["verdict"] != verdict:
                errors.append(f"MANUAL_FILE_CONFLICT:{metric}")
            else:
                kept["tokens"].append(token)
                if record.get("proxy"):
                    kept["proxy"] = True
    return records, errors


def _manual_file_filled(path: Path) -> bool:
    """目标文件里是否有填过的结论。认不出是空核对表的一律当有，宁可让人换文件名。"""
    if not path.exists():
        return False
    try:
        return any(str(item.get("conclusion") or "").strip() not in ("", "未核") for item in load_json(path)["items"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True


def _summary_outdated(summary: Any, out: str) -> str | None:
    """已有更新的快照、体检摘要还是上一轮的：这时出表，表头会印成旧的 revision，填完才被拒收。"""
    if not isinstance(summary, dict):
        return None
    for path in dict.fromkeys((Path(str(summary.get("input") or "")), Path(out).with_name("raw_latest.json"))):
        snapshot = load_json(str(path)) if path.is_file() else {}
        if not isinstance(snapshot, dict) or any(snapshot.get(key) != summary.get(key) for key in ("save_id", "synthetic")):
            continue
        ours, theirs = str(summary.get("revision")), str(snapshot.get("revision"))
        if ours.isdigit() and theirs.isdigit() and int(theirs) > int(ours):
            return f"{out} 是 revision {ours} 的体检，{path} 已经是 {theirs}：先用新快照跑一次 full 体检，再出核对表"
    return None


def manual_check_template(summary: Any) -> dict[str, Any]:
    """从本轮体检结果列出仍盲的项；结论一律“未核”，依据、核对人和是否代核留给核对的人填。"""
    if not isinstance(summary, dict) or summary.get("pipeline_ok") is not True:
        raise ValueError("体检结果没有跑完整（pipeline_ok 不为 true），先解决采数问题再生成核对表")
    revision = summary.get("revision")
    return {
        "save_id": summary.get("save_id"), "revision": revision,
        "note": "conclusion 填 已确认/异常/未核；填了结论就要写 basis、checked_by，proxy 填 true（代核）或 false。"
                "凭桥读数代核的，basis 写成“桥读数 月-日 时:分：数字”，时刻不早于本份快照。"
                "异常项要指明缺哪类服务时，metric 写成 METRIC:类别。",
        "items": [{"metric": o.get("metric"), "domain": o.get("domain"),
                   "manual_check_hint": o.get("manual_check_hint"), "conclusion": "未核", "basis": "",
                   "checked_by": "", "revision": revision, "proxy": None}
                  for o in summary.get("observability") or [] if o.get("status") == source_contract.UNOBSERVABLE],
    }


def _count_items(res: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "issues" in res and isinstance(res["issues"], list):
        out["issues_total"] = len(res["issues"])
    if isinstance(res.get("priorities"), list):
        out["priorities_total"] = len(res["priorities"])
    if isinstance(res.get("summary"), dict):
        s = res["summary"]
        for k in ("issues_total", "candidates_found", "terrace_candidates_found", "priorities_total",
                  "by_severity", "bad_company_clusters", "imports_high"):
            if k in s:
                out[k] = s[k]
    # Never fabricate issues_total=0: absence of an issue counter is not a healthy count.
    obs = res.get("observability")
    if isinstance(obs, list):
        out["unobservable_count"] = len(obs)
        out["unobservable_metrics"] = [o.get("metric") for o in obs if isinstance(o, dict)]
    return out


def _write_detail(out_dir: Path, step: str, payload: Any, identity: dict[str, Any]) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / STEP_FILES.get(step, f"audit_{step}.json")
    dump_json(with_identity(payload, identity), str(p))
    return str(p)


def _base_result(*, suite: str, input_label: str, identity: dict[str, Any], city: str | None,
                 status: str, ok: bool, pipeline_ok: bool, city_health_ok: bool,
                 build_allowed: bool, error: str | None = None,
                 identity_errors: list[str] | None = None, identity_ok: bool = True,
                 steps: dict[str, Any] | None = None, observability: list[dict[str, Any]] | None = None,
                 needs_user_confirmation: bool = False, mode: str | None = None,
                 mode_source: str | None = None, health_blockers: list[str] | None = None,
                 build_blockers: list[str] | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schema_version": 3,
        "generated_at": now_iso(),
        "profile": suite,
        "input": input_label,
        "city": identity.get("city"),
        "save_id": identity.get("save_id"),
        "run_id": identity.get("run_id"),
        "synthetic": identity.get("synthetic"),
        "revision": identity.get("revision"),
        "population": None,
        "identity": identity,
        "identity_ok": identity_ok,
        "identity_errors": identity_errors or [],
        "profile_revision_policy": PROFILE_REVISION_POLICY,
        "audit_scope": suite,
        "sample_or_full": "sample",
        "coverage_scope": None,
        "coverage_complete": False,
        "coverage_status": None,
        "manual_confirmed_metrics": [],
        "manual_clearance_errors": [],
        "manual_clearance_ok": True,
        "mode": mode,
        "mode_source": mode_source,
        "needs_user_confirmation": needs_user_confirmation,
        "ok": bool(ok),
        "pipeline_ok": bool(pipeline_ok),
        "city_health_ok": None if city_health_ok is None else bool(city_health_ok),
        "build_allowed": bool(build_allowed),
        "status": status,
        "health_blockers": health_blockers or [],
        "build_blockers": build_blockers or [],
        "steps": steps or {},
        "observability": observability or [],
        **gap_fill.empty(),
    }
    if error:
        out["error"] = error
    extra_summary: Any = None
    if extra:
        extra_summary = extra.get("summary")
        out.update(extra)
    summary: dict[str, Any] = {
        "steps_total": len(out["steps"]),
        "steps_ok": sum(1 for st in out["steps"].values() if isinstance(st, dict) and st.get("ok")),
        "by_status": {},
        "unobservable_metrics": len(out["observability"]),
        "matrix": source_contract.matrix_summary(),
        "pipeline_ok": bool(pipeline_ok),
        "city_health_ok": out["city_health_ok"],
        "build_allowed": bool(build_allowed),
        "gap_fill_allowed": out["gap_fill_allowed"],
        "traffic_fix_allowed": out["traffic_fix_allowed"],
        "identity_ok": bool(identity_ok),
        "audit_scope": out.get("audit_scope"),
        "sample_or_full": out.get("sample_or_full"),
        "coverage_scope": out.get("coverage_scope"),
        "coverage_complete": out.get("coverage_complete"),
        "coverage_status": out.get("coverage_status"),
        "revision": out.get("revision"),
    }
    for st in out["steps"].values():
        if isinstance(st, dict):
            status_key = str(st.get("status", "UNKNOWN"))
            summary["by_status"][status_key] = summary["by_status"].get(status_key, 0) + 1
    if isinstance(extra_summary, dict):
        summary.update(extra_summary)
    out["summary"] = summary
    return out


def _bridge_offline_result(*, suite: str, input_label: str, identity: dict[str, Any]) -> dict[str, Any]:
    obs = [{
        "metric": "bridge_connectivity",
        "domain": "runtime",
        "classification": "blind",
        "status": source_contract.UNOBSERVABLE,
        "manual_check_hint": BRIDGE_HINT,
    }]
    steps = {
        "bridge": {
            "ok": False, "pipeline_ok": False, "status": "BRIDGE_OFFLINE",
            "build_allowed": False, "error": BRIDGE_HINT,
            "stale_data_rejected": True, "reused_old_data": False,
            "duration_ms": 0.0,
        }
    }
    res = _base_result(
        suite=suite, input_label=input_label, identity=identity, city=identity.get("city"),
        status="BRIDGE_OFFLINE", ok=False, pipeline_ok=False, city_health_ok=False, build_allowed=False,
        error=BRIDGE_HINT, steps=steps, observability=obs,
        health_blockers=["BRIDGE_OFFLINE"], build_blockers=["BRIDGE_OFFLINE", "UNOBSERVABLE_MANUAL_CHECK"],
        extra={
            "bridge_offline": True, "stale_data_rejected": True, "reused_old_data": False,
            "manual_check_hint": BRIDGE_HINT,
            "allowed_actions": ["human_screenshot_consult_only"],
            "forbidden_actions": ["build", "write_timeseries", "reuse_old_snapshot", "reuse_old_profile",
                                  "reuse_old_map_receipt", "reuse_old_decisions"],
        })
    return res


def run(*, previous_summary: str | Path | None = None, **options: Any) -> dict[str, Any]:
    """跑一次体检。previous_summary 是上一份总索引（默认 out_dir 里的 audit_summary.json）。

    结果带着读数记录往下传，写回同一个文件即可；提前退出的结果也原样带上，不冲掉记录。
    """
    history = _traffic_history(Path(previous_summary or
                                    Path(options.get("out_dir", DEFAULT_OUT_DIR)) / DEFAULT_SUMMARY.name))
    result = _run(history=history, **options)
    result.setdefault("traffic_history", history)
    return result


def _run(*, history: dict[str, Any], data: dict[str, Any], suite: str = "full", mode_arg: str | None = None,
        state_profile: str | Path = DEFAULT_PROFILE, city: str | None = None,
        timeseries: str | Path = DEFAULT_TIMESERIES, out_dir: str | Path = DEFAULT_OUT_DIR,
        input_label: str = "stdin", save_id: str | None = None, run_id: str | None = None,
        synthetic: bool | str | None = False, bridge_offline: bool = False,
        manual_confirmed_metrics: Any = None, manual_abnormal_metrics: Any = None,
        manual_check_file: Any = None, revision: str | None = None,
        approval: str | Path | None = None, plans_dir: str | Path | None = None) -> dict[str, Any]:
    if suite not in SUITES:
        raise ValueError(f"unknown suite/profile '{suite}'; choices {list(SUITES)}")

    if synthetic is None:
        syn_parsed: bool | None = False
        syn_invalid = False
    else:
        syn_parsed = parse_bool(synthetic)
        syn_invalid = syn_parsed is None
    req_run_id = clean_id(run_id)
    req_revision = clean_id(revision)
    eff_save_id = clean_id(save_id)
    if syn_invalid:
        identity = {"city": city, "save_id": eff_save_id, "run_id": req_run_id,
                    "synthetic": None, "revision": req_revision}
        return _base_result(
            suite=suite, input_label=input_label, identity=identity, city=city,
            status="IDENTITY_MISMATCH", ok=False, pipeline_ok=False, city_health_ok=False,
            build_allowed=False, identity_ok=False, identity_errors=["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"],
            error=f"IDENTITY_MISMATCH: 非法 synthetic={synthetic!r}，必须为显式 true/false（禁止 parse None→false）。",
            health_blockers=["IDENTITY_MISMATCH"], build_blockers=["IDENTITY_MISMATCH"])
    syn = bool(syn_parsed)

    if not eff_save_id:
        identity = {"city": city, "save_id": None, "run_id": req_run_id,
                    "synthetic": syn, "revision": req_revision}
        res = _base_result(
            suite=suite, input_label=input_label, identity=identity, city=city,
            status="IDENTITY_REQUIRED", ok=False, pipeline_ok=False, city_health_ok=False,
            build_allowed=False, identity_ok=False, identity_errors=["MISSING_SAVE_ID"],
            error="IDENTITY_REQUIRED: 必须显式提供 --save-id；demo 还需显式 --synthetic true，禁止按城市名复用画像/时序。",
            health_blockers=["IDENTITY_REQUIRED"], build_blockers=["IDENTITY_REQUIRED"])
        return res

    source_aligned = source_contract.is_source_aligned(data)
    offline = bridge_offline or (isinstance(data, dict) and (
        str(data.get("status") or "").upper() == "BRIDGE_OFFLINE" or data.get("bridge_offline") is True))
    if suite == "full" and not syn and source_aligned and not offline:
        # Formal live snapshots must be bound when captured, before any CLI comparison.
        snapshot_identity = identity_of(data, city=city)
        missing = validate_identity(snapshot_identity, require_revision=True)
        invalid = []
        for key in ("save_id", "run_id"):
            value = data.get(key)
            if value is not None and (not isinstance(value, (str, int)) or isinstance(value, bool)):
                invalid.append(f"INVALID_{key.upper()}")
        if data.get("synthetic") is not None and type(data["synthetic"]) is not bool:
            invalid.append("INVALID_SYNTHETIC")
        raw_revision = snapshot_identity["revision"]
        if raw_revision is not None and not (raw_revision.isascii() and raw_revision.isdecimal()
                                                and raw_revision.strip("0")):
            invalid.append("INVALID_REVISION")
        if missing or invalid:
            status = "IDENTITY_MISMATCH" if invalid else "IDENTITY_REQUIRED"
            errors = invalid + missing
            return _base_result(
                suite=suite, input_label=input_label, identity=snapshot_identity, city=city,
                status=status, ok=False, pipeline_ok=False, city_health_ok=False,
                build_allowed=False, identity_ok=False, identity_errors=errors,
                error=f"{status}: 正式全城体检要求原快照保存有效的 save_id/run_id/synthetic/revision。",
                health_blockers=[status], build_blockers=[status, *errors])

    # Input snapshot top-level / identity metadata must agree with CLI arguments.
    input_errors: list[str] = []
    input_details: list[str] = []

    def _input_issue(code: str, detail: str) -> None:
        if code not in input_errors:
            input_errors.append(code)
        input_details.append(f"{code}: {detail}")

    for label, val in raw_identity_values(data, "save_id"):
        v = clean_id(val)
        if v and v != eff_save_id:
            _input_issue("SAVE_ID_MISMATCH", f"{label}={v!r} != CLI save_id={eff_save_id!r}")
    resolved_run = req_run_id
    for label, val in raw_identity_values(data, "run_id"):
        v = clean_id(val)
        if not v:
            continue
        if req_run_id is not None:
            if v != req_run_id:
                _input_issue("RUN_ID_MISMATCH", f"{label}={v!r} != CLI run_id={req_run_id!r}")
        elif resolved_run is None:
            resolved_run = v
        elif resolved_run != v:
            _input_issue("RUN_ID_MISMATCH", f"{label}={v!r} != 已解析 run_id={resolved_run!r}")
    # The snapshot binds the output run, while only the CLI option selects a history slice.
    explicit_run_filter = req_run_id
    eff_run_id = resolved_run if suite == "full" else (resolved_run or _auto_run_id())
    for label, val in raw_identity_values(data, "synthetic"):
        parsed = parse_bool(val)
        if parsed is None:
            _input_issue("INVALID_SYNTHETIC", f"{label}={val!r} 不是明确布尔值")
        elif parsed != syn:
            _input_issue("SYNTHETIC_MISMATCH", f"{label}={parsed} != CLI synthetic={syn}")
    resolved_rev = req_revision
    for label, val in raw_identity_values(data, "revision"):
        v = clean_id(val)
        if not v:
            continue
        if req_revision is not None:
            if v != req_revision:
                _input_issue("REVISION_MISMATCH", f"{label}={v!r} != CLI revision={req_revision!r}")
        elif resolved_rev is None:
            resolved_rev = v
        elif resolved_rev != v:
            _input_issue("REVISION_MISMATCH", f"{label}={v!r} != 已解析 revision={resolved_rev!r}")
    if req_revision is not None:
        resolved_rev = req_revision
    eff_revision = resolved_rev
    identity = {"city": city, "save_id": eff_save_id, "run_id": eff_run_id,
                "synthetic": syn, "revision": eff_revision}
    if input_errors:
        codes = ["IDENTITY_MISMATCH", *input_errors]
        return _base_result(
            suite=suite, input_label=input_label, identity=identity, city=city,
            status="IDENTITY_MISMATCH", ok=False, pipeline_ok=False, city_health_ok=False,
            build_allowed=False, identity_ok=False, identity_errors=codes,
            error="IDENTITY_MISMATCH: " + "; ".join(input_details),
            health_blockers=["IDENTITY_MISMATCH"], build_blockers=["IDENTITY_MISMATCH"])

    # Explicit per-metric manual clearances (never implicit for synthetic data and never
    # a wildcard). Unknown / non-blind IDs are recorded and fail closed later.
    manual_tokens, manual_errors_pre = _metric_tokens(manual_confirmed_metrics)
    abnormal_raw, abnormal_errors = _metric_tokens(manual_abnormal_metrics)
    records: dict[str, dict[str, Any]] = {}
    if manual_check_file is not None:
        records, file_errors = _manual_file(manual_check_file, save_id=eff_save_id, revision=eff_revision,
                                            now=_clock(data)["game_time"])
        cli_confirmed = set(manual_tokens)
        cli_abnormal = {tok.partition(":")[0].strip() for tok in abnormal_raw}
        for metric, record in records.items():
            verdict = record["verdict"]
            if (metric in cli_confirmed and verdict != "confirm") or (metric in cli_abnormal and verdict != "abnormal"):
                file_errors.append(f"MANUAL_FILE_CLI_CONFLICT:{metric}")
            if verdict == "confirm":
                manual_tokens = list(dict.fromkeys([*manual_tokens, metric]))
            elif verdict == "abnormal":
                abnormal_raw = list(dict.fromkeys([*abnormal_raw, *record["tokens"]]))
        manual_errors_pre += file_errors
    manual_set = set(manual_tokens)
    abnormal: dict[str, list[str]] = {}  # 指标 -> 登记的缺口类别，没写类别的为空串
    for tok in abnormal_raw:
        metric, colon, category = (part.strip() for part in tok.partition(":"))
        if colon and not category:
            abnormal_errors.append(f"INVALID_BLIND_METRIC:{tok}")
        else:
            abnormal.setdefault(metric, []).append(category)
    abnormal_tokens = list(abnormal)
    manual_errors_pre += abnormal_errors
    manual_errors_pre += [f"CONFIRMED_AND_ABNORMAL:{tok}" for tok in abnormal_tokens if tok in manual_set]
    if "game_economy_mode_unlock_all" in abnormal_tokens:  # 经济模式没有“异常”一说，只能锁定
        abnormal_tokens.remove("game_economy_mode_unlock_all")
        manual_errors_pre.append("MODE_MUST_BE_LOCKED:game_economy_mode_unlock_all")
    manual_confirmed_at = now_iso()
    clock = _clock(data)
    history_key = f"{eff_save_id}|{'synthetic' if syn else 'live'}"  # 演练数据和正式数据各记各的
    kept, previous = _comparable(history.get(history_key), clock)
    if previous:
        previous = {**previous, "hours_ago": round((clock["frame"] - previous["frame"]) / FRAMES_PER_HOUR, 1)}
    jam = _traffic_readings(data, previous)
    jammed_now = jam.pop("jammed")
    tolerated = jam_tolerance.find(eff_save_id, syn, approval, plans_dir)  # 没有批准文件写容许条件时为 None
    tolerance = tolerated["tolerance"] if tolerated else None
    tolerance_terms = jam_tolerance.terms(tolerance) if tolerance else None
    prior_count = (_previous_bottlenecks(history.get(history_key), clock, tolerance_terms)
                   if tolerance_terms else None)
    watch = jam.get("low_flow_watch") or []
    watch_text = _watch_text(watch) if watch else None
    jam_text = "快照读数超线（" + "，".join(
        f"{name} {'未读到' if jam[key] is None else jam[key]}" for key, name in (
            ("bottlenecks", "瓶颈"), ("deadlocks", "死锁"),
            ("low_flow_queues", f"流畅度低于 {JAM_FLOW_PERCENT}% 且排队不少于 {JAM_QUEUE_VEHICLES} 辆的路段"))) + "）"
    if watch:
        jam_text += f"；另有 {len(watch)} 处低流畅长排队待观察"

    # BRIDGE_OFFLINE is evaluated before any old profile/timeseries/snapshot is consumed.
    if offline:
        return _bridge_offline_result(suite=suite, input_label=input_label, identity=identity)

    if suite == "full":
        missing_current = validate_identity(identity, require_revision=True)
        if missing_current:
            return _base_result(
                suite=suite, input_label=input_label, identity=identity, city=city,
                status="IDENTITY_REQUIRED", ok=False, pipeline_ok=False, city_health_ok=False,
                build_allowed=False, identity_ok=False, identity_errors=missing_current,
                error="IDENTITY_REQUIRED: 全城体检需要快照或 CLI 提供当前 run_id 与 revision。",
                health_blockers=["IDENTITY_REQUIRED"], build_blockers=["IDENTITY_REQUIRED", *missing_current])

    # Profile identity preflight: an existing entry for this save_id must carry the same
    # save_id + synthetic namespace. Same city name with another save_id is never reused.
    profile_data = load_profile(state_profile)
    profiles = profile_data.get("profiles") or {}
    candidate_key = None
    candidate = None
    if eff_save_id in profiles and isinstance(profiles.get(eff_save_id), dict):
        candidate_key, candidate = eff_save_id, profiles[eff_save_id]
    else:
        for k, v in profiles.items():
            if isinstance(v, dict) and clean_id(v.get("save_id")) == eff_save_id:
                candidate_key, candidate = k, v
                break
    if candidate is not None:
        cand_sid = clean_id(candidate.get("save_id"))
        cand_syn = parse_bool(candidate.get("synthetic"))
        reason = None
        cand_conflicts = _raw_identity_conflict_errors(candidate, identity_of(candidate))
        if cand_conflicts:
            reason = "IDENTITY_MISMATCH: profile 顶层/identity 冲突: " + "; ".join(cand_conflicts)
        if cand_sid != eff_save_id:
            reason = f"IDENTITY_MISMATCH: profile save_id={cand_sid!r} != requested {eff_save_id!r}"
        elif cand_syn is None:
            reason = "IDENTITY_MISMATCH: profile missing synthetic flag"
        elif cand_syn != syn:
            reason = f"IDENTITY_MISMATCH: profile synthetic={cand_syn} != requested {syn}"
        if reason:
            res = _base_result(
                suite=suite, input_label=input_label, identity=identity, city=city or candidate.get("city"),
                status="IDENTITY_MISMATCH", ok=False, pipeline_ok=False, city_health_ok=False,
                build_allowed=False, identity_ok=False, identity_errors=["PROFILE_IDENTITY_MISMATCH"],
                error=reason, health_blockers=["IDENTITY_MISMATCH"],
                build_blockers=["IDENTITY_MISMATCH"])
            return res
    # Economy-mode profile is persistent across save revisions; profile.revision only
    # records the latest confirmation and is never forced onto the current audit run.
    profile_revision_recorded = clean_id(candidate.get("revision")) if isinstance(candidate, dict) else None
    policy_warnings: list[dict[str, Any]] = []
    profile_revision_warning: str | None = None
    if profile_revision_recorded and eff_revision and profile_revision_recorded != eff_revision:
        profile_revision_warning = (
            f"PROFILE_REVISION_DIFFERS: profile.revision={profile_revision_recorded!r} "
            f"current={eff_revision!r} (allowed: economy_mode profile reuses across revisions)"
        )
        policy_warnings.append({
            "code": "PROFILE_REVISION_DIFFERS",
            "source": "profile",
            "profile_revision": profile_revision_recorded,
            "current_revision": eff_revision,
            "message": profile_revision_warning,
        })

    out_dir = Path(out_dir)
    steps_plan = SUITES[suite]
    steps: dict[str, dict[str, Any]] = {}
    all_obs: dict[str, dict[str, Any]] = {}
    gap_sources: list[dict[str, Any]] = []
    gap_diagnostics: list[str] = []
    gap_cash: float | None = None
    zoning_land: dict[str, Any] | None = None
    empty_lines: list[str] | None = None
    idle_lines: list[str] | None = None
    nothing_to_forecast = False
    identity_errors: list[str] = []
    mode: str | None = None
    mode_source: str | None = None
    needs_confirm = False
    schema_ok = False
    coverage_scope = "unknown"
    coverage_complete = False
    coverage_status = "UNKNOWN"
    full_coverage = False
    explicit_geometry_review = _payload_geometry_review(data) or (isinstance(data, dict) and any(
        _payload_geometry_review(data.get(key)) for key in ("roads", "road_graph", "traffic")))
    geometry_manual_review = ((source_aligned and not source_contract.road_geometry_observed(data))
                              or explicit_geometry_review)
    road_geometry_not_applicable = False
    road_geometry_input = data

    def maybe_manual_clear(e: dict[str, Any]) -> dict[str, Any]:
        metric = e.get("metric")
        if e.get("status") != source_contract.UNOBSERVABLE:
            return e
        if metric == TRAFFIC_METRIC and jam["abnormal"] and metric not in abnormal_tokens:
            # 快照已经说明在堵，人工“已确认”盖不过读数。
            e.update(status="MANUAL_ABNORMAL", confirmed_by="snapshot_reading", confirmed_at=manual_confirmed_at,
                     detail=jam_text)
            return e
        if metric in manual_set:
            verdict = "confirm"
            e.update(status="MANUAL_CONFIRMED", confirmed_by="cli_manual", confirmed_at=manual_confirmed_at,
                     manual_cleared_from=source_contract.UNOBSERVABLE)
        elif metric in abnormal_tokens:
            verdict = "abnormal"
            e.update(status="MANUAL_ABNORMAL", confirmed_by="cli_manual", confirmed_at=manual_confirmed_at)
        else:
            return e
        record = records.get(str(metric))
        if record and record["verdict"] == verdict:
            e.update(confirmed_by="manual_file",
                     **{key: record[key] for key in ("basis", "checked_by", "proxy")})
        return e

    bridge_readings = city_facts.observe(data)
    not_applicable: dict[str, str] = {}
    no_residents = undeveloped = False
    bootstrap_requirements: list[str] = []

    def add_obs(entries: Any) -> None:
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict) and e.get("metric"):
                    if e.get("status") == source_contract.UNOBSERVABLE and e["metric"] in not_applicable:
                        all_obs[str(e["metric"])] = {
                            "metric": e["metric"], "domain": e.get("domain"), "status": "NOT_APPLICABLE",
                            "detail": f"全城覆盖核验通过，{not_applicable[e['metric']]}。"}
                        continue
                    add_e = city_facts.apply_observation(
                        maybe_manual_clear(e), bridge_readings, source_contract.UNOBSERVABLE)
                    all_obs[str(add_e["metric"])] = add_e

    def run_step(step: str) -> None:
        nonlocal mode, mode_source, needs_confirm, schema_ok
        nonlocal coverage_scope, coverage_complete, coverage_status, full_coverage, geometry_manual_review
        nonlocal road_geometry_not_applicable, road_geometry_input
        nonlocal not_applicable, no_residents, undeveloped, bootstrap_requirements
        nonlocal gap_cash, zoning_land, empty_lines, idle_lines, nothing_to_forecast
        t0 = time.perf_counter()
        entry: dict[str, Any] = {"ok": False, "status": "ERROR"}

        def finish(payload: Any, summary_extra: dict[str, Any] | None = None) -> None:
            p = _write_detail(out_dir, step, payload, identity)
            entry["output"] = p
            entry["duration_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if summary_extra:
                entry.update(summary_extra)
            steps[step] = entry

        try:
            if step == "schema":
                res = _validate_schema_scoped(data)
                coverage_scope, coverage_complete, coverage_status = _coverage_from_schema(res)
                schema_ok = bool(res.get("ok"))
                full_coverage = bool(
                    schema_ok and coverage_scope == "full" and coverage_complete is True
                    and str(coverage_status).upper() not in ("LEGACY_UNVERIFIED", "COVERAGE_INCOMPLETE"))
                if suite == "full" and full_coverage and source_aligned:
                    not_applicable = source_contract.not_applicable_metrics(data)
                    no_residents = source_contract.has_no_residents(data)
                    undeveloped = source_contract.is_undeveloped(data)
                if (suite == "full" and full_coverage and source_aligned and not explicit_geometry_review
                        and _verified_empty_road_network(data, res)):
                    road_geometry_not_applicable = True
                    geometry_manual_review = False
                    # The normalized view labels source geometry as endpoints-only by default.
                    # With no existing edges these two defaults do not describe any geometry.
                    road_geometry_input = source_contract.normalize_snapshot(data)
                    road_geometry_input.pop("geometry_fidelity", None)
                    road_geometry_input.pop("road_centerline_geometry", None)
                entry.update({"ok": schema_ok, "pipeline_ok": True,
                              "status": "OK" if schema_ok else "SCHEMA_ERROR",
                              "coverage_scope": coverage_scope,
                              "coverage_complete": coverage_complete,
                              "coverage_status": coverage_status,
                              "full_coverage": full_coverage,
                              "schema_kind": res.get("schema_kind"), "errors": res.get("errors", []),
                              "warnings": res.get("warnings", [])})
                if res.get("source_blocks"):
                    entry["source_blocks"] = len(res["source_blocks"])
                finish(res)
                return
            if step == "mode":
                res = detect_game_mode.detect(data, city=city, confirm=mode_arg, profile_path=state_profile,
                                              save=False, save_id=eff_save_id, run_id=eff_run_id,
                                              synthetic=syn, revision=eff_revision)
                status = res.get("status") or ("OK" if res.get("economy_mode") else source_contract.UNOBSERVABLE)
                if str(status).startswith("IDENTITY_"):
                    entry.update({"ok": False, "pipeline_ok": False, "status": status,
                                  "error": res.get("error"), "identity_errors": res.get("identity_errors", [])})
                    for code in res.get("identity_errors", []) or [status]:
                        if code not in identity_errors:
                            identity_errors.append(str(code))
                    mode = None
                    mode_source = None
                    finish(res)
                    return
                mode = res.get("economy_mode")
                mode_source = "cli" if mode_arg else (res.get("layer") or None)
                needs_confirm = bool(res.get("needs_user_confirmation"))
                entry.update({"ok": True, "pipeline_ok": True, "status": status,
                              "economy_mode": mode, "unlock_all": res.get("unlock_all"),
                              "layer": res.get("layer"), "needs_user_confirmation": needs_confirm,
                              "save_id": res.get("save_id"), "run_id": res.get("run_id"),
                              "synthetic": res.get("synthetic"), "revision": res.get("revision")})
                if mode in ("finite", "unlimited") and res.get("unlock_all") is None:
                    res["unlock_all_status"] = source_contract.UNOBSERVABLE
                    entry["unlock_all_status"] = res["unlock_all_status"]
                    entry["unlock_all_manual_check_hint"] = res.get("manual_check_hint")
                elif res.get("manual_check_hint"):
                    entry["manual_check_hint"] = res["manual_check_hint"]
                if status == source_contract.UNOBSERVABLE:
                    all_obs["game_economy_mode_unlock_all"] = maybe_manual_clear({
                        "metric": "game_economy_mode_unlock_all", "domain": "基础", "classification": "blind",
                        "status": source_contract.UNOBSERVABLE, "manual_check_hint": res.get("manual_check_hint")})
                finish(res)
                return

            if step in MODE_REQUIRED and not mode:
                entry.update({"ok": False, "pipeline_ok": False, "status": "NEEDS_MODE_CONFIRMATION",
                              "error": "economy mode not confirmed; run detect_game_mode.py --confirm ... with matching --save-id"})
                finish({"ok": False, "status": "NEEDS_MODE_CONFIRMATION"})
                return

            if step == "buildable":
                res = find_buildable_zone.find_buildable(data)
                if res.get("status") == "NO_DATA":  # 没有地形就没有选址依据，按流水线错误处理
                    entry.update({"ok": False, "pipeline_ok": False, "status": "ERROR", "error": res["error"]})
                    finish(res)
                    return
            elif step == "road_hierarchy":
                # 治堵单要逐处点名，默认只留 40 条会漏掉位置。
                res = audit_road_hierarchy.audit(road_geometry_input, max_issues=400)
            elif step == "service_coverage":
                res = check_service_coverage.check(data)
                policy_warnings.extend({"code": "SERVICE_COVERAGE_DOWNGRADED", "source": step, "message": note}
                                       for note in res["summary"].get("proxy_downgrades") or [])
            elif step == "city_growth":
                res = city_growth_check.check(data, mode=str(mode), mode_source=str(mode_source or "run_audit"))
            elif step == "multimodal_transit":
                load = record_metrics.line_load_now(data, timeseries, save_id=eff_save_id, synthetic=syn)
                res = audit_multimodal_transit.audit(
                    road_geometry_input, empty_lines=audit_multimodal_transit.empty_lines(data, load),
                    idle_lines=audit_multimodal_transit.lines_without_vehicles(data, load))
            elif step == "city_systems":
                growth = steps.get("city_growth", {})
                growth_critical = (growth.get("health_findings") or {}).get("critical", [])
                # Growth checks current source delivery before its capacity thresholds.
                # Systems suppresses only that same current-delivery alert, if present.
                growth_reported_electricity = growth.get("ok") is True and any(
                    finding.get("code") == "UTILITY_ELECTRICITY_CRITICAL" for finding in growth_critical)
                res = audit_city_systems.audit(road_geometry_input, mode=str(mode),
                                               mode_source=str(mode_source or "run_audit"),
                                               city_log=REPO_ROOT / "logs" / "city-log.md",
                                               road_geometry_not_applicable=road_geometry_not_applicable,
                                               report_current_electricity=not growth_reported_electricity)
            elif step == "forecast":
                series: list[dict[str, Any]] = []
                filtered_foreign = 0
                filtered_run = 0
                old_basis = 0
                basis = record_metrics.basis_of(data)
                series_issues: list[str] = []
                runs_seen: set[str] = set()
                runs_used: set[str] = set()
                ts = Path(timeseries)
                if ts.is_file():
                    for lineno, line in enumerate(ts.read_text(encoding="utf-8").splitlines(), start=1):
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except Exception as exc:
                            series_issues.append(f"TIMESERIES_MALFORMED:line={lineno}:{type(exc).__name__}")
                            continue
                        if not isinstance(obj, dict):
                            series_issues.append(f"TIMESERIES_NOT_OBJECT:line={lineno}")
                            continue
                        ident = identity_of(obj)
                        raw_conflicts = _raw_identity_conflict_errors(obj, ident)
                        if raw_conflicts:
                            series_issues.append(
                                f"TIMESERIES_IDENTITY_MISMATCH:line={lineno}:"
                                f"top/identity conflict: {'; '.join(raw_conflicts)}")
                            continue
                        missing = validate_identity(ident, require_revision=True)
                        if missing:
                            series_issues.append(
                                f"TIMESERIES_IDENTITY_UNKNOWN:line={lineno}:{','.join(missing)}")
                            continue
                        if ident.get("save_id") != eff_save_id or ident.get("synthetic") != syn:
                            filtered_foreign += 1
                            series_issues.append(
                                f"TIMESERIES_IDENTITY_MISMATCH:line={lineno}:"
                                f"save_id={ident.get('save_id')!r}:synthetic={ident.get('synthetic')!r}")
                            continue
                        if eff_revision is None:
                            if "MISSING_REVISION" not in series_issues:
                                series_issues.append("MISSING_REVISION")
                            continue
                        if ident.get("revision") != eff_revision:
                            filtered_foreign += 1
                            series_issues.append(
                                f"TIMESERIES_IDENTITY_MISMATCH:line={lineno}:"
                                f"revision={ident.get('revision')!r} != {eff_revision!r}")
                            continue
                        # Explicit run_id strictly filters to that run's history; only an
                        # omitted run_id allows same-save multi-run history to participate.
                        runs_seen.add(str(ident.get("run_id")))
                        if explicit_run_filter and ident.get("run_id") != explicit_run_filter:
                            filtered_run += 1
                            continue
                        if obj.get("basis") not in (None, basis):
                            old_basis += 1  # 对表前后口径不同，重新登记后由 record_metrics 归档
                            continue
                        runs_used.add(str(ident.get("run_id")))
                        series.append(obj)
                if series_issues:
                    res = forecast_trends.identity_blocked(
                        series_issues, revision=eff_revision, run_id=explicit_run_filter)
                else:
                    res = forecast_trends.forecast(
                        series, save_id=eff_save_id, run_id=explicit_run_filter,
                        synthetic=syn, revision=eff_revision, strict_identity=True, mode=mode)
                for issue in res.get("identity_errors") or []:
                    if issue not in identity_errors:
                        identity_errors.append(str(issue))
                res["series_stats"] = {
                    "file": str(ts), "total_used": res.get("samples", 0),
                    "filtered_foreign_save_or_synthetic": filtered_foreign,
                    "filtered_other_run": filtered_run,
                    "filtered_old_basis": old_basis,
                    "identity_errors": series_issues,
                    "run_id_filter_applied": bool(explicit_run_filter),
                    "run_id_filter": explicit_run_filter,
                    "runs_in_series": sorted(runs_used) if not series_issues else [],
                    "runs_seen_in_file": sorted(runs_seen),
                }
                fc_sum = res.get("summary") or {}
                fc_status = str(res.get("status") or "OK")
                fc_health = bool(res.get("health_ok", res.get("ok", False)))
                if fc_status == "NO_DATA" and full_coverage and source_aligned and not series_issues:
                    unrecorded = _unrecorded_metrics(data, mode)
                    if unrecorded:
                        entry["next"] = (f"快照里有可登记的指标（{'、'.join(unrecorded)}），先运行 "
                                         "record_metrics.py --input <本轮快照> 再体检")
                    elif not filtered_run and not old_basis:  # 别轮已有登记时不豁免
                        nothing_to_forecast = True
                        if no_residents:
                            fc_status, fc_health = "BOOTSTRAP", True
                gap_sources.extend(_gap_sources(step, res))
                add_obs(res.get("observability"))
                finish(res, {
                    "ok": fc_health,
                    "pipeline_ok": bool(res.get("pipeline_ok", True)),
                    "status": fc_status,
                    "health_ok": fc_health,
                    "forecasts": len(res.get("forecasts") or []),
                    "samples": res.get("samples", 0),
                    "breached": fc_sum.get("breached", 0),
                    "critical": fc_sum.get("critical", 0),
                    "warning": fc_sum.get("warning", 0),
                    "in_cooldown": fc_sum.get("in_cooldown", 0),
                    "t1_redline_override": fc_sum.get("t1_redline_override", 0),
                    "cooldowns": len(res.get("cooldowns") or []),
                    "series_stats": res["series_stats"],
                })
                return
            else:
                entry.update({"ok": False, "pipeline_ok": False, "status": "UNKNOWN_STEP", "error": step})
                finish({"ok": False, "error": step})
                return

            add_obs(res.get("observability"))
            if _payload_geometry_review(res):
                geometry_manual_review = True
            summary_extra = _count_items(res)
            res_ok = bool(res.get("ok", True))
            step_status = res.get("status") if isinstance(res.get("status"), str) else ("OK" if res_ok else "ISSUES")
            # BOOTSTRAP (e.g. 0-population service coverage) is a successful execution,
            # not an ERROR and never a fake 100% coverage. Preserve its own status.
            health_info = _scan_specialty_health(res)
            gap_sources.extend(_gap_sources(step, res))
            if step == "city_growth":
                gap_cash = res["summary"].get("money")
                zoning_land = res["summary"].get("zoning_land")
            elif step == "multimodal_transit":
                empty_lines = res["summary"].get("lines_without_passengers")
                idle_lines = res["summary"].get("lines_without_vehicles")
            elif step in ("city_systems", "road_hierarchy") and res["summary"]["by_severity"].get("critical", 0) > sum(
                    i.get("severity") == "critical" for i in res["issues"]):
                gap_diagnostics.append(f"GAP_FILL_EVIDENCE:{step}:TRUNCATED")
            missing_lifelines = (_missing_lifelines(res, health_info, undeveloped=undeveloped)
                                 if step in ("city_growth", "city_systems") and no_residents else [])
            explicit_health_flags: list[bool] = []
            for health_key in ("health_ok", "city_health_ok"):
                if health_key in res and res.get(health_key) is not None:
                    explicit_health_flags.append(bool(res.get(health_key)))
            explicit_health_ok = all(explicit_health_flags) if explicit_health_flags else True
            step_health_ok = bool(
                res_ok and explicit_health_ok
                and health_info["health_critical"] == 0
                and health_info["health_t1_redline"] == 0
                and health_info.get("health_critical_services", 0) == 0
            )
            if missing_lifelines:
                bootstrap_requirements = sorted({*bootstrap_requirements, *missing_lifelines})
                step_status, step_health_ok, explicit_health_ok = "BOOTSTRAP", True, True
                health_info.update(health_critical=0, bootstrap_requirements=missing_lifelines)
            summary_extra.update(health_info)
            summary_extra.update({
                "ok": res_ok, "pipeline_ok": True, "status": step_status,
                "health_ok": step_health_ok,
                "res_health_ok": res.get("health_ok") if "health_ok" in res else None,
                "res_city_health_ok": res.get("city_health_ok") if "city_health_ok" in res else None,
                "explicit_health_ok": explicit_health_ok,
            })
            if "build_allowed" in res and res.get("build_allowed") is not None:
                summary_extra["step_build_allowed"] = bool(res.get("build_allowed"))
            if res.get("admission") is not None:
                summary_extra["admission"] = res.get("admission")
            if "tia_admission" in res:
                tia = res.get("tia_admission")
                summary_extra["tia_admission"] = tia if isinstance(tia, dict) else None
            finish(res, summary_extra)
        except Exception as exc:  # keep other steps runnable and report failure honestly
            entry.update({"ok": False, "pipeline_ok": False, "status": "ERROR",
                          "error": f"{type(exc).__name__}: {exc}"})
            finish({"ok": False, "status": "ERROR", "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(limit=4)})

    for step in steps_plan:
        if step != "schema" and not schema_ok:
            steps[step] = {"ok": False, "pipeline_ok": False, "status": "BLOCKED_BY_SCHEMA", "output": None}
            continue
        run_step(step)

    by_status: dict[str, int] = {}
    for st in steps.values():
        status = str(st.get("status", "UNKNOWN"))
        by_status[status] = by_status.get(status, 0) + 1

    fatal_step_status = any(str(st.get("status", "")) in FATAL_STEP_STATUSES
                            or str(st.get("status", "")).startswith("IDENTITY_")
                            for st in steps.values())
    pipeline_ok = bool(schema_ok and not fatal_step_status and not identity_errors
                       and len(steps) == len(steps_plan))

    # 快照不完整或结构不合格时各步骤都没跑：只报采数问题，健康结论记未评估，不能说成城市不健康。
    assessed = schema_ok
    fc_step = steps.get("forecast")
    if isinstance(fc_step, dict) and assessed:
        fc_sum = {}
        fc_path = fc_step.get("output")
        # counts are already on the step entry; fall back safely
        breached = int(fc_step.get("breached", 0) or 0)
        critical = int(fc_step.get("critical", 0) or 0)
        warning = int(fc_step.get("warning", 0) or 0)
        t1_override = int(fc_step.get("t1_redline_override", 0) or 0)
        in_cooldown = int(fc_step.get("in_cooldown", 0) or 0)
        forecast_health_ok = bool(fc_step.get("health_ok", False))
        forecast_health = {
            "pipeline_ok": bool(fc_step.get("pipeline_ok", True)),
            "health_ok": forecast_health_ok,
            "status": fc_step.get("status"),
            "samples": int(fc_step.get("samples", 0) or 0),
            "breached": breached, "critical": critical, "warning": warning,
            "in_cooldown": in_cooldown, "t1_redline_override": t1_override,
            "series_stats": fc_step.get("series_stats") or {},
        }
    else:
        breached = critical = warning = t1_override = in_cooldown = 0
        forecast_health_ok = True if assessed else None
        forecast_health = {
            "pipeline_ok": pipeline_ok, "health_ok": forecast_health_ok,
            "status": "NOT_RUN" if assessed else "NOT_EVALUATED",
            "samples": 0, "breached": 0, "critical": 0, "warning": 0,
            "in_cooldown": 0, "t1_redline_override": 0, "series_stats": {},
        }

    runtime_blind_metrics: list[str] = []
    if geometry_manual_review:
        all_obs["road_centerline_geometry"] = maybe_manual_clear({
            "metric": "road_centerline_geometry",
            "domain": "路网",
            "classification": "blind",
            "status": source_contract.UNOBSERVABLE,
            "runtime_special": True,
            "geometry_fidelity": "ENDPOINTS_ONLY",
            "manual_check_hint": ("source-aligned 道路仅有端点/弦线几何(ENDPOINTS_ONLY)或专项标记 manual_review_required："
                                  "曲线段/立交/出入口真实线形不可观测；请人工在游戏内道路面板/截图确认曲线几何与跨层关系，"
                                  "确认后使用 --manual-check-confirm road_centerline_geometry。"),
        })
        runtime_blind_metrics.append("road_centerline_geometry")
    elif road_geometry_not_applicable:
        all_obs["road_centerline_geometry"] = {
            "metric": "road_centerline_geometry", "domain": "路网",
            "status": "NOT_APPLICABLE", "runtime_special": True,
            "detail": "全城覆盖核验通过，道路及返回的路网图均为空，既有道路曲线复核不适用。",
        }

    overview = data.get("city_overview")
    population_with_move_in = overview.get("populationWithMoveIn") if isinstance(overview, dict) else None
    # 通过契约校验的读数才能当下一次的“上一次”。
    if schema_ok and not identity_errors and clock["frame"] is not None and jammed_now is not None:
        counted = ({"bottlenecks": jam_tolerance.baseline(tolerance, jam["bottlenecks"], population_with_move_in, prior_count),
                    "jam_terms": tolerance_terms}
                   if tolerance and jam["bottlenecks"] is not None else None)
        history = {**history, history_key: _remember(kept, clock, jammed_now, counted)}
    if watch_text:
        policy_warnings.append({"code": "TRAFFIC_LOW_FLOW_WATCH", "source": "snapshot", "message": watch_text})
        if TRAFFIC_METRIC in all_obs:  # 人工核对表带着这句，核对的人看得到
            hint = all_obs[TRAFFIC_METRIC].get("manual_check_hint")
            all_obs[TRAFFIC_METRIC]["manual_check_hint"] = f"{hint or ''} {watch_text}".strip()

    non_forecast_health_fail = sorted(
        name for name, st in steps.items()
        if assessed and name != "forecast" and isinstance(st, dict)
        and (not st.get("ok") or st.get("health_ok") is False))
    critical_steps = sorted(
        name for name, st in steps.items()
        if name != "forecast" and isinstance(st, dict) and int(st.get("health_critical", 0) or 0) > 0)
    t1_steps = sorted(
        name for name, st in steps.items()
        if name != "forecast" and isinstance(st, dict) and int(st.get("health_t1_redline", 0) or 0) > 0)
    critical_service_steps = sorted(
        name for name, st in steps.items()
        if name != "forecast" and isinstance(st, dict)
        and int(st.get("health_critical_services", 0) or 0) > 0)
    non_forecast_critical = sum(int(st.get("health_critical", 0) or 0)
                                for name, st in steps.items()
                                if name != "forecast" and isinstance(st, dict))
    non_forecast_t1_redline = sum(int(st.get("health_t1_redline", 0) or 0)
                                 for name, st in steps.items()
                                 if name != "forecast" and isinstance(st, dict))
    non_forecast_critical_services = sum(int(st.get("health_critical_services", 0) or 0)
                                         for name, st in steps.items()
                                         if name != "forecast" and isinstance(st, dict))
    admission_denied_steps = [name for name, st in steps.items()
                              if isinstance(st, dict) and st.get("step_build_allowed") is False]
    bootstrap_steps = [name for name, st in steps.items()
                       if isinstance(st, dict) and str(st.get("status", "")).upper() == "BOOTSTRAP"]
    manual_clearance_errors = list(manual_errors_pre)
    manual_confirmed_valid: list[str] = []
    manual_by_person = ("cli_manual", "manual_file")
    for tok in manual_tokens if assessed else []:  # 步骤没跑时无从判断某项是不是盲区
        if tok not in all_obs:
            manual_clearance_errors.append(f"UNKNOWN_BLIND_METRIC:{tok}")
            continue
        obs_rec = all_obs[tok]
        if (isinstance(obs_rec, dict) and obs_rec.get("status") == "MANUAL_CONFIRMED"
                and obs_rec.get("confirmed_by") in manual_by_person):
            manual_confirmed_valid.append(tok)
        elif tok == TRAFFIC_METRIC and jam["abnormal"] and obs_rec.get("status") == "MANUAL_ABNORMAL":
            manual_clearance_errors.append("TRAFFIC_CONFIRM_REJECTED:" + ",".join(
                f"{key}={'unread' if jam[key] is None else jam[key]}"
                for key in ("bottlenecks", "deadlocks", "low_flow_queues")))
        else:
            manual_clearance_errors.append(f"NOT_BLIND_METRIC:{tok}")
    manual_abnormal_valid = [tok for tok in abnormal_tokens
                             if all_obs.get(tok, {}).get("status") == "MANUAL_ABNORMAL"]
    manual_clearance_errors += [f"{'NOT' if tok in all_obs else 'UNKNOWN'}_BLIND_METRIC:{tok}"
                                for tok in abnormal_tokens if assessed and tok not in manual_abnormal_valid]
    if all_obs.get(TRAFFIC_METRIC, {}).get("status") == "MANUAL_ABNORMAL" and TRAFFIC_METRIC not in abnormal_tokens:
        manual_abnormal_valid.append(TRAFFIC_METRIC)  # 快照读数认定的异常，和人工认定走同一条治堵通道
        abnormal[TRAFFIC_METRIC] = [""]
    manual_clearance_errors = list(dict.fromkeys(manual_clearance_errors))
    manual_clearance_ok = not manual_clearance_errors
    unobservable_items = [m for m, o in all_obs.items()
                          if isinstance(o, dict) and o.get("status") == source_contract.UNOBSERVABLE]
    manual_confirmed_items = [m for m, o in all_obs.items()
                              if isinstance(o, dict) and o.get("status") == "MANUAL_CONFIRMED"
                              and o.get("confirmed_by") in manual_by_person]
    manual_proxy_items = sorted(m for m, o in all_obs.items() if o.get("proxy") is True)
    bridge_observed_items = [m for m, o in all_obs.items()
                             if isinstance(o, dict) and o.get("status") == city_facts.OBSERVED]
    bridge_unconfirmed = sorted({name for o in all_obs.values() if isinstance(o, dict)
                                 for name in o.get("bridge_unconfirmed_sections") or []})
    unobservable_blocking = bool(unobservable_items)
    identity_ok = not identity_errors
    specialty_health_ok = bool(
        non_forecast_critical == 0 and non_forecast_t1_redline == 0
        and non_forecast_critical_services == 0 and not non_forecast_health_fail
    )
    city_health_ok = bool(pipeline_ok and forecast_health_ok and not non_forecast_health_fail
                          and specialty_health_ok and not identity_errors)
    if not assessed:
        specialty_health_ok = city_health_ok = None

    audit_scope = suite
    full_scope_ok = bool(suite == "full" and full_coverage)
    sample_or_full = "full" if full_scope_ok else "sample"

    health_blockers: list[str] = []
    if identity_errors:
        health_blockers.append("IDENTITY_BLOCKED")
    if non_forecast_health_fail:
        health_blockers.append("NON_FORECAST_HEALTH_FAIL")
    if non_forecast_critical > 0:
        health_blockers.append("NON_FORECAST_CRITICAL")
    if non_forecast_t1_redline > 0:
        health_blockers.extend(["NON_FORECAST_T1_REDLINE", "T1_REDLINE_OVERRIDE"])
    if t1_override > 0:
        health_blockers.extend(["T1_REDLINE_OVERRIDE", "FORECAST_T1_REDLINE_OVERRIDE"])
    if breached > 0:
        health_blockers.append("FORECAST_BREACHED")
    if critical > 0:
        health_blockers.append("FORECAST_CRITICAL")
    if isinstance(fc_step, dict) and assessed and not forecast_health_ok and not any(
            b.startswith("FORECAST_") for b in health_blockers):
        health_blockers.append("FORECAST_NOT_HEALTHY")
    health_blockers = list(dict.fromkeys(health_blockers))

    build_blockers: list[str] = []
    if identity_errors:
        build_blockers.extend(["IDENTITY_BLOCKED", *identity_errors])
    if not pipeline_ok:
        build_blockers.append("PIPELINE_NOT_OK")
    if not city_health_ok:
        build_blockers.append("CITY_HEALTH_NOT_OK")
    if health_blockers:
        build_blockers.extend([b for b in health_blockers if b not in build_blockers])
    if suite != "full":
        build_blockers.append("AUDIT_SCOPE_NOT_FULL")
    elif not full_coverage:
        build_blockers.append("COVERAGE_NOT_FULL")
        if coverage_status and str(coverage_status).upper() not in ("OK", "COVERAGE_NOT_FULL"):
            build_blockers.append(str(coverage_status))
    if needs_confirm:
        build_blockers.append("NEEDS_USER_CONFIRMATION")
    if not mode:
        build_blockers.append("NEEDS_MODE_CONFIRMATION")
    if admission_denied_steps:
        build_blockers.append("TIA_ADMISSION_BLOCKED")
    if manual_clearance_errors:
        build_blockers.append("MANUAL_CLEARANCE_INVALID")
        build_blockers.extend(manual_clearance_errors)
    if unobservable_blocking:
        build_blockers.append("UNOBSERVABLE_MANUAL_CHECK")
    build_blockers.extend(f"MANUAL_ABNORMAL:{tok}" for tok in manual_abnormal_valid)
    if not assessed:
        scope_blockers = ["AUDIT_SCOPE_NOT_FULL"] if suite != "full" else ["COVERAGE_NOT_FULL", coverage_status]
        build_blockers = [*(["IDENTITY_BLOCKED", *identity_errors] if identity_errors else []),
                          "PIPELINE_NOT_OK", *scope_blockers, "HEALTH_NOT_EVALUATED"]
    build_blockers = list(dict.fromkeys(build_blockers))
    # 保留全城综合结论。已批准工单另核本单的实际施工条件。
    gates_ok = bool(full_scope_ok and pipeline_ok and identity_ok
                    and not needs_confirm and bool(mode) and not unobservable_blocking
                    and not admission_denied_steps and manual_clearance_ok)
    build_allowed = gates_ok and city_health_ok and not manual_abnormal_valid
    ok = build_allowed

    gap_sources += [{"step": "manual", "code": tok, "key": f"manual:{tok}:{category}".rstrip(":"),
                     **({"detail": jam_text, "places": jam["places"]} if tok == TRAFFIC_METRIC and jam["abnormal"]
                        else {"detail": "人工看面板认定异常"})}
                    for tok in manual_abnormal_valid for category in abnormal[tok]]
    evidence_ok = full_scope_ok and pipeline_ok and identity_ok and not needs_confirm and bool(mode)
    gap_blockers = [] if evidence_ok else ["GATES_NOT_OK"]
    explained = {src["step"] for src in gap_sources}
    unhealthy = [*non_forecast_health_fail,
                 *([] if not assessed or forecast_health_ok or nothing_to_forecast else ["forecast"])]
    gap_diagnostics += [f"GAP_FILL_EVIDENCE:{name}:{steps[name].get('status')}"
                        for name in unhealthy if name not in explained]
    gap = gap_fill.review(gap_sources, build_allowed=build_allowed, mode=mode, cash=gap_cash,
                          blockers=gap_blockers, diagnostics=gap_diagnostics)

    if identity_errors:
        top_status = "IDENTITY_BLOCKED"
    elif not pipeline_ok:
        top_status = "SCHEMA_ERROR" if not schema_ok else "PIPELINE_ERROR"
    elif t1_override > 0 or non_forecast_t1_redline > 0:
        top_status = "T1_REDLINE_OVERRIDE"
    elif breached > 0:
        top_status = "BREACHED"
    elif critical > 0 or non_forecast_critical > 0:
        top_status = "CRITICAL"
    elif admission_denied_steps:
        top_status = "TIA_ADMISSION_BLOCKED"
    elif not manual_clearance_ok:
        top_status = "MANUAL_CLEARANCE_INVALID"
    elif needs_confirm or not mode:
        top_status = "NEEDS_MODE_CONFIRMATION"
    elif not city_health_ok:
        top_status = "ISSUES"
    elif unobservable_blocking:
        top_status = "UNOBSERVABLE_MANUAL_CHECK"
    elif suite != "full":
        top_status = "SAMPLE_ONLY"
    elif not full_coverage:
        top_status = ("LEGACY_UNVERIFIED" if str(coverage_status).upper() == "LEGACY_UNVERIFIED"
                      else "COVERAGE_NOT_FULL")
    elif ok:
        top_status = "OK"
    else:
        top_status = "BUILD_BLOCKED"

    population = overview.get("population") if isinstance(overview, dict) else None

    tolerance_section: dict[str, Any] | None = None
    if tolerated:
        # 只容许快照读数认定的堵点；连带的那几条拦截以外，还有别的就照旧拦。
        jam_blockers = [f"MANUAL_ABNORMAL:{TRAFFIC_METRIC}", "MANUAL_CLEARANCE_INVALID",
                        *(e for e in manual_clearance_errors if e.startswith("TRAFFIC_CONFIRM_REJECTED:"))]
        if any(not e.startswith("TRAFFIC_CONFIRM_REJECTED:") for e in manual_clearance_errors):
            jam_blockers.remove("MANUAL_CLEARANCE_INVALID")
        record = all_obs.get(TRAFFIC_METRIC) or {}
        flagged = record.get("status") == "MANUAL_ABNORMAL"
        by_snapshot = flagged and record.get("confirmed_by") == "snapshot_reading"
        # 此处不把仅对已批工单有效的放宽转写成全城绿灯。
        city_jam_allowed = bool(tolerance and previous and source_contract._finite_num(previous.get("bottlenecks"))
                                and not jam_tolerance.over(tolerance, jam, population_with_move_in, previous))
        tolerance_section = jam_tolerance.section(
            tolerated, jam, population_with_move_in, prior_count,
            read_jam=by_snapshot, by_person=flagged and not by_snapshot,
            others=[b for b in build_blockers if b not in jam_blockers], unpowered=_unpowered(data),
            comparable_for_city=city_jam_allowed)
        policy_warnings.append({"code": "JAM_TOLERANCE", "source": tolerated["approval"],
                                "message": tolerance_section["message"]})
        if tolerance_section["applied"]:
            tolerance_section["otherwise"] = {  # 容许条件不适用的工单按这份还原
                "build_allowed": False, "ok": False, "status": top_status, "build_blockers": build_blockers,
                "manual_clearance_ok": manual_clearance_ok, "manual_clearance_errors": manual_clearance_errors, **gap}
            record.update(status=jam_tolerance.TOLERATED, confirmed_by="mayor_tolerance",
                          detail=f"{jam_text}。{tolerance_section['message']}")
            build_allowed = ok = True
            top_status = jam_tolerance.TOLERATED
            build_blockers, gap = [], gap_fill.empty()
            manual_clearance_errors, manual_clearance_ok = [], True
            manual_abnormal_valid = []
        elif flagged:
            build_blockers = [*build_blockers, *(
                [f"{jam_tolerance.NOT_APPLIED}:{'；'.join(tolerance_section['reasons'])}"] if tolerance_section["reasons"]
                else [f"{jam_tolerance.INVALID}:{'；'.join(tolerated['errors'])}"])]

    result = _base_result(
        suite=suite, input_label=input_label, identity=identity, city=city,
        status=top_status, ok=ok, pipeline_ok=pipeline_ok, city_health_ok=city_health_ok,
        build_allowed=build_allowed, identity_ok=identity_ok, identity_errors=identity_errors,
        steps=steps, observability=sorted(all_obs.values(), key=lambda x: str(x.get("metric"))),
        needs_user_confirmation=needs_confirm, mode=mode, mode_source=mode_source,
        health_blockers=health_blockers, build_blockers=build_blockers,
        extra={
            "bridge_offline": False,
            **({jam_tolerance.FIELD: tolerance_section} if tolerance_section else {}),
            "population": population if source_contract._finite_num(population) else None,
            "audit_scope": audit_scope,
            "sample_or_full": sample_or_full,
            "coverage_scope": coverage_scope,
            "coverage_complete": coverage_complete,
            "coverage_status": coverage_status,
            "forecast_health": forecast_health,
            "unobservable_blocking": unobservable_blocking,
            "manual_confirmed_metrics": manual_confirmed_valid,
            "manual_confirmed_items": manual_confirmed_items,
            "manual_proxy_items": manual_proxy_items,
            "health_evaluated": assessed,
            "traffic_readings": {**{k: v for k, v in jam.items() if k != "places"},
                                 "population_with_move_in": population_with_move_in},  # 堵点位置在 traffic_fix 里
            "traffic_history": history,
            "water_damage": _water_damage(data),
            "power_bottlenecks": _power_bottlenecks(data),  # 电力瓶颈线段的编号、中点和两端，只作提醒
            "zoning_land": zoning_land,  # 可划、已划、长满和需求；地不够时带 message、advice，只作提醒
            "lines_without_vehicles": idle_lines,  # 开着却没车的客运线，按类型一条，只作提醒
            "lines_without_passengers": empty_lines,  # 开通半天以上一直没载过人的客运线和建议，只作提醒
            "build_scope": "LIFELINES_FIRST" if bootstrap_requirements else "NORMAL",
            "bootstrap_requirements": bootstrap_requirements,
            **gap,
            "bridge_observed_items": bridge_observed_items,
            "bridge_unconfirmed_sections": bridge_unconfirmed,
            "bridge_registry_error": city_facts.registry_error(),
            "manual_clearance_errors": manual_clearance_errors,
            "manual_clearance_ok": manual_clearance_ok,
            "tia_admission_denied": bool(admission_denied_steps),
            "bootstrap_steps": bootstrap_steps,
            "runtime_blind_metrics": runtime_blind_metrics,
            "geometry_manual_review_required": bool(geometry_manual_review),
            "non_forecast_critical": non_forecast_critical,
            "non_forecast_t1_redline": non_forecast_t1_redline,
            "non_forecast_critical_services": non_forecast_critical_services,
            "non_forecast_health_fail": non_forecast_health_fail,
            "non_forecast_health_fail_steps": non_forecast_health_fail,
            "non_forecast_health_ok": specialty_health_ok,
            "critical_steps": critical_steps,
            "critical_service_steps": critical_service_steps,
            "t1_steps": t1_steps,
            "profile_revision": profile_revision_recorded,
            "current_revision": eff_revision,
            "profile_revision_warning": profile_revision_warning,
            "policy_warnings": policy_warnings,
            "summary": {
                "steps_total": len(steps),
                "steps_ok": sum(1 for st in steps.values() if st.get("ok")),
                "by_status": by_status,
                "unobservable_metrics": len(unobservable_items),
                "observability_total": len(all_obs),
                "manual_confirmed_metrics": len(manual_confirmed_valid),
                "manual_proxy_items": manual_proxy_items,
                "health_evaluated": assessed,
                "build_scope": "LIFELINES_FIRST" if bootstrap_requirements else "NORMAL",
                "bootstrap_requirements": bootstrap_requirements,
                "bridge_observed_metrics": len(bridge_observed_items),
                "bridge_unconfirmed_sections": bridge_unconfirmed,
                "manual_clearance_errors": manual_clearance_errors,
                "manual_clearance_ok": manual_clearance_ok,
                "matrix": source_contract.matrix_summary(),
                "pipeline_ok": pipeline_ok,
                "city_health_ok": city_health_ok,
                "build_allowed": build_allowed,
                **({jam_tolerance.FIELD: tolerance_section["message"]} if tolerance_section else {}),
                "identity_ok": identity_ok,
                "audit_scope": audit_scope,
                "sample_or_full": sample_or_full,
                "coverage_scope": coverage_scope,
                "coverage_complete": coverage_complete,
                "coverage_status": coverage_status,
                "forecast_health_ok": forecast_health_ok,
                "unobservable_blocking": unobservable_blocking,
                "tia_admission_denied": bool(admission_denied_steps),
                "bootstrap_steps": bootstrap_steps,
                "runtime_blind_metrics": runtime_blind_metrics,
                "geometry_manual_review_required": bool(geometry_manual_review),
                "non_forecast_critical": non_forecast_critical,
                "non_forecast_t1_redline": non_forecast_t1_redline,
                "non_forecast_critical_services": non_forecast_critical_services,
                "non_forecast_health_fail": non_forecast_health_fail,
                "non_forecast_health_fail_steps": non_forecast_health_fail,
                "non_forecast_health_ok": specialty_health_ok,
                "critical_steps": critical_steps,
                "critical_service_steps": critical_service_steps,
                "t1_steps": t1_steps,
                "health_blockers": health_blockers,
                "profile_revision_policy": PROFILE_REVISION_POLICY,
                "profile_revision": profile_revision_recorded,
                "current_revision": eff_revision,
                "profile_revision_warning": profile_revision_warning,
                "policy_warnings": policy_warnings,
                "breached": breached, "critical": critical, "warning": warning,
                "t1_redline_override": t1_override, "in_cooldown": in_cooldown,
            },
        })
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一键体检总控：契约校验 + 模式画像 + 全套专项体检 + 时序前馈")
    ap.add_argument("--input", "-i", default=None, help="CS2MCP 快照 JSON；省略或 - 为 stdin（--bridge-offline 时忽略）")
    ap.add_argument("--profile", choices=list(SUITES), default="full", help="体检套餐 full|traffic|economy|utility|probe")
    ap.add_argument("--mode", choices=["finite", "unlimited"], default=None, help="显式经济模式（默认读同 save_id 画像）")
    ap.add_argument("--state-profile", default=str(DEFAULT_PROFILE), help="logs/save-profile.json 路径")
    ap.add_argument("--city", default=None, help="城市显示名（不作为画像复用主键）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（必填）")
    ap.add_argument("--run-id", default=None,
                    help="本次运行 ID（缺省采用快照 run_id，full 必须有当前值）；显式提供时只取该轮历史，缺省允许多轮")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与快照/画像/地图回执核对并持久化）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；demo 必须 true + save-id）")
    ap.add_argument("--bridge-offline", action="store_true",
                    help="CS2MCP.dll 失联：返回最小 BRIDGE_OFFLINE 结果并禁止旧数据接力")
    ap.add_argument("--manual-check-confirm", action="append", default=[], metavar="METRIC",
                    help="可重复：显式人工面板确认一个 blind 指标（标 MANUAL_CONFIRMED/confirmed_by=cli_manual）；"
                         "未列出的盲区仍阻断，禁止 all 通配")
    ap.add_argument("--manual-check-abnormal", action="append", default=[], metavar="METRIC[:类别]",
                    help="可重复：人已看过面板、结论是异常的盲区指标（标 MANUAL_ABNORMAL）；"
                         "build_allowed 仍为 false，能靠补建解决的进 gap_fill 清单。service_actual_coverage_capacity 须写明缺哪类服务，"
                         f"可补的类别：{', '.join(gap_fill.COVERAGE_SERVICES)}")
    ap.add_argument("--manual-check-file", default=None, metavar="JSON",
                    help="逐项结论表：items[] 含 metric、conclusion(已确认|异常|未核)、basis、checked_by、revision、proxy")
    ap.add_argument("--approval", default=None,
                    help="批准文件：读它的 jam_tolerance；不给就看 logs/plans（演练 logs/demo/plans）里同一存档的那份")
    ap.add_argument("--manual-check-template", default=None, metavar="JSON",
                    help="从 --out 指向的本轮体检结果生成待填核对表后退出，不做体检")
    ap.add_argument("--timeseries", default=str(DEFAULT_TIMESERIES), help="logs/metrics/timeseries.jsonl 路径")
    ap.add_argument("--out", "-o", default=str(DEFAULT_SUMMARY), help="总索引 JSON 输出路径")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="单项体检 JSON 输出目录")
    args = ap.parse_args(argv)
    if args.manual_check_template:
        try:
            summary = load_json(args.out)
            if stale := _summary_outdated(summary, args.out):
                raise ValueError(stale)
            table = manual_check_template(summary)
        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        path = Path(args.manual_check_template)
        if _manual_file_filled(path):
            print(f"ERROR: {path} 里已有填过的结论（或读不出内容），不覆盖；请换一个文件名", file=sys.stderr)
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")  # 要人手填
        print(f"待核 {len(table['items'])} 项 -> {path}")
        return 0
    if args.bridge_offline:
        data: dict[str, Any] = {}
        input_label = "bridge_offline"
    else:
        data = load_json(args.input)
        input_label = args.input or "stdin"
    res = run(data=data, suite=args.profile, mode_arg=args.mode, state_profile=args.state_profile,
              city=args.city, timeseries=args.timeseries, out_dir=args.out_dir,
              input_label=input_label, save_id=args.save_id, run_id=args.run_id,
              synthetic=args.synthetic, bridge_offline=args.bridge_offline,
              manual_confirmed_metrics=args.manual_check_confirm,
              manual_abnormal_metrics=args.manual_check_abnormal, revision=args.revision,
              manual_check_file=load_json(args.manual_check_file) if args.manual_check_file else None,
              previous_summary=args.out, approval=args.approval)
    dump_json(res, args.out)
    if res.get("ok"):
        return 0
    # Probe is a diagnostic entrypoint: unresolved mode is an expected gate result,
    # while identity/schema/bridge failures still return non-zero.
    if (res.get("profile") == "probe" and res.get("pipeline_ok") and res.get("identity_ok")
            and res.get("status") == "NEEDS_MODE_CONFIRMATION"):
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
