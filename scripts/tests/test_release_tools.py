"""Run the portable named-step entry point against the real executor and a fake bridge."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from test_plan_buildings import ROUTE, WING, SchoolCity, wing
from test_plan_executor import (ExecutorCase, SLOT, TerrainCity, WaveBridge, WaveCity, bridge_guard, city_plan, now, pe, timeout,
                                work_order_lock)

SCRIPTS = Path(__file__).resolve().parents[1]
TARGET = "SELECTED"
SHORELINE_NOT_FOUND = "no shoreline within 29m: both water and land must be in range; pick a point on the water's edge"


class WaveSchoolCity(WaveBridge, SchoolCity):
    pass


class PortableReleaseToolsTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.checkout = self.dir / "relocated checkout"
        self.scripts = self.checkout / "scripts"
        shutil.copytree(SCRIPTS / "release-tools", self.scripts / "release-tools",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.runner_path = self.scripts / "release-tools" / "z3" / "run.py"
        self.assertFalse((self.checkout / "logs").exists())

        # Leave the actual checkout's paths and process environment untouched.
        path_context = patch.object(sys, "path", sys.path.copy())
        path_context.start()
        self.addCleanup(path_context.stop)
        spec = importlib.util.spec_from_file_location("relocated_release_z3", self.runner_path)
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)
        self.assertFalse((self.checkout / "logs").exists())

        self.dir = self.checkout / "logs"
        self.plan_path = self.dir / "plans" / self.plan_path.name
        self.plan_path.parent.mkdir(parents=True)
        self.lock_path = self.dir / "work-order.lock"
        self.summary_path = self.dir / "audit_summary.json"
        for target in (patch.object(bridge_guard, "DEFAULT_LOCK_PATH", self.lock_path),
                       patch.object(work_order_lock, "DEFAULT_LOCK_PATH", self.lock_path),
                       patch.object(work_order_lock, "DEFAULT_AUDIT_SUMMARY", self.summary_path),
                       patch.object(bridge_guard, "_urllib_transport", side_effect=AssertionError("test must never use the live bridge"))):
            target.start()
            self.addCleanup(target.stop)

        self.audit(build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        self.start(self.small_plan(facilities=[
            {"id": key, "phase": 1, "service": "education", "prefab": "ElementarySchool01",
             "place": "free", "x": x, "z": 60, "rotation": 0}
            for key, x in (("UNSELECTED", 100), (TARGET, 280))
        ]))
        self.order_path = self.dir / "work-orders" / f"{self.plan_path.stem}-p1.json"
        self.save_commands = []

    def rollback_response(self, args, **_):
        self.save_commands.append(args)
        save_at = args.index("save")
        self.assertEqual(Path(args[save_at - 1]).resolve(), self.scripts / "rollback_slots.py")
        lock = bridge_guard.validate_work_order_lock(args[args.index("--lock-token") + 1])
        self.assertEqual({key: lock[key] for key in self.identity()}, self.identity())
        return subprocess.CompletedProcess(args, 0, json.dumps({"code": "SAVED", "slot": SLOT}), "")

    def identity(self) -> dict:
        order = self.order()
        return {key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}

    def invoke(self, *, save=None, args=None):
        executor, confirm, look = pe.run, pe.confirm_sent, pe.preview_steps
        output = io.StringIO()
        with (patch.object(self.runner.subprocess, "run", side_effect=save or self.rollback_response) as rollback,
              patch.object(pe, "run", side_effect=lambda *a, **kw: executor(*a, transport=self.city, **kw)) as execute,
              patch.object(pe, "confirm_sent", side_effect=lambda *a: confirm(*a, transport=self.city)),
              patch.object(pe, "preview_steps", side_effect=lambda *a: look(*a, transport=self.city)),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(output)):
            result = self.runner.main(["1", TARGET] if args is None else args)
        return result, rollback.call_count, execute.call_count, output.getvalue()

    def steps(self) -> dict:
        return {step["op_id"]: step for step in self.order()["steps"]}

    def test_direct_help_from_a_different_working_directory(self):
        for path in SCRIPTS.glob("*.py"):
            shutil.copy2(path, self.scripts / path.name)
        result = subprocess.run([sys.executable, "-B", str(self.runner_path), "--help"], cwd=self.dir.parent,
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--proposal", result.stdout)

    def test_named_step_runs_exactly_once_under_the_lock(self):
        before = self.steps()
        self.assertEqual(before["checkpoint"]["state"], "pending")
        code, saves, calls, output = self.invoke(args=["1", TARGET, "--proposal", self.order()["proposal_id"]])
        self.assertEqual((code, saves, calls), (0, 1, 1), output)
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/place"])
        self.assertEqual(self.city.buildings[0]["position"]["x"], 280)
        self.assertEqual(self.steps()[TARGET]["state"], "ok")
        self.assertEqual({key: val for key, val in self.steps().items() if key != TARGET},
                         {key: val for key, val in before.items() if key != TARGET})
        self.assertFalse(self.lock_path.exists())
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual((receipt["sent"], receipt["requested_op_id"], receipt["step_state"]), (1, TARGET, "ok"))

        before_repeat = self.order_path.read_bytes()
        _, saves, calls, output = self.invoke()
        self.assertEqual((saves, calls, len(self.city.formal())), (0, 0, 1), output)
        self.assertEqual(self.order_path.read_bytes(), before_repeat)
        self.assertFalse(self.lock_path.exists())

    def test_explicit_proposal_refuses_order_with_a_different_embedded_identity(self):
        requested = "other-proposal"
        renamed_order = self.order_path.with_name(f"{requested}-p1.json")
        original = self.order_path.read_bytes()
        renamed_order.write_bytes(original)

        with patch.object(self.runner.drv, "take", wraps=self.runner.drv.take) as acquire:
            code, saves, calls, output = self.invoke(args=["1", TARGET, "--proposal", requested])

        self.assertNotEqual(code, 0, output)
        self.assertEqual((acquire.call_count, saves, calls, self.city.posts), (0, 0, 0, []), output)
        self.assertEqual(self.order_path.read_bytes(), original)
        self.assertEqual(renamed_order.read_bytes(), original)
        self.assertFalse(self.lock_path.exists())
        self.assertFalse((self.dir / "release-tools").exists())

    def test_failed_baseline_releases_lock_and_never_calls_executor(self):
        before = self.order_path.read_bytes()

        def failed_save(args, **kwargs):
            self.rollback_response(args, **kwargs)
            return subprocess.CompletedProcess(args, 1, json.dumps({"code": "SAVE_FAILED"}), "")

        code, saves, calls, output = self.invoke(save=failed_save)
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, self.city.posts), (1, 0, []))
        self.assertEqual(self.order_path.read_bytes(), before)
        self.assertFalse(self.lock_path.exists())

    def test_existing_lock_is_preserved_without_saving_or_sending(self):
        record = work_order_lock.acquire(**self.identity(), lock_path=self.lock_path)
        self.addCleanup(work_order_lock.release, record["token"], lock_path=self.lock_path)
        original = self.lock_path.read_bytes()
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, self.city.posts), (0, 0, []))
        self.assertEqual(self.lock_path.read_bytes(), original)

    def test_relocated_driver_readings_are_get_only_and_keep_unknown_values(self):
        self.city.driving_vehicles = None

        def fake_read(**request):
            self.assertEqual(request["method"], "GET")
            if urlsplit(request["url"]).path == "/city/labor":
                return {"status": 200, "body": json.dumps({"employed": 245, "levels": [245, 0]})}
            return self.city(**request)

        token = self.runner.drv.take(self.order())
        try:
            with patch.object(bridge_guard, "_urllib_transport", side_effect=fake_read):
                readings, _ = self.runner.drv.readings(token)
            self.assertEqual(readings["labor"], {"employed": 245})
            self.assertEqual(readings["per1000"], (None, 0.8))
            self.assertEqual(self.city.posts, [])
        finally:
            self.runner.drv.drop(token)
        self.assertFalse(self.lock_path.exists())

    def test_timeout_cannot_send_again_in_this_run_or_on_restart(self):
        self.city.next = [timeout(False)]
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, len(self.city.formal())), (1, 1, 1), output)
        self.assertEqual(self.steps()[TARGET]["result"]["response"]["error"], "BRIDGE_TIMEOUT")
        self.assertNotEqual(self.steps()[TARGET]["state"], "ok")
        self.assertFalse(self.lock_path.exists())

        before = self.order_path.read_bytes()
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, len(self.city.formal())), (0, 0, 1), output)
        self.assertEqual(self.order_path.read_bytes(), before)
        self.assertFalse(self.lock_path.exists())

    def test_recompiled_timeout_does_not_make_the_old_request_eligible(self):
        self.city.next = [timeout(False)]
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, len(self.city.formal())), (1, 1, 1), output)

        old_revision = self.order()["revision"]
        self.next_revision(build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        target = self.steps()[TARGET]
        self.assertEqual((target["state"], target["attempts"], target["result"]["sent_revision"]),
                         ("unknown", 1, old_revision))
        self.assertGreater(self.order()["revision"], old_revision)
        self.assert_restart_refuses_prior_send()

    def test_recompiled_was_sent_step_does_not_send_when_the_old_entity_is_absent(self):
        code, saves, calls, output = self.invoke()
        self.assertEqual((code, saves, calls, len(self.city.formal())), (0, 1, 1, 1), output)

        # Model a fresh snapshot after the former result disappeared from the world.
        self.city.buildings.clear()
        old_revision = self.order()["revision"]
        self.next_revision(build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        target = self.steps()[TARGET]
        self.assertEqual((target["state"], target["attempts"], target["was_sent"], target["result"]["sent_revision"]),
                         ("pending", 0, True, old_revision))
        self.assertGreater(self.order()["revision"], old_revision)
        self.assert_restart_refuses_prior_send()

    def batch_plan(self, count):
        ids = [f"FACILITY-{n}" for n in range(count)]
        self.start(self.small_plan(facilities=[
            {"id": key, "phase": 1, "service": "education", "prefab": "ElementarySchool01",
             "place": "free", "x": 100 + n * 180, "z": 60, "rotation": 0}
            for n, key in enumerate([*ids, "UNSELECTED"])
        ]))
        return ids

    @patch.object(pe, "FACILITIES_PER_SAVE", 5)
    def test_batch_uses_one_lock_and_baseline_and_archives_after_five_and_at_tail(self):
        selected = self.batch_plan(6)[::-1]
        prior = self.steps()
        snapshots = []

        def archive(saver):
            lock = bridge_guard.validate_work_order_lock(saver.token)
            self.assertEqual(saver.token, self.save_commands[0][-1])
            self.assertEqual(lock["wo_id"], self.order()["wo_id"])
            snapshots.append(len(self.city.formal()))
            return {"ok": True, "code": "ARCHIVED", "name": f"post-{len(snapshots)}"}

        with patch.object(self.runner.rollback_slots.Rollback, "archive", autospec=True, side_effect=archive):
            code, saves, calls, output = self.invoke(args=["1", *selected, "--proposal", self.order()["proposal_id"]])
        self.assertEqual((code, saves, calls, snapshots), (0, 1, 6, [5, 6]), output)
        self.assertEqual([building["position"]["x"] for building in self.city.buildings], [1000, 820, 640, 460, 280, 100])
        self.assertEqual({key: val for key, val in self.steps().items() if key not in selected},
                         {key: val for key, val in prior.items() if key not in selected})
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual((receipt["requested_op_ids"], receipt["sent"], receipt["baseline_slot"]), (selected, 6, SLOT))
        self.assertFalse(self.lock_path.exists())

    @patch.object(pe, "FACILITIES_PER_SAVE", 5)
    def test_group_of_exactly_five_archives_only_once(self):
        selected = self.batch_plan(5)
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive:
            code, saves, calls, output = self.invoke(args=["1", *selected])
        self.assertEqual((code, saves, calls, archive.call_count), (0, 1, 1, 1), output)  # 五座合成一组，只开工一次

    @staticmethod
    def refusal(*, residue=0):
        return {"verdict": "blocked", "preview": True, "applied": False,
                "unchanged": {"status": "RESIDUE" if residue else "PASS", "changed": [],
                              "residue": {"temp": residue, "errorMarkers": 0, "definitions": 0}}}

    def test_facilities_handed_over_in_waves_leave_the_same_receipt_as_one_by_one(self):
        """七座普通设施，全城体检没放行：旧桥逐件、新桥整波，回执行、存档时机、工单状态一致；要求一件没成就停时不用整波。"""
        refused = lambda build: (409, {"error": "operation blocked by game validation (OverlapExisting); nothing was changed"})
        for answer, flags in ((None, ()), (refused, ()), (refused, ("--stop-on-refusal",)), (timeout(False), ())):
            seen = []
            for capable in (False, True):
                self.setUp()
                self.city = WaveCity()
                self.city.capabilities = ["buildBatchV1"] if capable else []
                self.audit(build_allowed=False, build_blockers=["FORECAST_BREACHED"])
                selected, saved = self.batch_plan(7), []
                self.city.next = [lambda build: build(), answer] if answer else []
                with patch.object(self.runner.rollback_slots.Rollback, "archive", autospec=True,
                                  side_effect=lambda _: saved.append(len(self.city.buildings)) or {"ok": True, "code": "ARCHIVED"}):
                    output = self.invoke(args=["1", *selected, *flags])[3]
                receipt = self.receipt()
                seen.append(([(row["requested_op_id"], row["code"], row["sent"], row["step_state"], row["op_id"]) for row in receipt["steps"]],
                             {key: receipt.get(key) for key in ("code", "sent", "refused", "stopped_at", "stop_code")}, saved,
                             {op: (step["state"], step["attempts"]) for op, step in self.steps().items()}, self.city.formal()))
                self.assertEqual(bool(self.city.batches), capable and not flags, output)
            with self.subTest(answer=answer, flags=flags):
                self.assertEqual(*seen)

    def test_wings_left_open_by_a_broken_wave_are_asked_about_before_anything_is_sent(self):
        """整波中途断掉：再点名时桥说没开始的那几所接着装，装过的只读回。"""
        ids = self.wings()
        self.city.__class__ = WaveSchoolCity
        self.city.capabilities, self.city.boot, self.city.batches, self.city.jobs = ["buildBatchV1"], "boot-1", [], {}
        self.city.cancelled, self.city.calls, self.city.lag, self.city.lost, self.city.doom = [], 0, 0, None, lambda *_: None
        get = self.city.get

        def stop(path, q):
            if path == "/build/batch/status" and len(self.city.batches) == 2:
                rows = self.city.jobs[q["job"]]["items"]
                rows[1:] = [{"id": row["id"], "state": "not_started"} for row in rows[1:]]
                self.city.wings = {40: self.city.wings[40]}
                raise KeyboardInterrupt
            return get(path, q)
        with patch.object(self.city, "get", stop), self.assertRaises(KeyboardInterrupt):
            self.wing_run(ids)
        self.assertEqual([self.steps()[key]["state"] for key in ids], ["sent"] * 3)
        code, _, _, output = self.wing_run(ids)
        self.assertEqual((code, self.installs(), sorted(self.city.wings)), (0, [40, 41, 42, 41, 42], [40, 41, 42]), output)
        self.assertEqual([(row["requested_op_id"], row["sent"]) for row in self.receipt()["steps"]], [("W0", 0), ("W1", 1), ("W2", 1)])

    def test_clean_facility_refusal_leaves_other_named_steps_and_batch_archive_available(self):
        first, second, third = selected = self.batch_plan(3)
        post = self.city.post

        def bridge_post(path, query):
            if path == "/build/preview/place" and float(query["x"]) == 280:
                self.city.posts.append((path, query))
                return {**self.refusal(), "verdict": "pass", "warnings": [{"type": "NoRoadAccess"}]}
            return post(path, query)

        with (patch.object(self.city, "post", side_effect=bridge_post),
              patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive):
            code, saves, calls, output = self.invoke(args=["1", *selected])
        self.assertIn("BATCH_PARTIAL", output)
        self.assertEqual((code, saves, calls, archive.call_count), (1, 1, 2, 1), output)  # 从被拒那座之后重新起一次
        self.assertEqual([(op, self.steps()[op]["state"]) for op in selected], [(first, "ok"), (second, "pending"), (third, "ok")])
        self.assertEqual([float(query["x"]) for _, query in self.city.formal()], [100, 460])
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual((receipt["refused"], receipt["steps"][1]["code"]), ([second], "PREVIEW_WARNING"))

    def receipt(self, **_) -> dict:
        """最近一份 z3 回执。"""
        folder = self.dir / "release-tools" / "z3"
        return json.loads(max(folder.glob("r1_*.json"), key=lambda p: p.stat().st_mtime_ns).read_text(encoding="utf-8"))

    def wings(self, count=3) -> list[str]:
        """现成的几所小学各加一栋附属楼。"""
        self.city = SchoolCity([100 + 180 * n for n in range(count)])
        self.order_path.unlink()
        ids = [f"W{n}" for n in range(count)]
        self.start(self.small_plan(building_upgrades=[wing(key, 100 + 180 * n) for n, key in enumerate(ids)]))
        return ids

    def wing_run(self, ids):
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
            return self.invoke(args=["1", *ids])

    def installs(self) -> list[int]:
        return [int(query["index"]) for path, query in self.city.formal() if path == ROUTE]

    def test_refused_wing_keeps_the_bridge_words_and_the_other_schools_go_on(self):
        ids = self.wings()
        self.city.refusals[41] = "the building is destroyed; rebuild it first"
        code, saves, _, output = self.wing_run(ids)
        receipt = self.receipt()
        self.assertEqual((code, saves, receipt["code"], receipt["refused"], self.installs()), (1, 1, "BATCH_PARTIAL", ["W1"], [40, 42]), output)
        self.assertEqual(receipt["steps"][1]["reason"]["refused"], "the building is destroyed; rebuild it first")
        self.assertEqual([row.get("capacity") for row in receipt["steps"]],
                         [{"before": 1000, "after": 1500}, None, {"before": 1000, "after": 1500}])
        self.assertEqual(receipt["capacity_added"], 1000)
        self.assertEqual([self.steps()[key]["state"] for key in ids], ["ok", "pending", "ok"])

    def test_ground_that_cannot_be_levelled_yet_does_not_stop_the_named_roads(self):
        """地形整平没按编号批准、桥没打开地形写入，都只停这一处；做得了时多刷几轮也不占后面路的额度。"""
        for approved, enabled, state in ((False, True, "pending"), (True, False, "pending"), (True, True, "ok")):
            with self.subTest(approved=approved, enabled=enabled):
                self.setUp()
                self.audit()
                self.city = TerrainCity()
                self.city.enabled = enabled
                plan = self.small_plan(terrains=[{"id": "T", "phase": 1, "rect": [0, 200, 80, 280], "target": 104}])
                self.write_plan(plan)
                approval = city_plan.approve(plan, [1], "市长", "对话", t0=["T"] if approved else [])
                self.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")
                self.compile()
                self.city.session = {"sessionGuid": "ground", "loadGeneration": 1}
                self.register_slot()
                output = self.run_named(*self.steps())
                self.assertEqual([step["state"] for step in self.steps().values()], [state, "ok", "ok"], output)
                self.assertEqual(self.receipt()["refused"], [] if state == "ok" else ["T"])

    def test_ground_levelled_half_way_can_be_named_again(self):
        """刷了一轮、读回过就停下的整平，再点名接着刷，不当成结果不明。"""
        self.audit()
        self.city = TerrainCity()
        plan = self.small_plan(terrains=[{"id": "T", "phase": 1, "rect": [0, 200, 80, 280], "target": 104}])
        self.write_plan(plan)
        self.plan_path.with_name("plan-a.approval.json").write_text(
            json.dumps(city_plan.approve(plan, [1], "市长", "对话", t0=["T"])), encoding="utf-8")
        self.compile()
        self.city.session = {"sessionGuid": "ground", "loadGeneration": 1}
        self.register_slot()
        brush = self.city.brush

        def nudged(body, preview):
            reply = brush(body, preview)
            self.city.frame += not preview  # 有人碰了一下，帧号变了
            return reply

        with patch.object(self.city, "brush", nudged):
            output = self.run_named("T")
        self.assertEqual((self.steps()["T"]["state"], self.steps()["T"]["result"]["parts"]), ("pending", 1), output)
        output = self.run_named("T")
        self.assertEqual((self.steps()["T"]["state"], self.city.rounds), ("ok", 2), output)

    def test_a_step_this_bridge_cannot_do_still_stops_the_group_there(self):
        ids, allow = self.wings(), pe._Run.allow

        def unsupported(job, step):
            if step["op_id"] == "W1":
                raise pe.Halt("BRIDGE_UNSUPPORTED", "现装桥不支持")
            return allow(job, step)
        with patch.object(pe._Run, "allow", unsupported):
            self.wing_run(ids)
        receipt = self.receipt()
        self.assertEqual((receipt["code"], receipt["stopped_at"], [row["requested_op_id"] for row in receipt["steps"]], self.installs()),
                         ("BATCH_STOPPED", "W1", ["W0", "W1"], [40]))

    def test_wing_blocked_by_the_native_preview_does_not_stop_the_other_schools(self):
        ids, post = self.wings(), self.city.post

        def bridge_post(path, query):
            if path == "/build/preview/building-upgrade" and query["index"] == "41":
                return {**self.refusal(), "errors": [{"type": "OverlapExisting"}], "errorCount": 1}
            return post(path, query)

        with patch.object(self.city, "post", side_effect=bridge_post):
            _, _, _, output = self.wing_run(ids)
        receipt = self.receipt()
        self.assertEqual((receipt["refused"], self.installs()), (["W1"], [40, 42]), output)
        self.assertEqual(receipt["steps"][1]["reason"]["body"]["errors"], [{"type": "OverlapExisting"}])

    def test_wing_with_a_lost_answer_is_never_sent_twice_but_is_recognised(self):
        for built in (True, False):
            with self.subTest(built=built):
                ids = self.wings()
                self.city.next = [timeout(built)]
                self.city.busy = True  # 桥一直忙：当场读不出做没做成
                self.assertEqual((self.wing_run(ids)[0], self.receipt()["code"], self.installs()), (1, "BATCH_STOPPED", [40]))
                self.assertEqual(self.steps()["W0"]["state"], "unknown")
                self.city.busy = False
                code, _, _, output = self.wing_run(ids)
                self.assertEqual(self.installs(), [40, 41, 42], output)  # 其余照常，这一所不重发
                self.assertEqual((code, self.steps()["W0"]["state"]), (0, "ok") if built else (1, "unknown"), output)
                self.assertEqual(self.receipt()["refused"], [] if built else ["W0"])

    def test_a_lost_wing_is_not_recognised_in_another_city_or_while_loading(self):
        ids, read = self.wings(), self.city.get
        self.city.next = [timeout(True)]
        self.city.busy = True
        self.wing_run(ids[:1])
        self.city.busy = False
        for wrong, stop in (({"cityName": "别的城"}, "CITY_MISMATCH"), ({"isLoading": True}, "CITY_NOT_READY")):
            with (self.subTest(stop=stop),
                  patch.object(self.city, "get", side_effect=lambda path, query: {**read(path, query), **(wrong if path == "/state" else {})})):
                code, _, _, output = self.wing_run(ids[:1])
                self.assertEqual((code, self.receipt()["steps"][0]["code"], self.steps()["W0"]["state"]), (1, stop, "unknown"), output)

    def test_wings_done_before_a_recompile_are_recognised_by_name(self):
        ids = self.wings()
        self.wing_run(ids[:2])
        self.next_revision()
        self.assertEqual(self.steps()["W0"]["state"], "pending")
        code, _, _, output = self.wing_run(ids)
        self.assertEqual((code, self.receipt()["code"], self.installs()), (0, "BATCH_COMPLETE", [40, 41, 42]), output)

    def test_pending_step_already_on_site_is_recorded_without_sending(self):
        self.city.build("/build/place", {"x": "280", "z": "60", "prefab": "ElementarySchool01"})
        road = next(op for op, step in self.steps().items() if step["expect"]["kind"] == "net")
        self.city.build("/build/road/connect", {key: str(value) for key, value in self.steps()[road]["params"].items()})
        for op in (TARGET, road):
            code, _, _, output = self.invoke(args=["1", op])
            self.assertEqual((code, self.steps()[op]["state"], self.steps()[op]["attempts"]), (0, "ok", 0), output)
        self.assertEqual(self.city.formal(), [])

    def elsewhere(self, ids):
        """把主工单恢复成施工前的样子，另留一份做成的副本和回执，同在别的检出目录里跑过以后。"""
        before = self.order_path.read_bytes()
        self.wing_run(ids)
        copy_path, receipt_path = self.dir.parent / "copy-p1.json", self.dir.parent / "copy-receipt.json"
        copy_path.write_bytes(self.order_path.read_bytes())
        receipt_path.write_text(json.dumps({**self.receipt(), "work_order": str(copy_path)}), encoding="utf-8")
        self.order_path.write_bytes(before)
        return copy_path, receipt_path

    def write_back(self, ids, copy_path, receipt_path):
        return self.invoke(args=["1", *ids, "--wo", str(self.order_path), "--record-from", str(copy_path), "--receipt", str(receipt_path)])

    def test_steps_done_in_another_copy_are_written_back_without_touching_the_game(self):
        ids = self.wings()
        paths = self.elsewhere(ids[:2])
        before, self.city.posts = self.steps(), []
        code, saves, calls, output = self.write_back(ids[:2], *paths)
        self.assertEqual((code, saves, calls, self.city.posts), (0, 0, 0, []), output)
        done = self.steps()
        self.assertEqual([(done[key]["state"], done[key]["attempts"]) for key in ids], [("ok", 1), ("ok", 1), ("pending", 0)])
        self.assertEqual(done["W0"]["result"]["capacity"], {"before": 1000, "after": 1500})
        self.assertEqual({key: step for key, step in done.items() if key not in ids[:2]},
                         {key: step for key, step in before.items() if key not in ids[:2]})
        self.assertFalse(self.lock_path.exists())

    def test_write_back_refuses_another_order_or_a_step_that_was_not_read_back(self):
        ids = self.wings()
        copy_path, receipt_path = self.elsewhere(ids[:2])
        before, good = self.order_path.read_bytes(), json.loads(copy_path.read_text(encoding="utf-8"))
        self.assertNotEqual(self.write_back(ids, copy_path, receipt_path)[0], 0)  # W2 没做过，整批不写
        self.assertEqual(self.order_path.read_bytes(), before)
        for change in ({"save_id": "another-save"}, {"plan_sha256": "0" * 64}, {"revision": good["revision"] - 1}):
            with self.subTest(change=change):
                copy_path.write_text(json.dumps({**good, **change}), encoding="utf-8")
                code, _, _, output = self.write_back(ids[:2], copy_path, receipt_path)
                self.assertNotEqual(code, 0, output)
                self.assertEqual(self.order_path.read_bytes(), before)

    def test_write_back_refuses_a_receipt_from_another_run_of_the_same_order(self):
        """演练副本的身份和真的一样，回执对不上那份副本就不写。旧回执没记工单路径，按发送那一帧和存档认。"""
        ids = self.wings()
        copy_path, receipt_path = self.elsewhere(ids[:2])
        before, receipt = self.order_path.read_bytes(), json.loads(receipt_path.read_text(encoding="utf-8"))
        steps = json.loads(copy_path.read_text(encoding="utf-8"))["steps"]
        sent = next(step["result"] for step in steps if step["op_id"] == "W0")
        archive = {"ok": True, "frame": sent["sent_frame"], "saved_at": "2099-01-01T00:00:00.1234567+09:00"}
        old = {key: value for key, value in receipt.items() if key != "work_order"}
        for good, body in ((False, {**receipt, "work_order": str(self.dir.parent / "rehearsal-p1.json")}),
                           (False, {**old, "archives": [{**archive, "frame": sent["sent_frame"] + 1}]}),
                           (False, {**old, "archives": [{**archive, "saved_at": "2020-01-01T00:00:00.1234567+09:00"}]}),
                           (False, {**old, "archives": [{"ok": True}]}),
                           (True, {**old, "archives": [archive]})):
            with self.subTest(body=body.get("work_order") or body["archives"]):
                receipt_path.write_text(json.dumps(body), encoding="utf-8")
                code, _, _, output = self.write_back(ids[:2], copy_path, receipt_path)
                self.assertEqual((code == 0, self.order_path.read_bytes() != before), (good, good), output)

    def named_zones(self, zone, count=2, **audit):
        self.audit()
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": zone, "density": "low",
                                          "rect": [n * 160, 0, n * 160 + 80, 80]} for n in range(count)]))
        self.run_order()
        self.next_revision(**audit)
        self.city.posts.clear()

    def test_named_zones_share_one_run_and_each_is_still_previewed_and_read_back(self):
        """一批划区只准备一次；中间一框被拒，只从它后面重新起一次。"""
        for refused, runs in ((None, 1), ("Z1", 2)):
            with self.subTest(refused=refused):
                self.setUp()
                self.named_zones("EU Commercial Low", 3, build_allowed=False, build_blockers=["FORECAST_BREACHED"])
                get, post, cells = self.city.get, self.city.post, []

                def count(path, q):
                    cells.append(path) if path == "/city/zoning/cells" else None
                    return get(path, q)

                def refuse(path, q):
                    if refused and path == "/build/preview/zone" and float(q["x1"]) == 160:
                        self.city.posts.append((path, q))
                        return self.refusal()
                    return post(path, q)
                with (patch.object(self.city, "get", count), patch.object(self.city, "post", refuse),
                      patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"})):
                    code, saves, calls, output = self.invoke(args=["1", *(f"Z{n}" for n in range(3))])
                self.assertEqual((saves, calls), (1, runs), output)
                done = [f"Z{n}" for n in range(3) if f"Z{n}" != refused]
                self.assertEqual([op for op, step in self.steps().items() if step["state"] == "ok" and op.startswith("Z")], done, output)
                sent = [float(q["x1"]) for path, q in self.city.posts if path == "/build/zone"]
                self.assertEqual(sent, [160.0 * int(op[1]) for op in done])
                self.assertGreaterEqual(len(cells), len(done) + runs)  # 每框发送后都重读，每次起头也读
                receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                self.assertEqual([(row["requested_op_id"], row["sent"], row["step_state"]) for row in receipt["steps"]],
                                 [(f"Z{n}", int(f"Z{n}" != refused), "pending" if f"Z{n}" == refused else "ok") for n in range(3)])
                self.assertEqual((receipt["sent"], receipt["refused"]), (len(done), [refused] if refused else []))

    def test_a_tia_receipt_reaches_the_executor_for_one_zone_and_for_a_batch(self):
        """附了回执才划得上；没附、或方案对不上，照旧由执行器拦下，一框也不发。"""
        for names in (["Z0"], ["Z0", "Z1"]):
            with self.subTest(names=names):
                self.setUp()
                self.audit()
                self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": "Residential High", "density": "high",
                                                  "rect": [n * 160, 0, n * 160 + 80, 80]} for n in range(len(names))]))
                self.run_order()
                self.next_revision()
                good = ExecutorCase.receipt(self, housing={"population": 5000, "population_increment": 500, "blocks":
                                                           pe.city_plan.high_density_blocks(pe.city_plan.load_plan(self.plan_path), 1)})
                path = self.dir / "tia.json"
                for receipt, code in ((None, "TIA_REQUIRED"), ({**good, "plan_sha256": "0" * 64}, "TIA_PLAN_MISMATCH"), (good, None)):
                    path.write_text(json.dumps(receipt), encoding="utf-8")
                    self.city.posts.clear()
                    with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
                        result, *_, output = self.invoke(args=["1", *names, *(["--tia-receipt", str(path)] if receipt else [])])
                    sent = [q for route, q in self.city.posts if route == "/build/zone"]
                    self.assertEqual((result, len(sent)), (1, 0) if code else (0, len(names)), output)
                    if code:
                        written = [item.read_text(encoding="utf-8") for item in (self.dir / "release-tools" / "z3").glob("r1_*.json")]
                        self.assertTrue(any(code in text for text in written), (code, output))

    def test_zones_sent_in_one_request_leave_the_same_receipt_as_one_by_one(self):
        """同一批框在有、没有整批接口的桥上：回执行、合计、工单状态一致；要求一框没成就停时不用整批。"""
        def leave(city, n, build):
            reply = build()
            for cell in city.cells:
                if n * 160 <= cell[0] <= n * 160 + 80:
                    cell[2] = -1
            return reply
        for missed, flags in ((None, ()), (1, ()), (1, ("--stop-on-refusal",))):
            seen = []
            for capable in (False, True):
                self.setUp()
                self.named_zones("EU Commercial Low", 3, build_allowed=False, build_blockers=["FORECAST_BREACHED"])
                self.city.capabilities = ["zoneBatch"] if capable else []
                build = self.city.build
                if missed is not None:
                    self.city.build = lambda path, q: leave(self.city, missed, lambda: build(path, q))
                with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
                    output = self.invoke(args=["1", "Z0", "Z1", "Z2", *flags])[3]
                receipt = json.loads(next((self.dir / "release-tools" / "z3").glob("r1_*.json")).read_text(encoding="utf-8"))
                seen.append(([(row["requested_op_id"], row["code"], row["sent"], row["step_state"], row["op_id"]) for row in receipt["steps"]],
                             {key: receipt.get(key) for key in ("code", "sent", "refused", "stopped_at", "stop_code")}, len(receipt["archives"]),
                             {op: (step["state"], step["attempts"]) for op, step in self.steps().items()}))
                self.assertEqual(any(path == "/build/zone/batch" for path, _ in self.city.formal()), capable and not flags, output)
            with self.subTest(missed=missed, flags=flags):
                self.assertEqual(*seen)

    def test_an_unclear_batch_request_lists_every_box_it_carried(self):
        self.named_zones("EU Commercial Low", 3, build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        self.city.capabilities, self.city.next = ["zoneBatch"], [timeout(False)]
        self.assertIn("BATCH_STOPPED sent=3", self.invoke(args=["1", "Z0", "Z1", "Z2"])[3])
        receipt = json.loads(next((self.dir / "release-tools" / "z3").glob("r1_*.json")).read_text(encoding="utf-8"))
        self.assertEqual((receipt["stopped_at"], [(row["requested_op_id"], row["code"], row["step_state"]) for row in receipt["steps"]]),
                         ("Z0", [(f"Z{n}", "STEP_UNKNOWN", "unknown") for n in range(3)]))

    def test_a_held_zone_keeps_the_batch_going_one_box_at_a_time(self):
        """有框扣着等市长时不合组：到那一框就停，后面的不先划。"""
        self.named_zones("EU Commercial Low", 3)
        held = {"Z1": "等市长定"}
        with (patch.object(self.runner.pe.consultation, "active_holds", return_value=held),
              patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"})):
            code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1", "Z2"])
        self.assertIn("BATCH_STOPPED", output)
        self.assertEqual((code, calls, [self.steps()[op]["state"] for op in ("Z0", "Z1", "Z2")]),
                         (1, 2, ["ok", "pending", "pending"]), output)

    def test_zones_under_different_audit_rules_are_not_grouped(self):
        """商业框不看综合体检，住宅框要看：不能因为排在一起就让商业框也等体检。"""
        self.audit()
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": zone, "density": "low",
                                          "rect": [n * 160, 0, n * 160 + 80, 80]}
                                         for n, zone in enumerate(("EU Commercial Low", "EU Commercial Low", "EU Residential Low"))]))
        self.run_order()
        self.next_revision(coverage_complete=False)
        code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1", "Z2"])
        self.assertIn("BATCH_STOPPED", output)
        self.assertEqual((calls, [self.steps()[op]["state"] for op in ("Z0", "Z1", "Z2")]), (2, ["ok", "ok", "pending"]), output)

    def test_clean_zone_refusal_leaves_other_named_zone_available(self):
        self.named_zones("EU Commercial Low", build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        post = self.city.post

        def bridge_post(path, query):
            if path == "/build/preview/zone" and float(query["x1"]) == 0:
                self.city.posts.append((path, query))
                return self.refusal()
            return post(path, query)

        with (patch.object(self.city, "post", side_effect=bridge_post),
              patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive):
            code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1"])
        self.assertIn("BATCH_PARTIAL", output)
        self.assertEqual((code, saves, calls, archive.call_count), (1, 1, 2, 1), output)
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/zone"])
        self.assertEqual((self.steps()["Z0"]["state"], self.steps()["Z1"]["state"]), ("pending", "ok"))

    def test_a_box_with_no_cell_to_zone_does_not_stop_the_batch_unless_the_preview_left_something(self):
        for residue, state, formal in ((0, "ok", ["/build/zone"]), (1, "pending", [])):
            with self.subTest(residue=residue):
                self.setUp()
                self.named_zones("EU Commercial Low", build_allowed=False, build_blockers=["FORECAST_BREACHED"])
                post = self.city.post
                empty = {**self.refusal(residue=residue), "verdict": "nothing_generated", "errors": [], "errorCount": 0,
                         "zoning": {"changedCells": 0, "occupiedCells": 0}}

                def bridge_post(path, query):
                    if path == "/build/preview/zone" and float(query["x1"]) == 0:
                        self.city.posts.append((path, query))
                        return empty
                    return post(path, query)

                with (patch.object(self.city, "post", side_effect=bridge_post),
                      patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"})):
                    output = self.invoke(args=["1", "Z0", "Z1"])[3]
                self.assertIn("BATCH_STOPPED" if residue else "BATCH_PARTIAL", output)
                self.assertEqual([path for path, _ in self.city.formal()], formal)
                self.assertEqual((self.steps()["Z0"]["state"], self.steps()["Z1"]["state"]), ("pending", state))

    def test_a_box_over_a_protected_office_is_left_out_and_the_next_box_goes_on(self):
        self.named_zones("EU Commercial Low", build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        self.city.preview = {**self.refusal(), "verdict": "pass"}  # 预演正常跑完、清场干净
        with patch.object(pe._Run, "occupied_office", lambda job, step: step["op_id"] == "Z0"):
            output = self.run_named("Z0", "Z1")
        self.assertIn("BATCH_PARTIAL", output)
        self.assertEqual((self.steps()["Z0"]["state"], self.steps()["Z1"]["state"]), ("pending", "ok"))
        self.assertEqual(len(self.city.formal()), 1)
        receipt = json.loads(next((self.dir / "release-tools" / "z3").glob("r1_*.json")).read_text(encoding="utf-8"))
        self.assertEqual((receipt["refused"], receipt["steps"][0]["code"]), (["Z0"], "DEMOLISH_PROTECTED"))

    def test_a_zone_the_game_took_but_did_not_paint_is_settled_without_sending_again(self):
        self.named_zones("EU Commercial Low", build_allowed=False, build_blockers=["FORECAST_BREACHED"])
        self.city.next = [lambda build: {"zoned": True}]  # 桥回成功，现场一格没变
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
            output = self.invoke(args=["1", "Z0", "Z1"])[3]
            self.assertIn("BATCH_PARTIAL", output)
            self.assertEqual((self.steps()["Z0"]["state"], self.steps()["Z1"]["state"]), ("failed", "ok"))
            self.next_revision(build_allowed=False, build_blockers=["FORECAST_BREACHED"])
            self.assertEqual(self.steps()["Z0"]["state"], "unknown")
            before = len(self.city.formal())
            output = self.invoke(args=["1", "Z0"])[3]
            self.assertIn("READBACK_MISMATCH", output)
            self.assertEqual((self.steps()["Z0"]["state"], len(self.city.formal())), ("failed", before), output)

    def refused_road(self, site=lambda params: None):
        """一段路和一座不挨着它的学校；路正式发送时被游戏校验拒绝，桥写明什么都没动。"""
        self.audit()
        self.start(self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                               "place": "free", "x": 280, "z": 60, "rotation": 0}]))
        road = next(op for op, step in self.steps().items() if step["expect"]["kind"] == "net")

        def refuse(_):
            site({key: str(value) for key, value in self.steps()[road]["params"].items()})
            return 409, {"error": "building the connection blocked by game validation (SteepSlope); nothing was changed"}

        self.city.next = [refuse]
        return road

    def run_named(self, *args):
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
            return self.invoke(args=["1", *args])[3]

    def test_preview_only_never_builds_saves_or_touches_the_work_order(self):
        self.audit()
        self.start(self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                               "place": "free", "x": 280, "z": 60, "rotation": 0}]))
        roads = [op for op, step in self.steps().items() if step["expect"]["kind"] == "net"]
        before = self.order_path.read_bytes()
        post = self.city.post
        for verdict, residue, code, word, asked in (
                ("pass", 0, 0, "PREVIEW_PASSED", ["/build/preview/network", "/build/preview/place"]),
                ("blocked", 0, 1, "PREVIEW_REFUSED",
                 ["/build/preview/network", *["/build/preview/road/connect"] * len(roads), "/build/preview/place"]),
                ("pass", 1, 1, "PREVIEW_NOT_CLEARED", ["/build/preview/network"])):  # 没清干净就不接着预演
            with self.subTest(verdict=verdict, residue=residue):
                sent = []

                def bridge_post(path, query):
                    sent.append(path)
                    reply = post(path, query)
                    body = reply["body"] if isinstance(reply, dict) and "body" in reply else reply
                    return {**body, **self.refusal(residue=residue), "verdict": verdict}

                with patch.object(self.city, "post", side_effect=bridge_post):
                    result, saves, runs, output = self.invoke(args=["1", *roads, "F", "--preview-only"])
                self.assertEqual((result, saves, runs, sent), (code, 0, 0, asked), output)
                self.assertIn(word, output)
                self.assertEqual(self.order_path.read_bytes(), before)
                self.assertFalse(self.lock_path.exists())

    def test_preview_only_judges_like_the_real_run(self):
        self.audit()
        self.start(self.small_plan())
        first, second = [op for op, step in self.steps().items() if step["expect"]["kind"] == "net"][:2]
        post, unchanged = self.city.post, self.refusal()["unchanged"]

        def look(*ops):
            def bridge_post(path, query):
                reply = post(path, query)
                return {**reply, "preview": True, "applied": False, "unchanged": unchanged} if isinstance(reply, dict) else reply
            with patch.object(self.city, "post", side_effect=bridge_post):
                return self.invoke(args=["1", *ops, "--preview-only"])[3]

        self.assertIn("能建，成片预演", look(first, second))
        output = look(second)  # 要接的那条还没建，正式施工也会停在这里
        self.assertIn("PREVIEW_REFUSED", output)
        self.assertIn("NOT_JOINED", output)
        self.city.has_network = False  # 桥没有成片预演：逐段看，接着没建的那段说看不出
        self.assertIn("PREVIEW_PARTIAL", look(first, second))
        self.assertEqual(self.city.formal(), [])

    def test_a_road_the_game_refused_is_settled_and_an_unrelated_step_goes_on(self):
        road = self.refused_road()
        self.assertIn("BATCH_PARTIAL", self.run_named(road, "F"))
        self.assertEqual((self.steps()[road]["state"], self.steps()["F"]["state"], len(self.city.formal())), ("failed", "ok", 2))

    def test_named_roads_are_laid_together_and_the_bad_one_is_found_on_its_own(self):
        """点名的几段路一次铺成；有一段被挡时只记在它头上，前后的路照建。"""
        for blocked, odd, sent in ((False, False, ["/build/network"]), (True, False, ["/build/road/connect"] * 2),
                                   (False, True, ["/build/road/connect"] * 3)):  # 成片预演没做成：照旧逐段
            with self.subTest(blocked=blocked, odd=odd):
                self.setUp()
                self.audit()
                plan = self.small_plan()
                plan["nodes"].append({"id": "N4", "x": 0, "z": 300})
                plan["links"].append({"id": "L3", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N2", "to": "N4"})
                self.start(plan)
                self.city.session = {"sessionGuid": "roads", "loadGeneration": 1}
                self.register_slot()
                roads = [op for op, step in self.steps().items() if step["expect"]["kind"] == "net"]
                bad = next(op for op, step in self.steps().items() if step["params"].get("x2") == 480) if blocked else None
                self.city.steep = {bad}
                post = self.city.post

                def bridge_post(path, query):
                    if odd and path == "/build/preview/network":
                        return 400, {"error": "bad segments"}
                    if bad and path == "/build/preview/road/connect" and float(query["x2"]) == 480:
                        self.city.posts.append((path, query))
                        return self.refusal()
                    return post(path, query)
                with patch.object(self.city, "post", side_effect=bridge_post):
                    output = self.run_named(*roads)
                self.assertEqual({op: step["state"] for op, step in self.steps().items() if op in roads},
                                 {op: "pending" if op == bad else "ok" for op in roads}, output)
                self.assertEqual((self.receipt()["refused"], [path for path, _ in self.city.formal()]), ([bad] if bad else [], sent))

    def test_roads_the_bridge_refuses_as_a_whole_are_retried_one_by_one(self):
        """成片预演过了、正式施工才被桥拒绝（回执照桥的 RefusedNetwork）：一段没建，只把点到的那段改逐段，锁的也只有它。"""
        for error, note in (("network_blocked", "the game's validation refused the batch; nothing was built"),
                            ("network_incomplete", "the game reported no error but would not build or join these segments as requested; nothing was built")):
            with self.subTest(error):
                self.setUp()
                self.audit()
                plan = self.small_plan()
                plan["nodes"] += [{"id": "N4", "x": 0, "z": 300}, {"id": "N5", "x": 0, "z": 480}]
                plan["links"] += [{"id": i, "phase": 1, "net": "road", "prefab": "Small Road", "from": a, "to": b}
                                  for i, a, b in (("L3", "N2", "N4"), ("L4", "N4", "N5"))]
                self.start(plan)
                self.city.session = {"sessionGuid": "roads", "loadGeneration": 1}
                self.register_slot()
                roads = [op for op, step in self.steps().items() if step["expect"]["kind"] == "net"]
                bad, post = next(op for op in roads if self.steps()[op]["params"]["x2"] == 480), self.city.post

                def bridge_post(path, query):
                    if path == "/build/network" and bad in {segment["id"] for segment in query["segments"]}:
                        self.city.posts.append((path, query))
                        return 409, {"error": error, "applied": False, "batchErrors": [], "note": note, "segments": [
                            {"id": bad, "generated": False, "errors": [{"type": "SteepSlope"}], "problems": ["not_generated"], "willDemolish": [], "willDemolishCount": 0}]}
                    if path == "/build/road/connect" and float(query["x2"]) == 480:
                        self.city.posts.append((path, query))
                        return 409, {"error": "road construction blocked by game validation (SteepSlope); nothing was changed"}
                    return post(path, query)
                with patch.object(self.city, "post", side_effect=bridge_post):
                    output = self.run_named(*roads)
                self.assertEqual({op: step["state"] for op, step in self.steps().items() if op in roads},
                                 {op: "failed" if op == bad else "ok" for op in roads}, output)
                self.assertEqual((self.receipt()["refused"], len(self.city.nets)), ([bad], len(roads) - 1))

    def test_running_the_same_command_again_never_steps_over_a_refused_road(self):
        road = self.refused_road()
        self.assertIn("BATCH_PARTIAL", self.run_named(road, "F", "--stop-on-refusal"))
        self.assertIn(f"{road} 上次没做成", self.run_named(road, "F", "--stop-on-refusal"))
        self.assertEqual((self.steps()["F"]["state"], len(self.city.formal())), ("pending", 1))

    def test_a_refusal_that_left_another_road_there_still_stops_the_batch(self):
        road = self.refused_road(lambda params: self.city.build("/build/road/connect", {**params, "prefab": "Medium Road"}))
        self.assertIn("BATCH_STOPPED", self.run_named(road, "F"))
        self.run_named(road, "F")
        self.assertEqual(self.steps()["F"]["state"], "pending")

    def same_scene_with_frontage(self):
        self.city.session = {"sessionGuid": "zone-sample", "loadGeneration": 2, "loadedFrameIndex": self.city.frame}
        snapshot = self.city.snapshot(self.revision)
        snapshot["state"]["session"] = self.city.session
        pe.compile_order(self.plan_path, None, 1, snapshot)
        self.assertTrue(self.order()["construction_snapshot"]["frontage"]["Z1"])
        self.register_slot()

    def register_slot(self):
        saved_at = now(days=1)
        self.city.saves = [{"name": SLOT, "cityName": "新港", "local": True, "lastModified": saved_at}]
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir()
        ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: {
            **self.identity(), "saved_at": saved_at, "session_guid": self.city.session["sessionGuid"]}},
            "pending": None, "history": []}), encoding="utf-8")

    def test_local_fault_stops_affected_zone_and_later_independent_zone_runs(self):
        self.named_zones("EU Commercial Low")
        self.same_scene_with_frontage()
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"position": {"x": 24, "z": 24}}], "vehiclesInLoop": 2}]
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive:
            code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1"])
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertIn("BATCH_PARTIAL", output, [(row["code"], row["reason"]) for row in receipt["steps"]])
        self.assertEqual((code, saves, calls, archive.call_count), (1, 1, 2, 1), output)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/zone", "/build/zone"])
        self.assertEqual([float(query["x1"]) for _, query in self.city.posts], [160, 160])
        self.assertEqual((self.steps()["Z0"]["state"], self.steps()["Z1"]["state"]), ("pending", "ok"))
        fault = receipt["steps"][0]
        self.assertEqual((fault["code"], fault["reason"]["op"], fault["reason"]["related"][0]["kind"]),
                         ("STOP_LINE", "Z0", "deadlocks"))

    def test_deadlock_not_tied_to_the_plots_does_not_stop_the_batch(self):
        """读不到位置，或认不出地块临哪条路，都不算与地块相关。"""
        self.named_zones("EU Commercial Low")
        self.same_scene_with_frontage()
        self.edit_order(lambda order: order["construction_snapshot"].update(frontage={}))
        for items in ([], [{"locations": [{"position": {"x": 5807, "z": 1545}}], "vehiclesInLoop": 2}]):
            with self.subTest(items=items):
                self.city.deadlocks, self.city.deadlock_items = 1, items
                with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}):
                    output = self.invoke(args=["1", "Z0", "Z1"])[3]
                self.assertEqual([self.steps()[op]["state"] for op in ("Z0", "Z1")], ["ok", "ok"], output)
                self.edit_order(lambda order: [step.update(state="pending", attempts=0, result={}) for step in order["steps"]
                                               if step["op_id"] in ("Z0", "Z1")])

    def test_related_fault_with_unverified_preview_cleanup_stops_the_batch(self):
        self.named_zones("EU Commercial Low")
        self.same_scene_with_frontage()
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"position": {"x": 24, "z": 24}}], "vehiclesInLoop": 2}]

        def record_preview(order):
            step = next(step for step in order["steps"] if step["op_id"] == "Z0")
            step["result"]["preview"] = self.refusal(residue=1)

        self.edit_order(record_preview)
        with patch.object(self.runner.rollback_slots.Rollback, "archive") as archive:
            code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1"])
        self.assertIn("BATCH_STOPPED", output)
        self.assertEqual((code, saves, calls, self.city.posts, archive.call_count), (1, 1, 1, [], 0), output)
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["stop_code"], "STOP_LINE")
        self.assertTrue(receipt["steps"][0]["reason"]["related"])

    def test_preview_residue_stops_batch_before_next_named_step(self):
        selected = self.batch_plan(2)
        self.city.preview = self.refusal(residue=1)
        with patch.object(self.runner.rollback_slots.Rollback, "archive") as archive:
            code, saves, calls, output = self.invoke(args=["1", *selected])
        self.assertIn("BATCH_STOPPED", output)
        self.assertEqual((code, saves, calls, self.city.formal(), archive.call_count), (1, 1, 1, [], 0), output)

    def shoreline_batch(self, failure):
        self.start(self.small_plan(facilities=[
            {"id": "SHORE", "phase": 1, "service": "sewage", "prefab": "SewageOutlet01", "place": "shoreline",
             "x": 124, "z": -500},
            {"id": "INLAND", "phase": 1, "service": "education", "prefab": "ElementarySchool01", "place": "free",
             "x": 280, "z": 60, "rotation": 0},
        ]))
        post = self.city.post

        def bridge_post(path, query):
            if path == "/build/preview/place/shoreline":
                self.city.posts.append((path, query))
                return failure
            return post(path, query)

        with (patch.object(self.city, "post", side_effect=bridge_post),
              patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive):
            code, saves, calls, output = self.invoke(args=["1", "SHORE", "INLAND"])
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["steps"][0]["code"], "PREVIEW_FAILED", receipt)
        return (code, saves, calls, archive.call_count), receipt["code"], output

    def test_unstarted_shoreline_preview_rejection_preserves_the_independent_step(self):
        counts, outcome, output = self.shoreline_batch((409, {"error": SHORELINE_NOT_FOUND}))
        self.assertEqual((counts, outcome), ((1, 1, 2, 1), "BATCH_PARTIAL"), output)
        self.assertEqual([path for path, _ in self.city.posts],
                         ["/build/preview/place/shoreline", "/build/preview/place", "/build/place"])
        self.assertEqual((self.steps()["SHORE"]["state"], self.steps()["INLAND"]["state"]), ("pending", "ok"))

    def test_shoreline_error_text_does_not_override_pending_cleanup(self):
        response = {"error": SHORELINE_NOT_FOUND, "applied": False, "cleanupPending": True,
                    "unchanged": {"status": "NOT_VERIFIED"}}
        counts, outcome, output = self.shoreline_batch((409, response))
        self.assertEqual((counts, outcome), ((1, 1, 1, 0), "BATCH_STOPPED"), output)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place/shoreline"])
        self.assertEqual((self.steps()["SHORE"]["state"], self.steps()["INLAND"]["state"]), ("pending", "pending"))

    def test_404_with_proven_native_cleanup_preserves_the_independent_step(self):
        counts, outcome, output = self.shoreline_batch((404, self.refusal()))
        self.assertEqual((counts, outcome), ((1, 1, 2, 1), "BATCH_PARTIAL"), output)
        self.assertEqual([route for route, _ in self.city.formal()], ["/build/place"])

    def test_bare_409_does_not_allow_the_independent_step(self):
        counts, outcome, output = self.shoreline_batch((409, {}))
        self.assertEqual((counts, outcome), ((1, 1, 1, 0), "BATCH_STOPPED"), output)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place/shoreline"])

    def test_batch_stops_on_unknown_and_does_not_retry_or_start_the_next_step(self):
        first, second, third = selected = self.batch_plan(3)
        self.city.next = [lambda build: build(), timeout(False)]
        before = self.steps()
        with patch.object(self.runner.rollback_slots.Rollback, "archive") as archive:
            code, saves, calls, output = self.invoke(args=["1", *selected])
            self.assertNotEqual(code, 0, output)
            self.assertEqual((saves, calls, len(self.city.formal()), archive.call_count), (1, 1, 2, 0), output)
            code, saves, calls, output = self.invoke(args=["1", *selected])
            self.assertNotEqual(code, 0, output)
            self.assertEqual((saves, calls, len(self.city.formal()), archive.call_count), (0, 0, 2, 0), output)
        self.assertEqual(self.steps()[first]["state"], "ok")
        self.assertNotEqual(self.steps()[second]["state"], "ok")
        self.assertEqual(self.steps()[third], before[third])
        self.assertFalse(self.lock_path.exists())

    def assert_restart_refuses_prior_send(self):
        before = self.order_path.read_bytes()
        before_posts = list(self.city.posts)
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, self.city.posts), (0, 0, before_posts), output)
        self.assertEqual(self.order_path.read_bytes(), before)
        self.assertFalse(self.lock_path.exists())
