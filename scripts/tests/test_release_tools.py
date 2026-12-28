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

from test_plan_executor import ExecutorCase, SLOT, bridge_guard, now, pe, timeout, work_order_lock

SCRIPTS = Path(__file__).resolve().parents[1]
TARGET = "SELECTED"
SHORELINE_NOT_FOUND = "no shoreline within 29m: both water and land must be in range; pick a point on the water's edge"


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
        executor = pe.run
        output = io.StringIO()
        with (patch.object(self.runner.subprocess, "run", side_effect=save or self.rollback_response) as rollback,
              patch.object(pe, "run", side_effect=lambda *a, **kw: executor(*a, transport=self.city, **kw)) as execute,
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

    def test_group_of_exactly_five_archives_only_once(self):
        selected = self.batch_plan(5)
        with patch.object(self.runner.rollback_slots.Rollback, "archive", return_value={"ok": True, "code": "ARCHIVED"}) as archive:
            code, saves, calls, output = self.invoke(args=["1", *selected])
        self.assertEqual((code, saves, calls, archive.call_count), (0, 1, 5, 1), output)

    @staticmethod
    def refusal(*, residue=0):
        return {"verdict": "blocked", "preview": True, "applied": False,
                "unchanged": {"status": "RESIDUE" if residue else "PASS", "changed": [],
                              "residue": {"temp": residue, "errorMarkers": 0, "definitions": 0}}}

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
        self.assertEqual((code, saves, calls, archive.call_count), (1, 1, 3, 1), output)
        self.assertEqual([(op, self.steps()[op]["state"]) for op in selected], [(first, "ok"), (second, "pending"), (third, "ok")])
        self.assertEqual([float(query["x"]) for _, query in self.city.formal()], [100, 460])
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual((receipt["refused"], receipt["steps"][1]["code"]), ([second], "PREVIEW_WARNING"))

    def named_zones(self, zone, **audit):
        self.audit()
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": zone, "density": "low",
                                          "rect": [n * 160, 0, n * 160 + 80, 80]} for n in (0, 1)]))
        self.run_order()
        self.next_revision(**audit)
        self.city.posts.clear()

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

    def same_scene_with_frontage(self):
        self.city.session = {"sessionGuid": "zone-sample", "loadGeneration": 2, "loadedFrameIndex": self.city.frame}
        snapshot = self.city.snapshot(self.revision)
        snapshot["state"]["session"] = self.city.session
        pe.compile_order(self.plan_path, None, 1, snapshot)
        self.assertTrue(self.order()["construction_snapshot"]["frontage"]["Z1"])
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

    def test_unlocalized_deadlock_stops_the_batch(self):
        self.named_zones("EU Commercial Low")
        self.same_scene_with_frontage()
        self.city.deadlocks, self.city.deadlock_items = 1, []
        with patch.object(self.runner.rollback_slots.Rollback, "archive") as archive:
            code, saves, calls, output = self.invoke(args=["1", "Z0", "Z1"])
        self.assertIn("BATCH_STOPPED", output)
        self.assertEqual((code, saves, calls, self.city.posts, archive.call_count), (1, 1, 1, [], 0), output)
        receipt_path, = (self.dir / "release-tools" / "z3").glob("r1_*.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["stop_code"], "STOP_LINE")
        self.assertNotIn("related", receipt["steps"][0]["reason"])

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
            self.assertEqual((saves, calls, len(self.city.formal()), archive.call_count), (1, 2, 2, 0), output)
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
