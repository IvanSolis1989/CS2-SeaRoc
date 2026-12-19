#!/usr/bin/env python3
"""kb_query.py — 单次精准查询 cities2-kb（Cities2-MCP）百科/wiki，输出精简 JSON。

用法：
  python scripts/kb_query.py --query "low voltage cable capacity" --limit 3
  python scripts/kb_query.py --entry lowvoltagecable
  python scripts/kb_query.py --status
  python scripts/kb_query.py --wiki "zoning" --limit 3
  python scripts/kb_query.py --game-dir "<CS2_GAME_DIR>" --status
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

# Machine-specific game path must come from the environment or --game-dir;
# never hard-code a local user's Steam library path in a public repository.
GAME_DIR = os.environ.get("CITIES2_GAME_DIR", "")


class KBClient:
    def __init__(self, game_dir: str = GAME_DIR, timeout: float = 90.0) -> None:
        self.timeout = timeout
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "cities2_mcp.mcp_server", "--game-dir", game_dir],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        )
        self._id = 0
        self._request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "cs2-searoc-kb", "version": "1.0"}})
        self._notify("notifications/initialized", {})

    def _notify(self, method: str, params: dict) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()

    def _readline(self, timeout: float | None = None) -> str:
        box: list[str] = []
        th = threading.Thread(target=lambda: box.append(self.proc.stdout.readline()), daemon=True)
        th.start()
        th.join(timeout or self.timeout)
        return box[0] if box else ""

    def _request(self, method: str, params: dict) -> dict:
        self._id += 1
        rid = self._id
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()
        for _ in range(12):
            line = self._readline()
            if not line:
                raise TimeoutError("cities2-kb timeout")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == rid:
                return msg
        raise RuntimeError("no matching JSON-RPC response")

    def call(self, name: str, arguments: dict) -> dict:
        msg = self._request("tools/call", {"name": name, "arguments": arguments})
        if "error" in msg:
            return {"error": msg["error"]}
        res = msg.get("result", {})
        content = res.get("content") or []
        text = content[0].get("text", "") if content else ""
        try:
            return json.loads(text)
        except Exception:
            return {"text": text}

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        time.sleep(0.2)
        self.proc.terminate()


def _clip(obj: dict, limit: int = 3, snip: int = 320) -> dict:
    if "results" in obj and isinstance(obj["results"], list):
        res = obj["results"][:limit]
        obj = dict(obj)
        obj["results"] = [{k: (v[:snip] if isinstance(v, str) else v) for k, v in r.items() if k != "metadata"} for r in res]
    return obj


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="cities2-kb 单次精准查询（百科/wiki/状态），精简 JSON 输出")
    ap.add_argument("--query", default=None, help="搜索本机游戏百科 Local game encyclopedia")
    ap.add_argument("--entry", default=None, help="读取指定百科 entry_id 全文摘要")
    ap.add_argument("--wiki", default=None, help="搜索内置 wiki 语料（search 工具）")
    ap.add_argument("--status", action="store_true", help="输出 source_status（wiki/research/encyclopedia 可用性）")
    ap.add_argument("--limit", type=int, default=3, help="搜索返回条数（默认 3）")
    ap.add_argument("--max-chars", type=int, default=1400, help="单条文本最大字符（默认 1400）")
    ap.add_argument("--game-dir", default=GAME_DIR, help="游戏安装目录（默认读取环境变量 CITIES2_GAME_DIR；未设置则必须显式传入）")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    args = ap.parse_args(argv)
    if not args.game_dir:
        ap.error("缺少游戏目录：请设置环境变量 CITIES2_GAME_DIR 或显式传 --game-dir")
    if not any([args.query, args.entry, args.wiki, args.status]):
        ap.error("至少给 --query / --entry / --wiki / --status 之一")
    client = KBClient(args.game_dir)
    try:
        if args.status:
            out = client.call("source_status", {})
        elif args.query:
            out = _clip(client.call("search_encyclopedia", {"query": args.query, "limit": args.limit}), args.limit)
        elif args.entry:
            out = client.call("get_encyclopedia_entry", {"entry_id": args.entry})
        else:
            out = _clip(client.call("search", {"query": args.wiki, "limit": args.limit}), args.limit)
    finally:
        client.close()
    if isinstance(out, dict):
        if "text" in out and isinstance(out["text"], str) and args.entry:
            out = {"entry_id": args.entry, "text": out["text"][: args.max_chars]}
        for r in out.get("results", []) if isinstance(out.get("results"), list) else []:
            for k, v in list(r.items()):
                if isinstance(v, str) and len(v) > args.max_chars:
                    r[k] = v[: args.max_chars] + "…"
    text = json.dumps(out, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
