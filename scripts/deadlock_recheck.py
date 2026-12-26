#!/usr/bin/env python3
"""deadlock_recheck.py — 读到死锁先不急着停手：什么都不建，让游戏走约 10 游戏分钟再读一次。

市长 2026-12-26 同意：“读到死锁马上停止施工，什么都不建，让游戏走约 10 游戏分钟再读一次。还在就停手，散了就接着放。”
依据见 15 册 §2.5：桥只看读取那一帧里停着的车有没有互相挡成一圈，游戏自己每辆车约每 64 帧查一次；暂停时车不动，停着等不会散。

plan_executor.py（推进、观察、停下后的核对、划区前）和 build_campaign.py 都走这里，不单独运行。停手线仍是 0：
  只读到死锁一条才重读；和缺水、缺电、污水倒灌、人口、瓶颈或读不到的项一起出现，直接停。
  第二次读到大于 0，不论是不是同一处，停手；关不掉的弹窗、失焦、读不到数、走不完，按没散处理。
  途中冒出的里程碑、解锁弹窗照 popups.py 关掉，接着走完。
  同一次运行里散过 MAX_RECHECKS 次又出现，不再重读，直接停：反复成圈说明路口有毛病。
同一次运行指同一张工单接着跑，连续施工指同一次命令；因死锁停手后再跑，从头数。
重读期间只发推进、暂停和读数请求，不碰工单锁，调用方要一直握着锁。

发送中途要查死锁（比如按清单放地，每 50 框或 30 秒查一次），在两次请求之间调用，见 plan_executor._Run.check_deadlock：
  self.check_deadlock(step["op_id"])   # 没有死锁、或重读后散了就返回；没散抛 STOP_LINE，保持暂停
调用前这一步已发的请求都要有回执并落盘。散了以后帧号、self.clock 都已更新，接着发下一框即可；凭旧帧号记的时间要重读。
"""
from __future__ import annotations

import time
from typing import Any, Callable, NamedTuple

RECHECK_H = 1 / 6    # 重读前让城市走多久：约 10 游戏分钟，市长同意的口径
MAX_RECHECKS = 2     # 同一次运行里最多重读几次，第三次出现直接停
WALK_S = 60.0        # 走这一段最多等几秒；4 倍速实测约 9 秒，项目初值
POLL_S = 1.0
LOG_MAX = 20
LINE = "死锁"        # 停手线里死锁那一条的开头，plan_executor._breaches 用同一个


class Gear(NamedTuple):
    """重读要用的几样东西，由调用方用自己的持锁通道提供。"""
    state: Callable[[], dict[str, Any]]   # 现在的 simulation
    run: Callable[..., None]              # hours= 推进，cancel=True 停下
    read: Callable[[], dict[str, Any]]    # 一组读数，带 frame
    where: Callable[[dict[str, Any]], str]  # 读数 → 死锁在哪几段路
    save: Callable[[], None]              # 把 book 落盘
    book: dict[str, Any]                  # {"used": 重读过几次, "log": [...]}
    made: list[dict[str, Any]]            # 本次命令遇到的，写进回执
    errors: tuple[type[Exception], ...]   # 读写出错时抛的
    frames_per_hour: float
    slack: int                            # 离目标帧差这么多以内算走到
    clear: Callable[[dict[str, Any], bool], Any] | None = None  # (simulation, 关完要不要停着)：关掉能自动关的弹窗，关不掉抛 errors 里的


def only(found: list[str]) -> bool:
    """触到的停手线是不是只有死锁一条。"""
    return len(found) == 1 and found[0].startswith(LINE)


def _entry(reading: dict[str, Any]) -> dict[str, Any]:
    return {"count": reading["deadlocks"], "places": reading.get("deadlock_places") or [],
            "game_time": reading.get("game_time"), "frame": reading.get("frame")}


def _walk(gear: Gear) -> str | None:
    """让城市走 RECHECK_H 再停稳。走成返回 None，否则返回没走成的原因。"""
    sim, hours = gear.state(), round(RECHECK_H, 3)
    if gear.clear and gear.clear(sim, True):
        sim = gear.state()
    if sim.get("paused") is not True:
        return "游戏没有停着，不是本程序在推进"
    if sim.get("forcedPause"):
        return f"游戏被 {sim['forcedPause']} 卡住（弹窗或窗口失焦）"
    start = sim["frameIndex"]
    target = start + int(hours * gear.frames_per_hour)
    gear.run(hours=hours)
    until = time.monotonic() + WALK_S
    while True:
        time.sleep(POLL_S)
        sim = gear.state()
        if gear.clear and gear.clear(sim, False):  # 关掉后按原来的样子走，停止帧还在；没自己走起来就补发剩下的
            sim = gear.state()
            if sim["paused"] and not sim.get("forcedPause") and start <= sim["frameIndex"] < target - gear.slack:
                gear.run(hours=round(max(0.1, (target - sim["frameIndex"]) / gear.frames_per_hour), 3))
                continue
        if sim.get("forcedPause"):  # 不发取消：那会清掉停止帧，解除后游戏反而没有停下的时候
            return f"游戏被 {sim['forcedPause']} 卡住（弹窗或窗口失焦），解除后会自己走完剩下的几分钟再停"
        if sim["frameIndex"] < start:
            return "游戏帧号变小了，可能读回了旧档"
        late = time.monotonic() >= until
        if sim["frameIndex"] >= target - gear.slack and sim["paused"]:
            return None
        if sim["frameIndex"] > target + gear.slack or late:  # 平常到目标帧自己会停
            gear.run(cancel=True)
        if late:
            return f"{WALK_S:g} 秒没走完 10 游戏分钟，已暂停"


def watch(reading: dict[str, Any], look: Callable[[dict[str, Any]], list[str]], gear: Gear,
          gate: Callable[[], str | None] | None = None) -> tuple[dict[str, Any], list[str]]:
    """判停手线，只有死锁一条时重读。返回 (现在的读数, 触到的停手线)；后者非空就停手。

    look(读数) 返回触到的各条，两次读数都会经过它，起点和连续时段照常记。gate 返回城市现在不能走的原因（有半截工程等）。
    重读走过的帧由调用方按返回读数的 frame 接上。
    """
    found = look(reading)
    if not only(found):
        return reading, found
    book, used = gear.book, gear.book.get("used", 0)
    entry = {"first": _entry(reading), "second": None, "cleared": False}
    book["log"] = [*book.get("log", []), entry][-LOG_MAX:]
    gear.made.append(entry)
    again = None
    if used >= MAX_RECHECKS:
        why = f"本次运行里已经重读过 {used} 次、散了又出现，不再重读：反复成圈说明路口有毛病，先查路口"
    else:
        try:
            why = gate and gate()
            why = why and f"现在不能让城市走，没有重读：{why}"
            if not why:
                book["used"] = used + 1
                gear.save()  # 推进前就记，断在半路也算用过一次
                why = _walk(gear)
                why = why and f"重读没做成，按没散处理：{why}"
            if not why:
                again = gear.read()
        except gear.errors as exc:
            why = f"重读没做成，按没散处理：{exc}"
    if again is not None:
        entry["second"] = _entry(again)
        first = f"{entry['first']['game_time']} 读到 {reading['deadlocks']} 处{gear.where(reading)}"
        found = look(again)
        entry["cleared"] = again["deadlocks"] == 0
        if entry["cleared"]:
            entry["note"] = f"死锁 {reading['deadlocks']} → 0{gear.where(reading)}"
        else:
            now = "读不到" if again["deadlocks"] is None else f"仍有 {again['deadlocks']} 处{gear.where(again)}"
            why = f"死锁重读过：{first}；走约 10 游戏分钟，{again.get('game_time')} {now}"
        reading = again
    if why:
        entry["why"] = why
        found = [*found, why]
        book["used"] = 0  # 因死锁停手，这次运行到此为止
    gear.save()
    return reading, found
