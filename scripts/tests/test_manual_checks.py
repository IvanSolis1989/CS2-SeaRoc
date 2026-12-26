"""体检的人工核对与交通读数：快照说在堵就不接受“已确认”；逐项核对表；快照不合格时健康记未评估。"""
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import healthy_fixture  # noqa: E402
import run_audit  # noqa: E402
import source_contract as sc  # noqa: E402

IDENTITY = {"save_id": "check-save", "run_id": "check-run", "synthetic": True, "revision": "1"}
METRICS = {"cash": 900_000, "power_reserve_pct": 40, "water_reserve_pct": 40, "garbage_load_pct": 30,
           "elementary_saturation_pct": 60, "high_rent_pct": 20, "land_value_index": 100}
TRAFFIC = "traffic_v_c_queue_lanes_speed"
OTHER = "downwind_weather_temperature"
HEALTHY = healthy_fixture.build_healthy_snapshot()


def entity(index):
    return {"index": index, "version": 3}


def queue_head(index, queued, kind="road"):
    """桥回执 vehicles.queueHeads 的一行。"""
    return {"location": {"kind": kind, "entity": entity(index), "prefab": "Medium Road", "trafficLights": False,
                         "position": {"x": float(index), "z": 736.0}},
            "vehiclesQueued": queued, "headVehicles": 1, "headWaitingFor": {"Continuing": 1},
            "headVehicleTypes": {"personalCar": 1}}


def city(*, bottlenecks=(), queues=(), deadlocks=()):
    """健康城市上改交通读数。queues 是 (路段号, 排队数, 流畅度)。"""
    data = copy.deepcopy(HEALTHY)
    data["traffic"]["bottlenecks"] = {"count": len(bottlenecks), "lanes": len(bottlenecks), "items": [
        {"owner": entity(i), "kind": "road", "prefab": "Medium Road", "position": {"x": float(i), "z": 131.8},
         "lanes": 1, "flowPercent": 87.0} for i in bottlenecks]}
    data["traffic"]["worstRoads"] = [{"road": entity(i), "prefab": "Medium Road", "flowPercent": float(flow)}
                                     for i, _, flow in queues]
    data["vehicles"]["queueHeads"] = [queue_head(i, queued) for i, queued, _ in queues]
    data["vehicles"]["deadlocks"] = {"count": len(deadlocks), "items": list(deadlocks)}
    return data


def statuses(result):
    return {o["metric"]: o["status"] for o in result["observability"]}


def row(metric, conclusion="已确认", **over):
    return {"metric": metric, "conclusion": conclusion, "basis": "游戏面板读数", "checked_by": "主控",
            "revision": "1", "proxy": True, **over}


class AuditCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        series = self.dir / "series.jsonl"
        series.write_text(json.dumps({"t": "2027-03", **IDENTITY, "metrics": METRICS, "interventions": []}),
                          encoding="utf-8")
        self.options = {"suite": "full", "mode_arg": "unlimited", "state_profile": self.dir / "profile.json",
                        "timeseries": series, "out_dir": self.dir / "out", **IDENTITY}

    def audit(self, data, **extra):
        return run_audit.run(data=data, **{**self.options, **extra})

    def blind(self, data, *skip):
        return sorted(m for m, status in statuses(self.audit(data)).items()
                      if status == sc.UNOBSERVABLE and m not in skip)


class TrafficReadingTests(AuditCase):
    def test_readings_over_the_line_reject_a_confirmation_and_open_a_traffic_fix(self):
        data = city(bottlenecks=(11,), queues=((11, 45, 90), (22, 12, 21), (33, 18, 80)))
        others = self.blind(data, TRAFFIC)
        refused = self.audit(data, manual_confirmed_metrics=[*others, TRAFFIC])
        self.assertEqual(statuses(refused)[TRAFFIC], "MANUAL_ABNORMAL")
        self.assertEqual(refused["manual_clearance_errors"],
                         ["TRAFFIC_CONFIRM_REJECTED:bottlenecks=1,deadlocks=0,low_flow_queues=1"])
        self.assertEqual((refused["build_allowed"], refused["traffic_fix_allowed"]), (False, False))

        result = self.audit(data, manual_confirmed_metrics=others)
        self.assertEqual((result["build_allowed"], result["traffic_fix_allowed"]), (False, True))
        self.assertIn(f"MANUAL_ABNORMAL:{TRAFFIC}", result["build_blockers"])
        fix, = result["traffic_fix"]
        self.assertEqual([(p["source"], p["entity"]["index"]) for p in fix["places"]],
                         [("bottleneck", 11), ("low_flow_queue", 22)])
        self.assertIn("瓶颈 1", fix["basis"])
        # 瓶颈表之外的长排队单列，流畅的也列出；表里已有的那段不重复。
        outside = result["traffic_readings"]["long_queues_outside_bottlenecks"]
        self.assertEqual([p["entity"]["index"] for p in outside], [22, 33])

    def test_thresholds(self):
        loop = {"vehiclesInLoop": 3, "vehiclesQueued": 9, "locations": []}
        for label, data, abnormal in (
                ("排队 9 辆", city(queues=((22, 9, 10),)), False),
                ("流畅度正好 25%", city(queues=((22, 40, 25),)), False),
                ("排队 10 辆且流畅度 24%", city(queues=((22, 10, 24),)), True),
                ("只有死锁", city(deadlocks=(loop,)), True)):
            with self.subTest(label):
                result = self.audit(data, manual_confirmed_metrics=[TRAFFIC])
                self.assertEqual(statuses(result)[TRAFFIC], "MANUAL_ABNORMAL" if abnormal else "MANUAL_CONFIRMED")
                self.assertEqual(result["manual_clearance_ok"], not abnormal)

    def test_a_queue_headed_at_a_junction_uses_the_slowest_connected_road(self):
        for flow, abnormal in ((10.0, True), (25.0, False)):
            with self.subTest(flow=flow):
                data = city()
                data["vehicles"]["queueHeads"] = [queue_head(7001, 83, "junction")]
                data["road_graph"]["roads"][0].update(startNode=7001, flowPercent=90.0)
                data["road_graph"]["roads"][1].update(endNode=7001, flowPercent=flow)
                readings = run_audit._traffic_readings(data)
                self.assertEqual((readings["abnormal"], readings["low_flow_queues"]), (abnormal, int(abnormal)))

    def test_a_long_queue_without_a_flow_reading_is_not_counted_as_zero(self):
        data = city(queues=((22, 83, 10),))
        data["traffic"]["worstRoads"] = []
        readings = run_audit._traffic_readings(data)
        self.assertEqual((readings["low_flow_queues"], readings["abnormal"]), (None, False))

    def test_missing_readings_stay_blind_and_are_not_zero(self):
        data = city()
        del data["traffic"]["bottlenecks"], data["vehicles"]["deadlocks"], data["vehicles"]["queueHeads"]
        readings = run_audit._traffic_readings(data)
        self.assertEqual((readings["bottlenecks"], readings["deadlocks"], readings["low_flow_queues"]),
                         (None, None, None))
        self.assertFalse(readings["abnormal"])


class RepeatedQueueTests(AuditCase):
    """低流畅长排队连着两次读到同一处才算红灯。每次结果写回总索引，下一次从那里读上一次。"""

    def at(self, hours, data, *, load=None, **extra):
        frame = 1_000_000 + int(hours * 262144 / 24)
        data["state"]["simulation"]["frameIndex"] = frame
        if load:  # (第几次读档, 读进来时的帧是起点后几游戏小时)
            data["state"]["session"] = {"sessionGuid": "s", "loadGeneration": load[0],
                                        "loadedFrameIndex": 1_000_000 + int(load[1] * 262144 / 24)}
        result = self.audit(data, **extra)
        (self.dir / "out").mkdir(exist_ok=True)
        (self.dir / "out" / "audit_summary.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    def red(self, result):
        return result["traffic_readings"]["abnormal"]

    @staticmethod
    def jam(index=22, x=None):
        data = city(queues=((index, 15, 8),))
        if x is not None:
            data["vehicles"]["queueHeads"][0]["location"]["position"]["x"] = x
        return data

    def test_first_sighting_is_watched_and_the_second_is_red(self):
        others = self.blind(city(), TRAFFIC)
        confirmed = [*others, TRAFFIC]
        self.at(0, city())
        for hours in (1, 1, 1.2):  # 暂停时重跑、隔得太近再跑，都不算第二次
            watched = self.at(hours, self.jam(), manual_confirmed_metrics=confirmed)
            self.assertEqual((self.red(watched), watched["build_allowed"], watched["traffic_fix_allowed"],
                              watched["traffic_readings"]["low_flow_queues"]), (False, True, False, 0))
            seen, = watched["traffic_readings"]["low_flow_watch"]
            self.assertEqual((seen["entity"]["index"], seen["previous_reading"]["hours_ago"]), (22, hours))
        warning, = [w for w in watched["policy_warnings"] if w["code"] == "TRAFFIC_LOW_FLOW_WATCH"]
        self.assertIn("待观察", warning["message"])
        item, = [o for o in watched["observability"] if o["metric"] == TRAFFIC]
        self.assertIn(warning["message"], item["manual_check_hint"])

        again = self.at(2, self.jam(), manual_confirmed_metrics=others)
        self.assertEqual((self.red(again), again["build_allowed"], again["traffic_fix_allowed"]), (True, False, True))
        self.assertNotIn("low_flow_watch", again["traffic_readings"])
        self.assertEqual([p["entity"]["index"] for p in again["traffic_fix"][0]["places"]], [22])

    def test_without_a_comparable_reading_one_sighting_is_red(self):
        for label, earlier in (("没有上一次", ()), ("上一次太近", (0.6,)), ("上一次超过 6 小时", (-6,))):
            with self.subTest(label):
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                for hours in earlier:
                    self.at(hours, city())
                self.assertTrue(self.red(self.at(1, self.jam())))
                self.assertTrue(self.red(self.at(1, self.jam())))  # 同一帧重跑还是这一次
        missing = city()
        del missing["vehicles"]["queueHeads"]
        (self.dir / "out" / "audit_summary.json").unlink()
        self.at(0, missing)  # 队首没读到的那次不能当“没堵”
        self.assertTrue(self.red(self.at(1, self.jam())))

    def test_a_place_keeps_its_identity_within_sixty_metres(self):
        for label, data, red in (("改路换了实体号，挪了 50 米", self.jam(99, x=72.0), True),
                                 ("挪了 70 米的另一处", self.jam(99, x=92.0), False),
                                 ("同一实体号，队首挪远了", self.jam(x=400.0), True)):
            with self.subTest(label):
                (self.dir / "out" / "audit_summary.json").unlink(missing_ok=True)
                self.at(0, self.jam())
                self.assertEqual(self.red(self.at(1, data)), red)

    def test_a_current_bottleneck_or_an_unread_earlier_flow_needs_no_second_sighting(self):
        self.at(0, city())
        blocked = city(bottlenecks=(22,), queues=((22, 15, 8),))
        self.assertEqual(self.at(1, blocked)["traffic_readings"]["low_flow_queues"], 1)
        unread = self.jam()
        unread["traffic"]["worstRoads"] = []
        (self.dir / "out" / "audit_summary.json").unlink()
        self.at(0, unread)
        self.assertTrue(self.red(self.at(1, self.jam())))

    def test_records_from_a_reloaded_save_are_void(self):
        # 没有读档身份时按帧号：读旧档后帧号变小，之前的记录作废。
        self.at(5, city())
        self.at(0, city())
        self.assertFalse(self.red(self.at(1, self.jam())))
        (self.dir / "out" / "audit_summary.json").unlink()
        self.at(5, city())
        self.assertTrue(self.red(self.at(4, self.jam())))
        # 有读档身份时，读档后没体检就跑过了旧帧号，那条记录也不能用。
        (self.dir / "out" / "audit_summary.json").unlink()
        self.at(1, city(), load=(1, -10))
        self.assertTrue(self.red(self.at(2, self.jam(), load=(2, 0))))
        # 同一次读档里拿旧快照复查，不冲掉新记录。
        (self.dir / "out" / "audit_summary.json").unlink()
        self.at(3, self.jam(), load=(1, -10))
        self.at(1, city(), load=(1, -10))
        self.assertTrue(self.red(self.at(4, self.jam(), load=(1, -10))))

    def test_another_save_or_drill_does_not_overwrite_the_record(self):
        self.at(0, city())
        self.options["timeseries"] = self.dir / "none.jsonl"
        self.at(0.5, self.jam(), save_id="other-save")
        self.at(0.7, city(), save_id="")  # 提前退出的结果也带着记录
        self.assertFalse(self.red(self.at(1, self.jam())))


class ManualCheckFileTests(AuditCase):
    def check(self, rows, *, save_id=IDENTITY["save_id"], **extra):
        return self.audit(city(), manual_check_file={"save_id": save_id, "items": rows}, **extra)

    def test_only_written_conclusions_clear_and_proxy_items_are_listed(self):
        others = self.blind(city(), OTHER, TRAFFIC)
        result = self.check([*(row(m, proxy=False) for m in others), row(TRAFFIC), row(OTHER, "未核")])
        self.assertEqual(result["manual_clearance_errors"], [])
        self.assertEqual((statuses(result)[TRAFFIC], statuses(result)[OTHER], result["build_allowed"]),
                         ("MANUAL_CONFIRMED", sc.UNOBSERVABLE, False))
        self.assertEqual(result["manual_proxy_items"], [TRAFFIC])
        record = next(o for o in result["observability"] if o["metric"] == TRAFFIC)
        self.assertEqual((record["confirmed_by"], record["checked_by"], record["basis"]),
                         ("manual_file", "主控", "游戏面板读数"))
        done = self.check([row(m) for m in [*others, OTHER, TRAFFIC]], manual_confirmed_metrics=[OTHER])
        self.assertEqual((done["build_blockers"], done["build_allowed"]), ([], True))

    def test_bad_rows_are_rejected(self):
        cases = (
            ("上一版的结论", [row(OTHER, revision="0")], {}, "MANUAL_FILE_REVISION_MISMATCH:"),
            ("没写依据", [row(OTHER, basis="")], {}, "MANUAL_FILE_MISSING_FIELD:"),
            ("没写是否代核", [row(OTHER, proxy=None)], {}, "MANUAL_FILE_MISSING_FIELD:"),
            ("结论写法不认", [row(OTHER, "OK")], {}, "MANUAL_FILE_INVALID_CONCLUSION:"),
            ("别的存档", [row(OTHER)], {"save_id": "other-save"}, "MANUAL_FILE_SAVE_ID_MISMATCH"),
            ("没写存档号", [row(OTHER)], {"save_id": None}, "MANUAL_FILE_SAVE_ID_MISMATCH"),
            ("文件异常而命令行已确认", [row(OTHER, "异常")], {"manual_confirmed_metrics": [OTHER]},
             "MANUAL_FILE_CLI_CONFLICT:"),
            ("文件未核而命令行已确认", [row(OTHER, "未核")], {"manual_confirmed_metrics": [OTHER]},
             "MANUAL_FILE_CLI_CONFLICT:"),
        )
        for label, rows, extra, code in cases:
            with self.subTest(label):
                result = self.check(rows, **extra)
                self.assertTrue(any(e.startswith(code) for e in result["manual_clearance_errors"]),
                                result["manual_clearance_errors"])
                self.assertIn("MANUAL_CLEARANCE_INVALID", result["build_blockers"])
                if "manual_confirmed_metrics" not in extra:
                    self.assertEqual(statuses(result)[OTHER], sc.UNOBSERVABLE)

    def test_bridge_readings_older_than_the_snapshot_do_not_clear(self):
        def errors(basis, now="2029-01-09 10:29"):
            data = city()
            data["state"]["simulation"]["gameDateTime"] = now
            sheet = {"save_id": IDENTITY["save_id"], "items": [row(OTHER, basis=basis)]}
            result = self.audit(data, manual_check_file=sheet)
            self.assertEqual(statuses(result)[OTHER] == "MANUAL_CONFIRMED", not result["manual_clearance_errors"])
            return "".join(result["manual_clearance_errors"])

        self.assertIn("MANUAL_FILE_STALE_READING:", errors("桥读数 01-07 22:05：病人 48"))  # 抄上一轮的
        self.assertIn("没写时刻", errors("桥读数：结余 8068064"))
        self.assertIn("早于本份快照", errors("桥读数 12-30 08:00：病人 48", now="2030-01-02 09:00"))
        for basis in ("桥读数 01-09 10:29：病人 48", "游戏面板读数", "桥读数 01-09 10:40：病人 50"):
            with self.subTest(basis):
                self.assertEqual(errors(basis), "")
        self.assertEqual(errors("桥读数 01-02 09:00：病人 48", now="2030-01-02 09:00"), "")

    def test_template_lists_blind_items_without_prefilling_a_conclusion(self):
        summary, table = self.dir / "summary.json", self.dir / "check.json"
        data = city(bottlenecks=(11,))
        summary.write_text(json.dumps(self.audit(data), ensure_ascii=False), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(run_audit.main(["--manual-check-template", str(table), "--out", str(summary)]), 0)
        made = json.loads(table.read_text(encoding="utf-8"))
        self.assertEqual((made["save_id"], made["revision"]), (IDENTITY["save_id"], "1"))
        self.assertEqual(sorted(i["metric"] for i in made["items"]), self.blind(data))
        self.assertNotIn(TRAFFIC, [i["metric"] for i in made["items"]])  # 读数已认定异常，不再请人核
        self.assertEqual({(i["conclusion"], i["basis"], i["proxy"]) for i in made["items"]}, {("未核", "", None)})
        self.assertTrue(all(i["manual_check_hint"] for i in made["items"]))
        # 原样交回等于什么都没核。
        untouched = self.audit(data, manual_check_file=made)
        self.assertEqual((untouched["manual_clearance_errors"], untouched["manual_confirmed_items"]), ([], []))

        # 采了新快照还没重跑体检：不出表，免得表头印成上一轮的 revision。别的存档的快照不管。
        newer = self.dir / "raw_latest.json"
        for name, change, code in (("新一轮", {"revision": "2"}, 1), ("同一轮", {}, 0), ("别的存档", {"revision": "2", "save_id": "other"}, 0)):
            with self.subTest(name), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                newer.write_text(json.dumps({**data, **IDENTITY, **change}, ensure_ascii=False), encoding="utf-8")
                self.assertEqual(run_audit.main(["--manual-check-template", str(self.dir / f"{name}.json"), "--out", str(summary)]), code)
        newer.unlink()

        # 填过结论的核对表不能被重新生成盖掉。
        made["items"][0]["conclusion"] = "已确认"
        table.write_text(json.dumps(made, ensure_ascii=False), encoding="utf-8")
        filled = table.read_bytes()
        with redirect_stderr(io.StringIO()):
            self.assertEqual(run_audit.main(["--manual-check-template", str(table), "--out", str(summary)]), 1)
        self.assertEqual(table.read_bytes(), filled)

        summary.write_text(json.dumps({"pipeline_ok": False}), encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(run_audit.main(["--manual-check-template", str(self.dir / "new.json"),
                                             "--out", str(summary)]), 1)


class IncompleteSnapshotTests(AuditCase):
    def test_a_partial_snapshot_reports_only_capture_problems(self):
        data = city(bottlenecks=(11,))
        data["coverage"]["complete"] = False
        result = self.audit(data, manual_confirmed_metrics=[OTHER])
        self.assertEqual((result["status"], result["build_allowed"], result["health_evaluated"]),
                         ("SCHEMA_ERROR", False, False))
        self.assertEqual((result["city_health_ok"], result["summary"]["city_health_ok"], result["health_blockers"]),
                         (None, None, []))
        self.assertEqual(result["build_blockers"],
                         ["PIPELINE_NOT_OK", "COVERAGE_NOT_FULL", "COVERAGE_INCOMPLETE", "HEALTH_NOT_EVALUATED"])
        self.assertEqual((result["manual_clearance_errors"], result["traffic_fix_allowed"]), ([], False))

        # 快照完整时，健康问题照旧报出来。
        broken = city()
        for building in broken["buildings"]["buildings"]:
            if "elementary" in building["prefab"].lower():
                building["prefab"] = "EU_OfficeLow01"
        unhealthy = self.audit(broken)
        self.assertEqual((unhealthy["health_evaluated"], unhealthy["city_health_ok"]), (True, False))
        self.assertIn("CITY_HEALTH_NOT_OK", unhealthy["build_blockers"])


if __name__ == "__main__":
    unittest.main()
