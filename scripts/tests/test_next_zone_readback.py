"""只读区划验收和写后回读边界的合成桥回归。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan_executor as pe  # noqa: E402


def zone(key, rect, name="Industrial Manufacturing", kind="zone"):
    return {"op_id": key, "source": key, "expect": {"kind": kind, "rect": rect, "zone": name},
            "route": "/build/zone", "result": {}, "state": "ok"}


def order(*steps):
    return {"wo_id": "synthetic-zone-readback", "proposal_id": "no-such-plan",
            "phase": 1, "plan": "unused/plans/no-such-plan.json", "neighbours": [],
            "steps": list(steps), "orphaned": [], "unmet": [], "crossed": []}


def payload(cells, **metadata):
    return {"zones": ["Industrial Manufacturing", "Commercial Low"],
            "cellSize": 8, "cells": cells, "count": len(cells), **metadata}


class ReadOnlyBridge:
    def __init__(self, *replies):
        self.replies = replies
        self.calls = []

    def __call__(self, *, method, url, **unused):
        endpoint = urlsplit(url).path
        if method != "GET" or endpoint != "/city/zoning/cells":
            raise AssertionError((method, endpoint))
        reply = self.replies[min(len(self.calls), len(self.replies) - 1)]
        self.calls.append(endpoint)
        return {"status": 200, "body": json.dumps(reply)}


class ZoneReadbackTests(unittest.TestCase):
    def test_verify_counts_same_centre_records_keeps_margin_and_retirement(self):
        cells = [
            [-60, 4, 0, 0], [-60, 4, 1, 0], [-52, 4, 1, 1],
            [-51, 4, 0, 0], [4, 4, 0, 0], [12, 4, 1, 1],
            [20, 4, -1, 0], [28, 4, 0, 0], [36, 4, 1, 1],
            [68, 4, -1, 0],
        ]
        targets = [
            zone("mixed-same-centre", [-64, 0, -48, 8]),
            zone("occupied-other", [0, 0, 16, 8]),
            zone("retired", [16, 0, 24, 8]),
            zone("partial", [24, 0, 72, 8]),
            zone("fully-outside", [1000, 0, 1008, 8]),
        ]
        later = [{"expect": {"rect": [16, 4, 24, 12]}}]
        bridge = ReadOnlyBridge(payload(cells))
        with patch.object(pe._Site, "later_changes", side_effect=lambda kinds: later if kinds == ("dezone",) else []):
            baseline = pe._Site(pe._Bridge("snapshot-analyst", None, bridge), order(*targets))
            expected = {step["op_id"]: baseline.find(step) for step in targets}
        self.assertEqual(len(bridge.calls), 4)  # 判为划好的那一框，读数给下一框用一次
        bridge = ReadOnlyBridge(payload(cells))
        with patch.object(pe._Site, "later_changes", side_effect=lambda kinds: later if kinds == ("dezone",) else []):
            report = pe.verify(order(*targets), role="snapshot-analyst", transport=bridge, include_zone_sample_time=True)
        actual = {key: verdict for verdict in ("built", "missing", "deviated", "unverifiable") for key in report[verdict]}
        self.assertEqual(actual, expected)
        self.assertEqual(report["built"], ["occupied-other", "retired"])
        self.assertEqual(report["deviated"], ["mixed-same-centre", "partial"])
        self.assertEqual(report["missing"], ["fully-outside"])
        self.assertEqual(len(bridge.calls), 1)
        sample = report["zone_readback"]
        self.assertEqual((sample["status"], sample["count"], sample["native_count"]), ("observed", 10, 10))
        self.assertEqual(sample["scope"], "first_read_of_verify")
        self.assertIsNone(sample["native_frame"])
        self.assertFalse(sample["valid_after_write"])
        self.assertEqual(sample["steps"]["mixed-same-centre"],
                         {"cells": 3, "target": 1, "later_dezoned": 0, "occupied_other": 1,
                          "later_dezone_center_only": 0, "mismatched_unoccupied": 1})
        self.assertEqual(sample["steps"]["retired"]["later_dezoned"], 1)
        self.assertEqual(sample["steps"]["retired"]["later_dezone_center_only"], 1)
        self.assertEqual(sample["steps"]["retired"]["target"], 0)
        self.assertIn("received_at", sample)

    def test_incomplete_page_is_unverifiable_even_for_dezone_and_empty_box(self):
        a = zone("normal", [0, 0, 8, 8])
        b = zone("removal", [80, 0, 88, 8], kind="dezone")
        for fields in ({"count": 8}, {"truncated": True}, {"hasMore": True}, {"nextCursor": "2"}):
            with self.subTest(fields=fields), patch.object(pe.city_plan, "load_plan", return_value={}):
                bridge = ReadOnlyBridge({**payload([[4, 4, 0, 0]]), **fields})
                report = pe.verify(order(a, b), role="snapshot-analyst", transport=bridge)
                self.assertFalse(report["complete"])
                self.assertEqual(report["unverifiable"], ["normal", "removal"])
                self.assertEqual(report["recorded_ok_but_missing"], [])
                self.assertEqual(report["zone_readback"]["status"], "unverifiable")
                self.assertEqual(len(bridge.calls), 1)

    def test_complete_dezone_preserves_later_overlay_and_partial(self):
        plan = {"dezones": [{"phase": 1, "id": "removal"}],
                "zones": [{"phase": 2, "rect": [0, 0, 8, 8], "zone": "Commercial Low"}]}
        removal = zone("removal", [0, 0, 24, 8], kind="dezone")
        a = zone("normal", [0, 0, 8, 8], name="Commercial Low")
        bridge = ReadOnlyBridge(payload([[4, 4, 1, 0], [12, 4, -1, 0], [20, 4, 0, 0]]))
        with patch.object(pe.city_plan, "load_plan", return_value=plan):
            report = pe.verify(order(removal, a), role="snapshot-analyst", transport=bridge)
        self.assertEqual((report["built"], report["deviated"], report["partial"]), (["normal"], ["removal"], ["removal"]))
        self.assertFalse(report["complete"])
        self.assertEqual(len(bridge.calls), 1)

    def test_missing_native_count_leaves_even_matching_zones_unverifiable(self):
        reply = payload([[4, 4, 0, 0]])
        del reply["count"]
        bridge = ReadOnlyBridge(reply)
        report = pe.verify(order(zone("matching", [0, 0, 8, 8]), zone("empty", [80, 0, 88, 8])),
                           role="snapshot-analyst", transport=bridge)
        self.assertFalse(report["complete"])
        self.assertEqual(report["unverifiable"], ["matching", "empty"])
        self.assertEqual((report["built"], report["missing"]), ([], []))
        self.assertEqual(report["zone_readback"]["status"], "unverifiable")
        self.assertEqual(report["zone_readback"]["count"], 1)
        self.assertIsNone(report["zone_readback"]["native_count"])
        self.assertEqual(len(bridge.calls), 1)

    def test_execution_site_and_later_verify_read_new_grid(self):
        step = zone("park", [0, 0, 8, 8])
        steps = order(step)
        empty = payload([[4, 4, -1, 0]])
        painted = payload([[4, 4, 0, 0]])
        old_empty = {key: value for key, value in empty.items() if key != "count"}
        old_painted = {key: value for key, value in painted.items() if key != "count"}
        bridge = ReadOnlyBridge(old_empty, old_painted, empty, painted)
        execution_site = pe._Site(pe._Bridge("snapshot-analyst", None, bridge), steps)
        self.assertEqual(execution_site.find(step), "missing")
        self.assertEqual(execution_site.cells, old_empty)
        self.assertEqual(execution_site.find(step), "built")
        self.assertEqual(execution_site.cells, old_painted)
        self.assertEqual(pe.verify(steps, role="snapshot-analyst", transport=bridge)["missing"], ["park"])
        self.assertEqual(pe.verify(steps, role="snapshot-analyst", transport=bridge)["built"], ["park"])
        self.assertEqual(len(bridge.calls), 4)


if __name__ == "__main__":
    unittest.main()
