"""Replay PowerShell source displays through the dispatch hook without running any commands."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import play_session  # noqa: E402
import sync_agents  # noqa: E402


FIRST_INCIDENT = (
    "$a=Get-Content scripts/plan_executor.py; "
    "1425..1498 | ForEach-Object { '{0}: {1}' -f $_,$a[$_-1] }; "
    "rg -n 'def _send|LOCAL_ADMISSION|local_traffic.*sent|was_built|def _dispatch' "
    "scripts/plan_executor.py scripts/local_traffic*.py"
)
SECOND_INCIDENT = (
    "$a=Get-Content scripts/local_traffic_run.py; "
    "359..378 | ForEach-Object { '{0}: {1}' -f $_,$a[$_-1] }; "
    "$b=Get-Content scripts/plan_executor.py; "
    "4900..4922 | ForEach-Object { '{0}: {1}' -f $_,$b[$_-1] }"
)
NEARBY_READ = (
    "$a=Get-Content scripts/zone_release.py; $a[910..948]; $a[1329..1375]; "
    "$a=Get-Content scripts/capture_snapshot.py; $a[221..248]"
)
READ = "$a=Get-Content -LiteralPath scripts/capture_snapshot.py -Encoding utf8"
NUMBERED = "1..3 | ForEach-Object { '{0}: {1}' -f $_,$a[$_-1] }"
SELECTED = "$a[1..3] | Select-Object -First 2"


class PlaySessionDisplayTest(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)

    def assert_hook_state(self, name, command, *, locked):
        for codex, spawn, role in (
            (True, "collaboration__spawn_agent", {"agent_type": "sol_agent"}),
            (False, "Agent", {"subagent_type": "general-purpose"}),
        ):
            with self.subTest(client="Codex" if codex else "Claude", command=name):
                state = self.home / f"{name}-{codex}"
                parent, child = "display-parent", "display-child"

                def evaluate(tool, args, **metadata):
                    return sync_agents.evaluate_claude_hook(
                        {"hook_event_name": "PreToolUse", "session_id": parent,
                         "cwd": play_session.ROOT.as_posix(), "tool_name": tool,
                         "tool_input": args, **metadata},
                        codex=codex, play_state=state, home=self.home,
                        lock_path=self.home / "unused-work-order.lock",
                    )

                self.assertIsNone(evaluate(spawn, role))
                self.assertIsNone(evaluate("Bash", {"command": command}, agent_id=child, agent_type="sol_agent"))
                self.assertEqual(play_session.locked(parent, state), locked)
                self.assertFalse(play_session.locked(child, state))
                after = evaluate(spawn, role)
                if locked:
                    self.assertEqual(after["hookSpecificOutput"]["permissionDecision"], "deny")
                    self.assertTrue((state / parent).read_text(encoding="utf-8").strip().endswith("运行联机脚本"))
                else:
                    self.assertIsNone(after)

    def test_read_only_historical_calls_do_not_lock_parent(self):
        for name, command in (
            ("first-incident", FIRST_INCIDENT),
            ("second-incident", SECOND_INCIDENT),
            ("parallel-nearby-read", NEARBY_READ),
        ):
            self.assert_hook_state(name, command, locked=False)

    def test_literal_reads_and_display_only_pipeline_do_not_lock_parent(self):
        for name, command in (
            ("encoding-numbered", f"{READ}; {NUMBERED}"),
            ("encoding-selected", f"{READ}; {SELECTED}"),
            ("encoding-display-multiple", f"{READ}; {NUMBERED}; {SELECTED}"),
            ("literal-rebinding", f"{READ}; {NUMBERED}; "
             "$a=Get-Content -Path scripts/plan_executor.py -Encoding utf8; "
             f"{SELECTED}; {NUMBERED}"),
        ):
            self.assert_hook_state(name, command, locked=False)

    def test_execution_and_unverified_uses_still_lock_parent(self):
        for name, command in (
            ("direct", "python scripts/capture_snapshot.py"),
            ("numbered-pipe-python", f"{READ}; {NUMBERED} | python -"),
            ("selected-pipe-python", f"{READ}; {SELECTED} | python -"),
            ("numbered-line-break-pipe-python", f"{READ}; {NUMBERED}\n| python -"),
            ("numbered-redirection", f"{READ}; {NUMBERED} > output.py"),
            ("write-dynamic-path", f"{READ}; Set-Content -LiteralPath $destination -Value $a"),
            ("read-then-execute", f"{READ}; $a | python -"),
            ("unknown-consumer", f"{READ}; {NUMBERED}; Invoke-Unknown $a"),
            ("hidden-script-block-command", f"{READ}; " + NUMBERED.replace("[$_-1]", "[$_-1]; Invoke-Expression $a[0]")),
            ("hidden-index-command", f"{READ}; " + NUMBERED.replace("[$_-1]", "[$(Invoke-Expression $a[0])]")),
        ):
            self.assert_hook_state(name, command, locked=True)

    def test_command_redefinition_and_search_for_redefinition_are_distinct(self):
        aliases = "Set-Item alias:Get-Content python"
        function = "function Get-Content { python @args }"
        output = "$a=Get-Content scripts/capture_snapshot.py; $a[0]"
        for name, command in (("alias", aliases), ("function", function)):
            self.assert_hook_state(f"redefine-{name}", f"{command}; {output}", locked=True)
            self.assert_hook_state(f"search-{name}", f"{output}; rg -n -F '{command}' scripts", locked=False)

    def test_provider_redefinition_does_not_count_as_a_source_display(self):
        output = "$a=Get-Content -Raw scripts/capture_snapshot.py; $a | Out-Host"
        change = "{ process { py -c $_ } }"
        qualified = rf"Microsoft.PowerShell.Management\Set-Item function:Out-Host {change}"
        indirect = f'$printer="Out-Host"; $where="function:$printer"; Set-Item $where {change}'

        self.assert_hook_state("qualified-provider-redefinition", f"{qualified}; {output}", locked=True)
        self.assert_hook_state("indirect-provider-redefinition", f"{indirect}; {output}", locked=True)
        self.assert_hook_state("raw-read-display", output, locked=False)


if __name__ == "__main__":
    unittest.main()
