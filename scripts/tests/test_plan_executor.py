"""施工执行器的离线测试：假桥按路由表应答，不连游戏。覆盖放行判断、断点续办、超时判定和现场核对。"""
from __future__ import annotations

import copy
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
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
        self.drift = 0.0  # 岸边设施落点相对请求位置的偏移
        self.buildings: list[dict] = []
        self.stops: list[dict] = []
        self.lines: list[dict] = []
        self.districts: list[dict] = []
        self.cells = [[x, z, -1, 0] for x in range(4, 480, 8) for z in range(4, 480, 8)]
        self.zone_names: list[str] = []
        self.frame, self.speed, self.auto_pause, self.forced = 1000, 0, 0, None
        self.busy = False
        self.preview = {"verdict": "pass"}
        self.has_preview = True
        self.next: list = []  # 下一次正式请求的特殊应答：函数(建造动作) -> 应答
        self.posts: list[tuple[str, dict]] = []

    def formal(self) -> list[tuple[str, dict]]:
        return [(path, q) for path, q in self.posts if "/preview/" not in path]

    def add_net(self, prefab: str, points: list, **extra) -> None:
        (ax, az), (dx, dz) = points[0], points[-1]
        b, c = points[1:3] if len(points) == 4 else (points[0], points[-1])
        index = len(self.nets) + 1
        self.nets.append({"road": {"index": index, "version": 1}, "prefab": prefab, "startNode": 2 * index, "endNode": 2 * index + 1,
                          "start": xz(ax, az), "end": xz(dx, dz), "partOfBuilding": False,
                          "flowPercent": 0, "curve": [b[0], 100, b[1], c[0], 100, c[1]], **extra})

    def snapshot(self, revision: int) -> dict:
        data = snapshot()
        data["revision"], data["run_id"] = revision, f"snap-{revision}"
        for net in self.nets:
            data["road_graph"]["roads"].append({**{k: v for k, v in net.items() if k != "curve"}, "controls": net["curve"]})
        return data

    def snap(self, p: tuple, reach: float) -> tuple[tuple, bool]:
        """ResolveBuildEnd：先找最近的节点，再找最近的路段，都要严格小于吸附距离。"""
        everything = self.nets + self.native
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

    def segments(self, p: dict) -> int:
        """接在这一点上的路段数；从中间穿过的路会被切开，算两段。"""
        count = 0
        for n in self.nets + self.native:
            ends = [math.dist((n[end]["x"], n[end]["z"]), (p["x"], p["z"])) for end in ("start", "end")]
            whole = math.dist((n["start"]["x"], n["start"]["z"]), (n["end"]["x"], n["end"]["z"]))
            count += 1 if min(ends) < 0.5 else 2 if sum(ends) < whole + 0.01 else 0
        return count

    # -- 传输层

    def __call__(self, *, method: str, url: str, **_) -> dict:
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        reply = self.get(parts.path, query) if method == "GET" else self.post(parts.path, query)
        code, body = reply if isinstance(reply, tuple) else (200, reply)
        return {"status": code, "body": json.dumps(body, ensure_ascii=False)}

    def get(self, path: str, q: dict):
        x, z, radius = (float(q.get(k, 0)) for k in ("x", "z", "radius"))
        if path == "/state":
            if self.speed:
                self.frame = min(self.auto_pause, self.frame + 200_000)
                self.speed = 0 if self.frame >= self.auto_pause else self.speed
            return {"cityLoaded": True, "isLoading": False, "cityName": "新港", "simulation": {
                "paused": self.speed == 0, "frameIndex": self.frame, "forcedPause": self.forced}}
        if path == "/game/saves":
            return {"saves": [{"lastModified": now(), **save} for save in self.saves]}
        if path == "/build/tools/status":
            return {"tools": [{"tool": "BridgeRoadToolSystem", "stage": "Apply" if self.busy else "Idle"}]}
        if path == "/city/road-graph":
            near = [n for n in self.nets if q.get("query", "") in n["prefab"] and math.dist(
                (x, z), ((n["start"]["x"] + n["end"]["x"]) / 2, (n["start"]["z"] + n["end"]["z"]) / 2)) <= radius]
            return {"roadsMatched": len(near), "roads": [{k: v for k, v in n.items() if k != "curve"} for n in near],
                    "curves": [n["curve"] for n in near],
                    "junctions": [{"position": n[end], "segmentsConnected": self.segments(n[end])}
                                  for n in near for end in ("start", "end")]}
        if path == "/city/buildings/near":
            return {"buildings": [b for b in self.buildings if q["query"] in b["prefab"]
                                  and math.dist((x, z), (b["position"]["x"], b["position"]["z"])) <= radius]}
        if path == "/transit/stops":
            return {"stops": [s for s in self.stops if s["type"] == q["type"]
                              and math.dist((x, z), (s["position"]["x"], s["position"]["z"])) <= radius]}
        if path == "/transit/lines":
            return {"lines": [line for line in self.lines if q["query"] in line["name"]]}
        if path == "/districts":
            return {"districts": [{"entity": d["entity"], "polygonNodes": len(d["nodes"])} for d in self.districts]}
        if path in ("/districts/detail", "/district/policies"):
            return next(d for d in self.districts if str(d["entity"]["index"]) == q["index"])
        if path == "/city/zoning/cells":
            return {"zones": self.zone_names, "cells": self.cells}
        raise AssertionError(path)

    def post(self, path: str, q: dict):
        self.posts.append((path, q))
        if path.startswith("/build/preview/"):
            if not self.has_preview:
                return 404, {"error": f"unknown endpoint: {path}; available: /ping"}
            if path.endswith("/road/connect") and isinstance(self.preview, dict):
                ends = [self.snap((float(q[f"x{i}"]), float(q[f"z{i}"])), float(q.get("snap", 8))) for i in (1, 2)]
                return {**self.preview, "input": {"start": xz(*ends[0][0]), "end": xz(*ends[1][0]), **{
                    key: {"kind": "junction"} if hit else None for key, (_, hit) in zip(("startSnappedTo", "endSnappedTo"), ends)}}}
            return self.preview
        if self.next:
            return self.next.pop(0)(lambda: self.build(path, q))
        return self.build(path, q)

    def build(self, path: str, q: dict):
        n = {k: float(v) for k, v in q.items() if k in ("x", "z", "x1", "z1", "x2", "z2", "cx", "cz", "hours")}
        if path == "/build/road/connect":
            a, d = (self.snap((n[f"x{i}"], n[f"z{i}"]), float(q.get("snap", 8)))[0] for i in (1, 2))
            points = [a, d]
            if "cx" in n:  # 二次贝塞尔升三次，与桥相同
                points[1:1] = [tuple(p[i] + (n[k] - p[i]) * 2 / 3 for i, k in enumerate(("cx", "cz"))) for p in (a, d)]
            self.add_net(q["prefab"], points)
            return {"built": True, "start": {"position": xz(*a)}, "end": {"position": xz(*d)}}
        elif path == "/build/place" and q["prefab"] == "Interchange A":
            ends = [(n["x"] - 60, n["z"]), (n["x"] + 60, n["z"])]
            self.add_net("Ramp", ends)
            return {"placed": True, "newNetEnds": [xz(*end) for end in ends]}
        elif path in ("/build/place", "/build/place/shoreline"):
            spot = xz(n["x"] + (self.drift if path.endswith("shoreline") else 0), n["z"])
            self.buildings.append({"prefab": q["prefab"], "position": spot})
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
        elif path == "/sim/run":
            self.speed = 0 if q.get("cancel") else 4
            if not q.get("cancel"):
                self.auto_pause = self.frame + int(n["hours"] * pe.FRAMES_PER_HOUR)
        else:
            raise AssertionError(path)
        return {"built": True}


def timeout(built: bool):
    def reply(build):
        if built:
            build()
        raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out")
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
            "save_id": "sample-plan-save", "revision": str(self.revision), "synthetic": True, "audit_scope": "full",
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
        options.setdefault("gap_fill_approval", self.gap_approval())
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
        self.assertEqual([path for path, _ in self.city.formal()[sent:]], ["/build/place", "/build/zone", "/sim/run"])
        self.assertEqual((self.city.speed, self.city.frame), (0, 1000 + 72 * 262144 // 24))
        self.assertTrue(self.verify(baseline=before)["complete"])

        self.revision = 3
        self.audit()
        self.city.cells += [[x, z, -1, 0] for x in range(708, 900, 8) for z in range(404, 660, 8)]
        self.assertEqual(self.compile(2)["without_preview"],
                         ["/build/district", "/district/policies/set", "/transit/lines/create", "/transit/stops/place"])
        # 站牌、线路、分区没有真预演：先停工，写明批准依据后才继续。
        self.assertEqual(self.run_order(2)["code"], "CHECKPOINT")
        self.revision = 4
        self.audit()
        self.compile(2)
        self.assertEqual(self.run_order(2)["code"], "PREVIEW_UNAVAILABLE")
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

    def test_baseline_must_be_this_city_saved_after_compile(self):
        self.start()
        stale = [{"name": SLOT, "cityName": "别的城"}, {"name": SLOT, "cityName": "新港", "lastModified": now(days=-1)},
                 {"name": SLOT, "cityName": "新港", "lastModified": None}]
        self.city.saves = stale
        self.refused("BASELINE_STALE")
        self.city.saves = [*stale, {"name": SLOT, "cityName": "新港"}]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")

    def test_later_phase_waits_for_the_roads_of_earlier_ones(self):
        self.write_plan(sample())
        with self.assertRaises(pe.Halt) as caught:
            self.compile(2)
        self.assertEqual(caught.exception.code, "EARLIER_PHASE_INCOMPLETE")
        for step in pe._plan_steps(sample(), 1):
            if step["expect"]["kind"] == "net":
                self.city.build(step["route"], {k: str(v) for k, v in step["params"].items()})
        self.city.nets[0]["prefab"] = "Medium Road"  # 后来升级过的路也算修过
        self.compile(2)
        # 编制以后又读回没有第 1 期的旧档。
        self.city.nets.clear()
        self.refused_phase_2("SAVE_ROLLED_BACK")

    def refused_phase_2(self, code: str) -> None:
        result = self.run_order(2)
        self.assertEqual((result["code"], self.city.formal()), (code, []), result)

    def test_demo_order_never_reaches_the_real_game(self):
        self.start()
        self.city = None  # 不给假桥时，run 会走真实传输
        with patch.object(bridge_guard, "guarded_request") as request:
            self.assertEqual(self.run_order()["code"], "SYNTHETIC_WORK_ORDER")
        request.assert_not_called()


def order_zones(plan_path: Path) -> list[dict]:
    return [z for z in json.loads(Path(plan_path).read_text(encoding="utf-8"))["zones"] if z["density"] == "high"]


class ScopeTests(unittest.TestCase):
    """体检摘要决定哪些步骤能做。"""
    hosts: list = []

    def block(self, summary: dict, route: str, work: str, **params) -> str | None:
        found = pe._scope_block(summary, {"route": route, "work": work, "params": params, "hosts": self.hosts})
        return found and found[0]

    def test_lifelines_first(self):
        summary = {"build_allowed": True, "build_scope": "LIFELINES_FIRST"}
        for work in ("road", "power", "pipe"):
            self.assertIsNone(self.block(summary, "/build/road/connect", work))
        for work in ("electricity", "water", "sewage"):
            self.assertIsNone(self.block(summary, "/build/place", work, prefab="X"))
        for route, work in (("/build/road/connect", "track"), ("/build/place", "education"), ("/build/zone", "zone"),
                            ("/transit/lines/create", "transit_line"), ("/sim/run", "sim")):
            self.assertEqual(self.block(summary, route, work), "LIFELINES_FIRST", work)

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
            self.hosts = hosts
            with self.subTest(kind=kind, scope=scope, route=route, work=work, params=params, hosts=hosts):
                self.assertEqual(self.block(summary, route, work, **params), None if ok else "GAP_FILL_ONLY")

    def test_unhealthy_city_blocks_everything(self):
        for summary in ({"build_allowed": False, "build_scope": "NORMAL"}, {"build_scope": "LIFELINES_FIRST"},
                        {"build_allowed": True}):
            self.assertEqual(self.block(summary, "/build/road/connect", "road"), "AUDIT_BLOCKED")
        self.assertIsNone(self.block({"build_allowed": True, "build_scope": "NORMAL"}, "/build/zone", "zone"))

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
        # 停下时要说清两次取样各在什么时候做。
        text = pe._tia_block(order, None, housing, 207, 2, 30, zones)[1]
        steps = ["停在检查点时做首次", "1 游戏日", "revision 加一", "第二次取样", "市长签字", "--tia-receipt"]
        self.assertEqual(sorted(map(text.index, steps[:-1])), list(map(text.index, steps[:-1])))
        self.assertIn(steps[-1], text)


class ZoningTests(ExecutorCase):
    def test_zone_step_is_held_until_normal_and_guard_agrees(self):
        plan = self.small_plan()
        plan["zones"] = [{"id": "Z1", "phase": 1, "zone": "Residential High", "density": "high", "rect": [0, 0, 160, 80]}]
        self.audit(build_scope="LIFELINES_FIRST")
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual(stopped["code"], "CHECKPOINT")
        self.assertIn("首次路口取样", stopped["reason"])
        self.next_revision()
        self.assertEqual(self.run_order()["code"], "TIA_REQUIRED")
        receipt = self.receipt()
        self.assertEqual(self.run_order(tia_receipt=self.receipt(housing={"population": 10000, "blocks": 1, "population_increment": 500}))["code"],
                         "TIA_HOUSING_MISMATCH")
        # 执行器放行之后摘要被换掉，守卫在正式划区时仍会拦下，且不算发出过。
        with patch.object(pe._Run, "allow", lambda run, step: self.audit(build_scope="LIFELINES_FIRST")):
            self.assertEqual(self.run_order(tia_receipt=receipt)["code"], "BRIDGE_BUILD_SCOPE")
        self.assertNotIn("/build/zone", [path for path, _ in self.city.formal()])
        self.assertEqual((self.order()["steps"][-1]["state"], self.order()["steps"][-1]["attempts"]), ("pending", 0))
        self.audit()
        self.assertEqual(self.run_order(tia_receipt=receipt)["code"], "PHASE_DONE")

    def test_kind_of_tia_follows_the_zone(self):
        plan = self.small_plan()
        for zone, density, kind in (("EU Residential High", "high", "high_density_housing"),
                                    ("Office High", "high", "commercial_intensification"),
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


class CheckpointTests(ExecutorCase):
    def test_second_stop_gives_the_real_reason(self):
        self.audit(build_scope="LIFELINES_FIRST")
        self.start(self.small_plan(zones=[{"id": "Z1", "phase": 1, "zone": "Residential Low", "density": "low", "rect": [0, 0, 160, 80]}]))
        self.assertEqual(self.run_order()["code"], "CHECKPOINT")
        for audit, words in (({"build_allowed": False, "build_blockers": ["NON_FORECAST_CRITICAL"],
                               "critical_steps": ["road_hierarchy"]}, ("NON_FORECAST_CRITICAL", "road_hierarchy")),
                             ({"build_scope": "LIFELINES_FIRST"}, ("LIFELINES_FIRST",))):
            self.next_revision(**audit)
            stopped = self.run_order()
            self.assertEqual(stopped["code"], "AUDIT_BLOCKED", stopped)
            for word in words:
                self.assertIn(word, stopped["reason"])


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
        stops({**preview, "willDemolish": {"count": 21, "items": [a, b]}}, approval)  # 清单被截断
        stops({**preview, "willDemolish": {"count": 2, "items": [{**a, "position": None}, b]}}, approval)
        stops({**preview, "zoning": {"occupiedCells": 1}}, approval)
        stops({**preview, "result": {"deleted": [{**c, "building": True}], "deletedCount": 1}}, approval)
        self.city.preview = preview
        # 补缺口状态下，批准过也不拆。
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["road"], "prefabs": []}])
        self.assertEqual(self.run_order()["code"], "GAP_FILL_ONLY")
        self.assertEqual(self.city.formal(), [])
        self.audit()
        # 只放行写明的那一步，下一步仍要请示。
        result = self.run_order()
        self.assertEqual((result["code"], result["op_id"]), ("NEEDS_APPROVAL", "L2#1"))
        self.assertEqual([q.get("allowDemolish") for _, q in self.city.formal()], ["true"])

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

    def test_timeout_not_built_counts_one_retry(self):
        self.city.next = [timeout(built=False)]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([s["attempts"] for s in self.order()["steps"]], [2, 1])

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

    def test_two_failures_stop_for_good(self):
        refused = (409, {"error": "connect_road blocked by game validation (SteepSlope); nothing was changed"})
        self.city.next = [lambda build: refused, lambda build: refused]
        result = self.run_order()
        self.assertEqual((result["code"], result["reason"]["response"]["body"]), ("RETRY_LIMIT", refused[1]))
        self.assertEqual(self.run_order()["code"], "STEP_FAILED")
        self.assertEqual(len(self.city.formal()), 2)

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
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_ONLY", "Z1", 1))

    def test_road_a_listed_facility_stands_on(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "roadside", "link": "L1", "side": "left", "t": 0.5}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_ONLY", "L2#1", 1))
        self.assertIn("加进已完成的一期", stopped["reason"])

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
                self.assertEqual(stopped["reason"]["roads"], ["L1", "L2"])
        stopped = self.run_order(gap_fill_approval=allow)  # 只批了 L1，修完停在 L2
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("TRAFFIC_FIX_APPROVAL_REQUIRED", "L2#1", 1))
        stopped = self.run_order(gap_fill_approval={**allow, "steps": ["L2#1"]})
        self.assertEqual((stopped["code"], stopped["sent"]), ("CHECKPOINT", 1))

    def test_only_road_works_pass_as_traffic_fixes(self):
        summary = {"build_allowed": False, "build_scope": "NORMAL", "traffic_fix_allowed": True, "traffic_fix": [{"key": "K"}]}
        for route, work, ok in (("/build/road/connect", "road", True), ("/build/place", "road", True),
                                ("/build/place", "education", False), ("/build/road/connect", "track", False),
                                ("/build/road/connect", "pipe", False), ("/build/zone", "zone", False),
                                ("/transit/lines/create", "transit_line", False), ("/sim/run", "sim", False)):
            step = {"op_id": "A#1", "source": "A", "route": route, "work": work, "params": {}, "hosts": []}
            with self.subTest(route=route, work=work):
                found = pe._scope_block(summary, step)
                self.assertEqual(found and found[0], None if ok else "TRAFFIC_FIX_ONLY")
                self.assertEqual((pe._scope_block({**summary, "traffic_fix_allowed": False}, step) or [None])[0], "AUDIT_BLOCKED")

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

    def test_a_free_standing_facility_cannot_claim_a_road(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "free", "x": 300, "z": 400, "rotation": 0, "link": "L1"}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill=[{"facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        stopped = self.run_order()
        self.assertEqual((stopped["code"], stopped["op_id"], stopped["sent"]), ("GAP_FILL_ONLY", "L1#1", 0))

    def test_each_round_needs_its_own_approval(self):
        plan = self.small_plan(facilities=[{"id": "F", "phase": 1, "service": "education", "prefab": "ElementarySchool01",
                                            "place": "roadside", "link": "L1", "side": "left", "t": 0.5}])
        self.audit(build_allowed=False, gap_fill_allowed=True, gap_fill_finance_check=True,
                   gap_fill=[{"key": "service:primary_school", "facilities": ["primary_school"], "prefabs": ["ElementarySchool01"]}])
        self.start(plan)
        for name, approval in (("没有批准", None), ("批准的是别的缺口", self.gap_approval(codes=["service:clinic"], cost_note="1")),
                               ("上一轮的批准", self.gap_approval(revision=0, cost_note="1")),
                               ("没有批准人", self.gap_approval(approved_by="", cost_note="1")),
                               ("有限资金没写造价", self.gap_approval())):
            with self.subTest(name):
                stopped = self.run_order(gap_fill_approval=approval)
                self.assertEqual((stopped["code"], stopped["sent"]), ("GAP_FILL_APPROVAL_REQUIRED", 0))
                self.assertEqual(stopped["reason"]["codes"], ["service:primary_school"])
        self.assertEqual(self.run_order(gap_fill_approval=self.gap_approval(cost_note="造价 5 万，月维护 2 千"))["sent"], 1)

    def test_old_bridge_never_fills_gaps_unpreviewed(self):
        self.audit(build_allowed=False, gap_fill_allowed=True, build_scope="LIFELINES_FIRST",
                   gap_fill=[{"facilities": ["electricity"], "prefabs": ["WindTurbine01"]}])
        self.city.has_preview = False
        self.start(self.small_plan())
        stopped = self.run_order(without_preview=BASIS)
        self.assertEqual((stopped["code"], stopped["sent"]), ("PREVIEW_UNAVAILABLE", 0))
        self.assertIn("没有真预演", stopped["reason"])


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


class InterchangeTests(ExecutorCase):
    """立交没有建筑实体，核对靠路端坐标或路段数。"""

    def setUp(self) -> None:
        super().setUp()
        plan = self.small_plan(facilities=[{"id": "X1", "phase": 1, "service": "road", "place": "interchange",
                                            "prefab": "Interchange A", "x": -300, "z": 300, "rotation": 0}])
        plan["prefabs"]["Interchange A"] = {"geometry": {"size": {"x": 160, "y": 10, "z": 160}}, "netEnds": []}
        self.start(plan)

    def test_timeouts_are_settled_by_what_appeared_on_site(self):
        self.city.next = [timeout(built=False), timeout(built=True)]
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.assertEqual([path for path, _ in self.city.formal()], ["/build/place"] * 2 + ["/build/road/connect"] * 2)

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
        for word in ("自行继续", f"第 {target} 帧", "72.0 游戏小时"):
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


if __name__ == "__main__":
    unittest.main()
