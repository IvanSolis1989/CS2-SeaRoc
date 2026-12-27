from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_facts
import junction_review as jr
import local_traffic_observe as local
import pilot_evidence as pilot


def ref(index):
    return {"index": index, "version": 1}


def position(x, z):
    return {"x": x, "y": 100, "z": z}


class PilotEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "local-proof.json"
        self.who = {"save_id": "test-save", "run_id": "sample", "revision": 114, "synthetic": False,
                    "wo_id": "pilot", "proposal_id": "source"}
        self.bind = {**self.who, "snapshot_run_id": "capture", "frame": 300_000, "session_id": "test-session",
                     "load_generation": 2, "edit_count": 3, "list_sha256": "a" * 64, "approval_sha256": "b" * 64,
                     "plan_sha256": "c" * 64, "batch_id": 1, "step_id": "B115e-N1l-1"}
        self.step = {"op_id": self.bind["step_id"], "expect": {"kind": "zone", "zone": "Residential Low",
                                                             "rect": [-32, 8, -8, 24]}}
        self.plan = {"prefabs": {"Small Road": {"network": {"width": 16}}}}
        native = {"sessionGuid": "test-session", "loadGeneration": 2, "editsSinceCheckpoint": 3,
                  "loadedFrameIndex": 200_000, "instigatorGuid": "test-instigator"}
        state = {"cityName": "Test", "cityLoaded": True, "isLoading": False, "session": native,
                 "simulation": {"frameIndex": self.bind["frame"], "paused": True}}
        scene = local._scene(state)
        coverage = {"scope": "full", "complete": True, "problems": [], "start_frame": scene["frame"],
                    "end_frame": scene["frame"], "start_paused": True, "end_paused": True,
                    "session_start": native.copy(), "session_end": native.copy()}
        point = {1: (-100, 0), 2: (0, 0), 3: (100, 0), 4: (0, 100), 5: (200, 0), 6: (100, -100)}
        connected = {1: 1, 2: 3, 3: 3, 4: 1, 5: 1, 6: 1}
        roads = []
        for index, (a, b) in enumerate(((1, 2), (2, 3), (2, 4), (3, 5), (3, 6)), 10):
            xa, za = point[a]
            xb, zb = point[b]
            roads.append({"road": ref(index), "prefab": "Small Road" if index == 10 else "Highway",
                          "startNode": a, "endNode": b, "partOfBuilding": False, "length": 100,
                          "start": position(*point[a]), "end": position(*point[b]),
                          "controls": [xa + (xb - xa) / 3, 100, za + (zb - za) / 3,
                                       xa + 2 * (xb - xa) / 3, 100, za + 2 * (zb - za) / 3],
                          "volume": 10, "flowPercent": 100})
        nodes = [{"node": ref(index), "position": position(*pt), "roadsConnected": connected[index],
                  "trafficLights": False, "roundabout": False, "outsideConnection": False, "partOfBuilding": False}
                 for index, pt in point.items()]
        for node, arms in ((2, ((10, "end", 270), (11, "start", 90), (12, "start", 0))),
                           (3, ((11, "end", 270), (13, "start", 90), (14, "start", 180)))):
            nodes[node - 1]["approaches"] = [
                {"road": ref(i), "end": end, "bearing": bearing, "lanesIn": 1, "lanesOut": 1,
                 "turns": ["straight"], "ban": []}
                for i, end, bearing in arms
            ]
        graph = {"area": None, "roadsMatched": len(roads), "roads": roads, "junctions": nodes}
        sample_scene = {"kind": jr.PREFLIGHT_KIND, "brief_scope": {"status": "PREFLIGHT"}, "basis": "approach",
                        "schema_version": 1, **self.who, "site": {"polygon": [[-32, 8], [-8, 8], [-8, 24], [-32, 24]]}}
        scoped = set()
        juncs, required, ends = jr.affected_junctions(graph, sample_scene["site"], route_nodes=scoped)
        road_nodes, nearby = jr._index_graph(graph)
        route = sorted(scoped | set(juncs.values()))
        utilities = {"schemaVersion": city_facts.SCHEMA_VERSION, "gameVersion": "test-game", "bridgeVersion": "test-bridge",
                     "frameIndex": scene["frame"], "cityName": "Test", "simulationPaused": True, "stalenessWarning": None,
                     "sections": {"water": {"ok": True, "data": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
                                  "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}}}
        zeros = {"issues": [], "stop_lines": dict.fromkeys(local.STOP_FIELDS, 0), "facts": utilities}
        observation = {"expected_frame": scene["frame"], "before": scene, "after": copy.deepcopy(scene),
                       "stop_lines": {"before": zeros, "after": copy.deepcopy(zeros)},
                       "simulation": {"read_only": True, "restored": False, "selectedSpeed": 0, "effectiveSpeed": 0}}
        sample = {"run_id": "sample", "revision": 114, "frame_index": scene["frame"], "scene": scene,
                  "sampled_at": "2026-12-27T00:00:00+00:00", "observation": observation,
                  "network": jr._strict_network(road_nodes, nearby, route), "route_nodes": route}
        result = []
        for name, index in juncs.items():
            approaches = [{"road": road["road"], "side": jr._side(road_nodes[index], road), "prefab": road["prefab"],
                           "length_m": road["length"], "volume": 10, "flow_by_period": [100] * 4,
                           "inbound_flow_by_period": [100] * 4, "queue_m": 0, "jam_icon": False, "inbound_lanes": 1,
                           "node_is_end": road["endNode"] == index} for road in nearby[index].values()]
            result.append({"intersection_id": name, "node": ref(index), "position": road_nodes[index]["position"],
                           "readings": [{"sample": 0, "roads_connected": len(approaches), "jam_icon": False,
                                         "node_jam_icon": False, "deadlock": False, "node_flow_by_period": [100] * 4,
                                         "node_volume": 10, "approaches": approaches}]})
        self.artifact = {"bindings": self.bind.copy(), "junction_review": {
            **sample_scene, "required_intersection_ids": sorted(required),
            "pass_through_intersection_ids": sorted(set(juncs) - required),
            "open_ends": ends, "samples": [sample], "junctions": result}}
        traffic = {"roadsWithQueue": 0, "queues": {"truncated": False, "returned": 0, "totalMatches": 0, "items": []}}
        facts = {"schemaVersion": city_facts.SCHEMA_VERSION, "gameVersion": "test-game", "bridgeVersion": "test-bridge",
                 "frameIndex": scene["frame"], "cityName": "Test",
                 "simulationPaused": True, "stalenessWarning": None, "sections": {"traffic": {"ok": True, "data": traffic}}}
        self.snapshot = {**self.who, "run_id": "capture", "state": state, "coverage": coverage,
                         "source": "cs2mcp-bridge", "collector": "capture_snapshot.py",
                         "terrain": {"worldMin": -512, "worldMax": 512, "resolution": 2, "heights": [100] * 4},
                         "road_graph": graph, "vehicles": {"area": None, "deadlocks": {"count": 0, "items": []}},
                         city_facts.BLOCK: facts}
        self.cells([[-24, 16, -1, 0], [-16, 16, -1, 0]])

    def cells(self, rows):
        from test_zone_snapshot_cells import blocks
        self.snapshot.update(blocks(rows))

    def validate(self, *, after=False):
        self.path.write_text(json.dumps(self.artifact), encoding="utf-8")
        return pilot.validate(self.path, self.bind, self.snapshot, self.step, plan=self.plan, after=after)

    def denied(self, code):
        with self.assertRaises(pilot.PilotEvidenceError) as caught:
            self.validate()
        self.assertEqual(caught.exception.code, code, caught.exception)

    def test_native_scope_connected_street_and_vacant_grid(self):
        answer = self.validate()
        self.assertEqual(answer["status"], "VERIFIED")
        self.assertEqual(answer["frontage_roads"], ["10:1"])
        self.assertEqual(answer["cells"], 2)

    def test_approach_mismatch_reports_field_and_native_value(self):
        junction = self.artifact["junction_review"]["junctions"][0]
        first, second = junction["readings"][0]["approaches"][:2]
        first.update(length_m=100.12, queue_m=1)
        second["node_is_end"] = not second["node_is_end"]
        with self.assertRaises(pilot.PilotEvidenceError) as error:
            self.validate()
        self.assertEqual(error.exception.code, "PILOT_TRAFFIC_UNVERIFIED")
        self.assertIn("2 个逐进口", str(error.exception))
        self.assertIn("length_m=100.12（预期 100）", str(error.exception))
        self.assertIn("queue_m=1（预期 0）", str(error.exception))
        self.assertIn("node_is_end=", str(error.exception))

    def split_precision_native_facts(self):
        self.snapshot[city_facts.BLOCK]["bridgeVersion"] = "0.9.0-searoc.12"
        observation = self.artifact["junction_review"]["samples"][0]["observation"]
        for facts in observation["stop_lines"].values():
            facts["facts"]["bridgeVersion"] = "0.9.0-searoc.12"
        return observation

    def test_known_native_rounding_requires_same_bridge_and_intersecting_intervals(self):
        arm = self.artifact["junction_review"]["junctions"][0]["readings"][0]["approaches"][0]
        arm["length_m"] = 99.5
        self.denied("PILOT_TRAFFIC_UNVERIFIED")
        observation = self.split_precision_native_facts()
        self.assertEqual(self.validate()["status"], "VERIFIED")
        arm["length_m"] = 99.4
        self.denied("PILOT_TRAFFIC_UNVERIFIED")
        arm["length_m"] = 99.5
        observation["stop_lines"]["after"]["facts"]["bridgeVersion"] = "0.9.0-searoc.11"
        self.denied("PILOT_TRAFFIC_UNVERIFIED")

    def test_known_native_rounding_uses_shortest_road_for_queue_limit(self):
        self.split_precision_native_facts()
        traffic = self.snapshot[city_facts.BLOCK]["sections"]["traffic"]["data"]
        traffic["roadsWithQueue"] = 1
        queue = 99.5 * jr.QUEUE_RATIO
        traffic["queues"].update(returned=1, totalMatches=1, items=[
            {"road": ref(10), "queueMeters": queue, "headWaitingFor": "TrafficLights"}])
        self.denied("PILOT_SPILLBACK")

    def test_conflicting_frame_and_unproven_direction(self):
        review = self.artifact["junction_review"]
        review["samples"][0]["observation"]["after"]["identity"]["loadGeneration"] += 1
        self.denied("PILOT_EVIDENCE_IDENTITY")
        review["samples"][0]["observation"]["after"]["identity"]["loadGeneration"] -= 1
        self.snapshot["road_graph"]["junctions"][1]["approaches"][0].pop("turns")
        self.denied("PILOT_ACCESS_UNVERIFIED")

    def test_real_spillback_and_missing_scope(self):
        traffic = self.snapshot[city_facts.BLOCK]["sections"]["traffic"]["data"]
        traffic.update(roadsWithQueue=1, queues={"truncated": False, "totalMatches": 1, "returned": 1,
                                                 "items": [{"road": ref(11), "queueMeters": 81}]})
        self.denied("PILOT_SPILLBACK")
        traffic["queues"]["truncated"] = True
        self.denied("PILOT_TRAFFIC_UNVERIFIED")

    def test_segmented_continuing_queue_needs_local_check(self):
        traffic = self.snapshot[city_facts.BLOCK]["sections"]["traffic"]["data"]
        traffic.update(roadsWithQueue=2, queues={"truncated": False, "totalMatches": 2, "returned": 2,
                                                 "items": [{"road": ref(10), "queueMeters": 50, "headWaitingFor": "Continuing"},
                                                           {"road": ref(11), "queueMeters": 55, "headWaitingFor": "Signal"}]})
        self.denied("PILOT_SPILLBACK_UNRESOLVED")

    def test_native_curve_grade_and_isolated_vehicle_lanes(self):
        graph = self.snapshot["road_graph"]
        road = graph["roads"][0]
        road["controls"][1] = road["controls"][4] = 125
        nodes, edges = jr._index_graph(graph)
        sample = self.artifact["junction_review"]["samples"][0]
        sample["network"] = jr._strict_network(nodes, edges, sample["route_nodes"])
        self.denied("PILOT_FRONTAGE_UNVERIFIED")
        road["controls"][1] = road["controls"][4] = 100
        sample["network"] = jr._strict_network(nodes, edges, sample["route_nodes"])
        for arm in nodes[2]["approaches"][1:]:
            arm["lanesOut"] = 0
        self.denied("PILOT_ACCESS_UNVERIFIED")

    def test_topology_cannot_use_a_road_pointing_back_at_the_downstream_node(self):
        graph = self.snapshot["road_graph"]
        next_node = graph["junctions"][2]
        self.assertEqual(next_node["node"], ref(3))
        for arm in next_node["approaches"][1:]:
            arm["lanesOut"] = 0
        self.denied("PILOT_ACCESS_UNVERIFIED")

    def test_occupied_or_zoned_with_current_native_stop(self):
        self.cells([[-24, 16, -1, 1], [-16, 16, -1, 0]])
        self.denied("PILOT_CELLS_ALREADY_USED")
        self.cells([[-24, 16, -1, 0], [-16, 16, -1, 0]])
        self.snapshot["vehicles"]["deadlocks"]["count"] = 1
        self.denied("PILOT_STOP_LINES")

    def test_post_send_requires_actual_target_grid(self):
        with self.assertRaises(pilot.PilotEvidenceError) as caught:
            self.validate(after=True)
        self.assertEqual(caught.exception.code, "PILOT_READBACK_UNVERIFIED")
        self.cells([[-24, 16, 1, 0], [-16, 16, 1, 0]])
        self.denied("PILOT_CELLS_ALREADY_USED")
        self.assertEqual(self.validate(after=True)["cells"], 2)

    def native_read(self, path, **params):
        indexed = self.snapshot["road_graph"]
        if path == "/city/road-graph":
            return {"area": {axis: params[axis] for axis in ("x", "z", "radius")},
                    "roadsMatched": len(indexed["roads"]), "roads": copy.deepcopy(indexed["roads"]),
                    "curves": [road["controls"] for road in indexed["roads"]],
                    "junctions": copy.deepcopy(indexed["junctions"])}
        if path == "/city/facts":
            return self.snapshot[city_facts.BLOCK]
        if path == "/city/vehicles":
            return self.snapshot["vehicles"]
        if path == "/city/traffic":
            junction = next(j for j in self.artifact["junction_review"]["junctions"]
                            if all(j["position"][key] == params[key] for key in ("x", "z")))
            reading = junction["readings"][0]
            arms = [{"road": a["road"], "length": a["length_m"], "volume": a["volume"], "flowByPeriod": a["flow_by_period"],
                     "inboundFlowByPeriod": a["inbound_flow_by_period"], "inboundLanes": a["inbound_lanes"],
                     "jamIcon": a["jam_icon"], "nodeIsEnd": a["node_is_end"]} for a in reading["approaches"]]
            row = {"node": junction["node"], "roadsConnected": len(arms), "volume": reading["node_volume"],
                   "flowByPeriod": reading["node_flow_by_period"], "jamIcon": reading["jam_icon"], "approaches": arms}
            return {"junctions": {"items": [row], "totalMatches": 1, "returned": 1, "truncated": False}}
        self.fail(f"unexpected read {path}")

    def test_locked_live_readback_detects_same_frame_native_control_change(self):
        proof = self.validate()
        pilot.revalidate_live(self.native_read, proof, self.snapshot)

        def turn_banned(path, **params):
            block = self.native_read(path, **params)
            if path == "/city/road-graph":
                block["junctions"][2]["approaches"][0]["turns"] = []
            return block

        with self.assertRaises(pilot.PilotEvidenceError) as caught:
            pilot.revalidate_live(turn_banned, proof, self.snapshot)
        self.assertEqual(caught.exception.code, "PILOT_LIVE_ROADS_CHANGED")

    def test_locked_live_readback_detects_same_frame_new_spillback(self):
        proof = self.validate()

        def queue_appeared(path, **params):
            block = self.native_read(path, **params)
            if path == "/city/facts":
                block = copy.deepcopy(block)
                block["sections"]["traffic"]["data"].update(roadsWithQueue=1, queues={
                    "truncated": False, "totalMatches": 1, "returned": 1,
                    "items": [{"road": ref(11), "queueMeters": 90, "headWaitingFor": "Continuing"}],
                })
            return block

        with self.assertRaises(pilot.PilotEvidenceError) as caught:
            pilot.revalidate_live(queue_appeared, proof, self.snapshot)
        self.assertEqual(caught.exception.code, "PILOT_SPILLBACK")


if __name__ == "__main__":
    unittest.main()
