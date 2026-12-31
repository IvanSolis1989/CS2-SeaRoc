#!/usr/bin/env python3
"""Convert saved read-only traffic responses into inputs for traffic_optimize."""
from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import sys

from _common import dump_json, load_json
from next_feed import SCENE
import next_streets as streets
import traffic_optimize as optimizer


DIRECTIONS = ("incoming", "outgoing")
TIMING_FIELDS = ("demand_vph", "saturation_vph", "min_green_s", "startup_lost_s", "clearance_s")


def normalize_review(review):
    """Recover the native identity that the stopped preflight already records."""
    if isinstance(review, dict) and isinstance(review.get("samples"), list):
        # An explicit null in an older export carries the same evidence as an omitted token.
        samples = [({key: value for key, value in row.items() if key != "native_traffic_scene"}
                    if isinstance(row, dict) and row.get("native_traffic_scene") is None else row)
                   for row in review["samples"]]
        review = {**review, "samples": samples}
    review = optimizer.qualified_review(review)
    samples = []
    for row in review["samples"]:
        scene = row.get("scene")
        if isinstance(scene, dict):
            identity = scene.get("identity") or {}
            if scene.get("frame") != row["frame_index"]:
                raise ValueError("review native scene frame differs from its sample")
            if scene.get("city_loaded") is not True or scene.get("loading") is not False:
                raise ValueError("review scene does not identify a loaded city")
            fields = {"load_generation": identity.get("loadGeneration"),
                      "session_guid": identity.get("sessionGuid"),
                      "native_traffic_scene": identity.get("nextTrafficScene")}
            for key, value in fields.items():
                if value is None:
                    continue
                for outer in (row.get(key), review.get(key)):
                    if outer is not None and (type(outer) is not type(value) or outer != value):
                        raise ValueError(f"review {key} conflicts with its native scene")
            row = {**row, **{key: value for key, value in fields.items() if value is not None}}
        samples.append(row)
    return optimizer.qualified_review({**review, "samples": samples})


def index_native(exports, kind, review_nodes):
    by_node, unbound = {}, []
    for path, item in exports:
        if isinstance(item, dict) and "schema" not in item and item.get("status") in (
                "INVALID_EVIDENCE", "EXTENSION_UNAVAILABLE", "HTTP_ERROR"):
            unbound.append({"source_ref": path, "requested_kind": kind, "status": item["status"],
                            "http_status": item.get("httpStatus"), "error": item.get("error")})
            continue
        if (not isinstance(item, dict) or type(item.get("schema")) is not int or item["schema"] != 1
                or item.get("kind") != kind):
            raise ValueError(f"{path}: expected native schema 1 {kind} response")
        node = streets.entity(item.get("node"), "native node")
        if node not in review_nodes or node in by_node:
            raise ValueError(f"{path}: extra or duplicate native {kind} node {node}")
        by_node[node] = (path, item)
    return by_node, unbound


def native_data(export, scope, kind, missing):
    if export is None:
        missing.append(f"{kind}: no saved response")
        return None, None
    path, response = export
    status = response.get("status")
    info = {"source_ref": path, "status": status, "scene": response.get("scene"),
            "frame": response.get("frame"), "load_generation": response.get("loadGeneration"),
            "session_guid": response.get("sessionGuid")}
    if (not all(isinstance(info[key], str) and info[key].strip() for key in ("scene", "session_guid"))
            or type(info["frame"]) is not int or type(info["load_generation"]) is not int
            or any(info[key] != scope[key] for key in ("frame", "load_generation", "session_guid"))):
        missing.append(f"{kind}: response is outside the review's frame or native load")
        return None, info
    if not scope.get("native_traffic_scene"):
        missing.append(f"{kind}: review lacks a native bridge scene token")
        return None, info
    if info["scene"] != scope["native_traffic_scene"] or not SCENE.fullmatch(info["scene"]):
        missing.append(f"{kind}: response is from a different or invalid native bridge scene")
        return None, info
    data = response.get("data")
    if status != "OK" or not isinstance(data, dict):
        missing.append(f"{kind}: {status or 'status missing'}")
        return None, info
    if data.get("node", response["node"]) != response["node"]:
        missing.append(f"{kind}: payload node differs from the requested versioned node")
        return None, info
    return data, info


def lane_key(row):
    edge, index = row.get("edge"), row.get("lane")
    if type(index) is not int or not 0 <= index <= 255:
        raise ValueError("invalid native lane index")
    return streets.entity(edge, "native lane road"), index


def approaches_for(junction, data, missing):
    latest = junction["readings"][-1]["approaches"]
    roads = {optimizer.entity(row["road"]): row for row in latest}
    native_approaches = {}
    for row in streets.row_list(data, "approaches"):
        edge = streets.entity(row.get("edge"), "native approach road")
        if edge in native_approaches or edge not in roads:
            raise ValueError("native approach bearings do not bind to the review road set")
        native_approaches[edge] = row.get("bearing")
    by_road = defaultdict(list)
    keys, entities = set(), set()
    for lane in streets.row_list(data, "lanes"):
        key = lane_key(lane)
        entity = streets.entity(lane.get("laneEntity"), "native lane entity")
        if (key in keys or entity in entities or any(type(lane.get(key)) is not bool for key in DIRECTIONS)
                or not any(lane[key] for key in DIRECTIONS)):
            raise ValueError("duplicate native lane or unresolved direction")
        keys.add(key)
        entities.add(entity)
        by_road[key[0]].append(lane)
    if set(roads) != set(by_road):
        missing.append("lanes: exact set of versioned approach roads differs")
        return [], {}
    if len(roads) < 3:
        missing.append("geometry: optimization requires three distinct approaches")
        return [], {}
    approaches, refs = [], {}
    for road, observed in roads.items():
        bearing = observed.get("bearing_degrees", native_approaches.get(road))
        if not streets.finite_number(bearing) or not 0 <= bearing < 360:
            missing.append(f"{road}: near-node approach bearing")
            bearing = None
        approach = {"id": road, "road": road, "bearing": bearing, "lane_map": []}
        for direction in DIRECTIONS:
            approach[direction] = []
            order_key = "lateralOrderIncoming" if direction == "incoming" else "lateralOrderOutgoing"
            directional = [(lane.get(order_key), lane) for lane in by_road[road] if lane[direction]]
            indices = [index for index, _ in directional]
            if (any(type(index) is not int for index in indices)
                    or sorted(indices) != list(range(1, len(indices) + 1))
                    or any(not isinstance(lane.get("lateralOrderBasis"), str)
                           or not lane["lateralOrderBasis"].strip() for _, lane in directional)):
                missing.append(f"{road}: verified lateral order for {direction} lanes")
                continue
            for order, lane in sorted(directional, key=lambda item: item[0]):
                use = lane.get("use")
                if use not in streets.DRIVING_USES:
                    missing.append(f"{lane['laneEntity']}: native lane use")
                approach[direction].append(use)
                ref = {"approach": road, "lane": order, "use": use}
                refs[(direction, lane_key(lane))] = ref
                approach["lane_map"].append({"direction": direction, "native_index": lane["lane"],
                                             "entity": lane["laneEntity"], "design_lane": ref["lane"],
                                             "lateral_order_basis": lane["lateralOrderBasis"]})
        approaches.append(approach)
    bearings = [row["bearing"] for row in approaches if streets.finite_number(row["bearing"])]
    if len(bearings) != len(set(bearings)):
        missing.append("geometry: two approach tangents have identical bearings")
    return approaches, refs


def geometry(path):
    return (isinstance(path, list) and len(path) >= 2
            and all(isinstance(point, list) and len(point) == 2
                    and all(streets.finite_number(value) for value in point) for point in path)
            and all(a != b for a, b in zip(path, path[1:])))


def movement_rows(data, refs, missing):
    movements, pairs, ids = [], set(), set()
    for row in streets.row_list(data, "connections"):
        native_entity = streets.entity(row.get("laneEntity"), "native connection lane")
        sides = [row.get(key) for key in ("from", "to")]
        if any(type(row.get(key)) is not bool for key in ("forbidden", "unsafeConnection")):
            raise ValueError("connection permission flags are missing")
        if any(not isinstance(side, dict) for side in sides):
            raise ValueError("connection has an invalid lane reference")
        pair = tuple(lane_key(side) for side in sides)
        if native_entity in ids or pair in pairs:
            raise ValueError("duplicate native connection entity or directional pair")
        ids.add(native_entity)
        pairs.add(pair)
        if not refs:
            continue
        incoming = refs.get(("incoming", pair[0]))
        outgoing = refs.get(("outgoing", pair[1]))
        if incoming is None or outgoing is None:
            raise ValueError("connection does not bind to a directional native lane")
        if row["forbidden"]:
            continue
        if row["unsafeConnection"] or pair[0][0] == pair[1][0]:
            missing.append(f"{native_entity}: unsafe or U-turn connection requires separate design")
            continue
        if row.get("turn") not in ("left", "right", "straight"):
            missing.append(f"{native_entity}: unresolved native turn")
            continue
        path = row.get("path")
        if not geometry(path):
            missing.append(f"{native_entity}: native connector geometry")
            path = None
        movements.append({"id": native_entity, "kind": "vehicle", "from": incoming, "to": outgoing,
                          "path": path, "native_turn": row["turn"]})
    return movements


def crosswalks_for(data, approaches, missing):
    roads = {row["road"] for row in approaches}
    if data.get("crosswalkInventoryComplete") is not True:
        reason = data.get("crosswalkReason")
        missing.append("pedestrians: complete native crosswalk inventory" +
                       (f" ({reason})" if isinstance(reason, str) and reason else ""))
    movements, seen = [], set()
    for row in streets.row_list(data, "crosswalks"):
        entity = streets.entity(row.get("laneEntity"), "crosswalk lane")
        edge = row.get("edge")
        if edge not in roads or not geometry(row.get("path")):
            missing.append(f"{entity}: crosswalk approach binding or native geometry")
            continue
        if edge in seen:
            missing.append(f"{edge}: multiple native crossings on one approach need distinct phase movement identities")
            continue
        if row.get("unsafeCrossing") is not False:
            missing.append(f"{entity}: crossing safety unverified or marked unsafe")
            continue
        seen.add(edge)
        movements.append({"id": entity, "kind": "crosswalk", "approach": edge, "path": row["path"]})
    return movements


def model_scope(scope):
    return {"save_id": scope["save_id"], "synthetic": scope["synthetic"],
            "session_guid": scope["session_guid"], "load_generation": scope["load_generation"],
            "network_revision": scope["network"], "observed_frame": scope["frame_index"],
            "native_traffic_scene": scope["native_traffic_scene"]}


def measurement_rows(data, scope, nodes):
    if data is None:
        return {}, []
    expected = model_scope(scope)
    if (not isinstance(data, dict) or data.get("kind") != "traffic_model_measurements"
            or type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or not optimizer.same_scene(expected, data) or not SCENE.fullmatch(expected["native_traffic_scene"])
            or data.get("network_revision") != expected["network_revision"]
            or type(data.get("observed_frame")) is not int or data["observed_frame"] != expected["observed_frame"]):
        raise ValueError("measurement file does not bind to the review's city, network, frame and native scene")
    studies = streets.indexed(streets.row_list(data, "intersections"), "measurement junction")
    for key, study in studies.items():
        if study.get("node") != nodes.get(key) or not isinstance(study.get("source_ref"), str) or not study["source_ref"].strip():
            raise ValueError(f"measurement source or versioned node does not match {key}")
    return studies, streets.row_list(data, "corridors")


def add_measurements(movements, study, missing):
    rows = streets.indexed(streets.row_list(study or {}, "movements"), "measured movement")
    movements_by_id = {row["id"] for row in movements}
    if rows.keys() - movements_by_id:
        missing.append("measurements: IDs outside verified movements are unused")
    for movement in movements:
        is_vehicle = movement["kind"] == "vehicle"
        observed = rows.get(movement["id"], {})
        needed = TIMING_FIELDS if is_vehicle else ("min_green_s", "clearance_s")
        unavailable = []
        for field in needed:
            value = observed.get(field)
            if streets.finite_number(value) and value >= 0:
                movement[field] = value
            else:
                unavailable.append(field)
        if unavailable:
            missing.append(f"{movement['id']}: {', '.join(unavailable)}")
    if movements and not study:
        missing.append("timing: same-frame measurements and source reference")


def convert(review, lane_exports=(), signal_exports=(), measurements=None, review_ref="junction_review"):
    review = normalize_review(review)
    scope = {**optimizer.identity(review),
             "native_traffic_scene": review["samples"][-1].get("native_traffic_scene")}
    nodes = {row["intersection_id"]: optimizer.entity(row["node"]) for row in review["junctions"]}
    if len(set(nodes.values())) != len(nodes):
        raise ValueError("duplicate versioned junctions in review")
    lanes, unbound_lanes = index_native(lane_exports, "lanes", set(nodes.values()))
    signals, unbound_signals = index_native(signal_exports, "signals", set(nodes.values()))
    studies, corridors = measurement_rows(measurements, scope, nodes)
    native_scope = {**scope, "frame": scope["frame_index"]}
    designs, evidence = [], []
    for junction in review["junctions"]:
        name = junction["intersection_id"]
        node = nodes[name]
        missing = []
        row = {"id": name, "node": node, "review_ref": review_ref, "missing": missing}
        data, row["lanes"] = native_data(lanes.get(node), native_scope, "lanes", missing)
        signal_data, row["signals"] = native_data(signals.get(node), native_scope, "signals", missing)
        if signal_data is not None:
            row["signal_observation"] = signal_data
        row["status"] = "UNOBSERVABLE_MANUAL_CHECK"
        evidence.append(row)
        if data is None:
            continue
        try:
            if data.get("scope") != "road_car_lanes":
                raise ValueError("unrecognized native lane scope")
            before_lanes = len(missing)
            approaches, refs = approaches_for(junction, data, missing)
            row["lane_observation"] = {key: data[key] for key in ("lanes", "connections", "crosswalks",
                                       "trafficSavedConnections", "trafficSavedPriorities", "sideAccessConnections",
                                       "roadConnectionsComplete", "unresolvedRoadConnections") if key in data}
            row["lane_map"] = {item["road"]: item["lane_map"] for item in approaches}
            if not approaches or len(missing) != before_lanes:
                continue
            before_movements = len(missing)
            if data.get("roadConnectionsComplete", True) is not True:
                missing.append("movements: native road connections with unresolved ends")
            movements = movement_rows(data, refs, missing) + crosswalks_for(data, approaches, missing)
            if len(missing) != before_movements or not movements:
                if not movements:
                    missing.append("movements: no eligible native movements")
                continue
            index = streets.approach_rows({"approaches": approaches})
            if any(item.get("native_turn") != streets.turn_direction(streets.movement_key(item, index), index)
                   for item in movements if item["kind"] == "vehicle"):
                missing.append("movements: computed turn classification and native turn disagree")
                continue
            study = studies.get(name)
            add_measurements(movements, study, missing)
            design = {**model_scope(scope), "id": name, "node": node, "source": "export",
                      "source_ref": row["lanes"]["source_ref"], "scope_complete": True,
                      "crosswalk_inventory_complete": True, "approaches": approaches, "movements": movements}
            if study:
                design["measurement_source_ref"] = study["source_ref"]
                if "cycle_s" in study:
                    cycle = study["cycle_s"]
                    if type(cycle) is not int or not 20 <= cycle <= 240:
                        raise ValueError("measured cycle_s must be an integer in 20–240")
                    design["cycle_s"] = cycle
            streets.design_report({"junction": {**design, "phases": []}}, None)
        except (ValueError, TypeError) as exc:
            missing.append(f"unverified native topology: {exc}")
            continue
        designs.append(design)
        row["status"] = "BOUND_FOR_ANALYSIS"
    return review, {"schema_version": 1, "intersections": designs, "corridors": corridors,
                    "input_evidence": evidence, "unbound_inputs": [*unbound_lanes, *unbound_signals]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", required=True)
    parser.add_argument("--review-out", required=True, help="write optimizer-ready review without altering the input")
    parser.add_argument("--lanes", action="append", default=[], metavar="JSON")
    parser.add_argument("--signals", action="append", default=[], metavar="JSON")
    parser.add_argument("--measurements", metavar="JSON")
    parser.add_argument("--out", required=True, help="write optimizer-ready design and input gaps")
    args = parser.parse_args(argv)
    try:
        paths = [args.review, *args.lanes, *args.signals]
        if args.measurements:
            paths.append(args.measurements)
        outputs = {Path(args.out).resolve(), Path(args.review_out).resolve()}
        if len(outputs) != 2 or outputs & {Path(path).resolve() for path in paths}:
            raise ValueError("use separate output paths to preserve original inputs")
        review, design = convert(load_json(args.review), [(p, load_json(p)) for p in args.lanes],
                                 [(p, load_json(p)) for p in args.signals],
                                 load_json(args.measurements) if args.measurements else None, args.review)
        dump_json(review, args.review_out)
        dump_json(design, args.out)
    except (ValueError, OSError) as exc:
        print(f"traffic_inputs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
