"""分批放离家成年子女：放到数就收回门槛，空房不够就停，任何中断都不留着低门槛。

假桥照游戏规则走：每 2048 帧查一次，每次轮到固定的一组（共 16 组），空房多于门槛时这一组里够条件的全放走，不看空房够不够。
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
        self.generation = 1
        self.lose_reads = 0         # 门槛收回以后，读门槛断线几次
        self.attrition = 0          # 每次检查另外自然减少几人

    def advance(self, frames: int) -> None:
        for frame in range(self.frame + 1, self.frame + frames + 1):
            if frame % 2048 == 700:
                index = frame // 2048 % 16
                self.groups[index] -= min(self.groups[index], self.attrition)
                if self.free > self.min_free:
                    self.groups[index] -= int(self.groups[index] * self.qualified)
        self.frame += frames

    def __call__(self, *, method, url, **_):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        if self.fail.get(parts.path) and (method == "POST"):
            self.fail[parts.path] -= 1
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "断线")
        if self.lose_reads and parts.path == hr.READ_PATH and self.writes[-1:] == [(hr.SET_PATH, {"minFree": str(PAUSED)})]:
            self.lose_reads -= 1
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "断线")
        if method == "POST":
            self.writes.append((parts.path, query))
        if parts.path == "/state":
            if self.speed and self.target and not self.stall:
                self.advance(min(500, self.target - self.frame))
                if self.frame >= self.target:
                    self.speed, self.target = 0.0, 0
            body = {"cityName": "c", "session": {"sessionGuid": "g", "loadGeneration": self.generation, "loadedFrameIndex": 1},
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
        for target, name, value in ((hr, "POLL_S", 0), (hr, "STALL_S", 0.05), (hr, "CLOSE_S", 0.05), (hr.sim_hold, "SETTLE_S", 0)):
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

    def test_the_gate_still_covers_a_full_group_after_others_were_emptied(self):
        """放过的组空了，没放过的还是整组 3812 人：空房 2600 时不能再放。"""
        city = City(free=60000)
        self.assertEqual(len(self.releaser(city).release(6 * 3812)["batches"]), 6)
        city.advance(hr.SETTLE_FRAMES)
        city.free = 2600
        self.assertEqual(self.stopped(city).code, "HOMES_SHORT")
        city.free = 4700
        self.assertEqual(self.releaser(city).release(1)["released"], 3812)

    def test_empty_groups_are_passed_over_and_a_full_round_without_releases_ends_the_run(self):
        city = City(free=60000)
        city.groups[1] = city.groups[2] = 0  # 接下来轮到的两组已经放空
        receipt = self.releaser(city).release(1)
        self.assertEqual((receipt["code"], receipt["released"], len(receipt["batches"])), ("RELEASED", 3812, 3))
        city = City(free=60000)
        city.qualified, city.attrition = 0.0, 3
        receipt = self.releaser(city).release(1000)
        self.assertEqual((receipt["code"], len(receipt["batches"]), city.min_free), ("NONE_QUALIFIED", 16, PAUSED))

    def test_empty_rounds_do_not_lower_the_gate_for_the_remaining_full_groups(self):
        city = City(free=60000)
        self.releaser(city).release(10 * 3812)
        city.advance(6 * 2048 + hr.SETTLE_FRAMES * 2)
        receipt = self.releaser(city).release(1)
        self.assertGreater(len(receipt["batches"]), 5)
        self.assertTrue(all(row["min_free"] >= 3812 for row in receipt["batches"]), receipt["batches"])
        city.advance(hr.SETTLE_FRAMES)
        city.free = 3000
        self.assertEqual(self.stopped(city).code, "HOMES_SHORT")

    def test_loading_another_city_midway_does_not_record_its_numbers(self):
        city = City()

        def load(_releaser, _hold):
            city.generation, city.groups, city.speed = 2, [30] * 16, 0.0
            raise hr.Stop("CITY_CHANGED", "换了城市")
        with patch.object(hr.Releaser, "_one_check", load):
            error = self.stopped(city)
        self.assertEqual((error.code, error.reason["released"], error.reason["batches_not_counted"], city.min_free),
                         ("BATCH_INTERRUPTED", 0, 1, PAUSED))

    def test_people_released_without_a_count_still_hold_their_homes(self):
        """放出后读数断线，或命令被杀：账本里已有这一批，马上再跑不会重复放。"""
        city = City()
        city.lose_reads = 1000
        error = self.stopped(city)
        self.assertEqual((error.exit_code, error.reason["batches_not_counted"]), (3, 1))
        self.assertEqual(sum(city.groups), 15 * 3812)
        city.lose_reads, city.speed = 0, 1.0
        self.releaser(city).close()
        self.assertEqual(self.stopped(city).code, "HOMES_SHORT")
        self.assertEqual(sum(city.groups), 15 * 3812)

    def test_a_short_read_outage_does_not_interrupt_the_batch(self):
        city = City()
        city.lose_reads = 3
        self.assertEqual(self.releaser(city).release(1)["released"], 3812)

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

    def test_closing_keeps_trying_while_the_bridge_refuses(self):
        city = City()
        city.min_free, city.fail[hr.SET_PATH] = 4000, 20
        with patch.object(hr, "CLOSE_S", 30):
            self.releaser(city).close()
        self.assertEqual(city.min_free, PAUSED)

    def test_a_gate_left_low_is_closed_before_anything_else(self):
        city = City(paused=True)
        city.min_free = 4000
        self.assertEqual(self.stopped(city).code, "GAME_PAUSED")
        self.assertEqual(city.min_free, PAUSED)


if __name__ == "__main__":
    unittest.main()
