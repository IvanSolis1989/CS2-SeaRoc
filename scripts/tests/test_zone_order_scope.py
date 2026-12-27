"""Normal zone_release check/run with a scoped full audit and the idle fake bridge."""
from __future__ import annotations

import copy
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

    def ordinary_job_with_stable_definitions(self):
        self.case.red = []
        self.case.blind = []
        self.case.enable_definition_scope(stable=True)
        self.case.city.definition_count = 2088
        self.case.city.allow_campaign_control = True
        self.case.city.test_case = self.case
        original_capture = fixture.bc.capture_snapshot.capture

        def capture(**kwargs):
            snapshot, report = original_capture(**kwargs)
            snapshot["synthetic"] = False
            identity = snapshot.get("identity")
            if isinstance(identity, dict):
                identity["synthetic"] = False
            return snapshot, report

        self.enterContext(patch.object(fixture.bc.capture_snapshot, "capture", side_effect=capture))
        return self.case.job(self.case.zones, batch="b1")

    def test_ordinary_green_list_paints_with_2088_stable_definitions(self):
        job = self.ordinary_job_with_stable_definitions()
        result = job.run()
        self.assertEqual(result["code"], "LIST_DONE", result)
        self.assertEqual((result["sends"], result["retries"], self.case.city.definition_count), (1, 0, 2088))
        step = job.order_state("A000")
        baseline = step["result"]["placement_definition_baseline"]
        after = step["result"]["placement_definition_readback"]["tools_baseline"]
        self.assertEqual((baseline["count"], after["count"]), (2088, 2088))
        self.assertEqual(baseline["definitionsSha256"], after["definitionsSha256"])
        apply = [q for path, q in self.case.city.posts if path == "/build/zone"]
        self.assertEqual(len(apply), 1)
        self.assertEqual(apply[0][fixture.zr.bridge_guard.ZONE_DEFINITION_PARAM], baseline["sha256"])
        self.assertNotIn("overwrite", apply[0])
        self.assertFalse(job.pilot_path().exists())
        path = fixture.zp.isolated_zone_attempt_path(self.case.lock_path, job.orders_of[1], step)
        self.assertFalse(path.exists())
        self.assertTrue(fixture.zp.isolated_zone_resolved_path(path).is_file())

    def test_ordinary_zone_recovers_crash_after_ok_using_original_readback(self):
        job = self.ordinary_job_with_stable_definitions()
        guard = fixture.zr.bridge_guard
        with patch.object(guard, "complete_isolated_zone", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                job.run()

        order = json.loads(job.order_path(1).read_text(encoding="utf-8"))
        step = next(step for step in order["steps"] if step["op_id"] == "A000")
        path = fixture.zp.isolated_zone_attempt_path(self.case.lock_path, order, step)
        self.assertEqual(step["state"], "ok")
        self.assertTrue(path.is_file())
        identity = {key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        read = lambda route: self.case.city.get(route, {})
        with fixture.zr.work_order_lock.WorkOrderLock(**identity, lock_path=self.case.lock_path):
            damaged = copy.deepcopy(step)
            damaged["result"].pop("placement_definition_readback")
            self.assertFalse(guard.complete_isolated_zone(order, damaged, read=read))
            self.case.city.session["loadGeneration"] += 1
            self.assertFalse(guard.complete_isolated_zone(order, step, read=read))
            self.case.city.session["loadGeneration"] -= 1
        self.assertTrue(path.is_file())

        repeated = self.case.job(self.case.zones, batch="b1").run()
        self.assertEqual(repeated["sends"], 0, repeated)
        self.assertEqual([route for route, _ in self.case.city.posts].count("/build/zone"), 1)
        self.assertFalse(path.exists())
        self.assertTrue(fixture.zp.isolated_zone_resolved_path(path).is_file())

        self.case.city.session["loadGeneration"] += 1
        with fixture.zr.work_order_lock.WorkOrderLock(**identity, lock_path=self.case.lock_path):
            self.assertTrue(guard.complete_isolated_zone(order, step, read=read))
            self.assertFalse(guard.complete_isolated_zone(order, damaged, read=read))

    def test_ordinary_zone_verified_preapply_refusal_closes_only_that_attempt(self):
        job = self.ordinary_job_with_stable_definitions()
        original = self.case.city.post

        def post(path, q):
            if path == "/build/zone":
                self.case.city.posts.append((path, q))
                return 409, {"error": "scoped_creation_definitions_refused", "applied": False}
            return original(path, q)

        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual([route for route, _ in self.case.city.posts].count("/build/zone"), 1)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        step = job.order_state("A000")
        path = fixture.zp.isolated_zone_attempt_path(self.case.lock_path, job.orders_of[1], step)
        self.assertEqual(step["state"], "pending")
        self.assertFalse(path.exists())
        self.assertEqual(len(list((path.parent.parent / "refused").iterdir())), 1)

    def test_ordinary_409_without_independent_cleanup_keeps_pending_fence(self):
        job = self.ordinary_job_with_stable_definitions()
        original = self.case.city.post

        def post(path, q):
            if path == "/build/zone":
                self.case.city.posts.append((path, q))
                self.case.city.definition_sha = "b" * 64
                return 409, {"error": "scoped_creation_definitions_refused", "applied": False, "cleanup_verified": True}
            return original(path, q)

        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        step = job.order_state("A000")
        self.assertEqual(step["state"], "unknown")
        path = fixture.zp.isolated_zone_attempt_path(self.case.lock_path, job.orders_of[1], step)
        self.assertTrue(path.is_file())

    def test_ordinary_zone_refuses_foreign_definitions_mixed_in_after_preview(self):
        job = self.ordinary_job_with_stable_definitions()
        original = self.case.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/preview/zone":
                self.case.city.definition_count += 1
                self.case.city.definition_sha = "b" * 64
            return reply

        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual(result["sends"], 0, result)
        self.assertIn("ORDER_SCOPE_DEFINITIONS", str(result))
        self.assertNotIn("/build/zone", [path for path, _ in self.case.city.posts])

    def test_unconfirmed_ordinary_zone_cannot_mix_into_pilot_or_shifted_order(self):
        job = self.ordinary_job_with_stable_definitions()
        original = self.case.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/zone":
                reply.pop("definitionScope")
            return reply

        with patch.object(self.case.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        step = job.order_state("A000")
        order = job.orders_of[1]
        self.assertEqual(step["state"], "unknown")
        path = fixture.zp.isolated_zone_attempt_path(self.case.lock_path, order, step)
        self.assertTrue(path.is_file())
        alias = {**step, "op_id": "A000-RECOMPILED", "expect": {**step["expect"], "rect": [1, 1, 42, 41]}}
        self.assertTrue(fixture.zp.step_fenced(self.case.lock_path, {**order, "revision": order["revision"] + 1},
                                               "another-plan", alias))
        repeated = self.case.job(self.case.zones, batch="b1").run()
        self.assertEqual(repeated["sends"], 0, repeated)
        self.assertEqual([path for path, _ in self.case.city.posts].count("/build/zone"), 1)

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
        target = "/build/zone?" + urlencode({"zone": "Residential Low", "x1": 0.0, "z1": 0.0, "x2": 40.0, "z2": 40.0, "overwrite": "false"})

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

    def test_scoped_red_uses_the_same_nonzero_native_definition_baseline(self):
        self.case.enable_definition_scope(stable=True)
        archive = self.case.restore_historical_trial()
        digest = fixture.zp.sha(archive)
        self.record_full()
        job = self.case.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_SENT_RETEST_REQUIRED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        receipt = fixture.zp.read_attempt(job.pilot_path())
        self.assertEqual(receipt["order_scope"]["step"], "A000")
        self.assertEqual(receipt["definition_baseline"]["count"], 7)
        after = job.order_state("A000")["result"]["definition_scope_after"]
        self.assertEqual(after["count"], 7)
        self.assertEqual(after["definitionsSha256"], receipt["definition_baseline"]["definitionsSha256"])
        self.assertEqual(self.case.city.definition_count, 7)
        self.assertEqual(receipt[fixture.zp.HISTORY_FIELD]["sha256"], digest)
        self.assertEqual(fixture.zp.sha(archive), digest)
        self.assertFalse(json.loads(self.case.summary_path.read_text(encoding="utf-8"))["build_allowed"])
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
