"""市长容许的堵点：体检什么时候放行、哪些照拦；登记撤销；停手线和放地条件跟着走。"""
import contextlib
import copy
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_campaign as bc  # noqa: E402
import city_plan  # noqa: E402
import jam_tolerance  # noqa: E402
import plan_executor as pe  # noqa: E402
import run_audit  # noqa: E402
import source_contract as sc  # noqa: E402
import test_plan_executor  # noqa: E402  （整个模块引用，免得别处的用例跟着再跑一遍）
from test_build_campaign import REAL_REFRESH, CampaignCase, sample  # noqa: E402
from test_plan_executor import ExecutorCase  # noqa: E402
from test_city_facts import facts_block  # noqa: E402
from test_manual_checks import IDENTITY, METRICS, TRAFFIC, AuditCase, city, row, statuses  # noqa: E402

QUOTE = "堵点先放着，照图接着建"
TERMS = {"bottlenecks_max": 40, "quote": QUOTE, "date": "2026-07-01"}
LOOP = {"vehiclesInLoop": 3, "vehiclesQueued": 9, "locations": []}


def approval(terms=TERMS, **over):
    doc = {"proposal_id": "plan-a", "save_id": IDENTITY["save_id"], "synthetic": True, "plan_sha256": "x",
           "phases": [1, 2, 3], "approved_by": "市长", "evidence": "会话记录", **over}
    return doc if terms is None else {**doc, "jam_tolerance": terms}


def jammed(count=25, **extra):
    return city(bottlenecks=tuple(range(100, 100 + count)), **extra)


def stable(result):
    """去掉时间戳和耗时，留下结论。"""
    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k not in ("generated_at", "duration_ms", "confirmed_at")}
        return [clean(v) for v in value] if isinstance(value, list) else value
    return clean(result)


class ToleranceAuditCase(AuditCase):
    def setUp(self):
        super().setUp()
        self.plans = self.dir / "plans"
        self.plans.mkdir()
        self.options["plans_dir"] = self.plans
        self.others = self.blind(city(), TRAFFIC)

    def register(self, doc=None, name="plan-a"):
        (self.plans / f"{name}.approval.json").write_text(
            json.dumps(approval() if doc is None else doc, ensure_ascii=False), encoding="utf-8")

    def at(self, hours, data, **extra):
        data["state"]["simulation"]["frameIndex"] = 1_000_000 + int(hours * 262144 / 24)
        data["state"].setdefault("session", {"sessionGuid": "case-session", "loadGeneration": 2,
                                             "loadedFrameIndex": 900_000})
        result = self.audit(data, **{"manual_confirmed_metrics": self.others, **extra})
        (self.dir / "out").mkdir(exist_ok=True)
        (self.dir / "out" / "audit_summary.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    def second(self, data, *, before=None, **extra):
        """先记一次可比读数，再体检。"""
        self.at(0, jammed() if before is None else before)
        return self.at(1, data, **extra)

    def applicable_order(self, phase=1, **over):
        return {"approval": self.plans / "plan-a.approval.json", "proposal_id": "plan-a",
                "phase": phase, **IDENTITY, **over}

    def assertRed(self, result, *reasons):
        self.assertFalse(result["build_allowed"], result.get("jam_tolerance"))
        text = "；".join(result["build_blockers"])
        for reason in reasons:
            self.assertIn(reason, text)


class AllowedTests(ToleranceAuditCase):
    def test_only_bottlenecks_within_the_cap_are_tolerated_and_not_called_normal(self):
        self.register()
        result = self.second(jammed(30, queues=((100, 45, 10),)))
        self.assertEqual((result["build_allowed"], result["ok"], result["status"], result["build_blockers"]),
                         (True, True, "MAYOR_TOLERATED", []), result.get("jam_tolerance"))
        self.assertEqual(statuses(result)[TRAFFIC], "MAYOR_TOLERATED")
        self.assertTrue(result["traffic_readings"]["abnormal"])
        given = result["jam_tolerance"]
        self.assertEqual((given["applied"], given["bottlenecks"], given["cap"], given["previous_bottlenecks"]),
                         (True, 30, 40, 25))
        for text in (QUOTE, "瓶颈 30 处", "上限 40 处", "不算正常", "第 1–3 期"):
            self.assertIn(text, given["message"])
        self.assertEqual(result["summary"]["jam_tolerance"], given["message"])

    def test_a_confirmation_of_traffic_no_longer_fights_the_tolerance(self):
        self.register()
        result = self.second(jammed(), manual_confirmed_metrics=[*self.others, TRAFFIC])
        self.assertEqual((result["build_allowed"], result["manual_clearance_errors"]), (True, []))
        self.assertEqual(statuses(result)[TRAFFIC], "MAYOR_TOLERATED")

    def test_per_thousand_uses_the_population_with_move_in_and_the_stricter_cap_wins(self):
        for terms, allowed, cap in (({"bottlenecks_per_1000": 1.0}, True, 26), ({"bottlenecks_per_1000": 0.9}, False, 23),
                                    ({"bottlenecks_max": 20, "bottlenecks_per_1000": 2.0}, False, 20)):
            with self.subTest(terms=terms):
                self.register(approval({"quote": QUOTE, "date": "2026-07-01", **terms}))
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                result = self.second(jammed())
                self.assertEqual((result["build_allowed"], result["jam_tolerance"]["cap"]), (allowed, cap))

    def test_the_explicit_approval_file_is_read(self):
        other = self.dir / "given.approval.json"
        other.write_text(json.dumps(approval(), ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self.second(jammed(), approval=other)["build_allowed"] is False)  # 第一次还没记处数
        self.assertTrue(self.at(2, jammed(), approval=other)["build_allowed"])


class StillBlockedTests(ToleranceAuditCase):
    def test_readings_that_are_not_tolerated(self):
        dry, sewage, power, unread = jammed(), jammed(), jammed(), jammed()
        water = dry["services"]["water"]
        water["freshConsumption"] = water["freshCapacity"] + 20_000
        water = sewage["services"]["water"]
        water["sewageConsumption"] = water["sewageCapacity"] + 20_000
        power["services"]["electricity"]["fulfilledConsumption"] //= 2
        del unread["city_overview"]["populationWithMoveIn"]
        for label, data, before, reasons in (
                ("死锁", jammed(deadlocks=(LOOP,)), None, ("死锁 1 处",)),
                ("缺水", dry, None, ("CITY_HEALTH_NOT_OK", "还有别的拦截项")),
                ("污水", sewage, None, ("CITY_HEALTH_NOT_OK",)),
                ("缺电", power, None, ("CITY_HEALTH_NOT_OK",)),
                ("超上限", jammed(41), None, ("瓶颈 41 处，超过容许上限 40 处",)),
                ("涨过头", jammed(25), jammed(12), ("瓶颈从 12 处涨到 25 处",))):
            with self.subTest(label):
                self.register()
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                result = self.second(data, before=before)
                self.assertRed(result, f"MANUAL_ABNORMAL:{TRAFFIC}", "JAM_TOLERANCE_NOT_APPLIED", *reasons)
                self.assertEqual(statuses(result)[TRAFFIC], "MANUAL_ABNORMAL")
        self.register(approval({"bottlenecks_per_1000": 1.0, "quote": QUOTE, "date": "2026-07-01"}))
        self.assertRed(self.at(2, unread), "人口没读到")

    def test_exactly_doubled_is_still_within_the_rise(self):
        self.register()
        self.assertTrue(self.second(jammed(24), before=jammed(12))["build_allowed"])

    def test_a_few_bottlenecks_far_below_the_limit_are_not_a_surge(self):
        self.register()  # 上限 40 处，一成是 4 处
        calm = {"bottlenecks": 0}
        self.assertTrue(self.second(jammed(4), before=jammed(0))["build_allowed"])
        self.assertRed(self.second(jammed(5), before=jammed(0)), "瓶颈从 0 处涨到 5 处")
        for limit, count, ok in ((3, 1, True), (3, 2, False)):  # 上限很小时只放过 1 处
            with self.subTest(limit=limit, count=count):
                found = jam_tolerance.over({"bottlenecks_max": limit, "rise_ratio_max": 2.0},
                                           {"bottlenecks": count, "deadlocks": 0}, 5000, calm)
                self.assertEqual(not found, ok, found)
        dead = jam_tolerance.over({"bottlenecks_max": 40, "rise_ratio_max": 2.0}, {"bottlenecks": 1, "deadlocks": 1}, 5000, calm)
        self.assertEqual(dead, ["死锁 1 处"])

    def test_a_jump_stays_blocked_until_the_count_comes_back(self):
        self.register()
        self.assertRed(self.second(jammed(25), before=jammed(12)), "瓶颈从 12 处涨到 25 处")
        self.assertRed(self.at(2, jammed(25)), "瓶颈从 12 处涨到 25 处")  # 过一小时、处数不变，不能自己放行
        self.assertTrue(self.at(3, jammed(20))["build_allowed"])

    def test_garbage_over_the_line(self):
        self.options["timeseries"].write_text(json.dumps(
            {"t": "2027-03", **IDENTITY, "metrics": {**METRICS, "garbage_load_pct": 97}, "interventions": []}),
            encoding="utf-8")
        self.register()
        self.assertRed(self.second(jammed()), "CITY_HEALTH_NOT_OK", "JAM_TOLERANCE_NOT_APPLIED")

    def test_an_unchecked_blind_item(self):
        self.register()
        result = self.second(jammed(), manual_confirmed_metrics=self.others[1:])
        self.assertRed(result, "UNOBSERVABLE_MANUAL_CHECK", "JAM_TOLERANCE_NOT_APPLIED")

    def test_without_a_prior_reading_does_not_wait_or_make_the_city_green(self):
        self.register()
        first = self.at(0, jammed())
        self.assertRed(first, f"MANUAL_ABNORMAL:{TRAFFIC}")
        self.assertFalse(first["jam_tolerance"]["rise_observed"])
        self.assertEqual(jam_tolerance.order_reasons(first, self.applicable_order()), [])
        nearby = self.at(0.2, jammed())
        self.assertRed(nearby, f"MANUAL_ABNORMAL:{TRAFFIC}")
        self.assertTrue(nearby["jam_tolerance"]["rise_observed"])
        self.assertTrue(self.at(1, jammed())["build_allowed"])
        older = self.at(8, jammed())
        self.assertRed(older, f"MANUAL_ABNORMAL:{TRAFFIC}")
        self.assertEqual(older["jam_tolerance"]["previous_bottlenecks"], 25)
        self.assertEqual(jam_tolerance.order_reasons(older, self.applicable_order()), [])

    def test_order_keeps_proven_surge_and_cap_with_or_without_global_alerts(self):
        self.register()
        self.at(0, jammed(12))
        surged = self.at(0.2, jammed(25, deadlocks=(LOOP,)), manual_confirmed_metrics=self.others[1:])
        reason, = jam_tolerance.order_reasons(surged, self.applicable_order())
        self.assertIn("瓶颈从 12 处涨到 25 处", reason)
        self.assertEqual(jam_tolerance.order_reasons(surged, self.applicable_order(phase=8)), [])
        self.assertEqual(jam_tolerance.order_reasons(surged, self.applicable_order(save_id="other")), [])
        self.assertEqual(surged["traffic_readings"]["deadlocks"], 1)
        over = self.at(7, jammed(41))
        self.assertTrue(any("超过容许上限 40 处" in reason
                            for reason in jam_tolerance.order_reasons(over, self.applicable_order())))

    def test_same_frame_and_other_load_are_not_proven_surge(self):
        self.register()
        self.at(0, jammed(12))
        repeated = self.at(0, jammed(25))
        self.assertFalse(repeated["jam_tolerance"]["rise_observed"])
        next_load = jammed(30)
        next_load["state"]["session"] = {"sessionGuid": "case-session", "loadGeneration": 3,
                                         "loadedFrameIndex": 1_000_000}
        reloaded = self.at(1, next_load)
        self.assertFalse(reloaded["jam_tolerance"]["rise_observed"])
        self.assertEqual(jam_tolerance.order_reasons(reloaded, self.applicable_order()), [])

    def test_a_person_who_marks_traffic_abnormal_is_not_overruled(self):
        self.register()
        result = self.second(jammed(), manual_abnormal_metrics=[TRAFFIC])
        self.assertRed(result, "有人把交通登记为异常")
        result = self.at(2, jammed(), manual_check_file={"save_id": IDENTITY["save_id"],
                                                          "items": [row(TRAFFIC, "异常")]})
        self.assertRed(result, "有人把交通登记为异常")

    def test_terms_that_are_not_usable_are_reported(self):
        for label, doc, reason in (
                ("占位话", approval({**TERMS, "quote": "待确认"}), "处理说法"),
                ("占位符", approval({**TERMS, "quote": "TODO"}), "占位符"),
                ("没有原话", approval({"bottlenecks_max": 40, "date": "2026-07-01"}), "quote"),
                ("未来日期", approval({**TERMS, "date": "2999-01-01"}), "date"),
                ("数值离谱", approval({**TERMS, "bottlenecks_max": 5000}), "bottlenecks_max"),
                ("涨幅离谱", approval({**TERMS, "rise_ratio_max": 10}), "rise_ratio_max"),
                ("没有上限", approval({"quote": QUOTE, "date": "2026-07-01"}), "至少写一个"),
                ("错键", approval({**TERMS, "bottleneck_max": 9}), "不认识的键"),
                ("不是键值", approval([40]), "须是一组键值"),
                ("别的存档", approval(save_id="other-save"), "别的存档"),
                ("演练身份对不上", approval(synthetic=False), "别的存档")):
            with self.subTest(label):
                self.register(doc)
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                result = self.second(jammed())
                self.assertRed(result, "JAM_TOLERANCE_INVALID", reason)
                self.assertFalse(result["jam_tolerance"]["applied"])
        self.assertNotIn("cap", json.dumps(result["traffic_history"]))

    def test_terms_for_phases_no_longer_approved_do_not_apply(self):
        self.register(approval({**TERMS, "phases": [9]}))  # 方案换版后只批了别的分期
        result = self.second(jammed())
        self.assertRed(result, "JAM_TOLERANCE_NOT_APPLIED", "没有一期是批过的")
        self.assertNotIn("JAM_TOLERANCE_INVALID", "；".join(result["build_blockers"]))
        tolerance, wrong = jam_tolerance.read(approval({**TERMS, "phases": [9]}))
        self.assertEqual((tolerance["phases"], wrong), ([], []))

    def test_buildings_without_power_block_like_the_stop_line(self):
        def dark(count, frame=1_000_000 + 262144 // 24):  # 与 second() 的第二次体检同一帧
            data = jammed()
            data["city_facts"] = facts_block()
            data["city_facts"]["sections"]["electricity"]["data"]["buildingsWithoutPower"] = count
            data["city_facts"]["frameIndex"] = frame
            return data

        def icons(*kinds, total=None):
            data = jammed()
            rows = [{"type": kind, "target": {"index": i}} for i, kind in enumerate(kinds)]
            data["notifications"] = {"total": len(rows) if total is None else total, "returned": len(rows),
                                     "notifications": rows}
            return data

        self.register()
        for label, data, reason in (("分区读数", dark(3), "缺电建筑 3 栋"),
                                    ("告警图标", icons("Electricity Notification"), "缺电建筑 1 栋"),
                                    ("图标没给全", icons(total=5000), "PIPELINE_NOT_OK")):
            with self.subTest(label):
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                self.assertRed(self.second(data), reason)
        for data in (dark(0), icons()):
            (self.dir / "out" / "audit_summary.json").unlink()
            self.assertTrue(self.second(data)["build_allowed"])

    def test_two_files_for_one_save_are_ambiguous(self):
        self.register()
        self.register(approval(proposal_id="plan-b"), name="plan-b")
        self.assertRed(self.second(jammed()), "JAM_TOLERANCE_INVALID", "--approval")


class UnchangedTests(ToleranceAuditCase):
    def test_without_the_field_the_summary_is_what_it_was(self):
        for data in (jammed(), city(), city(deadlocks=(LOOP,))):
            (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
            plain = stable(self.second(copy.deepcopy(data)))
            (self.dir / "out" / "audit_summary.json").unlink()
            self.register(approval(None))
            listed = stable(self.second(copy.deepcopy(data)))
            (self.plans / "plan-a.approval.json").unlink()
            self.assertEqual(plain, listed)
            self.assertNotIn("jam_tolerance", json.dumps(listed))
            self.assertNotIn('"bottlenecks": 25, "jammed"', json.dumps(listed["traffic_history"]))
            self.assertTrue(all(set(e) == {"frame", "game_time", "load", "jammed"}
                                for entries in listed["traffic_history"].values() for e in entries))

    def test_a_city_without_jams_only_gains_the_note(self):
        self.register()
        result = self.second(city(), before=city(), manual_confirmed_metrics=[*self.others, TRAFFIC])
        self.assertEqual((result["build_allowed"], result["status"], statuses(result)[TRAFFIC]),
                         (True, "OK", "MANUAL_CONFIRMED"))
        self.assertFalse(result["jam_tolerance"]["applied"])


class CommandTests(ToleranceAuditCase):
    def command(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = jam_tolerance.main(list(argv))
        return code, json.loads(out.getvalue())

    def test_register_and_revoke_touch_only_the_field(self):
        path = self.plans / "plan-a.approval.json"
        doc = approval(None, zoning_release={"basis": "市长批准", "bottlenecks_max": 2}, records=[{"phases": [1]}])
        original = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        path.write_bytes(original.encode("utf-8"))
        args = ["set", "--approval", str(path), "--quote", QUOTE, "--date", "2026-07-01"]
        for bad in (["--max", "0"], ["--max", "40", "--phases", "3-4"], []):
            code, result = self.command(*args, *bad)
            self.assertEqual((code, path.read_bytes().decode("utf-8")), (2, original), result)
        code, result = self.command(*args, "--max", "40", "--per-1000", "0.8", "--phases", "2-3")
        self.assertEqual((code, result["tolerance"]["phases"], result["tolerance"]["rise_ratio_max"]), (0, [2, 3], 2.0))
        written = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in written.items() if k != "jam_tolerance"}, doc)
        self.assertEqual(self.command("show", "--approval", str(path))[1]["tolerance"], result["tolerance"])
        self.assertEqual(self.command(*args, "--max", "60")[1]["dropped"], ["bottlenecks_per_1000", "phases"])  # 没重写的限制要说出来
        self.assertEqual(self.command("revoke", "--approval", str(path))[1]["revoked"], True)
        self.assertEqual(path.read_bytes().decode("utf-8"), original)

    def test_approving_more_phases_keeps_the_mayors_settings(self):
        plan = {"proposal_id": "plan-a", "save_id": "s", "synthetic": True, "run_id": "r", "phases": [{"no": 1}, {"no": 2}]}
        first = city_plan.approve(plan, [1], "市长", "记录")
        self.assertNotIn("jam_tolerance", first)
        release = {"basis": "市长批准", "bottlenecks_max": 2}
        for changed in (plan, {**plan, "title": "改过"}):  # 方案改版后同样带着
            again = city_plan.approve(changed, [2], "市长", "记录",
                                      previous={**first, "jam_tolerance": TERMS, "zoning_release": release})
            self.assertEqual((again["jam_tolerance"], again["zoning_release"]), (TERMS, release))
        for other in ({"save_id": "another-city"}, {"synthetic": False}, {"proposal_id": "plan-b"}):
            with self.subTest(other), contextlib.redirect_stderr(io.StringIO()) as said:
                again = city_plan.approve({**plan, **other}, [2], "市长", "记录",
                                          previous={**first, "jam_tolerance": TERMS, "zoning_release": release})
                self.assertEqual({"jam_tolerance", "zoning_release"} & set(again), set())
                self.assertIn("没有带过来", said.getvalue())


class ExecutorSummaryTests(ToleranceAuditCase):
    def summary(self):
        self.register()
        return self.second(jammed())

    def order(self, phase=2, **over):
        path = self.plans / "plan-a.approval.json"
        return {"approval": str(path), "save_id": IDENTITY["save_id"], "synthetic": True, "proposal_id": "plan-a",
                "phase": phase, **over}

    def test_a_tolerated_summary_only_serves_the_covered_phases(self):
        summary = self.summary()
        self.assertIs(jam_tolerance.narrow(summary, self.order()), summary)
        for label, order, why in (("分期外", self.order(9), "适用分期"), ("别的方案", self.order(proposal_id="plan-b"), "对不上")):
            with self.subTest(label):
                narrowed = jam_tolerance.narrow(summary, order)
                self.assertEqual((narrowed["build_allowed"], narrowed["traffic_fix_allowed"]), (False, True))
                self.assertIn(why, narrowed["build_blockers"][-1])
                self.assertIn(f"MANUAL_ABNORMAL:{TRAFFIC}", narrowed["build_blockers"])
                self.assertEqual(jam_tolerance.order_reasons(narrowed, order), [])

    def test_revoking_or_editing_takes_effect_without_a_new_audit(self):
        summary = self.summary()
        for doc, why in ((approval(None), "撤销"), (approval({**TERMS, "bottlenecks_max": 30}), "改过"),
                         (approval({**TERMS, "quote": "待确认"}), "改过")):
            self.register(doc)
            narrowed = jam_tolerance.narrow(summary, self.order())
            self.assertFalse(narrowed["build_allowed"])
            self.assertIn(why, narrowed["build_blockers"][-1])


def reading(**over):
    return {"frame": 0, "bottlenecks": 30, "deadlocks": 0, "no_water": 0, "sewage_backup": 0, "no_power": 0,
            "population": 60_000, "population_with_move_in": 67_000, **over}


class StopLineTests(unittest.TestCase):
    PLAN = {"phases": [{"no": 1, "population_add_max": 1000}]}
    TERMS = {"bottlenecks_max": 40}

    def breaches(self, lines, **over):
        streak: list = []
        for hour in range(6):
            found = pe._breaches(reading(frame=int(hour * pe.FRAMES_PER_HOUR), **over), {"population": 67_000},
                                 lines, streak)
        return found

    def test_the_bottleneck_tolerance_does_not_change_the_four_stop_lines(self):
        plain = pe._stop_lines(self.PLAN, 1, None)
        relaxed = pe._stop_lines(self.PLAN, 1, None, self.TERMS)
        self.assertNotIn("jam_tolerance", plain)
        self.assertEqual({k: v for k, v in relaxed.items() if k != "jam_tolerance"}, plain)
        self.assertEqual(self.breaches(plain), [])
        self.assertEqual(self.breaches(relaxed), [])
        for over, text in (({"deadlocks": 1}, "死锁 1"), ({"no_water": 1}, "缺水建筑 1"), ({"sewage_backup": 1}, "污水倒灌"),
                           ({"no_power": 1}, "缺电建筑 1"), ({"population_with_move_in": 68_000}, "人口已增加")):
            found, = self.breaches(relaxed, **over)
            self.assertIn(text, found)
            self.assertEqual(self.breaches(plain, bottlenecks=0, **over), [found])

    def test_written_work_order_does_not_supply_mayoral_terms(self):
        written = pe._stop_lines(self.PLAN, 1, {"jam_tolerance": self.TERMS})  # 工单里手写的不认
        self.assertNotIn("jam_tolerance", written)


class SinglePhaseRunTests(ExecutorCase):
    """单期 plan_executor run：读体检摘要和工单记的批准文件。"""

    def ready(self, **over):
        test_plan_executor.ZoningGateTests.ready(self)
        path = self.plan_path.with_name("plan-a.approval.json")
        doc = {**json.loads(path.read_text(encoding="utf-8")), "jam_tolerance": {**TERMS, **over}}
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        tolerance, wrong = jam_tolerance.read(doc)
        self.assertEqual(wrong, [])
        self.audit(mode="unlimited", jam_tolerance={"applied": True, "tolerance": tolerance, "otherwise": {
            "build_allowed": False, "build_blockers": [f"MANUAL_ABNORMAL:{TRAFFIC}"]}})
        self.city.bottlenecks = 30
        return path

    zones = test_plan_executor.ZoningGateTests.zones

    def test_a_covered_phase_zones_within_the_cap(self):
        self.ready()
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)

    def test_continuous_release_still_stops_over_the_approved_cap(self):
        self.ready()
        self.city.bottlenecks = 41
        stopped = self.run_order(keep_going=True)
        self.assertEqual((stopped["code"], stopped["sent"], self.zones()), ("PHASE_PARTIAL", 0, 0), stopped)
        self.assertEqual(stopped["blocked"], {"Z0": "ZONING_BUSY", "Z1": "ZONING_BUSY"})

    def test_approval_outside_the_phase_does_not_apply_its_tolerance_or_stop_this_order(self):
        self.ready(phases=[2])
        self.assertIsNone(jam_tolerance.of_order(self.order()))
        done = self.run_order()
        self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)

    def test_revoked_terms_no_longer_apply_and_broken_terms_are_reported(self):
        for label, change, expected in (("撤销", None, ("PHASE_DONE", 2)),
                                       ("写错", {"quote": "待确认"}, ("JAM_TOLERANCE_INVALID", 0))):
            with self.subTest(label):
                self.setUp()
                path = self.ready()
                doc = json.loads(path.read_text(encoding="utf-8"))
                if change:
                    doc["jam_tolerance"].update(change)
                else:
                    del doc["jam_tolerance"]
                path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
                stopped = self.run_order()
                self.assertEqual((stopped["code"], self.zones()), expected, stopped)


class ToleranceCampaignTests(CampaignCase):
    """连续施工和单期执行读同一份批准文件。"""

    def tolerate(self, **over):
        path = self.plan_path.with_name("plan-a.approval.json")
        doc = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**doc, "jam_tolerance": {**TERMS, **over}}, ensure_ascii=False), encoding="utf-8")

    def jam(self, count=25):
        self.city.population, self.city.bottlenecks = 67_000, count

    def test_the_campaign_audit_reads_the_same_approval_file(self):
        self.prepare()
        seen = {}

        def audited(**options):
            seen.update(options)
            raise pe.Halt("CAPTURE_INCOMPLETE", "只看传了什么")
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), self.phases, transport=self.city)
        job.state = {"save_id": "s", "synthetic": True}
        ok = {"ok": True}
        with patch.object(run_audit, "run", audited), patch.object(bc.capture_snapshot, "capture", lambda **_: ({}, ok)), \
                patch.object(bc.capture_snapshot, "write_snapshot"), patch.object(bc.record_metrics, "record"), \
                patch.object(bc.run_audit, "_manual_file_filled", lambda _: False), self.assertRaises(pe.Halt):
            REAL_REFRESH(job, 1)
        self.assertEqual(seen["approval"], job.approval_path)

    def test_campaign_does_not_apply_a_default_bottleneck_stop_line(self):
        self.prepare()
        self.jam()
        self.assertEqual((self.campaign()["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3))
        self.setUp()
        self.prepare()
        self.tolerate()
        self.jam()
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)

    def test_over_the_cap_reports_the_blocked_batches_without_retrying(self):
        self.prepare()
        self.tolerate(bottlenecks_max=5)
        self.jam(6)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned()), ("CAMPAIGN_PARTIAL", []), stopped)
        self.assertIn("ZONING_BUSY", {failure["code"] for failure in self.failures()})

    def test_a_phase_outside_the_terms_does_not_inherit_the_approved_cap(self):
        self.prepare()
        self.tolerate(phases=[1], bottlenecks_max=5)
        self.jam(6)
        stopped = self.campaign()
        self.assertNotIn("Residential Low", self.zoned(), stopped)
        self.assertIn("ZONING_BUSY", {failure["code"] for failure in self.failures()})

    def tolerated_summary(self, **over):
        path = self.plan_path.with_name("plan-a.approval.json")
        tolerance, wrong = jam_tolerance.read(json.loads(path.read_text(encoding="utf-8")))
        self.assertEqual(wrong, [])
        self.audit(mode="unlimited", jam_tolerance={"applied": True, "tolerance": tolerance, "otherwise": {
            "build_allowed": False, "build_blockers": [f"MANUAL_ABNORMAL:{TRAFFIC}"]}}, **over)

    def test_an_unrelated_phase_retains_its_own_normal_approval(self):
        self.prepare()
        self.tolerate(phases=[1])
        self.tolerated_summary()
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)

    def test_old_summary_missing_previous_does_not_cause_an_extra_audit(self):
        fields = {"build_allowed": False, "build_blockers": [f"MANUAL_ABNORMAL:{TRAFFIC}"],
                  "jam_tolerance": {"applied": False, "reasons": ["没有可比的上一次瓶颈数"]}}
        jobs = sample()
        for zone in jobs["zones"]:
            zone.update(zone="Commercial Low", density="low")
        self.prepare(jobs, **fields)
        self.tolerate()
        self.jam()
        self.audit_fields = fields
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)
        with_old_summary = list(self.refreshes)
        self.setUp()
        self.prepare(jobs)
        self.tolerate()
        self.jam()
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")
        self.assertEqual(self.refreshes, with_old_summary)

    def test_deadlocks_and_outages_still_stop(self):
        for label, field in (("死锁", "deadlocks"), ("缺水", "no_water"), ("污水", "sewage"), ("缺电", "no_power")):
            with self.subTest(label):
                self.setUp()
                self.prepare()
                self.tolerate()
                self.jam()
                post = self.city.post

                def fail(path, q, post=post, field=field):
                    if path == "/build/zone":
                        self.break_down(field)
                    return post(path, q)
                self.city.post = fail
                stopped = self.campaign()
                self.assertEqual((stopped["code"], len(self.zoned())), ("STOP_LINE", 1), stopped)

    def break_down(self, field):
        if field == "deadlocks":
            self.city.deadlocks = 1
            return
        bad = {name: int(name == field) for name in ("no_water", "sewage", "no_power")}
        self.city.facts = {"water": {"buildingsWithoutWater": bad["no_water"], "buildingsWithSewageBackup": bad["sewage"]},
                           "electricity": {"buildingsWithoutPower": bad["no_power"]}}

    def test_a_wrong_field_halts_before_anything(self):
        self.prepare()
        self.tolerate(quote="待确认")
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.built_requests()), ("JAM_TOLERANCE_INVALID", []), stopped)


if __name__ == "__main__":
    unittest.main()
