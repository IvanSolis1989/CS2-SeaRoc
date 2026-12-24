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


FLAT = snapshot()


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

    def test_road_class_is_checked_against_interchange_ends(self):
        # 路端等级不符要在批准前报，不能等立交建成、重编工单时才报。路端在 (60, 0)，或原版 7 号立交西侧的普通路端。
        for name, end, prefab, refused in (("Trumpet", (60, 0), "Small Road", True), ("Trumpet", (60, 0), "Medium Road", False),
                                           ("Intersection 7 Single-Point Interchange", (12.0, -389.8), "Small Road", True),
                                           ("Intersection 7 Single-Point Interchange", (-83.8, -16.0), "Small Road", False)):
            with self.subTest(name=name, end=end, prefab=prefab):
                plan = sample()
                plan["facilities"].append({"id": "X", "phase": 1, "service": "road", "place": "interchange", "prefab": name,
                                           "x": 1300, "z": 700, "rotation": 0})
                plan["prefabs"][name] = {"geometry": {"size": {"x": 200, "y": 10, "z": 800}}, "netEnds": [{"x": end[0], "z": end[1]}]}
                plan["nodes"] += [{"id": "E", "x": 1300 + end[0], "z": 700 + end[1]}, {"id": "G", "x": 1500 + end[0], "z": 700 + end[1]}]
                plan["links"].append({"id": "R", "phase": 1, "net": "road", "prefab": prefab, "from": "E", "to": "G"})
                found = [e["ids"] for e in self.check(plan)["errors"] if e["code"] == "LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY"]
                self.assertEqual(found, [["R"]] if refused else [])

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

    def test_road_joining_a_viaduct_reads_the_same_before_and_after_it_is_built(self):
        # 高架两端离地 10 m，中段跨 9 m 深的洼地：建成后那里实际离地 19 m，支线仍按方案写的 10 m 接上去，接好后端头也在 19 m。
        valley = snapshot(height=lambda x, z: 100 - 9 * math.exp(-(x * x + z * z) / 150 ** 2))
        for elev, refused in ((10, False), (2, True)):
            plan = sample()
            plan.update(facilities=[], transit=[], districts=[], zones=[], reserves=[], grids=[],
                        nodes=[{"id": "A", "x": -600, "z": 0}, {"id": "B", "x": -400, "z": 0, "elev": 10}, {"id": "C", "x": 400, "z": 0, "elev": 10},
                               {"id": "D", "x": 600, "z": 0}, {"id": "M", "x": 0, "z": 0, "elev": elev}, {"id": "E", "x": 0, "z": 400}],
                        links=[{"id": a + b, "phase": phase, "net": "road", "prefab": "Large Road", "from": a, "to": b}
                               for a, b, phase in (("A", "B", 1), ("B", "C", 1), ("C", "D", 1), ("M", "E", 2))])
            built = copy.deepcopy(valley)
            for n, step in enumerate(city_plan.phase_steps(plan, 1)[:3]):
                p = step["params"]
                built["road_graph"]["roads"].append(
                    {"road": {"index": 10 + n, "version": 1}, "prefab": p["prefab"], "startNode": 2 + n, "endNode": 3 + n, "length": 200,
                     "start": {"x": p["x1"], "y": 100 + p.get("e1", 0), "z": 0}, "end": {"x": p["x2"], "y": 100 + p.get("e2", 0), "z": 0}})
            done = copy.deepcopy(built)
            done["road_graph"]["roads"].append(
                {"road": {"index": 20, "version": 1}, "prefab": "Large Road", "startNode": 8, "endNode": 9, "length": 400,
                 "start": {"x": 0, "y": 110, "z": 0}, "end": {"x": 0, "y": 100, "z": 400}})
            for stage, data in (("开工前", valley), ("高架已建", built), *((("全部建成", done),) if not refused else ())):
                with self.subTest(elev=elev, stage=stage):
                    self.assertEqual(codes(self.check(plan, data)) & {"SNAP_CONFLICT", "PHASE_NOT_CONNECTED", "CLEARANCE_TOO_LOW"},
                                     {"SNAP_CONFLICT", "PHASE_NOT_CONNECTED"} if refused else set())

    @staticmethod
    def roads(nodes: dict, *links: tuple) -> dict:
        """只有道路的方案。nodes 为 {编号: (x, z[, elev])}，links 为 (编号, 预制件, 起点, 终点[, 其他字段])。"""
        plan = sample()
        plan.update(facilities=[], transit=[], districts=[], zones=[], reserves=[], grids=[],
                    nodes=[{"id": name, "x": x, "z": z, "elev": elev[0] if elev else 0} for name, (x, z, *elev) in nodes.items()],
                    links=[{"id": name, "phase": 1, "net": "road", "prefab": prefab, "from": a, "to": b, **(more[0] if more else {})}
                           for name, prefab, a, b, *more in links])
        return plan

    def test_street_under_a_viaduct_node_is_built_after_it(self):
        # 主干高架在 (350, 0) 有一个节点，正下方是一条支路。逐段接口的吸附不看高度，支路先修就会把高架接成平交。
        nodes = {"N": (-600, 0), "A": (0, 0), "B": (0, -200), "C": (300, -200), "D": (350, 0), "E": (400, 200), "F": (700, 200), "G": (700, 0)}
        trunk = [("L1", "Large Road", "N", "A"), ("L2", "Large Road", "A", "B"), ("L3", "Large Road", "B", "C"), ("Q1", "Large Road", "C", "D"),
                 ("Q2", "Large Road", "D", "E"), ("V", "Large Road", "E", "F")]
        street = ("S", "Small Road", "A", "G")

        def order(plan: dict) -> list[str]:
            return [s["source"] for s in city_plan.phase_steps(plan, 1) if s["expect"]["kind"] == "net"]
        high = {**nodes, "C": (300, -200, 10), "D": (350, 0, 10), "E": (400, 200, 10)}
        plan = self.roads(high, *trunk, street)
        self.assertEqual(self.check(plan)["errors"], [])
        self.assertGreater(order(plan).index("S"), order(plan).index("Q2"))
        flat = order(self.roads(nodes, *trunk, street))  # 同一层的才要等支路先修好
        self.assertLess(flat.index("S"), max(flat.index("Q1"), flat.index("Q2")))
        # 另一条主干路的端头接在支路中段，支路必须提前，高架节点就真会被吸下去：要报错。
        early = [("T", "Large Road", "H", "K"), *trunk, street]
        self.assertEqual(self.entry(self.roads({**high, "H": (200, 0), "K": (200, 300)}, *early), "SNAP_CONFLICT")["ids"][1], "S")

    def test_ramp_leaving_the_trunk_does_not_hold_it_up(self):
        # 匝道在主线接点前 40 m 以 7 度岔出，经过接点时离它不到 5 m：是匝道接主线，不是主线接匝道。
        turn = math.radians(7)
        plan = self.roads({"N": (-600, 0), "J": (200, 0), "K": (600, 0), "S": (160, 0), "E": (160 + 200 * math.cos(turn), 200 * math.sin(turn))},
                          ("H1", "Large Road", "N", "J"), ("H2", "Large Road", "J", "K"), ("R", "Large Road", "S", "E"))
        steps = city_plan.phase_steps(plan, 1)
        self.assertEqual([(s["op_id"], s["joins_to"]) for s in steps if "joins_to" in s],
                         [("H1#1", [["existing"], ["existing"]]), ("H2#1", [["H1#1"], ["existing"]]), ("R#1", [["H1#1"], ["existing"]])])
        # 端头正好落在别的路中段的，仍要等那条路。
        plan = self.roads({"N": (-600, 0), "J": (200, 0), "P": (200, -300), "Q": (200, 300)}, ("H1", "Large Road", "N", "J"), ("M", "Large Road", "P", "Q"))
        self.assertEqual([s["op_id"] for s in city_plan.phase_steps(plan, 1) if "joins_to" in s], ["M#1", "H1#1"])

    def test_real_height_decides_whether_a_new_road_clears_a_built_viaduct(self):
        # 一期高架两端离地 10 m，跨 8 m 深的谷，中段实际离谷底 18 m；二期的路沿谷底走，写着离地 18 m，正好撞上。
        valley = snapshot(height=lambda x, z: 100 - 8 * math.exp(-((x - 200) / 150) ** 2))
        def crossing(elev: int) -> dict:
            return self.roads({"N": (-600, 0), "A": (-300, 0, 10), "B": (700, 0, 10), "P": (200, -200, elev), "Q": (200, 300, elev)},
                              ("L1", "Large Road", "N", "A"), ("L2", "Large Road", "A", "B"), ("W", "Medium Road", "P", "Q", {"phase": 2}))
        for elev, refused in ((18, True), (0, False)):
            plan = crossing(elev)
            built = copy.deepcopy(valley)
            for n, (x1, y1, x2, y2) in enumerate(((-600, 100, -300, 110), (-300, 110, 700, 110))):
                built["road_graph"]["roads"].append(
                    {"road": {"index": 10 + n, "version": 1}, "prefab": "Large Road", "startNode": 2 + n, "endNode": 3 + n, "length": x2 - x1,
                     "start": {"x": x1, "y": y1, "z": 0}, "end": {"x": x2, "y": y2, "z": 0}})
            for stage, data in (("开工前", valley), ("一期已建", built)):
                with self.subTest(elev=elev, stage=stage):
                    self.assertEqual("CLEARANCE_TOO_LOW" in codes(self.check(plan, data)), refused)
        plan = crossing(18)  # 在相交处加节点，高架就跟着谷底走，两层真的差 8 m
        plan["nodes"].append({"id": "M", "x": 200, "z": 0, "elev": 10})
        by_id(plan["links"], "L2")["to"] = "M"
        plan["links"].insert(2, {**by_id(plan["links"], "L2"), "id": "L3", "from": "M", "to": "B"})
        self.assertNotIn("CLEARANCE_TOO_LOW", codes(self.check(plan, valley)))

    def test_road_lying_on_another_one_is_refused(self):
        for angle, length, refused in ((3, 100, True), (3, 300, False), (12, 100, False)):  # 100 m 外只偏出 5 m；300 m 外偏出 16 m
            turn = math.radians(angle)
            plan = self.roads({"N": (-600, 0), "K": (600, 0), "S": (0, 0), "E": (length * math.cos(turn), length * math.sin(turn))},
                              ("H", "Large Road", "N", "K"), ("R", "Small Road", "S", "E"))
            with self.subTest(angle=angle, length=length):
                self.assertEqual([e["ids"] for e in self.check(plan)["errors"] if e["code"] == "COVERED_BY_ROAD"], [["R", "H"]] if refused else [])

    def test_two_roads_between_the_same_nodes(self):
        # 游戏在两个节点之间只留一条路：环形路的另一半、两端都接在同一条路上的月牙路，要从中间断开才留得住。
        nodes = {"N": (-600, 0), "A": (0, 0), "B": (400, 0), "C": (100, 0), "D": (300, 0)}
        first = ("L1", "Large Road", "N", "A")
        for name, *lines in (("环形路", ("S", "Large Road", "A", "B", {"control": [200, 200]}), ("F", "Medium Road", "B", "A", {"control": [200, -200]})),
                             ("月牙路", ("S", "Large Road", "A", "B"), ("F", "Medium Road", "C", "D", {"control": [200, 150]}))):
            with self.subTest(name):
                plan = self.roads(nodes, first, *lines)
                self.assertEqual(self.check(plan)["errors"], [])
                self.assertEqual([p.op_id for p in city_plan._expand(plan)], ["L1#1", "S#1", "F#1", "F#2"])
        short = self.roads({**nodes, "B": (30, 0)}, first, ("S", "Large Road", "A", "B"), ("F", "Medium Road", "A", "B", {"control": [15, 25]}))
        self.assertEqual(self.entry(short, "SAME_ENDS")["ids"], ["F", "S"])  # 太短，断开后两个路口会并到一起

    def test_kinks_sharp_corners_and_narrow_strips_are_pointed_out(self):
        big, mid, fast, ramp = "Large Road", "Medium Road", "Highway Oneway - 2 lanes", "Highway Oneway - 1 lane"
        def ray(degrees: float, size: float = 200) -> tuple:
            return size * math.cos(math.radians(degrees)), size * math.sin(math.radians(degrees))
        axis = {"N": (-600, 0), "O": (0, 0), "E": ray(0)}
        east = [("W", big, "N", "O"), ("X", big, "O", "E")]
        shape = {"ROAD_KINK", "ROAD_SHARP_ANGLE", "ROADS_LEAVE_STRIP"}
        for name, nodes, links, expected in (
                ("折线", {**axis, "E": ray(25)}, east, {"ROAD_KINK": 25.0}),
                ("直角拐弯", {**axis, "E": ray(90)}, east, {"ROAD_KINK": 90.0}),
                # 半径 200 m、转 45 度：两端到交点 90 m，见 01 册 §3.2 的画法
                ("直线接相切弧", {**axis, "B": (90 + ray(45, 90)[0], ray(45, 90)[1]), "E": (90 + ray(45, 290)[0], ray(45, 290)[1])},
                 [("W", big, "N", "O"), ("X", big, "O", "B", {"control": [90, 0]}), ("Y", big, "B", "E")], {}),
                ("丁字口", {**axis, "S": ray(90)}, [*east, ("side", mid, "O", "S")], {}),
                ("十字口另一条路折了", {**axis, "S": ray(90), "T": ray(250)}, [*east, ("side", mid, "O", "S"), ("rest", mid, "T", "O")], {"ROAD_KINK": 20.0}),
                ("支路斜着接", {**axis, "S": ray(50)}, [*east, ("side", mid, "O", "S")], {"ROAD_SHARP_ANGLE": 50.0}),
                ("匝道顺着分出", {**axis, "S": ray(8)}, [("W", fast, "N", "O"), ("X", fast, "O", "E"), ("R", ramp, "O", "S")], {}),
                ("匝道斜着甩出", {**axis, "S": ray(40)}, [("W", fast, "N", "O"), ("X", fast, "O", "E"), ("R", ramp, "O", "S")], {"ROAD_KINK": 40.0}),
                ("匝道掉头甩出", {**axis, "S": ray(172)}, [("W", fast, "N", "O"), ("X", fast, "O", "E"), ("R", ramp, "O", "S")], {"ROAD_KINK": 172.0}),
                ("双向路分成两幅", {**axis, "A": (300, 100), "B": (300, -100)},
                 [("W", big, "N", "O"), ("out", "Large Road Oneway", "O", "A", {"control": [150, 0]}), ("in", "Large Road Oneway", "B", "O", {"control": [150, 0]})], {}),
                ("短段拼成的平行路", {**axis, "K": (-300, 0), "U": (-300, 240), **{f"P{n}": (-500 + 40 * n, 40) for n in range(6)}},
                 [*east, ("side", mid, "K", "P5"), ("rest", mid, "P5", "U"), *((f"Q{n}", mid, f"P{n}", f"P{n + 1}") for n in range(5))], {"ROADS_LEAVE_STRIP": 40.0}),
                # 两片格网的边线只隔 40 m，用短斜路补缝
                ("短斜路补缝", {**axis, "A": (0, 200), "B": (0, 400), "C": (40, 256), "D": (40, 500), "F": (40, 120)},
                 [*east, ("P", mid, "O", "A"), ("Q", mid, "A", "B"), ("K", mid, "A", "C"), ("U", mid, "F", "C"), ("V", mid, "C", "D")],
                 {"ROAD_SHARP_ANGLE": 35.5, "ROADS_LEAVE_STRIP": 40.0})):
            with self.subTest(name):
                result = self.check(self.roads(nodes, *links))
                self.assertIsNotNone(result["stats"], result["errors"])
                found = {w["code"]: w["spots"][0] for w in result["warnings"] if w["code"] in shape}
                self.assertEqual({code: spot.get("angle_deg", spot.get("gap_m")) for code, spot in found.items()}, expected)

    def test_ramps_that_split_in_height_at_the_throat_are_pointed_out(self):
        # 特拉普 2026-12-24 的预演：同一平面，从接点起就一高一低的被拒，先并排走 44 m 同高同坡的通过。
        two, one = "Highway Oneway - 2 lanes", "Highway Oneway - 1 lane"
        nodes = {"L": (-120, 0, 1.1), "O": (0, 0, 1.1), "J": (44, 0, 2.6), "X": (150, 0, 8.7), "Y": (56, 14, 3.0), "Z": (120, 60, 3.0)}
        for merge in (False, True):
            def link(name: str, prefab: str, a: str, b: str, **extra) -> tuple:
                return (name, prefab, b, a, extra) if merge else (name, prefab, a, b, extra)
            low = [link("trunk", two, "L", "O"), link("A", one, "O", "Y", control=[28, 0]), link("A2", one, "Y", "Z")]
            for name, high, height, count in (("一开始就爬升", [link("C", one, "O", "X")], 3.0, 1),
                                              ("先并排再爬升", [link("C", one, "O", "J"), link("C2", one, "J", "X")], 3.0, 0),
                                              ("并排但离地太高", [link("C", one, "O", "J"), link("C2", one, "J", "X")], 6.0, 1)):
                with self.subTest(name, merge=merge):
                    moved = {**nodes, "Y": (56, 14, height), "J": (44, 0, 1.1 + (height - 1.1) * 0.77)}
                    result = self.check(self.roads(moved, *low, *high))
                    self.assertIsNotNone(result["stats"], result["errors"])
                    found = [w for w in result["warnings"] if w["code"] == "RAMP_THROAT"]
                    self.assertEqual([(w["count"], w["spots"][0]["at"]) for w in found], [(1, [0.0, 0.0])] * count)

    def test_ramps_that_only_share_an_end_are_not_a_throat(self):
        one = "Highway Oneway - 1 lane"
        for name, nodes, links in (
                ("两条下匝道对着落到同一路口", {"O": (0, 0), "A": (-110, 0, 6), "B": (110, 0, 6)}, [("R1", one, "A", "O"), ("R2", one, "B", "O")]),
                ("高架上同高并排合流", {"O": (0, 0, 8), "A": (-110, 0, 8), "B": (-110, 24, 8), "E": (110, 0, 8)},
                 [("R1", one, "A", "O"), ("R2", one, "B", "O"), ("T", "Highway Oneway - 2 lanes", "O", "E")])):
            with self.subTest(name):
                result = self.check(self.roads(nodes, *links))
                self.assertIsNotNone(result["stats"], result["errors"])
                self.assertEqual([w for w in result["warnings"] if w["code"] == "RAMP_THROAT"], [])

    def test_kink_against_a_built_road_needs_its_curve(self):
        # 现有道路是弯的：弦线朝东，末端实际朝东北。新路顺着末端接出不算折角；快照没有控制点就不判。
        nodes = {"A": (0, 0), "B": (200, 200)}
        for name, controls, end, kinks in (("顺着弯出去", [-400, 100, -200, -200, 100, -200], (200, 200), 0),
                                           ("沿弦线方向", [-400, 100, -200, -200, 100, -200], (300, 0), 1), ("没有控制点", None, (300, 0), 0),
                                           ("控制点坏了", [None] * 6, (300, 0), 0), ("控制点与端点重合", [-600, 100, 0, 0, 100, 0], (300, 0), 0)):
            data = copy.deepcopy(self.snapshot)
            data["road_graph"]["roads"].append(
                {"road": {"index": 9, "version": 1}, "prefab": "Large Road", "startNode": 2, "endNode": 3, "length": 700, "controls": controls,
                 "start": {"x": -600, "y": 100, "z": 0}, "end": {"x": 0, "y": 100, "z": 0}})
            result = self.check(self.roads({**nodes, "B": end}, ("L", "Large Road", "A", "B")), data)
            with self.subTest(name):
                self.assertEqual(sum(w["code"] == "ROAD_KINK" for w in result["warnings"]), kinks)

    @staticmethod
    def once_built(data: dict, *roads: tuple) -> dict:
        """在快照里加上建成的路：(预制件, 起点, 终点)，点为 (x, y, z)。"""
        data = copy.deepcopy(data)
        for n, (prefab, a, b) in enumerate(roads):
            data["road_graph"]["roads"].append(
                {"road": {"index": 10 + n, "version": 1}, "prefab": prefab, "startNode": 20 + 2 * n, "endNode": 21 + 2 * n, "length": math.dist(a, b),
                 "start": dict(zip("xyz", a)), "end": dict(zip("xyz", b))})
        return data

    def test_ground_roads_across_a_valley_read_the_same_once_built(self):
        # 谷沿 z 方向，深 10 m；一期的路横穿它，快照只有谷两侧的节点。二期的路沿谷底走。
        valley = snapshot(height=lambda x, z: 100 - 10 * math.exp(-((x - 100) / 60) ** 2))
        for prefab, elev, code in (("Highway Twoway - 4 lanes", 0, "EXPRESSWAY_AT_GRADE"), ("Large Road", 10, None)):
            plan = self.roads({"N": (-600, 0), "A": (0, 0), "B": (200, 0), "P": (100, -300, elev), "Q": (100, 300, elev), "E": (0, 300)},
                              ("L1", prefab, "N", "A"), ("L2", prefab, "A", "B"), ("L3", "Medium Road", "B", "E"),
                              ("W", "Medium Road", "P", "Q", {"phase": 2}), ("X", "Medium Road", "E", "Q", {"phase": 2}))
            plan["prefabs"]["Highway Twoway - 4 lanes"] = {"network": {"width": 28, "maxSlope": 0.2}}
            built = self.once_built(valley, (prefab, (-600, 100, 0), (0, 99, 0)), (prefab, (0, 99, 0), (200, 99, 0)))
            for stage, data in (("开工前", valley), ("一期已建", built)):
                with self.subTest(prefab=prefab, stage=stage):
                    self.assertEqual({e["code"] for e in self.check(plan, data)["errors"] if "W" in e["ids"]}, {code} - {None})

    def test_a_built_road_is_recognised_by_its_course_and_height(self):
        def claimed(plan: dict, data: dict) -> dict:
            pieces = city_plan._expand(plan)
            return {pieces[i].op_id: ks for i, ks in city_plan._built(pieces, "road", city_plan._existing_roads(data), data["terrain"]).items()}
        # 同名高架正好从地面路的中点上方十字越过：各认各的。
        plan = self.roads({"N": (-600, 0), "B": (200, 0), "P": (-200, -300, 10), "Q": (-200, 300, 10)}, ("L", "Large Road", "N", "B"), ("V", "Large Road", "P", "Q"))
        data = self.once_built(self.snapshot, ("Large Road", (-600, 100, 0), (200, 100, 0)), ("Large Road", (-200, 110, -300), (-200, 110, 300)))
        self.assertEqual(claimed(plan, data), {"L#1": {1}, "V#1": {2}})
        # 横坡 12% 的山坡上，方案在同名老街正上方架一条高架：老街不是它。
        slope = snapshot(height=lambda x, z: 100 + 0.12 * z)
        plan = self.roads({"A": (-600, 300, 10), "B": (0, 300, 10)}, ("V", "Large Road", "A", "B"))
        self.assertEqual(claimed(plan, self.once_built(slope, ("Large Road", (-600, 136, 300), (0, 136, 300)))), {})
        self.assertEqual(claimed(plan, self.once_built(slope, ("Large Road", (-600, 146, 300), (0, 146, 300)))), {"V#1": {1}})
        # 高架端头也不能算接在老街上；误差内偏高的另一条高架则只提示。
        for y, level in ((136, "errors"), (152, "warnings")):
            result = self.check(plan, self.once_built(slope, ("Medium Road", (-600, y, 300), (0, y, 300))))
            self.assertIn("SNAP_CONFLICT", codes(result, level), y)

    def test_same_elev_does_not_mean_same_level_over_a_valley(self):
        # 两条高架都写 elev 10：横跨谷的那条中段走直线，沿谷底的那条低 12 m，不会在相交处接上。
        valley = snapshot(height=lambda x, z: 100 - 12 * math.exp(-((x - 100) / 120) ** 2))
        plan = self.roads({"N": (-600, 0), "A": (-300, 0, 10), "B": (500, 0, 10), "P": (100, -300, 10), "Q": (100, 300, 10)},
                          ("L1", "Large Road", "N", "A"), ("L2", "Large Road", "A", "B"), ("W", "Medium Road", "P", "Q"))
        self.assertEqual(self.entry(plan, "PHASE_NOT_CONNECTED", valley)["ids"], ["W"])
        self.assertIn("NOT_LEVEL_HERE", codes(self.check(plan, valley), "warnings"))
        self.assertEqual(self.check(plan)["errors"], [])  # 平地上就是普通的平交
        by_id(plan["nodes"], "P").update(z=0)  # 端头接在高架中段：接得上，不提示
        result = self.check(plan, valley)
        self.assertEqual((result["errors"], "NOT_LEVEL_HERE" in codes(result, "warnings")), ([], False))

    def test_crescent_on_an_existing_street(self):
        # 现有街道一整段，新路两头都接在它上面；展开时看不到现有道路，只能在批准前报出来。
        street = self.once_built(self.snapshot, ("Large Road", (-600, 100, 0), (400, 100, 0)))
        street["road_graph"]["roads"][-1]["startNode"] = 2  # 接在高速尽头
        nodes = {"A": (0, 0), "B": (200, 0), "M": (100, 60), "P": (100, 0), "Q": (100, -200)}
        whole = ("F", "Medium Road", "A", "B", {"control": [100, 120]})
        self.assertEqual(self.entry(self.roads(nodes, whole), "SAME_ENDS", street)["existing"], ["10:1"])
        for links in ([("F1", "Medium Road", "A", "M"), ("F2", "Medium Road", "M", "B")],  # 中间加了节点
                      [("X", "Large Road", "P", "Q"), whole]):  # 先修的支路把街道切开了
            self.assertEqual(self.check(self.roads(nodes, *links), street)["errors"], [])

    def test_collinear_grids_at_an_angle_meet_only_at_their_ends(self):
        plan = self.roads({"N": (-600, 0), "A": (0, 0)}, ("L", "Large Road", "N", "A"))
        half = math.sqrt(0.5)
        plan["grids"] = [{"id": name, "phase": 1, "origin": [x, x], "angle_deg": 45, "xs": xs, "zs": [0, 160, 320], "minor": "Small Road"}
                         for name, x, xs in (("G", 0, [0, 160, 320]), ("H", 320 * half, [0, 160]))]
        ends = {p.op_id: (p.path[0], p.path[2]) for p in city_plan._expand(plan)}
        for joint in city_plan.road_joints(plan, self.snapshot, 1)["meet"]:
            if joint["other"]:
                gaps = [min(math.dist(joint["at"], e) for e in ends[op]) for op in (joint["op"], joint["other"])]
                self.assertLess(max(gaps), 8, joint)

    def test_later_road_is_cut_where_an_earlier_one_ends(self):
        # 一期的放射路停在 (300, 0)，二期环路从那里经过，没有画节点；坐标差几米也一样。
        for miss in (0, 3, -3):
            plan = self.roads({"N": (-600, 0), "A": (300 + miss, 0), "P": (300, -250), "Q": (300, 250)},
                              ("L1", "Large Road", "N", "A"), ("R", "Large Road", "P", "Q", {"phase": 2}))
            steps = [s for s in city_plan.phase_steps(plan, 2) if "joins_to" in s]
            with self.subTest(miss=miss):
                self.assertEqual([(s["op_id"], s["joins_to"][1 - n]) for n, s in enumerate(steps)],
                                 [("R#1", ["L1#1"]), ("R#2", ["L1#1", "R#1"])])
                self.assertEqual([(j["op"], j["other"]) for j in city_plan.road_joints(plan, self.snapshot, 2)["meet"]],
                                 [("R#1", "L1#1"), ("R#2", "L1#1"), ("R#1", "R#2")])

    def test_changing_a_later_phase_leaves_the_built_one_alone(self):
        # 一期的弯路 F 两头都搭在二期直路 E 的位置上：断开的只能是 E。
        nodes = {"N": (-600, 0), "A": (0, 0), "B": (200, 0), "Z": (500, 0)}
        first = [("L", "Large Road", "N", "A"), ("F", "Medium Road", "A", "B", {"control": [100, 150]})]
        alone = city_plan.phase_steps(self.roads(nodes, *first), 1)
        plan = self.roads(nodes, *first, ("E", "Large Road", "N", "Z", {"phase": 2}))
        self.assertEqual(city_plan.phase_steps(plan, 1), alone)
        nodes["Y"] = (-300, -200)
        plan = self.roads(nodes, *first, ("E", "Large Road", "Y", "Z", {"phase": 2, "control": [-150, 0]}))
        self.assertEqual(city_plan.phase_steps(plan, 1), alone)
        # E 从 F 的两头经过，中间那段多断一次，才不会与 F 抢同一对节点。
        nodes = {"N": (-600, 0), "A": (0, 0), "B": (200, 0), "Y": (-300, 0), "Z": (500, 0), "O": (0, 300)}
        plan = self.roads(nodes, ("L", "Large Road", "N", "O"), ("U", "Medium Road", "O", "A"), ("F", "Medium Road", "A", "B", {"control": [100, 150]}),
                          ("E", "Large Road", "Y", "Z", {"phase": 2}))
        self.assertEqual([round(p.path[2][0]) for p in city_plan._expand(plan) if p.base == "E"], [0, 100, 200, 500])

    def test_order_does_not_depend_on_how_links_are_listed(self):
        # K 从支路 S 的中段起，S 的另一头接在主干路 T 的中段：先后只能是 T、S、K。
        nodes = {"N": (-600, 0), "Z": (600, 0), "A": (-200, 300), "B": (600, 300), "C": (200, 0), "D": (200, 297), "E": (200, 150), "F": (500, 150)}
        links = [("L1", "Large Road", "N", "Z"), ("S", "Small Road", "C", "D"), ("K", "Large Road", "E", "F"), ("T", "Large Road", "A", "B"),
                 ("W", "Large Road", "A", "N")]
        for listed in (links, links[::-1]):
            order = [s["source"] for s in city_plan.phase_steps(self.roads(nodes, *listed), 1) if "joins_to" in s]
            self.assertLess(order.index("T"), order.index("S"))
            self.assertLess(order.index("S"), order.index("K"))

    def test_grid_edges_drawn_twice_are_built_once(self):
        def grid(name: str, x: int, z: int = 0, **more) -> dict:
            return {"id": name, "phase": 1, "origin": [x, z], "xs": [0, 160, 320], "zs": [0, 160, 320], "minor": "Small Road", **more}
        plan = self.roads({"N": (-600, 0), "A": (0, 0), "B": (320, 0)}, ("L1", "Large Road", "N", "A"), ("T", "Large Road", "A", "B"))
        plan["grids"] = [grid("G", 0), grid("H", 320, minor="Medium Road")]  # 主干路 T 沿 G 的南边，H 与 G 共用一排边
        result = self.check(plan)
        self.assertEqual(result["errors"], [])
        self.assertEqual([(w["ids"], w["edges"]) for w in result["warnings"] if w["code"] == "EDGE_SHARED"],
                         [(["G", "T"], ["G/z0/0", "G/z0/1"]), (["H", "G"], ["H/x0/0", "H/x0/1"])])
        built = [s["op_id"] for s in city_plan.phase_steps(plan, 1) if s["expect"]["kind"] == "net"]
        self.assertEqual(len(built), 2 + 12 - 2 + 12 - 2)
        self.assertFalse({"G/z0/0#1", "H/x0/0#1"} & set(built))
        roads = city_plan._roads_by_id(plan)  # 挂在那条边上的设施按实际的路宽退让
        self.assertEqual([city_plan.road_beside(roads, {"link": link, "t": 0.5}) for link in ("G/z0/1", "G/z1/1")], [("T", "Large Road"), ("G/z1/1", "Small Road")])
        by_id(plan["nodes"], "B")["x"] = 240  # 主干路只走到第二条边的中点
        self.assertEqual(self.check(plan)["errors"], [])
        roads = city_plan._roads_by_id(plan)
        self.assertEqual([city_plan.road_beside(roads, {"link": "G/z0/1", "t": t})[0] for t in (0.25, 0.75)], ["T", "G/z0/1"])
        self.assertEqual([p.path[::2] for p in city_plan._expand(plan) if p.base == "G/z0/1"], [((240.0, 0.0), (320.0, 0.0))])
        by_id(plan["nodes"], "B")["x"] = 320
        plan["grids"][0]["origin"] = [0, 5]  # 错开 5 m 就不是同一条路，路面会叠在一起
        self.assertEqual(self.entry(plan, "COVERED_BY_ROAD")["ids"][0], "G")
        plan["grids"] = [grid("G", 0)]
        by_id(plan["links"], "T")["phase"] = 2  # 网格先修、主干路后修：不能悄悄不修主干路
        self.assertEqual(self.entry(plan, "COVERED_BY_ROAD")["ids"], ["T", "G"])

    def test_street_below_is_not_mistaken_for_the_planned_viaduct(self):
        # 方案在同名老街正上方架一条高架，两头落回老街。
        plan = sample()
        plan.update(facilities=[], transit=[], districts=[], zones=[], reserves=[], grids=[],
                    nodes=[{"id": f"V{i}", "x": x, "z": 300, "elev": e} for i, (x, e) in enumerate(((-600, 0), (-400, 10), (0, 10), (400, 10), (600, 0)))],
                    links=[{"id": f"V{i}", "phase": 1, "net": "road", "prefab": "Large Road", "from": f"V{i}", "to": f"V{i + 1}"} for i in range(4)])
        pieces = city_plan._expand(plan)
        for y, missing in ((100, {0, 1, 2, 3}), (110, {0, 3})):
            street = {"road": {"index": 5, "version": 1}, "prefab": "Large Road", "startNode": 5, "endNode": 6, "length": 1200,
                      "start": {"x": -600, "y": y, "z": 300}, "end": {"x": 600, "y": y, "z": 300}}
            built = city_plan._built(pieces, "road", [{**street, "start": {**street["start"], "x": x}, "end": {**street["end"], "x": x + 200}}
                                                      for x in range(-600, 600, 200)], self.snapshot["terrain"])
            self.assertEqual(set(range(4)) - set(built), missing)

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


class GeometryTests(unittest.TestCase):
    """路网几何检查。样例里 L1 是从 (-600, 0) 到 (0, 0) 的主干路，L3 是 x=160 的南北向支路；现有高速沿 z=0 到 (-600, 0) 为止。"""
    EXPRESS, CARRIAGEWAY, RAMP = "Highway Twoway - 4 lanes", "Highway Oneway - 2 lanes", "Highway Oneway - 1 lane"
    TRAIN, SUBWAY, TRAM = "Double Train Track", "Double Subway Track", "Double Tram Track"
    WIDTHS = {EXPRESS: 28, CARRIAGEWAY: 14, RAMP: 10, "Large Road Oneway": 32, TRAIN: 12, SUBWAY: 12, TRAM: 12, "DrawBridge03": 24}
    CODES = {"EXPRESSWAY_AT_GRADE", "RAIL_CROSSES_ROAD", "CLEARANCE_TOO_LOW", "CURVE_TOO_TIGHT", "CURVE_SLOWS_TRAFFIC", "SLOPE_INSIDE",
             "PARALLEL_TOO_CLOSE", "END_INSIDE_ROAD", "NODES_TOO_CLOSE", "JOINT_WOULD_SNAP"}

    def plan(self, *lines: tuple) -> dict:
        """在样例上加线：(预制件, 起点, 终点[, 其他字段])，起终点为 (x, z[, elev])。编号依次为 A、B、C。"""
        plan = sample()
        plan["prefabs"].update({name: {"network": {"width": width, "maxSlope": 0.2}} for name, width in self.WIDTHS.items()})
        for name, (prefab, start, end, *more) in zip("ABC", lines):
            for side, (x, z, *elev) in (("from", start), ("to", end)):
                plan["nodes"].append({"id": f"{name}-{side}", "x": x, "z": z, "elev": elev[0] if elev else 0})
            plan["links"].append({"id": name, "phase": 1, "net": "track" if "Track" in prefab else "road", "prefab": prefab,
                                  "from": f"{name}-from", "to": f"{name}-to", **(more[0] if more else {})})
        return plan

    def found(self, plan: dict, data: dict | None = None) -> dict[str, str]:
        result = city_plan.validate(plan, data or FLAT)
        self.assertNotIn("BAD_FIELD", codes(result), result["errors"])
        return {entry["code"]: level for level in ("warnings", "errors") for entry in result[level] if entry["code"] in self.CODES}

    def table(self, code: str, *cases: tuple) -> None:
        """每例为 (说明, 级别或 None, 加的线, 可选的快照)。"""
        for label, level, lines, *data in cases:
            with self.subTest(label):
                self.assertEqual(self.found(self.plan(*lines), *data).get(code), level)

    @staticmethod
    def city(prefab: str, y: float, start: tuple = (-300, -400), end: tuple = (-300, 400)) -> dict:
        """现状再加一条路，默认在 x=-300 处与 L1 相交。"""
        data = copy.deepcopy(FLAT)
        data["road_graph"]["roads"].append(
            {"road": {"index": 5, "version": 1}, "prefab": prefab, "startNode": 5, "endNode": 6, "length": 800,
             "start": {"x": start[0], "y": y, "z": start[1]}, "end": {"x": end[0], "y": y, "z": end[1]}})
        return data

    def test_sample_has_no_geometry_findings(self):
        self.assertEqual(self.found(sample()), {})

    def test_expressway_meets_other_roads_only_through_ramps(self):
        cross = (-300, -300), (-300, 300)
        exit_ = (-1500, 0), (-1300, 90)  # 从现有高速中段引出
        self.table(
            "EXPRESSWAY_AT_GRADE",
            ("与主干路十字平交", "errors", [(self.EXPRESS, *cross)]),
            ("class 写成快速路也算", "errors", [("Large Road", *cross, {"class": "expressway"})]),
            ("普通路十字相交", None, [("Medium Road", *cross)]),
            ("上跨", None, [(self.EXPRESS, (-300, -300, 10), (-300, 300, 10))]),
            ("下穿", None, [(self.EXPRESS, (-300, -300, -10), (-300, 300, -10))]),
            ("快速路端头丁字接主干路中段", "errors", [(self.EXPRESS, (-300, 0), (-300, 300))]),
            ("快速路首尾接主干路", None, [(self.EXPRESS, (2000, 300), (2090, 300))]),
            ("快速路与快速路平交", "errors", [(self.EXPRESS, (-300, 200), (-300, 700)), (self.EXPRESS, (-600, 400), (-100, 400))]),
            ("主干路端头接现有高速中段", "errors", [("Large Road", *exit_, {"class": "arterial"})]),
            ("主干路横穿现有高速", "errors", [("Large Road", (-1500, -200), (-1500, 200), {"class": "arterial"})]),
            ("匝道驶出现有高速", None, [(self.RAMP, *exit_), ("Large Road", (-1300, 90), (-900, 300), {"class": "arterial"})]),
            ("双车道出口没标匝道", "errors", [(self.CARRIAGEWAY, *exit_)]),
            ("双车道出口标了匝道", None, [(self.CARRIAGEWAY, *exit_, {"ramp": True})]),
            ("匝道横穿高速", "errors", [(self.RAMP, (-1500, -90), (-1300, 90))]),
            ("匝道在高速中线上断成两条也是横穿", "errors", [(self.RAMP, (-1500, -200), (-1500, 0)), (self.RAMP, (-1500, 0), (-1500, 200))]),
            ("多车道匝道断成两条", "errors", [("Large Road Oneway", (-1500, -200), (-1500, 0), {"ramp": True}),
                                    ("Large Road Oneway", (-1500, 0), (-1500, 200), {"ramp": True})]),
            ("同侧一进一出", None, [(self.RAMP, (-1700, 90), (-1500, 0)), (self.RAMP, (-1500, 0), (-1300, 90))]),
            ("两侧匝道在同一处都汇入", None, [(self.RAMP, (-1700, -90), (-1500, 0)), (self.RAMP, (-1300, 90), (-1500, 0))]),
            ("贴着高速从两侧一进一出", None, [(self.RAMP, (-1800, -30), (-1500, 0)), (self.RAMP, (-1500, 0), (-1200, 30))]),
            ("两幅单行高速并入一条主干路", None, [(self.CARRIAGEWAY, (100, 700), (300, 720)), (self.CARRIAGEWAY, (100, 740), (300, 720)),
                                        ("Large Road", (300, 720), (600, 720), {"class": "arterial"})]),
            ("L1 横穿现有高速", "errors", [], self.city(self.EXPRESS, 100)),
            ("L1 从现有高架下穿过", None, [], self.city(self.EXPRESS, 110)))
        # 立交自带的路端属于建筑，照旧可以接。
        data = self.city(self.EXPRESS, 100, (-300, 0), (-300, 400))
        self.assertIn("EXPRESSWAY_AT_GRADE", self.found(sample(), data))
        data["road_graph"]["roads"][-1]["partOfBuilding"] = True
        self.assertNotIn("EXPRESSWAY_AT_GRADE", self.found(sample(), data))

    def test_ramps_that_already_cross_are_not_blamed_on_the_plan(self):
        # 现有高速在 (-1500, 0) 处两侧各有一条匝道，一条驶入、一条驶离。
        data = copy.deepcopy(FLAT)
        main = data["road_graph"]["roads"].pop()
        spots = {1: (-3400, 0), 2: (-600, 0), 3: (-1500, 0), 4: (-1700, -90), 5: (-1300, 90)}
        for n, (prefab, a, b) in enumerate(((main["prefab"], 1, 3), (main["prefab"], 3, 2), (self.RAMP, 4, 3), (self.RAMP, 3, 5))):
            data["road_graph"]["roads"].append(
                {"road": {"index": 50 + n, "version": 1}, "prefab": prefab, "startNode": a, "endNode": b, "length": math.dist(spots[a], spots[b]),
                 "start": {"x": spots[a][0], "y": 100, "z": spots[a][1]}, "end": {"x": spots[b][0], "y": 100, "z": spots[b][1]}})
        joins, leaves = (self.RAMP, (-1650, 90), (-1500, 0)), (self.RAMP, (-1500, 0), (-1650, 90))
        self.table("EXPRESSWAY_AT_GRADE", ("北侧再接一条汇入的", None, [leaves], data), ("北侧再接一条与南侧连通的", "errors", [joins[:1] + ((-1500, 0), (-1350, 90))], data))
        found = next(e for e in city_plan.validate(self.plan((self.RAMP, (-1500, -200), (-1500, 200))), FLAT)["errors"] if e["code"] == "EXPRESSWAY_AT_GRADE")
        self.assertNotIn("ramp: true", found["message"])  # 本来就是匝道，再标也没有用

    @staticmethod
    def after(plan: dict, phase: int) -> dict:
        """某期的路按步骤建成后的快照：同名、同坐标，端点相同的共用节点。"""
        data = copy.deepcopy(FLAT)
        nodes = {(-600.0, 0.0): 2}
        for n, p in enumerate(s["params"] for s in city_plan.phase_steps(plan, phase) if s["route"] == "/build/road/connect"):
            a, b = (p["x1"], p["z1"]), (p["x2"], p["z2"])
            data["road_graph"]["roads"].append(
                {"road": {"index": 40 + n, "version": 1}, "prefab": p["prefab"], "length": math.dist(a, b),
                 "startNode": nodes.setdefault(a, 200 + len(nodes)), "endNode": nodes.setdefault(b, 200 + len(nodes)),
                 "start": {"x": a[0], "y": 100, "z": a[1]}, "end": {"x": b[0], "y": 100, "z": b[1]}})
        return data

    def test_ramps_stay_ramps_once_built(self):
        # 一期两条双车道匝道从现有高速下到 (-1200, 300)，二期主干路从那里穿过。
        plan = self.plan((self.CARRIAGEWAY, (-1500, 0), (-1200, 300), {"ramp": True}),
                         (self.CARRIAGEWAY, (-1200, 300), (-900, 0), {"ramp": True}),
                         ("Large Road", (-1200, 300), (-1200, 700), {"phase": 2, "class": "arterial"}))
        self.assertNotIn("EXPRESSWAY_AT_GRADE", self.found(plan))
        built = self.after(plan, 1)
        self.assertNotIn("EXPRESSWAY_AT_GRADE", self.found(plan, built))
        # 被匝道接入的同名高速主线不能跟着变成匝道：主干路接在主线中段仍要拦。
        built["road_graph"]["roads"][0]["prefab"] = self.CARRIAGEWAY
        plan["links"].append({**plan["links"][-1], "id": "M", "from": "A-from", "to": "C-to"})
        self.assertEqual(self.found(plan, built).get("EXPRESSWAY_AT_GRADE"), "errors")

    def test_height_read_within_terrain_error_may_still_be_at_grade(self):
        def slope(data: dict) -> dict:  # 相交处附近地形起伏 4 m，误差 2 m
            data["terrain"] = snapshot(height=lambda x, z: 100 + (4 if x < -350 else 0))["terrain"]
            return data
        for prefab, y, code in ((self.EXPRESS, 106, "EXPRESSWAY_AT_GRADE"), (self.EXPRESS, 108, None), ("Medium Road", 106, None)):
            with self.subTest(prefab=prefab, y=y):
                self.assertEqual(self.found(sample(), slope(self.city(prefab, y))).get("EXPRESSWAY_AT_GRADE"), "warnings" if code else None)
        main = (-300, -400), (-300, 400)
        self.table("RAIL_CROSSES_ROAD",
                   ("现有铁路高差 6 m", "warnings", [], slope(self.rail((self.TRAIN, 106, *main)))),
                   ("平地上高差 6 m 是另一层", None, [], self.rail((self.TRAIN, 106, *main))))
        self.assertNotIn("EXPRESSWAY_AT_GRADE", self.found(sample(), self.city(self.EXPRESS, 106)))

    def test_track_must_pass_through_its_nodes(self):
        def bend(prefab: str, angle: float, **more: list) -> list:
            turn = math.radians(angle)
            return [(prefab, (-900, 400), (-600, 400)), (prefab, (-600, 400), (-600 + 300 * math.cos(turn), 400 + 300 * math.sin(turn)), more)]
        # 端头至少各退 10 m（地铁 9、有轨电车 8）：双线火车半径 33.8 m，转角超过 2·atan(10/33.8)=33 度就没有把握。
        self.table(
            "CURVE_TOO_TIGHT",
            ("火车 30 度", None, bend(self.TRAIN, 30)), ("火车 37 度", "warnings", bend(self.TRAIN, 37)),
            ("火车 90 度", "errors", bend(self.TRAIN, 90)), ("地铁 35 度", None, bend(self.SUBWAY, 35)),
            ("地铁 90 度", "errors", bend(self.SUBWAY, 90)), ("有轨电车 90 度", None, bend(self.TRAM, 90)),
            ("控制点与前一段对齐的弯", None, [(self.TRAIN, (-900, 400), (-600, 400)), (self.TRAIN, (-600, 400), (-400, 600), {"control": [-400, 400]})]),
            ("道岔只有一个方向通", None, [(self.TRAIN, (-900, 400), (-300, 400)), (self.TRAIN, (-600, 400), (-400, 460), {"control": [-500, 400]})]),
            ("垂直顶到直通轨道上", "errors", [(self.TRAIN, (-900, 400), (-300, 400)), (self.TRAIN, (-600, 400), (-600, 700))]),
            ("不同层互不相接", None, [(self.TRAIN, (-900, 400), (-600, 400)), (self.TRAIN, (-600, 400, 10), (-600, 700, 10))]),
            ("直角接现有轨道", "errors", [(self.TRAIN, (-600, 400), (-600, 700))], self.rail((self.TRAIN, 100, (-900, 400), (-600, 400)))))

    def test_road_ends_on_both_sides_of_a_track_are_pulled_across_it(self):
        rail = self.rail((self.TRAIN, 100, (900, -300), (900, -120)))
        self.table(
            "RAIL_CROSSES_ROAD",
            ("各停在轨道外 3 m", "errors", [("Large Road", (600, -200), (897, -200)), ("Large Road", (903, -200), (1200, -200))], rail),
            ("相距 20 m 接不上", None, [("Large Road", (600, -200), (890, -200)), ("Large Road", (910, -200), (1200, -200))], rail))

    def test_ramp_flag_needs_a_oneway_road(self):
        for prefab, refused in ((self.CARRIAGEWAY, False), (self.EXPRESS, True)):
            result = city_plan.validate(self.plan((prefab, (-1500, 0), (-1300, 90), {"ramp": True})), FLAT)
            self.assertEqual("BAD_FIELD" in codes(result), refused)

    def test_level_crossing_depends_on_track_and_road(self):
        over_l1, over_l3 = ((-300, -300), (-300, 300)), ((60, -100), (400, -100))
        self.table(
            "RAIL_CROSSES_ROAD",
            ("火车过支路", "warnings", [(self.TRAIN, *over_l3)]),
            ("火车过主干路", "errors", [(self.TRAIN, *over_l1)]),
            ("火车过快速路", "errors", [(self.EXPRESS, (-300, 200), (-300, 700)), (self.TRAIN, (-600, 400), (-100, 400))]),
            ("火车从上面过主干路", None, [(self.TRAIN, (-300, -300, 10), (-300, 300, 10))]),
            ("地铁轨道不能与任何道路共面", "errors", [(self.SUBWAY, *over_l3)]),
            ("有轨电车可以", None, [(self.TRAM, *over_l1)]),
            ("火车过现有支路", "warnings", [(self.TRAIN, (-400, 100), (-200, 100))], self.city("Small Road", 100)),
            ("火车过现有高速", "errors", [(self.TRAIN, (-1500, -90), (-1500, 90))]))
        plan = self.plan((self.TRAIN, *over_l1))
        plan["prefabs"][self.TRAIN]["network"]["layers"] = "TramTrack"  # 桥读到的层优先于名字
        self.assertNotIn("RAIL_CROSSES_ROAD", self.found(plan))

    def test_clearance_between_levels(self):
        def over(prefab: str, elev: float) -> list:
            return [(prefab, (-300, -300, elev), (-300, 300, elev))]
        # 道路车高 5 m、桥身 2 m；火车桥身 2.5 m；隧道顶：地铁 5 m、火车 7 m，地面路基 0.4 m。差得比高差少时游戏会自动凑够，
        # 只警告；DrawBridge03 桥身厚 6.7 m，要 11.7 m，差 5.5 m 时凑不够。
        self.table(
            "CLEARANCE_TOO_LOW",
            ("公路上跨差 6 m", "warnings", over("Medium Road", 6)), ("公路上跨差 7 m", None, over("Medium Road", 7)),
            ("火车上跨差 7 m", "warnings", over(self.TRAIN, 7)), ("火车上跨差 7.5 m", None, over(self.TRAIN, 7.5)),
            ("地铁下穿 5 m", "warnings", over(self.SUBWAY, -5)), ("地铁下穿 6 m", None, over(self.SUBWAY, -6)),
            ("火车下穿 7 m", "warnings", over(self.TRAIN, -7)), ("火车下穿 8 m", None, over(self.TRAIN, -8)),
            ("整层 10 m", None, over("Medium Road", 10)),
            ("厚桥身差 5.5 m", "errors", over("DrawBridge03", 5.5)), ("厚桥身差 6 m", "warnings", over("DrawBridge03", 6)),
            ("不相交但叠在上面", "warnings", [(self.TRAIN, (-500, 5, 6), (-100, 5, 6))]),
            ("从同一路口很快升上去", None, [("Large Road", (-500, 0, 0), (-430, 20, 12))]),
            ("贴着主路慢慢爬升", "warnings", [("Large Road", (-500, 0, 0), (-300, 40, 12))]),
            ("现有高架差 6 m", "warnings", [], self.city("Medium Road", 106)),
            ("现有高架差 7 m", None, [], self.city("Medium Road", 107)))
        rough = self.city("Medium Road", 106)  # 地形起伏大，高差读不准：只提示
        rough["terrain"] = snapshot(height=lambda x, z: 100 + (4 if x < -350 else 0))["terrain"]
        self.assertEqual(self.found(sample(), rough).get("CLEARANCE_TOO_LOW"), "warnings")

    def test_curve_radius(self):
        def corner(prefab: str, leg: float, **more: str) -> list:  # 两腿相等的直角弯，最小半径是腿长的 0.707 倍
            return [(prefab, (-400, 400), (-400 + leg, 400 + leg), {"control": [-400, 400 + leg], **more})]
        # 主干路宽 32，半径不到 16 m 路缘会折回来；火车 1/radians(1.8)=31.8 m、地铁 22.9 m，双线各加 2 m。
        self.table(
            "CURVE_TOO_TIGHT",
            ("主干路 14 m", "errors", corner("Large Road", 20)), ("主干路 21 m", None, corner("Large Road", 30)),
            ("火车 28 m", "errors", corner(self.TRAIN, 40)), ("火车 42 m", None, corner(self.TRAIN, 60)),
            ("地铁 28 m", None, corner(self.SUBWAY, 40)), ("地铁 21 m", "errors", corner(self.SUBWAY, 30)))
        self.table(
            "CURVE_SLOWS_TRAFFIC",
            ("主干路 21 m", "warnings", corner("Large Road", 30, **{"class": "arterial"})),
            ("主干路 71 m", None, corner("Large Road", 100, **{"class": "arterial"})),
            ("快速路 71 m", "warnings", corner(self.EXPRESS, 100)), ("快速路 212 m", None, corner(self.EXPRESS, 300)),
            ("匝道 71 m", None, corner(self.RAMP, 100)))

    def test_steepest_part_inside_a_road(self):
        ridge = snapshot(height=lambda x, z: 100 + max(0.0, 60 - abs(x + 300) / 2) * (z > 250))  # 途中 50% 的山脊
        road = (-600, 400), (-20, 400)
        self.table("SLOPE_INSIDE", ("翻过山脊", "warnings", [("Medium Road", *road)], ridge), ("平地", None, [("Medium Road", *road)]),
                   ("隧道穿山", None, [("Medium Road", (-600, 400, -10), (-20, 400, -10))], ridge))
        result = city_plan.validate(self.plan(("Medium Road", *road)), ridge)
        self.assertNotIn("SLOPE_EXCEEDED", codes(result))  # 两端等高，平均坡度为 0

    def test_road_beside_or_ending_inside_another(self):
        self.table(
            "PARALLEL_TOO_CLOSE",  # 主干路半宽 16，加 4 m 净距：中线至少相距 36 m
            ("相距 30 m", "warnings", [("Large Road", (-500, 30), (-100, 30))]),
            ("相距 40 m", None, [("Large Road", (-500, 40), (-100, 40))]),
            ("叠在一起", "warnings", [("Large Road", (-500, 0), (-100, 0))]),
            ("首尾相接", None, [("Large Road", (2000, 300), (2090, 320))]),
            ("垂直相交", None, [("Large Road", (-300, -300), (-300, 300))]),
            ("在另一层", None, [("Large Road", (-500, 30, 10), (-100, 30, 10))]),
            ("贴着现有道路", "warnings", [("Large Road", (-1500, 20), (-900, 20))]))
        self.table(
            "END_INSIDE_ROAD",
            ("离中线 12 m", "warnings", [("Small Road", (-300, 12), (-300, 300))]),
            ("在吸附范围内", None, [("Small Road", (-300, 7), (-300, 300))]),
            ("在路面外", None, [("Small Road", (-300, 18), (-300, 300))]))

    @staticmethod
    def rail(*lines: tuple, data: dict | None = None) -> dict:
        """现状加现有轨道：每条为 (预制件, y, 起点, 终点)，节点按坐标编号。"""
        data = copy.deepcopy(data or FLAT)
        nodes: dict[tuple, int] = {}
        data["rail_graph"] = {"junctions": [], "roads": [
            {"road": {"index": 70 + i, "version": 1}, "prefab": prefab, "length": math.dist(start, end),
             "startNode": nodes.setdefault(start, 80 + len(nodes)), "endNode": nodes.setdefault(end, 80 + len(nodes)),
             "start": {"x": start[0], "y": y, "z": start[1]}, "end": {"x": end[0], "y": y, "z": end[1]}}
            for i, (prefab, y, start, end) in enumerate(lines)]}
        return data

    def test_crossing_an_existing_track(self):
        main = (self.TRAIN, 100, (-300, -400), (-300, 400))  # 在 x=-300 处与主干路 L1 相交
        side = (60, -100), (400, -100)                       # 与支路 L3 相交
        north = (-600, 400), (-100, 400)
        over = (-300, 200), (-300, 700)                      # 与 north 相交
        self.table(
            "RAIL_CROSSES_ROAD",
            ("现有铁路过主干路", "errors", [], self.rail(main)),
            ("现有铁路过支路只警告", "warnings", [], self.rail((self.TRAIN, 100, *side))),
            ("现有地铁不能与支路共面", "errors", [], self.rail((self.SUBWAY, 100, *side))),
            ("现有有轨电车轨道放行", None, [], self.rail((self.TRAM, 100, *main[2:]))),
            ("现有高架铁路跨过主干路", None, [], self.rail((self.TRAIN, 110, *main[2:]))),
            ("快速路过现有铁路", "errors", [(self.EXPRESS, *over)], self.rail((self.TRAIN, 100, *north))),
            ("快速路跨线桥", None, [(self.EXPRESS, (-300, 200, 10), (-300, 700, 10))], self.rail((self.TRAIN, 100, *north))),
            ("新轨道过现有轨道", None, [(self.TRAIN, *over)], self.rail((self.TRAIN, 100, *north))))
        self.table(
            "CLEARANCE_TOO_LOW",
            ("公路跨现有铁路 8 m", "warnings", [(self.EXPRESS, (-300, 200, 8), (-300, 700, 8))], self.rail((self.TRAIN, 100, *north))),
            ("公路跨现有铁路 9 m", None, [(self.EXPRESS, (-300, 200, 9), (-300, 700, 9))], self.rail((self.TRAIN, 100, *north))),
            ("现有铁路高架差 7 m", "warnings", [], self.rail((self.TRAIN, 107, *main[2:]))),
            ("现有铁路高架差 8 m", None, [], self.rail((self.TRAIN, 108, *main[2:]))),
            ("新轨道跨现有轨道 8 m", "warnings", [(self.TRAIN, (-300, 200, 8), (-300, 700, 8))], self.rail((self.TRAIN, 100, *north))),
            ("新轨道跨现有轨道 10 m", None, [(self.TRAIN, (-300, 200, 10), (-300, 700, 10))], self.rail((self.TRAIN, 100, *north))))

    def test_running_beside_an_existing_track(self):
        line = self.rail((self.TRAIN, 100, (-600, 400), (-100, 400)))
        self.table(
            "PARALLEL_TOO_CLOSE",  # 轨道半宽 6：两条轨道至少相距 16 m，主干路至少 26 m
            ("新轨道相距 14 m", "warnings", [(self.TRAIN, (-500, 414), (-200, 414))], line),
            ("新轨道相距 20 m", None, [(self.TRAIN, (-500, 420), (-200, 420))], line),
            ("主干路相距 24 m", "warnings", [("Large Road", (-500, 424), (-200, 424))], line),
            ("主干路相距 30 m", None, [("Large Road", (-500, 430), (-200, 430))], line))

    def test_joining_an_existing_track_is_not_a_finding(self):
        west, east = ((-1500, 400), (-900, 400)), ((-900, 400), (-300, 400))
        stub, through = self.rail((self.TRAIN, 100, *west)), self.rail((self.TRAIN, 100, *west), (self.TRAIN, 100, *east))
        turnout = (self.TRAIN, (-900, 400), (-700, 440), {"control": [-800, 400]})  # 从节点切线分岔
        rough = self.rail((self.TRAIN, 106, *west))  # 端头高差读出 6 m，但在地形误差内
        rough["terrain"] = snapshot(height=lambda x, z: 100 + (4 if x < -950 else 0))["terrain"]
        for label, lines, data in (
                ("从现有端点顺延", [(self.TRAIN, (-900, 400), (-500, 400))], stub),
                ("从现有节点分岔", [turnout], through),
                ("岔到现有轨道中段", [(self.TRAIN, (-1200, 400), (-1000, 440), {"control": [-1100, 400]})], stub),
                ("地形起伏处接端头", [(self.TRAIN, (-900, 400), (-500, 500))], rough)):
            with self.subTest(label):
                self.assertEqual(self.found(self.plan(*lines), data), {})
        self.table(
            "CLEARANCE_TOO_LOW",  # 平地上端头差 6 m 就是另一层，不算接轨
            ("端头高差 6 m", "warnings", [(self.TRAIN, (-900, 400), (-500, 500))], self.rail((self.TRAIN, 106, *west))))
        self.table(
            "PARALLEL_TOO_CLOSE",
            ("接上后折回去一直贴着", "warnings", [(self.TRAIN, (-900, 400), (-1400, 408))], stub))

    def both(self, prefab: str) -> dict:
        """同一段同时出现在 road_graph 和 rail_graph 里。"""
        north = (-600, 400), (-100, 400)
        data = self.rail((prefab, 100, *north), data=self.city(prefab, 100, *north))
        data["rail_graph"]["roads"][0]["road"] = dict(data["road_graph"]["roads"][-1]["road"])
        return data

    def test_existing_tracks_are_reported_once(self):
        north, over = ((-600, 400), (-100, 400)), (self.EXPRESS, (-300, 200), (-300, 700))
        built = self.rail((self.TRAIN, 100, *north))  # 方案里的轨道已经修好，重编工单
        for label, lines, data in (("已建成的轨道不和自己比", [(self.TRAIN, *north), over], built),
                                   ("铁路混进路网图只按轨道报一次", [over], self.both(self.TRAIN))):
            with self.subTest(label):
                plan = self.plan(*lines)
                result = city_plan.validate(plan, data)
                found = [e["code"] for e in result["errors"] + result["warnings"] if e["code"] in self.CODES | {"EXPRESSWAY_AT_GRADE"}]
                self.assertEqual(found, ["RAIL_CROSSES_ROAD"])
        with self.subTest("带轨道的道路按道路算"):
            self.assertEqual(self.found(self.plan(over), self.both("Medium Road Tram Track")), {"EXPRESSWAY_AT_GRADE": "errors"})

    def test_missing_rail_graph_is_only_a_notice(self):
        for data in (FLAT, {**FLAT, "rail_graph": {"error": "404"}}):
            result = city_plan.validate(sample(), data)
            self.assertEqual(result["errors"], [])
            self.assertEqual([w["field"] for w in result["warnings"] if w["code"] == "RAIL_NOT_CHECKED"], ["snapshot.rail_graph"])
        self.assertNotIn("RAIL_NOT_CHECKED", codes(city_plan.validate(sample(), self.rail()), "warnings"))

    def test_nodes_too_close(self):
        for gap, level in((20, "warnings"), (40, None), (0, None)):  # 0 是同一个十字路口
            with self.subTest(gap=gap):
                plan = self.plan(("Medium Road", (-300, 0), (-300, 300)), ("Medium Road", (-300 + gap, 0), (-300 + gap, -300)))
                self.assertEqual(self.found(plan).get("NODES_TOO_CLOSE"), level)
        plan = self.plan(("Small Road", (-300, 0), (-300, 300)), ("Small Road", (-280, 0), (-280, -300)))
        self.assertEqual(self.found(plan).get("NODES_TOO_CLOSE"), "warnings")  # 路再窄也要 24 m
        # 横路宽 32 m：两个路口相距 30 m 也会重叠。
        plan = self.plan(("Large Road", (-300, 0), (-300, 300)), ("Large Road", (-270, 0), (-270, -300)))
        self.assertEqual(self.found(plan).get("NODES_TOO_CLOSE"), "warnings")


class CubicTests(unittest.TestCase):
    ENDS, CONTROLS = ((-600, 300), (-100, 500)), ([-300, 300], [-400, 500])  # 中间反向弯

    def plan(self, **line: list) -> dict:
        plan = sample()
        plan["nodes"] += [{"id": f"Q{i}", "x": x, "z": z, "elev": 10 * i} for i, (x, z) in enumerate(self.ENDS)]
        plan["links"].append({"id": "Q", "phase": 1, "net": "road", "prefab": "Medium Road", "from": "Q0", "to": "Q1", **line})
        return plan

    def test_steps_are_quadratics_that_follow_the_curve(self):
        a, b, c, d = self.ENDS[0], *self.CONTROLS, self.ENDS[1]
        curve = [tuple(u ** 3 * a[k] + 3 * u * u * t * b[k] + 3 * u * t * t * c[k] + t ** 3 * d[k] for k in (0, 1))
                 for t in (i / 2000 for i in range(2001)) for u in (1 - t,)]
        steps = [s["params"] for s in city_plan.phase_steps(self.plan(controls=[list(b), list(c)]), 1) if s["source"] == "Q"]
        self.assertGreater(len(steps), 1)
        self.assertEqual((steps[0]["x1"], steps[0]["z1"], steps[-1]["x2"], steps[-1]["z2"]), (*a, *d))
        for p in steps:
            self.assertLessEqual({"cx", "cz"}, set(p))
            for t in (0, 0.25, 0.5, 0.75, 1):
                spot = [(1 - t) ** 2 * p[k + "1"] + 2 * t * (1 - t) * p["c" + k] + t * t * p[k + "2"] for k in "xz"]
                self.assertLess(min(math.dist(spot, q) for q in curve), 0.65)  # 容差 0.5，另加曲线取点的间隔
        for p, q in zip(steps, steps[1:]):
            self.assertEqual((p["x2"], p["z2"], p.get("e2")), (q["x1"], q["z1"], q.get("e1")))
            self.assertAlmostEqual(math.atan2(p["z2"] - p["cz"], p["x2"] - p["cx"]), math.atan2(q["cz"] - q["z1"], q["cx"] - q["x1"]), places=2)
        length = sum(math.dist(p, q) for p, q in zip(curve, curve[1:])) / 1000
        km = [city_plan.plan_stats(plan)["phases"][0]["net_km"].get("collector", 0) for plan in (self.plan(controls=[list(b), list(c)]), sample())]
        self.assertAlmostEqual(km[0] - km[1], length, places=1)

    def test_elevated_quadratic_written_as_cubic_is_the_same_road(self):
        middle = -350, 300
        controls = [[e[k] + (middle[k] - e[k]) * 2 / 3 for k in (0, 1)] for e in self.ENDS]
        as_cubic, as_quadratic = (city_plan.phase_steps(self.plan(**line), 1) for line in ({"controls": controls}, {"control": list(middle)}))
        self.assertEqual(len(as_cubic), len(as_quadratic))
        for p, q in zip(as_cubic, as_quadratic):
            self.assertEqual(set(p["params"]), set(q["params"]))
            for key, value in p["params"].items():
                self.assertAlmostEqual(value, q["params"][key], places=2) if isinstance(value, float) else self.assertEqual(value, q["params"][key])

    def test_cubic_is_used_by_checks_and_map(self):
        plan = self.plan(controls=[[-300, -300], [-400, -300]])  # 端点都在 L1 北侧，曲线南穿 L1 两次
        for node in plan["nodes"][-2:]:
            node["elev"] = 0
        self.assertEqual(codes(city_plan.validate(plan, FLAT)), set())  # 靠中段的交叉接入外部连接
        roads = [r for r in city_plan.render_input(plan, FLAT)["roads"] if str(r["id"]).startswith("Q#")]
        self.assertLess(min(z for r in roads for _, z in r["points"]), -50)

    def test_split_joints_keep_away_from_the_ends(self):
        # 拐点离一头很近的平顺曲线：不能拆出桥不收的短段。
        for a, b, c, d in (((0, 0), (107, 41), (221, 86), (300, 0)), ((0, 0), (74, -18), (150, -37), (200, 0)), ((0, 0), (29, 11), (68, 27), (100, 0))):
            with self.subTest(d=d):
                parts = city_plan._quadratics((a, (b, c), d))
                self.assertGreater(min(math.dist(p[0], p[2]) for p in parts), 8)
                self.assertEqual((parts[0][0], parts[-1][2]), (a, d))
                for t in (i / 200 for i in range(201)):
                    u = 1 - t
                    spot = tuple(u ** 3 * a[k] + 3 * u * u * t * b[k] + 3 * u * t * t * c[k] + t ** 3 * d[k] for k in (0, 1))
                    self.assertLess(min(city_plan._nearest(p, spot)[0] for p in map(city_plan._polyline, parts)), 0.6)

    def test_joint_beside_another_road_is_named(self):
        def ramp(end: tuple, *controls: tuple) -> dict:
            plan = sample()
            plan["prefabs"]["Highway Oneway - 1 lane"] = {"network": {"width": 10, "maxSlope": 0.2}}
            plan["nodes"] += [{"id": "Q0", "x": -1500, "z": 0}, {"id": "Q1", "x": end[0], "z": end[1]}]
            plan["links"].append({"id": "Q", "phase": 1, "net": "road", "prefab": "Highway Oneway - 1 lane", "from": "Q0", "to": "Q1",
                                  "controls": [list(c) for c in controls]})
            return [e for e in city_plan.validate(plan, FLAT)["errors"] if e["code"] != "TILE_NOT_OWNED"]
        self.assertEqual(ramp((-1307, 40), (-1435, 0), (-1378, 40)), [])  # 切向驶出现有高速
        # 贴着高速走了很远才离开，接头避不开；要说清是拆段接头的事，不能只说与快速路平交。
        found = ramp((-900, 200), (-1200, 9), (-1000, -10))
        self.assertEqual([(e["code"], e["ids"], e["existing"]) for e in found], [("JOINT_WOULD_SNAP", ["Q"], ["1:1"])])

    def test_joints_can_be_moved_off_a_road_that_the_curve_flies_over(self):
        # 离地 10 m 的 S 形高架从现有高速或同期的地面路上方越过，拐点正好压在那条路上。
        def snapped(plan: dict) -> list:
            return [e for e in city_plan.validate(plan, FLAT)["errors"] if e["code"] in ("JOINT_WOULD_SNAP", "SNAP_CONFLICT")]
        for x, host in ((-1500, {"existing": ["1:1"]}), (-300, {"ids": ["Q", "L1"]})):
            with self.subTest(x=x):
                plan = self.plan(controls=[[x + 200, -100], [x - 100, 100]])
                for node, (at, z) in zip(plan["nodes"][-2:], ((x, -200), (x + 100, 200))):
                    node.update(x=at, z=z, elev=10)
                [found] = snapped(plan)
                self.assertEqual((found["code"], {key: found[key] for key in host}), ("JOINT_WOULD_SNAP", host))
                self.assertLess(math.dist(found["at"], (x + 50, 0)), 8)
                by_id(plan["links"], "Q")["splits"] = found["splits"]
                self.assertEqual(snapped(plan), [])
                steps = [s["params"] for s in city_plan.phase_steps(plan, 1) if s["source"] == "Q"]
                self.assertEqual(len(steps), len(found["splits"]) + 1)
                self.assertGreater(min(abs(p["z2"]) for p in steps), 8)
                self.assertEqual({(p["e1"], p["e2"]) for p in steps}, {(10, 10)})

    def test_splits_must_match_the_curve(self):
        controls = [list(c) for c in self.CONTROLS]
        for line, refused in (({"controls": controls, "splits": [0.203125, 0.4375, 0.515625, 0.640625]}, False), ({"controls": controls, "splits": [0.5]}, True),
                              ({"controls": controls, "splits": []}, True), ({"controls": controls, "splits": [0.5, 0.25, 0.75]}, True),
                              ({"control": [-350, 300], "splits": [0.5]}, True)):
            with self.subTest(line=line):
                self.assertEqual("BAD_FIELD" in codes(city_plan.validate(self.plan(**line), FLAT)), refused)

    def test_bad_controls_are_refused(self):
        for line in ({"controls": [[0, 0]]}, {"controls": [[0, 0], [1, "a"]]}, {"control": [0, 0], "controls": [[0, 0], [1, 1]]}):
            with self.subTest(line=line):
                self.assertEqual(codes(city_plan.validate(self.plan(**line), FLAT)), {"BAD_FIELD"})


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
            self.assertEqual(set(step) - {"resolve", "joins_to"}, {"seq", "op_id", "source", "route", "params", "expect"})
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

    def test_road_ends_name_what_they_should_join(self):
        plan = sample()
        plan["prefabs"]["Trumpet"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": [{"x": 60, "z": 0}]}
        plan["facilities"].append({"id": "X", "phase": 1, "service": "road", "place": "interchange", "prefab": "Trumpet",
                                   "x": -300, "z": 400, "rotation": 0})
        plan["nodes"] += [{"id": name, "x": x, "z": z, "elev": elev} for name, x, z, elev in (
            ("P", -300, 0, 0), ("Q", -240, 400, 0), ("S", -300, -300, 0), ("U", -300, 6, 10), ("V", -500, -400, 0))]
        plan["links"] += [{"id": name, "phase": phase, "net": "road", "prefab": "Medium Road", "from": a, "to": b} for name, phase, a, b in (
            ("A", 1, "P", "Q"), ("B", 1, "N1", "S"), ("C", 2, "P", "S"), ("D", 2, "U", "V"))]
        steps = [s for no in (1, 2) for s in city_plan.phase_steps(plan, no) if s["route"] == "/build/road/connect"]
        found = {s["op_id"]: s["joins_to"] for s in steps}
        self.assertEqual(found["L1#1"], [["existing"], ["existing"]])       # 接入点；另一端此时还没有别的路
        self.assertEqual(found["B#1"], [["existing", "L1#1"], ["existing"]])  # 同一个接入点上先修了 L1
        self.assertEqual(found["A#1"], [["L1#1"], ["existing"]])            # 落在 L1 中段；另一端是立交路端
        self.assertEqual(found["C#1"], [["L1#1", "A#1"], ["B#1"]])          # 前一期的路
        self.assertEqual(found["D#1"][0], ["existing"])                      # 下面的 L1 不同层，不是应接的对象
        self.assertFalse([s["op_id"] for s in city_plan.phase_steps(plan, 1) if s["route"] != "/build/road/connect" and "joins_to" in s])

    def test_short_segment_lowers_snap(self):
        plan = sample()
        plan["nodes"].append({"id": "S1", "x": 2006, "z": 300})
        plan["links"].append({"id": "S", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N4", "to": "S1"})
        step = next(s for s in city_plan.phase_steps(plan, 1) if s["source"] == "S")
        self.assertLess(step["params"]["snap"], 6)  # 默认 8 m 会把两端吸到同一路口
        plan["nodes"][-1]["x"] = 2003
        self.assertIn("SEGMENT_TOO_SHORT", codes(city_plan.validate(plan, snapshot())))


class SiteCheckTests(unittest.TestCase):
    """设施占地、地下水、现有建筑、地图遗迹、污染退界和职住估算。每项都有放行和拦截两边。"""

    @staticmethod
    def plan(*facilities: dict, zones: tuple = (), links: tuple = (), nodes: dict | None = None) -> dict:
        """一条东西向主干从接入点通出去，其余只放本条要查的东西。"""
        plan = ValidateTests.roads(nodes or {"N": (-600, 0), "E": (600, 0)}, *(links or (("L", "Large Road", "N", "E"),)))
        plan["prefabs"] |= {
            "Park": {"building": {"lotMeters": {"width": 32, "depth": 32}}, "service": {"maxWorkers": 2}},
            "Pump": {"building": {"lotMeters": {"width": 48, "depth": 48}}, "placement": {"flags": "OnGround"},
                     "service": {"waterCapacity": 75000, "maxWorkers": 16}},
            "CoalPowerPlant01": {"building": {"lotMeters": {"width": 40, "depth": 40}},
                                 "service": {"electricityMw": 40, "groundPollutionRaw": 3000, "airPollutionRaw": 3000}}}
        plan.update(facilities=[{"phase": 1, "service": "park", "place": "free", "prefab": "Park", "rotation": 0, **f} for f in facilities],
                    zones=[{"phase": 1, "zone": "Residential Medium", "density": "medium", **z} for z in zones])
        return plan

    @staticmethod
    def built(*buildings: tuple, **blocks: object) -> dict:
        """快照加建筑清单：(预制件, kind, x, z, 宽, 深[, 朝向])。"""
        data = copy.deepcopy(FLAT)
        items = [{"entity": {"index": 500 + i, "version": 1}, "prefab": prefab, "kind": kind, "position": {"x": x, "z": z},
                  "facingDegrees": face[0] if face else 0.0, "lotMeters": {"width": wide, "depth": deep}}
                 for i, (prefab, kind, x, z, wide, deep, *face) in enumerate(buildings)]
        data["buildings"] = {"totalMatches": len(items), "returned": len(items), "buildings": items}
        data.update(blocks)
        return data

    @staticmethod
    def found(result: dict, *wanted: str) -> dict[str, str]:
        return {entry["code"]: level for level in ("errors", "warnings") for entry in result[level] if entry["code"] in wanted}

    def test_zone_keeps_one_cell_clear_of_facilities(self):
        park = {"id": "P", "x": 100, "z": 100}  # 占地 x、z 都是 84..116
        for name, rect, level in (("隔一格", [124, 84, 204, 164], None), ("贴着占地", [116, 84, 196, 164], "warnings"),
                                  ("隔 4 m", [120, 84, 200, 164], "warnings"), ("压住占地", [60, 60, 180, 180], "errors"),
                                  ("整块在占地里", [88, 88, 112, 112], "errors")):
            with self.subTest(name):
                result = city_plan.validate(self.plan(park, zones=({"id": "Z", "rect": rect},)), self.built())
                self.assertEqual(self.found(result, "ZONE_ON_FACILITY"), {"ZONE_ON_FACILITY": level} if level else {})
                for entry in (e for e in result[level or "errors"] if e["code"] == "ZONE_ON_FACILITY"):
                    for x0, z0, x1, z1 in entry["rects"]:
                        self.assertTrue(x1 <= 76 or x0 >= 124 or z1 <= 76 or z0 >= 124, (x0, z0, x1, z1))
                    if not entry["rects"]:
                        self.assertIn("移走或删掉该分区", entry["message"])
        # 公园以外的设施实测有照常放行的，只提醒。
        school = self.plan({**park, "service": "education"}, zones=({"id": "Z", "rect": [60, 60, 180, 180]},))
        self.assertEqual(self.found(city_plan.validate(school, self.built()), "ZONE_ON_FACILITY"), {"ZONE_ON_FACILITY": "warnings"})
        # 后期才建的设施另有 FACILITY_ON_ZONED_LAND；已经划过的更早分期只提醒。
        later = self.plan({**park, "phase": 2}, zones=({"id": "Z", "rect": [60, 60, 180, 180]},))
        self.assertEqual(self.found(city_plan.validate(later, self.built()), "ZONE_ON_FACILITY"), {})
        done = self.plan(park, zones=({"id": "Z", "rect": [60, 60, 180, 180]},))
        self.assertEqual(self.found(city_plan.validate(done, self.built(), 2), "ZONE_ON_FACILITY"), {"ZONE_ON_FACILITY": "warnings"})

    def test_shoreline_front_far_from_road_is_warned(self):
        # 水站深 40、路半宽 8；(160, -470) 是支路末端。已建成的按快照里的实际落点和朝向量。
        for name, z, own, warned in (("请求点贴路", -494, None, False), ("请求点离路远", -512, None, True),
                                     ("实际落点贴路", -512, (168, -490), False), ("实际落点离路远", -494, (176, -520), True)):
            with self.subTest(name):
                plan = sample()
                by_id(plan["facilities"], "F2")["z"] = z
                data = self.built(*([("WaterPumpingStation01", "service/other", *own, 32, 40)] if own else []))
                flagged = [w["ids"] for w in city_plan.validate(plan, data)["warnings"] if w["code"] == "SHORELINE_ROAD_GAP"]
                self.assertEqual(["F2"] in flagged, warned)  # 样例的排污口本来就离路远

    def test_groundwater_under_an_unbuilt_pump(self):
        pump = {"id": "G", "service": "water", "prefab": "Pump", "x": 100, "z": 100}

        def layer(value) -> dict:
            return {"textureSize": 64, "worldMin": -3584.0, "cellSize": 112.0,
                    "values": [value(-3528.0 + 112 * col, -3528.0 + 112 * row) for row in range(64) for col in range(64)]}

        def data(water, dirty=lambda x, z: 0, *buildings) -> dict:
            return self.built(*buildings, gridmaps={"groundWater": layer(water), "groundWaterPollution": layer(dirty)})

        pool = lambda amount: lambda x, z: amount if -200 < x < 700 and -200 < z < 400 else 0
        codes_here = ("NO_GROUNDWATER", "GROUNDWATER_LOW", "GROUNDWATER_POLLUTED", "DATA_MISSING")
        for name, snap, expected in (
                ("脚下没水", data(pool(0)), {"NO_GROUNDWATER": "errors"}),
                ("水少", data(pool(600)), {"GROUNDWATER_LOW": "warnings"}),
                ("水足", data(pool(8000)), {}),
                ("连通水体别处已污染", data(pool(8000), lambda x, z: 5 if 500 < x < 700 and 0 < z < 200 else 0),
                 {"GROUNDWATER_POLLUTED": "warnings"}),
                ("污染在另一处水体", data(lambda x, z: 8000 if pool(1)(x, z) or x > 1200 else 0, lambda x, z: 5 if x > 1200 else 0), {}),
                ("已经建成的不再查", data(pool(0), lambda x, z: 0, ("Pump", "service/other", 100, 100, 48, 48)), {}),
                ("缺污染层照查干地", self.built(gridmaps={"groundWater": layer(pool(0))}),
                 {"NO_GROUNDWATER": "errors", "DATA_MISSING": "warnings"}),
                ("缺图层", self.built(), {"DATA_MISSING": "warnings"})):
            with self.subTest(name):
                self.assertEqual(self.found(city_plan.validate(self.plan(pump), snap), *codes_here), expected)
        tower = self.plan({**pump, "prefab": "WaterTower01"})
        tower["prefabs"]["WaterTower01"] = {"building": {"lotMeters": {"width": 16, "depth": 16}},
                                            "placement": {"flags": "RoadSide, OnGround"}, "service": {"waterCapacity": 30000}}
        self.assertEqual(self.found(city_plan.validate(tower, data(pool(0))), *codes_here), {})

    def test_facility_on_an_existing_building(self):
        codes_here = ("FACILITY_ON_BUILDING", "FACILITY_REPLACES_BUILDING")
        for name, building, expected in (
                ("市政设施", ("School", "service/other", 120, 100, 48, 48), {"FACILITY_ON_BUILDING": "errors"}),
                ("长出的房屋", ("House", "residential", 120, 100, 16, 16), {"FACILITY_REPLACES_BUILDING": "warnings"}),
                ("旁边", ("School", "service/other", 200, 100, 48, 48), {}),
                ("就是它自己", ("Park", "park", 100, 100, 32, 32), {})):
            with self.subTest(name):
                result = city_plan.validate(self.plan({"id": "P", "x": 100, "z": 100}), self.built(building))
                self.assertEqual(self.found(result, *codes_here), expected)

    def test_scenery_is_left_alone(self):
        ruin = lambda x, z: self.built(("RuinsOldMill01", "service/other", x, z, 24, 24))
        codes_here = ("RUINS_OVERLAP", "RUINS_TOO_CLOSE", "FACILITY_ON_BUILDING")
        # 主干半宽 16，遗迹半宽 12：中心距 28 时贴边，再远 24 m 以上放行。
        for name, plan, data, expected in (
                ("路压上", self.plan(), ruin(100, 10), {"RUINS_OVERLAP": "errors"}),
                ("路离 12 m", self.plan(), ruin(100, 40), {"RUINS_TOO_CLOSE": "warnings"}),
                ("路离 30 m", self.plan(), ruin(100, 58), {}),
                ("隧道从下面过", self.plan(nodes={"N": (-600, 0), "A": (-300, 0), "B": (-100, 0, -15), "C": (300, 0, -15)},
                                     links=(("L", "Large Road", "N", "A"), ("D", "Large Road", "A", "B"), ("T", "Large Road", "B", "C"))),
                 ruin(100, 10), {}),
                ("分区压上", self.plan(zones=({"id": "Z", "rect": [0, 200, 160, 280]},)), ruin(80, 240), {"RUINS_OVERLAP": "errors"}),
                ("分区离 8 m", self.plan(zones=({"id": "Z", "rect": [0, 200, 160, 280]},)), ruin(180, 240), {"RUINS_TOO_CLOSE": "warnings"}),
                ("设施压上只报一次", self.plan({"id": "P", "x": 100, "z": 200}), ruin(110, 200), {"RUINS_OVERLAP": "errors"}),
                ("设施离远", self.plan({"id": "P", "x": 100, "z": 200}), ruin(180, 200), {}),
                ("别的预制件不算", self.plan(), self.built(("School", "service/other", 100, 40, 24, 24)), {})):
            with self.subTest(name):
                self.assertEqual(self.found(city_plan.validate(plan, data), *codes_here), expected)
        # 缺占地尺寸的遗迹按中心点量，压在路中线上也只提示。
        unsized = ruin(100, 0)
        del unsized["buildings"]["buildings"][0]["lotMeters"]
        self.assertEqual(self.found(city_plan.validate(self.plan(), unsized), *codes_here), {"RUINS_TOO_CLOSE": "warnings"})

    def test_pollution_setbacks_follow_the_city_audit(self):
        plant = {"id": "C", "service": "electricity", "prefab": "CoalPowerPlant01", "x": 0, "z": 300}
        pump = {"id": "W", "service": "water", "prefab": "Pump"}
        codes_here = ("POLLUTION_BUFFER_VIOLATION", "WATER_INTAKE_CONTAMINATION_RISK")
        for name, plan, expected in (
                # 风向没对过表：空气污染源按 1000 m 退界
                ("住宅 600 m", self.plan(plant, zones=({"id": "Z", "rect": [600, 260, 680, 340]},)),
                 {"POLLUTION_BUFFER_VIOLATION": "warnings"}),
                ("住宅 1100 m", self.plan(plant, zones=({"id": "Z", "rect": [1100, 260, 1180, 340]},)), {}),
                ("取水口 300 m", self.plan(plant, {**pump, "x": 300, "z": 300}), {"WATER_INTAKE_CONTAMINATION_RISK": "errors"}),
                ("取水口 600 m", self.plan(plant, {**pump, "x": 600, "z": 300}), {}),
                ("公园不算污染源", self.plan({"id": "P", "x": 0, "z": 300}, zones=({"id": "Z", "rect": [100, 260, 180, 340]},)), {})):
            with self.subTest(name):
                self.assertEqual(self.found(city_plan.validate(plan, self.built()), *codes_here), expected)

    def test_signal_spacing_on_collectors_and_arterials(self):
        def crossed(spine: str, gap: int) -> dict:
            nodes = {"N": (-600, 0), "A": (0, 0), "B": (gap, 0), "E": (900, 0),
                     "A1": (0, 200), "A2": (0, -200), "B1": (gap, 200), "B2": (gap, -200)}
            links = [("W", spine, "N", "A"), ("M", spine, "A", "B"), ("X", spine, "B", "E")]
            links += [(f"S{end}{n}", "Small Road", end, f"{end}{n}") for end in "AB" for n in (1, 2)]
            return self.plan(nodes=nodes, links=tuple(links))

        codes_here = ("SIGNAL_SPACING_LOW", "ARTERIAL_INTERSECTION_SPACING_LOW")
        for name, spine, gap, expected in (
                ("次干路 100 m", "Medium Road", 100, {"SIGNAL_SPACING_LOW": "warnings"}),
                ("次干路 200 m", "Medium Road", 200, {}),
                ("支路不装灯", "Small Road", 100, {}),
                ("主干路由体检查", "Large Road", 200, {"ARTERIAL_INTERSECTION_SPACING_LOW": "warnings"})):
            with self.subTest(name):
                self.assertEqual(self.found(city_plan.validate(crossed(spine, gap), self.built()), *codes_here), expected)

    def test_labor_shortage_and_estimate(self):
        industry = {"id": "I", "zone": "Industrial Manufacturing", "density": "low", "rect": [0, 100, 250, 300]}   # 5 ha
        for name, hectares, short in (("住宅不够", 1, True), ("住宅先行", 6, False)):
            home = {"id": "R", "rect": [-500, 100, -300, 100 + hectares * 50]}  # 200 m 宽
            with self.subTest(name):
                result = city_plan.validate(self.plan(zones=(industry, home)), self.built())
                self.assertEqual("LABOR_SHORT" in codes(result, "warnings"), short)
                estimate = result["stats"]["phases"][0]["estimate"]
                self.assertEqual(estimate["households"], [181 * hectares, 293 * hectares])
                self.assertEqual(estimate["jobs"], [550, 630])
        home = {"id": "R", "rect": [-500, 100, -300, 400]}
        for name, zones, free, employed, rate, short in (("现状空缺多", (industry, home), 3000, 1000, 0.0, True),
                                                         ("现状失业多", (industry,), 0, 4000, 50.0, False),
                                                         ("方案不加岗位", (home,), 3000, 1000, 0.0, False)):
            labor = {"employed": employed, "unemploymentRate": rate, "jobs": {"total": employed + free, "free": free}}
            with self.subTest(name):
                result = city_plan.validate(self.plan(zones=zones), self.built(labor=labor))
                self.assertEqual("LABOR_SHORT" in codes(result, "warnings"), short)
        bare = city_plan.validate(self.plan(zones=(industry,)), self.built())
        self.assertIn("没计现状城市", next(w["message"] for w in bare["warnings"] if w["code"] == "LABOR_SHORT"))
        other = self.plan(zones=({"id": "H", "zone": "Residential High", "density": "high", "rect": [0, 100, 100, 200]},))
        self.assertEqual(city_plan.validate(other, self.built())["stats"]["phases"][0]["estimate"]["unestimated_zone_ha"],
                         {"Residential High": 1.0})


class FrozenPhaseTests(unittest.TestCase):
    def test_built_phases_must_stay_word_for_word(self):
        base = sample()
        self.assertEqual(city_plan.frozen_differences(base, copy.deepcopy(base), [1]), [])
        later = copy.deepcopy(base)
        by_id(later["zones"], "Z2")["rect"][2] += 8  # 只改未开工的 2 期
        self.assertEqual(city_plan.frozen_differences(base, later, [1]), [])
        moved = copy.deepcopy(later)
        by_id(moved["nodes"], "N2")["x"] += 8  # L1 的端点
        by_id(moved["facilities"], "F4")["phase"] = 2
        moved["zones"] = [z for z in moved["zones"] if z["id"] != "Z1"]
        self.assertEqual([(d["kind"], d["id"], d["change"]) for d in city_plan.frozen_differences(base, moved, [1])],
                         [("facilities", "F4", "changed"), ("zones", "Z1", "removed"), ("nodes", "N2", "changed")])
        with self.assertRaisesRegex(ValueError, "UNKNOWN_PHASE"):
            city_plan.frozen_differences(base, base, [3])

    def test_command_needs_an_approved_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            base, new = folder / "base.json", folder / "new.json"
            plan = sample()
            base.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            by_id(plan["nodes"], "N2")["x"] += 8
            new.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            run = EndToEndTests.run_cli
            refused = run(self, "city_plan.py", "check-built", "--plan", str(new), "--base", str(base), "--phases", "1", code=2)
            self.assertIn("BASE_NOT_APPROVED", refused["error"])
            run(self, "city_plan.py", "approve", "--plan", str(base), "--phases", "1", "--approved-by", "市长", "--evidence", "演练")
            same = run(self, "city_plan.py", "check-built", "--plan", str(base), "--base", str(base), "--phases", "1")
            self.assertTrue(same["ok"])
            changed = run(self, "city_plan.py", "check-built", "--plan", str(new), "--base", str(base), "--phases", "1", code=2)
            self.assertEqual([d["id"] for d in changed["differences"]], ["N2"])
            unapproved = run(self, "city_plan.py", "check-built", "--plan", str(base), "--base", str(base), "--phases",
                             "1", "2", code=2)
            self.assertIn("PHASE_NOT_APPROVED", unapproved["error"])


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
