"""连续施工的离线测试：沿用执行器的假桥，采集体检和存基准档打桩。"""
from __future__ import annotations

import contextlib
import io
import json
import math
import sys
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import build_campaign as bc  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import plan_clearance  # noqa: E402
import plan_executor as pe  # noqa: E402
import rollback_slots  # noqa: E402
import run_audit  # noqa: E402
import work_order_lock  # noqa: E402
from test_city_plan import sample  # noqa: E402
from test_plan_executor import SLOT, ChangeCity, ExecutorCase, FakeCity, killed, now, setting, xz  # noqa: E402

REAL_BASELINE = bc.Campaign.baseline
REAL_ARCHIVE = bc.Campaign.archive
REAL_REFRESH = bc.Campaign.refresh
BUILD = ("/build/network", "/build/road/connect", "/build/place", "/build/place/shoreline", "/transit/stops/place",
         "/transit/lines/create", "/build/district", "/district/policies/set")


class CampaignCity(FakeCity):
    """游戏时间跟着帧号走；可以点名让某个预演不过。"""

    def __init__(self) -> None:
        super().__init__()
        self.cells = [[x, z, -1, 0] for x in range(4, 960, 8) for z in range(4, 720, 8)]
        self.driving, self.unemployment = 100, 2.0
        self.refuse = lambda path, q: False  # 返回真时这次预演判为 blocked
        self.zoned_at: list[int] = []  # 每次划区时的游戏钟点
        self.session = {"loadGeneration": 1, "sessionGuid": "guid-A"}
        self.saves = [{"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}]

    def open_jobs(self) -> None:
        """商业区里已经有建筑，失业率那条线开始生效。"""
        if "Commercial Low" not in self.zone_names:
            self.zone_names.append("Commercial Low")
        self.cells.append([5000, 5000, self.zone_names.index("Commercial Low"), 1])

    def hour(self) -> int:
        return int(self.frame % 262144 / pe.FRAMES_PER_HOUR)

    def get(self, path: str, q: dict):
        reply = super().get(path, q)
        if path == "/city/overview":
            reply["gameDateTime"] = f"2027-01-{self.frame // 262144 + 1:02d} {self.hour():02d}:00"
        elif path == "/city/vehicles":
            reply["drivingVehicles"] = self.driving
        return reply

    def post(self, path: str, q: dict):
        if path.startswith("/build/preview/") and self.refuse(path, q):
            self.posts.append((path, q))
            return {"verdict": "blocked"}
        if path == "/build/zone":
            self.zoned_at.append(self.hour())
        return super().post(path, q)

    def __call__(self, *, method: str, url: str, **more):
        if "/city/labor" in url:
            return {"status": 200, "body": json.dumps({"unemploymentRate": self.unemployment})}
        return super().__call__(method=method, url=url, **more)


class CampaignCase(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = CampaignCity()
        self.raw = self.dir / "raw_latest.json"
        self.audit_fields: dict = {}
        self.refreshes: list[tuple[int, list | None, int]] = []  # (版本, 登记的干预, 当时发过几次施工请求)
        self.baselines: list[str] = []
        self.archive_frames: list[int] = []
        self.blind = False
        case = self

        def baseline(job, token, order):
            ledger = work_order_lock.ledger_path(case.lock_path)
            ledger.parent.mkdir(exist_ok=True)
            slot = {**{k: order[k] for k in ("save_id", "synthetic", "wo_id", "revision")},
                    "saved_at": case.city.saves[0]["lastModified"], "session_guid": "guid-A"}
            ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: slot}, "pending": None, "history": []}), encoding="utf-8")
            case.baselines.append(order["wo_id"])
            return SLOT

        def refresh(job, revision, interventions=None):
            case.refreshes.append((revision, interventions, len(case.built_requests())))
            return case.collect(job, revision)

        def archive(job, order):
            case.archive_frames.append(case.city.frame)

        for target in (patch.object(bc.Campaign, "baseline", baseline), patch.object(bc.Campaign, "refresh", refresh),
                       patch.object(bc.Campaign, "archive", archive)):
            target.start()
            self.addCleanup(target.stop)

    def audit(self, **fields) -> None:
        super().audit(**{"coverage_scope": "full", "coverage_status": pe.sc.COVERAGE_OK,
                         "coverage_complete": True, "pipeline_ok": True, "identity_ok": True,
                         "needs_user_confirmation": False, **fields})

    @staticmethod
    def without_growth() -> dict:
        plan = sample()
        for phase in plan["phases"]:
            phase["growth_window_hours"] = 0
        return plan

    def collect(self, job, revision: int):
        self.revision = revision
        fields = {"mode": "unlimited", **self.audit_fields}
        if self.blind and not run_audit._manual_file_filled(job.table(revision)):
            fields.update(build_allowed=False, unobservable_blocking=True, pipeline_ok=True,
                          observability=[{"metric": "m", "status": "UNOBSERVABLE_MANUAL_CHECK"}])
        self.audit(**fields)
        snapshot = self.city.snapshot(revision)
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        return snapshot, json.loads(self.summary_path.read_text(encoding="utf-8"))

    def prepare(self, plan: dict | None = None, phases: tuple = (1, 2), **audit) -> None:
        self.phases = list(phases)
        self.write_plan(plan or sample(), phases)
        self.raw.write_text(json.dumps(self.city.snapshot(1), ensure_ascii=False), encoding="utf-8")
        self.audit(**{"mode": "unlimited", **audit})

    def campaign(self, **options) -> dict:
        with contextlib.redirect_stderr(io.StringIO()):
            return bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), self.phases,
                               transport=self.city, **{"without_preview": "市长批准", **options}).run()

    def built_requests(self) -> list:
        return [(path, q) for path, q in self.city.formal() if path in BUILD]

    def sim_runs(self) -> list:
        return [q for path, q in self.city.formal() if path == "/sim/run" and "hours" in q]

    def zoned(self) -> list[str]:
        return [q["zone"] for path, q in self.city.formal() if path == "/build/zone"]

    def steps(self) -> dict[str, dict]:
        return {s["op_id"] if s["op_id"] != "checkpoint" and not s["op_id"].startswith("growth")
                else f"p{no}:{s['op_id']}": s for no in self.phases for s in self.order(no)["steps"]}

    def state(self) -> dict:
        return json.loads((self.dir / "campaign" / "plan-a" / "state.json").read_text(encoding="utf-8"))

    def failures(self) -> list:
        """跳过、延后和核对出问题的；只是没核成的（假桥读不到出力）不在内。"""
        found = json.loads((self.dir / "campaign" / "plan-a" / "failures.json").read_text(encoding="utf-8"))
        return [f for f in found if f["code"] != "UNVERIFIED"]


class WholeRunTests(CampaignCase):
    def test_two_phases_build_then_zone_without_stopping(self):
        self.prepare()
        done = self.campaign()
        self.assertEqual((done["code"], done["ok"], done["skipped"]), ("CAMPAIGN_DONE", True, {}), done)
        self.assertEqual(done["built"], done["steps"])
        # 骨架一次建完：两期的施工请求都在第一次重采之前发出，全在同一版。
        first_revision, interventions, sent_before = self.refreshes[0]
        self.assertEqual((first_revision, sent_before), (2, len(self.built_requests())))
        self.assertEqual([e["type"] for e in interventions], ["road_grade", "facility"])
        sent = {s["result"]["sent_revision"] for s in self.steps().values()
                if s["expect"]["kind"] not in ("zone", "sim", "checkpoint") and "sent_revision" in s["result"]}
        self.assertLessEqual(sent, {1})
        self.assertEqual({r[0] for r in self.refreshes}, {2})  # 划区阶段一直是同一版
        paths = [path for path, _ in self.city.formal()]
        last_build = max(i for i, path in enumerate(paths) if path in BUILD)
        self.assertGreater(paths.index("/sim/run"), last_build)
        runs = [q for path, q in self.city.formal() if path == "/sim/run" and "hours" in q]
        speeds = {(q["speed"], q.get("dismissPopups")) for q in runs[:-1]}
        self.assertEqual(speeds, {("8", "true")})  # 最后一次是开工前在停着，收尾不放开时没有这条
        self.assertEqual(self.zoned(), ["Residential Low", "Commercial Low", "Residential Medium"])
        self.assertFalse(self.city.zoned_at[0] >= 19, self.city.zoned_at)  # 无默认晚间等待
        self.assertEqual(self.baselines, ["plan-a-p1", "plan-a-p2", "plan-a-p1", "plan-a-p2"])
        self.assertTrue(all(self.order(no)["growth_base"]["population"] for no in (1, 2)))
        self.assertFalse(self.lock_path.exists())
        self.assertIs(done["simulation"]["released"], False)  # 开工前就停着
        progress = (self.dir / "campaign" / "plan-a" / "progress.txt").read_text(encoding="utf-8")
        self.assertIn("已建", progress)
        lines = bc.receipt(done)
        self.assertLessEqual(len(lines), 15)
        self.assertIn("unlimited", lines[0])

    def test_running_game_is_released_with_a_stop_frame(self):
        self.prepare()
        # 让假桥到达原生目标帧，不在末段提前 cancel 后冒认归属。
        self.city.speed, self.city.stride = 1, math.ceil(pe.FRAMES_PER_HOUR)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertIs(done["simulation"]["released"], True, done)

    def test_explicit_growth_with_no_native_stop_frame_leaves_simulation_paused(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 1
        self.prepare(plan, (1,))
        self.city.speed, self.city.stride = 1, 100
        post = self.city.post

        def without_target(path, params):
            body = post(path, params)
            if path == "/sim/run" and "hours" in params:
                body.pop("targetFrame", None)
            return body

        self.city.post = without_target
        done = self.campaign()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed),
                         ("CAMPAIGN_DONE", False, 0), done)
        self.assertTrue(self.sim_runs())

    def test_finished_run_started_again_builds_nothing(self):
        self.prepare()
        self.campaign()
        sent = len(self.built_requests()) + len(self.zoned())
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")
        self.assertEqual(len(self.built_requests()) + len(self.zoned()), sent)


    def test_extraction_is_released_with_the_zoning_not_with_the_skeleton(self):
        lot = "Agriculture Area Placeholder - Livestock"
        self.city.placeholders = [{"name": lot, "type": "agriculture", "locked": False, "maxRadius": 500}]
        self.city.extra = {"specialized_areas": {"placeholders": self.city.placeholders, "existingAreas": []}}
        plan = sample()
        plan["prefabs"][lot] = {"building": {"lotMeters": {"width": 32, "depth": 32}}}
        plan["extractions"] = [{"id": "X1", "phase": 1, "type": "agriculture", "variant": lot, "link": "L2", "side": "left",
                                "t": 0.6, "polygon": [[1300, 300], [1500, 300], [1500, 500], [1300, 500]]}]
        self.assertEqual(bc.estimate(plan, [1, 2])["zone_batches"], bc.estimate(sample(), [1, 2])["zone_batches"] + 1)
        self.prepare(plan)
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
        self.assertEqual({self.steps()[op]["state"] for op in ("X1", "X1#area")}, {"ok"})
        paths = [path for path, q in self.city.formal() if "dryRun" not in q]
        first = paths.index("/build/specialized-area")
        self.assertGreater(first, max(i for i, path in enumerate(paths) if path in BUILD))
        self.assertLess(first, paths.index("/sim/run"))  # 开采先放，方案原有推进随后执行
        self.assertEqual(len(self.city.areas), 1)


class SkipTests(CampaignCase):
    def test_a_refused_depot_skips_only_itself_and_the_line(self):
        self.prepare()
        self.city.refuse = lambda path, q: q.get("prefab") == "BusDepot01"
        done = self.campaign()
        self.assertEqual((done["code"], done["ok"]), ("CAMPAIGN_PARTIAL", False), done)
        self.assertIs(done["simulation"]["released"], False)  # 开工前就停着
        self.assertEqual(done["skipped"], {"PREVIEW_BLOCKED": 1, "POSTPONED": 1})
        self.assertEqual({f["op_id"] for f in self.failures()}, {"F5", "T1"})
        unbuilt = {op for op, s in self.steps().items() if s["state"] != "ok"}
        self.assertEqual(unbuilt, {"F5", "T1"})
        self.assertEqual(self.city.lines, [])
        self.assertEqual(len(self.city.stops), 2)

    def test_skipped_steps_are_tried_once_more_and_zoning_goes_on(self):
        self.prepare()
        refused: list[str] = []
        self.city.refuse = lambda path, q: q.get("prefab") == "BusDepot01" and not refused and not refused.append(path)
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], done["built"]), ("CAMPAIGN_DONE", {}, done["steps"]), done)
        self.assertEqual((len(refused), len(self.city.lines), len(self.zoned())), (1, 1, 3))

    def test_one_refused_road_in_a_batch_leaves_the_rest(self):
        self.prepare()
        target = next(s for s in pe._plan_steps(sample(), 1) if s["op_id"] == "L2#1")["params"]
        self.city.steep = {"L2#1"}
        self.city.refuse = lambda path, q: (path.endswith("/road/connect")
                                            and all(float(q[k]) == target[k] for k in ("x1", "z1", "x2", "z2")))
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        roads = {op: s["state"] for op, s in self.steps().items() if s["expect"]["kind"] == "net"}
        codes = {f["op_id"]: f["code"] for f in self.failures() if f["code"] not in ("VERIFY", "POSTPONED")}
        self.assertEqual({op for op, state in roads.items() if state != "ok"}, set(codes))
        self.assertEqual(codes.pop("L2#1"), "PREVIEW_BLOCKED")
        self.assertEqual(set(codes.values()), {"NOT_JOINED"})  # 只有接在它后面的路跟着跳过
        self.assertGreater(sum(state == "ok" for state in roads.values()), 25)
        # 断开后成了孤岛的东片网格记进清单，旁边的分区先不划。
        islands = {f["op_id"] for f in self.failures() if f["code"] == "VERIFY"}
        self.assertTrue(islands and all(op.startswith("G2/") for op in islands), islands)
        self.assertEqual(self.zoned(), ["Residential Low"])
        self.assertEqual({f["op_id"] for f in self.failures() if f["code"] == "POSTPONED"}, {"Z2", "Z3"})
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), self.phases, transport=self.city)
        job.state = self.state()
        step = self.steps()["Z2"]
        self.assertEqual(job.isolated_zones([step], self.city.snapshot(2)), {"Z2"})
        self.city.add_net("Small Road", [(698, 411), (838, 411)])
        self.assertEqual(job.isolated_zones([step], self.city.snapshot(2)), set())

    def test_high_density_without_a_receipt_is_listed_and_others_are_zoned(self):
        plan = sample()
        plan["zones"][1].update(zone="Commercial High", density="high")
        self.prepare(plan)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertEqual(self.zoned(), ["Residential Low", "Residential Medium"])
        self.assertEqual([(f["op_id"], f["code"]) for f in self.failures()], [("Z2", "POSTPONED")])
        self.assertIn("TIA", self.failures()[0]["reason"])



    def test_default_unemployment_conditions_do_not_become_a_construction_gate(self):
        self.prepare(self.without_growth())
        self.city.unemployment = 14.0
        self.city.open_jobs()
        self.audit_fields = {"build_allowed": False, "health_blockers": ["LABOR_WARNING"]}
        initial = self.city.frame
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.city.frame),
                         ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"], initial), done)
        self.assertEqual(done["audit_diagnostics"]["health_blockers"], ["LABOR_WARNING"])


    def test_unemployment_clock_is_not_advanced_artificially(self):
        self.prepare(self.without_growth())
        self.city.unemployment = 35.0
        self.city.open_jobs()
        self.audit_fields = {"build_allowed": False, "health_blockers": ["EMPLOYMENT_RISK"]}
        initial = self.city.frame
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.city.frame),
                         ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"], initial), done)

    def test_unsent_residential_batch_does_not_advance_to_replace_observations(self):
        self.prepare(self.without_growth())
        real = bc.Campaign.run_steps
        blocked = False
        def cut(job, order, slot, base):
            nonlocal blocked
            if order["phase"] == 2 and any(bc._is_housing(s) and base(s) for s in order["steps"]) and not blocked:
                blocked = True
                raise pe.Halt("BRIDGE_READ_FAILED", "路况读取断开")
            return real(job, order, slot, base)
        with patch.object(bc.Campaign, "run_steps", cut):
            before = self.campaign()
        self.assertEqual((before["code"], len(self.zoned()), self.sim_runs()), ("BRIDGE_READ_FAILED", 2, []), before)
        self.city.population += 50000
        self.city.frame += 20000
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)


    def test_approved_population_quota_remains_in_work_order_after_a_restart(self):
        self.prepare(self.without_growth())
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)
        quota = self.order(2)["growth_base"]
        again = self.campaign()
        self.assertEqual((again["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), again)
        self.assertEqual(self.order(2)["growth_base"], quota)



    def test_current_population_growth_does_not_create_an_automatic_wait(self):
        plan = self.without_growth()
        plan["phases"][1]["population_add_max"] = 3000
        self.prepare(plan)
        self.city.unemployment = 14.0
        self.city.open_jobs()
        post = self.city.post
        def sent(path, params):
            if path == "/build/zone" and params["zone"] == "Commercial Low":
                self.city.population += 2200
            return post(path, params)
        self.city.post = sent
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)
        self.assertEqual(self.order(2)["growth_base"]["population"], self.city.population)

    def test_phase_resumption_does_not_automatically_advance_the_game(self):
        self.prepare(self.without_growth())
        real = bc.Campaign.run_steps
        def cut(job, order, slot, base):
            result = real(job, order, slot, base)
            if self.zoned():
                raise pe.Halt("STOP_LINE", "放完第一批就停")
            return result
        with patch.object(bc.Campaign, "run_steps", cut):
            self.assertEqual(self.campaign()["code"], "STOP_LINE")
        self.assertIn("growth_base", self.order(1))
        self.city.population += 50000
        self.city.frame += 20000
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], len(self.zoned()), self.sim_runs()),
                         ("CAMPAIGN_DONE", {}, 3, []), done)

    def test_red_audit_postpones_low_offices_but_not_approved_towers(self):
        self.audit_fields = {"build_allowed": False, "health_blockers": ["EDUCATION_CAPACITY_OVERFLOW"]}
        plan = sample()
        first, second = plan["zones"][:2]
        plan["zones"] = [{**first, "id": "ZT", "zone": "Office High", "density": "high"},
                         {**second, "id": "ZL", "zone": "Office Low", "density": "low"}]
        self.prepare(plan)
        done = self.campaign()
        self.assertEqual(self.zoned(), ["Office High"], done)

    def test_unemployment_is_ignored_before_any_job_zone_is_built(self):
        self.prepare()
        self.city.unemployment = 14.0
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], len(self.zoned())), ("CAMPAIGN_DONE", {}, 3), done)


class CampaignChangeCity(CampaignCity, ChangeCity):
    pass


class SettingsTests(CampaignCase):
    def test_settings_run_at_the_end_of_each_phase_and_are_registered(self):
        self.city = CampaignChangeCity()
        self.prepare({**sample(), "settings": [setting("S1", "tax", "Office", 12), setting("S2", "budget", "Electricity", 110, phase=2)]})
        with patch.object(bc.record_metrics, "DEMO", self.dir / "timeseries.jsonl"):
            done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], self.city.taxes["Office"]), ("CAMPAIGN_DONE", {}, 12), done)
        paths = [path for path, _ in self.city.formal()]
        zoned = [i for i, path in enumerate(paths) if path == "/build/zone"]
        tax, budget = paths.index("/city/taxes/set"), paths.index("/city/service-budgets/set")
        self.assertTrue(zoned[0] < tax < zoned[-1] < budget, paths)  # 一期划完才调税，二期划完才调预算
        recorded = [e for _, events, _ in self.refreshes for e in events or [] if e["type"] == "tax_fare"]
        self.assertEqual(recorded, [{"type": "tax_fare", "name": "tax Office 10→12"}])
        self.assertNotIn("interventions", done)
        kinds = bc.estimate(city_plan.load_plan(self.plan_path), [1, 2])["kinds"]
        self.assertEqual(kinds["setting"], 2)


    LAST = [setting("S1", "tax", "Office", 12, phase=2)]
    MADE = {"type": "tax_fare", "name": "tax Office 10→12"}

    def registered(self) -> list:
        return [e for _, events, _ in self.refreshes for e in events or [] if e["type"] == "tax_fare"]

    def test_a_tax_change_in_the_last_phase_is_registered_before_finishing(self):
        self.city = CampaignChangeCity()
        self.prepare({**sample(), "settings": self.LAST})
        with patch.object(bc.record_metrics, "DEMO", self.dir / "timeseries.jsonl"):
            done = self.campaign()
        self.assertEqual((done["code"], self.city.taxes["Office"], self.registered()), ("CAMPAIGN_DONE", 12, [self.MADE]), done)
        self.assertNotIn("interventions", self.state())
        self.assertNotIn("干预", "\n".join(bc.receipt(done)))

    def test_a_stop_before_registration_gives_the_command_and_never_registers_twice(self):
        for by_hand in (True, False):
            with self.subTest(by_hand=by_hand):
                self.setUp()
                self.city = CampaignChangeCity()
                self.prepare({**sample(), "settings": self.LAST})
                metrics = self.dir / "timeseries.jsonl"
                row = {"t": "2026-01", "frame": 0, "save_id": "sample-plan-save", "synthetic": True,
                       "interventions": [{**self.MADE, "t": "2026-01", "frame": 0}]}  # 更早的一次同名调整不算登记过
                metrics.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
                real = bc.Campaign.refresh

                def fails(job, revision, interventions=None):
                    if any(e["type"] == "tax_fare" for e in interventions or []):
                        raise pe.Halt("CAPTURE_INCOMPLETE", "采集断了")
                    return real(job, revision, interventions)

                with patch.object(bc.record_metrics, "DEMO", metrics):
                    with patch.object(bc.Campaign, "refresh", fails):
                        stopped = self.campaign()
                    text = "\n".join(bc.receipt(stopped))
                    self.assertEqual(stopped["code"], "CAPTURE_INCOMPLETE", stopped)
                    self.assertIn("还没进时序", text)
                    self.assertIn('capture_snapshot.py --save-id "sample-plan-save"', text)
                    self.assertIn('--intervention "tax_fare:tax Office 10→12"', text)
                    if by_hand:  # 照回执的命令登记
                        later = {**row, "t": "2027-01", "frame": self.city.frame,
                                 "interventions": [{**self.MADE, "t": "2027-01", "frame": self.city.frame}]}
                        metrics.write_text(json.dumps(later, ensure_ascii=False) + "\n", encoding="utf-8")
                    done = self.campaign()
                self.assertEqual((done["code"], self.registered()), ("CAMPAIGN_DONE", [] if by_hand else [self.MADE]), done)
                self.assertNotIn("interventions", self.state())

    def test_a_cooling_setting_is_reported_and_sent_on_a_later_run(self):
        self.city = CampaignChangeCity()
        self.prepare({**sample(), "settings": [setting("S1", "tax", "Office", 12)]})
        metrics = self.dir / "timeseries.jsonl"
        def changed_in(month: str) -> None:  # 一期划完区是第 4 天（2027-04）；改干预时间来模拟冷却期满
            metrics.write_text(json.dumps({"t": month, "save_id": "sample-plan-save", "synthetic": True,
                                           "interventions": [{"type": "tax_fare", "name": "住宅税", "t": month}]}),
                               encoding="utf-8")

        changed_in("2027-03")
        with patch.object(bc.record_metrics, "DEMO", metrics):
            done = self.campaign()
            self.assertEqual((done["code"], done["skipped"], self.city.taxes["Office"]),
                             ("CAMPAIGN_PARTIAL", {"IN_COOLDOWN": 1}, 10), done)
            self.assertIn("冷却期跳过的设置没有发", "\n".join(bc.receipt(done)))
            changed_in("2026-10")
            again = self.campaign()
        self.assertEqual((again["code"], again["skipped"], self.city.taxes["Office"]), ("CAMPAIGN_DONE", {}, 12), again)

    def test_receipt_never_cuts_an_intervention_in_half(self):
        made = [f"tax_fare:resource_tax Resource{i} 10→12" for i in range(14)]
        done = {"code": "CAMPAIGN_DONE", "reason": "", "simulation": {"released": True}, "built": 1, "steps": 1, "stage": "zoning",
                "revision": 2, "skipped": {}, "failures": str(self.dir / "home" / "failures.json"), "pinned_slot": None,
                "unverified": 0, "demolished": {}, "interventions": made}
        lines = bc.receipt(done)
        [line] = [line for line in lines if "干预" in line]
        self.assertIn(f"共 14 条，全文见 {self.dir / 'home' / 'state.json'}", line)
        self.assertLessEqual(len(lines), 15)
        self.assertIn(made[0], "\n".join(bc.receipt({**done, "interventions": made[:1]})))


class StopTests(CampaignCase):
    def test_unsettled_send_is_a_real_stop(self):
        self.prepare()
        self.city.speed, self.city.stride = 1, 100

        def lost(build):
            self.city.busy = True
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
        self.city.next = [lost]
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "STEP_UNKNOWN", stopped)
        self.assertEqual(len(self.built_requests()), 1)
        self.assertIs(stopped["simulation"]["released"], False)
        self.assertEqual(self.city.speed, 0)
        self.assertFalse(self.lock_path.exists())

    def test_stop_line_holds_only_the_plot_with_the_deadlock(self):
        self.prepare(self.without_growth())
        self.city.speed, self.city.stride = 1, 100
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"position": xz(200, 200)}]}]
        stopped = self.campaign()
        self.assertEqual((stopped["code"], stopped["skipped"], self.zoned()),
                         ("CAMPAIGN_PARTIAL", {"STOP_LINE": 1}, ["Commercial Low", "Residential Medium"]), stopped)
        self.assertEqual((self.steps()["Z1"]["state"], self.steps()["Z1"]["attempts"]), ("pending", 0))

    def test_time_moving_between_phases_is_a_real_stop(self):
        self.prepare()
        real = bc.Campaign.compile

        def moved(job, phase, snapshot, revision):
            if phase == 2:
                self.city.frame += 5000
            return real(job, phase, snapshot, revision)
        with patch.object(bc.Campaign, "compile", moved):
            stopped = self.campaign()
        self.assertEqual(stopped["code"], "SIM_ADVANCED", stopped)
        self.assertEqual({step["state"] for step in self.order(2)["steps"]}, {"pending"})

    def test_older_save_loaded_after_a_stop(self):
        self.prepare()
        self.city.deadlocks = 1
        self.campaign()
        sent = len(self.built_requests())
        self.city.deadlocks, self.city.frame = 0, 500
        stopped = self.campaign()
        self.assertEqual((stopped["code"], len(self.built_requests())), ("SAVE_ROLLED_BACK", sent), stopped)

    def test_finite_city_does_not_take_this_path(self):
        self.prepare(mode="finite")
        refused = self.campaign()
        self.assertEqual(refused["code"], "FINITE_MODE", refused)
        self.assertEqual(self.city.posts, [])
        self.assertFalse((self.dir / "work-orders").exists() or self.lock_path.exists())


    def test_unrelated_red_light_is_diagnostic_and_invalid_capture_still_stops(self):
        fields = {"build_allowed": False, "gap_fill_allowed": False,
                  "health_blockers": ["FORECAST_BREACHED"], "unobservable_blocking": True}
        self.prepare(self.small_plan(), (1,), coverage_complete=False, **fields)
        refused = self.campaign()
        self.assertEqual((refused["code"], self.city.posts), ("AUDIT_BLOCKED", []), refused)
        self.audit_fields = fields
        self.audit(mode="unlimited", **fields)
        done = self.campaign()
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", 2), done)
        self.assertIn("FORECAST_BREACHED", done["audit_diagnostics"]["health_blockers"])
        self.assertIs(done["audit_diagnostics"]["build_allowed"], False)

    def test_red_light_with_approval_builds_in_a_batch(self):
        self.audit_fields = {"build_allowed": False, "traffic_fix_allowed": True, "traffic_fix": [{"key": "K"}]}
        self.prepare(self.small_plan(), (1,), **self.audit_fields)
        approval = {"save_id": "sample-plan-save", "revision": 1, "approved_by": "市长", "evidence": "聊天记录",
                    "codes": ["K"], "steps": ["L1", "L2"]}
        done = self.campaign(gap_approval=approval)
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", 2), done)
        self.assertEqual([path for path, _ in self.built_requests()], ["/build/network"])


    def test_default_absolute_vehicle_count_does_not_hold_approved_zones(self):
        self.prepare(self.without_growth())
        self.city.driving = 1525
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)


class ResumeTests(CampaignCase):
    def test_killed_after_the_bridge_built_goes_on_without_rebuilding(self):
        self.prepare()
        self.city.next = [killed(True)]
        with self.assertRaises(KeyboardInterrupt):
            self.campaign()
        self.assertFalse(self.lock_path.exists())
        done = self.campaign()
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", done["steps"]), done)
        segments = [s["id"] for path, q in self.city.formal() if path == "/build/network" for s in q["segments"]]
        self.assertEqual(len(segments), len(set(segments)))

    def test_killed_while_zoning_goes_on_without_zoning_twice(self):
        self.prepare()
        post, died = self.city.post, []

        def dies_after_first_zone(path: str, q: dict):
            reply = post(path, q)
            if path == "/build/zone" and not died:
                died.append(path)
                raise KeyboardInterrupt
            return reply
        self.city.post = dies_after_first_zone
        with self.assertRaises(KeyboardInterrupt):
            self.campaign()
        sent = len(self.built_requests())
        done = self.campaign()
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", done["steps"]), done)
        self.assertEqual(self.zoned(), ["Residential Low", "Commercial Low", "Residential Medium"])
        self.assertEqual(len(self.built_requests()), sent)

    def test_own_leftover_lock_is_reclaimed_and_others_are_not(self):
        self.prepare()
        self.city.deadlocks = 1
        self.campaign()
        who = {"save_id": "sample-plan-save", "run_id": "x", "wo_id": "other", "synthetic": True, "revision": 1}
        other = work_order_lock.acquire(**who, lock_path=self.lock_path)
        posts = len(self.city.posts)
        busy = self.campaign()
        self.assertEqual((busy["code"], len(self.city.posts)), ("LOCK_BUSY", posts), busy)
        self.assertEqual(work_order_lock.read_lock(self.lock_path)["token"], other["token"])
        work_order_lock.release(other["token"], lock_path=self.lock_path)
        work_order_lock.acquire(**who, token=self.state()["lock_token"], lock_path=self.lock_path)  # 进程被杀后留下的
        self.city.deadlocks = 0
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")


    def test_manual_check_is_preserved_as_diagnostic_without_a_wait(self):
        self.prepare(self.without_growth())
        self.blind = True
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.sim_runs()),
                         ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"], []), done)
        self.assertTrue(done["audit_diagnostics"]["unobservable_blocking"])
        self.assertFalse((self.dir / "plans" / "plan-a-manual-check-rev2.json").exists())


class SavingCity(CampaignCity):
    """能存档的假桥，给 rollback_slots.py 的真实流程用。"""

    def __init__(self) -> None:
        super().__init__()
        self.saves, self.last_save, self.saved = [], None, []

    def get(self, path: str, q: dict):
        if path == "/game/saves":
            return {"saves": self.saves}
        reply = super().get(path, q)
        if path == "/state":
            reply["session"] = {"loadGeneration": 1, "sessionGuid": "guid-A", "options": {}, "lastSave": self.last_save}
        return reply

    def post(self, path: str, q: dict):
        if path != "/game/save":
            return super().post(path, q)
        name, self.saved = q["name"], [*self.saved, q["name"]]
        self.saves = [s for s in self.saves if s["name"] != name] + [{
            "name": name, "local": True, "valid": True, "sessionGuid": "guid-A", "cityName": "新港",
            "lastModified": now(days=len(self.saved) / 1000)}]
        self.last_save = {"name": name, "status": "completed", "startedAt": f"t{len(self.saved)}", "frameIndex": self.frame}
        return {"saving": True}


class RealBaselineTests(CampaignCase):
    @patch.object(bc.pe, "FACILITIES_PER_SAVE", 5)
    def test_completed_six_facility_phase_does_not_save_an_empty_second_baseline(self):
        self.city = SavingCity()
        seen = self.dir / "demo" / "snapshot" / "raw_cap.json"
        seen.parent.mkdir(parents=True)
        seen.write_text(json.dumps({"save_id": "sample-plan-save", "synthetic": True, "revision": "1",
                                    "state": {"cityName": "新港", "session": {"sessionGuid": "guid-A"}}}), encoding="utf-8")
        plan = self.small_plan()
        plan["facilities"] = [
            {"id": f"H{i}", "phase": 1, "service": "electricity", "prefab": "WindTurbine01",
             "place": "free", "x": 80 + 96 * i, "z": -170, "rotation": 0}
            for i in range(6)
        ]
        self.prepare(plan, (1,))
        with patch.object(bc.Campaign, "baseline", REAL_BASELINE), patch.object(bc.Campaign, "archive", REAL_ARCHIVE):
            done = self.campaign()
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", 8), done)
        self.assertEqual(len([q for path, q in self.city.formal() if path == "/build/place"]), 6)
        self.assertEqual(len(self.city.saved), 3, self.city.saved)
        self.assertTrue(self.city.saved[0].startswith("pre_wo_slot_"), self.city.saved)
        self.assertEqual(self.city.saved[1:], [item["name"] for item in done["archives"]])
        self.assertEqual(len(work_order_lock.read_ledger(work_order_lock.ledger_path(self.lock_path))["slots"]), 1)

    @patch.object(bc.pe, "FACILITIES_PER_SAVE", 5)
    def test_six_confirmed_facilities_save_at_five_and_tail_under_one_baseline(self):
        plan = self.small_plan()
        # 不同实际场址；一个原生拒绝不能计入五座。
        plan["facilities"] = [
            {"id": f"H{i}", "phase": 1, "service": "electricity", "prefab": "WindTurbine01",
             "place": "free", "x": 80 + 96 * i, "z": -170, "rotation": 0}
            for i in range(7)
        ]
        self.prepare(plan, (1,))
        self.city.refuse = lambda path, q: path == "/build/preview/place" and float(q.get("x", 0)) == 272
        events = []
        def archived(job, order):
            count = sum(path == "/build/place" for path, _ in self.city.formal())
            if count:
                events.append((count, len(self.baselines), job.bridge.token))
        with patch.object(bc.Campaign, "archive", archived):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertEqual([count for count, _, _ in events], [5, 6])
        self.assertEqual([saves for _, saves, _ in events], [1, 1])
        self.assertEqual(len({token for _, _, token in events}), 1)

    def test_baselines_are_registered_per_phase_and_the_first_is_released_at_the_end(self):
        self.city = SavingCity()
        seen = self.dir / "demo" / "snapshot" / "raw_cap.json"  # 第一次绑定城市要有采集能证明
        seen.parent.mkdir(parents=True)
        seen.write_text(json.dumps({"save_id": "sample-plan-save", "synthetic": True, "revision": "1",
                                    "state": {"cityName": "新港", "session": {"sessionGuid": "guid-A"}}}), encoding="utf-8")
        self.prepare()
        with patch.object(bc.Campaign, "baseline", REAL_BASELINE), patch.object(bc.Campaign, "archive", REAL_ARCHIVE):
            done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], done["pinned_slot"]), ("CAMPAIGN_DONE", {}, None), done)
        self.assertEqual(len([name for name in self.city.saved if name.startswith("pre_wo_slot_")]), 4)
        archives = [name for name in self.city.saved if name.startswith("post-wo-")]
        self.assertEqual(archives, [entry["name"] for entry in done["archives"]])
        self.assertGreater(len(archives), 1)
        self.assertEqual(self.city.saved.count(self.city.saved[0]), 1)  # 开工前那一槽整场没被覆盖
        slots = work_order_lock.read_ledger(work_order_lock.ledger_path(self.lock_path))["slots"]
        self.assertEqual({(s["wo_id"], s["revision"]) for s in slots.values()},
                         {(f"plan-a-p{no}", rev) for no in (1, 2) for rev in (1, 2)})
        self.assertEqual({s["pinned_by"] for s in slots.values()}, {None})


class RefreshTests(CampaignCase):
    def test_capture_audit_and_blank_check_table_fit_the_real_scripts(self):
        self.prepare()
        snapshot = json.loads((Path(__file__).parent / "fixtures" / "source_aligned_sample.json").read_text(encoding="utf-8"))
        snapshot.update(save_id="sample-plan-save", run_id="r", synthetic=False, revision="3")
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), [1, 2], transport=self.city)
        job.state = {"save_id": "sample-plan-save", "synthetic": False}
        # 时序默认读真城市的那份，身份对不上就跑不完
        audit = partial(run_audit.run, timeseries=self.dir / "timeseries.jsonl")
        with patch.object(bc.Campaign, "refresh", REAL_REFRESH), patch.object(bc.run_audit, "run", audit), \
                patch.object(bc.capture_snapshot, "capture", autospec=True, return_value=(snapshot, {"ok": True})) as capture, \
                patch.object(bc.record_metrics, "record", autospec=True) as record:
            _, summary = job.refresh(3, [{"type": "road_grade", "name": "x"}])
        self.assertEqual(capture.call_args.kwargs["revision"], "3")
        self.assertEqual(record.call_args.kwargs["interventions"][0]["type"], "road_grade")
        written = json.loads(self.summary_path.read_text(encoding="utf-8"))
        self.assertEqual((written["save_id"], str(written["revision"]), written["audit_scope"]), ("sample-plan-save", "3", "full"))
        self.assertTrue(summary["unobservable_blocking"])
        job.audit_diagnostics(summary)
        self.assertTrue(job.state["audit_diagnostics"]["unobservable_blocking"])
        self.assertFalse(job.table(3).exists())


    def test_too_little_land_found_by_the_audit_reaches_the_progress_and_receipt(self):
        self.prepare()
        told = "地放得太少。只放缺地的这几类"

        def refresh(job, revision, interventions=None):
            job.state["zoning_land"] = None
            with patch.object(bc.capture_snapshot, "capture", return_value=({}, {"ok": True})), \
                    patch.object(bc.capture_snapshot, "write_snapshot"), patch.object(bc.record_metrics, "record"), \
                    patch.object(bc.run_audit, "run", return_value={"zoning_land": {"message": "地放得太少", "advice": "只放缺地的这几类"}}):
                REAL_REFRESH(job, revision)
            return self.collect(job, revision)

        with patch.object(bc.Campaign, "refresh", refresh):
            done = self.campaign()
        self.assertIn(f"这批放完。放地前体检：{told}", (self.dir / "campaign" / "plan-a" / "progress.txt").read_text(encoding="utf-8"))
        lines = bc.receipt(done)
        self.assertLessEqual(len(lines), 15)
        self.assertIn(f"末次体检：{told}", lines[-1])

    def test_a_registered_intervention_is_dropped_even_if_the_audit_then_fails(self):
        self.prepare()
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), [1, 2], transport=self.city)
        job.state = {"save_id": "sample-plan-save", "synthetic": False, "interventions": ["tax_fare:x"], "interventions_from": 1}
        with patch.object(bc.Campaign, "refresh", REAL_REFRESH), patch.object(bc.run_audit, "run", side_effect=OSError("盘满")), \
                patch.object(bc.capture_snapshot, "capture", autospec=True, return_value=({}, {"ok": True})), \
                patch.object(bc.capture_snapshot, "write_snapshot", autospec=True), \
                patch.object(bc.record_metrics, "record", autospec=True), self.assertRaises(OSError):
            job.refresh(3, [{"type": "tax_fare", "name": "x"}])
        self.assertNotIn("interventions", job.state)  # 已经写进时序，不能再登记一遍


class BlockedBeforeSettleTests(CampaignCase):
    """这两种情形下不能推进模拟。"""

    def test_half_built_expressway_group_stops_before_any_simulation(self):
        plan = self.small_plan()
        for link, prefab in zip(plan["links"], ("Highway Oneway - 2 lanes", "Highway Oneway - 1 lane")):
            link["prefab"] = prefab
            plan["prefabs"][prefab] = {"network": {"width": 16, "maxSlope": 0.2}}
        self.prepare(plan, (1,))
        self.city.steep = {"L2#1"}
        second = pe._plan_steps(plan, 1)[1]["params"]
        self.city.refuse = lambda path, q: path.endswith("/road/connect") and float(q["x2"]) == second["x2"]
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "GROUP_INCOMPLETE", stopped)
        self.assertEqual((len(self.city.nets), [p for p, _ in self.city.formal() if p == "/sim/run"]), (1, []))
        self.assertIs(stopped["simulation"]["released"], False)

    def test_cut_road_not_rejoined_stops_before_any_simulation(self):
        self.city.has_network = False
        self.prepare(self.small_plan(), (1,))
        self.city.add_net("Highway Oneway - 2 lanes", [(2000, -200), (2000, 200)])
        road = self.city.nets[-1]
        self.city.preview = {"verdict": "pass", "result": {"deletedCount": 1, "deleted": [
            {**road["road"], "prefab": road["prefab"], "position": xz(2000, 0), "building": False}]}}
        post = self.city.post

        def cuts(path: str, q: dict):
            reply = post(path, q)
            if path == "/build/road/connect":
                self.city.nets = [net for net in self.city.nets if net is not road]
            return reply
        self.city.post = cuts
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "RESTORE_PENDING", stopped)
        self.assertEqual(len(self.built_requests()), 2)  # 骨架照常建完，结算时停
        self.assertEqual([p for p, _ in self.city.formal() if p == "/sim/run"], [])


class CapTests(CampaignCase):
    def test_population_cap_halts_growth_after_the_first_batch(self):
        self.prepare()
        post = self.city.post

        def zoned(path: str, q: dict):
            if path == "/build/zone":
                self.city.population += 2500  # 第 1 期上限 3000 的 80% 是 2400
            return post(path, q)
        self.city.post = zoned
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "STOP_LINE", stopped)
        self.assertEqual(self.zoned(), ["Residential Low"])
        self.assertIs(stopped["simulation"]["released"], False)


class ReviewTests(CampaignCase):
    def test_one_line_per_step_in_the_failure_list(self):
        self.prepare()
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), [1, 2], transport=self.city)
        job.state = {"postponed": {"F4": "须认定"}, "findings": {"F4": "没接上"}}
        self.assertEqual([(f["op_id"], f["code"]) for f in job.failures()], [("F4", "POSTPONED")])
        self.assertIn("没接上", job.failures()[0]["reason"])

    def test_facility_needing_a_tia_decision_is_left_to_a_person(self):
        plan = sample()
        plan["prefabs"]["ElementarySchool01"]["service"]["educationLevel"] = 4
        self.prepare(plan)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertEqual([(f["op_id"], f["code"]) for f in self.failures()], [("F4", "POSTPONED")])
        self.assertNotIn("ElementarySchool01", [b["prefab"] for b in self.city.buildings])


class RailCity(CampaignCity):
    """放下地铁站就有地铁站台；车站和车辆段自带一段轨道。"""

    def __init__(self) -> None:
        super().__init__()
        self.station_tracks = {"SubwayStation01": (100, -20), "SubwayYard01": (80, 0)}

    def laid_tracks(self) -> int:
        """方案铺的轨道，车站自带的不算。"""
        return sum(net["prefab"] == "Twoway Subway Track" and not net["partOfBuilding"] for net in self.nets)

    def build(self, path: str, q: dict):
        if q.get("prefab") == "SubwayStation01":
            self.stops.append({"type": "metro", "position": xz(float(q["x"]), float(q["z"]))})
        return super().build(path, q)


class RailTests(CampaignCase):
    """三座地铁站、一座车辆段、一条线；站台两头各伸出 100 m，轨道停在伸出的端头上，S1–S2 之间分两段。"""

    def setUp(self) -> None:
        super().setUp()
        self.city = RailCity()
        runs = patch.object(consultation.agent_runs, "read", lambda agent_id, home=None: ("transit-rail-agent", [(json.dumps(
            {"file_path": "plans/plan-a.parts/transit-rail-agent.json", "content": "{}"}), "")]))
        runs.start()
        self.addCleanup(runs.stop)

    def rail_plan(self) -> dict:
        plan = self.small_plan()
        box = lambda x, y, z: {"building": {"lotMeters": {"width": x, "depth": z}}, "geometry": {"size": {"x": x, "y": y, "z": z}}, "service": {}}
        plan["prefabs"].update({"SubwayStation01": box(24, 5, 16), "SubwayYard01": box(160, 8, 80), "Twoway Subway Track": {
            "type": "TrackPrefab", "network": {"width": 8, "maxSlope": 0.2, "layers": "SubwayTrack"}}})
        plan["nodes"] = [{"id": name, "x": x, "z": z, "elev": elev} for name, x, z, elev in (
            ("N1", -600, 0, 0), ("N2", 600, 0, 0), ("N3", 1800, 0, 0), ("A0", -220, -60, 0), ("A1", -100, 24, -20), ("B0", 100, 24, -20),
            ("BM", 300, 24, -20), ("B1", 500, 24, -20), ("C0", 700, 24, -20), ("C1", 1100, 24, -20))]
        plan["links"] += [{"id": name, "phase": 1, "net": "track", "prefab": "Twoway Subway Track", "from": a, "to": b}
                          for name, a, b in (("TD", "A0", "A1"), ("T1", "B0", "BM"), ("T2", "BM", "B1"), ("T3", "C0", "C1"))]
        plan["facilities"] = [{"id": name, "phase": 1, "service": service, "prefab": prefab, "place": "free", "x": x, "z": z, "rotation": 180}
                              for name, x, z, prefab, service in (
                                  ("S1", 0, 24, "SubwayStation01", "subway_station"), ("S2", 600, 24, "SubwayStation01", "subway_station"),
                                  ("S3", 1200, 24, "SubwayStation01", "subway_station"), ("D", -300, -60, "SubwayYard01", "subway_depot"))]
        plan["transit"] = [{"id": "M", "phase": 1, "type": "metro", "stops": ["S1", "S2", "S3"], "depot": "D"}]
        return plan

    def rule(self, plan: dict, *ids: str, **fields) -> None:
        facilities = {f["id"]: f for f in plan["facilities"]}
        rows = [{"facility": i, "agent": "transit-rail-agent", "agent_id": "a1", "result": "NOT_APPLICABLE", "basis": "普通中间站",
                 "date": "2026-01-02T10:00:00", "facility_sha256": consultation.facility_digest(plan, facilities[i]), **fields} for i in ids]
        file = self.plan_path.with_name("plan-a.consultation.json")
        record = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {"tia": []}
        file.write_text(json.dumps({"tia": record["tia"] + rows}, ensure_ascii=False), encoding="utf-8")

    def laid(self) -> set[str]:
        return {op for op, s in self.steps().items() if s["state"] == "ok" and op[0] in "TSMD"}

    def reasons(self) -> dict[str, str]:
        return {f["op_id"]: f["reason"] for f in self.failures()}

    def test_registered_stations_are_built_before_their_track_and_the_line(self):
        plan = self.rail_plan()
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2", "S3")
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
        sent = [name for path, q in self.city.formal() if path in BUILD
                for name in ([s["prefab"] for s in q["segments"]] if "segments" in q else [q.get("prefab") or q.get("type")]) if "Road" not in str(name)]
        self.assertEqual([k for k in sent if k], ["SubwayStation01"] * 3 + ["SubwayYard01"] + ["Twoway Subway Track"] * 4 + ["metro"])
        self.assertEqual({f["op_id"] for f in self.failures() if f["code"] == "TIA_CLEARED"}, {"S1", "S2", "S3"})
        self.assertIn("普通中间站（派单 a1，2026-01-02）", self.reasons()["S1"])
        self.assertIn("按登记放行 3 座（S1、S2、S3）", "\n".join(bc.receipt(done)))

    def test_track_and_line_wait_for_an_unregistered_station_and_go_on_once_it_stands(self):
        plan = self.rail_plan()
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2")
        self.rule(plan, "S3", result="APPLICABLE")
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_PARTIAL", {"POSTPONED": 3}), done)
        self.assertEqual(self.laid(), {"S1", "S2", "D", "TD#1", "T1#1", "T2#1"})  # 只有碰到 S3 的那一段不铺
        self.assertIn("回执", self.reasons()["S3"])
        self.assertTrue(all("S3" in self.reasons()[op] for op in ("T3#1", "M")), self.reasons())
        self.assertIn("还推迟 1 座（S3：", "\n".join(bc.receipt(done)))
        self.rule(plan, "S3", date="2026-01-03T10:00:00")  # 后来重新认定不适用
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
        self.assertEqual(self.city.laid_tracks(), 4)

    def test_track_is_laid_in_one_batch_and_falls_back_piece_by_piece(self):
        """实机：逐段接着铺会和刚铺的那段并成一段而被拒，14 段一次铺成。接不上的那一段退回单独铺。"""
        for name, loose in (("一次铺成", set()), ("有一头没接上", {"T2#1"})):
            with self.subTest(name):
                self.setUp()
                plan = self.rail_plan()
                self.prepare(plan, (1,))
                self.rule(plan, "S1", "S2", "S3")
                self.city.unjoined = loose
                done = self.campaign()
                self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
                batches = [[s["id"] for s in q["segments"]] for path, q in self.city.formal() if path == "/build/network"]
                tracks = [batch for batch in batches if any(op[0] == "T" for op in batch)]
                if loose:
                    self.assertNotIn("T2#1", sum(tracks, []))
                else:
                    self.assertEqual(tracks, [["TD#1", "T1#1", "T2#1", "T3#1"]])  # 也不和道路混在一批
                self.assertEqual(self.city.laid_tracks(), 4)

    def test_a_station_no_line_stops_at_still_needs_its_ruling(self):
        """实机：线路先不停的站从停站表去掉，设施还留在本期，没有回执也被连着建了出来。"""
        plan = self.rail_plan()
        plan["transit"][0]["stops"] = ["S1", "S2"]
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2")
        for name in ("登记为要做", "没登记"):
            with self.subTest(name):
                done = self.campaign()
                self.assertNotIn("S3", self.laid(), done)
                self.assertEqual(list(done["tia_waiting"]), ["S3"])
                self.rule(plan, "S3", result="APPLICABLE")
        self.rule(plan, "S3", date="2026-01-03T10:00:00")  # 认定不适用以后才建
        self.assertIn("S3", (self.campaign(), self.laid())[1])
        # 建成以后又认定要做的，不悄悄略过。
        self.rule(plan, "S3", result="APPLICABLE", date="2026-01-04T10:00:00")
        done = self.campaign()
        self.assertEqual((list(done["tia_built"]), done["tia_waiting"]), (["S3"], {}))
        self.assertIn("登记没放行、已经建成 1 座", "\n".join(bc.receipt(done)))

    def test_track_waits_when_the_station_is_refused_in_the_same_pass(self):
        plan = self.rail_plan()
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2", "S3")
        self.city.refuse = lambda path, q: q.get("prefab") == "SubwayStation01" and float(q["x"]) == 0
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_PARTIAL", {"PREVIEW_BLOCKED": 1, "POSTPONED": 4}), done)
        self.assertEqual(self.laid(), {"S2", "S3", "D", "T3#1"})  # 中间断开的两段一起等，去车辆段的联络线也等
        self.assertIn("S1", self.reasons()["T2#1"])
        self.assertGreater(sum(q.get("prefab") == "Small Road" for _, q in self.city.formal())
                           + sum(path == "/build/network" for path, _ in self.city.formal()), 0)  # 道路照修
        self.city.refuse = lambda path, q: False
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")

    def test_a_station_built_by_hand_lets_the_track_go_on(self):
        plan = self.rail_plan()
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2")
        self.assertEqual(self.campaign()["skipped"], {"POSTPONED": 3})
        file = self.dir / "work-orders" / "plan-a-p1.json"
        order = json.loads(file.read_text(encoding="utf-8"))
        at = next(s for s in order["steps"] if s["op_id"] == "S3")["params"]
        self.city.build("/build/place", {k: str(v) for k, v in at.items()})
        next(s for s in order["steps"] if s["op_id"] == "S3")["state"] = "ok"  # plan_executor.py 单独建成后的工单
        file.write_text(json.dumps(order), encoding="utf-8")
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)

    def test_a_track_and_line_gone_from_the_revised_plan_do_not_break_the_ending(self):
        plan = self.rail_plan()
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S2")
        self.assertEqual(self.campaign()["skipped"], {"POSTPONED": 3})
        plan["links"][-1]["id"] = "T3b"
        plan["transit"][0]["id"] = "M2"
        self.write_plan(plan, (1,))
        self.city.speed, self.city.stride, self.blind = 1, 100, True
        done = self.campaign()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("CAMPAIGN_PARTIAL", True), done)
        self.assertTrue(done["audit_diagnostics"]["unobservable_blocking"])

    def test_track_phased_before_its_station_is_laid_in_the_same_run(self):
        plan = self.rail_plan()
        next(f for f in plan["facilities"] if f["id"] == "S3")["phase"] = 2
        plan["transit"][0]["phase"] = 2
        self.prepare(plan, (1, 2))
        self.rule(plan, "S1", "S2")
        self.assertEqual(self.campaign()["skipped"], {"POSTPONED": 3})
        self.rule(plan, "S3")
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
        self.assertEqual(self.state()["done"].count(1), 1)

    def test_track_running_through_a_station_waits_for_it(self):
        plan = self.rail_plan()
        plan["links"] = [link for link in plan["links"] if link["id"] not in ("T1", "T2", "T3")] + [
            {**plan["links"][-1], "id": "T", "from": "B0", "to": "C1"}]
        self.prepare(plan, (1,))
        self.rule(plan, "S1", "S3")
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_PARTIAL")
        self.assertEqual(self.laid(), {"S1", "S3", "D", "TD#1"})
        self.assertIn("S2", self.reasons()["T#1"])
        # 别的线停在 S2 的站台在另一层，这条从它底下过，不用等。
        plan["nodes"] += [{"id": "P0", "x": 600, "z": 32, "elev": -10}, {"id": "P1", "x": 600, "z": 300, "elev": -10}]
        plan["links"].append({**plan["links"][-1], "id": "P", "from": "P0", "to": "P1"})
        pieces, _, _, sites = city_plan.layout(plan)
        touching = plan_clearance.track_ends(plan, [p for p in pieces if p.net == "track"], sites)[1]
        self.assertEqual((touching["T#1"], touching["P#1"]), ({"S1", "S3"}, {"S2"}))

    def test_track_ends_belong_to_the_station_they_face(self):
        """旁边别的线的站离得更近也不认；从车辆段底下深处过的不算接它；同名不同层的不相接。"""
        plan = self.rail_plan()
        plan["facilities"] += [{**plan["facilities"][0], "id": "X", "x": 480, "z": 100},
                               {**plan["facilities"][3], "id": "Y", "x": 900, "z": 24}]
        plan["nodes"] += [{"id": "K1", "x": 900, "z": 24, "elev": -30}, {"id": "K2", "x": 900, "z": 400, "elev": -30},
                          {"id": "K3", "x": 900, "z": -300, "elev": -30}]
        plan["links"] += [{**plan["links"][-1], "id": name, "from": a, "to": b} for name, a, b in (("K", "K1", "K2"), ("J", "K3", "K1"))]
        pieces, _, _, sites = city_plan.layout(plan)
        joined, touching = plan_clearance.track_ends(plan, [p for p in pieces if p.net == "track"], sites)
        self.assertEqual(touching, {"TD#1": {"D", "S1"}, "T1#1": {"S1"}, "T2#1": {"S2"}, "T3#1": {"S2", "S3"}, "K#1": set(), "J#1": set()})
        self.assertEqual((joined["T1#1"], joined["K#1"], joined["T3#1"]), ({"T2#1"}, {"J#1"}, set()))


class BuiltButWrongTests(CampaignCase):
    """建了但不对的不能当作没建跳过。"""

    def test_a_road_built_but_not_joined_is_a_real_stop(self):
        for single in (True, False):
            with self.subTest(single=single):
                self.setUp()
                self.city.has_network = not single
                plan = self.small_plan()
                self.prepare(plan, (1,))
                second = pe._plan_steps(plan, 1)[1]["params"]
                joint = second["x1"], second["z1"]
                segments = self.city.segments
                self.city.segments = lambda p, roads=False: (
                    1 if len(self.city.nets) >= 2 and math.dist(joint, (p["x"], p["z"])) < 1 else segments(p, roads))
                stopped = self.campaign()
                self.assertEqual((stopped["code"], self.sim_runs()), ("NOT_JOINED", []), stopped)
                self.assertEqual((len(self.city.nets), stopped["simulation"]["released"]), (2, False))

    def test_a_misbuilt_send_stays_stopped_on_the_next_run(self):
        for hours in (0, 25):  # 自然过时不会冲销未定发送
            with self.subTest(hours=hours):
                self.setUp()
                self.city.has_network = False
                plan = self.small_plan()
                self.prepare(plan, (1,))
                at = pe._plan_steps(plan, 1)[0]["params"]

                def misbuilt(build):
                    self.city.add_net(at["prefab"], [(at["x1"] + 5, at["z1"] + 5), (at["x2"] + 5, at["z2"] + 5)])
                    raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "timeout")
                self.city.next = [misbuilt]
                self.assertEqual(self.campaign()["code"], "STEP_UNKNOWN")
                self.city.frame += int(hours * pe.FRAMES_PER_HOUR)
                again = self.campaign()
                self.assertIn(again["code"], ("STEP_UNKNOWN", "DEVIATED"), again)
                self.assertEqual((self.sim_runs(), len(self.built_requests())), ([], 1))


class PlanCheckTests(CampaignCase):

    def test_earlier_road_failures_are_reported_against_named_dependents(self):
        self.prepare(self.without_growth(), (2,))
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        absent = pe.check_earlier(plan, self.city.snapshot(1), 2, 2)
        self.assertTrue(absent)
        new_steps = {step["op_id"] for step in pe._plan_steps(plan, 2)}
        self.assertLessEqual(set(absent), new_steps)
        self.assertTrue(all(absent.values()))
        done = self.campaign()
        self.assertNotEqual(done["code"], "EARLIER_PHASE_INCOMPLETE", done)
        self.assertEqual(done["earlier_dependencies"], absent)

    def test_an_error_in_a_later_chosen_phase_stops_before_anything_is_built(self):
        """第 2 期的车站门口没路：两期一起建时一步不动；只建第 1 期照常，回执带上后面的错误。"""
        plan = sample()
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 48, "depth": 48}, "flags": "RequireRoad"},
                                              "geometry": {"size": {"y": 5.0}}, "service": {}}
        plan["facilities"].append({"id": "S", "phase": 2, "service": "subway_station", "prefab": "SubwayStation01", "place": "free",
                                   "x": 900, "z": 900, "rotation": 0})
        self.prepare(plan)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], [e["code"] for e in stopped["reason"]], self.city.posts), ("PLAN_INVALID", ["FACILITY_NO_ROAD"], []))
        self.prepare(plan, (1,))
        done = self.campaign()
        self.assertEqual((done["code"], [e["ids"] for e in done["later_errors"]]), ("CAMPAIGN_DONE", [["S"]]), done)
        self.assertIn("第 2 期 FACILITY_NO_ROAD（S）", "\n".join(bc.receipt(done)))  # 施工员只看得到回执


class IdentityTests(CampaignCase):
    def test_drill_records_never_count_as_formal_work(self):
        self.prepare()
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")
        self.city = CampaignCity()
        self.city.frame = 50_000_000
        drill = self.city.snapshot
        self.city.snapshot = lambda revision: {**drill(revision), "synthetic": False}
        self.prepare()
        self.raw.write_text(json.dumps(self.city.snapshot(1), ensure_ascii=False), encoding="utf-8")
        self.audit(mode="unlimited", synthetic=False)
        refused = self.campaign()
        self.assertEqual((refused["code"], self.city.posts), ("IDENTITY_MISMATCH", []), refused)
        for path in (self.dir / "work-orders").glob("plan-a-p*.json"):
            path.unlink()
        self.revision = 1
        self.audit(mode="unlimited", synthetic=False)
        self.audit_fields = {"synthetic": False}
        self.assertEqual((self.campaign()["code"], self.city.posts), ("PLAN_INVALID", []))  # 演练方案本身编不出正式工单
        # 放过开工前那次核对，再看演练留下的进度会不会顶替正式施工。
        with patch.object(pe, "checked_plan", side_effect=[{"errors": []}, pe.Halt("PLAN_INVALID", [])]):
            again = self.campaign()
        self.assertEqual((again["code"], again["built"], self.built_requests()), ("PLAN_INVALID", 0, []), again)
        self.assertFalse(self.state()["synthetic"])


class RetryTests(CampaignCase):
    def refuse_depot(self) -> None:
        self.prepare()
        self.city.refuse = lambda path, q: q.get("prefab") == "BusDepot01"
        self.assertEqual(self.campaign()["skipped"], {"PREVIEW_BLOCKED": 1, "POSTPONED": 1})
        self.city.refuse = lambda path, q: False

    def test_a_later_run_builds_what_was_skipped(self):
        self.refuse_depot()
        sent = len(self.built_requests())
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], done["built"]), ("CAMPAIGN_DONE", {}, done["steps"]), done)
        self.assertEqual((len(self.city.lines), len(self.built_requests()) - sent), (1, 2))

    def test_a_changed_plan_is_recaptured_and_finished_by_the_program(self):
        self.refuse_depot()
        plan = sample()
        plan["phases"][1]["population_add_max"] = 3100
        self.write_plan(plan, self.phases)
        done = self.campaign()
        self.assertEqual((done["code"], done["built"], len(self.city.lines)), ("CAMPAIGN_DONE", done["steps"], 1), done)

    def test_a_step_that_never_got_built_is_sent_again(self):
        self.city.has_network = False
        self.prepare(self.small_plan(), (1,))
        self.city.next = [lambda build: (500, {"error": "busy"})] * pe.MAX_ATTEMPTS * 2  # 骨架和划区阶段各试一轮
        first = self.campaign()
        self.assertEqual(first["code"], "STEP_UNKNOWN", first)
        self.assertEqual(self.order(1)["steps"][0]["state"], "unknown")
        sent = self.built_requests()
        done = self.campaign()
        self.assertEqual((done["code"], self.built_requests()), ("STEP_UNKNOWN", sent), done)

    def test_a_half_built_group_goes_on_once_the_cause_is_gone(self):
        plan = self.small_plan()
        for link in plan["links"]:
            link["prefab"] = "Highway Oneway - 2 lanes"
        plan["prefabs"]["Highway Oneway - 2 lanes"] = {"network": {"width": 16, "maxSlope": 0.2}}
        self.prepare(plan, (1,))
        self.city.steep = {"L2#1"}
        second = pe._plan_steps(plan, 1)[1]["params"]
        self.city.refuse = lambda path, q: path.endswith("/road/connect") and float(q["x2"]) == second["x2"]
        self.assertEqual(self.campaign()["code"], "GROUP_INCOMPLETE")
        self.city.refuse, self.city.steep = (lambda path, q: False), set()
        done = self.campaign()
        self.assertEqual((done["code"], len(self.city.nets)), ("CAMPAIGN_DONE", 2), done)

    def test_a_group_half_built_by_a_retry_does_not_run_on(self):
        plan = self.small_plan()
        for link in plan["links"]:
            link["prefab"] = "Highway Oneway - 2 lanes"
        plan["prefabs"]["Highway Oneway - 2 lanes"] = {"network": {"width": 16, "maxSlope": 0.2}}
        self.prepare(plan, (1,))
        second = pe._plan_steps(plan, 1)[1]["params"]
        # 骨架阶段两段都不过，划区阶段重试时只有第一段过。
        self.city.refuse = lambda path, q: path.endswith("/road/connect") and (
            not self.refreshes or float(q["x2"]) == second["x2"])
        self.city.steep = {"L1#1", "L2#1"}
        stopped = self.campaign()
        self.assertEqual((stopped["code"], len(self.city.nets)), ("GROUP_INCOMPLETE", 1), stopped)


    def test_elapsed_hours_alone_do_not_force_preconstruction_recapture(self):
        self.prepare(self.small_plan(), (1,))
        self.city.frame += int(25 * pe.FRAMES_PER_HOUR)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertFalse(any(sends == 0 for _, _, sends in self.refreshes), self.refreshes)

    def test_another_city_is_not_recaptured_as_this_one(self):
        self.prepare()
        snapshot = self.city.snapshot(1)
        snapshot["state"]["cityName"] = "别的城"
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self.city.frame += int((25) * pe.FRAMES_PER_HOUR)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.refreshes, self.city.posts[1:]), ("CITY_MISMATCH", [], []), stopped)


class InterruptedAuditTests(CampaignCase):
    def test_killed_between_snapshot_and_audit_goes_on(self):
        for settle in (True, False):
            with self.subTest(settle=settle):
                self.setUp()
                self.prepare()
                real, died = bc.Campaign.refresh, []

                def dies(job, revision, interventions=None):
                    if not died and bool(interventions) is settle:
                        died.append(revision)
                        self.raw.write_text(json.dumps(self.city.snapshot(revision), ensure_ascii=False), encoding="utf-8")
                        if settle:  # 体检摘要还停在旧版
                            self.audit(mode="unlimited")
                        else:
                            self.summary_path.unlink()
                        raise KeyboardInterrupt
                    return real(job, revision, interventions)
                with patch.object(bc.Campaign, "refresh", dies):
                    with self.assertRaises(KeyboardInterrupt):
                        self.campaign()
                    done = self.campaign()
                self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", done["steps"]), done)
                self.assertEqual(len(self.zoned()), 3)


class BatchAuditTests(CampaignCase):
    def small_batches(self):
        for name in ("BATCH_HA", "HOUSING_HA"):
            patcher = patch.object(bc, name, 0.001)
            patcher.start()
            self.addCleanup(patcher.stop)


    def test_each_phase_preserves_audit_and_batch_archives_follow_real_sends(self):
        self.prepare(self.without_growth())
        events = []
        post, collect = self.city.post, self.collect
        def zoned(path, params):
            result = post(path, params)
            if path == "/build/zone":
                events.append(("zone", params["zone"]))
            return result
        self.city.post = zoned
        self.collect = lambda job, revision: events.append(("audit", revision)) or collect(job, revision)
        with patch.object(bc.Campaign, "archive", lambda job, order: events.append(("archive", order["phase"]))):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        zones = [i for i, (event, _) in enumerate(events) if event == "zone"]
        self.assertEqual(len(zones), 3)
        self.assertTrue(all(events[i + 1][0] == "archive" for i in zones), events)
        self.assertEqual(self.sim_runs(), [])

    def test_unrelated_red_light_after_a_batch_does_not_hold_the_next(self):
        self.prepare(self.without_growth())
        post = self.city.post

        def red_after_first(path, params):
            result = post(path, params)
            if path == "/build/zone":
                self.audit_fields.update(build_allowed=False, health_blockers=["FORECAST_BREACHED"])
            return result

        self.city.post = red_after_first
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.sim_runs()),
                         ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"], []), done)
        self.assertEqual(done["audit_diagnostics"]["health_blockers"], ["FORECAST_BREACHED"])


class BaselineStopTests(CampaignCase):
    def test_a_save_that_never_arrived_says_how_to_close_it(self):
        self.city = SavingCity()
        seen = self.dir / "demo" / "snapshot" / "raw_cap.json"
        seen.parent.mkdir(parents=True)
        seen.write_text(json.dumps({"save_id": "sample-plan-save", "synthetic": True, "revision": "1",
                                    "state": {"cityName": "新港", "session": {"sessionGuid": "guid-A"}}}), encoding="utf-8")
        self.prepare()
        post, lost = self.city.post, []

        def dies_before_saving(path: str, q: dict):
            if path == "/game/save" and not lost:
                lost.append(path)
                raise KeyboardInterrupt
            return post(path, q)
        self.city.post = dies_before_saving
        real = rollback_slots.Rollback.__init__

        def quick(job, *args, **kwargs):
            real(job, *args, **kwargs)
            job.timeout = 0.2
        with patch.object(bc.Campaign, "baseline", REAL_BASELINE), patch.object(rollback_slots.Rollback, "__init__", quick):
            with self.assertRaises(KeyboardInterrupt):
                self.campaign()
            stopped = self.campaign()
            self.assertEqual(stopped["code"], "BASELINE_FAILED", stopped)
            self.assertIn("rollback_slots.py resolve", bc.receipt(stopped)[1])
            closed = rollback_slots.Rollback(None, transport=self.city).resolve("市长", "游戏里没有这个存档")
            self.assertTrue(closed["ok"], closed)
            self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")


class HonestReportTests(CampaignCase):
    """没建成、没核成、拆掉的都要说出来；程序自己停下的游戏要自己放开。"""

    def refuse_depot(self) -> None:
        self.city.refuse = lambda path, q: q.get("prefab") == "BusDepot01"



    def test_many_unrelated_refusals_leave_remaining_steps_eligible(self):
        self.city.has_network = False
        self.prepare(self.without_growth())
        self.city.refuse = lambda path, q: path.startswith("/build/preview/") and not path.endswith("/network")
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertGreaterEqual(done["skipped"].get("PREVIEW_BLOCKED", 0), 10)
        self.assertGreaterEqual(len(self.refreshes), 1)
        self.assertEqual(self.sim_runs(), [])

    def test_partial_run_keeps_the_baseline_and_only_logs_what_was_built(self):
        self.city = SavingCity()
        seen = self.dir / "demo" / "snapshot" / "raw_cap.json"
        seen.parent.mkdir(parents=True)
        seen.write_text(json.dumps({"save_id": "sample-plan-save", "synthetic": True, "revision": "1",
                                    "state": {"cityName": "新港", "session": {"sessionGuid": "guid-A"}}}), encoding="utf-8")
        self.prepare()
        facilities = {f.get("prefab") for f in sample()["facilities"]} - {None}
        self.city.refuse = lambda path, q: q.get("prefab") in facilities
        with patch.object(bc.Campaign, "baseline", REAL_BASELINE):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertIsNotNone(done["pinned_slot"])
        self.assertEqual([e["type"] for e in self.refreshes[0][1]], ["road_grade"])

    def test_resume_does_not_release_a_pause_from_an_earlier_invocation(self):
        self.prepare()
        self.city.speed, self.city.stride = 1, 100

        def stop(job, revision):
            raise pe.Halt("STOP_LINE", "x")
        with patch.object(bc.Campaign, "settle", stop):
            self.assertIs(self.campaign()["simulation"]["released"], False)
        self.assertEqual(self.city.speed, 0)
        done = self.campaign()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("CAMPAIGN_DONE", False, 0), done)
        self.assertNotIn("paused_by_us", self.state())

    def test_skips_survive_recompiling_and_the_order_says_partial(self):
        self.prepare()
        self.refuse_depot()

        def refresh(job, revision, interventions=None):
            if job.state.get("stage") == "zoning":
                self.audit_fields = {"build_allowed": False, "coverage_complete": False}  # 编单输入缺证
            return self.collect(job, revision)
        with patch.object(bc.Campaign, "refresh", refresh):
            done = self.campaign()
        self.assertEqual(done["code"], "AUDIT_BLOCKED", done)
        self.assertIn("F5", {f["op_id"] for f in self.failures() if f["code"] == "PREVIEW_BLOCKED"})
        self.audit_fields = {}
        self.audit(mode="unlimited")
        self.campaign()
        codes = {(o.get("last_stop") or {}).get("code") for o in map(self.order, self.phases)}
        self.assertIn("PHASE_PARTIAL", codes)

    def test_demolitions_and_unchecked_items_reach_the_receipt(self):
        self.prepare()
        house = {"index": 7, "version": 1, "prefab": "EU_ResidentialLow01_L1_2x2", "position": xz(-300, 5), "building": True}
        self.city.houses = [house]
        self.city.buildings = [{**house, "kind": "residential", "facingDegrees": 90.0}]
        done = self.campaign()
        self.assertEqual(done["demolished"], {"growable": 1}, done)
        listed = json.loads(Path(done["demolished_list"]).read_text(encoding="utf-8"))
        self.assertEqual([r["prefab"] for r in listed], [house["prefab"]])
        self.assertGreater(done["unverified"], 0)  # 假桥没有 /city/facts，出力读不到
        self.assertIn('"UNVERIFIED"', (self.dir / "campaign" / "plan-a" / "failures.json").read_text(encoding="utf-8"))
        lines = bc.receipt(done)
        self.assertLessEqual(len(lines), 15)
        self.assertTrue(any(line.startswith("拆除记账") for line in lines) and any(line.startswith("未核实") for line in lines), lines)


    def test_zoning_over_buildings_is_told_apart_from_demolishing(self):
        self.prepare()
        zone = next(z for z in sample()["zones"] if z["density"] != "high")
        x, z = zone["rect"][0] + 8, zone["rect"][1] + 8
        self.city.buildings = [{"entity": {"index": 7, "version": 1}, "prefab": "NA_ResidentialLow01_L1_2x2", "kind": "residential",
                                "position": xz(x, z), "facingDegrees": 0.0, "lotMeters": {"width": 16, "depth": 16}}]
        post = self.city.post

        def occupied(path, q):
            if path == "/build/preview/zone" and float(q["x1"]) <= x <= float(q["x2"]) and float(q["z1"]) <= z <= float(q["z2"]):
                self.city.posts.append((path, q))
                return {"verdict": "needs_approval", "willDemolish": {"count": 0, "items": []},
                        "result": {"deleted": [], "deletedCount": 0}, "zoning": {"occupiedCells": 4}}
            return post(path, q)
        self.city.post = occupied
        done = self.campaign()
        self.assertEqual((done["demolished"], done.get("growables_will_clear")), ({"growable": 1}, 1), done)
        listed = json.loads(Path(done["demolished_list"]).read_text(encoding="utf-8"))
        self.assertEqual([(r["op"], r["will_clear"]) for r in listed], [(zone["id"], True)])
        self.assertIn("已拆 0 栋，改分区后游戏随后会清掉 1 栋", "".join(bc.receipt(done)))


class PaceCase(CampaignCase):
    """批准文件 zoning_release 的放地节奏。"""

    def pace(self, **release) -> None:
        path = self.plan_path.with_name("plan-a.approval.json")
        approval = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**approval, "zoning_release": {"basis": "市长批准", **release}}), encoding="utf-8")

    def released(self) -> list[int]:
        """每批划区发出时的帧。"""
        frames: list[int] = []
        post = self.city.post

        def record(path: str, q: dict):
            if path == "/build/zone" and "dryRun" not in q:
                frames.append(self.city.frame)
            return post(path, q)
        self.city.post = record
        return frames


class PaceTests(PaceCase):

    def test_explicit_interval_defers_next_batch_until_the_clock_moves_naturally(self):
        self.prepare(self.without_growth())
        self.pace(interval_hours=6)
        frames = self.released()
        first = self.campaign()
        self.assertEqual((first["code"], len(frames), self.sim_runs()), ("CAMPAIGN_PARTIAL", 1, []), first)
        self.city.frame += math.ceil(6 * pe.FRAMES_PER_HOUR)
        second = self.campaign()
        self.assertEqual((second["code"], len(frames), self.sim_runs()), ("CAMPAIGN_PARTIAL", 2, []), second)
        self.assertGreaterEqual(frames[-1] - frames[0], 6 * pe.FRAMES_PER_HOUR)


    def test_explicit_evening_approval_controls_only_residential_batches(self):
        self.prepare(self.without_growth())
        self.city.frame = math.ceil(10 * pe.FRAMES_PER_HOUR)
        self.raw.write_text(json.dumps(self.city.snapshot(1)), encoding="utf-8")
        self.pace(evening_only=True)
        first = self.campaign()
        self.assertEqual((first["code"], self.zoned(), self.sim_runs()), ("CAMPAIGN_PARTIAL", ["Commercial Low"], []), first)
        self.city.frame += math.ceil(9 * pe.FRAMES_PER_HOUR)
        second = self.campaign()
        self.assertEqual((second["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), second)


    def test_no_default_early_morning_rule_for_residential(self):
        self.prepare(self.without_growth())
        self.city.population = 9000
        self.city.frame = math.ceil(pe.FRAMES_PER_HOUR)
        self.raw.write_text(json.dumps(self.city.snapshot(1)), encoding="utf-8")
        done = self.campaign()
        self.assertEqual((done["code"], self.city.zoned_at, self.sim_runs()), ("CAMPAIGN_DONE", [1, 1, 1], []), done)


    def test_only_explicit_bottleneck_limit_prevents_release(self):
        self.prepare(self.without_growth())
        self.city.population, self.city.bottlenecks = 9000, 2
        self.pace(bottlenecks_max=1)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned(), self.sim_runs()), ("CAMPAIGN_PARTIAL", [], []), stopped)
        self.pace(bottlenecks_max=2)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)

    def test_deadlock_still_stops_with_every_setting_relaxed(self):
        self.prepare()
        self.pace(bottlenecks_max=7, interval_hours=1, driving_per_1000=200)
        post = self.city.post

        def jams(path: str, q: dict):
            if path == "/build/zone":
                self.city.deadlocks = 1
            return post(path, q)
        self.city.post = jams
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned()), ("STOP_LINE", ["Residential Low"]), stopped)


    def test_approved_driving_limit_is_inclusive_and_does_not_auto_advance(self):
        self.prepare(self.without_growth())
        self.city.population, self.city.driving = 40000, 1201
        self.pace(driving_per_1000=30)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned(), self.sim_runs()), ("CAMPAIGN_PARTIAL", [], []), stopped)
        self.city.driving = 1200
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)

    def test_a_batch_stopped_halfway_still_counts_for_the_interval(self):
        plan = sample()
        plan["zones"][-1].update(zone="Industrial Manufacturing", density="low")
        self.prepare(plan)
        self.pace(interval_hours=6)
        post, sent = self.city.post, []

        def breaks(path: str, q: dict):
            if path == "/build/zone" and "dryRun" not in q:
                sent.append(self.city.frame)
                if len(sent) == 3:  # 第 2 期这一批的第一块已经划下去
                    raise pe.Halt("BRIDGE_ERROR", "x")
            return post(path, q)
        self.city.post = breaks
        stopped = self.campaign()
        state = json.loads(next(self.plan_path.parent.parent.glob("campaign/*/state.json")).read_text(encoding="utf-8"))
        self.assertEqual((stopped["code"], state["released_at"]), ("BRIDGE_ERROR", sent[1]), stopped)


    def test_a_batch_turned_back_unsent_does_not_start_a_new_interval(self):
        self.prepare(self.without_growth())
        self.pace(interval_hours=6)
        frames, refused, real = self.released(), [], bc.Campaign.run_steps

        def busy_once(job, order, slot, base):
            if not refused and any(bc._kind(s) == "zone" and base(s) for s in order["steps"] if s["state"] != "ok"):
                refused.append(self.city.frame)
                return {"code": "ZONING_BUSY", "reason": "实测批准限额不满足", "sent": 0}
            return real(job, order, slot, base)

        with patch.object(bc.Campaign, "run_steps", busy_once):
            done = self.campaign()
        self.assertEqual((done["code"], frames, self.sim_runs()), ("CAMPAIGN_PARTIAL", refused, []), done)

    def test_a_slow_queue_counts_only_when_the_same_road_stays_jammed(self):
        self.prepare(self.without_growth())
        readings = []
        real = pe._city_readings

        def jumping(bridge):  # 每次读数堵在另一处
            readings.append(1)
            return {**real(bridge), "slow_queues": 1, "slow_places": [len(readings)]}
        with patch.object(pe, "_city_readings", jumping):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)


    def test_stable_slow_queue_and_stopped_vehicles_are_diagnostics(self):
        self.prepare(self.without_growth())
        real = pe._city_readings
        self.pace(stopped_per_1000=1, stopped_vehicles_max=1)
        with patch.object(pe, "_city_readings", lambda bridge: {**real(bridge), "slow_queues": 1,
                                                               "slow_places": [7], "stopped_vehicles": 1500}):
            done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)

    def test_bad_settings_stop_before_anything_is_built(self):
        self.prepare()
        for release in ({"intervall_hours": 6}, {"interval_hours": "6"}, {"interval_hours": 0}, {"batch_ha": -1},
                        {"batch_ha": 5000}, {"batch_ha": 6, "housing_ha": 20}, {"evening_only": 1}, {"bottlenecks_max": 201},
                        {"bottlenecks_max": 1.5}, {"driving_per_1000": True}, {"deadlocks_max": 5},
                        {"interval_hours": 6, "basis": " "}):
            with self.subTest(release=release):
                self.pace(**release)
                refused = self.campaign()
                self.assertEqual((refused["code"], self.city.posts), ("ZONING_RELEASE_INVALID", []), refused)


class SchoolTests(PaceCase):
    def school(self, seats) -> None:
        """小学还空 seats() 个学位；每 100 人有 14 个适龄。"""
        get = self.city.__class__.__call__

        def call(city, *, method, url, **more):
            if "/city/facts" in url and "education" in url:
                body = {"schemaVersion": 1, "sections": {"education": {"ok": True, "data": {"levels": [
                    {"level": "elementary", "eligible": 1260, "capacity": 1260 + seats()}]}}}}
                return {"status": 200, "body": json.dumps(body)}
            return get(city, method=method, url=url, **more)
        patcher = patch.object(self.city.__class__, "__call__", call)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.city.population = 9000



    def test_batch_area_approval_does_not_implicitly_approve_an_education_gate(self):
        self.prepare(self.without_growth())
        self.pace(batch_ha=30)
        self.school(lambda: 0)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned()), self.sim_runs()), ("CAMPAIGN_DONE", 3, []), done)


    def test_only_explicit_housing_area_applies_and_commercial_stays_independent(self):
        self.prepare(self.without_growth())
        self.pace(housing_ha=2)
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.sim_runs()), ("CAMPAIGN_PARTIAL", ["Commercial Low"], []), done)
        self.assertEqual({f["op_id"] for f in self.failures() if "批准" in f["reason"]}, {"Z1", "Z3"})


    def test_education_remains_in_summary_without_an_unapproved_implementation_block(self):
        self.prepare(self.without_growth())
        self.audit_fields = {"build_allowed": False, "health_blockers": ["EDUCATION_CAPACITY_OVERFLOW"]}
        self.school(lambda: 0)
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned(), self.sim_runs()),
                         ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"], []), done)
        self.assertEqual(done["audit_diagnostics"]["health_blockers"], ["EDUCATION_CAPACITY_OVERFLOW"])

    def test_old_approval_ignores_seats_and_missing_data_is_reported(self):
        self.prepare()
        self.school(lambda: 0)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)


    def test_unreadable_school_panel_does_not_add_a_new_precheck(self):
        self.prepare(self.without_growth())
        self.pace(batch_ha=30)
        self.audit_fields = {"build_allowed": False, "unobservable_blocking": True}
        done = self.campaign()
        self.assertEqual((done["code"], self.zoned()), ("CAMPAIGN_DONE", ["Residential Low", "Commercial Low", "Residential Medium"]), done)
        self.assertIs(done["audit_diagnostics"]["unobservable_blocking"], True)


class UnitTests(unittest.TestCase):
    def zone(self, op: str, name: str, ha: float) -> dict:
        return {"op_id": op, "expect": {"kind": "zone", "zone": name, "rect": [0, 0, 100, ha * 100]}}


    def test_legacy_stopped_fields_remain_readable_without_enabling_school_or_wait_rules(self):
        rules = bc.release_rules({"stopped_per_1000": 2, "stopped_vehicles_max": 40, "basis": "历史记录"})
        self.assertEqual(rules, {"stopped_per_1000": 2, "stopped_vehicles_max": 40})
        self.assertEqual(bc.release_rules({"stopped_vehicles_max": None}), {"stopped_vehicles_max": None})

    def test_batches_keep_the_manual_limits_and_put_offices_last(self):
        steps = [self.zone("o", "Office Low", 2), self.zone("a", "Residential Low", 3), self.zone("b", "Residential Low", 3),
                 self.zone("c", "Residential Low", 1), self.zone("d", "Industrial", 9), self.zone("e", "Residential Low", 8)]
        self.assertEqual([[s["op_id"] for s in batch] for batch in bc.zone_batches(steps, 15, 6)], [["a", "b"], ["c", "d"], ["e", "o"]])
        self.assertEqual([[s["op_id"] for s in batch] for batch in bc.zone_batches(steps)], [["a", "b", "c", "d", "e", "o"]])

    def test_estimate_counts_steps_without_touching_anything(self):
        guess = bc.estimate(sample(), [1, 2])
        self.assertEqual(guess["steps"], sum(len(city_plan.phase_steps(sample(), n)) for n in (1, 2)))
        self.assertEqual(guess["zone_batches"], 3)

    def test_only_finished_or_unsent_halts_may_be_skipped(self):
        for code, reason, kind, ok in (
                ("PREVIEW_BLOCKED", {}, "net", True), ("PREVIEW_FAILED", {"status": 404}, "building", True),
                ("PREVIEW_FAILED", {"status": 503}, "net", False), ("PREVIEW_FAILED", {"error": "timeout"}, "net", False),
                ("READBACK_MISMATCH", {}, "zone", True), ("READBACK_MISMATCH", {}, "net", False),
                ("TIA_REQUIRED", "", "zone", True), ("TRAFFIC_FIX_APPROVAL_REQUIRED", {}, "net", True),
                ("STEP_UNKNOWN", {}, "net", False), ("SIM_ADVANCED", {}, "net", False), ("STOP_LINE", {}, "sim", False),
                ("BRIDGE_READ_FAILED", {}, "net", False), ("INTERCHANGE_GAP", {}, "net", False),
                ("SAVE_ROLLED_BACK", "", "net", False), ("RESTORE_PENDING", {}, "net", False)):
            with self.subTest(code=code, reason=reason, kind=kind):
                self.assertIs(pe._skippable(pe.Halt(code, reason), kind), ok)


class MayorHoldTests(CampaignCase):
    def record(self, **item) -> None:
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"entries": [{
            "agent": "industry-resources-agent", "phases": [2], "conditions": [{"text": "退界要市长认可", "resolved": "x", **item}]}]},
            ensure_ascii=False), encoding="utf-8")

    def test_held_zone_waits_while_the_rest_is_built_and_zoned(self):
        self.prepare()
        self.record(state="等答复", hold=["Z3"])
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_PARTIAL", {"MAYOR_HOLD": 1}), done)
        self.assertEqual(self.zoned(), ["Residential Low", "Commercial Low"])
        lines = bc.receipt(done)
        self.assertLessEqual(len(lines), 15)
        self.assertIn("扣着等市长：产业局：退界要市长认可（Z3）。全部见 consultation.py pending", lines)
        self.record(state="已答复", quote="认可", date="2026-12-24", hold=["Z3"], release=True)
        done = self.campaign()
        self.assertEqual((done["code"], done.get("mayor_hold")), ("CAMPAIGN_DONE", None), done)
        self.assertEqual(self.zoned()[-1], "Residential Medium")

    def test_zone_sent_but_not_done_is_not_resent_once_held(self):
        self.prepare()
        post = self.city.post

        def stuck(path: str, q: dict):
            if path == "/build/zone" and q["zone"] == "Residential Medium":
                self.city.next = [never]
            return post(path, q)

        def never(build):
            self.city.busy = True
            raise pe.bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")

        self.city.post = stuck
        self.assertEqual(self.campaign()["code"], "STEP_UNKNOWN")
        self.city.post, self.city.busy = post, False
        sent = len(self.zoned())
        self.record(state="等答复", hold=["Z3"])
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("STEP_UNKNOWN", sent), done)

    def test_a_phase_whose_whole_ramp_group_is_held_is_not_half_built(self):
        def step(source: str, held: bool) -> dict:
            return {"op_id": source, "source": source, "work": "road", "expect": {"kind": "net", "prefab": "Highway"},
                    "state": "pending" if held else "ok", "result": {"blocked": {"code": pe.MAYOR_HOLD}} if held else {}}

        links = [{"id": name, "ramp": True} for name in ("A", "B", "C")]
        job = SimpleNamespace(plan={"links": links}, excluded=lambda s: None)
        bc.Campaign.check_group(job, [{"steps": [step("A", False)]}, {"steps": [step("B", True), step("C", True)]}])
        with self.assertRaisesRegex(pe.Halt, "只建了"):  # 一期里只扣了一部分，仍按半套停
            bc.Campaign.check_group(job, [{"steps": [step("A", False)]}, {"steps": [step("B", True), step("C", False)]}])


if __name__ == "__main__":
    unittest.main()
