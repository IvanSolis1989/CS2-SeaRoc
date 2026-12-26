"""Scope, freshness and durable send fence for an explicitly approved single zoning trial."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import source_contract as sc
import work_order_lock
from _common import identity_of, now_iso


APPROVAL_FIELD = "zoning_pilot"
EXCEPTION = "stopped_per_1000:4"
STOP_KEYS = ("deadlocks", "no_water", "no_power", "sewage_backup")


class Rejected(ValueError):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scope(approval: dict, *, approval_path: Path, proposal: str, first: tuple, phase: int,
          plan_sha: str, list_sha: str) -> dict:
    batch, ops = first
    expected = {"schema_version": 1, "plan_sha256": plan_sha, "list_sha256": list_sha,
                "batch_id": batch, "phase": phase, "exception": EXCEPTION}
    grant = approval.get(APPROVAL_FIELD)
    if (approval_path.name != f"{proposal}.approval.json" or len(ops) != 1 or not isinstance(grant, dict)
            or type(grant.get("schema_version")) is not int or type(grant.get("phase")) is not int
            or grant.get("step_id") != next(iter(ops)) or any(grant.get(k) != v for k, v in expected.items())
            or not all(isinstance(grant.get(k), str) and grant[k].strip() for k in ("approved_by", "evidence"))):
        raise Rejected("PILOT_AUTHORITY", "正式批准没有登记此版本原清单首批唯一框的停驶 4 局部试放授权")
    return grant


def paused_stamp(state: dict) -> dict:
    sim = state.get("simulation") or {}
    native = state.get("session") or {}
    frame = sim.get("frameIndex")
    if (state.get("cityLoaded") is not True or state.get("isLoading") is not False or sim.get("paused") is not True
            or any(type(sim.get(k)) not in (float, int) or sim[k] != 0 for k in ("selectedSpeed", "effectiveSpeed"))
            or type(frame) is not int or frame < 0 or not sc.compare_capture_sessions(native, native)[0]
            or type(native.get("editsSinceCheckpoint")) is not int or native["editsSinceCheckpoint"] < 0):
        raise Rejected("PILOT_SCENE", "试放须核实游戏已暂停、选速与有效速度均 0，且有原生帧、载入与编辑计数")
    return {"frame": frame, "session_id": native["sessionGuid"], "load_generation": native["loadGeneration"],
            "edit_count": native["editsSinceCheckpoint"]}


def native_snapshot(snapshot: dict) -> dict:
    state = snapshot.get("state") or {}
    stamp = paused_stamp(state)
    native = state["session"]
    coverage = snapshot.get("coverage") or {}
    if (snapshot.get("source") != "cs2mcp-bridge" or snapshot.get("collector") != "capture_snapshot.py"
            or coverage.get("scope") != "full" or coverage.get("complete") is not True or coverage.get("problems") != []
            or any(type(coverage.get(f"{end}_frame")) is not int or coverage[f"{end}_frame"] != stamp["frame"]
                   or coverage.get(f"{end}_paused") is not True or not sc.compare_capture_sessions(native, coverage.get(f"session_{end}"))[0]
                   or type(coverage[f"session_{end}"].get("editsSinceCheckpoint")) is not int
                   or coverage[f"session_{end}"]["editsSinceCheckpoint"] != stamp["edit_count"] for end in ("start", "end"))):
        raise Rejected("PILOT_SCENE", "正式快照未核实首尾同一载入、同一暂停帧且编辑数相同")
    return stamp


def clean_stop_lines(seen: dict) -> bool:
    return all(type(seen.get(k)) is int and seen[k] == 0 for k in STOP_KEYS)


def require_unused(step: dict) -> None:
    result = step.get("result")
    if (step.get("state") != "pending" or type(step.get("attempts")) is not int or step["attempts"] != 0
            or step.get("was_sent", False) is not False or step.get("was_built", False) is not False
            or not isinstance(result, dict) or any(key not in ("blocked", "last_blocked", "preview") for key in result)
            or any(k in step for k in ("sent_at", "sent_frame", "sent_revision"))):
        raise Rejected("PILOT_ORDER_USED", "目标步骤已有发送、执行或结果未定的记录")


def preview_passed(status: int, info: Any) -> bool:
    """The native zone tool reports cell differences and cleanup, not game validation."""
    if (status != 200 or not isinstance(info, dict) or info.get("verdict") != "pass" or info.get("operation") != "zone_area"
            or info.get("preview") is not True or info.get("applied") is not False or info.get("ok") is not True):
        return False
    coverage, unchanged, zoning, demolition, detail, result = (
        info.get(k) for k in ("coverage", "unchanged", "zoning", "willDemolish", "demolition", "result"))
    if not all(isinstance(block, dict) for block in (coverage, unchanged, zoning, demolition, detail, result)):
        return False
    residue = unchanged.get("residue")
    zeros = ((info, "errorCount"), (info, "willHide"), (zoning, "occupiedCells"),
             (demolition, "count"), (demolition, "buildings"), (detail, "collateralCount"),
             (detail, "collateralBuildings"), (detail, "rebuiltRoadCount"), (result, "createdCount"),
             (result, "deletedCount"), *((residue, k) for k in ("temp", "errorMarkers", "definitions")))
    empty = ((info, "errors"), (unchanged, "changed"), (demolition, "items"), (detail, "target"),
             (detail, "collateral"), (detail, "rebuiltRoads"), (result, "created"), (result, "deleted"))
    return (coverage.get("gameValidated") is False and unchanged.get("status") == "PASS"
            and type(zoning.get("changedCells")) is int and zoning["changedCells"] > 0
            and all(isinstance(block, dict) and type(block.get(k)) is int and block[k] == 0 for block, k in zeros)
            and all(block.get(k) == [] for block, k in empty)
            and all(block.get(k) is False for block, k in ((demolition, "truncated"), (detail, "truncated"),
                                                           (result, "createdTruncated"), (result, "deletedTruncated"))))


def fence_path(lock_path: Path, identity: dict, proposal: str) -> Path:
    city = json.dumps([identity["save_id"], identity["synthetic"]], ensure_ascii=False)
    return (work_order_lock.ledger_path(lock_path).parent / "zoning-pilots"
            / hashlib.sha256(city.encode()).hexdigest() / hashlib.sha256(proposal.encode()).hexdigest())


def read_attempt(path: Path) -> dict | None:
    try:
        attempt = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(attempt, dict) or not isinstance(attempt.get("bindings"), dict):
        raise Rejected("PILOT_REVIEW_REQUIRED", f"单次试放记录不完整：{path}")
    return attempt


def step_fenced(lock_path: Path, identity: dict, proposal: str, step: dict) -> bool:
    own = fence_path(lock_path, identity, proposal)
    for path in own.parent.glob("*"):
        if path.suffix:
            continue
        mark = read_attempt(path)
        if mark is None or any(mark["bindings"].get(k) != identity[k] for k in ("save_id", "synthetic")):
            continue
        if mark.get("rect") == step["expect"]["rect"] or path == own and mark["bindings"].get("step_id") == step["op_id"]:
            return True
    return False


def claim(path: Path, lock_path: Path, token: str, bindings: dict, details: dict) -> None:
    lock = work_order_lock.read_lock(lock_path)
    if (not lock or lock.get("token") != token or lock.get("owner") != "builder-ops"
            or any(lock.get(k) != bindings[k] for k in ("save_id", "synthetic", "revision", "run_id", "wo_id"))):
        raise Rejected("PILOT_LOCK", "发送前的正式工单锁与试放证据身份不符")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"at": now_iso(), "status": "ATTEMPT_RESERVED", "bindings": bindings, **details},
                         ensure_ascii=False)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise Rejected("PILOT_REVIEW_REQUIRED", "同一存档和方案已占用试放额度，等待独立回读和复测") from exc
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def retest_path(path: Path) -> Path:
    return path.with_suffix(".retest.json")


def verified_retest(path: Path, attempt: dict) -> bool:
    try:
        result = json.loads(retest_path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    return isinstance(result, dict) and result.get("status") == "VERIFIED" and result.get("attempt_sha256") == sha(path)
