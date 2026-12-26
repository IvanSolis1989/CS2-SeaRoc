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
import hashlib
import json
import os
import re
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCK_PATH = ROOT / "logs" / "work-order.lock"
DEFAULT_AUDIT_SUMMARY = ROOT / "logs" / "snapshot" / "audit_summary.json"
REQUIRED_FIELDS = ("owner", "token", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
FORMAL_OWNER = "builder-ops"
LOCK_FIELDS = ("owner", "token", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
PUBLIC_FIELDS = ("owner", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
BASELINE_SLOTS = tuple(f"pre_wo_slot_{n}" for n in range(1, 6))
HOLD_SLOT = "pre_restore_hold"
LOCAL_TRAFFIC_FIX = "local_traffic_fix"


class LockError(RuntimeError):
    """Base class for work-order lock failures."""


class LockBusyError(LockError):
    """Raised when another holder already owns the lock file."""


class LockOwnershipError(LockError):
    """Raised when a non-holder tries to release or inspect-invalid lock."""


class LockNotHeldError(LockError):
    """Raised when releasing a lock that does not exist."""


class LocalTrafficReplaceUsedError(LockError):
    """Raised when this scoped lock has already attempted the replacement."""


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


def _local_traffic_scope(scope: Any) -> dict[str, Any]:
    if not isinstance(scope, dict) or scope.keys() != {"roads", "prefab", "invert"}:
        raise ValueError("local_traffic_fix must have exactly roads, prefab and invert")
    roads, prefab, invert = scope["roads"], scope["prefab"], scope["invert"]
    if (not isinstance(roads, str) or not re.fullmatch(r"[1-9][0-9]{0,9}:[1-9][0-9]{0,9}", roads)
            or any(int(part) > 2_147_483_647 for part in roads.split(":"))):
        raise ValueError("local_traffic_fix roads must be one positive index:version pair")
    if (not isinstance(prefab, str) or not prefab or prefab != prefab.strip() or not prefab.isprintable()
            or any(char in prefab for char in "&=;?#%")):
        raise ValueError("local_traffic_fix prefab must be a non-empty road prefab name")
    if type(invert) is not bool:
        raise ValueError("local_traffic_fix invert must be an explicit boolean")
    return {"roads": roads, "prefab": prefab, "invert": invert}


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
    if not isinstance(data.get("pid"), int) or isinstance(data.get("pid"), bool):
        raise LockError(f"corrupt lock file {path}: pid must be an integer")
    if LOCAL_TRAFFIC_FIX in data:
        try:
            data[LOCAL_TRAFFIC_FIX] = _local_traffic_scope(data[LOCAL_TRAFFIC_FIX])
        except ValueError as exc:
            raise LockError(f"corrupt lock file {path}: {exc}") from exc
    return data


def is_rollback_slot(name: Any) -> bool:
    """存档名是否由 rollback_slots.py 管理。Windows 不分大小写，也会去掉末尾的点和空格，写法不同仍是同一个文件。"""
    return re.split(r"[\\/]", str(name))[-1].strip(" .").casefold() in (*BASELINE_SLOTS, HOLD_SLOT)


def ledger_path(lock_path: str | os.PathLike[str] | None = None) -> Path:
    """回滚台账总在锁文件旁边的 rollback/ 里，换了锁路径（测试）台账也跟着换。"""
    return _resolve_lock_path(lock_path).parent / "rollback" / "ledger.json"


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
        ledger = read_ledger(path or ledger_path())
    except LockError as exc:
        return str(exc)
    if ledger and ledger["pending"]:
        return (f"a rollback {ledger['pending']['kind']} of {ledger['pending']['slot']} has no confirmed result; "
                "run scripts/rollback_slots.py wait (do not send it again), or have the mayor approve resolve")
    return _below_floor(ledger, lock["save_id"], lock["synthetic"], lock["revision"])


def zoning_block(lock: dict[str, Any], summary_path: str | os.PathLike[str] | None = None) -> str | None:
    """Why this work order may not zone, or None.

    Zoning brings in residents, so it needs a full audit of the lock's own save and revision
    that allows building with build_scope=NORMAL. A map still missing utilities passes with
    LIFELINES_FIRST: roads and lifelines only.
    """
    try:
        summary = json.loads(Path(summary_path or DEFAULT_AUDIT_SUMMARY).read_text(encoding="utf-8"))
        same_city = (summary["save_id"], str(summary["revision"]), summary["synthetic"]) == (
            lock["save_id"], str(lock["revision"]), lock["synthetic"])
    except (OSError, ValueError, KeyError, TypeError):
        same_city = False
    if not same_city:
        return "zoning needs a full audit of this save and revision in logs/snapshot/audit_summary.json; run it first"
    if summary.get("build_scope") == "LIFELINES_FIRST":
        missing = ", ".join(str(r) for r in summary.get("bootstrap_requirements") or [])
        return (f"build_scope=LIFELINES_FIRST: build roads and lifelines ({missing}) first; "
                "zone after the next full audit reports NORMAL")
    if summary.get("build_allowed") is not True:
        return "the full audit of this revision does not allow building; clear its build_blockers before zoning"
    return None


def is_locked(lock_path: str | os.PathLike[str] | None = None) -> bool:
    return _resolve_lock_path(lock_path).exists()


def _local_traffic_attempt_path(path: Path, token: str) -> Path:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return ledger_path(path).parent / f"local-traffic-replace-{digest}.attempt"


def claim_local_traffic_replace(
    token: str, scope: dict[str, Any], *, lock_path: str | os.PathLike[str] | None = None,
) -> None:
    """Claim the one replacement attempt before transport, even if the reply is lost."""
    path = _resolve_lock_path(lock_path)
    lock = read_lock(path)
    if lock is None or lock["token"] != token or lock.get(LOCAL_TRAFFIC_FIX) != scope:
        raise LockOwnershipError("the local traffic work-order lock changed before replacement")
    attempt = _local_traffic_attempt_path(path, token)
    try:
        attempt.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(attempt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError as exc:
        raise LocalTrafficReplaceUsedError("the replacement was already attempted under this lock; read back before further work") from exc
    except OSError as exc:
        raise LockError(f"cannot record the local traffic replacement attempt: {exc}") from exc


@contextmanager
def acquisition_guard(lock_path: str | os.PathLike[str] | None = None) -> Iterator[None]:
    """Serialize formal lock creation with idle-only approval writes.

    The empty anchor stays usable by every process. Only the OS-held lock on
    its handle is significant, and the OS releases it when a process exits.
    """
    anchor = ledger_path(lock_path).with_name("work-order-acquisition")
    anchor.parent.mkdir(parents=True, exist_ok=True)
    with anchor.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LockBusyError(f"cannot take exclusive work-order acquisition guard {anchor}: {exc}") from exc
        yield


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
    local_traffic_fix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically acquire the lock and return the written identity record.

    Identity must be complete: owner=builder-ops, non-empty save_id/run_id/wo_id,
    an explicit boolean synthetic and a positive integer revision.  Raises
    LockBusyError when the lock already exists.  The O_EXCL open is the mutex:
    only one concurrent process can create the file.
    ``local_traffic_fix`` restricts the lock to one exact road replacement.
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
    scope = _local_traffic_scope(local_traffic_fix) if local_traffic_fix is not None else None
    path = _resolve_lock_path(lock_path)
    # 未定的回滚不挡取锁：wait 也要持锁才能读游戏。
    stale = _below_floor(read_ledger(ledger_path(path)), save_id, synthetic, revision)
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
    }
    if scope is not None:
        record[LOCAL_TRAFFIC_FIX] = scope
    payload = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with acquisition_guard(path):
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
    if LOCAL_TRAFFIC_FIX in current_again:
        try:
            _local_traffic_attempt_path(path, token).unlink(missing_ok=True)
        except OSError as exc:
            raise LockError(f"lock released but local traffic attempt marker could not be removed: {exc}") from exc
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
        local_traffic_fix: dict[str, Any] | None = None,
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
        self._local_traffic_fix = local_traffic_fix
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
            local_traffic_fix=self._local_traffic_fix,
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
