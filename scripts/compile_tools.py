#!/usr/bin/env python3
"""compile_tools.py — 编工单实际用到哪几个脚本，和它们合起来的指纹。

工单记下这个指纹（tool_sha256），换方案版本时才知道旧工单是不是同一套程序编的（plan_executor.py refresh）。
不取全部脚本：改一个出图或体检脚本，不该让工单作废。

取法：从编单的入口函数出发，逐个看函数体里提到的名字，顺着本模块的定义、import 和“模块.名字”找下去，走到的脚本都算用到。
函数里面才写的 import 也跟。把整个模块当参数传，或看不出取它哪一样时，那个模块全算。所以只会多取，不会少取；
tests/test_compile_tools.py 另用真编一次时实际执行到的脚本核对。
"""
from __future__ import annotations

import ast
import functools
import hashlib
from pathlib import Path
from typing import Any, NamedTuple

HERE = Path(__file__).resolve().parent
ENTRY = ("plan_executor", ("checked_plan", "_Batch"))


class _Script(NamedTuple):
    defs: dict[str, list[ast.AST]]       # 顶层名字 → 定义它的语句
    modules: dict[str, str]              # 名字 → 它代表的本目录脚本
    borrowed: dict[str, tuple[str, str]]  # from X import Y：名字 → (脚本, 原名)
    loose: list[ast.AST]                 # 顶层直接执行的语句


@functools.lru_cache(maxsize=None)
def _read(name: str) -> _Script:
    tree = ast.parse((HERE / f"{name}.py").read_text(encoding="utf-8"))
    found = _Script({}, {}, {}, [])
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.modules.update({(a.asname or a.name): a.name for a in node.names if (HERE / f"{a.name}.py").is_file()})
        elif isinstance(node, ast.ImportFrom) and node.module and (HERE / f"{node.module}.py").is_file():
            found.borrowed.update({(a.asname or a.name): (node.module, a.name) for a in node.names})
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)]
        else:
            names = []
        for name_ in names:
            found.defs.setdefault(name_, []).append(node)
        # if __name__ == "__main__" 那一段编单时不执行
        if not names and not isinstance(node, (ast.Import, ast.ImportFrom)) and "__main__" not in ast.dump(node):
            found.loose.append(node)
    return found


@functools.lru_cache(maxsize=1)
def used() -> tuple[str, ...]:
    """编单会用到的脚本名。"""
    seen: set[tuple[str, str]] = set()
    queue = [(ENTRY[0], name) for name in ENTRY[1]]

    def everything(module: str) -> list[tuple[str, str]]:
        return [(module, name) for name in _read(module).defs]

    def mentions(module: str, node: ast.AST) -> None:
        script, whole = _read(module), set()
        for part in ast.walk(node):
            if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name) and part.value.id in script.modules:
                queue.append((script.modules[part.value.id], part.attr))
                whole.add(id(part.value))
        for part in ast.walk(node):
            if isinstance(part, ast.Name):
                if part.id in script.modules and id(part) not in whole:
                    queue.extend(everything(script.modules[part.id]))
                elif part.id in script.borrowed:
                    queue.append(script.borrowed[part.id])
                if part.id in script.defs:
                    queue.append((module, part.id))

    while queue:
        module, name = queue.pop()
        if (module, name) in seen:
            continue
        seen.add((module, name))
        if (module, "") not in seen:  # 头一次走到这个脚本：顶层直接执行的语句都算
            seen.add((module, ""))
            for node in _read(module).loose:
                mentions(module, node)
        script = _read(module)
        for node in script.defs.get(name, []):
            mentions(module, node)
        if name not in script.defs:  # 别处借来的名字接着往下找
            if name in script.borrowed:
                queue.append(script.borrowed[name])
            elif name in script.modules:
                queue.extend(everything(script.modules[name]))
    return tuple(sorted({module for module, _ in seen}))


@functools.lru_cache(maxsize=1)
def sha256() -> str:
    """这些脚本内容的合并指纹。换行符不计。"""
    total: Any = hashlib.sha256()
    for name in used():
        text = (HERE / f"{name}.py").read_bytes().replace(b"\r\n", b"\n")
        total.update(f"{name}:{hashlib.sha256(text).hexdigest()}\n".encode())
    return total.hexdigest()
