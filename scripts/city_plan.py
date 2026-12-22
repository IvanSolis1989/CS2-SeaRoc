#!/usr/bin/env python3
"""city_plan.py — 全城总规文件：校验、对比、出图输入、批准登记，以及按期展开成施工步骤。

文件：logs/plans/<proposal_id>.json 与同目录的 <proposal_id>.approval.json；演练放 logs/demo/plans/。
完整样例见 docs/examples/city-plan.sample.json。

约定
  - 坐标是世界坐标，单位米，x 向东，z 向北。nodes[].elev 与 z_layer 是相对地形的抬升；水中节点的正抬升从水面起算，
    跨水桥给几米到十几米即可，不用加上水深。
  - links[].control 是二次贝塞尔控制点，曲线不经过它，中点在 (起点 + 2×控制点 + 终点)/4。
  - grids[] 以 origin 为原点，xs/zs 是旋转前的局部坐标，angle_deg 从东向北（逆时针）为正。
    major_x/major_z 列出用 major 预制件的线，取值必须出现在 xs/zs 里。每段边的编号是
    <网格id>/x<列>/<段> 或 <网格id>/z<行>/<段>，从 0 起；设施的 link 可以引用它。
  - grids[].water_edges 记录过水的边：{"x0/3": [入水处, 出水处]}，单位是沿边的米数。validate 会按快照
    算好并给出可直接填入的值。water=skip 时这些边不修，water=bridge 时按桥 /build/grid 的规则拆成
    上坡、桥、下坡三段。写进方案是为了让展开结果只由已批准的文件决定。
  - prefabs 存各预制件的 /prefabs/info 响应原文，键为预制件名，方案用到的（含管线、步道、立交）都要有。缺字段报
    DATA_MISSING，不估算。预制立交的占地取响应里的 geometry.size；旧桥查不到立交，须换用能查的候选桥，不要手填。
  - facilities[].place：roadside（link + side + t）、shoreline（x, z）、free 或 interchange
    （x, z, rotation，rotation 必填）、stop（路边公交或有轨站牌，link + side + t，service 填 bus 或 tram）。
    side 按 link 从起点到终点的方向看；t 是沿 link 长度的比例。
  - facilities[].service：发电、变电、储能写 electricity，取水写 water，排污和污水处理写 sewage。这三类先于检查点施工，
    须有对应的能力读数；其余类别用词不限。
  - zones[].density 须与区划名里的 High、Medium、Low 一致。high 须先有 TIA 准入；高密住宅另受街坊数和人口增量限制，
    一期放不下就拆期。

phase_steps 返回的步骤：{seq, op_id, source, route, params, expect}
  - params 的键就是候选桥该路由读取的查询参数。路段用 <id>#<序号> 编号，长路会拆成多段。
  - roadside 设施输出 /build/place 加算好的坐标与朝向：桥的 /build/place/roadside 也是用同一公式算出位置后
    走同一放置流程，而它要的路段编号在施工中会变。
  - 分区政策另带 resolve：{"kind": "district", "polygon", "into": ["index", "version"]}。执行时用
    /districts 与 /districts/detail 按多边形找到分区，把编号补进 params。
  - 检查点步骤的 route 为 null：revision 加一、重采，full 体检为 NORMAL 才往下走。
  - expect.kind：net（from、to、mid）、building（at、rotation；岸边设施另有 tolerance_m）、interchange、
    transit_stop、transit_line、district、district_policy、zone、sim、checkpoint。

用法
  city_plan.py validate --plan P --snapshot S [--phase N] [--out F]
  city_plan.py compare --plans A B C [--snapshot S] [--out F]
  city_plan.py render-input --plan P --snapshot S [--out F]
  city_plan.py approve --plan P --phases 1 --approved-by 市长 --evidence "……"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import operator
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_road_hierarchy  # noqa: E402
import source_contract as sc  # noqa: E402
from _common import (CELL_M, clean_id, dist, dump_json, identity_of, load_json, norm_class, now_iso,  # noqa: E402
                     point_in_polygon, polyline_length, r1, validate_identity)
from audit_city_systems import (TIA_DEFAULT_BOOTSTRAP_MAX_POP, TIA_DEFAULT_HARD_PCT,  # noqa: E402
                                TIA_DEFAULT_MAX_BLOCKS)
from find_buildable_zone import _map_tiles  # noqa: E402

Point = tuple[float, float]
Path3 = tuple[Point, Point | None, Point]  # 起点、控制点（直线为 None）、终点

# 以下数值取自候选桥 RequestHandlers.Roads.cs 的 ConnectRoad。
SNAP_M = 8.0            # 默认吸附距离，只看平面距离
MIN_SEGMENT_M = 4.0
MAX_SEGMENT_M = 1500.0 - 2 * SNAP_M  # 桥按吸附后的长度判 1500 m，两端各留一个吸附距离
ELEVATION_RANGE_M = (-30.0, 60.0)
# RequestHandlers.Grid.cs 的过水规则。
WATER_DEPTH_M = 0.05
WATER_APPROACH_M, WATER_END_M, WATER_BRIDGE_ELEV_M = 45.0, 20.0, 5.0
SIM_RUN_MAX_HOURS = 96.0  # RequestHandlers.Meta.cs 的 SimRun
MAX_POLYGON_CORNERS = 32  # RequestHandlers.Meta.cs 的 CreateDistrict
SHORELINE_DEPTH_M = 0.2   # RequestHandlers.Placement.cs 的 PlaceShoreline
ROAD_ACCESS_M = 8.4       # 游戏 RoadConnectionSystem：建筑正面中点到路边超过它就接不上路

LEVEL_GAP_M = 5.0  # z_layer 每层相差 10 m，高差小于一半算同层
BUILT_OFFSET_M = 3.0  # 快照里的同名道路中段偏离不超过它，才算方案路段已建成；与 plan_executor 的回读容差一致
ZONE_REACH_M = 6 * CELL_M - CELL_M  # 地块最深 6 格；路离矩形再远就没有整格落进去

NETS = ("road", "track", "power", "pipe", "path")
PLACES = ("roadside", "shoreline", "free", "interchange", "stop")
LINE_TYPES = ("bus", "tram", "metro", "train")
UTILITY_READINGS = {"electricity": ("electricityMw", "transformerMw", "batteryMwh"), "water": ("waterCapacity",),
                    "sewage": ("sewageCapacity",)}
UTILITY_SERVICES = tuple(UTILITY_READINGS)
# 垃圾焚烧厂也发电；有这些读数的设施按本职归类，不要求写成 electricity。
OTHER_DUTY_KEYS = ("garbageCapacity", "garbageProcessing", "studentCapacity", "patientCapacity")
BLOCK_M2 = 160.0 * 160.0  # 网格外没有围合道路可数，按 160 m 见方估算街坊
CAPACITY_KEYS = ("electricityMw", "transformerMw", "batteryMwh", "waterCapacity", "sewageCapacity",
                 "studentCapacity", "patientCapacity", "ambulances", "garbageCapacity", "garbageProcessing",
                 "garbageTrucks", "maxWorkers", "upkeep")

# 施工顺序。车站先于轨道：connect 靠吸附到车站自带的轨道端头接通。
(R_INTERCHANGE, R_GATEWAY, R_TRUNK, R_GRID_MAJOR, R_STREET, R_GRID_MINOR, R_UTILITY, R_UTILITY_NET, R_CHECKPOINT,
 R_PUBLIC, R_STATION, R_DEPOT, R_TRACK, R_LINE, R_DISTRICT, R_ZONE, R_GROWTH) = range(17)


class DataMissing(ValueError):
    """方案里没有这项预制件数据；不估算。"""

    def __init__(self, field: str, prefab: str) -> None:
        super().__init__(f"DATA_MISSING: {field}")
        self.field, self.prefab = field, prefab


@dataclass(frozen=True)
class Piece:
    """一次 /build/road/connect 对应的路段。"""
    op_id: str
    base: str      # 拆段前的编号
    source: str
    phase: int
    net: str
    prefab: str
    road_class: str
    rank: int
    path: Path3
    e1: float
    e2: float

    @property
    def points(self) -> list[Point]:
        return _polyline(self.path)

    def elevation(self, fraction: float) -> float:
        return self.e1 + (self.e2 - self.e1) * fraction


# ------------------------------------------------------------------ 几何

def _bezier(path: Path3, t: float) -> Point:
    a, c, b = path
    if c is None:
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
    u = 1.0 - t
    return (u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1])


def _polyline(path: Path3) -> list[Point]:
    return [path[0], path[2]] if path[1] is None else [_bezier(path, i / 64) for i in range(65)]


def _length(path: Path3) -> float:
    return polyline_length(_polyline(path))


def _param(path: Path3, fraction: float) -> float:
    """沿长度的比例 → 贝塞尔参数。"""
    if path[1] is None:
        return fraction
    pts = _polyline(path)
    target, walked = fraction * polyline_length(pts), 0.0
    for i in range(64):
        step = dist(pts[i], pts[i + 1])
        if walked + step >= target:
            return (i + ((target - walked) / step if step else 0.0)) / 64
        walked += step
    return 1.0


def _subpath(path: Path3, t0: float, t1: float) -> Path3:
    """德卡斯特里奥细分：取 [t0, t1] 一段，仍是二次贝塞尔，拼接处位置与切线不变。"""
    a, c, b = path
    start, end = _bezier(path, t0), _bezier(path, t1)
    if c is None:
        return start, None, end
    wa, wc, wb = (1 - t0) * (1 - t1), t0 * (1 - t1) + t1 * (1 - t0), t0 * t1
    return start, (wa * a[0] + wc * c[0] + wb * b[0], wa * a[1] + wc * c[1] + wb * b[1]), end


def _frame(path: Path3, fraction: float) -> tuple[Point, Point]:
    """某处的位置和单位切线（沿起点到终点方向）。"""
    t = _param(path, fraction)
    a, c, b = path
    if c is None:
        dx, dz = b[0] - a[0], b[1] - a[1]
    else:
        dx = (1 - t) * (c[0] - a[0]) + t * (b[0] - c[0])
        dz = (1 - t) * (c[1] - a[1]) + t * (b[1] - c[1])
    size = math.hypot(dx, dz) or 1.0
    return _bezier(path, t), (dx / size, dz / size)


def _samples(points: list[Point], step: float) -> Iterator[tuple[Point, float]]:
    """沿折线不超过 step 取点，给出 (点, 长度比例)。"""
    total, walked = polyline_length(points) or 1.0, 0.0
    yield points[0], 0.0
    for p, q in zip(points, points[1:]):
        size = dist(p, q)
        n = max(1, math.ceil(size / step))
        for i in range(1, n + 1):
            yield (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n), (walked + size * i / n) / total
        walked += size


def _nearest(points: list[Point], p: Point) -> tuple[float, float]:
    """点到折线的距离，以及最近处的长度比例。"""
    total, walked = polyline_length(points) or 1.0, 0.0
    best = (math.inf, 0.0)
    for a, b in zip(points, points[1:]):
        dx, dz = b[0] - a[0], b[1] - a[1]
        sq = dx * dx + dz * dz
        t = 0.0 if sq == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / sq))
        gap = math.hypot(a[0] + dx * t - p[0], a[1] + dz * t - p[1])
        size = math.sqrt(sq)
        if gap < best[0]:
            best = (gap, (walked + size * t) / total)
        walked += size
    return best


def _hits_rect(a: Point, b: Point, rect: tuple[float, float, float, float]) -> bool:
    """线段与矩形（含边）是否相交。"""
    lo, hi = 0.0, 1.0
    for start, end, low, high in ((a[0], b[0], rect[0], rect[2]), (a[1], b[1], rect[1], rect[3])):
        delta = end - start
        if delta == 0:
            if not low <= start <= high:
                return False
            continue
        t0, t1 = sorted(((low - start) / delta, (high - start) / delta))
        lo, hi = max(lo, t0), min(hi, t1)
    return lo <= hi


def _cross(a: Point, b: Point, c: Point, d: Point) -> tuple[float, float] | None:
    """两线段交点在各自上的比例；平行或不相交返回 None。"""
    rx, rz, sx, sz = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    turn = rx * sz - rz * sx
    if turn == 0:
        return None
    qx, qz = c[0] - a[0], c[1] - a[1]
    t, u = (qx * sz - qz * sx) / turn, (qx * rz - qz * rx) / turn
    return (t, u) if 0 <= t <= 1 and 0 <= u <= 1 else None


def _clipped_area(polygon: list[Point], rect: tuple[float, float, float, float]) -> float:
    """凸多边形落在轴对齐矩形内的面积。"""
    for axis, limit, sign in ((0, rect[0], 1), (0, rect[2], -1), (1, rect[1], 1), (1, rect[3], -1)):
        kept: list[Point] = []
        for p, q in zip(polygon, polygon[1:] + polygon[:1]):
            inside, following = sign * (p[axis] - limit), sign * (q[axis] - limit)
            if inside >= 0:
                kept.append(p)
            if inside * following < 0:
                t = inside / (inside - following)
                kept.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        polygon = kept
    return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def _rect(values: list[float]) -> tuple[float, float, float, float]:
    x0, z0, x1, z1 = map(float, values)
    return min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1)


def _bbox(points: list[Point]) -> tuple[float, float, float, float]:
    xs, zs = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(zs), max(xs), max(zs)


def _xz(value: Any) -> Point:
    return float(value[0]), float(value[1])


def _r(value: float) -> float:
    return round(float(value), 3) + 0.0


# ------------------------------------------------------------------ 读取与格式检查

def load_plan(path: str | Path) -> dict[str, Any]:
    plan = load_json(str(path))
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        raise ValueError("BAD_PLAN: 总规文件须为 JSON 对象，且 schema_version=1")
    return plan


def plan_sha256(plan: dict[str, Any]) -> str:
    """方案内容指纹；run_id 与 revision 随重采变化，不计入。"""
    body = {k: v for k, v in plan.items() if k not in ("run_id", "revision")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _snapshot_sha256(snapshot: dict[str, Any]) -> str:
    # 与 capture_snapshot.write_snapshot 落盘的字节一致。
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _is_xz(v: Any) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(map(_is_num, v))


def _is_polygon(v: Any) -> bool:
    return isinstance(v, list) and len(v) >= 3 and all(map(_is_xz, v))


def _is_axis(v: Any) -> bool:
    return (isinstance(v, list) and len(v) >= 2 and all(map(_is_num, v))
            and all(a < b for a, b in zip(v, v[1:])))


def _is_share(v: Any) -> bool:
    return _is_num(v) and 0 <= v <= 1


def _one_of(*allowed: str) -> Any:
    return lambda v: isinstance(v, str) and v in allowed


def _is_policies(v: Any) -> bool:
    return isinstance(v, list) and all(
        isinstance(p, dict) and _is_text(p.get("name")) and isinstance(p.get("active", True), bool)
        and _is_num(p.get("adjustment", 0)) for p in v)


def _named_density(zone: str) -> str | None:
    """区划名里写明的密度。LowRent（低租金住房）里的 Low 不是密度。"""
    if "high" in zone.lower():
        return "high"
    found = re.search(r"(?<![a-z])(low|medium)(?![a-z]|\s*rent)", zone.lower())
    return found[1] if found else None


def _is_dense_housing(zone: dict[str, Any]) -> bool:
    """商业、办公、工业高密不受住宅的街坊和人口上限约束；认不出类别的按住宅从严。"""
    name = zone["zone"].lower()
    return zone["density"] == "high" and (any(word in name for word in ("residential", "housing", "mixed"))
                                          or not any(word in name for word in ("commercial", "office", "industrial")))


def _line_stops(line: dict[str, Any]) -> list[str]:
    """桥会去掉末尾重复的首站。"""
    stops = line["stops"]
    return stops[:-1] if len(stops) >= 3 and stops[0] == stops[-1] else stops


def _is_water_edges(v: Any) -> bool:
    return isinstance(v, dict) and all(_is_xz(span) and span[0] <= span[1] for span in v.values())


_REQUIRED = {
    "phases": {"no": _is_int},
    "nodes": {"x": _is_num, "z": _is_num},
    "links": {"net": _one_of(*NETS), "prefab": _is_text, "from": _is_text, "to": _is_text},
    "grids": {"origin": _is_xz, "xs": _is_axis, "zs": _is_axis, "minor": _is_text},
    "facilities": {"service": _is_text, "place": _one_of(*PLACES)},
    "transit": {"type": _one_of(*LINE_TYPES), "stops": lambda v: isinstance(v, list) and all(map(_is_text, v))},
    "districts": {"polygon": lambda v: _is_polygon(v) and len(v) <= MAX_POLYGON_CORNERS},
    "zones": {"zone": _is_text, "density": _one_of("low", "medium", "high"),
              "rect": lambda v: isinstance(v, list) and len(v) == 4 and all(map(_is_num, v))
              and abs(v[2] - v[0]) >= CELL_M and abs(v[3] - v[1]) >= CELL_M},
    "reserves": {"kind": _one_of("waterfront", "green", "corridor"), "polygon": _is_polygon},
}
_OPTIONAL = {
    "phases": {"population_add_max": lambda v: type(v) is int and v >= 0,
               "growth_window_hours": lambda v: _is_num(v) and v >= 0},
    "nodes": {"elev": lambda v: _is_num(v) and ELEVATION_RANGE_M[0] <= v <= ELEVATION_RANGE_M[1], "gateway": _is_text},
    "links": {"control": _is_xz, "z_layer": lambda v: v in sc.Z_LAYER_OFFSETS_M,
              "class": _one_of("expressway", "arterial", "collector", "local")},
    "grids": {"angle_deg": _is_num, "major": _is_text, "water": _one_of("skip", "bridge"),
              "water_edges": _is_water_edges,
              "major_x": lambda v: isinstance(v, list) and all(map(_is_num, v)),
              "major_z": lambda v: isinstance(v, list) and all(map(_is_num, v))},
    "facilities": {"rotation": _is_num, "prefab": _is_text, "link": _is_text},
    "transit": {"depot": _is_text, "name": lambda v: _is_text(v) and len(v) <= 64},
    "districts": {"policies": _is_policies},
    "reserves": {"z_layer": lambda v: v in sc.Z_LAYER_OFFSETS_M},
}


def _format_errors(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """字段、编号和引用检查。几何展开以这里通过为前提。"""
    errors: list[dict[str, Any]] = []

    def bad(code: str, message: str, item: Any = None) -> None:
        errors.append({"code": code, "ids": [item] if item is not None else [], "phase": None, "message": message})

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(plan.get("proposal_id") or "")):
        bad("BAD_FIELD", "proposal_id 会用作文件名，只能含字母、数字、点、下划线和连字符")
    for code in validate_identity(identity_of(plan)):
        bad("BAD_FIELD", f"方案身份不完整：{code}")
    prefabs = plan.get("prefabs", {})
    if not isinstance(prefabs, dict) or not all(isinstance(info, dict) for info in prefabs.values()):
        bad("BAD_FIELD", "prefabs 须为对象：预制件名 → /prefabs/info 响应")
        return errors
    for name in _REQUIRED:
        items = plan.get(name, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            bad("BAD_FIELD", f"{name} 须为对象数组")
    if errors:
        return errors

    phases = [p.get("no") for p in plan.get("phases", [])]
    if not phases or phases != list(range(1, len(phases) + 1)):
        bad("BAD_FIELD", "phases[].no 须从 1 起连续编号")
    seen: set[str] = set()
    for name, required in _REQUIRED.items():
        for i, item in enumerate(plan.get(name, [])):
            label = item.get("id") if name != "phases" else f"phase:{item.get('no')}"
            if not _is_text(label) or "#" in label or "/" in label:
                bad("BAD_FIELD", f"{name}[{i}].id 不能为空，也不能含 # 或 /")
                continue
            if label in seen:
                bad("DUPLICATE_ID", f"编号 {label} 重复", label)
            seen.add(label)
            for field, valid in required.items():
                if not valid(item.get(field)):
                    bad("BAD_FIELD", f"{label}.{field} 缺失或取值无效：{item.get(field)!r}", label)
            for field, valid in _OPTIONAL.get(name, {}).items():
                if item.get(field) is not None and not valid(item[field]):
                    bad("BAD_FIELD", f"{label}.{field} 取值无效：{item[field]!r}", label)
            if name not in ("phases", "nodes", "reserves") and item.get("phase") not in phases:
                bad("BAD_FIELD", f"{label}.phase 不在 phases 里：{item.get('phase')!r}", label)
    if errors:
        return errors

    nodes = {n["id"] for n in plan.get("nodes", [])}
    for link in plan.get("links", []):
        for end in ("from", "to"):
            if link[end] not in nodes:
                bad("UNKNOWN_REF", f"{link['id']}.{end} 引用的节点 {link[end]} 不存在", link["id"])
    edges = {link["id"]: link["net"] for link in plan.get("links", [])}
    for grid in plan.get("grids", []):
        keys = [key for key, *_ in _grid_edges(grid)]
        edges.update({f"{grid['id']}/{key}": "road" for key in keys})
        for axis, field in (("xs", "major_x"), ("zs", "major_z")):
            for value in grid.get(field) or []:
                if value not in grid[axis]:
                    bad("BAD_FIELD", f"{grid['id']}.{field} 的 {value} 不在 {axis} 里", grid["id"])
        if (grid.get("major_x") or grid.get("major_z")) and not grid.get("major"):
            bad("BAD_FIELD", f"{grid['id']} 列了 major_x/major_z，但没有 major 预制件", grid["id"])
        for key in set(grid.get("water_edges") or {}) - set(keys):
            bad("UNKNOWN_REF", f"{grid['id']}.water_edges 的 {key} 不是这个网格的边", grid["id"])
    facilities = {f["id"]: f for f in plan.get("facilities", [])}
    for f in facilities.values():
        beside = f["place"] in ("roadside", "stop")
        if beside and (f.get("side") not in ("left", "right") or not _is_share(f.get("t")) or not f.get("link")):
            bad("BAD_FIELD", f"{f['id']} 沿路放置，须给 link、side（left/right）和 t（0–1）", f["id"])
        if not beside and not (_is_num(f.get("x")) and _is_num(f.get("z"))):
            bad("BAD_FIELD", f"{f['id']} 须给 x、z", f["id"])
        if f["place"] in ("free", "interchange") and not _is_num(f.get("rotation")):
            bad("BAD_FIELD", f"{f['id']} 须给 rotation：正面朝向，0 朝北（+z），90 朝东（+x）", f["id"])
        if f["place"] == "stop" and f["service"] not in ("bus", "tram"):
            bad("BAD_FIELD", f"{f['id']} 是路边站牌，service 须为 bus 或 tram", f["id"])
        if f["place"] != "stop" and not f.get("prefab"):
            bad("BAD_FIELD", f"{f['id']}.prefab 缺失", f["id"])
        if f.get("link") is not None and edges.get(f["link"]) != "road":
            bad("UNKNOWN_REF", f"{f['id']}.link 引用的道路 {f['link']} 不存在", f["id"])
    for line in plan.get("transit", []):
        for ref in [*line["stops"], *([line["depot"]] if line.get("depot") else [])]:
            if ref not in facilities:
                bad("UNKNOWN_REF", f"{line['id']} 引用的设施 {ref} 不存在", line["id"])
        stops = _line_stops(line)
        if not 2 <= len(stops) <= 100:
            bad("BAD_FIELD", f"{line['id']} 须有 2–100 个站", line["id"])
        elif any(a == b for a, b in zip(stops, stops[1:] + stops[:1])):
            bad("BAD_FIELD", f"{line['id']} 的相邻两站（含首尾）不能是同一站，桥会拒绝", line["id"])
        for ref in line["stops"]:
            stop = facilities.get(ref, {})
            if stop.get("place") == "stop" and stop["service"] != line["type"]:
                bad("BAD_FIELD", f"{line['id']} 是 {line['type']} 线，不能停 {stop['service']} 站牌 {ref}", line["id"])
    for zone in plan.get("zones", []):
        named = _named_density(zone["zone"])
        if named and named != zone["density"]:
            bad("ZONE_DENSITY_MISMATCH", f"{zone['id']} 的区划名 {zone['zone']} 是 {named} 密度，density 却写 {zone['density']}",
                zone["id"])
    return errors


# ------------------------------------------------------------------ 展开

def _grid_edges(grid: dict[str, Any]) -> Iterator[tuple[str, bool, Point, Point]]:
    """逐边给出 (编号, 是否主线, 起点, 终点)，坐标已旋转平移到世界坐标。"""
    ox, oz = _xz(grid["origin"])
    angle = math.radians(float(grid.get("angle_deg") or 0))
    cos, sin = math.cos(angle), math.sin(angle)

    def world(x: float, z: float) -> Point:
        return _r(ox + x * cos - z * sin), _r(oz + x * sin + z * cos)

    xs, zs = grid["xs"], grid["zs"]
    for i, x in enumerate(xs):
        for j in range(len(zs) - 1):
            yield f"x{i}/{j}", x in (grid.get("major_x") or []), world(x, zs[j]), world(x, zs[j + 1])
    for i, z in enumerate(zs):
        for j in range(len(xs) - 1):
            yield f"z{i}/{j}", z in (grid.get("major_z") or []), world(xs[j], z), world(xs[j + 1], z)


def _bridge_marks(length: float, span: list[float]) -> tuple[float, float] | None:
    """桥 /build/grid 的规则：入水前 45 m 起坡，离两端至少 20 m；放不下返回 None。"""
    s1 = max(WATER_END_M, span[0] - WATER_APPROACH_M)
    s2 = min(length - WATER_END_M, span[1] + WATER_APPROACH_M)
    return (s1, s2) if s2 - s1 >= MIN_SEGMENT_M and length - s2 >= MIN_SEGMENT_M else None


def _link_path(plan: dict[str, Any], link: dict[str, Any]) -> tuple[Path3, float, float]:
    nodes = {n["id"]: n for n in plan["nodes"]}
    a, b = nodes[link["from"]], nodes[link["to"]]
    control = _xz(link["control"]) if link.get("control") else None
    return ((float(a["x"]), float(a["z"])), control, (float(b["x"]), float(b["z"]))), \
        float(a.get("elev") or 0), float(b.get("elev") or 0)


def _expand(plan: dict[str, Any]) -> list[Piece]:
    """所有分期的路段，按 (分期, 施工顺序) 排列。"""
    pieces: list[Piece] = []

    def cut(base: str, source: str, phase: int, net: str, prefab: str, road_class: str, rank: int,
            path: Path3, stations: list[tuple[float, float]]) -> None:
        """stations 是 (沿长度比例, 抬升) 的分界点；相邻两点之间再按长度上限等分。"""
        number, total = 0, _length(path)
        for (f0, e0), (f1, e1) in zip(stations, stations[1:]):
            n = max(1, math.ceil((f1 - f0) * total / MAX_SEGMENT_M - 1e-9))
            for k in range(n):
                g0, g1 = f0 + (f1 - f0) * k / n, f0 + (f1 - f0) * (k + 1) / n
                number += 1
                pieces.append(Piece(f"{base}#{number}", base, source, phase, net, prefab, road_class, rank,
                                    _subpath(path, _param(path, g0), _param(path, g1)),
                                    e0 + (e1 - e0) * k / n, e0 + (e1 - e0) * (k + 1) / n))

    gateways = {n["id"] for n in plan.get("nodes", []) if n.get("gateway")}
    for link in plan.get("links", []):
        path, e1, e2 = _link_path(plan, link)
        road_class = link.get("class") or norm_class(link["prefab"])
        rank = {"track": R_TRACK, "power": R_UTILITY_NET, "pipe": R_UTILITY_NET}.get(link["net"], R_STREET)
        if link["net"] == "road" and gateways & {link["from"], link["to"]}:
            rank = R_GATEWAY
        elif link["net"] == "road" and road_class in ("expressway", "arterial"):
            rank = R_TRUNK
        cut(link["id"], link["id"], link["phase"], link["net"], link["prefab"], road_class, rank,
            path, [(0.0, e1), (1.0, e2)])
    for grid in plan.get("grids", []):
        wet = grid.get("water_edges") or {}
        for key, major, a, b in _grid_edges(grid):
            prefab = grid["major"] if major else grid["minor"]
            road_class = norm_class(prefab)
            if road_class == "unknown":
                road_class = "arterial" if major else "local"
            stations = [(0.0, 0.0), (1.0, 0.0)]
            if key in wet:
                if grid.get("water", "skip") == "skip":
                    continue
                length = dist(a, b)
                marks = _bridge_marks(length, wet[key])
                if marks:  # 放不下时保持平路，由 validate 报错
                    stations[1:1] = [(s / length, WATER_BRIDGE_ELEV_M) for s in marks]
            cut(f"{grid['id']}/{key}", grid["id"], grid["phase"], "road", prefab, road_class,
                R_GRID_MAJOR if major else R_GRID_MINOR, (a, None, b), stations)
    return sorted(pieces, key=lambda p: (p.phase, p.rank))


class _Nearby:
    """按 256 m 方格登记折线，查某点吸附距离内的条目。"""
    BUCKET = 256.0

    def __init__(self) -> None:
        self._lines: list[tuple[Any, list[Point], float]] = []
        self._buckets: dict[tuple[int, int], set[int]] = defaultdict(set)

    def add(self, key: Any, points: list[Point]) -> None:
        index = len(self._lines)
        self._lines.append((key, points, polyline_length(points) or 1.0))
        for a, b in zip(points, points[1:]):
            for bucket in self._cells(a, b):
                self._buckets[bucket].add(index)

    def _cell(self, value: float) -> int:
        return math.floor(value / self.BUCKET)

    def _cells(self, a: Point, b: Point) -> Iterator[tuple[int, int]]:
        x0, z0, x1, z1 = _bbox([a, b])
        for i in range(self._cell(x0 - SNAP_M), self._cell(x1 + SNAP_M) + 1):
            for j in range(self._cell(z0 - SNAP_M), self._cell(z1 + SNAP_M) + 1):
                yield i, j

    def close(self, p: Point) -> list[tuple[Any, float, float]]:
        """返回 [(条目, 距离, 最近处的长度比例)]。"""
        found = []
        for index in sorted(self._buckets.get((self._cell(p[0]), self._cell(p[1])), ())):
            key, points, _ = self._lines[index]
            gap, fraction = _nearest(points, p)
            if gap < SNAP_M:
                found.append((key, gap, fraction))
        return found

    def at(self, p: Point) -> list[tuple[Any, float]]:
        """返回 [(条目, 最近处的长度比例)]。"""
        return [(key, fraction) for key, _, fraction in self.close(p)]

    def crossings(self, points: list[Point]) -> list[tuple[Any, float, float]]:
        """与折线平面相交的条目：[(条目, 交点在折线上的长度比例, 在条目上的长度比例)]。"""
        found, walked, total = [], 0.0, polyline_length(points) or 1.0
        for a, b in zip(points, points[1:]):
            size, box = dist(a, b), _bbox([a, b])
            for index in sorted(set().union(*(self._buckets.get(cell, ()) for cell in self._cells(a, b)))):
                key, line, length = self._lines[index]
                passed = 0.0
                for c, d in zip(line, line[1:]):
                    step = dist(c, d)
                    if (max(c[0], d[0]) >= box[0] and min(c[0], d[0]) <= box[2]
                            and max(c[1], d[1]) >= box[1] and min(c[1], d[1]) <= box[3]):
                        hit = _cross(a, b, c, d)
                        if hit:
                            found.append((key, (walked + size * hit[0]) / total, (passed + step * hit[1]) / length))
                    passed += step
            walked += size
        return found


def _build_order(pieces: list[Piece]) -> list[Piece]:
    """端点落在另一条路中段的，要等那条路先修好才能接上。"""
    nearby: dict[str, _Nearby] = defaultdict(_Nearby)
    for i, piece in enumerate(pieces):
        nearby[piece.net].add(i, piece.points)
    done: set[int] = set()
    order: list[Piece] = []

    def emit(i: int) -> None:
        if i in done:
            return
        done.add(i)
        for end in (pieces[i].path[0], pieces[i].path[2]):
            for host, _ in nearby[pieces[i].net].at(end):
                ends = pieces[host].path[0], pieces[host].path[2]
                if host > i and min(dist(end, e) for e in ends) >= SNAP_M:
                    emit(host)
        order.append(pieces[i])

    for i in range(len(pieces)):
        emit(i)
    return order


def _prefab_number(plan: dict[str, Any], name: str, *keys: str) -> float:
    value: Any = plan.get("prefabs", {}).get(name)
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    # 占地、宽度、最大坡度都不可能是 0；读到 0 等同没读到。
    if not _is_num(value) or value <= 0:
        raise DataMissing(f"prefabs[{name}].{'.'.join(keys)}", name)
    return float(value)


@dataclass(frozen=True)
class Site:
    at: Point
    rotation: float
    size: tuple[float, float]  # 宽（沿正面）、深

    @property
    def front(self) -> Point:
        turn = math.radians(self.rotation)
        return self.at[0] + math.sin(turn) * self.size[1] / 2, self.at[1] + math.cos(turn) * self.size[1] / 2

    def cells(self) -> Iterator[Point]:
        """占地内按不超过 8 m 取点，含四角。"""
        turn = math.radians(self.rotation)
        nx, nz = (max(1, math.ceil(side / CELL_M)) for side in self.size)
        for i in range(nx + 1):
            for j in range(nz + 1):
                u, v = self.size[0] * (i / nx - 0.5), self.size[1] * (j / nz - 0.5)
                yield (self.at[0] + u * math.cos(turn) + v * math.sin(turn),
                       self.at[1] - u * math.sin(turn) + v * math.cos(turn))


def _roads_by_id(plan: dict[str, Any]) -> dict[str, tuple[int, str, Path3]]:
    """设施可以引用的道路：整条 link 或网格的一段边 → (分期, 预制件, 路径)。"""
    out = {link["id"]: (link["phase"], link["prefab"], _link_path(plan, link)[0]) for link in plan.get("links", [])}
    for grid in plan.get("grids", []):
        for key, major, a, b in _grid_edges(grid):
            out[f"{grid['id']}/{key}"] = (grid["phase"], grid["major"] if major else grid["minor"], (a, None, b))
    return out


def _site(plan: dict[str, Any], facility: dict[str, Any], roads: dict[str, tuple[int, str, Path3]]) -> Site:
    """设施中心、朝向与占地。沿路位置按桥 PlaceRoadside 的公式计算。"""
    place, prefab = facility["place"], facility.get("prefab")
    size = (0.0, 0.0)
    if place == "interchange":
        size = _prefab_number(plan, prefab, "geometry", "size", "x"), _prefab_number(plan, prefab, "geometry", "size", "z")
    elif place != "stop":
        lot = ("building", "lotMeters")
        size = _prefab_number(plan, prefab, *lot, "width"), _prefab_number(plan, prefab, *lot, "depth")
    if place not in ("roadside", "stop"):
        # 岸边设施的朝向由桥按岸线算，这里的 0 只是占位。
        return Site((float(facility["x"]), float(facility["z"])), float(facility.get("rotation") or 0), size)
    _, road_prefab, path = roads[facility["link"]]
    (x, z), (tx, tz) = _frame(path, float(facility["t"]))
    nx, nz = (-tz, tx) if facility["side"] == "left" else (tz, -tx)
    gap = _prefab_number(plan, road_prefab, "network", "width") / 2 + size[1] / 2
    return Site((x + nx * gap, z + nz * gap), math.degrees(math.atan2(-nx, -nz)), size)


def _facility_rank(plan: dict[str, Any], facility: dict[str, Any]) -> int:
    if facility["place"] == "interchange":
        return R_INTERCHANGE
    if facility["service"] in UTILITY_SERVICES:
        return R_UTILITY
    if facility["place"] == "stop" or any(facility["id"] in line["stops"] for line in plan.get("transit", [])):
        return R_STATION
    if any(facility["id"] == line.get("depot") for line in plan.get("transit", [])):
        return R_DEPOT
    return R_PUBLIC


def _net_step(piece: Piece) -> dict[str, Any]:
    (x1, z1), control, (x2, z2) = piece.path
    params: dict[str, Any] = {"prefab": piece.prefab, "x1": _r(x1), "z1": _r(z1), "x2": _r(x2), "z2": _r(z2)}
    if control:
        params.update(cx=_r(control[0]), cz=_r(control[1]))
    if piece.e1 or piece.e2:
        params.update(e1=_r(piece.e1), e2=_r(piece.e2))
    chord = dist(piece.path[0], piece.path[2])
    if chord <= SNAP_M:  # 默认吸附会把两端吸到同一个路口，桥直接拒绝
        params["snap"] = _r(chord / 2)
    mid = _bezier(piece.path, 0.5)
    return {"op_id": piece.op_id, "source": piece.source, "route": "/build/road/connect", "params": params,
            "expect": {"kind": "net", "prefab": piece.prefab, "from": [_r(x1), _r(z1)], "to": [_r(x2), _r(z2)],
                       "mid": [_r(mid[0]), _r(mid[1])]}}


def _facility_step(plan: dict[str, Any], facility: dict[str, Any], site: Site) -> dict[str, Any]:
    place, prefab = facility["place"], facility.get("prefab")
    at = [_r(site.at[0]), _r(site.at[1])]
    params: dict[str, Any] = {"x": at[0], "z": at[1]}
    if prefab:
        params["prefab"] = prefab
    if place == "stop":
        route, params["type"] = "/transit/stops/place", facility["service"]
        expect = {"kind": "transit_stop", "type": facility["service"], "at": at}
    elif place == "shoreline":
        # 桥在半对角线范围内找岸线，再加预制件自带的前后偏移。
        offset = ((plan["prefabs"][prefab].get("placement") or {}).get("offset") or {}).get("z") or 0
        route = "/build/place/shoreline"
        expect = {"kind": "building", "prefab": prefab, "at": at,
                  "tolerance_m": r1(math.hypot(*site.size) / 2 + abs(offset))}
    else:
        route, params["rotation"] = "/build/place", _r(site.rotation)
        expect = {"kind": "interchange" if place == "interchange" else "building", "prefab": prefab, "at": at,
                  "rotation": params["rotation"]}
    return {"op_id": facility["id"], "source": facility["id"], "route": route, "params": params, "expect": expect}


def phase_steps(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """把一期展开成有序步骤。只依赖方案文件，同一份批准过的方案每次展开结果相同。"""
    errors = _format_errors(plan)
    if errors:
        raise ValueError(f"BAD_PLAN: {errors[0]['message']}（共 {len(errors)} 处）")
    spec = next((p for p in plan["phases"] if p["no"] == phase), None)
    if spec is None:
        raise ValueError(f"UNKNOWN_PHASE: 方案里没有第 {phase} 期")

    def mine(name: str) -> list[dict[str, Any]]:
        return [item for item in plan.get(name, []) if item["phase"] == phase]

    ranked: list[tuple[int, dict[str, Any]]] = []
    top = 0
    for piece in _build_order([p for p in _expand(plan) if p.phase == phase]):
        # 为接入点提前的路段沿用当前位置的次序，稳定排序不会再把它挪回去。
        top = max(top, piece.rank)
        ranked.append((top, _net_step(piece)))
    roads = _roads_by_id(plan)
    sites = {f["id"]: _site(plan, f, roads) for f in plan.get("facilities", [])}
    for facility in mine("facilities"):
        ranked.append((_facility_rank(plan, facility), _facility_step(plan, facility, sites[facility["id"]])))
    for line in mine("transit"):
        stops = [[_r(sites[ref].at[0]), _r(sites[ref].at[1])] for ref in _line_stops(line)]
        name = line.get("name") or line["id"]
        params = {"type": line["type"], "name": name, "stops": ";".join(f"{x},{z}" for x, z in stops)}
        reach = max(math.hypot(*sites[ref].size) / 2 for ref in line["stops"])
        if reach > 60:  # 桥默认在 60 m 内找站台，大车站的站台可能更远
            params["snapRadius"] = math.ceil(reach)
        ranked.append((R_LINE, {"op_id": line["id"], "source": line["id"], "route": "/transit/lines/create",
                                "params": params, "expect": {"kind": "transit_line", "type": line["type"],
                                                             "name": name, "stops": stops}}))
    for district in mine("districts"):
        polygon = [[_r(x), _r(z)] for x, z in district["polygon"]]
        if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1])) < 0:
            polygon.reverse()  # 桥要求逆时针
        ranked.append((R_DISTRICT, {
            "op_id": district["id"], "source": district["id"], "route": "/build/district",
            "params": {"nodes": ";".join(f"{x},{z}" for x, z in polygon)},
            "expect": {"kind": "district", "polygon": polygon}}))
        for i, policy in enumerate(district.get("policies") or [], 1):
            params = {"name": policy["name"], "active": policy.get("active", True)}
            if "adjustment" in policy:
                params["adjustment"] = policy["adjustment"]
            ranked.append((R_DISTRICT, {
                "op_id": f"{district['id']}#{i}", "source": district["id"], "route": "/district/policies/set",
                "params": params, "expect": {"kind": "district_policy", "polygon": polygon, **params},
                "resolve": {"kind": "district", "polygon": polygon, "into": ["index", "version"]}}))
    for zone in mine("zones"):
        x1, z1, x2, z2 = map(_r, _rect(zone["rect"]))
        ranked.append((R_ZONE, {
            "op_id": zone["id"], "source": zone["id"], "route": "/build/zone",
            "params": {"zone": zone["zone"], "x1": x1, "z1": z1, "x2": x2, "z2": z2},
            "expect": {"kind": "zone", "zone": zone["zone"], "rect": [x1, z1, x2, z2]}}))
    hours, k = float(spec.get("growth_window_hours") or 0), 0
    while hours > 1e-9:
        run, k = min(hours, SIM_RUN_MAX_HOURS), k + 1
        ranked.append((R_GROWTH, {"op_id": f"growth#{k}", "source": f"phase:{phase}", "route": "/sim/run",
                                  "params": {"hours": _r(run)}, "expect": {"kind": "sim", "hours": _r(run)}}))
        hours -= run
    if any(rank > R_CHECKPOINT for rank, _ in ranked):
        ranked.append((R_CHECKPOINT, {"op_id": "checkpoint", "source": f"phase:{phase}", "route": None, "params": {},
                                      "expect": {"kind": "checkpoint", "build_scope": "NORMAL"}}))
    ranked.sort(key=lambda item: item[0])
    return [{"seq": i, **step} for i, (_, step) in enumerate(ranked, 1)]


def high_density_blocks(plan: dict[str, Any], phase: int) -> int:
    """本期高密住宅覆盖的街坊数。

    网格内每个被盖到的单元算 1 个，只盖到四周路面的不算；网格外没有围合道路可数，按面积除以 160 m×160 m 向上取整估算。
    """
    def half(grid: dict[str, Any], major: bool) -> float:
        try:
            return _prefab_number(plan, grid["major"] if major else grid["minor"], "network", "width") / 2
        except DataMissing:
            return 0.0  # 缺宽度由 validate 报错；按路中线算只会多数，不会少数

    cells: set[tuple[str, int, int]] = set()
    loose = 0
    for zone in plan.get("zones", []):
        if zone["phase"] != phase or not _is_dense_housing(zone):
            continue
        x0, z0, x1, z1 = _rect(zone["rect"])
        rest = (x1 - x0) * (z1 - z0)
        for grid in plan.get("grids", []):
            if grid["phase"] > phase:
                continue
            (ox, oz), turn = _xz(grid["origin"]), math.radians(float(grid.get("angle_deg") or 0))
            corners = [((x - ox) * math.cos(turn) + (z - oz) * math.sin(turn),
                        (z - oz) * math.cos(turn) - (x - ox) * math.sin(turn))
                       for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
            xs = [(x, half(grid, x in (grid.get("major_x") or []))) for x in grid["xs"]]
            zs = [(z, half(grid, z in (grid.get("major_z") or []))) for z in grid["zs"]]
            rest -= _clipped_area(corners, (xs[0][0] - xs[0][1], zs[0][0] - zs[0][1],
                                            xs[-1][0] + xs[-1][1], zs[-1][0] + zs[-1][1]))
            for i, ((west, w), (east, e)) in enumerate(zip(xs, xs[1:])):
                for j, ((south, s), (north, n)) in enumerate(zip(zs, zs[1:])):
                    if (west + w < east - e and south + s < north - n and
                            _clipped_area(corners, (west + w, south + s, east - e, north - n)) >= CELL_M ** 2):
                        cells.add((grid["id"], i, j))
        if rest >= CELL_M ** 2:
            loose += math.ceil(rest / BLOCK_M2)
    return len(cells) + loose


# ------------------------------------------------------------------ 校验

class _Report:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    @staticmethod
    def _entry(code: str, message: str, ids: Any, phase: int | None, extra: dict[str, Any]) -> dict[str, Any]:
        return {"code": code, "ids": list(dict.fromkeys(ids)), "phase": phase, "message": message, **extra}

    def error(self, code: str, message: str, ids: Any = (), phase: int | None = None, **extra: Any) -> None:
        self.errors.append(self._entry(code, message, ids, phase, extra))

    def warn(self, code: str, message: str, ids: Any = (), phase: int | None = None, **extra: Any) -> None:
        self.warnings.append(self._entry(code, message, ids, phase, extra))


def _water_depth(terrain: dict[str, Any], p: Point) -> float:
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    col, row = (min(res - 1, max(0, int((v - low) / cell))) for v in p)
    return float(terrain["waterDepths"][row * res + col] or 0)


def _surface(terrain: dict[str, Any], p: Point, elev: float) -> float | None:
    """路端的绝对高程。没有吸附且抬升大于 0 的端点从水面起算（游戏 CourseHeightData.InitializeCoursePos）。"""
    ground = sc._terrain_height_at(terrain, *p)[0]
    return None if ground is None else ground + elev + (_water_depth(terrain, p) if elev > 0 else 0.0)


def _shore_cells(terrain: dict[str, Any], p: Point, radius: float) -> set[bool]:
    """p 周围 radius 米内的采样格有哪几种：True 是水，False 是陆。"""
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    spans = [range(max(0, math.floor((v - radius - low) / cell)), min(res - 1, math.floor((v + radius - low) / cell)) + 1)
             for v in p]
    found = set()
    for row in spans[1]:
        for col in spans[0]:
            gaps = [max(low + i * cell - v, v - low - (i + 1) * cell, 0.0) for i, v in ((col, p[0]), (row, p[1]))]
            if math.hypot(*gaps) < radius:
                found.add(float(terrain["waterDepths"][row * res + col]) > SHORELINE_DEPTH_M)
    return found


def _usable_terrain(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    terrain = snapshot.get("terrain")
    if not isinstance(terrain, dict):
        return None
    res = terrain.get("resolution")
    complete = (_is_int(res) and all(isinstance(terrain.get(k), list) and len(terrain[k]) == res * res
                                     and all(map(_is_num, terrain[k])) for k in ("heights", "waterDepths"))
                and all(_is_num(terrain.get(k)) for k in ("worldMin", "cellSize")) and terrain["cellSize"] > 0)
    return terrain if complete else None


def _wet_span(terrain: dict[str, Any], a: Point, b: Point) -> list[int] | None:
    """沿直线入水和出水的位置（米）。"""
    length = dist(a, b)
    wet = [f * length for p, f in _samples([a, b], 4.0) if _water_depth(terrain, p) > WATER_DEPTH_M]
    return [math.floor(wet[0]), math.ceil(wet[-1])] if wet else None


def _existing_roads(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    graph = snapshot.get("road_graph")
    roads = graph.get("roads") if isinstance(graph, dict) else None
    return [r for r in roads if isinstance(r, dict)] if isinstance(roads, list) else None


def _road_points(road: dict[str, Any]) -> list[Point]:
    points = sc.road_curve_points(road) or [[road[end]["x"], road[end]["z"]] for end in ("start", "end")]
    return [_xz(p) for p in points]


class _Groups:
    """并查集。"""

    def __init__(self) -> None:
        self._parent: dict[Any, Any] = {}

    def find(self, key: Any) -> Any:
        parent = self._parent
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(self, a: Any, b: Any) -> None:
        self._parent[self.find(a)] = self.find(b)


# 两条路的相接处：(路段或现有道路的键, 长度比例)，键为 ("piece", 序号) 或 ("road", 序号)。
Contact = tuple[tuple[tuple[str, int], float], tuple[tuple[str, int], float]]


def _check_network(plan: dict[str, Any], pieces: list[Piece], snapshot: dict[str, Any], sites: dict[str, Site],
                   terrain: dict[str, Any] | None, report: _Report) -> tuple[list[Contact], set[int]] | None:
    """道路接入外部连接，以及吸附只看平面距离造成的误接。

    返回道路相接处和现场已建成的路段序号；快照缺现状路网或外部连接时返回 None。
    """
    groups = _Groups()
    find, join = groups.find, groups.join
    contacts: list[Contact] = []

    outside_block = snapshot.get("outside_connections")
    outside = outside_block.get("items") if isinstance(outside_block, dict) else None
    existing = _existing_roads(snapshot)
    for field, value in (("snapshot.outside_connections", outside), ("snapshot.road_graph.roads", existing)):
        if not isinstance(value, list):
            report.error("DATA_MISSING", f"快照缺 {field.removeprefix('snapshot.')}，无法判断道路是否接入外部连接",
                         field=field)
    known = isinstance(outside, list) and existing is not None

    def apart(k: int, fraction: float, p: Point, elev: float) -> tuple[float, float]:
        """现有道路与规划路在该处的高差，以及算作不同层的下限。地形采样有几十米宽，下限要加上邻格的起伏。"""
        ys = [existing[k][end].get("y") for end in ("start", "end")]
        height = None if terrain is None else _surface(terrain, p, elev)
        if height is None or not all(map(_is_num, ys)):
            return 0.0, LEVEL_GAP_M
        cell = float(terrain["cellSize"])
        around = [h for dx in (-cell, 0.0, cell) for dz in (-cell, 0.0, cell)
                  if (h := sc._terrain_height_at(terrain, p[0] + dx, p[1] + dz)[0]) is not None]
        return abs(ys[0] + (ys[1] - ys[0]) * fraction - height), LEVEL_GAP_M + (max(around) - min(around)) / 2

    present, planned = _Nearby(), {net: _Nearby() for net in NETS}
    built: set[int] = set()
    if known:
        twins: dict[str, _Nearby] = defaultdict(_Nearby)
        for k, road in enumerate(existing):
            join(("node", road["startNode"]), ("node", road["endNode"]))
            join(("road", k), ("node", road["startNode"]))
            present.add(k, _road_points(road))
            twins[str(road.get("prefab")).casefold()].add(k, _road_points(road))
        for i, piece in enumerate(pieces):
            line, twin = piece.points, twins.get(piece.prefab.casefold())
            # 施工途中重编工单时，已修好的路段会同时出现在快照里。
            if piece.net == "road" and twin and all(
                    any(gap <= (SNAP_M if min(dist(p, line[0]), dist(p, line[-1])) < SNAP_M else BUILT_OFFSET_M)
                        and operator.lt(*apart(k, at, p, piece.elevation(f))) for k, gap, at in twin.close(p))
                    for p, f in _samples(line, max(1.0, min(16.0, _length(piece.path) / 4)))):
                built.add(i)
        for item in outside:
            if "Road" not in (item.get("types") or []):
                continue
            place, node = item["position"], item.get("node")
            join("outside", ("node", node["index"]) if node else ("gate", place["x"], place["z"]))
            for k, _ in present.at((place["x"], place["z"])):
                join("outside", ("road", k))
        types = {kind for item in outside for kind in item.get("types") or []}
        for node in plan.get("nodes", []):
            if node.get("gateway") and node["gateway"] not in types:
                report.error("GATEWAY_NOT_FOUND", f"{node['id']} 标为 {node['gateway']} 外部接入点，快照里没有这类外部连接",
                             [node["id"]])
    gates = [(("gate", i["position"]["x"], i["position"]["z"]), (i["position"]["x"], i["position"]["z"]))
             for i in outside or [] if "Road" in (i.get("types") or [])]
    hubs = [(f["id"], f["phase"], sites[f["id"]], _hub_ends(plan, f, sites[f["id"]])) for f in plan.get("facilities", [])
            if f["place"] == "interchange" and f["id"] in sites]

    conflicts: dict[tuple[str, str], int] = {}
    misfit: dict[tuple[str, int], dict[str, float]] = defaultdict(dict)
    unsure: dict[int, list[str]] = defaultdict(list)
    in_hub: dict[tuple[str, int], list[str]] = defaultdict(list)
    off_hub: dict[tuple[str, int], list[str]] = defaultdict(list)
    for spec in plan["phases"]:
        current = [(i, p) for i, p in enumerate(pieces) if p.phase == spec["no"]]
        for i, piece in current:
            planned[piece.net].add(i, piece.points)
        for i, piece in current:
            me = "piece", i
            for side, end, elev in ((0.0, piece.path[0], piece.e1), (1.0, piece.path[2], piece.e2)):
                for host, fraction in planned[piece.net].at(end):
                    other = pieces[host]
                    if abs(other.elevation(fraction) - elev) < LEVEL_GAP_M:
                        join(me, ("piece", host))
                        if piece.net == "road" and host != i:
                            contacts.append(((me, side), (("piece", host), fraction)))
                    # 后修的高架从已有端点上方经过不会吸附，只看先修或同一步序的路。
                    elif (other.phase, other.rank) <= (piece.phase, piece.rank):
                        conflicts.setdefault((piece.source, other.source), piece.phase)
                if piece.net != "road" or not known:
                    continue
                for k, fraction in present.at(end):
                    gap, limit = (0.0, LEVEL_GAP_M) if i in built else apart(k, fraction, end, elev)
                    if gap >= limit:
                        misfit[piece.source, piece.phase][_road_name(existing[k])] = r1(gap)
                        continue
                    if gap >= LEVEL_GAP_M:
                        unsure[piece.phase].append(piece.source)
                    join(me, ("road", k))
                    contacts.append(((me, side), (("road", k), fraction)))
                for key, place in gates:
                    if dist(end, place) < SNAP_M:
                        join(me, key)
                        join("outside", key)
                for hub, phase, site, ends in hubs:
                    if phase > piece.phase or dist(end, site.at) > math.hypot(*site.size) / 2:
                        continue
                    if not ends:  # 模组立交可能读不出路端
                        in_hub[hub, piece.phase].append(piece.source)
                    elif min(dist(end, spot) for spot in ends) >= SNAP_M:
                        off_hub[hub, piece.phase].append(piece.source)
                        continue
                    join(me, ("hub", hub))
            if piece.net != "road":
                continue
            # 同层道路在中段十字相交时，游戏会自动断开成路口。
            for host, mine, theirs in planned["road"].crossings(piece.points):
                if host != i and abs(pieces[host].elevation(theirs) - piece.elevation(mine)) < LEVEL_GAP_M:
                    join(me, ("piece", host))
                    contacts.append(((me, mine), (("piece", host), theirs)))
            for k, mine, theirs in present.crossings(piece.points) if known else ():
                if i in built or apart(k, theirs, _bezier(piece.path, _param(piece.path, mine)),
                                       piece.elevation(mine))[0] < LEVEL_GAP_M:
                    join(me, ("road", k))
                    contacts.append(((me, mine), (("road", k), theirs)))
        loose = [p.source for i, p in current if known and p.net == "road" and find(("piece", i)) != find("outside")]
        if loose:
            report.error("PHASE_NOT_CONNECTED", f"第 {spec['no']} 期有道路没有接到任何外部连接", loose, spec["no"])
    for (source, host), phase in conflicts.items():
        report.error("SNAP_CONFLICT", f"{source} 的端点与 {host} 平面相距不到 {SNAP_M:.0f} m 但不同层；桥的吸附不看高度，"
                     "会错接到一起，请移动节点", [source, host], phase)
    for (source, phase), gaps in misfit.items():
        report.error("SNAP_CONFLICT", f"{source} 的端点与现有道路平面相距不到 {SNAP_M:.0f} m，高差却有 {max(gaps.values()):.0f} m；"
                     "桥的吸附不看高度，会错接上去。要接它就把节点 elev 改成它离地的高度，不接就移开节点", [source], phase,
                     existing_height_gap_m=gaps)
    for phase, ids in unsure.items():
        report.warn("SNAP_CONFLICT", "端点与现有道路的高差超过半层，但仍在地形采样误差内；施工前看预演返回的高度", ids, phase)
    for (hub, phase), ids in in_hub.items():
        report.warn("INTERCHANGE_ENDS_UNVERIFIED", f"这些路段的端点落在立交 {hub} 的范围内，暂按接通计算；桥只在 {SNAP_M:.0f} m 内吸附，"
                    "立交建成后须按回执的 newNetEnds 核对端头坐标", ids, phase, interchange=hub)
    for (hub, phase), ids in off_hub.items():
        ends = next([[r1(x), r1(z)] for x, z in spots] for name, _, _, spots in hubs if name == hub)
        report.warn("INTERCHANGE_END_MISSED", f"这些路段的端点落在立交 {hub} 的范围内，但离它的每个路端都有 {SNAP_M:.0f} m 以上，"
                    "不算接通；要接立交就把端点改到路端坐标", ids, phase, interchange=hub, ends=ends)
    return (contacts, built) if known else None


def _hub_ends(plan: dict[str, Any], facility: dict[str, Any], site: Site) -> list[Point]:
    """立交各路端的世界坐标。netEnds 相对中心、未旋转。"""
    turn = math.radians(site.rotation)
    return [(site.at[0] + e["x"] * math.cos(turn) + e["z"] * math.sin(turn), site.at[1] - e["x"] * math.sin(turn) + e["z"] * math.cos(turn))
            for e in plan["prefabs"][facility["prefab"]].get("netEnds") or []]


def tia_zones(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """本期须先过 TIA 的高密分区。"""
    return [zone for zone in plan.get("zones", []) if zone["phase"] == phase and zone["density"] == "high"]


def _road_name(road: dict[str, Any]) -> str:
    entity = road.get("road") or {}
    return f"{entity.get('index')}:{entity.get('version')}"


def _merged_graph(pieces: list[Piece], existing: list[dict[str, Any]], contacts: list[Contact],
                  built: set[int]) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, tuple[str, set[int]]],
                                            dict[str, set[int]]]:
    """现状路网接上规划路段，在相接处断开。编号与体检输出一致。

    返回 (路段, 新路段编号 → 规划路段序号, 被切开的现有路段编号 → (原编号, 切它的规划路段), 节点编号 → 规划路段序号)。
    """
    groups = _Groups()
    lines: dict[tuple[str, int], list[Point]] = {("road", k): _road_points(r) for k, r in enumerate(existing)}
    lines.update({("piece", i): p.points for i, p in enumerate(pieces) if p.net == "road" and i not in built})
    size = {key: polyline_length(points) for key, points in lines.items()}
    cuts: dict[tuple[str, int], list[tuple[float, Any]]] = {}
    for key in lines:
        kind, k = key
        ends = [("node", existing[k][end]) for end in ("startNode", "endNode")] if kind == "road" else [(*key, 0), (*key, 1)]
        cuts[key] = [(0.0, ends[0]), (size[key], ends[1])]

    def station(key: tuple[str, int], fraction: float) -> Any:
        at = fraction * size[key]
        gap, node = min(((abs(at - s), name) for s, name in cuts[key]), key=lambda item: item[0])
        if gap >= SNAP_M:
            node = (*key, "cut", len(cuts[key]))
            cuts[key].append((at, node))
        return node

    for (a, fa), (b, fb) in contacts:
        if a in lines and b in lines:
            groups.join(station(a, fa), station(b, fb))

    names: dict[Any, Any] = {}
    # 合并后的节点沿用现有编号，才对得上快照里的路口属性。
    for node in sorted((node for marks in cuts.values() for _, node in marks), key=lambda node: node[0] != "node"):
        names.setdefault(groups.find(node), node[1] if node[0] == "node" else f"plan{len(names)}")
    by_node: dict[str, set[int]] = defaultdict(set)
    for (kind, i), marks in cuts.items():
        if kind == "piece":
            for _, node in marks:
                by_node[f"n{names[groups.find(node)]}"].add(i)

    roads, new, split = [], {}, {}
    for (kind, k), marks in cuts.items():
        points, total = lines[kind, k], size[kind, k] or 1.0
        marks.sort(key=lambda mark: mark[0])
        for part, ((s0, a), (s1, b)) in enumerate(zip(marks, marks[1:]), 1):
            start, end = names[groups.find(a)], names[groups.find(b)]
            whole = kind == "road" and len(marks) == 2
            if start == end and not whole:
                continue
            road = dict(existing[k]) if kind == "road" else {"prefab": pieces[k].prefab}
            road.update(startNode=start, endNode=end)
            if not whole:
                (x0, z0), (x1, z1) = _along(points, s0 / total), _along(points, s1 / total)
                label = _road_name(existing[k]) if kind == "road" else pieces[k].op_id
                road.update(road={"index": f"{label}~{part}" if len(marks) > 2 else label, "version": "plan"},
                            start={"x": x0, "z": z0}, end={"x": x1, "z": z1}, length=s1 - s0, controls=None)
                edge = f"road:{road['road']['index']}:plan"
                if kind == "piece":
                    new[edge] = k
                else:
                    split[edge] = f"road:{label}", by_node[f"n{start}"] | by_node[f"n{end}"]
            roads.append(road)
    return roads, new, split, by_node


def _along(points: list[Point], fraction: float) -> Point:
    left = fraction * polyline_length(points)
    for p, q in zip(points, points[1:]):
        step = dist(p, q)
        if left <= step and step:
            return p[0] + (q[0] - p[0]) * left / step, p[1] + (q[1] - p[1]) * left / step
        left -= step
    return points[-1]


def _check_hierarchy(pieces: list[Piece], existing: list[dict[str, Any]], contacts: list[Contact], built: set[int],
                     snapshot: dict[str, Any], report: _Report) -> None:
    """用施工后体检的同一套规则预查现状加方案的路网，只报由方案路段引起的问题。

    输入字段与体检一致，不额外提供分区范围：快照没有分区多边形，这里提供了会与检查点的结论不同。
    """
    if not any(p.net == "road" and i not in built for i, p in enumerate(pieces)):
        return
    roads, new, split, by_node = _merged_graph(pieces, existing, contacts, built)

    def issues(graph: list[dict[str, Any]]) -> list[dict[str, Any]]:
        data = {key: snapshot[key] for key in ("schema_version", "state", "coverage", "coverage_scope", "coverage_complete")
                if key in snapshot}
        data["road_graph"] = {"roads": graph, "junctions": snapshot["road_graph"].get("junctions") or []}
        # 只用它的问题清单，空间句法的抽样减到最少。
        found = audit_road_hierarchy.audit(data, max_issues=len(graph) * 20 + 1000, syntax_samples=1)["issues"]
        return [issue for issue in found if issue["severity"] in ("critical", "high")]

    def mark(issue: dict[str, Any]) -> tuple[str, str, str]:
        edge = str(issue["entities"].get("edge_id"))
        return issue["code"], split[edge][0] if edge in split else edge, str(issue["entities"].get("node"))

    before: set[tuple[str, str, str]] | None = None
    grouped: dict[tuple[str, str, int], list[tuple[set[int], dict[str, Any]]]] = defaultdict(list)
    for issue in issues(roads):
        seen = issue["entities"]
        edges = [str(e) for e in (seen.get("edge_id"), *(seen.get("path_edges") or []), *(seen.get("openings") or []))]
        causes = {new[e] for e in edges if e in new}
        if not causes:
            causes = set().union(*(split[e][1] for e in edges if e in split),
                                 *(by_node.get(str(seen.get(field)), ()) for field in ("node", "from", "to")))
            if causes and before is None:
                before = {mark(old) for old in issues(existing)}
            if causes and mark(issue) in before:
                continue  # 现状就有，不是方案引起的
        if causes:
            grouped[issue["severity"], issue["code"], max(pieces[i].phase for i in causes)].append((causes, issue))
    for (severity, code, phase), found in sorted(grouped.items()):
        ops = sorted({pieces[i].op_id for causes, _ in found for i in causes})
        (report.error if severity == "critical" else report.warn)(
            code, f"建成后路网体检会报 {severity}，共 {len(found)} 处，例如：{found[0][1]['detail']}。{found[0][1]['fix']}",
            [pieces[i].source for causes, _ in found for i in sorted(causes)], phase, count=len(found), ops=ops[:20])


def _check_pieces(plan: dict[str, Any], pieces: list[Piece], terrain: dict[str, Any] | None, report: _Report) -> None:
    short: dict[tuple[str, int], list[str]] = defaultdict(list)
    steep: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    drowned: dict[tuple[str, int], list[str]] = defaultdict(list)
    low: dict[tuple[str, int], list[str]] = defaultdict(list)
    wanted = {link["id"]: link["z_layer"] for link in plan.get("links", []) if link.get("z_layer")}
    span: dict[str, list[float]] = defaultdict(list)
    for piece in pieces:
        key = piece.source, piece.phase
        span[piece.source] += [piece.e1, piece.e2]
        if dist(piece.path[0], piece.path[2]) < MIN_SEGMENT_M:
            short[key].append(piece.op_id)
        if terrain is None or piece.net not in ("road", "track"):
            continue
        ends = (piece.path[0], piece.e1), (piece.path[2], piece.e2)
        if any(-LEVEL_GAP_M < e <= 0 and _water_depth(terrain, p) > WATER_DEPTH_M for p, e in ends):
            drowned[key].append(piece.op_id)
        elif piece.e1 == piece.e2 == 0 and any(_water_depth(terrain, p) > WATER_DEPTH_M
                                               for p, _ in _samples(piece.points, 16.0)):
            low[key].append(piece.op_id)
        heights = [_surface(terrain, p, e) for p, e in ends]
        if None in heights:
            continue  # 图外的点由地块检查报出
        try:
            limit = _prefab_number(plan, piece.prefab, "network", "maxSlope")
        except DataMissing:
            continue  # 缺数由 validate 统一报
        slope = abs(heights[1] - heights[0]) / max(_length(piece.path), 1e-6)
        if slope > limit:
            steep[key].append({"op_id": piece.op_id, "slope": round(slope, 4), "max_slope": limit})
    for (source, phase), ops in short.items():
        report.error("SEGMENT_TOO_SHORT", f"{source} 有路段短于 {MIN_SEGMENT_M:.0f} m，桥会拒绝", [source], phase, ops=ops)
    for (source, phase), ops in steep.items():
        report.error("SLOPE_EXCEEDED", f"{source} 的坡度超过预制件上限", [source], phase, ops=ops)
    for (source, phase), ops in drowned.items():
        report.error("NODE_IN_WATER", f"{source} 有端点或拆段接头落在水里而没有抬升；给两端节点设正的 elev，水中接头从水面起算",
                     [source], phase, ops=ops)
    for (source, phase), ops in low.items():
        report.warn("WATER_CROSSING_AT_GRADE", f"{source} 以地面高度过水；跨水桥请给两岸节点设抬升", [source], phase, ops=ops)
    for link, layer in wanted.items():
        offset = sc.Z_LAYER_OFFSETS_M[layer]
        if not min(span[link]) - LEVEL_GAP_M < offset < max(span[link]) + LEVEL_GAP_M:
            report.error("Z_LAYER_MISMATCH", f"{link} 标为 {layer}，但两端节点的 elev 不在这一层；施工按 elev 执行", [link])


def _check_grid_water(plan: dict[str, Any], terrain: dict[str, Any], report: _Report) -> None:
    for grid in plan.get("grids", []):
        recorded, unmarked, tight = grid.get("water_edges") or {}, {}, []
        for key, _, a, b in _grid_edges(grid):
            wet, noted = _wet_span(terrain, a, b), recorded.get(key)
            bridged = grid.get("water") == "bridge"
            if wet and (noted is None or bridged and (noted[0] > wet[0] or noted[1] < wet[1])):
                unmarked[key] = wet
            elif noted is not None and bridged and _bridge_marks(dist(a, b), noted) is None:
                tight.append(f"{grid['id']}/{key}")
        if unmarked:
            report.error("GRID_CROSSES_WATER", f"{grid['id']} 有边过水但没有记入 water_edges，把 water_edges 的值并入方案即可",
                         [grid["id"]], grid["phase"], water_edges=unmarked)
        if tight:
            report.error("GRID_BRIDGE_NO_ROOM", f"{grid['id']} 的过水段离路口太近，放不下引桥；改用 skip 或调整网格",
                         [grid["id"]], grid["phase"], edges=tight)


def _check_reserves(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], report: _Report) -> None:
    for reserve in plan.get("reserves", []):
        polygon = [_xz(p) for p in reserve["polygon"]]
        outline, box = polygon + polygon[:1], _bbox(polygon)
        level = sc.Z_LAYER_OFFSETS_M[reserve.get("z_layer") or "0m"]
        hits: dict[int, list[str]] = defaultdict(list)

        def touches(p: Point, margin: float = 0.0) -> bool:
            if not (box[0] - margin < p[0] < box[2] + margin and box[1] - margin < p[1] < box[3] + margin):
                return False
            return point_in_polygon(p, polygon) or margin > 0 and _nearest(outline, p)[0] < margin

        for piece in pieces:
            try:
                half = _prefab_number(plan, piece.prefab, "network", "width") / 2
            except DataMissing:
                half = 0.0  # 道路缺宽度已单独报错；管线、步道没有宽度时按中心线判断
            if any(abs(piece.elevation(f) - level) < LEVEL_GAP_M and touches(p, half)
                   for p, f in _samples(piece.points, CELL_M)):
                hits[piece.phase].append(piece.source)
        if abs(level) < LEVEL_GAP_M:
            for facility in plan.get("facilities", []):
                site = sites.get(facility["id"])
                if site is None or facility["place"] == "stop":
                    continue
                # 岸边设施的朝向由岸线决定，只用任何朝向都会占到的内切圆判断。
                if (touches(site.at, min(site.size) / 2) if facility["place"] == "shoreline"
                        else any(map(touches, site.cells()))):
                    hits[facility["phase"]].append(facility["id"])
            for zone in plan.get("zones", []):
                x0, z0, x1, z1 = _rect(zone["rect"])
                xs = range(int((x1 - x0) // CELL_M))
                if any(touches((x0 + (i + 0.5) * CELL_M, z0 + (j + 0.5) * CELL_M))
                       for i in xs if box[0] <= x0 + (i + 0.5) * CELL_M <= box[2]
                       for j in range(int((z1 - z0) // CELL_M))):
                    hits[zone["phase"]].append(zone["id"])
        for phase, ids in hits.items():
            report.error("RESERVE_CONFLICT", f"占用了留白 {reserve['id']}（{reserve['kind']}）", ids, phase,
                         reserve=reserve["id"])


def _check_tiles(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                 phase: int | None, report: _Report) -> None:
    tiles = _map_tiles(snapshot)
    if tiles is None:
        report.error("DATA_MISSING", "快照缺完整的地块清单 map_tiles，无法确认用地已购", field="snapshot.map_tiles")
        return
    # 已购的排前面：落在交界线上的点算已购。
    ordered = sorted(tiles, key=lambda t: not t["owned"])
    unowned: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    outside: dict[int, list[str]] = defaultdict(list)

    def name(tile: dict[str, Any]) -> str:
        entity = tile.get("entity") or {}
        return f"{entity.get('index')}:{entity.get('version')}"

    def use(p: Point, element: str, element_phase: int) -> None:
        for tile in ordered:
            b = tile["bounds"]
            if b["minX"] <= p[0] <= b["maxX"] and b["minZ"] <= p[1] <= b["maxZ"]:
                if not tile["owned"]:
                    unowned[element_phase][name(tile)].add(element)
                return
        outside[element_phase].append(element)

    for piece in pieces:
        for p, _ in _samples(piece.points, 32.0):
            use(p, piece.source, piece.phase)
    for facility in plan.get("facilities", []):
        if facility["id"] in sites:
            for p in sites[facility["id"]].cells():
                use(p, facility["id"], facility["phase"])
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = _rect(zone["rect"])
        for tile in tiles:
            b = tile["bounds"]
            if not tile["owned"] and b["minX"] < x1 and b["maxX"] > x0 and b["minZ"] < z1 and b["maxZ"] > z0:
                unowned[zone["phase"]][name(tile)].add(zone["id"])
        for p in ((x0, z0), (x1, z0), (x0, z1), (x1, z1)):
            if not any(t["bounds"]["minX"] <= p[0] <= t["bounds"]["maxX"]
                       and t["bounds"]["minZ"] <= p[1] <= t["bounds"]["maxZ"] for t in tiles):
                outside[zone["phase"]].append(zone["id"])
    for no, by_tile in sorted(unowned.items()):
        add = report.warn if phase is not None and no > phase else report.error
        add("TILE_NOT_OWNED", f"第 {no} 期有要素落在未购地块，须先购入 {len(by_tile)} 块",
            sorted(set().union(*by_tile.values())), no, tiles=sorted(by_tile))
    for no, ids in sorted(outside.items()):
        report.error("OUT_OF_MAP", f"第 {no} 期有要素超出地图", ids, no)


def _check_zones(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                 report: _Report) -> None:
    existing = [_road_points(r) for r in _existing_roads(snapshot) or []
                if not r.get("partOfBuilding") and sc._class_guess(r.get("prefab")) != "expressway"]
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = rect = _rect(zone["rect"])
        near = x0 - ZONE_REACH_M, z0 - ZONE_REACH_M, x1 + ZONE_REACH_M, z1 + ZONE_REACH_M
        # 高架、隧道和高速公路两侧不产生可划区的地块。
        lines = existing + [p.points for p in pieces if p.net == "road" and p.phase <= zone["phase"]
                            and p.e1 == p.e2 == 0 and p.road_class != "expressway"]
        if not any(_hits_rect(a, b, near) for pts in lines for a, b in zip(pts, pts[1:])):
            report.error("ZONE_WITHOUT_ROAD", f"{zone['id']} 范围内没有同期或更早的地面道路，划不出地块",
                         [zone["id"]], zone["phase"])
        for facility in plan.get("facilities", []):
            if (facility["phase"] > zone["phase"] and facility["id"] in sites and facility["place"] != "stop"
                    and any(x0 < x < x1 and z0 < z < z1 for x, z in sites[facility["id"]].cells())):
                report.warn("FACILITY_ON_ZONED_LAND", f"{facility['id']} 落在更早一期的分区 {zone['id']} 内，到时地块可能已长出建筑",
                            [facility["id"], zone["id"]], facility["phase"])


def _check_tia(plan: dict[str, Any], population: float | None, phase: int | None, report: _Report) -> None:
    """高密分区要有准入回执；高密住宅按现行上限预判会不会被拒。

    每期的现有人口按“当前人口 + 前面各期的新增上限”取，这是最乐观的情形，超出就必然被拒。给了 phase 时认为更早的分期
    已经计入当前人口。population 为 None 时只核对街坊数。
    """
    base = population
    for spec in plan["phases"]:
        no, add = spec["no"], spec.get("population_add_max")
        if phase is not None and no < phase:
            continue
        dense = [z for z in plan.get("zones", []) if z["phase"] == no and z["density"] == "high"]
        housing = [z["id"] for z in dense if _is_dense_housing(z)]
        if dense:
            report.warn("TIA_REQUIRED", f"第 {no} 期含高密分区，施工前须取得 TIA 准入回执", [z["id"] for z in dense], no)
        if housing:
            blocks, reasons = high_density_blocks(plan, no), []
            allowed = None if base is None else TIA_DEFAULT_BOOTSTRAP_MAX_POP if base <= 0 else base * TIA_DEFAULT_HARD_PCT
            if blocks > TIA_DEFAULT_MAX_BLOCKS:
                reasons.append(f"覆盖约 {blocks} 个街坊，上限 {TIA_DEFAULT_MAX_BLOCKS} 个")
            if allowed is not None and add is not None and add > allowed:
                reasons.append(f"本期新增人口上限 {add:.0f}，按届时最多 {base:.0f} 人只准新增 {allowed:.0f}")
            if reasons:
                report.warn("TIA_WILL_DENY", f"第 {no} 期的高密住宅拿不到 TIA 准入：{'；'.join(reasons)}。请缩小本期范围或拆成多期，"
                            "施工后再改会使已有批准作废", housing, no, blocks=blocks, max_blocks=TIA_DEFAULT_MAX_BLOCKS,
                            population_add_max=add, allowed_population_add=None if allowed is None else math.floor(allowed))
            if add is None:
                report.error("DATA_MISSING", f"第 {no} 期含高密住宅，须写 population_add_max；TIA 要按它核对人口增量", housing, no,
                            field=f"phases[{no}].population_add_max")
        base = None if base is None else base + (add or 0)


def _overlaps(a: tuple[Point, Point, float, float], b: tuple[Point, Point, float, float]) -> bool:
    """两个矩形 (中心, 沿宽方向的单位向量, 半宽, 半深) 重叠是否超过 0.5 m；贴边不算。"""
    axes = [u for _, (ux, uz), *_ in (a, b) for u in ((ux, uz), (-uz, ux))]
    gap = b[0][0] - a[0][0], b[0][1] - a[0][1]
    for x, z in axes:
        reach = sum(half_w * abs(ux * x + uz * z) + half_d * abs(-uz * x + ux * z) for _, (ux, uz), half_w, half_d in (a, b))
        if abs(gap[0] * x + gap[1] * z) >= reach - 0.5:
            return False
    return True


def _check_facilities(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                      terrain: dict[str, Any] | None, report: _Report) -> None:
    """设施与水岸、道路和管线的关系，以及方案内部的占地重叠。"""
    ground = [p for p in pieces if p.net == "road" and p.road_class != "expressway"
              and max(abs(p.e1), abs(p.e2)) < LEVEL_GAP_M]
    access = [(0, _road_points(r), r.get("prefab")) for r in _existing_roads(snapshot) or []
              if not r.get("partOfBuilding") and sc._class_guess(r.get("prefab")) != "expressway"]
    access += [(p.phase, p.points, p.prefab) for p in ground]

    def half(prefab: Any) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M  # 现有道路的宽度不在方案里，按 16 m 宽估算

    boxes: dict[str, tuple[Point, Point, float, float]] = {}
    placed = [f for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop"]
    for f in placed:
        site, reach = sites[f["id"]], math.hypot(*sites[f["id"]].size) / 2
        turn, (wide, deep) = math.radians(site.rotation), site.size
        if f["place"] == "shoreline":
            wide = deep = min(site.size) / math.sqrt(2)  # 朝向由岸线决定，只取任何朝向都占得到的范围
        boxes[f["id"]] = site.at, (math.cos(turn), -math.sin(turn)), wide / 2, deep / 2

        if terrain is not None and f["place"] in ("roadside", "free"):
            if _water_depth(terrain, site.at) > WATER_DEPTH_M:
                report.error("FACILITY_IN_WATER", f"{f['id']} 落在水里", [f["id"]], f["phase"])
            elif any(_water_depth(terrain, p) > WATER_DEPTH_M for p in site.cells()):
                report.warn("FACILITY_IN_WATER", f"{f['id']} 的占地有一部分在水里；地形采样较粗，请用预演复核或后移", [f["id"]], f["phase"])
        if terrain is not None and f["place"] == "shoreline" and len(_shore_cells(terrain, site.at, reach)) < 2:
            blur = float(terrain["cellSize"]) * math.sqrt(2)
            if len(_shore_cells(terrain, site.at, reach + blur)) < 2:
                report.error("SHORELINE_NOT_FOUND", f"{f['id']} 周围 {reach:.0f} m 内没有同时出现水和陆地，桥会拒绝；请移到岸线上",
                             [f["id"]], f["phase"])
            else:
                report.warn("SHORELINE_NOT_FOUND", f"{f['id']} 离岸线较远，在地形采样误差内；施工前用 dryRun 复核", [f["id"]], f["phase"])

        info = plan["prefabs"].get(f["prefab"]) or {}
        if f["place"] == "interchange" or "NoRoadConnection" in str((info.get("building") or {}).get("flags")):
            continue
        # 岸边设施的正面朝向未知，按离中心最远的情形放宽。
        point, slack = (site.at, reach) if f["place"] == "shoreline" else (site.front, 0.0)
        beside = any(phase <= f["phase"] and _nearest(points, point)[0] <= slack + half(prefab) + ROAD_ACCESS_M
                     for phase, points, prefab in access)
        if f["service"] in UTILITY_SERVICES:
            net = "power" if f["service"] == "electricity" else "pipe"
            if not beside and not any(p.net == net and p.phase <= f["phase"] and _nearest(p.points, site.at)[0] <= reach + SNAP_M
                                      for p in pieces):
                report.warn("UTILITY_NOT_CONNECTED", f"{f['id']}（{f['service']}）没有挨着地面道路，方案里也没有 {net} 线接到它；"
                            "地面道路自带低压电和水管，接不上就不供应", [f["id"]], f["phase"])
        elif not beside:
            report.warn("FACILITY_NO_ROAD", f"{f['id']} 的正面 {ROAD_ACCESS_M} m 内没有同期或更早的地面道路，请核对 rotation 或补路",
                        [f["id"]], f["phase"])

    for n, f in enumerate(placed):
        for other in placed[n + 1:]:
            if _overlaps(boxes[f["id"]], boxes[other["id"]]):
                # 立交的占地是外接矩形，匝道之间的空地可以放东西。
                add = report.warn if "interchange" in (f["place"], other["place"]) else report.error
                add("FACILITY_OVERLAP", f"{f['id']} 与 {other['id']} 的占地重叠", [f["id"], other["id"]],
                    max(f["phase"], other["phase"]))
        if f["place"] == "interchange":
            continue
        for piece in ground:
            # 沿路设施与所依道路的位置由放置公式保证贴边。
            if piece.base != f.get("link") and any(
                    _overlaps(boxes[f["id"]], (((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                                               ((b[0] - a[0]) / size, (b[1] - a[1]) / size), size / 2, half(piece.prefab)))
                    for a, b in zip(piece.points, piece.points[1:]) if (size := dist(a, b))):
                report.error("FACILITY_OVERLAP", f"{f['id']} 的占地压在规划道路 {piece.op_id} 上", [f["id"], piece.source],
                             max(f["phase"], piece.phase))


def _check_dependencies(plan: dict[str, Any], roads: dict[str, tuple[int, str, Path3]], report: _Report) -> None:
    facilities = {f["id"]: f for f in plan.get("facilities", [])}
    for f in facilities.values():
        if f.get("link") and roads[f["link"]][0] > f["phase"]:
            report.error("DEPENDS_ON_LATER_PHASE", f"{f['id']} 排在第 {f['phase']} 期，所依的 {f['link']} 到第 "
                         f"{roads[f['link']][0]} 期才修", [f["id"], f["link"]], f["phase"])
    skipped = {f"{g['id']}/{key}" for g in plan.get("grids", []) if g.get("water", "skip") == "skip"
               for key in g.get("water_edges") or {}}
    for f in facilities.values():
        if f.get("link") in skipped:
            report.error("UNKNOWN_REF", f"{f['id']} 所依的 {f['link']} 过水不修", [f["id"]], f["phase"])
    for line in plan.get("transit", []):
        late = [ref for ref in [*line["stops"], line.get("depot")] if ref and facilities[ref]["phase"] > line["phase"]]
        if late:
            report.error("DEPENDS_ON_LATER_PHASE", f"{line['id']} 用到的设施排在更晚的分期", [line["id"], *late], line["phase"])
        if not line.get("depot"):
            report.warn("NO_DEPOT", f"{line['id']} 没有指定车辆段；没有同类型车辆段就不会发车", [line["id"]], line["phase"])


def plan_stats(plan: dict[str, Any], pieces: list[Piece] | None = None) -> dict[str, Any]:
    """逐期统计，供 validate 与 compare 共用。设施能力只加总方案里已有的读数。"""
    pieces = _expand(plan) if pieces is None else pieces
    out = []
    for spec in plan["phases"]:
        no = spec["no"]
        km: dict[str, float] = defaultdict(float)
        for p in pieces:
            if p.phase == no:
                km[p.road_class if p.net == "road" else p.net] += _length(p.path) / 1000
        services: dict[str, int] = defaultdict(int)
        capacity: dict[str, float] = defaultdict(float)
        unread = []
        for f in plan.get("facilities", []):
            if f["phase"] == no:
                services[f["service"]] += 1
                readings = plan.get("prefabs", {}).get(f.get("prefab"), {}).get("service") or {}
                if not readings and f["place"] not in ("stop", "interchange"):
                    unread.append(f["id"])
                for key in CAPACITY_KEYS:
                    if _is_num(readings.get(key)):
                        capacity[key] += readings[key]
        area: dict[str, float] = defaultdict(float)
        for z in plan.get("zones", []):
            if z["phase"] == no:
                x0, z0, x1, z1 = _rect(z["rect"])
                area[z["density"]] += (x1 - x0) * (z1 - z0) / 10000
        rounded = {key: round(value, 2) for key, value in sorted(km.items())}
        out.append({"phase": no, "name": spec.get("name"),
                    "road_km": round(sum(v for k, v in km.items() if k not in NETS), 2), "net_km": rounded,
                    "facilities": sum(services.values()), "facilities_by_service": dict(sorted(services.items())),
                    "capacity": {key: r1(value) for key, value in capacity.items()}, "capacity_missing": unread,
                    "zone_ha": round(sum(area.values()), 2),
                    "zone_ha_by_density": {key: round(value, 2) for key, value in sorted(area.items())},
                    "high_density_blocks": high_density_blocks(plan, no),
                    "transit_lines": sum(t["phase"] == no for t in plan.get("transit", [])),
                    "population_add_max": spec.get("population_add_max"),
                    "growth_window_hours": spec.get("growth_window_hours")})
    return {"phases": out}


def _check_prefab_data(plan: dict[str, Any], pieces: list[Piece], roads: dict[str, tuple[int, str, Path3]],
                       report: _Report) -> dict[str, Site]:
    missing: dict[str, list[str]] = defaultdict(list)
    known = plan.get("prefabs", {})
    for item in [*pieces, *plan.get("facilities", [])]:
        name, source = (item.prefab, item.source) if isinstance(item, Piece) else (item.get("prefab"), item["id"])
        if name and name not in known:
            missing[f"prefabs[{name}]"].append(source)
    for piece in pieces:
        if piece.net in ("road", "track") and piece.prefab in known:
            for field in ("width", "maxSlope"):
                try:
                    _prefab_number(plan, piece.prefab, "network", field)
                except DataMissing as exc:
                    missing[exc.field].append(piece.source)
    sites, unread = {}, []
    for f in plan.get("facilities", []):
        try:
            sites[f["id"]] = _site(plan, f, roads)
        except DataMissing as exc:
            if exc.prefab in known:
                missing[exc.field].append(f["id"])
        info = known.get(f.get("prefab"), {})
        if f["place"] in ("roadside", "free") and "Shoreline" in str((info.get("placement") or {}).get("flags")):
            report.error("MUST_BE_SHORELINE", f"{f['id']} 的预制件必须放在岸边，请改用 place=shoreline", [f["id"]], f["phase"])
        if f["place"] == "interchange" and f["prefab"] in known and not isinstance(info.get("netEnds"), list):
            missing[f"prefabs[{f['prefab']}].netEnds"].append(f["id"])  # 只有立交才有这一项；没有就不能按修路放行
        if f["place"] in ("stop", "interchange") or f["prefab"] not in known:
            continue
        readings = info.get("service") or {}
        found = [service for service, keys in UTILITY_READINGS.items()
                 if any(_is_num(readings.get(key)) and readings[key] > 0 for key in keys)]
        if f["service"] in UTILITY_SERVICES and not readings:
            # 没有读数就证明不了是生命线设施，不能让它排到检查点之前。
            missing[f"prefabs[{f['prefab']}].service"].append(f["id"])
        elif not readings:
            unread.append(f["id"])
        elif f["service"] in UTILITY_SERVICES and f["service"] not in found or (
                found and f["service"] not in found and not any(readings.get(key) for key in OTHER_DUTY_KEYS)):
            report.error("SERVICE_MISMATCH", f"{f['id']} 的 service 写 {f['service']}，但 {f['prefab']} 的读数"
                         + (f"属于 {'、'.join(found)}" if found else "里没有供电、供水或排污能力"), [f["id"]], f["phase"])
    for field, ids in missing.items():
        hint = "；预制立交须用能查立交的候选桥取这份响应" if ".geometry." in field or ".netEnds" in field else ""
        report.error("DATA_MISSING", f"缺 {field}；请把 cs2_prefab_info 的响应填入方案的 prefabs{hint}", ids, field=field)
    if unread:
        report.warn("DATA_MISSING", "这些设施的预制件没有能力读数（service），统计未计入", unread, field="prefabs[].service")
    used = {p.prefab for p in pieces} | {f.get("prefab") for f in plan.get("facilities", [])}
    locked = sorted(name for name, info in plan.get("prefabs", {}).items()
                    if name in used and isinstance(info, dict) and info.get("locked") is True)
    if locked:
        report.warn("PREFAB_LOCKED", "这些预制件尚未解锁，施工到相应分期前须达到里程碑", locked)
    return sites


def validate(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None = None) -> dict[str, Any]:
    """离线检查总规。返回 {ok, errors[], warnings[], stats}，errors 为空才算通过。

    给了 phase 时，更晚分期用到的未购地块只作警告（以后再买），其余检查仍覆盖全部分期。
    不查的事：与现有建筑的碰撞、立交匝道与周边的碰撞、公交寻路、相邻地块重叠，这些由游戏在预演和施工时判定。
    """
    report = _Report()
    report.errors += _format_errors(plan)
    if report.errors:
        return {"ok": False, "errors": report.errors, "warnings": [], "stats": None}
    ours, theirs = identity_of(plan), identity_of(snapshot)
    if (ours["save_id"], ours["synthetic"]) != (theirs["save_id"], theirs["synthetic"]):
        report.error("IDENTITY_MISMATCH", f"方案属于 {ours['save_id']}（synthetic={ours['synthetic']}），快照属于 "
                     f"{theirs['save_id']}（synthetic={theirs['synthetic']}）")
    if plan.get("base_snapshot_sha256") and plan["base_snapshot_sha256"] != _snapshot_sha256(snapshot):
        report.warn("BASE_SNAPSHOT_CHANGED", "校验用的快照不是编制方案时的那一份")

    pieces, roads = _expand(plan), _roads_by_id(plan)
    sites = _check_prefab_data(plan, pieces, roads, report)
    terrain = _usable_terrain(snapshot)
    if terrain is None:
        report.error("DATA_MISSING", "快照缺地形高程或水深，无法检查坡度与过水", field="snapshot.terrain")
    else:
        _check_grid_water(plan, terrain, report)
    _check_facilities(plan, pieces, sites, snapshot, terrain, report)
    _check_pieces(plan, pieces, terrain, report)
    _check_dependencies(plan, roads, report)
    joined = _check_network(plan, pieces, snapshot, sites, terrain, report)
    if joined:
        _check_hierarchy(pieces, _existing_roads(snapshot), *joined, snapshot, report)
    _check_zones(plan, pieces, sites, snapshot, report)
    population = (snapshot.get("city_overview") or {}).get("population")
    _check_tia(plan, population if _is_num(population) else None, phase, report)
    _check_reserves(plan, pieces, sites, report)
    _check_tiles(plan, pieces, sites, snapshot, phase, report)
    return {"ok": not report.errors, "errors": report.errors, "warnings": report.warnings,
            "stats": plan_stats(plan, pieces)}


# ------------------------------------------------------------------ 对比、出图、批准

def compare(plans: list[dict[str, Any]], snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """同口径并排输出各方案的统计；给了快照就附上校验结论。"""
    owners = {(i["save_id"], i["synthetic"]) for i in map(identity_of, plans)}
    if len(owners) != 1:
        raise ValueError("IDENTITY_MISMATCH: 参与对比的方案不属于同一个存档")
    rows = []
    for plan in plans:
        errors = _format_errors(plan)
        if errors:
            raise ValueError(f"BAD_PLAN: {plan.get('proposal_id')}：{errors[0]['message']}")
        stats = plan_stats(plan)["phases"]
        total: dict[str, Any] = {key: round(sum(s[key] or 0 for s in stats), 2) for key in
                                 ("road_km", "facilities", "zone_ha", "transit_lines", "population_add_max")}
        for key in ("net_km", "facilities_by_service", "capacity", "zone_ha_by_density"):
            merged: dict[str, float] = defaultdict(float)
            for s in stats:
                for name, value in s[key].items():
                    merged[name] += value
            total[key] = {name: round(value, 2) for name, value in sorted(merged.items())}
        # 这些设施没有能力读数，capacity 比实际少，不能直接拿来比较。
        total["capacity_missing"] = [item for s in stats for item in s["capacity_missing"]]
        row = {"proposal_id": plan["proposal_id"], "title": plan.get("title"), "plan_sha256": plan_sha256(plan),
               "total": total, "phases": stats}
        if snapshot is not None:
            result = validate(plan, snapshot)
            row["valid"] = result["ok"]
            row["error_codes"] = sorted({e["code"] for e in result["errors"]})
            row["warning_codes"] = sorted({w["code"] for w in result["warnings"]})
        rows.append(row)
    return {"plans": rows}


_ZONE_KINDS = ("residential", "commercial", "industrial", "office", "mixed")


def render_input(plan: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """现状快照叠加方案，转成 render_planning_map.py 的输入。"""
    errors = _format_errors(plan)
    if errors:
        raise ValueError(f"BAD_PLAN: {errors[0]['message']}")
    ours, theirs = identity_of(plan), identity_of(snapshot)
    if (ours["save_id"], ours["synthetic"]) != (theirs["save_id"], theirs["synthetic"]):
        raise ValueError("IDENTITY_MISMATCH: 方案与快照不属于同一个存档")
    view = sc.render_view(snapshot)
    pieces, roads = _expand(plan), _roads_by_id(plan)
    sites = {f["id"]: _site(plan, f, roads) for f in plan.get("facilities", [])}
    planned_roads = [{"id": p.op_id, "class": p.road_class, "points": p.points,
                      "geometry_fidelity": sc.GEOMETRY_FIDELITY_OBSERVED} for p in pieces if p.net == "road"]
    transit = view.get("transit") or {}
    lines = [{"type": "rail", "points": p.points} for p in pieces if p.net == "track"]
    lines += [{"type": "rail" if t["type"] == "train" else t["type"], "name": t.get("name") or t["id"],
               "points": [sites[ref].at for ref in t["stops"]]} for t in plan.get("transit", [])]
    zones, notes = [], []
    for z in plan.get("zones", []):
        x0, z0, x1, z1 = _rect(z["rect"])
        zones.append({"kind": next((k for k in _ZONE_KINDS if k in z["zone"].lower()), "other"),
                      "polygon": [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]})
    for reserve in plan.get("reserves", []):
        zones.append({"kind": "other" if reserve["kind"] == "corridor" else "park", "polygon": reserve["polygon"]})
        x0, z0, x1, z1 = _bbox([_xz(p) for p in reserve["polygon"]])
        notes.append({"x": (x0 + x1) / 2, "z": (z0 + z1) / 2, "text": f"留白 {reserve['id']}"})
    stops = [{"type": f["service"], "name": f["id"], "x": sites[f["id"]].at[0], "z": sites[f["id"]].at[1]}
             for f in plan.get("facilities", []) if f["place"] == "stop"]
    notes += [{"x": sites[f["id"]].at[0], "z": sites[f["id"]].at[1], "text": f"拟建 {f['id']} {f['service']}·{f['phase']}期"}
              for f in plan.get("facilities", []) if f["place"] != "stop"]
    everything = [p for piece in pieces for p in piece.points] + [s.at for s in sites.values()] \
        + [_xz(p) for z in zones for p in z["polygon"]]
    frame = None
    if everything:
        x0, z0, x1, z1 = _bbox(everything)
        frame = {"x0": x0 - 200, "z0": z0 - 200, "x1": x1 + 200, "z1": z1 + 200}
    return {
        # 不带 revision：出图脚本据此按参考图处理，驾驶舱不会把拟建图当成现状图。
        "save_id": ours["save_id"], "run_id": ours["run_id"], "synthetic": ours["synthetic"],
        "city": f"{plan.get('title') or plan['proposal_id']}（拟建／未施工）", "bounds": frame or view.get("bounds"),
        "terrain": view.get("terrain") or {}, "roads": [*(view.get("roads") or []), *planned_roads], "zones": zones,
        "transit": {"lines": [*(transit.get("lines") or []), *lines], "stops": [*(transit.get("stops") or []), *stops]},
        "annotations": notes,
    }


def approve(plan: dict[str, Any], phases: list[int], approved_by: str, evidence: str,
            previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """登记市长已作出的批准。方案没变时并入之前批准的分期，变了就只认这一次。"""
    if not clean_id(approved_by) or not clean_id(evidence):
        raise ValueError("APPROVAL_INCOMPLETE: 须写明批准人和证据（市长原话或记录位置）")
    known = {p["no"] for p in plan["phases"]}
    if not phases or not set(phases) <= known:
        raise ValueError(f"UNKNOWN_PHASE: 方案的分期是 {sorted(known)}")
    sha = plan_sha256(plan)
    record = {"plan_sha256": sha, "phases": sorted(set(phases)), "approved_by": approved_by.strip(),
              "evidence": evidence.strip(), "approved_at": now_iso()}
    earlier = previous or {}
    kept = earlier.get("phases", []) if earlier.get("plan_sha256") == sha else []
    return {"schema_version": 1, "proposal_id": plan["proposal_id"], "save_id": identity_of(plan)["save_id"],
            "synthetic": identity_of(plan)["synthetic"], **record, "phases": sorted({*kept, *record["phases"]}),
            "records": [*earlier.get("records", []), record]}


def check_approval(plan: dict[str, Any], approval: dict[str, Any] | None, phase: int) -> str | None:
    """本期是否可以施工；可以返回 None，否则返回以错误码开头的原因。"""
    if not isinstance(approval, dict):
        return "APPROVAL_MISSING: 没有批准文件"
    if approval.get("plan_sha256") != plan_sha256(plan):
        return "APPROVAL_STALE: 批准之后方案改过，须重新报批"
    if not all(isinstance(approval.get(k), str) and approval[k].strip() for k in ("approved_by", "evidence")):
        return "APPROVAL_INCOMPLETE: 批准文件缺批准人或证据"
    phases = approval.get("phases")
    if not isinstance(phases, list) or not _is_int(phase) or phase not in [p for p in phases if _is_int(p)]:
        return f"PHASE_NOT_APPROVED: 第 {phase} 期没有批准"
    return None


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="全城总规：校验、对比、出图输入、批准登记")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate", help="离线校验")
    p.add_argument("--phase", type=int, default=None, help="准备施工的分期；更晚分期的未购地块只作警告")
    r = sub.add_parser("render-input", help="转成 render_planning_map.py 的输入")
    for command in (p, r):
        command.add_argument("--plan", required=True)
        command.add_argument("--snapshot", required=True)
    c = sub.add_parser("compare", help="并排对比多份方案")
    c.add_argument("--plans", nargs="+", required=True)
    c.add_argument("--snapshot", default=None, help="给了就附上各方案的校验结论")
    for command in (p, r, c):
        command.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认标准输出）")
    a = sub.add_parser("approve", help="登记市长已作出的批准")
    a.add_argument("--plan", required=True)
    a.add_argument("--phases", type=int, nargs="+", required=True)
    a.add_argument("--approved-by", required=True)
    a.add_argument("--evidence", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            dump_json(compare([load_plan(path) for path in args.plans],
                              load_json(args.snapshot) if args.snapshot else None), args.out)
            return 0
        plan = load_plan(args.plan)
        if args.command == "validate":
            result = validate(plan, load_json(args.snapshot), args.phase)
            dump_json({"proposal_id": plan.get("proposal_id"), "plan_sha256": plan_sha256(plan), **result}, args.out)
            return 0 if result["ok"] else 2
        if args.command == "render-input":
            dump_json(render_input(plan, load_json(args.snapshot)), args.out)
            return 0
        errors = _format_errors(plan)
        if errors:
            raise ValueError(f"BAD_PLAN: {errors[0]['message']}")
        target = Path(args.plan).with_name(f"{plan['proposal_id']}.approval.json")
        approval = approve(plan, args.phases, args.approved_by, args.evidence,
                           load_json(str(target)) if target.is_file() else None)
        dump_json(approval, str(target))
        outlook = _Report()
        _check_tia(plan, None, None, outlook)
        dump_json({"ok": True, "file": str(target), "phases": approval["phases"], "plan_sha256": approval["plan_sha256"],
                   "warnings": [w for w in outlook.warnings if w["phase"] in args.phases]})
        return 0
    except (OSError, ValueError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
