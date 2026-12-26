"""新旧对比图：现状以快照为准，对不上的全部列出、不出图；建好的不当拟建，加宽、新建会压到的设施要说出来。"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_map  # noqa: E402


def road(no, prefab, a, b):
    return {"road": {"index": no, "version": 1}, "prefab": prefab, "startNode": no * 10, "endNode": no * 10 + 1,
            "start": {"x": a[0], "z": a[1]}, "end": {"x": b[0], "z": b[1]}}


def building(prefab, kind, x, z, width, depth):
    return {"prefab": prefab, "kind": kind, "position": {"x": x, "z": z}, "facingDegrees": 0, "lotMeters": {"width": width, "depth": depth}}


def flat(prefab, x, z, size=16):
    return building(prefab, "service/other", x, z, size, size)


SNAPSHOT = {"revision": 7, "road_graph": {"roads": [road(1, "Medium Road", (0, 0), (0, 200)), road(2, "Medium Road", (0, 200), (0, 400))]},
            "buildings": {"buildings": [building("BusDepot01", "service/other", -32, 100, 40, 80),   # 离中线 12 米：4 车道贴着，6 车道压到
                                        building("EU_ResidentialLow01_L1_2x2", "residential", 28, 100, 32, 40),  # 同样压到，但是自长楼
                                        building("Clinic", "service/health", 60, 100, 40, 40)]},     # 离中线 40 米
            "vehicles": {"queueHeads": [{"vehiclesQueued": 30, "location": {"position": {"x": 0, "z": 50}}}]}}
CHANGE = {"title": "加宽", "bbox": [-150, -20, 150, 420], "roadworks": [{"id": "R", "action": "replace", "prefab": "Large Road", "segments": [
    {"prefab": "Medium Road", "from": [0, 0], "to": [0, 200]}, {"prefab": "Medium Road", "from": [0, 400], "to": [0, 200]}]}]}

TOWN = {"revision": 8,
        "road_graph": {"roads": [road(1, "Highway Oneway - 1 lane", (0, 0), (0, 200)), road(2, "Small Road", (100, 0), (100, 120))]},
        "rail_graph": {"roads": [road(9, "Twoway Subway Track", (-200, 0), (-200, 200))]},
        "buildings": {"buildings": [flat("WaterTower01", 200, 50), flat("TelecomTower01", 200, 150), flat("CityPark01", 300, 50),
                                    building("EU_CommercialLow01_L1_2x2", "commercial", 420, 40, 16, 16)]},
        "zone_types": {"zones": [{"name": n} for n in ("EU Commercial Low", "Office Low", "EU Residential Low")]}}


def cells(zone, x0, x1):
    return [[x, z, zone, False] for x in range(x0 + 4, x1, 8) for z in range(4, 80, 8)]


ZONED = {**TOWN, "zoning_cells": {"zones": ["EU Commercial Low", "Office Low"],
                                  "cells": cells(0, 400, 440) + cells(-1, 500, 540) + cells(1, 600, 640)}}


class CompareMapTests(unittest.TestCase):
    def draw(self, given, *extra, snapshot=SNAPSHOT, plan=False):
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp) / name for name in ("s.json", "c.json", "x.jpg")]
            files[0].write_text(json.dumps(snapshot), encoding="utf-8")
            files[1].write_text(json.dumps(given), encoding="utf-8")
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                code = compare_map.main(["--snapshot", str(files[0]), "--plan" if plan else "--changes", str(files[1]), *extra,
                                         "--out", str(files[2])])
            report = json.loads(said.getvalue())
            if "pair" in report:
                report["pair_bytes"] = [Path(report["pair"][side]).read_bytes() for side in ("old", "new")]
            return code, report, files[2].is_file()

    def town(self, snapshot=TOWN, **changes):
        code, said, drawn = self.draw({"title": "改", **changes}, snapshot=snapshot)
        self.assertEqual((code, drawn, said.get("text_off_frame")), (0, True, 0), said)
        return said

    def test_widening_names_the_facilities_it_touches(self):
        code, said, drawn = self.draw(CHANGE)
        self.assertEqual((code, drawn, said["works"]), (0, True, [{"id": "R", "old": "Medium Road", "new": "Large Road", "length_m": 400}]))
        self.assertEqual(([b["prefab"] for b in said["touches_facilities"]], said["touches_grown"]), (["BusDepot01"], 1))
        self.assertEqual(said["jams"], [{"at": [0, 50], "vehicles": 30}])
        self.assertLessEqual(said["bytes"], compare_map.MAX_BYTES)

    def test_lots_at_the_junction_corner_and_skewed_lots_are_measured_by_their_outline(self):
        lots = [flat("Corner", -18, 4, 8),  # 贴着路段端头
                {**flat("Skewed", -28, 300, 20), "facingDegrees": 45},  # 斜放后角伸进路面，正放则够不着
                {**flat("Clear", -31, 100, 20), "facingDegrees": 45}]
        said = self.draw(CHANGE, snapshot={**SNAPSHOT, "buildings": {"buildings": lots}})[1]
        self.assertEqual([b["prefab"] for b in said["touches_facilities"]], ["Corner", "Skewed"])

    def test_everything_that_does_not_match_is_listed_at_once(self):
        bad = {"title": "错", "roadworks": [{**CHANGE["roadworks"][0], "segments": [
            {"prefab": "Medium Road", "from": [0, 0], "to": [0, 300]}, {"prefab": "Small Road", "from": [0, 0], "to": [0, 200]}]}],
            "demolish": [{"id": "D", "prefab": "Clinic", "at": [500, 500]}]}
        code, said, drawn = self.draw(bad)
        self.assertEqual((code, drawn, len(said["mismatches"])), (2, False, 3))
        for why in ("快照里没有", "现场是 Medium Road", "最近的同款在 (60, 100)"):
            self.assertIn(why, said["error"])

    def test_entries_can_come_straight_from_a_plan_part(self):
        part = {"set": {"widens": [{"id": "W", "at": [0, 200], "bearing": 180, "prefab": "Medium Road Asymmetric", "length": 120}]}}
        extra = ("--ids", "W", "--title", "进口加宽")
        code, said, _ = self.draw(part, *extra, plan=True)
        self.assertEqual((code, said["works"][0]["length_m"], said["touches_facilities"]), (0, 120, []))
        self.assertEqual(self.draw(part, "--ids", "X", *extra[2:], plan=True)[0], 2)

    def test_new_flipped_and_demolished_roads_and_tracks(self):
        said = self.town(
            roadworks=[{"id": "F", "action": "replace", "prefab": "Highway Oneway - 1 lane",
                        "segments": [{"prefab": "Highway Oneway - 1 lane", "from": [0, 200], "to": [0, 0]}]},
                       {"id": "D", "action": "demolish", "segments": [{"prefab": "Small Road", "from": [100, 0], "to": [100, 120]}]}],
            nodes=[{"id": "a", "x": -100, "z": 0}, {"id": "b", "x": -100, "z": 160}, {"id": "c", "x": -200, "z": 0},
                   {"id": "d", "x": -200, "z": 200}],
            links=[{"id": "N", "net": "road", "prefab": "Medium Road", "from": "a", "to": "b"},
                   {"id": "T", "net": "track", "prefab": "Twoway Subway Track", "from": "c", "to": "d"}])
        self.assertEqual({w["id"]: (w["old"], w["new"]) for w in said["works"]},
                         {"F": ("Highway Oneway - 1 lane", "Highway Oneway - 1 lane"), "D": ("Small Road", None),
                          "N": (None, "Medium Road")})
        self.assertEqual(said["built"], ["T"])  # 轨道现场已经有了
        flipped = self.draw({"title": "改", "roadworks": [{"id": "F", "action": "replace", "prefab": "Highway Oneway - 1 lane", "segments": [
            {"prefab": "Highway Oneway - 1 lane", "from": [0, 0], "to": [0, 200]}]}]}, snapshot=TOWN)[1]
        self.assertEqual((flipped["works"], flipped["built"]), ([], ["F"]))  # 现在就是这个方向

    def test_facilities_added_removed_and_moved_with_built_ones_marked(self):
        said = self.town(facilities=[{"id": "A", "prefab": "CityPark01", "place": "free", "x": 200, "z": 150},
                                     {"id": "B", "prefab": "CityPark01", "place": "free", "x": 300, "z": 50}],
                         demolish=[{"id": "D", "prefab": "WaterTower01", "at": [200, 50]}],
                         moves=[{"id": "M", "prefab": "TelecomTower01", "from": [200, 150], "to": [260, 150]}])
        self.assertEqual({f["id"]: f["op"] for f in said["facilities"]}, {"A": "add", "D": "remove", "M": "move"})
        self.assertEqual(said["built"], ["B"])
        self.assertEqual(said["touches_facilities"], [])  # 搬走、拆掉的不算压到
        x0, z0, x1, z1 = said["bbox"]  # 没给 bbox：框住全部改动并留出周边
        self.assertTrue(x0 < 192 and x1 > 308 and z0 < 42 and z1 > 158)
        pressed = self.town(facilities=[{"id": "A", "prefab": "CityPark01", "place": "free", "x": 205, "z": 150}])
        self.assertEqual(([b["prefab"] for b in pressed["touches_facilities"]], pressed["facilities"][0]["name"]),
                         (["TelecomTower01"], "公园（CityPark01）"))

    def test_zoning_is_checked_cell_by_cell(self):
        said = self.town(ZONED, zones=[{"id": "new", "zone": "eu residential low", "rect": [500, 0, 540, 80]},
                                       {"id": "change", "zone": "Office Low", "from": ["EU Commercial Low"], "rect": [400, 0, 440, 80]},
                                       {"id": "done", "zone": "Office Low", "rect": [600, 0, 640, 80]}],
                         dezones=[{"id": "off", "rect": [400, 0, 440, 80], "from": ["EU Commercial Low"]}])
        self.assertEqual({z["id"]: (z["op"], z["zone"], z["area_ha"]) for z in said["zones"]},
                         {"new": ("new", "EU Residential Low", 0.32), "change": ("change", "Office Low", 0.32), "off": ("off", None, 0.32)})
        self.assertEqual(said["built"], ["done"])
        code, said, drawn = self.draw({"title": "改", "zones": [{"id": "z", "zone": "Office Low", "rect": [400, 0, 440, 80]}]}, snapshot=ZONED)
        self.assertEqual((code, drawn), (2, False))
        self.assertIn("改区要写 from", said["error"])

    def test_without_cells_rezoning_needs_buildings_to_prove_what_is_there(self):
        said = self.town(zones=[{"id": "z", "zone": "Office Low", "from": ["EU Commercial Low"], "rect": [400, 0, 440, 80]}])
        self.assertEqual(said["zones"][0]["was"], ["EU Commercial Low"])
        code, said, _ = self.draw({"title": "改", "dezones": [{"id": "d", "rect": [500, 0, 540, 80], "from": ["Office Low"]}]}, snapshot=TOWN)
        self.assertEqual(code, 2)
        self.assertIn("--zoning-cells", said["error"])

    def test_a_long_road_on_a_slope_cut_into_pieces_is_built_but_a_deck_above_it_is_not(self):
        def at(z):
            return 100 + z / 25  # 坡：600 米升 24 米

        roads = [road(i + 1, "Large Road", (0, z), (0, z + 100)) for i, z in enumerate(range(0, 600, 100))]
        for r in roads:
            r["start"]["y"], r["end"]["y"] = at(r["start"]["z"]), at(r["end"]["z"])
        side = 8
        hill = {"resolution": side, "worldMin": -400, "cellSize": 200, "waterDepths": [0] * side * side,
                "heights": [at(-400 + (row + .5) * 200) for row in range(side) for _ in range(side)]}
        snapshot = {"revision": 9, "road_graph": {"roads": roads}, "buildings": {"buildings": []}, "terrain": hill}
        links = [{"id": "L", "net": "road", "prefab": "Large Road", "from": "a", "to": "b"}]
        nodes = [{"id": "a", "x": 0, "z": 0}, {"id": "b", "x": 0, "z": 600}]
        self.assertEqual(self.town(snapshot, links=links, nodes=nodes)["built"], ["L"])
        deck = self.town(snapshot, links=links, nodes=[{**node, "elev": 12} for node in nodes])
        self.assertEqual((deck["built"], [work["id"] for work in deck["works"]]), ([], ["L"]))

    def test_fill_on_a_ground_road_does_not_count_as_part_of_an_elevated_road(self):
        roads = [road(i, "Large Road", (0, a), (0, b)) for i, (a, b) in enumerate(((0, 80), (80, 120), (120, 320)), 1)]
        terrain = {"resolution": 4, "worldMin": -400, "cellSize": 200, "waterDepths": [0] * 16, "heights": [100] * 16}
        snapshot = {**TOWN, "road_graph": {"roads": roads}, "terrain": terrain}
        links = [{"id": "L", "net": "road", "prefab": "Large Road", "from": "a", "to": "b"}]
        nodes = [{"id": "a", "x": 0, "z": 0}, {"id": "b", "x": 0, "z": 320}]
        elevated = [{**node, "elev": 10} for node in nodes]
        for top in (102.5, 104.5):
            with self.subTest(fill_m=top - 100):
                for segment, y in zip(roads, ((100, top), (top, top), (top, 100))):
                    segment["start"]["y"], segment["end"]["y"] = y
                self.assertEqual(self.town(snapshot, links=links, nodes=nodes)["built"], ["L"])
                said = self.town(snapshot, links=links, nodes=elevated)
                self.assertEqual((said["built"], [w["length_m"] for w in said["works"]]), ([], [320]))

        # 单条填方纵坡的一端比地面更接近高架，整条却沿着地面起坡。
        embankment = road(4, "Large Road", (0, 0), (0, 320))
        embankment["start"]["y"], embankment["end"]["y"] = 100, 106.5
        with_slope = {**snapshot, "road_graph": {"roads": [embankment]}}
        said = self.town(with_slope, links=links, nodes=elevated)
        self.assertEqual((said["built"], [w["length_m"] for w in said["works"]]), ([], [320]))

        real_deck = road(4, "Large Road", (0, 80), (0, 120))
        real_deck["start"]["y"] = real_deck["end"]["y"] = 110
        with_deck = {**snapshot, "road_graph": {"roads": [*roads, real_deck]}}
        said = self.town(with_deck, links=links, nodes=elevated)
        self.assertEqual(said["built"], ["L"])
        self.assertAlmostEqual(said["works"][0]["length_m"], 280, delta=8)

    def test_new_road_that_mostly_stands_is_not_drawn_as_new(self):
        def link(name, x, a, b):
            return {"id": name, "net": "road", "prefab": "Large Road", "from": f"{name}a", "to": f"{name}b"}, [
                {"id": f"{name}a", "x": x, "z": a}, {"id": f"{name}b", "x": x, "z": b}]

        def lay(roads, *links, **more):
            links, nodes = zip(*links)
            return self.town({"revision": 9, "road_graph": {"roads": roads}, "buildings": {"buildings": []}}, links=list(links),
                             nodes=sum(nodes, []), **more)

        big, wide = "Large Road", "Large Road Asymmetric"
        mixed = [road(1, big, (0, 0), (0, 400)), road(2, wide, (0, 400), (0, 500)), road(3, "Small Road", (-90, 200), (90, 200))]
        said = lay(mixed, link("L", 0, 0, 500))  # 中间换过一截路型
        self.assertEqual((said["built"], said["works"]), (["L"], []))
        self.assertEqual([i["now"] for i in said["built_as_other"]], [wide])
        self.assertAlmostEqual(said["built_as_other"][0]["length_m"], 100, delta=8)  # 沿线每 8 米量一处
        said = lay([road(1, big, (0, 0), (4, 400))], link("L", 0, 0, 400))  # 现场画偏 4 米的同一条路
        self.assertEqual((said["built"], said["works"], said["off_plan"][0]["id"]), (["L"], [], "L"))
        said = lay([road(1, big, (0, 0), (0, 300))], link("L", 0, 0, 500))  # 只缺后一截
        self.assertEqual((said["built"], len(said["works"])), (["L"], 1))
        self.assertAlmostEqual(said["works"][0]["length_m"], 200, delta=8)
        # 旁边并排的、横着穿过的都是别的路
        said = lay([road(1, big, (32, 0), (32, 400)), road(2, big, (-90, 200), (90, 200))], link("L", 0, 0, 400))
        self.assertEqual((said["built"], [w["length_m"] for w in said["works"]]), ([], [400]))
        # 旧路这次要拆，同一条线上铺新路，不算现场已有
        old = {"id": "D", "action": "demolish", "segments": [{"prefab": "Small Road", "from": [0, 0], "to": [0, 400]}]}
        said = lay([road(1, "Small Road", (0, 0), (0, 400))], link("L", 0, 0, 400), roadworks=[old])
        self.assertEqual((said["built"], sorted(w["id"] for w in said["works"])), ([], ["D", "L"]))

    def test_new_road_partly_on_another_type_reports_the_occupied_span(self):
        nodes = [{"id": "a", "x": 0, "z": 0}, {"id": "b", "x": 0, "z": 400}]
        links = [{"id": "L", "net": "road", "prefab": "Medium Road", "from": "a", "to": "b"}]
        changes = {"title": "改", "links": links, "nodes": nodes}
        crossing = road(1, "Large Road", (-100, 300), (100, 300))
        overlap = road(2, "Large Road", (0, 0), (0, 200))
        snapshot = {**TOWN, "road_graph": {"roads": [overlap, crossing]}}
        code, said, drawn = self.draw(changes, snapshot=snapshot)
        self.assertEqual((code, drawn, len(said.get("mismatches", []))), (2, False, 1), said)
        self.assertRegex(said["mismatches"][0], r"L：.*\(0, 0\)–\(0, (19[2-9]|20[0-8])\)（Large Road）.*roadworks 的 replace")

        crossing_only = {**snapshot, "road_graph": {"roads": [crossing]}}
        said = self.town(crossing_only, links=links, nodes=nodes)
        self.assertEqual((said["built"], [w["length_m"] for w in said["works"]]), ([], [400]))

    def test_bridge_over_deep_water_is_built_but_a_second_deck_above_it_is_not(self):
        side = 8
        sea = {"resolution": side, "worldMin": -400, "cellSize": 200, "waterDepths": [20] * side * side, "heights": [100] * side * side}
        bridge = road(1, "Large Road", (0, 0), (0, 400))
        bridge["start"]["y"] = bridge["end"]["y"] = 133  # 水面 120，桥面比推算的高 10 米
        snapshot = {"revision": 9, "road_graph": {"roads": [bridge]}, "buildings": {"buildings": []}, "terrain": sea}
        links = [{"id": "L", "net": "road", "prefab": "Large Road", "from": "a", "to": "b"}]
        for elev, built in ((3, ["L"]), (25, [])):
            nodes = [{"id": "a", "x": 0, "z": 0, "elev": elev}, {"id": "b", "x": 0, "z": 400, "elev": elev}]
            self.assertEqual(self.town(snapshot, links=links, nodes=nodes)["built"], built, elev)

    def test_filling_stations_and_warehouses_count_as_their_own_kind_of_zone(self):
        def shop(prefab, kind="commercial"):
            return {**TOWN, "buildings": {"buildings": [building(prefab, kind, 420, 40, 16, 16)]}}

        station, rect = shop("EU_CommercialGasStation01_L1_3x3"), [380, 0, 480, 80]
        zone = {"id": "Z", "zone": "EU Commercial Low", "rect": rect}
        self.assertEqual(self.town(station, zones=[zone])["zones"][0]["now"], "partly")
        self.assertEqual(self.town(station, dezones=[{"id": "Z", "rect": rect, "from": ["EU Commercial Low"]}])["zones"][0]["op"], "off")
        self.assertEqual(self.town(station, zones=[{**zone, "zone": "Office Low", "from": ["EU Commercial Low"]}])["zones"][0]["op"], "change")
        self.assertIn("已经长出商业", self.refused({"zones": [{**zone, "zone": "Office Low"}]}, station)[0])
        self.assertIn("已经长出工业", self.refused({"zones": [zone]}, shop("IndustrialStorageOil01_L1_4x4", "industrial"))[0])
        for snapshot in (TOWN, ZONED):
            self.assertIn("不是改区", self.refused({"zones": [{**zone, "from": ["EU Commercial Low"]}]}, snapshot)[0])

    def test_facility_standing_on_a_road_is_said_and_one_beside_it_is_not(self):
        def put(**where):
            return self.town(facilities=[{"id": "F", "prefab": "CityPark01", "place": "free", "z": 60, **where}])["touches_roads"]

        self.assertEqual([(t["id"], t["road"], t["length_m"]) for t in put(x=100)], [("F", "Small Road", 16)])
        self.assertEqual(put(x=117), [])  # 路半宽 8、占地半宽 8：离边 1 米
        moved = self.town(moves=[{"id": "M", "prefab": "WaterTower01", "from": [200, 50], "to": [-200, 100]}])["touches_roads"]
        self.assertEqual([t["road"] for t in moved], ["Twoway Subway Track"])

    def test_roundabouts_relocations_and_removals_are_drawn_from_their_plan_ids(self):
        ends = {"east": (200, 0), "north": (0, 200), "west": (-200, 0)}
        cross = [road(k, "Small Road", (0, 0), end) for k, end in enumerate(ends.values(), 1)]
        town = {**TOWN, "road_graph": {"roads": cross}}
        legs = [{"prefab": "Small Road", "from": [0, 0], "to": [x / 4, z / 4]} for x, z in ends.values()]
        ring = {"id": "RB", "phase": 1, "at": [0, 0], "radius": 50, "prefab": "Small Road Oneway"}
        plan = {"roundabouts": [{**ring, "legs": legs}, {**ring, "id": "BARE"}],
                "relocations": [{"id": "RL", "phase": 1, "service": "water", "from": {"prefab": "WaterTower01", "at": [200, 50]},
                                 "to": {"place": "free", "prefab": "TelecomTower01", "x": 260, "z": 100, "rotation": 0}}],
                "removals": [{"id": "RM", "phase": 1, "kind": "building", "name": "CityPark01", "at": [300, 50]},
                             {"id": "RT", "phase": 1, "kind": "line", "type": "bus", "name": "1 路"}],
                "transit": [{"id": "T"}]}

        def by_id(*ids, snapshot=town):
            return self.draw(plan, "--title", "改", "--ids", *ids, snapshot=snapshot, plan=True)

        code, said, _ = by_id("RB", "RL", "RM")
        self.assertEqual(code, 0, said)
        self.assertEqual({(f["id"], f["op"]) for f in said["facilities"]}, {("RL", "move"), ("RM", "remove")})
        self.assertEqual({w["length_m"] for w in said["works"] if w["id"] == "RB/cut"}, {150})
        self.assertTrue(300 < sum(w["length_m"] for w in said["works"] if w["new"]) < 325)  # 一圈 314 米
        code, said, _ = by_id("BARE", "RT", "T", "NONE")
        self.assertEqual(code, 2)
        for name, why in (("BARE", "legs"), ("RT", "removals"), ("T", "transit"), ("NONE", "里没有")):
            self.assertTrue(any(name in row and why in row for row in said["mismatches"]), said)
        # 环铺好、环内短段拆完以后，都是已建成
        made = compare_map.plan_rework.expanded({"roundabouts": plan["roundabouts"][:1]})
        spots = {n["id"]: (n["x"], n["z"]) for n in made["nodes"]}
        arcs = []
        for k, link in enumerate(made["links"], 11):
            a, b, (x, z) = spots[link["from"]], spots[link["to"]], link["control"]
            inner = [v for p in (a, b) for v in (p[0] + (x - p[0]) * 2 / 3, 0, p[1] + (z - p[1]) * 2 / 3)]
            arcs.append({**road(k, link["prefab"], a, b), "controls": inner})
        done = {**town, "road_graph": {"roads": arcs + [road(k, "Small Road", (x / 4, z / 4), (x, z)) for k, (x, z) in enumerate(ends.values(), 1)]}}
        code, said, _ = by_id("RB", snapshot=done)
        self.assertEqual((code, said.get("works")), (0, []), said)

    def refused(self, given, snapshot=TOWN):
        code, said, drawn = self.draw({"title": "改", **given}, snapshot=snapshot)
        self.assertEqual((code, drawn), (2, False), said)
        return said["mismatches"]

    def test_unknown_or_wrong_kind_of_road_type_is_refused(self):
        def replace(prefab):
            return [{"id": "R", "action": "replace", "prefab": prefab,
                     "segments": [{"prefab": "Small Road", "from": [100, 0], "to": [100, 120]}]}]

        nodes = [{"id": "a", "x": 600, "z": 0}, {"id": "b", "x": 600, "z": 200}]
        for given, words in (({"roadworks": replace("Larg Road")}, "不认识路型"),
                             ({"roadworks": replace("Twoway Subway Track")}, "是轨道"),
                             ({"links": [{"id": "N", "net": "track", "prefab": "Medium Road", "from": "a", "to": "b"}], "nodes": nodes},
                              "是道路"),
                             ({"widens": [{"id": "W", "at": [100, 0], "bearing": 0, "prefab": "Larg Road", "length": 60}]}, "不认识路型")):
            rows = self.refused(given)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn(words, rows[0])

    def test_unmeasured_road_width_is_said_instead_of_nothing_touched(self):
        snapshot = {**TOWN, "road_graph": {"roads": [*TOWN["road_graph"]["roads"], road(3, "Alley", (700, 0), (700, 100))]}}
        said = self.town(snapshot, links=[{"id": "N", "net": "road", "prefab": "Alley", "from": "a", "to": "b"}],
                         nodes=[{"id": "a", "x": 600, "z": 0}, {"id": "b", "x": 600, "z": 200}])
        self.assertEqual(said["width_unknown"], ["Alley"])

    def test_coordinates_off_the_map_are_refused(self):
        snapshot = {**TOWN, "terrain": {"worldMin": -7168, "worldMax": 7168}}
        rows = self.refused({"facilities": [{"id": "F", "prefab": "CityPark01", "x": 43000, "z": 0}]}, snapshot)
        self.assertIn("超出地图范围", rows[0])

    def test_misspelled_top_level_key_is_refused_and_plan_extras_are_not_dropped(self):
        remove = [{"id": "D", "prefab": "TelecomTower01", "at": [200, 150]}]
        self.assertIn("facilites", self.refused({"facilites": [], "demolish": remove})[0])
        plan = {"zones": [{"id": "Z", "zone": "Office Low", "rect": [600, 0, 700, 80]}]}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "p.json").write_text(json.dumps(plan), encoding="utf-8")
            code, said, _ = self.draw({"title": "改", "demolish": remove, "facilities": [{"id": "F", "prefab": "CityPark01", "x": 500, "z": 200}]},
                                      "--plan", str(Path(tmp) / "p.json"), "--ids", "Z", snapshot=TOWN)
        self.assertEqual(code, 0, said)
        self.assertEqual(([f["id"] for f in said["facilities"]], [z["id"] for z in said["zones"]]), (["F", "D"], ["Z"]))

    def test_facility_name_nobody_has_seen_is_marked_unverified(self):
        said = self.town(facilities=[{"id": "F", "prefab": "BusDepo01", "x": 500, "z": 200, "lot": [100, 60]},
                                     {"id": "P", "prefab": "CityPark01", "x": 600, "z": 200}])
        self.assertEqual([f.get("unverified_name") for f in said["facilities"]], ["BusDepo01", None])

    def test_without_cells_an_empty_or_partly_grown_box_is_not_called_unzoned(self):
        said = self.town(zones=[{"id": "part", "zone": "EU Commercial Low", "rect": [380, 0, 480, 80]},
                                {"id": "bare", "zone": "Office Low", "rect": [600, 0, 700, 80]}])
        self.assertEqual({z["id"]: z["now"] for z in said["zones"]}, {"part": "partly", "bare": "unknown"})

    def test_widened_approach_states_the_real_number_of_extra_lanes(self):
        city = compare_map.City(TOWN)

        def words(old, new):
            return compare_map._road_words(city, {"size": 60, "low": False, "high": False, "built": False, "op": "widen",
                                                  "old": old, "new": new, "approach": True})[1]

        self.assertIn("进路口多 2 条", words("Small Road", "Large Road"))
        self.assertIn("进路口多 1 条", words("Medium Road", "Medium Road Asymmetric"))
        self.assertNotIn("进路口多", words("Medium Road Asymmetric", "Large Road"))  # 现状不对称路分不清哪侧多

    def test_pieces_that_do_not_touch_are_measured_separately(self):
        def piece(a, b):
            return compare_map._road("N", "new", None, "Twoway Subway Track", [a, b])

        groups = compare_map._groups([piece((0, 0), (0, 100)), piece((0, 500), (0, 550)), piece((0, 100), (0, 300))], merge_new=True)
        self.assertEqual(sorted(round(g["size"]) for g in groups), [50, 300])

    def test_leader_lines_keep_off_other_labels(self):
        from matplotlib import pyplot as plt
        fig = plt.figure(figsize=(10, 10), dpi=100)
        try:
            panel = compare_map.Panel(fig, (0, 0, 1000, 1000), [0, 0, 1000, 1000], compare_map.City(TOWN))
            panel.place((500, 500), "挡在右边", [(150, 0)])
            panel.place((500, 500), "要放的字", [(350, 0), (0, 300)], leader=90)  # 往右放，引线会穿过上一块
            self.assertEqual(panel.leads[-1][1], (500, 800))
        finally:
            plt.close(fig)

    def test_pair_writes_two_different_pictures_for_approval(self):
        said = self.draw(CHANGE, "--pair")[1]
        self.assertNotEqual(*said["pair_bytes"])


if __name__ == "__main__":
    unittest.main()
