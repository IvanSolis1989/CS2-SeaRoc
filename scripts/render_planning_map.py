#!/usr/bin/env python3
"""render_planning_map.py — 从 CS2MCP 风格的统一 JSON 生成 2D 规划审计图（PNG/SVG）。

内置轻量 matplotlib 渲染器直接读取当前快照，沿用 cs2-carto-citymap 的四级路网配色与图层规范
（Highway #f29400 / Large #fbc24f / Medium #fde9a9 / Small #ffffff；陆地 #f3efe7；水域 #a9cfe3）。
外部 Carto 导出仅供独立人工参考。保留 --carto-dir 参数以兼容原有调用。

输入（文件或 stdin）：
{
  "city": "新港",
  "bounds": {"x0":0,"z0":0,"x1":1600,"z1":1200},
  "terrain": {"x0":0,"z0":0,"cell_m":25,"elevation":[[...]],"water":[[0/1,...]]},
  "roads": [{"id":"r1","class":"expressway|arterial|collector|local","points":[[0,0],[1600,0]],"name":"E1","congestion":0.2}],
  "zones": [{"kind":"residential|commercial|industrial|office|mixed|park","polygon":[[x,z],...]}],
  "pollution_sources": [{"id":"p1","kind":"industry","x":200,"z":200,"radius_m":400}],
  "congestion_points": [{"x":800,"z":600,"severity":"deadlock","label":"J3"}],
  "transit": {"lines":[{"type":"metro|tram|rail|bus","name":"M1","points":[[x,z],...]}],
              "stops":[{"type":"metro|bus|tram|rail","name":"S1","x":800,"z":400}]},
  "annotations": [{"x":900,"z":700,"text":"CBD"}]
}
输出：版本化 PNG（不覆盖旧图）到 logs/maps/，并打印精简 JSON 回执。
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import warnings
from datetime import datetime
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_MAPS_DIR, REPO_ROOT, clean_id, dump_json, identity_of, load_json,  # noqa: E402
                     norm_class, parse_bool, point, r1, raw_identity_values, validate_identity)
import source_contract as sc  # noqa: E402

# Palette adopted from vendor/cs2-carto-citymap/src/cs2carto/style.py (MIT, HamsterPark/cs2-carto-citymap)
LAND = "#f3efe7"
WATER = "#a9cfe3"
ROAD_STYLE = {
    "expressway": {"fill": "#f29400", "casing": "#9c5306", "lw": 4.6, "label": "快速路 Expressway"},
    "arterial": {"fill": "#fbc24f", "casing": "#b97a12", "lw": 3.2, "label": "主干路 Arterial"},
    "collector": {"fill": "#fde9a9", "casing": "#a8934b", "lw": 2.2, "label": "次干路 Collector"},
    "local": {"fill": "#ffffff", "casing": "#8f897c", "lw": 1.3, "label": "支路 Local"},
}
ZONE_COLORS = {
    "residential": "#e7c27d", "commercial": "#e59a86", "industrial": "#b99bd0", "office": "#7fa8d6",
    "mixed": "#e8b56b", "park": "#8fc46a", "civic": "#d7b56d", "agriculture": "#c7d86a",
}
PHASE_COLORS = ("#0b5fd6", "#d1221f", "#0f8a4b", "#8a2be2", "#00a0b0", "#d6249f", "#5b3a1e", "#111111")  # 避开上面四级道路的黄白色
TRANSIT_COLORS = {"metro": "#d62728", "tram": "#ff7f0e", "rail": "#7b2cbf", "bus": "#1f8a8a", "ferry": "#1f77b4"}


CJK_FONT_FAMILIES = (
    "Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
    "PingFang SC", "SimHei", "WenQuanYi Zen Hei", "Arial Unicode MS",
)


def _poly_pts(poly: list) -> list[tuple[float, float]]:
    out = []
    for p in poly or []:
        q = point(p)
        if q:
            out.append(q)
    return out


def _road_points(r: dict) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for key in ("points", "curve", "centerline", "geometry"):
        seq = r.get(key)
        if isinstance(seq, dict):
            seq = seq.get("coordinates") or []
        if seq:
            pts = [q for q in (point(x) for x in seq) if q is not None]
            if pts:
                break
    if len(pts) < 2:
        a, b = point(r.get("start", r.get("from"))), point(r.get("end", r.get("to")))
        pts = [q for q in (a, b) if q is not None]
    return pts


def _compute_bounds(data: dict) -> tuple[float, float, float, float]:
    b = data.get("bounds") or data.get("map_bounds")
    if isinstance(b, dict) and all(k in b for k in ("x0", "z0", "x1", "z1")):
        return float(b["x0"]), float(b["z0"]), float(b["x1"]), float(b["z1"])
    if isinstance(b, (list, tuple)) and len(b) == 4:
        return float(b[0]), float(b[1]), float(b[2]), float(b[3])
    xs, zs = [], []
    for r in data.get("roads") or []:
        for x, z in _road_points(r):
            xs.append(x); zs.append(z)
    for z in data.get("zones") or []:
        for x, y in _poly_pts(z.get("polygon") or z.get("points") or []):
            xs.append(x); zs.append(y)
    for s in (data.get("transit") or {}).get("stops") or []:
        p = point(s)
        if p: xs.append(p[0]); zs.append(p[1])
    tr = data.get("terrain") or {}
    if tr.get("x0") is not None and tr.get("elevation"):
        x0, z0, cell = float(tr.get("x0", 0)), float(tr.get("z0", 0)), float(tr.get("cell_m", 8))
        rows, cols = len(tr["elevation"]), len(tr["elevation"][0])
        xs += [x0, x0 + cols * cell]; zs += [z0, z0 + rows * cell]
    if not xs:
        return 0.0, 0.0, 1000.0, 1000.0
    pad = max(50.0, 0.04 * max(max(xs) - min(xs), max(zs) - min(zs)))
    return min(xs) - pad, min(zs) - pad, max(xs) + pad, max(zs) + pad


def _identity_occurrences(raw: dict, field: str) -> list[tuple[str, object]]:
    """All raw occurrences of an identity field across top-level and nested identity."""
    occ = raw_identity_values(raw, field)
    if field == "revision":
        for meta_key in ("metadata", "meta"):
            meta = raw.get(meta_key)
            if isinstance(meta, dict) and "revision" in meta:
                occ.append((f"{meta_key}.revision", meta.get("revision")))
    return occ


def _coerce_revision(value):
    """Return a positive integer revision or None when invalid."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            num = int(text)
            return num if num >= 1 else None
    return None


def resolve_render_identity(raw_data: dict | None, *, city: str | None, cli_save_id=None,
                            cli_run_id=None, cli_synthetic=None, cli_revision=None) -> dict:
    """Resolve display identity and check whether the input itself supports a current map.

    Dashboard maps need save_id, run_id, synthetic and revision in the snapshot, even
    when CLI arguments already supply them. CLI-only identity can still label an offline
    reference map. Conflicts in the snapshot or between snapshot and CLI reject rendering.
    """
    raw = raw_data if isinstance(raw_data, dict) else {}
    ident = identity_of(raw, city=city)
    errors: list[str] = []
    error_codes: list[str] = []

    def add_error(code: str, message: str, *extra_codes: str) -> None:
        errors.append(message)
        error_codes.append(code)
        for extra in extra_codes:
            error_codes.append(extra)

    raw_identity = raw.get("identity")
    if "identity" in raw and raw_identity is not None and not isinstance(raw_identity, dict):
        add_error("IDENTITY_MISMATCH",
                  f"IDENTITY_MISMATCH: input identity must be object (got {type(raw_identity).__name__})")

    # ---- Check top-level and nested identity simultaneously; reject conflicts ----
    normalized_occ: dict[str, list[tuple[str, object]]] = {}
    for field in ("save_id", "run_id", "synthetic", "revision"):
        valid: list[tuple[str, object]] = []
        for label, raw_val in _identity_occurrences(raw, field):
            if field == "synthetic":
                val = parse_bool(raw_val)
                if val is None:
                    add_error("INVALID_SYNTHETIC",
                              f"INVALID_SYNTHETIC: {label} synthetic={raw_val!r} 不是明确布尔值")
                    continue
            elif field == "revision":
                val = _coerce_revision(raw_val)
                if val is None:
                    add_error("INVALID_REVISION",
                              f"INVALID_REVISION: {label} revision={raw_val!r} 必须为正整数")
                    continue
            else:
                val = clean_id(raw_val)
                if val is None:
                    continue
            valid.append((label, val))
        normalized_occ[field] = valid
        unique_vals: list[object] = []
        for _, val in valid:
            if val not in unique_vals:
                unique_vals.append(val)
        if len(unique_vals) > 1:
            detail = ", ".join(f"{label}={val!r}" for label, val in valid)
            add_error(
                "IDENTITY_MISMATCH",
                f"IDENTITY_MISMATCH: conflicting {field} between top-level and nested identity: {detail}",
                f"{field.upper()}_MISMATCH",
            )
    source_missing = [field for field, values in normalized_occ.items() if not values]

    def _raw_city_name(obj: object) -> str | None:
        if isinstance(obj, dict):
            val = obj.get("city")
            if isinstance(val, str):
                return clean_id(val)
            if isinstance(val, dict):
                return clean_id(val.get("name"))
        return None

    top_city = _raw_city_name(raw)
    nested_city = clean_id(raw_identity.get("city")) if isinstance(raw_identity, dict) else None
    if top_city and nested_city and top_city != nested_city:
        add_error("IDENTITY_MISMATCH",
                  f"IDENTITY_MISMATCH: conflicting city between top-level and nested identity: "
                  f"city={top_city!r}, identity.city={nested_city!r}",
                  "CITY_MISMATCH")

    def _first(field: str):
        vals = normalized_occ.get(field) or []
        return vals[0][1] if vals else None

    resolved = {
        "save_id": _first("save_id"),
        "run_id": _first("run_id"),
        "synthetic": _first("synthetic"),
    }

    cli_sid = clean_id(cli_save_id)
    cli_run = clean_id(cli_run_id)
    for field, cli_val in (("save_id", cli_sid), ("run_id", cli_run)):
        if cli_val is None:
            continue
        current = resolved.get(field)
        if current is not None and current != cli_val:
            add_error("IDENTITY_MISMATCH", f"IDENTITY_MISMATCH: {field} input={current!r} != CLI={cli_val!r}")
        resolved[field] = cli_val

    cli_syn = None
    if cli_synthetic is not None:
        cli_syn = parse_bool(cli_synthetic)
        if cli_syn is None:
            add_error("INVALID_SYNTHETIC", f"INVALID_SYNTHETIC: --synthetic={cli_synthetic!r} 无法解析为布尔值")
        else:
            current = resolved.get("synthetic")
            if current is not None and current != cli_syn:
                add_error("IDENTITY_MISMATCH", f"IDENTITY_MISMATCH: synthetic input={current!r} != CLI={cli_syn!r}")
            resolved["synthetic"] = cli_syn

    # ---- revision (default 1; input metadata or explicit --revision; conflicts rejected) ----
    rev_occ = normalized_occ.get("revision") or []
    input_rev = rev_occ[0][1] if rev_occ else None
    cli_rev = None
    if cli_revision is not None:
        cli_rev = _coerce_revision(cli_revision)
        if cli_rev is None:
            add_error("INVALID_REVISION", f"INVALID_REVISION: --revision={cli_revision!r} 必须为正整数")
    revision = 1
    revision_source = "default"
    if input_rev is not None and cli_rev is not None:
        if input_rev != cli_rev:
            add_error("REVISION_MISMATCH",
                      f"REVISION_MISMATCH: revision input={input_rev!r} != CLI={cli_rev!r}")
        revision = cli_rev
        revision_source = "cli"
    elif input_rev is not None:
        revision = input_rev
        revision_source = "input"
    elif cli_rev is not None:
        revision = cli_rev
        revision_source = "cli"

    synthetic = resolved.get("synthetic")
    identity_candidate = {
        "save_id": resolved.get("save_id"),
        "run_id": resolved.get("run_id"),
        "synthetic": synthetic,
    }
    # Demo NEVER bypasses run_id: triple is mandatory for both live and synthetic maps.
    missing = validate_identity(
        identity_candidate, require_save_id=True, require_run_id=True, require_synthetic=True,
    )
    ok = not errors and not missing
    identity_obj = {
        "city": city or ident.get("city"),
        "save_id": resolved.get("save_id"),
        "run_id": resolved.get("run_id"),
        "synthetic": synthetic,
        "revision": revision,
    }
    out = {
        "ok": ok,
        "city": city or ident.get("city"),
        "save_id": resolved.get("save_id"),
        "run_id": resolved.get("run_id"),
        "synthetic": synthetic,
        "revision": revision,
        "revision_source": revision_source,
        "identity_complete": not missing,
        "formal_generation_allowed": bool(ok and not source_missing and synthetic is False),
        "dashboard_eligible": bool(ok and not source_missing),
        "source_missing_fields": source_missing,
        "demo_synthetic": bool(ok and synthetic is True),
        "missing_identity": missing,
        "errors": errors,
        "error_codes": error_codes,
        "identity": identity_obj,
    }
    if ok:
        if source_missing:
            out["status"] = "UNVERIFIED_REFERENCE_ONLY"
            out["code"] = "SNAPSHOT_IDENTITY_UNVERIFIED"
        else:
            out["status"] = "SYNTHETIC_DEMO_OK" if synthetic is True else "OK"
            out["code"] = None
    elif errors:
        out["status"] = "IDENTITY_BLOCKED"
        out["code"] = error_codes[0] if error_codes else "IDENTITY_BLOCKED"
        out["error"] = "; ".join(errors)
    else:
        out["status"] = sc.UNOBSERVABLE
        out["code"] = missing[0] if missing else "IDENTITY_UNOBSERVABLE"
        if synthetic is True and not (resolved.get("save_id") and resolved.get("run_id")):
            out["error"] = ("synthetic demo 仍必须显式提供完整三元组 save_id + run_id + synthetic=true"
                            "（--save-id/--run-id 或快照元数据）")
        else:
            out["error"] = (
                "身份缺失：map_receipt 需要完整 save_id/run_id/synthetic 三元组（正式生成 synthetic=false；"
                "demo 也必须显式 --synthetic true + --save-id + --run-id）；当前状态 UNOBSERVABLE，已拒绝生成"
            )
    return out


def render_lightweight(data: dict, out_dir: Path, *, name: str, dpi: int = 170, svg: bool = False,
                       title: str | None = None, max_width: float = 1400.0,
                       synthetic: bool = False, reference_only: bool = False, land_value: dict | None = None) -> dict:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        from matplotlib.lines import Line2D
        from matplotlib.patches import Circle, Patch, Rectangle
        from matplotlib.colors import LinearSegmentedColormap
        from matplotlib.text import Text
        import numpy as np
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"matplotlib/numpy 不可用：{exc}")

    data = sc.render_view(data)
    road_fidelities = [r.get("geometry_fidelity") for r in (data.get("roads") or []) if isinstance(r, dict)]
    endpoints_only = any(f == sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY for f in road_fidelities)
    city = str(data.get("city") or data.get("city_name") or name)
    x0, z0, x1, z1 = _compute_bounds(data)
    w, h = max(x1 - x0, 1.0), max(z1 - z0, 1.0)
    width_in = 13.0
    height_in = max(5.5, min(11.5, width_in * h / w * 0.82 + 1.6))
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=dpi)
    fig.patch.set_facecolor("#fbfaf7")
    ax.set_facecolor(LAND)

    # --- terrain raster (optional) ---
    terrain = data.get("terrain") or {}
    if terrain.get("elevation"):
        elev = np.asarray(terrain["elevation"], dtype=float)
        tx0, tz0, cell = float(terrain.get("x0", 0)), float(terrain.get("z0", 0)), float(terrain.get("cell_m", 8))
        rows, cols = elev.shape
        gy, gx = np.gradient(elev, cell)
        slope = np.hypot(gx, gy)
        az = math.radians(315.0)
        alt = math.radians(45.0)
        shade = np.sin(alt) * np.cos(np.arctan(slope)) + np.cos(alt) * np.sin(np.arctan(slope)) * np.cos(az)
        shade = np.clip(shade, 0, 1)
        cmap = LinearSegmentedColormap.from_list("cs2terrain", ["#e9e2cf", "#d6d3ae", "#a9c69a", "#7fa9a0"])
        en = (elev - elev.min()) / max(1e-9, (elev.max() - elev.min()))
        rgb = cmap(0.25 + 0.65 * en)[..., :3] * (0.78 + 0.22 * shade[..., None])
        ax.imshow(rgb, origin="lower", extent=(tx0, tx0 + cols * cell, tz0, tz0 + rows * cell),
                  interpolation="bilinear", zorder=1, alpha=0.92)
        wm = terrain.get("water")
        if wm:
            wa = np.asarray(wm, dtype=float)
            rgba = np.zeros((rows, cols, 4))
            rgba[..., 0], rgba[..., 1], rgba[..., 2] = 0.663, 0.812, 0.890
            rgba[..., 3] = np.where(wa > 0.5, 0.85, 0.0)
            ax.imshow(rgba, origin="lower", extent=(tx0, tx0 + cols * cell, tz0, tz0 + rows * cell), zorder=2, interpolation="nearest")

    # --- land value (optional) ---
    if land_value:
        size, origin, cell = int(land_value["textureSize"]), float(land_value["worldMin"]), float(land_value["cellSize"])
        grid = np.asarray(land_value["values"], dtype=float).reshape(size, size)
        # 最低值是无人区的底价，不着色；行是 z 轴。
        shown = ax.imshow(np.ma.masked_less_equal(grid, grid.min()), origin="lower", cmap="YlOrRd", alpha=0.55,
                          extent=(origin, origin + size * cell, origin, origin + size * cell), zorder=2.5,
                          interpolation="nearest")
        fig.colorbar(shown, ax=ax, orientation="horizontal", fraction=0.035, pad=0.07, label="地价（游戏原始单位）")

    # --- zones ---
    from matplotlib.patches import Polygon as MplPolygon
    for z in data.get("zones") or []:
        pts = _poly_pts(z.get("polygon") or z.get("points") or z.get("boundary") or [])
        if len(pts) < 3:
            continue
        kind = str(z.get("kind", z.get("type", "residential"))).lower()
        col = ZONE_COLORS.get(kind, "#d8d2c2")
        ax.add_patch(MplPolygon(pts, closed=True, facecolor=col, edgecolor="#6f6657", linewidth=0.5, alpha=0.42, zorder=3))

    # --- pollution buffers ---
    for i, s in enumerate(data.get("pollution_sources") or []):
        p = point(s)
        if not p:
            continue
        rad = float(s.get("radius_m", 400.0))
        kind = str(s.get("kind", "industry"))
        ax.add_patch(Circle(p, rad, fill=False, edgecolor="#c0392b", linewidth=1.4, linestyle=(0, (5, 3)), alpha=0.85, zorder=4))
        ax.add_patch(Circle(p, rad * 0.10, facecolor="#c0392b", edgecolor="white", linewidth=0.6, zorder=5))
        ax.text(p[0], p[1] + rad + max(6, 0.012 * max(w, h)), f"{kind} buffer {rad:.0f}m", fontsize=7, color="#922b21",
                ha="center", va="bottom", zorder=8, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.65))

    # --- transit lines ---
    tr = data.get("transit") or {}
    for ln in tr.get("lines") or []:
        pts = _poly_pts(ln.get("points") or ln.get("path") or ln.get("stops") or [])
        if len(pts) < 2:
            continue
        typ = str(ln.get("type", "bus")).lower()
        col = TRANSIT_COLORS.get(typ, "#1f77b4")
        xs, zs = zip(*pts)
        ax.plot(xs, zs, color="white", linewidth=4.0, alpha=0.85, zorder=9, solid_capstyle="round")
        ax.plot(xs, zs, color=col, linewidth=2.2, zorder=10, solid_capstyle="round", linestyle="--" if typ == "bus" else "-")

    # --- roads two-pass (casing then fill) ---
    road_groups: dict[str, list[list[tuple[float, float]]]] = {}
    for r in data.get("roads") or []:
        pts = _road_points(r)
        if len(pts) < 2:
            continue
        cls = norm_class(r.get("class") or r.get("road_class") or r.get("prefab") or r.get("name"))
        if cls not in ROAD_STYLE:
            cls = "local"
        road_groups.setdefault(cls, []).append(pts)
    for cls in ("local", "collector", "arterial", "expressway"):
        st = ROAD_STYLE[cls]
        for pts in road_groups.get(cls, []):
            xs, zs = zip(*pts)
            ax.plot(xs, zs, color=st["casing"], linewidth=st["lw"] + 1.6, solid_capstyle="round", solid_joinstyle="round",
                    linestyle=(0, (4, 2)) if endpoints_only else "-", zorder=11, alpha=0.95)
        for pts in road_groups.get(cls, []):
            xs, zs = zip(*pts)
            ax.plot(xs, zs, color=st["fill"], linewidth=st["lw"], solid_capstyle="round", solid_joinstyle="round",
                    linestyle=(0, (4, 2)) if endpoints_only else "-", zorder=12)
    # 带 phase 的是拟建路，一期一种颜色盖在路网上面。
    phased = [(r["phase"], _road_points(r)) for r in data.get("roads") or [] if r.get("phase") is not None]
    # 期数超过颜色数时，后一轮用虚线区分。
    phase_styles = {no: (PHASE_COLORS[i % len(PHASE_COLORS)], "-" if i < len(PHASE_COLORS) else (0, (3, 1.5)))
                    for i, no in enumerate(sorted({no for no, _ in phased}))}
    for no, pts in phased:
        color, dash = phase_styles[no]
        ax.plot(*zip(*pts), color=color, linestyle=dash, linewidth=3.0, zorder=13)
    if endpoints_only:
        ax.text(0.995, 0.006, "道路中心线为端点弦线 (ENDPOINTS_ONLY)，非真实曲线；曲线几何不可观测",
                transform=ax.transAxes, ha="right", va="bottom", fontsize=7.5, color="#922b21", zorder=26,
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#c0392b", lw=0.6, alpha=0.85))

    # --- transit stops ---
    for s in tr.get("stops") or []:
        p = point(s)
        if not p:
            continue
        typ = str(s.get("type", "bus")).lower()
        col = TRANSIT_COLORS.get(typ, "#1f77b4")
        marker = "s" if typ in ("metro", "rail") else "o"
        ax.scatter([p[0]], [p[1]], s=70, marker=marker, facecolor=col, edgecolor="white", linewidth=1.3, zorder=16)
        if s.get("name") and typ in ("metro", "rail"):
            ax.text(p[0] + 0.01 * w, p[1] + 0.01 * h, str(s["name"])[:14], fontsize=7.5, color="#1b2631", zorder=17,
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.72))

    # --- congestion / deadlock points ---
    sev_style = {"deadlock": ("#b30000", "*", 260), "high": ("#e03131", "X", 130), "medium": ("#f76707", "o", 95), "low": ("#f59f00", "o", 60)}
    for c in data.get("congestion_points") or []:
        p = point(c)
        if not p:
            continue
        sev = str(c.get("severity", "high")).lower()
        col, mk, size = sev_style.get(sev, sev_style["high"])
        ax.scatter([p[0]], [p[1]], s=size, marker=mk, facecolor=col, edgecolor="white", linewidth=1.2, zorder=20)
        label = str(c.get("label") or c.get("name") or "")
        if label:
            ax.annotate(f"{label} {sev}", xy=p, xytext=(8, 8), textcoords="offset points", fontsize=8.5, color=col,
                        fontweight="bold", zorder=21, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec=col, lw=0.8, alpha=0.9))

    for a in data.get("annotations") or []:
        p = point(a)
        if p and a.get("text"):
            ax.annotate(str(a["text"]), xy=p, xytext=(10, -14), textcoords="offset points", fontsize=9.5, fontweight="bold",
                        color="#1f2933", zorder=22, arrowprops=dict(arrowstyle="-", color="#1f2933", lw=0.8))

    # --- axes / legend / title ---
    ax.set_xlim(x0, x1)
    ax.set_ylim(z0, z1)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("X (米 / m, 格 = 8 m)", fontsize=9)
    ax.set_ylabel("Z (米 / m)", fontsize=9)
    ax.tick_params(labelsize=8)
    ax.grid(True, linestyle=":", linewidth=0.55, color="#7f8c8d", alpha=0.45, zorder=0)
    # scale bar (bottom-left inside axes)
    span = max(w, h)
    sb_len = 100 if span < 900 else (200 if span < 2200 else (500 if span < 6000 else 1000))
    sbx, sby = x0 + 0.035 * w, z0 + 0.035 * h
    ax.plot([sbx, sbx + sb_len], [sby, sby], color="#1f2933", lw=3.2, solid_capstyle="butt", zorder=25)
    ax.text(sbx + sb_len / 2, sby + 0.018 * h, f"{sb_len} m / {sb_len/8:.0f} 格", ha="center", va="bottom", fontsize=8,
            zorder=25, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    # north arrow
    nax, naz = x1 - 0.045 * w, z1 - 0.10 * h
    ax.annotate("N", xy=(nax, naz + 0.07 * h), xytext=(nax, naz), ha="center", va="center", fontsize=10, fontweight="bold",
                arrowprops=dict(arrowstyle="-|>", color="#1f2933", lw=1.6), zorder=25)

    legend_items = [Line2D([0], [0], color=ROAD_STYLE[c]["fill"], lw=ROAD_STYLE[c]["lw"] + 1.0, markeredgecolor=ROAD_STYLE[c]["casing"],
                           label=ROAD_STYLE[c]["label"]) for c in ("expressway", "arterial", "collector", "local")]
    for cls, col in (("metro", TRANSIT_COLORS["metro"]), ("tram", TRANSIT_COLORS["tram"]), ("rail", TRANSIT_COLORS["rail"]), ("bus", TRANSIT_COLORS["bus"])):
        if any(str(l.get("type", "")).lower() == cls for l in tr.get("lines") or []):
            legend_items.append(Line2D([0], [0], color=col, lw=2.0, linestyle="--" if cls == "bus" else "-", label=f"轨交/公交 {cls}"))
    legend_items += [Line2D([0], [0], color=col, linestyle=dash, lw=3.0, label=f"拟建第 {no} 期")
                     for no, (col, dash) in phase_styles.items()]
    legend_items += [
        Line2D([0], [0], marker="*", color="w", markerfacecolor=sev_style["deadlock"][0], markeredgecolor="white", markersize=13, label="死锁/严重拥堵"),
        Line2D([0], [0], marker="X", color="w", markerfacecolor=sev_style["high"][0], markeredgecolor="white", markersize=9, label="高拥堵节点"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor=sev_style["medium"][0], markeredgecolor="white", markersize=8, label="中拥堵节点"),
        Line2D([0], [0], color="#c0392b", lw=1.4, linestyle=(0, (5, 3)), label="污染缓冲红线"),
        Patch(facecolor=ZONE_COLORS["residential"], alpha=0.5, label="居住分区"),
        Patch(facecolor=ZONE_COLORS["commercial"], alpha=0.5, label="商业分区"),
        Patch(facecolor=ZONE_COLORS["industrial"], alpha=0.5, label="工业分区"),
        Patch(facecolor=WATER, label="水域"),
    ]
    ax.legend(handles=legend_items, loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=8, frameon=True, facecolor="white", edgecolor="#b0a99f")
    ttl = title or f"{city} · 2D 规划审计图（路网层级 / 拥堵死锁 / 污染缓冲）"
    if reference_only:
        ttl = f"参考图 · 快照身份未核实\n{ttl}"
    if synthetic is True:
        ttl = f"{ttl} [SYNTHETIC DEMO]"
        ax.text(0.5, 0.975, "SYNTHETIC DEMO · 合成演示数据（非真机存档）",
                transform=ax.transAxes, ha="center", va="top", fontsize=10, fontweight="bold",
                color="#7a1f1f", zorder=30,
                bbox=dict(boxstyle="round,pad=0.35", fc="#fff3cd", ec="#c0392b", lw=1.0, alpha=0.95))
    ax.set_title(ttl, fontsize=12.5, fontweight="bold", pad=10)
    fig.text(0.01, 0.008, "CS2-SeaRoc lightweight audit renderer · palette adapted from cs2-carto-citymap (MIT) · 1 cell = 8 m",
             fontsize=7, color="#5f6b6d")
    installed_fonts = set(font_manager.get_font_names())
    cjk_fonts = [family for family in CJK_FONT_FAMILIES if family in installed_fonts]
    font_note = None
    if cjk_fonts:
        for artist in fig.findobj(Text):
            artist.set_fontfamily(list(dict.fromkeys([*artist.get_fontfamily(), *cjk_fonts])))
    else:
        font_note = "Matplotlib 未找到可用的中文备用字体，地图上的中文可能缺字。"
        warnings.warn(font_note, RuntimeWarning, stacklevel=2)
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", name).strip("_") or "city"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / f"planning_audit_{slug}_{stamp}_{uuid4().hex}.png"
    fig.savefig(png_path, dpi=dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
    svg_path = None
    if svg:
        svg_path = png_path.with_suffix(".svg")
        fig.savefig(svg_path, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return {"png": str(png_path), "svg": None if not svg_path else str(svg_path), "width_in": width_in,
            "height_in": round(height_in, 2),
            "synthetic": synthetic is True,
            "cjk_font_families": cjk_fonts, "font_note": font_note,
            "geometry_fidelity": sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY if endpoints_only else None,
            "geometry_note": ("road centerlines drawn as endpoint chords; true curve geometry is UNOBSERVABLE"
                              if endpoints_only else None)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从当前快照生成 2D 规划审计图")
    ap.add_argument("--input", "-i", default=None, help="统一规划图 JSON；省略或 - 为 stdin")
    ap.add_argument("--out-dir", default=str(DEFAULT_MAPS_DIR), help="输出目录（默认 logs/maps）")
    ap.add_argument("--name", default=None, help="文件名 slug（默认取 city 或 planning）")
    ap.add_argument("--title", default=None, help="图标题")
    ap.add_argument("--dpi", type=int, default=170, help="PNG DPI（默认 170）")
    ap.add_argument("--svg", action="store_true", help="同时输出 SVG")
    ap.add_argument("--land-value", action="store_true", help="叠加地价图层（快照 gridmaps.landValue）")
    ap.add_argument("--carto-dir", default=None, help="兼容旧调用。外部 Carto 导出仅供独立人工参考")
    ap.add_argument("--save-id", default=None, help="map_receipt save_id（缺省读输入快照顶层元数据）")
    ap.add_argument("--run-id", default=None, help="map_receipt run_id（缺省读输入快照顶层元数据）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false）；demo 必须为 true 且提供 save_id+run_id")
    ap.add_argument("--revision", type=int, default=None,
                    help="map_receipt revision（正整数；缺省读输入快照 revision，否则默认 1）")
    ap.add_argument("--out", "-o", default=None, help="回执 JSON 路径（默认 stdout）")
    args = ap.parse_args(argv)
    raw_data = load_json(args.input)
    data = sc.render_view(raw_data)
    city = str(data.get("city") or data.get("city_name") or "city")
    name = args.name or city
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir
    ident = resolve_render_identity(
        raw_data if isinstance(raw_data, dict) else None, city=city,
        cli_save_id=args.save_id, cli_run_id=args.run_id, cli_synthetic=args.synthetic,
        cli_revision=args.revision,
    )
    if not ident.get("ok"):
        fail_receipt = {
            "ok": False,
            "city": ident.get("city") or city,
            "save_id": ident.get("save_id"),
            "run_id": ident.get("run_id"),
            "synthetic": ident.get("synthetic"),
            "revision": ident.get("revision", 1),
            "revision_source": ident.get("revision_source"),
            "identity": ident.get("identity"),
            "identity_complete": ident.get("identity_complete", False),
            "status": ident.get("status", sc.UNOBSERVABLE),
            "code": ident.get("code"),
            "error": ident.get("error"),
            "errors": ident.get("errors", []),
            "error_codes": ident.get("error_codes", []),
            "missing_identity": ident.get("missing_identity", []),
            "formal_generation_allowed": False,
            "demo_synthetic": False,
        }
        dump_json(fail_receipt, args.out)
        return 2
    receipt: dict = {
        "ok": True, "city": ident.get("city") or city,
        "save_id": ident.get("save_id"), "run_id": ident.get("run_id"),
        "synthetic": ident.get("synthetic"),
        "revision": ident.get("revision", 1),
        "revision_source": ident.get("revision_source"),
        "identity": ident.get("identity"),
        "identity_complete": ident.get("identity_complete", False),
        "source_missing_fields": ident["source_missing_fields"],
        "dashboard_eligible": ident["dashboard_eligible"],
        "status": ident.get("status", "OK"),
    }
    reference_only = not ident["dashboard_eligible"]
    if reference_only:
        receipt["source_note"] = "输入快照身份不完整，仅可作为独立参考图。"
    if isinstance(ident.get("synthetic"), bool):
        receipt["synthetic"] = ident["synthetic"]
    fidelity = data.get("geometry_fidelity")
    if isinstance(fidelity, str):
        receipt["geometry_fidelity"] = fidelity
        receipt["road_centerline_geometry"] = data.get("road_centerline_geometry", fidelity)
        receipt["geometry_note"] = data.get("geometry_note") or (
            "road centerlines use endpoint chords; true curve geometry is UNOBSERVABLE")
    land_value = (((raw_data or {}).get("gridmaps") or {}).get("landValue") if args.land_value else None)
    if args.land_value and not land_value:
        print("输入没有 gridmaps.landValue，地价层没有画", file=sys.stderr)
    res = render_lightweight(data, out_dir, name=name, dpi=args.dpi, svg=args.svg, title=args.title,
                             synthetic=ident.get("synthetic") is True, reference_only=reference_only, land_value=land_value)
    receipt["land_value_layer"] = bool(land_value)
    png = Path(res["png"])
    receipt.update({
        "renderer": "lightweight_matplotlib_fallback",
        "map_source": "unbound_snapshot" if reference_only else "snapshot",
        "map_path": str(png), "svg_path": res["svg"],
        "carto_status": "UNVERIFIED_REFERENCE_ONLY" if args.carto_dir else "NOT_REQUESTED",
        "carto_note": ("外部 Carto 导出缺少可核的快照来源，仅供独立人工参考。本图使用当前输入快照。"
                       if args.carto_dir else "未提供 --carto-dir"),
        "size_bytes": png.stat().st_size,
        "synthetic_banner_in_figure": bool(res.get("synthetic") is True),
        "cjk_font_families": res.get("cjk_font_families", []), "font_note": res.get("font_note"),
        "counts": {
            "roads": len(data.get("roads") or []), "zones": len(data.get("zones") or []),
            "congestion_points": len(data.get("congestion_points") or []),
            "transit_lines": len((data.get("transit") or {}).get("lines") or []),
            "transit_stops": len((data.get("transit") or {}).get("stops") or []),
            "pollution_sources": len(data.get("pollution_sources") or []),
        },
        "palette_source": "vendor/cs2-carto-citymap/src/cs2carto/style.py (MIT)",
    })
    dump_json(receipt, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
