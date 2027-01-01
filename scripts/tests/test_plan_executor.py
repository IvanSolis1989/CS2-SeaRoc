"""施工执行器的离线测试：假桥按路由表应答，不连游戏。覆盖放行判断、断点续办、超时判定和现场核对。"""
from __future__ import annotations

import copy
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import city_plan  # noqa: E402
import plan_executor as pe  # noqa: E402
import work_order_lock  # noqa: E402
from test_city_plan import sample, snapshot  # noqa: E402

SLOT = "pre_wo_slot_1"
BASIS = "市长 12-22 批准旧桥免预演"
VALID_AUDIT = {"audit_scope": "full", "coverage_scope": "full", "coverage_status": "OK",
               "coverage_complete": True, "pipeline_ok": True, "identity_ok": True,
               "mode": "unlimited", "needs_user_confirmation": False}


def xz(x: float, z: float) -> dict:
    return {"x": x, "y": 100, "z": z}


def now(days: float = 0) -> str:
    """桥的 lastModified：带时区的本地时间，7 位小数。"""
    return (datetime.now(timezone(timedelta(hours=8))) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%f0+08:00")


class FakeCity:
    """记住建过什么的假桥。next 可以给下一次正式请求排特殊应答。"""

    def __init__(self) -> None:
        self.nets: list[dict] = []
        self.native = [{"start": xz(-3400, 0), "end": xz(-600, 0)}]  # 地图自带高速，与 snapshot() 一致
        self.saves = [{"name": SLOT, "cityName": "新港"}]
        self.session = None  # 新桥才有
        self.drift = 0.0  # 岸边设施落点相对请求位置的偏移
        self.moving_in = 0  # 正在搬来、还没住进来的人
        self.buildings: list[dict] = []
        self.stops: list[dict] = []
        self.lines: list[dict] = []
        self.districts: list[dict] = []
        self.near_hidden = 0  # 附近建筑超过桥单次返回上限、没列出来的栋数
        self.cells = [[x, z, -1, 0] for x in range(4, 480, 8) for z in range(4, 480, 8)]
        self.zone_names: list[str] = []
        self.frame, self.speed, self.auto_pause, self.forced = 1000, 0, 0, None
        self.stride = 200_000  # 游戏在跑时，每读一次状态走这么多帧
        self.busy = False
        self.preview = {"verdict": "pass"}
        self.has_preview = True
        self.has_network = True  # 有没有成片路网接口
        self.unlisted: set[str] = set()  # 上一版新桥还没有真预演的路由
        self.steep: set[str] = set()  # 成片路网里游戏不让建的步骤
        self.unjoined: set[str] = set()  # 游戏没报错、但桥核对出中途没接上的步骤
        self.off_level = False  # 地图自带的路与方案高度不同层：成片接口不接它，逐段接口不看高度、照样接
        self.station_tracks: dict[str, tuple] = {}  # 车站自带的轨道：预制件 → (半长, 离地高度)；没写的站不带
        self.houses: list[dict] = []  # 路从 10 m 内经过就会拆掉
        self.refuses, self.also, self.unlisted_houses = False, [], 0  # 有楼挡路时预演回 blocked；另带的错误；清单少列几栋
        self.dragged, self.sticky = [], False  # 拆楼会带倒的别的东西；拆楼请求回成功却没拆掉
        self.stop_shift, self.one_stop, self.depots = 0, False, 1  # 公交预演：站牌偏移、所有站认成同一个、车辆段数
        self.next: list = []  # 下一次正式请求的特殊应答：函数(建造动作) -> 应答
        # 推进中读的数。人口按每游戏小时 per_hour 增加；facts 为 None 即旧桥，没有 /city/facts。
        self.population, self.per_hour, self.bottlenecks, self.deadlocks = 5000, 0, 0, 0
        self.stopped_vehicles, self.driving_vehicles = 4, 0
        self.deadlock_items: list[dict] = []
        self.game_time = "2027-01-03 12:00"
        self.facts: dict | None = None
        self.icons: list[dict] = []  # /city/notifications 的条目
        self.queue_heads: list[dict] = []
        self.outside = 1
        self.unknown_prefabs: set[str] = set()
        self.extra: dict = {}  # 并进快照的额外内容
        self.capabilities: list[str] = []  # /ping 的能力名
        # 开采区：清单里的占位建筑、现有开采区、放占位建筑时用的路宽；lot_verdict 有值即打过补丁的桥（dryRun 回 verdict）。
        self.placeholders: list[dict] = []
        self.areas: list[dict] = []
        self.widths = {"Large Road": 32, "Medium Road": 24, "Small Road": 16}
        self.lot_verdict: str | None = None
        self.posts: list[tuple[str, dict]] = []

    def formal(self) -> list[tuple[str, dict]]:
        return [(path, q) for path, q in self.posts if "/preview/" not in path]

    def add_net(self, prefab: str, points: list, **extra) -> None:
        (ax, az), (dx, dz) = points[0], points[-1]
        b, c = points[1:3] if len(points) == 4 else (points[0], points[-1])
        index = len(self.nets) + 1
        self.nets.append({"road": {"index": index, "version": 1}, "prefab": prefab, "startNode": 2 * index, "endNode": 2 * index + 1,
                          "start": xz(ax, az), "end": xz(dx, dz), "partOfBuilding": False, "length": math.dist((ax, az), (dx, dz)),
                          "flowPercent": 0, "curve": [b[0], 100, b[1], c[0], 100, c[1]], **extra})

    def snapshot(self, revision: int) -> dict:
        data = snapshot()
        data["revision"], data["run_id"] = revision, f"snap-{revision}"
        data["state"] = {**data["state"], "simulation": {"frameIndex": self.frame}}
        if self.session is not None:
            data["state"]["session"] = dict(self.session)
        for net in self.nets:
            data["road_graph"]["roads"].append({**{k: v for k, v in net.items() if k != "curve"}, "controls": net["curve"]})
        if self.station_tracks:  # 同一段两张图里都有时按轨道算
            data["rail_graph"] = {"junctions": [], "roads": [r for r in data["road_graph"]["roads"] if "Track" in str(r.get("prefab"))]}
        data.update(self.extra)
        return data

    def snap(self, p: tuple, reach: float, y: float | None = None) -> tuple[tuple, bool]:
        """ResolveBuildEnd：先找最近的节点，再找最近的路段，都要严格小于吸附距离。给了 y 就只看高差 5 m 以内的。"""
        everything = [n for n in self.nets + self.native if self.level(n, {"x": p[0], "y": y, "z": p[1]})]
        nodes = [(n[end]["x"], n[end]["z"]) for n in everything for end in ("start", "end")]
        spots = []
        for n in everything:
            (ax, az), (bx, bz) = ((n[end]["x"], n[end]["z"]) for end in ("start", "end"))
            t = ((p[0] - ax) * (bx - ax) + (p[1] - az) * (bz - az)) / ((bx - ax) ** 2 + (bz - az) ** 2)
            spots.append((ax + t * (bx - ax), az + t * (bz - az)) if 0 < t < 1 else (math.inf, 0))
        for group in (nodes, spots):
            best = min(group, key=lambda q: math.dist(p, q), default=(math.inf, 0))
            if math.dist(p, best) < reach:
                return best, True
        return p, False

    @staticmethod
    def level(n: dict, p: dict) -> bool:
        """这条路在 p 处的高程和 p 相差不到 5 m；p 没有高程就不分。"""
        a, b = n["start"], n["end"]
        t = ((p["x"] - a["x"]) * (b["x"] - a["x"]) + (p["z"] - a["z"]) * (b["z"] - a["z"])) / ((b["x"] - a["x"]) ** 2 + (b["z"] - a["z"]) ** 2)
        return p["y"] is None or abs(a["y"] + (b["y"] - a["y"]) * min(1, max(0, t)) - p["y"]) < 5

    def height(self, at: tuple, y: float, near: bool = False) -> float:
        """吸附到节点上，路端就在那个节点的高度；near 只认高差 5 m 以内的。"""
        found = [n[end]["y"] for n in self.nets + self.native for end in ("start", "end") if math.dist(at, (n[end]["x"], n[end]["z"])) < 0.5]
        return min((h for h in found if not near or abs(h - y) < 5), key=lambda h: abs(h - y), default=y)

    def segments(self, p: dict, roads: bool = False) -> int:
        """接在这一点上的路段数；从中间穿过的路会被切开，算两段。"""
        return sum(self.touches(n, p) for n in self.nets + self.native
                   if (not roads or "Track" not in n.get("prefab", "")) and self.level(n, p))

    def edges(self) -> list[dict]:
        """游戏里的路段：在路口处切开，同一个路口编号相同。"""
        nodes: list[dict] = []
        for n in self.nets:
            nodes += [n[end] for end in ("start", "end") if not any(math.dist(n[end].values(), p.values()) < 0.5 for p in nodes)]
        found = []
        for n in self.nets:
            on = sorted((i for i, p in enumerate(nodes) if self.touches(n, p) and self.level(n, p)), key=lambda i: math.dist(n["start"].values(), nodes[i].values()))
            for part, (i, j) in enumerate(zip(on, on[1:])):
                cut = {"start": nodes[i], "end": nodes[j], "curve": [v for k in (i, j) for v in (nodes[k]["x"], 100, nodes[k]["z"])],
                       "road": {"index": 1000 * n["road"]["index"] + part, "version": 1}} if len(on) > 2 else {}
                found.append({**n, **cut, "startNode": i, "endNode": j})
        return found

    @staticmethod
    def touches(n: dict, p: dict) -> int:
        ends = [math.dist((n[end]["x"], n[end]["z"]), (p["x"], p["z"])) for end in ("start", "end")]
        whole = math.dist((n["start"]["x"], n["start"]["z"]), (n["end"]["x"], n["end"]["z"]))
        return 1 if min(ends) < 0.5 else 2 if sum(ends) < whole + 0.01 else 0

    def run_for(self, frames: int) -> None:
        """游戏在跑时往前走；到了定时运行的停止帧就停下并清掉它（0 为没有停止帧）。"""
        if self.speed:
            self.frame += frames
            if self.auto_pause and self.frame >= self.auto_pause:
                self.frame, self.speed, self.auto_pause = self.auto_pause, 0, 0

    # -- 传输层

    def __call__(self, *, method: str, url: str, body: bytes | None = None, **_) -> dict:
        parts = urlsplit(url)
        query = {**dict(parse_qsl(parts.query)), **(json.loads(body) if body else {})}
        reply = self.get(parts.path, query) if method == "GET" else self.post(parts.path, query)
        code, body = reply if isinstance(reply, tuple) else (200, reply)
        return {"status": code, "body": json.dumps(body, ensure_ascii=False)}

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"ok": True, "capabilities": self.capabilities}
        x, z, radius = (float(q.get(k, 0)) for k in ("x", "z", "radius"))
        if path == "/state":
            self.run_for(self.stride)
            return {"cityLoaded": True, "isLoading": False, "cityName": "新港", "simulation": {
                "paused": self.speed == 0, "selectedSpeed": self.speed, "frameIndex": self.frame, "forcedPause": self.forced},
                **({"session": self.session} if self.session else {})}
        if path == "/game/saves":
            return {"saves": [{"lastModified": now(), **save} for save in self.saves]}
        if path == "/build/tools/status":
            return {"tools": [{"tool": "BridgeRoadToolSystem", "stage": "Apply" if self.busy else "Idle"}]}
        if path == "/city/road-graph":
            near = [n for n in self.edges() if q.get("query", "") in n["prefab"] and math.dist(
                (x, z), ((n["start"]["x"] + n["end"]["x"]) / 2, (n["start"]["z"] + n["end"]["z"]) / 2)) <= radius]
            return {"roadsMatched": len(near), "roads": [{k: v for k, v in n.items() if k != "curve"} for n in near],
                    "curves": [n["curve"] for n in near],
                    "junctions": [{"node": {"index": n[f"{end}Node"], "version": 1}, "position": n[end], "outsideConnection": False,
                                   "segmentsConnected": self.segments(n[end]), "roadsConnected": self.segments(n[end], roads=True)}
                                  for n in near for end in ("start", "end")]}
        if path == "/city/buildings/near":
            near = [b for b in self.buildings if q.get("query", "") in (b["prefab"] or "")
                    and math.dist((x, z), (b["position"]["x"], b["position"]["z"])) <= radius]
            return {"matched": len(near) + self.near_hidden, "buildings": near}
        if path == "/transit/stops":
            return {"stops": [s for s in self.stops if s["type"] == q["type"]
                              and math.dist((x, z), (s["position"]["x"], s["position"]["z"])) <= radius]}
        if path == "/transit/lines":
            return {"lines": [line for line in self.lines if q.get("query", "") in line["name"]]}
        if path == "/city/overview":
            grown = int((self.frame - 1000) / pe.FRAMES_PER_HOUR * self.per_hour)
            return {"population": self.population + grown, "populationWithMoveIn": self.population + self.moving_in + grown,
                    "gameDateTime": self.game_time}
        if path == "/city/traffic":
            count = self.bottlenecks() if callable(self.bottlenecks) else self.bottlenecks
            return {"cityTrafficFlowPercent": 71, "bottlenecks": {"count": count, "lanes": 0, "items": []}}
        if path == "/city/vehicles":
            return {"stoppedVehicles": self.stopped_vehicles, "drivingVehicles": self.driving_vehicles,
                    "queueHeads": self.queue_heads, "deadlocks": {"count": self.deadlocks, "items": self.deadlock_items}}
        if path == "/city/facts":
            if self.facts is None:
                return 404, {"error": "unknown endpoint: /city/facts"}
            return {"schemaVersion": 1, "stalenessWarning": None,
                    "sections": {name: {"ok": True, "data": data} for name, data in self.facts.items()}}
        if path == "/city/notifications":
            return {"total": len(self.icons), "returned": len(self.icons), "notifications": self.icons}
        if path == "/prefabs/info":
            return (404, {"error": "no building prefab"}) if q["name"] in self.unknown_prefabs else {"name": q["name"]}
        if path == "/city/outside-connections":
            return {"count": self.outside, "items": [{"types": ["Road"]} for _ in range(self.outside)]}
        if path == "/districts":
            return {"districts": [{"entity": d["entity"], "polygonNodes": len(d["nodes"])} for d in self.districts]}
        if path in ("/districts/detail", "/district/policies"):
            return next(d for d in self.districts if str(d["entity"]["index"]) == q["index"])
        if path == "/city/zoning/cells":
            return {"zones": self.zone_names, "cells": self.cells, "count": len(self.cells), "cellSize": 8}
        if path == "/build/specialized-area/list":
            return {"placeholders": self.placeholders, "existingAreas": self.areas}
        raise AssertionError(path)

    def post(self, path: str, q: dict):
        self.posts.append((path, q))
        if path == "/sim/control":
            self.speed = 0 if q.get("paused") == "true" else float(q["speed"])
            return {"paused": self.speed == 0, "selectedSpeed": self.speed}
        if path == "/sim/run":
            if q.get("cancel"):
                self.speed = self.auto_pause = 0
                return {"cancelled": True, "paused": True}
            self.auto_pause = self.frame + int(float(q["hours"]) * pe.FRAMES_PER_HOUR)
            self.speed = 0 if self.forced == "popup" else float(q.get("speed", 4))
            return {"running": True, "targetFrame": self.auto_pause, "forcedPause": self.forced}
        if path.startswith("/build/preview/"):
            if self.speed:  # 真预演要求游戏停着
                return 409, {"error": "simulation is running; pause it before previewing"}
            if not self.has_preview or path.endswith("/network") and not self.has_network:
                return 404, {"error": f"unknown endpoint: {path}; available: /ping"}
            if path in self.unlisted:
                return 404, {"error": f"no game-validated preview for {path}; nothing was built"}
            if path.endswith("/network"):
                return self.network(q["segments"], preview=True)
            if path.endswith("/zone/batch"):
                rows = [row for row, _ in self.zone_rows(q["zones"])]
                return {**self.preview, "preview": True, "applied": False, "rects": rows, "cellsSubmitted": sum(r["cellsSubmitted"] for r in rows)}
            if path.endswith("/transit/stops/place") and self.preview.get("verdict") == "pass":
                return {**self.preview, "stop": {"type": q["type"], "position": xz(float(q["x"]) + self.stop_shift, float(q["z"]))}}
            if path.endswith("/transit/lines/create") and self.preview.get("verdict") == "pass":
                asked = [tuple(map(float, at.split(","))) for at in q["stops"].split(";")]
                found = [min(self.stops, key=lambda s: math.dist(at, (s["position"]["x"], s["position"]["z"]))) for at in asked]
                return {**self.preview, "line": {"type": q["type"], "badLegCount": 0, "depotsOfThisType": self.depots}, "input": {
                    "stops": [{"order": i, "stop": {"index": 0 if self.one_stop else self.stops.index(s), "version": 1}}
                              for i, s in enumerate(found, 1)]}}
            if path == "/build/preview/demolish":
                gone = [h for h in self.houses if str(h["index"]) == q["index"]]
                return {"verdict": "needs_approval", "result": {"deleted": gone + self.dragged, "deletedCount": len(gone + self.dragged)}}
            if path.endswith("/road/connect") and isinstance(self.preview, dict):
                ends = [self.snap((float(q[f"x{i}"]), float(q[f"z{i}"])), float(q.get("snap", 8))) for i in (1, 2)]
                doomed = self.doomed(ends[0][0], ends[1][0])
                if doomed and self.refuses:
                    return {"verdict": "blocked", "errors": [{"type": "WouldDemolishBuildings", "count": len(doomed)}, *self.also],
                            "errorCount": 0, "warnings": [{"type": "OverlapExisting"}],
                            "willDemolish": {"count": len(doomed) + self.unlisted_houses, "items": doomed, "truncated": False}}
                if doomed:
                    return {"verdict": "needs_approval", "willDemolish": {"count": len(doomed), "items": doomed},
                            "zoning": {"occupiedCells": 0}}
                return {**self.preview, "input": {"start": xz(*ends[0][0]), "end": xz(*ends[1][0]), **{
                    key: {"kind": "junction"} if hit else None for key, (_, hit) in zip(("startSnappedTo", "endSnappedTo"), ends)}}}
            return self.preview
        if path == "/build/specialized-area" and q.get("dryRun"):
            if self.lot_verdict:  # 打过补丁的桥：算出的落点在 input 里
                return {"verdict": self.lot_verdict, "preview": True,
                        "input": {} if "points" in q else {"position": self.lot_spot(q)}}
            if "points" not in q:  # 现用桥：放置只算不建；重画分支不认 dryRun，落到下面真改
                return {"dryRun": True, "prefab": q["variant"], "position": self.lot_spot(q)}
        if self.next:
            return self.next.pop(0)(lambda: self.build(path, q))
        return self.build(path, q)

    def zone_rows(self, zones: list[dict]) -> list[tuple[dict, list]]:
        """整批划区逐框的回执行和要改的格子：格心在框内（含边线）、分区不同才改，已占用的跳过。"""
        rows = []
        for z in zones:
            inside = [c for c in self.cells if z["x0"] <= c[0] <= z["x1"] and z["z0"] <= c[1] <= z["z1"]]
            other = [c for c in inside if c[2] < 0 or self.zone_names[c[2]] != z["zone"]]
            free = [c for c in other if not c[3]]
            rows.append(({"op": z["op"], "zone": z["zone"], "cellsSubmitted": len(free), "alreadyZoned": len(inside) - len(other),
                          "skippedOccupied": len(other) - len(free), "skippedUnavailable": 0}, free))
        return rows

    def lot_spot(self, q: dict) -> dict:
        """桥 PlaceExtractorPlaceholder 的落点：路段贝塞尔参数 t 处，沿法线退半个路宽加半个占地深度（占地按 32 m）。"""
        road = next(n for n in self.edges() if f"{n['road']['index']}:{n['road']['version']}" == q["road"])
        c = road["curve"]
        path = ((road["start"]["x"], road["start"]["z"]), ((c[0], c[2]), (c[3], c[5])), (road["end"]["x"], road["end"]["z"]))
        (x, z), (tx, tz) = city_plan._bezier(path, float(q["t"])), city_plan._tangent(path, float(q["t"]))
        nx, nz = (-tz, tx) if q["side"] == "left" else (tz, -tx)
        gap = self.widths[road["prefab"]] / 2 + 16
        return xz(x + nx * gap, z + nz * gap)

    @staticmethod
    def curve(a: tuple, d: tuple, c: tuple | None) -> list[tuple]:
        """二次贝塞尔升三次，与桥相同。"""
        return [a, *(tuple(p[i] + (c[i] - p[i]) * 2 / 3 for i in (0, 1)) for p in (a, d)), d] if c else [a, d]

    def doomed(self, a: tuple, d: tuple) -> list[dict]:
        return [h for h in self.houses if city_plan._nearest([a, d], (h["position"]["x"], h["position"]["z"]))[0] < 10]

    def network(self, segments: list[dict], preview: bool = False):
        """/build/network：同批的路也互相吸附；预演和被拦时恢复原样。"""
        native = self.native
        try:
            self.native = [] if self.off_level else native
            return self.lay(segments, preview)
        finally:
            self.native = native

    def lay(self, segments: list[dict], preview: bool):
        before, spots, doomed = list(self.nets), {}, {}

        def met(op: str, at: dict) -> dict | None:
            """DescribePlannedEnd：先看现有路网，没有才列同批里汇到这一点的其他段。"""
            hits = [(self.touches(n, at), n.get("road", {"index": 1, "version": 1})) for n in before + self.native if self.level(n, at)]
            for count, kind in ((1, "junction"), (2, "segment (split)")):
                if found := next((road for times, road in hits if times == count), None):
                    return {"kind": kind, **found}
            others = [seg["id"] for seg, n in zip(segments, self.nets[len(before):]) if seg["id"] != op and self.touches(n, at)]
            return {"kind": "batch", "ids": others} if others else None
        for seg in segments:
            heights = [100 + float(seg[end].get("elev") or 0) for end in ("start", "end")]
            a, d = (self.snap((seg[end]["x"], seg[end]["z"]), seg.get("snap", 8), y if "elev" in seg[end] else None)[0]
                    for end, y in zip(("start", "end"), heights))
            heights = [self.height(at, y, near=True) for at, y in zip((a, d), heights)]
            c = seg.get("controls")
            self.add_net(seg["prefab"], self.curve(a, d, c and (c[0]["x"], c[0]["z"])))
            for end, y in zip(("start", "end"), heights):
                self.nets[-1][end]["y"] = y
            spots[seg["id"]], doomed[seg["id"]] = [{**xz(*at), "y": y} for at, y in zip((a, d), heights)], self.doomed(a, d)
        steep, unjoined = self.steep & set(spots), self.unjoined & set(spots)
        pieces = [{"id": op, "generated": op not in steep, "errors": [{"type": "SteepSlope"}] if op in steep else [
            {"type": "WouldDemolishBuildings", "count": len(doomed[op])}, *self.also] if self.refuses and doomed[op] else [],
                   "problems": ["not_generated"] if op in steep else ["crossing_not_joined"] if op in unjoined else [],
                   "willDemolish": doomed[op], "willDemolishCount": len(doomed[op]), **{
                       end: {"position": at, "snappedTo": met(op, at), "joined": self.segments(at) >= 2 or None} for end, at in zip(("start", "end"), ends)}}
                  for op, ends in spots.items()]
        if preview or steep or unjoined or any(doomed.values()):
            self.nets = before
        if preview:
            verdict = "blocked" if steep or unjoined or self.refuses and any(doomed.values()) else "needs_approval" if any(doomed.values()) else self.preview["verdict"]
            return {"verdict": verdict, "batchErrors": [], "cost": {"total": 9}, "segments": pieces,
                    **{k: self.preview[k] for k in ("warnings", "result") if k in self.preview}}
        if steep:
            return 409, {"error": "network_blocked", "applied": False, "segments": pieces}
        if unjoined:
            return 409, {"error": "network_incomplete", "applied": False, "segments": pieces}
        if any(doomed.values()):
            return 409, {"error": "would_demolish", "applied": False}
        return {"built": True, "applied": True, "segments": [{key: p[key] for key in ("id", "start", "end")} for p in pieces]}

    def build(self, path: str, q: dict):
        if path == "/build/specialized-area" and "points" in q:
            area = next(a for a in self.areas if f"{a['owner']['index']}:{a['owner']['version']}" == q["building"])
            corners = [tuple(map(float, corner.split(","))) for corner in q["points"].split(";")]
            area.update(surfaceArea=abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(corners, corners[1:] + corners[:1]))) / 2,
                        center=xz(*(sum(p[i] for p in corners) / len(corners) for i in (0, 1))))
            return {"reshaped": True}
        if path == "/build/specialized-area":
            spot, index = self.lot_spot(q), 800 + len(self.areas)
            self.buildings.append({"entity": {"index": index, "version": 1}, "prefab": q["variant"], "position": spot})
            self.areas.append({"prefab": "Lot", "center": spot, "surfaceArea": 1000,
                               "owner": {"index": index, "version": 1, "prefab": q["variant"], "position": spot, "broken": False}})
            return {"placed": True, "position": spot}
        if path == "/build/demolish":
            if self.sticky not in (True, q["index"]):  # True：哪栋都拆不掉；编号：只这一栋
                self.houses, self.buildings = ([h for h in listed if str((h.get("entity") or h)["index"]) != q["index"]]
                                               for listed in (self.houses, self.buildings))
            return {"demolished": True}
        if path == "/build/network":
            return self.network(q["segments"])
        if path == "/build/zone/batch":
            rows = self.zone_rows(q["zones"])
            for row, free in rows:
                if row["zone"] not in self.zone_names:
                    self.zone_names.append(row["zone"])
                for cell in free:
                    cell[2] = self.zone_names.index(row["zone"])
            return {"zoned": True, "batch": True, "cellsSubmitted": sum(r["cellsSubmitted"] for r, _ in rows), "rects": [r for r, _ in rows]}
        n = {k: float(v) for k, v in q.items() if k in ("x", "z", "x1", "z1", "x2", "z2", "cx", "cz", "hours")}
        if path == "/build/road/connect":
            a, d = (self.snap((n[f"x{i}"], n[f"z{i}"]), float(q.get("snap", 8)))[0] for i in (1, 2))
            doomed = self.doomed(a, d)
            if doomed and q.get("allowDemolish") != "true":
                return 409, {"error": "would_demolish"}
            self.houses = [h for h in self.houses if h not in doomed]
            heights = [self.height(at, 100 + float(q.get(key, 0))) for at, key in ((a, "e1"), (d, "e2"))]  # 路网图回的是路面实际高程
            self.add_net(q["prefab"], self.curve(a, d, (n["cx"], n["cz"]) if "cx" in n else None))
            for end, y in zip(("start", "end"), heights):
                self.nets[-1][end]["y"] = y
            return {"built": True, "start": {"position": xz(*a)}, "end": {"position": xz(*d)}}
        elif path == "/build/place" and q["prefab"] == "Interchange A":
            ends = [(n["x"] - 60, n["z"]), (n["x"] + 60, n["z"])]
            self.add_net("Ramp", ends)
            return {"placed": True, "newNetEnds": [xz(*end) for end in ends]}
        elif path in ("/build/place", "/build/place/shoreline"):
            spot = xz(n["x"] + (self.drift if path.endswith("shoreline") else 0), n["z"])
            self.buildings.append({"entity": {"index": 900 + len(self.buildings), "version": 1},
                                   "prefab": q["prefab"], "position": spot})
            if q["prefab"] in self.station_tracks:
                (half, depth), turn = self.station_tracks[q["prefab"]], math.radians(float(q.get("rotation") or 0))
                self.add_net("Twoway Subway Track", [(round(spot["x"] + side * half * math.cos(turn), 6), round(spot["z"] - side * half * math.sin(turn), 6))
                                                     for side in (-1, 1)], partOfBuilding=True,
                             road={"index": 500 + len(self.nets), "version": 1})  # 避开快照里原有道路的编号
                for end in ("start", "end"):
                    self.nets[-1][end]["y"] += depth
            return {"placed": True, "position": spot}
        elif path == "/transit/stops/place":
            self.stops.append({"type": q["type"], "position": xz(n["x"], n["z"])})
        elif path == "/transit/lines/create":
            self.lines.append({"type": q["type"], "name": q["name"]})
        elif path == "/build/district":
            nodes = [xz(*map(float, corner.split(","))) for corner in q["nodes"].split(";")]
            self.districts.append({"entity": {"index": 700 + len(self.districts), "version": 3}, "nodes": nodes, "policies": []})
        elif path == "/district/policies/set":
            district = next(d for d in self.districts if str(d["entity"]["index"]) == q["index"])
            district["policies"].append({"name": q["name"], "active": q["active"] == "true", "adjustment": 0.0})
        elif path == "/build/zone":
            if q["zone"] not in self.zone_names:
                self.zone_names.append(q["zone"])
            for cell in self.cells:
                if n["x1"] <= cell[0] <= n["x2"] and n["z1"] <= cell[1] <= n["z2"]:
                    cell[2] = self.zone_names.index(q["zone"])
        else:
            raise AssertionError(path)
        return {"built": True}


def timeout(built: bool):
    def reply(build):
        if built:
            build()
        raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
    return reply


def killed(built: bool):
    """进程在存盘之后被结束：built 为假是还没发出，为真是桥已经做完。"""
    def reply(build):
        if built:
            build()
        raise KeyboardInterrupt
    return reply


class ExecutorCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.plan_path = self.dir / "plans" / "plan-a.json"
        self.plan_path.parent.mkdir()
        self.lock_path, self.summary_path = self.dir / "work-order.lock", self.dir / "audit_summary.json"
        for target in (patch.object(bridge_guard, "DEFAULT_LOCK_PATH", self.lock_path),
                       patch.object(work_order_lock, "DEFAULT_AUDIT_SUMMARY", self.summary_path),
                       patch.object(pe.time, "sleep")):
            target.start()
            self.addCleanup(target.stop)
        self.city = FakeCity()
        self.revision = 1
        self.audit()

    def write_plan(self, plan: dict, phases: tuple = (1, 2)) -> None:
        self.plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        approval = city_plan.approve(plan, list(phases), "市长", "2026-12-22 对话")
        self.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")

    def small_plan(self, **changes) -> dict:
        """只有两条相接道路的一期方案。"""
        plan = sample()
        plan.update(links=plan["links"][:1], grids=[], facilities=[], transit=[], districts=[], zones=[])
        plan["nodes"] = plan["nodes"][:3]
        plan["links"].append({"id": "L2", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N2", "to": "N3"})
        plan["phases"][0].update(growth_window_hours=0, population_add_max=500)
        plan.update(changes)
        return plan

    def audit(self, **fields) -> None:
        for i, item in enumerate(fields.get("gap_fill", [])):
            item.setdefault("key", f"GAP_{i}")
        self.summary_path.write_text(json.dumps({
            **VALID_AUDIT, "save_id": "sample-plan-save", "revision": str(self.revision), "synthetic": True,
            "build_allowed": True, "build_scope": "NORMAL", "gap_fill_allowed": False, "gap_fill": [],
            "build_blockers": [], "population": 5000, **fields}), encoding="utf-8")

    def next_revision(self, phase: int = 1, **audit) -> dict:
        self.revision += 1
        self.audit(**audit)
        return self.compile(phase)

    def receipt(self, **fields) -> dict:
        """本工单当前 revision 的合格回执。"""
        order = self.order()
        return {"wo_id": order["wo_id"], "proposal_id": order["proposal_id"], "plan_sha256": order["plan_sha256"],
                "identity": {key: order[key] for key in ("save_id", "run_id", "synthetic", "revision")},
                "admission": "ALLOW", "proposal_types": ["high_density_housing"],
                "housing": {"population": 5000, "blocks": 1, "population_increment": 500},
                "junction_site": {"polygons": [[[x0, z0], [x1, z0], [x1, z1], [x0, z1]]
                                               for x0, z0, x1, z1 in (z["rect"] for z in order_zones(self.plan_path))]}, **fields}

    def compile(self, phase: int = 1) -> dict:
        return pe.compile_order(self.plan_path, None, phase, self.city.snapshot(self.revision))

    def order(self, phase: int = 1) -> dict:
        return json.loads((self.dir / "work-orders" / f"plan-a-p{phase}.json").read_text(encoding="utf-8"))

    def edit_order(self, change) -> None:
        order = self.order()
        change(order)
        (self.dir / "work-orders" / "plan-a-p1.json").write_text(json.dumps(order), encoding="utf-8")

    def run_order(self, phase: int = 1, lock: dict | None = None, **options) -> dict:
        path = self.dir / "work-orders" / f"plan-a-p{phase}.json"
        who = {key: self.order(phase)[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        record = work_order_lock.acquire(**{**who, **(lock or {})}, lock_path=self.lock_path)
        gap_approval = self.gap_approval()
        options.setdefault("gap_fill_approval", gap_approval if gap_approval["codes"] else None)
        try:
            return pe.run(path, options.pop("token", record["token"]), options.pop("baseline", SLOT),
                          transport=self.city, **{"max_ops": 500, "max_seconds": 600, **options})
        finally:
            work_order_lock.release(record["token"], lock_path=self.lock_path)

    def gap_approval(self, **fields) -> dict:
        """市长对本轮清单的批准。"""
        summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
        return {"save_id": summary["save_id"], "revision": self.revision, "approved_by": "市长", "evidence": "聊天记录",
                "codes": [item["key"] for item in summary["gap_fill"]], **fields}

    def start(self, plan: dict | None = None) -> None:
        self.write_plan(plan or self.small_plan())
        self.compile()

    def states(self, phase: int = 1) -> dict:
        return {step["op_id"]: step["state"] for step in self.order(phase)["steps"]}

    def verify(self, phase: int = 1, **options) -> dict:
        return pe.verify(self.order(phase), role="snapshot-analyst", transport=self.city, **options)


LIVESTOCK = "Agriculture Area Placeholder - Livestock"  # 名字带 livestock，不靠地图资源
LOT_ROUTE = "/build/specialized-area"


class ExtractionTests(ExecutorCase):
    """开采区：先放占位建筑，再按多边形重画。"""

    def setUp(self) -> None:
        super().setUp()
        self.city.placeholders = [{"name": LIVESTOCK, "type": "agriculture", "locked": False, "maxRadius": 400}]
        self.city.extra = {"specialized_areas": {"placeholders": self.city.placeholders, "existingAreas": []}}

    def lot_plan(self, t: float = 0.25) -> dict:
        plan = self.small_plan(extractions=[{"id": "X1", "phase": 1, "type": "agriculture", "variant": LIVESTOCK,
                                             "link": "L2", "side": "left", "t": t,
                                             "polygon": [[60, 60], [240, 60], [240, 240], [60, 240]]}])
        plan["prefabs"][LIVESTOCK] = {"building": {"lotMeters": {"width": 32, "depth": 32}}}
        return plan

    def lot_posts(self) -> list[dict]:
        return [q for path, q in self.city.posts if path == LOT_ROUTE]

    def sent(self) -> list[dict]:
        """真正改了城市的开采区请求：不带 dryRun 的。"""
        return [q for q in self.lot_posts() if "dryRun" not in q]

    def roads_first(self) -> None:
        """开采区排在检查点之后：先修路停在检查点，重采重编。"""
        self.start(self.lot_plan())
        self.assertEqual(self.run_order()["code"] if self.city.lot_verdict else self.run_order(without_preview=BASIS)["code"],
                         "CHECKPOINT")
        self.next_revision()

    def test_places_then_redraws_and_never_dry_runs_the_redraw_on_the_installed_bridge(self):
        self.roads_first()
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(self.states()["X1"], "ok")
        self.assertEqual(self.states()["X1#area"], "ok")
        dry, place, redraw = self.lot_posts()
        self.assertEqual((dry["dryRun"], place["side"], place["type"], place["variant"]), ("true", "left", "agriculture", LIVESTOCK))
        self.assertNotIn("dryRun", redraw)
        self.assertEqual(redraw["building"], "800:1")
        self.assertTrue(self.verify()["complete"])

    def test_side_and_bezier_parameter_follow_the_real_segment_when_it_runs_the_other_way(self):
        self.city.add_net("Large Road", [(-600, 0), (0, 0)])
        self.city.add_net("Small Road", [(480, 0), (0, 0)])
        self.start(self.lot_plan())
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        place = self.sent()[0]
        # 控制点压在两端的直段：离起点 3/4 长度处的参数是 0.674，不是 0.75。
        self.assertEqual((place["side"], round(float(place["t"]), 2)), ("right", 0.67))
        self.assertEqual(self.city.areas[0]["owner"]["position"]["z"], 24)

    def test_lost_responses_are_read_back_instead_of_resent(self):
        self.start(self.lot_plan())
        self.city.add_net("Large Road", [(-600, 0), (0, 0)])
        self.city.add_net("Small Road", [(0, 0), (480, 0)])
        self.city.next = [timeout(built=True), timeout(built=True)]
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual(len(self.city.areas), 1)

    def test_interrupted_redraw_does_not_send_an_unconfirmed_second_time(self):
        self.start(self.lot_plan())
        self.city.add_net("Large Road", [(-600, 0), (0, 0)])
        self.city.add_net("Small Road", [(0, 0), (480, 0)])
        self.city.next = [lambda build: build(), killed(built=False)]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order(without_preview=BASIS)
        self.assertEqual(self.states()["X1#area"], "sent")
        before = copy.deepcopy(self.city.areas)
        resumed = self.run_order(without_preview=BASIS)
        self.assertEqual((resumed["code"], resumed["sent"], self.states()["X1#area"]), ("STEP_UNKNOWN", 0, "unknown"), resumed)
        self.assertEqual(len(self.city.areas), 1)
        self.assertEqual((len(self.sent()), self.city.areas), (2, before))

    def test_broken_or_shifted_lot_stops_without_placing(self):
        self.roads_first()
        owner = {"index": 800, "version": 1, "prefab": LIVESTOCK, "position": xz(120, 24), "broken": True}
        self.city.areas = [{"prefab": "Lot", "center": xz(120, 24), "surfaceArea": 1000, "owner": owner}]
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "DEVIATED")
        owner.update(broken=False, position=xz(132, 24))  # 偏了 12 m
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "DEVIATED")
        self.assertEqual(self.sent(), [])

    def test_preview_gates_placement(self):
        self.roads_first()
        self.assertEqual(self.run_order()["code"], "PREVIEW_UNAVAILABLE")  # 现用桥没有 verdict，须授权免预演
        self.city.lot_verdict = "blocked"
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PREVIEW_BLOCKED")
        self.city.lot_verdict, self.city.widths["Small Road"] = None, 40  # 桥算出的落点离方案 12 m
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "LOT_OFF_TARGET")
        self.assertEqual((self.sent(), self.city.areas), ([], []))

    def test_patched_bridge_offset_lot_stops_without_placing(self):
        self.city.lot_verdict = "pass"
        self.roads_first()
        self.city.widths["Small Road"] = 40  # 桥算出的落点离方案 12 m
        self.assertEqual(self.run_order()["code"], "LOT_OFF_TARGET")
        self.assertEqual((self.sent(), self.city.areas), ([], []))

    def test_patched_bridge_lot_without_position_is_not_a_pass(self):
        self.city.lot_verdict, self.city.lot_spot = "pass", lambda q: None  # 两处都读不到落点：没法核对偏差
        self.roads_first()
        self.assertEqual(self.run_order()["code"], "PREVIEW_FAILED")
        self.assertEqual((self.sent(), self.city.areas), ([], []))

    def test_patched_bridge_previews_both_steps(self):
        self.city.lot_verdict = "pass"
        self.roads_first()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([("points" in q, "dryRun" in q) for q in self.lot_posts()],
                         [(False, True), (False, False), (True, True), (True, False)])

    def test_redraw_of_a_lot_already_on_site_is_previewed_when_the_bridge_says_it_can(self):
        """占位建筑早就在现场，本工单没有放置的预演可参考：按 /ping 的能力名带预演，被拒就不重画。"""
        self.roads_first()
        owner = {"index": 800, "version": 1, "prefab": LIVESTOCK, "position": xz(120, 24), "broken": False}
        self.city.buildings.append({"entity": {"index": 800, "version": 1}, "prefab": LIVESTOCK, "position": xz(120, 24)})
        self.city.areas = [{"prefab": "Lot", "center": xz(120, 24), "surfaceArea": 768, "owner": owner}]
        self.assertEqual((self.run_order()["code"], self.lot_posts()), ("PREVIEW_UNAVAILABLE", []))  # 旧桥仍须授权免预演
        self.city.capabilities, self.city.lot_verdict = ["specializedAreaPreview"], "blocked"
        self.assertEqual((self.run_order()["code"], self.sent()), ("PREVIEW_BLOCKED", []))
        self.city.lot_verdict = "pass"
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([("points" in q, "dryRun" in q) for q in self.lot_posts()], [(True, True), (True, True), (True, False)])


class WholePlanTests(ExecutorCase):
    def test_both_phases_build_in_rounds_and_verify(self):
        before = self.city.snapshot(1)
        self.audit(build_scope="LIFELINES_FIRST")
        self.start(sample())
        # 首轮只修到水电污为止，停在检查点。
        first = self.run_order()
        self.assertEqual((first["code"], first["op_id"]), ("CHECKPOINT", "checkpoint"))
        self.assertEqual(sum(path == "/build/road/connect" for path, _ in self.city.formal()), 29)
        self.assertEqual({b["prefab"] for b in self.city.buildings}, {"WindTurbine01", "WaterPumpingStation01", "SewageOutlet01"})
        # 同一 revision 不能冒充重采。
        with self.assertRaises(pe.Halt) as same:
            self.compile()
        self.assertEqual(same.exception.code, "REVISION_NOT_ADVANCED")

        self.revision, sent = 2, len(self.city.formal())
        self.audit()
        self.compile()
        second = self.run_order()
        self.assertEqual(second["code"], "PHASE_DONE", second)
        # 已建的 32 项不重发，只补学校、划区和推进模拟。
        self.assertEqual(list(dict.fromkeys(path for path, _ in self.city.formal()[sent:])),
                         ["/build/place", "/build/zone", "/sim/run"])
        self.assertEqual(self.city.speed, 0)
        self.assertLessEqual(abs(self.city.frame - 1000 - 72 * 262144 // 24), pe.SIM_SLACK_FRAMES)  # 每段换算各舍一次零头
        self.assertTrue(self.verify(baseline=before)["complete"])

        self.revision = 3
        self.audit()
        self.city.cells += [[x, z, -1, 0] for x in range(708, 900, 8) for z in range(404, 660, 8)]
        self.assertEqual(self.compile(2)["without_preview"], ["/district/policies/set"])
        # 分区政策没有真预演：先停工，写明批准依据后才继续。
        self.assertEqual(self.run_order(2)["code"], "CHECKPOINT")
        self.revision = 4
        self.audit()
        self.compile(2)
        stopped = self.run_order(2)
        self.assertEqual((stopped["code"], stopped["op_id"]), ("PREVIEW_UNAVAILABLE", "D1#1"))
        self.assertEqual(self.run_order(2, without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(self.city.districts[0]["policies"], [{"name": "Speed Bumps", "active": True, "adjustment": 0.0}])
        self.assertTrue(self.verify(2)["complete"])


class PreflightTests(ExecutorCase):
    def refused(self, code: str, **options) -> None:
        result = self.run_order(**options)
        self.assertEqual(result["code"], code, result)
        self.assertEqual(self.city.formal(), [])

    def test_plan_changed_after_approval(self):
        plan = self.small_plan()
        self.start(plan)
        plan["nodes"][2]["x"] = 500
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        self.refused("APPROVAL_STALE")
        with self.assertRaises(pe.Halt) as caught:
            self.compile()
        self.assertEqual(caught.exception.code, "APPROVAL_STALE")

    def test_phase_must_be_approved(self):
        self.write_plan(self.small_plan(), phases=(2,))
        with self.assertRaises(pe.Halt) as caught:
            self.compile()
        self.assertEqual(caught.exception.code, "PHASE_NOT_APPROVED")

    def test_edited_work_order_is_refused(self):
        self.start()
        self.edit_order(lambda order: order["steps"][0]["params"].update(prefab="Highway"))
        self.refused("WORK_ORDER_STALE")

    def test_lock_audit_pause_and_baseline(self):
        self.start()
        self.refused("LOCK_MISMATCH", lock={"revision": 2})
        self.refused("LOCK_MISMATCH", lock={"wo_id": "other"})
        self.refused("BRIDGE_LOCK_TOKEN_MISMATCH", token="wrong")
        self.refused("BASELINE_NOT_FOUND", baseline="pre_wo_slot_2")
        self.city.speed, self.city.auto_pause = 1, 10 ** 9
        self.refused("GAME_NOT_PAUSED")
        self.city.speed = 0
        self.audit(revision="2")
        self.refused("AUDIT_MISMATCH")
        self.audit(audit_scope="traffic")
        self.refused("AUDIT_MISMATCH")

    def test_valid_red_audit_is_preserved_and_only_selected_work_is_sent(self):
        self.start()
        blockers = ["UNOBSERVABLE_MANUAL_CHECK", "NON_FORECAST_CRITICAL", "FORECAST_BREACHED"]
        self.audit(build_allowed=False, build_scope="LIFELINES_FIRST", pipeline_ok=False, build_blockers=blockers)
        choose = lambda step: step["op_id"] == "L1#1"
        self.refused("AUDIT_BLOCKED", wanted=choose, max_ops=1)

        self.audit(build_allowed=False, build_scope="LIFELINES_FIRST", build_blockers=blockers)
        result = self.run_order(wanted=choose, max_ops=1)
        self.assertEqual((result["code"], result["sent"]), ("PHASE_PARTIAL", 1), result)
        self.assertEqual(result["city_audit"]["build_blockers"], blockers)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/road/connect", "/build/road/connect"])
        self.assertEqual(self.states(), {"L1#1": "ok", "L2#1": "pending"})
        replay = self.run_order(wanted=choose, max_ops=1)
        self.assertEqual((replay["code"], replay["sent"], len(self.city.formal())), ("PHASE_PARTIAL", 0, 1), replay)

    def test_baseline_must_be_this_city_saved_after_compile(self):
        self.start()
        stale = [{"name": SLOT, "cityName": "别的城"}, {"name": SLOT, "cityName": "新港", "lastModified": now(days=-1)},
                 {"name": SLOT, "cityName": "新港", "lastModified": None}]
        self.city.saves = stale
        self.refused("BASELINE_STALE")
        self.city.saves = [*stale, {"name": SLOT, "cityName": "新港"}]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_new_bridge_only_accepts_a_baseline_registered_for_this_order(self):
        self.start()
        self.city.session = {"loadGeneration": 1, "sessionGuid": "guid-A"}
        saved = {"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}
        good = {**{key: self.order()[key] for key in ("save_id", "synthetic", "wo_id", "revision")}, "saved_at": saved["lastModified"],
                "session_guid": "guid-A"}
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir()
        self.city.saves = [saved]
        self.refused("BASELINE_NOT_REGISTERED")  # 还没有台账

        def register(slots: dict) -> None:
            ledger.write_text(json.dumps({"cities": {}, "slots": slots, "pending": None, "history": []}), encoding="utf-8")

        for wrong in ({}, *({SLOT: {**good, **change}} for change in (
                {"wo_id": "other"}, {"revision": 9}, {"save_id": "other"}, {"synthetic": False}, {"saved_at": now(days=2)},
                {"session_guid": "guid-B"}))):  # 最后一条：同名的另一座城市
            register(wrong)
            self.refused("BASELINE_NOT_REGISTERED")
        register({SLOT: good})
        self.city.saves = [{**saved, "local": False}]
        self.refused("BASELINE_NOT_REGISTERED")
        self.city.saves = [saved]
        # 登记过的基准：停在失败的步骤时，说明可以用脚本退回去，但执行器自己不读档。
        self.city.next = [lambda build: {"built": True}]
        failed = self.run_order()
        self.assertEqual(failed["code"], "READBACK_MISMATCH")
        self.assertIn(f"rollback_slots.py restore --slot {SLOT}", failed["rollback"])
        self.assertIn("rollback", self.run_order())
        self.assertIn(SLOT, self.order()["last_stop"]["rollback"])
        self.assertFalse(any(path.startswith("/game/") for path, _ in self.city.posts))
        self.city.session = None  # 旧桥读不回来，就不给这条提示
        self.assertNotIn("rollback", self.run_order())

    def test_earlier_road_checks_are_limited_to_real_dependencies(self):
        plan = self.small_plan(facilities=[
            {"id": "LocalSchool", "phase": 2, "service": "education", "prefab": "ElementarySchool01",
             "place": "roadside", "link": "L1", "side": "left", "t": 0.4},
            {"id": "OtherSchool", "phase": 2, "service": "education", "prefab": "ElementarySchool01",
             "place": "roadside", "link": "L2", "side": "right", "t": 0.6},
        ])
        self.write_plan(plan)
        roads = pe.check_earlier(plan, self.city.snapshot(self.revision), 2)
        self.assertEqual(roads, {"LocalSchool": ["L1"], "OtherSchool": ["L2"]})

        self.city.add_net("Small Road", [(-600, 0), (0, 0)])
        self.assertEqual(pe.check_earlier(plan, self.city.snapshot(self.revision), 2), roads)
        self.city.nets[0]["prefab"] = "Large Road"
        self.assertEqual(pe.check_earlier(plan, self.city.snapshot(self.revision), 2), {"OtherSchool": ["L2"]})
        self.assertTrue(self.compile(2)["ok"])
        choose = lambda step: step["op_id"] == "LocalSchool"
        done = self.run_order(2, wanted=choose, max_ops=1)
        self.assertEqual((done["code"], done["sent"]), ("PHASE_PARTIAL", 1), done)
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/place"])
        self.assertEqual(self.states(2)["OtherSchool"], "pending")

        blocked = self.run_order(2, wanted=lambda step: step["op_id"] == "OtherSchool", max_ops=1)
        self.assertEqual((blocked["code"], blocked["sent"]), ("DEPENDENCY_PENDING", 0), blocked)
        self.assertEqual(self.states(2)["OtherSchool"], "pending")
        self.assertEqual(len(self.city.formal()), 1)

    def test_facility_grid_segment_reference_is_versioned_by_its_step(self):
        plan = sample()
        missing = pe.check_earlier(plan, self.city.snapshot(self.revision), 2)
        self.assertEqual(missing["F6"], ["G1/z2/1"])
        self.city.add_net("Small Road", [(160, 320), (320, 320)])
        partially_built = pe.check_earlier(plan, self.city.snapshot(self.revision), 2)
        self.assertNotIn("F6", partially_built)
        self.assertIn("L5#1", partially_built)

    def test_demo_order_never_reaches_the_real_game(self):
        self.start()
        self.city = None  # 不给假桥时，run 会走真实传输
        with patch.object(bridge_guard, "guarded_request") as request:
            self.assertEqual(self.run_order()["code"], "SYNTHETIC_WORK_ORDER")
        request.assert_not_called()


def order_zones(plan_path: Path) -> list[dict]:
    return [z for z in json.loads(Path(plan_path).read_text(encoding="utf-8"))["zones"] if z["density"] == "high"]


class ScopeTests(unittest.TestCase):
    """核实摘要有效性与专项匹配，保留原项目审批和实际施工守卫。"""
    hosts: list = []

    def block(self, summary: dict, route: str, work: str, **params) -> str | None:
        found = pe._scope_block(summary, {"route": route, "work": work, "params": params, "hosts": self.hosts})
        return found and found[0]

    def test_city_priority_and_unrelated_health_are_reported_without_blocking(self):
        summary = {**VALID_AUDIT, "build_allowed": False, "build_scope": "LIFELINES_FIRST",
                   "build_blockers": ["FORECAST_BREACHED", "NON_FORECAST_CRITICAL", "UNOBSERVABLE_MANUAL_CHECK"],
                   "manual_clearance_ok": False, "gap_fill_allowed": False, "traffic_fix_allowed": False}
        for route, work in (("/build/road/connect", "road"), ("/build/place", "education"),
                            ("/transit/lines/create", "transit_line")):
            with self.subTest(route=route):
                self.assertIsNone(self.block(summary, route, work))

    def test_gap_fill_range(self):
        school, power = ("primary_school", "ElementarySchool01"), ("substation", "TransformerStation01")
        connect, place, stop = "/build/road/connect", "/build/place", "/transit/stops/place"
        cases = [  # (清单里的类别与预制件, build_scope, 路挂靠的设施, 路由, 类别, 参数, 是否放行)
            (school, "NORMAL", [], place, "education", {"prefab": "ElementarySchool01"}, True),
            (school, "NORMAL", [], place, "health", {"prefab": "Hospital01"}, False),
            (school, "NORMAL", [], connect, "road", {"prefab": "ElementarySchool01"}, False),
            (school, "NORMAL", ["ElementarySchool01"], connect, "road", {}, True),
            (school, "NORMAL", ["Hospital01"], connect, "road", {}, False),
            (school, "NORMAL", [], connect, "pipe", {}, False),
            (power, "NORMAL", [], connect, "power", {}, True), (power, "NORMAL", [], connect, "pipe", {}, True),
            (power, "NORMAL", [], connect, "road", {}, False), (power, "NORMAL", [], connect, "track", {}, False),
            (school, "NORMAL", [], "/build/zone", "zone", {}, False), (school, "NORMAL", [], "/sim/run", "sim", {}, False),
            (power, "LIFELINES_FIRST", [], connect, "road", {}, True), (power, "LIFELINES_FIRST", [], connect, "pipe", {}, True),
            (power, "LIFELINES_FIRST", [], place, "electricity", {"prefab": "WindTurbine01"}, True),
            (power, "LIFELINES_FIRST", [], place, "education", {"prefab": "ElementarySchool01"}, False),
            (school, "LIFELINES_FIRST", [], connect, "road", {}, False),
            (power, "LIFELINES_FIRST", [], place, "road", {"prefab": "Interchange A"}, False),
            (("bus_stop", "EU_BusStop01"), "NORMAL", ["stop:bus", "EU_BusStop01"], "/transit/lines/create", "transit_line", {}, True),
            (("bus_stop", "EU_BusStop01"), "NORMAL", ["stop:bus", "BusStation01"], "/transit/lines/create", "transit_line", {}, False),
            (("bus_stop", "EU_BusStop01"), "NORMAL", [], "/transit/lines/create", "transit_line", {}, False),
            (school, "NORMAL", [], "/transit/lines/create", "transit_line", {"type": "bus"}, False),
            (("bus_stop", "EU_BusStop01"), "NORMAL", [], stop, "bus", {"type": "bus"}, True),
            (("bus_stop", "EU_BusStop01"), "NORMAL", [], stop, "tram", {"type": "tram"}, False),
            (("bus_stop", "EU_BusStop01"), "NORMAL", [], stop, "bus", {"type": "bus", "prefab": "BusStopX"}, False),
            (("bus_stop", "EU_BusStop01"), "NORMAL", ["stop:bus"], connect, "road", {}, True),
            (school, "NORMAL", [], stop, "bus", {"type": "bus"}, False),
        ]
        for (kind, prefab), scope, hosts, route, work, params, ok in cases:
            summary = {"build_allowed": False, "build_scope": scope, "gap_fill_allowed": True,
                       "gap_fill": [{"facilities": [kind], "prefabs": [prefab]}]}
            with self.subTest(kind=kind, scope=scope, route=route, work=work, params=params, hosts=hosts):
                step = {"route": route, "work": work, "params": params, "hosts": hosts}
                self.assertEqual(bool(pe._gap_items(summary, step)), ok)

    def test_incomplete_or_mismatched_audit_still_blocks(self):
        for fields in ({"audit_scope": "traffic"}, {"pipeline_ok": False}, {"coverage_complete": False},
                       {"coverage_status": "LEGACY_UNVERIFIED"}, {"identity_ok": False},
                       {"mode": None}, {"needs_user_confirmation": True}):
            with self.subTest(fields=fields):
                summary = {**VALID_AUDIT, "build_allowed": True, "build_scope": "NORMAL", **fields}
                self.assertEqual(self.block(summary, "/build/road/connect", "road"), "AUDIT_BLOCKED")
        self.assertEqual(self.block({"build_allowed": True, "build_scope": "NORMAL"}, "/build/zone", "zone"), "AUDIT_BLOCKED")

    def test_high_density_needs_matching_tia_receipt(self):
        order = {"wo_id": "plan-a-p1", "proposal_id": "plan-a", "plan_sha256": "a" * 64,
                 "save_id": "s", "run_id": "r", "synthetic": True, "revision": 2}
        good = {"wo_id": "plan-a-p1", "proposal_id": "plan-a", "plan_sha256": "a" * 64, "admission": "ALLOW",
                "proposal_types": ["high_density_housing"], "housing": {"population": 207, "blocks": 2, "population_increment": 30},
                "junction_site": {"x": 80, "z": 40, "radius": 90},
                "identity": {"save_id": "s", "run_id": "r", "synthetic": True, "revision": 2}}
        housing, shops = "high_density_housing", "commercial_intensification"
        zones = [{"id": "Z1", "rect": [0, 0, 160, 80]}]
        people = good["housing"]
        around = [[0, 0], [160, 0], [160, 80], [0, 80]]
        for code, receipt, kind, population in (
                (None, good, housing, 207),
                ("TIA_REQUIRED", None, housing, 207),
                ("TIA_IDENTITY_MISMATCH", {**good, "identity": {**good["identity"], "revision": 1}}, housing, 207),
                ("TIA_PLAN_MISMATCH", {**good, "plan_sha256": "b" * 64}, housing, 207),
                ("TIA_PLAN_MISMATCH", {k: v for k, v in good.items() if k != "plan_sha256"}, housing, 207),
                ("TIA_DENIED", {**good, "admission": "DENY"}, housing, 207),
                ("TIA_DENIED", {**good, "proposal_types": [shops]}, housing, 207),
                ("TIA_DENIED", good, shops, 207),
                ("TIA_HOUSING_MISMATCH", {**good, "housing": {**people, "population": 10000}}, housing, 207),
                ("TIA_HOUSING_MISMATCH", {**good, "housing": {**people, "blocks": 1}}, housing, 207),
                ("TIA_HOUSING_MISMATCH", {**good, "housing": {**people, "population": None}}, housing, None),
                ("TIA_HOUSING_MISMATCH", {**good, "housing": {**people, "population_increment": 29}}, housing, 207),
                # 取样地块要盖住整块高密分区；没附取样的回执看不出核对了哪些路口。
                (None, {**good, "junction_site": {"polygon": around}}, housing, 207),
                (None, {**good, "junction_site": {"polygons": [[[900, 0], [950, 0], [950, 50]], around]}}, housing, 207),
                ("TIA_SITE_MISMATCH", {k: v for k, v in good.items() if k != "junction_site"}, housing, 207),
                ("TIA_SITE_MISMATCH", {**good, "junction_site": {"polygon": [  # 凹形：四角都在里面，中间有缺口
                    [-9, -9], [170, -9], [170, 90], [110, 90], [110, 20], [60, 20], [60, 90], [-9, 90]]}}, housing, 207),
                ("TIA_SITE_MISMATCH", {**good, "junction_site": {"x": -510, "z": 455, "radius": 30}}, housing, 207),
                ("TIA_SITE_MISMATCH", {**good, "junction_site": {"polygon": around[:3]}}, housing, 207),
                # 商业、办公加密不套人口与街坊上限。
                (None, {**good, "proposal_types": [shops], "housing": None}, shops, None)):
            with self.subTest(code=code, receipt=receipt):
                found = pe._tia_block(order, receipt, kind, population, 2, 30, zones)
                self.assertEqual(found and found[0], code)
        self.assertEqual(pe._tia_block(order, good, housing, 207, 2, None, zones)[0], "TIA_HOUSING_MISMATCH")  # 方案没写增量
        # 现有真实路口证据仍要入回执，不一律规定等一天取第二样。
        text = pe._tia_block(order, None, housing, 207, 2, 30, zones)[1]
        for phrase in ("真实路口通行证据", "市长签字", "plan_sha256", "--tia-receipt"):
            self.assertIn(phrase, text)
        self.assertNotIn("1 游戏日", text)


class ZoningTests(ExecutorCase):
    def test_zone_step_is_held_until_normal_and_guard_agrees(self):
        plan = self.small_plan()
        plan["zones"] = [{"id": "Z1", "phase": 1, "zone": "Residential High", "density": "high", "rect": [0, 0, 160, 80]}]
        self.audit(build_scope="LIFELINES_FIRST")
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "CHECKPOINT")
        self.assertIn("真实路口通行证据", stopped["reason"])
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "TIA_REQUIRED")
        receipt = self.receipt()
        self.assertEqual(self.run_order(tia_receipt=self.receipt(housing={"population": 10000, "blocks": 1, "population_increment": 500}))["code"],
                         "TIA_HOUSING_MISMATCH")
        # 执行器放行之后摘要被换掉，守卫在正式划区时仍会拦下，且不算发出过。
        with patch.object(pe._Run, "allow", lambda run, step: self.audit(revision="999")):
            self.assertEqual(self.run_order(tia_receipt=receipt)["code"], "BRIDGE_BUILD_SCOPE")
        self.assertNotIn("/build/zone", [path for path, _ in self.city.formal()])
        self.assertEqual((self.order()["steps"][-1]["state"], self.order()["steps"][-1]["attempts"]), ("pending", 0))
        self.audit()
        self.assertEqual(self.run_order(tia_receipt=receipt)["code"], "PHASE_DONE")

    def test_approved_towers_and_housing_go_ahead_under_a_red_audit(self):
        """高层办公、中低密住宅直接划；高层住宅仍要 TIA；低密办公照旧等体检；点名划也要核体检的采集。"""
        def zone(name, density):
            return self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": name, "density": density, "rect": [0, 0, 160, 80]}])
        self.start(zone("Office High", "high"))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        for name, density, code in (("Office Low", "low", "BRIDGE_BUILD_SCOPE"), ("Residential High", "high", "TIA_REQUIRED"),
                                    ("Office High", "high", "PHASE_DONE"), ("Residential Medium", "medium", "PHASE_DONE"),
                                    ("Residential Low", "low", "PHASE_DONE")):
            with self.subTest(zone=name):
                self.write_plan(zone(name, density))
                self.next_revision(build_allowed=False, build_blockers=["NON_FORECAST_HEALTH_FAIL"])
                if code == "PHASE_DONE":
                    self.audit(build_allowed=False, coverage_complete=False)
                    pick = self.run_order(wanted=lambda step: step["op_id"] == "Z1", max_ops=1)
                    self.assertEqual((pick["code"], pick["sent"]), ("AUDIT_BLOCKED", 0), pick)
                    self.audit(build_allowed=False, build_blockers=["NON_FORECAST_HEALTH_FAIL"])
                done = self.run_order()
                self.assertEqual((done["code"], done["sent"]), (code, int(code == "PHASE_DONE")), done)

    def test_tower_zoning_gains_no_deadlock_reading_check(self):
        """高层原来就不查“死锁范围缺读”，放开体检限制时不能顺带加上。"""
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Office High", "density": "high", "rect": [0, 0, 160, 80]}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        for build_allowed in (True, False):
            with self.subTest(build_allowed=build_allowed):
                self.next_revision(build_allowed=build_allowed)
                self.city.deadlocks, self.city.deadlock_items = 1, None
                self.city.frame += 1
                done = self.run_order(wanted=lambda step: step["op_id"] == "Z1", max_ops=1)
                self.assertNotEqual(done["code"], "STOP_LINE", done)
                self.assertEqual(self.order()["steps"][-1]["state"], "ok", done)
                self.edit_order(lambda order: order["steps"][-1].update(state="pending", attempts=0, result={}))

    def test_kind_of_tia_follows_the_zone(self):
        plan = self.small_plan()
        for zone, density, kind in (("EU Residential High", "high", "high_density_housing"),
                                    ("Office High", "high", None),
                                    ("Industrial Manufacturing", "high", None),
                                    ("Commercial High", "high", "commercial_intensification"),
                                    ("Residential Low", "low", None)):
            plan["zones"] = [{"id": "Z1", "phase": 1, "zone": zone, "density": density, "rect": [0, 0, 160, 80]}]
            self.assertEqual(pe._plan_steps(plan, 1)[-1]["tia"], kind, zone)

    def test_zone_name_case(self):
        plan = self.small_plan()
        plan["zones"] = [{"id": "Z1", "phase": 1, "zone": "residential low", "density": "low", "rect": [0, 0, 160, 80]}]
        self.city.zone_names = ["Residential Low"]
        build = self.city.build
        self.city.build = lambda path, q: build(path, {**q, "zone": "Residential Low"} if path == "/build/zone" else q)
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")


class LabelTests(ExecutorCase):
    """放行判断不能只凭方案自填的标签。"""

    def test_wrong_labels_never_become_a_work_order(self):
        for name, field, value, code in (("zones", "zone", "EU Residential High", "ZONE_DENSITY_MISMATCH"),
                                         ("facilities", "service", "electricity", "SERVICE_MISMATCH")):
            plan = sample()
            plan[name][3 if name == "facilities" else 0][field] = value  # 小学写成电厂；低密分区用了高密区划
            self.write_plan(plan)
            with self.subTest(code=code), self.assertRaises(pe.Halt) as caught:
                self.compile()
            self.assertEqual(caught.exception.code, "PLAN_INVALID")
            self.assertIn(code, {e["code"] for e in caught.exception.reason})

    def test_a_later_phase_error_does_not_stop_this_phase(self):
        """第 2 期的车站门口没路：第 1 期照编，轮到第 2 期才拦。"""
        plan = self.small_plan()
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 48, "depth": 48}, "flags": "RequireRoad"},
                                              "geometry": {"size": {"y": 5.0}}, "service": {}}
        plan["facilities"] = [{"id": "S", "phase": 2, "service": "subway_station", "prefab": "SubwayStation01", "place": "free",
                               "x": 300, "z": 400, "rotation": 0}]
        self.write_plan(plan)
        done = self.compile()
        self.assertEqual([(e["code"], e["phase"], e["this_phase"]) for e in done["later_errors"]], [("FACILITY_NO_ROAD", 2, [])])
        with self.assertRaises(pe.Halt) as caught:
            self.compile(2)
        self.assertEqual((caught.exception.code, [e["code"] for e in caught.exception.reason]), ("PLAN_INVALID", ["FACILITY_NO_ROAD"]))
        plan["facilities"].append({**plan["facilities"][0], "id": "S2", "x": 310})  # 两座站叠在一起，也是第 2 期自己的事
        self.write_plan(plan)
        self.assertIn(("FACILITY_OVERLAP", 2), {(e["code"], e["phase"]) for e in self.compile()["later_errors"]})
        for field, value, code in (("prefab", "没给资料的", "DATA_MISSING"), ("x", "写错", "BAD_FIELD")):  # 这两种第 1 期也编不了
            plan["facilities"][1][field] = value
            self.write_plan(plan)
            with self.assertRaisesRegex(pe.Halt, code):
                self.compile()

    def test_a_facility_may_go_in_before_the_road_planned_for_the_next_phase(self):
        """先放下设施、平好场地，下一期再接门口的路：路编了就放行；路离得远或没编，照旧拦。"""
        plan = self.small_plan()
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 48, "depth": 48}, "flags": "RequireRoad"},
                                              "geometry": {"size": {"y": 5.0}}, "service": {}}
        plan["facilities"] = [{"id": "S", "phase": 2, "service": "subway_station", "prefab": "SubwayStation01", "place": "free",
                               "x": 300, "z": 400, "rotation": 0}]
        plan["phases"] = [*plan["phases"][:2], {**plan["phases"][1], "no": 3}]
        for z, refused in ((434, False), (480, True)):
            plan["nodes"] = [n for n in plan["nodes"] if n["id"] not in ("D1", "D2")] + [
                {"id": "D1", "x": 200, "z": z}, {"id": "D2", "x": 400, "z": z}]
            plan["links"] = [k for k in plan["links"] if k["id"] != "DOOR"] + [
                {"id": "DOOR", "phase": 3, "net": "road", "prefab": "Small Road", "from": "D1", "to": "D2"}]
            self.write_plan(plan)
            with self.subTest(z=z):
                if refused:
                    with self.assertRaises(pe.Halt) as caught:
                        self.compile(2)
                    self.assertIn("FACILITY_NO_ROAD", [e["code"] for e in caught.exception.reason])
                else:
                    self.compile(2)
                    self.assertEqual([s["source"] for s in self.order(2)["steps"] if s["expect"]["kind"] == "building"], ["S"])

    def test_an_error_of_this_phase_is_not_carried_off_by_a_later_road(self):
        """第 1 期主干路平着穿过快速路；第 2 期又有一条路接到同一个路口，整份校验会把错误记到第 2 期。"""
        plan = self.small_plan()
        plan["prefabs"]["Highway Oneway - 2 lanes"] = {"network": {"width": 16, "maxSlope": 0.1, "layers": "Road"}}
        at = {"HW": (300, 300), "HM": (600, 300), "HE": (900, 300), "AN": (600, 600), "AS": (600, 0), "LW": (300, 600)}
        plan["nodes"] += [{"id": key, "x": x, "z": z} for key, (x, z) in at.items()]
        plan["links"] += [{"id": key, "phase": no, "net": "road", "prefab": prefab, "from": a, "to": b} for key, no, prefab, a, b in (
            ("H1", 1, "Highway Oneway - 2 lanes", "HW", "HM"), ("H2", 1, "Highway Oneway - 2 lanes", "HM", "HE"),
            ("A1", 1, "Large Road", "AN", "HM"), ("A2", 1, "Large Road", "HM", "AS"), ("L9", 2, "Large Road", "LW", "HM"))]
        self.write_plan(plan)
        snapshot = self.city.snapshot(self.revision)
        whole = [(e["code"], e["phase"]) for e in pe.city_plan.validate(plan, snapshot, 1)["errors"]]
        self.assertIn(("EXPRESSWAY_AT_GRADE", 2), whole)
        self.assertNotIn(("EXPRESSWAY_AT_GRADE", 1), whole)
        with self.assertRaisesRegex(pe.Halt, "EXPRESSWAY_AT_GRADE"):
            self.compile()

    def test_later_roadworks_neither_hide_an_error_nor_slip_through(self):
        """现有快速路第 2 期才拆，第 1 期的路平着穿过它：整份校验看的是拆完的路网，查不出来。旧线位上第 2 期铺同名新路，由第 2 期来拦。"""
        cross = [[-600, -300], [0, -300]]
        plan = self.small_plan()
        plan["prefabs"]["Highway Twoway - 2 lanes"] = {"network": {"width": 24, "maxSlope": 0.1, "layers": "Road"}}
        plan["phases"] = [{"no": no, "name": f"第 {no} 期", "growth_window_hours": 0, "population_add_max": 500} for no in (1, 2)]
        work = {"id": "RW", "phase": 2, "action": "demolish", "segments": [
            {"prefab": "Highway Twoway - 2 lanes", "from": cross[0], "to": cross[1]}]}
        self.city.add_net("Highway Twoway - 2 lanes", [tuple(p) for p in cross])
        node = lambda key, x, z: {"id": key, "x": x, "z": z}
        plan["nodes"] += [node("C1", -300, 0), node("C2", -300, -600)]
        plan["links"].append({"id": "X", "phase": 1, "net": "road", "prefab": "Large Road", "from": "C1", "to": "C2"})
        plan["roadworks"] = [work]
        snapshot = self.city.snapshot(self.revision)
        self.write_plan(plan)
        self.assertNotIn("EXPRESSWAY_AT_GRADE", {e["code"] for e in pe.city_plan.validate(plan, snapshot, 1)["errors"]})
        with self.assertRaisesRegex(pe.Halt, "EXPRESSWAY_AT_GRADE"):
            self.compile()
        plan["links"].pop()
        plan["nodes"] += [node("T1", *cross[0]), node("T2", *cross[1])]
        plan["links"].append({"id": "SAME", "phase": 2, "net": "road", "prefab": "Highway Twoway - 2 lanes", "from": "T1", "to": "T2"})
        self.write_plan(plan)
        clash = lambda no: [e["phase"] for e in pe.city_plan.validate(plan, snapshot, no)["errors"] if e["code"] == "ROADWORK_CONFLICT"]
        self.assertEqual((clash(1), clash(2)), ([2], [2]))

    def test_hubs_and_big_facilities_are_listed_for_a_tia_ruling(self):
        plan = self.small_plan()
        services = {"University01": {"educationLevel": 4}, "Hospital01": {"patientCapacity": 500},
                    "MedicalClinic01": {"patientCapacity": 40}, "ElementarySchool01": {"educationLevel": 1}}
        plan["prefabs"].update({name: {"building": {"lotMeters": {"width": 48, "depth": 40}}, "service": service}
                                for name, service in services.items()})
        plan["facilities"] = [{"id": name, "phase": 1, "service": "public", "prefab": name, "place": "free",
                               "x": 60 + 100 * i, "z": 60, "rotation": 0} for i, name in enumerate(services)]
        self.write_plan(plan)
        listed = [w["ids"] for w in self.compile()["warnings"] if w["code"] == "TIA_APPLICABILITY"]
        self.assertEqual(listed, [["University01", "Hospital01"]])

    def test_stations_are_known_by_what_they_are_not_by_the_lines_that_stop(self):
        kinds = {"ST": ("subway_station", "SubwayStation01"), "RAIL": ("transit", "TrainStation01"), "CARGO": ("freight", "CargoTrainTerminal01"),
                 "AIR": ("airport", "InternationalAirport01"), "PORT": ("harbor", "Harbor01"), "PIER": ("ferry", "FerryStop01"),
                 "HUB": ("transit", "PublicTransportHub01"), "FAKE": ("subway_depot", "SubwayStation01"),  # 类别写成车辆段也免不掉
                 "SPACED": ("train_depot", "Train Station"), "UNI": ("education", "University01"), "HOS": ("healthcare", "RS_Hospital01"),  # 没有读数
                 "YARD": ("subway_depot", "SubwayYard01"), "BOATS": ("ferry", "FerryDepot01"), "BUSES": ("bus_depot", "BusDepot01"),
                 "POL": ("police", "PoliceStation01"), "PUMP": ("water", "WaterPumpingStation01"), "SUB": ("electricity", "TransformerStation02")}
        plan = {"facilities": [{"id": name, "phase": 1, "service": service, "prefab": prefab, "place": "free"} for name, (service, prefab) in kinds.items()]
                + [{"id": "B1", "phase": 1, "service": "bus", "place": "stop"}, {"id": "ODD", "phase": 1, "service": "odd", "prefab": "Odd", "place": "free"}],
                "transit": [{"id": "M", "stops": ["B1"], "depot": "YARD"}, {"id": "M2", "stops": ["B1"], "depot": "ST"}], "prefabs": {}, "proposal_id": "plan-a"}
        self.assertEqual(pe.consultation.tia_facilities(plan), ["ST", "RAIL", "CARGO", "AIR", "PORT", "PIER", "HUB", "FAKE", "SPACED", "UNI", "HOS"])
        # 登记里提到过的，类别认不出来也要判；别的期不算。
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"tia": [{"facility": "ODD", "result": "APPLICABLE"}]}), encoding="utf-8")
        self.assertEqual(pe.consultation.tia_due(plan, self.plan_path, [1]), ["ST", "RAIL", "CARGO", "AIR", "PORT", "PIER", "HUB", "FAKE", "SPACED", "UNI", "HOS", "ODD"])
        self.assertEqual(pe.consultation.tia_due(plan, self.plan_path, [2]), [])

    def test_a_station_without_a_valid_exemption_needs_a_receipt(self):
        plan = self.small_plan()
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 48, "depth": 40}}, "service": {}}
        plan["facilities"] = [{"id": "S1", "phase": 1, "service": "subway_station", "prefab": "SubwayStation01", "place": "free", "x": 100, "z": 60, "rotation": 0}]
        self.write_plan(plan)
        self.audit()
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        site = lambda x, radius=60: {"proposal_types": ["hub"], "junction_site": {"x": x, "z": 60, "radius": radius}}
        self.assertEqual((self.run_order()["code"], self.city.buildings), ("TIA_REQUIRED", []))  # 没登记
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"tia": [
            {"facility": "S1", "agent": "transit-rail-agent", "result": "APPLICABLE", "basis": "换乘站", "date": "2026-01-02T10:00:00"}]}), encoding="utf-8")
        for name, options, code in (("没有回执", {}, "TIA_REQUIRED"), ("只圈住中心", {"tia_receipt": self.receipt(**site(100, 12))}, "TIA_SITE_MISMATCH"), ("回执是高密住宅的", {"tia_receipt": self.receipt()}, "TIA_DENIED"),
                                    ("取样地块没盖住", {"tia_receipt": self.receipt(**site(900))}, "TIA_SITE_MISMATCH")):
            with self.subTest(name):
                self.assertEqual((self.run_order(**options)["code"], self.city.buildings), (code, []))
        self.assertEqual(self.run_order(tia_receipt=self.receipt(**site(100)))["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.buildings), 1)

    def test_the_mayor_can_build_one_named_hub_knowing_the_junctions_are_jammed(self):
        plan = self.small_plan()
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 48, "depth": 40}}, "service": {}}
        plan["facilities"] = [{"id": name, "phase": 1, "service": "subway_station", "prefab": "SubwayStation01", "place": "free", "x": x, "z": 60,
                               "rotation": 0} for name, x in (("S1", 100), ("S2", 200))]
        self.write_plan(plan)
        self.audit()
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        named = {"save_id": self.order()["save_id"], "proposal_id": "plan-a", "steps": ["S1"], "approved_by": "市长", "evidence": "直接建设！",
                 "date": "2026-01-02T20:15:00+09:00", "jammed_intersection_ids": ["J0_0_0"]}
        for name, change in (("换方案", {"proposal_id": "plan-b"}), ("换存档", {"save_id": "other"}), ("没点名", {"steps": []}),
                             ("没有原话", {"evidence": " "}), ("没写堵着的路口", {"jammed_intersection_ids": []})):
            with self.subTest(name):
                self.assertEqual((self.run_order(tia_known_jam={**named, **change})["code"], self.city.buildings), ("TIA_REQUIRED", []))
        out = self.run_order(tia_known_jam=named)
        self.assertEqual((out["code"], len(self.city.buildings)), ("TIA_REQUIRED", 1))  # S2 没点名，照旧拦
        self.assertEqual(out["tia_known_jam"]["S1"]["status"], "路口未通畅，市长知情照建")
        [built] = [step for step in self.order()["steps"] if step["op_id"] == "S1"]
        self.assertEqual((built["state"], built["result"]["tia"]["evidence"]), ("ok", "直接建设！"))
        self.next_revision()  # 重编后工单里仍查得到
        self.assertEqual(self.run_order()["tia_known_jam"]["S1"]["evidence"], "直接建设！")

    def test_a_known_jam_never_opens_high_density_housing(self):
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential High", "density": "high", "rect": [0, 0, 160, 80]}]))
        self.run_order()
        self.next_revision()
        [zone] = [step for step in self.order()["steps"] if step["tia"]]
        named = {"save_id": self.order()["save_id"], "proposal_id": "plan-a", "steps": [zone["op_id"], "Z1"], "approved_by": "市长", "evidence": "直接建设！",
                 "date": "2026-01-02T20:15:00+09:00", "jammed_intersection_ids": ["J0_0_0"]}
        self.assertEqual(self.run_order(tia_known_jam=named)["code"], "TIA_REQUIRED")
        self.assertNotIn("/build/zone", [path for path, _ in self.city.formal()])

    def test_a_registered_not_applicable_ruling_leaves_the_warning(self):
        plan = self.small_plan()
        plan["prefabs"]["University01"] = {"building": {"lotMeters": {"width": 48, "depth": 40}}, "service": {"educationLevel": 4}}
        place = {"phase": 1, "service": "education", "prefab": "University01", "place": "free", "z": 60, "rotation": 0}
        plan["facilities"] = [{"id": "U1", "x": 60, **place}, {"id": "U2", "x": 160, **place}]
        self.write_plan(plan)
        row = {"facility": "U1", "agent": "public-services-agent", "agent_id": "a1", "result": "NOT_APPLICABLE", "basis": "校门前路口不受影响",
               "date": "2026-01-02T10:00:00", "facility_sha256": pe.consultation.facility_digest(plan, plan["facilities"][0])}
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"tia": [row]}), encoding="utf-8")
        with patch.object(pe.consultation.agent_runs, "read", return_value=("public-services-agent", [(json.dumps(
                {"file_path": "plans/plan-a.parts/public-services-agent.json", "content": "{}"}), "")])):
            [warning] = [w for w in self.compile()["warnings"] if w["code"] == "TIA_APPLICABILITY"]
        self.assertEqual(warning["ids"], ["U2"])
        self.assertIn("还没登记", warning["message"])


class SaveTests(unittest.TestCase):
    def test_a_file_someone_is_reading_is_replaced_after_a_short_wait(self):
        for busy, saved in ((2, True), (99, False)):
            with self.subTest(busy=busy), tempfile.TemporaryDirectory() as folder:
                path, real, tries, waited = Path(folder) / "order.json", os.replace, [], []

                def replace(a, b):
                    tries.append(b)
                    if len(tries) <= busy:
                        raise PermissionError(13, "拒绝访问")
                    real(a, b)
                with patch.object(pe.os, "replace", replace), patch.object(pe.time, "sleep", waited.append):
                    if saved:
                        pe._save(path, {"steps": []})
                    else:
                        self.assertRaises(PermissionError, pe._save, path, {"steps": []})
                self.assertEqual((path.is_file(), len(waited) == len(tries) - 1), (saved, True))
                self.assertLess(sum(waited), 2)


class CheckpointTests(ExecutorCase):
    def test_checkpoint_reuses_scope_without_treating_city_health_as_a_veto(self):
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "EU Commercial Low", "density": "low",
                                           "rect": [0, 0, 160, 80]}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision(build_allowed=False, coverage_complete=False, build_blockers=["COVERAGE_INCOMPLETE"])
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["sent"]), ("AUDIT_BLOCKED", 0), stopped)
        self.audit(build_allowed=False, build_blockers=["NON_FORECAST_CRITICAL"],
                   critical_steps=["education"])
        done = self.run_order()
        self.assertEqual((done["code"], done["sent"]), ("PHASE_DONE", 1), done)
        self.assertEqual(done["city_audit"]["build_blockers"], ["NON_FORECAST_CRITICAL"])

    def test_bootstrap_lifelines_still_stop_residential_zoning(self):
        self.city.population = 0
        self.audit(build_scope="LIFELINES_FIRST", population=0, bootstrap_requirements=["electricity", "water"])
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential Low", "density": "low",
                                           "rect": [0, 0, 160, 80]}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision(build_scope="LIFELINES_FIRST", population=0, bootstrap_requirements=["electricity", "water"])
        stopped = self.run_order()
        self.assertIn(stopped["code"], ("LIFELINES_FIRST", "BRIDGE_BUILD_SCOPE"), stopped)
        self.assertEqual((stopped["op_id"], stopped["sent"]), ("Z1", 0), stopped)


class PreviewTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.start()

    def test_only_pass_goes_ahead_and_reason_is_kept(self):
        errors = [{"type": "OverlapExisting", "entity": {"index": 5, "prefab": "Clinic"}}]
        for verdict, code in (("needs_approval", "NEEDS_APPROVAL"), ("blocked", "PREVIEW_BLOCKED"),
                              ("nothing_generated", "PREVIEW_FAILED"), ("inconclusive", "PREVIEW_FAILED"), (None, "PREVIEW_FAILED")):
            self.city.preview = {"verdict": verdict, "ok": True, "errors": errors}
            result = self.run_order()
            self.assertEqual((result["code"], {k: v for k, v in result["reason"]["body"].items() if k != "input"}),
                             (code, self.city.preview))
        self.assertEqual(self.city.formal(), [])
        self.city.preview = {"verdict": "pass"}
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([path for path, _ in self.city.posts[-2:]], ["/build/preview/road/connect", "/build/road/connect"])

    def test_refused_preview_is_not_mistaken_for_an_old_bridge(self):
        self.city.preview = (404, {"error": "unknown network prefab 'Large Road'"})
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PREVIEW_FAILED")
        self.assertEqual(self.city.formal(), [])

    def test_old_bridge_needs_explicit_basis(self):
        self.city.has_preview = False
        self.assertEqual(self.run_order()["code"], "PREVIEW_UNAVAILABLE")
        self.assertEqual(self.run_order(without_preview=" ")["code"], "PREVIEW_UNAVAILABLE")
        self.assertEqual(self.city.formal(), [])
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(self.order()["steps"][0]["result"]["without_preview"], BASIS)

    def test_demolition_is_limited_to_the_approved_list(self):
        a, b, c = ({"index": i, "prefab": f"House {i}", "position": xz(10 * i, 0)} for i in (1, 2, 3))
        same_a = {**a, "index": 99, "prefab": "house 1"}  # 编号读档后会变
        preview = {"verdict": "needs_approval", "willDemolish": {"count": 2, "items": [same_a, b]}, "zoning": {"occupiedCells": 0}}
        approval = {"approved_by": "市长", "evidence": "对话", "items": [a, b]}

        def stops(preview: dict, approval: dict) -> None:
            self.city.preview = preview
            self.edit_order(lambda order: order["steps"][0].update(demolish_approval=approval))
            self.assertEqual(self.run_order()["code"], "NEEDS_APPROVAL")
            self.assertEqual(self.city.formal(), [])

        for bad in ({**approval, "items": [a]}, {**approval, "items": [a, c]}, {**approval, "items": [a, a]},
                    {"approved_by": "市长", "items": [a, b]}, {"approved_by": "市长", "evidence": "对话", "count": 2}):
            stops(preview, bad)
        for broken, code in (({"count": 21, "items": [a, b]}, "DEMOLISH_TRUNCATED"),  # 清单被截断
                             ({"count": 2, "items": [{**a, "position": None}, b]}, "DEMOLISH_UNREADABLE")):
            self.city.preview = {**preview, "willDemolish": broken}
            self.assertEqual(self.run_order()["code"], code)
            self.assertEqual(self.city.formal(), [])
        stops({**preview, "zoning": {"occupiedCells": 1}}, approval)
        stops({**preview, "result": {"deleted": [{**c, "building": True}], "deletedCount": 1}}, approval)
        self.city.preview = preview
        # 补缺口状态下，批准过也不拆。
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["road"], "prefabs": []}])
        self.assertEqual(self.run_order()["code"], "GAP_FILL_APPROVAL_REQUIRED")
        self.assertEqual(self.city.formal(), [])
        self.audit()
        # 只放行写明的那一步，下一步仍要请示。
        result = self.run_order()
        self.assertEqual((result["code"], result["op_id"]), ("NEEDS_APPROVAL", "L2#1"))
        self.assertEqual([q.get("allowDemolish") for _, q in self.city.formal()], ["true"])

    def test_demolition_receipt_with_39_buildings_is_counted_in_full(self):
        # 下一版桥拆除清单上限 200：39 栋一次列全，工单栋数等于实拆。
        houses = [{"index": i, "version": 1, "prefab": f"House {i}", "building": True, "position": xz(10 * i, 0)} for i in range(39)]
        preview = {"willDemolish": {"count": 39, "items": houses, "truncated": False},
                   "result": {"deleted": [*houses, None], "deletedCount": 40, "deletedTruncated": False},
                   "demolition": {"truncated": False}}
        objects, temps = pe._demolished(preview)
        self.assertEqual((len(objects), temps), (39, 1))

    def test_demolition_approval_does_not_reach_other_buildings_after_recompile(self):
        a, b = {"prefab": "House A", "position": xz(5, 5)}, {"prefab": "Tower Y", "position": xz(9, 5)}
        self.edit_order(lambda order: order["steps"][0].update(
            demolish_approval={"approved_by": "市长", "evidence": "拆 House A", "items": [a]}))
        self.city.preview = {"verdict": "needs_approval", "willDemolish": {"count": 1, "items": [b]}, "zoning": {"occupiedCells": 0}}
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "NEEDS_APPROVAL")
        self.assertEqual(self.city.formal(), [])

    def test_formal_refusal_to_demolish_stops(self):
        refusal = {"error": "would_demolish", "willDemolish": {"count": 1}}
        self.city.next = [lambda build: (409, refusal)]
        result = self.run_order()
        self.assertEqual((result["code"], result["reason"]["body"]), ("NEEDS_APPROVAL", refusal))
        self.assertNotIn("allowDemolish", self.city.formal()[0][1])


class ResumeTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.start()

    def test_timeout_but_built(self):
        self.city.next = [timeout(built=True)]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.formal()), 2)

    def test_timeout_without_a_site_readback_does_not_send_again(self):
        self.city.next = [timeout(built=False)]
        for _ in range(2):
            result = self.run_order()
            self.assertEqual(result["code"], "STEP_UNKNOWN", result)
            self.assertEqual(self.states(), {"L1#1": "unknown", "L2#1": "pending"})
            self.assertEqual(len(self.city.formal()), 1)
        self.assertEqual([s["attempts"] for s in self.order()["steps"]], [1, 0])

    def test_timeout_with_busy_tool_stops_then_recovers(self):
        def stuck(build):
            self.city.busy = True
            return timeout(built=False)(build)
        self.city.next = [stuck]
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.assertEqual(self.states(), {"L1#1": "unknown", "L2#1": "pending"})
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.assertEqual(len(self.city.formal()), 1)
        self.city.busy = False
        self.city.build(*self.city.formal()[0])  # 桥后来自己做完了
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.formal()), 2)

    def test_refusal_does_not_retry_and_preserves_native_response(self):
        for status, first, later in ((409, "STEP_UNKNOWN", "STEP_UNKNOWN"),
                                     (422, "REQUEST_REFUSED", "STEP_FAILED")):
            with self.subTest(status=status):
                self.setUp()
                refused = (status, {"error": "connect_road blocked by game validation (SteepSlope)", "applied": False})
                self.city.next = [lambda build: refused]
                result = self.run_order()
                self.assertEqual((result["code"], result["reason"]["response"]["body"]), (first, refused[1]))
                self.assertEqual(self.run_order()["code"], later)
                self.assertEqual(len(self.city.formal()), 1)

    def test_a_conflict_that_says_nothing_was_changed_is_settled_after_reading_the_site(self):
        words = "building the connection blocked by game validation (SteepSlope); nothing was changed"
        self.city.next = [lambda build: (409, {"error": words})]
        self.assertEqual(self.run_order()["code"], "REQUEST_REFUSED")
        self.assertEqual(self.states()["L1#1"], "failed")
        self.assertEqual(len(self.city.formal()), 1)
        for other in (words + " yet", "another build operation is in progress, retry shortly", "preview_interrupted: nothing was changed"):
            self.assertFalse(pe._definite_refusal({"status": 409, "body": {"error": other}}), other)

    def test_success_reply_without_result_on_site_is_not_repeated(self):
        self.city.next = [lambda build: {"built": True}]
        self.assertEqual(self.run_order()["code"], "READBACK_MISMATCH")
        self.assertEqual(self.run_order()["code"], "STEP_FAILED")
        self.assertEqual(len(self.city.formal()), 1)

    def test_killed_after_sending_does_not_send_again(self):
        def killed(build):
            self.assertEqual(self.states()["L1#1"], "sent")  # 发送前已落盘
            build()
            raise KeyboardInterrupt
        self.city.next = [killed]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([q["x1"] for _, q in self.city.formal()], ["-600.0", "0.0"])

    def test_limits_stop_between_steps(self):
        result = self.run_order(max_ops=1)
        self.assertEqual((result["code"], result["op_id"], result["ok"]), ("LIMIT_REACHED", "L2#1", True))
        self.assertEqual(self.run_order(max_seconds=0)["code"], "LIMIT_REACHED")
        self.assertEqual(len(self.city.formal()), 1)
        self.assertEqual(self.run_order(max_ops=1)["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.formal()), 2)

    def test_rolled_back_save_is_noticed(self):
        self.run_order(max_ops=1)
        self.city.nets.clear()
        self.city.frame -= 1
        self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
        self.assertEqual(self.verify()["recorded_ok_but_missing"], ["L1#1"])
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.nets), 2)

    def test_rolled_back_save_is_noticed_after_a_recompile_too(self):
        """重编后靠回读记为 ok 的步骤没有发送记录，读回旧档时同样要停。"""
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.city.nets.clear()
        self.city.frame -= 1
        self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.nets), 2)

    def test_ends_snapped_far_are_still_recognised(self):
        """路口偏了 7.5 m，桥把两端吸过去，整条路跟着横移；首次、重编后和核对都要认得。"""
        self.city.native = [{"start": xz(-3400, 7.5), "end": xz(-600, 7.5)}, {"start": xz(0, 7.5), "end": xz(0, 900)},
                            {"start": xz(480, 7.5), "end": xz(480, 900)}]
        for has_preview in (True, False):
            with self.subTest(has_preview=has_preview):
                self.city.nets.clear()
                self.city.posts.clear()
                self.city.has_preview = has_preview
                self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
                self.next_revision()
                self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
                self.assertEqual(len(self.city.formal()), 2)
                self.assertTrue(self.verify()["complete"])
                self.city.nets.clear()
                self.city.frame -= 1
                self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
                self.next_revision()

    def test_road_that_joins_nothing_is_not_accepted(self):
        self.city.native = []  # 方案接的是地图自带高速，现场却没有
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["reason"]["ends"]), ("NOT_JOINED", [[-600, 0]]))
        self.assertEqual(self.city.formal(), [])  # 预演就看得出来，不动工
        self.city.has_preview = False
        for _ in range(2):
            stopped = self.run_order(without_preview=BASIS)
            self.assertEqual((stopped["code"], stopped["op_id"]), ("NOT_JOINED", "L1#1"))
        self.assertEqual(len(self.city.formal()), 1)
        found = self.verify()
        self.assertEqual((found["complete"], found["unjoined"]), (False, {"L1#1": [[-600, 0]]}))
        self.city.native = [{"start": xz(-3400, 0), "end": xz(-600, 0)}]  # 人工接通
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertTrue(self.verify()["complete"])


class NeighbourTests(ExecutorCase):
    """同名设施贴邻时，各认各的。"""

    def pair(self, prefab: str, place: str, gap: float, phases: tuple = (1, 1), depth: float = 32) -> dict:
        plan = self.small_plan()
        plan["prefabs"][prefab] = {"building": {"lotMeters": {"width": gap, "depth": depth}}, "placement": {"offset": {"z": -4}},
                                   "service": {"sewageCapacity": 1}}
        plan["phases"][1]["growth_window_hours"] = 0
        z = -500 if place == "shoreline" else -100
        plan["facilities"] = [{"id": f"S{i}", "phase": phase, "service": "sewage", "prefab": prefab, "place": place, "rotation": 0,
                               "x": 100 + i * gap, "z": z} for i, phase in enumerate(phases, 1)]
        return plan

    def test_both_get_built(self):
        lost = [timeout(built=True)] * 2
        for prefab, place, gap, drift, replies in (
                ("SewageOutlet01", "shoreline", 24, 0, []), ("SewageOutlet01", "shoreline", 24, 14, []),
                ("SewageOutlet01", "shoreline", 24, 14, lost), ("SmallPlant01", "free", 16, 0, [])):
            with self.subTest(place=place, drift=drift, timeouts=len(replies)):
                self.city, self.revision = FakeCity(), self.revision + 1
                self.city.drift = drift
                self.audit()
                self.start(self.pair(prefab, place, gap))
                self.assertEqual(self.run_order(max_ops=2)["code"], "LIMIT_REACHED")  # 两条路
                self.city.next = list(replies)
                self.assertEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual(len(self.city.formal()), 4)
                self.assertEqual(len(self.city.buildings), 2)
                self.next_revision()
                self.assertEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual(len(self.city.buildings), 2)
                self.city.buildings.pop(0)
                self.assertEqual((self.verify()["missing"], self.verify()["complete"]), (["S1"], False))

    def test_a_building_outside_the_plan_one_lot_away(self):
        self.city.buildings.append({"prefab": "SmallPlant01", "position": xz(100, -100)})  # 离 S1 正好 16 m
        self.start(self.pair("SmallPlant01", "free", 16))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.buildings), 3)

    def test_an_earlier_phase_does_not_stand_in(self):
        self.city.drift = 14
        self.start(self.pair("SewageOutlet01", "shoreline", 24, phases=(1, 2)))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.revision = 2
        self.audit()
        self.compile(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual(len(self.city.buildings), 2)


class JoinTests(ExecutorCase):
    def test_which_ends_must_meet_something(self):
        """相接的路、同名管线要接上；不同名的管线碰不到一起，断头不用接。"""
        plan = self.small_plan()
        plan["nodes"] += [{"id": f"P{i}", "x": 100 * i, "z": 60} for i in range(4)]
        for name in ("Water Pipe", "Sewage Pipe"):
            plan["prefabs"][name] = {"network": {"width": 2, "maxSlope": 0.2}}
        plan["links"] += [{"id": f"W{i}", "phase": 1, "net": "pipe", "prefab": prefab, "from": f"P{i}", "to": f"P{i + 1}"}
                          for i, prefab in enumerate(("Water Pipe", "Water Pipe", "Sewage Pipe"))]
        self.start(plan)
        self.assertEqual({s["op_id"]: s["joins"] for s in self.order()["steps"] if "joins" in s},
                         {"L1#1": [0], "L2#1": [0], "W0#1": [], "W1#1": [0], "W2#1": []})
        self.run_order(max_ops=2)
        self.next_revision()  # 自己修的路进了快照，也不能当成别人的路来要求断头相接
        self.assertEqual({s["op_id"]: s["joins"] for s in self.order()["steps"]}["L2#1"], [0])


    def collinear(self, *pieces: list) -> None:
        """L1、L2 同名、共线。建完 L2 时，游戏把两段合并后按 pieces 重新切分。"""
        plan = self.small_plan()
        plan["links"][1].update({key: plan["links"][0][key] for key in ("prefab", "class")})
        self.start(plan)

        def resplit(build):
            reply = build()
            self.city.nets.clear()
            for piece in pieces:
                self.city.add_net("Large Road", piece)
            return reply
        self.city.next = [lambda build: build(), resplit]

    def test_two_like_roads_fused_and_cut_elsewhere_are_still_joined(self):
        self.collinear([(-600, 0), (-70, 0)], [(-70, 0), (60, 0)], [(60, 0), (480, 0)])
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.city.add_net("Water Pipe", [(0, 5), (0, 90)])  # 接点旁边的管线断头不算没接上
        found = self.verify()
        self.assertEqual((found["unjoined"], found["unmet"], found["islands"], found["complete"]), ({}, [], [], True), found)

    def test_the_short_end_of_a_fused_road_still_counts_as_its_own_step(self):
        # 三段主干路合成两段，切点在第一段里；第三段的端头接着一条次干路。
        plan = self.small_plan()
        plan["nodes"] += [{"id": "N4", "x": 540, "z": 0}, {"id": "S", "x": 540, "z": 200}]
        plan["links"][1].update({key: plan["links"][0][key] for key in ("prefab", "class")})
        plan["links"] += [{**plan["links"][1], "id": "L3", "from": "N3", "to": "N4"},
                          {"id": "C", "phase": 1, "net": "road", "prefab": "Medium Road", "from": "N4", "to": "S"}]
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.city.nets.clear()
        for prefab, piece in (("Large Road", [(-600, 0), (300, 0)]), ("Large Road", [(300, 0), (540, 0)]), ("Medium Road", [(540, 0), (540, 200)])):
            self.city.add_net(prefab, piece)
        found = self.verify()
        self.assertEqual((found["unjoined"], found["unmet"]), ({}, []), found)

    def test_a_gap_or_a_road_going_elsewhere_is_still_not_joined(self):
        # 第二例：路从接点穿过去了，但延伸的方向不是 L2；L2 自己离接点还差 7 m。
        for name, pieces in (("中间断开", [[(-600, 0), (-7, 0)], [(7, 0), (480, 0)]]),
                             ("断开处上方有同名高架穿过", [[(-600, 0), (0, 0)], [(12, 0), (480, 0)], [(-80, 1), (80, 1)]]),
                             ("穿过去的不是要接的那条", [[(-600, 0), (0, 0), (0, 0), (30, 30)], [(7, 0), (480, 0)]])):
            with self.subTest(name):
                self.setUp()
                self.collinear(*pieces)
                self.assertEqual(self.run_order()["code"], "NOT_JOINED")


    def test_a_road_on_the_planned_line_counts_even_if_the_receipt_names_the_junction_centre(self):
        """回执给的是路口中心，实路从路口边起、和方案一致：算建成。真的偏开了仍要停。"""
        for name, start, code in (("和方案一致", (0, 0), "PHASE_DONE"), ("偏开 14 m", (0, 14), "READBACK_MISMATCH")):
            with self.subTest(name):
                self.setUp()
                self.start(self.small_plan())

                def shifted(build):
                    reply = build()
                    self.city.nets[-1:] = []
                    self.city.add_net("Small Road", [start, (480, start[1])])
                    reply["start"]["position"] = xz(-3.9, -6.9)
                    return reply
                self.city.next = [lambda build: build(), shifted]
                done = self.run_order()
                self.assertEqual(done["code"], code, done)
                if code == "PHASE_DONE":  # 归属和接合也按实路认，不再报应接未接
                    found = self.verify()
                    self.assertEqual((found["unmet"], found["islands"], found["complete"]), ([], [], True), found)

    def test_like_tracks_fused_by_the_game_are_joined_and_not_sent_again(self):
        """轨道步骤只记哪一端要接、不记接谁。合成一段算接上；接点处断开的照旧拦下，接通后原样续办。"""
        whole = [[(-600, 60), (480, 60)]]
        for name, pieces, code in (("合成一段", whole, "PHASE_DONE"),
                                   ("中间断开", [[(-600, 60), (-7, 60)], [(7, 60), (480, 60)]], "NOT_JOINED")):
            with self.subTest(name):
                self.setUp()
                plan = self.small_plan()
                plan["prefabs"]["Twoway Subway Track"] = {"network": {"width": 8, "maxSlope": 0.05}}
                plan["nodes"] += [{"id": f"T{i}", "x": x, "z": 60} for i, x in enumerate((-600, 0, 480))]
                plan["links"] = [{"id": f"M{i}", "phase": 1, "net": "track", "prefab": "Twoway Subway Track",
                                  "from": f"T{i}", "to": f"T{i + 1}"} for i in range(2)]
                self.start(plan)
                self.assertEqual([(s["joins"], "joins_to" in s) for s in self.order()["steps"] if "joins" in s], [([], False), ([0], False)])

                def lay(drawn):
                    self.city.nets.clear()
                    for piece in drawn:
                        self.city.add_net("Twoway Subway Track", piece)

                def fused(build):
                    reply = build()
                    lay(pieces)
                    return reply
                self.city.next = [lambda build: build(), fused]
                done = self.run_order()
                self.assertEqual(done["code"], code, done)
                lay(whole)
                self.assertEqual((self.run_order()["code"], len(self.city.formal())), ("PHASE_DONE", 2))


class ChangedPlanTests(ExecutorCase):
    def test_moved_facility_leaves_the_old_one_on_record(self):
        plan = self.small_plan(facilities=[{"id": "GB", "phase": 1, "service": "garbage", "prefab": "Landfill01",
                                            "place": "free", "rotation": 0, "x": 100, "z": 60}])
        plan["phases"][0]["growth_window_hours"] = 0
        plan["prefabs"]["Landfill01"] = {"building": {"lotMeters": {"width": 40, "depth": 40}}, "service": {"garbageCapacity": 1}}
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.next_revision()  # 没有施工就又编一次，建过的记录不能丢
        plan["facilities"][0]["x"] = 300
        plan["nodes"][2]["x"] = 600  # L2 顺着原线延长：旧段落在新线上，不算遗留
        self.city.nets.pop()
        self.write_plan(plan)
        self.assertEqual(self.next_revision()["orphaned"], ["GB@r3"])
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.assertEqual(self.next_revision()["orphaned"], ["GB@r3"])
        done = self.run_order()
        self.assertEqual((done["code"], done["orphaned"]), ("PHASE_DONE", ["GB@r3"]))
        found = self.verify()
        self.assertEqual((found["complete"], found["orphaned"], found["missing"]), (False, ["GB@r3"], []))
        old = self.city.buildings.pop(0)  # 市长决定拆掉旧的
        self.assertTrue(self.verify()["complete"])
        # 又改回原处：旧位置重新属于方案，遗留的换成后来那座。
        self.city.buildings.append(old)
        plan["facilities"][0]["x"] = 100
        self.write_plan(plan)
        self.assertEqual(self.next_revision()["orphaned"], ["GB@r5"])

    def test_changed_plan_voids_the_old_tia_receipt(self):
        plan = self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential High", "density": "high", "rect": [0, 0, 160, 80]}])
        self.start(plan)
        old = self.receipt()
        plan["zones"][0]["rect"] = [0, 0, 480, 480]
        self.start(plan)  # 未开工，同一 revision 可以重编
        self.run_order()
        self.next_revision()
        receipt = {**old, "identity": self.receipt()["identity"]}
        self.assertEqual(self.run_order(tia_receipt=receipt)["code"], "TIA_PLAN_MISMATCH")
        # 480×480 盖不止 1 个街坊，照旧填 1 也不行。
        self.assertEqual(self.run_order(tia_receipt=self.receipt())["code"], "TIA_HOUSING_MISMATCH")
        self.assertNotIn("/build/zone", [path for path, _ in self.city.formal()])


class GapFillRunTests(ExecutorCase):
    """用正常入口走一遍补缺口，验证路和管线能修、别的照拦。"""

    def test_lifelines_can_be_joined_up_while_the_audit_is_red(self):
        self.audit(build_allowed=False, build_scope="LIFELINES_FIRST", gap_fill_allowed=True, build_blockers=["NON_FORECAST_CRITICAL"],
                   gap_fill=[{"facilities": ["electricity"], "prefabs": ["WindTurbine01"]}])
        self.start(sample())
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision(build_allowed=False, gap_fill_allowed=True,
                           gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        stopped = self.run_order()  # 学校补上，划区仍拦
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_APPROVAL_REQUIRED", "Z1", 1))

    def test_road_a_listed_facility_stands_on(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "roadside", "link": "L1", "side": "left", "t": 0.5}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_APPROVAL_REQUIRED", "L2#1", 1))
        self.assertEqual(stopped["reason"]["op"], "L2#1")

    def test_road_works_for_a_red_light_need_the_mayor_to_name_them(self):
        red = {"build_allowed": False, "traffic_fix_allowed": True, "traffic_fix": [{"key": "SHORT_LINK_SPILLBACK_RISK"}]}
        self.audit(**red)
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential Low", "density": "low", "rect": [0, 0, 160, 80]}]))
        allow = {"save_id": "sample-plan-save", "revision": self.revision, "approved_by": "市长", "evidence": "聊天记录",
                 "codes": ["SHORT_LINK_SPILLBACK_RISK"], "steps": ["L1"]}
        for name, change in (("没点名修哪条", {"steps": []}), ("点的是别的路", {"steps": ["L2"]}), ("针对别的红灯", {"codes": ["X"]}),
                             ("上一轮的批准", {"revision": 0}), ("没有依据", {"evidence": ""})):
            with self.subTest(name):
                stopped = self.run_order(gap_fill_approval={**allow, **change})
                self.assertEqual((stopped["code"], stopped["sent"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", 0))
                self.assertEqual(stopped["reason"]["op"], "L1#1")
        stopped = self.run_order(gap_fill_approval=allow)  # 只批了 L1，修完停在 L2
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", "L2#1", 1))
        stopped = self.run_order(gap_fill_approval={**allow, "steps": ["L2#1"]})
        self.assertEqual((stopped["code"], stopped["sent"]), ("CHECKPOINT", 1))

    def test_only_road_works_pass_as_traffic_fixes(self):
        summary = {**VALID_AUDIT, "build_allowed": False, "build_scope": "NORMAL", "traffic_fix_allowed": False,
                   "traffic_fix": [{"key": "K"}]}
        approval = {"steps": ["A"], "codes": ["K"]}
        for route, work, ok in (("/build/road/connect", "road", True), ("/build/place", "road", True),
                                ("/build/place", "education", False), ("/build/road/connect", "track", False),
                                ("/build/road/connect", "pipe", False), ("/build/zone", "zone", False),
                                ("/transit/lines/create", "transit_line", False), ("/sim/run", "sim", False)):
            step = {"op_id": "A#1", "source": "A", "route": route, "work": work, "params": {}, "hosts": []}
            with self.subTest(route=route, work=work):
                self.assertIs(pe._is_traffic_fix(summary, step, approval), ok)
                self.assertFalse(pe._is_traffic_fix(summary, step, {"steps": ["different"], "codes": ["K"]}))
                self.assertFalse(pe._is_traffic_fix(summary, step, {"steps": ["A"], "codes": ["different"]}))

    def test_approved_demolition_is_part_of_a_traffic_fix_but_not_of_gap_filling(self):
        house = {"prefab": "House A", "position": {"x": 60, "y": 0, "z": 0}, "building": True}
        self.city.preview = {"verdict": "needs_approval", "willDemolish": {"count": 1, "items": [house]}, "zoning": {"occupiedCells": 0}}
        self.start(self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                                "place": "roadside", "link": "L1", "side": "left", "t": 0.5}]))
        self.edit_order(lambda order: order["steps"][0].update(
            demolish_approval={"approved_by": "市长", "evidence": "聊天记录", "items": [house]}))
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["sent"]), ("GAP_FILL_ONLY", 0))
        self.audit(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "K"}])
        stopped = self.run_order(gap_fill_approval=self.gap_approval(codes=["K"], steps=["L1"]))
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", "L2#1", 1))
        self.assertEqual(self.city.formal()[-1][1]["allowDemolish"], "true")

    def test_a_road_in_both_lists_is_a_traffic_fix_once_named(self):
        summary = {"build_allowed": False, "build_scope": "NORMAL", "traffic_fix_allowed": True, "traffic_fix": [{"key": "K"}],
                   "gap_fill_allowed": True, "gap_fill": [{"key": "G", "facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}]}
        step = {"op_id": "L1#1", "source": "L1", "route": "/build/road/connect", "work": "road", "params": {}, "hosts": ["ElementarySchool01"]}
        for approval, traffic in ((None, False), ({"codes": ["G"], "steps": ["L1"]}, False), ({"codes": ["G", "K"], "steps": ["L2"]}, False),
                                  ({"codes": ["G", "K"], "steps": ["L1"]}, True)):
            with self.subTest(approval=approval):
                self.assertIs(pe._is_traffic_fix(summary, step, approval), traffic)

    def test_green_audit_with_no_incident_does_not_authorize_a_fake_traffic_code(self):
        self.start()
        self.audit(build_allowed=True, traffic_fix=[])
        forged = self.gap_approval(codes=["NOT-A-REAL-INCIDENT"], steps=["L1"])
        result = self.run_order(gap_fill_approval=forged)
        self.assertEqual((result["code"], result["op_id"], result["sent"], self.city.formal()),
                         ("TRAFFIC_FIX_APPROVAL_REQUIRED", "L1#1", 0, []), result)

    def test_a_free_standing_facility_cannot_claim_a_road(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "free", "x": 300, "z": 400, "rotation": 0, "link": "L1"}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_APPROVAL_REQUIRED", "L1#1", 0))

    def test_each_round_needs_its_own_approval(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "roadside", "link": "L1", "side": "left", "t": 0.5}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill_finance_check=True,
                   gap_fill=[{"key": "service:primary_school", "facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        for name, approval in (("没有批准", self.gap_approval(approved_by=None)),
                               ("批准的是别的缺口", self.gap_approval(codes=["service:clinic"], cost_note="1")),
                               ("上一轮的批准", self.gap_approval(revision=0, cost_note="1")),
                               ("没有批准人", self.gap_approval(approved_by="", cost_note="1")),
                               ("有限资金没写造价", self.gap_approval())):
            with self.subTest(name):
                stopped = self.run_order(gap_fill_approval=approval)
                self.assertEqual((stopped["code"], stopped["sent"]), ("GAP_FILL_APPROVAL_REQUIRED", 0))
                self.assertEqual(stopped["reason"]["op"], "L1#1")
        self.assertEqual(self.run_order(gap_fill_approval=self.gap_approval(cost_note="造价 5 万，月维护 2 千"))["sent"], 1)

    def test_old_bridge_never_fills_gaps_unpreviewed(self):
        self.audit(build_allowed=False, gap_fill_allowed=True, build_scope="LIFELINES_FIRST",
                   gap_fill=[{"facilities": ["electricity"], "prefabs": ["WindTurbine01"]}])
        self.city.has_preview = False
        self.start(self.small_plan())
        stopped = self.run_order(without_preview=BASIS)
        self.assertEqual((stopped["code"], stopped["sent"]), ("PREVIEW_UNAVAILABLE", 0))
        self.assertIn("须用原生真预演", stopped["reason"])


class LineNameTests(ExecutorCase):
    def test_slash_in_a_line_name(self):
        plan = self.small_plan(facilities=[
            {"id": f"B{i}", "phase": 1, "service": "bus", "place": "stop", "link": "L1", "side": "right", "t": 0.3 * i} for i in (1, 2)],
            transit=[{"id": "T", "phase": 1, "type": "bus", "name": "M1/M2 环线", "stops": ["B1", "B2"]}])
        self.start(plan)
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "CHECKPOINT")
        self.next_revision()
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual([line["name"] for line in self.city.lines], ["M1/M2 环线"])


class TransitPreviewTests(ExecutorCase):
    STOP, LINE = "/transit/stops/place", "/transit/lines/create"

    def start_line(self, depot: bool = True) -> None:
        """路已修完、过了检查点，下一步是第一个站牌。"""
        plan = self.small_plan(facilities=[
            {"id": f"B{i}", "phase": 1, "service": "bus", "place": "stop", "link": "L1", "side": "right", "t": 0.3 * i} for i in (1, 2)] + [
            {"id": "BD", "phase": 1, "service": "bus_depot", "prefab": "BusDepot01", "place": "roadside", "link": "L2", "side": "left", "t": 0.5}],
            transit=[{"id": "T", "phase": 1, "type": "bus", "stops": ["B1", "B2"], **({"depot": "BD"} if depot else {})}])
        self.city, self.revision = FakeCity(), self.revision + 1
        self.audit()
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.posts.clear()

    def refused(self, code: str, op_id: str, unsent: str, **options) -> dict:
        stopped = self.run_order(**options)
        self.assertEqual((stopped["code"], stopped["op_id"]), (code, op_id), stopped)
        self.assertNotIn(unsent, [path for path, _ in self.city.formal()])
        return stopped

    def test_each_step_is_previewed_then_built(self):
        self.start_line()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        sent = [path.replace("/build/preview/transit", "预演 /transit") for path, _ in self.city.posts if "/transit/" in path]
        self.assertEqual(sent, [f"预演 {self.STOP}", self.STOP] * 2 + [f"预演 {self.LINE}", self.LINE])
        self.assertEqual(self.order()["steps"][-1]["result"]["preview"]["line"]["depotsOfThisType"], 1)
        self.assertTrue(self.verify()["complete"])

    def test_blocked_line_leaves_the_stops_done(self):
        self.start_line()
        self.assertEqual(self.run_order(max_ops=3)["code"], "LIMIT_REACHED")
        self.city.preview = {"verdict": "blocked", "line": {"badLegCount": 1, "badLegs": [{"leg": 2, "state": "no_path"}]}}
        stopped = self.refused("PREVIEW_BLOCKED", "T", self.LINE)
        self.assertEqual(stopped["reason"]["body"]["line"]["badLegs"][0]["leg"], 2)
        self.assertEqual({op: self.states()[op] for op in ("B1", "B2", "BD", "T")}, {"B1": "ok", "B2": "ok", "BD": "ok", "T": "pending"})

    def test_passed_preview_still_has_to_match_the_plan(self):
        self.start_line()
        self.city.stop_shift = 9
        self.assertEqual(self.refused("STOP_OFF_TARGET", "B1", self.STOP)["sent"], 0)
        self.city.stop_shift = 7
        self.assertEqual(self.run_order(max_ops=3)["code"], "LIMIT_REACHED")
        self.city.one_stop = True
        self.assertEqual(len(self.refused("STOPS_COLLAPSED", "T", self.LINE)["reason"]["stops"][0]), 2)
        self.city.one_stop, self.city.depots = False, 0
        self.refused("LINE_NO_DEPOT", "T", self.LINE)
        self.city.depots = None  # 回执不完整
        self.refused("PREVIEW_FAILED", "T", self.LINE)
        self.city.depots = 1
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_receipt_without_the_stop_block_is_not_a_pass(self):
        self.start_line()
        with patch.object(self.city, "post", lambda path, q: {"verdict": "pass"}):
            self.refused("PREVIEW_FAILED", "B1", self.STOP)

    def test_line_without_a_planned_depot_goes_ahead(self):
        self.start_line(depot=False)
        self.city.depots = 0
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_bridges_without_these_previews_keep_the_mayors_way_in(self):
        for old in (True, False):  # 旧桥；有真预演但还不含公交的上一版新桥
            with self.subTest(old=old):
                self.start_line()
                self.city.has_preview = not old
                self.city.unlisted = {f"/build/preview{path}" for path in (self.STOP, self.LINE)}
                self.refused("PREVIEW_UNAVAILABLE", "B1", self.STOP)
                self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")

    def test_old_bridge_may_still_fill_a_bus_gap(self):
        """体检有严重问题时，补公交站照旧凭依据施工；会拆房的放置照旧要有预演。"""
        self.start_line()
        self.city.has_preview = False
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[
            {"facilities": ["bus_stop"], "prefabs": ["EU_BusStop01"]}, {"facilities": ["bus_depot"], "prefabs": ["BusDepot01"]}])
        stopped = self.run_order(without_preview=BASIS)
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("PREVIEW_UNAVAILABLE", "BD", 2))
        self.assertIn("须用原生真预演", stopped["reason"])


class NewBridgeCase(ExecutorCase):
    """有成片路网接口的桥。这种桥要求基准档登记过，每次施工前替当前工单登记。"""

    def setUp(self) -> None:
        super().setUp()
        self.new_city()

    def new_city(self) -> None:
        """换一座空城，工单从头编。"""
        shutil.rmtree(self.dir / "work-orders", ignore_errors=True)
        self.city, self.revision = FakeCity(), 1
        self.audit()
        self.city.session = {"loadGeneration": 1, "sessionGuid": "guid-A"}
        self.city.saves = [{"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}]

    def run_order(self, phase: int = 1, **options) -> dict:
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(exist_ok=True)
        slot = {**{key: self.order(phase)[key] for key in ("save_id", "synthetic", "wo_id", "revision")},
                "saved_at": self.city.saves[0]["lastModified"], "session_guid": "guid-A"}
        ledger.write_text(json.dumps({"cities": {}, "slots": {SLOT: slot}, "pending": None, "history": []}), encoding="utf-8")
        return super().run_order(phase, **options)

    def batches(self) -> list[list[str]]:
        return [[seg["id"] for seg in q["segments"]] for path, q in self.city.formal() if path == "/build/network"]

    def singles(self) -> int:
        return sum(path == "/build/road/connect" for path, _ in self.city.formal())


class BatchTests(NewBridgeCase):
    def grid_plan(self) -> dict:
        """两条接高速的路，加一个 1×1 的网格，共 5 段，都在一批里。"""
        plan = self.small_plan()
        plan["grids"] = [{"id": "G", "phase": 1, "origin": [0, 0], "angle_deg": 0, "xs": [0, 160], "zs": [0, 160], "minor": "Small Road"}]
        plan["links"] = plan["links"][:1]
        return plan

    def start_grid(self) -> list[str]:
        self.start(self.grid_plan())
        return list(self.states())

    def test_same_result_as_one_by_one(self):
        results = []
        for no_batch in (False, True):
            self.new_city()
            self.start(sample())
            self.assertEqual(self.run_order(no_batch=no_batch)["code"], "CHECKPOINT")
            if not no_batch:
                self.assertEqual(([len(b) for b in self.batches()], self.singles()), ([3, 26], 0))
                self.assertEqual(self.order()["steps"][5]["result"]["batch"]["size"], 26)
            else:
                self.assertEqual((self.batches(), self.singles()), ([], 29))
            results.append((self.states(), self.verify(), [(n["prefab"], n["start"], n["end"], n["curve"]) for n in self.city.nets]))
            self.assertEqual(self.verify()["unjoined"], {})
            self.next_revision()
            self.assertEqual(self.run_order(no_batch=no_batch)["code"], "PHASE_DONE")  # 重编后修过的路不再发
            self.assertEqual(self.singles() + sum(map(len, self.batches())), 29)
            self.next_revision(2)
            self.assertEqual(self.run_order(2, no_batch=no_batch)["code"], "CHECKPOINT")
            self.assertEqual(len(self.city.nets), 42)
        self.assertEqual(results[0], results[1])

    def test_request_carries_control_points_heights_and_snap(self):
        step = {"op_id": "A#1", "params": {"prefab": "P", "x1": 1, "z1": 2, "x2": 3, "z2": 4, "cx": 5, "cz": 6, "e1": 0, "e2": 9, "snap": 3}}
        self.assertEqual(pe._segment(step), {
            "id": "A#1", "prefab": "P", "start": {"x": 1, "z": 2, "elev": 0}, "end": {"x": 3, "z": 4, "elev": 9},
            "controls": [{"x": 5, "z": 6}], "snap": 3})

    def test_bridge_without_the_endpoint_goes_one_by_one(self):
        for has_session in (True, False):
            with self.subTest(has_session=has_session):
                self.new_city()
                self.city.has_network = False
                if not has_session:
                    self.city.session = None
                ops = self.start_grid()
                self.assertEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual((self.batches(), self.singles()), ([], len(ops)))
                self.assertEqual([s["attempts"] for s in self.order()["steps"]], [1] * len(ops))
                tried = sum(path == "/build/preview/network" for path, _ in self.city.posts)
                self.assertEqual(tried, 1 if has_session else 0)  # 没有 session 的旧桥，连试探都不发

    def test_another_404_is_not_an_old_bridge(self):
        self.start_grid()
        with patch.object(self.city, "network", lambda *_, **__: (404, {"error": "unknown_prefab"})):
            self.assertEqual(self.run_order()["code"], "PREVIEW_FAILED")
        self.assertEqual(self.city.formal(), [])

    def test_no_reply(self):
        for built in (True, False):
            with self.subTest(built=built):
                self.new_city()
                ops = self.start_grid()
                self.city.next = [timeout(built)]
                for _ in range(2):
                    result = self.run_order()
                    self.assertEqual(result["code"], "PHASE_DONE" if built else "STEP_UNKNOWN", result)
                    self.assertEqual(self.batches(), [ops])
                self.assertEqual({s["attempts"] for s in self.order()["steps"]}, {1})
                self.assertEqual(len(self.city.nets), len(ops) if built else 0)

    def test_batch_conflict_preserves_reason_without_resending(self):
        ops = self.start_grid()
        refused = (409, {"error": "network_incomplete", "applied": False})
        self.city.next = [lambda build: refused]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["reason"]["response"]["body"], stopped["sent"]),
                         ("STEP_UNKNOWN", refused[1], 1), stopped)
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.assertEqual((self.city.nets, self.singles()), ([], 0))
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.assertEqual(self.batches(), [ops])

    def test_unknown_batch_is_settled_only_if_the_whole_batch_is_on_site(self):
        for recompile in (False, True):
            for built in (True, False):
                with self.subTest(recompile=recompile, built=built):
                    self.new_city()
                    ops = self.start_grid()

                    def stuck(build):
                        self.city.busy = True
                        return timeout(built)(build)
                    self.city.next = [stuck]
                    for _ in range(2):
                        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
                        self.assertEqual({self.states()[op] for op in ops}, {"unknown"})
                    self.assertEqual(len(self.batches()), 1)
                    self.city.busy = False
                    if recompile:
                        self.next_revision()
                        self.assertIn(f"@r{self.revision - 1}/", self.order()["steps"][0]["result"]["batch"]["id"])
                    result = self.run_order()
                    self.assertEqual(result["code"], "PHASE_DONE" if built else "STEP_UNKNOWN", result)
                    self.assertEqual({self.states()[op] for op in ops}, {"ok" if built else "unknown"})
                    self.assertEqual((self.batches(), self.singles()), ([ops], 0))
                    self.assertEqual(len(self.city.nets), len(ops) if built else 0)

    def test_killed_around_the_send(self):
        for built in (False, True):
            for recompile in (False, True):
                with self.subTest(built=built, recompile=recompile):
                    self.new_city()
                    ops = self.start_grid()
                    self.city.next = [killed(built)]
                    with self.assertRaises(KeyboardInterrupt):
                        self.run_order()
                    self.assertEqual({self.states()[op] for op in ops}, {"sent"})  # 发送前整批已落盘
                    if recompile:
                        self.next_revision()
                    result = self.run_order()
                    self.assertEqual(result["code"], "PHASE_DONE" if built else "STEP_UNKNOWN", result)
                    self.assertEqual({self.states()[op] for op in ops}, {"ok" if built else "unknown"})
                    self.assertEqual((self.batches(), self.singles(), len(self.city.nets)), ([ops], 0, len(ops) if built else 0))

    def test_older_save_after_a_batch(self):
        ops = self.start_grid()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.city.nets.clear()
        self.city.frame -= 1
        self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.batches(), [ops] * 2)
        ids = {s["result"]["batch"]["id"] for s in self.order()["steps"]}
        self.assertEqual(ids, {f"plan-a-p1@r{self.revision}/{ops[0]}/1"})
        # 发出后未认定。只有路不在，未有已合法恢复的原生证据，保持未定。
        self.city.nets.clear()
        self.next_revision()
        self.city.next = [killed(True)]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order()
        self.city.nets.clear()
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.assertEqual((len(self.batches()), len(self.city.nets)), (3, 0))

    def test_far_roads_wait_and_a_straight_chain_stays_in_one_batch(self):
        plan = self.small_plan()
        plan["nodes"] = plan["nodes"][:2] + [{"id": i, "x": x, "z": z} for i, x, z in (
            ("P", 480, 0), ("R", 640, 0), ("Q", 0, 320), ("S", 1500, 320), ("T", 1700, 320), ("U", 0, 640))]
        plan["links"] = [{"id": i, "phase": 1, "net": "road", "prefab": "Large Road", "from": a, "to": b} for i, a, b in (
            ("A1", "N1", "N2"), ("A2", "N2", "P"), ("W1", "N2", "Q"), ("W2", "Q", "S"), ("W3", "S", "T"),
            ("C1", "Q", "U"), ("A3", "P", "R"))]
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        # W2 太长分成两段，和 W3 是一条直路，跨度超了也在同一批；A3 接着 A2 往前走，提前带上；C1 接着 W1，但接点上有 W2，照旧排在后面。
        self.assertEqual(self.batches(), [["A1#1", "A2#1", "W1#1", "W2#1", "W2#2", "W3#1", "A3#1"]])
        self.assertEqual(self.singles(), 1)
        self.edit_order(lambda order: next(s for s in order["steps"] if s["op_id"] == "C1#1")["result"].update(sent_at="2099-01-01T00:00:00+00:00"))
        del self.city.nets[-1]  # 读回修 C1 之前的档；步骤次序上最后一项 A3 还在
        self.city.frame -= 1
        self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")

    def test_partly_built_batch(self):
        for answered in (True, False):
            with self.subTest(answered=answered):
                self.new_city()
                ops = self.start_grid()

                def some(_):
                    self.city.network(self.city.posts[-1][1]["segments"][:3])
                    return {"built": True} if answered else timeout(False)(_)
                self.city.next = [some]
                stopped = self.run_order()
                code = "READBACK_MISMATCH" if answered else "STEP_UNKNOWN"
                self.assertEqual((stopped["code"], set(stopped["reason"]["by_step"])), (code, set(ops[3:])))
                self.assertEqual("rollback" in stopped, answered)
                unresolved = "failed" if answered else "unknown"
                self.assertEqual({op: self.states()[op] for op in ops}, {op: "ok" if op in ops[:3] else unresolved for op in ops})
                self.assertEqual(self.run_order()["code"], "STEP_FAILED" if answered else "STEP_UNKNOWN")
                self.next_revision()
                resumed = self.run_order()
                self.assertEqual((resumed["code"], resumed["sent"], self.batches()), ("STEP_UNKNOWN", 0, [ops]), resumed)
                self.assertEqual(len(self.city.nets), 3)

    def test_success_reply_with_nothing_on_site(self):
        ops = self.start_grid()
        self.city.next = [lambda build: {"built": True, "segments": []}]
        self.assertEqual(self.run_order()["code"], "READBACK_MISMATCH")
        self.assertEqual({self.states()[op] for op in ops}, {"failed"})
        self.assertEqual(self.run_order()["code"], "STEP_FAILED")
        self.assertEqual(len(self.batches()), 1)

    def test_batch_that_lost_a_step_to_a_changed_plan(self):
        """发出后方案改了：留下的步骤仍按同一批认定，删掉的列为遗留。"""
        plan = self.small_plan()
        plan["nodes"].append({"id": "N4", "x": 480, "z": 300})
        plan["links"].append({"id": "L3", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N4"})
        self.start(plan)
        self.city.next = [killed(True)]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order()
        plan["links"].pop(1)
        plan["links"][1].update({"from": "N2", "to": "N3"}, id="L4")
        self.write_plan(plan)
        self.assertEqual(sorted(self.next_revision()["orphaned"]), ["L3#1@r1"])
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.batches()), 1)

    def test_road_already_there_is_skipped_until_its_turn(self):
        """旧成果夹在中间：不重发，也不因为它要接的路还没修就误报没接上。"""
        ops = self.start_grid()
        there = next(s for s in self.order()["steps"] if s["op_id"] == ops[3])
        self.city.build(there["route"], {k: str(v) for k, v in there["params"].items()})
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.batches(), [[op for op in ops if op != ops[3]]])
        self.assertTrue(self.verify()["complete"])

    def test_blocked_batch_builds_nothing(self):
        ops = self.start_grid()
        self.city.steep = {ops[2]}
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["reason"]["by_step"]),
                         ("PREVIEW_BLOCKED", {ops[2]: [{"type": "SteepSlope"}, "not_generated"]}))
        self.city.steep, self.city.unjoined = set(), {ops[4]}  # 游戏没报错，原因只在 problems 里
        self.assertEqual(self.run_order()["reason"]["by_step"], {ops[4]: ["crossing_not_joined"]})
        self.assertEqual((self.city.formal(), {s["attempts"] for s in self.order()["steps"]}), ([], {0}))
        self.assertEqual(self.run_order(no_batch=True)["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([], len(ops)))

    def test_step_ids_longer_than_the_bridge_accepts_are_built_one_by_one(self):
        ops = self.start_grid()
        with patch.object(pe, "BATCH_ID_MAX", 1):
            self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([], len(ops)))

    def test_only_the_step_that_demolishes_a_house_is_built_alone(self):
        ops = self.start_grid()
        self.city.houses = [{"prefab": "House A", "position": xz(160, 80), "building": True}]
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        (booked,) = done["demolished"]
        self.assertEqual([q["allowDemolish"] for path, q in self.city.formal() if path == "/build/road/connect"], ["true"])
        self.assertEqual(sorted(sum(self.batches(), [])), sorted(o for o in ops if o != booked["op"]))
        self.assertEqual(self.city.houses, [])

    def test_formal_refusal_to_demolish_costs_no_attempt(self):
        self.start_grid()
        self.city.next = [lambda build: (409, {"error": "would_demolish", "applied": False})]
        self.assertEqual(self.run_order()["code"], "NEEDS_APPROVAL")
        self.assertEqual({(s["state"], s["attempts"], "batch" in s["result"]) for s in self.order()["steps"]}, {("pending", 0, False)})

    def test_guard_refusal_costs_no_attempt(self):
        self.start_grid()

        def refuse(method, path, **options):
            if path == "/build/network":
                raise bridge_guard.BridgeGuardError("BRIDGE_TEST", "refused")
            return guarded(method, path, **options)
        guarded = bridge_guard.guarded_request
        with patch.object(bridge_guard, "guarded_request", refuse):
            self.assertEqual(self.run_order()["code"], "BRIDGE_TEST")
        self.assertEqual({(s["state"], s["attempts"]) for s in self.order()["steps"]}, {("pending", 0)})

    def previews(self) -> list[str]:
        return [path for path, _ in self.city.posts if path.startswith("/build/preview/")]

    def test_new_roads_that_only_meet_each_other_are_built_one_by_one(self):
        plan = self.small_plan()  # 两条路从同一个接入点起步
        plan["nodes"][2].update(x=-300, z=400)
        plan["links"][1].update({"from": "N1", "prefab": "Large Road"})
        snap = self.city.snapshot

        def by_arterial(revision):  # 现有路换成主干路，才能直接平交
            data = snap(revision)
            data["road_graph"]["roads"][0]["prefab"] = "Large Road"
            return data
        self.city.snapshot = by_arterial
        self.city.off_level = True  # 两条新路互相接上，joined 为真，却都没接到现有路
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([], 2))
        self.assertEqual([self.city.segments(xz(-600, 0)), self.verify()["complete"]], [3, True])
        self.assertEqual(self.order()["steps"][0]["result"]["one_by_one"], {"L1#1": [[-600, 0]], "L2#1": [[-600, 0]]})
        self.city.native = []  # 现有路其实在另一层：两条新路在端点处照样有路口，却自成一片
        found = self.verify()
        self.assertEqual((found["unjoined"], found["islands"], found["complete"]), ({}, ["L1#1", "L2#1"], False))

    def test_verify_finds_roads_that_should_pass_over_but_met(self):
        # 高架 C 在 (-300, 0) 从 L1 上方越过。
        plan = self.small_plan()
        plan["nodes"] += [{"id": "P1", "x": 0, "z": -300}, {"id": "P2", "x": -300, "z": -300, "elev": 10}, {"id": "P3", "x": -300, "z": 300, "elev": 10}]
        plan["links"] += [{"id": name, "phase": 1, "net": "road", "prefab": "Large Road", "from": a, "to": b}
                          for name, a, b in (("A", "N2", "P1"), ("B", "P1", "P2"), ("C", "P2", "P3"))]
        self.start(plan)
        self.assertEqual([(s["op"], s["other"], s["at"]) for s in self.order()["joints"]["apart"]], [("L1#1", "C#1", [-300, 0])])
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.verify()["crossed"], self.verify()["complete"]), ([], True))
        # 现场却在那里并成了路口。
        whole = next(n for n in self.city.nets if [(n[end]["x"], n[end]["z"]) for end in ("start", "end")] == [(-300, -300), (-300, 300)])
        self.city.nets.remove(whole)
        for a, b in (((-300, -300), (-300, 0)), ((-300, 0), (-300, 300))):
            self.city.add_net("Large Road", [a, b])
        self.city.nets[-2]["start"]["y"] = self.city.nets[-1]["end"]["y"] = 110
        found = self.verify()
        self.assertEqual(([(s["op"], s["other"]) for s in found["crossed"]], found["unjoined"], found["islands"], found["complete"]),
                         ([("L1#1", "C#1")], {}, [], False))
        # 路口处的高度跟着变了以后重编，也不能忘掉这一处。
        def carried(change) -> dict:
            old, new = self.order(), {**self.order(), "revision": 2, "joints": {"meet": [], "apart": []}}
            change(next(s for s in new["steps"] if s["op_id"] == "C#1"))
            pe._carry_over(old, new, new["steps"])
            return new["joints"]
        self.assertEqual(carried(lambda step: None), self.order()["joints"])
        # 对方那条路改过了，原来的要求就作废，不能让它一直验收不过。
        self.assertEqual(carried(lambda step: step["params"].update(e1=0))["apart"], [])

    def test_joining_an_earlier_road_that_was_upgraded_since(self):
        plan = self.small_plan()
        plan["phases"][1]["growth_window_hours"] = 0
        plan["nodes"] += [{"id": "P", "x": -300, "z": 300}, {"id": "Q", "x": -300, "z": 0}]
        plan["links"].append({"id": "X", "phase": 2, "net": "road", "prefab": "Medium Road", "from": "P", "to": "Q"})
        self.write_plan(plan)
        self.compile(1)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        next(n for n in self.city.nets if n["prefab"] == "Large Road")["prefab"] = "XL Road Divided"
        self.next_revision(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual((self.verify(2)["unmet"], self.verify(2)["complete"]), ([], True))

    def test_joints_that_could_not_be_read_are_not_taken_as_sound(self):
        self.start()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        get = self.city.get

        def crowded(path, q):  # 周边管线太多，按预制件查才读得全
            reply = get(path, q)
            return {**reply, "roadsMatched": 3500} if path == "/city/road-graph" and "query" not in q else reply
        with patch.object(self.city, "get", crowded):
            found = self.verify()
        self.assertEqual((found["built"], found["unchecked"], found["complete"]), (["L1#1", "L2#1"], ["L1#1", "L2#1"], False))
        old = self.order()
        del old["joints"]  # 早先编的工单没有接合清单
        self.assertEqual(pe.verify(old, role="snapshot-analyst", transport=self.city)["unchecked"], ["L1#1", "L2#1"])

    def test_a_flyover_is_not_mistaken_for_the_highway_below_it(self):
        highway = pe._Lines([[(-300, 0), (300, 0)]])
        self.assertTrue(highway.runs_along([(-60, 1), (60, 1)]))  # 被立交切短的原有高速
        self.assertFalse(highway.runs_along([(0, -80), (0, 80)]))  # 从它上方横跨的跨线桥

    def test_verify_finds_roads_that_should_have_met(self):
        # 主干路 M 从支路 S 的端头经过。假桥照做以后，把 M 从端头旁边移开 5 m：两条路各自都在，路口没有了。
        plan = self.small_plan()
        plan["nodes"] += [{"id": "P", "x": 200, "z": 100}, {"id": "Q", "x": 200, "z": 300}, {"id": "S1", "x": 0, "z": 200}, {"id": "S2", "x": 200, "z": 200}]
        plan["links"] += [{"id": name, "phase": 1, "net": "road", "prefab": prefab, "from": a, "to": b}
                          for name, prefab, a, b in (("M", "Large Road", "P", "Q"), ("U", "Medium Road", "N2", "S1"), ("S", "Medium Road", "S1", "S2"))]
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.verify()["unmet"], self.verify()["complete"]), ([], True))
        street = next(n for n in self.city.nets if n["end"] == xz(200, 200))
        self.city.nets.remove(street)
        self.city.add_net("Medium Road", [(0, 200), (195, 200)])
        found = self.verify()
        self.assertEqual(([(s["op"], s["other"]) for s in found["unmet"]], found["complete"]), ([("M#1", "S#1")], False))

    def test_facility_beside_a_shared_edge_belongs_to_the_road_that_is_built(self):
        plan = self.small_plan(grids=[{"id": "G", "phase": 1, "origin": [-600, 0], "xs": [0, 600], "zs": [0, 300], "minor": "Small Road"}])
        facility = next(f for f in sample()["facilities"] if f["place"] == "roadside")
        plan["facilities"] = [{**facility, "phase": 1, "link": "G/z0/0"}]
        steps = {s["op_id"]: s for s in pe._plan_steps(plan, 1)}
        self.assertNotIn("G/z0/0#1", steps)
        self.assertEqual(steps["L1#1"]["hosts"], [facility["prefab"]])

    def track_plan(self, nodes: dict[str, tuple], links: dict[str, tuple]) -> dict:
        """两条路以外再加几段地铁轨：nodes 是 名字 → (x, z)，都在地下 20 m；links 是 名字 → (起点, 终点[, 预制件])。"""
        plan = self.small_plan()
        plan["prefabs"].update({f"Twoway {kind} Track": {"type": "TrackPrefab", "network": {"width": 8, "maxSlope": 0.2, "layers": f"{kind}Track"}}
                                for kind in ("Subway", "Train")})
        plan["prefabs"]["SubwayStation01"] = {"building": {"lotMeters": {"width": 24, "depth": 16}}, "geometry": {"size": {"x": 24, "y": 5, "z": 16}},
                                              "service": {}}
        plan["nodes"] += [{"id": name, "x": x, "z": z, "elev": -20} for name, (x, z) in nodes.items()]
        plan["links"] += [{"id": name, "phase": 1, "net": "track", "prefab": (*kind, "Twoway Subway Track")[0], "from": a, "to": b}
                          for name, (a, b, *kind) in links.items()]
        return plan

    def station_plan(self) -> dict:
        """S1 的站台轨道东端在 (0, 400)，往东铺三段；正对着的 S2 第 2 期才建，那一头现在是线路尽头。"""
        plan = self.track_plan({"A": (0, 400), "B": (200, 400), "C": (400, 400), "D": (600, 400)},
                               {"TT1": ("A", "B"), "TT2": ("B", "C"), "TT3": ("C", "D")})
        plan["facilities"] = [{"id": name, "phase": phase, "service": "subway_station", "prefab": "SubwayStation01", "place": "free",
                               "x": x, "z": 400, "rotation": 0} for name, phase, x in (("S1", 1, -100), ("S2", 2, 700))]
        return plan

    def lay_tracks(self, plan: dict, depth: float = -20, **options) -> dict:
        """现场已放好第 1 期的站，修路、过检查点，再铺轨道；depth 是现场站台轨道的离地高度。"""
        self.city.station_tracks = {"SubwayStation01": (100, depth)}
        for f in plan["facilities"]:
            if f["phase"] == 1:
                self.city.build("/build/place", {key: f[key] for key in ("prefab", "x", "z", "rotation")})
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.posts.clear()
        return self.run_order(**options)

    def refusing_singles(self):
        """逐段预演一律报 InvalidShape，像真桥把新段和刚铺的那段并掉时那样。"""
        post = self.city.post

        def refuse(path, q):
            if path == "/build/preview/road/connect":
                return {"verdict": "blocked", "errors": [{"type": "InvalidShape"}], "errorCount": 1}
            return post(path, q)
        return patch.object(self.city, "post", refuse)

    def test_track_must_meet_the_station_it_ends_at(self):
        """站台轨道比方案高 8 m：成片接口不接它、预演照样回 pass。单独施工停下，连续施工只把那一段改逐段。"""
        done = self.lay_tracks(self.station_plan())
        self.assertEqual((done["code"], self.batches(), self.singles()), ("PHASE_DONE", [["TT1#1", "TT2#1", "TT3#1"]], 0), done)
        self.assertEqual([s["joins"] for s in self.order()["steps"] if s["work"] == "track"], [[0], [0], [0]])
        self.assertTrue(self.verify()["complete"], self.verify())
        self.new_city()
        stopped = self.lay_tracks(self.station_plan(), -12)
        self.assertEqual((stopped["code"], stopped["reason"]["by_step"], stopped["reason"]["stations"], self.city.formal()),
                         ("NOT_JOINED", {"TT1#1": [[0, 400]]}, {"TT1#1": ["S1"]}, []), stopped)
        self.assertEqual([s["op_id"] for s in self.order()["steps"] if "one_by_one" in s["result"]], [])
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], self.batches(), self.singles()), ("PHASE_DONE", [["TT2#1", "TT3#1"]], 1), done)
        # 改走逐段的原因留在步骤里：建成了知道哪座站口有台阶，又被拒了也看得出该改标高，不是改线形。
        first = next(s for s in self.order()["steps"] if s["op_id"] == "TT1#1")
        self.assertIn("没接上S1", first["result"]["one_by_one"])
        self.new_city()
        self.lay_tracks(self.station_plan(), -12)
        with self.refusing_singles():
            self.run_order(keep_going=True)
        first = next(s for s in self.order()["steps"] if s["op_id"] == "TT1#1")
        self.assertEqual(first["result"]["blocked"]["code"], "PREVIEW_BLOCKED")
        self.assertIn("没接上S1", first["result"]["blocked"]["reason"])

    def test_a_road_junction_above_does_not_stand_in_for_the_station(self):
        self.lay_tracks(self.station_plan())
        self.city.nets = [n for n in self.city.nets if not n["partOfBuilding"]]  # 站口的股道没了，正上方却有个路口
        for x in (-200, 200):
            self.city.add_net("Small Road", [(0, 400), (x, 400)])
        self.assertEqual(self.verify()["unjoined"], {"TT1#1": [[0, 400]]})

    def test_tracks_sharing_a_port_must_each_meet_the_station(self):
        """两段都停在同一个站口：彼此接上了，也不能顶替接站。"""
        steps = [{"op_id": name, "work": "track", "at_sites": {"0": "S1"}, "expect": {"path": [[0, 0], None, [200, z]]},
                  "params": {"x1": 0, "z1": 0, "x2": 200, "z2": z, "e1": -20, "e2": -20}} for name, z in (("A", 0), ("B", 90))]
        end = {"snappedTo": {"kind": "batch", "ids": ["B"]}, "joined": True}
        self.assertFalse(pe._joined(end, pe._mates(steps[0], 0, steps), {"A", "B"}))

    def test_tracks_of_different_kinds_go_in_separate_batches(self):
        plan = self.track_plan({"A": (0, 400), "B": (200, 400), "C": (400, 400), "D": (0, 600), "E": (200, 600), "F": (400, 600)},
                               {"TT1": ("A", "B"), "TT2": ("B", "C"), "RR1": ("D", "E", "Twoway Train Track"), "RR2": ("E", "F", "Twoway Train Track")})
        self.assertEqual(self.lay_tracks(plan)["code"], "PHASE_DONE")
        self.assertEqual(self.batches(), [["TT1#1", "TT2#1"], ["RR1#1", "RR2#1"]])

    def test_a_siding_that_leaves_mid_track_is_laid_in_the_same_batch(self):
        plan = self.track_plan({"A": (0, 400), "B": (200, 400), "D": (100, 400), "E": (220, 520)}, {"TT1": ("A", "B"), "Y": ("D", "E")})
        self.assertEqual(self.lay_tracks(plan)["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([["TT1#1", "Y#1"]], 0))

    def test_a_refused_track_batch_is_not_told_to_go_one_by_one(self):
        self.city.steep = {"TT2#1"}
        stopped = self.lay_tracks(self.track_plan({"A": (0, 400), "B": (200, 400), "C": (400, 400)}, {"TT1": ("A", "B"), "TT2": ("B", "C")}))
        self.assertEqual((stopped["code"], list(stopped["reason"]["by_step"])), ("PREVIEW_BLOCKED", ["TT2#1"]))
        self.assertIn("轨道不要改用 --no-batch", stopped["reason"]["message"])

    def test_a_road_overhead_is_not_something_to_join(self):
        # 高架端头 P2 正好在 L1 上方，接的是引道 B，不是 L1。
        plan = self.small_plan()
        plan["nodes"] += [{"id": "P1", "x": 0, "z": -300}, {"id": "P2", "x": -300, "z": 0, "elev": 10}]
        plan["links"] += [{"id": name, "phase": 1, "net": "road", "prefab": "Small Road", "from": a, "to": b} for name, a, b in (("A", "N2", "P1"), ("B", "P1", "P2"))]
        roads = [s for s in pe._plan_steps(plan, 1) if s["expect"]["kind"] == "net"]
        pe._add_joins(plan, 1, [], roads, self.city.snapshot(1))
        self.assertEqual({s["op_id"]: s["joins"] for s in roads}["B#1"], [0])

    def test_batch_that_misses_a_junction_is_not_previewed_again(self):
        self.city.off_level = True
        ops = self.start_grid()
        for _ in ops[:-1]:
            self.assertEqual(self.run_order(max_ops=1)["code"], "LIMIT_REACHED")
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([], len(ops)))
        self.assertEqual(self.previews(), ["/build/preview/network"] + ["/build/preview/road/connect"] * len(ops))

    def test_batch_mates_may_be_what_a_road_should_join(self):
        self.start(self.small_plan())  # L2 只接同批的 L1
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.batches(), [["L1#1", "L2#1"]])

    def test_meeting_the_wrong_batch_mate_is_not_joining(self):
        def joined(targets, snapped, batch=("A", "B", "C")):
            return pe._joined({"snappedTo": snapped, "joined": True}, targets, set(batch))
        mates = {"kind": "batch", "ids": ["B"]}
        self.assertTrue(joined(["B"], mates))
        self.assertTrue(joined(["C", "B"], mates))
        self.assertFalse(joined(["C"], mates))
        self.assertFalse(joined(["existing", "B"], mates))
        self.assertFalse(joined(["B", "Z"], mates))  # Z 已在前一批建成，应当接到现场的路口
        self.assertFalse(joined(["B"], None))
        for kind in ("junction", "segment (split)"):
            self.assertTrue(joined(["existing", "Z"], {"kind": kind, "index": 1, "version": 1}))

    def test_ends_that_join_nothing(self):
        self.city.native = []
        self.start_grid()
        stopped = self.run_order()  # 合批接不上就改走逐段，逐段也接不上才停
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["reason"]["ends"]), ("NOT_JOINED", "L1#1", [[-600, 0]]))
        self.assertEqual(self.city.formal(), [])
        # 预演说接得上，建完却没接上：别的步骤照样记完成，人工接通后续办。
        self.new_city()
        ops = self.start_grid()
        native = [{"start": xz(-3400, 0), "end": xz(-600, 0)}]
        self.city.native = list(native)

        def cut(build):
            reply = build()
            self.city.native = []
            return reply
        self.city.next = [cut]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["reason"]["by_step"]), ("NOT_JOINED", {"L1#1": [[-600, 0]]}))
        self.assertEqual([self.states()[op] for op in ops], ["failed"] + ["ok"] * (len(ops) - 1))
        self.city.native = native
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.batches()), 1)

    def test_receipt_must_list_exactly_what_was_asked(self):
        self.start_grid()
        network = self.city.network
        with patch.object(self.city, "network", lambda segments, **options: network(segments[1:], **options)):
            self.assertEqual(self.run_order()["code"], "PREVIEW_FAILED")
        self.assertEqual(self.city.formal(), [])

    def test_red_light_works_batch_when_nothing_is_demolished(self):
        self.audit(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "K"}])
        self.start(self.small_plan())
        self.assertEqual(self.run_order(gap_fill_approval=self.gap_approval(codes=["K"], steps=["L1", "L2"]))["code"], "PHASE_DONE")
        self.assertEqual((self.batches(), self.singles()), ([["L1#1", "L2#1"]], 0))

    def test_red_light_batch_takes_only_the_named_steps(self):
        self.audit(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "K"}])
        self.start(self.small_plan())
        stopped = self.run_order(gap_fill_approval=self.gap_approval(codes=["K"], steps=["L1"]))
        self.assertEqual((stopped["code"], stopped["op_id"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", "L2#1"), stopped)
        self.assertEqual((self.batches(), self.singles(), len(self.city.nets)), ([], 1, 1))
        self.new_city()
        self.audit(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "K"}])
        self.start(self.small_plan())
        unnamed = self.run_order(gap_fill_approval=self.gap_approval(codes=["K"], steps=[]))
        self.assertEqual((unnamed["code"], unnamed["sent"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", 0), unnamed)
        self.assertEqual(self.city.formal(), [])
        ordinary = self.run_order()
        self.assertEqual(ordinary["code"], "PHASE_DONE", ordinary)
        self.assertEqual((self.batches(), self.singles()), ([["L1#1", "L2#1"]], 0))

    def test_red_light_demolition_is_left_to_the_single_preview(self):
        """补缺口不含拆改：成批预演里要拆房子的段退回逐段，由逐段那条规则挡下。"""
        self.audit(build_allowed=False, gap_fill_allowed=True, build_scope="LIFELINES_FIRST",
                   gap_fill=[{"facilities": ["water"], "prefabs": []}])
        self.start(self.small_plan())
        a, d = (self.city.snap((p["x"], p["z"]), 8)[0] for p in self.small_plan()["nodes"][1:3])
        self.city.houses = [{"index": 77, "version": 1, "prefab": "EU_ResidentialLow01", "building": True,
                             "position": xz((a[0] + d[0]) / 2, (a[1] + d[1]) / 2)}]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"]), ("GAP_FILL_ONLY", "L2#1"), stopped)
        self.assertEqual((self.batches(), len(self.city.houses)), ([], 1))
        self.assertNotIn("restore", self.order())

    def test_keep_going_skips_only_the_step_that_would_hit_a_ruin(self):
        ops = self.start_grid()
        p = self.order()["steps"][-1]["params"]
        self.city.houses = [{"index": 5, "version": 1, "prefab": "Ruins01", "building": True,
                             "position": xz((p["x1"] + p["x2"]) / 2, (p["z1"] + p["z2"]) / 2)}]
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], done["blocked"]), ("PHASE_PARTIAL", {ops[-1]: "DEMOLISH_PROTECTED"}), done)
        self.assertEqual(self.order()["last_stop"]["code"], "PHASE_PARTIAL")  # 记下跳过的工单不能写成完工
        self.assertEqual(self.states(), {**dict.fromkeys(ops, "ok"), ops[-1]: "pending"})
        self.assertEqual(len(self.city.houses), 1)
        again = self.run_order()  # 不带 keep_going 时不会悄悄越过记下的步骤
        self.assertEqual((again["code"], again["op_id"]), ("DEMOLISH_PROTECTED", ops[-1]), again)

    def test_a_batch_counts_as_one_operation(self):
        ops = self.start_grid()
        with patch.object(pe, "BATCH_MAX", 2):
            stopped = self.run_order(max_ops=1)
            self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("LIMIT_REACHED", ops[2], 1))
            self.run_order()
        self.assertEqual(([len(b) for b in self.batches()], self.singles()), ([2, 2], 1))


class InterruptionTests(NewBridgeCase):
    """在每个存盘点前后都结束一次进程，续办后不能重复建造，也不能漏建。"""

    def plan(self) -> dict:
        plan = self.small_plan(facilities=[
            {"id": "X1", "phase": 1, "service": "road", "place": "interchange", "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0},
            {"id": "BD", "phase": 1, "service": "bus_depot", "prefab": "BusDepot01", "place": "roadside", "link": "L2", "side": "left", "t": 0.5},
            *({"id": f"B{i}", "phase": 1, "service": "bus", "place": "stop", "link": "L1", "side": "right", "t": 0.3 * i} for i in (1, 2))],
            transit=[{"id": "T", "phase": 1, "type": "bus", "stops": ["B1", "B2"], "depot": "BD"}],
            districts=sample()["districts"], zones=[{"id": "Z1", "phase": 1, "zone": "Residential Low", "density": "low", "rect": [0, 0, 160, 80]}])
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}
        plan["phases"][0]["growth_window_hours"] = 12
        plan["districts"][0]["phase"] = 1
        return plan

    def finish(self) -> bool:
        for _ in range(4):
            result = self.run_order(without_preview=BASIS)
            code = result["code"]
            if code == "PHASE_DONE":
                return True
            if code == "STEP_UNKNOWN":
                before = self.city.formal()
                repeat = self.run_order(without_preview=BASIS)
                self.assertEqual((repeat["code"], repeat["sent"], self.city.formal()), ("STEP_UNKNOWN", 0, before), repeat)
                self.assertIn("unknown", self.states().values())
                return False
            self.assertEqual(code, "CHECKPOINT")
            self.next_revision()
        self.fail("没有完工")

    def test_killed_at_every_save(self):
        save, plan = pe._save, self.plan()
        for after in (False, True):
            point, reached = 0, True
            while reached:
                point, reached, count = point + 1, False, 0

                def dying(path, order):
                    nonlocal count, reached
                    count += 1
                    if count != point:
                        return save(path, order)
                    reached = True
                    if after:
                        save(path, order)
                    raise KeyboardInterrupt
                with self.subTest(after=after, point=point):
                    self.new_city()
                    self.start(plan)
                    killed_at_once = False
                    for _ in range(3):  # 检查点前后各一轮
                        with patch.object(pe, "_save", dying):
                            try:
                                code = self.run_order(without_preview=BASIS)["code"]
                            except KeyboardInterrupt:
                                killed_at_once = True
                        if killed_at_once or code == "PHASE_DONE":
                            break
                        self.next_revision()
                    if not self.finish():
                        self.assertTrue(reached)
                        self.assertFalse(self.verify()["complete"])
                        continue
                    city = self.city
                    self.assertEqual([len(x) for x in (city.nets, city.buildings, city.stops, city.lines, city.districts)], [3, 1, 2, 1, 1])
                    self.assertEqual(len(city.districts[0]["policies"]), 1)
                    self.assertLessEqual(max(s["attempts"] for s in self.order()["steps"]), 2)
                    self.assertLessEqual(abs(city.frame - 1000 - 12 * 262144 // 24), 64)
                    self.assertTrue(self.verify()["complete"])
        self.assertGreater(point, 20)


class InterchangeTests(ExecutorCase):
    """立交没有建筑实体，核对靠路端坐标或路段数。"""

    def setUp(self) -> None:
        super().setUp()
        plan = self.small_plan(facilities=[{"id": "X1", "phase": 1, "service": "road", "place": "interchange",
                                            "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0}])
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}
        self.start(plan)

    def test_timeout_is_settled_by_the_interchange_appearing_on_site(self):
        self.city.next = [timeout(built=True)]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/place"] + ["/build/road/connect"] * 2)

    def test_next_round_keeps_it_and_verify_checks_the_ends(self):
        self.assertEqual(self.run_order(max_ops=1)["code"], "LIMIT_REACHED")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(sum(path == "/build/place" for path, _ in self.city.formal()), 1)
        self.assertTrue(self.verify(baseline=snapshot())["complete"])
        self.city.nets[0]["start"]["x"] -= 20
        found = self.verify()
        self.assertEqual((found["deviated"], found["complete"]), (["X1"], False))
        self.next_revision()  # 只是一个路端被改动，重编后不能再放一座
        self.run_order()
        self.assertEqual(sum(path == "/build/place" for path, _ in self.city.formal()), 1)
        self.city.nets[0]["end"]["x"] += 20
        self.assertEqual(self.verify()["missing"], ["X1"])

    def test_older_save_after_recompile_rebuilds_it(self):
        self.assertEqual(self.run_order(max_ops=1)["code"], "LIMIT_REACHED")
        self.city.nets.clear()
        self.city.frame -= 1
        self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(sorted(n["prefab"] for n in self.city.nets), ["Large Road", "Ramp", "Small Road"])
        self.next_revision()  # 再编一次，现场都在，什么也不重做
        self.assertEqual(self.run_order()["sent"], 0)


class InterchangeGapTests(ExecutorCase):
    def start_with_link(self, x: float) -> None:
        """立交真实路端在 (-240, 300)；连接线从 (x, 300) 接过来。"""
        plan = self.small_plan(facilities=[{"id": "X1", "phase": 1, "service": "road", "place": "interchange",
                                            "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0}])
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}  # 桥没给出路端
        plan["nodes"].append({"id": "NX", "x": x, "z": 300})
        plan["links"].append({"id": "L9", "phase": 1, "net": "road", "prefab": "Small Road", "from": "NX", "to": "N2"})
        self.start(plan)

    def test_approach_too_far_from_the_real_ends(self):
        self.start_with_link(-220)
        for _ in range(2):  # 立交已建成，再跑一次仍要停
            stopped = self.run_order()
            self.assertEqual((stopped["code"], stopped["reason"]["too_far"]), ("INTERCHANGE_GAP", [["L9#1", -220, 300]]))
            self.assertIn(xz(-240, 300), stopped["reason"]["real_ends"])
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/place"])

    def test_unknown_ends_are_caught_by_the_preview(self):
        self.start_with_link(-220)
        self.city.next = [timeout(built=True)]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"]), ("NOT_JOINED", "L9#1"))

    def test_a_road_that_only_passes_by_is_left_alone(self):
        # 端点落在立交占地内但离真实路端很远，另一头接着城里的路：不算要接立交，照常建完。
        plan = self.small_plan(facilities=[{"id": "X1", "phase": 1, "service": "road", "place": "interchange",
                                            "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0}])
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": [{"x": 60, "z": 0}]}
        plan["nodes"].append({"id": "NX", "x": -300, "z": 240})
        plan["links"].append({"id": "L9", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N2", "to": "NX"})
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_approach_within_snapping_range(self):
        self.start_with_link(-235)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertTrue(self.verify()["complete"])


class DemolitionTests(ExecutorCase):
    """市长 2026-12-24 的拆除规则：拆了记账，恢复运行前还回去。"""

    def setUp(self) -> None:
        super().setUp()
        self.city.has_network = False

    def growing(self, hours: float = 0) -> None:
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = hours
        self.start(plan)

    def highway(self, points=((2000, -200), (2000, 200))) -> dict:
        self.city.add_net("Highway Oneway - 2 lanes", list(points))
        return self.city.nets[-1]

    def cut(self, road: dict) -> None:
        """预演说要删掉这段高速（回执里另带一个合并临时段的 null）。"""
        self.city.preview = {"verdict": "pass", "result": {"deletedCount": 2, "deleted": [
            {**road["road"], "prefab": road["prefab"], "position": xz(2000, 0), "building": False}, None]}}

    def then(self, change) -> None:
        def reply(build):
            body = build()
            change()
            return body
        self.city.next = [reply]

    def test_cut_highway_rejoined_in_the_same_pause_passes(self):
        self.growing()
        self.cut(self.highway())
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual([(r["kind"], r["prefab"]) for r in done["demolished"]], [("expressway", "Highway Oneway - 2 lanes")])
        self.assertEqual([r["ok"] for r in self.order()["restore"]], [True])
        self.assertEqual(self.order()["steps"][0]["result"]["preview"]["deleted_temp"], 1)

    def test_highway_left_open_blocks_the_simulation(self):
        self.growing(1)
        road = self.highway()
        self.cut(road)
        self.then(lambda: self.city.nets.remove(road))
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "RESTORE_PENDING", stopped)
        self.assertEqual(stopped["reason"]["missing"][0]["problem"], "快速路主线没有贯通")
        self.highway(((2000, 200), (2000, -200)))  # 反向车道不能顶替
        self.assertEqual(self.run_order()["code"], "RESTORE_PENDING")
        self.highway()
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.nets = [n for n in self.city.nets if n["prefab"] != "Highway Oneway - 2 lanes"]
        self.assertEqual(self.run_order()["code"], "RESTORE_PENDING")
        self.assertEqual([path for path, _ in self.city.formal() if path == "/sim/run"], [])

    def test_rejoined_but_level_junction_with_a_street_is_refused(self):
        self.growing()
        self.cut(self.highway())
        self.then(lambda: self.city.add_net("Small Road", [(2000, 0), (2100, 0)]))
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "RESTORE_PENDING", stopped)
        self.assertIn("平交", stopped["reason"]["missing"][0]["problem"])

    def test_planned_ramp_into_a_road_is_not_a_level_crossing(self):
        """匝道按方案汇入普通预制件做的地下快速路，把那条路切开又接回：不算平交。没登记、没建成、不在那一处的照旧拦。"""
        def edge(n: int, prefab: str, a: tuple, b: tuple, ends: tuple) -> dict:
            return {"road": {"index": n, "version": 1}, "prefab": prefab, "flowPercent": 50, "startNode": ends[0], "endNode": ends[1],
                    "start": {"x": a[0], "y": 0, "z": a[1]}, "end": {"x": b[0], "y": 0, "z": b[1]}, "length": 100}
        graph = {"complete": True, "roads": [edge(1, "Large Road", (-100, 0), (0, 0), (1, 2)), edge(2, "Large Road", (0, 0), (148, 0), (2, 3)),
                                             edge(3, "Highway Oneway - 2 lanes", (10, -60), (0, 0), (4, 2))],
                 "junctions": [{"node": {"index": n}, "position": {"x": x, "y": 0, "z": 0}} for n, x in ((1, -100), (2, 0), (3, 148))]}
        site = type("Site", (), {"around": lambda self, line: graph})()
        record = {"kind": "road", "prefab": "Large Road", "at": [84, 0], "line": [[20, 0], [148, 0]], "at_grade": [[-100, 0]]}
        ramp = "Highway Oneway - 2 lanes"
        for name, prefab, state, at, passes in (("按方案接上", ramp, "ok", [0, 0], True), ("那一步没建成", ramp, "failed", [0, 0], False),
                                                ("方案接在别处", ramp, "ok", [60, 0], False), ("没登记", ramp, "ok", None, False),
                                                ("登记的是普通路口", "Medium Road", "ok", [0, 0], False)):
            with self.subTest(name):
                order = {"steps": [{"op_id": "R#1", "state": state, "expect": {"kind": "net", "prefab": prefab}}],
                         "joints": {"meet": [{"op": "R#1", "other": "M#1", "prefab": "Large Road", "at": at}] if at else []}}
                self.assertEqual(pe._restore_problem(site, order, record) is None, passes)
                # 没还清的条目带到了后面两期：接头和建成的那一步都记在第 1 期的工单里。
                who = {"plan": str(self.plan_path), "proposal_id": "plan-a", "save_id": "s", "synthetic": True}
                folder = self.dir / "work-orders"
                folder.mkdir(exist_ok=True)
                (folder / "plan-a-p1.json").write_text(json.dumps({**order, **who, "phase": 1}), encoding="utf-8")
                later = {**who, "phase": 3, "steps": [], "joints": {"meet": []}}
                self.assertEqual(pe._restore_problem(site, later, record) is None, passes)
                self.assertIsNotNone(pe._restore_problem(site, {**later, "save_id": "别的存档"}, record))

    def test_lost_outside_connection_or_bus_stop_is_not_restored(self):
        self.growing()
        self.cut(self.highway())
        self.city.lines = [{"name": "环线", "type": "bus", "stops": 4}]
        self.then(lambda: (setattr(self.city, "outside", 0), self.city.lines[0].update(stops=3)))
        problems = [gap["problem"] for gap in self.run_order()["reason"]["missing"]]
        self.assertEqual(len(problems), 2, problems)

    def house(self, prefab: str, kind: str = "residential") -> None:
        item = {"index": 7, "version": 1, "prefab": prefab, "position": xz(-300, 5), "building": True}
        self.city.houses = [item]
        self.city.buildings = [{**item, "kind": kind, "facingDegrees": 90.0}]

    def test_house_along_the_road_is_demolished_and_booked(self):
        self.growing()
        self.house("EU_ResidentialLow01_L1_2x2")
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual([r["kind"] for r in done["demolished"]], ["growable"])
        self.assertEqual(self.city.formal()[0][1]["allowDemolish"], "true")
        self.assertEqual((self.order()["removed"][0]["rotation"], self.order().get("restore", [])), (90.0, []))  # 不用还

    def test_line_change_after_everything_was_restored_is_not_held(self):
        self.growing()
        self.cut(self.highway())
        self.city.lines = [{"name": "环线", "type": "bus", "stops": 4}]
        self.then(lambda: self.city.add_net("Highway Oneway - 2 lanes", [(2000, -200), (2000, 200)]))
        self.assertNotEqual(self.run_order()["code"], "RESTORE_PENDING")
        self.city.lines[0]["stops"] = 3  # 还清之后市长自己撤站
        self.next_revision()
        self.assertNotEqual(self.run_order()["code"], "RESTORE_PENDING")

    def test_relic_and_unreplayable_facility_stop_before_building(self):
        self.growing()
        for prefab, kind in (("RuinsCastle01", "service/other"), ("CN_SkylinePalace", "office")):  # 后一个名字里没有地标字样
            self.house(prefab, kind)
            self.assertEqual(self.run_order()["code"], "DEMOLISH_PROTECTED", prefab)
        self.house("WaterPumpingStation01", "service/other")
        self.city.unknown_prefabs = {"WaterPumpingStation01"}
        self.assertEqual(self.run_order()["code"], "DEMOLISH_UNREPLAYABLE")
        self.city.preview = {"verdict": "pass", "result": {"deleted": [], "deletedCount": 21}}
        self.city.houses = []
        self.assertEqual(self.run_order()["code"], "DEMOLISH_TRUNCATED")
        self.assertEqual(self.city.formal(), [])

    def test_pump_must_be_put_back_before_going_on(self):
        self.growing()
        self.house("WaterPumpingStation01", "service/other")
        pump = self.city.buildings[0]
        self.then(self.city.buildings.clear)
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "RESTORE_PENDING", stopped)
        self.assertEqual(stopped["reason"]["missing"][0]["problem"], "关键设施没有重放")
        self.city.buildings.append(pump)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")


FACTORY = "IndustrialManufacturing01_L1_5x6"


class GrowableTests(NewBridgeCase):
    """自长建筑挡了施工就直接拆，不停工、不用还（市长 2026-12-25）。"""

    def new_city(self) -> None:
        super().new_city()
        self.city.refuses = True  # 实测：游戏不替我们拆，预演直接回 blocked

    def houses(self, *found: tuple) -> None:
        """(编号, 预制件, kind, 位置)。kind 为 None 时现场读不到这栋。"""
        self.city.houses = [{"index": i, "version": 1, "prefab": prefab, "position": xz(*at), "building": True}
                            for i, prefab, _, at in found]
        self.city.buildings = [{"entity": {"index": i, "version": 1}, "prefab": prefab, "kind": kind, "position": xz(*at)}
                               for i, prefab, kind, at in found if kind]

    def torn(self) -> list[str]:
        return [q["index"] for path, q in self.city.formal() if path == "/build/demolish"]

    def built(self) -> list[str]:
        return [path for path, _ in self.city.formal() if path in ("/build/network", "/build/road/connect")]

    def test_single_step_clears_factories_then_builds(self):
        self.city.has_network = False
        self.start()
        self.houses((7, FACTORY, "industrial", (-300, 5)), (8, FACTORY, "industrial", (-200, 5)), (9, FACTORY, "industrial", (-300, 90)))
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual((self.torn(), len(self.city.houses)), (["7", "8"], 1))  # 不挡路的不拆
        self.assertEqual(done["demolished"], [{"kind": "growable", "count": 2, "note": "自长建筑 2 栋"}])
        order = self.order()
        self.assertEqual(([r["entity"]["index"] for r in order["removed"]], "restore" in order), ([7, 8], False))
        self.assertFalse(any("unconfirmed" in r for r in order["removed"]))

    def test_batch_clears_once_and_stays_a_batch(self):
        self.start()
        self.houses((7, FACTORY, "industrial", (-300, 5)), (8, "EU_ResidentialLow01_L1_2x2", "residential", (120, 5)))
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual((self.torn(), self.built()), (["7", "8"], ["/build/network"]))
        self.assertEqual(sum(path == "/build/preview/network" for path, _ in self.city.posts), 2)
        self.assertEqual([r["op"] for r in self.order()["removed"]], ["L1#1", "L2#1"])

    def test_anything_else_in_the_way_leaves_every_building_standing(self):
        grown = (7, FACTORY, "industrial", (-300, 5))
        for name, others, setting, why in (
                ("设施", [(8, "ElementarySchool01", "service/other", (-200, 5))], {}, "ElementarySchool01"),
                ("标志性建筑", [(8, "SignatureOffice01_4x4", "office", (-200, 5))], {}, "SignatureOffice01_4x4"),
                ("名字不带尺寸的地标-办公", [(8, "CN_SkylinePalace", "office", (-200, 5))], {}, "CN_SkylinePalace"),
                ("名字不带尺寸的地标-商业", [(8, "CN_SkylinePalace", "commercial", (-200, 5))], {}, "CN_SkylinePalace"),
                ("遗迹", [(8, "RuinsStoneCairns02", "service/other", (-200, 5))], {}, "RuinsStoneCairns02"),
                ("开采区主楼", [(8, "IndustrialForestryHub01_L2", "industrial", (-200, 5))], {}, "IndustrialForestryHub01_L2"),
                ("现场读不到", [(8, FACTORY, None, (-200, 5))], {}, "现场读不到"),
                ("清单截断", [], {"unlisted_houses": 1}, "清单不全"),
                ("另有别的错误", [], {"also": [{"type": "SteepSlope"}]}, "SteepSlope"),
                ("拆楼会带倒别的", [], {"dragged": [{"index": 99, "version": 1, "prefab": "Park", "position": xz(0, 0), "building": True}]},
                 "带倒 Park")):
            for network in (False, True):
                if network and "unlisted_houses" in setting:
                    continue
                with self.subTest(name, network=network):
                    self.new_city()
                    self.city.has_network = network
                    for key, value in setting.items():
                        setattr(self.city, key, value)
                    self.start()
                    self.houses(grown, *others)
                    stopped = self.run_order()
                    self.assertEqual((stopped["code"], self.city.formal()), ("PREVIEW_BLOCKED", []))
                    self.assertIn("一栋没拆", stopped["reason"]["message"])
                    self.assertIn(why, stopped["reason"]["message"])

    def test_continuous_build_skips_the_road_whose_building_will_not_go(self):
        # 拆不掉的楼在后一段：前一段照拆照建；在前一段：后一段照样轮到，接不上自己另记，不整场停下
        for sticky, blocked, built, removed in (
                ("8", {"L2#1": "GROWABLE_NOT_DEMOLISHED"}, 1, [7]),
                ("7", {"L1#1": "GROWABLE_NOT_DEMOLISHED", "L2#1": "NOT_JOINED"}, 0, [8])):
            for network in (False, True):
                with self.subTest(sticky=sticky, network=network):
                    self.new_city()
                    self.city.has_network, self.city.sticky = network, sticky
                    self.start()
                    self.houses((7, FACTORY, "industrial", (-300, 5)), (8, FACTORY, "industrial", (120, 5)))
                    done = self.run_order(keep_going=True)
                    self.assertEqual(done["code"], "PHASE_PARTIAL", done)
                    self.assertEqual({s["op_id"]: s["result"]["blocked"]["code"]
                                      for s in self.order()["steps"] if "blocked" in s["result"]}, blocked)
                    self.assertEqual((len(self.built()), [r["entity"]["index"] for r in self.order()["removed"]]), (built, removed))

    def test_still_blocked_after_clearing_stops_without_a_second_round(self):
        for network in (False, True):
            with self.subTest(network=network):
                self.new_city()
                self.city.has_network = network
                self.start()
                self.houses((7, FACTORY, "industrial", (-300, 5)))

                def grows_back(build):
                    body = build()
                    self.houses((8, FACTORY, "industrial", (-300, 5)))
                    return body
                self.city.next = [grows_back]
                stopped = self.run_order()
                self.assertEqual((stopped["code"], self.torn(), self.built()), ("PREVIEW_BLOCKED", ["7"], []))
                self.assertIn("已先拆掉挡路的自长建筑 1 栋", stopped["reason"]["message"])

    def test_resume_does_not_demolish_twice(self):
        self.start()
        self.houses(*((i, FACTORY, "industrial", (-300 + 40 * i, 5)) for i in range(3)))
        stopped = self.run_order(max_ops=1)
        self.assertEqual((stopped["code"], self.torn(), self.built()), ("LIMIT_REACHED", ["0"], []))
        for built in (True, False):  # 进程断在拆第二栋：已经拆掉；随后又断在第三栋：还没发出
            self.city.next = [killed(built)]
            with self.assertRaises(KeyboardInterrupt):
                self.run_order()
        done = self.run_order()
        self.assertEqual(done["code"], "STEP_UNKNOWN", done)
        self.assertEqual((self.torn(), self.built()), (["0", "1", "2"], []))
        records = self.order()["removed"]
        self.assertEqual(sorted(r["entity"]["index"] for r in records if not r.get("unconfirmed")), [0, 1])
        self.assertEqual([r["entity"]["index"] for r in records if r.get("unconfirmed")], [2])

    def test_building_that_will_not_go_stops(self):
        self.city.sticky = True
        self.start()
        self.houses((7, FACTORY, "industrial", (-300, 5)))
        stopped = self.run_order()
        self.assertEqual((stopped["code"], self.built(), self.order()["removed"]), ("GROWABLE_NOT_DEMOLISHED", [], []))

    def test_red_light_still_allows_no_demolition(self):
        self.audit(build_allowed=False, gap_fill_allowed=True, build_scope="LIFELINES_FIRST",
                   gap_fill=[{"facilities": ["water"], "prefabs": []}])
        self.start()
        self.houses((7, FACTORY, "industrial", (-300, 5)))
        self.assertEqual((self.run_order()["code"], self.city.formal()), ("PREVIEW_BLOCKED", []))

    def test_facility_step_clears_too(self):
        plan = self.small_plan(facilities=[{"id": "GB", "phase": 1, "service": "garbage", "prefab": "Landfill01",
                                            "place": "free", "rotation": 0, "x": 100, "z": 60}])
        plan["prefabs"]["Landfill01"] = {"building": {"lotMeters": {"width": 40, "depth": 40}}, "service": {"garbageCapacity": 1}}
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.houses((7, FACTORY, "industrial", (100, 60)))
        post = self.city.post

        def placing(path, q):
            if path == "/build/preview/place" and self.city.houses:
                self.city.posts.append((path, q))
                return {"verdict": "blocked", "errors": [{"type": "WouldDemolishBuildings", "count": 1}], "errorCount": 0,
                        "willDemolish": {"count": 1, "items": self.city.houses}}
            return post(path, q)
        with patch.object(self.city, "post", placing):
            stopped = self.run_order()
        self.assertEqual((self.torn(), [p for p, _ in self.city.formal() if p == "/build/place"]), (["7"], ["/build/place"]), stopped)

    def test_transit_line_lost_while_clearing_is_still_caught(self):
        self.start()
        self.houses((7, FACTORY, "industrial", (-300, 5)))
        self.city.lines = [{"name": "环线", "type": "bus", "stops": 4}]

        def cut(build):
            self.city.lines[0]["stops"] = 3
            return build()
        self.city.next = [cut]
        self.assertEqual(self.run_order()["code"], "RESTORE_PENDING")

    def test_older_order_that_owes_a_growable_is_let_go(self):
        self.start()
        self.edit_order(lambda order: order.update(outside_before=1, lines_before=[], restore=[
            {"op": "L1#1", "kind": "growable", "prefab": FACTORY, "at": [0, 0], "entity": {"index": 5, "version": 1}}]))
        self.city.outside = 1
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.order()["restore"], len(self.order()["removed"])), ([], 1))


class WarningTests(ExecutorCase):
    def warn(self, kind: str, at=(240, 0)) -> None:
        self.city.preview = {"verdict": "pass", "warnings": [{"type": kind, "position": xz(*at)}]}

    def test_connection_warning_stops_unless_the_step_accepts_it(self):
        self.city.has_network = False
        self.start()
        self.warn("NoRoadAccess")
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "PREVIEW_WARNING", stopped)
        self.assertEqual(self.city.formal(), [])
        self.edit_order(lambda order: [s.update(accept_warnings=["NoRoadAccess"]) for s in order["steps"]])
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_other_warnings_are_only_recorded(self):
        self.city.has_network = False
        self.start()
        self.warn("TightCurve")
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.order()["steps"][0]["result"]["preview"]["warnings"][0]["type"], "TightCurve")


class BatchRuleTests(NewBridgeCase):
    def test_batch_warning_needs_acceptance_on_the_step_it_sits_on(self):
        self.start(self.small_plan())
        self.city.preview = {"verdict": "pass", "warnings": [{"type": "NoRoadAccess", "position": xz(240, 0)}]}  # 落在 L2 上
        self.edit_order(lambda order: order["steps"][0].update(accept_warnings=["NoRoadAccess"]))
        stopped = self.run_order()
        self.assertEqual((stopped["code"], list(stopped["reason"]["by_step"])), ("PREVIEW_WARNING", ["L2#1"]), stopped)
        self.assertEqual(self.city.formal(), [])
        self.edit_order(lambda order: order["steps"][1].update(accept_warnings=["NoRoadAccess"]))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/network"])

    def test_batch_that_passes_is_still_checked_for_deletions(self):
        self.start(self.small_plan())
        relic = {"index": 5, "version": 1, "prefab": "RuinsOldMill01", "position": xz(240, 0), "building": True}
        self.city.preview = {"verdict": "pass", "result": {"deleted": [relic], "deletedCount": 1}}
        self.assertEqual(self.run_order()["code"], "DEMOLISH_PROTECTED")
        self.assertEqual(self.city.formal(), [])


class DriftTests(ExecutorCase):
    def test_frames_moving_between_steps_stop_the_run(self):
        self.city.has_network = False
        self.start()

        def reply(build):
            body = build()
            self.city.frame += 2645
            return body
        self.city.next = [reply]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], len(self.city.formal())), ("SIM_ADVANCED", "L2#1", 1), stopped)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")


class ZoningGateTests(NewBridgeCase):
    """划区保留批准的交通条件，凌晨和全城停驶数只作观察。"""

    def ready(self, zone: str = "Residential Low", density: str = "low") -> None:
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": zone, "density": density, "rect": [160 * n, 0, 160 * n + 80, 80]}
                                          for n in (0, 1)]))
        self.run_order()
        self.next_revision()
        self.city.population = 28_000

    def zones(self) -> int:
        return sum(path == "/build/zone" for path, _ in self.city.formal())

    def test_night_and_stopped_vehicles_do_not_block_an_approved_zone(self):
        for population, game_time in ((28000, "2027-01-05 04:00"), (900, None)):
            with self.subTest(population=population, game_time=game_time):
                self.setUp()
                self.ready()
                self.city.population = population
                self.city.game_time = game_time
                self.city.stopped_vehicles = 8000
                done = self.run_order()
                self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)

    def test_local_deadlock_blocks_the_affected_zone_below_5000_people(self):
        self.city.session["loadedFrameIndex"] = 600
        self.ready("EU Commercial Low")
        self.city.population = 900
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"position": xz(24, 24)}], "vehiclesInLoop": 2}]
        self.city.frame += 1
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], self.zones()), ("STOP_LINE", "Z0", 0), stopped)
        self.assertTrue(self.order()["construction_snapshot"]["frontage"]["Z0"])
        self.city.deadlock_items[0]["locations"][0]["position"] = xz(880, 480)
        self.city.frame += 1
        done = self.run_order()
        self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)

    def test_campaign_retains_approved_bottleneck_and_driving_vehicle_limits(self):
        for jams, driving, allowed in ((3, 840, True), (4, 840, False), (3, 841, False)):
            with self.subTest(jams=jams, driving=driving):
                self.setUp()
                self.ready()
                approval_path = Path(self.order()["approval"])
                approval = json.loads(approval_path.read_text(encoding="utf-8"))
                approval["zoning_release"] = {"bottlenecks_max": 3, "driving_per_1000": 30, "stopped_per_1000": 4}
                approval_path.write_text(json.dumps(approval), encoding="utf-8")
                self.city.bottlenecks, self.city.driving_vehicles, self.city.stopped_vehicles = jams, driving, 8000
                done = self.run_order(keep_going=True)
                self.assertEqual(self.zones(), 2 if allowed else 0, done)
                if allowed:
                    self.assertEqual(done["code"], "PHASE_DONE", done)
                else:
                    self.assertEqual(done["sent"], 0, done)
                    mark = "实际堵点" if jams > 3 else "每千人实际行驶"
                    if done["code"] == "ZONING_BUSY":
                        self.assertEqual(done["op_id"], "Z0", done)
                        self.assertTrue(any(mark in reason for reason in done["reason"]["reasons"]), done)
                    else:
                        self.assertEqual((done["code"], done["blocked"]),
                                         ("PHASE_PARTIAL", {"Z0": "ZONING_BUSY", "Z1": "ZONING_BUSY"}), done)
                        for step in self.order()["steps"][-2:]:
                            self.assertIn(mark, step["result"]["blocked"]["reason"])

    def test_unknown_zone_is_reconciled_after_recompile_without_sending_twice(self):
        self.ready()
        self.city.game_time = "2027-01-05 04:00"
        self.city.next = [timeout(built=False)]
        unknown = self.run_order()
        self.assertEqual((unknown["code"], self.zones()), ("STEP_UNKNOWN", 1), unknown)
        self.next_revision()
        unknown = self.run_order()
        self.assertEqual((unknown["code"], self.zones()), ("STEP_UNKNOWN", 1), unknown)
        self.city.build(*(next((path, args) for path, args in self.city.formal() if path == "/build/zone")))
        done = self.run_order()
        self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)
        self.assertEqual([s["attempts"] for s in self.order()["steps"] if s["route"] == "/build/zone"], [1, 1])

    def test_evening_small_city_and_industry_pass(self):
        for name, zone, changes in (("晚上 9 点", "Residential Low", {"game_time": "2027-01-04 21:00"}),
                                    ("冷启动凌晨", "Residential Low", {"population": 900, "game_time": "2027-01-05 04:00"}),
                                    ("凌晨放工业", "Industrial Manufacturing", {"game_time": "2027-01-05 04:00"})):
            with self.subTest(name):
                self.setUp()
                self.ready(zone)
                for key, value in changes.items():
                    setattr(self.city, key, value)
                done = self.run_order()
                self.assertEqual((done["code"], self.zones()), ("PHASE_DONE", 2), done)


class SkipTests(ExecutorCase):
    def test_named_zone_and_facility_steps_stay_pending(self):
        self.start(sample())
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        sha = self.order()["plan_sha256"]
        for bad in ({"skip": ["Z1"]}, {"skip": ["L1#1"], "skip_reason": "测试"}, {"skip": ["无此步骤"], "skip_reason": "测试"}):
            self.assertEqual(self.run_order(**bad)["code"], "SKIP_INVALID", bad)
        done = self.run_order(skip=["Z1"], skip_reason="办公需求不足")
        self.assertEqual((done["code"], done["skipped"], self.states()["Z1"]), ("PHASE_DONE", ["Z1"], "pending"), done)
        self.assertNotIn("/build/zone", [path for path, _ in self.city.formal()])
        step = next(s for s in self.order()["steps"] if s["op_id"] == "Z1")
        self.assertEqual((step["result"]["skipped"]["reason"], self.order()["plan_sha256"]), ("办公需求不足", sha))

    def test_stop_used_by_a_line_cannot_be_skipped(self):
        plan = sample()
        order = {"steps": [{"op_id": "F6", "state": "pending", "route": "/transit/stops/place",
                            "expect": {"kind": "transit_stop"}}]}
        with self.assertRaises(pe.Halt):
            pe._check_skip(order, plan, {"F6"}, "测试")
        pe._check_skip(order, {**plan, "transit": []}, {"F6"}, "测试")


class StopLineTests(ExecutorCase):
    def ready(self, hours: float = 6) -> None:
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = hours
        self.start(plan)
        self.run_order()
        self.next_revision()

    def sims(self) -> list:
        return [float(q["hours"]) for path, q in self.city.formal() if path == "/sim/run" and not q.get("cancel")]

    def test_growth_runs_in_one_hour_segments(self):
        self.ready(3.5)
        self.city.bottlenecks = 1
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertTrue(all(h <= 1 for h in self.sims()) and len(self.sims()) == 4, self.sims())

    def test_population_at_80_percent_of_the_cap_stops(self):
        self.ready()
        self.city.per_hour = 201  # 上限 500，增加到 400 就停
        self.edit_order(lambda order: [s.pop("stop_lines", None) for s in order["steps"]])  # 旧工单没有停手线
        stopped = self.run_order()
        self.assertEqual((stopped["code"], len(self.sims()), self.city.speed), ("STOP_LINE", 2, 0), stopped)
        self.assertEqual(self.states()["growth#1"], "sent")

    def test_deadlock_or_outage_stops_before_advancing(self):
        self.ready()
        for change in ({"deadlocks": 1}, {"icons": [{"type": "Water Notification", "target": {"index": 3, "version": 1}}]},
                       {"facts": {"water": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 2},
                                  "electricity": {"buildingsWithoutPower": 0}}}):
            with self.subTest(change=change):
                self.city.deadlocks, self.city.icons, self.city.facts = 0, [], None
                for key, value in change.items():
                    setattr(self.city, key, value)
                stopped = self.run_order()
                self.assertEqual((stopped["code"], self.sims()), ("STOP_LINE", []), stopped)

    def observe(self, out: str = "watch.json", hours: float = 2, **options) -> dict:
        order = self.order()
        record = work_order_lock.acquire(**{key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")},
                                         lock_path=self.lock_path)
        try:
            return pe.observe(self.dir / "work-orders" / "plan-a-p1.json", record["token"], self.dir / out, hours=hours,
                              transport=self.city, **{"max_seconds": 600, **options})
        finally:
            work_order_lock.release(record["token"], lock_path=self.lock_path)

    def test_observe_reads_queues_without_entity_and_stops_on_line(self):
        self.ready()
        built = len(self.city.formal())
        self.city.queue_heads = [{"vehiclesQueued": 5, "location": {"kind": "road", "prefab": "Medium Road"}}]
        done = self.observe()
        self.assertEqual((done["code"], done["readings"]), ("OBSERVE_DONE", 3), done)
        saved = json.loads((self.dir / "watch.json").read_text(encoding="utf-8"))
        self.assertIsNone(saved["readings"][0]["queues"][0]["entity"])
        self.assertEqual({path for path, _ in self.city.formal()[built:]}, {"/sim/run"})
        self.city.deadlocks = 1
        frame = self.city.frame
        self.assertEqual((self.observe("stop.json")["code"], self.city.frame), ("STOP_LINE", frame))

    def test_brief_observe_pauses_itself_and_releases_only_when_done(self):
        self.ready()
        self.city.speed = 2  # 游戏在跑
        done = self.observe(brief=True)
        self.assertEqual((done["code"], done["simulation"]["released"], self.city.speed), ("OBSERVE_DONE", True, 2.0), done)
        self.city.deadlocks = 1
        stopped = self.observe("stop.json", brief=True)
        self.assertEqual((stopped["code"], stopped["simulation"]["released"], self.city.speed), ("STOP_LINE", False, 0), stopped)

    def test_brief_observe_cut_short_goes_on_for_one_segment(self):
        self.ready()
        self.city.speed, self.city.stride = 2, 100
        with patch.object(pe.time, "monotonic", side_effect=iter(range(0, 10 ** 6, 300)).__next__):  # 每看一次表过 300 秒
            half = self.observe(brief=True)
        self.assertEqual((half["code"], half["simulation"]["released"]), ("LIMIT_REACHED", True), half)
        self.assertLessEqual(half["simulation"]["auto_pause_frame"] - self.city.frame, pe.GROWTH_SEGMENT_H * pe.FRAMES_PER_HOUR + 1)

    def test_brief_observe_cut_short_reports_a_crossed_line_as_a_stop(self):
        self.ready()
        self.city.speed, self.city.stride, self.city.deadlocks = 2, 100, 1
        stopped = self.observe(brief=True, max_seconds=0)
        self.assertEqual((stopped["code"], stopped["ok"], stopped["simulation"]["released"]), ("STOP_LINE", False, False), stopped)

    def hourly(self, *counts: int) -> None:
        """瓶颈数按推进开始后的第几个游戏小时取值。"""
        start = self.city.frame
        self.city.bottlenecks = lambda: counts[min(round((self.city.frame - start) / pe.FRAMES_PER_HOUR), len(counts) - 1)]

    def test_move_in_bottleneck_spike_that_settles_does_not_stop(self):
        self.ready(10)
        # 先冲到 14 一小时就回落；再冲一次，满 4 小时都不少于 8 处但在减少（14 到 9）。
        self.hourly(0, 3, 14, 3, 14, 13, 12, 10, 9, 3)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_four_hours_of_bottlenecks_without_approved_threshold_are_reported(self):
        self.ready()
        self.city.bottlenecks = 9
        done = self.run_order()
        self.assertEqual((done["code"], len(self.sims()), self.city.speed), ("PHASE_DONE", 6, 0), done)
        growth = next(s for s in self.order()["steps"] if s["op_id"] == "growth#1")
        self.assertEqual({reading["bottlenecks"] for reading in growth["result"]["readings"]}, {9})

    def test_short_observes_keep_the_bottleneck_observation_without_a_default_stop(self):
        self.ready()
        self.city.bottlenecks = 8
        self.assertEqual(self.observe()["code"], "OBSERVE_DONE")
        self.assertEqual(self.observe()["code"], "OBSERVE_DONE")

    def test_game_left_running_is_paused_and_read_before_going_on(self):
        self.ready(5)
        self.city.deadlocks = 1
        self.assertEqual(self.run_order()["code"], "STOP_LINE")
        self.city.speed, self.city.auto_pause, self.city.per_hour = 4, 10 ** 9, 2000  # 市长手动取消了暂停
        self.city.stride, frame = 1000, self.city.frame
        stopped = self.run_order()
        self.assertEqual((stopped["code"], self.city.speed, self.sims()), ("STOP_LINE", 0, []), stopped)
        self.assertLess(self.city.frame - frame, pe.FRAMES_PER_HOUR)  # 发现在跑就暂停读数，不等目标帧

    def test_raised_cap_replaces_the_old_one_after_recompiling(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 3
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.city.per_hour = 201
        self.assertEqual(self.run_order()["code"], "STOP_LINE")
        plan["phases"][0]["population_add_max"] = 5000
        self.write_plan(plan)
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_people_already_on_the_way_are_not_counted_as_growth(self):
        """开工前就在搬家途中的 233 人不算本期新增（特拉普第 42 期，2026-12-25）。上限 500，到 80% 停。"""
        for grown, code in ((350, "PHASE_DONE"), (450, "STOP_LINE")):
            with self.subTest(grown=grown):
                self.setUp()
                self.city.moving_in = 233
                self.ready(1)
                self.city.per_hour = grown
                self.assertEqual(self.run_order()["code"], code)

    def test_one_unread_population_is_not_remembered_as_the_base(self):
        self.ready(2)
        self.city.population, self.city.per_hour = 5000, 0
        original = self.city.get
        self.city.get = lambda path, q: {} if path == "/city/overview" else original(path, q)
        self.assertEqual((self.run_order()["code"], self.sims()), ("STOP_LINE", []))
        self.city.get = original
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def grown_city(self, homes: int, density: str = "medium") -> None:
        """第一期一块住宅分区已划过、长出一栋 L2 的楼；全城只有这一栋。上限 500，到 400 停。"""
        plan = self.small_plan(zones=[{**sample()["zones"][0], "zone": f"Residential {density.title()}", "density": density}])
        plan["phases"][0]["growth_window_hours"] = 1
        self.zone_rect = plan["zones"][0]["rect"]
        self.write_plan(plan)
        self.city.population = 5000
        self.city.buildings.append({"entity": {"index": 900, "version": 1}, "kind": "residential", "facingDegrees": 0,
                                    "prefab": f"EU_Residential{density.title()}01_L2_4x5",
                                    "position": {"x": sum(self.zone_rect[::2]) / 2, "z": sum(self.zone_rect[1::2]) / 2}})
        self.city.extra = {"city_facts": {"schemaVersion": 1, "sections": {"housing": {"ok": True, "data": {
                               "total": {"households": 2500}, "byDensity": {density: {"homes": homes}}}}}},
                           "buildings": {"buildings": list(self.city.buildings)},
                           "city_overview": {"population": 5000, "populationWithMoveIn": 5000}}
        self.compile()

    def settled(self) -> dict:
        """按现场重定人口上限的起点，写回工单。"""
        order = self.order()
        pe.settle_growth(Mock(read=lambda path, **q: self.city.get(path, q)), order)
        self.edit_order(lambda old: (old.clear(), old.update(order)))
        return order

    def test_people_brought_by_other_phases_do_not_block_a_resumed_phase(self):
        """第 56 期（特拉普，2026-12-26）：停着的时候别的分期带来 2.7 万人，它自己一户没长，续跑就触上限。"""
        self.ready(1)
        self.edit_order(lambda order: (order.pop("growth_own"), order.update(growth_base={"population": 1000})))  # 旧工单只有开工人口
        done = self.run_order()
        self.assertEqual((done["code"], self.order()["growth_own"]["people"]), ("PHASE_DONE", 0), done)

    def test_own_people_stay_counted_through_stops_and_recompiles(self):
        self.grown_city(homes=180)  # 180 户 × 2.1 人 = 378 人，离停手线 400 只差 22
        self.edit_order(lambda order: order.update(growth_base={"population": 1000}))
        for _ in range(3):
            self.city.frame += 20_000  # 停着的时候城市自己走，别的分期又带来 1000 人
            self.city.population += 1000
            order = self.settled()
            self.assertEqual((order["growth_own"]["people"], order["growth_base"]["population"]), (378, self.city.population - 378))
            self.next_revision()
        self.city.buildings.clear()  # 楼拆了，额度也不还
        self.city.frame += 20_000
        self.assertEqual(self.settled()["growth_own"]["people"], 378)
        lines = {**pe.GROWTH_STOP_LINES, "population_add_max": 500}
        reading = {**dict.fromkeys(("bottlenecks", "deadlocks", "no_water", "sewage_backup", "no_power"), 0), "frame": 1}
        for more, stops in ((21, False), (22, True)):
            found = pe._breaches({**reading, "population_with_move_in": self.city.population + more}, self.order()["growth_base"], lines, [])
            self.assertEqual(bool(found), stops, found)
        self.assertIn("其中 378 是续跑前本期已带来的", found[0])

    def test_a_phase_that_used_its_quota_stops_and_says_it_is_an_estimate(self):
        self.grown_city(homes=200)  # 420 人
        first = self.run_order()
        self.assertEqual((first["code"], first["sent"]), ("CHECKPOINT", 2), first)
        self.next_revision()
        stopped = self.run_order(brief=True)  # 当前住宅放地仍受既有批准人口额度约束。
        self.assertEqual((stopped["code"], stopped["sent"]), ("STOP_LINE", 0), stopped)
        quota = stopped["population_quota"]
        self.assertEqual((quota["cap"], quota["own"], quota["left"]), (500, 420, 80))
        self.assertIn("估算", quota["basis"])

    def test_own_people_count_before_work_starts_even_when_the_start_was_taken_off(self):
        self.grown_city(homes=200)  # 420 人，停手线 400
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        order = self.order()
        pe.settle_growth(Mock(read=lambda path, **q: self.city.get(path, q)), order, counting=False)  # 连续施工在等待时停下
        self.assertEqual(order["growth_own"]["people"], 420)
        order.pop("growth_base", None)
        self.assertNotIn("growth_base", order)
        self.edit_order(lambda old: (old.clear(), old.update(order)))
        stopped = self.run_order(brief=True)
        self.assertEqual((stopped["code"], stopped["sent"]), ("STOP_LINE", 0), stopped)

    def test_observing_again_goes_on_counting_until_the_city_walks_by_itself(self):
        self.ready()
        self.city.per_hour = 150  # 每次看 2 小时涨 300，停手线 400
        self.edit_order(lambda order: order.update(growth_base={"population": self.city.get("/city/overview", {})["populationWithMoveIn"]}))
        self.assertEqual([self.observe()["code"] for _ in range(3)], ["OBSERVE_DONE", "STOP_LINE", "STOP_LINE"])
        self.city.frame += int(pe.FRAMES_PER_HOUR)  # 被打断时没走完的那一段
        self.assertEqual(self.observe()["code"], "STOP_LINE")
        self.city.frame += 20_000
        self.assertEqual(self.observe()["code"], "OBSERVE_DONE")

    def test_the_old_start_is_kept_when_own_people_cannot_be_estimated(self):
        for density, change in (("high", {}), ("medium", {"growth_rate": {}})):  # 高密没有实测口径；旧程序编的工单没带口径
            with self.subTest(density=density):
                self.setUp()
                self.grown_city(200, density)
                self.edit_order(lambda order: order.update(growth_base={"population": 1000}, **change))
                order = self.settled()
                self.assertEqual(order["growth_base"], {"population": 1000})
                self.assertIn("估不出", pe.growth_note(order, json.loads(self.plan_path.read_text(encoding="utf-8")))["population_quota"]["basis"])

    def test_falling_population_or_an_older_save_never_widens_the_quota(self):
        self.grown_city(homes=100)  # 210 人
        self.assertEqual(self.settled()["growth_base"], {"population": 4790, "own": 210})
        holder = {"growth_base": {"population": 4790, "own": 210}}
        for now, start in ((4600, 4390), (4900, 4390)):  # 掉了 400 又涨回来：从最低处算起，不是从 4790
            base = pe._growth_base(holder, "growth_base", {"population_with_move_in": now}, own={"people": 210})
            self.assertEqual(base["population"], start)
        self.edit_order(lambda order: order["growth_own"].update(people=450))
        self.city.frame, self.city.population = 500, 3000  # 读回旧档：按现场重估，那条时间线上带来的不算
        order = self.settled()
        self.assertEqual((order["growth_own"]["people"], order["growth_base"]["population"]), (210, 2790))

    def test_observe_keeps_the_lines_tightened_in_the_work_order(self):
        self.ready()
        self.edit_order(lambda order: [s["stop_lines"].update(population_add_max=100)
                                       for s in order["steps"] if s["expect"]["kind"] == "sim"])
        self.city.per_hour = 150
        self.assertEqual(self.observe()["code"], "STOP_LINE")


class FunctionTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.audit(build_scope="LIFELINES_FIRST")
        self.start(sample())
        self.run_order()  # 停在检查点，三座水电污设施已建
        self.built = {b["prefab"]: b["entity"] for b in self.city.buildings}

    def test_just_built_is_not_yet_judged(self):
        found = self.verify()
        self.assertEqual((found["function"], len(found["function_unjudged"]), found["not_working"]), ("unjudged", 3, []))
        self.city.frame += 11000
        self.city.facts = self.full_facts()
        self.assertEqual(self.verify()["function"], "ok")

    def full_facts(self) -> dict:
        """六个分区齐全，三座水电污设施都有出力读数。"""
        def entry(prefab: str, **readings) -> dict:
            return {"items": [{"entity": self.built[prefab], **readings}]}

        return {**{name: {} for name in ("garbage", "education", "healthcare", "safety")},
                "water": {"pumps": entry("WaterPumpingStation01", capacity=100, lastProduction=50),
                          "outlets": entry("SewageOutlet01", capacity=100, lastProcessed=50)},
                "electricity": {"producers": entry("WindTurbine01", capacity=100, lastProduction=50)}}

    def test_unread_output_is_not_reported_as_working(self):
        self.city.frame += 11000
        missing_entry = self.full_facts()
        missing_entry["water"]["pumps"] = {"items": []}
        missing_section = self.full_facts()
        del missing_section["safety"]
        for facts, unjudged in ((None, 3), (missing_section, 3), (missing_entry, 1)):
            with self.subTest(unjudged=unjudged):
                self.city.facts = facts
                found = self.verify()
                self.assertEqual((found["function"], len(found["function_unjudged"]), found["not_working"]),
                                 ("unjudged", unjudged, []))

    def test_idle_weather_and_waste_plants_are_not_faults(self):
        dark = {"capacity": 0, "lastProduction": 0, "efficiencyPercent": 0.0}
        for prefab, item, broken in (("SolarPowerStation01", dark, False), ("WindTurbine01", dark, False),
                                     ("IncinerationPlant01", {"type": "garbage", "capacity": 0, "efficiencyPercent": 95.0}, False),
                                     ("IncinerationPlant01", {"type": "garbage", "capacity": 0, "efficiencyPercent": 0.0}, True),
                                     ("CoalPowerPlant01", {"type": "fuel", "capacity": 0, "efficiencyPercent": 95.0}, True)):
            with self.subTest(prefab=prefab, item=item):
                self.assertEqual(pe._no_output(prefab, "electricity", item, {}) is not None, broken)

    def test_recompiling_keeps_the_frame_the_facility_was_sent_at(self):
        self.city.facts = self.full_facts()
        self.city.facts["water"]["pumps"]["items"][0]["lastProduction"] = 0
        self.next_revision()
        found = self.verify()  # 帧号没动：重编后仍算刚建完，不能判出力为 0
        self.assertEqual((found["function"], found["not_working"]), ("unjudged", []))

    def test_unconnected_or_idle_facility_is_not_working(self):
        self.city.frame += 11000
        pump, turbine = self.built["WaterPumpingStation01"], self.built["WindTurbine01"]
        self.city.facts = {"water": {"pumps": {"items": {"items": [
            {"entity": pump, "capacity": 100, "lastProduction": 0}]}}},
            "electricity": {"producers": {"items": [{"entity": turbine, "capacity": 0, "lastProduction": 0}]}}}
        self.city.icons = [{"type": "Pipeline Not Connected", "target": self.built["SewageOutlet01"]},
                           {"type": "Leveling Building", "target": turbine}]
        found = self.verify()
        self.assertEqual({item["prefab"]: item["reasons"] for item in found["not_working"]},
                         {"WaterPumpingStation01": ["出力为 0"], "SewageOutlet01": ["Pipeline Not Connected"]})
        self.assertFalse(found["complete"])


class GrowthTests(ExecutorCase):
    def test_growth_pauses_on_exit_and_only_runs_what_is_left(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        target = 1000 + 72 * 262144 // 24
        self.city.forced = "popup"
        held = self.run_order()
        self.assertEqual(held["code"], "SIM_HELD")
        for word in ("自行继续", "跑完本段", "72.0 游戏小时"):
            self.assertIn(word, held["reason"])
        self.assertEqual([q for path, q in self.city.formal() if path == "/sim/run"], [])
        self.city.forced = None
        with patch.object(pe._Run, "spent", side_effect=[False] * 3 + [True] * 9):
            result = self.run_order()
        self.assertEqual((result["code"], self.city.speed), ("LIMIT_REACHED", 0))
        self.assertLess(self.city.frame, target)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.city.speed, 0)
        self.assertLessEqual(abs(self.city.frame - target), 64)

    def grown(self) -> int:
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        return self.city.frame

    def test_older_save_after_growth(self):
        """(读回的帧号, 路还在不在)：都要先停，重编后按现场补做，不跳过也不卡死。"""
        start, target = 1000, self.grown()
        for frame, roads in ((1000, False), (400, False), (400_000, True), (1000, True)):
            with self.subTest(frame=frame, roads=roads):
                self.city.frame = frame
                if not roads:
                    self.city.nets.clear()
                self.assertEqual(self.run_order()["code"], "SAVE_ROLLED_BACK")
                self.next_revision()
                stopped = self.run_order()
                if not roads:  # 路重修过，要再过一次检查点
                    self.assertEqual(stopped["code"], "CHECKPOINT")
                    self.next_revision()
                    stopped = self.run_order()
                self.assertEqual(stopped["code"], "PHASE_DONE")
                if frame < start:  # 比上次开始还早，整个增长窗口重来
                    start, target = frame, frame + target - start
                self.assertLessEqual(abs(self.city.frame - target), 64)
                self.assertEqual(len(self.city.nets), 2)


HIGHWAY_AND_RAMP = ("Highway Oneway - 2 lanes", "Highway Oneway - 1 lane", "Medium Road")  # 快速路、匝道、次干路


class BriefTests(ExecutorCase):
    """短暂停：自己停下，做完放开；有半截工程、停手线、结果对不上时保持暂停。"""

    def setUp(self) -> None:
        super().setUp()
        self.city.stride, self.city.has_network = 100, False  # stride：游戏在跑时每读一次状态走的帧数

    def brief(self, speed: float | None = 2, **options) -> dict:
        """speed：开工时游戏在跑的倍速；None 为保持现状。"""
        if speed is not None:
            self.city.speed = speed
        return self.run_order(brief=True, **options)

    def traffic(self) -> list[str]:
        """正式请求的顺序：停下、放开、施工。"""
        names = {"/sim/control": "pause", "/sim/run": "run", "/build/road/connect": "road"}
        return [names.get(path, path) for path, _ in self.city.formal()]

    def held(self, result: dict, why: str) -> None:
        self.assertIs(result["simulation"]["released"], False, result)
        self.assertIn(why, result["simulation"]["why"])
        self.assertEqual(self.city.speed, 0)

    def three_roads(self, *prefabs: str) -> dict:
        """首尾相接的三段路；给了预制件名就依次换掉前几段。"""
        plan = self.small_plan()
        plan["nodes"].append({"id": "N4", "x": 480, "z": 200})
        plan["links"].append({"id": "L3", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N4"})
        for link, prefab in zip(plan["links"], prefabs):
            link["prefab"] = prefab
            plan["prefabs"][prefab] = {"network": {"width": 16, "maxSlope": 0.2}}
        return plan

    def test_running_game_is_paused_then_released_until_a_stop_frame(self):
        self.start()
        self.city.per_hour = 10 ** 6  # 还没推进过，没有开工人口可比，人口上限不查
        done = self.brief()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual(self.traffic(), ["pause", "road", "road", "run"])  # 停得不久，中途不换气
        target = 1100 + int(6 * pe.FRAMES_PER_HOUR)
        self.assertGreaterEqual(done["simulation"].pop("paused_seconds"), 0)
        self.assertEqual(done["simulation"], {"released": True, "paused": False, "speed": 2.0, "auto_pause_frame": target})
        self.assertEqual((self.city.speed, self.city.auto_pause), (2.0, target))
        self.assertEqual({k: v for k, v in self.order()["last_stop"]["simulation"].items() if k != "paused_seconds"}, done["simulation"])
        self.assertNotIn("growth_base", self.order())

    def test_snapshot_age_alone_allows_work_but_rollback_or_missing_frame_stops(self):
        self.start()  # 快照帧 1000
        hour = int(pe.FRAMES_PER_HOUR)
        self.city.frame = 500
        rolled = self.brief()
        self.assertEqual(rolled["code"], "SAVE_ROLLED_BACK", rolled)
        self.held(rolled, "SAVE_ROLLED_BACK")
        self.assertNotIn("road", self.traffic())
        self.city.frame = 1000 + 13 * hour
        done = self.brief()
        self.assertEqual((done["code"], done["sent"]), ("PHASE_DONE", 2), done)
        self.assertTrue(done["simulation"]["released"], done)
        self.edit_order(lambda order: order.pop("snapshot_frame"))
        self.city.posts.clear()
        old = self.brief()
        self.assertEqual((old["code"], self.city.posts, self.city.speed), ("WORK_ORDER_STALE", [], 2), old)

    def test_growth_run_by_this_order_does_not_age_the_snapshot(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.city.stride = 20_000
        self.assertEqual(self.brief()["code"], "PHASE_DONE")
        self.assertEqual(self.brief()["code"], "PHASE_DONE")  # 现场比快照晚 72 小时，是自己推进的
        self.city.auto_pause = 0  # 之后市长自己让游戏走了很久
        self.city.frame += 13 * int(pe.FRAMES_PER_HOUR)
        done = self.brief()
        self.assertEqual((done["code"], done["sent"]), ("PHASE_DONE", 0), done)

    def test_growth_left_half_way_does_not_age_the_snapshot(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.city.stride = 20_000  # 读一次状态就走完一段
        taken = self.order()["snapshot_frame"]

        def short_run() -> dict:
            with patch.object(pe._Run, "spent", side_effect=[False] * 9 + [True] * 9):
                return self.brief(speed=None)
        for _ in range(3):
            self.assertEqual(short_run()["code"], "LIMIT_REACHED")
        self.assertGreater(self.city.frame - taken, 12 * pe.FRAMES_PER_HOUR)
        self.city.auto_pause = 0
        self.city.frame += 13 * int(pe.FRAMES_PER_HOUR)  # 续办之间市长自己让游戏走了很久
        expected = self.order()["steps"][-1]["result"]["target_frame"]
        done = self.brief(speed=None)
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertLessEqual(abs(self.city.frame - expected), 64)

    def test_growth_left_half_way_goes_on_for_one_segment_unless_a_line_is_crossed(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.run_order()
        self.next_revision()
        for deadlocks in (0, 1):
            with self.subTest(deadlocks=deadlocks):
                def spent(job, deadlocks=deadlocks, calls=iter(range(99))) -> bool:
                    late = next(calls) >= 4
                    if late:
                        self.city.deadlocks = deadlocks  # 额度用完时才出事，推进途中没读到
                    return late
                with patch.object(pe._Run, "spent", spent):
                    half = self.brief()
                self.assertEqual((half["code"], half["op_id"]), ("STOP_LINE" if deadlocks else "LIMIT_REACHED", "growth#1"), half)
                if deadlocks:
                    self.held(half, "STOP_LINE")
                    self.assertIn("死锁", half["reason"]["reasons"][0])
                else:
                    self.assertIs(half["simulation"]["released"], True, half)
                    self.assertLessEqual(half["simulation"]["auto_pause_frame"] - self.city.frame, pe.GROWTH_SEGMENT_H * pe.FRAMES_PER_HOUR + 1)

    def test_no_default_bottleneck_stop_across_half_way_releases(self):
        plan = self.small_plan()
        plan["phases"][0]["growth_window_hours"] = 72
        self.start(plan)
        self.run_order()
        self.next_revision()
        self.city.bottlenecks, codes = 10, []
        start = self.city.frame
        for _ in range(4):
            goal = self.city.frame + 1.8 * pe.FRAMES_PER_HOUR  # 每轮推进约 1.8 游戏小时就用完额度
            with patch.object(pe._Run, "spent", lambda job, goal=goal: self.city.frame >= goal):
                codes.append(self.brief()["code"])
            if codes[-1] != "LIMIT_REACHED":
                break
            self.city.run_for(int(pe.FRAMES_PER_HOUR))  # 放开的那一段走完
        self.assertEqual(codes, ["LIMIT_REACHED"] * 4, codes)
        self.assertGreater(self.city.frame - start, 4 * pe.FRAMES_PER_HOUR)

    def test_an_audit_that_is_merely_unconfirmed_is_not_red_light_work(self):
        self.audit(build_allowed=False, build_blockers=["UNOBSERVABLE_MANUAL_CHECK"])
        self.start()
        done = self.brief()
        self.assertEqual((done["code"], done["sent"], done["simulation"]["released"]), ("PHASE_DONE", 2, True), done)
        self.assertEqual(done["city_audit"]["build_blockers"], ["UNOBSERVABLE_MANUAL_CHECK"])

    def test_red_light_work_is_not_stopped_by_what_it_is_there_to_fix(self):
        red = {"build_allowed": False, "traffic_fix_allowed": True, "traffic_fix": [{"key": "K"}]}
        self.audit(**red)
        self.start()
        allow = {"save_id": "sample-plan-save", "revision": self.revision, "approved_by": "市长", "evidence": "聊天记录",
                 "codes": ["K"], "steps": ["L1", "L2"]}
        self.city.deadlocks = 1
        half = self.brief(gap_fill_approval=allow, max_ops=1)
        self.assertEqual((half["code"], half["sent"]), ("LIMIT_REACHED", 1), half)
        self.held(half, "还没做完")
        self.held(self.brief(speed=None, gap_fill_approval=allow, max_seconds=0), "还没做完")  # 这次什么都没发，单子仍是半截
        done = self.brief(speed=None, gap_fill_approval=allow)
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertFalse(done["simulation"]["released"], done)
        self.assertEqual(self.city.speed, 0)

    def test_refused_start_on_a_stopped_game_says_why(self):
        self.start()
        self.city.frame = 500
        rolled = self.brief(speed=None)
        self.assertEqual(rolled["code"], "SAVE_ROLLED_BACK", rolled)
        self.held(rolled, "SAVE_ROLLED_BACK")
        self.assertEqual(self.traffic(), [])

    def test_a_pause_held_by_the_ui_is_reported(self):
        self.start(self.three_roads(*HIGHWAY_AND_RAMP))
        self.city.forced = "unfocused"
        half = self.brief(speed=None, max_ops=1)
        self.held(half, "只建了 1/2")
        self.assertEqual(half["simulation"]["forced_pause"], "unfocused")
        self.assertIn("没有停止帧", half["simulation"]["note"])

    def test_stop_line_read_after_pausing_keeps_it_paused(self):
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential Low", "density": "low",
                                           "rect": [0, 0, 160, 80]}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.posts.clear()
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"locations": [{"position": xz(24, 24)}], "vehiclesInLoop": 2}]
        stopped = self.brief()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("STOP_LINE", "Z1", 0), stopped)
        self.held(stopped, "STOP_LINE")
        self.assertEqual(self.traffic(), ["pause"])

    def test_no_breath_inside_an_expressway_group_but_one_after_it(self):
        self.start(self.three_roads(*HIGHWAY_AND_RAMP))
        with patch.object(pe, "HOLD_S", 0):
            done = self.brief()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual(self.traffic(), ["pause", "road", "road", "run", "pause", "road", "run"])

    def test_half_built_expressway_group_is_not_released(self):
        self.start(self.three_roads(*HIGHWAY_AND_RAMP))
        half = self.brief(max_ops=1)
        self.assertEqual(half["code"], "LIMIT_REACHED", half)
        self.held(half, "只建了 1/2")
        self.next_revision()  # 重编后步骤都回到待办，仍要认得这一组动过
        again = self.brief(max_ops=0)
        self.assertEqual(again["code"], "LIMIT_REACHED", again)
        self.held(again, "只建了 0/2")
        rest = self.brief(speed=None)
        self.assertEqual((rest["code"], rest["simulation"]["released"], self.city.speed), ("PHASE_DONE", False, 0), rest)

    def cut_a_highway(self) -> dict:
        """第一段路施工时拆掉远处的一段高速，预演如实列出。"""
        self.city.add_net("Highway Oneway - 2 lanes", [(2000, -200), (2000, 200)])
        road = self.city.nets[-1]
        self.city.preview = {"verdict": "pass", "result": {"deletedCount": 1, "deleted": [
            {**road["road"], "prefab": road["prefab"], "position": xz(2000, 0), "building": False}]}}

        def reply(build):
            body = build()
            self.city.nets.remove(road)
            return body
        self.city.next = [reply]
        return road

    def test_unrestored_demolition_is_not_released_and_the_records_are_untouched(self):
        self.start()
        self.cut_a_highway()
        self.city.lines = [{"name": "环线", "type": "bus", "stops": 4}]
        half = self.brief(max_ops=1)
        self.assertEqual(half["code"], "LIMIT_REACHED", half)
        self.held(half, "还没还回去")
        order = self.order()
        self.assertEqual(("ok" in order["restore"][0], "lines_before" in order), (False, True))  # 放开条件只读
        self.city.preview = {"verdict": "pass"}
        self.city.add_net("Highway Oneway - 2 lanes", [(2000, -200), (2000, 200)])
        done = self.brief()
        self.assertEqual((done["code"], done["simulation"]["released"]), ("PHASE_DONE", True), done)

    def test_no_breath_while_something_is_not_restored(self):
        self.start(self.three_roads())
        self.cut_a_highway()
        with patch.object(pe, "HOLD_S", 0):
            stopped = self.brief()
        self.assertEqual(stopped["code"], "RESTORE_PENDING", stopped)
        self.held(stopped, "RESTORE_PENDING")
        self.assertNotIn("run", self.traffic())

    def test_empty_city_is_not_released(self):
        self.city.population = 0
        self.start(self.three_roads())
        with patch.object(pe, "HOLD_S", 0):
            done = self.brief()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.held(done, "还没有居民")
        self.assertNotIn("run", self.traffic())

    def test_refused_preview_releases_but_a_mismatch_stays_paused(self):
        self.start()
        self.city.preview = {"verdict": "blocked"}
        refused = self.brief()
        self.assertEqual((refused["code"], refused["simulation"]["released"], self.city.speed), ("PREVIEW_BLOCKED", True, 2.0),
                         refused)
        self.city.preview = {"verdict": "pass"}
        self.city.next = [lambda build: {"built": True}]  # 桥说建了，现场没有
        wrong = self.brief()
        self.assertEqual(wrong["code"], "READBACK_MISMATCH", wrong)
        self.held(wrong, "READBACK_MISMATCH")

    def test_city_moving_during_a_breath_is_not_foreign(self):
        self.start(self.three_roads())

        def breathe(seconds):
            if seconds == pe.BREATH_S:
                self.city.run_for(5000)
        with patch.object(pe, "HOLD_S", 0), patch.object(pe.time, "sleep", side_effect=breathe):
            done = self.brief()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual(self.traffic(), ["pause", "road", "run", "pause", "road", "run", "pause", "road", "run"])
        sent = [step["result"]["sent_frame"] for step in self.order()["steps"]]
        self.assertGreater(sent[2] - sent[0], 10_000)

    def test_unpause_between_two_steps_is_still_caught_and_paused_again(self):
        self.start()

        def reply(build):
            body = build()
            self.city.speed = 1  # 市长在停着的时候取消了暂停
            return body
        self.city.next = [reply]
        stopped = self.brief()
        self.assertEqual(stopped["code"], "SIM_ADVANCED", stopped)
        self.held(stopped, "SIM_ADVANCED")

    def test_no_breath_when_the_budget_cannot_cover_it(self):
        self.start(self.three_roads())
        with patch.object(pe, "HOLD_S", 0):
            self.assertEqual(self.brief(max_seconds=10)["code"], "PHASE_DONE")
        self.assertEqual(self.traffic(), ["pause", "road", "road", "road", "run"])

    def test_failed_release_does_not_hide_the_stop_code(self):
        self.start()
        post = self.city.post
        self.city.post = lambda path, q: (500, {"error": "boom"}) if path == "/sim/run" else post(path, q)
        for verdict, code in (("blocked", "PREVIEW_BLOCKED"), ("pass", "PHASE_DONE")):
            with self.subTest(code=code):
                self.city.preview = {"verdict": verdict}
                result = self.brief()
                self.assertEqual((result["code"], result["simulation"]["released"]), (code, False), result)
                self.assertIn("SIM_CONTROL_FAILED", result["simulation"]["error"])
                self.assertEqual(self.order()["last_stop"]["code"], code)

    def test_killed_during_a_breath_resumes(self):
        self.start(self.three_roads())

        def die(seconds):
            if seconds == pe.BREATH_S:
                raise KeyboardInterrupt
        with patch.object(pe, "HOLD_S", 0), patch.object(pe.time, "sleep", side_effect=die):
            with self.assertRaises(KeyboardInterrupt):
                self.brief()
        self.assertEqual((self.city.speed, len(self.city.nets)), (2.0, 1))  # 游戏在跑
        self.assertGreater(self.city.auto_pause, self.city.frame)  # 到时自己停
        done = self.brief(speed=None)
        self.assertEqual((done["code"], len(self.city.nets)), ("PHASE_DONE", 3), done)


class VerifyTests(ExecutorCase):
    def test_split_wrong_prefab_shifted_and_extra(self):
        before = self.city.snapshot(1)
        plan = self.small_plan()
        self.start(plan)
        self.city.add_net("Large Road", [(-600, 0), (-400, 0)])
        self.city.add_net("Large Road", [(-400, 0), (-150, 0)])
        self.city.add_net("Large Road", [(-150, 0), (0, 0)])
        self.city.add_net("Medium Road", [(0, 0), (480, 0)])
        found = self.verify(baseline=before)
        self.assertEqual((found["built"], found["deviated"], found["extra"]), (["L1#1"], ["L2#1"], []))

        self.city.nets[3]["prefab"] = "Small Road"
        self.city.add_net("Small Road", [(200, 0), (200, 90)])
        found = self.verify(baseline=before)
        self.assertEqual((found["built"], [e["at"] for e in found["extra"]]), (["L1#1", "L2#1"], [[200, 45]]))
        self.assertFalse(found["complete"])

        # 端点都在吸附距离内，但中点偏了 6 m。
        self.city.nets[3:] = []
        self.city.add_net("Small Road", [(0, 0), (160, 8), (320, 8), (480, 0)])
        self.assertEqual(self.verify()["deviated"], ["L2#1"])

    def test_missing_short_link_between_two_streets(self):
        plan = self.small_plan()
        plan["nodes"] = [{"id": f"N{i}", "x": x, "z": 0} for i, x in enumerate((-600, 0, 12, 200))]
        plan["links"] = [{"id": f"L{i}", "phase": 1, "net": "road", "prefab": "Large Road", "from": f"N{i}", "to": f"N{i + 1}"}
                         for i in range(3)]
        self.start(plan)
        for x0, x1 in ((-600, -200), (-200, 0), (12, 200)):
            self.city.add_net("Large Road", [(x0, 0), (x1, 0)])
        found = self.verify()
        self.assertEqual((found["built"], found["missing"]), (["L0#1", "L2#1"], ["L1#1"]))

    def test_neighbours_do_not_stand_in_for_a_missing_block(self):
        self.write_plan(sample())
        self.compile()
        gap = "G1/x1/1#1"
        for step in self.order()["steps"]:
            if step["expect"]["kind"] == "net" and step["op_id"] != gap:
                self.city.build(step["route"], {k: str(v) for k, v in step["params"].items()})
        found = self.verify()
        self.assertEqual([op for op in found["missing"] if "#" in op], [gap])
        self.assertEqual(found["deviated"], [])


class LaneCity(FakeCity):
    """认得换路和路口控制的假桥。patched 为假是现装桥：路口回读只有 trafficLights，/build/junction 只认 mode、忽略 dryRun。"""

    def __init__(self, patched: bool = True) -> None:
        super().__init__()
        self.patched = patched
        self.controls: dict[tuple, str] = {}
        self.turns: dict[int, dict] = {}  # 路段编号 → {"ban": [...], "crosswalkSetting": ...}
        self.facts = {"roadTypes": {"types": [{"prefab": "Large Road Asymmetric", "carLanesForward": 4, "carLanesBackward": 3}]}}

    def snapshot(self, revision: int) -> dict:
        """路口处的路段共用节点编号，和游戏一样；(-600, 0) 接在地图高速的端点上。"""
        data = super().snapshot(revision)
        roads = data["road_graph"]["roads"]
        del roads[len(roads) - len(self.nets):]
        for road in self.edges():
            ids = {f"{end}Node": 2 if self.place(road[end]) == (-600, 0) else 100 + road[f"{end}Node"] for end in ("start", "end")}
            roads.append({**{k: v for k, v in road.items() if k != "curve"}, **ids, "controls": road["curve"]})
        return data

    @staticmethod
    def place(position: dict) -> tuple:
        return round(position["x"]), round(position["z"])

    def get(self, path: str, q: dict):
        reply = super().get(path, q)
        if path != "/city/road-graph":
            return reply
        for node in reply["junctions"]:
            control = self.controls.get(self.place(node["position"]), "default")
            node["trafficLights"] = control in ("default", "lights")
            if not self.patched or node["roadsConnected"] < 3:
                continue
            node["control"], node["approaches"] = control, []
            for road in self.edges():
                for end, far in (("start", "end"), ("end", "start")):
                    if road[f"{end}Node"] == node["node"]["index"]:
                        dx, dz = road[far]["x"] - road[end]["x"], road[far]["z"] - road[end]["z"]
                        state = self.turns.get(road["road"]["index"], {})
                        node["approaches"].append({"road": road["road"], "end": end, "ban": state.get("ban", []),
                                                   "bearing": math.degrees(math.atan2(dx, dz)) % 360,
                                                   "crosswalkSetting": state.get("crosswalkSetting", "default"),
                                                   "crosswalk": state.get("crosswalkSetting") != "remove"})
        return reply

    def post(self, path: str, q: dict):
        if path == "/build/junction" and q.get("dryRun"):  # 预演不占 next 里排给正式请求的应答
            if not self.patched:
                raise AssertionError("现装桥忽略 dryRun 并直接改，绝不能带")
            self.posts.append((path, q))
            return self.preview
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/road/replace":
            index = int(q["roads"].split(":")[0])
            net = next(n for n in self.nets if n["road"]["index"] == index)
            net["prefab"] = q["prefab"]
            if q["invert"] == "true":
                c = net["curve"]
                net.update(start=net["end"], end=net["start"], curve=c[3:] + c[:3])
            return {"replaced": 1}
        if path == "/build/junction":
            node = next(n for road in self.edges() for n, i in ((road["start"], road["startNode"]), (road["end"], road["endNode"]))
                        if i == int(q["index"]))
            if "mode" in q:
                self.controls[self.place(node)] = q["mode"]
            if self.patched:
                for item in filter(None, q.get("bans", "").split(",")):
                    road, _, turn = item.split(":")
                    self.turns.setdefault(int(road), {}).setdefault("ban", []).append(turn)
                for item in filter(None, q.get("crosswalks", "").split(",")):
                    road, _, action = item.split(":")
                    self.turns.setdefault(int(road), {})["crosswalkSetting"] = action
            return {"upgraded": True}
        return super().build(path, q)


class LaneRunTests(ExecutorCase):
    """进口加宽和路口控制：(0, 0) 处四条大型路。方位角 90 东、270 西。"""

    def lane_plan(self, **extra) -> dict:
        plan = self.small_plan()
        nodes = {"N1": (-600, 0), "C": (0, 0), "E": (480, 0), "U": (0, 300), "D": (0, -300)}
        plan["nodes"] = [{"id": i, "x": x, "z": z, **({"gateway": "Road"} if i == "N1" else {})} for i, (x, z) in nodes.items()]
        plan["links"] = [{"id": i, "phase": 1, "net": "road", "prefab": "Large Road", "from": a, "to": b}
                         for i, a, b in (("LW", "N1", "C"), ("LE", "C", "E"), ("LU", "C", "U"), ("LD", "C", "D"))]
        plan["prefabs"]["Large Road Asymmetric"] = {"name": "Large Road Asymmetric", "network": {"width": 32, "maxSlope": 0.15}}
        plan["phases"][1].update(growth_window_hours=0)
        plan.update(extra)
        return plan

    def widens(self, phase: int) -> list[dict]:
        return [{"id": name, "phase": phase, "at": [0, 0], "bearing": bearing, "prefab": "Large Road Asymmetric", "length": 96}
                for name, bearing in (("we", 90), ("ww", 270))]

    CONTROL = [{"id": "J", "phase": 1, "at": [0, 0], "mode": "lights",
                "approaches": [{"bearing": 270, "ban": ["left"], "crosswalk": "remove"}]}]

    def junction_posts(self) -> list[dict]:
        return [q for path, q in self.city.posts if path == "/build/junction"]

    def asym(self) -> list[tuple]:
        return sorted((n["start"]["x"], n["end"]["x"]) for n in self.city.nets if n["prefab"] == "Large Road Asymmetric")

    def test_new_widen_and_control_build_with_preview(self):
        self.city = LaneCity()
        self.start(self.lane_plan(widens=self.widens(1), junctions=[{**self.CONTROL[0], "mode": "nolights"}]))
        result = self.run_order()
        self.assertEqual((result["code"], result.get("blocked")), ("PHASE_DONE", None), result)
        self.assertEqual(self.asym(), [(-96, 0), (96, 0)])  # 两段都朝路口
        # 进口段逐段接，不进成片路网。
        batched = [s["prefab"] for path, q in self.city.posts if path == "/build/network" for s in q["segments"]]
        self.assertNotIn("Large Road Asymmetric", batched)
        posts = self.junction_posts()
        self.assertEqual([q.get("dryRun") for q in posts], ["true", None, "true", None])
        self.assertRegex(posts[-1]["bans"], r"^\d+:1:left$")
        self.assertRegex(posts[-1]["crosswalks"], r"^\d+:1:remove$")
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_old_bridge_lists_turn_bans_as_blocked(self):
        self.city = LaneCity(patched=False)
        self.start(self.lane_plan(junctions=[{**self.CONTROL[0], "mode": "stop"}]))
        result = self.run_order()  # 没有预演，也没有授权：一个路口请求都不发
        self.assertEqual((result["code"], self.junction_posts()), ("PREVIEW_UNAVAILABLE", []), result)
        result = self.run_order(without_preview=BASIS)
        self.assertEqual((result["code"], result["blocked"]), ("PHASE_DONE", {"J#2": "JUNCTION_UNSUPPORTED"}), result)
        self.assertIn("除列出步骤外", result["reason"])
        # 现状无灯不能当作停车让行已经设好：照样发一次；不带 dryRun、bans。
        self.assertEqual([(q.get("mode"), "bans" in q, "dryRun" in q) for q in self.junction_posts()], [("stop", False, False)])
        found = self.verify()
        self.assertEqual((found["missing"], found["complete"]), (["J#2"], False))

    def test_junction_missing_a_leg_is_not_controlled(self):
        self.city = LaneCity()
        self.start(self.lane_plan(junctions=self.CONTROL))
        result = self.run_order(wanted=lambda step: step["source"] != "LD")
        self.assertEqual(result["code"], "JUNCTION_INCOMPLETE", result)
        self.assertEqual(self.junction_posts(), [])

    def built_phase_one(self, plan: dict) -> None:
        self.write_plan(plan)
        self.compile()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.next_revision(2)

    def test_later_widen_replaces_built_segments_and_points_them_at_the_junction(self):
        for reversed_first in (False, True):
            with self.subTest(reversed_first=reversed_first):
                self.setUp()
                self.city = LaneCity()
                self.built_phase_one(self.lane_plan(widens=self.widens(2)))
                east = next(n for n in self.city.nets if n["end"]["x"] == 480)
                if reversed_first:  # 预制件对了但画反：须重发并翻转
                    east["prefab"] = "Large Road Asymmetric"
                    self.assertEqual(self.verify(2)["deviated"], ["we"])
                result = self.run_order(2)
                self.assertEqual(result["code"], "PHASE_DONE", result)
                sent = [(q["invert"], q["prefab"]) for path, q in self.city.posts if path == "/build/road/replace"]
                self.assertEqual(sent, [("true", "Large Road Asymmetric"), ("false", "Large Road Asymmetric")])
                self.assertEqual(self.asym(), [(-600, 0), (480, 0)])
                self.assertTrue(self.verify(2)["complete"], self.verify(2))

    def test_interrupted_replace_resumes_without_a_second_send(self):
        self.city = LaneCity()
        self.built_phase_one(self.lane_plan(widens=self.widens(2)))
        self.city.next = [killed(True)]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        self.assertEqual(sum(path == "/build/road/replace" for path, _ in self.city.posts), 2)

    def test_lot_road_accepts_the_prefab_the_widen_left_behind(self):
        for prefab, alt in (("Large Road Asymmetric", []), ("Large Road", ["Large Road Asymmetric"])):
            with self.subTest(prefab):
                self.setUp()
                self.city = LaneCity()
                self.city.add_net("Large Road Asymmetric", [(96, 0), (0, 0)])
                step = {"op_id": "X1", "expect": {"at": [48, 32]},
                        "resolve": {"at": [48, 0], "prefab": prefab, **({"alt": alt} if alt else {})}}
                found = pe._Site(pe._Bridge("snapshot-analyst", None, self.city), {"neighbours": [], "steps": []}).lot_road(step)
                self.assertEqual((found["side"], found["t"]), ("right", 0.5))

    def test_lane_direction_is_read_back(self):
        for facts, expected, lanes in (
                ({"roadTypes": {"types": [{"prefab": "Large Road Asymmetric", "carLanesForward": 3, "carLanesBackward": 4}]}},
                 "WIDEN_DIRECTION", None),
                (None, "PHASE_DONE", "unverified")):
            with self.subTest(expected):
                self.setUp()
                self.city = LaneCity()
                self.city.facts = facts
                self.start(self.lane_plan(widens=self.widens(1)))
                result = self.run_order(keep_going=True)
                self.assertEqual(result["code"], expected, result)
                step = next(s for s in self.order()["steps"] if "toward" in s["expect"])
                self.assertEqual(step["result"].get("lanes"), lanes)
                if expected == "WIDEN_DIRECTION":
                    self.assertEqual(self.run_order(keep_going=True)["code"], "WIDEN_DIRECTION")


# ------------------------------------------------------------------ 现状道路改建与升级

TOP_SEG = {"prefab": "Small Road", "from": [-600, 400], "to": [-400, 400]}
SIDE_SEG = {"prefab": "Small Road", "from": [-600, 200], "to": [-400, 200]}
TRUNK_SEG = {"prefab": "Large Road", "from": [-600, 0], "to": [-600, 200]}
ONEWAY = "Small Road Oneway"


class RoadworkCity(LaneCity):
    """高速端点向北两段主干路；上面的支路现场切成两段、朝向相反；中间一条支路画的是由东向西。"""

    def __init__(self) -> None:
        super().__init__()
        self.has_network = False
        for prefab, a, b in (("Large Road", (-600, 0), (-600, 200)), ("Large Road", (-600, 200), (-600, 400)),
                             ("Small Road", (-600, 400), (-500, 400)), ("Small Road", (-400, 400), (-500, 400)),
                             ("Small Road", (-400, 200), (-600, 200))):
            self.add_net(prefab, [a, b])
        self.capabilities: list[str] = []
        self.upgrades: dict[int, dict[str, set]] = {}
        self.condemned: list[dict] = []  # 改建或拆除的预演里连带要拆的建筑
        self.unlisted: set[str] = set()  # 不在路型预制件掩码里的升级项
        self.reports = {"preview", "receipt", "readback"}  # 桥在哪几处说得出它不生效

    def ineffective(self, q: dict, place: str) -> list[str]:
        return [n for n in q["upgrades"].split(",") if n in self.unlisted and place in self.reports]

    def net(self, index: int) -> dict | None:
        return next((n for n in self.nets if n["road"]["index"] == index), None)

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"ok": True, "capabilities": self.capabilities}
        if path == "/city/road-upgrades":
            have = self.upgrades.get(int(q["index"]), {})
            return {"upgrades": {side: sorted(have.get(side, ())) for side in ("left", "right", "general")},
                    "options": [{"name": n, "inPrefabMask": n not in self.unlisted or "readback" not in self.reports}
                                for n in (*city_plan.UPGRADE_NAMES, *city_plan.UPGRADE_NAMES_NEW)]}
        return super().get(path, q)

    def edited(self, q: dict) -> dict[str, set]:
        """这次升级写完以后这段路的状态：现装桥整段覆盖，带能力的桥只添。"""
        old = self.upgrades.get(int(q["index"]), {}) if "roadUpgradeEdit" in self.capabilities else {}
        new = {side: set(old.get(side, ())) for side in ("left", "right", "general")}
        for name in q["upgrades"].split(","):
            sides = ("general",) if name in city_plan.UPGRADE_GENERAL else \
                ("left", "right") if q["side"] == "both" else (q["side"],)
            for side in sides:
                new[side].add(name)
        return new

    def post(self, path: str, q: dict):
        if path.startswith("/build/preview/upgrade") and "roadUpgradeEdit" in self.capabilities \
                and self.edited(q) == self.upgrades.get(int(q["index"])):
            self.posts.append((path, q))
            return 409, {"error": "no_change: the segment already has exactly this state; nothing was changed"}
        if path == "/build/preview/upgrade" and "roadUpgradeEdit" in self.capabilities:
            changes = {"effective": False if self.ineffective(q, "preview") else None}
            return {**super().post(path, q), "input": {"changes": changes}}
        if path in ("/build/preview/demolish", "/build/preview/road/replace"):
            self.posts.append((path, q))
            picked = [q["index"]] if "index" in q else [item.split(":")[0] for item in q["roads"].split(";")]
            deleted = [{**n["road"], "prefab": n["prefab"], "building": False,
                        "position": xz((n["start"]["x"] + n["end"]["x"]) / 2, (n["start"]["z"] + n["end"]["z"]) / 2)}
                       for n in (self.net(int(i)) for i in picked)]
            return {"verdict": "needs_approval" if self.condemned else "pass", "zoning": {"occupiedCells": 0},
                    "result": {"deletedCount": len(deleted), "deleted": deleted},
                    "willDemolish": {"count": len(self.condemned), "items": self.condemned}}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/road/replace":
            for item in q["roads"].split(";"):
                net = self.net(int(item.split(":")[0]))
                net["prefab"] = q["prefab"]
                if q["invert"] == "true":
                    c = net["curve"]
                    net.update(start=net["end"], end=net["start"], curve=c[3:] + c[:3])
            return {"replaced": 1}
        if path == "/build/demolish":
            self.nets.remove(self.net(int(q["index"])))
            gone = {item["index"] for item in self.condemned}
            self.buildings = [b for b in self.buildings if b["entity"]["index"] not in gone]
            return {"demolished": True}
        if path == "/build/upgrade":
            self.upgrades[int(q["index"])] = self.edited(q)
            bad = self.ineffective(q, "receipt")
            return {"upgraded": True, **({"effective": False, "notInPrefabMask": bad} if bad else {})}
        return super().build(path, q)


def write_signed_plan(case: ExecutorCase, plan: dict, phases: tuple) -> None:
    """批准时把 T0 条目一并点名，附新旧两张对比图。"""
    case.plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    named = [item for item, _ in city_plan.t0_items(plan)]
    images = [case.dir / "old.png", case.dir / "new.png"]
    for image in images:
        image.write_bytes(image.stem.encode())
    approval = city_plan.approve(plan, list(phases), "市长", "2026-12-22 对话", t0=named,
                                 compare_files={item: list(map(str, images)) for item in named})
    case.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")


class RoadworkCase(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = RoadworkCity()

    def write_plan(self, plan: dict, phases: tuple = (1, 2)) -> None:
        write_signed_plan(self, plan, phases)

    def plan(self, *works: dict, **fields) -> dict:
        return self.small_plan(nodes=[], links=[], roadworks=list(works), **fields)

    def work(self, action: str, segment: dict, item_id: str = "RW1", phase: int = 1, **extra) -> dict:
        return {"id": item_id, "phase": phase, "action": action, "segments": [segment], **extra}

    def sent(self, route: str) -> list[dict]:
        return [q for path, q in self.city.posts if path == route]

    def building(self, index: int, prefab: str, kind: str) -> dict:
        at = xz(-500, 392)
        self.city.buildings.append({"entity": {"index": index, "version": 1}, "prefab": prefab, "kind": kind, "position": at})
        item = {"index": index, "version": 1, "prefab": prefab, "position": at, "building": True}
        self.city.condemned.append(item)
        return item


class RoadworkRunTests(RoadworkCase):
    def test_roadwork_checks_deadlock_on_its_actual_versioned_target(self) -> None:
        self.city.add_net("Small Road", [(1000, 600), (1200, 600)])
        self.start(self.plan(self.work("replace", TOP_SEG, prefab=ONEWAY)))
        target = self.city.net(3)["road"]
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"vehiclesInLoop": 2, "locations": [{"entity": target}]}]
        halted = self.run_order(brief=True)
        self.assertEqual((halted["code"], halted["sent"], self.sent("/build/road/replace")),
                         ("STOP_LINE", 0, []), halted)
        self.assertEqual(halted["reason"]["related"][0]["matched_by"], "entity", halted)
        self.assertFalse(halted["simulation"]["released"], halted)

        self.city.deadlock_items[0]["locations"][0]["entity"] = self.city.net(6)["road"]
        done = self.run_order(brief=True)
        self.assertEqual((done["code"], done["sent"], len(self.sent("/build/road/replace"))), ("PHASE_DONE", 2, 2), done)

    def test_split_road_is_replaced_in_two_sends_by_direction(self) -> None:
        self.start(self.plan(self.work("replace", TOP_SEG, prefab=ONEWAY)))
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([(q["roads"], q["invert"]) for q in self.sent("/build/road/replace")],
                         [("3:1", "false"), ("4:1", "true")])
        for index, x in ((3, -600), (4, -500)):
            net = self.city.net(index)
            self.assertEqual((net["prefab"], net["start"]["x"], net["end"]["x"]), (ONEWAY, x, x + 100))
        step = self.order()["steps"][0]
        self.assertEqual((step["state"], step["result"]["parts"]), ("ok", 1))
        self.assertEqual({r["kind"] for r in self.order()["removed"]}, {"road"})
        self.assertNotIn("restore", self.order())

    def test_demolished_target_and_ordinary_building_are_booked_not_owed(self) -> None:
        self.building(900, "EU_ResidentialLow01_L1_2x2", "residential")
        self.start(self.plan(self.work("demolish", TOP_SEG)))
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([q["index"] for q in self.sent("/build/demolish")], ["3", "4"])
        order = self.order()
        self.assertNotIn("restore", order)
        self.assertNotIn("lines_before", order)
        self.assertEqual(sorted(r["kind"] for r in order["removed"]), ["growable", "road", "road"])
        self.assertEqual(len(out["demolished"]), 3)

    def test_other_segment_due_for_demolition_in_the_same_preview_is_not_owed(self) -> None:
        self.start(self.plan(self.work("demolish", TOP_SEG)))
        other = self.city.net(4)
        self.city.condemned = [{**other["road"], "prefab": "Small Road", "position": xz(-450, 400), "building": False}]
        out = self.run_order(max_ops=1)
        self.assertEqual(out["code"], "LIMIT_REACHED", out)
        self.assertNotIn("restore", self.order())

    def test_critical_building_taken_along_must_still_be_replayed(self) -> None:
        self.building(901, "WaterPumpingStation01", "service/other")
        self.start(self.plan(self.work("demolish", TOP_SEG)))
        out = self.run_order()
        self.assertEqual(out["code"], "RESTORE_PENDING", out)
        self.assertEqual([r["kind"] for r in self.order()["restore"]], ["critical"])

    def test_scenery_taken_along_is_refused(self) -> None:
        self.building(902, "Ruins01", "service/other")
        self.start(self.plan(self.work("demolish", TOP_SEG)))
        self.assertEqual(self.run_order()["code"], "DEMOLISH_PROTECTED")
        self.assertEqual(self.sent("/build/demolish"), [])

    def test_flipping_a_oneway_expressway_leaves_nothing_to_restore(self) -> None:
        self.city.add_net("Highway Oneway - 2 lanes", [(-600, 400), (-600, 700)])
        flip = {"prefab": "Highway Oneway - 2 lanes", "from": [-600, 700], "to": [-600, 400]}
        self.start(self.plan(self.work("replace", flip, prefab="Highway Oneway - 2 lanes")))
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([q["invert"] for q in self.sent("/build/road/replace")], ["true"])
        self.assertEqual(self.city.net(6)["start"]["z"], 700)
        self.assertNotIn("restore", self.order())

    def test_already_gone_is_done_without_sending(self) -> None:
        self.start(self.plan(self.work("demolish", SIDE_SEG)))
        self.city.nets.remove(self.city.net(5))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.sent("/build/demolish"), [])

    def test_another_road_on_the_line_stops_before_sending(self) -> None:
        self.start(self.plan(self.work("replace", SIDE_SEG, prefab="Medium Road")))
        self.city.net(5)["prefab"] = "Alley"
        self.assertEqual(self.run_order()["code"], "DEVIATED")
        self.assertEqual(self.sent("/build/road/replace"), [])

    def test_resume_after_the_process_dies_retains_partial_roadwork_unknown(self) -> None:
        self.start(self.plan(self.work("replace", TOP_SEG, prefab=ONEWAY)))
        self.city.next = [killed(True)]
        with self.assertRaises(KeyboardInterrupt):
            self.run_order()
        self.assertEqual(self.order()["steps"][0]["state"], "sent")
        resumed = self.run_order()
        self.assertEqual((resumed["code"], resumed["sent"]), ("STEP_UNKNOWN", 0), resumed)
        self.assertEqual([q["roads"] for q in self.sent("/build/road/replace")], ["3:1"])
        self.assertEqual((self.city.net(3)["prefab"], self.city.net(4)["prefab"]), (ONEWAY, "Small Road"))

    def test_half_done_roadwork_keeps_the_game_paused_and_recompile_finishes(self) -> None:
        plan = self.plan(self.work("replace", TOP_SEG, prefab=ONEWAY))
        self.start(plan)
        self.assertEqual(self.run_order(max_ops=1)["code"], "LIMIT_REACHED")
        bridge = pe._Bridge("snapshot-analyst", None, self.city)
        self.assertIn("改建 RW1 这一组只做了 0/1", pe._why_hold(bridge, self.order(), plan, set()))
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertIsNone(pe._half_roadworks(self.order()["steps"], plan, set()))

    def test_recompile_after_demolishing_is_not_reported_missing(self) -> None:
        self.start(self.plan(self.work("demolish", SIDE_SEG)))
        self.run_order()
        self.next_revision()
        self.assertEqual(len(self.order()["removed"]), 1)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_later_demolition_is_not_an_incomplete_earlier_phase(self) -> None:
        plan = sample()
        plan.update(nodes=[{"id": "A", "x": -600, "z": 0, "elev": 0}, {"id": "B", "x": -300, "z": 0, "elev": 0},
                           {"id": "C", "x": -300, "z": -200, "elev": 0}],
                    links=[{"id": "L1", "phase": 1, "net": "road", "prefab": "Large Road", "from": "A", "to": "B"},
                           {"id": "L2", "phase": 1, "net": "road", "prefab": "Small Road", "from": "B", "to": "C"}],
                    grids=[], facilities=[], transit=[], districts=[], zones=[])
        plan["phases"][0].update(growth_window_hours=0)
        plan["phases"][1].update(growth_window_hours=0)
        self.write_plan(plan)
        self.compile(1)
        self.assertEqual(self.run_order(1)["code"], "PHASE_DONE")
        # 第一期建成后改版：第二期拆掉 L2 那段（这时它是现状路）。
        plan["roadworks"] = [self.work("demolish", {"prefab": "Small Road", "from": [-300, 0], "to": [-300, -200]}, phase=2)]
        self.write_plan(plan)
        self.revision = 2
        self.audit()
        self.compile(2)
        self.assertEqual(self.run_order(2)["code"], "PHASE_DONE")
        report = pe.verify(self.order(1), role="snapshot-analyst", transport=self.city)
        self.assertTrue(report["complete"], report)
        self.revision = 3
        self.audit()
        self.compile(2)  # 前一期那段路已经拆了，不再要求它在快照里
        self.assertEqual(self.order(2)["unverified_road_dependencies"], {})
        self.assertEqual(self.run_order(2)["sent"], 0)

    def test_trunk_demolition_needs_the_signed_t0(self) -> None:
        plan = self.plan(self.work("demolish", {"prefab": "Large Road", "from": [-600, 200], "to": [-600, 400]}))
        self.city.add_net("Small Road", [(-600, 200), (-500, 400)])  # 拆掉后上面的支路另有出路
        self.plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        approval = city_plan.approve(plan, [1], "市长", "对话")
        self.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")
        with self.assertRaisesRegex(pe.Halt, "T0_APPROVAL_MISSING"):
            self.compile()
        self.write_plan(plan, (1,))
        self.compile()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")


class BlockedLinkCity(RoadworkCity):
    """z=300 上那条配套新路预演通不过。"""

    def post(self, path: str, q: dict):
        if path == "/build/preview/road/connect" and float(q.get("z1", 0)) == 300:
            self.posts.append((path, q))
            return 200, {"verdict": "blocked", "problems": ["x"], **getattr(self, "answer", {})}
        return super().post(path, q)


class SnappedEndCity(RoadworkCity):
    """游戏把新路一端吸到离方案点 5 m 的节点上。"""

    def snap(self, p: tuple, reach: float):
        if math.dist(p, (-600, 400)) < 0.1:
            return (-600.0, 405.0), True
        return super().snap(p, reach)


class RoadworkGroupAndLevelTests(RoadworkCase):
    def test_ground_road_rebuilt_as_viaduct_is_not_torn_down_again(self) -> None:
        self.city.add_net("Large Road", [(-600, 0), (-200, 0)])
        old = {"prefab": "Large Road", "from": [-600, 0], "to": [-200, 0], "y": [100, 100]}
        plan = self.small_plan(roadworks=[self.work("demolish", old, **{"with": ["L1", "L2", "L3"]})])
        plan["nodes"] = [{"id": "N1", "x": -600, "z": 0, "elev": 0, "gateway": "Road"}, {"id": "V1", "x": -504, "z": 0, "elev": 10},
                         {"id": "V2", "x": -304, "z": 0, "elev": 10}, {"id": "N2", "x": -200, "z": 0, "elev": 0}]
        plan["links"] = [{"id": f"L{i}", "phase": 1, "net": "road", "prefab": "Large Road", "from": a, "to": b}
                         for i, (a, b) in enumerate((("N1", "V1"), ("V1", "V2"), ("V2", "N2")), 1)]
        self.start(plan)
        self.assertEqual(self.run_order(max_ops=1, brief=True)["simulation"]["released"], False)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        report = pe.verify(self.order(), role="snapshot-analyst", transport=self.city)
        self.assertEqual((report["complete"], report["missing"]), (True, []), report)
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/build/demolish")), 1)

    def test_old_road_stays_until_its_replacement_is_built(self) -> None:
        self.city = BlockedLinkCity()
        nodes = [{"id": "A", "x": -600, "z": 300}, {"id": "B", "x": -400, "z": 300}]
        links = [{"id": "L9", "phase": 1, "net": "road", "prefab": "Small Road", "from": "A", "to": "B"}]
        self.start(self.small_plan(nodes=nodes, links=links,
                                   roadworks=[self.work("demolish", SIDE_SEG, **{"with": ["L9"]})]))
        out = self.run_order(keep_going=True)
        self.assertEqual(out["blocked"], {"L9#1": "PREVIEW_BLOCKED", "RW1": "DEPENDENCY_PENDING"}, out)
        self.assertEqual(self.sent("/build/demolish"), [])

    def test_skipped_step_keeps_every_preview_error(self) -> None:
        """reason 只留得下第一条报错；撞了什么、几处，要从 errors 看全，续跑后还在。"""
        error = {"type": "OverlapExisting", "position": {"x": -2316.0, "y": 449.512, "z": 2222.004},
                 "entity": {"index": 919822, "version": 3, "prefab": "Medium Road"}, "previewPrefab": "Vertical Pillar 01"}
        road = {"type": "InvalidShape", "position": None, "entity": None, "previewPrefab": "Large Road"}
        for errors, count, kept in (([error, road], 2, 2), ([error] * 25, 31, 20), ([], 0, 0)):
            with self.subTest(errors=len(errors)):
                self.setUp()
                self.city = BlockedLinkCity()
                self.city.answer = {"errors": errors, "errorCount": count}
                nodes = [{"id": "A", "x": -600, "z": 300}, {"id": "B", "x": -400, "z": 300}]
                self.start(self.small_plan(nodes=nodes, links=[{"id": "L9", "phase": 1, "net": "road", "prefab": "Small Road", "from": "A", "to": "B"}]))
                self.assertEqual(self.run_order(keep_going=True)["blocked"], {"L9#1": "PREVIEW_BLOCKED"})
                why = self.order()["steps"][0]["result"]["blocked"]
                self.assertLessEqual(len(why["reason"]), 300)
                self.assertEqual((len(why.get("errors", [])), why.get("error_count", 0)), (kept, count))
                if kept:
                    self.assertEqual(why["errors"][0], {"type": "OverlapExisting", "position": [-2316.0, 449.51, 2222.0], "entity": 919822,
                                                        "hits": "Medium Road", "previewPrefab": "Vertical Pillar 01"})
                    self.assertEqual(self.run_order(keep_going=True, max_ops=1)["blocked"], {"L9#1": "PREVIEW_BLOCKED"})
                    self.assertEqual(self.order()["steps"][0]["result"]["blocked"]["error_count"], count)

    def test_upgrade_follows_a_new_road_whose_end_was_snapped(self) -> None:
        self.city = SnappedEndCity()
        nodes = [{"id": "A", "x": -600, "z": 400}, {"id": "B", "x": -600, "z": 560}]
        links = [{"id": "L9", "phase": 1, "net": "road", "prefab": "Small Road", "from": "A", "to": "B"}]
        self.start(self.small_plan(nodes=nodes, links=links,
                                   upgrades=[{"id": "UP1", "phase": 1, "upgrades": ["trees"], "links": ["L9"]}]))
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual(len(self.sent("/build/upgrade")), 1)

    def test_receipt_from_before_a_reload_does_not_count(self) -> None:
        upgrade = {"id": "UP1", "phase": 1, "upgrades": ["trees"], "side": "left", "segments": [SIDE_SEG]}
        self.start(self.plan(upgrades=[upgrade]))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.city.upgrades.clear()  # 读回升级前的旧档：现场没了，帧号倒退
        self.city.frame -= 1
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/build/upgrade")), 2)
        self.assertTrue(self.city.upgrades)

    def test_track_replacement_goes_in_batches_of_thirty(self) -> None:
        segment = {"prefab": "Train Track", "from": [0, 0], "to": [1600, 0]}
        step = {"op_id": "RW1", "resolve": {"kind": "cover"}, "expect": city_plan.roadwork_expect(
            {"action": "replace", "prefab": "Oneway Train Track", "net": "track"}, segment)}
        roads = [{"road": {"index": i, "version": 1}, "prefab": "Train Track", "start": {"x": 40 * i, "z": 0},
                  "end": {"x": 40 * i + 40, "z": 0}} for i in range(40)]
        job = pe._Run.__new__(pe._Run)
        job.site, job.targets = type("Site", (), {"cover_roads": lambda self, expect: roads})(), set()
        self.assertEqual(len(job.resolved_roadwork(step)["nets"].split(";")), 30)

    def test_replacement_that_drops_a_stop_stays_paused(self) -> None:
        self.city.lines = [{"type": "bus", "name": "1 路", "stops": 2}]
        post = self.city.post

        def drop(path: str, q: dict):
            if path == "/build/road/replace":
                self.city.lines[0]["stops"] = 1
            return post(path, q)

        self.city.post = drop
        self.start(self.plan(self.work("replace", SIDE_SEG, prefab="Medium Road")))
        out = self.run_order()
        self.assertEqual(out["code"], "RESTORE_PENDING", out)


class UpgradeRunTests(RoadworkCase):
    def upgraded(self, *names: str, side: str = "left", **fields) -> dict:
        upgrade = {"id": "UP1", "phase": 1, "upgrades": list(names), "side": side, "segments": [SIDE_SEG]}
        return self.plan(upgrades=[upgrade], **fields)

    def test_side_follows_the_live_road_and_only_the_receipt_counts(self) -> None:
        self.write_plan(self.upgraded("trees", "soundBarrier"))
        self.assertIn("UPGRADE_OVERWRITES", {w["code"] for w in self.compile()["warnings"]})
        out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([(q["index"], q["side"], q["upgrades"]) for q in self.sent("/build/upgrade")],
                         [("5", "right", "trees,soundBarrier")])
        self.assertEqual(self.order()["steps"][0]["result"]["done"], ["5:1"])
        report = pe.verify(self.order(), role="snapshot-analyst", transport=self.city)
        self.assertEqual((report["complete"], report["receipt_only"]), (True, ["UP1"]))
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/build/upgrade")), 1)  # done 随重编带过来，不重发去抹掉之后的设置

    def test_no_receipt_or_effective_readback_keeps_the_upgrade_unknown(self) -> None:
        self.start(self.upgraded("trees"))
        self.city.next = [timeout(True)]
        for _ in range(2):
            result = self.run_order()
            self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual(len(self.sent("/build/upgrade")), 1)

    def test_new_names_are_listed_as_unsupported_on_the_installed_bridge(self) -> None:
        self.start(self.upgraded("trees", "busLane"))
        out = self.run_order()
        self.assertEqual(out["blocked"], {"UP1#2": "BRIDGE_UNSUPPORTED"}, out)
        self.assertEqual([q["upgrades"] for q in self.sent("/build/upgrade")], ["trees"])
        report = pe.verify(self.order(), role="snapshot-analyst", transport=self.city)
        self.assertEqual((report["complete"], report["missing"]), (False, ["UP1#2"]))

    def test_overwrite_that_would_erase_a_turn_ban_is_not_sent(self) -> None:
        self.start(self.upgraded("trees"))
        self.city.turns[5] = {"ban": ["left"]}
        out = self.run_order()
        self.assertEqual(out["code"], "UPGRADE_WOULD_ERASE", out)
        self.assertEqual(self.sent("/build/upgrade"), [])

    def test_incremental_bridge_reads_back_and_keeps_the_ban(self) -> None:
        self.city.capabilities = ["roadUpgradeEdit"]
        self.city.upgrades[5] = {"left": {"parking"}}
        self.start(self.upgraded("trees", "busLane"))
        self.city.turns[5] = {"ban": ["left"]}
        readable = patch.object(bridge_guard, "READ_ONLY_GET_PATHS",
                                bridge_guard.READ_ONLY_GET_PATHS | {"/city/road-upgrades"})
        with readable:
            out = self.run_order()
            report = pe.verify(self.order(), role="snapshot-analyst", transport=self.city)
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual(self.city.upgrades[5]["right"], {"trees", "busLane"})
        self.assertEqual(self.city.upgrades[5]["left"], {"parking"})
        self.assertTrue(report["complete"], report)
        self.assertNotIn("receipt_only", report)

    def ineffective_trees(self, *reports: str) -> None:
        self.city.capabilities = ["roadUpgradeEdit"]
        self.city.unlisted, self.city.reports = {"trees"}, set(reports)
        self.start(self.upgraded("trees"))

    def test_upgrade_the_preview_calls_ineffective_is_not_sent(self) -> None:
        self.ineffective_trees("preview")
        out = self.run_order()
        self.assertEqual(out["code"], "UPGRADE_NOT_EFFECTIVE", out)
        self.assertEqual((self.sent("/build/upgrade"), self.states()), ([], {"UP1": "pending"}))
        out = self.run_order(keep_going=True)  # 连续施工：什么都没改，记下跳过
        self.assertEqual(out["blocked"], {"UP1": "UPGRADE_NOT_EFFECTIVE"}, out)

    def test_upgrade_the_receipt_calls_ineffective_is_not_recorded_as_built(self) -> None:
        self.ineffective_trees("receipt")
        out = self.run_order(keep_going=True)  # 已经改了现场，连续施工也停下
        self.assertEqual(out["code"], "UPGRADE_NOT_EFFECTIVE", out)
        step = self.order()["steps"][0]
        self.assertEqual((len(self.sent("/build/upgrade")), step["state"], step["result"].get("done")), (1, "failed", None))
        self.assertIn("notInPrefabMask", step["result"]["ineffective"])
        self.city.reports = {"receipt", "readback"}  # 续办靠读回认出来，不认请求过的标志
        out = self.run_order()
        self.assertEqual(out["code"], "UPGRADE_NOT_EFFECTIVE", out)
        self.assertEqual(len(self.sent("/build/upgrade")), 1)
        self.assertEqual((self.verify()["complete"], self.verify()["missing"]), (False, ["UP1"]))

    def test_flag_that_is_already_stored_but_ineffective_does_not_count(self) -> None:
        self.ineffective_trees("readback")
        self.city.upgrades[5] = {"right": {"trees"}, "left": set(), "general": set()}
        out = self.run_order()
        self.assertEqual(out["code"], "UPGRADE_NOT_EFFECTIVE", out)
        self.assertEqual(self.sent("/build/upgrade"), [])

    def test_tram_track_counts_only_when_the_lane_is_really_there(self) -> None:
        for grown, code in ((True, "PHASE_DONE"), (False, "READBACK_MISMATCH")):
            with self.subTest(grown=grown):
                self.setUp()
                self.city.capabilities = ["roadUpgradeEdit"]
                read = self.city.get

                def get(path: str, q: dict):
                    body = read(path, q)
                    if path == "/city/road-upgrades":
                        body["lanes"] = {"hasTram": grown and "tram" in body["upgrades"]["left"]}
                    return body

                self.city.get = get
                self.start(self.upgraded("tram", side="both"))
                out = self.run_order()
                self.assertEqual((out["code"], self.states()), (code, {"UP1": "ok" if grown else "failed"}), out)
                self.assertEqual(len(self.sent("/build/upgrade")), 1)

    def test_an_ineffective_name_that_was_not_requested_does_not_block(self) -> None:
        self.city.capabilities = ["roadUpgradeEdit"]
        self.city.unlisted = {"lighting"}
        self.start(self.upgraded("trees"))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertTrue(self.verify()["complete"])

    def test_capability_dependent_previews_are_still_listed_as_missing(self) -> None:
        """守卫收了候选桥的路口、开采区预演路由，现装桥并没有：编译回执仍要把它们列进没有预演。"""
        for route in ("/build/junction", "/build/specialized-area"):
            self.assertIn("/build/preview/" + route.removeprefix("/build/"), bridge_guard.PREVIEW_POST_PATHS)
            self.assertIsNone(pe._preview_path({"route": route}), route)
        self.assertEqual(pe._preview_path({"route": "/build/upgrade"}), "/build/preview/upgrade")

    def test_unreadable_route_falls_back_to_receipts_and_no_change(self) -> None:
        """守卫没放行读回路由时只认回执；桥回 no_change 说明现场已经是这样。"""
        self.city.capabilities = ["roadUpgradeEdit"]
        self.city.upgrades[5] = {"right": {"trees"}, "left": set(), "general": set()}
        self.start(self.upgraded("trees"))
        # 守卫清单现在收了这条路由；照旧清单的样子拿掉它，才走得到退回认回执的分支。
        with patch.object(bridge_guard, "READ_ONLY_GET_PATHS",
                          bridge_guard.READ_ONLY_GET_PATHS - {"/city/road-upgrades"}):
            out = self.run_order()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual(self.sent("/build/upgrade"), [])
        self.assertEqual(self.order()["steps"][0]["result"]["verified"], "receipt_only")


TERMINAL, AIRPORT, QUAY = "CargoTrainTerminal01", "Airport01", "Quay01"
OUTSIDE = (("Train", "train", -3000, 2000), ("Air", "airplane", 3000, 3000), ("Ship", "ship", 3000, -3000))


class RouteCity(FakeCity):
    """三处外部连接各带一个客货两用站点；航线接口只认实体号。"""

    def __init__(self) -> None:
        super().__init__()
        self.capabilities: list[str] = []
        self.stops = [{"entity": {"index": 500 + i, "version": 1}, "type": kind, "passenger": True, "cargo": True,
                       "outsideConnection": True, "position": xz(x, z)} for i, (_, kind, x, z) in enumerate(OUTSIDE)]
        self.extra = {"outside_connections": {"count": 4, "items": [
            {"types": ["Road"], "position": xz(-3400, 0), "node": {"index": 1, "version": 1}},
            *({"types": [name], "position": xz(x, z), "node": None} for name, _, x, z in OUTSIDE)]}}

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"ok": True, "capabilities": self.capabilities}
        if path == "/transit/stops":
            x, z, radius = (float(q[k]) for k in ("x", "z", "radius"))
            return {"stops": [s for s in self.stops if q.get("type", s["type"]) == s["type"]
                              and math.dist((x, z), (s["position"]["x"], s["position"]["z"])) <= radius]}
        if path == "/transit/lines":
            if q.get("type") in ("airplane", "ship", "ferry"):  # 现装列表端点不认这些类型名
                return 400, {"error": "unknown transit type"}
            return {"lines": [line for line in self.lines if q.get("query", "") in line["name"]
                              and q.get("type", line["type"]) == line["type"]]}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path == "/build/preview/transit/routes/create":
            self.posts.append((path, q))
            stops = [{"stop": dict(zip(("index", "version"), map(int, item.split(":"))))} for item in q["stops"].split(";")]
            return {"verdict": "pass", "line": {"depotsOfThisType": self.depots}, "input": {"stops": stops}}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/transit/routes/create":
            self.lines.append({"type": q["type"], "name": q["name"], "isCargo": q["cargo"] == "true"})
            return {"created": True}
        return super().build(path, q)


class RouteRunTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = RouteCity()
        exempt = patch.object(pe.consultation, "tia_due", return_value=[])  # 这里只测线路，站点当作都有有效的“不适用”认定
        exempt.start()
        self.addCleanup(exempt.stop)

    def plan(self, *lines: dict) -> dict:
        stations = [("CARGO", TERMINAL, "cargo", 200, 200), ("AIR", AIRPORT, "airport", 600, 500), ("QUAY", QUAY, "harbor", 900, 200)]
        plan = self.small_plan()
        plan["prefabs"].update({name: {"name": name, "building": {"lotMeters": {"width": 32, "depth": 32}}}
                                for name in (TERMINAL, AIRPORT, QUAY)})
        plan["facilities"] = [{"id": key, "phase": 1, "service": service, "prefab": prefab, "place": "free", "x": x, "z": z,
                               "rotation": 0} for key, prefab, service, x, z in stations]
        plan["transit"] = list(lines)
        return plan

    @staticmethod
    def line(item_id: str, kind: str, *stops: str, **extra) -> dict:
        return {"id": item_id, "phase": 1, "type": kind, "stops": list(stops), **extra}

    def build_all(self, phase: int = 1) -> dict:
        """到检查点就重采重编再接着建。"""
        out = self.run_order(phase)
        if out["code"] == "CHECKPOINT":
            self.next_revision(phase)
            out = self.run_order(phase)
        return out

    def sent(self, route: str) -> list[dict]:
        return [q for path, q in self.city.posts if path == route]

    def test_routes_are_sent_with_entities_found_on_site(self) -> None:
        self.start(self.plan(self.line("RT1", "train", "CARGO", "@-3000,2000", cargo=True),
                             self.line("RT2", "airplane", "AIR", "@3000,3000")))
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        ids = {b["prefab"]: b["entity"]["index"] for b in self.city.buildings}
        self.assertEqual([(q["type"], q["cargo"], q["stops"]) for q in self.sent("/transit/routes/create")],
                         [("train", "true", f"{ids[TERMINAL]}:1;500:1"), ("airplane", "false", f"{ids[AIRPORT]}:1;501:1")])
        report = self.verify()
        self.assertEqual([op for op in report["built"] if op.startswith("RT")], ["RT1", "RT2"])
        # 续办只回读，不再建
        self.next_revision()
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/transit/routes/create")), 2)

    def test_passenger_line_with_the_same_name_is_not_the_cargo_route(self) -> None:
        self.city.lines.append({"type": "train", "name": "RT1", "isCargo": False})
        self.start(self.plan(self.line("RT1", "train", "CARGO", "@-3000,2000", cargo=True)))
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.assertEqual(len(self.sent("/transit/routes/create")), 1)

    def test_missing_outside_stop_is_not_built(self) -> None:
        self.city.stops[1]["outsideConnection"] = False
        self.start(self.plan(self.line("RT1", "airplane", "AIR", "@3000,3000")))
        out = self.build_all()
        self.assertEqual(out["code"], "ROUTE_STOP_NOT_FOUND", out)
        self.assertEqual(self.sent("/transit/routes/create"), [])

    def test_passenger_ship_needs_the_bridge_capability(self) -> None:
        self.start(self.plan(self.line("RT1", "ship", "QUAY", "@3000,-3000")))
        out = self.build_all()
        self.assertEqual(out["blocked"], {"RT1": "BRIDGE_UNSUPPORTED"}, out)
        self.assertEqual(self.sent("/transit/lines/create"), [])
        self.assertFalse(self.verify()["complete"])
        self.city.capabilities = ["transitShipFerry"]
        self.next_revision()
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([q["type"] for q in self.sent("/transit/lines/create")], ["ship"])


SEAWAY, HARBOR = "Medium Seaway", "CargoHarbor01"
SEA_LANE = [(2987.5, -5989.2), (3050, -5300), (3050, -4600), (3040, -4150), (3004, -3865)]
WATER_PORTS = [(3003.892, -3864.664), (2803.962, -3640.994)]  # 港口按 (3050, -3620)、48.2° 放时的两个水上接口


class SeawayCity(RouteCity):
    """南面是海，现有航道在起点处有一个中间节点；货运港建好才带出水上接口。"""

    def __init__(self) -> None:
        super().__init__()
        self.ports, self.counts = WATER_PORTS, True  # counts 为假：回读不给节点接了几段
        self.beside = 0  # 接现有航道的起点偏开几米、没有并上去
        self.stops.append({**self.stops[2], "entity": {"index": 510, "version": 1}, "position": xz(5979, -7128)})
        low, cell, n = -7168.0, 112.0, 128
        centers = [low + (i + 0.5) * cell for i in range(n)]
        self.extra["outside_connections"]["items"].append({"types": ["Ship"], "position": xz(5979, -7128), "node": None})
        self.extra.update(
            terrain={"resolution": n, "worldMin": low, "worldMax": -low, "cellSize": cell, "heights": [100.0] * n * n,
                     "waterDepths": [20.0 if z < -3640 else 0.0 for z in centers for _ in centers]},
            map_tiles={"totalMatches": 1, "returned": 1, "tiles": [
                {"entity": {"index": 900, "version": 1}, "owned": True, "bounds": {"minX": low, "minZ": low, "maxX": -low, "maxZ": -low}}]})
        for a, b in (((2400, -6500), SEA_LANE[0]), (SEA_LANE[0], (3600, -5500))):
            self.seaway([a, b])

    def seaway(self, points: list, **extra) -> None:
        self.add_net(SEAWAY, points, flowPercent=None, **extra)
        self.nets[-1]["start"]["y"] = self.nets[-1]["end"]["y"] = 263.0  # 航道的高度是水面 + 8 m，和方案的 0 不比

    def snapshot(self, revision: int) -> dict:
        data = super().snapshot(revision)
        # road_graph 只有道路，航道在 roads 清单里
        lanes = [r for r in data["road_graph"]["roads"] if "Seaway" in r["prefab"]]
        data["road_graph"]["roads"] = [r for r in data["road_graph"]["roads"] if r not in lanes]
        data["roads"] = {"roads": [{"entity": r["road"], **{k: r[k] for k in ("prefab", "start", "end", "length")}} for r in lanes]}
        return data

    def get(self, path: str, q: dict):
        found = super().get(path, q)
        if path == "/city/road-graph" and not self.counts:
            for junction in found["junctions"]:
                del junction["segmentsConnected"]
        return found

    def build(self, path: str, q: dict):
        found = super().build(path, q)
        if q.get("prefab") == HARBOR:
            self.seaway(self.ports, partOfBuilding=True)
        elif q.get("prefab") == SEAWAY:
            net = self.nets.pop()
            a, b = ((net[end]["x"], net[end]["z"]) for end in ("start", "end"))
            self.seaway([(a[0], a[1] + self.beside) if a == SEA_LANE[0] else a, b])
        return found


class SeawayRunTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = SeawayCity()
        exempt = patch.object(pe.consultation, "tia_due", return_value=[])
        exempt.start()
        self.addCleanup(exempt.stop)

    build_all = RouteRunTests.build_all

    def start(self, edit=lambda plan: None) -> None:
        plan = self.small_plan()
        plan["prefabs"].update({
            SEAWAY: {"name": SEAWAY, "type": "WaterwayPrefab", "network": {"layers": "Waterway", "width": 210.0, "maxSlope": 0.5}},
            HARBOR: {"name": HARBOR, "building": {"lotMeters": {"width": 448, "depth": 264}, "flags": "RequireRoad"},
                     "service": {"maxWorkers": 75}}})
        plan["nodes"] += [{"id": f"S{i}", "x": x, "z": z} for i, (x, z) in enumerate(SEA_LANE)] + [{"id": "Q", "x": 3050, "z": -3400}]
        plan["links"] += [{"id": f"SEA{i}", "phase": 1, "net": "seaway", "prefab": SEAWAY, "from": f"S{i - 1}", "to": f"S{i}"}
                          for i in range(1, 5)] + [{**plan["links"][1], "id": "PORT", "from": "N3", "to": "Q"}]
        plan["facilities"] = [{"id": "CARGO", "phase": 1, "service": "harbor", "prefab": HARBOR, "place": "shoreline",
                               "x": 3050, "z": -3620, "rotation": 48.2}]
        plan["transit"] = [RouteRunTests.line("SHIP", "ship", "CARGO", "@5979,-7128", cargo=True)]
        edit(plan)
        super().start(plan)

    @staticmethod
    def branch(plan: dict, at: tuple, end: str, phase: int = 1) -> None:
        """另一条航道，从 at 修到方案里的节点 end。"""
        plan["nodes"].append({"id": "B", "x": at[0], "z": at[1]})
        plan["links"].append({"id": "BR", "phase": phase, "net": "seaway", "prefab": SEAWAY, "from": "B", "to": end})

    def lane(self) -> list[dict]:
        return [q for path, q in self.city.formal() if q.get("prefab") == SEAWAY]

    def ends(self, report: dict) -> list[tuple]:
        return [(op, row["to"], row["status"]) for op, rows in sorted(report["seaway_ends"].items()) for row in rows]

    def test_harbor_lane_and_cargo_line_are_built_in_order_and_joined(self) -> None:
        self.start()
        tail = [(s["op_id"], s["route"]) for s in self.order()["steps"]][-6:]
        self.assertEqual(tail, [("CARGO", "/build/place/shoreline"), *((f"SEA{i}#1", "/build/road/connect") for i in range(1, 5)),
                                ("SHIP", "/transit/routes/create")])
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([tuple(float(q[k]) for k in ("x1", "z1", "x2", "z2")) for q in self.lane()],
                         [(*a, *b) for a, b in zip(SEA_LANE, SEA_LANE[1:])])
        joined = [("SEA1#1", "existing", "joined"), ("SEA2#1", "seaway", "joined"), ("SEA3#1", "seaway", "joined"),
                  ("SEA4#1", "seaway", "joined"), ("SEA4#1", "CARGO", "joined")]
        self.assertEqual(self.ends(out), joined)
        report = self.verify()
        self.assertEqual((self.ends(report), report["missing"], report["deviated"], report["unjoined"], report["unchecked"]),
                         (joined, [], [], {}, []), report)
        # 续办只回读，不再发
        self.next_revision()
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.assertEqual(len(self.lane()), 4)

    def test_an_end_that_missed_is_reported_and_not_sent_again(self) -> None:
        for name, change, at in (("港口接口不在那里", {"ports": [(3120, -3950), (2920, -3726)]}, ("SEA4#1", "CARGO")),
                                 ("挨着现有航道却没并上", {"beside": 3}, ("SEA1#1", "existing"))):
            with self.subTest(name):
                self.setUp()
                vars(self.city).update(change)
                self.start()
                out = self.build_all()
                self.assertEqual((out["code"], out["op_id"]), ("NOT_JOINED", at[0]), out)
                self.assertIn((*at, "open"), self.ends(out))
                self.assertIn(at[0], self.verify()["unjoined"])
                sent = len(self.lane())
                self.assertEqual((self.run_order()["code"], len(self.lane())), ("NOT_JOINED", sent))

    def test_only_the_last_leg_waits_for_a_harbor_that_was_not_built(self) -> None:
        self.start()
        self.run_order()  # 停在检查点
        self.next_revision()
        out = self.run_order(keep_going=True, wanted=lambda step: step["op_id"] != "CARGO")
        self.assertEqual(out["blocked"]["SEA4#1"], "DEPENDENCY_PENDING", out)
        self.assertEqual(len(self.lane()), 3)

    def test_another_planned_lane_does_not_stand_in_for_the_harbor_or_the_existing_lane(self) -> None:
        for name, change, edit, at in (
                ("两条航道同接港口", {"ports": [(3120, -3950), (2920, -3726)]}, lambda p: self.branch(p, (3600, -5500), "S4"), ("SEA4#1", "CARGO")),
                ("后一期还有航道从同一点出发", {"beside": 3}, lambda p: self.branch(p, (3700, -5200), "S0", 2), ("SEA1#1", "existing"))):
            with self.subTest(name):
                self.setUp()
                vars(self.city).update(change)
                self.start(edit)
                out = self.build_all()
                self.assertEqual((out["code"], out["op_id"]), ("NOT_JOINED", at[0]), out)
                self.assertIn((*at, "open"), self.ends(out))

    def test_lanes_joined_only_to_each_other_are_still_open(self) -> None:
        self.city.ports = [(3120, -3950), (2920, -3726)]
        self.start(lambda p: self.branch(p, (3600, -5500), "S4"))
        self.build_all()  # 停在 SEA4，BR 还没修；补上它的后半段，两条就只在彼此之间接上
        self.city.seaway([(3302, -4682.5), SEA_LANE[-1]])
        self.assertLessEqual({("SEA4#1", "CARGO", "open"), ("BR#2", "CARGO", "open")}, set(self.ends(self.verify())))

    def test_every_lane_to_the_harbor_waits_even_if_the_harbor_is_planned_off_its_shore(self) -> None:
        def moved(plan: dict) -> None:
            plan["facilities"][0].update(x=3110, z=-3560)

        for name, edit, waiting in (("两条航道同接港口", lambda p: self.branch(p, (3600, -5500), "S4"), {"SEA4#1", "BR#2"}),
                                    ("方案点离岸线远", moved, {"SEA4#1"})):
            with self.subTest(name):
                self.setUp()
                self.start(edit)
                self.run_order()
                self.next_revision()
                out = self.run_order(keep_going=True, wanted=lambda step: step["op_id"] != "CARGO")
                self.assertEqual({op for op, code in out["blocked"].items() if code == "DEPENDENCY_PENDING"} - {"SHIP"}, waiting, out)

    def test_legs_of_different_seaway_prefabs_are_checked_against_each_other(self) -> None:
        def narrow(plan: dict) -> None:
            plan["prefabs"]["Narrow Seaway"] = {**plan["prefabs"][SEAWAY], "name": "Narrow Seaway"}
            next(link for link in plan["links"] if link["id"] == "SEA3")["prefab"] = "Narrow Seaway"

        self.start(narrow)
        build = self.city.build

        def off(path: str, q: dict) -> dict:  # 起点偏开 3 m，没并上前一段
            found = build(path, q)
            if q.get("prefab") == "Narrow Seaway":
                self.city.nets[-1]["start"]["x"] += 3
            return found
        self.city.build = off
        out = self.build_all()
        self.assertEqual((out["code"], out["op_id"]), ("NOT_JOINED", "SEA3#1"), out)
        self.assertIn(("SEA3#1", "seaway", "open"), self.ends(out))

    def test_a_harbor_in_a_later_phase_leaves_the_end_unverified_without_stopping(self) -> None:
        def later(plan: dict) -> None:
            plan["facilities"][0]["phase"] = plan["transit"][0]["phase"] = 2

        self.start(later)
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertIn(("SEA4#1", "CARGO", "unverified"), self.ends(out))
        report = self.verify()
        self.assertEqual((report["complete"], report["unchecked"], report["seaway_ends"]["SEA4#1"][1]["phase"]), (False, ["SEA4#1"], 2), report)

    def test_unreadable_joints_are_left_unverified_without_stopping(self) -> None:
        self.city.counts = False
        self.start()
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual({status for *_, status in self.ends(out)}, {"unverified"})
        report = self.verify()
        self.assertEqual((report["complete"], [op for op in report["unchecked"] if op.startswith("SEA")]),
                         (False, [f"SEA{i}#1" for i in range(1, 5)]), report)


HOME_PREFAB = "EU_ResidentialLow01_L1_2x2"


class DezoneCity(FakeCity):
    """左下 160×96 已划低密住宅，其中一栋长出来的房子占着格子。"""

    def __init__(self) -> None:
        super().__init__()
        self.zone_names = ["EU Residential Low", "EU Commercial Low"]
        for cell in self.cells:
            if cell[0] < 160 and cell[1] < 96:
                cell[2] = 0
        self.buildings = [{"entity": {"index": 950, "version": 1}, "prefab": HOME_PREFAB, "kind": "residential",
                           "position": xz(32, 40), "lotMeters": {"width": 16, "depth": 16}}]

    def snapshot(self, revision: int) -> dict:
        data = super().snapshot(revision)
        data["buildings"] = {"buildings": list(self.buildings)}
        return data

    def occupied(self, q: dict) -> int:
        return sum(float(q["x1"]) <= b["position"]["x"] <= float(q["x2"]) and float(q["z1"]) <= b["position"]["z"] <= float(q["z2"])
                   for b in self.buildings)

    def post(self, path: str, q: dict):
        if path == "/build/preview/demolish":
            self.posts.append((path, q))
            gone = [{**b["entity"], "prefab": b["prefab"], "position": b["position"], "building": True}
                    for b in self.buildings if str(b["entity"]["index"]) == q["index"]]
            return {"verdict": "needs_approval", "zoning": {"occupiedCells": 0}, "result": {"deletedCount": 1, "deleted": gone}}
        if path == "/build/preview/zone" and q["zone"] == "None" and self.has_preview:
            self.posts.append((path, q))
            taken = self.occupied(q)
            return {"verdict": "needs_approval" if taken else "pass", "zoning": {"occupiedCells": taken}}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/build/demolish":
            self.buildings = [b for b in self.buildings if str(b["entity"]["index"]) != q["index"]]
            return {"demolished": True}
        if path == "/build/zone" and q["zone"] == "None":
            for cell in self.cells:
                if float(q["x1"]) <= cell[0] <= float(q["x2"]) and float(q["z1"]) <= cell[1] <= float(q["z2"]):
                    cell[2] = -1
            return {"built": True}
        return super().build(path, q)


class DezoneRunTests(ExecutorCase):
    def setUp(self) -> None:
        super().setUp()
        self.city = DezoneCity()

    def dezone(self, demolish: bool = True, **extra) -> dict:
        item = {"id": "DZ1", "phase": 1, "rect": [0, 0, 160, 96], "from": ["EU Residential Low"], **extra}
        if demolish:
            item["demolish"] = [{"prefab": HOME_PREFAB, "at": [32, 40]}]
        return item

    def write_plan(self, plan: dict, phases: tuple = (1, 2)) -> None:
        write_signed_plan(self, plan, phases)

    def plan(self, *dezones: dict, zones: list | None = None) -> dict:
        return self.small_plan(dezones=list(dezones), zones=zones or [])

    def build_all(self, phase: int = 1) -> dict:
        """到检查点就重采重编再接着建。"""
        out = self.run_order(phase)
        if out["code"] == "CHECKPOINT":
            self.next_revision(phase)
            out = self.run_order(phase)
        return out

    def sent(self, route: str) -> list[dict]:
        return [q for path, q in self.city.posts if path == route]

    def cell_zones(self) -> set[int]:
        return {zone for x, z, zone, _ in self.city.cells if x < 160 and z < 96}

    def test_demolish_then_dezone_then_rezone(self) -> None:
        zone = {"id": "Z1", "phase": 1, "zone": "EU Commercial Low", "rect": [0, 0, 160, 96], "density": "low"}
        self.start(self.plan(self.dezone(), zones=[zone]))
        self.city.zone_names = ["EU Residential Low", "EU Commercial Low"]
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([path for path, _ in self.city.formal() if path.startswith("/build/")],
                         ["/build/demolish", "/build/zone", "/build/road/connect", "/build/road/connect", "/build/zone"])
        self.assertEqual([q["zone"] for q in self.sent("/build/zone")], ["None", "EU Commercial Low"])
        order = self.order()
        self.assertEqual(([r["prefab"] for r in order["removed"]], order.get("restore", [])), ([HOME_PREFAB], []))
        self.assertEqual(self.cell_zones(), {1})
        report = self.verify()  # 改划以后退区步骤仍算完成
        self.assertEqual((report["missing"], report["deviated"]), ([], []))

    def test_game_stays_paused_between_demolishing_and_dezoning(self) -> None:
        self.start(self.plan(self.dezone()))
        out = self.run_order(max_ops=1, brief=True)
        self.assertEqual(out["code"], "LIMIT_REACHED", out)
        self.assertEqual(out["simulation"]["released"], False, out)
        self.assertIn("DZ1", out["simulation"]["why"])

    def test_unlisted_zone_or_occupied_cells_stop(self) -> None:
        self.start(self.plan(self.dezone(**{"from": ["EU Residential Low"]})))
        self.city.cells[1][2] = 1  # 框里混着清单外的区划
        out = self.build_all()
        self.assertEqual(out["code"], "DEZONE_MISMATCH", out)
        self.assertEqual(self.sent("/build/zone"), [])
        self.city.cells[1][2] = 0
        self.city.buildings.append({"entity": {"index": 951, "version": 1}, "prefab": HOME_PREFAB, "kind": "residential",
                                    "position": xz(100, 40)})  # 编单以后又长出一栋
        out = self.build_all()
        self.assertEqual(out["code"], "NEEDS_APPROVAL", out)
        self.assertEqual(self.sent("/build/zone"), [])
        self.assertEqual(len(self.sent("/build/demolish")), 1)

    def test_empty_land_is_cleared_and_no_preview_means_no_dezone(self) -> None:
        self.city.buildings = []
        self.city.has_preview = False
        self.start(self.plan(self.dezone(demolish=False)))
        out = self.run_order(without_preview=BASIS)
        self.assertEqual(out["code"], "PREVIEW_UNAVAILABLE", out)
        self.assertEqual(self.sent("/build/zone"), [])
        self.city.has_preview = True
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        self.assertEqual(self.cell_zones(), {-1})

    def test_demolished_target_counts_as_done(self) -> None:
        self.city.buildings = []
        self.write_plan(self.plan(self.dezone()))
        self.compile()
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual(self.sent("/build/demolish"), [])

    def test_approved_dezone_uses_its_native_preview_when_the_audit_is_red(self) -> None:
        self.start(self.plan(self.dezone()))
        self.audit(build_allowed=False, build_scope="GAP_FILL_ONLY", pipeline_ok=False)
        out = self.build_all()
        self.assertEqual((out["code"], out["sent"]), ("AUDIT_BLOCKED", 0), out)
        self.assertEqual(self.city.formal(), [])
        self.audit(build_allowed=False, build_scope="GAP_FILL_ONLY", build_blockers=["FORECAST_BREACHED"])
        out = self.build_all()
        self.assertEqual(out["code"], "PHASE_DONE", out)
        self.assertEqual([q["zone"] for q in self.sent("/build/zone")], ["None"])
        self.assertEqual(len(self.sent("/build/preview/zone")), 1)
        self.assertEqual([r["prefab"] for r in self.order()["removed"]], [HOME_PREFAB])
        self.assertEqual(self.cell_zones(), {-1})

    def test_later_dezone_is_not_reported_against_the_earlier_zone(self) -> None:
        self.city.buildings = []
        zone = {"id": "Z1", "phase": 1, "zone": "EU Commercial Low", "rect": [0, 0, 160, 96], "density": "low"}
        plan = self.plan(zones=[zone])
        plan["phases"][1].update(growth_window_hours=0)
        self.start(plan)
        self.assertEqual(self.build_all()["code"], "PHASE_DONE")
        # 第一期放完地以后改版加一条第二期退区
        plan["dezones"] = [self.dezone(demolish=False, phase=2, **{"from": ["EU Commercial Low"]})]
        self.write_plan(plan, phases=(2,))
        self.compile(2)
        self.assertEqual(self.build_all(2)["code"], "PHASE_DONE")
        self.assertEqual(self.cell_zones(), {-1})
        self.assertEqual(self.verify()["missing"], [])


class OccupiedZoneCity(FakeCity):
    """框 [0,0,160,96] 原来是低密住宅，换成商业。占用格按桥的 CountCells 数：格子已占用、分区会变。"""

    def __init__(self) -> None:
        super().__init__()
        self.zone_names = ["EU Residential Low", "EU Commercial Low"]
        self.extra_preview, self.surprise, self.near_reads, self.unread = {}, False, 0, False
        for cell in self.cells:
            if cell[0] < 160 and cell[1] < 96:
                cell[2] = 0
        self.stand(950, HOME_PREFAB, "residential", (32, 40))

    def stand(self, index: int, prefab: str | None, kind: str | None, at: tuple, size: int = 16, **extra) -> None:
        self.buildings.append({"entity": {"index": index, "version": 1}, "prefab": prefab, "kind": kind, "position": xz(*at),
                               "facingDegrees": 0.0, "lotMeters": {"width": size, "depth": size}, **extra})
        self.occupy(at, size)

    def occupy(self, at: tuple, size: int = 16) -> None:
        for cell in self.cells:
            if max(abs(cell[0] - at[0]), abs(cell[1] - at[1])) < size / 2:
                cell[3] = 1

    def get(self, path: str, q: dict):
        if path == "/city/buildings/near" and "query" not in q:
            self.near_reads += 1
            if self.unread:
                return 500, {"error": "game busy"}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path != "/build/preview/zone":
            return super().post(path, q)
        self.posts.append((path, q))
        x1, z1, x2, z2 = (float(q[k]) for k in ("x1", "z1", "x2", "z2"))
        taken = sum(cell[3] for cell in self.cells if x1 <= cell[0] <= x2 and z1 <= cell[1] <= z2
                    and (cell[2] < 0 or self.zone_names[cell[2]] != q["zone"]))
        body = {"verdict": "needs_approval" if taken else "pass", "errors": [], "warnings": [],
                "willDemolish": {"count": 0, "buildings": 0, "items": [], "truncated": False},
                "result": {"deleted": [], "deletedCount": 0, "deletedTruncated": False},
                "zoning": {"changedCells": 240, "occupiedCells": taken}}
        return {**body, **self.extra_preview}

    def build(self, path: str, q: dict):
        if path == "/build/zone" and self.surprise and "allowDemolish" not in q:
            return 409, {"error": "would_demolish", "applied": False, "willDemolish": {"count": 1}}
        return super().build(path, q)


class OccupiedZoneTests(ExecutorCase):
    """放分区只碰到占用格：按常规放行，写明游戏随后会清掉几栋自长建筑。"""

    def setUp(self) -> None:
        super().setUp()
        self.city = OccupiedZoneCity()

    def ready(self, rects: tuple = ([0, 0, 160, 96],), zone: str = "EU Commercial Low") -> None:
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": zone, "density": "low", "rect": rect}
                                          for n, rect in enumerate(rects, 1)]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()

    def zones(self) -> list[dict]:
        return [q for path, q in self.city.formal() if path == "/build/zone"]

    def test_grown_buildings_are_counted_as_cleared_later(self):
        self.city.stand(951, "EU_CommercialLow01_L1_2x2", "commercial", (64, 40))  # 和新分区一致，不会被清
        for cell in self.city.cells:
            if 56 < cell[0] < 72 and 32 < cell[1] < 48:
                cell[2] = 1
        self.city.stand(952, HOME_PREFAB, "residential", (200, 40))  # 框外
        self.ready()
        done = self.run_order()
        self.assertEqual(done["code"], "PHASE_DONE", done)
        self.assertEqual([("allowDemolish" in q, q["zone"]) for q in self.zones()], [(False, "EU Commercial Low")])
        self.assertEqual({cell[2] for cell in self.city.cells if cell[0] < 160 and cell[1] < 96}, {1})
        grown, = done["demolished"]
        self.assertEqual((grown["kind"], grown["count"], grown["will_clear"]), ("growable", 1, 1))
        self.assertIn("已拆 0 栋，改分区后游戏随后会清掉 1 栋", grown["note"])
        order = self.order()
        self.assertEqual((order.get("removed", []), order.get("restore", [])), ([], []))
        step = next(s for s in order["steps"] if s["op_id"] == "Z1")
        self.assertEqual([r["entity"]["index"] for r in step["result"]["zoned_over"]["growables"]], [950])

    def test_building_across_two_frames_counts_once(self):
        self.city.buildings.clear()
        self.city.stand(953, HOME_PREFAB, "residential", (80, 40))
        self.ready(([0, 0, 80, 96], [80, 0, 160, 96]))
        done = self.run_order()
        self.assertEqual((done["code"], len(self.zones()), done["demolished"][0]["count"]), ("PHASE_DONE", 2, 1), done)

    def test_facilities_landmarks_and_bare_cells_go_ahead_and_are_named(self):
        for name, stand, told in (
                ("水塔", ("WaterTower01", "service/other"), "WaterTower01（100, 40）不受影响"),
                ("变电站", ("TransformerStation02", "service/other"), "TransformerStation02（100, 40）不受影响"),
                ("标志性建筑", ("SignatureOffice01_4x4", "office"), "SignatureOffice01_4x4（100, 40）不受影响"),
                ("认不出种类", ("CN_SkylinePalace", "office"), "CN_SkylinePalace（100, 40）认不出种类"),
                ("读不出名字", (None, None), "读不出名字的建筑（100, 40）认不出种类"),
                ("框里没有建筑", None, "清掉自长建筑 0 栋")):
            with self.subTest(name):
                self.setUp()
                self.city.buildings.clear()
                self.city.stand(960, *stand, (100, 40), 32) if stand else self.city.occupy((100, 40))
                self.ready()
                done = self.run_order()
                self.assertEqual((done["code"], len(self.zones()), done["demolished"]), ("PHASE_DONE", 1, []), done)
                self.assertIn(told, done["zoned_over"]["Z1"])

    def test_unreadable_or_cut_list_goes_ahead_without_a_count(self):
        for name, change, why in (("读取失败", {"unread": True}, "game busy"), ("清单截断", {"near_hidden": 3}, "少 3 栋")):
            with self.subTest(name):
                self.setUp()
                self.ready()
                for key, value in change.items():
                    setattr(self.city, key, value)
                done = self.run_order()
                self.assertEqual((done["code"], len(self.zones())), ("PHASE_DONE", 1), done)
                self.assertIn("没数出来", done["zoned_over"]["Z1"])
                self.assertIn(why, done["zoned_over"]["Z1"])
                self.assertEqual(done["demolished"], [{"kind": "growable", "uncounted": ["Z1"],
                                                       "note": "Z1 改分区，受影响的自长建筑没数出来"}])

    def test_anything_else_to_approve_still_stops(self):
        shop = {"index": 7, "version": 1, "prefab": "Pipe", "position": xz(40, 40)}
        for name, extra in (("要拆东西", {"willDemolish": {"count": 1, "items": [shop]}}),
                            ("要拆的没列全", {"willDemolish": {"count": 1, "items": []}}),
                            ("没给要拆的清单", {"willDemolish": None}),
                            ("会删东西", {"result": {"deleted": [None], "deletedCount": 1}}),
                            ("预演带错误", {"errorCount": 1}),
                            ("没给占用格数", {"zoning": None})):
            with self.subTest(name):
                self.setUp()
                self.ready()
                self.city.extra_preview = extra
                self.assertNotEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual(self.zones(), [])

    def test_painting_unzoned_is_dezoning_and_still_stops(self):
        for name in ("Unzoned", "None", "none"):
            with self.subTest(name):
                self.setUp()
                self.ready(zone=name)
                stopped = self.run_order()
                self.assertEqual((stopped["code"], stopped["demolished"], self.zones()), ("NEEDS_APPROVAL", [], []), stopped)

    def test_demolition_that_appears_after_the_preview_is_refused(self):
        self.ready()
        self.city.surprise = True
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["demolished"]), ("NEEDS_APPROVAL", []), stopped)
        self.assertEqual({cell[2] for cell in self.city.cells if cell[0] < 160 and cell[1] < 96}, {0})

    def test_invalid_audit_still_stops_occupied_commercial_rezoning(self):
        self.ready()
        self.audit(build_allowed=False, build_scope=None, pipeline_ok=False)
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["sent"], stopped["demolished"]), ("AUDIT_BLOCKED", 0, []), stopped)
        self.assertEqual(self.zones(), [])

    def test_buildings_are_read_only_when_cells_are_occupied(self):
        self.ready(([0, 0, 80, 96], [160, 0, 240, 80]))
        self.city.near_reads = 0
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((len(self.zones()), self.city.near_reads), (2, 1))


class ZoneBatchTests(ExecutorCase):
    """桥能整批划区时几框一次发送，逐框核对、记账和停工与逐框划相同。"""

    SINGLE = ["/build/preview/zone", "/build/zone"]
    BATCH = ["/build/preview/zone/batch", "/build/zone/batch"]

    def ready(self, count: int = 3, capable: bool = True) -> None:
        self.start(self.small_plan(zones=[{"id": f"Z{n}", "phase": 1, "zone": "EU Commercial Low", "density": "low",
                                           "rect": [n * 96, 0, n * 96 + 80, 80]} for n in range(count)]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        self.next_revision()
        self.city.capabilities = ["zoneBatch"] if capable else []
        self.city.posts.clear()

    def zones(self) -> dict:
        return {step["op_id"]: step for step in self.order()["steps"] if step["op_id"].startswith("Z")}

    def posted(self) -> list[str]:
        return [path for path, _ in self.city.posts if path in (*self.SINGLE, *self.BATCH)]

    def drop(self, build, *boxes: int) -> dict:
        """桥回成功，但这几框的格子没有变。"""
        reply = build()
        for cell in self.city.cells:
            if any(n * 96 <= cell[0] <= n * 96 + 80 for n in boxes):
                cell[2] = -1
        return reply

    def test_one_request_paints_every_box_and_each_keeps_its_own_record(self):
        self.ready()
        get, reads = self.city.get, []
        with patch.object(self.city, "get", lambda path, q: (reads.append(path), get(path, q))[1]):
            done = self.run_order()
        self.assertEqual((done["code"], done["sent"], self.posted(), reads.count("/city/zoning/cells")),
                         ("PHASE_DONE", 3, self.BATCH, 2), done)
        self.assertEqual(self.city.formal()[0][1], {"zones": [
            {"op": f"Z{n}", "zone": "EU Commercial Low", "x0": n * 96.0, "z0": 0.0, "x1": n * 96.0 + 80, "z1": 80.0} for n in range(3)]})
        for op, step in self.zones().items():
            self.assertEqual((step["state"], step["attempts"], step["result"]["sent_revision"], step["result"]["sent_frame"],
                              step["result"]["response"]["body"]["op"]), ("ok", 1, self.revision, self.city.frame, op))
            self.assertIn("sent_at", step["result"])

    def test_without_the_ability_or_with_no_batch_boxes_go_one_by_one(self):
        for capable, options in ((False, {}), (True, {"no_batch": True})):
            with self.subTest(capable=capable):
                self.setUp()
                self.ready(capable=capable)
                done = self.run_order(**options)
                self.assertEqual((done["code"], done["sent"], self.posted()), ("PHASE_DONE", 3, self.SINGLE * 3), done)

    def test_boxes_after_one_that_would_stop_are_not_painted(self):
        self.ready(4)
        check = pe._Run.check_related_faults

        def fault(job, step, **extra):
            if step["op_id"] == "Z2":
                raise pe.Halt("STOP_LINE", {"op": "Z2", "related": []})
            return check(job, step, **extra)
        with patch.object(pe._Run, "check_related_faults", fault):
            stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"], self.posted()), ("STOP_LINE", "Z2", 2, self.BATCH), stopped)
        self.assertEqual([step["state"] for step in self.zones().values()], ["ok", "ok", "pending", "pending"])
        self.assertEqual(self.zones()["Z2"]["attempts"], 0)

    def test_the_batch_keeps_to_the_request_limit(self):
        self.ready(4)
        stopped = self.run_order(max_ops=3)
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("LIMIT_REACHED", "Z3", 3), stopped)
        self.assertEqual([step["state"] for step in self.zones().values()], ["ok", "ok", "ok", "pending"])

    def box(self, n: int) -> list[list]:
        return [cell for cell in self.city.cells if n * 96 <= cell[0] <= n * 96 + 80 and 0 <= cell[1] <= 80]

    def house(self, cell: list) -> None:
        cell[2:] = [self.city.zone_names.index("EU Residential Low"), 1]
        self.city.buildings.append({"entity": {"index": 9, "version": 1}, "prefab": HOME_PREFAB, "kind": "residential",
                                    "position": xz(*cell[:2]), "facingDegrees": 0.0, "lotMeters": {"width": 8, "depth": 8}})

    def test_occupied_cells_stay_in_the_batch_unless_homes_would_be_cleared(self):
        for home, sent in ((False, self.BATCH), (True, [*self.BATCH, *self.SINGLE, *self.BATCH])):
            with self.subTest(home=home):
                self.setUp()
                self.ready(5)
                self.city.zone_names = ["EU Residential Low"]
                cell = self.box(2)[20]
                cell[2:] = [0, 1]
                if home:
                    self.house(cell)
                done = self.run_order()
                self.assertEqual((done["code"], done["sent"], self.posted()), ("PHASE_DONE", 5, sent), done)
                self.assertEqual(self.city.zone_names[cell[2]], "EU Commercial Low" if home else "EU Residential Low")
                if not home:
                    self.assertIn("没有改", done["zoned_over"]["Z2"])

    def test_going_on_skips_empty_and_office_boxes_and_keeps_the_rest_together(self):
        self.ready(6)
        self.city.zone_names = ["Office High", "EU Residential Low"]
        self.city.cells += [[x, z, -1, 0] for x in range(484, 564, 8) for z in range(4, 84, 8)]
        gone = {id(cell) for cell in self.box(0)}
        self.city.cells = [cell for cell in self.city.cells if id(cell) not in gone]  # 框里没有格子
        self.box(2)[0][2:] = [0, 1]  # 在用办公
        for cell in self.box(4):  # 全是占用格，底下没有建筑
            cell[2:] = [1, 1]
        self.house(self.box(5)[20])
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], done["sent"], done["blocked"]), ("PHASE_PARTIAL", 3, {
            "Z0": "NOTHING_TO_ZONE", "Z2": "DEMOLISH_PROTECTED", "Z4": "NOTHING_TO_ZONE"}), done)
        self.assertEqual(self.posted(), [*self.BATCH, *self.SINGLE])
        self.assertEqual([step["state"] for step in self.zones().values()],
                         ["pending", "ok", "pending", "ok", "pending", "ok"])
        self.assertEqual({self.zones()[op]["attempts"] for op in ("Z0", "Z2", "Z4")}, {0})

    def test_an_empty_box_stops_a_plain_run_before_the_later_boxes(self):
        for empty, sent in ((0, []), (2, self.BATCH)):
            with self.subTest(empty=empty):
                self.setUp()
                self.ready(4)
                gone, post = {id(cell) for cell in self.box(empty)}, self.city.post
                self.city.cells = [cell for cell in self.city.cells if id(cell) not in gone]

                def answer(path, q):
                    reply = post(path, q)
                    return {"verdict": "nothing_generated"} if path == self.SINGLE[0] else reply
                with patch.object(self.city, "post", answer):
                    stopped = self.run_order()
                self.assertEqual((stopped["code"], stopped["op_id"], self.posted()),
                                 ("PREVIEW_FAILED", f"Z{empty}", [*sent, self.SINGLE[0]]), stopped)
                self.assertEqual([step["state"] for step in self.zones().values()], ["ok"] * empty + ["pending"] * (4 - empty))

    def test_cells_on_the_edge_do_not_decide_a_box(self):
        self.ready(3)
        self.city.zone_names = ["Office High", "EU Residential Low"]
        for cell in self.box(0):  # 整格都被占用，只有压在框边的一格空着
            cell[2:] = [1, 1]
        self.city.cells += [[2, 40, -1, 0], [96 + 81, 44, 0, 1]]  # 后一格是框外的在用办公
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], done["sent"], self.posted()), ("PHASE_DONE", 3, [*self.SINGLE, *self.BATCH]), done)

    def test_going_on_drops_boxes_the_bridge_finds_nothing_in(self):
        self.ready(4)
        post = self.city.post

        def answer(path, q):
            reply = post(path, q)
            if path == self.BATCH[0]:
                reply["rects"][1]["cellsSubmitted"] = 0
            return reply
        with patch.object(self.city, "post", answer):
            done = self.run_order(keep_going=True)
        self.assertEqual((done["sent"], done["blocked"], self.posted()), (3, {"Z1": "NOTHING_TO_ZONE"}, self.BATCH), done)
        self.assertEqual([row["op"] for row in self.city.formal()[0][1]["zones"]], ["Z0", "Z2", "Z3"])

    def test_an_unpainted_box_does_not_stop_the_rest_when_the_first_was_skipped(self):
        self.ready(4)
        gone = {id(cell) for cell in self.box(0)}
        self.city.cells = [cell for cell in self.city.cells if id(cell) not in gone]
        self.city.next = [lambda build: self.drop(build, 2)]
        done = self.run_order(keep_going=True)
        self.assertEqual((done["code"], done["blocked"]), ("PHASE_PARTIAL", {"Z0": "NOTHING_TO_ZONE", "Z2": "READBACK_MISMATCH"}), done)

    def test_a_batch_preview_that_does_not_pass_goes_back_to_single_boxes(self):
        dirty = {"verdict": "pass", "applied": False, "unchanged": {"status": "FAIL", "changed": [], "residue": {
            "temp": 1, "errorMarkers": 0, "definitions": 0}}}
        for name, reply in (("挡住", {"verdict": "blocked", "errors": [{"type": "X"}]}), ("忙", (409, {"error": "busy"})),
                            ("抢格", (409, {"error": "overlap", "code": "ZONE_BATCH_OVERLAP", "ops": ["Z0", "Z1", "Z2"]})),
                            ("有残留", dirty), ("没有回音", None)):
            with self.subTest(name):
                self.setUp()
                self.ready()
                post = self.city.post

                def answer(path, q):
                    if path != self.BATCH[0]:
                        return post(path, q)
                    self.city.posts.append((path, q))
                    if reply is None:
                        raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
                    return reply
                with patch.object(self.city, "post", answer):
                    done = self.run_order()
                self.assertEqual((done["code"], done["sent"], self.posted()), ("PHASE_DONE", 3, [self.BATCH[0], *self.SINGLE * 3]), done)

    def test_a_refused_batch_that_changed_nothing_goes_back_to_single_boxes(self):
        for status, error in ((400, "bad zones"), (409, "another build operation is in progress, retry shortly")):
            with self.subTest(error):
                self.setUp()
                self.ready()
                self.city.next = [lambda build: (status, {"error": error})]
                done = self.run_order()
                self.assertEqual((done["code"], done["sent"], self.posted()), ("PHASE_DONE", 3, [*self.BATCH, *self.SINGLE * 3]), done)
                self.assertEqual({step["attempts"] for step in self.zones().values()}, {1})

    def test_a_batch_answer_that_leaves_it_open_is_never_sent_again(self):
        for status, error in ((409, "build operation interrupted by another tool; inspect the target before retrying"),
                              (503, "main thread did not answer")):
            with self.subTest(error):
                self.setUp()
                self.ready()
                self.city.next = [lambda build: (status, {"error": error})]
                self.assertEqual((self.run_order()["code"], self.run_order()["code"], self.posted()), ("STEP_UNKNOWN", "STEP_UNKNOWN", self.BATCH))

    def test_a_timed_out_batch_is_read_back_and_never_sent_again(self):
        for built, code, states in ((True, "PHASE_DONE", {"ok"}), (False, "STEP_UNKNOWN", {"unknown"})):
            with self.subTest(built=built):
                self.setUp()
                self.ready()
                self.city.next = [timeout(built)]
                first = self.run_order()
                self.assertEqual((first["code"], first["sent"], self.posted()), (code, 3, self.BATCH), first)
                self.assertEqual({step["state"] for step in self.zones().values()}, states)
                self.assertEqual(self.run_order()["code"], code)
                self.assertEqual(self.posted(), self.BATCH)

    def test_a_box_left_unpainted_fails_alone(self):
        self.ready()
        self.city.next = [lambda build: self.drop(build, 1)]
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["reason"]["found"]), ("READBACK_MISMATCH", "Z1", "missing"), stopped)
        self.assertEqual([step["state"] for step in self.zones().values()], ["ok", "failed", "ok"])
        self.setUp()
        self.ready()
        self.city.next = [lambda build: self.drop(build, 1)]
        went_on = self.run_order(keep_going=True)  # 连续施工：记下这一框，接着做
        self.assertEqual((went_on["code"], went_on["blocked"]), ("PHASE_PARTIAL", {"Z1": "READBACK_MISMATCH"}), went_on)


class WaveBridge:
    """带 buildBatchV1 的假桥，和某个假城合用：逐件做、第一件没成就停，回执照 BuildBatchJobs.cs。

    每件仍走假城自己的单件应答，所以 posts 和逐件施工时可以直接比；整批请求另记在 batches。
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.capabilities, self.boot = ["buildBatchV1"], "boot-1"
        self.batches: list[tuple[str, dict]] = []
        self.jobs: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.calls = 0  # 全部请求数，含只读
        self.lag = 0  # 提交后前几次查进度仍说在做
        self.lost = None  # 下一次正式提交没有回音："late" 已经受理，"never" 没收到
        self.doom = lambda route, params: None  # 正式施工时桥发现清单外的拆除，返回应答

    def __call__(self, **request) -> dict:
        self.calls += 1
        return super().__call__(**request)

    def get(self, path: str, q: dict):
        if path != "/build/batch/status":
            return super().get(path, q)
        job = self.jobs.get(q["job"])
        if job is None:
            return 404, {"error": "BATCH_JOB_UNKNOWN", "code": "BATCH_JOB_UNKNOWN", "job": q["job"], "bootId": self.boot}
        if self.lag:
            self.lag -= 1
            return {**job, "state": "running", "items": []}
        return job

    def post(self, path: str, q: dict):
        if path == "/build/batch/cancel":
            self.cancelled.append(q["job"])
            return {"job": q["job"], "known": q["job"] in self.jobs, "cancelled": True, "bootId": self.boot}
        if path not in ("/build/batch", "/build/preview/batch"):
            return super().post(path, q)
        self.batches.append((path, q))
        lost, self.lost = (self.lost, None) if path == "/build/batch" else (None, self.lost)
        if lost != "never":
            if q["expectFrame"] != self.frame:
                return 409, {"error": "BATCH_FRAME_CHANGED", "code": "BATCH_FRAME_CHANGED", "accepted": False, "bootId": self.boot}
            self.jobs[q["job"]] = self.work(q, preview=path != "/build/batch")
        if lost:
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
        return {"job": q["job"], "accepted": True, "state": "queued", "count": len(q["items"]), "bootId": self.boot, "loadGeneration": 1}

    def work(self, q: dict, preview: bool) -> dict:
        rows, stop = [], None
        for item in q["items"]:
            if stop:
                rows.append({"id": item["id"], "state": "not_started"})
                continue
            route = "/build/preview/" + item["route"].removeprefix("/build/").removeprefix("/") if preview else item["route"]
            try:
                reply = (self.brush(item["body"], preview) if "body" in item else
                         (None if preview else self.doom(route, item["params"])) or self.post(route, dict(item["params"])))
            except bridge_guard.BridgeTransportError:
                rows.append({"id": item["id"], "state": "unknown", "code": "NO_ANSWER"})
                stop = {"id": item["id"], "code": "ITEM_UNKNOWN"}
                continue
            status, body = reply if isinstance(reply, tuple) else (200, reply)
            good = body.get("verdict", body.get("status")) in ("pass", "needs_approval", "dry_run") if preview else status == 200
            sure = status != 409 or body.get("error") in ("would_demolish", "demolish_changed") or str(body.get("error")).endswith("nothing was changed")
            state = "ok" if good else "refused" if sure else "unknown"
            rows.append({"id": item["id"], "state": state, "status": status, "body": body, "frames": 3, "ms": 98})
            stop = None if good else {"id": item["id"], "code": "ITEM_REFUSED" if sure else "ITEM_UNKNOWN"}
        return {"job": q["job"], "preview": preview, "state": "stopped" if stop else "done", "count": len(rows), "bootId": self.boot,
                "finished": sum(row["state"] != "not_started" for row in rows), "loadGeneration": 1, "stop": stop, "items": rows}


class WaveCity(WaveBridge, FakeCity):
    pass


class WaveLaneCity(WaveBridge, LaneCity):
    pass


class WaveTests(ExecutorCase):
    """整波：桥连着做几件时，核对、记账、停手位置和逐件相同；说不清的绝不重发。"""

    FORMAL = "/build/batch"
    REFUSED = (409, {"error": "operation blocked by game validation (OverlapExisting); nothing was changed"})

    def schools(self, count: int = 4, capable: bool = True, gap: int = 180, **extra) -> None:
        self.city = WaveCity()
        self.city.capabilities = ["buildBatchV1"] if capable else []
        self.start(self.small_plan(facilities=[
            {"id": f"F{n}", "phase": 1, "service": "education", "prefab": "ElementarySchool01", "place": "free",
             "x": 60 + n % 20 * gap, "z": 60 + n // 20 * 180, "rotation": 0} for n in range(count)], **extra))

    def only(self, kinds=("building", "transit_stop"), **options) -> dict:
        return self.run_order(wanted=lambda step: step["expect"]["kind"] in kinds, **options)

    def steps(self, lead: str = "F") -> dict:
        return {step["op_id"]: step for step in self.order()["steps"] if step["op_id"].startswith(lead)}

    def waves(self, path: str = FORMAL) -> list[list[str]]:
        return [[item["id"] for item in body["items"]] for at, body in self.city.batches if at == path]

    def test_one_wave_leaves_the_same_city_and_records_as_one_by_one(self):
        """全成、第三件被拒、结果未定：两种走法的城市、正式请求、步骤状态、停工码和停手位置一致。"""
        for name, answer in (("全成", None), ("被拒", lambda build: self.REFUSED), ("说不清", lambda build: (409, {"error": "interrupted"})),
                             ("没有回音", timeout(False)), ("没有回音但建成", timeout(True))):
            seen = []
            for capable in (False, True):
                self.setUp()
                self.schools(5, capable)
                self.city.next = [lambda build: build(), lambda build: build(), answer] if answer else []
                out = self.only()
                seen.append(([(b["prefab"], b["position"]) for b in self.city.buildings], self.city.formal(), out["code"], out["op_id"], out["sent"],
                             out["reason"] if out["code"].startswith("PHASE") else {k: out["reason"].get(k) for k in ("found", "response")} if name != "没有回音" else None,
                             {op: (s["state"], s["attempts"], s["result"].get("sent_frame"), s["result"].get("placed_at"), s["result"].get("others"))
                              for op, s in self.steps().items() if s["state"] != "pending"}))
                self.assertEqual(self.waves()[:1], [[f"F{n}" for n in range(5)]] if capable else [])
            with self.subTest(name):
                self.assertEqual(*seen)

    def test_one_the_city_does_not_show_stops_the_run_after_the_wave_is_settled(self):
        """和逐件唯一的差别：读回在整波之后，所以同波后面互不相干的几件已经建好，照实记完成。"""
        self.schools(4)
        self.city.next = [lambda build: build(), lambda build: {"placed": True}]
        out = self.only()
        self.assertEqual((out["code"], out["op_id"], out["reason"]["found"]), ("READBACK_MISMATCH", "F1", "missing"), out)
        self.assertEqual([s["state"] for s in self.steps().values()], ["ok", "failed", "ok", "ok"])

    def test_steps_after_a_refusal_stay_open_and_are_sent_once_next_time(self):
        self.schools(4)
        self.city.next = [lambda build: build(), lambda build: self.REFUSED]
        self.assertEqual(self.only()["code"], "REQUEST_REFUSED")
        self.assertEqual([(s["state"], s["attempts"], *(key in s["result"] for key in ("sent_at", "job", "others"))) for s in self.steps().values()],
                         [("ok", 1, True, True, True), ("failed", 1, True, True, True), ("pending", 0, False, False, False), ("pending", 0, False, False, False)])
        self.assertEqual(self.run_order(wanted=lambda step: step["op_id"] in ("F2", "F3"))["code"], "PHASE_PARTIAL")
        self.assertEqual(self.waves(), [["F0", "F1", "F2", "F3"], ["F2", "F3"]])

    def test_an_old_bridge_gets_the_same_requests_as_before(self):
        self.schools(3, capable=False)
        self.assertEqual(self.only()["code"], "PHASE_PARTIAL")
        self.assertEqual(([path for path, _ in self.city.posts], self.city.batches), (["/build/preview/place", "/build/place"] * 3, []))

    @patch.object(pe, "FACILITIES_PER_SAVE", 5)
    def test_a_wave_ends_where_progress_must_be_saved_and_before_plots_that_touch(self):
        self.schools(7)
        self.only()
        self.assertEqual(self.waves(), [["F0", "F1", "F2", "F3", "F4"], ["F5", "F6"]])
        self.setUp()
        self.schools(4, gap=50)  # 地块宽 48 m，只隔 2 m：互相牵连，逐件办
        self.only()
        self.assertEqual((self.waves(), len(self.city.buildings)), ([], 4))

    @patch.object(pe, "FACILITIES_PER_SAVE", 5)
    def test_archiving_still_follows_every_fifth_building(self):
        """一段路先由单件建两座，整波接着建时也在第五座断开。"""
        self.schools(8)
        seen = []
        self.run_order(wanted=lambda step: step["op_id"] in ("F0", "F1"))
        out = self.only(keep_going=True, after_confirmed=lambda step: seen.append((step["op_id"], len(self.city.buildings))))
        self.assertEqual(out["code"], "PHASE_PARTIAL")
        self.assertEqual(self.waves(), [["F0", "F1"], ["F2", "F3", "F4", "F5", "F6"]])
        self.assertEqual([built for _, built in seen], [7] * 5 + [8])

    def test_the_one_that_fails_its_preview_goes_alone_and_the_rest_wait_for_it(self):
        self.schools(4)
        post = self.city.post

        def answer(path, q):
            if path == "/build/preview/place" and float(q["x"]) == 60 + 2 * 180:
                self.city.posts.append((path, q))
                return {"verdict": "pass", "warnings": [{"type": "NoRoadAccess"}]}
            return post(path, q)
        with patch.object(self.city, "post", answer):
            out = self.only()
        self.assertEqual((out["code"], out["op_id"], self.waves()), ("PREVIEW_WARNING", "F2", [["F0", "F1"]]))
        self.assertEqual([s["state"] for s in self.steps().values()], ["ok", "ok", "pending", "pending"])

    def test_a_lost_submission_is_looked_up_and_never_sent_twice(self):
        for lost, boot, code, built, sends in (("late", "boot-1", "PHASE_PARTIAL", 3, 1),  # 已受理，回音丢了：接着等
                                               ("never", "boot-1", "PHASE_PARTIAL", 3, 1),  # 桥确认没收到：改单件发一次
                                               ("never", "boot-2", "STEP_UNKNOWN", 0, 1)):  # 游戏重启过：只读回
            with self.subTest(lost=lost, boot=boot):
                self.setUp()
                self.schools(3)
                self.city.lost = lost
                submit = self.city.post

                def answer(path, q):
                    try:
                        return submit(path, q)
                    finally:
                        if path == self.FORMAL:
                            self.city.boot = boot
                with patch.object(self.city, "post", answer):
                    out = self.only()
                self.assertEqual((out["code"], len(self.city.buildings), len(self.waves())), (code, built, sends), out)
                self.assertEqual(len(self.city.formal()), built)
                if code == "STEP_UNKNOWN":
                    self.assertEqual({s["state"] for s in self.steps().values()}, {"unknown"})
                    self.assertEqual((self.only()["code"], self.city.formal(), len(self.waves())), (code, [], 1))

    def test_a_lost_first_preview_is_called_off_before_the_steps_go_one_by_one(self):
        """第一次提交就没有回音，还不知道桥的编号：先取消，免得它迟到开跑，挡住后面的单件。"""
        self.schools(3)
        post = self.city.post

        def answer(path, q):
            if path == "/build/preview/batch" and not self.city.cancelled:
                raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
            return post(path, q)
        with patch.object(self.city, "post", answer):
            out = self.only()
        self.assertEqual((out["code"], len(self.city.cancelled), self.city.batches, len(self.city.formal())), ("PHASE_PARTIAL", 1, [], 3), out)

    def test_a_dropped_report_is_settled_from_the_city_alone(self):
        self.schools(3)
        get = self.city.get
        with patch.object(self.city, "get", lambda path, q: (410, {"error": "BATCH_REPORT_DROPPED", "code": "BATCH_REPORT_DROPPED"})
                          if path == "/build/batch/status" and self.waves() else get(path, q)):
            out = self.only()
        self.assertEqual((out["code"], len(self.city.formal()), {s["state"] for s in self.steps().values()}), ("PHASE_PARTIAL", 3, {"ok"}))

    def test_an_interrupted_wave_is_called_off_before_the_lock_goes_and_settled_next_time(self):
        self.schools(4)
        get, reached = self.city.get, []

        def stop(path, q):
            if path == "/build/batch/status" and self.waves() and not reached:
                reached.append(q["job"])
                rows = self.city.jobs[q["job"]]["items"]  # 桥做完两件时被打断，后两件还没开始
                rows[2:] = [{"id": row["id"], "state": "not_started"} for row in rows[2:]]
                del self.city.buildings[2:]
                self.city.lag = 2
                raise KeyboardInterrupt
            return get(path, q)
        with patch.object(self.city, "get", stop), self.assertRaises(KeyboardInterrupt):
            self.only()
        self.assertEqual((self.city.cancelled, self.city.lag), (reached, 0))  # 取消过，而且等到它停稳
        self.assertEqual({s["state"] for s in self.steps().values()}, {"sent"})
        self.city.lag, again = 2, [True]

        def once_more(path, q):
            if path == "/build/batch/status" and again:
                raise KeyboardInterrupt(again.pop())
            return get(path, q)
        with patch.object(self.city, "get", once_more), self.assertRaises(KeyboardInterrupt):
            self.only()
        self.assertEqual((self.city.cancelled, self.city.lag), (reached * 2, 0))  # 续办查进度时又被打断，也先停稳
        self.assertEqual(self.only()["code"], "PHASE_PARTIAL")
        self.assertEqual((self.waves(), len(self.city.buildings)), ([["F0", "F1", "F2", "F3"], ["F2", "F3"]], 4))

    def test_a_moving_clock_stops_everything(self):
        self.schools(3)
        post = self.city.post

        def answer(path, q):
            if path == self.FORMAL:
                self.city.frame += 1
            return post(path, q)
        with patch.object(self.city, "post", answer):
            out = self.only()
        self.assertEqual((out["code"], self.city.formal(), {s["state"] for s in self.steps().values()}), ("SIM_ADVANCED", [], {"pending"}))

    def house(self, n: int, prefab: str = "EU_ResidentialLow01_L1_2x2", kind: str = "residential") -> dict:
        """第 n 座学校的地块上原有的一栋。"""
        spot = {"entity": {"index": 50 + n, "version": 1}, "prefab": prefab, "kind": kind, "position": xz(60 + n * 180, 60)}
        self.city.buildings.append(spot)
        return {**spot["entity"], "prefab": prefab, "position": spot["position"], "building": True}

    def doomed(self, n: int, item: dict) -> Mock:
        post = self.city.post

        def answer(path, q):
            if path.startswith("/build/") and path.endswith("/place") and float(q["x"]) == 60 + n * 180 and "preview" in path:
                self.city.posts.append((path, q))
                return {"verdict": "needs_approval", "zoning": {"occupiedCells": 0}, "willDemolish": {"count": 1, "items": [item]},
                        "demolition": {"target": [], "collateral": [item], "collateralCount": 1}}
            return post(path, q)
        return patch.object(self.city, "post", answer)

    def test_a_grown_house_in_the_way_goes_with_its_list_and_is_booked_once(self):
        self.schools(3)
        with self.doomed(1, self.house(1)):
            out = self.only()
        self.assertEqual((out["code"], self.waves()), ("PHASE_PARTIAL", [["F0", "F1", "F2"]]), out)
        item = self.city.batches[1][1]["items"][1]
        self.assertEqual((item["params"]["allowDemolish"], item["demolish"]), ("true", [{"index": 51, "version": 1}]))
        self.assertTrue(all("demolish" not in other for other in self.city.batches[1][1]["items"][::2]))
        self.assertEqual([(r["op"], r["kind"], "job" in r) for r in self.order()["removed"]], [("F1", "growable", False)])

    def test_a_changed_demolition_list_goes_back_to_a_single_preview(self):
        self.schools(3)
        doom = [(409, {"error": "demolish_changed", "applied": False})]
        self.city.doom = lambda route, params: doom.pop() if doom and params["x"] == "240.0" else None
        with self.doomed(1, self.house(1)):
            out = self.only()
        self.assertEqual((out["code"], self.waves(), [s["attempts"] for s in self.steps().values()]), ("PHASE_PARTIAL", [["F0", "F1", "F2"]], [1, 1, 1]), out)
        self.assertEqual([r["op"] for r in self.order()["removed"]], ["F1"])

    def test_a_demolition_that_must_be_put_back_is_never_part_of_a_wave(self):
        self.schools(4)
        with self.doomed(2, self.house(2, "FireHouse01", "service")):
            self.city.build = lambda path, q, build=self.city.build: (self.city.buildings.pop(0) if q["x"] == "420.0" else None, build(path, q))[1]
            out = self.only()
        self.assertEqual((out["code"], out["op_id"], self.waves(), self.steps()["F3"]["state"]), ("RESTORE_PENDING", "F2", [["F0", "F1"]], "pending"), out)
        self.assertEqual([r["op"] for r in self.order()["restore"]], ["F2"])

    def test_junctions_share_a_wave_only_when_no_road_runs_between_them(self):
        """两处之间多一个节点，就不共用路段；同一处的控制方式和禁转分两步，仍各走单件。"""
        self.city = WaveLaneCity()
        nodes = {"N1": (-600, 0), "C": (0, 0), "M": (240, 0), "E": (480, 0), "U": (0, 300), "D": (0, -300), "EU": (480, 300), "ED": (480, -300)}
        plan = self.small_plan(junctions=[{"id": i, "phase": 1, "at": at, "mode": "stop", "approaches": [{"bearing": turn, "ban": ["left"]}]}
                                          for i, at, turn in (("J", [0, 0], 270), ("K", [480, 0], 0))])
        plan["nodes"] = [{"id": i, "x": x, "z": z, **({"gateway": "Road"} if i == "N1" else {})} for i, (x, z) in nodes.items()]
        plan["links"] = [{"id": i, "phase": 1, "net": "road", "prefab": "Large Road", "from": a, "to": b} for i, a, b in (
            ("LW", "N1", "C"), ("LE", "C", "M"), ("ME", "M", "E"), ("LU", "C", "U"), ("LD", "C", "D"), ("EA", "E", "EU"), ("EB", "E", "ED"))]
        self.start(plan)
        out = self.run_order()
        self.assertEqual((out["code"], self.waves()), ("PHASE_DONE", [["J#2", "K"]]), out)
        self.assertTrue(self.verify()["complete"])


class ChangeCity(FakeCity):
    """再加上税率、预算、收费、政策、地块、线路和行政区的现状与写接口。"""

    def __init__(self) -> None:
        super().__init__()
        self.taxes = dict.fromkeys(("Residential", "Commercial", "Industrial", "Office"), 10)
        self.resources, self.budgets, self.fees = {"Grain": 10}, {"Electricity": 100}, {"Electricity": 0.2}
        self.policies = {"Recycling": [False, 0.0, False], "Taxi Starting Fee": [True, 10.0, True]}
        self.tiles, self.money, self.serial = copy.deepcopy(snapshot()["map_tiles"]["tiles"]), 1000, 0

    def add_line(self, name: str, stops: list, kind: str = "bus") -> None:
        self.serial += 1
        slider = {"min": 0, "max": 50}
        self.lines.append({
            "entity": {"index": 500 + self.serial, "version": 1}, "name": name, "type": kind, "schedule": "DayAndNight", "vehicles": 2,
            "stopList": [{"isStop": True, "position": xz(*p)} for p in stops],
            "policies": [{"name": pe.TICKET_POLICY, "active": False, "adjustment": 0.0, "slider": slider},
                         {"name": pe.COUNT_POLICY, "active": False, "adjustment": 0.0, "slider": slider},
                         {"name": "Day Route", "active": False, "adjustment": 0.0, "slider": None},
                         {"name": "Night Route", "active": False, "adjustment": 0.0, "slider": None}],
            "models": []})

    def add_district(self, name: str, corners: list) -> None:
        self.serial += 1
        self.districts.append({"entity": {"index": 700 + self.serial, "version": 1}, "name": name,
                               "nodes": [xz(*p) for p in corners], "policies": []})

    def snapshot(self, revision: int) -> dict:
        data = super().snapshot(revision)
        data.update(
            taxes={"allowedRange": {"min": -10, "max": 30}, "taxRates": {k: {"rate": v} for k, v in self.taxes.items()}},
            production={"resources": [{"resource": k} for k in self.resources]},
            service_budgets={"services": [{"name": k, "budgetPercent": v} for k, v in self.budgets.items()]},
            fees={"fees": {k: {"fee": v} for k, v in self.fees.items()}},
            policies={"policies": [{"name": k, "active": a, "adjustment": v, "hasSlider": s, "locked": False}
                                   for k, (a, v, s) in self.policies.items()]},
            transit_lines={"lines": [{"name": line["name"], "type": line["type"]} for line in self.lines]},
            districts={"count": len(self.districts), "districts": []},
            map_tiles={"totalMatches": len(self.tiles), "returned": len(self.tiles), "tiles": copy.deepcopy(self.tiles)})
        return data

    def line_of(self, q: dict) -> dict:
        return next(line for line in self.lines if str(line["entity"]["index"]) == q["index"])

    def district_of(self, q: dict) -> dict:
        ref = q["district"].split(":")[0] if "district" in q else q["index"]
        return next(d for d in self.districts if str(d["entity"]["index"]) == ref)

    def get(self, path: str, q: dict):
        data = self.snapshot(1) if path in ("/city/taxes", "/city/service-budgets", "/city/fees", "/city/policies") else None
        if data:
            return data[path.removeprefix("/city/").replace("-", "_")]
        if path == "/city/tiles/list":
            return {"money": self.money, "permitsRemaining": 5, "totalMatches": len(self.tiles), "tiles": copy.deepcopy(self.tiles)}
        if path == "/transit/lines":
            return {"lines": copy.deepcopy([line for line in self.lines
                                            if q.get("query", "") in line["name"] and line["type"] == q["type"]])}
        if path == "/transit/lines/policies":
            return {"policies": copy.deepcopy(self.line_of(q)["policies"])}
        if path == "/transit/lines/vehicles":
            return {"selected": copy.deepcopy(self.line_of(q)["models"]),
                    "candidates": [{"name": "Bus01", "role": "vehicle", "locked": False}]}
        if path == "/districts/detail":
            d = self.district_of(q)
            return {"name": d.get("name", ""), "nodes": d["nodes"], "activePolicies": [], "prefab": "District Area"}
        return super().get(path, q)

    def post(self, path: str, q: dict):
        if path == "/city/taxes/resource" and "rate" not in q:  # 不带 rate 的 POST 只读
            return {"resource": q["resource"], "rate": self.resources[q["resource"]]}
        return super().post(path, q)

    def build(self, path: str, q: dict):
        if path == "/city/taxes/set":
            self.taxes[q["area"]] = int(q["rate"])
        elif path == "/city/taxes/resource":
            self.resources[q["resource"]] = int(q["rate"])
        elif path == "/city/service-budgets/set":
            self.budgets[q["service"]] = int(q["percentage"])
        elif path == "/city/fees/set":
            self.fees[q["resource"]] = float(q["fee"])
        elif path == "/city/policies/set":
            self.policies[q["name"]][:2] = q["active"] == "true", float(q.get("adjustment", 0))
        elif path == "/city/tiles/buy":
            for x, z in (map(float, p.split(",")) for p in q["tiles"].split(";")):
                city_plan.tile_at(self.tiles, (x, z))["owned"] = True
        elif path == "/transit/lines/create":
            self.add_line(q["name"], [tuple(map(float, p.split(","))) for p in q["stops"].split(";")], q["type"])
        elif path == "/transit/lines/delete":
            self.lines.remove(self.line_of(q))
        elif path == "/transit/lines/policies/set":
            line = self.line_of(q)
            next(p for p in line["policies"] if p["name"] == q["name"]).update(
                active=q["active"] == "true", adjustment=float(q["adjustment"]))
            on = {p["name"] for p in line["policies"] if p["active"]}
            line["schedule"] = "Day" if "Day Route" in on else "Night" if "Night Route" in on else "DayAndNight"
        elif path == "/transit/lines/vehicles/set":
            self.line_of(q)["models"] = [{"primary": q["primary"], "secondary": q.get("secondary")}]
        elif path == "/build/district/rename":
            self.district_of(q)["name"] = q["name"]
        elif path == "/build/district/reshape":
            self.district_of(q)["nodes"] = [xz(*map(float, p.split(","))) for p in q["points"].split(";")]
        elif path == "/build/district/delete":
            self.districts.remove(self.district_of(q))
        else:
            return super().build(path, q)
        return {"done": True}


def setting(item: str, kind: str, key: str, value, phase: int = 1, **extra) -> dict:
    return {"id": item, "phase": phase, "kind": kind, "key": key, "value": value, "reason": "测试", **extra}


class ChangeTests(ExecutorCase):
    """买地、删除、改行政区和建成后设置。"""

    BUS_STOPS = [{"id": f"B{i}", "phase": 1, "service": "bus", "place": "stop", "link": "L1", "side": "right", "t": 0.3 * i}
                 for i in (1, 2)]
    TARGET = [(-300, 300), (-100, 300), (-100, 500), (-300, 500)]

    def setUp(self) -> None:
        super().setUp()
        self.city = ChangeCity()
        self.metrics = self.dir / "timeseries.jsonl"
        patcher = patch.object(pe.record_metrics, "DEMO", self.metrics)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plan(self, **changes) -> dict:
        plan = self.small_plan(**changes)
        plan["phases"][1].update(growth_window_hours=0)
        return plan

    def sent(self, *paths: str) -> list:
        return [q for path, q in self.city.formal() if path in paths]

    def finish(self, **options) -> dict:
        result = self.run_order(without_preview=BASIS, **options)
        if result["code"] != "CHECKPOINT":
            return result
        self.next_revision()
        return self.run_order(without_preview=BASIS, **options)

    def results(self, phase: int = 1) -> dict:
        return {step["op_id"]: step["result"] for step in self.order(phase)["steps"]}

    SETTINGS = [setting("S-grain", "resource_tax", "Grain", 4), setting("S-tax", "tax", "Industrial", 12),
                setting("S-budget", "budget", "Electricity", 120), setting("S-fee", "fee", "Electricity", 0.3),
                setting("S-policy", "policy", "Recycling", True), setting("S-same", "tax", "Office", 10)]

    def test_settings_read_before_send_and_need_preview_waiver(self):
        self.start(self.plan(settings=self.SETTINGS))
        blocked = self.run_order()
        self.assertEqual(blocked["code"], "PREVIEW_UNAVAILABLE")
        self.assertEqual(self.city.taxes["Industrial"], 10)
        result = self.run_order(without_preview=BASIS)
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual((self.city.taxes["Industrial"], self.city.resources["Grain"], self.city.budgets["Electricity"],
                          self.city.fees["Electricity"], self.city.policies["Recycling"][0]), (12, 4, 120, 0.3, True))
        self.assertEqual(self.sent("/city/taxes/set"), [{"area": "Industrial", "rate": "12"}])  # Office 已是 10，不发
        paths = [path for path, _ in self.city.formal()]
        self.assertLess(paths.index("/city/taxes/set"), paths.index("/city/taxes/resource"))
        self.assertEqual((self.results()["S-tax"]["before"], self.results()["S-same"]["before"]), (10, 10))
        self.assertEqual(sorted(result["interventions"]), [
            "tax_fare:fee Electricity 0.2→0.3", "tax_fare:resource_tax Grain 10→4", "tax_fare:tax Industrial 10→12"])

    def test_lost_receipt_requires_a_positive_readback_without_resending(self):
        for applied in (True, False):
            with self.subTest(applied=applied):
                self.setUp()
                self.start(self.plan(settings=[setting("S", "tax", "Office", 7)]))
                self.run_order()  # 路照常修完，设置停在免预演上
                self.city.next = [timeout(applied)]
                self.city.posts.clear()
                result = self.run_order(without_preview=BASIS)
                self.assertEqual(result["code"], "PHASE_DONE" if applied else "STEP_UNKNOWN", result)
                self.assertEqual(len(self.sent("/city/taxes/set")), 1)
                self.assertEqual(self.city.taxes["Office"], 7 if applied else 10)

    def test_later_phase_value_supersedes_earlier_one(self):
        self.write_plan(self.plan(settings=[setting("S1", "tax", "Office", 12), setting("S2", "tax", "Office", 9, phase=2)]))
        for phase in (1, 2):
            self.compile(phase)
            self.assertEqual(self.run_order(phase, without_preview=BASIS)["code"], "PHASE_DONE")
        report = self.verify(1)
        self.assertTrue(report["complete"], report)
        self.next_revision()
        self.city.posts.clear()
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual((self.sent("/city/taxes/set"), self.city.taxes["Office"]), ([], 9))
        self.city.taxes["Office"] = 12  # 现场又回到早期的值：按最后应生效的 9 判偏离
        self.assertIn("S1", self.verify(1)["missing"])

    def test_cooling_tax_is_skipped_and_the_rest_goes_on(self):
        self.metrics.write_text(json.dumps({"t": "2027-01-01", "save_id": "sample-plan-save", "synthetic": True,
                                            "interventions": [{"type": "tax_fare", "name": "住宅税", "t": "2027-01-01"}]}),
                                encoding="utf-8")
        self.city.game_time = "2027-01-02 12:00"  # 游戏一年 12 天，一天就是面板上的一个月
        self.start(self.plan(settings=[setting("S-tax", "tax", "Office", 7), setting("S-budget", "budget", "Electricity", 120)]))
        result = self.run_order(without_preview=BASIS)
        self.assertEqual((result["code"], result["blocked"]), ("PHASE_DONE", {"S-tax": "IN_COOLDOWN"}), result)
        self.assertEqual((self.city.taxes["Office"], self.city.budgets["Electricity"]), (10, 120))
        self.city.game_time = "2027-01-03 12:00"  # 过了两个月
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(self.city.taxes["Office"], 7)

    def test_cooling_goes_by_simulated_frames(self):
        """有帧号就按帧：日期跨了年、模拟没走的仍在冷却；日期没变、已跑满两个月的放行。"""
        for started, ran, cooling in (("2025-01", 0, True), ("2027-01", 2 * pe.forecast_trends.FRAMES_PER_MONTH, False)):
            with self.subTest(started=started):
                self.setUp()
                self.city.game_time = "2027-01-01 12:00"
                event = {"type": "tax_fare", "name": "住宅税", "t": started, "frame": self.city.frame - ran}
                self.metrics.write_text(json.dumps({"t": started, "save_id": "sample-plan-save", "synthetic": True,
                                                    "frame": event["frame"], "interventions": [event]}), encoding="utf-8")
                self.start(self.plan(settings=[setting("S-tax", "tax", "Office", 7)]))
                result = self.run_order(without_preview=BASIS)
                self.assertEqual(result.get("blocked"), {"S-tax": "IN_COOLDOWN"} if cooling else None, result)
                self.assertEqual(self.city.taxes["Office"], 10 if cooling else 7)

    def test_removal_records_the_line_before_deleting_it(self):
        self.city.add_line("旧线", [(-500, 0), (-200, 0)])
        self.start(self.plan(removals=[{"id": "R", "phase": 1, "kind": "line", "type": "bus", "name": "旧线"}]))
        self.city.next = [lambda build: (self.assertEqual(
            self.results()["R"]["removed"]["stops"], [[-500.0, 0.0], [-200.0, 0.0]]), build())[1]]
        result = self.run_order(without_preview=BASIS)
        self.assertEqual(result["code"], "PHASE_DONE", result)
        self.assertEqual((self.city.lines, result["interventions"]), ([], ["transit_grade:删除 bus 线 旧线"]))

    def test_removal_never_guesses(self):
        for count, code in ((0, "REMOVAL_TARGET_NOT_FOUND"), (2, "AMBIGUOUS_TARGET")):
            with self.subTest(count=count):
                self.setUp()
                self.city.add_line("旧线", [(-500, 0), (-200, 0)])
                self.start(self.plan(removals=[{"id": "R", "phase": 1, "kind": "line", "type": "bus", "name": "旧线"}]))
                self.city.lines = []
                for i in range(count):
                    self.city.add_line("旧线", [(-500, i), (-200, i)])
                result = self.run_order(without_preview=BASIS)
                self.assertEqual((result["code"], len(self.city.lines)), (code, count), result)
                self.assertEqual(self.sent("/transit/lines/delete"), [])

    def test_replacing_a_line_and_setting_it_up(self):
        self.city.add_line("M1", [(-500, 0), (-200, 0)])
        line = {"id": "T", "phase": 1, "type": "bus", "name": "M1", "stops": ["B1", "B2"], "fare": 5, "schedule": "night",
                "vehicle": "Bus01", "vehicle_adjustment": 20}
        self.start(self.plan(facilities=self.BUS_STOPS, transit=[line],
                             removals=[{"id": "R", "phase": 1, "kind": "line", "type": "bus", "name": "M1"}]))
        result = self.finish()
        self.assertEqual(result["code"], "PHASE_DONE", result)
        [new] = self.city.lines
        self.assertNotEqual(new["stopList"][0]["position"], xz(-500, 0))
        self.assertEqual((new["schedule"], new["models"][0]["primary"], [p["adjustment"] for p in new["policies"][:2]]),
                         ("Night", "Bus01", [5.0, 20.0]))
        self.next_revision()
        self.city.posts.clear()
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")
        self.assertEqual(self.city.formal(), [])  # 续办不删新线、不重发设置
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_line_setting_outside_the_slider(self):
        line = {"id": "T", "phase": 1, "type": "bus", "stops": ["B1", "B2"], "fare": 500}
        self.start(self.plan(facilities=self.BUS_STOPS, transit=[line]))
        self.assertEqual(self.finish()["code"], "SETTING_OUT_OF_RANGE")
        self.assertEqual(self.sent("/transit/lines/policies/set"), [])

    def test_district_rename_reshape_and_delete(self):
        self.city.add_district("老城", [(-600, 300), (-400, 300), (-400, 500), (-600, 500)])
        self.city.add_district("港区", [(100, 300), (300, 300), (300, 500), (100, 500)])
        self.start(self.plan(
            districts=[{"id": "D", "phase": 1, "existing": "老城", "rename": "古城", "polygon": [list(p) for p in self.TARGET]}],
            removals=[{"id": "R", "phase": 1, "kind": "district", "name": "港区"}]))
        result = self.finish()
        self.assertEqual(result["code"], "PHASE_DONE", result)
        [left] = self.city.districts
        self.assertEqual((left["name"], sorted((n["x"], n["z"]) for n in left["nodes"])),
                         ("古城", sorted((float(x), float(z)) for x, z in self.TARGET)))
        self.assertEqual(self.results()["R"]["removed"]["name"], "港区")
        self.assertTrue(self.verify()["complete"], self.verify())

    def test_tiles_are_bought_first_and_an_unclassified_conflict_stops_without_resending(self):
        tiles = [{"id": "M", "phase": 1, "tiles": [[0, -2000]]}]
        self.start(self.plan(tiles=tiles, settings=[setting("S", "tax", "Office", 7)]))
        self.city.next = [lambda build: (409, {"error": "purchase refused by the game: not enough money"})]
        result = self.run_order(without_preview=BASIS)
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertIn("not enough money", result["reason"]["response"]["body"]["error"])
        self.assertEqual((self.city.taxes["Office"], len(self.city.formal())), (10, 1))  # 买不成就停，后面的不做
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "STEP_UNKNOWN")
        self.assertEqual([path for path, _ in self.city.formal()], ["/city/tiles/buy"])
        self.assertFalse(city_plan.tile_at(self.city.tiles, (0, -2000))["owned"])


    REMOVE_OLD = [{"id": "R", "phase": 1, "kind": "line", "type": "bus", "name": "旧线"}]

    def test_an_unsent_or_refused_removal_is_not_taken_as_deleted(self):
        refusal = [lambda build: (422, {"error": "refused"})]
        for label, first, reply in (("没发出", {}, []), ("被拒绝", {"without_preview": BASIS}, refusal)):
            for renamed, code in ((False, "PHASE_DONE"), (True, "REMOVAL_TARGET_NOT_FOUND")):
                with self.subTest(label=label, renamed=renamed):
                    self.setUp()
                    self.city.add_line("旧线", [(-500, 0), (-200, 0)])
                    self.start(self.plan(removals=self.REMOVE_OLD))
                    self.run_order()  # 路照常修完，删线停在免预演上
                    self.city.next = list(reply)
                    if first:
                        self.assertEqual(self.run_order(**first)["code"], "REQUEST_REFUSED")
                    self.assertNotIn("removed", self.results()["R"])
                    if renamed:
                        self.city.lines[0]["name"] = "改过名"
                        self.assertNotIn("R", self.verify()["built"])
                    else:
                        self.city.lines[0]["stopList"].append({"isStop": True, "position": xz(0, 0)})
                    result = self.run_order(without_preview=BASIS)
                    if first:
                        self.assertEqual((result["code"], result["sent"], len(self.city.lines)), ("STEP_FAILED", 0, 1), result)
                    else:
                        self.assertEqual((result["code"], len(self.city.lines)), (code, int(renamed)), result)

    def test_a_lost_removal_is_not_done_just_because_the_target_was_edited(self):
        square = [(100, 300), (300, 300), (300, 500), (100, 500)]
        cases = (("line", {"type": "bus", "name": "旧线"}, "/transit/lines/delete"),
                 ("district", {"name": "港区"}, "/build/district/delete"))
        for kind, named, path in cases:
            with self.subTest(kind=kind):
                self.setUp()
                if kind == "line":
                    self.city.add_line("旧线", [(-500, 0), (-200, 0)])
                else:
                    self.city.add_district("港区", square)
                self.start(self.plan(removals=[{"id": "R", "phase": 1, "kind": kind, **named}]))
                self.city.next = [killed(False)]  # 存了“已发出”，请求没送到
                with self.assertRaises(KeyboardInterrupt):
                    self.run_order(without_preview=BASIS)
                if kind == "line":
                    self.city.lines[0]["stopList"].append({"isStop": True, "position": xz(0, 0)})
                else:
                    self.city.districts[0]["nodes"][0] = xz(0, 300)
                result = self.run_order(without_preview=BASIS)
                left = self.city.lines if kind == "line" else self.city.districts
                self.assertEqual((result["code"], len(left), len(self.sent(path))), ("STEP_UNKNOWN", 1, 1), result)
                self.assertNotIn("R", self.verify()["built"])
                left.clear()  # 在游戏里手工删掉后续办
                self.assertEqual(self.run_order(without_preview=BASIS)["code"], "PHASE_DONE")

    def test_new_district_name_is_not_trusted_before_we_rename(self):
        corners = [(600, 600), (800, 600), (800, 800), (600, 800)]
        for polygon in (self.TARGET, None):
            with self.subTest(reshape=bool(polygon)):
                self.setUp()
                self.city.add_district("古城", corners)  # 同新名的无关区，existing 现场没有
                entry = {"id": "D", "phase": 1, "existing": "老城", "rename": "古城"}
                if polygon:
                    entry["polygon"] = [list(p) for p in polygon]
                self.start(self.plan(districts=[entry]))
                result = self.finish()
                self.assertEqual(result["code"], "DISTRICT_NOT_FOUND", result)
                self.assertEqual(self.sent("/build/district/reshape", "/build/district/rename"), [])
                self.assertEqual(self.city.districts[0]["nodes"], [xz(*p) for p in corners])
                self.assertNotIn("D", self.verify()["built"])

    def same_stops_line(self, name: str = "M1") -> dict:
        """现场放一条与方案条目站点一致的同名线，返回带票价和车辆滑块的 transit 条目。"""
        entry = {"id": "T", "phase": 1, "type": "bus", "name": name, "stops": ["B1", "B2"], "fare": 30, "vehicle_adjustment": 20}
        plan = self.plan(facilities=self.BUS_STOPS, transit=[entry])
        [stops] = [s["expect"]["stops"] for s in pe._plan_steps(plan, 1) if s["expect"]["kind"] == "transit_line"]
        self.city.add_line(name, stops)
        return plan

    def test_same_name_line_with_other_stops_is_not_touched(self):
        plan = self.same_stops_line()
        self.city.lines = []
        self.city.add_line("M1", [(-900, -900), (-700, -900)])
        self.start(plan)
        result = self.finish()
        self.assertEqual(result["code"], "LINE_AMBIGUOUS", result)
        self.assertEqual(self.sent("/transit/lines/policies/set", "/transit/lines/create"), [])

    def test_fare_on_an_existing_line_keeps_the_cooldown(self):
        self.city.game_time = "2027-01-02 12:00"  # 干预后一个月，还在冷却期
        self.metrics.write_text(json.dumps({"t": "2027-01-01", "save_id": "sample-plan-save", "synthetic": True,
                                            "interventions": [{"type": "tax_fare", "name": "住宅税", "t": "2027-01-01"}]}),
                                encoding="utf-8")
        self.start(self.same_stops_line())
        result = self.finish()
        self.assertEqual((result["code"], result["blocked"]), ("PHASE_DONE", {"T#fare": "IN_COOLDOWN"}), result)
        self.assertEqual([p["adjustment"] for p in self.city.lines[0]["policies"][:2]], [0.0, 20.0])
        self.assertEqual(result["interventions"], ["transit_grade:vehicle_adjustment bus 线 M1→20"])

    def test_a_new_line_is_set_up_despite_the_cooldown(self):
        self.city.game_time = "2027-01-02 12:00"  # 干预后一个月，还在冷却期
        self.metrics.write_text(json.dumps({"t": "2027-01-01", "save_id": "sample-plan-save", "synthetic": True,
                                            "interventions": [{"type": "tax_fare", "name": "住宅税", "t": "2027-01-01"}]}),
                                encoding="utf-8")
        line = {"id": "T", "phase": 1, "type": "bus", "stops": ["B1", "B2"], "fare": 5}
        self.start(self.plan(facilities=self.BUS_STOPS, transit=[line]))
        result = self.finish()
        self.assertEqual((result["code"], result.get("blocked"), result.get("interventions")), ("PHASE_DONE", None, None), result)

    def test_only_a_still_planned_later_step_of_this_save_supersedes(self):
        def other_save():
            later = self.dir / "work-orders" / "plan-a-p2.json"
            later.write_text(later.read_text(encoding="utf-8").replace('"sample-plan-save"', '"other-save"'), encoding="utf-8")

        def dropped():
            plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
            plan["settings"] = plan["settings"][:1]
            self.write_plan(plan)
            self.compile(1)

        def rolled_back():  # 读回第 2 期之前的档，帧号变小
            self.city.frame = 1000

        def restored():  # 经台账读档：游戏一直停着，帧号分不出先后，只有版本下限
            ledger = work_order_lock.ledger_path(self.lock_path)
            ledger.parent.mkdir(exist_ok=True)
            city = {"sample-plan-save|true": {"revision_floor": self.revision}}
            ledger.write_text(json.dumps({"cities": city, "slots": {}, "pending": None, "history": []}), encoding="utf-8")
            self.city.frame = 6000

        def restored_after_both():  # 回到第 2 期之后的档：它的值还在，仍算接管
            restored()
            self.city.taxes["Office"] = 9

        for spoil in (other_save, dropped, rolled_back, restored, restored_after_both):
            with self.subTest(spoil=spoil.__name__):
                self.setUp()
                self.write_plan(self.plan(settings=[setting("S1", "tax", "Office", 12), setting("S2", "tax", "Office", 9, phase=2)]))
                for phase in (1, 2):
                    self.city.frame = 1000 + 5000 * (phase - 1)
                    self.compile(phase)
                    self.assertEqual(self.run_order(phase, without_preview=BASIS)["code"], "PHASE_DONE")
                self.next_revision()
                self.city.taxes["Office"] = 10
                spoil()
                self.city.posts.clear()
                result = self.run_order(without_preview=BASIS)
                if spoil is rolled_back:
                    self.assertEqual((result["code"], result["sent"]), ("SAVE_ROLLED_BACK", 0), result)
                    self.assertEqual(self.sent("/city/taxes/set"), [])
                    continue
                self.assertEqual(self.sent("/city/taxes/set"),
                                 [] if spoil is restored_after_both else [{"area": "Office", "rate": "12"}])

    def test_before_is_read_again_until_something_is_sent(self):
        self.start(self.plan(settings=[setting("S", "tax", "Office", 7)]))
        self.run_order()
        self.city.taxes["Office"] = 20
        result = self.run_order(without_preview=BASIS)
        self.assertEqual((self.results()["S"]["before"], result["interventions"]), (20, ["tax_fare:tax Office 20→7"]), result)

    def test_valid_audit_does_not_block_approved_tiles_or_bypass_tax_scope(self):
        tiles = [{"id": "M", "phase": 1, "tiles": [[0, -2000]]}]
        for fields, bought in (({"build_scope": "LIFELINES_FIRST"}, True), ({"build_allowed": False}, True),
                               ({"coverage_complete": False}, False)):
            with self.subTest(fields=fields):
                self.setUp()
                self.start(self.plan(tiles=tiles, settings=[setting("S", "tax", "Office", 7)]))
                self.audit(**fields)
                result = self.run_order(without_preview=BASIS, keep_going=True)
                self.assertEqual(bool(self.sent("/city/tiles/buy")), bought, result)
                self.assertEqual(self.city.taxes["Office"], 10)


class WaveRoadCity(WaveBridge, RoadworkCity):
    pass


class WaveChangeCity(WaveBridge, ChangeCity):
    pass


class WaveDezoneCity(WaveBridge, DezoneCity):
    pass


class WaveKindTests(RoadworkCase):
    """整波接其余工序：改路、拆路、升级、线路、行政区和设置。"""

    FORMAL = WaveTests.FORMAL

    def side(self, n: int) -> dict:
        """第 n 条互不相连的支路。"""
        return {"prefab": "Small Road", "from": [1000, 600 + 200 * n], "to": [1200, 600 + 200 * n]}

    def roads(self, *works: dict, capable: bool = True, count: int = 4, **fields) -> None:
        self.city = WaveRoadCity()
        self.city.capabilities = ["roadUpgradeEdit", *(["buildBatchV1"] if capable else [])]
        for n in range(count):
            self.city.add_net("Small Road", [tuple(self.side(n)["from"]), tuple(self.side(n)["to"])])
        self.start(self.plan(*works, **fields))

    def waves(self) -> list[list[str]]:
        return [[item["id"] for item in body["items"]] for at, body in self.city.batches if at == self.FORMAL]

    def upgrade(self, item_id: str, segment: dict) -> dict:
        return {"id": item_id, "phase": 1, "upgrades": ["trees"], "side": "left", "segments": [segment]}

    def records(self) -> dict:
        return {s["op_id"]: (s["state"], s["attempts"], *(s["result"].get(key) for key in ("before", "removed", "intervention", "done", "sent_frame")))
                for s in self.order()["steps"]}

    def test_road_works_leave_the_same_city_and_records_as_one_by_one(self):
        """换型、拆除、升级一波做完；升级朝向反着画的现状路，side 照现场换左右。"""
        seen = []
        for capable in (False, True):
            self.setUp()
            self.roads(self.work("replace", self.side(0), prefab="Medium Road"), self.work("demolish", self.side(1), "RW2"),
                       upgrades=[self.upgrade("UP1", self.side(2)), self.upgrade("UP2", SIDE_SEG)], capable=capable)
            out = self.run_order()
            seen.append((out["code"], out["sent"], self.city.formal(), [(n["prefab"], n["road"]) for n in self.city.nets], self.city.upgrades,
                         self.order().get("removed"), self.records()))
        self.assertEqual(self.waves(), [["RW1", "RW2", "UP1", "UP2"]])
        self.assertEqual(*seen)
        self.assertEqual([item["params"].get("side") for item in self.city.batches[1][1]["items"]], [None, None, "left", "right"])

    def test_roads_that_share_a_node_or_need_several_sends_stay_out_of_the_wave(self):
        self.roads(self.work("replace", self.side(0), prefab="Medium Road"), self.work("replace", self.side(1), "RW2", prefab="Medium Road"),
                   upgrades=[self.upgrade("UP1", TRUNK_SEG), self.upgrade("UP2", SIDE_SEG)])
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual(self.waves(), [["RW1", "RW2", "UP1"]])  # 两条升级在 (-600, 200) 共用节点
        self.setUp()
        self.roads(self.work("replace", self.side(0), prefab=ONEWAY), self.work("replace", TOP_SEG, "RW2", prefab=ONEWAY),
                   self.work("replace", self.side(1), "RW3", prefab=ONEWAY))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.waves(), len(self.sent("/build/road/replace"))), ([], 4))  # RW2 两段朝向相反，要发两次

    def test_a_plot_beside_a_road_being_rebuilt_waits_for_the_road(self):
        for z, waves in ((560, []), (850, [["F", "RW1"]])):  # 风机在那条路边上，或离得远
            with self.subTest(z=z):
                self.setUp()
                self.roads(self.work("replace", self.side(0), prefab="Medium Road"), count=1, facilities=[
                    {"id": "F", "phase": 1, "service": "electricity", "prefab": "WindTurbine01", "place": "free", "x": 1100, "z": z, "rotation": 0}])
                self.assertEqual(self.run_order()["code"], "PHASE_DONE")
                self.assertEqual(self.waves(), waves)

    def test_a_road_the_bridge_no_longer_knows_is_looked_up_again_alone(self):
        """同波前一件让实体号变了：桥说没有这一段、什么都没动，改单件重新认路，不算失败。"""
        self.roads(*(self.work("replace", self.side(n), f"RW{n}", prefab="Medium Road") for n in range(3)))
        gone = [(404, {"error": "segment #1 ('7:1') is not an existing road segment"})]
        self.city.doom = lambda route, params: gone.pop() if gone and params["roads"] == "7:1" else None
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.waves(), [s["attempts"] for s in self.order()["steps"]]), ([["RW0", "RW1", "RW2"]], [1, 1, 1]))

    def test_settings_lines_and_districts_match_one_by_one(self):
        seen = []
        for capable in (False, True):
            self.setUp()
            self.city = WaveChangeCity()
            self.city.capabilities = ["buildBatchV1"] if capable else []
            for name in ("旧线", "二线"):
                self.city.add_line(name, [(-500, 0), (-200, 0)])
            self.city.add_district("老城", [(-600, 300), (-400, 300), (-400, 500), (-600, 500)])
            metrics = patch.object(pe.record_metrics, "DEMO", self.dir / "timeseries.jsonl")
            metrics.start()
            self.addCleanup(metrics.stop)
            self.start(self.small_plan(
                districts=[{"id": f"D{n}", "phase": 1, "polygon": [[x, 300], [x + 100, 300], [x + 100, 400], [x, 400]]} for n, x in enumerate((-200, 0))],
                removals=[{"id": f"X{n}", "phase": 1, "kind": "line", "type": "bus", "name": name} for n, name in enumerate(("旧线", "二线"))]
                + [{"id": "X2", "phase": 1, "kind": "district", "name": "老城"}], settings=ChangeTests.SETTINGS))
            out = self.run_order(without_preview=BASIS)
            self.next_revision()
            last = self.run_order(without_preview=BASIS) if out["code"] == "CHECKPOINT" else out
            seen.append((last["code"], out.get("interventions"), last.get("interventions"), self.city.formal(), self.city.lines, self.city.taxes, self.records()))
        self.assertEqual(self.waves(), [["X0", "X1", "X2"], ["D0", "D1", "S-tax"], ["S-grain", "S-budget", "S-fee", "S-policy"]])  # 资源税不和工业税同波
        self.assertEqual(*seen)

    def test_listed_houses_in_a_dezone_go_together_each_with_its_own_list(self):
        self.city = WaveDezoneCity()
        self.city.buildings.append({**self.city.buildings[0], "entity": {"index": 951, "version": 1}, "position": xz(96, 40)})
        self.start(self.small_plan(dezones=[{"id": "DZ", "phase": 1, "rect": [0, 0, 160, 96], "from": ["EU Residential Low"],
                                             "demolish": [{"prefab": HOME_PREFAB, "at": [x, 40]} for x in (32, 96)]}]))
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual((self.waves(), self.city.buildings, len(self.order()["removed"])), ([["DZ#1", "DZ#2"]], [], 2))
        self.assertEqual([(item["params"]["allowDemolish"], item["demolish"]) for item in self.city.batches[1][1]["items"]],
                         [("true", [{"index": index, "version": 1}]) for index in (950, 951)])

    def test_a_first_batch_without_previews_that_never_arrived_is_sent_again(self):
        """整波都没有预演、又是本次头一批：提交没有回音时查得出桥没收到，退回重做，不记成结果未定。"""
        for lost in ("never", "late"):
            with self.subTest(lost):
                self.setUp()
                self.city = WaveChangeCity()
                for name in ("旧线", "二线"):
                    self.city.add_line(name, [(-500, 0), (-200, 0)])
                self.start(self.small_plan(nodes=[], links=[], removals=[
                    {"id": f"X{n}", "phase": 1, "kind": "line", "type": "bus", "name": name} for n, name in enumerate(("旧线", "二线"))]))
                self.city.lost = lost
                self.assertEqual((self.run_order(without_preview=BASIS)["code"], len(self.city.lines)), ("PHASE_DONE", 0))
                self.assertEqual(sum(path.endswith("/delete") for path, _ in self.city.formal()), 2)

    def test_the_first_lopsided_road_goes_alone_to_check_its_direction(self):
        """两向车道数不同的路型先单独做一条，多出的车道朝错了就停，不会整波一起错。"""
        prefab = "Medium Road Asymmetric"
        for forward, backward, code, sent in ((3, 2, "PHASE_DONE", 3), (2, 3, "WIDEN_DIRECTION", 1)):
            with self.subTest(code):
                self.setUp()
                self.roads(*(self.work("replace", self.side(n), f"RW{n}", prefab=prefab) for n in range(3)))
                self.city.facts = {"roadTypes": {"types": [{"prefab": prefab, "carLanesForward": forward, "carLanesBackward": backward}]}}
                self.assertEqual((self.run_order()["code"], len(self.sent("/build/road/replace"))), (code, sent))
                self.assertEqual(self.waves(), [["RW1", "RW2"]] if sent == 3 else [])

    def test_an_upgrade_without_effect_is_skipped_alone_in_a_continuous_run(self):
        """正式升级回“做不出效果”、现场也没生效：和逐件一样只跳过这一条，后面的照做。"""
        seen = []
        for capable in (False, True):
            self.setUp()
            self.roads(upgrades=[self.upgrade(f"UP{n}", self.side(n)) for n in range(4)], capable=capable)
            formal = []

            def ineffective(q, stage):
                if stage == "preview" or formal.append(q) or len(formal) != 2:
                    return []
                self.city.upgrades.pop(int(q["index"]))  # 现场确认没生效
                return ["trees"]

            self.city.ineffective = ineffective
            out = self.run_order(keep_going=True)
            seen.append((out["code"], out.get("blocked"), {s["op_id"]: s["state"] for s in self.order()["steps"]}))
        self.assertEqual(*seen)
        self.assertEqual(seen[1][1], {"UP1": "UPGRADE_NOT_EFFECTIVE"})

    def test_changes_still_need_the_waiver_for_having_no_preview(self):
        self.city = WaveChangeCity()
        self.start(self.small_plan(nodes=[], links=[], settings=[setting("S1", "budget", "Electricity", 120), setting("S2", "fee", "Electricity", 0.3)]))
        self.assertEqual((self.run_order()["code"], self.city.formal(), self.waves()), ("PREVIEW_UNAVAILABLE", [], []))


class TerrainCity(WaveBridge, FakeCity):
    """地面平在 100 m；每刷一轮，刷点框里的地面往目标走 pull 这么多。"""

    def __init__(self) -> None:
        super().__init__()
        self.enabled, self.pull, self.rounds, self.levels = True, 0.8, 0, {}
        self.reply = None  # 正式刷地时桥另给的应答

    def ground_at(self, x: float, z: float) -> float:
        return self.levels.get((round(x, 1), round(z, 1)), 100.0)

    def get(self, path: str, q: dict):
        if path == "/ping":
            return {"ok": True, "capabilities": self.capabilities, "terraformEnabled": self.enabled}
        if path == "/city/terrain":
            self.window = tuple(float(q[key]) for key in ("x0", "z0", "x1", "z1")), int(q["resolution"])
            (x0, z0, x1, z1), n = self.window
            cell = (x1 - x0) / n
            return {"resolution": n, "cellSize": cell, "waterDepths": [0] * n * n,
                    "heights": [round(self.ground_at(x0 + (c + 0.5) * cell, z0 + (r + 0.5) * cell), 2) for r in range(n) for c in range(n)]}
        return super().get(path, q)

    def brush(self, body: dict, preview: bool):
        if not self.enabled:
            return 403, {"error": "terrain endpoint disabled"}
        if preview:
            return {"status": "dry_run", "applied": False}
        if self.reply:
            return self.reply
        self.rounds += 1
        (x0, z0, x1, z1), n = self.window
        cell = (x1 - x0) / n
        for r in range(n):
            for c in range(n):
                x, z = x0 + (c + 0.5) * cell, z0 + (r + 0.5) * cell
                gap, target = min((math.dist((x, z), (px, pz)), y) for px, pz, y in body["points"])
                if gap <= body["size"] / 2:
                    self.levels[round(x, 1), round(z, 1)] = (1 - self.pull) * self.ground_at(x, z) + self.pull * target
        return {"status": "applied", "applied": True}


class TerrainTests(ExecutorCase):
    """地形整平：没有原生预演、不能撤销，要按编号批准；刷一轮读回一次，结果不明不重发。"""

    def site(self, approved: bool = True, **fields) -> None:
        self.city = TerrainCity()
        plan = self.small_plan(terrains=[{"id": "T", "phase": 1, "rect": [0, 200, 80, 280], "target": 104, **fields}])
        self.write_plan(plan)
        if approved:
            approval = city_plan.approve(plan, [1], "市长", "对话", t0=["T"])
            self.plan_path.with_name("plan-a.approval.json").write_text(json.dumps(approval), encoding="utf-8")
        self.compile()

    def step(self) -> dict:
        return self.order()["steps"][0]

    def sends(self) -> int:
        return sum(path == "/build/batch" for path, _ in self.city.batches)

    def test_it_is_brushed_until_every_cell_is_within_tolerance(self):
        for fields, pull, code, rounds in (({}, 0.8, "PHASE_DONE", 2), ({"target": None, "corners": [100, 104, 100]}, 1.0, "PHASE_DONE", 1),
                                           ({}, 0.1, "RETRY_LIMIT", 5)):
            with self.subTest(fields=fields, pull=pull):
                self.setUp()
                self.site(**({**fields, "brush": 8, "tolerance": 0.25} if "corners" in fields else fields))
                self.city.pull = pull
                out = self.run_order()
                self.assertEqual((out["code"], self.sends()), (code, rounds), out)
                done = code == "PHASE_DONE"
                self.assertEqual((self.step()["state"], self.step()["result"]["ground"]["off"] == 0, len(self.city.nets)),
                                 ("ok" if done else "failed", done, 2 if done else 0))
                self.assertEqual((out["terrain"]["T"]["native"], out["terrain"]["T"]["fill_m3"] > 0, out["terrain"]["T"]["affected"]),
                                 (False, True, [-4, 196, 84, 284] if "corners" in fields else [-16, 184, 96, 296]))

    def test_unnamed_or_unsupported_it_is_skipped_and_the_roads_go_on(self):
        for approved, enabled, batch, code in ((False, True, True, "MAYOR_HOLD"), (True, False, True, "BRIDGE_UNSUPPORTED"), (True, True, False, "BRIDGE_UNSUPPORTED")):
            with self.subTest(code, enabled=enabled):
                self.setUp()
                self.site(approved)
                self.city.enabled = enabled
                self.city.capabilities = ["buildBatchV1"] if batch else []
                out = self.run_order()
                self.assertEqual((out["code"], out["blocked"], self.city.batches, len(self.city.nets)), ("PHASE_DONE", {"T": code}, [], 2), out)

    def test_an_unclear_answer_is_read_back_and_never_brushed_again(self):
        self.site()
        self.city.reply = 409, {"status": "interrupted", "applied": None}
        for _ in range(2):
            self.assertEqual((self.run_order()["code"], self.step()["state"], self.sends()), ("STEP_UNKNOWN", "unknown", 1))

    def test_ground_changed_by_later_works_is_not_levelled_again(self):
        """框里后来盖满了楼、修了路，改了多少格都不重刷；读回整平前的旧档才重做。"""
        self.site()
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        for spot in self.city.levels:
            self.city.levels[spot] += 1.5
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.sends()), ("PHASE_DONE", 2))
        seen = self.verify()
        self.assertEqual((seen["missing"], seen["ground_changed"]), ([], ["T"]))
        self.city.levels.clear()  # 读回整平前存的基准档：停着存的，帧号不变，地面回到原样
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.sends()), ("PHASE_DONE", 4))
        self.city.levels.clear()
        self.city.frame -= 10  # 读回更早的旧档，那时地面还不一样
        self.city.levels[2.0, 202.0] = 99.0
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.sends()), ("PHASE_DONE", 6))

    def test_a_save_made_between_two_attempts_is_recognised(self):
        """第一次预演没做成、地面又变过才整平：读回整平前停着存的档，帧号不变，也要认得出。"""
        self.site()
        brush = self.city.brush
        self.city.brush = lambda body, preview: (409, {"error": "x"}) if preview else brush(body, preview)
        self.run_order()
        self.city.brush = brush
        self.city.levels[2.0, 202.0] = 99.0
        self.assertEqual((self.run_order()["code"], self.sends()), ("PHASE_DONE", 2))
        self.city.levels.clear()
        self.city.levels[2.0, 202.0] = 99.0
        self.next_revision()
        self.assertEqual((self.run_order()["code"], self.sends()), ("PHASE_DONE", 4))


class MayorHoldTests(NewBridgeCase):
    def record(self, **item) -> None:
        self.plan_path.with_name("plan-a.consultation.json").write_text(json.dumps({"entries": [{
            "agent": "industry-resources-agent", "phases": [1], "conditions": [{"text": "接路要市长定", "resolved": "x", **item}]}]},
            ensure_ascii=False), encoding="utf-8")

    def test_held_road_stays_out_of_the_batch_until_the_mayor_answers(self):
        plan = self.small_plan()
        plan["nodes"].append({"id": "N9", "x": 480, "z": 240})
        plan["links"].append({"id": "L3", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N9"})
        self.write_plan(plan)
        self.record(state="等答复", hold=["L3"])
        self.compile()
        done = self.run_order()
        self.assertEqual((done["code"], done["mayor_hold"]), ("PHASE_DONE", {"产业局：接路要市长定": ["L3#1"]}), done)
        self.assertEqual([[op.split("#")[0] for op in batch] for batch in self.batches()], [["L1", "L2"]])
        self.assertEqual({s["source"]: s["state"] for s in self.order()["steps"]}, {"L1": "ok", "L2": "ok", "L3": "pending"})
        self.record(state="已答复", quote="接上", date="2026-12-24", hold=["L3"], release=True)
        done = self.run_order()  # 同一张工单、同一份批准，原话补上就照发
        self.assertEqual((done["code"], done.get("mayor_hold"), done.get("blocked")), ("PHASE_DONE", None, None), done)
        self.assertEqual(done["states"], {"ok": len(self.order()["steps"])})

    def test_batch_sent_but_not_built_is_not_resent_once_held(self):
        plan = self.small_plan()
        plan["nodes"].append({"id": "N9", "x": 480, "z": 240})
        plan["links"].append({"id": "L3", "phase": 1, "net": "road", "prefab": "Small Road", "from": "N3", "to": "N9"})
        self.write_plan(plan)
        self.compile()
        stuck_once(self.city)
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.record(state="等答复", hold=["L3"])  # 结果未定之后才扣上
        self.city.busy = False
        done = self.run_order()
        self.assertEqual((done["code"], done["sent"]), ("STEP_UNKNOWN", 0), done)
        self.assertEqual({self.states()[f"L{i}#1"] for i in (1, 2, 3)}, {"unknown"})
        self.assertEqual([[op.split("#")[0] for op in batch] for batch in self.batches()], [["L1", "L2", "L3"]])


def stuck_once(city) -> None:
    """下一次正式请求：没建成、回执超时、工具一直忙，结果未定。"""
    def reply(build):
        city.busy = True
        return timeout(built=False)(build)

    city.next = [reply]


class MayorHoldSendTests(ExecutorCase):
    """临时扣留不改历史发送状态，确定建成才允许记完成。"""

    record = MayorHoldTests.record

    def held_after_unknown(self, hold: str) -> dict:
        stuck_once(self.city)
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.record(state="等答复", hold=[hold])
        self.city.busy = False
        return self.run_order()

    def states(self) -> dict:
        return {s["source"]: (s["state"], (s["result"].get("blocked") or {}).get("code")) for s in self.order()["steps"]}

    def test_single_road_not_resent_even_if_held_since_the_last_send(self):
        self.start()
        done = self.held_after_unknown("L1")
        self.assertEqual(len(self.city.formal()), 1)
        self.assertEqual(self.states()["L1"], ("unknown", None))
        self.assertEqual(self.states()["L2"], ("pending", None))
        self.assertEqual((done["code"], done["op_id"], done["sent"]), ("STEP_UNKNOWN", "L1#1", 0), done)

    def test_built_after_timeout_is_recorded_even_if_held(self):
        self.start()
        self.city.next = [timeout(built=True)]
        self.city.busy = True
        self.assertEqual(self.run_order()["code"], "STEP_UNKNOWN")
        self.record(state="等答复", hold=["L1"])
        self.city.busy = False
        done = self.run_order()
        self.assertEqual((done["code"], self.states()["L1"]), ("PHASE_DONE", ("ok", None)), done)

    def test_unknown_send_stops_without_retrying_or_advancing_to_other_holds(self):
        self.start()
        stuck_once(self.city)
        self.run_order()
        self.city.busy = False
        stuck_once(self.city)
        second = self.run_order()
        self.assertEqual((second["code"], second["sent"]), ("STEP_UNKNOWN", 0), second)
        self.record(state="等答复", hold=["L2"])
        self.record(state="等答复", hold=["L1"])
        self.city.busy = False
        done = self.run_order()
        self.assertEqual((self.states()["L1"], len(self.city.formal())), (("unknown", None), 1), done)

    def test_setting_sent_but_not_applied_is_not_resent_once_held(self):
        self.city = ChangeCity()
        patcher = patch.object(pe.record_metrics, "DEMO", self.dir / "timeseries.jsonl")
        patcher.start()
        self.addCleanup(patcher.stop)
        plan = self.small_plan(settings=[setting("S", "tax", "Office", 7)])
        plan["phases"][1].update(growth_window_hours=0)
        self.start(plan)
        stuck_once(self.city)
        stuck = self.city.next[0]
        self.city.next = [lambda build: build(), lambda build: build(), stuck]  # 两条路照建，税率这一发结果未定
        self.assertEqual(self.run_order(without_preview=BASIS)["code"], "STEP_UNKNOWN")
        sent = len(self.city.formal())
        self.assertEqual((self.states()["S"][0], self.city.taxes["Office"]), ("unknown", 10))
        self.record(state="等答复", hold=["S"])
        self.city.busy = False
        done = self.run_order(without_preview=BASIS)
        self.assertEqual((done["code"], done["op_id"], len(self.city.formal())), ("STEP_UNKNOWN", "S", sent), done)


if __name__ == "__main__":
    unittest.main()
