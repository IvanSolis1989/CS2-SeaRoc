#!/usr/bin/env python3
"""spatial_registry.py — 控规空间注册表（logs/spatial-registry.json）CLI + Z 轴标高分层红线。

用法:
  --file logs/spatial-registry.json init | list | layers
  add-anchor NAME X Z [NOTE] --z-layer +20m|+10m|0m|-10m|-20m|-30m
  add-corridor NAME X0 Z0 X1 Z1 [PURPOSE] --z-layer ...
  add-district ID X0 Z0 X1 Z1 [ROLE] --z-layer ...
  check X Z [--z-layer ...]

身份契约（写操作）：
  add-anchor / add-corridor / add-district 必须显式 --save-id；demo 需
  --synthetic=true + --save-id；正式 live（非 synthetic）还需显式 --confirm-live。
  注册表持久化 save_id/run_id/synthetic；空模板身份仅用于 init/未绑定状态。
  已绑定 save_id/synthetic 的注册表切换身份须显式 --reset（清空旧 anchors/districts/
  corridors 后绑定），默认拒绝并保持文件不变。list/layers/check 只读兼容，无需身份。

Z 轴红线（docs/manual/01、02、03）：
  +20m / +10m : 跨水桥与高架
  0m          : 地面超街区 / 轻轨
  -10m        : 地下连廊 / 车行环道
  -20m        : 常规地铁
  -30m        : 快轨与货运隧道
其他脚本/主控以语义锚点沟通；find_buildable_zone.py 只剔除输入里显式给出的走廊，不读本文件。"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (bind_identity, clean_id, dump_json, identity_of, load_json, normalize_write_identity,  # noqa: E402
                     now_iso, r1)
DEFAULT = "logs/spatial-registry.json"
Z_LAYERS = {
    "+20m": {"label": "跨水桥与高架（主跨/高架主线）", "use": "跨水桥、高架快速路/主干路、立体交叉上层"},
    "+10m": {"label": "跨水桥与高架（引桥/匝道）", "use": "跨水桥引桥、高架匝道、轻量立体连廊"},
    "0m": {"label": "地面超街区/轻轨", "use": "地面道路、超级街区、地面轻轨/有轨电车"},
    "-10m": {"label": "地下连廊/车行环道", "use": "地下人行连廊、车行下穿环道、地下停车联络"},
    "-20m": {"label": "常规地铁", "use": "常规地铁区间与地下站厅"},
    "-30m": {"label": "快轨与货运隧道", "use": "快轨/城际、货运铁路隧道、深层市政干线"},
}
_Z_ALIASES = {"20": "+20m", "+20": "+20m", "20m": "+20m", "+20m": "+20m", "10": "+10m", "+10": "+10m", "10m": "+10m",
              "+10m": "+10m", "0": "0m", "0m": "0m", "-10": "-10m", "-10m": "-10m", "-20": "-20m", "-20m": "-20m",
              "-30": "-30m", "-30m": "-30m"}


def _new_run_id(prefix: str = "spatial") -> str:
    return f"{prefix}-{now_iso()}"


def normalize_z_layer(value: str | None) -> str | None:
    if value is None:
        return None
    key = str(value).strip().lower().replace(" ", "")
    return _Z_ALIASES.get(key)


def empty() -> dict:
    return {"schema_version": 2,
            "city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None,
            "identity": {"city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None},
            "anchors": {}, "districts": [], "reserved_corridors": [], "z_layer_redlines": dict(Z_LAYERS)}


def load(p) -> dict:
    p = Path(p)
    if p.is_file():
        data = load_json(str(p))
        if not isinstance(data, dict):
            data = empty()
        data.setdefault("anchors", {})
        data.setdefault("districts", [])
        data.setdefault("reserved_corridors", [])
        data.setdefault("z_layer_redlines", Z_LAYERS)
        return data
    return empty()


def _registry_has_state(data: dict) -> bool:
    return bool(data.get("anchors")) or bool(data.get("districts")) or bool(data.get("reserved_corridors"))


def _clear_registry(data: dict) -> None:
    data["anchors"] = {}
    data["districts"] = []
    data["reserved_corridors"] = []


def _prepare_write_identity(data: dict, *, save_id=None, run_id=None, synthetic=None,
                            confirm_live=False, reset: bool = False,
                            revision=None, accept_revision: bool = False) -> dict:
    ident = normalize_write_identity(save_id, run_id, synthetic, confirm_live)
    sid, syn, rid_in = ident["save_id"], ident["synthetic"], ident["run_id"]
    rev_in = clean_id(revision)
    cur = identity_of(data)
    ex_sid, ex_syn, ex_run, ex_rev = cur.get("save_id"), cur.get("synthetic"), cur.get("run_id"), cur.get("revision")
    if reset:
        _clear_registry(data)
        eff_run = rid_in or _new_run_id("spatial-reset")
        eff_rev = rev_in
        bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
        return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": True}
    if ex_sid is None and ex_syn is None:
        if _registry_has_state(data):
            raise ValueError("IDENTITY_UNBOUND_STATE: 空间注册表未绑定身份但已有 anchors/corridors/districts；"
                             "请 init 或显式 --reset 后绑定新身份。")
        eff_run = rid_in or ex_run or _new_run_id("spatial")
        eff_rev = rev_in or ex_rev
        bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
        return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": False}
    if ex_sid is None or ex_syn is None:
        raise ValueError("IDENTITY_INVALID: 现有空间注册表身份字段不完整；请 init 或显式 --reset。")
    if ex_sid != sid or ex_syn != syn:
        raise ValueError(
            f"IDENTITY_MISMATCH: 空间注册表绑定 save_id={ex_sid!r} synthetic={ex_syn}，"
            f"与写入请求 save_id={sid!r} synthetic={syn} 不一致；切换身份须显式 --reset 清空旧注册表状态。")
    eff_rev = ex_rev
    if rev_in is not None:
        if ex_rev is not None and ex_rev != rev_in and not accept_revision:
            raise ValueError(
                f"REVISION_MISMATCH: 空间注册表 revision={ex_rev!r} 与请求 revision={rev_in!r} 不一致；"
                "同 save 新 revision 不得静默接力旧空间状态，请显式 --reset（清空旧状态）或 --accept-revision。")
        eff_rev = rev_in
    eff_run = rid_in or ex_run or _new_run_id("spatial")
    bind_identity(data, save_id=sid, run_id=eff_run, synthetic=syn, revision=eff_rev)
    return {"save_id": sid, "run_id": eff_run, "synthetic": syn, "revision": eff_rev, "reset": False}


def in_rect(pt, r):
    x0, z0, x1, z1 = r[:4]
    return min(x0, x1) <= pt[0] <= max(x0, x1) and min(z0, z1) <= pt[1] <= max(z0, z1)


def _add_identity_args(parser: argparse.ArgumentParser, *, sub: bool = False, allow_reset: bool = False) -> None:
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
        parser.add_argument("--accept-revision", dest="accept_revision", action="store_true",
                            default=argparse.SUPPRESS, help="显式接受同 save 新 revision（不自动猜测）")
    else:
        parser.add_argument("--accept-revision", dest="accept_revision", action="store_true", default=False)
    if allow_reset:
        if sub:
            parser.add_argument("--reset", dest="reset", action="store_true", default=argparse.SUPPRESS,
                                help="显式清空旧 anchors/districts/corridors 并切换身份")
        else:
            parser.add_argument("--reset", dest="reset", action="store_true", default=False,
                                help="显式清空旧 anchors/districts/corridors 并切换身份")


def main(argv=None):
    ap = argparse.ArgumentParser(description="控规空间注册表：anchors / districts / reserved_corridors + Z 轴标高红线")
    ap.add_argument("--file", default=DEFAULT)
    ap.add_argument("--out", "-o", default=None)
    _add_identity_args(ap, sub=False, allow_reset=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init")
    p_list = sub.add_parser("list")
    p_layers = sub.add_parser("layers")
    a = sub.add_parser("add-anchor")
    a.add_argument("name"); a.add_argument("x", type=float); a.add_argument("z", type=float)
    a.add_argument("note", nargs="?", default=""); a.add_argument("--z-layer", default=None)
    c = sub.add_parser("add-corridor")
    c.add_argument("name"); c.add_argument("x0", type=float); c.add_argument("z0", type=float)
    c.add_argument("x1", type=float); c.add_argument("z1", type=float)
    c.add_argument("purpose", nargs="?", default="reserved"); c.add_argument("--z-layer", default=None)
    d = sub.add_parser("add-district")
    d.add_argument("id"); d.add_argument("x0", type=float); d.add_argument("z0", type=float)
    d.add_argument("x1", type=float); d.add_argument("z1", type=float)
    d.add_argument("role", nargs="?", default=""); d.add_argument("--z-layer", default=None)
    k = sub.add_parser("check")
    k.add_argument("x", type=float); k.add_argument("z", type=float); k.add_argument("--z-layer", default=None)
    _add_identity_args(p_init, sub=True, allow_reset=True)
    for _p in (p_list, p_layers, k):
        _add_identity_args(_p, sub=True, allow_reset=False)
    for _p in (a, c, d):
        _add_identity_args(_p, sub=True, allow_reset=True)
    args = ap.parse_args(argv)
    data = load(args.file)
    zl = normalize_z_layer(getattr(args, "z_layer", None))
    if getattr(args, "z_layer", None) is not None and zl is None:
        dump_json({"ok": False, "error": f"unknown z_layer '{args.z_layer}'; allowed {sorted(Z_LAYERS)}"}, args.out)
        return 2
    write_ops = {"add-anchor", "add-corridor", "add-district"}
    if args.cmd in write_ops and zl is None:
        dump_json({"ok": False, "code": "Z_LAYER_REQUIRED",
                   "error": "Z_LAYER_REQUIRED: 登记须显式给出 --z-layer，地面要素填 0m；"
                            f"可选 {sorted(Z_LAYERS)}"}, args.out)
        return 2
    if args.cmd in ("layers", "list", "check") and getattr(args, "revision", None) is not None:
        req_rev = clean_id(getattr(args, "revision", None))
        cur_ident = identity_of(data)
        cur_rev = clean_id(cur_ident.get("revision"))
        if cur_rev != req_rev and not bool(getattr(args, "accept_revision", False)):
            dump_json({"ok": False, "code": "REVISION_MISMATCH",
                       "error": f"REVISION_MISMATCH: 空间注册表 revision={cur_rev!r} 与请求 revision={req_rev!r} 不一致；"
                                "同 save 新 revision 旧空间状态拒绝接力（写入需显式 --reset 或 --accept-revision）。",
                       "identity": cur_ident, "revision": cur_rev}, args.out)
            return 2
    if args.cmd == "init":
        identity_requested = (args.save_id is not None or args.run_id is not None
                              or args.synthetic is not None or args.confirm_live is not None
                              or getattr(args, "revision", None) is not None)
        data = empty()
        if identity_requested:
            try:
                ident = normalize_write_identity(args.save_id, args.run_id, args.synthetic, args.confirm_live)
            except ValueError as exc:
                dump_json({"ok": False, "error": str(exc), "code": str(exc).split(":", 1)[0]}, args.out)
                return 2
            eff_run = ident["run_id"] or _new_run_id("spatial-init")
            eff_rev = clean_id(getattr(args, "revision", None))
            bind_identity(data, save_id=ident["save_id"], run_id=eff_run, synthetic=ident["synthetic"],
                          revision=eff_rev)
        res = {"ok": True, "file": args.file, "initialized": True, "z_layers": sorted(Z_LAYERS),
               "identity": data.get("identity"), "save_id": data.get("save_id"),
               "run_id": data.get("run_id"), "synthetic": data.get("synthetic"),
               "revision": data.get("revision")}
    elif args.cmd == "layers":
        ident = identity_of(data)
        res = {"ok": True, "z_layer_redlines": Z_LAYERS, "identity": ident,
               "save_id": ident.get("save_id"), "run_id": ident.get("run_id"),
               "synthetic": ident.get("synthetic"), "revision": ident.get("revision")}
    elif args.cmd == "list":
        ident = identity_of(data)
        res = {"ok": True, "anchors": data.get("anchors", {}), "districts": data.get("districts", []),
               "reserved_corridors": data.get("reserved_corridors", []),
               "z_layer_redlines": data.get("z_layer_redlines", Z_LAYERS),
               "identity": ident, "save_id": ident.get("save_id"), "run_id": ident.get("run_id"),
               "synthetic": ident.get("synthetic"), "revision": ident.get("revision"),
               "count": len(data.get("anchors", {})) + len(data.get("districts", [])) + len(data.get("reserved_corridors", []))}
    elif args.cmd in write_ops:
        try:
            ident_applied = _prepare_write_identity(data, save_id=args.save_id, run_id=args.run_id,
                                                    synthetic=args.synthetic, confirm_live=args.confirm_live,
                                                    reset=args.reset,
                                                    revision=getattr(args, "revision", None),
                                                    accept_revision=bool(getattr(args, "accept_revision", False)))
        except ValueError as exc:
            dump_json({"ok": False, "error": str(exc), "code": str(exc).split(":", 1)[0]}, args.out)
            return 2
        if args.cmd == "add-anchor":
            data.setdefault("anchors", {})[args.name] = {"x": r1(args.x), "z": r1(args.z), "note": args.note, "z_layer": zl}
            res = {"ok": True, "anchor": args.name, "x": r1(args.x), "z": r1(args.z), "z_layer": zl}
        elif args.cmd == "add-corridor":
            data.setdefault("reserved_corridors", []).append({"name": args.name, "rect": [r1(args.x0), r1(args.z0), r1(args.x1), r1(args.z1)], "purpose": args.purpose, "z_layer": zl})
            res = {"ok": True, "corridor": args.name, "rect": [args.x0, args.z0, args.x1, args.z1], "z_layer": zl}
        else:
            data.setdefault("districts", []).append({"id": args.id, "rect": [r1(args.x0), r1(args.z0), r1(args.x1), r1(args.z1)], "role": args.role, "z_layer": zl})
            res = {"ok": True, "district": args.id, "z_layer": zl}
        res["identity"] = ident_applied
        res["save_id"] = ident_applied["save_id"]
        res["run_id"] = ident_applied["run_id"]
        res["synthetic"] = ident_applied["synthetic"]
        res["revision"] = ident_applied["revision"]
        res["reset"] = ident_applied["reset"]
    else:
        ident = identity_of(data)
        pt = (args.x, args.z)
        xy_hits = [c for c in data.get("reserved_corridors", []) if in_rect(pt, c.get("rect", []))]
        if zl:
            # 没记下高度层的走廊不知道在哪一层，任何层都按相交处理。
            hit_corr = [c for c in xy_hits if normalize_z_layer(c.get("z_layer")) in (None, zl)]
            cross_corr = [c for c in xy_hits if c not in hit_corr]
            hits = [c["name"] for c in hit_corr]
            z_policy = "exact_layer_filter"
        else:
            # No z-layer supplied: conservative policy — any XY-intersecting
            # corridor on any layer blocks until the caller specifies --z-layer.
            hits = [c["name"] for c in xy_hits]
            cross_corr = []
            z_policy = "conservative_any_layer"
        res = {"ok": not hits, "point": [args.x, args.z], "blocked": bool(hits), "hit_corridors": hits,
               "cross_layer_corridors": [c.get("name") for c in cross_corr],
               "z_layer_filtered": bool(zl),
               "z_layer_policy": z_policy,
               "identity": ident, "save_id": ident.get("save_id"), "run_id": ident.get("run_id"),
               "synthetic": ident.get("synthetic"), "revision": ident.get("revision")}
        if zl:
            res["z_layer"] = zl
            res["z_layer_rule"] = Z_LAYERS[zl]
            res["note"] = ("已按 --z-layer 精确过滤走廊 z_layer；跨层走廊仅列入 cross_layer_corridors，不再按 XY 一概阻断。")
        else:
            res["note"] = ("未提供 --z-layer：采用保守策略，任一 z_layer 的 XY 相交走廊均阻断；"
                           "如需跨层放行请显式提供 --z-layer（+20m/+10m/0m/-10m/-20m/-30m）。")
    if args.cmd == "init" or args.cmd in write_ops:
        Path(args.file).parent.mkdir(parents=True, exist_ok=True)
        Path(args.file).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
