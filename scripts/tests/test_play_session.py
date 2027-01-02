"""派单锁：碰过游戏的会话只许派编制内的角色，开发会话不受限。Claude 和 Codex 走钩子的真实入口，OpenCode 查权限规则。"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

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

    def test_z3_is_a_builder_only_live_entry_at_its_repository_path(self):
        path = "scripts/release-tools/z3/run.py"
        command = f"python {path} 104 PK-W1 --proposal example"
        for shell in (command, r"python scripts\release-tools\z3\run.py 104 PK-W1",
                      f'python "{play_session.ROOT.as_posix()}/{path}" 104 PK-W1',
                      f"cd $WORKDIR; {command}",
                      f"py -3 {path} 104 PK-W1",
                      "cd scripts/release-tools/z3 && python run.py 104 PK-W1",
                      "cd scripts/release-tools/z3; py -3 run.py 104 PK-W1",
                      f"pwsh -Command 'python {path} 104 PK-W1'",
                      f"python scripts/capture_snapshot.py; {command}"):
            self.assertIn(play_session.Z3_ENTRY, play_session.live_scripts({"command": shell}), shell)
        self.assertIn(play_session.Z3_ENTRY, play_session.live_scripts({"commands": ["python scripts/capture_snapshot.py", command]}))
        for shell in (f"python {path} --help", f"Get-Content {path}", "python scripts/run.py 104 PK-W1",
                      "python scripts/other/release-tools/z3/run.py 104 PK-W1", "python run.py 104 PK-W1",
                      "cd $WORKDIR; python run.py 104 PK-W1", f"cd $WORKDIR; python {path} --help",
                      f"cd C:/unrelated && {command}"):
            self.assertFalse(play_session.runs_live({"command": shell}), shell)
        for codex in (False, True):
            for role in ("", "snapshot-analyst", "carto-visual-inspector", "road-network-agent"):
                out = sync_agents.evaluate_claude_hook(
                    {"session_id": "non-builder", "agent_type": role, "tool_name": "Bash", "tool_input": {"command": command}},
                    play_state=self.state, codex=codex,
                )
                self.assertIn("只有 builder-ops", out["hookSpecificOutput"]["permissionDecisionReason"])
            builder = {"session_id": f"builder-{codex}", "agent_type": "builder-ops", "tool_name": "Bash", "tool_input": {"command": command}}
            self.assertIsNone(sync_agents.evaluate_claude_hook(builder, play_state=self.state, codex=codex))
            self.assertTrue(play_session.locked(builder["session_id"], self.state))

    def test_which_commands_count_as_running_a_live_script(self):
        for command in ("python scripts/capture_snapshot.py --out x", f'cd "{play_session.ROOT}" && nice -n 19 timeout 590 python -u -B scripts/plan_executor.py run --wo w',
                        "py scripts/rollback_slots.py save", ".\\scripts\\capture_snapshot.py", "uv run scripts/junction_review.py sample",
                        "PYTHONUTF8=1 python \\\n scripts/plan_executor.py observe", "python scripts/capture_snapshot.py; python x.py --help",
                        "python scripts/plan_executor.py preview --plan p --phase 1 --out f",
                        "python scripts/bridge_guard.py GET /state --execute",
                        "python scripts/household_release.py release --count 3000 --lock-token T",
                        "python scripts/decor.py scan --area a.json --out o.json",
                        "python scripts/decor.py pm-preview --area a.json --token T",
                        "python scripts/decor.py pm-cancel --token T"):
            self.assertTrue(play_session.runs_live_script(command), command)
        for command in ("python scripts/capture_snapshot.py --help", "python scripts/capture_snapshot.py -h",
                        "python scripts/plan_executor.py compile --plan p", "python scripts/rollback_slots.py status",
                        "python scripts/plan_executor.py preview --help",
                        "python scripts/decor.py layout --area a.json --out f.json",
                        "python -m unittest scripts/tests/test_capture_snapshot.py", "python -m py_compile scripts/capture_snapshot.py",
                        "ruff check scripts/capture_snapshot.py", "grep -rn python scripts/capture_snapshot.py",
                        "git log --grep python -- scripts/capture_snapshot.py", "pytest scripts/tests/test_rollback_slots.py -k save"):
            self.assertFalse(play_session.runs_live_script(command), command)

    def test_only_scripts_of_this_repository_count(self):
        root, copy, run = play_session.ROOT.as_posix(), "C:/x/tmp/CS2-SeaRoc", "python scripts/plan_executor.py observe --wo a.json"
        child = "import subprocess\nW='{}'\nsubprocess.run(['python','scripts/plan_executor.py','run'],cwd=W)"
        for command in (f'cd "{copy}"; {run}', f'W="{copy}"; cd "$W" && {run}', f'python "{copy}/scripts/plan_executor.py" observe', f'(cd "{copy}" && {run})',
                        f"T=$(mktemp -d); cp -r scripts $T; cd $T; {run}", f"bash -c 'cd \"{copy}\" && {run}'", f'cd "{copy}"; python -m scripts.capture_snapshot',
                        f"python - <<'E'\n{child.format(copy)}\nE", f"$W = '{copy}'; Set-Location $W; {run}",
                        f'Start-Process python -ArgumentList "scripts/plan_executor.py","run" -WorkingDirectory "{copy}"'):
            self.assertFalse(play_session.runs_live({"command": command}, root), command)
        # 回到本仓库、绝对路径指着本仓库，或认不出在哪个目录，都照样算
        for command in (f'cd "{copy}"; cd "{root}"; {run}', f'(cd "{copy}"; ls); {run}', f'X=$(cd "{copy}" && pwd); {run}', f'pushd "{copy}"; popd; {run}',
                        f'cd "{copy}" && python "{root}/scripts/plan_executor.py" run', "cd scripts && python plan_executor.py run", f'cd "$UNKNOWN"; {run}',
                        f'W=$(git rev-parse --show-toplevel); cd "$W"; {run}', f"python - <<'E'\n{child.format(root)}\nE"):
            self.assertTrue(play_session.runs_live({"command": command}, root), command)
        self.assertFalse(play_session.runs_live({"command": run}, copy))
        self.assertTrue(play_session.runs_live({"command": run, "workdir": root}, copy))

    def test_checkout_paths_with_spaces_are_resolved_by_the_hook(self):
        checkout = self.dir / "SeaRoc 换机验收 1228"
        other = self.dir / "Other checkout"
        checkout.mkdir()
        other.mkdir()
        checkout_path, other_path = checkout.as_posix(), other.as_posix()
        z3 = "scripts/release-tools/z3/run.py"
        commands = (
            f'cd "{other_path}"; cd "{checkout_path}"; python scripts/plan_executor.py run --wo a.json',
            f'cd "{other_path}"; python "{checkout_path}/{z3}" 104 PK-W1',
            f'Start-Process python -ArgumentList "{z3}","104","PK-W1" -WorkingDirectory "{checkout_path}"',
        )
        with patch.object(play_session, "ROOT", checkout):
            for index, command in enumerate(commands):
                with self.subTest(command=command):
                    session = f"live-{index}"
                    self.assertIsNone(self.hook(session, tool_name="Bash", tool_input={"command": command}, agent_type="builder-ops"))
                    self.assertTrue(play_session.locked(session, self.state))
                    self.assertFalse(play_session.runs_live({"command": command.replace(checkout_path, other_path)}))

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
        look = f"python scripts/plan_parts.py brief --agent {road} --plan p --snapshot s"  # 看现场的几个只读选项，坐标可以是负数
        for extra, wanted in ((" --jams", "pass"), (" --highways --page 2", "pass"), (" --box -2700 -1500.5 -1300 300", "pass"),
                              (" --along -600 0 400 -200", "pass"), (" --box -2700 -o x", "deny"), (" --box -1e3 0 1 1", "deny"),
                              (" --box -2700 0 1 1 > x", "deny"), (" --boxes 1", "deny"), (" -1x", "deny"), (" --out x", "deny")):
            for codex in (False, True):
                self.assertEqual(ask(road, "Bash", codex, command=look + extra), wanted, (extra, codex))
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
        def matches(value, pattern):
            # OpenCode 只展开 *、?，把 [::1] 当作字面值，并统一路径分隔符。
            expr = re.escape(pattern.replace("\\", "/")).replace(r"\*", ".*").replace(r"\?", ".")
            if expr.endswith(r"\ .*"):
                expr = expr[:-4] + "( .*)?"
            return re.fullmatch(expr, value.replace("\\", "/")) is not None

        def effect(rules, action, resource):
            found = [r["effect"] for r in rules if matches(action, r["action"]) and matches(resource, r["resource"])]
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
                        "python scripts\\rollback_slots.py save"):
            self.assertEqual(effect(project, "shell", command), "deny", command)
        for command in ("python -m unittest scripts/tests/test_capture_snapshot.py", "git diff scripts/capture_snapshot.py",
                        "python scripts/plan_executor.py status --wo w", "python scripts/sync_agents.py --check"):
            self.assertEqual(effect(project, "shell", command), "allow", command)
        agents = sync_agents._build_opencode_config({n: {"tools": ["Bash"]} for n in sync_agents.ALL_NAMES})["agents"]
        builder = agents["builder-ops"]
        self.assertEqual(effect(project + builder["permissions"], "shell", "python scripts/plan_executor.py run --wo w"), "allow")
        for command in ("python scripts/release-tools/z3/run.py 104 PK-W1", r"python scripts\release-tools\z3\run.py 104 PK-W1",
                        "py -3 scripts/release-tools/z3/run.py 104 PK-W1", r"py.exe scripts\release-tools\z3\run.py 104 PK-W1",
                        "cd scripts/release-tools/z3 && python run.py 104 PK-W1", "cd scripts/release-tools/z3; py -3 run.py 104 PK-W1"):
            for role in ("build", "snapshot-analyst", "carto-visual-inspector"):
                self.assertEqual(effect(project + agents[role]["permissions"], "shell", command), "deny", (role, command))
            self.assertEqual(effect(project + builder["permissions"], "shell", command), "allow", command)
        self.assertEqual(effect(project, "shell", "python scripts/run.py 104 PK-W1"), "allow")
        self.assertEqual(effect(project, "shell", "cd scripts/test && py run.py 104 PK-W1"), "allow")
        self.assertEqual(effect(project + builder["permissions"], "shell", "curl http://[::1]:8642/state"), "deny")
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


if __name__ == "__main__":
    unittest.main()
