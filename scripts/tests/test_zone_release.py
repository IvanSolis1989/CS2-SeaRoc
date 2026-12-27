"""按清单放地的离线测试：沿用执行器和连续施工的假桥，采集、体检和存基准档打桩。"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import build_campaign as bc  # noqa: E402
import check_table  # noqa: E402
import city_facts  # noqa: E402
import city_plan  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_parts  # noqa: E402
import run_audit  # noqa: E402
import work_order_lock  # noqa: E402
import zone_release as zr  # noqa: E402
from _common import parse_city_log_residential_added  # noqa: E402
from test_build_campaign import CampaignCity  # noqa: E402
from test_city_plan import sample  # noqa: E402
from test_plan_executor import SLOT, ExecutorCase, killed, now, timeout, xz  # noqa: E402

FPH = pe.FRAMES_PER_HOUR
PACE = {"interval_hours": 1, "batch_ha": 100, "housing_ha": 40, "driving_per_1000": 30, "stopped_per_1000": 4, "basis": "市长原话"}
# 桥对划不出格的框的真实回执（logs/snapshot/raw_preview_p18_facilities_r28.json 的 Z18-m1），原样照抄。
NOTHING = {"preview": True, "applied": False, "ok": False, "verdict": "nothing_generated", "operation": "zone_area", "errors": [], "errorCount": 0,
           "warnings": [], "warningCount": 0, "willDemolish": {"count": 0, "buildings": 0, "items": []}, "willHide": 0,
           "cost": {"total": 0, "unlimitedMoney": True, "available": None},
           "result": {"created": [], "createdCount": 0, "modified": 0, "deleted": [], "deletedCount": 0},
           "zoning": {"changedCells": 0, "occupiedCells": 0}, "input": None}


class ZoneCity(CampaignCity):
    """路和设施一开始就建好；能点名哪个框桥说划不出格、哪个框回成功却没划上。"""

    def __init__(self) -> None:
        super().__init__()
        # 原生高速也纳入真实路段回读，末端和接进来的规划路必须共享节点。
        native = self.native.pop()
        self.add_net("Highway", [(native[end]["x"], native[end]["z"]) for end in ("start", "end")])
        self.frame, self.per_hour = round(12 * FPH), 0
        self.population, self.driving = 20_000, 100
        self.empty: set[tuple] = set()     # 预演回 nothing_generated 的框（左下角）
        self.deaf: dict[tuple, int] = {}   # 回成功却没划上的框 → 还要聋几次
        self.cell_reads = 0
        self.after_zone = None             # 每次划区后调一次

    @staticmethod
    def corner(q: dict) -> tuple:
        return round(float(q["x1"])), round(float(q["z1"]))

    def get(self, path: str, q: dict):
        self.cell_reads += path == "/city/zoning/cells"
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path == "/build/preview/zone" and self.corner(q) in self.empty:
            self.posts.append((path, q))
            return NOTHING
        if path == "/build/zone" and self.deaf.get(self.corner(q)):
            self.deaf[self.corner(q)] -= 1
            self.posts.append((path, q))
            return {"built": True}
        reply = super().post(path, q)
        if path == "/build/zone" and self.after_zone:
            self.after_zone()
        return reply


class PopupCity(ZoneCity):
    def __init__(self) -> None:
        super().__init__()
        self.pending_milestone = False
        self.pop_at: int | None = None
        self.popup_speed = 0

    def show_popup(self, *, milestone: bool) -> None:
        self.pending_milestone = milestone
        self.popup_speed, self.speed, self.forced = self.speed, 0, "popup"

    def run_for(self, frames: int) -> None:
        if self.pop_at is not None and self.speed and self.frame >= self.pop_at:
            self.pop_at = None
            self.show_popup(milestone=False)
        super().run_for(frames)

    def get(self, path: str, q: dict):
        if path == "/ui/popups":
            return {"pendingMilestonePopup": {"milestone": 1} if self.pending_milestone else None, "pendingSignaturePopups": 0}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path == "/ui/popups/dismiss":
            self.posts.append((path, q))
            self.pending_milestone, self.forced, self.speed = False, None, self.popup_speed
            return {"dismissed": True}
        return super().post(path, q)


class ZoneCase(ExecutorCase):
    """两期方案：第 1 期 120 小块住宅和商业，第 2 期原来的两块。"""
    FRAMES = 120

    def setUp(self) -> None:
        super().setUp()
        self.city = ZoneCity()
        self.city.saves = [{"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}]
        self.raw = self.dir / "raw_latest.json"
        self.blind = list(check_table.PEOPLE)
        self.red: list[str] = []          # 体检红灯
        self.audits: list[dict] = []      # 每次体检填好的核对表
        self.captures: list[tuple[dict, dict]] = []  # 实际交给采集入口的身份与当时持有的锁
        self.fixture_snapshot_verdicts = True  # 普通放地样本给每份合成快照补齐人核的前置证据
        self.baselines: list[str] = []
        self.resources: dict = {}         # 沃土图上不为 0 的格
        case = self

        def baseline(job, token, order):
            ledger = work_order_lock.ledger_path(case.lock_path)
            ledger.parent.mkdir(exist_ok=True)
            slot = {**{k: order[k] for k in ("save_id", "synthetic", "wo_id", "revision")}, "saved_at": case.city.saves[0]["lastModified"], "session_guid": "guid-A"}
            ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: slot}, "pending": None, "history": []}), encoding="utf-8")
            case.baselines.append(order["wo_id"])
            return SLOT

        def audit(job, snapshot, revision, table):
            blind = [{"metric": m, "domain": "x", "status": "UNOBSERVABLE_MANUAL_CHECK"} for m in case.blind]
            doc = table(blind)
            case.audits.append(doc)
            wrong = [f"MANUAL_ABNORMAL:{i['metric']}" for i in doc["items"] if i["conclusion"] == "异常"]
            waits = any(i["conclusion"] == "未核" for i in doc["items"])
            case.revision = revision
            case.audit(mode="unlimited", build_allowed=not (wrong or waits or case.red), unobservable_blocking=waits, build_blockers=[*wrong, *case.red])
            return json.loads(case.summary_path.read_text(encoding="utf-8"))

        def capture(*, save_id, run_id, revision, fetch):
            snapshot = {**case.taken(int(revision)), "save_id": save_id, "run_id": run_id}
            case.captures.append((snapshot, work_order_lock.read_lock(case.lock_path)))
            case.add_snapshot_verdicts(snapshot)
            return snapshot, {"ok": True}

        def layout(job):
            snapshot = case.taken(1)
            return [check_table.roads_digest(snapshot), check_table.facilities_digest(snapshot)]
        for target in (patch.object(zr.ZoneRelease, "baseline", baseline), patch.object(zr.ZoneRelease, "audit", audit), patch.object(bc.capture_snapshot, "capture", capture),
                       patch.object(zr.ZoneRelease, "live_layout", layout), patch.object(bc.record_metrics, "record"), patch.object(zr.time, "sleep")):
            target.start()
            self.addCleanup(target.stop)

    def taken(self, revision: int) -> dict:
        data = self.city.snapshot(revision)
        data["revision"] = str(revision)
        data["city_overview"] = self.city.get("/city/overview", {})
        data["rail_graph"] = {"roads": []}
        data["buildings"] = {"buildings": [{"prefab": b["prefab"], "kind": "service/other", "position": b["position"], "facingDegrees": 0} for b in self.city.buildings]}
        edges = self.city.edges()
        data["road_graph"].update(roads=[{**{k: v for k, v in road.items() if k != "curve"}, "controls": road["curve"]} for road in edges],
                                  roadsMatched=len(edges))
        outside = data["outside_connections"]["items"][0]
        if entrance := next((road for road in edges if road["prefab"] == "Highway" and road["start"] == outside["position"]), None):
            outside["node"]["index"] = entrance["startNode"]
        clean = {"values": [0] * 256, "worldMin": -1024, "cellSize": 128}
        fertile = {**clean, "values": [self.resources.get(i, 0) for i in range(256)]}
        data["gridmaps"], data["resource_maps"] = {"groundWater": clean}, {"fertility": fertile, "fish": clean}
        return data

    def build_city(self, *, zones: list | None = None, release: dict | None = None, frames: int | None = None, **plan_fields) -> None:
        plan = sample()
        count = self.FRAMES if frames is None else frames
        plan["zones"][:1] = zones if zones is not None else [
            {"id": f"A{i:03d}", "phase": 1, "zone": "Residential Low" if i % 3 else "Commercial Low", "density": "low",
             "rect": [40 * (i % 12), 40 * (i // 12), 40 * (i % 12) + 40, 40 * (i // 12) + 40]} for i in range(count)]
        plan.update(plan_fields)
        self.write_plan(plan)
        self.approve(zoning_release={**PACE, **(release or {})})
        for no in (1, 2):
            for step in pe._plan_steps(plan, no):
                if step["expect"]["kind"] == "net":
                    a, c, d = pe._path(step)
                    self.city.add_net(step["expect"]["prefab"], self.city.curve(a, d, c))
        snapshot = self.taken(1)
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self.add_snapshot_verdicts(snapshot)
        self.audit(mode="unlimited")
        for no in (1, 2):
            pe.compile_order(self.plan_path, None, no, snapshot)
        for metric in check_table.PEOPLE:
            self.verdict(metric)

    def approve(self, **fields) -> None:
        path = self.plan_path.with_name("plan-a.approval.json")
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **fields}, ensure_ascii=False), encoding="utf-8")

    def verdict(self, metric: str, conclusion: str = "已确认", revision: int = 1, **fields) -> None:
        path = self.plan_path.with_name("plan-a-verdicts.json")
        doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"save_id": "sample-plan-save", "items": []}
        doc["items"].append({"metric": metric, "conclusion": conclusion, "basis": "看过面板", "checked_by": "主控", "revision": str(revision), "proxy": False, **fields})
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def add_snapshot_verdicts(self, snapshot: dict) -> None:
        if not self.fixture_snapshot_verdicts:
            return
        path = self.plan_path.with_name("plan-a-verdicts.json")
        items = json.loads(path.read_text(encoding="utf-8"))["items"] if path.is_file() else []
        snapshot_id = check_table.snapshot_id(snapshot)
        recorded = {item["metric"] for item in items if item.get("snapshot_id") == snapshot_id}
        for metric in (check_table.TRAFFIC, check_table.WATER):
            if metric not in recorded:
                self.verdict(metric, revision=int(snapshot["revision"]), snapshot_id=snapshot_id, basis="合成夹具核对本份快照")

    def zone_list(self, *batches: list[str], **extra) -> Path:
        path = self.plan_path.with_name("list-1.json")
        path.write_text(json.dumps({"note": "测试", "batches": [{"no": f"b{i}", "zones": zones, **extra} for i, zones in enumerate(batches, 1)]}), encoding="utf-8")
        return path

    def next_orders(self) -> None:
        for file in (self.dir / "work-orders").glob("*.json"):
            file.unlink()

    def frames_of(self, count: int, start: int = 0) -> list[str]:
        return [f"A{i:03d}" for i in range(start, start + count)]

    def job(self, zones: Path | None = None, **options) -> zr.ZoneRelease:
        if self.raw.is_file():
            self.add_snapshot_verdicts(json.loads(self.raw.read_text(encoding="utf-8")))
        return zr.ZoneRelease(self.plan_path, self.plan_path.with_name("plan-a.approval.json"), zones or self.plan_path.with_name("list-1.json"),
                              transport=self.city, **options)

    def release(self, zones: Path | None = None, **options) -> dict:
        self.last = self.job(zones, **options)
        with contextlib.redirect_stderr(io.StringIO()):
            return self.last.run()

    def killed_after(self, frames: int, **options) -> None:
        """发到第几框、桥已做完时进程被杀，锁留在盘上。"""
        def nth():
            if len(self.zoned()) == frames - 1:
                self.city.next = [killed(True)]
        self.city.after_zone = nth
        with self.assertRaises(KeyboardInterrupt):
            self.release(**options)
        self.city.after_zone = None
        self.leave_lock()

    def leave_lock(self, name: str = "list-1") -> None:
        """测试里的“被杀”仍会走 finally 放锁，这里把锁补回去。"""
        token = json.loads((self.dir / f"campaign/plan-a/zones/{name}/state.json").read_text(encoding="utf-8"))["lock_token"]
        work_order_lock.acquire(save_id="sample-plan-save", run_id="r", wo_id=f"plan-a-zones-{name}-b1", synthetic=True, revision=1, token=token,
                                lock_path=self.lock_path)

    def second_list(self, *batches: list[str]) -> Path:
        path = self.plan_path.with_name("list-2.json")
        path.write_text(json.dumps({"batches": [{"no": f"b{i}", "zones": zones} for i, zones in enumerate(batches, 1)]}), encoding="utf-8")
        return path

    def breathing(self, change):
        """每看一次表过 30 秒，发两三框就换一次气；第一次换气前调一次 change。"""
        advance, slow, called = zr.ZoneRelease.advance, iter(range(0, 10**9, 30)), []

        def patched(job, hours, what):
            if "停满" in what and not called:
                called.append(len(self.zoned()))
                change()
            return advance(job, hours, what)
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(zr.time, "monotonic", lambda: next(slow)))
        stack.enter_context(patch.object(zr.ZoneRelease, "advance", patched))
        self.sent_then = called
        return stack

    def zoned(self) -> list[tuple]:
        return [ZoneCity.corner(q) for path, q in self.city.formal() if path == "/build/zone"]

    def frame_rows(self) -> dict[str, dict]:
        rows = json.loads((self.dir / "campaign" / "plan-a" / "zones" / "list-1" / "frames.json").read_text(encoding="utf-8"))
        return {r["op"]: r for r in rows}

    def states(self) -> dict[str, str]:
        return {op: row["state"] for op, row in self.frame_rows().items()}


class WholeRunTests(ZoneCase):
    def test_one_list_across_phases_is_released_in_one_go(self):
        self.build_city(frames=20)
        self.zone_list([*self.frames_of(12), "Z2"], [*self.frames_of(8, 12), "Z3"])
        done = self.release()
        self.assertEqual((done["code"], done["ok"]), ("LIST_DONE", True), done)
        self.assertEqual(set(self.states().values()), {"已划"})
        self.assertEqual(len(self.zoned()), 22)
        self.assertEqual(len(set(self.zoned())), 22)
        # 一批一把锁、一份基准档，跨两期；结果写回各期自己的工单。
        self.assertEqual(self.baselines, ["plan-a-zones-list-1-b1", "plan-a-zones-list-1-b2"])
        self.assertEqual({s["state"] for no in (1, 2) for s in self.order(no)["steps"] if s["expect"]["kind"] == "zone"}, {"ok"})
        (compiled, first_lock), (refreshed, second_lock) = self.captures
        self.assertEqual(compiled["run_id"], first_lock["run_id"])
        self.assertEqual({self.order(p)["run_id"] for p in (1, 2)}, {first_lock["run_id"]})
        self.assertEqual(second_lock["run_id"], first_lock["run_id"])
        self.assertNotEqual(refreshed["run_id"], first_lock["run_id"])
        self.assertFalse(self.lock_path.exists())
        self.assertFalse(self.lock_path.with_name("work-order.lock.members.json").exists())
        # 不逐框读全城格子：每批采数、发送前、对账各读一次。
        self.assertLessEqual(self.city.cell_reads, 8)
        lines = self.last.receipt(done)
        self.assertLessEqual(len(lines), 12)
        log = (self.dir / "city-log.md").read_text(encoding="utf-8")
        self.assertEqual(len(log.splitlines()), 2)
        self.assertGreater(parse_city_log_residential_added(self.dir / "city-log.md")["last"], 0)

    def test_evening_release_waits_for_current_vehicle_reading_after_two_clear_midday_readings(self):
        self.build_city(frames=1)
        self.approve(zoning_release={})
        self.zone_list(self.frames_of(1))
        self.city.speed, self.city.stride = 1, 2000
        self.city.frame = round(18 * FPH) + 100
        get = self.city.get
        start = zr.ZoneRelease.start_clock

        def after_midday(job):
            start(job)
            quiet = pe._city_readings(job.bridge)
            for hour in (12, 13):
                sample = {**quiet, "game_time": f"2027-01-01 {hour}:00"}
                job.gate.feed(sample, round(hour * FPH), job.rules, job.homes, *job.caps(sample))

        def reading(path, params):
            out = get(path, params)
            if path == "/city/vehicles" and self.city.hour() == 19:
                out["drivingVehicles"] = 5000
            return out

        with patch.object(self.city, "get", reading), patch.object(zr.ZoneRelease, "start_clock", after_midday):
            result = self.release()

        self.assertEqual(result["code"], "LIST_DONE", result)
        self.assertEqual(self.city.zoned_at, [20])

    def test_frames_that_cannot_be_zoned_are_noted_and_the_rest_goes_on(self):
        self.build_city(frames=10)
        self.zone_list(self.frames_of(10))
        self.city.cells = [c for c in self.city.cells if not (80 < c[0] < 120 and c[1] < 40)]  # A002 一格都没有
        self.city.empty = {(160, 0)}  # A004 桥说划不出格
        done = self.release()
        self.assertEqual(done["code"], "LIST_PARTIAL", done)
        states = self.states()
        self.assertEqual({op for op, state in states.items() if state == "划不出格"}, {"A002", "A004"})
        self.assertEqual(sum(state == "已划" for state in states.values()), 8)
        self.assertIn("NOTHING_GENERATED", done["reason"])
        previews = [ZoneCity.corner(q) for path, q in self.city.posts if path == "/build/preview/zone"]
        self.assertNotIn((80, 0), previews)  # 读一遍格子就知道的不去问桥
        self.assertEqual((done["sends"], done["retries"]), (8, 0))
        rows = self.frame_rows()
        for op in ("A002", "A004"):
            self.assertEqual((rows[op]["outcome"], rows[op]["sends"]), ("拦截", 0))

    def test_a_frame_the_bridge_confirms_but_does_not_zone_is_sent_twice_then_listed(self):
        self.build_city(frames=6)
        self.zone_list(self.frames_of(6))
        self.city.deaf = {(40, 0): 1, (80, 0): 9}
        done = self.release()
        self.assertEqual(self.zoned().count((40, 0)), 2)
        self.assertEqual(self.zoned().count((80, 0)), 2)
        self.assertEqual({op: s for op, s in self.states().items() if s != "已划"}, {"A002": "挡住"})
        self.assertIn("READBACK_MISMATCH", done["reason"])
        self.assertEqual((done["sends"], done["retries"]), (8, 2))
        rows = self.frame_rows()
        self.assertEqual((rows["A001"]["outcome"], rows["A001"]["sends"], rows["A001"]["retries"]), ("本次划上", 2, 1))
        self.assertEqual((rows["A002"]["outcome"], rows["A002"]["sends"], rows["A002"]["retries"]), ("回读仍缺", 2, 1))
        sent = len(self.zoned())
        again = self.release()
        self.assertEqual(len(self.zoned()), sent)
        self.assertEqual((again["sends"], again["retries"]), (0, 0))

    def test_report_counts_existing_frames_retries_and_unrounded_area(self):
        selected = self.frames_of(16)
        zones = [{"id": op, "phase": 1, "zone": "Residential Low", "density": "low", "rect": [8 * i, 16, 8 * (i + 1), 24]}
                 for i, op in enumerate(self.frames_of(18))]
        phases = sample()["phases"]
        phases[0].update(growth_window_hours=17.75, population_add_max=1500)
        self.build_city(zones=zones, phases=phases)
        self.edit_order(lambda order: pe._keep_city_growth(order, {"population_with_move_in": self.city.population}, start=True))
        self.zone_list(selected)
        present = "A001"
        if "Residential Low" not in self.city.zone_names:
            self.city.zone_names.append("Residential Low")
        cells = [c for c in self.city.cells if 8 <= c[0] < 16 and 16 <= c[1] < 24]
        self.assertEqual(len(cells), 1)
        cells[0][2] = self.city.zone_names.index("Residential Low")
        self.city.deaf = {(0, 16): 1}

        result = self.release()
        self.assertEqual((result["code"], result["sends"], result["retries"]), ("LIST_DONE", 16, 1), result)
        self.assertEqual(len(self.zoned()), 16)
        rows = self.frame_rows()
        self.assertEqual(list(rows), selected)
        self.assertEqual((rows[present]["outcome"], rows[present]["sends"], rows[present]["order_attempts"]), ("已在场未发", 0, 0))
        self.assertEqual((rows["A000"]["outcome"], rows["A000"]["sends"], rows["A000"]["retries"]), ("本次划上", 2, 1))
        self.assertIn("已划 0.1 ha，实际发送 16 次（重试 1 次）", self.job().status()[0])
        self.assertIn("这次划上 15 框 0.1 ha", "\n".join(self.last.receipt(result)))
        updated = {s["op_id"]: s for s in self.order(1)["steps"]}
        for op in self.frames_of(2, 16):
            self.assertEqual((updated[op]["state"], updated[op]["attempts"], updated[op]["result"]), ("pending", 0, {}))
        growth, = (step for step in updated.values() if step["expect"]["kind"] == "sim")
        self.assertEqual((growth["state"], growth["attempts"], growth["result"]), ("pending", 0, {}))
        posts_before = len(self.city.posts)
        repeated = self.release()
        self.assertEqual((repeated["code"], repeated["sends"], repeated["retries"]), ("LIST_DONE", 0, 0))
        self.assertFalse([path for path, _ in self.city.posts[posts_before:] if path.startswith("/build/") or path == "/sim/run"])

    def test_batches_over_the_approved_size_are_split(self):
        self.build_city(frames=10, release={"batch_ha": 1, "housing_ha": 1})
        self.zone_list(self.frames_of(10))
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.baselines), 2)

    def test_max_ha_and_until_stop_before_a_new_round(self):
        self.build_city(frames=12)
        self.zone_list(self.frames_of(6), self.frames_of(6, 6))
        done = self.release(max_ha=0.9)
        self.assertEqual((done["code"], len(self.zoned())), ("MAX_HA_REACHED", 5), done)
        self.city.speed, self.city.stride = 1, 100
        done = self.release(until=f"{(self.city.hour() + 2) % 24:02d}:00")
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("UNTIL_REACHED", False, 0), done)
        self.assertEqual(len(self.zoned()), 6)
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 12)

    def test_max_ha_ends_the_run_without_carrying_over_yesterdays_deadline(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(8))
        options = {"max_ha": 0.5, "until": "19:00"}
        done = self.release(**options)
        self.assertEqual((done["code"], len(self.zoned())), ("MAX_HA_REACHED", 3), done)
        state_file = self.last.home / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertNotIn("until", state)
        state["until"] = {"clock": "19:00", "frame": round(19 * FPH)}  # 旧版会留下这个截止时刻
        state_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        self.city.frame += check_table.DAY_FRAMES
        self.raw.write_text(json.dumps(self.taken(1), ensure_ascii=False), encoding="utf-8")
        done = self.release(**options)
        self.assertEqual((done["code"], len(self.zoned()), len(set(self.zoned()))), ("MAX_HA_REACHED", 6, 6), done)


class ResumeTests(ZoneCase):
    def test_killed_at_the_hundredth_frame_goes_on_without_sending_twice(self):
        for built in (False, True):
            with self.subTest(built=built):
                self.setUp()
                self.build_city()
                self.zone_list(self.frames_of(120))
                seen = []

                def hundredth():
                    seen.append(1)
                    if len(seen) == 99:
                        self.city.next = [killed(built)]
                self.city.after_zone = hundredth
                with self.assertRaises(BaseException):
                    self.release()
                self.assertEqual(len(self.zoned()), 100)
                # 真被杀时锁还留着，下次凭记下的 token 认得出是自己的
                self.leave_lock()
                self.city.after_zone = None
                done = self.release()
                self.assertEqual(done["code"], "LIST_DONE", done)
                corners = self.zoned()
                self.assertEqual(len(set(corners)), 120)
                self.assertEqual(len(corners), 120 if built else 121)  # 没做成的那一框才补发

    def test_lost_reply_is_settled_by_reading_the_cells(self):
        for built in (True, False):
            with self.subTest(built=built):
                self.setUp()
                self.build_city(frames=4)
                self.zone_list(self.frames_of(4))
                self.city.next = [timeout(built)]
                self.assertEqual(self.release()["code"], "LIST_DONE")
                self.assertEqual(len(self.zoned()), 4 if built else 5)

    def test_unknown_result_keeps_the_game_paused(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.city.speed, self.city.stride = 1, 100

        def stuck(build):
            self.city.busy = True
            return timeout(True)(build)
        self.city.next = [stuck]
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("STEP_UNKNOWN", False), done)
        self.assertEqual(self.states()["A000"], "已发未对账")
        self.city.busy = False
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 4)

    def test_a_slow_tool_is_waited_for_before_reading_the_cells(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        waiting, polls, get = [], [], self.city.get

        def slow(build):
            waiting.append(build)
            self.city.busy = True
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "timed out")

        def polled(path, q):
            if path == "/build/tools/status" and waiting:
                polls.append(1)
                if len(polls) == 3:  # 第三次问时才落地
                    waiting.pop()()
                    self.city.busy = False
            return get(path, q)
        self.city.get, self.city.next = polled, [slow]
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 4)

    def test_frames_sent_before_a_kill_are_settled_even_if_nothing_more_can_go(self):
        def heavy():
            self.city.stride, self.city.driving = 20_000, 700

        def jobless():
            stop = patch.object(zr.ZoneRelease, "jobless", lambda job: True)
            stop.start()
            self.addCleanup(stop.stop)

        def withdrawn():
            self.approve(phases=[2], records=[])
        for change, code in ((heavy, "RELEASE_WAIT"), (withdrawn, "LIST_PARTIAL"), (jobless, "LIST_PARTIAL")):
            with self.subTest(change=change.__name__):
                self.setUp()
                self.city.speed, self.city.stride = 1, 100
                self.build_city(frames=6)
                self.zone_list(self.frames_of(6))
                self.killed_after(4)
                self.assertEqual(self.city.speed, 0)
                change()
                done = self.release()
                self.assertEqual((done["code"], done["simulation"]["released"]), (code, False), done)
                self.assertEqual([self.states()[op] for op in self.frames_of(4)], ["已划"] * 4)
                self.assertEqual(len(self.zoned()), len(set(self.zoned())))

    def test_killed_while_watching_the_last_batch_finishes_the_watch(self):
        for deadlocks, code in ((0, "LIST_DONE"), (1, "STOP_LINE")):
            with self.subTest(deadlocks=deadlocks):
                self.setUp()
                self.city.speed, self.city.stride = 1, 100
                self.build_city(frames=6)
                self.zone_list(self.frames_of(6))
                advance = zr.ZoneRelease.advance

                def cut(job, hours, what):
                    if "放完" in what:
                        raise KeyboardInterrupt
                    return advance(job, hours, what)
                with patch.object(zr.ZoneRelease, "advance", cut), self.assertRaises(KeyboardInterrupt):
                    self.release()
                self.leave_lock()
                self.city.deadlocks, frame = deadlocks, self.city.frame
                done = self.release()
                self.assertEqual((done["code"], done["simulation"]["released"]), (code, False), done)
                if deadlocks:
                    self.assertIn("死锁 1", "\n".join(self.last.receipt(done)))
                    self.city.deadlocks = 0
                    self.assertEqual(self.release()["code"], "LIST_DONE")
                self.assertGreaterEqual(self.city.frame - frame, bc.AFTER_BATCH_H * FPH - 64)

    def test_historical_pause_does_not_resume_while_waiting_for_people(self):
        self.city.speed, self.city.stride = 1, 100
        self.build_city(frames=6)
        self.zone_list(self.frames_of(6))
        self.killed_after(3)
        self.plan_path.with_name("plan-a-verdicts.json").unlink()
        (self.dir / "campaign/plan-a/zones/looked.json").unlink()
        state_file = self.last.home / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state_file.write_text(json.dumps({**state, "paused_by_us": 4}), encoding="utf-8")
        before = len(self.city.posts)
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("NEEDS_MANUAL_CHECK", False, 0), done)
        self.assertEqual(self.city.posts[before:], [])

    def test_new_command_can_finish_explicit_growth_without_inheriting_old_pause(self):
        self.city.speed, self.city.stride = 1, 100
        self.build_city(frames=3)
        self.zone_list(self.frames_of(3))
        pause = zr.sim_hold.Hold.pause

        def cut(hold, *args, **kwargs):
            pause(hold, *args, **kwargs)
            raise KeyboardInterrupt
        with patch.object(zr.sim_hold.Hold, "pause", cut), self.assertRaises(KeyboardInterrupt):
            self.release()
        self.assertEqual(self.city.speed, 0)
        self.leave_lock()
        before = self.city.frame
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("LIST_DONE", False, 0), done)
        self.assertGreater(self.city.frame, before)

    def test_until_keeps_its_first_deadline_when_resumed(self):
        self.build_city(frames=12)
        self.zone_list(self.frames_of(4), self.frames_of(4, 4), self.frames_of(4, 8))
        self.killed_after(3, until="15:00")  # 12 点开跑
        self.city.frame = round(16 * FPH)
        done = self.release(until="15:00")
        self.assertEqual((done["code"], len(self.zoned())), ("UNTIL_REACHED", 3), done)
        self.assertIn("上次定下的截止时刻", done["reason"])
        self.killed_after(6, until="23:00")  # 换了钟点，重新算
        self.city.frame = round(23.5 * FPH)
        self.assertEqual(self.release(until="23:00")["code"], "UNTIL_REACHED")
        self.assertEqual(self.release(until="23:00")["code"], "LIST_DONE")  # 正常到点停过，再跑就是第二天 23 点
        self.assertEqual(len(self.zoned()), 12)

    def test_frames_settled_before_a_kill_are_logged_once_on_resume(self):
        self.build_city(frames=9)
        self.zone_list(self.frames_of(9))
        with self.breathing(lambda: None):
            self.killed_after(8)
        self.assertFalse((self.dir / "city-log.md").exists())
        done = self.release()
        self.assertEqual(done["code"], "LIST_DONE", done)
        lines = (self.dir / "city-log.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual([re.search(r"划上 (\d+)/", line)[1] for line in lines], ["8", "1"])
        self.assertIn("才对清的 8 框", "\n".join(self.last.receipt(done)))
        self.release()
        self.assertEqual(len((self.dir / "city-log.md").read_text(encoding="utf-8").splitlines()), 2)

    def test_status_after_hard_interrupt_leaves_send_count_unknown(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.killed_after(2)
        self.assertIn("实际发送次数未知", self.job().status()[0])
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 4)

    def test_log_line_written_just_before_a_kill_is_not_written_again(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        log = zr.ZoneRelease.log_round

        def cut(job, *args):
            log(job, *args)
            raise KeyboardInterrupt
        with patch.object(zr.ZoneRelease, "log_round", cut), self.assertRaises(KeyboardInterrupt):
            self.release()
        self.leave_lock()
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len((self.dir / "city-log.md").read_text(encoding="utf-8").splitlines()), 1)

    def test_recompiling_keeps_what_the_phase_already_built(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(4), self.frames_of(4, 4))
        self.assertTrue(self.release(batch="b1")["ok"])
        order = self.order(1)
        road = next(s for s in order["steps"] if s["expect"]["kind"] == "net")
        road["state"] = "ok"
        pe._save(self.dir / "work-orders" / "plan-a-p1.json", order)
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        self.city.frame += round(13 * FPH)  # 超过 12 小时，第二批要重编
        self.raw.write_text(json.dumps(self.taken(1), ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self.release(batch="b2")["ok"])
        self.assertEqual(self.order(1)["revision"], 2)
        built, unbuilt = plan_parts._sources(plan, self.plan_path)
        self.assertLessEqual({*self.frames_of(8), road["source"]}, built)
        self.assertNotIn(road["source"], unbuilt)
        part = {"landuse-housing-agent": {"base_sha256": city_plan.plan_sha256(plan), "remove": {"zones": ["A001"]}}}
        self.assertTrue(plan_parts.combine(plan, part, self.plan_path)[3])

    def test_approval_under_a_new_name_is_used(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        new = self.plan_path.with_name("plan-a.approval-v2.json")
        self.plan_path.with_name("plan-a.approval.json").rename(new)
        job = zr.ZoneRelease(self.plan_path, new, self.plan_path.with_name("list-1.json"), transport=self.city)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(job.run()["code"], "LIST_DONE")

    def test_checked_orders_are_reused_for_twelve_hours_at_most(self):
        for hours, revision in ((11, 1), (13, 2)):
            with self.subTest(hours=hours):
                self.setUp()
                self.build_city(frames=4)
                self.zone_list(self.frames_of(2), self.frames_of(2, 2))
                self.assertTrue(self.release(batch="b1")["ok"])  # 开过工
                first = self.order(1)
                self.city.frame = round(12 * FPH) + round(hours * FPH)
                self.raw.write_text(json.dumps(self.taken(1), ensure_ascii=False), encoding="utf-8")
                self.assertEqual(self.release()["code"], "LIST_DONE")
                second = self.order(1)
                self.assertEqual((second["revision"], len(self.zoned())), (revision, 4))
                self.assertEqual(second["run_id"] == first["run_id"], hours == 11)
                self.assertEqual(second["snapshot_sha256"] == first["snapshot_sha256"], hours == 11)
                self.assertEqual(len({s["run_id"] for s, _ in self.captures}), len(self.captures))

    def test_road_changed_between_capture_and_sending_starts_the_round_again(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(2))
        calls, layout = [], zr.ZoneRelease.live_layout

        def changed(job):
            calls.append(1)
            if len(calls) == 1:
                self.city.nets[-1]["prefab"] = "Medium Road"
            return layout(job)
        with patch.object(zr.ZoneRelease, "live_layout", changed):
            done = self.release()
        self.assertEqual(done["code"], "NEEDS_MANUAL_CHECK", done)  # 重采后路网和人看的那次不同，骨架要重看
        self.assertEqual(self.zoned(), [])

    def test_an_older_save_stops_until_a_new_snapshot_then_zones_again(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        frame, cells = self.city.frame, json.loads(json.dumps(self.city.cells))
        self.assertTrue(self.release()["ok"])
        self.city.frame, self.city.cells = frame, cells
        done = self.release(self.zone_list([*self.frames_of(4), "Z2"]))
        self.assertEqual((done["code"], len(self.zoned())), ("SAVE_ROLLED_BACK", 4), done)
        self.raw.write_text(json.dumps(self.taken(2)), encoding="utf-8")
        for metric in check_table.PEOPLE:
            self.verdict(metric, revision=2)
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 9)

    def test_looks_on_an_abandoned_timeline_stay_void_after_the_clock_passes_them(self):
        self.build_city(frames=6)
        self.zone_list(self.frames_of(3))
        start, cells = self.city.frame, json.loads(json.dumps(self.city.cells))
        self.assertTrue(self.release()["ok"])
        self.city.frame += round(48 * FPH)
        self.zone_list(self.frames_of(6))
        self.raw.write_text(json.dumps(self.taken(1), ensure_ascii=False), encoding="utf-8")
        self.job().check()
        for metric in check_table.PEOPLE:
            self.verdict(metric, basis="第二天又看了一遍")
        self.assertTrue(self.release()["ok"])
        self.city.frame, self.city.cells = start + round(FPH), cells  # 市长在界面里读回旧档，台账不知道
        self.assertEqual(self.release()["code"], "SAVE_ROLLED_BACK")
        self.city.frame = start + round(60 * FPH)
        self.raw.write_text(json.dumps(self.taken(2)), encoding="utf-8")
        done = self.release()
        self.assertEqual(done["code"], "NEEDS_MANUAL_CHECK", done)
        for name, _ in check_table.PEOPLE.values():
            self.assertIn(name, done["reason"])
        for metric in check_table.PEOPLE:
            self.verdict(metric, revision=2)
        self.assertEqual(self.release()["code"], "LIST_DONE")

    def test_a_newer_snapshot_taken_earlier_in_game_time_voids_older_looks(self):
        """市长在界面里读回旧档后重采，等时钟走过原来看的时刻才第一次跑程序。"""
        self.build_city(frames=6)
        self.zone_list(self.frames_of(3))
        start, cells = self.city.frame, json.loads(json.dumps(self.city.cells))
        self.city.frame = start + round(5 * FPH)
        self.job().check()
        for metric in check_table.PEOPLE:
            self.verdict(metric, basis="五小时后又看了一遍")
        self.assertTrue(self.release()["ok"])
        self.city.frame, self.city.cells = start + round(FPH), cells
        self.raw.write_text(json.dumps(self.taken(2)), encoding="utf-8")
        self.city.frame = start + round(60 * FPH)
        self.zone_list(self.frames_of(6))
        done = self.release()
        self.assertEqual(done["code"], "NEEDS_MANUAL_CHECK", done)
        for name, _ in check_table.PEOPLE.values():
            self.assertIn(name, done["reason"])

    def test_leaving_for_the_menu_or_another_city_midway_keeps_looks_and_resumes(self):
        for name, state, code in (("主菜单", {"cityLoaded": False, "cityName": None, "simulation": None}, "CITY_NOT_READY"),
                                  ("别的城更早", {"cityName": "别的城", "frame": 1000}, "CITY_MISMATCH"),
                                  ("别的城更晚", {"cityName": "别的城", "frame": 10 ** 8}, "CITY_MISMATCH")):
            with self.subTest(name):
                self.setUp()
                self.build_city(frames=6)
                self.zone_list(self.frames_of(3), self.frames_of(3, 3))
                get = self.city.get

                def elsewhere(path, q):  # 第一批放完以后，游戏里换了地方
                    reply = get(path, q)
                    if path == "/state" and len(self.zoned()) == 3:
                        sim = {**reply["simulation"], "frameIndex": state["frame"]} if "frame" in state else None
                        return {**reply, **{k: v for k, v in state.items() if k != "frame"}, "simulation": sim}
                    return reply
                self.city.get = elsewhere
                done = self.release()
                self.assertEqual((done["code"], len(self.zoned())), (code, 3), done)
                self.assertIn(code, "\n".join(self.last.receipt(done)))
                self.city.get = get
                self.assertEqual(self.release()["code"], "LIST_DONE")  # 换回来接着放，看过的结论还算数
                self.assertEqual(len(set(self.zoned())), 6)

    def test_order_recompiled_after_a_road_changed_does_not_send_zoned_frames_again(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(4), self.frames_of(4, 4))
        self.assertTrue(self.release(batch="b1")["ok"])
        self.city.nets[-1]["prefab"] = "Medium Road"  # 原位换型
        for metric in check_table.PEOPLE:
            self.verdict(metric, basis="换型后又看了一遍")
        self.raw.write_text(json.dumps(self.taken(1)), encoding="utf-8")
        done = self.release()
        self.assertEqual(done["code"], "LIST_DONE", done)
        self.assertEqual((self.order(1)["revision"], len(self.zoned()), len(set(self.zoned()))), (2, 8, 8))  # 开过工的工单在新 revision 上重编
        skeleton = next(i for i in self.audits[-1]["items"] if i["metric"] == "infrastructure_skeleton_flags")
        self.assertIn("在 r1、", skeleton["basis"])  # 中途只为重编加一，仍算同一轮


class StopTests(ZoneCase):
    def jam_during_send(self, outgoing: int, **after: int):
        """发够 outgoing 框时读到死锁，过 5 游戏分钟散了；可在第二次读数上改车流量。"""
        read, jam_at = self.city.get, None

        def reading(path, query):
            nonlocal jam_at
            reply = read(path, query)
            if path == "/city/vehicles" and len(self.zoned()) >= outgoing:
                if jam_at is None:
                    jam_at = self.city.frame
                jammed = self.city.frame < jam_at + FPH / 12
                reply["deadlocks"]["count"] = int(jammed)
                if not jammed and self.city.frame < jam_at + FPH:
                    reply.update(after)
            return reply

        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(self.city, "get", reading))
        stack.enter_context(patch.object(zr, "CHECK_FRAMES", outgoing))
        return stack

    def test_deadlock_while_sending_stops_at_frames_already_sent_and_says_where(self):
        self.build_city()
        self.zone_list(self.frames_of(120))
        self.city.speed, self.city.stride = 1, 100
        self.city.deadlock_items = [{"vehiclesQueued": 7, "locations": [{"kind": "road", "prefab": "Small Road", "position": xz(-3046, -1510), "entity": {"index": 1, "version": 1}}]}]

        def jam():
            if len(self.zoned()) == 60:
                self.city.deadlocks = 1
        self.city.after_zone = jam
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("STOP_LINE", False), done)
        self.assertEqual(len(self.zoned()), 100)  # 每 50 框读一次
        self.assertEqual(sum(s == "已划" for s in self.states().values()), 100)
        text = "\n".join(self.last.receipt(done))
        self.assertIn("死锁 1，停手线 0，在 Small Road (-3046, -1510)", text)
        self.assertIn("死锁重读过", " ".join(done["reason"]["reasons"]))  # 走 10 游戏分钟重读过一次，没散才停
        again = self.release()
        self.assertEqual((again["code"], len(self.zoned())), ("STOP_LINE", 100))
        self.city.deadlocks, self.city.after_zone = 0, None
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 120)

    def test_deadlock_that_clears_while_sending_lets_the_rest_go_out(self):
        self.build_city()
        self.zone_list(self.frames_of(120))
        self.city.speed, self.city.stride = 1, 100
        get, seen = self.city.get, {}

        def reading(path, q):  # 发到 100 框时有一处死锁，城市再走 5 游戏分钟就散
            if path == "/city/vehicles":
                if len(self.zoned()) >= 100:
                    seen.setdefault("at", self.city.frame)
                self.city.deadlocks = int("at" in seen and self.city.frame - seen["at"] < pe.FRAMES_PER_HOUR / 12)
            return get(path, q)
        self.city.get = reading
        done = self.release()
        self.assertEqual((done["code"], len(self.zoned()), len(set(self.zoned()))), ("LIST_DONE", 120, 120), done)
        posts = [(path, q.get("hours")) for path, q in self.city.formal()]
        walk = next(i for i, (path, hours) in enumerate(posts) if hours and abs(float(hours) - 0.167) < 1e-6)
        self.assertEqual(sum(path == "/build/zone" for path, _ in posts[:walk]), 100)  # 重读期间一框不发
        self.assertTrue(self.last.state["deadlocks"][0]["cleared"])

    def test_deadlock_that_clears_does_not_override_the_driving_vehicle_limit(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(8))
        self.city.speed, self.city.stride = 1, 100
        with self.jam_during_send(3, drivingVehicles=5000):
            done = self.release()
        self.assertEqual((done["code"], len(self.zoned()), len(set(self.zoned()))), ("LIST_DONE", 8, 8), done)
        self.assertTrue(self.last.state["deadlocks"][0]["cleared"])
        self.assertEqual([row["frames"] for row in self.last.state["rounds"]], [3, 5])
        posts = self.city.formal()
        walk = next(i for i, (path, q) in enumerate(posts) if path == "/sim/run" and float(q.get("hours", 0)) == 0.167)
        next_walk = next(i for i in range(walk + 1, len(posts)) if posts[i][0] == "/sim/run" and posts[i][1].get("hours"))
        self.assertFalse(any(path == "/build/zone" for path, _ in posts[walk:next_walk]))

    def test_deadlock_with_water_outage_stops_without_advancing_to_recheck(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(8))
        self.city.speed, self.city.stride = 1, 100
        read = self.city.get

        def water_outage(path, query):
            reply = read(path, query)
            if path == "/city/facts" and query.get("sections") == "water,electricity":
                reply["sections"]["water"]["data"]["buildingsWithoutWater"] = int(len(self.zoned()) >= 3)
            return reply

        with patch.object(self.city, "get", water_outage), self.jam_during_send(3):
            done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"], len(self.zoned())), ("STOP_LINE", False, 3), done)
        self.assertIn("缺水建筑 1", " ".join(done["reason"]["reasons"]))
        self.assertIn("死锁 1", " ".join(done["reason"]["reasons"]))
        self.assertFalse(any(path == "/sim/run" and float(q.get("hours", 0)) == 0.167 for path, q in self.city.formal()))

    def test_frames_missing_at_midround_readback_are_rescheduled_at_most_once(self):
        self.build_city(frames=8)
        self.zone_list(self.frames_of(8))
        self.city.speed, self.city.stride = 1, 100
        self.city.deaf = {(40, 0): 1, (80, 0): 3}
        with self.jam_during_send(3):
            done = self.release()
        self.assertEqual(done["code"], "LIST_PARTIAL", done)
        self.assertEqual(self.zoned().count((40, 0)), 2)
        self.assertEqual(self.zoned().count((80, 0)), 2)
        self.assertEqual({op: s for op, s in self.states().items() if s != "已划"}, {"A002": "挡住"})
        self.assertIn("READBACK_MISMATCH", done["reason"])
        self.assertEqual([row["frames"] for row in self.last.state["rounds"]], [6, 1])

    def test_afternoon_deadlock_that_clears_preserves_the_evening_release(self):
        with patch.dict(PACE):
            del PACE["interval_hours"]
            self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.city.speed, self.city.stride = 1, 100
        at = self.city.frame + round(3 * FPH)
        read = self.city.get

        def reading(path, query):
            reply = read(path, query)
            if path == "/city/vehicles":
                reply["deadlocks"]["count"] = int(at <= self.city.frame < at + FPH / 10)
            return reply

        with patch.object(self.city, "get", reading):
            done = self.release()
        self.assertEqual(done["code"], "LIST_DONE", done)
        self.assertTrue(self.last.state["deadlocks"][0]["cleared"])
        day, hour = self.last.state["rounds"][0]["game_time"].split()
        self.assertEqual(day, "2027-01-01")
        self.assertGreaterEqual(int(hour.split(":")[0]), 19)

    def test_one_building_without_water_stops_before_sending(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.city.icons = [{"type": "Water Notification", "target": {"index": 1, "version": 1}}]
        done = self.release()
        self.assertEqual(done["code"], "STOP_LINE", done)
        self.assertIn("缺水建筑 1", json.dumps(done["reason"], ensure_ascii=False))
        self.assertEqual(self.zoned(), [])

    def test_roads_in_the_list_refuse_the_whole_list(self):
        self.build_city(frames=4)
        for foreign in ("L2", "F5", "没有这个框"):
            self.zone_list([*self.frames_of(4), foreign])
            done = self.release()
            self.assertEqual(done["code"], "LIST_INVALID", done)
            self.assertIn(foreign, done["reason"])
        self.assertEqual(self.city.posts, [])

    def test_high_density_is_left_out_and_the_rest_is_released(self):
        plan = sample()
        plan["zones"][1].update(zone="Commercial High", density="high")
        self.build_city(zones=[plan["zones"][0], ], frames=0)
        path = self.plan_path
        doc = json.loads(path.read_text(encoding="utf-8"))
        next(z for z in doc["zones"] if z["id"] == "Z2").update(zone="Commercial High", density="high")
        self.write_plan(doc)
        self.approve(zoning_release=PACE)
        self.zone_list(["Z1", "Z2", "Z3"])
        self.next_orders()
        done = self.release()
        self.assertEqual(done["code"], "LIST_PARTIAL", done)
        self.assertEqual([q["zone"] for p, q in self.city.formal() if p == "/build/zone"], ["Residential Low", "Residential Medium"])
        self.assertIn("TIA", "\n".join(self.last.receipt(done)))

    def test_changed_plan_and_foreign_lock_send_nothing(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        work_order_lock.acquire(save_id="sample-plan-save", run_id="other", wo_id="plan-a-p1", synthetic=True, revision=1, lock_path=self.lock_path)
        self.assertEqual(self.release()["code"], "LOCK_BUSY")
        self.assertTrue(self.lock_path.exists())
        self.lock_path.unlink()
        doc = json.loads(self.plan_path.read_text(encoding="utf-8"))
        doc["zones"][0]["rect"][2] -= 8
        self.plan_path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(self.release()["code"], "APPROVAL_STALE")
        self.assertEqual(self.zoned(), [])

    def test_red_audit_waits_a_day_then_leaves_the_game_running(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.city.speed, self.city.stride, self.red = 1, 5000, ["NON_FORECAST_CRITICAL"]
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("AUDIT_BLOCKED", True), done)
        self.assertEqual((self.zoned(), len(self.audits)), ([], 24))
        self.assertEqual(len({s["run_id"] for s, _ in self.captures}), 24)

    def test_heavy_traffic_waits_with_the_game_running_and_says_for_what(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.city.speed, self.city.stride, self.city.driving = 1, 20_000, 700  # 每千人 35，线是 30
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("RELEASE_WAIT", True), done)
        self.assertIn("行驶 700/600", "\n".join(self.last.receipt(done)))
        self.assertEqual(self.zoned(), [])

    def test_population_cap_counts_the_phase_the_frame_belongs_to(self):
        self.build_city(frames=4)
        doc = json.loads(self.plan_path.read_text(encoding="utf-8"))
        doc["phases"][0]["population_add_max"] = 4  # 第 1 期只差一口气，第 2 期照放
        self.write_plan(doc)
        self.approve(zoning_release=PACE)
        self.next_orders()
        self.zone_list([*self.frames_of(4), "Z3"])
        done = self.release()
        rows = {r["op"]: r["code"] for r in json.loads((self.dir / "campaign/plan-a/zones/list-1/frames.json").read_text(encoding="utf-8"))}
        self.assertEqual((rows["A000"], rows["Z3"]), ("", ""), done)  # 商业不带人口，第 2 期不受影响
        self.assertIn("POPULATION_CAP", rows.values())

    def test_population_cap_counts_homes_zoned_but_not_moved_in(self):
        """同一张清单拆成几轮和一轮放完，放的一样多，也和 check 说的一样。"""
        def capped(size: int) -> None:
            self.setUp()
            self.build_city(frames=24)
            doc = json.loads(self.plan_path.read_text(encoding="utf-8"))
            doc["phases"][0]["population_add_max"] = 40  # 到 32 人停；一框低密 0.16 ha 估 9×1.73×0.16≈2.5 人，放得下 12 框
            self.write_plan(doc)
            self.approve(zoning_release={**PACE, "batch_ha": size, "housing_ha": size})
            self.next_orders()
        homes = lambda states: sum(s == "已划" and int(op[1:]) % 3 > 0 for op, s in states.items())
        for size, rounds in ((100, 1), (1, 4)):
            with self.subTest(batch_ha=size):
                capped(size)
                self.zone_list(self.frames_of(24))
                told = next(i for i in self.job().check()["problems"] if i["code"] == "POPULATION_CAP")
                self.assertEqual(self.release()["code"], "LIST_PARTIAL")
                self.assertEqual((homes(self.states()), len(told["ops"]), len(self.baselines)), (12, 4, rounds))
        # 先放的 6 框都长出楼来。桥读数显示全城含迁入人口增加 25，按实测增量扣额度。
        capped(100)
        self.zone_list(self.frames_of(9))
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.city.cells = [[x, z, zone, int(zone >= 0)] for x, z, zone, _ in self.city.cells]
        before = self.city.get("/city/overview", {})["populationWithMoveIn"]
        self.city.moving_in += 25
        self.assertEqual(self.city.get("/city/overview", {})["populationWithMoveIn"] - before, 25)
        self.zone_list(self.frames_of(24))
        with patch.object(pe, "_own_people", return_value=(25, "")):
            self.assertEqual(self.release()["code"], "LIST_PARTIAL")
        self.assertEqual(homes(self.states()), 6 + 2)

    def test_unreadable_unemployment_holds_homes_only(self):
        self.build_city(frames=6)
        self.zone_list(self.frames_of(6))
        self.city.unemployment = None
        self.release()
        rows = {r["op"]: (r["state"], r["code"]) for r in json.loads((self.dir / "campaign/plan-a/zones/list-1/frames.json").read_text(encoding="utf-8"))}
        self.assertEqual(rows, {op: ("挡住", "JOBLESS_UNREAD") if int(op[1:]) % 3 else ("已划", "") for op in self.frames_of(6)})
        self.city.unemployment = 2.0
        done = self.release()
        self.assertEqual(done["code"], "LIST_DONE")
        self.assertIn("4 框住宅没核小学学位", "\n".join(self.last.receipt(done)))  # 假桥不给学位
    def test_traffic_over_the_line_in_mid_batch_waits_then_goes_on(self):
        self.build_city(frames=12)
        self.zone_list(self.frames_of(12))
        self.city.speed, self.city.stride = 1, 20_000
        with self.breathing(lambda: setattr(self.city, "driving", 2000)):
            done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("RELEASE_WAIT", True), done)
        self.assertEqual([len(self.zoned())], self.sent_then)
        self.city.driving = 100
        self.raw.write_text(json.dumps(self.taken(1), ensure_ascii=False), encoding="utf-8")
        with self.breathing(lambda: setattr(self.city, "driving", 2000)):
            wait = zr.ZoneRelease.wait_gate

            def eased(job, no):  # 等的时候车流降下来
                self.city.driving = 100
                return wait(job, no)
            with patch.object(zr.ZoneRelease, "wait_gate", eased):
                done = self.release()
        self.assertEqual(done["code"], "LIST_DONE", done)
        self.assertEqual((len(self.zoned()), len(set(self.zoned()))), (12, 12))

    def test_road_changed_while_the_game_ran_in_mid_batch_stops_the_rest(self):
        self.build_city(frames=12)
        self.zone_list(self.frames_of(12))
        with self.breathing(lambda: self.city.nets[-1].update(prefab="Medium Road")):
            done = self.release()
        self.assertEqual(done["code"], "NEEDS_MANUAL_CHECK", done)  # 重采后路网变了，骨架要重看
        self.assertEqual([len(self.zoned())], self.sent_then)

    def test_receipt_does_not_claim_the_game_is_paused_when_it_never_was(self):
        self.city.speed, self.city.stride = 1, 100
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.plan_path.with_name("plan-a-verdicts.json").unlink()
        done = self.release()
        text = "\n".join(self.last.receipt(done))
        self.assertEqual(self.city.speed, 1)
        self.assertIn("游戏：这次没有动过暂停状态", text)


class PopupTests(ZoneCase):
    def setUp(self):
        super().setUp()
        self.city = PopupCity()
        self.build_city(frames=8)
        self.zone_list(self.frames_of(8))
        self.city.speed, self.city.stride = 1, 100

    def test_initial_milestone_is_left_to_the_player(self):
        self.city.show_popup(milestone=True)
        frame = self.city.frame
        done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("POPUP_NEEDS_MAYOR", False, 0), done)
        self.assertEqual(self.city.frame, frame)
        self.assertEqual(self.city.posts, [])
        self.assertTrue(self.city.pending_milestone)

    def test_milestone_at_handoff_is_left_to_the_player(self):
        finish = zr.ZoneRelease.finish
        issued = []

        def end_with_popup(job, code):
            self.city.show_popup(milestone=True)
            self.city.popup_speed = 1
            before = len(self.city.posts)
            result = finish(job, code)
            issued.extend(self.city.posts[before:])
            return result

        with patch.object(zr.ZoneRelease, "finish", end_with_popup):
            done = self.release()

        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("LIST_DONE", False, 0), done)
        self.assertTrue(self.city.pending_milestone)
        self.assertEqual(issued, [])

    def test_running_at_handoff_needs_no_control_request(self):
        finish = zr.ZoneRelease.finish
        issued = []

        def end_with_running_simulation(job, code):
            self.city.speed = 2
            before = len(self.city.posts)
            result = finish(job, code)
            issued.extend(self.city.posts[before:])
            return result

        with patch.object(zr.ZoneRelease, "finish", end_with_running_simulation):
            done = self.release()

        self.assertEqual((done["code"], done["simulation"]["paused"], self.city.speed), ("LIST_DONE", False, 2), done)
        self.assertEqual(issued, [])

    def test_new_deadlock_at_handoff_keeps_pause_and_reports_stop_line(self):
        finish = zr.ZoneRelease.finish
        issued = []

        def end_with_deadlock(job, code):
            self.city.deadlocks = 1
            self.city.deadlock_items = [{"vehiclesInLoop": 2}]
            before = len(self.city.posts)
            result = finish(job, code)
            issued.extend(self.city.posts[before:])
            return result

        with patch.object(zr.ZoneRelease, "finish", end_with_deadlock):
            done = self.release()

        self.assertEqual((done["code"], done["reason"]["deadlocks"], self.city.speed), ("STOP_LINE", 1, 0), done)
        self.assertEqual(issued, [])

    def test_unknown_popup_during_a_breath_logs_finished_frames_before_resuming(self):
        with self.breathing(lambda: setattr(self.city, "pop_at", self.city.frame + 200)):
            done = self.release()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("POPUP_NEEDS_MAYOR", False), done)
        sent = len(self.zoned())
        self.assertTrue(0 < sent < 8)
        self.assertEqual(sum(state == "已划" for state in self.states().values()), sent)
        log = self.dir / "city-log.md"
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)
        receipt = "\n".join(self.last.receipt(done))
        self.assertIn(f"这次划上 {sent} 框", receipt)
        self.assertIn("在游戏里处理掉那个弹窗，再跑", receipt)
        self.city.forced = None
        done = self.release()
        self.assertEqual((done["code"], len(self.zoned()), len(set(self.zoned()))), ("LIST_DONE", 8, 8), done)
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 2)


class NightTests(ZoneCase):
    def test_housing_at_night_needs_the_mayors_words(self):
        for allowed in (False, True):
            with self.subTest(allowed=allowed):
                self.setUp()
                self.city.frame = round((24 + 1) * FPH)  # 凌晨 1 点
                self.build_city(frames=4, release={"housing_night": True} if allowed else {})
                self.zone_list(self.frames_of(4))
                done = self.release()
                self.assertEqual(done["code"], "LIST_DONE", done)
                self.assertTrue(all((hour < 8) == allowed for hour in self.city.zoned_at), self.city.zoned_at)
                notes = [s["result"].get("housing_night") for s in self.order(1)["steps"] if s["expect"].get("zone") == "Residential Low"]
                self.assertEqual([bool(n) for n in notes], [allowed] * len(notes))

    def test_housing_night_without_a_basis_is_refused(self):
        with self.assertRaises(pe.Halt) as stopped:
            bc.release_rules({"housing_night": True})
        self.assertEqual(stopped.exception.code, "ZONING_RELEASE_INVALID")

    def test_housing_left_over_when_the_clock_passes_midnight_waits_for_morning(self):
        self.city.frame = round(21.6 * FPH)
        self.build_city(frames=6)
        self.zone_list(self.frames_of(6))
        slow = iter(range(0, 10**9, 130))  # 每看一次表就过 130 秒：发一框换一次气
        with patch.object(zr.time, "monotonic", lambda: next(slow)):
            done = self.release()
        self.assertEqual(done["code"], "LIST_DONE", done)
        homes = [hour for hour, (_, q) in zip(self.city.zoned_at, [p for p in self.city.formal() if p[0] == "/build/zone"]) if "Residential" in q["zone"]]
        self.assertTrue(homes and all(hour >= 8 for hour in homes), homes)
        self.assertLess(min(homes), 21)  # 有几框等到了早上

    def test_unemployment_line_can_only_be_tightened(self):
        self.assertEqual(bc.release_rules({"unemployment_max": 8, "basis": "市长原话"}), {"unemployment_max": 8})
        with self.assertRaises(pe.Halt):
            bc.release_rules({"unemployment_max": 12, "basis": "市长原话"})
        self.build_city(frames=2, release={"unemployment_max": 5})
        self.zone_list([*self.frames_of(2), "Z2"])
        self.city.open_jobs()
        self.city.unemployment = 7.0
        job = self.job()
        job.release()
        job.state, job.frame = {"save_id": "sample-plan-save", "synthetic": True}, 100
        with job.campaign_lock(1):
            self.assertFalse(job.jobless())
            job.frame += round(13 * FPH)
            self.assertTrue(job.jobless())


class MemberLockTests(ZoneCase):
    def test_a_check_while_sending_leaves_the_lock_alone(self):
        self.build_city(frames=6)
        self.zone_list(self.frames_of(6))
        found = []

        def look():
            if len(self.zoned()) == 3:
                found.extend(i["code"] for i in self.job().check()["problems"] if i["when"] == "现在")
        self.city.after_zone = look
        done = self.release()
        self.assertEqual((done["code"], len(self.zoned())), ("LIST_DONE", 6), done)
        self.assertIn("LOCK_BUSY", found)

    def test_a_lock_left_by_another_list_names_the_command_to_finish_first(self):
        self.build_city(frames=6)
        self.zone_list(self.frames_of(3))
        other = self.second_list(self.frames_of(3, 3))
        self.killed_after(2)
        done = self.release(other)
        self.assertEqual(done["code"], "LOCK_LEFTOVER", done)
        self.assertIn("list-1.json", done["reason"])
        self.assertIn("LOCK_LEFTOVER", [i["code"] for i in self.job(other).check()["problems"]])
        self.assertTrue(self.lock_path.exists())
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(self.release(other)["code"], "LIST_DONE")

    def test_ordinary_executor_rejects_a_batch_lock(self):
        self.build_city(frames=2)
        lock = work_order_lock.acquire(save_id="sample-plan-save", run_id="r", wo_id="plan-a-zones-x", synthetic=True, revision=5, lock_path=self.lock_path)
        try:
            bridge = pe._Bridge(bridge_guard.WRITER_ROLE, lock["token"], self.city)
            ordinary = {**self.order(1), "run_id": "r", "revision": 5}
            with self.assertRaises(pe.Halt) as stopped:
                pe._check_lock(ordinary, bridge)
            self.assertEqual(stopped.exception.code, "LOCK_MISMATCH")
        finally:
            work_order_lock.release(lock["token"], lock_path=self.lock_path)

    def test_batch_orders_match_the_current_run_revision_and_selected_phase(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(2))
        job = self.job()
        order = self.order(1)
        job.who.update({k: order[k] for k in ("save_id", "synthetic", "run_id", "revision")})
        job.check_batch_order(1, order)
        for fields in ({"phase": 2}, {"wo_id": "other"}, {"run_id": "other"}, {"revision": 99}, {"save_id": "other"}, {"synthetic": False}, {"plan_sha256": "other"}):
            with self.subTest(fields=fields), self.assertRaises(pe.Halt) as stopped:
                job.check_batch_order(1, {**order, **fields})
            self.assertEqual(stopped.exception.code, "LOCK_MISMATCH")

    def test_foreign_order_replacing_cached_member_is_recompiled_without_adopting_its_identity(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(2), self.frames_of(2, 2))
        self.assertTrue(self.release(batch="b1")["ok"])
        order = self.order(1)
        pe._save(self.last.order_path(1), {**order, "run_id": "external-compiler"})

        done = self.release()

        self.assertEqual((done["code"], len(self.zoned())), ("LIST_DONE", 4), done)
        snapshot, lock = self.captures[-1]
        self.assertEqual(self.order(1)["revision"], order["revision"] + 1)
        self.assertEqual(self.order(1)["run_id"], snapshot["run_id"])
        self.assertEqual(snapshot["run_id"], lock["run_id"])
        self.assertNotIn(lock["run_id"], {order["run_id"], "external-compiler"})

    def test_capture_with_foreign_run_id_stops_before_compiling_or_sending(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(2))
        original, capture = self.order(1), bc.capture_snapshot.capture

        def wrong_capture(**options):
            snapshot, receipt = capture(**options)
            return {**snapshot, "run_id": "foreign-snapshot"}, receipt

        with patch.object(bc.capture_snapshot, "capture", wrong_capture):
            done = self.release()

        self.assertEqual((done["code"], self.zoned(), self.baselines), ("LOCK_MISMATCH", [], []), done)
        current = self.order(1)
        for key in ("run_id", "revision", "snapshot_sha256", "steps"):
            self.assertEqual(current[key], original[key])
        self.assertFalse(self.lock_path.exists())

    def test_two_fresh_orders_with_different_runs_recompile_together_before_sharing_lock(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(1), ["Z2"])
        self.assertTrue(self.release(batch="b1")["ok"])
        self.assertTrue(self.release(batch="b2")["ok"])
        first, second = self.order(1), self.order(2)
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.zone_list([*self.frames_of(1, 1), "Z3"])

        done = self.release()

        self.assertEqual((done["code"], len(set(self.zoned()))), ("LIST_DONE", 4), done)
        snapshot, lock = self.captures[-1]
        self.assertEqual(self.order(1)["revision"], 2)
        self.assertEqual(self.order(2)["revision"], 2)
        self.assertEqual({self.order(p)["run_id"] for p in (1, 2)}, {lock["run_id"]})
        self.assertEqual(snapshot["run_id"], lock["run_id"])
        self.assertNotIn(lock["run_id"], {first["run_id"], second["run_id"]})


DAY = check_table.DAY_FRAMES
SKELETON, RIDERS, FREIGHT, AQUIFER = check_table.PEOPLE


class InheritTests(unittest.TestCase):
    """市长 2026-12-26「可以」的沿用口径，每条一个该沿用、一个不该沿用。"""

    def setUp(self) -> None:
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.seen = check_table.Now("city", False, 7, 10 * DAY, "2029-01-10 03:47", "路网甲", "工业甲", "取水甲", "b1", {}, snapshot_id="snapshot-7a")

    def look(self, metric: str, now=None, **fields) -> None:
        now = now or self.seen
        item = {"metric": metric, "conclusion": "已确认", "basis": "桥读数 01-10 03:47：都通", "checked_by": "主控", "revision": str(now.revision), "proxy": False}
        if metric not in check_table.PEOPLE:
            item["snapshot_id"] = now.snapshot_id
        item.update(fields)
        (self.dir / "v.json").write_text(json.dumps({"save_id": "city", "items": [item]}, ensure_ascii=False), encoding="utf-8")
        book = self.book()
        book.absorb(now)
        self.errors = book.errors

    def book(self, floor: int = 0) -> check_table.Verdicts:
        return check_table.Verdicts(self.dir / "v.json", self.dir / "looked.json", floor)

    def later(self, **changes) -> check_table.Now:
        return self.seen._replace(**{"revision": 9, "frame": self.seen.frame + DAY, "batch": "b2", **changes})

    def holds(self, metric: str, now, floor: int = 0) -> bool:
        return self.book(floor).answer(metric, now)[0] is not None

    def test_skeleton_holds_until_the_road_network_changes(self):
        self.look(SKELETON)
        self.assertTrue(self.holds(SKELETON, self.later(industry="工业乙")))
        self.assertFalse(self.holds(SKELETON, self.later(roads="路网乙")))
        self.assertFalse(self.holds(SKELETON, self.later(roads=None)))

    def test_freight_holds_until_roads_or_industry_change(self):
        self.look(FREIGHT)
        self.assertTrue(self.holds(FREIGHT, self.later()))
        for changed in ({"roads": "路网乙"}, {"industry": "工业乙"}, {"industry": None}):
            self.assertFalse(self.holds(FREIGHT, self.later(**changed)), changed)

    def test_riders_hold_for_five_game_days_counted_from_the_look(self):
        self.look(RIDERS)
        self.assertTrue(self.holds(RIDERS, self.later(frame=self.seen.frame + 5 * DAY, roads="路网乙")))
        self.book().absorb(self.later(frame=self.seen.frame + 4 * DAY))  # 中途又跑过一轮，不从那轮重新起算
        self.assertFalse(self.holds(RIDERS, self.later(frame=self.seen.frame + 5 * DAY + 1)))

    def test_resources_hold_only_when_the_batch_stays_off_them(self):
        self.look(AQUIFER)
        self.assertTrue(self.holds(AQUIFER, self.later()))
        rects = {"Z1": [0, 0, 8, 8]}
        for land in ({"沃土": ["Z1"]}, None):
            self.assertFalse(self.holds(AQUIFER, self.later(resources=land, rects=rects)), land)
        self.look(AQUIFER, self.seen._replace(listed={"b1": {}, "b2": rects}), basis="两批新地块都看过", batches=["b1", "b2"])
        now = self.later(revision=7, frame=self.seen.frame + FPH, resources={"沃土": ["Z1"]}, rects=rects)
        self.assertTrue(self.holds(AQUIFER, now))  # 人专门看过这几框
        self.assertFalse(self.holds(AQUIFER, now._replace(rects={"Z1": [0, 0, 16, 8]})))  # 框改大了
        self.assertFalse(self.holds(AQUIFER, now._replace(frame=self.seen.frame + 13 * FPH)))  # 不是本轮看的

    def test_a_look_answers_the_list_that_was_asked_about(self):
        one, two = {"Z1": [0, 0, 8, 8]}, {"Z2": [8, 0, 16, 8]}
        book = self.book()
        book.ask("list-1.json", {"b1": one})
        self.look(AQUIFER, self.seen._replace(zones="list-2.json", rects=two, listed={"b1": two}))  # 答的是清单 1，先被清单 2 读到
        now = self.seen._replace(resources={"沃土": ["Z1"]}, rects=one)
        self.assertTrue(self.holds(AQUIFER, now))
        self.assertFalse(self.holds(AQUIFER, now._replace(resources={"沃土": ["Z2"]}, rects=two)))

    def test_industry_zoned_by_this_run_in_this_batch_is_expected(self):
        self.look(FREIGHT)
        now = self.seen._replace(frame=self.seen.frame + FPH, industry="工业乙")
        self.assertFalse(self.holds(FREIGHT, now))
        self.assertTrue(self.holds(FREIGHT, now._replace(industry_after=lambda frame: "工业甲")))
        self.assertFalse(self.holds(FREIGHT, now._replace(industry_after=lambda frame: "别人也放了")))

    def test_traffic_is_looked_at_again_after_half_a_day_in_the_same_revision(self):
        self.look(check_table.TRAFFIC)
        self.assertTrue(self.holds(check_table.TRAFFIC, self.seen._replace(frame=self.seen.frame + 11 * FPH)))
        self.assertFalse(self.holds(check_table.TRAFFIC, self.seen._replace(frame=self.seen.frame + 13 * FPH)))

    def test_traffic_and_water_require_the_same_snapshot_and_revision(self):
        for metric in (check_table.TRAFFIC, check_table.WATER):
            with self.subTest(metric=metric):
                self.look(metric)
                self.assertTrue(self.holds(metric, self.seen))
                self.assertFalse(self.holds(metric, self.seen._replace(snapshot_id="snapshot-7b")))
                self.assertFalse(self.holds(metric, self.seen._replace(revision=8)))

    def test_a_look_counts_from_the_last_time_the_file_was_read(self):
        """快照是几天前的：check 列出要看的，人看完写上，时刻从那次 check 算，不从旧快照算。"""
        self.book().absorb(self.seen, (self.seen.frame + 4 * DAY, "2029-01-14 03:47"))
        (self.dir / "v.json").write_text(json.dumps({"save_id": "city", "items": [{"metric": RIDERS, "conclusion": "已确认", "basis": "看过", "checked_by": "主控",
                                                                                      "revision": "7", "proxy": False}]}), encoding="utf-8")
        self.book().absorb(self.seen, (self.seen.frame + 6 * DAY, "2029-01-16 03:47"))
        self.assertTrue(self.holds(RIDERS, self.later(frame=self.seen.frame + 9 * DAY)))
        self.assertFalse(self.holds(RIDERS, self.later(frame=self.seen.frame + 9 * DAY + 1)))

    def test_only_a_persons_good_verdict_on_this_timeline_is_inherited(self):
        self.look(SKELETON)
        self.assertFalse(self.holds(SKELETON, self.later(save_id="别的城")))
        self.assertFalse(self.holds(SKELETON, self.later(frame=self.seen.frame - 1)))
        self.assertFalse(self.holds(SKELETON, self.later(), floor=8))
        self.look(SKELETON, conclusion="异常", basis="断了一截")
        self.assertFalse(self.holds(SKELETON, self.later()))
        for bad in ({"checked_by": "程序自动填（zone_release）"}, {"basis": "桥读数 01-09 20:00：抄上一轮的"}, {"proxy": None}):
            self.look(FREIGHT, **bad)
            self.assertTrue(self.errors, bad)
            self.assertFalse(self.holds(FREIGHT, self.seen), bad)
        self.look(FREIGHT, self.seen._replace(revision=6), revision="7")  # 不是这一轮写的
        self.assertFalse(self.holds(FREIGHT, self.seen))

    def test_the_table_says_which_look_is_reused_and_why(self):
        self.look(SKELETON)
        filler = check_table.Filler({}, self.later(), self.book(), "unlimited", [], 0)
        with patch.object(check_table.audit_city_systems, "audit", return_value={"issues": []}):
            row = filler([{"metric": SKELETON, "domain": "路网"}])["items"][0]
        self.assertEqual((row["conclusion"], row["revision"], row["proxy"]), ("已确认", "9", True))
        for text in ("沿用 r7 的结论", "本轮没有重看", "路网没变", "当时读数 01-10 03:47"):
            self.assertIn(text, row["basis"])
        self.assertTrue(row["checked_by"].startswith("程序沿用"))
        self.assertEqual(len(self.book().looked), 1)  # 沿用不算新看过一次


class FingerprintTests(unittest.TestCase):
    def road(self, **fields) -> dict:
        return {"road": {"index": 1, "version": 1}, "prefab": "Small Road", "startNode": 1, "endNode": 2, "start": xz(0, 0), "end": xz(100, 0), "controls": [], **fields}

    def digest(self, *roads) -> str:
        return check_table.roads_digest({"road_graph": {"roads": list(roads)}, "rail_graph": {"roads": []}})

    def test_rebuilding_keeps_the_fingerprint_and_real_changes_do_not(self):
        next_road = self.road(startNode=2, endNode=3, start=xz(100, 0), end=xz(200, 0))
        before = self.digest(self.road(), next_road)
        rebuilt = self.digest({**next_road, "road": {"index": 90, "version": 4}, "startNode": 72, "endNode": 73},
                              self.road(road={"index": 91, "version": 1}, startNode=71, endNode=72))
        self.assertEqual(before, rebuilt)
        for changed in (self.road(prefab="Medium Road"), self.road(start=xz(100, 0), end=xz(0, 0), startNode=2, endNode=1), self.road(endNode=9), self.road(end=xz(104, 0))):
            self.assertNotEqual(before, self.digest(changed, next_road), changed)
        self.assertIsNone(check_table.roads_digest({"road_graph": {"roads": []}}))

    def test_same_position_and_degrees_cannot_hide_rewired_nodes(self):
        west = self.road(startNode=1, endNode=11, start=xz(-100, 0), end=xz(0, 0))
        east = self.road(startNode=11, endNode=2, start=xz(0, 0), end=xz(100, 0))
        south = self.road(startNode=3, endNode=12, start=xz(0, -100), end=xz(0, 0))
        north = self.road(startNode=12, endNode=4, start=xz(0, 0), end=xz(0, 100))
        before = self.digest(west, east, south, north)
        self.assertEqual(before, self.digest(*[
            {**road, "startNode": road["startNode"] + 30, "endNode": road["endNode"] + 30}
            for road in (north, west, south, east)
        ]))
        self.assertNotEqual(before, self.digest(west, {**east, "startNode": 12}, south, {**north, "startNode": 11}))
        self.assertIsNone(check_table.roads_digest({"road_graph": {"roads": [west], "roadsMatched": 2}, "rail_graph": {"roads": []}}))

    def test_a_hub_that_upgrades_itself_is_not_a_changed_facility(self):
        """真实快照 r99、r100：同一处主楼自己从 Hub03_L3 变成 Hub01_L4，没有人施工。"""
        digest = lambda *rows: check_table.facilities_digest({"buildings": {"buildings": [
            {"prefab": prefab, "kind": "industrial", "position": {"x": x, "y": 0, "z": z}, "facingDegrees": -90.0} for prefab, x, z in rows]}})
        pump = ("WaterPumpingStation01", 491.8, 1584.2)
        before = digest(("IndustrialAgricultureHub03_L3", 4796.0, 999.7), pump)
        self.assertEqual(before, digest(("IndustrialAgricultureHub01_L4", 4796.0, 999.7), pump))
        for rows in ((("IndustrialOreHub03_L3", 4796.0, 999.7), pump), (("IndustrialAgricultureHub03_L3", 4804.0, 999.7), pump),
                     (("IndustrialAgricultureHub03_L3", 4796.0, 999.7),), (("IndustrialAgricultureHub03_L3", 4796.0, 999.7), ("WaterPumpingStation02", 491.8, 1584.2))):
            self.assertNotEqual(before, digest(*rows), rows)

    def test_buildings_an_extractor_grows_by_itself_are_not_facilities(self):
        """真实快照 r108、r109：开采区放完约 8 小时，自己长出温室和矿井，桥报 service/other。"""
        digest = lambda *rows: check_table.facilities_digest({"buildings": {"buildings": [
            {"prefab": prefab, "kind": kind, "position": {"x": x, "y": 0, "z": z}, "facingDegrees": 0.0} for prefab, kind, x, z in rows]}})
        farm = [("Agriculture Area Placeholder - Grain", "service/other", 5000.0, 800.0), ("IndustrialAgricultureHub03_L1", "industrial", 4960.0, 860.0)]
        before = digest(*farm)
        self.assertEqual(before, digest(*farm, ("ExtractorAgricultureGreenhouse03", "service/other", 5026.4, 778.1), ("ExtractorOreShaftMine02", "service/other", 1869.1, 5534.8),
                                        ("ExtractorOreDriftMine01", "service/other", 1846.1, 5658.9)))
        for rows in (farm[1:], farm[:1], [*farm, ("FerryDepot01", "service/other", 0.0, 0.0)], [(farm[0][0], farm[0][1], 5008.0, 800.0), farm[1]]):
            self.assertNotEqual(before, digest(*rows), rows)

    def test_land_on_a_resource_cell_is_found(self):
        clean = {"values": [0] * 16, "worldMin": 0, "cellSize": 100}
        data = {"gridmaps": {"groundWater": {**clean, "values": [0] * 5 + [9] + [0] * 10}}, "resource_maps": {"fertility": clean, "fish": clean}}
        self.assertEqual(check_table.on_resources(data, {"A": [100, 100, 180, 180], "B": [0, 0, 100, 100]}), {"含水层": ["A"]})
        self.assertIsNone(check_table.on_resources({"gridmaps": {}}, {"A": [0, 0, 1, 1]}))

    def test_resource_map_must_cover_the_entire_plot_with_valid_cells(self):
        solid = {"values": [1] * 4, "worldMin": 0, "worldMax": 16, "cellSize": 8}
        data = {"gridmaps": {"groundWater": solid}, "resource_maps": {"fertility": solid, "fish": solid}}
        self.assertEqual(check_table.on_resources(data, {"A": [8, 8, 16, 16]}),
                         {"含水层": ["A"], "沃土": ["A"], "渔场": ["A"]})
        for rect in ([16, 16, 24, 24], [8, 8, 24, 16], [-1, 0, 8, 8], [0, 0, float("inf"), 8]):
            self.assertIsNone(check_table.on_resources(data, {"A": rect}))
        for bad in ({"values": [1, 1, 1, None]}, {"values": [1, 1, 1, float("nan")]}, {"values": [1, 1, 1]},
                    {"cellSize": 0}, {"worldMax": 24}, {"resolution": 8}):
            data["resource_maps"]["fish"] = {**solid, **bad}
            self.assertIsNone(check_table.on_resources(data, {"A": [0, 0, 16, 16]}))


class FillTests(unittest.TestCase):
    """用真脚本跑一次体检：各项算完再填表，同一次里定总结论。"""

    def setUp(self) -> None:
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.data = json.loads((Path(__file__).parent / "fixtures" / "source_aligned_sample.json").read_text(encoding="utf-8"))
        self.data.update(save_id="city", run_id="r", synthetic=False, revision="3")

    def audit(self, table) -> dict:
        return run_audit.run(data=self.data, suite="full", save_id="city", synthetic=False, revision="3", out_dir=self.dir, timeseries=self.dir / "t.jsonl",
                             state_profile=self.dir / "profile.json", manual_check_file=table)

    def test_filling_during_the_audit_equals_a_second_audit_with_the_table(self):
        asked = []

        def fill(blind: list[dict]) -> dict:
            asked.extend(blind)
            return {"save_id": "city", "revision": "3", "snapshot_id": check_table.snapshot_id(self.data),
                    "items": [{"metric": o["metric"], "conclusion": "异常" if i == 0 else "已确认", "basis": "看过", "checked_by": "主控", "revision": "3", "proxy": False}
                                                 for i, o in enumerate(blind) if o["metric"] != check_table.MODE_METRIC]}
        once = self.audit(fill)
        self.assertTrue(asked)
        twice = self.audit(fill(asked[:]))
        for key in ("build_allowed", "build_blockers", "manual_confirmed_metrics", "manual_clearance_errors", "unobservable_blocking", "status"):
            self.assertEqual(once[key], twice[key], key)

    def filler(self, sections: dict, verdicts=None, unmatched=(), issues=()) -> dict:
        now = check_table.Now("city", False, 3, 1000, "2029-01-10 03:47", "a", "b", "c", "b1", {}, snapshot_id=check_table.snapshot_id(self.data))
        block = {"schemaVersion": 1, "gameVersion": "g", "bridgeVersion": "b", "sections": {k: {"ok": True, "data": v} for k, v in sections.items()}}
        book = check_table.Verdicts(self.dir / "v.json", self.dir / "looked.json")
        book.absorb(now)
        filler = check_table.Filler({city_facts.BLOCK: block}, now, book, "unlimited", list(unmatched), 3)  # 3：最近放成 3 框
        with patch.object(check_table.audit_city_systems, "audit", return_value={"issues": list(issues)}):
            rows = filler([{"metric": m} for m in (check_table.SUBSTATION, check_table.LAND, check_table.UPKEEP, "births_deaths_counts", "没见过的指标")])["items"]
        return {r["metric"]: r for r in rows}

    def test_readings_over_the_line_are_abnormal_even_if_someone_wrote_confirmed(self):
        lines = [{"metric": m, "conclusion": "已确认", "basis": "没问题", "checked_by": "主控", "revision": "3", "proxy": False,
                  "snapshot_id": check_table.snapshot_id(self.data)}
                 for m in (check_table.SUBSTATION, check_table.LAND, "births_deaths_counts")]
        (self.dir / "v.json").write_text(json.dumps({"save_id": "city", "items": lines}), encoding="utf-8")
        power = {"buildingsWithoutPower": 0, "buildingsWithBottleneckWarning": 0}
        good = self.filler({"electricity": power, "population": {"births": 5, "deaths": 2}})
        self.assertEqual([good[m]["conclusion"] for m in (check_table.SUBSTATION, check_table.LAND, "births_deaths_counts")], ["已确认"] * 3)
        self.assertEqual(good["births_deaths_counts"]["basis"], "主控 在 r3、游戏 2029-01-10 03:47 看：没问题")
        self.assertTrue(all(good[m]["proxy"] is False for m in (check_table.SUBSTATION, check_table.LAND)))
        self.assertEqual((good[check_table.UPKEEP]["conclusion"], good["没见过的指标"]["conclusion"]), ("未核", "未核"))
        bad = self.filler({"electricity": {**power, "buildingsWithoutPower": 3}}, unmatched=["Z1"])
        self.assertEqual([bad[m]["conclusion"] for m in (check_table.SUBSTATION, check_table.LAND, "births_deaths_counts")], ["异常", "异常", "已确认"])  # 出生死亡一项有其独立的本轮人工结论
        unknown = self.filler({"electricity": power, "population": {"births": 5, "deaths": 2}}, issues=[{"code": "NEW_CODE", "severity": "critical"}])
        self.assertEqual(unknown["births_deaths_counts"]["conclusion"], "已确认")

    def test_unregistered_bridge_values_do_not_clear_manual_gates(self):
        rows = self.filler({"electricity": {"buildingsWithoutPower": 0, "buildingsWithBottleneckWarning": 0},
                            "population": {"births": 5, "deaths": 2}})
        for metric in (check_table.SUBSTATION, check_table.LAND, "births_deaths_counts"):
            self.assertEqual(rows[metric]["conclusion"], "未核")
            self.assertEqual(rows[metric]["checked_by"], "")


class CheckTests(ZoneCase):
    def check(self, **options) -> tuple[dict, str]:
        job = self.job()
        out = job.check(**options)
        return out, "\n".join(job.check_text(out))

    def codes(self, out: dict, when: str = "现在") -> dict[str, list]:
        return {i["code"]: i["ops"] for i in out["problems"] if i["when"] == when}

    def test_everything_in_the_way_is_listed_at_once_without_touching_the_game(self):
        self.build_city(frames=40)
        lost = self.frames_of(15, 20)
        rects = {z["id"]: z["rect"] for z in json.loads(self.plan_path.read_text(encoding="utf-8"))["zones"]}
        self.city.cells = [c for c in self.city.cells if not any(pe._inside(c[0], c[1], rects[op]) for op in lost)]
        self.city.driving, self.city.deadlocks = 700, 1
        self.city.deadlock_items = [{"vehiclesQueued": 7, "locations": [{"kind": "road", "prefab": "Small Road", "position": xz(5, 6)}]}]
        self.resources = {i: 9 for i in range(256)}  # 全城都是沃土
        self.plan_path.with_name("plan-a-verdicts.json").unlink()
        self.zone_list([*self.frames_of(20), "L2", "没有这个框"], [*lost, "Z2"])
        out, text = self.check()
        found = self.codes(out)
        self.assertEqual(found["NOTHING_GENERATED"], lost)
        self.assertTrue({"LIST_INVALID", "NEEDS_MANUAL_CHECK", "STOP_LINE", "RELEASE_WAIT"} <= set(found), found)
        for words in ("骨架是否贯通", "逐线客流", "货运走哪条路", "含水层", "(5, 6)", "L2", "没有这个框", "A020"):
            self.assertIn(words, text)
        self.assertEqual(self.city.posts, [])
        self.assertFalse(self.lock_path.exists())

    def test_deadlock_or_missing_reading_blocks_check_even_with_no_other_problem(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        for reading, wording in ((1, "走约 10 游戏分钟重读"), (None, "死锁读数未核实")):
            with self.subTest(reading=reading):
                self.city.deadlocks = reading
                out, text = self.check()
                self.assertFalse(out["ok"], out)
                self.assertEqual(self.codes(out)["STOP_LINE"], self.frames_of(4))
                self.assertEqual((out["batches"][0]["can_send"], out["batches"][0]["can_send_ha"]), (0, 0))
                self.assertNotIn("TRAFFIC_OK", text)
                self.assertIn(wording, text)
        self.assertEqual(self.city.posts, [])
        self.assertFalse(self.lock_path.exists())

    def test_stopped_observation_does_not_block_ordinary_check_or_run(self):
        self.build_city(frames=1, release={"stopped_vehicles_max": 75})
        self.zone_list(self.frames_of(1))
        read = self.city.get

        def vehicles(path, query):
            reply = read(path, query)
            if path == "/city/vehicles":
                if stopped is None:
                    reply.pop("stoppedVehicles", None)
                else:
                    reply["stoppedVehicles"] = stopped
            return reply

        approval = self.plan_path.with_name("plan-a.approval.json").read_bytes()
        with patch.object(self.city, "get", vehicles):
            for stopped in (75, 80, 5000, None):
                with self.subTest(stopped=stopped):
                    out, text = self.check()
                    self.assertTrue(out["ok"], out)
                    self.assertEqual(out["batches"][0]["can_send"], 1)
                    self.assertIn(f"停驶 {stopped}" if stopped is not None else "停驶 没读到", text)
                    self.assertIn("（观察）", text)
            self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 1)
        self.assertEqual(self.plan_path.with_name("plan-a.approval.json").read_bytes(), approval)

    def test_global_approval_block_sets_every_batch_sendable_count_to_zero(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(2), self.frames_of(2, 2))
        self.approve(plan_sha256="old")

        out, _ = self.check()

        self.assertIn("APPROVAL_STALE", self.codes(out))
        self.assertEqual([(b["can_send"], b["can_send_ha"]) for b in out["batches"]], [(0, 0), (0, 0)])
        self.assertEqual(self.city.posts, [])

    def test_frame_specific_block_leaves_other_frames_sendable(self):
        self.build_city(frames=2)
        self.zone_list(self.frames_of(2))
        op = self.frames_of(1)[0]
        rect = next(s["expect"]["rect"] for s in self.order(1)["steps"] if s["op_id"] == op)
        self.city.cells = [c for c in self.city.cells if not pe._inside(c[0], c[1], rect)]

        out, _ = self.check()

        self.assertEqual(self.codes(out)["NOTHING_GENERATED"], [op])
        self.assertEqual(out["batches"][0]["can_send"], 1)

    def test_evening_reading_over_vehicle_limit_does_not_report_traffic_ok(self):
        self.build_city(frames=4)
        self.approve(zoning_release={})
        self.zone_list(self.frames_of(4))
        self.city.frame, self.city.driving = round(19 * FPH) + 100, 5000

        out, text = self.check()

        self.assertIn("RELEASE_WAIT", self.codes(out))
        self.assertIn("行驶车辆超线", text)
        self.assertNotIn("TRAFFIC_OK", text)
        self.assertEqual(out["batches"][0]["can_send"], 0)

    def test_verdicts_written_after_the_check_are_enough_to_run(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.fixture_snapshot_verdicts = False
        self.plan_path.with_name("plan-a-verdicts.json").unlink()
        self.assertEqual(self.release()["code"], "NEEDS_MANUAL_CHECK")
        self.assertEqual(self.city.posts, [])  # 缺结论时不停游戏、不采数
        for metric in check_table.PEOPLE:
            self.verdict(metric)
        partial, _ = self.check()
        self.assertIn("NEEDS_MANUAL_CHECK", self.codes(partial))
        snapshot = json.loads(self.raw.read_text(encoding="utf-8"))
        self.verdict(check_table.TRAFFIC, snapshot_id=check_table.snapshot_id(snapshot))
        out, _ = self.check()
        self.assertEqual(self.codes(out), {})
        self.fixture_snapshot_verdicts = True  # 模拟后续采集完成时也为新快照核对
        self.assertEqual(self.release()["code"], "LIST_DONE")

    def test_new_land_on_a_resource_needs_a_look_for_that_batch(self):
        self.resources = {8 * 16 + 9: 9}  # 沃土在 x 128–256、z 0–128
        self.build_city(frames=12)
        self.zone_list([op for i, op in enumerate(self.frames_of(12)) if i < 3], self.frames_of(9, 3))
        out, text = self.check()
        self.assertIn("第 b2 批", {i["when"] for i in out["problems"]})
        done = self.release()
        self.assertEqual((done["code"], len(self.zoned())), ("NEEDS_MANUAL_CHECK", 3), done)
        self.assertIn("沃土", done["reason"])
        self.verdict(AQUIFER, basis="第二批看过了", batches=["b2"])
        self.assertEqual(self.release()["code"], "LIST_DONE")

    def test_same_batch_number_does_not_carry_a_look_to_other_land(self):
        """批号一样，框不一样：换一张清单，或同一张清单后来加了框，压到资源区的都要重看。"""
        for other in (True, False):
            with self.subTest(other_list=other):
                self.setUp()
                self.resources = {8 * 16 + 9: 9}
                self.build_city(frames=12)
                self.zone_list(self.frames_of(3))
                self.assertTrue(self.release()["ok"])
                done = self.release(self.second_list(self.frames_of(9, 3)) if other else self.zone_list(self.frames_of(12)))
                self.assertEqual((done["code"], len(self.zoned())), ("NEEDS_MANUAL_CHECK", 3), done)
                self.assertIn("沃土", done["reason"])

    def test_industry_zoned_by_an_earlier_list_needs_a_new_look_at_freight(self):
        self.build_city(release={"batch_ha": 1, "housing_ha": 1}, zones=[
            {"id": f"A{i:03d}", "phase": 1, "zone": "Industrial Manufacturing" if i < 3 else "Commercial Low", "density": "low", "rect": [40 * i, 0, 40 * i + 40, 40]}
            for i in range(12)])
        self.zone_list(self.frames_of(9))
        self.assertEqual(self.release()["code"], "LIST_DONE")  # 同一批拆成两轮，第一轮放的工业不用重看
        self.assertEqual(len(self.baselines), 2)
        done = self.release(self.second_list(self.frames_of(3, 9)))
        self.assertEqual((done["code"], len(self.zoned())), ("NEEDS_MANUAL_CHECK", 9), done)
        self.assertIn("货运走哪条路", done["reason"])

    def test_status_reads_only_files(self):
        self.build_city(frames=4)
        self.zone_list(self.frames_of(4))
        self.assertIn("还没有跑过", self.job().status()[0])
        self.release()
        text = "\n".join(self.job().status())
        self.assertIn("已划 4", text)
        self.assertIn("LIST_DONE", text)
        self.assertIn("每框秒", text)


class HelpTests(unittest.TestCase):
    def test_every_stop_says_what_who_and_next(self):
        source = "".join((Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8") for name in ("zone_release.py",))
        raised = set(re.findall(r'Halt\(\s*"([A-Z_]+)"', source)) | {"BRIDGE_READ_FAILED", "SIM_ADVANCED", "SIM_HELD", "LOCK_ERROR", "BRIDGE_LOCK_NOT_HELD"}
        self.assertEqual(raised - set(zr.HELP) - set(zr.FRAME_HELP), set())
        for code in zr.HELP:
            self.assertTrue(all(zr.explain(code, "命令")), code)
