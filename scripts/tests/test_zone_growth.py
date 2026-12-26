"""按清单放地的人口门槛，使用现有假桥走正常入口。"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import test_zone_release as fixture

CITY_BASE = fixture.pe.CITY_GROWTH_BASE


class ZoneGrowthTests(fixture.ZoneCase):
    def capped_city(self, *, frames: int, cap: int = 100) -> None:
        self.build_city(frames=frames)
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["phases"][0]["population_add_max"] = cap
        self.write_plan(plan)
        self.approve(zoning_release=fixture.PACE)
        self.next_orders()
        self.confirm_traffic()

    def confirm_traffic(self) -> None:
        snapshot = self.taken(1)
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self.verdict(fixture.check_table.TRAFFIC, snapshot_id=fixture.check_table.snapshot_id(snapshot))

    def test_cross_phase_stop_line_uses_city_growth_including_move_ins(self):
        self.capped_city(frames=12)
        self.zone_list(["Z3", *self.frames_of(12)])
        self.city.speed, self.city.stride = 1, 20_000
        initial = self.city.population

        with (patch.object(fixture.pe, "_own_people", return_value=(1, "片区估算")),
              self.breathing(lambda: setattr(self.city, "moving_in", 80))):
            result = self.release()

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertEqual([len(self.zoned())], self.sent_then)
        self.assertEqual(self.order(1)[CITY_BASE]["population"], initial)

    def test_check_and_run_keep_city_growth_when_resuming_and_recompiling(self):
        self.capped_city(frames=3)
        self.zone_list(["A001", "Z3"], ["A002"])
        self.assertEqual(self.release(batch="b1")["code"], "LIST_DONE")
        initial = self.order(1)[CITY_BASE]["population"]
        already_zoned = self.zoned()
        self.city.frame += round(13 * fixture.FPH)
        self.city.moving_in = 79  # 未到 80 人停手线，但余量放不下约 2.5 人的下一框。
        self.confirm_traffic()

        with patch.object(fixture.pe, "_own_people", return_value=(1, "片区估算")):
            check = self.job(batch="b2").check()
            self.assertEqual([i["ops"] for i in check["problems"] if i["code"] == "POPULATION_CAP"], [["A002"]])
            result = self.release(batch="b2")

        self.assertEqual(result["code"], "NOTHING_TO_SEND", result)
        self.assertIn("POPULATION_CAP 1 框", result["reason"])
        order = self.order(1)
        self.assertEqual((order["revision"], order[CITY_BASE]["population"]), (2, initial))
        self.assertEqual(self.zoned(), already_zoned)

    def test_estimated_capacity_of_built_homes_does_not_reduce_release_quota(self):
        self.capped_city(frames=24, cap=40)
        self.zone_list(self.frames_of(9), self.frames_of(15, 9))
        self.assertEqual(self.release(batch="b1")["code"], "LIST_DONE")
        states = self.states()
        self.city.cells = [[x, z, zone, int(zone >= 0)] for x, z, zone, _ in self.city.cells]
        self.confirm_traffic()

        with patch.object(fixture.pe, "_own_people", return_value=(25, "住宅满住估算")):
            check = self.job(batch="b2").check()
            result = self.release(batch="b2")

        withheld = {op for item in check["problems"] if item["code"] == "POPULATION_CAP" for op in item["ops"]}
        self.assertEqual(len(withheld), 4, check)
        self.assertEqual(result["code"], "LIST_PARTIAL", result)
        states.update(self.states())
        self.assertEqual(sum(state == "已划" and int(op[1:]) % 3 > 0 for op, state in states.items()), 12)

    def test_resume_at_stop_line_with_only_one_phase_left(self):
        self.capped_city(frames=3)
        self.zone_list(["A001", "Z3"], ["A002"])
        self.assertEqual(self.release(batch="b1")["code"], "LIST_DONE")
        initial = self.order(1)[CITY_BASE]["population"]
        already_zoned = self.zoned()
        self.city.frame += round(13 * fixture.FPH)
        self.city.moving_in = 80
        self.confirm_traffic()

        with patch.object(fixture.pe, "_own_people", return_value=(1, "片区估算")):
            result = self.release(batch="b2")

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertEqual(self.order(1)[CITY_BASE]["population"], initial)
        self.assertEqual(self.zoned(), already_zoned)

    def test_recompile_keeps_lower_city_baseline_seen_in_background(self):
        self.capped_city(frames=3)
        self.zone_list(["A001", "Z3"], ["A002"])
        self.assertEqual(self.release(batch="b1")["code"], "LIST_DONE")
        initial = self.order(1)[CITY_BASE]["population"]
        self.city.frame += round(13 * fixture.FPH)
        self.confirm_traffic()
        advance = fixture.zr.ZoneRelease.advance

        def dip(job, hours, what):
            if job.revision == 2 and "同时体检" in what:
                self.city.population = initial - 10
                try:
                    return advance(job, hours, what)
                finally:
                    self.city.population = initial
            return advance(job, hours, what)

        with patch.object(fixture.zr.ZoneRelease, "advance", dip):
            result = self.release(batch="b2")

        self.assertEqual(result["code"], "LIST_DONE", result)
        order = self.order(1)
        self.assertEqual((order["revision"], order[CITY_BASE]["population"]), (2, initial - 10))

    def ordinary_started_order(self) -> dict:
        fixture.pe.compile_order(self.plan_path, None, 1, self.taken(1))
        order = self.order(1)
        first = next(s for s in order["steps"] if s["op_id"] == "A001")
        self.city.post(first["route"], first["params"])
        first["state"] = "ok"
        order["growth_base"] = {"population": self.city.population}
        return order

    def settle_ordinary(self, order: dict, *, counting: bool = True) -> None:
        bridge = SimpleNamespace(read=lambda path, **query: self.city.get(path, query))
        with patch.object(fixture.pe, "_own_people", return_value=(2, "本期住宅估算")):
            fixture.pe.settle_growth(bridge, order, counting=counting)
        fixture.pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)

    def test_ordinary_run_first_zone_records_growth_before_stopping_at_max_ops(self):
        self.capped_city(frames=3)
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        for key in ("grids", "facilities", "transit", "districts", "policies", "interchanges"):
            if key in plan:
                plan[key] = []
        plan["zones"] = [z for z in plan["zones"] if z["id"] in ("A001", "A002")]
        self.write_plan(plan)
        self.approve(zoning_release=fixture.PACE)
        self.zone_list(["A002"])
        self.city.session = {"loadGeneration": 1, "sessionGuid": "guid-A"}
        fixture.pe.compile_order(self.plan_path, None, 1, self.taken(1))
        self.job().baseline("test-synthetic-token", self.order())
        with patch.object(fixture.pe, "_own_people", return_value=(0, "本期尚未长出住宅")):
            ordinary = self.run_order(max_ops=1)
        self.assertEqual(ordinary["code"], "LIMIT_REACHED", ordinary)
        self.assertEqual(self.zoned(), [(40, 0)])
        recorded = self.order(1)

        self.city.moving_in = 80
        self.confirm_traffic()
        check = self.job().check()
        result = self.release()

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertEqual(self.zoned(), [(40, 0)])
        self.assertEqual(recorded[CITY_BASE], {"population": 20000})
        self.assertNotIn("growth_base", recorded)  # 普通判停口径原样
        self.assertFalse(check["ok"], check)
        self.assertEqual(check["batches"][0]["can_send"], 0, check)

    def test_ordinary_before_list_preserves_the_real_anchor_before_rebasing(self):
        self.capped_city(frames=3)
        order = self.ordinary_started_order()
        self.zone_list(["A002"])
        self.city.moving_in = 80
        self.settle_ordinary(order)
        self.assertEqual(order["growth_base"]["population"], self.city.population + 78)
        result = self.release()

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertEqual(order[CITY_BASE]["population"], self.city.population)
        self.assertEqual(len(self.zoned()), 1)

    def test_list_then_continuous_settling_then_list_uses_the_same_anchor(self):
        self.capped_city(frames=3)
        self.zone_list(["A001"], ["A002"])
        self.assertEqual(self.release(batch="b1")["code"], "LIST_DONE")
        order = self.order(1)
        self.city.frame += round(13 * fixture.FPH)
        self.city.moving_in = 80
        self.settle_ordinary(order, counting=False)
        self.assertNotIn("growth_base", order)
        result = self.release(batch="b2")

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertEqual(order[CITY_BASE]["population"], self.city.population)
        self.assertEqual(len(self.zoned()), 1)

    def test_legacy_estimated_quota_without_a_real_anchor_holds_only_its_phase(self):
        self.capped_city(frames=3)
        order = self.ordinary_started_order()
        self.zone_list(["A002", "Z3"])
        order["growth_base"] = {"population": self.city.population + 78}
        order["growth_own"] = {"people": 2, "estimated": True, "basis": "旧连续施工的估算"}
        fixture.pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)
        check = self.job().check()
        result = self.release()

        self.assertEqual([i["ops"] for i in check["problems"] if i["code"] == "POPULATION_BASE_UNVERIFIED"], [["A002"]])
        self.assertEqual(result["code"], "LIST_PARTIAL", result)
        self.assertEqual(self.states(), {"A002": "挡住", "Z3": "已划"})
        self.assertIn("POPULATION_BASE_UNVERIFIED 1 框", result["reason"])
        self.assertNotIn(CITY_BASE, self.order(1))

    def test_started_phase_with_empty_city_anchor_is_not_treated_as_unstarted(self):
        self.capped_city(frames=3)
        order = self.ordinary_started_order()
        self.zone_list(["A002"])
        order.pop("growth_base")
        order[CITY_BASE] = {}
        fixture.pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)
        check = self.job().check()
        result = self.release()

        self.assertEqual([i["ops"] for i in check["problems"] if i["code"] == "POPULATION_BASE_UNVERIFIED"], [["A002"]])
        self.assertIn("POPULATION_BASE_UNVERIFIED 1 框", result["reason"])
        self.assertEqual(len(self.zoned()), 1)

    def test_compile_discards_anchor_from_abandoned_timeline(self):
        self.capped_city(frames=3)
        order = self.ordinary_started_order()
        order[CITY_BASE] = {"population": 19000}
        order["growth_base"] = {"population": 19000}
        fixture.pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)
        lock = fixture.work_order_lock
        ledger = lock.ledger_path(self.lock_path)
        city = lock.city_key(order["save_id"], order["synthetic"])
        fixture.pe._save(ledger, {"cities": {city: {"revision_floor": 2}}, "slots": {}, "pending": None, "history": []})

        fixture.pe.compile_order(self.plan_path, None, 1, self.taken(2))
        compiled = self.order(1)
        self.assertEqual((compiled["revision"], compiled[CITY_BASE]), (2, {"reset_revision": 2}))
        self.assertEqual(fixture.pe._city_growth_seed(compiled), {})
        self.assertTrue(fixture.pe._city_growth_may_start(compiled))

    def test_city_growth_stops_release_when_deadlock_recheck_clears(self):
        self.capped_city(frames=8)
        self.zone_list(["Z3", *self.frames_of(8)])
        self.city.speed, self.city.stride = 1, 100
        read, jam_started = self.city.get, []

        def record_third_zone():
            if len(self.zoned()) == 3:
                jam_started.append(self.city.frame)

        def moving_in_after_recheck(path, query):
            if path == "/city/overview" and jam_started and self.city.frame >= jam_started[0] + fixture.FPH / 12:
                self.city.moving_in = 80
            return read(path, query)

        self.city.after_zone = record_third_zone
        with (patch.object(self.city, "get", moving_in_after_recheck),
              fixture.StopTests.jam_during_send(self, 3)):
            result = self.release()

        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("全城含迁入中人口已增加 80", str(result["reason"]))
        self.assertTrue(self.last.state["deadlocks"][0]["cleared"])
        self.assertEqual(len(self.zoned()), 3)
