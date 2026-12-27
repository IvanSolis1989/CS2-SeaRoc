"""派单锁：碰过游戏的会话只许派编制内的角色，开发会话不受限。Claude 和 Codex 走钩子的真实入口，OpenCode 查权限规则。"""
from __future__ import annotations

import fnmatch
import json
import re
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent_runs  # noqa: E402
import play_session  # noqa: E402
import sync_agents  # noqa: E402


class PlaySessionTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state = self.dir / "logs" / "play-sessions"

    def ask(self, tool: str, session: str = "play", **given) -> str | None:
        """被拒时返回理由，放行返回 None。"""
        decision = sync_agents.evaluate_claude_hook(
            {"tool_name": tool, "tool_input": given, "session_id": session, "transcript_path": str(self.dir / f"{session}.jsonl")},
            play_state=self.state, home=self.dir)
        if decision is None:
            return None
        out = decision["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def hook(self, session: str, **payload):
        return sync_agents.evaluate_claude_hook({"session_id": session, **payload}, play_state=self.state, home=self.dir)

    def test_development_session_may_use_any_helper(self):
        for tool, given in (("Agent", {"subagent_type": "general-purpose"}), ("Agent", {}), ("Workflow", {"script": "…"}),
                            ("Agent", {"subagent_type": "road-network-agent"}), ("Skill", {"skill": "code-review"})):
            self.assertIsNone(self.ask(tool, **given))
        self.assertIn("不能在动态工作流里派", self.ask("Workflow", script="agent('x', {agentType: 'builder-ops'})"))
        self.assertIsNone(self.ask("Workflow", script="agent('审查 docs/agents/builder-ops.md', {agentType: 'sonnet-agent'})"))
        self.assertFalse(self.state.exists())  # 以上都没有锁定

    def test_which_commands_count_as_running_a_live_script(self):
        for command in ("python scripts/capture_snapshot.py --out x", f"cd {play_session.ROOT} && nice -n 19 timeout 590 python -u -B scripts/plan_executor.py run --wo w",
                        "py scripts/rollback_slots.py save", ".\\scripts\\capture_snapshot.py", "uv run scripts/junction_review.py sample",
                        "PYTHONUTF8=1 python \\\n scripts/plan_executor.py observe", "python scripts/capture_snapshot.py; python x.py --help",
                        "python scripts/plan_executor.py preview --plan p --phase 1 --out f",
                        "python scripts/bridge_guard.py GET /state --execute",
                        "python scripts/construction_precheck.py --lock-token sample",
                        "python -B scripts/construction_precheck.py --lock-token sample --require-paused",
                        "python scripts/running_observation.py"):
            self.assertTrue(play_session.runs_live_script(command), command)
        for command in ("python scripts/capture_snapshot.py --help", "python scripts/capture_snapshot.py -h",
                        "python scripts/plan_executor.py compile --plan p", "python scripts/rollback_slots.py status",
                        "python scripts/plan_executor.py preview --help", "python scripts/construction_precheck.py --help",
                        "python scripts/running_observation.py --help",
                        "python -m unittest scripts/tests/test_capture_snapshot.py", "python -m py_compile scripts/capture_snapshot.py",
                        "ruff check scripts/capture_snapshot.py", "grep -rn python scripts/capture_snapshot.py",
                        "git log --grep python -- scripts/capture_snapshot.py", "pytest scripts/tests/test_rollback_slots.py -k save"):
            self.assertFalse(play_session.runs_live_script(command), command)

    def test_only_scripts_of_this_repository_count(self):
        root, copy, run = play_session.ROOT.as_posix(), "C:/x/tmp/CS2-SeaRoc", "python scripts/plan_executor.py observe --wo a.json"
        child = "import subprocess\nW='{}'\nsubprocess.run(['python','scripts/plan_executor.py','run'],cwd=W)"
        for command in (f"cd {copy}; {run}", f"W={copy}; cd $W && {run}", f"python {copy}/scripts/plan_executor.py observe", f"(cd {copy} && {run})",
                        f"T=$(mktemp -d); cp -r scripts $T; cd $T; {run}", f"bash -c 'cd {copy} && {run}'", f"cd {copy}; python -m scripts.capture_snapshot",
                        f"python - <<'E'\n{child.format(copy)}\nE", f"$W = '{copy}'; Set-Location $W; {run}",
                        f'Start-Process python -ArgumentList "scripts/plan_executor.py","run" -WorkingDirectory {copy}'):
            self.assertFalse(play_session.runs_live({"command": command}, root), command)
        # 回到本仓库、绝对路径指着本仓库，或认不出在哪个目录，都照样算
        for command in (f"cd {copy}; cd {root}; {run}", f"(cd {copy}; ls); {run}", f"X=$(cd {copy} && pwd); {run}", f"pushd {copy}; popd; {run}",
                        f"cd {copy} && python {root}/scripts/plan_executor.py run", "cd scripts && python plan_executor.py run", f"cd $UNKNOWN; {run}",
                        f"W=$(git rev-parse --show-toplevel); cd $W; {run}", f"python - <<'E'\n{child.format(root)}\nE"):
            self.assertTrue(play_session.runs_live({"command": command}, root), command)
        self.assertFalse(play_session.runs_live({"command": run}, copy))
        self.assertTrue(play_session.runs_live({"command": run, "workdir": root}, copy))

    def test_local_traffic_scripts_lock_only_when_launched(self):
        for script in ("local_traffic_run", "local_traffic_observe", "local_traffic_finalize"):
            path = f"scripts/{script}.py"
            for case, (command, live) in enumerate((
                (f"python {path}", True),
                (f"python -m scripts.{script}", True),
                (f"python {path} --help", False),
                (f"Get-Content -LiteralPath {path} -TotalCount 50", False),
                (f"rg -n 'work_order' {path}", False),
                ("python scripts/local_traffic_admission.py --wo w", False),
            )):
                with self.subTest(command=command):
                    session = f"test-{script}-{case}"
                    self.assertIsNone(self.ask("Bash", session, command=command))
                    self.assertEqual(play_session.locked(session, self.state), live)

    def test_powershell_literal_source_reads_do_not_lock_the_session(self):
        root = play_session.ROOT.as_posix()
        read_lines = f"$c=[System.IO.File]::ReadAllLines('{root}/scripts/capture_snapshot.py')"
        read_tests = read_lines.replace("scripts/capture_snapshot.py", "scripts/tests/test_capture_snapshot.py")
        get_content = "$l=Get-Content -LiteralPath scripts/capture_snapshot.py -Encoding utf8"
        get_plan = get_content.replace("capture_snapshot.py", "plan_executor.py")
        print_lines = "foreach($i in (203..217+398..411)){ '{0}: {1}' -f ($i+1),$l[$i] }"
        for command in (
            read_lines,
            get_content,
            f"{read_tests}; $c[10..25]\n{read_lines}; $c[406..428]\nrg -n source vendor | Select-Object -First 22",
            f"{get_content}; {print_lines}\n{get_plan}; {print_lines}",
            f"if ($true) {{\n 'fixture {{'\n}}\n{read_lines}",
        ):
            for codex in (False, True):
                with self.subTest(command=command, codex=codex):
                    session = f"literal-read-{codex}"
                    self.assertFalse(play_session.runs_live_script(command))
                    result = sync_agents.evaluate_claude_hook(
                        {"tool_name": "Bash", "session_id": session,
                         "tool_input": {"command": command, "workdir": root}},
                        codex=codex, play_state=self.state, home=self.dir)
                    self.assertIsNone(result)
                    self.assertFalse(play_session.locked(session, self.state))
                    self.assertIsNone(self.ask("Agent", session, subagent_type="general-purpose"))

    def test_powershell_executable_or_nonliteral_source_read_shapes_still_count(self):
        root = play_session.ROOT.as_posix()
        read_lines = f"$text=[System.IO.File]::ReadAllLines('{root}/scripts/capture_snapshot.py')"
        get_content = "$text=Get-Content -LiteralPath scripts/capture_snapshot.py -Encoding utf8"
        for command in (
            f"{get_content}; python scripts/capture_snapshot.py",
            f"{get_content} | Invoke-Expression",
            f"{get_content}; $text | Invoke-Expression",
            f"{get_content}; $text[0]\n | Invoke-Expression",
            f"{read_lines}; Invoke-Expression $text[0]",
            f"$other=$({get_content})",
            f"pwsh -Command '{get_content} | Invoke-Expression'",
            f"{get_content}; python -c $text",
            f"{get_content}; Invoke-Expression (Get-Variable text -ValueOnly)",
            f"{get_content}; python @text",
            f"{get_content}; foreach($i in (1..2)){{ 'format\u2019; Invoke-Expression $text; \u2018' -f ($i+1),$text[$i] }}",
            '$text=Get-Content -LiteralPath "$UNKNOWN/capture_snapshot.py" -Encoding utf8',
            '$text=[System.IO.File]::ReadAllLines("$UNKNOWN/capture_snapshot.py")',
        ):
            with self.subTest(command=command):
                self.assertTrue(play_session.runs_live_script(command))
        for codex in (False, True):
            session = f"read-then-execute-{codex}"
            self.assertIsNone(sync_agents.evaluate_claude_hook(
                {"tool_name": "Bash", "session_id": session,
                 "tool_input": {"command": f"{get_content}; Invoke-Expression $text"}},
                codex=codex, play_state=self.state, home=self.dir))
            self.assertTrue(play_session.locked(session, self.state))
            self.assertIn("只许派", self.ask("Agent", session, subagent_type="general-purpose"))

    def test_powershell_positional_source_read_and_numbered_display(self):
        capture = "$s=Get-Content scripts/capture_snapshot.py"
        show = "for($i=566;$i -le 609;$i++){ '{0}: {1}' -f $i,$s[$i-1] }"
        for command, live in (
            (f"{capture}; $s[502..545]; $s[565..628]; $s=Get-Content scripts/city_plan.py; $s[2278..2284]", False),
            (f"Get-Content scripts/source_contract.py; {capture}; {show}", False),
            ("$s = Get-Content -Path 'scripts/capture_snapshot.py'; $s[0]", False),
            (f"{capture}; $s[1..4] | Select-Object -First 3", False),
            (f"{capture}; $s[1..4] | Select-Object -First 3 | Invoke-Expression", True),
            (f"{capture}; $s[1..4] | Select-Object -First 3\n| Invoke-Expression", True),
            (f"{capture}; $s[1..4] | Select-Object -First $s[0]", True),
            (f"{capture}; $s[1..4] | Select-Object -First 3 > rewritten.py", True),
            (f"{capture}; {show}; & $s[0]", True),
            (f"{capture}; {show} | Invoke-Expression", True),
            (f"{capture}; {show}\n| Invoke-Expression", True),
            (f"{capture}; {show.replace('609', '$s[0]')}", True),
            (f"{capture}; $s[0] = 'print(1)'; python -c $s[0]", True),
            (f"{capture}; {show}; python scripts/capture_snapshot.py", True),
            ("$s=Get-Content scripts/plan_executor.py; Invoke-Expression $s[0]", True),
            ("$s=Get-Content $where/capture_snapshot.py; $s[0]", True),
            (f"& {{\n{capture}\n{show}\n}}", True),
        ):
            with self.subTest(command=command):
                self.assertEqual(play_session.runs_live_script(command), live)

    def test_script_subcommands_are_read_from_their_position(self):
        for command, live in (
            ("plan_executor.py compile --plan run --snapshot fixture", False),
            ("plan_executor.py verify --snapshot fixture", True),
            ("plan_executor.py $unknown", True),
            ("plan_executor.py status --wo observe", False),
            ("rollback_slots.py steps --verify restore", False),
            ("junction_review.py sheet --input sample", False),
            ("build_campaign.py check --plan run", True),
            ("build_campaign.py check --plan run --snapshot fixture", False),
            ("build_campaign.py check --snapshot=fixture", False),
            ("build_campaign.py check --s=fixture", False),
            ("build_campaign.py run --snapshot fixture", True),
        ):
            with self.subTest(command=command):
                self.assertEqual(play_session.runs_live_script(f"python scripts/{command}"), live)

    def test_heredoc_and_code_arguments_are_not_global_word_lists(self):
        script = "python scripts/capture_snapshot.py"
        for head, live in (("git commit -m 'bash' -F -", False),
                           ("git commit -m 'python' -F -", False),
                           ("bash", True), ("env PYTHONUTF8=1 bash", True)):
            with self.subTest(head=head):
                self.assertEqual(play_session.runs_live_script(f"{head} <<'BODY'\n{script}\nBODY"), live)
        self.assertFalse(play_session.runs_live_script(f"cat <<'BODY'\n$({script})\nBODY"))
        self.assertTrue(play_session.runs_live_script(f"cat <<BODY\n$({script})\nBODY"))
        self.assertTrue(play_session.runs_live_script(f'@"\n$({script})\n"@ | Set-Content notes.md'))

        data = "notice = 'subprocess.run(\"python scripts/capture_snapshot.py\")'"
        for code, live in (
            (f"{data}\nprint(notice)", False),
            (f"import subprocess\n{data}\nsubprocess.run(['git', 'status'])", False),
            ("import subprocess; subprocess.run(['git','add','python','scripts/capture_snapshot.py'])", False),
            ("import subprocess; subprocess.run(['python','scripts/plan_executor.py','compile','--plan','run'])", False),
            ("from subprocess import run; run(args=['python','scripts/capture_snapshot.py'])", True),
            ("import subprocess, sys; subprocess.run([sys.executable,'scripts/capture_snapshot.py'])", True),
            ("import subprocess; cmd = ['python','scripts/capture_snapshot.py']; subprocess.run(cmd)", True),
            ("""import subprocess
subprocess.run(['python', 'scripts/capture_snapshot.py'], cwd='C:/tmp/other-repo')
subprocess.run(['python', 'scripts/capture_snapshot.py'])""", True),
        ):
            with self.subTest(code=code):
                self.assertEqual(play_session.runs_live({"language": "python", "code": code}), live)
        body = f'note = """\n{script}\n"""\nprint(note)'
        self.assertFalse(play_session.runs_live_script(f"python - <<'BODY'\n{body}\nBODY"))
        self.assertFalse(play_session.runs_live_script(f"git commit -m 'bash' -m '{script}'"))

    def test_python_stdin_executes_only_when_selected_as_source(self):
        prefix = "import subprocess, sys\n"
        for code, live in (
            ("subprocess.run([sys.executable, '-'], stdin=open('scripts/capture_snapshot.py'))", True),
            ("subprocess.run(['python', '-u'], stdin=open(file='scripts/capture_snapshot.py'))", True),
            ("subprocess.run(['python', '-', 'verify'], stdin=open('scripts/plan_executor.py'))", True),
            ("subprocess.run(['python', '-', 'compile'], stdin=open('scripts/plan_executor.py'))", False),
            ("subprocess.run(['python', '-'], stdin=open('scripts/capture_snapshot.py'), cwd='C:/temp/other')", True),
            ("subprocess.run(['python', '-'], stdin=open('C:/temp/other/scripts/capture_snapshot.py'))", False),
            ("subprocess.run(['python', '-c', 'print(input())'], stdin=open('scripts/capture_snapshot.py'))", False),
            ("subprocess.run(['python', 'example.py'], stdin=open('scripts/capture_snapshot.py'))", False),
            ("subprocess.run(['cat'], stdin=open('scripts/capture_snapshot.py'))", False),
            ("f = open('scripts/capture_snapshot.py'); subprocess.run(['python','-'], stdin=f)", True),
        ):
            with self.subTest(code=code):
                self.assertEqual(play_session.runs_live({"language": "python", "code": prefix + code}), live)

    def test_shell_stdin_executes_only_when_fed_to_the_python_entry_point(self):
        for command, live in (
            ("python - < scripts/capture_snapshot.py", True),
            ("PYTHONPATH=scripts python - < scripts/capture_snapshot.py", True),
            ("PYTHONPATH='scripts and tests' PYTHONUTF8=1 python - < scripts/capture_snapshot.py", True),
            ("env -- PYTHONPATH=scripts python - < scripts/capture_snapshot.py", True),
            ("'PYTHONPATH=scripts' python - < scripts/capture_snapshot.py", False),
            ("PYTHONPATH=$unknown python - < scripts/capture_snapshot.py", False),
            ("python -<\"scripts/capture_snapshot.py\" # source", True),
            ("python - 0<scripts/capture_snapshot.py", True),
            ("python - verify < scripts/plan_executor.py", True),
            ("python - compile < scripts/plan_executor.py", False),
            ("cat -- scripts/capture_snapshot.py | python -", True),
            ("cat scripts/capture_snapshot.py | PYTHONPATH=scripts python -", True),
            ("env LANG=C cat scripts/capture_snapshot.py | env PYTHONPATH=scripts python -", True),
            ("Get-Content -LiteralPath 'scripts/capture_snapshot.py' | python -", True),
            ("cd scripts; Get-Content capture_snapshot.py | python -", True),
            ("cat scripts/capture_snapshot.py", False),
            ("env LANG=C cat scripts/capture_snapshot.py", False),
            ("Get-Content scripts/capture_snapshot.py", False),
            ("cat scripts/capture_snapshot.py; python -", False),
            ("cat scripts/capture_snapshot.py | python - < sample.txt", False),
            ("cat sample.txt | python -", False),
            ("python - < C:/tmp/copied/scripts/capture_snapshot.py", False),
            ("python - 'label < scripts/capture_snapshot.py'", False),
            ("python - 3<scripts/capture_snapshot.py", False),
            ("python other.py < scripts/capture_snapshot.py", False),
            ("PYTHONPATH=scripts python other.py < scripts/capture_snapshot.py", False),
            ("cat scripts/capture_snapshot.py | python -c 'print(input())'", False),
            ("cat scripts/capture_snapshot.py | env PYTHONPATH=scripts python -c 'print(input())'", False),
        ):
            with self.subTest(command=command):
                self.assertEqual(play_session.runs_live_script(command), live)

    def test_python_run_path_recognizes_the_main_entry_point(self):
        for code, live in (
            ("import runpy; runpy.run_path('scripts/capture_snapshot.py', run_name='__main__')", True),
            ("import runpy as r; r.run_path(path_name='scripts/capture_snapshot.py', run_name='__main__')", True),
            ("from runpy import run_path as run; run('scripts/capture_snapshot.py', None, '__main__')", True),
            ("import runpy; runpy.run_path('scripts/capture_snapshot.py', run_name=custom)", True),
            ("import runpy; runpy.run_path('scripts/capture_snapshot.py')", False),
            ("import runpy; runpy.run_path('scripts/capture_snapshot.py', run_name='inspect')", False),
            ("import runpy; runpy.run_path('C:/temp/other/scripts/capture_snapshot.py', run_name='__main__')", False),
        ):
            with self.subTest(code=code):
                self.assertEqual(play_session.runs_live({"language": "python", "code": code}), live)

    def test_powershell_script_block_output_preserves_the_live_script_classification(self):
        root = play_session.ROOT.as_posix()
        reader = "$source=Get-Content -LiteralPath scripts/capture_snapshot.py -Encoding utf8"
        lines = f"$source=[System.IO.File]::ReadAllLines('{root}/scripts/capture_snapshot.py')"
        consumer = "| Out-File inert_fixture.txt"
        commands = (
            f"& {{\n{reader}\n$source\n}} {consumer}",
            f"{reader}\n& {{\n$source\n}} {consumer}",
            f"& {{\n{lines}\n$source\n}} {consumer}",
        )
        for index, command in enumerate(commands):
            for codex in (False, True):
                with self.subTest(command=command, codex=codex):
                    session = f"read-block-{index}-{codex}"
                    self.assertIsNone(sync_agents.evaluate_claude_hook(
                        {"tool_name": "Bash", "session_id": session, "tool_input": {"command": command}},
                        codex=codex, play_state=self.state, home=self.dir))
                    self.assertTrue(play_session.locked(session, self.state))

    def test_wrapped_and_quoted_launches_still_count(self):
        for command in ("python -X utf8 scripts/capture_snapshot.py", "python -W ignore scripts/capture_snapshot.py",
                        'cmd /c start "" /low /b /wait python scripts/capture_snapshot.py',
                        '"C:/Program Files/Python/python.exe" scripts/capture_snapshot.py', 'bash -c "python scripts/capture_snapshot.py"',
                        "pwsh -Command 'python scripts/plan_executor.py run --wo w'", "if true; then python scripts/capture_snapshot.py; fi",
                        "time python scripts/capture_snapshot.py", "python -m scripts.capture_snapshot",
                        'Start-Process python -ArgumentList "scripts/plan_executor.py","run"', 'echo "$(python scripts/capture_snapshot.py)"',
                        "$out = python scripts/capture_snapshot.py", "python - <<'EOF'\nimport os; os.system('python scripts/capture_snapshot.py')\nEOF",
                        "bash <<EOF\npython scripts/capture_snapshot.py\nEOF", "echo it's ok # don't\npython scripts/capture_snapshot.py"):
            self.assertTrue(play_session.runs_live_script(command), command)
        for command in ("git commit -F - <<EOF\nfix\n\npython scripts/capture_snapshot.py now retries\nEOF",
                        'git commit -m "docs; python scripts/plan_executor.py run"',
                        'git commit -m "$(cat <<\'EOF\'\nnote\npython scripts/capture_snapshot.py\nEOF\n)"',
                        "@'\npython scripts/capture_snapshot.py\n'@ | Set-Content notes.md", "python -m capture_snapshot_notes",
                        'pwsh -Command "Get-Content scripts/capture_snapshot.py"', "bash -c 'grep run scripts/plan_executor.py'"):
            self.assertFalse(play_session.runs_live_script(command), command)
        code = 'import subprocess; subprocess.run(["python", "scripts/capture_snapshot.py"])'
        for given, wanted in (({"commands": ["python scripts/capture_snapshot.py"]}, True),
                              ({"commands": [{"label": "a", "command": "python scripts/capture_snapshot.py"}]}, True),
                              ({"commands": ["git status"]}, False), ({"language": "python", "code": code}, True),
                              ({"language": "python", "code": "subprocess.run(['git', 'add', 'scripts/capture_snapshot.py'])"}, False),
                              ({"language": "python", "code": 'subprocess.run("python scripts/plan_executor.py status", shell=True)'}, False),
                              ({"language": "shell", "code": "python scripts/capture_snapshot.py"}, True)):
            self.assertEqual(play_session.runs_live(given), wanted, given)
        self.ask("mcp__plugin_context-mode_context-mode__ctx_batch", "batch", commands=["python scripts/capture_snapshot.py"], queries=["a"])
        self.ask("mcp__terminal__run_in_terminal", "terminal", command="python scripts/capture_snapshot.py --out x")
        reason = self.ask("Agent", "batch", subagent_type="general-purpose")
        self.assertIn("logs/play-sessions/batch", reason)  # 误锁时市长知道删哪个

    def test_resume_does_not_scan_codex_records_for_claude_sessions(self):
        folder = self.dir / ".codex/sessions/2026/12/24"
        folder.mkdir(parents=True)
        head = {"type": "session_meta", "payload": {"parent_thread_id": "play", "agent_path": "/root/a", "agent_role": "terra_agent"}}
        (folder / "rollout-a.jsonl").write_text(json.dumps(head) + "\n", encoding="utf-8")
        claude = str(self.dir / ".claude/projects/repo/play.jsonl")
        self.assertEqual(agent_runs.role_in("play", str(self.dir / "play.jsonl"), "a", self.dir), "terra_agent")
        self.assertIsNone(agent_runs.role_in("play", claude, "a", self.dir))
        self.assertIsNone(agent_runs.role_in("play", claude, "main", self.dir))

    def test_touching_the_game_locks_the_session_to_the_roster(self):
        starts = {
            "派施工": lambda s: self.ask("Agent", s, subagent_type="builder-ops"),
            "用技能": lambda s: self.ask("Skill", s, skill="/cs2-plan-district"),
            "市长输入命令": lambda s: self.hook(s, hook_event_name="UserPromptSubmit", prompt="/cs2-live-probe 看看"),
            "角色真的调了游戏工具": lambda s: self.hook(s, tool_name="mcp__cs2__cs2_ping", tool_input={}, agent_type="snapshot-analyst") and None,
            "主会话跑联机脚本": lambda s: self.hook(s, tool_name="Bash", tool_input={"command": "nice -n 19 python scripts/capture_snapshot.py --out x"}),
        }
        for number, (label, start) in enumerate(starts.items()):
            with self.subTest(start=label):
                play = f"play{number}"
                self.assertIsNone(self.ask("Agent", play, subagent_type="general-purpose"))
                self.assertIsNone(start(play))
                for name in sync_agents.ALL_NAMES:
                    self.assertIsNone(self.ask("Agent", play, subagent_type=name))
                for given in ({"subagent_type": "general-purpose"}, {"subagent_type": "sonnet-agent"}, {"subagent_type": "fork"},
                              {"subagent_type": "Explore"}, {}, {"subagent_type": "Builder-Ops"}):
                    self.assertIn("只许派", self.ask("Agent", play, **given), given)
                    self.assertIn("只许派", self.ask("Task", play, **given), given)
                self.assertIn("动态工作流", self.ask("Workflow", play, script="agent('x', {agentType: 'road-network-agent'})"))
                self.assertIsNone(self.ask("Agent", session="dev", subagent_type="general-purpose"))  # 别的会话不受牵连

    def test_helpers_sent_out_before_the_lock_cannot_be_resumed(self):
        folder = self.dir / "play" / "subagents"
        folder.mkdir(parents=True)
        for agent_id, kind in (("a1", "sonnet-agent"), ("a2", "road-network-agent")):
            (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps({"agentType": kind}), encoding="utf-8")
        self.assertIsNone(self.ask("SendMessage", to="a1", message="继续"))
        self.assertIsNone(self.ask("Agent", subagent_type="general-purpose", name="helper"))
        self.ask("Agent", subagent_type="builder-ops")
        self.assertIn("只许派", self.ask("Agent", subagent_type="general-purpose", name="late"))
        self.assertIsNone(self.ask("SendMessage", to="late", message="没派成的名字不影响给同名会话发消息"))
        for to in ("a1", "helper", "Helper", "helper [3fa9c1]"):
            self.assertIn("不能续用编制外", self.ask("SendMessage", to=to, message="继续"), to)
        for to in ("a2", "local_22b1744c-2b1c", "主会话"):
            self.assertIsNone(self.ask("SendMessage", to=to, message="继续"))

    def test_codex_dispatch_follows_the_same_rule(self):
        spawn = "collaborationspawn_agent"  # 桌面版的派单工具带命名空间
        self.assertIsNone(self.ask(spawn, agent_type="terra_agent", task_name="a"))
        self.assertIsNone(self.ask(spawn, agent_type="snapshot-analyst", task_name="b"))
        self.assertIsNone(self.ask(spawn, agent_type="road-network-agent", task_name="c"))
        for given in ({"agent_type": "terra_agent"}, {"agent_type": "default"}, {}):
            self.assertIn("只许派", self.ask(spawn, task_name="d", **given))
            self.assertIn("只许派", self.ask("spawn_agent", task_name="d", **given))
        folder = self.dir / ".codex/sessions/2026/12/24"
        folder.mkdir(parents=True)
        for name, role in (("a", "terra_agent"), ("b", None), ("c", "road-network-agent")):  # 没写角色的就是 default
            head = {"type": "session_meta", "payload": {"parent_thread_id": "play", "agent_path": f"/root/{name}", "agent_role": role}}
            (folder / f"rollout-{name}.jsonl").write_text(json.dumps(head) + "\n", encoding="utf-8")
        for target, kind in (("a", "terra_agent"), ("/root/a", "terra_agent"), ("b", "default")):
            self.assertIn(kind, self.ask("collaborationfollowup_task", target=target, message="继续"))
        for target in ("c", "/root/c", "/root"):
            self.assertIsNone(self.ask("collaborationfollowup_task", target=target, message="继续"))

    def test_codex_roles_read_by_shell_but_do_not_patch_files(self):
        def ask(tool, role, command):
            out = sync_agents.evaluate_claude_hook({"tool_name": tool, "tool_input": {"command": command}, "agent_type": role}, codex=True)
            return out and out["hookSpecificOutput"]["permissionDecision"]
        report = f"*** Begin Patch\n*** Update File: {sync_agents.REPORT_WRITE_PATH}\n+x\n*** End Patch"
        other = "*** Begin Patch\n*** Update File: scripts/city_plan.py\n+x\n*** End Patch"
        self.assertIsNone(ask("Bash", "redteam-auditor", "Get-Content docs/manual/INDEX.md"))
        self.assertIsNone(ask("apply_patch", "redteam-auditor", report))
        self.assertEqual(ask("apply_patch", "redteam-auditor", report.replace("*** End", other[16:])), "deny")
        self.assertEqual(ask("apply_patch", "road-network-agent", other), "deny")
        self.assertIsNone(ask("apply_patch", "", other))  # 开发会话照常改代码
        self.assertEqual(ask("mcp__cs2__cs2_build_road", "", "{}"), "deny")

    def test_bureaus_write_only_their_own_part_and_run_only_the_plan_checks(self):
        def ask(role, tool="Write", codex=False, **given):
            out = sync_agents.evaluate_claude_hook({"tool_name": tool, "tool_input": given, "agent_type": role}, codex=codex)
            return out["hookSpecificOutput"]["permissionDecision"] if out else "pass"
        road, parts = "road-network-agent", "logs/plans/accept02-a.parts/"
        for role, path, wanted in (
                (road, parts + f"{road}.json", "allow"), (road, parts + f"{road}.md", "allow"),
                (road, "logs/demo/plans/x.parts/" + f"{road}.json", "allow"), (road, parts + "transit-rail-agent.json", "deny"),
                (road, "logs/plans/accept02-a.json", "deny"), (road, parts + f"../{road}.json", "deny"), (road, "scripts/city_plan.py", "deny"),
                ("plan-reviewer", parts + "plan-reviewer.md", "allow"), ("plan-reviewer", parts + f"{road}.json", "deny"),
                ("snapshot-analyst", parts + "snapshot-analyst.json", "deny")):
            self.assertEqual(ask(role, file_path=path), wanted, path)
        patch = "*** Begin Patch\n*** Update File: {}\n+x\n*** End Patch"
        self.assertEqual(ask(road, "apply_patch", True, command=patch.format(parts + f"{road}.json")), "pass")
        self.assertEqual(ask(road, "apply_patch", True, command=patch.format("logs/plans/accept02-a.json")), "deny")
        check = f"python scripts/plan_parts.py check --plan p --part {parts}{road}.json --snapshot s"
        for role, command, wanted in (
                (road, check, "pass"), (road, "nice -n 19 " + check, "pass"), (road, check + "; rm x", "deny"), (road, check + " > logs/x", "deny"),
                (road, "python scripts/plan_parts.py merge --plan p --snapshot s --out n", "deny"), (road, "python -c 'print(1)'", "deny"),
                ("plan-reviewer", "python scripts/city_plan.py validate --plan p --snapshot s", "pass"),
                ("plan-reviewer", "python scripts/city_plan.py validate --plan p --snapshot s --out logs/plans/p.json", "deny"),
                ("plan-reviewer", "python scripts/city_plan.py approve --plan p", "deny")):
            self.assertEqual(ask(role, "Bash", command=command), wanted, command)
        validate = "python scripts/city_plan.py validate --plan p --snapshot s"
        for extra in (" -o scripts/v.json", " -oscripts/v.json", " --ou x", " --o=x", " $'-o' x", " {-o,x}", ' "-"o x'):
            self.assertEqual(ask("plan-reviewer", "Bash", command=validate + extra), "deny", extra)
        for flags in ("-Bcprint", "-Bmpip", "-Xutf8 -Bcprint", "-X importtime"):  # -B 后面粘着 -c、-m 就是跑任意代码
            for codex in (False, True):
                self.assertEqual(ask(road, "Bash", codex, command=f"python {flags} " + check.removeprefix("python ")), "deny", flags)
        self.assertEqual(ask(road, "Bash", command="python -B -X utf8 " + check.removeprefix("python ")), "pass")
        for command in ("python scripts/city_plan.py compare --plans a.json b.json --snapshot s",
                        "python scripts/city_plan.py check-built --plan p --base b --phases 1 2 --approval a",
                        "python scripts/consultation.py check --plan p --phases 29 30 --base b",
                        "python scripts/plan_parts.py brief --agent plan-reviewer --plan p --snapshot s --phases 29",
                        validate + " --phase 3", "nice -n 19 python -X utf8 " + validate.removeprefix("python ")):
            self.assertEqual(ask("plan-reviewer", "Bash", command=command), "pass", command)
        for command, wanted in (  # Codex 端各局照常读文件、跑校验，写文件的写法拒绝
                ("Get-Content docs/manual/01-road-network.md", "pass"), ('rg -n "->" docs/manual', "pass"),
                ('rg -o "python" docs/manual 2>$null', "pass"), (check, "pass"), (f"echo x > {parts}transit-rail-agent.json", "deny"),
                ("Get-Content a | Set-Content b", "deny"), ("cat a | tee b", "deny"), ("'x' | Out-File b", "deny"), ("rm scripts/a.py", "deny"),
                ('bash -c "echo x > b"', "deny"), ("python -c \"open('b','w')\"", "deny"),
                ("timeout 60 python -c 'x'", "deny"), ("env python -c 'x'", "deny"), ("cmd /c copy a AGENTS.md", "deny"),
                ('"C:\\Program Files\\Python312\\python.exe" -c "x"', "deny"), ('"python" -c "x"', "deny"),
                (validate + " -o AGENTS.md", "deny"), ("python scripts/city_plan.py approve --plan p", "deny")):
            self.assertEqual(ask("plan-reviewer" if "city_plan" in command else road, "Bash", True, command=command), wanted, command)

    def test_opencode_only_the_director_can_reach_the_game_and_only_through_the_roster(self):
        def effect(rules, action, resource):
            found = [r["effect"] for r in rules if fnmatch.fnmatchcase(action, r["action"]) and fnmatch.fnmatchcase(resource, r["resource"])]
            return found[-1] if found else "allow"  # 用户的全局配置默认放行，项目规则排在后面
        head = sync_agents._render_opencode_director().split("---")[1]
        director = [dict(zip(("action", "resource", "effect"), map(json.loads, found))) for found in
                    re.findall(r'- action: (".*?")\n    resource: (".*?")\n    effect: (".*?")', head)]
        project = sync_agents.CS2_TOP_DENY_RULES
        for role in sync_agents.ALL_NAMES:
            self.assertEqual(effect(project + director, "subagent", role), "allow")
        for other in ("general", "explore", "oracle", "cs2-director"):
            self.assertEqual(effect(project + director, "subagent", other), "deny")
            self.assertEqual(effect(project, "subagent", other), "allow")
        for role in ("builder-ops", "snapshot-analyst", "carto-visual-inspector"):
            self.assertEqual(effect(project, "subagent", role), "deny")
        self.assertEqual(effect(project, "skill", "cs2-plan-district"), "deny")
        self.assertEqual(effect(project + director, "skill", "cs2-plan-district"), "allow")
        self.assertEqual(effect(project + director, "cs2_cs2_build_road", "*"), "deny")
        for command in ("python scripts/capture_snapshot.py --out x", "nice -n 19 python -B scripts/plan_executor.py run --wo w",
                        "python scripts\\rollback_slots.py save", "python scripts/local_traffic_run.py",
                        "python scripts/local_traffic_observe.py", "python scripts/local_traffic_finalize.py"):
            self.assertEqual(effect(project, "shell", command), "deny", command)
        for command in ("python -m unittest scripts/tests/test_capture_snapshot.py", "git diff scripts/capture_snapshot.py",
                        "python scripts/plan_executor.py status --wo w", "python scripts/sync_agents.py --check",
                        "python scripts/local_traffic_admission.py --wo w"):
            self.assertEqual(effect(project, "shell", command), "allow", command)
        builder = sync_agents._build_opencode_config({n: {"tools": ["Bash"]} for n in sync_agents.ALL_NAMES})["agents"]["builder-ops"]
        self.assertEqual(effect(project + builder["permissions"], "shell", "python scripts/plan_executor.py run --wo w"), "allow")
        seat = sync_agents._opencode_rules_for("plan-reviewer", {"tools": ["Bash"]})
        validate = "python scripts/city_plan.py validate --plan p --snapshot s"
        self.assertEqual(effect(seat, "shell", validate), "allow")
        for extra in (" -o x", " -ox", ' "-o" x', " --ou x", " $'-o' x"):
            self.assertEqual(effect(seat, "shell", validate + extra), "deny", extra)

    def test_a_hook_without_a_session_id_is_refused(self):
        for session in ("", "../x"):
            with self.assertRaises(ValueError):  # run_claude_hook 把异常一律当拒绝
                self.ask("Agent", session, subagent_type="general-purpose")

    def test_sessions_locked_at_the_same_moment_do_not_overwrite_each_other(self):
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda n: play_session.lock(f"s{n}", "测试", self.state), range(64)))
            list(pool.map(lambda n: self.ask("Agent", "dev", subagent_type="general-purpose", name=f"n{n}"), range(64)))
        self.assertTrue(all(play_session.locked(f"s{n}", self.state) for n in range(64)))
        self.ask("Agent", "dev", subagent_type="builder-ops")
        self.assertTrue(all(self.ask("SendMessage", "dev", to=f"n{n}", message="继续") for n in range(64)))

    def test_same_session_keeps_one_first_lock_reason(self):
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda n: play_session.lock("shared", f"实验 {n}", self.state), range(16)))
        marker = self.state / "shared"
        first = marker.read_text(encoding="utf-8")
        self.assertRegex(first, r" 实验 (?:[0-9]|1[0-5])\n\Z")
        play_session.lock("shared", "后来", self.state)
        self.assertEqual(marker.read_text(encoding="utf-8"), first)


if __name__ == "__main__":
    unittest.main()
