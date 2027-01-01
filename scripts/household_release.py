#!/usr/bin/env python3
"""household_release.py — 分批放等着离家的成年子女，放完自动把离家空房门槛调回暂停。改门槛的唯一入口。

平时门槛是 1000000，等于暂停离家。门槛一低于空房数，游戏每 2048 帧查一次，每次轮到等待者的十六分之一，
其中有工作、付得起房租的全放走，不看空房够不够。所以每批这样做：
  1. 短暂停，把门槛调到“一组人数加 5% 余量，再加刚放出还没安顿的人数”，空房不多于这个数时游戏自己就不放；
  2. 用 /sim/run 推进 2048 帧，正好一轮检查，到点由桥自动停。进程中途被杀，游戏也停在这里，不会一批接一批放；
  3. 把门槛调回 1000000 并读回，再按等待人数的减少量记这一批放了多少。
没到目标、空房还够，就接着放下一批。一批不能拆，最后一批可能超出目标。

用法（施工席持正式施工锁，游戏在跑的时候执行）
  household_release.py release --count 人数 --lock-token T
  household_release.py close   --lock-token T     只把门槛调回暂停
  household_release.py status                     只读：门槛、空房、等待人数，和每批放人前后的人口、无家可归、离城读数

退出码：0 完成或放了一部分；2 没有放，门槛仍是暂停；3 要处理，先看 code：
MOVE_OUT_GATE_OPEN 是门槛没能确认调回，先跑 close；BATCH_INTERRUPTED 是这一批没走完，门槛已经调回，游戏停着。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import sim_hold  # noqa: E402
from _common import REPO_ROOT, dump_json, load_json, now_iso  # noqa: E402

LEDGER = REPO_ROOT / "logs" / "household-release.json"
READ_PATH, SET_PATH = "/city/households/move-out", bridge_guard.HOUSEHOLD_MOVE_OUT_PATH
CLOSED = 1000000        # 桥收的最大值，空房到不了这个数
GROUPS = 16             # LeaveHouseholdSystem 每次只处理一个 UpdateFrame，共 16 组
CHECK_FRAMES = 2048     # 两次检查之间的帧数
CHECK_HOURS = CHECK_FRAMES * 24 / 262144  # /sim/run 按游戏小时收
GROUP_MARGIN = 1.05     # 各组人数不完全相等，项目初值
SETTLE_FRAMES = 8 * CHECK_FRAMES  # 放出后这么久之内，先当他们还占着空房，项目初值
POLL_S, STALL_S = 1.0, 60.0       # 推进时多久读一次；帧号这么久不动就停手
MAX_COUNT = 200000


class Stop(Exception):
    def __init__(self, code: str, reason: Any, exit_code: int = 2) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.exit_code = code, reason, exit_code


PROBLEMS = (Stop, sim_hold.HoldError, bridge_guard.BridgeGuardError)


class Releaser:
    def __init__(self, token: str | None = None, *, lock_path: Path | None = None, ledger: Path = LEDGER,
                 transport: Callable[..., Any] | None = None) -> None:
        self.token, self.lock_path, self.ledger, self.transport = token, lock_path, ledger, transport

    # ------------------------------------------------------------ 读写桥
    def call(self, method: str, path: str, params: dict[str, Any]) -> tuple[int, Any]:
        reply = bridge_guard.guarded_request(
            method, f"{path}?{urlencode(params)}" if params else path,
            role=bridge_guard.WRITER_ROLE if self.token else "snapshot-analyst", lock_token=self.token,
            lock_path=self.lock_path, timeout=15.0, transport=self.transport, return_http_error=True,
            household_release=path == SET_PATH)
        body = reply.get("body")
        try:
            body = json.loads(body)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], body

    def gate(self) -> dict[str, Any]:
        status, body = self.call("GET", READ_PATH, {})
        homes = body.get("freeHomes") if isinstance(body, dict) else None
        if status != 200 or not isinstance(homes, dict) or any(
                type(value) is not int for value in (homes.get("total"), body.get("minFree"), body.get("waitingToMoveOut"),
                                                     body.get("minFreeAskingRent"))):
            raise Stop("MOVE_OUT_UNREADABLE", {"status": status, "body": body})
        return body

    def people(self) -> dict[str, Any] | None:
        """人口读数只用来报告，读不到写 None，不影响放人。"""
        try:
            status, body = self.call("GET", "/city/facts", {"sections": "population"})
        except bridge_guard.BridgeGuardError:
            return None
        section = (body.get("sections") or {}).get("population") if status == 200 and isinstance(body, dict) else None
        facts = section.get("data") if isinstance(section, dict) else None
        if not isinstance(facts, dict):
            return None
        reasons = facts.get("movedAwayByReason")
        return {"population": facts.get("population"), "homeless": facts.get("homeless"), "moved_away_month": facts.get("movedAway"),
                "no_suitable_property_month": reasons.get("NoSuitableProperty") if isinstance(reasons, dict) else None}

    def set_gate(self, value: int) -> None:
        status, body = self.call("POST", SET_PATH, {"minFree": value})
        if status != 200:
            raise Stop("MOVE_OUT_REFUSED", {"status": status, "body": body})
        if self.gate()["minFree"] != value:
            raise Stop("MOVE_OUT_NOT_APPLIED", f"写了 {value}，读回不是这个数")

    def close(self) -> None:
        """写的是固定值，重发不会多做；设置文件也读到了才算调回。"""
        last: Any = None
        for attempt in range(3):
            if attempt:
                time.sleep(POLL_S)
            try:
                self.set_gate(CLOSED)
                if self.gate().get("settingsFileValue") == CLOSED:
                    return
                last = "设置文件里的值没有读回"
            except (Stop, bridge_guard.BridgeGuardError) as exc:
                last = str(exc)
        raise Stop("MOVE_OUT_GATE_OPEN", {"error": last, "next": "门槛没能确认调回暂停。先让游戏停着，再跑 household_release.py close"}, 3)

    # ------------------------------------------------------------ 放人
    def _records(self) -> list[dict[str, Any]]:
        return load_json(str(self.ledger))["batches"] if self.ledger.exists() else []

    def _unsettled(self, scene: Any, frame: int) -> int:
        """刚放出、可能还在找房的人数。读过旧档的帧号会变小，那些不算。"""
        return sum(row["released"] for row in self._records()
                   if row["scene"] == scene and 0 <= frame - row["frame"] < SETTLE_FRAMES)

    @staticmethod
    def _floor(gate: dict[str, Any], unsettled: int) -> int:
        group = math.ceil(gate["waitingToMoveOut"] / GROUPS * GROUP_MARGIN)
        return min(CLOSED, max(group + unsettled, gate.get("gameDefault") or 1, 1))

    def _blocked(self, gate: dict[str, Any], unsettled: int) -> tuple[str, Any] | None:
        if not gate["waitingToMoveOut"]:
            return "NOBODY_WAITING", "没有人在等着离家"
        floor, free = self._floor(gate, unsettled), gate["freeHomes"]["total"]
        if free <= floor or gate["minFreeAskingRent"] <= 0:
            return "HOMES_SHORT", {"free_homes": free, "need_more_than": floor, "just_released": unsettled,
                                   "why": "空房放不下下一批" + (f"；刚放出的 {unsettled} 人先算占着房，再走约 {SETTLE_FRAMES} 帧后重算" if unsettled else "")}
        return None

    def _one_check(self, hold: sim_hold.Hold) -> dict[str, Any]:
        """推进一轮检查，返回自动停住后的状态。"""
        scene = hold._scene(hold.state)
        status, body = self.call("POST", "/sim/run", {"hours": CHECK_HOURS, "speed": hold.speed})
        target = body.get("targetFrame") if status == 200 and isinstance(body, dict) else None
        if type(target) is not int:
            raise Stop("SIM_RUN_FAILED", {"status": status, "body": body})
        seen, since = None, time.monotonic()
        while True:
            time.sleep(POLL_S)
            sim = hold.simulation()
            if hold._scene(hold.state) != scene:
                raise Stop("CITY_CHANGED", "推进途中换了载入的城市")
            frame = sim.get("frameIndex")
            if sim.get("paused") is True and type(frame) is int and frame >= target:
                return hold.state
            if frame != seen:
                seen, since = frame, time.monotonic()
            elif time.monotonic() - since > STALL_S:
                raise Stop("SIM_STALLED", {"frame": frame, "target": target, "forced_pause": sim.get("forcedPause")})

    def _batch(self, hold: sim_hold.Hold, lock: dict[str, Any], gate: dict[str, Any], floor: int) -> dict[str, Any]:
        people, problem = self.people(), None
        scene, start = list(hold._scene(hold.state)), hold.state["simulation"]["frameIndex"]
        try:
            self.set_gate(floor)
            hold.record_authorized_stop(self._one_check(hold))
        except PROBLEMS as exc:
            problem = exc
        finally:
            try:
                if problem is not None:  # 先停住，再调门槛
                    self.call("POST", "/sim/run", {"cancel": "true"})
            except bridge_guard.BridgeGuardError:
                pass  # 停不住也要把门槛调回去
            finally:
                self.close()
        after = self.gate()
        row = {**{key: lock[key] for key in ("save_id", "synthetic", "run_id", "wo_id", "revision")}, "at": now_iso(), "scene": scene,
               "frame": hold.simulation().get("frameIndex"), "start_frame": start, "min_free": floor,
               "free_homes": gate["freeHomes"]["total"], "waiting_before": gate["waitingToMoveOut"],
               "waiting_after": after["waitingToMoveOut"], "before": people,
               "released": max(0, gate["waitingToMoveOut"] - after["waitingToMoveOut"])}
        dump_json({"batches": [*self._records(), row]}, str(self.ledger))
        if problem is not None:
            raise Stop("BATCH_INTERRUPTED", {"error": str(problem), "released_this_batch": row["released"],
                                             "gate": "门槛已调回暂停", "game": "游戏留在现在的状态，没有自动放开"}, 3)
        return row

    def release(self, count: int) -> dict[str, Any]:
        if not 0 < count <= MAX_COUNT:
            raise Stop("COUNT_INVALID", f"人数要在 1 到 {MAX_COUNT} 之间")
        lock = bridge_guard.validate_work_order_lock(self.token, lock_path=self.lock_path)
        hold = sim_hold.Hold(self.call)
        sim, gate = hold.simulation(), self.gate()
        if gate.get("settingsProblem"):
            raise Stop("SETTINGS_PROBLEM", gate["settingsProblem"])
        if gate["minFree"] != CLOSED:  # 上次没收回的先收回
            self.close()
            gate = self.gate()
        if sim.get("paused") is not False or sim.get("forcedPause"):
            raise Stop("GAME_PAUSED", "放人要让游戏走约 2048 帧。现在游戏停着，这条命令不替别人放开；等游戏恢复运行再执行")
        unsettled = self._unsettled(list(hold._scene(hold.state)), sim["frameIndex"])
        if blocked := self._blocked(gate, unsettled):
            raise Stop(*blocked)
        hold.pause()
        rows: list[dict[str, Any]] = []
        stopped: tuple[str, Any] = ("RELEASED", None)
        while sum(row["released"] for row in rows) < count:
            gate = self.gate()
            unsettled = self._unsettled(list(hold._scene(hold.state)), hold.state["simulation"]["frameIndex"])
            if blocked := self._blocked(gate, unsettled):
                stopped = blocked
                break
            rows.append(self._batch(hold, lock, gate, self._floor(gate, unsettled)))
            if not rows[-1]["released"]:
                stopped = ("NONE_QUALIFIED", "这一轮检查没有人放出：没工作、收入不够最低租金，或空房刚好被占")
                break
        now = self.gate()
        try:
            game: Any = hold.release()
        except sim_hold.HoldError as exc:
            game = {"paused": None, "note": str(exc)}
        released = sum(row["released"] for row in rows)
        return {"ok": released > 0, "code": stopped[0], "reason": stopped[1], "target": count, "released": released,
                "batches": [{key: row[key] for key in ("released", "min_free", "free_homes", "waiting_before", "waiting_after")} for row in rows],
                "min_free_now": now["minFree"], "free_homes_now": now["freeHomes"]["total"], "waiting_now": now["waitingToMoveOut"],
                "game": game, "next": "放出的人要过一阵才找到房或离城；隔一阵跑 household_release.py status 看无家可归和离城数"}

    def status(self) -> dict[str, Any]:
        gate, now = self.gate(), self.people()
        rows = self._records()
        return {"ok": True, "gate_closed": gate["minFree"] == CLOSED, "min_free": gate["minFree"],
                "free_homes": gate["freeHomes"], "waiting": gate["waitingToMoveOut"], "settings_problem": gate.get("settingsProblem"),
                "now": now, "batches": [{key: row[key] for key in ("at", "save_id", "revision", "frame", "released", "before")} for row in rows[-10:]],
                "released_total": sum(row["released"] for row in rows),
                "note": "before 是那一批放人前的全城读数，和 now 比较看变化。moved_away_month、no_suitable_property_month 是全城本月数，"
                        "跨月会重新计，也包含不是这批放出的人；released 是等待人数的净减少，检查期间新长大的人会让它略偏小"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="分批放等着离家的成年子女，放完自动调回门槛")
    sub = parser.add_subparsers(dest="action", required=True)
    release = sub.add_parser("release", help="放到指定人数就停；空房不够也停")
    release.add_argument("--count", type=int, required=True, help="想放多少人；最后一批可能超出")
    close = sub.add_parser("close", help="只把门槛调回暂停")
    for command in (release, close):
        command.add_argument("--lock-token", required=True)
    sub.add_parser("status", help="只读")
    args = parser.parse_args(argv)
    releaser = Releaser(getattr(args, "lock_token", None))
    try:
        if args.action == "release":
            receipt = releaser.release(args.count)
        elif args.action == "close":
            releaser.close()
            receipt = {"ok": True, "code": "CLOSED", "min_free_now": CLOSED}
        else:
            receipt = releaser.status()
        code = 0 if receipt["ok"] else 2
    except Stop as exc:
        receipt, code = {"ok": False, "code": exc.code, "reason": exc.reason}, exc.exit_code
    except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
        receipt, code = {"ok": False, "code": exc.code, "reason": str(exc)}, 2
    print(json.dumps(receipt, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
