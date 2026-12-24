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
        self.hold = sim_hold.Hold(self.call)
        sleep = patch.object(sim_hold.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def call(self, method: str, path: str, params: dict) -> tuple:
        """照 plan_executor 的传法把参数变成查询串里的字符串。"""
        query = {key: str(value).lower() if isinstance(value, bool) else str(value) for key, value in params.items()}
        reply = self.city.get(path, query) if method == "GET" else self.city.post(path, query)
        return reply if isinstance(reply, tuple) else (200, reply)

    def test_running_game_is_stopped_and_restored_to_its_speed(self):
        self.city.speed = 3
        sim = self.hold.pause()
        self.assertEqual((sim["paused"], sim["frameIndex"], self.city.speed), (True, 1100, 0))
        self.hold.pause()  # 再停一次不把倍速记成 0
        self.assertEqual(self.hold.restore(), {"paused": False, "speed": 3.0})
        self.assertEqual(self.city.speed, 3.0)

    def test_game_that_was_paused_stays_paused_on_restore(self):
        self.hold.pause()
        self.assertTrue(self.hold.restore()["paused"])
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

    def test_release_runs_until_a_stop_frame_and_reports_a_popup(self):
        self.city.speed = 2
        self.hold.pause()
        self.assertEqual(self.hold.release(1), {"paused": False, "speed": 2.0, "auto_pause_frame": 1100 + HOUR})
        self.city.run_for(2 * HOUR)
        self.assertEqual((self.city.speed, self.city.frame), (0, 1100 + HOUR))
        self.city.forced = "popup"
        held = self.hold.release()
        self.assertEqual((held["paused"], self.city.speed), (True, 0))
        self.assertIn("popup", held["note"])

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
            return 200, {"simulation": {"paused": True, "frameIndex": self.city.frame}}

        for call, code in ((moving, "GAME_NOT_PAUSED"), (lambda *_: (409, {"error": "busy"}), "SIM_CONTROL_FAILED"),
                           (lambda *_: (200, {"cityLoaded": False}), "CITY_NOT_READY")):
            with self.subTest(code=code), self.assertRaises(sim_hold.HoldError) as caught:
                sim_hold.Hold(call).pause()
            self.assertEqual(caught.exception.code, code)


if __name__ == "__main__":
    unittest.main()
