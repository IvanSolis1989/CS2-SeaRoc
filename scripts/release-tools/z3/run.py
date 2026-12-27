"""Run one named step from an existing compiled work order."""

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
import work_order_lock  # noqa: E402
from _common import load_json  # noqa: E402


def _order_path(phase, op_id, proposal, wo):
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
        if order["phase"] == phase and any(step["op_id"] == op_id for step in order["steps"]):
            matches.append(path)
    if len(matches) != 1:
        raise ValueError(f"第 {phase} 期符合 {op_id} 的工单有 {len(matches)} 张，请明确 --proposal 或 --wo")
    return matches[0]


def _target(order, phase, op_id):
    if type(order["phase"]) is not int or order["phase"] != phase:
        raise ValueError(f"工单期次与命令中的第 {phase} 期不符")
    matches = [step for step in order["steps"] if step["op_id"] == op_id]
    if len(matches) != 1:
        raise ValueError(f"工单内 {op_id} 须恰好出现一次，实际 {len(matches)} 次")
    return matches[0]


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
    if proposal is not None and order.get("proposal_id") != proposal:
        raise ValueError(f"命令指定方案 {proposal}，工单内登记方案为 {order.get('proposal_id')!r}，请核对工单")
    step = _target(order, phase, op_id)
    if step["state"] == "ok":
        print(f"ALREADY_COMPLETE {op_id} sent=0（工单已记完成）")
        return 0
    result = step["result"]
    recorded_send = step.get("was_sent") or any(key in result for key in ("sent_at", "sent_frame", "sent_revision"))
    if step["state"] != "pending" or step["attempts"] != 0 or recorded_send:
        raise ValueError(f"{op_id} 的工单记录不是未发送的待办；请回读上次结果，勿重发")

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
        result = pe.run(path, token, baseline["slot"], max_ops=1, max_seconds=10**9,
                        wanted=lambda item: item["op_id"] == op_id and item["state"] != "ok", brief=False)
        step = _target(load_json(str(path)), phase, op_id)
        final = {**result, "baseline_slot": baseline["slot"], "requested_op_id": op_id, "step_state": step["state"]}
        receipt = _receipt(phase, final)
        print(f"{phase} {result['code']} sent={result['sent']} op={op_id} state={step['state']} 回执={receipt}")
        return 0 if result["code"] in ("PHASE_DONE", "PHASE_PARTIAL") and step["state"] == "ok" else 1
    finally:
        drv.drop(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description="按已编制的工单只办理点名的一步。游戏须由获授权的施工席事先停稳。")
    parser.add_argument("phase", type=int, help="分期期次")
    parser.add_argument("op_id", help="工单内的步骤编号")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--proposal", help="方案编号；默认查找相同期次、包含该步骤的唯一工单")
    source.add_argument("--wo", type=Path, help="指定已编制的工单 JSON 路径")
    args = parser.parse_args(argv)
    try:
        path = _order_path(args.phase, args.op_id, args.proposal, args.wo)
        return _run(path, args.phase, args.op_id, args.proposal)
    except (OSError, ValueError, KeyError, work_order_lock.LockError) as exc:
        print(f"工单未完成。{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
