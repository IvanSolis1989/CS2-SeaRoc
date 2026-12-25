#!/usr/bin/env python3
"""prefab_info.py — 从桥取预制件资料原文，直接存成总规 prefabs 字段要的格式。只读，供 snapshot-analyst 用。

用法：
  python scripts/prefab_info.py --plan logs/plans/X.json --out logs/snapshot/prefabs-X.json   # 方案写到、prefabs 里还没有的
  python scripts/prefab_info.py --names CargoHarbor01 InternationalAirport01 --out logs/snapshot/prefabs-ports.json
原文由程序存盘，不经模型转抄，也不用写进命令行。out 已存在时并入，同名的换成这次读到的。查不到的列在 not_found，不编数字。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import capture_snapshot  # noqa: E402
from _common import dump_json, load_json  # noqa: E402

FIELDS = ("prefab", "variant")  # 总规里写预制件名的字段


def named(node: Any) -> Iterator[str]:
    """方案各处写到的预制件名；prefabs 本身是资料，不算。"""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in FIELDS and isinstance(value, str) and value:
                yield value
            elif key != "prefabs":
                yield from named(value)
    elif isinstance(node, list):
        for item in node:
            yield from named(item)


def collect(names: list[str], fetch: Callable[..., dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """（预制件名 → 原文，桥里查不到的）。"""
    found: dict[str, Any] = {}
    missing = []
    for name in names:
        info = fetch("/prefabs/info", {"name": name})
        if str(info.get("name")).casefold() == name.casefold():
            found[name] = info
        else:
            missing.append(name)
    return found, missing


def main(argv: list[str] | None = None, fetch: Callable[..., dict[str, Any]] = capture_snapshot.guarded_fetch) -> int:
    parser = argparse.ArgumentParser(description="取预制件资料原文并存盘", allow_abbrev=False)
    parser.add_argument("--plan", help="总规 JSON：取它写到、prefabs 里还没有的")
    parser.add_argument("--names", nargs="+", default=[], help="另外要取的预制件名")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    try:
        wanted = list(args.names)
        if args.plan:
            plan = load_json(args.plan)
            wanted += [name for name in named(plan) if name not in (plan.get("prefabs") or {})]
        kept = load_json(str(out)) if out.is_file() else {}
        found, missing = collect(list(dict.fromkeys(wanted)), fetch)
    except (bridge_guard.BridgeGuardError, capture_snapshot.CaptureError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    if found:
        dump_json({**kept, **found}, str(out))
    print(json.dumps({"ok": not missing, "saved": sorted(found), "not_found": missing, "out": str(out) if found else None,
                      "message": "" if wanted else "方案写到的预制件，prefabs 里都有了"}, ensure_ascii=False))
    return 0 if not missing else 2


if __name__ == "__main__":
    raise SystemExit(main())
