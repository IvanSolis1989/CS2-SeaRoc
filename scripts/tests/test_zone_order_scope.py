"""Normal zone_release check/run with a scoped full audit and the idle fake bridge."""
from __future__ import annotations

import json
import math
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

import test_zone_pilot as fixture

import order_scope
import pilot_evidence


class ScopedPilotTests(unittest.TestCase):
    def setUp(self) -> None:
        case = self.case = fixture.ZonePilotTests("test_one_send_readback_and_ordinary_executor_fence")
        self.addCleanup(case.doCleanups)

        def build_housing(instance, *, frames):
            fixture.ZoneCase.build_city(instance, zones=[
                {"id": f"A{i:03d}", "phase": 1, "zone": "Residential Low", "density": "low",
                 "rect": [40 * i, 0, 40 * (i + 1), 40]} for i in range(frames)
            ])

        with patch.object(fixture.ZonePilotTests, "build_city", build_housing):
            case.setUp()
        case.red = [order_scope.BLIND]
        case.blind = ["company_rent_profit_complaints"]
        self.record_full()

        def trial_audit(job, snapshot, revision, table):
            original = case.trial_audit(job, snapshot, revision, table)
            return self.write_full(original)

        def validate(path, binding, snapshot, step, *, plan, after=False):
            return {**case.validate(path, binding, snapshot, step, plan=plan, after=after),
                    "frame": binding["frame"], "route_nodes": []}

        self.enterContext(patch.object(fixture.zr.ZoneRelease, "audit", trial_audit))
        self.enterContext(patch.object(pilot_evidence, "validate", side_effect=validate))

    def record_full(self) -> dict:
        self.case.record_audit()
        return self.write_full(json.loads(self.case.summary_path.read_text(encoding="utf-8")))

    def write_full(self, summary: dict) -> dict:
        summary.update(pipeline_ok=True, identity_ok=True, health_evaluated=True, city_health_ok=True,
                       manual_clearance_ok=True, needs_user_confirmation=False, tia_admission_denied=False,
                       geometry_manual_review_required=False, health_blockers=[], build_scope="NORMAL",
                       observability=[{"metric": "company_rent_profit_complaints",
                                       "status": order_scope.BLIND}])
        self.case.write(self.case.summary_path, summary)
        return summary

    def test_check_reports_live_gate_and_leaves_full_red(self):
        before = self.case.summary_path.read_bytes()
        report = self.case.pilot_job().check(self.case.raw)
        self.assertEqual(report["batches"][0]["can_send"], 0)
        self.assertIn("PILOT_SCOPED_LIVE_REQUIRED", [note["code"] for note in report["problems"]])
        self.assertEqual(self.case.summary_path.read_bytes(), before)
        self.assertEqual(self.case.city.posts, [])

    def test_check_rejects_stale_full_and_different_scope(self):
        summary = self.record_full()
        different = self.case.job(self.case.zones, batch="b2", pilot=str(self.case.proof_path),
                                  pilot_snapshot=str(self.case.raw), pilot_previous=str(self.case.prior_path)).check(self.case.raw)
        self.assertIn("PILOT_AUTHORITY", [note["code"] for note in different["problems"]])
        self.assertNotIn("PILOT_SCOPED_LIVE_REQUIRED", [note["code"] for note in different["problems"]])
        self.case.write(self.case.summary_path, {**summary, "run_id": "old-native-sample"})
        stale = self.case.pilot_job().check(self.case.raw)
        self.assertIn("AUDIT_MISMATCH", [note["code"] for note in stale["problems"]])
        self.assertEqual(stale["batches"][0]["can_send"], 0)
        self.assertEqual(self.case.city.posts, [])

    def test_check_rejects_replaced_snapshot_at_same_path_and_same_run(self):
        before = self.case.current
        self.case.city.frame += 1
        current = self.case.capture(before["run_id"])
        self.assertEqual(current["revision"], before["revision"])
        self.case.write(self.case.raw, current)
        report = self.case.pilot_job().check(self.case.raw)
        self.assertIn("AUDIT_MISMATCH", [note["code"] for note in report["problems"]])
        self.assertEqual(report["batches"][0]["can_send"], 0)
        self.assertEqual(self.case.city.posts, [])

    def test_check_rejects_audit_with_no_source_fingerprint(self):
        full = self.record_full()
        del full["source_snapshot_sha256"]
        self.case.write(self.case.summary_path, full)
        report = self.case.pilot_job().check(self.case.raw)
        self.assertIn("AUDIT_MISMATCH", [note["code"] for note in report["problems"]])
        self.assertEqual(report["batches"][0]["can_send"], 0)

    def test_full_audit_binds_the_exact_parsed_input(self):
        from healthy_fixture import load_base_sample

        root = self.case.dir
        snapshot = load_base_sample()
        identity = {"save_id": "scoped-audit-test", "run_id": "same-test-run", "synthetic": True, "revision": 1}
        snapshot.update(identity)
        input_path = root / "scoped-audit-input.json"
        self.case.write(input_path, snapshot)
        result = fixture.bc.run_audit.run(
            data=json.loads(input_path.read_text(encoding="utf-8")), input_label=str(input_path),
            state_profile=root / "profile.json", timeseries=root / "metrics.jsonl",
            out_dir=root / "audit", plans_dir=root / "plans", mode_arg="unlimited", **identity)
        self.assertIs(result["coverage_complete"], True)
        self.assertEqual(result["source_snapshot_sha256"], fixture.zp.sha(input_path))
        self.assertIs(result["build_allowed"], False)

    def test_new_consultation_hold_after_native_preview_blocks_dispatch(self):
        original_post = self.case.city.post
        record = self.case.plan_path.with_name("plan-a.consultation.json")

        def post(path, query):
            answer = original_post(path, query)
            if path == "/build/preview/zone":
                self.case.write(record, {"entries": [{"agent": "landuse-housing-agent", "phases": [1], "conditions": [
                    {"text": "Hold this release", "resolved": "later", "state": "等答复", "hold": ["A000"]}
                ]}]})
            return answer

        job = self.case.pilot_job()
        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual(result["sends"], 0, result)
        self.assertEqual([route for route, _ in self.case.city.posts].count("/build/preview/zone"), 1)
        self.assertNotIn("/build/zone", [route for route, _ in self.case.city.posts])
        self.assertEqual(job.order_state("A000")["result"]["blocked"]["code"], fixture.pe.MAYOR_HOLD)
        self.assertFalse(job.pilot_path().exists())
        self.assertFalse(self.case.lock_path.exists())

    def test_scoped_run_sends_once_and_preserves_city_audit(self):
        # Both samples exceed the historical stopped-vehicle advisory.
        self.case.previous["vehicles"]["stoppedVehicles"] = 130
        self.case.write(self.case.prior_path, self.case.previous)
        job = self.case.pilot_job()
        original_post = self.case.city.post
        guard = fixture.zr.bridge_guard
        target = "/build/zone?" + urlencode({"zone": "Residential Low", "x1": 0.0, "z1": 0.0, "x2": 40.0, "z2": 40.0})

        def post(path, query):
            if path == "/build/preview/zone":
                with self.assertRaises(guard.BridgeLockError) as blocked:
                    guard.authorize_request("POST", target, role="builder-ops", lock_token=job.bridge.token)
                self.assertEqual(blocked.exception.code, "BRIDGE_BUILD_SCOPE")
            elif path == "/build/zone":
                with self.assertRaises(guard.BridgeLockError) as replay:
                    guard.guarded_request("POST", target, role="builder-ops", lock_token=job.bridge.token,
                                          transport=self.case.city)
                self.assertEqual(replay.exception.code, "BRIDGE_PILOT_SCOPE")
            return original_post(path, query)

        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "PILOT_SENT_RETEST_REQUIRED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertTrue(job.pilot_path().with_suffix(".sent").is_file())
        attempt = fixture.zp.read_attempt(job.pilot_path())
        self.assertEqual(attempt["order_scope"]["step"], "A000")
        self.assertFalse(json.loads(self.case.summary_path.read_text(encoding="utf-8"))["build_allowed"])
        self.assertEqual(self.case.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertFalse(self.case.lock_path.exists())

    def test_archived_completion_under_scoped_full_uses_single_dispatch(self):
        archive = self.case.restore_historical_trial()
        digest = fixture.zp.sha(archive)
        self.record_full()
        job = self.case.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_SENT_RETEST_REQUIRED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(fixture.zp.sha(archive), digest)
        attempt = fixture.zp.read_attempt(job.pilot_path())
        self.assertEqual(attempt[fixture.zp.HISTORY_FIELD]["sha256"], digest)
        self.assertEqual(attempt["order_scope"]["step"], "A000")
        self.assertTrue(job.pilot_path().with_suffix(".sent").is_file())
        self.assertEqual(self.case.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertFalse(self.case.lock_path.exists())

    def test_scoped_historical_archive_change_after_local_recheck_denies_dispatch(self):
        archive = self.case.restore_historical_trial()
        self.record_full()
        self.case.live_check = lambda: archive.with_suffix(".sha256").write_text("0" * 64, encoding="ascii")
        job = self.case.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_HISTORY_INVALID", result)
        self.assertEqual(result["sends"], 0)
        self.assertIsNone(fixture.zp.read_attempt(job.pilot_path()))
        self.assertFalse(self.case.lock_path.exists())

    def test_scoped_retest_validates_fresh_evidence_while_full_red_and_keeps_one_send(self):
        job = self.case.pilot_job()
        self.assertEqual(job.run()["code"], "PILOT_SENT_RETEST_REQUIRED")
        posts = self.case.city.posts[:]
        path = fixture.zp.retest_path(job.pilot_path())
        stale = self.case.pilot_job(retest=True).check(self.case.raw)
        self.assertIn("PILOT_REVIEW_REQUIRED", [note["code"] for note in stale["problems"]])
        self.assertFalse(path.exists())

        self.case.city.frame += math.ceil(fixture.bc.AFTER_BATCH_H * fixture.bc.FPH)
        self.case.current = self.case.capture("independent-retest")
        zone = self.case.current["zoning"]
        # The shared fixture assumes the first painted type is commercial.
        # This test paints only the explicitly approved residential type.
        zone["byZone"] = {"Residential Low": {"cells": zone["zonedCells"], "occupied": 0, "empty": zone["zonedCells"]}}
        self.case.write(self.case.raw, self.case.current)
        full = self.record_full()
        self.case.write(self.case.summary_path, {**full, "build_blockers": ["PIPELINE_NOT_OK"]})
        refused = self.case.pilot_job(retest=True).check(self.case.raw)
        self.assertIn("AUDIT_BLOCKED", [note["code"] for note in refused["problems"]])
        self.assertFalse(path.exists())

        self.case.write(self.case.summary_path, full)
        checked = self.case.pilot_job(retest=True).check(self.case.raw)
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(checked["batches"][0]["can_send"], 0)
        self.assertTrue(path.is_file())
        self.assertEqual(checked["pilot"]["retest_order_scope"]["frame"], self.case.city.frame)
        self.assertFalse(json.loads(self.case.summary_path.read_text(encoding="utf-8"))["build_allowed"])
        self.assertEqual(self.case.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertEqual(self.case.city.posts, posts)
        self.assertFalse(self.case.lock_path.exists())

    def test_serialized_scope_cannot_open_a_dispatch(self):
        guard = fixture.zr.bridge_guard
        with self.assertRaises(guard.BridgeLockError) as refused:
            with guard._scoped_zoning_dispatch("fake-token", {}, {}, {}, self.case.plan_path, self.case.approval,
                                              self.case.zones, admission={"verified": True}):
                self.fail("serialized input created a dispatch")
        self.assertEqual(refused.exception.code, "BRIDGE_PILOT_SCOPE")
        self.assertEqual(self.case.city.posts, [])

    def test_guard_rejects_modified_scope_before_transport(self):
        guard = fixture.zr.bridge_guard
        send = guard.guarded_request

        def request(method, path, **kwargs):
            if method == "POST" and path.startswith("/build/zone?"):
                path += "&allowDemolish=true"
            return send(method, path, **kwargs)

        job = self.case.pilot_job()
        with patch.object(guard, "guarded_request", request):
            result = job.run()
        self.assertEqual(result["code"], "BRIDGE_PILOT_SCOPE", result)
        self.assertEqual(result["sends"], 0)
        self.assertFalse(job.pilot_path().with_suffix(".sent").exists())
        self.assertFalse(self.case.lock_path.exists())

    def test_changed_local_queue_blocks_after_preview_without_dispatch(self):
        def new_queue():
            raise pilot_evidence.PilotEvidenceError("PILOT_SPILLBACK", "new queue")

        self.case.live_check = new_queue
        job = self.case.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_SPILLBACK", result)
        self.assertEqual([path for path, _ in self.case.city.posts].count("/build/preview/zone"), 1)
        self.assertEqual(result["sends"], 0)
        self.assertFalse(job.pilot_path().exists())
        self.assertFalse(self.case.lock_path.exists())

    def test_new_outage_in_scoped_recheck_stops_before_dispatch(self):
        original_get = self.case.city.get
        outage = False

        def enable_outage():
            nonlocal outage
            outage = True

        def get(path, query):
            answer = original_get(path, query)
            if path == "/city/facts" and outage:
                answer["sections"]["water"]["data"]["buildingsWithSewageBackup"] = 1
            return answer

        self.case.live_check = enable_outage
        with patch.object(self.case.city, "get", get):
            result = self.case.pilot_job().run()
        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("1", result["reason"]["reasons"][0])
        self.assertEqual(result["sends"], 0)
        self.assertEqual(self.case.city.speed, 0)
        self.assertFalse(self.case.lock_path.exists())
