"""桥墩落点、现有高压铁塔、高压地缆，以及高架桥面的高度。带实机坐标的用例取自单城 2026-12-25 的预演和施工回读，整体平移过。"""
from __future__ import annotations

import math
import unittest

import test_city_plan as base  # 只借造样例的函数；直接导入用例类会把它们再跑一遍

city_plan = base.city_plan
import plan_piers  # noqa: E402

CODES = ("PIER_ON_ROAD", "PIER_LEFT_ON_ROAD", "PIER_ON_FACILITY", "PIER_NOT_CHECKED", "PYLON_HIT", "PYLON_NOT_CHECKED",
         "CABLE_SNAPS_TO_LINE", "CABLE_SHALLOW")
AIR, CABLE = "High-voltage Line", "High-voltage Ground Cable"
G = 100.0  # 样例地面高程


def wire(prefab: str, a: tuple, b: tuple) -> dict:
    """道路清单里的一段电力线路，不带高程。"""
    return {"entity": {"index": 1, "version": 1}, "prefab": prefab, "start": dict(zip("xz", a)), "end": dict(zip("xz", b))}


class Base(unittest.TestCase):
    def found(self, nodes: dict, *links: tuple, roads: tuple = (), wires: tuple | None = (), phase: int | None = None,
              buildings: tuple = (), stops: tuple = (), **fields: object) -> dict[str, str]:
        """只看本模块的代码：{代码: errors 或 warnings}。roads 是现有的路 (预制件, 起点, 终点)，点为 (x, y, z)。"""
        plan = base.ValidateTests.roads({"N": (-600, 0), "O": (-500, 0), **nodes}, ("L", "Large Road", "N", "O"), *links)
        plan["prefabs"] |= {CABLE: {"network": {"width": 8, "maxSlope": 1.0}}, "Highway Oneway - 3 lanes": {"network": {"width": 16, "maxSlope": 0.2}},
                            "Tied Arch Bridge - 4 lanes": {"network": {"width": 32, "maxSlope": 0.2}},
                            "Twoway Subway Track": {"network": {"width": 8, "maxSlope": 0.2, "layers": "SubwayTrack"}}}
        plan["phases"] = [{"no": n, "name": f"第 {n} 期"} for n in (1, 2)]
        plan.update(fields)
        data = base.ValidateTests.once_built(base.SiteCheckTests.built(*buildings), *roads)
        if wires is not None:
            data["roads"] = {"roads": [wire(*w) for w in wires]}
        data["transit_stops"] = {"stops": [{"prefab": "BusStop02", "position": {"x": x, "z": z}} for x, z in stops]}
        self.result = city_plan.validate(plan, data, phase)
        self.assertNotIn("unsorted", self.result)
        return {e["code"]: level for level in ("errors", "warnings") for e in self.result[level] if e["code"] in CODES}

    def message(self, code: str) -> dict:
        return next(e for level in ("errors", "warnings") for e in self.result[level] if e["code"] == code)


class SplitTests(unittest.TestCase):
    def test_nodes_match_the_built_city(self) -> None:
        for name, length, width, spans, city, built in (
                ("没有横穿：按 80 m 均分再对齐 4 m", 820, 32, [], True, [0, 76, 148, 224, 300, 372, 448, 520, 596, 672, 744, 820]),
                ("横穿两侧各退到 76 m", 160, 32, [(124, 148)], True, [0, 48, 96, 160]),
                ("两条横路之间并掉一个", 130, 24, [(48.8, 61), (68.8, 81)], True, [0, 36, 92, 130]),
                ("先对齐横穿两侧，再从那里往外均分", 1023, 32, [(272.8, 297.4)], True,
                 [0, 64, 124, 188, 248, 324, 400, 480, 556, 636, 712, 792, 868, 944, 1023]),
                ("高速不对齐", 640, 12, [(144, 176), (592, 624)], False, [0, 61, 122, 198, 272.4, 346.8, 421.2, 495.6, 570, 640])):
            with self.subTest(name):
                marks = plan_piers.split_marks(length, width, spans, city)
                self.assertEqual(len(marks), len(built), marks)
                self.assertTrue(all(abs(a - b) < 0.1 for a, b in zip(marks, built)), marks)


class PierTests(Base):
    # 一座 820 m 的高架自北向南横穿两条小路，地缆斜着把两条路的禁立区连成一段，墩被顶到路边线上。
    BRIDGE = {"A": (300, 860, 12), "B": (300, 40, 12)}
    LINK = ("V", "Large Road", "A", "B")
    STREETS = (("Small Road", (182, G, 336), (342, G, 336)), ("Small Road", (182, G, 224), (342, G, 224)))
    HIDDEN = (CABLE, (66, 920), (342, 160))

    def test_piers_pushed_onto_a_street(self) -> None:
        self.assertEqual(self.found(self.BRIDGE, self.LINK, roads=self.STREETS, wires=(self.HIDDEN,)), {"PIER_ON_ROAD": "errors"})
        at = [tuple(row["at"]) for row in self.message("PIER_ON_ROAD")["piers"]]
        self.assertIn((310.0, 344.0), at)  # 实机第一条报错
        self.assertIn("加节点", self.message("PIER_ON_ROAD")["message"])
        self.assertEqual(self.found(self.BRIDGE, self.LINK, roads=self.STREETS), {})  # 没有地缆就一跨一条
        # 照提示在两条路的两侧放节点以后放行。
        cut = {**self.BRIDGE, "C": (300, 346, 12), "D": (300, 326, 12), "E": (300, 234, 12), "F": (300, 214, 12)}
        links = [(f"V{n}", "Large Road", a, b) for n, (a, b) in enumerate(zip("ACDEF", "CDEFB"))]
        self.assertEqual(self.found(cut, *links, roads=self.STREETS, wires=(self.HIDDEN,)), {})

    def test_built_and_earlier_bridges(self) -> None:
        built = *self.STREETS, ("Large Road", (300, G + 12, 860), (300, G + 12, 40))
        self.assertEqual(self.found(self.BRIDGE, self.LINK, roads=built, wires=(self.HIDDEN,)), {})
        self.assertEqual(self.found(self.BRIDGE, self.LINK, roads=self.STREETS, wires=(self.HIDDEN,), phase=2), {"PIER_ON_ROAD": "warnings"})
        ground = {"A": (300, 860), "B": (300, 40)}
        self.assertEqual(self.found(ground, self.LINK, roads=self.STREETS, wires=(self.HIDDEN,)), {})  # 地面路没有墩

    def test_running_beside_a_road(self) -> None:
        line = {"A": (0, 232, 12), "B": (400, 232, 12)}
        for name, prefab, z, expected in (("城市道路：墩让到人行道上", "Large Road", 256, {}),
                                          ("高速没有人行道", "Highway Oneway - 3 lanes", 246, {"PIER_ON_ROAD": "errors"}),
                                          ("高速挪开以后", "Highway Oneway - 3 lanes", 252, {})):
            with self.subTest(name):
                self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=((prefab, (-50, G, z), (450, G, z)),)), expected)
                if expected:
                    self.assertIn("往外挪 6 m", self.message("PIER_ON_ROAD")["message"])

    def test_cross_beam_needs_more_height_than_the_deck(self) -> None:
        line = {"A": (0, 232, 12), "B": (400, 232, 12)}
        for y, expected in ((G + 4.1, {"PIER_ON_ROAD": "errors"}), (G + 3.0, {})):  # 桥面高出 7.9 m、9 m
            with self.subTest(y=y):
                self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=(("Medium Road", (-50, y, 256), (450, y, 256)),)), expected)
        # 整条要高出 8 m 才谈得上立墩：抬 7 m 的没有墩。
        low = {"A": (0, 232, 7), "B": (400, 232, 7)}
        self.assertEqual(self.found(low, ("V", "Large Road", "A", "B"), roads=(("Highway Oneway - 3 lanes", (-50, G, 246), (450, G, 246)),)), {})

    def test_pier_moved_to_the_sidewalk_meets_a_bus_stop(self) -> None:
        line, road = {"A": (0, 232, 12), "B": (400, 232, 12)}, ("Large Road", (-50, G, 256), (450, G, 256))
        for stop, expected in (((80, 243), {"PIER_ON_ROAD": "errors"}), ((110, 243), {})):
            with self.subTest(stop=stop):
                self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=(road,), stops=(stop,)), expected)

    def test_extending_a_viaduct_whose_piers_stand_on_a_road(self) -> None:
        # 现有高架离接头一跨的墩按默认位置算，压着平行大路的车行道边：实机有拒有放，只提醒。
        line = {"A": (210, 232, 12), "B": (-260, 232, 12)}
        for z, expected in ((256, {"PIER_LEFT_ON_ROAD": "warnings"}), (262, {})):
            with self.subTest(z=z):
                roads = (("Large Road", (400, G, z), (240, G, z)), ("Large Road", (240, G, z), (-300, G, z)),
                         ("Large Road", (280.14, G + 12, 230.06), (210, G + 12, 232)))
                self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=roads), expected)
        # 旧墩整根站在人行道里的不碍事。
        roads = ("Large Road", (400, G, 256), (-300, G, 256)), ("Large Road", (280, G + 12, 232), (210, G + 12, 232))
        self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=roads), {})
        # 方案里分两段修也有这个风险，但只有推断，只提醒。
        two = {**line, "M": (0, 232, 12)}
        road = (("Large Road", (400, G, 257), (-300, G, 257)),)
        self.assertEqual(self.found(two, ("V1", "Large Road", "A", "M"), ("V2", "Large Road", "M", "B"), roads=road), {"PIER_LEFT_ON_ROAD": "warnings"})
        self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), roads=road), {})

    def test_old_pier_on_a_road_the_new_bridge_stirs(self) -> None:
        # 旧高架与新高架不相接：旧墩立在小路当中，小路接着中路，新高架的头一个节点离中路边 10 m，把两条都牵动了。
        streets = ("Medium Road", (-200, G, 300), (100, G, 300)), ("Small Road", (100, G, 300), (100, G, 500))
        old = ("Large Road", (110, G + 12, 400), (110, G + 12, 540))
        for name, z, roads, expected in (("半个路宽以内", 322, (*streets, old), {"PIER_LEFT_ON_ROAD": "warnings"}), ("离得够远", 330, (*streets, old), {}),
                                         ("没有旧高架", 322, streets, {})):
            with self.subTest(name):
                self.assertEqual(self.found({"A": (0, z, 12), "B": (0, 480, 12)}, ("V", "Large Road", "A", "B"), roads=roads), expected)
                if expected:
                    self.assertIn("（100, 400）", self.message("PIER_LEFT_ON_ROAD")["message"])

    def test_own_neighbour_on_a_slope_is_not_a_road_below(self) -> None:
        # 端点接着的现有高架，按地形估的桥面比快照里的高出 8 m：接头不算上下穿过。
        roads = (("Large Road", (0, G + 4, 232), (-150, G + 4, 232)),)
        self.assertEqual(self.found({"A": (0, 232, 12), "B": (200, 232, 12)}, ("V", "Large Road", "A", "B"), roads=roads), {})

    def test_piers_on_a_lot_and_unknown_bridges(self) -> None:
        line = {"A": (0, 232, 12), "B": (400, 232, 12)}
        for kind, x, expected in (("service/other", 160, {"PIER_ON_FACILITY": "warnings"}), ("residential", 160, {}), ("service/other", 200, {})):
            with self.subTest(kind=kind, x=x):  # 墩在 160 和 240
                name = "School" if kind != "residential" else "EU_ResidentialLow01_L1_2x2"
                self.assertEqual(self.found(line, ("V", "Large Road", "A", "B"), buildings=((name, kind, x, 232, 48, 48),)), expected)
        self.assertEqual(self.found(line, ("V", "Tied Arch Bridge - 4 lanes", "A", "B")), {"PIER_NOT_CHECKED": "warnings"})


class PowerTests(Base):
    LINE = ((AIR, (100, 300), (275, 300)),)  # 塔在 (100, 300) 和 (275, 300)

    def test_roads_through_a_tower(self) -> None:
        for name, x, elev, expected in (("地面", 100, 0, {"PYLON_HIT": "errors"}), ("下穿 5 m", 100, -5, {"PYLON_HIT": "errors"}),
                                        ("浅隧道", 100, -12, {"PYLON_HIT": "warnings"}), ("深隧道：实机从塔下 28 m 穿过", 100, -20, {}), ("让开 24 m", 124, 0, {}), ("两塔之间", 187, 0, {})):
            with self.subTest(name):
                self.assertEqual(self.found({"A": (x, 100, elev), "B": (x, 500, elev)}, ("R", "Large Road", "A", "B"), wires=self.LINE), expected)
        road = {"A": (100, 100), "B": (100, 500)}
        self.assertEqual(self.found(road, ("R", "Large Road", "A", "B"), wires=None), {"PYLON_NOT_CHECKED": "warnings"})
        self.assertEqual(self.found(road, ("R", "Large Road", "A", "B"), wires=self.LINE,
                                    buildings=(("TransformerStation02", "service/other", 100, 300, 24, 32),)), {})  # 线头在变电站里，没有塔

    def test_facility_on_a_tower(self) -> None:
        plan = base.SiteCheckTests.plan({"id": "P", "x": 100, "z": 320}, {"id": "Q", "x": 187, "z": 320})
        result = city_plan.validate(plan, {**base.FLAT, "roads": {"roads": [wire(*w) for w in self.LINE]}})
        self.assertEqual([e["ids"] for e in result["warnings"] if e["code"] == "PYLON_HIT"], [["P"]])

    def cable(self, *points: tuple, **more: object) -> dict[str, str]:
        nodes = {f"C{n}": p for n, p in enumerate(points)}
        return self.found(nodes, *((f"H{n}", CABLE, f"C{n}", f"C{n + 1}", {"net": "power"}) for n in range(len(points) - 1)),
                          wires=(*self.LINE, *more.pop("wires", ())), **more)

    def test_ground_cable_near_an_overhead_line(self) -> None:
        snaps = {"CABLE_SNAPS_TO_LINE": "errors"}
        for name, points, expected in (
                ("线头离 2.3 m 又写了标高", ((150, 302.3, -10), (150, 700, -10)), snaps),
                ("加深没有用", ((150, 302.3, -20), (150, 700, -20)), snaps),
                ("接线的一头写 0，60 m 内下去", ((150, 300, 0), (150, 360, -10), (150, 700, -10)), {}),
                ("离 12 m", ((150, 312, -10), (150, 700, -10)), {}),
                ("只有线身贴着走：实机没有接上", ((0, 306, -10), (400, 306, -10)), {"CABLE_SNAPS_TO_LINE": "warnings"}),
                ("从下面横穿，没有样本", ((190, 200, -10), (190, 400, -10)), {"CABLE_SNAPS_TO_LINE": "warnings"})):
            with self.subTest(name):
                self.assertEqual(self.cable(*points), expected)
        # 从离架空线 3 m 的现有地缆节点接出：桥先找最近的节点，接到地缆上。只有地缆线身、节点在远处的，照旧比谁近。
        self.assertEqual(self.cable((150, 303, -10), (150, 700, -10), wires=((CABLE, (150, 303), (0, 420)),)), {})
        self.assertEqual(self.cable((150, 302, -10), (150, 700, -10), wires=((CABLE, (50, 306), (250, 306)),)), snaps)
        built = ((CABLE, (150, 300), (150, 700)),)
        self.assertEqual(self.cable((150, 302.3, -10), (150, 700, -10), wires=built), {"CABLE_SNAPS_TO_LINE": "warnings"})
        # 线头被接走 7 m，整条线跟着偏：仍要认出是已经建成的，不能当成没建的拦编工单。
        self.assertEqual(self.cable((150, 307, -10), (390, 700, -10), wires=((AIR, (150, 300), (400, 300)), (CABLE, (150, 300), (390, 700)))), {"CABLE_SNAPS_TO_LINE": "warnings"})

    def test_shallow_cable(self) -> None:
        self.assertEqual(self.cable((600, 300, 0), (600, 700, -10)), {"CABLE_SHALLOW": "warnings"})  # 400 m 长坡，大半不到 6 m
        self.assertEqual(self.cable((600, 300, -5), (600, 700, -5)), {"CABLE_SHALLOW": "warnings"})
        self.assertEqual(self.cable((600, 300, -10), (600, 700, -10)), {})


class DeckTests(unittest.TestCase):
    def test_deck_follows_the_game(self) -> None:
        """预期按 CourseSplitSystem.CourseHeightData 手算：不分长短。中点地面比两端高或低 bump 米。"""
        for name, bump, wet, e1, e2, half, want in (
                ("高架过丘：丘低于桥面，走直线", 8, 0, 12, 12, 300, 112), ("高架过谷：不跟着降", -20, 0, 12, 12, 300, 112),
                ("高架过丘：丘高过桥面，贴着丘顶", 20, 0, 12, 12, 300, 120), ("一头落地的坡道过丘", 4, 0, 12, 0, 300, 106),
                ("桥低于水面以上 8 m：抬到 8 m", -20, 18, 5, 5, 300, 106), ("桥够高：水不影响", -20, 18, 12, 12, 300, 112),
                ("一头入地的坡道过谷：贴着谷底", -20, 0, 0, -12, 300, 80), ("一头入地的坡道过丘", 8, 0, 0, -12, 300, 94),
                ("短的地下段过谷：跟着地面走", -20, 0, -20, -20, 90, 60), ("长的地下段过谷", -20, 0, -20, -20, 300, 60),
                ("两头深浅不同：按较浅的一头", -20, 0, -20, -12, 300, 68), ("地下段过丘：不高于连线", 20, 0, -20, -20, 300, 80),
                ("地面路", 20, 0, 0, 0, 300, 120)):
            with self.subTest(name):
                terrain = base.snapshot(height=lambda x, z: 100 + (bump if abs(x - 400) < 80 else 0),
                                        depth=lambda x, z: wet if abs(x - 400) < 80 else 0)["terrain"]
                piece = city_plan.Piece("V#1", "V", "V", 1, "road", "Large Road", "arterial", 0,
                                        ((400 - half, 300.0), None, (400 + half, 300.0)), e1, e2)
                for x, ground in ((400 - half, 100), (400, 100 + bump)):
                    self.assertAlmostEqual(city_plan._surface(terrain, (x, 300.0), 0.0), ground, delta=1)  # 短段的端点受坑沿影响
                self.assertAlmostEqual(city_plan._deck(terrain, piece, 0.5, (400.0, 300.0)), want)


if __name__ == "__main__":
    unittest.main()
