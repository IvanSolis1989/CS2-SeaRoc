#!/usr/bin/env python3
"""city_facts_source.py — /city/facts 各行“按游戏源码核对”的结论，以及它何时有效、开没开。

结论在 docs/city-facts-source-check.json：每行写明桥和游戏各自的算法出处、是否一致。它绑定两样东西：
核对时的游戏版本，和桥里算这个分区的那段代码的指纹。桥换版本而这段代码没变，结论仍有效；变了就失效。

结论分四种：
  same       这个数在游戏里就有：面板或模拟用的同一个数，或者游戏自己给每座楼打的标志、挂的图标，桥只数个数；
  own_total  取每座设施的数用的是游戏同一个字段或函数，但加总范围、比例或“算不算有”的门槛是桥自己定的，游戏里没有这个数；
  differs    算法不同；  unknown  在游戏里找不到可比的算法。

默认关闭：没有市长原话时，这里的结论只供查看，不影响任何登记。开关只有 logs/city-facts-source-approval.json
一处，开着的时候有两件事生效，关掉两件都立刻失效：
  1. 没有面板或要逐座点选的行、两边都是 0 的图标行，结论为 same 的可以当作已核对；own_total 要市长另外点头
     （open 加 --own-totals）才算；differs、unknown 一律不行；
  2. 换桥版本后，算法代码没变的分区沿用旧版本的登记。
代码变没变只能按版本号查：快照里没有 DLL 的身份，所以桥的代码一变就必须换版本号，同一版本号的指纹不许改写。
开关改变不会刷新已保存的体检。下次使用前须用同一份实际快照先跑 record_metrics，同口径已登记时沿用合法时序行，
再重跑同身份 full 并读回。旧体检摘要不可继续作为施工依据。

用法：
  python scripts/city_facts_source.py show [--section housing ...]          看结论和开关
  python scripts/city_facts_source.py open --quote "市长原话" --date YYYY-MM-DD [--own-totals]   市长同意后才开
  python scripts/city_facts_source.py close                                 关掉
  python scripts/city_facts_source.py fingerprints --tree <桥源码目录> [--write]  开发用：桥出新版本时登记代码指纹
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, dump_json, now_iso  # noqa: E402

TABLE_PATH = REPO_ROOT / "docs" / "city-facts-source-check.json"
APPROVAL_PATH = REPO_ROOT / "logs" / "city-facts-source-approval.json"
LOCK_PATH = REPO_ROOT / "docs" / "upstream-lock.json"
SAME, OWN_TOTAL = "same", "own_total"
REFRESH_AUDIT = ("旧体检摘要不自动刷新，不能继续使用。用同一份实际快照运行 record_metrics.py，再运行 "
                 "run_audit.py --profile full 并读回同身份新摘要。同口径已登记时沿用合法时序行。")


def table() -> dict[str, Any]:
    return json.loads(TABLE_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 开关

def approval() -> tuple[dict[str, Any] | None, str | None]:
    """(市长同意的记录, 写错在哪)。没有文件是关着，返回 (None, None)；写错也按关着算。"""
    if not APPROVAL_PATH.is_file():
        return None, None
    try:
        doc = json.loads(APPROVAL_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, f"{APPROVAL_PATH.name} 读不出：{exc}"
    why = _refused(doc.get("quote"), doc.get("date")) if isinstance(doc, dict) else "不是一组键值"
    return (None, f"{APPROVAL_PATH.name} 不算数：{why}") if why else (doc, None)


def accepted() -> set[str]:
    """此刻算数的结论。关着时一种都不算；own_total 要市长另外同意。"""
    opened = approval()[0]
    return set() if opened is None else {SAME, OWN_TOTAL} if opened.get("own_totals") is True else {SAME}


def _refused(quote: Any, day: Any) -> str:
    from consultation import _not_said  # 放在这里：读城市读数的脚本用不着会诊模块
    if why := _not_said(quote) if isinstance(quote, str) else "没有原话":
        return f"quote 要写市长原话：{why}"
    decision = quote.strip()
    denied_zh = re.match(r"^(?:我|我们)?\s*(?:不同意|不批准|不可以|拒绝|反对|禁止|"
                         r"(?:不准|不许|不允许|不能|不要|请勿|勿|别)(?:按|用|采用|使用|开启|打开|启用))", decision)
    denied_en = re.match(r"^(?:(?:I|we|please)\s+)?(?:no[,.!;:]|no$|"
                         r"(?:do not|don't|don’t|cannot|can't|can’t|must not)\s+"
                         r"(?:approve|agree|allow|authorize|enable|open|use)\b|"
                         r"(?:disapprove|oppose|reject)\b)", decision, re.IGNORECASE)
    if denied_zh or denied_en:
        return "quote 明确反对，不能作为开启授权"
    try:
        dated = date.fromisoformat(str(day)) <= date.today()
    except ValueError:
        dated = False
    return "" if dated else "date 须写 YYYY-MM-DD，且不晚于今天"


# ---------------------------------------------------------------- 结论是否有效

def fingerprint(bridge_version: str, section: str, doc: dict[str, Any] | None = None) -> str | None:
    return ((doc or table())["bridges"].get(bridge_version) or {}).get(section)


def verdicts(game_version: str, bridge_version: str, section: str) -> dict[str, dict[str, Any]]:
    """这个分区此刻有效的结论：行键 -> 结论。游戏版本不同，或桥算它的代码和核对时不同，一条都不算。"""
    doc = table()
    checked = doc["checked"]["sections"].get(section)
    if not checked or doc["checked"]["game_version"] != game_version \
            or fingerprint(bridge_version, section, doc) != checked:
        return {}
    return {key: row for key, row in doc["rows"].items() if key.split(".", 1)[0] == section}


def same_code(section: str, old_bridge: str, new_bridge: str) -> bool:
    """两个桥版本算这个分区的代码是否一样；任一版本没登记过指纹就不算一样。"""
    doc = table()
    old = fingerprint(old_bridge, section, doc)
    return old is not None and old == fingerprint(new_bridge, section, doc)


def source_tree(bridge_version: str) -> str | None:
    """上游锁里这一版桥的源码树，写进登记供事后追查；它不能证明装着的就是这一份。"""
    ports = json.loads(LOCK_PATH.read_text(encoding="utf-8"))["source_ports"].values()
    return next((p.get("candidate_source_tree") for p in ports if p.get("bridge_version") == bridge_version), None)


# ---------------------------------------------------------------- 桥代码的指纹（开发用）

# 不展开的名字：Mod 只有版本号和日志，BridgeSystem 是请求队列和取组件的入口，都不参与计算，却几乎每版都变。
_OPAQUE = {"Mod", "BridgeSystem"}
_MODIFIERS = {"public", "private", "internal", "protected", "static", "readonly", "sealed", "override", "partial"}
_TOKEN = re.compile(r'\$?@?"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])+\'|//[^\n]*|/\*.*?\*/|\w+|\s+|.', re.S)


def _tokens(text: str) -> list[str]:
    """去掉注释和空白的词列；改注释或排版不算改代码。"""
    return [t for t in _TOKEN.findall(text) if not t.isspace() and not t.startswith(("//", "/*"))]


def _members(tokens: list[str]) -> list[tuple[str, str, list[str]]]:
    """[(名字, 种类, 词列)]：RequestHandlers 按成员拆，其余类型整个算一项。种类：method、generic（泛型方法）、other。"""
    out: list[tuple[str, str, list[str]]] = []

    def split(start: int, end: int, owner: str | None) -> None:
        begin = i = start
        while i < end:
            if tokens[i] == ";":
                close = i
            elif tokens[i] == "{":
                depth, close = 1, i
                while depth:
                    close += 1
                    depth += {"{": 1, "}": -1}.get(tokens[close], 0)
                if tokens[close + 1:close + 2] == ["="] or "=" in _head(tokens[begin:i]):
                    i = close + 1  # 带初值的属性或字段，到分号才完
                    continue
            else:
                i += 1
                continue
            chunk, head = tokens[begin:close + 1], _head(tokens[begin:i])
            declared = head[:head.index("where")] if "where" in head else head  # 约束里的 struct、class 不是声明
            kind = next((k for k in ("namespace", "class", "struct", "enum", "interface") if k in declared), None)
            if kind == "namespace":
                split(i + 1, close, None)
            elif kind:
                name = head[head.index(kind) + 1]
                if owner is None and name == "RequestHandlers":
                    split(i + 1, close, name)
                else:
                    out.append((name, "other", chunk))
            elif owner and head:
                out.append((*_name(head), chunk))
            begin = i = close + 1

    split(0, len(tokens), None)
    return out


def _head(tokens: list[str]) -> list[str]:
    """声明里大括号外、参数和特性之外的部分。"""
    out, depth = [], 0
    for token in tokens:
        depth -= token in ("]", ")")
        if not depth and token not in ("[", "(", "]", ")"):
            out.append(token)
        if token == "(" and not depth:
            out.append("(")
        depth += token in ("[", "(")
    return out


def _name(head: list[str]) -> tuple[str, str]:
    """(名字, 种类)。方法名在左括号前（可能隔着泛型参数）；字段和属性名在等号或结尾前，类型里可以有元组括号。"""
    words = lambda part: [t for t in part if re.fullmatch(r"[A-Za-z_]\w*", t)]  # noqa: E731
    equal = head.index("=") if "=" in head else len(head)
    field = head[equal:equal + 1] == ["="] and head[equal + 1:equal + 2] != [">"]  # => 是表达式写法的方法或属性
    if not field and "(" in head[:equal]:
        before, kind = head[:head.index("(")], "method"
        if before and before[-1] == ">":
            kind = "generic"
            while before and before.pop() != "<":
                pass
        named = words(before)
        if named and named[-1] not in _MODIFIERS:
            return named[-1], kind
    return (words(head[:equal]) or [""])[-1], "other"


def _uses(chunk: list[str], kinds: dict[str, set[str]], extensions: dict[str, str]) -> set[str]:
    """这段代码提到的、可能是桥自己定义的名字。点号后面是别的对象的成员，只认桥自己的扩展方法；方法要像是在调用或当参数传。"""
    out = set()
    for i, token in enumerate(chunk):
        if not re.fullmatch(r"[A-Za-z_]\w*", token):
            continue
        if i and chunk[i - 1] == "." and chunk[i - 2] != "this":
            if token in extensions:
                out.add(extensions[token])
            continue
        after, kind = chunk[i + 1] if i + 1 < len(chunk) else ";", kinds.get(token, {"other"})
        if "other" not in kind and after not in ("(", ",", ")", ";") and not ("generic" in kind and after == "<"):
            continue
        out.add(token)
    return out


def tree_fingerprints(tree: Path) -> tuple[str, dict[str, str]]:
    """桥源码目录 -> (桥版本, {分区: 指纹})。

    指纹盖住读这个分区的方法，以及它直接、间接用到的 RequestHandlers 成员和桥自己的类型。总入口 GetCityFacts 只负责
    挨个调用、附上版本和帧号，不改分区里的数，不算在内；快照契约另有 schemaVersion 管着。
    """
    folder = next((p for p in (tree / "CS2MCP.Bridge", tree) if (p / "Mod.cs").is_file()), None)
    if folder is None:
        raise ValueError(f"{tree} 里没有桥源码（找不到 Mod.cs）")
    found = re.search(r'const string Version = "([^"]+)"', (folder / "Mod.cs").read_text(encoding="utf-8-sig"))
    if not found:
        raise ValueError(f"{folder / 'Mod.cs'} 里没有版本号")
    units: dict[str, list[list[str]]] = {}
    kinds: dict[str, set[str]] = {}
    extensions: dict[str, str] = {}  # 扩展方法 -> 定义它的类型
    readers: dict[str, str] = {}
    for path in sorted(folder.glob("*.cs")):
        tokens = _tokens(path.read_text(encoding="utf-8-sig"))
        for name, kind, chunk in _members(tokens):
            units.setdefault(name, []).append(chunk)
            kinds.setdefault(name, set()).add(kind)
            for i in (i for i, token in enumerate(chunk) if token == "(" and chunk[i + 1] == "this"):
                method, how = _name(chunk[max(0, i - 8):i + 1])
                if how != "other":
                    extensions[method] = name
            if re.fullmatch(r"Register\w+Facts", name):
                for i, token in enumerate(chunk):
                    if token == "AddFacts" and chunk[i + 1] == "(":
                        end = next(j for j in range(i, len(chunk)) if chunk[j] == ";")
                        readers[chunk[i + 2].strip('"')] = chunk[end - 2]
    if not readers:
        raise ValueError(f"{folder} 里没有 /city/facts 的分区")

    def digest(reader: str) -> str:
        seen, todo = set(_OPAQUE), [reader]
        while todo:
            name = todo.pop()
            if name in seen or name not in units:
                continue
            seen.add(name)
            for chunk in units[name]:
                todo += _uses(chunk, kinds, extensions)
        lines = [text for name in sorted(seen - _OPAQUE) for text in sorted(" ".join(chunk) for chunk in units[name])]
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]

    return found[1], {section: digest(reader) for section, reader in sorted(readers.items())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="/city/facts 按源码核对的结论、开关和桥代码指纹")
    sub = ap.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="看每行的结论和开关")
    show.add_argument("--section", action="append", default=[])
    on = sub.add_parser("open", help="市长同意后打开；要写原话")
    on.add_argument("--quote", required=True)
    on.add_argument("--date", required=True, help="市长说这句话的日期 YYYY-MM-DD")
    on.add_argument("--own-totals", action="store_true", help="市长还同意“合计或门槛是桥自己定的”（own_total）也算")
    sub.add_parser("close", help="关掉；靠它登记或沿用的分区立刻恢复人工核对")
    prints = sub.add_parser("fingerprints", help="算桥源码各分区的指纹")
    prints.add_argument("--tree", required=True)
    prints.add_argument("--write", action="store_true", help="写进 docs/city-facts-source-check.json")
    args = ap.parse_args(argv)
    if args.command == "show":
        doc, (opened, error) = table(), approval()
        rows = {k: {"verdict": v["verdict"], "why": v["why"]} for k, v in doc["rows"].items()
                if not args.section or k.split(".", 1)[0] in args.section}
        dump_json({"ok": True, "open": opened is not None, "accepted": sorted(accepted()), "approval": opened, "error": error,
                   "checked_game_version": doc["checked"]["game_version"], "rows": rows})
        return 0
    if args.command == "open":
        if why := _refused(args.quote, args.date):
            dump_json({"ok": False, "error": why})
            return 2
        APPROVAL_PATH.parent.mkdir(parents=True, exist_ok=True)
        APPROVAL_PATH.write_text(json.dumps({"quote": args.quote, "date": args.date, "own_totals": args.own_totals,
                                             "opened_at": now_iso()},
                                            ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        dump_json({"ok": True, "open": True, "accepted": sorted(accepted()), "file": str(APPROVAL_PATH),
                   "audit_refresh_required": True, "next": REFRESH_AUDIT})
        return 0
    if args.command == "close":
        APPROVAL_PATH.unlink(missing_ok=True)
        dump_json({"ok": True, "open": False, "audit_refresh_required": True, "next": REFRESH_AUDIT})
        return 0
    try:
        version, sections = tree_fingerprints(Path(args.tree))
    except ValueError as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    if args.write:
        doc = table()
        known = doc["bridges"].setdefault(version, sections)
        if known != sections:
            changed = sorted(n for n in {*known, *sections} if known.get(n) != sections.get(n))
            dump_json({"ok": False, "error": f"{version} 已经登记过，这份源码的 {'、'.join(changed)} 和登记的不同。"
                                             "代码变了就要换桥版本号，同一版本号的指纹不改写"})
            return 2
        TABLE_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    dump_json({"ok": True, "bridge_version": version, "sections": sections, "written": args.write})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
