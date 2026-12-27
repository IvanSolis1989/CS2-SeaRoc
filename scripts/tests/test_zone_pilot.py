"""Exercise a real zone-release command path using the existing idle fake bridge."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from unittest.mock import patch

from test_zone_release import ZoneCase, ZoneCity, bc, zr, city_plan, pe
from test_zone_snapshot_cells import blocks
import definition_evidence as definitions
import pilot_evidence
import zoning_pilot as zp


PASS = {"preview": True, "applied": False, "ok": True, "coverage": {"gameValidated": False}, "verdict": "pass",
        "operation": "zone_area", "errors": [], "errorCount": 0, "warnings": [],
        "unchanged": {"status": "PASS", "residue": {"temp": 0, "definitions": 0, "errorMarkers": 0}, "changed": []},
        "zoning": {"changedCells": 25, "occupiedCells": 0},
        "willHide": 0, "willDemolish": {"count": 0, "buildings": 0, "items": [], "truncated": False},
        "demolition": {"target": [], "collateral": [], "collateralCount": 0, "collateralBuildings": 0,
                       "rebuiltRoads": [], "rebuiltRoadCount": 0, "truncated": False},
        "result": {"createdCount": 0, "created": [], "createdTruncated": False,
                   "deletedCount": 0, "deleted": [], "deletedTruncated": False}}


class PilotCity(ZoneCity):
    def __init__(self) -> None:
        super().__init__()
        self.speed, self.stopped = 0, 110
        self.session.update(editsSinceCheckpoint=2, instigatorGuid="load-1", loadedFrameIndex=0)
        self.preview = copy.deepcopy(PASS)
        self.facts_readable = True
        self.bridge_version = "0.10"
        self.scoped_definitions = False
        self.stable_foreign_definitions = False
        self.allow_campaign_control = False
        self.definition_count = 0
        self.definition_sha = "a" * 64
        self.definition_update_sequence = 0
        self.terminal_definitions = False
        self.definitions_clear_during_cleanup_read = False

    def definition_baseline(self) -> dict:
        stamp = self.session_stamp()
        scene = {"sessionGuid": stamp["sessionGuid"], "loadGeneration": stamp["loadGeneration"],
                 "frameIndex": self.frame, "editsSinceCheckpoint": stamp["editsSinceCheckpoint"],
                 "count": self.definition_count, "definitionsSha256": self.definition_sha}
        return {**scene, "sha256": hashlib.sha256(json.dumps(scene, sort_keys=True).encode()).hexdigest()}

    def definition_scope(self) -> dict:
        baseline = self.definition_baseline()
        scope = {"schemaVersion": 1, "status": "PRESERVED", "baselineUnchanged": True,
                 "before": baseline, "after": baseline.copy(), "activeUpdatedBefore": 0,
                 "activeUpdatedAfter": 0, "ownedRemaining": 0}
        if self.stable_foreign_definitions:
            scope["isolation"] = definitions.STABLE_ISOLATION
        return scope

    def get(self, path: str, q: dict):
        reply = super().get(path, q)
        if path == "/state":
            reply["simulation"]["effectiveSpeed"] = self.speed
        elif path == "/ping":
            capabilities = [definitions.CAPABILITY] if self.scoped_definitions else []
            if self.stable_foreign_definitions:
                capabilities.append(definitions.STABLE_CAPABILITY)
            reply.update(version=self.bridge_version, capabilities=capabilities)
        elif path == "/build/tools/status" and self.scoped_definitions and q.get("sample") == "cleanup":
            self.definition_update_sequence += 1
            if self.definition_count and self.terminal_definitions and self.definitions_clear_during_cleanup_read:
                self.definition_count = 0  # The native GET waits for terminal records to drain without taking the tool.
            proof = {"schemaVersion": 1, "scene": self.definition_baseline(), "activeUpdated": 0, "ownedRemaining": 0}
            if self.stable_foreign_definitions:
                proof.update(status="OBSERVED", isolation=definitions.STABLE_ISOLATION)
            elif not self.definition_count:
                proof["status"] = "OBSERVED"
            elif self.terminal_definitions:
                proof.update(status="NONZERO_DEFAULT_RESTORE_UNVERIFIED", passiveNativeCleanupOnly=True,
                             terminalRecoverableCount=self.definition_count)
            else:
                proof["status"] = "UNAVAILABLE"
            reply.update(samplePhase="cleanup", updateSequence=self.definition_update_sequence, activeTool="DefaultToolSystem",
                         tools=[{"tool": tool, "stage": "Idle", "active": False} for tool in sorted(definitions.WATCHED_TOOLS)],
                         definitionBaseline=proof)
            reply["residue"]["definitions"] = self.definition_count
        elif path == "/build/tools/status" and self.scoped_definitions:
            reply["residue"]["definitions"] = self.definition_count
        elif path == "/city/vehicles":
            if self.stopped is None:
                reply.pop("stoppedVehicles", None)
            else:
                reply["stoppedVehicles"] = self.stopped
            reply["area"] = None
        elif path == "/city/facts":
            if not self.facts_readable:
                return 404, {"error": "facts missing"}
            def empty_water_assets():
                return {"count": 0, "items": {"items": [], "truncated": False, "totalMatches": 0, "returned": 0}}

            reply = {"schemaVersion": 1, "gameVersion": "fixture", "bridgeVersion": self.bridge_version, "frameIndex": self.frame,
                     "cityName": "新港", "simulationPaused": self.speed == 0, "stalenessWarning": None,
                     "sections": {"water": {"ok": True, "data": {
                         "buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0,
                         "pumps": empty_water_assets(), "outlets": empty_water_assets()}},
                         "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}}}
        elif path == "/city/zoning/cells":
            reply["cellSize"] = 8
        return reply

    def post(self, path: str, q: dict):
        if path == "/build/preview/zone":
            self.posts.append((path, q))
            answer = copy.deepcopy(self.preview)
            if self.scoped_definitions:
                if self.definition_count and not self.stable_foreign_definitions:
                    return 409, {"error": "terminal_definitions_not_cleared", "applied": False}
                answer["definitionScope"] = self.definition_scope()
                answer["unchanged"]["residue"]["definitions"] = self.definition_count
            return answer
        if path == "/build/zone" and self.scoped_definitions:
            if ((self.definition_count and not self.stable_foreign_definitions)
                    or q.get(zr.bridge_guard.ZONE_DEFINITION_PARAM) != self.definition_baseline()["sha256"]):
                raise AssertionError("native apply was not given the approved definition baseline")
            scope = self.definition_scope()
            x0, z0, x1, z1 = (float(q[k]) for k in ("x1", "z1", "x2", "z2"))
            if q.get("overwrite") == "false" and any(
                    x0 <= x <= x1 and z0 <= z <= z1 and index >= 0 and self.zone_names[index] != q["zone"]
                    for x, z, index, _ in self.cells):
                self.posts.append((path, q))
                return 409, {"error": "new_foreign_zone", "applied": False}
            native = super().post(path, q)
            return {**native, "applied": True, "zoned": True, "dezone": False, "errorsIgnored": False, "zone": q["zone"],
                    "corners": [{"x": x, "z": z} for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))],
                    "definitionScope": scope}
        if not self.allow_campaign_control and path in ("/sim/run", "/sim/control", "/ui/popups/dismiss"):
            raise AssertionError("the trial attempted to change simulation or close a popup")
        return super().post(path, q)


class ZonePilotTests(ZoneCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = PilotCity()
        self.build_city(frames=2)
        self.next_orders()
        self.zones = self.zone_list(["A000"], ["A001"])
        self.approval = self.plan_path.with_name("plan-a.approval.json")
        plan = city_plan.load_plan(str(self.plan_path))
        plan["synthetic"] = False
        self.write(self.plan_path, plan)
        self.write(self.approval, city_plan.approve(plan, [1, 2], "市长", "正式方案"))
        approved = city_plan.plan_sha256(plan)
        self.approve(synthetic=False, zoning_pilot={
            "schema_version": 1, "plan_sha256": approved, "list_sha256": zp.sha(self.zones), "batch_id": "b1",
            "phase": 1, "step_id": "A000", "exception": zp.EXCEPTION, "approved_by": "市长", "evidence": "仅试放原清单首框",
        }, zoning_release={"interval_hours": 1, "batch_ha": 100, "housing_ha": 40, "driving_per_1000": 30,
                           "stopped_per_1000": 4, "stopped_vehicles_max": 75, "basis": "市长原话"})
        self.current = self.capture("current")
        self.city.frame -= round(bc.FPH)
        self.city.stopped = 71
        self.previous = self.capture("prior")
        self.city.frame += round(bc.FPH)
        self.city.stopped = 110
        self.write(self.raw, self.current)
        self.prior_path = self.dir / "prior.json"
        self.write(self.prior_path, self.previous)
        self.proof_path = self.dir / "proof.json"
        self.write(self.proof_path, {"fixture": True})
        self.record_audit()
        self.regular_audit = zr.ZoneRelease.audit
        self.live_check = None
        for target in (
            patch.object(zr.ZoneRelease, "audit", self.trial_audit),
            patch.object(pilot_evidence, "validate", side_effect=self.validate),
            patch.object(pilot_evidence, "revalidate_live", side_effect=self.revalidate_live, create=True),
        ):
            target.start()
            self.addCleanup(target.stop)

    @staticmethod
    def write(path: Path, data: dict) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    def capture(self, run: str) -> dict:
        snap = self.taken(1)
        state = self.city.get("/state", {})
        native, frame = state["session"].copy(), state["simulation"]["frameIndex"]
        snap.update(source="cs2mcp-bridge", collector="capture_snapshot.py", synthetic=False, run_id=run,
                    state=copy.deepcopy(state), coverage={"scope": "full", "complete": True, "problems": [],
                        "start_frame": frame, "end_frame": frame, "start_paused": True, "end_paused": True,
                        "session_start": native, "session_end": native.copy()})
        for block in ("traffic", "vehicles", "notifications"):
            snap[block] = self.city.get(f"/city/{block}", {})
        snap[zr.city_facts.BLOCK] = self.city.get("/city/facts", {})
        snap.update(blocks(copy.deepcopy(self.city.cells)))
        snap["zoning_cells"]["zones"] = self.city.zone_names[:]
        return snap

    def record_audit(self) -> None:
        self.audit(synthetic=False, mode="unlimited", coverage_complete=True, run_id=self.current["run_id"],
                   build_allowed=not self.red, build_blockers=self.red, input=str(self.raw),
                   source_snapshot_sha256=city_plan._snapshot_sha256(self.current))

    @staticmethod
    def trial_audit(job, snapshot, revision, table):
        case = job.transport.test_case
        summary = case.regular_audit(job, snapshot, revision, table)
        summary.update(synthetic=False, coverage_complete=True, run_id=snapshot["run_id"], input=str(case.raw),
                       source_snapshot_sha256=city_plan._snapshot_sha256(snapshot))
        case.write(case.summary_path, summary)
        return summary

    def validate(self, path, bindings, snapshot, step, *, plan, after=False):
        payload = json.loads(path.read_text())
        if "invalid" in payload:
            raise pilot_evidence.PilotEvidenceError(payload["invalid"], "synthetic reject")
        self.assertEqual(bindings["snapshot_run_id"], snapshot["run_id"])
        self.assertEqual(bindings["step_id"], step["op_id"])
        self.assertEqual(bindings["list_sha256"], zp.sha(self.zones))
        return {"status": "VERIFIED", "fixture": True}

    def revalidate_live(self, read, proof, snapshot):
        if self.live_check:
            self.live_check()

    def pilot_job(self, *, retest=False):
        self.city.test_case = self
        return self.job(self.zones, batch="b1", pilot=str(self.proof_path), pilot_snapshot=str(self.raw),
                        pilot_previous=None if retest else str(self.prior_path), pilot_retest=retest)

    def enable_definition_scope(self, *, stable: bool = False) -> None:
        self.city.bridge_version = definitions.BRIDGE_VERSION
        self.city.scoped_definitions = True
        self.city.stable_foreign_definitions = stable
        if stable:
            self.city.definition_count = 7
        for snapshot, path in ((self.current, self.raw), (self.previous, self.prior_path)):
            snapshot[zr.city_facts.BLOCK]["bridgeVersion"] = definitions.BRIDGE_VERSION
            self.write(path, snapshot)
        self.record_audit()

    def restore_historical_trial(self) -> Path:
        for snapshot, path in ((self.current, self.raw), (self.previous, self.prior_path)):
            snapshot["revision"] = "3"
            self.write(path, snapshot)
        for metric in zr.check_table.PEOPLE:
            self.verdict(metric, revision=3, snapshot_id=zr.check_table.snapshot_id(self.current))
        self.record_audit()
        job = self.pilot_job()
        pe.compile_order(self.plan_path, self.approval, 1, self.current)
        path = job.order_path(1)
        order = json.loads(path.read_bytes())
        step = next(s for s in order["steps"] if s["op_id"] == "A000")
        frame = self.city.frame - 4_000
        order.update(revision=2, snapshot_frame=frame + 1)
        pe._keep_city_growth(order, {"population_with_move_in": self.city.population}, start=True)
        step.update(was_sent=True, result={"sent_frame": frame, "sent_revision": 1})
        self.write(path, order)

        archive = self.plan_path.parent.parent / "handoff" / "plan-a-p1-r1-history" / "plan-a-p1.json"
        archive.parent.mkdir(parents=True)
        x0, z0, x1, z1 = step["expect"]["rect"]
        confirmed = {**step, "state": "ok", "attempts": 1, "result": {
            **step["result"], "sent_at": "2026-12-26T10:48:24+09:00", "response": {"status": 200, "body": {
                "zoned": True, "dezone": False, "errorsIgnored": False, "zone": step["expect"]["zone"],
                "corners": [{"x": x, "z": z} for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]}}}}
        self.write(archive, {**order, "revision": 1, "snapshot_frame": frame - 1, "run_id": "original", "steps": [confirmed]})
        digest = zp.sha(archive)
        archive.with_suffix(".sha256").write_text(digest, encoding="ascii")
        self.write(self.proof_path, {"fixture": True, zp.HISTORY_FIELD: {"path": str(archive.resolve()), "sha256": digest}})
        return archive

    def test_definition_scope_permits_clean_world_after_native_cleanup_read_for_one_green_audit_send(self):
        self.enable_definition_scope()
        self.city.definition_count = 7
        self.city.terminal_definitions = True
        self.city.definitions_clear_during_cleanup_read = True
        unapproved = self.city.definition_baseline()["sha256"]
        job = self.pilot_job()
        sent = job.run()
        self.assertEqual(sent["code"], "PILOT_SENT_RETEST_REQUIRED", sent)
        self.assertEqual((sent["sends"], sent["retries"]), (1, 0))
        attempt = zp.read_attempt(job.pilot_path())
        before = attempt["definition_baseline"]
        self.assertEqual(before["count"], 0)
        self.assertNotEqual(before["sha256"], unapproved)
        self.assertEqual(self.city.definition_count, 0)
        self.assertNotIn("order_scope", attempt)
        after = job.order_state("A000")["result"]["definition_scope_after"]
        self.assertTrue(definitions.same_baseline(before, after, edit_delta=1))
        self.assertTrue(job.pilot_path().with_suffix(".sent").is_file())
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_stable_foreign_definitions_stay_nonzero_through_one_green_audit_send(self):
        self.enable_definition_scope(stable=True)
        job = self.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_SENT_RETEST_REQUIRED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        receipt = zp.read_attempt(job.pilot_path())
        before = receipt["definition_baseline"]
        after = job.order_state("A000")["result"]["definition_scope_after"]
        self.assertEqual((before["count"], after["count"], self.city.definition_count), (7, 7, 7))
        self.assertEqual(before["isolation"], definitions.STABLE_ISOLATION)
        self.assertEqual(before["definitionsSha256"], after["definitionsSha256"])
        self.assertNotEqual(before["sha256"], after["sha256"])
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_b1_never_overwrites_a_foreign_zone_created_after_final_local_check(self):
        self.enable_definition_scope(stable=True)
        original_post = self.city.post
        self.city.zone_names.append("Residential Low")
        foreign = len(self.city.zone_names) - 1

        def post(path, q):
            if path == "/build/zone":
                self.city.cells[0][2] = foreign
            return original_post(path, q)

        job = self.pilot_job()
        with patch.object(self.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual(self.city.cells[0][2], foreign)
        self.assertEqual([q["overwrite"] for path, q in self.city.posts if path in ("/build/preview/zone", "/build/zone")],
                         ["false", "false"])
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_new_bridge_rejects_legacy_tool_proof_for_nonzero_definitions(self):
        self.enable_definition_scope(stable=True)
        original = self.city.get

        def get(path, q):
            reply = original(path, q)
            if path == "/build/tools/status" and q.get("sample") == "cleanup":
                reply["definitionBaseline"].pop("isolation")
            return reply

        with patch.object(self.city, "get", get):
            result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_DEFINITION_SCOPE", result)
        self.assertEqual(self.city.posts, [])

    def test_new_bridge_rejects_legacy_preview_proof_for_nonzero_definitions(self):
        self.enable_definition_scope(stable=True)
        original = self.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/preview/zone":
                reply["definitionScope"].pop("isolation")
            return reply

        with patch.object(self.city, "post", post):
            result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_PREVIEW", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/zone"])
        self.assertEqual(result["sends"], 0)

    def test_new_bridge_cannot_confirm_legacy_apply_proof_for_nonzero_definitions(self):
        self.enable_definition_scope(stable=True)
        original = self.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/zone":
                reply["definitionScope"].pop("isolation")
            return reply

        job = self.pilot_job()
        with patch.object(self.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(job.order_state("A000")["state"], "unknown")
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_definition_scope_refuses_nonzero_terminal_records_that_do_not_clear(self):
        self.enable_definition_scope()
        self.city.definition_count = 7
        self.city.terminal_definitions = True
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_DEFINITION_SCOPE", result)
        self.assertEqual(result["sends"], 0)
        self.assertEqual(self.city.posts, [])

    def test_definition_scope_refuses_unknown_nonzero_records_before_preview(self):
        self.enable_definition_scope()
        self.city.definition_count = 7
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_DEFINITION_SCOPE", result)
        self.assertEqual(self.city.posts, [])

    def test_definition_scope_changes_after_preflight_never_reach_native_apply(self):
        self.enable_definition_scope(stable=True)
        self.live_check = lambda: setattr(self.city, "definition_sha", "b" * 64)
        job = self.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_DEFINITION_SCOPE", result)
        self.assertEqual(result["sends"], 0)
        self.assertFalse(job.pilot_path().exists())

    def test_unproved_definition_scope_after_apply_keeps_send_unresolved(self):
        self.enable_definition_scope(stable=True)
        original = self.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/zone":
                self.city.definition_sha = "b" * 64
            return reply

        job = self.pilot_job()
        with patch.object(self.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(job.order_state("A000")["state"], "unknown")
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertFalse(self.lock_path.exists())

    def test_legacy_bridge_cannot_use_nonzero_world_definitions(self):
        self.city.preview["unchanged"]["residue"]["definitions"] = 7
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_PREVIEW", result)
        self.assertEqual(result["sends"], 0)

    def test_definition_scope_requires_advertised_capability_even_with_a_15_snapshot(self):
        self.enable_definition_scope()
        self.city.scoped_definitions = False
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_DEFINITION_SCOPE", result)
        self.assertEqual(self.city.posts, [])

    def test_definition_scope_rejects_a_legacy_prior_snapshot(self):
        self.enable_definition_scope()
        self.previous[zr.city_facts.BLOCK]["bridgeVersion"] = "0.9.0-searoc.14"
        self.write(self.prior_path, self.previous)
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_PRIOR", result)
        self.assertEqual(self.city.posts, [])

    def test_definition_scope_retest_requires_original_independent_readback(self):
        self.enable_definition_scope(stable=True)
        sent = self.pilot_job()
        self.assertEqual(sent.run()["code"], "PILOT_SENT_RETEST_REQUIRED")
        self.city.frame += math.ceil(bc.AFTER_BATCH_H * bc.FPH)
        self.current = self.capture("independent-native-retest")
        self.write(self.raw, self.current)
        self.record_audit()
        order_path = sent.order_path(1)
        original = order_path.read_bytes()
        order = json.loads(original)
        next(step for step in order["steps"] if step["op_id"] == "A000")["result"].pop("definition_scope_after")
        self.write(order_path, order)
        refused = self.pilot_job(retest=True).check(self.raw)
        self.assertIn("PILOT_REVIEW_REQUIRED", [note["code"] for note in refused["problems"]])
        self.assertFalse(zp.retest_path(sent.pilot_path()).exists())

        order_path.write_bytes(original)
        verified = self.pilot_job(retest=True).check(self.raw)
        self.assertTrue(verified["ok"], verified["problems"])
        self.assertEqual(verified["batches"][0]["can_send"], 0)
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_definition_scope_rejects_owned_or_changed_preview_baseline(self):
        self.enable_definition_scope()
        original = self.city.post

        def post(path, q):
            reply = original(path, q)
            if path == "/build/preview/zone":
                reply["definitionScope"]["ownedRemaining"] = 1
            return reply

        job = self.pilot_job()
        with patch.object(self.city, "post", post):
            result = job.run()
        self.assertEqual(result["code"], "PILOT_PREVIEW", result)
        self.assertEqual(result["sends"], 0)
        self.assertFalse(job.pilot_path().exists())

    def test_historical_completion_sends_one_new_trial_and_is_fenced(self):
        archive = self.restore_historical_trial()
        digest = zp.sha(archive)
        job = self.pilot_job()
        report = job.run()
        self.assertEqual(report["code"], "PILOT_SENT_RETEST_REQUIRED", report)
        self.assertEqual((report["sends"], report["retries"]), (1, 0))
        self.assertEqual(zp.sha(archive), digest)
        attempt = zp.read_attempt(job.pilot_path())
        self.assertEqual(attempt[zp.HISTORY_FIELD]["sha256"], digest)
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_historical_archive_change_after_local_recheck_never_sends(self):
        archive = self.restore_historical_trial()
        self.live_check = lambda: archive.with_suffix(".sha256").write_text("0" * 64, encoding="ascii")
        job = self.pilot_job()
        report = job.run()
        self.assertEqual(report["code"], "PILOT_HISTORY_INVALID", report)
        self.assertEqual(report["sends"], 0)
        self.assertIsNone(zp.read_attempt(job.pilot_path()))

    def test_one_send_readback_and_ordinary_executor_fence(self):
        approval = json.loads(self.approval.read_bytes())
        approval["zoning_release"].pop("stopped_per_1000")
        self.write(self.approval, approval)
        self.previous["vehicles"]["stoppedVehicles"] = 5000
        self.write(self.prior_path, self.previous)
        job = self.pilot_job()
        result = job.run()
        self.assertEqual(result["code"], "PILOT_SENT_RETEST_REQUIRED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(self.zoned(), [(0, 0)])
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertEqual(self.job(self.zones, batch="b2").run()["code"], "PILOT_REVIEW_REQUIRED")
        executor = job.jobs[1]
        original = next(step for step in executor.order["steps"] if step["op_id"] == "A000")
        ordinary = next(step for step in executor.order["steps"] if step["op_id"] == "A001")
        for step in (original, {**original, "op_id": "A000-RENAMED"}):
            with self.assertRaises(pe.Halt) as refused:
                pe._Run.allow(executor, step)
            self.assertEqual(refused.exception.code, "PILOT_REVIEW_REQUIRED")
        self.assertTrue(zp.step_fenced(self.lock_path, executor.order, "other-proposal", {**original, "op_id": "renamed"}))
        self.assertFalse(zp.step_fenced(self.lock_path, {**executor.order, "save_id": "another-city"}, "plan-a", original))
        self.assertFalse(zp.step_fenced(self.lock_path, {**executor.order, "synthetic": True}, "plan-a", original))
        pe._Run.allow(executor, ordinary)
        self.assertFalse(self.lock_path.exists())

    def test_approval_and_local_evidence_cannot_be_self_asserted(self):
        self.approve(zoning_pilot=None)
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_AUTHORITY", result)
        self.assertEqual(self.city.posts, [])

    def test_full_red_is_not_a_stopped_vehicle_exception(self):
        self.red = ["MANUAL_ABNORMAL:traffic_v_c_queue_lanes_speed"]
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "AUDIT_BLOCKED", result)
        self.assertEqual(self.city.posts, [])

    def test_downstream_recheck_failure_never_sends(self):
        def spillback():
            raise pilot_evidence.PilotEvidenceError("PILOT_SPILLBACK", "new queue")

        self.live_check = spillback
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_SPILLBACK", result)
        self.assertEqual(self.zoned(), [])

    def test_preview_rejects_incomplete_removal_list_or_any_occupied_cell(self):
        self.city.preview["result"].pop("deleted")
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_PREVIEW", result)
        self.assertEqual(self.zoned(), [])

    def test_unknown_transport_does_not_retry(self):
        self.city.deaf[(0, 0)] = 1
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "PILOT_READBACK_UNVERIFIED", result)
        self.assertEqual((result["sends"], result["retries"]), (1, 0))
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")

    def test_actual_deadlock_before_preview_preserves_pause(self):
        self.city.deadlocks = 1
        result = self.pilot_job().run()
        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertEqual(self.city.posts, [])
        self.assertEqual(self.city.speed, 0)

    def test_missing_native_outages_does_not_use_empty_notification_list(self):
        self.city.facts_readable = False
        self.assertEqual(self.pilot_job().run()["code"], "STOP_LINE")
        self.assertEqual(self.city.posts, [])

    def test_new_native_outage_after_preview_is_preserved(self):
        original = self.city.get

        def get(path, query):
            value = original(path, query)
            if path == "/city/facts" and self.city.posts:
                value["sections"]["water"]["data"]["buildingsWithoutWater"] = 1
            return value

        with patch.object(self.city, "get", get):
            result = self.pilot_job().run()
        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertIn("缺水建筑 1", result["reason"]["reasons"][0])
        self.assertEqual(self.zoned(), [])

    def test_first_and_current_driving_limits_are_retained(self):
        self.city.driving = 601
        before = self.pilot_job().run()
        self.assertEqual(before["code"], "RELEASE_WAIT", before)
        self.assertEqual(self.city.posts, [])
        self.city.driving = 100
        self.previous["vehicles"]["drivingVehicles"] = 600
        self.write(self.prior_path, self.previous)
        after = self.pilot_job().run()
        self.assertEqual(after["code"], "PILOT_PRIOR", after)
        self.assertEqual(self.city.posts, [])

    def test_prior_stopped_reading_at_either_former_limit_or_missing_does_not_block(self):
        for stopped in (75, 80, None):
            with self.subTest(stopped=stopped):
                if stopped is None:
                    self.previous["vehicles"].pop("stoppedVehicles")
                else:
                    self.previous["vehicles"]["stoppedVehicles"] = stopped
                self.write(self.prior_path, self.previous)
                job = self.pilot_job()
                checked = job.check(self.raw)
                self.assertTrue(job.gate_open, checked["problems"])
                self.assertTrue(checked["ok"], checked["problems"])
                self.assertEqual(checked["batches"][0]["can_send"], 1)
        self.assertEqual(self.city.posts, [])

    def test_pilot_check_uses_the_grant_with_a_different_historical_stopped_threshold(self):
        approval = json.loads(self.approval.read_bytes())
        approval["zoning_release"]["stopped_per_1000"] = 5
        self.write(self.approval, approval)
        checked = self.pilot_job().check(self.raw)
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(checked["batches"][0]["can_send"], 1)
        self.assertEqual(self.city.posts, [])

    def test_passing_traffic_does_not_clear_unread_water_geometry(self):
        snapshot = copy.deepcopy(self.current)
        water = snapshot[zr.city_facts.BLOCK]["sections"]["water"]["data"]
        del water["pumps"], water["outlets"]
        self.write(self.raw, snapshot)
        job = self.pilot_job()
        checked = job.check(self.raw)
        self.assertTrue(job.gate_open, checked["problems"])
        self.assertFalse(checked["ok"], checked["problems"])
        self.assertEqual(checked["batches"][0]["can_send"], 0)
        self.assertTrue(any(note["code"] == "NEEDS_MANUAL_CHECK" and "water_intake_sewage_flow" in note["what"]
                            for note in checked["problems"]))
        self.assertEqual(self.city.posts, [])

    def test_retest_requires_new_frame_readback_and_releases_only_ordinary_list(self):
        sent = self.pilot_job()
        self.assertEqual(sent.run()["code"], "PILOT_SENT_RETEST_REQUIRED")
        self.assertFalse(self.pilot_job(retest=True).check(self.raw)["ok"])
        self.city.frame += math.ceil(bc.AFTER_BATCH_H * bc.FPH)
        self.city.stopped = None
        self.current = self.capture("independent-new-sample")
        self.write(self.raw, self.current)
        self.record_audit()
        checked = self.pilot_job(retest=True).check(self.raw)
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(checked["batches"][0]["can_send"], 0)
        self.assertEqual(self.pilot_job().run()["code"], "PILOT_REVIEW_REQUIRED")
        self.assertEqual(len(self.zoned()), 1)
