"""Replay host hook payloads without running their commands."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import play_session  # noqa: E402
import sync_agents  # noqa: E402


class PlaySessionHookContractTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.outside = Path(temporary.name)
        self.state = self.outside / "play-sessions"
        self.repo = play_session.ROOT.as_posix()

    def hook(self, session, tool, tool_input, *, codex=True, **metadata):
        return sync_agents.evaluate_claude_hook(
            {"hook_event_name": "PreToolUse", "session_id": session,
             "tool_name": tool, "tool_input": tool_input, **metadata},
            codex=codex, play_state=self.state, home=self.outside,
        )

    def test_standard_bash_uses_host_directory_without_trusting_unverified_overrides(self):
        command = "python scripts/capture_snapshot.py"
        for codex in (False, True):
            for name, cwd, injected, live in (
                ("repository", self.repo, {}, True),
                ("other-checkout", self.outside.as_posix(), {}, codex),
                ("repository-argument", self.outside.as_posix(), {"cwd": self.repo}, codex),
                ("outside-argument", self.repo, {"workdir": self.outside.as_posix()}, True),
            ):
                with self.subTest(codex=codex, case=name):
                    session = f"{name}-{codex}"
                    self.assertIsNone(self.hook(session, "Bash", {"command": command, **injected}, codex=codex, cwd=cwd))
                    self.assertEqual(play_session.locked(session, self.state), live)

        self.assertIsNone(self.hook("subdirectory", "Bash", {"command": "python ../capture_snapshot.py"},
                                    cwd=f"{self.repo}/scripts/tests"))
        self.assertTrue(play_session.locked("subdirectory", self.state))

        for name, literal in (
            ("explicit-location", f"Set-Location '{self.outside.as_posix()}'; {command}"),
            ("absolute-script", f'python "{self.outside.as_posix()}/scripts/capture_snapshot.py"'),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self.hook(name, "Bash", {"command": literal}, cwd=self.repo))
                self.assertFalse(play_session.locked(name, self.state))

    def test_indeterminate_or_remote_workdir_cannot_clear_live_detection(self):
        for name, metadata in (
            ("old-host", {}),
            ("relative-cwd", {"cwd": "not-an-absolute-directory"}),
            ("remote", {"cwd": self.outside.as_posix(), "tool_target_is_remote": True}),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self.hook(name, "Bash", {"command": "python scripts/capture_snapshot.py"}, **metadata))
                self.assertTrue(play_session.locked(name, self.state))

    def test_tool_with_an_independent_project_directory_retains_the_default(self):
        command = "python scripts/capture_snapshot.py"
        for name, tool, tool_input in (
            ("context", "mcp__context_mode__ctx_execute", {"language": "shell", "code": command}),
            ("terminal", "mcp__terminal__run_in_terminal", {"command": command}),
            ("monitor", "Monitor", {"command": command}),
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(self.hook(name, tool, tool_input, codex=False, cwd=self.outside.as_posix()))
                self.assertTrue(play_session.locked(name, self.state))

    def test_source_reads_and_real_capture_from_the_same_child(self):
        reads = (
            "$s=Get-Content scripts/capture_snapshot.py; $s[502..545]; $s[565..628]; "
            "$s=Get-Content scripts/city_plan.py; $s[2278..2284]; "
            "$s=Get-Content scripts/_common.py; $s[54..89]",
            "$s=Get-Content scripts/source_contract.py; "
            "for($i=362;$i -le 402;$i++){ '{0}: {1}' -f $i,$s[$i-1] }; "
            "$s=Get-Content scripts/capture_snapshot.py; "
            "for($i=566;$i -le 609;$i++){ '{0}: {1}' -f $i,$s[$i-1] }",
            "python -m unittest scripts/tests/test_capture_snapshot.py",
        )
        for codex, spawn, target in (
            (True, "collaboration__spawn_agent", {"agent_type": "sol_agent"}),
            (False, "Agent", {"subagent_type": "general-purpose"}),
        ):
            with self.subTest(codex=codex):
                session = f"root-{codex}"
                child = {"agent_id": f"child-{codex}", "agent_type": "sol_agent"}
                for command in reads:
                    self.assertIsNone(self.hook(session, "Bash", {"command": command}, codex=codex, cwd=self.repo, **child))
                    self.assertFalse(play_session.locked(session, self.state), command)
                self.assertIsNone(self.hook(session, spawn, target, codex=codex))

                command = f'python "{self.repo}/scripts/capture_snapshot.py"'
                self.assertIsNone(self.hook(session, "Bash", {"command": command}, codex=codex,
                                            cwd=self.outside.as_posix(), **child))
                self.assertTrue(play_session.locked(session, self.state))
                self.assertFalse(play_session.locked(child["agent_id"], self.state))
                refused = self.hook(session, spawn, target, codex=codex)
                self.assertEqual(refused["hookSpecificOutput"]["permissionDecision"], "deny")
                self.assertIsNone(self.hook(f"other-{codex}", spawn, target, codex=codex))

    def test_bridge_guard_and_whitelisted_read_still_apply(self):
        refused = self.hook("plain-shell", "Bash", {"command": "curl http://localhost:8642"}, cwd=self.outside.as_posix())
        self.assertEqual(refused["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("CS2-BRIDGE-GUARD", refused["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertFalse(play_session.locked("plain-shell", self.state))

        read = "mcp__cs2__cs2_ping"
        refused = self.hook("outside-role", read, {"agent_type": "snapshot-analyst"}, agent_type="sol_agent")
        self.assertEqual(refused["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(play_session.locked("outside-role", self.state))
        allowed = self.hook("read-parent", read, {}, agent_id="reader", agent_type="snapshot-analyst")
        self.assertEqual(allowed["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertTrue(play_session.locked("read-parent", self.state))
        self.assertFalse(play_session.locked("reader", self.state))
