"""模型档位：写错的值要在生成时拦下，三个客户端拿到各自认得的写法。"""
import copy
import json
import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync_agents  # noqa: E402

ROLES = {name: sync_agents.parse_agent(sync_agents.AGENTS_DIR / f"{name}.md") for name in sync_agents.ALL_NAMES}


class ModelProfileTests(unittest.TestCase):
    def test_values_the_clients_would_silently_ignore_are_reported(self):
        good = sync_agents.model_tiers()
        self.assertEqual(sync_agents.model_tier_errors(good, ROLES), [])
        for part, key, value in (("claude", "effort", "hgih"), ("claude", "model", "claude-sonnet-5-6"),
                                 ("claude", "autoCompactWindow", 90000), ("claude", "autoCompactWindow", "300000"),
                                 ("claude", "autoCompactWindw", 300000), ("codex", "effort", "hgih"), ("codex", "model", "sol"), ("codex", "model", "gpt-x")):
            with self.subTest(part=part, key=key, value=value):
                bad = copy.deepcopy(good)
                bad["builder"][part][key] = value
                self.assertTrue(sync_agents.model_tier_errors(bad, ROLES))
        self.assertTrue(sync_agents.model_tier_errors(good, {**ROLES, "builder-ops": {"model_tier": "typo"}}))
        self.assertTrue(sync_agents.model_tier_errors({**good, "unused": good["core"]}, ROLES))

    def test_each_client_and_the_seat_table_follow_the_tier(self):
        table = dict(re.findall(r"^\| ([a-z-]+) \|.*\| (\w+) \|$", sync_agents.AGENTS_MD.read_text(encoding="utf-8"), re.M))
        for name, role in ROLES.items():
            tier = sync_agents.model_tiers()[role["model_tier"]]
            head = sync_agents._render_claude_agent(name, role).split("---")[1]
            for key, value in tier["claude"].items():
                self.assertIn(f"\n{key}: {value}\n", head, name)
            codex = tomllib.loads(sync_agents._render_codex_agent(name, role))
            self.assertEqual((codex["model"], codex["model_reasoning_effort"]), (tier["codex"]["model"], tier["codex"]["effort"]), name)
            self.assertNotIn("model:", sync_agents._render_opencode_agent(name, role).split("---")[1], name)
            self.assertEqual(table[name], role["model_tier"])

    def test_every_bureau_is_told_to_read_its_whole_book_in_readable_pieces(self):
        for name in sync_agents.PLANNER_NAMES:
            text = (sync_agents.MANUAL_DIR / ROLES[name]["book"]).read_text(encoding="utf-8")
            for shown in (sync_agents._render_claude_agent(name, ROLES[name]), sync_agents._render_codex_agent(name, ROLES[name]),
                          sync_agents._render_opencode_agent(name, ROLES[name])):
                lines = [no for first, count in re.findall(r"offset=(\d+), limit=(\d+)", shown.split("## 读本册")[1])
                         for no in range(int(first), int(first) + int(count))]
                self.assertEqual(lines, list(range(1, len(text.splitlines()) + 1)), name)
                self.assertIn("上下文被压缩过，先从文件重读", shown)
            for first, last in sync_agents._read_spans(text):  # 读文件工具一次最多约 2.5 万 token，汉字约一字一个
                self.assertLess(len("".join(text.splitlines()[first - 1:last])), 25000, name)

    def test_local_opencode_models_only_carry_models(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sync_agents, "OPENCODE_LOCAL", Path(folder) / "opencode.jsonc") as local:
            for bad in ("analyst=deepseek-flash", "typo=a/b", "analyst"):
                self.assertFalse(sync_agents.write_opencode_models([bad])["ok"])
            self.assertFalse(local.exists())
            self.assertTrue(sync_agents.write_opencode_models(["analyst=a/b#high", "reviewer=c/d"])["ok"])
            self.assertEqual(json.loads(local.read_text(encoding="utf-8")), {"agents": {
                "snapshot-analyst": {"model": "a/b#high"}, "redteam-auditor": {"model": "c/d"}, "plan-reviewer": {"model": "c/d"}}})
            self.assertTrue(sync_agents.write_opencode_models(["builder=a/b"])["ok"])
            for own in ('{"agents": {}, "mcp": {}}', '// 自己的注释\n{"agents": {}}'):
                local.write_text(own, encoding="utf-8")
                self.assertFalse(sync_agents.write_opencode_models(["analyst=a/b"])["ok"])
                self.assertEqual(local.read_text(encoding="utf-8"), own)


if __name__ == "__main__":
    unittest.main()
