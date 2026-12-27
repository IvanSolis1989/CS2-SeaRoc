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

from test_plan_executor import ExecutorCase, SLOT, bridge_guard, pe, timeout, work_order_lock

SCRIPTS = Path(__file__).resolve().parents[1]
TARGET = "SELECTED"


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
                         ("pending", 0, old_revision))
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

    def assert_restart_refuses_prior_send(self):
        before = self.order_path.read_bytes()
        before_posts = list(self.city.posts)
        code, saves, calls, output = self.invoke()
        self.assertNotEqual(code, 0, output)
        self.assertEqual((saves, calls, self.city.posts), (0, 0, before_posts), output)
        self.assertEqual(self.order_path.read_bytes(), before)
        self.assertFalse(self.lock_path.exists())
