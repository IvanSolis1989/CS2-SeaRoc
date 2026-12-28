"""旧桥停手明细只在已读证据能定位到工步时判相关。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import operation_faults


def entity(index: int, version: int = 1) -> dict:
    return {"index": index, "version": version}


def place(index: int, version: int, x: float, z: float) -> dict:
    return {"kind": "road", "entity": entity(index, version), "position": {"x": x, "z": z}}


def deadlock(*locations: dict) -> dict:
    return {"vehiclesInLoop": 2, "vehiclesQueued": 3, "locations": list(locations)}


def notification(icon: str, *, target: dict | None, x: float, z: float) -> dict:
    return {"type": icon, "priority": 1, "target": target, "location": {"x": x, "y": 100, "z": z}}


def road(index: int, z: float, start: float = 6760, end: float = 6920, y: float = 400) -> dict:
    return {"road": entity(index), "prefab": "Small Road", "partOfBuilding": False,
            "start": {"x": start, "y": y, "z": z}, "end": {"x": end, "y": y, "z": z},
            "controls": [start + (end - start) / 3, y, z, start + 2 * (end - start) / 3, y, z]}


class OperationFaultTests(unittest.TestCase):
    def test_deadlock_matches_current_dependency_and_retains_original_loop(self):
        elsewhere = deadlock(place(35, 1, 10, 20))
        stale = deadlock(place(66, 2, 10, 20))
        access = place(66, 3, 10, 20)
        actual = deadlock(place(71, 2, 55, 90), access)
        reading = {"deadlocks": 29, "deadlock_items": [elsewhere, stale, actual]}
        step = {"expect": {"kind": "building", "at": [10, 20]}}
        self.assertEqual(operation_faults.related(reading, step, road_ids={(66, 3)}), [
            {"kind": "deadlocks", "matched_by": "entity", "item": actual, "location": access},
        ])

    def test_existing_zoning_rect_matches_inclusive_real_locations(self):
        near = {"position": {"x": 10, "z": -15}}
        outside = deadlock(place(18, 1, 9, -15))
        loop = deadlock(near, place(20, 1, 12, -30))
        step = {"expect": {"kind": "zone", "rect": [50, -15, 10, -40]}}
        self.assertEqual(operation_faults.related({"deadlocks": 2, "deadlock_items": [outside, loop]}, step), [
            {"kind": "deadlocks", "matched_by": "rect", "item": loop, "location": near},
        ])

    def test_outages_use_each_original_type_and_version(self):
        step = {"expect": {"kind": "building", "at": [30, -80]}}
        group = {}
        expected = []
        for n, (key, icon) in enumerate(operation_faults.OUTAGE_ICONS.items(), 1):
            actual = notification(icon, target=entity(n, 3), x=31, z=-80)
            group[key] = [notification(icon, target=entity(n, 2), x=30, z=-80), actual]
            expected.append({"kind": key, "matched_by": "entity", "item": actual})
        group["no_water"].append(notification("Not Enough Groundwater Notification", target=entity(1, 3), x=30, z=-80))
        self.assertEqual(operation_faults.related({"outage_targets": group}, step,
                                                  road_ids=[entity(n, 3) for n in range(1, 4)]), expected)

    def test_partial_outage_rows_are_positive_evidence_without_zeroing_others(self):
        local = notification("Water Notification", target=None, x=50, z=-40)
        remote = notification("Sewage Notification", target=entity(23), x=80, z=-40)
        reading = {"no_water": None, "no_power": 16, "sewage_backup": None, "deadlocks": 24,
                   "deadlock_items": [], "outage_targets": {"no_water": [local], "sewage_backup": [remote]}}
        original = deepcopy(reading)
        step = {"expect": {"kind": "zone", "rect": [10, -40, 50, -15]}}
        self.assertEqual(operation_faults.related(reading, step), [
            {"kind": "no_water", "matched_by": "rect", "item": local},
        ])
        self.assertEqual(reading, original)

    def test_no_relevance_is_invented_from_counts_bad_coordinates_or_partial_ids(self):
        reading = {"deadlocks": 1, "deadlock_items": [deadlock({"entity": {"index": 7}, "position": {"x": False, "z": 1}})],
                   "no_water": 1, "no_power": None, "sewage_backup": 9,
                   "outage_targets": {"no_water": [notification("Water Notification", target=entity(7), x=float("nan"), z=2)]}}
        step = {"expect": {"kind": "zone", "rect": [0, 0, 5, 5]}}
        self.assertEqual(operation_faults.related(reading, step, road_ids=[7, (7, True), {"index": 7}]), [])
        self.assertIsNone(reading["no_power"])
        self.assertEqual(reading["sewage_backup"], 9)


class FrontageTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"prefabs": {"Small Road": {"network": {"width": 16}}}}
        self.step = {"op_id": "Z3b-X5A-1-b1", "expect": {"kind": "zone", "rect": [6768, 584, 6928, 632]}}
        self.snapshot = {"terrain": {"resolution": 1, "cellSize": 16000, "worldMin": -8000,
                                     "heights": [400]}, "road_graph": {"roads": []}}

    def test_native_half_width_reaches_zone_edge_and_remote_parallel_does_not(self):
        self.snapshot["road_graph"]["roads"] = [road(26, 568), road(256810, 576, 6920, 7080), road(256644, 576)]
        frontage = operation_faults.frontage_ids(self.snapshot, [self.step], self.plan)
        self.assertEqual(frontage, {self.step["op_id"]: [entity(256644), entity(256810)]})
        remote = deadlock(place(26, 1, 6800, 568))
        local = deadlock(place(256644, 1, 6800, 576))
        observed = {"deadlocks": 2, "deadlock_items": [remote, local]}
        matches = operation_faults.related(observed, self.step, road_ids=frontage[self.step["op_id"]])
        self.assertEqual([hit["item"] for hit in matches], [local])

    def test_no_frontage_from_corner_only_touch_bridge_wrong_layer_or_missing_native_fields(self):
        self.snapshot["road_graph"]["roads"] = [
            road(1, 576, 6600, 6768), road(2, 576, y=420),
            {**road(3, 576), "partOfBuilding": True},
            {**road(4, 576), "prefab": "Unknown Road"},
            {**road(5, 576), "controls": None},
            {**road(6, 576), "road": {"index": 6}},
        ]
        self.assertEqual(operation_faults.frontage_ids(self.snapshot, [self.step], self.plan), {})
        self.snapshot["road_graph"]["roads"] = [road(7, 576)]
        del self.snapshot["terrain"]
        self.assertEqual(operation_faults.frontage_ids(self.snapshot, [self.step], self.plan), {})


if __name__ == "__main__":
    unittest.main()
