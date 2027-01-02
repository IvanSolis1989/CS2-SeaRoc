#!/usr/bin/env python3
"""capture_snapshot.py — 只读采集一份全城快照并落盘，供 run_audit.py 直接使用。

桥接端点单次返回有上限（建筑与道路 500 条，路网图半径 2000 m / 3000 段），大一点的城市一次
取不全。本脚本按坐标自适应分块取数，按实体去重合并，再与端点给出的全城总数核对。

- 所有请求只经 ``bridge_guard``。默认只发只读 GET，角色固定为 ``snapshot-analyst``。
- ``--brief --lock-token T``（短暂停）：以 ``builder-ops`` 持工单锁自己停下游戏，读完马上恢复成原样，校验和写盘在放开之后。
- 采集首尾各读一次状态和条目总数：城市变了、正在加载、模拟帧推进过或边采边施工，都不声明全城完整。
- 总数对不上、必需块取数失败时保留原因并标为不完整，由 validate_snapshot_schema / run_audit 阻断。
- 桥接不可达或没有载入城市时不写任何文件。

用法：python scripts/capture_snapshot.py --save-id <存档ID> --run-id <轮次ID> --revision <正整数> [--brief --lock-token T]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_facts  # noqa: E402
import sim_hold  # noqa: E402
import source_contract as sc  # noqa: E402
import validate_snapshot_schema  # noqa: E402
from _common import REPO_ROOT, clean_id, now_iso  # noqa: E402

COLLECTOR_VERSION = "1.0"
ROLE = "snapshot-analyst"
DEFAULT_OUT = REPO_ROOT / "logs" / "snapshot" / "raw_latest.json"
# 地图半边长 7168 m，外扩到 8192 m 以收进贴边的外部连接路段。
SWEEP_HALF_M = 8192.0
MAX_CALLS = 5000
MIN_TILE_HALF_M = 1.0

GRID_LAYERS = ("groundPollution", "airPollution", "noisePollution", "groundWater",
               "groundWaterPollution", "landValue")
STATISTIC_TYPES = ("CrimeRate", "CrimeCount", "BirthRate", "DeathRate", "CitizensMovedIn",
                   "CitizensMovedAway", "Wellbeing", "Health",
                   # 只收不分来源的序列；收支、贸易按参数分项，单取参数 0 会当成总数看。客运量参数 0 是市民。
                   "Money", "Unemployed", "HomelessCount", "TouristCount", "TouristIncome", "LodgingUsed",
                   "LodgingTotal", "CargoCountTruck", "CargoCountTrain", "CollectedMail", "DeliveredMail",
                   "PassengerCountBus", "PassengerCountTram", "PassengerCountSubway", "PassengerCountTrain",
                   "PassengerCountShip", "PassengerCountAirplane", "PassengerCountTaxi")
TRANSIT_TYPES = ("bus", "tram", "metro", "train", "airplane")

# 块名 -> (路径, 参数)。必需块取数失败会让快照不完整，可选块失败只记录。
REQUIRED_SIMPLE = {
    "city_overview": ("/city/overview", {}),
    "budget": ("/city/budget", {}),
    "demand": ("/city/demand", {}),
    "services": ("/city/services", {}),
    "labor": ("/city/labor", {}),
    "terrain": ("/city/terrain", {"resolution": 256}),
    "zoning": ("/city/zoning", {}),
    "notifications": ("/city/notifications", {"limit": 500}),
    # 不带坐标才会返回全城道路总数，用来核对分块路网图。
    "traffic": ("/city/traffic", {"limit": 200}),
    "vehicles": ("/city/vehicles", {"limit": 100}),
    "production": ("/city/production", {}),
    "resources": ("/city/resources", {"resource": "ore", "resolution": 128}),
}
OPTIONAL_SIMPLE = {
    "taxes": ("/city/taxes", {}),
    "policies": ("/city/policies", {}),
    "service_budgets": ("/city/service-budgets", {}),
    "districts": ("/districts", {}),
    "tiles_info": ("/city/tiles", {}),
    "loan": ("/city/loan", {}),
    "fees": ("/city/fees", {}),
    "popups": ("/ui/popups", {}),
    "map_tiles": ("/city/tiles/list", {"limit": 1000}),
    "outside_connections": ("/city/outside-connections", {}),
    # 区划目录（名称和解锁状态），总规按它查区划名；不叫 zones，那是体检里要带条数的几何清单。
    "zone_types": ("/zones", {}),
}
# ore 已在必需块 resources 里。
RESOURCE_MAP_TYPES = ("fertility", "oil", "fish", "forest")
# /city/companies 单次最多 200 家；每类问题最多翻这么多页，超出的只计总数。
COMPANY_PAGE = 200
COMPANY_PAGES = 5


class CaptureError(RuntimeError):
    """单个块取数失败；快照继续采集其余块。"""


class BridgeUnavailable(RuntimeError):
    """桥接不可达或当前没有可采集的城市；不写文件。"""


def guarded_fetch(path: str, params: dict[str, Any], *, timeout: float = 15.0, role: str = ROLE,
                  lock_token: str | None = None) -> dict[str, Any]:
    """经守卫发一次只读 GET，返回解析后的 JSON 对象。"""
    target = f"{path}?{urlencode(params)}" if params else path
    lock = {"lock_token": lock_token} if lock_token is not None else {}
    body = bridge_guard.guarded_request("GET", target, role=role, timeout=timeout, **lock)["body"]
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise CaptureError(f"{path} 返回的不是 JSON 对象")
    return payload


def _entity_key(item: Any, field: str) -> tuple[int, int]:
    entity = item.get(field) if isinstance(item, dict) else None
    if not isinstance(entity, dict) or "index" not in entity or "version" not in entity:
        raise CaptureError(f"返回条目缺少 {field}.index/version")
    return int(entity["index"]), int(entity["version"])


class Collector:
    def __init__(self, fetch: Callable[..., dict[str, Any]] = guarded_fetch) -> None:
        self._fetch = fetch
        self.calls = 0

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        self.calls += 1
        if self.calls > MAX_CALLS:
            raise CaptureError(f"请求次数超过上限 {MAX_CALLS}")
        try:
            return self._fetch(path, params)
        except bridge_guard.BridgeTransportError as exc:
            if exc.code in ("BRIDGE_UNREACHABLE", "BRIDGE_TIMEOUT"):
                raise BridgeUnavailable(str(exc)) from exc
            raise CaptureError(f"{path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise CaptureError(f"{path} 返回的 JSON 无法解析: {exc}") from exc

    def sweep(self, path: str, list_key: str, matched_key: str, *, limit: int, max_radius: float | None = None,
              on_page: Callable[[dict[str, Any]], None] | None = None, entity_field: str = "entity",
              **extra: Any) -> dict[tuple[int, int], dict[str, Any]]:
        """用一组圆覆盖全图；某个圆命中数超过单次上限就把它的方块四分后重取。"""
        side = SWEEP_HALF_M * 2
        # 圆外接方块，方块半边长 = 半径 / √2；端点会把半径取整截断，留 1 m 余量。
        per_axis = 1 if max_radius is None else math.ceil(side / ((max_radius - 1.0) * math.sqrt(2)))
        half = side / per_axis / 2
        stack = [(-SWEEP_HALF_M + half * (2 * i + 1), -SWEEP_HALF_M + half * (2 * j + 1), half)
                 for i in range(per_axis) for j in range(per_axis)]
        found: dict[tuple[int, int], dict[str, Any]] = {}
        while stack:
            cx, cz, h = stack.pop()
            page = self.get(path, x=round(cx, 3), z=round(cz, 3),
                            radius=round(h * math.sqrt(2) + 0.01, 3), limit=limit, **extra)
            items, matched = page.get(list_key), page.get(matched_key)
            if not isinstance(items, list) or not isinstance(matched, int):
                raise CaptureError(f"{path} 缺少 {list_key} 或 {matched_key}")
            if matched > len(items):
                if h / 2 < MIN_TILE_HALF_M:
                    raise CaptureError(f"{path} 在 ({cx:.0f},{cz:.0f}) 附近无法继续细分")
                stack.extend((cx + dx * h / 2, cz + dz * h / 2, h / 2) for dx in (-1, 1) for dz in (-1, 1))
                continue
            for item in items:
                found[_entity_key(item, entity_field)] = item
            if on_page is not None:
                on_page(page)
        return found

    def listed(self, path: str, list_key: str, *, limit: int, sweep_path: str | None = None,
               sweep_limit: int | None = None, sweep_matched: str = "totalMatches",
               max_radius: float | None = None, outside_query: str | None = None) -> dict[str, Any]:
        """列表块：一次取得全就直接用，否则分块合并。totalMatches 始终是端点报告的全城总数。"""
        block = self.get(path, limit=limit)
        total, items = block.get("totalMatches"), block.get(list_key)
        if not isinstance(total, int) or not isinstance(items, list):
            raise CaptureError(f"{path} 缺少 totalMatches 或 {list_key}")
        if total > len(items):
            # 分块只覆盖 ±SWEEP_HALF_M；地图边界外的装饰建筑可能在首页，也可能排到首页之后（读档会改顺序），
            # 所以先收首页，再用分块结果覆盖，还差的按名字补查。
            merged = {_entity_key(item, "entity"): item for item in items}
            merged.update(self.sweep(sweep_path or path, list_key, sweep_matched,
                                     limit=sweep_limit or limit, max_radius=max_radius))
            if outside_query and len(merged) < total:
                for item in self.get(path, query=outside_query, limit=limit).get(list_key) or []:
                    merged.setdefault(_entity_key(item, "entity"), item)
            for item in merged.values():
                item.pop("distance", None)  # 到分块圆心的距离，合并后没有意义
            block = {**block, "returned": len(merged), list_key: list(merged.values()),
                     **({"item_source": sweep_path} if sweep_path else {})}
        return block

    def road_graph(self, **extra: Any) -> dict[str, Any]:
        junctions: dict[tuple[int, int], dict[str, Any]] = {}
        note: dict[str, Any] = {}

        def keep(page: dict[str, Any]) -> None:
            note.setdefault("note", page.get("note"))
            curves = page.get("curves")
            if isinstance(curves, list) and len(curves) == len(page["roads"]):
                for road, controls in zip(page["roads"], curves):
                    road["controls"] = controls
            for junction in page.get("junctions") or []:
                junctions[_entity_key(junction, "node")] = junction

        # curves 只有候选桥认识；旧桥忽略它，道路几何照旧按端点处理。
        roads = self.sweep("/city/road-graph", "roads", "roadsMatched", limit=3000, max_radius=2000.0,
                           on_page=keep, entity_field="road", curves="true", **extra)
        return {"area": None, "roadsMatched": len(roads), "roads": list(roads.values()),
                "junctions": list(junctions.values()), **note}

    def transit_lines(self) -> dict[str, Any]:
        # includeStops 带回每条线的停靠站，专题图靠它画线。
        block = self.get("/transit/lines", limit=200, includeStops="true")
        if block.get("totalMatches", 0) <= len(block.get("lines") or []):
            return block
        # 船运线不能按类型筛选，只会出现在不带类型的结果里。
        merged = {_entity_key(line, "entity"): line for line in block.get("lines") or []}
        for kind in TRANSIT_TYPES:
            for line in self.get("/transit/lines", limit=200, includeStops="true", type=kind).get("lines") or []:
                merged[_entity_key(line, "entity")] = line
        return {**block, "returned": len(merged), "lines": list(merged.values())}


def _live_state(collector: Collector) -> dict[str, Any]:
    try:
        state = collector.get("/state")
    except CaptureError as exc:
        raise BridgeUnavailable(str(exc)) from exc
    if state.get("isLoading") or not state.get("cityLoaded"):
        raise BridgeUnavailable("游戏没有载入城市，或仍在加载存档")
    return state


def _frame(state: dict[str, Any]) -> Any:
    return (state.get("simulation") or {}).get("frameIndex")


def _edits_during_capture(collector: Collector, snapshot: dict[str, Any]) -> list[str]:
    """暂停时帧号不动，边采边施工只能从总数和两份道路清单的差异看出来。"""
    changed = []
    for name, path in (("buildings", "/city/buildings"), ("roads", "/city/roads"), ("transit_stops", "/transit/stops")):
        before = (snapshot.get(name) or {}).get("totalMatches")
        after = collector.get(path, limit=1).get("totalMatches") if before is not None else None
        if after != before:
            changed.append(f"{name} {before} → {after}")
    listed = {_entity_key(r, "entity") for r in (snapshot.get("roads") or {}).get("roads") or []}
    graph = {_entity_key(r, "road") for r in (snapshot.get("road_graph") or {}).get("roads") or []
             if not r.get("partOfBuilding")}
    if listed and graph - listed:
        changed.append(f"路网图里有 {len(graph - listed)} 条路不在道路清单中")
    return changed


class ShortPause:
    """--brief：持工单锁自己停下游戏，读完马上恢复；report 是回执里的 simulation。"""

    def __init__(self, lock_token: str, save_id: str) -> None:
        self.lock_token, self.save_id = lock_token, save_id
        self.fetch = partial(guarded_fetch, role=bridge_guard.WRITER_ROLE, lock_token=lock_token)
        self.hold = sim_hold.Hold(self._call)
        self.since: float | None = None  # 发出暂停的时刻；恢复过了就清掉
        self.report: dict[str, Any] | None = None

    def _call(self, method: str, path: str, params: dict[str, Any]) -> tuple[int, Any]:
        reply = bridge_guard.guarded_request(
            method, f"{path}?{urlencode(params)}" if params else path, role=bridge_guard.WRITER_ROLE,
            lock_token=self.lock_token, return_http_error=True)
        body = reply.get("body")
        try:
            body = json.loads(body)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], body

    def pause(self) -> None:
        lock = bridge_guard.validate_work_order_lock(self.lock_token)
        if lock["save_id"] != self.save_id or lock["synthetic"]:
            raise sim_hold.HoldError("LOCK_MISMATCH", f"工单锁属于 {lock['save_id']}，不能替 {self.save_id} 停下游戏采集")
        _live_state(Collector(self.fetch))  # 没有城市、正在加载或桥不通时照旧报离线，一个写请求也不发
        self.since = time.monotonic()
        try:
            self.hold.pause()
        except bridge_guard.BridgeAuthError:
            self.since = None  # 守卫没放行，暂停没有发出
            raise

    def resume(self) -> None:
        """可以重复调用。恢复失败只记进 report 和标准错误，不盖掉正在抛出的原错误。"""
        if self.since is None or not (self.hold.was_running or self.hold.since is not None):
            return
        try:
            report = self.hold.restore()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
            report = {"paused": None, "error": f"恢复没有成功，游戏可能还停着，请在游戏里查看：{exc}"}
            print(report["error"], file=sys.stderr)
        if self.hold.was_running:
            report["paused_seconds"] = round(time.monotonic() - self.since, 1)
        self.since, self.report = None, report


def _company_summary(collector: Collector) -> dict[str, Any]:
    """只要带问题图标的公司，并汇总成几个计数；明细用公司查询现看。"""
    out: dict[str, Any] = {}
    for problem in ("noInputs", "noCustomers"):
        rows: list[dict[str, Any]] = []
        for _ in range(COMPANY_PAGES):
            page = collector.get("/city/companies", problem=problem, limit=COMPANY_PAGE, offset=len(rows))
            found, total = page.get("companies"), page.get("totalMatches")
            if not isinstance(found, list) or not isinstance(total, int):
                raise CaptureError("/city/companies 缺少 companies 或 totalMatches")
            rows += found
            if not found or not page.get("truncated"):
                break
        outputs: dict[str, int] = {}
        for row in rows:
            name = (row.get("output") or {}).get("resource") or row.get("kind") or "other"
            outputs[name] = outputs.get(name, 0) + 1
        summary = {"count": total, "summarised": len(rows), "byOutput": outputs,
                   "noRoad": sum("roadEdge" in (row.get("building") or {}) and row["building"]["roadEdge"] is None
                                 for row in rows)}
        if problem == "noInputs":
            short = [any(i.get("lacking") is True for i in row.get("inputs") or []) for row in rows]
            summary["shortOfStock"] = sum(short)
            summary["costOnly"] = sum(not lacks and any(i.get("tooExpensive") is True for i in row.get("inputs") or [])
                                      for lacks, row in zip(short, rows))
        out["totalCompanies"], out[problem] = page.get("totalCompanies"), summary
    return out


def _road_condition(collector: Collector) -> dict[str, Any]:
    page = collector.get("/city/road-condition", limit=10)
    if not isinstance(page.get("segments"), int) or not isinstance(page.get("needingMaintenance"), int):
        raise CaptureError("/city/road-condition 缺少 segments 或 needingMaintenance")
    return {key: value for key, value in page.items() if key != "note"}


def _service_vehicles(collector: Collector) -> dict[str, Any]:
    """按服务类别合计车位和出勤，不落逐设施明细。"""
    page = collector.get("/city/service-vehicles", limit=300)
    facilities, total = page.get("facilities"), page.get("totalFacilities")
    if not isinstance(facilities, list) or not isinstance(total, int):
        raise CaptureError("/city/service-vehicles 缺少 facilities 或 totalFacilities")
    if total > len(facilities):
        raise CaptureError(f"/city/service-vehicles 只返回 {len(facilities)}/{total} 座设施，合计会偏小，不落盘")
    by_service: dict[str, dict[str, int]] = {}
    for item in facilities:
        row = by_service.setdefault(str(item.get("service")), dict.fromkeys(
            ("facilities", "rated", "usable", "owned", "away"), 0))
        row["facilities"] += 1
        row["rated"] += sum((item.get("rated") or {}).values())
        for key in ("usable", "owned", "away"):
            row[key] += item.get(key) or 0
    return {"totalFacilities": total, "byService": by_service}


def _taxes_detail(collector: Collector) -> dict[str, Any]:
    page = collector.get("/city/taxes/detail")
    if not isinstance(page.get("areas"), list):
        raise CaptureError("/city/taxes/detail 缺少 areas")
    return {key: value for key, value in page.items() if key != "note"}


BRIDGE_READERS = {"companies": _company_summary, "road_condition": _road_condition,
                  "service_vehicles": _service_vehicles, "taxes_detail": _taxes_detail}


def _bridge_readings(collector: Collector, facts: Any, failed: list[str], notes: list[str]) -> dict[str, Any]:
    """0.9.0-searoc.8 起的补充读数。能力名只有 searoc.7 起的候选桥在 /ping 里报；
    按城市事实里的桥版本决定要不要问，更早的桥一个请求也不多发。读失败只记下，不拖垮整次采集。"""
    version = re.search(r"-searoc\.(\d+)$", str((facts if isinstance(facts, dict) else {}).get("bridgeVersion") or ""))
    if not version or int(version.group(1)) < 7:
        return {}
    out: dict[str, Any] = {}

    def take(name: str, read: Callable[[], Any]) -> Any:
        try:
            return read()
        except (CaptureError, BridgeUnavailable) as exc:
            failed.append(name)
            notes.append(f"{name}: {exc}")
            return None

    ping = take(sc.BRIDGE_READINGS_BLOCK, lambda: collector.get("/ping")) or {}
    capabilities = set(ping.get("capabilities") or [])
    for name, reader in BRIDGE_READERS.items():
        if city_facts.BRIDGE_READINGS[name][0] in capabilities:
            block = take(f"{sc.BRIDGE_READINGS_BLOCK}.{name}", lambda reader=reader: reader(collector))
            if block is not None:
                out[name] = block
    return out


def _zoned_empty(collector: Collector) -> dict[str, Any]:
    """已经划区、还没长楼的格子。长了楼的格子由 buildings 块表示，不重复存。"""
    data = collector.get("/city/zoning/cells", zonedOnly="true")
    zones, cells = data.get("zones"), data.get("cells")
    if not isinstance(zones, list) or not isinstance(cells, list):
        raise CaptureError("/city/zoning/cells 缺少 zones 或 cells")
    return {"note": "cells = [格心 x, 格心 z, zones 里的序号]", "zones": zones,
            "cells": [[x, z, zone] for x, z, zone, occupied in cells if zone >= 0 and not occupied]}


def capture(*, save_id: str, run_id: str, revision: str, fetch: Callable[..., dict[str, Any]] = guarded_fetch,
            release: Callable[[], None] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 (快照, 回执)。桥接不可用时抛 BridgeUnavailable。release 在最后一次读取之后调用。"""
    started = time.monotonic()
    collector = Collector(fetch)
    state = _live_state(collector)
    snapshot: dict[str, Any] = {
        "schema_version": 2, "source": "cs2mcp-bridge", "captured_at": now_iso(),
        "collector": Path(__file__).name, "collector_version": COLLECTOR_VERSION,
        "save_id": save_id, "run_id": run_id, "synthetic": False, "revision": revision,
        "state": state,
    }
    problems: list[str] = []
    notes: list[str] = []
    failed: list[str] = []

    def take(name: str, read: Callable[[], Any], *, required: bool = True) -> None:
        try:
            snapshot[name] = read()
        except CaptureError as exc:
            failed.append(name)
            (problems if required else notes).append(f"{name}: {exc}")

    for name, (path, params) in REQUIRED_SIMPLE.items():
        take(name, lambda path=path, params=params: collector.get(path, **params))
    take("gridmaps", lambda: {layer: collector.get("/city/gridmap", layer=layer) for layer in GRID_LAYERS})
    take("roads", lambda: collector.listed("/city/roads", "roads", limit=500))
    take("buildings", lambda: collector.listed(
        "/city/buildings", "buildings", limit=500, sweep_path="/city/buildings/near", sweep_limit=300,
        sweep_matched="matched", max_radius=1000.0, outside_query="Ruins"))
    take("road_graph", collector.road_graph)
    take("transit_stops", lambda: collector.listed("/transit/stops", "stops", limit=500))
    take("transit_lines", collector.transit_lines)
    lines = snapshot.get("transit_lines") or {}
    if (lines.get("totalMatches") or 0) > (lines.get("returned") or 0):
        problems.append("公交线路端点单次最多返回 200 条，只能按类型拆分，仍取不全；重采无效，需人工核对或合并线路")
    for name, (path, params) in OPTIONAL_SIMPLE.items():
        take(name, lambda path=path, params=params: collector.get(path, **params), required=False)
    take("resource_maps", lambda: {kind: collector.get("/city/resources", resource=kind, resolution=128)
                                   for kind in RESOURCE_MAP_TYPES}, required=False)

    def statistics() -> dict[str, Any]:
        got, lost = {}, []
        for kind in STATISTIC_TYPES:
            try:
                got[kind] = collector.get("/city/statistics", type=kind, samples=32)
            except CaptureError as exc:
                lost.append(f"{kind}: {exc}")
        if not got:
            raise CaptureError(lost[0])
        if lost:  # 某个版本不认的种类不该连累其余序列
            notes.append(f"statistics: {len(lost)} 种没读到（{'；'.join(lost[:3])}）")
        return got

    take("statistics", statistics, required=False)
    # 开采区占位建筑清单和现有开采区，总规校验开采区用；旧桥没有这个端点就只记进 notes。
    take("specialized_areas", lambda: collector.get("/build/specialized-area/list"), required=False)
    # 路网图只收有交通量的道路；轨道单独取一份，总规用它查平交和净空。
    take(sc.RAIL_GRAPH_BLOCK, lambda: collector.road_graph(nets="all", query="Track"), required=False)
    take(sc.ZONED_EMPTY_BLOCK, lambda: _zoned_empty(collector), required=False)
    # 只有带城市事实分区的候选桥才有这个端点；旧桥返回 404，盲区照旧等人工确认。
    take(sc.CITY_FACTS_BLOCK, lambda: collector.get("/city/facts", lists="true", limit=5000), required=False)
    # 界面面板的读数，供 city_facts.py reconcile 对账；旧桥返回 404，照旧人工对表。
    take(sc.PANEL_READINGS_BLOCK, lambda: collector.get("/city/panels"), required=False)
    readings = _bridge_readings(collector, snapshot.get(sc.CITY_FACTS_BLOCK), failed, notes)
    if readings:
        snapshot[sc.BRIDGE_READINGS_BLOCK] = readings

    stale = [name for name, block in snapshot.items() if isinstance(block, dict) and block.get("stalenessWarning")]
    if stale:
        problems.append(f"读档后模拟还没跑够，{'、'.join(stale)} 可能是旧值；放开时间约 40 秒（1 倍速）再暂停重采")
    changed: list[str] = []
    try:
        changed = _edits_during_capture(collector, snapshot)
    except CaptureError as exc:
        problems.append(f"无法复核采集期间是否施工：{exc}")
    if changed:
        problems.append(f"采集期间城市被改动（{'；'.join(changed)}），请暂停施工后重采")
    end_state = _live_state(collector)
    if release:
        release()  # 施工复核和首尾帧号都读完了，之后只在本地校验和整理，游戏不用停着
    first, last = _frame(state), _frame(end_state)
    if end_state.get("cityName") != state.get("cityName"):
        problems.append("采集中途换了城市，请重新采集")
    elif first is None or first != last:
        if (state.get("simulation") or {}).get("paused") is True:
            problems.append(f"采集开始时游戏已停住，中途又被放开（帧 {first} → {last}）：多半有人在游戏里按了继续，"
                            "请市长在采集的半分多钟里别动暂停和倍速，再重采")
        else:
            problems.append(f"采集期间模拟在推进（帧 {first} → {last}），请先在游戏里暂停再重采")

    snapshot["coverage"] = {
        "scope": "full", "complete": not problems, "method": "adaptive_tiles",
        "start_frame": first, "end_frame": last, "calls": collector.calls, "problems": problems,
    }
    def count(name: str, key: str) -> int | None:
        return len(snapshot[name].get(key) or []) if name in snapshot else None  # 读取失败写 null，不写 0

    sections = (snapshot.get(sc.CITY_FACTS_BLOCK) or {}).get("sections") or {}
    check = validate_snapshot_schema.validate(snapshot, scope="full")
    blockers = list(dict.fromkeys(problems + [str(e) for e in check["errors"]]))
    receipt = {
        "ok": not blockers,
        "status": "CAPTURED_FULL" if not blockers else "CAPTURED_INCOMPLETE",
        "save_id": save_id, "run_id": run_id, "synthetic": False, "revision": revision,
        "city": state.get("cityName"), "frame": first,
        "game_time": (state.get("simulation") or {}).get("gameDateTime"),
        "counts": {
            "buildings": count("buildings", "buildings"),
            "roads": count("roads", "roads"),
            "road_graph": count("road_graph", "roads"),
            "rail_graph": count(sc.RAIL_GRAPH_BLOCK, "roads"),
            "transit_stops": count("transit_stops", "stops"),
            "transit_lines": count("transit_lines", "lines"),
        },
        "failed_blocks": failed,
        "city_facts_failed_sections": sorted(
            name for name, section in sections.items() if isinstance(section, dict) and section.get("ok") is False),
        "city_facts": sc.CITY_FACTS_BLOCK in snapshot, "panel_readings": sc.PANEL_READINGS_BLOCK in snapshot,
        "calls": collector.calls, "seconds": round(time.monotonic() - started, 1),
        "problems": blockers[:8], "problems_total": len(blockers), "notes": notes[:8],
    }
    if sc.BRIDGE_READINGS_BLOCK in snapshot:  # 现装桥的回执不增字段
        receipt["bridge_readings"] = sorted(snapshot[sc.BRIDGE_READINGS_BLOCK])
    return snapshot, receipt


def write_snapshot(snapshot: dict[str, Any], out: Path) -> dict[str, Any]:
    """原子写入 out，并在同目录留一份带时间戳的存档。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    archive = out.with_name(f"raw_{datetime.now():%Y%m%d-%H%M%S}.json")
    for target in (archive, out):
        fd, temp = tempfile.mkstemp(dir=out.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(temp, target)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    return {"file": str(out), "archive": str(archive), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="只读采集全城快照（经 bridge_guard 白名单），落盘供 run_audit.py 使用")
    ap.add_argument("--save-id", required=True, help="存档唯一 ID（不要用城市显示名）")
    ap.add_argument("--run-id", required=True, help="本轮采集 ID")
    ap.add_argument("--revision", required=True, help="存档 revision，正整数；道路或地形改动后递增")
    ap.add_argument("--out", "-o", default=str(DEFAULT_OUT), help="快照输出路径")
    ap.add_argument("--brief", action="store_true", help="短暂停：自己停下游戏，读完马上恢复（须同时给 --lock-token）")
    ap.add_argument("--lock-token", help="--brief 用的 builder-ops 工单锁 token")
    args = ap.parse_args(argv)
    if args.brief != (args.lock_token is not None):
        ap.error("--brief 与 --lock-token 必须一起给")
    save_id, run_id, revision = clean_id(args.save_id), clean_id(args.run_id), clean_id(args.revision)
    if not save_id or not run_id:
        ap.error("--save-id 与 --run-id 不能为空")
    if not revision or not revision.isascii() or not revision.isdecimal() or int(revision) < 1:
        ap.error("--revision 必须是正整数")
    short = ShortPause(args.lock_token, save_id) if args.brief else None
    try:
        try:
            if short:
                short.pause()
            snapshot, receipt = capture(save_id=save_id, run_id=run_id, revision=revision,
                                        **({"fetch": short.fetch, "release": short.resume} if short else {}))
        finally:
            if short:
                short.resume()  # 采到一半出错、断线、Ctrl+C 也放开
        receipt.update(write_snapshot(snapshot, Path(args.out)))
    except BridgeUnavailable as exc:
        receipt = {"ok": False, "status": "BRIDGE_OFFLINE", "save_id": save_id, "run_id": run_id,
                   "revision": revision, "error": str(exc), "file": None,
                   "next": "确认游戏已载入城市且 CS2MCP 已启用；仍失联时用 run_audit.py --bridge-offline 走截图参谋降级"}
    except (bridge_guard.BridgeGuardError, sim_hold.HoldError) as exc:
        receipt = {"ok": False, "status": exc.code, "save_id": save_id, "run_id": run_id,
                   "revision": revision, "error": str(exc), "file": None}
    if short and short.report:
        receipt["simulation"] = short.report
    print(json.dumps(receipt, ensure_ascii=False, indent=1))
    if receipt["ok"]:
        return 0
    return 1 if receipt["status"] == "CAPTURED_INCOMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
