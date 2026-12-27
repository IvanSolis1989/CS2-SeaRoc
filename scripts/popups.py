"""挡住时间推进的弹窗。里程碑和“标志性建筑解锁”只有关闭一个按钮，照它关掉并记进回执；
别的弹窗关不掉或要人选，不替市长选，停下报出来。只在桥回报 forcedPause=popup 时动手。未实机验证。
"""
from __future__ import annotations

import time
from typing import Any

import sim_hold
from _common import now_iso

DISMISS_MAX = 10  # 里程碑弹窗一次关一个，连着升几级也到不了这个数


def held(sim: dict[str, Any]) -> bool:
    return sim.get("forcedPause") == "popup"


def _state(bridge: Any) -> dict[str, Any]:
    return bridge.read("/state").get("simulation") or {}


def clear(bridge: Any, *, keep_paused: bool, sim: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """游戏被弹窗按住时关掉它；首个成功回执即记进 bridge.popups，后续成功并入同一条。

    弹窗记着原来在跑，一关就自己恢复速度：keep_paused 为真时关完随即暂停。须持锁。
    """
    if not held(sim if sim is not None else _state(bridge)):
        return None
    record: dict[str, Any] = {"at": now_iso(), "milestones": 0, "signature_unlocks": 0}
    for _ in range(DISMISS_MAX):
        seen = bridge.read("/ui/popups")
        milestone, signature = seen.get("pendingMilestonePopup") is not None, seen.get("pendingSignaturePopups") or 0
        if not (milestone or signature):
            break
        status, body = bridge.call("POST", "/ui/popups/dismiss", {})
        if status != 200:
            raise sim_hold.HoldError("POPUP_NEEDS_MAYOR", f"关弹窗的请求被拒（{status} {body}），请市长在游戏里处理后再运行")
        first = record["milestones"] == record["signature_unlocks"] == 0
        record["milestones"] += int(milestone)
        record["signature_unlocks"] += signature
        if first:
            bridge.popups.append(record)
        time.sleep(sim_hold.SETTLE_S)
    left = True
    for attempt in range(sim_hold.SETTLE_TRIES):
        if attempt:
            time.sleep(sim_hold.SETTLE_S)
        if not held(_state(bridge)):
            left = False
            break
    if left:
        closed = record["milestones"] or record["signature_unlocks"]
        raise sim_hold.HoldError("POPUP_NEEDS_MAYOR", ("关掉里程碑和解锁弹窗后游戏仍被弹窗按住" if closed else "游戏被一个不认识的弹窗按住")
                                 + "，可能要人选择，没有替市长选。请市长在游戏里处理后，用同一条命令再运行")
    if keep_paused:
        status, body = bridge.call("POST", "/sim/control", {"paused": True})
        if status != 200:
            raise sim_hold.HoldError("GAME_NOT_PAUSED", f"弹窗关掉后暂停请求被拒（{status} {body}），请市长在游戏里暂停后再试")
    return record


def clear_then_pause(bridge: Any, hold: Any) -> dict[str, Any] | None:
    """短暂停的开头。有弹窗先让它按原样放开，再由 hold 停下，才记得住原来在不在跑；没有 hold 时关完保持暂停。
    返回停下后的 simulation；没有 hold 返回 None。
    """
    if hold is None:
        clear(bridge, keep_paused=True)
        return None
    sim = hold.simulation()
    if clear(bridge, keep_paused=False, sim=sim):
        sim = None
    return hold.pause(sim)


def receipt(bridge: Any) -> dict[str, Any]:
    """并进 run、observe 回执的字段；没关过弹窗时为空。"""
    return {"popups": bridge.popups} if bridge.popups else {}
