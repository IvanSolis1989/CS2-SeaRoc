"""正式离线清单检查按原生逐格和同帧全城汇总两份读数校验每框。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
from unittest.mock import patch

from test_zone_release import ZoneCase, bc, check_table, zr


def blocks(cells: list[list[int]]) -> dict:
    zones = ["Commercial Low", "Residential Low", "<index 321>"]
    zoned = [cell for cell in cells if cell[2] != -1]
    summary = {}
    for i, name in enumerate(zones):
        matches = [cell for cell in zoned if cell[2] == i]
        occupied = sum(cell[3] for cell in matches)
        if matches:
            summary[name] = {"cells": len(matches), "occupied": occupied, "empty": len(matches) - occupied}
    return {"zoning_cells": {"cellSize": 8, "zones": zones, "count": len(cells), "cells": cells},
            "zoning": {"scope": "whole city", "zonableCells": len(cells), "zonedCells": len(zoned), "byZone": summary}}


class ZoneSnapshotCellTests(ZoneCase):
    def prepare(self, cells: list[list[int]], count: int = 4, **plan_fields) -> dict:
        self.build_city(frames=count, **plan_fields)
        self.approve(synthetic=False)
        self.zones = self.zone_list(self.frames_of(count))
        snapshot = self.taken(1)
        for block in ("traffic", "vehicles", "notifications"):
            snapshot[block] = self.city.get(f"/city/{block}", {})
        state = snapshot["state"]
        frame = state["simulation"]["frameIndex"]
        session = {"sessionGuid": "sample-session", "loadGeneration": 4, "editsSinceCheckpoint": 2,
                   "instigatorGuid": "sample-load", "loadedFrameIndex": 0}
        state.update(cityLoaded=True, isLoading=False, session=session.copy())
        state["simulation"]["paused"] = True
        snapshot.update(source="cs2mcp-bridge", collector="capture_snapshot.py", synthetic=False,
                        coverage={"scope": "full", "complete": True, "problems": [], "start_frame": frame, "end_frame": frame,
                                  "start_paused": True, "end_paused": True, "session_start": session.copy(), "session_end": session.copy()},
                        **blocks(cells))
        return snapshot

    def check_snapshot(self, snapshot: dict) -> dict:
        self.raw.write_text(json.dumps(snapshot), encoding="utf-8")
        self.add_snapshot_verdicts(snapshot)
        job = self.job(self.zones)
        with patch.object(job.bridge, "read", side_effect=AssertionError("offline check called bridge")), \
                patch.object(job, "saved_cells", side_effect=AssertionError("embedded cells fell back to cache")):
            out = job.check(self.raw)
        self.assertEqual(out["snapshot_id"], check_table.snapshot_id(snapshot))
        self.assertFalse(self.lock_path.exists())
        return out

    def test_complete_snapshot_reports_placed_missing_partial_and_no_frontage(self):
        snapshot = self.prepare([[10, 10, 0, 1], [10, 10, 0, 1], [50, 10, -1, 0], [90, 10, 1, 0], [98, 10, -1, 0]])
        job = self.job(self.zones)
        before = {path: path.read_bytes() for path in job.orders.glob("*.json")}
        out = self.check_snapshot(snapshot)
        result = out["zone_readback"]
        self.assertEqual(result["source"], "snapshot.zoning_cells")
        self.assertIsNone(result["error"])
        self.assertEqual(result["counts"], {"BUILT": 1, "MISSING": 1, "PARTIAL": 1, "UNKNOWN": 1})
        self.assertEqual((result["verifiable_frames"], result["total_frames"]), (3, 4))
        self.assertEqual([row["op_id"] for row in result["frames"]], self.frames_of(4))
        self.assertEqual(result["frames"][0]["cells"]["visible_locations"], 1)
        self.assertEqual((result["frames"][3]["reason"], result["frames"][3]["cells"]), ("NO_STREET_FRONTAGE_CELLS", None))
        self.assertNotIn("CELLS_UNREAD", [row["code"] for row in out["problems"]])
        self.assertIn("ZONE_CELLS_UNVERIFIED", [row["code"] for row in out["problems"]])
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse((job.home / "state.json").exists())
        self.assertFalse((job.shared / "cells.json").exists())

    def test_snapshot_readback_excludes_partially_occupied_frame_from_completed_and_sendable(self):
        snapshot = self.prepare([[10, 10, 0, 0], [18, 10, 1, 1]], count=1)
        job = self.job(self.zones)
        order_path = job.order_path(1)
        before = order_path.read_bytes()
        out = self.check_snapshot(snapshot)
        readback = out["zone_readback"]
        self.assertEqual(readback["counts"], {"BUILT": 0, "MISSING": 0, "PARTIAL": 1, "UNKNOWN": 0})
        frame, = readback["frames"]
        self.assertEqual((frame["status"], frame["reason"], frame["needs_reconciliation"]),
                         ("PARTIAL", "TARGET_AND_OTHER_OCCUPIED", True))
        self.assertEqual((frame["cells"]["target"], frame["cells"]["other_occupied"]), (1, 1))
        self.assertEqual(out["batches"][0]["can_send"], 0)
        self.assertIn("ZONE_OCCUPIED_PARTIAL", [note["code"] for note in out["problems"]])
        self.assertNotIn("ALREADY_ZONED", [note["code"] for note in out["problems"]])
        self.assertEqual(order_path.read_bytes(), before)

    def test_post_apply_readback_reports_non_target_occupied_without_retrying_or_rewriting_history(self):
        self.build_city(frames=2)
        zones = self.zone_list(["A000", "A001"])
        self.city.zone_names = ["Commercial Low", "Residential Low"]
        self.city.cells = [[10, 10, -1, 0], [18, 10, 1, 1]]

        def preserve_occupied_cell():
            # The fake bridge would apply to all cells. Native zoning keeps an occupied cell.
            self.city.cells[1][2] = 1

        self.city.after_zone = preserve_occupied_cell
        first = self.release(zones)
        self.assertEqual((first["code"], first["sends"], first["retries"]), ("LIST_PARTIAL", 1, 0), first)
        row, = first["zone_readback"]["frames"]
        self.assertEqual((row["op"], row["zone_readback"]["status"]), ("A000", "PARTIAL"))
        self.assertIn("已记账 1/2 框，其中 1 框未通过整框格面验收", first["reason"])
        self.assertIn("NOTHING_GENERATED 1 框", first["reason"])
        self.assertEqual(self.frame_rows()["A000"]["zone_readback"]["cells"]["other_occupied"], 1)
        self.assertIn("未通过整框格面验收（A000）", (self.dir / "city-log.md").read_text(encoding="utf-8"))
        step = next(step for step in self.order()["steps"] if step["op_id"] == "A000")
        self.assertEqual((step["state"], step["attempts"]), ("ok", 1))
        self.assertEqual(self.city.cells[1], [18, 10, 1, 1])
        again = self.release(zones)
        self.assertEqual((again["sends"], again["retries"], again["zone_readback"]["status"]), (0, 0, "PARTIAL"))
        self.assertEqual(next(s for s in self.order()["steps"] if s["op_id"] == "A000"), step)

    def test_occupied_other_zone_at_rounded_boundary_is_unverified_and_never_resent(self):
        zone = {"id": "A000", "phase": 1, "zone": "Commercial Low", "density": "low", "rect": [0, 0, 24, 16]}
        cells = [[10, 10, 0, 0], [4, 10, 1, 1]]
        snapshot = self.prepare(cells, count=1, zones=[zone])
        out = self.check_snapshot(snapshot)
        row, = out["zone_readback"]["frames"]
        self.assertEqual((row["status"], row["reason"], row["cells"]["boundary_other_occupied"]),
                         ("UNKNOWN", "ROUNDED_RECT_BOUNDARY", 1))
        self.assertEqual((out["zone_readback"]["counts"]["BUILT"], out["batches"][0]["can_send"]), (0, 0))
        self.assertEqual([note["ops"] for note in out["problems"] if note["code"] == "ZONE_CELLS_UNVERIFIED"], [["A000"]])

        # Use the normal mocked game path independently from the offline snapshot artifact.
        self.build_city(frames=1, zones=[zone])
        self.city.zone_names = ["Commercial Low", "Residential Low"]
        self.city.cells = copy.deepcopy(cells)
        run = self.release(self.zones)
        self.assertEqual((run["code"], run["sends"], run["retries"]), ("LIST_DONE", 0, 0), run)
        self.assertEqual(run["zone_readback"]["status"], "UNKNOWN")
        self.assertIn("未通过整框格面验收", run["reason"])
        self.assertEqual(self.city.cells, cells)

    def test_invalid_embedded_cells_do_not_fall_back_to_cache(self):
        good = self.prepare([[10, 10, 0, 0], [50, 10, -1, 0]], count=2)
        for name, change in (
                ("different load", lambda snap: snap["coverage"]["session_end"].update(loadGeneration=5)),
                ("different edit count", lambda snap: snap["coverage"]["session_end"].update(editsSinceCheckpoint=3)),
                ("different frame", lambda snap: snap["coverage"].update(end_frame=snap["coverage"]["end_frame"] + 1)),
                ("unproven full capture", lambda snap: snap["coverage"].update(complete=False)),
                ("wrong unit", lambda snap: snap["zoning_cells"].update(cellSize=1)),
                ("null block", lambda snap: snap.update(zoning_cells=None)),
                ("zoned only", lambda snap: snap["zoning_cells"].update(cells=[[10, 10, 0, 0]], count=1)),
                ("filtered summary", lambda snap: snap["zoning"].update(scope="radius 40 around (0,0)")),
                ("wrong per-zone counts", lambda snap: snap["zoning"]["byZone"]["Commercial Low"].update(occupied=1)),
                ("invalid row", lambda snap: snap["zoning_cells"]["cells"][1].__setitem__(2, 123)),
        ):
            with self.subTest(name=name):
                snapshot = copy.deepcopy(good)
                change(snapshot)
                out = self.check_snapshot(snapshot)
                self.assertEqual(out["batches"][0]["can_send"], 0)
                result = out["zone_readback"]
                self.assertEqual((result["verifiable_frames"], result["counts"]["UNKNOWN"]), (0, 2))
                self.assertTrue(result["error"])
                self.assertIn("CELLS_UNREAD", [row["code"] for row in out["problems"]])

    def test_unresolved_cell_and_conflicting_position_only_affect_their_frames(self):
        snapshot = self.prepare([[10, 10, 2, 0], [50, 10, 1, 0], [50, 10, -1, 0], [90, 10, 1, 0], [124, 10, 0, 0]])
        checked = self.check_snapshot(snapshot)["zone_readback"]
        self.assertEqual([row["reason"] for row in checked["frames"]],
                         ["ZONE_TYPE_UNRESOLVED", "CONFLICTING_CELL_POSITION", "TARGET_ZONED", "ROUNDED_RECT_BOUNDARY"])

    def test_rounded_boundary_only_blocks_if_it_can_change_classification(self):
        snapshot = self.prepare([[4, 10, -1, 0], [10, 10, -1, 0],     # A000 必缺
                                 [44, 10, 1, 0], [50, 10, 1, 0],     # A001 已划
                                 [84, 10, 1, 0], [90, 10, -1, 0],    # A002 可能部分已划
                                 [124, 10, -1, 0], [130, 10, 0, 0]]) # A003 可能还缺
        result = self.check_snapshot(snapshot)["zone_readback"]
        self.assertEqual([row["status"] for row in result["frames"]], ["MISSING", "BUILT", "UNKNOWN", "UNKNOWN"])
        self.assertEqual([row["reason"] for row in result["frames"][2:]], ["ROUNDED_RECT_BOUNDARY"] * 2)
        self.assertEqual(result["frames"][0]["cells"]["boundary_locations"], 1)

    def test_older_revision_cannot_admit_frames_after_newer_list_state(self):
        snapshot = self.prepare([[10, 10, -1, 0]], count=1)
        state = self.job(self.zones).home / "state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{"revision":2}', encoding="utf-8")
        checked = self.check_snapshot(snapshot)
        self.assertEqual(checked["batches"][0]["can_send"], 0)
        self.assertIn("SNAPSHOT_STALE", [row["code"] for row in checked["problems"]])
        cells = checked["zone_readback"]
        self.assertFalse(cells["same_frame_verified"])
        self.assertEqual(cells["frames"][0]["reason"], "SNAPSHOT_CELLS_STALE")
        self.assertEqual(state.read_text(encoding="utf-8"), '{"revision":2}')

    def test_completed_orders_conflicting_with_snapshot_require_reconciliation(self):
        snapshot = self.prepare([[10, 10, -1, 0], [50, 10, 1, 0], [58, 10, -1, 0]], count=3)
        job = self.job(self.zones)
        order = self.order()
        for step in order["steps"]:
            if step["op_id"] in self.frames_of(3):
                step["state"] = "ok"
        self.assertEqual(sum(step["state"] == "ok" for step in order["steps"] if step["op_id"] in self.frames_of(3)), 3)
        path = job.order_path(1)
        path.write_text(json.dumps(order), encoding="utf-8")
        original = path.read_bytes()
        checked = self.check_snapshot(snapshot)
        self.assertEqual(checked["batches"][0]["can_send"], 0)
        self.assertEqual(path.read_bytes(), original)
        reconcile = next(row for row in checked["problems"] if row["code"] == "ZONE_RECONCILE_REQUIRED")
        self.assertEqual(reconcile["ops"], self.frames_of(3))
        frames = checked["zone_readback"]["frames"]
        self.assertEqual([row["status"] for row in frames], ["MISSING", "PARTIAL", "UNKNOWN"])
        self.assertTrue(all(row["needs_reconciliation"] and row["order_state"] == "ok" for row in frames))

    def test_later_completed_dezone_uses_plan_and_snapshot_not_live_bridge(self):
        snapshot = self.prepare([[10, 10, -1, 0], [50, 10, -1, 0]], count=2,
                                dezones=[{"id": "RemoveA000", "phase": 2, "rect": [0, 0, 40, 40], "from": ["Commercial Low"]}])
        job = self.job(self.zones)
        order = self.order(2)
        step = next(step for step in order["steps"] if step["expect"]["kind"] == "dezone")
        frame = snapshot["state"]["simulation"]["frameIndex"]
        step["state"] = "ok"
        order["synthetic"] = False
        path = job.order_path(2)
        for sent, reason in ((frame, "LATER_DEZONE_IN_EFFECT"), (frame + 1, "TARGET_ABSENT_ON_VISIBLE_CELLS")):
            with self.subTest(sent=sent):
                step["result"].update(sent_frame=sent, sent_revision=1)
                path.write_text(json.dumps(order), encoding="utf-8")
                before = path.read_bytes()
                out = self.check_snapshot(snapshot)
                observed = out["zone_readback"]["frames"]
                self.assertEqual([row["reason"] for row in observed], [reason, "TARGET_ABSENT_ON_VISIBLE_CELLS"])
                self.assertEqual(path.read_bytes(), before)
        step["result"]["sent_frame"] = frame
        path.write_text(json.dumps(order), encoding="utf-8")
        snapshot.update(**blocks([[10, 10, 0, 0], [18, 10, -1, 0], [50, 10, -1, 0]]))
        observed = self.check_snapshot(snapshot)["zone_readback"]["frames"]
        self.assertEqual(observed[0]["status"], "PARTIAL")
        self.assertEqual(observed[0]["cells"]["excluded_by_dezone"], 0)

    def test_incomplete_later_dezone_receipt_blocks_only_overlapping_frame(self):
        snapshot = self.prepare([[10, 10, -1, 0], [50, 10, -1, 0]], count=2,
                                dezones=[{"id": "RemoveA000", "phase": 2, "rect": [0, 0, 40, 40], "from": ["Commercial Low"]}])
        job = self.job(self.zones)
        order = self.order(2)
        order["synthetic"] = False
        step = next(step for step in order["steps"] if step["expect"]["kind"] == "dezone")
        frame = snapshot["state"]["simulation"]["frameIndex"]
        path = job.order_path(2)
        for state, result in (("pending", {}), ("unknown", {"sent_frame": frame, "sent_revision": 1}),
                              ("ok", {"sent_frame": frame}), ("ok", {"sent_frame": frame, "sent_revision": 2}),
                              ("ok", {"sent_frame": None, "sent_revision": 1})):
            with self.subTest(state=state, result=result):
                step.update(state=state, was_sent=True, result=result)
                path.write_text(json.dumps(order), encoding="utf-8")
                before = path.read_bytes()
                out = self.check_snapshot(snapshot)
                affected, neighbour = out["zone_readback"]["frames"]
                self.assertEqual(affected["status"], "UNKNOWN")
                self.assertTrue(affected["needs_reconciliation"])
                reconciliation = next(row for row in out["problems"] if row["code"] == "LATER_DEZONE_RECONCILE_REQUIRED")
                reason = "LATER_DEZONE_UNVERIFIED" if "sent_frame" in result and result["sent_frame"] is None else "LATER_DEZONE_RECEIPT_UNVERIFIED"
                self.assertEqual(affected["reason"], reason)
                self.assertEqual(reconciliation["ops"], ["A000"])
                self.assertEqual(neighbour["status"], "MISSING")
                self.assertEqual(path.read_bytes(), before)

    def test_legacy_cache_is_never_labeled_same_frame_proof(self):
        snapshot = self.prepare([[10, 10, -1, 0]], count=1)
        cells = snapshot.pop("zoning_cells")
        self.raw.write_text(json.dumps(snapshot), encoding="utf-8")
        job = self.job(self.zones)
        cache = job.shared / "cells.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({**cells, "save_id": snapshot["save_id"], "synthetic": False,
                                     "frame": snapshot["state"]["simulation"]["frameIndex"]}), encoding="utf-8")
        result = job.check(self.raw)["zone_readback"]
        self.assertEqual(result["source"], "shared/cells.json")
        self.assertFalse(result["same_frame_verified"])
        self.assertEqual(result["verifiable_frames"], 0)
        self.assertEqual(result["frames"][0]["reason"], "LEGACY_CACHE_NOT_SAME_CAPTURE")

    def test_fully_read_cells_do_not_admit_blocked_traffic(self):
        snapshot = self.prepare([[10, 10, -1, 0]], count=1)
        self.city.driving = 5000
        snapshot["vehicles"] = self.city.get("/city/vehicles", {})
        self.raw.write_text(json.dumps(snapshot), encoding="utf-8")
        self.add_snapshot_verdicts(snapshot)
        job = self.job(self.zones)
        with patch.object(zr.ZoneRelease, "look_live", side_effect=AssertionError("offline CLI called bridge")), \
                contextlib.redirect_stdout(output := io.StringIO()):
            code = bc.main(["check", "--plan", str(self.plan_path), "--approval", str(job.approval_path),
                            "--zones", str(self.zones), "--snapshot", str(self.raw)])
        checked = json.loads((job.home / "check.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 2)
        self.assertIn("快照逐格可核 1/1", output.getvalue())
        self.assertEqual(checked["zone_readback"]["counts"]["MISSING"], 1)
        self.assertIn("RELEASE_WAIT", [row["code"] for row in checked["problems"]])
        self.assertEqual(checked["batches"][0]["can_send"], 0)
