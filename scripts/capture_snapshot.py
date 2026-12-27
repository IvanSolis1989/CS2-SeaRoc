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
      [--zoning-cells] [--high-voltage-edges]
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
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_facts  # noqa: E402
import definition_evidence  # noqa: E402
import sim_hold  # noqa: E402
import source_contract as sc  # noqa: E402
import validate_snapshot_schema  # noqa: E402
from _common import REPO_ROOT, clean_id, now_iso  # noqa: E402

COLLECTOR_VERSION = "1.0"
ROLE = "snapshot-analyst"
DEFAULT_OUT = REPO_ROOT / "logs" / "snapshot" / "raw_latest.json"
SWEEP_HALF_M = sc.SWEEP_HALF_M
MAX_CALLS = 5000
BRIEF_SWEEP_WORKERS = 4
BRIEF_NATIVE_PAUSE_VERSIONS = sim_hold.NATIVE_PAUSE_VERSIONS
MIN_TILE_HALF_M = sc.MIN_TILE_HALF_M
ROAD_GRAPH_LIMIT = sc.ROAD_GRAPH_LIMIT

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
    def __init__(self, fetch: Callable[..., dict[str, Any]] = guarded_fetch, *, sweep_workers: int = 1) -> None:
        self._fetch = fetch
        self.calls = 0
        self.sweep_workers = sweep_workers

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        self.calls += 1
        if self.calls > MAX_CALLS:
            raise CaptureError(f"请求次数超过上限 {MAX_CALLS}")
        return self._read(path, params)

    def _read(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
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
              check_page: Callable[[dict[str, Any], dict[str, Any]], None] | None = None, reserve_calls: int = 0,
              **extra: Any) -> dict[tuple[int, int], dict[str, Any]]:
        """用一组圆覆盖全图；某个圆命中数超过单次上限就把它的方块四分后重取。"""
        stack = sc.sweep_tiles(SWEEP_HALF_M, max_radius)
        found: dict[tuple[int, int], dict[str, Any]] = {}
        # 保持原来的深度优先合并顺序。只提前发独立圆的 GET，退出段落前等待全部在途读取。
        pool = (ThreadPoolExecutor(max_workers=self.sweep_workers)
                if self.sweep_workers > 1 and check_page is None else nullcontext())
        with pool as executor:
            prefetched: dict[tuple[float, float, float], Future[dict[str, Any]]] = {}
            while stack:
                tile = stack.pop()
                request = {**sc.sweep_circle(tile), "limit": limit, **extra}
                if tile not in prefetched:
                    remaining = MAX_CALLS - reserve_calls - self.calls
                    if reserve_calls and remaining <= 0:
                        raise CaptureError(f"{path} 扫描超过请求预算（预留 {reserve_calls} 次）")
                    slots = min(self.sweep_workers - len(prefetched), remaining)
                    if executor is not None and slots > 1:
                        for candidate in (tile, *reversed(stack[-(slots - 1):])):
                            if candidate in prefetched:
                                continue
                            params = {**sc.sweep_circle(candidate), "limit": limit, **extra}
                            prefetched[candidate] = executor.submit(self._read, path, params)
                            self.calls += 1
                if tile in prefetched:
                    page = prefetched.pop(tile).result()
                else:
                    page = self.get(path, **request)
                if check_page is not None:
                    check_page(page, request)
                items, matched = page.get(list_key), page.get(matched_key)
                if not isinstance(items, list) or not isinstance(matched, int):
                    raise CaptureError(f"{path} 缺少 {list_key} 或 {matched_key}")
                if matched > len(items):
                    cx, cz, h = tile
                    if h / 2 < MIN_TILE_HALF_M:
                        raise CaptureError(f"{path} 在 ({cx:.0f},{cz:.0f}) 附近无法继续细分")
                    stack.extend(sc.sweep_children(tile))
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
        roads = self.sweep(sc.ROAD_GRAPH_PATH, "roads", "roadsMatched", limit=ROAD_GRAPH_LIMIT, max_radius=sc.ROAD_GRAPH_RADIUS_M,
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


def _loaded_city_state(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("isLoading") or not state.get("cityLoaded"):
        raise BridgeUnavailable("游戏没有载入城市，或仍在加载存档")
    return state


def _live_state(collector: Collector) -> dict[str, Any]:
    try:
        state = collector.get("/state")
    except CaptureError as exc:
        raise BridgeUnavailable(str(exc)) from exc
    return _loaded_city_state(state)


def _frame(state: dict[str, Any]) -> Any:
    return (state.get("simulation") or {}).get("frameIndex")


def _observation_clock(state: dict[str, Any]) -> dict[str, Any]:
    sim, session = (state.get(key) for key in ("simulation", "session"))
    sim = sim if isinstance(sim, dict) else {}
    session = session if isinstance(session, dict) else {}
    return {"city_name": state.get("cityName"), "paused": sim.get("paused"), "frame": sim.get("frameIndex"),
            "load_identity": {key: session.get(key) for key in sc.CAPTURE_SESSION_FIELDS}}


def _voltage_observation_issue(before: dict[str, Any], after: dict[str, Any]) -> tuple[bool, str | None]:
    verified, different = sc.compare_capture_sessions(before["load_identity"], after["load_identity"])
    if different or before["city_name"] != after["city_name"]:
        return False, f"采集期间城市、读档身份或桥施工计数变化（{', '.join(different) or 'cityName'}）"
    if not isinstance(before["city_name"], str) or not before["city_name"].strip():
        return verified, "桥未声明已加载城市名称"
    if any(clock["paused"] is not True or type(clock["frame"]) is not int or clock["frame"] < 0
           for clock in (before, after)):
        return verified, "采集首尾必须明确暂停且有有效模拟帧号"
    if before["frame"] != after["frame"]:
        return verified, "采集期间模拟帧号变化"
    return verified, None


def _high_voltage_edges(collector: Collector, state: dict[str, Any]) -> dict[str, Any]:
    before = _observation_clock(state)
    query: dict[str, Any] = {"nets": "all", "query": sc.HIGH_VOLTAGE_QUERY, "limit": ROAD_GRAPH_LIMIT, "pages": []}
    block = {"status": sc.UNOBSERVABLE, "endpoint": sc.ROAD_GRAPH_PATH, "edges": None, "queries": [query],
             "scope": sc.high_voltage_scan_scope(),
             "prefab_names": list(sc.HIGH_VOLTAGE_PREFABS), "prefab_match": "case_insensitive_exact",
             "observation": {"start": before, "note": "采集期间应停止手工施工。桥施工计数不记录市长手工更改。"}}
    seen: dict[int, dict[str, Any]] = {}

    def check_page(page: dict[str, Any], request: dict[str, Any]) -> None:
        if not isinstance(page, dict):
            raise CaptureError("高压扫描响应缺 JSON 对象")
        area, note = page.get("area"), page.get("note")
        matched, rows = page.get("roadsMatched"), page.get("roads")
        count = len(rows) if isinstance(rows, list) else None
        summary = {"request": request, "area": area, "roadsMatched": matched, "returned": count,
                   "used": False, "edge_keys": []}
        query["pages"].append(summary)
        query.setdefault("note", note)
        if not sc.voltage_graph_declaration(note):
            raise CaptureError("桥响应未声明 nets=all 的中点选取范围")
        if page.get("stalenessWarning"):
            raise CaptureError(f"桥响应提示数据过期: {page['stalenessWarning']}")
        if not sc.sweep_area_matches(area, request):
            raise CaptureError("桥返回的扫描圆与请求不符")
        if (type(matched) is not int or matched < 0 or count != min(matched, request["limit"])
                or ("truncated" in page and page["truncated"] is not (matched > count))):
            raise CaptureError(f"桥返回计数不一致: roadsMatched={matched!r}, returned={count}")
        if matched > count:
            return  # 拆分后只使用完整子圆，父圆不作为覆盖证据。
        page_ids: set[int] = set()
        for row in rows:
            entity = row.get("road") if isinstance(row, dict) else None
            key = sc.voltage_edge_key(entity)
            if key is None:
                raise CaptureError("扫描页有无效的物理边 ID/version")
            edge_id, version = key
            prefab = row.get("prefab")
            if edge_id in page_ids or not isinstance(prefab, str) or sc.HIGH_VOLTAGE_QUERY.casefold() not in prefab.casefold():
                raise CaptureError("扫描页有重复的物理边 ID，或预制件不符合原查询")
            page_ids.add(edge_id)
            if not sc.high_voltage_prefab(prefab):
                continue
            fields = ("road", "prefab", "startNode", "endNode", "start", "end")
            if not sc.voltage_edge_endpoints_valid(row):
                raise CaptureError(f"物理边 {edge_id}:{version} 缺有效节点或坐标")
            edge = {key: row[key] for key in fields}
            if seen.setdefault(edge_id, edge) != edge:
                raise CaptureError(f"物理边 {edge_id} 在重叠圆内的版本或几何不一致")
            summary["edge_keys"].append({"index": edge_id, "version": version})
        summary["used"] = True

    try:
        _, start_issue = _voltage_observation_issue(before, before)
        if start_issue:
            raise CaptureError(start_issue)
        collector.sweep(sc.ROAD_GRAPH_PATH, "roads", "roadsMatched", limit=ROAD_GRAPH_LIMIT, max_radius=sc.ROAD_GRAPH_RADIUS_M,
                        check_page=check_page, entity_field="road", nets=query["nets"], query=query["query"],
                        reserve_calls=4)  # 后面还要复核建筑、道路、公交站数量及收尾帧。
        edges = list(seen.values())
        block.update(status="OBSERVED", edges=edges)
    except (CaptureError, BridgeUnavailable) as exc:
        block["error"] = str(exc)
    return block


def _count_changes(collector: Collector, snapshot: dict[str, Any]) -> list[str]:
    """复读采集结束时的原生总数，查暂停期间是否施工。"""
    changed = []
    for name, path in (("buildings", "/city/buildings"), ("roads", "/city/roads"), ("transit_stops", "/transit/stops")):
        before = (snapshot.get(name) or {}).get("totalMatches")
        after = collector.get(path, limit=1).get("totalMatches") if before is not None else None
        if after != before:
            changed.append(f"{name} {before} → {after}")
    return changed


def _road_membership_changes(snapshot: dict[str, Any]) -> list[str]:
    """对比已收到的两份道路清单，查总数相同但成员不一致的情况。"""
    road_rows = (snapshot.get("roads") or {}).get("roads")
    graph_rows = (snapshot.get("road_graph") or {}).get("roads")
    if not isinstance(road_rows, list) or not isinstance(graph_rows, list):
        raise CaptureError("道路清单或路网图缺少成员，无法对照")
    listed = {_entity_key(r, "entity") for r in road_rows}
    graph = {_entity_key(r, "road") for r in graph_rows if not r.get("partOfBuilding")}
    missing = graph - listed
    if missing:
        return [f"路网图里有 {len(missing)} 条路不在道路清单中"]
    return []


class ShortPause:
    """--brief：持工单锁自己停下游戏，读完马上恢复；report 是回执里的 simulation。"""

    def __init__(self, lock_token: str, save_id: str) -> None:
        self.lock_token, self.save_id = lock_token, save_id
        self.fetch = partial(guarded_fetch, role=bridge_guard.WRITER_ROLE, lock_token=lock_token)
        self.hold = sim_hold.Hold(self._call)
        self.since: float | None = None  # 发出暂停的时刻；恢复过了就清掉
        self.report: dict[str, Any] | None = None
        self.native = None
        self.stops: dict[str, Any] = {}
        self.original_definitions: int | None = None
        self.initial_tools: dict[str, Any] | None = None
        self.definition_baseline: dict[str, Any] | None = None
        self.definition_baseline_after: dict[str, Any] | None = None
        self.bridge_version: str | None = None
        self.scoped_definitions = False
        self.bridge_handshake: dict[str, Any] | None = None
        self.tools: dict[str, Any] | None = None
        self.tools_read = False
        self.last_state: dict[str, Any] | None = None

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

    def pause(self) -> dict[str, Any]:
        lock = bridge_guard.validate_work_order_lock(self.lock_token)
        if lock["save_id"] != self.save_id or lock["synthetic"]:
            raise sim_hold.HoldError("LOCK_MISMATCH", f"工单锁属于 {lock['save_id']}，不能替 {self.save_id} 停下游戏采集")
        state = _live_state(Collector(self.fetch))  # 没有城市或正在加载，一个写请求也不发
        simulation = state.get("simulation") or {}
        if "autoPauseTargetFrame" in simulation or "forcedPauseKnown" in simulation:
            # 先确认桥版本，原生定义基线留到双零停稳后采。
            import plan_executor as pe

            self.native = pe
            if simulation.get("paused") is not True:
                timer = simulation.get("autoPauseTargetFrame")
                if (type(timer) is not int or timer != 0 or simulation.get("forcedPauseKnown") is not True
                        or "forcedPause" not in simulation or simulation["forcedPause"] is not None
                        or any(type(simulation.get(key)) not in (float, int) or not 0 < simulation[key] <= 8
                               for key in ("selectedSpeed", "effectiveSpeed"))
                        or pe._loaded_identity(state) is None):
                    raise sim_hold.HoldError("PAUSE_OWNERSHIP_UNVERIFIED", "当前由界面、定时器或未知状态控制，未发送暂停或恢复")
                try:
                    collector = Collector(self.fetch)
                    ping = self.bridge_handshake = collector.get("/ping")
                    self.bridge_version = ping.get("version")
                    if (self.bridge_version == definition_evidence.NATIVE_WINDOW_BRIDGE_VERSION
                            and not definition_evidence.supports_native_window(ping)):
                        raise sim_hold.HoldError("BRIDGE_VERSION_UNVERIFIED", "当前 .17 桥未完整声明原生定义窗口能力，未发送暂停")
                    self.scoped_definitions = self.bridge_version in definition_evidence.BRIDGE_VERSIONS
                    if not self.scoped_definitions:
                        self.original_definitions = self._idle_definitions(collector.get("/build/tools/status"))
                except CaptureError:
                    pass  # 无基线时只能沿用全部残留为零的验收
        self.since = time.monotonic()
        try:
            self.hold.pause(state=state, require_zero_speed=self.scoped_definitions)
        except bridge_guard.BridgeAuthError:
            self.since = None  # 守卫没放行，暂停没有发出
            raise
        if self.native is None and self.hold.pause_observation is not None:
            import plan_executor as pe

            self.native = pe
        assert self.hold.paused_state is not None  # Hold 已核实两次相同的暂停帧号
        if self.hold.was_running and self.scoped_definitions:
            try:
                self.initial_tools = Collector(self.fetch).get("/build/tools/status", sample="cleanup")
                self.definition_baseline = definition_evidence.tool_baseline(self.initial_tools, state=self.hold.paused_state,
                                                                             handshake=self.bridge_handshake)
            except (CaptureError, BridgeUnavailable):
                pass  # 缺原生初始基线时允许留采集回执，禁止自动复速。
        return _loaded_city_state(self.hold.paused_state)

    @staticmethod
    def _idle_definitions(tools: dict[str, Any] | None) -> int | None:
        if not tools or tools.get("activeTool") != "DefaultToolSystem":
            return None
        watched = tools.get("tools")
        known = {"BridgeToolSystem", "BridgeRoadToolSystem", "BridgeTransitToolSystem", "BridgeAreaToolSystem"}
        if (not isinstance(watched, list) or len(watched) != len(known)
                or not all(isinstance(tool, dict) and isinstance(tool.get("tool"), str) and tool.get("active") is False
                           for tool in watched) or {tool["tool"] for tool in watched} != known):
            return None
        residue = tools.get("residue")
        definitions = residue.get("definitions") if isinstance(residue, dict) else None
        if type(definitions) is not int or definitions < 0:
            return None
        return definitions if sim_hold.tools_clear({**tools, "residue": {**residue, "definitions": 0}}) else None

    def observe_stops(self, state: dict[str, Any], vehicles: dict[str, Any],
                      take_facts: Callable[[], dict[str, Any]]) -> None:
        local = self.native.local_traffic_observe
        report = {"stop_lines": dict.fromkeys(local.STOP_FIELDS), "issues": []}
        self.stops = report
        frame = _frame(state)
        deadlocks = vehicles.get("deadlocks")
        vehicle_frame = vehicles.get("frameIndex", frame)
        count = deadlocks.get("count") if isinstance(deadlocks, dict) else None
        known = ("area" in vehicles and vehicles["area"] is None and type(vehicle_frame) is int and vehicle_frame == frame
                 and type(count) is int and count >= 0 and not vehicles.get("stalenessWarning")
                 and (count > 0 or deadlocks.get("items") == []))
        if known:
            report["stop_lines"]["deadlocks"] = count
        else:
            report["issues"].append("VEHICLE_STOP_LINE_UNVERIFIED")

        def notify() -> None:
            print(json.dumps({"code": "STOP_LINE", "frame": frame, "stop_lines": report["stop_lines"],
                              "deadlock_sample": report.get("deadlock_sample")}, ensure_ascii=False), file=sys.stderr)

        if known and count > 0:
            report["deadlock_sample"] = deadlocks.get("items")
            notify()
        facts = take_facts()
        utilities = {"stop_lines": dict.fromkeys(local.STOP_FIELDS), "issues": report["issues"]}
        local._read_stop_lines(lambda path, **_: {} if path == "/city/vehicles" else facts,
                               {"city_name": state.get("cityName"), "frame": frame}, utilities)
        utilities["stop_lines"].pop("deadlocks")
        report["stop_lines"].update(utilities["stop_lines"])
        report.update({key: utilities.get(key) for key in ("game_version", "bridge_version")})
        if any(type(value) is int and value > 0 for value in utilities["stop_lines"].values()):
            notify()

    def read_handoff_tools(self, collector: Collector) -> None:
        if (self.native and self.hold.was_running
                and (self.hold.pause_observation or {}).get("transition") == "ACTIVE_TO_SELECTED_PAUSE" and not self.tools_read
                and self.stops.get("stop_lines") and all(value == 0 for value in self.stops["stop_lines"].values())):
            self.tools_read = True
            try:
                params = {"sample": "cleanup"} if self.stops.get("bridge_version") in definition_evidence.BRIDGE_VERSIONS else {}
                self.tools = collector.get("/build/tools/status", **params)
            except (CaptureError, BridgeUnavailable) as exc:
                self.stops["issues"].append(f"TOOL_STATUS: {exc}")

    def _native_handoff(self, final: dict[str, Any] | None, *, capture_complete: bool, changed: bool) -> None:
        pe = self.native
        scene = pe._paused_scene(self.hold.paused_state, settled_speed=False)
        stops = self.stops.get("stop_lines") or {}
        if any(type(value) is int and value > 0 for value in stops.values()):
            raise sim_hold.HoldError("STOP_LINE", "已记录本次读到的原生故障，交由对应专项处置")
        if (changed or scene is None or pe._loaded_identity(self.hold.first_state) != scene[:3]
                or (self.hold.pause_observation or {}).get("transition") != "ACTIVE_TO_SELECTED_PAUSE"):
            raise sim_hold.HoldError("PAUSE_OWNERSHIP_UNVERIFIED", "已停现场与本次原生暂停归属尚未证实")
        facts_version = self.stops.get("bridge_version")
        if (not stops or any(value != 0 for value in stops.values()) or facts_version not in BRIEF_NATIVE_PAUSE_VERSIONS
                or self.bridge_version is not None and facts_version != self.bridge_version):
            raise sim_hold.HoldError("STOP_LINES_UNVERIFIED", "未证实同帧四项停手线均为零")
        check_after_failure = final is None and not self.tools_read
        if check_after_failure:
            collector = Collector(self.fetch)
            self.read_handoff_tools(collector)
        if check_after_failure:
            final = self.last_state = _live_state(collector)
        if facts_version in definition_evidence.BRIDGE_VERSIONS:
            self.definition_baseline_after = (definition_evidence.tool_baseline(self.tools, state=final, handshake=self.bridge_handshake)
                                              if final is not None else None)
            if (not definition_evidence.same_baseline(self.definition_baseline, self.definition_baseline_after)
                    or not definition_evidence.newer_sample(self.initial_tools, self.tools)):
                raise sim_hold.HoldError("TOOLS_NOT_CLEAR", "缺新鲜同帧原生定义基线，或工具、清场状态、基线内容已变")
        else:
            definitions = self._idle_definitions(self.tools)
            if definitions != 0 and (not capture_complete or definitions is None or definitions != self.original_definitions):
                raise sim_hold.HoldError("TOOLS_NOT_CLEAR", "工具、Temp、错误标记、清场状态或既有定义尚未核实")
        before, after = (_observation_clock(state)["load_identity"]
                         for state in (self.hold.first_state, final or {}))
        synced, differences = sc.compare_capture_sessions(before, after)
        if not synced or differences or pe._paused_scene(final) != scene:
            raise sim_hold.HoldError("PAUSE_SCENE_CHANGED", "载入、原帧、场景、双零速或界面暂停已变化")
        speed = pe._native_pause_speed(self.hold.pause_observation, scene, final)
        if speed is None:
            raise sim_hold.HoldError("PAUSE_OWNERSHIP_UNVERIFIED", "没有本次从运行到暂停的原生回执，或原停/定时器已介入")
        self.hold.speed = speed

    def resume(self, *, final: dict[str, Any] | None = None, capture_complete: bool = False,
               changed: bool = False) -> None:
        """可以重复调用。恢复失败只记进 report 和标准错误，不盖掉正在抛出的原错误。"""
        if self.since is None or not (self.hold.was_running or self.hold.since is not None):
            return
        self.last_state = final
        observation = self.hold.pause_observation
        try:
            if self.native and self.hold.was_running:
                try:
                    self._native_handoff(final, capture_complete=capture_complete, changed=changed)
                except (sim_hold.HoldError, BridgeUnavailable, CaptureError, bridge_guard.BridgeGuardError) as exc:
                    report = {"paused": ((self.last_state or {}).get("simulation") or {}).get("paused"), "restored": False,
                              "code": getattr(exc, "code", "PAUSE_HANDOFF_UNVERIFIED"), "note": str(exc)}
                else:
                    report = self.hold.restore()
                    report["restored"] = report["paused"] is False
            elif self.native:
                simulation = ((final or {}).get("simulation") or {})
                report = {"paused": simulation.get("paused"), "restored": False,
                          "note": "开始时已暂停，未发送恢复指令"}
            else:
                report = self.hold.restore()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
            report = {"paused": None, "error": f"恢复没有成功，游戏可能还停着，请在游戏里查看：{exc}"}
            print(report["error"], file=sys.stderr)
        if self.native:
            report.update(origin=self.hold.origin, pause_observation=observation, stop_observation=self.stops)
            if self.stops.get("bridge_version") in definition_evidence.BRIDGE_VERSIONS:
                report["definition_baseline"] = self.definition_baseline
                report["definition_baseline_after"] = self.definition_baseline_after
                if definition_evidence.supports_native_window(self.bridge_handshake):
                    for key, sample in (("definition_window_before", self.initial_tools), ("definition_window_after", self.tools)):
                        if window := definition_evidence.tool_window_proof(sample):
                            report[key] = window
            if self.last_state is not None:
                simulation = self.last_state.get("simulation") or {}
                report["last_state"] = {**_observation_clock(self.last_state), **{
                    key: simulation.get(key) for key in ("selectedSpeed", "effectiveSpeed", "forcedPause",
                                                         "forcedPauseKnown", "autoPauseTargetFrame")}}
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


def _buildings(collector: Collector) -> dict[str, Any]:
    return collector.listed("/city/buildings", "buildings", limit=500, sweep_path="/city/buildings/near", sweep_limit=300,
                            sweep_matched="matched", max_radius=1000.0, outside_query="Ruins")


def layout(fetch: Callable[..., dict[str, Any]] = guarded_fetch) -> dict[str, Any]:
    """只读现场的路、轨道和建筑，和全量快照同名同格式：按清单放地发送前核对有没有变过。"""
    collector = Collector(fetch)
    return {"road_graph": collector.road_graph(), sc.RAIL_GRAPH_BLOCK: collector.road_graph(nets="all", query="Track"),
            "buildings": _buildings(collector)}


def capture(*, save_id: str, run_id: str, revision: str, fetch: Callable[..., dict[str, Any]] = guarded_fetch,
            release: Callable[[], None] | None = None, zoning_cells: bool = False,
            high_voltage_edges: bool = False, paused_start: dict[str, Any] | None = None,
            sweep_workers: int = 1, brief: ShortPause | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 (快照, 回执)。桥接不可用时抛 BridgeUnavailable。release 在最后一次读取之后调用。"""
    started = time.monotonic()
    collector = Collector(fetch, sweep_workers=sweep_workers)
    state = _loaded_city_state(paused_start) if paused_start is not None else _live_state(collector)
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

    def take_facts() -> dict[str, Any]:
        take(sc.CITY_FACTS_BLOCK, lambda: collector.get("/city/facts", lists="true", limit=5000), required=False)
        return snapshot.get(sc.CITY_FACTS_BLOCK, {})

    native_brief = brief is not None and brief.native is not None
    if native_brief:
        take("vehicles", lambda: collector.get("/city/vehicles", limit=100))
        brief.observe_stops(state, snapshot.get("vehicles", {}), take_facts)
    for name, (path, params) in REQUIRED_SIMPLE.items():
        if not native_brief or name != "vehicles":
            take(name, lambda path=path, params=params: collector.get(path, **params))
    take("gridmaps", lambda: {layer: collector.get("/city/gridmap", layer=layer) for layer in GRID_LAYERS})
    take("roads", lambda: collector.listed("/city/roads", "roads", limit=500))
    take("buildings", lambda: _buildings(collector))
    take("road_graph", collector.road_graph)
    take("transit_stops", lambda: collector.listed("/transit/stops", "stops", limit=500))
    take("transit_lines", collector.transit_lines)
    lines = snapshot.get("transit_lines") or {}
    if (lines.get("totalMatches") or 0) > (lines.get("returned") or 0):
        problems.append("公交线路端点单次最多返回 200 条，只能按类型拆分，仍取不全；重采无效，需人工核对或合并线路")
    for name, (path, params) in OPTIONAL_SIMPLE.items():
        take(name, lambda path=path, params=params: collector.get(path, **params), required=False)
    if zoning_cells:  # 逐格区划很大，只有 compare_map.py 画划区对比时要
        take(sc.ZONING_CELLS_BLOCK, lambda: collector.get("/city/zoning/cells"), required=False)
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
    # 只有带城市事实分区的候选桥才有这个端点；旧桥返回 404，盲区照旧等人工确认。
    if not native_brief:
        take_facts()
    # 界面面板的读数，供 city_facts.py reconcile 对账；旧桥返回 404，照旧人工对表。
    take(sc.PANEL_READINGS_BLOCK, lambda: collector.get("/city/panels"), required=False)
    readings = _bridge_readings(collector, snapshot.get(sc.CITY_FACTS_BLOCK), failed, notes)
    if readings:
        snapshot[sc.BRIDGE_READINGS_BLOCK] = readings

    stale = [name for name, block in snapshot.items() if isinstance(block, dict) and block.get("stalenessWarning")]
    if stale:
        problems.append(f"读档后模拟还没跑够，{'、'.join(stale)} 可能是旧值；放开时间约 40 秒（1 倍速）再暂停重采")
    if high_voltage_edges:
        snapshot[sc.HIGH_VOLTAGE_EDGES_BLOCK] = _high_voltage_edges(collector, state)
    changed: list[str] = []
    edits_issue = None
    try:
        changed = _count_changes(collector, snapshot)
    except CaptureError as exc:
        edits_issue = f"无法复核采集期间是否施工：{exc}"

    def check_road_membership() -> None:
        nonlocal edits_issue
        if edits_issue is None:
            try:
                changed.extend(_road_membership_changes(snapshot))
            except CaptureError as exc:
                edits_issue = f"无法复核采集期间是否施工：{exc}"

    if native_brief:
        check_road_membership()
    if native_brief and not changed and not edits_issue:
        brief.read_handoff_tools(collector)
    end_state = _live_state(collector)
    before, after = _observation_clock(state), _observation_clock(end_state)
    _, session_changes = sc.compare_capture_sessions(before["load_identity"], after["load_identity"])
    if session_changes:
        problems.append(f"采集期间读档身份或桥施工计数变化（{', '.join(session_changes)}），请重新采集")
    if brief:
        brief.resume(final=end_state, capture_complete=not problems and not changed and edits_issue is None,
                     changed=bool(changed or edits_issue or session_changes))
    elif release:
        release()  # 原生数量和首尾帧号都读完了，之后只在本地校验和整理
    if not native_brief:
        check_road_membership()
    if changed and edits_issue is None:
        edits_issue = f"采集期间城市被改动（{'；'.join(changed)}），请暂停施工后重采"
    if edits_issue:
        problems.append(edits_issue)
    first, last = _frame(state), _frame(end_state)
    if end_state.get("cityName") != state.get("cityName"):
        problems.append("采集中途换了城市，请重新采集")
    elif first is None or first != last:
        problems.append(f"采集期间模拟在推进（帧 {first} → {last}），请先在游戏里暂停再重采")
    if high_voltage_edges:
        voltage = snapshot[sc.HIGH_VOLTAGE_EDGES_BLOCK]
        observation = voltage["observation"]
        observation["snapshot"] = {key: snapshot[key] for key in ("save_id", "run_id", "revision", "synthetic")}
        observation["end"] = after
        observation["load_identity_verified"], issue = _voltage_observation_issue(observation["start"], observation["end"])
        scan_issue = sc.high_voltage_scan_error(voltage) if voltage["status"] == "OBSERVED" else voltage.get("error")
        issue = "；".join(dict.fromkeys(filter(None, (scan_issue, issue, edits_issue))))
        if issue:
            voltage.update(status=sc.UNOBSERVABLE, edges=None, error=issue)
            failed.append(sc.HIGH_VOLTAGE_EDGES_BLOCK)
            notes.append(f"{sc.HIGH_VOLTAGE_EDGES_BLOCK}: {issue}")

    snapshot["coverage"] = {
        "scope": "full", "complete": not problems, "method": "adaptive_tiles",
        "start_frame": first, "end_frame": last, "calls": collector.calls, "problems": problems,
        "start_paused": before["paused"], "end_paused": after["paused"],
        "session_start": before["load_identity"], "session_end": after["load_identity"],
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
    if high_voltage_edges:
        name = sc.HIGH_VOLTAGE_EDGES_BLOCK
        receipt["counts"][name] = len(voltage["edges"]) if voltage["edges"] is not None else None
        receipt[name] = {"status": voltage["status"], "error": voltage.get("error"),
                         "load_identity_verified": voltage["observation"]["load_identity_verified"]}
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
    ap.add_argument("--zoning-cells", action="store_true", help="另存逐格区划（画划区对比图时用，快照会大很多）")
    ap.add_argument("--high-voltage-edges", action="store_true", help="另存扫描范围内的已知原版高压物理边")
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
            paused_start = short.pause() if short else None
            snapshot, receipt = capture(save_id=save_id, run_id=run_id, revision=revision, zoning_cells=args.zoning_cells,
                                        high_voltage_edges=args.high_voltage_edges,
                                        **({"fetch": short.fetch, "brief": short, "paused_start": paused_start,
                                            "sweep_workers": BRIEF_SWEEP_WORKERS} if short else {}))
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
