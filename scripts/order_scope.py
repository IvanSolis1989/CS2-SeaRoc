"""Assess the blockers that apply to a specific approved placement or pilot.

The full summary stays authoritative and unchanged. Only a scoped, same-load
native read can support a dispatch while that summary remains red.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import city_plan
import junction_review as jr
import local_traffic_admission as local_admission
import local_traffic_observe as local
import pilot_evidence as pilot
import road_utility_evidence as utility
import run_audit
import source_contract as sc
import work_order_lock
import zoning_pilot as zp
from _common import identity_of, load_json


TRAFFIC = "traffic_v_c_queue_lanes_speed"
BLIND = "UNOBSERVABLE_MANUAL_CHECK"
ABNORMAL = f"MANUAL_ABNORMAL:{TRAFFIC}"

# The initial scope covers a roadside CityPark03 and the approved low-density
# single-zone pilot. Neither adds or changes a highway, line, intake, power
# source, industrial process or extractive use. The network actually used by
# each site is checked separately through directed approaches and queue facts.
UNRELATED = frozenset({
    "aquifer_fertile_fishing_zones", "births_deaths_counts", "building_occupancy_households",
    "company_rent_profit_complaints", "downwind_weather_temperature", "freight_flow_paths",
    "highway_opening_exact_attributes", "import_dependence_exact_share", "infrastructure_skeleton_flags",
    "leisure_venue_capacity_visitors", "maintenance_cost_exact", "nonrenewable_remaining_depletion",
    "transit_daily_riders_capacity", "wellbeing_factor_breakdown", "winter_peak_solar_split",
})
# Retain the full system/service audits and local live outage readings. The
# blind source metrics stay unknown. Existing plan/site gates also still apply.
SYSTEM_AUDITS = {
    "education_capacity_enrollment": "service_coverage",
    "garbage_processing_backlog": "city_systems",
    "pollution_source_inventory": "city_systems",
    "service_actual_coverage_capacity": "service_coverage",
    "substation_loads_hv_ring_40mw": "city_systems",
    "water_intake_sewage_flow": "city_systems",
    "zoning_landuse_polygons": "buildable",
}


class ScopeRejected(RuntimeError):
    def __init__(self, code: str, reason) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


_ZONE_SEAL = object()


def _freeze(value: dict) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class ScopedZoneAdmission:
    """Process-local proof from the live checker. Nothing serialized can dispatch it."""

    def __init__(self, seal, record: dict, binding: dict, audit: dict) -> None:
        if seal is not _ZONE_SEAL:
            raise TypeError("Scoped zone admission requires live verification")
        self._record = _freeze(record)
        self._binding = _freeze(binding)
        self._audit_digest = self._digest(audit)

    @staticmethod
    def _digest(audit: dict) -> str:
        return hashlib.sha256(_freeze(audit).encode("utf-8")).hexdigest()

    @property
    def record(self) -> dict:
        return json.loads(self._record)

    def matches(self, audit: dict, binding: dict) -> bool:
        return self._binding == _freeze(binding) and self._audit_digest == self._digest(audit)


def _require(condition, code: str, reason) -> None:
    if not condition:
        raise ScopeRejected(code, reason)


def _identity(left: dict, right: dict, *, run: bool = True) -> bool:
    keys = ["save_id", "synthetic", "revision", *(["run_id"] if run else [])]
    a, b = identity_of(left), identity_of(right)
    return a["synthetic"] is False and b["synthetic"] is False and all(a[k] is not None and a[k] == b[k] for k in keys)


def _assessment(summary: dict, who: dict, *, allow_green: bool = False) -> dict:
    """Return auditable decisions about blockers that have a known evidence path."""
    code = "ORDER_SCOPE_AUDIT"
    _require(_identity(summary, who) and all(summary.get(k) is True for k in (
        "pipeline_ok", "identity_ok", "coverage_complete", "health_evaluated", "city_health_ok", "manual_clearance_ok"))
        and all(summary.get(k) is False for k in ("needs_user_confirmation", "tia_admission_denied", "geometry_manual_review_required"))
        and summary.get("mode") == "unlimited" and summary.get("audit_scope") == "full"
        and summary.get("build_scope") == "NORMAL" and summary.get("health_blockers") == [], code,
        "专项核验仍需同存档、运行和版本的正式完整健康体检；审批、数据或安全异常须先解决")
    blockers = summary.get("build_blockers")
    _require(isinstance(blockers, list) and (bool(blockers) or allow_green and summary.get("build_allowed") is True)
             and all(isinstance(b, str) for b in blockers), code,
             "无法识别正式体检的具体阻断")
    _require(all(b in (BLIND, ABNORMAL) or b.startswith("JAM_TOLERANCE_NOT_APPLIED:") and ABNORMAL in blockers
                 for b in blockers), code, {"unresolved": blockers})
    rows = summary.get("observability")
    _require(isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("metric"), str) for row in rows)
             and len({row["metric"] for row in rows}) == len(rows), code, "盲区体检没有逐项结果")
    blind = {row["metric"] for row in rows if row.get("status") == sc.UNOBSERVABLE}
    abnormal = [row for row in rows if row.get("status") == "MANUAL_ABNORMAL"]
    _require(bool(blind) == (BLIND in blockers) and (not abnormal if ABNORMAL not in blockers else
             len(abnormal) == 1 and abnormal[0]["metric"] == TRAFFIC and abnormal[0].get("confirmed_by") == "snapshot_reading"),
             code, "缺少逐项来源，或异常系人工认定/其他领域异常")
    steps = summary.get("steps") or {}
    _require(isinstance(steps, dict) and all(isinstance(step, dict) for step in steps.values()), code,
             "体检分项回执缺失或格式无效")
    unresolved = blind - UNRELATED - SYSTEM_AUDITS.keys() - {TRAFFIC}
    unresolved |= {name for name in blind & SYSTEM_AUDITS.keys()
                   if steps.get(SYSTEM_AUDITS[name], {}).get("status") != "OK"
                   or steps[SYSTEM_AUDITS[name]].get("ok") is not True}
    _require(not unresolved, code, {"unresolved": sorted(unresolved)})
    return {"independent_metrics": sorted(blind & UNRELATED),
            "retained_system_audits": {name: SYSTEM_AUDITS[name] for name in sorted(blind & SYSTEM_AUDITS.keys())},
            "traffic_evidence": "native_approaches_and_queues", "full_blockers": blockers.copy()}


def zone_candidate(summary: dict, who: dict) -> bool:
    """Planning-only predicate. Admission still requires the pilot's live checks."""
    try:
        _assessment(summary, who)
    except ScopeRejected:
        return False
    return True


def _scene(snapshot: dict, summary: dict, read, live_edit_count=None) -> dict:
    _require(_identity(summary, snapshot), "ORDER_SCOPE_IDENTITY", "快照与正式体检的身份不一致")
    stamp = zp.native_snapshot(snapshot)
    current = read("/state")
    expected = local._scene(snapshot["state"])
    if live_edit_count is not None:
        # The caller has verified a same-frame completed baseline save and
        # already checked that the native checkpoint counter alone reset to 0.
        _require(type(live_edit_count) is int and live_edit_count in (0, stamp["edit_count"]),
                 "ORDER_SCOPE_SCENE", "基准档后的原生编辑计数不可核实")
        stamp["edit_count"] = live_edit_count
        expected["identity"]["editsSinceCheckpoint"] = live_edit_count
    _require(zp.paused_stamp(current) == stamp and local._scene(current) == expected,
             "ORDER_SCOPE_SCENE", "同帧快照与当前原生载入、速度、帧或编辑数不一致")
    return local._scene(current)


def _read_checked(read, scene: dict) -> dict:
    report = {"issues": [], "stop_lines": dict.fromkeys(zp.STOP_KEYS)}
    clean = local._read_stop_lines(read, scene, report)
    if any(value is not None and value > 0 for value in report["stop_lines"].values()):
        raise ScopeRejected("STOP_LINE", report)
    _require(clean, "ORDER_SCOPE_STOP_LINES", report)
    return report


def _traffic_reader(read):
    def checked(path, **params):
        body = read(path, **params)
        if path == "/city/vehicles":
            deadlocks = body.get("deadlocks") or {}
            if "area" in body and body["area"] is None and type(deadlocks.get("count")) is int and deadlocks["count"] > 0:
                stops = {**dict.fromkeys(zp.STOP_KEYS), "deadlocks": deadlocks["count"]}
                raise ScopeRejected("STOP_LINE", {"stop_lines": stops, "deadlock_sample": deadlocks.get("items"), "issues": []})
        return body

    return checked


def _finish(read, scene: dict) -> None:
    _read_checked(read, scene)
    current = read("/state")
    stamp = zp.paused_stamp(current)
    _require(stamp["frame"] == scene["frame"] and local._scene(current) == scene,
             "ORDER_SCOPE_SCENE", "局部核验过程中原生场景已变化")


def _separate_traffic(summary: dict, snapshot: dict, proof: dict, scene: dict) -> list[str]:
    """Use versioned graph membership to separate reported faults from site dependencies."""
    code = "ORDER_SCOPE_TRAFFIC"
    graph = snapshot["road_graph"]
    nodes, edges = jr._index_graph(graph)
    route = proof["route_nodes"]
    local_refs = {ref for node in route for ref in edges[node]}
    local_refs |= {sc.voltage_edge_key(nodes[node]["node"]) for node in route}
    if ABNORMAL not in summary["build_blockers"]:
        return []
    native = scene["identity"]
    history_key = f"{summary['save_id']}|live"
    history = summary.get("traffic_history", {}).get(history_key, [])
    relevant = [e for e in history if e.get("frame") == scene["frame"]
                and e.get("load") == [native["sessionGuid"], native["loadGeneration"]]]
    raw = snapshot.get("traffic", {}).get("bottlenecks", {})
    traffic = summary.get("traffic_readings") or {}
    jams = raw.get("items")
    _require(len(relevant) == 1 and isinstance(jams, list) and type(raw.get("count")) is int
             and raw["count"] == len(jams) == traffic.get("bottlenecks")
             and type(traffic.get("low_flow_queues")) is int and traffic.get("deadlocks") == 0,
             code, "体检的原生瓶颈列表、长排队读数或报警帧/载入不完整")
    recorded = relevant[0].get("jammed")
    _, previous = run_audit._comparable(history, run_audit._clock(snapshot))
    current = run_audit._traffic_readings(snapshot, previous)
    _require(isinstance(recorded, list) and all(current.get(k) == traffic.get(k) for k in (
        "bottlenecks", "deadlocks", "low_flow_queues")), code, "体检的瓶颈、死锁或长排队数无法从同帧原生清单完整复算")
    captured = {sc.voltage_edge_key(row.get("entity")) for row in current["jammed"]}
    reported = {sc.voltage_edge_key(row.get("entity")) for row in recorded}
    known = {sc.voltage_edge_key(row["node"]) for row in nodes.values()} | {
        sc.voltage_edge_key(road["road"]) for road in graph["roads"]}
    _require(None not in (captured | reported) and captured <= reported <= known, code, "体检报警无法对回版本化路网")
    if intersection := reported & local_refs:
        raise ScopeRejected(code, {"affected": sorted(intersection), "reason": "报警对象处于本工单进出或下游核验范围"})
    return [f"{index}:{version}" for index, version in sorted(reported)]


def admit_zone(summary: dict, order: dict, step: dict, snapshot: dict, proof: dict, read, *, binding: dict,
               live_edit_count=None) -> ScopedZoneAdmission:
    """Final audit check only, called within the existing one-shot pilot send gate."""
    try:
        assessment = _assessment(summary, snapshot)
        scene = _scene(snapshot, summary, read, live_edit_count)
        _read_checked(read, scene)
        revision = order.get("revision")
        _require(_identity(order, snapshot, run=False) and order.get("run_id") == binding.get("run_id")
                 and binding.get("snapshot_run_id") == snapshot.get("run_id")
                 and type(revision) is int and revision == binding.get("revision")
                 and all(order.get(k) == binding.get(k) for k in ("save_id", "synthetic", "plan_sha256"))
                 and step is next((s for s in order["steps"] if s["op_id"] == binding.get("step_id")), None)
                 and step.get("route") == "/build/zone" and step["expect"].get("kind") == "zone"
                 and step["expect"]["zone"].casefold().endswith("residential low")
                 and proof.get("status") == "VERIFIED" and proof.get("frame") == binding.get("frame") == scene["frame"],
                 "ORDER_SCOPE_IDENTITY", "局部准入仅适用于当前已核原清单首框低密住宅")
        zp.require_unused(step)
        outside = _separate_traffic(summary, snapshot, proof, scene)
        pilot.revalidate_live(_traffic_reader(read), proof, snapshot)
        _finish(read, scene)
        record = {**assessment, "step": step["op_id"], "frame": scene["frame"], "other_traffic_entities": outside}
        return ScopedZoneAdmission(_ZONE_SEAL, record, binding, summary)
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


def retest_zone(summary: dict, snapshot: dict, proof: dict) -> dict:
    """Read the new local pilot review without authorizing another send."""
    try:
        report = _assessment(summary, snapshot)
        stamp = zp.native_snapshot(snapshot)
        _require(proof.get("status") == "VERIFIED" and proof.get("frame") == stamp["frame"],
                 "ORDER_SCOPE_SCENE", "复测回执不属于这次同帧局部核验")
        outside = _separate_traffic(summary, snapshot, proof, local._scene(snapshot["state"]))
        return {**report, "frame": stamp["frame"], "other_traffic_entities": outside}
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


def _park_placement(step: dict) -> bool:
    asset = step.get("params", {}).get("prefab")
    return (step.get("route") == "/build/place" and step.get("work") == "park"
            and step.get("expect", {}).get("kind") == "building"
            and isinstance(asset, str) and bool(asset) and asset == step["expect"].get("prefab"))


def _park_peers(order: dict, step: dict, skip: set) -> list[dict]:
    return [peer for peer in order["steps"] if peer is not step and peer["op_id"] not in skip
            and peer["state"] != "ok" and peer["expect"]["kind"] != "checkpoint"]


def park_candidate(summary: dict, order: dict, step: dict, skip: set) -> bool:
    return (_park_placement(step) and step["params"]["prefab"] == "CityPark03"
            and step.get("state") == "pending" and step["op_id"] not in skip
            and type(step.get("attempts")) is int and step["attempts"] == 0 and step.get("was_sent", False) is False
            and all(_park_placement(s) and s.get("state") == "pending" and s.get("was_sent") is True
                    for s in _park_peers(order, step, skip))
            and step["params"].keys() == {"prefab", "x", "z", "rotation"} and not step.get("accept_warnings")
            and zone_candidate(summary, order))


def _park_peer_readback(order: dict, step: dict, skip: set, read_building) -> list[str]:
    pending = _park_peers(order, step, skip)
    verified = [peer["op_id"] for peer in pending if read_building(peer) == "built"]
    _require(len(verified) == len(pending), "ORDER_SCOPE_WORK", {
        "unverified_peers": [peer["op_id"] for peer in pending if peer["op_id"] not in verified],
        "reason": "先核对同工单内曾发送的同款设施确实仍在，不能依靠旧回执"})
    _require(read_building(step) == "missing", "ORDER_SCOPE_WORK", "目标公园已在场，或有近似但不同位置的同款对象")
    return verified


def _park_scene(snapshot: dict, summary: dict, order: dict, read) -> dict:
    """Allow a completed, registered same-frame baseline to reset the edit counter."""
    state = read("/state")
    stamp, live = zp.native_snapshot(snapshot), zp.paused_stamp(state)
    live_count = None
    if stamp["edit_count"] > 0 and live["edit_count"] == 0:
        last = state["session"].get("lastSave") or {}
        label = last.get("name")
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path()) or {}
        saved = (ledger.get("slots") or {}).get(label, {})
        files = read("/game/saves")["saves"]
        _require(isinstance(label, str) and label in {f"pre_wo_slot_{n}" for n in range(1, 6)}
                 and last.get("status") == "completed" and last.get("frameIndex") == saved.get("frame") == stamp["frame"]
                 and saved.get("session_guid") == stamp["session_id"]
                 and all(saved.get(k) == order[k] for k in ("save_id", "run_id", "wo_id", "synthetic", "revision"))
                 and any(f.get("name") == label and f.get("valid") is True and f.get("local") is True
                         and f.get("lastModified") == saved.get("saved_at") for f in files),
                 "ORDER_SCOPE_SCENE", "原生计数只可由同工单、同暂停帧并读回有效的基准档清零")
        live_count = 0
    return _scene(snapshot, summary, read, live_count)


def _park_frontage(snapshot: dict, plan: dict, facility: dict, roads: dict, site) -> tuple[int, int]:
    code = "ORDER_SCOPE_ACCESS"
    _, prefab = city_plan.road_beside(roads, facility)
    path = roads[facility["link"]][2]
    planned, direction = city_plan._frame(path, facility["t"])
    width = city_plan._prefab_number(plan, prefab, "network", "width")
    candidates = []
    for row in snapshot["road_graph"]["roads"]:
        if row.get("partOfBuilding") is not False or not city_plan._serves_lots(row["prefab"]):
            continue
        if city_plan._nearest(city_plan._road_points(row), planned)[0] > city_plan.SNAP_M:
            continue
        at, elevation = pilot._deck_at(row, planned)
        ground = sc._terrain_height_at(snapshot["terrain"], *at)[0]
        _require(ground is not None, code, "缺门口道路与地面的实际相对高程")
        if abs(elevation - ground) >= city_plan.ELEVATION_LIMIT_M:
            continue
        if math.dist(at, planned) <= city_plan.SNAP_M:
            candidates.append(row)
    _require(len(candidates) == 1 and candidates[0]["prefab"] == prefab, code,
             "已批准的正面接入点不能唯一对回地面原生道路")
    row = candidates[0]
    points = city_plan._road_points(row)
    distance, fraction = city_plan._nearest(points, site.front)
    heading = city_plan._heading(points, fraction)
    _require(abs(sum(a * b for a, b in zip(direction, heading))) >= 0.95 and abs(distance - width / 2) <= city_plan.SNAP_M,
             code, "道路方向或门口路缘不符合原批准接入点")
    return sc.voltage_edge_key(row["road"])


def _park_water(body: dict, snapshot: dict, scene: dict, frontage: tuple[int, int], facts: dict,
                networks=("water",)) -> None:
    """Verify native utility identity and reciprocal flow edges on the frontage."""
    graph = snapshot["road_graph"]
    road = jr._native_rows(graph["roads"], "road", "全城路网")[frontage]
    nodes, _ = jr._index_graph(graph)
    observed = {"road": road["road"], "prefab": road["prefab"], "length_m": road["length"],
                **{end: road[end] for end in ("start", "end")},
                **{f"{end}_node": nodes[road[f"{end}Node"]]["node"] for end in ("start", "end")}}
    alive = scene["identity"]
    utility.validate_readback(body, {
        "kind": "local_traffic_observation", "status": "OBSERVED", "same_frame": True, "issues": [],
        "after": False, "scene_before": scene, "scene_after": scene, "target": {"road": road["road"],
        "from_prefab": road["prefab"], "invert": False}, "observed_road": observed,
        "session": {"session_guid": alive["sessionGuid"], "load_generation": alive["loadGeneration"], "frame": scene["frame"]},
        "edits_since_checkpoint": alive["editsSinceCheckpoint"],
        "bridge_version": facts.get("bridge_version"), "game_version": facts.get("game_version"),
    })
    for network in networks:
        local_admission.validate_connected_utility(body["networks"][network], network)


def _park_site(order: dict, step: dict, plan: dict, layout: tuple, snapshot: dict):
    facilities = [f for f in plan["facilities"] if f["id"] == step["source"] == step["op_id"] and f["phase"] == order["phase"]]
    _require(len(facilities) == 1 and facilities[0].get("place") == "roadside"
             and facilities[0].get("service") == "park" and facilities[0].get("prefab") == "CityPark03",
             "ORDER_SCOPE_ACCESS", "只支持原批准位置、单独沿路放置的指定公园资产")
    _, _, roads, sites = layout
    site = sites[step["source"]]
    return site, _park_frontage(snapshot, plan, facilities[0], roads, site)


def _park_binding(order: dict, step: dict) -> dict:
    return {**{k: order[k] for k in ("save_id", "run_id", "revision", "synthetic", "wo_id", "plan_sha256", "phase")},
            "approval_sha256": zp.sha(Path(order["approval"])), "step": step["op_id"], "params": step["params"]}


def capture_park_water(summary: dict, order: dict, step: dict, plan: dict, layout: tuple, read) -> dict:
    """Collect only the water evidence on the approved frontage, using a read-only role."""
    _assessment(summary, order)
    snapshot = load_json(summary["input"])
    scene = _park_scene(snapshot, summary, order, read)
    _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "编单与局部水务核验并非同一暂停帧")
    facts = _read_checked(read, scene)
    _, frontage = _park_site(order, step, plan, layout, snapshot)
    index, version = frontage
    body = read("/city/road-utility-evidence", index=index, version=version)
    _park_water(body, snapshot, scene, frontage, facts)
    _finish(read, scene)
    return {"kind": "order_scope_park_water", "schema_version": 1, "binding": _park_binding(order, step),
            "scene": scene, "native": body}


def prepare_park(summary: dict, order: dict, step: dict, plan: dict, layout: tuple, read, water: dict | None,
                 skip: set, read_building) -> dict:
    """Derive local evidence from the ordinary audit input and the guarded live read."""
    try:
        assessment = _assessment(summary, order)
        source = Path(summary["input"])
        snapshot = load_json(str(source))
        scene = _park_scene(snapshot, summary, order, read)
        _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "编单与批准现场并非同一暂停帧")
        facts = _read_checked(read, scene)
        peers = _park_peer_readback(order, step, skip, read_building)
        site, frontage = _park_site(order, step, plan, layout, snapshot)
        _require(isinstance(water, dict) and water.get("kind") == "order_scope_park_water" and water.get("schema_version") == 1
                 and water.get("binding") == _park_binding(order, step) and water.get("scene") == scene,
                 "ORDER_SCOPE_WATER", "供水须有采数席同一原生场景、道路与正式工单的 park-water 回执")
        _park_water(water.get("native"), snapshot, scene, frontage, facts)
        x0, z0, x1, z1 = city_plan._bbox([*site.cells, site.front])
        polygon = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
        graph, route = snapshot["road_graph"], set()
        intersections, _, ends = jr.affected_junctions(graph, {"polygon": polygon}, route_nodes=route)
        _require(not ends, "ORDER_SCOPE_ACCESS", {"unverified_network_ends": ends})
        proof = {"route_nodes": sorted(route | set(intersections.values())), "intersections": intersections,
                 "frontage_roads": [f"{frontage[0]}:{frontage[1]}"]}
        outside = _separate_traffic(summary, snapshot, proof, scene)
        pilot.revalidate_live(_traffic_reader(read), proof, snapshot)
        _finish(read, scene)
        report = {**assessment, **proof, "step": step["op_id"], "frame": scene["frame"],
                  "verified_peers": peers, "other_traffic_entities": outside}
        return {"report": report, "scene": scene, "binding": _park_binding(order, step)}
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


def finish_park(proof: dict, status: int, preview: dict, read, records: list) -> bool:
    """Check complete native impact and allow only identified self-grown removals."""
    body = preview if isinstance(preview, dict) else {}
    coverage, unchanged, result, demolition = (body.get(k) or {} for k in ("coverage", "unchanged", "result", "willDemolish"))
    lists = ((result, "deleted", "deletedCount", "deletedTruncated"), (demolition, "items", "count", "truncated"))
    complete = all(isinstance(block.get(items), list) and type(block.get(count)) is int
                   and len(block[items]) == block[count] and block.get(truncated) is False
                   and all(isinstance(row, dict) and sc.voltage_edge_key(row) is not None for row in block[items])
                   for block, items, count, truncated in lists)
    expected = {sc.voltage_edge_key(row) for block, items, _, _ in lists for row in block.get(items, [])} if complete else set()
    actual = {sc.voltage_edge_key(record.get("entity")) for record in records}
    growable = bool(expected) and expected == actual and all(r.get("kind") == "growable" for r in records)
    _require(status == 200 and body.get("preview") is True and body.get("applied") is False
             and coverage.get("gameValidated") is True and body.get("ignoreErrorsEnabled") is not True
             and unchanged.get("status") == "PASS" and unchanged.get("changed") == []
             and type(body.get("errorCount")) is int and body["errorCount"] == 0 and complete
             and type(body.get("willHide")) is int and body["willHide"] == 0
             and type(result.get("modified")) is int and result["modified"] == 0
             and (body.get("verdict") == "pass" and not expected and not actual
                  or body.get("verdict") == "needs_approval" and growable),
             "ORDER_SCOPE_PREVIEW", "须完成原生真预演和清场；只准影响已逐栋认明的自长建筑")
    confirm_park_scene(proof, read)
    return growable


def confirm_park_scene(proof: dict, read) -> None:
    try:
        _finish(read, proof["scene"])
    except zp.Rejected as exc:
        raise ScopeRejected(exc.code, str(exc)) from exc


PARKING_PREFABS = frozenset({"ParkingHall02", "ParkingHall04"})
PARKING_NETWORKS = ("electricity", "water", "sewage")


def parking_pending(order: dict, step_id: str) -> dict:
    step = next((s for s in order["steps"] if s["op_id"] == step_id), {})
    params, expected, result = (step.get(k) or {} for k in ("params", "expect", "result"))
    _require(step.get("source") == step_id and step.get("route") == "/build/place"
             and step.get("work") == "parking" and expected.get("kind") == "building"
             and params.get("prefab") in PARKING_PREFABS and expected.get("prefab") == params["prefab"]
             and params.keys() == {"prefab", "x", "z", "rotation"} and not step.get("resolve")
             and not step.get("accept_warnings") and not step.get("demolish_approval"),
             "ORDER_SCOPE_WORK", "须点名原批准工单中的一个独立停车场原样放置步骤")
    _require(step.get("state") == "pending" and type(step.get("attempts")) is int and step["attempts"] == 0
             and step.get("was_sent", False) is False and not step.get("was_built")
             and not any(key in result for key in ("sent_at", "sent_frame", "sent_revision", "response",
                                                   "done", "parking_dispatched")),
             "ORDER_SCOPE_WORK", "停车场已有施工历史或状态未定，须核对现场，不能单项重发")
    return step


def _parking_site(order: dict, step: dict, plan: dict, snapshot: dict):
    matches = [f for f in plan["facilities"] if f["id"] == step["source"]
               and f["phase"] == order["phase"] and f["service"] == "parking"
               and f["prefab"] == step["params"]["prefab"] and f["place"] == "free"]
    code = "ORDER_SCOPE_ACCESS"
    _require(len(matches) == 1, code, "停车场必须对应唯一已批准的原位设施")
    site = city_plan._site(plan, matches[0], {})
    _require(min(site.size) > 0, code, "缺少原批停车场尺寸")
    front = tuple(a - b for a, b in zip(site.front, site.at))
    roads = []
    for row in snapshot["road_graph"]["roads"]:
        prefab = row["prefab"]
        if row.get("partOfBuilding") is not False or not city_plan._serves_lots(prefab):
            continue
        points = city_plan._road_points(row)
        distance, fraction = city_plan._nearest(points, site.front)
        half_width = city_plan._prefab_number(plan, prefab, "network", "width") / 2
        if half_width <= 0:
            _require(distance > city_plan.ROAD_ACCESS_M + site.size[0], code, "门口候选道路缺原批路幅")
            continue
        if not -city_plan.SNAP_M <= distance - half_width <= city_plan.ROAD_ACCESS_M or not 0 < fraction < 1:
            continue
        at, elevation = pilot._deck_at(row, site.front)
        toward = tuple(a - b for a, b in zip(at, site.at))
        if sum(a * b for a, b in zip(front, toward)) < math.hypot(*front) ** 2:
            continue
        heading = city_plan._heading(points, fraction)
        if abs(sum(a * b for a, b in zip(front, heading))) > math.sqrt(1 - 0.95 ** 2) * math.hypot(*front):
            continue
        distance = math.dist(at, site.front)
        if not -city_plan.SNAP_M <= distance - half_width <= city_plan.ROAD_ACCESS_M:
            continue
        ground = sc._terrain_height_at(snapshot["terrain"], *at)[0]
        _require(ground is not None, code, "缺门口道路与地面的实际相对高程")
        if abs(elevation - ground) < city_plan.ELEVATION_LIMIT_M:
            roads.append(sc.voltage_edge_key(row["road"]))
    _require(len(roads) == 1 and roads[0] is not None, code, "停车场正面未唯一对回版本化原生地面道路")
    return site, roads[0]


def parking_idle(read) -> None:
    from hub_joint_preview import _idle

    _require(_idle(read("/build/tools/status")), "ORDER_SCOPE_TOOLS", "本单须证实工具空闲且无临时对象或待清场")


def parking_building(step: dict, read, *, after: bool = False) -> dict | None:
    expected = step["expect"]
    at, prefab = expected["at"], expected["prefab"]
    response = read("/city/buildings/near", x=at[0], z=at[1], limit=300, query=prefab, radius=2 * city_plan.CELL_M)
    rows = response.get("buildings")
    _require(isinstance(rows, list) and type(response.get("matched")) is int and response["matched"] == len(rows),
             "ORDER_SCOPE_WORK", "同款建筑清单不完整")
    matching = [row for row in rows if row.get("prefab") == prefab]
    if not after:
        _require(not matching, "ORDER_SCOPE_WORK", "目标原址已有同款建筑或有邻近偏位对象")
        return None
    valid = [row for row in matching if sc.voltage_edge_key(row.get("entity")) is not None
             and math.dist((row["position"]["x"], row["position"]["z"]), at) <= city_plan.SNAP_M
             and type(row.get("facingDegrees")) in (int, float)
             and abs((row["facingDegrees"] - expected["rotation"] + 180) % 360 - 180) <= 0.5]
    _require(len(matching) == len(valid) == 1, "PARKING_READBACK_UNVERIFIED", "未读回唯一原位停车场实体")
    return valid[0]


def _parking_traffic_scope(graph: dict, site, frontage: tuple[int, int]) -> dict:
    x0, z0, x1, z1 = city_plan._bbox([*site.cells, site.front])
    route = set()
    intersections, _, ends = jr.affected_junctions(graph,
        {"polygon": [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]}, route_nodes=route)
    _require(not ends, "ORDER_SCOPE_ACCESS", {"unverified_network_ends": ends})
    nodes, edges = jr._index_graph(graph)
    road = jr._native_rows(graph["roads"], "road", "停车场路网")[frontage]
    terminals = (road["startNode"], road["endNode"])
    # A loaded junction ends the ordinary impact sweep. The access check also
    # needs the far endpoint of the next edge, in each direction.
    access_nodes = set(terminals)
    for terminal in terminals:
        access_nodes.update(other for link in edges[terminal].values()
                            for other in (link["startNode"], link["endNode"]))
    names = {jr.junction_id(nodes[index]["position"]) for index in access_nodes
             if index in nodes and jr._is_junction(nodes[index])}
    intersections.update(jr._locate(nodes, names))
    return {"route_nodes": sorted(route | set(intersections.values())), "intersections": intersections,
            "frontage_roads": [f"{frontage[0]}:{frontage[1]}"]}


def parking_evidence(summary: dict, order: dict, step: dict, plan: dict, read, receipt: dict | None = None) -> dict:
    try:
        assessment = _assessment(summary, order, allow_green=True)
        snapshot = load_json(summary["input"])
        _require(city_plan._snapshot_sha256(snapshot) == order["snapshot_sha256"], "ORDER_SCOPE_IDENTITY",
                 "局部核验须使用正式工单编制所用的同一快照")
        scene = _park_scene(snapshot, summary, order, read)
        _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "工单与原生核验不在同一帧")
        facts = _read_checked(read, scene)
        parking_idle(read)
        site, frontage = _parking_site(order, step, plan, snapshot)
        binding = _park_binding(order, step)
        if receipt is None:
            native = read("/city/road-utility-evidence", index=frontage[0], version=frontage[1])
            _park_water(native, snapshot, scene, frontage, facts, PARKING_NETWORKS)
            _finish(read, scene)
            return {"kind": "order_scope_parking_utilities", "schema_version": 1, "binding": binding,
                    "scene": scene, "native": native}
        _require(receipt.get("kind") == "order_scope_parking_utilities" and receipt.get("schema_version") == 1
                 and receipt.get("binding") == binding and receipt.get("scene") == scene,
                 "ORDER_SCOPE_WATER", "停车场须有当前暂停帧、原审批、工单及设施对应的三网接续回执")
        _park_water(receipt.get("native"), snapshot, scene, frontage, facts, PARKING_NETWORKS)
        parking_building(step, read)
        proof = _parking_traffic_scope(snapshot["road_graph"], site, frontage)
        outside = _separate_traffic(summary, snapshot, proof, scene)
        pilot.revalidate_live(_traffic_reader(read), proof, snapshot)
        _finish(read, scene)
        return {"report": {**assessment, **proof, "step": step["op_id"], "frame": scene["frame"],
                           "frontage_utilities": list(PARKING_NETWORKS), "other_traffic_entities": outside},
                "scene": scene, "binding": binding}
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


def finish_parking(proof: dict, status: int, preview: dict, read) -> None:
    result = preview.get("result") or {}
    diagnostic = {"http_status": status, "binding": proof["binding"], "scene": proof["scene"],
                  **{k: preview[k] for k in ("verdict", "coverage", "unchanged", "errorCount", "errors", "warningCount",
                                             "warnings", "willHide", "willDemolish", "ignoreErrorsEnabled") if k in preview},
                  "result": {k: result[k] for k in ("deleted", "deletedCount", "deletedTruncated", "modified") if k in result}}
    try:
        _require(preview.get("verdict") == "pass" and preview.get("warnings") == [] and preview.get("warningCount") == 0,
                 "ORDER_SCOPE_PREVIEW", "停车场只可执行无警告、无拆改的原生真预演")
        finish_park(proof, status, preview, read, [])
        parking_idle(read)
    except ScopeRejected as exc:
        raise ScopeRejected(exc.code, {**diagnostic, "reason": exc.reason}) from exc


def retest_parking(proof: dict, step: dict, read) -> dict:
    try:
        parking_idle(read)
        state = read("/state")
        zp.paused_stamp(state)
        scene = local._scene(state)
        original = proof["scene"]
        identity = original["identity"]
        expected = {**identity, "editsSinceCheckpoint": identity["editsSinceCheckpoint"] + 1}
        _require(scene == {**original, "identity": expected}, "ORDER_SCOPE_SCENE",
                 {"reason": "落地后的载入、帧、暂停或原生编辑计数与单次发送不符",
                  "expected": {**original, "identity": expected}, "actual": scene})
        facts = _read_checked(read, scene)
        placed = parking_building(step, read, after=True)
        _finish(read, scene)
        return {"building": placed, "scene": scene, "stop_lines": facts["stop_lines"],
                "service_status": "RETEST_PENDING", "reason": "停帧已核实建成，启用车位、实际使用与服务连接待独立复测"}
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "PARKING_READBACK_UNVERIFIED"), str(exc)) from exc
