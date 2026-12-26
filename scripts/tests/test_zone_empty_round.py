"""空批不等放量条件，仍按原道路和格网证据决定每一框。只用离线假桥。"""
from __future__ import annotations

import json
from unittest.mock import patch

import test_zone_release as fixtures


class EmptyRoundTests(fixtures.ZoneCase):
    def test_no_placeable_cells_does_not_delay_an_independent_batch(self):
        self.build_city(frames=2)
        self.zone_list(["A000"], ["A001"])
        rect = next(s["expect"]["rect"] for s in self.order(1)["steps"] if s["op_id"] == "A000")
        self.city.cells = [cell for cell in self.city.cells if not fixtures.pe._inside(cell[0], cell[1], rect)]
        gates, layouts = [], []
        wait_gate = fixtures.zr.ZoneRelease.wait_gate
        same_layout = fixtures.zr.ZoneRelease.same_layout

        def observe_gate(job, batch):
            gates.append(batch)
            return wait_gate(job, batch)

        def observe_layout(job):
            layouts.append(job.state["timing"][-1]["batch"])
            return same_layout(job)

        with (
            patch.object(fixtures.zr.ZoneRelease, "wait_gate", observe_gate),
            patch.object(fixtures.zr.ZoneRelease, "same_layout", observe_layout),
        ):
            result = self.release()

        rows = self.frame_rows()
        self.assertEqual(result["code"], "LIST_PARTIAL", result)
        self.assertEqual((rows["A000"]["code"], rows["A000"]["sends"]), ("NOTHING_GENERATED", 0))
        self.assertEqual((rows["A001"]["state"], rows["A001"]["sends"]), ("已划", 1))
        self.assertEqual(gates, ["b2"])
        self.assertIn("b1", layouts)
        self.assertFalse(self.lock_path.exists())

    def test_missing_earlier_road_blocks_dependent_frame_without_waiting(self):
        self.build_city(frames=1)
        self.zone_list(["Z3"])
        step = next(s for s in self.order(1)["steps"] if s["op_id"] == "L2#1")
        start, _, end = fixtures.pe._path(step)
        [road] = [road for road in self.city.nets if tuple((road[k]["x"], road[k]["z"]) for k in ("start", "end")) == (start, end)]
        self.city.nets.remove(road)
        self.raw.write_text(json.dumps(self.taken(1)), encoding="utf-8")

        with patch.object(fixtures.zr.ZoneRelease, "wait_gate", autospec=True) as wait_gate:
            result = self.release()

        row = self.frame_rows()["Z3"]
        self.assertEqual(result["code"], "NOTHING_TO_SEND", result)
        self.assertEqual((row["code"], row["sends"]), ("EARLIER_PHASE_INCOMPLETE", 0))
        self.assertEqual(self.zoned(), [])
        wait_gate.assert_not_called()
        self.assertFalse(self.lock_path.exists())
