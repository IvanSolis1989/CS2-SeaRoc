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

import ast
import hashlib
import json
import posixpath
import re
from collections import Counter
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
# 这些入口用 argparse 的位置子命令，参数值同名时不能当子命令。
POSITIONAL_COMMANDS = {"plan_executor.py", "build_campaign.py", "rollback_slots.py", "junction_review.py"}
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
    rf"\[System\.IO\.File\]::ReadAllLines\(\s*(?P<net>{PS_QUOTED_PATH})\s*\)|"
    rf"Get-Content[ \t]+(?:(?:-LiteralPath|-Path)[ \t]+)?"
    rf"(?P<get>{PS_QUOTED_PATH}|(?!-){PS_PATH})(?:[ \t]+-Encoding[ \t]+utf8)?)",
    re.I,
)
PS_RANGE = r"\d+(?:\s*(?:\.\.|[+-])\s*\d+)*"
PS_FORMAT = r"'[^'\r\n\u2018-\u201b]*'\s+-f\s+"  # 弯引号也是 PowerShell 的字符串边界
PS_DISPLAY = re.compile(
    rf"\${PS_NAME}(?:\[\s*{PS_RANGE}\s*\])?|"
    rf"foreach\s*\(\s*\$(?P<index>{PS_NAME})\s+in\s+\(\s*{PS_RANGE}\s*\)\s*\)\s*\{{\s*"
    rf"{PS_FORMAT}\(\s*\$(?P=index)\s*[+-]\s*\d+\s*\)\s*,\s*\${PS_NAME}\[\s*\$(?P=index)\s*\]\s*\}}",
    re.I,
)
PS_FOR_DISPLAY = re.compile(
    rf"[ \t]*for\s*\(\s*\$(?P<index>{PS_NAME})\s*=\s*\d+\s*;\s*\$(?P=index)\s+-le\s+\d+\s*;"
    rf"\s*\$(?P=index)\+\+\s*\)\s*\{{\s*{PS_FORMAT}\$(?P=index)\s*,\s*"
    rf"\${PS_NAME}\[\s*\$(?P=index)\s*(?:-\s*\d+)?\s*\]\s*\}}[ \t]*(?=;|\n|$)",
    re.I,
)
PS_SELECT_DISPLAY = re.compile(r"\|[ \t]*Select-Object[ \t]+-First[ \t]+\d+[ \t]*(?=;|\n|$)", re.I)
STDIN_FILE = rf"(?:{PS_QUOTED_PATH}|(?!-){PS_PATH})"
STDIN_READER = re.compile(rf"(?:cat(?:[ \t]+--)?|Get-Content(?:[ \t]+(?:-LiteralPath|-Path))?)[ \t]+({STDIN_FILE})", re.I)
STDIN_REDIRECT = re.compile(r"(?:^0|(?<![<>\d]))<(?![<>&])")
STDIN_REDIRECT_FILE = re.compile(rf"[ \t]*({STDIN_FILE})(?:[ \t]+#[^\n]*)?[ \t]*$")
STDIN_ENV_ASSIGN = r"""[a-zA-Z_][a-zA-Z0-9_]*=(?:[\w./:+,@-]+|'[^'\r\n]*'|"[^"$`\\\r\n]*")?[ \t]+"""
STDIN_ENV_PREFIX = re.compile(rf"(?:{STDIN_ENV_ASSIGN})*(?:env[ \t]+(?:--[ \t]+)?(?:{STDIN_ENV_ASSIGN})*)?")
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
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file.open("x", encoding="utf-8") as opened:
            opened.write(f"{now_iso()} {by}\n")
    except FileExistsError:
        pass  # 并发钩子只保留先触发的记录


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


def _live(words: list[str], *, positional: bool = True) -> bool:
    """words 里第一个联机脚本是不是带着联机的子命令或选项。"""
    at = next((i for i, word in enumerate(words) if re.split(r"[/\\]", word)[-1] in LIVE), None)
    if at is None:
        return False
    script = re.split(r"[/\\]", words[at])[-1]
    args = words[at + 1:]
    if {"-h", "--help"} & set(args):
        return False
    needs = LIVE[script]
    if script == "build_campaign.py" and (args[:1] == ["check"] if positional else "check" in args):
        # argparse 接受 --snapshot=path 和无歧义的长选项缩写。
        options = (word.partition("=")[0] for word in args[1:])
        if not any(flag.startswith("--s") and "--snapshot".startswith(flag) for flag in options):
            return True
    if positional and script in POSITIONAL_COMMANDS:
        cmd = args[0] if args else ""
        if cmd.startswith(("$", "%", "`")):
            return True  # 不能静态确认是哪条子命令
        return cmd in needs
    return needs is None or any(word in needs or word.startswith("--") and len(word) > 2 and any(need.startswith(word) for need in needs)
                                for word in (word.split("=", 1)[0] for word in args))


def _possible_code_launch(code: str, cwd: str | None) -> bool:
    """动态调用或未解析语言沿用保守的文本判定。"""
    if not (re.search(r"subprocess|os\.system|os\.popen|child_process|execSync|spawnSync", code)
            and re.search(r"python|sys\.executable|(?<![.\w])py(?!\w)", code)):
        return False
    words = " ".join(a or b for a, b in re.findall(r"""'([^'\n]*)'|"([^"\n]*)\"""", code)).split()
    return _live(words, positional=False) and _code_ours(code, _script(words), cwd)


PY_PROCESS_CALLS = {
    "subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
    "subprocess.check_output", "subprocess.getoutput", "subprocess.getstatusoutput",
    "os.system", "os.popen", "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
}


def _python_runs_live(code: str, cwd: str | None) -> bool:
    """只读 AST，逐个识别字面启动参数。复杂动态参数沿用保守判定。"""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return _possible_code_launch(code, cwd)
    nodes = list(ast.walk(tree))
    imports: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = f"{node.module}." if isinstance(node, ast.ImportFrom) and node.module else ""
            imports.update((item.asname or item.name, prefix + item.name) for item in node.names)

    def qualified(node: ast.AST | None) -> str:
        if isinstance(node, ast.Name):
            return imports.get(node.id, node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return f"{qualified(node.value)}.{node.attr}"
        return ""

    writes = Counter(node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)))
    constants = {stmt.targets[0].id: (stmt.lineno, stmt.col_offset, stmt.value.value) for stmt in tree.body
                 if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                 and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)
                 and writes[stmt.targets[0].id] == 1}
    top_level_calls = {stmt.value for stmt in tree.body if isinstance(stmt, ast.Expr)}

    def literal(node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if qualified(node) == "sys.executable":
            return "python"
        return None

    def static_string(value: ast.AST | None, caller: ast.Call) -> str | None:
        if isinstance(value, ast.Name) and caller in top_level_calls and (constant := constants.get(value.id)):
            if constant[:2] < (caller.lineno, caller.col_offset):
                return constant[2]
        return literal(value)

    def referenced_scripts(source: str | None) -> Iterator[str]:
        candidates = (source,) if source is not None else (
            part.value for part in nodes if isinstance(part, ast.Constant) and isinstance(part.value, str))
        return (item for item in candidates if re.split(r"[/\\]", item)[-1] in LIVE and _ours(item, cwd))

    # 有改目录的代码时，不推断各次调用的先后。明确传入的 cwd 仍可判断。
    if any(isinstance(node, ast.Call) and qualified(node.func) == "os.chdir" for node in nodes):
        cwd = None

    resolved_calls: set[ast.AST] = set()
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        target = qualified(node.func)
        kwargs = {item.arg: item.value for item in node.keywords}
        if target == "runpy.run_path":
            path = node.args[0] if node.args else kwargs.get("path_name")
            name = node.args[2] if len(node.args) > 2 else kwargs.get("run_name")
            if name is None and None not in kwargs:
                continue
            if isinstance(name, ast.Constant) and name.value != "__main__":
                continue
            run_name = static_string(name, node)
            if (run_name is None or run_name == "__main__") and any(referenced_scripts(static_string(path, node))):
                return True
            continue
        if target not in PY_PROCESS_CALLS:
            continue
        arg = node.args[0] if node.args else kwargs.get("args")
        if target == "asyncio.create_subprocess_exec" and node.args:
            arg = ast.Tuple(elts=node.args)
        if arg is None or None in kwargs or "executable" in kwargs:
            continue
        directory = kwargs.get("cwd")
        child = cwd
        if directory is not None and not (isinstance(directory, ast.Constant) and directory.value is None):
            value = static_string(directory, node)
            child = absolute(value, cwd) if value else None
        if isinstance(arg, (ast.List, ast.Tuple)):
            items = [literal(item) for item in arg.elts]
            if any(item is None for item in items):
                continue
            words = [item for item in items if item is not None]
            if _launch_words(words, child):
                return True
        else:
            shown = literal(arg)
            if shown is None:
                continue
            if runs_live_script(shown, child, literal_reads=False):
                return True
            segments = list(_segments(shown))
            words = segments[0][0] if len(segments) == 1 else []
        stream = kwargs.get("stdin")
        stdin_args = _python_stdin_args(words)
        if stream is not None and stdin_args is not None:
            path = None
            if isinstance(stream, ast.Call) and qualified(stream.func) in {"open", "builtins.open", "io.open"}:
                path = stream.args[0] if stream.args else next((item.value for item in stream.keywords if item.arg == "file"), None)
            source = static_string(path, node)
            # open 在父进程执行。子进程的 cwd 不决定这个输入文件位于哪个仓库。
            if any(_live([item, *stdin_args]) for item in referenced_scripts(source)):
                return True
            if source is None:
                continue  # 未知输入再用保守判断
        resolved_calls.add(node.func)
    dynamic = any(qualified(node) in PY_PROCESS_CALLS and node not in resolved_calls for node in nodes)
    if not dynamic:
        dynamic = (any(qualified(node.func) in {"exec", "eval", "__import__"}
                       or any(qualified(arg) in {"subprocess", "os", "asyncio"} for arg in node.args)
                       for node in nodes if isinstance(node, ast.Call))
                   or any(f"{module}.*" in imports.values() for module in ("subprocess", "os", "asyncio")))
    return dynamic and _possible_code_launch(code, cwd)


def _python_stdin_args(words: list[str]) -> list[str] | None:
    """Python 用 stdin 执行源代码时，返回随源代码传入的参数。"""
    if not words or not PYTHON.fullmatch(words[0]):
        return None
    args = iter(words[1:])
    for word in args:
        if word in ("-X", "-W"):
            next(args, None)
        elif word == "--":
            return list(args) if next(args, "-") == "-" else None
        elif word == "-":
            return list(args)
        elif not re.fullmatch(r"-(?:[bBdEiIOPqRsSuvx]+|[XW]\S+)", word):
            return None
    return []


def _segments(command: str) -> Iterator[tuple[list[str], list[str], str, int, int, bool]]:
    """按引号外的分隔符分段，同时保留原文范围和是否在括号或脚本块内。"""
    words: list[str] = []
    inner: list[str] = []
    word: str | None = None
    at = start = 0
    braces = parentheses = 0
    grouped = False
    while at < len(command):
        if at == start and not grouped and (display := PS_FOR_DISPLAY.match(command, at)):
            # 只合并完整的只读输出循环。其他循环仍逐段扫描，检查嵌套调用。
            at = display.end()
            continue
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


def _redirected_stdin(source: str) -> tuple[str, str] | None:
    """只认未加引号的 stdin 重定向符加单个字面文件。"""
    if "<" not in source:
        return None
    for token in TOKEN.finditer(source):
        if token.lastgroup != "plain" or not (found := STDIN_REDIRECT.search(token[0])):
            continue
        path = STDIN_REDIRECT_FILE.match(source, token.start() + found.end())
        head = source[:token.start() + found.start()]
        return head, path[1].strip("'\"") if path else ""
    return None


def _runs(words: list[str]) -> str | None:
    """按实际命令位识别正文的解释器，参数里的解释器名字只是数据。"""
    for word in words:
        word = word.lstrip("({")
        if PYTHON.fullmatch(word):
            return "python"
        if SHELL_HOST.fullmatch(word):
            return "shell"
        if not LAUNCHER.fullmatch(word):
            break
    return None


def _flat_words(words: list[str], hosts_shell: bool) -> list[str]:
    flat: list[str] = []
    skip = False
    for i, word in enumerate(words):
        if skip:
            skip = False
        elif word in ("-X", "-W"):  # python 带值的选项
            skip = True
        elif hosts_shell and i and words[i - 1].lower() in ("-c", "-lc", "-command", "/c") and re.search(r"\s", word):
            flat.append("")  # 整句命令已单独扫描，不是脚本路径
        elif word == "-m" and i + 1 < len(words) and f"{words[i + 1].removeprefix('scripts.')}.py" in LIVE:
            flat.append(f"{words[i + 1].replace('.', '/')}.py")
            skip = True
        else:
            flat.append(word.strip("\"'(){}"))
    return flat


def _launch_words(words: list[str], cwd: str | None) -> bool:
    kind = _runs(words)
    if kind == "shell" and any(runs_live_script(w, cwd, literal_reads=False) for w in words if re.search(r"\s", w)):
        return True
    if kind == "python" and "-c" in words[:-1]:
        return _python_runs_live(words[words.index("-c") + 1], cwd)
    flat = _flat_words(words, kind == "shell")
    return any(re.split(r"[/\\]", word)[-1] in LIVE and all(map(LAUNCHER.fullmatch, flat[:i]))
               and _live(flat) and _ours(word, cwd) for i, word in enumerate(flat))


def runs_live_script(command: str, cwd: str | None = ROOT.as_posix(), *, literal_reads: bool = True) -> bool:
    """command 有没有跑本仓库的联机脚本。cwd 是执行时的目录，None 表示不知道。"""
    command = known(command.replace("\r\n", "\n"))
    bodies: list[tuple[str, str]] = []

    def take(found: re.Match[str]) -> str:
        head = found.string[found.string.rfind("\n", 0, found.start()) + 1:found.start()]
        tail = found["tail"]
        kind = _runs(list(_segments(head))[-1][0])
        if tail.lstrip().startswith("|"):
            for words, _, sep, _, _, _ in _segments(tail.lstrip()[1:]):
                kind = kind or _runs(words)
                if sep != "|":
                    break
        body = found["body"]
        first = len(bodies)
        if kind:
            bodies.append((kind, body))
        if not found[1] or found.re is HERESTRING and found[1] == '"':
            # 未加引号的 heredoc（或双引号 here-string）即使供程序读数据，也先展开子命令。
            escape = r"\\" if found.re is HEREDOC else "`"
            bodies.extend(("shell", code) for code in re.findall(rf"(?<!{escape})\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)", body))
            if found.re is HEREDOC:
                bodies.extend(("shell", code) for code in re.findall(r"(?<!\\)`([^`\n]*)`", body))
        marks = "".join(f"\x03{at}\x03" for at in range(first, len(bodies)))
        return f"'{marks}'{tail}"  # 回到该段时才知道执行目录

    command = HERESTRING.sub(take, HEREDOC.sub(lambda m: take(m) + "\n", command))  # heredoc 正文是数据，喂给解释器的才看
    command = re.sub(r"[\\`]\n", " ", command)
    env = {**TEMP, "CLAUDE_PROJECT_DIR": ROOT.as_posix()}
    outer: list[str | None] = []  # 进子 shell 之前的目录，出来时还原
    read_names: set[str] = set()
    other_segments: list[str] = []
    piped_stdin = ""
    last = ""
    for words, inner, sep, start, end, grouped in _segments(command):
        env["PWD"] = cwd or "$"
        opened = (last == "$(") + (len(words[0]) - len(words[0].lstrip("(")) if words else 0)
        outer += [cwd] * opened
        literal_read = None
        source = command[start:end].strip()
        receiver, stdin_path = _redirected_stdin(source) or (source, piped_stdin)
        if stdin_path:
            # 只剥掉原文中明确的环境赋值，带引号的整个操作数和任意程序名照常判定。
            launcher_end = STDIN_ENV_PREFIX.match(receiver).end()
            stdin_args = _python_stdin_args(list(_segments(receiver[launcher_end:]))[-1][0])
            if stdin_args is not None and _live([stdin_path, *stdin_args]) and _ours(stdin_path, cwd):
                return True
        reader = STDIN_READER.fullmatch(source, STDIN_ENV_PREFIX.match(source).end()) if sep == "|" else None
        piped_stdin = reader[1].strip("'\"") if reader else ""
        if literal_reads:
            standalone_start = (not grouped and not outer and not inner and "\n" not in source
                                and last in ("", ";", "\n") and not command[:start].rstrip().endswith("|"))
            standalone = standalone_start and sep in ("", ";", "\n") and not command[end:].lstrip().startswith("|")
            if standalone and source.lower().startswith(("$", "foreach", "for")):
                literal_read = PS_LITERAL_READ.fullmatch(source)
            if literal_read:
                path = (literal_read["net"] or literal_read["get"]).strip("'\"")
                if re.split(r"[/\\]", path)[-1] in LIVE and _ours(path, cwd):
                    read_names.add(literal_read["name"].casefold())
            elif not (standalone and (PS_DISPLAY.fullmatch(source) or PS_FOR_DISPLAY.fullmatch(source))
                      or standalone_start and sep == "|" and PS_DISPLAY.fullmatch(source)
                      and (display := PS_SELECT_DISPLAY.match(command, end))
                      and not command[display.end():].lstrip().startswith("|")):
                other_segments.append(source)
        last = sep
        _assign(words, sep, env)
        marked = re.findall(r"\x03(\d+)\x03", " ".join(words))
        words = [re.sub(r"\x03\d+\x03", "", w) for w in words]
        for kind, body in (bodies[int(n)] for n in marked):
            if (_python_runs_live(body, cwd) if kind == "python" else runs_live_script(body, cwd, literal_reads=False)):
                return True
        if any(runs_live_script(expand(text, env), cwd, literal_reads=False) for text in inner):
            return True
        kind = _runs(words)
        if kind == "shell" and any(runs_live_script(expand(w, env), cwd, literal_reads=False) for w in words if re.search(r"\s", w)):
            return True  # bash -c "…"、pwsh -Command "…"
        python_code = kind == "python" and "-c" in words[:-1]
        if python_code and _python_runs_live(expand(words[words.index("-c") + 1], env), cwd):
            return True
        flat = _flat_words(words[:words.index("-c")] if python_code else words, kind == "shell")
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
    language = str(given.get("language") or "shell").lower()
    if language in ("shell", "bash", "sh", "powershell", "pwsh"):
        return runs_live_script(text, where)
    return _python_runs_live(text, where) if language == "python" else _possible_code_launch(text, where)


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
