#!/usr/bin/env python3
"""Offline preflight for a proposed native Medium Seaway. Exit 0 means a diagnostic was produced.

Candidate JSON uses save_id, run_id, synthetic, revision, and:
  port: {op, prefab, x, z, rotation, variant?}
  seaway: {prefab, layer, points: [[x,z], ...], tail: {index,version} (optional)}
  observation: {frame, load_identity} (optional, native capture clock)
Points run from the proposed water-side port endpoint to the existing seaway tail.
Legacy road graph replies produce unbound hints. To bind a graph, the saved
successful guard GET must include the full run identity and observation.start/end
using the existing capture clock fields. No game I/O.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from _common import raw_identity_values
from source_contract import compare_capture_sessions


SEAWAY = "Medium Seaway"
WATERWAY = "Waterway"
IDENTITY_KEYS = ("save_id", "run_id", "synthetic", "revision")
SIZE_LIMIT = 8 * 1024 * 1024


def issue(status, source, reason, **details):
    return {"status": status, "source": source, "reason": reason, **details}


def obj(value):
    return value if isinstance(value, dict) else {}


def number(value):
    return type(value) in (int, float) and -1e12 < value < 1e12


def xz(value):
    values = (value.get("x"), value.get("z")) if isinstance(value, dict) else value
    if isinstance(values, (tuple, list)) and len(values) == 2 and all(map(number, values)):
        return tuple(values)
    return None


def entity(value):
    index, version = obj(value).get("index"), obj(value).get("version")
    return (index, version) if all(type(part) is int and part > 0 for part in (index, version)) else None


def invalid_constant(value):
    raise ValueError(f"Invalid JSON number: {value}")


def finite_float(value):
    result = float(value)
    return result if math.isfinite(result) else invalid_constant(value)


def identity(record):
    result = {}
    for key in IDENTITY_KEYS:
        values = [value for _, value in raw_identity_values(record, key)]
        if not values:
            continue
        first = values[0]
        valid = {"revision": type(first) is int and first > 0,
                 "synthetic": type(first) is bool}.get(key, isinstance(first, str) and bool(first.strip()))
        if not valid or any(type(value) is not type(first) or value != first for value in values):
            raise ValueError(f"Invalid or conflicting {key}")
        result[key] = first
    return result


def load(path):
    with path.open("rb") as source:
        original = source.read(SIZE_LIMIT + 1)
    if len(original) > SIZE_LIMIT:
        raise ValueError(f"{path}: use a bounded evidence extract, not a full-city snapshot")
    record = json.loads(original.decode("utf-8-sig"), parse_constant=invalid_constant, parse_float=finite_float)
    if not isinstance(record, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return record, {"file": str(path), "sha256": hashlib.sha256(original).hexdigest()}


def evidence(path, route, who, *, keep_unbound=False, graph_clock=None):
    if path is None:
        return {}, route, None
    record, source = load(path)
    source["expected_route"] = route
    artifact_identity = identity(record)
    source["identity"] = artifact_identity or None
    source["binding"] = "RUN_IDENTITY_MATCH" if artifact_identity == who else "SOURCE_UNBOUND"
    if any(who[key] != value for key, value in artifact_identity.items()):
        source["binding"] = "SOURCE_MISMATCH"
    if source["binding"] == "SOURCE_MISMATCH" and not keep_unbound:
        return {}, source, "The saved artifact identifies a different save, run, or revision."
    if "authorization" not in record:
        if route == "/city/road-graph" and source["binding"] == "RUN_IDENTITY_MATCH":
            source["binding"] = "SOURCE_UNBOUND"
        return record, source, None
    authorization = obj(record.get("authorization"))
    source["route"] = authorization.get("path")
    if (record.get("executed") is not True or record.get("status") != 200
            or authorization.get("allowed") is not True or authorization.get("method") != "GET"
            or authorization.get("route") != route):
        return {}, source, "The saved guard receipt does not contain a successful GET for this route."
    body = record.get("body")
    try:
        body = json.loads(body, parse_constant=invalid_constant, parse_float=finite_float) if isinstance(body, str) else body
    except ValueError:
        return {}, source, "The saved GET body is not valid JSON."
    if not isinstance(body, dict):
        return {}, source, "The saved GET body does not contain a JSON object."
    body_identity = identity(body)
    if any(who[key] != value for key, value in body_identity.items()):
        source["binding"] = "SOURCE_MISMATCH"
        if not keep_unbound:
            return {}, source, "The saved GET body identifies a different save, run, or revision."
    if route == "/city/road-graph" and source["binding"] == "RUN_IDENTITY_MATCH":
        bind_graph_clock(record, source, graph_clock)
    return body, source, None


def capture_clock(value):
    clock = obj(value)
    session = obj(clock.get("load_identity"))
    if any(type(item) is not int or item < 0 for item in (clock.get("frame"), session.get("loadedFrameIndex"),
                                                          session.get("editsSinceCheckpoint"))):
        return None
    verified, _ = compare_capture_sessions(session, session)
    return (clock["frame"], session) if verified and clock["frame"] >= session["loadedFrameIndex"] else None


def same_clock(expected, sample):
    return (expected is not None and sample is not None and expected[0] == sample[0]
            and compare_capture_sessions(expected[1], sample[1])[0])


def bind_graph_clock(record, source, expected_clock):
    observation = obj(record.get("observation"))
    start, end = (capture_clock(observation.get(key)) for key in ("start", "end"))
    if same_clock(expected_clock, start) and same_clock(expected_clock, end) and same_clock(start, end):
        source["binding"] = "CAPTURE_MATCH"
    else:
        source["binding"] = "SOURCE_UNBOUND"
        if expected_clock and any(clock and not same_clock(expected_clock, clock) for clock in (start, end)):
            source["binding"] = "SOURCE_MISMATCH"
    source["sampling_frames"] = {"start": start[0] if start else None, "end": end[0] if end else None}


def classify_prefab(data, source, error):
    value = obj(data.get(SEAWAY))
    net = obj(value.get("network"))
    if not value:
        return issue("UNKNOWN", source, error or "No exact Medium Seaway /prefabs entry was supplied.")
    if (value.get("name"), value.get("type"), net.get("layers"), net.get("connectsTo")) != (
            SEAWAY, "WaterwayPrefab", WATERWAY, WATERWAY):
        return issue("CONFLICT", source, "Reported asset is not the exact native Waterway prefab or layer.")
    length_range, elevation = obj(net.get("segmentLength")), obj(net.get("elevationRange"))
    width, minimum, maximum = net.get("width"), length_range.get("min"), length_range.get("max")
    if (not all(map(number, (width, minimum, maximum, elevation.get("min"), elevation.get("max"))))
            or not 0 <= minimum < maximum or width <= 0):
        return issue("UNKNOWN", source, "Native width, available elevation or segment length fields are incomplete.")
    if elevation["min"] != 0 or elevation["max"] != 0:
        return issue("CONFLICT", source, "The saved asset differs from the supported water-surface elevation.")
    return issue("OBSERVED", source, "Static Waterway definition observed in the supplied file. Current prefab availability is unknown.",
                 source_binding=obj(source).get("binding", "SOURCE_UNBOUND"), definition_scope="SAVED_FILE",
                 width_m=width, min_segment_m=minimum, max_segment_m=maximum, elevation_offset_m=0,
                 saved_locked=value["locked"] if type(value.get("locked")) is bool else None, current_availability="UNKNOWN")


def shoreline_capture(variant, op, who):
    entries = variant.get("access_evidence")
    if not isinstance(entries, list):
        return None
    found = [entry for entry in map(obj, entries)
             if entry.get("route") == "/build/preview/place/shoreline" and entry.get("op_ids") == [op]
             and entry.get("diagnostic_only") is True]
    if len(found) != 1:
        return None
    entry = found[0]
    if identity(entry.get("audit_identity")) != who:
        return None
    computed = obj(obj(obj(entry.get("reply")).get("input")).get("computed"))
    return {"http_status": entry.get("http_status"), "observed_pause": entry.get("observed_pause"),
            "position": computed.get("position"), "rotation_degrees": computed.get("rotationDegrees"),
            "faces_land_toward": computed.get("facesLandToward"), "water_surface_height": computed.get("waterSurfaceHeight"),
            "projection_incomplete": entry.get("projection_incomplete")}


def port_preview(port, data, source, error, who):
    if error or identity(data) != who:
        return issue("UNKNOWN", source, error or "No matching complete plan_preview identity.")
    variants = data.get("variants")
    variant_no = port.get("variant", 0)
    if data.get("kind") != "plan_preview" or not isinstance(variants, list):
        return issue("UNKNOWN", source, "Expected a stored plan_preview summary.")
    matches = [v for v in variants if obj(v).get("no") == variant_no]
    if len(matches) != 1 or matches[0].get("finished") is not True:
        return issue("UNKNOWN", source, "The selected variant is missing, ambiguous or unfinished.")
    variant = matches[0]
    params = obj(obj(variant.get("params")).get(port["op"]))
    row = obj(obj(variant.get("rows")).get(port["op"]))
    if row.get("op") != port["op"] or not params:
        return issue("UNKNOWN", source, "Selected operation parameters or verdict are absent from the summary.")
    if xz(params) != xz(port) or params.get("prefab") != port["prefab"]:
        return issue("CONFLICT", source, "Saved placement parameters do not match the candidate port and position.")
    if isinstance(row.get("notes"), list) and "现场已建成" in row["notes"]:
        return issue("UNKNOWN", source, "The summary skipped the tool call because the site was considered built.")
    details = {"variant": variant_no, "verdict": row.get("state"), "saved_params": params,
               "warnings": row.get("warnings"), "errors": row.get("errors"),
               "native_shoreline_capture": shoreline_capture(variant, port["op"], who)}
    if row.get("state") == "不过" or row.get("warnings") or row.get("errors") or row.get("demolish"):
        return issue("CONFLICT", source, "Saved building preview reported a conflict, warning or affected object.", **details)
    if row.get("state") != "过" or row.get("warnings") != []:
        return issue("UNKNOWN", source, "The summary does not contain a clean finished building verdict.", **details)
    if not number(params.get("rotation")):
        return issue("PARTIAL", source, "Saved clean building verdict has no rotation; candidate pose and dock remain unbound.", **details)
    if params["rotation"] % 360 != port["rotation"] % 360:
        return issue("CONFLICT", source, "Saved building rotation does not match candidate pose.", **details)
    return issue("OBSERVED", source, "Saved building-only verdict matches the requested pose; it did not preview the seaway.", **details)


def crossings(a, b, xs, zs):
    """Candidate fractions crossing coordinate boundaries, including ends."""
    cuts = {0.0, 1.0}
    for axis, boundaries in enumerate((xs, zs)):
        delta = b[axis] - a[axis]
        if delta:
            for boundary in boundaries:
                t = (boundary - a[axis]) / delta
                if 0 < t < 1:
                    cuts.add(t)
    return sorted(cuts)


def spans(a, b, xs, zs):
    cuts = crossings(a, b, xs, zs)
    for left, right in zip(cuts, cuts[1:]):
        t = (left + right) / 2
        yield (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), (right - left)


def grid(data):
    window = obj(data.get("window"))
    low, high = xz((window.get("x0"), window.get("z0"))), xz((window.get("x1"), window.get("z1")))
    n, size, depths = data.get("resolution"), data.get("cellSize"), data.get("waterDepths")
    if (type(n) is not int or not 1 <= n <= 512 or not number(size) or size <= 0 or low is None or high is None
            or not isinstance(depths, list) or len(depths) != n * n):
        return None
    if not all(math.isclose(high[axis] - low[axis], size * n, abs_tol=0.002) for axis in (0, 1)):
        return None
    return low, high, n, size, depths


def water_screen(windows, segments):
    sources = [source for _, source, _ in windows]
    grids, rejected = [], []
    for data, source, error in windows:
        observed = grid(data) if not error else None
        if observed:
            grids.append(observed)
        else:
            rejected.append({"source": source, "reason": error or "Inconsistent terrain resolution, extent or depth array."})
    if not grids:
        return issue("UNKNOWN", sources or "/city/terrain", "No usable saved water-depth grid.", rejected=rejected)
    xs, zs = ({low[axis] + cell * size for low, _, n, size, _ in grids for cell in range(n + 1)} for axis in (0, 1))
    dry, wet, missing = 0.0, 0.0, 0.0
    for a, b in segments:
        length = math.dist(a, b)
        for p, fraction in spans(a, b, xs, zs):
            depths = set()
            for low, high, n, size, values in grids:
                if low[0] <= p[0] < high[0] and low[1] <= p[1] < high[1]:
                    col, row = (math.floor((p[axis] - low[axis]) / size) for axis in (0, 1))
                    if 0 <= col < n and 0 <= row < n:
                        value = values[row * n + col]
                        depths.add(value > 0 if number(value) and value >= 0 else None)
            amount = fraction * length
            if depths == {True}:
                wet += amount
            elif depths == {False}:
                dry += amount
            else:
                missing += amount
    return issue("SCREENING", sources, "Grid samples on the requested centerline only; neither full-width navigability nor a same-frame finding.",
                 wet_sample_m=round(wet, 2), dry_sample_m=round(dry, 2), unknown_m=round(missing, 2),
                 cell_sizes_m=sorted({size for _, _, _, size, _ in grids}), rejected=rejected)


def tile_screen(data, source, error, segments):
    tiles = data.get("tiles")
    if (not isinstance(tiles, list) or not tiles or type(data.get("totalTiles")) is not int
            or len(tiles) != data["totalTiles"] or len(tiles) != data.get("totalMatches") or len(tiles) != data.get("returned")):
        return issue("UNKNOWN", source, error or "Expected the complete unfiltered /city/tiles/list geometry; no inferred ownership.")
    boxes, seen = [], set()
    for item in tiles:
        tile = obj(item)
        bounds = obj(tile.get("bounds"))
        low, high = xz((bounds.get("minX"), bounds.get("minZ"))), xz((bounds.get("maxX"), bounds.get("maxZ")))
        ref = entity(tile.get("entity"))
        if (low is None or high is None or low[0] >= high[0] or low[1] >= high[1] or ref is None
                or ref in seen or type(tile.get("owned")) is not bool):
            return issue("UNKNOWN", source, "Tile bounds, ownership or versioned identity is invalid or duplicated.")
        seen.add(ref)
        boxes.append((low, high, tile["owned"], ref))
    xs, zs = ({p[axis] for low, high, _, _ in boxes for p in (low, high)} for axis in (0, 1))
    unowned, missing = set(), 0.0
    for a, b in segments:
        for point, fraction in spans(a, b, xs, zs):
            hits = [(owned, ref) for low, high, owned, ref in boxes if all(low[i] < point[i] < high[i] for i in (0, 1))]
            if len(hits) != 1:
                missing += fraction * math.dist(a, b)
            elif hits[0][0] is False:
                unowned.add(hits[0][1])
    return issue("SCREENING", source, "Saved tile bounds tested on the centerline; the native placed width and current purchase state remain to be checked.",
                 unowned_tile_refs=sorted(unowned), unknown_m=round(missing, 2))


def network_screen(network, sources, errors, points, tail, width):
    nodes, edges, connections = {}, {}, {}
    conflicts = set()
    malformed_graph, incomplete_graph = 0, 0
    for body in network:
        roads, junctions, curves = body.get("roads"), body.get("junctions"), body.get("curves")
        if not isinstance(roads, list) or not isinstance(junctions, list):
            malformed_graph += 1
            continue
        if type(body.get("roadsMatched")) is not int or body["roadsMatched"] != len(roads):
            incomplete_graph += 1
        for node in map(obj, junctions):
            ref = entity(node.get("node"))
            if ref and xz(node.get("position")):
                previous = nodes.setdefault(ref[0], (ref, xz(node["position"])))
                if previous != (ref, xz(node["position"])):
                    conflicts.add(ref[0])
                connected = node.get("segmentsConnected")
                if type(connected) is int and connected >= 0 and connections.setdefault(ref, connected) != connected:
                    conflicts.add(ref[0])
        for i, road in enumerate(map(obj, roads)):
            ref = entity(road.get("road"))
            controls = curves[i] if isinstance(curves, list) and len(curves) == len(roads) else None
            if (ref is None or xz(road.get("start")) is None or xz(road.get("end")) is None
                    or any(type(road.get(k)) is not int or road[k] <= 0 for k in ("startNode", "endNode"))):
                continue
            previous = edges.setdefault(ref, (road, controls))
            if previous[0].get("prefab") != road.get("prefab") or previous[0].get("startNode") != road.get("startNode") or previous[0].get("endNode") != road.get("endNode"):
                conflicts.update(n for n in (road.get("startNode"), road.get("endNode")) if type(n) is int)
    attached = [{"edge": ref, "map_native": road.get("native"), "part_of_building": road.get("partOfBuilding")}
                for ref, (road, _) in sorted(edges.items())
                if tail and road.get("prefab") == SEAWAY and tail[0] in (road.get("startNode"), road.get("endNode"))]
    seaway_nodes = {road[key] for road, _ in edges.values() if road.get("prefab") == SEAWAY for key in ("startNode", "endNode")}
    coordinate_hints = [node for i, node in sorted(nodes.items()) if i in seaway_nodes and node[1] == points[-1]]
    expected = nodes.get(tail[0]) if tail else None
    details = {"requested_tail": tail, "saved_tail": expected, "matching_edges": attached,
               "segments_connected": connections.get(tail), "exact_coordinate_hints": coordinate_hints, "rejected": errors}
    if (tail and tail[0] in conflicts) or (expected and expected[0] != tail):
        tail_issue = issue("CONFLICT", sources, "Stored graph node versions, geometry or incident edges do not agree.", **details)
    elif not expected or not attached:
        tail_issue = issue("UNKNOWN", sources or "/city/road-graph", "No versioned endpoint bound to an exact Medium Seaway edge in the saved graph.", **details)
    elif expected[1] != points[-1]:
        tail_issue = issue("CONFLICT", sources, "Candidate endpoint differs from stored node coordinates; the tool does not infer snap tolerance.", **details)
    elif connections.get(tail) != 1 or len(attached) != 1:
        tail_issue = issue("PARTIAL", sources, "Stored endpoint matches; identity as a unique seaway terminal is unverified.", **details)
    else:
        tail_issue = issue("OBSERVED", sources, "Stored coordinates and an incident Medium Seaway edge match; actual native snap and ship routing remain unknown.", **details)
    possible = []
    if width is not None:
        margin = width / 2
        segments = list(zip(points, points[1:]))
        for ref, (road, controls) in edges.items():
            if (road.get("prefab") == SEAWAY or not isinstance(controls, list) or len(controls) != 6
                    or not all(map(number, controls))):
                continue
            coords = [xz(road["start"]), (controls[0], controls[2]), (controls[3], controls[5]), xz(road["end"])]
            if any(all(min(a[axis], b[axis]) - margin <= max(p[axis] for p in coords)
                       and max(a[axis], b[axis]) + margin >= min(p[axis] for p in coords) for axis in (0, 1)) for a, b in segments):
                possible.append({"edge": ref, "prefab": road.get("prefab"), "part_of_building": road.get("partOfBuilding")})
    obstacle_issue = issue("UNKNOWN", sources or "/city/road-graph", "Curve control bounds only flag candidates. Graph coverage uses edge midpoints and limits; bridge soffits, protected footprints and native clearance are unavailable.",
                           possible_crossings=possible[:30], possible_crossing_count=len(possible),
                           malformed_graphs=malformed_graph, incomplete_graphs=incomplete_graph)
    return tail_issue, obstacle_issue


def checked_network(graphs, points, tail, width):
    bound = [(body, source) for body, source, error in graphs if not error and source["binding"] == "CAPTURE_MATCH"]
    errors = [{"source": source, "reason": error} for _, source, error in graphs if error]
    tail_issue, obstacle_issue = network_screen([body for body, _ in bound], [source for _, source in bound], errors,
                                                points, tail, width)
    unbound_tail, unbound_obstacles = [], []
    for body, source, error in graphs:
        if error or source["binding"] == "CAPTURE_MATCH":
            continue
        hint, obstacles = network_screen([body], [source], [], points, tail, width)
        unbound_tail.append({key: hint[key] for key in ("source", "saved_tail", "matching_edges", "segments_connected", "exact_coordinate_hints")})
        unbound_obstacles.append({key: obstacles[key] for key in ("source", "possible_crossings", "possible_crossing_count")})
    if unbound_tail:
        tail_issue["unbound_hints"] = unbound_tail
        obstacle_issue["unbound_hints"] = unbound_obstacles
        if not bound:
            for check in (tail_issue, obstacle_issue):
                check.update(status="SOURCE_UNBOUND", source=[source for _, source, error in graphs if not error],
                             reason="Saved graph geometry is a historical hint. Its run and native start/end clocks do not bind it to the candidate capture.")
    return tail_issue, obstacle_issue


def inspect(args):
    candidate, candidate_source = load(args.candidate)
    who = identity(candidate)
    port, seaway = obj(candidate.get("port")), obj(candidate.get("seaway"))
    if len(who) != len(IDENTITY_KEYS) or any(not isinstance(port.get(k), str) or not port[k].strip() for k in ("op", "prefab")):
        raise ValueError("Candidate requires a complete run identity and port operation/prefab.")
    if xz(port) is None or not number(port.get("rotation")) or type(port.get("variant", 0)) is not int:
        raise ValueError("Candidate requires port x, z and rotation and an integer variant when specified.")
    raw_points = seaway.get("points")
    if not isinstance(raw_points, list) or not 2 <= len(raw_points) <= 121:
        raise ValueError("Candidate requires 2 to 121 ordered [x,z] points.")
    points = list(map(xz, raw_points))
    if None in points or any(abs(v) > 100000 for point in points for v in point):
        raise ValueError("Candidate contains invalid coordinates.")
    tail = entity(seaway.get("tail"))
    if "tail" in seaway and tail is None:
        raise ValueError("A requested tail must identify both entity index and version.")

    segments = list(zip(points, points[1:]))
    checks = {"seaway_prefab": classify_prefab(*evidence(args.seaway_prefab, "/prefabs", who, keep_unbound=True)),
              "port_preview": port_preview(port, *evidence(args.port_preview, "plan_preview", who), who)}
    prefab_check = checks["seaway_prefab"]
    lengths = [math.dist(a, b) for a, b in segments]
    if (seaway.get("prefab"), seaway.get("layer")) != (SEAWAY, WATERWAY) or 0 in lengths:
        route = issue("CONFLICT", candidate_source, "Request must use exact Medium Seaway / Waterway and nonzero consecutive segments.")
    elif prefab_check["status"] != "OBSERVED":
        route = issue("UNKNOWN", candidate_source, "Cannot compare requested segments to verified prefab length data.")
    else:
        invalid = [i for i, length in enumerate(lengths, start=1)
                   if not prefab_check["min_segment_m"] <= length <= prefab_check["max_segment_m"]]
        route = issue("CONFLICT" if invalid else "SCREENING", [candidate_source, prefab_check["source"]],
                      "Straight horizontal lengths checked against this asset; actual curved and snapped geometry require native validation.",
                      outside_segment_limits=invalid)
    route["segment_lengths_m"] = [round(length, 3) for length in lengths]
    checks["candidate_route"] = route

    data, source, error = evidence(args.port_prefab, "/prefabs", who, keep_unbound=True)
    port_asset = obj(data.get(port["prefab"]))
    placement = obj(port_asset.get("placement"))
    checks["port_water_endpoint"] = issue("UNKNOWN", source, error or "The saved .10 prefab and placement interfaces do not identify a versioned ship stop or a water-side lane connection at the proposed pose.",
                                           saved_prefab=port_asset.get("name"), placement_flags=placement.get("flags"), requested_point=points[0])
    if port_asset and (port_asset.get("name") != port["prefab"] or port_asset.get("type") != "BuildingPrefab"):
        checks["port_water_endpoint"] = issue("CONFLICT", source, "Saved port asset does not match the requested building prefab.")
    windows = [evidence(path, "/city/terrain", who) for path in args.terrain]
    checks["water"] = water_screen(windows, segments)
    checks["tiles"] = tile_screen(*evidence(args.tiles, "/city/tiles/list", who), segments)
    frozen_clock = capture_clock(candidate.get("observation"))
    graphs = [evidence(path, "/city/road-graph", who, keep_unbound=True, graph_clock=frozen_clock) for path in args.network]
    graph_checks = checked_network(graphs, points, tail, prefab_check.get("width_m"))
    checks["existing_tail"], checks["obstacles_and_protected_entities"] = graph_checks
    checks["native_joint_preview"] = issue("UNKNOWN", ".10 BuildNetwork / RoadGraph / prefab and placement preview contracts",
                                          "A supported waterway preview must bind the native ship stop and its lane, snapped versioned tail, actual corridor width/depth and tile/bridge/protected impacts in one native load/frame. Return complete affected objects and errors/warnings, temporary-object cleanup and unchanged frame/edit counters. Generic network or separate harbor preview does not provide that proof.")
    checks["outside_ship_route"] = issue("UNKNOWN", "/city/outside-connections and cargo route preview contracts",
                                        "An outside-connection marker or a graph branch alone cannot prove cargo-ship pathfinding from a future berth. Require a selectable connected cargo route, then actual ship approach and docking at acceptance.")
    return {"kind": "seaway_preflight_diagnostic", "identity": who, "source": candidate_source,
            "status": "INPUT_CONFLICT" if any(c["status"] == "CONFLICT" for c in checks.values()) else "NATIVE_PREVIEW_UNVERIFIED",
            "native_joint_preview_verified": False, "construction_authority": False, "checks": checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--port-preview", type=Path)
    parser.add_argument("--port-prefab", type=Path)
    parser.add_argument("--seaway-prefab", type=Path)
    parser.add_argument("--network", type=Path, action="append", default=[], help="Saved /city/road-graph response; repeat for windows")
    parser.add_argument("--terrain", type=Path, action="append", default=[], help="Saved /city/terrain response; repeat for windows")
    parser.add_argument("--tiles", type=Path, help="Saved full /city/tiles/list response")
    args = parser.parse_args(argv)
    try:
        result = inspect(args)
    except (OSError, ValueError) as exc:
        print(json.dumps({"kind": "seaway_preflight_diagnostic", "status": "INPUT_ERROR", "reason": str(exc),
                          "native_joint_preview_verified": False, "construction_authority": False}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
