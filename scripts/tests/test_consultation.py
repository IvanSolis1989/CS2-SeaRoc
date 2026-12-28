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
        self.plan = {"proposal_id": "p", "save_id": "city", "synthetic": False, "phases": [{"no": 1}, {"no": 2}],
                     "nodes": [{"id": "A", "x": 0, "z": 0}, {"id": "B", "x": 4000, "z": 0}],
                     "links": [{"id": "L", "phase": 1, "net": "road", "prefab": "Small Road", "from": "A", "to": "B"}], "grids": [],
                     "facilities": [], "transit": [{"id": "Metro", "phase": 1, "type": "metro", "stops": []}],
                     "zones": [{"id": "Z", "phase": 2, "zone": "Industrial Manufacturing", "density": "high", "rect": [0, 0, 600, 600]}]}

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
        record = cs.template(self.plan, [1, 2], self.plan_path, root=self.root, home=self.root / "home")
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
        self.assertNotIn("industry-resources-agent", cs.needs(large, {2})[1])  # 资源用地由 validate 的清单报缺
        self.assertIn("tourism-leisure-agent", cs.needs(large, {2})[1])  # 旅游区清单不查，仍请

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
        self.assertEqual((major, sorted(wanted)), (["含现状道路改建或拆除"], ["road-network-agent", "traffic-control-agent"]))
        upgrade = {"id": "UP1", "phase": 2, "upgrades": ["trees"], "links": ["L1"]}
        self.assertEqual(cs.needs({**bare, "upgrades": [upgrade]}, {2}), ([], {"road-network-agent": "有道路升级"}))
        tram = {**upgrade, "upgrades": ["tram"]}  # 给道路加电车轨按轨道算，归轨道公交局
        major, wanted = cs.needs({**bare, "upgrades": [tram]}, {2})
        self.assertEqual((major, sorted(wanted)), (["含轨道"], ["active-parking-agent", "transit-rail-agent"]))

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
        self.assertEqual((major, sorted(wanted)), ([], ["landuse-housing-agent"]))  # 拆的只能是自长建筑，不算大规模

    def test_small_but_genuinely_major_work_still_requires_consultation(self):
        self.plan["transit"].clear()
        self.plan["nodes"][1]["x"] = 300
        self.plan["links"][0].update(prefab="Highway", **{"class": "expressway"})
        self.assertEqual(cs.needs(self.plan, {1})[0], ["含快速路、匝道或立交"])
        self.plan["links"][0]["prefab"] = "Small Road"
        del self.plan["links"][0]["class"]
        self.plan["facilities"] = [{"id": "Port", "phase": 1, "prefab": "Cargo Harbor", "service": "cargo"}]
        self.assertEqual(cs.needs(self.plan, {1})[0], ["含机场、港口或轮渡"])

    def test_tia_facility_rulings_do_not_determine_consultation(self):
        self.plan.update(links=[], zones=[], transit=[], facilities=[
            {"id": item, "phase": 1, "prefab": prefab, "service": service, "place": "free",
             "x": i * 500, "z": 500, "rotation": 0}
            for i, (item, prefab, service) in enumerate((
                ("U", "University01", "education"), ("H", "Hospital01", "healthcare"),
                ("B", "BusStation01", "bus_station")), 1)])
        self.assertEqual(cs.tia_due(self.plan, self.plan_path, [1]), ["U", "H", "B"])
        with mock.patch.object(cs, "tia_rulings", side_effect=AssertionError("会诊不得使用 TIA 判定")):
            self.assertFalse(cs.check(self.plan, [1], self.plan_path, self.root)["required"])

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
        self.plan["transit"].clear()
        self.plan["zones"][0]["density"] = "low"
        # 4 km 普通路及 36 ha 普通分区单独或合并登记都不触发会诊。
        for phases in ([1], [2], [1, 2]):
            self.assertFalse(cs.check(self.plan, phases, self.plan_path, self.root)["required"])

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
                ("没有这一节", lambda r: r["entries"][0]["basis"][0].update(section="9.9"), "没有小节 9.9"),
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

    def test_opinions_do_not_need_a_quota_of_long_quotes(self):
        record = self.write()
        path = cs.record_path(self.plan, self.plan_path)
        for basis in ([], [{"section": "", "quote": ""}], [{"section": "3.1", "quote": "不足时先降级"}]):
            record["entries"][0]["basis"] = basis
            path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(self.problems(), [])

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
        self.plan["zones"].append({"id": "Z3", "phase": 3, "zone": "Residential High", "density": "high", "rect": [0, 700, 600, 1300]})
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

    def merged(self, agent: str, ids: list[str], agent_id: str | None = None, removed: dict | None = None,
               phases: tuple[int, ...] = (1, 2)) -> None:
        """plan_parts.py merge 记下的一行。"""
        log = self.plan_path.parent / "p.parts" / cs.MERGE_LOG
        log.parent.mkdir(exist_ok=True)
        digests = {str(no): [cs.phase_digest(self.plan, no)] * 2 for no in phases}
        row = {"agent": agent, "agent_id": agent if agent_id is None else agent_id, "set": ids, "removed": removed or {},
               "phase_sha256": digests}
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def test_authoring_counts_as_consultation_only_after_the_book_was_opened(self):
        road, industry = "road-network-agent", "industry-resources-agent"
        self.merged(road, ["L"])
        self.merged(industry, ["Z"])
        record = self.write()
        self.assertFalse({road, industry} & {entry["agent"] for entry in record["entries"]})
        self.assertEqual(self.problems(), [])
        self.assertEqual(cs.check(self.plan, [1, 2], self.plan_path, self.root, home=self.root / "home")["authored"],
                         {industry: [2], road: [1]})

        # 派单没打开分册、只把分册名打印出来、派错角色、认不出派单：都要报出来，空条目不顶数。
        for label, change in (("没打开过它的分册", {"text": "别的文字", "asked": {"file_path": "logs/notes.md"}}),
                              ("没打开过它的分册", {"raw": f"{self.books[road]}\n", "asked": {"command": f"echo {self.books[road]}"}}),
                              ("实际派的是", {"kind": industry})):
            with self.subTest(label=label, change=change):
                self.dispatch(road, **{"kind": road, **change})
                [problem] = self.problems()
                self.assertIn(f"{road} 编过第 1 期", problem)
                self.assertIn(label, problem)
        self.dispatch(road, road)
        self.assertEqual(self.problems(), [])  # 原派单补读以后自动认
        # 认出过派单的，后来裁剪再合并认不出：不盖掉原来的，只要在 changes_since 里说明。
        self.merged(road, ["L"], agent_id="")
        [problem] = self.problems()
        self.assertIn("第 1 期 road-network-agent 的分块改过又合并、认不出派单", problem)
        record["changes_since"] = {"1": "主控裁剪了分块，路网局复看过"}
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.problems(), [])
        record["changes_since"] = {}
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.merged(road, ["L"])  # 又认出派单了，不用再说明
        self.assertEqual(self.problems(), [])
        # 从来没认出过派单的照旧不算，只给一个办法。
        rows = [{"agent": road, "agent_id": "", "set": ["L"]}]
        self.assertEqual(cs.authored(self.plan, rows), {road: {1: ""}})

        # 合并以后被别的办法改过：仍算编过，在 changes_since 里说明即可。
        self.plan["links"][0]["prefab"] = "Medium Road"
        cs.record_path(self.plan, self.plan_path).unlink()
        record = self.write()
        [problem] = self.problems()
        self.assertIn("第 1 期合并以后不经 merge 改过", problem)
        record["changes_since"] = {"1": "主控改了路型，路网局复看过"}
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.problems(), [])

        # 它编的东西整期都不在方案里了，就不算编过。
        self.plan["links"][0]["id"] = "OTHER"
        self.assertIn(f"{road} 没有会诊第 1 期（有新路）", self.problems())

    def test_an_item_moved_into_a_phase_after_the_merge_needs_a_note(self):
        self.merged("road-network-agent", ["L"], phases=(1,))
        self.plan["links"][0]["phase"] = 2
        self.write()
        self.assertTrue([p for p in self.problems() if "第 2 期合并以后不经 merge 改过" in p], self.problems())

    def test_opening_only_the_start_of_a_book_does_not_count(self):
        book = self.root / "book.md"
        lines = ["# 册", "> 开头说明：这一行在任何小节之前。", "## 0. 核心思想", "第零节的第一句概念话，够十二个字。",
                 "第零节的第二句概念话，够十二个字。", "## 1. 实际机制", "第一节的第一条正文，够十二个字了。", "第一节的第二条正文，够十二个字了。"]
        book.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for shown, counted in ((lines[:5], False), (lines, True), (lines[5:-1], True)):
            self.assertEqual(cs._read_book([("book.md", "\n".join(shown))], book), counted, shown)

    def test_a_removal_counts_until_the_item_is_back(self):
        rows = [{"agent": "road-network-agent", "agent_id": "a", "set": [], "removed": {"GONE": [2]}}]
        self.assertEqual(cs.authored(self.plan, rows), {"road-network-agent": {2: "a"}})
        self.plan["links"].append({**self.plan["links"][0], "id": "GONE", "phase": 2})
        self.assertEqual(cs.authored(self.plan, rows), {"road-network-agent": {}})
        moved = [{"agent": "road-network-agent", "agent_id": "b", "set": ["A"]}]  # 节点算到用它的线上
        self.assertEqual(cs.authored(self.plan, moved), {"road-network-agent": {1: "b", 2: "b"}})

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
            # 登记成不成都带清单；扣着的编号记进批准文件，以后改记录文字也不放行。
            condition = {"text": "加出口要市长定", "resolved": "x", "state": "等答复", "hold": ["Z"]}
            cs.record_path(self.plan, self.plan_path).write_text(json.dumps(
                {"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [condition]}]}, ensure_ascii=False),
                encoding="utf-8")
            code, text = approve("--without-consultation", "这次免会诊")
            self.assertEqual((code, json.loads(text)["mayor"]["count"]), (0, 1), text)
            last = json.loads(target.read_text(encoding="utf-8"))["records"][-1]
            self.assertEqual((list(last["mayor_hold"]), last["consultation"]["waived"]), (["Z"], "这次免会诊"))
            del condition["hold"]  # 免会诊只免各局的会诊，没答复又没扣的市长事项照样挡
            cs.record_path(self.plan, self.plan_path).write_text(json.dumps(
                {"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [condition]}]}, ensure_ascii=False),
                encoding="utf-8")
            self.plan["zones"][0]["rect"] = [0, 0, 700, 600]
            code, text = approve("--without-consultation", "这次免会诊")
            self.assertEqual(code, 2)
            self.assertIn("否则不能登记", text)
            condition.update(state="已答复", quote="认可出口", date="2026-12-24", release=True)
            cs.record_path(self.plan, self.plan_path).write_text(json.dumps(
                {"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [condition]}]}, ensure_ascii=False),
                encoding="utf-8")
            code, text = approve("--without-consultation", "这次免会诊")  # 删了 hold 放不开，要说出来
            self.assertEqual(code, 2)
            self.assertIn("曾扣住 Z", text)
            self.assertIn("曾扣住 Z", cs.pending(self.plan, self.plan_path)[0])
            condition["hold"] = ["Z"]
            cs.record_path(self.plan, self.plan_path).write_text(json.dumps(
                {"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [condition]}]}, ensure_ascii=False),
                encoding="utf-8")
            code, text = approve("--without-consultation", "这次免会诊")
            self.assertEqual(code, 0, text)
            self.assertIn("认可出口", json.loads(text)["mayor"]["answered"][0])

    def test_legacy_small_phase_records_do_not_enlarge_a_new_consultation(self):
        self.plan["transit"].clear()
        self.plan["zones"][0]["density"] = "low"
        self.plan["phases"].append({"no": 3})
        self.plan["zones"].append({"id": "Z3", "phase": 3, "zone": "Residential High", "density": "high", "rect": [800, 0, 880, 80]})
        target = self.plan_path.with_name("p.approval.json")
        approved = {str(no): cs.phase_digest(self.plan, no) for no in (1, 2)}
        earlier = {"plan_sha256": "旧版", "phases": [1, 2], "approved_phases": approved, "below_threshold": approved}
        target.write_text(json.dumps(earlier), encoding="utf-8")
        result = cs.check(self.plan, [1, 2, 3], self.plan_path, self.root)
        self.assertEqual((result["phases"], result["major"]), ([3], ["含高密分区"]))
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), earlier)
        self.plan["zones"][0]["rect"] = [0, 0, 800, 800]
        result = cs.check(self.plan, [2], self.plan_path, self.root)
        self.assertEqual((result["phases"], result["required"]), ([2], False))
        result = cs.check(self.plan, [2, 3], self.plan_path, self.root)
        self.assertTrue(result["required"])
        record = cs.template(self.plan, [2, 3], self.plan_path, root=self.root, home=self.root / "home")
        self.assertEqual(set(record["phase_sha256"]), {"3"})
        self.assertEqual(record["review"][0]["phases"], [3])
        self.assertEqual(record["redteam"][0]["phases"], [3])

    def test_node_order_is_not_content_and_a_large_plan_asks_tourism(self):
        swapped = {**self.plan, "nodes": list(reversed(self.plan["nodes"]))}
        self.assertEqual(cs.phase_digest(swapped, 1), cs.phase_digest(self.plan, 1))
        self.assertNotIn("tourism-leisure-agent", cs.needs(self.plan, {2})[1])
        self.plan["zones"].append({"id": "Big", "phase": 2, "zone": "Commercial Low", "density": "low", "rect": [0, 700, 1000, 1700]})
        wanted = cs.needs(self.plan, {2})[1]
        self.assertIn("tourism-leisure-agent", wanted)
        self.assertNotIn("aviation-maritime-agent", wanted)  # 机场、海港建不建由 validate 的清单报缺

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
        self.plan["zones"][0]["density"] = "high"
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [2])
        self.assertEqual(cs.check(self.plan, [1, 2], self.plan_path)["major"], ["含高密分区"])

    def test_work_already_begun_or_approved_as_is_is_not_reopened(self):
        old = copy.deepcopy(self.plan)
        old_path = self.plan_path.with_name("original.json")
        old_path.write_text(json.dumps(old), encoding="utf-8")
        order = {"wo_id": "p-p1", "proposal_id": "p", "phase": 1, "save_id": "city", "synthetic": False,
                 "plan": str(old_path), "plan_sha256": city_plan.plan_sha256(old),
                 "steps": [{"source": "L", "route": "/build/road/connect", "state": "ok"}]}
        file = self.root / "logs/work-orders/p-p1.json"
        file.write_text(json.dumps(order), encoding="utf-8")
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [2])
        self.plan["zones"][0]["rect"] = [0, 0, 650, 650]  # 另一期变了，原件仍证明工单所指分期。
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [2])
        for changed in ({"save_id": "other"}, {"phase": 2}, {"plan_sha256": "wrong"},
                        {"steps": [{**order["steps"][0], "source": "old-phase-source"}]},
                        {"steps": [{**order["steps"][0], "state": "pending"}]}):
            file.write_text(json.dumps({**order, **changed}), encoding="utf-8")
            self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        file.write_text(json.dumps(order), encoding="utf-8")
        self.plan["nodes"][1]["x"] = 4100  # 来源仍 100% 同名，但本期内容已经变了。
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path), [1, 2])
        file.unlink()
        base = copy.deepcopy(self.plan)
        self.plan["zones"][0]["rect"] = [0, 0, 700, 600]
        approval = self.plan_path.with_name("p.approval.json")
        approval.write_text(json.dumps({"plan_sha256": city_plan.plan_sha256(base), "phases": [1]}), encoding="utf-8")
        kept = cs.approved_base(base, self.plan_path, self.plan, city_plan.plan_sha256)
        self.assertEqual(cs.fresh_phases(self.plan, [1, 2], self.plan_path, kept), [2])
        with self.assertRaisesRegex(ValueError, "BASE_NOT_APPROVED"):
            cs.approved_base(self.plan, self.plan_path, self.plan, city_plan.plan_sha256)


class MayorItemTests(unittest.TestCase):
    """条件了没了结看 state；风向未知的退界自动成为要市长定的事；扣着的项目没有市长原话不放行。"""

    setUp, dispatch, write, problems = (ConsultationTests.setUp, ConsultationTests.dispatch, ConsultationTests.write,
                                        ConsultationTests.problems)

    def condition(self, text: str = "第 2 期前请市长定", **item) -> dict:
        record = self.write()
        record["entries"][0].update(verdict="有条件同意", conditions=[{"text": text, "resolved": "市长定之前不建不划", **item}])
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return record

    def homes_next_to_industry(self, x: float = 900) -> None:
        self.plan["zones"].append({"id": "R", "phase": 2, "zone": "Residential Low", "density": "low", "rect": [x, 0, x + 300, 300]})

    def test_the_wording_of_resolved_settles_nothing(self):
        (self.plan_path.parent / "p-delegation.md").write_text(
            "市长原话：「全部交给你自己规划建设」。\n主控执行口径：路口由主控代核。", encoding="utf-8")
        said = {"state": "已答复", "quote": "全部交给你自己规划建设", "date": "2026-12-24", "delegation": "p-delegation.md",
                "release": True}
        for name, change, word in (
                ("只有处理文字", {}, "没写 state"),
                ("写成和市长无关却没理由", {"state": "已处理"}, "要写 reason"),
                ("写成和市长无关并说了理由", {"state": "已处理", "reason": "是施工次序"}, None),
                ("还没答复也没扣", {"state": "等答复"}, "否则不能登记"),
                ("扣住整类", {"state": "等答复", "hold": ["zones:2"]}, None),
                ("扣住单个编号", {"state": "等答复", "hold": ["Z"]}, None),
                ("扣了那一期没有的", {"state": "等答复", "hold": ["zones:1"]}, "认不出"),
                ("答复没有原话", {"state": "已答复"}, "原话 quote 和日期"),
                ("市长本人答复", {"state": "已答复", "quote": "按这个来", "date": "2026-12-24", "release": True}, None),
                ("按委托代办", said, None),
                ("拿主控自己的话当委托", {**said, "quote": "路口由主控代核"}, "整句一致"),
                ("代办不许代办的事", {**said, "text": "高密路口通畅要市长签字"}, "委托书不能代办"),
                ("答复没写放不放行", {"state": "已答复", "quote": "建吧", "date": "2026-12-24"}, "要写 release"),
                ("市长不同意却没扣", {"state": "已答复", "quote": "不建", "date": "2026-12-24", "release": False}, "要写 hold"),
                ("几件事有一件没了结", {"parts": [{"text": "接路", "state": "已答复", "quote": "批了", "date": "2026-12-24", "release": True},
                                        {"text": "弃水要市长定", "state": "等答复"}]}, "第 2 项还没答复"),
                ("到期了还挂着", {"state": "未到时候", "until": 2}, "现在到了")):
            with self.subTest(name):
                self.condition(**change)
                found = self.problems()
                if word is None:
                    self.assertEqual(found, [])
                else:
                    self.assertTrue(any(word in p for p in found), found)
        self.condition(state="未到时候", until=2)  # 只登记第 1 期时还没到
        self.assertTrue(any("比本条覆盖的期晚" in p for p in self.problems((1,))))  # 推到本条覆盖的期之后要写理由
        self.condition(state="未到时候", until=2, reason="第 2 期才划区")
        self.assertEqual(self.problems((1,)), [])
        self.assertIn("推迟到第2期：第 2 期才划区", cs.pending(self.plan, self.plan_path)[0])
        self.plan["nodes"][1]["x"] = 800  # 不到会诊门槛的小期，没答复的市长事项照样挡
        self.condition(state="等答复")
        self.assertTrue(any("否则不能登记" in p for p in self.problems((1,))))

    def test_unknown_wind_setback_needs_the_mayor(self):
        self.homes_next_to_industry()
        self.plan["nodes"] += [{"id": "C", "x": 0, "z": 3000}, {"id": "D", "x": 4000, "z": 3000}]
        self.plan["links"].append({"id": "Away", "phase": 1, "net": "road", "prefab": "Small Road", "from": "C", "to": "D"})
        file = cs.record_path(self.plan, self.plan_path)
        record = self.write()
        del record["setbacks"]
        file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("第 2 期退界" in p and "300 m" in p for p in self.problems()))
        item = cs.template(self.plan, [1, 2], self.plan_path)["setbacks"]
        self.assertEqual((item[0]["phases"], item[0]["nearest_m"], item[0]["state"]), ([2], 300.0, "等答复"))
        for name, change, word in (
                ("模板原样", {}, "否则不能登记"),
                ("扣住冲突一侧", {"hold": ["zones:2"]}, None),
                ("扣住路，沿路分区跟着扣", {"hold": ["L"]}, None),
                ("扣的是别的东西", {"hold": ["Away"]}, "没扣住"),
                ("当成不用问", {"state": "不用问", "reason": "远着呢"}, "只能写已答复"),
                ("市长认可了", {"state": "已答复", "quote": "按现在的距离建", "date": "2026-12-24", "release": True}, None),
                ("退界不许代办", {"state": "已答复", "quote": "全部交给你", "date": "2026-12-24", "release": True,
                                "delegation": "p-delegation.md", "text": "照建"}, "不能代办")):
            with self.subTest(name):
                record = json.loads(file.read_text(encoding="utf-8"))
                record["setbacks"] = [{**item[0], **change}]
                file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                found = self.problems()
                self.assertEqual(found, []) if word is None else self.assertTrue(any(word in p for p in found), found)
        self.plan["zones"][1]["rect"] = [800, 0, 1100, 300]  # 问过以后又靠近了
        self.assertTrue(any("要重新问" in p for p in self.problems()))

    def test_wind_readings_and_mines_decide_what_counts(self):
        plan = {**self.plan, "zones": [{"id": "R", "phase": 2, "zone": "Residential Low", "rect": [900, 0, 1200, 300]}],
                "extractions": [{"id": kind, "phase": 1, "type": kind, "polygon": [[0, 0], [400, 0], [400, 200]]}
                                for kind in ("ore", "forestry")]}
        self.assertEqual(city_plan.wind_setbacks(plan), {2: [(500.0, "ore", "R")]})  # 林业只有噪声
        for speed, expected in ((1.0, {}), (0.01, {2: [(500.0, "ore", "R")]})):  # 有可信风向就按基础缓冲，风太弱仍算未知
            climate = {"windGrid": [{"x": 0, "z": 0, "wind": {"speed": speed, "towardDegrees": 90}}], "prevailingWind": {"speed": 1.0}}
            self.assertEqual(city_plan._unknown_wind_pairs(plan, *city_plan._pollution_ends(plan, {}), climate), expected)

    def test_holds_lift_only_on_the_mayors_words(self):
        plan = {**self.plan, "facilities": [{"id": "F", "phase": 2, "place": "roadside", "link": "L", "t": 0.5}],
                "transit": [{"id": "T", "phase": 2, "stops": ["F", "@0,0"]}]}
        plan["links"] = [{**plan["links"][0], "prefab": "Small Road"}]
        file = cs.record_path(plan, self.plan_path)
        said = {"state": "已答复", "quote": "建吧", "date": "2026-12-24"}

        def held(approval=None, **item):
            file.write_text(json.dumps({"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [
                {"text": "接路要市长定", "resolved": "x", **item}]}]}, ensure_ascii=False), encoding="utf-8")
            return sorted(cs.active_holds(plan, self.plan_path, 1, approval or {}))

        self.assertEqual(held(state="等答复", hold=["L"]), ["F", "L", "T", "Z"])  # 沿路的设施、停它的线路、只靠它的分区跟着扣
        self.assertEqual(held(**said, hold=["L"], release=True), [])
        self.assertEqual(held(**said, hold=["L"], release=False), ["F", "L", "T", "Z"])
        approved = {"records": [{"plan_sha256": city_plan.plan_sha256(plan), "mayor_hold": {"L": "接路"}}]}
        self.assertEqual(held(approved, state="已处理", reason="改了说法"), ["F", "L", "T", "Z"])  # 登记时扣的，删 hold 不放行
        self.assertEqual(held(approved, **said, hold=["L"], release=True), [])
        with self.assertRaisesRegex(ValueError, "HOLD_INVALID"):
            held(state="等答复", hold=["zone:1"])
        plan["title"] = "方案改版"  # 指纹变了，登记时扣过、现在还在的编号照样扣
        self.assertEqual(held(approved, state="已处理", reason="改了说法"), ["F", "L", "T", "Z"])
        del plan["links"][0], plan["facilities"][0]  # 删掉的编号不再扣
        self.assertEqual(held(approved, state="已处理", reason="改了说法"), [])

    def test_badly_written_items_still_block_and_are_listed(self):
        ask = {"text": "机场净空请市长定", "resolved": "x", "state": "已处理", "reason": "已转达"}
        for name, entry in (
                ("parts 是空列表", {"phases": [1, 2], "conditions": [{**ask, "parts": []}]}),
                ("parts 里是字符串", {"phases": [1, 2], "conditions": [{**ask, "parts": ["请市长定"]}]}),
                ("条件是字符串", {"phases": [1, 2], "conditions": ["机场净空请市长定"]}),
                ("分期写成字符串", {"phases": ["1", "2"], "conditions": [ask]}),
                ("没写分期", {"conditions": [ask]})):
            with self.subTest(name):
                record = {"entries": [{"agent": "aviation-maritime-agent", **entry}]}
                cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                self.assertTrue(any("格式不合格" in p for p in self.problems((1,))), self.problems((1,)))
                self.assertIn("格式不合格", cs.pending(self.plan, self.plan_path)[0])

    def test_a_hold_must_reach_the_phases_being_registered(self):
        self.plan["zones"].append({"id": "Later", "phase": 3, "zone": "Industrial Manufacturing", "rect": [3000, 0, 3300, 300]})
        self.plan["phases"].append({**self.plan["phases"][-1], "no": 3})
        self.condition(state="等答复", hold=["Later"])
        self.assertTrue(any("没扣到本次登记的新期" in p for p in self.problems()), self.problems())

    def test_a_refusal_already_held_does_not_block_the_other_phases(self):
        """一条管第 1、2 期、只扣第 1 期一项；第 1 期登记时扣上了，市长答“不建”后第 2 期照常登记。"""
        self.plan["zones"].append({"id": "First", "phase": 1, "zone": "Industrial Manufacturing", "rect": [3000, 0, 3300, 300]})
        entry = {"agent": "road-network-agent", "phases": [1, 2], "conditions": [
            {"text": "第 1 期这块工业请市长定", "resolved": "x", "state": "已答复", "quote": "这个不建", "date": "2026-12-24",
             "release": False, "hold": ["First"]}]}
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps({"entries": [entry]}, ensure_ascii=False), encoding="utf-8")
        about = lambda: [p for p in self.problems((2,)) if "没扣到" in p]
        registered = {"phases": [1], "records": [{"phases": [1]}]}
        with mock.patch.object(cs, "approval_of", return_value=registered):
            self.assertTrue(about())
        registered["records"][0]["mayor_hold"] = {"First": "工业"}
        with mock.patch.object(cs, "approval_of", return_value=registered):
            self.assertEqual(about(), [])

    def test_a_state_written_beside_parts_is_not_dropped(self):
        condition = {"text": "出口要市长定", "resolved": "x", "state": "等答复", "parts": [{"text": "接路", "state": "已处理", "reason": "照做"}]}
        record = {"entries": [{"agent": "road-network-agent", "phases": [1, 2], "conditions": [condition]}]}
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("还没答复" in p for p in self.problems()), self.problems())

    def test_only_words_plainly_not_the_mayors_are_refused_and_why_is_said(self):
        said = {"state": "已答复", "date": "2026-12-24", "release": True}
        for quote in ("没意见", "没问题", "同意，清单里的都建", "可以，建好告知我", "行，不用等待答复就建", "无异议"):
            with self.subTest(quote):
                self.condition(**said, quote=quote)
                self.assertEqual(self.problems(), [])
        for quote, why in (("市长定之前不建不划", "自称"), ("未回复", "处理说法"), ("默认同意", "处理说法"), ("已请示", "处理说法"),
                           ("尚无回应", "处理说法"), ("TBD", "占位符"), ("TODO: 补原话", "占位符"), ("。。。", "不足 2 个字")):
            with self.subTest(quote):
                self.condition(**said, quote=quote)
                self.assertTrue(any(why in p for p in self.problems()), self.problems())
        for text in ("列入需人类审批项", "开工前报人类审批", "划区前要用户拍板"):
            with self.subTest(text):
                self.condition(text=text, state="已处理")
                self.assertTrue(any("要写 reason" in p for p in self.problems()), self.problems())

    def test_mayor_items_are_checked_apart_from_the_bureaus(self):
        outsider = next(a for a in cs.BUREAUS if a not in cs.needs(self.plan, {1, 2})[1])
        ask = {"text": "机场净空请市长定", "resolved": "x", "state": "等答复"}
        for name, agent, phases, condition in (
                ("应请名单外的局", outsider, [1, 2], ask),
                ("不需要它的那一期", "eco-resilience-agent", [1], ask),
                ("名单外且没写 state", outsider, [1, 2], {"text": "机场净空请市长定", "resolved": "x"}),
                ("只在处理栏提到市长", outsider, [1], {"text": "机场净空", "resolved": "市长已定", "state": "已处理"}),
                ("人类市长审批", outsider, [1], {"text": "按人类市长审批", "resolved": "x", "state": "已处理"}),
                ("拆项抵不掉原文", outsider, [1], {"text": "资源用途请市长定；退界也要报", "resolved": "x", "parts": [
                    {"text": "资源用途", "state": "已答复", "quote": "按这个来", "date": "2026-12-24", "release": True},
                    {"text": "退界", "state": "已处理"}]})):
            with self.subTest(name):
                record = self.write()
                record["entries"].append({"agent": agent, "phases": phases, "conditions": [condition]})
                cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                self.assertTrue(self.problems())
        record = self.condition(state="等答复")  # 同一局重新会诊追加了一条，旧条目里没了结的照样算
        record["entries"].append({**record["entries"][0], "verdict": "同意", "conditions": []})
        cs.record_path(self.plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("否则不能登记" in p for p in self.problems()))
        self.assertTrue(any("第 2 期前请市长定" in line for line in cs.pending(self.plan, self.plan_path)))

    def test_only_a_real_answer_counts(self):
        answer = {"state": "已答复", "quote": "认可 508 米", "date": "2026-12-24", "release": True}
        for change in ({"quote": "已列清单"}, {"quote": "待市长答复"}, {"quote": "TODO"}, {"quote": "—"}, {"quote": "x"},
                       {"date": "9999-01-01"}, {"date": "2026-12-24 还没问"}):
            with self.subTest(change):
                self.condition(**{**answer, **change})
                self.assertTrue(any("原话 quote" in p for p in self.problems()))
        self.condition(**answer)
        self.assertEqual(self.problems(), [])
        self.assertIn("市长原话「认可 508 米」（2026-12-24）", cs.answered(self.plan, self.plan_path, [1, 2])[0])
        words = "市长原话：「全部交给你自己规划建设」。"
        delegated = {**answer, "quote": "全部交给你自己规划建设"}
        for name, file, body, text, word in (
                ("半句不算", "p-delegation.md", words, "开工次序请市长定", "整句一致"),
                ("别的方案的委托书", "other-delegation.md", words, "开工次序请市长定", "本方案或同一存档"),
                ("同一存档", "other-delegation.md", "save_id=s1 " + words, "开工次序请市长定", None),
                ("退界", "p-delegation.md", words, "退界照建请市长定", "不能代办"),
                ("拆地标", "p-delegation.md", words, "拆掉地图地标请市长定", "不能代办"),
                ("提交推送", "p-delegation.md", words, "提交推送请市长定", "不能代办"),
                ("地标商业楼", "p-delegation.md", words, "地标商业楼的配套路口次序请市长定", None),
                ("提交运营方案", "p-delegation.md", words, "公交提交运营方案前的微调请市长定", None),
                ("推送通知", "p-delegation.md", words, "车站推送通知，T0 以外，请市长定", None)):
            with self.subTest(name):
                self.plan["save_id"] = "s1"
                (self.plan_path.parent / file).write_text(body, encoding="utf-8")
                quote = "全部交给你" if name == "半句不算" else delegated["quote"]
                self.condition(text, **{**delegated, "quote": quote, "delegation": file})
                found = self.problems()
                self.assertEqual(found, []) if word is None else self.assertTrue(any(word in p for p in found), found)

    def test_a_hold_has_to_keep_something_back(self):
        plan = self.plan
        plan["nodes"] += [{"id": "C", "x": 0, "z": 2000}, {"id": "D", "x": 4000, "z": 2000}]
        plan["links"] += [{"id": "M", "phase": 2, "net": "road", "prefab": "Small Road", "from": "C", "to": "D"}]
        plan["zones"] += [{"id": "Far", "phase": 2, "zone": "Commercial Low", "rect": [0, 2010, 200, 2050]}]
        plan.update(junctions=[{"id": "J", "phase": 2, "at": [0, 2000]}],
                    upgrades=[{"id": "U", "phase": 2, "links": ["M"], "upgrades": ["trees"]}])
        self.condition(state="等答复", hold=["M"])
        # 只靠 M 供路的分区、M 上的路口和升级跟着扣；沿 L 的分区 Z 不扣
        self.assertEqual(sorted(cs.active_holds(plan, self.plan_path, 2, {})), ["Far", "J", "M", "U"])
        order = self.root / "logs/work-orders/p-p1.json"
        original = self.plan_path.with_name("before.json")
        original.write_text(json.dumps(plan), encoding="utf-8")
        order.write_text(json.dumps({"wo_id": "p-p1", "proposal_id": "p", "phase": 1, "save_id": "city", "synthetic": False,
                                     "plan": str(original), "plan_sha256": city_plan.plan_sha256(plan),
                                     "steps": [{"source": "L", "route": "/build/road/connect", "state": "ok"}]}), encoding="utf-8")
        record = self.write()
        record["entries"][0].update(verdict="有条件同意", conditions=[
            {"text": "第 2 期请市长定", "resolved": "x", "state": "等答复", "hold": ["L"]}])
        cs.record_path(plan, self.plan_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        plan["zones"][0]["rect"] = [0, 5000, 100, 5100]  # 不靠 L
        self.assertTrue(any("等于没扣" in p for p in self.problems((2,))))
        order.unlink()
        for no, link in enumerate(plan["links"][:2], 1):
            link.update(phase=2, ramp=True)
        self.condition(state="等答复", hold=["L"])
        self.assertTrue(any("要整组扣" in p and "M" in p for p in self.problems((2,))), self.problems((2,)))
        self.condition(state="等答复", hold=["L", "M"])
        self.assertFalse(any("整组" in p for p in self.problems((2,))))

    def test_pending_lists_what_the_mayor_still_has_to_answer(self):
        self.homes_next_to_industry()
        self.condition("监狱要不要建，市长定", state="等答复", hold=["Z"])
        lines = cs.pending(self.plan, self.plan_path)
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("路网局：监狱要不要建，市长定｜扣着：Z", lines[0])
        self.assertIn("第2期 退界：污染源离住宅、学校、医院最近 300 m（Z 对 R）", lines[1])
        self.condition("监狱要不要建，市长定", state="不用问", reason="本版不建")
        self.assertIn("主控认定不用问（本版不建）", cs.pending(self.plan, self.plan_path)[0])


if __name__ == "__main__":
    unittest.main()
