import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import junction_review
import traffic_inputs as inputs
import traffic_optimize as optimizer
from test_junction_review import FakeBridge, SITE


SESSION = "1e04ef4c-bb74-469b-a11f-1e4cefe43619"
SCENE = "fc13438504284173a4d610c07a56a81a.4"


def replay():
    roads = [("17:2", 0), ("22:1", 90), ("5:7", 180)]
    sample = {"run_id": "readback", "network": "fingerprint", "frame_index": 50000,
              "sampled_at": "2026-12-28T10:15:00+09:00", "game_datetime": "2032-01-07 10:15",
              "scene": {"frame": 50000, "city_loaded": True, "loading": False,
                        "identity": {"loadGeneration": 2, "sessionGuid": SESSION,
                                     "nextTrafficScene": SCENE}}}
    junction = {"intersection_id": "J-S", "node": {"index": 10, "version": 4},
                "position": {"x": 100, "y": 0, "z": 100}, "traffic_lights": True, "roundabout": False,
                "readings": [{"sample": 0, "jam_icon": False, "deadlock": False,
                              "node_flow_by_period": [80, 80, 80, 80], "approaches": [
                                  {"road": road, "bearing_degrees": bearing, "length_m": 100, "volume": 50,
                                   "side": "stub", "prefab": "Medium Road", "queue_m": 10,
                                   "flow_by_period": [85] * 4, "inbound_flow_by_period": [75] * 4}
                                  for road, bearing in roads]}]}
    review = {"schema_version": 1, "kind": "tia_junction_preflight", "save_id": "local-replay",
              "synthetic": True, "revision": 1, "required_intersection_ids": ["J-S"],
              "pass_through_intersection_ids": [], "open_ends": [], "basis": "approach",
              "samples": [sample], "junctions": [junction]}
    lanes = [{"edge": road, "lane": lane, "laneEntity": f"{31 + 3 * index + k}:1",
              "use": "general", "incoming": k != 1, "outgoing": k == 1,
              "lateralOrder": (2, 1, 1)[k], "lateralOrderIncoming": (2, None, 1)[k],
              "lateralOrderOutgoing": 1 if k == 1 else None, "lateralOrderBasis": "native_edge_tangent_and_lane_endpoint_left_to_right_in_travel_direction"}
             for index, (road, _) in enumerate(roads) for k, lane in enumerate((14, 6, 2))]
    connector = {"laneEntity": "50:1", "from": {"edge": "17:2", "lane": 14},
                 "to": {"edge": "5:7", "lane": 6}, "path": [[100, 112], [100, 88]],
                 "turn": "straight", "unsafeConnection": False, "forbidden": False}
    crosswalk = {"laneEntity": "66:3", "edge": "22:1", "path": [[111, 94], [111, 106]], "unsafeCrossing": False}
    native = {"schema": 1, "node": "10:4", "scene": SCENE, "frame": 50000, "loadGeneration": 2,
              "sessionGuid": SESSION, "status": "OK"}
    lane_reply = {**native, "kind": "lanes", "data": {"scope": "road_car_lanes", "node": "10:4", "lanes": lanes,
                  "connections": [connector], "crosswalkInventoryComplete": True, "crosswalks": [crosswalk]}}
    signal = {**native, "kind": "signals", "data": {"native": {"currentSignalGroup": 1}}}
    rates = {"demand_vph": 180, "saturation_vph": 1400, "min_green_s": 8, "startup_lost_s": 1, "clearance_s": 3}
    measured = {"schema_version": 1, "kind": "traffic_model_measurements", "save_id": "local-replay",
                "synthetic": True, "load_generation": 2, "session_guid": SESSION,
                "network_revision": "fingerprint", "observed_frame": 50000, "native_traffic_scene": SCENE,
                "intersections": [{"id": "J-S", "node": "10:4", "source_ref": "replay fixture observations",
                                   "movements": [{"id": "50:1", **rates},
                                                 {"id": "66:3", "min_green_s": 9, "clearance_s": 3}]}]}
    return review, lane_reply, signal, measured


class TrafficInputsTests(unittest.TestCase):
    def produce(self, review, lanes, signals, measurements=None):
        reloaded, design = inputs.convert(review, [("lanes.json", lanes)], [("signals.json", signals)], measurements)
        self.assertFalse(optimizer.optimize(reloaded, design)["dispatch"]["applied"])
        return reloaded, design

    def test_native_saved_reply_runs_normal_optimizer_and_keeps_lane_identity(self):
        review, lanes, signals, measurements = replay()
        reloaded, design = self.produce(review, lanes, signals, measurements)
        result = optimizer.optimize(reloaded, design)["intersections"][0]
        self.assertEqual(result["status"], "MODELLED")
        self.assertEqual(result["input_evidence"]["missing"], [])
        self.assertEqual(design["intersections"][0]["movements"][0]["from"]["lane"], 2)
        self.assertIn({"direction": "incoming", "native_index": 14, "entity": "31:1", "design_lane": 2,
                       "lateral_order_basis": "native_edge_tangent_and_lane_endpoint_left_to_right_in_travel_direction"},
                      result["input_evidence"]["lane_map"]["17:2"])
        self.assertEqual(result["input_evidence"]["signal_observation"]["native"]["currentSignalGroup"], 1)
        self.assertEqual(result["verification"]["status"], "POST_OBSERVATION_PENDING")

    def test_frame_load_session_and_bridge_scene_cannot_mix(self):
        for key, value in (("frame", 50001), ("loadGeneration", 3), ("sessionGuid", "wrong"), ("scene", None)):
            with self.subTest(key=key):
                review, lanes, signals, _ = replay()
                lanes[key] = value
                _, design = self.produce(review, lanes, signals)
                self.assertFalse(design["intersections"])
                self.assertIn("outside", design["input_evidence"][0]["missing"][0])
        review, lanes, signals, _ = replay()
        lanes["scene"] = "another.2"
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertIn("different or invalid native bridge scene", design["input_evidence"][0]["missing"][0])

    def test_missing_geometry_and_incomplete_crosswalk_inventory_do_not_become_empty(self):
        review, lanes, signals, _ = replay()
        del lanes["data"]["connections"][0]["path"]
        del lanes["data"]["crosswalkInventoryComplete"]
        lanes["data"]["crosswalks"] = []
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertEqual(design["input_evidence"][0]["missing"], [
            "50:1: native connector geometry", "pedestrians: complete native crosswalk inventory"])

    def test_unresolved_native_road_connections_do_not_pass_as_a_complete_junction(self):
        review, lanes, signals, _ = replay()
        lanes["data"].update(roadConnectionsComplete=False, unresolvedRoadConnections=[{"laneEntity": "70:1"}])
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertEqual(design["input_evidence"][0]["missing"], ["movements: native road connections with unresolved ends"])

    def test_native_index_is_not_used_as_lateral_order(self):
        review, lanes, signals, _ = replay()
        lanes["data"]["lanes"][0]["lateralOrderIncoming"] = 1
        lanes["data"]["lanes"][2]["lateralOrderIncoming"] = 2
        _, design = self.produce(review, lanes, signals)
        self.assertEqual(design["intersections"][0]["movements"][0]["from"]["lane"], 1)
        lanes["data"]["lanes"][2]["lateralOrderIncoming"] = 1
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertIn("verified lateral order for incoming", design["input_evidence"][0]["missing"][0])

    def test_wrong_native_direction_and_wrong_approach_version_are_separate(self):
        review, lanes, signals, _ = replay()
        lanes["data"]["connections"][0]["from"]["lane"] = 6
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertIn("directional native lane", design["input_evidence"][0]["missing"][0])
        review, lanes, signals, _ = replay()
        for lane in lanes["data"]["lanes"]:
            if lane["edge"] == "17:2":
                lane["edge"] = "17:1"
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        self.assertIn("versioned approach roads", design["input_evidence"][0]["missing"][0])

    def test_missing_or_wrongly_bound_measured_timing_never_inferred(self):
        review, lanes, signals, measurements = replay()
        reloaded, design = self.produce(review, lanes, signals)
        timing = optimizer.optimize(reloaded, design)["intersections"][0]["timing"]
        self.assertIn("50:1.demand_vph", timing["missing"])
        self.assertNotIn("demand_vph", design["intersections"][0]["movements"][0])
        measurements["network_revision"] = "old"
        with self.assertRaisesRegex(ValueError, "does not bind"):
            self.produce(review, lanes, signals, measurements)

    def test_measurements_require_a_nonempty_native_scene_on_both_sides(self):
        for label, review_scene, observed_scene in (
                ("same", SCENE, SCENE), ("different", SCENE, "other.4"),
                ("review absent", ..., SCENE), ("measurement absent", SCENE, ...),
                ("both absent", ..., ...), ("both null", None, None), ("both blank", " ", " "),
                ("same malformed", "scene-without-native-id", "scene-without-native-id")):
            with self.subTest(label=label):
                review, lanes, signals, measurements = replay()
                sample = review["samples"][0]
                identity = sample["scene"]["identity"]
                if review_scene is ...:
                    del identity["nextTrafficScene"]
                else:
                    identity["nextTrafficScene"] = review_scene
                    sample["native_traffic_scene"] = review_scene
                if observed_scene is ...:
                    del measurements["native_traffic_scene"]
                else:
                    measurements["native_traffic_scene"] = observed_scene
                if label == "same":
                    normalized, design = self.produce(review, lanes, signals, measurements)
                    self.assertEqual(optimizer.optimize(normalized, design)["summary"]["modelled_timing"], 1)
                    continue
                if label == "both blank":
                    with self.assertRaisesRegex(ValueError, "invalid native_traffic_scene"):
                        self.produce(review, lanes, signals, measurements)
                    continue
                with self.assertRaisesRegex(ValueError, "does not bind.*native scene"):
                    self.produce(review, lanes, signals, measurements)
                normalized, design = inputs.convert(review)
                self.assertEqual(optimizer.optimize(normalized, design)["summary"]["junctions"], 1)
                self.assertFalse(design["intersections"])

    def test_report_without_native_sources_keeps_observed_diagnosis(self):
        data = replay()[0]
        before = copy.deepcopy(data)
        normalized, design = inputs.convert(data)
        result = optimizer.optimize(normalized, design)
        self.assertEqual(data, before)
        self.assertEqual(result["identity"]["session_guid"], SESSION)
        self.assertEqual(result["summary"]["modelled_timing"], 0)
        self.assertEqual(result["summary"]["junctions"], 1)
        normalized["samples"][-1]["session_guid"] = "mismatch"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            inputs.convert(normalized)

    def test_directional_native_order_does_not_require_one_rank_for_both_directions(self):
        review, lanes, signals, _ = replay()
        lane = lanes["data"]["lanes"][0]
        lane.update(outgoing=True, lateralOrder=None, lateralOrderOutgoing=2)
        _, design = self.produce(review, lanes, signals)
        self.assertTrue(design["intersections"])
        self.assertEqual([entry["direction"] for entry in design["input_evidence"][0]["lane_map"]["17:2"]
                          if entry["entity"] == lane["laneEntity"]], ["incoming", "outgoing"])

    def test_actual_crossing_unsafe_flag_is_not_treated_as_safe(self):
        for value in (True, None):
            with self.subTest(value=value):
                review, lanes, signals, _ = replay()
                lanes["data"]["crosswalks"][0]["unsafeCrossing"] = value
                _, design = self.produce(review, lanes, signals)
                self.assertFalse(design["intersections"])
                self.assertIn("crossing safety unverified or marked unsafe", design["input_evidence"][0]["missing"][0])

    def test_independent_crossings_on_one_approach_are_preserved_as_evidence(self):
        review, lanes, signals, _ = replay()
        another = {"laneEntity": "67:3", "edge": "22:1", "path": [[112, 94], [112, 106]], "unsafeCrossing": False}
        lanes["data"]["crosswalks"].append(another)
        _, design = self.produce(review, lanes, signals)
        self.assertFalse(design["intersections"])
        row = design["input_evidence"][0]
        self.assertEqual(row["lane_observation"]["crosswalks"], lanes["data"]["crosswalks"])
        self.assertIn("need distinct phase movement identities", row["missing"][0])

    def test_unsupported_bridge_reply_is_preserved_without_a_guessed_node(self):
        review, _, _, _ = replay()
        exported = {"status": "EXTENSION_UNAVAILABLE", "route": "/next/traffic/lanes", "httpStatus": 404}
        _, design = inputs.convert(review, [("old-bridge.json", exported)])
        self.assertEqual(design["unbound_inputs"][0]["status"], "EXTENSION_UNAVAILABLE")
        self.assertIsNone(design["input_evidence"][0]["lanes"])
        self.assertFalse(design["intersections"])

    def test_normal_review_sample_records_only_existing_equal_native_states(self):
        class ReplayBridge(FakeBridge):
            state_calls = 0
            load_changed = False

            def state(self, query):
                state = super().state(query)
                self.state_calls += 1
                state["session"] = {"loadGeneration": 2 + (self.load_changed and self.state_calls == 2),
                                    "sessionGuid": SESSION, "nextTrafficScene": SCENE}
                return state

        fake = ReplayBridge()
        road = fake.graph["roads"][2]
        road["controls"] = [200, 512, 30, 200, 512, 60]
        active = {"save_id": "replay", "synthetic": True, "run_id": "normalized", "revision": 1}
        with patch.object(junction_review.bridge_guard, "guarded_request", side_effect=fake):
            observed = junction_review.take_sample(junction_review.cap.Collector(), active, site=SITE)
        self.assertEqual(fake.state_calls, 2)
        self.assertEqual(observed["samples"][-1]["load_generation"], 2)
        self.assertEqual(observed["samples"][-1]["session_guid"], SESSION)
        self.assertEqual(observed["samples"][-1]["native_traffic_scene"], SCENE)
        self.assertTrue(any("bearing_degrees" in a for j in observed["junctions"] for a in j["readings"][0]["approaches"]))
        fake = ReplayBridge()
        fake.load_changed = True
        with patch.object(junction_review.bridge_guard, "guarded_request", side_effect=fake):
            observed = junction_review.take_sample(junction_review.cap.Collector(), active, site=SITE)
        self.assertEqual(fake.state_calls, 2)
        self.assertNotIn("load_generation", observed["samples"][-1])
        self.assertNotIn("session_guid", observed["samples"][-1])


if __name__ == "__main__":
    unittest.main()
