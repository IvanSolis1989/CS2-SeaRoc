"""高架和隧道与设施的竖向净距、地下的路和轨道与地缆、步道和天桥、车辆段接轨口、三类警告升级，以及“先看这些”清单和一次核对多期。"""
from __future__ import annotations

import argparse
import json
import math
import re
import unittest
from pathlib import Path
from unittest import mock

import test_city_plan as base  # 只借造样例的函数；直接导入用例类会把它们再跑一遍

city_plan, codes = base.city_plan, base.codes
import plan_review  # noqa: E402

SUBWAY = "Twoway Subway Track"
CABLE, LOW = "High-voltage Ground Cable", "Low-voltage Ground Cable"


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


class CableTests(Base):
    """高压地缆 K 沿 z=300 东西走，路或轨道 V 在 x=0 处南北穿过；地面高程 100。实机对照取自单城 2026-12-25 的预演和建成回读。"""
    CODES = ("CLEARANCE_TOO_LOW", "CABLE_DEPTH_UNKNOWN", "STATION_OVER_CABLE", "RAIL_CROSSES_ROAD", "PARALLEL_TOO_CLOSE")

    def cross(self, cable: float, elev: float | None, prefab: str = SUBWAY, *, wire: str = CABLE, laid: bool = True, planned: bool = True,
              turn: bool = False, x: float = 0, phase: int | None = None, facilities: tuple = (), tracks: tuple = (),
              buildings: tuple = (), roads: tuple = ()) -> dict[str, str]:
        """laid 是地缆已经建成；planned=False 是现场有、方案里没有；turn 让 V 改成与地缆平行、在它北边 x 米。"""
        ends = ((-300, 300 + x), (300, 300 + x)) if turn else ((x, 100), (x, 500))
        nodes = {"K1": (-400, 300, cable), "K2": (400, 300, cable)}
        links = [("K", wire, "K1", "K2", {"net": "power", "phase": 2})] if planned else []
        if elev is not None:
            nodes |= {"V1": (*ends[0], elev), "V2": (*ends[1], elev)}
            links.append(("V", prefab, "V1", "V2", {"phase": 2, **({"net": "track"} if "Track" in prefab else {})}))
        plan = self.plan(*facilities, nodes=nodes, links=tuple(links), SubwayStation01=(5.0, -6.3), School=(12.0, -6.0))
        plan["prefabs"] |= {CABLE: {"network": {"width": 8, "maxSlope": 1.0}}, LOW: {"network": {"width": 1.5, "maxSlope": 1.0}}}
        spans = [(-400, -220), (-220, -40), (-40, 140), (140, 400)] if laid else []
        data = self.built(*buildings, roads={"roads": [
            {"entity": {"index": n, "version": 1}, "prefab": wire, "start": {"x": a, "z": 300}, "end": {"x": b, "z": 300}} for n, (a, b) in enumerate(spans)]})
        data["rail_graph"] = {"roads": list(tracks)}
        data["road_graph"]["roads"] += roads
        self.result = city_plan.validate(plan, data, phase)
        self.assertNotIn("unsorted", self.result)
        return {code: at for code in self.CODES if (at := level(self.result, code))}

    def test_tunnel_against_a_built_cable(self):
        # 地缆占线位以上 1–5 m，地铁隧道占 -1.7 到 5 m，道路隧道占 -2 到 6 m：缆在上，地铁要 4 m、路要 5 m；缆在下，要 6.7 m、7 m。
        low, bad, road = {"CLEARANCE_TOO_LOW": "warnings"}, {"CLEARANCE_TOO_LOW": "errors"}, "Medium Road"
        for name, args, expected in (("地铁在下 10 m", (-10, -20), {}), ("在下 5 m：够，余量小", (-10, -15), low),
                                     ("在下 3 m：游戏会压低来凑", (-10, -13), low), ("在下 1 m", (-10, -11), bad), ("同一深度", (-10, -10), bad),
                                     ("地铁在上 10 m", (-20, -10), {}), ("在上 5 m", (-15, -10), low), ("在上 2 m", (-12, -10), bad),
                                     ("路在下 6 m", (-10, -16, road), low), ("路在下 7 m", (-10, -17, road), {}), ("路在上 2 m", (-12, -10, road), bad),
                                     ("地面路不碰", (-10, 0, road), {}), ("高架不碰", (-10, 12, road), {}), ("地面路不碰浅埋的", (-5, 0, road), {})):
            with self.subTest(name):
                self.assertEqual(self.cross(*args), expected)
        self.assertEqual(self.cross(-10, -10, wire=LOW), low)  # 低压地缆没有实机样本，只提醒

    def test_real_height_on_a_hillside(self):
        # 实机：路和地缆在交点写的标高一样，路按两端连线走，实际深了几十米，两边都建成了。
        plan = self.plan(nodes={"K1": (-400, 300, -10), "K2": (400, 300, -10), "V1": (0, 0, -20), "V2": (0, 600, 0)},
                         links=(("K", CABLE, "K1", "K2", {"net": "power"}), ("V", "Medium Road", "V1", "V2")))
        plan["prefabs"][CABLE] = {"network": {"width": 8, "maxSlope": 1.0}}
        for name, hill, expected in (("平地", 0, "errors"), ("坡顶", 60, None)):
            with self.subTest(name):
                data = base.snapshot(height=lambda x, z: 100 + hill * math.exp(-((z - 300) / 100) ** 2))
                self.assertEqual(level(city_plan.validate(plan, data), "CLEARANCE_TOO_LOW"), expected)

    def test_new_cable_and_what_is_already_built(self):
        track = lambda depth: edge(300, SUBWAY, (0, 100), (0, 500), 100 - depth)
        street = edge(301, "Medium Road", (0, 100), (0, 500), 100)
        for name, kwargs, expected in (("现有地铁太近", {"tracks": (track(11),)}, {"CLEARANCE_TOO_LOW": "errors"}), ("现有地铁够深", {"tracks": (track(20),)}, {}),
                                       ("现有地面路", {"roads": (street,)}, {})):
            with self.subTest(name):
                self.assertEqual(self.cross(-10, None, laid=False, **kwargs), expected)
        self.assertEqual(self.cross(-10, -11, laid=False), {"CLEARANCE_TOO_LOW": "errors"})  # 两边都没建
        self.assertEqual(self.cross(-10, -11, tracks=(track(11),)), {})  # 两边都已建成
        self.assertEqual(self.cross(-10, -11, phase=3), {"CLEARANCE_TOO_LOW": "warnings"})  # 更早分期只降级

    def test_no_room_to_yield_at_a_node(self):
        # 实机：地铁的节点离已建地缆中线约 7 m，轨面在缆下约 3.8 m，要 4 m，相邻两段的预演都报 OverlapExisting。
        for name, z, expected in (("节点挨着地缆", 293, "errors"), ("节点离开 60 m", 240, "warnings")):
            with self.subTest(name):
                plan = self.plan(nodes={"K1": (-400, 300, -10), "K2": (400, 300, -10), "V1": (0, 0, -13.8), "V2": (0, z, -13.8), "V3": (0, 600, -13.8)},
                                 links=(("K", CABLE, "K1", "K2", {"net": "power"}), ("V", SUBWAY, "V1", "V2", {"net": "track"}),
                                        ("W", SUBWAY, "V2", "V3", {"net": "track"})))
                plan["prefabs"][CABLE] = {"network": {"width": 8, "maxSlope": 1.0}}
                data = self.built(roads={"roads": [{"entity": {"index": 1, "version": 1}, "prefab": CABLE, "start": {"x": -400, "z": 300}, "end": {"x": 400, "z": 300}}]})
                self.assertEqual(level(city_plan.validate(plan, data), "CLEARANCE_TOO_LOW"), expected)

    def test_cable_end_inside_a_power_plant(self):
        # 实机：两条写 -10 的地缆线头接在电厂占地里，沿线实际浅 6–9 m，往另一头逐渐变准。
        plant = (("GasPowerPlant01", "service/other", -400, 300, 48, 48),)
        for name, x, elev, expected in (("近处按方案不够，线头变浅就够", -300, -11, "warnings"), ("近处在缆上面，线头变浅会碰上", -300, -1.5, "warnings"),
                                        ("远端怎么算都不够", 300, -10, "errors"), ("近处够深", -300, -20, None)):
            with self.subTest(name):
                self.assertEqual(self.cross(-10, elev, x=x, buildings=plant).get("CLEARANCE_TOO_LOW"), expected)

    def test_running_beside_a_cable(self):
        for name, apart, expected in (("中线相距 7 m", 7, {"CLEARANCE_TOO_LOW": "errors"}), ("相距 9 m", 9, {})):
            with self.subTest(name):
                self.assertEqual(self.cross(-10, -11, turn=True, x=apart), expected)

    def test_cable_the_plan_does_not_know(self):
        self.assertEqual(self.cross(-10, -20, planned=False), {"CABLE_DEPTH_UNKNOWN": "warnings"})
        self.assertEqual(self.cross(-10, 0, "Medium Road", planned=False), {})
        station = {"id": "S", "phase": 2, "service": "subway_station", "prefab": "SubwayStation01", "x": 0, "z": 300, "rotation": 90}
        self.assertEqual(self.cross(-10, None, planned=False, facilities=(station,)), {"CABLE_DEPTH_UNKNOWN": "warnings"})

    def test_station_and_facilities_over_a_cable(self):
        # 站台轨道的位置从城里已建的同款学：在 (0, -300)，自带轨道东西长 200 m，深 20 m。
        old = {"buildings": (("SubwayStation01", "service/other", 0, -300, 24, 16),),
               "tracks": ({**edge(300, "Double Subway Track", (-100, -300), (100, -300), 80), "partOfBuilding": True},)}
        spot = lambda prefab, x, turn: {"facilities": ({"id": "S", "phase": 2, "service": "subway_station", "prefab": prefab, "x": x, "z": 300, "rotation": turn},)}
        for name, depth, place, expected in (("占地压着缆，站台深得多", -10, spot("SubwayStation01", 0, 90), {"STATION_OVER_CABLE": "warnings"}),
                                             ("站台轨道碰到缆", -18, spot("SubwayStation01", 0, 90), {"CLEARANCE_TOO_LOW": "errors"}),
                                             ("一般设施不碰", -10, spot("School", 0, 90), {})):
            with self.subTest(name):
                self.assertEqual(self.cross(depth, None, **old, **place), expected)


class FootpathTests(Base):
    """步道 P1 上坡、P2 跨越、P3 下坡，在 x=100 处南北向跨 z=0 的 L（宽 32 m），两头各接一条支路。"""
    PATH = {"network": {"width": 3, "maxSlope": 0.2, "layers": "Pathway"}}
    CODES = ("CLEARANCE_TOO_LOW", "PATH_AT_GRADE", "PATH_END_LOOSE", "PATH_DETOUR", "PATH_TUNNEL_SHALLOW", "PATH_PIER_ON_ROAD",
             "SNAP_CONFLICT", "SLOPE_EXCEEDED", "ROAD_ON_FACILITY", "ROAD_HITS_FACILITY")

    def bridge(self, high: float, *facilities: dict, spots: tuple = ((100, -66), (100, -22), (100, 22), (100, 66)), under: dict | None = None,
               streets: bool = True, links: tuple = (), nodes: dict | None = None, no: int = 1, **shapes: tuple) -> dict:
        ends = {name: (*at, high if name in "BC" else 0) for name, at in zip("ABCD", spots)}
        sides = {"S1": (-100, -66), "S2": (400, -66), "T1": (-100, 66), "T2": (400, 66)} if streets else {}
        steps = tuple((f"P{n}", "Pavement Path", *pair, {"net": "path", "phase": no}) for n, pair in enumerate(("AB", "BC", "CD"), 1))
        local = (("U", "Small Road", "S1", "S2"), ("V", "Small Road", "T1", "T2")) if streets else ()
        plan = self.plan(*facilities, nodes={**ends, **sides, **(nodes or {})}, links=(*steps, *local, *links), **shapes)
        plan["prefabs"]["Pavement Path"] = self.PATH
        plan["prefabs"]["Twoway Train Track"] = {"network": {"width": 8, "maxSlope": 0.2, "layers": "TrainTrack"}}
        plan["links"][0].update(under or {})
        return plan

    def seen(self, plan: dict, data: dict | None = None, phase: int | None = None) -> dict[str, str]:
        """只看涉及步道的条目。"""
        result = city_plan.validate(plan, data or self.built(), phase)
        self.assertNotIn("unsorted", result)
        return {e["code"]: at for at in ("warnings", "errors") for e in result[at]
                if e["code"] in self.CODES and any(str(i).startswith(("P", "FB")) for i in e["ids"])}

    def crossing(self, block: str, prefab: str, y: float = 100) -> dict:
        """快照里另有一条东西向的现有道路或轨道，在 z=300。"""
        data = self.built()
        data.setdefault(block, {"roads": []})["roads"].append(edge(205, prefab, (-300, 300), (300, 300), y))
        return data

    def test_clearance_over_and_under(self):
        # 步道底 1 m、路上车高 5 m：要 6 m；火车高 6.5 m：要 7.5 m。差的不到一半游戏自己凑，只提醒。
        for name, high, expected in (("够", 6.5, {}), ("差一点", 5, {"CLEARANCE_TOO_LOW": "warnings"}), ("只抬 2 m", 2, {"CLEARANCE_TOO_LOW": "errors"}),
                                     ("地道", -8, {})):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(high)), expected)
        away = ((100, 234), (100, 278), (100, 322), (100, 366))
        streets = {"S1": (-100, 234), "S2": (400, 234), "T1": (-100, 366), "T2": (400, 366)}
        for name, block, prefab, high, expected in (("现有路", "road_graph", "Large Road", 6.5, {}),
                                                    ("现有路只抬 2 m", "road_graph", "Large Road", 2, {"CLEARANCE_TOO_LOW": "errors"}),
                                                    ("现有铁路", "rail_graph", "Twoway Train Track", 8, {}),
                                                    ("现有铁路差一点", "rail_graph", "Twoway Train Track", 6.5, {"CLEARANCE_TOO_LOW": "warnings"})):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(high, spots=away, nodes=streets), self.crossing(block, prefab)), expected)
        # 坡道没出路面就开始爬：中线处够高，路边不够。
        self.assertEqual(self.seen(self.bridge(6.5, spots=((100, -30), (100, 10), (100, 60), (100, 100)), streets=False)).get("CLEARANCE_TOO_LOW"), "errors")
        # 贴地的步道从高架底下过，不算碰上。
        self.assertEqual(self.seen(self.bridge(0, nodes={"H1": (-300, 40, 8), "H2": (400, 40, 8)}, links=(("H", "Large Road", "H1", "H2"),),
                                               under={"class": "local", "prefab": "Small Road"})), {})

    def test_crossing_at_grade(self):
        rail = {"nodes": {"R1": (-300, 40, 0), "R2": (400, 40, 0)}, "under": {"class": "collector"}}
        track = lambda prefab: {**rail, "links": (("R", prefab, "R1", "R2", {"net": "track"}),)}
        for name, kwargs, high, expected in (("主干路只提醒", {}, 0, "warnings"), ("不带灯的路就是普通过街", {"under": {"class": "collector", "prefab": "Small Road"}}, 0, None),
                                             ("次干路用了带灯的路型", {"under": {"class": "collector", "prefab": "Medium Road"}}, 0, "warnings"),
                                             ("快速路", {"under": {"class": "expressway"}}, 0, "errors"), ("快速路上跨", {"under": {"class": "expressway"}}, 8, None),
                                             ("火车轨道", track("Twoway Train Track"), 0, "errors"), ("地铁轨道", track(SUBWAY), 0, "errors")):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(high, **kwargs)).get("PATH_AT_GRADE"), expected)
        flat = self.bridge(0, spots=((100, 234), (100, 278), (100, 322), (100, 366)), streets=False)
        self.assertEqual(self.seen(flat, self.crossing("road_graph", "Highway")).get("PATH_AT_GRADE"), "errors")
        rough = self.crossing("road_graph", "Highway")  # 比地面低 4 m，地形误差也有 3 m：说不准
        rough["terrain"]["heights"] = [h + 6 * (n % 2) for n, h in enumerate(rough["terrain"]["heights"])]
        for end in ("start", "end"):
            rough["road_graph"]["roads"][-1][end]["y"] = city_plan._surface(rough["terrain"], (100, 300), 0) - 4
        self.assertEqual(self.seen(flat, rough).get("PATH_AT_GRADE"), "warnings")

    def test_end_on_a_junction_cuts_nothing(self):
        # 端头落在路中线上：路段中间会切开路、多装灯；已经是路口的，哪怕两条都是主干路，也不另外切开。
        for name, x, expected in (("主干路与主干路的路口", 100, None), ("路口在 100 m 外", 200, "warnings")):
            with self.subTest(name):
                plan = self.bridge(0, spots=((100, 0), (140, 40), (150, 50), (160, 66)), nodes={"X1": (x, -300), "X2": (x, 300)},
                                   links=(("X", "Large Road", "X1", "X2"),))
                self.assertEqual(self.seen(plan).get("PATH_AT_GRADE"), expected)

    def test_shallow_tunnel_and_wide_span(self):
        for deep, expected in ((-3, "warnings"), (-5, "warnings"), (-6, None), (-8, None)):
            with self.subTest(deep):
                self.assertEqual(self.seen(self.bridge(deep)).get("PATH_TUNNEL_SHALLOW"), expected)
        # 路宽 32 m：垂直跨连步道宽 35 m，桥墩能分到两侧，跨越段再长也行；斜 45 度跨有 48 m，放不开。
        for name, a, b, expected in (("垂直", (100, -22), (100, 22), None), ("垂直，跨越段 60 m", (100, -30), (100, 30), None),
                                     ("斜着跨", (75, -25), (125, 25), "warnings")):
            with self.subTest(name):
                plan = self.bridge(8, spots=((a[0], a[1] - 44), a, b, (b[0], b[1] + 44)), streets=False)
                self.assertEqual(self.seen(plan).get("PATH_PIER_ON_ROAD"), expected)

    def test_earlier_and_later_phases(self):
        plan = self.bridge(0, under={"class": "expressway"}, no=2)
        for phase, expected in ((None, "errors"), (1, "errors"), (2, "errors"), (3, "warnings")):
            with self.subTest(phase):
                self.assertEqual(self.seen(plan, phase=phase)["PATH_AT_GRADE"], expected)
        for high in (0, 2):  # 更晚分期的天桥不拦现在的工单
            broken = city_plan.validate(self.bridge(high, under={"class": "expressway"}, no=2), self.built(), 1)["errors"]
            broken = [e for e in broken if "P2" in e["ids"]]
            self.assertTrue(broken)
            self.assertEqual({e["phase"] for e in broken}, {2})

    def test_ramp_too_steep(self):
        for name, foot, expected in (("44 m 爬 8 m", -66, None), ("30 m 爬 8 m", -52, "errors")):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(8, spots=((100, foot), (100, -22), (100, 22), (100, 66)))).get("SLOPE_EXCEEDED"), expected)

    def test_ends_must_reach_a_street(self):
        # L 的路边线在 z=±16。游戏只把朝着路、离路边线 5.5 m 以内的断头接到人行道上。
        station = {"id": "S", "service": "subway_station", "prefab": "SubwayStation01", "x": 100, "z": -90}  # 占地到 z=-66
        for name, kwargs, expected in (
                ("两头接支路", {}, None), ("两头都没路", {"streets": False}, "warnings"),
                ("朝着路停在路边线外 3 m", {"spots": ((100, 19), (100, 60), (140, 60), (140, 19)), "streets": False}, None),
                ("停在 8 m 外", {"spots": ((100, 24), (100, 60), (140, 60), (140, 24)), "streets": False}, "warnings"),
                ("与路平行", {"spots": ((100, 19), (150, 19), (200, 19), (250, 19)), "streets": False}, "warnings")):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(0, **kwargs)).get("PATH_END_LOOSE"), expected)
        ends = [e["ids"] for e in city_plan.validate(self.bridge(8, station, streets=False, SubwayStation01=(5.0, 0.0)), self.built())["warnings"]
                if e["code"] == "PATH_END_LOOSE"]
        self.assertEqual(ends, [["P3"]])  # P1 接着车站
        self.assertEqual(self.seen(self.bridge(8, station, SubwayStation01=(5.0, 0.0))), {})

    def test_end_in_the_air_or_waiting_for_a_later_road(self):
        def loose(plan: dict) -> list:
            self.seen(plan)
            return [e["message"] for e in city_plan.validate(plan, self.built())["warnings"] if e["code"] == "PATH_END_LOOSE"]
        hung = lambda high: self.bridge(high, spots=((100, -54), (100, -22), (100, 22), (100, 54)))  # 支路边线外 4 m
        self.assertEqual(loose(hung(0)), [])
        plan = hung(6)
        for node in plan["nodes"]:
            if node["id"] in "AD":
                node["elev"] = 6
        self.assertEqual(["没落地" in text for text in loose(plan)], [True, True])
        station = {"id": "S", "service": "subway_station", "prefab": "SubwayStation01", "x": 100, "z": -90}  # P1 的端头停在站前
        for high, expected in ((0, 0), (7, 1)):
            plan = self.bridge(8, station, streets=False, SubwayStation01=(5.0, 0.0))
            next(node for node in plan["nodes"] if node["id"] == "A")["elev"] = high
            self.assertEqual(sum("没落地" in text for text in loose(plan)), expected, high)
        for bridge, street, expected in ((1, 2, True), (2, 2, False), (2, 1, False)):
            with self.subTest(bridge=bridge, street=street):
                plan = self.bridge(8, no=bridge)
                for link in plan["links"]:
                    if link["id"] in ("U", "V"):
                        link["phase"] = street
                self.assertEqual(["第 2 期才建" in text for text in loose(plan)], [True, True] if expected else [])

    def test_span_is_built_before_its_ramps(self):
        # 实机：先建上坡，悬空的顶端朝着路，跨越段再接报 SteepSlope；先建跨越段，三段都一次过。
        def order(plan: dict) -> list[str]:
            return [s["source"] for s in city_plan.phase_steps(plan, 1) if s["source"].startswith("P")]
        for high in (7, -7):  # 天桥、地道
            with self.subTest(high=high):
                self.assertEqual(order(self.bridge(high)), ["P2", "P1", "P3"])
        # 坡道分两段写的，从高处往下接。
        plan = self.bridge(7, nodes={"M": (100, -44, 3.5)}, links=(("P0", "Pavement Path", "A", "M", {"net": "path"}),))
        next(link for link in plan["links"] if link["id"] == "P1")["from"] = "M"
        self.assertEqual(order(plan), ["P2", "P1", "P3", "P0"])

    def test_wide_path_keeps_further_from_the_kerb(self):
        """提示里的停靠距离按步道宽度算，照着放不会切开主干路。"""
        for width, stop, expected in ((3, 2.5, None), (3, 4.5, None), (8, 3, "warnings"), (8, 5, None), (8, 7, None)):
            with self.subTest(width=width, stop=stop):
                plan = self.bridge(0, spots=((100, 16 + stop), (100, 60), (140, 60), (140, 16 + stop)), streets=False)
                plan["prefabs"]["Pavement Path"] = {"network": {**self.PATH["network"], "width": width}}
                found = self.seen(plan)
                self.assertEqual(found.get("PATH_AT_GRADE"), expected)
                self.assertNotIn("PATH_END_LOOSE", found)
        plan["nodes"] = [{**n, "z": 40} if n["id"] in "AD" else n for n in plan["nodes"]]
        self.assertIn("5–7 m", entry(city_plan.validate(plan, self.built()), "PATH_END_LOOSE")[1]["message"])

    def test_raised_node_over_a_centreline_is_pulled_down(self):
        cross = lambda z: {"nodes": {"X1": (-100, z), "X2": (400, z)}, "links": (("X", "Small Road", "X1", "X2"),)}
        for name, z, expected in (("离中线 5 m", 27, "errors"), ("离中线 14 m", 36, None)):
            with self.subTest(name):
                self.assertEqual(self.seen(self.bridge(8, **cross(z))).get("SNAP_CONFLICT"), expected)

    def test_facility_in_the_way(self):
        school = {"id": "S", "service": "education", "prefab": "School", "x": 100, "z": 40}
        for name, high, top, expected in (("贴地穿过", 0, 5.0, "ROAD_ON_FACILITY"), ("桥面从楼里过", 8, 14.0, "ROAD_HITS_FACILITY"), ("不碰", 8, None, None)):
            with self.subTest(name):
                place = () if top is None else (school,)
                found = self.seen(self.bridge(high, *place, School=(top or 5.0, 0.0)))
                self.assertEqual({code for code in found if "FACILITY" in code}, {expected} - {None} | ({"ROAD_ON_FACILITY"} if top == 14.0 else set()))

    def test_through_a_station_is_not_a_visit(self):
        # 占地 z=226–274。端头停在站前的放行；从里面穿到另一边的，和穿过学校一样报。
        for prefab, service in (("SubwayStation01", "subway_station"), ("School", "education")):
            place = {"id": "S", "service": service, "prefab": prefab, "x": 100, "z": 250}
            for name, high, spots, code in (("贴地穿过", 0, ((100, 280), (100, 222), (100, 150), (100, 66)), "ROAD_ON_FACILITY"),
                                            ("桥面从楼里过", 8, ((100, 340), (100, 300), (100, 222), (100, 170)), "ROAD_HITS_FACILITY")):
                with self.subTest(name, prefab=prefab):
                    self.assertIn(code, self.seen(self.bridge(high, place, spots=spots, **{prefab: (14.0, 0.0)})))
        station = {"id": "S", "service": "subway_station", "prefab": "SubwayStation01", "x": 100, "z": 250}
        for stop in (221, 230):  # 站前 5 m、伸进占地 4 m
            with self.subTest(stop):
                found = self.seen(self.bridge(0, station, spots=((100, stop), (100, 180), (100, 120), (100, 66)), SubwayStation01=(14.0, 0.0)))
                self.assertEqual(found, {})

    def test_detour_against_the_nearest_crossing(self):
        # 连坡道 132 m。旁边 20 m 就有路口时没人绕这一趟；隔 200 m，或那个路口取消了斑马线，就值得。
        def found(x: float, *removed: dict) -> str | None:
            plan = self.bridge(8, nodes={"X1": (x, -300), "X2": (x, 300)}, links=(("X", "Small Road", "X1", "X2"),))
            plan["junctions"] = [{"id": "J", "phase": 1, "at": [x, 0], "approaches": list(removed)}] if removed else []
            return self.seen(plan).get("PATH_DETOUR")
        self.assertEqual(found(120), "warnings")
        # 坡道贴着路边走、末端折 6 m 朝向路，同样要算出全长。
        plan = self.bridge(8, spots=((55, -26), (100, -20), (100, 20), (55, 26)), streets=False, links=(
            ("X", "Small Road", "X1", "X2"), ("P0", "Pavement Path", "Q0", "A", {"net": "path"}), ("P4", "Pavement Path", "D", "Q4", {"net": "path"})),
            nodes={"X1": (120, -300), "X2": (120, 300), "Q0": (55, -19.5), "Q4": (55, 19.5)})
        self.assertEqual(self.seen(plan), {"PATH_DETOUR": "warnings"})
        # 两条平行主干路中间悬空的节点下不到街上，不能当成走到头了。
        plan = self.bridge(8, spots=((100, -66), (100, -22), (100, 20), (100, 62)), streets=False, links=(
            ("M", "Large Road", "M1", "M2"), ("X", "Small Road", "X1", "X2"), ("U", "Small Road", "S1", "S2"), ("V", "Small Road", "T1", "T2"),
            ("P4", "Pavement Path", "D", "F", {"net": "path"})),
            nodes={"M1": (-600, 40), "M2": (600, 40), "X1": (130, -300), "X2": (130, 300), "S1": (-100, -66), "S2": (400, -66),
                   "T1": (-100, 110), "T2": (400, 110), "F": (100, 110)})
        for node in plan["nodes"]:
            if node["id"] == "D":
                node["elev"] = 8
        told = [e["ids"][1] for e in city_plan.validate(plan, self.built())["warnings"] if e["code"] == "PATH_DETOUR"]
        self.assertEqual(sorted(told), ["L", "M"])
        self.assertIsNone(found(300))
        self.assertIsNone(found(120, {"bearing": 90, "crosswalk": "remove"}, {"bearing": 270, "crosswalk": "remove"}))

    def test_manual_example(self):
        """手册第 3 册的样例照抄进总规能过校验，并排在道路后面修，跨越段先于两头坡道。"""
        text = Path(base.ROOT, "docs/manual/03-active-and-parking.md").read_text(encoding="utf-8")
        example = json.loads(re.search(r"```json\n(\{.*?\})\n```", text, re.S)[1])
        plan = self.plan(nodes={"S1": (-100, -66), "S2": (400, -66), "T1": (-100, 66), "T2": (400, 66)},
                         links=(("U", "Small Road", "S1", "S2"), ("V", "Small Road", "T1", "T2"),
                                ("U1", "Small Road", "S2", "E"), ("V1", "Small Road", "T2", "E")))
        plan["nodes"] += example["nodes"]
        plan["links"] += example["links"]
        plan["prefabs"].update(example["prefabs"])
        result = city_plan.validate(plan, self.built())
        self.assertEqual(result["errors"], [])
        self.assertEqual(self.seen(plan), {})
        steps = [(s["source"], s["route"], s["params"].get("e1"), s["params"].get("e2")) for s in city_plan.phase_steps(plan, 1) if s["route"]]
        high = example["nodes"][1]["elev"]
        self.assertEqual(steps[-3:], [(link["id"], "/build/road/connect", *ends) for link, ends in zip([example["links"][n] for n in (1, 0, 2)], ((high, high), (0, high), (high, 0)))])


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


class BuiltTests(Base):
    def test_ramp_the_game_bent_at_the_portal_is_still_ours(self):
        """匝道从 -3 m 降到 -9.5 m，游戏在隧道口多分一节、抬高 3 m：仍认作这一段。正下方贴地的同名老街不能认成高架。"""
        ramp = "Highway Oneway - 2 lanes"
        for name, ends, heights, expected in (("隧道口调坡", (-3, -9.5), (97.4, 97.2, 90.5), True), ("照图建成", (-3, -9.5), (97, 94, 90.5), True),
                                              ("贴地老街", (-3, -9.5), (100, 100, 100), False), ("高架下的老街", (7, 7), (100, 100, 100), False)):
            with self.subTest(name):
                plan = self.plan(nodes={"A": (0, 300, ends[0]), "B": (56, 300, ends[1])}, links=(("V", ramp, "A", "B", {"ramp": True}),))
                plan["prefabs"][ramp] = {"network": {"width": 16, "maxSlope": 0.2, "layers": "Road"}}
                data, spots = self.built(), ((0, 300), (28, 300), (56, 300))
                roads = [{**edge(200 + i, ramp, spots[i], spots[i + 1], 0), "start": {"x": spots[i][0], "y": heights[i], "z": 300},
                          "end": {"x": spots[i + 1][0], "y": heights[i + 1], "z": 300}} for i in (0, 1)]
                pieces = [p for p in city_plan._base_network(plan)[0] if p.source == "V"]
                found = city_plan._built(pieces, "road", roads, city_plan._usable_terrain(data))
                self.assertEqual(found, {0: {0, 1}} if expected else {})

    def test_half_built_viaduct_over_an_old_street_is_not_done(self):
        """坡地上高度误差放得宽：前一多半按图建成、其余是正下方同名老街的，不能算整段建成。"""
        plan = self.plan(nodes={"A": (0, 300, 9), "B": (160, 300, 9)}, links=(("V", "Small Road", "A", "B"),))
        pieces = [p for p in city_plan._base_network(plan)[0] if p.source == "V"]
        for y, expected in ((109, {0: {0, 1}}), (100, {})):
            roads = [edge(200, "Small Road", (0, 300), (100, 300), 109), edge(201, "Small Road", (100, 300), (160, 300), y)]
            with self.subTest(y=y), mock.patch.object(city_plan, "_relief", return_value=6.0):
                self.assertEqual(city_plan._built(pieces, "road", roads, city_plan._usable_terrain(self.built())), expected)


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

    def test_ruin_above_a_tunnel_in_a_valley(self):
        # 轨道从 -20 升到 0，z=200 处写的标高约 -13；谷深 40 m 时那里实际已经露头。
        plan = self.plan(nodes={"A": (100, 0, -20), "B": (100, 600, 0)}, links=(("T", SUBWAY, "A", "B", {"net": "track"}),))
        for name, deep, expected in (("平地", 0, None), ("山谷", 40, "errors")):
            with self.subTest(name):
                data = base.snapshot(height=lambda x, z: 100 - deep * math.exp(-((z - 200) / 60) ** 2))
                data["buildings"] = self.built(("RuinsOldMill01", "service/other", 100, 200, 24, 24))["buildings"]
                self.assertEqual(level(city_plan.validate(plan, data), "RUINS_OVERLAP"), expected)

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
        for name in ("city_plan", "plan_completeness", "plan_clearance", "plan_footpath", "plan_tram"):
            source = Path(base.SCRIPTS, f"{name}.py").read_text(encoding="utf-8")
            used |= set(re.findall(r'report\.warn\(\s*"([A-Z_]+)"', source))
        self.assertEqual(used - set(plan_review.FIRST) - set(plan_review.IF_CRITICAL) - plan_review.LATER, set())
        self.assertFalse(set(plan_review.FIRST) & plan_review.LATER)


if __name__ == "__main__":
    unittest.main()
