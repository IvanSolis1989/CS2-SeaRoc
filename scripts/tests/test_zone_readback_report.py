"""清单 check 的逐路段证据、快照归属及已有施工门槛。"""
from __future__ import annotations

import contextlib
import io
import json
from unittest.mock import patch

from test_zone_release import ZoneCase, bc, check_table, city_plan, pe, sample, zr
from test_city_plan import seg, work


class ZoneReadbackReportTests(ZoneCase):
    def prepare(self, **fields) -> None:
        self.build_city(frames=2, **fields)
        self.zones = self.zone_list(self.frames_of(2))
        self.plan = city_plan.load_plan(self.plan_path)

    def taken(self, revision: int) -> dict:
        snapshot = super().taken(revision)
        for block in ("traffic", "vehicles", "notifications"):
            snapshot[block] = self.city.get(f"/city/{block}", {})
        return snapshot

    def write_snapshot(self, snapshot: dict) -> None:
        self.raw.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self.add_snapshot_verdicts(snapshot)
        cells = {"save_id": snapshot["save_id"], "synthetic": snapshot["synthetic"],
                 "frame": snapshot["state"]["simulation"]["frameIndex"], **self.city.get("/city/zoning/cells", {})}
        saved = self.job().shared / "cells.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(cells), encoding="utf-8")

    def cli(self, action: str, *options: str) -> tuple[int, str]:
        args = [action, "--plan", str(self.plan_path), "--approval", str(self.plan_path.with_suffix(".approval.json")),
                "--zones", str(self.zones), *options]
        command = zr.command
        output = io.StringIO()
        with patch.object(zr, "command", lambda args: command(args, transport=self.city)), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = bc.main(args)
        return code, output.getvalue()

    def check(self, snapshot: dict) -> tuple[int, str, dict]:
        self.write_snapshot(snapshot)
        raw_before = self.raw.read_bytes()
        code, output = self.cli("check", "--snapshot", str(self.raw))
        report = json.loads((self.job().home / "check.json").read_text(encoding="utf-8"))
        self.assertEqual(self.raw.read_bytes(), raw_before)
        self.assertEqual((report["revision"], report["snapshot_id"]), (str(snapshot["revision"]), check_table.snapshot_id(snapshot)))
        self.assertIn(report["snapshot_id"], output)
        self.assertEqual(self.city.posts, [])
        self.assertFalse(self.lock_path.exists())
        return code, output, report

    def road(self, roads: list[dict], op_id: str) -> dict:
        step = next(step for step in pe._plan_steps(self.plan, 1) if step["op_id"] == op_id)
        start, _, end = pe._path(step)
        return next(road for road in roads if tuple((road[p]["x"], road[p]["z"]) for p in ("start", "end")) == (start, end))

    def segment(self, report: dict, op_id: str) -> dict:
        return next(row for row in report["road_readback"]["segments"] if row["op_id"] == op_id)

    def test_cli_reads_current_entities_while_traffic_still_blocks(self):
        self.prepare()
        old = self.taken(1)
        old_code, _, earlier = self.check(old)
        self.assertEqual(old_code, 0, earlier["problems"])
        self.assertEqual(earlier["batches"][0]["can_send"], 2)
        old_edge = self.segment(earlier, "L1#1")
        self.assertEqual(old_edge["status"], "BUILT")

        self.city.driving = 5000
        snapshot = self.taken(1)
        graph = snapshot["road_graph"]
        actual = self.road(graph["roads"], "L1#1")
        actual["road"]["version"] += 1
        for road in graph["roads"]:
            road["startNode"] += 1000
            road["endNode"] += 1000
        snapshot["outside_connections"]["items"][0]["node"]["index"] += 1000
        code, output, report = self.check(snapshot)
        self.assertEqual(code, 2)
        self.assertNotEqual(report["snapshot_id"], earlier["snapshot_id"])
        edge = self.segment(report, "L1#1")
        self.assertEqual((edge["phase"], edge["status"], edge["road_refs"]), (1, "BUILT", [actual["road"]]))
        [bound] = [road for road in graph["roads"] if road["road"] in edge["road_refs"]]
        self.assertEqual((bound["prefab"], bound["startNode"], bound["endNode"]),
                         ("Large Road", actual["startNode"], actual["endNode"]))
        self.assertGreaterEqual(bound["startNode"], 1000)
        self.assertNotEqual(old_edge["road_refs"], edge["road_refs"])
        self.assertTrue(edge["reason"])
        counts, segments = (report["road_readback"][field] for field in ("counts", "segments"))
        self.assertEqual(counts, {"BUILT": len(segments), "MISSING": 0, "UNKNOWN": 0})
        self.assertIn("快照道路核对", output)
        self.assertIn("RELEASE_WAIT", output)
        self.assertNotIn("road_graph", output)
        self.assertNotIn("controls", output)
        self.assertEqual(report["batches"][0]["can_send"], 0)

    def test_unknown_curve_blocks_check_and_run_and_never_inherits_checked_report(self):
        self.prepare()
        _, _, previous = self.check(self.taken(1))
        self.assertEqual(self.segment(previous, "L2#1")["status"], "BUILT")
        complete = self.taken

        def no_controls(revision):
            snapshot = complete(revision)
            self.road(snapshot["road_graph"]["roads"], "L2#1").pop("controls")
            return snapshot

        self.taken = no_controls
        for metric in ("infrastructure_skeleton_flags", "freight_flow_paths"):
            self.verdict(metric, basis="本轮用假桥复核通行和货运")
        snapshot = self.taken(1)
        code, output, report = self.check(snapshot)
        self.assertEqual(code, 2)
        current = self.segment(report, "L2#1")
        self.assertEqual((current["phase"], current["status"], current["road_refs"]), (1, "UNKNOWN", []))
        self.assertIn(self.road(snapshot["road_graph"]["roads"], "L2#1")["road"], current["candidate_refs"])
        self.assertIn("ROAD_READBACK_INCOMPLETE", output)
        self.assertIn("L2#1", output)
        self.assertEqual(report["batches"][0]["can_send"], 0)
        report_path = self.job().home / "check.json"
        checked = report_path.read_bytes()

        with patch.object(pe, "check_zoning_roads", wraps=pe.check_zoning_roads) as verifier:
            code, output = self.cli("run")
        self.assertEqual(code, 2)
        self.assertIn("ROAD_READBACK_INCOMPLETE", output)
        verifier.assert_called_once()
        self.assertNotIn("road_evidence", verifier.call_args.kwargs)
        self.assertEqual(self.zoned(), [])
        self.assertEqual(report_path.read_bytes(), checked)
        self.assertFalse(self.lock_path.exists())

    def test_complete_graph_with_a_missing_road_is_distinguished_from_unknown(self):
        self.prepare()
        snapshot = self.taken(1)
        graph = snapshot["road_graph"]
        graph["roads"] = [road for road in graph["roads"] if road["prefab"] == "Highway"]
        graph["roadsMatched"] = len(graph["roads"])
        code, output, report = self.check(snapshot)
        self.assertEqual(code, 2)
        row = self.segment(report, "L2#1")
        self.assertEqual((row["phase"], row["status"], row["road_refs"]), (1, "MISSING", []))
        self.assertFalse(row.get("candidate_refs"))
        self.assertGreater(report["road_readback"]["counts"]["MISSING"], 0)
        self.assertIn("ROAD_PHASE_INCOMPLETE", output)
        self.assertEqual(report["batches"][0]["can_send"], 0)

    def test_an_approved_replacement_is_named_in_the_compact_output(self):
        original = next(step for step in pe._plan_steps(sample(), 1) if step["op_id"] == "L3#1")
        start, _, end = pe._path(original)
        change = work("RW1", "replace", seg("Small Road", start, end, y=[100, 100]), phase=2, prefab="Medium Road")
        self.prepare(roadworks=[change])
        snapshot = self.taken(1)
        actual = self.road(snapshot["road_graph"]["roads"], "L3#1")
        actual["prefab"] = "Medium Road"
        code, output, report = self.check(snapshot)
        self.assertEqual(code, 0, report["problems"])
        row = self.segment(report, "L3#1")
        self.assertEqual((row["phase"], row["status"], row["reason"], row["road_refs"]),
                         (1, "BUILT", "APPROVED_REPLACEMENT", [actual["road"]]))
        self.assertIn("换型、复接等已证 1 段，包括 第 1 期 L3#1（APPROVED_REPLACEMENT）", output)
