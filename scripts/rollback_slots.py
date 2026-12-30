#!/usr/bin/env python3
"""rollback_slots.py — 存基准档、读档回滚的唯一入口。

台账 logs/rollback/ledger.json 记录每个槽位属于哪张工单、哪一帧，以及没有收尾的操作（pending）。
每次存档同时备份空间注册表与时序文件，读档成功后一并换回，被放弃的那份移到 logs/rollback/abandoned/。

发请求之前先把 pending 写盘。pending 还在时，守卫和钩子拦住所有写操作；只能用 wait 核对，绝不重发，
或由市长批准后用 resolve 关闭。wait 可以反复执行，进程在任何一步被杀后都从 pending 接着做。

读档后 revision 只增不减：取本城所有已知号的最大值加一。旧锁随即失效，须换新锁、重新采集体检。
恢复本工单自己的基准不用另批；恢复别的槽、保留档，或会丢掉其他工单在它之后的施工，须写明批准人和证据。

槽里的文件与台账登记的不是同一份时（玩家快速存档写进来的、没登记过的旧档），覆盖它要先批准。
一个 save_id 第一次存基准时绑定游戏里的城市，城市名与已有采集对不上也要批准；绑错了用 rebind 改。
旧桥（/state 没有 session）只能存、不能恢复：save 返回 SAVED_UNREGISTERED，不登记；超时返回 3，但没有可接续的记录。

save 要求游戏已暂停；加 --brief 则自己停下，存完、登记完再恢复成原样，结果未定时保持暂停。
restore --execute 读档前先取消没到期的定时运行，否则桥见到停止帧就拒绝读档。

用法
  rollback_slots.py save    --lock-token T [--brief] [--approved-by 市长 --evidence 依据]
  rollback_slots.py restore --slot pre_wo_slot_2 --lock-token T [--approved-by 市长 --evidence 依据] [--skip-hold] [--execute]
  rollback_slots.py wait    --lock-token T
  rollback_slots.py resolve --approved-by 市长 --evidence 依据
  rollback_slots.py rebind  --lock-token T --approved-by 市长 --evidence 依据
  rollback_slots.py pin | unpin --slot pre_wo_slot_2 --wo-id W   （解除未完成回滚留下的保留档，另须批准人和证据）
  rollback_slots.py status
restore 不带 --execute 时只预检，并列出会丢弃什么。

退出码：0 完成；2 没有做成，游戏没有改变；3 结果未定，须 wait，禁止重发；4 核对不符。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import sim_hold  # noqa: E402
import traffic_execute  # noqa: E402
import work_order_lock  # noqa: E402
from _common import bind_identity, dump_json, identity_of, load_json  # noqa: E402

SLOTS, HOLD = work_order_lock.BASELINE_SLOTS, work_order_lock.HOLD_SLOT
REGISTRY, TIMESERIES = "spatial-registry.json", "timeseries.jsonl"
POLL_S = 2.0
TIMEOUT_S = 240.0  # 工程初值，待实机测出读档耗时后校准
PAUSE_TRIES = 5  # 桥在读档完成后的几帧内才把游戏暂停
UNFINISHED = "unfinished-restore"
NEVER = datetime.fromtimestamp(0, timezone.utc)
UNSEEN = "玩家手工改动桥看不到，帧数相同也不代表没有未保存的施工；开始读档前请市长确认"

IDENTITY = ("save_id", "synthetic", "wo_id", "run_id", "revision")
ARCHIVE_RECORD = (*IDENTITY, "session_guid", "city_name", "frame")
RECORD = (*IDENTITY, "session_guid", "city_name", "frame", "population", "money", "options", "pinned_by", "abandoned",
          "discarded", "backup", "files")
PENDING = {"save": ("started_at", "record", "last_save_before", "approval", "needs"),
           "restore": ("stage", "started_at", "from_frame", "edits", "hold", "started_generation", "approval", "lock")}


class Stop(Exception):
    def __init__(self, code: str, reason: Any, exit_code: int = 2) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.exit_code = code, reason, exit_code


class NoAnswer(Stop):
    """这一次没有读到；轮询时可以再试。"""


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def _when(text: Any) -> datetime:
    try:  # C# 的 "o" 格式有 7 位小数
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", str(text))).astimezone()
    except (ValueError, OSError):
        return NEVER


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in count(1):
            try:
                os.replace(temp, path)
                return
            except PermissionError:  # Windows：钩子或守卫正好在读这个文件
                if attempt == 20:
                    raise
                time.sleep(0.05)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


@contextmanager
def _alone(folder: Path) -> Iterator[None]:
    """同一时间只跑一个进程，否则两边会互相覆盖台账。进程退出或被杀，系统会自动放开。"""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "running", "a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Stop("BUSY", "另一个 rollback_slots.py 正在运行，等它结束") from exc
        yield


def _revision(value: Any) -> int:
    return int(value) if str(value).isdecimal() else 0


def _city(record: dict[str, Any]) -> tuple[Any, Any]:
    return record.get("save_id"), record.get("synthetic")


def _approval(approved_by: Any, evidence: Any) -> dict[str, str] | None:
    given = [str(text or "").strip() for text in (approved_by, evidence)]
    if any(given) and not all(given):
        raise Stop("APPROVAL_INCOMPLETE", "批准人和证据要一起写")
    return {"approved_by": given[0], "evidence": given[1]} if all(given) else None


def _faults(ledger: dict[str, Any], *, traffic_test: bool = False) -> list[str]:
    """手工改坏的台账：后面要用的字段缺了，或备份路径会指到别处。"""
    cities, slots, pending = ledger["cities"], ledger["slots"], ledger["pending"]
    names = work_order_lock.TRAFFIC_BASELINE_SLOTS if traffic_test else SLOTS
    hold = work_order_lock.TRAFFIC_HOLD_SLOT if traffic_test else HOLD
    archive_format = bridge_guard.TRAFFIC_ARCHIVE_SAVE_NAME if traffic_test else bridge_guard.ARCHIVE_SAVE_NAME
    if traffic_test and set(slots) - {*names, hold}:
        return ["rollback slots belong to a different physical save namespace"]
    wanted = [(f"cities.{key}", city, ("session_guid", "city_name", "revision_floor")) for key, city in cities.items()]
    extra = ("checkpoint_guid",) if traffic_test else ()
    records = [(f"slots.{name}", slot, (*RECORD, "saved_at", "save_options", *extra)) for name, slot in slots.items()]
    if pending:
        restore = pending["kind"] == "restore"
        if pending["kind"] == "save" and pending.get("archive") is True:
            if archive_format.fullmatch(pending["slot"]) is None:
                return ["pending.slot 不是批后独立存档名"]
            wanted.append(("pending", pending, ("started_at", "last_save_before")))
            wanted.append(("pending.record", pending.get("record"), ARCHIVE_RECORD))
        elif restore:
            wanted.append(("pending", pending, PENDING["restore"]))
            wanted.append(("pending.lock", pending.get("lock"), IDENTITY))
            if pending.get("stage") != "loading":
                wanted.append(("pending", pending, ("new_revision", "abandoned")))
            wanted.append(("slots", slots, (pending["slot"], *((hold,) if pending.get("hold") else ()))))
        else:
            wanted.append(("pending", pending, PENDING["save"]))
            records.append(("pending.record", pending.get("record"), RECORD))
    found = [f"{where} 缺 {field}" for where, item, fields in (*wanted, *records) for field in fields
             if not isinstance(item, dict) or field not in item]
    if found:
        return found
    # 备份目录会被整个删除，路径不对就不能往下走。
    found = [f"{where}.backup 不是备份目录" for where, item, _ in records
             if (parts := str(item["backup"]).split("/"))[0] not in (*names, hold)
             or len(parts) != 2 or not re.fullmatch(r"[0-9]+", parts[1])]
    return found + [f"cities 缺 {name} 所属的城市" for name, slot in slots.items()
                    if work_order_lock.city_key(*_city(slot)) not in cities]


class Rollback:
    def __init__(self, lock_token: str | None = None, *, lock_path: str | Path | None = None,
                 transport: Callable[..., Any] | None = None, timeout: float = TIMEOUT_S,
                 traffic_test: bool = False) -> None:
        self.token, self.transport, self.timeout = lock_token, transport, timeout
        self.lock_path = Path(lock_path or bridge_guard.DEFAULT_LOCK_PATH)
        self.traffic_test = traffic_test
        self.slots = work_order_lock.TRAFFIC_BASELINE_SLOTS if traffic_test else SLOTS
        self.hold = work_order_lock.TRAFFIC_HOLD_SLOT if traffic_test else HOLD
        self.file = work_order_lock.ledger_path(self.lock_path, traffic_test=traffic_test)
        self.home = self.file.parent
        self.ledger: dict[str, Any] = {}
        self.unconfirmed = False  # 旧桥存档已发出、还没看到新档；旧桥不留 pending
        self.resume_speed: float | None = None  # save --brief 停下前的倍速，记进 pending 供 wait 提示
        self.simulation: dict[str, Any] | None = None  # save --brief 之后游戏的状态，写进回执

    # -------------------------------------------------------------- 命令

    def save(self, approved_by: str | None = None, evidence: str | None = None, *, brief: bool = False,
             traffic_order: Path | None = None) -> dict[str, Any]:
        def work() -> dict[str, Any]:
            approval = _approval(approved_by, evidence)
            return (self._briefly(lambda: self._save(approval, traffic_order), traffic_order=traffic_order)
                    if brief else self._save(approval, traffic_order))

        return self._run(work)

    def archive(self, *, traffic_order: Path | None = None) -> dict[str, Any]:
        """同一工单做完一批后另存；不登记、覆盖或轮换五个回滚基准槽。"""
        return self._run(lambda: self._archive(traffic_order))

    def restore(self, slot: str, *, execute: bool = False, approved_by: str | None = None, evidence: str | None = None,
                skip_hold: bool = False) -> dict[str, Any]:
        return self._run(lambda: self._restore(slot, execute, _approval(approved_by, evidence), skip_hold))

    def wait(self) -> dict[str, Any]:
        return self._run(self._wait)

    def pin(self, slot: str, wo_id: str) -> dict[str, Any]:
        return self._run(lambda: self._pin(slot, wo_id, None, wo_id))

    def unpin(self, slot: str, wo_id: str, approved_by: str | None = None, evidence: str | None = None) -> dict[str, Any]:
        return self._run(lambda: self._pin(slot, wo_id, wo_id, None, _approval(approved_by, evidence)))

    def rebind(self, approved_by: str, evidence: str) -> dict[str, Any]:
        return self._run(lambda: self._rebind(_approval(approved_by, evidence)))

    def resolve(self, approved_by: str, evidence: str) -> dict[str, Any]:
        return self._run(lambda: self._resolve(_approval(approved_by, evidence)))

    def status(self) -> dict[str, Any]:
        try:
            ledger = self._read_ledger()
        except Stop as stop:
            return {"ok": False, "exit_code": 2, "code": stop.code, "reason": stop.reason}
        slots = {name: f"{s['city_name']} {s['save_id']} {s['wo_id']} r{s['revision']} 帧{s['frame']} {str(s['saved_at'])[:19]}"
                       + (f" 固定于 {s['pinned_by']}" if s["pinned_by"] else "") + (" 已放弃的时间线" if s["abandoned"] else "")
                 for name, s in sorted(ledger["slots"].items())}
        pending = ledger.get("pending")
        return {"ok": True, "exit_code": 0, "slots": slots, "cities": ledger["cities"],
                "pending": pending and {key: pending.get(key) for key in ("kind", "slot", "stage", "started_at", "mismatch")}}

    def _run(self, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            with _alone(self.home):
                self.ledger = self._read_ledger()
                done = work()
                return {"ok": True, "exit_code": 0, **done, **({"simulation": self.simulation} if self.simulation else {})}
        except Stop as stop:
            result = {"ok": False, "exit_code": stop.exit_code, "code": stop.code, "reason": stop.reason}
        except sim_hold.HoldError as exc:
            result = {"ok": False, "exit_code": 2, "code": exc.code, "reason": exc.reason}
        except bridge_guard.BridgeGuardError as exc:
            result = {"ok": False, "exit_code": 2, "code": exc.code, "reason": str(exc)}
        except (OSError, ValueError) as exc:
            result = {"ok": False, "exit_code": 2, "code": "FILE_ERROR", "reason": str(exc)}
        if self.simulation:
            result["simulation"] = self.simulation
        # 以盘上的台账为准：只要还有没收尾的操作，就不能说成“没有做成”。
        pending = self._pending()
        if pending:
            result.update(exit_code=max(3, result["exit_code"]), pending=f"{pending.get('kind')} {pending.get('slot')}",
                          next="写操作已全部拦住。用 wait 接着核对，不要重发；确实卡死时由市长看过游戏现场，批准后 resolve")
        return result

    def _briefly(self, work: Callable[[], dict[str, Any]], *, traffic_order: Path | None = None) -> dict[str, Any]:
        """短暂停：停下、做完、恢复。存档结果未定时不恢复。"""
        lock = self._writer()  # 锁和台账不通过时一个写请求也不发
        state = self._state(old_bridge=True)
        self._check_traffic_save(traffic_order, lock, state)
        if not self.traffic_test and (state.get("session") or {}).get("trafficIsolationMode") == traffic_execute.SAME_ROOT_ISOLATION:
            raise Stop("TRAFFIC_TEST_SCOPE_ACTIVE", "ordinary rollback cannot change the same-root test instance")
        if state.get("cityLoaded") is not True:
            raise Stop("CITY_NOT_READY", "游戏里没有打开城市")
        hold, started = sim_hold.Hold(self._call), time.monotonic()
        try:
            hold.pause()
            self.resume_speed = hold.speed if hold.was_running else None
            return work()
        finally:
            if hold.was_running or hold.since is not None:
                self.simulation = self._let_go(hold, started)

    def _let_go(self, hold: sim_hold.Hold, started: float) -> dict[str, Any]:
        """恢复失败只记进回执和标准错误，不盖掉正在抛出的原错误。"""
        if self.unconfirmed or self._pending():
            if hold.forced_by and not hold.was_running:
                return {"paused": None, "note": f"存档结果未定；开始时游戏处于强制暂停（{hold.forced_by}），"
                                                "解除后可能自己继续走，请在游戏里手动暂停"}
            return {"paused": True, "note": "存档结果未定，游戏保持暂停；核对清楚之后再放开"}
        try:
            report = hold.restore()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
            report = {"paused": None, "error": f"恢复没有成功，游戏可能还停着，请在游戏里查看：{exc}"}
            print(report["error"], file=sys.stderr)
        if hold.was_running:
            report["paused_seconds"] = round(time.monotonic() - started, 1)
        return report

    # -------------------------------------------------------------- 台账与锁

    def _pending(self) -> dict[str, Any] | None:
        """盘上还没收尾的操作。"""
        try:
            return (work_order_lock.read_ledger(self.file) or {}).get("pending")
        except work_order_lock.LockError:
            return None

    def _read_ledger(self) -> dict[str, Any]:
        try:
            ledger = work_order_lock.read_ledger(self.file)
        except work_order_lock.LockError as exc:
            raise Stop("LEDGER_CORRUPT", str(exc)) from exc
        if ledger is None:
            return {"schema_version": 1, "cities": {}, "slots": {}, "pending": None, "history": []}
        faults = _faults(ledger, traffic_test=self.traffic_test)
        if faults:
            raise Stop("LEDGER_CORRUPT", f"{self.file}：{'；'.join(faults[:5])}。先由人核对修好，再继续")
        return ledger

    def _commit(self) -> None:
        _write(self.file, (json.dumps(self.ledger, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))

    def _lock(self) -> dict[str, Any]:
        lock = bridge_guard.validate_work_order_lock(self.token, lock_path=self.lock_path)
        if self.traffic_test != (lock.get("traffic_test") is True):
            raise Stop("TRAFFIC_LOCK_SCOPE_MISMATCH", "rollback and its shared writer lock disagree on the test scope")
        if lock["synthetic"] and self.transport is None:
            raise Stop("SYNTHETIC_LOCK", "演练工单不能对着真实游戏存档、读档")
        return lock

    def _writer(self) -> dict[str, Any]:
        lock = self._lock()
        blocked = work_order_lock.rollback_block(lock, self.file)
        if blocked:
            raise Stop("ROLLBACK_BLOCKED", blocked)
        return lock

    def _slot(self, name: str) -> dict[str, Any]:
        if name not in self.ledger["slots"]:
            raise Stop("SLOT_UNKNOWN", f"台账里没有 {name}；没有登记的存档只能由市长在游戏里恢复")
        return self.ledger["slots"][name]

    def _bound(self, who: dict[str, Any]) -> dict[str, Any] | None:
        return self.ledger["cities"].get(work_order_lock.city_key(*_city(who)))

    @staticmethod
    def _need(needs: list[str], approval: dict[str, str] | None) -> None:
        if needs and not approval:
            raise Stop("APPROVAL_REQUIRED", needs)

    def _note(self, action: str, **facts: Any) -> None:
        self.ledger["history"].append({"action": action, "at": _now(), **facts})

    def _drop(self) -> None:
        """确认没有存成或没有开始读档：撤掉 pending，槽位记录不动。"""
        pending, self.ledger["pending"] = self.ledger["pending"], None
        if not pending:
            return  # 旧桥上的存档不留记录
        if pending["kind"] == "restore" and pending["hold"]:
            self.ledger["slots"][self.hold]["pinned_by"] = None
        self._commit()
        if pending["kind"] == "save" and pending.get("archive") is not True:
            shutil.rmtree(self.home / pending["record"]["backup"], ignore_errors=True)

    # -------------------------------------------------------------- 读写桥

    def _call(self, method: str, path: str, params: dict[str, Any], *, timeout: float = 15.0) -> tuple[int, Any]:
        name = params.get("name", "")
        reply = bridge_guard.guarded_request(
            method, f"{path}?{urlencode(params)}" if params else path, role=bridge_guard.WRITER_ROLE, lock_token=self.token,
            lock_path=self.lock_path, timeout=timeout, transport=self.transport, return_http_error=True,
            rollback=path == "/game/load" or path == "/game/save" and (
                work_order_lock.is_rollback_slot(name) or bridge_guard.ARCHIVE_SAVE_NAME.fullmatch(name) is not None
                or bridge_guard.TRAFFIC_ARCHIVE_SAVE_NAME.fullmatch(name) is not None))
        body = reply.get("body")
        try:
            body = json.loads(body)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], body

    def _read(self, path: str, *, timeout: float = 15.0) -> dict[str, Any]:
        try:
            status, body = self._call("GET", path, {}, timeout=timeout)
        except bridge_guard.BridgeTransportError as exc:
            raise NoAnswer("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
        if status != 200 or not isinstance(body, dict):
            raise NoAnswer("BRIDGE_READ_FAILED", {"path": path, "status": status, "body": body})
        return body

    def _post(self, path: str, **params: Any) -> None:
        """只发一次。连接中断和 5xx 都可能已经生效，交给后面的轮询判断。"""
        try:
            status, body = self._call("POST", path, params)
        except bridge_guard.BridgeTransportError:
            return
        except bridge_guard.BridgeGuardError:
            self._drop()  # 守卫没有放行，请求没有发出
            raise
        if 400 <= status < 500:
            self._drop()
            if (path == "/game/save" and params.get("expectTrafficScene") and status == 409
                    and isinstance(body, dict) and body.get("error") == "TRAFFIC_SAVE_SCENE_MISMATCH"):
                raise Stop("TRAFFIC_SAVE_SCENE_MISMATCH", {"status": status, "body": body})
            raise Stop("BRIDGE_REFUSED", {"path": path, "status": status, "body": body})

    def _state(self, *, old_bridge: bool = False) -> dict[str, Any]:
        state = self._read("/state")
        session = state.get("session")
        if type((session or {}).get("loadGeneration")) is not int and not (old_bridge and session is None):
            raise Stop("BRIDGE_TOO_OLD", "当前桥没有 session 读数，不能核对存档和读档；请市长在游戏界面里恢复")
        if state.get("isLoading") is not False:
            raise Stop("GAME_LOADING", "游戏正在加载，等它结束")
        return state

    @staticmethod
    def _guid(state: dict[str, Any]) -> str:
        session = state["session"]
        if not str(session.get("sessionGuid") or "").strip("0-") or not isinstance(session.get("options"), dict):
            raise Stop("SESSION_UNKNOWN", "桥没有给出城市血统号或城市选项，无法核对是不是这座城市")
        return session["sessionGuid"]

    def _same_guid(self, left: Any, right: Any) -> bool:
        return traffic_execute.same_native_guid(left, right) if self.traffic_test else left == right

    def _own_city(self, lock: dict[str, Any], state: dict[str, Any]) -> None:
        self._paused_city(state)
        if (not self.traffic_test and (state.get("session") or {}).get("trafficIsolationMode")
                == traffic_execute.SAME_ROOT_ISOLATION):
            raise Stop("TRAFFIC_TEST_SCOPE_ACTIVE", "ordinary rollback cannot write in the same-root test instance")
        guid, bound = self._guid(state), self._bound(lock)
        if bound and not self._same_guid(bound["session_guid"], guid):
            raise Stop("CITY_MISMATCH", f"save_id {lock['save_id']} 登记的是「{bound['city_name']}」（{bound['session_guid']}），游戏里打开的是"
                                        f"「{state.get('cityName')}」（{guid}）。开错了城市就请市长换回；当初登记错了，凭批准用 rebind 改")

    def _paused_city(self, state: dict[str, Any]) -> None:
        if state["simulation"].get("paused") is not True:
            raise Stop("GAME_NOT_PAUSED", "须先暂停游戏")
        if ((state.get("session") or {}).get("lastSave") or {}).get("status") in ("queued", "running"):
            raise Stop("SAVE_RUNNING", "游戏里还有一次存档没有写完，稍后再试")

    def _entry(self, slot: str) -> dict[str, Any] | None:
        """本地存档里的这个槽。重名时不知道会读到哪一份，不能用。"""
        named = [s for s in self._read("/game/saves").get("saves") or [] if s.get("local") is True and s.get("name") == slot]
        if len(named) > 1:
            raise Stop("SLOT_AMBIGUOUS", f"本地有 {len(named)} 份存档都叫 {slot}，须由市长改名或删除多余的")
        return named[0] if named else None

    def _stranger(self, slot: str, entry: dict[str, Any] | None) -> list[str]:
        """槽里的文件不是台账登记的那一份，覆盖它就要批准。"""
        slots = self.ledger["slots"]
        if not entry or slot in slots and entry.get("lastModified") == slots[slot]["saved_at"] and (
                not self.traffic_test or slots[slot].get("checkpoint_guid")
                and self._same_guid(entry.get("checkpointGuid"), slots[slot]["checkpoint_guid"])):
            return []
        return [f"{slot} 里是「{entry.get('cityName')}」{str(entry.get('lastModified'))[:19]} 的存档，与台账登记的不是同一份"
                "（可能是玩家的快速存档、旧档，或上次没登记成的存档），会被覆盖；请市长先另存"]

    def _until(self, check: Callable[[], Any], code: str, reason: str) -> Any:
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                found = check()
            except NoAnswer:
                found = None
            if found:
                return found
            if time.monotonic() >= deadline:
                raise Stop(code, reason, 3)
            time.sleep(POLL_S)

    # -------------------------------------------------------------- 存档

    def _traffic_binding(self, state: dict[str, Any]) -> dict[str, str]:
        session = state.get("session") or {}
        mode = traffic_execute.SAME_ROOT_ISOLATION if self.traffic_test else None
        if (state.get("cityLoaded") is not True or session.get("trafficRuntimeProfile") != traffic_execute.ISOLATED_PROFILE
                or session.get("trafficIsolationMode") != mode
                or not session.get("nextTrafficScene") or not session.get("sessionGuid")
                or type(session.get("loadGeneration")) is not int):
            raise Stop("TRAFFIC_BASELINE_SCENE_MISMATCH", "native scene is not the approved traffic test lineage")
        if self.traffic_test:
            current = session.get("trafficSaveCheckpoint") or {}
            if (current.get("role") != "test" or current.get("name") != work_order_lock.TRAFFIC_CANARY_SAVE
                    or not self._same_guid(current.get("checkpointGuid"), session.get("instigatorGuid"))
                    or not self._same_guid(current.get("sessionGuid"), session["sessionGuid"])):
                raise Stop("TRAFFIC_CANARY_MISMATCH", "the active asset is not the configured original traffic test save")
        return {"expectTrafficScene": session["nextTrafficScene"], "expectSession": session["sessionGuid"],
                "expectLoadGeneration": str(session["loadGeneration"])}

    def _check_traffic_save(self, traffic_order: Path | None, lock: dict[str, Any], state: dict[str, Any]) -> dict[str, str]:
        if traffic_order is None and not self.traffic_test:
            return {}
        if traffic_order is None:
            raise Stop("TRAFFIC_BASELINE_ORDER_MISMATCH", "isolated baseline needs the compiled isolated traffic order")
        order = load_json(str(traffic_order))
        if (not isinstance(order, dict) or any(order.get(key) != lock[key] for key in IDENTITY)
                or not any(traffic_execute.isolated_save_required(step) and step.get("expect", {}).get("isolated_test") is True
                           for step in order.get("steps") or [])):
            raise Stop("TRAFFIC_BASELINE_ORDER_MISMATCH", "The isolated test order does not match the active lock")
        compiled = order.get("construction_snapshot") or {}
        session = state.get("session") or {}
        current = [session.get(key) for key in ("sessionGuid", "instigatorGuid", "loadGeneration", "loadedFrameIndex")]
        binding = self._traffic_binding(state)
        recorded = (compiled.get("scene") or [])[:-1]
        same_load = (len(recorded) == len(current) and all(self._same_guid(a, b) for a, b in zip(current[:2], recorded[:2]))
                     and current[2:] == recorded[2:])
        if (compiled.get("traffic_runtime_profile") != traffic_execute.ISOLATED_PROFILE
                or compiled.get("traffic_isolation_mode") != session.get("trafficIsolationMode")
                or binding["expectTrafficScene"] != compiled.get("traffic_scene")
                or not same_load):
            raise Stop("TRAFFIC_BASELINE_SCENE_MISMATCH", "The native scene is outside this isolated test order")
        return binding

    def _save(self, approval: dict[str, str] | None, traffic_order: Path | None = None) -> dict[str, Any]:
        lock = self._writer()
        state = self._state(old_bridge=True)
        if state.get("cityLoaded") is not True:
            raise Stop("CITY_NOT_READY", "游戏里没有打开城市")
        traffic_save = self._check_traffic_save(traffic_order, lock, state)
        if state.get("session") is None:
            return self._save_unregistered(state)
        self._own_city(lock, state)
        slot, needs, slot_entry = self._pick(lock)
        needs = [*self._doubts(lock, state), *needs]
        self._need(needs, approval)
        return self._store(slot, lock, state, approval, needs, traffic_save=traffic_save, slot_entry=slot_entry)

    def _archive(self, traffic_order: Path | None = None) -> dict[str, Any]:
        lock = self._writer()
        state = self._state()
        if state.get("cityLoaded") is not True:
            raise Stop("CITY_NOT_READY", "游戏里没有打开城市")
        traffic_save = self._check_traffic_save(traffic_order, lock, state)
        self._own_city(lock, state)
        session, frame, started = state["session"], state["simulation"]["frameIndex"], _now()
        stamp = datetime.fromisoformat(started).strftime("%Y%m%d%H%M%S%f")
        prefix = "post-traffic" if self.traffic_test else "post-wo"
        name = f"{prefix}-r{lock['revision']}-f{frame}-{stamp}"
        if self._entry(name) is not None:
            raise Stop("ARCHIVE_ALREADY_EXISTS", name)
        record = {**{key: lock[key] for key in IDENTITY}, "session_guid": session["sessionGuid"],
                  "city_name": state["cityName"], "frame": frame}
        self.ledger["pending"] = {"kind": "save", "archive": True, "slot": name, "started_at": started, "record": record,
                                  "last_save_before": session.get("lastSave"),
                                  **({"traffic_save": traffic_save} if traffic_save else {})}
        self._commit()
        self._post("/game/save", name=name, **traffic_save)
        return self._finish_archive()

    def _finish_archive(self) -> dict[str, Any]:
        pending = self.ledger["pending"]
        name, record = pending["slot"], pending["record"]
        try:
            entry = self._completed_save(name, pending["started_at"], pending["last_save_before"], record["frame"],
                                         record["session_guid"], traffic_save=pending.get("traffic_save"))
        except Stop as stop:
            if stop.exit_code == 4:
                self._drop()
            raise Stop(stop.code, {"archive": name, "detail": stop.reason}, stop.exit_code) from stop
        result = {"code": "ARCHIVED", "name": name, "city": record["city_name"], "frame": record["frame"],
                  "saved_at": entry["lastModified"],
                  **({"checkpoint_guid": entry["checkpointGuid"]} if self.traffic_test else {})}
        self._note("archive", name=name, frame=record["frame"], saved_at=entry["lastModified"],
                   lock={key: record[key] for key in IDENTITY})
        self.ledger["pending"] = None
        self._commit()
        return result

    def _save_unregistered(self, state: dict[str, Any]) -> dict[str, Any]:
        """旧桥：只发一次存档，看列表里的时间确认。没有可核对的完成信号，所以不登记，也不留 pending。"""
        self._paused_city(state)

        def listed() -> dict[Any, dict[str, Any]]:
            saves = self._read("/game/saves").get("saves") or []
            return {s.get("name"): s for s in sorted(saves, key=lambda s: _when(s.get("lastModified")))}

        before = listed()
        free = [name for name in self.slots if not self.ledger["slots"].get(name, {}).get("pinned_by")]
        if not free:
            raise Stop("NO_FREE_SLOT", f"五个槽都被固定；先 unpin 不再对照的槽。{self._pins()}")
        slot = min(free, key=lambda n: (n in before, _when(before.get(n, {}).get("lastModified"))))
        old, started = before.get(slot, {}), _now()
        self.unconfirmed = True  # 发出去就算未定：POST 途中被打断时请求可能已经到了桥
        try:
            self._post("/game/save", name=slot)
        except (Stop, bridge_guard.BridgeGuardError):
            self.unconfirmed = False  # 桥拒绝或守卫没放行，确定没有存
            raise

        def updated() -> dict[str, Any] | None:
            entry = listed().get(slot, {})
            fresh = entry.get("lastModified") != old.get("lastModified") and _when(entry.get("lastModified")) >= _when(started)
            return entry if fresh else None

        entry = self._until(updated, "SAVE_UNCONFIRMED", f"存档列表里还没有看到新的 {slot}。旧桥没有完成信号，"
                                                         "请人在游戏的存档列表里看它的时间，确认之前不要施工，也不要重发")
        self.unconfirmed = False
        return {"code": "SAVED_UNREGISTERED", "slot": slot, "city": state.get("cityName"), "saved_at": entry["lastModified"],
                "replaced": f"{old.get('cityName')} {old.get('lastModified')}" if old else None,
                "note": "未登记，不能用脚本恢复，须由市长在游戏界面里读档"}

    def _doubts(self, lock: dict[str, Any], state: dict[str, Any]) -> list[str]:
        """第一次绑定时，凭已有的采集、体检和登记表核对打开的是不是这座城市；说不清就要批准。"""
        if self._bound(lock):
            return []
        name, guid = state.get("cityName"), state["session"]["sessionGuid"]
        mine = [who for who in self._known(lock["synthetic"]) if _city(who) == _city(lock)]
        known = sorted({str(who["city"]) for who in mine if who["city"]})
        found = self._claimed(lock, guid)
        if any(who["guid"] is not None and not self._same_guid(who["guid"], guid) for who in mine):
            found.append(f"{lock['save_id']} 的采集来自另一座城市（血统号不同），与游戏里打开的「{name}」只是同名或无关")
        if known != [name]:
            found.append(f"{lock['save_id']} 第一次存基准，游戏里打开的是「{name}」，"
                         + (f"已有采集、体检或登记表写的是「{'、'.join(known)}」" if known else "没有采集、体检或登记表能证明是这座城市"))
        return found

    def _claimed(self, lock: dict[str, Any], guid: str) -> list[str]:
        """同一座城市挂在两个 save_id 下，各记各的 revision 下限，回滚后旧号仍能在另一边使用。"""
        return [f"游戏里打开的这座城市已经登记给 {key.rpartition('|')[0]}" for key, city in self.ledger["cities"].items()
                if self._same_guid(city["session_guid"], guid) and key.rpartition("|")[2] == str(lock["synthetic"]).lower()]

    def _pick(self, lock: dict[str, Any]) -> tuple[str, list[str], dict[str, Any] | None]:
        """先用空槽，再用已放弃的时间线，再用最旧的。固定的槽和本城当前最近一份基准不选；别的城市最近一份放到最后。

        文件与登记不符的槽，只有别无可用时才选，并返回要批准的理由。
        """
        slots = self.ledger["slots"]
        files: dict[str, list[dict[str, Any]]] = {}
        for save in self._read("/game/saves").get("saves") or []:
            if save.get("local") is True and save.get("name") in self.slots:
                files.setdefault(save["name"], []).append(save)
        for name in self.slots:
            if name not in slots and name not in files:
                return name, [], None
        clean = [n for n in self.slots if n not in files or not self._stranger(n, files[n][0])]
        newest: dict[Any, str] = {}
        for name in sorted((n for n in clean if n in files and not slots[n]["abandoned"]), key=lambda n: _when(slots[n]["saved_at"])):
            newest[_city(slots[name])] = name
        # 重名时说不清会覆盖哪一份，批准了也不用。
        rest = [n for n in self.slots if n != newest.get(_city(lock)) and not slots.get(n, {}).get("pinned_by") and len(files.get(n, [])) < 2]
        if not rest:
            raise Stop("NO_FREE_SLOT", f"五个槽里除了本城最近一份基准，其余都被固定或有重名；先 unpin 不再对照的槽。{self._pins()}")
        good = [n for n in rest if n in clean]
        if good:
            slot = min(good, key=lambda n: (n in newest.values(), n in files and not slots[n]["abandoned"],
                                           _when(slots[n]["saved_at"]) if n in files else NEVER))
            return slot, [], files[slot][0] if slot in files else None
        if self.traffic_test:
            raise Stop("NO_FREE_SLOT", "no empty or registered traffic test slot is safe to overwrite")
        slot = min(rest, key=lambda n: _when(files[n][0].get("lastModified")))
        return slot, self._stranger(slot, files[slot][0]), files[slot][0]

    def _store(self, slot: str, lock: dict[str, Any], state: dict[str, Any], approval: dict[str, str] | None,
               needs: list[str], *, traffic_save: dict[str, str] | None = None,
               slot_entry: dict[str, Any] | None = None) -> dict[str, Any]:
        """存进 slot。调用方已核对城市、暂停和要覆盖的文件；needs 是凭 approval 放行的事项。"""
        session, slots = state["session"], self.ledger["slots"]
        if traffic_save and self.traffic_test and slot_entry is not None:
            expected = (slots.get(slot) or {}).get("checkpoint_guid")
            if not self._same_guid(slot_entry.get("checkpointGuid"), expected):
                raise Stop("TRAFFIC_SLOT_ASSET_MISMATCH", "the existing test slot is not the registered checkpoint")
            traffic_save = {**traffic_save, "expectCheckpointGuid": expected}
        overview = self._read("/city/overview")
        started = _now()
        record = {**{key: lock[key] for key in IDENTITY},
                  "session_guid": session["sessionGuid"], "city_name": state.get("cityName"), "frame": state["simulation"].get("frameIndex"),
                  "population": overview.get("population"), "money": overview.get("money"),
                  "options": session.get("options"), "pinned_by": None,
                  # 存档这一刻，本城哪些槽已属于放弃的时间线；读回这份存档时照此恢复。
                  "abandoned": False, "discarded": [s["saved_at"] for n, s in slots.items() if n in self.slots and n != slot
                                                    and _city(s) == _city(lock) and s["abandoned"]],
                  # 每次用新目录，写坏或中断都不影响这个槽原来的备份。
                  "backup": f"{slot}/{re.sub(r'[^0-9]', '', started[:26])}", "files": []}
        for name, live in self._locals(lock["synthetic"]).items():
            if live.is_file():
                _write(self.home / record["backup"] / name, live.read_bytes())
                record["files"].append(name)
                self._backup(record, name)  # 登记表已经损坏的话，趁还没存档就停
        self.ledger["pending"] = {"kind": "save", "slot": slot, "started_at": started, "record": record,
                                  "last_save_before": session.get("lastSave"), "approval": approval if needs else None, "needs": needs,
                                  **({"resume_speed": self.resume_speed} if self.resume_speed else {}),
                                  **({"traffic_save": traffic_save} if traffic_save else {})}
        self._commit()
        self._post("/game/save", name=slot, **(traffic_save or {}))
        return self._finish_save()

    def _completed_save(self, name: str, started: str, before: dict[str, Any] | None, frame: int,
                        guid: str, *, traffic_save: dict[str, str] | None = None) -> dict[str, Any]:
        """等同一次原生写盘完成，并从本地存档列表确认实际档。"""
        def saved() -> dict[str, Any] | None:
            session = self._read("/state").get("session") or {}
            last = session.get("lastSave") or {}
            if self.traffic_test and traffic_save and (session.get("nextTrafficScene") != traffic_save["expectTrafficScene"]
                    or not self._same_guid(session.get("sessionGuid"), traffic_save["expectSession"])
                    or str(session.get("loadGeneration")) != traffic_save["expectLoadGeneration"]
                    or _when(last.get("startedAt")) < _when(started)):
                return None
            if last.get("name") != name or last.get("startedAt") == (before or {}).get("startedAt"):
                return None
            if last.get("status") == "failed":
                raise Stop("SAVE_FAILED", {"slot": name, "error": last.get("error")}, 4)
            if last.get("status") != "completed":
                return None
            if last.get("frameIndex") != frame:
                raise Stop("SAVE_MISMATCH", f"存档帧 {last.get('frameIndex')} 与开始时的 {frame} 不同，存档期间游戏没有保持暂停", 4)
            entry = self._entry(name)  # 列表可能晚一点才刷新
            if self.traffic_test and traffic_save and (not entry
                    or not self._same_guid(entry.get("checkpointGuid"), last.get("checkpointGuid"))):
                return None
            return entry if entry and _when(entry.get("lastModified")) >= _when(started) else None

        entry = self._until(saved, "SAVE_PENDING", f"{name} 还没有确认写完")
        if entry.get("valid") is not True or not self._same_guid(entry.get("sessionGuid"), guid):
            raise Stop("SAVE_MISMATCH", {"message": f"{name} 读回来不是本城的有效存档", "found": entry}, 4)
        return entry

    def _finish_save(self) -> dict[str, Any]:
        pending = self.ledger["pending"]
        slot, record = pending["slot"], pending["record"]
        try:
            entry = self._completed_save(slot, pending["started_at"], pending["last_save_before"], record["frame"],
                                         record["session_guid"], traffic_save=pending.get("traffic_save"))
        except Stop as stop:
            if stop.exit_code == 4:
                self._drop()
                if stop.code == "SAVE_FAILED":
                    stop.reason["message"] = "没有存成，台账仍是上一份记录；游戏会先删旧档再写新档，原来那份可能已经不在"
            raise
        old = self.ledger["slots"].get(slot)
        self.ledger["slots"][slot] = {**record, "saved_at": entry["lastModified"], "save_options": entry.get("options"),
                                      **({"checkpoint_guid": entry["checkpointGuid"]} if self.traffic_test else {})}
        city = self.ledger["cities"].setdefault(work_order_lock.city_key(*_city(record)), {"revision_floor": 0})
        city.update(session_guid=record["session_guid"], city_name=record["city_name"])
        if pending["needs"]:
            self._note("save", slot=slot, needs=pending["needs"], approval=pending["approval"],
                       lock={key: record[key] for key in IDENTITY})
        self.ledger["pending"] = None
        self._commit()
        if old:
            shutil.rmtree(self.home / old["backup"], ignore_errors=True)
        return {"code": "SAVED", "slot": slot, "city": record["city_name"], "frame": record["frame"], "saved_at": entry["lastModified"],
                "replaced": old and f"{old['save_id']} {old['wo_id']} r{old['revision']}",
                **({"checkpoint_guid": entry["checkpointGuid"]} if self.traffic_test else {})}

    # -------------------------------------------------------------- 读档

    def _restore(self, slot: str, execute: bool, approval: dict[str, str] | None, skip_hold: bool) -> dict[str, Any]:
        lock = self._writer()
        record = self._slot(slot)
        if _city(record) != _city(lock):
            raise Stop("SLOT_OTHER_CITY", f"{slot} 属于 {record['save_id']}，不是当前工单的城市")
        # 已放弃的时间线和回滚时留下的保留档，不是这次才丢掉的施工。
        later = sorted({s["wo_id"] for n, s in self.ledger["slots"].items() if n in self.slots and not s["abandoned"]
                        and _city(s) == _city(lock) and s["wo_id"] != lock["wo_id"] and _when(s["saved_at"]) > _when(record["saved_at"])})
        needs = [why for why, true in (
            (f"{slot} 是工单 {record['wo_id']} 的，不是本工单的基准", record["wo_id"] != lock["wo_id"]),
            ("恢复保留档会放弃当前进度，且不再另存", slot == self.hold),
            (f"会丢掉其他工单在它之后的施工：{'、'.join(later)}", bool(later)),
            ("不存保留档，读档后无法撤销", skip_hold)) if true]

        for name in record["files"]:
            if self._backup(record, name) is None:
                raise Stop("BACKUP_MISSING", f"{slot} 的 {name} 备份不在了，读档后无法换回")
        state = self._state()
        entry = self._entry(slot) or {}
        identity = [("lastModified", record["saved_at"]), ("sessionGuid", record["session_guid"]),
                    ("options", record["save_options"]), ("valid", True)]
        if self.traffic_test:
            identity.append(("checkpointGuid", record["checkpoint_guid"]))
        changed = {key: {"expected": want, "found": entry.get(key)} for key, want in identity
                   if not (self._same_guid(entry.get(key), want) if key in ("sessionGuid", "checkpointGuid") else entry.get(key) == want)}
        if changed:
            raise Stop("SLOT_CHANGED", {"message": f"{slot} 已经不是登记的那份存档（可能被快速存档覆盖或删除）", "changed": changed})

        loaded = state.get("cityLoaded") is True
        traffic_save = self._traffic_binding(state) if self.traffic_test else None
        if loaded:
            self._own_city(lock, state)
        frame = state["simulation"]["frameIndex"] if loaded else None
        edits = state["session"].get("editsSinceCheckpoint") if loaded else 0
        if type(edits) is not int:
            raise Stop("EDITS_UNKNOWN", "当前桥没有 session.editsSinceCheckpoint（中间版本），说不清有没有未保存的施工，不能读档；"
                                        "请换用完整的新桥，或由市长在游戏界面里恢复")
        hold = loaded and slot != self.hold and not skip_hold
        kept, over, hold_entry = self.ledger["slots"].get(self.hold), [], None
        if hold:
            if kept and kept["pinned_by"]:
                raise Stop("HOLD_PINNED", f"{self.hold} 里是「{kept['city_name']}」（{kept['save_id']}）上次没有成功的回滚之前的进度，不能覆盖。"
                                          "市长确认当前城市不用保留时加 --skip-hold；确认那份进度不要了，凭批准 unpin")
            hold_entry = self._entry(self.hold)
            over = self._stranger(self.hold, hold_entry)
            if kept and not over and _city(kept) != _city(lock):
                over = [f"{self.hold} 里是「{kept['city_name']}」（{kept['save_id']} {kept['wo_id']}，{kept['saved_at'][:19]}）回滚之前的进度，"
                        "会被覆盖，那座城市之后不能再撤销那次回滚"]
            needs += over
        elif edits:
            needs.append(f"上次存档以来桥受理过 {edits} 次写操作，读档后找不回来")
        if not execute:
            return {"code": "PREVIEW", "slot": slot, "city": record["city_name"], "saved_at": record["saved_at"],
                    "slot_revision": record["revision"], "discard_frames": frame - record["frame"] if loaded else None,
                    "unsaved_edits": edits, "discard_work_of": later, "population": record["population"], "hold": hold,
                    "needs_approval": needs, "note": UNSEEN if loaded else None}
        self._need(needs, approval)
        if loaded:
            # 施工放开游戏时留下的停止帧没到期，桥就不肯读档。取消只清停止帧并停住游戏：
            # 帧号不变，/sim/ 请求也不计入 editsSinceCheckpoint，下面的核对照旧。
            self._post("/sim/run", cancel="true")
        if hold:
            self._store(self.hold, lock, state, approval, over, traffic_save=traffic_save, slot_entry=hold_entry)
            state = self._state()
            if self.traffic_test:
                current_binding = self._traffic_binding(state)
                unchanged = (current_binding["expectTrafficScene"] == traffic_save["expectTrafficScene"]
                             and current_binding["expectLoadGeneration"] == traffic_save["expectLoadGeneration"]
                             and self._same_guid(current_binding["expectSession"], traffic_save["expectSession"]))
                if not unchanged:
                    raise Stop("TRAFFIC_BASELINE_SCENE_MISMATCH", "traffic test scene changed while saving the hold")
            now = (state.get("simulation") or {}).get("frameIndex"), state["session"].get("editsSinceCheckpoint")
            if now != (frame, 0):
                raise Stop("GAME_MOVED", f"存保留档之后城市又有变化（帧 {frame} → {now[0]}，桥又受理 {now[1]} 次写操作），暂停后重新执行")
            self.ledger["slots"][self.hold]["pinned_by"] = UNFINISHED  # 读档没有成功之前，这份进度不能被再次覆盖

        load = {"slot": slot, "expectSavedAt": record["saved_at"], "expectSession": record["session_guid"],
                **({"expectFrame": frame, "expectEdits": 0 if hold else edits} if loaded else {})}
        if traffic_save:
            load.update(expectTrafficScene=traffic_save["expectTrafficScene"],
                        expectLoadGeneration=traffic_save["expectLoadGeneration"], expectCheckpointGuid=record["checkpoint_guid"])
        self.ledger["pending"] = {
            "kind": "restore", "stage": "loading", "slot": slot, "started_at": _now(), "from_frame": frame, "edits": edits, "hold": hold,
            "started_generation": state["session"].get("loadGeneration"), "approval": approval,
            "lock": {key: lock[key] for key in IDENTITY},
            **({"traffic_load": {key: str(value) for key, value in load.items()}} if traffic_save else {})}
        self._commit()
        self._post("/game/load", **load)
        return self._finish_restore()

    def _finish_restore(self) -> dict[str, Any]:
        pending = self.ledger["pending"]
        slot, started = pending["slot"], pending["started_generation"]
        record = self.ledger["slots"][slot]
        if pending["stage"] == "loading":
            def done() -> bool:
                ping = self._read("/ping", timeout=3.0)
                return ping.get("isLoading") is False and (ping.get("loadGeneration") or 0) > started

            self._until(done, "RESTORE_PENDING", f"还没有确认 {slot} 读完；如果游戏没在加载、城市也没有变，可能没有开始读档")
            wrong, since_load = self._mismatch(record, slot, started)
            if wrong:
                pending["mismatch"] = wrong
                self._commit()
                raise Stop("RESTORE_MISMATCH", wrong, 4)
            # 先定下新号和去处再动文件，中断后照样续做，不会换号。
            pending.pop("mismatch", None)
            pending.update(stage="files", since_load=since_load, new_revision=self._next_revision(record, pending),
                           abandoned=f"abandoned/{re.sub(r'[^0-9]', '', pending['started_at'][:26])}")
            self._commit()
        self._swap(record, pending)
        self._bound(record)["revision_floor"] = pending["new_revision"]
        slots = self.ledger["slots"]
        if slots.get(self.hold, {}).get("pinned_by") == UNFINISHED and _city(slots[self.hold]) == _city(record):
            slots[self.hold]["pinned_by"] = None  # 别的城市没做完的回滚，它的进度继续留着
        for name in self.slots:
            if name in slots and _city(slots[name]) == _city(record):
                slots[name]["abandoned"] = (_when(slots[name]["saved_at"]) > _when(record["saved_at"])
                                            or slots[name]["saved_at"] in record["discarded"])
        self._note("restore", **{key: pending[key] for key in (
            "slot", "started_at", "from_frame", "edits", "lock", "approval", "new_revision", "abandoned")})
        self.ledger["pending"] = None
        self._commit()
        return {"code": "RESTORED", "slot": slot, "city": record["city_name"], "frame": record["frame"], "new_revision": pending["new_revision"],
                "discarded_frames": pending["from_frame"] and pending["from_frame"] - record["frame"],
                "discarded_edits": pending["edits"], "since_load": pending.get("since_load"),
                "abandoned": str(self.home / pending["abandoned"]), "undo": self.hold if pending["hold"] else None,
                "next": [f"释放旧锁，以 revision {pending['new_revision']} 重新取锁；实体编号全部重新回读",
                         "推进 0.25 游戏小时后暂停，重新采集、登记时序、跑 full 体检，再重新编制工单",
                         f"提醒市长：快速存档会写进 {slot}，手动存档请另起名。桥只数得出它自己受理的施工，玩家手工改动没有计入"]}

    def _mismatch(self, record: dict[str, Any], slot: str, started: int) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """不符的读数，以及读档之后城市又走过的变化。"""
        for attempt in range(PAUSE_TRIES):
            state = self._read("/state")
            simulation, session = state.get("simulation") or {}, state.get("session") or {}
            if simulation.get("paused") is True:
                break
            if attempt < PAUSE_TRIES - 1:
                time.sleep(1.0)
        last = session.get("lastLoad") or {}
        population = self._read("/city/overview").get("population")
        # 读完又走过几帧，人口本来就会变；是不是这份存档由下面的读档身份判定。
        moved = max(0, (simulation.get("frameIndex") or 0) - record["frame"])
        facts = {
            "loadGeneration": (session.get("loadGeneration"), started + 1),
            "lastLoad.slot": (last.get("slot"), slot),
            "lastLoad.startedGeneration": (last.get("startedGeneration"), started),
            "instigatorGuid": (session.get("instigatorGuid"), last.get("guid") or "桥没有记下所读存档的编号"),
            "loadedFrameIndex": (session.get("loadedFrameIndex"), record["frame"]),
            "sessionGuid": (session.get("sessionGuid"), record["session_guid"]),
            "options": (session.get("options"), record["options"]),
            "cityLoaded": (state.get("cityLoaded"), True),
            "paused": (simulation.get("paused"), True),
            **({} if moved else {"population": (population, record["population"])}),
            **({"lastLoad.guid": (last.get("guid"), record["checkpoint_guid"]),
                "trafficIsolationMode": (session.get("trafficIsolationMode"), traffic_execute.SAME_ROOT_ISOLATION)}
               if self.traffic_test else {})}
        return ({name: {"expected": want, "found": got} for name, (got, want) in facts.items()
                 if not (self._same_guid(got, want) if name in ("instigatorGuid", "sessionGuid", "lastLoad.guid") else got == want)},
                {"frames": moved, "population": [record["population"], population]} if moved else None)

    # -------------------------------------------------------------- 本地文件

    def _locals(self, synthetic: bool) -> dict[str, Path]:
        base = self._logs(synthetic)
        return {REGISTRY: base / REGISTRY, TIMESERIES: base / "metrics" / TIMESERIES}

    def _logs(self, synthetic: bool) -> Path:
        if self.traffic_test:
            return work_order_lock.traffic_root(self.lock_path)
        return self.lock_path.parent / "demo" if synthetic else self.lock_path.parent

    def _backup(self, record: dict[str, Any], name: str, revision: int | None = None) -> bytes | None:
        """槽位备份的内容；登记表是本城的，就改绑到新 revision。"""
        file = self.home / record["backup"] / name
        if not file.is_file():
            return None
        data = file.read_bytes()
        if name != REGISTRY:
            return data
        registry = json.loads(data.decode("utf-8-sig"))
        who = identity_of(registry)
        if revision is None or _city(who) != _city(record):
            return data
        bind_identity(registry, save_id=who["save_id"], run_id=who["run_id"], synthetic=who["synthetic"], revision=str(revision))
        return (json.dumps(registry, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    def _swap(self, record: dict[str, Any], pending: dict[str, Any]) -> None:
        """换回槽位备份。现有文件先完整存进 abandoned 再替换，所以可以从任何一步重做。"""
        fresh = {name: self._backup(record, name, pending["new_revision"]) for name in record["files"]}
        lost = [name for name, data in fresh.items() if data is None]
        if lost:
            raise Stop("BACKUP_MISSING", f"游戏已经读回，但槽位备份 {'、'.join(lost)} 不在了，本地文件都没有动")
        for name, live in self._locals(record["synthetic"]).items():
            data = fresh.get(name)
            if live.is_file():
                current = live.read_bytes()
                if current == data:
                    continue
                self._keep(self.home / pending["abandoned"], name, current)
            if data is not None:
                _write(live, data)
            else:
                live.unlink(missing_ok=True)

    @staticmethod
    def _keep(folder: Path, name: str, data: bytes) -> None:
        for n in count():
            target = folder / (f"{n}-{name}" if n else name)
            if not target.exists():
                return _write(target, data)
            if target.read_bytes() == data:
                return None

    def _known(self, synthetic: bool) -> list[dict[str, Any]]:
        """登记表、时序、体检和采集里写下的身份。读不出的文件和坏行跳过，其余照算。"""
        files, snapshots = self._locals(synthetic), self._logs(synthetic) / "snapshot"
        found = []
        for path in (files[REGISTRY], files[TIMESERIES], snapshots / "audit_summary.json", *snapshots.glob("raw_*.json")):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for part in text.splitlines() if path == files[TIMESERIES] else [text]:
                try:
                    item = json.loads(part)
                except ValueError:
                    continue
                state = item.get("state") if isinstance(item, dict) else None
                state = state if isinstance(state, dict) else {}
                session = state.get("session")
                found.append({**identity_of(item, city=state.get("cityName")),
                              "guid": session.get("sessionGuid") if isinstance(session, dict) else None})
        return found

    def _next_revision(self, record: dict[str, Any], pending: dict[str, Any]) -> int:
        """本城出现过的最大号加一；重用旧号会让放弃的采集、体检、登记被当成当前的。"""
        found = [*self._known(record["synthetic"]), *map(identity_of, (*self.ledger["slots"].values(), pending["lock"]))]
        return max(self._bound(record)["revision_floor"],
                   *(_revision(who["revision"]) for who in found if _city(who) == _city(record))) + 1

    # -------------------------------------------------------------- 接续、固定、人工关闭

    def _wait(self) -> dict[str, Any]:
        pending = self.ledger["pending"]
        if not pending:
            raise Stop("NOTHING_PENDING", "没有未收尾的存档或读档")
        lock = self._lock()
        if _city(lock) != _city(pending.get("record") or pending["lock"]):
            raise Stop("LOCK_MISMATCH", "未收尾的操作属于另一座城市，须用那座城市的锁接续")
        if pending["kind"] == "restore":
            return self._finish_restore()
        if pending.get("archive") is True:
            return self._finish_archive()
        if pending.get("resume_speed"):
            self.simulation = {"note": f"save --brief 停下的游戏没有自动恢复（停下前 {pending['resume_speed']} 倍速），"
                                       "wait 也不代为放开；仍停着就请在游戏里放开"}
        result = self._finish_save()
        if pending["slot"] == self.hold:
            result["next"] = "保留档已存好，读档还没有发出；重新执行 restore"
        return result

    def _pins(self) -> str:
        """每个固定着的槽是谁固定的、存于哪一帧：看得出哪些工单已经验收、可以 unpin。"""
        held = [f"{name} 由 {s['pinned_by']} 固定（{s['city_name']}，r{s['revision']}，帧 {s['frame']}）"
                for name, s in sorted(self.ledger["slots"].items()) if name in self.slots and s.get("pinned_by")]
        return "现在固定着：" + "；".join(held) + "。对应工单已验收的用 unpin --slot <槽名> --wo-id <工单号> 解开" if held else ""

    def _pin(self, slot: str, wo_id: str, before: str | None, after: str | None,
             approval: dict[str, str] | None = None) -> dict[str, Any]:
        if not str(wo_id or "").strip():
            raise Stop("WO_REQUIRED", "须写明是哪张工单在对照")
        if self.ledger["pending"]:
            raise Stop("PENDING", "还有未收尾的存档或读档")
        record = self._slot(slot)
        held = record["pinned_by"]
        if held == UNFINISHED and after is None:
            # 里面可能是那座城市仅有的回滚前进度。
            self._need([f"{slot} 里是「{record['city_name']}」（{record['save_id']}）没有完成的回滚之前的进度，解除后会被下一次回滚覆盖"], approval)
            before = held
            self._note("unpin", slot=slot, wo_id=wo_id, approval=approval, record=dict(record))
        if held not in (before, after):
            raise Stop("PINNED_BY_OTHER", f"{slot} 由 {held or '无'} 固定，与 {wo_id} 不符")
        record["pinned_by"] = after
        self._commit()
        return {"code": "PINNED" if after else "UNPINNED", "slot": slot, "pinned_by": after}

    def _rebind(self, approval: dict[str, str] | None) -> dict[str, Any]:
        """把这个 save_id 改绑到游戏里打开的城市。原先登记的槽是另一座城市的，退出台账；文件不动，以后要覆盖仍须批准。"""
        lock = self._writer()
        state = self._state()
        if state.get("cityLoaded") is not True:
            raise Stop("CITY_NOT_READY", "先在游戏里打开这个 save_id 真正的城市")
        guid, name, before = self._guid(state), state.get("cityName"), self._bound(lock)
        if before and before["session_guid"] == guid:
            raise Stop("ALREADY_BOUND", f"{lock['save_id']} 登记的就是游戏里这座「{name}」")
        slots = self.ledger["slots"]
        gone = {n: slots[n] for n in sorted(slots) if _city(slots[n]) == _city(lock)}
        needs = [f"{lock['save_id']} 将从「{before and before['city_name']}」改绑到「{name}」（{guid}）", *self._claimed(lock, guid),
                 *(f"{n}（{s['wo_id']}，{s['saved_at'][:19]}）退出登记，以后只能由市长在游戏里读"
                   + ("；它是没有完成的回滚之前的进度" if s["pinned_by"] == UNFINISHED else "") for n, s in gone.items())]
        self._need(needs, approval)
        for n in gone:
            del slots[n]
        self.ledger["cities"][work_order_lock.city_key(*_city(lock))] = {
            "session_guid": guid, "city_name": name, "revision_floor": before["revision_floor"] if before else 0}
        self._note("rebind", needs=needs, approval=approval, save_id=lock["save_id"], synthetic=lock["synthetic"], before=before,
                   after={"session_guid": guid, "city_name": name}, slots=gone)
        self._commit()
        return {"code": "REBOUND", "save_id": lock["save_id"], "city": name, "was": before and before["city_name"],
                "unregistered": list(gone), "next": "重新存基准；改绑前的采集和体检若不是这座城市的，须重做"}

    def _resolve(self, approval: dict[str, str] | None) -> dict[str, Any]:
        if not approval:
            raise Stop("APPROVAL_REQUIRED", "须写明批准人和证据")
        pending = self.ledger["pending"]
        if not pending:
            raise Stop("NOTHING_PENDING", "没有未收尾的存档或读档")
        result: dict[str, Any] = {"code": "RESOLVED", "closed": f"{pending['kind']} {pending['slot']}"}
        if pending["kind"] == "restore":
            # 说不准游戏停在哪条时间线，两边的旧号都不能再用。
            record = self.ledger["slots"][pending["slot"]]
            city = self._bound(record)
            city["revision_floor"] = self._next_revision(record, pending)
            result.update(new_revision=city["revision_floor"], next=[
                "以新 revision 重新取锁、采集和体检；读档前的进度仍在 " + self.hold if pending["hold"] else "以新 revision 重新取锁、采集和体检",
                f"登记表和时序没有自动换回：槽位备份在 {self.home / record['backup']}，"
                f"已移走的原件在 {self.home / (pending.get('abandoned') or 'abandoned')}；按游戏现场决定用哪一份"])
        self._note("resolve", approval=approval, pending=pending)
        self.ledger["pending"] = None
        self._commit()
        return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="基准档与读档回滚")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("save", help="存一份本工单的基准档")
    k = sub.add_parser("archive", help="另存一份成果档，不占用也不轮换基准槽")
    for command in (s, k):
        command.add_argument("--isolated-traffic-order", type=Path,
                             help=argparse.SUPPRESS if command is s else "交通测试工单；普通工单不给")
    s.add_argument("--brief", action="store_true", help="短暂停：自己停下游戏，存完恢复原样；结果未定时保持暂停")
    r = sub.add_parser("restore", help="读回一个槽；默认只预检")
    all_slots = (*SLOTS, HOLD, *work_order_lock.TRAFFIC_BASELINE_SLOTS, work_order_lock.TRAFFIC_HOLD_SLOT)
    r.add_argument("--slot", required=True, choices=all_slots)
    r.add_argument("--execute", action="store_true", help="真正读档")
    r.add_argument("--skip-hold", action="store_true", help="城市已坏到存不了时，凭批准不存保留档")
    w = sub.add_parser("wait", help="接着核对上次没有结果的存档或读档，不重发")
    b = sub.add_parser("rebind", help="市长批准后，把 save_id 改绑到游戏里打开的城市")
    for command in (s, k, r, w, b):
        command.add_argument("--lock-token", required=True)
        command.add_argument("--timeout", type=float, default=TIMEOUT_S, help="最多等多少秒")
    pins = {}
    for name in ("pin", "unpin"):
        p = pins[name] = sub.add_parser(name, help="对照期间不让这个槽被轮换" if name == "pin" else "解除固定")
        p.add_argument("--slot", required=True, choices=all_slots)
        p.add_argument("--wo-id", required=True)
    status = sub.add_parser("status", help="查看台账，不访问游戏")
    v = sub.add_parser("resolve", help="市长批准后关闭没有结果的操作")
    for command, required in ((s, False), (r, False), (pins["unpin"], False), (b, True), (v, True)):
        command.add_argument("--approved-by", required=required)
        command.add_argument("--evidence", required=required)
    for command in (status, w, b, v):
        command.add_argument("--traffic-test", action="store_true", help="use the separated traffic rollback ledger")
    args = parser.parse_args(argv)
    traffic_test = (getattr(args, "isolated_traffic_order", None) is not None or getattr(args, "traffic_test", False)
                    or work_order_lock.is_traffic_rollback_slot(getattr(args, "slot", "")))
    job = Rollback(getattr(args, "lock_token", None), timeout=getattr(args, "timeout", TIMEOUT_S), traffic_test=traffic_test)
    if args.command == "restore":
        result = job.restore(args.slot, execute=args.execute, approved_by=args.approved_by, evidence=args.evidence,
                             skip_hold=args.skip_hold)
    elif args.command == "pin":
        result = job.pin(args.slot, args.wo_id)
    elif args.command == "unpin":
        result = job.unpin(args.slot, args.wo_id, args.approved_by, args.evidence)
    elif args.command == "save":
        result = job.save(args.approved_by, args.evidence, brief=args.brief, traffic_order=args.isolated_traffic_order)
    elif args.command == "archive":
        result = job.archive(traffic_order=args.isolated_traffic_order)
    elif args.command in ("rebind", "resolve"):
        result = getattr(job, args.command)(args.approved_by, args.evidence)
    else:
        result = getattr(job, args.command)()
    dump_json(result)
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
