"""清单放地的立即停手与发出面积上限，走同一套合成桥。"""
import contextlib
import io
import json
from unittest.mock import patch

from test_zone_release import FPH, ZoneCase, bc, xz, zr


class ImmediateStopTests(ZoneCase):
    def taken(self, revision):
        snapshot = super().taken(revision)
        for name in ("traffic", "vehicles", "notifications"):
            snapshot[name] = self.city.get(f"/city/{name}", {})
        return snapshot

    def setUp(self):
        super().setUp()
        self.build_city(frames=8)
        self.list_path = self.zone_list(self.frames_of(8))
        self.city.speed, self.city.stride = 1, 100
        self.city.deadlock_items = [{"vehiclesQueued": 7, "locations": [{"kind": "road", "prefab": "Small Road",
                                                                         "position": xz(-3046, -1510)}]}]
        self.first = []

    def live_deadlock(self, when):
        read = self.city.get

        def reading(path, params):
            answer = read(path, params)
            if path == "/city/vehicles" and when():
                if not self.first:
                    self.first.append((self.city.frame, len(self.city.posts)))
                if self.city.frame < self.first[0][0] + FPH / 12:
                    answer["deadlocks"] = {"count": 1, "items": self.city.deadlock_items}
            return answer

        return patch.object(self.city, "get", reading)

    def assert_stopped(self, done, sent, reading="死锁 1"):
        self.assertEqual((done["code"], done["sends"]), ("STOP_LINE", sent), done)
        self.assertEqual(done["work_order_lock"], {"state": "released"})
        self.assertFalse(self.lock_path.exists())
        self.assertTrue(done["simulation"]["paused"], done["simulation"])
        self.assertTrue(self.city.get("/state", {})["simulation"]["paused"])
        frame, posts = self.first[0]
        self.assertEqual(done["reason"]["last"]["frame"], frame)
        self.assertTrue(done["reason"]["last"]["game_time"])
        self.assertIn(reading, " ".join(done["reason"]["reasons"]))
        self.assertFalse([p for p, q in self.city.posts[posts:]
                          if p.startswith("/build/") or p == "/sim/run" and "hours" in q])
        self.assertEqual(len(self.zoned()), sent)
        original = {s["op_id"]: s["state"] for s in self.order(1)["steps"]}
        self.assertEqual([original[op] for op in self.frames_of(8)], ["ok"] * sent + ["pending"] * (8 - sent))
        self.assertEqual(sum(s == "已划" for s in self.states().values()), sent)

    def test_cli_reads_first_deadlock_and_pauses_a_running_city(self):
        command = zr.command
        progress = io.StringIO()
        invocation = ["run", "--plan", str(self.plan_path), "--approval", str(self.plan_path.with_suffix(".approval.json")),
                      "--zones", str(self.list_path), "--stop-on-deadlock"]
        with self.live_deadlock(lambda: True), patch.object(zr, "command", lambda args: command(args, transport=self.city)), \
                contextlib.redirect_stdout(progress), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(bc.main(invocation), 2)
        state = json.loads(self.job().home.joinpath("state.json").read_text(encoding="utf-8"))
        done = {**state["stop"], "sends": state["dispatches"].get("A000", {}).get("sends", 0)}
        self.assert_stopped(done, 0)
        self.assertIn("Small Road (-3046, -1510)", progress.getvalue())
        self.assertIn("本次未发 8 框", progress.getvalue())
        self.assertIn("工单锁 已释放", progress.getvalue())
        self.assertIn("--stop-on-deadlock", state["again"])
        self.assertNotIn("10 游戏分钟重读过", progress.getvalue())

    def test_cli_disallows_switch_without_zone_run(self):
        for args in (["run", "--plan", "p", "--approval", "a", "--phases", "1"],
                     ["check", "--plan", "p", "--approval", "a", "--zones", "z"],
                     ["status", "--plan", "p", "--approval", "a", "--zones", "z"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                bc.main([*args, "--stop-on-deadlock"])
            self.assertEqual(caught.exception.code, 2)

    def test_stops_on_fresh_snapshot_before_async_audit_or_advance(self):
        capture = bc.capture_snapshot.capture

        def snapshot(**kwargs):
            data, receipt = capture(**kwargs)
            self.first.append((self.city.frame, len(self.city.posts)))
            data["vehicles"]["deadlocks"] = {"count": 1, "items": self.city.deadlock_items}
            return data, receipt

        with patch.object(bc.capture_snapshot, "capture", snapshot):
            done = self.release(stop_on_deadlock=True)
        self.assert_stopped(done, 0)
        self.assertEqual(done["reason"]["source"], "本轮刚采的快照")
        self.assertEqual(self.audits, [])

    def test_first_wait_observation_never_rechecks_or_sends(self):
        start = self.city.frame
        with self.live_deadlock(lambda: self.city.frame >= start + int(FPH)):
            done = self.release(stop_on_deadlock=True)
        self.assert_stopped(done, 0)
        self.assertEqual(len([p for p, q in self.city.posts if p == "/sim/run" and "hours" in q]), 1)

    def test_mid_batch_accounts_for_sent_frames_without_resending(self):
        with self.live_deadlock(lambda: len(self.zoned()) >= 3), patch.object(zr, "CHECK_FRAMES", 3):
            done = self.release(stop_on_deadlock=True)
        self.assert_stopped(done, 3)
        self.assertIn("逐框发送", done["reason"]["source"])

    def test_post_release_observation_stops_before_next_segment(self):
        placed = []

        def note_placement():
            if len(self.zoned()) == 8:
                placed.append(self.city.frame)

        self.city.after_zone = note_placement
        with self.live_deadlock(lambda: placed and self.city.frame > placed[0]):
            done = self.release(stop_on_deadlock=True)
        self.assert_stopped(done, 8)
        self.assertIn("停手线", done["reason"]["source"])

    def test_early_water_outage_still_stops_without_advancing(self):
        read = self.city.get

        def outage(path, params):
            reply = read(path, params)
            if path == "/city/facts" and params.get("sections") == "water,electricity":
                if not self.first:
                    self.first.append((self.city.frame, len(self.city.posts)))
                reply["sections"]["water"]["data"]["buildingsWithoutWater"] = 1
            return reply

        with patch.object(self.city, "get", outage):
            done = self.release(stop_on_deadlock=True)
        self.assert_stopped(done, 0, "缺水建筑 1")


class AreaLimitTests(ZoneCase):
    def test_max_ha_counts_unrounded_areas_across_small_rounds(self):
        frames = [{"id": op, "phase": 1, "zone": "Commercial Low", "density": "low", "rect": [24 * i, 0, 24 * i + 20, 20]}
                  for i, op in enumerate(self.frames_of(4))]
        self.build_city(zones=frames)
        self.zone_list(*([op] for op in self.frames_of(4)))
        done = self.release(max_ha=0.10)
        self.assertEqual((done["code"], done["sends"]), ("MAX_HA_REACHED", 2), done)
        self.assertEqual(len(self.zoned()), 2)
        self.assertAlmostEqual(float(self.last.sent_ha), 0.08)
        self.assertEqual([row["frames"] for row in self.last.state["rounds"]], [1, 1])

    def test_max_ha_allows_exact_fit_across_rounds(self):
        frames = [{"id": op, "phase": 1, "zone": "Commercial Low", "density": "low", "rect": [8 * i, 16, 8 * (i + 1), 24]}
                  for i, op in enumerate(self.frames_of(4))]
        self.build_city(zones=frames)
        self.zone_list(*([op] for op in self.frames_of(4)))
        done = self.release(max_ha=0.0192)
        self.assertEqual((done["code"], done["sends"]), ("MAX_HA_REACHED", 3), done)
        self.assertEqual(len(self.zoned()), 3)
        self.assertAlmostEqual(float(self.last.sent_ha), 0.0192)
        self.assertIn("这次放了 0.0192 ha", done["reason"])
        self.assertIn("已划 0.0064 ha", self.job().status()[0])

    def test_zero_and_small_area_limit_kept_in_resume_command(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(2))
        done = self.release(max_ha=0)
        self.assertEqual((done["code"], done["sends"]), ("MAX_HA_REACHED", 0), done)
        self.assertIn("--max-ha 0", self.last.state["again"])
        self.assertIn("--max-ha 0.019234567", self.job(max_ha=0.019234567).again)
