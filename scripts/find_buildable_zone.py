#!/usr/bin/env python3
"""find_buildable_zone.py — 地形与环境初筛，输出候选矩形（精简 JSON）。

输入（文件或 stdin；也可用 --input -）:
{
  "grid": {
    "cell_m": 8, "x0": 0, "z0": 0,          // 地形采样格边长示例，实际取输入尺度
    "elevation": [[...], ...],            // 行=z 自 z0 向北递增，列=x 自 x0 向东递增，单位米
    "water_depth": [[...]] 或 "water": [[true/false, ...]],   // 可选
    "ground_pollution": [[...]], "air_pollution": [[...]], "noise": [[...]], // 可选栅格
    "pollution_grid_units": {"ground_pollution": "normalized", "noise": "byte"}, // 遗留输入逐层声明
  },
  "wind": {"downwind_deg": 135},          // 可选：风吹去的方向（正北=0°，顺时针）
  "pollution_sources": [{"x":0,"z":0,"kind":"industry|heavy_industry|landfill|incinerator|power_plant|recycling|sewage|substation|port|wind_turbine","radius_m":400}],
  "exclude_rects": [[x0,z0,x1,z1]],       // 可选
  "thresholds": {"max_slope_pct": 8, "min_side_cells": 12, "top_k": 5}
}

输出：用于选址初筛的候选矩形（坐标、采样格数、面积、坡度、质心）。
原生污染栅格和未声明单位的遗留栅格只提示候选矩形内地形采样点的正值峰值。
遗留栅格显式声明 normalized（0–1）或 byte（0–255）才应用归一化阈值。污染结论需同址核验。
axis_aligned_48m_squares_upper_bound 仅按矩形物理边长计算可容纳的轴对齐 48 m 方块数，
不计道路临街、区划、障碍及采样格内部地形；尺度未知时返回 null。旧字段 lots_6x6_est 保留为 null。
"""
from __future__ import annotations

import argparse
import math
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (CELL_M, clean_id, dump_json, load_json, parse_bool, r1, r2,  # noqa: E402
                     raw_identity_values, with_identity)
import source_contract as sc  # noqa: E402

ZONING_6X6_SIDE_M = 6 * CELL_M


def _auto_run_id(prefix: str = "buildable") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _city_from_data(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    c = data.get("city")
    if isinstance(c, dict) and c.get("name") is not None:
        return clean_id(c.get("name"))
    if isinstance(c, str) and c.strip():
        return c.strip()
    cn = data.get("city_name")
    if isinstance(cn, str) and cn.strip():
        return cn.strip()
    for container_key, field in (("city_overview", "cityName"), ("state", "cityName")):
        block = data.get(container_key)
        if isinstance(block, dict) and block.get(field):
            return clean_id(block.get(field))
    return None


def _with_identity_complete(payload: Any, identity: dict[str, Any]) -> Any:
    out = with_identity(payload, identity)
    if isinstance(out, dict):
        rev = clean_id(identity.get("revision"))
        if "revision" not in out:
            out["revision"] = rev
        nested = out.get("identity")
        if isinstance(nested, dict) and "revision" not in nested:
            nested["revision"] = rev
    return out


def _attach_identity(res: dict, *, city: str | None = None, save_id: str | None = None,
                     run_id: str | None = None, synthetic: bool | str | None = None,
                     revision: str | None = None) -> dict:
    """仅当显式传入身份参数时附加身份块；未传时保持旧纯函数返回不变。"""
    if save_id is None and run_id is None and synthetic is None and revision is None:
        return res
    syn_parsed = parse_bool(synthetic) if synthetic is not None else None
    if synthetic is not None and syn_parsed is None:
        res = dict(res)
        res.update({
            "ok": False, "status": "IDENTITY_MISMATCH", "identity_ok": False,
            "identity_errors": ["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"],
            "health_ok": False, "city_health_ok": False,
        })
    ident = {
        "city": city if city is not None else res.get("city"),
        "save_id": clean_id(save_id),
        "run_id": clean_id(run_id),
        "synthetic": syn_parsed,
        "revision": clean_id(revision),
    }
    return _with_identity_complete(res, ident)


def _resolve_cli_identity(data: Any, args: argparse.Namespace, *, auto_prefix: str) -> dict[str, Any]:
    raw = data if isinstance(data, dict) else {}
    city = getattr(args, "city", None) or _city_from_data(raw)
    save_id = clean_id(getattr(args, "save_id", None))
    req_run_id = clean_id(getattr(args, "run_id", None))
    req_rev = clean_id(getattr(args, "revision", None))
    syn_arg = getattr(args, "synthetic", None)
    syn_parsed = parse_bool(syn_arg) if syn_arg is not None else None

    missing: list[str] = []
    conflicts: list[str] = []
    details: list[str] = []

    def issue(code: str, detail: str) -> None:
        if code not in conflicts:
            conflicts.append(code)
        details.append(f"{code}: {detail}")

    if not save_id:
        missing.append("MISSING_SAVE_ID")
    if syn_arg is None:
        missing.append("MISSING_SYNTHETIC")
    elif syn_parsed is None:
        issue("INVALID_SYNTHETIC", f"CLI --synthetic={syn_arg!r} 必须为明确 true/false")

    def _values(field: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for label, val in raw_identity_values(raw, field):
            v = clean_id(val)
            if v:
                out.append((label, v))
        return out

    sid_vals = _values("save_id")
    if len({v for _, v in sid_vals}) > 1:
        issue("SAVE_ID_MISMATCH", f"输入快照 save_id 自冲突: {sid_vals!r}")
    if save_id:
        for label, v in sid_vals:
            if v != save_id:
                issue("SAVE_ID_MISMATCH", f"{label}={v!r} != CLI save_id={save_id!r}")

    run_vals = _values("run_id")
    if len({v for _, v in run_vals}) > 1:
        issue("RUN_ID_MISMATCH", f"输入快照 run_id 自冲突: {run_vals!r}")
    if req_run_id:
        for label, v in run_vals:
            if v != req_run_id:
                issue("RUN_ID_MISMATCH", f"{label}={v!r} != CLI run_id={req_run_id!r}")
    eff_run_id = req_run_id or (run_vals[0][1] if run_vals else None) or _auto_run_id(auto_prefix)

    syn_vals: list[tuple[str, bool]] = []
    for label, val in raw_identity_values(raw, "synthetic"):
        parsed = parse_bool(val)
        if parsed is None:
            issue("INVALID_SYNTHETIC", f"{label}={val!r} 不是明确布尔值")
        else:
            syn_vals.append((label, parsed))
    if len({v for _, v in syn_vals}) > 1:
        issue("SYNTHETIC_MISMATCH", f"输入快照 synthetic 自冲突: {syn_vals!r}")
    if syn_parsed is not None:
        for label, v in syn_vals:
            if v != syn_parsed:
                issue("SYNTHETIC_MISMATCH", f"{label}={v} != CLI synthetic={syn_parsed}")

    rev_vals = _values("revision")
    if len({v for _, v in rev_vals}) > 1:
        issue("REVISION_MISMATCH", f"输入快照 revision 自冲突: {rev_vals!r}")
    if req_rev:
        for label, v in rev_vals:
            if v != req_rev:
                issue("REVISION_MISMATCH", f"{label}={v!r} != CLI revision={req_rev!r}")
    eff_rev = req_rev or (rev_vals[0][1] if rev_vals else None)

    if conflicts:
        errors = ["IDENTITY_MISMATCH", *conflicts, *missing]
    else:
        errors = list(missing)
    if conflicts:
        status = "IDENTITY_MISMATCH"
    elif missing:
        status = "IDENTITY_REQUIRED"
    else:
        status = "OK"
    identity = {
        "city": city,
        "save_id": save_id,
        "run_id": eff_run_id,
        "synthetic": syn_parsed,
        "revision": eff_rev,
    }
    return {"identity": identity, "errors": list(dict.fromkeys(errors)), "details": details,
            "status": status, "missing": missing, "conflicts": conflicts}


def _identity_error_payload(identity: dict[str, Any], errors: list[str], details: list[str],
                            status: str, *, diagnostic_only: bool = False) -> dict[str, Any]:
    if status == "IDENTITY_REQUIRED":
        msg = ("IDENTITY_REQUIRED: 独立 CLI 必须显式提供 --save-id 与 --synthetic true|false"
               "（run_id 可自动生成）；仅旧诊断场景可显式 --allow-legacy。")
    else:
        msg = "IDENTITY_MISMATCH: " + "; ".join(details or errors)
    payload: dict[str, Any] = {
        "ok": False, "status": status, "identity_ok": False,
        "identity_errors": errors,
        "pipeline_ok": False, "health_ok": False, "city_health_ok": False,
        "build_allowed": False, "manual_review_required": False, "geometry_unverified": False,
        "needs_user_confirmation": True,
        "summary": {"status": status, "health_ok": False, "city_health_ok": False},
        "error": msg,
    }
    if diagnostic_only:
        payload["legacy_diagnostic"] = True
        payload["diagnostic_only"] = True
    return _with_identity_complete(payload, identity)

POLLUTION_DEFAULTS = {
    "industry": 400.0,
    "heavy_industry": 800.0,
    "landfill": 1000.0,
    "incinerator": 1000.0,
    "power_plant": 800.0,
    "recycling": 300.0,
    "sewage": 300.0,
    "substation": 100.0,
    "port": 500.0,
    "freight": 500.0,
    "wind_turbine": 300.0,
}
AIR_KINDS = {"industry", "heavy_industry", "landfill", "incinerator", "power_plant", "recycling", "sewage", "port", "freight"}
POLLUTION_GRID_NATIVE_UNITS = {
    "ground_pollution": "pollution amount",
    "air_pollution": "pollution amount",
    "noise": "noise amount",
}
LEGACY_POLLUTION_SCALE = {"normalized": 1, "byte": 255}
POLLUTION_SITE_HINT = (
    "在游戏内地表污染、空气污染、噪声视图逐项核对同一候选矩形和周边缓冲；"
    "记录对应位置和面板证据。热点仅来自候选内地形采样点，缺测或无正值提示均不能替代核验。"
)


def _pollution_grids(grid: dict, rows: int, cols: int, native: bool, threshold: float):
    reports, sampled_layers, filters = {}, {}, []
    declared_units = grid.get("pollution_grid_units")
    declared_units = declared_units if isinstance(declared_units, dict) else {}
    for layer, native_unit in POLLUTION_GRID_NATIVE_UNITS.items():
        mat = grid.get(layer)
        unit = native_unit if native else declared_units.get(layer)
        report = reports[layer] = {"unit": unit}
        if mat is None:
            report["status"] = "MISSING_DATA"
            continue
        scale = LEGACY_POLLUTION_SCALE.get(unit) if not native and isinstance(unit, str) else None
        if (not isinstance(mat, list) or len(mat) != rows
                or any(not isinstance(row, list) or len(row) != cols for row in mat)
                or any(not isinstance(value, (int, float)) or isinstance(value, bool)
                       or not math.isfinite(value) or value < 0
                       or (scale is not None and value > scale)
                       for row in mat for value in row)):
            report["status"] = "INVALID_DATA"
            continue
        sampled_layers[layer] = mat
        if native:
            report["status"] = "RAW_HOTSPOT_ONLY"
        elif scale is None:
            report["status"] = "LEGACY_UNIT_UNSPECIFIED" if unit is None else "INVALID_UNIT"
        else:
            report["status"] = "LEGACY_THRESHOLD_APPLIED"
            filters.append((mat, threshold * scale))
    return reports, sampled_layers, filters


def _slope_grid(elev: list[list[float]], cell_m: float) -> list[list[float]]:
    rows, cols = len(elev), len(elev[0]) if elev else 0
    slope = [[0.0] * cols for _ in range(rows)]
    for j in range(rows):
        for i in range(cols):
            i0, i1 = max(0, i - 1), min(cols - 1, i + 1)
            j0, j1 = max(0, j - 1), min(rows - 1, j + 1)
            dx = (elev[j][i1] - elev[j][i0]) / max(cell_m * (i1 - i0), 1e-9)
            dz = (elev[j1][i] - elev[j0][i]) / max(cell_m * (j1 - j0), 1e-9)
            slope[j][i] = math.hypot(dx, dz) * 100.0
    return slope


def _largest_histogram_rect(mask: list[list[int]], min_side: int) -> tuple[int, int, int, int] | None:
    """Return (j0, i0, j1, i1) inclusive of largest rectangle with width,height >= min_side."""
    rows, cols = len(mask), len(mask[0]) if mask else 0
    heights = [0] * cols
    best: tuple[int, int, int, int] | None = None
    best_area = 0
    for j in range(rows):
        for i in range(cols):
            heights[i] = heights[i] + 1 if mask[j][i] else 0
        stack: list[tuple[int, int]] = []  # (start index, height)
        for i in range(cols + 1):
            h = heights[i] if i < cols else 0
            start = i
            while stack and stack[-1][1] > h:
                s, hh = stack.pop()
                width = i - s
                if hh >= min_side and width >= min_side:
                    area = hh * width
                    if area > best_area:
                        best_area = area
                        best = (j - hh + 1, s, j, i - 1)
                start = s
            if h > 0 and (not stack or stack[-1][1] < h):
                stack.append((start, h))
    return best


def _sampling_scale(data: dict, grid: dict, rows: int, cols: int) -> tuple[float | None, str]:
    raw_terrain = (data.get("_source") or {}).get("terrain") if data.get("_source_aligned") else None
    if isinstance(raw_terrain, dict) and raw_terrain.get("heights"):
        # The normalized grid may contain an 8 m fallback without any source evidence.
        value, source = raw_terrain.get("cellSize"), "terrain.cellSize"
        if value is None:
            resolution = raw_terrain.get("resolution")
            world_min, world_max = raw_terrain.get("worldMin"), raw_terrain.get("worldMax")
            if (type(resolution) is int and resolution == rows == cols
                    and isinstance(world_min, (int, float)) and not isinstance(world_min, bool)
                    and isinstance(world_max, (int, float)) and not isinstance(world_max, bool)):
                value, source = (world_max - world_min) / resolution, "terrain.bounds_and_resolution"
    elif "cell_m" in grid:
        value = grid["cell_m"]
        source = "grid.cell_m" if grid is data.get("grid") else "terrain.cell_m"
    else:
        value, source = data.get("cell_m"), "cell_m"
    if value is not None and not isinstance(value, bool):
        try:
            size = float(value)
        except (TypeError, ValueError):
            pass
        else:
            if math.isfinite(size) and size > 0:
                return size, source
    return None, "assumed_8_m"


def find_buildable(data: dict, *, max_slope: float | None = None, min_side: int | None = None, top_k: int | None = None,
                   downwind_deg: float | None = None, save_id: str | None = None, run_id: str | None = None,
                   synthetic: bool | str | None = None, revision: str | None = None) -> dict:
    data = sc.normalize_snapshot(data)
    city_name = _city_from_data(data)
    grid = data.get("grid") or data.get("terrain") or {}
    elev = grid.get("elevation")
    if not elev:
        raise ValueError("input.grid.elevation 缺失")
    rows, cols = len(elev), len(elev[0])
    known_cell_m, cell_m_source = _sampling_scale(data, grid, rows, cols)
    cell_m = known_cell_m if known_cell_m is not None else 8.0
    x0 = float(grid.get("x0", 0.0))
    z0 = float(grid.get("z0", 0.0))
    th = data.get("thresholds") or {}
    core_slope = float(th.get("core_slope_pct", 6.0))
    terrace_slope = float(th.get("terrace_slope_pct", 12.0))
    hard_slope = float(max_slope) if max_slope is not None else terrace_slope
    core_limit = min(core_slope, hard_slope)
    terrace_limit = min(terrace_slope, hard_slope)
    max_slope = terrace_limit
    min_side = int(min_side if min_side is not None else th.get("min_side_cells", 12))
    top_k = int(top_k if top_k is not None else th.get("top_k", 5))
    if downwind_deg is None:
        wind_block = data.get("wind") if isinstance(data.get("wind"), dict) else {}
        raw_downwind = wind_block.get("downwind_deg")
        if raw_downwind is not None and not isinstance(raw_downwind, bool):
            try:
                downwind_deg = float(raw_downwind)
            except (TypeError, ValueError):
                downwind_deg = None
    if downwind_deg is not None:
        try:
            downwind_deg = float(downwind_deg)
        except (TypeError, ValueError):
            downwind_deg = None
    pol_grid_thr = float(th.get("pollution_grid_threshold", 0.05))
    # 与 source_contract 水域掩膜口径一致：默认水深 >0.05 m 即视为水域
    water_depth_thr = float(th.get("water_depth_m", th.get("water_depth_thr", 0.05)))
    conservative_buffer_m = 1000.0

    slope = _slope_grid(elev, cell_m)
    slope_given = grid.get("slope_pct")
    if slope_given:
        slope = slope_given

    water = [[False] * cols for _ in range(rows)]
    wd = grid.get("water_depth")
    wmask = grid.get("water")
    water_level = grid.get("water_level_m")
    for j in range(rows):
        for i in range(cols):
            if wd and wd[j][i] > water_depth_thr:
                water[j][i] = True
            elif wmask and wmask[j][i]:
                water[j][i] = True
            elif water_level is not None and elev[j][i] <= float(water_level):
                water[j][i] = True

    pollution_layers, pollution_samples, legacy_pollution_filters = _pollution_grids(
        grid, rows, cols, bool(data.get("_source_aligned")), pol_grid_thr
    )

    valid = [[False] * cols for _ in range(rows)]
    terrace_valid = [[False] * cols for _ in range(rows)]
    terrain_grades = {"core_flat": 0, "terrace_low_density": 0, "ecological_no_build": 0}
    rejected = {"out_of_bounds": 0, "water": 0, "slope": 0, "pollution_grid": 0 if legacy_pollution_filters else None,
                "pollution_buffer": 0, "excluded_rect": 0}

    sources = []
    for s in data.get("pollution_sources") or []:
        kind = str(s.get("kind", "industry")).lower()
        sx, sz = float(s.get("x", 0)), float(s.get("z", 0))
        rad = float(s.get("radius_m", POLLUTION_DEFAULTS.get(kind, 400.0)))
        # 水坝、核电站这类只有噪声，按基础缓冲退界，不套用空气污染的风向规则。
        sources.append((kind, sx, sz, rad, kind in AIR_KINDS and s.get("noise_only") is not True,
                        s.get("downwind_deg", downwind_deg)))

    excl = []
    for c in data.get("reserved_corridors") or []:
        if isinstance(c, dict) and c.get("rect"):
            excl.append(tuple(float(v) for v in c["rect"][:4]))
        elif isinstance(c, (list, tuple)) and len(c) >= 4:
            excl.append(tuple(float(v) for v in c[:4]))
    for r in data.get("exclude_rects") or []:
        if len(r) == 4:
            excl.append(tuple(float(v) for v in r))

    for j in range(rows):
        for i in range(cols):
            x = x0 + (i + 0.5) * cell_m
            z = z0 + (j + 0.5) * cell_m
            sval = slope[j][i]
            if sval <= core_slope:
                terrain_grades["core_flat"] += 1
            elif sval <= terrace_slope:
                terrain_grades["terrace_low_density"] += 1
            else:
                terrain_grades["ecological_no_build"] += 1
            if water[j][i]:
                rejected["water"] += 1
                continue
            if sval > terrace_limit:
                rejected["slope"] += 1
                continue
            if any(mat[j][i] > limit for mat, limit in legacy_pollution_filters):
                rejected["pollution_grid"] += 1
                continue
            blocked = False
            for (ex0, ez0, ex1, ez1) in excl:
                if ex0 <= x <= ex1 and ez0 <= z <= ez1:
                    blocked = True
                    break
            if blocked:
                rejected["excluded_rect"] += 1
                continue
            for kind, sx, sz, rad, airborne, source_wind in sources:
                d = math.hypot(x - sx, z - sz)
                if airborne and source_wind is None:
                    # 风向未知：空气污染源按 max(base_buf, 1000 m) 保守缓冲
                    if d < max(rad, conservative_buffer_m):
                        blocked = True
                        break
                    continue
                if d < rad:
                    blocked = True
                    break
                if airborne and source_wind is not None and d < rad * 1.25:
                    dx, dz = x - sx, z - sz
                    # direction toward which the wind blows (0°=north/+z, 90°=east/+x)
                    ang_cell = math.degrees(math.atan2(dx, dz)) % 360.0
                    diff = abs((ang_cell - float(source_wind) + 180.0) % 360.0 - 180.0)
                    if diff <= 35.0:
                        blocked = True
                        break
            if blocked:
                rejected["pollution_buffer"] += 1
                continue
            if sval <= core_limit:
                valid[j][i] = True
            else:
                terrace_valid[j][i] = True

    def _extract(mask: list[list[bool]], grade: str, density: str) -> list[dict]:
        found: list[dict] = []
        work = [[1 if v else 0 for v in row] for row in mask]
        for _ in range(top_k):
            rect = _largest_histogram_rect(work, min_side)
            if not rect:
                break
            j0, i0, j1, i1 = rect
            area = (j1 - j0 + 1) * (i1 - i0 + 1)
            slopes_in = [slope[j][i] for j in range(j0, j1 + 1) for i in range(i0, i1 + 1)]
            elev_in = [elev[j][i] for j in range(j0, j1 + 1) for i in range(i0, i1 + 1)]
            for j in range(j0, j1 + 1):
                for i in range(i0, i1 + 1):
                    work[j][i] = 0
            cols_r, rows_r = i1 - i0 + 1, j1 - j0 + 1
            width_m, depth_m = cols_r * cell_m, rows_r * cell_m
            geometric_upper_bound = None
            if known_cell_m is not None:
                geometric_upper_bound = (math.floor(width_m / ZONING_6X6_SIDE_M)
                                         * math.floor(depth_m / ZONING_6X6_SIDE_M))
            hotspots = {}
            for layer, mat in pollution_samples.items():
                value, peak_i, peak_j = max(
                    ((mat[j][i], i, j) for j in range(j0, j1 + 1) for i in range(i0, i1 + 1)),
                    key=lambda sample: sample[0],
                )
                if value > 0:
                    center_m = None if known_cell_m is None else [
                        r1(x0 + (peak_i + 0.5) * cell_m), r1(z0 + (peak_j + 0.5) * cell_m),
                    ]
                    hotspots[layer] = {"value": value, "sample_center_m": center_m}
            found.append({
                "rank": len(found) + 1,
                "terrain_grade": grade, "density_cap": density, "z_layer_default": "0m",
                "x0_m": r1(x0 + i0 * cell_m), "z0_m": r1(z0 + j0 * cell_m),
                "x1_m": r1(x0 + (i1 + 1) * cell_m), "z1_m": r1(z0 + (j1 + 1) * cell_m),
                "cols": cols_r, "rows": rows_r,
                "area_cells": area, "area_m2": r1(width_m * depth_m),
                "centroid_m": [r1(x0 + (i0 + i1 + 1) / 2 * cell_m), r1(z0 + (j0 + j1 + 1) / 2 * cell_m)],
                "mean_slope_pct": r1(sum(slopes_in) / len(slopes_in)),
                "max_slope_pct": r1(max(slopes_in)),
                "mean_elevation_m": r1(sum(elev_in) / len(elev_in)),
                "lots_6x6_est": None,
                "axis_aligned_48m_squares_upper_bound": geometric_upper_bound,
                "pollution_grid_status": sc.UNOBSERVABLE,
                "pollution_hotspots": hotspots,
            })
        return found

    candidates = _extract(valid, "core_flat", "normal")
    terrace_candidates = _extract(terrace_valid, "terrace_low_density", "low_density_only")

    valid_cells = sum(1 for row in valid for v in row if v)
    terrace_cells = sum(1 for row in terrace_valid for v in row if v)
    wind_known = downwind_deg is not None
    pollution_source_inventory = "OBSERVED" if sources else sc.UNOBSERVABLE
    # 桥逐源给风向时，个别污染源仍可能按风向未知处理。
    wide_buffer_sources = sum(airborne and wind is None for *_, airborne, wind in sources)
    pollution_buffer_mode = ("wind_unknown_conservative_1000m" if wide_buffer_sources or sources and not wind_known
                             else "downwind_known") if sources else "no_sources_unobservable"
    res = {
        "ok": True,
        "grid": {"cell_m": cell_m, "cell_m_source": cell_m_source, "x0": x0, "z0": z0,
                 "cols": cols, "rows": rows},
        "thresholds": {"core_slope_pct": core_slope, "terrace_slope_pct": terrace_slope,
                       "max_slope_pct": max_slope, "core_candidate_max_slope_pct": core_limit,
                       "min_side_cells": min_side, "top_k": top_k,
                       "pollution_grid_threshold": pol_grid_thr if legacy_pollution_filters else None,
                       "downwind_deg": downwind_deg,
                       "wind_known": wind_known, "wind_unknown_conservative_buffer_m": conservative_buffer_m,
                       "water_depth_m": water_depth_thr},
        "summary": {
            "total_cells": rows * cols, "valid_cells": valid_cells, "valid_pct": r1(100.0 * valid_cells / max(1, rows * cols)),
            "terrace_valid_cells": terrace_cells,
            "terrain_grades": terrain_grades,
            "terrain_classes": {"core_flat_max_slope_pct": core_slope,
                                "terrace_low_density_range_pct": [core_slope, terrace_slope],
                                "ecological_no_build_above_pct": terrace_slope},
            "candidates_found": len(candidates), "terrace_candidates_found": len(terrace_candidates),
            "pollution_sources": len(sources),
            "pollution_source_inventory": pollution_source_inventory,
            "pollution_grid": {
                "status": sc.UNOBSERVABLE, "manual_metric": "pollution_source_inventory",
                "manual_check_hint": POLLUTION_SITE_HINT, "layers": pollution_layers,
            },
            "pollution_buffer_mode": pollution_buffer_mode,
            "wind_unknown_conservative_buffer_applied": bool(wide_buffer_sources or sources and not wind_known),
            "best_area_cells": candidates[0]["area_cells"] if candidates else 0,
            "rejected": rejected,
        },
        "observability": sc.observability_for_script("find_buildable_zone"),
        "candidates": candidates,
        "terrace_candidates": terrace_candidates,
    }
    return _attach_identity(res, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="对地形、水域与环境作选址初筛，输出候选矩形 JSON（支持文件或 stdin）")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON 路径；省略或 - 表示 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    ap.add_argument("--max-slope", type=float, default=None, help="坡度硬上限百分比（默认 12=台地上限；≤6 核心平地，6–12 低密台地，>12 生态禁建）")
    ap.add_argument("--min-side", type=int, default=None, help="候选矩形最短边的地形采样格数（默认 12，米数随采样尺度变化）")
    ap.add_argument("--top-k", type=int, default=None, help="最多输出候选数（默认 5）")
    ap.add_argument("--downwind-deg", type=float, default=None, help="下风向角度（0=北，顺时针，风吹去的方向）")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（必填）")
    ap.add_argument("--run-id", default=None, help="本轮运行 ID（缺省自动生成）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；必填）")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与输入快照核对并原样输出）")
    ap.add_argument("--allow-legacy", action="store_true",
                    help="仅诊断：缺省身份场景显式放行，输出 diagnostic_only=true，不得作为正式审计成果")
    args = ap.parse_args(argv)
    data = load_json(args.input)
    ident_info = _resolve_cli_identity(data, args, auto_prefix="buildable")
    identity = ident_info["identity"]
    missing_only = bool(ident_info["missing"]) and not ident_info["conflicts"]
    legacy_bypass = bool(missing_only and args.allow_legacy)
    if ident_info["status"] != "OK" and not legacy_bypass:
        err = _identity_error_payload(identity, ident_info["errors"], ident_info["details"],
                                      ident_info["status"], diagnostic_only=bool(args.allow_legacy))
        dump_json(err, args.out)
        return 2
    res = find_buildable(data, max_slope=args.max_slope, min_side=args.min_side, top_k=args.top_k,
                         downwind_deg=args.downwind_deg, save_id=identity["save_id"], run_id=identity["run_id"],
                         synthetic=identity["synthetic"], revision=identity["revision"])
    if args.allow_legacy:
        res["legacy_diagnostic"] = True
        res["diagnostic_only"] = True
        res["identity"] = identity
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
