"""Run explicitly named steps from one compiled work order."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent.parent / "z2")]

import drv  # noqa: E402
import plan_executor as pe  # noqa: E402
import rollback_slots  # noqa: E402
import work_order_lock  # noqa: E402
from _common import load_json  # noqa: E402


def _order_path(phase, op_ids, proposal, wo):
    folder = ROOT / "logs" / "work-orders"
    if wo is not None:
        return wo.resolve()
    if proposal is not None:
        if not proposal or proposal != Path(proposal).name or ":" in proposal or "\\" in proposal:
            raise ValueError("--proposal 须为方案编号；指定文件路径请用 --wo")
        return folder / f"{proposal}-p{phase}.json"
    matches = []
    for path in sorted(folder.glob(f"*-p{phase}.json")):
        order = load_json(str(path))
        if order["phase"] == phase and set(op_ids) <= {step["op_id"] for step in order["steps"]}:
            matches.append(path)
    if len(matches) != 1:
        raise ValueError(f"第 {phase} 期包含所列步骤的工单有 {len(matches)} 张，请明确 --proposal 或 --wo")
    return matches[0]


def _target(order, phase, op_id):
    if type(order["phase"]) is not int or order["phase"] != phase:
        raise ValueError(f"工单期次与命令中的第 {phase} 期不符")
    matches = [step for step in order["steps"] if step["op_id"] == op_id]
    if len(matches) != 1:
        raise ValueError(f"工单内 {op_id} 须恰好出现一次，实际 {len(matches)} 次")
    return matches[0]


def _unsent(step):
    recorded_send = step.get("was_sent") or any(key in step["result"] for key in ("sent_at", "sent_frame", "sent_revision"))
    return step["state"] == "pending" and step["attempts"] == 0 and not recorded_send


def _pending_target(step):
    if step["state"] == "ok":
        return False
    if not _unsent(step):
        raise ValueError(f"{step['op_id']} 的工单记录不是未发送的待办；请回读上次结果，勿重发")
    return True


def _save_baseline(token):
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "rollback_slots.py"),
         "save", "--lock-token", token],
        cwd=ROOT, capture_output=True, encoding="utf-8", check=False,
    )
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"code": "BASELINE_NO_RECEIPT", "exit_code": completed.returncode}
    if not isinstance(result, dict):
        return {"code": "BASELINE_NO_RECEIPT", "exit_code": completed.returncode}
    if result.get("code") == "SAVED" and (completed.returncode or not result.get("slot")):
        return {"code": "BASELINE_NOT_CONFIRMED", "exit_code": completed.returncode}
    return result


def _run_step(path, token, slot, op_id):
    return pe.run(path, token, slot, max_ops=1, max_seconds=10**9,
                  wanted=lambda item: item["op_id"] == op_id and item["state"] != "ok", brief=False)


def _receipt(phase, result):
    folder = ROOT / "logs" / "release-tools" / "z3"
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", prefix=f"r{phase}_", suffix=".json", dir=folder,
                            encoding="utf-8", delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, default=str)
        stream.write("\n")
        return Path(stream.name)


def _run(path, phase, op_id, proposal=None):
    order = load_json(str(path))
    _check_proposal(order, proposal)
    if not _pending_target(_target(order, phase, op_id)):
        print(f"ALREADY_COMPLETE {op_id} sent=0（工单已记完成）")
        return 0

    token = drv.take(order)
    try:
        if load_json(str(path)) != order:
            raise ValueError("取得工单锁时工单已经变化；请重新核对目标及身份")
        baseline = _save_baseline(token)
        if baseline.get("code") != "SAVED":
            final = {**baseline, "sent": 0, "requested_op_id": op_id}
            receipt = _receipt(phase, final)
            print(f"{phase} {final.get('code')} sent=0 op={op_id} 回执={receipt}")
            return 1
        result = _run_step(path, token, baseline["slot"], op_id)
        step = _target(load_json(str(path)), phase, op_id)
        final = {**result, "baseline_slot": baseline["slot"], "requested_op_id": op_id, "step_state": step["state"]}
        receipt = _receipt(phase, final)
        print(f"{phase} {result['code']} sent={result['sent']} op={op_id} state={step['state']} 回执={receipt}")
        return 0 if result["code"] in ("PHASE_DONE", "PHASE_PARTIAL") and step["state"] == "ok" else 1
    finally:
        drv.drop(token)


def _check_proposal(order, proposal):
    if proposal is not None and order.get("proposal_id") != proposal:
        raise ValueError(f"命令指定方案 {proposal}，工单内登记方案为 {order.get('proposal_id')!r}，请核对工单")


def _batch_receipt(phase, result):
    receipt = _receipt(phase, result)
    print(f"{phase} {result['code']} sent={result['sent']} 回执={receipt}")
    return 0 if result["code"] == "BATCH_COMPLETE" else 1


def _preview_cleared(preview):
    if not isinstance(preview, dict) or preview.get("preview") is not True or preview.get("applied") is not False:
        return False
    unchanged = preview.get("unchanged") or {}
    if not isinstance(unchanged, dict):
        return False
    residue = unchanged.get("residue") or {}
    return (unchanged.get("status") == "PASS" and unchanged.get("changed") == []
            and isinstance(residue, dict)
            and all(type(residue.get(key)) is int and residue[key] == 0 for key in ("temp", "errorMarkers", "definitions")))


def _can_continue(result, step):
    if result["sent"] or not _unsent(step):
        return False
    if result["code"] == "DEPENDENCY_PENDING" or (
            result["code"] == "PHASE_PARTIAL" and result.get("blocked", {}).get(step["op_id"]) == "DEPENDENCY_PENDING"):
        return True  # 原执行器在预演前就根据工单依赖拒绝本步。
    reason = result.get("reason") or {}
    if not isinstance(reason, dict):
        return False
    if result["code"] == "PREVIEW_FAILED":
        return pe._skippable(pe.Halt(result["code"], reason), step["expect"]["kind"])
    recorded = step["result"]
    if result["code"] == "STOP_LINE":
        related = reason.get("related")
        return (reason.get("op") == step["op_id"] and isinstance(related, list) and bool(related)
                and not recorded.get("cleared_growables")
                and ("preview" not in recorded or _preview_cleared(recorded["preview"])))
    if result["code"] not in ("PREVIEW_BLOCKED", "NEEDS_APPROVAL", "PREVIEW_WARNING"):
        return False
    preview = reason.get("body") if reason.get("status") == 200 else recorded.get("preview")
    return _preview_cleared(preview)


def _archive(saver, progress):
    archive = saver.archive()
    progress["archives"].append(archive)
    return archive["ok"]


def _run_batch(path, phase, op_ids, proposal, *, stop_on_refusal=False):
    if len(set(op_ids)) != len(op_ids):
        raise ValueError("同一批点名步骤不可重复")
    order = load_json(str(path))
    _check_proposal(order, proposal)
    pending = [op_id for op_id in op_ids if _pending_target(_target(order, phase, op_id))]
    progress = {"requested_op_ids": op_ids, "already_complete": [op_id for op_id in op_ids if op_id not in pending],
                "steps": [], "refused": [], "archives": [], "sent": 0}
    if not pending:
        return _batch_receipt(phase, {**progress, "code": "BATCH_COMPLETE"})

    token = drv.take(order)
    try:
        if load_json(str(path)) != order:
            raise ValueError("取得工单锁时工单已经变化；请重新核对目标及身份")
        baseline = _save_baseline(token)
        if baseline.get("code") != "SAVED":
            return _batch_receipt(phase, {**progress, **baseline})
        slot = progress["baseline_slot"] = baseline["slot"]
        saver = rollback_slots.Rollback(token)
        facilities = 0
        unsaved = False
        for op_id in pending:
            result = _run_step(path, token, slot, op_id)
            step = _target(load_json(str(path)), phase, op_id)
            progress["steps"].append({**result, "requested_op_id": op_id, "step_state": step["state"]})
            progress["sent"] += result["sent"]
            if result["code"] not in ("PHASE_DONE", "PHASE_PARTIAL") or step["state"] != "ok":
                if _can_continue(result, step):
                    progress["refused"].append(op_id)
                    if stop_on_refusal:
                        progress.update(stopped_at=op_id, stop_code=result["code"])
                        break
                    continue
                return _batch_receipt(phase, {**progress, "code": "BATCH_STOPPED", "stopped_at": op_id,
                                               "stop_code": result["code"]})
            if result["sent"]:
                unsaved = True
                if step["route"] in ("/build/place", "/build/place/shoreline") and step["expect"]["kind"] == "building":
                    facilities += 1
            if facilities == 5:
                if not _archive(saver, progress):
                    return _batch_receipt(phase, {**progress, "code": "BATCH_ARCHIVE_INCOMPLETE"})
                facilities, unsaved = 0, False
        if unsaved and not _archive(saver, progress):
            return _batch_receipt(phase, {**progress, "code": "BATCH_ARCHIVE_INCOMPLETE"})
        if progress["refused"]:
            return _batch_receipt(phase, {**progress, "code": "BATCH_PARTIAL"})
        return _batch_receipt(phase, {**progress, "code": "BATCH_COMPLETE"})
    finally:
        drv.drop(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description="在同一期已编工单内按顺序办理点名步骤。游戏须由获授权的施工席事先停稳。")
    parser.add_argument("phase", type=int, help="分期期次")
    parser.add_argument("op_id", nargs="+", help="同一张工单内的步骤编号，按给出的顺序办理")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--proposal", help="方案编号；默认查找相同期次、包含全部点名步骤的唯一工单")
    source.add_argument("--wo", type=Path, help="指定已编制的工单 JSON 路径")
    parser.add_argument("--stop-on-refusal", action="store_true", help="批次步骤未成功时停止后续步骤")
    args = parser.parse_args(argv)
    try:
        path = _order_path(args.phase, args.op_id, args.proposal, args.wo)
        if len(args.op_id) == 1:
            return _run(path, args.phase, args.op_id[0], args.proposal)
        return _run_batch(path, args.phase, args.op_id, args.proposal, stop_on_refusal=args.stop_on_refusal)
    except (OSError, ValueError, KeyError, work_order_lock.LockError) as exc:
        print(f"工单未完成。{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
