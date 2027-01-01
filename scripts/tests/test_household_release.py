"""分批放离家成年子女：放到数就收回门槛，空房不够就停，任何中断都不留着低门槛。

假桥照游戏规则走：每 2048 帧查一次，每次一组（十六分之一），空房多于门槛时这一组里够条件的全放走，不看空房够不够。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import household_release as hr  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402

PAUSED = 1000000


class City:
    def __init__(self, waiting: int = 61000, free: int = 4700, paused: bool = False) -> None:
        self.groups = [waiting // 16] * 16
        self.free, self.min_free, self.frame, self.target, self.speed = free, PAUSED, 1000, 0, 0.0 if paused else 1.0
        self.qualified = 1.0        # 每组里有工作、付得起房租的比例
        self.writes: list[tuple[str, dict[str, str]]] = []
        self.lowest = PAUSED
        self.fail: dict[str, int] = {}  # 路由 → 还要断线几次
        self.stall = False

    def advance(self, frames: int) -> None:
        for frame in range(self.frame + 1, self.frame + frames + 1):
            if frame % 2048 == 700 and self.free > self.min_free:
                index = frame // 2048 % 16
                self.groups[index] -= int(self.groups[index] * self.qualified)
        self.frame += frames

    def __call__(self, *, method, url, **_):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        if self.fail.get(parts.path) and (method == "POST"):
            self.fail[parts.path] -= 1
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "断线")
        if method == "POST":
            self.writes.append((parts.path, query))
        if parts.path == "/state":
            if self.speed and self.target and not self.stall:
                self.advance(min(500, self.target - self.frame))
                if self.frame >= self.target:
                    self.speed, self.target = 0.0, 0
            body = {"cityName": "c", "session": {"sessionGuid": "g", "loadGeneration": 1, "loadedFrameIndex": 1},
                    "simulation": {"paused": self.speed == 0, "selectedSpeed": self.speed, "frameIndex": self.frame, "forcedPause": None}}
        elif parts.path == "/sim/control":
            self.speed = float(query["speed"]) if "speed" in query else 0.0
            body = {"paused": self.speed == 0}
        elif parts.path == "/sim/run":
            self.speed = 0.0 if query.get("cancel") else float(query["speed"])
            self.target = 0 if query.get("cancel") else self.frame + int(float(query["hours"]) * 262144 / 24)
            body = {"targetFrame": self.target, "forcedPause": None}
        elif parts.path == "/city/households/move-out/set":
            self.min_free = int(query["minFree"])
            self.lowest = min(self.lowest, self.min_free)
            body = {"applied": True}
        elif parts.path == "/city/households/move-out":
            body = {"minFree": self.min_free, "settingsFileValue": self.min_free, "settingsProblem": None, "gameDefault": 10,
                    "freeHomes": {"total": self.free}, "minFreeAskingRent": 50, "waitingToMoveOut": sum(self.groups)}
        else:
            body = {"sections": {"population": {"ok": True, "data": {
                "population": 450000, "homeless": 600, "movedAway": 70, "movedAwayByReason": {"NoSuitableProperty": 60}}}}}
        return {"status": 200, "body": json.dumps(body)}


class HouseholdReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for target, name, value in ((hr, "POLL_S", 0), (hr, "STALL_S", 0.05), (hr.sim_hold, "SETTLE_S", 0)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        lock = WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=False, revision=2,
                             lock_path=self.home / "lock")
        self.token = lock.__enter__().token
        self.addCleanup(lock.__exit__, None, None, None)

    def releaser(self, city: City) -> hr.Releaser:
        return hr.Releaser(self.token, lock_path=self.home / "lock", ledger=self.home / "ledger.json", transport=city)

    def stopped(self, city: City, count: int = 1000) -> hr.Stop:
        with self.assertRaises(hr.Stop) as caught:
            self.releaser(city).release(count)
        return caught.exception

    def test_releases_whole_groups_until_the_target_then_closes_the_gate(self):
        city = City(free=30000)
        receipt = self.releaser(city).release(9000)
        self.assertEqual((receipt["code"], receipt["released"], len(receipt["batches"])), ("RELEASED", 3 * 3812, 3))
        self.assertEqual(sum(city.groups), 13 * 3812)
        self.assertEqual(city.min_free, PAUSED)
        self.assertGreaterEqual(city.lowest, 3812)  # 空房少于一组人数时，游戏自己就不会放
        self.assertGreater(city.speed, 0)           # 原来在跑，做完交还
        before = sum(city.groups)
        city.advance(40000)
        self.assertEqual(sum(city.groups), before)
        self.assertEqual(self.releaser(city).status()["released_total"], 3 * 3812)

    def test_just_released_people_count_against_the_free_homes(self):
        city = City(free=4700)
        receipt = self.releaser(city).release(20000)
        self.assertEqual((receipt["code"], receipt["released"]), ("HOMES_SHORT", 3812))
        self.assertEqual(self.stopped(city).code, "HOMES_SHORT")  # 马上再跑一次也不放
        city.advance(hr.SETTLE_FRAMES)
        self.assertEqual(self.releaser(city).release(1)["released"], 3812)

    def test_nothing_is_written_when_no_batch_can_start(self):
        for city, code in ((City(free=3000), "HOMES_SHORT"), (City(waiting=0), "NOBODY_WAITING"), (City(paused=True), "GAME_PAUSED")):
            with self.subTest(code):
                self.assertEqual(self.stopped(city).code, code)
                self.assertEqual(city.writes, [])

    def test_a_check_that_releases_nobody_ends_the_run(self):
        city = City()
        city.qualified = 0.0
        receipt = self.releaser(city).release(1000)
        self.assertEqual((receipt["ok"], receipt["code"], len(receipt["batches"]), city.min_free), (False, "NONE_QUALIFIED", 1, PAUSED))

    def test_any_interruption_puts_the_gate_back(self):
        for name in ("run", "stall"):
            with self.subTest(name):
                city = City()
                if name == "run":
                    city.fail["/sim/run"] = 1
                else:
                    city.stall = True
                error = self.stopped(city)
                self.assertEqual((error.code, error.exit_code, city.min_free, city.speed), ("BATCH_INTERRUPTED", 3, PAUSED, 0.0))
        city = City()
        with patch.object(hr.Releaser, "_one_check", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.releaser(city).release(1000)
        self.assertEqual(city.min_free, PAUSED)

    def test_a_gate_that_cannot_be_closed_is_reported_with_the_game_stopped(self):
        city = City()
        real = city.__call__

        def flaky(**request):
            if request["url"].endswith(f"minFree={PAUSED}"):
                raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "断线")
            return real(**request)
        releaser = self.releaser(city)
        releaser.transport = flaky
        with self.assertRaises(hr.Stop) as caught:
            releaser.release(1000)
        self.assertEqual((caught.exception.code, caught.exception.exit_code, city.speed), ("MOVE_OUT_GATE_OPEN", 3, 0.0))
        releaser.transport = city
        releaser.close()
        self.assertEqual(city.min_free, PAUSED)

    def test_a_gate_left_low_is_closed_before_anything_else(self):
        city = City(paused=True)
        city.min_free = 4000
        self.assertEqual(self.stopped(city).code, "GAME_PAUSED")
        self.assertEqual(city.min_free, PAUSED)


if __name__ == "__main__":
    unittest.main()
