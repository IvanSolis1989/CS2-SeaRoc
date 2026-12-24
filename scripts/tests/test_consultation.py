"""会诊记录核对：该请的局、依据原文、条件了结、红队，以及哪些分期不追溯。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent_runs  # noqa: E402
import city_plan  # noqa: E402
import consultation as cs  # noqa: E402

BOOK = "# 册\n\n## 3. 规则\n\n### 3.1 灯控路口之间最小间距的取值和降级办法\n\n- **次干路**灯控路口相隔 `150 m` 以上，不足时先降级。\n\n### 3.2 线形\n\n- 主干路用直线和弧线，不留折角，转向处画相切的弧。\n"


class ConsultationTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("docs/manual", "docs/agents", "logs/plans", "logs/work-orders"):
            (self.root / name).mkdir(parents=True)
        registry = json.loads((cs.ROOT / "docs" / "agents" / "REGISTRY.json").read_text(encoding="utf-8"))["agents"]
        (self.root / "docs/agents/REGISTRY.json").write_text(json.dumps({"agents": registry}), encoding="utf-8")
        for agent in registry.values():
            if agent["book"] != "none":
                (self.root / "docs/manual" / agent["book"]).write_text(BOOK, encoding="utf-8")
        (self.root / "logs/plans/card.md").write_text("提案卡", encoding="utf-8")
        self.books = {name: agent["book"] for name, agent in registry.items()}
        for name in registry:
            self.dispatch(name, name)
        self.plan_path = self.root / "logs/plans/p.json"
        self.plan = {"proposal_id": "p", "phases": [{"no": 1}, {"no": 2}], "nodes": [{"id": "A", "x": 0, "z": 0}, {"id": "B", "x": 4000, "z": 0}],
                     "links": [{"id": "L", "phase": 1, "net": "road", "from": "A", "to": "B"}], "grids": [], "facilities": [], "transit": [],
                     "zones": [{"id": "Z", "phase": 2, "zone": "Industrial Manufacturing", "density": "low", "rect": [0, 0, 600, 600]}]}

    def dispatch(self, agent_id: str, kind: str, text: str = BOOK, asked: dict | None = None, failed: bool = False,
                 raw: str | None = None) -> None:
        """一次派单留下的本机记录：默认是读自己的分册，结果每行带行号。"""
        folder = self.root / "home/.claude/projects/proj/sid/subagents"
        folder.mkdir(parents=True, exist_ok=True)
        shown = raw or "\n".join(f"{n}\t{line}" for n, line in enumerate(text.splitlines(), 1))
        call = {"type": "tool_use", "id": "t1", "input": asked or {"file_path": f"D:\\docs\\manual\\{self.books.get(kind)}"}}
        back = {"type": "tool_result", "tool_use_id": "t1", "is_error": failed, "content": [{"type": "text", "text": shown}]}
        (folder / f"agent-{agent_id}.jsonl").write_text(
            "".join(json.dumps({"message": {"content": [block]}}, ensure_ascii=False) + "\n" for block in (call, back)), encoding="utf-8")
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps({"agentType": kind}), encoding="utf-8")

    def test_codex_and_opencode_runs_count_too(self):
        """另外两个客户端的派单记录同样认角色、认看过的原文。"""
        home, uid = self.root / "home", "01a2949f-bdda-7302-a0e6-cd3a9eafe39f"
        folder = home / ".codex/sessions/2026/12/24"
        folder.mkdir(parents=True)
        wrapped = json.dumps({"output": BOOK}, ensure_ascii=False)  # 代码模式把命令输出再包一层 JSON
        rows = [{"type": "session_meta", "payload": {"agent_role": "road-network-agent", "agent_path": "/root/road"}},
                {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "c", "input": "Get-Content 01.md"}},
                {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c", "output": [{"type": "input_text", "text": wrapped}]}}]
        (folder / f"rollout-2026-12-24T01-00-00-{uid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        store = home / ".local/share/opencode"
        store.mkdir(parents=True)
        db = sqlite3.connect(store / "opencode.db")
        db.execute("CREATE TABLE session_v2 (id TEXT, parent_id TEXT, agent TEXT)")
        db.execute("CREATE TABLE session_part (session_id TEXT, type TEXT, data TEXT)")
        db.execute("INSERT INTO session_v2 VALUES ('ses_ab1', 'ses_main', 'road-network-agent'), ('ses_main', NULL, 'cs2-director')")
        numbered = "\n".join(f"{n}: {line}" for n, line in enumerate(BOOK.splitlines(), 1))
        db.execute("INSERT INTO session_part VALUES ('ses_ab1', 'tool', ?)",
                   (json.dumps({"state": {"input": {"path": "01.md"}, "content": [{"type": "text", "text": numbered}]}}, ensure_ascii=False),))
        db.commit()
        db.close()
        wanted = cs._plain(BOOK)
        for agent_id in (uid, "/root/road", "ses_ab1"):
            with self.subTest(agent_id=agent_id):
                role, [(asked, seen)] = agent_runs.read(agent_id, home)
                self.assertEqual(role, "road-network-agent")
                self.assertIn("01.md", asked)
                self.assertIn(wanted, cs._plain(seen))
        for missing in ("/root/other", "ses_main", "ses_zz", "../x", ""):
            self.assertIsNone(agent_runs.read(missing, home), missing)

    def test_reading_the_whole_folder_by_search_counts(self):
        agent = self.write()["entries"][0]["agent"]
        found = "\n".join(f"D:\\docs\\manual\\{self.books[agent]}:{n}:{line}" for n, line in enumerate(BOOK.splitlines(), 1))
        self.dispatch(agent, agent, asked={"path": "docs/manual", "pattern": "干路"}, raw=found)
        self.assertEqual(self.problems(), [])
        self.dispatch(agent, agent, asked={"file_path": "logs/plans/notes.md"}, raw=f"摘自 {self.books[agent]}\n{BOOK}")
        self.assertTrue(self.problems())  # 从抄了原文的笔记里看到，不算读过分册

    def write(self, **changes) -> dict:
        """两期都合格的一份记录，再按 changes 改。"""
        basis = [{"section": "3.1", "quote": "次干路灯控路口相隔 150 m 以上"}, {"section": "§3", "quote": "主干路用直线和弧线，不留折角"}]
        record = cs.template(self.plan, [1, 2], self.plan_path)
        for entry in record["entries"]:
            entry.update(basis=copy.deepcopy(basis), verdict="同意", card="logs/plans/card.md", agent_id=entry["agent"])
        record["redteam"] = [{"phases": [1, 2], "agent_id": "redteam-auditor", "report": "logs/plans/card.md", "p0": 0, "p1": 0, "notes": ""}]
        record["review"] = [{"phases": [1, 2], "agent_id": "plan-reviewer", "report": "logs/plans/card.md", "blockers": 0, "notes": ""}]
        record.update(changes)
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return record

    def problems(self, phases=(1, 2), **options) -> list[str]:
        return cs.check(self.plan, list(phases), self.plan_path, self.root, home=self.root / "home", **options)["problems"]

    def test_extractions_and_large_plans_call_in_the_industry_bureau(self):
        digest = cs.phase_digest(self.plan, 1)
        self.assertEqual(cs.phase_digest({**self.plan, "extractions": []}, 1), digest)  # 批过的老分期指纹不变
        dug = {**self.plan, "zones": [], "links": [], "extractions": [{"id": "X1", "phase": 2, "type": "ore"}]}
        major, wanted = cs.needs(dug, {2})
        self.assertEqual((major, list(wanted)), (["含资源开采区"], ["industry-resources-agent"]))
        homes = {"id": "H", "phase": 2, "zone": "Residential Low", "density": "low", "rect": [0, 0, 600, 600]}
        small = {**self.plan, "zones": [homes]}
        self.assertNotIn("industry-resources-agent", cs.needs(small, {2})[1])
        large = {**small, "zones": [homes, {**homes, "id": "H1", "phase": 1, "rect": [0, 0, 800, 1000]}]}
        self.assertIn("industry-resources-agent", cs.needs(large, {2})[1])

    def test_settings_removals_and_tiles_call_in_their_owners(self):
        extra = {"settings": [{"id": "S1", "phase": 2, "kind": "tax", "key": "Office", "value": 9},
                              {"id": "S2", "phase": 2, "kind": "policy", "key": "Combustion Engine Ban", "value": True}],
                 "removals": [{"id": "R", "phase": 2, "kind": "line", "type": "bus", "name": "旧线"}],
                 "tiles": [{"id": "M", "phase": 2, "tiles": [[0, 0]]}]}
        bare = {**self.plan, "zones": [], "links": [], "grids": [], "facilities": [], "transit": []}
        self.assertEqual(cs.phase_digest({**bare, **extra}, 1), cs.phase_digest(bare, 1))
        self.assertNotEqual(cs.phase_digest({**bare, **extra}, 2), cs.phase_digest(bare, 2))
        self.assertEqual(sorted(cs.needs({**bare, **extra}, {2})[1]), [
            "eco-resilience-agent", "economy-fiscal-agent", "landuse-housing-agent", "transit-rail-agent",
            "urban-design-perf-agent"])
        self.assertEqual(cs.needs(bare, {2})[1], {})

    def test_roadworks_and_upgrades_call_in_their_owners(self):
        bare = {**self.plan, "zones": [], "links": [], "grids": [], "facilities": [], "transit": []}
        work = {"id": "RW1", "phase": 2, "action": "demolish",
                "segments": [{"prefab": "Small Road", "from": [0, 0], "to": [100, 0]}]}
        plan = {**bare, "roadworks": [work]}
        self.assertEqual(cs.phase_digest(plan, 1), cs.phase_digest(bare, 1))
        self.assertNotEqual(cs.phase_digest(plan, 2), cs.phase_digest(bare, 2))
        major, wanted = cs.needs(plan, {2})
        self.assertEqual((major, sorted(wanted)), (["含现状道路改建或拆除"], [
            "economy-fiscal-agent", "road-network-agent", "traffic-control-agent"]))
        upgrade = {"id": "UP1", "phase": 2, "upgrades": ["trees"], "links": ["L1"]}
        self.assertEqual(cs.needs({**bare, "upgrades": [upgrade]}, {2}), ([], {"road-network-agent": "有道路升级"}))

    def test_air_water_freight_lines_and_dezones_call_in_their_owners(self):
        bare = {**self.plan, "zones": [], "links": [], "grids": [], "facilities": [], "transit": []}
        ship = {"id": "RT1", "phase": 2, "type": "ship", "cargo": True, "stops": ["@0,0", "@100,0"]}
        major, wanted = cs.needs({**bare, "transit": [ship]}, {2})
        self.assertIn("含机场、港口或轮渡", major)
        self.assertLessEqual({"aviation-maritime-agent", "freight-logistics-agent"}, set(wanted))
        freight = {**ship, "type": "train"}
        self.assertIn("freight-logistics-agent", cs.needs({**bare, "transit": [freight]}, {2})[1])
        dezone = {"id": "DZ1", "phase": 2, "rect": [0, 0, 80, 80], "from": ["Residential Low"]}
        plan = {**bare, "dezones": [dezone]}
        self.assertEqual(cs.phase_digest(plan, 1), cs.phase_digest(bare, 1))
        self.assertNotEqual(cs.phase_digest(plan, 2), cs.phase_digest(bare, 2))
        self.assertEqual(cs.needs(plan, {2}), ([], {"landuse-housing-agent": "退区"}))
        dezone["demolish"] = [{"prefab": "X", "at": [8, 8]}]
        major, wanted = cs.needs(plan, {2})
        self.assertEqual((major, sorted(wanted)), (["含退区拆楼"], ["economy-fiscal-agent", "landuse-housing-agent"]))

    def test_removing_a_rail_line_counts_as_major(self):
        bare = {**self.plan, "zones": [], "links": [], "grids": [], "facilities": [], "transit": []}
        for kind, major in (("metro", ["含轨道"]), ("train", ["含轨道"]), ("tram", ["含轨道"]), ("bus", [])):
            with self.subTest(kind=kind):
                plan = {**bare, "removals": [{"id": "R", "phase": 2, "kind": "line", "type": kind, "name": "旧线"}]}
                self.assertEqual(cs.needs(plan, {2})[0], major)

    def test_complete_record_passes_and_a_small_phase_needs_none(self):
        self.assertEqual(self.problems(), ["没有会诊记录；用 consultation.py template 生成"])
        self.write()
        self.assertEqual(self.problems(), [])
        self.plan["nodes"][1]["x"] = 800
        self.plan["zones"][0]["rect"] = [0, 0, 100, 100]
        self.assertFalse(cs.check(self.plan, [1, 2], self.plan_path, self.root)["required"])

    def test_what_is_missing_is_named(self):
        entry = self.write()["entries"][0]
        agent = entry["agent"]
        self.dispatch("generic", "general-purpose")
        self.dispatch("skipped", agent, "只看了目录")
        self.dispatch("echoed", agent, asked={"command": f"echo '{BOOK}' # {self.books[agent]}"})
        self.dispatch("other", agent, asked={"file_path": "logs/plans/old.consultation.json"})
        self.dispatch("failed", agent, failed=True)
        for name, change, word in (
                ("少请一个局", lambda r: r["entries"].pop(0), f"{agent} 没有会诊第 1 期"),
                ("只会诊了别的期", lambda r: r["entries"][0].update(phases=[2]), f"{agent} 没有会诊第 1 期"),
                ("原文是编的", lambda r: r["entries"][0]["basis"][0].update(quote="次干路灯控路口相隔 200 m 以上"), "找不到这句原文"),
                ("原文在别的小节", lambda r: r["entries"][0]["basis"][0].update(section="3.2"), "找不到这句原文"),
                ("没写是哪次派单", lambda r: r["entries"][0].update(agent_id=""), "没有写 agent_id"),
                ("派的是通用助手", lambda r: r["entries"][0].update(agent_id="generic"), "实际派的是 general-purpose"),
                ("那次派单没打开过这一节", lambda r: r["entries"][0].update(agent_id="skipped"), "读到过这句原文"),
                ("原文是自己打印出来的", lambda r: r["entries"][0].update(agent_id="echoed"), "读到过这句原文"),
                ("原文是从别的文件看来的", lambda r: r["entries"][0].update(agent_id="other"), "读到过这句原文"),
                ("读手册时出错了", lambda r: r["entries"][0].update(agent_id="failed"), "读到过这句原文"),
                ("拿标题当依据", lambda r: r["entries"][0]["basis"][0].update(quote="灯控路口之间最小间距的取值和降级办法"), "找不到这句原文"),
                ("同一句话截成两条", lambda r: r["entries"][0]["basis"][1].update(section="3.1", quote="干路灯控路口相隔 150 m 以上，不足"), "出自分册的同一条"),
                ("一句话前后各截一半", lambda r: r["entries"][0].update(basis=[{"section": "3.2", "quote": "主干路用直线和弧线，不留折角"}, {"section": "3.2", "quote": "转向处画相切的弧。"}]), "不足 12 个字"),
                ("没有这一节", lambda r: r["entries"][0]["basis"][0].update(section="9.9"), "没有小节 9.9"),
                ("同一句写两遍", lambda r: r["entries"][0].update(basis=[r["entries"][0]["basis"][0]] * 2), "只有 1 条"),
                ("有条件没了结", lambda r: r["entries"][0].update(verdict="有条件同意", conditions=[{"text": "加一个出口", "resolved": ""}]), "还没写怎么处理"),
                ("反对却没写理由", lambda r: r["entries"][0].update(verdict="反对"), "没有列出条件或反对的理由"),
                ("没有提案卡", lambda r: r["entries"][0].update(card="logs/plans/no.md"), "没有这份提案卡"),
                ("拿别的文件充提案卡", lambda r: r["entries"][0].update(card="docs/agents/REGISTRY.json"), "没有这份提案卡"),
                ("红队是别人冒充的", lambda r: r["redteam"][0].update(agent_id="generic"), "红队压测报告的派单"),
                ("红队 P0 没清零", lambda r: r["redteam"][0].update(p0=1), "P0没有清零"),
                ("审核有阻断项", lambda r: r["review"][0].update(blockers=2), "阻断项没有清零"),
                ("没过方案审核", lambda r: r.update(review=[]), "没有方案审核报告"),
                ("红队替审核员交差", lambda r: r["review"][0].update(agent_id="redteam-auditor"), "方案审核报告的派单"),
                ("没有红队报告", lambda r: r.update(redteam=[]), "没有红队压测报告")):
            with self.subTest(name):
                record = self.write()
                change(record)
                cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                self.assertTrue(any(word in p for p in self.problems()), self.problems())
                cs.record_path(self.plan, self.plan_path).unlink()

    def test_plan_changed_after_the_consultation_must_be_explained(self):
        self.write()
        self.plan["zones"][0]["rect"] = [0, 0, 700, 600]
        self.assertEqual(self.problems(), ["第 2 期会诊以后改过，changes_since 里没有写改了什么、请谁复看过"])
        cs.template(self.plan, [1, 2], self.plan_path)  # 补全模板不能顺手把指纹刷新掉
        self.assertEqual(len(self.problems()), 1)
        self.write(changes_since={"2": "工业框向东扩 100 m，工业局复看过"}, phase_sha256={"1": cs.phase_digest(self.plan, 1), "2": "会诊时的"})
        self.assertEqual(self.problems(), [])

    def test_a_later_phase_needs_its_own_entries_and_report(self):
        before = self.write()
        self.plan["phases"].append({"no": 3})
        self.plan["zones"].append({"id": "Z3", "phase": 3, "zone": "Residential Medium", "density": "medium", "rect": [0, 700, 600, 1300]})
        found = self.problems([3])
        self.assertIn("第 3 期没有红队压测报告", found)
        self.assertTrue(any("landuse-housing-agent 没有会诊第 3 期" in p for p in found), found)
        after = cs.template(self.plan, [3], self.plan_path)
        self.assertEqual(after["entries"][:len(before["entries"])], before["entries"])  # 只追加，不动旧条目
        self.assertEqual({no for e in after["entries"][len(before["entries"]):] for no in e["phases"]}, {3})
        self.assertEqual(self.problems([1, 2]), [])

    def test_a_repeated_consultation_replaces_the_failed_one(self):
        record = self.write()
        good = copy.deepcopy(record["entries"][0])
        record["entries"][0]["agent_id"] = "没派过"
        self.write(entries=record["entries"])
        path = cs.record_path(self.plan, self.plan_path)
        for entries, count in (([*record["entries"]], 1), ([*record["entries"], good], 0)):
            path.write_text(json.dumps({**record, "entries": entries}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(len(self.problems()) > 0, bool(count), self.problems())

    def test_approve_refuses_a_large_phase_without_consultation(self):
        def approve(*extra):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = city_plan.main(["approve", "--plan", str(self.plan_path), "--phases", "1", "2",
                                       "--approved-by", "市长", "--evidence", "对话", *extra])
            return code, out.getvalue()
        self.plan_path.write_text(json.dumps(self.plan, ensure_ascii=False), encoding="utf-8")
        target = self.plan_path.with_name(f"{self.plan['proposal_id']}.approval.json")
        with mock.patch.object(city_plan, "load_plan", return_value=self.plan), \
                mock.patch.object(city_plan, "_format_errors", return_value=[]), mock.patch.object(city_plan, "_check_tia"):
            code, text = approve()
            self.assertEqual(code, 2)
            self.assertIn("CONSULTATION_INCOMPLETE", text)
            self.assertFalse(target.exists())
            self.assertEqual(approve("--without-consultation", "  ")[0], 2)
            self.assertEqual(approve("--without-consultation", "这次免会诊")[0], 0)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["records"][-1]["consultation"]["waived"], "这次免会诊")
            passed = {"problems": [], "required": True, "file": "f", "sha256": "s", "agents": {"road-network-agent": "新路"}}
            with mock.patch.object(city_plan.consultation, "check", return_value=passed):
                self.assertEqual(approve()[0], 0)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["records"][-1]["consultation"],
                             {"file": "f", "sha256": "s", "agents": ["road-network-agent"]})

    def test_approved_content_is_not_asked_again_and_small_batches_add_up(self):
        zone = lambda no, x: {"id": f"Z{no}", "phase": no, "zone": "EU Residential Low", "density": "low", "rect": [x, 0, x + 400, 300]}
        self.plan = {"proposal_id": "p", "phases": [{"no": 1}, {"no": 2}, {"no": 3}], "nodes": [], "links": [], "grids": [],
                     "facilities": [], "transit": [], "zones": [zone(1, 0), zone(2, 500), zone(3, 1000)]}  # 每期 12 ha
        target = self.plan_path.with_name("p.approval.json")

        def approve(phases, *extra):
            self.plan_path.write_text(json.dumps(self.plan, ensure_ascii=False), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = city_plan.main(["approve", "--plan", str(self.plan_path), "--phases", *map(str, phases),
                                       "--approved-by", "市长", "--evidence", "对话", *extra])
            return code, out.getvalue()
        with mock.patch.object(city_plan, "_format_errors", return_value=[]), mock.patch.object(city_plan, "_check_tia"), \
                mock.patch.object(city_plan, "load_plan", side_effect=lambda path: self.plan):
            self.assertEqual(approve([1])[0], 0)  # 单期不到门槛
            zones = self.plan["zones"]
            self.plan["phases"].append({"no": 4})
            zones.append({**zone(4, 1500), "rect": [1500, 0, 1600, 100]})
            self.assertEqual(approve([4])[0], 0)  # 合起来仍不到门槛，此前登记的期不在本次 --phases 里
            self.assertEqual(set(json.loads(target.read_text(encoding="utf-8"))["below_threshold"]), {"1", "4"})
            del zones[-1], self.plan["phases"][-1]
            code, text = approve([3])
            self.assertEqual(code, 2)  # 和第 1 期合起来到了门槛
            self.assertIn("第 1、3 期要会诊（新划区 24 ha）", text)
            self.assertIn("--base", text)
            self.assertEqual(approve([1])[0], 0)  # 原样重登已批的不追溯
            self.assertEqual(approve([3], "--without-consultation", "这次免")[0], 0)
            self.assertFalse({"1", "3"} & set(json.loads(target.read_text(encoding="utf-8"))["below_threshold"]))  # 合并过的不再挂账
            self.assertEqual(approve([1, 3])[0], 0)
            self.plan["zones"][1]["rect"] = [500, 0, 1100, 600]  # 方案改版：第 2 期变大，第 1、3 期没动
            code, text = approve([2])
            self.assertEqual(code, 2)
            self.assertIn("第 2 期要会诊", text)
            self.assertEqual(approve([1, 3])[0], 0)  # 改版后没动过的分期仍算批过

    def test_node_order_is_not_content_and_a_large_plan_asks_tourism_and_aviation(self):
        swapped = {**self.plan, "nodes": list(reversed(self.plan["nodes"]))}
        self.assertEqual(cs.phase_digest(swapped, 1), cs.phase_digest(self.plan, 1))
        both = {"tourism-leisure-agent", "aviation-maritime-agent"}
        self.assertFalse(both & set(cs.needs(self.plan, {2})[1]))
        self.plan["zones"].append({"id": "Big", "phase": 2, "zone": "Commercial Low", "density": "low", "rect": [0, 700, 1000, 1700]})
        self.assertLessEqual(both, set(cs.needs(self.plan, {2})[1]))

    def test_metro_counts_as_rail_without_reopening_approved_phases(self):
        self.plan.update(links=[], zones=[{"id": "Z", "phase": 2, "zone": "Commercial Low", "density": "low", "rect": [0, 0, 300, 300]}],
                         transit=[{"id": "M", "phase": 1, "type": "metro"}])
        major, wanted = cs.needs(self.plan, {1})
        self.assertEqual((major, "transit-rail-agent" in wanted), (["含轨道"], True))
        self.assertEqual(cs.needs(self.plan, {2})[0], [])
        # 补上 metro 之前批过的地铁期：当时算没到门槛，两处都记着
        digest = cs.phase_digest(self.plan, 1)
        self.plan_path.with_name("p.approval.json").write_text(
            json.dumps({"plan_sha256": "旧版", "phases": [1], "approved_phases": {"1": digest}, "below_threshold": {"1": digest}}),
            encoding="utf-8")
        self.assertEqual(cs.fresh_phases(self.plan, [1], self.plan_path), [])
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [2])
        self.assertFalse(cs.check(self.plan, [1, 2], self.plan_path)["required"])
        self.plan["zones"][0]["density"] = "high"  # 新期自己要会诊，没到门槛的旧期照旧一起带上
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        self.plan["zones"][0]["density"] = "low"
        self.plan["zones"][0]["rect"] = [0, 0, 500, 500]  # 25 ha，面积自己到门槛
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        self.plan["zones"][0]["rect"] = [0, 0, 300, 500]  # 15 ha，加上旧期自己的 10 ha 才到门槛
        self.plan["zones"].append({"id": "Old", "phase": 1, "zone": "Commercial Low", "density": "low", "rect": [600, 0, 1100, 200]})
        digest = cs.phase_digest(self.plan, 1)
        self.plan_path.with_name("p.approval.json").write_text(
            json.dumps({"plan_sha256": "旧版", "phases": [1], "approved_phases": {"1": digest}, "below_threshold": {"1": digest}}),
            encoding="utf-8")
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        self.assertTrue(cs.check(self.plan, [1, 2], self.plan_path)["required"])

    def test_work_already_begun_or_approved_as_is_is_not_reopened(self):
        order = {"steps": [{"source": "L", "route": "/build/road/connect", "state": "ok"}]}
        file = self.root / "logs/work-orders/p-p1.json"
        file.write_text(json.dumps(order), encoding="utf-8")
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [2])
        order["steps"][0]["source"] = "OLD"  # 期号挪给了别的内容，旧工单不能顶用
        file.write_text(json.dumps(order), encoding="utf-8")
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        base = copy.deepcopy(self.plan)
        self.plan["zones"][0]["rect"] = [0, 0, 700, 600]
        approval = self.plan_path.with_name("p.approval.json")
        approval.write_text(json.dumps({"plan_sha256": city_plan.plan_sha256(base), "phases": [1]}), encoding="utf-8")
        kept = cs.approved_base(base, self.plan_path, self.plan, city_plan.plan_sha256)
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path, kept), [2])
        with self.assertRaisesRegex(ValueError, "BASE_NOT_APPROVED"):
            cs.approved_base(self.plan, self.plan_path, self.plan, city_plan.plan_sha256)


if __name__ == "__main__":
    unittest.main()
