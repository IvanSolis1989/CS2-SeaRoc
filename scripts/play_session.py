"""play_session.py — 游玩会话只许派编制内的角色。Claude Code 和 Codex 的钩子都调这里，不单独运行。

会话碰到游戏就锁定成游玩会话，直到会话结束。以下任一种都算：派出或续用施工、采数、视检三个角色；这三个角色真的调了游戏工具；
主会话自己跑本仓库 scripts/ 下的联机脚本（按 cd 之后的路径认，别处的副本不算，认不出在哪里的照样算）；用了本仓库的 cs2-* 技能，或直接输入 /cs2-… 命令。
锁定后只许派编制内的角色，通用助手、内置助手、fork 和动态工作流都不许，锁定前派出的通用助手也不许续用。没碰游戏的开发会话不受限。
动态工作流里派出的子 agent 会不会经过派单钩子，官方文档没有写，所以锁定后整个不许用，没锁定时也不许在里面派碰游戏的角色。
Codex 读技能就是读文件，没有单独的技能工具，那边不从技能起算。
OpenCode 不走这里：它的派单权限按角色名写在 opencode.jsonc 和 cs2-director 入口里，由 sync_agents.py 生成。
记不下来或读不出来时抛错，由钩子按拒绝处理。
"""
from __future__ import annotations

import hashlib
import json
import posixpath
import re
from pathlib import Path
from typing import Any, Iterator

import agent_runs
from _common import now_iso

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "logs" / "play-sessions"  # 每个会话一个文件，互不覆盖
GAME_ROLES = ("builder-ops", "snapshot-analyst", "carto-visual-inspector")
SKILLS = "cs2-"
OUT = "要开发仓库或用通用助手，请另开一个不碰游戏的会话"
# Codex 的派单工具带命名空间前缀（桌面版是 collaboration），只认结尾。
CODEX_RESUME = ("followup_task", "send_message", "send_input", "resume_agent")
# 会连到游戏的脚本，和其中真正联机的子命令或选项；None 表示怎么跑都联机。看帮助、查进度、离线编工单不算。
LIVE = {
    "capture_snapshot.py": None,
    "prefab_info.py": {"--plan", "--names", "--catalog"},  # --find、--catalog-from-logs 不联机
    "plan_executor.py": {"run", "observe", "verify", "preview"},
    "local_traffic_finalize.py": None,
    "local_traffic_observe.py": None,
    "local_traffic_run.py": None,
    "build_campaign.py": {"run"},
    "rollback_slots.py": {"save", "restore", "wait", "rebind", "resolve"},
    "bridge_guard.py": {"--execute"},
    "junction_review.py": {"sample"},
    "find_buildable_zone.py": {"--review-live"},
    "city_query.py": {"--live"},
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
CD = ("cd", "chdir", "pushd", "popd", "sl", "set-location", "push-location", "pop-location")
TEMP = dict.fromkeys(("TMP", "TEMP", "TMPDIR"), "/tmp")  # 只用来分清在不在仓库里，不必是真路径
# 只认字面本地路径。引号里也不允许变量、反引号和其他表达式。
PS_NAME = r"[a-z_][a-z_0-9]*"
PS_PATH_PREFIX = r"(?:[a-z]:[/\\])?(?![/\\]{2})"
PS_PATH = PS_PATH_PREFIX + r"[\w./\\-]+"
PS_PATH_WITH_SPACES = PS_PATH_PREFIX + r"[\w./\\ -]+"
PS_QUOTED_PATH = rf"(?:'{PS_PATH_WITH_SPACES}'|\"{PS_PATH_WITH_SPACES}\")"
PS_LITERAL_READ = re.compile(
    rf"\$(?P<name>{PS_NAME})\s*=\s*(?:"
    rf"\[System\.IO\.File\]::ReadAllLines\(\s*{PS_QUOTED_PATH}\s*\)|"
    rf"Get-Content[ \t]+-LiteralPath[ \t]+(?:{PS_QUOTED_PATH}|{PS_PATH})(?:[ \t]+-Encoding[ \t]+utf8)?)",
    re.I,
)
PS_RANGE = r"\d+(?:\s*(?:\.\.|[+-])\s*\d+)*"
PS_DISPLAY = re.compile(
    rf"\${PS_NAME}(?:\[\s*{PS_RANGE}\s*\])?|"
    rf"foreach\s*\(\s*\$(?P<index>{PS_NAME})\s+in\s+\(\s*{PS_RANGE}\s*\)\s*\)\s*\{{\s*"
    # 弯引号也是 PowerShell 的字符串边界，不能算作格式串正文。
    rf"'[^'\u2018-\u201b]*'\s+-f\s+\(\s*\$(?P=index)\s*[+-]\s*\d+\s*\)\s*,\s*\${PS_NAME}\[\s*\$(?P=index)\s*\]\s*\}}",
    re.I,
)
PS_VAR = re.compile(rf"[$@]\{{?(?:{PS_NAME}:)?({PS_NAME})", re.I)
PS_DYNAMIC_READ = re.compile(r"(?i)\b(?:Get-Variable|gv|PSVariable)\b|\bvariable:")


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


# ---------- 路径：命令动的是不是本仓库 ----------
def absolute(path: str, cwd: str | None) -> str | None:
    """统一成 C:/a/b 这种绝对路径；开头的变量展不开，或相对路径不知道当前目录时返回 None。"""
    text = re.sub(r"^//[?.]/", "", path.replace("\\", "/"))
    text = re.sub(r"^/(?:cygdrive/|mnt/)?([a-zA-Z])(?=/|$)", r"\1:", text)
    if re.match(r"[$%`]", text):
        return None
    if re.match(r"~(/|$)", text):
        text = Path.home().as_posix() + text[1:]
    if not re.match(r"[A-Za-z]:|/", text):
        if cwd is None:
            return None
        text = f"{cwd}/{text}"
    return re.sub(r"(?<=[^/.])[. ]+(?=/|$)", "", posixpath.normpath(text))  # Windows 不认目录名末尾的点和空格


def moved(words: list[str], cwd: str | None) -> str | None:
    """words 是一条 cd，返回之后的目录；不知道去了哪里返回 None。"""
    to = [w for w in words[1:] if not re.fullmatch(r"--|-\w+", w) and not (w.lower() == "/d" and len(words) > 2)]
    if words[0].lower().startswith("pop") or to[:1] == ["-"]:
        return None
    return absolute(to[0], cwd) if to else cwd


def expand(text: str, env: dict[str, str]) -> str:
    return re.sub(r"\$\{(?:env:)?(\w+)\}|\$(?:env:)?(\w+)", lambda m: env.get(m[1] or m[2], m[0]), text)


def known(command: str) -> str:
    """$(pwd) 和 $(mktemp -d) 不用执行也知道在哪里。"""
    return re.sub(r"\$\(mktemp[^()]*\)", "/tmp/mktemp", command.replace("$(pwd)", "$PWD"))


def _assign(words: list[str], sep: str, env: dict[str, str]) -> None:
    """记下这一段开头的变量赋值；值要执行了才知道的记成展不开。"""
    for at, word in enumerate(words):
        found = re.fullmatch(r"(?:\$(?:env:)?)?(\w+)=(.*)", word, re.S)
        if found:
            name, value = found.groups()
        elif word.startswith("$") and words[at + 1:at + 2] == ["="]:
            name, value = word.split(":")[-1].lstrip("$"), words[at + 2] if len(words) == at + 3 else ""
        elif word in ("export", "declare", "local", "set"):
            continue
        else:
            return
        unknown = not value and sep == "$(" or re.match(r"[(@\[]|[A-Z]\w+-[A-Z]\w+$", value) or not found and not value
        env[name] = "$" if unknown else expand(value, env)
        if not found:
            return


def _ours(script: str, cwd: str | None) -> bool:
    """script 是不是本仓库 scripts/ 下的；认不出在哪里的当作是。"""
    path, home = absolute(script, cwd), f"{ROOT.as_posix()}/scripts/".casefold()
    if path is None:
        return True
    fixed, unknown, _ = path.casefold().partition("$")
    return fixed.startswith(home) or bool(unknown) and home.startswith(fixed)


def _code_ours(code: str, script: str, cwd: str | None) -> bool:
    """同上，script 写在 python、js 代码的引号里：看它前面接的目录和子进程的 cwd。"""
    text = r"""(?:\w+\()?[rf]{0,2}['"]([^'"\n]*)['"]\)*(\s*[/+%])?"""
    names = {name: value + ("/$" if more else "") for name, value, more in re.findall(rf"\b(\w+)\s*=\s*{text}", code)}

    def fill(value: str) -> str:
        return re.sub(r"\{(\w+)\}", lambda m: names.get(m[1], "$"), value)

    before = re.search(rf"""\b(\w+)\)*\s*/\s*(?:['"]scripts['"]\s*/\s*)?['"]{re.escape(script)}['"]""", code)
    if before:
        return _ours(f"{names.get(before[1], '$')}/scripts/{re.split(r'[/\\]', script)[-1]}", cwd)
    if not re.search(r"[/\\]", script):  # 拼出来的路径，看不出在哪里
        return True
    base = re.search(rf"(?:\bcwd\s*[=:]\s*|chdir\(\s*)(?:{text}|(\w+))", code)
    if base:
        cwd = absolute(names.get(base[3], "$") if base[3] else fill(base[1]) + ("/$" if base[2] else ""), cwd)
    inside = re.search(r"""\bcd\s+(?:/d\s+)?([^\s;&|'"]+)\s*(?:&&|;)""", code)
    return _ours(fill(script), absolute(fill(inside[1]), cwd) if inside else cwd)


def _script(words: list[str]) -> str:
    """words 里第一个联机脚本，按原来写的路径。"""
    return next(word for word in words if re.split(r"[/\\]", word)[-1] in LIVE)


def _live(words: list[str]) -> bool:
    """words 里第一个联机脚本是不是带着联机的子命令或选项。"""
    at = next((i for i, word in enumerate(words) if re.split(r"[/\\]", word)[-1] in LIVE), None)
    if at is None or {"-h", "--help"} & set(words):
        return False
    needs = LIVE[re.split(r"[/\\]", words[at])[-1]]
    return needs is None or any(word in needs or word.startswith("--") and len(word) > 2 and any(need.startswith(word) for need in needs)
                                for word in (word.split("=", 1)[0] for word in words[at + 1:]))  # 参数名可以缩写


def _code_runs_live(code: str, cwd: str | None = ROOT.as_posix()) -> bool:
    """python、js 代码里起子进程跑联机脚本：取引号里的字符串来认。"""
    if not (re.search(r"subprocess|os\.system|os\.popen|child_process|execSync|spawnSync", code)
            and re.search(r"python|sys\.executable|(?<![.\w])py(?!\w)", code)):
        return False
    words = " ".join(a or b for a, b in re.findall(r"""'([^'\n]*)'|"([^"\n]*)\"""", code)).split()
    return _live(words) and _code_ours(code, _script(words), cwd)


def _segments(command: str) -> Iterator[tuple[list[str], list[str], str, int, int, bool]]:
    """按引号外的分隔符分段，同时保留原文范围和是否在括号或脚本块内。"""
    words: list[str] = []
    inner: list[str] = []
    word: str | None = None
    at = start = 0
    braces = parentheses = 0
    grouped = False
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
                yield words, inner, text, start, found.start(), grouped
                words, inner = [], []
                parentheses += text == "$("
                grouped = bool(braces or parentheses)
                start = at
        elif kind != "comment":
            if kind == "dq":
                text = re.sub(r"""[\\`](["'])""", r"\1", text)
                inner += re.findall(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)", text)
            elif kind == "plain":
                braces += text.count("{") - text.count("}")
                parentheses += text.count("(") - text.count(")")
            word = (word or "") + text
    if word is not None:
        words.append(word)
    yield words, inner, "", start, len(command), grouped


def _runs(head: str) -> str | None:
    """这行命令把后面的正文当什么执行：shell、python，或只是文本（None）。"""
    words = re.split(r"""[\s"'=]+""", head)
    if any(PYTHON.fullmatch(word) for word in words):
        return "python"
    return "shell" if any(SHELL_HOST.fullmatch(word) for word in words) else None


def runs_live_script(command: str, cwd: str | None = ROOT.as_posix(), *, literal_reads: bool = True) -> bool:
    """command 有没有跑本仓库的联机脚本。cwd 是执行时的目录，None 表示不知道。"""
    command = known(command.replace("\r\n", "\n"))
    bodies: list[tuple[str, str]] = []

    def take(found: re.Match[str]) -> str:
        head = found.string[found.string.rfind("\n", 0, found.start()) + 1:found.start()]
        tail = found["tail"]
        kind = _runs(re.split(r"&&|\|\||[;|(]", head)[-1]) or (_runs(tail) if "|" in tail else None)
        if kind:
            bodies.append((kind, found["body"]))
            return f"'\x03{len(bodies) - 1}\x03'{tail}"  # 留个记号，走到这一段再看，那时才知道在哪个目录
        return f"''{tail}"

    command = HERESTRING.sub(take, HEREDOC.sub(lambda m: take(m) + "\n", command))  # heredoc 正文是数据，喂给解释器的才看
    command = re.sub(r"[\\`]\n", " ", command)
    env = {**TEMP, "CLAUDE_PROJECT_DIR": ROOT.as_posix()}
    outer: list[str | None] = []  # 进子 shell 之前的目录，出来时还原
    read_names: set[str] = set()
    other_segments: list[str] = []
    last = ""
    for words, inner, sep, start, end, grouped in _segments(command):
        env["PWD"] = cwd or "$"
        opened = (last == "$(") + (len(words[0]) - len(words[0].lstrip("(")) if words else 0)
        outer += [cwd] * opened
        literal_read = None
        if literal_reads:
            source = command[start:end].strip()
            standalone = (not grouped and not outer and not inner and "\n" not in source
                          and last in ("", ";", "\n") and sep in ("", ";", "\n"))
            if standalone and source.lower().startswith(("$", "foreach")):
                # PowerShell 的管道允许在换行前后断开。
                standalone = not command[:start].rstrip().endswith("|") and not command[end:].lstrip().startswith("|")
                if standalone:
                    literal_read = PS_LITERAL_READ.fullmatch(source)
            if not literal_read and not (standalone and PS_DISPLAY.fullmatch(source)):
                other_segments.append(source)
        last = sep
        _assign(words, sep, env)
        marked = re.findall(r"\x03(\d+)\x03", " ".join(words))
        words = [re.sub(r"\x03\d+\x03", "", w) for w in words]
        for kind, body in (bodies[int(n)] for n in marked):
            if runs_live_script(body, cwd, literal_reads=False) or kind == "python" and _code_runs_live(body, cwd):
                return True
        if any(runs_live_script(expand(text, env), cwd, literal_reads=False) for text in inner):
            return True
        if any(map(SHELL_HOST.fullmatch, words)) and any(runs_live_script(expand(w, env), cwd, literal_reads=False) for w in words if re.search(r"\s", w)):
            return True  # bash -c "…"、pwsh -Command "…"
        if "-c" in words[:-1] and any(map(PYTHON.fullmatch, words)) and _code_runs_live(expand(words[words.index("-c") + 1], env), cwd):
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
                flat.append(f"{words[i + 1].replace('.', '/')}.py")  # python -m scripts.x 等于跑脚本
                skip = True
            else:
                flat.append(word.strip("\"'(){}"))
        if any(word.lower() in ("start-process", "saps") for word in flat):
            parts = re.split(r"""[\s,"']+""", " ".join(flat))
            base = next((b for a, b in zip(parts, parts[1:]) if re.fullmatch(r"(?i)-work\w*", a)), ".")
            if _live(parts) and _ours(expand(_script(parts), env), absolute(expand(base, env), cwd)):
                return True
            continue
        at = next((i for i, word in enumerate(flat) if re.split(r"[/\\]", word)[-1] in LIVE), None)
        if at is not None and all(map(LAUNCHER.fullmatch, flat[:at])) and _live(flat):
            if "PYTHONPATH" in env and "-m" in words or _ours(expand(flat[at], env).lstrip("&"), cwd):
                if not literal_read:
                    return True
                read_names.add(literal_read["name"].casefold())
        move = next((i for i, word in enumerate(flat) if not LAUNCHER.fullmatch(word)), None)
        if move is not None and flat[move].lower() in CD:
            cwd = moved([expand(word, env) for word in flat[move:]], cwd)
        closed = sum(word.count(")") - word.count("(") for word in words) + (len(words[0]) - len(words[0].lstrip("(")) if words else 0)
        for _ in range(min(closed, len(outer))):
            cwd = outer.pop()
    # 文件内容后续若进入命令或其他无法确认的表达式，沿用已识别的联机判定。
    return bool(read_names) and any(PS_DYNAMIC_READ.search(source) or
                                   any(name.casefold() in read_names for name in PS_VAR.findall(source))
                                   for source in other_segments)


def runs_live(given: dict[str, Any], cwd: str = "") -> bool:
    """钩子收到的工具参数里有没有联机命令，cwd 是会话当前目录。批量工具逐条看，非 shell 语言的代码按代码看。"""
    where = absolute(str(given.get("workdir") or given.get("cwd") or "."), absolute(cwd or ".", ROOT.as_posix()))
    if isinstance(given.get("commands"), list):
        return any(runs_live_script(str(c.get("command") or "") if isinstance(c, dict) else str(c), where) for c in given["commands"])
    text = str(given.get("command") or given.get("script") or given.get("code") or "")
    if str(given.get("language") or "shell").lower() in ("shell", "bash", "sh", "powershell", "pwsh"):
        return runs_live_script(text, where)
    return _code_runs_live(text, where)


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
