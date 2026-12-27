"""Offline acceptance of the original approval, scope and atomic registration."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_plan
import register_zoning_pilot as registration
import zoning_pilot as zp


class RegisterPilotTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        plans = Path(directory.name) / "logs" / "plans"
        plans.mkdir(parents=True)
        self.lock = plans.parent / "work-order.lock"
        self.plan, self.approval, self.zones, self.delegation = (
            plans / name for name in ("trial.json", "trial.approval.json", "zones.json", "trial-delegation.md"))
        plan = {"schema_version": 1, "proposal_id": "trial", "save_id": "city", "synthetic": False,
                "phases": [{"no": 1, "id": "one"}, {"no": 2, "id": "two"}],
                "zones": [{"id": "Z1", "phase": 1, "zone": "EU Residential Low", "density": "low", "rect": [0, 0, 16, 16]},
                          {"id": "Z2", "phase": 2, "zone": "EU Residential Low", "density": "low", "rect": [16, 0, 24, 24]}]}
        self.plan.write_text(json.dumps(plan), encoding="utf-8")
        self.doc = city_plan.approve(plan, [1, 2], "市长", "总规原批准")
        self.doc["zoning_release"] = {"stopped_per_1000": 4, "driving_per_1000": 30, "basis": "历史量控"}
        self.doc["previous_data"] = {"float": 1.5, "enabled": False, "legacy_unicode": "既往"}
        self.original = ("\ufeff" + json.dumps(self.doc, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8")
        self.approval.write_bytes(self.original)
        self.write_zones(["Z1"], ["Z2"])
        self.args = argparse.Namespace(plan=self.plan, approval=self.approval, zones=self.zones, delegation=self.delegation,
                                       batch="b1", step="Z1", plan_sha256=city_plan.plan_sha256(plan),
                                       list_sha256=zp.sha(self.zones).upper(), approved_by="市长", line=2,
                                       quote="首框局部试放，放行才发一次。", confirm=False)
        self.write_delegation()

    def write_zones(self, first: list[str], second: list[str]) -> None:
        self.zones.write_text(json.dumps({"batches": [{"no": "b1", "zones": first}, {"no": "b2", "zones": second}]}),
                              encoding="utf-8")

    def write_delegation(self) -> None:
        mark = chr(96)
        self.delegation.write_text(
            "# 委托\n"
            + f"- 市长 2026-12-27 在实机验收会话直接要求「{self.args.quote}」"
            + f"存档 {mark}city{mark}，第 1 期 {mark}b1 / Z1{mark}。"
            + f"方案指纹 {self.args.plan_sha256}，清单 SHA-256 {self.args.list_sha256}。\n",
            encoding="utf-8")

    def assert_rejected(self, code: str, **changed: object) -> None:
        path_before = self.approval.read_bytes()
        args = argparse.Namespace(**{**vars(self.args), "confirm": True, **changed})
        with self.assertRaises((zp.Rejected, registration.plan_executor.Halt)) as caught:
            registration.register(args)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.approval.read_bytes(), path_before)

    def test_preflight_and_idempotent_atomic_write_preserve_every_original_byte(self) -> None:
        inputs = {p: p.read_bytes() for p in (self.plan, self.zones, self.delegation)}
        preview = registration.register(self.args)
        self.assertEqual(preview["status"], "PRECHECK")
        self.assertEqual(self.approval.read_bytes(), self.original)
        self.args.confirm = True
        result = registration.register(self.args)
        actual = self.approval.read_bytes()
        self.assertEqual(result["status"], "REGISTERED")
        self.assertEqual(result["approval_sha256_after"], hashlib.sha256(actual).hexdigest())
        doc = json.loads(actual.decode("utf-8-sig"))
        grant = doc.pop(zp.APPROVAL_FIELD)
        self.assertEqual(doc, self.doc)
        self.assertEqual(grant, preview[zp.APPROVAL_FIELD])
        at = self.original[:self.original.rfind(b"}")].rstrip()
        self.assertTrue(actual.startswith(at + b','))
        self.assertTrue(actual.endswith(self.original[len(at):]))
        self.assertEqual({p: p.read_bytes() for p in inputs}, inputs)
        self.assertEqual(registration.register(self.args)["status"], "ALREADY_REGISTERED")
        self.assertEqual(actual, self.approval.read_bytes())
        self.assertFalse(self.lock.exists())

    def test_reject_wrong_scope_and_original_hashes(self) -> None:
        self.assert_rejected("PILOT_AUTHORITY", plan_sha256="a" * 64)
        self.assert_rejected("PILOT_AUTHORITY", list_sha256="a" * 64)
        self.assert_rejected("PILOT_AUTHORITY", step="Z2")
        self.assert_rejected("PILOT_AUTHORITY", batch="b2")
        self.write_zones(["Z1", "Z2"], [])
        self.assert_rejected("PILOT_AUTHORITY", list_sha256=zp.sha(self.zones))

    def test_reject_wrong_attribution_or_missing_scope(self) -> None:
        self.assert_rejected("PILOT_DELEGATION", line=1)
        self.assert_rejected("PILOT_DELEGATION", approved_by="他人")
        self.assert_rejected("PILOT_DELEGATION", quote="另一句")
        text = self.delegation.read_text(encoding="utf-8")
        for before, after in (("直接要求", "有人转述"), ("b1 / Z1", "b1 / Z10"), ("第 1 期", "第 11 期"),
                              ("city", "foreign"), (self.args.list_sha256, "a" * 64)):
            with self.subTest(before=before):
                self.delegation.write_text(text.replace(before, after), encoding="utf-8")
                self.assert_rejected("PILOT_DELEGATION")

    def test_stopped_threshold_is_not_required_to_register_the_named_grant(self) -> None:
        for historical in ({}, {"stopped_per_1000": 5}):
            with self.subTest(historical=historical):
                rules = {"driving_per_1000": 30, "basis": "历史量控", **historical}
                approval = {**self.doc, "zoning_release": rules}
                self.approval.write_text(json.dumps(approval), encoding="utf-8")
                self.args.confirm = True
                result = registration.register(self.args)
                self.assertEqual(result["status"], "REGISTERED")
                saved = json.loads(self.approval.read_bytes())
                self.assertEqual(saved.pop(zp.APPROVAL_FIELD)["exception"], "stopped_per_1000:4")
                self.assertEqual(saved, approval)

    def test_reject_approval_identity_phase_invalid_rules_and_conflicting_grant(self) -> None:
        for wrong in ({"plan_sha256": "a" * 64}, {"synthetic": True}, {"save_id": "foreign"}, {"phases": [2]},
                      {"proposal_id": "foreign"}):
            with self.subTest(wrong=wrong):
                self.approval.write_text(json.dumps({**self.doc, **wrong}), encoding="utf-8")
                self.assert_rejected("PILOT_AUTHORITY")
        invalid = {**self.doc, "zoning_release": {"driving_per_1000": False, "basis": "历史"}}
        self.approval.write_text(json.dumps(invalid), encoding="utf-8")
        self.assert_rejected("ZONING_RELEASE_INVALID")
        self.approval.write_text(json.dumps({**self.doc, zp.APPROVAL_FIELD: None}), encoding="utf-8")
        self.assert_rejected("PILOT_GRANT_CONFLICT")

    def test_reject_existing_lock_and_late_lock_without_touching_approval(self) -> None:
        self.lock.write_text("occupied", encoding="utf-8")
        self.assert_rejected("PILOT_LOCK")
        self.assert_rejected("PILOT_LOCK", confirm=False)
        self.assertEqual(self.lock.read_text(encoding="utf-8"), "occupied")
        self.lock.unlink()
        original_check = registration._unchanged

        def lock_during_write(sources: dict, lock: Path) -> None:
            lock.write_text("late", encoding="utf-8")
            original_check(sources, lock)

        with patch.object(registration, "_unchanged", side_effect=lock_during_write):
            self.assert_rejected("PILOT_LOCK")
        self.assertEqual(list(self.approval.parent.glob("*.pilot-register.tmp")), [])
        self.assertEqual(self.lock.read_text(encoding="utf-8"), "late")

    def test_refuses_concurrent_changes_without_overwriting(self) -> None:
        original_check = registration._unchanged
        new_approval = self.original + b"\r\n"

        def change_during_write(sources: dict, lock: Path) -> None:
            self.approval.write_bytes(new_approval)
            original_check(sources, lock)

        self.args.confirm = True
        with patch.object(registration, "_unchanged", side_effect=change_during_write):
            with self.assertRaises(zp.Rejected) as caught:
                registration.register(self.args)
        self.assertEqual(caught.exception.code, "PILOT_SOURCE_CHANGED")
        self.assertEqual(self.approval.read_bytes(), new_approval)
        self.assertEqual(list(self.approval.parent.glob("*.pilot-register.tmp")), [])

    def acquire(self) -> dict:
        return registration.work_order_lock.acquire(
            save_id="city", run_id="run", wo_id="fixture", synthetic=False, revision=1, lock_path=self.lock)

    def assert_gate_clear(self) -> None:
        with registration.work_order_lock.acquisition_guard(self.lock):
            self.assertTrue(registration.work_order_lock.ledger_path(self.lock).with_name("work-order-acquisition").is_file())

    def test_registration_prevents_builder_acquisition_through_publish(self) -> None:
        self.args.confirm = True
        replace = registration.os.replace

        def compete_at_replace(src: Path, dst: Path) -> None:
            self.assertFalse(self.lock.exists())
            with self.assertRaises(registration.work_order_lock.LockBusyError):
                self.acquire()
            replace(src, dst)

        with patch.object(registration.os, "replace", side_effect=compete_at_replace):
            result = registration.register(self.args)
        self.assertEqual(result["status"], "REGISTERED")
        self.assert_gate_clear()
        held = self.acquire()
        registration.work_order_lock.release(held["token"], lock_path=self.lock)

    def test_builder_acquisition_prevents_registration_before_game_lock_exists(self) -> None:
        original_open = registration.os.open

        def compete_at_open(path: str, *args: object, **kwargs: object) -> int:
            if Path(path) == self.lock:
                self.assertFalse(self.lock.exists())
                self.assert_rejected("PILOT_LOCK")
            return original_open(path, *args, **kwargs)

        with patch.object(registration.os, "open", side_effect=compete_at_open):
            held = self.acquire()
        self.assert_rejected("PILOT_LOCK")
        self.assert_gate_clear()
        registration.work_order_lock.release(held["token"], lock_path=self.lock)
        self.args.confirm = True
        self.assertEqual(registration.register(self.args)["status"], "REGISTERED")

    def test_abrupt_process_exit_releases_metadata_guard(self) -> None:
        source = (
            "import os, sys\n"
            "import work_order_lock\n"
            "with work_order_lock.acquisition_guard(sys.argv[1]):\n"
            "    os._exit(17)\n"
        )
        result = subprocess.run([sys.executable, "-c", source, str(self.lock)],
                                cwd=Path(registration.__file__).parent, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 17, result.stderr.decode(errors="replace"))
        self.assert_gate_clear()
        held = self.acquire()
        registration.work_order_lock.release(held["token"], lock_path=self.lock)
        self.args.confirm = True
        self.assertEqual(registration.register(self.args)["status"], "REGISTERED")

    def test_approval_unchanged_when_publish_fails(self) -> None:
        self.args.confirm = True
        with patch.object(registration.os, "replace", side_effect=OSError("denied")), self.assertRaises(OSError):
            registration.register(self.args)
        self.assertEqual(self.approval.read_bytes(), self.original)
        self.assertEqual(list(self.approval.parent.glob("*.pilot-register.tmp")), [])
        self.assert_gate_clear()

    def test_cli_defaults_to_readonly(self) -> None:
        args = ["--plan", str(self.plan), "--approval", str(self.approval), "--zones", str(self.zones),
                "--delegation", str(self.delegation), "--line", "2", "--approved-by", self.args.approved_by,
                "--quote", self.args.quote, "--plan-sha256", self.args.plan_sha256, "--list-sha256", self.args.list_sha256,
                "--batch", "b1", "--step", "Z1"]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(registration.main(args), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "PRECHECK")
        self.assertEqual(self.approval.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
