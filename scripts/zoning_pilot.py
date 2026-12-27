"""Scope, freshness and durable send fence for an explicitly approved single zoning trial."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

import definition_evidence as definitions
import source_contract as sc
import work_order_lock
from _common import identity_of, now_iso


APPROVAL_FIELD = "zoning_pilot"
HISTORY_FIELD = "completed_order_history"
# Historical grant identifier. Current stopped-vehicle readings are monitoring data.
EXCEPTION = "stopped_per_1000:4"
STOP_KEYS = ("deadlocks", "no_water", "no_power", "sewage_backup")
_DIAGNOSTICS = {"blocked", "last_blocked", "preview"}
_SENT = {"sent_at", "sent_frame", "sent_revision"}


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
        raise Rejected("PILOT_AUTHORITY", "正式批准没有登记此版本原清单首批唯一框的局部试放授权")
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
            or not isinstance(result, dict) or result.keys() - _DIAGNOSTICS or step.keys() & _SENT):
        raise Rejected("PILOT_ORDER_USED", "目标步骤已有发送、执行或结果未定的记录")


def require_pilot_step(step: dict, order: dict, planned: dict, binding: dict, approval: dict,
                       history: dict | None, *, archive_root: Path) -> None:
    """A carried send marker can be reconciled only against the exact completed original."""
    if history is None or step.get("was_sent") is not True:
        require_unused(step)
        if history is not None:
            raise Rejected("PILOT_HISTORY_INVALID", "当前步骤没有与该原件对应的继承发送记录")
        return

    result = step.get("result")
    if (step.get("state") != "pending" or type(step.get("attempts")) is not int or step["attempts"] != 0
            or step.get("was_built", False) is not False or step.keys() & (_SENT | {"recheck", "under"})
            or not isinstance(result, dict) or result.keys() - _SENT - _DIAGNOSTICS):
        raise Rejected("PILOT_ORDER_USED", "当前步骤不是只继承历史发送标记的待办")
    phase = approval[APPROVAL_FIELD]["phase"]
    sent, frame = result.get("sent_revision"), result.get("sent_frame")
    revision, compiled = order.get("revision"), order.get("snapshot_frame")
    identity = {"save_id": binding["save_id"], "synthetic": False, "phase": phase,
                "proposal_id": approval["proposal_id"]}
    if (not all(type(v) is int for v in (sent, frame, revision, compiled))
            or not 0 < sent < revision <= binding["revision"] or not 0 <= frame < compiled <= binding["frame"]
            or any(type(order.get(k)) is not type(v) or order[k] != v for k, v in identity.items())
            or step.get("op_id") != binding["step_id"] or step.get("source") != binding["step_id"]
            or step.get("route") != "/build/zone" or step.get("expect") != planned["expect"]):
        raise Rejected("PILOT_HISTORY_INVALID", "待补步骤、继承发送时间或新工单身份与本次试放不符")

    proposal = identity["proposal_id"]
    if not isinstance(proposal, str) or re.fullmatch(r"[A-Za-z0-9_-]+", proposal) is None:
        raise Rejected("PILOT_HISTORY_INVALID", "方案编号不能定位正式归档")
    base = f"{proposal}-p{phase}"
    archive = archive_root.resolve() / "handoff" / f"{base}-r{sent}-history" / f"{base}.json"
    original = _completed_order(history, archive)
    approved = (approval, *(approval.get("records") or ()))
    known_plans = {row["plan_sha256"] for row in approved if isinstance(row, dict)
                   and isinstance(row.get("phases"), list) and phase in row["phases"]
                   and all(isinstance(row.get(k), str) and row[k].strip() for k in ("plan_sha256", "approved_by", "evidence"))}
    if (any(type(original.get(k)) is not type(v) or original[k] != v for k, v in identity.items())
            or type(original.get("revision")) is not int or original["revision"] != sent
            or type(original.get("snapshot_frame")) is not int or not 0 <= original["snapshot_frame"] <= frame
            or not isinstance(original.get("run_id"), str) or not original["run_id"].strip()
            or any(not isinstance(sha, str) or sha not in known_plans for sha in (original.get("plan_sha256"), order.get("plan_sha256")))):
        raise Rejected("PILOT_HISTORY_INVALID", "旧工单须对应此存档、分期、真实旧修订和已登记的旧批准")
    old_steps = original.get("steps")
    if not isinstance(old_steps, list):
        raise Rejected("PILOT_HISTORY_INVALID", "旧工单缺完整步骤列表")
    found = [old for old in old_steps if isinstance(old, dict) and old.get("op_id") == binding["step_id"]]
    if len(found) != 1 or not _confirmed_zone(found[0], step, sent, frame):
        raise Rejected("PILOT_HISTORY_INVALID", "旧原件没有此框同一发送且已确认完成的回执")


def _completed_order(history: dict, archive: Path) -> dict:
    if (not isinstance(history, dict) or set(history) != {"path", "sha256"}
            or not all(isinstance(history[k], str) and history[k] for k in ("path", "sha256"))):
        raise Rejected("PILOT_HISTORY_INVALID", "须提供旧完工原件的绝对路径和原始 SHA-256")
    sidecar = archive.with_suffix(".sha256")
    if Path(history["path"]) != archive or archive.resolve() != archive or sidecar.resolve() != sidecar:
        raise Rejected("PILOT_HISTORY_INVALID", "旧完工原件须与当前存档方案的正式归档路径一致")
    try:
        archived_sha = sidecar.read_text(encoding="ascii").strip().lower()
        raw = archive.read_bytes()
        if (re.fullmatch(r"[0-9a-f]{64}", archived_sha) is None or archived_sha != history["sha256"].lower()
                or hashlib.sha256(raw).hexdigest() != archived_sha):
            raise Rejected("PILOT_HISTORY_INVALID", "旧完工原件、证据与既有归档 SHA-256 不符")
        order = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Rejected("PILOT_HISTORY_INVALID", f"无法读取旧完工原件：{exc}") from exc
    if not isinstance(order, dict):
        raise Rejected("PILOT_HISTORY_INVALID", "旧完工原件须是完整工单")
    return order


def _confirmed_zone(old: dict, step: dict, sent: int, frame: int) -> bool:
    if (old.get("state") != "ok" or type(old.get("attempts")) is not int or old["attempts"] < 1
            or any(old.get(k) != step.get(k) for k in ("source", "route", "params", "expect"))):
        return False
    result = old.get("result")
    if (not isinstance(result, dict) or type(result.get("sent_revision")) is not int or result["sent_revision"] != sent
            or type(result.get("sent_frame")) is not int or result["sent_frame"] != frame
            or not isinstance(result.get("sent_at"), str) or not result["sent_at"].strip()
            or step["result"].get("sent_at", result["sent_at"]) != result["sent_at"]):
        return False
    expect = step["expect"]
    params = {"zone": expect["zone"], **dict(zip(("x1", "z1", "x2", "z2"), expect["rect"]))}
    return step.get("params") == params and _zone_result_matches(result.get("response"), expect)


def _zone_result_matches(response: Any, expect: dict) -> bool:
    if (not isinstance(response, dict) or type(response.get("status")) is not int or response["status"] != 200
            or not isinstance(response.get("body"), dict)):
        return False
    body = response["body"]
    x0, z0, x1, z1 = expect["rect"]
    corners = body.get("corners")
    dezone = expect.get("kind") == "dezone"
    mode_matches = (isinstance(body.get("zone"), str) and bool(body["zone"].strip())
                    and type(body.get("changedCellCount")) is int and body["changedCellCount"] > 0
                    if dezone else body.get("zone") == expect.get("zone"))
    return (body.get("zoned") is True and body.get("dezone") is dezone
            and body.get("errorsIgnored") is False and mode_matches
            and isinstance(corners, list) and len(corners) == 4
            and all(isinstance(p, dict) and all(type(p.get(k)) in (int, float) for k in ("x", "z")) for p in corners)
            and {(p["x"], p["z"]) for p in corners} == {(x0, z0), (x1, z0), (x1, z1), (x0, z1)})


def approved_definition_baseline(value: Any) -> bool:
    """Only a validated isolation baseline can authorize stable nonzero foreign definitions."""
    return (definitions.same_baseline(value, value)
            and (value["count"] == 0 or value.get("isolation") == definitions.STABLE_ISOLATION))


def preview_passed(status: int, info: Any, *, before: dict | None = None) -> bool:
    """The native zone tool reports cell differences and cleanup, not game validation."""
    if (status != 200 or not isinstance(info, dict) or info.get("verdict") != "pass" or info.get("operation") != "zone_area"
            or info.get("preview") is not True or info.get("applied") is not False or info.get("ok") is not True):
        return False
    coverage, unchanged, zoning, demolition, detail, result = (
        info.get(k) for k in ("coverage", "unchanged", "zoning", "willDemolish", "demolition", "result"))
    if not all(isinstance(block, dict) for block in (coverage, unchanged, zoning, demolition, detail, result)):
        return False
    residue = unchanged.get("residue")
    if before is None:
        if ("definitionScope" in info or not isinstance(residue, dict)
                or type(residue.get("definitions")) is not int or residue["definitions"] != 0):
            return False
    elif not approved_definition_baseline(before) or definitions.preview_scope(info, before=before) is None:
        return False
    zeros = ((info, "errorCount"), (info, "willHide"), (zoning, "occupiedCells"),
             (demolition, "count"), (demolition, "buildings"), (detail, "collateralCount"),
             (detail, "collateralBuildings"), (detail, "rebuiltRoadCount"), (result, "createdCount"),
             (result, "deletedCount"), *((residue, k) for k in ("temp", "errorMarkers")))
    empty = ((info, "errors"), (unchanged, "changed"), (demolition, "items"), (detail, "target"),
             (detail, "collateral"), (detail, "rebuiltRoads"), (result, "created"), (result, "deleted"))
    return (coverage.get("gameValidated") is False and unchanged.get("status") == "PASS"
            and type(zoning.get("changedCells")) is int and zoning["changedCells"] > 0
            and all(isinstance(block, dict) and type(block.get(k)) is int and block[k] == 0 for block, k in zeros)
            and all(block.get(k) == [] for block, k in empty)
            and all(block.get(k) is False for block, k in ((demolition, "truncated"), (detail, "truncated"),
                                                           (result, "createdTruncated"), (result, "deletedTruncated"))))


def definition_applied(response: Any, before: dict, after: dict | None, expect: dict) -> bool:
    """Confirm a native scoped paint using the native reply and an independent tool/state read."""
    return (approved_definition_baseline(before) and _zone_result_matches(response, expect) and response["body"].get("applied") is True
            and definitions.operation_scope(response["body"], before=before) is not None
            and definitions.same_baseline(before, after, edit_delta=1)
            and definitions.newer_sample(before, after))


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


def isolated_zone_attempt_path(lock_path: Path, order: dict, step: dict) -> Path:
    city = fence_path(lock_path, order, order["proposal_id"]).parent.name
    base = work_order_lock.ledger_path(lock_path).parent / "isolated-zones" / city / "pending"
    key = [order["proposal_id"], order["revision"], order["plan_sha256"], step["op_id"], step["expect"]]
    return base / hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def isolated_zone_resolved_path(path: Path) -> Path:
    return path.parent.parent / "resolved" / path.name


def _overlapping_rects(rect: list, other: list) -> bool:
    return max(rect[0], other[0]) < min(rect[2], other[2]) and max(rect[1], other[1]) < min(rect[3], other[3])


def isolated_zone_fenced(lock_path: Path, identity: dict, proposal: str, step: dict) -> bool:
    city = fence_path(lock_path, identity, proposal).parent.name
    pending = work_order_lock.ledger_path(lock_path).parent / "isolated-zones" / city / "pending"
    for path in pending.iterdir() if pending.is_dir() else ():
        mark = read_attempt(path)
        if mark is None:
            continue
        bound = mark["bindings"]
        rect = mark.get("rect")
        other = step["expect"]["rect"]
        if (bound.get("save_id"), bound.get("synthetic")) != (identity["save_id"], identity["synthetic"]):
            raise Rejected("PILOT_REVIEW_REQUIRED", "The unresolved isolated zone has inconsistent save identity")
        if (not isinstance(rect, list) or len(rect) != 4
                or not all(type(value) in (int, float) for value in rect)
                or not (rect[0] < rect[2] and rect[1] < rect[3])):
            raise Rejected("PILOT_REVIEW_REQUIRED", "The unresolved isolated zone has no verified rectangle")
        same_operation = mark.get("proposal_id") == proposal and mark.get("step_id") == step["op_id"]
        if same_operation or _overlapping_rects(rect, other):
            return True
    return False


def step_fenced(lock_path: Path, identity: dict, proposal: str, step: dict) -> bool:
    own = fence_path(lock_path, identity, proposal)
    for path in own.parent.glob("*"):
        if path.suffix:
            continue
        mark = read_attempt(path)
        if mark is None or any(mark["bindings"].get(k) != identity[k] for k in ("save_id", "synthetic")):
            continue
        rect = mark.get("rect")
        if step["expect"].get("kind") == "dezone":
            if (not isinstance(rect, list) or len(rect) != 4
                    or not all(type(value) in (int, float) for value in rect)
                    or not (rect[0] < rect[2] and rect[1] < rect[3])):
                raise Rejected("PILOT_REVIEW_REQUIRED", "The pilot attempt is missing its original rectangle")
            if _overlapping_rects(rect, step["expect"]["rect"]) and not verified_retest(path, mark):
                return True
        elif rect == step["expect"]["rect"] or path == own and mark["bindings"].get("step_id") == step["op_id"]:
            return True
    return isolated_zone_fenced(lock_path, identity, proposal, step)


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
