"""路口通畅核实：影响范围、两种桥的取数，以及取样到 TIA 回执的完整流程。"""
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import audit_city_systems  # noqa: E402
import bridge_guard  # noqa: E402
import junction_review as jr  # noqa: E402

FREE = [100] * 4
SIGNAL = [95, 62, 70, 58]
# 节点编号: (x, z)。地块在 1—2 旁边；3 是空路口，5 是第一个有车的路口，7 在它后面。
POSITIONS = {1: (-100, 0), 2: (100, 0), 3: (200, 0), 4: (200, 100), 5: (300, 0), 6: (300, 100), 7: (400, 0),
             8: (400, 100), 9: (500, 0), 10: (150, 200), 11: (250, 200)}
# (起点, 终点, 交通量)
ROADS = [(1, 2, 0), (2, 3, 0), (3, 4, 0), (3, 5, 0), (5, 6, 120), (5, 7, 120), (7, 8, 120), (7, 9, 120),
         (4, 10, 0), (4, 11, 0)]
SITE = {"x": 0, "z": 0, "radius": 20}


def build_graph(roads=ROADS, base=0, **node_changes):
    """base 平移全部实体编号，模拟重新读档。node_changes 形如 n4={"partOfBuilding": True}。"""
    degree = {n: sum(n in road[:2] for road in ROADS) for n in POSITIONS}
    used = {n for road in roads for n in road[:2]}
    at = {n: {"x": x, "y": 512, "z": z} for n, (x, z) in POSITIONS.items()}
    return {
        "roads": [{"road": {"index": base + 1000 + ROADS.index(road), "version": 1}, "prefab": "Medium Road",
                   "startNode": base + road[0], "endNode": base + road[1], "start": at[road[0]], "end": at[road[1]],
                   "length": round(math.dist(POSITIONS[road[0]], POSITIONS[road[1]])), "partOfBuilding": False,
                   "volume": road[2]} for road in roads],
        "junctions": [{"node": {"index": base + n, "version": 1}, "position": at[n], "roadsConnected": degree[n],
                       "partOfBuilding": n == 4, "outsideConnection": False, "trafficLights": n == 5,
                       "roundabout": False, **node_changes.get(f"n{n}", {})} for n in sorted(used)]}


def build_grid(size):
    """size×size 个空路口的新铺路网，经一条连接路接到有车的公路路口（x = size×100，z = 0）。"""
    at = {(i, j): {"x": i * 100, "y": 512, "z": j * 100} for i in range(size) for j in range(size)}
    at.update({(size, j): {"x": size * 100, "y": 512, "z": j * 100} for j in (-1, 0, 1)})
    links = [(a, b, 120 if a[0] == b[0] == size else 0) for a in at for b in ((a[0] + 1, a[1]), (a[0], a[1] + 1))
             if b in at and (b[0] < size or a[0] == size or a[1] == 0)]
    number = {key: 1 + i for i, key in enumerate(at)}
    return {
        "roads": [{"road": {"index": 1000 + i, "version": 1}, "prefab": "Medium Road", "startNode": number[a],
                   "endNode": number[b], "start": at[a], "end": at[b], "length": 100, "partOfBuilding": False,
                   "volume": volume} for i, (a, b, volume) in enumerate(links)],
        "junctions": [{"node": {"index": number[key], "version": 1}, "position": at[key], "partOfBuilding": False,
                       "roadsConnected": sum(key in link[:2] for link in links), "outsideConnection": False,
                       "trafficLights": False, "roundabout": False} for key in at]}


class FakeBridge:
    """按桥源码的筛选规则应答；请求先过真实的守卫授权。new=False 时忽略 junctions 参数、没有城市事实。"""

    def __init__(self, new=True):
        self.new, self.frame, self.graph = new, 5_000_000, build_graph()
        self.flow, self.jammed, self.locked, self.unreadable, self.queue = SIGNAL, set(), set(), set(), 10.0
        self.step, self.traffic_calls = 0, []

    def __call__(self, method, target, *, role, timeout):
        bridge_guard.authorize_request(method, target, role=role)
        parts = urlsplit(target)
        query = dict(parse_qsl(parts.query))
        reply = getattr(self, parts.path.strip("/").replace("/", "_").replace("-", "_"))(query)
        if reply is None:
            raise bridge_guard.BridgeTransportError("BRIDGE_HTTP_ERROR", "404")
        return {"status": 200, "body": json.dumps(reply)}

    def ping(self, query):
        return {"ok": True, "version": "test"}

    def state(self, query):
        self.frame += self.step
        return {"cityLoaded": True, "isLoading": False,
                "simulation": {"frameIndex": self.frame, "gameDateTime": "2026-01-01"}}

    def _near(self, query):
        def middle(road):
            return [(road["start"][a] + road["end"][a]) / 2 for a in ("x", "z")]
        return [road for road in self.graph["roads"]
                if math.dist(middle(road), (float(query["x"]), float(query["z"]))) <= float(query["radius"])]

    def city_road_graph(self, query):
        roads = self._near(query)
        ends = {road[end] for road in roads for end in ("startNode", "endNode")}
        return {"roadsMatched": len(roads), "roads": roads,
                "junctions": [j for j in self.graph["junctions"] if j["node"]["index"] in ends]}

    def city_vehicles(self, query):
        items = [{"locations": [{"kind": "road", "entity": {"index": i, "version": 1}}]} for i in self.locked]
        return {"deadlocks": {"count": len(items), "items": items}}

    def city_facts(self, query):
        if not self.new:
            return None
        rows = [{"road": road["road"], "queueMeters": self.queue} for road in self.graph["roads"]]
        return {"sections": {"traffic": {"ok": True, "data": {"queues": {"truncated": False, "items": rows}}}}}

    def _flow(self, road):
        return self.flow if road["volume"] else FREE

    def city_traffic(self, query):
        self.traffic_calls.append(query)
        roads = self._near(query) if "x" in query else self.graph["roads"]
        roads = [r for r in roads if r["volume"] >= float(query.get("minVolume", 1))
                 and r["road"]["index"] not in self.unreadable]
        reply = {"bottlenecks": {"items": [] if "x" in query else
                                 [{"owner": {"index": i, "version": 1}} for i in self.jammed]},
                 "worstRoads": [{"road": r["road"], "length": r["length"], "flowByPeriod": self._flow(r),
                                 "volume": r["volume"]} for r in roads[:int(query["limit"])]]}
        if self.new and query.get("junctions") == "true":
            node = next(j for j in self.graph["junctions"] if j["position"]["x"] == float(query["x"])
                        and j["position"]["z"] == float(query["z"]))
            index = node["node"]["index"]
            joined = [r for r in self.graph["roads"] if index in (r["startNode"], r["endNode"])]
            reply["junctions"] = {"totalMatches": 1, "returned": 1, "truncated": False, "items": [{
                "node": node["node"], "flowByPeriod": FREE, "jamIcon": index in self.jammed,
                "approaches": [{"road": r["road"], "length": r["length"], "volume": r["volume"],
                                "flowByPeriod": self._flow(r), "inboundLanes": 1,
                                "inboundFlowByPeriod": self._flow(r), "jamIcon": r["road"]["index"] in self.jammed}
                               for r in joined]}]}
        return reply


class JunctionReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "review.json"

    def run_tool(self, tool, *argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = tool.main([str(a) for a in argv])
        return code, json.loads(output.getvalue())

    def sample(self, bridge, *where, run_id="run-1"):
        with patch.object(bridge_guard, "guarded_request", bridge):
            return self.run_tool(jr, "sample", *where, "--save-id", "save", "--run-id", run_id, "--revision", 1,
                                 "--wo-id", "wo", "--proposal-id", "plan", "--out", self.file)

    def test_display_index_matches_the_games_formula(self):
        for periods, expected in ((SIGNAL, 64.625), ([92, 55, 66, 52], 59.125), ([90, 30, 85, 32], 44.625),
                                  ([50] * 4, 50.0)):
            with self.subTest(periods=periods):
                self.assertAlmostEqual(jr.display_index(periods), expected)

    def test_scope_walks_out_to_the_first_loaded_junction(self):
        j3, j5, j7 = "J200_0_512", "J300_0_512", "J400_0_512"
        without = lambda *gone: [road for road in ROADS if road[:2] not in gone]  # noqa: E731
        for name, graph, site, extra, expected, open_ends in (
            ("过两路节点和空路口，停在首个有车路口，不计建筑内部路口", build_graph(), SITE, (), [j3, j5], []),
            ("多边形地块", build_graph(), {"polygon": [[-20, 10], [20, 10], [20, 60], [-20, 60]]}, (), [j3, j5], []),
            ("规划局追加", build_graph(), SITE, [j7], [j3, j5, j7], []),
            ("外部连接处停止", build_graph(n3={"outsideConnection": True}, n2={"roadsConnected": 3}), SITE, (),
             ["J100_0_512"], ["J100_0_512"]),
            ("相连道路没采到", build_graph(without((5, 7))), SITE, (), [j3, j5], [j5]),
        ):
            with self.subTest(name):
                found, signed, ends = jr.affected_junctions(graph, site, extra)
                self.assertEqual((sorted(found), signed, ends), (expected, set(expected), open_ends))
        far = {"x": 0, "z": -100, "radius": 51}
        with self.assertRaisesRegex(jr.ReviewError, "没有道路"):
            jr.affected_junctions(build_graph(), far)
        # 旧桥没有控制点：直线距离 49 m 够不着，弧长说明它是弯路，须按可能的弯出量纳入。
        curved = build_graph()
        curved["roads"][0]["length"] = 210
        self.assertEqual(sorted(jr.affected_junctions(curved, far)[0]), [j3, j5])

    def test_site_comes_from_the_plan(self):
        plan = json.loads((Path(__file__).resolve().parents[2] / "docs/examples/city-plan.sample.json").read_text(encoding="utf-8"))
        plan["proposal_id"] = "plan"
        plan["zones"] = [{"id": f"Z{i}", "phase": phase, "zone": "Residential High", "density": density, "rect": [x, 10, x + 30, 40]}
                         for i, (phase, density, x) in enumerate(((1, "high", 0), (1, "high", 330), (1, "low", 600), (2, "high", 900)))]
        file = self.folder / "plan.json"
        file.write_text(json.dumps(plan), encoding="utf-8")
        _, receipt = self.sample(FakeBridge(), "--plan", file, "--phase", 1)
        site = json.loads(self.file.read_text(encoding="utf-8"))["site"]
        self.assertEqual(site, {"polygons": [[[x, 10], [x + 30, 10], [x + 30, 40], [x, 40]] for x in (0, 330)]}, receipt)
        # 两块地各自旁边的路口都要列入，只取第一块会漏掉东边那个。
        self.assertLess({"J300_0_512"}, set(receipt["intersection_ids"]))
        self.assertEqual(self.sample(FakeBridge(), "--plan", file, "--phase", 3)[1]["status"], "REVIEW_FAILED")
        # 第二块地旁边没有路：第一块接通了也不能替它作证。
        plan["zones"][1]["rect"] = [330, 2000, 360, 2030]
        file.write_text(json.dumps(plan), encoding="utf-8")
        self.assertIn("没有道路", self.sample(FakeBridge(), "--plan", file, "--phase", 1)[1]["error"])

    def test_empty_grid_junctions_are_confirmed_as_a_group(self):
        # 地块在一个 100 m 街坊中央。48 m 内的路是街坊四边和四角伸出的 8 条，两端共 12 个路口，不随路网变大。
        site = {"x": 150, "z": 150, "radius": 40}
        for size, extra in ((4, 1), (8, 1), (12, 1)):
            with self.subTest(size=size):
                found, signed, ends = jr.affected_junctions(build_grid(size), site)
                self.assertEqual((len(signed), ends), (12 + extra, []))
                self.assertIn(f"J{size * 100}_0_512", signed)
                self.assertEqual(len(found) - len(signed), {4: 1, 8: 49, 12: 129}[size])

        bridge = FakeBridge()
        bridge.graph = build_grid(6)
        _, receipt = self.sample(bridge, "--site", "150,150,40")
        self.assertEqual((receipt["status"], len(receipt["intersection_ids"]), receipt["pass_through_count"]),
                         ("READY_FOR_SIGNOFF", 13, 21), receipt)
        # 第二次取样时，一个途经的空路口开始有车：范围不变，改为单独签字。
        bridge.frame += 100
        edge = next(r for r in bridge.graph["roads"] if (r["start"]["x"], r["start"]["z"], r["end"]["z"]) == (500, 300, 400))
        edge["volume"] = 5
        _, receipt = self.sample(bridge, "--append", self.file, run_id="run-2")
        self.assertEqual((receipt["status"], len(receipt["intersection_ids"]), receipt["pass_through_count"]),
                         ("READY_FOR_SIGNOFF", 15, 19), receipt)
        self.assertLess({"J500_300_512", "J500_400_512"}, set(receipt["intersection_ids"]))
        _, sheet = self.run_tool(jr, "sheet", "--input", self.file)
        self.assertEqual((len(sheet["observations"]), sheet["pass_through_confirmed"]["confirmed"]), (15, False))
        self.assertIn("途经的空路口", Path(sheet["file"]).read_text(encoding="utf-8"))

    def test_scope_never_reaching_traffic_is_incomplete(self):
        for name, edge, expected in (("孤立路网", 0, 1), ("旧桥读不出外部连接，路头贴着地图边", 7168, 0)):
            with self.subTest(name):
                bridge = FakeBridge(new=False)
                bridge.graph = build_graph()
                for road in bridge.graph["roads"]:
                    road["volume"] = 0
                if edge:
                    # 外部连接的路头在地图边上：把 9 号节点挪过去。
                    for road in bridge.graph["roads"]:
                        for end in ("start", "end"):
                            if road[end + "Node"] == 9:
                                road[end] = {**road[end], "x": edge}
                                road["length"] = edge - POSITIONS[7][0]
                    next(j for j in bridge.graph["junctions"] if j["node"]["index"] == 9)["position"]["x"] = edge
                status, receipt = self.sample(bridge, "--site", "0,0,20")
                self.assertEqual((status, receipt["status"]), (expected, "BLOCKED" if expected else "READY_FOR_SIGNOFF"))
                self.assertEqual([p["code"] for p in receipt["problems"]], ["TIA_JUNCTION_SCOPE_INCOMPLETE"] * expected)

    def test_append_keeps_the_first_scope_when_traffic_fades(self):
        bridge = FakeBridge()
        _, first = self.sample(bridge, "--site", "0,0,20")
        bridge.frame += jr.FRAMES_PER_DAY
        for road in bridge.graph["roads"]:
            if 5 in (road["startNode"], road["endNode"]):
                road["volume"] = 0
        status, receipt = self.sample(bridge, "--append", self.file, run_id="run-2")
        self.assertEqual((status, receipt["status"]), (0, "READY_FOR_SIGNOFF"), receipt)
        self.assertEqual(receipt["intersection_ids"], first["intersection_ids"])

    def test_two_samples_sheet_and_tia_receipt(self):
        for new, basis in ((True, "approach"), (False, "segment")):
            with self.subTest(basis=basis):
                bridge = FakeBridge(new)
                code, receipt = self.sample(bridge, "--site", "0,0,20")
                self.assertEqual((code, receipt["status"], receipt["basis"]), (0, "READY_FOR_SIGNOFF", basis), receipt)
                self.assertIsNone(receipt["next_sample_from_frame"])
                self.assertIn("TIA_JUNCTION_SAMPLES_INSUFFICIENT", {w["code"] for w in receipt["warnings"]})
                self.assertTrue(self.run_tool(jr, "sheet", "--input", self.file)[1]["observations"])
                # 重新读档后实体编号全变，坐标不变，仍能配成两次取样。
                bridge.graph = build_graph(base=7000)
                bridge.frame += 100
                code, receipt = self.sample(bridge, "--append", self.file, run_id="run-2")
                self.assertEqual((code, receipt["status"]), (0, "READY_FOR_SIGNOFF"), receipt)
                code, sheet = self.run_tool(jr, "sheet", "--input", self.file)
                self.assertEqual(code, 0)
                self.assertIn(jr.NOTE, Path(sheet["file"]).read_text(encoding="utf-8"))
                self.assertEqual([o["checks"] for o in sheet["observations"]], [{"no_jam_icon": False}] * 2)
                # 两种都要市长签字，模板本身不得放行。
                for signed, expected in ((False, 2), (True, 0)):
                    for record in sheet["observations"]:
                        record.update(confirmed=signed, confirmed_by="市长", evidence_ref="shot.png",
                                      confirmed_at=datetime.now().astimezone().isoformat(),
                                      checks={key: signed for key in record["checks"]})
                    proposal = self.folder / "proposal.json"
                    proposal.write_text(json.dumps({
                        "save_id": "save", "run_id": "run-2", "synthetic": False, "revision": 1, "wo_id": "wo",
                        "proposal_id": "plan", "proposal_types": ["landmark"],
                        "affected_intersection_ids": receipt["intersection_ids"],
                        "junction_review": sheet["junction_review"], "observations": sheet["observations"]}),
                        encoding="utf-8")
                    code, tia = self.run_tool(
                        audit_city_systems, "--tia-only", "--input", proposal, "--save-id", "save", "--run-id", "run-2",
                        "--synthetic", "false", "--revision", 1, "--wo-id", "wo", "--proposal-id", "plan")
                    self.assertEqual(code, expected, tia)

    def test_mayor_delegation_signs_only_a_clean_sheet(self):
        mandate = self.folder / "plan-delegation.md"
        mandate.write_text("- 市长原话「没堵塞标记就由你代记」\n- 市长原话「继续」。代记之前先问我\n", encoding="utf-8")
        delegated = ("sheet", "--input", self.file, "--delegation", mandate, "--quote")
        bridge = FakeBridge()
        _, receipt = self.sample(bridge, "--site", "0,0,20")
        code, sheet = self.run_tool(jr, *delegated, "没堵塞标记就由你代记")
        self.assertEqual({record["confirmed_by"] for record in sheet["observations"]}, {"市长委托代记"})
        proposal = self.folder / "proposal.json"
        proposal.write_text(json.dumps({
            "save_id": "save", "run_id": "run-1", "synthetic": False, "revision": 1, "wo_id": "wo", "proposal_id": "plan",
            "proposal_types": ["commercial_intensification"], "affected_intersection_ids": receipt["intersection_ids"],
            "junction_review": sheet["junction_review"], "observations": sheet["observations"]}), encoding="utf-8")
        code, tia = self.run_tool(
            audit_city_systems, "--tia-only", "--input", proposal, "--save-id", "save", "--run-id", "run-1",
            "--synthetic", "false", "--revision", 1, "--wo-id", "wo", "--proposal-id", "plan")
        self.assertEqual((code, tia["admission"]), (0, "ALLOW"), tia)
        self.assertIn("没堵塞标记就由你代记", tia["observations"][0]["evidence_ref"])

        for words in ("代记", "继续", "代记之前先问我"):  # 半句、别的事、不是市长说的
            code, sheet = self.run_tool(jr, *delegated, words)
            self.assertEqual((code, sheet["status"], "observations" in sheet), (2, "REVIEW_FAILED", False), words)
        bridge.jammed = {1000 + ROADS.index((5, 6, 120))}
        self.sample(bridge, "--site", "0,0,20")
        code, sheet = self.run_tool(jr, *delegated, "没堵塞标记就由你代记")
        self.assertEqual((code, sheet["status"], "observations" in sheet), (1, "BLOCKED", False))

    def test_machine_failure_blocks_signoff(self):
        loaded_road = 1000 + ROADS.index((5, 6, 120))
        for name, new, changes, code in (
            ("新桥图标", True, {"jammed": {loaded_road}}, "TIA_JUNCTION_JAM_ICON"),
            ("旧桥图标", False, {"jammed": {loaded_road}}, "TIA_JUNCTION_JAM_ICON"),
            ("锁死", True, {"locked": {5}}, "TIA_JUNCTION_DEADLOCK"),
        ):
            with self.subTest(name):
                bridge = FakeBridge(new)
                vars(bridge).update(changes)
                status, receipt = self.sample(bridge, "--site", "0,0,20")
                self.assertEqual((status, [p["code"] for p in receipt["problems"]]), (1, [code]))
                status, sheet = self.run_tool(jr, "sheet", "--input", self.file)
                self.assertEqual(status, 1)
                self.assertNotIn("observations", sheet)
                self.assertNotIn("签字：", Path(sheet["file"]).read_text(encoding="utf-8"))

    def test_low_display_index_is_visible_without_preventing_signoff(self):
        for new, flow in ((True, [90, 30, 85, 32]), (False, [50] * 4)):
            with self.subTest(new=new):
                bridge = FakeBridge(new)
                bridge.flow = flow
                code, receipt = self.sample(bridge, "--site", "0,0,20")
                self.assertEqual((code, receipt["status"], receipt["problems"]), (0, "READY_FOR_SIGNOFF", []))
                self.assertIn("TIA_JUNCTION_INDEX_LOW", {warning["code"] for warning in receipt["warnings"]})
                code, sheet = self.run_tool(jr, "sheet", "--input", self.file)
                self.assertEqual(code, 0)
                self.assertIn("参考提示", Path(sheet["file"]).read_text(encoding="utf-8"))

    def test_road_change_between_samples_is_reported(self):
        bridge = FakeBridge()
        self.sample(bridge, "--site", "0,0,20")
        bridge.frame += jr.FRAMES_PER_DAY
        bridge.graph["roads"][ROADS.index((5, 6, 120))]["prefab"] = "Large Road"
        _, receipt = self.sample(bridge, "--append", self.file, run_id="run-2")
        self.assertEqual([p["code"] for p in receipt["problems"]], ["TIA_JUNCTION_NETWORK_CHANGED"])

    def test_turns_count_vehicles_by_entry_and_exit(self):
        legs = {11: 0.0, 12: 90.0, 13: 180.0, 14: 270.0}  # 北、东、南、西四条腿
        # 北口进来的 7 辆货车左转去东口、3 辆小车右转去西口、2 辆直行；行人和公交乘客不算车
        next_road = {11: {12: {"deliveryTruck": 7, "pedestrian": 40}, 14: {"personalCar": 3}, 13: {"taxi": 2}, 99: {"taxi": 5}},
                     12: {11: {"transitPassenger": 6}}, 13: {}, 14: {}}

        def fetch(path, **params):
            if path == "/city/road-graph":
                return {"junctions": [{"node": {"index": 1, "version": 1}, "position": {"x": 0, "y": 0, "z": 0},
                                       "trafficLights": True, "approaches": [
                                           {"road": {"index": n, "version": 1}, "bearing": b} for n, b in legs.items()]}]}
            self.assertEqual(path, "/city/traffic-routes")
            rows = next_road[params["index"]]
            return {"totals": {}, "goesTo": [{"entity": {"index": n, "version": 1}, "byKind": kinds} for n, kinds in rows.items()]}

        result = jr.read_turns(fetch, 0, 3)
        self.assertEqual([(row["from"], row["to"], row["turn"], row["count"]) for row in result["turns"]],
                         [("北", "东", "左转", 7), ("北", "西", "右转", 3), ("北", "南", "直行", 2)])
        self.assertEqual(result["vehicles"], 12)
        with self.assertRaises(jr.ReviewError):
            jr.read_turns(fetch, 50, 0)

    def test_queues_name_the_roadside_buildings_trucks_are_heading_for(self):
        def building(index, prefab, x, z, kind="industrial"):
            return {"entity": {"index": index, "version": 1}, "prefab": prefab, "kind": kind,
                    "position": {"x": x, "y": 0, "z": z}, "lotMeters": {"width": 32, "depth": 40}}

        road = {"road": {"index": 9, "version": 1}, "start": {"x": -80, "y": 0, "z": 0}, "end": {"x": 80, "y": 0, "z": 0}}
        # 队首位置是路段中点：30 号楼在路的另一头，离中点 70 米，仍要查到；31 号在后排，不算
        snapshot = {"vehicles": {"queueHeads": [
            {"location": {"kind": "junction", "entity": {"index": 5, "version": 1}, "position": {"x": 0, "z": 500}},
             "vehiclesQueued": 3, "headWaitingFor": {"Signal": 1}, "headVehicleTypes": {"personalCar": 1}},
            {"location": {"kind": "road", "entity": {"index": 9, "version": 1}, "prefab": "Medium Road",
                          "position": {"x": 0, "z": 0}},
             "vehiclesQueued": 178, "headWaitingFor": {"Crossing": 1}, "headVehicleTypes": {"deliveryTruck": 1}}]},
            "road_graph": {"roads": [road]},
            "buildings": {"buildings": [building(30, "IndustrialStorageForestry01_L2_4x5", 70, 32),
                                        building(31, "IndustrialManufacturing01_L3_4x5", 0, 80),
                                        building(32, "CargoHarbor01", 0, -30, "service/other"),
                                        building(33, "IndustrialOreHub02_L5", -60, 28)]}}
        offline = jr._snapshot_reader(snapshot)

        def live(path, **query):
            if path != "/city/traffic-routes":
                return offline(path, **query)
            return {"totals": {"passing": {"count": 100, "byKind": {"deliveryTruck": 90, "personalCar": 10}}},
                    "destinationsTotal": 1, "destinations": [{"entity": {"index": 30, "version": 1}, "count": 60,
                                                              "byKind": {"deliveryTruck": 57, "personalCar": 3}}]}

        longest, second = jr.read_queues(live, 5)["queues"]
        self.assertEqual([(row["entity"]["index"], row["grown"], row["trucksBound"]) for row in longest["beside"]],
                         [(30, True, 57), (33, False, 0), (32, False, 0)])
        self.assertEqual((longest["queued"], longest["trucksOnRoad"], longest["trucksBoundBeside"]), (178, 90, 57))
        self.assertNotIn("beside", second)
        self.assertNotIn("trucksOnRoad", jr.read_queues(offline, 1)["queues"][0])

    def test_old_bridge_reads_blocked_roads_and_never_fills_gaps(self):
        bridge = FakeBridge(new=False)
        self.sample(bridge, "--site", "0,0,20")
        self.assertEqual({call.get("minVolume") for call in bridge.traffic_calls}, {"0"})
        self.file.unlink()
        for name, changes in (("相连路段缺读数", {"unreadable": {1000 + ROADS.index((3, 5, 0))}}),
                              ("取样期间没有暂停", {"step": 1})):
            with self.subTest(name):
                bridge = FakeBridge(new=False)
                vars(bridge).update(changes)
                status, receipt = self.sample(bridge, "--site", "0,0,20")
                self.assertEqual((status, receipt["status"]), (2, "REVIEW_FAILED"), receipt)
                self.assertFalse(self.file.exists())


if __name__ == "__main__":
    unittest.main()
