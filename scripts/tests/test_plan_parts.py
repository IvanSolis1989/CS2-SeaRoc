"""总规分块：归属、撞车、开工、指纹、节点、zone_fill 避让和问题分发。"""
from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent_runs  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import plan_parts as pp  # noqa: E402
import plan_site  # noqa: E402
from test_city_plan import sample, snapshot  # noqa: E402

SCHOOL = {"id": "F1", "phase": 1, "service": "education", "place": "free", "prefab": "ElementarySchool01",
          "x": 240.0, "z": 72.0, "rotation": 180}
HOUSE = {"prefab": "EU_ResidentialLow01_L1_2x2", "kind": "residential", "position": {"x": 100.0, "z": 40.0},
         "facingDegrees": 0, "lotMeters": {"width": 16, "depth": 16}}
FILL = {"id": "R", "phase": 2, "zone": "EU Residential Low", "density": "low", "rect": [0, -80, 480, 160]}


class PlanPartsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        home = mock.patch.object(Path, "home", return_value=self.root / "home")  # merge 认派单时不翻本机真记录
        home.start()
        self.addCleanup(home.stop)
        self.path = self.root / "plans" / "p.json"
        self.path.parent.mkdir()
        example = sample()
        node = lambda i, x, z: {"id": i, "x": x, "z": z}
        link = lambda i, phase, net, prefab, a, b: {"id": i, "phase": phase, "net": net, "prefab": prefab, "from": a, "to": b}
        self.plan = {**{k: example[k] for k in ("schema_version", "save_id", "synthetic", "run_id", "revision", "prefabs")},
                     "proposal_id": "p", "phases": [{"no": 1}, {"no": 2}],
                     "nodes": [node("N1", 0, 0), node("N2", 480, 0), node("N3", 0, 320), node("N4", 480, 320), node("N5", 800, 0)],
                     "links": [link("L1", 1, "road", "Large Road", "N1", "N2"), link("L2", 2, "road", "Small Road", "N3", "N4"),
                               link("T1", 2, "track", "Twoway Subway Track", "N2", "N5")],
                     "grids": [], "facilities": [dict(SCHOOL)], "transit": [], "districts": [],
                     "zones": [{"id": "Z1", "phase": 1, "zone": "EU Residential Low", "density": "low", "rect": [320, 16, 400, 64]}],
                     "reserves": [{"id": "G1", "kind": "green", "polygon": [[0, -80], [80, -80], [80, -16], [0, -16]]}]}
        self.plan["prefabs"]["Twoway Subway Track"] = {"network": {"width": 8, "maxSlope": 0.08}}
        self.snapshot = {**snapshot(depth=lambda x, z: 5.0 if x > 440 else 0.0), "buildings": {"buildings": [HOUSE]}}

    def part(self, **body) -> dict:
        return {"base_sha256": city_plan.plan_sha256(self.plan), **body}

    def refused(self, **parts) -> str:
        parts = {name.replace("_", "-") + "-agent": body for name, body in parts.items()}
        return "\n".join(r["message"] for r in pp.assemble(self.plan, parts, self.path, self.snapshot)[3])

    def write_order(self, phase: int, steps: list[dict], orphaned: list[dict] | None = None) -> None:
        folder = self.root / "work-orders"
        folder.mkdir(exist_ok=True)
        wo_id = f"p-p{phase}"
        order = {"wo_id": wo_id, "proposal_id": "p", "phase": phase, "save_id": self.plan["save_id"],
                 "synthetic": self.plan["synthetic"], "plan_sha256": city_plan.plan_sha256(self.plan),
                 "steps": steps, "orphaned": orphaned or []}
        (folder / f"{wo_id}.json").write_text(json.dumps(order), encoding="utf-8")

    def start_phase_one(self) -> None:
        self.write_order(1, [{"source": "L1", "route": "/build/road/connect", "state": "ok"}])

    def test_roadworks_and_upgrades_belong_to_the_road_bureau(self):
        work = {"id": "RW1", "phase": 2, "action": "demolish",
                "segments": [{"prefab": "Small Road", "from": [0, 0], "to": [100, 0]}]}
        upgrade = {"id": "UP1", "phase": 2, "upgrades": ["trees"], "segments": work["segments"]}
        add = self.part(set={"roadworks": [work], "upgrades": [upgrade]})
        self.assertEqual(self.refused(road_network=add), "")
        refused = self.refused(traffic_control=add)
        self.assertIn("RW1 归 road-network-agent", refused)
        self.assertIn("UP1 归 road-network-agent", refused)

    def test_air_water_freight_lines_and_dezones_have_their_own_bureaus(self):
        lines = [{"id": "RT1", "type": "airplane", "stops": []}, {"id": "RT2", "type": "ferry", "stops": []},
                 {"id": "RT3", "type": "train", "cargo": True, "stops": []}, {"id": "RT4", "type": "train", "stops": []}]
        self.assertEqual([pp.owner("transit", item) for item in lines], [pp.AVIATION, pp.AVIATION, pp.FREIGHT, pp.TRANSIT])
        self.assertEqual(pp.owner("dezones", {"id": "DZ1"}), pp.LANDUSE)
        self.assertEqual(pp.owner("terrains", {"id": "T1"}), pp.ECO)
        self.assertEqual([pp.owner("upgrades", {"upgrades": names}) for names in (["trees"], ["tram", "busLane"])], [pp.ROAD, pp.TRANSIT])

    def test_zone_fill_lays_over_houses_the_dezone_removes(self):
        at = HOUSE["position"]
        self.plan["dezones"] = [{"id": "DZ1", "phase": 1, "rect": [80, 16, 128, 64], "from": ["EU Residential Low"],
                                 "demolish": [{"prefab": HOUSE["prefab"], "at": [at["x"], at["z"]]}]}]
        summary = pp.fill_zones(self.plan, [{**FILL, "agent": pp.LANDUSE}], self.snapshot)[1]
        self.assertNotIn("现有建筑", summary["R"]["removed_ha"])

    def test_sent_demolition_is_not_reported_back_to_its_bureau(self):
        self.plan["roadworks"] = [{"id": "RW1", "phase": 2, "action": "demolish",
                                   "segments": [{"prefab": "Gravel Road", "from": [0, 640], "to": [100, 640]}]}]
        found = lambda: pp.brief(self.plan, "road-network-agent", self.path, self.snapshot)["problem_counts"]  # noqa: E731
        self.assertIn("error:ROADWORK_NOT_FOUND", found())
        folder = self.root / "work-orders"
        folder.mkdir()
        sent = {"source": "RW1", "state": "ok", "expect": {"kind": "roadwork_demolish"}}
        who = city_plan.identity_of(self.snapshot)
        order = {"save_id": who["save_id"], "synthetic": who["synthetic"], "steps": [sent]}
        (folder / "p-p2.json").write_text(json.dumps(order), encoding="utf-8")
        self.assertNotIn("error:ROADWORK_NOT_FOUND", found())

    def test_junctions_belong_to_traffic_and_widens_to_road(self):
        control = {"id": "J1", "phase": 2, "at": [0, 0], "mode": "nolights"}
        wider = {"id": "W1", "phase": 2, "at": [0, 0], "bearing": 90, "prefab": "Large Road Asymmetric", "length": 96}
        self.assertEqual(self.refused(traffic_control=self.part(set={"junctions": [control]})), "")
        self.assertIn("J1 归 traffic-control-agent", self.refused(road_network=self.part(set={"junctions": [control]})))
        add = self.part(set={"widens": [wider], "prefabs": {"Large Road Asymmetric": {"network": {"width": 32, "maxSlope": 0.1}}}})
        self.assertEqual(self.refused(road_network=add), "")
        self.assertIn("W1 归 road-network-agent", self.refused(traffic_control=add))
        self.start_phase_one()
        self.assertEqual(self.refused(traffic_control=self.part(set={"junctions": [{**control, "phase": 1}]})), "")

    def test_extractions_and_resource_use_belong_to_industry_and_zone_fill_avoids_the_area(self):
        self.plan["prefabs"]["Farm"] = {"building": {"lotMeters": {"width": 16, "depth": 16}}}
        dug = {"id": "X1", "phase": 2, "type": "agriculture", "variant": "Farm", "link": "L1", "side": "left", "t": 0.5,
               "polygon": [[120, 24], [360, 24], [360, 120], [120, 120]]}
        add = self.part(set={"extractions": [dug], "resource_use": [{"id": "RU1", "type": "oil", "use": "none", "reason": "在海里"}]})
        self.assertEqual(self.refused(industry_resources=add), "")
        self.assertIn("X1 归 industry-resources-agent", self.refused(landuse_housing=add))
        self.plan["extractions"] = [dug]
        merged, _, fills, _ = pp.assemble(self.plan, {"landuse-housing-agent": self.part(zone_fill=[dict(FILL)])},
                                          self.path, self.snapshot)
        self.assertGreater(fills["R"]["removed_ha"]["开采区"], 0.5)  # 同一片里的学校和道路先扣掉了
        for zone in (z for z in merged["zones"] if z["id"].startswith("R-")):
            x0, z0, x1, z1 = zone["rect"]
            self.assertFalse(x0 < 360 and x1 > 120 and z0 < 120 and z1 > 24, zone)
        result = {"errors": [], "warnings": [{"code": "RESOURCE_USE_MISSING", "ids": [], "phase": None, "message": "m",
                                              "field": "resource_use"}]}
        self.assertEqual(list(pp.distribute(self.plan, result)), ["industry-resources-agent"])

    def test_only_the_owner_may_edit(self):
        zone = {"set": {"zones": [{**self.plan["zones"][0], "rect": [320, 16, 408, 64]}]}}
        self.assertEqual(self.refused(landuse_housing=self.part(**zone)), "")
        self.assertIn("road-network-agent：Z1 归 landuse-housing-agent", self.refused(road_network=self.part(**zone)))
        odd = {"set": {"facilities": [{**SCHOOL, "id": "F9", "service": "mystery"}]}}
        self.assertIn("service=mystery", self.refused(public_services=self.part(**odd)))
        self.assertIn("归主控", self.refused(road_network=self.part(set={"phases": []})))
        cargo = {**SCHOOL, "service": "train_station", "prefab": "CargoTrainTerminal01"}
        self.assertEqual(pp.owner("facilities", cargo), "freight-logistics-agent")
        for kind, item, agent in (("settings", {"kind": "budget"}, pp.ECONOMY), ("settings", {"kind": "policy"}, pp.URBAN),
                                  ("removals", {"kind": "line"}, pp.TRANSIT), ("removals", {"kind": "district"}, pp.URBAN),
                                  ("tiles", {}, pp.LANDUSE), ("removals", {"kind": "road"}, None)):
            self.assertEqual(pp.owner(kind, item), agent, kind)

    def test_two_agents_may_not_touch_the_same_item(self):
        def add(link_id, net, prefab):
            return self.part(set={"nodes": [{"id": "N9", "x": 800, "z": 320}],
                                  "links": [{"id": link_id, "phase": 2, "net": net, "prefab": prefab, "from": "N4", "to": "N9"}]})
        text = self.refused(road_network=add("L9", "road", "Small Road"), transit_rail=add("T9", "track", "Twoway Subway Track"))
        self.assertIn("road-network-agent、transit-rail-agent：N9 被两个局同时动", text)

    def test_existing_items_in_started_phase_are_still_protected(self):
        self.start_phase_one()
        self.assertTrue(pp.consultation.started(self.plan, 1, self.path))
        first = self.plan["links"][0]
        for body in ({"set": {"links": [{**first, "prefab": "Medium Road"}]}}, {"remove": {"links": ["L1"]}}):
            self.assertIn("第 1 期", self.refused(road_network=self.part(**body)))
        later = {"set": {"links": [{**self.plan["links"][1], "prefab": "Medium Road"}]}}
        self.assertEqual(self.refused(road_network=self.part(**later)), "")
        for phase in (1.0, True, "1"):
            moved = {"set": {"links": [{**self.plan["links"][1], "phase": phase}]}}
            self.assertIn("不是整数", self.refused(road_network=self.part(**moved)), repr(phase))

    def test_independent_item_appended_to_started_phase_requires_its_own_approval(self):
        self.start_phase_one()
        original = json.dumps(self.plan)
        self.path.write_text(original, encoding="utf-8")
        old_approval = city_plan.approve(self.plan, [1], "市长", "旧期批准")
        approval_path = self.path.with_suffix(".approval.json")
        approval_path.write_text(json.dumps(old_approval), encoding="utf-8")
        part_dir = self.path.parent / "p.parts"
        part_dir.mkdir()
        part_path = part_dir / f"{pp.LANDUSE}.json"
        added = {**self.plan["zones"][0], "id": "Z2", "rect": [400, -64, 432, -16]}
        part_path.write_text(json.dumps({"agent": pp.LANDUSE, **self.part(set={"zones": [added]})}), encoding="utf-8")

        self.assertTrue(pp.check(self.plan, part_path, self.path, self.snapshot, [1])["ok"])
        output = self.path.with_name("p-new.json")
        result = pp.merge(self.plan, self.path, self.snapshot, output)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertEqual(json.loads(approval_path.read_text(encoding="utf-8")), old_approval)
        new = city_plan.load_plan(output)
        self.assertEqual(new, {**self.plan, "zones": [*self.plan["zones"], added]})
        self.assertIn("APPROVAL_STALE", city_plan.check_approval(new, old_approval, 1))

    def test_started_phase_zone_fill_does_not_reuse_a_previously_sent_id(self):
        self.start_phase_one()
        parts = {pp.LANDUSE: self.part(zone_fill=[{**FILL, "phase": 1}])}
        merged, changes, _, refused = pp.assemble(self.plan, parts, self.path, self.snapshot)
        self.assertEqual(refused, [])
        self.assertEqual(merged["zones"][:1], self.plan["zones"])
        zone_id = next(iter(changes))
        previous = {"source": zone_id, "route": "/build/zone", "state": "pending", "was_sent": True}
        self.write_order(1, [{"source": "L1", "route": "/build/road/connect", "state": "ok"}], orphaned=[previous])
        self.assertIn("工单已经发出过", self.refused(landuse_housing=parts[pp.LANDUSE]))
        self.assertIn("发出过", self.refused(landuse_housing=self.part(set={
            "zones": [{**self.plan["zones"][0], "id": zone_id}]})))

    def test_started_phase_append_reports_conflict_with_an_existing_approved_link(self):
        self.start_phase_one()
        folder = self.path.parent / "p.parts"
        folder.mkdir()
        part_path = folder / f"{pp.ROAD}.json"
        duplicate = {**self.plan["links"][0], "id": "L8", "prefab": "Small Road"}
        part_path.write_text(json.dumps({"agent": pp.ROAD, **self.part(set={"links": [duplicate]})}), encoding="utf-8")

        result = pp.check(self.plan, part_path, self.path, self.snapshot, [1])
        self.assertIn(("error", "COVERED_BY_ROAD", {"L8", "L1"}),
                      [(row["level"], row["code"], set(row["ids"])) for row in result["problems"]])

    def test_sent_steps_are_frozen_even_if_the_phase_reads_as_not_started(self):
        folder = self.root / "work-orders"
        folder.mkdir()
        step = lambda source, state: {"source": source, "route": "/build/road/connect", "state": state}
        # 旧工单缺期次身份，consultation.started 认不出第 2 期开过工；已发送条目仍不可改。
        order = {"steps": [step("L2", "ok"), step("GONE1", "ok"), step("GONE2", "ok"), step("T1", "pending")]}
        (folder / "p-p2.json").write_text(json.dumps(order), encoding="utf-8")
        self.assertFalse(pp.consultation.started(self.plan, 2, self.path))
        second = self.plan["links"][1]
        for body in ({"set": {"links": [{**second, "prefab": "Medium Road"}]}}, {"remove": {"links": ["L2"]}}):
            self.assertIn("发出过", self.refused(road_network=self.part(**body)))
        move = {"set": {"nodes": [{"id": "N4", "x": 488, "z": 320}]}}
        self.assertIn("已开工", self.refused(road_network=self.part(**move)))
        self.assertEqual(self.refused(transit_rail=self.part(remove={"links": ["T1"]})), "")  # 还没发出的照常能改

    def test_items_that_failed_to_build_can_be_fixed_in_a_started_phase(self):
        """建不成的条目由对应的局改了再建；同一期里建成的照样冻结。"""
        first = {**self.plan["links"][0], "prefab": "Medium Road"}
        for state, status, allowed in (("failed", None, True), ("failed", 409, True), ("pending", None, True),
                                       ("failed", 200, False), ("unknown", None, False), ("ok", 200, False)):
            with self.subTest(state=state, status=status):
                steps = [{"source": "Z1", "route": "/build/zone", "state": "ok"},
                         {"source": "L1", "route": "/build/road/connect", "state": state, "result": {"response": {"status": status}}}]
                self.write_order(1, steps)
                text = self.refused(road_network=self.part(set={"links": [first]}))
                self.assertEqual(text == "", allowed, text)
                self.assertIn("第 1 期", self.refused(landuse_housing=self.part(remove={"zones": ["Z1"]})))

    def test_prefab_type_must_match_net(self):
        self.plan["prefabs"]["Large Road"]["type"] = "RoadPrefab"
        self.plan["prefabs"]["Twoway Subway Track"]["type"] = "TrackPrefab"

        def add(net, prefab):
            link = {"id": "PX", "phase": 2, "net": net, "prefab": prefab, "from": "N1", "to": "N3"}
            return self.part(set={"links": [link]})
        self.assertIn("net 只能是 road", self.refused(active_parking=add("path", "Large Road")))
        self.assertIn("net 只能是 track", self.refused(road_network=add("road", "Twoway Subway Track")))
        self.assertEqual(self.refused(road_network=add("road", "Large Road")), "")
        self.assertEqual(self.refused(transit_rail=add("track", "Twoway Subway Track")), "")
        self.plan["prefabs"]["Medium Seaway"] = {"type": "WaterwayPrefab", "network": {"width": 210.0, "maxSlope": 0.5}}
        self.assertIn("net 只能是 seaway", self.refused(road_network=add("road", "Medium Seaway")))
        self.assertEqual(self.refused(aviation_maritime=add("seaway", "Medium Seaway")), "")

    def test_safety_services_with_suffix(self):
        for service in ("fire", "fire_rescue", "disaster_response", "emergency_shelter"):
            self.assertEqual(pp.owner("facilities", {"service": service, "prefab": "X"}), pp.SAFETY, service)

    def test_format_errors_blame_whoever_moved_the_referenced_node(self):
        self.plan["links"][1].update(controls=[[120.0, 520.0], [360.0, 520.0]], splits=[0.25, 0.5, 0.75])
        self.assertEqual(city_plan._format_errors(self.plan), [])
        _, _, _, refused = pp.assemble(self.plan, {
            pp.ROAD: self.part(set={"nodes": [{"id": "N4", "x": 480, "z": -200}]}),
            pp.PUBLIC: self.part(set={"facilities": [{**SCHOOL, "id": "F9", "x": 320.0}]})}, self.path, self.snapshot)
        self.assertEqual({name for r in refused for name in r["agents"]}, {pp.ROAD}, refused)

    def test_stale_base_is_refused(self):
        self.assertIn("base_sha256", self.refused(road_network={"base_sha256": "0" * 64, "notes": ""}))

    def test_nodes_follow_their_lines(self):
        def move(node_id, x, z):
            return self.part(set={"nodes": [{"id": node_id, "x": x, "z": z}]})
        self.assertEqual(self.refused(road_network=move("N4", 488, 320)), "")
        self.assertIn("transit-rail-agent 的线用着", self.refused(road_network=move("N2", 488, 0)))  # 路和轨道共用
        self.assertIn("没有线用它", self.refused(road_network=move("N7", 0, 640)))
        self.start_phase_one()
        self.assertIn("已开工", self.refused(road_network=move("N1", 8, 0)))

    def test_zone_fill_keeps_clear_and_is_stable(self):
        merged, _, summary, refused = pp.assemble(self.plan, {pp.LANDUSE: self.part(zone_fill=[FILL])}, self.path, self.snapshot)
        self.assertEqual(refused, [])
        rects = [z["rect"] for z in merged["zones"][1:]]
        self.assertTrue(rects)
        half = self.plan["prefabs"]["Large Road"]["network"]["width"] / 2
        roads = city_plan._roads_by_id(self.plan)
        at, axis, wide, deep = city_plan._lot_box(SCHOOL, city_plan._site(self.plan, SCHOOL, roads))
        keep = {"路面": (-8, -half, 488, half), "学校外 8 m": (at[0] - wide - 8, at[1] - deep - 8, at[0] + wide + 8, at[1] + deep + 8),
                "房子": (92, 32, 108, 48), "留白": (0, -80, 80, -16), "已有分区": (320, 16, 400, 64), "水面": (448, -80, 504, 160)}
        for x0, z0, x1, z1 in rects:
            self.assertFalse(any(v % 8 for v in (x0, z0, x1, z1)))
            self.assertGreaterEqual(min(x1 - x0, z1 - z0), 16)
            for name, (a0, b0, a1, b1) in keep.items():
                self.assertFalse(x0 < a1 - 0.5 and x1 > a0 + 0.5 and z0 < b1 - 0.5 and z1 > b0 + 0.5, f"压到{name}")
        self.assertGreater(summary["R"]["ha"], 2.0)
        cover = city_plan._zone_cover(merged, city_plan._network(merged)[0], city_plan._existing_roads(self.snapshot), {})
        self.assertEqual(sum(cover[z["id"]].off_road for z in merged["zones"][1:]), 0)  # 只划路边 48 m 以内
        result = city_plan.validate(merged, self.snapshot)
        found = {e["code"] for e in result["errors"] + result["warnings"] if any(i.startswith("R-") for i in e["ids"])}
        self.assertFalse(found & {"ZONE_OFF_ROAD", "ZONE_OVERLAP", "ZONE_ON_FACILITY", "ZONE_WITHOUT_ROAD", "RESERVE_CONFLICT"}, found)
        again = pp.assemble(copy.deepcopy(self.plan), {pp.LANDUSE: self.part(zone_fill=[FILL])}, self.path, self.snapshot)[0]
        self.assertEqual(again["zones"], merged["zones"])
        # 10% 的坡只许低密。
        hill = {**snapshot(height=lambda x, z: 100 + 0.1 * x), "buildings": {"buildings": []}}
        for density, steep in (("low", False), ("medium", True)):
            entry = {**FILL, "zone": f"EU Residential {density.title()}", "density": density, "agent": pp.LANDUSE}
            self.assertEqual("陡坡" in pp.fill_zones(self.plan, [entry], hill)[1]["R"]["removed_ha"], steep)

    def test_zone_fill_keeps_narrow_reserves_clear(self):
        self.plan["reserves"] = [{"id": "C1", "kind": "corridor", "polygon": [[0, 37], [480, 37], [480, 43], [0, 43]]}]
        rects = [z["rect"] for z, _ in pp.fill_zones(self.plan, [{**FILL, "agent": pp.LANDUSE}], self.snapshot)[0]]
        self.assertTrue(rects)
        self.assertEqual([r for r in rects if r[1] < 42.5 and r[3] > 37.5], [])

    def test_zone_fill_leaves_cells_already_zoned_but_empty(self):
        def boxes(plan, shot):
            zones, summary = pp.fill_zones(plan, [{**FILL, "agent": pp.LANDUSE}], shot)
            return [z["rect"] for z, _ in zones], summary["R"]

        before, summary = boxes(self.plan, self.snapshot)
        self.assertIn("note", summary)  # 快照没存空格位置时照样出框，但要说明没让开
        x0, z0, _, _ = before[0]
        cell = [x0 + 4, z0 + 4, 0]
        shot = {**self.snapshot, "zoned_empty": {"zones": ["EU Residential Medium"], "cells": [cell]}}
        covers = lambda rects: any(a <= cell[0] <= c and b <= cell[1] <= d for a, b, c, d in rects)
        after, summary = boxes(self.plan, shot)
        self.assertEqual((covers(before), covers(after)), (True, False))
        self.assertEqual((summary["removed_ha"]["已划空格"], "note" in summary), (0.01, False))
        dezone = {"id": "D1", "phase": 1, "rect": [x0, z0, x0 + 8, z0 + 8], "from": ["EU Residential Medium"]}
        self.assertTrue(covers(boxes({**self.plan, "dezones": [dezone]}, shot)[0]))  # 先退区的地照样划

    def test_zone_fill_from_rezones_only_those_empty_cells(self):
        block = lambda xs, zs: [(x, z) for x in xs for z in zs]
        aligned = block(range(84, 125, 8), range(20, 61, 8))  # 中间压着 HOUSE
        shifted = block(range(200, 225, 8), range(24, 41, 8))  # 另一套网格：格心 0 mod 8
        zoned = block(range(324, 341, 8), (20, 28))  # 方案里的低密框 Z1 内
        medium, slanted = (124, 60), (262, 24)
        low = [c for c in aligned if c != medium] + shifted + zoned + [slanted]
        shot = {**self.snapshot, "zoned_empty": {"zones": ["EU Residential Low", "EU Residential Medium"],
                                                 "cells": [[*c, 0] for c in low] + [[*medium, 1]]}}
        entry = {**FILL, "zone": "EU Residential Medium", "density": "medium", "from": "EU Residential Low"}
        merged, _, summary, refused = pp.assemble(self.plan, {pp.LANDUSE: self.part(zone_fill=[entry])}, self.path, shot)
        self.assertEqual(refused, [])
        boxes = [z["rect"] for z in merged["zones"][1:]]
        covered = [(x, z) for x0, z0, x1, z1 in boxes
                   for x in range(int(x0) + 4, int(x1), 8) for z in range(int(z0) + 4, int(z1), 8)]
        self.assertEqual(set(covered) - set(low), set())  # 框由整格拼满，一格别的地都没划
        self.assertEqual(set(shifted + zoned) - set(covered), set())
        self.assertNotIn(medium, covered)
        self.assertNotIn(slanted, covered)
        for x0, z0, x1, z1 in boxes:
            self.assertFalse(x0 < 107.5 and x1 > 92.5 and z0 < 47.5 and z1 > 32.5, "压到房子")
        self.assertEqual({k for k in summary["R"]["removed_ha"]} - {"太碎"}, {"现有建筑", "斜网格", "离路远"})  # 离路远：大路外侧那个校验过不了的小框
        self.assertEqual([e for e in city_plan.validate(merged, shot)["errors"] if any(i.startswith("R-") for i in e["ids"])], [])

    def test_zone_fill_from_needs_the_empty_cells_in_the_snapshot(self):
        entry = {**FILL, "from": ["EU Residential Low"]}
        self.assertIn("没有 zoned_empty", self.refused(landuse_housing=self.part(zone_fill=[entry])))
        self.snapshot["zoned_empty"] = {"zones": ["EU Residential Medium"], "cells": []}
        self.assertIn("没有的分区名 EU Residential Low", self.refused(landuse_housing=self.part(zone_fill=[entry])))

    def test_zone_fill_refuses_what_it_cannot_avoid(self):
        unknown = {**SCHOOL, "id": "F5", "phase": 2, "prefab": "SomeNewSchool", "x": 160.0, "z": 40.0}
        parts = {pp.LANDUSE: self.part(zone_fill=[FILL]), pp.PUBLIC: self.part(set={"facilities": [unknown]})}
        merged, _, _, refused = pp.assemble(self.plan, parts, self.path, self.snapshot)
        self.assertEqual([(r["agents"], r["item"]) for r in refused], [([pp.LANDUSE, pp.PUBLIC], "F5")])
        self.assertEqual(len(merged["zones"]), 1)
        del self.plan["prefabs"]["Small Road"]["network"]["width"]
        self.assertIn("L2 缺数据", self.refused(landuse_housing=self.part(zone_fill=[FILL])))

    def test_zone_fill_rect_outside_the_map_is_refused(self):
        for rect in ([0, 0, 1e12, 1e12], [-1e9, 0, 480, 160]):
            self.assertIn("超出地图", self.refused(landuse_housing=self.part(zone_fill=[{**FILL, "rect": rect}])))

    def test_zone_fill_names_both_agents(self):
        other = {**FILL, "id": "I", "zone": "Industrial Manufacturing"}
        parts = {pp.LANDUSE: self.part(zone_fill=[FILL]), pp.INDUSTRY: self.part(zone_fill=[other])}
        _, _, summary, refused = pp.assemble(self.plan, parts, self.path, self.snapshot)
        self.assertEqual(refused, [])
        self.assertEqual(summary["R"]["contested"], [{"agent": pp.INDUSTRY, "id": "I", "takes_first": True}])
        self.assertEqual(summary["I"]["contested"], [{"agent": pp.LANDUSE, "id": "R", "takes_first": False}])
        parts[pp.INDUSTRY] = self.part(zone_fill=[{**other, "id": "R"}])
        refused = pp.assemble(self.plan, parts, self.path, self.snapshot)[3]
        self.assertIn([pp.INDUSTRY, pp.LANDUSE], [r["agents"] for r in refused if "用了两次" in r["message"]])

    def test_problems_reach_reserve_prefab_and_phase_owners(self):
        def found(code, *ids, **extra):
            return {"code": code, "ids": list(ids), "phase": 1, "message": code, **extra}
        out = pp.distribute(self.plan, {"warnings": [found("LOCKED", "ElementarySchool01")], "errors": [
            found("RESERVE", "L1", reserve="G1"), found("POP", "Z1", field="phases[1].population_add_max")]})
        codes = {agent: sorted(row["code"] for row in rows) for agent, rows in out.items()}
        self.assertEqual(codes, {pp.PUBLIC: ["LOCKED"], pp.ROAD: ["RESERVE"], pp.ECO: ["RESERVE"],
                                 pp.LANDUSE: ["POP"], "main": ["POP"]})

    def test_brief_drops_other_prefabs_before_problems(self):
        self.plan["prefabs"].update({f"Other Prefab Number {n:03d}": {} for n in range(200)})
        rows = [{"code": "X", "ids": ["Z1"], "phase": 1, "message": "字" * 100} for _ in range(8)]
        real = city_plan.validate
        self.addCleanup(setattr, city_plan, "validate", real)
        city_plan.validate = lambda *args, **kwargs: {"errors": rows, "warnings": []}
        out = pp.brief(self.plan, pp.LANDUSE, self.path, self.snapshot)
        self.assertEqual((len(out["problems"]), out["omitted_problems"]), (8, 0))
        self.assertGreater(out["prefabs"]["omitted"], 0)
        self.assertLessEqual(pp._size(out), pp.BRIEF_BYTES)

    def test_brief_shows_every_problem_code_with_unstarted_phases_first(self):
        self.start_phase_one()
        rows = [{"code": "OLD", "ids": ["Z1"], "phase": 1, "message": "字" * 200} for _ in range(30)]
        rows += [{"code": f"CODE_{n}", "ids": ["Z1"], "phase": 2, "message": "字" * 200} for n in range(12)]
        real = city_plan.validate
        self.addCleanup(setattr, city_plan, "validate", real)
        city_plan.validate = lambda *args, **kwargs: {"errors": [], "warnings": rows}
        out = pp.brief(self.plan, pp.LANDUSE, self.path, self.snapshot)
        self.assertEqual({row["code"] for row in out["problems"]}, {"OLD", *(f"CODE_{n}" for n in range(12))})
        self.assertEqual(out["problems"][0]["phase"], 2)
        self.assertEqual(out["omitted_problems"], len(rows) - len(out["problems"]))
        self.assertIn("check", out["problems_note"])
        self.assertLessEqual(pp._size(out), pp.BRIEF_BYTES)

    def test_built_items_of_approved_phases_are_frozen_without_work_orders(self):
        self.plan["prefabs"]["Highway"] = {"network": {"width": 32, "maxSlope": 0.08}}
        self.plan["nodes"] += [{"id": "H1", "x": -3000, "z": 0}, {"id": "H2", "x": -1000, "z": 0}]
        self.plan["links"].append({"id": "H", "phase": 1, "net": "road", "prefab": "Highway", "from": "H1", "to": "H2"})
        drop = {"road": {"remove": {"links": ["H"]}}}
        self.assertEqual(self.refused(road_network=self.part(**drop["road"])), "")  # 没批过的分期照常改
        (self.path.parent / "p.approval.json").write_text(json.dumps({"phases": [1]}), encoding="utf-8")
        self.assertIn("H 在快照里已经建成", self.refused(road_network=self.part(**drop["road"])))
        moved = {"id": "H1", "x": -3000, "z": 40}
        self.assertIn("已开工道路", self.refused(road_network=self.part(set={"nodes": [moved]})))
        self.assertEqual(self.refused(road_network=self.part(remove={"links": ["L1"]})), "")  # 快照里没有的照常删

    def test_merge_output_is_readable_in_pieces_and_brief_gives_entries_by_id(self):
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        folder = self.path.parent / "p.parts"
        folder.mkdir()
        later = {**self.plan["links"][1], "prefab": "Medium Road"}
        (folder / f"{pp.ROAD}.json").write_text(json.dumps({"agent": pp.ROAD, **self.part(set={"links": [later]})}), encoding="utf-8")
        out = self.path.parent / "new.json"
        for _ in range(2):  # 问题文件和分块放在一起，不会被当成分块
            result = pp.merge(self.plan, self.path, self.snapshot, out)
            self.assertTrue(result["ok"], result)
        self.assertGreater(len(out.read_text(encoding="utf-8").splitlines()), 50)
        self.assertTrue(result["problems"])
        for name, count in result["problems"].items():
            self.assertEqual(len(json.loads((folder / f"{name}.problems.json").read_text(encoding="utf-8"))), count)
        found = pp.entries(self.plan, pp.ROAD, ["L2", "Z1", "nosuch"])
        self.assertEqual([row["entry"]["id"] for row in found["items"]], ["L2"])
        self.assertEqual([node["id"] for node in found["items"][0]["nodes"]], ["N3", "N4"])
        self.assertEqual(found["missing"], ["Z1", "nosuch"])

    def test_broken_part_is_named(self):
        broken = self.root / f"{pp.ROAD}.json"
        broken.write_text('{"agent": "road-network-agent",}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "BAD_PART: road-network-agent.json"):
            pp.load_part(broken)

    def test_problems_go_to_their_owners(self):
        def found(code, *ids):
            return {"code": code, "ids": list(ids), "phase": 1, "message": code}
        out = pp.distribute(self.plan, {"errors": [found("BOTH", "Z1", "F1"), found("PIECE", "L1#2")],
                                        "warnings": [found("NODE", "N5"), found("NOBODY", "X404")]})
        codes = {agent: [row["code"] for row in rows] for agent, rows in out.items()}
        self.assertEqual(codes, {pp.LANDUSE: ["BOTH"], pp.PUBLIC: ["BOTH"], pp.ROAD: ["PIECE"], pp.TRANSIT: ["NODE"],
                                 "main": ["NOBODY"]})

    def test_merge_writes_only_clean_results_beside_the_approved_original(self):
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        approval = {"plan_sha256": city_plan.plan_sha256(self.plan)}
        (self.path.parent / "p.approval.json").write_text(json.dumps(approval), encoding="utf-8")
        folder = self.path.parent / "p.parts"
        folder.mkdir()
        out = self.path.parent / "new.json"

        def submit(body):
            (folder / f"{pp.ROAD}.json").write_text(json.dumps({"agent": pp.ROAD, **body}), encoding="utf-8")

        later = {**self.plan["links"][1], "prefab": "Medium Road"}
        submit(self.part(set={"links": [{**later, "to": "N404"}]}))
        result = pp.merge(self.plan, self.path, self.snapshot, out)
        self.assertIn("N404", result["rejected"][0]["message"])
        self.assertFalse(out.exists())
        submit(self.part(set={"links": [later]}))
        with self.assertRaisesRegex(ValueError, "OUT_IS_APPROVED"):
            pp.merge(self.plan, self.path, self.snapshot, self.path)
        for name in ("p.approval.json", f"p.parts/{pp.ROAD}.json"):
            kept = (self.path.parent / name).read_bytes()
            with self.assertRaisesRegex(ValueError, "OUT_NOT_PLAN"):
                pp.merge(self.plan, self.path, self.snapshot, self.path.parent / name)
            self.assertEqual((self.path.parent / name).read_bytes(), kept)
        result = pp.merge(self.plan, self.path, self.snapshot, out)
        self.assertEqual(result["changes"], {pp.ROAD: {"replaced": 1}})
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["links"][1]["prefab"], "Medium Road")


    def dispatch(self, agent_id: str, *calls: tuple[str, dict], role: str = pp.ROAD, age: float = 0) -> None:
        folder = self.root / "home/.claude/projects/proj/sid/subagents"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"message": {"content": [block]}} for n, (name, asked) in enumerate(calls)
                for block in ({"type": "tool_use", "id": f"t{n}", "name": name, "input": asked},
                              {"type": "tool_result", "tool_use_id": f"t{n}", "content": "ok"})]
        file = folder / f"agent-{agent_id}.jsonl"
        file.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps({"agentType": role}), encoding="utf-8")
        at = file.stat().st_mtime - age
        os.utime(file, (at, at))

    def submit(self, **body) -> None:
        folder = self.path.parent / "p.parts"
        folder.mkdir(exist_ok=True)
        (folder / f"{pp.ROAD}.json").write_text(json.dumps({"agent": pp.ROAD, **self.part(**body)}), encoding="utf-8")

    def merge(self, **options) -> dict:
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        result = pp.merge(self.plan, self.path, self.snapshot, self.path.parent / "new.json", **options)
        self.assertTrue(result["ok"], result)
        return result

    def test_merge_records_which_dispatch_wrote_each_part(self):
        later = {**self.plan["links"][1], "prefab": "Medium Road"}
        self.submit(set={"links": [later]})
        mine = f"D:\\repo\\logs\\plans\\p.parts\\{pp.ROAD}.json"
        check = ("Bash", {"command": f"nice -n 19 python scripts/plan_parts.py check --plan p.json --part logs/plans/p.parts/{pp.ROAD}.json"})
        self.dispatch("writer", ("Write", {"file_path": mine, "content": "{}"}), age=10)
        self.dispatch("checker", check)
        self.dispatch("reader", ("Read", {"file_path": mine}))
        self.dispatch("note", ("Write", {"file_path": mine.replace(".json", ".md"), "content": f"见 p.parts/{pp.ROAD}.json"}))
        self.dispatch("other", ("Write", {"file_path": mine, "content": "{}"}), role=pp.TRAFFIC)
        result = self.merge()
        self.assertEqual(result["agent_ids"], {pp.ROAD: "writer"})  # 写过的优先于只跑过 check 的
        [row] = consultation.merge_log(self.plan, self.path)
        self.assertEqual((row["agent"], row["agent_id"], row["phases"], row["set"]), (pp.ROAD, "writer", [2], ["L2"]))
        self.assertNotEqual(*row["phase_sha256"]["2"])
        self.assertNotEqual(row["base_sha256"], row["plan_sha256"])
        codex = "*** Begin Patch\n*** Update File: logs/plans/p.parts/x.json\n+{}"
        self.assertEqual([agent_runs._touched(codex, "p.parts/x.json"), agent_runs._touched(check[1]["command"], f"p.parts/{pp.ROAD}.json"),
                          agent_runs._touched(codex, "p.parts/y.json")], [2, 1, 0])

        # 追加不覆盖；分块一字没改沿用上次的编号；改过而认不出的要写明，角色不对整个不写。
        self.merge()
        self.assertEqual([r["agent_id"] for r in consultation.merge_log(self.plan, self.path)], ["writer", "writer"])
        for name in ("writer", "checker"):
            (self.root / f"home/.claude/projects/proj/sid/subagents/agent-{name}.jsonl").unlink()
        self.submit(set={"links": [{**later, "prefab": "Large Road"}]})
        result = self.merge()
        self.assertEqual((result["agent_ids"], result["unmatched"]), ({pp.ROAD: ""}, [pp.ROAD]))
        out = (self.path.parent / "new.json").read_bytes()
        for wrong in ("other", "nosuch"):
            with self.assertRaisesRegex(ValueError, "BAD_AGENT_ID"):
                pp.merge(self.plan, self.path, self.snapshot, self.path.parent / "new.json", {pp.ROAD: wrong})
        self.assertEqual(((self.path.parent / "new.json").read_bytes(), len(consultation.merge_log(self.plan, self.path))), (out, 3))
        self.dispatch("briefed", ("Bash", {"command": f"python scripts/plan_parts.py brief --agent {pp.ROAD} --plan p.json"}))
        for idle in ("reader", "briefed"):  # 只读过、只跑过 brief 的不算做过这份分块
            with self.assertRaisesRegex(ValueError, "没写过也没 check 过"):
                self.merge(agent_ids={pp.ROAD: idle})
        self.dispatch("late", check)
        self.assertEqual(self.merge(agent_ids={pp.ROAD: "late"})["agent_ids"], {pp.ROAD: "late"})

        # 写过分块的旧派单，分块后来被别人改写：不算它编的。和本方案无关的派单写明了也不认。
        self.dispatch("earlier", ("Write", {"file_path": mine, "content": "{}"}), age=6 * 86400)
        self.dispatch("elsewhere", ("Read", {"file_path": "docs/manual/01-highway-and-grid.md"}))
        self.submit(set={"links": [later]})
        (self.root / "home/.claude/projects/proj/sid/subagents/agent-late.jsonl").unlink()
        self.assertEqual(self.merge()["unmatched"], [pp.ROAD])
        with self.assertRaisesRegex(ValueError, "没写过也没 check 过"):
            self.merge(agent_ids={pp.ROAD: "elsewhere"})

    def test_mayor_items_in_a_part_stay_after_the_part_is_replaced(self):
        later = {**self.plan["links"][1], "prefab": "Medium Road"}
        ask = {"text": "第 2 期这条路要市长定改不改", "phases": [2], "state": "等答复", "hold": ["L2"]}
        answer = {"quote": "可以建", "date": "2026-01-01", "release": True}
        for bad in ({**ask, "state": "等等"}, {**ask, "phases": [9]}, {**ask, "hold": ["nosuch"]}, {"phases": [2]},
                    {**ask, **answer, "state": "已答复"}, {**ask, "release": True}, {**ask, "delegation": "p-delegation.md"},
                    {**ask, "state": "不用问", "reason": "不必问"}, {**ask, "state": "已处理"},
                    {"text": "两件事", "phases": [2], "parts": [{"text": "一", **ask, "quote": "可以建"}]},
                    {"text": "两件事", "phases": [2], "parts": [{"text": "一", "state": "等答复", "hold": ["nosuch"]}]}):
            self.submit(set={"links": [later]}, mayor=[bad])
            self.path.write_text(json.dumps(self.plan), encoding="utf-8")
            result = pp.merge(self.plan, self.path, self.snapshot, self.path.parent / "new.json")
            self.assertIn("mayor 第 1 条", result["rejected"][0]["message"], bad)
        self.assertFalse(consultation.record_path(self.plan, self.path).exists())
        self.submit(set={"links": [later]}, mayor=[ask])
        self.assertEqual([self.merge()["mayor_added"], self.merge()["mayor_added"]], [1, 0])

        # 市长答复写在记录里，原样重交不覆盖；下一版分块不带这条，它照样扣着、照样列给市长。
        file = consultation.record_path(self.plan, self.path)
        self.submit(set={"links": [{**later, "prefab": "Large Road"}]})
        self.assertEqual(self.merge()["mayor_added"], 0)
        self.assertEqual(list(consultation.registered_holds(self.plan, self.path)), ["L2"])
        self.assertIn("要市长定改不改", consultation.pending(self.plan, self.path)[0])
        record = json.loads(file.read_text(encoding="utf-8"))
        del record["entries"][0]["conditions"][0]["hold"]
        file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        blocked = consultation.check(self.plan, [2], self.path, home=self.root / "home")["mayor_problems"]
        self.assertIn("补市长原话改成已答复", blocked[0])
        record["entries"][0]["conditions"][0].update(state="已答复", quote="可以改", date="2026-01-01", release=True)
        file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.submit(set={"links": [later]}, mayor=[ask])
        self.assertEqual(self.merge()["mayor_added"], 0)
        self.assertEqual(consultation.check(self.plan, [2], self.path, home=self.root / "home")["mayor_problems"], [])

    def tia_part(self, *items, role: str = pp.TRANSIT, agent_id: str = "", **body) -> dict:
        """交一份带 tia 的分块并合并；给了 agent_id 就留一条写过它的派单记录。"""
        folder = self.path.parent / "p.parts"
        folder.mkdir(exist_ok=True)
        (folder / f"{role}.json").write_text(json.dumps({"agent": role, **self.part(tia=list(items), **body)}), encoding="utf-8")
        if agent_id:
            self.dispatch(agent_id, ("Write", {"file_path": f"logs/plans/p.parts/{role}.json", "content": "{}"}), role=role)
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        return pp.merge(self.plan, self.path, self.snapshot, self.path.parent / "new.json")

    def rulings(self, plan: dict | None = None) -> tuple[dict, dict]:
        plan = plan or self.plan
        return consultation.tia_rulings(plan, self.path, ["S1"])

    def with_station(self) -> dict:
        self.plan["facilities"] += [{"id": name, "phase": 2, "service": "subway_station", "place": "roadside", "prefab": "SubwayStation01",
                                     "link": "L2", "t": t, "side": "left"} for name, t in (("S2", 0.1), ("S1", 0.5))]
        self.plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 24, "depth": 16}}, "service": {}}
        self.plan["transit"] = [{"id": "M", "phase": 2, "type": "metro", "stops": ["S1", "S2"]}]
        return {"facilities": ["S1"], "result": "NOT_APPLICABLE", "basis": "普通中间站，不带商业和高密分区"}

    def test_a_part_with_only_a_tia_ruling_is_merged_into_the_record(self):
        ruling = self.with_station()
        self.assertIn("还没登记", self.rulings()[1]["S1"])
        result = self.tia_part(ruling)
        self.assertEqual((result["ok"], result["tia_added"], result["unmatched"]), (True, 1, [pp.TRANSIT]), result)
        self.assertEqual(result["plan_sha256"], result["base_sha256"])  # 方案没变，批准照旧有效
        self.assertIn("认不出登记的派单", self.rulings()[1]["S1"])
        result = self.tia_part(ruling, agent_id="judge")
        self.assertEqual((result["tia_added"], "unmatched" in result, result["agent_ids"]), (1, False, {pp.TRANSIT: "judge"}))
        row = json.loads(consultation.record_path(self.plan, self.path).read_text(encoding="utf-8"))["tia"][-1]
        self.assertEqual((row["facility"], row["agent"], row["agent_id"], row["result"]), ("S1", pp.TRANSIT, "judge", "NOT_APPLICABLE"))
        self.assertIn("普通中间站", self.rulings()[0]["S1"])
        self.assertNotIn("tia_added", self.tia_part(ruling))  # 原样重交不重复记
        self.assertEqual(consultation.merge_log(self.plan, self.path), [])  # 没改方案，不算编过这一期

    def test_only_the_owner_rules_on_a_facility_that_needs_one(self):
        ruling = self.with_station()
        for role, item, words in ((pp.ROAD, ruling, f"归 {pp.TRANSIT} 认定，写在这里不算"),
                                  (pp.TRANSIT, {**ruling, "facilities": ["F1"]}, "不在这里认定"),
                                  (pp.TRANSIT, {**ruling, "facilities": ["Z1"]}, "方案里没有"),
                                  (pp.TRANSIT, {**ruling, "facilities": ["S1", "S1"]}, "两次"),
                                  (pp.TRANSIT, {**ruling, "result": "不适用"}, "须有 facilities"), (pp.TRANSIT, {**ruling, "basis": " "}, "须有 facilities")):
            with self.subTest(words=words):
                refused = pp.assemble(self.plan, {role: self.part(agent=role, tia=[item])}, self.path, self.snapshot)[3]
                self.assertIn(words, "\n".join(r["message"] for r in refused))
        # 登记过的编号，后来改成不用认定的设施，也要能改认定，否则一直推迟、解不开。
        who = pp.owner("facilities", next(f for f in self.plan["facilities"] if f["id"] == "F1"))
        consultation.record_path(self.plan, self.path).write_text(json.dumps({"tia": [{"facility": "F1", "result": "APPLICABLE"}]}), encoding="utf-8")
        self.assertEqual(pp.assemble(self.plan, {who: self.part(agent=who, tia=[{**ruling, "facilities": ["F1"]}])}, self.path, self.snapshot)[3], [])
        kinds = {"train_station": ("TrainStation01", pp.TRANSIT), "bus_station": ("BusStation01", pp.TRANSIT), "transport": ("Harbor01", pp.AVIATION),
                 "airport": ("Airport01", pp.AVIATION), "train": ("CargoTrainTerminal01", pp.FREIGHT), "education": ("University01", pp.PUBLIC),
                 "healthcare": ("Hospital01", pp.PUBLIC)}
        self.assertEqual({service: pp.owner("facilities", {"service": service, "prefab": prefab}) for service, (prefab, _) in kinds.items()},
                         {service: who for service, (_, who) in kinds.items()})

    def test_a_ruling_stops_counting_when_the_facility_changes(self):
        ruling = self.with_station()
        self.tia_part(ruling, agent_id="judge")
        station, link = self.plan["facilities"][-1], self.plan["links"][1]

        def ruled(**changes) -> dict:
            plan = copy.deepcopy(self.plan)
            plan["facilities"][-1].update(changes.get("station", {}))
            plan["links"][1].update(changes.get("link", {}))
            plan["nodes"][2].update(changes.get("node", {}))
            return self.rulings(plan)[1]
        self.assertEqual([ruled(), ruled(station={"phase": 1}), ruled(link={"phase": 1})], [{}, {}, {}])  # 只挪期次不算改
        for change in ({"station": {"prefab": "SubwayStation02"}}, {"station": {"t": 0.6}}, {"station": {"side": "right"}},
                       {"station": {"link": "L1"}}, {"link": {"prefab": "Medium Road"}}, {"node": {"z": 330}}):
            with self.subTest(change=change):
                self.assertIn("改过", ruled(**change)["S1"])
        self.assertEqual((station["t"], link["prefab"]), (0.5, "Small Road"))
        # 路网局同一次合并里换了这条路：认定是看着旧路下的，不算。
        self.submit(set={"links": [{**link, "prefab": "Medium Road"}]})
        self.tia_part({**ruling, "basis": "重写一遍"}, agent_id="again")
        self.assertIn("改过", self.rulings(json.loads((self.path.parent / "new.json").read_text(encoding="utf-8")))[1]["S1"])

        # 轨交局这次自己也挪了站，路还是看着旧的下的结论，同样不算；路没动的照算。
        moved = {"facilities": [{**station, "t": 0.55}]}
        for road, words in ((link, None), ({**link, "prefab": "Medium Road"}, "改过")):
            with self.subTest(road=road["prefab"]):
                self.submit(set={"links": [{**road, "phase": 1}]})
                self.tia_part({**ruling, "basis": f"挪站以后 {road['prefab']}"}, agent_id="moved", set=moved)
                cleared, waiting = self.rulings(json.loads((self.path.parent / "new.json").read_text(encoding="utf-8")))
                self.assertEqual(list(cleared), [] if words else ["S1"], waiting)
                self.assertIn(words or "", waiting.get("S1", ""))

    def test_contradicting_or_foreign_rulings_do_not_count(self):
        ruling = self.with_station()
        self.tia_part(ruling, agent_id="judge")
        file = consultation.record_path(self.plan, self.path)
        [good] = json.loads(file.read_text(encoding="utf-8"))["tia"]
        self.dispatch("roadman", ("Bash", {"command": "x"}), role=pp.ROAD)
        self.dispatch("other", ("Write", {"file_path": f"logs/plans/other.parts/{pp.TRANSIT}.json", "content": "{}"}), role=pp.TRANSIT)
        self.dispatch("reader", ("Read", {"file_path": f"logs/plans/p.parts/{pp.TRANSIT}.json"}), role=pp.TRANSIT)
        no = {**good, "result": "APPLICABLE", "basis": "站前要加路口"}
        early, late = "2026-01-01T08:00:00", "2026-01-02T08:00:00"
        for rows, words in (([{**good, "date": early}, {**no, "date": late}], "取得 TIA 回执"),
                            ([{**no, "date": early}, {**good, "date": late}], None),
                            ([{**good, "date": late}, {**no, "date": late}], "矛盾"), ([good, {**no, "date": "前天"}], "矛盾"),
                            ([{**good, "agent": pp.ROAD, "agent_id": "roadman"}], "不是对口局"),
                            ([{**good, "agent_id": "roadman"}], "实际派的是"), ([{**good, "agent_id": "nosuch"}], "找不到记录"),
                            ([{**good, "agent_id": "other"}], "没写过也没 check 过"), ([{**good, "agent_id": "reader"}], "没写过也没 check 过")):
            with self.subTest(words=words):
                file.write_text(json.dumps({"tia": rows}), encoding="utf-8")
                cleared, waiting = self.rulings()
                self.assertEqual(list(cleared), [] if words else ["S1"])
                self.assertIn(words or "", waiting.get("S1", ""))

    def test_a_refused_merge_records_no_mayor_items_and_a_vanished_hold_is_named(self):
        road = {"id": "L9", "phase": 2, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N2"}
        ask = {"text": "新路要市长定", "phases": [2], "state": "等答复", "hold": ["L9"]}
        later = {"text": "到第 2 期再问桥的样式", "phases": [1], "state": "未到时候", "until": 2}
        self.submit(set={"links": [road]}, mayor=[ask])
        other = self.path.parent / "p.parts" / f"{pp.TRAFFIC}.json"
        other.write_text(json.dumps({"agent": pp.TRAFFIC, **self.part(remove={"links": ["nosuch"]}, mayor=[later])}), encoding="utf-8")
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        result = pp.merge(self.plan, self.path, self.snapshot, self.path.parent / "new.json")
        self.assertEqual((result["ok"], "mayor_added" in result), (False, False), result)  # 被拒的合并一条也不记
        for word in ("还没记下", "新路要市长定", "到第 2 期再问桥的样式", "合并成功时再记"):
            self.assertIn(word, result["mayor_unrecorded"])
        self.assertFalse(consultation.record_path(self.plan, self.path).exists())
        self.assertEqual(consultation.active_holds(self.plan, self.path, 1, {}), {})

        other.unlink()
        result = self.merge()
        self.assertEqual((result["mayor_added"], result.get("mayor_stale")), (1, None))
        self.plan = json.loads((self.path.parent / "new.json").read_text(encoding="utf-8"))
        self.submit(remove={"links": ["L9"]})
        self.assertIn("L9", self.merge()["mayor_stale"][0])

    def test_brief_names_the_categories_a_bureau_must_answer_and_a_reason_goes_to_its_owner(self):
        brief = pp.brief(self.plan, pp.SAFETY, self.path, self.snapshot)
        self.assertEqual(brief["categories"], {"消防(fire)": "缺", "警务和拘留(police)": "缺", "监狱(prison)": "缺"})
        self.assertIn("category_use", brief["categories_how"])
        self.assertIn("清单不强制", brief["categories_how"])  # 样例不到 100 ha，validate 不查
        with mock.patch.object(pp.consultation, "LARGE_PLAN_HA", 0.0):
            self.assertNotIn("不强制", pp.brief(self.plan, pp.SAFETY, self.path, self.snapshot)["categories_how"])
        note = {"id": "CU-1", "type": "prison", "use": "none", "reason": "本版不建"}
        self.assertEqual(pp.owner("category_use", note), pp.SAFETY)
        self.assertIn("归 public-safety-agent", self.refused(road_network_agent={"set": {"category_use": [note]}}))
        merged, _, _, refused = pp.assemble(self.plan, {pp.SAFETY: self.part(agent=pp.SAFETY, set={"category_use": [note]})},
                                            self.path, self.snapshot)
        self.assertEqual((refused, merged["category_use"]), ([], [note]))
        self.assertEqual(pp.brief(merged, pp.SAFETY, self.path, self.snapshot)["categories"]["监狱(prison)"], "已说明")
        # 点名的线路和走廊的去向字段原样并进总规。
        line = {"id": "M2", "type": "transit", "name": "地铁 2 号线", "use": "hold", "phase": 2}
        lane = {"id": "C9", "kind": "corridor", "polygon": [[0, 900], [40, 900], [40, 940]], "use": "hold", "reason": "等人口"}
        merged, _, _, refused = pp.assemble(self.plan, {
            pp.TRANSIT: self.part(agent=pp.TRANSIT, set={"category_use": [line]}),
            pp.ROAD: self.part(agent=pp.ROAD, set={"reserves": [lane]})}, self.path, self.snapshot)
        self.assertEqual((refused, merged["category_use"], merged["reserves"][-1]), ([], [line], lane))


class SiteBriefTests(unittest.TestCase):
    """brief --box、--jams、--along：规划局不读原始快照也看得到现场。"""

    def setUp(self) -> None:
        def road(index, prefab, a, b):
            spots = {1: (0, 0), 2: (200, 0), 3: (400, 0), 4: (600, 0), 5: (400, -200)}
            end = lambda n: {"x": float(spots[n][0]), "y": 108.0, "z": float(spots[n][1])}
            return {"road": {"index": index, "version": 1}, "prefab": prefab, "startNode": a, "endNode": b, "start": end(a),
                    "end": end(b), "length": 200.0, "flowPercent": 25.0, "volume": 90.0}

        main, ramp = "Highway Oneway - 2 lanes", "Highway Oneway - 1 lane"
        self.snapshot = {**snapshot(depth=lambda x, z: 0.0), "road_graph": {"junctions": [], "roads": [
            road(1, main, 1, 2), road(2, main, 2, 3), road(3, main, 3, 4), road(4, ramp, 3, 5)]}}
        self.snapshot["buildings"] = {"buildings": [
            HOUSE, {**HOUSE, "prefab": "Hospital01", "kind": "service/healthcare", "position": {"x": 250.0, "z": 60.0}}]}
        self.snapshot["vehicles"] = {"queueHeads": [
            {"location": {"prefab": main, "position": {"x": x, "z": 0.0}, "trafficLights": False}, "vehiclesQueued": n,
             "headWaitingFor": {"Continuing": 1}, "headVehicleTypes": {"deliveryTruck": 1}} for x, n in ((3000.0, 9), (390.0, 5), (210.0, 40))]}

    def test_box_tells_where_each_highway_node_leads_and_what_stands_there(self):
        seen = plan_site.site(self.snapshot, [100, -300, 700, 100])
        node = next(row for row in seen["高速节点"] if "(200,0)" in row.split(" ")[0])
        self.assertIn("中间点，路面高 108 离地 8", node)
        self.assertIn("往前 朝 90° 2 道 200 m 到分流口(400,0)", node)
        self.assertIn("来自 朝 90° 2 道 200 m 到断头(0,0)", node)
        fork = next(row for row in seen["高速节点"] if "(400,0) 分流口" in row)
        self.assertIn("往前 朝 90° 2 道 200 m 到断头(600,0)；往前 朝 180° 1 道 200 m 到断头(400,-200)", fork)
        self.assertTrue(any("Hospital01" in row for row in seen["设施和地标（要让开）"]))
        self.assertFalse(any("EU_Residential" in row for row in seen["设施和地标（要让开）"]), "自长楼不算要让开的设施")
        self.assertEqual(2, len(seen["排队"]))
        inside_the_lot = plan_site.site(self.snapshot, [246, 58, 254, 62])
        self.assertIn("Hospital01", str(inside_the_lot.get("设施和地标（要让开）")), "框落在占地里面也要列出来")

    def test_a_ramp_onto_a_two_way_highway_leads_both_ways_and_stops_at_a_street_or_the_map_edge(self):
        graph = self.snapshot["road_graph"]
        spots = {6: (600, 400), 7: (600, -400), 8: (1000, 400)}
        end = lambda n: {"x": float(spots[n][0]), "y": 108.0, "z": float(spots[n][1])}
        middle = graph["roads"][2]["end"]  # 单行主线的终点 (600,0) 接到双向高速上
        extra = {"length": 400.0, "flowPercent": 90.0, "volume": 10.0}
        graph["roads"] += [
            {**extra, "road": {"index": 5, "version": 1}, "prefab": "Highway Twoway - 2 lanes", "startNode": 6, "endNode": 4, "start": end(6), "end": middle},
            {**extra, "road": {"index": 6, "version": 1}, "prefab": "Highway Twoway - 2 lanes", "startNode": 4, "endNode": 7, "start": middle, "end": end(7)},
            {**extra, "road": {"index": 7, "version": 1}, "prefab": "Medium Road", "startNode": 6, "endNode": 8, "start": end(6), "end": end(8)}]
        graph["junctions"] = [{"node": {"index": 7, "version": 1}, "position": end(7), "outsideConnection": True}]
        seen = plan_site.site(self.snapshot, [100, -500, 700, 500])["高速节点"]
        joint = next(row for row in seen if "(600,0) " in row)
        self.assertIn("往前 朝 0° 1 道 400 m 到接地面路(600,400)", joint)
        self.assertIn("往前 朝 180° 1 道 400 m 到通城外(600,-400)", joint)
        self.assertTrue(any("(600,-400) 通城外" in row for row in seen))
        listed = plan_site.highways(self.snapshot)["高速口子"]
        self.assertFalse(any("中间点" in row for row in listed))
        self.assertTrue(any("(400,0) 分流口" in row for row in listed))

    def test_every_page_fits_and_no_row_is_lost(self):
        whole = plan_site.site(self.snapshot, [100, -300, 700, 100])
        with mock.patch.object(plan_site, "PAGE_BYTES", 1200):
            first = plan_site.site(self.snapshot, [100, -300, 700, 100])
            pages = [plan_site.site(self.snapshot, [100, -300, 700, 100], no) for no in range(1, int(first["page"].split("/")[1]) + 1)]
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertLessEqual(len(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), 1200)
        rows = lambda page: [row for value in page.values() if isinstance(value, list) for row in value if isinstance(row, str)]
        self.assertEqual(rows(whole), [row for page in pages for row in rows(page)])

    def test_jams_group_nearby_heads_and_along_gives_segments_a_roadwork_takes(self):
        found = plan_site.jams(self.snapshot)["排队"]
        self.assertEqual(2, len(found))
        self.assertIn("共 45 辆／2 处", found[0])
        segments = [json.loads(row) for row in plan_site.along(self.snapshot, [0, 0], [400, 0])["segments"]]
        self.assertEqual(city_plan.existing_segments(self.snapshot, (0, 0), (400, 0)), segments)

    def test_brief_refuses_a_snapshot_of_another_city(self):
        with tempfile.TemporaryDirectory() as folder:
            plan, data = Path(folder, "p.json"), Path(folder, "s.json")
            plan.write_text(json.dumps(sample()), encoding="utf-8")
            data.write_text(json.dumps({**self.snapshot, "save_id": "another"}), encoding="utf-8")
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                code = pp.main(["brief", "--plan", str(plan), "--agent", pp.ROAD, "--snapshot", str(data), "--jams"])
        self.assertEqual(2, code)
        self.assertIn("IDENTITY_MISMATCH", out.getvalue())


if __name__ == "__main__":
    unittest.main()
