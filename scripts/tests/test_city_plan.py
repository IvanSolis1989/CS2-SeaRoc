"""总规文件的离线测试：校验规则、步骤展开、批准，以及样例从快照到施工步骤的全过程。"""
from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import city_plan  # noqa: E402

SAMPLE = ROOT / "docs" / "examples" / "city-plan.sample.json"
RES, CELL, LOW = 128, 56.0, -3584.0


def sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def snapshot(height=lambda x, z: 100.0, depth=lambda x, z: 5.0 if z < -512 else 0.0) -> dict:
    """平地，南侧临海；高速从西侧外部连接通到 (-600, 0)；中间一块地已购。"""
    centers = [(LOW + (c + 0.5) * CELL, LOW + (r + 0.5) * CELL) for r in range(RES) for c in range(RES)]
    edge = -LOW
    bounds = [(-700, -700, 2100, 1100, True), (-edge, -edge, edge, -700, False), (-edge, 1100, edge, edge, False),
              (-edge, -700, -700, 1100, False), (2100, -700, edge, 1100, False)]
    tiles = [{"entity": {"index": 900 + i, "version": 1}, "owned": owned,
              "bounds": {"minX": x0, "minZ": z0, "maxX": x1, "maxZ": z1}}
             for i, (x0, z0, x1, z1, owned) in enumerate(bounds)]
    return {
        "schema_version": 2, "save_id": "sample-plan-save", "run_id": "snap-1", "synthetic": True, "revision": 1,
        "state": {"gameMode": "Game", "cityName": "新港"},
        "terrain": {"resolution": RES, "worldMin": LOW, "worldMax": edge, "cellSize": CELL,
                    "heights": [height(*p) for p in centers], "waterDepths": [depth(*p) for p in centers]},
        "road_graph": {"roads": [{"road": {"index": 1, "version": 1}, "prefab": "Highway", "startNode": 1, "endNode": 2,
                                  "start": {"x": -3400, "y": 100, "z": 0}, "end": {"x": -600, "y": 100, "z": 0},
                                  "controls": [-2466, 100, 0, -1533, 100, 0], "length": 2800}],
                       "junctions": [], "roadsMatched": 1},
        "outside_connections": {"count": 1, "items": [
            {"entity": {"index": 7, "version": 1}, "types": ["Road"], "position": {"x": -3400, "y": 100, "z": 0},
             "node": {"index": 1, "version": 1}}]},
        "map_tiles": {"totalMatches": len(tiles), "returned": len(tiles), "tiles": tiles},
    }


def by_id(items: list, item_id: str) -> dict:
    return next(item for item in items if item["id"] == item_id)


def codes(result: dict, level: str = "errors") -> set[str]:
    return {entry["code"] for entry in result[level]}


class ValidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot = snapshot()

    def check(self, plan: dict, data: dict | None = None, **kwargs) -> dict:
        return city_plan.validate(plan, data or self.snapshot, **kwargs)

    def entry(self, plan: dict, code: str, data: dict | None = None) -> dict:
        errors = self.check(plan, data)["errors"]
        found = [e for e in errors if e["code"] == code]
        self.assertTrue(found, errors)
        return found[0]

    def test_sample_passes_and_counts_each_phase(self):
        result = self.check(sample())
        self.assertEqual(result["errors"], [])
        first, second = result["stats"]["phases"]
        self.assertEqual(first["capacity"]["electricityMw"], 15)
        self.assertEqual(first["zone_ha"], 23.04)  # 480 m × 480 m
        self.assertEqual((first["transit_lines"], second["transit_lines"]), (0, 1))

    def test_road_must_reach_outside_connection(self):
        plan = sample()
        by_id(plan["nodes"], "N1")["x"] = -500  # 离高速末端 100 m
        self.assertEqual(self.entry(plan, "PHASE_NOT_CONNECTED")["phase"], 1)
        data = copy.deepcopy(self.snapshot)
        data["outside_connections"]["items"][0]["types"] = ["Train"]
        self.assertIn("PHASE_NOT_CONNECTED", codes(self.check(sample(), data)))

    def test_element_cannot_depend_on_later_phase(self):
        plan = sample()
        by_id(plan["facilities"], "F5")["phase"] = 1  # 所依的 L5 在 2 期
        self.assertEqual(self.entry(plan, "DEPENDS_ON_LATER_PHASE")["ids"], ["F5", "L5"])

    def test_zone_needs_road_of_same_or_earlier_phase(self):
        plan = sample()
        by_id(plan["zones"], "Z2")["phase"] = 1  # 周边道路都在 2 期
        self.assertEqual(self.entry(plan, "ZONE_WITHOUT_ROAD")["ids"], ["Z2"])

    def test_reserve_blocks_surface_but_not_tunnel_below(self):
        plan = sample()
        plan["zones"].append({"id": "Z9", "phase": 1, "zone": "Residential Low", "density": "low",
                              "rect": [600, -400, 760, -280]})
        self.assertEqual(self.entry(plan, "RESERVE_CONFLICT")["ids"], ["Z9"])

        plan = sample()
        plan["prefabs"]["Subway Track"] = {"network": {"width": 8, "maxSlope": 0.1}}
        plan["nodes"] += [{"id": "M1", "x": 200, "z": -400, "elev": -20}, {"id": "M2", "x": 800, "z": -400, "elev": -20}]
        tunnel = {"id": "M", "phase": 2, "net": "track", "prefab": "Subway Track", "from": "M1", "to": "M2",
                  "z_layer": "-20m"}
        plan["links"].append(tunnel)
        self.assertEqual(self.check(plan)["errors"], [])
        for node in plan["nodes"][-2:]:
            node["elev"] = 0  # 标着 -20m，实际会修在地面
        self.assertLessEqual({"RESERVE_CONFLICT", "Z_LAYER_MISMATCH"}, codes(self.check(plan)))

    def test_unowned_tile_is_listed_and_later_phase_can_wait(self):
        plan = sample()
        plan["zones"].append({"id": "Z9", "phase": 2, "zone": "Residential Low", "density": "low",
                              "rect": [640, 1000, 800, 1160]})
        plan["nodes"].append({"id": "N10", "x": 610, "z": 1000})
        plan["links"].append({"id": "L9", "phase": 2, "net": "road", "prefab": "Small Road", "from": "N9", "to": "N10"})
        self.assertEqual(self.entry(plan, "TILE_NOT_OWNED")["tiles"], ["902:1"])
        waiting = self.check(plan, phase=1)
        self.assertTrue(waiting["ok"], waiting["errors"])
        self.assertIn("TILE_NOT_OWNED", codes(waiting, "warnings"))
        self.assertFalse(self.check(plan, phase=2)["ok"])

    def test_missing_data_is_reported_not_assumed(self):
        for block, field in (("map_tiles", "snapshot.map_tiles"), ("terrain", "snapshot.terrain"),
                             ("outside_connections", "snapshot.outside_connections")):
            data = {k: v for k, v in self.snapshot.items() if k != block}
            errors = self.check(sample(), data)["errors"]
            self.assertEqual([(e["code"], e["field"]) for e in errors], [("DATA_MISSING", field)])
        for layer in ("heights", "waterDepths"):  # 缺一个采样点也不能当 0 用
            data = copy.deepcopy(self.snapshot)
            data["terrain"][layer][0] = None
            self.assertEqual(self.entry(sample(), "DATA_MISSING", data)["field"], "snapshot.terrain")
        plan = sample()
        del plan["prefabs"]["Medium Road"]["network"]["maxSlope"]
        self.assertEqual(self.entry(plan, "DATA_MISSING")["field"], "prefabs[Medium Road].network.maxSlope")

    def test_every_prefab_in_use_needs_its_reading(self):
        plan = sample()
        plan["links"].append({"id": "W", "phase": 1, "net": "power", "prefab": "No Such Cable", "from": "N1", "to": "N2"})
        plan["facilities"].append({"id": "X", "phase": 1, "service": "road", "place": "interchange", "prefab": "Trumpet",
                                   "x": -300, "z": 300, "rotation": 0})
        plan["prefabs"]["Trumpet"] = {"name": "Trumpet"}
        del plan["prefabs"]["WindTurbine01"]["service"]  # 证明不了它是生命线设施
        missing = {e["field"]: e["message"] for e in self.check(plan)["errors"] if e["code"] == "DATA_MISSING"}
        self.assertEqual(set(missing), {"prefabs[No Such Cable]", "prefabs[Trumpet].geometry.size.x",
                                        "prefabs[Trumpet].netEnds", "prefabs[WindTurbine01].service"})
        self.assertIn("候选桥", missing["prefabs[Trumpet].geometry.size.x"])

    def test_service_word_must_match_prefab_readings(self):
        for facility, service, extra, refused in (
                ("F1", "power", {}, True),          # 会排到检查点之后，水电永远配不齐
                ("F4", "electricity", {}, True),    # 学校冒充生命线
                ("F2", "sewage", {}, True),
                ("F4", "garbage", {"electricityMw": 20, "garbageProcessing": 100}, False)):  # 焚烧厂附带发电
            with self.subTest(facility=facility, service=service):
                plan = sample()
                item = by_id(plan["facilities"], facility)
                item["service"] = service
                plan["prefabs"][item["prefab"]]["service"].update(extra)
                self.assertEqual("SERVICE_MISMATCH" in codes(self.check(plan)), refused)

    def test_fields_the_bridge_or_tia_would_reject(self):
        def free(plan, **more):
            plan["facilities"].append({"id": "X", "phase": 1, "service": "education", "place": "free",
                                       "prefab": "ElementarySchool01", "x": 1500, "z": 600, **more})

        def stops(plan, *refs):
            plan["transit"][0]["stops"] = list(refs)

        def zone(plan, name, density):
            by_id(plan["zones"], "Z3").update(zone=name, density=density)

        for label, change, code in (
                ("朝向漏写", lambda p: free(p), "BAD_FIELD"),
                ("朝向为 0", lambda p: free(p, rotation=0), None),
                ("首站重复", lambda p: stops(p, "F6", "F6", "F7"), "BAD_FIELD"),
                ("末站重复", lambda p: stops(p, "F6", "F7", "F7"), "BAD_FIELD"),
                ("绕回首站", lambda p: stops(p, "F6", "F7", "F6"), None),
                ("高密写成低密", lambda p: zone(p, "EU Residential High", "low"), "ZONE_DENSITY_MISMATCH"),
                ("低密写成高密", lambda p: zone(p, "Office Low", "high"), "ZONE_DENSITY_MISMATCH"),
                ("低租金不是低密", lambda p: zone(p, "Residential LowRent", "high"), None)):
            with self.subTest(label):
                plan = sample()
                change(plan)
                self.assertEqual(codes(self.check(plan)), {code} if code else set())
        self.assertEqual(len([s for s in city_plan.phase_steps(sample(), 2) if s["source"] == "T1"][0]["expect"]["stops"]), 2)

    def test_shoreline_facility_must_sit_on_the_shore(self):
        for at, level in (((176, -500), None), ((120, -470), "warnings"), ((176, -60), "errors")):  # 水从 z=-504 的采样格开始
            with self.subTest(at=at):
                plan = sample()
                by_id(plan["facilities"], "F2").update(x=at[0], z=at[1])
                result = self.check(plan)
                self.assertEqual([k for k in ("errors", "warnings") if "SHORELINE_NOT_FOUND" in codes(result, k)],
                                 [level] if level else [])

    def test_large_footprint_partly_in_water(self):
        for z, level in ((-460, "warnings"), (-600, "errors")):
            plan = sample()
            plan["prefabs"]["Depot"] = {"building": {"lotMeters": {"width": 160, "depth": 160}}, "service": {"maxWorkers": 9}}
            plan["facilities"].append({"id": "X", "phase": 1, "service": "depot", "place": "free", "prefab": "Depot",
                                       "x": 1200, "z": z, "rotation": 0})
            self.assertIn("FACILITY_IN_WATER", codes(self.check(plan), level))

    def test_facilities_must_not_overlap_each_other_or_planned_roads(self):
        plan = sample()
        plan["facilities"].append({**by_id(plan["facilities"], "F4"), "id": "X", "phase": 2})
        found = self.entry(plan, "FACILITY_OVERLAP")
        self.assertEqual((found["ids"], found["phase"]), (["F4", "X"], 2))
        plan["facilities"][-1]["t"] = 0.8  # 往东挪 48 m，正好贴着
        self.assertNotIn(["F4", "X"], [e["ids"] for e in self.check(plan)["errors"]])
        plan = sample()
        by_id(plan["facilities"], "F4")["t"] = 0.02  # 压住 x=160 的南北向街道
        self.assertEqual(self.entry(plan, "FACILITY_OVERLAP")["ids"], ["F4", "G1"])

    def test_facility_without_road_or_pipe_is_flagged(self):
        plan = sample()
        plan["facilities"].append({"id": "X", "phase": 1, "service": "education", "place": "free",
                                   "prefab": "ElementarySchool01", "x": 240, "z": 188, "rotation": 0})
        plan["facilities"] = [f for f in plan["facilities"] if f["id"] != "F4"]
        self.assertIn("FACILITY_NO_ROAD", codes(self.check(plan), "warnings"))  # 路在南边，正面朝北
        plan["facilities"][-1]["rotation"] = 180
        self.assertNotIn("FACILITY_NO_ROAD", codes(self.check(plan), "warnings"))

        plan = sample()
        by_id(plan["facilities"], "F2")["x"] = 400
        lonely = [w for w in self.check(plan)["warnings"] if w["code"] == "UTILITY_NOT_CONNECTED"]
        self.assertEqual([w["ids"] for w in lonely], [["F2"]])
        plan["prefabs"]["Pipe"] = {"name": "Pipe"}
        plan["nodes"].append({"id": "P1", "x": 400, "z": -495})
        plan["links"].append({"id": "P", "phase": 1, "net": "pipe", "prefab": "Pipe", "from": "N6", "to": "P1"})
        self.assertNotIn("UTILITY_NOT_CONNECTED", codes(self.check(plan), "warnings"))

    def test_slope_uses_prefab_limit(self):
        # 北坡每米升 0.1：L3（上限 0.2）和 L1（东西向）放行，上限改为 0.08 后南北向支路被拦。
        slope = snapshot(height=lambda x, z: 100 + 0.1 * z)
        self.assertNotIn("SLOPE_EXCEEDED", codes(self.check(sample(), slope)))
        plan = sample()
        plan["prefabs"]["Small Road"]["network"]["maxSlope"] = 0.08
        blocked = [i for e in self.check(plan, slope)["errors"] if e["code"] == "SLOPE_EXCEEDED" for i in e["ids"]]
        self.assertIn("L3", blocked)
        self.assertNotIn("L1", blocked)

    def test_high_density_and_identity(self):
        plan = sample()
        by_id(plan["zones"], "Z3").update(zone="Residential High", density="high")
        result = self.check(plan)
        self.assertTrue(result["ok"])
        self.assertIn("TIA_REQUIRED", codes(result, "warnings"))
        plan["save_id"] = "another-save"
        self.assertIn("IDENTITY_MISMATCH", codes(self.check(plan)))

    def test_overpass_node_above_ground_road_would_snap(self):
        plan = sample()
        # L3 是 x=160 的地面路；高架节点正好在它上方。
        plan["nodes"] += [{"id": "U1", "x": 160, "z": -200, "elev": 10}, {"id": "U2", "x": -200, "z": -200, "elev": 10}]
        plan["links"].append({"id": "U", "phase": 1, "net": "road", "prefab": "Small Road", "from": "U1", "to": "U2"})
        self.assertEqual(self.entry(plan, "SNAP_CONFLICT")["ids"], ["U", "L3"])
        plan["nodes"][-2]["x"] = 300  # 节点移开、路身从上方越过
        self.assertNotIn("SNAP_CONFLICT", codes(self.check(plan)))

    def test_road_end_under_existing_viaduct_would_snap(self):
        data = copy.deepcopy(self.snapshot)
        for end in ("start", "end"):
            data["road_graph"]["roads"][0][end]["y"] = 112
        plan = sample()
        found = self.entry(plan, "SNAP_CONFLICT", data)
        self.assertEqual((found["ids"], found["existing_height_gap_m"]), (["L1"], {"1:1": 12.0}))
        self.assertIn("PHASE_NOT_CONNECTED", codes(self.check(plan, data)))
        by_id(plan["nodes"], "N1")["elev"] = 12  # 有意接到高架上
        self.assertEqual(self.check(plan, data)["errors"], [])
        # 高速在谷底，几十米宽的采样格把地面读高了 5.6 m：只提示。
        valley = self.check(sample(), snapshot(height=lambda x, z: 100 + 0.2 * abs(z) if x < -500 else 100.0))
        self.assertNotIn("SNAP_CONFLICT", codes(valley))
        self.assertIn("SNAP_CONFLICT", codes(valley, "warnings"))

    def test_same_level_crossing_connects(self):
        plan = sample()
        plan.update(facilities=[], transit=[], districts=[], zones=[], reserves=[],
                    grids=[by_id(plan["grids"], "G1")],
                    links=[{"id": "D", "phase": 1, "net": "road", "prefab": "Large Road", "from": "N1", "to": "D2"}])
        plan["nodes"].append({"id": "D2", "x": 900, "z": 700})  # 斜穿网格，两端都在网格外
        self.assertEqual(self.check(plan)["errors"], [])
        plan["nodes"][-1]["elev"] = 40  # 到网格处已离地 16 m
        self.assertEqual(self.entry(plan, "PHASE_NOT_CONNECTED")["ids"], ["G1"])

    def test_long_bridge_joint_in_deep_water(self):
        strait = snapshot(height=lambda x, z: 85.0 if -400 < x < 1300 else 100.0,
                          depth=lambda x, z: 15.0 if -400 < x < 1300 else 0.0)
        plan = sample()
        plan.update(facilities=[], transit=[], districts=[], zones=[], reserves=[], grids=[],
                    nodes=[{"id": "A", "x": -600, "z": 0}, {"id": "B", "x": -500, "z": 0, "elev": 10},
                           {"id": "C", "x": 1440, "z": 0, "elev": 10}],
                    links=[{"id": "AB", "phase": 1, "net": "road", "prefab": "Large Road", "from": "A", "to": "B"},
                           {"id": "BC", "phase": 1, "net": "road", "prefab": "Large Road", "from": "B", "to": "C"}])
        self.assertEqual(self.check(plan, strait)["errors"], [])  # 接头从水面起算，不会淹
        for node in plan["nodes"]:
            node["elev"] = 0
        self.assertEqual(self.entry(plan, "NODE_IN_WATER", strait)["ops"], ["BC#1", "BC#2"])

    def test_dense_housing_needs_a_whole_number_of_people(self):
        plan = sample()
        plan["zones"][0].update(zone="Residential High", density="high")
        del plan["phases"][plan["zones"][0]["phase"] - 1]["population_add_max"]
        self.assertIn("population_add_max", self.entry(plan, "DATA_MISSING")["field"])
        plan["phases"][0]["population_add_max"] = 3000.0  # TIA 只收整数，小数要在报批前就挡下
        self.assertTrue(self.entry(plan, "BAD_FIELD"))

    def test_a_building_cannot_pass_as_an_interchange(self):
        plan = sample()  # 否则学校会按“修路”抢在水电污之前建
        plan["facilities"][3].update(place="interchange", x=-300, z=400, rotation=0)
        name = plan["facilities"][3]["prefab"]
        plan["prefabs"][name]["geometry"] = {"size": {"x": 40, "y": 10, "z": 40}}
        self.assertEqual(self.entry(plan, "DATA_MISSING")["field"], f"prefabs[{name}].netEnds")

    def test_roads_meet_an_interchange_at_its_real_ends(self):
        # 路端在中心正东 60 m；转 90° 后落到正南。
        for rotation, x, z, joined in ((0, -240, 400, True), (0, -240, 393, True), (0, -300, 340, False), (90, -300, 340, True)):
            plan = sample()
            plan["facilities"].append({"id": "X", "phase": 1, "service": "road", "place": "interchange", "prefab": "Trumpet",
                                       "x": -300, "z": 400, "rotation": rotation})
            plan["prefabs"]["Trumpet"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": [{"x": 60, "z": 0}]}
            plan["nodes"].append({"id": "E", "x": x, "z": z})
            plan["links"].append({"id": "R", "phase": 1, "net": "road", "prefab": "Large Road", "from": "E", "to": "N2"})
            with self.subTest(rotation=rotation, x=x, z=z):
                missed = [w["ids"] for w in self.check(plan)["warnings"] if w["code"] == "INTERCHANGE_END_MISSED"]
                self.assertEqual(missed, [] if joined else [["R"]])

    def test_interchange_ends_are_not_taken_as_verified(self):
        plan = sample()
        plan["facilities"].append({"id": "X", "phase": 1, "service": "road", "place": "interchange", "prefab": "Trumpet",
                                   "x": -300, "z": 400, "rotation": 0})
        plan["prefabs"]["Trumpet"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}  # 桥读不出路端
        plan["nodes"].append({"id": "E", "x": -300, "z": 330})
        plan["links"].append({"id": "R", "phase": 1, "net": "road", "prefab": "Large Road", "from": "E", "to": "N2"})
        found = [w for w in self.check(plan)["warnings"] if w["code"] == "INTERCHANGE_ENDS_UNVERIFIED"]
        self.assertEqual([(w["ids"], w["interchange"]) for w in found], [(["R"], "X")])

    def test_road_audit_runs_on_existing_plus_planned(self):
        plan = sample()
        plan["links"][0].update(prefab="Small Road", **{"class": "local"})  # 支路直接接高速
        self.assertEqual(self.entry(plan, "LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY")["ids"], ["L1"])

        built = copy.deepcopy(self.snapshot)
        built["road_graph"]["roads"].append(
            {"road": {"index": 2, "version": 1}, "prefab": "Small Road", "startNode": 2, "endNode": 3,
             "start": {"x": -600, "y": 100, "z": 0}, "end": {"x": 0, "y": 100, "z": 0}, "length": 600})
        self.assertEqual(self.check(plan, built)["errors"], [])  # 已经建成的问题不归方案
        stub = copy.deepcopy(self.snapshot)
        stub["road_graph"]["roads"].append(
            {"road": {"index": 2, "version": 1}, "prefab": "Small Road", "startNode": 2, "endNode": 3,
             "start": {"x": -600, "y": 100, "z": 0}, "end": {"x": -600, "y": 100, "z": 300}, "length": 300})
        plan = sample()  # 现有支路早已接在高速端头；L1 也接到这里，另有一条新路从支路中段引出
        plan["nodes"] += [{"id": "S1", "x": -600, "z": 150}, {"id": "S2", "x": -400, "z": 150}]
        plan["links"].append({"id": "S", "phase": 1, "net": "road", "prefab": "Medium Road", "from": "S1", "to": "S2"})
        self.assertEqual(self.check(plan, stub)["errors"], [])

        plan = sample()
        plan["nodes"] += [{"id": "S1", "x": -32, "z": 0}, {"id": "S2", "x": -32, "z": -200}]
        plan["links"].append({"id": "S", "phase": 2, "net": "road", "prefab": "Medium Road", "from": "S1", "to": "S2"})
        result = self.check(plan)  # 把 L1 切出 32 m 的短段
        self.assertEqual(result["errors"], [])
        short = [w for w in result["warnings"] if w["code"] == "SHORT_LINK_SPILLBACK_RISK"]
        self.assertEqual([(w["phase"], w["count"]) for w in short], [(1, 1)])

    def test_replanning_midway_ignores_roads_already_built(self):
        data = copy.deepcopy(self.snapshot)
        for n, step in enumerate(s for s in city_plan.phase_steps(sample(), 1) if s["route"] == "/build/road/connect"):
            p = step["params"]
            data["road_graph"]["roads"].append(
                {"road": {"index": 10 + n, "version": 1}, "prefab": p["prefab"], "startNode": 100 + 2 * n, "endNode": 101 + 2 * n,
                 "start": {"x": p["x1"], "y": 130, "z": p["z1"]}, "end": {"x": p["x2"], "y": 130, "z": p["z2"]}, "length": 100})
        flat = snapshot(height=lambda x, z: 130.0)
        data["terrain"], data["road_graph"]["roads"][0]["end"]["y"] = flat["terrain"], 130
        self.assertEqual(self.check(sample(), data)["errors"], [])

    def test_bad_reference_stops_before_geometry(self):
        plan = sample()
        plan["links"][0]["to"] = "N99"
        plan["zones"][0]["rect"] = [0, 0, 4, 480]
        result = self.check(plan)
        self.assertEqual(codes(result), {"BAD_FIELD"})
        self.assertIsNone(result["stats"])
        plan["zones"][0]["rect"] = [0, 0, 480, 480]
        self.assertEqual(codes(self.check(plan)), {"UNKNOWN_REF"})
        with self.assertRaisesRegex(ValueError, "BAD_PLAN"):
            city_plan.phase_steps(plan, 1)


class HighDensityTests(unittest.TestCase):
    def dense(self, rect: list, name: str = "Residential High", phase: int = 1) -> dict:
        plan = sample()
        plan["facilities"] = [f for f in plan["facilities"] if f["id"] != "F4"]
        plan["zones"] = [{"id": "H", "phase": phase, "zone": name, "density": "high", "rect": rect}]
        return plan

    def test_blocks_follow_streets_inside_grids_and_area_outside(self):
        for rect, name, expected in (
                ([0, 0, 160, 160], "Residential High", 1),
                ([0, 0, 168, 160], "Residential High", 1),   # 多出的 8 m 是路面
                ([80, 0, 240, 160], "High Density", 2),      # 只盖一半也占一个街坊
                ([0, 0, 480, 480], "Mixed Housing", 9),
                ([1000, 500, 1200, 700], "Residential High", 2),  # 4 公顷 / 2.56 公顷
                ([400, 0, 640, 160], "Residential High", 2),      # 网格内 1 个，向东伸出 152 m
                ([0, 0, 480, 480], "Commercial High", 0),
                ([0, 0, 480, 480], "Office High", 0)):
            with self.subTest(rect=rect, name=name):
                plan = self.dense(rect, name)
                self.assertEqual((city_plan.high_density_blocks(plan, 1), city_plan.high_density_blocks(plan, 2)), (expected, 0))
        self.assertEqual(city_plan.high_density_blocks(self.dense([730, 405, 765, 440], phase=2), 2), 1)  # 转了 20 度的网格

    def test_denial_is_forecast_before_approval(self):
        one, many = [0, 0, 160, 160], [0, 0, 480, 480]
        for people, rect, phase, caps, only, allowed in (
                (0, one, 1, (1200, 0), None, None),
                (0, one, 1, (1201, 0), None, 1200),
                (3000, one, 1, (450, 0), None, None),
                (3000, one, 1, (451, 0), None, 450),
                (0, one, 2, (3000, 4000), None, 450),     # 首期最多长到 3000 人
                (3000, one, 2, (3000, 450), 2, None),     # 首期的人已经算在现有人口里
                (3000, one, 2, (3000, 451), 2, 450),
                (100000, many, 1, (500, 0), None, 15000)):  # 人口够，街坊超
            with self.subTest(people=people, phase=phase, caps=caps, only=only):
                plan, data = self.dense(rect, phase=phase), snapshot()
                data["city_overview"] = {"population": people}
                for spec, cap in zip(plan["phases"], caps):
                    spec["population_add_max"] = cap
                result = city_plan.validate(plan, data, only)
                self.assertEqual(result["errors"], [])
                self.assertIn("TIA_REQUIRED", codes(result, "warnings"))
                self.assertEqual([w["allowed_population_add"] for w in result["warnings"] if w["code"] == "TIA_WILL_DENY"],
                                 [] if allowed is None else [allowed])


class GridWaterTests(unittest.TestCase):
    def test_wet_edges_must_be_recorded_then_skipped_or_bridged(self):
        # x 在 224–336 之间的一条河穿过 G1 的东西向街道。
        river = snapshot(depth=lambda x, z: 3.0 if 224 < x < 336 and 100 < z or z < -512 else 0.0)
        plan = sample()
        grid = by_id(plan["grids"], "G1")
        grid.update(xs=[0, 480], major_x=[])
        plan["facilities"] = [f for f in plan["facilities"] if f["id"] in ("F1", "F2", "F3")]
        plan["transit"] = []
        errors = city_plan.validate(plan, river)["errors"]
        self.assertEqual([e["code"] for e in errors], ["GRID_CROSSES_WATER"])
        grid["water_edges"] = errors[0]["water_edges"]
        self.assertEqual(set(grid["water_edges"]), {"z1/0", "z2/0", "z3/0"})
        self.assertEqual(grid["water_edges"]["z1/0"], [224, 332])  # 每 4 m 取样，首末两个水中样点

        self.assertFalse([s for s in city_plan.phase_steps(plan, 1) if s["op_id"].startswith("G1/z1/")])
        grid["water"] = "bridge"
        self.assertEqual(city_plan.validate(plan, river)["errors"], [])
        spans = [s["params"] for s in city_plan.phase_steps(plan, 1) if s["op_id"].startswith("G1/z1/")]
        # 桥的规则：入水前、出水后各 45 m 处抬到 5 m。
        self.assertEqual([(p["x1"], p["x2"], p["e1"], p["e2"]) for p in spans],
                         [(0, 179, 0, 5), (179, 377, 5, 5), (377, 480, 5, 0)])


class CompareTests(unittest.TestCase):
    def test_missing_capacity_is_named_without_snapshot(self):
        other = {**sample(), "proposal_id": "plan-b"}
        del other["prefabs"]["WindTurbine01"]["service"]
        rows = city_plan.compare([sample(), other])["plans"]
        self.assertEqual([row["total"]["capacity_missing"] for row in rows], [[], ["F1"]])


class PhaseStepTests(unittest.TestCase):
    def test_long_road_is_split_within_bridge_limit(self):
        plan = sample()
        by_id(plan["nodes"], "N1")["x"] = -2400
        straight = [s for s in city_plan.phase_steps(plan, 1) if s["source"] == "L1"]
        self.assertEqual([s["op_id"] for s in straight], ["L1#1", "L1#2"])
        self.assertEqual([(s["params"]["x1"], s["params"]["x2"]) for s in straight], [(-2400, -1200), (-1200, 0)])

    def test_split_curve_keeps_position_and_tangent(self):
        plan = sample()
        by_id(plan["nodes"], "N4").update(x=2700, z=600)
        first, second = [s["params"] for s in city_plan.phase_steps(plan, 1) if s["source"] == "L2"]
        self.assertEqual((first["x2"], first["z2"]), (second["x1"], second["z1"]))
        arriving = math.atan2(first["z2"] - first["cz"], first["x2"] - first["cx"])
        leaving = math.atan2(second["cz"] - second["z1"], second["cx"] - second["x1"])
        self.assertAlmostEqual(arriving, leaving, places=4)
        # 拼接点仍在原曲线上：由控制点 (1200, -100) 的二次贝塞尔反解 t。
        a, b, c = 480 - 2 * 1200 + 2700, 2 * (1200 - 480), 480 - first["x2"]
        t = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)
        self.assertAlmostEqual(2 * t * (1 - t) * -100 + t * t * 600, first["z2"], places=1)

    def test_order_and_bridge_parameters(self):
        steps = city_plan.phase_steps(sample(), 1) + city_plan.phase_steps(sample(), 2)
        # 每条路由在候选桥处理函数里读取的参数名。
        accepted = {
            "/build/road/connect": {"prefab", "x1", "z1", "x2", "z2", "snap", "e1", "e2", "cx", "cz", "force", "dryRun"},
            "/build/place": {"prefab", "x", "z", "y", "rotation", "force"},
            "/build/place/shoreline": {"prefab", "x", "z", "force", "dryRun"},
            "/transit/stops/place": {"type", "x", "z", "radius", "prefab", "road", "force"},
            "/transit/lines/create": {"type", "stops", "snapRadius", "color", "name", "force"},
            "/build/district": {"nodes", "prefab"},
            "/district/policies/set": {"index", "version", "name", "active", "adjustment"},
            "/build/zone": {"zone", "x1", "z1", "x2", "z2", "overwrite", "force"},
            "/sim/run": {"hours", "speed", "dismissPopups", "cancel"},
        }
        for step in steps:
            self.assertEqual(set(step) - {"resolve"}, {"seq", "op_id", "source", "route", "params", "expect"})
            if step["route"]:
                self.assertLessEqual(set(step["params"]), accepted[step["route"]])

        def order(phase: int) -> list[str]:
            return [s["source"] for s in city_plan.phase_steps(sample(), phase)]

        first = order(1)
        wanted = ["L1", "L2", "L3", "F1", "phase:1", "F4", "Z1"]
        self.assertEqual(sorted(wanted, key=first.index), wanted)
        self.assertEqual(first[0], "L1")   # 从外部接入点开始
        self.assertEqual(first[-1], "phase:1")  # 最后推进模拟
        second = order(2)
        wanted = ["L5", "phase:2", "F6", "F5", "T1", "D1", "Z2"]
        self.assertEqual(sorted(wanted, key=second.index), wanted)
        self.assertEqual([s["params"]["hours"] for s in steps if s["route"] == "/sim/run"], [72, 96, 24])

    def test_roadside_building_faces_road(self):
        school = next(s for s in city_plan.phase_steps(sample(), 1) if s["op_id"] == "F4")
        # 路中线 z=160，路宽 16，地块深 40：中心在路北 8+20 米，正面朝南。
        self.assertEqual(school["route"], "/build/place")
        self.assertEqual((school["params"]["x"], school["params"]["z"]), (240, 188))
        self.assertEqual(abs(school["params"]["rotation"]), 180)

    def test_side_road_waits_for_road_it_joins(self):
        plan = sample()
        # L0 写在前面，端点落在 L1 中段；L1 改为普通主干，去掉接入点优先。
        by_id(plan["nodes"], "N1")["gateway"] = None
        plan["nodes"] += [{"id": "J1", "x": -300, "z": 0}, {"id": "J2", "x": -300, "z": 400}]
        plan["links"].insert(0, {"id": "L0", "phase": 1, "net": "road", "prefab": "Large Road", "from": "J1", "to": "J2",
                                 "class": "arterial"})
        sources = [s["source"] for s in city_plan.phase_steps(plan, 1)]
        self.assertLess(sources.index("L1"), sources.index("L0"))

    def test_short_segment_lowers_snap(self):
        plan = sample()
        plan["nodes"].append({"id": "S1", "x": 2006, "z": 300})
        plan["links"].append({"id": "S", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N4", "to": "S1"})
        step = next(s for s in city_plan.phase_steps(plan, 1) if s["source"] == "S")
        self.assertLess(step["params"]["snap"], 6)  # 默认 8 m 会把两端吸到同一路口
        plan["nodes"][-1]["x"] = 2003
        self.assertIn("SEGMENT_TOO_SHORT", codes(city_plan.validate(plan, snapshot())))


class ApprovalTests(unittest.TestCase):
    def test_approval_follows_plan_content(self):
        plan = sample()
        approval = city_plan.approve(plan, [1], "市长", "会议记录 3")
        self.assertIsNone(city_plan.check_approval(plan, approval, 1))
        self.assertTrue(city_plan.check_approval(plan, approval, 2).startswith("PHASE_NOT_APPROVED"))
        self.assertTrue(city_plan.check_approval(plan, None, 1).startswith("APPROVAL_MISSING"))
        plan.update(run_id="later-run", revision=2)
        self.assertIsNone(city_plan.check_approval(plan, approval, 1))
        moved = copy.deepcopy(plan)
        by_id(moved["nodes"], "N4")["x"] += 1
        self.assertTrue(city_plan.check_approval(moved, approval, 1).startswith("APPROVAL_STALE"))
        # 方案没变就累加分期；变了之后，旧批准不带过来。
        self.assertEqual(city_plan.approve(plan, [2], "市长", "会议记录 4", approval)["phases"], [1, 2])
        self.assertEqual(city_plan.approve(moved, [2], "市长", "会议记录 5", approval)["phases"], [2])
        with self.assertRaisesRegex(ValueError, "APPROVAL_INCOMPLETE"):
            city_plan.approve(plan, [1], "市长", " ")


class EndToEndTests(unittest.TestCase):
    def run_cli(self, script: str, *args: str, code: int = 0) -> dict:
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *args], capture_output=True, encoding="utf-8",
                              timeout=120)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else {}

    def test_snapshot_to_steps_and_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            snap, plan_a, plan_b = folder / "snap.json", folder / "plan-a.json", folder / "plan-b.json"
            snap.write_text(json.dumps(snapshot(), ensure_ascii=False), encoding="utf-8")
            other = {**sample(), "proposal_id": "plan-b", "title": "方案B"}
            by_id(other["zones"], "Z1")["rect"] = [0, 0, 480, 320]
            plan_a.write_text(json.dumps(sample(), ensure_ascii=False), encoding="utf-8")
            plan_b.write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8")

            self.assertTrue(self.run_cli("city_plan.py", "validate", "--plan", str(plan_a), "--snapshot", str(snap))["ok"])
            rows = self.run_cli("city_plan.py", "compare", "--plans", str(plan_a), str(plan_b),
                                "--snapshot", str(snap))["plans"]
            self.assertEqual([row["valid"] for row in rows], [True, True])
            self.assertAlmostEqual(rows[0]["total"]["zone_ha"] - rows[1]["total"]["zone_ha"], 7.68, places=2)

            self.run_cli("city_plan.py", "approve", "--plan", str(plan_a), "--phases", "1",
                         "--approved-by", "市长", "--evidence", "演练")
            approval = json.loads((folder / "plan-a.approval.json").read_text(encoding="utf-8"))
            plan = city_plan.load_plan(plan_a)
            self.assertIsNone(city_plan.check_approval(plan, approval, 1))
            steps = city_plan.phase_steps(plan, 1)
            self.assertEqual([s["seq"] for s in steps], list(range(1, len(steps) + 1)))

            view = folder / "view.json"
            self.run_cli("city_plan.py", "render-input", "--plan", str(plan_a), "--snapshot", str(snap), "--out", str(view))
            receipt = self.run_cli("render_planning_map.py", "--input", str(view), "--out-dir", str(folder / "maps"),
                                   "--dpi", "60")
            self.assertTrue(Path(receipt["map_path"]).stat().st_size > 0)
            self.assertIn("拟建", receipt["city"])
            self.assertFalse(receipt["dashboard_eligible"])  # 拟建图不能当作现状图进驾驶舱


if __name__ == "__main__":
    unittest.main()
