"""读档步骤报告的离线回归，存档、时序和现场核对全部使用合成输入。"""
from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import test_rollback_slots as slots_tests

import rollback_slots as slots
import rollback_steps as steps


SAVE_ID = slots_tests.SAVE_ID
S1 = slots_tests.S1
SAVED = "2000-01-01T09:00:10.2345678+09:00"


def zone(op: str, *, revision: int = 8, at: str | None = "2000-01-01T00:00:11Z", frame: int = 1000) -> dict:
    if at is None:
        return {"op_id": op, "route": "/build/zone", "expect": {"kind": "zone"}, "state": "pending", "attempts": 0, "result": {}}
    return {"op_id": op, "route": "/build/zone", "expect": {"kind": "zone"}, "state": "ok", "attempts": 1,
            "result": {"sent_revision": revision, "sent_at": at, "sent_frame": frame, "response": {"status": 200}}}


def cutoff(revision: int, at: str, frame: int = 1000) -> dict:
    return {"revision": revision, "saved_at": at, "frame": frame}


class TimingTests(unittest.TestCase):
    def test_seventh_digit_offsets_and_seconds_are_preserved(self):
        self.assertEqual(steps._time_order("2000-01-01T00:00:10.2345679Z", SAVED), 1)
        self.assertEqual(steps._time_order("2000-01-01T01:00:10.2345677+01:00", SAVED), -1)
        self.assertEqual(steps._time_order("2000-01-01T00:00:10Z", SAVED), 0)
        self.assertIsNone(steps._time_order("2000-01-01T00:00:11", SAVED))

    def test_same_frame_with_overlap_no_zone_and_conflicting_frames(self):
        base, source = cutoff(7, SAVED), cutoff(8, "2000-01-01T00:00:20Z", 2000)
        for at, frame in (("2000-01-01T00:00:10Z", 1000), ("2000-01-01T00:00:11", 1000),
                          ("2000-01-01T00:00:11Z", 999)):
            with self.subTest(at=at, frame=frame):
                self.assertEqual(steps._assess(zone("A", at=at, frame=frame), source, base, [], [], 8)[0], "REVIEW_REQUIRED")

    def test_repeated_restore_counts_only_a_loss_from_the_source_timeline(self):
        recorded = zone("A")
        base = cutoff(7, SAVED)
        hold = cutoff(8, "2000-01-01T00:00:19Z", 2000)
        loaded_base = {"new_revision": 9, "checkpoint": base}
        source_after_first_restore = cutoff(9, "2000-01-01T00:00:30Z", 2500)
        self.assertEqual(steps._assess(recorded, source_after_first_restore, base, [loaded_base], [], 8)[0], "ALREADY_OUTSIDE_SOURCE")
        self.assertEqual(steps._assess(recorded, source_after_first_restore, hold, [loaded_base], [], 8)[0], "IN_CHECKPOINT_HISTORY")
        loaded_hold = {"new_revision": 10, "checkpoint": hold}
        source_after_undo = cutoff(10, "2000-01-01T00:00:40Z", 2750)
        self.assertEqual(steps._assess(recorded, source_after_undo, base, [loaded_base, loaded_hold], [], 8)[0], "ROLLED_BACK_BY_TIME")
        self.assertEqual(steps._assess(recorded, source_after_first_restore, base, [{"new_revision": 9}], [], 8)[0], "REVIEW_REQUIRED")

    def test_same_city_binding_or_unconfirmed_load_breaks_inference(self):
        recorded = zone("A")
        boundary = {"at": "2000-01-01T00:00:12Z"}
        base, source = cutoff(7, SAVED), cutoff(8, "2000-01-01T00:00:20Z", 2000)
        status, evidence = steps._assess(recorded, source, base, [], [boundary], 8)
        self.assertEqual(status, "REVIEW_REQUIRED")
        self.assertIn("改绑", evidence["before_restore_reason"])


class RestoreReportTests(slots_tests.RollbackCase):
    def baseline(self) -> None:
        self.built()
        book = self.ledger()
        self.game.files[S1]["lastModified"] = book["slots"][S1]["saved_at"] = SAVED
        slots._write(self.logs / "rollback" / "ledger.json", json.dumps(book).encode("utf-8"))

    def order(self, wo: str, phase: int, entries: list[dict], *, save_id: str = SAVE_ID, synthetic: bool = False,
              orphaned=(), compiled_at: str | None = None, revision: int = 8) -> Path:
        path = self.logs / "work-orders" / f"{wo}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"wo_id": wo, "phase": phase, "save_id": save_id, "synthetic": synthetic,
                                    "run_id": "run", "revision": revision, "snapshot_sha256": "test-snapshot", "compiled_at": compiled_at,
                                    "steps": entries, "orphaned": list(orphaned)}), encoding="utf-8")
        return path

    def read_report(self, **options) -> dict:
        result = self.office("steps", **options, full=True)
        self.assertEqual(result["code"], "RESTORE_STEPS", result)
        return result

    def test_normal_restore_counts_17_later_frames_and_49_same_frame(self):
        self.baseline()
        same_frame = [zone(f"S{i}") for i in range(49)]
        later = [zone(f"L{i}", frame=1001) for i in range(17)]
        old = {**zone("无回执"), "state": "pending", "attempts": 0, "result": {}, "was_sent": True, "was_built": True}
        order = self.order("p111", 111, [*same_frame, *later, zone("未发送", at=None), old])
        original = order.read_bytes()
        self.order("p110", 110, [zone("S0", at="2000-01-01T00:00:09Z", frame=999)])
        self.order("p1-other", 1, [zone("S0")], save_id="other-city")
        self.order("p1-demo", 1, [zone("S0")], synthetic=True)

        done = self.job("restore", S1, revision=8, execute=True)
        self.assertEqual(done["code"], "RESTORED")
        self.assertEqual(done["steps"]["counts"], {"ROLLED_BACK_BY_TIME": 66, "NOT_SENT": 1, "REVIEW_REQUIRED": 1, "IN_CHECKPOINT_HISTORY": 1})
        self.assertIsNone(done["steps"]["confirmed_missing"])
        self.assertEqual(order.read_bytes(), original)
        report = json.loads(Path(done["steps"]["file"]).read_text(encoding="utf-8"))
        self.assertEqual([item["wo_id"] for item in report["work_orders"]], ["p110", "p111"])
        self.assertEqual(report["restore"]["checkpoint"]["saved_at"], SAVED)

        # 重编覆盖了活工单以后，仍按读档当时的原回执核对。
        self.order("p111", 111, [zone("其他", at=None)])
        self.assertEqual(self.read_report(save_id=SAVE_ID, revision=9)["report"], report)

    def test_wait_reports_only_once_readback_is_confirmed(self):
        self.baseline()
        self.order("p111", 111, [zone("A")])
        self.game.load_ticks = None
        self.refused("RESTORE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
        self.assertEqual(self.office("steps")["code"], "RESTORE_NOT_IDENTIFIED")
        self.assertFalse((self.logs / "rollback" / "step-reports").exists())
        self.game.load_ticks = 1
        done = self.job("wait", revision=8)
        self.assertEqual((done["code"], done["steps"]["counts"], len(self.loads())), ("RESTORED", {"ROLLED_BACK_BY_TIME": 1}, 1))

    def test_wait_can_complete_a_pending_restore_created_before_source_evidence(self):
        self.baseline()
        self.order("p111", 111, [zone("A")])
        self.game.load_ticks = None
        self.refused("RESTORE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
        book = self.ledger()
        del book["pending"]["source_loaded"]
        slots._write(self.logs / "rollback" / "ledger.json", json.dumps(book).encode("utf-8"))
        self.game.load_ticks = 1
        done = self.job("wait", revision=8)
        self.assertEqual((done["code"], done["steps"]["source_status"], len(self.loads())), ("RESTORED", "FRAME_ONLY", 1))

    def test_damaged_source_evidence_does_not_become_a_trusted_load_identity(self):
        self.baseline()
        self.order("p111", 111, [zone("A")])
        self.game.load_ticks = None
        self.refused("RESTORE_PENDING", 3, self.job("restore", S1, revision=8, execute=True))
        book = self.ledger()
        book["pending"]["source_loaded"] = {"load_generation": True}
        slots._write(self.logs / "rollback" / "ledger.json", json.dumps(book).encode("utf-8"))
        self.game.load_ticks = 1
        done = self.job("wait", revision=8)
        self.assertEqual(done["steps"]["source_status"], "LOAD_IDENTITY_UNAVAILABLE")
        self.assertEqual(done["steps"]["counts"], {"AFTER_CHECKPOINT_SOURCE_UNOBSERVED": 1})

    def test_restore_from_main_menu_marks_send_candidate_without_a_source_reading(self):
        self.baseline()
        self.order("p111", 111, [zone("A")])
        self.game.loaded = False
        done = self.job("restore", S1, revision=8, execute=True)
        self.assertEqual(done["steps"]["counts"], {"AFTER_CHECKPOINT_SOURCE_UNOBSERVED": 1})
        evidence = self.read_report()["report"]["work_orders"][0]["steps"][0]["timing_evidence"]
        self.assertFalse(evidence["source_frame_observed"])

    def test_unregistered_manual_load_with_same_city_and_frame_degrades_source_claim(self):
        self.baseline()
        self.order("previous", 110, [zone("B")])
        self.assertEqual(self.job("restore", S1, revision=8, execute=True)["new_revision"], 9)
        self.order("p111", 111, [zone("A", at=datetime.now().astimezone().isoformat(), revision=9)], revision=9)
        self.game.generation += 1
        self.game.instigator = "another-save-of-the-same-city"
        done = self.job("restore", S1, revision=9, execute=True)
        self.assertEqual(done["steps"]["counts"], {"AFTER_CHECKPOINT_SOURCE_UNOBSERVED": 2})
        self.assertEqual(done["steps"]["source_status"], "LOAD_NOT_IN_LEDGER")
        previous = self.read_report()["report"]["work_orders"][0]["steps"][0]
        self.assertFalse(previous["timing_evidence"]["in_recorded_source_history"])

    def test_restore_grid_receipt_after_rebind_requires_the_new_work_order(self):
        self.built()
        self.game.city = "guid-B"
        self.assertEqual(self.job("rebind", revision=8, **slots_tests.MAYOR)["code"], "REBOUND")
        saved = self.job("save", revision=8, **slots_tests.MAYOR)["slot"]
        book = self.ledger()
        next(item for item in book["history"] if item["action"] == "rebind")["at"] = "2000-01-01T00:00:09Z"
        self.game.files[saved]["lastModified"] = book["slots"][saved]["saved_at"] = SAVED
        slots._write(self.logs / "rollback" / "ledger.json", json.dumps(book).encode("utf-8"))
        self.order("old", 110, [zone("A", at="2000-01-01T00:00:08Z", frame=9000)], compiled_at="2000-01-01T00:00:05Z")
        self.order("new", 111, [zone("B", frame=9000), zone("carried", at="2000-01-01T00:00:08Z", frame=9000)],
                   compiled_at="2000-01-01T00:00:10Z")
        self.game.world["frame"] = 9010
        self.assertEqual(self.job("restore", saved, revision=8, execute=True)["code"], "RESTORED")
        report = self.read_report()["report"]
        old, new = report["work_orders"]
        self.assertEqual(old["steps"][0]["status"], "REVIEW_REQUIRED")
        point = {**report["restore"]["loaded"], "paused": True, "frame": 9001}

        def receipt(order, missing):
            return {"wo_id": order["wo_id"], "built": [], "missing": missing, "deviated": [], "unverifiable": [],
                    "recorded_ok_but_missing": missing, "verification": {
                        "work_order": {key: order[key] for key in (*steps.ORDER_KEYS, "sha256")}, "checked_at": "2090-01-01T00:00:00Z",
                        "zoning_grid": {"status": "verified", "checked": len(missing), "total": len(missing),
                                        "before": point, "after": point, "final": point}}}

        with self.assertRaisesRegex(ValueError, "改绑后编制"):
            steps.apply_verification(report, receipt(old, ["A"]))
        steps.apply_verification(report, receipt(new, ["B", "carried"]))
        self.assertEqual([step["site_status"] for step in new["steps"]], ["MISSING_ON_SITE", "MISSING_WITHOUT_BOUND_COMPLETION_RECORD"])

    def test_report_failure_preserves_confirmed_restore_and_revision_floor(self):
        self.baseline()
        atomic_write = slots._write

        def no_report(path, data):
            if path.name == steps.REPORT_FILE:
                raise PermissionError("报告写入受阻")
            return atomic_write(path, data)

        with patch.object(slots, "_write", side_effect=no_report):
            done = self.job("restore", S1, revision=8, execute=True)
        self.assertEqual((done["code"], done["new_revision"], done["steps"]["file"]), ("RESTORED", 9, None))
        self.assertIsNone(self.ledger()["pending"])
        self.assertIn("报告写入受阻", self.office("steps")["reason"])

    def test_stable_grid_evidence_keeps_missing_separate_from_temporal_candidates(self):
        self.baseline()
        self.order("p111", 111, [zone("A"), zone("B", at=None), zone("C")], orphaned=[zone("D@r7")])
        self.job("restore", S1, revision=8, execute=True)
        original = self.read_report()["report"]
        order, event = original["work_orders"][0], original["restore"]
        point = {**event["loaded"], "paused": True, "frame": 1001}
        receipt = {"wo_id": "p111", "built": ["C"], "missing": ["A", "B"], "deviated": [], "unverifiable": [],
                   "recorded_ok_but_missing": ["A"], "orphaned": ["D@r7"], "verification": {
                       "work_order": {key: order[key] for key in (*steps.ORDER_KEYS, "sha256")}, "checked_at": "2090-01-01T00:00:00Z",
                       "zoning_grid": {"status": "verified", "checked": 4, "total": 4, "before": point, "after": point, "final": point}}}
        path = self.logs / "verify.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        result = self.read_report(verify=(str(path),))
        self.assertEqual(result["steps"]["confirmed_missing"], 1)
        self.assertEqual({row["op_id"]: row["site_status"] for row in result["report"]["work_orders"][0]["steps"]},
                         {"A": "MISSING_ON_SITE", "B": "MISSING_WITHOUT_COMPLETION_RECORD", "C": "PRESENT_ON_SITE", "D@r7": "NOT_CHECKED"})
        self.assertEqual(self.read_report()["report"], original)

        receipt["verification"]["zoning_grid"]["final"] = {**point, "load_generation": point["load_generation"] + 1}
        path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(self.office("steps", verify=(str(path),))["code"], "STEP_EVIDENCE_MISMATCH")

        saved_report = Path(result["steps"]["file"])
        saved_report.write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(self.office("steps")["code"], "STEP_REPORT_UNAVAILABLE")
