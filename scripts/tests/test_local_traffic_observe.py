import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_facts
import local_traffic_observe as observe


IDENTITY = {"save_id": "local-test", "run_id": "paused-run", "synthetic": True, "revision": 1}
OLD = "Medium Road"
NEW = "Medium Road Asymmetric"


def entity(index):
    return {"index": index, "version": 1}


def point(x, z):
    return {"x": x, "y": 5, "z": z}


def edge(index, start, end, points, prefab=OLD):
    return {"road": entity(index), "prefab": prefab, "startNode": start, "endNode": end,
            "start": points[start], "end": points[end], "length": 100, "partOfBuilding": False,
            "native": False, "flowPercent": 10}


def junction(index, points, edges, *, after):
    arms = []
    for row in edges:
        if index not in (row["startNode"], row["endNode"]):
            continue
        start = index == row["startNode"]
        inbound, outbound = (2, 2)
        if after and row["road"] == entity(20):
            inbound, outbound = (2, 3) if start else (3, 2)
        arms.append({"road": row["road"], "end": "start" if start else "end", "lanesIn": inbound,
                     "lanesOut": outbound, "crosswalk": True, "crosswalkSetting": "default", "ban": []})
    return {"node": entity(index), "position": points[index], "roadsConnected": len(arms),
            "segmentsConnected": len(arms), "partOfBuilding": False, "roundabout": False,
            "outsideConnection": False, "trafficLights": index == 12, "control": "default", "approaches": arms}


class FakeScene:
    def __init__(self, *, after=False):
        points = {11: point(0, 100), 12: point(0, 0), 13: point(50, 100),
                  14: point(-50, 100), 15: point(50, 0), 16: point(-50, 0)}
        start, end = (11, 12) if after else (12, 11)
        primary = 20 if after else 19
        self.roads = [edge(primary, start, end, points, NEW if after else OLD),
                      edge(21, 11, 13, points), edge(22, 11, 14, points),
                      edge(23, 12, 15, points), edge(24, 12, 16, points)]
        self.nodes = [junction(i, points, self.roads, after=after) for i in (11, 12)]
        self.controls = [[0, 5, 30, 0, 5, 70] for _ in self.roads]
        if after:
            self.controls[0] = self.controls[0][3:] + self.controls[0][:3]
        self.target = {"road": entity(19), "op_id": "north-approach", "width_m": 24, "target_width_m": 24,
                       "native_path": [[0, 0], [0, 100]], "path": [[0, 100], [0, 0]], "length_m": 100,
                       "prefab": NEW, "from_prefab": OLD, "invert": True}
        self.state = {"cityName": "Test City", "cityLoaded": True, "isLoading": False,
                      "simulation": {"paused": True, "frameIndex": 1000},
                      "session": {"sessionGuid": "test-guid", "loadGeneration": 2, "editsSinceCheckpoint": int(after),
                                  "loadedFrameIndex": 0, "instigatorGuid": "test-parent"}}
        self.frames = [1000, 1000]
        self.vehicles = {"area": None, "deadlocks": {"count": 0, "items": []}}
        self.facts = {"schemaVersion": city_facts.SCHEMA_VERSION, "bridgeVersion": "candidate",
                      "gameVersion": "test-build", "cityName": "Test City", "frameIndex": 1000,
                      "simulationPaused": True, "stalenessWarning": None,
                      "sections": {"water": {"ok": True, "data": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
                                   "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}}}
        self.matched_extra = 0
        self.calls = []
        self.protected = [{"entity": entity(29), "prefab": "Water tower", "position": point(160, 100)}]

    def read(self, path, **query):
        self.calls.append((path, query))
        match path:
            case "/state":
                state = copy.deepcopy(self.state)
                state["simulation"]["frameIndex"] = self.frames.pop(0)
                return state
            case "/city/vehicles":
                return self.vehicles
            case "/city/facts":
                return self.facts
            case "/city/road-graph":
                return {"area": {k: query[k] for k in ("x", "z", "radius")}, "roads": self.roads,
                        "junctions": self.nodes, "curves": self.controls, "roadsMatched": len(self.roads) + self.matched_extra,
                        "note": "roads = road segments (every network with nets=all) whose midpoint is in the area"}
            case "/prefabs/info":
                return {"name": query["name"], "type": "RoadPrefab", "network": {"width": 24}}
            case "/entity/inspect":
                return {**self.protected[0], "flags": ["building"]}
        raise AssertionError(path)

    def observe(self, *, after=False):
        return observe.observe(self.read, self.target, identity=IDENTITY, protected=self.protected, after=after)


class ObserveTests(unittest.TestCase):
    def test_reads_native_scene_and_leaves_utility_evidence_unknown(self):
        bridge = FakeScene()
        result = bridge.observe()
        self.assertEqual(result["status"], "OBSERVED", result["issues"])
        self.assertTrue(result["same_frame"])
        self.assertEqual(result["stop_lines"], dict.fromkeys(observe.STOP_FIELDS, 0))
        self.assertEqual(result["observed_road"]["native_path"], [[0, 0], [0, 100]])
        self.assertEqual(result["observed_road"]["length_upper_bound_m"], 100)
        self.assertEqual(result["target"]["target_width_m"], 24)
        self.assertEqual([j["node"] for j in result["junctions"]], [entity(11), entity(12)])
        self.assertEqual([j["traffic_lights"] for j in result["junctions"]], [False, True])
        self.assertEqual(result["protected_readback"][0]["entity"], entity(29))
        self.assertTrue(all(row["continuous"] is None and row["preserved"] is None for row in result["continuity"].values()))

    def test_reversed_after_reads_direction_from_native_arms(self):
        result = FakeScene(after=True).observe(after=True)
        self.assertEqual(result["status"], "OBSERVED", result["issues"])
        road = result["observed_road"]
        self.assertEqual((road["road"], road["lanes_forward"], road["lanes_backward"]), (entity(20), 3, 2))
        self.assertIsNone(result["old_entity"])

    def test_deadlock_stops_before_other_reads(self):
        bridge = FakeScene()
        bridge.vehicles["deadlocks"]["count"] = 1
        result = bridge.observe()
        self.assertEqual(result["status"], "STOP_LINE")
        self.assertEqual([call[0] for call in bridge.calls], ["/state", "/city/vehicles", "/state"])
        self.assertEqual(result["stop_lines"], {"deadlocks": 1, "no_water": None, "no_power": None, "sewage_backup": None})

    def test_local_network_window_and_node_neighbors_must_both_be_complete(self):
        for drift in ("page", "node"):
            with self.subTest(drift=drift):
                bridge = FakeScene()
                if drift == "page":
                    bridge.matched_extra = 1
                else:
                    bridge.nodes[0]["segmentsConnected"] += 1
                result = bridge.observe()
                self.assertIn("ROAD_OR_JUNCTION_COVERAGE_UNVERIFIED", result["issues"])
                self.assertIsNone(result["observed_road"])

    def test_loaded_scene_and_outage_counter_must_be_same_paused_frame(self):
        for drift in ("scene", "facts"):
            with self.subTest(drift=drift):
                bridge = FakeScene()
                if drift == "scene":
                    bridge.frames[1] += 1
                else:
                    bridge.facts["frameIndex"] += 1
                result = bridge.observe()
                self.assertEqual(result["status"], "OBSERVATION_INCOMPLETE")
                self.assertIn("FRAME_OR_SESSION_CHANGED" if drift == "scene" else "OUTAGE_FACTS_UNAVAILABLE", result["issues"])

    def test_crosswalk_and_lane_counts_need_native_values(self):
        bridge = FakeScene()
        del bridge.nodes[0]["approaches"][0]["crosswalk"]
        bridge.nodes[0]["approaches"][0]["lanesIn"] += 1
        result = bridge.observe()
        self.assertIn("JUNCTION_CONTROL_UNVERIFIED", result["issues"])
        self.assertIn("ROAD_LANES_UNVERIFIED", result["issues"])
        self.assertIsNone(result["observed_road"]["lanes_forward"])

    def test_two_road_endpoint_can_be_connected_while_control_is_unknown(self):
        bridge = FakeScene()
        del bridge.roads[2], bridge.controls[2]
        node = bridge.nodes[0]
        node.update(roadsConnected=2, segmentsConnected=2)
        del node["control"], node["approaches"]
        result = bridge.observe()
        self.assertIn("JUNCTION_CONTROL_UNVERIFIED", result["issues"])
        self.assertTrue(result["junctions"][0]["topology_complete"])
        self.assertEqual(result["junctions"][0]["control_gaps"], ["control", "approaches"])
        self.assertEqual([arm["road"] for arm in result["junctions"][0]["adjacent"]], [entity(19), entity(21)])
        self.assertEqual(result["observed_road"]["lanes_forward"], 2)

    def test_native_water_alarm_stops_without_road_reads(self):
        bridge = FakeScene()
        bridge.facts["sections"]["water"]["data"].update(buildingsWithSewageBackup=2)
        result = bridge.observe()
        self.assertEqual(result["status"], "STOP_LINE")
        self.assertEqual(result["stop_lines"]["sewage_backup"], 2)
        self.assertEqual([call[0] for call in bridge.calls], ["/state", "/city/vehicles", "/city/facts", "/state"])

    def test_wrong_identity_does_not_open_bridge(self):
        bridge = FakeScene()
        result = observe.observe(bridge.read, bridge.target, identity={**IDENTITY, "revision": True})
        self.assertEqual(result["issues"], ["ORDER_IDENTITY_INVALID"])
        self.assertEqual(bridge.calls, [])

    def test_curved_road_reported_as_100_metres_has_larger_bound(self):
        bridge = FakeScene()
        bridge.controls[0] = [4, 5, 30, 4, 5, 70]
        result = bridge.observe()
        self.assertEqual(result["observed_road"]["length_m"], 100)
        self.assertGreater(result["observed_road"]["length_upper_bound_m"], 100)


if __name__ == "__main__":
    unittest.main()
