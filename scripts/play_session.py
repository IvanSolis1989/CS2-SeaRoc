"""play_session.py — 游玩会话只许派编制内的角色。Claude Code 和 Codex 的钩子都调这里，不单独运行。

会话碰到游戏就锁定成游玩会话，直到会话结束。以下任一种都算：派出或续用施工、采数、视检三个角色；这三个角色真的调了游戏工具；
主会话自己跑联机脚本；用了本仓库的 cs2-* 技能，或直接输入 /cs2-… 命令。
锁定后只许派编制内的角色，通用助手、内置助手、fork 和动态工作流都不许，锁定前派出的通用助手也不许续用。没碰游戏的开发会话不受限。
动态工作流里派出的子 agent 会不会经过派单钩子，官方文档没有写，所以锁定后整个不许用，没锁定时也不许在里面派碰游戏的角色。
Codex 读技能就是读文件，没有单独的技能工具，那边不从技能起算。
OpenCode 不走这里：它的派单权限按角色名写在 opencode.jsonc 和 cs2-director 入口里，由 sync_agents.py 生成。
记不下来或读不出来时抛错，由钩子按拒绝处理。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterator

import agent_runs
from _common import now_iso

STATE = Path(__file__).resolve().parents[1] / "logs" / "play-sessions"  # 每个会话一个文件，互不覆盖
GAME_ROLES = ("builder-ops", "snapshot-analyst", "carto-visual-inspector")
SKILLS = "cs2-"
OUT = "要开发仓库或用通用助手，请另开一个不碰游戏的会话"
# Codex 的派单工具带命名空间前缀（桌面版是 collaboration），只认结尾。
CODEX_RESUME = ("followup_task", "send_message", "send_input", "resume_agent")
# 会连到游戏的脚本，和其中真正联机的子命令或选项；None 表示怎么跑都联机。看帮助、查进度、离线编工单不算。
LIVE = {
    "capture_snapshot.py": None,
    "prefab_info.py": None,
    "plan_executor.py": {"run", "observe", "verify"},
    "build_campaign.py": {"run"},
    "rollback_slots.py": {"save", "restore", "wait", "rebind", "resolve"},
    "bridge_guard.py": {"--execute"},
    "junction_review.py": {"sample"},
    "find_buildable_zone.py": {"--review-live"},
}
# 脚本名前面只有这些词，才算真的在运行它；grep、ruff、python -m unittest 后面跟着脚本名的不算。
LAUNCHER = re.compile(r"\w+=.*|\$[\w:.]+(=.*)?|=|&|!|nice|timeout|time|env|uv|run|nohup|exec|if|then|while|do|else|start|/[A-Za-z]+|"
                      r"py(\.exe)?|(.*[/\\])?(python[\d.]*|bash|sh|zsh|pwsh|powershell|cmd)(\.exe)?|-(?!m$)\S+|\d+[smh]?|")
# 会把引号里的字符串当命令执行的程序，和 python。
SHELL_HOST = re.compile(r"(?i)(.*[/\\])?(bash|sh|zsh|dash|pwsh|powershell|cmd)(\.exe)?|eval|iex|Invoke-Expression")
PYTHON = re.compile(r"(?i)(.*[/\\])?(python[\d.]*|py)(\.exe)?")
# 引号里的分号、换行不分段：提交说明、文档正文里写到联机命令不算跑过。
TOKEN = re.compile(r"""(?P<sep>&&|\|\||\$\(|[;|\n])|(?P<space>[ \t\r]+)|(?P<comment>\#[^\n]*)|'(?P<sq>[^']*)'|"""
                   r""""(?P<dq>(?:\\.|`.|[^"\\`])*)"|(?P<plain>\\['"]|[^\s;&|'"#$\\]+|.)""")
HEREDOC = re.compile(r"""(?<!<)<<(?!<)-?[ \t]*(['"]?)(?P<tag>\w+)\1(?P<tail>[^\n]*)\n(?P<body>(?:.*\n)*?)[ \t]*(?P=tag)[ \t]*(?=\n|\)|$)""")
HERESTRING = re.compile(r"""@(['"])\n(?P<body>.*?)\n\1@(?P<tail>[^\n]*)""", re.S)


def call(tool: str, given: dict[str, Any]) -> tuple[str, str] | None:
    """派单类调用归成（动作，对象）；不是派单返回 None。"""
    if tool in ("Agent", "Task"):
        return "dispatch", str(given.get("subagent_type") or "")
    if tool.endswith("spawn_agent"):
        return "dispatch", str(given.get("agent_type") or "")
    if tool == "SendMessage":
        return "resume", str(given.get("to") or "")
    if tool.endswith(CODEX_RESUME):
        return "resume", str(given.get("target") or given.get("id") or "")
    if tool == "Skill":
        return "skill", str(given.get("skill") or "").strip().lstrip("/")
    if tool == "Workflow":
        script = str(given.get("scriptPath") or "")
        body = Path(script).read_text(encoding="utf-8") if script and Path(script).is_file() else ""
        return "workflow", json.dumps(given, ensure_ascii=False) + body
    return None


def _file(session: str, folder: Path | None) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session):
        raise ValueError("钩子没有给出能用的会话编号，无法判断是不是游玩会话")
    return (folder or STATE) / session


def lock(session: str, by: str, folder: Path | None = None) -> None:
    file = _file(session, folder)
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"{now_iso()} {by}\n", encoding="utf-8")


def locked(session: str, folder: Path | None = None) -> bool:
    return _file(session, folder).exists()


def _live(words: list[str]) -> bool:
    """words 里第一个联机脚本是不是带着联机的子命令或选项。"""
    at = next((i for i, word in enumerate(words) if re.split(r"[/\\]", word)[-1] in LIVE), None)
    if at is None or {"-h", "--help"} & set(words):
        return False
    needs = LIVE[re.split(r"[/\\]", words[at])[-1]]
    return needs is None or bool(needs & set(words[at + 1:]))


def _code_runs_live(code: str) -> bool:
    """python、js 代码里起子进程跑联机脚本：取引号里的字符串来认。"""
    if not (re.search(r"subprocess|os\.system|os\.popen|child_process|execSync|spawnSync", code)
            and re.search(r"python|sys\.executable|(?<![.\w])py(?!\w)", code)):
        return False
    return _live(" ".join(a or b for a, b in re.findall(r"""'([^'\n]*)'|"([^"\n]*)\"""", code)).split())


def _segments(command: str) -> Iterator[tuple[list[str], list[str]]]:
    """按引号外的分号、换行、管道分段，给出（去掉引号的词，双引号里的 $(…) 子命令）。"""
    words: list[str] = []
    inner: list[str] = []
    word: str | None = None
    at = 0
    while at < len(command):
        found = TOKEN.match(command, at)
        kind, text = found.lastgroup, found[found.lastgroup]
        at = found.end()
        if kind == "comment" and word is not None:  # 词中间的 # 不是注释
            kind, text, at = "plain", "#", found.start() + 1
        if kind in ("sep", "space"):
            if word is not None:
                words.append(word)
                word = None
            if kind == "sep":
                yield words, inner
                words, inner = [], []
        elif kind != "comment":
            if kind == "dq":
                text = re.sub(r"""[\\`](["'])""", r"\1", text)
                inner += re.findall(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)", text)
            word = (word or "") + text
    if word is not None:
        words.append(word)
    yield words, inner


def _runs(head: str) -> str | None:
    """这行命令把后面的正文当什么执行：shell、python，或只是文本（None）。"""
    words = re.split(r"""[\s"'=]+""", head)
    if any(PYTHON.fullmatch(word) for word in words):
        return "python"
    return "shell" if any(SHELL_HOST.fullmatch(word) for word in words) else None


def runs_live_script(command: str) -> bool:
    command = command.replace("\r\n", "\n")
    bodies: list[tuple[str, str]] = []

    def take(found: re.Match[str]) -> str:
        head = found.string[found.string.rfind("\n", 0, found.start()) + 1:found.start()]
        tail = found["tail"]
        kind = _runs(re.split(r"&&|\|\||[;|(]", head)[-1]) or (_runs(tail) if "|" in tail else None)
        if kind:
            bodies.append((kind, found["body"]))
        return f"''{tail}"

    command = HERESTRING.sub(take, HEREDOC.sub(lambda m: take(m) + "\n", command))  # heredoc 正文是数据，喂给解释器的才看
    if any(runs_live_script(body) or kind == "python" and _code_runs_live(body) for kind, body in bodies):
        return True
    for words, inner in _segments(re.sub(r"[\\`]\n", " ", command)):
        if any(map(runs_live_script, inner)):
            return True
        if any(map(SHELL_HOST.fullmatch, words)) and any(runs_live_script(w) for w in words if re.search(r"\s", w)):
            return True  # bash -c "…"、pwsh -Command "…"
        if "-c" in words[:-1] and any(map(PYTHON.fullmatch, words)) and _code_runs_live(words[words.index("-c") + 1]):
            return True
        flat: list[str] = []
        skip = False
        for i, word in enumerate(words):
            if skip:
                skip = False
            elif word in ("-X", "-W"):  # python 带值的选项
                skip = True
            elif re.search(r"\s", word) and i and words[i - 1].lower() in ("-c", "-lc", "-command", "/c") and \
                    any(map(SHELL_HOST.fullmatch, words)):
                flat.append("")  # 整句命令上面按命令看过了，不是脚本路径
            elif word == "-m" and i + 1 < len(words) and f"{words[i + 1].removeprefix('scripts.')}.py" in LIVE:
                flat.append(f"{words[i + 1].removeprefix('scripts.')}.py")  # python -m scripts.x 等于跑脚本
                skip = True
            else:
                flat.append(word.strip("\"'(){}"))
        if any(word.lower() in ("start-process", "saps") for word in flat):
            if _live(re.split(r"""[\s,"']+""", " ".join(flat))):
                return True
            continue
        at = next((i for i, word in enumerate(flat) if re.split(r"[/\\]", word)[-1] in LIVE), None)
        if at is not None and all(map(LAUNCHER.fullmatch, flat[:at])) and _live(flat):
            return True
    return False


def runs_live(given: dict[str, Any]) -> bool:
    """钩子收到的工具参数里有没有联机命令。批量工具逐条看，非 shell 语言的代码按代码看。"""
    if isinstance(given.get("commands"), list):
        return any(runs_live_script(str(c.get("command") or "") if isinstance(c, dict) else str(c)) for c in given["commands"])
    text = str(given.get("command") or given.get("script") or given.get("code") or "")
    if str(given.get("language") or "shell").lower() in ("shell", "bash", "sh", "powershell", "pwsh"):
        return runs_live_script(text)
    return _code_runs_live(text)


def _name_file(session: str, name: str, folder: Path | None) -> Path:
    """派单时另起的名字各存一个文件，内容是角色；并发派单互不覆盖。"""
    return _file(session, folder).with_suffix(".names") / hashlib.sha256(name.strip().casefold().encode("utf-8")).hexdigest()[:16]


def refusal(action: str, who: str, session: str, roles: tuple[str, ...], folder: Path | None = None, *,
            name: str = "", transcript: str | None = None, home: Path | None = None) -> str | None:
    """不许派时返回原因，许可返回 None。name 是派单时另起的名字，以后可能按它续用。"""
    if action == "skill":
        if who.casefold().split(":")[-1].startswith(SKILLS):
            lock(session, f"技能 {who}", folder)
        return None
    escape = f"{OUT}；只是改代码却被误锁的，请市长删除 logs/play-sessions/{session}"
    if action == "workflow":
        if locked(session, folder):
            return f"游玩会话不许用动态工作流，请逐个派编制内的角色。{escape}"
        found = sorted(set(re.findall(rf"(?:agentType|subagent_type)\W{{1,8}}({'|'.join(GAME_ROLES)})\b", who)))
        return f"{'、'.join(found)} 不能在动态工作流里派，请用 Agent 工具单独派" if found else None
    kind: str | None = who
    if action == "resume":
        target = re.sub(r"\s*\[[^\]]*\]$", "", who.strip())  # 去掉 "名字 [编号]" 里的编号
        named = _name_file(session, target, folder)
        kind = named.read_text(encoding="utf-8") if named.is_file() else agent_runs.role_in(session, transcript, target, home)
        if kind is None:  # 主会话、别的会话，不是本会话派出的子 agent
            return None
    if kind in GAME_ROLES:
        lock(session, f"{'续用' if action == 'resume' else '派出'} {kind}", folder)
    elif locked(session, folder) and kind not in roles:
        if action == "resume":
            return f"游玩会话不能续用编制外的 {kind}，请改派编制内的角色。{escape}"
        return f"游玩会话只许派 AGENTS.md §1 编制内的角色，不能派 {kind or '未写明类型的子 agent'}。可派：{'、'.join(roles)}。{escape}"
    if action == "dispatch" and name:
        file = _name_file(session, name, folder)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(kind or "general-purpose", encoding="utf-8")
    return None
