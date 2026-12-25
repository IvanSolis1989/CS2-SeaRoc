"""agent_runs.py — 从本机记录查一次派单：派的是哪个角色，它从工具结果里看到过什么。

三个客户端各记各的，编号写法也不同：
  Claude Code  派单返回的编号，记录在 ~/.claude/projects/*/*/subagents/
  Codex        会话编号，或派单路径（如 /root/road_wave1，同名取最新一次），记录在 ~/.codex/sessions/
  OpenCode     子会话编号 ses_…，记录在 ~/.local/share/opencode/opencode.db
这些都是客户端自己的文件，不是公开接口；换版本读不出来时按“没有记录”处理，由调用方拒绝。
"""
from __future__ import annotations

import json
import re
import sqlite3
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterator


def _lines(file: Path) -> Iterator[dict[str, Any]]:
    if file.suffix == ".zst":  # Codex 会把旧会话压缩；标准库从 Python 3.14 起能解
        try:
            from compression import zstd
        except ImportError:
            return
        stream = zstd.open(file, "rt", encoding="utf-8", errors="replace")
    else:
        stream = file.open(encoding="utf-8", errors="replace")
    with stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:  # 正在写的最后一行可能不完整
                continue
            if isinstance(row, dict):
                yield row


Calls = list[tuple[str, str]]  # （工具调用的参数，连同检索结果里的文件名；返回的文字）；出错的调用不收


def _texts(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    return [str(p.get("text") or "") for p in content or [] if isinstance(p, dict)] if isinstance(content, list) else []


def _claude(agent_id: str, home: Path) -> tuple[str, Calls] | None:
    file = next(iter(sorted((home / ".claude/projects").glob(f"*/*/subagents/**/agent-{agent_id}.jsonl"))), None)
    meta = file and file.with_name(f"agent-{agent_id}.meta.json")
    if not meta or not meta.is_file():
        return None
    return str(json.loads(meta.read_text(encoding="utf-8")).get("agentType")), _claude_calls(file)


def _claude_calls(file: Path) -> Calls:
    asked: dict[str, str] = {}
    shown: Calls = []
    for row in _lines(file):
        content = (row.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                asked[str(block.get("id"))] = json.dumps(block.get("input"), ensure_ascii=False)
            elif block.get("type") == "tool_result" and not block.get("is_error"):
                shown.append((asked.get(str(block.get("tool_use_id")), ""), "\n".join(_texts(block.get("content")))))
    return shown


def _codex_head(file: Path) -> dict[str, Any]:
    first = next(_lines(file), {})
    return first.get("payload") or {} if first.get("type") == "session_meta" else {}


def _mtime(file: Path) -> float | None:
    try:
        return file.stat().st_mtime
    except OSError:  # 扫描中途被挪走或压缩
        return None


def _codex_file(agent_id: str, home: Path, parent: str | None = None, days: int | None = None) -> Path | None:
    """days 给了就只看最近有记录的几个日期目录（年/月/日）；本机记录可能有几千个，派单钩子等不起全扫。"""
    root = home / ".codex/sessions"
    if not agent_id.startswith("/"):
        return next(root.glob(f"**/rollout-*-{agent_id}.jsonl*"), None)
    folders = [root] if days is None else sorted((d for d in root.glob("*/*/*") if d.is_dir()), reverse=True)[:days]
    files = [(at, file) for folder in folders for file in folder.glob("**/rollout-*.jsonl") if (at := _mtime(file)) is not None]
    for _, file in sorted(files, key=lambda pair: pair[0], reverse=True):
        try:
            head = _codex_head(file)
        except OSError:
            continue
        path = str(head.get("agent_path") or "")
        if parent is None and path == agent_id or parent in (head.get("session_id"), head.get("parent_thread_id")) and (
                path == agent_id or path.endswith(f"/{agent_id.removeprefix('/root/')}")):
            return file
    return None


def _codex(agent_id: str, home: Path) -> tuple[str, Calls] | None:
    file = _codex_file(agent_id, home)
    role = file and _codex_head(file).get("agent_role")
    if not role:
        return None
    asked: dict[str, str] = {}
    shown: Calls = []
    for row in _lines(file):
        item = row.get("payload") or {}
        if item.get("type") in ("function_call", "custom_tool_call"):
            asked[str(item.get("call_id"))] = str(item.get("arguments") or item.get("input") or "")
        elif item.get("type") in ("function_call_output", "custom_tool_call_output"):
            # 代码模式把命令输出再包一层 JSON，换行和引号都带着转义。
            text = re.sub(r"\\[nrt]", "\n", "\n".join(_texts(item.get("output")))).replace('\\"', '"')
            shown.append((asked.get(str(item.get("call_id")), ""), text))
    return str(role), shown


def _opencode(agent_id: str, home: Path) -> tuple[str, Calls] | None:
    file = home / ".local/share/opencode/opencode.db"
    if not file.is_file():
        return None
    db = sqlite3.connect(f"{file.as_uri()}?mode=ro", uri=True)
    try:
        row = db.execute("SELECT agent FROM session_v2 WHERE id = ? AND parent_id IS NOT NULL", (agent_id,)).fetchone()
        parts = db.execute("SELECT data FROM session_part WHERE session_id = ? AND type = 'tool'", (agent_id,)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        db.close()
    if not row or not row[0]:
        return None
    states = [json.loads(data).get("state") or {} for (data,) in parts]
    return str(row[0]), [(json.dumps(s.get("input"), ensure_ascii=False), "\n".join(_texts(s.get("content"))))
                         for s in states if s.get("status") != "error"]


def read(agent_id: str, home: Path | None = None) -> tuple[str, Calls] | None:
    """（角色，它的每次工具调用：参数和看到的文字）；没有记录返回 None。"""
    home = home or Path.home()
    if re.fullmatch(r"ses_[A-Za-z0-9]+", agent_id):
        found = _opencode(agent_id, home)
    elif re.fullmatch(r"(/[A-Za-z0-9_-]+)+|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", agent_id):
        found = _codex(agent_id, home)
    elif re.fullmatch(r"[A-Za-z0-9_-]+", agent_id):
        found = _claude(agent_id, home)
    else:
        found = None
    if not found:
        return None
    # 读文件和检索的结果每行前面带行号，有的还带文件名（"12<Tab>"、"12: "、"x.md:12:"、续行 "12-"），去掉才能和跨行的原文对上。
    prefix = re.compile(r"(?m)^([^\n]*?\.md[:-])?[ \t]*\d+(?:\t|[:-] ?)")
    return found[0], [(" ".join([asked, *{m[1] for m in prefix.finditer(text) if m[1]}]), prefix.sub("", text)) for asked, text in found[1]]


RECENT_DAYS = 7  # 续用只认近几天派出的 Codex 子会话


def _touched(asked: str, suffix: str) -> int:
    """这次工具调用对这份分块做了什么：2 写过，1 跑过 plan_parts check，0 无关（只读过不算）。"""
    try:
        data = json.loads(asked)
    except ValueError:
        data = None
    text = asked
    if isinstance(data, dict):
        path = str(data.get("file_path") or data.get("filePath") or "").replace("\\", "/")
        if path.endswith(suffix) and {"content", "new_string", "newString", "edits"} & set(data):
            return 2
        text = " ".join(str(value) for value in data.values())
    text = re.sub(r"[\\/]+", "/", text)
    if re.search(r"\*\*\* (?:Add|Update) File: [^\r\n]*" + re.escape(suffix), text):
        return 2
    return int(suffix in text and bool(re.search(r"plan_parts\.py\b.*?\bcheck\b", text, re.S)))


def worked_on(calls: Calls, proposal_id: Any, role: str) -> bool:
    """这次派单有没有写过，或用 plan_parts check 查过这份方案里 role 的分块（只读过不算）。"""
    ours = re.compile(rf"(?<![\w-]){re.escape(str(proposal_id))}\.")
    return any(ours.search(asked) and _touched(asked, f"{proposal_id}.parts/{role}.json") for asked, _ in calls)


def _recent(roles: set[str], since: float, home: Path) -> Iterator[tuple[float, str, str, Callable[[], Calls]]]:
    """since 之后还有记录的子 agent 派单：（时间，角色，编号，读它的工具调用）。只认这几个角色。"""
    for file in (home / ".claude/projects").glob("*/*/subagents/**/agent-*.jsonl"):
        meta = file.with_name(f"{file.stem}.meta.json")
        if (at := _mtime(file)) is None or at < since or not meta.is_file():
            continue
        role = str(json.loads(meta.read_text(encoding="utf-8")).get("agentType"))
        if role in roles:
            yield at, role, file.stem.removeprefix("agent-"), partial(_claude_calls, file)
    for file in (home / ".codex/sessions").glob("**/rollout-*.jsonl*"):
        if (at := _mtime(file)) is None or at < since:
            continue
        role = str(_codex_head(file).get("agent_role"))
        if role in roles:
            agent_id = file.name.split(".jsonl")[0][-36:]
            yield at, role, agent_id, lambda agent_id=agent_id: (_codex(agent_id, home) or ("", []))[1]
    store = home / ".local/share/opencode/opencode.db"
    if not store.is_file():
        return
    db = sqlite3.connect(f"{store.as_uri()}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(roles))
        rows = db.execute(f"SELECT id, agent, time_updated FROM session_v2 WHERE parent_id IS NOT NULL AND agent IN ({marks}) "
                          "AND time_updated >= ?", (*sorted(roles), since * 1000)).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        db.close()
    for agent_id, role, updated in rows:
        yield updated / 1000, str(role), str(agent_id), lambda agent_id=agent_id: (_opencode(agent_id, home) or ("", []))[1]


WRITE_SLACK = 30  # 秒。分块改动比派单记录最后一次写入晚这么多以内，仍算那次派单的


def authors(files: dict[str, Path], home: Path | None = None) -> dict[str, str]:
    """files 是 {角色: 分块文件 .../<方案号>.parts/<局名>.json}，返回 {角色: 写过它的最近一次派单编号}。

    没有写过的，退而认最近一次对它跑过 plan_parts check 的。分块最后一次改动之后就没有记录的派单不算：现在这份内容不是它编的。
    都认不出的角色不在返回里。
    """
    found: dict[str, str] = {}
    checked: dict[str, str] = {}
    if not files:
        return found
    paths = {role: "/".join(file.parts[-2:]) for role, file in files.items()}
    written = {role: file.stat().st_mtime - WRITE_SLACK for role, file in files.items()}
    runs = _recent(set(files), min(written.values()), home or Path.home())
    for at, role, agent_id, calls in sorted(runs, key=lambda run: run[0], reverse=True):
        if role in found or at < written[role]:
            continue
        did = max((_touched(asked, paths[role]) for asked, _ in calls()), default=0)
        if did == 2:
            found[role] = agent_id
            if len(found) == len(files):
                break
        elif did:
            checked.setdefault(role, agent_id)
    return {**checked, **found}


def role_in(session: str, transcript: str | None, target: str, home: Path | None = None) -> str | None:
    """这个会话派出的 target 是什么角色；target 是主会话、别的会话或查不到时返回 None。"""
    if target in ("", "main", "root", "/root"):  # 主会话
        return None
    if transcript and re.fullmatch(r"[A-Za-z0-9_-]+", target):
        meta = next(Path(transcript).with_suffix("").glob(f"subagents/**/agent-{target}.meta.json"), None)
        if meta:
            return str(json.loads(meta.read_text(encoding="utf-8")).get("agentType"))
    if transcript and "/.claude/projects/" in Path(transcript).as_posix():
        return None  # Claude 会话派出的子 agent 都在自己的记录目录里，不用去翻 Codex 的记录
    home = home or Path.home()
    if re.fullmatch(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*", target) and not re.fullmatch(r"[0-9a-f-]{36}", target):
        target = f"/root/{target}"  # Codex 的派单名可以只写后面几段
    if re.fullmatch(r"(/[A-Za-z0-9_-]+)+|[0-9a-f-]{36}", target):
        file = _codex_file(target, home, session, RECENT_DAYS)
        return str(_codex_head(file).get("agent_role") or "default") if file else None  # 没写角色就是 default
    return None
