"""Exercise both installed hook entry points against isolated work-order locks."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import source_contract  # noqa: E402
import sync_agents  # noqa: E402
import work_order_lock  # noqa: E402


class LocalTrafficHookTests(unittest.TestCase):
    def test_local_lock_rejects_every_native_write_even_with_passing_full_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock_path = root / "work-order.lock"
            summary = root / "audit_summary.json"
            identity = {"save_id": "test-city", "run_id": "test-load", "wo_id": "test-road", "synthetic": False, "revision": 2}
            summary.write_text(json.dumps({**identity, "build_allowed": True, "build_scope": "NORMAL"}), encoding="utf-8")
            scope = {"roads": "102451:1", "prefab": "Medium Road Asymmetric", "invert": False}

            def hook(tool: str, codex: bool, given: dict | None = None, *, agent: str = "builder-ops") -> dict:
                payload = {"hook_event_name": "PreToolUse", "tool_name": f"mcp__cs2__{tool}",
                           "agent_type": agent, "tool_input": given or {}}
                stdout = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), redirect_stdout(stdout):
                    self.assertEqual(sync_agents.run_claude_hook(codex=codex), 0)
                return json.loads(stdout.getvalue())["hookSpecificOutput"] if stdout.getvalue() else {}

            with (patch.object(work_order_lock, "DEFAULT_LOCK_PATH", lock_path),
                  patch.object(work_order_lock, "DEFAULT_AUDIT_SUMMARY", summary)):
                with work_order_lock.WorkOrderLock(**identity):
                    self.assertEqual(hook("cs2_build_road", False)["permissionDecision"], "allow")
                    self.assertEqual(hook("cs2_zone_area", False, {"zone": "EU Residential Low"})["permissionDecision"], "allow")
                    self.assertEqual(hook("cs2_build_road", True), {})  # Codex emits JSON only for refusals.
                    output = hook("cs2_set_camera", False, agent="carto-visual-inspector")
                    self.assertEqual(output["permissionDecision"], "allow")
                with work_order_lock.WorkOrderLock(**identity, local_traffic_fix=scope):
                    for codex in (False, True):
                        for tool in sorted(source_contract.WRITE_TOOLS):
                            with self.subTest(codex=codex, tool=tool):
                                output = hook(tool, codex, {**scope, "zone": "EU Residential Low"})
                                self.assertEqual(output["permissionDecision"], "deny")
                                self.assertIn("scripts/local_traffic_run.py", output["permissionDecisionReason"])
                        output = hook("cs2_list_roads", codex)
                        self.assertEqual(output.get("permissionDecision"), None if codex else "allow")
                        output = hook("cs2_set_camera", codex, agent="carto-visual-inspector")
                        self.assertEqual(output["permissionDecision"], "deny")
                        output = hook("cs2_screenshot", codex, agent="carto-visual-inspector")
                        self.assertEqual(output.get("permissionDecision"), None if codex else "allow")
