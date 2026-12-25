"""高架和隧道与设施的竖向净距、车辆段接轨口、三类警告升级，以及“先看这些”清单和一次核对多期。"""
from __future__ import annotations

import argparse
import math
import re
import unittest
from pathlib import Path

import test_city_plan as base  # 只借造样例的函数；直接导入用例类会把它们再跑一遍

city_plan, codes = base.city_plan, base.codes
import plan_review  # noqa: E402

SUBWAY = "Twoway Subway Track"


def two_phases(plan: dict) -> dict:
    plan["phases"] = [{"no": n, "name": f"第 {n} 期"} for n in (1, 2, 3)]
    return plan


def entry(result: dict, code: str) -> tuple[str, dict] | None:
    return next(((level, e) for level in ("errors", "warnings") for e in result[level] if e["code"] == code), None)


def level(result: dict, code: str) -> str | None:
    found = entry(result, code)
    return found and found[0]


def edge(n: int, prefab: str, a: tuple, b: tuple, y: float) -> dict:
    """快照里的一段现有道路或轨道，地面高程 100。"""
    return {"road": {"index": n, "version": 1}, "prefab": prefab, "startNode": n * 2, "endNode": n * 2 + 1,
            "start": {"x": a[0], "y": y, "z": a[1]}, "end": {"x": b[0], "y": y, "z": b[1]}, "length": math.dist(a, b)}


class Base(unittest.TestCase):
    built = staticmethod(base.SiteCheckTests.built)

    @staticmethod
    def plan(*facilities: dict, nodes: dict | None = None, links: tuple = (), **shapes: tuple) -> dict:
        """主干 L 沿 z=0；shapes 是 预制件名=(楼高, 地下最深处)，占地 48×48。"""
        plan = two_phases(base.SiteCheckTests.plan(*facilities, nodes={"N": (-600, 0), "E": (600, 0), **(nodes or {})},
                                              links=(("L", "Large Road", "N", "E"), *links)))
        plan["prefabs"][SUBWAY] = {"network": {"width": 8, "maxSlope": 0.2, "layers": "SubwayTrack"}}
        for name, (top, low) in shapes.items():
            plan["prefabs"][name] = {"building": {"lotMeters": {"width": 48, "depth": 48}, "flags": "RequireRoad"},
                                     "geometry": {"size": {"y": top}, "boundsMin": {"y": low}, "boundsMax": {"y": top}}, "service": {}}
        return plan


class OverFacilityTests(Base):
    CODES = ("ROAD_HITS_FACILITY", "FACILITY_CLEARANCE_LOW", "ROAD_OVER_FACILITY", "FACILITY_HEIGHT_UNKNOWN")

    def over(self, elev: float, top: float | None, low: float = 0.0, *, existing: str | None = None, road_phase: int = 1,
             phase: int | None = None, name: str = "School") -> dict[str, str]:
        nodes = {"A": (-300, 300, elev), "B": (300, 300, elev)}
        place = () if existing else ({"id": "S", "phase": 2, "service": "education", "prefab": name, "x": 0, "z": 300},)
        plan = self.plan(*place, nodes=nodes, links=(("V", "Medium Road", "A", "B", {"phase": road_phase}),), **{name: (top or 1.0, low)})
        if top is None:
            del plan["prefabs"][name]["geometry"]
        data = self.built(*((name, existing, 0, 300, 48, 48),) if existing else ())
        result = city_plan.validate(plan, data, phase)
        return {code: at for code in self.CODES if (at := level(result, code))}

    def test_height_against_the_deck(self):
        # 桥面 12 m、桥身 2 m，桥底 10 m；初值门槛 2 m。
        for name, args, kwargs, expected in (
                ("楼比桥底高", (12, 14.2), {}, {"ROAD_HITS_FACILITY": "errors"}),
                ("只剩 1 m", (12, 9.0), {}, {"FACILITY_CLEARANCE_LOW": "warnings"}),
                ("高度够，提示桥墩", (12, 5.0), {}, {"ROAD_OVER_FACILITY": "warnings"}),
                ("现有设施也查", (12, 14.2), {"existing": "service/other"}, {"ROAD_HITS_FACILITY": "errors"}),
                ("自长建筑照拆", (12, 14.2), {"existing": "residential", "name": "EU_ResidentialHigh01_L1_6x6"}, {}),
                ("名字不带尺寸的地标要查", (12, 14.2), {"existing": "office", "name": "CN_SkylinePalace"}, {"ROAD_HITS_FACILITY": "errors"}),
                ("设施先建、桥后建", (12, 14.2), {"road_phase": 3}, {"ROAD_HITS_FACILITY": "errors"}),
                ("两头都当作已建", (12, 14.2), {"phase": 3}, {"ROAD_HITS_FACILITY": "warnings"}),
                ("读不到高度要说明", (12, None), {}, {"FACILITY_HEIGHT_UNKNOWN": "warnings"}),
                ("浅隧道顶破地下室", (-12, 10.0, -8.0), {}, {"ROAD_HITS_FACILITY": "errors"}),
                ("深隧道放行", (-20, 10.0, -8.0), {}, {})):
            with self.subTest(name):
                self.assertEqual(self.over(*args, **kwargs), expected)

    def test_beside_the_lot_is_clear(self):
        plan = self.plan({"id": "S", "service": "education", "prefab": "School", "x": 0, "z": 250},
                         nodes={"A": (-300, 300, 12), "B": (300, 300, 12)}, links=(("V", "Medium Road", "A", "B"),), School=(20.0, 0.0))
        self.assertFalse(codes(city_plan.validate(plan, self.built()), "errors") & set(self.CODES))  # 占地到 z=274，路边 z=288


    def standing(self, block: str, prefab: str, height: float, *links: tuple, nodes: dict | None = None) -> dict:
        """新学校在 (0, 300)，现有的路或轨道从 z=300 东西穿过，height 是相对地面的高度。"""
        plan = self.plan({"id": "S", "service": "education", "prefab": "School", "x": 0, "z": 300}, nodes=nodes, links=links,
                         School=(14.2, -6.0))
        data = self.built()
        data.setdefault(block, {"roads": []})["roads"].append(edge(205, prefab, (-300, 300), (300, 300), 100 + height))
        return city_plan.validate(plan, data)

    def test_existing_road_under_the_facility(self):
        for height, expected in ((-20, {}), (-7, {"ROAD_HITS_FACILITY": "errors"}), (12, {"ROAD_HITS_FACILITY": "errors"})):
            with self.subTest(height):
                found = self.standing("road_graph", "Medium Road", height)
                self.assertEqual({code: at for code in self.CODES if (at := level(found, code))}, expected)
                if expected:
                    message = entry(found, "ROAD_HITS_FACILITY")[1]["message"]
                    for word in ("正下方", "压低") if height < 0 else ("正上方", "抬高", "桥墩"):
                        self.assertIn(word, message)
                    self.assertEqual("桥墩" in message, height > 0)

    def test_existing_rail_over_the_facility(self):
        for prefab in ("Twoway Train Track", SUBWAY):
            with self.subTest(prefab):
                self.assertEqual(level(self.standing("rail_graph", prefab, 12), "ROAD_HITS_FACILITY"), "errors")
        # 方案自己修、现场已经有的那一段不按现有轨道再报一次：学校还没建，仍按方案那一段报，且只有这一条。
        found = self.standing("rail_graph", SUBWAY, 12, ("T", SUBWAY, "A", "B", {"net": "track"}),
                              nodes={"A": (-300, 300, 12), "B": (300, 300, 12)})
        self.assertEqual([e["ids"] for e in found["errors"] if e["code"] == "ROAD_HITS_FACILITY"], [["T", "S"]])


class DepotPortTests(Base):
    """城里已有一座 200×100 的车辆段在 (0, 1000)，自带轨道伸出西边线 4 m。"""

    def result(self, end: tuple, *, rotation: float = 0, sample: bool = True) -> dict:
        yard = {"building": {"lotMeters": {"width": 200, "depth": 100}}, "geometry": {"size": {"y": 11.0}}, "service": {}}
        turn = math.radians(rotation)
        x, z = end[0] * math.cos(turn) + end[1] * math.sin(turn), 500 + end[1] * math.cos(turn) - end[0] * math.sin(turn)
        far = -300 * math.cos(turn) + end[1] * math.sin(turn), 500 + end[1] * math.cos(turn) + 300 * math.sin(turn)
        plan = self.plan({"id": "D", "phase": 2, "service": "subway_depot", "prefab": "SubwayYard01", "x": 0, "z": 500, "rotation": rotation},
                         nodes={"A": (*far, 0), "B": (x, z, 0)}, links=(("T", SUBWAY, "A", "B", {"net": "track", "phase": 2}),))
        plan["prefabs"]["SubwayYard01"] = yard
        data = self.built(*(("SubwayYard01", "service/other", 0, 1000, 200, 100),) if sample else ())
        lines = [((-104, 1020), (-60, 1020)), ((-60, 1020), (80, 1020)), ((-90, 980), (80, 980))]  # 后一条是到不了边线的内部股道
        data["rail_graph"] = {"roads": [
            {"road": {"index": 80 + i, "version": 1}, "prefab": SUBWAY, "startNode": 80 + i, "endNode": 90 + i, "partOfBuilding": True,
             "start": {"x": a[0], "y": 100, "z": a[1]}, "end": {"x": b[0], "y": 100, "z": b[1]}, "length": math.dist(a, b)}
            for i, (a, b) in enumerate(lines if sample else [])]}
        return city_plan.validate(plan, data)

    def test_track_end_against_the_learned_port(self):
        for name, end, rotation, expected in (("停在接轨口", (-104, 20), 0, None), ("伸进 24 m", (-80, 20), 0, "errors"),
                                              ("转 90 度照样换算", (-104, 20), 90, None), ("转 90 度伸进去", (-80, 20), 90, "errors")):
            with self.subTest(name):
                found = self.result(end, rotation=rotation)
                self.assertEqual(level(found, "TRACK_INTO_DEPOT"), expected)
                self.assertIsNone(level(found, "DEPOT_PORT_UNKNOWN"))
        self.assertEqual(entry(self.result((-80, 20)), "TRACK_INTO_DEPOT")[1]["port"], [-104, 520])

    def test_without_a_sample_nothing_is_concluded(self):
        found = self.result((-80, 20), sample=False)
        self.assertIsNone(level(found, "TRACK_INTO_DEPOT"))
        self.assertEqual(level(found, "DEPOT_PORT_UNKNOWN"), "warnings")


class RaisedLevelTests(Base):
    def test_station_that_needs_a_road(self):
        # 正面朝南对着主干路（半宽 16）；转过去或排在更早一期就没路。
        for name, rotation, phase, built, expected in (("有路", 180, 1, False, None), ("背对着路", 0, 1, False, "errors"),
                                                       ("已建成", 0, 1, True, "warnings")):
            with self.subTest(name):
                plan = self.plan({"id": "S", "phase": phase, "service": "subway_station", "prefab": "SubwayStation01", "x": 100, "z": 44,
                                  "rotation": rotation}, SubwayStation01=(5.0, 0.0))
                data = self.built(*(("SubwayStation01", "service/other", 100, 44, 48, 48),) if built else ())
                self.assertEqual(level(city_plan.validate(plan, data), "FACILITY_NO_ROAD"), expected)
        plan = self.plan({"id": "S", "service": "park", "prefab": "Park", "x": 100, "z": 200})  # 没写必须接路的只提醒
        self.assertEqual(level(city_plan.validate(plan, self.built()), "FACILITY_NO_ROAD"), "warnings")

    def test_ruin_within_one_cell(self):
        for name, z, expected in (("净距 4 m", 32, "errors"), ("净距 12 m", 40, "warnings"), ("净距 30 m", 58, None)):
            with self.subTest(name):
                data = self.built(("RuinsOldMill01", "service/other", 100, z, 24, 24))
                self.assertEqual(level(city_plan.validate(self.plan(), data), "RUINS_TOO_CLOSE"), expected)

    def test_road_edge_on_the_zero_line(self):
        # Medium Road 半宽 12：中线 z=-12 的路缘压在 z=0。
        def found(z: float, bend: float = 0, *roads: dict) -> list:
            plan = self.plan(nodes={"A": (-300, z, 0), "B": (300, z + bend, 0)}, links=(("V", "Medium Road", "A", "B"),))
            plan["links"][0]["phase"] = 3  # 主干 L 的中线在 z=0，不该报
            data = self.built()
            data["road_graph"]["roads"] += roads
            return [e["ids"] for e in city_plan.validate(plan, data)["warnings"] if e["code"] == "ROAD_EDGE_ON_ZERO"]
        for name, args, expected in (("路缘压零线", (-12,), [["V"]]), ("对称一侧", (12,), [["V"]]), ("离零线 2 m", (-14,), []),
                                     ("挪一格", (-20,), []), ("斜着过", (-12, 60), []),
                                     ("现场已建成", (-12, 0, edge(200, "Medium Road", (-300, -12), (300, -12), 100)), [])):
            with self.subTest(name):
                self.assertEqual(found(*args), expected)
        # 碰到压零线的现有路，它就要重算：端头、中段都算；碰不到、它不压零线、从下面过、读不到宽度的不算。
        old = lambda x, y=100, prefab="Medium Road": edge(200, prefab, (x, -200), (x, -500), y)
        for name, z, road, expected in (("端头", -200, old(12), [["V"]]), ("中段穿过", -350, old(12), [["V"]]), ("碰不到", -180, old(12), []),
                                        ("不压零线", -200, old(60), []), ("在高架底下", -350, old(12, 112), []),
                                        ("不知道多宽", -200, old(8, 100, "Alley Oneway"), [])):
            with self.subTest(name):
                self.assertEqual(found(z, 0, road), expected)

    def test_built_track_beside_a_ruin_is_left_alone(self):
        plan = self.plan(nodes={"A": (-300, 200, 0), "B": (300, 200, 0)}, links=(("T", SUBWAY, "A", "B", {"net": "track"}),))
        data = self.built(("RuinsOldMill01", "service/other", 100, 219, 24, 24))  # 净距 3 m
        self.assertEqual(level(city_plan.validate(plan, data), "RUINS_TOO_CLOSE"), "errors")
        data["rail_graph"] = {"roads": [edge(200, SUBWAY, (-300, 200), (300, 200), 100)]}
        self.assertIsNone(level(city_plan.validate(plan, data), "RUINS_TOO_CLOSE"))

    def test_clearance_that_cannot_be_made_up(self):
        # 地铁从站台端 (100, 400) 往东，在 x 处下穿一条深 14 m 的路：只差 6 m，要 7 m。
        def found(x: float, road_phase: int, phase: int | None) -> dict:
            plan = self.plan({"id": "S", "phase": 2, "service": "subway_station", "prefab": "SubwayStation01", "x": 0, "z": 400},
                             nodes={"T1": (100, 400, -20), "T2": (500, 400, -20), "R1": (x, 200, -14), "R2": (x, 600, -14)},
                             links=(("T", SUBWAY, "T1", "T2", {"net": "track", "phase": 2}),
                                    ("R", "Small Road", "R1", "R2", {"phase": road_phase})), SubwayStation01=(5.0, 0.0))
            return city_plan.validate(plan, self.built(), phase)
        self.assertEqual(level(found(110, 1, 2), "CLEARANCE_TOO_LOW"), "errors")
        self.assertEqual(level(found(300, 1, 2), "CLEARANCE_TOO_LOW"), "warnings")
        # 路先建、都还没动工：建路时地铁还不在，不会替它让，现在就要报。
        early = found(110, 1, None)
        self.assertEqual(level(early, "CLEARANCE_TOO_LOW"), "errors")
        self.assertIn("R 先建，动工前改它的 elev", entry(early, "CLEARANCE_TOO_LOW")[1]["message"])
        self.assertEqual(level(found(110, 3, None), "CLEARANCE_TOO_LOW"), "warnings")  # 路后建，由路来凑
        # 同一期建可以让路来凑：只警告，但说明站这一侧凑不够，并排进先看的清单。
        loose = found(110, 2, None)
        self.assertEqual(level(loose, "CLEARANCE_TOO_LOW"), "warnings")
        self.assertIn("接车站 S", entry(loose, "CLEARANCE_TOO_LOW")[1]["message"])
        self.assertIn("CLEARANCE_TOO_LOW", {row["code"] for row in loose["review_first"]})


class ReviewListTests(Base):
    def test_phase_list_compares_like_a_phase_number(self):
        wanted = plan_review.parse_phases("2,4-5")
        for no, earlier, now, later in ((1, True, False, False), (2, False, True, False), (3, True, False, False),
                                        (5, False, True, False), (6, False, False, True)):
            with self.subTest(no):
                self.assertEqual((no < wanted, no == wanted, no > wanted), (earlier, now, later))
                self.assertEqual((no >= wanted, no <= wanted), (now or later, now or earlier))
        self.assertIs(type(plan_review.parse_phases("7")), int)
        self.assertEqual(plan_review.label(wanted), "2、4-5")
        for text in ("", "3-1", "x", "1,,2"):
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                plan_review.parse_phases(text)

    def test_downgraded_errors_are_named_and_a_list_checks_them_all(self):
        def station(no: int) -> dict:
            return {"id": f"S{no}", "phase": no, "service": "subway_station", "prefab": "SubwayStation01", "x": 200 * no, "z": 200}
        plan, data = self.plan(station(1), station(2), station(3), SubwayStation01=(5.0, 0.0)), self.built()
        strict = lambda phase: {i for e in city_plan.validate(plan, data, phase)["errors"] if e["code"] == "FACILITY_NO_ROAD" for i in e["ids"]}
        self.assertEqual(strict(3), {"S3"})
        self.assertEqual(strict(plan_review.parse_phases("1,3")), {"S1", "S3"})
        found = city_plan.validate(plan, data, 3)
        self.assertEqual([row["phase"] for row in found["downgraded"]["items"]], [1, 2])
        self.assertIn("有 2 条本来是错误", found["downgraded"]["note"])
        self.assertIn("有 2 条本来是错误", plan_review.text(found))
        self.assertNotIn("downgraded", city_plan.validate(plan, data))

    def test_a_cut_sentence_still_says_how_many(self):
        report = city_plan._Report()
        names = [f"S{n}" for n in range(1, 6)]
        report.error("ROAD_HITS_FACILITY", "高度撞上：" + "很长的说明" * 40, ["V", *names], 1, count=5)
        found = plan_review.result(report, None, None)
        row = found["review_first"][0]
        self.assertEqual(len(row["text"]), plan_review.TEXT_MAX)
        self.assertTrue(row["text"].endswith("…（共 5 处）"))
        for name in row["ids"]:
            self.assertIn(name, plan_review.text(found).splitlines()[1])

    def test_first_list_and_counts_cover_everything(self):
        plan = self.plan({"id": "S", "service": "subway_station", "prefab": "SubwayStation01", "x": 100, "z": 200}, SubwayStation01=(5.0, 0.0))
        found = city_plan.validate(plan, self.built(("RuinsOldMill01", "service/other", 100, 40, 24, 24)))
        self.assertEqual(list(found)[:2], ["ok", "review_first"])
        self.assertIn(("FACILITY_NO_ROAD", 1, ["S"]), [(r["code"], r["phase"], r["ids"]) for r in found["review_first"]])
        self.assertIn("RUINS_TOO_CLOSE", found["others"])
        self.assertEqual(len(found["review_first"]) + sum(found["others"].values()), len(found["errors"]) + len(found["warnings"]))

    def test_building_presses_count_only_for_critical_ones(self):
        for name, prefab, first in (("自长建筑", "House", False), ("医院", "Hospital01", True)):
            with self.subTest(name):
                found = city_plan.validate(self.plan(), self.built((prefab, "service/other", 100, 30, 48, 48)))
                self.assertEqual(level(found, "ROAD_ON_BUILDING"), "warnings")
                self.assertEqual("ROAD_ON_BUILDING" in {r["code"] for r in found["review_first"]}, first)

    def test_every_warning_code_is_sorted(self):
        """新加的警告代码要在 plan_review 的表里选一边。"""
        used = set()
        for name in ("city_plan", "plan_completeness", "plan_clearance"):
            source = Path(base.SCRIPTS, f"{name}.py").read_text(encoding="utf-8")
            used |= set(re.findall(r'report\.warn\(\s*"([A-Z_]+)"', source))
        self.assertEqual(used - set(plan_review.FIRST) - set(plan_review.IF_CRITICAL) - plan_review.LATER, set())
        self.assertFalse(set(plan_review.FIRST) & plan_review.LATER)


if __name__ == "__main__":
    unittest.main()
