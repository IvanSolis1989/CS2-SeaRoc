"""采集器回归：用一座按真实端点上限应答的假桥，验证大城市能取全、取不全时如实阻断。"""
import http.client
import io
import json
import math
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_guard  # noqa: E402
import capture_snapshot as cap  # noqa: E402
import city_facts  # noqa: E402
import run_audit  # noqa: E402
import source_contract as sc  # noqa: E402
import validate_snapshot_schema as schema  # noqa: E402
import work_order_lock  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "source_aligned_sample.json"
WORLD = {"worldMin": -7168, "worldMax": 7168}
GRAPH_NOTE = "roads = road segments (every network with nets=all) whose midpoint is in the area"
SESSION = {"sessionGuid": "test-city", "loadGeneration": 3, "instigatorGuid": "test-save",
           "loadedFrameIndex": 120, "editsSinceCheckpoint": 5}


def ref(index):
    return {"index": index, "version": 1}


def power_edge(index, prefab, x, z, length=40):
    return {"road": {"index": index, "version": 7}, "prefab": prefab, "startNode": 15, "endNode": 28,
            "start": {"x": x, "y": -10, "z": z}, "end": {"x": x + length, "y": 15, "z": z}}


FACTS = {"schemaVersion": 1, "gameVersion": "1.7.0f1", "bridgeVersion": "test", "frameIndex": 5000, "sections": {}}
PANELS = {"schemaVersion": 1, "gameVersion": "1.7.0f1", "bridgeVersion": "test", "frameIndex": 5000,
          "views": {"garbage": {"ok": True, "refreshed": True, "values": {"garbageInfo.capacity": 0.0}},
                    "police": {"ok": False, "error": "InvalidOperationException: x"}}, "resourceIds": {}}


class FakeBridge:
    """按锁定源码的参数截断规则应答：limit 与 radius 会被夹到端点上限。

    facts 给出 /city/facts 的应答时模拟候选桥，路网图同时认识 curves；为 None 时模拟旧桥。
    panels 同理对应 /city/panels；tracks 是只在 nets=all 时出现的轨道条数。
    """

    def __init__(self, buildings=1800, roads=1300, stops=700, facts=None, planning=False, panels=None, tracks=0):
        base = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.blocks, self.facts, self.frame, self.calls = base, facts, 5000, []
        self.advance_frames, self.hidden_buildings, self.fail = 0, 0, {}
        self.speed = 0.0  # 倍速；0 是暂停，大于 0 时每读一次状态帧号往前走
        self.forced = None  # forcedPause："popup" / "unfocused"
        self.planning = planning  # False 模拟旧桥：三个总规输入块一律 404
        # 建筑集中在一小片市中心，外加零散的远郊，逼出多级细分。
        self.buildings = [
            {"entity": ref(10_000 + i), "prefab": "EU_ResidentialLow01_L1_2x2",
             "position": self._spot(i, buildings, 700.0)} for i in range(buildings)]
        self.roads = []
        for i in range(roads):
            p = self._spot(i, roads, 6800.0)
            self.roads.append({"road": ref(50_000 + i), "prefab": "Small Road", "startNode": i, "endNode": i + 1,
                               "start": {"x": p["x"], "y": 10.0, "z": p["z"]},
                               "end": {"x": p["x"] + 40.0, "y": 10.0, "z": p["z"]},
                               "length": 40, "partOfBuilding": False, "flowPercent": 90, "volume": 12})
        self.panels = panels
        self.power_edges = []
        self.tracks = [{"road": ref(70_000 + i), "prefab": "Double Train Track", "startNode": 9000 + i, "endNode": 9001 + i,
                        "start": {"x": p["x"], "y": 10.0, "z": p["z"]}, "end": {"x": p["x"] + 40.0, "y": 10.0, "z": p["z"]},
                        "length": 40, "partOfBuilding": False, "flowPercent": None, "volume": None}
                       for i in range(tracks) for p in [self._spot(i, tracks, 700.0)]]
        self.stops = [{"entity": ref(90_000 + i), "type": "bus", "passenger": True, "cargo": False,
                       "position": self._spot(i, stops, 5000.0), "prefab": "Bus Stop", "lines": []}
                      for i in range(stops)]

    @staticmethod
    def _spot(i, n, spread):
        angle, r = i * 2.399963, spread * math.sqrt((i + 0.5) / n)
        return {"x": round(r * math.cos(angle), 2), "z": round(r * math.sin(angle), 2)}

    @staticmethod
    def _controls(road, bend=0.0):
        """端点三等分处的贝塞尔控制点；bend 让中段向 +z 鼓出。"""
        a, d = road["start"], road["end"]
        return [value for t in (1 / 3, 2 / 3)
                for value in (a["x"] + (d["x"] - a["x"]) * t, 10.0, a["z"] + (d["z"] - a["z"]) * t + bend)]

    @staticmethod
    def _near(items, at, q, max_radius):
        if "x" not in q:
            return items
        x, z = float(q["x"]), float(q["z"])
        radius = min(float(q["radius"]), max_radius)
        return [i for i in items if math.hypot(at(i)[0] - x, at(i)[1] - z) <= radius]

    def fetch(self, path, params):
        q = {k: str(v) for k, v in params.items()}
        self.calls.append((path, q))
        if path in self.fail:
            raise self.fail[path]
        limit = int(q.get("limit", 100))
        pos = lambda i: (i["position"]["x"], i["position"]["z"])  # noqa: E731
        mid = lambda r: ((r["start"]["x"] + r["end"]["x"]) / 2, r["start"]["z"])  # noqa: E731
        if path == "/state":
            state = json.loads(json.dumps(self.blocks["state"]))
            state["simulation"].update(frameIndex=self.frame, paused=self.speed <= 0, selectedSpeed=self.speed,
                                       forcedPause=self.forced)
            self.frame += self.advance_frames + (60 if self.speed > 0 else 0)
            return state
        if path == "/city/buildings":
            named = [b for b in self.buildings if q.get("query", "") in b["prefab"]]
            items = named[:min(limit, 500)]
            return {"totalMatches": len(self.buildings) + self.hidden_buildings, "returned": len(items),
                    "buildings": items}
        if path == "/city/buildings/near":
            hits = self._near(self.buildings, pos, q, 1000.0)
            return {"matched": len(hits), "buildings": hits[:min(limit, 300)]}
        if path == "/city/roads":
            hits = self._near(self.roads, mid, q, math.inf)[:]
            page = [{"entity": r["road"], **{k: r[k] for k in ("prefab", "start", "end", "length")}}
                    for r in hits[:min(limit, 500)]]
            return {"totalMatches": len(hits), "returned": len(page), "roads": page}
        if path == "/city/road-graph":
            nets = self.roads + (self.tracks + self.power_edges if q.get("nets") == "all" else [])
            hits = self._near([n for n in nets if q.get("query", "").casefold() in n["prefab"].casefold()], mid, q, 2000.0)
            page = hits[:min(limit, 3000)]
            nodes = [{"node": ref(i), "position": {"x": 0, "y": 0, "z": 0}, "roadsConnected": 1,
                      "segmentsConnected": 1, "trafficLights": False} for r in page for i in (r["startNode"], r["endNode"])]
            graph = {"area": {k: float(q[k]) for k in ("x", "z", "radius")}, "roadsMatched": len(hits),
                     "roads": page, "junctions": nodes, "note": GRAPH_NOTE}
            if self.facts and q.get("curves") == "true":
                graph["curves"] = [self._controls(r) for r in page]
            return graph
        if path == "/city/traffic":
            return {**self.blocks["traffic"], "area": None, "roadsInArea": len(self.roads)}
        if path == "/transit/stops":
            hits = self._near(self.stops, pos, q, math.inf)
            return {"totalMatches": len(hits), "returned": min(len(hits), limit), "stops": hits[:limit]}
        if path == "/city/terrain":
            return {"resolution": 16, **WORLD, "cellSize": 896.0, "heights": [10.0] * 256, "waterDepths": [0.0] * 256}
        if path == "/city/gridmap":
            return {"layer": q["layer"], "textureSize": 16, **WORLD, "cellSize": 896.0, "unit": "x", "values": [0] * 256}
        if path == "/city/statistics":
            return {"type": q["type"], "parameter": 0, "current": 3, "values": [3], "frames": [1]}
        if path in ("/city/tiles/list", "/city/resources", "/city/outside-connections"):
            if path == "/city/resources" and q["resource"] == "ore":
                return self.blocks["resources"]
            if not self.planning:
                raise cap.CaptureError(f"{path}: bridge returned HTTP 404")
            if path == "/city/resources":
                return {**self.blocks["resources"], "resource": q["resource"]}
            if path == "/city/tiles/list":
                tile = {"entity": ref(1), "owned": True, "bounds": {"minX": 0, "minZ": 0, "maxX": 623, "maxZ": 623}}
                return {"totalMatches": 1, "returned": 1, "tiles": [tile]}
            gate = {"entity": ref(2), "types": ["Road"], "position": {"x": -7168.0, "y": 0, "z": 0.0}, "node": None}
            return {"count": 1, "items": [gate]}
        if path == "/city/facts":
            if not self.facts:
                raise cap.CaptureError("/city/facts: bridge returned HTTP 404")
            return self.facts
        if path == "/build/specialized-area/list":
            if not self.planning:
                raise cap.CaptureError("/build/specialized-area/list: bridge returned HTTP 404")
            return {"note": "x", "placeholders": [{"name": "Ore Area Placeholder", "type": "ore"}], "existingAreas": []}
        if path == "/city/panels":
            if not self.panels:
                raise cap.CaptureError("/city/panels: bridge returned HTTP 404")
            return self.panels
        block = {"/city/overview": "city_overview", "/city/budget": "budget", "/city/demand": "demand",
                 "/city/services": "services", "/city/labor": "labor", "/city/zoning": "zoning",
                 "/city/notifications": "notifications", "/city/vehicles": "vehicles",
                 "/city/production": "production", "/transit/lines": "transit_lines",
                 "/city/taxes": "taxes", "/city/policies": "policies", "/city/service-budgets": "service_budgets",
                 "/districts": "districts", "/city/tiles": "tiles_info", "/city/loan": "loan", "/city/fees": "fees",
                 "/ui/popups": "popups", "/zones": "zone_types"}[path]
        return self.blocks[block]


def run(bridge, **options):
    return cap.capture(save_id="save-1", run_id="run-1", revision="1", fetch=bridge.fetch, **options)


class CaptureSnapshotTests(unittest.TestCase):
    def test_one_rejected_statistic_does_not_drop_the_others(self):
        bridge = FakeBridge()
        real = bridge.fetch

        def fetch(path, params):
            if params.get("type") == "Money":
                raise cap.CaptureError("/city/statistics: bridge returned HTTP 400")
            return real(path, params)

        bridge.fetch = fetch
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        self.assertNotIn("Money", snapshot["statistics"])
        self.assertIn("LodgingTotal", snapshot["statistics"])

    def test_city_beyond_every_endpoint_cap_is_captured_whole(self):
        bridge = FakeBridge()
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["problems"], [])
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        for block, items, expected in (("buildings", "buildings", bridge.buildings), ("roads", "roads", bridge.roads),
                                       ("road_graph", "roads", bridge.roads), ("transit_stops", "stops", bridge.stops)):
            field = "road" if block == "road_graph" else "entity"
            source = "road" if block in ("roads", "road_graph") else "entity"
            got = [i[field]["index"] for i in snapshot[block][items]]
            self.assertEqual(sorted(got), sorted(i[source]["index"] for i in expected), block)
        self.assertTrue(schema.validate(snapshot, scope="full")["full_city_coverage"])

    def test_full_audit_accepts_the_captured_snapshot_as_whole_city(self):
        snapshot, _ = run(FakeBridge())
        with tempfile.TemporaryDirectory() as temp:
            result = run_audit.run(data=snapshot, suite="full", mode_arg="finite", save_id="save-1",
                                   synthetic=False, revision="1", state_profile=Path(temp) / "profile.json",
                                   timeseries=Path(temp) / "none.jsonl", out_dir=temp)
        self.assertEqual(result["sample_or_full"], "full")
        self.assertTrue(result["pipeline_ok"])
        self.assertNotIn("COVERAGE_NOT_FULL", result["build_blockers"])

    def test_planning_blocks_are_optional_and_kept_when_the_bridge_has_them(self):
        old, receipt = run(FakeBridge(buildings=20, roads=20, stops=5))
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        self.assertIn("zone_types", old)  # 区划目录旧桥也有，总规按它查区划名
        self.assertTrue(old["zone_types"]["zones"])
        for name in ("map_tiles", "resource_maps", "outside_connections", "specialized_areas"):
            self.assertNotIn(name, old)
            self.assertTrue(any(note.startswith(f"{name}:") for note in receipt["notes"]), name)
        new, receipt = run(FakeBridge(buildings=20, roads=20, stops=5, facts=FACTS, planning=True, panels=PANELS))
        self.assertEqual((receipt["status"], receipt["notes"]), ("CAPTURED_FULL", []))
        self.assertEqual(sorted(new["resource_maps"]), ["fertility", "fish", "forest", "oil"])
        self.assertEqual(new["outside_connections"]["items"][0]["types"], ["Road"])
        self.assertTrue(schema.validate(new, scope="full")["full_city_coverage"])
        for name, broken in (("map_tiles", {"totalMatches": 1, "returned": 1, "tiles": [{"owned": True}]}),
                             ("resource_maps", {"oil": {"resolution": 2, "values": [0]}}),
                             ("outside_connections", {"count": 2, "items": []}),
                             ("specialized_areas", {"placeholders": {}, "existingAreas": []})):
            errors = schema.validate({**new, name: broken}, scope="full")["errors"]
            self.assertTrue(any(name in str(e) for e in errors), (name, errors))

    def test_running_simulation_is_never_declared_complete(self):
        bridge = FakeBridge(buildings=20, roads=20, stops=5)
        bridge.advance_frames = 60
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
        self.assertIn("暂停", receipt["problems"][0])
        self.assertFalse(schema.validate(snapshot, scope="full")["full_city_coverage"])

    def test_missing_entities_and_failed_blocks_stay_visible(self):
        short = FakeBridge()
        short.hidden_buildings = 7
        _, receipt = run(short)
        self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
        self.assertTrue(any("buildings.totalMatches=1807" in p for p in receipt["problems"]), receipt["problems"])

        broken = FakeBridge(buildings=20, roads=20, stops=5)
        broken.fail = {"/city/labor": cap.CaptureError("bridge returned HTTP 500"),
                       "/city/loan": cap.CaptureError("bridge returned HTTP 500")}
        snapshot, receipt = run(broken)
        self.assertNotIn("labor", snapshot)
        self.assertTrue(any(p.startswith("labor:") for p in receipt["problems"]))
        self.assertTrue(any(n.startswith("loan:") for n in receipt["notes"]))
        self.assertFalse(any("loan" in p for p in receipt["problems"]))

    def test_the_receipt_names_failed_reads_and_reports_their_counts_as_unknown(self):
        facts = {"schemaVersion": 1, "frameIndex": 5000,
                 "sections": {"water": {"ok": True, "data": {}}, "parking": {"ok": False, "error": "boom"}}}
        snapshot, receipt = run(FakeBridge(20, 20, 5, facts=facts))
        self.assertEqual(receipt["city_facts_failed_sections"], ["parking"])
        self.assertNotIn("city_facts", receipt["failed_blocks"])
        self.assertEqual(receipt["counts"]["buildings"], 20)

        broken = FakeBridge(20, 20, 5)
        broken.fail = {"/city/buildings": cap.CaptureError("bridge returned HTTP 500")}
        snapshot, receipt = run(broken)
        self.assertIn("buildings", receipt["failed_blocks"])
        self.assertIsNone(receipt["counts"]["buildings"])
        self.assertEqual(receipt["counts"]["roads"], 20)

    def test_building_beyond_the_swept_area_is_kept_from_the_first_page(self):
        bridge = FakeBridge()
        bridge.buildings[0] = {**bridge.buildings[0], "position": {"x": 191.2, "y": 592.5, "z": 17786.8}}
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_FULL", receipt["problems"])
        self.assertIn(bridge.buildings[0]["entity"], [b["entity"] for b in snapshot["buildings"]["buildings"]])

    def test_building_beyond_the_swept_area_and_the_first_page_is_found_by_name(self):
        bridge = FakeBridge()
        bridge.buildings[-1] = {**bridge.buildings[-1], "prefab": "RuinsStoneCairns02",
                                "position": {"x": 191.2, "y": 592.5, "z": 17786.8}}
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_FULL", receipt["problems"])
        self.assertIn(bridge.buildings[-1]["entity"], [b["entity"] for b in snapshot["buildings"]["buildings"]])

    def test_a_full_icon_count_is_enough_when_only_the_icon_list_is_cut(self):
        bridge = FakeBridge(20, 20, 5)
        icons = [{"type": "HighRent"}] * 500
        for counts, status in (({"HighRent": 700, "Garbage": 1}, "CAPTURED_FULL"), ({"HighRent": 500}, "CAPTURED_INCOMPLETE")):
            bridge.blocks["notifications"].update(total=701, returned=500, notifications=icons, countsByType=counts)
            self.assertEqual(run(bridge)[1]["status"], status)

    def test_ship_routes_survive_the_split_by_type(self):
        bridge = FakeBridge(20, 20, 5)
        lines = [{"entity": ref(80_000 + i), "type": kind} for i, kind in
                 enumerate(["ship"] + ["bus"] * 150 + ["train"] * 60)]
        answer = bridge.fetch

        def fetch(path, params, **kwargs):
            if path != "/transit/lines":
                return answer(path, params, **kwargs)
            hits = [line for line in lines if params.get("type") in (None, line["type"])]
            return {"totalMatches": len(hits), "returned": min(len(hits), 200), "lines": hits[:200]}

        bridge.fetch = fetch
        snapshot, receipt = run(bridge)
        self.assertEqual((receipt["status"], len(snapshot["transit_lines"]["lines"])), ("CAPTURED_FULL", 211))

    def test_building_while_paused_is_noticed(self):
        def add_building(bridge):
            bridge.buildings.append({**bridge.buildings[0], "entity": ref(19_999)})

        def replace_road(bridge):
            bridge.roads[0] = {**bridge.roads[0], "road": ref(59_999)}

        for change, trigger in ((add_building, "/city/facts"), (replace_road, "/city/road-graph")):
            bridge = FakeBridge(20, 20, 5)
            answer, done = bridge.fetch, []

            def fetch(path, params, **kwargs):
                if path == trigger and not done:
                    done.append(change(bridge))
                return answer(path, params, **kwargs)

            bridge.fetch = fetch
            receipt = run(bridge)[1]
            self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
            self.assertIn("被改动", receipt["problems"][0])

    def test_zoning_cells_are_captured_only_when_asked(self):
        bridge = FakeBridge(buildings=50, roads=40, stops=10)
        block = {"zones": ["Office Low"], "cells": [[4, 4, 0, False]]}
        fetch = lambda path, params: block if path == "/city/zoning/cells" else bridge.fetch(path, params)  # noqa: E731
        for asked, got in ((False, None), (True, block)):
            snapshot, _ = cap.capture(save_id="s", run_id="r", revision="1", fetch=fetch, zoning_cells=asked)
            self.assertEqual(snapshot.get("zoning_cells"), got)
            self.assertNotIn("zoning_cells", " ".join(schema._check_source(snapshot)[0]))  # 带上这一块不能把体检拦了

    def test_city_facts_are_optional(self):
        old, receipt = run(FakeBridge(20, 20, 5))
        self.assertFalse(receipt["city_facts"])
        self.assertNotIn("controls", old["road_graph"]["roads"][0])
        new, receipt = run(FakeBridge(20, 20, 5, facts=FACTS))
        self.assertTrue(receipt["city_facts"])
        self.assertTrue(all(len(r["controls"]) == 6 for r in new["road_graph"]["roads"]))

    def test_panel_readings_are_optional_and_must_belong_to_the_same_capture(self):
        old, receipt = run(FakeBridge(20, 20, 5, facts=FACTS))
        self.assertEqual((receipt["status"], receipt["panel_readings"]), ("CAPTURED_FULL", False))
        self.assertTrue(any(n.startswith("panel_readings:") for n in receipt["notes"]), receipt["notes"])
        self.assertNotIn("panel_readings", old)
        new, receipt = run(FakeBridge(20, 20, 5, facts=FACTS, panels=PANELS))
        self.assertEqual((receipt["status"], receipt["panel_readings"]), ("CAPTURED_FULL", True))
        self.assertEqual(new["panel_readings"], PANELS)
        for change in ({"schemaVersion": 2}, {"frameIndex": 4999}, {"bridgeVersion": "other"}, {"gameVersion": "1.7.1f1"},
                       {"views": []}, {"views": {"garbage": {"ok": True}}}, {"views": {"garbage": {"values": {}}}}):
            errors = schema.validate({**new, "panel_readings": {**PANELS, **change}}, scope="full")["errors"]
            self.assertTrue(any("panel_readings" in str(e) for e in errors), change)

    def test_existing_tracks_are_captured_whole_and_stay_out_of_the_road_graph(self):
        bridge = FakeBridge(20, 20, 5, facts=FACTS, tracks=3200)  # 超过单次 3000 条的上限，必须再细分
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        rail = snapshot["rail_graph"]
        self.assertEqual((rail["roadsMatched"], len({r["road"]["index"] for r in rail["roads"]})), (3200, 3200))
        self.assertTrue(all(r["prefab"] == "Double Train Track" and len(r["controls"]) == 6 for r in rail["roads"]))
        self.assertEqual({r["prefab"] for r in snapshot["road_graph"]["roads"]}, {"Small Road"})
        self.assertEqual(set(rail), set(snapshot["road_graph"]))
        for broken in ({**rail, "roadsMatched": 1}, {**rail, "roads": [{"road": ref(1)}]}, {"roads": []}, []):
            errors = schema.validate({**snapshot, "rail_graph": broken}, scope="full")["errors"]
            self.assertTrue(any("rail_graph" in str(e) for e in errors), errors)

    def test_a_failed_track_read_does_not_spoil_the_capture(self):
        bridge = FakeBridge(20, 20, 5)
        answer = bridge.fetch

        def fetch(path, params, **kwargs):
            if params.get("nets") == "all":
                raise cap.CaptureError("bridge returned HTTP 500")
            return answer(path, params, **kwargs)

        bridge.fetch = fetch
        snapshot, receipt = run(bridge)
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        self.assertNotIn("rail_graph", snapshot)
        self.assertTrue(any(n.startswith("rail_graph:") for n in receipt["notes"]), receipt["notes"])

    def test_audit_never_sees_the_panel_or_track_blocks(self):
        snapshot, _ = run(FakeBridge(20, 20, 5, facts=FACTS, panels=PANELS, tracks=5))
        view = run_audit.source_contract.normalize_snapshot(snapshot)
        for name in ("panel_readings", "rail_graph"):
            self.assertIn(name, snapshot)
            self.assertNotIn(name, view)
            self.assertNotIn(name, view["_source"])

    def test_paged_high_voltage_edges_are_opt_in_and_preserve_actual_endpoints(self):
        bridge = FakeBridge(20, 20, 5, facts=FACTS)
        bridge.blocks["state"]["session"] = SESSION
        air = power_edge(81_001, "High-voltage Line", -10_000, 76, length=20_000)
        cable = power_edge(81_002, "high-voltage ground cable", -100, -100)
        bridge.power_edges = [air, cable, power_edge(81_003, "High-voltage Line Custom", 0, 0),
                              power_edge(81_004, "Low-voltage Ground Cable", 0, 0),
                              power_edge(81_005, "High-voltage Line", 10_000, 0)]
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        normal, receipt = run(bridge)
        self.assertNotIn(name, normal)
        self.assertNotIn(name, receipt["counts"])
        self.assertFalse(any(params.get("query") == "High-voltage" for _, params in bridge.calls))
        self.assertEqual(normal["coverage"]["session_start"], SESSION)
        self.assertEqual(normal["coverage"]["session_end"], SESSION)
        self.assertIs(normal["coverage"]["start_paused"], True)
        self.assertIs(normal["coverage"]["end_paused"], True)

        snapshot, receipt = run(bridge, high_voltage_edges=True)
        block = snapshot[name]
        self.assertEqual((receipt["status"], receipt["counts"][name], block["status"]), ("CAPTURED_FULL", 2, "OBSERVED"))
        self.assertCountEqual(block["edges"], [air, cable])
        self.assertEqual(block["scope"], {"covered_box": {"min_x": -8192, "max_x": 8192, "min_z": -8192, "max_z": 8192},
                                          "selection": "curve_midpoint_in_scan_circles", "coordinate_unit": "m"})
        query = block["queries"][0]
        self.assertEqual((query["nets"], query["query"], query["note"]), ("all", "High-voltage", GRAPH_NOTE))
        self.assertEqual(len(query["pages"]), 36)
        self.assertTrue(all(p["used"] and p["roadsMatched"] == p["returned"] for p in query["pages"]))
        self.assertEqual(block["observation"]["snapshot"], {k: snapshot[k] for k in ("save_id", "run_id", "revision", "synthetic")})
        self.assertTrue(block["observation"]["load_identity_verified"])
        view = sc.normalize_snapshot(snapshot)
        self.assertNotIn(name, view)
        self.assertNotIn(name, view["_source"])

    def test_high_voltage_complete_empty_and_bridge_failure_are_distinct(self):
        bridge = FakeBridge(20, 20, 5)
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        snapshot, receipt = run(bridge, high_voltage_edges=True)
        self.assertEqual((snapshot[name]["status"], snapshot[name]["edges"], receipt["counts"][name]), ("OBSERVED", [], 0))
        self.assertFalse(snapshot[name]["observation"]["load_identity_verified"])
        self.assertTrue(all(value is None for value in snapshot["coverage"]["session_start"].values()))
        answer = bridge.fetch

        def fetch(path, params):
            if params.get("query") == "High-voltage":
                raise cap.CaptureError("bridge returned HTTP 500")
            return answer(path, params)

        bridge.fetch = fetch
        snapshot, receipt = run(bridge, high_voltage_edges=True)
        self.assertEqual((snapshot[name]["status"], snapshot[name]["edges"], receipt["counts"][name]), (sc.UNOBSERVABLE, None, None))
        self.assertIn("HTTP 500", snapshot[name]["error"])
        self.assertIn("HTTP 500", receipt[name]["error"])
        self.assertIn(name, receipt["failed_blocks"])
        self.assertEqual(receipt["status"], "CAPTURED_FULL")

    def test_high_voltage_rejects_bad_scope_count_or_edge(self):
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        bridge = FakeBridge(20, 20, 5)
        item = power_edge(81_001, "High-voltage Line", 6600, 6600)
        bridge.power_edges = [item]
        answer = bridge.fetch
        for change in ({"note": None}, {"area": {}}, {"roadsMatched": True}, {"roadsMatched": 2},
                       {"roadsMatched": 0}, {"truncated": True}, {"roads": [{**item, "startNode": None}]},
                       {"roads": [{**item, "start": {"x": 1, "y": float("inf"), "z": 5}}]},
                       {"roads": [{**item, "road": {"index": 81_001, "version": "7"}}]}):
            with self.subTest(change=change):
                def fetch(path, params):
                    page = answer(path, params)
                    if params.get("query") == "High-voltage" and page["roadsMatched"]:
                        return {**page, **change}
                    return page

                bridge.fetch = fetch
                snapshot, receipt = run(bridge, high_voltage_edges=True)
                self.assertEqual(receipt["status"], "CAPTURED_FULL")
                self.assertEqual((snapshot[name]["status"], snapshot[name]["edges"]), (sc.UNOBSERVABLE, None))
                self.assertFalse(snapshot[name]["queries"][0]["pages"][-1]["used"])

    def test_high_voltage_only_uses_complete_subdivision_circles(self):
        bridge = FakeBridge(20, 20, 5)
        bridge.power_edges = [power_edge(81_001, "High-voltage Line", -7900, -7900),
                              power_edge(81_002, "High-voltage Ground Cable", -6000, -6000)]
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        with patch.object(cap, "ROAD_GRAPH_LIMIT", 1):
            snapshot, _ = run(bridge, high_voltage_edges=True)
            bridge.power_edges[1] = {**bridge.power_edges[0], "road": ref(81_002)}
            unresolved, _ = run(bridge, high_voltage_edges=True)
        block = snapshot[name]
        self.assertEqual(block["status"], "OBSERVED")
        self.assertEqual(len(block["edges"]), 2)
        self.assertTrue(any(not p["used"] and p["roadsMatched"] > p["returned"] for p in block["queries"][0]["pages"]))
        self.assertEqual((unresolved[name]["status"], unresolved[name]["edges"]), (sc.UNOBSERVABLE, None))
        self.assertIn("无法继续细分", unresolved[name]["error"])

    def test_high_voltage_replay_rejects_a_missing_circle_or_an_unreported_edge(self):
        bridge = FakeBridge(20, 20, 5)
        bridge.power_edges = [power_edge(81_001, "High-voltage Line", 6600, 6600)]
        snapshot, _ = run(bridge, high_voltage_edges=True)
        block = snapshot[sc.HIGH_VOLTAGE_EDGES_BLOCK]
        query = block["queries"][0]
        for pages in ([query["pages"][0]], query["pages"][:-1]):
            reduced = {**block, "queries": [{**query, "pages": pages}]}
            self.assertIn("基础格或子格", sc.high_voltage_scan_error(reduced))
        self.assertIn("实体并集", sc.high_voltage_scan_error({**block, "edges": []}))
        broken = {**block, "edges": [{**block["edges"][0], "prefab": "High-voltage Line Custom"}]}
        self.assertIn("未知预制件", sc.high_voltage_scan_error(broken))

    def test_high_voltage_capture_requires_a_stable_paused_frame(self):
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        for change, error, captured in (({"loadGeneration": 4}, "loadGeneration", "CAPTURED_INCOMPLETE"),
                                        ({"editsSinceCheckpoint": 6}, "editsSinceCheckpoint", "CAPTURED_INCOMPLETE"),
                                        ({"paused": False}, "暂停", "CAPTURED_FULL"),
                                        ({"frameIndex": 5001}, "帧号", "CAPTURED_INCOMPLETE")):
            with self.subTest(change=change):
                bridge = FakeBridge(20, 20, 5)
                bridge.blocks["state"]["session"] = SESSION
                answer = bridge.fetch

                def fetch(path, params):
                    block = answer(path, params)
                    if path == "/state" and sum(p == "/state" for p, _ in bridge.calls) == 2:
                        group = "simulation" if "paused" in change or "frameIndex" in change else "session"
                        return {**block, group: {**block[group], **change}}
                    return block

                bridge.fetch = fetch
                snapshot, receipt = run(bridge, high_voltage_edges=True)
                self.assertEqual(receipt["status"], captured)
                self.assertEqual((snapshot[name]["status"], snapshot[name]["edges"]), (sc.UNOBSERVABLE, None))
                self.assertIn(error, snapshot[name]["error"])


# 按桥 0.9.0-searoc.8 源码的回执字段手写的样例。
def company(resource, lacking, expensive, road=ref(9)):
    return {"kind": "industrial", "output": {"resource": resource}, "building": {"roadEdge": road},
            "inputs": [{"lacking": lacking, "tooExpensive": expensive}]}


NEW_BRIDGE = {
    "/ping": {"capabilities": ["companies", "roadCondition", "serviceVehicles", "taxDetail"]},
    "/city/road-condition": {"segments": 40, "needingMaintenance": 8, "wearDistribution": [], "worst": [], "note": "n"},
    "/city/service-vehicles": {"totalFacilities": 2, "facilities": [
        {"service": "garbage", "rated": {"garbageTrucks": 5}, "usable": 4, "owned": 5, "away": 4},
        {"service": "garbage", "rated": {"garbageTrucks": 5}, "usable": 4, "owned": 5, "away": 4}]},
    "/city/taxes/detail": {"mainRate": 10, "mainLimits": {"min": -10, "max": 30}, "areas": []},
}
# 第一页 4 家缺库存、第二页 2 家只是运费高，用来核对翻页和分类。
NO_INPUTS = [company("Concrete", True, True, road=None)] * 4 + [company("Minerals", False, True)] * 2


class NewBridge:
    def __init__(self, version="0.9.0-searoc.8", broken=()):
        self.bridge = FakeBridge(buildings=20, roads=20, stops=5, facts={**FACTS, "bridgeVersion": version})
        self.broken, self.asked = broken, []

    def fetch(self, path, params):
        self.asked.append(path)
        if path in self.broken:
            raise cap.CaptureError(f"{path}: bridge returned HTTP 500")
        if path == "/city/companies":
            rows = NO_INPUTS if params["problem"] == "noInputs" else []
            page = rows[params["offset"]:params["offset"] + 4]
            return {"totalCompanies": 30, "totalMatches": len(rows), "companies": page,
                    "truncated": params["offset"] + len(page) < len(rows)}
        return NEW_BRIDGE[path] if path in NEW_BRIDGE else self.bridge.fetch(path, params)


class BridgeReadingsTests(unittest.TestCase):
    def test_bridges_before_the_capability_list_get_no_extra_request(self):
        for version in ("0.9.0-searoc.5", "0.9.0-searoc.6", "test"):
            old = NewBridge(version)
            snapshot, receipt = run(old)
            self.assertFalse({*NEW_BRIDGE, "/city/companies"} & set(old.asked), version)
            self.assertNotIn("bridge_readings", snapshot)
            self.assertNotIn("bridge_readings", receipt)
            self.assertEqual((receipt["status"], receipt["failed_blocks"].count("bridge_readings")), ("CAPTURED_FULL", 0))

    def test_new_readings_are_summarised_and_only_add_reminders(self):
        snapshot, receipt = run(NewBridge())
        readings = snapshot["bridge_readings"]
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        self.assertEqual(receipt["bridge_readings"], ["companies", "road_condition", "service_vehicles", "taxes_detail"])
        self.assertEqual(readings["companies"]["noInputs"],
                         {"count": 6, "summarised": 6, "byOutput": {"Concrete": 4, "Minerals": 2}, "noRoad": 4,
                          "shortOfStock": 4, "costOnly": 2})
        self.assertEqual(readings["service_vehicles"]["byService"]["garbage"],
                         {"facilities": 2, "rated": 10, "usable": 8, "owned": 10, "away": 8})
        view = sc.normalize_snapshot(snapshot)
        found = {f["code"]: f["severity"] for f in view["bridge_findings"]}
        self.assertEqual((found["COMPANY_NO_INPUTS"], found["ROAD_WEAR"]), ("medium", "medium"))
        self.assertNotIn("COMPANY_NO_CUSTOMERS", found)
        self.assertIn("SERVICE_VEHICLES_ALL_OUT", [code for code, _, _ in view["bridge_advisories"]])

        def gate(data):
            with tempfile.TemporaryDirectory() as temp:
                result = run_audit.run(data=data, suite="full", mode_arg="finite", save_id="save-1", synthetic=False,
                                       revision="1", state_profile=Path(temp) / "profile.json",
                                       timeseries=Path(temp) / "none.jsonl", out_dir=temp)
            return result["build_allowed"], result["build_blockers"], result["city_health_ok"]

        without = {key: value for key, value in snapshot.items() if key != "bridge_readings"}
        self.assertEqual(gate(snapshot), gate(without))

    def test_mixed_type_facilities_are_not_compared_with_usable(self):
        """桥的 usable 只数第一种设施类型，away 数全部车辆；多类型建筑拿来比会误报。"""
        row = {"facilities": 1, "rated": 10, "usable": 4, "owned": 5, "away": 5}
        view: dict = {}
        city_facts.flag_bridge_readings(view, {city_facts.READINGS_BLOCK: {"service_vehicles": {"byService": {
            "healthcare,deathcare": row, "garbage": {**row, "usable": 5}}}}})
        detail = [text for code, text, _ in view["bridge_advisories"] if code == "SERVICE_VEHICLES_ALL_OUT"]
        self.assertEqual(len(detail), 1)
        self.assertIn("garbage（5/5）", detail[0])
        self.assertNotIn("healthcare", detail[0])

    def test_a_failed_new_read_is_reported_as_unchecked_not_as_zero(self):
        snapshot, receipt = run(NewBridge(broken=("/city/companies", "/city/road-condition")))
        self.assertEqual(receipt["status"], "CAPTURED_FULL")
        self.assertEqual(sorted(snapshot["bridge_readings"]), ["service_vehicles", "taxes_detail"])
        self.assertIn("bridge_readings.companies", receipt["failed_blocks"])
        view = sc.normalize_snapshot(snapshot)
        unchecked = [detail for code, detail, _ in view["bridge_advisories"] if code == "BRIDGE_READINGS_UNCHECKED"]
        self.assertEqual(len(unchecked), 1)
        self.assertIn("公司缺料缺客、路面磨损", unchecked[0])


class CaptureCliTests(unittest.TestCase):
    ARGS = ["--save-id", "save-1", "--run-id", "run-1", "--revision", "1"]

    def cli(self, transport, out, *flags):
        text = io.StringIO()
        with patch.object(bridge_guard, "_urllib_transport", transport), redirect_stdout(text), \
                patch.dict(bridge_guard.os.environ, {"CS2_BRIDGE_URL": bridge_guard.DEFAULT_BRIDGE_URL}):
            code = cap.main([*self.ARGS, "--out", str(out), *flags])
        return code, json.loads(text.getvalue())

    def test_every_request_passes_the_read_only_guard_and_the_file_is_written(self):
        bridge, methods = FakeBridge(buildings=900, roads=40, stops=5, facts=FACTS, panels=PANELS), set()

        def transport(*, method, url, body, **_):
            methods.add((method, body))
            parts = urlsplit(url)
            return {"status": 200, "body": json.dumps(bridge.fetch(parts.path, dict(parse_qsl(parts.query))))}

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "raw_latest.json"
            code, receipt = self.cli(transport, out)
            self.assertEqual((code, receipt["status"]), (0, "CAPTURED_FULL"), receipt)
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(list(Path(temp).iterdir())), 2)
        self.assertEqual(methods, {("GET", None)})
        self.assertEqual((saved["save_id"], saved["revision"], saved["synthetic"]), ("save-1", "1", False))
        self.assertEqual(len(saved["buildings"]["buildings"]), 900)
        self.assertEqual(saved["panel_readings"], PANELS)

    def test_high_voltage_option_uses_the_existing_read_guard_and_persists_evidence(self):
        bridge = FakeBridge(20, 20, 5)
        bridge.blocks["state"]["session"] = SESSION
        bridge.power_edges = [power_edge(81_001, "High-voltage Line", 300, 220)]

        def transport(*, method, url, body, **_):
            self.assertEqual((method, body), ("GET", None))
            parts = urlsplit(url)
            return {"status": 200, "body": json.dumps(bridge.fetch(parts.path, dict(parse_qsl(parts.query))))}

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "raw_latest.json"
            code, receipt = self.cli(transport, out, "--high-voltage-edges")
            saved = json.loads(out.read_text(encoding="utf-8"))
        block = saved[sc.HIGH_VOLTAGE_EDGES_BLOCK]
        self.assertEqual((code, receipt["counts"][sc.HIGH_VOLTAGE_EDGES_BLOCK], block["status"]), (0, 1, "OBSERVED"))
        self.assertIsNone(sc.high_voltage_scan_error(block))

    def test_panel_route_is_read_only(self):
        for role in ("snapshot-analyst", "builder-ops"):
            with self.assertRaises(bridge_guard.BridgeGuardError):
                bridge_guard.guarded_request("POST", "/city/panels", role=role, environ={},
                                             transport=lambda **_: self.fail("请求不该发出"))

    def test_offline_bridge_or_main_menu_writes_nothing(self):
        def unreachable(**_):
            raise bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "cannot reach bridge")

        def menu(**_):
            return {"status": 200, "body": json.dumps({"gameMode": "MainMenu", "isLoading": False, "cityLoaded": False})}

        for transport in (unreachable, menu):
            with tempfile.TemporaryDirectory() as temp:
                code, receipt = self.cli(transport, Path(temp) / "raw_latest.json")
                self.assertEqual((code, receipt["status"]), (2, "BRIDGE_OFFLINE"))
                self.assertEqual(list(Path(temp).iterdir()), [])

    def test_a_game_that_quits_mid_request_reports_offline(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=http.client.RemoteDisconnected("closed")):
            with self.assertRaises(bridge_guard.BridgeTransportError) as caught:
                bridge_guard.guarded_request("GET", "/state", role="snapshot-analyst", environ={})
        self.assertEqual(caught.exception.code, "BRIDGE_UNREACHABLE")

    def test_oversized_response_is_an_error_not_a_cut_body(self):
        class Response(io.BytesIO):
            status = 200

        with patch.object(bridge_guard, "MAX_RESPONSE_BYTES", 10), \
                patch("urllib.request.OpenerDirector.open", return_value=Response(b"x" * 11)):
            with self.assertRaises(bridge_guard.BridgeTransportError) as caught:
                bridge_guard.guarded_request("GET", "/state", role="snapshot-analyst", environ={})
        self.assertEqual(caught.exception.code, "BRIDGE_RESPONSE_TOO_LARGE")


class BriefCaptureTests(unittest.TestCase):
    """--brief：持工单锁自己停下游戏，读完马上放开。/sim/control 照桥只改倍速。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        lock_path = self.dir / "work-order.lock"
        lock = work_order_lock.acquire(save_id="save-1", run_id="run-1", wo_id="WO-1", synthetic=False, revision=1,
                                       lock_path=lock_path)
        self.token = lock["token"]
        patcher = patch.object(bridge_guard, "DEFAULT_LOCK_PATH", lock_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = self.dir / "out" / "raw_latest.json"
        self.bridge = FakeBridge(900, 600, 30)
        self.bridge.speed = 2.0
        self.posts, self.resume_error = [], None

    def transport(self, *, method, url, **_):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        if method == "POST":
            self.assertEqual(parts.path, "/sim/control")
            self.posts.append(query)
            if "speed" in query and self.resume_error:
                raise self.resume_error
            self.bridge.speed = float(query.get("speed", 0))
            body = {"paused": self.bridge.speed <= 0}
        else:
            body = self.bridge.fetch(parts.path, query)
        return {"status": 200, "body": json.dumps(body)}

    def cli(self, *extra):
        text = io.StringIO()
        with patch.object(bridge_guard, "_urllib_transport", self.transport), redirect_stdout(text), \
                redirect_stderr(io.StringIO()):
            code = cap.main([*CaptureCliTests.ARGS, "--out", str(self.out), *extra])
        return code, json.loads(text.getvalue())

    def brief(self):
        return self.cli("--brief", "--lock-token", self.token)

    def test_the_game_stops_only_for_the_reads_and_resumes_at_its_speed(self):
        validate, speeds = schema.validate, []

        def check(*args, **kwargs):
            speeds.append(self.bridge.speed)
            return validate(*args, **kwargs)

        with patch.object(cap.validate_snapshot_schema, "validate", check):
            code, receipt = self.brief()
        self.assertEqual((code, receipt["status"]), (0, "CAPTURED_FULL"), receipt)
        self.assertEqual(speeds, [2.0])  # 校验在放开之后
        self.assertEqual(self.posts, [{"paused": "True"}, {"speed": "2.0"}])
        self.assertEqual((receipt["simulation"]["paused"], receipt["simulation"]["speed"]), (False, 2.0))
        self.assertIn("paused_seconds", receipt["simulation"])
        self.assertEqual(len(json.loads(self.out.read_text(encoding="utf-8"))["buildings"]["buildings"]), 900)

    def test_the_game_resumes_after_a_failed_or_interrupted_capture(self):
        self.bridge.fail["/city/budget"] = bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
        code, receipt = self.brief()
        self.assertEqual((code, receipt["status"], self.bridge.speed), (2, "BRIDGE_OFFLINE", 2.0), receipt)
        self.assertFalse(receipt["simulation"]["paused"])
        self.bridge.fail["/city/budget"] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.brief()
        self.assertEqual(self.bridge.speed, 2.0)
        self.assertFalse(self.out.parent.exists())

    def test_a_failed_resume_is_reported_beside_the_original_error(self):
        self.bridge.fail["/city/budget"] = bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
        self.resume_error = bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "lost")
        code, receipt = self.brief()
        self.assertEqual((code, receipt["status"]), (2, "BRIDGE_OFFLINE"), receipt)
        self.assertIn("lost", receipt["simulation"]["error"])

    def test_a_game_already_paused_stays_paused(self):
        self.bridge.speed = 0.0
        code, receipt = self.brief()
        self.assertEqual((code, self.posts, self.bridge.speed), (0, [], 0.0), receipt)
        self.assertTrue(receipt["simulation"]["paused"])
        self.assertNotIn("paused_seconds", receipt["simulation"])

    def test_bridge_17_missing_window_capability_refuses_pause_but_can_read_an_already_paused_game(self):
        definitions = cap.definition_evidence
        fetch = self.bridge.fetch

        def missing_capability(path, params):
            if path == "/ping":
                return {"ok": True, "version": definitions.NATIVE_WINDOW_BRIDGE_VERSION,
                        "capabilities": list(definitions.UI_HANDOFF_CAPABILITIES)}
            result = fetch(path, params)
            if path == "/state":
                result.update(session=SESSION)
                result["simulation"].update(effectiveSpeed=self.bridge.speed, forcedPauseKnown=True, autoPauseTargetFrame=0)
            return result

        with patch.object(self.bridge, "fetch", side_effect=missing_capability):
            code, receipt = self.brief()
            self.assertEqual((code, receipt["status"], self.bridge.speed), (2, "BRIDGE_VERSION_UNVERIFIED", 2.0), receipt)
            self.assertEqual(self.posts, [])
            self.assertFalse(self.out.exists())
            self.bridge.speed = 0.0
            code, receipt = self.brief()
        self.assertEqual((code, receipt["status"], self.bridge.speed), (0, "CAPTURED_FULL", 0.0), receipt)
        self.assertEqual(self.posts, [])
        self.assertTrue(self.out.exists())

    def test_a_forced_pause_is_not_reported_as_the_game_having_been_stopped(self):
        # 弹窗按住时暂停是游戏自己的；采到一半弹窗解除，界面恢复原速度。
        self.bridge.speed, self.bridge.forced = 0.0, "popup"
        fetch = self.bridge.fetch

        def lifted(path, params):
            if path == "/city/budget":
                self.bridge.speed, self.bridge.forced = 2.0, None
                self.bridge.frame += 60  # 解除后已经走了一段
            return fetch(path, params)

        self.bridge.fetch = lifted
        code, receipt = self.brief()
        self.assertEqual((code, receipt["status"], self.posts), (1, "CAPTURED_INCOMPLETE", []), receipt)
        self.assertFalse(receipt["simulation"]["paused"])
        self.assertIn("popup", receipt["simulation"]["note"])

    def test_without_brief_a_running_game_is_only_read(self):
        code, receipt = self.cli()
        self.assertEqual((code, receipt["status"], self.posts), (1, "CAPTURED_INCOMPLETE", []), receipt)
        self.assertNotIn("simulation", receipt)

    def test_a_lock_for_another_city_does_not_stop_the_game(self):
        code, receipt = self.cli("--brief", "--lock-token", self.token, "--save-id", "save-2")
        self.assertEqual((code, receipt["status"], self.posts, self.bridge.speed), (2, "LOCK_MISMATCH", [], 2.0), receipt)

    def test_brief_and_lock_token_must_come_together(self):
        for extra in (["--brief"], ["--lock-token", self.token]):
            with self.assertRaises(SystemExit) as caught:
                self.cli(*extra)
            self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.bridge.calls, [])


if __name__ == "__main__":
    unittest.main()
