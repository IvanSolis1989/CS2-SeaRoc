"""decor_layout 的布局检查：判据按桥和游戏的几何规则另写，不借用生成器里的函数。"""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import decor_layout as L  # noqa: E402


def rect(prop):
    """按朝向摆出物件占地。rotation 0 时宽沿 X、深沿 Z。"""
    w, d = L.ASSETS[prop["prefab"]][:2]
    a = math.radians(prop["rotation"])
    right, front = (math.cos(a), -math.sin(a)), (math.sin(a), math.cos(a))
    return Polygon([(prop["x"] + i * w / 2 * right[0] + j * d / 2 * front[0],
                     prop["z"] + i * w / 2 * right[1] + j * d / 2 * front[1])
                    for i, j in ((1, 1), (1, -1), (-1, -1), (-1, 1))])


def keep_shapes(area):
    return [Point(k["circle"][:2]).buffer(k["circle"][2], 64) if "circle" in k else Polygon(k["polygon"])
            for k in area.get("keep_out") or []]


def problems(doc, obstacles=None):
    out, obstacles = [], obstacles or {}
    area = doc["area"]
    land = Polygon(area["polygon"])
    keeps = keep_shapes(area)
    items = doc["props"] + doc["surfaces"]
    if len(items) > 500:
        out.append(f"件数 {len(items)}")
    if len({i["op"] for i in items}) != len(items):
        out.append("op 重号")
    shapes = []
    for s in doc["surfaces"]:
        pts, op = s["nodes"], s["op"]
        n = len(pts)
        if not 3 <= n <= 128:
            out.append(f"{op} 节点 {n}")
            continue
        edges = [(pts[i], pts[(i + 1) % n]) for i in range(n)]
        if min(math.dist(a, b) for a, b in edges) < 0.4 - 1e-6:
            out.append(f"{op} 短边")
        if any(LineString(e).distance(Point(p)) < 0.375 for i, p in enumerate(pts)
               for j, e in enumerate(edges) if i not in (j, (j + 1) % n)):
            out.append(f"{op} 太窄")
        shape = Polygon(pts)
        if not shape.is_valid:
            out.append(f"{op} 自交")
        if shape.area < 2.5:
            out.append(f"{op} 面积 {shape.area:.2f}")
        if shape.difference(land.buffer(0.05)).area > 0.02:
            out.append(f"{op} 出界")
        for k in keeps + [Polygon(o["nodes"]) for o in obstacles.get("surfaces") or []]:
            if shape.intersection(k.buffer(-0.05)).area > 0.01:
                out.append(f"{op} 压避让区或旧铺面")
        for other_op, other in shapes:
            if shape.intersection(other.buffer(-0.02)).area > 0.01:
                out.append(f"{op} 叠 {other_op}")
        shapes.append((op, shape))
    placed = []
    old = [rect({"rotation": 0, **o}) for o in obstacles.get("props") or []]
    for p in doc["props"]:
        shape, op = rect(p), p["op"]
        if not land.contains(shape):
            out.append(f"{op} 出界")
        if any(shape.distance(k) < 0.28 for k in keeps + old):
            out.append(f"{op} 碰避让区或旧小品")
        if any(shape.distance(Point(t["x"], t["z"])) < t["radius"] + 0.28 for t in obstacles.get("trees") or []):
            out.append(f"{op} 碰树")
        for other_op, other in placed:
            if shape.distance(other) < 0.3 - 0.005:
                out.append(f"{op} 挤 {other_op}")
        placed.append((op, shape))
    return out


def box(w, h):
    return [[0, 0], [w, 0], [w, h], [0, h]]


GARDEN = {"id": "t-garden", "style": "garden", "polygon": box(48, 36),
          "entrances": [[24, 0], [48, 18], [24, 36], [0, 18]]}
FORECOURT = {"id": "t-forecourt", "style": "forecourt", "polygon": box(32, 28), "focus": [16, 28],
             "entrances": [[16, 0]]}
COAST = {"id": "t-coast", "style": "promenade", "focus": [-60, -60],
         "polygon": [[0, 0], [60, 0], [60, 9], [9, 9], [9, 50], [0, 50]]}
PLAZA = {"id": "t-plaza", "style": "plaza", "polygon": box(44, 34)}
LSHAPE = {"id": "t-lshape", "style": "garden", "palette": "sandstone",
          "polygon": [[0, 0], [48, 0], [48, 18], [22, 18], [22, 44], [0, 44]],
          "entrances": [[48, 9], [11, 44], [0, 9]], "keep_out": [{"circle": [38, 5, 2.5]}]}
ODD = [
    {"id": "t-narrow", "style": "garden", "polygon": box(46, 8)},
    {"id": "t-tiny", "style": "garden", "polygon": box(9, 8)},
    {"id": "t-crumb", "style": "plaza", "polygon": box(3, 3)},
    {"id": "t-slit", "style": "promenade", "polygon": box(30, 3), "focus": [15, -50]},
    {"id": "t-turned", "style": "forecourt", "polygon": [[0, 0], [22, 8], [14, 30], [-8, 22]],
     "entrances": [[11, 4]], "focus": [3, 26]},
    {"id": "t-slant", "style": "garden", "polygon": [[0, 0], [40, 2], [46, 30], [25, 22], [5, 34], [-4, 16]],
     "options": {"center": "gazebo"}},
    {"id": "t-lplaza", "style": "plaza", "polygon": [[0, 0], [40, 0], [40, 16], [18, 16], [18, 36], [0, 36]],
     "entrances": [[40, 8], [9, 36]]},
]


def front(prop):
    a = math.radians(prop["rotation"])
    return math.sin(a), math.cos(a)


def toward(prop, x, z):
    dx, dz = x - prop["x"], z - prop["z"]
    f = front(prop)
    return (f[0] * dx + f[1] * dz) / math.hypot(dx, dz)


def kind(doc, name):
    return [p for p in doc["props"] if L.ASSETS[p["prefab"]][3] == name]


class LayoutTests(unittest.TestCase):
    def test_geometry_rules_hold_for_all_shapes(self):
        for area in [GARDEN, FORECOURT, COAST, PLAZA, LSHAPE, *ODD]:
            with self.subTest(area["id"]):
                doc = L.layout(area)
                self.assertEqual(problems(doc), [])
                self.assertTrue(doc["props"] or doc["surfaces"])

    def test_defaults_use_base_game_assets_only(self):
        for area in [GARDEN, FORECOURT, COAST, PLAZA]:
            doc = L.layout(area)
            self.assertEqual([p["prefab"] for p in doc["props"] if L.ASSETS[p["prefab"]][4]], [])
            self.assertLessEqual({s["prefab"] for s in doc["surfaces"]}, set(L.SURFACES))
        named = L.layout({**GARDEN, "options": {"bench": "ParkBench01"}})
        self.assertEqual({p["prefab"] for p in kind(named, "bench")}, {"ParkBench01"})

    def test_same_input_same_output(self):
        for area in [LSHAPE, COAST]:
            self.assertEqual(json.dumps(L.layout(area)), json.dumps(L.layout(area)))

    def test_obstacles_are_avoided(self):
        obstacles = {"trees": [{"x": 24 + 7, "z": 18 + 7, "radius": 2.0}, {"x": 1, "z": 30, "radius": 1.5}],
                     "props": [{"prefab": "GardenBench01", "x": 24, "z": 24.5, "rotation": 0, "size": [2.1, 1, 0.8]}],
                     "surfaces": [{"nodes": [[10, 10], [20, 10], [20, 22], [10, 22]]}]}
        for area in [GARDEN, {**PLAZA, "polygon": box(48, 36)}]:
            with self.subTest(area["style"]):
                self.assertNotEqual(problems(L.layout(area), obstacles), [])  # 不给障碍时确实会撞上
                doc = L.layout(area, obstacles)
                self.assertEqual(problems(doc, obstacles), [])

    def test_garden_has_walks_centre_seats_lamps(self):
        doc = L.layout(GARDEN)
        paved = unary_union([Polygon(s["nodes"]) for s in doc["surfaces"]])
        for x, z in GARDEN["entrances"]:
            walk = LineString([(x, z), (24, 18)])
            self.assertGreater(paved.buffer(0.05).intersection(walk).length, 0.95 * walk.length)
        self.assertLess(paved.area, 0.35 * 48 * 36)  # 其余留草
        self.assertEqual(len(kind(doc, "fountain")), 1)
        benches = kind(doc, "bench")
        self.assertGreaterEqual(len(benches), 4)
        self.assertTrue(all(toward(b, 24, 18) > 0.95 for b in benches))
        south = [p for p in kind(doc, "low_lamp") if p["z"] < 10 and abs(p["x"] - 24) < 3]
        self.assertEqual({p["x"] > 24 for p in south}, {True, False})
        self.assertTrue(kind(doc, "hedge"))
        self.assertTrue(kind(doc, "flowerbed"))

    def test_forecourt_is_mirror_symmetric(self):
        doc = L.layout(FORECOURT)
        spots = {(p["prefab"], round(p["x"], 1), round(p["z"], 1)) for p in doc["props"]}
        self.assertEqual(spots, {(n, round(32 - x, 1), z) for n, x, z in spots})
        paved = unary_union([Polygon(s["nodes"]) for s in doc["surfaces"]])
        mirrored = affinity.scale(paved, xfact=-1, origin=(16, 0))
        self.assertLess(paved.symmetric_difference(mirrored).area, 0.02 * paved.area)

    def test_promenade_benches_face_the_sea(self):
        benches = kind(L.layout(COAST), "bench")
        self.assertGreaterEqual(len(benches), 8)
        for b in benches:
            sea = (0, -1) if b["z"] < 4 else (-1, 0)
            self.assertGreater(front(b)[0] * sea[0] + front(b)[1] * sea[1], 0.95, b)

    def test_plaza_is_paved_with_field_and_band(self):
        doc = L.layout(PLAZA)
        covered = unary_union([Polygon(s["nodes"]) for s in doc["surfaces"]]).area
        self.assertGreater(covered, 0.97 * 44 * 34)
        self.assertLessEqual({"Concrete Surface 02", "Tiles Surface 03"}, {s["prefab"] for s in doc["surfaces"]})

    def test_oversize_area_thins_out_to_item_limit(self):
        doc = L.layout({"id": "t-big", "style": "plaza", "polygon": box(300, 240)})
        self.assertLessEqual(len(doc["props"]) + len(doc["surfaces"]), 500)
        self.assertTrue(any("超过" in n for n in doc["notes"]))

    def test_bad_input_is_refused(self):
        bad = [{"id": "X", "style": "garden", "polygon": box(9, 9)},
               {**GARDEN, "style": "zen"}, {**GARDEN, "palette": "gold"},
               {**GARDEN, "polygon": [[0, 0], [10, 10], [10, 0], [0, 10]]},
               {**GARDEN, "options": {"benchs": False}},
               {**GARDEN, "options": {"bench": "NoSuchBench"}},
               {**GARDEN, "options": {"spacing": 0}}]
        for area in bad:
            with self.subTest(area=area), self.assertRaises(ValueError):
                L.layout(area)

    def test_draw_writes_png_including_hand_written_items(self):
        doc = L.layout(LSHAPE)
        doc["props"].append({"op": "hand", "prefab": "SomethingElse", "x": 5, "z": 5, "rotation": 0})
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "plan.png"
            L.draw(doc, out)
            self.assertEqual(out.read_bytes()[:4], b"\x89PNG")

    def test_styles_list_four(self):
        self.assertEqual([s["style"] for s in L.styles()], ["garden", "forecourt", "promenade", "plaza"])


if __name__ == "__main__":
    unittest.main()
