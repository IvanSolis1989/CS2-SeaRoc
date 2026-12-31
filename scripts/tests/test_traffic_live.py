"""Field drafts must find the same junctions, lanes and exits after a load renumbered every entity."""
from __future__ import annotations

from copy import deepcopy
import json
from math import atan2, degrees
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan
import traffic_execute as traffic
import traffic_live as live
import traffic_reload as reload
import traffic_rules as rules


RECIPE = json.loads(live.RECIPE.read_text(encoding="utf-8"))
EXPECTED = {  # as read in the game on two different loads of the same save
    "r127": {"connection": "215295:1", "right": "991079:1", "yield": "990412:1", "signals": "215375:1"},
    "r129": {"connection": "215297:1", "right": "991081:1", "yield": "990414:1", "signals": "215377:1"},
}


def panel_reading(node, graph):
    """The panel junction plus the arm bearings and left-to-right lane order a lanes reading carries."""
    junction = rules.PanelJunction()
    data = junction.lane_reading(node, graph)
    centre = junction.data["phaseImpact"]["nodePosition"]
    groups, arms = {}, {}
    for lane in data["lanes"]:
        row = next(row for row in data["connections"]
                   if rules.ref(row["from" if lane["incoming"] else "to"]) == (lane["edge"], lane["lane"]))
        x, z = row["path"][0 if lane["incoming"] else -1]
        dx, dz = x - centre["x"], z - centre["z"]
        sector = round(degrees(atan2(dx, dz)) / 90) % 4
        heading = ((0, 1), (1, 0), (0, -1), (-1, 0))[sector]
        if lane["incoming"]:
            heading = (-heading[0], -heading[1])
        arms[lane["edge"]] = sector * 90.0
        groups.setdefault((lane["edge"], lane["incoming"]), []).append((dx * heading[1] - dz * heading[0], lane))
    for (_, incoming), rows in groups.items():
        for number, (_, lane) in enumerate(sorted(rows, key=lambda item: item[0]), 1):
            lane["lateralOrderIncoming" if incoming else "lateralOrderOutgoing"] = number
    data["approaches"] = [{"edge": edge, "bearing": bearing} for edge, bearing in arms.items()]
    return data


def folder_with(temp, key, lanes, signals=None):
    root = Path(temp)
    (root / f"lanes-{key}.json").write_text(json.dumps({"node": lanes["node"], "status": "OK", "data": lanes}),
                                            encoding="utf-8")
    if signals:
        (root / f"signals-{key}.json").write_text(json.dumps(signals), encoding="utf-8")
    return root


def arm(data, bearing):
    return next(row["edge"] for row in data["approaches"] if row["bearing"] == bearing)


def share_right(data, keep_straight, outer=True):
    """Give the middle north lane the right turns of the kerb lane, with or without its straight exit."""
    edge = arm(data, 0.0)
    start = next(row["path"][0] for row in data["connections"] if row["from"] == {"edge": edge, "lane": 4})
    rights = [deepcopy(row) for row in data["connections"]
              if row["from"] == {"edge": edge, "lane": 19} and row["turn"] == "right"]
    if not keep_straight:
        data["connections"] = [row for row in data["connections"] if row["from"] != {"edge": edge, "lane": 4}]
    if not outer:  # 只留进内侧出口车道的那条
        order = {(row["edge"], row["lane"]): row.get("lateralOrderOutgoing", 0) for row in data["lanes"]}
        rights = sorted(rights, key=lambda row: order[rules.ref(row["to"])])[:-1]
    for number, row in enumerate(rights):
        row.update({"from": {"edge": edge, "lane": 4}, "path": [start, *row["path"][1:]]})
        data["connections"].append(row)


class SuggestTests(unittest.TestCase):
    """Coordinates and a goal must give the same physical changes as the recipe proven in the game."""

    def signal_case(self, temp, edit=None):
        data = panel_reading("215375:1", rules.REAL["r127"]["road_graph"])
        if edit:
            edit(data)
        signals = {**rules.REAL["r127"]["signals"], "status": "OK"}
        return data, folder_with(temp, "j1712_704", data, signals)

    def test_protected_left_repeats_the_field_left_and_kerb_steps_then_the_signal_steps(self):
        graph = rules.REAL["r127"]["road_graph"]
        with tempfile.TemporaryDirectory() as temp:
            data, root = self.signal_case(temp)
            recipe, warnings = live.suggest(graph, root, [1712, 704], "protected_left", pedestrian=True)
        self.assertEqual([], warnings)
        self.assertEqual(["lanes", "initialize", "pedestrian", "protected"], list(recipe["stages"]))
        self.assertEqual({"j1712_704": {"position": [1712.0, 704.0], "arms": 4}}, recipe["junctions"])

        def kept(cases):
            """Which exits each changed lane has after the game-like write, however the change is expressed."""
            written, sources = data, []
            for case in cases:
                change = live._lane_change(case, written)
                sources.append(traffic.lane_source(change))
                written = rules.write(written, change, rules.plan(written, change))
            return {source: sorted((row["turn"], rules.ref(row["to"])) for row in rules.exits(written, source))
                    for source in sources}

        field = [case for case in RECIPE["stages"]["lanes"] if case["junction"] == "signals"] + RECIPE["stages"]["kerb"]
        self.assertEqual(kept(field), kept(recipe["stages"]["lanes"]))
        ids = [case["id"] for case in recipe["stages"]["lanes"]]
        self.assertEqual(ids, sorted(ids, key=lambda word: "-KERB-" in word))  # 先左后右
        report = recipe["report"]
        self.assertEqual(len(ids) + 6, len(report))  # 路口和目标、车道阶段、每条车道一行、三个信号阶段、车道说明
        self.assertEqual("路口(1712, 704)，目标：保护左转（左转单独放行）和独立行人（行人单独过街）", report[0])
        self.assertIn("去掉 直行（1 条出口车道）", report[2])
        self.assertTrue(any("右转（只进最外侧出口车道，通 1 条出口车道）；去掉 右转里的另外" in line for line in report), report)
        self.assertEqual(["第 2 步，先让这个灯口由模组接管，左转让行通过", "第 3 步，行人单独一段绿灯，车全停，周期会变长",
                          "第 4 步，左转单独放行：左转有自己的绿灯，和它冲突的车流这时停着"], report[-4:-1])
        self.assertFalse(any("SIG-" in line or "KERB-" in line for line in report), report)  # 市长看的话，不带步骤编号
        self.assertEqual([{"operation": "initializePermittedTurns"}, {"operation": "exclusivePedestrian", "enabled": True},
                          {"operation": "protectedTurn", "enabled": True}],
                         [recipe["stages"][stage][0]["changes"] for stage in ("initialize", "pedestrian", "protected")])
        self.assertEqual(recipe["junctions"].keys(), live.locate(recipe, graph).keys())

    def test_protected_left_is_refused_with_the_reason_when_no_other_lane_keeps_straight(self):
        def only_the_left_lane_goes_straight(data):
            north = next(row["edge"] for row in data["approaches"] if row["bearing"] == 0.0)
            first = next(row["lane"] for row in data["lanes"]
                         if row["edge"] == north and row.get("lateralOrderIncoming") == 1)
            data["connections"] = [row for row in data["connections"] if row["turn"] != "straight"
                                   or row["from"]["edge"] != north or row["from"]["lane"] == first]

        with tempfile.TemporaryDirectory() as temp:
            _, root = self.signal_case(temp, only_the_left_lane_goes_straight)
            with self.assertRaisesRegex(live.LiveError, "N 进口：没有别的车道保留直行"):
                live.suggest(rules.REAL["r127"]["road_graph"], root, [1712, 704], "protected_left")
            with self.assertRaisesRegex(live.LiveError, "红绿灯"):
                live.suggest(rules.REAL["r127"]["road_graph"], root, [1712, 704], "yield", ["N"])
            stages = live.suggest(rules.REAL["r127"]["road_graph"], root, [1712, 704], "exclusive_pedestrian")[0]["stages"]
            self.assertEqual(["initialize", "pedestrian"], list(stages))

    def test_bus_lanes_and_bus_exits_never_take_over_a_turn(self):
        def bus(data, bearing, place, incoming=True):
            key = "lateralOrderIncoming" if incoming else "lateralOrderOutgoing"
            edge = arm(data, bearing)
            rows = sorted((row for row in data["lanes"] if row["edge"] == edge and row["incoming"] is incoming),
                          key=lambda row: row[key])
            rows[place]["use"] = "transit"

        graph = rules.REAL["r127"]["road_graph"]
        refused = (  # 公交专用道是唯一还能直行、右转的车道时，不能当它接手
            ("protected_left", None, lambda data: bus(data, 90.0, -1), "E 进口：没有别的车道保留直行"),
            ("right_only", ["E"], lambda data: bus(data, 90.0, -1), "最右的社会车道没有右转"))
        for goal, approach, edit, reason in refused:
            with self.subTest(goal=goal), tempfile.TemporaryDirectory() as temp:
                _, root = self.signal_case(temp, edit)
                with self.assertRaisesRegex(live.LiveError, reason):
                    live.suggest(graph, root, [1712, 704], goal, approach)

        def bus_outside_a_right_lane(data):
            share_right(data, keep_straight=True)
            bus(data, 0.0, -1)

        with tempfile.TemporaryDirectory() as temp:
            data, root = self.signal_case(temp, bus_outside_a_right_lane)
            recipe, warnings = live.suggest(graph, root, [1712, 704], "protected_left")
        self.assertEqual(["N 进口最右是公交专用或限行车道，右转按社会车道里最靠右的一条办"], warnings)
        changed = {live._lane_change(case, data).get("lane", live._lane_change(case, data).get("fromLane"))
                   for case in recipe["stages"]["lanes"]}
        self.assertNotIn(19, changed)  # 公交专用道本身不动

        def bus_exit(data):
            bus(data, 90.0, -1, incoming=False)

        with tempfile.TemporaryDirectory() as temp:  # 通公交专用出口的直行不算有车道接手
            _, root = self.signal_case(temp, bus_exit)
            with self.assertRaisesRegex(live.LiveError, "W 进口：没有别的车道保留直行"):
                live.suggest(graph, root, [1712, 704], "protected_left")

    def test_a_second_right_turn_lane_is_narrowed_too_or_the_junction_is_refused(self):
        graph = rules.REAL["r127"]["road_graph"]

        def after(data, recipe):
            for case in recipe["stages"]["lanes"]:
                change = live._lane_change(case, data)
                data = rules.write(data, change, rules.plan(data, change))
            edge = arm(data, 0.0)
            return sorted(row["turn"] for row in rules.exits(data, (edge, 4))), rules.exits(data, (edge, 4))

        for keep_straight, outer, turns, warning in (
                (True, True, ["straight"], "N 进口左起第 2 条车道去掉右转，右转只走最靠右的那条"),
                (False, True, ["right"], "N 进口有两条车道右转进同一条出口车道，会在出口汇合"),
                (False, False, None, "内侧右转车道只能右转，又没有通最外侧出口车道的去向")):
            with self.subTest(keep_straight=keep_straight, outer=outer), tempfile.TemporaryDirectory() as temp:
                data, root = self.signal_case(temp, lambda data: share_right(data, keep_straight, outer))
                if turns is None:
                    with self.assertRaisesRegex(live.LiveError, warning):
                        live.suggest(graph, root, [1712, 704], "protected_left")
                    continue
                recipe, warnings = live.suggest(graph, root, [1712, 704], "protected_left")
                self.assertEqual([warning], warnings)
                left = after(data, recipe)
                self.assertEqual(turns, left[0])

    def test_reasons_are_said_before_anything_is_drafted(self):
        graph = rules.REAL["r127"]["road_graph"]
        with tempfile.TemporaryDirectory() as temp:
            for goal in ("protected_left", "exclusive_pedestrian", "protected_left_off", "pedestrian_off"):
                with self.subTest(goal=goal), self.assertRaisesRegex(live.LiveError, "没有红绿灯"):
                    live.suggest(graph, Path(temp), [1592, 472], goal)
            with self.assertRaisesRegex(live.LiveError, "先跑 traffic_live.py locate --at=1712,704"):
                live.suggest(graph, Path(temp), [1712, 704], "protected_left")
            root = Path(temp)
            for session, code in (({"nextTrafficScene": "scene.3"}, 2),
                                  ({"nextTrafficScene": "scene.3", "trafficRuntimeProfile": traffic.CITY_PROFILE}, 0),
                                  ({"trafficIsolationMode": traffic.SAME_ROOT_ISOLATION}, 0)):  # 测试档重载核对
                (root / "snapshot.json").write_text(json.dumps({"road_graph": graph, "state": {"session": session}}),
                                                    encoding="utf-8")
                with self.subTest(session=session), patch.object(live, "dump_json") as shown:
                    self.assertEqual(code, live.main(["locate", "--snapshot", str(root / "snapshot.json"),
                                                      "--observations", str(root / "made"), "--at=1712,704"]))
                if code:
                    self.assertIn("现在装的桥不能写交通设置", shown.call_args.args[0]["detail"])
            self.assertTrue((root / "made").is_dir())  # 列出的命令靠重定向落盘

    def test_goals_that_turn_things_back(self):
        graph = rules.REAL["r127"]["road_graph"]
        junction = rules.PanelJunction().without_shared_straights()
        config = {"pattern": "ProtectedTurns", "patternFlags": 0, "mode": 0, "pedestrianMode": "Exclusive"}
        signals = deepcopy({**rules.REAL["r127"]["signals"], "status": "OK"})
        signals["data"].update(
            configuration=config, phaseConfiguration=config, coordination=None,
            phaseImpact=signals["data"]["bootstrapProposal"]["impact"],
            generatedPhasePlan=junction.generated(protected=True, exclusive=True)[0],
            phaseProposals=[{"operation": "protectedTurn", "enabled": False, "proposed": {**config, "pattern": "PermittedTurns"}},
                            {"operation": "exclusivePedestrian", "enabled": False,
                             "proposed": {**config, "pedestrianMode": "WithTraffic"}}])
        data = panel_reading("215375:1", graph)
        with tempfile.TemporaryDirectory() as temp:
            root = folder_with(temp, "j1712_704", data, signals)
            for goal, operation, step in (("protected_left_off", "protectedTurn", "SIG-PROT-OFF"),
                                          ("pedestrian_off", "exclusivePedestrian", "SIG-PED-OFF")):
                with self.subTest(goal=goal):
                    recipe, warnings = live.suggest(graph, root, [1712, 704], goal, revision=9)
                    (cases,) = recipe["stages"].values()
                    self.assertEqual([("TL-1712_704-r9-" + step, {"operation": operation, "enabled": False})],
                                     [(case["id"], case["changes"]) for case in cases])
                    self.assertEqual(goal == "protected_left_off", any("左转专用车道" in line for line in warnings))
            folder_with(temp, "j1712_704", data, {**rules.REAL["r127"]["signals"], "status": "OK"})
            with self.assertRaisesRegex(live.LiveError, "已经是目标状态"):
                live.suggest(graph, root, [1712, 704], "protected_left_off")

        data = rules.REAL["r129"]["lanes"]["yield"]["data"]
        spot = RECIPE["junctions"]["yield"]["position"]
        change = live._lane_change(RECIPE["stages"]["lanes"][0], data)
        yielding = rules.write(data, change, rules.plan(data, change))
        with tempfile.TemporaryDirectory() as temp:
            root = folder_with(temp, "j1592_472", yielding)
            recipe, _ = live.suggest(rules.REAL["r129"]["road_graph"], root, spot, "priority_default", ["W"])
            (case,), = recipe["stages"].values()
            self.assertEqual({**change, "priority": "default"}, live._lane_change(case, yielding))
            folder_with(temp, "j1592_472", data)
            with self.assertRaisesRegex(live.LiveError, "已经是目标状态"):
                live.suggest(rules.REAL["r129"]["road_graph"], root, spot, "priority_default", ["W"])

    def test_the_report_says_when_part_of_the_goal_is_already_in_place(self):
        graph = rules.REAL["r127"]["road_graph"]
        with tempfile.TemporaryDirectory() as temp:
            data, _ = self.signal_case(temp)
            signals = deepcopy(rules.REAL["r127"]["signals"])
            signals["data"]["configuration"] = signals["data"]["phaseConfiguration"] = {
                **signals["data"]["bootstrapProposal"]["proposed"], "pedestrianMode": "Exclusive"}
            signals["data"]["phaseProposals"] = [{"operation": "protectedTurn", "enabled": True, "proposed": {
                **signals["data"]["phaseConfiguration"], "pattern": "ProtectedTurns", "patternFlags": 18}}]
            signals["data"]["phaseImpact"] = signals["data"]["bootstrapProposal"]["impact"]
            signals["data"]["generatedPhasePlan"] = signals["data"]["bootstrapProposal"]["beforeGenerated"]
            root = folder_with(temp, "j1712_704", data, {**signals, "status": "OK"})
            with patch.object(traffic, "signal_test_proposal", return_value={}):
                recipe, _ = live.suggest(graph, root, [1712, 704], "protected_left", pedestrian=True)
        self.assertEqual(["lanes", "protected"], list(recipe["stages"]))  # 已到位的阶段不进配方，也不报批写入
        self.assertIn("行人单独一段绿灯：已经是这样，不用改", recipe["report"])

    def test_readings_with_unresolved_connections_are_not_used_as_complete(self):
        """The bridge answers OK with a partial table; the two missing left turns must not read as "no left turn"."""
        graph = rules.REAL["r127"]["road_graph"]
        with tempfile.TemporaryDirectory() as temp:
            data, root = self.signal_case(temp)
            traffic.lane_reading(data)
            recipe, _ = live.suggest(graph, root, [1712, 704], "drop_turn", ["N"], turn="left")
            edge = arm(data, 0.0)
            lost = [row for row in data["connections"] if row["from"]["edge"] == edge and row["turn"] == "left"]
            data["connections"] = [row for row in data["connections"] if row not in lost]
            data.update(roadConnectionsComplete=False, unresolvedRoadConnections=[{"laneEntity": "70:1"}])
            folder_with(temp, "j1712_704", data)
            for goal, turn in (("drop_turn", "left"), ("right_only", None)):
                with self.subTest(goal=goal), self.assertRaisesRegex(live.LiveError, "读数不完整.*70:1"):
                    live.suggest(graph, root, [1712, 704], goal, ["N"], turn=turn)
            with self.assertRaisesRegex(live.LiveError, "读数不完整.*70:1"):
                live.draft(recipe, "drop_turn", {"road_graph": graph, "save_id": "city", "run_id": "run", "revision": 1,
                                                 "synthetic": False}, root, root / "plans", "partial")
            self.assertFalse((root / "plans").exists())
        with self.assertRaisesRegex(ValueError, "unresolved.*70:1"):
            traffic.lane_reading(data)

    def test_drop_turn_takes_one_turn_away_and_refuses_to_strand_a_lane(self):
        graph = rules.REAL["r127"]["road_graph"]

        def run(turn, lane=None, side="S"):
            return live.suggest(graph, root, [1712, 704], "drop_turn", [side], turn=turn, lane=lane)

        with tempfile.TemporaryDirectory() as temp:
            data, root = self.signal_case(temp)
            recipe, warnings = run("left")
            (case,) = recipe["stages"]["drop_turn"]
            change = live._lane_change(case, data)
            rows = rules.exits(rules.write(data, change, rules.plan(data, change)), traffic.lane_source(change))
            self.assertEqual(["straight", "uturn"], sorted({row["turn"] for row in rows}))  # 只少左转
            self.assertEqual(["改完这个进口不能再左转"], warnings)
            self.assertEqual("TL-1712_704-r0-DROP-LEFT-S-1", case["id"])
            self.assertEqual("traffic-drop-left-1712_704-S", recipe["proposal_prefix"])
            self.assertEqual("路口(1712, 704)，目标：S 进口禁左转", recipe["report"][0])
            recipe, warnings = run("right", lane=3)  # 这条车道还有直行，可以只禁它的右转
            self.assertEqual(["改完这个进口不能再右转"], warnings)
            self.assertEqual("traffic-drop-right-1712_704-S-lane3", recipe["proposal_prefix"])
            for turn, lane, reason in (("straight", None, "左起第 2 条车道去掉直行后没有任何去向"),
                                       ("left", 2, "已经是这样，不用改：S 进口左起第 2 条车道没有左转"),
                                       ("left", 9, "S 进口只有 3 条车道")):
                with self.subTest(turn=turn, lane=lane), self.assertRaisesRegex(live.LiveError, reason):
                    run(turn, lane)
            with self.assertRaisesRegex(live.LiveError, "要用 --turn"):
                run(None)
            with self.assertRaisesRegex(live.LiveError, "只用于 --goal drop_turn"):
                live.suggest(graph, root, [1712, 704], "right_only", ["S"], turn="left")
            recipe, warnings = run("straight", lane=1)  # 进口还有别的车道直行，不告警
            self.assertEqual([], warnings)
        data = rules.REAL["r129"]["lanes"]["yield"]["data"]  # (1592,472) 南进口是一条左转加直行的车道
        with tempfile.TemporaryDirectory() as temp:
            recipe, _ = live.suggest(rules.REAL["r129"]["road_graph"], folder_with(temp, "j1592_472", data),
                                     RECIPE["junctions"]["yield"]["position"], "drop_turn", ["S"], turn="left")
            (case,) = recipe["stages"]["drop_turn"]
            change = live._lane_change(case, data)
        self.assertEqual(("connection", False), (change["kind"], change["enabled"]))
        self.assertIsNotNone(traffic.lane_test_proposal(data, change))

    def test_the_approve_command_stops_in_bash_until_the_mayor_words_are_filled_in(self):
        made = live.follow_ups({"stages": {"priority": []}}, "priority",
                               {"base": "b.json", "plan": "p.json", "work_order": "w-p1.json", "changes": [{"id": "A"}]},
                               {"save_id": "city", "run_id": "city-r9", "revision": 9, "synthetic": False},
                               {"snapshot": Path("s.json"), "observations": Path("o"), "recipe": Path("禁 左.json")})
        approve = made["离线（主控或采数员）"][1].replace("python -X utf8 scripts/city_plan.py approve", "echo RAN")
        bash = shutil.which("bash")
        if not bash or "system32" in bash.lower():
            self.skipTest("Git Bash 不在 PATH 上")

        def run(command):
            return subprocess.run([bash, "-s"], input=(command + "\n").encode("utf-8"), capture_output=True)

        empty = run(approve)
        self.assertNotEqual(0, empty.returncode)
        self.assertEqual(b"", empty.stdout)
        self.assertIn("请先填市长批这个路口的原话", empty.stderr.decode("utf-8", "replace"))
        filled = run(approve.replace("MAYOR=''", "MAYOR='批了，就 按这个办'"))
        self.assertEqual(0, filled.returncode)
        self.assertIn("批了，就 按这个办（配方 禁 左.json）", filled.stdout.decode("utf-8", "replace"))

    def test_draft_prints_the_rest_of_the_commands_for_each_role(self):
        graph = rules.REAL["r127"]["road_graph"]
        snapshot = {"save_id": "city", "run_id": "city-r9", "revision": 9, "synthetic": False, "road_graph": graph,
                    "state": {"session": {"nextTrafficScene": "scene.3", "trafficRuntimeProfile": traffic.CITY_PROFILE}}}
        envelope = {**rules.REAL["r127"]["signals"], "schema": 1, "status": "OK", "sessionGuid": "city",
                    "runtimeProfile": traffic.CITY_PROFILE}
        data = panel_reading("215375:1", graph)
        for row in data["lanes"]:
            row.setdefault("nativePriority", "default")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            (root / "lanes-j1712_704.json").write_text(
                json.dumps({**envelope, "kind": "lanes", "data": data}), encoding="utf-8")
            (root / "signals-j1712_704.json").write_text(json.dumps(envelope), encoding="utf-8")
            base = ["--snapshot", str(root / "snapshot.json"), "--observations", temp]
            with patch.object(live, "dump_json") as shown:
                self.assertEqual(0, live.main(["suggest", *base, "--at=1712,704", "--goal", "protected_left",
                                               "--out", str(root / "recipe.json")]))
                draft = ["draft", *base, "--recipe", str(root / "recipe.json"), "--stage", "lanes",
                         "--out", str(root / "plans")]
                self.assertEqual(0, live.main(draft), shown.call_args.args[0])
                self.assertEqual(2, live.main(draft))
            suggested, made, again = (call.args[0] for call in shown.call_args_list)
        self.assertIn("--stage lanes --out 'logs/plans'", suggested["next"][0])
        self.assertIn("--proposal", again["detail"])
        ids = made["steps"]
        self.assertTrue(made["review"].endswith("-r9-lanes.review.json"), made["review"])
        offline, builder, undo, reads, later = made["commands"].values()
        self.assertIn("plan_parts.py merge --plan", offline[0])
        self.assertTrue(offline[1].startswith("MAYOR=''; python -X utf8 scripts/city_plan.py approve "), offline[1])
        self.assertTrue(offline[1].endswith(
            "--evidence \"${MAYOR:?请先填市长批这个路口的原话}\"'（配方 recipe.json）'"), offline[1])
        self.assertIn("plan_executor.py compile", builder[0])
        order = root / "work-orders" / "traffic-protected-left-1712_704-r9-lanes-p1.json"
        self.assertIn(f"traffic-refresh --wo '{order.resolve().as_posix()}' --op {ids[0]} --lock-token $T", builder[1])
        self.assertIn("--save-id 'city' --run-id 'city-r9'", builder[1])
        self.assertIn(f"--wo-id '{order.stem}' --synthetic false --revision 9", builder[1])
        self.assertTrue(builder[1].endswith("work_order_lock.py release --token $T"))
        self.assertIn(f"release-tools/z3/run.py 1 {' '.join(ids)} --wo ", builder[2])
        self.assertTrue(builder[2].endswith("--stop-on-refusal"))
        self.assertIn(f"for op in {' '.join(reversed(ids))}; do ", undo[0])
        self.assertNotIn("break", undo[0])  # 没发出的步骤撤销会报错，不能因此漏撤前面做成的
        self.assertIn("next_feed.py signals --live --node 215375:1 --scene scene.3", reads[0])
        self.assertIn("--stage initialize", later[0])
        # 输出是 JSON：只有带市长原话的 approve 行用双引号，其余命令不带要转义的字符
        self.assertFalse(any('"' in line or "\\" in line for group in made["commands"].values() for line in group
                             if line != offline[1]))

    def test_draft_keeps_the_old_output_for_the_test_save(self):
        graph = rules.REAL["r129"]["road_graph"]
        snapshot = {"save_id": "field-test", "run_id": "field-test-r9", "revision": 9, "synthetic": False, "road_graph": graph,
                    "state": {"session": {"trafficRuntimeProfile": traffic.ISOLATED_PROFILE}}}
        envelope = {"schema": 1, "status": "OK", "sessionGuid": "city", "runtimeProfile": traffic.ISOLATED_PROFILE}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            readings = {name: rules.REAL["r129"]["lanes"][name] for name in ("connection", "right", "yield")}
            readings["signals"] = {**readings["yield"], "node": "215377:1",
                                   "data": rules.PanelJunction().lane_reading("215377:1", graph)}
            for name, reading in readings.items():
                (root / f"lanes-{name}.json").write_text(json.dumps({**reading, **envelope}), encoding="utf-8")
            with patch.object(live, "dump_json") as shown:
                code = live.main(["draft", "--snapshot", str(root / "snapshot.json"), "--observations", temp,
                                  "--stage", "lanes", "--out", str(root / "plans")])
        made = shown.call_args.args[0]
        self.assertEqual(0, code, made)
        self.assertNotIn("commands", made)
        self.assertEqual([case["id"] for case in RECIPE["stages"]["lanes"]], [row["id"] for row in made["changes"]])

    def test_yield_and_right_only_match_the_field_changes_and_say_what_is_lost(self):
        graph = rules.REAL["r129"]["road_graph"]
        for name, goal, approach, case in (("yield", "yield", ["W"], 0), ("right", "right_only", ["1576,904"], 2)):
            data = rules.REAL["r129"]["lanes"][name]["data"]
            spot = RECIPE["junctions"][name]["position"]
            with self.subTest(goal=goal), tempfile.TemporaryDirectory() as temp:
                root = folder_with(temp, f"j{spot[0]:.0f}_{spot[1]:.0f}", data)
                recipe, warnings = live.suggest(graph, root, spot, goal, approach)
                (stage, cases), = recipe["stages"].items()
                self.assertEqual([live._lane_change(RECIPE["stages"]["lanes"][case], data)],
                                 [live._lane_change(row, data) for row in cases])
                self.assertEqual(["改完这个进口不能再左转"] if goal == "right_only" else [], warnings)

    def test_commands_find_a_junction_by_coordinate_and_never_overwrite_a_recipe(self):
        graph = rules.REAL["r129"]["road_graph"]
        snapshot = {"road_graph": graph, "state": {"session": {"nextTrafficScene": "scene.3",
                                                           "trafficRuntimeProfile": traffic.CITY_PROFILE}}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            folder_with(temp, "j1592_472", rules.REAL["r129"]["lanes"]["yield"]["data"])
            base = ["--snapshot", str(root / "snapshot.json"), "--observations", temp]
            with patch.object(live, "dump_json") as shown:
                self.assertEqual(0, live.main(["locate", *base, "--at=1594,470"]))
                made = ["suggest", *base, "--at", "1592,472", "--goal", "yield", "--approach", "W",
                        "--out", str(root / "recipe.json")]
                self.assertEqual(0, live.main(made))
                first = (root / "recipe.json").read_bytes()
                self.assertEqual(2, live.main(made))
            found = shown.call_args_list[0].args[0]
            self.assertEqual(("990414:1", False), (found["junction"]["node"], found["junction"]["traffic_lights"]))
            self.assertEqual(1, len(found["read"]))  # 没有红绿灯就不列信号读数
            self.assertIn("lanes --live --node 990414:1 --scene scene.3", found["read"][0])
            self.assertEqual(first, (root / "recipe.json").read_bytes())
        with self.assertRaisesRegex(live.LiveError, "没有唯一路口"):
            live.junction_at(graph, [1650.0, 600.0])


class LiveDraftTests(unittest.TestCase):
    def test_junctions_are_found_by_position_on_both_real_loads(self):
        for load, nodes in EXPECTED.items():
            with self.subTest(load=load):
                self.assertEqual(nodes, live.locate(RECIPE, rules.REAL[load]["road_graph"]))
        # The number that meant the signal junction on r127 belongs to another junction on r129.
        self.assertIn(215375, [row["node"]["index"] for row in rules.REAL["r129"]["road_graph"]["junctions"]])

    def test_moved_missing_or_reshaped_junction_is_refused(self):
        for change in ({"position": {"x": 1712.5, "y": 379.0, "z": 704.0}}, {"roadsConnected": 3}):
            graph = deepcopy(rules.REAL["r129"]["road_graph"])
            next(row for row in graph["junctions"] if row["node"]["index"] == 215377).update(change)
            with self.subTest(change=change), self.assertRaisesRegex(live.LiveError, "signals"):
                live.locate(RECIPE, graph)

    def test_real_loads_give_the_same_physical_change_with_their_own_numbers(self):
        for case in RECIPE["stages"]["lanes"][:3]:
            sides = []
            for load in ("r127", "r129"):
                reading = rules.REAL[load]["lanes"][case["junction"]]
                roads, nodes = reload.graph({"road_graph": rules.REAL[load]["road_graph"]})
                shapes = reload.arm_rows(roads, nodes[reading["node"]], reading["node"], reading["data"])
                data = deepcopy(reading["data"])
                for row in (*data["lanes"], *data["connections"]):
                    row.setdefault("pathMethodMask", rules.SHARED)  # the r127 bridge did not report path modes yet
                change = live._lane_change(case, data)
                self.assertTrue(traffic.isolated_change("lanes", change), change)
                ends = [traffic.lane_source(change)]
                ends += [(row["edge"], row["lane"]) for row in change.get("targets", [])]
                ends += [(change["toEdge"], change["toLane"])] if "toEdge" in change else []
                sides.append((shapes, ends))
            (old, first), (new, second) = sides
            with self.subTest(case=case["id"]):
                self.assertNotEqual(first, second)
                for (edge, lane), (other, number) in zip(first, second, strict=True):
                    self.assertTrue(reload.match_arm(old[edge], new[other]))
                    self.assertEqual(lane, number)

    def test_r129_numbers_match_the_approved_field_work_order(self):
        yields, connection, right = (live._lane_change(case, rules.REAL["r129"]["lanes"][case["junction"]]["data"])
                                     for case in RECIPE["stages"]["lanes"][:3])
        self.assertEqual({"kind": "priority", "edge": "432358:1", "lane": 3, "priority": "yield"}, yields)
        self.assertEqual({"kind": "connection", "fromEdge": "432619:1", "fromLane": 5, "toEdge": "432636:1", "toLane": 5,
                          "enabled": False}, connection)
        self.assertEqual({"kind": "rows", "edge": "432728:1", "lane": 3, "targets": [
            {"edge": "434162:1", "lane": 2, "methods": 16386, "unsafe": False}]}, right)

    def test_left_lanes_lose_only_their_straight_exit_while_a_neighbour_keeps_one(self):
        junction = rules.PanelJunction()
        data = junction.lane_reading("215377:1", rules.REAL["r129"]["road_graph"])
        cases = [case for case in RECIPE["stages"]["lanes"] if case["junction"] == "signals"]
        sources = set()
        for case in cases:
            change = live._lane_change(case, data)
            source = traffic.lane_source(change)
            sources.add(source)
            planned = rules.plan(data, change)
            self.assertEqual(["straight"], [next(move["turn"] for move in rules.exits(data, source) if move["to"] == {
                "edge": row["edge"], "lane": row["lane"]}) for row in planned["removed"]])
            data = rules.write(data, change, planned)
            self.assertEqual({"left", "uturn"}, {row["turn"] for row in rules.exits(data, source)})
        self.assertEqual(4, len({edge for edge, _ in sources}))
        case, original = cases[0], junction.lane_reading("215377:1", rules.REAL["r129"]["road_graph"])
        source = traffic.lane_source(live._lane_change(case, original))
        original["connections"] = [row for row in original["connections"]
                                   if row["turn"] != "straight" or rules.ref(row["from"]) == source]
        with self.assertRaisesRegex(live.LiveError, "没有别的车道保留"):
            live._lane_change(case, original)

    def test_kerb_lanes_keep_straight_and_only_the_outermost_right_exit(self):
        """A right turn into an inner exit lane crosses the opposing protected left turn that has green with it."""
        data = rules.PanelJunction().lane_reading("215377:1", rules.REAL["r129"]["road_graph"])
        centre, roads, dropped = RECIPE["junctions"]["signals"]["position"], set(), 0
        for case in RECIPE["stages"]["kerb"]:
            change = live._lane_change(case, data)
            self.assertTrue(traffic.isolated_change("lanes", change), change)
            source = traffic.lane_source(change)
            roads.add(source[0])
            rights = [row for row in rules.exits(data, source) if row["turn"] == "right"]
            offsets = [abs(a - b) for a, b in zip(case["from"], centre)]
            axis = offsets.index(max(offsets))  # the exit road runs across, so its lanes differ along the approach axis
            data = rules.write(data, change, rules.plan(data, change))
            left = rules.exits(data, source)
            self.assertEqual(["right", "straight"], sorted(row["turn"] for row in left))
            kept = next(row for row in left if row["turn"] == "right")
            self.assertEqual(max(abs(row["path"][-1][axis] - centre[axis]) for row in rights),
                             abs(kept["path"][-1][axis] - centre[axis]))
            dropped += len(rights) - 1
        self.assertEqual((4, 6), (len(roads), dropped))

    def test_draft_command_writes_reviewable_files_once_and_never_authorizes(self):
        snapshot = {"save_id": "field-test", "run_id": "field-test-r9", "revision": "9", "synthetic": False,
                    "road_graph": rules.REAL["r129"]["road_graph"]}
        envelope = {"schema": 1, "status": "OK", "sessionGuid": "city", "runtimeProfile": traffic.ISOLATED_PROFILE,
                    "isolationMode": traffic.SAME_ROOT_ISOLATION}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("connection", "right", "yield"):
                (root / f"lanes-{name}.json").write_text(
                    json.dumps({**envelope, **rules.REAL["r129"]["lanes"][name]}), encoding="utf-8")
            signals = rules.PanelJunction().lane_reading("215377:1", rules.REAL["r129"]["road_graph"])
            (root / "lanes-signals.json").write_text(json.dumps(
                {**envelope, **rules.REAL["r129"]["lanes"]["yield"], "node": "215377:1", "data": signals}), encoding="utf-8")
            made = live.draft(RECIPE, "lanes", snapshot, root, root / "plans", "field")
            self.assertEqual([case["id"] for case in RECIPE["stages"]["lanes"]], [row["id"] for row in made["changes"]])
            part = json.loads(Path(made["part"]).read_text(encoding="utf-8"))
            self.assertEqual(part["base_sha256"], city_plan.plan_sha256(city_plan.load_plan(made["base"])))
            self.assertTrue(all(traffic.valid_plan_control(item) for item in part["set"]["traffic_controls"]))
            self.assertFalse(Path(made["plan"]).exists())  # merging and the mayor's approval stay separate commands
            with self.assertRaises(FileExistsError):
                live.draft(RECIPE, "lanes", snapshot, root, root / "plans", "field")
            (root / "lanes-yield.json").write_text(json.dumps(
                {**envelope, **rules.REAL["r127"]["lanes"]["yield"]}), encoding="utf-8")
            with self.assertRaisesRegex(live.LiveError, "990414:1"):
                live.draft(RECIPE, "lanes", snapshot, root, root / "plans", "other")


if __name__ == "__main__":
    unittest.main()
