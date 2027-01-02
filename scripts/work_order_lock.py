#!/usr/bin/env python3
"""Atomic Single-Writer work-order lock for CS2-SeaRoc.

The lock file exists ONLY while a builder-ops work order is running.  It is
created atomically with ``os.O_CREAT | os.O_EXCL`` and records the holder
identity (owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp).
Only the holder that presents the exact token (and optional matching owner)
may release it.

Formal lock acquisition requires complete construction identity:
- owner must be ``builder-ops`` (the sole Single-Writer)
- save_id / run_id / wo_id must be non-empty strings
- synthetic must be an explicit boolean ``True``/``False`` (CLI: true/false)
- revision must be a positive integer (``>= 1``; bool/float/str rejected)

No OS firewall, process kill or network control is implemented here; this is
the cooperative filesystem mutex required by the builder-ops runtime contract.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCK_PATH = ROOT / "logs" / "work-order.lock"
DEFAULT_AUDIT_SUMMARY = ROOT / "logs" / "snapshot" / "audit_summary.json"
REQUIRED_FIELDS = ("owner", "token", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
FORMAL_OWNER = "builder-ops"
LOCK_FIELDS = ("owner", "token", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
PUBLIC_FIELDS = ("owner", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
BASELINE_SLOTS = tuple(f"pre_wo_slot_{n}" for n in range(1, 6))
HOLD_SLOT = "pre_restore_hold"
TRAFFIC_BASELINE_SLOTS = tuple(f"pre_traffic_slot_{n}" for n in range(1, 6))
TRAFFIC_HOLD_SLOT = "pre_traffic_restore_hold"
TRAFFIC_CANARY_SAVE = "特拉普-交通测试"
PROTECTED_TRAFFIC_SAVES = frozenset({TRAFFIC_CANARY_SAVE, "特拉普-正式保留", "特拉普-备用恢复"})


class LockError(RuntimeError):
    """Base class for work-order lock failures."""


class LockBusyError(LockError):
    """Raised when another holder already owns the lock file."""


class LockOwnershipError(LockError):
    """Raised when a non-holder tries to release or inspect-invalid lock."""


class LockNotHeldError(LockError):
    """Raised when releasing a lock that does not exist."""


def _resolve_lock_path(lock_path: str | os.PathLike[str] | None) -> Path:
    if lock_path is None:
        return DEFAULT_LOCK_PATH
    return Path(lock_path)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_revision(revision: Any) -> int:
    if type(revision) is not int or revision < 1:
        raise ValueError("revision must be a positive integer (>= 1; bool/float/str/missing rejected)")
    return revision


def _validate_identity(owner: Any, save_id: Any, run_id: Any, wo_id: Any,
                       synthetic: Any, revision: Any) -> tuple[str, str, str, str, bool, int]:
    if owner != FORMAL_OWNER:
        raise ValueError(f"owner must be {FORMAL_OWNER!r} for the formal work-order lock")
    values = []
    for label, value in (("save_id", save_id), ("run_id", run_id), ("wo_id", wo_id)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be a non-empty string")
        values.append(value.strip())
    if type(synthetic) is not bool:
        raise ValueError("synthetic must be explicitly True or False (boolean; CLI: true/false)")
    rev = _validate_revision(revision)
    return FORMAL_OWNER, values[0], values[1], values[2], synthetic, rev  # type: ignore[return-value]


def read_lock(lock_path: str | os.PathLike[str] | None = None) -> dict[str, Any] | None:
    """Return the parsed lock record, or ``None`` when no lock file exists."""
    path = _resolve_lock_path(lock_path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LockError(f"cannot read lock file {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LockError(f"corrupt lock file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise LockError(f"corrupt lock file {path}: root must be an object")
    for field in REQUIRED_FIELDS:
        if field not in data:
            raise LockError(f"corrupt lock file {path}: missing field {field}")
    for field in ("owner", "token", "save_id", "run_id", "wo_id", "timestamp"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise LockError(f"corrupt lock file {path}: field {field} must be a non-empty string")
    if data.get("owner") != FORMAL_OWNER:
        raise LockError(f"corrupt lock file {path}: owner must be {FORMAL_OWNER!r}")
    if type(data.get("synthetic")) is not bool:
        raise LockError(f"corrupt lock file {path}: synthetic must be a boolean")
    revision = data.get("revision")
    if type(revision) is not int or revision < 1:
        raise LockError(f"corrupt lock file {path}: revision must be a positive integer (>= 1)")
    if "traffic_test" in data and (data["traffic_test"] is not True or data.get("synthetic") is not False):
        raise LockError(f"corrupt lock file {path}: traffic_test must be true on a formal order")
    if not isinstance(data.get("pid"), int) or isinstance(data.get("pid"), bool):
        raise LockError(f"corrupt lock file {path}: pid must be an integer")
    return data


def is_rollback_slot(name: Any) -> bool:
    """存档名是否由 rollback_slots.py 管理。Windows 不分大小写，也会去掉末尾的点和空格，写法不同仍是同一个文件。"""
    return canonical_save_name(name) in (*BASELINE_SLOTS, HOLD_SLOT, *TRAFFIC_BASELINE_SLOTS, TRAFFIC_HOLD_SLOT)


def canonical_save_name(name: Any) -> str:
    value = re.split(r"[\\/]", str(name))[-1].strip(" .").casefold()
    return value.removesuffix(".cok").strip(" .")


def is_traffic_rollback_slot(name: Any) -> bool:
    return canonical_save_name(name) in (*TRAFFIC_BASELINE_SLOTS, TRAFFIC_HOLD_SLOT)


def traffic_root(lock_path: str | os.PathLike[str] | None = None) -> Path:
    return _resolve_lock_path(lock_path).parent / "traffic-test"


def ledger_path(lock_path: str | os.PathLike[str] | None = None, *, traffic_test: bool = False) -> Path:
    """回滚台账总在锁文件旁边的 rollback/ 里，换了锁路径（测试）台账也跟着换。"""
    root = traffic_root(lock_path) if traffic_test else _resolve_lock_path(lock_path).parent
    return root / "rollback" / "ledger.json"


def city_key(save_id: str, synthetic: bool) -> str:
    return f"{save_id}|{str(synthetic).lower()}"


def read_ledger(path: str | os.PathLike[str]) -> dict[str, Any] | None:
    """读回滚台账；还没有台账时返回 None，读不出或结构不对时抛 LockError。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise LockError(f"cannot read rollback ledger {path}: {exc}") from exc
    try:
        floors = [city["revision_floor"] for city in data["cities"].values()]
        sound = (all(type(floor) is int and floor >= 0 for floor in floors)
                 and all(isinstance(slot, dict) for slot in data["slots"].values())
                 and isinstance(data["history"], list) and (data["pending"] is None or (
                     data["pending"]["kind"] in ("save", "restore") and isinstance(data["pending"]["slot"], str))))
    except (KeyError, TypeError, AttributeError):
        sound = False
    if not sound:
        raise LockError(f"corrupt rollback ledger {path}: check it by hand before any further work")
    return data


def _below_floor(ledger: dict[str, Any] | None, save_id: str, synthetic: bool, revision: int) -> str | None:
    floor = ((ledger or {}).get("cities", {}).get(city_key(save_id, synthetic)) or {}).get("revision_floor", 0)
    if revision >= floor:
        return None
    return (f"revision {revision} belongs to a timeline that was rolled back; release this lock and "
            f"acquire a new one with revision {floor} or higher")


def rollback_block(lock: dict[str, Any], path: str | os.PathLike[str] | None = None) -> str | None:
    """回滚没有收尾，或这把锁属于已放弃的时间线时，返回不能写游戏的原因。"""
    try:
        ledger = read_ledger(path or ledger_path(traffic_test=lock.get("traffic_test") is True))
    except LockError as exc:
        return str(exc)
    if ledger and ledger["pending"]:
        return (f"a rollback {ledger['pending']['kind']} of {ledger['pending']['slot']} has no confirmed result; "
                "run scripts/rollback_slots.py wait (do not send it again), or have the mayor approve resolve")
    return _below_floor(ledger, lock["save_id"], lock["synthetic"], lock["revision"])


def audit_input_ok(summary: dict[str, Any]) -> bool:
    """这份体检算不算数：跑的是 full、采集完整、身份一致、经济模式已确认。健康和核对表只用于记录。"""
    return (summary.get("audit_scope") == summary.get("coverage_scope") == "full"
            and summary.get("coverage_status") == "OK"  # source_contract.COVERAGE_OK
            and all(summary.get(key) is True for key in ("coverage_complete", "pipeline_ok", "identity_ok"))
            and summary.get("mode") in ("finite", "unlimited")
            and summary.get("needs_user_confirmation") is False)


def zoning_block(lock: dict[str, Any], summary_path: str | os.PathLike[str] | None = None) -> str | None:
    """Why this work order may not zone, or None.

    Zoning brings in residents, so it needs a complete full audit of the lock's own save and revision.
    Its verdict (build_allowed) does not block (mayor, 2027-01-02). A map still missing utilities
    is LIFELINES_FIRST: roads and lifelines only.
    """
    try:
        summary = json.loads(Path(summary_path or DEFAULT_AUDIT_SUMMARY).read_text(encoding="utf-8"))
        same_city = (summary["save_id"], str(summary["revision"]), summary["synthetic"]) == (
            lock["save_id"], str(lock["revision"]), lock["synthetic"])
    except (OSError, ValueError, KeyError, TypeError):
        same_city = False
    # 分项体检和采集不全的摘要也会写 build_scope=NORMAL，不能当成全城体检。
    if not same_city or not audit_input_ok(summary):
        return "zoning needs a full audit of this save and revision in logs/snapshot/audit_summary.json; run it first"
    if summary.get("build_scope") == "LIFELINES_FIRST":
        missing = ", ".join(str(r) for r in summary.get("bootstrap_requirements") or [])
        return (f"build_scope=LIFELINES_FIRST: build roads and lifelines ({missing}) first; "
                "zone after the next full audit reports NORMAL")
    return None


def is_locked(lock_path: str | os.PathLike[str] | None = None) -> bool:
    return _resolve_lock_path(lock_path).exists()


def acquire(
    owner: str = FORMAL_OWNER,
    save_id: str = "",
    wo_id: str = "",
    *,
    run_id: str = "",
    synthetic: bool | None = None,
    revision: int | None = None,
    lock_path: str | os.PathLike[str] | None = None,
    pid: int | None = None,
    timestamp: str | None = None,
    token: str | None = None,
    traffic_test: bool = False,
) -> dict[str, Any]:
    """Atomically acquire the lock and return the written identity record.

    Identity must be complete: owner=builder-ops, non-empty save_id/run_id/wo_id,
    an explicit boolean synthetic and a positive integer revision.  Raises
    LockBusyError when the lock already exists.  The O_EXCL open is the mutex:
    only one concurrent process can create the file.
    """
    owner, save_id, run_id, wo_id, synthetic, revision = _validate_identity(
        owner, save_id, run_id, wo_id, synthetic, revision)
    if not isinstance(wo_id, str) or not wo_id:
        raise ValueError("wo_id must be a non-empty string")
    final_pid = int(pid if pid is not None else os.getpid())
    final_timestamp = timestamp if timestamp is not None else _now_iso()
    if not isinstance(final_timestamp, str) or not final_timestamp.strip():
        raise ValueError("timestamp must be a non-empty string")
    final_token = token if token is not None else uuid.uuid4().hex
    if not isinstance(final_token, str) or not final_token.strip():
        raise ValueError("token must be a non-empty string")
    path = _resolve_lock_path(lock_path)
    # 未定的回滚不挡取锁：wait 也要持锁才能读游戏。
    if type(traffic_test) is not bool or traffic_test and synthetic:
        raise ValueError("traffic_test requires a formal work order and an explicit boolean scope")
    stale = _below_floor(read_ledger(ledger_path(path, traffic_test=traffic_test)), save_id, synthetic, revision)
    if stale:
        raise LockError(stale)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "owner": owner,
        "token": final_token,
        "save_id": save_id,
        "run_id": run_id,
        "wo_id": wo_id,
        "synthetic": synthetic,
        "revision": revision,
        "pid": final_pid,
        "timestamp": final_timestamp,
        **({"traffic_test": True} if traffic_test else {}),
    }
    payload = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        fd = os.open(str(path), flags, 0o600)
    except FileExistsError as exc:
        holder = None
        try:
            existing = read_lock(path)
            if existing:
                holder = {k: existing.get(k) for k in PUBLIC_FIELDS}
        except LockError:
            holder = None
        raise LockBusyError(f"work-order lock already held: {path} holder={holder}") from exc
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        # We created this new file; remove the partial lock so a failure does
        # not strand the single-writer lock.
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return record


def release(
    token: str,
    *,
    lock_path: str | os.PathLike[str] | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    """Release the lock only when ``token`` (and optional ``owner``) matches."""
    if not isinstance(token, str) or not token:
        raise ValueError("token must be a non-empty string")
    path = _resolve_lock_path(lock_path)
    current = read_lock(path)
    if current is None:
        raise LockNotHeldError(f"work-order lock is not held: {path}")
    if current.get("token") != token:
        raise LockOwnershipError(f"release refused: token does not match lock holder at {path}")
    if owner is not None and current.get("owner") != owner:
        raise LockOwnershipError(f"release refused: owner does not match lock holder at {path}")
    # Re-read immediately before unlink to narrow the check/delete window.
    current_again = read_lock(path)
    if current_again is None:
        raise LockNotHeldError(f"work-order lock is not held: {path}")
    if current_again.get("token") != token:
        raise LockOwnershipError(f"release refused: lock holder changed at {path}")
    try:
        path.unlink()
    except FileNotFoundError as exc:
        raise LockNotHeldError(f"work-order lock is not held: {path}") from exc
    except OSError as exc:
        raise LockError(f"cannot remove lock file {path}: {exc}") from exc
    return current


def status(lock_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    path = _resolve_lock_path(lock_path)
    try:
        data = read_lock(path)
    except LockError as exc:
        return {"locked": path.exists(), "lock_path": str(path), "error": str(exc)}
    if data is None:
        return {"locked": False, "lock_path": str(path)}
    public = {k: data.get(k) for k in PUBLIC_FIELDS}
    if data.get("traffic_test") is True:
        public["traffic_test"] = True
    public["locked"] = True
    public["lock_path"] = str(path)
    return public


class WorkOrderLock:
    """Context manager: acquire on enter, release in ``__exit__`` on success/error."""

    def __init__(
        self,
        owner: str = FORMAL_OWNER,
        save_id: str = "",
        wo_id: str = "",
        *,
        run_id: str = "",
        synthetic: bool | None = None,
        revision: int | None = None,
        lock_path: str | os.PathLike[str] | None = None,
        pid: int | None = None,
        timestamp: str | None = None,
        token: str | None = None,
    ) -> None:
        self.owner = owner
        self.save_id = save_id
        self.wo_id = wo_id
        self.run_id = run_id
        self.synthetic = synthetic
        self.revision = revision
        self.lock_path = _resolve_lock_path(lock_path)
        self._pid = pid
        self._timestamp = timestamp
        self._token = token
        self.record: dict[str, Any] | None = None

    @property
    def token(self) -> str | None:
        return self.record.get("token") if self.record else None

    def acquire(self) -> dict[str, Any]:
        self.record = acquire(
            self.owner,
            self.save_id,
            self.wo_id,
            run_id=self.run_id,
            synthetic=self.synthetic,
            revision=self.revision,
            lock_path=self.lock_path,
            pid=self._pid,
            timestamp=self._timestamp,
            token=self._token,
        )
        return self.record

    def release(self) -> dict[str, Any]:
        if not self.record:
            raise LockNotHeldError("context manager has not acquired the lock")
        record = release(self.record["token"], lock_path=self.lock_path, owner=self.record["owner"])
        self.record = None
        return record

    def __enter__(self) -> "WorkOrderLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        # Always release, including on exceptions inside the work order.
        if self.record is not None:
            try:
                self.release()
            except Exception:
                if exc_type is None:
                    raise
        return False


# Convenience aliases for callers/tests that use explicit names.
acquire_lock = acquire
release_lock = release


def _parse_bool(value: str) -> bool:
    low = value.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    raise argparse.ArgumentTypeError("expected explicit 'true' or 'false'")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CS2-SeaRoc atomic Single-Writer work-order lock")
    parser.add_argument("--lock", default=None, help=f"lock file path (default: {DEFAULT_LOCK_PATH})")
    sub = parser.add_subparsers(dest="command", required=True)

    p_acq = sub.add_parser("acquire", help="atomically acquire the lock and print holder JSON")
    p_acq.add_argument("--lock", default=argparse.SUPPRESS, help="lock file path")
    p_acq.add_argument("--owner", default=FORMAL_OWNER)
    p_acq.add_argument("--save-id", required=True)
    p_acq.add_argument("--run-id", required=True)
    p_acq.add_argument("--wo-id", required=True)
    p_acq.add_argument("--synthetic", required=True, type=_parse_bool, metavar="true|false",
                       help="explicit true/false construction identity flag")
    p_acq.add_argument("--revision", required=True, type=int, metavar="N",
                       help="positive integer save revision (>= 1)")
    p_acq.add_argument("--pid", type=int, default=None)
    p_acq.add_argument("--timestamp", default=None)
    p_acq.add_argument("--token", default=None)
    p_acq.add_argument("--traffic-test", action="store_true", help="take the same writer lock for the isolated traffic save")

    p_rel = sub.add_parser("release", help="release the lock (holder token required)")
    p_rel.add_argument("--lock", default=argparse.SUPPRESS, help="lock file path")
    p_rel.add_argument("--token", required=True)
    p_rel.add_argument("--owner", default=None)

    p_st = sub.add_parser("status", help="show lock status (token omitted)")
    p_st.add_argument("--lock", default=argparse.SUPPRESS, help="lock file path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    lock_path = args.lock
    try:
        if args.command == "acquire":
            record = acquire(
                args.owner,
                args.save_id,
                args.wo_id,
                run_id=args.run_id,
                synthetic=args.synthetic,
                revision=args.revision,
                lock_path=lock_path,
                pid=args.pid,
                timestamp=args.timestamp,
                token=args.token,
                traffic_test=args.traffic_test,
            )
            print(json.dumps({"acquired": True, "lock_path": str(_resolve_lock_path(lock_path)), **record}, ensure_ascii=False))
            return 0
        if args.command == "release":
            record = release(args.token, lock_path=lock_path, owner=args.owner)
            print(json.dumps({"released": True, "lock_path": str(_resolve_lock_path(lock_path)), **record}, ensure_ascii=False))
            return 0
        if args.command == "status":
            print(json.dumps(status(lock_path), ensure_ascii=False))
            return 0
    except LockBusyError as exc:
        print(json.dumps({"error": "LOCK_BUSY", "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except LockOwnershipError as exc:
        print(json.dumps({"error": "LOCK_OWNERSHIP", "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except LockNotHeldError as exc:
        print(json.dumps({"error": "LOCK_NOT_HELD", "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 3
    except (LockError, ValueError) as exc:
        print(json.dumps({"error": "LOCK_ERROR", "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
