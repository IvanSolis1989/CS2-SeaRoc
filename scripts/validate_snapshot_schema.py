#!/usr/bin/env python3
"""validate_snapshot_schema.py — CS2MCP 快照 JSON 契约哨兵（源码对齐版）。

支持两种输入：
  1) schema_version >= 2 / 含 state+city_overview 的源码对齐快照：严格校验 vendor/cities-skylines-2-mcp
     的真实返回字段名与嵌套结构（state / city_overview / services / roads / buildings / terrain /
     gridmaps / road_graph / transit_lines / transit_stops / zoning / traffic / vehicles / budget / demand ...）。
  2) 旧版精简夹具（{"city":..., "roads":[...]}）：保留兼容校验，不阻断既有单元测试。

输出：ok/errors/warnings/schema_kind/detected_keys/source_blocks；源码对齐快照附带盲区口径提示。
"""
from __future__ import annotations
import argparse, sys
from math import inf
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import dump_json, load_json  # noqa: E402
import city_facts  # noqa: E402
import source_contract as sc  # noqa: E402

LEGACY_KNOWN = ["city", "roads", "edges", "nodes", "buildings", "zones", "stops", "lines", "utilities",
                "electricity", "finance", "budget", "demand", "terrain", "grid", "recycling", "garbage",
                "education", "demographics", "pollution"]

# Blocks that expose totalMatches/returned + a list array. Any count/array mismatch is a
# blocking COVERAGE_INCOMPLETE error (no warning-only truncation exceptions).
_COVERAGE_LIST_KEYS = {
    "roads": "roads", "buildings": "buildings", "transit_stops": "stops", "transit_lines": "lines",
    "map_tiles": "tiles", "objects": "objects", "notifications": "notifications",
    "prefabs": "prefabs", "zones": "zones",
}


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_finite_num(v) -> bool:
    return _is_num(v) and abs(v) <= sys.float_info.max


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_full_count(counts, total: int) -> bool:
    return isinstance(counts, dict) and all(_is_int(v) for v in counts.values()) and sum(counts.values()) == total


def _full_city_road_graph_issue(roads: list, traffic, report: dict) -> str | None:
    # Unfiltered traffic.roadsInArea counts the same TrafficRoadQuery used by road_graph
    # before traffic volume/ranking filters. The graph count alone covers only its radius.
    if not isinstance(traffic, dict) or "area" not in traffic or traffic["area"] is not None:
        return "road_graph full coverage requires the unfiltered traffic response (traffic.area=null)"
    city_roads = traffic.get("roadsInArea")
    if not _is_int(city_roads) or city_roads < 0:
        return "road_graph full coverage requires a nonnegative integer traffic.roadsInArea"
    report["city_traffic_roads"] = city_roads

    entities: set[tuple[int, int]] = set()
    traffic_roads = 0
    for offset, edge in enumerate(roads):
        entity = edge.get("road") if isinstance(edge, dict) else None
        if not isinstance(entity, dict) or not all(_is_int(entity.get(k)) for k in ("index", "version")):
            return f"road_graph.roads[{offset}] requires an integer road entity index and version"
        entity_id = (entity["index"], entity["version"])
        if entity_id in entities:
            return f"road_graph.roads[{offset}] repeats road entity {entity_id}"
        entities.add(entity_id)

        # RoadGraph emits both values for Road components, and null for other networks.
        if "flowPercent" not in edge or "volume" not in edge:
            return f"road_graph.roads[{offset}] is missing the flowPercent/volume road classification fields"
        flow, volume = edge["flowPercent"], edge["volume"]
        if flow is None and volume is None:
            continue
        if not all(_is_num(value) and -inf < value < inf for value in (flow, volume)):
            return f"road_graph.roads[{offset}] requires numeric flowPercent/volume or both null for other networks"
        traffic_roads += 1

    report["graph_traffic_roads"] = traffic_roads
    if traffic_roads != city_roads:
        return (f"road_graph covers {traffic_roads} distinct traffic roads, but unfiltered "
                f"traffic.roadsInArea={city_roads}; whole-city traffic road coverage is unproven")
    return None


def _full_ground_pollution_issue(gridmaps: dict, terrain) -> str | None:
    ground = gridmaps.get("groundPollution")
    path = "gridmaps.groundPollution"
    if not isinstance(ground, dict):
        return f"{path} must be present as a grid object for full coverage"
    layer = ground.get("layer")
    if not isinstance(layer, str) or layer.lower() != "groundpollution":
        return f"{path}.layer must identify groundPollution"
    size = ground.get("textureSize")
    if not _is_int(size) or size <= 0:
        return f"{path}.textureSize must be a positive integer"
    world_min, world_max, cell_size = (ground.get(key) for key in ("worldMin", "worldMax", "cellSize"))
    if (not all(_is_finite_num(v) for v in (world_min, world_max, cell_size))
            or world_min >= world_max or cell_size <= 0):
        return f"{path} must have finite, increasing world bounds and positive cellSize"
    # The vendor uses the same world bounds for the gridmap and terrain APIs.
    if isinstance(terrain, dict) and (world_min, world_max) != (terrain.get("worldMin"), terrain.get("worldMax")):
        return f"{path} must share the terrain world bounds for full coverage"
    values = ground.get("values")
    if not isinstance(values, list) or len(values) != size * size or not all(_is_finite_num(v) for v in values):
        return f"{path}.values must contain textureSize^2 finite numbers"
    return None


def _check_coverage(data: dict, requested_scope: str | None = None) -> tuple[list[str], list[str], dict]:
    """Verify limit-style blocks, full required blocks + explicit coverage metadata (fail-closed).

    - Every present limit-list block must expose count metadata (totalMatches/returned;
      notifications may use vendor field total) and consistent list length. Missing count
      metadata is COVERAGE_INCOMPLETE, never silently skipped.
    - road_graph must expose roadsMatched and match len(road_graph.roads). For FULL,
      distinct traffic roads must also match the unfiltered traffic.roadsInArea count.
      This only verifies coverage of the traffic road query, separate from other networks.
    - FULL scope (declared or requested) must include every block in
      source_contract.FULL_REQUIRED_BLOCKS; a missing block is a blocking
      COVERAGE_INCOMPLETE error and can never be excused by self-declared coverage.complete=true.
    - Matching counts alone do NOT prove full-city completeness. Explicit metadata is required:
      coverage={scope:"full"|"area"|"sample", complete:bool}, or top-level
      coverage_scope/coverage_complete. coverage metadata is only a range declaration, not a
      completeness proof. Only scope=full + complete=true + all required checks yields OK;
      area/sample are diagnostic-only and never obtain full-city coverage/build inheritance.
    """
    cov_errors: list[str] = []
    cov_warnings: list[str] = []
    issues: list[dict] = []
    blocks_report: dict[str, dict] = {}

    def fail(detail: str, block: str | None = None) -> None:
        cov_errors.append(f"{sc.COVERAGE_INCOMPLETE}: {detail}")
        issue: dict = {"code": sc.COVERAGE_INCOMPLETE, "detail": detail}
        if block is not None:
            issue["block"] = block
        issues.append(issue)

    for block, arr_key in _COVERAGE_LIST_KEYS.items():
        if block not in data:
            continue
        blk = data.get(block)
        if not isinstance(blk, dict):
            entry = {"complete": False, "array_key": arr_key,
                     "detail": "block must be an object exposing coverage counts"}
            blocks_report[block] = entry
            fail(f"{block} must be object exposing totalMatches/returned and {arr_key}[] "
                 f"(got {type(blk).__name__})", block)
            continue
        if block == "notifications" and "totalMatches" not in blk:
            # Vendor cs2_notifications exposes total/returned (not totalMatches).
            total_field = "total"
            tm = blk.get("total")
        else:
            total_field = "totalMatches"
            tm = blk.get("totalMatches")
        ret = blk.get("returned")
        arr = blk.get(arr_key)
        arr_len = len(arr) if isinstance(arr, list) else None
        entry = {
            "totalMatches": tm,
            "total_field": total_field,
            "returned": ret,
            "array_key": arr_key,
            "array_len": arr_len,
            "complete": True,
        }
        detail = None
        missing = []
        if tm is None:
            missing.append(total_field)
        if ret is None:
            missing.append("returned")
        if missing:
            detail = (f"{block} missing count metadata ({'/'.join(missing)}); cannot prove coverage "
                      f"(must expose {total_field} and returned)")
        elif arr_len is None:
            detail = f"{block}.{arr_key} must be an array to prove coverage (total={tm}, returned={ret})"
        elif not _is_int(tm):
            detail = f"{block}.{total_field} must be integer (got {tm!r})"
        elif not _is_int(ret):
            detail = f"{block}.returned must be integer (got {ret!r})"
        elif tm != ret and block == "notifications" and ret == arr_len and _is_full_count(blk.get("countsByType"), tm):
            # 图标明细单次最多 500 条且不能分页，但总数和分类计数覆盖全城；体检只用计数。
            entry["items_truncated"] = True
        elif tm != ret:
            detail = f"{block}.{total_field}={tm} != returned={ret} (array_len={arr_len}); result truncated"
        elif ret != arr_len:
            detail = f"{block}.returned={ret} != len({block}.{arr_key})={arr_len}"
        elif tm != arr_len:
            detail = f"{block}.{total_field}={tm} != len({block}.{arr_key})={arr_len}"
        if detail:
            entry["complete"] = False
            entry["detail"] = detail
            fail(detail, block)
        blocks_report[block] = entry

    if "road_graph" in data:
        rg = data.get("road_graph")
        if not isinstance(rg, dict):
            blocks_report["road_graph"] = {"complete": False,
                                           "detail": "road_graph must be object with roadsMatched/roads"}
            fail("road_graph must be object exposing roadsMatched/roads", "road_graph")
        else:
            matched = rg.get("roadsMatched")
            roads_list = rg.get("roads")
            actual = len(roads_list) if isinstance(roads_list, list) else None
            entry = {"roadsMatched": matched, "array_len": actual, "complete": True}
            detail = None
            if matched is None:
                detail = "road_graph missing roadsMatched metadata; cannot prove graph coverage"
            elif not _is_int(matched):
                detail = f"road_graph.roadsMatched must be integer (got {matched!r})"
            elif actual is None:
                detail = "road_graph.roads must be an array to prove coverage"
            elif matched != actual:
                detail = (f"road_graph.roadsMatched={matched} != len(road_graph.roads)={actual}; "
                          "graph truncated or inconsistent")
            if detail:
                entry["complete"] = False
                entry["detail"] = detail
                fail(detail, "road_graph")
            blocks_report["road_graph"] = entry

    if "production" in data and data.get("production") is not None:
        prod_blk = data.get("production")
        if not isinstance(prod_blk, dict):
            blocks_report["production"] = {"complete": False,
                                           "detail": "production must be object exposing count/resources"}
            fail("production must be object exposing count and resources[]", "production")
        else:
            count = prod_blk.get("count")
            plist = prod_blk.get("resources")
            actual = len(plist) if isinstance(plist, list) else None
            entry = {"count": count, "array_key": "resources", "array_len": actual, "complete": True}
            detail = None
            if "count" not in prod_blk or count is None:
                detail = "production missing count metadata; cannot prove coverage"
            elif not _is_int(count):
                detail = f"production.count must be integer (got {count!r})"
            elif actual is None:
                detail = "production.resources must be an array to prove coverage"
            elif count != actual:
                detail = f"production.count={count} != len(production.resources)={actual}; result truncated"
            if detail:
                entry["complete"] = False
                entry["detail"] = detail
                fail(detail, "production")
            blocks_report["production"] = entry

    # ---- Explicit coverage metadata contract (full | area | sample + complete bool) ----
    cov_raw = data.get("coverage")
    scope_candidates: list[tuple[str, object]] = []
    complete_candidates: list[tuple[str, object]] = []
    if cov_raw is not None and not isinstance(cov_raw, dict):
        fail(f"coverage metadata must be object {{scope:'full'|'area'|'sample', complete:true|false}} "
             f"(got {type(cov_raw).__name__})", "coverage")
    elif isinstance(cov_raw, dict):
        if "scope" in cov_raw:
            scope_candidates.append(("coverage.scope", cov_raw.get("scope")))
        if "coverage_scope" in cov_raw:
            scope_candidates.append(("coverage.coverage_scope", cov_raw.get("coverage_scope")))
        if "complete" in cov_raw:
            complete_candidates.append(("coverage.complete", cov_raw.get("complete")))
        if "coverage_complete" in cov_raw:
            complete_candidates.append(("coverage.coverage_complete", cov_raw.get("coverage_complete")))
    if "coverage_scope" in data:
        scope_candidates.append(("coverage_scope", data.get("coverage_scope")))
    if "coverage_complete" in data:
        complete_candidates.append(("coverage_complete", data.get("coverage_complete")))

    scope_norm: str | None = None
    for src, val in scope_candidates:
        if not isinstance(val, str) or val.strip().lower() not in sc.COVERAGE_SCOPES:
            fail(f"coverage scope from {src}={val!r} invalid (must be one of full|area|sample)", "coverage")
            continue
        nv = val.strip().lower()
        if scope_norm is not None and nv != scope_norm:
            fail(f"conflicting coverage scope metadata: {src}={nv!r} != {scope_norm!r}", "coverage")
            continue
        scope_norm = nv
    if not scope_candidates:
        fail("missing explicit coverage metadata: require coverage={scope:'full'|'area'|'sample', "
             "complete:true|false} or top-level coverage_scope/coverage_complete", "coverage")

    complete_decl: bool | None = None
    for src, val in complete_candidates:
        if not isinstance(val, bool):
            fail(f"coverage complete from {src}={val!r} must be explicit boolean true|false", "coverage")
            continue
        if complete_decl is not None and val != complete_decl:
            fail(f"conflicting coverage complete metadata: {src}={val!r} != {complete_decl!r}", "coverage")
            continue
        complete_decl = val
    if not complete_candidates:
        fail("missing explicit coverage complete metadata (coverage.complete must be boolean true|false)",
             "coverage")

    if scope_norm == "full":
        if complete_decl is not True:
            fail(f"coverage scope='full' requires complete=true (got {complete_decl!r})", "coverage")
    elif scope_norm in ("area", "sample"):
        fail(f"coverage scope='{scope_norm}' is {scope_norm} diagnostic only; "
             "full-city coverage requires scope='full' and complete=true", "coverage")
    req_norm: str | None = None
    if requested_scope is not None:
        req_norm = requested_scope.strip().lower() if isinstance(requested_scope, str) else None
        if req_norm not in sc.COVERAGE_SCOPES:
            fail(f"requested coverage scope={requested_scope!r} invalid (must be full|area|sample)", "coverage")
        elif scope_norm is not None and req_norm != scope_norm:
            fail(f"coverage scope mismatch: declared={scope_norm!r} != required={req_norm!r}", "coverage")

    # Full scope is NOT "check whatever blocks happen to exist": every required business
    # block must be present. Self-declared coverage.complete=true never bypasses this gate.
    missing_blocks: list[str] = []
    if scope_norm == "full" or req_norm == "full":
        for block in sc.FULL_REQUIRED_BLOCKS:
            if block not in data or data.get(block) is None:
                missing_blocks.append(block)
                fail(
                    f"missing required full-coverage block '{block}'; full scope requires all "
                    f"{len(sc.FULL_REQUIRED_BLOCKS)} business blocks ({', '.join(sc.FULL_REQUIRED_BLOCKS)})",
                    block,
                )
        graph_report = blocks_report.get("road_graph")
        if graph_report and graph_report["complete"]:
            detail = _full_city_road_graph_issue(data["road_graph"]["roads"], data.get("traffic"), graph_report)
            if detail:
                graph_report.update(complete=False, detail=detail)
                fail(detail, "road_graph")
        gridmaps = data.get("gridmaps")
        if isinstance(gridmaps, dict):
            detail = _full_ground_pollution_issue(gridmaps, data.get("terrain"))
            if detail:
                fail(detail, "gridmaps")

    coverage_complete = not cov_errors and scope_norm == "full" and complete_decl is True
    status = sc.COVERAGE_OK if coverage_complete else sc.COVERAGE_INCOMPLETE
    report = {
        "complete": coverage_complete,
        "status": status,
        "scope": scope_norm,
        "declared_complete": complete_decl,
        "diagnostic_only": scope_norm in ("area", "sample"),
        "full_city": coverage_complete,
        "required_blocks": list(sc.FULL_REQUIRED_BLOCKS),
        "missing_blocks": missing_blocks,
        "metadata_is_scope_declaration_only": True,
        "metadata_proves_completeness": False,
        "issues": issues,
        "blocks": blocks_report,
        "contract": ("coverage={scope:'full'|'area'|'sample', complete:bool} or top-level "
                     "coverage_scope/coverage_complete; full requires scope=full+complete=true+all "
                     "FULL_REQUIRED_BLOCKS and verified coverage of the traffic road query; "
                     "metadata is only a range declaration"),
    }
    return cov_errors, cov_warnings, report


def _check_source(data: dict) -> tuple[list[str], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    allowed_top = set(sc.SOURCE_TOP_KEYS) | set(sc.SNAPSHOT_METADATA_KEYS)
    unknown_top = sorted(k for k in data.keys() if k not in allowed_top)
    for key in unknown_top:
        errors.append(
            f"UNKNOWN_TOP_LEVEL_FIELD: {key} is not an allowlisted SOURCE_TOP_KEYS block or snapshot metadata key"
        )
    blocks = [k for k in sc.SOURCE_TOP_KEYS if k in data]
    if not isinstance(data.get("state"), dict):
        errors.append("source_aligned missing state object (cs2_game_state)")
    else:
        st = data["state"]
        for key in ("gameMode", "isLoading", "cityLoaded", "cityName"):
            if key not in st:
                errors.append(f"state missing field {key}")
        if st.get("simulation") is not None and not isinstance(st["simulation"], dict):
            errors.append("state.simulation must be object")
    if not isinstance(data.get("city_overview"), dict):
        errors.append("source_aligned missing city_overview object (cs2_city_overview)")
    else:
        ov = data["city_overview"]
        for key in ("cityName", "population", "money"):
            if key not in ov:
                errors.append(f"city_overview missing field {key}")
        for key in ("population", "money"):
            if key in ov and not _is_num(ov[key]):
                errors.append(f"city_overview.{key} must be number")
    if len(blocks) < 3 and not errors:
        errors.append("source_aligned snapshot has too few source tool blocks (need state+city_overview+data)")

    def obj(key: str, required: tuple[str, ...] = ()):
        v = data.get(key)
        if key in data and not isinstance(v, dict):
            errors.append(f"{key} must be object")
            return None
        if isinstance(v, dict):
            for rk in required:
                if rk not in v:
                    errors.append(f"{key} missing field {rk}")
        return v if isinstance(v, dict) else None

    budget = obj("budget", ("totalIncome", "totalExpenses", "balance"))
    if budget is not None:
        for k in ("income", "expenses"):
            if k in budget and not isinstance(budget[k], dict):
                errors.append(f"budget.{k} must be object")
    demand = obj("demand", ("residential", "commercial", "industrial", "office"))
    if demand is not None:
        for k in ("residential", "commercial", "industrial", "office"):
            if k in demand and not isinstance(demand[k], dict):
                errors.append(f"demand.{k} must be object")
    services = obj("services")
    if services is not None:
        # GetServices returns all three objects together, even when readings are zero.
        for key, fields in (
            ("electricity", ("production", "consumption", "fulfilledConsumption", "batteryCharge",
                             "batteryCapacity", "import", "export")),
            ("water", ("freshCapacity", "freshConsumption", "sewageCapacity", "sewageConsumption",
                       "freshImport", "freshExport", "sewageExport")),
            ("garbage", ("accumulationRate",)),
        ):
            path = f"services.{key}"
            block = services.get(key)
            if not isinstance(block, dict):
                errors.append(f"{path} must be object")
                continue
            for field in fields:
                if field not in block:
                    errors.append(f"{path} missing field {field}")
                    continue
                value = block[field]
                if not _is_finite_num(value):
                    errors.append(f"{path}.{field} must be finite number")
    sbi = obj("service_budgets")
    if sbi is not None:
        if "services" not in sbi:
            errors.append("service_budgets missing field services")
        else:
            svc_list = sbi.get("services")
            if not isinstance(svc_list, list):
                errors.append(
                    "service_budgets.services must be array (vendor cs2_service_budgets returns array "
                    f"of service objects; source-aligned rejects {type(svc_list).__name__} form)"
                )
            else:
                for i, item in enumerate(svc_list[:20]):
                    need = {"name", "budgetPercent", "efficiencyPercent", "estimatedUpkeep", "buildings"}
                    if not isinstance(item, dict) or not need <= set(item):
                        errors.append(f"service_budgets.services[{i}] missing source fields {sorted(need)}")
                        break
    labor = obj("labor")
    if labor is not None:
        for f in ("employed", "unemploymentRate", "jobs", "ageStructure"):
            if f not in labor:
                errors.append(f"labor missing field {f}")
        if "ageStructure" in labor and not isinstance(labor["ageStructure"], dict):
            errors.append("labor.ageStructure must be object")
    roads = obj("roads")
    if roads is not None:
        if not isinstance(roads.get("roads"), list):
            errors.append("roads.roads must be array")
        else:
            for i, r in enumerate(roads["roads"][:20]):
                if not isinstance(r, dict) or not {"entity", "prefab", "start", "end", "length"} <= set(r):
                    errors.append(f"roads.roads[{i}] missing source fields (entity/prefab/start/end/length)")
                    break
    buildings = obj("buildings")
    if buildings is not None:
        if not isinstance(buildings.get("buildings"), list):
            errors.append("buildings.buildings must be array")
        else:
            for i, b in enumerate(buildings["buildings"][:20]):
                if not isinstance(b, dict) or not {"entity", "prefab", "position"} <= set(b):
                    errors.append(f"buildings.buildings[{i}] missing source fields (entity/prefab/position)")
                    break
    terrain = obj("terrain")
    if terrain is not None:
        for f in ("resolution", "worldMin", "worldMax", "cellSize", "heights", "waterDepths"):
            if f not in terrain:
                errors.append(f"terrain missing field {f}")
        res = terrain.get("resolution")
        if isinstance(res, int) and res > 0:
            for f in ("heights", "waterDepths"):
                if isinstance(terrain.get(f), list) and len(terrain[f]) != res * res:
                    errors.append(f"terrain.{f} length must be resolution^2={res*res}")
        for f in ("heights", "waterDepths"):
            values = terrain.get(f)
            if not isinstance(values, list):
                if f in terrain:
                    errors.append(f"terrain.{f} must be array")
                continue
            missing = next((i for i, v in enumerate(values) if not _is_finite_num(v)), None)
            if missing is not None:
                errors.append(f"terrain.{f}[{missing}] must be a finite number (got {values[missing]!r})")
    gm = obj("gridmaps")
    if gm is not None:
        if not gm:
            errors.append("gridmaps must contain at least one layer grid")
        for layer, payload in gm.items():
            if not isinstance(payload, dict):
                errors.append(f"gridmaps.{layer} must be object")
                continue
            for f in ("textureSize", "worldMin", "worldMax", "cellSize", "values"):
                if f not in payload:
                    errors.append(f"gridmaps.{layer} missing field {f}")
            ts = payload.get("textureSize")
            if isinstance(ts, int) and ts > 0 and isinstance(payload.get("values"), list) and len(payload["values"]) != ts * ts:
                errors.append(f"gridmaps.{layer}.values length must be textureSize^2={ts*ts}")
    for graph in ("road_graph", sc.RAIL_GRAPH_BLOCK):
        rg = obj(graph)
        if rg is None:
            continue
        if not isinstance(rg.get("roads"), list) or not isinstance(rg.get("junctions"), list):
            errors.append(f"{graph} must contain roads[] and junctions[] arrays")
        else:
            for i, r in enumerate(rg["roads"][:20]):
                need = {"road", "prefab", "startNode", "endNode", "start", "end", "length"}
                if not isinstance(r, dict) or not need <= set(r):
                    errors.append(f"{graph}.roads[{i}] missing source fields {sorted(need)}")
                    break
            for i, n in enumerate(rg["junctions"][:20]):
                need = {"node", "position", "roadsConnected", "segmentsConnected", "trafficLights"}
                if not isinstance(n, dict) or not need <= set(n):
                    errors.append(f"{graph}.junctions[{i}] missing source fields {sorted(need)}")
                    break
            # road_graph 的条数由覆盖率检查核对。
            if graph != "road_graph" and rg.get("roadsMatched") != len(rg["roads"]):
                errors.append(f"{graph}.roadsMatched={rg.get('roadsMatched')!r} != len({graph}.roads)={len(rg['roads'])}")
    for key, sub in (("transit_stops", "stops"), ("transit_lines", "lines"), ("districts", "districts"),
                     ("notifications", "notifications"), ("policies", "policies")):
        o = obj(key)
        if o is not None and not isinstance(o.get(sub), list):
            errors.append(f"{key}.{sub} must be array")
    traffic = obj("traffic")
    if traffic is not None:
        for f in ("cityTrafficFlowPercent", "cityTrafficVolume", "bottlenecks", "worstRoads"):
            if f not in traffic:
                errors.append(f"traffic missing field {f}")
    vehicles = obj("vehicles", ("drivingVehicles", "byType", "deadlocks"))
    if vehicles is not None:
        stopped = vehicles.get("stoppedVehicles")
        if not _is_int(stopped) or stopped < 0:
            warnings.append("vehicles.stoppedVehicles unavailable: expected a non-negative integer for observation")
    zoning = obj("zoning")
    if zoning is not None:
        for f in ("scope", "zonableCells", "zonedCells", "byZone"):
            if f not in zoning:
                errors.append(f"zoning missing field {f}")
    prod = obj("production")
    if prod is not None:
        prod_res = prod.get("resources")
        if not isinstance(prod_res, list):
            errors.append("production.resources must be array")
        else:
            if "count" not in prod:
                errors.append("production missing field count")
            elif not _is_int(prod.get("count")):
                errors.append(f"production.count must be integer (got {prod.get('count')!r})")
            elif prod.get("count") != len(prod_res):
                errors.append(f"production.count={prod.get('count')} != len(production.resources)={len(prod_res)}")
    res_blk = obj("resources")
    if res_blk is not None:
        for f in ("resource", "resolution", "worldMin", "worldMax", "cellSize", "values"):
            if f not in res_blk:
                errors.append(f"resources missing field {f}")
        rres = res_blk.get("resolution")
        if isinstance(rres, int) and rres > 0 and isinstance(res_blk.get("values"), list):
            if len(res_blk["values"]) != rres * rres:
                errors.append(f"resources.values length must be resolution^2={rres*rres}")
        if "clusters" in res_blk and not isinstance(res_blk.get("clusters"), list):
            errors.append("resources.clusters must be array")
    if sc.CITY_FACTS_BLOCK in data:
        facts = data[sc.CITY_FACTS_BLOCK]
        errors.extend(city_facts.validate_block(facts))
        state_frame = ((data.get("state") or {}).get("simulation") or {}).get("frameIndex")
        if isinstance(facts, dict) and facts.get("frameIndex") != state_frame:
            errors.append(f"{sc.CITY_FACTS_BLOCK}.frameIndex={facts.get('frameIndex')!r} differs from "
                          f"state.simulation.frameIndex={state_frame!r}")
    if sc.PANEL_READINGS_BLOCK in data:
        panels, facts = data[sc.PANEL_READINGS_BLOCK], data.get(sc.CITY_FACTS_BLOCK)
        errors.extend(city_facts.validate_panel_block(panels))
        state_frame = ((data.get("state") or {}).get("simulation") or {}).get("frameIndex")
        for key, where, expected in (("frameIndex", "state.simulation", state_frame),
                                     *((k, sc.CITY_FACTS_BLOCK, facts.get(k))
                                       for k in ("gameVersion", "bridgeVersion") if isinstance(facts, dict))):
            if isinstance(panels, dict) and panels.get(key) != expected:
                errors.append(f"{sc.PANEL_READINGS_BLOCK}.{key}={panels.get(key)!r} differs from {where}.{key}={expected!r}")
    if sc.BRIDGE_READINGS_BLOCK in data:
        # 只给体检提醒和规划局用：结构坏了记警告，不改变完整性和开工门禁。
        readings = data[sc.BRIDGE_READINGS_BLOCK]
        if not isinstance(readings, dict) or not all(isinstance(value, dict) for value in readings.values()):
            warnings.append(f"{sc.BRIDGE_READINGS_BLOCK} must be an object of objects; unreadable parts are ignored")
    tiles_blk = obj("map_tiles", ("tiles",))
    if tiles_blk is not None and isinstance(tiles_blk.get("tiles"), list):
        for i, tile in enumerate(tiles_blk["tiles"]):
            bounds = tile.get("bounds") if isinstance(tile, dict) else None
            if (not isinstance(bounds, dict) or not isinstance(tile.get("owned"), bool)
                    or not all(_is_finite_num(bounds.get(k)) for k in ("minX", "minZ", "maxX", "maxZ"))):
                errors.append(f"map_tiles.tiles[{i}] requires boolean owned and numeric bounds")
                break
    maps = obj("resource_maps")
    for kind, grid in (maps or {}).items():
        res = grid.get("resolution") if isinstance(grid, dict) else None
        values = grid.get("values") if isinstance(grid, dict) else None
        if not _is_int(res) or res < 1 or not isinstance(values, list) or len(values) != res * res:
            errors.append(f"resource_maps.{kind} requires resolution and resolution^2 values")
    specialized = obj("specialized_areas")
    for key in ("placeholders", "existingAreas"):
        items = (specialized or {}).get(key, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            errors.append(f"specialized_areas.{key} must be an array of objects")
    outside = obj("outside_connections", ("count", "items"))
    if outside is not None:
        items = outside.get("items")
        if not isinstance(items, list) or outside.get("count") != len(items):
            errors.append("outside_connections.items must be an array of length count")
        else:
            for i, item in enumerate(items):
                pos = item.get("position") if isinstance(item, dict) else None
                if (not isinstance(pos, dict) or not all(_is_finite_num(pos.get(k)) for k in ("x", "z"))
                        or not isinstance(item.get("types"), list)):
                    errors.append(f"outside_connections.items[{i}] requires types[] and position x/z")
                    break
    # optional blocks warnings
    for key in ("taxes", "statistics", "gridmaps", "road_graph", "transit_stops", "transit_lines"):
        if key not in data:
            warnings.append(f"optional source block not captured: {key}")
    return errors, warnings, blocks


def validate(data, scope=None, coverage_scope=None) -> dict:
    """Validate snapshot schema + coverage contract.

    Optional scope/coverage_scope declares the REQUIRED coverage scope (e.g. run_audit passes
    scope="full"); it never supplies missing coverage metadata and must match declared metadata.
    """
    requested_scope = scope if scope is not None else coverage_scope
    if not isinstance(data, dict):
        return {
            "ok": False, "errors": ["root must be object"], "warnings": [], "schema_kind": "invalid",
            "schema_ok": False,
            "status": sc.COVERAGE_INCOMPLETE,
            "coverage_scope": None, "coverage_complete": False,
            "coverage_status": sc.COVERAGE_INCOMPLETE, "full_city_coverage": False,
            "diagnostic_only": False,
            "required_blocks": list(sc.FULL_REQUIRED_BLOCKS),
            "missing_blocks": list(sc.FULL_REQUIRED_BLOCKS),
            "coverage": {"complete": False, "status": sc.COVERAGE_INCOMPLETE, "scope": None,
                         "diagnostic_only": False, "full_city": False, "issues": [],
                         "required_blocks": list(sc.FULL_REQUIRED_BLOCKS),
                         "missing_blocks": list(sc.FULL_REQUIRED_BLOCKS)},
            "error_codes": ["INVALID_ROOT"],
        }
    if sc.is_source_aligned(data):
        schema_errors, schema_warnings, blocks = _check_source(data)
        cov_errors, cov_warnings, cov_report = _check_coverage(data, requested_scope=requested_scope)
        errors = schema_errors + cov_errors
        warnings = schema_warnings + cov_warnings
        missing_blocks = list(cov_report.get("missing_blocks") or [])
        schema_ok = not schema_errors and not missing_blocks
        coverage_complete = bool(cov_report["complete"]) and not schema_errors and not missing_blocks
        if not coverage_complete and cov_report.get("complete"):
            cov_report["complete"] = False
            cov_report["full_city"] = False
            cov_report["status"] = sc.COVERAGE_INCOMPLETE
            detail = ("schema errors prevent full-coverage endorsement: "
                      + "; ".join(str(e) for e in schema_errors[:3]))
            if len(schema_errors) > 3:
                detail += f" (+{len(schema_errors) - 3} more)"
            cov_report.setdefault("issues", []).append(
                {"code": sc.COVERAGE_INCOMPLETE, "detail": detail, "block": "schema"})
        cov_status = sc.COVERAGE_OK if coverage_complete else sc.COVERAGE_INCOMPLETE
        error_codes = []
        for msg in errors:
            if ":" in msg and msg.split(":", 1)[0].isupper() and " " not in msg.split(":", 1)[0]:
                error_codes.append(msg.split(":", 1)[0])
        if not coverage_complete:
            error_codes.append(sc.COVERAGE_INCOMPLETE)
        if missing_blocks:
            error_codes.append("MISSING_REQUIRED_BLOCK")
        blind = sc.matrix_summary()
        return {
            "ok": not errors, "errors": errors, "warnings": warnings,
            "schema_kind": "source_aligned", "source_blocks": blocks,
            "detected_keys": blocks[:12],
            "schema_ok": schema_ok,
            "coverage": cov_report,
            "required_blocks": list(cov_report.get("required_blocks") or sc.FULL_REQUIRED_BLOCKS),
            "missing_blocks": missing_blocks,
            "status": cov_status,
            "coverage_scope": cov_report.get("scope"),
            "coverage_complete": coverage_complete,
            "coverage_status": cov_status,
            "full_city_coverage": coverage_complete,
            "diagnostic_only": bool(cov_report.get("diagnostic_only")),
            "error_codes": sorted(set(error_codes)),
            "observability_policy": {
                "blind_total": blind["blind"],
                "unobserved_status": sc.UNOBSERVABLE,
                "note": "盲区字段禁填 0；体检脚本输出 UNOBSERVABLE_MANUAL_CHECK 并提示人工查看游戏内面板",
            },
        }
    # legacy schema compatibility: schema still executable, but legacy NEVER receives
    # source-aligned full-coverage endorsement (coverage_complete=false / LEGACY_UNVERIFIED).
    errors: list[str] = []
    warnings: list[str] = []
    if "city" not in data and "city_name" not in data:
        errors.append("missing city/city_name")
    if isinstance(data.get("city"), dict) and not any(k in data["city"] for k in ("name", "population", "money")):
        warnings.append("city object has no name/population/money")
    known = [k for k in LEGACY_KNOWN if k in data]
    if not known:
        errors.append("no known CS2MCP data keys found")
    if "city" in data and not isinstance(data["city"], (dict, str)):
        errors.append("city must be object or string")
    for k in ("demand", "utilities", "electricity", "finance", "budget", "terrain", "grid"):
        if k in data and not isinstance(data[k], (dict, list)):
            errors.append(f"{k} must be object/array")
    manual_fields = sc.legacy_manual_fields(data)
    if "service_budgets" in manual_fields:
        entry = manual_fields["service_budgets"]
        if entry.get("legacy_display_only"):
            warnings.append(
                "LEGACY_SERVICE_BUDGETS_DICT_UNVERIFIED: legacy service_budgets.services dict is "
                "display/summary compatibility only; vendor returns an array and dict must not be "
                "read as source-direct"
            )
    coverage = {
        "complete": False,
        "status": sc.LEGACY_UNVERIFIED,
        "scope": "legacy",
        "full_city": False,
        "diagnostic_only": True,
        "issues": [{
            "code": sc.LEGACY_UNVERIFIED,
            "detail": ("legacy schema snapshot is manually supplied/offline; not source-aligned, "
                       "full-city coverage cannot be verified"),
        }],
        "blocks": {},
        "required_blocks": list(sc.FULL_REQUIRED_BLOCKS),
        "missing_blocks": list(sc.FULL_REQUIRED_BLOCKS),
        "manual_supplied_unverified": manual_fields,
    }
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "schema_kind": "legacy", "detected_keys": known[:12],
            "schema_ok": not errors,
            "status": sc.LEGACY_UNVERIFIED,
            "coverage_scope": "legacy",
            "coverage_complete": False,
            "coverage_status": sc.LEGACY_UNVERIFIED,
            "full_city_coverage": False,
            "diagnostic_only": True,
            "legacy_unverified": True,
            "manual_supplied_unverified": manual_fields,
            "required_blocks": list(sc.FULL_REQUIRED_BLOCKS),
            "missing_blocks": list(sc.FULL_REQUIRED_BLOCKS),
            "coverage": coverage,
            "error_codes": []}


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 CS2MCP 快照 JSON 契约（源码对齐版，兼容旧夹具）")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    args = ap.parse_args(argv)
    res = validate(load_json(args.input))
    res["input"] = args.input or "stdin"
    dump_json(res, args.out)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
