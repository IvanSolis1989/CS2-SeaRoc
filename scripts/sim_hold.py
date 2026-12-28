"""sim_hold.py — 短暂停：自己停下游戏，做完马上放开。plan_executor、rollback_slots、capture_snapshot 共用，不单独运行。

停下用 /sim/control，它不清定时运行的停止帧；放开有两种：
  restore  恢复成停下之前的样子。原来就停着的保持停着。
  release  放开，但到时自动停（/sim/run）。没人看着的时候，城市最多自己走这么久。
中途出错或进程被杀，游戏留在暂停状态。
"""
from __future__ import annotations

import time
from typing import Any, Callable

RUN_ON_H = 6.0  # 放开后最多自己走几个游戏小时，项目初值；1 倍速约 18 分钟
SETTLE_TRIES, SETTLE_S = 20, 0.25  # 暂停未读到时才等，再读原生状态


class HoldError(Exception):
    def __init__(self, code: str, reason: Any) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


class Hold:
    """call(method, path, params) 返回 (HTTP 状态, 响应体)，由各脚本用自己的持锁通道提供。"""

    def __init__(self, call: Callable[[str, str, dict[str, Any]], tuple[int, Any]], *,
                 read_state: Callable[[], dict[str, Any]] | None = None) -> None:
        self.call = call
        self.read_state = read_state
        self.state: dict[str, Any] = {}
        self._started = False
        self._paused_scene: tuple[Any, ...] | None = None
        self._paused_frame: int | None = None
        self.was_running = False  # 第一次停下之前，游戏是不是在跑
        self.speed = 1.0          # 当时的倍速
        self.forced_by: str | None = None  # 开始时被弹窗或失焦按住；解除后界面会自己恢复原速度，/sim/control 拦不住
        self.since: float | None = None  # 这次从什么时候开始停着（time.monotonic）
        self.held = 0.0  # 之前几次一共停了几秒

    def _request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        status, body = self.call(method, path, params)
        if status != 200 or not isinstance(body, dict):
            raise HoldError("SIM_CONTROL_FAILED", {"path": path, "status": status, "body": body})
        return body

    def simulation(self) -> dict[str, Any]:
        self.state = {}
        self.state = self.read_state() if self.read_state is not None else self._request("GET", "/state", {})
        sim = self.state.get("simulation")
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

    @staticmethod
    def _scene(state: dict[str, Any]) -> tuple[Any, ...]:
        session = state.get("session")
        session = session if isinstance(session, dict) else {}
        return (state.get("cityName"), session.get("sessionGuid"), session.get("loadGeneration"),
                session.get("loadedFrameIndex"))

    def _finish_pause(self) -> None:
        self.lap()
        self.since = None
        self._paused_scene = None
        self._paused_frame = None

    def pause(self) -> dict[str, Any]:
        """沿用原生已暂停状态。发出暂停后，读到一个有帧号的暂停状态即返回。"""
        sim = self.simulation()
        scene = self._scene(self.state)
        running_speed = None
        if sim.get("paused") is False:
            self._finish_pause()
            running_speed = float(sim.get("selectedSpeed") or 1.0)
            self._request("POST", "/sim/control", {"paused": True})  # 回执只有选速，没有当前帧
            for attempt in range(SETTLE_TRIES):
                if attempt:
                    time.sleep(SETTLE_S)
                sim = self.simulation()
                if sim.get("paused") is True and type(sim.get("frameIndex")) is int:
                    break
        if sim.get("paused") is not True or type(sim.get("frameIndex")) is not int:
            raise HoldError("GAME_NOT_PAUSED", "游戏没有可确认的原生暂停帧；请市长在游戏里暂停后再试")
        if not self._started:
            self.forced_by = sim.get("forcedPause")
            if running_speed is not None and not self.forced_by:
                self.was_running, self.speed = True, running_speed
            self._started = True
        frame = sim["frameIndex"]
        if running_speed is not None and self.was_running and not sim.get("forcedPause") and self._scene(self.state) == scene:
            self._paused_scene = scene
            self._paused_frame = frame
            self.speed = running_speed
        elif self._owns_pause() and (sim.get("forcedPause") or (scene, frame) != (self._paused_scene, self._paused_frame)):
            self._finish_pause()
        self.lap()
        self.since = time.monotonic()
        return sim

    def _owns_pause(self) -> bool:
        return self._paused_scene is not None and self.since is not None

    def record_authorized_stop(self, state: dict[str, Any]) -> None:
        """使用显式推进流程已确认属于本次原生命令的停帧。单独读取当前状态不能证明归属。"""
        sim = state.get("simulation")
        expected_frame = self._paused_frame
        if not self._owns_pause() or expected_frame is None or self._scene(state) != self._paused_scene or not isinstance(sim, dict):
            return
        frame = sim.get("frameIndex")
        if sim.get("paused") is True and not sim.get("forcedPause") and type(frame) is int and frame >= expected_frame:
            self._paused_frame = frame

    def restore(self) -> dict[str, Any]:
        """恢复成停下之前的样子。原来就停着的不动它，但重读一次，照实写现在停没停。"""
        sim = self.simulation()  # 处理期间可能新弹出强停界面
        paused = sim.get("paused")
        if type(paused) is not bool:
            raise HoldError("SIM_CONTROL_FAILED", "交还前没有读到原生暂停状态")
        forced = self.forced_by or sim.get("forcedPause")
        changed_scene = self._owns_pause() and self._scene(self.state) != self._paused_scene
        frame = sim.get("frameIndex")
        changed_frame = self._owns_pause() and (type(frame) is not int or frame != self._paused_frame)
        can_resume = self._owns_pause() and paused and not forced and not changed_scene and not changed_frame
        self._finish_pause()
        if not can_resume:
            if forced:
                note = f"游戏有 {forced} 强制暂停记录（弹窗或窗口失焦）；" + (
                    "现在还停着，解除后可能自己继续走，要停住请在游戏里手动暂停" if paused else "现在已经在走了")
            elif changed_scene:
                note = "已换载入场景，保持当前暂停" if paused else "已换载入场景，保持当前速度"
            elif changed_frame and paused:
                note = "当前帧与本次暂停帧不同，保持暂停"
            elif self.was_running:
                note = "当前暂停未由本次操作发起，保持暂停" if paused else "游戏已恢复运行，保持当前速度"
            else:
                note = "开始前游戏就停着，保持暂停" if paused else "开始前游戏停着，中途被人放开，现在在走"
            return {"paused": paused, "note": note}
        body = self._request("POST", "/sim/control", {"speed": self.speed})
        return {"paused": body.get("paused") is not False, "speed": self.speed}

    def release(self, hours: float = RUN_ON_H) -> dict[str, Any]:
        """放开，走满 hours 游戏小时自动停。弹窗会按住游戏不走，照实写进回执。"""
        if not self._owns_pause():
            raise HoldError("SIM_PAUSE_NOT_OWNED", "没有本次操作可自动恢复的暂停，保持当前模拟状态")
        sim = self.simulation()
        if self._scene(self.state) != self._paused_scene:
            self._finish_pause()
            raise HoldError("SIM_PAUSE_NOT_OWNED", "已换载入场景，保持当前模拟状态")
        if forced := sim.get("forcedPause"):
            self._finish_pause()
            raise HoldError("SIM_PAUSE_NOT_OWNED", f"交还前发现模拟仍被 {forced} 按住，保持暂停")
        if sim.get("paused") is not True:
            self._finish_pause()
            raise HoldError("SIM_PAUSE_NOT_OWNED", "交还前未读到原生暂停，保持当前模拟状态")
        frame = sim.get("frameIndex")
        if type(frame) is not int or frame != self._paused_frame:
            self._finish_pause()
            raise HoldError("SIM_PAUSE_NOT_OWNED", "当前帧与本次暂停帧不同，保持暂停")
        self._finish_pause()
        body = self._request("POST", "/sim/run", {"hours": hours, "speed": self.speed})
        held = body.get("forcedPause")
        return {"paused": bool(held), "speed": self.speed, "auto_pause_frame": body.get("targetFrame"),
                **({"note": f"游戏被 {held} 卡住，解除后才会继续走"} if held else {})}
