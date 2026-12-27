""".13 的暂停归属取自同一个原生请求，不能回退猜测。"""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_pause_handoff import NativeScene, pe, pp, sim_hold
from test_plan_executor import ExecutorCase, SLOT, now, work_order_lock


class ObservedPauseScene(NativeScene):
    def __init__(self, *, client_gap=1, timer=0, speed_at_post=3, effective_after=0):
        super().__init__()
        self.client_gap, self.timer = client_gap, timer
        self.speed_at_post, self.effective_after = speed_at_post, effective_after
        self.observe_pause = True
        self.force_known = True
        self.observation = None
        self.saves = []
        self.popups = []
        self.facts["bridgeVersion"] = "0.9.0-searoc.13"

    def read(self, path, **params):
        if path == "/game/saves":
            return {"saves": deepcopy(self.saves)}
        data = super().read(path, **params)
        if path == "/state":
            data["simulation"].update(autoPauseTargetFrame=self.timer, forcedPauseKnown=self.force_known)
        elif path == "/ping":
            data["version"] = "0.9.0-searoc.13"
        return data

    def _observation_clock(self, selected, effective, timer):
        return {**self.session, "frameIndex": self.frame, "selectedSpeed": selected, "effectiveSpeed": effective,
                "forcedPause": self.forced, "forcedPauseKnown": self.force_known, "autoPauseTargetFrame": timer}

    def call(self, method, path, params, **kwargs):
        if (method, path, params) != ("POST", "/sim/control", {"paused": True}):
            return super().call(method, path, params, **kwargs)
        self.frame += self.client_gap
        self.facts["frameIndex"] = self.frame
        speed = self.speed_at_post
        if self.timer and self.timer <= self.frame:
            self.timer, speed = 0, 0  # 原生 BridgeSystem 在取队列前检查定时器
        observed_before = self._observation_clock(speed, speed, self.timer)
        status, reply = super().call(method, path, params, **kwargs)
        if self.observe_pause:
            self.observation = {"transition": "ACTIVE_TO_SELECTED_PAUSE" if speed > 0 and self.timer == 0 else "NO_PROVEN_TRANSITION",
                                "before": observed_before, "after": self._observation_clock(0, self.effective_after, self.timer),
                                "pausedFrame": None if self.effective_after else self.frame}
            reply["pauseObservation"] = deepcopy(self.observation)
        return status, reply


def prepare(scene):
    hold = sim_hold.Hold(scene.call)
    with patch.object(sim_hold, "SETTLE_S", 0):
        hold.pause()
    job = SimpleNamespace(order={"city_name": "新港", "steps": []}, bridge=scene, plan={}, skip=set(), sent=0, red=False, clock=scene.frame)
    return hold, job


class NativePauseObservationTests(unittest.TestCase):
    def test_cross_frame_client_gap_uses_actual_pre_pause_speed_and_preserves_timer(self):
        scene = ObservedPauseScene(client_gap=12, effective_after=0.2)
        hold, job = prepare(scene)
        handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
        self.assertEqual(handoff, {"released": True, "paused": False, "speed": 3}, handoff)
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True}), ("/sim/control", {"speed": 3})])
        self.assertEqual(scene.timer, 0)

    def test_original_timed_stop_cannot_be_classified_as_owned_pause(self):
        for timer in (12001, 12100):
            with self.subTest(timer=timer):
                scene = ObservedPauseScene(timer=timer)
                hold, job = prepare(scene)
                handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
                self.assertIn("PAUSE_OWNERSHIP_UNVERIFIED", handoff.get("error", ""), handoff)
                self.assertEqual(scene.posts, [("/sim/control", {"paused": True})])

    def test_known_native_version_never_falls_back_to_client_same_frame(self):
        scene = ObservedPauseScene(client_gap=0, speed_at_post=4)
        scene.observe_pause = False
        hold, job = prepare(scene)
        handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
        self.assertIn("PAUSE_OWNERSHIP_UNVERIFIED", handoff.get("error", ""), handoff)
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True})])

    def test_missing_native_fields_changed_identity_or_new_timer_refuse_restore(self):
        for issue in ("wrong_load", "bool_frame", "missing_forced", "new_timer", "unclear_focus", "lost_scene"):
            with self.subTest(issue=issue):
                scene = ObservedPauseScene()
                hold, job = prepare(scene)
                if issue == "wrong_load":
                    hold.pause_observation["before"]["loadGeneration"] += 1
                elif issue == "bool_frame":
                    hold.pause_observation["after"]["frameIndex"] = True
                elif issue == "missing_forced":
                    del hold.pause_observation["before"]["forcedPause"]
                elif issue == "new_timer":
                    scene.timer = scene.frame + 100
                elif issue == "unclear_focus":
                    scene.force_known = False
                else:
                    scene.session["editsSinceCheckpoint"] += 1
                handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
                self.assertFalse(handoff["released"], handoff)
                self.assertEqual(scene.posts, [("/sim/control", {"paused": True})])

    def test_strict_native_preview_handoff_also_uses_the_original_post_observation(self):
        scene = ObservedPauseScene()
        hold, job = prepare(scene)
        look = pp._Look(scene, hold, 0)
        look.order, look.frame = job.order, job.clock
        look.dry_call(pp.NETWORK, {})
        look.check_handoff()
        result = pp._give_back(hold, None, verified=True)
        self.assertIn("已恢复原速度", result)
        self.assertEqual(scene.posts[-1], ("/sim/control", {"speed": 3}))

    def test_previous_observation_cannot_claim_later_external_pause(self):
        scene = ObservedPauseScene()
        hold, job = prepare(scene)
        self.assertTrue(pe._close_run(hold, job, "PHASE_PARTIAL")["released"])
        scene.speed = 0
        with patch.object(sim_hold, "SETTLE_S", 0):
            hold.pause()
        handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
        self.assertFalse(handoff["released"], handoff)
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True}), ("/sim/control", {"speed": 3})])


class NativeEarlyPreflightTests(ExecutorCase):
    def run_on_scene(self, scene):
        def bridge(role, token, transport):
            scene.token = token
            return scene

        with patch.object(pe, "_Bridge", side_effect=bridge):
            return self.run_order(brief=True)

    def register_baseline(self, scene):
        save = {"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}
        scene.saves.append(save)
        slot = {key: self.order()[key] for key in ("save_id", "synthetic", "wo_id", "revision")}
        slot.update(saved_at=save["lastModified"], session_guid=scene.session["sessionGuid"])
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(exist_ok=True)
        ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: slot}, "pending": None, "history": []}), encoding="utf-8")

    def test_snapshot_stale_does_not_restart_the_timed_pause(self):
        self.start()
        scene = ObservedPauseScene(timer=150001)
        scene.frame = 150000
        self.register_baseline(scene)
        result = self.run_on_scene(scene)
        self.assertEqual((result["code"], result["sent"], result["simulation"]["released"]), ("SNAPSHOT_STALE", 0, False), result)
        self.assertEqual(result["simulation"]["handoff_guard"]["code"], "PAUSE_OWNERSHIP_UNVERIFIED")
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True})])

    def test_baseline_rejections_do_not_restart_without_native_observation(self):
        for code in ("BASELINE_NOT_FOUND", "BASELINE_STALE", "BASELINE_NOT_REGISTERED"):
            with self.subTest(code=code):
                self.setUp()
                self.start()
                scene = ObservedPauseScene(client_gap=0, speed_at_post=4)
                scene.observe_pause = False
                if code != "BASELINE_NOT_FOUND":
                    scene.saves.append({"name": SLOT, "cityName": "新港", "local": True,
                                        "lastModified": now(days=-1 if code == "BASELINE_STALE" else 1)})
                result = self.run_on_scene(scene)
                self.assertEqual((result["code"], result["sent"], result["simulation"]["released"]), (code, 0, False), result)
                self.assertEqual(result["simulation"]["handoff_guard"]["code"], "PAUSE_OWNERSHIP_UNVERIFIED")
                self.assertEqual(scene.posts, [("/sim/control", {"paused": True})])

    def test_baseline_rejection_restores_only_a_proven_owned_pause(self):
        self.start()
        scene = ObservedPauseScene()
        result = self.run_on_scene(scene)
        self.assertEqual((result["code"], result["sent"], result["simulation"]["released"]), ("BASELINE_NOT_FOUND", 0, True), result)
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True}), ("/sim/control", {"speed": 3})])


if __name__ == "__main__":
    unittest.main()
