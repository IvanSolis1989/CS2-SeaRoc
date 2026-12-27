"""sim_hold.py — 短暂停：自己停下游戏，做完马上放开。plan_executor、rollback_slots、capture_snapshot 共用，不单独运行。

停下用 /sim/control，它不清定时运行的停止帧；放开有两种：
  restore  恢复成停下之前的样子。原来就停着的保持停着。
  release  放开，但到时自动停（/sim/run）。没人看着的时候，城市最多自己走这么久。
中途出错或进程被杀，游戏留在暂停状态。
"""
from __future__ import annotations

import time
from typing import Any, Callable

import definition_evidence

RUN_ON_H = 6.0  # 放开后最多自己走几个游戏小时，项目初值；1 倍速约 18 分钟
SETTLE_TRIES, SETTLE_S = 20, 0.25  # 发出暂停后，当前这一帧还会走完
CLEANUP_WINDOW_VERSION = "0.9.0-searoc.14"
BASE_NATIVE_PAUSE_VERSION = "0.9.0-searoc.13"
NATIVE_PAUSE_VERSIONS = (BASE_NATIVE_PAUSE_VERSION, CLEANUP_WINDOW_VERSION, *definition_evidence.BRIDGE_VERSIONS)
CLEANUP_WINDOW_CAPABILITY = "nativeCleanupPreviewWindow"


def tools_clear(status: dict[str, Any], *, require_hub_fields: bool = True, bridge_version: str | None = None,
                state: Any = None, baseline: Any = None, handshake: Any = None) -> bool:
    if bridge_version in definition_evidence.BRIDGE_VERSIONS:
        if ((handshake is not None or bridge_version in definition_evidence.UI_HANDOFF_BRIDGE_VERSIONS)
                and (not definition_evidence.supports_definitions(handshake) or handshake["version"] != bridge_version)):
            return False
        observed = definition_evidence.tool_baseline(status, state=state, handshake=handshake) if state is not None else None
        return observed is not None and (baseline is None or definition_evidence.same_baseline(baseline, observed))
    if "definitionBaseline" in status:
        return False  # A scoped response cannot be used as legacy zero-residue proof.
    tools, residue = status.get("tools"), status.get("residue")
    if not isinstance(tools, list) or not tools or any(not isinstance(tool, dict) or tool.get("stage") != "Idle" for tool in tools):
        return False
    flags = ("hubPreviewCleanupPending", "hubPreviewCleanupNeedsReload")
    if require_hub_fields or any(field in status for field in flags):
        if any(status.get(field) is not False for field in flags):
            return False
        require_hub_fields = True
    if require_hub_fields or "residue" in status:
        return isinstance(residue, dict) and all(type(residue.get(key)) is int and residue[key] == 0
                                                 for key in definition_evidence.RESIDUE)
    return True


def cleanup_sample_matches(status: dict[str, Any], stamp: dict[str, Any]) -> bool:
    observation = status.get("definitionObservation")
    residue = status.get("residue")
    if (status.get("samplePhase") != "cleanup" or type(status.get("updateSequence")) is not int
            or status["updateSequence"] < 0 or not isinstance(observation, dict) or not isinstance(residue, dict)
            or observation.get("status") != "OBSERVED_NATIVE_DEFINITION_COMPONENTS"
            or observation.get("sameFrame") is not True or observation.get("paused") is not True
            or observation.get("before") != stamp or observation.get("after") != stamp):
        return False
    evidence = observation.get("evidence")
    return (isinstance(evidence, dict) and evidence.get("complete") is True
            and type(evidence.get("total")) is int and evidence["total"] >= 0
            and type(residue.get("definitions")) is int and evidence["total"] == residue["definitions"])


def preview_can_wait_for_cleanup(status: dict[str, Any], stamp: dict[str, Any]) -> bool:
    """Admit a bounded native wait request, never proof the world is already clear."""
    if not cleanup_sample_matches(status, stamp) or status.get("activeTool") != "DefaultToolSystem":
        return False
    tools, residue = status.get("tools"), status["residue"]
    return (isinstance(tools, list) and bool(tools)
            and all(isinstance(tool, dict) and tool.get("stage") == "Idle" for tool in tools)
            and status.get("hubPreviewCleanupPending") is False and status.get("hubPreviewCleanupNeedsReload") is False
            and all(type(residue.get(key)) is int and residue[key] == 0 for key in ("temp", "errorMarkers")))


class HoldError(Exception):
    def __init__(self, code: str, reason: Any) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


def validate_definition_scope(value: Any, scene: Any, *, baseline: Any = None) -> dict[str, Any]:
    confirmed = definition_evidence.preserved_scope(value, before=baseline, state=scene)
    if confirmed is None:
        raise HoldError("DEFINITION_SCOPE_UNVERIFIED", "原生定义基线、暂停场景或本单标记清理未证实")
    return confirmed


class Hold:
    """call(method, path, params) 返回 (HTTP 状态, 响应体)，由各脚本用自己的持锁通道提供。"""

    def __init__(self, call: Callable[[str, str, dict[str, Any]], tuple[int, Any]]) -> None:
        self.call = call
        self.was_running = False  # 第一次停下之前，游戏是不是在跑
        self.speed = 1.0          # 当时的倍速
        self.forced_by: str | None = None  # 开始时被弹窗或失焦按住；解除后界面会自己恢复原速度，/sim/control 拦不住
        self.origin: str | None = None  # running / already_paused / interface_paused
        self.first_state: dict[str, Any] | None = None
        self.running_state: dict[str, Any] | None = None
        self.paused_state: dict[str, Any] | None = None
        self.pause_observation: dict[str, Any] | None = None
        self.since: float | None = None  # 这次从什么时候开始停着（time.monotonic）
        self.held = 0.0  # 之前几次一共停了几秒

    def _request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        status, body = self.call(method, path, params)
        if status != 200 or not isinstance(body, dict):
            raise HoldError("SIM_CONTROL_FAILED", {"path": path, "status": status, "body": body})
        return body

    def simulation(self) -> dict[str, Any]:
        return self._simulation(self._request("GET", "/state", {}))

    @staticmethod
    def _simulation(state: dict[str, Any]) -> dict[str, Any]:
        sim = state.get("simulation")
        if not isinstance(sim, dict):
            raise HoldError("CITY_NOT_READY", "游戏里没有打开城市")
        return sim

    def lap(self) -> None:
        """这次停着的时间记进总数，重新起算。"""
        if self.since is not None:
            self.held, self.since = self.held + time.monotonic() - self.since, time.monotonic()

    def seconds(self) -> float:
        """到现在一共停了几秒，不含中途放开的时间。"""
        return round(self.held + (time.monotonic() - self.since if self.since is not None else 0.0), 1)

    def pause(self, sim: dict[str, Any] | None = None, *, state: dict[str, Any] | None = None,
              require_zero_speed: bool = False) -> dict[str, Any]:
        """停下并确认帧号不再变。原生定义采样还要求连续读回选速与生效速度均为零。"""
        if sim is None:
            state = state if state is not None else self._request("GET", "/state", {})
            sim = self._simulation(state)
        if self.origin is None:
            self.first_state = state
            if sim.get("paused") is True:
                self.forced_by = sim.get("forcedPause")
                self.origin = "interface_paused" if self.forced_by else "already_paused"
            else:
                self.origin = "running"
        if sim.get("paused") is not True:
            self.running_state = state
            if self.since is None and not self.was_running:
                self.was_running, self.speed = True, float(sim.get("selectedSpeed") or 1.0)
            self.pause_observation = None
            body = self._request("POST", "/sim/control", {"paused": True})
            observation = body.get("pauseObservation")
            if isinstance(observation, dict):
                self.pause_observation = observation
        last = None
        for attempt in range(SETTLE_TRIES):
            if attempt:
                time.sleep(SETTLE_S)
            state = self._request("GET", "/state", {})
            sim = self._simulation(state)
            frame = sim.get("frameIndex")
            paused = sim.get("paused") is True and type(frame) is int
            if require_zero_speed:
                paused = paused and all(type(sim.get(key)) in (int, float) and sim[key] == 0
                                        for key in ("selectedSpeed", "effectiveSpeed"))
            if paused and frame == last:
                self.lap()
                self.since = time.monotonic()
                self.paused_state = state
                return sim
            last = frame if paused else None
        if require_zero_speed:
            raise HoldError("GAME_NOT_PAUSED", "未读到连续两次同帧的零选速及零生效速度，未开始原生定义采样")
        raise HoldError("GAME_NOT_PAUSED", "发了暂停，游戏却没有停稳；请市长在游戏里暂停后再试")

    def restore(self) -> dict[str, Any]:
        """恢复成停下之前的样子。原来就停着的不动它，但重读一次，照实写现在停没停。"""
        self.lap()
        self.since = None
        self.running_state = self.paused_state = self.pause_observation = None
        if not self.was_running:
            paused = self.simulation().get("paused") is True
            if self.forced_by:
                note = f"开始时游戏被 {self.forced_by} 按住（弹窗或窗口失焦）；" + (
                    "现在还停着，解除后可能自己继续走，要停住请在游戏里手动暂停" if paused else "现在已经在走了")
            else:
                note = "开始前游戏就停着，保持暂停" if paused else "开始前游戏停着，中途被人放开，现在在走"
            return {"paused": paused, "note": note}
        body = self._request("POST", "/sim/control", {"speed": self.speed})
        return {"paused": body.get("paused") is not False, "speed": self.speed}

    def release(self, hours: float = RUN_ON_H) -> dict[str, Any]:
        """放开，走满 hours 游戏小时自动停。弹窗会按住游戏不走，照实写进回执。"""
        if not self.was_running:
            return self.restore()
        self.lap()
        self.since = None
        self.running_state = self.paused_state = self.pause_observation = None
        body = self._request("POST", "/sim/run", {"hours": hours, "speed": self.speed})
        held = body.get("forcedPause")
        return {"paused": bool(held), "speed": self.speed, "auto_pause_frame": body.get("targetFrame"),
                **({"note": f"游戏被 {held} 卡住，解除后才会继续走"} if held else {})}
