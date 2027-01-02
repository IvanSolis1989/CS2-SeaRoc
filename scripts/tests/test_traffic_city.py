"""交通五项在主城构建上的整条链：普通写锁、普通基准档，和普通步骤同批，经得起重开游戏和回档。"""
from __future__ import annotations

import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

import test_tle_bootstrap_payload as bootstrap
import test_traffic_approved_unsafe_removal as unsafe
import test_traffic_offline_chain as chain
from test_plan_executor import ExecutorCase, SLOT, bridge_guard, city_plan, now, pe
import traffic_control_draft
import traffic_execute as traffic
import traffic_reload


CITY = traffic.CITY_PROFILE
NODE = {case: node for case, _, node, _ in chain.CASES}


class LiveCity(chain.IsolatedTrafficReplay):
    """主城构建：不隔离存储，没有隔离模式，/game/save 不带交通条件。"""

    def __init__(self):
        super().__init__()
        for key in ("trafficIsolationMode", "trafficSaveCheckpoints", "trafficSaveCheckpoint"):
            self.session.pop(key, None)
        self.session.update(trafficRuntimeProfile=CITY, trafficIsolatedStorage=False)
        self.saves = [{"name": SLOT, "cityName": self.get("/state", {})["cityName"], "local": True, "lastModified": now(days=1)}]

    def envelope(self, kind, query, **fields):
        profile = self.session["trafficRuntimeProfile"]
        return {**chain.TrafficCity.envelope(self, kind, query), "runtimeProfile": profile,
                "isolatedStorage": profile == traffic.ISOLATED_PROFILE, **fields}

    def post(self, path, params):
        return chain.IsolatedTrafficReplay.post(self, path, params)

    def load(self, loaded, *, scene=chain.NEW_SCENE):
        """换一次载入：场景号、代数和起始帧都变，桥里没有以前写入的记录。"""
        self.session.update(nextTrafficScene=scene, loadGeneration=1, loadedFrameIndex=loaded)
        self.bridge_scene, self.frame = scene, loaded
        self.issued = {}


class LiveBootstrapCity(LiveCity, bootstrap.BootstrapCity):
    pass


class LiveRightTurnCity(LiveCity, unsafe.AuthorizedRightCity):
    pass


class CityTrafficChain(chain.OfflineTrafficChain):
    """测试档那条链的全部用例在主城构建上照样成立；下面另加主城才有的情形。"""
    city_class = LiveCity
    report = {}

    def _reload_packets(self, case_id, kind, node):
        saved, reloaded = super()._reload_packets(case_id, kind, node)
        for key in ("state_before", "state_after"):  # 重开游戏后仍是主城构建，没有只读重载
            reloaded[key]["session"]["trafficRuntimeProfile"] = CITY
        for channel in {"lanes", "signals"} & reloaded.keys():
            reloaded[channel]["runtimeProfile"] = CITY
        return saved, reloaded

    def recompile(self):
        self.revision += 1
        compiled = self.compile()
        self._baseline()
        return compiled

    def warned(self, compiled, code):
        return {op: row["message"] for row in compiled["warnings"] if row["code"] == code for op in row["ids"]}

    def approve(self, *extra):
        plan = city_plan.load_plan(self.plan_path)
        plan["traffic_controls"] = [*plan["traffic_controls"], *extra]
        self.write_plan(plan, (1,))

    def traffic_action(self, op, action="undo"):
        who = {key: self.order()[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        token = chain.work_order_lock.acquire(**who, lock_path=self.lock_path)["token"]
        try:
            return pe.traffic_action(self.dir / "work-orders" / "plan-a-p1.json", token, op, action, transport=self.city)
        finally:
            chain.work_order_lock.release(token, lock_path=self.lock_path)

    def test_draft_marks_the_city_and_never_the_test_save(self):
        for item in self.draft["part"]["set"]["traffic_controls"]:
            self.assertIs(True, item["live_city"])
            self.assertNotIn("isolated_test", item)
        reading = self.city.get("/next/traffic/lanes", {"node": NODE[chain.TURN]})
        request = {"id": "X", "phase": 1, "node": NODE[chain.TURN], "changes": self.city.expected[NODE[chain.TURN]][1]}
        for bad, words in (({"runtimeProfile": None}, traffic.WRONG_BRIDGE), ({"isolationMode": traffic.SAME_ROOT_ISOLATION}, traffic.WRONG_BRIDGE),
                           ({"status": "TARGET_UNOBSERVABLE"}, "没有读成")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, f"ISOLATED_OBSERVATION_REQUIRED: .*{words}"):
                traffic_control_draft.review({**reading, **bad}, request, "hash")

    def test_plan_refuses_both_marks_and_unusable_marks(self):
        plan = city_plan.load_plan(self.plan_path)
        item = plan["traffic_controls"][0]
        for marks, words in (({"isolated_test": True}, "只能写一个"), ({"live_city": False}, "invalid approved"),
                             ({"live_city": "yes"}, "invalid approved")):
            with self.subTest(marks=marks):
                broken = {**plan, "traffic_controls": [{**item, **marks}, *plan["traffic_controls"][1:]]}
                errors = city_plan.validate(broken, self.city.snapshot(1), 1)["errors"]
                self.assertEqual([("BAD_FIELD", [item["id"]])], [(e["code"], e["ids"]) for e in errors], errors)
                self.assertIn(words, errors[0]["message"])

    def test_an_unmarked_control_is_never_written(self):
        plan = city_plan.load_plan(self.plan_path)
        for item in plan["traffic_controls"]:
            if item["kind"] == "lanes":
                del item["live_city"], item["configuration_source"]
        self.write_plan({**plan, "traffic_controls": [i for i in plan["traffic_controls"] if i["kind"] == "lanes"]}, (1,))
        self.compile()
        self._baseline()
        result = self._run_case(chain.TURN)
        self.assertEqual(("PREVIEW_FAILED", 0, "pending"), (result["code"], result["sent"], self.states()[chain.TURN]), result)
        self.assertFalse(self.city.formal())

    def test_city_and_test_orders_never_reach_the_other_build(self):
        for profile, mode in ((traffic.ISOLATED_PROFILE, None), (traffic.ISOLATED_PROFILE, traffic.SAME_ROOT_ISOLATION)):
            with self.subTest(profile=profile, mode=mode):
                self.city.session.update(trafficRuntimeProfile=profile, trafficIsolationMode=mode)
                result = self._run_case(chain.TURN)
                self.assertEqual(("TRAFFIC_TEST_SCOPE_ACTIVE", 0, "pending"),
                                 (result["code"], result["sent"], self.states()[chain.TURN]), result)
                with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CITY_PROFILE_REQUIRED"):
                    self.compile()
        self.city.session.update(trafficRuntimeProfile=traffic.ISOLATED_PROFILE, trafficIsolationMode=None)
        plan = city_plan.load_plan(self.plan_path)
        for item in plan["traffic_controls"]:
            item["isolated_test"] = item.pop("live_city")
        self.write_plan(plan, (1,))
        self.compile()
        self._baseline()
        self.city.session["trafficRuntimeProfile"] = CITY
        result = self._run_case(chain.TURN)
        self.assertEqual(("TRAFFIC_TEST_SCOPE_ACTIVE", 0, "pending"), (result["code"], result["sent"], self.states()[chain.TURN]), result)
        with self.assertRaisesRegex(pe.Halt, "TRAFFIC_ISOLATED_PROFILE_REQUIRED"):
            self.compile()
        self.assertFalse(self.city.posts)

    def test_named_batch_mixes_roads_and_controls_on_the_ordinary_lock_and_saves(self):
        root = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", sys.path[:]):
            z3 = runpy.run_path(str(root / "scripts" / "release-tools" / "z3" / "run.py"))
        order_path, saved = self.dir / "work-orders" / "plan-a-p1.json", []

        def baseline(token, **scope):
            held = json.loads(self.lock_path.read_text(encoding="utf-8"))
            saved.append(("baseline", scope, held.get("traffic_test")))
            return {"code": "SAVED", "slot": SLOT}

        class Saver:
            def __init__(self, token, **scope):
                saved.append(("saver", scope))

            def archive(self, **scope):
                saved.append(("archive", scope))
                return {"ok": True}

        def step(path, token, slot, op, tia_receipt=None):
            return pe.run(path, token, slot, max_ops=1, max_seconds=600, transport=self.city,
                          wanted=lambda item: item["op_id"] == op and item["state"] != "ok")

        names = [chain.CONNECTION, "L1#1", chain.PROTECTED]
        fake = type("Slots", (), {"Rollback": Saver})
        with patch.dict(z3["_run"].__globals__, {"ROOT": self.dir / "repo", "_save_baseline": baseline, "_run_step": step,
                                                 "rollback_slots": fake}), contextlib.redirect_stdout(io.StringIO()):
            self.audit(synthetic=False)
            self.assertEqual(0, z3["_run_batch"](order_path, 1, names, None))
            self.assertEqual(0, z3["_run"](order_path, 1, chain.TURN))
        self.assertEqual({name: "ok" for name in (*names, chain.TURN)},
                         {op: state for op, state in self.states().items() if state == "ok"})
        self.assertEqual([("baseline", {}, None), ("saver", {}), ("archive", {}), ("baseline", {}, None)], saved)
        self.assertEqual(2, len(list((self.dir / "repo" / "logs" / "release-tools" / "z3").glob("r1_*.json"))))
        self.assertFalse(chain.work_order_lock.traffic_root(self.lock_path).exists())

        lane = {"route": "/build/traffic/lanes", "params": {}, "op_id": "X", "state": "pending", "attempts": 0, "result": {}}
        with self.assertRaisesRegex(ValueError, "TRAFFIC_BASELINE_ORDER_MISMATCH"):
            z3["_traffic_baseline_order"](order_path, [{**lane, "expect": {"isolated_test": True, "live_city": True}}])
        self.edit_order(lambda order: order["steps"].append({**lane, "expect": {"kind": "traffic_control", "isolated_test": True}}))
        with self.assertRaisesRegex(ValueError, "TRAFFIC_SCOPE_MIXED"):
            z3["_run_batch"](order_path, 1, ["X", chain.PEDESTRIAN], None)

    def test_reload_keeps_finished_steps_unsent_and_says_they_are_unchecked(self):
        self.assertEqual(1, self._run_case(chain.TURN)["sent"])
        sent_frame, posts = self._step(chain.TURN)["result"]["sent_frame"], len(self.city.posts)
        self.assertNotIn("traffic_reloaded", self.verify())
        # 编号换了的路口：旧编号现在是另一个没设过的路口，不能据此说没建成。
        self.city.native_rows[NODE[chain.TURN]] = chain._lane_inventory(chain._lane_before(chain.TURN), NODE[chain.TURN])
        for loaded, words in ((sent_frame + 50, "未核对"), (sent_frame - 5, "已经不在了")):
            with self.subTest(loaded=loaded):
                self.city.load(loaded)
                compiled = self.recompile()
                self.assertIn(words, self.warned(compiled, "TRAFFIC_RELOADED")[chain.TURN])
                seen = self.verify()
                self.assertIn(chain.TURN, seen["unverifiable"])
                self.assertEqual([], seen["recorded_ok_but_missing"])
                self.assertIn(words, seen["traffic_reloaded"][chain.TURN])
                self.assertIn(words, pe.status(self.order())["traffic_reloaded"][chain.TURN])
                self.assertEqual(0, self._run_case(chain.TURN)["sent"])
                with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"):
                    self.traffic_action(chain.TURN)
                self.assertEqual("ok", self.states()[chain.TURN])
        self.assertEqual(posts, len(self.city.posts))

    def test_reload_drops_old_readings_but_the_roads_of_the_phase_go_on(self):
        self.audit(synthetic=False)
        self.city.load(self.city.frame + 50)
        for recompiled in (False, True):  # 重开后直接续办，和回档后重编，两条路都要通
            with self.subTest(recompiled=recompiled):
                if recompiled:
                    self.assertEqual({case for case, *_ in chain.CASES},
                                     set(self.warned(self.recompile(), "TRAFFIC_CONFIGURATION_SCENE_MISMATCH")))
                    self.audit(synthetic=False)
                result = self.run_order()
                self.assertEqual({case: "TRAFFIC_CONFIGURATION_SCENE_MISMATCH" for case, *_ in chain.CASES}, result["blocked"])
                self.assertEqual({"pending"}, {self.states()[case] for case, *_ in chain.CASES})
                self.assertEqual({"ok"}, {self.states()[op] for op in ("L1#1", "L2#1")})
        self.assertFalse([path for path, _ in self.city.posts if "/traffic/" in path])

    def test_a_phase_with_only_outdated_controls_does_not_compile(self):
        plan = city_plan.load_plan(self.plan_path)
        self.write_plan({**plan, "links": [], "nodes": []}, (1,))
        self.compile()
        self.city.load(self.city.frame + 50)
        with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"):
            self.compile()

    def test_an_unsettled_write_does_not_hold_the_junction_after_a_reload(self):
        def stuck(kind, params):
            return 503, self.city.envelope(kind, params, status="APPLY_UNVERIFIED", applied=None, cleanupVerified=False, data={})

        self.city.after_dispatch = stuck
        first = self._run_case(chain.PRIORITY)
        self.assertEqual(("STEP_UNKNOWN", "unknown"), (first["code"], self.states()[chain.PRIORITY]), first)
        note = first["reason"]["message"]
        at = [note.index(words) for words in ("traffic-undo", "--op REPLAY-PRIORITY", "rollback_slots.py save", "施工不会丢", "决定放弃本批成果", "会丢掉它之后的全部施工")]
        self.assertEqual(sorted(at), at)  # 先撤一次，再说保住施工的解锁办法，最后才是放弃成果
        self.city.after_dispatch = None

        old = next(i for i in city_plan.load_plan(self.plan_path)["traffic_controls"] if i["id"] == chain.PRIORITY)
        self.approve({**old, "id": "SAME-LOAD"})
        self.recompile()
        self.assertEqual("STEP_UNKNOWN", self._run_case("SAME-LOAD")["code"])
        bridge = pe._Bridge("snapshot-analyst", None, self.city)
        hold = lambda: pe._why_hold(bridge, self.order(), city_plan.load_plan(self.plan_path), set())
        self.assertIn(chain.PRIORITY, hold())  # 短暂停不放开

        self.city.load(self.city.frame + 5)
        reading = self.city.get("/next/traffic/lanes", {"node": NODE[chain.PRIORITY]})
        fresh, _ = traffic_control_draft.review(reading, {**old, "id": "REDRAFTED"}, "hash")
        self.approve(fresh)
        self.recompile()
        self.assertIsNone(hold())
        self.assertEqual(1, self._run_case("REDRAFTED")["sent"])
        self.assertEqual(0, self._run_case(chain.PRIORITY)["sent"])
        self.assertEqual(("ok", "unknown"), (self.states()["REDRAFTED"], self.states()[chain.PRIORITY]))
        self.assertEqual(2, [path for path, _ in self.city.formal()].count("/build/traffic/lanes"))

    def test_each_control_is_undone_and_written_again_under_the_ordinary_lock(self):
        for case_id, _, node, _ in chain.CASES:
            with self.subTest(case=case_id):
                original = deepcopy(self.city.native_rows[node])
                self.assertEqual(1, self._run_case(case_id)["sent"])
                undone = self.traffic_action(case_id)
                self.assertEqual((True, "UNDONE", "pending"), (undone["ok"], undone["code"], undone["step_state"]), undone)
                self.assertEqual(original, self.city.native_rows[node])
                self.assertEqual((1, "ok"), (self._run_case(case_id)["sent"], self.states()[case_id]))

    def junction(self, case_id):
        return self.city.native_rows[NODE[case_id]]

    def traffic_posts(self):
        return [path for path, _ in self.city.posts if "/traffic/" in path]

    def test_a_lane_number_that_now_names_another_lane_is_not_written(self):
        """同一次载入里换路型：路段编号没变，车道序号换了含义。"""
        def widened(data):
            data["lanes"].append({**data["lanes"][0], "lane": 9, "lateralOrder": 2, "lateralOrderIncoming": 2})

        def reversed_order(data):
            data["lanes"][0]["lateralOrder"] = 2

        def exit_became_a_bus_lane(data):
            data["lanes"][1]["use"] = "transit"

        def turned_around(data):
            data["lanes"][2].update(incoming=True, outgoing=False)

        def shifted_sideways(data):
            for row in data["connections"]:
                row["path"] = [[x + 0.4, z + 0.4] for x, z in row["path"]]

        def new_road(data):  # 只在相连道路清单里，没有机动车道的路也算
            data["approaches"].append({"edge": "999:1", "bearing": 45})

        original = deepcopy(self.junction(chain.TURN))
        for change in (widened, reversed_order, exit_became_a_bus_lane, turned_around, shifted_sideways, new_road):
            with self.subTest(change=change.__name__):
                self.city.native_rows[NODE[chain.TURN]] = deepcopy(original)
                change(self.junction(chain.TURN))
                result = self._run_case(chain.TURN)
                self.assertEqual((0, {chain.TURN: "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"}), (result["sent"], result["blocked"]), result)
                self.assertIn("这个路口的路改过", result["traffic_notes"][chain.TURN])
                self.assertEqual("pending", self.states()[chain.TURN])
        self.assertEqual([], self.traffic_posts())

        # 别的步骤改过去向和优先权：编号没换含义，照写。
        self.city.native_rows[NODE[chain.TURN]] = deepcopy(original)
        data = self.junction(chain.TURN)
        data["lanes"][0]["nativePriority"] = "yield"
        data["connections"] = [{**row, "laneEntity": "7777:1", "nativePriority": "yield",
                                "path": [[x + 0.2, z - 0.2] for x, z in row["path"]]} for row in data["connections"][:1]]
        self.assertEqual((1, "ok"), (self._run_case(chain.TURN)["sent"], self.states()[chain.TURN]))
        self.assertIn(chain.TURN, self.verify()["built"])
        widened(self.junction(chain.TURN))  # 写成以后路口又改过：核不了，不说还在，也不说没建成
        seen = self.verify()
        self.assertIn(chain.TURN, seen["unverifiable"])
        self.assertEqual([], seen["recorded_ok_but_missing"])

    def test_lane_evidence_is_approved_content_and_never_a_request_field(self):
        plan = city_plan.load_plan(self.plan_path)
        items = {item["id"]: item for item in plan["traffic_controls"]}
        self.assertEqual({chain.CONNECTION, chain.TURN, chain.PRIORITY}, {op for op, item in items.items() if "lane_evidence" in item})
        reading = chain.IsolatedTrafficReplay().get("/next/traffic/lanes", {"node": NODE[chain.TURN]})
        request = {"id": "X", "phase": 1, "node": NODE[chain.TURN], "changes": items[chain.TURN]["changes"]}
        self.assertNotIn("lane_evidence", traffic_control_draft.review(reading, request, "hash")[0])

        evidence = items[chain.TURN]["lane_evidence"]
        self.assertEqual(evidence, self._step(chain.TURN)["expect"]["lane_evidence"])
        self.assertEqual({"node", "changes"}, self._step(chain.TURN)["params"].keys())
        broken = deepcopy(evidence)
        broken["roads"]["621:2"][0][4] = 2
        moved = {**plan, "traffic_controls": [{**item, "lane_evidence": broken} if item["id"] == chain.TURN else item
                                              for item in plan["traffic_controls"]]}
        self.assertNotEqual(chain.pe.consultation.phase_digest(plan, 1), chain.pe.consultation.phase_digest(moved, 1))
        for bad in (None, {}, {key: evidence[key] for key in ("roads", "moves")}, {**evidence, "legs": evidence["legs"][1:]}, {**evidence, "roads": {}}, {**evidence, "moves": [{**evidence["moves"][0], "lane": 7}]}):
            with self.subTest(bad=bad):
                changed = {**plan, "traffic_controls": [{**items[chain.TURN], "lane_evidence": bad}]}
                errors = city_plan.validate(changed, self.city.snapshot(1), 1)["errors"]
                self.assertEqual([("BAD_FIELD", [chain.TURN])], [(e["code"], e["ids"]) for e in errors], errors)

        def tamper(order):
            next(step for step in order["steps"] if step["op_id"] == chain.TURN)["expect"]["lane_evidence"] = broken
        self.edit_order(tamper)
        self.assertEqual("WORK_ORDER_STALE", self._run_case(chain.TURN)["code"])
        self.compile()
        self.assertEqual(1, self._run_case(chain.TURN)["sent"])
        self.assertEqual([{"node", "scene", "changes"}, {"node", "scene", "changes", "previewToken"}],
                         [set(body) for path, body in self.city.posts if "/traffic/" in path])

    def test_lane_evidence_on_real_junctions(self):
        fixture = json.loads((Path(__file__).parent / "fixtures" / "traffic_real_junctions.json").read_text(encoding="utf-8"))
        for name, reading in fixture["r129"]["lanes"].items():
            data = reading["data"]
            for lane in [row for row in data["lanes"] if row["incoming"]]:
                control = {"kind": "priority", "edge": lane["edge"], "lane": lane["lane"], "priority": "yield"}
                evidence = json.loads(json.dumps(traffic.lane_evidence(data, control)))
                after = chain.traffic_rules.write(data, control, {"savedAfter": [
                    {"lane": lane["lane"], "isEnd": True, "priority": "Yield"}]})
                self.assertEqual([], traffic.lane_evidence_failures(after, evidence, control), (name, control))
                same_road = [row for row in data["lanes"] if row["edge"] == lane["edge"] and row["incoming"]]
                shifted, swapped = deepcopy(after), deepcopy(after)
                for row in shifted["lanes"]:
                    row["lane"] += row["edge"] == lane["edge"]
                orders = {row["lane"]: row["lateralOrder"] for row in same_road}
                for row in swapped["lanes"]:
                    if row["edge"] == lane["edge"] and row["incoming"]:
                        row["lateralOrder"] = len(orders) + 1 - orders[row["lane"]]
                self.assertTrue(traffic.lane_evidence_failures(shifted, evidence, control), (name, control))
                joined, cut = deepcopy(after), deepcopy(after)
                joined["approaches"].append({"edge": "999999:1", "bearing": 45.0})
                other = next((row["edge"] for row in data["approaches"] if row["edge"] not in evidence["roads"]), lane["edge"])
                for key in ("approaches", "lanes"):
                    cut[key] = [row for row in cut[key] if row["edge"] != other]
                self.assertEqual(["接在这个路口上的路多了 999999:1"], traffic.lane_evidence_failures(joined, evidence, control))
                self.assertIn(f"接在这个路口上的路少了 {other}", traffic.lane_evidence_failures(cut, evidence, control))
                self.assertEqual(len(orders) > 1, bool(traffic.lane_evidence_failures(swapped, evidence, control)), (name, control))

    def test_controls_beside_same_phase_road_changes_are_voided_when_compiling(self):
        """进口换型排在交通步骤前面：编单就说明，只作废接在这条路上的那一步。"""
        base, legs = self.city.snapshot, [
            (621, (-1500, 800), (-1500, 1000), 9001, 502), (622, (-1500, 1000), (-1300, 1000), 502, 9002),
            (631, (-1500, 1400), (-1500, 1600), 9003, 503)]

        def snapshot(revision):
            data = base(revision)
            for index, (x0, z0), (x1, z1), start, end in legs:
                data["road_graph"]["roads"].append({
                    "road": {"index": index, "version": 2}, "prefab": "Small Road", "startNode": start, "endNode": end,
                    "start": {"x": x0, "y": 100, "z": z0}, "end": {"x": x1, "y": 100, "z": z1}, "flowPercent": 100,
                    "length": 200, "controls": [x0 + (x1 - x0) / 3, 100, z0 + (z1 - z0) / 3, x0 + (x1 - x0) * 2 / 3, 100, z0 + (z1 - z0) * 2 / 3]})
            return data

        self.city.snapshot = snapshot
        snapped, path = snapshot(1), [[-1500, 800], [-1500, 1000]]
        works = {
            "replace": {"kind": "roadwork_replace", "path": path, "from_prefab": "Small Road", "prefab": "Medium Road"},
            "upgrade": {"kind": "upgrade", "path": path, "prefabs": ["Small Road"], "upgrades": ["trees"], "side": "both"},
            "widen": {"kind": "approach", "at": [-1500, 1000], "bearing": 180, "prefab": "Medium Road"},
            "demolish": {"kind": "roadwork_demolish", "path": path, "from_prefab": "Small Road"},
            "new road": {"kind": "net", "from": [-1700, 1000], "to": [-1500, 1000]},
        }
        away = {"replace": {**works["replace"], "path": [[-1500, 1400], [-1500, 1600]]}, "widen": {**works["widen"], "bearing": 0},
                "done": {**works["widen"], "prefab": "Small Road"}, "new road": {"kind": "net", "from": [-1700, 1000], "to": [-1700, 1200]},
                "built road": {"kind": "net", "from": [-1300, 1000], "to": [-1500, 1000]}}
        for group, voided in ((works, True), (away, False)):
            for name, expect in group.items():
                with self.subTest(name=name, voided=voided):
                    params = {f"{axis}{i}": v for i, end in ((1, "from"), (2, "to")) for axis, v in zip("xz", expect.get(end, ()))}
                    steps = [deepcopy(self._step(chain.TURN)), {"op_id": "WORK", "state": "pending", "attempts": 0, "result": {}, "expect": expect,
                                                                "work": "road", "params": params}]
                    pe._void_reworked_traffic(steps, snapped)
                    self.assertEqual(voided, "WORK" in steps[0].get("traffic_void", ""))

        plan = city_plan.load_plan(self.plan_path)
        self.write_plan({**plan, "upgrades": [{"id": "UP1", "phase": 1, "upgrades": ["trees"], "segments": [
            {"prefab": "Small Road", "from": [-1500, 800], "to": [-1500, 1000]}]}]}, (1,))
        compiled = self.compile()
        [(op, note)] = self.warned(compiled, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH").items()
        self.assertEqual(chain.TURN, op)
        self.assertIn("同期的 UP1", note)
        self.assertIn("先做完这些路", note)
        self.assertNotIn("报批", note)  # 路做完、车道没变就照原批准写，不用再问市长
        self._baseline()
        self.assertEqual((0, {chain.TURN: "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"}),
                         (lambda r: (r["sent"], r["blocked"]))(self._run_case(chain.TURN)))
        self.assertEqual(1, self._run_case(chain.PRIORITY)["sent"])
        [built] = [step["op_id"] for step in self.order()["steps"] if step["source"] == "UP1"]
        self.edit_order(lambda order: next(step for step in order["steps"] if step["op_id"] == built).update(state="ok", attempts=1))
        self.assertEqual({}, self.warned(self.recompile(), "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"))
        self.assertEqual((1, "ok"), (self._run_case(chain.TURN)["sent"], self.states()[chain.TURN]))

    def test_readings_taken_after_the_snapshot_compile_and_run(self):
        """采完快照城市照跑，读数比快照晚。"""
        early = self.city.snapshot(self.revision)
        self.city.frame += 600
        plan = city_plan.load_plan(self.plan_path)
        later = []
        for item in plan["traffic_controls"]:
            reading = self.city.get(f"/next/traffic/{item['kind']}", {"node": item["node"]})
            later.append(traffic_control_draft.review(reading, {key: item[key] for key in ("id", "phase", "node", "changes")}, "hash")[0])
        self.write_plan({**plan, "traffic_controls": later}, (1,))
        pe.compile_order(self.plan_path, None, 1, early)
        self._baseline()
        self.assertEqual(1, self._run_case(chain.TURN)["sent"])
        for key, value in (("sessionGuid", "another-city"), ("loadGeneration", 9)):
            with self.subTest(key=key):
                broken = deepcopy(later)
                broken[0]["configuration_source"][key] = value
                self.write_plan({**plan, "traffic_controls": broken}, (1,))
                with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"):
                    pe.compile_order(self.plan_path, None, 1, early)

    def test_the_ordinary_bridge_is_named_and_the_roads_go_on(self):
        """换桥一定重开游戏：先说桥不对，不叫人重读重起草。"""
        self.city.session["trafficRuntimeProfile"] = None
        self.city.load(self.city.frame + 5)
        self.assertEqual("TRAFFIC_CITY_PROFILE_REQUIRED", self._run_case(chain.TURN)["blocked"][chain.TURN])
        compiled = self.recompile()
        self.assertEqual({case for case, *_ in chain.CASES}, set(self.warned(compiled, "TRAFFIC_CITY_PROFILE_REQUIRED")))
        self.assertEqual({}, self.warned(compiled, "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"))
        self.audit(synthetic=False)
        result = self.run_order()
        self.assertEqual({case: "TRAFFIC_CITY_PROFILE_REQUIRED" for case, *_ in chain.CASES}, result["blocked"])
        self.assertTrue(all(traffic.WRONG_BRIDGE in note for note in result["traffic_notes"].values()))
        self.assertEqual(["ok", "ok"], [self.states()[op] for op in ("L1#1", "L2#1")])
        with self.assertRaisesRegex(pe.Halt, "TRAFFIC_CITY_PROFILE_REQUIRED"):
            self.traffic_action(chain.TURN, "refresh")
        plan = city_plan.load_plan(self.plan_path)
        self.write_plan({**plan, "links": [], "nodes": []}, (1,))
        self.revision += 1
        with self.assertRaisesRegex(pe.Halt, traffic.WRONG_BRIDGE):
            self.compile()
        self.assertEqual([], self.traffic_posts())

    def named(self, names, stop=False):
        """z3 点名批次，存档和锁的外围换成假的。"""
        root = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", sys.path[:]):
            z3 = runpy.run_path(str(root / "scripts" / "release-tools" / "z3" / "run.py"))
        saver = type("Saver", (), {"__init__": lambda self, token, **scope: None, "archive": lambda self, **scope: {"ok": True}})

        def step(path, token, slot, op, tia_receipt=None):
            return pe.run(path, token, slot, max_ops=1, max_seconds=600, transport=self.city,
                          wanted=lambda item: item["op_id"] == op and item["state"] != "ok")

        said = io.StringIO()
        with patch.dict(z3["_run"].__globals__, {"ROOT": self.dir / "repo", "_save_baseline": lambda token, **scope: {"code": "SAVED", "slot": SLOT},
                                                 "_run_step": step, "rollback_slots": type("Slots", (), {"Rollback": saver})}), \
                contextlib.redirect_stdout(said):
            z3["_run_batch"](self.dir / "work-orders" / "plan-a-p1.json", 1, names, None, stop_on_refusal=stop)
        return said.getvalue()

    def outcomes(self):
        """桥对写入的几种回答：没写、撤回，和说不清。"""
        def reply(http, status, **fields):
            return lambda kind, params: (http, self.city.envelope(kind, params, status=status, **fields))
        before = lambda kind, params: (200, self.city.envelope(kind, params, status="APPLY_UNDONE", applied=False, data={
            "before": deepcopy(self.city.native_rows[params["node"]])}))
        return {"REQUEST_REFUSED": reply(409, "REFUSED", applied=False, data={"reason": "x"}), "TRAFFIC_NOT_EFFECTIVE": before,
                "STEP_UNKNOWN": reply(503, "APPLY_UNVERIFIED", applied=None, cleanupVerified=False, data={})}

    def test_controls_that_were_not_written_do_not_hold_the_roads(self):
        for code, answer in self.outcomes().items():
            for way in ("batch", "strict batch", "whole phase", "campaign"):
                with self.subTest(code=code, way=way):
                    self.doCleanups()
                    self.setUp()
                    self.audit(synthetic=False)
                    self.city.after_dispatch = lambda kind, params: self.outcomes()[code](kind, params)
                    goes_on = code != "STEP_UNKNOWN" and way != "strict batch"
                    if "batch" in way:
                        said = self.named([chain.TURN, "L1#1"], stop=way == "strict batch")
                        self.assertIn(f"{chain.TURN} {code}", said)
                        done = self.states()["L1#1"] == "ok"
                    else:
                        self.edit_order(lambda order: order["steps"].sort(key=lambda step: step["expect"]["kind"] != "traffic_control"))
                        with patch.object(pe, "_fixed_steps", lambda order, plan: order["steps"]):  # 交通步骤排在路前面
                            result = self.run_order(keep_going=way == "campaign")
                        self.assertEqual(goes_on, code in result.get("blocked", {}).values(), result)
                        self.assertEqual((goes_on, False), (result["code"] == "PHASE_PARTIAL", result["ok"]), result)
                        self.assertEqual(result["code"], self.order()["last_stop"]["code"])
                        for note in result.get("traffic_notes", {}).values():
                            self.assertRegex(note, "^(桥没有写入|没有写成).*原因：")
                            self.assertNotIn("{", note)
                        done = self.states()["L1#1"] == self.states()["L2#1"] == "ok"
                    self.assertEqual(goes_on, done)
                    self.assertEqual("unknown" if code == "STEP_UNKNOWN" else "pending", self.states()[
                        chain.TURN if "batch" in way else next(op for op in self.states() if op.startswith("REPLAY"))])

    def test_a_phase_with_an_unwritten_control_still_hands_the_game_back(self):
        """短暂停的收尾照整期做完办，不因交通步骤没写进去就一直停着。"""
        closing = []
        with patch.object(pe, "_close_run", lambda hold, job, code: closing.append(code) or {"released": True}):
            self.audit(synthetic=False)
            self.city.after_dispatch = self.outcomes()["REQUEST_REFUSED"]
            result = self.run_order(brief=True)
        self.assertEqual(("PHASE_PARTIAL", ["PHASE_DONE"]), (result["code"], closing), result)

    def test_an_undo_the_bridge_was_too_busy_for_is_not_taken_as_undone(self):
        post, answer = self.city.post, {}

        def lost_write(path, params):
            if path == "/build/traffic/lanes":
                raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "lost")
            if path.endswith("/undo") and answer:
                return answer["undo"]()
            return post(path, params)

        def lost_undo():
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "lost")

        self.city.post = lost_write
        answer["undo"] = lambda: (409, {"error": "a native traffic operation owns the bridge write slot"})
        self.audit(synthetic=False)
        said = self.named([chain.TURN, "L1#1"])
        self.assertIn(f"{chain.TURN} STEP_UNKNOWN：桥正在写另一次交通设置", said)
        self.assertEqual(("unknown", "pending"), (self.states()[chain.TURN], self.states()["L1#1"]))
        answer["undo"] = lost_undo  # 撤销回执丢了，仍以读回为准
        self.assertEqual("UNDONE", self.traffic_action(chain.TURN)["code"])
        self.assertEqual("TRAFFIC_NOT_EFFECTIVE", self._run_case(chain.TURN)["code"])

    def test_a_scene_that_moved_after_the_preview_is_explained(self):
        post = self.city.post

        def preview_then_run(path, params):
            reply = post(path, params)
            self.city.frame += 5 if "/preview/traffic/" in path else 0
            return reply

        self.city.post = preview_then_run
        said = self.named([chain.TURN])
        self.assertRegex(said, f"{chain.TURN} SIM_ADVANCED：.*没有发送。确认游戏停住，重跑同一条命令")
        self.assertEqual(["/build/preview/traffic/lanes"], self.traffic_posts())
        self.city.post = post
        self.compile()
        self.assertEqual((1, "ok"), (self._run_case(chain.TURN)["sent"], self.states()[chain.TURN]))

    def test_redrafting_an_approved_phase_says_to_use_a_new_proposal(self):
        cases = {"schema_version": 1, "cases": [{"id": "AGAIN", "phase": 1, "node": NODE[chain.TURN], "changes": {}, "observation": "x.json"}]}
        with self.assertRaisesRegex(ValueError, "PHASE_ALREADY_IN_USE_OR_INVALID: 第 1 期已经批过.*--proposal 新编号"):
            traffic_control_draft.make_draft(city_plan.load_plan(self.plan_path), self.plan_path, cases, self.dir / "cases.json")

    def test_a_locked_bridge_is_explained_once_and_the_roads_go_on(self):
        post, locked = self.city.post, {"error": (
            "traffic writes are locked for this load after an undetermined traffic result; reload the city to unlock, "
            "other construction is not affected")}
        self.city.post = lambda path, params: (self.city.posts.append((path, params)) or (409, locked)) if "/traffic/" in path else post(path, params)
        said = self.named([chain.TURN, "L1#1"])
        self.assertEqual(("pending", "ok"), (self.states()[chain.TURN], self.states()["L1#1"]))
        for words in ("桥已锁交通写入口", "不要反复重试", "rollback_slots.py save", "施工不会丢"):
            self.assertIn(words, said)
        self.assertEqual(["/build/preview/traffic/lanes"], self.traffic_posts())
        with self.assertRaisesRegex(pe.Halt, "桥已锁交通写入口"):
            self.traffic_action(chain.TURN, "refresh")
        # “正在写入”是另一句，不能说成已锁。
        locked["error"] = "a native traffic operation owns the bridge write slot"
        self.assertNotIn("已锁", json.dumps(self._run_case(chain.TURN), ensure_ascii=False, default=str))

    def test_reload_comparison_rejects_readings_of_the_other_profile(self):
        self._run_case(chain.TURN)
        saved, reloaded = self._reload_packets(chain.TURN, "lanes", NODE[chain.TURN])
        order = self.order()
        self.assertEqual("VERIFIED", traffic_reload.verify(order, chain.TURN, saved, reloaded)["status"])
        for profile, storage in ((traffic.ISOLATED_PROFILE, True), (None, True), (None, False)):
            with self.subTest(profile=profile, storage=storage):
                other = deepcopy(reloaded)
                for key in ("state_before", "state_after"):
                    other[key]["session"].update(trafficRuntimeProfile=profile, trafficIsolatedStorage=storage)
                other["lanes"].update(runtimeProfile=profile, isolatedStorage=storage)
                self.assertEqual("UNVERIFIED", traffic_reload.verify(order, chain.TURN, saved, other)["status"])
        step = next(step for step in order["steps"] if step["op_id"] == chain.TURN)
        step["expect"]["isolated_test"] = step["expect"].pop("live_city")
        self.assertEqual("UNVERIFIED", traffic_reload.verify(order, chain.TURN, saved, reloaded)["status"])


class CityOnlyScopeTests(ExecutorCase):
    """灯口初始化和已批准的不安全掉头移除：同根测试档以外，只有主城构建放行。"""
    _write = staticmethod(chain.OfflineTrafficChain._write)
    _baseline = chain.OfflineTrafficChain._baseline
    _run_case = chain.OfflineTrafficChain._run_case

    def flow(self, city, kind, node, change):
        self.city = city
        self._write(self.dir / "reading.json", city.get(f"/next/traffic/{kind}", {"node": node}))
        plan = self.small_plan(synthetic=False)
        case = {"id": "OP", "phase": 1, "node": node, "changes": change, "observation": "reading.json"}
        made = traffic_control_draft.make_draft(plan, self.plan_path, {"schema_version": 1, "cases": [case]}, self.dir / "cases.json")
        plan.update(made["part"]["set"])
        self.write_plan(plan)
        self.compile()
        self._baseline()
        result = self._run_case("OP")
        self.assertEqual((1, "ok"), (result["sent"], self.states()["OP"]), result)
        [item] = plan["traffic_controls"]
        self.assertFalse(traffic.isolated_save_required(traffic.plan_step(item)))
        return item

    def test_first_preset(self):
        self.flow(LiveBootstrapCity(), "signals", bootstrap.NODE, bootstrap.CHANGE)

    def test_approved_unsafe_removal(self):
        city = LiveRightTurnCity()
        item = self.flow(city, "lanes", unsafe.NODE, city.change)
        self.assertFalse(traffic.valid_plan_control({key: value for key, value in item.items() if key != "live_city"}))


if __name__ == "__main__":
    unittest.main()
