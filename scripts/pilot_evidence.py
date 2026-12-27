"""Read-only evidence for one zoning trial. Approval and sending stay with zone_release."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any, Callable

import city_facts
import city_plan
import junction_review as jr
import local_traffic_observe as local
import pilot_continuity as pc
import source_contract as sc
from _common import identity_of

_BINDING_FIELDS = (
    "save_id", "run_id", "snapshot_run_id", "revision", "synthetic", "session_id", "load_generation", "frame",
    "edit_count", "approval_sha256", "plan_sha256", "list_sha256", "batch_id", "step_id", "wo_id",
)
_SPLIT_LENGTH_PRECISION_BRIDGES = ("0.9.0-searoc.12", *pc.NATIVE_CONTINUITY_VERSIONS)


class PilotEvidenceError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.reason = detail


def _require(condition: bool, code: str, detail: str) -> None:
    if not condition:
        raise PilotEvidenceError(code, detail)


def _same(value: Any, expected: Any) -> bool:
    return type(value) is type(expected) and value == expected


def _ref_text(ref: tuple[int, int]) -> str:
    return f"{ref[0]}:{ref[1]}"


def _cells(snapshot: dict, expect: dict, revision: int, *, after: bool) -> list[tuple[int, int]]:
    # zone_release already reconciles the complete native cells against the per-zone totals.
    # Import here because the normal release entry point calls this module.
    from zone_release import _snapshot_cells
    from plan_executor import _inside

    try:
        grid, bounds = _snapshot_cells(snapshot, revision)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise PilotEvidenceError("PILOT_CELLS_UNVERIFIED", str(exc)) from exc
    rect = expect["rect"]
    _require(all(bounds[0] <= pos <= bounds[1] for pos in rect), "PILOT_CELLS_UNVERIFIED", "原框不全在已采地图范围内")
    eligible = set()
    wanted = expect["zone"].casefold()
    for x, z, zone, used in grid.inside(rect):
        # Same native half-cell and integer rounding margins as the ordinary offline check.
        if not _inside(x, z, rect, 3.5):
            continue
        if after:
            _require(zone >= 0 and grid.names[zone].casefold() == wanted, "PILOT_READBACK_UNVERIFIED",
                     f"原框格 ({x}, {z}) 未证实已划为目标分区")
        else:
            _require(zone == -1 and not used, "PILOT_CELLS_ALREADY_USED",
                     f"原框格 ({x}, {z}) 已划或被占用")
        if _inside(x, z, rect, 4.5):
            eligible.add((x, z))
    _require(bool(eligible), "PILOT_CELLS_UNVERIFIED", "原框没有能排除整数舍入歧义的街边格")
    return sorted(eligible)


def _review(artifact: dict, snapshot: dict, bindings: dict, rect: list[float]) -> dict:
    review = artifact.get("junction_review")
    _require(isinstance(review, dict) and review.get("kind") == jr.PREFLIGHT_KIND
             and review.get("brief_scope") == {"status": "PREFLIGHT"} and review.get("basis") == "approach",
             "PILOT_TRAFFIC_UNVERIFIED", "需要正式原帧纯读路口前置原件与原生逐进口口径")
    jr.validate_review({**review, "kind": jr.KIND})
    who = identity_of(snapshot)
    for key in ("save_id", "synthetic", "wo_id"):
        _require(_same(review.get(key), bindings[key]), "PILOT_EVIDENCE_IDENTITY", f"路口证据 {key} 与本工单不符")
    _require(_same(review.get("revision"), bindings["revision"]) and review.get("run_id") == bindings["run_id"]
             and who["run_id"] == bindings["snapshot_run_id"], "PILOT_EVIDENCE_IDENTITY", "路口或逐格证据运行身份不符")
    x0, z0, x1, z1 = rect
    raw_site = review.get("site")
    polygon = raw_site.get("polygon") if isinstance(raw_site, dict) else None
    _require(isinstance(polygon, list) and len(polygon) in (4, 5)
             and (len(polygon) != 5 or polygon[0] == polygon[-1])
             and all(isinstance(p, list) and len(p) == 2 and all(jr._number(v, -math.inf) for v in p)
                     for p in polygon)
             and {tuple(p) for p in polygon[:4]} == {(x0, z0), (x1, z0), (x1, z1), (x0, z1)}
             and all((a[0] == b[0]) != (a[1] == b[1]) for a, b in zip(polygon[:4], polygon[1:4] + polygon[:1])),
             "PILOT_EVIDENCE_SCOPE", "前置取样必须使用原批准框的矩形边界")
    _require(len(review["samples"]) == 1, "PILOT_TRAFFIC_UNVERIFIED", "每次工单判断需独立的一份当前帧逐进口取样")
    sample = review["samples"][0]
    scene = local._scene(snapshot["state"])
    observation = sample["observation"]
    sim = observation.get("simulation", {})
    _require(sample["run_id"] == review["run_id"] and _same(sample.get("revision"), bindings["revision"])
             and sample.get("frame_index") == scene["frame"] == observation.get("expected_frame")
             and sample.get("scene") == observation.get("before") == observation.get("after") == scene
             and scene["paused"] is True and sim.get("read_only") is True and sim.get("restored") is False
             and all(jr._number(sim.get(key), 0, 0) for key in ("selectedSpeed", "effectiveSpeed")),
             "PILOT_EVIDENCE_IDENTITY", "路口取样与正式快照的载入、暂停帧或施工计数不符")
    vehicles = snapshot.get("vehicles", {})
    deadlocks = vehicles.get("deadlocks", {})
    _require("area" in vehicles and vehicles["area"] is None and _same(deadlocks.get("count"), 0)
             and deadlocks.get("items") == [], "PILOT_STOP_LINES", "同帧原生快照的死锁读数缺证或已触线")

    for stage in ("before", "after"):
        reported = observation.get("stop_lines", {}).get(stage, {})
        stops = reported.get("stop_lines", {})
        facts = reported.get("facts", {})
        verified = {"stop_lines": dict.fromkeys(local.STOP_FIELDS), "issues": []}

        def read(path: str, **_params: Any) -> dict:
            return vehicles if path == "/city/vehicles" else facts

        _require(reported.get("issues") == []
                 and all(_same(stops.get(k), 0) for k in local.STOP_FIELDS)
                 and local._read_stop_lines(read, scene, verified),
                 "PILOT_STOP_LINES", f"路口取样 {stage} 的四项停手线缺证或已触线")
    _require(review["open_ends"] == [], "PILOT_TRAFFIC_UNVERIFIED", "局部影响范围存在未核路头")
    return review


def _graph(snapshot: dict, review: dict) -> tuple[dict, dict, list[int]]:
    raw = snapshot["road_graph"]
    roads = jr._native_rows(raw["roads"], "road", "全城路网")
    nodes = jr._native_rows(raw["junctions"], "node", "全城路网节点")
    _require("area" in raw and raw["area"] is None and _same(raw.get("roadsMatched"), len(roads))
             and len(nodes) == len({index for index, _ in nodes}) and len(roads) == len({index for index, _ in roads}),
             "PILOT_ROADS_UNVERIFIED", "道路图不是完整的全城原生实体图")
    by_node, edges = jr._index_graph(raw)
    actual = {node["intersection_id"]: node for node in review["junctions"]}
    baseline, _, _ = jr.affected_junctions(raw, review["site"])
    expected, _, ends = jr.affected_junctions(raw, review["site"], set(actual) - set(baseline), route_nodes=(touched := set()))
    sample = review["samples"][0]
    certified = {pc.node_ref(row)[0] for row in sample.get(pc.FIELD, [])}
    route = sample["route_nodes"]
    _require(isinstance(route, list) and all(type(node) is int and node > 0 for node in route)
             and route == sorted(touched | set(expected.values()) | certified) and not ends and set(actual) == set(expected),
             "PILOT_ROADS_UNVERIFIED", "取样范围与原框实际影响路口及道路不一致")
    _require(review["samples"][0]["network"] == jr._strict_network(by_node, edges, route),
             "PILOT_ROADS_UNVERIFIED", "路口取样与当前实体路网指纹不一致")
    return by_node, edges, route


def _traffic_facts(snapshot: dict, scene: dict | None = None) -> dict:
    if scene is None:
        scene = local._scene(snapshot["state"])
    facts = snapshot.get(sc.CITY_FACTS_BLOCK)
    _require(isinstance(facts, dict), "PILOT_TRAFFIC_UNVERIFIED", "缺当前全域原生逐段排队列表")
    try:
        return jr._queues(lambda _path, **_params: facts, scene)
    except jr.ReviewError as exc:
        raise PilotEvidenceError("PILOT_TRAFFIC_UNVERIFIED", str(exc)) from exc


def _same_native_length_source(snapshot: dict, *observations: dict, scene: dict | None = None) -> bool:
    if snapshot.get("source") != "cs2mcp-bridge" or snapshot.get("collector") != "capture_snapshot.py":
        return False
    facts = snapshot.get(sc.CITY_FACTS_BLOCK) or {}
    version, frame = facts.get("gameVersion"), snapshot["state"]["simulation"]["frameIndex"]
    bridge = facts.get("bridgeVersion")
    current_frame = frame if scene is None else scene["frame"]
    return (bridge in _SPLIT_LENGTH_PRECISION_BRIDGES and isinstance(version, str) and bool(version) and bool(observations)
            and _same(facts.get("frameIndex"), frame)
            and all(isinstance(row, dict) and row.get("bridgeVersion") == bridge
                    and row.get("gameVersion") == version and _same(row.get("frameIndex"), current_frame)
                    for row in observations))


def _same_length(approach: Any, graph: Any, *, rounded: bool) -> bool:
    if not jr._number(approach, jr.EPS) or not jr._number(graph, jr.EPS):
        return False
    if not rounded:
        return math.isclose(approach, graph, abs_tol=0.11)
    # Both endpoints read the same Curve.m_Length. RoadGraph rounds to metres;
    # the approach endpoint rounds to tenths. Compare the implied intervals.
    arm, edge = Decimal(str(approach)), Decimal(str(graph))
    return (arm.as_tuple().exponent >= -1 and edge == edge.to_integral_value()
            and abs(arm - edge) <= Decimal("0.55"))


def _traffic(snapshot: dict, review: dict, nodes: dict, edges: dict, route: list[int], *,
             rounded_lengths: bool = False, scene: dict | None = None, parking_incident: bool = False) -> dict:
    queues = _traffic_facts(snapshot, scene)
    listed = city_facts.sections(snapshot)["traffic"]["queues"]["items"]
    queue_rows = jr._native_rows(listed, "road", "排队")
    roads = {ref: edge for node in route for ref, edge in edges[node].items()}
    queue_refs_by_index = {}
    if parking_incident:
        for ref in queues:
            queue_refs_by_index.setdefault(ref[0], set()).add(ref)
    for ref, row in roads.items():
        _require(not parking_incident or queue_refs_by_index.get(ref[0], {ref}) == {ref},
                 "PILOT_TRAFFIC_UNVERIFIED", f"路 {_ref_text(ref)} 的排队读数实体版本不符")
        length = row.get("length")
        _require(jr._number(length, jr.EPS), "PILOT_TRAFFIC_UNVERIFIED", f"路 {_ref_text(ref)} 缺有效长度")
        if rounded_lengths:
            _require(float(length).is_integer() and length >= 1, "PILOT_TRAFFIC_UNVERIFIED",
                     f"路 {_ref_text(ref)} 的全图原生长度 {length!r} 不符合整米来源")
            length -= 0.5  # Check spillback at the shortest length this source allows.
        queue = queues.get(ref, 0)
        upper_queue = queue + 0.05 if rounded_lengths and ref in queues else queue
        _require(upper_queue < jr.QUEUE_RATIO * length, "PILOT_SPILLBACK",
                 f"路 {_ref_text(ref)} 排队上界 {upper_queue:g} m，达到路段回溢线")
        if queue:
            blocker = queue_rows[ref].get("headWaitingFor")
            _require(isinstance(blocker, str) and bool(blocker), "PILOT_TRAFFIC_UNVERIFIED",
                     f"路 {_ref_text(ref)} 缺队首等待原因")
            terminals = (row["startNode"], row["endNode"])
            joined = {other for node in terminals for other in edges.get(node, {}) if other != ref}
            if parking_incident and blocker == "Continuing":
                _require(all(node in nodes and _same(nodes[node].get("roadsConnected"), len(edges.get(node, {})))
                             for node in terminals)
                         and all(queue_refs_by_index.get(other[0], {other}) == {other} for other in joined),
                         "PILOT_TRAFFIC_UNVERIFIED", f"路 {_ref_text(ref)} 两端相连排队未对齐完整的当前道路版本")
            _require(blocker != "Continuing" or not any(queues.get(other, 0) for other in joined),
                     "PILOT_SPILLBACK_UNRESOLVED", f"路 {_ref_text(ref)} 队首在等前车且相连路段也排队，缺跨段回溢判别")
    mismatches = []
    for item in review["junctions"]:
        name = item["intersection_id"]
        index = item["node"]["index"]
        node = nodes[index]
        todo = edges[index]
        reading = item["readings"][0]
        arms = jr._native_rows(reading["approaches"], "road", name)
        _require(item["node"] == node["node"] and item["position"] == node["position"]
                 and _same(reading.get("roads_connected"), len(todo)) and arms.keys() == todo.keys()
                 and type(reading.get("node_jam_icon")) is bool,
                 "PILOT_TRAFFIC_UNVERIFIED", f"{name} 逐进口原生范围不完整")
        _require(not reading["jam_icon"] and not reading["node_jam_icon"] and not reading["deadlock"],
                 "PILOT_SPILLBACK", f"{name} 有原生堵塞图标或车辆死锁")
        for ref, arm in arms.items():
            edge = todo[ref]
            lanes = arm.get("inbound_lanes")
            inflow, length, queue = (arm.get(k) for k in ("inbound_flow_by_period", "length_m", "queue_m"))
            end, expected_queue = edge["endNode"] == index, queues.get(ref, 0)
            comparisons = (
                (type(lanes) is int and lanes >= 0, "inbound_lanes", lanes, "非负整数"),
                (type(arm.get("jam_icon")) is bool, "jam_icon", arm.get("jam_icon"), "布尔值"),
                (arm.get("node_is_end") is end, "node_is_end", arm.get("node_is_end"), end),
                (jr._flows(inflow) if lanes else "inbound_flow_by_period" in arm and inflow is None, "inbound_flow_by_period", inflow,
                 "四段有效驶入指数" if lanes else None),
                (arm["prefab"] == edge["prefab"], "prefab", arm["prefab"], edge["prefab"]),
                (_same_length(length, edge["length"], rounded=rounded_lengths),
                 "length_m", length, edge["length"]),
                (jr._number(queue) and queue == expected_queue, "queue_m", queue, expected_queue),
            )
            details = [f"{key}={observed!r}（预期 {expected!r}）" for ok, key, observed, expected in comparisons if not ok]
            if details:
                mismatches.append(f"{name} 的道路 {_ref_text(ref)} " + "、".join(details))
            elif arm["jam_icon"]:
                raise PilotEvidenceError("PILOT_SPILLBACK", f"{name} 的道路 {_ref_text(ref)} 有原生堵塞图标")
    if mismatches:
        raise PilotEvidenceError("PILOT_TRAFFIC_UNVERIFIED", f"{len(mismatches)} 个逐进口与原生证据不符：" + "；".join(mismatches[:8]))
    return {"junctions": len(review["junctions"]), "roads": len(roads)}


def _deck_at(road: dict, point: tuple[float, float]) -> tuple[Any, float]:
    from plan_executor import _closest_t, _road_curve

    controls = road.get("controls")
    if sc.road_curve_points(road) is None or not all(
            jr._number(value, -math.inf) for value in (road["start"].get("y"), controls[1], controls[4], road["end"].get("y"))):
        raise PilotEvidenceError("PILOT_FRONTAGE_UNVERIFIED", f"临街候选 {_ref_text((road['road']['index'], road['road']['version']))}"
                                 "缺现地三维道路曲线")
    curve = _road_curve(road)
    t = _closest_t(curve, point)
    u = 1 - t
    y = u ** 3 * road["start"]["y"] + 3 * u * u * t * controls[1] + 3 * u * t * t * controls[4] + t ** 3 * road["end"]["y"]
    return city_plan._bezier(curve, t), y


def _frontage(snapshot: dict, cells: list[tuple[int, int]], plan: dict, edges: dict, route: list[int]) -> set:
    seen = set()
    frontage = set()
    # The complete roadside grid proves visibility. Cross-check actual road geometry
    # against all streets in the local network; a visually close isolated road cannot certify access.
    terrain = snapshot["terrain"]
    covered = {ref for node in route for ref in edges[node]}
    for road in snapshot["road_graph"]["roads"]:
        if road.get("partOfBuilding") is not False or not city_plan._serves_lots(road["prefab"]):
            continue
        ref = road["road"]["index"], road["road"]["version"]
        points = city_plan._road_points(road)
        try:
            reach = city_plan._prefab_number(plan, road["prefab"], "network", "width") / 2 + city_plan.ZONE_DEPTH_M
        except city_plan.DataMissing as exc:
            if ref in covered and any(city_plan._nearest(points, pt)[0] <= city_plan.ZONE_DEPTH_M for pt in cells):
                raise PilotEvidenceError("PILOT_FRONTAGE_UNVERIFIED", f"临街候选 {_ref_text(ref)} 缺已核原生资产宽度") from exc
            continue
        x0, z0, x1, z1 = city_plan._bbox(points)
        nearby = ((x, z) for x, z in cells if x0 - reach <= x <= x1 + reach and z0 - reach <= z <= z1 + reach)
        for pt in nearby:
            if city_plan._nearest(points, pt)[0] > reach:
                continue
            at, elevation = _deck_at(road, pt)
            ground = sc._terrain_height_at(terrain, *at)[0]
            if ground is None:
                raise PilotEvidenceError("PILOT_FRONTAGE_UNVERIFIED", f"临街候选 {_ref_text(ref)} 未核与地面相对高度")
            if abs(elevation - ground) < city_plan.ELEVATION_LIMIT_M:
                _require(ref in covered, "PILOT_FRONTAGE_UNVERIFIED",
                         f"临街候选 {_ref_text(ref)} 缺同帧路口范围覆盖")
                seen.add(pt)
                frontage.add(ref)
    _require(seen == set(cells), "PILOT_FRONTAGE_UNVERIFIED", "不能在同帧实体道路上核齐原框可划格的地面临街")
    return frontage


def _movement(inbound: float, outbound: float) -> str | None:
    angle = (outbound - inbound) % 360 - 180
    # Native bearings are rounded to 0.1 degrees. Near the bridge's 21-degree split
    # either class could apply and cannot identify a single destination.
    if abs(abs(angle) - 21) <= 0.11:
        return None
    return "straight" if abs(angle) < 21 else "right" if angle > 0 else "left"


def _connections(nodes: dict, edges: dict, observed: dict) -> tuple[dict, dict]:
    incoming, outgoing = defaultdict(set), defaultdict(set)
    for index, reading in observed.items():
        node = nodes[index]
        rows = edges[index]
        native = node.get("approaches")
        if not isinstance(native, list) or not all(isinstance(row, dict) for row in native):
            continue
        arms = jr._native_rows(native, "road", "原生路口控制")
        if arms.keys() != rows.keys() or any(
            arm.get("end") not in ("start", "end") or rows[ref][arm["end"] + "Node"] != index
            or not jr._number(arm.get("bearing"), 0, 360)
            or type(arm.get("lanesIn")) is not int or arm["lanesIn"] < 0
            or type(arm.get("lanesOut")) is not int or arm["lanesOut"] < 0
            or arm["lanesIn"] != reading[ref].get("inbound_lanes")
            for ref, arm in arms.items()
        ):
            continue
        for ref, arm in arms.items():
            if not arm["lanesIn"] or not isinstance(arm.get("turns"), list) or not isinstance(arm.get("ban"), list):
                continue
            possible = defaultdict(list)
            for other, target in arms.items():
                if other == ref or not target["lanesOut"]:
                    continue
                turn = _movement(arm["bearing"], target["bearing"])
                possible[turn].append(other)
            if possible.get(None):
                continue
            for turn, targets in possible.items():
                if len(targets) == 1 and turn in arm["turns"] and turn not in arm["ban"]:
                    other = targets[0]
                    outgoing[ref].add((index, other))
                    incoming[other].add((index, ref))
    return incoming, outgoing


def _access(review: dict, nodes: dict, edges: dict, frontage: set, *, continuity: dict | None = None) -> None:
    observed = {j["node"]["index"]: jr._native_rows(j["readings"][0]["approaches"], "road", j["intersection_id"])
                for j in review["junctions"]}
    incoming, outgoing = _connections(nodes, edges, observed)
    continuity = continuity or {}
    for node, pairs in continuity.items():
        for source, target in pairs:
            outgoing[source].add((node, target))
            incoming[target].add((node, source))
    for ref in sorted(frontage):
        # Check the far end of the next edge, in the same driving direction.
        # Having a second edge there alone leaves opposing one-way roads unproven.
        def connects(options: set, onward: dict) -> bool:
            pending = list(options)
            used = set()
            while pending:
                step = node, next_ref = pending.pop()
                if step in used:
                    continue
                used.add(step)
                edge = edges[node][next_ref]
                other_end = edge["endNode"] if edge["startNode"] == node else edge["startNode"]
                if nodes.get(other_end, {}).get("outsideConnection") is True:
                    return True
                next_steps = {(at, beyond) for at, beyond in onward[next_ref] if at == other_end and beyond not in {ref, next_ref}}
                if other_end in continuity:
                    pending.extend(next_steps)
                elif next_steps:
                    return True
            return False

        _require(connects(incoming[ref], incoming) and connects(outgoing[ref], outgoing), "PILOT_ACCESS_UNVERIFIED",
                 f"临街道路 {_ref_text(ref)} 未核到明确的进出车道及下一节点的同向延续或原生外联")


def validate(path: Path, bindings: dict, snapshot: dict, step: dict, *, plan: dict, after: bool = False) -> dict:
    """Validate a bound, single-frame preflight without reading or writing the game."""

    try:
        artifact = json.loads(path.read_text(encoding="utf-8-sig"))
        recorded = artifact["bindings"]
        _require(all(_same(recorded[key], bindings[key]) for key in _BINDING_FIELDS),
                 "PILOT_EVIDENCE_IDENTITY", "证据与原批准、清单、工单或同帧现场身份不符")
        who = identity_of(snapshot)
        _require(bindings["synthetic"] is False and who["synthetic"] is False and who["save_id"] == bindings["save_id"]
                 and who["revision"] == str(bindings["revision"]) and type(bindings["revision"]) is int,
                 "PILOT_EVIDENCE_IDENTITY", "逐格快照与本工单的存档或修订不符")
        state = snapshot["state"]
        native = state["session"]
        _require(_same(native.get("sessionGuid"), bindings["session_id"])
                 and _same(native.get("loadGeneration"), bindings["load_generation"])
                 and _same(native.get("editsSinceCheckpoint"), bindings["edit_count"])
                 and _same(state["simulation"].get("frameIndex"), bindings["frame"]),
                 "PILOT_EVIDENCE_IDENTITY", "快照原生载入、帧或施工计数与本工单不符")
        expect = step["expect"]
        _require(step["op_id"] == bindings["step_id"] and expect["kind"] == "zone",
                 "PILOT_EVIDENCE_SCOPE", "证据未绑定本次原框划区动作")
        review = _review(artifact, snapshot, bindings, expect["rect"])
        cells = _cells(snapshot, expect, bindings["revision"], after=after)
        nodes, edges, route = _graph(snapshot, review)
        sample = review["samples"][0]
        stop_samples = sample["observation"]["stop_lines"]
        rounded = _same_native_length_source(snapshot, stop_samples["before"]["facts"], stop_samples["after"]["facts"])
        continuity, continuity_proof = {}, {}
        if pc.FIELD in sample:
            _require(rounded and pc.native_version(snapshot.get(sc.CITY_FACTS_BLOCK)), pc.ContinuityError.code,
                     "只有支持二度车道转接的同版同帧原生事实可作证明")
            records = sample[pc.FIELD]
            continuity, fingerprint = pc.verify(records, nodes, edges, sample["scene"])
            continuity_proof[pc.FIELD] = {"nodes": sorted(pc.node_ref(row) for row in records), "sha256": fingerprint}
        traffic = _traffic(snapshot, review, nodes, edges, route, rounded_lengths=rounded)
        frontage = _frontage(snapshot, cells, plan, edges, route)
        _access(review, nodes, edges, frontage, continuity=continuity)
    except pc.ContinuityError as exc:
        raise PilotEvidenceError(exc.code, str(exc)) from exc
    except PilotEvidenceError:
        raise
    except (AttributeError, OSError, TypeError, KeyError, ValueError, IndexError) as exc:
        raise PilotEvidenceError("PILOT_EVIDENCE_UNVERIFIED", f"已冻结证据缺字段、格式无效或无法读取：{exc}") from exc

    return {"status": "VERIFIED", "frame": bindings["frame"], "cells": len(cells), **traffic, **continuity_proof,
            "frontage_roads": sorted(_ref_text(ref) for ref in frontage), "route_nodes": route,
            "intersections": {j["intersection_id"]: j["node"]["index"] for j in review["junctions"]}}


def _live_graph(read: Callable, snapshot: dict, route: list[int], *,
                unrelated_new_road: Callable[[dict, dict], bool] | None = None,
                facility_topology: bool = False) -> dict:
    original = snapshot["road_graph"]
    old_nodes, old_edges = jr._index_graph(original)
    before = {ref: road for index in route for ref, road in old_edges[index].items()}
    positions = [tuple(road[end][axis] for axis in ("x", "z")) for road in before.values() for end in ("start", "end")]
    x0, z0, x1, z1 = city_plan._bbox(positions)
    center = (x0 + x1) / 2, (z0 + z1) / 2
    radius = math.ceil(max(math.dist(center, pos) for pos in positions) + jr.SITE_REACH_M)
    _require(radius <= sc.ROAD_GRAPH_RADIUS_M, "PILOT_LIVE_ROADS_UNVERIFIED",
             "局部实际路线超出已核单次原生路网读回半径")
    area = {"x": center[0], "z": center[1], "radius": radius}
    page = read(sc.ROAD_GRAPH_PATH, **area, limit=sc.ROAD_GRAPH_LIMIT, curves=True)
    roads, curves = page["roads"], page.get("curves")
    has_curves = isinstance(curves, list) and len(curves) == len(roads)
    _require(sc.sweep_area_matches(page.get("area"), area) and _same(page.get("roadsMatched"), len(roads))
             and (facility_topology or has_curves) and page.get("unknownPrefabCount", 0) == 0,
             "PILOT_LIVE_ROADS_UNVERIFIED", "现场路网读回的范围、资产或分页不完整")
    parts = [{**road, "controls": controls} for road, controls in zip(roads, curves)] if has_curves else roads
    graph = {"roads": parts, "junctions": page["junctions"]}
    by_ref = jr._native_rows(parts, "road", "现场局部路网")
    node_refs = jr._native_rows(graph["junctions"], "node", "现场局部路网节点")
    nodes, edges = jr._index_graph(graph)
    if facility_topology:
        # Only public roads and existing junction connections are construction invariants.
        def road_ends(row, junctions):
            return row["prefab"], *(sc.voltage_edge_key(junctions[row[key]]["node"]) for key in ("startNode", "endNode"))

        for index in route:
            _require(index in nodes and nodes[index]["node"] == old_nodes[index]["node"],
                     "PILOT_LIVE_ROADS_CHANGED", f"既有路口 {index} 未回读到同一版本")
            previous = {ref: road for ref, road in old_edges[index].items() if road.get("partOfBuilding") is not True}
            current = {ref: road for ref, road in edges.get(index, {}).items() if road.get("partOfBuilding") is not True}
            _require(current.keys() == previous.keys() and all(road_ends(road, nodes) == road_ends(previous[ref], old_nodes)
                     for ref, road in current.items()), "PILOT_LIVE_ROADS_CHANGED", f"路口 {index} 的既有道路、路型、端点或接续已变")
        return graph
    _require(len(node_refs) == len(nodes) and before.keys() <= by_ref.keys()
             and all(index in nodes for index in route)
             and jr._strict_network(old_nodes, old_edges, route) == jr._strict_network(nodes, edges, route),
             "PILOT_LIVE_ROADS_CHANGED", "施工前现场路段、实体端点或信控与局部证据不同")
    original_roads = jr._native_rows(original["roads"], "road", "全城路网")
    fields = ("road", "prefab", "startNode", "endNode", "start", "end", "length", "controls", "partOfBuilding")
    for ref, live in by_ref.items():
        old = original_roads.get(ref, {})
        if (not old and unrelated_new_road is not None and live.get("startNode") in nodes and live.get("endNode") in nodes
                and unrelated_new_road(live, before)):
            continue
        _require(bool(old) and all(old.get(key) == live.get(key) for key in fields), "PILOT_LIVE_ROADS_CHANGED",
                 f"现场局部道路 {_ref_text(ref)} 是新增实体或三维路形已变")
    for index in route:
        live, old = nodes[index], old_nodes[index]
        geometry = ("roadsConnected", "segmentsConnected", "partOfBuilding")
        live_arms = jr._native_rows(live.get("approaches", []), "road", "现场转向")
        old_arms = jr._native_rows(old.get("approaches", []), "road", "采集时转向")
        _require(all(live.get(key) == old.get(key) for key in geometry) and live_arms == old_arms,
                 "PILOT_LIVE_ROADS_CHANGED", f"路口 {index} 的车道或实际允许转向已变")
    return graph


def revalidate_live(read: Callable[..., dict], proof: dict, snapshot: dict, *,
                    collect_continuity: tuple[pc.Ref, ...] = (), current_scene: dict | None = None,
                    check_graph: Callable[[dict], None] | None = None,
                    unrelated_new_road: Callable[[dict, dict], bool] | None = None,
                    parking_vehicles: Callable[..., dict] | None = None, facility_topology: bool = False) -> dict | None:
    """Re-read only the approved local road, queue and traffic evidence under the caller's lock."""
    try:
        route = proof["route_nodes"]
        graph = _live_graph(read, snapshot, route, **({"unrelated_new_road": unrelated_new_road} if unrelated_new_road is not None else {}),
                            **({"facility_topology": True} if facility_topology else {}))
        if check_graph is not None:
            check_graph(graph)
        scene = local._scene(snapshot["state"]) if current_scene is None else current_scene
        fetched = {}

        def tracked(path: str, **params: Any) -> dict:
            if path == "/city/vehicles" and parking_vehicles is not None:
                return parking_vehicles(graph, **params)
            answer = read(path, **params)
            if path == "/city/vehicles":
                deadlocks = answer.get("deadlocks", {})
                _require("area" in answer and answer["area"] is None and _same(deadlocks.get("count"), 0)
                         and deadlocks.get("items") == [], "PILOT_STOP_LINES", "施工前现场死锁缺证或已触线")
            fetched[path] = answer
            return answer

        intersections = proof["intersections"]
        readings, basis = jr.read_junctions(tracked, graph, intersections, strict_scene=scene)
        _require(basis == "approach", "PILOT_TRAFFIC_UNVERIFIED", "现场未返回原生逐进口读数")
        nodes, edges = jr._index_graph(graph)
        review = {"junctions": [{"intersection_id": name, "node": nodes[index]["node"], "position": nodes[index]["position"],
                                  "readings": [readings[name]]} for name, index in intersections.items()]}
        live_facts = fetched["/city/facts"]
        rounded = _same_native_length_source(snapshot, live_facts, scene=current_scene)
        _require(current_scene is None or rounded, "PILOT_TRAFFIC_UNVERIFIED", "施工帧排队读数与原快照的游戏或桥版本不一致")
        _traffic({**snapshot, sc.CITY_FACTS_BLOCK: live_facts}, review, nodes, edges, route, rounded_lengths=rounded,
                 scene=current_scene, parking_incident=parking_vehicles is not None)
        if facility_topology:
            return None  # Approved facilities use actual current traffic and old road topology, not a lane continuity lock.
        continuity = {}
        native_seal = None
        if pc.FIELD in proof or collect_continuity:
            _require(rounded and pc.native_version(live_facts), pc.ContinuityError.code, "临发送没有同版二度节点原生证据")
            before = local._scene(read("/state"))
            identity = {key: value for key, value in scene["identity"].items() if key != "editsSinceCheckpoint"}
            _require(local._scene_ready(before) and before["frame"] == scene["frame"]
                     and sc.compare_capture_sessions(identity, before["identity"])[0], pc.ContinuityError.code,
                     "临发送二度节点读回的暂停帧或载入不同")
            sealed = proof.get(pc.FIELD)
            _require(not collect_continuity or pc.FIELD not in proof, pc.ContinuityError.code,
                     "已封存的二度节点范围不可在读回时替换")
            refs = list(collect_continuity) if collect_continuity else [tuple(ref) for ref in sealed["nodes"]]
            records = pc.read_nodes(read, refs)
            continuity, fingerprint = pc.verify(records, nodes, edges, before, expected=refs)
            _require((sealed is None or fingerprint == sealed["sha256"]) and local._scene(read("/state")) == before,
                     pc.ContinuityError.code, "临发送的二度节点实际转接或原生现场已变化")
            native_seal = {"nodes": sorted(refs), "sha256": fingerprint}
        frontage = {tuple(map(int, ref.split(":"))) for ref in proof["frontage_roads"]}
        _access(review, nodes, edges, frontage, continuity=continuity)
        return native_seal if collect_continuity else None
    except pc.ContinuityError as exc:
        raise PilotEvidenceError(exc.code, str(exc)) from exc
    except PilotEvidenceError:
        raise
    except (AttributeError, OSError, TypeError, KeyError, ValueError, IndexError) as exc:
        raise PilotEvidenceError("PILOT_LIVE_EVIDENCE_UNVERIFIED", f"现场无法完整读回原框路网或交通证据：{exc}") from exc
