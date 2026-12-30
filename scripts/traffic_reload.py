#!/usr/bin/env python3
"""Offline acceptance of one marked Traffic or TLE work-order step (test save or live city) after reload."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from math import dist
from pathlib import Path
import re
from uuid import UUID

from _common import identity_of, load_json, raw_identity_values, validate_identity
from next_feed import SCENE
from next_streets import DRIVING_USES, finite_number
from traffic_execute import (CITY_PROFILE, ISOLATED_PROFILE, TLE_BOOTSTRAP, _entity_key, _phase_coverage, _phase_masks, control_state,
                             exclusive_pedestrian_effect, isolated_change, lane_reading, lane_source, lane_source_failures,
                             protected_left_failures, same_lane_curve, write_profile)
from traffic_inputs import lane_key


# Only allow numerical readout drift, not a movement of the junction or its approaches.
POSITION_TOLERANCE_M = 0.25
BEARING_TOLERANCE_DEG = 0.5
SAME_ROOT_ISOLATION = "same_root_three_saves_v1"
SAME_ROOT_SAVE_NAMES = ("特拉普-正式保留", "特拉普-交通测试", "特拉普-备用恢复")
TRAFFIC_ARCHIVE = re.compile(r"post-traffic-r([1-9][0-9]*)-f(0|[1-9][0-9]*)-[0-9]{20}")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def obj(value):
    return value if isinstance(value, dict) else {}


def rows(container, key):
    values = container.get(key)
    require(isinstance(values, list) and all(isinstance(row, dict) for row in values), f"{key} inventory unavailable")
    return values


def integer(value, minimum=0, maximum=2**63 - 1):
    return type(value) is int and minimum <= value <= maximum


def entity(value):
    result = _entity_key(value)
    require(result is not None, "missing versioned entity")
    return result


def guid(value):
    require(isinstance(value, str), "save asset GUID unavailable")
    result = UUID(value)
    require(result.int != 0, "empty save asset GUID")
    return result


def timestamp(value):
    require(isinstance(value, str), "save or dispatch timestamp unavailable")
    result = datetime.fromisoformat(value)
    require(result.utcoffset() is not None, "timestamp lacks UTC offset")
    return result


def unique(items, reason):
    items = list(items)
    require(len(items) == 1, reason)
    return items[0]


def scope(state):
    session, sim = obj(state.get("session")), obj(state.get("simulation"))
    scene, city = session.get("nextTrafficScene"), session.get("sessionGuid")
    load, loaded, frame = session.get("loadGeneration"), session.get("loadedFrameIndex"), sim.get("frameIndex")
    require(state.get("cityLoaded") is True and state.get("isLoading") is False
            and isinstance(scene, str) and SCENE.fullmatch(scene)
            and isinstance(city, str) and city.strip()
            and all(integer(value) for value in (load, loaded, frame)) and loaded <= frame,
            "native city, scene, load or frame unverified")
    isolation_mode(session)
    return scene, city, load, loaded, frame


def isolation_mode(session):
    mode = session.get("trafficIsolationMode")
    require(mode in (None, SAME_ROOT_ISOLATION), "native Traffic isolation mode unavailable or unrecognized")
    require(mode is None or not live_city(session), "live-city bridge cannot report a Traffic isolation mode")
    require(session.get("trafficIsolatedStorage") is (mode is None and not live_city(session)),
            "missing or inconsistent physical Traffic storage observation")
    return mode


def live_city(session):
    return obj(session).get("trafficRuntimeProfile") == CITY_PROFILE


def bracket(packet):
    before, after = obj(packet.get("state_before")), obj(packet.get("state_after"))
    old, new = scope(before), scope(after)
    require(old == new, "observation crossed a native scene, load or frame boundary")
    for state in (before, after):
        session = state["session"]
        require(integer(session.get("editsSinceCheckpoint"), 0, 0), "bridge edits after checkpoint are present or unknown")
    for key in ("lastSave", "lastLoad", "instigatorGuid", "trafficIsolationMode", "trafficRuntimeProfile",
                "trafficSaveCheckpoints", "trafficSaveCheckpoint"):
        require(before["session"].get(key) == after["session"].get(key), f"{key} changed within the observation")
    return new, after["session"]


def observed(body, kind, node, scope_, status="OK", *, applied=False, mode=None, session=None):
    scene, city, load, _, frame = scope_
    return (body.get("kind") == kind and body.get("status") == status
            and integer(body.get("schema"), 1, 1) and body.get("node") == node
            and body.get("scene") == scene and body.get("sessionGuid") == city
            and body.get("isolationMode") == mode
            and body.get("isolatedStorage") is (mode is None and not live_city(session))
            and (not applied and not live_city(session)
                 or body.get("runtimeProfile") == (CITY_PROFILE if live_city(session) else ISOLATED_PROFILE))
            and (mode is None or (session is not None
                 and "runtimeProfile" in body and body["runtimeProfile"] == session.get("trafficRuntimeProfile")
                 and body.get("saveCheckpoints") == session.get("trafficSaveCheckpoints")
                 and body.get("saveCheckpoint") == session.get("trafficSaveCheckpoint")))
            and integer(body.get("loadGeneration"), load, load)
            and integer(body.get("frame"), frame, frame))


def save_entries(packet):
    listing = obj(packet.get("saves"))
    entries = rows(listing, "saves")
    require(integer(listing.get("count"), len(entries), len(entries)), "save inventory count differs")
    return entries


def asset_guid(identifier):
    require(isinstance(identifier, str) and "/" in identifier, "native database/asset identity unavailable")
    database, _, suffix = identifier.rpartition("/")
    require(bool(database.strip()), "save asset database unavailable")
    return guid(suffix)


def save_entry(packet, name, city, *, mode=None):
    entries = save_entries(packet)
    row = unique((row for row in entries if row.get("name") == name and row.get("local") is True),
                 "named local checkpoint is missing or ambiguous")
    require(row.get("valid") is True and row.get("sessionGuid") == city, "checkpoint invalid or from a different city")
    identifier = row.get("id")
    modified = row.get("lastModified")
    timestamp(modified)
    asset = asset_guid(identifier)
    if mode == SAME_ROOT_ISOLATION:
        require(guid(row.get("checkpointGuid")) == asset, "native save-list checkpoint GUID conflicts with its asset identifier")
    return asset, identifier, modified


def same_root_checkpoint(saved, reloaded, old_session, new_session, name, checkpoint, *, city, revision, frame):
    archive = TRAFFIC_ARCHIVE.fullmatch(name)
    require(archive and archive.groups() == (revision, str(frame)), "checkpoint is outside the approved Traffic archive range")
    def protected_assets(packet):
        return [save_entry(packet, name, city, mode=SAME_ROOT_ISOLATION) for name in SAME_ROOT_SAVE_NAMES]

    first, second = protected_assets(saved), protected_assets(reloaded)
    assets = {row[0] for row in first}
    require(first == second and len(assets) == len(SAME_ROOT_SAVE_NAMES) and checkpoint[0] not in assets,
            "same-root protected, test, recovery and checkpoint assets are not distinct and stable")
    require(old_session.get("trafficRuntimeProfile") == ISOLATED_PROFILE
            and guid(old_session.get("instigatorGuid")) == first[1][0]
            and "trafficRuntimeProfile" in new_session and new_session["trafficRuntimeProfile"] is None,
            "checkpoint does not bind the approved writable test asset and a read-only reload")
    roles = ("formal", "test", "recovery")
    expected = {role: (title, item[0]) for role, title, item in zip(roles, SAME_ROOT_SAVE_NAMES, first)}
    for session in (old_session, new_session):
        recorded = rows(session, "trafficSaveCheckpoints")
        binding = {row.get("role"): (row.get("name"), guid(row.get("checkpointGuid")))
                   for row in recorded if row.get("sessionGuid") == city}
        require(len(recorded) == len(expected) and binding == expected,
                "native Traffic three-save role binding conflicts with the local save inventory")
    for session, role, title, asset in ((old_session, "test", SAME_ROOT_SAVE_NAMES[1], first[1][0]),
                                       (new_session, "test_output", name, checkpoint[0])):
        recorded = obj(session.get("trafficSaveCheckpoint"))
        require(recorded.get("role") == role and recorded.get("name") == title
                and recorded.get("sessionGuid") == city and guid(recorded.get("checkpointGuid")) == asset,
                "native Traffic current checkpoint role, name or GUID unverified")
    for packet in (saved, reloaded):
        visible = []
        for row in save_entries(packet):
            if row.get("local") is True:
                ids = set()
                for value, parse in ((row.get("id"), asset_guid), (row.get("checkpointGuid"), guid)):
                    try:
                        ids.add(parse(value))
                    except (ValueError, TypeError):
                        continue
                visible.extend(ids)
        require(all(visible.count(asset) == 1 for asset in (*assets, checkpoint[0])),
                "duplicate local asset GUID in the same-root save inventory")


def qualify(order, step, saved, reloaded):
    identity = identity_of(order)
    fields = ("save_id", "run_id", "revision", "synthetic")
    require(not validate_identity(identity, require_revision=True)
            and all(len({str(value).lower() for _, value in raw_identity_values(order, key)}) == 1 for key in fields),
            "work-order identity missing or conflicting")
    expect, result = obj(step.get("expect")), obj(step.get("result"))
    kind, change = expect.get("control"), expect.get("changes")
    node = entity(expect.get("node"))
    profile = write_profile(expect)
    require(expect.get("kind") == "traffic_control" and profile is not None
            and isolated_change(kind, change) and step.get("route") == f"/build/traffic/{kind}"
            and step.get("params") == {"node": node, "changes": change}, "not a bound Traffic/TLE work-order step of the test save or the live city")
    old, old_session = bracket(saved)
    new, new_session = bracket(reloaded)
    mode = isolation_mode(old_session)
    require(old[1] == new[1] and old[0] != new[0] and mode == isolation_mode(new_session),
            "same-city independent reload or matching isolation mode unverified")
    # 主城没有只读重载：重开游戏或读档后仍是主城构建。测试档工单不能拿主城的读数来比，反过来也一样。
    require(all(live_city(session) is (profile == CITY_PROFILE) for session in (old_session, new_session)),
            "saved or reloaded observations come from the other Traffic profile")
    receipt = obj(result.get("response"))
    body = obj(receipt.get("body"))
    dispatch = obj(result.get("traffic_scene"))
    readback = obj(result.get("traffic_readback"))
    frame = result.get("sent_frame")
    require(step.get("state") == "ok" and integer(step.get("attempts"), 1, 1)
            and integer(frame, old[3], old[4])
            and str(result.get("sent_revision")) == identity["revision"]
            and dispatch.get("scene") == old[0]
            and dispatch.get("load") == [old[1], old_session.get("instigatorGuid"), old[2], old[3]]
            and integer(receipt.get("status"), 200, 299)
            and observed(body, kind, node, (*old[:-1], frame), "APPLIED_OBSERVED",
                         applied=True, mode=mode, session=old_session)
            and body.get("applied") is True and body.get("cleanupVerified") is True
            and obj(result.get("traffic_verdict")).get("passed") is True
            and readback.get("found") == "built" and readback.get("scene") == old[0]
            and integer(readback.get("frame"), frame, old[4]),
            "single dispatch, actual application or original independent readback unverified")
    last_save, last_load = obj(old_session.get("lastSave")), new_session.get("lastLoad")
    require(last_load is None or isinstance(last_load, dict), "native lastLoad is malformed")
    last_load = obj(last_load)
    name = last_save.get("name")
    require(isinstance(name, str) and name.strip() and last_save.get("status") == "completed"
            and integer(last_save.get("frameIndex"), old[4], old[4])
            and timestamp(last_save.get("startedAt")) >= timestamp(result.get("sent_at")),
            "completed post-application checkpoint at the saved observation frame unverified")
    started = last_load.get("startedGeneration")
    same_bridge_instance = old[0].split(".")[0] == new[0].split(".")[0]
    if mode == SAME_ROOT_ISOLATION:
        require(same_bridge_instance and new[2] > old[2],
                "same-root checkpoint requires a newer load in the original bridge instance")
    checkpoint = save_entry(saved, name, old[1], mode=mode)
    require(timestamp(checkpoint[2]) >= timestamp(last_save.get("startedAt")), "checkpoint file predates the completed save")
    require(guid(new_session.get("instigatorGuid")) == checkpoint[0]
            and (old_session.get("instigatorGuid") is None or guid(old_session["instigatorGuid"]) != checkpoint[0])
            and save_entry(reloaded, name, old[1], mode=mode) == checkpoint and new[3] == old[4]
            and new[2] > (old[2] if same_bridge_instance else 0),
            "checkpoint GUID, file time, completed load or loaded frame unverified")
    if mode == SAME_ROOT_ISOLATION:
        same_root_checkpoint(saved, reloaded, old_session, new_session, name, checkpoint,
                             city=old[1], revision=identity["revision"], frame=old[4])
    load_source = "native_instigator"
    if last_load:
        require(last_load.get("slot") == name and guid(last_load.get("guid")) == checkpoint[0]
                and integer(started) and new[2] == started + 1 and (not same_bridge_instance or started >= old[2]),
                "native lastLoad conflicts with the named checkpoint")
        load_source = "native_lastLoad"
    return expect, old, new, {"save_id": identity["save_id"], "run_id": identity["run_id"], "synthetic": identity["synthetic"],
                              "original_revision": identity["revision"], "slot": name,
                              "checkpoint_guid": str(checkpoint[0]), "load_source": load_source, "isolation_mode": mode,
                              "saved_frame": old[4], "reloaded_frame": new[4],
                              "saved_scene": old[0], "reloaded_scene": new[0]}


def position(value):
    point = tuple(obj(value).get(axis) for axis in ("x", "y", "z"))
    require(all(map(finite_number, point)), "road-graph 3D position unavailable")
    return point


def close(left, right):
    return dist(left, right) <= POSITION_TOLERANCE_M


def graph(packet):
    graph_ = obj(packet.get("road_graph"))
    roads, nodes = rows(graph_, "roads"), rows(graph_, "junctions")
    require(integer(graph_.get("roadsMatched"), len(roads), len(roads)), "sparse road graph truncated or count unavailable")
    by_node = {entity(row.get("node")): row for row in nodes}
    require(len(by_node) == len(nodes) and len({key.split(":")[0] for key in by_node}) == len(nodes),
            "duplicate road-graph junction")
    return roads, by_node


def get_data(packet, scope_, kind, node, mode):
    body = obj(packet.get(kind))
    require(observed(body, kind, node, scope_, mode=mode, session=obj(packet.get("state_after")).get("session"))
            and isinstance(body.get("data"), dict),
            f"{kind} native response unverified or from a different scene, node or frame")
    return body["data"]


def arm_rows(roads, junction, node, data):
    index = int(node.split(":")[0])
    attached = [row for row in roads if index in (row.get("startNode"), row.get("endNode"))]
    require(attached and integer(junction.get("roadsConnected"), len(attached), len(attached)),
            "road graph does not cover every connected road arm")
    bearings = {}
    for row in rows(data, "approaches"):
        edge, bearing = entity(row.get("edge")), row.get("bearing")
        require(edge not in bearings and finite_number(bearing) and 0 <= bearing < 360,
                "native road-arm bearing missing or ambiguous")
        bearings[edge] = bearing
    result = {}
    for row in attached:
        edge = entity(row.get("road"))
        start, end = row.get("startNode"), row.get("endNode")
        prefab, length = row.get("prefab"), row.get("length")
        require(edge not in result and edge in bearings and integer(start, 1) and integer(end, 1) and start != end
                and isinstance(prefab, str) and prefab and finite_number(length) and length > 0,
                "road-arm entity, endpoints, prefab or length unresolved")
        near, far = ("start", "end") if start == index else ("end", "start")
        result[edge] = (prefab, position(row.get(near)), position(row.get(far)), length, bearings[edge])
    require(result.keys() == bearings.keys(), "native road arms differ from graph inventory")
    return result


def match_arm(first, second):
    prefab, near, far, length, bearing = first
    return (prefab == second[0] and close(near, second[1]) and close(far, second[2])
            and abs(length - second[3]) <= 1 and abs((bearing - second[4] + 180) % 360 - 180) <= BEARING_TOLERANCE_DEG)


def bind_geometry(saved, reloaded, expect, old, new, mode):
    old_roads, old_nodes = graph(saved)
    new_roads, new_nodes = graph(reloaded)
    node = expect["node"]
    require(node in old_nodes, "original work-order node is absent from the sparse graph")
    at = position(old_nodes[node].get("position"))
    target = unique((key for key, row in new_nodes.items() if close(at, position(row.get("position")))),
                    "reloaded junction location is missing or ambiguous")
    before = get_data(saved, old, "lanes", node, mode)
    after = get_data(reloaded, new, "lanes", target, mode)
    require(before.get("scope") == after.get("scope") == "road_car_lanes"
            and before.get("node") == node and after.get("node") == target
            and isinstance(before.get("trafficVersion"), str) and before["trafficVersion"] == after.get("trafficVersion"),
            "comparable Traffic lane inventories unavailable")
    first = arm_rows(old_roads, old_nodes[node], node, before)
    second = arm_rows(new_roads, new_nodes[target], target, after)
    new_arms = {edge: unique((old_edge for old_edge, shape in first.items() if match_arm(shape, row)),
                            "reloaded road arm missing or ambiguous") for edge, row in second.items()}
    require(len(new_arms) == len(first) and set(new_arms.values()) == first.keys(),
            "road arms do not form a complete one-to-one match")
    return target, (before, after), ({edge: edge for edge in first}, new_arms)


def lane_maps(seen, arms):
    result, ids, entities = {}, set(), set()
    for row in rows(seen, "lanes"):
        edge, lane = lane_key(row)
        key, ref = (edge, lane), entity(row.get("laneEntity"))
        use = row.get("use")
        require(edge in arms and key not in ids and ref not in entities
                and type(row.get("incoming")) is bool and type(row.get("outgoing")) is bool
                and (row["incoming"] or row["outgoing"]) and isinstance(use, str) and use in DRIVING_USES
                and isinstance(row.get("lateralOrderBasis"), str) and row["lateralOrderBasis"],
                "lane use, direction, basis or unique native index unverified")
        ids.add(key)
        entities.add(ref)
        for direction, field in (("incoming", "lateralOrderIncoming"), ("outgoing", "lateralOrderOutgoing")):
            if row[direction]:
                order = row.get(field)
                require(integer(order, 1, 256), "lateral lane ordinal unavailable")
                result[direction, key] = ((arms[edge], direction, use, order), row)
    semantic = {item[0] for item in result.values()}
    require(len(semantic) == len(result), "ambiguous lane direction, use and lateral order")
    for arm in arms:
        require(any(edge == arm for _, (edge, _) in result), "road arm has no observed lane")
        for direction in ("incoming", "outgoing"):
            ordinals = sorted(value[0][3] for key, value in result.items() if key[0] == direction and key[1][0] == arm)
            require(ordinals == list(range(1, len(ordinals) + 1)), "lateral lane inventory has a gap or duplicate")
    return result



def canonical_lane(mapping, key, direction):
    require((direction, key) in mapping, "observed connection has an unbound lane endpoint")
    return mapping[direction, key][0]


def lane_view(data, arms):
    """Rename every road and lane number to its arm, direction, use and lateral order, which survive a reload."""
    mapping, reading = lane_maps(data, arms), lane_reading(data)

    def incoming(key):
        return canonical_lane(mapping, key, "incoming")

    def outgoing(key):
        return canonical_lane(mapping, key, "outgoing")

    curves = {(incoming(lane_key(obj(row["from"]))), outgoing(lane_key(obj(row["to"])))): row.get("path")
              for row in rows(data, "connections")}
    require(all(same_lane_curve(path, path) for path in curves.values()), "native movement curve unavailable")
    return {
        "scope": {value[0] for value in mapping.values()}, "source": incoming, "reading": reading, "curves": curves,
        "lanes": {value[0]: (value[1].get("nativePriority"), value[1].get("pathMethodMask")) for value in mapping.values()},
        "moves": {(incoming(start), outgoing(end)): move for (start, end), move in reading.moves.items()},
        "saved": {incoming(start): {outgoing(end): row for end, row in targets.items()}
                  for start, targets in reading.saved.items()},
        "priorities": {incoming((edge, lane)): value for edge, stored in reading.priorities.items()
                       for (lane, _), value in stored.items()},
    }


def compare_lanes(before, after, arms, change, dispatch, preview=None):
    """The named lane must read the same after writing, after saving and after reloading; the rest of the
    junction must read the same after saving and after reloading (later approved steps may have changed it)."""
    applied, plan = obj(dispatch.get("after")), obj(obj(preview).get("data"))
    require(applied.get("scope") == "road_car_lanes" and applied.get("node") == before.get("node")
            and applied.get("trafficVersion") == before.get("trafficVersion"),
            "original application lacks its Traffic readback")
    views = first, old, new = [lane_view(data, mapping) for data, mapping in zip((applied, before, after), (arms[0], *arms))]
    require(first["scope"] == old["scope"] == new["scope"], "lane direction, use or lateral ordinal inventory differs")
    require(not lane_source_failures(first["reading"], plan, change), "original application does not show the approved effect")
    source, priority = first["source"](lane_source(change)), change["kind"] == "priority"
    require(old["curves"].keys() != new["curves"].keys()
            or all(same_lane_curve(path, new["curves"][key]) for key, path in old["curves"].items()),
            "movement geometry changed after reloading")

    def own(view):
        effective = {end: move if priority else {**move, "nativePriority": None}
                     for (start, end), move in view["moves"].items() if start == source}
        return ((view["priorities"] if priority else view["saved"]).get(source),
                (view["lanes"][source][0] if priority else None, effective))

    mine = [own(view) for view in views]
    whole = [((view["saved"], view["priorities"]), (view["lanes"], view["moves"])) for view in (old, new)]
    return ["MATCH" if mine[0][part] == mine[1][part] == mine[2][part] and whole[0][part] == whole[1][part] else "MISMATCH"
            for part in (0, 1)]


def compare_expectation(original, reloaded):
    if not original[1]:
        return "UNVERIFIED"
    return "MATCH" if original[0] == reloaded[0] and reloaded[1] else "MISMATCH"


def signal_movements(impact, plan):
    inventory = [entity(value) for value in impact.get("lanes", [])]
    require(inventory and len(set(inventory)) == len(inventory), "native phase impact lane inventory incomplete")
    curves = {}
    for row in rows(impact, "laneGeometry"):
        ref = entity(row.get("lane"))
        require(ref in inventory and ref not in curves, "ambiguous phase lane geometry")
        curves[ref] = tuple(position(row.get(point)) for point in "abcd")
    movements = {}
    for row in rows(plan, "movements"):
        ref = entity(row.get("lane"))
        require(ref in curves and ref not in movements and isinstance(row.get("kind"), str) and row["kind"],
                "movement lane has missing or ambiguous native geometry or kind")
        movements[ref] = row
    require(movements, "no generated signal movement observations")
    return movements, curves


def signal_signature(data, node, arms, change):
    config, impact, plan = (obj(data.get(key)) for key in ("phaseConfiguration", "phaseImpact", "generatedPhasePlan"))
    base_config = obj(data.get("configuration"))
    require(entity(impact.get("node")) == node and data.get("coordination") is None
            and isinstance(data.get("tleVersion"), str) and data["tleVersion"]
            and {"pattern", "pedestrianMode", "patternFlags", "mode"} <= config.keys()
            and all(isinstance(config[key], str) and config[key] and config[key] == base_config.get(key)
                    for key in ("pattern", "pedestrianMode"))
            and integer(config["patternFlags"]) and integer(config["mode"]), "persisted TLE preset or impact scope unverified")
    persisted = ({key: config[key] for key in ("pattern", "pedestrianMode", "patternFlags", "mode")},
                 requested_signal_configuration(config, change))
    edges = [entity(row.get("edge")) for row in rows(impact, "edges")]
    require(len(edges) == len(arms) and set(edges) == arms.keys(), "signal impact is outside the observed road arms")
    if change["operation"] == "protectedTurn":
        require(data.get("leftHandTraffic") is False, "native right-hand left-turn designation unverified")
    groups = plan.get("groupCount")
    require(plan.get("nativeInitializationPending") is False and integer(groups, 1, 16)
            and integer(obj(data.get("native")).get("signalGroupCount"), groups, groups),
            "native generated phase plan absent, uninitialized or inconsistent")
    ped = plan.get("pedestrianSignalGroupMask")
    require(integer(ped, 0, (1 << groups) - 1)
            and integer(base_config.get("pedestrianSignalGroupMask"), ped, ped), "actual pedestrian phase mask unverified")
    timings = rows(plan, "timings")
    require(len(timings) == groups and all(integer(row.get("phase"), i, i)
                and integer(row.get("maximumSteps"), 1, 65535) and integer(row.get("clearanceSteps"), 0, 65535)
                for i, row in enumerate(timings, 1)), "phase timing inventory incomplete")
    movements, curves = signal_movements(impact, plan)
    masks = {}
    for ref, row in movements.items():
        go, yield_, signal, native_yield = (row.get(key) for key in ("goMask", "yieldMask", "signalMask", "nativeYieldMask"))
        require(all(integer(value, 0, (1 << groups) - 1) for value in (go, yield_, signal, native_yield))
                and not go & yield_ and signal == go | yield_ and native_yield == yield_
                and integer(row.get("yieldRespectsPriority"), 0, 255) and "sourceLane" in row,
                "generated and active signal masks disagree or are unread")
        masks[ref] = (row["kind"], go, yield_, row["yieldRespectsPriority"])
    kinds = {value[0] for value in masks.values()}
    if change["operation"] == TLE_BOOTSTRAP:
        predicate = _phase_masks(plan, TLE_BOOTSTRAP, False)
    elif change["operation"] == "protectedTurn":
        predicate = "CentreTurn" in kinds and (
            not change["enabled"] or not protected_left_failures(plan, data.get("concurrentGreen")))
    else:
        predicate = "Crosswalk" in kinds and (exclusive_pedestrian_effect(plan) if change["enabled"] else ped == 0)
    return persisted, (groups, ped, timings, movements, curves, masks, bool(predicate))


def match_curve(first, second):
    return all(close(a, b) for a, b in zip(first, second))


def same_dispatch_movements(dispatch, saved, operation):
    """The saved plan covers every movement of the application. Its phases may differ once a later approved
    TLE step changed the same junction, so the requested effect is judged on the saved and reloaded plans.

    A later approved lane step also renumbers lanes and drops vehicle movements. A pedestrian phase outlives that
    as long as every crossing is still there and no movement is new; a vehicle phase must be applied again."""
    plans = [obj(data.get("generatedPhasePlan")) for data in (dispatch, saved)]
    covered = [_phase_coverage(plan.get("movements")) for plan in plans]
    if None in covered or covered[0] == covered[1] or operation != "exclusivePedestrian":
        return covered[0] is not None and covered[0] == covered[1]
    (old, old_curves), (new, new_curves) = (signal_movements(obj(impact), plan) for impact, plan in
                                            zip((dispatch.get("impact"), saved.get("phaseImpact")), plans))
    kept = [unique((key for key, row in old.items() if row["kind"] == move["kind"]
                    and match_curve(old_curves[key], new_curves[ref])),
                   "saved signal movement is new or ambiguous against the original application") for ref, move in new.items()]
    return len(set(kept)) == len(kept) and {key for key, row in old.items() if row["kind"] == "Crosswalk"} <= set(kept)


def requested_signal_configuration(config, change):
    operation = change["operation"]
    if operation == TLE_BOOTSTRAP:
        return (config.get("pattern") == "PermittedTurns" and config.get("pedestrianMode") == "WithTraffic"
                and config.get("patternFlags") == 16 and config.get("mode") == 2**32 - 1)
    field, on, off = (("pattern", "ProtectedTurns", "PermittedTurns") if operation == "protectedTurn" else
                      ("pedestrianMode", "Exclusive", "WithTraffic"))
    return config.get(field) == (on if change["enabled"] else off)


def compare_signals(before, after, nodes, arms, change, dispatch, expect=None):
    require(before.get("tleVersion") == after.get("tleVersion"), "TLE version changed at reload")
    # Keep a verified configured value visible if new generated evidence cannot be read.
    persisted = []
    for data in (before, after):
        config = obj(data.get("phaseConfiguration"))
        weak = obj(data.get("configuration"))
        if not config or not isinstance(config.get("pattern"), str) or not isinstance(config.get("pedestrianMode"), str):
            persisted = []
            break
        require(config.get("pattern") == weak.get("pattern") and config.get("pedestrianMode") == weak.get("pedestrianMode"),
                "native persisted signal configuration is inconsistent")
        persisted.append((config, requested_signal_configuration(config, change)))
    persistence = (compare_expectation(*persisted) if persisted and requested_signal_configuration(obj(dispatch.get("observed")), change)
                   else "UNVERIFIED")
    try:
        if change["operation"] == TLE_BOOTSTRAP:
            require(expect is not None and control_state({"status": "OK", "data": before}, expect) == "built",
                    "first preset acceptance requires its original approved baseline, exact impact and generated effects")
        require(same_dispatch_movements(dispatch, before, change["operation"]),
                "saved signal movement inventory differs from the original successful native application")
        (_, first), (_, second) = (signal_signature(data, node, mapping, change)
                                    for data, node, mapping in zip((before, after), nodes, arms))
        old_m, new_m = first[3], second[3]
        old_c, new_c = first[4], second[4]
        moves = {ref: unique((old_ref for old_ref, row in old_m.items()
                              if row["kind"] == move["kind"] and match_curve(old_c[old_ref], new_c[ref])),
                             "reloaded signal movement geometry and kind are missing or ambiguous")
                 for ref, move in new_m.items()}
        require(len(moves) == len(old_m) and set(moves.values()) == old_m.keys(),
                "generated signal movements do not form a one-to-one match")
        # Source lanes belong to the roads, not to the junction, so the junction geometry never lists them. The matched
        # curves already start at the same points; movements that shared one source lane must still share one.
        sources = {}
        for ref, old_ref in moves.items():
            new_source, old_source = new_m[ref]["sourceLane"], old_m[old_ref]["sourceLane"]
            if new_source is None or old_source is None:
                require(new_source is old_source, "signal source-lane relation changed or is unverified")
            else:
                require(sources.setdefault(entity(new_source), entity(old_source)) == entity(old_source),
                        "signal source-lane relation changed or is unverified")
        require(len(set(sources.values())) == len(sources), "signal source-lane relation changed or is unverified")
        canonical_masks = {old_ref: second[5][ref] for ref, old_ref in moves.items()}
        return persistence, compare_expectation(((*first[:3], first[5]), first[-1]),
                                                ((*second[:3], canonical_masks), second[-1])), None
    except (TypeError, ValueError) as exc:
        return persistence, "UNVERIFIED", str(exc)


def verify(order, op_id, saved, reloaded):
    """Compare one original applied operation with independently reloaded native observations."""
    result = {"status": "UNVERIFIED", "op_id": op_id, "persisted": "UNVERIFIED", "effective": "UNVERIFIED"}
    try:
        step = unique((step for step in rows(obj(order), "steps") if step.get("op_id") == op_id),
                      "work-order step missing or ambiguous")
        expect, old, new, result["checkpoint"] = qualify(order, step, obj(saved), obj(reloaded))
        mode = result["checkpoint"]["isolation_mode"]
        target, (before, after), arms = bind_geometry(saved, reloaded, expect, old, new, mode)
        result["node_map"] = {"saved": expect["node"], "reloaded": target}
        result["arm_map"] = [{"saved": saved_id, "reloaded": reloaded_id} for reloaded_id, saved_id in sorted(arms[1].items())]
        dispatch = obj(step["result"]["response"]["body"].get("data"))
        if expect["control"] == "lanes":
            preview = obj(step["result"].get("traffic_preview")).get("body")
            result["persisted"], result["effective"] = compare_lanes(before, after, arms, expect["changes"], dispatch, preview)
        else:
            before = get_data(saved, old, "signals", expect["node"], mode)
            after = get_data(reloaded, new, "signals", target, mode)
            result["persisted"], result["effective"], reason = compare_signals(
                before, after, (expect["node"], target), arms, expect["changes"], dispatch, expect)
            if reason:
                result["reason"] = reason
    except (ValueError, TypeError, OverflowError, KeyError) as exc:
        result["reason"] = str(exc)
        return result
    states = {result["persisted"], result["effective"]}
    if states == {"MATCH"}:
        result["status"] = "VERIFIED"
    elif "MISMATCH" in states:
        result["status"] = "MISMATCH"
    if states != {"MATCH"} and "reason" not in result:
        result["reason"] = "saved or reloaded native behavior does not prove the original work-order effect"
    return result


def native_file(path):
    """Unwrap a saved bridge_guard reply; next_feed already stores the native body itself."""
    value = json.loads(path.read_bytes())
    if isinstance(value, dict) and value.keys() >= {"status", "body"}:  # the command line also stores the authorization
        require(value["status"] == 200, f"{path.name} is not a successful native reply")
        value = json.loads(value["body"])
    require(isinstance(value, dict), f"{path.name} is not a native object")
    return value


def evidence_folder(folder):
    packet = {key: native_file(folder / f"{key}.json") for key in ("state_before", "state_after", "saves", "road_graph")}
    junctions = {kind: {} for kind in ("lanes", "signals")}
    for kind, found in junctions.items():
        for path in sorted(folder.glob(f"{kind}-*.json")):
            body = native_file(path)
            require(body.get("node") not in found, f"two {kind} files of one junction in {folder.name}")
            found[body.get("node")] = body
    return packet, junctions


def load_evidence(order, op_id, saved, reloaded):
    """A side is one packet file, or a folder of native files covering several junctions."""
    if not saved.is_dir() or not reloaded.is_dir():
        require(not saved.is_dir() and not reloaded.is_dir(), "give two evidence files or two evidence folders")
        return load_json(saved), load_json(reloaded)
    step = unique((step for step in rows(obj(order), "steps") if step.get("op_id") == op_id), "work-order step missing or ambiguous")
    (first, old), (second, new) = evidence_folder(saved), evidence_folder(reloaded)
    node = entity(obj(step.get("expect")).get("node"))
    at = position(obj(graph(first)[1].get(node)).get("position"))
    target = unique((key for key, row in graph(second)[1].items() if close(at, position(row.get("position")))),
                    "reloaded junction location is missing or ambiguous")
    for packet, junctions, key in ((first, old, node), (second, new, target)):
        packet.update({kind: found[key] for kind, found in junctions.items() if key in found})
    return first, second


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wo", type=Path, required=True)
    parser.add_argument("--op", required=True)
    parser.add_argument("--saved", type=Path, required=True, help="保存时的证据文件，或存放原生读数的文件夹")
    parser.add_argument("--reloaded", type=Path, required=True, help="重载后的证据文件或文件夹")
    args = parser.parse_args(argv)
    try:
        order = load_json(args.wo)
        result = verify(order, args.op, *load_evidence(order, args.op, args.saved, args.reloaded))
    except (OSError, ValueError, TypeError) as exc:
        result = {"status": "UNVERIFIED", "op_id": args.op, "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
