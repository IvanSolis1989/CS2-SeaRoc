"""基准档与读档回滚的离线测试：假桥照接口约定应答，不连游戏，文件都在临时目录。"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import definition_evidence  # noqa: E402
import record_metrics  # noqa: E402
import rollback_slots as rs  # noqa: E402
import sim_hold  # noqa: E402
import work_order_lock  # noqa: E402

SAVE_ID, MAYOR = "save-1", {"approved_by": "市长", "evidence": "12-22 对话"}
OPTIONS = {"unlimitedMoney": True, "unlockAll": True, "unlockMapTiles": True}
HOLD = "pre_restore_hold"
S1, S2, S3, S4, S5 = (f"pre_wo_slot_{n}" for n in range(1, 6))


class Killed(BaseException):
    """进程被杀：任何收尾代码都不该依赖它。"""


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeGame:
    """按约定应答的假桥。存档和读档都要过几次查询才完成；ticks 设为 None 表示永远不完成。"""

    def __init__(self) -> None:
        self.world = {"frame": 1000, "population": 5000, "money": 90}
        self.city, self.options, self.loaded, self.paused, self.loading = "guid-A", dict(OPTIONS), True, True, False
        self.city_name = "新港"
        self.speed, self.stop_frame = 1.0, 0  # 没暂停时的倍速；定时运行没到期的停止帧
        self.forced: str | None = None  # forcedPause："popup" / "unfocused"
        self.ticking = False  # 没暂停时帧号跟着查询往前走
        self.edits: int | None = 0  # 上次存档或读档以来桥受理的写操作；None 表示桥还没有这个读数
        self.generation, self.loaded_frame, self.instigator = 1, 1000, "start"
        self.last_save, self.last_load = None, None
        self.files: dict[str, dict] = {}
        self.save_ticks: int | None = 2
        self.load_ticks: int | None = 2
        self.save_error = False
        self.busy = False  # 自动存档正在写，读档请求会被游戏丢弃
        self.lose_reply = False  # 下一次写请求已生效，但回音丢了
        self.offline = False
        self.old_bridge = False
        self.spoil = lambda: None  # 读档完成的一刻把某项读数弄错
        self.posts: list[tuple[str, dict]] = []
        self.steps = 0

    def write_file(self, name: str, **extra) -> dict:
        self.steps += 1
        saved_at = (datetime.now().astimezone() + timedelta(milliseconds=self.steps)).isoformat() [:26] + "0+08:00"
        self.files[name] = {"name": name, "local": True, "valid": True, "lastModified": saved_at, "sessionGuid": self.city,
                            "options": {**self.options, "leftHandTraffic": False, "naturalDisasters": True},
                            "cityName": self.city_name, "guid": f"file-{self.steps}", "world": dict(self.world), **extra}
        return self.files[name]

    def tick(self) -> None:
        if self.ticking and self.loaded and not self.loading and not self.paused:
            self.world["frame"] += 1
        if self.last_save and self.last_save["status"] in ("queued", "running") and self.save_ticks is not None:
            self.save_ticks -= 1
            if self.save_ticks <= 0:
                self.save_ticks = 2
                self.steps += 1
                self.last_save.update(status="failed" if self.save_error else "completed", startedAt=f"t{self.steps}",
                                      frameIndex=self.world["frame"], error="disk" if self.save_error else None)
                if not self.save_error:
                    self.write_file(self.last_save["name"])
                    self.edits = self.edits if self.edits is None else 0
        if self.loading and self.load_ticks is not None:
            self.load_ticks -= 1
            if self.load_ticks <= 0:
                self.load_ticks, self.loading, self.loaded, self.paused = 2, False, True, True
                file = self.files[self.last_load["slot"]]
                self.world, self.city, self.city_name = dict(file["world"]), file["sessionGuid"], file["cityName"]
                self.edits = self.edits if self.edits is None else 0
                self.generation += 1
                self.loaded_frame, self.instigator = self.world["frame"], file["guid"]
                self.spoil()

    def __call__(self, *, method: str, url: str, **_) -> dict:
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        if self.offline:
            raise bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
        if method == "POST":
            self.posts.append((parts.path, query))
            reply = {"/game/save": self.save, "/game/load": self.load, "/sim/control": self.control,
                     "/sim/run": self.run}[parts.path](query)
            if self.lose_reply and parts.path.startswith("/game/"):
                self.lose_reply = False
                raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "lost")
        else:
            self.tick()
            reply = self.get(parts.path)
        code, body = reply if isinstance(reply, tuple) else (200, reply)
        return {"status": code, "body": json.dumps(body)}

    def get(self, path: str):
        if path == "/ping":
            return {"ok": True, "isLoading": self.loading, "loadGeneration": self.generation}
        if self.loading and path != "/state":
            return 409, {"error": "game is loading"}
        if path == "/state":
            session = {"loadGeneration": self.generation, "loadedFrameIndex": self.loaded_frame, "instigatorGuid": self.instigator,
                       "sessionGuid": self.city, "options": self.options, "lastSave": self.last_save, "lastLoad": self.last_load,
                       **({} if self.edits is None else {"editsSinceCheckpoint": self.edits})}
            return {"cityLoaded": self.loaded, "isLoading": self.loading, "cityName": self.city_name,
                    "simulation": {"paused": self.paused, "selectedSpeed": 0 if self.paused else self.speed,
                                   "frameIndex": self.world["frame"], "forcedPause": self.forced} if self.loaded else None,
                    **({} if self.old_bridge else {"session": copy.deepcopy(session)})}
        if path == "/city/overview":
            return {"population": self.world["population"], "money": self.world["money"]}
        if path == "/game/saves":
            hidden = ("world", "guid", *(("local", "valid", "sessionGuid") if self.old_bridge else ()))
            return {"saves": [{k: v for k, v in f.items() if k not in hidden} for f in self.files.values()]}
        raise AssertionError(path)

    def save(self, q: dict):
        self.last_save = {"name": q["name"], "status": "queued", "startedAt": None, "frameIndex": None, "error": None}
        return {"saving": True, "name": q["name"]}

    def load(self, q: dict):
        file = self.files[q["slot"]]
        if self.busy:
            return 409, {"error": "load did not start (another save/load is running); nothing was loaded"}
        if (q["expectSavedAt"], q["expectSession"]) != (file["lastModified"], file["sessionGuid"]) or (
                self.loaded and (q.get("expectFrame"), q.get("expectEdits")) != (str(self.world["frame"]), str(self.edits))):
            return 409, {"error": "expectation failed"}
        if self.loaded and (not self.paused or self.stop_frame):
            return 409, {"error": "loading needs a paused city and no timed run; nothing was loaded"}
        self.loading = True
        self.last_load = {"slot": q["slot"], "guid": file["guid"], "startedGeneration": self.generation}
        return {"loading": True, "slot": q["slot"], "savedAt": file["lastModified"], "fromFrame": 0, "loadGeneration": self.generation}

    def control(self, q: dict):
        """只改倍速，停止帧原样留着。"""
        if "speed" in q:
            self.speed = float(q["speed"])
        self.paused = q.get("paused", "").lower() == "true" or "speed" in q and self.speed <= 0
        return {"paused": self.paused, "selectedSpeed": 0 if self.paused else self.speed}

    def run(self, q: dict):
        if q.get("cancel", "").lower() != "true":
            raise AssertionError(q)
        self.stop_frame, self.paused = 0, True
        return {"cancelled": True, "paused": True}


class FakeConstructionRecovery(FakeGame):
    """Expose the native checkpoint witness through the same GET routes as the bridge."""

    def __init__(self) -> None:
        super().__init__()
        self.recovery = None
        self.definition_fences = ["BridgeToolSystem"]
        self.definition_scopes = []
        self.definition_conflict = False
        self.capabilities = [
            *definition_evidence.CONSTRUCTION_SCOPE_CAPABILITIES,
            definition_evidence.CONSTRUCTION_ATTACHMENT_CAPABILITY,
            definition_evidence.CONSTRUCTION_FOUR_CHECKS_CAPABILITY,
        ]
        self.effective_speed = 0
        self.selected_speed = None
        self.change_after_status = lambda: None

    def get(self, path: str):
        if path == "/build/tools/status":
            status = {"definitionCleanupRecovery": {"constructionCheckpoint": copy.deepcopy(self.recovery)},
                      "nativeDefinitionFences": self.definition_fences,
                      "nativeDefinitionScopes": self.definition_scopes,
                      "nativeDefinitionScopeConflict": self.definition_conflict}
            self.change_after_status()
            return status
        result = super().get(path)
        if path == "/ping":
            return {**result, "version": definition_evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION,
                    "capabilities": self.capabilities}
        if path == "/state" and self.loaded and result["simulation"] is not None:
            result["simulation"].update(effectiveSpeed=self.effective_speed, autoPauseTargetFrame=self.stop_frame)
            if self.selected_speed is not None:
                result["simulation"]["selectedSpeed"] = self.selected_speed
        return result

    def run(self, q: dict):
        if self.recovery is not None:
            return 409, {"error": "construction recovery fence prevents simulation commands"}
        return super().run(q)


class RollbackCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.logs = Path(temp.name)
        self.lock_path = self.logs / "work-order.lock"
        self.registry, self.series = self.logs / "spatial-registry.json", self.logs / "metrics" / "timeseries.jsonl"
        self.series.parent.mkdir()
        self.clock = Clock()
        patcher = patch.object(rs, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = FakeGame()
        self.captured(SAVE_ID)

    def captured(self, save_id: str, city: str = "新港", revision: int = 1, name: str | None = None, guid: str | None = None) -> Path:
        """这个 save_id 采集过一次，快照里写着城市名；新桥的采集还带血统号。"""
        file = self.logs / "snapshot" / f"raw_{name or save_id}.json"
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps({"save_id": save_id, "run_id": "cap", "synthetic": False, "revision": str(revision),
                                    "state": {"cityName": city, **({"session": {"sessionGuid": guid}} if guid else {})}}), encoding="utf-8")
        return file

    def saved(self) -> list[str]:
        return [query["name"] for path, query in self.game.posts if path == "/game/save"]

    def stuck(self) -> None:
        """WO-12 的回滚没有结果，市长关闭了它：保留档里是回滚前的进度，已固定。"""
        self.built()
        self.game.load_ticks = None
        self.refused("RESTORE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual(self.office("resolve", **MAYOR)["exit_code"], 0)
        self.game.__dict__.update(loading=False, load_ticks=2)

    def job(self, command: str, *args, wo: str = "WO-12", revision: int = 7, synthetic: bool = False, save_id: str = SAVE_ID,
            transport="fake", **options) -> dict:
        """以这张工单的身份取锁、执行、放锁。"""
        lock = work_order_lock.acquire(save_id=save_id, run_id="run", wo_id=wo, synthetic=synthetic, revision=revision,
                                       lock_path=self.lock_path)
        try:
            job = rs.Rollback(lock["token"], lock_path=self.lock_path, transport=self.game if transport == "fake" else transport)
            return getattr(job, command)(*args, **options)
        finally:
            work_order_lock.release(lock["token"], lock_path=self.lock_path)

    def office(self, command: str, *args, **options) -> dict:
        return getattr(rs.Rollback(lock_path=self.lock_path), command)(*args, **options)

    def ledger(self) -> dict:
        return work_order_lock.read_ledger(work_order_lock.ledger_path(self.lock_path)) or {}

    def local(self, tag: str, revision: int) -> None:
        """当前的登记表和时序。"""
        who = {"save_id": SAVE_ID, "run_id": "run", "synthetic": False, "revision": str(revision)}
        self.registry.write_text(json.dumps({**who, "identity": who, "city": "新港", "anchors": {tag: {"x": 1}}}), encoding="utf-8")
        self.series.write_text(json.dumps({**who, "t": "2027-03", "frame": 1000, "tag": tag}) + "\n", encoding="utf-8")

    def built(self) -> None:
        """WO-12 在 r7 存了基准，施工到 r8 失败。"""
        self.local("before", 7)
        self.assertEqual(self.job("save")["slot"], S1)
        self.local("after", 8)
        self.game.world.update(frame=9000, population=5200)
        self.game.edits = 3

    def refused(self, code: str, exit_code: int, result: dict) -> None:
        self.assertEqual((result["code"], result["exit_code"]), (code, exit_code), result)

    def loads(self) -> list:
        return [query for path, query in self.game.posts if path == "/game/load"]


class SaveTests(RollbackCase):
    def test_rotation_takes_empty_then_oldest_but_never_pinned_or_latest(self):
        self.assertEqual([self.job("save", wo=f"WO-{n}")["slot"] for n in range(1, 6)], [S1, S2, S3, S4, S5])
        self.assertEqual(self.office("pin", S1, "WO-1")["exit_code"], 0)
        self.assertEqual(self.job("save", wo="WO-6")["slot"], S2)  # 最旧的被固定，选次旧
        self.refused("PINNED_BY_OTHER", 2, self.office("unpin", S1, "WO-9"))
        for slot in (S3, S4, S5):
            self.office("pin", slot, "WO-1")
        sent = len(self.game.posts)
        full = self.job("save", wo="WO-7")  # 只剩最近一份
        self.refused("NO_FREE_SLOT", 2, full)
        self.assertIn(f"{S1} 由 WO-1 固定", full["reason"])  # 说得出哪个槽归谁
        self.assertEqual(len(self.game.posts), sent)
        self.office("unpin", S1, "WO-1")
        self.assertEqual(self.job("save", wo="WO-7")["slot"], S1)

    def test_unregistered_files_are_kept_and_other_cities_come_last(self):
        self.captured("save-2")
        self.game.write_file(S1)  # 没有登记过的旧档
        self.assertEqual([self.job("save")["slot"] for _ in range(4)], [S2, S3, S4, S5])
        self.game.city = "guid-B"
        self.assertEqual(self.job("save", save_id="save-2")["slot"], S2)
        self.game.write_file(S3)  # 玩家的快速存档写进了本来最旧的槽
        self.assertEqual(self.job("save", save_id="save-2")["slot"], S4)
        self.assertEqual(self.job("save", save_id="save-2")["slot"], S2)  # S5 是 save-1 仅存的一份

    def test_only_unregistered_files_left_needs_the_mayor(self):
        for slot in (S1, S2, S3, S4, S5):
            self.game.write_file(slot)
        self.game.files[S1]["world"]["frame"] = 77777
        refused = self.job("save")
        self.refused("APPROVAL_REQUIRED", 2, refused)
        self.assertIn(S1, refused["reason"][0])
        self.assertEqual((self.game.posts, self.game.files[S1]["world"]["frame"]), ([], 77777))
        self.assertEqual(self.job("save", **MAYOR)["slot"], S1)
        entry = self.ledger()["history"][-1]
        self.assertEqual((entry["action"], entry["slot"], entry["approval"]), ("save", S1, MAYOR))
        self.assertIn(S1, entry["needs"][0])
        # 登记过的槽后来被玩家写过，同样要批准；同名两份时说不清覆盖哪份，批准了也不用。
        self.game.write_file(S1)
        self.game.files["copy"] = dict(self.game.files[S2])
        self.assertIn(S3, self.job("save")["reason"][0])
        self.assertEqual(self.job("save", **MAYOR)["slot"], S3)

    def test_after_going_back_the_abandoned_baselines_are_rotated_first(self):
        for n in range(1, 6):
            self.game.world["frame"] += 100
            self.job("save", wo=f"WO-{n}")
        self.job("restore", S2, wo="WO-9", execute=True, **MAYOR)
        self.assertEqual(self.job("save", wo="WO-9", revision=8)["slot"], S3)
        self.assertEqual(self.job("save", wo="WO-9", revision=8)["slot"], S4)
        # 撤销那次回滚：S5 回到当前时间线，成为要保护的最近一份；S4 被放弃。
        self.setUp()
        for n in range(1, 6):
            self.job("save", wo=f"WO-{n}")
        self.job("restore", S1, wo="WO-9", execute=True, **MAYOR)
        self.assertEqual(self.job("save", wo="WO-9", revision=8)["slot"], S2)
        self.job("restore", HOLD, wo="WO-9", revision=8, execute=True, **MAYOR)
        self.assertEqual([self.job("save", wo="WO-9", revision=9)["slot"] for _ in range(2)], [S2, S1])

    def test_a_save_that_did_not_succeed_leaves_the_record_alone(self):
        self.built()
        before = self.ledger()
        for slot in (S2, S3, S4, S5):
            self.game.write_file(slot)
        backups = sorted((self.logs / "rollback").rglob("*.jsonl"))

        save = self.game.save

        def moved(q: dict):
            self.game.world["frame"] += 5
            return save(q)

        for name, change, code in (("存档期间没有保持暂停", {"save": moved}, "SAVE_MISMATCH"),
                                   ("写盘失败", {"save_error": True}, "SAVE_FAILED")):
            with self.subTest(name), patch.multiple(self.game, **change):
                self.refused(code, 4, self.job("save", **MAYOR))
                self.assertEqual(self.ledger(), before)
                self.assertEqual(sorted((self.logs / "rollback").rglob("*.jsonl")), backups)
        # 这次的请求没有送到：上一次留下的 failed 不是它的结果。
        with patch.object(self.game, "save", lambda q: self.game.__dict__.update(lose_reply=True)):
            self.refused("SAVE_PENDING", 3, self.job("save", **MAYOR))

    def test_a_save_without_an_answer_is_settled_by_wait_and_never_resent(self):
        self.game.lose_reply, self.game.save_ticks = True, None
        self.refused("SAVE_PENDING", 3, self.job("save"))
        self.assertEqual((self.ledger()["slots"], self.ledger()["pending"]["slot"]), ({}, S1))
        self.refused("ROLLBACK_BLOCKED", 3, self.job("save"))
        self.refused("SAVE_PENDING", 3, self.job("wait"))
        self.refused("LOCK_MISMATCH", 3, self.job("wait", save_id="other"))
        self.local("later", 7)  # 等待期间登记的内容不属于这份存档
        self.game.save_ticks = 1
        self.assertEqual(self.job("wait")["code"], "SAVED")
        self.assertEqual((len(self.game.posts), self.ledger()["pending"], self.ledger()["slots"][S1]["files"]), (1, None, []))
        self.refused("NOTHING_PENDING", 2, self.job("wait"))

    def test_conditions_that_forbid_a_save(self):
        self.job("save")
        sent = len(self.game.posts)
        for name, change, code in (
                ("未暂停", {"paused": False}, "GAME_NOT_PAUSED"),
                ("另一座城", {"city": "guid-B"}, "CITY_MISMATCH"), ("没有血统号", {"city": "0" * 32}, "SESSION_UNKNOWN"),
                ("正在加载", {"loading": True, "load_ticks": None}, "GAME_LOADING"), ("主菜单", {"loaded": False}, "CITY_NOT_READY"),
                ("上一次还没写完", {"last_save": {"name": "x", "status": "running"}, "save_ticks": None}, "SAVE_RUNNING")):
            with self.subTest(name), patch.multiple(self.game, **change):
                self.refused(code, 2, self.job("save"))
        self.registry.write_text("{broken", encoding="utf-8")
        self.refused("FILE_ERROR", 2, self.job("save"))
        self.assertEqual((len(self.game.posts), self.ledger()["pending"]), (sent, None))

    def test_a_synthetic_lock_only_works_with_an_injected_bridge(self):
        with patch.object(bridge_guard, "_urllib_transport") as real:
            for command, args in (("save", ()), ("restore", (S1,)), ("wait", ())):
                self.assertNotEqual(self.job(command, *args, synthetic=True, transport=None)["exit_code"], 0)
            lock = work_order_lock.acquire(save_id=SAVE_ID, run_id="r", wo_id="w", synthetic=True, revision=1, lock_path=self.lock_path)
            for path, rollback in (("/game/save?name=mine", False), (f"/game/save?name={S1}", True), (f"/game/load?slot={S1}", True)):
                with self.assertRaises(bridge_guard.BridgeLockError) as caught:
                    bridge_guard.guarded_request("POST", path, role="builder-ops", lock_token=lock["token"],
                                                 lock_path=self.lock_path, rollback=rollback)
                self.assertEqual(caught.exception.code, "BRIDGE_LOCK_SYNTHETIC")
            work_order_lock.release(lock["token"], lock_path=self.lock_path)
        real.assert_not_called()
        self.assertEqual(self.job("save", synthetic=True, **MAYOR)["code"], "SAVED")

    def test_the_old_bridge_still_gets_a_baseline_but_it_is_not_registered(self):
        self.game.old_bridge = True
        self.assertEqual([self.job("save")["slot"] for _ in range(6)], [S1, S2, S3, S4, S5, S1])
        done = self.job("save")
        self.assertEqual((done["code"], done["exit_code"], done["slot"]), ("SAVED_UNREGISTERED", 0, S2))
        self.assertIn("未登记", done["note"])
        self.assertEqual(self.ledger(), {})
        self.refused("SLOT_UNKNOWN", 2, self.job("restore", S2, execute=True, **MAYOR))

        sent = len(self.game.posts)
        with patch.object(self.game, "paused", False):
            self.refused("GAME_NOT_PAUSED", 2, self.job("save"))
        self.assertEqual(len(self.game.posts), sent)
        # 列表一直没有更新：说明结果未知，不留下拦住施工的记录。
        self.game.save_ticks = None
        started = self.clock.now
        self.refused("SAVE_UNCONFIRMED", 3, self.job("save"))
        self.assertGreaterEqual(self.clock.now - started, 240)
        self.assertEqual((len(self.game.posts), self.ledger()), (sent + 1, {}))
        with patch.object(self.game, "save", lambda q: (409, {"error": "no"})):
            self.refused("BRIDGE_REFUSED", 2, self.job("save"))

    def test_the_old_bridge_does_not_touch_pinned_slots_or_the_ledger(self):
        for _ in range(5):
            self.job("save")
        self.office("pin", S1, "WO-1")
        before = self.ledger()
        self.game.old_bridge = True
        self.assertEqual(self.job("save")["slot"], S2)
        self.assertEqual(self.ledger(), before)
        self.game.old_bridge = False  # 换回新桥后，被旧桥写过的槽不再是登记的那份
        self.refused("SLOT_CHANGED", 2, self.job("restore", S2, execute=True, **MAYOR))


class BriefTests(RollbackCase):
    """短暂停：save --brief 自己停下和恢复；restore 读档前清掉停止帧。"""

    def setUp(self) -> None:
        super().setUp()
        patcher = patch.object(sim_hold, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def running(self) -> None:
        self.game.paused, self.game.speed, self.game.ticking = False, 2.0, True

    def paths(self, since: int = 0) -> list[str]:
        return [path for path, _ in self.game.posts[since:]]

    def test_save_brief_resumes_only_after_the_slot_is_registered(self):
        self.running()
        control, seen = self.game.control, []

        def spy(query):
            seen.append((sorted(self.ledger().get("slots", {})), self.ledger().get("pending")))
            return control(query)

        with patch.object(self.game, "control", spy):
            result = self.job("save", brief=True)
        self.assertEqual((result["code"], result["exit_code"]), ("SAVED", 0), result)
        self.assertEqual(self.paths(), ["/sim/control", "/game/save", "/sim/control"])
        self.assertEqual(seen[-1], ([S1], None))  # 恢复时已经存完、登记完
        self.assertEqual((self.game.paused, self.game.speed), (False, 2.0))
        self.assertEqual((result["simulation"]["paused"], result["simulation"]["speed"]), (False, 2.0))
        self.assertIn("paused_seconds", result["simulation"])

    def test_save_brief_resumes_when_the_save_clearly_failed(self):
        self.running()
        self.game.save_error = True
        result = self.job("save", brief=True)
        self.refused("SAVE_FAILED", 4, result)
        self.assertEqual((self.game.paused, result["simulation"]["paused"]), (False, False))

    def test_save_brief_stays_paused_while_the_result_is_unknown(self):
        for old_bridge, code in ((False, "SAVE_PENDING"), (True, "SAVE_UNCONFIRMED")):
            with self.subTest(code):
                self.setUp()
                self.running()
                self.game.old_bridge, self.game.save_ticks = old_bridge, None
                result = self.job("save", brief=True)
                self.refused(code, 3, result)
                self.assertEqual((self.game.paused, result["simulation"]["paused"]), (True, True))
                self.assertEqual(self.paths(), ["/sim/control", "/game/save"])

    def test_only_brief_touches_the_speed_and_a_paused_game_stays_paused(self):
        self.assertEqual(self.job("save", brief=True)["simulation"]["paused"], True)
        self.assertEqual((self.game.paused, self.paths()), (True, ["/game/save"]))
        self.running()
        self.refused("GAME_NOT_PAUSED", 2, self.job("save"))
        self.assertEqual((self.game.paused, self.paths()), (False, ["/game/save"]))

    def test_save_brief_does_not_claim_a_forced_pause_stays_once_lifted(self):
        self.game.forced, save = "unfocused", self.game.save

        def lifted(query):
            reply = save(query)
            self.game.forced = None  # 切回窗口，界面恢复原速度
            self.running()
            return reply

        with patch.object(self.game, "save", lifted):
            result = self.job("save", brief=True)
        self.refused("SAVE_MISMATCH", 4, result)
        self.assertEqual((self.paths(), result["simulation"]["paused"]), (["/game/save"], False))
        self.assertIn("unfocused", result["simulation"]["note"])

    def test_wait_says_the_game_stopped_by_save_brief_was_not_released(self):
        self.running()
        self.game.save_ticks = None
        self.refused("SAVE_PENDING", 3, self.job("save", brief=True))
        self.game.save_ticks = 1
        result = self.job("wait")
        self.assertEqual((result["code"], self.game.paused), ("SAVED", True), result)
        self.assertIn("2.0 倍速", result["simulation"]["note"])

    def test_interrupting_the_old_bridge_save_request_keeps_the_game_paused(self):
        self.running()
        self.game.old_bridge, save = True, self.game.save

        def interrupted(query):
            save(query)  # 请求已经到了桥，回音还没回来
            raise KeyboardInterrupt

        with patch.object(self.game, "save", interrupted), self.assertRaises(KeyboardInterrupt):
            self.job("save", brief=True)
        self.assertEqual((self.game.paused, self.paths()), (True, ["/sim/control", "/game/save"]))
        # 桥明确拒绝时确定没有存，照常恢复。
        self.running()
        with patch.object(self.game, "save", lambda query: (409, {"error": "busy"})):
            result = self.job("save", brief=True)
        self.refused("BRIDGE_REFUSED", 2, result)
        self.assertEqual((self.game.paused, result["simulation"]["paused"]), (False, False))

    def test_restore_clears_the_unexpired_stop_frame_only_when_executing(self):
        self.built()
        self.game.stop_frame = 99999
        sent = len(self.game.posts)
        self.assertEqual(self.job("restore", S1, revision=8)["code"], "PREVIEW")
        self.assertEqual((self.paths(sent), self.game.stop_frame), ([], 99999))
        result = self.job("restore", S1, revision=8, execute=True)
        self.assertEqual(result["code"], "RESTORED", result)
        self.assertEqual(self.game.posts[sent], ("/sim/run", {"cancel": "true"}))
        self.assertEqual(self.paths(sent), ["/sim/run", "/game/save", "/game/load"])


class BindingTests(RollbackCase):
    def test_the_first_baseline_checks_which_city_is_open(self):
        for name, prepare in (("没有任何依据", lambda: self.captured(SAVE_ID).unlink()),
                              ("名字不同", lambda: setattr(self.game, "city_name", "旧港")),
                              ("依据互相矛盾", lambda: self.captured(SAVE_ID, "旧港", name="old")),
                              ("只有别的存档的依据", lambda: (self.captured(SAVE_ID).unlink(), self.captured("other"))),
                              ("同名，但采集来自另一座城", lambda: self.captured(SAVE_ID, guid="guid-Z"))):
            with self.subTest(name):
                self.setUp()
                prepare()
                self.refused("APPROVAL_REQUIRED", 2, self.job("save"))
                self.assertEqual((self.game.posts, self.ledger()), ([], {}))
                done = self.job("save", **MAYOR)
                self.assertEqual((done["code"], done["city"]), ("SAVED", self.game.city_name))
                self.assertEqual(self.ledger()["history"][-1]["approval"], MAYOR)
                self.assertEqual(self.job("save")["code"], "SAVED")  # 已经绑定，不再问
        self.setUp()
        self.captured(SAVE_ID, guid="guid-A")
        self.assertEqual(self.job("save")["code"], "SAVED")
        self.setUp()
        self.captured(SAVE_ID).unlink()
        self.local("before", 7)  # 登记表也写着城市名
        self.assertEqual(self.job("save")["code"], "SAVED")
        self.assertEqual(self.ledger()["cities"][f"{SAVE_ID}|false"],
                         {"session_guid": "guid-A", "city_name": "新港", "revision_floor": 0})
        self.captured("save-2")  # 同名，但打开的正是 save-1 登记的那座
        self.assertIn(SAVE_ID, str(self.job("save", save_id="save-2")["reason"]))

    def test_a_wrong_binding_can_be_corrected_with_approval(self):
        self.game.__dict__.update(city="guid-B", city_name="旧港")
        self.job("save", **MAYOR)
        self.game.__dict__.update(city="guid-A", city_name="新港")
        refused = self.job("save")
        self.refused("CITY_MISMATCH", 2, refused)
        for text in ("旧港", "新港", "rebind"):
            self.assertIn(text, refused["reason"])
        self.refused("APPROVAL_REQUIRED", 2, self.job("rebind", "", ""))
        done = self.job("rebind", **MAYOR)
        self.assertEqual((done["code"], done["city"], done["unregistered"]), ("REBOUND", "新港", [S1]))
        entry = self.ledger()["history"][-1]
        self.assertEqual((entry["action"], entry["approval"], entry["before"]["city_name"]), ("rebind", MAYOR, "旧港"))
        self.assertIn(S1, entry["slots"])
        # 错存的那份不再是本城的基准，也不会被悄悄盖掉。
        self.game.loaded = False
        self.refused("SLOT_UNKNOWN", 2, self.job("restore", S1, execute=True, **MAYOR))
        self.refused("CITY_NOT_READY", 2, self.job("rebind", **MAYOR))
        self.game.loaded = True
        self.assertEqual(self.job("save")["slot"], S2)
        self.refused("ALREADY_BOUND", 2, self.job("rebind", **MAYOR))

    def test_rebinding_says_what_will_be_given_up(self):
        self.stuck()
        self.captured("save-2", "旧港")
        self.game.__dict__.update(city="guid-B", city_name="旧港")
        self.job("save", save_id="save-2", wo="B-1", revision=1)
        refused = self.job("rebind", "", "", revision=9)
        self.refused("APPROVAL_REQUIRED", 2, refused)
        for text in ("save-2", S1, HOLD, "没有完成的回滚"):  # 已归别的 save_id；要退出登记的槽；唯一的回滚前进度
            self.assertIn(text, str(refused["reason"]))
        self.assertNotIn(S2, str(refused["reason"]))
        self.assertEqual(self.job("rebind", revision=9, **MAYOR)["unregistered"], [HOLD, S1])
        self.assertEqual(self.ledger()["history"][-1]["needs"], refused["reason"])


class RestoreTests(RollbackCase):
    def test_own_baseline_comes_back_without_approval_and_moves_the_revision_up(self):
        self.built()
        abandoned = self.registry.read_bytes(), self.series.read_bytes()
        preview = self.job("restore", S1, revision=8)
        self.assertEqual((preview["city"], preview["unsaved_edits"]), ("新港", 3))
        self.assertIn("手工", preview["note"])
        self.assertEqual((preview["code"], preview["discard_frames"], preview["needs_approval"], self.loads()), ("PREVIEW", 8000, [], []))

        done = self.job("restore", S1, revision=8, execute=True)
        self.assertEqual((done["code"], done["new_revision"], done["discarded_frames"], done["undo"]), ("RESTORED", 9, 8000, HOLD))
        self.assertEqual(self.loads(), [{"slot": S1, "expectSavedAt": self.game.files[S1]["lastModified"],
                                         "expectSession": "guid-A", "expectFrame": "9000", "expectEdits": "0"}])
        self.assertEqual((self.game.world["frame"], self.game.options), (1000, OPTIONS))
        self.assertEqual((self.game.files[HOLD]["world"]["frame"], self.ledger()["slots"][HOLD]["pinned_by"]), (9000, None))
        # 登记表换回并改绑新号，时序原样换回；被放弃的那份找得到。
        registry = json.loads(self.registry.read_text(encoding="utf-8"))
        self.assertEqual((list(registry["anchors"]), registry["revision"], registry["identity"]["revision"]), (["before"], "9", "9"))
        self.assertEqual(json.loads(self.series.read_text(encoding="utf-8"))["tag"], "before")
        kept = Path(done["abandoned"])
        self.assertEqual(((kept / self.registry.name).read_bytes(), (kept / self.series.name).read_bytes()), abandoned)

        # 旧号的锁再也取不到；新号可以。再恢复一次仍往上加。
        for revision in (7, 8):
            with self.assertRaises(work_order_lock.LockError):
                self.job("save", revision=revision)
        self.assertEqual(self.job("restore", S1, revision=9, execute=True)["new_revision"], 10)
        self.assertEqual(self.job("save", revision=10)["slot"], S2)

    def test_every_known_revision_of_this_city_counts(self):
        self.built()
        summary = self.logs / "snapshot" / "audit_summary.json"
        summary.write_text(json.dumps({"save_id": SAVE_ID, "synthetic": False, "revision": "12"}), encoding="utf-8")
        with open(self.series, "a", encoding="utf-8") as handle:
            for save_id, revision in ((SAVE_ID, "14"), ("other", "40")):
                handle.write(json.dumps({"save_id": save_id, "synthetic": False, "revision": revision}) + "\n{bad\n")
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["new_revision"], 15)
        # 采集过但还没有登记、体检的号也算；别的城市的不算。
        self.captured(SAVE_ID, revision=17, name="latest")
        self.captured(SAVE_ID, revision=20, name="20271222-101010")
        self.captured("other", revision=60)
        self.assertEqual(self.job("restore", S1, revision=15, execute=True)["new_revision"], 21)

    def test_other_slots_need_the_mayor(self):
        self.built()
        self.job("save", wo="WO-13", revision=8)
        sent = len(self.game.posts)
        for name, slot, wo, extra in (("别的工单的槽", S1, "WO-14", {}), ("自己的槽，但会丢掉后来工单的施工", S1, "WO-12", {}),
                                      ("不存保留档", S2, "WO-13", {"skip_hold": True})):
            with self.subTest(name):
                self.refused("APPROVAL_REQUIRED", 2, self.job("restore", slot, wo=wo, revision=8, execute=True, **extra))
                self.assertTrue(self.job("restore", slot, wo=wo, revision=8, **extra)["needs_approval"])
        self.refused("APPROVAL_INCOMPLETE", 2, self.job("restore", S1, wo="WO-14", revision=8, execute=True, approved_by="市长"))
        self.assertEqual(len(self.game.posts), sent)
        self.assertEqual(self.job("restore", S1, wo="WO-14", revision=8, execute=True, **MAYOR)["code"], "RESTORED")
        entry = self.ledger()["history"][-1]
        self.assertEqual((entry["slot"], entry["approval"], entry["lock"]["wo_id"]), (S1, MAYOR, "WO-14"))

    def test_work_already_given_up_is_not_counted_again(self):
        self.built()
        self.job("save", wo="WO-13", revision=8)
        self.job("restore", S1, wo="WO-13", revision=8, execute=True, **MAYOR)
        # WO-13 的基准已在放弃的时间线上，保留档只是回滚时留下的。
        self.assertEqual(self.job("restore", S1, revision=9)["needs_approval"], [])
        self.assertEqual(self.job("restore", S1, revision=9, execute=True)["code"], "RESTORED")
        # 撤销回去以后，WO-13 的施工又在当前时间线上。
        self.setUp()
        self.built()
        self.job("save", wo="WO-13", revision=8)
        self.job("restore", S1, wo="WO-13", revision=8, execute=True, **MAYOR)
        self.job("restore", HOLD, wo="WO-13", revision=9, execute=True, **MAYOR)
        self.assertIn("WO-13", str(self.job("restore", S1, revision=10)["needs_approval"]))

    def test_the_undo_of_another_city_is_not_overwritten_silently(self):
        self.built()
        self.job("restore", S1, revision=8, execute=True)
        self.captured("save-2", "旧港")
        self.game.__dict__.update(city="guid-B", city_name="旧港")
        self.assertEqual(self.job("save", save_id="save-2", wo="B-1", revision=1)["slot"], S2)
        restore = {"save_id": "save-2", "wo": "B-1", "revision": 1}
        for text in ("新港", SAVE_ID, "WO-12"):
            self.assertIn(text, str(self.job("restore", S2, **restore)["needs_approval"]))
        self.refused("APPROVAL_REQUIRED", 2, self.job("restore", S2, execute=True, **restore))
        self.assertEqual(self.game.files[HOLD]["world"]["frame"], 9000)
        self.assertEqual(self.job("restore", S2, execute=True, **restore, **MAYOR)["code"], "RESTORED")

    def test_the_hold_undoes_a_restore_and_is_not_overwritten_first(self):
        self.built()
        self.job("restore", S1, revision=8, execute=True)
        self.refused("APPROVAL_REQUIRED", 2, self.job("restore", HOLD, revision=9, execute=True))
        saves = [path for path, _ in self.game.posts].count("/game/save")
        self.assertEqual(self.job("restore", HOLD, revision=9, execute=True, **MAYOR)["new_revision"], 10)
        self.assertEqual((self.game.world["frame"], [path for path, _ in self.game.posts].count("/game/save")), (9000, saves))
        self.assertEqual(list(json.loads(self.registry.read_text(encoding="utf-8"))["anchors"]), ["after"])

    def test_a_player_save_in_the_hold_is_not_overwritten_silently(self):
        self.built()
        self.job("restore", S1, revision=8, execute=True)
        self.job("restore", HOLD, revision=9, execute=True, **MAYOR)
        self.game.world.update(frame=20000, population=9999)
        self.game.write_file(HOLD)  # 最近存档名是保留档，玩家的快速存档写了进去
        self.game.world.update(frame=1500, population=5000)
        sent = len(self.game.posts)
        self.assertIn(HOLD, str(self.job("restore", S1, revision=10)["needs_approval"]))
        self.refused("APPROVAL_REQUIRED", 2, self.job("restore", S1, revision=10, execute=True))
        self.assertEqual((len(self.game.posts), self.game.files[HOLD]["world"]["frame"]), (sent, 20000))
        self.assertEqual(self.job("restore", S1, revision=10, execute=True, **MAYOR)["code"], "RESTORED")
        self.assertEqual([entry["action"] for entry in self.ledger()["history"][-2:]], ["save", "restore"])

        self.setUp()  # 从没登记过的保留档也一样
        self.built()
        self.game.write_file(HOLD)
        self.refused("APPROVAL_REQUIRED", 2, self.job("restore", S1, revision=8, execute=True))

    def test_an_unfinished_hold_is_only_released_by_its_own_city_or_the_mayor(self):
        self.stuck()
        self.captured("save-2")
        self.game.city = "guid-B"
        self.game.world.update(frame=50, population=10)
        self.assertEqual(self.job("save", save_id="save-2", wo="B-1", revision=1)["slot"], S2)
        self.game.loaded = False  # 主菜单恢复不需要保留档
        done = self.job("restore", S2, save_id="save-2", wo="B-1", revision=1, execute=True)
        self.assertEqual((done["code"], self.ledger()["slots"][HOLD]["pinned_by"]), ("RESTORED", rs.UNFINISHED))
        refused = self.job("restore", S2, save_id="save-2", wo="B-1", revision=2, execute=True, **MAYOR)
        self.refused("HOLD_PINNED", 2, refused)
        self.assertIn(SAVE_ID, refused["reason"])

        self.refused("APPROVAL_REQUIRED", 2, self.office("unpin", HOLD, "anything"))
        self.refused("APPROVAL_REQUIRED", 2, self.office("unpin", HOLD, rs.UNFINISHED))
        self.assertEqual((self.game.files[HOLD]["world"]["frame"], self.ledger()["slots"][HOLD]["pinned_by"]), (9000, rs.UNFINISHED))
        self.assertEqual(self.office("unpin", HOLD, "WO-12", **MAYOR)["code"], "UNPINNED")
        entry = self.ledger()["history"][-1]
        self.assertEqual((entry["action"], entry["approval"], entry["slot"]), ("unpin", MAYOR, HOLD))

    def test_its_own_city_releases_the_hold_when_a_later_restore_succeeds(self):
        self.stuck()
        self.game.loaded = False
        self.assertEqual(self.job("restore", S1, revision=9, execute=True)["code"], "RESTORED")
        self.assertIsNone(self.ledger()["slots"][HOLD]["pinned_by"])

    def test_building_while_paused_is_noticed_although_the_frame_is_the_same(self):
        self.built()
        save = self.game.save_ticks
        overview = self.game.get

        def built_after_hold(path: str):
            reply = overview(path)
            if path == "/game/saves" and self.game.last_save["name"] == HOLD and self.game.last_save["status"] == "completed":
                self.game.edits = 1
            return reply

        with patch.object(self.game, "get", built_after_hold):
            self.refused("GAME_MOVED", 2, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual((self.loads(), save), ([], 2))
        # 不存保留档时，这些施工找不回来：写进要批准的内容，读档时照数核对。
        self.game.edits = 4
        self.assertIn("4", self.job("restore", S1, revision=8, skip_hold=True)["needs_approval"][-1])
        done = self.job("restore", S1, revision=8, skip_hold=True, execute=True, **MAYOR)
        self.assertEqual((done["code"], done["discarded_edits"], self.loads()[0]["expectEdits"]), ("RESTORED", 4, "4"))

    def test_a_bridge_that_does_not_count_edits_can_save_but_not_load(self):
        self.built()
        self.game.edits = None
        sent = len(self.game.posts)
        for extra in ({}, {"skip_hold": True}):
            self.refused("EDITS_UNKNOWN", 2, self.job("restore", S1, revision=8, execute=True, **extra, **MAYOR))
        self.assertEqual(len(self.game.posts), sent)
        self.assertEqual(self.job("save", revision=8)["code"], "SAVED")
        self.game.loaded = False  # 主菜单里没有未保存的施工可丢
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["code"], "RESTORED")

    def test_a_load_that_finished_before_the_player_went_on_is_still_settled(self):
        self.built()
        self.game.load_ticks = None
        self.job("restore", S1, revision=8, execute=True)
        self.game.load_ticks = 1
        self.game.tick()
        self.game.world.update(frame=1100, population=5003)
        self.game.paused = False
        self.assertEqual(list(self.job("wait", revision=8)["reason"]), ["paused"])
        self.game.paused = True
        done = self.job("wait", revision=8)
        self.assertEqual((done["code"], done["since_load"]), ("RESTORED", {"frames": 100, "population": [5000, 5003]}))
        self.assertIn("before", self.registry.read_text(encoding="utf-8"))

    def test_nothing_is_sent_when_the_slot_or_the_game_is_not_what_was_recorded(self):
        self.built()
        sent = len(self.game.posts)
        slot = self.game.files[S1]
        for name, target, change, code in (
                ("同名的另一座城", slot, {"sessionGuid": "guid-B"}, "SLOT_CHANGED"),
                ("快速存档覆盖过", slot, {"lastModified": "2027-01-01T00:00:00.0000000+08:00"}, "SLOT_CHANGED"),
                ("选项变了", slot, {"options": {}}, "SLOT_CHANGED"), ("文件已损坏", slot, {"valid": False}, "SLOT_CHANGED"),
                ("只有云端那份", slot, {"local": False}, "SLOT_CHANGED"),
                ("未暂停", self.game.__dict__, {"paused": False}, "GAME_NOT_PAUSED"),
                ("旧桥", self.game.__dict__, {"old_bridge": True}, "BRIDGE_TOO_OLD"),
                ("游戏里是另一座城", self.game.__dict__, {"city": "guid-B"}, "CITY_MISMATCH"),
                ("正在加载", self.game.__dict__, {"loading": True, "load_ticks": None}, "GAME_LOADING")):
            with self.subTest(name), patch.dict(target, change):
                self.refused(code, 2, self.job("restore", S1, revision=8, execute=True, **MAYOR))
        with self.subTest("重名"), patch.dict(self.game.files, {"copy": dict(slot)}):
            self.refused("SLOT_AMBIGUOUS", 2, self.job("restore", S1, revision=8, execute=True))
        self.refused("SLOT_UNKNOWN", 2, self.job("restore", S2, revision=8, execute=True, **MAYOR))
        self.refused("SLOT_OTHER_CITY", 2, self.job("restore", S1, revision=8, save_id="other", execute=True, **MAYOR))
        backup = next((self.logs / "rollback" / S1).rglob(self.series.name))
        backup.rename(backup.with_suffix(".gone"))
        self.refused("BACKUP_MISSING", 2, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual((len(self.game.posts), self.ledger()["pending"]), (sent, None))

    def test_a_load_the_game_refused_changes_nothing_and_can_be_tried_again(self):
        self.built()
        self.game.busy = True
        self.refused("BRIDGE_REFUSED", 2, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual((self.ledger()["pending"], self.ledger()["cities"][f"{SAVE_ID}|false"]["revision_floor"]), (None, 0))
        self.assertIn("after", self.registry.read_text(encoding="utf-8"))
        self.game.busy = False
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["code"], "RESTORED")

    def test_no_load_without_a_finished_hold(self):
        self.built()
        self.game.save_error = True
        self.refused("SAVE_FAILED", 4, self.job("restore", S1, revision=8, execute=True))
        self.game.save_error, self.game.save_ticks = False, None
        self.refused("SAVE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual(self.loads(), [])
        self.game.save_ticks = 1
        self.assertIn("restore", self.job("wait", revision=8)["next"])
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["code"], "RESTORED")
        self.game.save_error = True
        self.assertEqual(self.job("restore", S1, revision=9, execute=True, skip_hold=True, **MAYOR)["code"], "RESTORED")

    def test_from_the_main_menu_there_is_nothing_to_hold(self):
        self.built()
        self.game.loaded, self.game.generation = False, 0
        saves = len(self.game.posts)
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["code"], "RESTORED")
        self.assertEqual([path for path, _ in self.game.posts[saves:]], ["/game/load"])
        self.assertFalse({"expectFrame", "expectEdits"} & set(self.loads()[0]))

    def test_lost_connection_or_endless_loading_is_unsettled_until_wait(self):
        for name, prepare, recover in (
                ("回音丢了，连接也断了", {"lose_reply": True}, {"offline": False}), ("一直在加载", {"load_ticks": None}, {"load_ticks": 1})):
            with self.subTest(name):
                self.setUp()
                self.built()
                load = self.game.load

                def start(q: dict):
                    reply = load(q)
                    self.game.__dict__.update(prepare, offline="lose_reply" in prepare)
                    return reply

                with patch.object(self.game, "load", start):
                    self.refused("RESTORE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
                self.assertGreaterEqual(self.clock.now, 240)
                self.assertIn("after", self.registry.read_text(encoding="utf-8"))
                self.assertIn("no confirmed result", work_order_lock.rollback_block(
                    {"save_id": SAVE_ID, "synthetic": False, "revision": 8}, work_order_lock.ledger_path(self.lock_path)))
                self.refused("ROLLBACK_BLOCKED", 3, self.job("restore", S1, revision=8, execute=True))
                self.game.__dict__.update(recover)
                self.assertEqual(self.job("wait", revision=8)["new_revision"], 9)
                self.assertEqual(len(self.loads()), 1)

    def test_any_fact_that_does_not_match_keeps_everything_stopped(self):
        def change(**fields):
            return lambda: self.game.__dict__.update(fields)

        for name, spoil in (
                ("instigatorGuid", change(instigator="another")), ("loadedFrameIndex", change(loaded_frame=1001)),
                ("sessionGuid", change(city="guid-B")), ("options", change(options={**OPTIONS, "unlimitedMoney": False})),
                ("loadGeneration", lambda: change(generation=self.game.generation + 1)()),
                ("population", lambda: self.game.world.update(population=4999)), ("paused", change(paused=False)),
                ("lastLoad.slot", lambda: self.game.last_load.update(slot=S2))):
            with self.subTest(name):
                self.setUp()
                self.built()
                before = self.registry.read_bytes(), self.series.read_bytes()
                self.game.spoil = spoil
                result = self.job("restore", S1, revision=8, execute=True)
                self.refused("RESTORE_MISMATCH", 4, result)
                self.assertIn(name, result["reason"])
                self.assertEqual((self.registry.read_bytes(), self.series.read_bytes()), before)
                self.assertEqual(self.ledger()["pending"]["kind"], "restore")
                self.refused("RESTORE_MISMATCH", 4, self.job("wait", revision=8))

    def test_resolve_needs_the_mayor_and_retires_both_timelines(self):
        self.built()
        self.game.load_ticks = None
        self.job("restore", S1, revision=8, execute=True)
        self.refused("APPROVAL_REQUIRED", 3, self.office("resolve", "", ""))
        done = self.office("resolve", **MAYOR)
        self.assertEqual((done["exit_code"], done["new_revision"], self.ledger()["pending"]), (0, 9, None))
        self.assertEqual(self.ledger()["history"][-1]["approval"], MAYOR)
        self.refused("NOTHING_PENDING", 2, self.office("resolve", **MAYOR))
        # 上次没成功：保留档里那份进度不能被坏城市盖掉。
        self.game.__dict__.update(loading=False, load_ticks=1)
        self.game.world.update(frame=1, population=0)
        self.refused("HOLD_PINNED", 2, self.job("restore", S1, revision=9, execute=True))
        self.assertEqual(self.job("restore", S1, revision=9, execute=True, skip_hold=True, **MAYOR)["code"], "RESTORED")
        self.assertEqual(self.game.files[HOLD]["world"]["frame"], 9000)

    def test_an_intervention_that_was_rolled_back_is_not_carried_on(self):
        from test_capture_snapshot import FakeBridge, run as capture
        base = capture(FakeBridge(20, 20, 3))[0]

        def record(run: str, revision: int, frame: int, *names: str) -> dict:
            snapshot = copy.deepcopy(base)
            snapshot.update(run_id=run, revision=str(revision), save_id=SAVE_ID, synthetic=False)
            snapshot["state"]["simulation"].update(frameIndex=frame, gameDateTime="2027-03-15 09:30")
            snapshot["coverage"].update(start_frame=frame, end_frame=frame)
            return record_metrics.record(snapshot, self.series, [{"type": "tax_fare", "name": name} for name in names])["row"]

        record("a", 7, 1000, "存档前")
        self.job("save")
        self.assertEqual(len(record("b", 8, 1000, "同一帧被撤销")["interventions"]), 2)
        self.job("restore", S1, revision=8, execute=True)
        self.assertEqual([e["name"] for e in record("c", 9, 1000)["interventions"]], ["存档前"])


class ConstructionCheckpointRestoreTests(RollbackCase):
    def recovery_fixture(self) -> FakeConstructionRecovery:
        game = self.game = FakeConstructionRecovery()
        self.built()
        stored = game.files[S1]
        guid = "244206c9e6ed4c24951bd99a29d4ed08"
        stored.update(guid=guid, nativeCheckpointGuid=guid)
        game.last_save.update(nativeCheckpointGuid=guid, frameIndex=stored["world"]["frame"], sessionGuid=game.city)
        game.recovery = {"guid": guid, "frameIndex": stored["world"]["frame"], "sessionGuid": game.city,
                         "loadGeneration": game.generation, "loadAllowed": True}
        game.posts.clear()
        return game

    def execute(self) -> dict:
        return self.job("restore", S1, revision=8, execute=True, skip_hold=True, **MAYOR)

    def test_verified_recovery_posts_only_the_original_checkpoint_load(self):
        game = self.recovery_fixture()
        result = self.execute()
        self.assertEqual((result["code"], result["new_revision"], result["undo"]), ("RESTORED", 9, None), result)
        self.assertEqual(game.posts, [("/game/load", {
            "slot": S1, "expectSavedAt": game.files[S1]["lastModified"],
            "expectSession": game.files[S1]["sessionGuid"], "expectFrame": "9000", "expectEdits": "3",
        })])
        self.assertIsNone(self.ledger()["pending"])

    def test_recovery_does_not_substitute_for_skip_hold_approval_or_preflight(self):
        game = self.recovery_fixture()
        self.refused("APPROVAL_REQUIRED", 2, self.job("restore", S1, revision=8, execute=True, skip_hold=True))
        self.assertEqual(self.job("restore", S1, revision=8, skip_hold=True, **MAYOR)["code"], "PREVIEW")
        self.assertEqual(game.posts, [])

    def test_legacy_bridge_uses_the_normal_cancel_path(self):
        self.built()
        self.game.posts.clear()
        done = self.execute()
        self.assertEqual(done["code"], "RESTORED", done)
        self.assertEqual([path for path, _ in self.game.posts], ["/sim/run", "/game/load"])

    def test_scope_without_the_four_checks_cannot_enter_the_direct_load_path(self):
        game = self.recovery_fixture()
        game.capabilities.remove(definition_evidence.CONSTRUCTION_FOUR_CHECKS_CAPABILITY)
        self.refused("BRIDGE_REFUSED", 2, self.execute())
        self.assertEqual(game.posts, [("/sim/run", {"cancel": "true"})])
        self.assertIsNone(self.ledger()["pending"])

    def test_wrong_checkpoint_or_foreign_pending_work_sends_no_post(self):
        scenarios = {
            "slot metadata": lambda g: g.files[S1].update(nativeCheckpointGuid="different-guid"),
            "last completed save": lambda g: g.last_save.update(name=S2),
            "saved frame": lambda g: g.recovery.update(frameIndex=123),
            "loaded generation": lambda g: g.recovery.update(loadGeneration=123),
            "native refusal": lambda g: g.recovery.update(loadAllowed=False),
            "foreign fence": lambda g: g.definition_fences.append("BridgeRoadToolSystem"),
            "foreign scope": lambda g: g.definition_scopes.append("BridgeRoadToolSystem"),
        }
        for name, change in scenarios.items():
            with self.subTest(name=name):
                self.setUp()
                game = self.recovery_fixture()
                change(game)
                self.refused("CONSTRUCTION_CHECKPOINT_UNVERIFIED", 2, self.execute())
                self.assertEqual(game.posts, [])
                self.assertIsNone(self.ledger()["pending"])

    def test_rechecks_actual_resting_state_after_the_tool_witness(self):
        scenarios = {
            "pending timed run": lambda g: setattr(g, "stop_frame", 9001),
            "effective speed": lambda g: setattr(g, "effective_speed", 1),
            "selected speed": lambda g: setattr(g, "selected_speed", 1),
            "non-numeric speed": lambda g: setattr(g, "effective_speed", False),
            "frame moved": lambda g: g.world.update(frame=9001),
            "edits changed": lambda g: setattr(g, "edits", 4),
        }
        for name, change in scenarios.items():
            with self.subTest(name=name):
                self.setUp()
                game = self.recovery_fixture()
                game.change_after_status = lambda: change(game)
                self.refused("CONSTRUCTION_CHECKPOINT_UNVERIFIED", 2, self.execute())
                self.assertEqual(game.posts, [])
                self.assertIsNone(self.ledger()["pending"])

    def test_recovery_with_a_hold_does_not_silently_skip_the_hold_or_cancel(self):
        game = self.recovery_fixture()
        self.refused("BRIDGE_REFUSED", 2, self.job("restore", S1, revision=8, execute=True, **MAYOR))
        self.assertEqual(game.posts, [("/sim/run", {"cancel": "true"})])
        self.assertNotIn(HOLD, self.ledger()["slots"])


class InterruptionTests(RollbackCase):
    """在每一次写盘、每一次请求的前后各杀一次进程，重启后都要能说清楚，且不重发、不丢原件。"""

    def kill_at(self, step: int, work) -> bool:
        """第 step 个节点上杀掉；返回是否真的走到了那里。"""
        self.seen = 0
        write, game = rs._write, self.game.__call__

        def around(call):
            def wrapped(*args, **kwargs):
                for after in (False, True):
                    if after:
                        result = call(*args, **kwargs)
                    self.seen += 1
                    if self.seen == step:
                        raise Killed()
                return result
            return wrapped

        def network(**request):
            return (around(game) if request["method"] == "POST" else game)(**request)

        with patch.object(rs, "_write", around(write)):
            try:
                work(network)
            except Killed:
                return True
        return False

    def test_save(self):
        step = 0
        while True:
            step += 1
            self.setUp()
            self.local("before", 7)
            self.game.city_name = "改过名"  # 要批准才能绑定：批准也得跟着接续
            if not self.kill_at(step, lambda bridge: self.job("save", transport=bridge, **MAYOR)):
                break
            with self.subTest(step=step):
                settled = self.job("wait") if self.ledger().get("pending") else None
                if settled and settled["exit_code"] == 3:  # 请求还没发出就被杀：分不清，只能由市长关闭
                    self.assertEqual((self.game.posts, settled["code"]), ([], "SAVE_PENDING"))
                    self.office("resolve", **MAYOR)
                    settled = None
                if not settled:
                    self.assertNotIn(S1, self.ledger().get("slots", {}) if not self.game.posts else {})
                    if not self.game.posts:
                        self.assertEqual(self.job("save", **MAYOR)["code"], "SAVED")
                self.assertEqual(len(self.game.posts), 1)
                self.assertEqual((self.ledger()["history"][-1]["action"], self.ledger()["history"][-1]["approval"]), ("save", MAYOR))
                self.assertIsNone(self.ledger()["pending"])
                slot = self.ledger()["slots"][S1]
                self.assertEqual({p.name: p.read_bytes() for p in (self.logs / "rollback" / slot["backup"]).iterdir()},
                                 {p.name: p.read_bytes() for p in (self.registry, self.series)})
        self.assertGreater(step, 8)

    def test_restore(self):
        step = 0
        while True:
            step += 1
            self.setUp()
            self.built()
            before = {p.name: p.read_bytes() for p in (self.registry, self.series)}
            if not self.kill_at(step, lambda bridge: self.job("restore", S1, revision=8, transport=bridge, execute=True)):
                break
            with self.subTest(step=step):
                approval, revision = {}, 8
                for _ in range(3):  # 先接续，再按结果决定要不要重来
                    if not self.ledger()["pending"]:
                        if self.ledger()["history"] and self.ledger()["history"][-1]["action"] == "restore":
                            break
                        self.job("restore", S1, revision=revision, execute=True, **approval)
                    elif self.job("wait", revision=revision)["exit_code"] == 3:
                        self.assertEqual(self.loads(), [], "已经发出的读档总能接续")
                        self.assertEqual({p.name: p.read_bytes() for p in (self.registry, self.series)}, before)
                        revision = self.office("resolve", **MAYOR).get("new_revision", revision)
                        approval = {**MAYOR, "skip_hold": True}
                ledger = self.ledger()
                self.assertEqual((ledger["pending"], len(self.loads()), self.game.world["frame"]), (None, 1, 1000))
                done = ledger["history"][-1]
                floor = ledger["cities"][f"{SAVE_ID}|false"]["revision_floor"]
                self.assertEqual((done["new_revision"], floor), (revision + 1, revision + 1))
                registry = json.loads(self.registry.read_text(encoding="utf-8"))
                self.assertEqual((list(registry["anchors"]), registry["revision"]), (["before"], str(floor)))
                self.assertIn('"before"', self.series.read_text(encoding="utf-8"))
                kept = self.logs / "rollback" / done["abandoned"]
                self.assertEqual({p.name: p.read_bytes() for p in kept.iterdir()}, before)
        self.assertGreater(step, 20)

    def test_a_local_file_that_cannot_be_replaced_loses_nothing(self):
        self.built()
        before = {p.name: p.read_bytes() for p in (self.registry, self.series)}
        replace = os.replace

        def locked(source, target):
            if Path(target) == self.series:
                raise PermissionError("被别的程序打开")
            replace(source, target)

        with patch.object(rs.os, "replace", locked):
            self.refused("FILE_ERROR", 3, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual(self.series.read_bytes(), before[self.series.name])
        pending = self.ledger()["pending"]
        kept = self.logs / "rollback" / pending["abandoned"]
        self.assertEqual({p.name: p.read_bytes() for p in kept.iterdir()}, before)
        # 等待期间有人又改了登记表：这份也要留下。
        extra = b'{"anchors": {"added": 1}}'
        self.registry.write_bytes(extra)
        self.assertEqual(self.job("wait", revision=8)["new_revision"], pending["new_revision"])
        self.assertEqual((kept / f"1-{self.registry.name}").read_bytes(), extra)
        self.assertIn("before", self.registry.read_text(encoding="utf-8"))
        self.assertIn("before", self.series.read_text(encoding="utf-8"))

    def test_two_processes_cannot_run_at_once(self):
        self.built()
        with rs._alone(self.logs / "rollback"):
            self.refused("BUSY", 2, self.job("restore", S1, revision=8))
            self.assertEqual(self.office("status")["exit_code"], 0)

    def test_a_damaged_ledger_stops_everything(self):
        self.built()
        file = work_order_lock.ledger_path(self.lock_path)
        good, who = json.loads(file.read_text(encoding="utf-8")), {"save_id": SAVE_ID, "synthetic": False, "revision": 8}
        self.assertIsNone(work_order_lock.rollback_block(who, file))
        self.assertIsNone(work_order_lock.rollback_block(who, file.with_name("none.json")))
        for text in ("", "[]", "{}", *(json.dumps({**good, **change}) for change in (
                {"pending": "x"}, {"pending": {}}, {"pending": {"kind": "restore"}}, {"cities": {"a": {}}}))):
            with self.subTest(text[:20]):
                file.write_text(text, encoding="utf-8")
                self.assertIn("ledger", work_order_lock.rollback_block(who, file))
                with self.assertRaises(work_order_lock.LockError):
                    self.job("save", revision=8)
                self.refused("LEDGER_CORRUPT", 2, self.office("resolve", **MAYOR))

    def test_a_ledger_that_lost_fields_is_reported_not_crashed_on(self):
        self.built()
        file = work_order_lock.ledger_path(self.lock_path)
        good = json.loads(file.read_text(encoding="utf-8"))
        record, city = good["slots"][S1], good["cities"][f"{SAVE_ID}|false"]
        self.game.load_ticks = None
        self.job("restore", S1, revision=8, execute=True)
        stuck = json.loads(file.read_text(encoding="utf-8"))

        def without(source: dict, field: str) -> dict:
            return {key: value for key, value in source.items() if key != field}

        broken = [({**good, "slots": {S1: without(record, field)}}, 2) for field in record]
        broken += [({**good, "cities": {f"{SAVE_ID}|false": without(city, field)}}, 2) for field in city if field != "revision_floor"]
        broken += [({**good, "cities": {}}, 2), ({**good, "slots": {S1: {**record, "backup": "."}}}, 2),
                   ({**good, "slots": {S1: {**record, "backup": f"{S1}/../.."}}}, 2)]
        # source_loaded 是报告证据。旧版 pending 没有这个字段，仍须能 wait。
        broken += [({**stuck, "pending": without(stuck["pending"], field)}, 3) for field in stuck["pending"]
                   if field not in ("kind", "slot", "source_loaded")]
        broken += [({**stuck, "pending": {**stuck["pending"], "stage": "files"}}, 3), ({**stuck, "slots": without(stuck["slots"], S1)}, 3)]
        sent = len(self.game.posts)
        for ledger, code in broken:
            file.write_text(json.dumps(ledger), encoding="utf-8")
            for command, args in (("save", ()), ("restore", (S1,)), ("wait", ()), ("status", ()),
                                  ("unpin", (S1, "w")), ("resolve", MAYOR.values())):
                with self.subTest(command, ledger=str(ledger)[:200]):
                    result = (self.job(command, *args, revision=8) if command in ("save", "restore", "wait") else self.office(command, *args))
                    self.refused("LEDGER_CORRUPT", 2 if command == "status" else code, result)
        self.assertEqual((len(self.game.posts), json.loads(file.read_text(encoding="utf-8"))), (sent, broken[-1][0]))


if __name__ == "__main__":
    unittest.main()
