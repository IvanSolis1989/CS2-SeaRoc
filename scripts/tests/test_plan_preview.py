"""plan_executor.py preview 的离线测试：用施工执行器测试里的假桥，不连游戏。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_preview as pp  # noqa: E402
import work_order_lock  # noqa: E402
import sim_hold  # noqa: E402
import test_rework as rework  # noqa: E402
from test_city_plan import BRANCH, rework_plan, sample, work  # noqa: E402
from test_plan_executor import ExecutorCase, xz  # noqa: E402


class PreviewCase(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.audit(run_id="snap-1")
        self.out = self.dir / "out.json"
        self.write_plan(self.small_plan())
        self.city.speed, self.city.stride = 2.0, 100  # 开始时游戏在跑

    def look(self, **options) -> str:
        """默认预演 L1、L2 两段路。"""
        if not {"phase", "draft"} & set(options):
            options.setdefault("ids", ["L1", "L2"])
        self.finished, text = pp.preview(self.plan_path, self.out, transport=self.city, **options)
        return text

    def refused(self, **options) -> pp.Stop:
        with self.assertRaises(pp.Stop) as caught:
            self.look(**options)
        self.assertEqual(self.city.posts, [])
        return caught.exception

    def record(self) -> dict:
        return json.loads(self.out.read_text(encoding="utf-8"))

    def row(self, op: str, variant: int = 0) -> dict:
        return self.record()["variants"][variant]["rows"][op]

    def rewrite(self, path: str, change) -> None:
        """改掉假桥对某条路由的回执：change(请求, 回执) 返回新回执，元组是 (状态, 正文)。"""
        plain = self.city.post

        def post(route: str, q: dict):
            reply = plain(route, q)
            return change(q, reply) if route == path else reply
        patcher = patch.object(self.city, "post", post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def network_posts(self) -> int:
        return sum(path == pp.NETWORK for path, _ in self.city.posts)


class SafetyTests(PreviewCase):
    def test_only_previews_are_sent_then_speed_and_lock_are_given_back(self):
        text = self.look(phase=1)
        self.assertEqual({path for path, _ in self.city.formal()}, {"/sim/control"})
        self.assertEqual((self.city.nets, self.city.speed, self.lock_path.exists()), ([], 2.0, False))
        self.assertFalse((self.dir / "work-orders").exists())
        self.assertTrue(self.finished)
        self.assertIn("revision 1｜游戏时刻 2027-01-03 12:00", text.splitlines()[0])

    def test_12_without_native_capability_cannot_use_legacy_resume(self):
        get = self.city.get

        def missing_capability(path, query):
            if path == "/ping":
                return {"ok": True, "version": "0.9.0-searoc.12", "capabilities": []}
            return get(path, query)

        with patch.object(self.city, "get", side_effect=missing_capability):
            self.look(phase=1)
        self.assertTrue(self.finished)
        self.assertIsNone(self.record()["stop"])
        self.assertEqual(self.record()["simulation_handoff"]["code"], "PREVIEW_BRIDGE_UNVERIFIED")
        self.assertEqual(self.city.formal(), [("/sim/control", {"paused": "true"})])
        self.assertEqual(self.city.speed, 0)

    def test_gate_refuses_every_route_that_is_not_a_listed_preview(self):
        self.assertLessEqual(pp.PREVIEW_POSTS, bridge_guard.PREVIEW_POST_PATHS)
        self.assertTrue(all(path.startswith("/build/preview/") for path in pp.PREVIEW_POSTS))
        gate = pp._Gate("token", self.city, pp.PREVIEW_POSTS)
        for path in sorted(bridge_guard.MUTATING_POST_PATHS - pp.PREVIEW_POSTS):
            with self.assertRaises(pe.Halt) as caught:
                gate.call("POST", path, {"dryRun": "true"})
            self.assertEqual(caught.exception.code, "NOT_A_PREVIEW")
        self.assertEqual(self.city.posts, [])

    def test_red_audit_does_not_stop_a_preview(self):
        self.audit(run_id="snap-1", build_allowed=False, build_blockers=["JAM"])
        self.look()
        self.assertEqual(self.record()["variants"][0]["state"], pp.OK)

    def test_busy_lock_is_left_alone(self):
        held = work_order_lock.acquire(save_id="sample-plan-save", run_id="snap-1", wo_id="other", synthetic=True, revision=1, lock_path=self.lock_path)
        self.assertEqual(self.refused().code, "LOCK_BUSY")
        self.assertEqual(work_order_lock.read_lock(self.lock_path)["token"], held["token"])

    def test_paused_game_stays_paused(self):
        self.city.speed = 0
        self.assertIn("保持暂停", self.look())
        self.assertEqual((self.city.speed, self.city.formal()), (0, []))

    def test_changed_city_keeps_the_game_paused_and_is_not_resumed_as_done(self):
        self.city.unlisted = {pp.NETWORK}
        self.city.preview = {"verdict": "failed", "unchanged": {"status": "CHANGED", "changed": ["netEdges: 1 -> 2"]}}
        text = self.look()
        self.assertIn("PREVIEW_LEFT_TRACE", text)
        self.assertEqual((self.finished, self.city.speed, self.lock_path.exists()), (False, 0, False))
        self.assertEqual(self.record()["variants"][0]["rows"], {})

    def test_unsettled_pause_is_still_given_back(self):
        with patch.object(sim_hold.Hold, "seconds", lambda _: 0), patch.object(sim_hold, "SETTLE_TRIES", 0):
            text = self.look()
        self.assertIn("GAME_NOT_PAUSED", text)
        self.assertIn("已恢复原速度", text)
        self.assertEqual((self.finished, self.city.speed, self.lock_path.exists()), (False, 2.0, False))

    def test_failed_resume_tells_the_speed_it_had(self):
        self.rewrite("/sim/control", lambda q, reply: (500, {"error": "x"}) if "speed" in q else reply)
        self.assertIn("原来是 2 倍速", self.look())

    def test_busy_bridge_stops_without_blaming_the_plan_and_resumes(self):
        busy = [True]
        self.rewrite(pp.NETWORK, lambda _, reply: (409, {"error": "a grid job is running; nothing was built"}) if busy[0] else reply)
        with patch.object(pe, "TOOL_WAIT_S", 0):
            text = self.look()
        self.assertIn("BRIDGE_BUSY", text)
        self.assertIn("同一条命令", text.splitlines()[-1])
        self.assertEqual((self.finished, self.city.speed, self.record()["variants"][0]["rows"]), (False, 2.0, {}))
        busy[0] = False
        self.assertIn("过 2", self.look())
        self.assertTrue(self.finished)

    def test_locked_prefab_is_a_refusal_not_a_busy_bridge(self):
        self.city.has_network = False
        self.rewrite(pp.CONNECT, lambda *_: (409, {"error": "prefab 'Small Road' is locked (milestone not reached)"}))
        self.look(ids=["L2"])
        self.assertEqual(self.row("L2#1")["state"], pp.FAIL)

    def test_other_files_are_not_overwritten(self):
        self.out.write_text("{}", encoding="utf-8")
        self.assertEqual(self.refused().code, "OUT_IN_USE")
        self.assertEqual(self.out.read_text(encoding="utf-8"), "{}")


class VariantTests(PreviewCase):
    vary = {"vary": [{"id": "N3", "dx": [0, 20], "elev": {"from": 0, "to": 10, "step": 5}}]}

    def test_every_combination_is_previewed_and_the_plain_plan_only_once(self):
        text = self.look(vary=self.vary)
        labels = [v["label"] for v in self.record()["variants"]]
        self.assertEqual(len(labels), 6)
        self.assertEqual((labels[0], labels[-1]), ("原样", "N3 dx=20 elev=10"))
        moved = self.record()["variants"][-1]["params"]["L2#1"]
        node = next(n for n in self.small_plan()["nodes"] if n["id"] == "N3")
        self.assertEqual((moved["x2"], moved["e2"]), (node["x"] + 20, 10))
        self.assertIn("共 6 个变体（含原样）：过 6", text)

    def test_best_variants_come_first_and_reasons_are_counted(self):
        bad = self.small_plan()["nodes"][2]["x"]
        plain = self.city.lay

        def steep(segments, preview):
            self.city.steep = {"L2#1"} if any(s["end"]["x"] == bad for s in segments) else set()
            return plain(segments, preview)
        with patch.object(self.city, "lay", steep):
            lines = self.look(vary=[{"id": "N3", "dx": [16]}]).splitlines()
        self.assertTrue(lines[2].startswith("过 #1 N3 dx=16"), lines)
        self.assertTrue(lines[3].startswith("不过 #0 原样｜L2#1 太陡"), lines)
        self.assertIn("太陡 1", lines[4])

    def test_too_many_variants_are_counted_before_anything_is_sent(self):
        stop = self.refused(vary=[{"id": "N3", "dx": {"from": 0, "to": 100, "step": 1}, "dz": [0, 8]}])
        self.assertEqual(stop.code, "TOO_MANY_VARIANTS")
        self.assertIn("202 个变体", stop.why)

    def test_fields_that_do_not_fit_are_named(self):
        for vary, word in (([{"id": "L1", "control_dx": [4]}], "直线没有控制点"), ([{"id": "N3", "x": [1]}], "delev"),
                           ([{"id": "N3", "dx": ["n * 2"]}], "数字列表"), ([{"id": "NOPE", "dx": [1]}], "NOPE")):
            stop = self.refused(vary=vary)
            self.assertEqual(stop.code, "BAD_VARY")
            self.assertIn(word, stop.why)

    def test_time_limit_resumes_with_the_same_out_file(self):
        with patch.object(pp._Look, "spent", lambda look: self.network_posts() >= 2):
            text = self.look(vary=self.vary)
        self.assertIn("还有 4 个没跑", text)
        self.assertIn("再跑一次", text)
        self.assertEqual((self.finished, self.city.speed, self.network_posts()), (False, 2.0, 2))
        self.look(vary=self.vary)
        self.assertEqual((self.finished, self.network_posts()), (True, 6))

    def test_long_pause_lets_the_game_run_between_variants(self):
        with patch.object(pe, "HOLD_S", 0):
            self.look(vary=self.vary)
        speeds = [q for path, q in self.city.posts if path == "/sim/control"]
        self.assertGreater(sum("speed" in q for q in speeds), 1)
        self.assertEqual({path for path, _ in self.city.formal()}, {"/sim/control"})

    def test_output_stays_short_with_the_most_variants(self):
        self.city.steep = {"L1#1", "L2#1"}
        text = self.look(vary=[{"ids": ["N2", "N3"], "dx": {"from": 1, "to": 200, "step": 1}}])
        self.assertLessEqual(len(text.splitlines()), 20)
        self.assertLessEqual(len(text.encode("utf-8")), 3072)
        self.assertEqual(len(self.record()["variants"]), 201)


class SelectionTests(PreviewCase):
    def test_draft_adds_and_replaces_without_touching_the_plan(self):
        before = self.plan_path.read_bytes()
        draft = {"nodes": [{"id": "X1", "x": 700, "z": 300}], "links": [
            {"id": "LX", "net": "road", "prefab": "Small Road", "from": "N3", "to": "X1"}]}
        self.look(draft=draft)
        self.assertEqual([v["steps"] for v in self.record()["variants"]], [["LX#1"]])
        self.assertEqual(self.plan_path.read_bytes(), before)
        self.look(draft={"agent": "road-network-agent", "set": draft})  # 分块文件也认
        self.assertEqual(self.record()["chosen"], ["LX"])
        self.assertEqual(pp.merge_draft(self.small_plan(), {"remove": {"links": ["L2"]}})[0]["links"], self.small_plan()["links"][:1])

    def test_node_means_the_links_on_it_and_unknown_ids_are_refused(self):
        self.look(ids=["N3"])
        self.assertEqual(self.record()["variants"][0]["steps"], ["L2#1"])
        self.city.posts.clear()
        self.assertEqual(self.refused(ids=["L9"]).code, "UNKNOWN_ID")

    def test_built_steps_are_not_previewed_again(self):
        steps = pe._plan_steps(self.small_plan(), 1)
        p = next(s["params"] for s in steps if s["op_id"] == "L1#1")
        self.city.add_net(p["prefab"], [(p["x1"], p["z1"]), (p["x2"], p["z2"])])
        self.look()
        self.assertEqual(self.row("L1#1")["notes"], ["现场已建成"])
        self.assertEqual([q["prefab"] for path, q in self.city.posts if path == pp.CONNECT], ["Small Road"])


class JudgeTests(PreviewCase):
    def middle(self) -> dict:
        p = next(s["params"] for s in pe._plan_steps(self.small_plan(), 1) if s["op_id"] == "L2#1")
        return xz((p["x1"] + p["x2"]) / 2, (p["z1"] + p["z2"]) / 2)

    def house(self, prefab: str, kind: str) -> None:
        at = self.middle()
        self.city.houses = [{"index": 41, "version": 1, "prefab": prefab, "position": at, "building": True}]
        self.city.buildings = [{"entity": {"index": 41, "version": 1}, "prefab": prefab, "position": at, "kind": kind}]

    def test_grown_buildings_in_the_way_do_not_fail_a_variant(self):
        self.house("EU_ResidentialLow01_L1_2x2", "residential")
        self.city.refuses = True
        text = self.look()
        self.assertEqual(self.row("L2#1")["state"], pp.OK)
        self.assertEqual(self.record()["variants"][0]["demolish"], {"growable": 1})
        self.assertIn("自长建筑1", text)
        self.assertNotIn("/build/demolish", [path for path, _ in self.city.posts])
        self.assertTrue(self.city.buildings)

    def test_facility_in_the_way_fails(self):
        self.house("ElementarySchool01", "school")
        self.city.refuses = True
        self.look()
        self.assertEqual(self.row("L2#1")["state"], pp.FAIL)
        self.assertEqual([d["kind"] for d in self.row("L2#1")["demolish"]], ["critical"])

    def test_bridge_without_the_preview_is_unknown_not_a_pass(self):
        self.city.has_preview = False
        text = self.look()
        self.assertEqual({r["state"] for r in self.record()["variants"][0]["rows"].values()}, {pp.UNKNOWN})
        self.assertIn("过 0，不知道 2", text)

    def test_end_beside_a_road_at_another_level_fails_but_a_dead_end_does_not(self):
        p = next(s["params"] for s in pe._plan_steps(self.small_plan(), 1) if s["op_id"] == "L2#1")
        self.look()
        self.assertEqual((self.row("L2#1")["state"], self.row("L2#1")["joins"][1]["note"]), (pp.OK, "旁边没有路，是断头"))
        self.city.add_net("Large Road", [(p["x2"], p["z2"]), (p["x2"] + 90, p["z2"] + 90)])
        for end in ("start", "end"):
            self.city.nets[0][end]["y"] = 130
        with patch.object(pp._Look, "snaps_alone", lambda *_: False):
            self.look(vary=[{"id": "N3", "elev": [0]}])
        self.assertIn("没接上，多半是标高差", "".join(self.row("L2#1")["why"]))

    def test_joined_ends_are_listed(self):
        p = next(s["params"] for s in pe._plan_steps(self.small_plan(), 1) if s["op_id"] == "L2#1")
        self.city.add_net("Large Road", [(p["x2"], p["z2"]), (p["x2"] + 90, p["z2"] + 90)])
        text = self.look(ids=["L2"])
        self.assertEqual([end["joined"] for end in self.row("L2#1")["joins"]], [False, True])
        self.assertIn("接上 1/2 端", text)

    def roads(self, count: int) -> list[dict]:
        """要拆的现有道路，清单里的写法。"""
        for i in range(count):
            self.city.add_net("Small Road", [(4000 + i * 50, 4000), (4040 + i * 50, 4000)])
        return [{**net["road"], "prefab": "Small Road", "position": xz(net["start"]["x"] + 20, 4000)} for net in self.city.nets]

    def test_single_step_with_a_cut_list_is_unknown_and_says_how_many_are_missing(self):
        items = self.roads(20)
        self.rewrite(pp.CONNECT, lambda _, reply: {**reply, "verdict": "needs_approval", "zoning": {"occupiedCells": 0},
                                                   "willDemolish": {"count": 35, "items": items, "truncated": True}})
        text = self.look(ids=["L2"])
        self.assertEqual(self.row("L2#1")["state"], pp.UNKNOWN)
        self.assertIn("还差 15 项", text)
        self.assertNotIn("写回分块", text)
        self.assertEqual(self.network_posts(), 9)  # 单段也分截补过

    def test_batch_list_that_cannot_be_completed_is_unknown(self):
        items = self.roads(20)

        def cut(q: dict, reply: dict) -> dict:
            reply["segments"][0].update(willDemolish=items, willDemolishCount=70)
            return {**reply, "verdict": "needs_approval", "zoning": {"occupiedCells": 0}, "willDemolish": {"count": 70, "items": items, "truncated": True}}
        self.rewrite(pp.NETWORK, cut)
        text = self.look()
        self.assertEqual(self.row("L1#1")["state"], pp.UNKNOWN)
        self.assertIn("还差 50 项", text)
        self.assertNotIn("写回分块", text)

    def test_other_truncated_marks_are_unknown_too(self):
        for extra in ({"result": {"deleted": [], "deletedCount": 0, "deletedTruncated": True}}, {"demolition": {"truncated": True}}):
            self.city.preview = {"verdict": "pass", **extra}
            self.city.has_network = False
            self.look(ids=["L2"])
            self.assertEqual(self.row("L2#1")["state"], pp.UNKNOWN, extra)

    def test_unlisted_warnings_are_unknown(self):
        self.city.has_network = False
        self.city.preview = {"verdict": "pass", "warnings": [{"type": "Foo"}] * 20, "warningCount": 31}
        self.assertIn("还有 11 条警告没列出来", self.look(ids=["L2"]))
        self.assertEqual(self.row("L2#1")["state"], pp.UNKNOWN)

    def test_something_close_but_different_on_site_fails_like_the_executor(self):
        p = next(s["params"] for s in pe._plan_steps(self.small_plan(), 1) if s["op_id"] == "L2#1")
        self.city.add_net("Large Road", [(p["x1"], p["z1"] + 4), (p["x2"], p["z2"] + 4)])
        text = self.look(ids=["L2"])
        self.assertEqual(self.row("L2#1")["state"], pp.FAIL)
        self.assertIn("执行器会停工", text)
        self.assertNotIn("写回分块", text)

    def test_no_road_access_waits_only_for_a_new_road_nearby(self):
        self.rewrite("/build/preview/place", lambda _, reply: {**reply, "warnings": [{"type": "NoRoadAccess", "position": None}], "warningCount": 1})
        link, shed = self.small_plan()["links"][0], next(f for f in sample()["facilities"] if f["id"] == "F4")
        ends = [next(n for n in self.small_plan()["nodes"] if n["id"] == link[end]) for end in ("from", "to")]
        x, z = ((ends[0][k] + ends[1][k]) / 2 for k in ("x", "z"))
        for away, state in ((40, pp.UNKNOWN), (400, pp.FAIL)):
            free = {"id": "F9", "phase": 1, "service": shed["service"], "prefab": shed["prefab"], "place": "free", "x": x, "z": z + away, "rotation": 0}
            self.look(draft={"links": [link], "facilities": [free], "prefabs": sample()["prefabs"]})
            self.assertEqual(self.row("F9")["state"], state, away)
        self.assertIn("接不上路", self.row("F9")["why"][0])

    def rework(self, new_z: float) -> None:
        plan = rework_plan(work("RW1", "demolish", BRANCH), nodes=[{"id": "A1", "x": -600, "z": new_z}, {"id": "A2", "x": -400, "z": new_z}],
                           links=[{"id": "LN", "net": "road", "prefab": "Medium Road", "from": "A1", "to": "A2", "phase": 1}])
        plan["prefabs"].update(self.small_plan()["prefabs"])
        self.write_plan(plan)
        self.city.add_net("Small Road", [(-600, 200), (-400, 200)])
        self.city.add_net("Small Road", [(-500, 190), (-500, 260)])
        self.old, self.other = (next(e for e in self.city.edges() if e["start"]["x"] == x) for x in (-600, -500))

    def test_overlap_with_a_road_torn_down_earlier_waits_but_any_other_overlap_fails(self):
        self.rework(215)
        self.city.has_network = False
        for hit, state in ((self.old, pp.UNKNOWN), (self.other, pp.FAIL)):
            error = {"type": "OverlapExisting", "position": None, "entity": {**hit["road"], "prefab": hit["prefab"]}}
            self.rewrite(pp.CONNECT, lambda _, reply, error=error: {**reply, "verdict": "blocked", "errors": [error], "errorCount": 1})
            self.look(ids=["RW1", "LN"])
            self.assertEqual(self.row("LN#1")["state"], state)
        self.assertIn("和现有东西重叠", self.row("LN#1")["why"][0])

    def test_new_road_on_the_line_of_one_torn_down_earlier_waits(self):
        self.rework(203)
        self.look(ids=["RW1", "LN"])
        self.assertEqual(self.row("LN#1")["state"], pp.UNKNOWN)
        self.assertIn("RW1", self.row("LN#1")["why"][0])

    def test_outside_bought_land_waits_only_for_land_the_same_draft_buys_first(self):
        self.write_plan(self.small_plan(tiles=[{"id": "TB1", "phase": 1, "tiles": [[1000, 500]]}]))
        self.city.has_network = False
        plain, edges = self.city.get, [-700, 200, 300, 2100]  # L2 从 x=0 走到 480，压着三块地；TB1 买最东边那块
        for owned, at, state in (((1, 1, 0), 480, pp.UNKNOWN), ((1, 0, 0), 480, pp.FAIL),  # 中间那块没打算买
                                 ((1, 1, 0), 9000, pp.FAIL), ((1, 1, 1), 480, pp.FAIL)):  # 报错在地图外；地早就买了
            tiles = [{"entity": {"index": i, "version": 1}, "owned": bool(own), "bounds": {"minX": a, "maxX": b, "minZ": -700, "maxZ": 1100}}
                     for i, (own, a, b) in enumerate(zip(owned, edges, edges[1:]))]
            self.rewrite(pp.CONNECT, lambda q, reply, at=at: reply if q["x2"] == "0.0" else {
                **reply, "verdict": "blocked", "errors": [{"type": "ExceedsCityLimits", "position": xz(at, 0)}], "errorCount": 1})
            with patch.object(self.city, "get", lambda path, q, tiles=tiles: (
                    {"totalMatches": 3, "tiles": tiles} if path == "/city/tiles/list" else plain(path, q))):
                self.look(phase=1)
            row = self.row("L2#1")
            self.assertEqual(row["state"], state, (owned, at, row))
            self.assertEqual("TB1" in row["why"][0], state == pp.UNKNOWN)
        self.assertEqual(self.row("L1#1")["state"], pp.OK)

    def test_things_that_wait_for_the_same_draft_are_unknown(self):
        self.write_plan(sample())
        self.look(phase=2)
        rows = self.record()["variants"][0]["rows"]
        line = next(line for line in sample()["transit"])
        self.assertEqual(rows[line["id"]]["state"], pp.UNKNOWN)
        self.assertIn(line["stops"][0], rows[line["id"]]["why"][0])


class CommandTests(PreviewCase):
    def test_executor_passes_the_command_on_and_says_what_to_do_next(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = pe.main(["preview", "--plan", str(self.plan_path), "--ids", "L9", "--out", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("UNKNOWN_ID", printed.getvalue())
        self.assertIn("下一步：", printed.getvalue())


class ReworkPreviewTests(rework.ReworkCase):
    """拆除、搬迁和环岛只走预演路由；没有预演的单列出来。"""

    def look(self, *, ids: list[str] | None = None, **fields) -> dict:
        plan = self.plan(**fields)
        self.write_plan(plan)
        self.audit(run_id="snap-1")
        out = self.dir / "look.json"
        selection = {"ids": ids} if ids else {"phase": 1}
        finished, self.text = pp.preview(self.plan_path, out, transport=self.city, **selection)
        self.assertTrue(finished, self.text)
        posts = {path for path, _ in self.city.posts}
        self.assertLessEqual(posts, {*pp.PREVIEW_POSTS, *pp.SIM_POSTS})
        return json.loads(out.read_text(encoding="utf-8"))

    def test_removals_and_moves_are_previewed_and_the_gates_listed(self) -> None:
        self.city.add_net("Small Water Pipe", [(-600, 500), (-400, 500)], flowPercent=None)
        pipe = rework.removal("net", "Small Water Pipe", net="pipe", item_id="RM3", segments=[{"prefab": "Small Water Pipe", "from": [-600, 500], "to": [-400, 500]}])
        self.city.stops = [{"entity": {"index": 80, "version": 1}, "type": "bus", "prefab": "BusStop01", "position": xz(-480, 208), "lines": []}]
        seen = self.look(relocations=[rework.move()], removals=[rework.removal("tree", "PineTree01", (-450, 100)), pipe, rework.removal("stop", "BusStop01", (-480, 208), "RM4", type="bus")])
        rows = seen["variants"][0]["rows"]
        self.assertEqual({op: row["state"] for op, row in rows.items()}, {"MV1": "过", "MV1#old": "过", "RM1": "过", "RM3": "过", "RM4": "不知道"}, rows)
        self.assertEqual([d["kind"] for d in rows["MV1#old"]["demolish"]], ["critical"])
        self.assertIn("这一步没有预演", rows["RM4"]["why"][0])
        self.assertEqual(seen["no_preview"], ["MV1#ready", "RM3#closed", "MV1#closed"])
        self.assertIn("另有 3 步没有预演可跑", self.text)

    def test_what_comes_down_with_it_fails_and_a_unique_one_waits_for_the_old(self) -> None:
        self.city.collateral = [{"index": 5, "version": 1, "prefab": "Small Road", "position": xz(0, 0)}]
        school = rework.removal("building", rework.SCHOOL, (-500, 300), service="education")
        self.assertEqual(self.look(removals=[school])["variants"][0]["rows"]["RM1"]["state"], "不过")
        self.setUp()
        self.city.buildings[0] = rework.placed(6, rework.TOWER, -500, 300)
        rows = self.look(relocations=[rework.move(prefab=rework.TOWER)])["variants"][0]["rows"]
        self.assertEqual((rows["MV1"]["state"], rows["MV1#old"]["state"]), ("不知道", "过"), rows)
        self.assertIn("MV1#old", rows["MV1"]["why"][0])

    def test_widening_waits_only_for_moves_in_earlier_phases(self) -> None:
        self.city.add_net("Small Road", [(-700, 274), (-300, 274)])
        old = self.city.thing("1")
        collateral = {**old["entity"], "prefab": rework.SCHOOL, "position": old["position"], "building": True}
        post = self.city.post

        def listing(path: str, params: dict):
            self.city.condemned = [collateral] if path == "/build/preview/road/replace" and self.city.thing("1") else []
            return post(path, params)

        self.city.post = listing
        for ids in (["MV1", "W1"], ["W1"]):
            for move_phase, widen_phase, outcome in ((1, 2, pp.UNKNOWN), (1, 1, pp.FAIL), (2, 1, pp.FAIL)):
                with self.subTest(ids=ids, move=move_phase, widen=widen_phase):
                    entries = self.look(ids=ids, relocations=[rework.move(phase=move_phase)], roadworks=[rework.widen(phase=widen_phase)])
                    rows = entries["variants"][0]["rows"]
                    self.assertEqual(rows["W1"]["state"], outcome, rows)
                    self.assertIn("MV1", rows["W1"]["why"][0])
                    self.assertEqual("MV1#old" in rows, "MV1" in ids)
        self.city.buildings.remove(old)
        entries = self.look(ids=["W1"], relocations=[rework.move()], roadworks=[rework.widen(phase=2)])
        self.assertEqual(entries["variants"][0]["rows"]["W1"]["state"], pp.OK)

    def test_ring_is_previewed_and_its_cuts_are_listed(self) -> None:
        for points in ([(-600, 0), (0, 0)], [(0, 0), (300, 0)], [(0, 0), (0, 300)], [(0, -300), (0, 0)]):
            self.city.add_net("Medium Road", points)
        legs = rework.plan_rework.suggest_legs(self.city.snapshot(1), (0, 0), 40, rework.city_plan)
        seen = self.look(roundabouts=[rework.ring(legs=legs)])
        self.assertEqual(sorted(seen["variants"][0]["rows"]), [f"RB1/a{k}#1" for k in range(8)])
        self.assertEqual(len(seen["no_preview"]), 9)  # 4 段短腿、4 处路口控制、1 处核对
        self.assertIn("另有 9 步没有预演可跑", self.text)


if __name__ == "__main__":
    unittest.main()
