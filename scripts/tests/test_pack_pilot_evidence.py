from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_table
import city_facts
import city_plan
import pack_pilot_evidence as packer
import pilot_continuity as pc
import test_pilot_evidence as fixture
import zone_release
import zoning_pilot as zp


class PackPilotEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        data = fixture.PilotEvidenceTests()
        data.setUp()
        self.addCleanup(data.doCleanups)
        self.snapshot, self.review = data.snapshot, data.artifact["junction_review"]
        self.snapshot["state"]["simulation"].update(selectedSpeed=0, effectiveSpeed=0)
        self.snapshot.update(rail_graph={"roads": []}, buildings={"buildings": []})
        facts = self.review["samples"][0]["observation"]["stop_lines"]["before"]["facts"]
        self.snapshot[city_facts.BLOCK]["sections"].update(facts["sections"])
        work = data.path.parent
        plans = work / "plans"
        plans.mkdir()
        self.plan_path, self.approval_path, self.zones_path = (
            plans / name for name in ("source.json", "source.approval.json", "frozen-list.json"))
        self.snapshot_path, self.review_path, self.output_path = (
            work / name for name in ("snapshot.json", "review.json", "pilot.json"))
        self.step_id = data.bind["step_id"]
        self.zone = {"id": self.step_id, "phase": 1, "density": "low", "zone": "Residential Low",
                     "rect": data.step["expect"]["rect"]}
        plan = {**data.plan, "schema_version": 1, "proposal_id": "source", "save_id": data.bind["save_id"],
                "synthetic": False, "phases": [{"no": 1, "id": "trial"}], "zones": [self.zone]}
        approval = city_plan.approve(plan, [1], "市长", "总规原批准")
        self.save(self.plan_path, plan)
        self.save(self.zones_path, {"batches": [{"no": "b1", "zones": [self.step_id]}]})
        approval["zoning_release"] = {"stopped_per_1000": 4, "driving_per_1000": 30, "basis": "历史放量"}
        approval["zoning_pilot"] = {"schema_version": 1, "plan_sha256": approval["plan_sha256"],
                                    "list_sha256": zp.sha(self.zones_path), "batch_id": "b1", "phase": 1,
                                    "step_id": self.step_id, "exception": zp.EXCEPTION,
                                    "approved_by": "市长", "evidence": "试放原文"}
        self.save(self.approval_path, approval)
        self.save(self.snapshot_path, self.snapshot)
        self.review.update(run_id=self.snapshot["run_id"], wo_id="source-zones-frozen-list-b1")
        self.review["samples"][0]["run_id"] = self.snapshot["run_id"]
        self.save(self.review_path, self.review)
        self.args = argparse.Namespace(plan=self.plan_path, approval=self.approval_path, zones=self.zones_path,
                                       snapshot=self.snapshot_path, batch="b1", request=False,
                                       junction_review=self.review_path, out=self.output_path)

    def save(self, path: Path, artifact: dict) -> None:
        path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")

    def assert_denied(self, code: str) -> None:
        with self.assertRaises((zp.Rejected, packer.pe.Halt)) as error:
            packer.pack(self.args)
        self.assertEqual(error.exception.code, code, str(error.exception))
        self.assertFalse(self.output_path.exists())

    def test_real_format_pack_reuses_release_validation_and_preserves_inputs(self) -> None:
        input_paths = (self.plan_path, self.approval_path, self.zones_path, self.snapshot_path, self.review_path)
        before = {p: p.read_bytes() for p in input_paths}
        polygon_path = self.output_path.with_name("site.json")
        request = packer.pack(argparse.Namespace(**{**vars(self.args), "request": True, "out": polygon_path}))
        self.assertEqual(json.loads(polygon_path.read_bytes()), self.review["site"]["polygon"])
        self.assertEqual(request["bindings"]["wo_id"], self.review["wo_id"])
        self.args.out = None
        self.assertEqual(packer.pack(self.args)["proof"]["frontage_roads"], ["10:1"])
        self.assertFalse(self.output_path.exists())
        self.args.out = self.output_path
        result = packer.pack(self.args)
        artifact = json.loads(self.output_path.read_bytes())
        self.assertEqual(result["status"], "PILOT_EVIDENCE_VERIFIED")
        self.assertFalse(result["release_authorized"])
        self.assertEqual(result["proof"]["cells"], 2)
        self.assertEqual(artifact, {"bindings": request["bindings"], "junction_review": self.review})
        self.assertEqual({p: p.read_bytes() for p in input_paths}, before)

    def test_pack_uses_the_grant_without_requiring_a_stopped_threshold(self) -> None:
        approval = json.loads(self.approval_path.read_bytes())
        self.args.out = None
        for historical in ({}, {"stopped_per_1000": 5}):
            with self.subTest(historical=historical):
                approval["zoning_release"] = {"driving_per_1000": 30, "basis": "历史放量", **historical}
                self.save(self.approval_path, approval)
                result = packer.pack(self.args)
                self.assertEqual(result["status"], "PILOT_EVIDENCE_VERIFIED")
                self.assertFalse(result["release_authorized"])
        approval[zp.APPROVAL_FIELD]["exception"] = "stopped_per_1000:5"
        self.save(self.approval_path, approval)
        self.assert_denied("PILOT_AUTHORITY")

    def test_reject_snapshot_and_preflight_frame_mismatch(self) -> None:
        self.review["samples"][0]["observation"]["expected_frame"] += 1
        self.save(self.review_path, self.review)
        self.assert_denied("PILOT_EVIDENCE_IDENTITY")

    def test_reject_preflight_instead_of_inventing_missing_access(self) -> None:
        self.snapshot["road_graph"]["junctions"][1]["approaches"][0].pop("turns")
        self.save(self.snapshot_path, self.snapshot)
        self.assert_denied("PILOT_ACCESS_UNVERIFIED")

    def test_reject_real_stop_line(self) -> None:
        self.snapshot["vehicles"]["deadlocks"].update(count=1, items=[{"vehiclesInLoop": 2}])
        self.save(self.snapshot_path, self.snapshot)
        self.assert_denied("STOP_LINE")

    def test_reject_incomplete_native_grid_before_requesting_junction_sampling(self) -> None:
        self.snapshot.pop(zone_release.sc.ZONING_CELLS_BLOCK)
        self.save(self.snapshot_path, self.snapshot)
        self.args.request = True
        with self.assertRaises(packer.pilot_evidence.PilotEvidenceError) as error:
            packer.pack(self.args)
        self.assertEqual(error.exception.code, "PILOT_CELLS_UNVERIFIED")
        self.assertFalse(self.output_path.exists())

    def test_request_includes_next_junction_not_reached_by_automatic_scope(self) -> None:
        polygon = [[-96, 8], [-64, 8], [-64, 24], [-96, 24]]
        plan = city_plan.load_plan(self.plan_path)
        result = packer._request_junctions(self.snapshot, [(-88, 16), (-80, 16)], plan, polygon)
        self.assertEqual(result["add_junction"], ["J100_0_100"])
        self.assertEqual(result["frontage_candidates"], [{"frontage_road": "10:1", "candidates": [{
            "junction": "J0_0_100", "next_road": "11:1", "next_junction": "J100_0_100", "native_external_node": None}]}])

    def test_request_declines_if_frontage_endpoint_cannot_be_sampled(self) -> None:
        graph = self.snapshot["road_graph"]
        graph["junctions"][1]["roadsConnected"] = 2
        graph["roads"] = [r for r in graph["roads"] if r["road"]["index"] != 12]
        graph["roadsMatched"] = len(graph["roads"])
        self.save(self.snapshot_path, self.snapshot)
        self.args.request = True
        with self.assertRaises(zp.Rejected) as error:
            packer.pack(self.args)
        self.assertEqual(error.exception.code, "PILOT_ACCESS_UNVERIFIED")
        self.assertIn("临街道路 10:1", str(error.exception))
        self.assertIn("端点 2:1（roadsConnected=2）", str(error.exception))
        self.assertFalse(self.output_path.exists())

    def test_request_declines_if_next_hop_is_only_degree_two_and_no_external_connection(self) -> None:
        graph = self.snapshot["road_graph"]
        graph["junctions"][2]["roadsConnected"] = 2
        graph["roads"] = [r for r in graph["roads"] if r["road"]["index"] != 14]
        graph["roadsMatched"] = len(graph["roads"])
        self.save(self.snapshot_path, self.snapshot)
        self.args.request = True
        with self.assertRaises(zp.Rejected) as error:
            packer.pack(self.args)
        self.assertEqual(error.exception.code, "PILOT_ACCESS_UNVERIFIED")
        self.assertIn("下一跳不可采且无原生外联：3（roadsConnected=2）", str(error.exception))
        self.assertFalse(self.output_path.exists())

    def test_known_new_bridge_requests_versioned_chain_and_real_junction_separately(self) -> None:
        graph = self.snapshot["road_graph"]
        graph["junctions"][1].update(roadsConnected=2, segmentsConnected=2)
        graph["junctions"][1].pop("approaches")
        graph["roads"] = [r for r in graph["roads"] if r["road"]["index"] != 12]
        graph["roadsMatched"] = len(graph["roads"])
        self.snapshot[city_facts.BLOCK]["bridgeVersion"] = pc.BRIDGE_VERSION
        self.save(self.snapshot_path, self.snapshot)
        self.args.request = True
        self.args.out = None
        request = packer.pack(self.args)
        self.assertEqual(request["continuity_node"], ["2:1"])
        self.assertEqual(request["frontage_candidates"], [{"frontage_road": "10:1", "candidates": [{
            "continuity_chain": ["2:1"], "next_junction": "J100_0_100", "native_external_node": None}]}])
        self.assertFalse(request["release_authorized"])

    def test_existing_current_order_keeps_its_run_identity(self) -> None:
        job = zone_release.ZoneRelease(self.plan_path, self.approval_path, self.zones_path, batch="b1")
        path = job.order_path(1)
        path.parent.mkdir(parents=True)
        job.home.mkdir(parents=True)
        order_source = {"revision": 114, "run_id": "existing-order-run", "compiled_at": "2026-12-27",
                        "snapshot_sha256": "a" * 64}
        layout = [check_table.roads_digest(self.snapshot), check_table.facilities_digest(self.snapshot)]
        self.save(job.home / "state.json", {"layouts": {"1": {**order_source, "layout": layout}}})
        self.save(path, {**order_source, "plan_sha256": job.sha, "save_id": self.snapshot["save_id"],
                         "synthetic": False, "snapshot_frame": 300_000, "steps": [
                             {"op_id": self.step_id, "state": "pending", "attempts": 0, "result": {}, "was_sent": False}]})
        self.review["run_id"] = self.review["samples"][0]["run_id"] = order_source["run_id"]
        self.save(self.review_path, self.review)
        self.assertEqual(packer.pack(self.args)["status"], "PILOT_EVIDENCE_VERIFIED")
        binding = json.loads(self.output_path.read_bytes())["bindings"]
        self.assertEqual(binding["run_id"], order_source["run_id"])
        self.assertEqual(binding["snapshot_run_id"], self.snapshot["run_id"])

    def test_reject_incorrect_official_binding_and_used_order(self) -> None:
        self.review["wo_id"] = "separate-observation"
        self.save(self.review_path, self.review)
        self.assert_denied("PILOT_EVIDENCE_IDENTITY")

        job = zone_release.ZoneRelease(self.plan_path, self.approval_path, self.zones_path, batch="b1")
        path = job.order_path(1)
        path.parent.mkdir(parents=True)
        request = packer.pack(argparse.Namespace(**{**vars(self.args), "request": True, "out": None}))
        binding = request["bindings"]
        self.save(path, {"plan_sha256": binding["plan_sha256"], "save_id": binding["save_id"], "synthetic": False,
                         "revision": binding["revision"], "steps": [{"op_id": self.step_id, "state": "attempted",
                                                                      "attempts": 1, "result": {}, "was_sent": True}]})
        self.assert_denied("PILOT_ORDER_STALE")

    def historical_orders(self) -> tuple[Path, dict]:
        job = zone_release.ZoneRelease(self.plan_path, self.approval_path, self.zones_path, batch="b1")
        path = job.order_path(1)
        path.parent.mkdir(parents=True)
        identity = {"save_id": self.snapshot["save_id"], "synthetic": False, "phase": 1, "proposal_id": job.proposal}
        planned = job.batches[0][1][0]
        x0, z0, x1, z1 = self.zone["rect"]
        step = {**planned, "route": "/build/zone", "params": {"zone": self.zone["zone"], "x1": x0, "z1": z0, "x2": x1, "z2": z1}}
        marker = {"sent_revision": 110, "sent_frame": 270_000}
        self.save(path, {**identity, "plan_sha256": job.sha, "revision": 112, "run_id": "recompiled",
                         "snapshot_frame": 280_000, "steps": [{**step, "state": "pending", "attempts": 0,
                         "result": marker, "was_sent": True}]})
        archived = {**identity, "plan_sha256": "a" * 64, "revision": 110, "run_id": "original",
                    "snapshot_frame": 260_000, "steps": [{**step, "state": "ok", "attempts": 1, "result": {
                        **marker, "sent_at": "2026-12-26T10:48:24+09:00", "response": {"status": 200, "body": {
                            "zoned": True, "dezone": False, "errorsIgnored": False, "zone": self.zone["zone"],
                            "corners": [{"x": x, "z": z} for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]}}}}]}
        approval = json.loads(self.approval_path.read_bytes())
        approval["records"] = [{"plan_sha256": archived["plan_sha256"], "phases": [1],
                                "approved_by": "市长", "evidence": "旧案原文"}]
        self.save(self.approval_path, approval)
        archive = self.plan_path.parent.parent / "handoff" / "source-p1-r110-history" / "source-p1.json"
        archive.parent.mkdir(parents=True)
        self.seal_history(archive, archived)
        return path, archived

    def seal_history(self, archive: Path, order: dict) -> None:
        self.save(archive, order)
        self.args.pilot_history, self.args.pilot_history_sha256 = archive, zp.sha(archive)
        archive.with_suffix(".sha256").write_text(self.args.pilot_history_sha256.upper() + "\n", encoding="ascii")

    def test_historical_completion_needs_archived_original_and_preserves_marker(self) -> None:
        order_path, _ = self.historical_orders()
        order_raw = order_path.read_bytes()
        archive, self.args.pilot_history = self.args.pilot_history, None
        sha, self.args.pilot_history_sha256 = self.args.pilot_history_sha256, None
        self.assert_denied("PILOT_ORDER_USED")
        self.args.pilot_history, self.args.pilot_history_sha256 = archive, sha
        self.assertEqual(packer.pack(self.args)["status"], "PILOT_EVIDENCE_VERIFIED")
        evidence = json.loads(self.output_path.read_bytes())
        self.assertEqual(evidence[zp.HISTORY_FIELD], {"path": str(archive.resolve()), "sha256": sha})
        self.assertEqual(order_path.read_bytes(), order_raw)

    def test_forged_path_missing_sidecar_and_digest_disagreement_reject(self) -> None:
        self.historical_orders()
        real = self.args.pilot_history
        self.args.pilot_history = real.parent.parent / "unrelated.json"
        self.args.pilot_history.write_bytes(real.read_bytes())
        self.args.pilot_history.with_suffix(".sha256").write_bytes(real.with_suffix(".sha256").read_bytes())
        self.assert_denied("PILOT_HISTORY_INVALID")
        self.args.pilot_history = real
        real.with_suffix(".sha256").write_text("0" * 64, encoding="ascii")
        self.assert_denied("PILOT_HISTORY_INVALID")
        real.with_suffix(".sha256").unlink()
        self.assert_denied("PILOT_HISTORY_INVALID")

    def test_historical_failed_unknown_wrong_identity_and_present_cells_reject(self) -> None:
        _, old = self.historical_orders()
        archive = self.args.pilot_history
        for state in ("sent", "unknown", "failed"):
            with self.subTest(state=state):
                old["steps"][0]["state"] = state
                self.seal_history(archive, old)
                self.assert_denied("PILOT_HISTORY_INVALID")
        old["steps"][0]["state"] = "ok"
        original = old["save_id"]
        old["save_id"] = "other-save"
        self.seal_history(archive, old)
        self.assert_denied("PILOT_HISTORY_INVALID")
        old["save_id"] = original
        self.seal_history(archive, old)
        from test_zone_snapshot_cells import blocks

        self.snapshot.update(blocks([[-24, 16, 0, 0], [-16, 16, -1, 0]]))
        self.save(self.snapshot_path, self.snapshot)
        self.assert_denied("PILOT_CELLS_ALREADY_USED")

    def test_corrupt_lock_receipt_has_no_traceback(self) -> None:
        stdout = io.StringIO()
        with patch.object(packer, "pack", side_effect=packer.work_order_lock.LockError("corrupt rollback ledger")), redirect_stdout(stdout):
            result = packer.main(["--plan", "test", "--approval", "test", "--zones", "test", "--snapshot", "test",
                                  "--batch", "b1", "--request"])
        self.assertEqual(result, 2)
        self.assertEqual(json.loads(stdout.getvalue())["code"], "PILOT_LOCK")

    def test_cli_rejects_existing_output_without_replacing_input(self) -> None:
        original = self.approval_path.read_bytes()
        argv = ["--plan", str(self.plan_path), "--approval", str(self.approval_path), "--zones", str(self.zones_path),
                "--batch", "b1", "--snapshot", str(self.snapshot_path), "--junction-review", str(self.review_path),
                "--out", str(self.approval_path)]
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(packer.main(argv), 2)
        self.assertEqual(json.loads(stdout.getvalue())["code"], "PILOT_OUTPUT_CONFLICT")
        self.assertEqual(self.approval_path.read_bytes(), original)
