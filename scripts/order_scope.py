"""Assess the blockers that apply to a specific approved placement or pilot.

The full summary stays authoritative and unchanged. Only a scoped, same-load
native read can support a dispatch while that summary remains red.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path

import city_plan
import city_facts
import definition_evidence
import junction_review as jr
import local_traffic_admission as local_admission
import local_traffic_observe as local
import pilot_continuity as pc
import pilot_evidence as pilot
import road_utility_evidence as utility
import run_audit
import sim_hold
import source_contract as sc
import work_order_lock
import zoning_pilot as zp
from _common import identity_of, load_json, polyline_intersects_polygon, raw_identity_values


TRAFFIC = "traffic_v_c_queue_lanes_speed"
BLIND = "UNOBSERVABLE_MANUAL_CHECK"
ABNORMAL = f"MANUAL_ABNORMAL:{TRAFFIC}"
SUBSTATION = "substation_loads_hv_ring_40mw"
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


def _assessment(summary: dict, who: dict, *, allow_green: bool = False, scope: str | None = None) -> dict:
    """Keep the full audit as evidence while scope-specific checks govern the write."""
    code = "ORDER_SCOPE_AUDIT"
    blockers = summary.get("build_blockers")
    rows = summary.get("observability")
    steps = summary.get("steps") or {}
    if scope in ("parking", "park"):
        return {"facility_audit_scope": scope, "audit_source_snapshot_sha256": who.get("snapshot_sha256"),
                "full_blockers": blockers, "full_health_blockers": summary.get("health_blockers"),
                "full_audit_steps": steps, "audit_status": summary.get("audit_status", summary.get("status")),
                "outside_work_order_health": {"scope": "CITYWIDE_ADVISORY", "forecasts": summary.get("forecast_health"),
                                               "critical_steps": summary.get("critical_steps"),
                                               "t1_steps": summary.get("t1_steps")},
                "outside_work_order_manual": rows,
                "site_power_check": [{"evidence": row, "reason": "全城高压告警保留，按本单原有三网和停手条件核验"}
                                     for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict) and row.get("metric") == SUBSTATION
                                     and row.get("status") == "MANUAL_ABNORMAL"] if scope == "parking" else []}
    _require(_identity(summary, who) and all(summary.get(k) is True for k in (
        "pipeline_ok", "identity_ok", "coverage_complete", "health_evaluated", "city_health_ok", "manual_clearance_ok"))
             and summary.get("needs_user_confirmation") is False and summary.get("mode") == "unlimited"
             and summary.get("audit_scope") == "full"
             and all(summary.get(k) is False for k in ("tia_admission_denied", "geometry_manual_review_required"))
             and summary.get("build_scope") == "NORMAL" and summary.get("health_blockers") == [], code,
             "专项核验仍需同存档、运行和版本的正式完整健康体检；审批、数据或安全异常须先解决")
    _require(isinstance(blockers, list) and (bool(blockers) or allow_green and summary.get("build_allowed") is True)
             and all(isinstance(b, str) for b in blockers), code, "无法识别正式体检的具体阻断")
    _require(all(b in (BLIND, ABNORMAL) or b.startswith("JAM_TOLERANCE_NOT_APPLIED:") and ABNORMAL in blockers
                 for b in blockers), code, {"unresolved": blockers})
    _require(isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("metric"), str) for row in rows)
             and len({row["metric"] for row in rows}) == len(rows), code, "盲区体检没有逐项结果")
    blind = {row["metric"] for row in rows if row.get("status") == sc.UNOBSERVABLE}
    abnormal = [row for row in rows if row.get("status") == "MANUAL_ABNORMAL"]
    _require(bool(blind) == (BLIND in blockers) and (not abnormal if ABNORMAL not in blockers else
             len(abnormal) == 1 and abnormal[0]["metric"] == TRAFFIC and abnormal[0].get("confirmed_by") == "snapshot_reading"),
             code, "缺少逐项来源，或异常系人工认定/其他领域异常")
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


def confirm_assessment_source(summary: dict, who: dict, report: dict, *, parking: bool) -> dict:
    """Refresh only the original full audit binding and informational findings."""
    scope = "parking" if parking else "park"
    _require(report.get("facility_audit_scope") == scope, "ORDER_SCOPE_CHANGED", "单项设施的体检范围发生变化")
    refreshed = _assessment(summary, who, scope=scope)
    _require(refreshed["audit_source_snapshot_sha256"] == report.get("audit_source_snapshot_sha256"),
             "ORDER_SCOPE_CHANGED", "原工单施工快照身份发生变化")
    if parking and refreshed["site_power_check"]:
        frontage = report["frontage_roads"][0]
        index, version = map(int, frontage.split(":"))
        return _parking_site_assessment(refreshed, (index, version))
    return refreshed


def facility_snapshot(summary: dict, order: dict) -> dict:
    """Choose a compiled snapshot by the work order's identity and content, never by health verdict."""
    directory = Path(work_order_lock.DEFAULT_AUDIT_SUMMARY).parent
    run = order.get("run_id")
    hinted = summary.get("input")
    candidates = [Path(hinted)] if isinstance(hinted, str) and hinted else []
    if isinstance(run, str) and run and Path(run).name == run:
        candidates.append(directory / f"raw_{run}.json")
    candidates.append(directory / "raw_latest.json")
    for path in dict.fromkeys(candidates):
        try:
            data = load_json(str(path))
            if city_plan._snapshot_sha256(data) == order["snapshot_sha256"]:
                return data
        except (OSError, KeyError, TypeError, ValueError):
            continue
    raise ScopeRejected("ORDER_SCOPE_IDENTITY", "找不到与正式工单同身份同指纹的编单快照")


def zone_candidate(summary: dict, who: dict) -> bool:
    """Planning-only predicate. Admission still requires the pilot's live checks."""
    return _audit_candidate(summary, who)


def _audit_candidate(summary: dict, who: dict, *, scope: str | None = None) -> bool:
    try:
        _assessment(summary, who, scope=scope)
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


def _read_checked(read, scene: dict, *, incident=None) -> dict:
    if incident is not None:
        return incident.read_stops(read, scene)
    report = {"issues": [], "stop_lines": dict.fromkeys(zp.STOP_KEYS)}
    clean = local._read_stop_lines(read, scene, report)
    if any(value is not None and value > 0 for value in report["stop_lines"].values()):
        raise ScopeRejected("STOP_LINE", report)
    _require(clean, "ORDER_SCOPE_STOP_LINES", report)
    return report


def read_facility_stop_lines(read, scene: dict, refs: set[tuple[int, int]], *, area: dict | None = None) -> dict:
    """Preserve captured citywide counts; only a versioned local match is a deadlock stop."""
    from bridge_guard import BridgeGuardError
    from plan_executor import Halt

    report = {"issues": [], "stop_lines": dict.fromkeys(zp.STOP_KEYS)}
    try:
        vehicles = read("/city/vehicles", limit=100)
    except (Halt, BridgeGuardError, OSError, ValueError, TypeError) as exc:
        vehicles = {}
        report["issues"].append({"citywide_deadlock_read": getattr(exc, "code", type(exc).__name__)})
    deadlocks = vehicles.get("deadlocks") or {}
    count, rows = deadlocks.get("count"), deadlocks.get("items")
    count = count if type(count) is int and count >= 0 else None
    report["stop_lines"]["deadlocks"] = count

    def matches(body, items):
        if (not isinstance(items, list) or "frameIndex" in body and body["frameIndex"] != scene["frame"]):
            return []
        return [place for row in items if isinstance(row, dict) and isinstance(row.get("locations"), list)
                for place in row["locations"] if isinstance(place, dict) and sc.voltage_edge_key(place.get("entity")) in refs]

    hits = matches(vehicles, rows)
    local_status = ("NO_REPORTED_LOOP" if count == 0 and rows == [] and vehicles.get("frameIndex", scene["frame"]) == scene["frame"]
                    else "NO_MATCH_IN_OBSERVED_LOCATIONS")
    if not hits and local_status != "NO_REPORTED_LOOP" and area is not None:
        try:
            nearby = read("/city/vehicles", **area, limit=100)
            localized = nearby.get("deadlocks") or {}
            if sc.sweep_area_matches(nearby.get("area"), area):
                hits = matches(nearby, localized.get("items"))
                if type(localized.get("count")) is int and localized["count"] == 0 and localized.get("items") == [] \
                        and nearby.get("frameIndex", scene["frame"]) == scene["frame"]:
                    local_status = "NO_REPORTED_LOOP_IN_SITE_AREA"
        except (Halt, BridgeGuardError, OSError, ValueError, TypeError) as exc:
            report["issues"].append({"local_deadlock_read": getattr(exc, "code", type(exc).__name__)})
    try:
        local._read_outages(read, scene, report)  # Facility utility gates use the physical three-network evidence.
    except (Halt, BridgeGuardError, OSError, ValueError, TypeError) as exc:
        report["issues"].append({"citywide_outage_read": getattr(exc, "code", type(exc).__name__)})
    report["citywide_stop_lines"] = report["stop_lines"].copy()
    report["stop_lines"] = {**dict.fromkeys(zp.STOP_KEYS), "deadlocks": 1 if hits else 0 if local_status.startswith("NO_REPORTED_LOOP") else None}
    report["local_deadlock_status"] = "CONFIRMED_LOCAL" if hits else local_status
    if count != 0:
        report["deadlock_sample"] = rows
    if hits:
        raise ScopeRejected("STOP_LINE", {**report, "local_deadlock": hits})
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


def _ordinary_park_pause(state: dict) -> bool:
    sim = state["simulation"]
    timer = sim.get("autoPauseTargetFrame")
    return sim.get("forcedPauseKnown") is True and sim.get("forcedPause", False) is None and type(timer) is int and timer == 0


def _finish(read, scene: dict, *, ordinary: bool = False, incident=None) -> dict:
    stops = _read_checked(read, scene, **({"incident": incident} if incident is not None else {}))
    current = read("/state")
    stamp = zp.paused_stamp(current)
    _require(stamp["frame"] == scene["frame"] and local._scene(current) == scene
             and (not ordinary or _ordinary_park_pause(current)),
             "ORDER_SCOPE_SCENE", "局部核验过程中原生场景已变化")
    return stops


def _separate_traffic(summary: dict, snapshot: dict, proof: dict, scene: dict, *, incident=None) -> list[str]:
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
             and type(traffic.get("low_flow_queues")) is int and (
                 traffic.get("deadlocks") == 0 or incident is not None and incident.matches_snapshot(snapshot, scene, traffic)),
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
               live_edit_count=None, history: dict | None = None, planned: dict | None = None,
               approval: dict | None = None) -> ScopedZoneAdmission:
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
        if history is None:
            zp.require_unused(step)
        else:
            _require(planned is not None and approval is not None, "PILOT_HISTORY_INVALID",
                     "Archived completion requires the approved planned step and current approval")
            zp.require_pilot_step(step, order, planned, binding, approval, history,
                                  archive_root=Path(order["plan"]).resolve().parent.parent)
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
            and _audit_candidate(summary, order, scope="park"))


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
    return _scene(snapshot, summary if _identity(snapshot, summary) else snapshot, read, live_count)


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
    assessment = _assessment(summary, order, scope="park")
    snapshot = facility_snapshot(summary, order)
    scene = _park_scene(snapshot, summary, order, read)
    _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "编单与局部水务核验并非同一暂停帧")
    site, frontage = _park_site(order, step, plan, layout, snapshot)
    ping = _facility_bridge_handshake(snapshot, read)
    four_checks = definition_evidence.supports_construction_four_checks(ping)
    incident = _ParkingIncidents(snapshot, plan, site, frontage, frontage_only=True) if four_checks else None
    facts = _read_checked(read, scene, incident=incident)
    index, version = frontage
    body = read("/city/road-utility-evidence", index=index, version=version)
    _park_water(body, snapshot, scene, frontage, facts, **({"networks": PARKING_NETWORKS} if four_checks else {}))
    stops = _finish(read, scene, incident=incident)
    return {"kind": "order_scope_park_water", "schema_version": 1, "binding": _park_binding(order, step),
            "scene": scene, "native": body, "assessment": assessment, **(incident.result(stops, scene) if incident else {})}


def _facility_bridge_handshake(snapshot: dict, read) -> dict | None:
    source = snapshot.get(sc.CITY_FACTS_BLOCK) or {}
    return read("/ping") if source.get("bridgeVersion") == definition_evidence.CONSTRUCTION_SCOPE_BRIDGE_VERSION else None


def _access_next_nodes(graph: dict, frontage: pc.Ref) -> tuple[set[str], set[pc.Ref]]:
    roads = jr._native_rows(graph["roads"], "road", "全城路网")
    native_nodes = jr._native_rows(graph["junctions"], "node", "全城路网节点")
    nodes, edges = jr._index_graph(graph)
    _require("area" in graph and graph["area"] is None and type(graph.get("roadsMatched")) is int
             and graph["roadsMatched"] == len(roads) and len(native_nodes) == len(nodes)
             and len(roads) == len({ref[0] for ref in roads}) and frontage in roads,
             "ORDER_SCOPE_ACCESS", "缺完整全域原生道路或门口实体")

    def follow(ref: pc.Ref, index: int) -> tuple[int, tuple[pc.Ref, ...]] | None:
        visited, continued = set(), []
        while (node := nodes.get(index, {})) and index not in visited:
            if node.get("outsideConnection") is True or jr._is_junction(node):
                return index, tuple(continued)
            connected = edges.get(index, {})
            if not pc.eligible(node, connected) or ref not in connected:
                return None
            visited.add(index)
            continued.append(pc.entity(node["node"]))
            ref, = connected.keys() - {ref}
            if ref == frontage:
                return None
            road = connected[ref]
            index = road["endNode"] if road["startNode"] == index else road["startNode"]
        return None

    names, continuity = set(), set()
    closed_candidate = False
    for index in (roads[frontage]["startNode"], roads[frontage]["endNode"]):
        node = nodes.get(index, {})
        initial = []
        if node and jr._is_junction(node):
            for ref, road in edges[index].items():
                if ref != frontage:
                    far = road["endNode"] if road["startNode"] == index else road["startNode"]
                    if far != index:
                        initial.append((ref, far))
        else:
            initial.append((frontage, index))
        for ref, far in initial:
            found = follow(ref, far)
            if found is None or (ref == frontage and not found[1]):
                continue
            terminal, via = found
            if terminal == index and ref != frontage:
                continue
            closed_candidate = True
            continuity.update(via)
            for junction in (index, terminal):
                if jr._is_junction(nodes[junction]):
                    names.add(jr.junction_id(nodes[junction]["position"]))
    _require(closed_candidate, "ORDER_SCOPE_ACCESS", f"门口道路 {frontage[0]}:{frontage[1]} 无可取证且闭合的下一跳")
    return names, continuity


def _parking_traffic_scope(graph: dict, site, frontage: pc.Ref) -> dict:
    x0, z0, x1, z1 = city_plan._bbox([*site.cells, site.front])
    route = set()
    intersections, _, ends = jr.affected_junctions(graph,
        {"polygon": [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]}, route_nodes=route)
    _require(not ends, "ORDER_SCOPE_ACCESS", {"unverified_network_ends": ends})
    nodes, edges = jr._index_graph(graph)
    road = jr._native_rows(graph["roads"], "road", "停车场路网")[frontage]
    terminals = (road["startNode"], road["endNode"])
    # A loaded junction ends the ordinary impact sweep. Access needs the far endpoint of the next edge.
    access_nodes = set(terminals)
    for terminal in terminals:
        access_nodes.update(other for link in edges[terminal].values()
                            for other in (link["startNode"], link["endNode"]))
    names = {jr.junction_id(nodes[index]["position"]) for index in access_nodes
             if index in nodes and jr._is_junction(nodes[index])}
    intersections.update(jr._locate(nodes, names))
    return {"route_nodes": sorted(route | set(intersections.values())), "intersections": intersections,
            "frontage_roads": [f"{frontage[0]}:{frontage[1]}"]}


def _facility_frontage_proof(snapshot: dict, frontage: pc.Ref) -> dict:
    _, start, end = _snapshot_frontage(snapshot, frontage)
    return {"route_nodes": [start[0], end[0]], "frontage_roads": [f"{frontage[0]}:{frontage[1]}"]}


def _read_facility_frontage(read, snapshot: dict, proof: dict, scene: dict, *, incident=None) -> dict:
    live = pilot._live_graph(read, snapshot, proof["route_nodes"], facility_topology=True)
    if incident is not None and incident.positive:
        incident.read_vehicles(read, scene, proof, live, limit=100)
    return live


def _facility_traffic(summary: dict, snapshot: dict, scene: dict, site, frontage: pc.Ref, read,
                      facts: dict, *, parking: bool = False, current_graph_check=None,
                      unrelated_new_road=None, incident=None, four_checks: bool = False) -> tuple[dict, list, dict]:
    graph = snapshot["road_graph"]
    new_bridge = pc.native_version(snapshot.get(sc.CITY_FACTS_BLOCK))
    _require(not new_bridge or facts.get("bridge_version") == snapshot[sc.CITY_FACTS_BLOCK]["bridgeVersion"],
             "ORDER_SCOPE_ACCESS", "停车场或公园的原生桥版本与局部道路快照不符")
    if four_checks:
        proof = (_parking_traffic_scope(graph, site, frontage) if incident is not None and incident.positive
                 else _facility_frontage_proof(snapshot, frontage))
        live = _read_facility_frontage(read, snapshot, proof, scene, incident=incident)
        if current_graph_check is not None:
            current_graph_check(live)
        return proof, [], {"traffic_snapshot": snapshot, "four_checks": True}
    extra, continuity = _access_next_nodes(graph, frontage) if new_bridge else (set(), set())
    if parking or new_bridge:
        proof = _parking_traffic_scope(graph, site, frontage)
    else:
        route = set()
        x0, z0, x1, z1 = city_plan._bbox([*site.cells, site.front])
        polygon = {"polygon": [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]}
        intersections, _, ends = jr.affected_junctions(graph, polygon, route_nodes=route)
        _require(not ends, "ORDER_SCOPE_ACCESS", {"unverified_network_ends": ends})
        proof = {"route_nodes": sorted(route | set(intersections.values())), "intersections": intersections,
                 "frontage_roads": [f"{frontage[0]}:{frontage[1]}"]}
    def outside_incidents():
        if current_graph_check is not None:
            return _parking_current_incidents(snapshot, proof, site, read)
        return _separate_traffic(summary, snapshot, proof, scene,
                                 **({"incident": incident} if incident is not None else {}))

    outside = outside_incidents()
    checked = _traffic_reader(read)
    current = ({"current_scene": scene, "check_graph": current_graph_check, "unrelated_new_road": unrelated_new_road}
               if current_graph_check is not None else {})
    if incident is not None and incident.positive:
        current["parking_vehicles"] = lambda graph, **params: incident.read_vehicles(read, scene, proof, graph, **params)
    try:
        pilot.revalidate_live(checked, proof, snapshot, **current)
    except pilot.PilotEvidenceError as exc:
        if not continuity or exc.code != "PILOT_ACCESS_UNVERIFIED":
            raise
        # A genuine third arm and next junction can already suffice; use native two-road links only when it cannot.
        _read_checked(read, scene, **({"incident": incident} if incident is not None else {}))
        intersections = {**proof["intersections"], **jr._locate(jr._index_graph(graph)[0], extra)}
        proof.update(intersections=intersections, route_nodes=sorted(set(proof["route_nodes"])
                     | set(intersections.values()) | {ref[0] for ref in continuity}))
        outside = outside_incidents()
        seal = pilot.revalidate_live(checked, proof, snapshot, collect_continuity=tuple(sorted(continuity)), **current)
        _require(isinstance(seal, dict), "ORDER_SCOPE_ACCESS", "未取得二度节点的有效原生转接")
        proof[pc.FIELD] = seal
    retained = {"traffic_snapshot": snapshot} if new_bridge or current else {}
    if current:
        retained["unrelated_new_road"] = unrelated_new_road
    return proof, outside, retained


def prepare_park(summary: dict, order: dict, step: dict, plan: dict, layout: tuple, read, water: dict | None,
                 skip: set, read_building) -> dict:
    """Derive local evidence from the ordinary audit input and the guarded live read."""
    try:
        assessment = _assessment(summary, order, scope="park")
        snapshot = facility_snapshot(summary, order)
        scene = _park_scene(snapshot, summary, order, read)
        _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "编单与批准现场并非同一暂停帧")
        site, frontage = _park_site(order, step, plan, layout, snapshot)
        ping = _facility_bridge_handshake(snapshot, read)
        four_checks = definition_evidence.supports_construction_four_checks(ping)
        incident = _ParkingIncidents(snapshot, plan, site, frontage, frontage_only=True) if four_checks else None
        facts = _read_checked(read, scene, incident=incident)
        parking_idle(read, scene=scene, bridge_version=facts.get("bridge_version"), prepare=True, handshake=ping)
        peers = _park_peer_readback(order, step, skip, read_building)
        _require(isinstance(water, dict) and water.get("kind") == "order_scope_park_water" and water.get("schema_version") == 1
                 and water.get("binding") == _park_binding(order, step) and water.get("scene") == scene,
                 "ORDER_SCOPE_WATER", "供水须有采数席同一原生场景、道路与正式工单的 park-water 回执")
        _park_water(water.get("native"), snapshot, scene, frontage, facts, **({"networks": PARKING_NETWORKS} if four_checks else {}))
        proof, outside, retained = _facility_traffic(summary, snapshot, scene, site, frontage, read, facts,
                                                      incident=incident, four_checks=four_checks)
        stops = _finish(read, scene, incident=incident)
        if incident:
            retained["parking_incident"] = incident
        report = {**assessment, **proof, "step": step["op_id"], "frame": scene["frame"],
                  "bridge_version": facts.get("bridge_version"), "game_version": facts.get("game_version"),
                  "verified_peers": peers, "other_traffic_entities": outside, **(incident.result(stops, scene) if incident else {})}
        return {"report": report, "scene": scene, "binding": _park_binding(order, step),
                "frontage_before": water["native"], **retained}
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


PARK_PREVIEW_DIAGNOSTIC = "order_scope_preview_diagnostic"
PARK_APPLY_CAPABILITY = "scopedBuildingDemolition"
GROWABLE_PROTECTION_CAPABILITY = "scopedBuildingGrowableProtection"
GROWABLE_BRIDGE_VERSIONS = frozenset(sim_hold.NATIVE_PAUSE_VERSIONS)
_DIAGNOSTIC_MAX_BYTES = 256 * 1024
_DIAGNOSTIC_FIELDS = (
    "preview", "applied", "ok", "verdict", "operation", "error", "coverage", "input", "unchanged", "errorCount", "warningCount",
    "errors", "warnings", "result", "willDemolish", "demolition", "willHide", "ignoreErrorsEnabled", "zoning", "cost",
    "reason", "windowProof", "nativeCause", "nativeMaterialReport", "constructionScope", "regeneration", "buildingPreviewScope",
    "definitionObservation", "definitionScope",
    "definitionCleanupRecovery", "nativeUiClearHandoff", "nativeDefinitionFences", "nativeApplyMarkerCount", "residue",
)


def _material_report_excerpt(value: dict, limit: int) -> dict:
    """Prefer every native reason group and count to a long list of examples."""
    keys = ("schemaVersion", "status", "total", "nativeApplyMarkerCount", "source", "nativeReferenceCount", "nativeReferenceError", "referenceColumns",
            "entrance", "authoredAreaCount", "attributedAreaCount", "displayBeforeCount", "displayBeforeComplete", "unknownCount")
    summary = {key: value[key] for key in keys if key in value and len(_freeze(value[key]).encode("utf-8")) <= 1024}
    used = len(_freeze(summary).encode("utf-8")) + 1024  # Reserve room for list labels and omission counts.
    omitted = {}
    for key in ("groupsUnknown", "groups", "unknownReferences"):
        rows = value.get(key)
        if not isinstance(rows, list):
            continue
        retained = []
        summary[key] = retained
        for row in rows:
            if not isinstance(row, dict) and not (key == "unknownReferences" and isinstance(row, list)):
                continue
            item = row if key != "groupsUnknown" else {name: row[name] for name in ("Key", "count", "first") if name in row}
            size = len(_freeze(item).encode("utf-8")) + 1
            if used + size > limit:
                break
            retained.append(item)
            used += size
        if len(retained) < len(rows):
            omitted[key] = len(rows) - len(retained)
    summary["unknownReferencesComplete"] = value.get("unknownReferencesComplete") is True and not omitted.get("unknownReferences")
    summary["localProjection"] = {"diagnosticOnly": True, "omittedRows": omitted,
                                  "groupUnknownDetailsOmitted": bool(value.get("groupsUnknown"))}
    return summary


def retain_building_response(body):
    report = body.get("nativeMaterialReport") if isinstance(body, dict) else None
    limit = _DIAGNOSTIC_MAX_BYTES // 2
    if isinstance(report, dict) and len(_freeze(report).encode("utf-8")) > limit:
        return {**body, "nativeMaterialReport": _material_report_excerpt(report, limit)}
    return body


def _bounded_diagnostic(value):
    """Keep exact parsed JSON when it fits. Mark every omitted part on an oversized reply."""
    try:
        size = len(_freeze(value).encode("utf-8"))
    except (TypeError, RecursionError, UnicodeError):
        return {"complete": False, "value_type": type(value).__name__, "omitted": ["non_serializable_or_nested"]}
    if size <= _DIAGNOSTIC_MAX_BYTES:
        return {"complete": True, "bytes": size, "body": value}
    if not isinstance(value, dict):
        return {"complete": False, "bytes": size, "value_type": type(value).__name__, "omitted": ["body"]}
    kept, omitted = {}, []
    # Prioritize scalar counts and integrity over potentially large entity lists.
    fields = sorted(value, key=lambda key: (key not in ("nativeCause", "nativeMaterialReport"), key not in _DIAGNOSTIC_FIELDS,
                                            isinstance(value[key], (dict, list)), key))
    for key in fields[:128]:
        part = value[key]
        tentative = {**kept, key: part}
        if len(_freeze(tentative).encode("utf-8")) <= _DIAGNOSTIC_MAX_BYTES:
            kept[key] = part
        elif key == "nativeMaterialReport" and isinstance(part, dict):
            excerpt = _material_report_excerpt(part, _DIAGNOSTIC_MAX_BYTES // 2)
            tentative = {**kept, key: excerpt}
            if len(_freeze(tentative).encode("utf-8")) <= _DIAGNOSTIC_MAX_BYTES:
                kept[key] = excerpt
            omitted.append(f"{key}.*")
        elif isinstance(part, dict):
            fields_only = {k: v for k, v in part.items() if not isinstance(v, (dict, list))}
            tentative = {**kept, key: fields_only}
            if len(_freeze(tentative).encode("utf-8")) <= _DIAGNOSTIC_MAX_BYTES:
                kept[key] = fields_only
                omitted.append(f"{key[:160]}.*")
            else:
                omitted.append(key[:160])
        else:
            omitted.append(key[:160])
    return {"complete": False, "bytes": size, "body": kept, "omitted": omitted, "extra_keys": max(0, len(fields) - 128)}


def park_preview_diagnostic(proof: dict, path: str) -> dict:
    return {"kind": PARK_PREVIEW_DIAGNOSTIC, "usable_for_admission": False, "route": path,
            "binding": proof["binding"], "expected_scene": proof["scene"], "http_status": None,
            "bridge_version": proof["report"].get("bridge_version"), "game_version": proof["report"].get("game_version"),
            "response": None, "classified_objects": [], "post_readback": None, "state": "REQUESTED"}


def park_preview_received(diagnostic: dict, status: int, body) -> None:
    diagnostic.update(http_status=status, response=_bounded_diagnostic(body), state="RECEIVED")
    if isinstance(body, dict) and (blockers := construction_blockers(body)) is not None:
        diagnostic["formal_blockers"] = blockers


def construction_blockers(response: dict) -> dict | None:
    construction = response.get("constructionScope")
    rows = construction.get("formalBlockers") if isinstance(construction, dict) else None
    if not isinstance(rows, list):
        return None
    groups = Counter((row.get("field"), row.get("reason"), row.get("role")) for row in rows if isinstance(row, dict)
                     and all(isinstance(row.get(key), str) and row[key] for key in ("field", "reason"))
                     and (row.get("role") is None or isinstance(row["role"], str)))
    details = _bounded_diagnostic(rows)
    if not details["complete"]:
        excerpt, retained_size = [], 2
        for row in rows:
            size = len(_freeze(row).encode("utf-8")) + bool(excerpt)
            if retained_size + size > _DIAGNOSTIC_MAX_BYTES:
                break
            excerpt.append(row)
            retained_size += size
        details.update(body=excerpt, omitted_count=len(rows) - len(excerpt))
    dispatch = construction.get("dispatchRefusal")
    return {"count": len(rows), "groups": [{"field": field, "reason": reason, "role": role, "count": count}
                                          for (field, reason, role), count in groups.items()],
            "complete": sum(groups.values()) == len(rows), "details": details,
            **({"dispatch": dispatch} if isinstance(dispatch, str) and dispatch else {})}


def native_building_failure(response, tools, scene, *, cleanup_verified: bool = False) -> dict:
    """Keep the native cause separate from cleanup and only attribute a legacy recovery to the same scene."""
    response = response if isinstance(response, dict) else {}
    tools = tools if isinstance(tools, dict) else {}
    trigger = response.get("nativeCause")
    recovery = tools.get("definitionCleanupRecovery")
    recovery = recovery if isinstance(recovery, dict) else {}
    handback = tools.get("nativeUiClearHandoff")
    handback = handback if isinstance(handback, dict) else {}
    scene_stamp = definition_evidence.scene_stamp(scene)

    def code(value):
        return value if isinstance(value, str) and value.isprintable() and len(value) <= 256 else None

    cause = None
    if isinstance(trigger, dict) and code(trigger.get("reason")):
        cause = {"source": "response.nativeCause", "reason": trigger["reason"], "detail": _bounded_diagnostic(trigger)}
    elif (scene_stamp is not None and definition_evidence.scene_stamp(recovery.get("scene")) == scene_stamp
          and code(recovery.get("reason"))):
        cause = {"source": "/build/tools/status.definitionCleanupRecovery", "reason": recovery["reason"]}
    elif reason := code(response.get("reason")):
        cause = {"source": "response.reason", "reason": reason}

    window = definition_evidence.window_proof(response.get("windowProof"))
    if window is None and handback.get("pending") is True:
        window = definition_evidence.window_proof(handback.get("windowProof"), phase="handback")
    fenced = (response.get("nativeHandbackPending") is True or tools.get("hubPreviewCleanupPending") is True or tools.get("hubPreviewCleanupNeedsReload") is True
              or handback.get("pending") is True or recovery.get("bridgeHoldingTool") is True)
    reload_needed = (tools.get("hubPreviewCleanupNeedsReload") is True or recovery.get("status") == "REVIEW_OR_SAFE_RELOAD_REQUIRED"
                     or fenced and handback.get("passiveHandbackPossible") is False)
    applied = response.get("applied") if type(response.get("applied")) is bool else None
    if cleanup_verified and applied is False:
        action, note = "PAUSE_OWNERSHIP_RECHECK", "原生清场已独立核实；交还模拟前仍须按原暂停归属和四条停手线复核"
    elif reload_needed:
        action, note = ("REGISTERED_BASELINE_REVIEW",
                        "保留暂停；按回滚流程只读核对本单基准档和影响。原生围栏未解时，须经市长批准，由市长载入已核基准档并重采")
    elif applied is not False:
        action, note = "RECONCILE_APPLY", "保留暂停；只读核实正式请求的实际结果和清场，结果未定不得恢复或重发"
    else:
        action, note = "READ_PAUSED_CLEANUP", "保留暂停；只读复核原生清场和四条停手线，未证实前不得恢复或重发"
    residue = tools.get("residue")
    blockers = construction_blockers(response)
    return {"cause": cause, "native_error": code(response.get("error")), "native_response_reason": code(response.get("reason")),
            **({"formal_blockers": blockers} if blockers is not None else {}),
            "window_proof": window, "applied": applied,
            "recovery": {"action": action, "note": note, "cleanup_verified": cleanup_verified,
                         "fenced": fenced and not cleanup_verified, "previous_fence": fenced,
                         "native_status": code(recovery.get("status")), "active_tool": code(tools.get("activeTool")),
                         "apply_markers": tools.get("nativeApplyMarkerCount") if type(tools.get("nativeApplyMarkerCount")) is int else None,
                         "residue": {key: residue[key] for key in definition_evidence.RESIDUE
                                     if type(residue.get(key)) is int} if isinstance(residue, dict) else None}}


def placement_has_existing_effects(body, *, construction: dict | None = None) -> bool:
    if construction is not None:
        return bool(_construction_removals(construction) if "roadTopology" in construction else _construction_impact(construction)[2])
    if not isinstance(body, dict):
        return False
    result = body.get("result") or {}
    demolish = body.get("willDemolish") or {}
    return (body.get("verdict") == "needs_approval" or bool(body.get("willHide"))
            or isinstance(result, dict) and any(result.get(k) for k in ("modified", "deletedCount", "deleted"))
            or isinstance(demolish, dict) and any(demolish.get(k) for k in ("count", "items")))


def ordinary_placement_scope(order: dict, step: dict, state: dict, read) -> dict:
    """Add native impact proof to a normal, already admitted facility placement."""
    try:
        zp.paused_stamp(state)
        scene = local._scene(state)
        before = read("/state")
        zp.paused_stamp(before)
        _require(local._scene(before) == scene, "ORDER_SCOPE_SCENE", "设施预演前后的原生场景不一致")
        facts = _read_checked(read, scene)
        return {"scene": scene, "binding": _park_binding(order, step),
                "report": {"step": step["op_id"], "frame": scene["frame"], "bridge_version": facts.get("bridge_version"),
                           "game_version": facts.get("game_version")}}
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), str(exc)) from exc


def placement_definition_baseline(read, scene: dict, *, handshake: dict | None = None) -> dict:
    """Read a same-scene native definition fingerprint with no control request."""
    if handshake is None:
        handshake = read("/ping")
    current = read("/state")
    try:
        zp.paused_stamp(current)
    except zp.Rejected as exc:
        raise ScopeRejected(exc.code, str(exc)) from exc
    _require(local._scene(current) == scene, "ORDER_SCOPE_DEFINITIONS", "定义基线读取前场景、模拟帧或编辑计数已变")
    status = read("/build/tools/status", sample="cleanup")
    baseline = definition_evidence.tool_baseline(status, state=current, handshake=handshake)
    _require(baseline is not None, "ORDER_SCOPE_DEFINITIONS", {
        "reason": "当前工具或原生定义表不能证明是同一静态基线", "tools": _bounded_diagnostic(status)})
    return baseline


def construction_refusal_clean_envelope(body, stage: dict, *, phase: str) -> bool:
    if (not isinstance(body, dict) or body.get("applied") is not False or body.get("nativeHandbackPending") is True
            or not definition_evidence.supports_construction_scope(stage.get("handshake"))):
        return False
    report = body.get("constructionScope")
    if (not isinstance(report, dict) or type(report.get("schemaVersion")) is not int or report["schemaVersion"] != 1
            or report.get("phase") != phase or report.get("status") != "CLEARED"
            or report.get("ownedCleanupVerified") is not True or report.get("formalStatus") != "BLOCKED"
            or not isinstance(report.get("formalBlockers"), list)):
        return False
    validator = definition_evidence.preview_scope if phase == "preview" else definition_evidence.operation_scope
    return validator(body, before=stage["baseline"]) is not None


def confirm_construction_preview_refusal_clean(body, stage: dict, read) -> bool:
    if not construction_refusal_clean_envelope(body, stage, phase="preview"):
        return False
    sampled = placement_definition_baseline(read, stage["scene"], handshake=stage["handshake"])
    return definition_evidence.same_baseline(sampled, stage["baseline"])


_SCOPED_BUILDING_OPERATIONS = {"/build/place": "place_building", "/build/place/roadside": "place_roadside",
                               "/build/place/shoreline": "place_shoreline"}
_BUILDING_MATERIAL_ROLES = {"building", "edge", "node", "lane", "aggregate", "area", "zoneBlock", "object"}
_REGENERATION_ROLES = {"edge", "node", "lane"}
_GREEN_DISTRICT_ROLES = {"green", "greenspace", "park", "reserve", "protected", "ecology", "绿地", "公园", "保护区", "保留绿地", "生态"}


def construction_cover_context(plan: dict, order: dict, step: dict, get_layout) -> dict | None:
    facilities = [item for item in plan.get("facilities", ()) if item.get("id") == step["source"]
                  and item.get("phase") == order["phase"] and item.get("prefab") == step["expect"].get("prefab")]
    if len(facilities) != 1 or facilities[0].get("place") not in ("free", "roadside"):
        return None  # A shoreline placeholder has no independently approved heading.
    site = get_layout()[3].get(step["source"])
    if site is None or not all(sc._finite_num(side) and side > 0 for side in site.size):
        return None
    angle = math.radians(site.rotation)
    outline = city_plan._corners((site.at, (math.cos(angle), -math.sin(angle)), site.size[0] / 2, site.size[1] / 2))
    return {"site": site, "outline": outline, "rect": city_plan._bbox(outline), "plan": plan, "order": order}


def _cover_protected_boundaries(context: dict) -> list[tuple[str, list[tuple[float, float]]]]:
    plan, order = context["plan"], context["order"]
    records = [(row["id"], row.get("z_layer") or "0m", row["polygon"]) for row in plan.get("reserves", ())]
    code = "ORDER_SCOPE_COVER"
    plan_path = order.get("plan")
    _require(isinstance(plan_path, str) and bool(plan_path), code, "缺审批方案位置，无法定位空间保护登记")
    path = Path(plan_path).parent.parent / "spatial-registry.json"
    try:
        registry = load_json(str(path))
    except (OSError, ValueError) as exc:
        raise ScopeRejected(code, {"reason": "空间保护登记缺失或不可读", "file": str(path), "error": str(exc)}) from exc
    _require(isinstance(registry, dict) and ("identity" not in registry or isinstance(registry["identity"], dict))
             and all(isinstance(registry.get(key), list) for key in ("districts", "reserved_corridors")),
             code, {"reason": "空间登记缺显式保护清单或身份结构", "file": str(path)})
    for field, kind in (("save_id", str), ("synthetic", bool)):
        identities = raw_identity_values(registry, field)
        expected = order.get(field)
        _require(type(expected) is kind and identities and all(type(value) is kind and value == expected for _, value in identities),
                 code, {"reason": "空间登记与本工单存档身份不符或登记身份冲突", "file": str(path), "field": field})
    # Older same-save geometries still exclude coverage. Only the current signed plan authorizes the lot.
    for key, label in (("reserved_corridors", "name"), ("districts", "id")):
        for row in registry[key]:
            valid = isinstance(row, dict) and isinstance(row.get(label), str) and bool(row[label].strip())
            layer = row.get("z_layer") if isinstance(row, dict) else None
            _require(valid and isinstance(layer, str) and layer in sc.Z_LAYER_OFFSETS_M,
                     code, {"reason": "空间登记对象缺名称、有效层位或几何结构", "file": str(path), "section": key})
            rect = row.get("rect")
            _require(isinstance(rect, list) and len(rect) == 4 and all(sc._finite_num(point) for point in rect),
                     code, {"reason": "空间登记对象缺有效矩形", "file": str(path), "protected": row[label]})
            x0, z0, x1, z1 = rect
            bounds = _construction_rect((min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1)))
            name = row[label]
            if key == "districts":
                raw_role = row.get("role")
                role = raw_role.strip().casefold() if isinstance(raw_role, str) else ""
                if role in city_plan.GROWABLE_KINDS:
                    continue  # The registry labels a known ordinary land use; plan and corridor protections still apply.
                if role not in _GREEN_DISTRICT_ROLES:
                    name = f"{name}（保护属性未证）"
            records.append((name, layer, _rect_corners(bounds)))
    return [(name, [city_plan._xz(point) for point in polygon]) for name, layer, polygon in records
            if abs(sc.Z_LAYER_OFFSETS_M[layer]) < city_plan.LEVEL_GAP_M]


def _construction_rect(value) -> tuple:
    _require(isinstance(value, (list, tuple)) and len(value) == 4 and all(sc._finite_num(point) for point in value)
             and value[0] < value[2] and value[1] < value[3], "ORDER_SCOPE_COVER", "缺有界且有效的原生占地矩形")
    return tuple(value)


def _construction_rect_param(rect: tuple) -> str:
    return ",".join(str(point) for point in rect)


def _rect_corners(rect: tuple) -> list[tuple[float, float]]:
    x0, z0, x1, z1 = rect
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]


def _contains_rect(outer: tuple, inner: tuple) -> bool:
    return outer[0] <= inner[0] < inner[2] <= outer[2] and outer[1] <= inner[1] < inner[3] <= outer[3]


def _inside_cover_rect(rect: tuple, point: tuple) -> bool:
    return rect[0] <= point[0] <= rect[2] and rect[1] <= point[2] <= rect[3]


def _cover_rectangle(context: dict, value, *, footprints: list[list[tuple[float, float]]] | None = None) -> tuple:
    lot = _construction_rect(value)
    _require(_contains_rect(context["rect"], lot),
             "ORDER_SCOPE_COVER", {"reason": "原生预演Lot超出批准占地，须用交集重新取得预演摘要", "approved": context["rect"], "native": lot})
    corners = _rect_corners(lot)
    if site := context.get("site"):
        yaw = math.radians(site.rotation)
        sine, cosine = math.sin(yaw), math.cos(yaw)
        # Numerical tolerance only for the approved double-precision transform, not a site margin.
        epsilon = 8 * math.ulp(max(1.0, *map(abs, site.at), *site.size))
        for x, z in corners:
            dx, dz = x - site.at[0], z - site.at[1]
            _require(abs(dx * cosine - dz * sine) <= site.size[0] / 2 + epsilon
                     and abs(dx * sine + dz * cosine) <= site.size[1] / 2 + epsilon,
                     "ORDER_SCOPE_COVER", "原生矩形角点超出原批准的有向Lot边界")
    for name, boundary in _cover_protected_boundaries(context):
        for polygon in footprints if footprints is not None else (corners,):
            _require(not (polyline_intersects_polygon([*polygon, polygon[0]], boundary)
                          or polyline_intersects_polygon([*boundary, boundary[0]], polygon)),
                     "ORDER_SCOPE_COVER", {"reason": "实际覆盖对象与有据的保留绿地或保护走廊相交", "protected": name})
    return lot


def _regeneration_originals(rows) -> dict:
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(rows, list) and 0 < len(rows) <= 8192, code, "缺完整的版本化再生成原件")
    originals = {}
    for row in rows:
        ref = sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) else None
        role = row.get("role") if isinstance(row, dict) else None
        modified = row.get("reportedModified") if isinstance(row, dict) else None
        _require(ref is not None and ref not in originals and isinstance(role, str) and role in _REGENERATION_ROLES
                 and type(modified) is bool, code, "再生成原件例表有重复、未知实体类型或缺影响分类")
        originals[ref] = (role, modified)
    return originals


def _regeneration_frontage(value) -> tuple:
    frontage = tuple(sc.voltage_edge_key(value.get(key)) for key in ("edge", "start", "end")) if isinstance(value, dict) else ()
    _require(len(frontage) == 3 and None not in frontage and len(set(frontage)) == 3,
             "ORDER_SCOPE_NATIVE_IMPACT", "再生成证明缺不同版本化临街边与两端节点")
    return frontage


def _snapshot_frontage(snapshot: dict, ref: tuple[int, int]) -> tuple:
    graph = snapshot["road_graph"]
    road = jr._native_rows(graph["roads"], "road", "工单原批准临街").get(ref)
    _require(isinstance(road, dict) and road.get("partOfBuilding") is False, "ORDER_SCOPE_ACCESS", "未对回原生公共临街道路版本")
    nodes, _ = jr._index_graph(graph)
    ends = tuple(sc.voltage_edge_key((nodes.get(road.get(key)) or {}).get("node")) for key in ("startNode", "endNode"))
    _require(None not in ends and ends[0] != ends[1], "ORDER_SCOPE_ACCESS", "缺原临街道路的两个版本化端点")
    return ref, *ends


def construction_access_authority(plan: dict, order: dict, step: dict, params: dict, scene: dict, get_layout, read,
                                  *, local_scope: dict | None = None, snapshot=None, four_checks: bool = False) -> dict:
    """Resolve the public frontage for an exact approved position and heading. No proof adds no exception."""
    try:
        context = construction_cover_context(plan, order, step, get_layout)
        _require(context is not None, "ORDER_SCOPE_ACCESS", "入口许可须有原批准的固定设施地址、尺寸与朝向")
        facility = next(item for item in plan["facilities"] if item["id"] == step["source"] and item["phase"] == order["phase"])
        signed = city_plan._facility_step(plan, facility, context["site"])
        _require(signed["route"] == step["route"] and signed["params"] == step["params"] and params == signed["params"]
                 and all(sc._finite_num(params.get(key)) for key in ("x", "z", "rotation")),
                 "ORDER_SCOPE_ACCESS", "本次位置、朝向或资产与原批准入口的请求不符")
        locally_verified = (local_scope is not None and "traffic_snapshot" in local_scope
                            and local_scope["report"]["step"] == step["op_id"])
        if locally_verified:
            _require(local_scope["binding"] == _park_binding(order, step) and local_scope["scene"] == scene,
                     "ORDER_SCOPE_ACCESS", "已有临街证据与当前批准步骤或暂停场景不同")
            refs = local_scope["report"]["frontage_roads"]
            _require(len(refs) == 1, "ORDER_SCOPE_ACCESS", "本次只支持原批准唯一门前道路")
            ref = tuple(map(int, refs[0].split(":")))
            frozen = local_scope["traffic_snapshot"]
        else:
            frozen = snapshot() if callable(snapshot) else None
            _require(frozen is not None, "ORDER_SCOPE_ACCESS", "缺原批准工单的同一份原生路网快照")
            frozen_scene = local._scene(frozen["state"])
            _require(frozen_scene["city_name"] == scene["city_name"] and all(
                frozen_scene["identity"].get(key) == scene["identity"].get(key) and scene["identity"].get(key) is not None
                for key in ("sessionGuid", "loadGeneration", "instigatorGuid", "loadedFrameIndex")),
                "ORDER_SCOPE_ACCESS", "原批快照与当前实际载入不是同一原生场景")
            if facility["place"] == "roadside":
                ref = _park_frontage(frozen, plan, facility, get_layout()[2], context["site"])
            else:
                ref = _free_facility_frontage(plan, frozen, context["site"])
        frontage = _snapshot_frontage(frozen, ref)
        road = jr._native_rows(frozen["road_graph"]["roads"], "road", "原批门前道路")[ref]
        width = city_plan._prefab_number(plan, road["prefab"], "network", "width")
        _require(sc.road_curve_points(road) is not None and sc._finite_num(width) and width > 0,
                 "ORDER_SCOPE_ACCESS", "门前道路缺真实贝塞尔曲线或原批路幅")
        authority = {"frontage": frontage, "snapshot": frozen, "scene": scene, "local": locally_verified,
                     "site": context["site"], "road": road, "width": width, "four_checks": four_checks}
        if not locally_verified:
            confirm_construction_access_roads(authority, read)
        return authority
    except ScopeRejected:
        raise
    except (pilot.PilotEvidenceError, jr.BriefError, AttributeError, IndexError, KeyError, OSError, StopIteration, TypeError, ValueError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_ACCESS"), str(exc)) from exc


def confirm_construction_access_roads(authority: dict, read, *, internal_roads: dict | None = None,
                                      attachment: dict | None = None) -> None:
    _, start, end = authority["frontage"]
    snapshot = authority["snapshot"]
    try:
        if internal_roads:
            allowed, verify = _internal_road_checks(snapshot["road_graph"], internal_roads, attachment=attachment)
            verify(pilot._live_graph(read, snapshot, [start[0], end[0]], unrelated_new_road=allowed))
        else:
            pilot._live_graph(read, snapshot, [start[0], end[0]], **({"facility_topology": True} if authority.get("four_checks") else {}))
    except (pilot.PilotEvidenceError, jr.BriefError, KeyError, TypeError, ValueError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_ACCESS"), str(exc)) from exc


def construction_access_t(authority: dict, value) -> tuple[float, float]:
    from plan_executor import _road_curve

    code = "ORDER_SCOPE_ACCESS"
    _require(sc._finite_num(value) and 0 < value < 1, code, "入口须是既有路段内部的原生曲线参数")
    at = city_plan._bezier(_road_curve(authority["road"]), value)
    site = authority["site"]
    yaw = math.radians(site.rotation)
    dx, dz = at[0] - site.front[0], at[1] - site.front[1]
    lateral = dx * math.cos(yaw) - dz * math.sin(yaw)
    forward = dx * math.sin(yaw) + dz * math.cos(yaw)
    epsilon = 8 * math.ulp(max(1.0, *map(abs, site.at), *site.size))
    _require(abs(lateral) <= site.size[0] / 2 + epsilon and -epsilon <= forward <= authority["width"] / 2 + city_plan.ROAD_ACCESS_M,
             code, {"reason": "版本正确的道路上，原生入口仍超出本设施正面", "curve_position": value, "road_point": at})
    return at


def _frontage_float_error(road: dict) -> float:
    # Game.dll evaluates the cubic with float3. Bound float32 roundoff across the control coordinates;
    # this only compares two projections of the same curve and does not enlarge the approved facade.
    coordinates = [road[end][axis] for end in ("start", "end") for axis in ("x", "z")]
    controls = road.get("controls")
    if isinstance(controls, list) and len(controls) == 6:
        coordinates.extend(controls[axis] for axis in (0, 2, 3, 5))
    rounding = 16 * 2 ** -24
    return math.sqrt(2) * (rounding / (1 - rounding)) * max(1.0, *map(abs, coordinates))


def _construction_access_refs(value, *, nonempty: bool = True) -> set:
    refs = [sc.voltage_edge_key(row) for row in value] if isinstance(value, list) else None
    _require(refs is not None and (refs or not nonempty) and None not in refs and len(set(refs)) == len(refs),
             "ORDER_SCOPE_ACCESS", "入口证明缺完整、唯一的原生版本清单")
    return set(refs)


def _construction_access_position(value) -> tuple:
    axes = tuple(value.get(axis) for axis in ("x", "y", "z")) if isinstance(value, dict) else ()
    _require(len(axes) == 3 and all(sc._finite_num(axis) for axis in axes), "ORDER_SCOPE_ACCESS", "缺原生入口或门前曲线坐标")
    return axes


def _construction_attachment(scope: dict, authority: dict, *, readback: bool = False) -> tuple:
    if authority.get("four_checks"):
        return _construction_topology_attachment(scope, authority, readback=readback)
    code = "ORDER_SCOPE_ACCESS"
    status = "APPLIED_FRONTAGE_ATTACHMENT_VERIFIED" if readback else "APPROVED_FRONTAGE_ATTACHMENT"
    _require(isinstance(scope, dict) and type(scope.get("schemaVersion")) is int and scope["schemaVersion"] == 1
             and scope.get("status") == status and scope.get("topologyComplete") is True
             and scope.get("bidirectionalVerified") is True and scope.get("entryAndExitVerified") is readback,
             code, "缺原生接入、原有接续保留或正式双向读回")
    frontage = _regeneration_frontage(scope.get("frontage"))
    root = sc.voltage_edge_key(scope.get("root"))
    _require(frontage == authority["frontage"] and root is not None and root not in frontage,
             code, "本设施的新接入未对回原批门前道路及现有端点")
    lot = scope.get("frontageLot")
    size = tuple(lot.get(key) for key in ("halfWidth", "halfDepth")) if isinstance(lot, dict) else ()
    _require(len(size) == 2 and all(sc._finite_num(value) and value > 0 for value in size), code, "缺原生设施正面边界")
    old_rows, new_rows = scope.get("originalConnections"), scope.get("addedConnections")
    _require(isinstance(old_rows, list) and isinstance(new_rows, list) and new_rows
             and all(isinstance(row, dict) for row in old_rows + new_rows), code, "缺既有和新增端口的完整原生清单")
    original_nodes, originals = set(), []
    for row in old_rows:
        node, t = sc.voltage_edge_key(row.get("node")), row.get("curvePosition")
        edges = _construction_access_refs(row.get("edges"))
        _require(node is not None and node not in original_nodes and node not in frontage and sc._finite_num(t) and 0 <= t <= 1
                 and frontage[0] in edges, code, "旧端口缺版本、曲线参数或门前道路的反向连接")
        original_nodes.add(node)
        originals.append((node, t, tuple(sorted(edges))))
    new_nodes, modes, stable, exact = set(), set(), [], []
    for row in new_rows:
        node, owner, prefab = (sc.voltage_edge_key(row.get(key)) for key in ("node", "owner", "prefab"))
        edges = _construction_access_refs(row.get("privateEdges"))
        requirements = row.get("requiredModes")
        _require(None not in (node, owner, prefab) and node != owner and node not in {root, *frontage, *original_nodes, *new_nodes}
                 and owner not in {*frontage, *original_nodes} and not edges.intersection(frontage)
                 and row.get("parameterKind") == "NATIVE_BEZIER_T" and isinstance(requirements, list)
                 and 0 < len(requirements) <= 2 and all(mode in ("VEHICLE", "PEDESTRIAN") for mode in requirements)
                 and len(set(requirements)) == len(requirements), code, "新增端口缺本设施归属、独立附属边或原生通行方式")
        position = _construction_access_position(row.get("position"))
        point = _construction_access_position(row.get("frontagePoint"))
        t = row.get("curvePosition")
        road_point = construction_access_t(authority, t)
        _require(math.dist(road_point, (point[0], point[2])) <= _frontage_float_error(authority["road"]),
                 code, "原生入口投影与已核门前道路曲线不符")
        new_nodes.add(node)
        modes.update(requirements)
        effect = (prefab, t, position, point, tuple(sorted(requirements)))
        stable.append(effect)
        exact.append((node, owner, tuple(sorted(edges)), effect))
    for mode, stem in (("VEHICLE", "vehicle"), ("PEDESTRIAN", "pedestrian")):
        lanes = scope.get(stem + "Lanes")
        required = readback and mode in modes
        _require(scope.get("permanent" + stem.title() + "PathVerified") is required
                 and (isinstance(lanes, list) if readback else lanes is None), code, "正式回执未核实实际适用的双向通行方式")
        if readback:
            _require(bool(_construction_access_refs(lanes, nonempty=required)) is required,
                     code, "正式回执缺适用通行方式的永久车道或步道版本")
    return (frontage, size, tuple(sorted(originals)), tuple(sorted(stable))), (root, tuple(sorted(exact)))


def _construction_topology_attachment(scope: dict, authority: dict, *, readback: bool) -> tuple:
    code = "ORDER_SCOPE_ACCESS"
    status = "APPLIED_FRONTAGE_ATTACHMENT_VERIFIED" if readback else "APPROVED_FRONTAGE_ATTACHMENT"
    _require(isinstance(scope, dict) and type(scope.get("schemaVersion")) is int and scope["schemaVersion"] == 2
             and scope.get("policy") == "APPROVED_FACILITY_FRONTAGE_TOPOLOGY" and scope.get("status") == status
             and scope.get("topologyComplete") is True and scope.get("bidirectionalVerified") is True
             and (not readback or scope.get("facilityRoadAttached") is True),
             code, "缺设施自身接入、原有接续保留或正式实物回读")
    frontage, root = _regeneration_frontage(scope.get("frontage")), sc.voltage_edge_key(scope.get("root"))
    _require(frontage == authority["frontage"] and root is not None and root not in frontage,
             code, "门口设施、既有路段或原端点与批准不符")
    old, added = scope.get("originalConnections"), scope.get("addedConnections")
    _require(isinstance(old, list) and isinstance(added, list) and added
             and all(isinstance(row, dict) for row in old + added), code, "缺新旧端口逐实体证明")
    originals, installed = {}, {}
    for row in old:
        node = sc.voltage_edge_key(row.get("node"))
        edges = _construction_access_refs(row.get("edges"))
        _require(node is not None and node not in originals and node not in frontage and frontage[0] in edges,
                 code, "既有接续缺版本或原道路逆向连接")
        originals[node] = tuple(sorted(edges))
    for row in added:
        node, owner = (sc.voltage_edge_key(row.get(key)) for key in ("node", "owner"))
        _require(node is not None and owner is not None and node != owner
                 and node not in {root, *frontage, *originals, *installed} and owner not in {*frontage, *originals},
                 code, "新增端口的实体版本或所属设施无法核实")
        installed[node] = owner
    return (frontage, tuple(sorted(originals.items()))), (root, tuple(sorted(installed.items())))


def _building_regeneration(body: dict, material: dict) -> dict:
    value = material.get("regeneration")
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(value, dict) and type(value.get("schemaVersion")) is int and value["schemaVersion"] == 1
             and value.get("status") == "VERIFIED_NO_SUBSTANTIVE_CHANGE" and value.get("complete") is True,
             code, "现有道路原件缺原生逐对象完整的再生成等价证明")
    digest = value.get("sceneSha256")
    _require(isinstance(digest, str) and len(digest) == 64 and all(char in "0123456789abcdef" for char in digest),
             code, "再生成批准摘要不可用")
    originals = _regeneration_originals(value.get("originals"))
    frontage = _regeneration_frontage(value.get("frontage"))
    result = body.get("result")
    reported = value.get("reportedModified")
    _require(len(originals) == material["originalCount"] and type(reported) is int and reported == sum(mark for _, mark in originals.values())
             and isinstance(result, dict) and type(result.get("modified")) is int and result["modified"] == reported
             and all(sc.voltage_edge_key(row["original"]) in originals
                     and originals[sc.voltage_edge_key(row["original"])][0] == row["role"]
                     for row in material["samples"] if row["original"] is not None)
             and all(ref not in originals or originals[ref][0] == role for ref, role in zip(frontage, ("edge", "node", "node"))),
             code, "再生成证明未能逐版本对回所有现有实体及报告的修改项")
    _regeneration_modified_rows(body, value)
    return value


def _building_preview_material(body: dict, operation: str, *, allow_regeneration: bool = False) -> dict:
    material = body.get("buildingPreviewScope")
    valid = isinstance(material, dict) and type(material.get("schemaVersion")) is int and material["schemaVersion"] == 1
    _require(valid and body.get("operation") == operation and material.get("status") == "OWNED_PREVIEW_MATERIAL"
             and material.get("safeCleanup") is True and type(material.get("formalCreationEligible")) is bool
             and "formalRefusal" in material and sc.voltage_edge_key(material.get("root")) is not None,
             "ORDER_SCOPE_NATIVE_IMPACT", "本次原生放置预演缺可撤销材料与正式写入范围的证明")
    eligible, refusal = material["formalCreationEligible"], material["formalRefusal"]
    counts, samples = material.get("counts"), material.get("samples")
    total, originals, truncated = (material.get(key) for key in ("total", "originalCount", "truncated"))
    _require((refusal is None if eligible else isinstance(refusal, str) and bool(refusal))
             and type(total) is int and type(originals) is int and 0 <= originals <= total and 0 < total <= 8192
             and isinstance(counts, dict) and set(counts) <= _BUILDING_MATERIAL_ROLES and "building" in counts
             and all(type(n) is int and n > 0 for n in counts.values()) and sum(counts.values()) == total
             and isinstance(samples, list) and len(samples) == min(20, total)
             and all(isinstance(row, dict) and isinstance(row.get("role"), str) and row["role"] in counts
                     and "original" in row for row in samples)
             and type(truncated) is bool and truncated == (total > 20),
             "ORDER_SCOPE_NATIVE_IMPACT", "原生放置预演的材料计数、范围或正式拒绝原因不完整")
    # Native prioritizes rows with existing objects. An explicit null means a new entity.
    sample_entities = {sc.voltage_edge_key(row.get("entity")) for row in samples}
    sample_originals = {sc.voltage_edge_key(row["original"]) for row in samples if row["original"] is not None}
    all_originals_sampled = not truncated or any(row["original"] is None for row in samples)
    _require(None not in (sample_entities | sample_originals) and len(sample_entities) == len(samples)
             and (len(sample_originals) == originals if all_originals_sampled else 0 < len(sample_originals) <= originals)
             and (not eligible or originals == 0 or allow_regeneration),
             "ORDER_SCOPE_NATIVE_IMPACT", "原生放置预演的既有实体验证或版本化样例不一致")
    if eligible and originals:
        _building_regeneration(body, material)
    return material


def _construction_impact(scope: dict) -> tuple[dict, dict, set]:
    impact = scope.get("actualImpact")
    four_checks = "roadTopology" in scope
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(impact, dict) and impact.get("complete") is True and isinstance(impact.get("originals"), list)
             and isinstance(impact.get("existingMarkers"), list) and isinstance(impact.get("growableDemolitionCandidates"), list)
             and type(impact.get("nativeValidationPassed")) is bool
             and (four_checks or type(impact.get("temporaryMarkerCount")) is int and impact["temporaryMarkerCount"] >= 0),
             code, "缺原生有效范围内的完整既有对象和标记")
    originals, markers = {}, {}
    for row in impact["originals"]:
        ref = sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) else None
        _require(ref is not None and ref not in originals and all(isinstance(row.get(key), str) and row[key]
                 for key in ("role", "effect")) and (four_checks or type(row.get("reportedModified")) is bool),
                 code, "既有实体影响缺版本、分类、效果或存在重复")
        originals[ref] = (row["role"], row["effect"], None if four_checks else row["reportedModified"])
    for row in impact["existingMarkers"]:
        ref = sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) else None
        _require(ref is not None and ref not in markers and type(row.get("mask")) is int and row["mask"] > 0,
                 code, "既有实体标记缺原生身份、实际遮盖记录或存在重复")
        markers[ref] = row["mask"]
    candidates = [sc.voltage_edge_key(row) for row in impact["growableDemolitionCandidates"]]
    _require(None not in candidates and len(set(candidates)) == len(candidates), code, "自长拆除候选缺唯一的原生实体版本")
    return originals, markers, set(candidates)


def _construction_removals(scope: dict) -> dict:
    rows = scope["actualImpact"].get("removals")
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(rows, list), code, "缺逐件原生拆除清单")
    removals = {}
    for row in rows:
        ref = sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) else None
        _require(ref is not None and ref not in removals and row.get("effect") in
                 ("APPROVED_GROWABLE_CANDIDATE", "AUTHORIZED_ORDINARY_REMOVAL"), code, "实际拆除含未知或未批准对象")
        removals[ref] = row
    return removals


def _construction_demolition_param(refs, *, declared_limit=None) -> str:
    # ScopedBuildingApply.TryConstructionDemolition reads the decoded ASCII value.
    limit = 1024
    refs = sorted(refs)
    if declared_limit is not None:
        _require(type(declared_limit) is int and declared_limit == limit, "ORDER_SCOPE_APPLY_EVIDENCE", "原生拆除授权编码上限与桥合同不符")
    _require(all(0 < part <= 2_147_483_647 for ref in refs for part in ref), "ORDER_SCOPE_APPLY_EVIDENCE", "拆除实体版本超出原生编号范围")
    value = ",".join(f"{index}:{version}" for index, version in refs)
    _require(len(value) <= limit, "NATIVE_CONSTRUCTION_DEMOLITION_AUTHORIZATION_TOO_LARGE",
             {"objects": len(refs), "value_bytes": len(value), "limit_bytes": limit, "reason": "完整原生拆除名单超出正式请求授权字段长度"})
    return value


def _construction_covers(scope: dict, *, include_removals: bool = False) -> dict:
    covers = {}
    code = "ORDER_SCOPE_COVER"
    markers = [row for row in scope["actualImpact"]["existingMarkers"] if row.get("effect") == "AUTHORIZED_ORDINARY_COVER"]
    if include_removals and "roadTopology" in scope:
        markers.extend(row for row in _construction_removals(scope).values() if row["effect"] == "AUTHORIZED_ORDINARY_REMOVAL")
    for mark in markers:
        removing = mark["effect"] == "AUTHORIZED_ORDINARY_REMOVAL"
        status = "VERIFIED_NATIVE_REMOVAL_TARGET" if removing else "VERIFIED_NATIVE_COVER_TARGET"
        ref, cover, target = sc.voltage_edge_key(mark.get("entity")), mark.get("cover"), mark.get("target")
        _require(ref is not None and ref not in covers and (removing or mark.get("mask") == 4) and isinstance(cover, dict)
                 and cover.get("status") == status and cover.get("unknownComponent") is None
                 and cover.get("category") in ("ORDINARY_TREE", "ORDINARY_PLANT", "ORDINARY_DECORATION")
                 and sc.voltage_edge_key(cover.get("entity")) == ref
                 and isinstance(target, dict) and sc.voltage_edge_key(target.get("entity")) == ref and target.get("state") == "EXISTING"
                 and target.get("building") is False and target.get("ownerComponent") is False and "owner" in target and target["owner"] is None,
                 code, "覆盖对象缺当前原生版本、普通植被分类或无附属关系的证据")
        prefab, flags, protection = (target.get(key) for key in ("prefab", "nativeFlags", "protection"))
        _require(all(isinstance(block, dict) for block in (prefab, flags, protection))
                 and prefab.get("status") == "OBSERVED" and isinstance(prefab.get("name"), str) and prefab["name"]
                 and sc.voltage_edge_key(prefab.get("entity")) is not None
                 and sc.voltage_edge_key(prefab.get("entity")) == sc.voltage_edge_key(cover.get("prefab"))
                 and not city_plan.is_protected(prefab["name"]) and (removing or flags.get("override") is True)
                 and all(flags.get(key) is False for key in ("temporary", "deleted", "error"))
                 and (removing or flags.get("warning") is False and flags.get("overridden") is False)
                 and protection.get("historicalBuilding") is not True
                 and all(protection.get(key) is False for key in ("signaturePrefab", "placeableZonedBuildingPrefab",
                         "placeableZonedInstance", "uniquePrefab", "uniqueInstance", "nativeComponent")),
                 code, "覆盖对象可能是受保护、历史、附属或具功能的资产")
        bounds = cover.get("bounds")
        _require(isinstance(bounds, dict), code, "缺覆盖对象的原生绝对边界")
        rect = _construction_rect([bounds.get(key) for key in ("minX", "minZ", "maxX", "maxZ")])
        plant = None
        if cover.get("boundaryBasis") == "NATIVE_TREE_PLANTING_POINT":
            _require(cover["category"] == "ORDINARY_TREE", code, "只有原生确认的普通树可按植点判断批准地块")
            plant = _construction_access_position(cover.get("plantingPoint"))
            if target.get("position") is not None:  # The native target reports the exact same ECS Transform.
                _require(plant == _construction_access_position(target["position"]), code, "同一版本树的两个原生植点不一致")
        covers[ref] = (sc.voltage_edge_key(cover["prefab"]), cover["category"], rect, plant)
    return covers


def _approved_construction_cover(scope: dict, context: dict | None) -> tuple:
    covers = _construction_covers(scope, include_removals=True)
    _require(context is not None and covers, "ORDER_SCOPE_COVER", "覆盖须逐件有证，且建筑须有原批准有向Lot")
    approved = _construction_rect(scope.get("coverRect"))
    lot = _construction_rect(scope.get("lotRect"))
    _require(_contains_rect(lot, approved) and all(_inside_cover_rect(approved, plant) if plant is not None
             else _contains_rect(approved, rect) for _, _, rect, plant in covers.values()),
             "ORDER_SCOPE_COVER", "覆盖范围或实际目标超出原生Lot或本次有界预演")
    return _cover_rectangle(context, approved, footprints=[_rect_corners(rect) for _, _, rect, _ in covers.values()])


def _construction_road_topology(scope: dict) -> dict:
    proof = scope.get("roadTopology")
    code = "ORDER_SCOPE_ACCESS"
    _require(isinstance(proof, dict) and proof.get("complete") is True and isinstance(proof.get("roads"), list),
             code, "缺受影响既有道路的完整原生拓扑")
    roads = {}
    for row in proof["roads"]:
        edge, prefab, start, end = (sc.voltage_edge_key(row.get(key)) if isinstance(row, dict) else None
                                     for key in ("edge", "prefab", "start", "end"))
        _require(None not in (edge, prefab, start, end) and edge not in roads and len({edge, start, end}) == 3,
                 code, "既有道路缺唯一版本、路型或原始端点")
        roads[edge] = (prefab, start, end)
    return roads


def _construction_scope(body: dict, *, operation: str | None = None, applied: bool = False, four_checks: bool = False) -> dict:
    value = body.get("constructionScope")
    phase, status = ("apply", "APPLIED_VERIFIED") if applied else ("preview", "CLEARED")
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(value, dict) and type(value.get("schemaVersion")) is int and value["schemaVersion"] == 1
             and value.get("status") == status and value.get("phase") == phase and value.get("ownedCleanupVerified") is True,
             code, "缺本次原生施工范围和事务清场证明")
    digest = value.get("sceneSha256")
    _require(isinstance(digest, str) and len(digest) == 64 and all(char in "0123456789abcdef" for char in digest),
             code, "原生施工范围摘要不可用")
    _require(four_checks == ("roadTopology" in value), code, "桥声明与本次四项施工证据规则不符")
    originals, markers, candidates = _construction_impact(value)
    blockers = value.get("formalBlockers")
    _require(value.get("formalStatus") in ("ELIGIBLE", "BLOCKED") and isinstance(blockers, list)
             and all(isinstance(row, dict) and all(isinstance(row.get(key), str) and row[key] for key in ("reason", "field"))
                     and (row.get("role") is None or isinstance(row.get("role"), str))
                     and (row.get("entity") is None or sc.voltage_edge_key(row["entity"]) is not None) for row in blockers),
             code, "原生正式准入状态及拒绝原因不完整")
    if value["formalStatus"] == "ELIGIBLE":
        covers = _construction_covers(value)
        removals = _construction_removals(value) if four_checks else {ref: {} for ref in candidates}
        details = {sc.voltage_edge_key(row.get("entity")): row for row in value["actualImpact"]["existingMarkers"]}
        if four_checks:
            _construction_covers(value, include_removals=True)
            _require({ref for ref, row in removals.items() if row["effect"] == "APPROVED_GROWABLE_CANDIDATE"} == candidates
                     and all(row.get("effect") == removals[ref]["effect"] and bool(row["mask"] & 2) if ref in removals
                             else row.get("effect") == "NATIVE_ROAD_DERIVATIVE" and bool(row["mask"] & 2) and not row["mask"] & 1
                             for ref, row in details.items() if ref not in covers), code, "既有变动含未知效果或与真实拆除清单不符")
            _construction_demolition_param(removals, declared_limit=value["actualImpact"].get("demolitionAuthorizationValueLimit"))
        _require(not blockers and value["actualImpact"]["nativeValidationPassed"] is True
                 and all(effect == "UNCHANGED" for _, effect, _ in originals.values())
                 and not removals.keys() & covers.keys() and (four_checks or (markers.keys() == candidates.union(covers)
                 and all(markers[ref] in (2, 6) for ref in candidates))),
                 code, "具有原生阻断或未通过游戏校验的预演不能标记为可施工")
        if four_checks:
            frontage = _regeneration_frontage(value.get("frontage"))
            roads = _construction_road_topology(value)
            _require(roads.get(frontage[0], (None,))[-2:] == frontage[1:],
                     "ORDER_SCOPE_ACCESS", "完整原生路网清单须包含门前道路及其两端")
            _require(applied or (type(body.get("errorCount")) is int and body["errorCount"] == 0
                     and body.get("ignoreErrorsEnabled") is not True and body.get("verdict") in ("pass", "needs_approval")),
                     code, "存在原生游戏校验错误")
    if applied:
        _require(body.get("applied") is True and value["formalStatus"] == "ELIGIBLE" and sc.voltage_edge_key(value.get("root")) is not None,
                 code, "原生正式回执缺实际新建设施和应用结果")
    else:
        coverage = body.get("coverage")
        _require(body.get("operation") == operation and body.get("preview") is True and body.get("applied") is False
                 and isinstance(coverage, dict) and coverage.get("gameValidated") is True,
                 code, "正式授权只认当前操作经过游戏校验的真预演")
    _require("frontage" in value, code, "原生施工回执未报告接路适用性")
    if value["frontage"] is not None:
        _regeneration_frontage(value["frontage"])
    return value


def confirm_definition_preview(body, stage: dict) -> dict:
    confirmed = definition_evidence.preview_scope(body, before=stage["baseline"])
    _require(confirmed is not None, "ORDER_SCOPE_DEFINITIONS", "预演没有原生证据证明本单定义全清且原基线完整保留")
    operation = _SCOPED_BUILDING_OPERATIONS.get(stage.get("route"))
    if operation and definition_evidence.supports_construction_scope(stage.get("handshake")):
        four_checks = definition_evidence.supports_construction_four_checks(stage.get("handshake"))
        construction = _construction_scope(body, operation=operation, four_checks=four_checks)
        _require(construction.get("accessReadback") is None, "ORDER_SCOPE_ACCESS", "预演不能冒作永久接入验收")
        if construction.get("access") is not None:
            authority = stage.get("construction_access_authority")
            _require(authority is not None and definition_evidence.supports_construction_attachment(stage.get("handshake")), "ORDER_SCOPE_ACCESS",
                     {"reason": "本次签批原址和现场门前道路未获独立确认", "detail": stage.get("construction_access_refusal")})
            effects = _construction_impact(construction)[0]
            frontage = _regeneration_frontage(construction["frontage"])
            _require(frontage == authority["frontage"] and (four_checks or effects.get(frontage[0], (None, None))[1] == "UNCHANGED"),
                     "ORDER_SCOPE_ACCESS", "公用门前道路及两个端点须保持原状")
            _construction_attachment(construction["access"], authority)
        if construction["formalStatus"] == "ELIGIBLE" and _construction_covers(construction, include_removals=True):
            context = stage.get("construction_cover_context")
            stage["construction_cover_rect"] = _approved_construction_cover(construction, context() if callable(context) else None)
        stage["construction_scope"] = construction
    if operation and definition_evidence.supports_building_preview(stage.get("handshake")):
        material = _building_preview_material(body, operation,
                                              allow_regeneration=definition_evidence.supports_building_regeneration(stage.get("handshake")))
        stage["building_preview_material"] = material
        if material["formalCreationEligible"] is True and material["originalCount"]:
            stage["building_regeneration"] = material["regeneration"]
    stage["preview_verified"] = confirmed
    return confirmed


def definition_apply_param(stage: dict, read) -> dict[str, str]:
    before = stage.get("preview_verified")
    material = stage.get("building_preview_material")
    if (definition_evidence.supports_building_preview(stage.get("handshake"))
            and stage.get("route") in _SCOPED_BUILDING_OPERATIONS):
        _require(isinstance(material, dict) and material.get("formalCreationEligible") is True,
                 "ORDER_SCOPE_APPLY_EVIDENCE", {"reason": "原生已证可撤销预演，正式放置影响尚未获证", "native_material": _bounded_diagnostic(material)})
    regeneration = stage.get("building_regeneration")
    handshake = stage.get("handshake")
    construction = stage.get("construction_scope")
    if stage.get("route") in _SCOPED_BUILDING_OPERATIONS and definition_evidence.supports_construction_scope(handshake):
        _require(isinstance(construction, dict) and construction.get("formalStatus") == "ELIGIBLE", "ORDER_SCOPE_APPLY_EVIDENCE",
                 {"reason": "原生施工范围未获正式放行", "construction_scope": _bounded_diagnostic(construction),
                  "native_formal_blockers": construction_blockers({"constructionScope": construction})})
    authority = stage.get("construction_access_authority") if construction is not None else None
    if authority is not None and construction.get("access") is not None and not authority["local"]:
        confirm_construction_access_roads(authority, read)
    cover_rect = None
    if construction is not None and _construction_covers(construction, include_removals=True):
        context = stage.get("construction_cover_context")
        cover_rect = _approved_construction_cover(construction, context() if callable(context) else None)
        _require(cover_rect == stage.get("construction_cover_rect"), "ORDER_SCOPE_COVER", "正式覆盖未对回本次预演的同一原批范围")
    if regeneration is not None or construction is not None:
        live = read("/ping")
        supports = definition_evidence.supports_construction_scope if construction is not None else definition_evidence.supports_building_regeneration
        _require(supports(live) and live.get("version") == (handshake or {}).get("version"),
                 "ORDER_SCOPE_DEFINITIONS", "正式发送时桥版本或原生施工能力与预演不同")
        _require(authority is None or definition_evidence.supports_construction_attachment(live),
                 "ORDER_SCOPE_ACCESS", "正式发送时未核到与预演相同的原生设施入口能力")
        _require(construction is None or ("roadTopology" in construction) == definition_evidence.supports_construction_four_checks(live),
                 "ORDER_SCOPE_ACCESS", "预演与正式发送的四项原生施工规则发生变化")
        handshake = live
    current = placement_definition_baseline(read, stage["scene"], handshake=handshake)
    _require(before is not None and definition_evidence.same_baseline(before, current, edit_delta=0),
             "ORDER_SCOPE_DEFINITIONS", "正式发送前的原生定义基线已变或没有取得本单预演证明")
    return {"approvedDefinitionBaseline": before["sha256"],
            **({"approvedBuildingRegeneration": regeneration["sceneSha256"]} if regeneration is not None else {}),
            **({"approvedConstructionScope": construction["sceneSha256"]} if construction is not None else {}),
            **({"approvedConstructionFrontage": ":".join(map(str, authority["frontage"][0]))} if authority is not None else {}),
            **({"approvedConstructionRect": _construction_rect_param(cover_rect)} if cover_rect is not None else {})}


def _regeneration_readback(body: dict, expected: dict) -> dict:
    actual = body.get("buildingRegenerationReadback")
    _require(isinstance(actual, dict) and type(actual.get("schemaVersion")) is int and actual["schemaVersion"] == 1
             and actual.get("status") == "PRESERVED" and actual.get("sceneSha256") == expected["sceneSha256"]
             and sc.voltage_edge_key(actual.get("root")) is not None,
             "ORDER_SCOPE_APPLY_EVIDENCE", "正式放置缺与原审批摘要相符的再生成原件保留回执")
    originals = _regeneration_originals(actual.get("originals"))
    _require(originals == _regeneration_originals(expected["originals"]) and sc.voltage_edge_key(actual["root"]) not in originals
             and _regeneration_frontage(actual.get("frontage")) == _regeneration_frontage(expected.get("frontage")),
             "ORDER_SCOPE_APPLY_EVIDENCE", "正式放置后再生成原件、临街或节点与原预演不符")
    _owned_internal_roads(actual)
    return actual


def _owned_internal_roads(readback: dict) -> dict:
    rows = readback.get("ownedNewRoads")
    root = sc.voltage_edge_key(readback.get("root"))
    code = "ORDER_SCOPE_APPLY_EVIDENCE"
    _require(root is not None and readback.get("ownedNewRoadsComplete") is True and isinstance(rows, list) and len(rows) <= 8192,
             code, "缺本次原生放置后完整的自带内部路回执")
    result = {}
    for row in rows:
        _require(isinstance(row, dict) and sc.voltage_edge_key(row.get("root")) == root
                 and sc.voltage_edge_key(row.get("owner")) is not None, code, "新增内部路未绑定到当前建筑原生所有权")
        ref, start, end = (sc.voltage_edge_key(row.get(key)) for key in ("entity", "start", "end"))
        counts = (row.get("startRoadCount"), row.get("endRoadCount"))
        _require(None not in (ref, start, end) and ref not in result and start != end
                 and all(type(count) is int and count > 0 for count in counts), code, "新增内部路缺唯一版本化道路、端点或原生邻接数量")
        result[ref] = (start, end), counts
    return result


def _construction_readback(body: dict, expected: dict, authority: dict | None = None) -> dict:
    four_checks = "roadTopology" in expected
    scope = _construction_scope(body, applied=True, four_checks=four_checks)
    _require(scope["sceneSha256"] == expected["sceneSha256"] and (four_checks or _construction_impact(scope) == _construction_impact(expected))
             and scope["frontage"] == expected["frontage"], "ORDER_SCOPE_APPLY_EVIDENCE",
             "正式应用的原生范围、既有实体影响或接路与本次预演不相符")
    if four_checks:
        _require(_construction_road_topology(scope) == _construction_road_topology(expected), "ORDER_SCOPE_ACCESS",
                 "正式实读的原路版本、路型或两端发生变化，禁止重发")
        def effective_removals(value):
            return {ref: row["effect"] for ref, row in _construction_removals(value).items()}

        bounded = _construction_covers(expected, include_removals=True)
        _require(effective_removals(scope) == effective_removals(expected)
                 and _construction_covers(scope, include_removals=True) == bounded
                 and (not bounded or scope.get("coverRect") == expected.get("coverRect") and scope.get("lotRect") == expected.get("lotRect")),
                 "ORDER_SCOPE_APPLY_EVIDENCE", "正式实拆、盖覆对象或原批准图形与本次预演不同，禁止重发")
    if expected.get("access") is not None:
        _require(authority is not None, "ORDER_SCOPE_ACCESS", "正式接路缺原批和现场门前道路的绑定")
        preview, _ = _construction_attachment(expected["access"], authority)
        formal, written = _construction_attachment(scope.get("access"), authority)
        actual, permanent = _construction_attachment(scope.get("accessReadback"), authority, readback=True)
        _require(preview == formal == actual and written == permanent and permanent[0] == sc.voltage_edge_key(scope["root"]),
                 "ORDER_SCOPE_ACCESS", "正式回读的原有接续、入口效果或新设施及端口版本不符，禁止重发")
    else:
        _require(scope.get("access") is None and scope.get("accessReadback") is None,
                 "ORDER_SCOPE_ACCESS", "正式落地返回预演未批准的接入变化，禁止重发")
    covers = _construction_covers(expected)
    applied = scope.get("coverReadback")
    rows = applied.get("items") if isinstance(applied, dict) and applied.get("complete") is True else None
    refs = [sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) and row.get("state") == "OVERRIDDEN_PRESENT" else None
            for row in rows] if isinstance(rows, list) else None
    _require(refs is not None and None not in refs and len(refs) == len(covers) and set(refs) == covers.keys()
             and _construction_covers(scope) == covers
             and (not covers or scope.get("coverRect") == expected.get("coverRect") and scope.get("lotRect") == expected.get("lotRect")),
             "ORDER_SCOPE_COVER", "正式应用后缺同版本的覆盖清单、原批范围或仍在场证明，禁止重发")
    return scope


def _construction_frontage_readback(body: dict, construction: dict) -> dict | None:
    frontage = construction["frontage"]
    readback = body.get("buildingRegenerationReadback")
    if frontage is None:
        _require(readback is None, "ORDER_SCOPE_ACCESS", "实际接路回执与本次原生范围不符")
        return None
    _require(isinstance(readback, dict) and type(readback.get("schemaVersion")) is int and readback["schemaVersion"] == 1
             and readback.get("status") == "PRESERVED" and readback.get("sceneSha256") == construction["sceneSha256"]
             and sc.voltage_edge_key(readback.get("root")) == sc.voltage_edge_key(construction["root"])
             and _regeneration_frontage(readback.get("frontage")) == _regeneration_frontage(frontage),
             "ORDER_SCOPE_ACCESS", "正式施工后的原生接路实物没有对回本次建筑和批准范围")
    if "roadTopology" in construction:
        _require(readback.get("facilityRoadAttached") is True, "ORDER_SCOPE_ACCESS", "未实读本设施挂靠同一门前道路")
    else:
        _owned_internal_roads(readback)
    return readback


def _construction_facility_utilities(readback: dict, construction: dict, scene: dict, *, later: bool = False) -> dict:
    evidence = readback.get("frontageUtilities")
    code = "ORDER_SCOPE_ACCESS"
    frontage = _regeneration_frontage(construction["frontage"])
    phase = "CURRENT_ROAD_READBACK" if later else "POST_NATIVE_APPLY_BEFORE_COMPLETION"
    _require(isinstance(evidence, dict) and type(evidence.get("schemaVersion")) is int and evidence["schemaVersion"] == 1
             and evidence.get("status") == "OBSERVED" and evidence.get("utilitiesSamplePhase") == phase
             and definition_evidence.scene_stamp(evidence.get("scene")) == definition_evidence.scene_stamp(scene)
             and tuple(sc.voltage_edge_key(evidence.get(key)) for key in ("road", "start", "end")) == frontage,
             code, "缺同原生场景、门前道路版本与端点的建后管网读回")
    facility, networks = evidence.get("facility"), evidence.get("networks")
    _require(isinstance(facility, dict) and facility.get("bound") is True
             and sc.voltage_edge_key(facility.get("entity")) == sc.voltage_edge_key(construction["root"])
             and isinstance(facility.get("services"), dict) and isinstance(networks, dict),
             code, "管网证据没有绑定本次实际设施")
    failures = []
    for name in PARKING_NETWORKS:
        try:
            local_admission.validate_connected_utility(networks.get(name), name)
        except local_admission.Denied as exc:
            failures.append({"network": name, "reason": str(exc)})
        service = facility["services"].get(name)
        binding = service.get("binding") if isinstance(service, dict) else None
        edge = binding.get("edge") if isinstance(binding, dict) else None
        not_applicable = (isinstance(service, dict) and service.get("applicability") == "NOT_APPLICABLE"
                          and service.get("applicabilitySource") == "Game.Prefabs.ConsumptionData"
                          and sc._finite_num(service.get("declaredDemand")) and service["declaredDemand"] == 0
                          and service.get("consumer") is False and service.get("connected") is None)
        if not not_applicable and not (isinstance(binding, dict) and service.get("applicability") == "REQUIRED"
                and binding.get("physicalStatus") == "STRUCTURALLY_CONNECTED" and binding.get("physicalReason") is None
                and binding.get("status") == "OBSERVED" and binding.get("source") in ("BUILDING_CONSUMER_EDGE", "ROAD_SHARED_SINK_EDGE")
                and isinstance(edge, dict) and sc.voltage_edge_key(edge.get("entity")) is not None
                and edge.get("disconnected") is False and edge.get("adverse") is False):
            failures.append({"network": name, "reason": "未证实本设施实际接通", "native": service})
    _require(not failures, code, {"reason": "建后设施管网待核，禁止重发", "checks_failed": failures})
    return evidence


def readback_construction_facility_services(step: dict, read) -> dict:
    """Re-read utilities for a previously sent building without sending it again or advancing the game."""
    code = "ORDER_SCOPE_ACCESS"
    result = step["result"]
    proposal = result.get("placement_construction")
    response = result.get("response")
    prior = result.get("placement_definition_baseline")
    body = response.get("body") if isinstance(response, dict) and response.get("status") == 200 else None
    _require(step.get("state") in ("unknown", "ok") and isinstance(proposal, dict) and "roadTopology" in proposal
             and definition_evidence.operation_scope(body, before=prior) is not None,
             code, "本步骤缺同一次已发送且清场的正式设施回执；需要按原工单先核实实际发送结果")
    frontage = _regeneration_frontage(proposal.get("frontage"))
    actual = _construction_readback(body, proposal, {"frontage": frontage, "four_checks": True})
    _construction_frontage_readback(body, actual)
    _require(definition_evidence.supports_construction_four_checks(read("/ping")), code, "当前桥没有同一规则的设施管网只读取证")
    state = read("/state")
    try:
        zp.paused_stamp(state)
    except zp.Rejected as exc:
        raise ScopeRejected(exc.code, str(exc)) from exc
    now, initial = definition_evidence.scene_stamp(state), definition_evidence.scene_stamp(prior)
    _require(now is not None and initial is not None and all(now[key] == initial[key] for key in ("sessionGuid", "loadGeneration"))
             and now["frameIndex"] >= initial["frameIndex"] and now["editsSinceCheckpoint"] > initial["editsSinceCheckpoint"],
             code, "原发送和后续只读核销须在同一存档载入，且编辑计数已记录正式应用")
    raw = read("/city/road-utility-evidence", index=frontage[0][0], version=frontage[0][1])
    road = raw.get("road") or {}
    buildings = (raw.get("attachments") or {}).get("roadBuildings") or {}
    rows = buildings.get("items")
    _require(raw.get("sameFrame") is True and raw.get("simulationPaused") is True
             and definition_evidence.scene_stamp(raw) == now and local._scene(read("/state")) == local._scene(state)
             and buildings.get("complete") is True and isinstance(rows, list) and buildings.get("count") == len(rows)
             and sc.voltage_edge_key(road.get("prefabEntity")) == _construction_road_topology(actual)[frontage[0]][0],
             code, "后续原生管网、门前路型、场景或设施列表不完整")
    root = sc.voltage_edge_key(actual["root"])
    instances = [row for row in rows if isinstance(row, dict) and sc.voltage_edge_key(row.get("entity")) == root]
    _require(len(instances) == 1, code, "现场没有唯一读到本次原设施的原生接路归属")
    evidence = {"schemaVersion": 1, "status": "OBSERVED", "utilitiesSamplePhase": "CURRENT_ROAD_READBACK",
                "scene": now, "road": road.get("entity"), "start": (road.get("start") or {}).get("entity"),
                "end": (road.get("end") or {}).get("entity"), "networks": raw.get("networks"), "facility": instances[0]}
    return _construction_facility_utilities({"frontageUtilities": evidence}, actual, now, later=True)


def retest_definition_apply(stage: dict, body, read, *, incident=None, access_proof: dict | None = None) -> dict:
    """Confirm the native Apply receipt and independently re-read the carried baseline."""
    before = stage["preview_verified"]
    applied = definition_evidence.operation_scope(body, before=before)
    _require(isinstance(body, dict) and body.get("applied") is True and applied is not None,
             "ORDER_SCOPE_DEFINITIONS", "正式结果未完整证实同一笔应用与原生定义保留，不能补发")
    regeneration = stage.get("building_regeneration")
    construction = stage.get("construction_scope")
    authority = stage.get("construction_access_authority")
    readback = {}
    if construction is not None:
        readback["construction"] = _construction_readback(body, construction, authority)
        if incident is not None and getattr(incident, "frontage_only", False):
            incident.facility = sc.voltage_edge_key(readback["construction"]["root"])
        access = _construction_frontage_readback(body, readback["construction"])
        if access is not None:
            readback["construction_frontage"] = access
    else:
        _require(body.get("constructionScope") is None, "ORDER_SCOPE_APPLY_EVIDENCE", "正式回执声称了本次预演未批准的施工范围")
    if regeneration is not None:
        readback["regeneration"] = _regeneration_readback(body, regeneration)
    elif construction is None:
        _require(body.get("buildingRegenerationReadback") is None, "ORDER_SCOPE_APPLY_EVIDENCE",
                 "正式放置返回了未取得预演批准的再生成原件")
    original = stage["scene"]
    expected = {**original, "identity": {**original["identity"],
                "editsSinceCheckpoint": original["identity"]["editsSinceCheckpoint"] + 1}}
    current = placement_definition_baseline(read, expected, handshake=stage.get("handshake"))
    _require(definition_evidence.same_baseline(applied, current, edit_delta=1),
             "ORDER_SCOPE_DEFINITIONS", "落地后的定义基线、暂停帧或编辑计数没有独立对上，不能补发")
    stops = _finish(read, expected, **({"incident": incident} if incident is not None else {}))
    if access_proof is not None and regeneration is not None:
        readback["frontage_access"] = retest_regeneration_access(access_proof, regeneration, readback["regeneration"], expected, read)
    if construction is not None and "roadTopology" in construction:
        _require("construction_frontage" in readback, "ORDER_SCOPE_ACCESS", "本工单缺施工后的临街和三网原生回执")
        readback["frontage_utilities"] = _construction_facility_utilities(readback["construction_frontage"], readback["construction"], original)
        if access_proof is not None:
            try:
                pilot._live_graph(read, access_proof["traffic_snapshot"], access_proof["report"]["route_nodes"], facility_topology=True)
            except (pilot.PilotEvidenceError, jr.BriefError, KeyError, TypeError, ValueError) as exc:
                raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_ACCESS"), str(exc)) from exc
        elif authority is not None:
            confirm_construction_access_roads(authority, read)
        _finish(read, expected, **({"incident": incident} if incident is not None else {}))
    elif access_proof is not None and construction is not None:
        _require("construction_frontage" in readback, "ORDER_SCOPE_ACCESS", "本工单缺施工后的临街和三网原生回执")
        readback["frontage_access"] = retest_regeneration_access(access_proof, readback["construction"], readback["construction_frontage"], expected, read)
    elif construction is not None and construction.get("access") is not None:
        _require("construction_frontage" in readback, "ORDER_SCOPE_ACCESS", "正式接入缺实体及原路保留回执")
        confirm_construction_access_roads(authority, read, internal_roads=_owned_internal_roads(readback["construction_frontage"]),
                                          attachment=readback["construction"]["accessReadback"])
        _finish(read, expected)
    return {"definition_scope": applied, "tools_baseline": current, "scene": expected, **readback,
            **({"stop_lines": stops["stop_lines"]} if incident is not None else {})}


def _park_impact_rows(impact: dict, name: str, number: int) -> list[dict]:
    page = impact.get(name)
    _require(isinstance(page, dict) and type(number) is int and number >= 0 and type(page.get("count")) is int
             and page["count"] == number and page.get("detailLimit") == 20 and page.get("complete") is True
             and page.get("truncated") is False and isinstance(page.get("items"), list)
             and len(page["items"]) == number <= 20 and all(isinstance(row, dict) for row in page["items"]),
             "ORDER_SCOPE_NATIVE_IMPACT", f"buildingPreviewImpact.{name} 数量、原生上限或完整性无法核实")
    return page["items"]


def _park_native_original(row, records: dict) -> tuple[int, int]:
    _require(isinstance(row, dict), "ORDER_SCOPE_NATIVE_IMPACT", "缺原生受影响实体")
    ref = sc.voltage_edge_key(row.get("entity"))
    material, flags, protection = (row.get(key) for key in ("prefab", "nativeFlags", "protection"))
    _require(ref in records and row.get("state") == "EXISTING" and row.get("building") is True
             and row.get("ownerComponent") is False and "owner" in row and row["owner"] is None
             and all(isinstance(block, dict) for block in (material, flags, protection))
             and material.get("status") == "OBSERVED" and sc.voltage_edge_key(material.get("entity")) is not None
             and material.get("name") == records[ref]["prefab"] and not city_plan.is_protected(material["name"])
             and all(type(flags.get(k)) is bool for k in ("temporary", "deleted", "hidden", "warning", "override", "overridden", "error"))
             and not any(flags[k] for k in ("temporary", "deleted", "error"))
             and isinstance(protection.get("buildingFlags"), str) and bool(protection["buildingFlags"])
             and protection.get("spawnableBuildingPrefab") is True and all(protection.get(k) is False for k in (
                 "historicalBuilding", "signaturePrefab", "placeableZonedBuildingPrefab", "placeableZonedInstance",
                 "uniquePrefab", "uniqueInstance", "nativeComponent")),
             "ORDER_SCOPE_NATIVE_IMPACT", {"entity": row.get("entity"), "reason": "不能证明这是逐栋已核且非历史、地标、原生设施的自长建筑"})
    return ref


def inspect_construction_demolition(executor, step: dict, construction: dict, classified: list[dict]) -> list[dict]:
    """Read only the complete actual-removal list; legacy aggregate warnings are diagnostic."""
    from plan_executor import Halt

    removals = _construction_removals(construction)
    items, ordinary = [], []
    try:
        for ref, mark in removals.items():
            target = mark.get("target")
            prefab = target.get("prefab") if isinstance(target, dict) else None
            _require(isinstance(prefab, dict) and isinstance(prefab.get("name"), str) and prefab["name"],
                     "ORDER_SCOPE_NATIVE_IMPACT", "实际拆除对象缺原生资产名")
            if mark["effect"] == "APPROVED_GROWABLE_CANDIDATE":
                _park_native_original(target, {ref: {"prefab": prefab["name"]}})
                items.append({**target["entity"], "prefab": prefab["name"], "position": target.get("position"), "building": True})
            else:
                tree = mark.get("cover") or {}
                native_position = (tree.get("plantingPoint") if tree.get("category") == "ORDINARY_TREE"
                                   and tree.get("boundaryBasis") == "NATIVE_TREE_PLANTING_POINT" else None)
                position = _construction_access_position(native_position if native_position is not None else target.get("position"))
                ordinary.append({"op": step["op_id"], "prefab": prefab["name"], "at": [position[0], position[2]],
                                 "entity": target["entity"], "kind": "ordinary_object", "removed": True})
        records = executor.inspect_demolition({"willDemolish": {"items": items}}, [step], classified=classified) if items else classified
        _require(len(records) == len(items) and all(record.get("kind") == "growable" for record in records),
                 "ORDER_SCOPE_NATIVE_IMPACT", "实际目标不是逐栋已核自长建筑")
        records.extend(ordinary)
        return records
    except ScopeRejected as exc:
        raise Halt(exc.code, exc.reason) from exc


def _regeneration_modified_rows(body: dict, regeneration: dict) -> None:
    impact = body.get("buildingPreviewImpact")
    if impact is None:
        _require(body.get("operation") != "place_building" or regeneration["reportedModified"] == 0,
                 "ORDER_SCOPE_NATIVE_IMPACT", "普通放置的正修改计数缺原生逐项对照")
        return
    page = impact.get("modified") if isinstance(impact, dict) else None
    expected = {ref for ref, (_, modified) in _regeneration_originals(regeneration["originals"]).items() if modified}
    count = len(expected)
    rows = page.get("items") if isinstance(page, dict) else None
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(isinstance(rows, list) and len(rows) == min(count, 20) and type(page.get("count")) is int and page["count"] == count
             and page.get("detailLimit") == 20 and page.get("complete") is (count <= 20)
             and page.get("truncated") is (count > 20), code, "既有原生修改明细和版本化再生成证明数量不符")
    original_refs, temporary_refs = set(), set()
    for row in rows:
        original = row.get("original") if isinstance(row, dict) else None
        temporary = row.get("temporary") if isinstance(row, dict) else None
        original_ref = sc.voltage_edge_key(original.get("entity")) if isinstance(original, dict) else None
        temporary_ref = sc.voltage_edge_key(temporary.get("entity")) if isinstance(temporary, dict) else None
        _require(original_ref in expected and original_ref not in original_refs and temporary_ref is not None
                 and temporary_ref not in temporary_refs, code, "修改明细出现未证实、过期或重复的再生成原件")
        original_refs.add(original_ref)
        temporary_refs.add(temporary_ref)


def _park_native_impact(proof: dict, body: dict, records: list[dict], will_demolish_refs: set,
                        regeneration: dict | None = None, construction: dict | None = None) -> dict:
    """Reconcile positive native temp counts with the exact approved demolition set."""
    impact = body.get("buildingPreviewImpact")
    code = "ORDER_SCOPE_NATIVE_IMPACT"
    _require(proof.get("report", {}).get("bridge_version") in GROWABLE_BRIDGE_VERSIONS and body.get("operation") == "place_building"
             and isinstance(impact, dict) and impact.get("diagnosticOnly") is True
             and impact.get("scope") == "SAME_PREVIEW_NATIVE_TEMP_OVERRIDE_WARNING", code,
             "缺少受支持版本同次放置预演的精确原生影响明细")
    classified = {sc.voltage_edge_key(row.get("entity")): row for row in records}
    _require(bool(classified) and set(classified) == will_demolish_refs, code,
             "获准自长建筑必须全部属于原生 willDemolish，不能另加修改对象")
    demolition = body["willDemolish"]
    _require(demolition.get("buildings") == demolition.get("count") == len(classified), code, "桥的整栋拆除计数和逐栋核验不符")
    hidden_rows = [] if construction is not None else _park_impact_rows(impact, "willHide", body.get("willHide"))
    modified_rows = [] if regeneration is not None or construction is not None else _park_impact_rows(impact, "modified", body["result"].get("modified"))
    links = _park_impact_rows(impact, "willDemolishBuildings", demolition.get("buildings"))
    hidden = Counter()
    for row in hidden_rows:
        ref = _park_native_original(row, classified)
        _require(row["nativeFlags"]["override"] is True and ref not in hidden, code,
                 "隐藏记录须唯一且来自本次原生 Override 标记")
        hidden[ref] += 1
    modified, temporary = Counter(), set()
    if construction is not None:
        originals, markers, candidates = _construction_impact(construction)
        _require(candidates == set(classified), code, "获准自长拆除未逐实体对回真实原生范围")
        hidden.update(ref for ref in candidates if markers[ref] & 4)
        modified.update({ref: int(originals[ref][2]) for ref in classified if ref in originals})
    for row in modified_rows:
        ref = _park_native_original(row.get("original"), classified)
        temp = row.get("temporary")
        flags = (temp.get("nativeFlags") or {}) if isinstance(temp, dict) else {}
        temp_ref = sc.voltage_edge_key(temp.get("entity")) if isinstance(temp, dict) else None
        _require(temp_ref is not None and temp_ref not in temporary and temp_ref not in classified
                 and temp.get("state") == "TEMPORARY" and flags.get("temporary") is True and flags.get("deleted") is False
                 and flags.get("error") is False and type(row.get("tempFlagsMask")) is int and isinstance(row.get("tempFlags"), str),
                 code, "修改明细须对回有效、独立的原生临时实体")
        temporary.add(temp_ref)
        modified[ref] += 1

    linked, direct, overlap_counts = set(), Counter(), {}
    for row in links:
        original = row.get("original")
        ref = _park_native_original(original, classified)
        warnings = row.get("directWarningTypes")
        _require(ref not in linked and original["nativeFlags"]["warning"] is True and row.get("willHideCount") == hidden[ref]
                 and row.get("modifiedCount") == modified[ref] and isinstance(warnings, dict)
                 and all(k == "OverlapExisting" and type(n) is int and n > 0 for k, n in warnings.items())
                 and row.get("directWarningCount") == sum(warnings.values()), code, "影响原实体的隐藏、修改或警告计数互证失败")
        linked.add(ref)
        direct.update(warnings)
        overlap_counts[ref] = warnings.get("OverlapExisting", 0)

    warnings = impact.get("warnings")
    count = body.get("warningCount")
    _require(isinstance(warnings, dict) and type(count) is int and count >= 0 and warnings.get("count") == count
             and warnings.get("detailLimit") == 20 and warnings.get("truncated") is (count > 20)
             and warnings.get("typeCountsComplete") is True and warnings.get("unknownTypeCount") == warnings.get("unknownTargetCount") == 0
             and warnings.get("directWillDemolishCount") == count == sum(direct.values())
             and warnings.get("targetMatch") == "EXACT_VERSIONED_NATIVE_WARNING_TARGET" and isinstance(warnings.get("byType"), dict)
             and set(warnings["byType"]) == set(direct), code, "原生全部警告无法逐项对回已核自长建筑")
    for kind, total in direct.items():
        group = warnings["byType"][kind]
        _require(isinstance(group, dict) and group.get("count") == group.get("directWillDemolishCount") == total
                 and all(group.get(k) == 0 for k in ("missingTargetCount", "staleTargetCount", "nonExistingTargetCount", "unknownTargetCount")),
                 code, "存在无法对回受影响对象的原生警告")
    samples = body.get("warnings")
    _require(isinstance(samples, list) and len(samples) == min(20, count)
             and all(isinstance(row, dict) and row.get("type") in direct
                     and sc.voltage_edge_key(row.get("entity")) in classified for row in samples),
             code, "原预演已返回的警告样本与同版原生逐栋警告清单不符")
    return {"demolition": tuple(sorted(classified)), "will_hide": tuple(sorted(hidden)),
            "overlaps": tuple((*ref, overlap_counts[ref]) for ref in sorted(classified)),
            "reported_modified": body["result"]["modified"], "temp_deleted": body["result"]["deletedCount"],
            **({"certified_regeneration_modified": regeneration["reportedModified"]} if regeneration is not None else {}),
            **({"construction_scope_sha256": construction["sceneSha256"]} if construction is not None else {})}


def _park_preview_failures(proof: dict, status: int, body: dict, records: list,
                           regeneration: dict | None = None, construction: dict | None = None) -> tuple[list[dict], bool, dict | None]:
    def block(key):
        value = body.get(key)
        return value if isinstance(value, dict) else {}

    coverage, unchanged, result, demolition = (block(k) for k in ("coverage", "unchanged", "result", "willDemolish"))
    failures = []

    def check(valid, field, observed, expected) -> None:
        if not valid:
            failures.append({"field": field, "observed": observed, "expected": expected})

    checks = (
        (status == 200, "http_status", status, 200),
        (body.get("preview") is True, "preview", body.get("preview"), True),
        (body.get("applied") is False, "applied", body.get("applied"), False),
        (coverage.get("gameValidated") is True, "coverage.gameValidated", coverage.get("gameValidated"), True),
        (body.get("ignoreErrorsEnabled") is not True, "ignoreErrorsEnabled", body.get("ignoreErrorsEnabled"), "false 或未返回"),
        (unchanged.get("status") == "PASS", "unchanged.status", unchanged.get("status"), "PASS"),
        (unchanged.get("changed") == [], "unchanged.changed", unchanged.get("changed"), []),
        (type(body.get("errorCount")) is int and body["errorCount"] == 0, "errorCount", body.get("errorCount"), 0),
    )
    for row in checks:
        check(*row)

    if construction is not None and "roadTopology" in construction:
        removals = _construction_removals(construction)
        kinds = {"APPROVED_GROWABLE_CANDIDATE": "growable", "AUTHORIZED_ORDINARY_REMOVAL": "ordinary_object"}
        classified = {sc.voltage_edge_key(row.get("entity")): row.get("kind") for row in records}
        check(classified == {ref: kinds[row["effect"]] for ref, row in removals.items()} and len(records) == len(removals),
              "constructionScope.demolition", sorted(removals), "影响清单与已核原版本自长和普通对象一致")
        check(construction.get("formalStatus") == "ELIGIBLE" and body.get("verdict") in ("pass", "needs_approval"),
              "constructionScope.formalStatus", construction.get("formalStatus"), "游戏允许且正式影响边界获证")
        demolition = {"demolition": tuple(sorted(removals)), "construction_scope_sha256": construction["sceneSha256"],
                      "four_checks": True} if removals else None
        return failures, bool(removals), demolition

    expected, will_demolish_refs, complete = set(), set(), True
    for name, section, items, count, truncated in (
            ("result", result, "deleted", "deletedCount", "deletedTruncated"),
            ("willDemolish", demolition, "items", "count", "truncated")):
        rows = section.get(items)
        size = len(rows) if isinstance(rows, list) else None
        refs = [sc.voltage_edge_key(row) if isinstance(row, dict) else None for row in rows] if size is not None else []
        length_ok = type(section.get(count)) is int and size == section[count]
        valid_ids = size is not None and None not in refs
        not_truncated = section.get(truncated) is False
        check(length_ok, f"{name}.{count}", section.get(count), {"list_length": size})
        check(valid_ids, f"{name}.{items}", {"list_length": size, "invalid_entity_refs": refs.count(None)}, "完备的版本化实体")
        check(not_truncated, f"{name}.{truncated}", section.get(truncated), False)
        if length_ok and valid_ids and not_truncated:
            expected.update(refs)
            if name == "willDemolish":
                will_demolish_refs.update(refs)
        else:
            complete = False
    actual = {sc.voltage_edge_key(record.get("entity")) for record in records}
    if construction is not None:
        _, existing_markers, candidates = _construction_impact(construction)
        check(candidates == actual and candidates == will_demolish_refs, "constructionScope.demolition", sorted(candidates),
              "真实自长候选须与原生警告及既有批准逐实体相符")
        check(type(body.get("willHide")) is int and body["willHide"] == sum(bool(mask & 4) for mask in existing_markers.values()),
              "willHide", body.get("willHide"), "所有隐藏都须由经核实的旧实体标记解释")
    growable = complete and bool(expected) and expected == actual and all(r.get("kind") == "growable" for r in records)
    verdict = body.get("verdict")
    if verdict == "pass":
        check(complete and not expected and not actual, "effect_without_approval", len(expected) + len(actual), 0)
    elif verdict == "needs_approval":
        check(growable, "demolition_classification", {"native": len(expected) if complete else None, "classified": len(actual),
              "unclassified_count": len(expected - actual) if complete else None,
              "non_growables": [r.get("entity") for r in records if r.get("kind") != "growable"]},
              "完整影响表与已核原生自长建筑逐项匹配")
    else:
        check(False, "verdict", verdict, ["pass", "needs_approval"])
    if regeneration is not None:
        try:
            _regeneration_modified_rows(body, regeneration)
        except ScopeRejected as exc:
            check(False, "buildingPreviewImpact.modified", exc.reason, "与原生逐版本再生成证明完全一致")
    reconciled = None
    if verdict == "needs_approval" and growable and body.get("buildingPreviewImpact") is not None:
        try:
            reconciled = _park_native_impact(proof, body, records, will_demolish_refs, regeneration, construction)
        except ScopeRejected as exc:
            check(False, "buildingPreviewImpact", exc.reason, "完备同版逐对象证据")
    if reconciled is None and construction is None:
        check(type(body.get("willHide")) is int and body["willHide"] == 0, "willHide", body.get("willHide"), 0)
        accounted = regeneration["reportedModified"] if regeneration is not None else 0
        check(type(result.get("modified")) is int and result["modified"] == accounted, "result.modified", result.get("modified"), accounted)
    return failures, bool(growable), reconciled


def finish_park(proof: dict, status: int, preview: dict, read, records: list, diagnostic: dict | None = None,
                *, regeneration: dict | None = None, construction: dict | None = None) -> bool:
    """Check complete native impact and allow only identified self-grown removals."""
    body = preview if isinstance(preview, dict) else {}
    proof.pop("apply_impact", None)
    failures, growable, impact = _park_preview_failures(proof, status, body, records, regeneration, construction)
    if diagnostic is not None:
        diagnostic["checks_failed"] = _bounded_diagnostic(failures)
        diagnostic["native_impact_reconciled"] = impact is not None
    _require(not failures, "ORDER_SCOPE_PREVIEW", {"fields": [row["field"] for row in failures],
             "diagnostic": f"step.result.{PARK_PREVIEW_DIAGNOSTIC}"})
    confirm_park_scene(proof, read)
    if proof.get("report", {}).get("bridge_version") == sim_hold.CLEANUP_WINDOW_VERSION:
        parking_idle(read, scene=proof["scene"], bridge_version=sim_hold.CLEANUP_WINDOW_VERSION)
    if impact is not None:
        proof["apply_impact"] = impact
    if diagnostic is not None:
        report = proof.get("report", {})
        diagnostic["post_readback"] = {"scene": proof["scene"],
                                       "stop_lines": report.get("stop_lines", dict.fromkeys(zp.STOP_KEYS, 0)),
                                       **({"separated_deadlocks": report["separated_deadlocks"]}
                                          if "separated_deadlocks" in report else {})}
    return growable


def park_apply_params(proof: dict, pending: list[dict]) -> dict[str, str]:
    """Serialize only the current, reconciled native preview for atomic Apply."""
    impact = proof.get("apply_impact")
    refs = [sc.voltage_edge_key(row.get("entity")) for row in pending]
    code = "ORDER_SCOPE_APPLY_EVIDENCE"
    four_checks = isinstance(impact, dict) and impact.get("four_checks") is True
    _require(isinstance(impact, dict) and None not in refs and len(refs) == len(set(refs))
             and 0 < len(refs) and (four_checks or len(refs) <= 20) and tuple(sorted(refs)) == impact.get("demolition")
             and all((row.get("kind") == "growable" or four_checks and row.get("kind") == "ordinary_object")
                     and row.get("removed") is True for row in pending),
             code, "正式写前缺本次同身份预演完整的版本化自长拆除名单")
    if four_checks:
        return {"approvedDemolition": _construction_demolition_param(impact["demolition"])}
    _require((impact.get("construction_scope_sha256") is not None
              or impact.get("reported_modified") == impact.get("certified_regeneration_modified", 0))
             and impact.get("temp_deleted") == 0, code,
             {"reason": "公园原生复核只允许批准的自长清除和隐藏，不允许其它临时修改或删除",
              "reported_modified": impact.get("reported_modified"), "temp_deleted": impact.get("temp_deleted")})
    scene = proof["scene"]
    native = scene["identity"]
    stamp = (native["sessionGuid"], native["loadGeneration"], scene["frame"], native["editsSinceCheckpoint"])

    def encode(rows) -> str:
        return ",".join(":".join(map(str, row)) for row in rows)

    return {"approvedDemolition": encode(impact["demolition"]), "approvedWillHide": encode(impact["will_hide"]),
            "approvedOverlapCounts": encode(impact["overlaps"]), "approvedBuildingScene": ",".join(map(str, stamp))}


def scoped_demolition_readback(body: Any, planned: list[dict]) -> dict:
    """Count only the approved versions the native Apply independently read as gone."""
    proof = body.get("scopedDemolitionReadback") if isinstance(body, dict) and body.get("applied") is True else None
    expected = [sc.voltage_edge_key(row.get("entity")) for row in planned]
    rows = proof.get("items") if isinstance(proof, dict) else None
    actual = [sc.voltage_edge_key(row.get("entity")) if isinstance(row, dict) and row.get("state") in ("DELETED", "ABSENT")
              else None for row in rows] if isinstance(rows, list) else []
    _require(isinstance(proof, dict) and proof.get("complete") is True and isinstance(rows, list)
             and type(proof.get("count")) is int and len(rows) == proof["count"] == len(expected) > 0
             and None not in expected and None not in actual and len(set(expected)) == len(expected)
             and sorted(actual) == sorted(expected), "ORDER_SCOPE_APPLY_EVIDENCE",
             "正式放置未逐一读回原批准版本自长建筑已删除或不存在，禁止重发和记实拆")
    return proof


def park_apply_refused_scene(expected: dict, state: dict) -> dict:
    """Check readback identity only. A rejected native request can count as one bridge edit."""
    stamp = zp.paused_stamp(state)
    actual = local._scene(state)
    prior = expected["identity"]["editsSinceCheckpoint"]
    _require(type(prior) is int and stamp["edit_count"] in (prior, prior + 1)
             and actual == {**expected, "identity": {**expected["identity"], "editsSinceCheckpoint": stamp["edit_count"]}},
             "ORDER_SCOPE_SCENE", "拒绝后不能确认是同一载入、暂停帧或本次请求的编辑计数")
    return actual


def _internal_road_checks(snapshot_graph: dict, internal_roads: dict, *, attachment: dict | None = None,
                          unrelated=None) -> tuple:
    old_nodes, _ = jr._index_graph(snapshot_graph)
    old_road_ids = {row["road"]["index"] for row in snapshot_graph["roads"]}
    _require(all(road[0] not in old_road_ids for road in internal_roads)
             and all(node[0] not in old_nodes for endpoints, _ in internal_roads.values() for node in endpoints),
             "ORDER_SCOPE_ACCESS", "新增内部路用了原有道路或端点实体")
    ports = {sc.voltage_edge_key(row["node"]): _construction_access_refs(row["privateEdges"])
             for row in attachment["addedConnections"]} if attachment is not None else {}
    checked = set()

    def verify_new_road(road, route_roads):
        ref = sc.voltage_edge_key(road.get("road"))
        if ref not in internal_roads:
            return unrelated is not None and unrelated(road, route_roads)
        (start, end), _ = internal_roads[ref]
        known = road.get("partOfBuilding") is True and (road.get("startNode"), road.get("endNode")) == (start[0], end[0])
        if known:
            checked.add(ref)
        return known

    def verify_internal_nodes(graph):
        nodes, edges = jr._index_graph(graph)
        expected_frontage_roads = {edge for private in ports.values() for edge in private if edge in internal_roads}
        _require(expected_frontage_roads <= checked, "ORDER_SCOPE_ACCESS", "本设施的门口私路未在现场局部道路图读回")
        for ref in checked:
            endpoints, counts = internal_roads[ref]
            for node, count in zip(endpoints, counts):
                endpoint, connected = nodes.get(node[0]) or {}, edges.get(node[0]) or {}
                private = ports.get(node)
                # The graph indexes edge endpoints. A verified port attaches inside the existing public edge.
                attached = private is not None and connected.keys() == private.intersection(internal_roads)
                _require(sc.voltage_edge_key(endpoint.get("node")) == node and connected.keys() <= internal_roads.keys()
                         and (private is None or attached) and count == len(connected) + attached
                         and type(endpoint.get("roadsConnected")) is int and endpoint["roadsConnected"] == count,
                         "ORDER_SCOPE_ACCESS", "现场内部路端点版本变化、邻接不全或连到了未获证的其它道路")

    return verify_new_road, verify_internal_nodes


def _confirm_park_traffic(proof: dict, read, scene: dict, *, after_placement: bool = False,
                          internal_roads: dict | None = None, attachment: dict | None = None) -> None:
    report = proof["report"]
    incident = proof.get("parking_incident")
    if proof.get("four_checks"):
        _read_facility_frontage(read, proof["traffic_snapshot"], report, scene, incident=incident)
        return
    ordinary = "audit_frame" in report
    kwargs = {"current_scene": scene} if ordinary or after_placement else {}
    if ordinary:
        kwargs["unrelated_new_road"] = proof["unrelated_new_road"]
    if internal_roads:
        verify_new_road, verify_internal_nodes = _internal_road_checks(proof["traffic_snapshot"]["road_graph"], internal_roads,
                                                                      attachment=attachment, unrelated=kwargs.get("unrelated_new_road"))
        kwargs.update(unrelated_new_road=verify_new_road, check_graph=verify_internal_nodes)
    if incident is not None and incident.positive:
        kwargs["parking_vehicles"] = lambda graph, **params: incident.read_vehicles(read, scene, report, graph, **params)
    pilot.revalidate_live(_traffic_reader(read), report, proof["traffic_snapshot"], **kwargs)


def confirm_regeneration_frontage(proof: dict, regeneration: dict) -> tuple:
    frontage = _regeneration_frontage(regeneration.get("frontage"))
    edge, start, end = frontage
    graph = proof["traffic_snapshot"]["road_graph"]
    expected = proof["report"]["frontage_roads"]
    roads = jr._native_rows(graph["roads"], "road", "工单原批准临街")
    road = roads.get(edge) or {}
    nodes, _ = jr._index_graph(graph)
    _require(expected == [f"{edge[0]}:{edge[1]}"]
             and tuple(sc.voltage_edge_key((nodes.get(road.get(key)) or {}).get("node")) for key in ("startNode", "endNode")) == (start, end),
             "ORDER_SCOPE_ACCESS", "原生再生成的临街边或两个端点与工单已核接入不同")
    return frontage


def retest_regeneration_access(proof: dict, regeneration: dict, readback: dict, scene: dict, read) -> dict:
    """Confirm the local route, frontage and applicable utilities again after exact native Apply."""
    incident = proof.get("parking_incident")
    options = {"incident": incident} if incident is not None else {}
    try:
        edge, start, end = confirm_regeneration_frontage(proof, regeneration)
        internal = _owned_internal_roads(readback) if "ownedNewRoads" in readback or "ownedNewRoadsComplete" in readback else {}
        attachment = regeneration.get("accessReadback")
        _confirm_park_traffic(proof, read, scene, after_placement=True, internal_roads=internal,
                              **({"attachment": attachment} if attachment is not None else {}))
        facts = _read_checked(read, scene, **options)
        report = proof["report"]
        _require(all(facts.get(key) == report.get(key) and facts.get(key) is not None for key in ("bridge_version", "game_version")),
                 "ORDER_SCOPE_ACCESS", "正式放置后独立复读的游戏或桥版本不同")
        networks = PARKING_NETWORKS if "frontage_utilities" in report else ("water",)
        before, after = proof["frontage_before"], readback.get("frontageUtilities")
        _park_water(before, proof["traffic_snapshot"], proof["scene"], edge, report, networks)
        _require(isinstance(after, dict) and type(after.get("schemaVersion")) is int and after["schemaVersion"] == 1
                 and after.get("status") == "OBSERVED" and after.get("utilitiesSamplePhase") == "POST_NATIVE_APPLY_BEFORE_COMPLETION"
                 and definition_evidence.scene_stamp(after.get("scene")) == definition_evidence.scene_stamp(proof["scene"])
                 and tuple(sc.voltage_edge_key(after.get(key)) for key in ("road", "start", "end")) == (edge, start, end),
                 "ORDER_SCOPE_ACCESS", "正式回执缺本次原生应用后、完成计数前的同帧临街管网原件")
        structures = {}
        for name in networks:
            current = after["networks"][name]
            local_admission.validate_connected_utility(current, name)
            expected = _frontage_network_structure(before["networks"][name])
            observed = _frontage_network_structure(current)
            _require(observed == expected, "ORDER_SCOPE_ACCESS", {"network": name, "reason": "原接续流节点或主线半边已变",
                                                                  "before": expected, "after": observed})
            structures[name] = observed
        _finish(read, scene, **options)
        return {"edge": list(edge), "start": list(start), "end": list(end), "route_nodes": proof["report"]["route_nodes"],
                "utilities": structures, "utilities_scene": after["scene"], "utilities_phase": after["utilitiesSamplePhase"]}
    except ScopeRejected:
        raise
    except (pilot.PilotEvidenceError, AttributeError, IndexError, KeyError, OSError, TypeError, ValueError) as exc:
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_ACCESS"), str(exc)) from exc


def _frontage_network_structure(network: dict) -> dict:
    """Compare the three anchors and both original reciprocal halves without flow or added branches."""
    fields = ("entity", "startFlowNode", "endFlowNode", "nativeDirection", "capacity")
    return {"flow_nodes": [network[key]["flowNode"] for key in ("start", "middle", "end")],
            "edge_halves": [{**{field: network[key]["edge"][field] for field in fields},
                              "roadDirection": network[key]["roadDirection"]} for key in ("startHalf", "endHalf")]}


def confirm_park_scene(proof: dict, read) -> None:
    incident = proof.get("parking_incident")
    try:
        ordinary = "audit_frame" in proof.get("report", {})
        options = {"ordinary": ordinary, **({"incident": incident} if incident is not None else {})}
        stops = _finish(read, proof["scene"], **options)
        if "traffic_snapshot" in proof:
            _confirm_park_traffic(proof, read, proof["scene"])
            stops = _finish(read, proof["scene"], **options)
        if incident is not None:
            proof["report"].update(incident.result(stops, proof["scene"]))
    except (zp.Rejected, pilot.PilotEvidenceError) as exc:
        raise ScopeRejected(exc.code, incident.failure(str(exc)) if incident is not None else str(exc)) from exc


PARKING_PREFABS = frozenset({"ParkingHall02", "ParkingHall04"})
PARKING_NETWORKS = ("electricity", "water", "sewage")
PARKING_BRIDGE_TOOLS = frozenset({"BridgeToolSystem", "BridgeRoadToolSystem", "BridgeAreaToolSystem", "BridgeTransitToolSystem"})


def _parking_short_window_scope(order: dict, step: dict) -> dict:
    _require(order["synthetic"] is False and step["params"]["prefab"] == "ParkingHall02",
             "ORDER_SCOPE_AUTHORIZATION", "分窗只用于市长点名的正式 ParkingHall02 单步")
    expected = {key: order[key] for key in ("save_id", "proposal_id", "wo_id", "phase", "plan_sha256")}
    return {**expected, "kind": "parking_short_window", "schema_version": 1, "synthetic": False,
            "approval_sha256": zp.sha(Path(order["approval"])), "step_id": step["op_id"], "prefab": step["params"]["prefab"]}


def parking_short_window_template(order: dict, step: dict) -> dict:
    return {**_parking_short_window_scope(order, step), "approved_by": "", "evidence": ""}


def parking_short_window_authorization(order: dict, step: dict) -> str:
    expected = _parking_short_window_scope(order, step)
    path = Path(order["approval"]).with_name(f"{order['proposal_id']}.parking-short-window.json")
    try:
        raw = path.read_bytes()
        grant = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise ScopeRejected("ORDER_SCOPE_AUTHORIZATION", f"无法核实市长点名的分窗授权文件 {path.name}") from exc
    _require(isinstance(grant, dict) and grant.keys() == expected.keys() | {"approved_by", "evidence"}
             and all(type(grant[key]) is type(value) and grant[key] == value for key, value in expected.items())
             and all(isinstance(grant[k], str) and grant[k].strip() for k in ("approved_by", "evidence")),
             "ORDER_SCOPE_AUTHORIZATION", "分窗须有同存档、原批准、计划及本工单唯一停车场步骤的市长授权")
    return hashlib.sha256(raw).hexdigest()


def _parking_window_scene(order: dict, snapshot: dict, read, latest_frame: int, baseline: str | None) -> tuple[dict, str]:
    stamp = zp.native_snapshot(snapshot)
    state = read("/state")
    live = zp.paused_stamp(state)
    original, scene = local._scene(snapshot["state"]), local._scene(state)
    keys = ("sessionGuid", "loadGeneration", "instigatorGuid", "loadedFrameIndex")
    _require(local._scene_ready(scene) and scene["city_name"] == original["city_name"]
             and all(scene["identity"][k] == original["identity"][k] for k in keys)
             and _ordinary_park_pause(state),
             "ORDER_SCOPE_SCENE", "分窗施工须保持原城和同一原生载入，并处于普通暂停")
    _require(stamp["frame"] == order["snapshot_frame"] <= live["frame"] <= latest_frame,
             "ORDER_SCOPE_SCENE", "施工帧早于全量证据或超过现行工单快照时限")
    last = state["session"].get("lastSave") or {}
    label = last.get("name")
    ledger = work_order_lock.read_ledger(work_order_lock.ledger_path()) or {}
    city = (ledger.get("cities") or {}).get(work_order_lock.city_key(order["save_id"], False), {})
    floor = city.get("revision_floor")
    _require(city.get("session_guid") == live["session_id"] and city.get("city_name") == scene["city_name"]
             and type(floor) is int and 0 <= floor <= order["revision"],
             "ORDER_SCOPE_IDENTITY", "原生城市 GUID 或版本下限与施工存档台账不相符")
    saved = (ledger.get("slots") or {}).get(label, {})
    files = read("/game/saves")["saves"]
    _require(work_order_lock.is_rollback_slot(label) and baseline in (None, label)
             and last.get("status") == "completed" and last.get("frameIndex") == saved.get("frame") == live["frame"]
             and live["edit_count"] == 0 and saved.get("session_guid") == live["session_id"] and not ledger.get("pending")
             and all(saved.get(k) == order[k] for k in ("save_id", "run_id", "wo_id", "synthetic", "revision"))
             and any(f.get("name") == label and f.get("valid") is True and f.get("local") is True
                     and f.get("lastModified") == saved.get("saved_at") for f in files),
             "ORDER_SCOPE_BASELINE", "分窗施工须用第二次暂停帧、同一工单及已读回的本地基准档")
    return scene, label


def _parking_window_lock(order: dict) -> dict:
    lock = work_order_lock.read_lock()
    _require(isinstance(lock, dict) and lock.get("owner") == "builder-ops" and work_order_lock.LOCAL_TRAFFIC_FIX not in lock
             and all(lock.get(k) == order[k] for k in ("save_id", "run_id", "wo_id", "synthetic", "revision")),
             "ORDER_SCOPE_LOCK", "采数、基准与施工须由同一普通正式工单锁覆盖")
    return lock


def _parking_lock_fingerprint(lock: dict) -> str:
    return hashlib.sha256(lock["token"].encode("utf-8")).hexdigest()


def confirm_parking_window(order: dict, step: dict, proof: dict, read) -> None:
    report = proof["report"]
    if "authorization_sha256" not in report:
        return
    try:
        _require(parking_short_window_authorization(order, step) == report["authorization_sha256"],
                 "ORDER_SCOPE_CHANGED", "短停授权在局部核验后已变化")
        _require(_parking_lock_fingerprint(_parking_window_lock(order)) == report["lock_fingerprint"],
                 "ORDER_SCOPE_LOCK", "局部核验后已换施工锁")
        scene, _ = _parking_window_scene(order, proof["traffic_snapshot"], read, proof["scene"]["frame"], report["baseline"])
        _require(scene == proof["scene"], "ORDER_SCOPE_SCENE", "基准登记后的施工场景已变化")
    except zp.Rejected as exc:
        raise ScopeRejected(exc.code, str(exc)) from exc
    except (AttributeError, KeyError, TypeError, ValueError, OSError, work_order_lock.LockError) as exc:
        raise ScopeRejected("ORDER_SCOPE_SCENE", str(exc)) from exc


def _parking_capacity(read, scene: dict, source: dict) -> dict:
    """Verify current service readings. These values do not establish spare capacity for a new load."""
    facts = read("/city/facts", sections="water,electricity")
    _require(not city_facts.validate_block(facts) and facts.get("stalenessWarning", False) is None
             and facts.get("cityName") == scene["city_name"] and facts.get("simulationPaused") is True
             and type(facts.get("frameIndex")) is int and facts["frameIndex"] == scene["frame"]
             and all(isinstance(source.get(k), str) and bool(source[k]) and facts.get(k) == source[k]
                     for k in ("gameVersion", "bridgeVersion")),
             "ORDER_SCOPE_CAPACITY", "缺施工帧同版原生水电污当前供需证据")
    sections = city_facts.sections({city_facts.BLOCK: facts})
    power, water = sections["electricity"], sections["water"]
    pumps, outlets = water.get("pumps") or {}, water.get("outlets") or {}
    readings = {
        "electricity": (power.get("production"), power.get("consumption"), power.get("fulfilledConsumption")),
        "water": (pumps.get("capacity"), water.get("freshConsumption"), water.get("freshFulfilledConsumption")),
        "sewage": (outlets.get("capacity"), water.get("sewageConsumption"), water.get("sewageFulfilledConsumption")),
    }
    outside = {"electricity": {"import": power.get("import"), "export": power.get("export")},
               "water": {"import": water.get("freshImport"), "export": water.get("freshExport")},
               "sewage": {"export": water.get("sewageExport")}}
    activity = {
        "electricity": {"transformer_throughput": (power.get("transformers") or {}).get("throughput"),
                        "last_production": power.get("lastProduction")},
        "water": {"last_production": pumps.get("lastProduction")},
        "sewage": {"last_processed": outlets.get("lastProcessed"), "last_purified": outlets.get("lastPurified")},
    }
    for network, (capacity, demand, fulfilled) in readings.items():
        _require(all(sc._finite_num(value) and value >= 0 for value in (capacity, demand, fulfilled))
                 and demand == fulfilled,
                 "ORDER_SCOPE_CAPACITY", {"network": network, "capacity": capacity, "demand": demand,
                                           "fulfilled": fulfilled, "frame": scene["frame"]})
    result = {}
    overview = None
    for name, (capacity, demand, fulfilled) in readings.items():
        current_activity = {key: value for key, value in {**activity[name], **outside[name]}.items()
                            if sc._finite_num(value) and value > 0}
        status = "CURRENT_DEMAND_FULFILLED" if demand else "NO_REPORTED_DEMAND"
        if capacity == demand == fulfilled == 0:
            if current_activity:
                status = "NATIVE_ACTIVITY_OBSERVED_NO_REPORTED_DEMAND"
            else:
                if overview is None:
                    overview = read("/city/overview")
                _require(overview.get("cityName") == scene["city_name"] and overview.get("simulationPaused") is True
                         and all(type(overview.get(k)) is int and overview[k] == 0 for k in ("population", "populationWithMoveIn"))
                         and all(current_demand == 0 for _, current_demand, _ in readings.values()),
                         "ORDER_SCOPE_CAPACITY", {"network": name, "capacity": 0, "demand": 0, "fulfilled": 0,
                                                  "frame": scene["frame"], "reason": "当前供需全为零且缺原生输送或外联活动，无法确认统计已就绪"})
                status = "NO_REPORTED_DEMAND_CITY_POPULATION_ZERO"
        result[name] = {"status": status, "local_supply_or_capacity": capacity, "demand": demand, "fulfilled": fulfilled,
                        "outside": outside[name], "native_activity": current_activity}
    return result


def _parking_current_incidents(snapshot: dict, proof: dict, site, read) -> list[str]:
    traffic = read("/city/traffic", limit=1, minVolume=0)
    bottlenecks = traffic.get("bottlenecks") or {}
    rows = bottlenecks.get("items")
    _require("area" in traffic and traffic["area"] is None and isinstance(rows, list)
             and type(bottlenecks.get("count")) is int and bottlenecks["count"] == len(rows),
             "ORDER_SCOPE_TRAFFIC", "施工帧全域原生堵塞名册不完整")
    findings = jr._native_rows(rows, "owner", "施工帧原生堵塞对象")
    nodes, edges = jr._index_graph(snapshot["road_graph"])
    local_refs = {ref for node in proof["route_nodes"] for ref in edges[node]}
    local_refs.update(sc.voltage_edge_key(nodes[node]["node"]) for node in proof["route_nodes"])
    local_refs.update(tuple(map(int, ref.split(":"))) for ref in proof["frontage_roads"])
    known = {sc.voltage_edge_key(node["node"]) for node in nodes.values()} | {
        sc.voltage_edge_key(road["road"]) for road in snapshot["road_graph"]["roads"]}
    _require(findings.keys() <= known, "ORDER_SCOPE_TRAFFIC", "施工帧堵塞对象无法对回原生版本化路网")
    local_ids = {ref[0] for ref in local_refs}
    x0, z0, x1, z1 = city_plan._bbox([*site.cells, site.front])
    reach = jr.SITE_REACH_M
    affected = set()
    for ref, item in findings.items():
        position = item.get("position") or {}
        x, z = position.get("x"), position.get("z")
        _require(sc._finite_num(x) and sc._finite_num(z), "ORDER_SCOPE_TRAFFIC", "施工帧堵塞对象缺原生位置")
        if ref[0] in local_ids or x0 - reach <= x <= x1 + reach and z0 - reach <= z <= z1 + reach:
            affected.add(ref)
    _require(not affected, "ORDER_SCOPE_TRAFFIC",
             {"affected": sorted(affected), "reason": "施工帧拥堵涉及本场进出或下游实体编号，或该编号版本待核"})
    return [f"{index}:{version}" for index, version in sorted(findings)]


def _parking_road_bounds(road: dict, plan: dict) -> tuple | None:
    if sc.road_curve_points(road) is None:
        return None
    width = city_plan._prefab_number(plan, road["prefab"], "network", "width")
    if width <= 0:
        return None
    bx, _, bz, cx, _, cz = road["controls"]
    points = [(road[end]["x"], road[end]["z"]) for end in ("start", "end")]
    # A Bézier curve lies inside the bounding box of all its control points.
    x0, z0, x1, z1 = city_plan._bbox([*points, (bx, bz), (cx, cz)])
    pad = width / 2 + city_plan.SNAP_M
    return x0 - pad, z0 - pad, x1 + pad, z1 + pad


def _parking_unrelated_building_road(road: dict, route_roads: dict, site, plan: dict, frontage: dict) -> bool:
    if road.get("partOfBuilding") is not True:
        return False
    neighbors = [*route_roads.values(), frontage]
    endpoints = {road.get("startNode"), road.get("endNode")}
    if len(endpoints) != 2 or any(type(node) is not int or node <= 0 for node in endpoints) or any(
            endpoints & {neighbor.get("startNode"), neighbor.get("endNode")} for neighbor in neighbors):
        return False
    bounds = _parking_road_bounds(road, plan)
    if bounds is None:
        return False
    x0, z0, x1, z1 = bounds
    zones = [city_plan._bbox([*site.cells, site.front]), *(_parking_road_bounds(neighbor, plan) for neighbor in neighbors)]
    return all(zone is not None and (x1 < zone[0] or z1 < zone[1] or x0 > zone[2] or z0 > zone[3]) for zone in zones)


class _ParkingIncidents:
    """Compare real paused traffic reads for one approved parking step."""

    def __init__(self, snapshot: dict, plan: dict, site, frontage: pc.Ref, *, frontage_only: bool = False):
        self.snapshot, self.plan, self.site, self.frontage = snapshot, plan, site, frontage
        self.frontage_only = frontage_only
        self.facility = None
        self.roster = None
        self.roads = {}

    @property
    def positive(self) -> bool:
        return bool(self.roster)

    @staticmethod
    def _vehicle_roster(body: dict, scene: dict) -> list[dict]:
        block = body.get("deadlocks") or {}
        count, rows = block.get("count"), block.get("items")
        if ("area" not in body or body["area"] is not None or type(count) is not int or count < 0
                or not isinstance(rows, list) or count != len(rows)
                or "frameIndex" in body and (type(body["frameIndex"]) is not int or body["frameIndex"] != scene["frame"])):
            raise ValueError("缺少完整全城车辆环清单，或原生车辆帧不一致")
        owners = set()
        result = []
        for ring in rows:
            members, queued, places = (ring.get(k) for k in ("vehiclesInLoop", "vehiclesQueued", "locations"))
            if (type(members) is not int or members < 2 or type(queued) is not int or queued != members
                    or not isinstance(places, list) or not 0 < len(places) <= members):
                raise ValueError("车辆环人数或位置数量不完整，或还有环外停车跟随")
            locations = jr._native_rows(places, "entity", "车辆环位置")
            for ref, place in locations.items():
                position = place.get("position") or {}
                if (place.get("kind") != "road" or ref in owners
                        or not all(sc._finite_num(position.get(axis)) for axis in ("x", "z"))):
                    raise ValueError("车辆环位置不是唯一已识别的道路，或缺原生位置")
                owners.add(ref)
            result.append({"vehiclesInLoop": members, "vehiclesQueued": queued,
                           "locations": [locations[ref] for ref in sorted(locations)]})
        return sorted(result, key=_freeze)

    @staticmethod
    def _check_scene(current: dict, scene: dict) -> None:
        sim = current.get("simulation") or {}
        if (local._scene(current) != scene or not local._scene_ready(scene) or not _ordinary_park_pause(current)
                or any(type(sim.get(key)) not in (int, float) or sim[key] != 0
                       for key in ("selectedSpeed", "effectiveSpeed"))):
            raise ValueError("车辆环分流需要同一载入、同帧、同编辑计数和普通零速暂停")

    def _read_vehicles(self, read, scene: dict, **params) -> tuple[dict, list[dict]]:
        before = read("/state")
        body = read("/city/vehicles", **params)
        block = body.get("deadlocks") or {}
        count = block.get("count")
        try:
            roster = self._vehicle_roster(body, scene)
            if roster or self.positive:
                self._check_scene(before, scene)
                self._check_scene(read("/state"), scene)
            if self.roster is not None and roster != self.roster:
                raise ValueError("车辆环新出现、消失或原生清单发生变化")
        except (AttributeError, KeyError, TypeError, ValueError, jr.ReviewError) as exc:
            code = "STOP_LINE" if self.positive or type(count) is int and count > 0 else "ORDER_SCOPE_STOP_LINES"
            raise ScopeRejected(code, {"stop_lines": {**dict.fromkeys(zp.STOP_KEYS), "deadlocks": count},
                                       "deadlock_sample": block.get("items"), "issues": [str(exc)]}) from exc
        return body, roster

    def _check_roads(self, graph: dict, proof: dict, roster: list[dict], read) -> dict:
        all_graph = self.snapshot["road_graph"]
        all_roads = jr._native_rows(all_graph["roads"], "road", "批准快照道路")
        all_nodes = jr._native_rows(all_graph["junctions"], "node", "批准快照节点")
        if ("area" not in all_graph or all_graph["area"] is not None or type(all_graph.get("roadsMatched")) is not int
                or all_graph["roadsMatched"] != len(all_roads) or len(all_roads) != len({ref[0] for ref in all_roads})
                or len(all_nodes) != len({ref[0] for ref in all_nodes})):
            raise ValueError("缺少完整的全域版本化路网")
        nodes, edges = jr._index_graph(graph)
        route = proof["route_nodes"]
        relevant = {ref: road for node in route for ref, road in edges[node].items()}
        if self.frontage not in relevant:
            raise ValueError("本工单核验路网缺实际门前路")
        relevant_nodes = set(route) | {road[key] for road in relevant.values() for key in ("startNode", "endNode")}
        if not relevant_nodes <= nodes.keys():
            raise ValueError("本工单进出支路端点缺原生身份")
        zones = [city_plan._bbox([*self.site.cells, self.site.front]),
                 *(_parking_road_bounds(road, self.plan) for road in relevant.values())]
        if any(zone is None for zone in zones):
            raise ValueError("本工单进出及下游道路缺三维控制点或经核路幅")
        impacted = {}
        for place in (spot for ring in roster for spot in ring["locations"]):
            ref = sc.voltage_edge_key(place["entity"])
            road = all_roads.get(ref)
            if not road or road.get("prefab") != place.get("prefab") or not sc._finite_num(road.get("flowPercent")):
                raise ValueError(f"车辆环实体 {ref} 未对回有效的版本化道路")
            ends = (road["startNode"], road["endNode"])
            if ref in relevant or len(set(ends)) != 2 or any(node in relevant_nodes for node in ends):
                raise ValueError(f"车辆环道路 {ref} 与本工单进出、下游或支路共端")
            bounds = _parking_road_bounds(road, self.plan)
            if bounds is None or any(bounds[0] <= zone[2] and bounds[2] >= zone[0]
                                     and bounds[1] <= zone[3] and bounds[3] >= zone[1] for zone in zones):
                raise ValueError(f"车辆环道路 {ref} 与本工单道路或场址可能交叉，或几何不可核")
            controls = road["controls"]
            for axis, offset in (("x", 0), ("z", 2)):
                midpoint = (road["start"][axis] + 3 * controls[offset] + 3 * controls[offset + 3] + road["end"][axis]) / 8
                if abs(midpoint - place["position"][axis]) > 0.51:
                    raise ValueError(f"车辆环道路 {ref} 的原生位置与中心曲线不符")
            incident_graph = pilot._live_graph(read, self.snapshot, list(ends))
            remote_nodes, remote_edges = jr._index_graph(incident_graph)
            if any(type(remote_nodes[node].get("roadsConnected")) is not int
                   or remote_nodes[node]["roadsConnected"] != len(remote_edges[node]) for node in ends):
                raise ValueError(f"车辆环道路 {ref} 的端点未采齐实际道路")
            impacted[ref] = {"road": road["road"], "endpoints": [remote_nodes[node]["node"] for node in ends]}
        return impacted

    def read_vehicles(self, read, scene: dict, proof: dict, graph: dict, **params) -> dict:
        body, roster = self._read_vehicles(read, scene, **params)
        if roster:
            try:
                self.roads = self._check_roads(graph, proof, roster, read)
                self._check_scene(read("/state"), scene)
            except (AttributeError, KeyError, TypeError, ValueError, jr.ReviewError,
                    city_plan.DataMissing, pilot.PilotEvidenceError) as exc:
                raise ScopeRejected("STOP_LINE", {"stop_lines": {**dict.fromkeys(zp.STOP_KEYS), "deadlocks": len(roster)},
                                                   "deadlock_sample": body["deadlocks"]["items"], "issues": [str(exc)]}) from exc
        return body

    def matches_snapshot(self, snapshot: dict, scene: dict, traffic: dict) -> bool:
        try:
            return (self.positive and type(traffic.get("deadlocks")) is int and traffic["deadlocks"] == len(self.roster)
                    and self._vehicle_roster(snapshot["vehicles"], scene) == self.roster)
        except (AttributeError, KeyError, TypeError, ValueError, jr.ReviewError):
            return False

    def record(self, scene: dict) -> dict:
        return {"disposition": "REPAIR_REQUIRED_OUTSIDE_ORDER", "count": len(self.roster), "items": self.roster,
                "roads": [self.roads[ref] for ref in sorted(self.roads)], "scene": scene,
                "frame_evidence": "paused_state_brackets_native_vehicle_read"}

    def result(self, stops: dict, scene: dict) -> dict:
        if self.frontage_only:
            return {key: stops[key] for key in ("stop_lines", "citywide_stop_lines", "local_deadlock_status", "deadlock_sample") if key in stops}
        if not self.positive:
            return {"stop_lines": stops["stop_lines"]}
        _require(self.roads and len(self.roads) == sum(len(ring["locations"]) for ring in self.roster), "STOP_LINE", stops)
        return {"stop_lines": stops["stop_lines"], "separated_deadlocks": self.record(scene)}

    def read_stops(self, read, scene: dict) -> dict:
        if self.frontage_only:
            refs = set(_snapshot_frontage(self.snapshot, self.frontage))
            if self.facility is not None:
                refs.add(self.facility)
            roads = jr._native_rows(self.snapshot["road_graph"]["roads"], "road", "工单门前路")
            road = roads[self.frontage]
            points = [*self.site.cells, self.site.front, *((road[end]["x"], road[end]["z"]) for end in ("start", "end"))]
            x0, z0, x1, z1 = city_plan._bbox(points)
            x, z = (x0 + x1) / 2, (z0 + z1) / 2
            radius = math.ceil(max(math.dist((x, z), point) for point in points) + city_plan.CELL_M)
            report = read_facility_stop_lines(read, scene, refs, area={"x": x, "z": z, "radius": radius})
            self.roster = []  # Existing callbacks still run; they never claim a citywide all-clear from this read.
            return report
        body, roster = self._read_vehicles(read, scene, limit=100)
        report = {"issues": [], "stop_lines": {**dict.fromkeys(zp.STOP_KEYS), "deadlocks": len(roster)}}
        if roster:
            report["deadlock_sample"] = body["deadlocks"]["items"]
        outages_clear = local._read_outages(read, scene, report)
        if not outages_clear:
            code = "STOP_LINE" if any(value is not None and value > 0 for value in report["stop_lines"].values()) else "ORDER_SCOPE_STOP_LINES"
            raise ScopeRejected(code, report)
        if roster:
            source = self.snapshot.get(sc.CITY_FACTS_BLOCK) or {}
            _require(report["bridge_version"] in definition_evidence.BRIDGE_VERSIONS
                     and report["bridge_version"] == source.get("bridgeVersion")
                     and report["game_version"] == source.get("gameVersion"), "STOP_LINE", report)
            try:
                self._check_scene(read("/state"), scene)
            except ValueError as exc:
                raise ScopeRejected("STOP_LINE", {**report, "issues": [str(exc)]}) from exc
        self.roster = roster
        return report

    def failure(self, reason):
        if not self.positive:
            return reason
        return {"reason": reason, "original_deadlock_count": len(self.roster), "deadlock_sample": self.roster}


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
    return site, _free_facility_frontage(plan, snapshot, site)


def _free_facility_frontage(plan: dict, snapshot: dict, site) -> tuple[int, int]:
    code = "ORDER_SCOPE_ACCESS"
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
    _require(len(roads) == 1 and roads[0] is not None, code, "设施正面未唯一对回版本化原生地面道路")
    return roads[0]


def parking_idle(read, *, scene=None, bridge_version=None, prepare=False, strict: bool = False, handshake=None) -> dict | None:
    from hub_joint_preview import _idle

    if bridge_version in definition_evidence.BRIDGE_VERSIONS:
        if handshake is None:
            handshake = read("/ping")
        _require(handshake.get("version") == bridge_version, "ORDER_SCOPE_DEFINITIONS", "停车场现场事实与握手版本不同")
        return placement_definition_baseline(read, scene, handshake=handshake)
    if bridge_version != sim_hold.CLEANUP_WINDOW_VERSION:
        status = read("/build/tools/status")
        _require(_idle(status), "ORDER_SCOPE_TOOLS", "本单须证实工具空闲且无临时对象或待清场")
        if strict:
            _require_parking_default_tools(status)
        return
    ping = read("/ping")
    caps = ping.get("capabilities")
    _require(ping.get("version") == bridge_version and isinstance(caps, list)
             and sim_hold.CLEANUP_WINDOW_CAPABILITY in caps, "ORDER_SCOPE_TOOLS",
             "桥未声明原生后置清理窗复核")
    stamp = {"frameIndex": scene["frame"], **{k: scene["identity"][k] for k in
             ("sessionGuid", "loadGeneration", "editsSinceCheckpoint")}}
    status = read("/build/tools/status", sample="cleanup")
    verified = sim_hold.preview_can_wait_for_cleanup(status, stamp) if prepare else (
        _idle(status) and sim_hold.cleanup_sample_matches(status, stamp))
    _require(verified, "ORDER_SCOPE_TOOLS", {"reason": "同一原生场景的后置清理窗未核实", "tools": status})
    if strict:
        _require_parking_default_tools(status)


def _require_parking_default_tools(status: dict) -> None:
    tools = status["tools"]
    names = {row.get("tool") for row in tools if isinstance(row.get("tool"), str)}
    _require(status.get("activeTool") == "DefaultToolSystem" and len(names) == len(tools)
             and PARKING_BRIDGE_TOOLS <= names and all(row.get("active") is False for row in tools),
             "ORDER_SCOPE_TOOLS", {"reason": "分窗要求当前为默认工具且四个桥工具均空闲未激活",
                                    "active_tool": status.get("activeTool"), "tool_names": sorted(names)})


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


def parking_evidence(summary: dict, order: dict, step: dict, plan: dict, read, receipt: dict | None = None, *,
                     latest_frame: int | None = None, baseline: str | None = None) -> dict:
    incident = assessment = None
    try:
        assessment = _assessment(summary, order, allow_green=True, scope="parking")
        snapshot = facility_snapshot(summary, order)
        short_window = latest_frame is not None
        if short_window:
            authorization = parking_short_window_authorization(order, step)
            lock = _parking_window_lock(order)
            scene, slot = _parking_window_scene(order, snapshot, read, latest_frame, baseline)
        else:
            scene = _park_scene(snapshot, summary, order, read)
            _require(scene["frame"] == order["snapshot_frame"], "ORDER_SCOPE_IDENTITY", "工单与原生核验不在同一帧")
        site, frontage = _parking_site(order, step, plan, snapshot)
        ping = _facility_bridge_handshake(snapshot, read)
        four_checks = definition_evidence.supports_construction_four_checks(ping)
        incident = _ParkingIncidents(snapshot, plan, site, frontage, frontage_only=four_checks)
        facts = _read_checked(read, scene, incident=incident)
        definitions = parking_idle(read, scene=scene, bridge_version=facts.get("bridge_version"), prepare=True,
                                   strict=short_window, handshake=ping)
        binding = _park_binding(order, step)
        window = {}
        check_graph = None
        unrelated_new_road = None
        if short_window:
            source = snapshot[sc.CITY_FACTS_BLOCK]
            capacity = _parking_capacity(read, scene, source)
            window = {"audit_frame": order["snapshot_frame"], "audit_snapshot_sha256": order["snapshot_sha256"],
                      "authorization_sha256": authorization, "baseline": slot,
                      "lock_fingerprint": _parking_lock_fingerprint(lock)}
            if definitions is not None:
                window["definition_baseline"] = definitions
            terrain = read("/city/terrain", resolution=snapshot["terrain"]["resolution"])
            frontage_row = jr._native_rows(snapshot["road_graph"]["roads"], "road", "批准快照门前路")[frontage]

            def check_graph(graph):
                _, live_frontage = _parking_site(order, step, plan, {"road_graph": graph, "terrain": terrain})
                _require(live_frontage == frontage, "ORDER_SCOPE_ACCESS", "现时地面接路须仍为原版本化门前路")

            def unrelated_new_road(road, route_roads):
                return _parking_unrelated_building_road(road, route_roads, site, plan, frontage_row)

        if receipt is None:
            if incident.positive:
                _facility_traffic(summary, snapshot, scene, site, frontage, read, facts, parking=True,
                                  current_graph_check=check_graph, unrelated_new_road=unrelated_new_road, incident=incident,
                                  four_checks=four_checks)
            elif short_window:
                # The role that takes the utilities sample verifies that the same road is still at grade.
                local_proof = (_facility_frontage_proof(snapshot, frontage) if four_checks
                               else _parking_traffic_scope(snapshot["road_graph"], site, frontage))
                check_graph(pilot._live_graph(read, snapshot, local_proof["route_nodes"], unrelated_new_road=unrelated_new_road,
                                              **({"facility_topology": True} if four_checks else {})))
            native = read("/city/road-utility-evidence", index=frontage[0], version=frontage[1])
            _park_water(native, snapshot, scene, frontage, facts, PARKING_NETWORKS)
            if short_window:
                _require(_parking_window_lock(order) == lock, "ORDER_SCOPE_LOCK", "采证期间工单锁已更换")
            stops = _finish(read, scene, ordinary=short_window, incident=incident)
            incident_result = incident.result(stops, scene) if incident.roster is not None else {}
            return {"kind": "order_scope_parking_utilities", "schema_version": 1, "binding": binding,
                    "scene": scene, "native": native, "assessment": _parking_site_assessment(assessment, frontage), **incident_result,
                    **({"short_window": window} if short_window else {})}
        _require(receipt.get("kind") == "order_scope_parking_utilities" and receipt.get("schema_version") == 1
                 and receipt.get("binding") == binding and receipt.get("scene") == scene
                 and ((receipt.get("short_window") == window) if short_window else "short_window" not in receipt),
                 "ORDER_SCOPE_WATER", "停车场须有当前暂停帧、原审批、工单及设施对应的三网接续回执")
        _park_water(receipt.get("native"), snapshot, scene, frontage, facts, PARKING_NETWORKS)
        parking_building(step, read)
        proof, outside, retained = _facility_traffic(summary, snapshot, scene, site, frontage, read, facts, parking=True,
                                                     current_graph_check=check_graph, unrelated_new_road=unrelated_new_road,
                                                     incident=incident, four_checks=four_checks)
        if short_window:
            _require(_parking_window_lock(order) == lock, "ORDER_SCOPE_LOCK", "核验期间工单锁已更换")
        stops = _finish(read, scene, ordinary=short_window, incident=incident)
        incident_result = incident.result(stops, scene) if incident.roster is not None else {}
        _require(receipt.get("separated_deadlocks") == incident_result.get("separated_deadlocks"), "STOP_LINE",
                 {**incident_result, "prior_separated_deadlocks": receipt.get("separated_deadlocks"),
                  "reason": "三网取证后本工单分流的原生车辆环发生变化"})
        if short_window:
            proof.update(window, current_lifeline_readings=capacity)
        if incident.roster is not None:
            retained["parking_incident"] = incident
        return {"report": {**_parking_site_assessment(assessment, frontage), **proof, "step": step["op_id"], "frame": scene["frame"],
                           "bridge_version": facts.get("bridge_version"), "game_version": facts.get("game_version"),
                           "frontage_utilities": list(PARKING_NETWORKS), "other_traffic_entities": outside, **incident_result},
                "scene": scene, "binding": binding, "frontage_before": receipt["native"], **retained}
    except ScopeRejected as exc:
        reason = exc.reason
        if incident is not None and incident.positive and exc.code != "STOP_LINE":
            reason = incident.failure(reason)
        if assessment is not None:
            reason = {**(reason if isinstance(reason, dict) else {"reason": reason}), "assessment": assessment}
        if reason is exc.reason:
            raise
        raise ScopeRejected(exc.code, reason) from exc
    except (zp.Rejected, pilot.PilotEvidenceError) as exc:
        reason = incident.failure(str(exc)) if incident is not None else str(exc)
        if assessment is not None:
            reason = {**(reason if isinstance(reason, dict) else {"reason": reason}), "assessment": assessment}
        raise ScopeRejected(exc.code, reason) from exc
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError, work_order_lock.LockError) as exc:
        reason = incident.failure(str(exc)) if incident is not None else str(exc)
        if assessment is not None:
            reason = {**(reason if isinstance(reason, dict) else {"reason": reason}), "assessment": assessment}
        raise ScopeRejected(getattr(exc, "code", "ORDER_SCOPE_UNVERIFIED"), reason) from exc


def _parking_site_assessment(assessment: dict, frontage: tuple[int, int]) -> dict:
    """The parking caller has already verified the site utilities and stop lines."""
    if not (power_checks := assessment.get("site_power_check")):
        return assessment
    return {**assessment, "site_power_check": [{**item, "scope": "VERIFIED_LOCAL_FRONTAGE_ELECTRICITY",
                                                 "frontage": f"{frontage[0]}:{frontage[1]}"}
                                                for item in power_checks]}


def finish_parking(proof: dict, status: int, preview: dict, read, records: list[dict], trace: dict | None = None,
                   *, regeneration: dict | None = None, construction: dict | None = None) -> bool:
    result = preview.get("result") or {}
    diagnostic = {"http_status": status, "binding": proof["binding"], "scene": proof["scene"],
                  **{k: preview[k] for k in ("verdict", "coverage", "unchanged", "errorCount", "errors", "warningCount",
                                             "warnings", "willHide", "willDemolish", "ignoreErrorsEnabled") if k in preview},
                  "result": {k: result[k] for k in ("deleted", "deletedCount", "deletedTruncated", "modified") if k in result}}
    try:
        selected = {key: value for key, value in (("regeneration", regeneration), ("construction", construction)) if value is not None}
        demolition = finish_park(proof, status, preview, read, records, trace, **selected)
        _require((construction is not None and "roadTopology" in construction)
                 or (preview.get("verdict") == "pass" and preview.get("warnings") == [] and preview.get("warningCount") == 0)
                 or demolition and proof.get("apply_impact") is not None, "ORDER_SCOPE_PREVIEW",
                 "停车场须无预演警告，或全部警告和影响均逐栋对回已核可清的自长建筑")
        if proof["report"].get("bridge_version") not in (sim_hold.CLEANUP_WINDOW_VERSION, *definition_evidence.BRIDGE_VERSIONS):
            parking_idle(read, strict="audit_frame" in proof["report"])
        return demolition
    except ScopeRejected as exc:
        raise ScopeRejected(exc.code, {**diagnostic, "reason": exc.reason}) from exc


def retest_parking(proof: dict, step: dict, read, *, services: dict | None = None) -> dict:
    incident = proof.get("parking_incident")
    try:
        state = read("/state")
        zp.paused_stamp(state)
        scene = local._scene(state)
        original = proof["scene"]
        identity = original["identity"]
        expected = {**identity, "editsSinceCheckpoint": identity["editsSinceCheckpoint"] + 1}
        _require(scene == {**original, "identity": expected}, "ORDER_SCOPE_SCENE",
                 {"reason": "落地后的载入、帧、暂停或原生编辑计数与单次发送不符",
                  "expected": {**original, "identity": expected}, "actual": scene})
        options = {"incident": incident} if incident is not None else {}
        facts = _read_checked(read, scene, **options)
        version = facts.get("bridge_version")
        approved_version = proof.get("report", {}).get("bridge_version")
        _require(approved_version is None or version == approved_version, "ORDER_SCOPE_SCENE", "落地后原生桥版本变化")
        parking_idle(read, scene=scene, bridge_version=version, strict="audit_frame" in proof.get("report", {}))
        placed = parking_building(step, read, after=True)
        if incident is not None and incident.positive and not proof.get("four_checks"):
            _confirm_park_traffic(proof, read, scene)
        stops = _finish(read, scene, **options)
        incident_result = incident.result(stops, scene) if incident is not None else {"stop_lines": facts["stop_lines"]}
        return {"building": placed, "scene": scene, **incident_result,
                "service_status": "VERIFIED" if services is not None else "RETEST_PENDING",
                "reason": "已核实本工单设施和三网物理接续" if services is not None else "停帧已核实建成，启用车位、实际使用与服务连接待独立复测"}
    except ScopeRejected:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        reason = incident.failure(str(exc)) if incident is not None else str(exc)
        raise ScopeRejected(getattr(exc, "code", "PARKING_READBACK_UNVERIFIED"), reason) from exc
