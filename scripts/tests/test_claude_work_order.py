"""Exercise the Claude hook against isolated work-order locks without game access."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import sync_agents  # noqa: E402
import work_order_lock  # noqa: E402


class ClaudeWorkOrderTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock_path = self.root / "logs" / "work-order.lock"

    def evaluate(self, tool: str, agent: str = "builder-ops") -> str:
        result = sync_agents.evaluate_claude_hook(
            {"tool_name": tool, "agent_type": agent}, lock_path=self.lock_path,
        )
        return result["hookSpecificOutput"]["permissionDecision"]

    def lock(self, *, synthetic: bool) -> work_order_lock.WorkOrderLock:
        return work_order_lock.WorkOrderLock(
            save_id="offline-save", run_id="offline-run", wo_id="offline-wo",
            synthetic=synthetic, revision=1, lock_path=self.lock_path,
        )

    def test_read_whitelists_and_camera_view_exception(self) -> None:
        for agent in ("builder-ops", "snapshot-analyst", "carto-visual-inspector"):
            with self.subTest(agent=agent):
                self.assertEqual(self.evaluate("mcp__cs2__cs2_list_roads", agent), "allow")
        self.assertEqual(self.evaluate("mcp__cs2__cs2_budget", "carto-visual-inspector"), "deny")
        self.assertEqual(self.evaluate("mcp__cs2__cs2_list_roads", ""), "deny")
        self.assertEqual(self.evaluate("mcp__cs2__cs2_set_camera", "carto-visual-inspector"), "allow")
        self.assertEqual(self.evaluate("mcp__cs2__cs2_set_camera", "snapshot-analyst"), "deny")
        self.assertEqual(self.evaluate("mcp__cs2__cs2_set_camera"), "deny")

    def test_only_formal_lock_unlocks_allowlisted_writes(self) -> None:
        for synthetic, expected in ((True, "deny"), (False, "allow")):
            with self.subTest(synthetic=synthetic), self.lock(synthetic=synthetic):
                self.assertEqual(self.evaluate("mcp__cs2__cs2_build_road"), expected)
                self.assertEqual(self.evaluate("mcp__cs2__build_road"), expected)
                self.assertEqual(self.evaluate("mcp__cs2__cs2_build_road", "snapshot-analyst"), "deny")
                self.assertEqual(self.evaluate("mcp__cs2__cs2_build_road", "carto-visual-inspector"), "deny")
                self.assertEqual(self.evaluate("mcp__cs2__cs2_nonexistent"), "deny")
                self.assertEqual(self.evaluate("cs2_build_road"), "deny")
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(self.evaluate("mcp__cs2__cs2_build_road"), "deny")

    def test_malformed_lock_fails_closed_without_blocking_reads(self) -> None:
        with self.lock(synthetic=False) as lock:
            valid = lock.record.copy()
        malformed_records = {
            "invalid JSON": b"not-json",
            "invalid UTF-8": b"\xff",
            "missing work order": json.dumps({key: value for key, value in valid.items() if key != "wo_id"}).encode(),
            "wrong owner": json.dumps({**valid, "owner": "snapshot-analyst"}).encode(),
            "invalid revision": json.dumps({**valid, "revision": 0}).encode(),
        }
        for label, raw in malformed_records.items():
            with self.subTest(label=label):
                self.lock_path.write_bytes(raw)
                self.assertEqual(self.evaluate("mcp__cs2__cs2_build_road"), "deny")
                self.assertEqual(self.evaluate("mcp__cs2__cs2_list_roads"), "allow")

    def test_claude_agent_render_uses_registered_tool_names(self) -> None:
        role = sync_agents.parse_agent(sync_agents.AGENTS_DIR / "snapshot-analyst.md")
        rendered = sync_agents._render_claude_agent("snapshot-analyst", role)
        tool_line = next(line for line in rendered.splitlines() if line.startswith("tools: "))
        tools = tool_line.removeprefix("tools: ").split(", ")
        self.assertIn("mcp__cs2__cs2_ping", tools)
        self.assertNotIn("mcp__cs2__ping", tools)

    def test_cli_reads_the_repo_lock_and_emits_claude_decision(self) -> None:
        scripts = self.root / "scripts"
        scripts.mkdir()
        for name in ("sync_agents.py", "source_contract.py", "work_order_lock.py"):
            shutil.copyfile(SCRIPTS / name, scripts / name)

        def decision() -> str:
            payload = {
                "hook_event_name": "PreToolUse", "tool_name": "mcp__cs2__cs2_build_road",
                "agent_type": "builder-ops", "agent_id": "offline-builder", "tool_input": {},
            }
            result = subprocess.run(
                [sys.executable, str(scripts / "sync_agents.py"), "--claude-permission-hook"],
                cwd=self.root, input=json.dumps(payload), capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)["hookSpecificOutput"]
            self.assertEqual(output["hookEventName"], "PreToolUse")
            return output["permissionDecision"]

        self.assertEqual(decision(), "deny")
        with self.lock(synthetic=False):
            self.assertEqual(decision(), "allow")
        self.assertEqual(decision(), "deny")
