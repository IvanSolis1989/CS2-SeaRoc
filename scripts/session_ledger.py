#!/usr/bin/env python3
"""session_ledger.py — 20 席固定子 Agent 会话账本（logs/agent-sessions.json）轻量管理。

追踪 session_id、turn_count 与状态：
  turn_count < 12  -> ACTIVE
  12 <= turn_count < 15 -> RETIRE_RECOMMENDED
  turn_count >= 15 -> MUST_RETIRE（15 轮硬上限）

身份契约（写操作）：
  所有 record 必须显式 --save-id；demo 需显式 --synthetic=true + --save-id；
  正式 live（非 synthetic）写入还需显式 --confirm-live 确认，否则 fail closed。
  账本持久化 save_id/run_id/synthetic；空模板身份仅用于 init/未绑定状态。
  已绑定 save_id/synthetic 的账本切换身份须显式 --reset（清空旧会话状态后再绑定），
  默认拒绝并保持文件不变。list/check 等只读命令无需身份。

用法:
  python scripts/session_ledger.py init
  python scripts/session_ledger.py list
  python scripts/session_ledger.py check
  python scripts/session_ledger.py record --agent road-network-agent --session-id ses_x --increment \
      --save-id <id> --run-id <id> --synthetic=true
  python scripts/session_ledger.py record --agent builder-ops --session-id ses_y --turn-count 12 \
      --save-id <id> --run-id <id> --confirm-live
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (REPO_ROOT, bind_identity, clean_id, dump_json, identity_of, load_json,  # noqa: E402
                     normalize_write_identity, now_iso)
import source_contract as sc  # noqa: E402

DEFAULT = str(REPO_ROOT / "logs" / "agent-sessions.json")
PLANNERS = ["road-network-agent", "transit-rail-agent", "active-parking-agent", "freight-logistics-agent",
            "landuse-housing-agent", "economy-fiscal-agent", "utilities-grid-agent", "public-services-agent",
            "eco-resilience-agent", "urban-design-perf-agent", "industry-resources-agent", "tourism-leisure-agent",
            "public-safety-agent", "aviation-maritime-agent", "traffic-control-agent"]
WORKERS = ["snapshot-analyst", "builder-ops", "carto-visual-inspector", "redteam-auditor", "plan-reviewer"]
ALL_AGENTS = PLANNERS + WORKERS
RETIRE_RECOMMENDED_TURNS = 12
HARD_MAX_TURNS = 15


def _new_run_id(prefix: str = "session") -> str:
    return f"{prefix}-{now_iso()}"


def derive_status(turns: int) -> str:
    if turns >= HARD_MAX_TURNS:
        return "MUST_RETIRE"
    if turns >= RETIRE_RECOMMENDED_TURNS:
        return "RETIRE_RECOMMENDED"
    return "ACTIVE"


def _agent_template() -> dict:
    agents = {}
    for n in ALL_AGENTS:
        agents[n] = {"role": "planner" if n in PLANNERS else "worker",
                     "book": f"{PLANNERS.index(n)+1:02d}" if n in PLANNERS else "runtime",
                     "session_id": None, "turn_count": 0, "status": "IDLE", "updated_at": None}
    return agents


def template() -> dict:
    """Empty, unbound template: null identity is only legal for init/unbound state."""
    return {"schema_version": 2,
            "city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None,
            "identity": {"city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None},
            "policy": {"retire_recommended_turns": RETIRE_RECOMMENDED_TURNS,
                       "hard_max_turns": HARD_MAX_TURNS,
                       "status_rule": "ACTIVE<12; RETIRE_RECOMMENDED 12-14; MUST_RETIRE >=15"},
            "updated_at": None, "agents": _agent_template()}


def _load(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        return template()
    data = load_json(str(p))
    if not isinstance(data, dict):
        data = template()
    data.setdefault("agents", {})
    for n in ALL_AGENTS:
        data["agents"].setdefault(n, dict(template()["agents"][n]))
    data.setdefault("schema_version", 2)
    return data


def _sessions_have_state(data: dict) -> bool:
    for rec in (data.get("agents") or {}).values():
        if not isinstance(rec, dict):
            return True
        if clean_id(rec.get("session_id")):
            return True
        try:
            if int(rec.get("turn_count", 0) or 0) != 0:
                return True
        except (TypeError, ValueError):
            return True
        if str(rec.get("status", "IDLE") or "IDLE").upper() != "IDLE":
            return True
        if rec.get("updated_at") not in (None, ""):
            return True
    return False


def _clear_sessions(data: dict) -> None:
    data["agents"] = _agent_template()
    data["updated_at"] = None


def _prepare_write_identity(data: dict, *, save_id=None, run_id=None, synthetic=None,
                            confirm_live=False, reset: bool = False,
                            revision=None, accept_revision: bool = False) -> dict:
    ident = normalize_write_identity(save_id, run_id, synthetic, confirm_live)
    sid = ident["save_id"]
    syn = ident["synthetic"]
    rid_in = ident["run_id"]
    rev_in = clean_id(revision)
    cur = identity_of(data)
    ex_sid, ex_syn, ex_run, ex_rev = cur.get("save_id"), cur.get("synthetic"), cur.get("run_id"), cur.get("revision")
    if reset:
        _clear_sessions(data)
        eff_run = rid_in or _new_run_id("session-reset")
        eff_rev = rev_in
        bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
        return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": True}
    if ex_sid is None and ex_syn is None:
        if _sessions_have_state(data):
            raise ValueError("IDENTITY_UNBOUND_STATE: 会话账本未绑定身份但已有会话状态；请 init 或显式 --reset 后绑定新身份。")
        eff_run = rid_in or ex_run or _new_run_id("session")
        eff_rev = rev_in or ex_rev
        bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
        return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": False}
    if ex_sid is None or ex_syn is None:
        raise ValueError("IDENTITY_INVALID: 现有会话账本身份字段不完整；请 init 或显式 --reset。")
    if ex_sid != sid or ex_syn != syn:
        raise ValueError(
            f"IDENTITY_MISMATCH: 会话账本绑定 save_id={ex_sid!r} synthetic={ex_syn}，"
            f"与写入请求 save_id={sid!r} synthetic={syn} 不一致；切换身份须显式 --reset 清空旧会话状态。")
    eff_rev = ex_rev
    if rev_in is not None:
        if ex_rev is not None and ex_rev != rev_in and not accept_revision:
            raise ValueError(
                f"REVISION_MISMATCH: 会话账本 revision={ex_rev!r} 与请求 revision={rev_in!r} 不一致；"
                "同 save 新 revision 不得静默接力旧会话状态，请显式 --reset（清空旧会话）或 --accept-revision。")
        eff_rev = rev_in
    eff_run = rid_in or ex_run or _new_run_id("session")
    bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
    return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": False}


def record(data: dict, agent: str, session_id: str | None = None, turn_count: int | None = None,
           increment: bool = False, *, save_id: str | None = None, run_id: str | None = None,
           synthetic: bool | str | None = None, confirm_live: bool | str | None = False,
           reset: bool = False, revision: str | None = None,
           accept_revision: bool = False) -> dict:
    if agent not in ALL_AGENTS:
        raise ValueError(f"unknown agent '{agent}'; expected one of {ALL_AGENTS}")
    if turn_count is not None and turn_count < 0:
        raise ValueError("turn_count must be >= 0")
    ident = _prepare_write_identity(data, save_id=save_id, run_id=run_id, synthetic=synthetic,
                                    confirm_live=confirm_live, reset=reset,
                                    revision=revision, accept_revision=accept_revision)
    rec = data["agents"].setdefault(agent, {"role": "planner" if agent in PLANNERS else "worker",
                                            "book": f"{PLANNERS.index(agent)+1:02d}" if agent in PLANNERS else "runtime",
                                            "session_id": None, "turn_count": 0, "status": "IDLE", "updated_at": None})
    if session_id is not None:
        rec["session_id"] = session_id
    if turn_count is not None:
        rec["turn_count"] = int(turn_count)
    elif increment:
        rec["turn_count"] = int(rec.get("turn_count", 0)) + 1
    else:
        rec["turn_count"] = int(rec.get("turn_count", 0))
    rec["status"] = derive_status(rec["turn_count"])
    rec["updated_at"] = now_iso()
    rec["save_id"] = ident["save_id"]
    rec["run_id"] = ident["run_id"]
    rec["synthetic"] = ident["synthetic"]
    rec["revision"] = ident["revision"]
    data["updated_at"] = rec["updated_at"]
    return rec


def summarise(data: dict) -> dict:
    agents = data.get("agents", {})
    counts: dict[str, int] = {}
    for r in agents.values():
        if not isinstance(r, dict):
            continue
        st = r.get("status", "IDLE")
        counts[st] = counts.get(st, 0) + 1
    ident = identity_of(data)
    return {"ok": True, "agent_count": len(agents), "counts": counts,
            "identity": ident, "save_id": ident.get("save_id"),
            "run_id": ident.get("run_id"), "synthetic": ident.get("synthetic"),
            "revision": ident.get("revision"),
            "retire_recommended": sorted(n for n, r in agents.items() if isinstance(r, dict) and r.get("status") == "RETIRE_RECOMMENDED"),
            "must_retire": sorted(n for n, r in agents.items() if isinstance(r, dict) and r.get("status") == "MUST_RETIRE"),
            "agents": {n: {"session_id": r.get("session_id"), "turn_count": r.get("turn_count", 0),
                           "status": r.get("status", "IDLE"), "updated_at": r.get("updated_at")}
                       for n, r in agents.items() if isinstance(r, dict)}}


def _add_identity_args(parser: argparse.ArgumentParser, *, sub: bool = False) -> None:
    default = argparse.SUPPRESS if sub else None
    parser.add_argument("--save-id", dest="save_id", default=default,
                        help="存档唯一 ID（写操作必填；demo 需同时 --synthetic=true）")
    parser.add_argument("--run-id", dest="run_id", default=default, help="运行 ID（写入并持久化）")
    parser.add_argument("--revision", dest="revision", default=default,
                        help="存档 revision（持久化；同 save 新 revision 需显式 --reset 或 --accept-revision）")
    parser.add_argument("--synthetic", dest="synthetic", nargs="?", const="true", default=default,
                        help="显式 synthetic=true 表示离线 demo；默认非 synthetic live")
    parser.add_argument("--confirm-live", "--confirm", "--confirmed", "--live-confirmed",
                        dest="confirm_live", nargs="?", const="true", default=default,
                        help="非 synthetic 正式写入必须显式确认")
    if sub:
        parser.add_argument("--reset", dest="reset", action="store_true", default=argparse.SUPPRESS,
                            help="显式清空旧会话状态并切换到新身份")
        parser.add_argument("--accept-revision", dest="accept_revision", action="store_true",
                            default=argparse.SUPPRESS, help="显式接受同 save 新 revision（不自动猜测）")
    else:
        parser.add_argument("--reset", dest="reset", action="store_true", default=False)
        parser.add_argument("--accept-revision", dest="accept_revision", action="store_true", default=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="20 席固定子 Agent 会话账本（轮数/状态；≥12 RETIRE_RECOMMENDED，硬上限 15）")
    ap.add_argument("--file", default=DEFAULT)
    ap.add_argument("--out", "-o", default=None)
    _add_identity_args(ap, sub=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init")
    p_list = sub.add_parser("list")
    p_check = sub.add_parser("check")
    r = sub.add_parser("record")
    _add_identity_args(p_init, sub=True)
    _add_identity_args(p_list, sub=True)
    _add_identity_args(p_check, sub=True)
    _add_identity_args(r, sub=True)
    r.add_argument("--agent", required=True)
    r.add_argument("--session-id", default=None)
    r.add_argument("--turn-count", type=int, default=None)
    r.add_argument("--increment", action="store_true")
    args = ap.parse_args(argv)
    p = Path(args.file)

    if args.cmd == "init":
        identity_requested = (args.save_id is not None or args.run_id is not None
                              or args.synthetic is not None or args.confirm_live is not None
                              or getattr(args, "revision", None) is not None)
        if identity_requested:
            try:
                ident = normalize_write_identity(args.save_id, args.run_id, args.synthetic, args.confirm_live)
            except ValueError as exc:
                dump_json({"ok": False, "error": str(exc), "code": str(exc).split(":", 1)[0]}, args.out)
                return 2
            data = template()
            eff_run = ident["run_id"] or _new_run_id("session-init")
            eff_rev = clean_id(getattr(args, "revision", None))
            bind_identity(data, save_id=ident["save_id"], run_id=eff_run, synthetic=ident["synthetic"],
                          revision=eff_rev)
        else:
            data = template()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        dump_json({"ok": True, "file": str(p), "agent_count": len(ALL_AGENTS), "initialized": True,
                   "identity": data.get("identity"), "save_id": data.get("save_id"),
                   "run_id": data.get("run_id"), "synthetic": data.get("synthetic"),
                   "revision": data.get("revision")}, args.out)
        return 0

    data = _load(args.file)
    if args.cmd in ("list", "check") and getattr(args, "revision", None) is not None:
        req_rev = clean_id(getattr(args, "revision", None))
        cur_ident = identity_of(data)
        cur_rev = clean_id(cur_ident.get("revision"))
        if cur_rev != req_rev and not bool(getattr(args, "accept_revision", False)):
            dump_json({"ok": False, "code": "REVISION_MISMATCH",
                       "error": f"REVISION_MISMATCH: 会话账本 revision={cur_rev!r} 与请求 revision={req_rev!r} 不一致；"
                                "同 save 新 revision 旧会话状态拒绝接力（写入需显式 --reset 或 --accept-revision）。",
                       "identity": cur_ident, "revision": cur_rev}, args.out)
            return 2
    if args.cmd == "list":
        dump_json(summarise(data), args.out)
        return 0
    if args.cmd == "check":
        res = summarise(data)
        res["policy"] = {"retire_recommended_turns": RETIRE_RECOMMENDED_TURNS, "hard_max_turns": HARD_MAX_TURNS}
        res["ok"] = True
        dump_json(res, args.out)
        return 0
    try:
        rec = record(data, args.agent, session_id=args.session_id, turn_count=args.turn_count,
                     increment=args.increment, save_id=args.save_id, run_id=args.run_id,
                     synthetic=args.synthetic, confirm_live=args.confirm_live, reset=args.reset,
                     revision=getattr(args, "revision", None),
                     accept_revision=bool(getattr(args, "accept_revision", False)))
    except ValueError as exc:
        dump_json({"ok": False, "error": str(exc), "code": str(exc).split(":", 1)[0]}, args.out)
        return 2
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out = {"ok": True, "file": str(p), "agent": args.agent, **rec,
           "identity": data.get("identity"), "save_id": data.get("save_id"),
           "run_id": data.get("run_id"), "synthetic": data.get("synthetic"),
           "revision": data.get("revision")}
    dump_json(out, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
