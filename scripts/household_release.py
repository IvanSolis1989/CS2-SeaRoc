#!/usr/bin/env python3
"""household_release.py — 分批放等着离家的成年子女，放完自动把离家空房门槛调回暂停。改门槛的唯一入口。

平时门槛是 1000000，等于暂停离家。门槛一低于空房数，游戏每 2048 帧查一次，每次轮到固定的一组人（共 16 组），
其中有工作、付得起房租的全放走，不看空房够不够。所以每批这样做：
  1. 短暂停，把门槛调到“最大一组的人数加 5% 余量，再加刚放出还没安顿的人数”，空房不多于这个数时游戏自己就不放；
  2. 先记账，再用 /sim/run 推进 2040 帧，最多碰上一次检查，到点由桥自动停。进程中途被杀，游戏也停在这里，不会一批接一批放；
  3. 把门槛调回 1000000 并读回，再按等待人数的减少量补记这一批放了多少。没补上的，下次按整组算。
没到目标、空房还够，就接着放下一批。一批不能拆，最后一批可能超出目标。轮到已经放空的组时这一轮放不出人，接着走下一轮。

用法（施工席持正式施工锁，游戏在跑的时候执行；1 倍速一批约 40 秒，放后台跑）
  household_release.py release --count 人数 --lock-token T
  household_release.py close   --lock-token T     只把门槛调回暂停
  household_release.py status                     只读：门槛、空房、等待人数，和每批放人前后的全城读数

退出码：0 完成或放了一部分；2 没有放，门槛是暂停；3 要处理，先看 code：
MOVE_OUT_GATE_OPEN 是门槛没能确认调回：马上暂停游戏再跑 close，游戏已退出的下次载入后先跑 close；
BATCH_INTERRUPTED 是中途出错，门槛没有留低，回执写了已放人数，游戏留在当时的状态。
命令超时或被杀、没有回执时，也先跑 close。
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
RUN_HOURS = (CHECK_FRAMES - 8) * 24 / 262144  # /sim/run 按游戏小时收；桥的自动停最多晚 7 帧，少走 8 帧才不会碰上两次检查
GROUP_MARGIN = 1.05     # 各组人数不完全相等，项目初值
SETTLE_FRAMES = 8 * CHECK_FRAMES  # 放出后这么久之内，先当他们还占着空房，项目初值
FEW = 0.01              # 一轮放出不到一组的这个比例，算没放出人（老死、随家庭迁走也会让等待人数略减）
POLL_S, STALL_S = 1.0, 60.0       # 推进时多久读一次；帧号这么久不动就停手
READ_TRIES = 10         # 只读请求断线时最多读几次，存档卡顿时桥会短时不应
CLOSE_S = 300.0         # 收回门槛失败时一直重试这么久，载入途中桥会拒绝
MAX_COUNT = 200000


class Stop(Exception):
    def __init__(self, code: str, reason: Any, exit_code: int = 2) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.exit_code = code, reason, exit_code


PROBLEMS = (Stop, sim_hold.HoldError, bridge_guard.BridgeGuardError, OSError)


class Releaser:
    def __init__(self, token: str | None = None, *, lock_path: Path | None = None, ledger: Path = LEDGER,
                 transport: Callable[..., Any] | None = None) -> None:
        self.token, self.lock_path, self.ledger, self.transport = token, lock_path, ledger, transport

    # ------------------------------------------------------------ 读写桥
    def call(self, method: str, path: str, params: dict[str, Any]) -> tuple[int, Any]:
        """写请求只发一次；只读的断线或桥一时不应就重读。"""
        tries = READ_TRIES if method == "GET" else 1
        for attempt in range(1, tries + 1):
            try:
                status, body = self._send(method, path, params)
                if status < 500 or attempt == tries:
                    break
            except bridge_guard.BridgeTransportError:
                if attempt == tries:
                    raise
            time.sleep(POLL_S)
        return status, body

    def _send(self, method: str, path: str, params: dict[str, Any]) -> tuple[int, Any]:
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

    def city(self) -> dict[str, Any] | None:
        """全城读数只用来报告，读不到写 None，不影响放人。"""
        try:
            status, body = self.call("GET", "/city/facts", {"sections": "population,housing"})
        except bridge_guard.BridgeGuardError:
            return None
        sections = body.get("sections") if status == 200 and isinstance(body, dict) else None
        if not isinstance(sections, dict):
            return None

        def read(*path: str) -> Any:
            value: Any = sections
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            return value
        return {"population": read("population", "data", "population"), "moved_in_month": read("population", "data", "movedIn"),
                "households_in_homes": read("housing", "data", "total", "households"),
                "homeless": read("population", "data", "homeless"), "moved_away_month": read("population", "data", "movedAway"),
                "no_suitable_property_month": read("population", "data", "movedAwayByReason", "NoSuitableProperty")}

    def set_gate(self, value: int) -> None:
        status, body = self.call("POST", SET_PATH, {"minFree": value})
        if status != 200:
            raise Stop("MOVE_OUT_REFUSED", {"status": status, "body": body})
        if self.gate()["minFree"] != value:
            raise Stop("MOVE_OUT_NOT_APPLIED", f"写了 {value}，读回不是这个数")

    def close(self) -> None:
        """写的是固定值，重发不会多做；设置文件也读到了才算调回。载入途中桥会拒绝，所以一直试到 CLOSE_S。"""
        until = time.monotonic() + CLOSE_S
        while True:
            try:
                self.set_gate(CLOSED)
                if self.gate().get("settingsFileValue") == CLOSED:
                    return
                last = "设置文件里的值没有读回"
            except (Stop, bridge_guard.BridgeTransportError) as exc:
                last = str(exc)
            except bridge_guard.BridgeGuardError as exc:  # 锁没了，重试也没用
                last, until = str(exc), 0.0
            if time.monotonic() >= until:
                raise Stop("MOVE_OUT_GATE_OPEN", {"error": last, "next": "门槛没能确认调回，游戏可能在跑：马上暂停游戏，再跑 "
                                                  "household_release.py close；游戏已退出的，下次载入后先跑 close"}, 3)
            time.sleep(POLL_S)

    # ------------------------------------------------------------ 账本
    def _records(self) -> list[dict[str, Any]]:
        if not self.ledger.exists():
            return []
        try:
            return load_json(str(self.ledger))["batches"]
        except (ValueError, KeyError, TypeError) as exc:
            raise Stop("LEDGER_BROKEN", f"{self.ledger} 读不懂：{exc}") from exc

    def _earlier(self, lock: dict[str, Any], frame: int) -> list[tuple[int, int]]:
        """本城以前真放出过人的各批（帧，放出人数），没补上实数的按整组算。读过旧档后帧号更大的不算。"""
        return [(row["frame"], row["group"] if row["released"] is None else row["released"]) for row in self._records()
                if (row["save_id"], row["synthetic"]) == (lock["save_id"], lock["synthetic"]) and row["frame"] <= frame
                and (row["released"] is None or row["released"] >= row["group"] * FEW)]

    # ------------------------------------------------------------ 放人
    def _next(self, gate: dict[str, Any], lock: dict[str, Any], frame: int) -> dict[str, Any]:
        """下一批的组人数上限和门槛；blocked 非空就不能放。"""
        earlier = self._earlier(lock, frame)
        # 分组是固定的，放过的组空了、没放过的还是满的，所以把最近 15 批放掉的人加回去再除以 16。
        waiting = gate["waitingToMoveOut"]
        group = min(waiting, math.ceil((waiting + sum(n for _, n in earlier[1 - GROUPS:])) / GROUPS * GROUP_MARGIN))
        unsettled = sum(n for at, n in earlier if frame - at < SETTLE_FRAMES)
        floor, free = min(CLOSED, max(group + unsettled, gate.get("gameDefault") or 1)), gate["freeHomes"]["total"]
        blocked: tuple[str, Any] | None = None
        if not waiting:
            blocked = "NOBODY_WAITING", "没有人在等着离家"
        elif free <= floor or gate["minFreeAskingRent"] <= 0:
            blocked = "HOMES_SHORT", {"free_homes": free, "need_more_than": floor, "just_released": unsettled,
                                      "why": "空房放不下下一批" + (f"；刚放出的 {unsettled} 人先算占着房，放出约 {SETTLE_FRAMES} 帧后不再预留"
                                                            if unsettled else "")}
        return {"group": group, "floor": floor, "blocked": blocked}

    def _one_check(self, hold: sim_hold.Hold) -> dict[str, Any]:
        """推进不到一个检查间隔，返回自动停住后的状态。"""
        scene = hold._scene(hold.state)
        status, body = self.call("POST", "/sim/run", {"hours": RUN_HOURS, "speed": hold.speed})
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

    def _batch(self, hold: sim_hold.Hold, lock: dict[str, Any], gate: dict[str, Any], plan: dict[str, Any],
               rows: list[dict[str, Any]]) -> dict[str, Any]:
        """放一批。放低门槛之前先记账，收回后补上实数；rows 收本次运行的各批。"""
        row: dict[str, Any] = {
            **{key: lock[key] for key in ("save_id", "synthetic", "run_id", "wo_id", "revision")}, "at": now_iso(),
            "frame": hold.state["simulation"]["frameIndex"], "group": plan["group"], "min_free": plan["floor"],
            "free_homes": gate["freeHomes"]["total"], "waiting_before": gate["waitingToMoveOut"], "waiting_after": None,
            "released": None, "before": self.city()}
        past, scene = self._records(), hold._scene(hold.state)
        dump_json({"batches": [*past, row]}, str(self.ledger))
        rows.append(row)
        state: dict[str, Any] | None = None
        try:
            self.set_gate(plan["floor"])
            state = self._one_check(hold)
        finally:
            try:
                if state is None:  # 先停住，再调门槛
                    self.call("POST", "/sim/run", {"cancel": "true"})
            except bridge_guard.BridgeGuardError:
                pass  # 停不住也要把门槛调回去
            finally:
                self.close()
                after = self.gate()["waitingToMoveOut"]
                hold.simulation()
                if hold._scene(hold.state) == scene:  # 途中换了载入的城市，这个人数不是本城的，留着不补
                    row.update(waiting_after=after, released=max(0, row["waiting_before"] - after))
                    dump_json({"batches": [*past, row]}, str(self.ledger))
        hold.record_authorized_stop(state)
        return row

    def release(self, count: int) -> dict[str, Any]:
        if not 0 < count <= MAX_COUNT:
            raise Stop("COUNT_INVALID", f"人数要在 1 到 {MAX_COUNT} 之间")
        lock = bridge_guard.validate_work_order_lock(self.token, lock_path=self.lock_path)
        if lock["synthetic"] or lock.get("traffic_test"):
            raise Stop("LOCK_NOT_FORMAL", "要用主城的正式施工锁")
        hold = sim_hold.Hold(self.call)
        sim, gate = hold.simulation(), self.gate()
        if gate.get("settingsProblem"):
            raise Stop("SETTINGS_PROBLEM", gate["settingsProblem"])
        if gate["minFree"] != CLOSED:  # 上次没收回的先收回
            self.close()
            gate = self.gate()
        if sim.get("paused") is not False or sim.get("forcedPause"):
            raise Stop("GAME_PAUSED", "放人要让游戏走约 2048 帧。现在游戏停着，这条命令不替别人放开；等游戏恢复运行再执行")
        if blocked := self._next(gate, lock, sim["frameIndex"])["blocked"]:
            raise Stop(*blocked)
        rows: list[dict[str, Any]] = []
        stopped: tuple[str, Any] = ("RELEASED", None)
        total = empty = 0
        try:
            hold.pause()
            while total < count:
                gate = self.gate()
                plan = self._next(gate, lock, hold.state["simulation"]["frameIndex"])
                if plan["blocked"]:
                    stopped = plan["blocked"]
                    break
                released = self._batch(hold, lock, gate, plan, rows)["released"]
                total, empty = total + released, empty + 1 if released < plan["group"] * FEW else 0
                if empty == GROUPS:
                    stopped = "NONE_QUALIFIED", "16 组都轮过一遍，几乎没人放出：剩下的没工作，或收入不够最低租金"
                    break
        except PROBLEMS as exc:
            reason = {"error": getattr(exc, "reason", None) or str(exc), "released": sum(row["released"] or 0 for row in rows),
                      "batches_not_counted": sum(row["released"] is None for row in rows)}
            if getattr(exc, "code", None) == "MOVE_OUT_GATE_OPEN":
                raise Stop("MOVE_OUT_GATE_OPEN", reason, 3) from exc
            raise Stop("BATCH_INTERRUPTED", {**reason, "gate": "门槛没有留低", "game": "游戏留在现在的状态，没有自动放开"}, 3) from exc
        try:
            game: Any = hold.release()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
            game = {"paused": None, "note": f"交还时没有得到确认，看一眼游戏停没停：{exc}"}
        return {"ok": total > 0, "code": stopped[0], "reason": stopped[1], "target": count, "released": total,
                "batches": [{key: row[key] for key in ("released", "min_free", "free_homes", "waiting_before", "waiting_after")} for row in rows],
                "gate": f"已调回 {CLOSED}", "game": game,
                "next": "放出的人要过一阵才找到房或离城；隔一阵跑 household_release.py status 看人口有没有回来"}

    def status(self) -> dict[str, Any]:
        gate, now, rows = self.gate(), self.city(), self._records()
        return {"ok": True, "gate_closed": gate["minFree"] == CLOSED, "min_free": gate["minFree"],
                "free_homes": gate["freeHomes"], "waiting": gate["waitingToMoveOut"], "settings_problem": gate.get("settingsProblem"),
                "now": now, "batches": [{key: row[key] for key in ("at", "save_id", "revision", "frame", "released", "before")} for row in rows[-10:]],
                "released_total": sum(row["released"] or 0 for row in rows),
                "note": "before 是那一批放人前的全城读数，和 now 比。放出的人住进新房前游戏不算他们是人口，所以人口会先掉约一批，住进去才回来，"
                        "households_in_homes 跟着涨。没找到房就离城的，游戏不记进 homeless、moved_away_month 和 no_suitable_property_month，"
                        "只能从人口和住户数没有回来看出。带 month 的是全城本月数，跨月重新计。released 是等待人数的净减少，"
                        "写 null 的那批没来得及数，按整组预留"}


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
