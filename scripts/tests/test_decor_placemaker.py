"""桥直接驱动 Placemaker：预览停着保持暂停、设计变了不建、结果说不清只读回、撤除只撤账本里的组、守卫只认绑定。

假桥按接口约定回执。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import decor  # noqa: E402
import plan_executor  # noqa: E402
from test_decor import City  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402

PREVIEW, CONFIRM = bridge_guard.PLACEMAKER_PREVIEW_PATH, bridge_guard.PLACEMAKER_CONFIRM_PATH
CANCEL, REMOVE = bridge_guard.PLACEMAKER_CANCEL_PATH, bridge_guard.PLACEMAKER_REMOVE_PATH
PNG = b"\x89PNG\r\n\x1a\nfake"
POLYGON = [[0, 0], [40, 0], [40, 25], [0, 25]]


class Bridge(City):
    def __init__(self, paused: bool = False) -> None:
        super().__init__(paused)
        self.capabilities = ["decorBatchV1", "placemakerV1"]
        self.job: dict | None = None
        self.jobs = 0
        self.groups: dict[int, dict] = {}
        self.slow = 0               # 大于 0：预览、confirm、remove 回 202，轮询这么多次才完
        self.left = 0
        self.refuse: list = []      # 设计出来但没过闸门，预览停着
        self.early: list = []       # 不开工具就拒（job 为空）
        self.then: dict | None = None
        self.timed = False          # 有没到点的定时运行
        self.releases = 0           # 用定时运行放开了几次
        self.objects = 290          # 设计里的件数
        self.in_use = False         # 市长正开着面板
        self.confirm_reply = None   # confirm 直接回 (状态, 正文)，什么都不建
        self.forget = False         # confirm 之后桥认不得这个作业了
        self.loss: list = []
        self.cleanup_ok = True
        self.mayor_first = False    # confirm 到之前市长点了建造
        self.mayor_now = False      # 预览一出来市长就点了建造，还没建完
        self.mayor_polls = 2        # confirm 前点的建造再轮询几次才建完
        self.inside: dict = {"trees": [], "props": [], "count": 0, "truncated": False}
        self.shown: dict = {}       # 预览结果里要改的字段
        self.gone: dict = {}        # confirm、remove 结果里多给的字段
        self.removed_with: list = []
        self.guard: dict | None = None  # 停不下来、桥还守着
        self.still: str | None = None   # stillRunning 挂在哪一层：status、job、result
        self.sticks: str | None = None  # 走到这条路由时变成停不下来
        self.stuck_reply: dict = {}     # confirm 停不下来的回执里要改的字段

    def stick(self, cause: str) -> dict:
        """取消 30 秒后它还在建：作业收了、result 是 NOT_STOPPED、status 带 guard。"""
        job = self.job or {"job": "j0", "id": None}
        result = {"job": job["job"], "code": "PLACEMAKER_NOT_STOPPED", "cause": cause, "applied": None, "built": None,
                  "cleanup": {"ok": False, "buildStopped": False}}
        self.job = {**job, "active": False, "state": "failed", "status": 409, "result": result}
        self.guard, self.then = {"job": job["job"], "code": "PLACEMAKER_NOT_STOPPED"}, None
        return result

    def stop(self, cause: str) -> None:
        """守着的那件终于停了：guard 没了，result 改成最后的样子，组建出来了。"""
        group = max(self.groups, default=6) + 1
        name = "公园" if cause == "BUILT_BY_PLAYER" else "isle-park"
        self.groups[group] = {"group": group, "recipe": "park", "name": name, "center": [20, 12], "memberCount": 292}
        self.guard = None
        self.job["result"] = {"job": self.job["job"], "code": cause, "applied": True, "built": True, "group": group,
                              "cleanup": {"ok": True}}

    def taken(self, state: str = "taken_over") -> dict:
        """市长在面板点了建造：建出的组是默认名，桥记 taken_over。"""
        group = max(self.groups, default=6) + 1
        self.groups[group] = {"group": group, "recipe": "park", "name": "公园", "center": [20, 12], "memberCount": 292}
        return {"active": False, "state": state, "status": 409,
                "result": {"job": self.job["job"], "code": "BUILT_BY_PLAYER", "applied": True, "built": True,
                           "group": group, "cleanup": {"ok": True}}}

    def __call__(self, *, method, url, body=None, **kwargs):
        parts = urlsplit(url)
        if parts.path == "/screenshot":
            return {"status": 200, "body": "png", "raw": PNG}
        return super().__call__(method=method, url=url, body=body, **kwargs)

    def held(self) -> bool:
        return bool(self.job) and self.job["active"]

    def start(self, job_id: str, ident, now: str, **done) -> tuple[int, dict]:
        """slow 时先回 202，轮询 slow 次才到 done 给的状态。"""
        self.job = {"job": job_id, "id": ident, "active": True, "state": now, "preview": None, "status": None,
                    "result": None}
        if not self.slow:
            self.job.update(done)
            return 200, done.get("preview") or done["result"]
        self.left, self.then = self.slow, done
        return 202, {"job": job_id, "id": ident, "state": now, "pending": True}

    def end(self, state: str, result: dict, status: int = 200) -> None:
        self.job.update(active=False, state=state, status=status, result={"job": self.job["job"], **result})

    def route(self, path, query, data):
        if path == "/camera/set":
            return 200, {}
        if path.startswith("/sim/") and self.held():
            return 409, {"code": "PLACEMAKER_BUSY"}
        if path == "/sim/run":
            if query.get("cancel") == "true":
                self.timed, self.speed = False, 0.0
                return 200, {"cancelled": True, "paused": True}
            self.timed, self.releases = True, self.releases + 1
        if path == "/placemaker/status":
            if self.then:
                self.left -= 1
                if self.left <= 0:
                    self.job.update(self.then)
                    self.then = None
            running = self.held() or bool(self.guard)  # 同真桥：停着的预览也是 stillRunning
            job = self.job and {**self.job, "stillRunning": running}
            body = {"installed": True, "job": job, "suiteInputOnly": self.held(), "guard": self.guard,
                    "stillRunning": running or self.still == "status"}
            if self.still in ("job", "result"):
                job = dict(job or {"job": "j0", "active": False, "result": {}})
                job.update({"stillRunning": True} if self.still == "job" else {"result": {"stillRunning": True}})
                body["job"] = job
            return 200, body
        if path == "/placemaker/groups":
            return 200, {"groups": list(self.groups.values())}
        if path == "/placemaker/recipes":
            return 200, {"recipes": [{"id": "park", "name": "公园", "styles": [{"id": "formal"}], "allowed": True},
                                     {"id": "roads", "name": "道路", "allowed": False, "reason": "ROADS"}]}
        if path == self.sticks == PREVIEW:
            self.stick("BUILD_TIMEOUT")
        if self.guard and path in (PREVIEW, REMOVE, CANCEL):
            return 409, {"code": "PLACEMAKER_NOT_STOPPED", "error": "PLACEMAKER_NOT_STOPPED", "applied": False}
        if path == CANCEL and self.sticks == CANCEL:
            self.still = "status"
        if path == CONFIRM and self.sticks == CONFIRM:
            return 409, {**self.stick("BUILD_TIMEOUT"), **self.stuck_reply}
        if path == PREVIEW:
            if self.in_use:
                return 409, {"code": "PLACEMAKER_IN_USE", "error": "PLACEMAKER_IN_USE", "applied": False}
            if self.early:
                return 200, {"job": None, "state": "refused", "verdict": "refused", "refusals": self.early, "applied": False}
            self.jobs += 1
            result = {"job": f"j{self.jobs}", "state": "previewed", "fingerprint": "f1",
                      "verdict": "refused" if self.refuse else "pass", "refusals": self.refuse,
                      "counts": {"objects": self.objects}, "assets": {"GardenBench01": 4}, "willClear": [],
                      "willClearCount": 0, "clippedAway": [], "area": 1000.0, "ring": data["polygon"], "cost": 100,
                      "upkeep": 1, "applied": False, "existingInside": self.inside, **self.shown}
            reply = self.start(result["job"], data["id"], "designing", state="previewed", preview=result)
            if self.mayor_now:
                self.job["state"], self.left, self.then = "player_building", 4, self.taken()
            return reply
        if path == CANCEL:
            if self.job and self.job["job"] == data["job"] and self.held():
                self.end("cancelled", {"cancelled": True, "applied": False, "cleanup": {"ok": True}})
            return 200, self.job["result"] if self.job else {}
        if path == CONFIRM:
            assert self.held() and data == {"job": self.job["job"], "fingerprint": self.job["preview"]["fingerprint"]}
            if self.mayor_first:
                self.job["state"], self.left, self.then = "player_building", self.mayor_polls, self.taken()
                return 409, {"code": "PLACEMAKER_BUSY", "error": "PLACEMAKER_BUSY", "applied": False}
            if self.confirm_reply:
                if "cleared" in self.confirm_reply[1]:
                    self.end("failed", self.confirm_reply[1], self.confirm_reply[0])
                return self.confirm_reply
            group = len(self.groups) + 7
            if self.applies:
                self.groups[group] = {"group": group, "recipe": "park", "name": self.job["id"], "center": [20, 12],
                                      "memberCount": 292, "upkeep": 1}
            result = {"job": data["job"], "state": "built", "applied": True, "built": True, "group": group,
                      "complete": not self.loss, "unexpectedLoss": self.loss, "unexpectedLossCount": len(self.loss),
                      "cleanup": {"ok": self.cleanup_ok}, **self.gone}
            reply = self.start(data["job"], self.job["id"], "building", active=False, state="built", status=200,
                               result=result)
            if self.forget:
                self.job, self.then = None, None
            return reply
        if path == REMOVE:
            self.removed_with.append(data)
            if data.get("name") != self.groups[data["group"]].get("name"):
                return 409, {"code": "GROUP_NAME_MISMATCH", "error": "GROUP_NAME_MISMATCH", "applied": False}
            if self.applies:
                self.groups.pop(data["group"])
            self.jobs += 1
            job = f"j{self.jobs}"
            return self.start(job, None, "removing", active=False, state="removed", status=200,
                              result={"job": job, "state": "removed", "removed": True, "group": data["group"],
                                      "cleanup": {"ok": True}, **self.gone})
        return super().route(path, query, data)


class PlacemakerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for target, name in ((decor, "RETRY_S"), (decor, "PM_POLL_S"), (decor, "CAMERA_SETTLE_S"),
                             (decor.sim_hold, "SETTLE_S")):
            patcher = patch.object(target, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)
        lock = WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=False, revision=2,
                             lock_path=self.home / "lock")
        self.token = lock.acquire()["token"]
        self.addCleanup(lock.release)
        self.city = Bridge()
        self.baselines: list[int] = []  # 每次存基准时已经发过几次预览

    def area(self, approval="市长：铺吧", seed=1, **spec) -> Path:
        path = self.home / "a.json"
        path.write_text(json.dumps({"id": "isle-park", "approval": approval, "polygon": POLYGON,
                                    "placemaker": {"recipe": "park", "preset": "formal", "seed": seed, **spec}},
                                   ensure_ascii=False), encoding="utf-8")
        return path

    def baseline(self, token: str) -> dict:
        self.baselines.append(self.city.sent(PREVIEW))
        return {"code": "SAVED", "slot": "pre_wo_slot_1"}

    def run_cmd(self, name: str, *args) -> dict:
        command = decor.Decor(self.token, lock_path=self.home / "lock", log_dir=self.home / "logs",
                              transport=self.city, save_baseline=self.baseline)
        try:
            receipt = getattr(command, name)(*args)
        except decor.Stop as exc:
            receipt = {"ok": False, "code": exc.code, "reason": exc.reason}
        receipt.setdefault("game", command.game)
        self.command = command
        return receipt

    def record(self) -> dict:
        return json.loads((self.home / "logs" / "isle-park.json").read_text(encoding="utf-8"))["saves"]["s"]["placemaker"]

    def pending(self) -> Path:
        return self.home / "logs" / "pm-pending.json"

    def writes(self) -> int:
        return sum(self.city.sent(route) for route in (PREVIEW, CONFIRM, CANCEL, REMOVE))

    def test_preview_keeps_the_game_paused_until_cancel_restores_it(self):
        shot = self.home / "p.png"
        receipt = self.run_cmd("pm_preview", self.area(), shot)
        self.assertEqual((receipt["ok"], receipt["verdict"], receipt["willClear"]), (True, "pass", 0))
        self.assertEqual((self.city.speed, self.city.releases, self.pending().exists()), (0.0, 0, True))
        self.assertEqual((shot.read_bytes(), (self.home / "p-clean.png").read_bytes()), (PNG, PNG))
        self.assertEqual((receipt["shot"]["file"], receipt["shot"]["clean"]),
                         (str(shot.resolve()), str((self.home / "p-clean.png").resolve())))
        saved = json.loads((self.home / "logs" / "isle-park.pm.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["fingerprint"], saved["design"]["counts"], saved["cost"]), ("f1", {"objects": 290}, 100))
        receipt = self.run_cmd("pm_cancel")
        self.assertEqual((receipt["code"], self.city.sent(CANCEL), self.city.releases), ("CANCELLED", 1, 1))
        self.assertEqual((self.city.speed, self.pending().exists()), (1.0, False))

    def test_an_area_file_on_the_ledger_path_is_refused_before_anything_is_sent(self):
        """2027-01-02 小样：区域文件放在账本路径上，预览停住后 pm-cancel 才报账本坏了。"""
        (self.home / "logs").mkdir(exist_ok=True)
        for name in ("isle-park.json", "isle-park.pm.json"):
            with self.subTest(name=name):
                path = self.home / "logs" / name
                path.write_bytes(self.area().read_bytes())
                self.assertEqual(self.run_cmd("pm_preview", path)["code"], "FILE_INVALID")
                self.assertEqual((self.writes(), self.city.speed), (0, 1.0))
                path.unlink()
        path = self.home / "logs" / "isle-park.area.json"
        path.write_bytes(self.area().read_bytes())
        self.assertEqual(self.run_cmd("pm_preview", path)["code"], "PREVIEWED")

    def test_build_records_the_group_and_is_never_rebuilt(self):
        self.run_cmd("pm_preview", self.area())
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["ok"], receipt["code"], receipt["group"]), (True, "BUILT", 7))
        self.assertEqual((receipt["members"], receipt["cost"]), (292, 100))
        self.assertEqual(self.baselines, [1])  # 基准在重新设计之前存，停着的预览已经先收掉
        self.assertEqual((self.record()["state"], self.record()["group"]), ("placed", 7))
        self.assertEqual((self.city.releases, self.city.speed, self.pending().exists()), (1, 1.0, False))
        writes = self.writes()
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
        self.assertEqual(self.writes(), writes)
        status = self.run_cmd("pm_status", self.area())
        self.assertEqual((status["ledger"]["present"], status["ledger"]["file_changed"]), (True, False))

    def test_preview_leaves_timed_runs_alone(self):
        self.city = Bridge(paused=True)
        self.city.timed = True  # 停着时定时不会触发，桥不当占用，命令也不去取消
        self.assertTrue(self.run_cmd("pm_preview", self.area())["ok"])
        self.assertEqual((self.city.sent("/sim/run"), self.city.timed), (0, True))
        self.city = Bridge()
        self.assertTrue(self.run_cmd("pm_preview", self.area())["ok"])
        self.assertEqual(self.city.sent("/sim/run"), 0)

    def test_a_game_that_was_paused_stays_paused(self):
        self.city = Bridge(paused=True)
        self.run_cmd("pm_preview", self.area())
        receipt = self.run_cmd("pm_build", self.area())
        self.assertTrue(receipt["ok"] and receipt["game"]["paused"])
        self.run_cmd("pm_preview", self.area())
        self.assertTrue(self.run_cmd("pm_cancel")["game"]["paused"])
        self.assertEqual((self.city.sent("/sim/run"), self.city.sent("/sim/control")), (0, 0))

    def test_slow_jobs_are_polled(self):
        self.city.slow = 3
        self.assertTrue(self.run_cmd("pm_preview", self.area())["ok"])
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "BUILT")
        self.assertEqual(self.run_cmd("pm_remove", self.area())["code"], "REMOVED")
        self.assertEqual((self.city.groups, self.city.sent(CONFIRM), self.city.sent(REMOVE)), ({}, 1, 1))

    def test_refused_preview_is_discarded_and_cannot_be_built(self):
        self.city.refuse = [{"code": "TERRAFORM"}]
        receipt = self.run_cmd("pm_preview", self.area())
        self.assertEqual((receipt["ok"], receipt["code"], receipt["refusals"]),
                         (False, "PREVIEW_REFUSED", [{"code": "TERRAFORM"}]))
        self.assertEqual((self.city.speed, self.pending().exists()), (1.0, False))
        writes = self.writes()
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "PREVIEW_NOT_PASS")
        self.assertEqual((self.writes(), self.baselines), (writes, []))

    def test_refusal_before_the_tool_opens_has_no_job(self):
        self.city.early = [{"code": "RECIPE_NOT_ALLOWED"}]
        receipt = self.run_cmd("pm_preview", self.area())
        self.assertEqual((receipt["code"], receipt["job"], receipt["refusals"]), ("PREVIEW_REFUSED", None, self.city.early))
        self.assertEqual((self.city.speed, self.pending().exists(), self.city.sent(CANCEL)), (1.0, False, 0))

    def test_a_changed_design_or_area_is_not_built(self):
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "NO_PREVIEW")
        self.run_cmd("pm_preview", self.area())
        self.assertEqual(self.run_cmd("pm_build", self.area(seed=2))["code"], "DESIGN_CHANGED")
        self.assertEqual(self.city.sent(PREVIEW), 1)
        self.city.objects = 291
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["changed"]), ("DESIGN_CHANGED", ["counts"]))
        self.assertEqual((self.city.sent(CONFIRM), self.city.held(), self.city.speed), (0, False, 1.0))
        # 批过的那份预览不被这次的覆盖
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "DESIGN_CHANGED")

    def test_lost_confirm_reply_is_settled_by_status_and_groups(self):
        for forget in (False, True):
            with self.subTest(forget=forget):
                self.city, self.baselines = Bridge(), []
                (self.home / "logs" / "isle-park.json").unlink(missing_ok=True)
                (self.home / "logs" / "isle-park.json.bak").unlink(missing_ok=True)
                self.run_cmd("pm_preview", self.area())
                self.city.lose, self.city.forget = CONFIRM, forget
                receipt = self.run_cmd("pm_build", self.area())
                # 作业还在：拿得到前后对照；桥忘了：组认得出，但不能说对照过了
                self.assertEqual((receipt["code"], receipt["group"], self.city.sent(CONFIRM)),
                                 ("BUILD_UNVERIFIED" if forget else "BUILT", 7, 1))
                self.assertEqual(self.record()["state"], "placed")

    def test_unknown_confirm_keeps_paused_and_the_next_run_only_reads(self):
        self.run_cmd("pm_preview", self.area())
        self.city.lose, self.city.forget, self.city.applies = CONFIRM, True, False
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["unknown"], self.command.uncertain), ("RESULT_UNKNOWN", 1, True))
        self.assertEqual((self.city.speed, self.record()["state"]), (0.0, "unknown"))
        writes, posts = self.writes(), len(self.city.posts)
        # 同一块地多出两组时认不出是哪个：仍记未定，不当成没建
        self.city.groups = {n: {"group": n, "recipe": "park", "center": [20, 12]} for n in (8, 9)}
        self.assertEqual(self.run_cmd("pm_build", self.area())["state"], "unknown")
        self.city.groups = {8: {"group": 8, "recipe": "park", "name": "公园", "center": [20, 12]}}
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["state"], receipt["group"], receipt["others"][0]["group"]), ("unknown", None, 8))
        # 结果没核对清楚时 pm-cancel 不放开游戏
        self.assertEqual((self.run_cmd("pm_cancel")["code"], self.city.speed), ("RESULT_UNKNOWN", 0.0))
        self.city.groups = {}
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["state"]), ("RECONCILED", "dropped"))
        self.assertEqual((self.writes(), len(self.city.posts)), (writes, posts))

    def test_refused_confirm_builds_nothing_and_restores(self):
        self.run_cmd("pm_preview", self.area())
        self.city.confirm_reply = (409, {"error": "FINGERPRINT_MISMATCH", "code": "FINGERPRINT_MISMATCH", "applied": False})
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], self.record()["state"]), ("BUILD_REFUSED", "dropped"))
        self.assertEqual((self.city.held(), self.city.speed, self.city.groups), (False, 1.0, {}))

    def test_unexpected_loss_and_dirty_cleanup_are_reported(self):
        self.city.loss = [{"kind": "tree", "prefab": "CherryBlossom01", "x": 1, "z": 2}]
        self.run_cmd("pm_preview", self.area())
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["ok"], receipt["code"], receipt["lost"]), (False, "UNEXPECTED_LOSS", 1))
        self.assertEqual((self.record()["unexpectedLoss"], self.city.sent(REMOVE), self.city.speed), (self.city.loss, 0, 1.0))
        self.city.loss, self.city.cleanup_ok, self.city.groups = [], False, {}
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], self.city.speed), ("CLEANUP_UNCONFIRMED", 0.0))

    def test_remove_takes_only_the_recorded_group(self):
        self.city.groups[3] = {"group": 3, "recipe": "park", "center": [500, 500]}
        self.assertEqual(self.run_cmd("pm_remove", self.area())["code"], "NOT_BUILT")
        self.run_cmd("pm_preview", self.area())
        group = self.run_cmd("pm_build", self.area())["group"]
        receipt = self.run_cmd("pm_remove", self.area())
        self.assertEqual((receipt["code"], receipt["group"], list(self.city.groups)), ("REMOVED", group, [3]))
        self.assertEqual((self.record()["state"], len(self.baselines), self.city.speed), ("removed", 2, 1.0))
        writes = self.writes()
        self.assertEqual(self.run_cmd("pm_remove", self.area())["code"], "ALREADY_GONE")
        self.assertEqual(self.writes(), writes)

    def test_lost_preview_reply_follows_the_job_on_the_bridge(self):
        self.city.lose = PREVIEW
        self.assertTrue(self.run_cmd("pm_preview", self.area())["ok"])
        self.assertEqual(self.city.sent(PREVIEW), 1)

    def test_busy_mayor_missing_capability_and_approval_send_nothing_that_builds(self):
        self.city.in_use = True
        self.assertEqual(self.run_cmd("pm_preview", self.area())["code"], "PLACEMAKER_IN_USE")
        self.assertEqual((self.city.speed, self.pending().exists()), (1.0, False))
        self.city = Bridge()
        self.assertEqual(self.run_cmd("pm_build", self.area(approval=""))["code"], "APPROVAL_MISSING")
        self.city.capabilities = ["decorBatchV1"]
        for name, args in (("pm_preview", (self.area(),)), ("pm_build", (self.area(),)), ("pm_remove", (self.area(),)),
                           ("pm_cancel", ()), ("pm_styles", ())):
            self.assertEqual(self.run_cmd(name, *args)["code"], "BRIDGE_NO_PLACEMAKER", name)
        self.assertEqual(self.city.posts, [])

    def test_styles_lists_only_allowed_recipes(self):
        receipt = self.run_cmd("pm_styles")
        self.assertEqual((receipt["usable"], receipt["blocked"]),
                         ([{"id": "park", "name": "公园", "styles": ["formal"]}], 1))

    def test_guard_only_passes_bound_placemaker_writes(self):
        lock_path = self.home / "lock"
        lock = bridge_guard.validate_work_order_lock(self.token, lock_path=lock_path)

        def allow(route, body, bound, token=None, target=None):
            return bridge_guard.authorize_request("POST", target or route, role="builder-ops",
                                                  lock_token=token or self.token, lock_path=lock_path, body=body, decor=bound)

        for route in (PREVIEW, CONFIRM, CANCEL, REMOVE):
            body = {"job": "j1"}
            bound = bridge_guard._decor_request(lock, self.token, route, body)
            self.assertTrue(allow(route, body, bound)["allowed"])
            for refused in (lambda: allow(route, body, None), lambda: allow(route, {"job": "j2"}, bound),
                            lambda: allow(route, body, bound, target=f"{route}?force=true"),
                            lambda: allow(route, body, bridge_guard._decor_request(lock, "x" * 32, route, body))):
                with self.assertRaises(bridge_guard.BridgeLockError) as caught:
                    refused()
                self.assertEqual(caught.exception.code, "DECOR_NOT_BOUND")
            with self.assertRaises(bridge_guard.BridgeGuardError):
                allow(route, body, bound, token="x" * 32)
        with self.assertRaises(bridge_guard.BridgeRequestError):
            bridge_guard.guarded_request("GET", "/state", role="snapshot-analyst", transport=self.city, binary=True)

    def build(self) -> dict:
        self.run_cmd("pm_preview", self.area())
        return self.run_cmd("pm_build", self.area())

    def detail(self, receipt: dict) -> dict:
        return json.loads(Path(receipt["last"]).read_text(encoding="utf-8"))

    def test_another_group_under_our_number_is_neither_removed_nor_rebuilt(self):
        self.build()
        # 市长撤掉我们的 7 号，原地另建同型组，号又是 7
        self.city.groups = {7: {"group": 7, "recipe": "park", "name": "公园", "center": [20, 12]}}
        writes = self.writes()
        for name in ("pm_remove", "pm_build"):
            receipt = self.run_cmd(name, self.area())
            self.assertEqual((receipt["code"], receipt["reason"]["groups"][0]["group"]), ("GROUP_NAME_MISMATCH", 7), name)
        self.assertEqual((self.writes(), list(self.city.groups), self.record()["state"]), (writes, [7], "placed"))

    def test_our_group_is_found_by_name_when_its_number_changed(self):
        self.build()
        self.city.groups = {8: {**self.city.groups[7], "group": 8}}  # 读回的档里本文件那组是别的号
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
        self.city.gone = {"leftBehind": [{"kind": "node"}]}
        receipt = self.run_cmd("pm_remove", self.area())
        self.assertEqual((receipt["code"], receipt["group"], receipt["leftBehind"]), ("REMOVED", 8, 1))
        self.assertEqual(self.city.removed_with, [{"group": 8, "name": "isle-park"}])
        self.assertEqual(self.detail(receipt)["leftBehind"], [{"kind": "node"}])

    def test_the_mayor_building_a_parked_preview_is_reported_and_not_built_twice(self):
        for name in ("pm_cancel", "pm_build", "pm_preview"):
            with self.subTest(first=name):
                self.city = Bridge()
                for old in (self.home / "logs").glob("*"):
                    old.unlink()
                self.run_cmd("pm_preview", self.area())
                self.city.job.update(self.city.taken())
                receipt = self.run_cmd(name, *(() if name == "pm_cancel" else (self.area(),)))
                self.assertEqual((receipt["code"], receipt["group"]), ("BUILT_BY_PLAYER", 7))
                self.assertEqual((self.city.speed, self.pending().exists()), (1.0, False))
                self.assertEqual((self.record()["state"], self.record()["by"]), ("placed", "player"))
                writes = self.writes()
                self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
                self.assertEqual(self.run_cmd("pm_remove", self.area())["code"], "BUILT_BY_PLAYER")
                self.assertEqual((self.writes(), list(self.city.groups)), (writes, [7]))

    def test_the_mayor_pressing_build_just_before_the_cancel_is_not_built_twice(self):
        for name in ("pm_cancel", "pm_build", "pm_preview"):
            with self.subTest(first=name):
                self.city = Bridge()
                for old in (self.home / "logs").glob("*"):
                    old.unlink()
                self.run_cmd("pm_preview", self.area())
                route = self.city.route

                def press(path, query, data):
                    if path == CANCEL and self.city.held():
                        self.city.job.update(self.city.taken())
                        return 409, {"code": "PLACEMAKER_PLAYER_BUILDING", "applied": None}
                    return route(path, query, data)
                with patch.object(self.city, "route", press):
                    receipt = self.run_cmd(name, *(() if name == "pm_cancel" else (self.area(),)))
                self.assertEqual((receipt["code"], receipt["group"], self.record()["by"]), ("BUILT_BY_PLAYER", 7, "player"))
                self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
                self.assertEqual(list(self.city.groups), [7])

    def test_the_mayor_pressing_build_just_before_confirm_is_not_recorded_as_dropped(self):
        self.run_cmd("pm_preview", self.area())
        self.city.mayor_first = True
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["group"]), ("BUILT_BY_PLAYER", 7))
        self.assertEqual((self.record()["state"], self.record()["by"], self.city.speed), ("placed", "player", 1.0))

    def test_a_mayor_build_still_running_keeps_the_record(self):
        self.city.mayor_now, self.city.refuse = True, [{"code": "TERRAFORM"}]
        self.assertEqual(self.run_cmd("pm_preview", self.area())["code"], "PREVIEW_REFUSED")
        self.assertEqual((self.pending().exists(), self.city.speed, self.city.sent(CANCEL)), (True, 0.0, 0))
        receipts = [self.run_cmd("pm_cancel") for _ in range(3)]
        self.assertEqual((receipts[0]["code"], receipts[0]["reason"]["stillRunning"], self.city.speed),
                         ("BUILT_BY_PLAYER", True, 1.0))
        self.assertEqual((receipts[-1]["code"], receipts[-1]["group"], self.record()["by"]), ("BUILT_BY_PLAYER", 7, "player"))

    def test_dirty_cancel_keeps_the_record_of_a_running_game(self):
        self.run_cmd("pm_preview", self.area())
        self.city.job.update(active=False, state="cancelled", result={"job": "j1", "cleanup": {"ok": False}})
        for _ in range(2):
            receipt = self.run_cmd("pm_cancel")
            self.assertEqual((receipt["code"], receipt["ok"], self.city.speed), ("CLEANUP_UNCONFIRMED", False, 0.0))
        self.assertTrue(json.loads(self.pending().read_text(encoding="utf-8"))["was_running"])

    def test_an_unsettled_build_still_knows_the_game_was_running(self):
        for case in ("baseline", "dirty refusal"):
            with self.subTest(case=case):
                self.city = Bridge()
                for old in (self.home / "logs").glob("*"):
                    old.unlink()
                self.run_cmd("pm_preview", self.area())
                if case == "baseline":  # 没有停着的预览，基准存档结果未定
                    self.run_cmd("pm_cancel")
                    self.baseline = lambda token: {"code": "UNSURE", "exit_code": 3}
                else:
                    self.city.confirm_reply = (409, {"code": "X", "applied": False, "cleanup": {"ok": False}})
                self.run_cmd("pm_build", self.area())
                self.__dict__.pop("baseline", None)
                self.city.job, self.city.confirm_reply = None, None
                self.assertEqual(self.city.speed, 0.0)
                self.run_cmd("pm_preview", self.area())
                self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "BUILT")
                self.assertEqual(self.city.speed, 1.0)

    def test_receipts_count_existing_trees_and_flag_an_incomplete_clear_list(self):
        self.city.inside = {"trees": [{"prefab": "CherryBlossom01"}] * 3, "props": [{"prefab": "Bin"}], "count": 4,
                            "truncated": False}
        self.city.shown = {"ghost": False, "willClearComplete": False, "permanent": [{"key": "paint"}]}
        receipt = self.run_cmd("pm_preview", self.area())
        self.assertEqual((receipt["ok"], receipt["existingInside"]),
                         (True, {"count": 4, "trees": 3, "props": 1, "truncated": False}))
        self.assertIn("可能被压住或隐藏", receipt["existingInside_note"])
        self.assertEqual((receipt["ghost"], receipt["willClearComplete"], receipt["permanent"]),
                         (False, False, [{"key": "paint"}]))
        self.assertIn("不完整", receipt["willClear_note"])
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["existingInside"]["count"]), ("BUILT", 4))

    def test_newly_hidden_and_cleared_without_a_build_are_counted_with_a_file(self):
        hidden, tree = [{"prefab": "CherryBlossom01", "x": 1, "z": 2}], [{"prefab": "Bush", "x": 3, "z": 4}]
        self.city.gone = {"newlyHidden": hidden, "newlyHiddenCount": 1}
        receipt = self.build()
        self.assertEqual((receipt["code"], receipt["newlyHidden"], self.detail(receipt)["newlyHidden"]), ("BUILT", 1, hidden))
        self.city.groups = {}
        self.run_cmd("pm_preview", self.area())
        self.city.confirm_reply = (409, {"code": "BUILD_TIMEOUT", "applied": None, "cleared": tree,
                                         "newlyHidden": [], "cleanup": {"ok": True}})
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["cleared"], receipt["newlyHidden"]), ("CLEARED_NOT_BUILT", 1, 0))
        self.assertEqual((self.detail(receipt)["cleared"], self.record()["state"], self.city.speed), (tree, "dropped", 1.0))
        self.city.job = {"job": "j9", "active": False, "state": "failed", "result": {"cleared": tree}}
        status = self.run_cmd("pm_status")
        self.assertEqual((status["cleared"], json.loads(Path(status["changes_file"]).read_text(encoding="utf-8"))["cleared"]),
                         (1, tree))
        # 桥读不出建没建成（built 是 null）时，有清掉的件也记结果未定
        self.city.job = None
        self.run_cmd("pm_preview", self.area())
        self.city.confirm_reply = (409, {"code": "X", "applied": None, "built": None, "cleared": tree})
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["cleared"], self.record()["state"], self.city.speed),
                         ("RESULT_UNKNOWN", 1, "unknown", 0.0))

    def test_a_rearranged_design_with_the_same_counts_is_built_and_flagged(self):
        self.run_cmd("pm_preview", self.area())
        self.assertNotIn("layout_changed", self.run_cmd("pm_build", self.area()))
        self.city.groups = {}
        self.run_cmd("pm_preview", self.area())
        self.city.shown = {"fingerprint": "moved"}
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], receipt["layout_changed"]), ("BUILT", True))

    def test_not_applied_code_is_a_definite_refusal(self):
        reply = {"code": "DECOR_NOT_APPLIED", "error": "x"}
        self.assertTrue(plan_executor._definite_refusal({"status": 409, "body": reply}))
        self.assertTrue(decor._refused(409, reply))
        for applied, definite in ((False, True), (None, False), (True, False)):
            busy = {"code": "PLACEMAKER_BUSY", "error": "PLACEMAKER_BUSY", "applied": applied}
            self.assertEqual(plan_executor._definite_refusal({"status": 409, "body": busy}), definite, applied)
        other = {"code": "PLACEMAKER_BUSY", "error": "x"}
        self.assertFalse(plan_executor._definite_refusal({"status": 409, "body": other}))
        self.assertFalse(decor._refused(409, other))

    def fresh(self, **kwargs) -> None:
        self.city = Bridge(**kwargs)
        for old in (self.home / "logs").glob("*"):
            old.unlink()

    def assert_held(self, name: str, code: str = "PLACEMAKER_NOT_STOPPED") -> None:
        """还没停下：这条命令什么都不发，记录留着，游戏不放开。"""
        writes = self.writes()
        receipt = self.run_cmd(name, *(() if name == "pm_cancel" else (self.area(),)))
        self.assertEqual((receipt["code"], self.command.uncertain, self.writes()), (code, True, writes), name)
        self.assertIn("重新载入存档", receipt["reason"]["next"])
        self.assertEqual((self.city.speed, self.city.releases), (0.0, 0), name)

    def test_a_build_that_cannot_be_stopped_is_still_running(self):
        self.run_cmd("pm_preview", self.area())
        self.city.sticks = CONFIRM
        receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], self.record()["state"], self.city.speed), ("RESULT_UNKNOWN", "unknown", 0.0))
        self.assertIn("重新载入存档", receipt["next"])
        for name in ("pm_build", "pm_preview", "pm_cancel", "pm_remove"):
            self.assert_held(name)
        self.assertEqual((self.record()["state"], self.pending().exists()), ("unknown", True))
        self.assertEqual(self.run_cmd("pm_status")["stillRunning"]["cause"], "BUILD_TIMEOUT")
        self.city.stop("BUILD_TIMEOUT")
        self.assertEqual(self.run_cmd("pm_build", self.area())["state"], "placed")
        self.assertEqual((self.run_cmd("pm_cancel")["code"], self.city.speed, self.city.sent(CONFIRM)),
                         ("CANCELLED", 1.0, 1))

    def test_any_not_stopped_signal_holds_every_write(self):
        for signal in ("guard", "code", "player code", "status", "job", "result"):
            with self.subTest(signal=signal):
                self.fresh()
                self.run_cmd("pm_preview", self.area())
                if signal == "guard":
                    self.city.guard = {"job": "j1"}
                elif signal.endswith("code"):
                    result = self.city.stick("BUILD_TIMEOUT")
                    self.city.guard = None
                    if signal == "player code":
                        result.update(code="PLACEMAKER_PLAYER_BUILDING", cause="BUILT_BY_PLAYER")
                else:
                    self.city.job.update(active=False, state="failed", result={})
                    self.city.still = signal
                for name in ("pm_cancel", "pm_build", "pm_preview"):
                    self.assert_held(name, "BUILT_BY_PLAYER" if signal == "player code" else "PLACEMAKER_NOT_STOPPED")
                self.assertTrue(self.pending().exists())

    def test_a_guard_appearing_mid_command_keeps_the_game_paused(self):
        for route in (PREVIEW, CONFIRM, CANCEL):
            with self.subTest(route=route):
                self.fresh()
                if route != PREVIEW:
                    self.run_cmd("pm_preview", self.area())
                self.city.sticks = route
                if route == CONFIRM:  # 回执写 applied false、同名组已经看得见，也不能记 dropped 或 placed
                    self.city.stuck_reply = {"applied": False}
                    self.city.groups[7] = {"group": 7, "recipe": "park", "name": "isle-park", "center": [20, 12]}
                name = {PREVIEW: "pm_preview", CONFIRM: "pm_build", CANCEL: "pm_cancel"}[route]
                self.run_cmd(name, *(() if name == "pm_cancel" else (self.area(),)))
                self.assertEqual((self.city.speed, self.city.releases, self.pending().exists()), (0.0, 0, True))
                if route == CONFIRM:
                    self.assertEqual(self.record()["state"], "unknown")

    def test_a_mayor_build_outlasting_the_polls_after_confirm_is_not_dropped(self):
        self.run_cmd("pm_preview", self.area())
        self.city.mayor_first, self.city.mayor_polls = True, 9
        with patch.object(decor, "PM_POLLS", 1):
            receipt = self.run_cmd("pm_build", self.area())
        self.assertEqual((receipt["code"], self.record()["state"], self.city.speed), ("RESULT_UNKNOWN", "unknown", 0.0))

    def test_a_mayor_build_that_cannot_be_stopped_is_recorded_once_it_stops(self):
        self.run_cmd("pm_preview", self.area())
        self.city.stick("BUILT_BY_PLAYER")
        for name in ("pm_preview", "pm_build", "pm_cancel"):
            self.assert_held(name, "BUILT_BY_PLAYER")
        self.assertTrue(self.pending().exists())
        self.city.stop("BUILT_BY_PLAYER")
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "BUILT_BY_PLAYER")
        self.assertEqual((self.record()["by"], self.city.speed, self.city.sent(CONFIRM)), ("player", 1.0, 0))

    def test_a_mayor_build_is_still_recorded_after_the_bridge_forgot_the_job(self):
        old = {"group": 3, "recipe": "park", "name": "公园", "center": [5, 5]}
        for built in (False, True):
            with self.subTest(built=built):
                self.fresh()
                self.city.groups = {3: dict(old)}
                self.run_cmd("pm_preview", self.area())
                if built:
                    self.city.taken()
                self.city.job = None  # 读档或换城后桥不认得那次作业了
                receipt = self.run_cmd("pm_cancel")
                self.assertEqual(receipt["code"], "BUILT_BY_PLAYER" if built else "CANCELLED")
                if built:
                    self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
                    self.assertEqual((self.record()["group"], self.city.sent(CONFIRM)), (4, 0))

    def stranded(self) -> None:
        """confirm 没回音、桥丢了作业、市长在同地另建了同型组：账本一直说不清。"""
        self.fresh()
        self.run_cmd("pm_preview", self.area())
        self.city.lose, self.city.forget, self.city.applies = CONFIRM, True, False
        self.run_cmd("pm_build", self.area())
        self.city.lose = None
        self.city.groups = {8: {"group": 8, "recipe": "park", "name": "公园", "center": [20, 12]},
                            9: {"group": 9, "recipe": "park", "center": [22, 12]}}
        self.assertEqual(self.run_cmd("pm_build", self.area())["state"], "unknown")

    def test_a_stranded_ledger_is_settled_only_by_adopt_or_forget(self):
        self.stranded()
        groups, writes = dict(self.city.groups), self.writes()
        listed = self.run_cmd("pm_status", self.area())
        self.assertEqual([row["group"] for row in listed["ledger"]["candidates"]], [8, 9])
        self.assertIn("--adopt", listed["next"])
        for bad in (5, 9):  # 不在候选里、没有组名
            self.assertEqual(self.run_cmd("pm_status", self.area(), bad)["code"], "ADOPT_REFUSED")
        self.assertEqual(self.record()["state"], "unknown")
        receipt = self.run_cmd("pm_status", self.area(), 8)
        self.assertEqual((receipt["code"], self.record()["state"], self.record()["group"], self.record()["name"]),
                         ("ADOPTED", "placed", 8, "公园"))
        self.assertEqual((self.writes(), self.city.groups, self.city.speed), (writes, groups, 0.0))
        self.assertEqual((self.run_cmd("pm_cancel")["code"], self.city.speed), ("CANCELLED", 1.0))
        self.assertEqual(self.run_cmd("pm_build", self.area())["code"], "ALREADY_BUILT")
        self.stranded()
        writes = self.writes()
        self.assertEqual(self.run_cmd("pm_status", self.area(), None, True)["code"], "FORGOTTEN")
        self.assertEqual((self.record()["state"], self.writes(), sorted(self.city.groups)), ("dropped", writes, [8, 9]))
        self.assertEqual((self.run_cmd("pm_cancel")["code"], self.city.speed), ("CANCELLED", 1.0))

    def test_adopt_and_forget_wait_for_the_bridge_and_an_unknown_build(self):
        self.stranded()
        for block in ("guard", "active"):
            self.city.guard = {"job": "j1"} if block == "guard" else None
            self.city.job = {"job": "j9", "id": "x", "active": True, "state": "previewed"} if block == "active" else None
            self.assertEqual(self.run_cmd("pm_status", self.area(), None, True)["code"], "SETTLE_REFUSED", block)
            self.assertEqual(self.record()["state"], "unknown")
        self.fresh()
        self.build()
        self.assertEqual(self.run_cmd("pm_status", self.area(), None, True)["code"], "SETTLE_REFUSED")
        self.assertEqual(self.record()["state"], "placed")


if __name__ == "__main__":
    unittest.main()
