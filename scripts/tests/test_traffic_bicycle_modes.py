"""Shared car and bicycle lanes: Traffic cannot keep only the bicycle, and other bicycle paths must survive."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import traffic_execute as traffic
import traffic_rules as rules


JUNCTION = rules.REAL["r129"]["lanes"]["connection"]["data"]
REMOVE = {"kind": "connection", "fromEdge": "432619:1", "fromLane": 5, "toEdge": "432636:1", "toLane": 5, "enabled": False}


class BicycleConnectionTests(unittest.TestCase):
    def state(self, data, preview):
        body, expect = {"status": "OK", "data": data}, {"control": "lanes", "changes": REMOVE}
        return traffic.control_state(body, expect, preview={"data": preview} if preview else None)

    def test_removing_a_shared_movement_takes_the_bicycle_with_it_and_names_the_loss(self):
        planned = rules.plan(JUNCTION, REMOVE)
        self.assertEqual([{"edge": "432636:1", "lane": 5}], planned["bicycleMovementsRemoved"])
        after = rules.write(JUNCTION, REMOVE, planned)
        self.assertEqual(["missing", "built", "built"],
                         [self.state(JUNCTION, planned), self.state(after, planned), self.state(after, None)])

    def test_bicycle_only_row_is_never_read_as_a_removed_car_connection(self):
        legacy = rules.plan(JUNCTION, REMOVE, legacy_bicycle_row=True)
        after = rules.write(JUNCTION, REMOVE, legacy)
        self.assertIn(16384, [row["pathMethodMask"] for row in after["trafficSavedConnections"][0]["targets"]])
        self.assertEqual(["missing", "missing"], [self.state(after, legacy), self.state(after, None)])

    def test_losing_a_bicycle_path_of_another_lane_fails_the_write(self):
        planned = rules.plan(JUNCTION, REMOVE)
        after = rules.write(JUNCTION, REMOVE, planned)
        self.assertTrue(traffic.lane_verdict(JUNCTION, after, {"data": planned}, REMOVE)["passed"])
        lost = deepcopy(after)
        rules.exits(lost, ("432619:1", 4))[0]["pathMethodMask"] = rules.ROAD
        self.assertFalse(traffic.lane_verdict(JUNCTION, lost, {"data": planned}, REMOVE)["passed"])

    def test_split_rows_of_one_exit_are_merged_only_when_their_modes_do_not_overlap(self):
        data = deepcopy(JUNCTION)
        row = rules.exits(data, ("432619:1", 4))[0]
        row["pathMethodMask"] = rules.ROAD
        data["connections"].append({**row, "pathMethodMask": rules.BICYCLE, "laneEntity": "999999:1"})
        self.assertEqual(traffic.lane_reading(JUNCTION), traffic.lane_reading(data))
        data["connections"][-1]["pathMethodMask"] = rules.SHARED
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            traffic.lane_reading(data)


if __name__ == "__main__":
    unittest.main()
