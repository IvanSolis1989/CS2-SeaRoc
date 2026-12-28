"""sim_hold 的短暂停：停得稳、放开有停止帧、恢复原样，失败要报出来。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import sim_hold  # noqa: E402
from test_plan_executor import FakeCity  # noqa: E402

HOUR = int(262144 / 24)


class HoldTests(unittest.TestCase):
    def setUp(self) -> None:
        self.city = FakeCity()
        self.city.stride = 100
        self.calls = []
        self.hold = sim_hold.Hold(self.call)
        sleep_patch = patch.object(sim_hold.time, "sleep")
        self.sleep = sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def call(self, method: str, path: str, params: dict) -> tuple:
        """照 plan_executor 的传法把参数变成查询串里的字符串。"""
        self.calls.append((method, path))
        query = {key: str(value).lower() if isinstance(value, bool) else str(value) for key, value in params.items()}
        reply = self.city.get(path, query) if method == "GET" else self.city.post(path, query)
        return reply if isinstance(reply, tuple) else (200, reply)

    def test_running_game_is_stopped_and_restored_to_its_speed(self):
        self.city.speed = 3
        sim = self.hold.pause()
        self.assertEqual((sim["paused"], sim["frameIndex"], self.city.speed), (True, 1100, 0))
        self.assertEqual(self.calls, [("GET", "/state"), ("POST", "/sim/control"), ("GET", "/state")])
        self.sleep.assert_not_called()
        self.hold.pause()  # 再停一次不把倍速记成 0
        self.assertEqual(self.calls[3:], [("GET", "/state")])
        self.assertEqual(self.hold.restore(), {"paused": False, "speed": 3.0})
        self.assertEqual(self.city.speed, 3.0)

    def test_game_that_was_paused_stays_paused_on_restore(self):
        self.hold.pause()
        self.assertEqual(self.calls, [("GET", "/state")])
        self.sleep.assert_not_called()
        self.assertTrue(self.hold.restore()["paused"])
        self.assertEqual(self.city.posts, [])

    def test_player_pause_and_popup_do_not_authorize_automatic_release(self):
        for forced in (None, "popup"):
            with self.subTest(forced=forced):
                self.city.forced = forced
                hold = sim_hold.Hold(self.call)
                hold.pause()
                with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED"):
                    hold.release()
                self.assertEqual(self.city.posts, [])

    def test_restore_reports_what_the_game_is_doing_now(self):
        for forced, word in (("unfocused", "unfocused"), (None, "中途被人放开")):
            with self.subTest(forced=forced):
                self.city.speed, self.city.forced = 0, forced
                hold = sim_hold.Hold(self.call)
                hold.pause()
                self.city.forced, self.city.speed = None, 2  # 弹窗关掉或市长点了继续
                back = hold.restore()
                self.assertIs(back["paused"], False)
                self.assertIn(word, back["note"])

    def test_release_runs_until_a_stop_frame_and_leaves_a_later_popup_paused(self):
        self.city.speed = 2
        self.hold.pause()
        self.assertEqual(self.hold.release(1), {"paused": False, "speed": 2.0, "auto_pause_frame": 1100 + HOUR})
        self.city.run_for(2 * HOUR)
        self.assertEqual((self.city.speed, self.city.frame), (0, 1100 + HOUR))
        self.city.forced = "popup"
        self.hold.pause()
        with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED"):
            self.hold.release()
        self.assertIn("popup", self.hold.restore()["note"])
        self.assertEqual(self.city.speed, 0)
        self.assertEqual(len([path for path, _ in self.city.posts if path == "/sim/run"]), 1)

    def test_handback_observes_popup_opened_after_successful_pause(self):
        for method in ("restore", "release"):
            with self.subTest(method=method):
                self.city.posts.clear()
                self.calls.clear()
                self.city.speed, self.city.forced = 3, None
                hold = sim_hold.Hold(self.call)
                self.assertIsNone(hold.pause()["forcedPause"])
                self.city.forced = "popup"  # 首次两次 GET 都无弹窗，交还前的第三次才看到
                if method == "restore":
                    result = hold.restore()
                    self.assertIs(result["paused"], True)
                    self.assertIn("popup", result["note"])
                else:
                    with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED: .*popup"):
                        hold.release()
                self.assertEqual(self.calls, [("GET", "/state"), ("POST", "/sim/control"),
                                              ("GET", "/state"), ("GET", "/state")])
                self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})])

    def test_same_city_new_load_does_not_inherit_automatic_resume(self):
        for method in ("restore", "release"):
            with self.subTest(method=method):
                self.city.posts.clear()
                self.city.speed = 4
                self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 1000}
                hold = sim_hold.Hold(self.call)
                hold.pause()
                self.city.session["loadGeneration"] = 2  # 同城甚至同一保存帧也可能被玩家重新载入
                if method == "restore":
                    self.assertEqual(hold.restore(), {"paused": True, "note": "已换载入场景，保持当前暂停"})
                else:
                    with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED: 已换载入场景"):
                        hold.release()
                self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})])

    def test_same_load_player_advancing_and_pausing_revokes_automatic_resume(self):
        for method, read_pause_again in (("restore", False), ("release", False), ("restore", True)):
            with self.subTest(method=method, read_pause_again=read_pause_again):
                self.city.posts.clear()
                self.city.speed, self.city.stride, self.city.frame = 4, 1, 100
                self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 100}
                hold = sim_hold.Hold(self.call)
                self.assertEqual(hold.pause()["frameIndex"], 101)
                self.city.frame = 200  # 同载入里由玩家推进，再由玩家停住
                if read_pause_again:
                    self.assertEqual(hold.pause()["frameIndex"], 200)
                if method == "restore":
                    self.assertIs(hold.restore()["paused"], True)
                else:
                    with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED: 当前帧"):
                        hold.release()
                self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})])

    def test_authorized_observation_stop_keeps_handoff_in_same_load(self):
        self.city.speed = 4
        self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 1000}
        self.hold.pause()
        _, run = self.call("POST", "/sim/run", {"hours": 1, "speed": 4})
        self.city.run_for(2 * HOUR)
        _, stopped = self.call("GET", "/state", {})
        self.assertEqual(stopped["simulation"]["frameIndex"], run["targetFrame"])
        self.hold.record_authorized_stop(stopped)
        self.assertEqual(self.hold.restore(), {"paused": False, "speed": 4.0})

    def test_recording_authorized_stop_cannot_create_or_transfer_ownership(self):
        for originally_running in (False, True):
            with self.subTest(originally_running=originally_running):
                self.city.posts.clear()
                self.city.speed = 4 if originally_running else 0
                self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 1000}
                hold = sim_hold.Hold(self.call)
                hold.pause()
                if originally_running:
                    self.city.session["loadGeneration"] = 2
                _, stopped = self.call("GET", "/state", {})
                hold.record_authorized_stop(stopped)
                self.assertIs(hold.restore()["paused"], True)
                self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})] if originally_running else [])

    def test_already_paused_after_release_does_not_regain_ownership(self):
        self.city.speed = 4
        self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 1000}
        self.hold.pause()
        self.hold.release()
        self.city.speed = 0  # 玩家在已归还的模拟里自己暂停
        self.hold.pause()
        with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED"):
            self.hold.release()
        self.assertIs(self.hold.restore()["paused"], True)
        self.assertEqual([path for path, _ in self.city.posts], ["/sim/control", "/sim/run"])

    def test_actually_pausing_again_after_release_can_restore_same_load(self):
        self.city.speed = 4
        self.city.session = {"sessionGuid": "same-city", "loadGeneration": 1, "loadedFrameIndex": 1000}
        self.hold.pause()
        self.hold.release()
        self.hold.pause()  # 工具这次又实际下达了暂停
        self.assertEqual(self.hold.restore(), {"paused": False, "speed": 4.0})
        self.assertEqual([path for path, _ in self.city.posts], ["/sim/control", "/sim/run", "/sim/control", "/sim/control"])

    def test_paused_time_adds_up_without_the_time_let_go(self):
        self.city.speed, now = 2, [0.0]
        with patch.object(sim_hold.time, "monotonic", lambda: now[0]):
            self.hold.pause()
            now[0] = 20
            self.hold.release(1)
            now[0] = 35  # 放开的 15 秒不算
            self.hold.pause()
            now[0] = 42
            self.assertEqual(self.hold.seconds(), 27)

    def test_failures_are_reported_by_code(self):
        def moving(method, path, params):  # 发了暂停，帧号还在走
            self.city.frame += 1
            return 200, {"simulation": {"paused": False, "frameIndex": self.city.frame}}

        for call, code in ((moving, "GAME_NOT_PAUSED"), (lambda *_: (409, {"error": "busy"}), "SIM_CONTROL_FAILED"),
                           (lambda *_: (200, {"cityLoaded": False}), "CITY_NOT_READY")):
            with self.subTest(code=code), self.assertRaises(sim_hold.HoldError) as caught:
                sim_hold.Hold(call).pause()
            self.assertEqual(caught.exception.code, code)

    def test_unconfirmed_native_stop_does_not_grant_release(self):
        self.city.speed = 2

        def moving(method, path, params):
            if method == "POST":
                self.calls.append((method, path))
                return 200, {"paused": True, "selectedSpeed": 0}
            return self.call(method, path, params)

        hold = sim_hold.Hold(moving)
        with self.assertRaisesRegex(sim_hold.HoldError, "GAME_NOT_PAUSED"):
            hold.pause()
        with self.assertRaisesRegex(sim_hold.HoldError, "SIM_PAUSE_NOT_OWNED"):
            hold.release()
        self.assertEqual([call for call in self.calls if call[0] == "POST"], [("POST", "/sim/control")])

    def test_only_waits_while_native_pause_is_unconfirmed(self):
        self.city.speed = 3
        original_frame = self.city.frame

        def delayed(method, path, params):
            if method == "GET" and len(self.calls) == 2:
                self.calls.append((method, path))
                return 200, {"simulation": {"paused": False, "frameIndex": original_frame + 100}}
            return self.call(method, path, params)

        frame = sim_hold.Hold(delayed).pause()["frameIndex"]
        self.assertEqual(frame, original_frame + 100)
        self.assertEqual(self.calls, [("GET", "/state"), ("POST", "/sim/control"), ("GET", "/state"), ("GET", "/state")])
        self.sleep.assert_called_once_with(sim_hold.SETTLE_S)

    def test_reused_state_validation_runs_before_any_pause_write(self):
        def wrong_city():
            raise sim_hold.HoldError("CITY_MISMATCH", "工单与实际城市不符")

        hold = sim_hold.Hold(self.call, read_state=wrong_city)
        with self.assertRaisesRegex(sim_hold.HoldError, "CITY_MISMATCH"):
            hold.pause()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
