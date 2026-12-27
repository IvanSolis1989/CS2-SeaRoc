import copy
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import order_scope as scope
import pilot_evidence as pilot


def entity(index, version=1):
    return {"index": index, "version": version}


def position(x, z):
    return {"x": x, "y": 100, "z": z}


class ParkingIncidentTests(unittest.TestCase):
    def setUp(self):
        self.state = {"cityName": "Fixture", "cityLoaded": True, "isLoading": False,
                      "simulation": {"paused": True, "frameIndex": 26343111, "selectedSpeed": 0, "effectiveSpeed": 0,
                                     "forcedPause": None, "forcedPauseKnown": True, "autoPauseTargetFrame": 0},
                      "session": {"sessionGuid": "save-test", "loadGeneration": 2, "instigatorGuid": "bridge-test",
                                  "loadedFrameIndex": 26340804, "editsSinceCheckpoint": 0}}
        self.scene = scope.local._scene(self.state)
        # The r120 warm-up response omitted frameIndex and resolved both members to one road owner.
        self.vehicles = {"area": None, "queueHeads": [], "deadlocks": {"count": 1, "items": [
            {"vehiclesInLoop": 2, "vehiclesQueued": 2, "locations": [
                {"kind": "road", "entity": entity(126972), "prefab": "Large Road", "trafficLights": False,
                 "position": {"x": 980, "z": 240}}]}]}}
        self.facts = {"schemaVersion": scope.city_facts.SCHEMA_VERSION, "gameVersion": "test-game",
                      "bridgeVersion": scope.definition_evidence.BRIDGE_VERSION, "frameIndex": self.scene["frame"],
                      "cityName": self.scene["city_name"], "simulationPaused": True, "stalenessWarning": None,
                      "sections": {"water": {"ok": True, "data": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
                                   "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}}}
        self.plan = {"prefabs": {"Small Road": {"network": {"width": 16}}, "Large Road": {"network": {"width": 32}}}}
        self.site = SimpleNamespace(cells=[(-6, 10), (6, 20)], front=(0, 10))
        self.points = {10: (-100, 0), 11: (100, 0), 12: (200, 0),
                       698604: (820, 240), 698605: (900, 240), 698593: (1060, 240), 698594: (1140, 240)}
        self.roads = [self.edge(*row) for row in ((42, 10, 11), (44, 11, 12), (514958, 698604, 698605),
                                                (126972, 698605, 698593), (516515, 698593, 698594))]
        self.nodes = [self.node(index) for index in self.points]
        self.graph = {"area": None, "roadsMatched": len(self.roads), "roads": self.roads, "junctions": self.nodes}
        self.snapshot = {"road_graph": self.graph, "vehicles": copy.deepcopy(self.vehicles), scope.sc.CITY_FACTS_BLOCK: self.facts}
        self.watch = scope._ParkingIncidents(self.snapshot, self.plan, self.site, (42, 1))
        self.proof = {"route_nodes": [10], "frontage_roads": ["42:1"]}

    def edge(self, index, start, end):
        x, z = self.points[start]
        wx, wz = self.points[end]
        dx, dz = (wx - x) / 3, (wz - z) / 3
        return {"road": entity(index), "prefab": "Small Road" if index < 100 else "Large Road",
                "startNode": start, "endNode": end, "start": position(x, z), "end": position(wx, wz),
                "controls": [x + dx, 100, z + dz, wx - dx, 100, wz - dz], "partOfBuilding": False,
                "length": round(math.hypot(wx - x, wz - z)), "flowPercent": 100, "volume": 5}

    def node(self, index):
        degree = sum(index in (road["startNode"], road["endNode"]) for road in self.roads)
        return {"node": entity(index), "position": position(*self.points[index]), "roadsConnected": degree,
                "segmentsConnected": degree, "trafficLights": False, "roundabout": False, "outsideConnection": False}

    def read(self, path, **params):
        if path == scope.sc.ROAD_GRAPH_PATH:
            area = {key: params[key] for key in ("x", "z", "radius")}
            roads = [row for row in self.roads if math.hypot(
                (row["start"]["x"] + row["end"]["x"]) / 2 - area["x"],
                (row["start"]["z"] + row["end"]["z"]) / 2 - area["z"]) <= area["radius"]]
            endpoints = {row[key] for row in roads for key in ("startNode", "endNode")}
            return {"area": area, "roadsMatched": len(roads), "roads": roads, "curves": [row["controls"] for row in roads],
                    "junctions": [node for node in self.nodes if node["node"]["index"] in endpoints]}
        return {"/state": self.state, "/city/vehicles": self.vehicles, "/city/facts": self.facts}[path]

    def test_original_road_and_versions_are_retained_and_revalidated(self):
        stops = self.watch.read_stops(self.read, self.scene)
        self.assertEqual(stops["stop_lines"], {"deadlocks": 1, "no_water": 0, "no_power": 0, "sewage_backup": 0})
        body = self.watch.read_vehicles(self.read, self.scene, self.proof, self.graph, limit=100)
        self.assertEqual(body["deadlocks"], self.vehicles["deadlocks"])
        record = self.watch.result(stops, self.scene)["separated_deadlocks"]
        self.assertEqual(record["roads"], [{"road": entity(126972), "endpoints": [entity(698605), entity(698593)]}])
        self.assertEqual(record["items"], self.vehicles["deadlocks"]["items"])
        self.vehicles["deadlocks"] = {"count": 0, "items": []}
        with self.assertRaisesRegex(scope.ScopeRejected, "原生清单发生变化"):
            self.watch.read_stops(self.read, self.scene)

    def test_unknown_tail_count_bad_owner_or_wrong_frame_never_separate(self):
        row = self.vehicles["deadlocks"]["items"][0]
        for edit in ({"vehiclesQueued": 3}, {"locations": [{**row["locations"][0], "entity": None}]}, {"locations": []}):
            with self.subTest(edit=edit):
                self.vehicles["deadlocks"]["items"] = [{**row, **edit}]
                with self.assertRaises(scope.ScopeRejected) as caught:
                    self.watch.read_stops(self.read, self.scene)
                self.assertEqual(caught.exception.code, "STOP_LINE")
        self.vehicles["deadlocks"]["items"] = [row]
        self.vehicles["frameIndex"] = self.scene["frame"] - 1
        with self.assertRaisesRegex(scope.ScopeRejected, "车辆帧不一致"):
            self.watch.read_stops(self.read, self.scene)

    def test_reused_road_ref_and_shared_endpoint_are_rejected(self):
        place = self.vehicles["deadlocks"]["items"][0]["locations"][0]
        place["entity"] = entity(126972, 2)
        with self.assertRaisesRegex(scope.ScopeRejected, "未对回有效的版本化道路"):
            self.watch.read_vehicles(self.read, self.scene, self.proof, self.graph, limit=100)
        place.update(entity=entity(44), prefab="Small Road", position={"x": 150, "z": 0})
        with self.assertRaisesRegex(scope.ScopeRejected, "支路共端"):
            self.watch.read_vehicles(self.read, self.scene, self.proof, self.graph, limit=100)

    def test_curve_crossing_without_a_shared_node_is_rejected(self):
        self.points.update({698605: (0, -20), 698593: (0, 20)})
        self.roads[3] = self.edge(126972, 698605, 698593)
        self.vehicles["deadlocks"]["items"][0]["locations"][0]["position"] = {"x": 0, "z": 0}
        with self.assertRaisesRegex(scope.ScopeRejected, "可能交叉"):
            self.watch.read_vehicles(self.read, self.scene, self.proof, self.graph, limit=100)

    def test_other_stop_line_retains_actual_deadlock_and_outage(self):
        self.facts["sections"]["water"]["data"]["buildingsWithoutWater"] = 1
        with self.assertRaises(scope.ScopeRejected) as caught:
            self.watch.read_stops(self.read, self.scene)
        self.assertEqual(caught.exception.reason["stop_lines"], {"deadlocks": 1, "no_water": 1, "no_power": 0, "sewage_backup": 0})

    def test_new_loop_and_malformed_zero_are_not_treated_as_clear(self):
        ring = self.vehicles["deadlocks"]
        self.vehicles["deadlocks"] = {"count": 0, "items": ring["items"]}
        with self.assertRaises(scope.ScopeRejected) as caught:
            self.watch.read_stops(self.read, self.scene)
        self.assertEqual(caught.exception.code, "ORDER_SCOPE_STOP_LINES")
        self.vehicles["deadlocks"] = {"count": 0, "items": []}
        self.watch.read_stops(self.read, self.scene)
        self.vehicles["deadlocks"] = ring
        with self.assertRaisesRegex(scope.ScopeRejected, "车辆环新出现"):
            self.watch.read_stops(self.read, self.scene)

    def test_same_frame_audit_stays_red_and_needs_real_roster_match(self):
        self.snapshot.update(state=self.state, traffic={"bottlenecks": {"count": 0, "items": []}})
        raw = scope.run_audit._traffic_readings(self.snapshot)
        clock = scope.run_audit._clock(self.snapshot)
        summary = {"build_blockers": [scope.ABNORMAL], "save_id": "fixture", "traffic_readings": raw,
                   "traffic_history": {"fixture|live": [dict(clock, jammed=raw["jammed"])]}}
        self.watch.read_stops(self.read, self.scene)
        self.assertEqual(scope._separate_traffic(summary, self.snapshot, self.proof, self.scene, incident=self.watch),
                         ["126972:1"])
        self.assertEqual(summary["build_blockers"], [scope.ABNORMAL])
        with self.assertRaises(scope.ScopeRejected):
            scope._separate_traffic(summary, self.snapshot, self.proof, self.scene)
        self.snapshot["vehicles"]["deadlocks"]["items"][0]["vehiclesQueued"] = 3
        with self.assertRaises(scope.ScopeRejected):
            scope._separate_traffic(summary, self.snapshot, self.proof, self.scene, incident=self.watch)

    def test_stale_version_at_the_far_end_of_a_continuing_queue_is_rejected(self):
        nodes, edges = scope.jr._index_graph(self.graph)
        edges[11][(44, 2)] = edges[11].pop((44, 1))
        rows = [{"road": entity(42), "queueMeters": 20, "headWaitingFor": "Continuing"},
                {"road": entity(44), "queueMeters": 25, "headWaitingFor": "Signal"}]
        self.facts["sections"]["traffic"] = {"ok": True, "data": {"roadsWithQueue": 2, "queues": {
            "items": rows, "returned": 2, "totalMatches": 2, "truncated": False}}}
        with self.assertRaisesRegex(pilot.PilotEvidenceError, "两端相连排队未对齐"):
            pilot._traffic(self.snapshot, {"junctions": []}, nodes, edges, [10], scene=self.scene, parking_incident=True)
        rows[1]["road"] = entity(44, 2)
        with self.assertRaisesRegex(pilot.PilotEvidenceError, "相连路段也排队"):
            pilot._traffic(self.snapshot, {"junctions": []}, nodes, edges, [10], scene=self.scene, parking_incident=True)


if __name__ == "__main__":
    unittest.main()
