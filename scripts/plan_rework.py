#!/usr/bin/env python3
"""plan_rework.py — 动已有东西的三种方案字段：拆设施（removals）、搬迁（relocations）、环岛（roundabouts）。

这里管格式、展开和离线校验，由 city_plan 调用；看现场的部分在 rework_run.py。例子和停工码见 docs/manual/01 §3.6、08 §3.5。

展开
  - expanded(plan) 把简写换成 city_plan 已经会做的条目，编号写成 <原编号>/<后缀>，市长只见原编号；指纹按原文算（Plan.raw）。
  - roundabouts：腿和环相交处先当节点铺环（桥会把腿从那里切开），环铺完再拆环内的短段，最后设各接点的控制。
    这个次序任何时候断掉，原路口或环至少有一个是通的，腿也不用重铺。
  - relocations：新址展开成同号的沿路或空地设施，照常施工；另出 #ready（验收新的）、#old（拆旧的）、#closed（拆后核对）三步。
    全城只能放一座的（placement.flags 含 Unique）改成先拆后建，新址那一步紧跟在拆旧后面。
  - removals 的 kind=net 换成 roadworks 的 demolish；building、stop、tree 各出一步拆除，拆设施和管线的另出 #closed。
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

SETTLE_H, AFTER_H = 2.0, 1.0  # 新的建成后走多久再验收（出力和图标走过模拟才更新）；拆完再走多久核对
RANK_CLEAR, RANK_RING, RANK_SWAP, RANK_AFTER = -0.9, 9.5, 20.0, 90.0  # 接在 city_plan 的 R_* 之间
OBJECT_KINDS = ("building", "stop", "tree")
NET_KINDS = ("pipe", "power", "path")  # 道路和轨道走 roadworks
SUPPLY_NETS = ("pipe", "power")  # 拆了会断水断电的：批准要点名，拆完要核对
# 路网预制件是哪一种：先看桥给的 type（方案 prefabs 里），没有再按原版名字认，都认不出就不让拆。
NET_TYPES = {"PipelinePrefab": "pipe", "PowerLinePrefab": "power", "PathwayPrefab": "path", "RoadPrefab": "road", "TrackPrefab": "track"}
NET_NAMES = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in (
    ("pipe", r"\bpipe$"), ("power", r"^(high|low)-voltage "),
    ("path", r"pathway|bikepath|pedestrianpath|^pavement path$|(pedestrian|bike) ?bridge|pedestriandrawbridge|^leisurepier|^quaysmall")))
GATES = ("ring_ready", "relocation_ready", "rework_closed")  # 只看现场、不发请求的步骤
KINDS = ("removal", *GATES)
RADIUS_M = (31.0, 120.0)  # 下限见 01 册 §3.2；上限是项目初值
RING_OFF_M = 1.0      # 腿的端点离环多远以内算在环上
ARC_DEG, ARC_MIN_M = 45.0, 24.0  # 每段弧尽量不超过这么多度，正交四条腿时正好 8 段；短于 24 m 相邻路口会并到一起，少分一段
RING_CONTROLS = ("nolights", "stop", "default")
GROUND_M = 4.0        # 离地到这么多就是高架或下沉，不在地面做环岛
ALREADY_THERE = "AlreadyExists"  # 游戏对第二座唯一建筑报的错（ValidationHelpers.ValidateObject）
GROWN = re.compile(r"_\d+x\d+$")

# 预制件名 → 干什么用。只用来判断“读不到读数时能不能拆”，读得到时按城市事实分组。
ROLES = tuple((label, re.compile(pattern, re.I)) for label, pattern in (
    ("排污", r"sewage|wastewater"), ("取水", r"pumpingstation|watertower|desalination"), ("变电", r"transformer|substation"),
    ("发电", r"powerplant|powerstation|windturbine"), ("垃圾", r"incineration|landfill|recycling|hazardouswaste"),
    ("医疗", r"hospital|clinic|medicalcenter|diseasecontrol"), ("学校", r"school|college|university"),
    ("消防", r"firehouse|firestation|firefighting"), ("警务", r"police|investigationbureau"), ("监狱", r"prison"),
    ("殡葬", r"crematorium|cemetery")))
DEPOTS = {"bus": "busdepot", "tram": "tramdepot", "metro": "subwayyard", "train": "railyard", "ferry": "ferrydepot"}
UTILITY_SUPPLY = frozenset({"取水", "排污", "发电", "变电", "垃圾"})


class Plan(dict):
    """展开过的方案；raw 是批准的原文。"""
    raw: dict[str, Any]


def raw(plan: dict[str, Any]) -> dict[str, Any]:
    return getattr(plan, "raw", plan)


def expanded(plan: dict[str, Any]) -> dict[str, Any]:
    """只依赖方案文件，同一份方案每次结果相同；没有这几种字段时原样返回。格式须先查过。"""
    if "_expanded" in plan:  # 已经展开，或是它的副本
        return plan
    rings = [item for item in plan.get("roundabouts") or [] if item.get("legs")]
    moves, nets = plan.get("relocations") or [], [r for r in plan.get("removals") or [] if r["kind"] == "net"]
    if not (rings or moves or nets):
        return plan
    out = Plan(plan)
    out.raw = plan
    more: dict[str, list[dict[str, Any]]] = {"nodes": [], "links": [], "roadworks": [], "junctions": [], "facilities": []}
    for item in rings:
        for name, items in _ring(item).items():
            more[name] += items
    for item in moves:
        more["facilities"].append(_new_facility(plan, item))
    for item in nets:
        more["roadworks"].append({"id": item["id"], "phase": item["phase"], "action": "demolish", "net": item["net"],
                                  "segments": item["segments"]})
    for name, items in more.items():
        if items:
            out[name] = [*(plan.get(name) or []), *items]
    out["_expanded"] = True
    return out


def parent(name: str) -> str:
    return name.split("/")[0]


def with_children(plan: dict[str, Any], names: Iterable[str]) -> list[str]:
    """点名写的是原编号；补上它展开出来的编号。"""
    wanted = set(names)
    made = [item["id"] for key in ("links", "roadworks", "junctions") for item in plan.get(key) or []
            if "/" in item["id"] and parent(item["id"]) in wanted]
    return [*names, *made]


def approved_steps(plan: dict[str, Any], approval: Any) -> Any:
    """市长按治堵点名写的是环岛的原编号；补上展开出来的编号。"""
    if not isinstance(approval, dict) or not isinstance(approval.get("steps"), list):
        return approval
    return {**approval, "steps": with_children(plan, approval["steps"])}


# ------------------------------------------------------------------ 展开

def _angle(at: Any, p: Any) -> float:
    return math.degrees(math.atan2(p[1] - at[1], p[0] - at[0])) % 360


def ring_ends(item: dict[str, Any]) -> list[list[float]]:
    """各条腿与环的交点，按 (x, z) 角度从小到大。"""
    ends = [leg["to"] for leg in item.get("legs") or [] if abs(math.dist(leg["to"], item["at"]) - item["radius"]) <= RING_OFF_M]
    return sorted(ends, key=lambda p: _angle(item["at"], p))


def _ring(item: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    name, no, at, radius = item["id"], item["phase"], item["at"], float(item["radius"])
    ends = ring_ends(item)
    spots: list[tuple[float, list[float]]] = []
    for a, b in zip(ends, [*ends[1:], ends[0]]):
        start = _angle(at, a)
        gap = (_angle(at, b) - start) % 360 or 360.0
        count = max(1, math.ceil(gap / ARC_DEG - 1e-3))
        while count > 1 and radius * math.radians(gap / count) < ARC_MIN_M:
            count -= 1
        spots.append((start, a))
        for k in range(1, count):
            turn = math.radians(start + gap * k / count)
            spots.append((start + gap * k / count, [round(at[0] + radius * math.cos(turn), 3), round(at[1] + radius * math.sin(turn), 3)]))
    nodes = [{"id": f"{name}/n{k}", "x": p[0], "z": p[1], "elev": 0} for k, (_, p) in enumerate(spots)]
    links = []
    for k, (start, _) in enumerate(spots):
        following = (k + 1) % len(spots)
        half = ((spots[following][0] - start) % 360) / 2
        middle, reach = math.radians(start + half), radius / math.cos(math.radians(half))
        way = (following, k) if item.get("left_hand") else (k, following)  # 右侧通行按角度递增方向走
        links.append({"id": f"{name}/a{k}", "phase": no, "net": "road", "prefab": item["prefab"], "from": f"{name}/n{way[0]}",
                      "to": f"{name}/n{way[1]}",
                      "control": [round(at[0] + reach * math.cos(middle), 3), round(at[1] + reach * math.sin(middle), 3)]})
    return {"nodes": nodes, "links": links,
            "roadworks": [{"id": f"{name}/cut", "phase": no, "action": "demolish", "segments": item["legs"],
                           "with": [link["id"] for link in links]}],
            "junctions": [{"id": f"{name}/j{k}", "phase": no, "at": p, "mode": item.get("control") or "nolights"}
                          for k, p in enumerate(ends)]}


def is_unique(plan: dict[str, Any], prefab: str) -> bool:
    """全城只能放一座：游戏的 PlacementFlags.Unique。"""
    flags = (((plan.get("prefabs") or {}).get(prefab) or {}).get("placement") or {}).get("flags")
    return "Unique" in re.split(r"[,\s]+", str(flags or ""))


def demolish_first(plan: dict[str, Any], item: dict[str, Any]) -> bool:
    prefab = item["from"]["prefab"]
    return (item["to"].get("prefab") or prefab) == prefab and is_unique(plan, prefab)


def _new_facility(plan: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    return {"id": item["id"], "phase": item["phase"], "service": item["service"], "prefab": item["from"]["prefab"], **item["to"],
            **({"late": True} if demolish_first(plan, item) else {})}


def late_rank(plan: dict[str, Any], item_id: str) -> float:
    """先拆后建的新址排在拆旧后面，一处做完再做下一处。"""
    return RANK_SWAP + 1 + [m["id"] for m in raw(plan).get("relocations") or []].index(item_id) + 0.2


def net_kind(plan: dict[str, Any], prefab: str) -> str | None:
    known = ((plan.get("prefabs") or {}).get(prefab) or {}).get("type")
    return NET_TYPES.get(known) if known else next((kind for kind, pattern in NET_NAMES if pattern.search(prefab)), None)


def looks_grown(prefab: str) -> bool:
    """名字像划区以后长出来的楼。只看方案时用它；施工和校验另按种类核对。"""
    return GROWN.search(str(prefab)) is not None and not any(pattern.search(prefab) for _, pattern in ROLES)


def _gate(item_id: str, suffix: str, kind: str, **expect: Any) -> dict[str, Any]:
    return {"op_id": f"{item_id}#{suffix}", "source": item_id, "route": None, "params": {}, "expect": {"kind": kind, **expect}, "late": True}


def _walk(phase: int, name: str, hours: float) -> dict[str, Any]:
    return {"op_id": f"rework#{name}", "source": f"phase:{phase}", "route": "/sim/run", "params": {"hours": hours},
            "expect": {"kind": "sim", "hours": hours}, "late": True}


def _needs_name(item: dict[str, Any]) -> bool:
    return (item["kind"] == "stop" or item["kind"] == "building" and not looks_grown(item["name"])
            or item["kind"] == "net" and item["net"] in SUPPLY_NETS)


def steps(plan: dict[str, Any], phase: int) -> list[tuple[float, dict[str, Any]]]:
    """本期除了派生条目以外还要出的步骤：(次序, 步骤)。"""
    out: list[tuple[float, dict[str, Any]]] = []
    closing: list[dict[str, Any]] = []

    def tear(op_id: str, item: dict[str, Any], prefab: str, at: Any, **extra: Any) -> dict[str, Any]:
        return {"op_id": op_id, "source": item["id"], "route": "/build/demolish", "params": {}, "resolve": {"kind": "removal"},
                "expect": {"kind": "removal", "what": "building", "prefab": prefab, "at": [float(v) for v in at], **extra}}

    original = raw(plan)
    for item in original.get("removals") or []:
        if item["phase"] != phase or item["kind"] not in (*OBJECT_KINDS, "net"):
            continue
        if item["kind"] != "net":
            named = _needs_name(item)
            out.append((RANK_CLEAR, tear(item["id"], item, item["name"], item["at"], what=item["kind"], named=named,
                                         **({"type": item["type"]} if item["kind"] == "stop" else {}),
                                         **({"player_built": item["player_built"]} if item.get("player_built") else {}))))
        if item["kind"] == "building" and not looks_grown(item["name"]) or item.get("net") in SUPPLY_NETS:
            closing.append(_gate(item["id"], "closed", "rework_closed", removal=item["id"]))
    settle = False
    for item in original.get("relocations") or []:
        if item["phase"] != phase:
            continue
        old, first = item["from"], demolish_first(plan, item)
        extra = {"named": True, "relocation": item["id"], "first": first, "leave": item.get("leave") or [],
                 **({"player_built": item["player_built"]} if item.get("player_built") else {})}
        rank = late_rank(plan, item["id"]) - 0.2 if first else RANK_SWAP
        out += [(rank + 0.05, _gate(item["id"], "ready", "relocation_ready", old=old, first=first, leave=extra["leave"])),
                (rank + 0.1, {**tear(f"{item['id']}#old", item, old["prefab"], old["at"], **extra), "late": True})]
        settle = settle or not first
        closing.append(_gate(item["id"], "closed", "rework_closed", relocation=item["id"], removal=f"{item['id']}#old"))
    if settle:
        out.append((RANK_SWAP, _walk(phase, "settle", SETTLE_H)))
    if closing:
        moved = any("relocation" in gate["expect"] for gate in closing)
        out += [(RANK_AFTER, _walk(phase, "after", SETTLE_H if moved else AFTER_H)), *((RANK_AFTER + 1, gate) for gate in closing)]
    for item in original.get("roundabouts") or []:
        if item["phase"] == phase and item.get("legs"):
            ready = _gate(item["id"], "ready", "ring_ready", at=item["at"], radius=item["radius"], ends=ring_ends(item))
            out.append((RANK_RING, {key: value for key, value in ready.items() if key != "late"}))
    return out


# ------------------------------------------------------------------ 批准

def named_items(plan: dict[str, Any]) -> list[tuple[str, int]]:
    """拆设施、站牌和搬迁须点名（approve --t0），不用附对比图。自长建筑、普通树木、步道不算。"""
    plan = raw(plan)
    return ([(r["id"], r["phase"]) for r in plan.get("removals") or [] if _needs_name(r)]
            + [(m["id"], m["phase"]) for m in plan.get("relocations") or []])


def gap_items(plan: dict[str, Any]) -> list[tuple[str, int]]:
    """先拆后建、中间会停用的搬迁：批准时另外点名（approve --gap）。"""
    plan = raw(plan)
    return [(m["id"], m["phase"]) for m in plan.get("relocations") or [] if demolish_first(plan, m)]


def gap_problem(plan: dict[str, Any], approval: dict[str, Any], phase: int) -> str | None:
    given = approval.get("gap") if isinstance(approval.get("gap"), list) else []
    if missing := [item for item, no in gap_items(plan) if no == phase and item not in given]:
        return (f"GAP_APPROVAL_MISSING: {'、'.join(missing)} 全城只能放一座，只能先拆后建、中间会停用，"
                "市长须单独点名同意（approve --gap）")
    return None


# ------------------------------------------------------------------ 格式

def _is_spot(v: Any, xz: Any) -> bool:
    return isinstance(v, dict) and isinstance(v.get("prefab"), str) and bool(v["prefab"].strip()) and xz(v.get("at"))


def format_errors(plan: dict[str, Any], cp: Any, bad: Any) -> None:
    """单个字段已经查过，这里查组合。"""
    for item in plan.get("removals") or []:
        name, kind = item["id"], item["kind"]
        if kind in OBJECT_KINDS and not cp._is_xz(item.get("at")):
            bad("BAD_FIELD", f"{name} 拆 {kind} 须写 at：[x, z]，照抄快照里的位置", name)
        if kind == "building" and not looks_grown(item["name"]) and not item.get("service"):
            bad("BAD_FIELD", f"{name} 拆设施须写 service（同 facilities 的用词），据此归到对口的局", name)
        if kind == "stop" and not item.get("type"):
            bad("BAD_FIELD", f"{name} 拆站牌须写 type", name)
        if kind == "net":
            if item.get("net") not in NET_KINDS:
                bad("BAD_FIELD", f"{name}.net 须是 {'、'.join(NET_KINDS)}；道路和轨道写进 roadworks", name)
            elif (real := net_kind(plan, item["name"])) != item["net"]:
                bad("BAD_FIELD", f"{name}.net 写的是 {item['net']}，" + (
                    f"{item['name']} 却是 {real}" if real else f"认不出 {item['name']} 是哪一种，把桥 /prefabs/info 给的内容写进方案 prefabs 再校验")
                    + "；道路和轨道写进 roadworks", name)
            if not cp._is_segments(item.get("segments")) or any(s["prefab"] != item["name"] for s in item["segments"]):
                bad("BAD_FIELD", f"{name} 拆管线、步道须写 segments（格式同 roadworks），每段 prefab 与 name 相同", name)
    for item in plan.get("relocations") or []:
        name, to = item["id"], item["to"]
        if to["place"] == "roadside":
            fits = to.get("side") in ("left", "right") and cp._is_share(to.get("t")) and cp._is_text(to.get("link"))
        else:
            fits = cp._is_num(to.get("x")) and cp._is_num(to.get("z")) and (to["place"] == "shoreline" or cp._is_num(to.get("rotation")))
        if not fits:
            bad("BAD_FIELD", f"{name}.to 的位置不全：roadside 要 link、side、t，free 要 x、z、rotation，shoreline 要 x、z", name)
        if extra := sorted(set(to) - {"place", "prefab", "link", "side", "t", "x", "z", "rotation"}):
            bad("BAD_FIELD", f"{name}.to 不认识 {'、'.join(extra)}", name)
    for item in plan.get("roundabouts") or []:
        name, legs = item["id"], item.get("legs")
        if not RADIUS_M[0] <= item["radius"] <= RADIUS_M[1]:
            bad("BAD_FIELD", f"{name}.radius 须在 {RADIUS_M[0]:g}–{RADIUS_M[1]:g} m", name)
        elif not cp._is_oneway(item["prefab"]) or cp._is_expressway(item["prefab"]):
            bad("BAD_FIELD", f"{name}.prefab 须是普通单行路（如 Small Road Oneway），{item['prefab']} 不是", name)
        elif legs:
            ends = ring_ends(item)
            angles = [_angle(item["at"], p) for p in ends]
            gaps = [(b - a) % 360 or 360.0 for a, b in zip(angles, [*angles[1:], *angles[:1]])]
            if len(ends) < 3:
                bad("BAD_FIELD", f"{name}.legs 里到环上（离中心 {item['radius']:g} m）的腿只有 {len(ends)} 条，至少 3 条；"
                                 "删掉 legs 重跑 validate 会给出现状的腿", name)
            elif min(gaps) < math.degrees(ARC_MIN_M / item["radius"]) - 1e-6:
                bad("BAD_FIELD", f"{name} 有两条腿在环上相隔不到 {ARC_MIN_M:g} m，两个接口会并到一起；加大 radius 或先改线", name)


# ------------------------------------------------------------------ 现状：切开与清掉

def _split_curve(road: dict[str, Any], t: float) -> tuple[list[list[float]], list[list[float]]]:
    """三维贝塞尔在 t 处切成两段，各四个点。"""
    a, d = ([road[end][k] if road[end].get(k) is not None else 0.0 for k in "xyz"] for end in ("start", "end"))
    inner = road.get("controls")
    if inner and len(inner) == 6:
        b, c = list(inner[:3]), list(inner[3:])
    else:
        b, c = ([p + (q - p) * f for p, q in zip(a, d)] for f in (1 / 3, 2 / 3))
    mix = lambda p, q: [m + (n - m) * t for m, n in zip(p, q)]  # noqa: E731
    ab, bc, cd = mix(a, b), mix(b, c), mix(c, d)
    abc, bcd = mix(ab, bc), mix(bc, cd)
    at = mix(abc, bcd)
    return [a, ab, abc, at], [at, bcd, cd, d]


def prepared(plan: dict[str, Any], snapshot: dict[str, Any], cp: Any) -> dict[str, Any]:
    """铺环以后现状路会在环上切开：先按切开的样子改快照副本，环内短段才对得上要拆的那几段。已经切开的不再动。"""
    rings = [item for item in raw(plan).get("roundabouts") or [] if item.get("legs")]
    graph = snapshot.get("road_graph")
    if not rings or not isinstance(graph, dict) or not isinstance(graph.get("roads"), list):
        return snapshot
    roads, made = list(graph["roads"]), 0
    for item in rings:
        for end in ring_ends(item):
            names = {leg["prefab"].casefold() for leg in item["legs"]}
            for k, road in enumerate(roads):
                if not isinstance(road, dict) or str(road.get("prefab")).casefold() not in names:
                    continue
                points = cp._road_points(road)
                gap, _ = cp._nearest(points, tuple(end))
                if gap > RING_OFF_M or min(math.dist(end, points[0]), math.dist(end, points[-1])) <= cp.MIN_SEGMENT_M:
                    continue
                path = cp._xz((road["start"]["x"], road["start"]["z"])), None, cp._xz((road["end"]["x"], road["end"]["z"]))
                if len(road.get("controls") or []) == 6:
                    c = road["controls"]
                    path = path[0], ((c[0], c[2]), (c[3], c[5])), path[2]
                t, step = 0.5, 0.5
                for _ in range(4):  # 逐层加密，找到曲线上离接点最近处
                    t = min((min(1.0, max(0.0, t - step + step * i / 50)) for i in range(101)), key=lambda f: math.dist(cp._bezier(path, f), end))
                    step /= 40
                made += 1
                halves = []
                for part, points3 in enumerate(_split_curve(road, t)):
                    half = {**road, "controls": [*points3[1], *points3[2]], "length": math.dist(points3[0], points3[3]),
                            "start": dict(zip("xyz", points3[0])), "end": dict(zip("xyz", points3[3])),
                            "startNode" if part else "endNode": -made}
                    halves.append(half if not part else {**half, "road": {"index": -made, "version": 1}})
                roads[k:k + 1] = halves
                break
    if not made:
        return snapshot
    return {**snapshot, "road_graph": {**graph, "roads": roads, "roadsMatched": (graph.get("roadsMatched") or 0) + made}}


def trimmed(plan: dict[str, Any], pieces: list[Any], cp: Any, phase: float = math.inf) -> list[Any]:
    """方案自己先前铺的路，环里那一截会拆掉：校验和数路口的腿按拆后的样子看。phase 是看到哪一期为止。"""
    for item in raw(plan).get("roundabouts") or []:
        if item["phase"] > phase:
            continue
        ends, out = ring_ends(item), []
        for piece in pieces:
            if piece.net != "road" or piece.phase > item["phase"] or parent(piece.source) == item["id"]:
                out.append(piece)
                continue
            hits = ((cp._nearest(piece.points, tuple(end)), end) for end in ends)
            marks = [0.0, *sorted(at for (gap, at), _ in hits if gap <= RING_OFF_M and 0.0 < at < 1.0), 1.0]
            for k, (a, b) in enumerate(zip(marks, marks[1:]), 1):
                part = piece if len(marks) == 2 else cp.replace(piece, op_id=f"{piece.op_id}@{k}", path=cp._subpath(
                    piece.path, cp._param(piece.path, a), cp._param(piece.path, b)), e1=piece.elevation(a), e2=piece.elevation(b))
                if math.dist(cp._bezier(part.path, 0.5), item["at"]) > item["radius"]:
                    out.append(part)
        pieces = out
    return pieces


def torn_buildings(plan: dict[str, Any]) -> list[tuple[dict[str, Any], int, bool, str]]:
    """方案要拆掉的现有建筑：(预制件和位置, 哪一期, 是不是到期末才拆, 编号)。"""
    plan = raw(plan)
    return ([({"prefab": r["name"], "at": r["at"]}, r["phase"], False, r["id"]) for r in plan.get("removals") or [] if r["kind"] == "building"]
            + [(m["from"], m["phase"], True, m["id"]) for m in plan.get("relocations") or []])


def _is_old(facility: dict[str, Any], site: Any, old: dict[str, Any], cp: Any) -> bool:
    """方案自己先前建的这座，就是要拆的那座。"""
    return str(facility.get("prefab")).casefold() == old["prefab"].casefold() and math.dist(site.at, old["at"]) < cp.SAME_BUILDING_M


def outlived(plan: dict[str, Any], sites: dict[str, Any], cp: Any) -> set[str]:
    """方案自己先前建、后来又拆掉或搬走的设施：校验时不再占着地。还有线路条目用着的留下，免得站点对不上。"""
    used = {ref for line in plan.get("transit") or [] for ref in [*line["stops"], line.get("depot")]}
    return {f["id"] for f in plan.get("facilities") or [] if f["id"] in sites and f["id"] not in used
            and any(f["phase"] < no and _is_old(f, sites[f["id"]], old, cp) for old, no, *_ in torn_buildings(plan))}


def cleared(plan: dict[str, Any], snapshot: dict[str, Any], cp: Any) -> dict[str, Any]:
    """要拆掉的建筑从快照副本里去掉，免得拿它和建在原址上的东西算冲突；谁先谁后由 check 查。"""
    torn, block = torn_buildings(plan), snapshot.get("buildings")
    if not torn or not isinstance(block, dict) or not isinstance(block.get("buildings"), list):
        return snapshot
    left = [b for b in block["buildings"] if not any(b.get("position") and cp.same_building(old, b) for old, *_ in torn)]
    return {**snapshot, "buildings": {**block, "buildings": left}}


# ------------------------------------------------------------------ 会不会全城断供

def _rows(node: Any, *path: str) -> tuple[list[dict[str, Any]], bool]:
    """城市事实里某类设施的清单，和它是不是全的。"""
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict) or not isinstance(node.get("items"), list):
        return [], False
    return node["items"], node.get("truncated") is not True


def life_groups(facts: dict[str, Any]) -> list[dict[str, Any]]:
    """按城市事实给全城性设施分组：{label, items, need, key, whole}。need 是现在的用量，读不到为 None。"""
    water, power, garbage = (facts.get(name) or {} for name in ("water", "electricity", "garbage"))
    health, safety = facts.get("healthcare") or {}, facts.get("safety") or {}
    out = []

    def add(label: str, rows: tuple[list[dict[str, Any]], bool], need: Any = None, key: str = "capacity") -> None:
        out.append({"label": label, "items": rows[0], "whole": rows[1], "need": need, "key": key})

    add("取水", _rows(water, "pumps", "items"), water.get("freshConsumption"))
    add("排污", _rows(water, "outlets", "items"), water.get("sewageConsumption"))
    add("发电", _rows(power, "producers"), power.get("consumption"))
    add("变电", _rows(power, "transformers", "items"), (power.get("transformers") or {}).get("throughput"))
    add("垃圾", _rows(garbage, "facilities"), garbage.get("accumulationRate"), "processingCapacity")
    schools, whole = _rows(facts.get("education") or {}, "facilities")
    for level in dict.fromkeys(row.get("level") for row in schools):
        add(f"学校（{level}）", ([row for row in schools if row.get("level") == level], whole))
    add("医疗", _rows(health, "hospitalFacilities"))
    add("殡葬", _rows(health, "deathcare", "facilities"))
    add("警务", _rows(safety, "police", "stationFacilities"))
    add("监狱", _rows(safety, "police", "prisonFacilities"))
    add("消防", _rows(safety, "fire", "facilities"))
    return out


def _is_it(row: dict[str, Any], building: dict[str, Any]) -> bool:
    mine, theirs = row.get("entity"), building.get("entity")
    if mine and theirs:
        return (mine.get("index"), mine.get("version")) == (theirs.get("index"), theirs.get("version"))
    p, q = row.get("position") or {}, building.get("position") or {}
    return str(row.get("prefab")).casefold() == str(building.get("prefab")).casefold() and None not in (
        p.get("x"), p.get("z"), q.get("x"), q.get("z")) and math.dist((p["x"], p["z"]), (q["x"], q["z"])) <= 1.0


def role(prefab: str) -> str | None:
    return next((label for label, pattern in ROLES if pattern.search(prefab)), None)


def _quantity(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _garbage_capacity(row: dict[str, Any]) -> float | None:
    """普通垃圾的可用处理能力；当前实际处理量受来料影响，不能代替它。"""
    rated, efficiency = row.get("processingCapacity"), row.get("efficiencyPercent")
    industrial = row.get("industrialWasteOnly")
    if industrial is True or _quantity(rated) and rated == 0 or _quantity(efficiency) and efficiency == 0:
        return 0
    if industrial is False and _quantity(rated) and _quantity(efficiency):
        return rated * efficiency / 100
    return None


def shortfalls(facts: dict[str, Any], building: dict[str, Any], gone: Iterable[dict[str, Any]] = (), *,
               utility_only: bool = False) -> tuple[list[tuple[str, str]], list[str]]:
    """排除旧设施后的缺口和缺证类别。容量未知的替代设施不计入已证实的供给。"""
    found, missing, matched, torn = [], [], set(), [*gone, building]
    for group in life_groups(facts):
        label = group["label"]
        if utility_only and label not in UTILITY_SUPPLY:
            continue
        if not any(_is_it(row, building) for row in group["items"]):
            continue
        matched.add(label.split("（")[0])
        if not group["whole"]:
            missing.append(label)
            continue
        left = [row for row in group["items"] if not any(_is_it(row, b) for b in torn)]
        if not left:
            found.append((label, f"这是全城最后一座{label}设施"))
        elif label in UTILITY_SUPPLY:
            need = group["need"]
            if not _quantity(need):
                missing.append(label)
                continue
            readings = [_garbage_capacity(row) if label == "垃圾" else row.get(group["key"]) for row in left]
            capacity = sum(value for value in readings if _quantity(value))
            if capacity < need:
                if any(not _quantity(value) for value in readings):
                    missing.append(label)
                else:
                    found.append((label, f"{label}能力剩 {capacity:.0f}，现在要用 {need:.0f}"))
    expected = role(str(building.get("prefab", "")))
    if expected and expected not in matched and (not utility_only or expected in UTILITY_SUPPLY):
        missing.append(expected)
    return found, missing


def last_depot(prefab: str, others: Iterable[dict[str, Any]], line_types: Iterable[str]) -> str | None:
    """车辆段：同类线路还在跑，而别处没有同类车辆段。加建件（如 BusDepot01 Extra Garage）自成一栋、名字也带车辆段，不算一座。"""
    kinds = set(line_types)
    names = [str(b.get("prefab")).casefold() for b in others if not b.get("isSubBuilding")]
    for kind, word in DEPOTS.items():
        if word in prefab.casefold() and kind in kinds and not any(re.search(rf"{word}\d*$", name) for name in names):
            return f"这是唯一的 {kind} 车辆段，还有同类线路在跑"
    return None


# ------------------------------------------------------------------ 离线校验

def check(plan: dict[str, Any], snapshot: dict[str, Any], phase: Any, reworked: Iterable[str], pieces: list[Any],
          sites: dict[str, Any], cp: Any, report: Any) -> None:
    """snapshot 是改动前的快照。reworked 是工单里已经发出过的编号：现场对不上原样是做过了。"""
    done = {parent(name) for name in reworked}
    _check_torn(plan, snapshot, phase, done, pieces, sites, cp, report)
    for item in raw(plan).get("roundabouts") or []:
        _check_ring(item, snapshot, phase, done, cp, report)


def _check_torn(plan: dict[str, Any], snapshot: dict[str, Any], phase: Any, done: set[str], pieces: list[Any],
                sites: dict[str, Any], cp: Any, report: Any) -> None:
    original = raw(plan)
    torn = sorted(torn_buildings(plan), key=lambda row: (row[1], row[2]))
    items = {item["id"]: item for key in ("removals", "relocations") for item in original.get(key) or []}
    objects = [r for r in original.get("removals") or [] if r["kind"] in ("stop", "tree", "net")]
    if not torn and not objects:
        return
    _check_claims(plan, phase, done, pieces, sites, cp, report)
    block = snapshot.get("buildings")
    known = isinstance(block, dict) and isinstance(block.get("buildings"), list)
    buildings = cp._buildings(snapshot)
    stops = (snapshot.get("transit_stops") or {}).get("stops")
    lines = (snapshot.get("transit_lines") or {}).get("lines") or []
    facts = cp.city_facts.sections(snapshot)
    gone: list[dict[str, Any]] = []
    built: set[str] | None = None
    for old, no, at_end, name in torn:
        item, bad = items[name], cp._judge(report, phase, no)
        prefab, moving = old["prefab"], at_end
        if prefab.casefold().startswith(cp.PROTECTED_PREFIXES):
            report.error("DEMOLISH_PROTECTED", f"{name}：{prefab} 是地图自带的遗迹或奇石，不拆、不搬", [name], no)
            continue
        if name in done or phase is not None and no < phase:
            continue
        if not known:
            report.error("DATA_MISSING", f"快照缺 buildings，无法核对 {name}", [name], no, field="snapshot.buildings")
            continue
        hit = next(((b, box) for b, box in buildings if cp.same_building(old, b)), None)
        if hit is None:
            bad("REMOVAL_NOT_FOUND", f"{name}：快照里 {old['at']} 处没有 {prefab}；预制件名和位置照抄快照 buildings", [name], no)
            continue
        building, box = hit
        kind = building.get("kind")
        grown = cp.is_growable(prefab, kind)
        if not moving and looks_grown(prefab) != grown:
            bad("REMOVAL_NOT_GROWABLE", f"{name}：{prefab} 名字像自长建筑，快照里的种类是 {kind}；核对后换一条", [name], no)
            continue
        if grown:
            if moving:
                bad("BAD_FIELD", f"{name}：{prefab} 是自长建筑，不能搬；要用地直接拆", [name], no)
            else:
                report.raze(building, no)
            continue
        landmark = cp.is_protected(prefab) or kind in cp.GROWABLE_KINDS and kind != "industrial"
        if landmark and not cp._is_text(item.get("player_built")):
            bad("REMOVAL_ORIGIN_UNKNOWN", f"{name}：{prefab} 是地标或标志性建筑，桥读不出是不是地图自带的，地图自带的不许拆；"
                                          "确是自己建的，写 player_built：依据", [name], no)
        for piece in pieces:
            if (piece.phase < no or moving and piece.phase == no) and piece.net == "road" and max(abs(piece.e1), abs(piece.e2)) < cp.LEVEL_GAP_M \
                    and cp._box_gap(box, piece.points) < cp._half_width(plan, piece.prefab) - cp.ROAD_PRESS_TOLERANCE_M:
                bad("DEPENDS_ON_LATER_PHASE", f"第 {piece.phase} 期的 {piece.source} 压在 {name} 到第 {no} 期"
                                              f"{'末' if moving else ''}才拆的 {prefab} 上", [piece.source, name], piece.phase)
                break
        for f in plan.get("facilities") or []:
            if f["id"] == name or f["id"] not in sites or _is_old(f, sites[f["id"]], old, cp) or not (f["phase"] < no or moving and f["phase"] == no):
                continue
            if cp._overlaps(cp._lot_box(f, sites[f["id"]]), box):
                bad("DEPENDS_ON_LATER_PHASE", f"第 {f['phase']} 期的 {f['id']} 压在 {name} 到第 {no} 期{'末' if moving else ''}才拆的 {prefab} 上",
                    [f["id"], name], f["phase"])
        _check_users(original, item, building, stops, bad, report)
        for work in plan.get("roadworks") or []:
            earlier = work["phase"] < no or moving and work["phase"] == no
            if earlier and work["id"] not in done and _widens_over(plan, snapshot, work, box, cp):
                when = f"第 {no} 期{'末' if moving else ''}"
                later = "更晚的分期" if moving else f"第 {no} 期或更晚"
                cp._judge(report, phase, work["phase"])("DEPENDS_ON_LATER_PHASE", (
                    f"第 {work['phase']} 期的 {work['id']} 换宽后压在 {name} 到{when}才拆的 {prefab} 上，会先把它拆掉；"
                    f"把 {work['id']} 排到{later}"),
                    [work["id"], name], work["phase"])
        if moving:
            _check_move(plan, item, building, box, sites, facts, cp, bad, report)
        short, missing = shortfalls(facts, building, gone)
        depot = last_depot(prefab, [b for b, _ in buildings if b is not building and not any(b is g for g in gone)],
                           [line.get("type") for line in lines])
        short += [("车辆段", depot)] if depot else []
        if not moving:
            if missing:
                report.error("DATA_MISSING", f"{name}：缺少 {prefab} 相关的{'、'.join(missing)}全城设施清单、用量或有效能力，"
                             "不能核实拆除后的供给；重采带城市事实的快照", [name], no, field="snapshot.city_facts")
            if short:
                if built is None:
                    built = set(cp._standing(plan, sites, snapshot)[0])
                _judge_short(plan, name, no, prefab, short, phase, built, bad, report)
            gone.append(building)
        elif demolish_first(plan, item):
            report.warn("RELOCATION_GAP", f"{name}：{prefab} 全城只能放一座，先拆后建，中间停用；登记批准时用 --gap {name} 单独点名"
                        + (f"。{'；'.join(why for _, why in short)}" if short else ""), [name], no)
    for item in objects:
        name, no = item["id"], item["phase"]
        if item["kind"] in ("stop", "tree") and cp.is_protected(item["name"]):
            report.error("DEMOLISH_PROTECTED", f"{name}：{item['name']} 是受保护的遗迹或地标，不拆", [name], no)
            continue
        if item["kind"] != "stop" or name in done or phase is not None and no < phase:
            continue
        if not isinstance(stops, list):
            report.error("DATA_MISSING", f"快照缺 transit_stops，无法核对 {name}", [name], no, field="snapshot.transit_stops")
            continue
        hit = next((s for s in stops if str(s.get("prefab")).casefold() == item["name"].casefold() and s.get("type") == item["type"]
                    and math.dist(item["at"], (s["position"]["x"], s["position"]["z"])) <= 2.0), None)
        if hit is None:
            cp._judge(report, phase, no)("REMOVAL_NOT_FOUND", f"{name}：快照里 {item['at']} 处没有 {item['type']} 站牌 {item['name']}", [name], no)
        elif hit.get("station"):
            cp._judge(report, phase, no)("REMOVAL_STOP_OWNED", f"{name}：{item['name']} 是设施的附属站点，按设施办理审批和拆迁", [name], no)
        elif left := _using(original, no, [hit]):
            cp._judge(report, phase, no)("REMOVAL_IN_USE", f"{name}：线路 {'、'.join(left)} 还停这个站；同期或更早先删线（removals kind=line）", [name], no)
    if stopped := [r["id"] for r in objects if r["kind"] == "stop"]:
        report.warn("REMOVAL_NEEDS_BRIDGE", f"{'、'.join(stopped)} 拆站牌：现有各版桥的拆除接口都不收站牌，施工时记下跳过；"
                    "站牌也可以留着不用，没有线路停就不影响运行", stopped)
    if blind := [r["id"] for r in objects if r["kind"] != "stop"]:
        report.warn("REMOVAL_ON_SITE_ONLY", f"{'、'.join(blind)} 拆的树、管线或步道不在快照里，施工时按现场核对，对不上会停", blind)


def _widens_over(plan: dict[str, Any], snapshot: dict[str, Any], work: dict[str, Any], box: Any, cp: Any, slack: float = 0.0) -> bool:
    """这条改建把路换宽以后压不压得到这块地。"""
    if work["action"] != "replace" or work.get("net", "road") != "road":
        return False
    facts = cp._fact_widths(snapshot)
    new = cp._road_width(plan, facts, work["prefab"]) or 0.0
    return any((cp._road_width(plan, facts, seg["prefab"]) or new) < new
               and cp._box_gap(box, cp._polyline(cp._segment_path(seg))) < new / 2 - cp.ROAD_PRESS_TOLERANCE_M + slack for seg in work["segments"])


def after_moves(plan: dict[str, Any], snapshot: dict[str, Any], pieces: list[Any], cp: Any) -> dict[str, str]:
    """连续施工先建各期骨架，搬迁到期末才拆旧的：更晚分期压着旧址的新路和换宽要等它。返回 {条目或路段编号: 搬迁编号}。

    宁可多等：比校验多放一格。同一组拆建、同一期的快速路和立交一起等，免得只建了一半。快照里旧的已经不在就不用等。
    """
    out: dict[str, str] = {}
    links = {link["id"]: link for link in plan.get("links") or []}
    for item in raw(plan).get("relocations") or []:
        box = next((box for b, box in cp._buildings(snapshot) if cp.same_building(item["from"], b)), None)
        if box is None:
            continue
        for piece in pieces:
            if piece.phase > item["phase"] and piece.net in ("road", "track") and max(abs(piece.e1), abs(piece.e2)) < cp.LEVEL_GAP_M \
                    and cp._box_gap(box, piece.points) < cp._half_width(plan, piece.prefab) + cp.CELL_M:
                out.setdefault(piece.source if piece.source in links else piece.op_id, item["id"])
        for work in plan.get("roadworks") or []:
            if work["phase"] > item["phase"] and _widens_over(plan, snapshot, work, box, cp, cp.CELL_M):
                out.setdefault(work["id"], item["id"])
    if not out:
        return out

    def fast(link: dict[str, Any]) -> bool:
        return bool(link.get("ramp") or link.get("class") == "expressway" or cp._is_ramp(link.get("prefab") or "") or cp._is_expressway(link.get("prefab") or ""))
    waiting = {links[name]["phase"]: move for name, move in out.items() if name in links and fast(links[name])}
    for thing in [*filter(fast, links.values()), *(f for f in plan.get("facilities") or [] if f["place"] == "interchange")]:
        if thing["phase"] in waiting:
            out.setdefault(thing["id"], waiting[thing["phase"]])
    for work in plan.get("roadworks") or []:
        group = [work["id"], *(work.get("with") or [])]
        if move := next((out[name] for name in group if name in out), None):
            for name in group:
                out.setdefault(name, move)
    return out


def _check_claims(plan: dict[str, Any], phase: Any, done: set[str], pieces: list[Any], sites: dict[str, Any], cp: Any, report: Any) -> None:
    """同一个东西不许两条都来拆；拆掉以后也不许在原处再建同名的，续办时分不清哪座是新的。"""
    removals = raw(plan).get("removals") or []
    claims = [("building", old["prefab"], old["at"], no, name) for old, no, _, name in torn_buildings(plan)]
    claims += [(r["kind"], r["name"], r["at"], r["phase"], r["id"]) for r in removals if r["kind"] in ("stop", "tree")]
    lines = [(r["name"], cp._polyline(cp._segment_path(seg)), r["phase"], r["id"], r["net"]) for r in removals if r["kind"] == "net" for seg in r["segments"]]

    def live(name: str, no: int) -> bool:
        return name not in done and not (phase is not None and no < phase)

    def twice(a: str, b: str, no: int, prefab: str) -> None:
        report.error("REMOVAL_DUPLICATE", f"{a} 和 {b} 说的是同一处 {prefab}，只留一条：要搬写 relocations，只拆写 removals", [a, b], no)

    def again(name: str, prefab: str, source: str, no: int) -> None:
        cp._judge(report, phase, no)("REMOVAL_REBUILT", f"{name} 拆掉的 {prefab}，第 {no} 期的 {source} 又在原处建同名的，续办时分不清哪座是新的；"
                                                         "不拆、挪开位置或换一种预制件", [name, source], no)

    for i, (what, prefab, at, no, name) in enumerate(claims):
        reach = 2.0 if what == "building" else 0.5  # 两条各自离实物不超过 1 m；树可以种得很近
        for kind, other, spot, when, first in claims[:i]:
            if (kind, other.casefold()) == (what, prefab.casefold()) and math.dist(at, spot) <= reach and live(name, no) and live(first, when):
                twice(first, name, max(no, when), prefab)
        for f in (plan.get("facilities") or []) if what != "tree" else []:
            if f["id"] != name and f["id"] in sites and f["phase"] >= no and str(f.get("prefab")).casefold() == prefab.casefold() \
                    and math.dist(sites[f["id"]].at, at) <= cp.SNAP_M:
                again(name, prefab, f["id"], f["phase"])
    for i, (prefab, line, no, name, net) in enumerate(lines):
        if first := next((b for a, other, when, b, _ in lines[:i] if a.casefold() == prefab.casefold() and live(name, no) and live(b, when)
                          and cp.runs_into(line, other)), None):
            twice(first, name, no, prefab)
        for piece in pieces:
            if piece.net == net and piece.phase >= no and prefab.casefold() in {x.casefold() for x in piece.prefabs} and cp.runs_into(line, piece.points):
                again(name, prefab, piece.source, piece.phase)


def _using(plan: dict[str, Any], no: int, stops: list[dict[str, Any]]) -> list[str]:
    """停在这些站、到第 no 期还没安排删掉的线路名。"""
    dropped = {r["name"] for r in plan.get("removals") or [] if r["kind"] == "line" and r["phase"] <= no}
    return sorted({str(line.get("name")) for stop in stops for line in stop.get("lines") or []} - dropped)


def _check_users(plan: dict[str, Any], item: dict[str, Any], building: dict[str, Any], stops: Any, bad: Any, report: Any) -> None:
    entity = building.get("entity") or {}
    own = [s for s in stops or [] if (s.get("station") or {}).get("index") == entity.get("index") and entity.get("index") is not None]
    if left := _using(plan, item["phase"], own):
        bad("REMOVAL_IN_USE", f"{item['id']}：线路 {'、'.join(left)} 还停在 {building.get('prefab')}；同期或更早写 removals kind=line 删掉"
                              + ("，再在 transit 里用新址（站点写本条编号）重建" if "from" in item else ""), [item["id"]], item["phase"])


def _check_move(plan: dict[str, Any], item: dict[str, Any], building: dict[str, Any], box: Any, sites: dict[str, Any], facts: dict[str, Any],
                cp: Any, bad: Any, report: Any) -> None:
    name, no = item["id"], item["phase"]
    site = sites.get(name)
    if site is None:
        return  # 缺占地尺寸，另报 DATA_MISSING
    old = building["position"]["x"], building["position"]["z"]
    if cp._overlaps(cp._lot_box(item["to"], site), box) or math.dist(site.at, old) < cp.SAME_BUILDING_M:
        bad("RELOCATION_TOO_CLOSE", f"{name}：新址压着旧址或离它不到 {cp.SAME_BUILDING_M:g} m，新的建不下、也分不清哪座是新的；挪开", [name], no)
    prefabs = plan.get("prefabs") or {}
    new, was = ((prefabs.get(p) or {}).get("service") or {} for p in (item["to"].get("prefab") or item["from"]["prefab"], item["from"]["prefab"]))
    less = [key for key in cp.CAPACITY_KEYS if key not in ("maxWorkers", "upkeep") and (was.get(key) or 0) > (new.get(key) or 0)]
    if less:
        report.warn("RELOCATION_SMALLER", f"{name}：新址的预制件能力比旧的低（{'、'.join(less)}）", [name], no)


def _judge_short(plan: dict[str, Any], name: str, no: int, prefab: str, short: list[tuple[str, str]], phase: Any,
                 built: set[str], bad: Any, report: Any) -> None:
    """替代须先建成。替代排在更早分期、还没建的，先提醒；轮到这一期仍没有就拦（连续施工会一起建的仍只提醒）。"""
    kinds = {label.split("（")[0] for label, _ in short}
    waiting = [f["id"] for f in plan.get("facilities") or [] if f["id"] not in built and f["phase"] < no
               and (phase is None or no != phase or f["phase"] == phase)
               and (role(str(f.get("prefab"))) in kinds or "车辆段" in kinds and str(f.get("prefab")).casefold() == prefab.casefold())]
    text = f"{name}：{'；'.join(why for _, why in short)}"
    if waiting:
        report.warn("REMOVAL_WAITS_REPLACEMENT", f"{text}。{'、'.join(waiting)} 建成并重采后才轮到拆，施工时按现场再核", [name, *waiting], no)
    else:
        bad("REMOVAL_LAST_ONE", f"{text}；先在更早分期建好替代，或改写成 relocations", [name], no)


# ------------------------------------------------------------------ 环岛

def suggest_legs(snapshot: dict[str, Any], at: Any, radius: float, cp: Any) -> list[dict[str, Any]]:
    """从路口中心沿现状路走到环上，沿途每一截写成 segments 的格式（朝外）。"""
    touching: dict[Any, list[tuple[dict[str, Any], bool]]] = {}
    places: dict[Any, tuple[float, float]] = {}
    for road in cp._existing_roads(snapshot) or []:
        points = cp._road_points(road)
        for node, p, back in ((road["startNode"], points[0], False), (road["endNode"], points[-1], True)):
            touching.setdefault(node, []).append((road, back))
            places[node] = p
    first = min(places, key=lambda n: math.dist(places[n], at), default=None)
    if first is None or math.dist(places[first], at) > cp.SNAP_M:
        raise ValueError(f"{list(at)} 处 {cp.SNAP_M:g} m 内没有现状路口")
    out, queue, seen = [], [first], set()
    while queue:
        node = queue.pop(0)
        for road, back in touching.get(node, []):
            key = id(road)
            if key in seen:
                continue
            seen.add(key)
            whole = _split_curve(road, 1.0)[0]
            curve = whole[::-1] if back else whole
            flat = (curve[0][0], curve[0][2]), ((curve[1][0], curve[1][2]), (curve[2][0], curve[2][2])), (curve[3][0], curve[3][2])
            if math.dist(flat[2], at) < radius - RING_OFF_M:  # 整段在环里
                part, far = curve, road["startNode"] if back else road["endNode"]
                queue.append(far)
            elif math.dist(flat[2], at) <= radius + RING_OFF_M:
                part = curve
            else:
                low, high = 0.0, 1.0
                low = max((i / 200 for i in range(200) if math.dist(cp._bezier(flat, i / 200), at) < radius), default=0.0)
                for _ in range(40):
                    mid = (low + high) / 2
                    low, high = (mid, high) if math.dist(cp._bezier(flat, mid), at) < radius else (low, mid)
                turned = {"start": dict(zip("xyz", curve[0])), "end": dict(zip("xyz", curve[3])), "controls": [*curve[1], *curve[2]]}
                part = _split_curve(turned, high)[0]
            a, b, c, d = ([round(v, 3) + 0.0 for v in p] for p in part)
            out.append({"prefab": road["prefab"], "from": [a[0], a[2]], "to": [d[0], d[2]], "controls": [[b[0], b[2]], [c[0], c[2]]],
                        **({"y": [a[1], d[1]]} if road["start"].get("y") is not None and road["end"].get("y") is not None else {}),
                        **({"native": True} if road.get("native") else {})})
    return out


def _same_legs(ours: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> bool:
    def match(a: dict[str, Any], b: dict[str, Any]) -> bool:
        return a["prefab"].casefold() == b["prefab"].casefold() and all(math.dist(a[k], b[k]) <= RING_OFF_M for k in ("from", "to"))
    return len(ours) == len(theirs) and all(any(match(a, b) for b in theirs) for a in ours)


def _check_ring(item: dict[str, Any], snapshot: dict[str, Any], phase: Any, done: set[str], cp: Any, report: Any) -> None:
    name, no, at = item["id"], item["phase"], item["at"]
    bad = cp._judge(report, phase, no)
    legs = item.get("legs")
    if not (name in done or phase is not None and no < phase):
        try:
            real = suggest_legs(snapshot, at, float(item["radius"]), cp)
        except ValueError as exc:
            bad("ROUNDABOUT_NO_JUNCTION", f"{name}：{exc}", [name], no)
            real = []
        if real and (not legs or not _same_legs(legs, real)):
            bad("ROUNDABOUT_LEGS", f"{name}.legs {'没写' if not legs else '与现状对不上'}：把本条的 legs 换成这里给出的", [name], no, legs=real)
        legs = legs or real
    if not legs:
        return
    ranks = {id(leg): cp._road_rank(leg["prefab"]) for leg in legs}
    if fast := sorted({leg["prefab"] for leg in legs if ranks[id(leg)] == "expressway" or cp._is_ramp(leg["prefab"])}):
        bad("ROUNDABOUT_EXPRESSWAY", f"{name} 接着快速路或匝道 {'、'.join(fast)}：快速路不做平交环岛", [name], no)
    out = ring_ends({**item, "legs": legs})
    trunks = [leg for leg in legs if ranks[id(leg)] == "arterial" and any(math.dist(leg["to"], p) <= RING_OFF_M for p in out)]
    if len(trunks) >= 3:  # 一条主干路穿过去是两条腿，三条起就是两条主干路相交
        text = f"{name} 是两条主干路相交，默认不做环岛（01 册 §3.2）"
        if item.get("reason"):
            report.warn("ROUNDABOUT_ARTERIALS", f"{text}；按写的理由放行：{item['reason']}", [name], no)
        else:
            bad("ROUNDABOUT_ARTERIALS", f"{text}；确要做，在本条写 reason", [name], no)
    terrain = cp._usable_terrain(snapshot)
    if terrain and any(abs(y - (ground if (ground := cp._surface(terrain, tuple(leg[end]), 0.0)) is not None else y)) > GROUND_M
                       for leg in legs if leg.get("y") for end, y in zip(("from", "to"), leg["y"])):
        bad("ROUNDABOUT_NOT_GROUND", f"{name} 的腿有高架或下沉段，环岛只能在地面做", [name], no)
    left = (cp.city_facts.sections(snapshot).get("settings") or {}).get("leftHandTraffic")
    if type(left) is bool and left != bool(item.get("left_hand")):
        bad("ROUNDABOUT_HAND", f"{name}：本城是{'左' if left else '右'}侧通行，{'须写 left_hand: true' if left else '去掉 left_hand'}，否则环会画反", [name], no)
    elif type(left) is not bool:
        report.warn("ROUNDABOUT_HAND", f"{name}：快照读不到左右侧通行，按{'左' if item.get('left_hand') else '右'}侧画环，施工前在游戏里看一眼", [name], no)
    report.warn("ROUNDABOUT_NOT_NATIVE", f"{name}：游戏不把拼出来的环当正式环岛，不保证环内优先；开通后观察 1 个游戏日，环上排队就改回或改灯控",
                [name], no)
