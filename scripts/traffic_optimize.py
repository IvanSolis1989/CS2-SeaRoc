#!/usr/bin/env python3
"""Read saved junction observations and produce traffic design candidates."""
from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import combinations
import math
from pathlib import Path
import re
import sys
import time

from _common import dump_json, load_json
import junction_review as review
import next_streets as streets


SCENE_KEYS = ("save_id", "synthetic", "load_generation", "session_guid")
NATIVE_SCENE = "native_traffic_scene"
TIME_RE = re.compile(r"(?:[T\s]|^)(\d{1,2}):[0-5]\d")
CYCLES = (60, 70, 80, 90, 100, 110, 120, 130, 140, 150)


def entity(value):
    if isinstance(value, dict):
        index, version = value.get("index"), value.get("version")
        value = f"{index}:{version}" if type(index) is type(version) is int else None
    return streets.entity(value, "entity")


def qualified_review(data):
    if isinstance(data, dict) and data.get("kind") == "tia_junction_preflight":
        data = {**data, "kind": review.KIND}
    data = review.validate_review(data)
    streets.token(data.get("save_id"), "save_id")
    if type(data.get("synthetic")) is not bool:
        raise ValueError("review requires an explicit synthetic flag")
    for sample in data["samples"]:
        if NATIVE_SCENE in sample:
            streets.token(sample[NATIVE_SCENE], NATIVE_SCENE)
        if sample.get("load_generation", data.get("load_generation")) is not None:
            generation = sample.get("load_generation", data.get("load_generation"))
            if type(generation) is not int or generation < 1:
                raise ValueError("invalid load generation")
    seen_nodes = set()
    for junction in data["junctions"]:
        node = entity(junction.get("node"))
        if node in seen_nodes:
            raise ValueError("duplicate versioned junction node")
        seen_nodes.add(node)
        position = junction.get("position")
        if not isinstance(position, dict) or any(not streets.finite_number(position.get(key)) for key in ("x", "z")):
            raise ValueError("junction requires finite x/z")
        for reading in junction["readings"]:
            roads = [entity(row.get("road")) for row in reading["approaches"]]
            if len(roads) != len(set(roads)):
                raise ValueError("duplicate approach road")
    return data


def identity(data):
    sample = data["samples"][-1]
    return {"save_id": data["save_id"], "synthetic": data["synthetic"], "revision": data.get("revision"),
            "run_id": sample["run_id"], "frame_index": sample["frame_index"], "network": sample["network"],
            "game_datetime": sample.get("game_datetime"),
            "load_generation": sample.get("load_generation", data.get("load_generation")),
            "session_guid": sample.get("session_guid", data.get("session_guid")), "basis": data["basis"],
            **({NATIVE_SCENE: sample[NATIVE_SCENE]} if NATIVE_SCENE in sample else {})}


def same_scene(a, b):
    if type(a.get("load_generation")) is not int or a["load_generation"] < 1 or not a.get("session_guid"):
        return False
    if any(a.get(key) != b.get(key) or type(a.get(key)) is not type(b.get(key)) for key in SCENE_KEYS):
        return False
    if NATIVE_SCENE in a or NATIVE_SCENE in b:
        native = a.get(NATIVE_SCENE)
        return isinstance(native, str) and bool(native.strip()) and native == b.get(NATIVE_SCENE)
    return True


def measure(row, basis):
    queue = row["queue_m"] if basis == "approach" else None
    length = row["length_m"]
    inbound = row.get("inbound_flow_by_period") if basis == "approach" else None
    flow = row["flow_by_period"]
    return {**row, "road": entity(row["road"]), "queue_m": queue,
            "reported_queue_m": row["queue_m"], "inbound_flow_by_period": inbound,
            "inbound_index": round(review.display_index(inbound), 2) if inbound else None,
            "display_index": round(review.display_index(flow), 2) if flow else None,
            "queue_ratio": queue / length if queue is not None and length > 0 else None}


def diagnose(reading, rows, samples, basis):
    judgement = review.evaluate_junction(reading, samples, basis)
    measured = rows
    spillback = [row["road"] for row in measured
                 if row["queue_ratio"] is not None and row["queue_ratio"] >= review.QUEUE_RATIO]
    unknown = [row["road"] for row in measured if row["queue_ratio"] is None]
    tight = [row["road"] for row in measured if row["volume"] >= review.MIN_VOLUME
             and row["inbound_index"] is not None and row["inbound_index"] < review.MIN_INBOUND_INDEX]
    latest = reading[-1]
    rank = (4 if latest["deadlock"] else 3 if latest["jam_icon"] else 2 if spillback else 1 if tight else 0)
    actions = []
    if latest["deadlock"]:
        actions.append({"code": "TRACE_DEADLOCK_FIRST", "roads": []})
    if latest["jam_icon"]:
        actions.append({"code": "LOCATE_JAM_ON_RECEIVING_PATH", "roads": []})
    if spillback:
        actions.append({"code": "CLEAR_DOWNSTREAM_SPILLBACK_BEFORE_ADDING_GREEN", "roads": spillback})
    if tight and rank == 1:
        actions.append({"code": "CHECK_TURN_LOAD_AND_LANE_BALANCE", "roads": tight})
    if unknown:
        actions.append({"code": "QUEUE_UNOBSERVED", "roads": unknown})
    return {"rank": rank, "actions": actions, "status": ("OBSERVED_PROBLEM" if rank else
            "PARTIAL_OBSERVATION" if unknown or any(row["inbound_index"] is None for row in measured) else
            "NO_OBSERVED_PROBLEM"), "deadlock": latest["deadlock"], "jam_icon": latest["jam_icon"],
            "spillback_roads": spillback, "unknown_queue_roads": unknown, "low_inbound_roads": tight,
            "observed_worst_index": judgement["index"], "history_violations": judgement["violations"],
            "history_warnings": judgement["warnings"]}


def is_positive(value):
    return streets.finite_number(value) and value > 0


def lanes_and_conflicts(approaches, movements, keys):
    rows = []
    for leg, row in approaches.items():
        for ordinal, use in enumerate(row["incoming"], 1):
            inbound = (leg, ordinal, use)
            services = [key for key, ref in keys.items() if ref[0] == "vehicle" and ref[1] == inbound]
            rates = [movements[key].get("demand_vph") for key in services]
            known = bool(rates) and all(streets.finite_number(value) and value >= 0 for value in rates)
            rows.append({"road": row["road"], "approach": leg, "lane": ordinal, "use": use,
                         "movements": services, "demand_vph": sum(rates) if known else None,
                         "priority": "PROTECTED_LEFT" if services and
                         all(streets.turn_direction(keys[key], approaches) == "left" for key in services) else
                         "SHARED_PHASE_CONTROL" if len(services) > 1 else
                         "SERVE_IN_ASSIGNED_PHASE" if services else "UNOBSERVED"})
    conflicts = {}
    for a, b in combinations(movements, 2):
        reason = streets.conflict_kind(movements[a], movements[b], keys[a], keys[b])
        if reason:
            conflicts[frozenset((a, b))] = reason
    return rows, conflicts


def phase_class(movement, ref, approaches):
    turn = streets.turn_direction(ref, approaches)
    if turn == "crosswalk":
        return "PEDESTRIAN"
    if turn == "left" or movement.get("protected") is True:
        return "PROTECTED_LEFT" if turn == "left" else "PROTECTED_OTHER"
    return "VEHICLE"


def phase_groups(movements, keys, approaches, conflicts):
    def demand(key):
        value = movements[key].get("demand_vph")
        return value if streets.finite_number(value) and value >= 0 else 0

    order = {"VEHICLE": 0, "PROTECTED_LEFT": 1, "PROTECTED_OTHER": 2, "PEDESTRIAN": 3}
    labels = {key: phase_class(row, keys[key], approaches) for key, row in movements.items()}
    groups = []
    for key in sorted(movements, key=lambda key: (order[labels[key]], -demand(key), key)):
        group = next((item for item in groups if item["class"] == labels[key]
                      and not any(frozenset((key, other)) in conflicts for other in item["serves"])), None)
        if group is None:
            group = {"id": f"P{len(groups) + 1}", "class": labels[key], "serves": []}
            groups.append(group)
        group["serves"].append(key)
    return groups


def phase_constraints(group, movements, keys):
    lane_groups = {}
    for key in group["serves"]:
        if keys[key][0] == "vehicle":
            lane_groups.setdefault(keys[key][1], []).append(movements[key])
    load_by_lane = {}
    for lane, rows in lane_groups.items():
        rates = {row["saturation_vph"] for row in rows}
        if len(rates) != 1:
            raise ValueError(f"conflicting saturation rates for simultaneous shared lane {lane}")
        load_by_lane[lane] = sum(row["demand_vph"] for row in rows) / rates.pop()
    rows = [movements[key] for key in group["serves"]]
    return {**group, "critical_ratio": max(load_by_lane.values(), default=0),
            "clearance_s": max(math.ceil(row["clearance_s"]) for row in rows),
            "minimum_green_s": max(math.ceil(row["min_green_s"]) for row in rows),
            "startup_lost_s": max(math.ceil(row.get("startup_lost_s", 0)) for row in rows),
            "lane_loads": [{"approach": lane[0], "lane": lane[1], "demand_over_saturation": round(value, 4)}
                           for lane, value in load_by_lane.items()]}


def proposed_schedule(groups, cycle):
    minimum = sum(row["minimum_green_s"] + row["clearance_s"] for row in groups)
    if minimum > cycle:
        return None
    greens = [row["minimum_green_s"] for row in groups]
    # Integer-second minimax allocation. The currently most saturated lane group gets
    # the next second. Cycling ties by shortest green keeps unused time deterministic.
    for _ in range(cycle - minimum):
        best = max(range(len(groups)), key=lambda i: (
            groups[i]["critical_ratio"] / (greens[i] - groups[i]["startup_lost_s"]), -greens[i]))
        greens[best] += 1
    pos = 0
    phases = []
    for row, green in zip(groups, greens):
        effective = green - row["startup_lost_s"]
        phases.append({**row, "start_s": pos, "green_s": green, "effective_green_s": effective,
                       "max_modelled_vc": round(row["critical_ratio"] * cycle / effective, 5)})
        pos += green + row["clearance_s"]
    return {"cycle_s": cycle, "max_modelled_vc": max(row["max_modelled_vc"] for row in phases), "phases": phases}


def timing_for(movements, groups, keys, fixed_cycle):
    missing = []
    for key, row in movements.items():
        fields = ["min_green_s", "clearance_s"]
        if keys[key][0] == "crosswalk" and "startup_lost_s" in row:
            fields.append("startup_lost_s")
        if keys[key][0] == "vehicle":
            fields.append("saturation_vph")
            if not streets.finite_number(row.get("startup_lost_s")) or row["startup_lost_s"] < 0:
                missing.append(f"{key}.startup_lost_s")
            if not streets.finite_number(row.get("demand_vph")) or row["demand_vph"] < 0:
                missing.append(f"{key}.demand_vph")
        missing.extend(f"{key}.{field}" for field in fields if not is_positive(row.get(field)))
        if is_positive(row.get("startup_lost_s")) and is_positive(row.get("min_green_s")) \
                and math.ceil(row["startup_lost_s"]) >= math.ceil(row["min_green_s"]):
            raise ValueError(f"startup loss consumes the minimum green for {key}")
    if missing:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": missing}, groups
    options = (fixed_cycle,) if fixed_cycle is not None else CYCLES
    constraints = [phase_constraints(group, movements, keys) for group in groups]
    choices = [row for cycle in options if (row := proposed_schedule(constraints, cycle))]
    if not choices:
        return {"status": "NO_FEASIBLE_CYCLE", "cycles_s": list(options)}, groups
    # Prefer the shortest cycle that can serve modelled demand, or return the least
    # oversaturated model rather than treating an over-capacity schedule as feasible.
    best = min(choices, key=lambda row: (row["max_modelled_vc"] > 1,
               row["max_modelled_vc"] if row["max_modelled_vc"] > 1 else row["cycle_s"], row["cycle_s"]))
    phases = best.pop("phases")
    return {"status": "MODELLED" if best["max_modelled_vc"] <= 1 else "MODELLED_OVERSATURATION",
            **best, "clearance_total_s": sum(row["clearance_s"] for row in phases),
            "method": "saturation_vph × effective_green_s / cycle_s"}, phases


def plan_junction(design, result, scope):
    first = {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["same-scene versioned lane paths and movements"]}
    if design is None:
        return first, []
    candidate = {**design, "node": entity(design.get("node"))}
    exact = {"node": result["node"], "network_revision": scope["network"], "observed_frame": scope["frame_index"]}
    if (not same_scene(scope, candidate) or any(candidate.get(k) != v for k, v in exact.items())
            or candidate.get("source") not in ("export", "manual", "demo")
            or not isinstance(candidate.get("source_ref"), str) or not candidate["source_ref"].strip()
            or (candidate["source"] == "demo" and scope["synthetic"] is not True)
            or candidate.get("scope_complete") is not True):
        return {"status": "TOPOLOGY_CHANGED_OR_UNBOUND", "missing": ["source, frame, load or complete local scope"]}, []
    approaches = streets.approach_rows(candidate)
    if {row["road"] for row in approaches.values()} != {row["road"] for row in result["approaches"]}:
        return {"status": "TOPOLOGY_CHANGED_OR_UNBOUND", "missing": ["exact versioned approach road set"]}, []
    # Reuse the existing design and geometry checks; regenerate the actual phase list.
    native = candidate.get("native")
    if native is not None and candidate.get("at") != [result["position"]["x"], result["position"]["z"]]:
        raise ValueError("native draft at must identify the same observed junction")
    existing = streets.design_report({"junction": {**candidate, "phases": []}}, None)
    result["user_native_reference"] = existing["native_plan_fragment"]["junctions"]
    result["design_roads"] = {key: row["road"] for key, row in approaches.items()}
    movements = streets.indexed(streets.row_list(candidate, "movements"), "movement id")
    keys = {key: streets.movement_key(row, approaches) for key, row in movements.items()}
    if not movements or candidate.get("crosswalk_inventory_complete") is not True:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["complete movement and crosswalk inventory"]}, []
    if any(streets.turn_direction(ref, approaches) == "reverse_or_acute" for ref in keys.values()):
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["resolved acute or reverse movement design"]}, []
    observed = result["diagnosis"]
    rows, conflicts = lanes_and_conflicts(approaches, movements, keys)
    result.update(lanes=rows, movements=[{**row, "turn": streets.turn_direction(keys[key], approaches)}
                                        for key, row in movements.items()],
                  conflicts=[{"movements": sorted(pair), "reason": reason}
                             for pair, reason in conflicts.items()])
    if any(row.get("path") is None for row in movements.values()):
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["complete lane and pedestrian geometry"]}, []
    if observed["deadlock"] or observed["jam_icon"] or observed["spillback_roads"]:
        return {"status": "DOWNSTREAM_OR_JUNCTION_BLOCKED", "missing": ["clear receiving paths before adding green"]}, []
    groups = phase_groups(movements, keys, approaches, conflicts)
    cycle = candidate.get("cycle_s")
    if cycle is not None and (type(cycle) is not int or not 20 <= cycle <= 240):
        raise ValueError("cycle_s must be an integer from 20 to 240")
    return timing_for(movements, groups, keys, cycle)


def game_period(value):
    match = TIME_RE.search(value) if isinstance(value, str) else None
    return int(match[1]) // 6 if match and 0 <= int(match[1]) <= 23 else None


def compare(before, after, b_scope, a_scope, *, observed_controls=False):
    if not a_scope:
        return {"status": "POST_OBSERVATION_PENDING"}
    if after is None:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["same junction in post observation"]}
    period = game_period(b_scope["game_datetime"])
    if (not same_scene(b_scope, a_scope) or a_scope["frame_index"] <= b_scope["frame_index"]
            or a_scope["network"] != b_scope["network"] or before["node"] != after["node"]
            or b_scope["basis"] != "approach" or a_scope["basis"] != "approach"
            or period is None or period != game_period(a_scope["game_datetime"])):
        return {"status": "NOT_COMPARABLE", "missing": ["later frame, same scene/network/basis and 6-hour period"]}
    rows_before = {row["road"]: row for row in before["approaches"]}
    rows_after = {row["road"]: row for row in after["approaches"]}
    if rows_before.keys() != rows_after.keys():
        return {"status": "NOT_COMPARABLE", "missing": ["same versioned approaches"]}
    deltas = []
    for road, start in rows_before.items():
        end = rows_after[road]
        for row in (start, end):
            if row["queue_m"] is None or row["inbound_flow_by_period"] is None:
                return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": [f"{road} queue or inbound index"]}
        deltas.append({"road": road, "volume_before": start["volume"], "volume_after": end["volume"],
                       "queue_before_m": start["queue_m"], "queue_after_m": end["queue_m"],
                       "queue_delta_m": round(end["queue_m"] - start["queue_m"], 3),
                       "inbound_index_delta": round(end["inbound_flow_by_period"][period] -
                                                    start["inbound_flow_by_period"][period], 3)})
    start, end = before["diagnosis"], after["diagnosis"]
    hazards = ("deadlock", "jam_icon", "spillback_roads")
    worsen = any(item["queue_delta_m"] > 0 or item["inbound_index_delta"] < 0 for item in deltas)
    improve = any(item["queue_delta_m"] < 0 or item["inbound_index_delta"] > 0 for item in deltas)
    if any(end[key] for key in hazards) or worsen:
        status = "NO_VERIFIED_IMPROVEMENT"
    elif improve and any(item["volume_after"] < item["volume_before"] for item in deltas):
        status = "DEMAND_CHANGED"
    elif improve:
        status = "OBSERVED_IMPROVEMENT_AFTER_MATCHED_CONTROL" if observed_controls else "OBSERVED_CHANGE_UNATTRIBUTED"
    else:
        status = "NO_OBSERVED_IMPROVEMENT"
    return {"status": status, "period_index": period, "before_frame": b_scope["frame_index"],
            "after_frame": a_scope["frame_index"], "approaches": deltas,
            "hazards_before": {key: start[key] for key in hazards}, "hazards_after": {key: end[key] for key in hazards}}


def observations(data):
    return {item["intersection_id"]: {"id": item["intersection_id"], "junction_id": item["intersection_id"],
            "node": entity(item["node"]), "position": item["position"],
            "traffic_lights": item.get("traffic_lights"), "roundabout": item.get("roundabout"),
            "approaches": (rows := [measure(row, data["basis"]) for row in item["readings"][-1]["approaches"]]),
            "diagnosis": diagnose(item["readings"], rows, data["samples"], data["basis"])}
            for item in data["junctions"]}


def progression(corridor, results):
    name = streets.token(corridor.get("id"), "corridor id")
    stops = streets.row_list(corridor, "stops")
    missing = lambda reason: {"id": name, "status": "UNOBSERVABLE_MANUAL_CHECK", "missing": [reason],
                              "cycle_s": None, "bandwidth_s": None, "stops": []}
    names = [streets.token(stop.get("junction_id"), "junction_id") for stop in stops]
    if len(stops) < 2 or len(set(names)) != len(names):
        raise ValueError(f"{name} needs at least two distinct junctions")
    cycles = set()
    entries = []
    elapsed = 0.0
    previous_road = None
    for i, stop in enumerate(stops):
        junction = results.get(stop["junction_id"], {})
        movement = next((row for row in junction.get("movements", []) if row["id"] == stop.get("movement")), None)
        if not movement or movement["turn"] != "straight":
            return missing("measured straight movement at each junction")
        approach_roads = {row["approach"]: row["road"] for row in junction["lanes"]}
        if i:
            travel = stop.get("travel_s")
            if (not is_positive(travel) or not stop.get("travel_source_ref") or stop.get("road_from_previous") !=
                    previous_road or approach_roads.get(movement["from"]["approach"]) != previous_road):
                return missing("measured travel time and same directed inter-junction road")
            elapsed += travel
        previous_road = approach_roads.get(movement["to"]["approach"])
        # The outgoing leg can be one-way and therefore have no row in incoming lane output.
        previous_road = previous_road or junction["design_roads"].get(movement["to"]["approach"])
        timing = junction["timing"]
        if timing["status"] != "MODELLED":
            return missing("feasible timing at each junction")
        cycles.add(timing["cycle_s"])
        phase = next(row for row in junction["phases"] if movement["id"] in row["serves"])
        start = phase["start_s"] + phase["startup_lost_s"]
        entries.append({**stop, "cumulative_travel_s": round(elapsed, 3),
                        "local_green_start_s": start, "green_s": phase["effective_green_s"]})
    if len(cycles) != 1:
        return missing("common cycle_s across the corridor")
    cycle = cycles.pop()
    reference = entries[0]["local_green_start_s"]
    for entry in entries:
        entry["offset_s"] = round((reference + entry["cumulative_travel_s"] - entry["local_green_start_s"]) % cycle, 3)
    return {"id": name, "status": "MODELLED_ONE_DIRECTION", "cycle_s": cycle,
            "bandwidth_s": min(row["green_s"] for row in entries), "stops": entries}


def coordinated_timings(corridors, designs, results, scope):
    groups = []
    for corridor in corridors:
        initial = progression(corridor, results)
        if (initial["status"] != "MODELLED_ONE_DIRECTION"
                and initial.get("missing") != ["common cycle_s across the corridor"]):
            continue
        adjacent = {stop["junction_id"] for stop in streets.row_list(corridor, "stops")
                    if stop.get("junction_id") in results}
        if len(adjacent) < 2:
            continue
        overlapping = [group for group in groups if group & adjacent]
        groups = [group for group in groups if group not in overlapping]
        groups.append(adjacent.union(*overlapping))
    for group in groups:
        if any(results[name]["status"] not in ("MODELLED", "MODELLED_OVERSATURATION") for name in group):
            continue
        fixed = {designs[name]["cycle_s"] for name in group if designs[name].get("cycle_s") is not None}
        if len(fixed) > 1:
            continue
        for cycle in tuple(fixed) if fixed else CYCLES:
            schedules = {name: plan_junction({**designs[name], "cycle_s": cycle}, results[name], scope)
                         for name in sorted(group)}
            if all(timing["status"] == "MODELLED" for timing, _ in schedules.values()):
                for name, (timing, phases) in schedules.items():
                    results[name].update(timing=timing, phases=phases, status=timing["status"])
                break


def align_shared_offsets(corridors):
    edges = defaultdict(list)
    for corridor in corridors:
        if corridor["status"] != "MODELLED_ONE_DIRECTION":
            continue
        cycle = corridor["cycle_s"]
        for left, right in zip(corridor["stops"], corridor["stops"][1:]):
            a, b = (cycle, left["junction_id"]), (cycle, right["junction_id"])
            delta = right["offset_s"] - left["offset_s"]
            edges[a].append((b, delta))
            edges[b].append((a, -delta))
    offsets = {}
    inconsistent = set()
    for anchor in edges:
        if anchor in offsets:
            continue
        cycle = anchor[0]
        offsets[anchor] = 0
        todo = [anchor]
        component = {anchor}
        conflict = False
        while todo:
            start = todo.pop()
            for other, delta in edges[start]:
                expected = (offsets[start] + delta) % cycle
                if other in offsets:
                    residual = (offsets[other] - expected + cycle / 2) % cycle - cycle / 2
                    conflict |= abs(residual) > 0.002
                else:
                    offsets[other] = expected
                    component.add(other)
                    todo.append(other)
        if conflict:
            inconsistent.update(component)
    for corridor in corridors:
        if corridor["status"] != "MODELLED_ONE_DIRECTION":
            continue
        ids = [(corridor["cycle_s"], stop["junction_id"]) for stop in corridor["stops"]]
        if any(key in inconsistent for key in ids):
            corridor.update(status="INCOMPATIBLE_SHARED_OFFSETS", bandwidth_s=None,
                            missing=["corridors request inconsistent relative offsets"])
            for stop in corridor["stops"]:
                stop["offset_s"] = None
        else:
            for stop, key in zip(corridor["stops"], ids):
                stop["offset_s"] = round(offsets[key], 3)


def verify_controls(design, result, readback, before, scope):
    if readback is None or design is None:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["normalised post-control readback"]}
    if (not same_scene(before, scope) or scope["frame_index"] <= before["frame_index"]
            or not same_scene(scope, readback) or readback.get("node") != result["node"]
            or readback.get("network_revision") != scope["network"]
            or readback.get("observed_frame") != scope["frame_index"]
            or result["timing"]["status"] not in ("MODELLED", "MODELLED_OVERSATURATION")):
        return {"status": "TOPOLOGY_CHANGED_OR_UNBOUND"}
    planned = {**design, "phases": result["phases"], "mods": ["TLE"], "node": result["node"], "native": None}
    return streets.design_report({"junction": planned}, readback)["junction_design"]["readback"]


def optimize(before, design=None, after=None, post_design=None):
    before = qualified_review(before)
    after = qualified_review(after) if after is not None else None
    scope = identity(before)
    results = observations(before)
    designs = streets.indexed(streets.row_list(design or {}, "intersections"), "junction design id")
    evidence = streets.indexed(streets.row_list(design or {}, "input_evidence"), "junction evidence id")
    control_readbacks = streets.indexed(streets.row_list(post_design or {}, "intersections"), "readback junction id")
    corridor_designs = streets.indexed(streets.row_list(design or {}, "corridors"), "corridor id")
    if (designs.keys() | control_readbacks.keys() | evidence.keys()) - results.keys():
        raise ValueError("design references junctions outside the review")
    after_rows = observations(after) if after is not None else {}
    after_scope = identity(after) if after is not None else {}
    for name, result in results.items():
        result.update(lanes=[], movements=[], conflicts=[], phases=[], design_roads={}, user_native_reference=[])
        if name in evidence:
            if entity(evidence[name].get("node")) != result["node"]:
                raise ValueError(f"{name} diagnostic evidence references a different node")
            result["input_evidence"] = evidence[name]
        result["timing"], result["phases"] = plan_junction(designs.get(name), result, scope)
        result["status"] = result["timing"]["status"]
    coordinated_timings(corridor_designs.values(), designs, results, scope)
    for name, result in results.items():
        matched = verify_controls(designs.get(name), result, control_readbacks.get(name), scope, after_scope)
        result["verification"] = {**compare(result, after_rows.get(name), scope, after_scope,
            observed_controls=matched["status"] == "DESIGN_MATCH"), "control_readback": matched}
    corridors = [progression(item, results) for item in corridor_designs.values()]
    align_shared_offsets(corridors)
    summary = {"junctions": len(results), "observed_problems": sum(
        row["diagnosis"]["status"] == "OBSERVED_PROBLEM" for row in results.values()),
        "modelled_timing": sum(row["status"] == "MODELLED" for row in results.values()),
        "modelled_corridors": sum(row["status"] == "MODELLED_ONE_DIRECTION" for row in corridors),
        "observed_improvement_after_matched_control": sum(
            row["verification"]["status"] == "OBSERVED_IMPROVEMENT_AFTER_MATCHED_CONTROL" for row in results.values())}
    recommendations = [{"junction_id": row["id"], "node": row["node"], "kind": "MODELLED_LANE_AND_SIGNAL_DESIGN"}
                       for row in results.values()
                       if row["status"] == "MODELLED" and not row["diagnosis"]["unknown_queue_roads"]]
    references = [item for row in results.values() for item in row["user_native_reference"]]
    return {"schema_version": 1, "kind": "traffic_optimization", "status": "REVIEW_REQUIRED",
            "identity": scope, "summary": summary,
            "intersections": sorted(results.values(), key=lambda row: (-row["diagnosis"]["rank"], row["id"])),
            "corridors": corridors, "dispatch": {"review_required": True, "applied": False,
              "recommendations": recommendations,
              "native_plan_fragment": None,
              "user_native_reference": {"junctions": references} if references else None,
              "path": "independent planning review and existing approved executor"}}


def demo_inputs():
    review_nodes = []
    design_nodes = []
    sample = {"run_id": "traffic-demo", "network": "demo-network", "frame_index": 262144,
              "sampled_at": "2026-12-28T12:00:00+00:00", "game_datetime": "2032-01-07 12:00"}
    scope = {"save_id": "demo", "synthetic": True, "load_generation": 1, "session_guid": "demo-scene"}
    for number, name in enumerate(("J-A", "J-B", "J-C")):
        item = streets.demo_design()["junction"]
        mapping = {name: str(10 + i * 2 + number * 10) + ":1" for i, name in enumerate(("N", "E", "S", "W"))}
        if number:
            mapping["W"] = "12:1"
        for leg in item["approaches"]:
            leg["road"] = mapping[leg["id"]]
        for i, movement in enumerate(item["movements"]):
            movement.update(min_green_s=11 if movement["kind"] == "crosswalk" else 8, clearance_s=4)
            if movement["kind"] == "vehicle":
                movement.update(saturation_vph=1650, demand_vph=[320, 280, 320, 220, 110][i], startup_lost_s=2)
        position = {"x": 300 * number, "y": 0, "z": 0}
        node = f"{1 + number}:1"
        blocked = name == "J-C"
        design_nodes.append({**item, **scope, "id": name, "node": node, "observed_frame": sample["frame_index"],
                             "scope_complete": True, "crosswalk_inventory_complete": True, "source": "demo",
                             "source_ref": "deterministic example", "cycle_s": 80})
        review_nodes.append({"intersection_id": name, "node": node, "position": position, "traffic_lights": True,
                             "roundabout": False, "readings": [{"sample": 0, "jam_icon": blocked, "deadlock": False,
                             "node_flow_by_period": [65, 61, 60, 67], "approaches": [
                                 {"road": leg["road"], "length_m": 95, "volume": 45 + 5 * i,
                                  "prefab": "Medium Road", "side": leg["id"],
                                  "queue_m": 88 if blocked and i == 1 else 3 + 6 * i,
                                  "flow_by_period": [73, 61, 57 + i, 65],
                                  "inbound_flow_by_period": [63, 51, 47 + i, 55]}
                                 for i, leg in enumerate(item["approaches"])]}]})
    before = {"schema_version": 1, "kind": review.KIND, **scope, "basis": "approach", "samples": [sample],
              "junctions": review_nodes, "required_intersection_ids": ["J-A", "J-B", "J-C"],
              "pass_through_intersection_ids": [], "open_ends": []}
    corridor = {"id": "eastbound-demo", "stops": [
        {"junction_id": "J-A", "movement": "WE"},
        {"junction_id": "J-B", "movement": "WE", "road_from_previous": "12:1",
         "travel_s": 22.5, "travel_source_ref": "deterministic example"}]}
    return before, {"intersections": design_nodes, "corridors": [corridor]}


def demo():
    return optimize(*demo_inputs())


def publish(result, out):
    if out and out != "-":
        target = Path(out)
        staging = target.with_name(target.name + ".tmp")
        dump_json(result, str(staging))
        staging.replace(target)
    else:
        dump_json(result, out)


def file_stamps(files):
    def stamp(path):
        if path:
            try:
                stat = Path(path).stat()
            except FileNotFoundError:
                return None
            return stat.st_mtime_ns, stat.st_size
        return None
    return tuple(stamp(path) for path in files)


def watch(files, out, interval):
    previous = None
    reported_error = None
    while True:
        try:
            stamp = file_stamps(files)
            if stamp != previous and stamp[0] is not None:
                fetched = [load_json(path) if metadata is not None else None
                           for path, metadata in zip(files, stamp)]
                # Do not combine files from a refresh that happened while reading this set.
                if file_stamps(files) != stamp:
                    continue
                if fetched[2] is None:
                    fetched[3] = None
                publish(optimize(*fetched), out)
                previous = stamp
                reported_error = None
        except (ValueError, OSError) as exc:
            if str(exc) != reported_error:
                print(f"traffic_optimize watch: {exc}", file=sys.stderr)
                reported_error = str(exc)
        time.sleep(interval)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--review")
    parser.add_argument("--design")
    parser.add_argument("--after")
    parser.add_argument("--after-design")
    parser.add_argument("--out")
    parser.add_argument("--watch", action="store_true", help="refresh when saved inputs change")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args(argv)
    if args.demo and (args.design or args.after or args.after_design or args.watch):
        parser.error("designs, post-observations and watch require --review")
    if args.after_design and not args.after:
        parser.error("--after-design requires --after")
    files = (args.review, args.design, args.after, args.after_design)
    if args.watch and (not is_positive(args.interval) or not args.out or
                       "-" in (*files, args.out)):
        parser.error("--watch requires real input/output files and a positive interval")
    if args.out and args.out != "-" and any(path and path != "-" and
            Path(path).resolve() == Path(args.out).resolve() for path in files):
        parser.error("--out cannot replace an input")
    try:
        if args.watch:
            watch(files, args.out, args.interval)
        else:
            result = demo() if args.demo else optimize(*(load_json(path) if path else None for path in files))
            publish(result, args.out)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as exc:
        parser.exit(2, f"traffic_optimize: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
