import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seaway_preflight


IDENTITY = {"save_id": "test", "run_id": "run", "revision": 12, "synthetic": True}
CAPTURE = {"frame": 100, "load_identity": {"sessionGuid": "session", "loadGeneration": 2, "loadedFrameIndex": 40,
                                         "editsSinceCheckpoint": 4}}
PORT = {"op": "cargo", "prefab": "CargoHarbor01", "x": 150, "z": 10, "rotation": 45}
SEAWAY = {"prefab": "Medium Seaway", "layer": "Waterway", "points": [[0, 0], [40, 0]],
          "tail": {"index": 3, "version": 1}}
ASSET = {"Medium Seaway": {"name": "Medium Seaway", "type": "WaterwayPrefab", "locked": False,
                           "network": {"layers": "Waterway", "connectsTo": "Waterway", "width": 210,
                                       "elevationRange": {"min": 0, "max": 0}, "segmentLength": {"min": 0, "max": 1000}}}}


def preview(**row):
    return {"kind": "plan_preview", **IDENTITY,
            "variants": [{"no": 0, "finished": True, "params": {"cargo": {"x": 150, "z": 10, "prefab": "CargoHarbor01"}},
                          "rows": {"cargo": {"op": "cargo", "state": "过", "warnings": [], **row}}}]}


def graph(prefab="Medium Seaway", version=1, *, count=1):
    return {"roadsMatched": 1, "roads": [{"road": {"index": 9, "version": 1}, "prefab": prefab, "native": True,
                                          "startNode": 3, "endNode": 4,
                                          "start": {"x": 40, "y": 100, "z": 0}, "end": {"x": 100, "y": 100, "z": 0}}],
            "junctions": [{"node": {"index": 3, "version": version}, "segmentsConnected": count,
                           "position": {"x": 40, "y": 100, "z": 0}}]}


def get(route, body):
    return {"executed": True, "authorization": {"allowed": True, "method": "GET", "route": route, "path": route},
            "status": 200, "body": json.dumps(body)}


def bound_graph(body, *, who=IDENTITY, start=CAPTURE, end=CAPTURE):
    return {**get("/city/road-graph", body), **who, "observation": {"start": start, "end": end}}


class SeawayPreflightTests(unittest.TestCase):
    def call(self, candidate=None, **files):
        candidate = candidate or {**IDENTITY, "observation": CAPTURE, "port": PORT, "seaway": SEAWAY}
        with tempfile.TemporaryDirectory() as directory:
            args = []
            for name, payload in {"candidate": candidate, **files}.items():
                path = Path(directory) / f"{name}.json"
                path.write_text(json.dumps(payload), encoding="utf8")
                args.extend(("--" + name.replace("_", "-"), str(path)))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(seaway_preflight.main(args), 0)
        report = json.loads(output.getvalue())
        self.assertFalse(report["native_joint_preview_verified"])
        self.assertFalse(report["construction_authority"])
        return report

    def test_saved_native_shapes_are_consumed_without_combining_verdicts(self):
        terrain = {"window": {"x0": 0, "x1": 20, "z0": -5, "z1": 15}, "resolution": 2, "cellSize": 10,
                   "waterDepths": [0.0, 5.0, 1.0, 1.0]}
        body = preview()
        body["variants"][0]["access_evidence"] = [{"route": "/build/preview/place/shoreline", "op_ids": ["cargo"],
                                                 "http_status": 200, "diagnostic_only": True, "audit_identity": IDENTITY,
                                                 "reply": {"input": {"computed": {"rotationDegrees": 45, "waterSurfaceHeight": 101}}}}]
        report = self.call(port_preview=body, seaway_prefab=ASSET, network=bound_graph(graph()),
                           terrain=get("/city/terrain", terrain))
        checks = report["checks"]
        self.assertEqual(report["status"], "NATIVE_PREVIEW_UNVERIFIED")
        self.assertEqual(checks["seaway_prefab"]["width_m"], 210)
        self.assertEqual(checks["seaway_prefab"]["source_binding"], "SOURCE_UNBOUND")
        self.assertEqual(checks["seaway_prefab"]["current_availability"], "UNKNOWN")
        self.assertEqual(checks["port_preview"]["status"], "PARTIAL")
        self.assertEqual(checks["port_preview"]["native_shoreline_capture"]["water_surface_height"], 101)
        self.assertEqual(checks["port_water_endpoint"]["status"], "UNKNOWN")
        self.assertEqual(checks["existing_tail"]["status"], "OBSERVED")
        self.assertEqual([checks["water"][key] for key in ("dry_sample_m", "wet_sample_m", "unknown_m")], [10, 10, 20])

    def test_boatway_wrong_entity_version_and_overlength_are_separate(self):
        wrong = self.call(candidate={**IDENTITY, "observation": CAPTURE, "port": PORT,
                                     "seaway": {**SEAWAY, "prefab": "Narrow Boatway"}},
                          seaway_prefab=ASSET, network=bound_graph(graph("Narrow Boatway")))["checks"]
        self.assertEqual(wrong["candidate_route"]["status"], "CONFLICT")
        self.assertEqual(wrong["existing_tail"]["status"], "UNKNOWN")
        long_segment = {**SEAWAY, "points": [[-1020, 0], [0, 0], [40, 0]]}
        report = self.call(candidate={**IDENTITY, "observation": CAPTURE, "port": PORT, "seaway": long_segment},
                           seaway_prefab=ASSET, network=bound_graph(graph(version=2)))
        self.assertEqual(report["checks"]["candidate_route"]["outside_segment_limits"], [1])
        self.assertEqual(report["checks"]["existing_tail"]["status"], "CONFLICT")

    def test_stale_preview_no_native_operation_and_graph_branch(self):
        stale = {**preview(), "revision": IDENTITY["revision"] - 1}
        self.assertEqual(self.call(port_preview=stale)["checks"]["port_preview"]["status"], "UNKNOWN")
        checks = self.call(port_preview=preview(notes=["现场已建成"]), network=bound_graph(graph(count=3)))["checks"]
        self.assertEqual(checks["port_preview"]["status"], "UNKNOWN")
        self.assertEqual(checks["existing_tail"]["status"], "PARTIAL")

    def test_auth_wrong_route_truncated_tiles_and_crop_do_not_count_as_clear(self):
        tiles = {"totalTiles": 2, "totalMatches": 2, "returned": 1, "tiles": [{}]}
        checks = self.call(network=get("/city/traffic", graph()), tiles=tiles)["checks"]
        self.assertEqual(checks["existing_tail"]["status"], "UNKNOWN")
        self.assertEqual(checks["obstacles_and_protected_entities"]["status"], "UNKNOWN")
        self.assertEqual(checks["tiles"]["status"], "UNKNOWN")

    def test_unbound_and_stale_graphs_only_return_historical_hints(self):
        old = {**CAPTURE, "frame": 99}
        wrong_load = {**CAPTURE, "load_identity": {**CAPTURE["load_identity"], "loadGeneration": 1}}
        cases = (
            (graph(), "SOURCE_UNBOUND"),
            (get("/city/road-graph", graph()), "SOURCE_UNBOUND"),
            ({**graph(), **IDENTITY}, "SOURCE_UNBOUND"),
            (bound_graph(graph(), who={**IDENTITY, "save_id": "another"}), "SOURCE_MISMATCH"),
            (bound_graph(graph(), start=old, end=old), "SOURCE_MISMATCH"),
            (bound_graph(graph(), start=CAPTURE, end=old), "SOURCE_MISMATCH"),
            (bound_graph(graph(), start=wrong_load, end=wrong_load), "SOURCE_MISMATCH"),
        )
        for artifact, binding in cases:
            with self.subTest(binding=binding, artifact=artifact):
                checks = self.call(network=artifact)["checks"]
                tail = checks["existing_tail"]
                self.assertEqual(tail["status"], "SOURCE_UNBOUND")
                self.assertIsNone(tail["saved_tail"])
                hint = tail["unbound_hints"][0]
                self.assertEqual(hint["source"][0]["binding"], binding)
                self.assertEqual(hint["saved_tail"], [[3, 1], [40, 0]])
                self.assertEqual(checks["obstacles_and_protected_entities"]["status"], "SOURCE_UNBOUND")


if __name__ == "__main__":
    unittest.main()
