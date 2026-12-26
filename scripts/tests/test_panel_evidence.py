import copy
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import panel_evidence
from source_contract import UNOBSERVABLE
from test_capture_snapshot import FakeBridge, cap as capture_snapshot
from test_city_facts import at, facts_block, outlet, pump, rows, water


WIND = "downwind_weather_temperature"
POWER = "substation_loads_hv_ring_40mw"
WATER = "water_intake_sewage_flow"


def sample_snapshot(*, scan_voltage=False, include_edge=True):
    # FakeBridge injects all endpoints. The false synthetic flag exercises the real snapshot shape.
    wind = {"speed": 0.3, "towardDegrees": 90}
    climate = {"averageSurfaceWind": wind, "prevailingWind": {"speed": 0, "towardDegrees": None},
               "windGrid": [{"x": x, "z": z, "wind": wind} for x in range(8) for z in range(8)]}
    intake = pump("surface", intakePosition={"x": 1, "y": 2, "z": 3}, flowTowardDegrees=None, flowSpeed=0)
    bridge = FakeBridge(20, 20, 5, facts=facts_block(climate=climate,
                                                    water=water(pumps={"count": 1, "items": rows(intake)})))
    bridge.facts["cityName"] = bridge.blocks["state"]["cityName"]
    bridge.blocks["state"]["session"] = {"sessionGuid": "fixture-session-A", "loadGeneration": 2,
                                          "instigatorGuid": "fixture-save-A", "loadedFrameIndex": 2000,
                                          "editsSinceCheckpoint": 3}

    def fetch(path, params):
        if path != "/city/road-graph" or params.get("query") != "High-voltage":
            return bridge.fetch(path, params)
        edge = {"road": {"index": 9, "version": 1}, "prefab": "High-voltage Ground Cable",
                "startNode": 13, "endNode": 24, "start": {"x": 1, "y": 2, "z": 3},
                "end": {"x": 4, "y": 5, "z": 6}}
        area = {key: params[key] for key in ("x", "z", "radius")}
        hits = [edge] if include_edge and math.hypot(area["x"] - 2.5, area["z"] - 4.5) <= area["radius"] else []
        return {"area": area, "roadsMatched": len(hits), "roads": hits,
                "note": "every network with nets=all, whose midpoint is in the area"}

    snapshot, receipt = capture_snapshot.capture(save_id="save-1", run_id="run-1", revision="1", fetch=fetch,
                                                 high_voltage_edges=scan_voltage)
    if not receipt["ok"]:
        raise AssertionError(receipt)
    # On disk, two snapshot sections cannot share a mutable session dictionary.
    return json.loads(json.dumps(snapshot))


def section(snapshot, key):
    return snapshot["city_facts"]["sections"][key]["data"]


class PanelEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = sample_snapshot()

    def evidence(self, key):
        return panel_evidence.report(self.snapshot)["metrics"][key]["bridge_evidence"]

    def test_qualified_frame_keeps_original_metrics_unknown(self):
        original = copy.deepcopy(self.snapshot)
        report = panel_evidence.report(self.snapshot)
        self.assertEqual(report["identity"], {"city": "新港", "save_id": "save-1", "run_id": "run-1",
                                              "synthetic": False, "revision": "1"})
        self.assertEqual(report["versions"], {"game": "1.7.0f1", "bridge": "0.9.0-searoc.2"})
        self.assertEqual(report["capture"]["status"], "QUALIFIED_PAUSED_FRAME")
        self.assertEqual(report["capture"]["frame_index"], 5000)
        self.assertEqual(report["capture"]["bridge_session"]["end"]["loadGeneration"], 2)
        self.assertEqual(set(report["metrics"]), {WIND, POWER, WATER})
        self.assertTrue(all(metric["status"] == UNOBSERVABLE for metric in report["metrics"].values()))
        wind = report["metrics"][WIND]["bridge_evidence"]
        self.assertEqual(wind["map_surface_mean"]["toward_degrees"], 90)
        self.assertEqual(wind["map_edge_inflow"]["status"], "STILL_OR_BELOW_RESOLUTION")
        self.assertEqual(len(wind["surface_sample_grid"]["samples"]), 64)
        points = report["metrics"][WATER]["bridge_evidence"]
        self.assertEqual(points["intakes"]["items"][0]["flow"]["status"], "STILL_OR_BELOW_RESOLUTION")
        self.assertEqual(points["outfalls"]["items"][0]["flow"]["toward_degrees"], 180)
        self.assertIn("自身出水", points["limits"])
        self.assertEqual(self.snapshot, original)

    def test_unqualified_inputs_do_not_yield_readings(self):
        cases = {
            "synthetic": lambda snap: snap.update(synthetic=True),
            "running": lambda snap: snap["state"]["simulation"].update(paused=False),
            "advanced": lambda snap: snap["coverage"].update(end_frame=5001),
            "end unpaused": lambda snap: snap["coverage"].update(end_paused=False),
            "no session": lambda snap: snap["coverage"].pop("session_end"),
            "same name reloaded": lambda snap: snap["coverage"]["session_end"].update(loadGeneration=3),
            "checkpoint edited": lambda snap: snap["coverage"]["session_end"].update(editsSinceCheckpoint=4),
            "wrong initial session": lambda snap: snap["state"]["session"].update(loadGeneration=3),
            "other facts frame": lambda snap: snap["city_facts"].update(frameIndex=5001),
            "facts were running": lambda snap: snap["city_facts"].update(simulationPaused=False),
            "stale": lambda snap: snap["city_facts"].update(stalenessWarning="waiting for simulation"),
            "wrong city": lambda snap: snap["city_facts"].update(cityName="another city"),
            "conflicting identity": lambda snap: snap.update(identity={"run_id": "other"}),
            "missing identity": lambda snap: snap.pop("save_id"),
            "zero revision": lambda snap: snap.update(revision="0"),
            "scope": lambda snap: snap["coverage"].update(scope="area"),
            "incomplete": lambda snap: snap["coverage"].update(complete=False),
            "full claim lacks block": lambda snap: snap.pop("road_graph"),
            "old bridge": lambda snap: snap["city_facts"].update(bridgeVersion="0.9.0-searoc.1"),
            "no facts": lambda snap: snap.pop("city_facts"),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                snapshot = copy.deepcopy(self.snapshot)
                mutate(snapshot)
                report = panel_evidence.report(snapshot)
                self.assertNotEqual(report["capture"]["status"], "QUALIFIED_PAUSED_FRAME")
                self.assertTrue(report["capture"]["reasons"])
                self.assertTrue(all("bridge_evidence" not in row for row in report["metrics"].values()))

    def test_optional_panel_block_must_match_when_present(self):
        facts = self.snapshot["city_facts"]
        keys = ("gameVersion", "bridgeVersion", "cityName", "frameIndex", "framesSinceLoad", "simulationPaused")
        self.snapshot["panel_readings"] = {key: facts[key] for key in keys}
        self.snapshot["panel_readings"].update(schemaVersion=1, views={}, resourceIds={})
        self.assertEqual(panel_evidence.report(self.snapshot)["capture"]["status"], "QUALIFIED_PAUSED_FRAME")
        self.snapshot["panel_readings"]["gameVersion"] = "different-build"
        report = panel_evidence.report(self.snapshot)
        self.assertEqual(report["capture"]["status"], "UNQUALIFIED_FRAME")
        self.assertNotIn("bridge_evidence", report["metrics"][WIND])

    def test_partial_wind_grid_does_not_discard_an_independent_mean(self):
        climate = section(self.snapshot, "climate")
        climate["windGrid"].pop()
        wind = self.evidence(WIND)
        self.assertEqual(wind["map_surface_mean"]["status"], "OBSERVED")
        self.assertEqual(wind["surface_sample_grid"]["status"], "INCOMPLETE")
        self.assertNotIn("samples", wind["surface_sample_grid"])

    def test_failed_wind_section_preserves_bridge_error_without_losing_other_sections(self):
        failure = {"source": "WindSystem", "error": "InvalidOperationException: wind query failed"}
        self.snapshot["city_facts"]["sections"]["climate"] = {"ok": False, **failure}
        evidence = panel_evidence.report(self.snapshot, "GetCursorPos failed")
        self.assertEqual(evidence["panel_error_text"], "GetCursorPos failed")
        self.assertEqual(evidence["metrics"][WIND]["bridge_section_failure"], failure)
        self.assertEqual(evidence["metrics"][WATER]["bridge_evidence"]["outfalls"]["positions_observed"], 1)

    def test_transformer_directions_and_capacity_do_not_prove_topology(self):
        power = section(self.snapshot, "electricity")
        power["transformers"] = {"count": 4, "items": rows(
            at(1, capacity=400_000, throughput=100_000, loadPercent=25, stepsDown=True),
            at(2, capacity=400_000, throughput=100_000, loadPercent=25, stepsDown=False),
            at(3, capacity=400_000, throughput=0, loadPercent=0, stepsDown=None),
            at(4, capacity=400_000, throughput=None, loadPercent=None, stepsDown=None),
        )}
        evidence = self.evidence(POWER)
        self.assertEqual(evidence["high_voltage_network"]["status"], UNOBSERVABLE)
        first, second, third, fourth = evidence["transformers"]["items"]
        self.assertEqual((first["capacity_mw"], first["throughput_mw"], first["load_percent"]), (40, 10, 25))
        self.assertEqual(first["flow_direction"], "high_to_low")
        self.assertEqual(second["flow_direction"], "low_to_high")
        self.assertEqual(third["direction_status"], "NO_FLOW")
        self.assertEqual(fourth["load_status"], "UNAVAILABLE")
        self.assertIsNone(fourth["flow_direction"])
        self.assertIsNone(fourth["throughput_mw"])
        power["transformers"]["items"]["truncated"] = True
        listing = self.evidence(POWER)["transformers"]
        self.assertEqual(listing["status"], "TRUNCATED")
        self.assertNotIn("items", listing)
        power["transformers"] = {"count": 2, "items": rows(at(1), at(1))}
        self.assertEqual(self.evidence(POWER)["transformers"]["status"], "INCOMPLETE")

    def test_scoped_physical_edges_require_matching_capture_binding(self):
        self.snapshot = sample_snapshot(scan_voltage=True)
        block = self.snapshot["high_voltage_edges"]
        network = self.evidence(POWER)["high_voltage_network"]
        self.assertEqual(network["status"], "OBSERVED")
        self.assertEqual(network["items"][0]["prefab"], "High-voltage Ground Cable")
        self.assertGreater(len(network["scope"]["used_scan_circles"]), 1)
        self.assertEqual(panel_evidence.report(self.snapshot)["metrics"][POWER]["status"], UNOBSERVABLE)
        block["observation"]["end"]["load_identity"]["loadGeneration"] = 3
        network = self.evidence(POWER)["high_voltage_network"]
        self.assertEqual(network["status"], UNOBSERVABLE)
        self.assertNotIn("items", network)

    def test_empty_edge_list_requires_complete_scope_and_matching_page_keys(self):
        self.snapshot = sample_snapshot(scan_voltage=True, include_edge=False)
        self.assertEqual(self.evidence(POWER)["high_voltage_network"]["status"], "EMPTY")
        self.snapshot["high_voltage_edges"]["queries"][0]["pages"].pop()
        self.assertEqual(self.evidence(POWER)["high_voltage_network"]["status"], UNOBSERVABLE)

        self.snapshot = sample_snapshot(scan_voltage=True)
        self.snapshot["high_voltage_edges"]["edges"] = []
        self.assertEqual(self.evidence(POWER)["high_voltage_network"]["status"], UNOBSERVABLE)

    def test_water_facilities_with_null_points_are_reported_and_never_counted_as_empty(self):
        data = section(self.snapshot, "water")
        data["outlets"] = {"count": 2, "items": rows(
            at(31, prefab="SewageOutlet01", outfallPosition=None, flowTowardDegrees=None, flowSpeed=None),
            at(32, prefab="TreatmentPlant01", outfallPosition=None, flowTowardDegrees=None, flowSpeed=None),
        )}
        outfalls = self.evidence(WATER)["outfalls"]
        self.assertEqual((outfalls["status"], outfalls["inventory_count"], outfalls["positions_observed"]),
                         ("COMPLETE", 2, 0))
        self.assertEqual(outfalls["items"][0]["entity"]["index"], 31)
        self.assertEqual(outfalls["items"][0]["prefab"], "SewageOutlet01")
        self.assertTrue(all(row["position"] is None and row["flow"]["status"] == "UNAVAILABLE"
                            for row in outfalls["items"]))
        data["outlets"] = {"count": 0, "items": rows()}
        self.assertEqual(self.evidence(WATER)["outfalls"]["status"], "EMPTY")
        data["outlets"] = {"count": 0, "items": None}
        self.assertEqual(self.evidence(WATER)["outfalls"]["status"], "UNAVAILABLE")
        data["outlets"] = {"count": 2, "items": rows(outlet(), outlet())}
        self.assertEqual(self.evidence(WATER)["outfalls"]["status"], "INCOMPLETE")

    def test_cli_preserves_panel_error_and_never_writes_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paused.json"
            text = json.dumps(self.snapshot)
            path.write_text(text, encoding="utf-8")
            error = Path(directory) / "panel-error.txt"
            message = "GetCursorPos failed: 拒绝访问。 (0x80070005)\r\n截图全黑。\r\n"
            error.write_bytes(message.encode("utf-8"))
            command = [sys.executable, str(Path(panel_evidence.__file__)), "--input", str(path),
                       "--panel-error", str(error)]
            done = subprocess.run(command, capture_output=True, check=True)
            report = json.loads(done.stdout)
            self.assertEqual(report["capture"]["status"], "QUALIFIED_PAUSED_FRAME")
            self.assertEqual(report["panel_error_text"], message)
            self.assertEqual(path.read_text(encoding="utf-8"), text)
            self.assertEqual({file.name for file in path.parent.iterdir()}, {"paused.json", "panel-error.txt"})

            path.write_text(json.dumps({**self.snapshot, "synthetic": True}), encoding="utf-8")
            unknown = json.loads(subprocess.run(command, capture_output=True, check=True).stdout)
            self.assertEqual(unknown["capture"]["status"], "SYNTHETIC_ONLY")
            self.assertTrue(all("bridge_evidence" not in metric for metric in unknown["metrics"].values()))


if __name__ == "__main__":
    unittest.main()
