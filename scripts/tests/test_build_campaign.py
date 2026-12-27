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

    def session_stamp(self) -> dict:
        return {**self.session, "editsSinceCheckpoint": len(self.nets) + len(self.buildings) + len(self.zoned_at)}

    def get(self, path: str, q: dict):
        reply = super().get(path, q)
        if path == "/ping":
            reply.update(version="0.9.0-searoc.12", capabilities=[*reply["capabilities"], "hubJointPreview"])
        elif path == "/state":
            reply["simulation"]["effectiveSpeed"] = self.speed
            reply["session"] = self.session_stamp()
        elif path == "/build/tools/status":
            reply.update(hubPreviewCleanupPending=False, hubPreviewCleanupNeedsReload=False,
                         residue={"temp": 0, "errorMarkers": 0, "definitions": 0})
        elif path == "/city/overview":
            reply["gameDateTime"] = f"2027-01-{self.frame // 262144 + 1:02d} {self.hour():02d}:00"
        elif path == "/city/vehicles":
            reply.update(drivingVehicles=self.driving, area=None)
        elif path == "/city/facts" and q.get("sections") == "water,electricity":
            if isinstance(reply, tuple):
                counts = {k: len({str(row.get("target")) for row in self.icons if row.get("type") == icon})
                          for k, icon in pe.OUTAGE_ICONS.items()}
                reply = {"schemaVersion": 1, "stalenessWarning": None, "sections": {
                    "water": {"ok": True, "data": {"buildingsWithoutWater": counts["no_water"], "buildingsWithSewageBackup": counts["sewage_backup"]}},
                    "electricity": {"ok": True, "data": {"buildingsWithoutPower": counts["no_power"]}}}}
            reply.update(bridgeVersion="0.9.0-searoc.12", gameVersion="1", cityName="新港", frameIndex=self.frame, simulationPaused=self.speed == 0)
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

        for target in (patch.object(bc.Campaign, "baseline", baseline), patch.object(bc.Campaign, "refresh", refresh)):
            target.start()
            self.addCleanup(target.stop)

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
        self.assertTrue(all(hour >= 19 for hour in self.city.zoned_at), self.city.zoned_at)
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
        self.city.speed, self.city.stride = 1, 100
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertIs(done["simulation"]["released"], True, done)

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
        self.assertGreater(first, paths.index("/sim/run"))  # 等放量条件时游戏走过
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

    def test_high_density_without_a_receipt_is_listed_and_others_are_zoned(self):
        plan = sample()
        plan["zones"][1].update(zone="Commercial High", density="high")
        self.prepare(plan)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_PARTIAL", done)
        self.assertEqual(self.zoned(), ["Residential Low", "Residential Medium"])
        self.assertEqual([(f["op_id"], f["code"]) for f in self.failures()], [("Z2", "POSTPONED")])
        self.assertIn("TIA", self.failures()[0]["reason"])

    def test_housing_waits_for_jobs_and_the_next_run_zones_it(self):
        self.prepare()
        self.city.unemployment = 14.0
        self.city.open_jobs()
        stopped = self.campaign()
        self.assertEqual((stopped["code"], stopped["reason"]["not_met"]), ("RELEASE_WAIT", ["失业率"]), stopped)
        self.assertEqual(self.zoned(), ["Commercial Low"])
        self.assertEqual({f["op_id"] for f in self.failures()}, {"Z1", "Z3"})
        self.city.unemployment = 2.0
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"]), ("CAMPAIGN_DONE", {}), done)
        self.assertEqual(sorted(self.zoned()), ["Commercial Low", "Residential Low", "Residential Medium"])

    def test_held_housing_is_zoned_once_the_rate_drops_while_waiting(self):
        self.prepare()
        self.city.unemployment = 14.0
        self.city.open_jobs()
        real, waits = bc.Campaign.progress, []

        def recovers(job, what):
            if what.startswith("住宅等"):
                waits.append(what)
                self.city.population += 5000  # 等待期间别的分期带来的人，不算进本期上限
                self.city.unemployment = 2.0
            return real(job, what)
        with patch.object(bc.Campaign, "progress", recovers):
            done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], len(self.zoned())), ("CAMPAIGN_DONE", {}, 3), done)
        self.assertTrue(waits)

    def test_a_phase_cut_off_while_watching_ignores_people_from_other_phases_on_the_first_resume(self):
        self.prepare()
        get, seen = self.city.get, []

        def cut(path: str, q: dict):
            if path == "/city/traffic" and "Commercial Low" in self.zoned():
                seen.append(path)
                if len(seen) == 2:  # 放完商业，看着走到一半
                    raise TimeoutError("桥断了")
            return get(path, q)
        self.city.get = cut
        with patch.object(bc, "zone_batches", lambda steps, *_: [[s] for s in steps]):  # 第 2 期商业、住宅分两批放
            self.campaign()
            watched = json.loads((self.dir / "campaign" / "plan-a" / "p2-watch.json").read_text(encoding="utf-8"))
            self.assertEqual((watched.get("finished"), "base" in watched, len(self.zoned())), (None, True, 2), watched)
            self.city.get = get
            self.city.population += 50_000
            self.city.frame += 20_000
            self.city.speed = 0
            done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)

    def test_running_again_at_once_keeps_the_quota_used_while_watching(self):
        self.prepare()
        post, get, zoned = self.city.post, self.city.get, {}

        def sent(path: str, q: dict):
            if path == "/build/zone":
                zoned.setdefault(q["zone"], self.city.frame)
            return post(path, q)

        def grows(path: str, q: dict):
            body = get(path, q)
            if path == "/city/overview" and self.city.frame > zoned.get("Commercial Low", self.city.frame) + 0.9 * pe.FRAMES_PER_HOUR:
                for key in ("population", "populationWithMoveIn"):
                    body[key] += 3300  # 第 2 期上限 4000，到 3200 停
            return body
        self.city.post, self.city.get = sent, grows
        with patch.object(bc, "zone_batches", lambda steps, *_: [[s] for s in steps]):
            for _ in range(3):
                stopped = self.campaign()
                self.assertEqual((stopped["code"], len(self.zoned())), ("STOP_LINE", 2), stopped)

    def test_people_seen_growing_before_homes_were_held_back_still_count(self):
        plan = sample()
        plan["phases"][1]["population_add_max"] = 3000  # 到 2400 停
        self.prepare(plan)
        self.city.unemployment = 14.0
        self.city.open_jobs()
        real, post = bc.Campaign.progress, self.city.post

        def recovers(job, what):
            if what.startswith("住宅等"):
                self.city.unemployment = 2.0
                self.city.population += 5000  # 等待时别的分期带来的
            return real(job, what)

        def sent(path: str, q: dict):
            if path == "/build/zone":
                self.city.population += {"Commercial Low": 2200, "Residential Medium": 300}.get(q["zone"], 0)
            return post(path, q)
        self.city.post = sent
        with patch.object(bc.Campaign, "progress", recovers):
            stopped = self.campaign()
        self.assertEqual((stopped["code"], self.order(2)["growth_own"]["people"]), ("STOP_LINE", 2200), stopped)
        self.assertIn("已增加 2500", str(stopped["reason"]))

    def test_a_phase_resumed_by_a_later_run_ignores_people_from_other_phases(self):
        self.prepare()
        real = bc.Campaign.watch

        def cut(job, order, hours):
            if self.zoned():
                raise pe.Halt("STOP_LINE", "放完第一批就停")
            real(job, order, hours)
        with patch.object(bc.Campaign, "watch", cut):
            self.assertEqual(self.campaign()["code"], "STOP_LINE")
        self.assertIn("growth_base", self.order(1))
        self.city.population += 50_000  # 停着的时候别的分期带来的人
        self.city.frame += 20_000
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], len(self.zoned())), ("CAMPAIGN_DONE", {}, 3), done)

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

    def test_stop_line_halts_before_any_zoning(self):
        self.prepare()
        self.city.speed, self.city.stride, self.city.deadlocks = 1, 100, 1
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "STOP_LINE", stopped)
        self.assertEqual((self.zoned(), self.refreshes, self.state()["stage"]), ([], [], "skeleton"))
        self.assertIs(stopped["simulation"]["released"], False)
        self.assertEqual(self.city.speed, 0)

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

    def test_red_light_without_a_matching_approval_writes_nothing(self):
        self.prepare(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "K"}])
        for given in (None, {"save_id": "sample-plan-save", "revision": 7, "codes": ["K"], "steps": ["L1"]}):
            with self.subTest(given=given):
                refused = self.campaign(gap_approval=given)
                self.assertEqual(refused["code"], "AUDIT_BLOCKED", refused)
                self.assertEqual(self.city.posts, [])

    def test_red_light_with_approval_builds_in_a_batch(self):
        self.audit_fields = {"build_allowed": False, "traffic_fix_allowed": True, "traffic_fix": [{"key": "K"}]}
        self.prepare(self.small_plan(), (1,), **self.audit_fields)
        approval = {"save_id": "sample-plan-save", "revision": 1, "approved_by": "市长", "evidence": "聊天记录",
                    "codes": ["K"], "steps": ["L1", "L2"]}
        done = self.campaign(gap_approval=approval)
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", 2), done)
        self.assertEqual([path for path, _ in self.built_requests()], ["/build/network"])

    def test_release_lines_not_met_stops_and_approval_can_change_them(self):
        self.prepare()
        self.city.driving = 1525
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "RELEASE_WAIT", stopped)
        self.assertEqual((self.zoned(), stopped["reason"]["not_met"]), ([], ["行驶车辆"]))
        path = self.plan_path.with_name("plan-a.approval.json")
        approval = json.loads(path.read_text(encoding="utf-8"))
        release = {"driving_vehicles_max": 2000, "basis": "市长批准"}
        path.write_text(json.dumps({**approval, "zoning_release": release}), encoding="utf-8")
        sent = len(self.built_requests())
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertEqual((len(self.zoned()), len(self.built_requests())), (3, sent))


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

    def test_manual_check_stops_once_then_continues(self):
        self.prepare()
        self.blind = True
        stopped = self.campaign()
        self.assertEqual(stopped["code"], "NEEDS_MANUAL_CHECK", stopped)
        table = self.dir / "plans" / "plan-a-manual-check-rev2.json"
        filled = json.loads(table.read_text(encoding="utf-8"))
        filled["items"][0]["conclusion"] = "已确认"
        table.write_text(json.dumps(filled, ensure_ascii=False), encoding="utf-8")
        sent = len(self.built_requests())
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertEqual((len(self.built_requests()), len(self.zoned())), (sent, 3))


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
    def test_baselines_are_registered_per_phase_and_the_first_is_released_at_the_end(self):
        self.city = SavingCity()
        seen = self.dir / "demo" / "snapshot" / "raw_cap.json"  # 第一次绑定城市要有采集能证明
        seen.parent.mkdir(parents=True)
        seen.write_text(json.dumps({"save_id": "sample-plan-save", "synthetic": True, "revision": "1",
                                    "state": {"cityName": "新港", "session": {"sessionGuid": "guid-A"}}}), encoding="utf-8")
        self.prepare()
        with patch.object(bc.Campaign, "baseline", REAL_BASELINE):
            done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], done["pinned_slot"]), ("CAMPAIGN_DONE", {}, None), done)
        self.assertEqual(len(self.city.saved), 4)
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
        with self.assertRaises(pe.Halt) as stopped:
            job.check_blind(3, summary)
        self.assertEqual(stopped.exception.code, "NEEDS_MANUAL_CHECK")
        table = json.loads(job.table(3).read_text(encoding="utf-8"))
        self.assertTrue(table["items"] and all(item["conclusion"] == "未核" for item in table["items"]))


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
        self.assertEqual((done["code"], done["simulation"]["released"]), ("NEEDS_MANUAL_CHECK", True), done)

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

    def sim_runs(self) -> list:
        return [q for path, q in self.city.formal() if path == "/sim/run" and "hours" in q]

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
        for hours in (0, pe.SNAPSHOT_STALE_H + 1):  # 同版续办；过久换版重编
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
                self.assertEqual(self.campaign()["code"], "READBACK_MISMATCH")
                self.city.frame += int(hours * pe.FRAMES_PER_HOUR)
                again = self.campaign()
                self.assertIn(again["code"], ("STEP_FAILED", "DEVIATED"), again)
                self.assertEqual((self.sim_runs(), len(self.built_requests())), ([], 1))


class PlanCheckTests(CampaignCase):
    def test_missing_roads_of_an_earlier_phase_are_reported_up_front(self):
        self.prepare(sample(), (2,))
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.city.posts), ("EARLIER_PHASE_INCOMPLETE", []))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = bc.main(["estimate", "--plan", str(self.plan_path), "--phases", "2", "--snapshot", str(self.raw)])
        guess = json.loads(out.getvalue())
        self.assertEqual((code, guess["blocked"]["code"]), (2, "EARLIER_PHASE_INCOMPLETE"))
        self.assertIn("第 1 期", guess["blocked"]["reason"])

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
        self.assertEqual((first["code"], first["skipped"].get("RETRY_LIMIT")), ("CAMPAIGN_PARTIAL", 1), first)
        self.assertEqual(self.order(1)["steps"][0]["state"], "failed")
        done = self.campaign()
        self.assertEqual((done["code"], done["skipped"], len(self.city.nets)), ("CAMPAIGN_DONE", {}, 2), done)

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

    def test_an_old_snapshot_is_recaptured_without_help(self):
        self.prepare()
        self.city.frame += int((pe.SNAPSHOT_STALE_H + 1) * pe.FRAMES_PER_HOUR)
        done = self.campaign()
        self.assertEqual((done["code"], self.refreshes[0][0], self.refreshes[0][2]), ("CAMPAIGN_DONE", 2, 0), done)

    def test_another_city_is_not_recaptured_as_this_one(self):
        self.prepare()
        snapshot = self.city.snapshot(1)
        snapshot["state"]["cityName"] = "别的城"
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self.city.frame += int((pe.SNAPSHOT_STALE_H + 1) * pe.FRAMES_PER_HOUR)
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

    def test_every_batch_has_its_own_audit(self):
        self.prepare()
        self.small_batches()
        events: list[str] = []
        post, collect = self.city.post, self.collect

        def zoned(path: str, q: dict):
            if path == "/build/zone":
                events.append("zone")
            return post(path, q)
        self.city.post = zoned
        self.collect = lambda job, revision: events.append("audit") or collect(job, revision)
        self.assertEqual(self.campaign()["code"], "CAMPAIGN_DONE")
        zones = [i for i, event in enumerate(events) if event == "zone"]
        self.assertEqual(len(zones), 3)
        self.assertTrue(all("audit" in events[a + 1:b] for a, b in zip(zones, zones[1:])), events)

    def test_red_light_after_a_batch_holds_the_next_and_the_count_stays_right(self):
        self.prepare()
        self.small_batches()
        post = self.city.post

        def zoned(path: str, q: dict):
            if path == "/build/zone":
                self.audit_fields = {"build_allowed": False, "build_blockers": ["x"]}
            return post(path, q)
        self.city.post = zoned
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned()), ("AUDIT_BLOCKED", ["Residential Low"]), stopped)
        skeleton = sum(map(bc._skeleton, (s for no in self.phases for s in pe._plan_steps(sample(), no))))
        self.assertGreaterEqual(stopped["built"], skeleton)
        self.assertIn("划区约", (self.dir / "campaign" / "plan-a" / "progress.txt").read_text(encoding="utf-8"))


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

    def test_mostly_skipped_skeleton_stops_and_keeps_the_game_paused(self):
        self.city.has_network = False
        self.prepare()
        self.city.speed, self.city.stride = 1, 100
        self.city.refuse = lambda path, q: path.startswith("/build/preview/") and not path.endswith("/network")
        done = self.campaign()
        self.assertEqual((done["code"], done["ok"], done["simulation"]["released"]), ("TOO_MANY_SKIPPED", False, False), done)
        self.assertEqual((self.refreshes, self.zoned(), self.city.speed), ([], [], 0))  # 没结算、没登记干预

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

    def test_new_command_preserves_initial_pause_despite_historical_pause_marker(self):
        self.prepare()
        self.city.speed, self.city.stride = 1, 100

        def stop(job, revision):
            raise pe.Halt("STOP_LINE", "x")
        with patch.object(bc.Campaign, "settle", stop):
            self.assertIs(self.campaign()["simulation"]["released"], False)
        self.assertEqual(self.city.speed, 0)
        path = self.dir / "campaign" / "plan-a" / "state.json"
        path.write_text(json.dumps({**self.state(), "paused_by_us": 4}), encoding="utf-8")
        done = self.campaign()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("CAMPAIGN_DONE", False, 0), done)
        self.assertNotIn("paused_by_us", self.state())

    def test_unchanged_failed_short_pause_restores_speed_without_replacing_timer(self):
        self.prepare()
        self.city.speed, self.city.stride, self.city.auto_pause = 2, 10, self.city.frame + 10000
        target = self.city.auto_pause

        def refuse_after_pause(job, snapshot, summary):
            who = pe.identity_of(snapshot)
            revision = int(who["revision"])
            job.state = {**who, "city_name": "新港", "revision": revision}
            with job.campaign_lock(revision):
                job.pause_for_work(job.state)
            raise pe.Halt("AUDIT_BLOCKED", "测试：没有发送任何操作")

        with patch.object(bc.Campaign, "work", refuse_after_pause):
            result = self.campaign()

        self.assertEqual((result["code"], result["simulation"]["released"]), ("AUDIT_BLOCKED", True), result)
        self.assertEqual((self.city.speed, self.city.auto_pause), (2, target))
        self.assertFalse(any(path == "/sim/run" for path, _ in self.city.posts))

    def test_skips_survive_recompiling_and_the_order_says_partial(self):
        self.prepare()
        self.refuse_depot()

        def refresh(job, revision, interventions=None):
            if job.state.get("stage") == "zoning":
                self.audit_fields = {"build_allowed": False, "build_scope": None}  # 停在补建之前
            return self.collect(job, revision)
        with patch.object(bc.Campaign, "refresh", refresh), patch.object(bc, "AUDIT_WAIT_H", 1.0):
            done = self.campaign()
        self.assertEqual(done["code"], "AUDIT_BLOCKED", done)
        self.assertIn("F5", {f["op_id"] for f in self.failures() if f["code"] == "PREVIEW_BLOCKED"})
        self.audit_fields = {}
        self.campaign()
        codes = {o["last_stop"]["code"] for o in map(self.order, self.phases)}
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
    def test_interval_keeps_batches_apart_without_waiting_for_the_next_day(self):
        self.prepare()
        self.pace(interval_hours=6, batch_ha=2)  # 第 2 期的两块分成两批
        frames = self.released()
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)
        hours = (frames[2] - frames[1]) / pe.FRAMES_PER_HOUR
        self.assertTrue(5.8 <= hours < 15, hours)  # 默认节奏要到第二天晚上

    def test_evening_only_decides_the_hour_of_release(self):
        for release, hours in (({"evening_only": False}, range(12, 16)), ({"evening_only": True, "interval_hours": 2}, range(19, 24))):
            with self.subTest(release=release):
                self.setUp()
                self.prepare()
                self.pace(**release)
                done = self.campaign()
                self.assertEqual((done["code"], len(self.city.zoned_at)), ("CAMPAIGN_DONE", 3), done)
                self.assertLessEqual(set(self.city.zoned_at), set(hours), self.city.zoned_at)

    def test_housing_waits_out_the_hours_the_executor_refuses(self):
        self.prepare()
        self.city.population = 9000
        self.city.frame = int(1 * pe.FRAMES_PER_HOUR)  # 从凌晨开始
        self.raw.write_text(json.dumps(self.city.snapshot(1), ensure_ascii=False), encoding="utf-8")
        self.pace(interval_hours=1)
        done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertGreaterEqual(self.city.zoned_at[0], 8, self.city.zoned_at)

    def test_bottleneck_allowance_reaches_the_executor_and_deadlocks_never_do(self):
        self.prepare()
        self.city.population, self.city.bottlenecks = 9000, 2
        stopped = self.campaign()
        self.assertEqual((stopped["code"], self.zoned()), ("RELEASE_WAIT", []), stopped)
        self.pace(bottlenecks_max=1)
        over = self.campaign()
        self.assertEqual((over["code"], self.zoned()), ("RELEASE_WAIT", []), over)
        self.pace(bottlenecks_max=2)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)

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

    def test_vehicles_per_thousand_take_the_stricter_of_the_two(self):
        self.prepare()
        self.city.population, self.city.driving = 40000, 1000  # 默认绝对值 800 会拦
        for release, code in (({"driving_per_1000": 20}, "RELEASE_WAIT"),
                              ({"driving_per_1000": 30, "driving_vehicles_max": 900}, "RELEASE_WAIT"),
                              ({"driving_per_1000": 30}, "CAMPAIGN_DONE")):
            with self.subTest(release=release):
                self.pace(**release)
                done = self.campaign()
                self.assertEqual(done["code"], code, done)

    def test_a_batch_stopped_halfway_still_counts_for_the_interval(self):
        self.prepare()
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
        self.prepare()
        self.pace(interval_hours=6)
        frames, refused, real = self.released(), [], bc.Campaign.run_steps

        def busy_once(job, order, slot, base):
            if not refused and any(bc._kind(s) == "zone" and base(s) for s in order["steps"] if s["state"] != "ok"):
                if job.state.get("released_at") == job.frame:  # 只拦分批放地那次，不拦补建
                    refused.append(self.city.frame)
                    return {"code": "ZONING_BUSY"}
            return real(job, order, slot, base)
        with patch.object(bc.Campaign, "run_steps", busy_once):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)
        self.assertLess((frames[0] - refused[0]) / pe.FRAMES_PER_HOUR, 3)

    def test_a_slow_queue_counts_only_when_the_same_road_stays_jammed(self):
        self.prepare()
        readings = []
        real = pe._city_readings

        def jumping(bridge, **options):  # 每次读数堵在另一处
            readings.append(1)
            return {**real(bridge, **options), "slow_queues": 1, "slow_places": [len(readings)]}
        self.pace(interval_hours=2)
        with patch.object(pe, "_city_readings", jumping):
            done = self.campaign()
        self.assertEqual(done["code"], "CAMPAIGN_DONE", done)

    def test_the_same_jam_holds_and_old_approvals_count_a_single_reading(self):
        self.prepare()
        real = pe._city_readings

        def same_road(bridge, **options):
            return {**real(bridge, **options), "slow_queues": 1, "slow_places": [7]}

        with patch.object(pe, "_city_readings", same_road):
            self.pace(interval_hours=2)
            stopped = self.campaign()
        self.assertEqual((stopped["code"], stopped["reason"]["not_met"]), ("RELEASE_WAIT", ["低速长排队"]), stopped)

    def test_bad_settings_stop_before_anything_is_built(self):
        self.prepare()
        for release in ({"intervall_hours": 6}, {"interval_hours": "6"}, {"interval_hours": 0}, {"batch_ha": -1},
                        {"batch_ha": 5000}, {"housing_ha": 20}, {"evening_only": 1}, {"bottlenecks_max": 8},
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

    def test_homes_without_seats_wait_and_come_back(self):
        self.prepare()
        self.pace(interval_hours=2)
        self.school(lambda: 100000 if self.city.frame > 60 * pe.FRAMES_PER_HOUR else 0)
        done = self.campaign()
        self.assertEqual((done["code"], done["built"]), ("CAMPAIGN_DONE", done["steps"]), done)
        self.assertEqual(self.zoned()[0], "Commercial Low")  # 住宅顺延，岗位区照放
        self.assertEqual(len(self.zoned()), 3)

    def test_only_the_homes_that_do_not_fit_wait_and_fresh_ones_stay_reserved(self):
        self.prepare()
        self.school(lambda: 250)
        job = bc.Campaign(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), self.phases, transport=self.city)
        job.rules, job.frame = {"interval_hours": 2}, int(100 * pe.FRAMES_PER_HOUR)
        who = {"save_id": "sample-plan-save", "run_id": "x", "wo_id": "seats", "synthetic": True, "revision": 1}
        held = work_order_lock.acquire(**who, lock_path=self.lock_path)  # 读数要持锁
        job.bridge.token = held["token"]
        job.state = {"school_pending": {"fresh": [job.frame - 1000, 60], "old": [job.frame - int(7 * pe.FRAMES_PER_HOUR), 60]}}
        self.assertEqual(job.school_room()[0], 190)  # 7 小时前放的已经算在适龄人数里
        batch = [{"op_id": op, "expect": {"kind": "zone", "zone": zone}} for op, zone in
                 (("a", "Residential Low"), ("b", "Residential Low"), ("c", "Commercial Low"), ("d", "Residential Low"))]
        with patch.object(job, "students", lambda step, ratio: {"a": 100, "b": 100, "d": 80}[step["op_id"]]), \
                patch.object(job, "progress"):
            kept, counted = job.within_school_seats(1, batch)
        self.assertEqual(([s["op_id"] for s in kept], counted), (["a", "c", "d"], {"a": 100, "d": 80}))
        self.assertEqual((list(job.state["postponed"]), job.state["held"]), (["b"], {"1": None}))

    def test_never_enough_seats_says_so_and_zones_only_jobs(self):
        self.prepare()
        self.pace(interval_hours=2)
        self.school(lambda: 0)
        stopped = self.campaign()
        self.assertEqual((stopped["code"], stopped["reason"]["not_met"]), ("RELEASE_WAIT", ["小学学位"]), stopped)
        self.assertEqual(self.zoned(), ["Commercial Low"])

    def test_old_approval_ignores_seats_and_missing_data_is_reported(self):
        self.prepare()
        self.school(lambda: 0)
        done = self.campaign()
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)

    def test_unreadable_seats_keep_the_pace_and_say_unchecked(self):
        self.prepare()
        self.pace(interval_hours=2)
        done = self.campaign()  # 假桥没有 /city/facts
        self.assertEqual((done["code"], len(self.zoned())), ("CAMPAIGN_DONE", 3), done)
        self.assertIn("小学学位没核成", "\n".join(bc.receipt(done)))


class UnitTests(unittest.TestCase):
    def zone(self, op: str, name: str, ha: float) -> dict:
        return {"op_id": op, "expect": {"kind": "zone", "zone": name, "rect": [0, 0, 100, ha * 100]}}

    def test_small_cities_are_not_held_to_per_thousand_caps(self):
        rules = {"driving_per_1000": 30, "stopped_per_1000": 2, "stopped_vehicles_max": 40}
        for population, driving in ((0, 800), (4999, 800), (5000, 150), (None, 0)):
            with self.subTest(population=population):
                self.assertEqual(bc._release_lines(rules, population), {"driving_vehicles_max": driving})

    def test_batches_keep_the_manual_limits_and_put_offices_last(self):
        steps = [self.zone("o", "Office Low", 2), self.zone("a", "Residential Low", 3), self.zone("b", "Residential Low", 3),
                 self.zone("c", "Residential Low", 1), self.zone("d", "Industrial", 9), self.zone("e", "Residential Low", 8)]
        self.assertEqual([[s["op_id"] for s in batch] for batch in bc.zone_batches(steps)], [["a", "b"], ["c", "d"], ["e", "o"]])

    def test_estimate_counts_steps_without_touching_anything(self):
        guess = bc.estimate(sample(), [1, 2])
        self.assertEqual(guess["steps"], sum(len(city_plan.phase_steps(sample(), n)) for n in (1, 2)))
        self.assertEqual(guess["zone_batches"], 2)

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
        self.assertEqual((done["code"], done["skipped"], len(self.zoned())), ("CAMPAIGN_PARTIAL", {"MAYOR_HOLD": 1}, sent), done)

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
