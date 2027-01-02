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

import bridge_guard  # noqa: E402
import sync_agents  # noqa: E402
import work_order_lock  # noqa: E402

VALID_AUDIT = {"audit_scope": "full", "coverage_scope": "full", "coverage_status": "OK",
               "coverage_complete": True, "pipeline_ok": True, "identity_ok": True,
               "mode": "unlimited", "needs_user_confirmation": False}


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

    def test_zoning_needs_an_audit_of_this_revision_on_both_write_channels(self) -> None:
        summary = self.root / "audit_summary.json"
        base = {**VALID_AUDIT, "save_id": "offline-save", "revision": "1", "synthetic": False, "build_allowed": True}

        def hook(tool: str, **tool_input) -> str:
            result = sync_agents.evaluate_claude_hook(
                {"tool_name": f"mcp__cs2__{tool}", "agent_type": "builder-ops", "tool_input": tool_input},
                lock_path=self.lock_path, audit_summary=summary)
            return result["hookSpecificOutput"]["permissionDecision"]

        def guard(path: str, body=None) -> str:
            try:
                bridge_guard.authorize_request("POST", path, role="builder-ops", lock_token=lock.token, body=body,
                                               lock_path=self.lock_path, environ={}, audit_summary=summary)
            except bridge_guard.BridgeLockError as exc:
                return exc.code
            return "allow"

        zoning = (("cs2_zone_area", {"zone": "EU Residential Low"}, "/build/zone?zone=EU+Residential+Low"),
                  ("cs2_build_grid", {"zone": "EU Residential Low"}, "/build/grid?zone=EU+Residential+Low"))
        other = (("cs2_zone_area", {"zone": "None"}, "/build/zone?zone=None"), ("cs2_build_grid", {}, "/build/grid"),
                 ("cs2_connect_road", {}, "/build/road/connect"), ("cs2_place_building", {}, "/build/place"),
                 ("cs2_specialized_area", {}, "/build/specialized-area"), ("cs2_specialized_area", {"list": True}, "/build/specialized-area"))
        shut = ("deny", "BRIDGE_BUILD_SCOPE")
        with self.lock(synthetic=False) as lock:
            self.assertEqual((hook("cs2_zone_area", zone="EU"), guard("/build/zone?zone=EU")), shut, "没有体检摘要")
            self.assertEqual((hook("cs2_specialized_area"), guard("/build/specialized-area")), ("allow", "allow"), "开采区不看体检")
            for scope, change, expected in (
                    ("LIFELINES_FIRST", {}, shut), ("NORMAL", {"revision": "2"}, shut), ("NORMAL", {"save_id": "other"}, shut),
                    ("NORMAL", {"audit_scope": "probe"}, shut), ("NORMAL", {"build_allowed": False}, ("allow", "allow")), ("NORMAL", {}, ("allow", "allow"))):
                summary.write_text(json.dumps({**base, **change, "build_scope": scope,
                                               "bootstrap_requirements": ["water"]}), encoding="utf-8")
                for tool, tool_input, path in zoning:
                    self.assertEqual((hook(tool, **tool_input), guard(path)), expected, (scope, change, tool))
                for tool, tool_input, path in other:
                    self.assertEqual((hook(tool, **tool_input), guard(path)), ("allow", "allow"), (scope, tool))
                # 桥不分查询键大小写，网格的分区也可以放在正文里。
                for path, body in (("/build/grid", {"zones": [{"zone": "EU"}]}), ("/build/grid?Zone=EU", None),
                                   ("/build/zone?zone=None&zone=EU", None)):
                    self.assertEqual(guard(path, body), expected[1], (scope, change, path))

    def test_rollback_rules_apply_to_game_tools(self) -> None:
        def hook(tool: str, **tool_input) -> str:
            result = sync_agents.evaluate_claude_hook(
                {"tool_name": f"mcp__cs2__{tool}", "agent_type": "builder-ops", "tool_input": tool_input}, lock_path=self.lock_path)
            return result["hookSpecificOutput"]["permissionDecision"]

        def ledger(pending=None, floor: int = 0) -> None:
            path = work_order_lock.ledger_path(self.lock_path)
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({
                "cities": {"offline-save|false": {"session_guid": "g", "revision_floor": floor}, "other|false": {"revision_floor": 99}},
                "slots": {}, "pending": pending, "history": []}), encoding="utf-8")

        with self.lock(synthetic=False):
            for name, expected in (("pre_wo_slot_1", "deny"), ("PRE_WO_SLOT_1", "deny"), ("pre_restore_hold", "deny"),
                                   ("pre_wo_slot_9", "allow"), ("我的城市", "allow"), (None, "allow")):
                self.assertEqual(hook("cs2_save_game", **({"name": name} if name else {})), expected, name)
            for change, expected in (({}, "allow"), ({"floor": 1}, "allow"), ({"floor": 2}, "deny"),
                                     ({"pending": {"kind": "save", "slot": "pre_wo_slot_1"}}, "deny")):
                ledger(**change)
                self.assertEqual((hook("cs2_build_road"), hook("cs2_save_game"), hook("cs2_list_roads")),
                                 (expected, expected, "allow"), change)

        # 未定的操作不挡取锁，否则没法接续；旧号挡住；市长批准后的新号放行。
        for change, revision, free in (({"pending": {"kind": "restore", "slot": "pre_wo_slot_1"}}, 1, True), ({"floor": 2}, 1, False), ({"floor": 2}, 2, True)):
            ledger(**change)
            lock = work_order_lock.WorkOrderLock(save_id="offline-save", run_id="r", wo_id="w", synthetic=False,
                                                 revision=revision, lock_path=self.lock_path)
            if free:
                with lock:
                    pass
            else:
                with self.assertRaises(work_order_lock.LockError):
                    lock.acquire()
            self.assertFalse(self.lock_path.exists())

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
        for name in ("sync_agents.py", "source_contract.py", "city_facts.py", "_common.py", "work_order_lock.py",
                     "play_session.py", "agent_runs.py"):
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
