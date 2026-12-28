#!/usr/bin/env python3
"""Generate read-only SeaRoc Next street-scene concept drawings and inventories."""
from __future__ import annotations

import argparse
import hashlib
from html import escape
import json
import math
from pathlib import Path
import random
import re

from _common import dist, load_json, point, point_in_polygon, polyline_length, segments_intersect

Point = tuple[float, float]
VERSION = 1
VARIANTS = {"formal": ("规整", "#376779"), "clustered": ("疏密", "#a75540"), "natural": ("自然", "#38775b")}
THEMES = {
    "west-gate": {
        "title": "西门停车楼前场", "subtitle": "双向步行与停车入口分开",
        "surface": "浅色透水石材", "trees": ("榉树", "椴树", "银杏"), "lamp": "低眩光柱灯",
        "street": "前场街", "views": ("西口步行入口", "停车楼长侧墙"),
        "reserve": ((101, 0, 135, 53), "车道及排队区"),
        "entrances": {"walk-west": (25, 3), "walk-east": (215, 3), "vehicle": (118, 3)},
        "paths": (
            ("walk-west", "西侧步行线", 4, ((25, 3), (25, 30), (60, 30), (60, 59))),
            ("walk-east", "东侧步行线", 4, ((215, 3), (215, 30), (180, 30), (180, 59))),
            ("crosswalk", "连续遮荫带", 4, ((60, 59), (180, 59))),
        ),
        "areas": (
            ("west-paving", "入口开敞铺面", "paving", ((33, 8), (93, 8), (93, 29), (34, 29))),
            ("east-paving", "等候铺面", "paving", ((147, 8), (205, 8), (205, 29), (147, 29))),
        ),
        "bodies": (("parking-hall", "停车楼保护足迹", "existing", (76, 72, 162, 115)),),
        "plantings": (("front-west", 12, 94, 43, 14), ("front-east", 147, 226, 43, 14),
                      ("wall", 36, 199, 125, 11), ("equipment", 170, 222, 101, 10)),
    },
    "waterfront": {
        "title": "临港货运与公共水岸", "subtitle": "背港装卸与岸上公共步道分带",
        "surface": "耐盐防滑铺面", "trees": ("榆树", "水松", "朴树"), "lamp": "向陆遮光灯",
        "street": "港区集疏运路", "views": ("公共步道入口", "望向岸上仓廊"),
        "reserve": ((16, 7, 222, 35), "货车连续通道与回转"),
        "entrances": {"public-west": (10, 65), "public-east": (229, 65), "freight": (120, 2)},
        "paths": (
            ("public-walk", "岸上公共步道", 5, ((10, 65), (19, 98), (60, 104), (111, 100), (163, 99), (205, 103), (221, 91), (229, 65))),
            ("view-walk", "观景口袋接入", 3, ((111, 100), (113, 120))),
        ),
        "areas": (
            ("lookout", "岸上观景口袋", "paving", ((96, 110), (134, 110), (137, 128), (99, 128))),
            ("rest-pocket", "岸上休息平台", "paving", ((158, 109), (193, 108), (191, 124), (157, 126))),
        ),
        "bodies": (("shed-west", "山墙背景", "massing", (36, 44, 106, 76)),
                   ("shed-east", "装卸仓廊", "massing", (131, 43, 198, 76))),
        "plantings": (("shore-west", 23, 89, 115, 26), ("shore-east", 143, 218, 114, 26),
                      ("warehouse-screen", 36, 199, 83, 16)),
    },
    "east-hill": {
        "title": "东山坡地学区", "subtitle": "顺坡校门广场与邻里慢行",
        "surface": "浅暖石材与雨水花带", "trees": ("枫树", "鹅耳枥", "乌桕"), "lamp": "暖色步道灯",
        "street": "等高线邻里街", "views": ("校门广场", "坡地街坊远视"),
        "reserve": ((142, 3, 225, 19), "接送车停靠带"),
        "entrances": {"school": (118, 3), "bus": (51, 3), "drop-off": (185, 2)},
        "paths": (
            ("entry-walk", "公交与校门步行联络", 4, ((51, 3), (51, 21), (118, 34), (118, 3))),
            ("contour-walk", "沿等高线缓坡步道", 4, ((118, 34), (169, 38), (204, 47), (222, 58))),
            ("steps", "台阶捷径", 3, ((204, 47), (223, 65), (223, 87))),
        ),
        "areas": (
            ("entry-square", "校门步行广场", "paving", ((78, 23), (144, 23), (151, 46), (76, 46))),
            ("pocket", "口袋绿地", "garden", ((161, 81), (221, 101), (220, 122), (163, 117))),
        ),
        "bodies": (("school", "小学主体", "school", (76, 54, 149, 100)),
                   ("low-housing", "住宅低轮廓", "massing", (180, 70, 216, 81)),
                   ("upper-block", "远侧较高轮廓", "massing", (75, 107, 148, 124))),
        "plantings": (("walk-low", 20, 71, 43, 12), ("gate", 72, 166, 48, 12),
                      ("upper", 26, 212, 130, 16), ("green", 163, 215, 113, 14)),
    },
}


def _edges(points: list[Point]):
    return zip(points, points[1:] + points[:1])


def _point(value) -> Point:
    result = point(value)
    if result is None or not all(math.isfinite(v) for v in result):
        raise ValueError("坐标必须为有限 x,z 文本数值或数对")
    return result


def _points(values, minimum: int) -> list[Point]:
    if not isinstance(values, list) or len(values) < minimum:
        raise ValueError(f"几何至少需要 {minimum} 个坐标")
    points = [_point(p) for p in values]
    if minimum == 3 and points[0] == points[-1]:
        points.pop()
    if len(points) < minimum or any(a == b for a, b in zip(points, points[1:])):
        raise ValueError("几何不能含零长边")
    if minimum == 3:
        edges = list(_edges(points))
        if len(set(points)) != len(points) or abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in edges)) < 1e-7:
            raise ValueError("多边形退化")
        for i, (a, b) in enumerate(edges):
            for j, (c, d) in enumerate(edges[i + 1:], i + 1):
                if j == i + 1 or (i == 0 and j == len(edges) - 1):
                    continue
                if _gap(a, b, c, d) < 1e-7:
                    raise ValueError("多边形边界自交")
    return points


def _rect(box) -> list[Point]:
    x0, z0, x1, z1 = box
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]


def _point_gap(p: Point, a: Point, b: Point) -> float:
    dx, dz = b[0] - a[0], b[1] - a[1]
    fraction = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / (dx * dx + dz * dz)
    t = max(0.0, min(1.0, fraction))
    return dist(p, (a[0] + t * dx, a[1] + t * dz))


def _gap(a: Point, b: Point, c: Point, d: Point) -> float:
    if segments_intersect(a, b, c, d):
        return 0.0
    return min(_point_gap(a, c, d), _point_gap(b, c, d), _point_gap(c, a, b), _point_gap(d, a, b))


def _contained(p: Point, polygon: list[Point]) -> bool:
    return point_in_polygon(p, polygon) or any(_point_gap(p, a, b) < 1e-7 for a, b in _edges(polygon))


def _fits(points: list[Point], form: str, radius: float, boundary, obstacles) -> bool:
    if not all(_contained(p, boundary) for p in points):
        return False
    if form == "point":
        p = points[0]
        return (
            all(_point_gap(p, a, b) >= radius for a, b in _edges(boundary))
            and all(not _contained(p, poly) and all(_point_gap(p, a, b) > radius for a, b in _edges(poly))
                    for poly in obstacles)
        )
    segments = list(_edges(points) if form == "polygon" else zip(points, points[1:]))
    if any(_gap(a, b, c, d) <= max(radius, 1e-7)
           for a, b in segments for c, d in _edges(boundary)):
        return False
    for poly in obstacles:
        if any(_contained(p, poly) for p in points):
            return False
        if form == "polygon" and any(_contained(p, points) for p in poly):
            return False
        if any(_gap(a, b, c, d) <= max(radius, 1e-7)
               for a, b in segments for c, d in _edges(poly)):
            return False
    return True


class Frontage:
    """Piecewise distance in metres along the supplied road edge, with an inward offset."""

    def __init__(self, line: list[Point], side: str, depth_m: float):
        self.line = line
        self.side = 1 if side == "left" else -1
        self.depth_m = depth_m
        self.lengths = [dist(a, b) for a, b in zip(line, line[1:])]
        self.length = sum(self.lengths)

    def locate(self, chainage: float, setback: float) -> tuple[Point, float]:
        remaining = chainage
        for idx, length in enumerate(self.lengths):
            if remaining <= length or idx == len(self.lengths) - 1:
                a, b = self.line[idx:idx + 2]
                ux, uz = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                return ((a[0] + remaining * ux - setback * self.side * uz,
                         a[1] + remaining * uz + setback * self.side * ux),
                        math.degrees(math.atan2(uz, ux)))
            remaining -= length
        raise AssertionError("frontage must have a segment")

    def map(self, xy: Point) -> Point:
        x, z = xy
        return self.locate(x * self.length / 240, z * self.depth_m / 140)[0]

    def project(self, p: Point) -> Point:
        lengths = []
        start = 0.0
        for (a, b), length in zip(zip(self.line, self.line[1:]), self.lengths):
            ux, uz = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            px, pz = p[0] - a[0], p[1] - a[1]
            along = min(length, max(0.0, px * ux + pz * uz))
            lengths.append((dist(p, (a[0] + along * ux, a[1] + along * uz)),
                            start + along, self.side * (ux * pz - uz * px)))
            start += length
        _, along, setback = min(lengths)
        return along, setback


def demo_site(scene: str) -> dict:
    boundary = {
        "west-gate": [(0, 0), (240, 0), (240, 117), (228, 140), (0, 140)],
        "waterfront": [(0, 0), (240, 0), (240, 112), (214, 133), (120, 140), (36, 136), (0, 115)],
        "east-hill": [(0, 0), (240, 0), (240, 117), (223, 140), (20, 140), (0, 118)],
    }[scene]
    return {"id": scene + "-sample", "boundary": boundary, "frontage": [(0, 0), (240, 0)], "inward": "left",
            "depth_m": 140, "source": {"kind": "illustrative", "label": "合成示意，边界及入口未实测"},
            "entrances": {}, "protection": []}


def _tree_chainages(start, end, spacing, variant, rng):
    if variant == "formal":
        count = max(1, math.floor((end - start) / spacing))
        return [(start + (idx + 0.5) * (end - start) / count, 0.0) for idx in range(count)]
    if variant == "clustered":
        x, cluster = start + 2, 0
        result = []
        while x <= end:
            count = (3, 5)[cluster % 2]
            result.extend((x + idx * 4.5, (-1) ** idx * 2.0) for idx in range(count) if x + idx * 4.5 <= end)
            x += max(spacing, count * 4.5 + 11)
            cluster += 1
        return result
    result, x = [], start + spacing / 3
    while x <= end:
        result.append((x, rng.uniform(-4.0, 4.0)))
        x += spacing * rng.uniform(0.65, 1.35)
    return result


def generate(scene: str, variant: str, site: dict, registry: dict | None = None, base_only: bool = False) -> dict:
    """Use local descriptions, without granting approval or asserting current site conditions."""
    theme = THEMES[scene]
    if not isinstance(site, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", str(site.get("id", ""))):
        raise ValueError("site.id 需为稳定的 ASCII ID")
    boundary = _points(site.get("boundary"), 3)
    line = _points(site.get("frontage"), 2)
    side = site.get("inward")
    depth = site.get("depth_m")
    if side not in {"left", "right"} or type(depth) not in {int, float} or not math.isfinite(depth) or depth <= 0:
        raise ValueError("inward 需为 left/right，depth_m 需为正数")
    if not isinstance(site.get("source"), dict) or not site["source"].get("label"):
        raise ValueError("需记录地块与临街来源 source.label")
    frontage = Frontage(line, side, depth)
    if any(not _contained(p, boundary) for p in line):
        raise ValueError("临街折线顶点须在地块内或边缘")
    if any(segments_intersect(a, b, c, d) for a, b in zip(line, line[1:]) for c, d in _edges(boundary)):
        raise ValueError("临街折线不可穿越地块边界")
    if not any(_contained(frontage.locate(frontage.length * f, min(depth / 4, 4))[0], boundary)
               for f in (0.25, 0.5, 0.75)):
        raise ValueError("临街 inward 方向没有朝向地块")
    seed_key = f"{VERSION}/{scene}/{site['id']}/{variant}"
    seed = int.from_bytes(hashlib.sha256(seed_key.encode()).digest()[:8], "big")
    placements, suppressed, protections = [], [], []

    for item in site.get("protection", []):
        protections.append({"label": str(item["label"]), "polygon": _points(item["polygon"], 3), "source": "site"})
    if registry is not None:
        if not isinstance(registry, dict):
            raise ValueError("空间台账需为对象")
        input_id = site["source"].get("save_id")
        registry_id = registry.get("save_id") or (registry.get("identity") or {}).get("save_id")
        synthetic = site["source"].get("synthetic")
        registry_synthetic = (registry.get("identity") or {}).get("synthetic", registry.get("synthetic"))
        if not input_id or input_id != registry_id or type(synthetic) is not bool or synthetic is not registry_synthetic:
            raise ValueError("空间台账与设计输入需为同存档且 synthetic 一致")
        for item in registry.get("reserved_corridors", []):
            if item.get("z_layer") != "0m":
                continue
            protections.append({"label": str(item["name"]), "polygon": _points(_rect(item["rect"]), 3),
                                "source": "spatial-registry"})
    reserve, reserve_name = theme["reserve"]
    protections.append({"label": reserve_name, "polygon": [frontage.map(p) for p in _rect(reserve)],
                        "source": "design-reserve"})
    avoid = [p["polygon"] for p in protections]

    def add(id_, label, layer, tier, form, points, *, width=0.0, metadata=None):
        radius = width / 2
        if not _fits(points, form, radius, boundary, avoid):
            suppressed.append({"id": id_, "label": label, "reason": "BOUNDARY_OR_KEEP_CLEAR"})
            return False
        geometry = {"type": form, "points_xz": points}
        centre = points[0] if form == "point" else tuple(sum(v) / len(points) for v in zip(*points))
        chainage, setback = frontage.project(centre)
        _, angle = frontage.locate(chainage, setback)
        placements.append({
            "id": id_, "label": label, "layer": layer, "tier": tier, "geometry": geometry, "width_m": width,
            "relative": {"chainage_m": round(chainage, 4), "setback_m": round(setback, 4),
                         "frontage_angle_from_east_deg": round(angle, 4)},
            **(metadata or {}),
        })
        if form == "polygon" and layer == "buildings":
            avoid.append(points)
        return True

    for id_, label, kind, box in theme["bodies"]:
        geometry = [frontage.map(p) for p in _rect(box)]
        if kind == "existing":
            # An assumed demo footprint is only context. Real inputs supply their observed geometry explicitly.
            if site["source"].get("kind") == "illustrative":
                protections.append({"label": label, "polygon": geometry, "source": "design-context"})
                avoid.append(geometry)
            continue
        add(id_, label, "buildings", "basic", "polygon", geometry,
            metadata={"kind": kind, "prefab_hint": "ElementarySchool01" if kind == "school" else None,
                      "availability": "massing_only"})

    overrides = site.get("entrances", {})
    if not isinstance(overrides, dict) or not set(overrides).issubset(theme["entrances"]):
        raise ValueError("entrances 只接收此场景的入口 ID 到 x,z 坐标")
    entrances = {key: {"at": _point(overrides[key]) if key in overrides else frontage.map(xy),
                       "source": "provided" if key in overrides else "illustrative"}
                 for key, xy in theme["entrances"].items()}
    for key, value in entrances.items():
        value["inside_boundary"] = _contained(value["at"], boundary)
        if not value["inside_boundary"]:
            suppressed.append({"id": key, "label": key, "reason": "ENTRANCE_OUTSIDE_BOUNDARY"})

    # Body footprints remain protected while landscape paving can overlap a designed walking route.
    for id_, label, kind, polygon in theme["areas"]:
        add(id_, label, "public-realm", "basic", "polygon", [frontage.map(p) for p in polygon],
            metadata={"kind": kind, "availability": "surface_concept"})
    active_paths = []
    for id_, label, width, route in theme["paths"]:
        points = [frontage.map(p) for p in route]
        for idx, pos in enumerate(route):
            for key, template_at in theme["entrances"].items():
                if pos == template_at:
                    points[idx] = entrances[key]["at"]
        if any(a == b for a, b in zip(points, points[1:])):
            suppressed.append({"id": id_, "label": label, "reason": "DEGENERATE_PATH"})
            continue
        if add(id_, label, "walking", "basic", "line", points, width=width,
               metadata={"kind": "steps" if id_ == "steps" else "walk",
                         "availability": "concept_only" if id_ == "steps" else "existing_planning_channel",
                         "prefab_hint": None if id_ == "steps" else "Pavement Path",
                         "slope": "unverified"}):
            active_paths.append((points, width / 2))

    def decor(id_, label, kind, at, width):
        clearance = width / 2
        if any(_point_gap(at, a, b) <= clearance + half_width
               for route, half_width in active_paths for a, b in zip(route, route[1:])):
            suppressed.append({"id": id_, "label": label, "reason": "WALKING_CLEARANCE"})
            return
        if any(row["geometry"]["type"] == "point" and
               dist(at, row["geometry"]["points_xz"][0]) < clearance + row["width_m"] / 2 for row in placements):
            suppressed.append({"id": id_, "label": label, "reason": "PLACEMENT_CLEARANCE"})
            return
        add(id_, label, "planting" if kind == "tree" else "furniture", "decoration", "point", [at],
            width=width, metadata={"kind": kind, "availability": "illustration_only"})

    if not base_only:
        for strip, start, end, z, spacing in theme["plantings"]:
            strip_rng = random.Random(seed_key + "/" + strip)
            for i, (x, shift) in enumerate(_tree_chainages(start, end, spacing, variant, strip_rng)):
                tree = theme["trees"][2 if i % 5 == 0 else i % 2]
                decor(f"tree-{strip}-{i + 1:02d}", tree, "tree",
                      frontage.map((x, z + shift)), 5.4 if i % 5 == 0 else 3.8)
            if strip.endswith("east") or strip in {"gate", "wall"}:
                for i, x in enumerate(range(start + 7, end, 30), 1):
                    decor(f"lamp-{strip}-{i:02d}", theme["lamp"], "lamp", frontage.map((x, z - 6)), 1.2)
                    decor(f"seat-{strip}-{i:02d}", "休息坐凳", "bench", frontage.map((x + 4, z - 6)), 2.6)

        if scene == "west-gate":
            for i, x in enumerate((82, 88, 152, 158), 1):
                decor(f"bollard-{i:02d}", "前场短柱", "bollard", frontage.map((x, 14)), 1.0)
            for i, x in enumerate((36, 205), 1):
                decor(f"wayfinding-{i:02d}", "入口导视", "wayfinding", frontage.map((x, 34)), 1.2)

    basis = "illustrative" if site["source"].get("kind") == "illustrative" else "provided_geometry"
    return {
        "schema_version": VERSION, "scene": scene, "variant": variant, "variant_label": VARIANTS[variant][0],
        "title": theme["title"], "site_id": site["id"], "source": site["source"], "geometry_basis": basis,
        "seed": f"{seed:016x}", "units": "m", "coordinate_system": "world x east / z north",
        "status": "DESIGN_ONLY", "authorization": None, "base_only": base_only,
        "palette": {"surface": theme["surface"], "tree": theme["trees"], "lamp": theme["lamp"],
                    "accent": VARIANTS[variant][1]},
        "boundary": boundary, "frontage": {"points_xz": line, "inward": side, "length_m": round(frontage.length, 4)},
        "entrances": entrances, "protection": protections, "placements": placements, "suppressed": suppressed,
        "placement_summary": {"basic": sum(p["tier"] == "basic" for p in placements),
                              "decoration": sum(p["tier"] == "decoration" for p in placements),
                              "suppressed": len(suppressed)},
        "planning_handoff": _planning_handoff(placements, site["id"]),
    }



def _planning_handoff(placements: list[dict], site_id: str) -> dict:
    """Create draft plan_parts node/link geometry only. No phase or approval is implied."""
    walk = [p for p in placements if p["availability"] == "existing_planning_channel"]
    nodes, links = {}, []
    used_edges = set()
    for row in walk:
        points = row["geometry"]["points_xz"]
        row["length_m"] = round(polyline_length(points), 4)
        for a, b in zip(points, points[1:]):
            edge = frozenset((a, b))
            if edge in used_edges:
                continue
            used_edges.add(edge)
            for x, z in (a, b):
                if (x, z) not in nodes:
                    nodes[x, z] = {"id": f"NEXT-{site_id}-N{len(nodes) + 1}", "x": x, "z": z}
            links.append({"id": f"NEXT-{site_id}-L{len(links) + 1}", "net": "path",
                          "prefab": row["prefab_hint"], "from": nodes[a]["id"], "to": nodes[b]["id"]})
    return {
        "tools": ["plan_parts", "city_plan", "render_planning_map"],
        "walk_candidate_ids": [row["id"] for row in walk],
        "candidate_set": {"nodes": list(nodes.values()), "links": links},
        "asset_and_connection_state": "unverified",
        "requires_plan_binding": True,
    }


def _svg(board: dict) -> str:
    geometry, theme = board["boundary"], THEMES[board["scene"]]
    accent = board["palette"]["accent"]
    xmin, xmax = min(p[0] for p in geometry), max(p[0] for p in geometry)
    zmin, zmax = min(p[1] for p in geometry), max(p[1] for p in geometry)
    scale = min(668 / (xmax - xmin + 24), 420 / (zmax - zmin + 32))
    xc, zc = (xmin + xmax) / 2, (zmin + zmax) / 2

    def to_pixel(p):
        return 376 + (p[0] - xc) * scale, 375 - (p[1] - zc) * scale

    def coords(points):
        return " ".join(f"{x:.2f},{y:.2f}" for x, y in map(to_pixel, points))

    def text(x, y, content, *, size=13, fill="#214148", weight=400):
        return f'<text x="{x:g}" y="{y:g}" fill="{fill}" font-size="{size}" font-weight="{weight}">{escape(str(content))}</text>'

    def poly(points, attrs):
        return f'<polygon points="{coords(points)}" {attrs}/>'

    def line(points, attrs):
        return f'<polyline points="{coords(points)}" fill="none" {attrs}/>'

    start = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 720" width="1080" height="720" '
        'font-family="Microsoft YaHei, Noto Sans CJK SC, PingFang SC, sans-serif" role="img" aria-labelledby="title description">',
        f'<title id="title">{escape(board["title"])} · {escape(board["variant_label"])}</title>',
        f'<desc id="description">{escape(theme["subtitle"])}，俯视方案及入口、轮廓、夜景示意。</desc>',
        '<defs>',
        '<pattern id="grid" width="16" height="16" patternUnits="userSpaceOnUse">'
        '<path d="M16 0H0V16" stroke="#64867b" stroke-opacity=".17" stroke-width=".65" fill="none"/></pattern>',
        '<pattern id="stone" width="12" height="8" patternUnits="userSpaceOnUse">'
        '<rect width="12" height="8" fill="#eadcc1"/><path d="M0 0H12M0 8H12M6 0V8" '
        'stroke="#cbb29d" stroke-width=".6"/></pattern>',
        '<pattern id="protected-fill" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate(35)">'
        '<rect width="9" height="9" fill="#eddbc7"/><path d="M0 0V9" stroke="#bb8166" stroke-width="1.6"/></pattern>',
        '<pattern id="water" width="38" height="16" patternUnits="userSpaceOnUse">'
        '<rect width="38" height="16" fill="#c5e2e5"/><path d="M0 5Q5 2 10 5T20 5T30 5T40 5M9 13Q14 10 19 13T29 13" '
        'stroke="#8dbec4" stroke-width=".8" fill="none"/></pattern>',
        '<radialGradient id="lamp-glow"><stop stop-color="#ffd18e" stop-opacity=".85"/>'
        '<stop offset="1" stop-color="#ffd18e" stop-opacity="0"/></radialGradient>',
        '<clipPath id="map-frame"><rect x="36" y="132" width="686" height="475" rx="12"/></clipPath>',
        f'<clipPath id="parcel"><polygon points="{coords(geometry)}"/></clipPath>',
        '</defs>',
        '<rect width="1080" height="720" rx="16" fill="#f8f5eb"/>',
        '<rect x="36" y="30" width="38" height="5" rx="2" fill="' + accent + '"/>',
        text(87, 36, "SEAROC NEXT  /  场景图纸", size=13, weight=700),
        text(36, 82, board["title"], size=34, weight=700),
        text(37, 108, theme["subtitle"], size=15, fill="#506763"),
        '<rect x="882" y="52" width="162" height="44" rx="22" fill="' + accent + '"/>',
        text(910, 80, board["variant_label"] + (" · 基础版" if board["base_only"] else " · 方案"), size=17, fill="#ffffff", weight=700),
        '<rect x="36" y="132" width="686" height="475" rx="12" fill="#e5e9d9" stroke="#b5c0ad"/>',
        '<g clip-path="url(#map-frame)">',
    ]
    map_layers = []
    if board["scene"] == "waterfront":
        map_layers.append('<rect x="36" y="132" width="686" height="475" fill="url(#water)"/>')
    map_layers.extend([
        poly(geometry, 'fill="#dce6c9" stroke="none"'),
        '<rect x="36" y="132" width="686" height="475" fill="url(#grid)" clip-path="url(#parcel)"/>',
    ])
    if board["scene"] == "east-hill":
        map_layers.append('<g clip-path="url(#parcel)" fill="none" stroke="#7b9274" stroke-width=".95" opacity=".58">')
        for y in range(192, 442, 24):
            map_layers.append(f'<path d="M53 {y} Q171 {y-30} 286 {y-4} T491 {y+9} T717 {y-7}"/>')
        map_layers.append('</g>')
    if board["scene"] == "west-gate":
        for y in range(198, 390, 32):
            map_layers.append(f'<path d="M36 {y}H722" stroke="#fafbee" stroke-opacity=".45"/>')

    frontier = board["frontage"]["points_xz"]
    map_layers.extend([
        '<g id="roads">',
        line(frontier, 'stroke="#56686e" stroke-width="24" stroke-linejoin="round"'),
        line(frontier, 'stroke="#ecdfaa" stroke-width="1.5" stroke-dasharray="10 10"'),
        '</g><g id="protection" clip-path="url(#parcel)">',
    ])
    for region in board["protection"]:
        existing = region["source"] == "design-context"
        attrs = ('fill="#687982" stroke="#425662" stroke-width="2"' if existing else
                 'fill="url(#protected-fill)" fill-opacity=".9" stroke="#ad5d43" stroke-dasharray="5 4"')
        map_layers.append(poly(region["polygon"], attrs))
        if region["source"] in {"design-reserve", "design-context"}:
            points = region["polygon"]
            x, y = to_pixel((sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)))
            map_layers.append(text(x - 36, y + 3, region["label"], size=11, fill="#ffffff" if existing else "#653720"))
    map_layers.append('</g>')
    rows = board["placements"]
    for layer in ("public-realm", "buildings", "walking", "planting", "furniture"):
        map_layers.append(f'<g id="{layer}">')
        for row in (p for p in rows if p["layer"] == layer):
            points = row["geometry"]["points_xz"]
            map_layers.append(f'<g data-item="{row["id"]}"><title>{escape(row["label"])}</title>')
            if layer == "public-realm":
                fill = "#a3bf88" if row["kind"] == "garden" else "url(#stone)"
                map_layers.append(poly(points, f'fill="{fill}" stroke="#b69b7a" stroke-width=".8"'))
            elif layer == "buildings":
                map_layers.append(poly(points, 'fill="#203941" opacity=".22" transform="translate(4 6)"'))
                map_layers.append(poly(points, 'fill="#7b8c8c" stroke="#465f62" stroke-width="1.4"'))
                inner = [[(p[0] + sum(a[0] for a in points) / len(points)) / 2,
                          (p[1] + sum(a[1] for a in points) / len(points)) / 2] for p in points]
                map_layers.append(poly(inner, 'fill="#a3b1a5" stroke="#bac8b7" stroke-width="1"'))
            elif layer == "walking":
                attrs = f'stroke-linecap="round" stroke-linejoin="round" stroke-width="{row["width_m"] * scale:.2f}"'
                map_layers.append(line(points, f'{attrs} stroke="#fff9e5"'))
                map_layers.append(line(points, f'stroke="{accent}" stroke-width="1.1" stroke-dasharray="{"2 3" if row["kind"] == "steps" else "6 4"}"'))
            else:
                x, y = to_pixel(points[0])
                radius = row["width_m"] * scale / 2
                if row["kind"] == "tree":
                    colors = ("#567e50", "#79965b", "#aa944d")
                    fill = colors[board["palette"]["tree"].index(row["label"])]
                    map_layers.append(f'<circle cx="{x+1.7:.2f}" cy="{y+2.2:.2f}" r="{radius:.2f}" fill="#314035" opacity=".23"/>')
                    map_layers.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius:.2f}" fill="{fill}" stroke="#526a4a" stroke-width=".6"/>')
                    map_layers.append(f'<circle cx="{x-radius*.2:.2f}" cy="{y-radius*.2:.2f}" r="{radius*.56:.2f}" fill="#e5eeb5" opacity=".34"/>')
                else:
                    fill = {"lamp": "#efbd59", "bench": "#a66e54",
                            "bollard": "#4c6870", "wayfinding": accent}[row["kind"]]
                    map_layers.append(f'<rect x="{x-radius:.2f}" y="{y-radius/2:.2f}" width="{2*radius:.2f}" height="{radius:.2f}" rx="1" fill="{fill}" stroke="#494d48" stroke-width=".66"/>')
            map_layers.append('</g>')
        map_layers.append('</g>')
    map_layers.append(poly(geometry, 'fill="none" stroke="#52786b" stroke-width="1.5" stroke-dasharray="6 4"'))
    map_layers.append('<g id="entrances">')
    for id_, entrance in board["entrances"].items():
        if entrance["inside_boundary"]:
            x, y = to_pixel(entrance["at"])
            fill = "#b65c46" if id_ in {"vehicle", "freight", "drop-off"} else "#286b6b"
            map_layers.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="{fill}" stroke="#ffffff" stroke-width="1.5">'
                              f'<title>{id_} · {entrance["source"]}</title></circle>')
    map_layers.append('</g>')
    ground_scale = 10 ** math.floor(math.log10(125 / scale))
    bar_m = max(unit * ground_scale for unit in (1, 2, 5) if unit * ground_scale * scale <= 125)
    geometry_note = "合成边界" if board["geometry_basis"] == "illustrative" else "输入边界"
    tail = [
        '</g>',
        text(52, 155, f"{theme['street']} · {geometry_note}", size=11, weight=700),
        '<path d="M680 179L685 160l5 19-5-4z" fill="#214148"/>',
        text(681, 153, "N", size=12, weight=700),
        '<rect x="48" y="554" width="223" height="41" rx="6" fill="#f8f5eb" fill-opacity=".94"/>',
        f'<path d="M61 566v9h{bar_m * scale:.2f}v-9" fill="none" stroke="#214148" stroke-width="1.5"/>',
        text(61, 589, "0", size=10), text(68 + bar_m * scale, 578, f"{bar_m:g} m", size=11),
        text(186, 589, "北向 · 米", size=10),
        text(36, 638, "图例", size=13, weight=700),
    ]
    for i, (name, color) in enumerate((("临街道路", "#56686e"), ("主体或体量", "#7b8c8c"),
                                       ("步行线", accent), ("树与摆件", "#79965b"), ("保留区", "#bf876d"))):
        x = 89 + i * 124
        tail.extend([f'<rect x="{x}" y="626" width="14" height="12" rx="2" fill="{color}"/>', text(x + 21, 637, name, size=12)])
    basic = board["placement_summary"]["basic"]
    decor = board["placement_summary"]["decoration"]
    tail.extend([
        '<path d="M36 659H1044" stroke="#c8cfc0"/>',
        text(36, 683, "基础要素 " + str(basic) + "  /  装饰点 " + str(decor), size=12),
        text(697, 683, "示意图  ·  接入、资产与施工条件待核", size=12, fill="#805344"),
        '</svg>',
    ])
    # The inset silhouettes indicate design intent. They do not infer terrain or heights from a plan view.
    cards = []
    for top, title, label in ((132, "入口人视", theme["views"][0]), (294, "远处轮廓", theme["views"][1]),
                              (456, "夜间照明", theme["lamp"] if decor else "基础版无装饰灯具")):
        night = top == 456
        cards.extend([
            f'<rect x="740" y="{top}" width="304" height="151" rx="12" fill="{"#203740" if night else "#edf0e4"}" stroke="#bcc8b7"/>',
            text(754, top + 23, title, size=15, weight=700, fill="#fff3d8" if night else "#214148"),
            text(754, top + 42, label, size=11, fill="#d7d9c5" if night else "#506763"),
        ])
        horizon = top + 117
        cards.append(f'<path d="M754 {horizon}Q892 {horizon - 10} 1029 {horizon}" fill="none" stroke="{"#77949c" if night else "#a6b5a3"}"/>')
        if top == 132:
            cards.append(f'<path d="M787 {horizon + 12}L873 {horizon - 26}H917L988 {horizon + 12}Z" fill="#d6bda1"/>')
        backdrop = {"west-gate": [(845, 93, 42)], "waterfront": [(813, 67, 32), (903, 70, 28)],
                    "east-hill": [(813, 47, 20), (862, 65, 37), (936, 38, 52)]}[board["scene"]]
        for i, (x, width, height) in enumerate(backdrop):
            top_y = horizon - height
            cards.append(f'<path d="M{x} {horizon}V{top_y}h{width}v{height}Z" fill="{"#4e6972" if night else "#859b91"}"/>')
            if top != 294:
                for window in range(x + 10, x + width - 4, 13):
                    cards.append(f'<path d="M{window} {top_y + 9}v11" stroke="{"#aabdba" if night else "#dce6d6"}" stroke-width="3"/>')
        for x in (783, 808, 993, 1008):
            if top == 456 and decor and any(row["kind"] == "lamp" for row in rows):
                cards.append(f'<circle cx="{x}" cy="{horizon - 14}" r="25" fill="url(#lamp-glow)"/>')
                cards.append(f'<path d="M{x} {horizon}v-22" stroke="#cbb997" stroke-width="1.3"/>')
            elif top != 456 and decor:
                cards.append(f'<path d="M{x} {horizon}v-19" stroke="#72634b" stroke-width="1.6"/>')
                cards.append(f'<circle cx="{x}" cy="{horizon - 24}" r="8" fill="#779664"/>')
        cards.append(text(754, top + 141, "示意剖景", size=10, fill="#d7d9c5" if night else "#506763"))
    return "\n".join(start + map_layers + tail[:1] + cards + tail[1:]) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="生成九组演示图和清单")
    source.add_argument("--site", type=Path, help="用户提供的地块、临街、入口和保护面 JSON")
    parser.add_argument("--scene", choices=THEMES)
    parser.add_argument("--variant", choices=VARIANTS)
    parser.add_argument("--registry", type=Path, help="可选同存档空间台账，只读地面保留走廊")
    parser.add_argument("--base-only", action="store_true", help="只绘基础图层")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.demo and (args.scene or args.variant or args.registry):
        parser.error("--demo 批量出图，不接收 --scene/--variant/--registry")
    if args.site and not (args.scene and args.variant):
        parser.error("--site 需指定 --scene 和 --variant")
    try:
        if args.demo:
            boards = [generate(scene, v, demo_site(scene), base_only=args.base_only)
                      for scene in THEMES for v in VARIANTS]
        else:
            registry = load_json(str(args.registry)) if args.registry else None
            boards = [generate(args.scene, args.variant, load_json(str(args.site)), registry, args.base_only)]
        texts = {}
        for board in boards:
            stem = f'{board["scene"]}-{board["variant"]}'
            texts[args.out / f"{stem}.svg"] = _svg(board)
            texts[args.out / f"{stem}.json"] = json_text(board)
        for path, value in texts.items():
            if path.exists() and path.read_bytes() != value.encode("utf-8"):
                raise ValueError(f"输出已有不同文件，请更换目录：{path}")
        args.out.mkdir(parents=True, exist_ok=True)
        for path, value in texts.items():
            if not path.exists():
                with path.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(value)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, f"next_scene: {exc}\n")
    return 0


def json_text(board: dict) -> str:
    """Pretty printed stable output for use in design notes and the dashboard."""
    return json.dumps(board, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
