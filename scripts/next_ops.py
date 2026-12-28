"""SeaRoc Next operations feed. Read derived reports only."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
import time
from typing import Any

from run_audit import TRAFFIC_METRIC

ROOT = Path(__file__).resolve().parent.parent
SEVERITIES = {"info": 0, "warning": 1, "critical": 2, "urgent": 3}
TRAFFIC = {
    "deadlocks": ("TRAFFIC_DEADLOCK", "车辆死锁", "urgent"),
    "bottlenecks": ("TRAFFIC_BOTTLENECK", "交通瓶颈", "warning"),
    "low_flow_queues": ("TRAFFIC_LOW_FLOW_QUEUE", "低流畅长队", "warning"),
}
TRAFFIC_PLACES = {"deadlock": "deadlocks", "bottleneck": "bottlenecks", "low_flow_queue": "low_flow_queues"}
SECTIONS = {"city_systems": "issues", "city_growth": "priorities", "service_coverage": "issues",
            "road_hierarchy": "issues", "multimodal_transit": "issues", "forecast": "forecasts"}
SAFE_END = {"PHASE_DONE", "PHASE_PARTIAL", "LIMIT_REACHED"}
UNKNOWN_CODES = {"STEP_UNKNOWN", "READBACK_MISMATCH", "SIM_UNKNOWN"}
CURRENT_OUTAGES = {"WATER_SERVICE_GAP", "SEWAGE_BACKUP", "UTILITY_ELECTRICITY_CRITICAL"}
PHASES = ("discovered", "diagnosed", "eligible", "sent", "readback", "effect")
TIME_FIELDS = ("discovered_at", "diagnosed_at", "eligible_at", "sent_at", "readback_at", "effect_observed_at")
RUNTIME = ("save_id", "synthetic", "revision", "run_id")


def mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def records(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def number(value: Any) -> int | float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def revision_number(value: Any) -> int | None:
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) < 16:
        value = int(value)
    return value if integer(value) and value > 0 else None


def timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def identity(report: dict) -> tuple | None:
    nested = mapping(report.get("identity"))
    if report.get("identity_ok") is False:
        return None
    for key in RUNTIME:
        if key in report and key in nested:
            outer, inner = report[key], nested[key]
            if key == "revision":
                outer, inner = revision_number(outer), revision_number(inner)
            if type(outer) is not type(inner) or outer != inner:
                return None
    save, synthetic, revision, run = (report.get(key, nested.get(key)) for key in RUNTIME)
    revision = revision_number(revision)
    if (not isinstance(save, str) or not save.strip() or type(synthetic) is not bool
            or revision is None or not isinstance(run, str) or not run.strip()):
        return None
    return save, synthetic, revision, run


def native_load(value: Any) -> tuple[str, int] | None:
    if (isinstance(value, list) and len(value) == 2 and isinstance(value[0], str)
            and value[0].strip() and integer(value[1])):
        return value[0], value[1]
    return None


def scope(report: dict, who: tuple, *, summary: bool) -> tuple[tuple, int | None]:
    clock = mapping(report.get("clock"))
    load = native_load(clock.get("load", report.get("load")))
    frame = clock.get("frame", report.get("frame", report.get("snapshot_frame")))
    # run_audit records the current observation only when queueHeads were readable.
    # A numeric low_flow_queues proves that this summary had that observation.
    if (summary and load is None and report.get("pipeline_ok") is True
            and number(mapping(report.get("traffic_readings")).get("low_flow_queues")) is not None):
        key = f"{who[0]}|{'synthetic' if who[1] else 'live'}"
        rows = records(mapping(report.get("traffic_history")).get(key))
        if rows:
            load, frame = native_load(rows[-1].get("load")), rows[-1].get("frame")
    prefix = (*who[:2], "native", *load) if load else (*who[:2], "audit", *who[2:])
    return prefix, frame if integer(frame) else None


def entity_token(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"\d+:\d+", value):
        return value
    item = mapping(value)
    if integer(item.get("index")) and integer(item.get("version")):
        return f"{item['index']}:{item['version']}"
    return None


def object_key(row: dict) -> str:
    refs = set()
    objects = mapping(row.get("entities"))
    for field in ("entity", "owner", "road", "building", "node", "facility", "segment", "substation"):
        ref = entity_token(row.get(field)) or entity_token(objects.get(field))
        if ref:
            refs.add(ref)
    for field in ("entities", "roads", "buildings", "nodes", "facilities", "locations"):
        group = row.get(field, objects.get(field))
        for item in group if isinstance(group, list) else []:
            ref = entity_token(item) or entity_token(mapping(item).get("entity"))
            if ref:
                refs.add(ref)
    if refs:
        return "实体 " + ",".join(sorted(refs))
    for source in (row, objects):
        parts = [source[key] for key in ("district", "level", "service", "resource") if isinstance(source.get(key), str)
                 and source[key].strip()]
        if parts:
            return " / ".join(parts)
    spot = mapping(row.get("position")) or mapping(objects.get("position"))
    x, z = number(spot.get("x")), number(spot.get("z"))
    if x is not None and z is not None:
        return f"坐标格 {math.floor(x / 64) * 64},{math.floor(z / 64) * 64}"
    return "全城或无对象明细"


def assignment(code: str) -> tuple[str, str]:
    tag = code.upper()
    if any(part in tag for part in ("GARBAGE", "POLLUTION", "NOISE", "GROUNDWATER", "FLOOD")):
        return "eco-resilience-agent", "核对实际受影响范围和污染或处置来源。"
    if any(part in tag for part in ("WATER", "SEWAGE", "POWER", "ELECTRIC", "SUBSTATION", "SOLAR")):
        return "utilities-grid-agent", "分清实际受影响设施、三网接续和容量缺口，按原规则处理。"
    if any(part in tag for part in ("EDUCATION", "SCHOOL", "UNIVERSITY", "HEALTHCARE", "DEATHCARE", "HEARSE", "SERVICE")):
        return "public-services-agent", "核实实际服务需求、可用容量和覆盖，再提交具体工单。"
    if any(part in tag for part in ("TRAFFIC", "QUEUE", "DEADLOCK", "JUNCTION", "CONGEST")):
        return "traffic-control-agent", "核对受影响路段、接收段和下游回堵，按既有路网流程处理。"
    if any(part in tag for part in ("INDUSTR", "COMPAN", "IMPORT", "FREIGHT", "SUPPLY", "STOCK")):
        return "industry-resources-agent", "按对象区分缺库存、运输成本与未归因，核对货种和来源。"
    if any(part in tag for part in ("BUDGET", "CASH", "FINANCE", "EMPLOY")):
        return "economy-fiscal-agent", "核对同口径就业、空岗、技能与企业招聘或实际财政读数。"
    if any(part in tag for part in ("TRANSIT", "RAIL", "PASSENGER")):
        return "transit-rail-agent", "核对线路服务、车辆和实际使用，按既有流程提交。"
    return "snapshot-analyst", "按现有资料核对原始依据与影响对象，再交相应专业局。"


def card(code: str, title: str, severity: str, detail: str, source: str, *,
         obj: str = "全城或无对象明细", action: str | None = None, value: float | None = None,
         owner: str | None = None, reason: str | None = None, completeness: str = "partial") -> dict:
    default_owner, recommendation = assignment(code)
    return {"code": code, "title": title, "severity": severity, "detail": detail,
            "action": action or recommendation, "owner": owner or default_owner, "object": obj, "value": value,
            "reason": reason or code, "completeness": completeness, "sources": [source]}


def issue_card(item: dict, source: str, complete: bool, *, forecast: bool = False) -> dict | None:
    name = item.get("metric") if forecast else item.get("code", item.get("id"))
    if not isinstance(name, str) or not name:
        return None
    level = str(item.get("severity") or item.get("level") or "").lower()
    priority = str(item.get("priority") or item.get("tier") or "").lower()
    if ((name in CURRENT_OUTAGES and level == "critical")
            or level in ("t1", "t1_redline", "redline") or priority in ("t1", "t1_redline")
            or item.get("t1_redline") is True or item.get("t1") is True
            or item.get("status") == "T1_REDLINE_OVERRIDE"):
        severity = "urgent"
    elif level in ("critical", "fatal", "severe", "breached") or priority in ("critical", "fatal"):
        severity = "critical"
    elif level in ("warn", "warning", "watch", "high", "medium"):
        severity = "warning"
    elif level in ("ok", "informational", "info", "low", ""):
        return None
    else:
        severity = "warning"
    code = "FORECAST:" + name if forecast else name
    value = number(item.get("current" if forecast else "value"))
    detail = item.get("detail") or item.get("message")
    if forecast:
        detail = detail or f"预测级别 {level}，当前 {value if value is not None else '未读'}，阈值 {item.get('limit')}"
    action = item.get("fix") or item.get("action")
    return card(code, name, severity, str(detail or name)[:600], source, obj=object_key(item),
                action=action if isinstance(action, str) else None, value=value,
                reason=level if forecast else None, completeness="complete" if complete else "partial")


class Inputs:
    def __init__(self) -> None:
        self.cache: dict[Path, tuple[tuple, dict | None, str | None]] = {}
        self.errors: dict[str, str] = {}

    def read(self, path: Path) -> dict | None:
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
            if path not in self.cache or self.cache[path][0] != signature:
                try:
                    obj = json.loads(path.read_text(encoding="utf-8-sig"))
                    if not isinstance(obj, dict):
                        raise ValueError("应为 JSON 对象")
                    err = None
                except (UnicodeError, ValueError) as exc:
                    obj, err = None, str(exc)
                after = path.stat()
                if signature != (after.st_mtime_ns, after.st_ctime_ns, after.st_size):
                    raise ValueError("读取期间文件发生变化")
                self.cache[path] = signature, obj, err
            _, obj, err = self.cache[path]
            if err:
                self.errors[str(path)] = err
            return obj
        except (OSError, ValueError) as exc:
            self.errors[str(path)] = str(exc)
            return None

    def rows(self, folder: Path, pattern: str) -> list[tuple[Path, dict]]:
        return [(path, row) for path in sorted(folder.glob(pattern)) if (row := self.read(path)) is not None]


def audit_cards(path: Path, report: dict, who: tuple, namespace: tuple, frame: int | None,
                inputs: Inputs, unbound_details: dict[str, dict]) -> tuple[list[dict], set[str], dict]:
    found, resolved, metrics = [], set(), {}
    traffic = mapping(report.get("traffic_readings"))
    low_flow_watch = traffic.get("low_flow_watch", [])
    if isinstance(low_flow_watch, list) and ("low_flow_watch" in traffic
                                            or number(traffic.get("low_flow_queues")) is not None):
        metrics["low_flow_watch"] = len(low_flow_watch)
    for key, candidate in (("population", report.get("population")), ("population_with_move_in",
                           traffic.get("population_with_move_in"))):
        if (value := number(candidate)) is not None and value >= 0:
            metrics[key] = value
    full = (report.get("pipeline_ok") is True and report.get("coverage_complete") is True
            and report.get("sample_or_full") == "full" and not report.get("truncated"))
    summary_source = str(path)
    for key, (code, title, severity) in TRAFFIC.items():
        value = number(traffic.get(key))
        if value is None or value < 0:
            continue
        metrics[key] = value
        if value > 0:
            found.append(card(code, title, severity, f"原摘要计数 {value:g}。", summary_source, value=value,
                              completeness="complete" if full else "partial"))
        elif full and (key != "low_flow_queues" or low_flow_watch == []):
            resolved.add(code)
    for row in records(report.get("traffic_fix")):
        for place in records(row.get("places")):
            key = TRAFFIC_PLACES.get(place.get("source"))
            if key is None:
                continue
            code, title, severity = TRAFFIC[key]
            obj = object_key(place)
            if obj != "全城或无对象明细":
                found.append(card(code, title, severity, f"原摘要所列 {obj}。", summary_source, obj=obj))
    for step, entry in mapping(report.get("steps")).items():
        if step not in SECTIONS or not isinstance(entry, dict):
            continue
        detail, detail_path, binding = detail_evidence(path, entry, who, namespace, frame, inputs)
        if detail_path is not None and detail is not None:
            source = str(detail_path)
            unbound_details.pop(source, None)
            if binding != "BOUND":
                counts = Counter(str(item.get("severity") or item.get("level") or item.get("priority") or "unlabeled")
                                 .lower() for item in records(detail.get(SECTIONS[step]))
                                 if issue_card(item, source, False, forecast=step == "forecast"))
                if counts:
                    unbound_details[source] = {"source": source, "step": step, "binding_status": binding,
                                               "identity": dict(zip(RUNTIME, identity(detail))),
                                               "listed_count": sum(counts.values()),
                                               "by_source_severity": dict(sorted(counts.items()))}
        if detail is None or binding != "BOUND":
            evidence = mapping(entry.get("health_findings"))
            for kind in ("critical", "t1_redline"):
                for item in records(evidence.get(kind)):
                    if alert := issue_card({**item, "severity": kind}, summary_source, False):
                        found.append(alert)
            if step == "forecast":
                status = str(entry.get("status") or "")
                severity = {"T1_REDLINE_OVERRIDE": "urgent", "BREACHED": "critical",
                            "CRITICAL": "critical", "WARNING": "warning"}.get(status)
                if severity:
                    found.append(card("FORECAST_HEALTH", "预测总览", severity,
                                      f"摘要预测状态 {status}，逐指标证据缺同载入同帧绑定。",
                                      summary_source, reason=status))
            continue
        key = SECTIONS[step]
        rows = records(detail.get(key))
        counts = mapping(detail.get("summary"))
        complete = (full and not detail.get("truncated") and (
            step == "forecast" and entry.get("forecasts") == len(rows)
            or integer(counts.get("issues_total")) and counts["issues_total"] == len(rows)))
        for item in rows:
            if alert := issue_card(item, str(detail_path), complete, forecast=step == "forecast"):
                found.append(alert)
            elif (step == "forecast" and complete and item.get("severity") == "ok"
                  and item.get("status") == "OK" and number(item.get("current")) is not None
                  and isinstance(item.get("metric"), str)):
                resolved.add("FORECAST:" + item["metric"])
    for entry in records(report.get("observability")):
        metric = entry.get("metric")
        if entry.get("status") == "MANUAL_ABNORMAL" and isinstance(metric, str):
            if metric == TRAFFIC_METRIC and any(item["code"].startswith("TRAFFIC_") for item in found):
                continue
            found.append(card("OBSERVATION:" + metric, metric, "warning", str(entry.get("detail") or "已登记异常。"),
                              summary_source))
    return found, resolved, metrics


def detail_evidence(path: Path, entry: dict, who: tuple, namespace: tuple, frame: int | None,
                    inputs: Inputs) -> tuple[dict | None, Path | None, str | None]:
    output = entry.get("output")
    if not isinstance(output, str):
        return None, None, None
    name = Path(output).name
    if not name.startswith("audit_") or not name.endswith(".json") or name.startswith("audit_summary"):
        return None, None, None
    detail_path = path.with_name(name)
    detail = inputs.read(detail_path)
    detail_identity = identity(detail) if detail is not None else None
    if detail_identity is None or detail_identity[:2] != who[:2]:
        return None, None, None
    detail_scope, detail_frame = scope(detail, detail_identity, summary=False)
    if detail_identity != who:
        binding = "REVISION_OR_RUN_MISMATCH"
    elif inputs.cache[detail_path][0][0] > inputs.cache[path][0][0]:
        binding = "DETAIL_NEWER_THAN_SUMMARY"
    elif detail_frame is None:
        binding = "DETAIL_FRAME_MISSING"
    elif detail_scope[2] != "native":
        binding = "DETAIL_LOAD_MISSING"
    elif frame is None or namespace[2] != "native":
        binding = "SUMMARY_UNBOUND"
    elif detail_scope != namespace:
        binding = "LOAD_MISMATCH"
    elif detail_frame != frame:
        binding = "FRAME_MISMATCH"
    else:
        binding = "BOUND"
    return detail, detail_path, binding


def duration_between(start: Any, stop: Any) -> float | None:
    a, b = timestamp(start), timestamp(stop)
    return round((b - a).total_seconds(), 3) if a and b and b >= a else None


def timing(order: dict, step: dict, approval: dict | None, stop: dict) -> dict:
    result = mapping(step.get("result"))
    stages = {label: result.get(field) if timestamp(result.get(field)) else None
              for label, field in zip(PHASES, TIME_FIELDS)}
    if result.get("verified") == "receipt_only" or step.get("state") != "ok":
        stages["readback"] = None
    approved_at = mapping(approval).get("approved_at")
    compiled_at = order.get("compiled_at")
    stop_at = stop.get("at")
    durations = {f"{start}_to_{end}": duration_between(stages[start], stages[end])
                 for start, end in zip(PHASES, PHASES[1:])}
    if stop.get("op_id") == step.get("op_id"):
        durations["sent_to_run_stop"] = duration_between(stages["sent"], stop_at)
    durations["approved_to_compile"] = duration_between(approved_at, compiled_at)
    durations["compile_to_sent"] = duration_between(compiled_at, stages["sent"])
    durations["authorization_wait"] = duration_between(result.get("approval_requested_at"), approved_at)
    sim = mapping(stop.get("simulation"))
    return {"stages": stages, "wall_seconds": durations, "pause_seconds_run": number(sim.get("paused_seconds")),
            "simulation_wait_frames": number(result.get("simulation_wait_frames"))}


def matching_approval_record(order: dict, approvals: list[dict]) -> dict | None:
    """Match stored metadata for queue display. The plan document stays outside this feed."""
    sha = order.get("plan_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha) or not integer(order.get("phase")):
        return None
    for approval in approvals:
        if (any(approval.get(field) != order.get(field) for field in ("proposal_id", "save_id", "synthetic"))
                or type(approval.get("synthetic")) is not bool or approval.get("plan_sha256") != sha
                or order["phase"] not in (approval.get("phases") if isinstance(approval.get("phases"), list) else [])
                or any(not isinstance(approval.get(key), str) or not approval[key].strip()
                       for key in ("approved_by", "evidence"))):
            continue
        # Use the matching phase approval timestamp, not an unrelated later signature.
        related = [row for row in records(approval.get("records")) if row.get("plan_sha256") == sha
                   and isinstance(row.get("phases"), list) and order["phase"] in row["phases"]
                   and timestamp(row.get("approved_at"))]
        return max(related, key=lambda row: timestamp(row["approved_at"])) if related else approval
    return None


def order_cards(path: Path, order: dict, approvals: list[dict]) -> tuple[list[dict], dict]:
    stop = mapping(order.get("last_stop"))
    approval = matching_approval_record(order, approvals)
    queues: dict[str, list] = {key: [] for key in ("approval_record_matched", "awaiting_decision", "blocked",
                                                   "unresolved", "historical_readback", "readback", "receipt_only")}
    alerts = []
    for step in records(order.get("steps")):
        op_id = step.get("op_id")
        if not isinstance(op_id, str) or not op_id:
            continue
        result = mapping(step.get("result"))
        state = step.get("state") if isinstance(step.get("state"), str) else "unknown"
        blocked = mapping(result.get("blocked"))
        own_stop = stop if stop.get("op_id") == op_id else {}
        stop_code = str(own_stop.get("code") or "")
        sent = (step.get("was_sent") is True or state == "sent"
                or any(result.get(key) is not None for key in ("sent_at", "sent_frame", "sent_revision"))
                or (number(step.get("attempts")) or 0) > 0)
        historical = (state == "pending" and step.get("was_sent") is True and step.get("attempts") == 0
                      and (revision_number(result.get("sent_revision")) != revision_number(order.get("revision"))
                           or not any(result.get(key) is not None for key in ("sent_at", "response"))))
        if state == "ok":
            queue = "receipt_only" if result.get("verified") == "receipt_only" else "readback"
        elif state in ("sent", "unknown") or stop_code in UNKNOWN_CODES:
            queue = "unresolved"
        elif historical:
            queue = "historical_readback"
        elif sent:
            queue = "unresolved"
        elif blocked.get("code") == "MAYOR_HOLD" or stop_code == "MAYOR_HOLD" or approval is None:
            queue = "awaiting_decision"
        elif blocked or state != "pending" or (stop_code and stop_code not in SAFE_END):
            queue = "blocked"
        else:
            queue = "approval_record_matched"
        why = str(blocked.get("code") or stop_code or "")
        queues[queue].append({"op_id": op_id, "state": state, "reason": why or None,
                              "timing": timing(order, step, approval, stop)})
        if queue in ("unresolved", "blocked"):
            action = ("先查原址和原生回执，结果未明不得重发。" if queue == "unresolved"
                      else "复用已留的拒绝证据核对此项原因，排程时保留实际前序。")
            alerts.append(card("ORDER_" + queue.upper(), f"{order['wo_id']} / {op_id}",
                               "urgent" if queue == "unresolved" or stop_code == "STOP_LINE" else "warning",
                               why or str(state), str(path),
                               obj=f"{order['wo_id']}/{op_id}", action=action, owner="builder-ops", reason=why or queue))
    if queues["awaiting_decision"]:
        alerts.append(card("ORDER_AWAITING_DECISION", f"{order['wo_id']} 待查批准或拍板", "warning",
                           f"{len(queues['awaiting_decision'])} 项在本工单内集中办理。", str(path),
                           obj=order["wo_id"], owner="总控/市长",
                           action="汇总被扣步骤与原批准范围，由总控处理仍须拍板的事项。"))
    if queues["historical_readback"]:
        alerts.append(card("ORDER_HISTORICAL_READBACK", f"{order['wo_id']} 历史已发待对账", "info",
                           f"{len(queues['historical_readback'])} 个步骤保留原历史发送记录。", str(path),
                           obj=order["wo_id"], owner="snapshot-analyst",
                           action="按逐项清单核对现场。已有发送记录的步骤不得凭此重发。"))
    return alerts, {"wo_id": order["wo_id"], "source": str(path),
                    "approval_record_status": "MATCHED" if approval else "NOT_MATCHED",
                    "plan_digest_status": "UNVERIFIED", **queues}



def evidence_sort(path: Path, report: dict, inputs: Inputs) -> tuple:
    stamp = timestamp(report.get("generated_at"))
    return (stamp.timestamp() if stamp else inputs.cache[path][0][0] / 1e9, str(path))


def collapse(cards: list[dict]) -> dict[tuple, dict]:
    merged = {}
    for alert in cards:
        key = alert["code"], alert["object"]
        old = merged.get(key)
        if old is None:
            merged[key] = alert
            continue
        selected = max((old, alert), key=lambda item: (SEVERITIES[item["severity"]],
                       item["completeness"] == "complete", item["value"] is not None))
        merged[key] = {**selected, "sources": sorted(set(old["sources"] + alert["sources"]))}
    return merged


class Feed:
    def __init__(self, options: argparse.Namespace) -> None:
        self.options = options
        self.inputs = Inputs()
        self.active: dict[tuple, dict] = {}
        self.last_audit: dict[tuple, tuple] = {}
        self.audit_signatures: dict[tuple, tuple] = {}
        self.metrics: dict[tuple, dict] = {}
        self.order_signals: dict[tuple, tuple] = {}
        self.unbound_details: dict[str, dict] = {}
        self.previous_unbound: list[dict] = []

    def audits(self) -> list[dict]:
        inputs = self.inputs
        changed = []
        reports = inputs.rows(self.options.audit_dir, "audit_summary*.json")
        for path, report in sorted(reports, key=lambda pair: evidence_sort(*pair, inputs)):
            who = identity(report)
            if who is None:
                inputs.errors[str(path)] = "存档、演练标志、修订或运行身份无效。"
                continue
            namespace, frame = scope(report, who, summary=True)
            source_signature = (namespace, str(path))
            signature = inputs.cache[path][0]
            if self.audit_signatures.get(source_signature) == signature:
                continue
            self.audit_signatures[source_signature] = signature
            self.observe(path, report, who, namespace, frame, changed)
        return changed

    def observe(self, path: Path, report: dict, who: tuple, namespace: tuple,
                frame: int | None, changed: list[dict]) -> None:
        previous_frame = self.last_audit.get(namespace, (None,))[0]
        if frame is not None and previous_frame is not None and frame < previous_frame:
            return
        newer = frame is not None and (previous_frame is None or frame > previous_frame)
        if newer or namespace not in self.last_audit:
            self.last_audit[namespace] = (frame,)
        found, resolved, values = audit_cards(path, report, who, namespace, frame, self.inputs, self.unbound_details)
        all_cards = collapse(found)
        source_time = report.get("generated_at") if timestamp(report.get("generated_at")) else None
        sample = {"frame": frame, "generated_at": source_time, "run_id": who[3], "revision": who[2]}
        if newer:
            previous = self.metrics.get(namespace)
            delta = {key: value - previous["values"][key] for key, value in values.items()
                     if previous and key in previous["values"]}
            self.metrics[namespace] = {"scope": namespace, **sample, "values": values, "delta": delta}
        for key, item in all_cards.items():
            ident = (*namespace, *key)
            before = self.active.get(ident)
            change = "new"
            if before:
                if SEVERITIES[item["severity"]] > SEVERITIES[before["severity"]]:
                    change = "escalated"
                elif before["reason"] != item["reason"]:
                    change = "reason_changed"
                else:
                    change = None
                if not newer and SEVERITIES[item["severity"]] < SEVERITIES[before["severity"]]:
                    continue
            current = {"scope": namespace, **item, "status": "active", "first": before["first"] if before else sample,
                       "latest": sample,
                       "observations": (before["observations"] + int(newer)) if before else 1}
            readings = [value for value in (before.get("peak") if before else None, item["value"]) if value is not None]
            current["peak"] = max(readings) if readings else None
            self.active[ident] = current
            if change:
                changed.append({**current, "change": change})
        if newer and namespace[2] == "native":
            for ident, old in list(self.active.items()):
                if ident[:-2] != namespace or ident[-2] not in resolved or ident[-2:] in all_cards:
                    continue
                if old["latest"].get("frame") is None or old["latest"]["frame"] >= frame:
                    continue
                del self.active[ident]
                changed.append({**old, "status": "resolved", "change": "recovered",
                                "latest": sample, "sources": [*old["sources"], str(path)],
                                "detail": "同一载入的较新完整读数已明确恢复。", "completeness": "complete"})

    def work(self) -> tuple[list[dict], list[dict]]:
        inputs = self.inputs
        approvals = [row for _, row in inputs.rows(self.options.approval_dir, "*.approval.json")]
        alerts, queues = [], []
        for path, order in inputs.rows(self.options.orders_dir, "*.json"):
            who = identity(order)
            if not isinstance(order.get("wo_id"), str) or not isinstance(order.get("steps"), list):
                continue
            if who is None:
                inputs.errors[str(path)] = "工单身份无效。"
                continue
            work_scope, _ = scope(order, who, summary=False)
            found, queue = order_cards(path, order, approvals)
            queues.append({"scope": work_scope, **queue})
            alerts.extend({"scope": work_scope, **item} for item in found)
        if self.options.decisions.is_file() and (report := inputs.read(self.options.decisions)):
            who = identity(report)
            decision_cards = records(report.get("cards"))
            if decision_cards and who is None:
                inputs.errors[str(self.options.decisions)] = "待拍板卡身份无效。"
            if who is not None:
                pending_scope, _ = scope(report, who, summary=False)
                for item in decision_cards:
                    name = item.get("title")
                    status = str(item.get("status") or "待拍板")
                    if not isinstance(name, str) or status not in ("待拍板", "pending", "PENDING", "OPEN", "open"):
                        continue
                    alerts.append({"scope": pending_scope, **card(
                        "MAYOR_DECISION", name, "warning", str(item.get("context") or "待市长确认。"),
                        str(self.options.decisions), obj=str(item.get("id") or name), owner="总控/市长",
                        action=str(item.get("recommendation") or "按原审批流程合并确认。"))})
        current = {}
        changes = []
        for alert in alerts:
            key = (*alert["scope"], alert["code"], alert["object"])
            signal = (alert["severity"], alert["reason"], alert["detail"])
            current[key] = signal
            if self.order_signals.get(key) != signal:
                changes.append({**alert, "status": "active",
                                "change": "reason_changed" if key in self.order_signals else "new"})
        self.order_signals = current
        return changes, queues

    def poll(self, *, watch: bool) -> dict:
        self.inputs.errors = {}
        changes = self.audits()
        order_events, queues = self.work()
        if not watch:
            recovered = [item for item in changes if item["status"] == "resolved"]
            changes = [{**item, "change": "current"} for item in self.active.values()] + recovered
        unbound = [self.unbound_details[source] for source in sorted(self.unbound_details)]
        if unbound and (not watch or unbound != self.previous_unbound):
            count = sum(item["listed_count"] for item in unbound)
            notice = card("OPS_UNBOUND_DETAILS", "专科详情待核时间绑定", "info",
                          f"{len(unbound)} 份文件列出 {count} 条待核发现。", unbound[0]["source"],
                          obj="专科详情资料", action="在专科详情待绑定清单查看来源、条数与原因。")
            changes.append({**notice, "scope": ("diagnostic", "unbound_details"),
                            "status": "diagnostic", "change": "updated" if watch else "current",
                            "sources": [item["source"] for item in unbound]})
        self.previous_unbound = unbound
        payload = {"schema_version": 1, "events": sorted([*changes, *order_events],
                   key=lambda item: (-SEVERITIES[item["severity"]], item["object"], item["code"])),
                   "work_orders": queues, "traffic_trends": list(self.metrics.values()),
                   "unbound_details": unbound,
                   "input_errors": self.inputs.errors}
        return payload


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="只读汇总现有审计摘要、工单回执和待拍板记录。")
    parser.add_argument("--audit-dir", type=Path, default=ROOT / "logs" / "snapshot",
                        help="audit_summary*.json 和其引用的同目录 audit_*.json")
    parser.add_argument("--orders-dir", type=Path, default=ROOT / "logs" / "work-orders",
                        help="正式工单 JSON 目录")
    parser.add_argument("--approval-dir", type=Path, default=ROOT / "logs" / "plans",
                        help="正式 *.approval.json 目录")
    parser.add_argument("--decisions", type=Path, default=ROOT / "logs" / "pending-decisions.json",
                        help="已有待拍板卡 JSON")
    parser.add_argument("--watch", action="store_true", help="检测本地文件变化，逐行输出 JSON，Ctrl+C 退出")
    parser.add_argument("--interval", type=float, default=5.0, metavar="SECONDS",
                        help="watch 的本地轮询间隔，默认 5 秒")
    args = parser.parse_args(argv)
    if number(args.interval) is None or args.interval <= 0:
        parser.error("--interval 必须是有限正数")
    return args


def main(argv: list[str] | None = None) -> int:
    options = parse_args(argv)
    feed = Feed(options)
    previous = None
    try:
        while True:
            payload = feed.poll(watch=options.watch)
            state = {key: value for key, value in payload.items() if key != "events"}
            if not options.watch or payload["events"] or state != previous:
                print(json.dumps(payload, ensure_ascii=False, allow_nan=False), flush=True)
            if not options.watch:
                return int(bool(payload["input_errors"]))
            previous = state
            time.sleep(options.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
