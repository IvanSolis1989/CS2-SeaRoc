"""读档步骤清单。只读工单；历史候选和 verify 现场证据各自保留。"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPORT_FILE = "restore-steps.json"
CITY_KEYS = ("save_id", "synthetic")
ORDER_KEYS = (*CITY_KEYS, "wo_id", "run_id", "revision", "snapshot_sha256")
CHECKPOINT_KEYS = (*CITY_KEYS, "wo_id", "run_id", "revision", "frame", "saved_at", "session_guid")
LOAD_KEYS = ("session_guid", "load_generation", "instigator_guid", "loaded_frame")
RESTORE_KEYS = ("slot", "new_revision", "started_at", "at", "from_frame", "source_loaded", "edits", "lock", "checkpoint", "loaded")


def _span(value: Any) -> tuple[int, int] | None:
    """保留 C# 第 7 位小数和 Python 秒级写法各自的精度，统一为 UTC 纳秒区间。"""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", value)
    if not match:
        return None
    base, fraction, offset = match.groups()
    fraction = fraction or ""
    try:
        stamp = datetime.fromisoformat(base + ("+00:00" if offset == "Z" else offset))
        delta = stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None
    low = (delta.days * 86400 + delta.seconds) * 10**9 + int(fraction.ljust(9, "0"))
    return low, low + 10 ** (9 - len(fraction))


def _time_order(a: Any, b: Any) -> int | None:
    left, right = _span(a), _span(b)
    if left is None or right is None:
        return None
    if left[1] <= right[0]:
        return -1
    if right[1] <= left[0]:
        return 1
    return 0


def _city(record: dict[str, Any]) -> tuple[Any, Any]:
    return record.get("save_id"), record.get("synthetic")


def _revision(value: Any) -> bool:
    return type(value) is int and value > 0


def _frame(value: Any) -> bool:
    return type(value) is int and value >= 0


def load_identity(session: dict[str, Any]) -> dict[str, Any]:
    return dict(zip(LOAD_KEYS, (session.get("sessionGuid"), session.get("loadGeneration"),
                                session.get("instigatorGuid"), session.get("loadedFrameIndex"))))


def _valid_load(value: Any) -> bool:
    return (isinstance(value, dict) and _frame(value.get("load_generation")) and _frame(value.get("loaded_frame"))
            and all(isinstance(value.get(key), str) and value[key].strip("0- ") for key in ("session_guid", "instigator_guid")))


def _generation(revision: int, history: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((event for event in reversed(history) if event["new_revision"] <= revision), None)


def _membership(result: dict[str, Any], cutoff: dict[str, Any], history: list[dict[str, Any]],
                barriers: list[dict[str, Any]]) -> tuple[bool | None, str]:
    """发送记录在哪条时间线上。回到更早时间线时，逐次查它实际载入的那份档。"""
    evidence = ""
    sent_revision = result["sent_revision"]
    while event := _generation(cutoff["revision"], history):
        floor = event["new_revision"]
        if sent_revision >= floor:
            break
        checkpoint = event.get("checkpoint") or {}
        revision = checkpoint.get("revision")
        if not _revision(revision) or revision >= floor:
            return None, f"r{floor} 的历史读档缺目标基准证据"
        if cutoff.get("session_guid") != checkpoint.get("session_guid"):
            return None, f"r{floor} 的历史读档存档血统无法匹配"
        evidence += f"经 r{floor} 载入的基准档："
        cutoff = checkpoint

    epoch = _generation(sent_revision, history)
    if epoch and _time_order(result.get("sent_at"), epoch.get("at")) == -1:
        return None, evidence + "发送时间早于发送 revision 对应的读档确认"
    if epoch and epoch["new_revision"] > cutoff["revision"]:
        return False, evidence + f"发送属于后来载入的 r{epoch['new_revision']} 时间线"

    sent_frame, frame = result.get("sent_frame"), cutoff.get("frame")
    by_time = _time_order(result.get("sent_at"), cutoff.get("saved_at"))
    for event in barriers:
        if (_time_order(event.get("at"), cutoff.get("saved_at")) != 1
                and _time_order(result.get("sent_at"), event.get("at")) != 1):
            return None, evidence + "中间有改绑存档或人工关闭未确认读档，时间线须复核"
    if _frame(sent_frame) and _frame(frame) and sent_frame != frame:
        before = sent_frame < frame
        if by_time and (by_time < 0) != before:
            return None, evidence + "帧号与带时区的发送时间顺序冲突"
        return before, evidence + ("发送帧早于界线" if before else "发送帧晚于界线")
    if by_time:
        return by_time < 0, evidence + ("发送时间早于界线" if by_time < 0 else "发送时间晚于界线")
    return None, evidence + ("同一时间精度内无法区分先后" if by_time == 0 else "缺帧号或带时区的有效时间")


def _assess(step: dict[str, Any], source: dict[str, Any], target: dict[str, Any],
            history: list[dict[str, Any]], barriers: list[dict[str, Any]], order_revision: int) -> tuple[str, dict[str, Any]]:
    result, state = step["result"], step["state"]
    sent_revision = result.get("sent_revision")
    hints = ("sent_at", "sent_frame", "sent_revision", "start_frame", "response")
    recorded = any(key in result for key in hints) or step.get("was_sent") or step.get("was_built") or step.get("attempts") != 0
    if step.get("route") is None:
        return "NOT_A_WRITE_STEP", {}
    if state == "pending" and not recorded:
        return "NOT_SENT", {}
    if state != "ok" or not _revision(sent_revision) or sent_revision > min(order_revision, source["revision"]):
        return "REVIEW_REQUIRED", {"reason": "缺已完成和同一时间线发送的记录"}
    if step.get("route") == "/sim/run":
        return "REVIEW_REQUIRED", {"reason": "推进模拟可跨多个时段，需按实际结束帧复核"}

    source_status = source.get("status")
    unknown_source = not _frame(source.get("frame")) or source_status in ("LOAD_NOT_IN_LEDGER", "LOAD_IDENTITY_UNAVAILABLE")
    source_epoch, target_epoch = (_generation(point["revision"], history) for point in (source, target))
    if (not barriers and source_status == "LOAD_MATCHED" and source_epoch and source_epoch == target_epoch
            and sent_revision < source_epoch["new_revision"]):
        return "SHARED_HISTORY", {"reason": f"读档前后均继承 r{source_epoch['new_revision']} 载入的历史"}

    source_cutoff = {**source, "frame": None} if unknown_source else source
    at_source, source_reason = _membership(result, source_cutoff, history, barriers)
    at_target, target_reason = _membership(result, target, history, barriers)
    evidence = {"in_recorded_source_history": at_source, "in_checkpoint_history": at_target,
                "source_frame_observed": _frame(source.get("frame")), "source_status": source.get("status"),
                "before_restore_reason": source_reason, "checkpoint_reason": target_reason}
    if at_target is True:
        return "IN_CHECKPOINT_HISTORY", evidence
    if unknown_source:
        if at_target is False and _time_order(result.get("sent_at"), source.get("saved_at")) != 1:
            return "AFTER_CHECKPOINT_SOURCE_UNOBSERVED", evidence
        return "REVIEW_REQUIRED", evidence
    if at_source is False:
        return "ALREADY_OUTSIDE_SOURCE", evidence
    if at_source is True and at_target is False:
        return "ROLLED_BACK_BY_TIME", evidence
    return "REVIEW_REQUIRED", evidence


def _load_order(path: Path, event: dict[str, Any]) -> dict[str, Any] | None:
    order = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(order, dict) or not order.get("save_id") or type(order.get("synthetic")) is not bool:
        raise ValueError("工单缺有效存档身份")
    if _city(order) != _city(event["lock"]):
        return None
    steps, orphaned = order.get("steps"), order.get("orphaned", [])
    if (not _revision(order.get("revision")) or order.get("wo_id") != path.stem or not _revision(order.get("phase"))
            or not order.get("run_id") or not isinstance(steps, list) or not isinstance(orphaned, list)
            or any(not isinstance(step, dict) or not isinstance(step.get("op_id"), str) or not step["op_id"]
                   or not isinstance(step.get("result"), dict) or not isinstance(step.get("state"), str)
                   or "route" not in step or type(step.get("attempts")) is not int for step in (*steps, *orphaned))):
        raise ValueError("工单或步骤记录格式有误")
    if len({step["op_id"] for step in (*steps, *orphaned)}) != len(steps) + len(orphaned):
        raise ValueError("工单内步骤编号重复")
    return order


def collect(folder: Path, event: dict[str, Any], ledger_history: list[dict[str, Any]]) -> dict[str, Any]:
    """在读档台账落成前，以仍被写锁保护的工单记录生成清单。"""
    target = event["checkpoint"]
    source = {"revision": event["lock"]["revision"], "frame": event["from_frame"], "saved_at": event["started_at"],
              "session_guid": target.get("session_guid")}
    history = sorted((item for item in ledger_history if isinstance(item, dict) and item.get("action") == "restore"
                      and isinstance(item.get("lock"), dict) and _city(item["lock"]) == _city(target)
                      and _revision(item.get("new_revision")) and item["new_revision"] < event["new_revision"]),
                     key=lambda item: item["new_revision"])
    barriers = []
    for item in ledger_history:
        if not isinstance(item, dict):
            continue
        pending = _object(item.get("pending"))
        if ((item.get("action") == "rebind" and _city(item) == _city(target))
                or (item.get("action") == "resolve" and pending.get("kind") == "restore"
                    and _city(_object(pending.get("lock"))) == _city(target))):
            barriers.append(item)
    rebound = next((item for item in reversed(barriers) if item["action"] == "rebind"), None)
    last_restore = history[-1] if history else None
    known = (last_restore or {}).get("loaded")
    if rebound and last_restore and _time_order(last_restore.get("at"), rebound.get("at")) != 1:
        known = None  # 上次受程序确认的读档属于改绑前的血统
    source_loaded = event.get("source_loaded")
    if not _frame(source["frame"]):
        source["status"] = "SOURCE_NOT_LOADED"
    elif (source_loaded is not None and not _valid_load(source_loaded)) or (known is not None and not _valid_load(known)):
        source["status"] = "LOAD_IDENTITY_UNAVAILABLE"
    elif known and source_loaded != known:
        source["status"] = "LOAD_NOT_IN_LEDGER"
    else:
        source["status"] = "LOAD_MATCHED" if known else "FRAME_ONLY"
    issues, orders = [], []
    if not folder.is_dir():
        issues.append(f"没有工单目录 {folder}，无法确认历史覆盖范围")
    for path in sorted(folder.glob("*.json")):
        try:
            order = _load_order(path, event)
        except (OSError, ValueError) as exc:
            issues.append(f"{path.name}：{exc}")
            continue
        if order is None:
            continue
        rows = []
        current = len(order["steps"])
        origin_matches = rebound is None or _time_order(order.get("compiled_at"), rebound.get("at")) == 1
        for i, step in enumerate((*order["steps"], *order.get("orphaned", []))):
            status, evidence = _assess(step, source, target, history, barriers, order["revision"])
            if not origin_matches and status not in ("NOT_SENT", "NOT_A_WRITE_STEP"):
                status = "REVIEW_REQUIRED"
                evidence["reason"] = "工单未证明在改绑后编制"
            rows.append({"op_id": step["op_id"], "seq": step.get("seq"), "route": step["route"],
                         "kind": (step.get("expect") or {}).get("kind") if isinstance(step.get("expect"), dict) else None,
                         "state": step["state"], "attempts": step["attempts"], "status": status, "orphaned": i >= current,
                         "sent": {key: step["result"][key] for key in ("sent_frame", "sent_at", "sent_revision", "start_frame", "target_frame")
                                  if key in step["result"]},
                         "timing_evidence": evidence, "site_status": "NOT_CHECKED"})
        canonical = json.dumps(order, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        orders.append({**{key: order.get(key) for key in ORDER_KEYS}, "phase": order["phase"], "file": str(path),
                       "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(), "steps": rows,
                       "binding": {"compiled_at": order.get("compiled_at"), "applicable": origin_matches,
                                   "rebound": rebound is not None, "rebound_at": rebound and rebound.get("at")}})
    if not orders and not issues:
        issues.append("本存档没有可用工单记录")
    return {"schema_version": 1, "restore": {key: event.get(key) for key in RESTORE_KEYS},
            "source_status": source["status"], "work_orders": sorted(orders, key=lambda order: (order["phase"], order["wo_id"])), "issues": issues}


def summary(report: dict[str, Any], path: Path) -> dict[str, Any]:
    counts = Counter(step["status"] for order in report["work_orders"] for step in order["steps"])
    checked = Counter(step["site_status"] for order in report["work_orders"] for step in order["steps"] if step.get("site_evidence"))
    missing = checked["MISSING_ON_SITE"]
    source_unknown = counts["AFTER_CHECKPOINT_SOURCE_UNOBSERVED"]
    return {"file": str(path), "orders": len(report["work_orders"]), "counts": dict(counts), "site_counts": dict(checked),
            "source_status": report.get("source_status"),
            "confirmed_missing": missing if checked else None,
            "issue_count": len(report["issues"]),
            "summary": (f"{len(report['work_orders'])} 张工单，{counts['ROLLED_BACK_BY_TIME'] + source_unknown} 步按时序待复核是否退回，"
                        f"{counts['REVIEW_REQUIRED']} 步历史证据待复核。"
                        + (f"其中 {source_unknown} 步的读档前时间线无法核实，只有历史发送证据。" if source_unknown else "")
                        + (f"已现场核对 {sum(checked.values())} 步，{missing} 步原记完成、现场缺失。" if checked else "现场尚未核对。")
                        + (f"另有 {len(report['issues'])} 项来源问题。" if report["issues"] else "")),
            "evidence": "本地工单只能证明记录中的发送和完工，现场须用同次读档后的 verify 核对，手工改动未计。"}


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def apply_verification(report: dict[str, Any], receipt: dict[str, Any], *, before: str | None = None) -> None:
    """只并入绑定原始工单、同一读档实例和稳定帧的划区现场核对。"""
    verification = _object(receipt.get("verification"))
    order = next((item for item in report["work_orders"] if item["wo_id"] == receipt.get("wo_id")), None)
    actual = _object(verification.get("work_order"))
    if not order or any(order[key] != actual.get(key) for key in (*ORDER_KEYS, "sha256")):
        raise ValueError("verify 与读档时留存的工单身份或内容不一致")
    binding = order.get("binding") or {}
    if binding.get("applicable") is not True:
        raise ValueError("原工单缺少改绑后编制证据，无法把现场缺项归到这张工单")
    event, grid = report["restore"], _object(verification.get("zoning_grid"))
    loaded = _object(event.get("loaded"))
    begin, end, final = (_object(grid.get(key)) for key in ("before", "after", "final"))
    checked_at = verification.get("checked_at")
    if (_time_order(checked_at, event.get("at")) != 1 or (before is not None and _time_order(checked_at, before) != -1)
            or grid.get("status") != "verified" or not _valid_load(loaded) or not _revision(grid.get("total"))
            or grid.get("checked") != grid["total"] or not _frame(begin.get("frame"))
            or any(item.get("paused") is not True or item.get("frame") != begin["frame"]
                   or any(loaded.get(key) is None or item.get(key) != loaded[key] for key in LOAD_KEYS)
                   for item in (begin, end, final))):
        raise ValueError("verify 缺少同次读档和同一暂停帧的证据")

    matched = {status: set(receipt[key]) for key, status in (("built", "PRESENT_ON_SITE"), ("missing", "MISSING_ON_SITE"),
               ("deviated", "DEVIATED_ON_SITE"), ("unverifiable", "UNVERIFIABLE_ON_SITE"))
               if isinstance(receipt.get(key), list) and all(isinstance(op, str) for op in receipt[key])}
    lost = receipt.get("recorded_ok_but_missing")
    if (len(matched) != 4 or not isinstance(lost, list) or any(not isinstance(op, str) for op in lost)
            or not set(lost) <= matched["MISSING_ON_SITE"]):
        raise ValueError("verify 缺少完整、相符的步骤读回结果")
    zoning = [step for step in order["steps"] if step["kind"] in ("zone", "dezone") and (step["orphaned"] or step["route"])]
    rows = [step for step in zoning if not step["orphaned"]]
    reconciled = [(step, [status for status, ops in matched.items() if step["op_id"] in ops]) for step in rows]
    if len(zoning) != grid["total"] or any(len(statuses) != 1 for _, statuses in reconciled):
        raise ValueError("verify 划区核对数量或步骤分类与留存工单不符")
    for step, (status,) in reconciled:
        if status == "MISSING_ON_SITE" and step["op_id"] not in lost:
            status = "MISSING_WITHOUT_COMPLETION_RECORD"
        elif status == "MISSING_ON_SITE" and binding.get("rebound") and _time_order(step["sent"].get("sent_at"), binding.get("rebound_at")) != 1:
            status = "MISSING_WITHOUT_BOUND_COMPLETION_RECORD"
        step.update(site_status=status, site_evidence={"checked_at": checked_at, "frame": begin["frame"]})
