#!/usr/bin/env python3
"""sync_agents.py — 从 docs/agents/*.md 单一真源生成 Claude Code / OpenCode V2 / Codex 配置，并全量校验生成物与权限隔离。

--check 只读：在内存中全量计算预期 Agent 正文、opencode.jsonc、.claude/settings.json、
docs/agents/REGISTRY.json 与三处 Skill 副本，逐字节比对，不写任何文件。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import play_session  # noqa: E402
import source_contract as sc  # noqa: E402
import work_order_lock  # noqa: E402

AGENTS_DIR = ROOT / "docs" / "agents"
CLAUDE_AGENTS = ROOT / ".claude" / "agents"
OPENCODE_AGENTS = ROOT / ".opencode" / "agents"
CODEX_AGENTS = ROOT / ".codex" / "agents"
CODEX_HOOKS = ROOT / ".codex" / "hooks.json"
SKILLS_DIR = ROOT / "docs" / "skills"
CLAUDE_SKILLS = ROOT / ".claude" / "skills"
OPENCODE_SKILLS = ROOT / ".opencode" / "skills"
OPENCODE_LOCAL = ROOT / ".opencode" / "opencode.jsonc"  # 只在本机，写具体型号
MODEL_PROFILES = ROOT / "docs" / "agents" / "model-profiles.json"
MANUAL_DIR = ROOT / "docs" / "manual"
READ_SPAN_TOKENS = 12000
# 角色正文压缩后仍在，读过的手册、方案和工具输出不在，所以恢复办法写在正文里。
COMPACTION_TEXT = """## 上下文快满时

- 结论、坐标、编号和待办边做边写进自己的产物文件（分块、提案卡、审核报告、工单状态、回执），不攒到最后。
- 上下文被压缩过，先从文件重读再继续：派单里写的输入、自己的产物、工单状态和锁，规划局再重读本册相关行段。摘要里的坐标、数量和条款只用来定位，不直接拿来用。"""
CLAUDE_ALIASES = ("haiku", "sonnet", "opus", "inherit")
EFFORTS = ("low", "medium", "high", "xhigh")
AGENTS_SKILLS = ROOT / ".agents" / "skills"
CLAUDE_SETTINGS = ROOT / ".claude" / "settings.json"
OPENCODE_JSONC = ROOT / "opencode.jsonc"
REGISTRY = AGENTS_DIR / "REGISTRY.json"
AGENTS_MD = ROOT / "AGENTS.md"
OPS_SCRIPT = ROOT / "scripts" / "sync_agents.py"
WORK_ORDER_LOCK_SCRIPT = "scripts/work_order_lock.py"
WORK_ORDER_LOCK_PATH = ROOT / "scripts" / "work_order_lock.py"
REPORT_WRITE_PATH = "logs/manual-audit-report.md"
LOCK_FILE_REL = "logs/work-order.lock"
LOCK_FIELDS = ("owner", "token", "save_id", "run_id", "wo_id", "synthetic", "revision", "pid", "timestamp")
BUILDER_LOCK_COMMAND_FLAGS = (
    "--owner builder-ops",
    "--save-id <save_id>",
    "--run-id <run_id>",
    "--wo-id <wo_id>",
    "--synthetic true|false",
    "--revision <revision>",
)

REQUIRED_SKILLS = ["cs2-live-probe", "cs2-city-checkup", "cs2-fix-traffic", "cs2-plan-district"]
PLANNER_NAMES = ["road-network-agent", "transit-rail-agent", "active-parking-agent", "freight-logistics-agent",
                 "landuse-housing-agent", "economy-fiscal-agent", "utilities-grid-agent", "public-services-agent",
                 "eco-resilience-agent", "urban-design-perf-agent", "industry-resources-agent", "tourism-leisure-agent",
                 "public-safety-agent", "aviation-maritime-agent", "traffic-control-agent"]
PLAN_REVIEWER = "plan-reviewer"
WORKERS = ["snapshot-analyst", "builder-ops", "carto-visual-inspector", "redteam-auditor", PLAN_REVIEWER]
ALL_NAMES = PLANNER_NAMES + WORKERS
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch"}
SHELL_TOOLS = {"Bash", "PowerShell"}
GAME_WRITER = "builder-ops"
REPORT_WRITER = "redteam-auditor"
REPORT_POLICY_DOMAIN = "report_writer"
# 编方案和审方案的席位：只能写自己名下的分块、提案卡或审核报告，命令行只能跑下面几条离线校验。
PLAN_SEATS = [*PLANNER_NAMES, PLAN_REVIEWER]
PLAN_WRITE_PATH = "logs/plans/<proposal_id>.parts/<agent>.json|.md"
PLAN_COMMANDS = {
    "author": ("plan_parts.py brief", "plan_parts.py check"),
    "reviewer": ("plan_parts.py brief", "plan_parts.py check", "city_plan.py validate", "city_plan.py compare",
                 "city_plan.py check-built", "consultation.py check"),
}
SHELL_JOINERS = (";", "&", "|", "<", ">", "`", "$(", "\n", "--out")  # 拼接、重定向和另写文件的写法一律不许
# 只认这几个选项；别的一律拒绝，免得 -o、--ou 这类写法覆盖任意文件。
PLAN_OPTIONS = frozenset(("--plan", "--plans", "--snapshot", "--phase", "--phases", "--agent", "--part", "--base",
                          "--approval", "--ids", "-h", "--help",
                          "--jams", "--highways", "--box", "--along", "--page"))  # 只读看现场（市长 2026-12-31 同意）
# OpenCode 只能按字符匹配：另写文件的选项写法、能在运行时拼出选项的 $ 和花括号一律拒绝。
OPENCODE_PLAN_DENY = (" -o", '"-o', "'-o", "\\-", " --o", '"--o', "'--o", "$", "{")
# Codex 的编制内席位要用命令行读文件，不能照搬白名单：拒绝重定向和常见的写文件命令，python 只许跑白名单里的几条。
AT_COMMAND = r"(?:^|[;|&({\n]|\s-(?:c|command)\s+[\"'])[ \t]*(?:&[ \t]*)?(?:(?:nice\s+-n\s+\d+|timeout\s+\S+|env|cmd\s+/c)\s+)*(?:[\"'][^\"'\n]*[\\/]|[\w:.\\/-]*[\\/])?[\"']?"
CODEX_PYTHON = re.compile(rf"(?i){AT_COMMAND}(?:python[\d.]*|py)(?:\.exe)?[\"']?(?=\s|$)")
CODEX_WRITERS = re.compile(
    rf"(?i){AT_COMMAND}(?:tee|tee-object|set-content|add-content|out-file|clear-content|new-item|copy-item|move-item|"
    r"remove-item|rename-item|export-csv|export-clixml|cp|mv|rm|rmdir|del|erase|copy|move|ren|ni|sc|ac|clc|cpi|mi|ri|rni|"
    r"git\s+(?:checkout|restore|apply|reset|stash|clean|rm|mv)|sed\s+(?:\S+\s+)*?-i\S*)(?=\s|$)|"
    r"\b(?:WriteAllText|WriteAllLines|WriteAllBytes|AppendAllText)\b|\s-OutFile\b")
EXPECTED_SHELL_USERS = sorted(["builder-ops", "carto-visual-inspector", "snapshot-analyst"])
EXPECTED_CS2_NON_WRITER_USERS = sorted(["carto-visual-inspector", "snapshot-analyst"])
KB_TOOLS = {
    "mcp__cities2-kb__search_encyclopedia",
    "mcp__cities2-kb__get_encyclopedia_entry",
    "mcp__cities2-kb__source_status",
}
PLANNER_TOOLS = {"Read", "Grep", "Glob", "Write", "Edit", "Bash"} | KB_TOOLS
BUILDER_TOOLS = {"Read", "Grep", "Glob", "Bash", "mcp__cs2__*",
                 "mcp__cities2-kb__search_encyclopedia", "mcp__cities2-kb__get_encyclopedia_entry"}
REDTEAM_TOOLS = {"Read", "Grep", "Glob", "Write"} | KB_TOOLS
SNAPSHOT_BASE_TOOLS = {"Read", "Grep", "Glob", "Bash"} | KB_TOOLS
CARTO_EXPECTED_CS2 = {
    "mcp__cs2__get_camera", "mcp__cs2__set_camera", "mcp__cs2__screenshot", "mcp__cs2__game_state",
    "mcp__cs2__list_roads", "mcp__cs2__list_buildings", "mcp__cs2__gridmap", "mcp__cs2__terrain", "mcp__cs2__traffic",
}

BRIDGE_GUARD_MARKER = "[CS2-BRIDGE-GUARD]"
BRIDGE_GUARD_SCRIPT = "scripts/bridge_guard.py"
BRIDGE_GUARD_PATH = ROOT / "scripts" / "bridge_guard.py"
BRIDGE_ENDPOINTS = ("127.0.0.1:8642", "localhost:8642", "CS2_BRIDGE_URL")
BRIDGE_GUARD_TEXT = (
    f"{BRIDGE_GUARD_MARKER} 非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；"
    f"所有获授权 HTTP 只能经 {BRIDGE_GUARD_SCRIPT}（只读 GET 白名单仅限授权只读角色 "
    "snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 logs/work-order.lock "
    "并经 bridge_guard.py，禁止直接 socket/curl 或任意路径/方法）；"
    "CS2 实时接口优先只经白名单 MCP 工具。桥接地址覆盖 127.0.0.1:8642、localhost:8642、[::1]:8642、"
    "127.1:8642 或 CS2_BRIDGE_URL。此为提示词+配置+sync_agents.py --check 的协作式执行边界，"
    "不声称能阻止恶意任意代码，残余 OS 层风险另报。"
)
BRIDGE_DENY_TOKENS = (
    "127.0.0.1",
    "127.1",
    "[::1]",
    "::1",
    "localhost",
    "CS2_BRIDGE_URL",
    "cs2_bridge_url",
    "8642",
    "str(8642)",
    "8000+642",
    "8000 + 642",
)
SHELL_DENY_RULES = [
    {"action": "shell", "resource": f"*{token}*", "effect": "deny"}
    for token in BRIDGE_DENY_TOKENS
]
WEB_DENY_RULES = [
    {"action": "webfetch", "resource": f"*{token}*", "effect": "deny"}
    for token in BRIDGE_DENY_TOKENS
]
REQUIRED_BRIDGE_DENY_TOKENS = ("127.0.0.1", "127.1", "[::1]", "localhost", "8642", "str(8642)", "8000+642")
# OpenCode 没有派单钩子，用权限规则达到同样效果：碰游戏的三个角色和 cs2-* 技能只有 cs2-director 入口用得了，
# 而这个入口只能派编制内的角色。build 等平时的入口不受影响，照样可以派通用助手改代码。
OPENCODE_DIRECTOR = "cs2-director"
PLAY_ONLY_DENY_RULES = (
    [{"action": "subagent", "resource": role, "effect": "deny"} for role in play_session.GAME_ROLES]
    + [{"action": "skill", "resource": f"{play_session.SKILLS}*", "effect": "deny"}]
)
# build 等入口直接跑联机脚本就绕过了上面的分工；施工、采数角色自己的 shell 放行排在后面，不受影响。
Z3_SHELL_PATH = play_session.Z3_ENTRY
Z3_SHELL_DIRECTORY = f"scripts/{Z3_SHELL_PATH.rsplit('/', 1)[0]}"
Z3_DENY_RULES = [
    {"action": "shell", "resource": resource, "effect": "deny"}
    for resource in (
        *(f"{python}{Z3_SHELL_PATH}*" for python in ("*python*", "py *", "* py *", "*py.exe *")),
        *(f"*cd *{Z3_SHELL_DIRECTORY}*{joiner}*py* run.py*" for joiner in ("&&", ";")),
    )
]
NEXT_FEED_DENY_RULES = [
    {"action": "shell", "resource": f"*{entry}* --live*", "effect": "deny"}
    for entry in (play_session.NEXT_FEED_ENTRY, "-m scripts.next_feed", "-m next_feed")
]
LIVE_DENY_RULES = [
    {"action": "shell", "resource": f"*python*{sep}{script}*{f' {need}*' if need else ''}", "effect": "deny"}
    for script, needs in play_session.LIVE.items()
    if script not in (play_session.Z3_ENTRY, play_session.NEXT_FEED_ENTRY)
    for need in (sorted(needs) if needs else [""])
    for sep in ("/", "\\", " ")
] + Z3_DENY_RULES + NEXT_FEED_DENY_RULES
CS2_TOP_DENY_RULES = ([{"action": "cs2_*", "resource": "*", "effect": "deny"}] + SHELL_DENY_RULES + WEB_DENY_RULES
                      + PLAY_ONLY_DENY_RULES + LIVE_DENY_RULES)
# Known runtime/global agents (outside the project seats) whose global config
# may append a wildcard allow; project config appends these deny rules last so
# Main and generic agents stay locked out of CS2/bridge while builder-ops keeps
# its explicit agent-scoped exception.
RUNTIME_LOCK_AGENTS: dict[str, dict[str, Any]] = {
    "build": {"mode": "primary"},
    "plan": {"mode": "primary"},
    "general": {},
    "explore": {},
    "explore-quick": {"mode": "subagent"},
    "mimo-worker": {"mode": "subagent"},
    "tester": {"mode": "subagent"},
    "reviewer": {"mode": "subagent"},
    "reviewer-deep": {"mode": "subagent"},
    "release-auditor": {"mode": "subagent"},
    "oracle": {"mode": "subagent"},
    "observer": {"mode": "subagent"},
}


def parse_agent(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: missing YAML frontmatter")
    fm: dict[str, Any] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip()
            if k == "tools":
                fm[k] = json.loads(v)
            elif k == "write":
                fm[k] = v.lower() == "true"
            elif k in ("output_limit_lines", "max_turns"):
                fm[k] = int(v)
            else:
                fm[k] = v
    fm["prompt"] = m.group(2).strip()
    fm["_raw"] = text
    return fm


def model_tiers() -> dict[str, dict[str, Any]]:
    """各档位在三个客户端用什么模型和思考深度。只在生成和校验时读，权限钩子不依赖它。"""
    return json.loads(MODEL_PROFILES.read_text(encoding="utf-8"))["tiers"]


def model_tier_errors(tiers: dict[str, dict[str, Any]], agents: dict[str, dict[str, Any]]) -> list[str]:
    """客户端对写错的值大多不报错：Claude 静默忽略深度，Codex 让整个角色消失，所以在这里拦。"""
    errors = [f"{name}: model_tier={a.get('model_tier')!r} 不在 {MODEL_PROFILES.name} 里"
              for name, a in agents.items() if a.get("model_tier") not in tiers]
    errors += [f"{MODEL_PROFILES.name}: 档位 {tier} 没有角色在用" for tier in tiers
               if tier not in {a.get("model_tier") for a in agents.values()}]
    for tier, given in tiers.items():
        claude, codex = given.get("claude", {}), given.get("codex", {})
        if set(claude) != {"model", "effort", "autoCompactWindow"} or set(codex) != {"model", "effort"}:
            errors.append(f"{tier}: claude 须写 model、effort、autoCompactWindow，codex 须写 model、effort")
            continue
        window = claude["autoCompactWindow"]
        if claude["model"] not in CLAUDE_ALIASES:
            errors.append(f"{tier}: claude.model 只写系列名 {CLAUDE_ALIASES}，不写版本号")
        if not re.fullmatch(r"gpt-\d[\w.-]*", str(codex["model"])):  # Codex 不认系列名，写错的型号到派单时才报错
            errors.append(f"{tier}: codex.model 须写完整型号，如 gpt-6.2-sol，现为 {codex['model']!r}")
        if claude["effort"] not in EFFORTS or codex["effort"] not in EFFORTS:
            errors.append(f"{tier}: effort 只能是 {EFFORTS}")
        if type(window) is not int or window < 100000:
            errors.append(f"{tier}: claude.autoCompactWindow 须为不小于 100000 的整数")
    return errors


def write_opencode_models(pairs: list[str]) -> dict[str, Any]:
    """把“档位=提供方/型号#深度”写进本机的 .opencode/opencode.jsonc。不入库；每次整份替换，没写到的档位沿用主会话。"""
    tiers = model_tiers()
    chosen = dict(pair.partition("=")[::2] for pair in pairs)
    wrong = [f"{tier}={model}" for tier, model in chosen.items()
             if tier not in tiers or not re.fullmatch(r"[^/#\s]+/[^#\s]+(#[^#\s]+)?", model)]
    if wrong:
        return {"ok": False, "errors": [f"写法应为 档位=提供方/型号#深度，档位有 {sorted(tiers)}：{wrong}"]}
    if OPENCODE_LOCAL.is_file():
        try:
            mine = set(json.loads(OPENCODE_LOCAL.read_text(encoding="utf-8"))) == {"agents"}
        except ValueError:
            mine = False
        if not mine:
            return {"ok": False, "errors": [f"{OPENCODE_LOCAL} 里有别的设置或注释，没有改动；请自己把 agents 里的 model 加进去"]}
    roles = {name: chosen[tier] for name in ALL_NAMES
             if (tier := parse_agent(AGENTS_DIR / f"{name}.md")["model_tier"]) in chosen}
    OPENCODE_LOCAL.write_text(json.dumps({"agents": {name: {"model": model} for name, model in roles.items()}},
                                         ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "file": str(OPENCODE_LOCAL), "models": roles,
            "inherit": [name for name in ALL_NAMES if name not in roles]}


def _backup(path: Path, stamp: str) -> None:
    if path.exists():
        backup_dir = ROOT / "logs" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        tag = path.parent.name or "root"
        shutil.copy2(path, backup_dir / f"{tag}__{path.name}.bak-sync-{stamp}")


def _write_bytes_if_changed(path: Path, data: bytes, stamp: str, backup: bool = False) -> bool:
    if path.is_file():
        try:
            if path.read_bytes() == data:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        _backup(path, stamp)
    path.write_bytes(data)
    return True


def _raw_tool(t: str) -> str:
    short = t[len("mcp__cs2__"):] if t.startswith("mcp__cs2__") else t
    return short if short.startswith("cs2_") else "cs2_" + short


def _oc_mcp_action(tool: str) -> str:
    # Role contracts use shorthand CS2 names; OpenCode uses server + raw MCP name.
    body = tool[len("mcp__"):]
    server, short = body.split("__", 1)
    if server == "cs2":
        short = _raw_tool(tool)
    return f"{server}_{short}"


def _guarded_prompt(a: dict[str, Any]) -> str:
    prompt = a["prompt"]
    if BRIDGE_GUARD_MARKER not in prompt or BRIDGE_GUARD_SCRIPT not in prompt:
        prompt = prompt.rstrip() + "\n\n" + BRIDGE_GUARD_TEXT
    if str(a.get("book", "")).endswith(".md"):
        spans = _read_spans((MANUAL_DIR / a["book"]).read_text(encoding="utf-8"))
        prompt += (f"\n\n## 读本册\n\n`docs/manual/{a['book']}` 共 {spans[-1][1]} 行，一次读不完。读文件要写明起始行和行数（offset、limit），"
                   "不写可能只返回一两行。按这几段依次读，读到最后一行才算读完："
                   + "；".join(f"offset={first}, limit={last - first + 1}" for first, last in spans) + "。")
    return prompt.rstrip() + "\n\n" + COMPACTION_TEXT


def _read_spans(text: str) -> list[tuple[int, int]]:
    """把手册分成一次读得完的行段。读文件工具一次最多约 2.5 万 token，按粗估留一半余量。"""
    spans, first, size = [], 1, 0.0
    lines = text.splitlines()
    for no, line in enumerate(lines, 1):
        cost = sum(1.0 if ord(c) > 0x2E80 else 0.3 for c in line) + 3
        if size + cost > READ_SPAN_TOKENS and no > first:
            spans.append((first, no - 1))
            first, size = no, 0.0
        size += cost
    return [*spans, (first, len(lines))]


def _plan_commands(name: str) -> tuple[str, ...]:
    return PLAN_COMMANDS["reviewer" if name == PLAN_REVIEWER else "author"]


def _opencode_rules_for(name: str, a: dict[str, Any]) -> list[dict[str, str]]:
    tools = a.get("tools", [])
    rules: list[dict[str, str]] = [{"action": "*", "resource": "*", "effect": "deny"}]
    rules.extend(dict(r) for r in WEB_DENY_RULES)

    def add(action: str, resource: str = "*", effect: str = "allow") -> None:
        rules.append({"action": action, "resource": resource, "effect": effect})

    if "Read" in tools:
        add("read", "*")
    if "Grep" in tools:
        add("grep", "*")
    if "Glob" in tools:
        add("glob", "*")
    if "Write" in tools or "Edit" in tools or "MultiEdit" in tools or "NotebookEdit" in tools or "apply_patch" in tools:
        if name == REPORT_WRITER:
            # OpenCode V2: action "edit" covers Edit/write/patch; path is normalized
            # (relative to Location on Windows with slash + case-insensitive match).
            add("edit", "*", "deny")
            add("edit", REPORT_WRITE_PATH)
        elif name in PLAN_SEATS:
            for folder in ("logs/plans", "logs/demo/plans"):
                for suffix in ("json", "md"):
                    add("edit", f"{folder}/*.parts/{name}.{suffix}")
        else:
            add("edit", "*")
    if name in PLAN_SEATS:
        for command in _plan_commands(name):
            add("shell", f"python scripts/{command} *")
            add("shell", f"nice -n 19 python scripts/{command} *")
        for token in (*SHELL_JOINERS, *OPENCODE_PLAN_DENY):
            add("shell", f"*{token}*", "deny")
    elif any(t in SHELL_TOOLS for t in tools):
        add("shell", "*")
        rules.extend(dict(r) for r in SHELL_DENY_RULES)
        if name != GAME_WRITER:
            rules.extend(dict(r) for r in Z3_DENY_RULES)
        if name != "snapshot-analyst":
            rules.extend(dict(r) for r in NEXT_FEED_DENY_RULES)
    # CS2 MCP: only builder-ops has the wildcard allow exception; all
    # other CS2 readers get exact per-tool allow entries after the deny base.
    if "mcp__cs2__*" in tools:
        add("cs2_*", "*")
    for t in tools:
        if t.startswith("mcp__cs2__") and t != "mcp__cs2__*":
            add(_oc_mcp_action(t))
    for t in tools:
        if t.startswith("mcp__cities2-kb__"):
            add(_oc_mcp_action(t))
    return rules


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _render_opencode_agent(name: str, a: dict[str, Any]) -> str:
    desc = a.get("description", name)
    rules = _opencode_rules_for(name, a)
    lines = [
        "---",
        f"description: {_yaml_quote(desc)}",
        "mode: subagent",
        "permissions:",
    ]
    for r in rules:
        lines.append(f"  - action: {_yaml_quote(r['action'])}")
        lines.append(f"    resource: {_yaml_quote(r['resource'])}")
        lines.append(f"    effect: {_yaml_quote(r['effect'])}")
    lines.append("---")
    lines.append("")
    lines.append(_guarded_prompt(a))
    return "\n".join(lines) + "\n"


def _render_opencode_director() -> str:
    """OpenCode 里玩游戏用的主控入口：只能派编制内的角色。"""
    rules = [{"action": "subagent", "resource": "*", "effect": "deny"}]
    rules += [{"action": "subagent", "resource": name, "effect": "allow"} for name in ALL_NAMES]
    rules += [{"action": "skill", "resource": f"{play_session.SKILLS}*", "effect": "allow"}]
    lines = ["---", 'description: "CS2-SeaRoc 主控：玩游戏、规划和施工时用这个入口，只能派编制内的角色"', "mode: primary", "permissions:"]
    for r in rules:
        lines += [f"  - action: {_yaml_quote(r['action'])}", f"    resource: {_yaml_quote(r['resource'])}",
                  f"    effect: {_yaml_quote(r['effect'])}"]
    return "\n".join(lines) + f"""
---

你是 CS2-SeaRoc 的总规划师和总控，按根目录 AGENTS.md 办事：拆解目标、点名、裁决、报批、向市长汇报，不亲手施工。

- 只派 AGENTS.md §1 编制内的角色，写角色名。通用助手在这个入口派不出来；要开发仓库，请市长切到 build。
- 读游戏派 snapshot-analyst，施工派 builder-ops，出图派 carto-visual-inspector，同一时间只派一个 builder-ops。
- 会诊时让每个局先读自己绑定的分册再交提案卡，记下返回的子会话编号（ses_…），写进会诊记录的 agent_id。

{BRIDGE_GUARD_TEXT}
"""


def _render_codex_agent(name: str, a: dict[str, Any]) -> str:
    """Codex 的项目角色文件。型号和思考深度按档位；写权限由钩子按角色名和路径管。"""
    prompt = _guarded_prompt(a).strip()
    if "'''" in prompt:
        raise ValueError(f"{name}: 角色正文不能含 TOML 的三引号")
    codex = model_tiers()[a["model_tier"]]["codex"]
    lines = [f"name = {_yaml_quote(name)}", f"description = {_yaml_quote(a.get('description', name))}",
             f'model = "{codex["model"]}"', f'model_reasoning_effort = "{codex["effort"]}"']
    if name in PLAN_SEATS:
        lines.append('sandbox_mode = "workspace-write"')  # 要写自己的分块；写别处由钩子拦
    return "\n".join(lines) + f"\ndeveloper_instructions = '''\n{prompt}\n'''\n"


CODEX_EXEC_COMMAND = r"(?:.*[._])?exec_command"


def _codex_hook_config() -> dict[str, Any]:
    # Codex 用会话的工作目录启动钩子，可能在子目录里，所以往上找到仓库根。只登记一个钩子，市长只需信任一次。
    find = ("import pathlib,runpy,sys;d=pathlib.Path.cwd();"
            "r=next(p for p in [d,*d.parents] if (p/'scripts/sync_agents.py').is_file());"
            "sys.argv=['sync_agents.py','--codex-permission-hook'];"
            "runpy.run_path(str(r/'scripts/sync_agents.py'),run_name='__main__')")
    calls = "|".join(["spawn_agent", *play_session.CODEX_RESUME])
    return {"hooks": {"PreToolUse": [{
        "matcher": f"^(mcp__cs2__.*|Bash|{CODEX_EXEC_COMMAND}|apply_patch|.*({calls}))$",
        "hooks": [{"type": "command", "command": f'python -S -c "{find}"', "timeout": 20, "statusMessage": "CS2-SeaRoc 派单与权限核对"}],
    }]}}


def _render_claude_agent(name: str, a: dict[str, Any]) -> str:
    desc = a.get("description", name)
    tools = a.get("tools", [])
    claude_tools = ", ".join(
        f"mcp__cs2__{_raw_tool(tool)}"
        if tool.startswith("mcp__cs2__") and tool != "mcp__cs2__*" else tool
        for tool in tools
    )
    settings = "".join(f"{key}: {value}\n" for key, value in model_tiers()[a["model_tier"]]["claude"].items())
    return f"---\nname: {name}\ndescription: {desc}\n{settings}tools: {claude_tools}\n---\n\n{_guarded_prompt(a)}\n"


def _build_opencode_config(agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
    oc_agents: dict[str, Any] = {}
    for aid, extra in RUNTIME_LOCK_AGENTS.items():
        entry = dict(extra)
        entry["permissions"] = [dict(r) for r in CS2_TOP_DENY_RULES]
        oc_agents[aid] = entry
    for name in ALL_NAMES:
        oc_agents[name] = {
            "mode": "subagent",
            "permissions": _opencode_rules_for(name, agents[name]),
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "instructions": ["AGENTS.md"],
        "mcp": {"servers": {}},
        "permissions": [dict(r) for r in CS2_TOP_DENY_RULES],
        "agents": oc_agents,
    }


def _claude_hook_config() -> dict[str, Any]:
    hook = {
        "type": "command",
        "command": "python",
        "args": ["-S", "${CLAUDE_PROJECT_DIR}/scripts/sync_agents.py", "--claude-permission-hook"],
        "timeout": 10,
        "onFailure": "block",
    }
    return {
        "$schema": "https://json.schemastore.org/claude-code-settings.json",
        "permissions": {
            "allow": [f"Edit(/{REPORT_WRITE_PATH})"],
        },
        # 子 agent 的缓存默认 5 分钟；施工和等批常隔更久，过期后整段上下文要重新写入。
        "subagentPromptCacheTtl": "1h",
        "hooks": {
            "PreToolUse": [
                {"matcher": "mcp__cs2__.*", "hooks": [dict(hook)]},
                {"matcher": "Write|Edit|MultiEdit|NotebookEdit", "hooks": [dict(hook)]},
                {"matcher": "Bash|PowerShell|WebFetch", "hooks": [dict(hook)]},
                {"matcher": "Monitor|mcp__.*__ctx_(execute|batch).*|mcp__terminal__run_in_terminal", "hooks": [dict(hook)]},  # 也能跑命令的工具
                {"matcher": "Agent|Task|Workflow|Skill|SendMessage", "hooks": [dict(hook)]},
            ],
            # 市长直接输入 /cs2-… 不经过 Skill 工具，在这里锁定。出错不拦，免得市长发不出话。
            "UserPromptSubmit": [{"hooks": [{k: v for k, v in hook.items() if k != "onFailure"}]}],
        },
    }


def _build_registry(agents: dict[str, dict[str, Any]], skills: list[dict[str, Any]], stamp: str,
                    writers: list[str], report_writers: list[str], shell_users: list[str],
                    cs2_non_writer_users: list[str]) -> dict[str, Any]:
    def domain(n: str) -> str:
        if n == GAME_WRITER:
            return "game_writer"
        if n == REPORT_WRITER:
            return REPORT_POLICY_DOMAIN
        if n in ("snapshot-analyst", "carto-visual-inspector"):
            return "shell_reader"
        return "plan_reviewer" if n == PLAN_REVIEWER else "plan_author"

    return {
        "schema_version": 2,
        "generated_at": stamp,
        "single_writer": GAME_WRITER,
        "agent_count": len(agents),
        "permission_model": {
            "game_writer": GAME_WRITER,
            "report_only_writer": REPORT_WRITER,
            "report_write_path": REPORT_WRITE_PATH,
            "plan_seats": PLAN_SEATS,
            "plan_write_path": PLAN_WRITE_PATH,
            "shell_users": shell_users,
            "cs2_readonly_users": cs2_non_writer_users,
            "http_bridge_guard_marker": BRIDGE_GUARD_MARKER,
            "http_bridge_guard_script": BRIDGE_GUARD_SCRIPT,
            "http_bridge_denied": ["http://127.0.0.1:8642", "http://localhost:8642", "http://127.1:8642",
                                   "http://[::1]:8642", "CS2_BRIDGE_URL"],
            "http_bridge_read_roles": ["carto-visual-inspector", "snapshot-analyst"],
            "http_bridge_write_role": GAME_WRITER,
            "http_bridge_guard_cli_default": "validate-only (no network unless --execute)",
            "http_bridge_cooperative_boundary": (
                "prompt+config+hook+guard cooperative execution boundary; does not stop malicious arbitrary code; "
                "residual OS-layer risk reported separately"
            ),
            "work_order_lock": LOCK_FILE_REL,
            "work_order_lock_script": WORK_ORDER_LOCK_SCRIPT,
            "work_order_lock_fields": list(LOCK_FIELDS),
            "work_order_lock_owner": GAME_WRITER,
            "work_order_lock_save_id": "non-empty string",
            "work_order_lock_run_id": "non-empty string",
            "work_order_lock_wo_id": "non-empty string",
            "work_order_lock_synthetic": "explicit bool true/false",
            "work_order_lock_revision": "positive integer >= 1",
            "opencode_enforcement": "V2 ordered permissions: top-level deny + per-agent least-privilege allow appended last",
            "claude_enforcement": "PreToolUse agent_type hook + per-subagent tools allowlists + path-scoped redteam write",
        },
        "agents": {
            n: {
                "file": f"docs/agents/{n}.md",
                "role": a["role"],
                "book": a.get("book", "none"),
                "write": bool(a.get("write")),
                "has_write_tools": bool(a["has_write_tools"]),
                "has_shell_tool": bool(a["has_shell_tool"]),
                "write_scope": a.get("write_scope"),
                "permission_domain": domain(n),
                "model_tier": a.get("model_tier", "inherit"),
                "tools": a.get("tools", []),
                "kv_static_prefix": True,
                "output_limit_lines": int(a.get("output_limit_lines", 20)),
            }
            for n, a in agents.items()
        },
        "skills": skills,
        "capability_matrix": sc.matrix_summary(),
        "permission_check": {
            "writers": writers,
            "report_writers": report_writers,
            "cs2_non_writer_users": cs2_non_writer_users,
            "has_write_tools": sorted(n for n, a in agents.items() if a["has_write_tools"]),
            "shell_users": shell_users,
        },
    }


def _hook_decision(decision: str, reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def _report_target_ok(file_path: str) -> bool:
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    raw = Path(file_path)
    candidate = raw if raw.is_absolute() else (ROOT / raw)
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        return False
    target = (ROOT / REPORT_WRITE_PATH).resolve(strict=False)
    if os.name == "nt":
        return str(resolved).casefold() == str(target).casefold()
    return resolved == target


def _plan_target_ok(file_path: str, agent: str) -> bool:
    """只认自己名下的分块、提案卡或审核报告。"""
    try:
        target = (ROOT / file_path).resolve().relative_to(ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        return False
    return bool(re.fullmatch(rf"logs/(demo/)?plans/[^/]+\.parts/{re.escape(agent)}\.(json|md)", target))


def _plan_command_ok(command: str, agent: str) -> bool:
    allowed = "|".join(re.escape(c).replace(r"\ ", r"\s+") for c in _plan_commands(agent))
    text = command.strip()
    found = re.fullmatch(rf"(nice\s+-n\s+\d+\s+)?python3?(\s+(-B|-X\s*utf8))*\s+scripts/({allowed})(\s.*)?", text)
    if not found or any(token in text for token in (*SHELL_JOINERS, "$", "{")):  # $ 和花括号能在运行时拼出别的选项
        return False
    try:
        rest = shlex.split(found[5] or "")
    except ValueError:
        return False
    return all(word.split("=", 1)[0] in PLAN_OPTIONS or re.fullmatch(r"-\d+(\.\d+)?", word, re.ASCII)  # 负坐标
               for word in rest if word.startswith("-"))


def _codex_seat_writes(command: str, agent: str) -> bool:
    """Codex 席位的命令会不会写文件。这是协作式边界：认得常见写法，认不出任意代码。"""
    if CODEX_PYTHON.search(command):
        return not _plan_command_ok(command, agent)
    # 引号里的 > 多半是检索式（如 "->"）；交给另一个 shell 执行的引号内容要照看。
    bare = command if re.search(r"(?i)\s-(c|command)\s", command) else re.sub(r"'[^']*'|\"[^\"]*\"", "''", command)
    bare = re.sub(r"(?i)[\d*]?>\s*(\$null|/dev/null|nul)\b|\d>&\d", "", bare)
    return ">" in bare or bool(CODEX_WRITERS.search(command))


def _int_literal_value(token: str) -> int | None:
    cleaned = token.replace("_", "")
    try:
        if cleaned.lower().startswith(("0x", "0b", "0o")):
            return int(cleaned, 0)
        return int(cleaned, 10)
    except ValueError:
        return None


def _eval_simple_arithmetic(expr: str) -> int | None:
    """Safely evaluate a small integer arithmetic expression; never executes code."""
    if len(expr) > 200:
        return None
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        return None
    if len(list(ast.walk(tree))) > 64:
        return None

    def evaluate(node: ast.AST) -> int | None:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return int(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            if value is None:
                return None
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)):
            left = evaluate(node.left)
            right = evaluate(node.right)
            if left is None or right is None:
                return None
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            elif isinstance(node.op, ast.FloorDiv):
                if right == 0:
                    return None
                result = left // right
            else:
                if right == 0:
                    return None
                result = left % right
            if abs(result) > 10**12:
                return None
            return result
        return None

    try:
        return evaluate(tree)
    except Exception:
        return None


def _command_touches_bridge(command: str) -> bool:
    """Heuristic static scan for direct bridge references in shell/HTTP input.

    This is defense-in-depth only, not a proof against obfuscated/arbitrary code.
    """
    if not isinstance(command, str) or not command:
        return False
    low = command.lower()
    if "cs2_bridge_url" in low:
        return True
    if "localhost" in low or "[::1]" in low or "::1" in low:
        return True
    if re.search(r"(?<![\w.])127(?:\.\d{1,3}){2,3}(?![\w.])", low):
        return True
    # 只有一个小数点的 127.6 多半是尺寸或坐标。紧跟端口或路径、前面有 // 或 @、整个在引号里，
    # 或同一行前头有联网命令时，才当作地址的简写；端口号另由下面几条查。
    if re.search(r"(?<![\w.])127\.\d{1,3}[:/]|(?://|@)127\.\d{1,3}(?![\w.])|([\"'])127\.\d{1,3}\1|"
                 r"\bhost\w*\s*=\s*127\.\d{1,3}(?![\w.])", low) or re.search(
            r"\b(?:curl|wget|nc|ncat|telnet|ssh|iwr|irm|invoke-webrequest|invoke-restmethod|test-netconnection|"
            r"httpconnection|urlopen|requests|socket|connect)\b[^\n]*(?<![\w.])127\.\d{1,3}(?![\w.])", low):
        return True
    # 八进制写法必须以 0 开头；不带 0 的 177.x 是十进制，多半是正文里的数值。
    if re.search(r"(?<![\w.])0+177(?:\.\d{1,3}){1,3}(?![\w.])", low):
        return True
    # Numeric literals: decimal/hex/octal/binary forms equal to port 8642 or a packed 127.x address.
    for match in re.finditer(r"(?<![\w.])(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*)(?![\w.])", command):
        value = _int_literal_value(match.group(0))
        if value == 8642 or (value is not None and 0x7F000000 <= value <= 0x7FFFFFFF):
            return True
    # Simple arithmetic expressions that evaluate to the bridge port (e.g. 8000+642).
    for match in re.finditer(r"(?<![\w.])\d[\d\s()+\-*]*\d(?![\w.])", command):
        expr = match.group(0)
        if not re.search(r"[+\-*]", expr):
            continue
        if _eval_simple_arithmetic(expr) == 8642:
            return True
    # String concatenation of digit chunks (e.g. "86"+"42" or str(86)+str(42)).
    normalized = re.sub(r"\bstr\(\s*(\d[\d_]*)\s*\)", r'"\1"', command, flags=re.I)
    for match in re.finditer(r"""(?:["']\s*\d[\d_]*\s*["'])(?:\s*\+\s*["']\s*\d[\d_]*\s*["'])+""", normalized):
        digits = "".join(chunk.replace("_", "") for chunk in re.findall(r"\d[\d_]*", match.group(0)))
        if "8642" in digits:
            return True
    return False


def _agent_tools(agent_name: str) -> set[str]:
    path = AGENTS_DIR / f"{agent_name}.md"
    try:
        return set(parse_agent(path).get("tools", []))
    except (OSError, ValueError, json.JSONDecodeError):
        return set()


def evaluate_claude_hook(
    payload: dict[str, Any], *, lock_path: Path | None = None, audit_summary: Path | None = None, play_state: Path | None = None,
    codex: bool = False, home: Path | None = None,
) -> dict[str, Any] | None:
    """Evaluate a Claude Code or Codex PreToolUse request without executing the tool."""
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    agent_type = str(payload.get("agent_type") or "")

    # 0) 派单：碰过游戏的会话只许派编制内的角色。
    session = str(payload.get("session_id") or "")
    if payload.get("hook_event_name") == "UserPromptSubmit":
        if re.match(rf"\s*/{play_session.SKILLS}", str(payload.get("prompt") or "")):
            play_session.lock(session, "市长输入 cs2 技能命令", play_state)
        return None
    dispatch = play_session.call(tool, tool_input)
    if dispatch:
        reason = play_session.refusal(*dispatch, session, tuple(ALL_NAMES), play_state, name=str(tool_input.get("name") or ""),
                                      transcript=payload.get("transcript_path"), home=home)
        return _hook_decision("deny", reason) if reason else None

    # 1) CS2 MCP tools: source allowlists and role limits apply before the lock check.
    if tool.startswith("mcp__cs2__") or tool.startswith("cs2_"):
        if not tool.startswith("mcp__cs2__") or agent_type not in (GAME_WRITER, *EXPECTED_CS2_NON_WRITER_USERS):
            return _hook_decision("deny", "CS2 MCP tools are denied for Main and non-whitelisted roles")
        if session:
            play_session.lock(session, f"{agent_type} 调用 {tool}", play_state)
        raw_tool = _raw_tool(tool)
        read_only = raw_tool in sc.READ_ONLY_TOOLS
        if agent_type != GAME_WRITER:
            allowed = {_raw_tool(name) for name in _agent_tools(agent_type) if name.startswith("mcp__cs2__")}
            camera_view = agent_type == "carto-visual-inspector" and raw_tool == "cs2_set_camera"
            if raw_tool in allowed and (read_only or camera_view):
                return _hook_decision("allow", f"{agent_type} whitelisted CS2 observation tool")
            return _hook_decision("deny", f"{agent_type} is not allowed to call {tool}")
        if read_only:
            return _hook_decision("allow", "builder-ops whitelisted read-only CS2 tool")
        if raw_tool not in sc.WRITE_TOOLS:
            return _hook_decision("deny", "CS2 MCP tool is outside the source allowlists")
        try:
            lock = work_order_lock.read_lock(lock_path)
        except (work_order_lock.LockError, UnicodeError) as exc:
            return _hook_decision("deny", f"Invalid CS2 work-order lock: {exc}")
        if lock is None or lock["synthetic"]:
            return _hook_decision("deny", "builder-ops requires a formal work-order lock with synthetic=false")
        if lock.get("traffic_test") is True:
            return _hook_decision("deny", "Isolated traffic writes use the guarded work-order entry")
        blocked = work_order_lock.rollback_block(lock, work_order_lock.ledger_path(lock_path))
        if blocked:
            return _hook_decision("deny", blocked)
        if raw_tool == "cs2_save_game":
            name = work_order_lock.canonical_save_name(tool_input.get("name"))
            if name in work_order_lock.PROTECTED_TRAFFIC_SAVES:
                return _hook_decision("deny", "The three traffic checkpoints must not be overwritten")
            if work_order_lock.is_rollback_slot(name) or re.fullmatch(r"post-traffic-r[1-9][0-9]*-f[0-9]+-[0-9]{20}", name):
                return _hook_decision("deny", "pre_wo_slot_1..5 and pre_restore_hold or the isolated rollback files "
                                              "are written only by scripts/rollback_slots.py")
        zone = tool_input.get("zone")
        # 开采区不看全城体检（市长 2027-01-02「没批过，去掉」），只管划区。
        zones = (raw_tool == "cs2_zone_area" and zone != "None"
                 or raw_tool == "cs2_build_grid" and zone not in (None, "", "None"))
        blocked = work_order_lock.zoning_block(lock, audit_summary) if zones else None
        if blocked:
            return _hook_decision("deny", blocked)
        return _hook_decision("allow", "builder-ops has a valid formal work-order lock record")

    # 2) File writes: redteam-auditor is a report-only writer (single path).
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        if agent_type == REPORT_WRITER:
            fp = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
            if _report_target_ok(str(fp)):
                return _hook_decision("allow", f"redteam-auditor report-only write allowed: {REPORT_WRITE_PATH}")
            return _hook_decision("deny", f"redteam-auditor may only write {REPORT_WRITE_PATH}")
        if agent_type in PLAN_SEATS:
            if _plan_target_ok(str(tool_input.get("file_path") or ""), agent_type):
                return _hook_decision("allow", f"{agent_type} 写自己的方案分块")
            return _hook_decision("deny", f"{agent_type} 只能写 {PLAN_WRITE_PATH.replace('<agent>', agent_type)}")
        if agent_type in ALL_NAMES:
            return _hook_decision("deny", f"{agent_type} has no file-write permission")
        return None

    if tool == "apply_patch":  # Codex 的写文件工具，一个补丁可以动多个文件
        targets = re.findall(r"(?m)^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", str(tool_input.get("command") or ""))
        if agent_type == REPORT_WRITER and targets and all(_report_target_ok(t) for t in targets):
            return None
        if agent_type in PLAN_SEATS and targets and all(_plan_target_ok(t, agent_type) for t in targets):
            return None
        if agent_type in ALL_NAMES:
            return _hook_decision("deny", f"{agent_type} has no file-write permission here")
        return None

    # Some Codex hosts provide command/cwd as Bash; others surface the tool's name and cmd.
    # Keep the second shape scoped to the Next reader so other tools retain their former rules.
    shell_hook = tool in ("Bash", "PowerShell", "Shell", "Monitor") or bool(
        re.search(r"__ctx_(execute|batch)|__run_in_terminal$", tool))
    if shell_hook or (codex and re.fullmatch(CODEX_EXEC_COMMAND, tool)):
        next_input = tool_input
        if not tool_input.get("command") and isinstance(tool_input.get("cmd"), str):
            next_input = {**tool_input, "command": tool_input["cmd"]}
        if play_session.NEXT_FEED_ENTRY in play_session.live_scripts(next_input, str(payload.get("cwd") or "")):
            if agent_type != "snapshot-analyst":
                return _hook_decision("deny", "只有 snapshot-analyst 可以联机读取 Next 观测")
            if session:
                play_session.lock(session, "运行联机 Next 观察", play_state)

    # 3) Shell/HTTP bridge guard. Shell is allowed for local scripts, but any
    #    direct access to the CS2 bridge endpoints is denied for every role;
    #    builder-ops must use whitelisted CS2 MCP tools under its work order.
    if shell_hook:
        cmd = tool_input.get("command") or tool_input.get("script") or tool_input.get("code") or json.dumps(tool_input, ensure_ascii=False)
        if _command_touches_bridge(str(cmd)):
            return _hook_decision(
                "deny",
                f"[CS2-BRIDGE-GUARD] direct shell/HTTP access to 127.0.0.1:8642 / localhost:8642 / "
                f"CS2_BRIDGE_URL is forbidden; use whitelisted CS2 MCP tools via builder-ops work order",
            )
        live = set(play_session.live_scripts(tool_input)) - {play_session.NEXT_FEED_ENTRY}
        if play_session.Z3_ENTRY in live and agent_type != GAME_WRITER:
            return _hook_decision("deny", "只有 builder-ops 可以执行 z3 点名施工入口")
        if session and live:
            play_session.lock(session, "运行联机脚本", play_state)
        if agent_type in PLAN_SEATS and not codex and not _plan_command_ok(str(cmd), agent_type):
            return _hook_decision("deny", f"{agent_type} 的命令行只能跑：" + "、".join(f"python scripts/{c}" for c in _plan_commands(agent_type))
                                  + "；不接管道、重定向和变量，选项只认 --plan --plans --snapshot --phase --phases --agent --part --base --approval --ids")
        if agent_type in PLAN_SEATS and codex and _codex_seat_writes(str(cmd), agent_type):
            return _hook_decision("deny", f"{agent_type} 的命令行只能读文件和跑离线校验，不能重定向或写文件；分块和提案卡用 apply_patch 写 "
                                  + PLAN_WRITE_PATH.replace("<agent>", agent_type))
        if agent_type == REPORT_WRITER and not codex:  # Codex 没有单独的读文件工具，只能用命令行读
            return _hook_decision("deny", "redteam-auditor has no shell permission")
        return None
    if tool in ("WebFetch", "WebFetchTool", "web_fetch"):
        url = tool_input.get("url") or tool_input.get("uri") or ""
        if _command_touches_bridge(str(url)):
            return _hook_decision(
                "deny",
                f"[CS2-BRIDGE-GUARD] HTTP/WebFetch access to 127.0.0.1:8642 / localhost:8642 / "
                f"CS2_BRIDGE_URL is forbidden",
            )
        if agent_type == REPORT_WRITER:
            return _hook_decision("deny", "redteam-auditor has no HTTP permission")
        return None
    return None


def run_claude_hook(codex: bool = False) -> int:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be a JSON object")
        decision = evaluate_claude_hook(payload, codex=codex)
    except Exception as exc:  # fail closed on malformed hook input
        decision = _hook_decision("deny", f"CS2-SeaRoc permission hook failed closed: {exc}")
    if codex and decision and decision["hookSpecificOutput"]["permissionDecision"] == "allow":
        decision = None  # Codex 只认拒绝；放行就什么都不输出，照常走它自己的审批
    if decision is not None:
        sys.stdout.write(json.dumps(decision, ensure_ascii=codex) + "\n")
    return 0


def build(write: bool = True) -> dict:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not write and REGISTRY.is_file():
        try:
            old_reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
            stamp = str(old_reg.get("generated_at") or stamp)
        except Exception:
            pass
    agents: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    # Fixed seat source check (no add/remove/rename outside approved taxonomy).
    actual_agent_files = {p.stem for p in AGENTS_DIR.glob("*.md") if p.name != "CONTRACT.md"}
    if actual_agent_files != set(ALL_NAMES):
        missing_files = sorted(set(ALL_NAMES) - actual_agent_files)
        extra_files = sorted(actual_agent_files - set(ALL_NAMES))
        errors.append(f"agent seat set mismatch: missing={missing_files} extra={extra_files}")

    for name in ALL_NAMES:
        p = AGENTS_DIR / f"{name}.md"
        if not p.is_file():
            errors.append(f"missing {p.name}")
            continue
        a = parse_agent(p)
        if a.get("name") != name:
            errors.append(f"{name}: frontmatter name={a.get('name')!r} does not match filename")
        a["id"] = name
        a["role"] = "planner" if name in PLANNER_NAMES else "worker"
        tools = a.get("tools", [])
        if not isinstance(tools, list):
            errors.append(f"{name}: tools must be a JSON list")
            tools = []
        a["tools"] = tools
        a["has_write_tools"] = bool(a.get("write")) or any(t in WRITE_TOOLS for t in tools)
        a["has_shell_tool"] = any(t in SHELL_TOOLS for t in tools)
        a["cs2_tools"] = [t for t in tools if t.startswith("mcp__cs2__")]
        # cs2_set_camera is camera-view control (carto read-only role), not a
        # world-mutating CS2 write tool for Single-Writer purposes.
        a["cs2_write_access"] = (
            "mcp__cs2__*" in tools
            or any(_raw_tool(t) in set(sc.WRITE_TOOLS) and _raw_tool(t) != "cs2_set_camera"
                   for t in a["cs2_tools"] if t != "mcp__cs2__*")
        )
        a["_guarded_prompt"] = _guarded_prompt(a)
        if re.search(r"\{\{|\}\}|\$\{|<%.*?%>", a["prompt"]):
            errors.append(f"{name}: dynamic template variables found in static prompt")
        agents[name] = a

    # --- Permission domains: has_write_tools is computed and enforced now. ---
    writers = sorted(n for n, a in agents.items() if a.get("write") or a.get("cs2_write_access"))
    if writers != [GAME_WRITER]:
        errors.append(f"game writer isolation violated: game_writers={writers} (expected ['{GAME_WRITER}'])")
    if "builder-ops" in agents:
        b = agents["builder-ops"]
        if not b.get("write"):
            errors.append("builder-ops frontmatter write must be true")
        if set(b["tools"]) != BUILDER_TOOLS:
            errors.append(f"builder-ops tools mismatch: unexpected={sorted(set(b['tools']) - BUILDER_TOOLS)} "
                          f"missing={sorted(BUILDER_TOOLS - set(b['tools']))}")
        if "Bash" not in b["tools"] or "mcp__cs2__*" not in b["tools"]:
            errors.append("builder-ops must have Bash and mcp__cs2__*")

    report_writers = sorted(n for n, a in agents.items() if n not in writers and n not in PLAN_SEATS and a["has_write_tools"])
    if report_writers != [REPORT_WRITER]:
        errors.append(f"report writer isolation violated: report_writers={report_writers} (expected ['{REPORT_WRITER}'])")
    for n, a in agents.items():
        if n not in writers and n not in report_writers and n not in PLAN_SEATS and a["has_write_tools"]:
            errors.append(f"{n}: unexpected write tools {sorted(set(a['tools']) & WRITE_TOOLS)}")
    if "redteam-auditor" in agents:
        rt = agents["redteam-auditor"]
        if set(rt["tools"]) != REDTEAM_TOOLS:
            errors.append(f"redteam-auditor tools mismatch: unexpected={sorted(set(rt['tools']) - REDTEAM_TOOLS)} "
                          f"missing={sorted(REDTEAM_TOOLS - set(rt['tools']))}")
        if rt.get("write"):
            errors.append("redteam-auditor write flag must be false (report-only writer)")
        if rt.get("write_scope") != REPORT_WRITE_PATH:
            errors.append(f"redteam-auditor write_scope must be {REPORT_WRITE_PATH!r}")
        if rt["cs2_tools"]:
            errors.append(f"redteam-auditor holds CS2 tools: {rt['cs2_tools']}")
        bad_rt = sorted(set(rt["tools"]) & ({"Bash", "PowerShell", "Edit", "MultiEdit", "NotebookEdit", "apply_patch"}))
        if bad_rt:
            errors.append(f"redteam-auditor holds forbidden tools: {bad_rt}")
        if REPORT_WRITE_PATH not in rt["prompt"]:
            errors.append("redteam-auditor prompt must mention report-only write path")

    if PLAN_REVIEWER in agents and set(agents[PLAN_REVIEWER]["tools"]) != PLANNER_TOOLS:
        errors.append(f"{PLAN_REVIEWER} tools mismatch: {sorted(set(agents[PLAN_REVIEWER]['tools']) ^ PLANNER_TOOLS)}")

    shell_users = sorted(n for n, a in agents.items() if a["has_shell_tool"] and n not in PLAN_SEATS)
    if shell_users != EXPECTED_SHELL_USERS:
        errors.append(f"shell users mismatch: shell_users={shell_users} expected={EXPECTED_SHELL_USERS}")

    cs2_users = sorted(n for n, a in agents.items() if a["cs2_tools"] and n != GAME_WRITER)
    if cs2_users != EXPECTED_CS2_NON_WRITER_USERS:
        errors.append(f"cs2 non-writer readers mismatch: cs2_non_writer_users={cs2_users}")

    read_allowed = set(sc.READ_ONLY_TOOLS) | {"cs2_set_camera"}
    for n in cs2_users:
        bad = [t for t in agents[n]["cs2_tools"] if t == "mcp__cs2__*" or _raw_tool(t) not in read_allowed]
        if bad:
            errors.append(f"{n}: non-read CS2 tool {bad}")
        if any(t in WRITE_TOOLS for t in agents[n]["tools"]) or agents[n].get("write"):
            errors.append(f"{n}: shell reader must not hold Write/Edit or write=true")

    if "snapshot-analyst" in agents:
        sn = agents["snapshot-analyst"]
        sn_tools = {_raw_tool(t) for t in sn.get("cs2_tools", []) if t != "mcp__cs2__*"}
        missing = [t for t in sc.READ_ONLY_TOOLS if t not in sn_tools]
        if missing:
            errors.append(f"snapshot-analyst missing read-only CS2 tools: {len(missing)} e.g. {missing[:5]}")
        if "mcp__cs2__*" in sn.get("cs2_tools", []) or any(t in set(sc.WRITE_TOOLS) for t in sn_tools):
            errors.append("snapshot-analyst holds CS2 write tools")
        expected_sn = SNAPSHOT_BASE_TOOLS | {f"mcp__cs2__{t[len('cs2_'):]}" for t in sc.READ_ONLY_TOOLS}
        extra = sorted(set(sn["tools"]) - expected_sn)
        if extra:
            errors.append(f"snapshot-analyst holds unexpected tools: {extra}")
        if "Bash" not in sn["tools"]:
            errors.append("snapshot-analyst must keep Bash for local audit scripts")

    if "carto-visual-inspector" in agents:
        ca = agents["carto-visual-inspector"]
        if set(ca["cs2_tools"]) != CARTO_EXPECTED_CS2:
            errors.append(f"carto-visual-inspector CS2 tools mismatch: "
                          f"unexpected={sorted(set(ca['cs2_tools']) - CARTO_EXPECTED_CS2)} "
                          f"missing={sorted(CARTO_EXPECTED_CS2 - set(ca['cs2_tools']))}")
        extra = sorted(set(ca["tools"]) - ({"Read", "Grep", "Glob", "Bash"} | CARTO_EXPECTED_CS2))
        if extra:
            errors.append(f"carto-visual-inspector holds unexpected tools: {extra}")
        if "Bash" not in ca["tools"]:
            errors.append("carto-visual-inspector must keep Bash for local render scripts")

    book_owners: dict[str, str] = {}
    for n in PLANNER_NAMES:
        if n in agents:
            bad = [t for t in agents[n].get("tools", []) if t.startswith("mcp__cs2__")]
            if bad:
                errors.append(f"{n}: planner holds forbidden tools {bad}")
            extra = sorted(set(agents[n].get("tools", [])) - PLANNER_TOOLS)
            if extra:
                errors.append(f"{n}: planner holds unexpected tools {extra}")
            book = str(agents[n].get("book") or "")
            if not book or not (ROOT / "docs" / "manual" / book).is_file():
                errors.append(f"{n}: missing/invalid book binding {book!r}")
            elif book in book_owners:
                errors.append(f"{n}: book {book!r} already bound to {book_owners[book]}")
            else:
                book_owners[book] = n

    # --- Role-specific output limits (builder-ops machine limit is 15, not 20). ---
    for n, a in agents.items():
        expected_limit = 15 if n == GAME_WRITER else 20
        if int(a.get("output_limit_lines", 0)) != expected_limit:
            errors.append(f"{n}: output_limit_lines={a.get('output_limit_lines')} expected={expected_limit}")

    # --- Work-order lock script: atomic mutex, complete identity fields incl. revision. ---
    if not WORK_ORDER_LOCK_PATH.is_file():
        errors.append(f"missing work-order lock script: {WORK_ORDER_LOCK_SCRIPT}")
    else:
        lock_src = WORK_ORDER_LOCK_PATH.read_text(encoding="utf-8")
        for token in ("os.O_CREAT", "os.O_EXCL", "LockBusyError", "LockOwnershipError",
                      "_validate_revision", "revision < 1", "positive integer",
                      "run_id", "synthetic", "revision"):
            if token not in lock_src:
                errors.append(f"{WORK_ORDER_LOCK_SCRIPT} missing expected token: {token}")
        try:
            lock_tree = ast.parse(lock_src)
            required_fields = None
            for node in ast.walk(lock_tree):
                if isinstance(node, ast.Assign):
                    if any(isinstance(t, ast.Name) and t.id == "REQUIRED_FIELDS" for t in node.targets):
                        required_fields = ast.literal_eval(node.value)
            if not isinstance(required_fields, (list, tuple)) or not set(LOCK_FIELDS).issubset(set(required_fields)):
                errors.append(f"{WORK_ORDER_LOCK_SCRIPT} REQUIRED_FIELDS must include {list(LOCK_FIELDS)}")
        except Exception as exc:
            errors.append(f"{WORK_ORDER_LOCK_SCRIPT} invalid source: {exc}")

    # --- HTTP bridge guard markers in AGENTS.md + role sources + generated prompts. ---
    if not BRIDGE_GUARD_PATH.is_file():
        errors.append(f"missing bridge guard script: {BRIDGE_GUARD_SCRIPT}")
    else:
        guard_src = BRIDGE_GUARD_PATH.read_text(encoding="utf-8")
        for token in ("parse_bridge_url", "authorize_request", "MUTATING_POST_PATHS", "READ_ONLY_GET_PATHS",
                      "work_order_lock", "validate_work_order_lock",
                      "cooperative execution boundary", "an OS firewall",
                      "not a defense against malicious arbitrary code",
                      'record.get("revision")', "positive integer",
                      "run_id", "synthetic", "revision"):
            if token not in guard_src:
                errors.append(f"{BRIDGE_GUARD_SCRIPT} missing expected token: {token}")
    if not AGENTS_MD.is_file():
        errors.append("missing AGENTS.md")
    else:
        agents_doc = AGENTS_MD.read_text(encoding="utf-8")
        if BRIDGE_GUARD_MARKER not in agents_doc:
            errors.append(f"AGENTS.md missing {BRIDGE_GUARD_MARKER} marker")
        for endpoint in BRIDGE_ENDPOINTS:
            if endpoint not in agents_doc:
                errors.append(f"AGENTS.md missing bridge endpoint {endpoint}")
        for token in (BRIDGE_GUARD_SCRIPT, "协作式执行边界", "不声称能阻止恶意任意代码", LOCK_FILE_REL):
            if token not in agents_doc:
                errors.append(f"AGENTS.md missing bridge guard token: {token}")
    for n, a in agents.items():
        if BRIDGE_GUARD_MARKER not in a["_guarded_prompt"]:
            errors.append(f"{n}: generated prompt missing {BRIDGE_GUARD_MARKER}")
        for endpoint in BRIDGE_ENDPOINTS:
            if endpoint not in a["_guarded_prompt"]:
                errors.append(f"{n}: generated prompt missing bridge endpoint {endpoint}")
        for token in (BRIDGE_GUARD_SCRIPT, "协作式执行边界"):
            if token not in a["_guarded_prompt"]:
                errors.append(f"{n}: generated prompt missing bridge guard token: {token}")
        # snapshot-analyst.md is owned by another workstream and kept untouched;
        # the guard is injected centrally at sync time for it.
        if n != "snapshot-analyst":
            for token in (BRIDGE_GUARD_MARKER, BRIDGE_GUARD_SCRIPT, "协作式执行边界"):
                if token not in a["prompt"]:
                    errors.append(f"{n}: source prompt missing bridge guard token: {token}")
    if "builder-ops" in agents:
        bp = agents["builder-ops"]["prompt"]
        for token in ("work_order_lock.py", LOCK_FILE_REL, "finally", "run_id", "synthetic", "true|false",
                      "revision", "正整数"):
            if token not in bp:
                errors.append(f"builder-ops prompt missing work-order lock rule token: {token}")
        acquire_lines = [line for line in bp.splitlines() if "work_order_lock.py acquire" in line]
        if not any(all(flag in line for flag in BUILDER_LOCK_COMMAND_FLAGS) for line in acquire_lines):
            errors.append("builder-ops prompt missing complete work_order_lock.py acquire command with "
                          f"{list(BUILDER_LOCK_COMMAND_FLAGS)}")
        if not re.search(r"WorkOrderLock\([^)]*\bsynthetic\s*=[^)]*\brevision\s*=", bp):
            errors.append("builder-ops prompt missing WorkOrderLock context manager with synthetic+revision")
        for field in LOCK_FIELDS:
            if field not in bp:
                errors.append(f"builder-ops prompt missing work-order lock field token: {field}")
    if AGENTS_MD.is_file():
        agents_doc = AGENTS_MD.read_text(encoding="utf-8")
        for token in ("work_order_lock.py", LOCK_FILE_REL, "run_id", "synthetic", "revision", "true|false",
                      "正整数", "os.O_CREAT|os.O_EXCL", "save_id`+`synthetic", "跨 revision", "同 revision"):
            if token not in agents_doc:
                errors.append(f"AGENTS.md missing work-order lock/profile rule token: {token}")
    contract_path = AGENTS_DIR / "CONTRACT.md"
    if contract_path.is_file():
        contract_doc = contract_path.read_text(encoding="utf-8")
        for token in ("run_id/synthetic/revision", "cooperative execution boundary", "--revision <revision>"):
            if token not in contract_doc:
                errors.append(f"docs/agents/CONTRACT.md missing contract token: {token}")

    tiers = model_tiers()
    if wrong_tiers := model_tier_errors(tiers, agents):  # 写错的值不能进生成物
        return {"ok": False, "errors": errors + wrong_tiers}

    # --- Build expected artifacts in memory. ---
    expected: dict[str, bytes] = {}
    for name, a in agents.items():
        expected[f".claude/agents/{name}.md"] = _render_claude_agent(name, a).encode("utf-8")
        expected[f".opencode/agents/{name}.md"] = _render_opencode_agent(name, a).encode("utf-8")
        expected[f".codex/agents/{name}.toml"] = _render_codex_agent(name, a).encode("utf-8")
    expected[f".opencode/agents/{OPENCODE_DIRECTOR}.md"] = _render_opencode_director().encode("utf-8")
    expected[".codex/hooks.json"] = (json.dumps(_codex_hook_config(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    oc_cfg = _build_opencode_config(agents)
    expected["opencode.jsonc"] = (json.dumps(oc_cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    claude_settings = _claude_hook_config()
    expected[".claude/settings.json"] = (json.dumps(claude_settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    skill_names = sorted({p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md")}) if SKILLS_DIR.is_dir() else []
    missing_skills = [s for s in REQUIRED_SKILLS if s not in skill_names]
    if missing_skills:
        errors.append(f"missing required SOP skills: {missing_skills}")
    skills: list[dict[str, Any]] = []
    skill_bytes: dict[str, bytes] = {}
    for sname in skill_names:
        sp = SKILLS_DIR / sname / "SKILL.md"
        raw = sp.read_text(encoding="utf-8")
        dm = re.search(r"^description:\s*(.+)$", raw, re.M)
        targets = [f".claude/skills/{sname}/SKILL.md",
                   f".opencode/skills/{sname}/SKILL.md",
                   f".agents/skills/{sname}/SKILL.md"]
        skills.append({"name": sname, "source": f"docs/skills/{sname}/SKILL.md",
                       "description": dm.group(1).strip() if dm else "", "targets": targets})
        src_bytes = sp.read_bytes()
        skill_bytes[sname] = src_bytes
        for rel in targets:
            expected[rel] = src_bytes

    registry = _build_registry(agents, skills, stamp, writers, report_writers, shell_users, cs2_users)
    expected["docs/agents/REGISTRY.json"] = (json.dumps(registry, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    if write:
        for rel, data in expected.items():
            path = ROOT / rel
            backup = rel in ("opencode.jsonc", ".claude/settings.json")
            try:
                _write_bytes_if_changed(path, data, stamp, backup=backup)
            except OSError as exc:
                errors.append(f"failed to write {rel}: {exc}")

    # --- Full parity check for all generated artifacts (also in --check mode). ---
    seats = {f"{n}.md" for n in ALL_NAMES}
    for target_dir, expected_agent_names in ((CLAUDE_AGENTS, seats), (OPENCODE_AGENTS, seats | {f"{OPENCODE_DIRECTOR}.md"}),
                                             (CODEX_AGENTS, {f"{n}.toml" for n in ALL_NAMES})):
        if target_dir.is_dir():
            actual_names = {p.name for p in target_dir.iterdir() if p.suffix in (".md", ".toml")}
            if actual_names != expected_agent_names:
                errors.append(f"generated agent file set mismatch in {target_dir.relative_to(ROOT)}: "
                              f"missing={sorted(expected_agent_names - actual_names)} "
                              f"extra={sorted(actual_names - expected_agent_names)}")
    for rel, data in expected.items():
        path = ROOT / rel
        if not path.is_file():
            errors.append(f"generated artifact missing: {rel}")
        else:
            try:
                if path.read_bytes() != data:
                    errors.append(f"generated artifact out of sync: {rel}")
            except OSError as exc:
                errors.append(f"cannot read generated artifact {rel}: {exc}")

    # Report-only writer path check for generated safety configs.
    try:
        settings_obj = json.loads(expected[".claude/settings.json"])
        hooks_text = json.dumps(settings_obj.get("hooks", {}), ensure_ascii=False)
        if "--claude-permission-hook" not in hooks_text:
            errors.append(".claude/settings.json missing Claude permission hook")
        if f"Edit(/{REPORT_WRITE_PATH})" not in settings_obj.get("permissions", {}).get("allow", []):
            errors.append(".claude/settings.json missing path-scoped report write allow")
        for group in settings_obj.get("hooks", {}).get("PreToolUse", []):
            for hook in group.get("hooks", []):
                if hook.get("type") != "command" or hook.get("command") != "python":
                    errors.append(".claude/settings.json hook must use command='python'")
                if hook.get("onFailure") != "block":
                    errors.append(".claude/settings.json hook must be fail-closed with onFailure='block'")
                if not isinstance(hook.get("args"), list) or "--claude-permission-hook" not in hook.get("args", []):
                    errors.append(".claude/settings.json hook must pass --claude-permission-hook via exec-form args")
                if not isinstance(hook.get("timeout"), (int, float)) or isinstance(hook.get("timeout"), bool) or hook["timeout"] <= 0:
                    errors.append(".claude/settings.json hook timeout must be a positive number")
    except Exception as exc:
        errors.append(f"invalid generated claude settings: {exc}")
    try:
        oc_obj = json.loads(expected["opencode.jsonc"])
        # Verify builder has explicit CS2 allow after the deny base and that
        # Main/other runtime agents carry only deny rules.
        b_rules = oc_obj.get("agents", {}).get(GAME_WRITER, {}).get("permissions", [])
        if not any(r.get("action") == "cs2_*" and r.get("effect") == "allow" for r in b_rules):
            errors.append("opencode.jsonc builder-ops missing explicit cs2_* allow exception")
        rt_rules = oc_obj.get("agents", {}).get(REPORT_WRITER, {}).get("permissions", [])
        if not any(r.get("action") == "edit" and r.get("resource") == REPORT_WRITE_PATH
                   and r.get("effect") == "allow" for r in rt_rules):
            errors.append("opencode.jsonc redteam-auditor missing path-scoped edit allow")
        if not any(r.get("action") == "edit" and r.get("resource") == "*" and r.get("effect") == "deny"
                   for r in rt_rules):
            errors.append("opencode.jsonc redteam-auditor missing deny edit * before path exception")
        if any(r.get("action") == "cs2_*" and r.get("effect") == "allow" for r in rt_rules):
            errors.append("opencode.jsonc redteam-auditor holds CS2 allow rule")
        build_rules = oc_obj.get("agents", {}).get("build", {}).get("permissions", [])
        if not any(r.get("action") == "cs2_*" and r.get("effect") == "deny" for r in build_rules):
            errors.append("opencode.jsonc main build agent missing cs2_* deny rule")
        if any(r.get("action") == "cs2_*" and r.get("effect") == "allow" for r in build_rules):
            errors.append("opencode.jsonc main build agent must not have cs2_* allow")
        for name in cs2_users:
            rules = oc_obj.get("agents", {}).get(name, {}).get("permissions", [])
            actual_actions = {r["action"] for r in rules
                              if r["effect"] == "allow" and r["action"].startswith("cs2_")}
            expected_actions = {f"cs2_{_raw_tool(t)}" for t in agents[name]["cs2_tools"]}
            if actual_actions != expected_actions:
                errors.append(f"opencode.jsonc {name} CS2 allow rules must match namespaced MCP actions")
        # Bridge host/port forms and common computed port expressions must be covered by deny rules.
        deny_checks = [("top-level", oc_obj.get("permissions", []))]
        for shell_agent in (GAME_WRITER, "snapshot-analyst", "carto-visual-inspector"):
            deny_checks.append((shell_agent, oc_obj.get("agents", {}).get(shell_agent, {}).get("permissions", [])))
        for scope, rules in deny_checks:
            for action in ("shell", "webfetch"):
                resources = [str(r.get("resource", "")) for r in rules
                             if r.get("action") == action and r.get("effect") == "deny"]
                for token in REQUIRED_BRIDGE_DENY_TOKENS:
                    if not any(token in res for res in resources):
                        errors.append(f"opencode.jsonc {scope} {action} deny rules missing bridge coverage: {token}")
    except Exception as exc:
        errors.append(f"invalid generated opencode.jsonc: {exc}")

    # Registry content sanity: generated registry must match expected object.
    try:
        if REGISTRY.is_file():
            actual_reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
            if actual_reg != registry:
                errors.append("generated artifact out of sync: docs/agents/REGISTRY.json")
    except Exception as exc:
        errors.append(f"invalid REGISTRY.json: {exc}")

    return {
        "ok": not errors,
        "agents": len(agents),
        "writers": writers,
        "report_writers": report_writers,
        "plan_seats": PLAN_SEATS,
        "cs2_non_writer_users": cs2_users,
        "shell_users": shell_users,
        "planners": len(PLANNER_NAMES),
        "workers": len(WORKERS),
        "errors": errors,
        "skills": skill_names,
        "capability_matrix": sc.matrix_summary(),
        "outputs": {
            "claude_agents": str(CLAUDE_AGENTS),
            "claude_settings": str(CLAUDE_SETTINGS),
            "opencode_agents": str(OPENCODE_AGENTS),
            "opencode_jsonc": str(OPENCODE_JSONC),
            "codex_agents": str(CODEX_AGENTS),
            "codex_hooks": str(CODEX_HOOKS),
            "claude_skills": str(CLAUDE_SKILLS),
            "opencode_skills": str(OPENCODE_SKILLS),
            "agents_skills": str(AGENTS_SKILLS),
            "skills_source": str(SKILLS_DIR),
            "registry": str(REGISTRY),
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="同步 docs/agents/*.md 到 Claude Code / OpenCode V2 / Codex 通用注册表并校验权限隔离与全量生成物")
    ap.add_argument("--check", action="store_true", help="只校验，不写配置（全量计算并逐字节比对生成物）")
    ap.add_argument("--out", "-o", default=None)
    ap.add_argument("--claude-permission-hook", action="store_true", help="Claude Code PreToolUse 权限守卫（从 stdin 读 JSON）")
    ap.add_argument("--codex-permission-hook", action="store_true", help="Codex PreToolUse 权限守卫（从 stdin 读 JSON）")
    ap.add_argument("--opencode-models", nargs="+", metavar="档位=提供方/型号#深度", help="按档位给本机 OpenCode 指定型号，写进不入库的 .opencode/opencode.jsonc；每次整份替换，要一次写全")
    args = ap.parse_args(argv)
    if args.opencode_models:
        res = write_opencode_models(args.opencode_models)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res["ok"] else 1
    if args.claude_permission_hook or args.codex_permission_hook:
        return run_claude_hook(codex=args.codex_permission_hook)
    res = build(write=not args.check)
    text = json.dumps(res, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
