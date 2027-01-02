#!/usr/bin/env python3
"""decor_layout.py — 小品与铺面布局生成器：多边形 + 风格 → 装饰清单、平面图。

纯离线、确定性，不连桥、不读日志。decor.py 只调用 styles()、layout()、draw()。
坐标为世界 x/z 米；rotation 为度，0 = 正面朝 +Z，朝向 (dx, dz) 时取 atan2(dx, dz)。
用法见 docs/decor.md。
"""
from __future__ import annotations

import math
import re
from heapq import heappop, heappush

from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.ops import linemerge, polylabel, unary_union

MAX_ITEMS = 500       # 一份文件合计件数上限（桥的批量上限）
MAX_NODES = 120       # 桥限 128，留余量
MIN_EDGE = 0.4        # 游戏最小 0.375 m
MIN_AREA = 2.5
GAP = 0.3             # 物件之间净距

# 名字: (宽 x, 深 z, 高, 类别, DLC)。尺寸取自游戏资产包围盒；绿篱长边沿本地 Z。
ASSETS = {
    "GardenBench01": (2.12, 0.74, 0.98, "bench", None),
    "GardenBench02": (2.11, 0.99, 1.05, "bench", None),
    "GardenBench03": (2.06, 0.77, 0.97, "bench", None),
    "GardenBench04": (2.11, 0.56, 0.56, "bench", None),
    "ParkBench01": (2.06, 0.82, 0.96, "bench", "BridgesAndPorts"),
    "ParkBench02": (2.06, 0.82, 0.96, "bench", "BridgesAndPorts"),
    "OutdoorSofa01": (2.16, 0.78, 0.92, "bench", None),
    "DeckChair01": (0.75, 1.33, 1.08, "bench", None),
    "GardenLight01": (0.13, 0.13, 0.62, "low_lamp", None),
    "GardenLight02": (0.29, 0.29, 0.61, "low_lamp", None),
    "GardenLight03": (0.16, 0.16, 0.60, "low_lamp", None),
    "LightpolePark01": (0.47, 0.47, 3.22, "lamp", None),
    "LightpolePark02": (0.43, 0.43, 3.23, "lamp", None),
    "LightpolePark04": (0.37, 0.31, 3.27, "lamp", None),
    "EU_LightpolePark01": (0.41, 0.41, 3.06, "lamp", None),
    "NA_LightpolePark01": (0.47, 0.39, 3.20, "lamp", None),
    "Flowerbed01": (2.53, 2.51, 1.11, "flowerbed", None),
    "Flowerbed02": (1.69, 2.43, 1.06, "flowerbed", None),
    "GardenBed01WideLow": (2.00, 2.00, 0.86, "flowerbed", None),
    "GardenBed01NarrowLow": (1.17, 2.06, 0.78, "flowerbed", None),
    "FlowerPot01": (1.11, 1.10, 1.10, "pot", None),
    "FlowerPot02": (0.65, 0.65, 0.97, "pot", None),
    "PlantPot01": (1.11, 1.10, 1.10, "pot", None),
    "FlowerBushCity01": (1.69, 1.72, 1.30, "bush", None),
    "FlowerBushCity02": (2.14, 2.25, 1.39, "bush", None),
    "GreenBushCity01": (1.38, 1.32, 0.97, "bush", None),
    "GreenBushCity02": (1.39, 1.40, 1.44, "bush", None),
    "HedgePieceLow01": (1.06, 4.08, 1.10, "hedge", None),
    "HedgePieceLow02": (1.24, 4.20, 1.19, "hedge", None),
    "HedgePieceHigh01": (1.13, 4.12, 2.13, "hedge", None),
    "SmallFountain01": (4.03, 3.62, 3.19, "fountain", None),
    "SmallFountain02": (3.39, 3.40, 3.30, "fountain", None),
    "SmallFountain03": (4.16, 4.19, 2.14, "fountain", None),
    "LargeFountain01": (9.31, 9.30, 0.77, "fountain", None),
    "LargeFountain02": (8.87, 9.41, 6.67, "fountain", None),
    "LargeFountain03": (9.11, 9.11, 8.34, "fountain", None),
    "Gazebo01": (6.45, 6.45, 5.53, "gazebo", None),
    "Gazebo02": (6.21, 6.10, 6.02, "gazebo", None),
    "Gazebo03": (7.56, 6.54, 7.24, "gazebo", None),
    "Pergola01": (3.98, 4.24, 2.91, "gazebo", None),
    "Pergola02": (4.56, 4.20, 2.85, "gazebo", None),
    "PergolaSmall01": (3.98, 3.11, 2.91, "gazebo", None),
    "BicycleStatue01": (7.83, 2.56, 8.22, "statue", None),
    "ParkFlutistStatue01": (1.46, 1.46, 3.64, "statue", "ParkAdventures"),
    "Trashbin01": (0.62, 0.64, 0.92, "bin", None),
    "Bollard01": (0.24, 0.24, 0.90, "bollard", None),
    "Parasol01": (3.25, 3.56, 2.62, "parasol", None),
    "Parasol02": (2.82, 3.18, 2.56, "parasol", None),
    "Table01": (1.80, 1.83, 0.73, "table", None),
    "TableSet01": (3.40, 3.19, 0.89, "table", None),
}
SURFACES = tuple(f"{n} Surface {i}" for n, ids in (
    ("Tiles", ("01", "02", "03")), ("Concrete", ("01", "02")), ("Pavement", ("01", "02")),
    ("Grass", ("01", "02")), ("Sand", ("01", "02")), ("Park Stone", ("01", "02")), ("Park Brick", ("01",)),
    ("Park Concrete", ("01",)), ("Forestry", ("01",))) for i in ids)


# seed 在这几组同类件里轮换
VARIANTS = (("GardenBench01", "GardenBench03", "GardenBench02"), ("FlowerPot01", "PlantPot01"),
            ("FlowerBushCity01", "FlowerBushCity02"))


def radius(name: str) -> float:
    w, d = ASSETS[name][:2]
    return max(w, d) / 2


def _tiles(*n):
    return dict(zip(("field", "band", "focal", "path", "inlay"), n))


_T1, _T2, _T3 = "Tiles Surface 01", "Tiles Surface 02", "Tiles Surface 03"
_C1, _C2 = "Concrete Surface 01", "Concrete Surface 02"
PALETTES = {
    "classic": ("经典灰", _tiles(_T1, _T3, _T1, _C2, _T3)),
    "sandstone": ("暖砂岩", _tiles(_T2, _T3, _C2, _T2, _T3)),
    "modern": ("现代混凝土", _tiles(_C2, _T3, _C1, _C2, _T3)),
    "brick": ("红砖", _tiles("Park Brick Surface 01", _T1, _T2, _T2, _T3)),
}

_COMMON = {
    "bench": (None, "长椅预制件名"), "lamp": (None, "高灯预制件名"), "low_lamp": (None, "矮庭院灯预制件名"),
    "pot": (None, "盆栽预制件名"), "flowerbed": (None, "花坛预制件名"), "bush": (None, "灌木花丛预制件名"),
    "hedge_piece": (None, "绿篱段预制件名"), "fountain_piece": (None, "喷泉预制件名"),
    "field": (None, "主铺铺面名"), "band": (None, "边带铺面名"), "focal": (None, "中心铺面名"),
    "path": (None, "步道铺面名"), "inlay": (None, "嵌条铺面名"),
    "spacing": (1.0, "间距倍数，大于 1 更稀"),
}
STYLES = {
    "garden": ("中央绿地", "步道从各入口通向中心小广场，中心物，长椅朝中心，庭院灯、花坛、绿篱收边，其余留草", "classic", {
        "center": ("fountain", "中心物：fountain 喷泉 / gazebo 凉亭 / flowerbed 花坛 / none"),
        "path_width": (2.4, "步道宽 米"), "plaza_radius": (None, "中心广场半径 米，默认按地块大小"),
        "hedge": (True, "绿篱收边"), "lamps": (True, "灯"), "benches": (True, "长椅")}),
    "forecourt": ("宅邸前庭", "铺装加边带，中轴步道，两侧对称草坪花坛、绿篱、灯，可选喷泉；focus 填宅门，entrances 填院门",
                  "sandstone", {
                      "fountain": (True, "中轴喷泉"), "lawn": (True, "两侧对称草坪花圃"), "hedge": (True, "绿篱"),
                      "walk_width": (3.0, "中轴步道宽 米"), "band_width": (1.2, "边带宽 米")}),
    "promenade": ("沿岸步道", "沿海侧边线铺带状步道，长椅面海，灯和花箱；focus 填海上任意一点", "sandstone", {
        "band_width": (1.0, "临水边带宽 米"), "sea_line": (None, "手工指定临水线 [[x,z],...]"),
        "planters": (True, "花箱")}),
    "plaza": ("小广场", "满铺主铺加边带，中心物和环形嵌条，周边灯和花箱", "modern", {
        "center": ("fountain", "中心物：fountain / statue / gazebo / flowerbed / none"),
        "band_width": (1.6, "边带宽 米"), "benches": (True, "长椅")}),
}


def styles() -> list[dict]:
    return [{"style": key, "name": name, "description": desc, "palette": default,
             "palettes": {k: v[0] for k, v in PALETTES.items()},
             "options": {k: {"default": d, "help": h} for k, (d, h) in {**extra, **_COMMON}.items()}}
            for key, (name, desc, default, extra) in STYLES.items()]


# ---------------------------------------------------------------- 几何

def _unit(dx, dz):
    n = math.hypot(dx, dz)
    return (dx / n, dz / n) if n > 1e-9 else (0.0, 1.0)


def _yaw(dx, dz):
    return math.degrees(math.atan2(dx, dz)) % 360


def footprint(x, z, rotation, w, d) -> Polygon:
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    return Polygon([(x + a * w / 2 * c + b * d / 2 * s, z - a * w / 2 * s + b * d / 2 * c)
                    for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))])


def _polys(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for part in getattr(g, "geoms", []) for p in _polys(part)]


def _disc(c, r, n=32):
    n = max(12, min(n, int(2 * math.pi * r / 0.7)))
    return Polygon([(c[0] + r * math.sin(2 * math.pi * i / n), c[1] + r * math.cos(2 * math.pi * i / n))
                    for i in range(n)])


def _main_axis(poly):
    """最小外接矩形的长边方向、长、宽。"""
    pts = list(poly.minimum_rotated_rectangle.exterior.coords)
    a = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    b = (pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
    long_, short = (a, b) if math.hypot(*a) >= math.hypot(*b) else (b, a)
    u = _unit(*long_)
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
        u = (-u[0], -u[1])
    return u, math.hypot(*long_), math.hypot(*short)


def _edges(poly):
    """外轮廓各边：起点、单位切向、长度、指向多边形内侧的法向。"""
    pts = list(poly.simplify(0.05).exterior.coords)
    ccw = Polygon(pts).exterior.is_ccw
    for (ax, az), (bx, bz) in zip(pts, pts[1:]):
        length = math.hypot(bx - ax, bz - az)
        if length < 1e-6:
            continue
        u = ((bx - ax) / length, (bz - az) / length)
        yield (ax, az), u, length, ((-u[1], u[0]) if ccw else (u[1], -u[0]))


def _split(poly, angle):
    """游戏铺面没有洞、节点有限：沿主轴方向切开。"""
    holes = sorted(poly.interiors, key=lambda r: -Polygon(r).area)
    if not holes and len(poly.exterior.coords) - 1 <= MAX_NODES:
        return [poly]
    target = Polygon(holes[0]) if holes else poly
    origin = target.representative_point() if holes else poly.centroid
    local = affinity.rotate(poly, -angle, origin=origin, use_radians=True)
    x0, z0, x1, z1 = local.bounds
    if not holes and z1 - z0 > x1 - x0:
        halves = (box(x0 - 1, z0 - 1, x1 + 1, origin.y), box(x0 - 1, origin.y, x1 + 1, z1 + 1))
    else:
        halves = (box(x0 - 1, z0 - 1, origin.x, z1 + 1), box(origin.x, z0 - 1, x1 + 1, z1 + 1))
    out = []
    for half in halves:
        for part in _polys(local.intersection(half)):
            if part.area > 0.01:
                out += _split(affinity.rotate(part, angle, origin=origin, use_radians=True), angle)
    return out


def _violation(pts):
    """返回第一处不满足游戏最小距离的节点下标组，合格返回 None。"""
    n = len(pts)
    for i in range(n):
        if math.dist(pts[i], pts[(i + 1) % n]) < MIN_EDGE:
            return (i, (i + 1) % n)
    for i in range(n):
        for j in range(n):
            if i in (j, (j + 1) % n):
                continue
            (px, pz), (ax, az), (bx, bz) = pts[i], pts[j], pts[(j + 1) % n]
            vx, vz = bx - ax, bz - az
            t = max(0.0, min(1.0, ((px - ax) * vx + (pz - az) * vz) / (vx * vx + vz * vz)))
            if math.hypot(px - ax - t * vx, pz - az - t * vz) < MIN_EDGE:
                return (i, j, (j + 1) % n)
    return None


def _cross(a, b, c, d):
    """直线 ab 与 cd 的交点，离短边超过 1 m 的不要。"""
    ux, uz, vx, vz = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    den = ux * vz - uz * vx
    if abs(den) < 1e-9:
        return None
    t = ((c[0] - a[0]) * vz - (c[1] - a[1]) * vx) / den
    p = (round(a[0] + t * ux, 2), round(a[1] + t * uz, 2))
    return p if math.dist(p, b) <= 1.0 and math.dist(p, c) <= 1.0 else None


def _clean(piece, taken, allowed):
    """消掉短边和细尖；不许压到已铺的块或出可铺范围。修不好返回 None。"""
    shell = piece.simplify(0.04)
    pts = []
    for x, z in list(shell.exterior.coords)[:-1]:
        p = (round(x, 2), round(z, 2))
        if not pts or math.dist(p, pts[-1]) > 0.015:
            pts.append(p)
    core = taken.buffer(-0.025)  # 共边取整后有厘米级交叠，只拦压进去的
    limit = allowed.buffer(0.03)

    def score(points):
        """与原块的差异面积；不合法返回 None。"""
        if len(points) < 3:
            return None
        q = Polygon(points)
        if not q.is_valid or q.intersection(core).area > 0.01 or q.difference(limit).area > 0.02:
            return None
        return q.symmetric_difference(piece).area

    while len(pts) >= 3:
        bad = _violation(pts)
        if bad is None:
            break
        tries = [pts[:i] + pts[i + 1:] for i in bad]
        if len(bad) == 2:  # 短边并到中点，长边只偏一点
            i, j = bad
            mid = (round((pts[i][0] + pts[j][0]) / 2, 2), round((pts[i][1] + pts[j][1]) / 2, 2))
            tries.append([mid if k == i else p for k, p in enumerate(pts) if k != j])
            cross = _cross(pts[i - 1], pts[i], pts[j], pts[(j + 1) % len(pts)])
            if cross:  # 延长两侧长边相交，长边原样不动
                tries.append([cross if k == i else p for k, p in enumerate(pts) if k != j])
        scored = [(v, t) for t in tries if (v := score(t)) is not None]
        if not scored:
            return None
        pts = min(scored, key=lambda item: item[0])[1]
    off = score(pts)
    if off is None or off > max(1.5, 0.08 * piece.area):
        return None
    q = Polygon(pts)
    if q.area < MIN_AREA or 2 * q.area / q.length < 0.6:
        return None
    return pts


# ---------------------------------------------------------------- 布局状态

class _Site:
    def __init__(self, area, obstacles, palette, scale):
        self.area, self.options = area, dict(area.get("options") or {})
        self.poly = Polygon([(float(x), float(z)) for x, z in area["polygon"]])
        if not self.poly.is_valid or self.poly.area < 1:
            raise ValueError("polygon 自交、重复或面积过小")
        self.u, self.length, self.width = _main_axis(self.poly)
        self.angle = math.atan2(self.u[1], self.u[0])
        self.scale = scale * float(self.options.get("spacing") or 1.0)
        self.palette = dict(PALETTES[palette][1])
        self.palette.update({k: v for k, v in self.options.items() if k in self.palette and v})
        keep = []
        for item in area.get("keep_out") or []:
            if "circle" in item:
                x, z, r = item["circle"]
                keep.append(Point(x, z).buffer(r, 8))
            else:
                keep.append(Polygon(item["polygon"]).buffer(0))
        self.keep = unary_union(keep)
        obstacles = obstacles or {}
        blocks = [Point(t["x"], t["z"]).buffer(float(t.get("radius") or 0.5), 8) for t in obstacles.get("trees") or []]
        for p in obstacles.get("props") or []:
            size = p.get("size")
            w, d = (size[0], size[2]) if size else ASSETS.get(p.get("prefab"), (1.0, 1.0))[:2]
            blocks.append(footprint(p["x"], p["z"], p.get("rotation") or 0, w, d))
        old = unary_union([Polygon(s["nodes"]).buffer(0) for s in obstacles.get("surfaces") or []
                           if len(s.get("nodes") or []) >= 3])
        self.blocks = blocks
        self.paved_allowed = self.poly.difference(unary_union([self.keep, old.buffer(0.05)]))
        self.taken = Polygon()
        self.props, self.surfaces, self.notes, self.shapes = [], [], [], []
        self.lost_paving = 0.0

    def option(self, key):
        defaults = {**STYLES[self.area["style"]][3], **_COMMON}
        value = self.options.get(key)
        return defaults[key][0] if value is None else value

    def name(self, key, default):
        name = self.options.get(key)
        if not name:
            pool = next((v for v in VARIANTS if default in v), (default,))
            name = pool[(pool.index(default) + int(self.area.get("seed") or 1) - 1) % len(pool)]
        if name not in ASSETS:
            raise ValueError(f"{key}: 名单里没有 {name!r}，可用 {', '.join(ASSETS)}")
        return name

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def fit(self, name, x, z, rotation, avoid=None):
        shape = footprint(x, z, rotation, *ASSETS[name][:2])
        if not self.poly.buffer(-0.05).contains(shape):
            return None
        if not self.keep.is_empty and shape.distance(self.keep) < GAP:
            return None
        if avoid is not None and not avoid.is_empty and shape.intersects(avoid):
            return None
        if any(shape.distance(b) < GAP for b in self.blocks + self.shapes):
            return None
        return shape

    def add(self, name, x, z, rotation, shape):
        self.shapes.append(shape)
        self.props.append({"op": f"p{len(self.props)}", "prefab": name, "x": round(x, 3), "z": round(z, 3),
                           "rotation": round(rotation % 360, 1) % 360})

    def put(self, name, x, z, rotation=0.0, avoid=None):
        shape = self.fit(name, x, z, rotation, avoid)
        if shape is None:
            return False
        self.add(name, x, z, rotation, shape)
        return True

    def pave(self, region, prefab):
        region = region.intersection(self.paved_allowed).difference(self.taken)
        if region.is_empty:
            return
        opened = region.buffer(-0.3, join_style=2, mitre_limit=2).buffer(0.3, join_style=2, mitre_limit=2)
        for poly in _polys(opened.intersection(region)):
            for piece in _split(poly, self.angle):
                self._lay(piece, prefab, 3)

    def _lay(self, piece, prefab, depth):
        pts = _clean(piece, self.taken, self.paved_allowed)
        if pts is not None:
            self.taken = self.taken.union(Polygon(pts))
            self.surfaces.append({"op": f"s{len(self.surfaces)}", "prefab": prefab, "nodes": [list(p) for p in pts]})
            return
        if depth and piece.area > 4 * MIN_AREA:
            local = affinity.rotate(piece, -self.angle, origin=(0, 0), use_radians=True)
            x0, z0, x1, z1 = local.bounds
            mx, mz = (x0 + x1) / 2, (z0 + z1) / 2
            halves = ((box(x0, z0, mx, z1), box(mx, z0, x1, z1)) if x1 - x0 >= z1 - z0
                      else (box(x0, z0, x1, mz), box(x0, mz, x1, z1)))
            for half in halves:
                for part in _polys(local.intersection(half)):
                    self._lay(affinity.rotate(part, self.angle, origin=(0, 0), use_radians=True), prefab, depth - 1)
        elif piece.area >= MIN_AREA:
            self.lost_paving += piece.area

    def center(self):
        """focus 在地内且不贴边时用它；否则取形心或最宽处。返回中心和到边距离。"""
        best = polylabel(self.poly, 0.2)
        reach = self.poly.exterior.distance(best)
        focus = self.area.get("focus")
        for cand, need in ((Point(focus) if focus else None, 0.45), (self.poly.centroid, 0.8)):
            if cand is not None and self.poly.contains(cand) and self.poly.exterior.distance(cand) >= need * reach:
                return (cand.x, cand.y), self.poly.exterior.distance(cand)
        return (best.x, best.y), reach

    def gate(self, point):
        """入口吸到边上，返回边上的点和向内法向。"""
        p = Point(point)
        edge = min(_edges(self.poly), key=lambda e: LineString(
            [e[0], (e[0][0] + e[1][0] * e[2], e[0][1] + e[1][1] * e[2])]).distance(p))
        (ax, az), (ux, uz), length, n = edge
        t = max(0.0, min(length, (point[0] - ax) * ux + (point[1] - az) * uz))
        return (ax + ux * t, az + uz * t), n

    def along(self, start, u, length, normal, offset, step, margin):
        """沿一条边等分取点（离边 offset），两端留 margin。"""
        usable = length - 2 * margin
        if usable < 0:
            return
        count = int(usable // step) + 1
        first = margin + (usable - (count - 1) * step) / 2
        for i in range(count):
            t = first + i * step
            yield (start[0] + u[0] * t + normal[0] * offset, start[1] + u[1] * t + normal[1] * offset), i

    def hedge_line(self, start, u, length, normal, offset, avoid=None, margin=0.9):
        name = self.name("hedge_piece", "HedgePieceLow01")
        piece = ASSETS[name][1]
        count = int((length - 2 * margin + 0.35) // (piece + 0.35))
        if count < 1:
            return []
        pad = (length - count * piece - (count - 1) * 0.35) / 2
        out = []
        for i in range(count):
            t = pad + piece / 2 + i * (piece + 0.35)
            x = start[0] + u[0] * t + normal[0] * offset
            z = start[1] + u[1] * t + normal[1] * offset
            if self.put(name, x, z, _yaw(*u), avoid):
                out.append((x, z))
        return out


# ---------------------------------------------------------------- 风格

def _route(site, start, goal, half):
    """入口到中心的步道中线；直线出地时绕内凹角。"""
    inner = site.poly.buffer(-min(half + 0.2, 1.6), join_style=2)
    field = site.poly.difference(site.keep)
    clear = inner.difference(site.keep.buffer(half))
    nodes = [start, goal]
    for p in _polys(clear):
        for ring in [p.exterior, *p.interiors]:
            nodes += [tuple(c) for c in list(ring.simplify(0.3).coords)[:-1]]
    allowed = clear.union(Point(start).buffer(half + 0.6)).buffer(0.05)
    dist, prev, queue = {0: 0.0}, {}, [(0.0, 0)]
    while queue:
        d, i = heappop(queue)
        if i == 1:
            break
        if d > dist[i]:
            continue
        for j, node in enumerate(nodes):
            nd = d + math.dist(nodes[i], node)
            if j != i and nd < dist.get(j, math.inf) and allowed.contains(LineString([nodes[i], node])):
                dist[j], prev[j] = nd, i
                heappush(queue, (nd, j))
    if 1 not in prev:
        return [start, goal] if field.contains(LineString([start, goal])) else None
    chain = [1]
    while chain[-1] != 0:
        chain.append(prev[chain[-1]])
    return [nodes[i] for i in reversed(chain)]


def _walk_line(edge, line):
    """步道中线：直达时从边上一笔拉到中心，不在入口处折一下（折点会削出缝）。"""
    if len(line) == 2:
        dx, dz = _unit(line[1][0] - edge[0], line[1][1] - edge[1])
        return [(edge[0] - dx * 0.8, edge[1] - dz * 0.8), line[1]]
    dx, dz = _unit(line[0][0] - edge[0], line[0][1] - edge[1])
    return [(edge[0] - dx * 0.8, edge[1] - dz * 0.8), *line]


def _default_gates(site, center, half):
    u = site.u
    v = (-u[1], u[0])
    dirs = [u, (-u[0], -u[1]), v, (-v[0], -v[1])]
    hits = []
    for d in dirs[:2] if site.width < 14 else dirs:
        ray = LineString([center, (center[0] + d[0] * 2000, center[1] + d[1] * 2000)])
        inside = ray.intersection(site.poly)
        parts = [inside] if inside.geom_type == "LineString" else list(getattr(inside, "geoms", []))
        for part in parts:
            if part.geom_type == "LineString" and part.distance(Point(center)) < 0.05:
                hits.append(max(part.coords, key=lambda c: math.dist(c, center)))
                break
    return [h for h in hits if math.dist(h, center) > half + 2]


def _ring_benches(site, bench, center, seat, angles, half):
    """长椅围中心一圈、面向中心，让开各条步道的方向角。"""
    ordered = sorted(angles)
    gaps = ([(a, (ordered[(i + 1) % len(ordered)] - a) % (2 * math.pi) or 2 * math.pi) for i, a in enumerate(ordered)]
            or [(0.0, 2 * math.pi)])
    for start, span in gaps:
        blocked = math.asin(min(0.95, (half + 1.15) / max(seat, half + 1.2))) if ordered else 0.0
        free = span - 2 * blocked
        if free < 0:
            continue
        count = max(0, min(3, int(free * seat // (3.2 * site.scale)) + 1))
        for i in range(count):
            a = start + span / 2 + (i - (count - 1) / 2) * min(3.2 * site.scale / seat, free / max(1, count - 1))
            x, z = center[0] + seat * math.sin(a), center[1] + seat * math.cos(a)
            site.put(bench, x, z, _yaw(center[0] - x, center[1] - z))


def _center_object(site, center, room, kind, facing):
    """按可用半径挑中心物，返回名字；放不下逐级减配。"""
    ladder = {"fountain": [site.name("fountain_piece", "LargeFountain01"), "SmallFountain01", "SmallFountain02"],
              "gazebo": ["Gazebo01", "PergolaSmall01"], "statue": ["BicycleStatue01"], "flowerbed": []}
    if site.options.get("fountain_piece") and kind == "fountain":
        ladder["fountain"] = [site.options["fountain_piece"]]
    if kind == "none":
        return None
    if kind not in ladder:
        raise ValueError(f"center 只能是 {' / '.join(ladder)} / none")
    bed = site.name("flowerbed", "Flowerbed01")
    for i, name in enumerate(ladder[kind] + [bed, "FlowerPot01"]):
        if radius(name) <= room and site.put(name, center[0], center[1], facing):
            if i and kind != "flowerbed":
                site.note(f"地块小或中心受挡，中心物改用 {name}")
            return name
    site.note("中心放不下中心物")
    return None


def _garden(site):
    center, reach = site.center()
    width = float(site.option("path_width"))
    if reach < 6:
        width = min(width, max(1.4, reach * 0.5))
    half = width / 2
    r = float(site.option("plaza_radius") or max(2.6, min(8.5, reach * 0.46)))
    r = min(r, reach - 0.8)
    plaza = r >= 2.6
    if not plaza:
        site.note("地块太小，不做中心广场，只留步道和少量小品")
        r = half
    given = site.area.get("entrances") or []
    points = given or _default_gates(site, center, r)
    routes = []
    for point in points:
        edge, n = site.gate(point)
        start = (edge[0] + n[0] * (half + 0.3), edge[1] + n[1] * (half + 0.3))
        line = _route(site, start, center, half)
        if line is None:
            site.note(f"入口 {list(point)} 到中心走不通，未铺步道")
            continue
        routes.append((edge, n, _walk_line(edge, line)))
    walks = unary_union([LineString(line).buffer(half, cap_style=2, join_style=2) for _, _, line in routes])
    disc = _disc(center, r) if plaza else Polygon()
    band = min(0.9, r * 0.22)
    if plaza:
        site.pave(_disc(center, r - band) if r > 3.5 else disc, site.palette["focal"])
        if r > 3.5:
            site.pave(disc.difference(_disc(center, r - band)), site.palette["band"])
    site.pave(walks.difference(disc), site.palette["path"])

    angles = []
    for _, _, line in routes:
        far = next((p for p in reversed(line[:-1]) if math.dist(p, center) >= r), line[0])
        angles.append(math.atan2(far[0] - center[0], far[1] - center[1]) % (2 * math.pi))
    angles.sort()
    gaps = ([(a, (angles[(i + 1) % len(angles)] - a) % (2 * math.pi) or 2 * math.pi) for i, a in enumerate(angles)]
            or [(0.0, 2 * math.pi)])

    def polar(a, d):
        return center[0] + d * math.sin(a), center[1] + d * math.cos(a)

    bench = site.name("bench", "GardenBench01")
    seat_r = r - band - ASSETS[bench][1] / 2 - 0.1
    centre_kind = site.option("center")
    thing = _center_object(site, center, max(seat_r - 1.4, min(0.56, seat_r - 0.8)) if plaza else reach - 0.6,
                           centre_kind,
                           math.degrees(angles[0]) if angles else 0.0) if plaza or centre_kind != "none" else None
    inner_r = radius(thing) if thing else 0.0

    if plaza and site.option("benches"):
        _ring_benches(site, bench, center, seat_r, angles, half)
    if site.option("lamps"):
        tall = site.name("lamp", "EU_LightpolePark01")
        if plaza and r >= 4:
            for a in angles:
                off = math.asin(min(0.9, (half + 0.55) / (r + 0.55)))
                for sign in (-1, 1):
                    site.put(tall, *polar(a + sign * off, r + 0.55), avoid=walks)
        low = site.name("low_lamp", "GardenLight02")
        step = 4.2 * site.scale
        for _, _, line in routes:
            path = LineString(line)
            d, side = 3.4, 1
            while d < path.length - r - 0.8:
                p, q = path.interpolate(d), path.interpolate(d + 0.2)
                tx, tz = _unit(q.x - p.x, q.y - p.y)
                for s in (side, -side):
                    if site.put(low, p.x - tz * s * (half + 0.45), p.y + tx * s * (half + 0.45),
                                _yaw(tz * s, -tx * s), avoid=walks):
                        break
                side, d = -side, d + step
    pot = site.name("pot", "FlowerPot01")
    for edge, n, _ in routes:
        t = (-n[1], n[0])
        base = (edge[0] + n[0] * 1.5, edge[1] + n[1] * 1.5)
        for s in (-1, 1):
            site.put(pot, base[0] + t[0] * s * (half + 0.9), base[1] + t[1] * s * (half + 0.9), avoid=walks)
        site.put("Trashbin01", base[0] + t[0] * (half + 2.2), base[1] + t[1] * (half + 2.2), _yaw(*n), avoid=walks)

    if plaza:
        bed = site.name("flowerbed", "Flowerbed01")
        bush = site.name("bush", "FlowerBushCity01")
        for start, span in gaps:
            mid = start + span / 2
            d = r + radius(bed) + 0.6
            if not site.put(bed, *polar(mid, d), math.degrees(mid), avoid=walks.union(disc)):
                continue
            for sign in (-1, 1):
                off = (radius(bed) + radius(bush) + 0.5) / d
                site.put(bush, *polar(mid + sign * off, d - 0.2), avoid=walks.union(disc))
    elif site.option("benches"):
        for edge, n, line in routes[:2]:
            path = LineString(line)
            p, q = path.interpolate(path.length * 0.6), path.interpolate(path.length * 0.6 + 0.2)
            tx, tz = _unit(q.x - p.x, q.y - p.y)
            for s in (1, -1):
                x, z = p.x - tz * s * (half + 0.7), p.y + tx * s * (half + 0.7)
                if site.put(bench, x, z, _yaw(p.x - x, p.y - z), avoid=walks):
                    break
    if site.option("hedge"):
        keep_open = unary_union([walks, disc] + [Point(e).buffer(half + 1.7) for e, _, _ in routes])
        for start, u, length, n in _edges(site.poly):
            site.hedge_line(start, u, length, n, 0.75, avoid=keep_open, margin=1.4)
        bush = site.name("bush", "FlowerBushCity01")
        for start, u, _, n in _edges(site.poly):
            site.put(bush, start[0] + (u[0] + n[0]) * 1.15, start[1] + (u[1] + n[1]) * 1.15, avoid=keep_open)


def _forecourt(site):
    focus, gates = site.area.get("focus"), site.area.get("entrances") or []
    center = site.poly.centroid
    if focus and gates:
        d = _unit(focus[0] - gates[0][0], focus[1] - gates[0][1])
        origin = gates[0]
    elif focus or gates:
        p = focus or gates[0]
        d = _unit(p[0] - center.x, p[1] - center.y)
        d, origin = (d if focus else (-d[0], -d[1])), (center.x, center.y)
    else:
        d, origin = (-site.u[1], site.u[0]), (center.x, center.y)
        site.note("没给 focus（宅门）和 entrances（院门），中轴取地块短边方向")
    # 轴垂直于最近的地块边，避免中轴和院墙差几度
    for a in (site.u, (-site.u[1], site.u[0])):
        dot = d[0] * a[0] + d[1] * a[1]
        if abs(dot) > math.cos(math.radians(12)):
            d = a if dot > 0 else (-a[0], -a[1])
    side = (d[1], -d[0])
    site.angle = math.atan2(side[1], side[0])

    def world(s, t):
        return origin[0] + side[0] * s + d[0] * t, origin[1] + side[1] * s + d[1] * t

    def local(g):
        return affinity.affine_transform(g, [side[0], side[1], d[0], d[1],
                                             -(side[0] * origin[0] + side[1] * origin[1]),
                                             -(d[0] * origin[0] + d[1] * origin[1])])

    def back(g):
        return affinity.affine_transform(g, [side[0], d[0], side[1], d[1], origin[0], origin[1]])

    shape = local(site.poly)
    mirrored = affinity.scale(shape, xfact=-1, origin=(0, 0))
    both = shape.intersection(mirrored)
    axis = both.intersection(LineString([(0, -2000), (0, 2000)]))
    if both.area < 0.25 * shape.area or axis.is_empty:
        site.note("地块相对中轴很不对称，小品按能对上的部分布置")
    t0, t1 = (axis.bounds[1], axis.bounds[3]) if not axis.is_empty else (shape.bounds[1], shape.bounds[3])
    half_w = both.bounds[2] if not both.is_empty else shape.bounds[2]
    bw = float(site.option("band_width"))
    ww = min(float(site.option("walk_width")), max(1.4, half_w * 0.5))
    interior = site.poly.buffer(-bw, join_style=2)
    inner = local(interior).intersection(affinity.scale(local(interior), xfact=-1, origin=(0, 0)))

    mid = (t0 + t1) / 2
    fountain, rf = None, 0.0
    if site.option("fountain"):
        room = min(half_w - bw - 2.6, (t1 - t0) / 2 - bw - 2.6)
        preferred = site.options.get("fountain_piece")
        for name in [preferred] if preferred else ["LargeFountain01", "SmallFountain01", "SmallFountain02"]:
            name = site.name("fountain_piece", name) if preferred else name
            fits = radius(name) <= room and (preferred or radius(name) + 2.0 <= 0.24 * min(2 * half_w, t1 - t0))
            if fits and site.put(name, *world(0, mid), _yaw(-d[0], -d[1])):
                fountain, rf = name, radius(name) + 2.0
                break
        if not fountain:
            site.note("前庭放不下喷泉，已省去")
    disc = _disc(world(0, mid), rf) if fountain else Polygon()
    walk = back(box(-ww / 2, t0 - 1, ww / 2, t1 + 1))

    panels = []
    if site.option("lawn"):
        spans = ([(t0 + bw + 1.6, mid - 1.0), (mid + 1.0, t1 - bw - 1.6)] if fountain
                 else [(t0 + bw + 1.6, t1 - bw - 1.6)])
        for a, b in spans:
            region = box(ww / 2 + 1.5, a, half_w - bw - 1.2, b) if half_w - bw - 1.2 > ww / 2 + 1.5 and b > a else None
            if region is None:
                continue
            region = region.intersection(inner.buffer(-0.5, join_style=2))
            if fountain:
                region = region.difference(local(_disc(world(0, mid), rf + 1.3)))
            for part in _polys(region):
                x0, z0, x1, z1 = part.bounds
                if x0 >= 0 and x1 - x0 >= 2.8 and z1 - z0 >= 3.5 and part.area >= 12:
                    panels.append(part)
        if not panels:
            site.note("前庭偏窄，不留草坪花圃")
    lawns = unary_union([back(p) for p in panels] +
                        [back(affinity.scale(p, xfact=-1, origin=(0, 0))) for p in panels])

    if fountain:
        site.pave(_disc(world(0, mid), rf - 0.8), site.palette["focal"])
        site.pave(disc.difference(_disc(world(0, mid), rf - 0.8)), site.palette["inlay"])
    site.pave(walk.difference(disc), site.palette["path"])
    site.pave(site.poly.difference(interior).difference(walk), site.palette["band"])
    site.pave(interior.difference(unary_union([walk, disc, lawns])), site.palette["field"])

    def pair(name, s, t, facing=(0.0, -1.0), avoid=None):
        """左右成对，两侧都放得下才放。facing 用局部 (s, t)。"""
        ends = []
        for sign in (1, -1):
            x, z = world(sign * s, t)
            rot = _yaw(side[0] * sign * facing[0] + d[0] * facing[1], side[1] * sign * facing[0] + d[1] * facing[1])
            fitted = site.fit(name, x, z, rot, avoid)
            if fitted is None:
                return False
            ends.append((x, z, rot, fitted))
        if ends[0][3].distance(ends[1][3]) < GAP:
            return False
        for x, z, rot, fitted in ends:
            site.add(name, x, z, rot, fitted)
        return True

    bench = site.name("bench", "GardenBench01")
    if fountain:
        pair(bench, rf - 0.8 - ASSETS[bench][1] / 2 - 0.15, mid, facing=(-1, 0))
    pot = site.name("pot", "FlowerPot01")
    for t in (t0 + bw + 0.8, t1 - bw - 0.8):
        pair(pot, ww / 2 + 0.9, t)
    lamp = site.name("lamp", "EU_LightpolePark01")
    step = 6.0 * site.scale
    count = max(0, int((t1 - t0 - 2 * bw - 5) // step) + 1)
    for i in range(count):
        t = mid + (i - (count - 1) / 2) * step
        if not fountain or abs(t - mid) > rf + 0.6:
            pair(lamp, ww / 2 + 0.55, t, avoid=walk)
    if fountain:
        pair(lamp, rf * 0.75 + 0.5, mid - rf * 0.75 - 0.3, avoid=disc)
        pair(lamp, rf * 0.75 + 0.5, mid + rf * 0.75 + 0.3, avoid=disc)

    hedge = site.name("hedge_piece", "HedgePieceLow01")
    piece = ASSETS[hedge][1]
    for part in panels:
        x0, z0, x1, z1 = part.bounds
        if site.option("hedge"):
            room = part.buffer(0.05)
            for start, u, length, n in _edges(part):
                fits = int((length - 0.4 + 0.35) // (piece + 0.35))
                for i in range(max(0, fits)):
                    t = (i - (fits - 1) / 2) * (piece + 0.35) + length / 2
                    s = start[0] + u[0] * t + n[0] * 0.62
                    q = start[1] + u[1] * t + n[1] * 0.62
                    if room.contains(footprint(s, q, _yaw(*u), ASSETS[hedge][0], piece)):
                        pair(hedge, s, q, facing=u)
        bed = site.name("flowerbed", "Flowerbed01")
        cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
        if not part.contains(Point(cx, cz).buffer(1.3)):
            best = polylabel(part, 0.2)
            cx, cz = best.x, best.y
        placed = []
        count = max(1, int((z1 - z0 - 3) // (4.5 * site.scale)) + 1)
        for i in range(count):
            z = cz + (i - (count - 1) / 2) * 4.5 * site.scale
            if part.contains(footprint(cx, z, 0, *ASSETS[bed][:2])) and pair(bed, cx, z):
                placed.append(z)
        if not placed:
            pair(site.name("bush", "FlowerBushCity01"), cx, cz)
    if not panels:
        # 没有草坪时沿两侧边摆盆栽
        span = t1 - t0 - 2 * bw - 5
        count = max(0, int(span // (4.0 * site.scale)) + 1)
        for i in range(count):
            pair(pot, half_w - bw - 0.9, mid + (i - (count - 1) / 2) * 4.0 * site.scale, avoid=walk)


def _sea_chains(site):
    """临水边：外法向朝向海的边，连成折线。"""
    line = site.option("sea_line")
    if line:
        return [[tuple(map(float, p)) for p in line]]
    c = site.poly.centroid
    focus = site.area.get("focus")
    if focus:
        d = _unit(focus[0] - c.x, focus[1] - c.y)
    else:
        d = (-site.u[1], site.u[0])
        site.note("没给 focus（海上一点），临水侧是猜的，请核对长椅朝向")
    segments = []
    for (ax, az), u, length, n in _edges(site.poly):
        if -(n[0] * d[0] + n[1] * d[1]) > 0.5:
            segments.append(((ax, az), (ax + u[0] * length, az + u[1] * length)))
    if not segments:
        raise ValueError("找不到朝向 focus 的临水边；改 focus 或用 options.sea_line 指定")
    merged = linemerge(MultiLineString(segments))
    parts = [merged] if merged.geom_type == "LineString" else list(merged.geoms)
    return [list(p.coords) for p in parts]


def _promenade(site):
    chains = _sea_chains(site)
    sea = MultiLineString(chains)
    depth = site.poly.area / max(sea.length, 1.0)
    bw = min(float(site.option("band_width")), max(0.6, depth * 0.18))
    strip = min(2.6, max(0.0, depth - bw - 2.0))

    def longer(chain):
        """两端沿原方向延长，斜边处的带子才能铺到头。"""
        out = list(chain)
        for end, prior in ((0, 1), (-1, -2)):
            ux, uz = _unit(out[end][0] - out[prior][0], out[end][1] - out[prior][1])
            out[end] = (out[end][0] + ux * (bw + strip), out[end][1] + uz * (bw + strip))
        return out

    reach = MultiLineString([longer(c) for c in chains])

    def near(line, dist):
        return line.buffer(dist, cap_style=2, join_style=2, mitre_limit=3)

    # 折角处平头缓冲会缺角，补一小块圆
    joints = unary_union([Point(p).buffer(bw, 2) for c in chains for p in c])
    edge_band = near(reach, bw).union(joints)
    site.pave(edge_band, site.palette["band"])
    if strip >= 1.2:
        site.pave(near(reach, bw + strip).difference(edge_band), site.palette["inlay" if depth >= 12 else "focal"])
    land = site.poly.exterior.difference(sea.buffer(0.1))
    if depth >= 7 and not land.is_empty:
        site.pave(near(land, 0.9), site.palette["band"])
    site.pave(site.poly, site.palette["field"])

    bench, lamp = site.name("bench", "GardenBench01"), site.name("lamp", "EU_LightpolePark01")
    planter = site.name("pot", "PlantPot01")
    offset = bw + ASSETS[bench][1] / 2 + (0.35 if strip >= 1.2 else 0.0)
    offset = min(offset, depth - ASSETS[bench][1] / 2 - 0.2)
    seats = depth - offset - ASSETS[bench][1] / 2 >= 1.2
    if not seats:
        site.note("步道太窄，不放长椅，只放灯")
    step = 3.6 * site.scale
    ccw = site.poly.exterior.is_ccw
    for chain in chains:
        line = LineString(chain)
        count = max(1, int((line.length - 2.4) // step) + 1)
        first = (line.length - (count - 1) * step) / 2
        for i in range(count):
            t = first + i * step
            p, a, b = line.interpolate(t), line.interpolate(max(0, t - 0.5)), line.interpolate(min(line.length, t + 0.5))
            tx, tz = _unit(b.x - a.x, b.y - a.y)
            n = (-tz, tx) if ccw else (tz, -tx)
            if not site.poly.contains(Point(p.x + n[0] * 0.3, p.y + n[1] * 0.3)):
                n = (-n[0], -n[1])
            kind = i % 4
            if kind == 0:
                site.put(lamp, p.x + n[0] * offset, p.y + n[1] * offset)
            elif kind == 2:
                if site.option("planters"):
                    site.put(planter, p.x + n[0] * offset, p.y + n[1] * offset, _yaw(-n[0], -n[1]))
            elif seats:
                site.put(bench, p.x + n[0] * offset, p.y + n[1] * offset, _yaw(-n[0], -n[1]))
    if depth >= 7:
        bed = site.name("flowerbed", "GardenBed01WideLow")
        for start, u, length, n in _edges(site.poly):
            mid = Point(start[0] + u[0] * length / 2, start[1] + u[1] * length / 2)
            if sea.distance(mid) < 0.5 or length < 12:
                continue
            for (x, z), i in site.along(start, u, length, n, 0.9 + ASSETS[bed][0] / 2 + 0.2, 9 * site.scale, 4):
                if sea.distance(Point(x, z)) < bw + strip + 1.5:
                    continue
                if i % 3 == 1 and site.put("Trashbin01", x, z, _yaw(*n)):
                    continue
                if site.option("planters"):
                    site.put(bed, x, z, _yaw(*n))


def _plaza(site):
    center, reach = site.center()
    bw = min(float(site.option("band_width")), max(0.7, reach * 0.16))
    interior = site.poly.buffer(-bw, join_style=2)
    kind = site.option("center")
    room = max(0.0, min(reach * 0.42, reach - bw - 3.0))
    facing = _yaw(site.u[1], -site.u[0])
    thing = _center_object(site, center, room if room >= 0.6 else min(reach - bw - 0.6, 1.4), kind, facing)
    # 中心物的包围盒是方的，圈太小时斜向长椅会碰角
    rf = (min(max(radius(thing) + 2.8, radius(thing) * 1.42 + 2.4), reach - bw - 1.0) if thing
          else min(4.0, reach * 0.35))
    disc = _disc(center, rf) if rf >= 2.4 else Polygon()
    gates = site.area.get("entrances") or _default_gates(site, center, max(rf, 0))
    strips = []
    for point in gates:
        edge, n = site.gate(point)
        line = _route(site, (edge[0] + n[0] * 1.2, edge[1] + n[1] * 1.2), center, 1.0) if reach >= 5 else None
        if line:
            strips.append(LineString(_walk_line(edge, line)))
    axes = unary_union([s.buffer(1.0, cap_style=2, join_style=2) for s in strips])
    if not disc.is_empty:
        core = _disc(center, rf - 1.0)
        site.pave(core, site.palette["focal"])
        site.pave(disc.difference(core), site.palette["inlay"])
    site.pave(site.poly.difference(interior).difference(axes), site.palette["band"])
    site.pave(axes.difference(disc), site.palette["inlay"])
    site.pave(interior.difference(disc.union(axes)), site.palette["field"])

    lamp, pot = site.name("lamp", "EU_LightpolePark01"), site.name("pot", "FlowerPot01")
    mouths = unary_union([Point(site.gate(p)[0]).buffer(2.6) for p in gates])
    edge_offset = max(0.4, bw / 2)
    for start, u, length, n in _edges(site.poly):
        for (x, z), _ in site.along(start, u, length, n, edge_offset, 11 * site.scale, 1.0):
            site.put(lamp, x, z, _yaw(*n), avoid=mouths)
    for start, u, length, n in _edges(site.poly):
        for (x, z), _ in site.along(start, u, length, n, bw + 0.9, 5.5 * site.scale, 3.0):
            site.put(pot, x, z, avoid=axes.union(disc).union(mouths))
    bench = site.name("bench", "GardenBench03")
    if site.option("benches") and not disc.is_empty:
        seat = rf - 1.0 - ASSETS[bench][1] / 2 - 0.1
        if thing is None or seat - ASSETS[bench][1] / 2 - radius(thing) >= 0.8:
            angles = []
            for line in strips:
                far = next((p for p in reversed(line.coords) if math.dist(p, center) >= rf), line.coords[0])
                angles.append(math.atan2(far[0] - center[0], far[1] - center[1]) % (2 * math.pi))
            _ring_benches(site, bench, center, seat, angles, 1.0)
    # 开阔处按约 30 m 一格布花坛加面向外的长椅
    local = affinity.rotate(site.poly, -site.angle, origin=(0, 0), use_radians=True)
    x0, z0, x1, z1 = local.bounds
    nu, nv = (max(2, round(span / (30 * site.scale))) for span in (x1 - x0, z1 - z0))
    u, v = site.u, (-site.u[1], site.u[0])
    if min((x1 - x0) / nu, (z1 - z0) / nv) >= 12:
        bed = site.name("flowerbed", "Flowerbed01")
        clear = axes.union(disc.buffer(1.5))
        for i in range(nu):
            for j in range(nv):
                a, b = x0 + (i + 0.5) * (x1 - x0) / nu, z0 + (j + 0.5) * (z1 - z0) / nv
                # 格心被步道或缺角占掉时就近挪一下
                for da, db in ((0, 0), (-4, 0), (4, 0), (0, -4), (0, 4)):
                    x, z = (a + da) * u[0] + (b + db) * v[0], (a + da) * u[1] + (b + db) * v[1]
                    if (site.poly.contains(Point(x, z).buffer(4.0))
                            and site.put(bed, x, z, _yaw(*u), avoid=clear)):
                        break
                else:
                    continue
                for sign, axis in ((1, u), (-1, u), (1, v), (-1, v)):
                    if site.option("benches"):
                        site.put(bench, x + sign * axis[0] * 2.6, z + sign * axis[1] * 2.6,
                                 _yaw(sign * axis[0], sign * axis[1]), avoid=clear)
    elif site.option("benches") and disc.is_empty:
        for start, uu, length, n in _edges(site.poly):
            for (x, z), _ in site.along(start, uu, length, n, bw + 0.8, 7 * site.scale, 3.0):
                site.put(bench, x, z, _yaw(*n), avoid=axes)


_MAKERS = {"garden": _garden, "forecourt": _forecourt, "promenade": _promenade, "plaza": _plaza}


def layout(area: dict, obstacles: dict | None = None) -> dict:
    """区域文件 → 装饰清单。obstacles 用 /city/decor 的形状：trees/props/surfaces。"""
    if not re.fullmatch(r"[a-z0-9-]{3,48}", str(area.get("id") or "")):
        raise ValueError("id 须为 3–48 位小写字母、数字或连字符")
    style = area.get("style")
    if style not in STYLES:
        raise ValueError(f"style 只能是 {' / '.join(STYLES)}")
    palette = area.get("palette") or STYLES[style][2]
    if palette not in PALETTES:
        raise ValueError(f"palette 只能是 {' / '.join(PALETTES)}")
    known = {**STYLES[style][3], **_COMMON}
    unknown = sorted(set(area.get("options") or {}) - set(known))
    if unknown:
        raise ValueError(f"{style} 不认识的 options: {', '.join(unknown)}")
    for key in ("spacing", "path_width", "plaza_radius", "walk_width", "band_width"):
        value = (area.get("options") or {}).get(key)
        if value is not None and not float(value) > 0:
            raise ValueError(f"options.{key} 须大于 0")
    if len(area.get("polygon") or []) < 3:
        raise ValueError("polygon 至少 3 个点")

    scale = 1.0
    for _ in range(12):
        site = _Site(area, obstacles, palette, scale)
        _MAKERS[style](site)
        total = len(site.props) + len(site.surfaces)
        if total <= MAX_ITEMS:
            break
        scale *= max(1.25, total / MAX_ITEMS)
    else:
        site.props = site.props[:max(0, MAX_ITEMS - len(site.surfaces))]
        site.note("件数超过上限，尾部小品已舍去")
    if scale > 1:
        site.note(f"件数超过 {MAX_ITEMS}，间距放大到 {scale:.2f} 倍")
    if site.lost_paving > MIN_AREA:
        site.note(f"约 {site.lost_paving:.0f} 平方米的窄边角不够铺面最小尺寸，留空")
    return {"schema": 1, "id": area["id"], "approval": area.get("approval") or "", "style": style,
            "area": area, "props": site.props, "surfaces": site.surfaces, "notes": site.notes}


# ---------------------------------------------------------------- 平面图

_SURFACE_LOOK = {
    "Tiles Surface 01": ("#d9d6cf", "浅灰小方砖"), "Tiles Surface 02": ("#e6cfa4", "暖米色砖"),
    "Tiles Surface 03": ("#8f918f", "深灰方石板"), "Concrete Surface 01": ("#b9b9b4", "混凝土（深）"),
    "Concrete Surface 02": ("#cbc9c2", "浅色混凝土"), "Pavement Surface 01": ("#b4aea3", "人行铺装"),
    "Pavement Surface 02": ("#a9a398", "人行铺装二"), "Grass Surface 01": ("#a9cf8b", "草坪"),
    "Grass Surface 02": ("#bcd392", "草甸"), "Sand Surface 01": ("#ecdca8", "沙地"),
    "Sand Surface 02": ("#e2cd92", "沙地二"), "Park Stone Surface 01": ("#c9c0b1", "公园石铺"),
    "Park Stone Surface 02": ("#bdb3a3", "公园石铺二"), "Park Brick Surface 01": ("#c98a6b", "红砖铺地"),
    "Park Concrete Surface 01": ("#c4c1ba", "公园混凝土"), "Forestry Surface 01": ("#9a7b56", "花土"),
}
_PROP_NAMES = {"bench": "长椅", "lamp": "高灯（约 3 米）", "low_lamp": "庭院矮灯", "flowerbed": "花坛", "pot": "盆栽花箱",
               "bush": "花灌木", "hedge": "绿篱", "fountain": "喷泉", "gazebo": "凉亭 / 廊架", "statue": "雕塑",
               "bin": "垃圾桶", "bollard": "路桩", "parasol": "遮阳伞", "table": "桌椅", "other": "其他小品"}
_FONTS = ["Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "PingFang SC", "SimHei",
          "WenQuanYi Zen Hei", "Arial Unicode MS"]
_GRASS = "#b9d99a"


def _symbol(kind, x, z, rot, w, d):
    """返回画一件小品用的图元。"""
    from matplotlib import patches

    def rect(ww, dd, cx=x, cz=z, **kw):
        return patches.Polygon(list(footprint(cx, cz, rot, ww, dd).exterior.coords), closed=True, **kw)

    def dot(r, cx=x, cz=z, **kw):
        return patches.Circle((cx, cz), r, **kw)

    s, c = math.sin(math.radians(rot)), math.cos(math.radians(rot))
    if kind == "bench":  # 深色靠背在后，浅色坐面朝正面
        return [rect(w, max(d, 0.75), fc="#c98b4e", ec="#5a3314", lw=0.7),
                rect(w, 0.28, x - s * (max(d, 0.75) / 2 - 0.14), z - c * (max(d, 0.75) / 2 - 0.14), fc="#5a3314", ec="none")]
    if kind == "lamp":
        return [dot(0.9, fc="#ffe46b", ec="none", alpha=0.45), dot(0.38, fc="#ffc400", ec="#4a3b00", lw=0.9)]
    if kind == "low_lamp":
        return [dot(0.28, fc="#fff3b0", ec="#a07d00", lw=0.9)]
    if kind == "flowerbed":
        out = [rect(w, d, fc="#8a5a44", ec="#5b3526", lw=0.7)]
        for a, b in ((0, 0), (0.28, 0.28), (-0.28, 0.28), (0.28, -0.28), (-0.28, -0.28)):
            out.append(dot(min(w, d) * 0.17, x + a * w * c + b * d * s, z - a * w * s + b * d * c,
                           fc="#ee5d8f", ec="none"))
        return out
    if kind == "pot":
        return [dot(max(w, d) / 2, fc="#b5643c", ec="#6e3519", lw=0.6), dot(max(w, d) * 0.28, fc="#f27aa8", ec="none")]
    if kind == "bush":
        return [dot(max(w, d) / 2, fc="#5f9b4a", ec="#3c6a2e", lw=0.6), dot(max(w, d) * 0.18, fc="#f6a8c6", ec="none")]
    if kind == "hedge":
        return [rect(w, d, fc="#2f6b35", ec="#1c4521", lw=0.6)]
    if kind == "fountain":
        r = max(w, d) / 2
        return [dot(r, fc="#cfd8dc", ec="#546e7a", lw=1.0), dot(r * 0.78, fc="#49a8e0", ec="none"),
                dot(r * 0.42, fc="#9bd3f5", ec="none"), dot(r * 0.14, fc="white", ec="#1c6ea4", lw=0.6)]
    if kind == "gazebo":
        return [patches.RegularPolygon((x, z), 6, radius=max(w, d) / 2, fc="#b9774a", ec="#6b3e20", lw=1.2),
                patches.RegularPolygon((x, z), 6, radius=max(w, d) / 4, fc="#d79a6c", ec="#6b3e20", lw=0.7)]
    if kind == "statue":
        return [patches.RegularPolygon((x, z), 4, radius=max(w, 1.6) / 2, fc="#8e5bb5", ec="#4d2a6b", lw=1.0)]
    if kind == "bin":
        return [rect(max(w, 0.7), max(d, 0.7), fc="#6b7075", ec="#222222", lw=0.8)]
    if kind == "parasol":
        return [patches.RegularPolygon((x, z), 8, radius=max(w, d) / 2, fc="#f08a5d", ec="#8a3b16", alpha=0.85)]
    return [rect(max(w, 0.4), max(d, 0.4), fc="#444444", ec="none")]


def draw(doc: dict, path) -> None:
    """画给市长看的平面图（PNG）。"""
    import matplotlib
    from matplotlib import font_manager, patches
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.legend_handler import HandlerBase

    installed = set(font_manager.get_font_names())
    fonts = [f for f in _FONTS if f in installed] or ["sans-serif"]
    area = doc.get("area") or {}
    poly = area.get("polygon") or []
    points = list(poly) + [(p["x"], p["z"]) for p in doc.get("props") or []]
    points += [n for s in doc.get("surfaces") or [] for n in s["nodes"]]
    xs, zs = [p[0] for p in points], [p[1] for p in points]
    x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
    pad = max(3.0, 0.07 * max(x1 - x0, z1 - z0))
    wm, hm = x1 - x0 + 2 * pad, z1 - z0 + 2 * pad
    per_metre = min(9.0 / wm, 7.2 / hm)
    map_w, map_h = wm * per_metre, hm * per_metre
    used_surfaces, used_kinds = {}, {}
    for item in doc.get("surfaces") or []:
        color, label = _SURFACE_LOOK.get(item["prefab"], ("#d5c3e0", item["prefab"]))
        used_surfaces[label] = color
    for item in doc.get("props") or []:
        kind = ASSETS.get(item["prefab"], (1, 1, 1, "other"))[3]
        used_kinds[kind] = used_kinds.get(kind, 0) + 1
    entries = 1 + len(used_surfaces) + len(used_kinds) + bool(area.get("keep_out"))
    body = max(map_h, 0.31 * entries + 0.2)
    fig_w, fig_h = max(map_w, 5.5) + 3.4, body + 1.5

    class _Icon(HandlerBase):
        def __init__(self, kind):
            super().__init__()
            self.kind = kind

        def create_artists(self, legend, handle, xd, yd, width, height, fontsize, trans):
            cx, cy = width / 2 - xd, height / 2 - yd
            w, d = {"bench": (2.2, 0.9), "hedge": (2.6, 1.0), "flowerbed": (1.6, 1.6)}.get(self.kind, (1.8, 1.8))
            reach = {"lamp": 1.9, "low_lamp": 0.75}.get(self.kind, max(d, 1.8))
            scale = min(height * 1.35 / reach, width / max(w, 1.8) if self.kind != "low_lamp" else width)
            art = _symbol(self.kind, 0, 0, 0, w, d)
            from matplotlib.transforms import Affine2D
            for a in art:
                a.set_transform(a.get_patch_transform() + Affine2D().scale(scale).translate(cx, cy) + trans)
            return art

    with matplotlib.rc_context({"font.family": "sans-serif", "font.sans-serif": fonts, "axes.unicode_minus": False}):
        fig = Figure(figsize=(fig_w, fig_h), dpi=150, facecolor="white")
        FigureCanvasAgg(fig)
        ax = fig.add_axes([0.15 / fig_w, (fig_h - 0.95 - map_h) / fig_h, map_w / fig_w, map_h / fig_h])
        ax.set_xlim(x0 - pad, x1 + pad)
        ax.set_ylim(z0 - pad, z1 + pad)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_facecolor("#eeece6")
        if poly:
            ax.add_patch(patches.Polygon(poly, closed=True, fc=_GRASS, ec="#4c7a38", lw=1.6, zorder=1))
        for s in doc.get("surfaces") or []:
            color = _SURFACE_LOOK.get(s["prefab"], ("#d5c3e0",))[0]
            # 描同色边：为绕开洞切开的同一种铺面不显接缝
            ax.add_patch(patches.Polygon(s["nodes"], closed=True, fc=color, ec=color, lw=0.6, zorder=2))
        for item in area.get("keep_out") or []:
            style = dict(fc="none", ec="#c0392b", hatch="///", lw=0.9, zorder=3)
            if "circle" in item:
                x, z, r = item["circle"]
                ax.add_patch(patches.Circle((x, z), r, **style))
            else:
                ax.add_patch(patches.Polygon(item["polygon"], closed=True, **style))
        for p in doc.get("props") or []:
            w, d, _, kind, _ = ASSETS.get(p["prefab"], (1.0, 1.0, 1.0, "other", None))
            for art in _symbol(kind, p["x"], p["z"], p.get("rotation") or 0, w, d):
                art.set_zorder(5 if kind in ("lamp", "low_lamp") else 4)
                ax.add_patch(art)
        for e in area.get("entrances") or []:
            ax.plot(e[0], e[1], marker="o", ms=5, color="#c0392b", zorder=7)
            ax.annotate("入口", (e[0], e[1]), xytext=(0, 7), textcoords="offset points", ha="center", fontsize=9,
                        color="#9b1c0f", zorder=7, bbox=dict(fc="white", ec="none", alpha=0.85, pad=1))
        focus = area.get("focus")
        if focus and doc.get("style") in ("promenade", "forecourt"):
            label = "海" if doc["style"] == "promenade" else "宅门"
            fx = min(max(focus[0], x0 - pad * 0.5), x1 + pad * 0.5)
            fz = min(max(focus[1], z0 - pad * 0.5), z1 + pad * 0.5)
            ax.text(fx, fz, label, ha="center", va="center", fontsize=13, color="white", zorder=8,
                    bbox=dict(boxstyle="round", fc="#1f78b4" if label == "海" else "#7a4b2a", ec="none"))
        bar = next((b for b in (50, 20, 10, 5, 2) if b <= wm * 0.3), 1)
        bx, bz = x1 + pad - 0.25 / per_metre - bar, z0 - pad + 0.2 / per_metre
        ax.plot([bx, bx + bar], [bz, bz], color="black", lw=2.5, zorder=9, solid_capstyle="butt")
        for x in (bx, bx + bar):
            ax.plot([x, x], [bz - 0.06 / per_metre, bz + 0.06 / per_metre], color="black", lw=1.5, zorder=9)
        ax.text(bx + bar / 2, bz + 0.08 / per_metre, f"{bar} 米", ha="center", va="bottom", fontsize=9, zorder=9)

        name = STYLES.get(doc.get("style"), ("装饰布置",))[0]
        fig.text(0.15 / fig_w, 1 - 0.32 / fig_h, f"{name}平面图　{doc.get('id', '')}", fontsize=15, weight="bold",
                 va="center")
        size = f"范围约 {x1 - x0:.0f} × {z1 - z0:.0f} 米　" if points else ""
        fig.text(0.15 / fig_w, 1 - 0.68 / fig_h,
                 f"{size}小品 {len(doc.get('props') or [])} 件，铺面 {len(doc.get('surfaces') or [])} 块",
                 fontsize=10, color="#444444", va="center")
        handles, labels, handler_map = [patches.Patch(fc=_GRASS, ec="#4c7a38")], ["草地（不铺装）"], {}
        for label, color in used_surfaces.items():
            handles.append(patches.Patch(fc=color, ec="#77736b"))
            labels.append(label)
        for kind, label in _PROP_NAMES.items():
            if kind in used_kinds:
                handle = patches.Patch()
                handles.append(handle)
                labels.append(f"{label}　{used_kinds[kind]}")
                handler_map[handle] = _Icon(kind)
        if area.get("keep_out"):
            handles.append(patches.Patch(fc="none", ec="#c0392b", hatch="///"))
            labels.append("避让区（不动）")
        fig.legend(handles, labels, handler_map=handler_map, loc="upper left", frameon=False, fontsize=10,
                   labelspacing=0.9, handlelength=2.4,
                   bbox_to_anchor=((max(map_w, 5.5) + 0.35) / fig_w, (fig_h - 0.9) / fig_h))
        if doc.get("notes"):
            fig.text(0.15 / fig_w, (fig_h - 1.25 - map_h) / fig_h, "说明：" + "；".join(doc["notes"])[:90], fontsize=9, color="#8a5a00")
        fig.savefig(path, format="png")
