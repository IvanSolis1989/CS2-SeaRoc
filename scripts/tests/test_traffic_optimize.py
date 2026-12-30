from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import traffic_optimize as opt


class TrafficOptimizerTest(unittest.TestCase):
    def setUp(self):
        self.before, self.design = opt.demo_inputs()

    def by_id(self, result, name="J-A"):
        return next(row for row in result["intersections"] if row["id"] == name)

    def after(self):
        data = deepcopy(self.before)
        sample = data["samples"][0]
        sample.update(frame_index=sample["frame_index"] + 100, game_datetime="2032-01-07 12:15")
        return data

    def test_demo_serves_protected_left_pedestrians_and_progression(self):
        result = opt.optimize(self.before, self.design)
        row = self.by_id(result)
        self.assertEqual(80, row["timing"]["cycle_s"])
        self.assertAlmostEqual(0.77576, row["timing"]["max_modelled_vc"])
        self.assertEqual({"NS", "SN", "EW", "WE", "NE", "walkN"}, {
            movement for phase in row["phases"] for movement in phase["serves"]})
        self.assertEqual(["NE"], next(phase["serves"] for phase in row["phases"]
                                      if phase["class"] == "PROTECTED_LEFT"))
        self.assertEqual(["walkN"], next(phase["serves"] for phase in row["phases"]
                                         if phase["class"] == "PEDESTRIAN"))
        self.assertEqual(sum(p["green_s"] + p["clearance_s"] for p in row["phases"]), 80)
        self.assertEqual("J-C", result["intersections"][0]["id"])
        self.assertEqual("DOWNSTREAM_OR_JUNCTION_BLOCKED", result["intersections"][0]["status"])
        self.assertIn("CLEAR_DOWNSTREAM_SPILLBACK_BEFORE_ADDING_GREEN",
                      [action["code"] for action in result["intersections"][0]["diagnosis"]["actions"]])
        corridor = result["corridors"][0]
        self.assertEqual(20, corridor["bandwidth_s"])
        self.assertEqual(22.5, corridor["stops"][1]["offset_s"])
        self.assertFalse(result["dispatch"]["applied"])

    def test_model_conflicts_exclude_same_phase(self):
        row = self.by_id(opt.optimize(self.before, self.design))
        conflicts = {frozenset(item["movements"]) for item in row["conflicts"]}
        self.assertIn(frozenset(("NS", "EW")), conflicts)
        self.assertTrue(all(
            not any(conflict <= set(phase["serves"]) for conflict in conflicts)
            for phase in row["phases"]))

    def test_missing_geometry_and_unknown_lane_demand_stay_unknown(self):
        moves = self.design["intersections"][0]["movements"]
        del moves[0]["path"]
        row = self.by_id(opt.optimize(self.before, self.design))
        self.assertIn("complete lane and pedestrian geometry", row["timing"]["missing"])
        self.assertEqual([], row["phases"])
        moves[0]["path"] = [[-1, 5], [-1, -5]]
        moves[0]["demand_vph"] = None
        row = self.by_id(opt.optimize(self.before, self.design))
        self.assertIn("NS.demand_vph", row["timing"]["missing"])
        self.assertNotIn("max_modelled_vc", row["timing"])

    def test_segment_proxy_does_not_supply_inbound_or_queue(self):
        self.before["basis"] = "segment"
        row = self.by_id(opt.optimize(self.before))
        self.assertIsNone(row["approaches"][0]["queue_m"])
        self.assertIsNone(row["approaches"][0]["inbound_index"])
        self.assertIsNotNone(row["approaches"][0]["display_index"])

    def test_same_name_does_not_bind_different_load_or_road_revision(self):
        self.design["intersections"][0]["load_generation"] = 2
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", self.by_id(opt.optimize(self.before, self.design))["status"])
        self.design["intersections"][0]["load_generation"] = 1
        self.design["intersections"][0]["approaches"][0]["road"] = "10:2"
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", self.by_id(opt.optimize(self.before, self.design))["status"])

    def test_qualified_review_does_not_guess_generation_or_unwrap_wrong_entity(self):
        del self.before["session_guid"]
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", self.by_id(opt.optimize(self.before, self.design))["status"])
        self.before["junctions"][0]["node"] = {"index": 1}
        with self.assertRaisesRegex(ValueError, "entity"):
            opt.optimize(self.before)

    def test_high_demand_does_not_claim_green_wave(self):
        for movement in self.design["intersections"][0]["movements"]:
            if movement["kind"] == "vehicle":
                movement["demand_vph"] = 1100
        result = opt.optimize(self.before, self.design)
        self.assertEqual("MODELLED_OVERSATURATION", self.by_id(result)["status"])
        self.assertGreater(self.by_id(result)["timing"]["max_modelled_vc"], 1)
        self.assertIsNone(result["corridors"][0]["bandwidth_s"])

    def test_wrong_road_or_missing_measurement_never_invents_progression(self):
        self.design["corridors"][0]["stops"][1]["road_from_previous"] = "12:2"
        self.assertEqual("UNOBSERVABLE_MANUAL_CHECK", opt.optimize(self.before, self.design)["corridors"][0]["status"])

    def test_corridor_solves_common_cycle_when_available(self):
        del self.design["intersections"][0]["cycle_s"]
        result = opt.optimize(self.before, self.design)
        self.assertEqual(80, self.by_id(result)["timing"]["cycle_s"])
        self.assertEqual("MODELLED_ONE_DIRECTION", result["corridors"][0]["status"])

    def test_shared_junction_corridor_offsets_cannot_disagree(self):
        contradictory = deepcopy(self.design["corridors"][0])
        contradictory.update(id="contradictory")
        contradictory["stops"][1]["travel_s"] = 30.0
        self.design["corridors"].append(contradictory)
        result = opt.optimize(self.before, self.design)
        self.assertEqual(["INCOMPATIBLE_SHARED_OFFSETS"] * 2, [row["status"] for row in result["corridors"]])
        self.assertTrue(all(row["bandwidth_s"] is None for row in result["corridors"]))

    def test_after_moving_with_incompatible_clock_or_identity_is_not_compared(self):
        after = self.after()
        after["samples"][0]["game_datetime"] = "2032-01-07 18:15"
        self.assertEqual("NOT_COMPARABLE", self.by_id(opt.optimize(self.before, after=after))["verification"]["status"])
        after["samples"][0]["game_datetime"] = "2032-01-07 12:15"
        after["save_id"] = "other"
        self.assertEqual("NOT_COMPARABLE", self.by_id(opt.optimize(self.before, after=after))["verification"]["status"])

    def test_no_change_improves_nothing_and_regression_cannot_be_averaged_away(self):
        after = self.after()
        self.assertEqual("NO_OBSERVED_IMPROVEMENT", self.by_id(
            opt.optimize(self.before, after=after))["verification"]["status"])
        rows = after["junctions"][0]["readings"][0]["approaches"]
        rows[0]["queue_m"] = 0
        rows[1]["queue_m"] += 1
        self.assertEqual("NO_VERIFIED_IMPROVEMENT", self.by_id(
            opt.optimize(self.before, after=after))["verification"]["status"])

    def test_post_improvement_is_unattributed_until_control_readback_matches(self):
        after = self.after()
        after["junctions"][0]["readings"][0]["approaches"][0]["queue_m"] = 0
        without = self.by_id(opt.optimize(self.before, self.design, after))
        self.assertEqual("OBSERVED_CHANGE_UNATTRIBUTED", without["verification"]["status"])
        readback = deepcopy(self.design["intersections"][0])
        readback.update(phases=without["phases"], source="export", observed_frame=after["samples"][0]["frame_index"])
        with_readback = self.by_id(opt.optimize(self.before, self.design, after, {"intersections": [readback]}))
        self.assertEqual("OBSERVED_IMPROVEMENT_AFTER_MATCHED_CONTROL", with_readback["verification"]["status"])
        readback["phases"][0]["green_s"] += 1
        mismatch = self.by_id(opt.optimize(self.before, self.design, after, {"intersections": [readback]}))
        self.assertEqual("OBSERVED_CHANGE_UNATTRIBUTED", mismatch["verification"]["status"])

    def test_native_option_generates_existing_plan_shape_only(self):
        draft = self.design["intersections"][0]
        draft.update(mods=[], at=[0, 0], native={"id": "control-1", "phase": 91, "mode": "lights"})
        result = opt.optimize(self.before, self.design)
        self.assertEqual({"junctions": [{"id": "control-1", "phase": 91, "at": [0, 0], "mode": "lights"}]},
                         result["dispatch"]["user_native_reference"])
        self.assertIsNone(result["dispatch"]["native_plan_fragment"])
        self.assertFalse(result["dispatch"]["applied"])
        draft["at"] = [100, 100]
        with self.assertRaisesRegex(ValueError, "same observed junction"):
            opt.optimize(self.before, self.design)

    def test_native_input_never_turns_blocked_or_missing_queue_into_recommendation(self):
        draft = self.design["intersections"][0]
        draft.update(mods=[], at=[0, 0], native={"id": "input-only", "phase": 91, "mode": "lights"})
        for queue in (None, 88):
            with self.subTest(queue=queue):
                self.before["junctions"][0]["readings"][0]["approaches"][0]["queue_m"] = queue
                result = opt.optimize(self.before, self.design)
                dispatch = result["dispatch"]
                self.assertEqual(["J-B"], [row["junction_id"] for row in dispatch["recommendations"]])
                self.assertEqual("input-only", dispatch["user_native_reference"]["junctions"][0]["id"])
                self.assertIsNone(dispatch["native_plan_fragment"])
                self.assertFalse(dispatch["applied"])

    def test_native_scene_requires_matching_design_and_does_not_fall_back_to_previous_sample(self):
        self.before["samples"][0]["native_traffic_scene"] = "host:terrain-1"
        row = self.by_id(opt.optimize(self.before, self.design))
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", row["status"])
        self.design["intersections"][0]["native_traffic_scene"] = "host:terrain-2"
        row = self.by_id(opt.optimize(self.before, self.design))
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", row["status"])
        self.design["intersections"][0]["native_traffic_scene"] = "host:terrain-1"
        report = opt.optimize(self.before, self.design)
        self.assertEqual("host:terrain-1", report["identity"]["native_traffic_scene"])
        self.assertEqual("MODELLED", self.by_id(report)["status"])
        later = self.after()["samples"][0]
        del later["native_traffic_scene"]
        current = deepcopy(self.before)
        current["samples"].append(later)
        for junction in current["junctions"]:
            junction["readings"].append({**junction["readings"][0], "sample": 1})
        self.design["intersections"][0]["observed_frame"] = later["frame_index"]
        row = self.by_id(opt.optimize(current, self.design))
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", row["status"])

    def test_restart_with_retained_identity_cannot_be_matched_to_old_frame_readback(self):
        self.before["samples"][0]["native_traffic_scene"] = "host:terrain-1"
        draft = self.design["intersections"][0]
        draft["native_traffic_scene"] = "host:terrain-1"
        after = self.after()
        after["samples"][0]["native_traffic_scene"] = "host:terrain-2"
        before = self.by_id(opt.optimize(self.before, self.design))
        readback = {**draft, "source": "export", "native_traffic_scene": "host:terrain-2",
                    "observed_frame": after["samples"][0]["frame_index"], "phases": before["phases"]}
        result = self.by_id(opt.optimize(self.before, self.design, after, {"intersections": [readback]}))
        self.assertEqual("NOT_COMPARABLE", result["verification"]["status"])
        self.assertEqual("TOPOLOGY_CHANGED_OR_UNBOUND", result["verification"]["control_readback"]["status"])

    def test_partial_export_preserves_native_reason_and_still_ranks_junction(self):
        evidence = {"id": "J-A", "node": "1:1", "status": "PARTIAL",
                    "missing": ["native pedestrian inventory"], "observed_lanes": 4}
        result = opt.optimize(self.before, {"input_evidence": [evidence]})
        row = self.by_id(result)
        self.assertEqual(evidence, row["input_evidence"])
        self.assertEqual("UNOBSERVABLE_MANUAL_CHECK", row["status"])
        self.assertEqual("J-C", result["intersections"][0]["id"])

    def test_watch_publishes_initial_pass_and_refreshes_on_later_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            before, after, out = [root / f"{key}.json" for key in ("before", "after", "out")]
            opt.dump_json(self.before, str(before))
            states = []

            def wait(_interval):
                data = json.loads(out.read_text(encoding="utf-8"))
                states.append(self.by_id(data)["verification"]["status"])
                if len(states) == 1:
                    second = self.after()
                    second["junctions"][0]["readings"][0]["approaches"][0]["queue_m"] = 0
                    opt.dump_json(second, str(after))
                else:
                    raise KeyboardInterrupt

            with patch.object(opt.time, "sleep", side_effect=wait):
                self.assertEqual(0, opt.main(["--review", str(before), "--after", str(after),
                                              "--watch", "--out", str(out)]))
            self.assertEqual(["POST_OBSERVATION_PENDING", "OBSERVED_CHANGE_UNATTRIBUTED"], states)

    def test_cli_demo_and_atomic_out(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.json"
            subprocess.run([sys.executable, str(SCRIPTS / "traffic_optimize.py"), "--demo",
                            "--out", str(path)], check=True)
            self.assertEqual(3, json.loads(path.read_text(encoding="utf-8"))["summary"]["junctions"])
            self.assertFalse(path.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
