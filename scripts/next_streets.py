#!/usr/bin/env python3
"""SeaRoc Next offline street catalogue and junction design."""
from __future__ import annotations

import argparse
from collections import Counter
from itertools import combinations, pairwise
import json
from math import isfinite
from pathlib import Path
import re
from typing import Any

import city_plan
from _common import load_json, segments_intersect


ADDON_BITS = {
    name: 1 << position
    for position, name in enumerate(("HasUndergroundWaterPipes", "HasUndergroundElectricityCable",
                                    "RequiresUpgradeForElectricity", "GeneratesTrafficLights",
                                    "GeneratesZoningBlocks", "GrassLeft", "GrassRight", "GrassCenter",
                                    "TreesLeft", "TreesRight", "TreesCenter"))
}
ROAD_CATEGORIES = dict(zip(("Highway", "PublicTransport", "Train", "Tram", "Subway", "Gravel", "Tiled",
                            "RaisedSidewalk", "Fence", "Pathway"), (1 << bit for bit in range(10))))
ROAD_CATEGORIES["Road"] = 0
GROUP_PREFIX = "RoadBuilder.LaneGroups."
SIDES = ("left", "right", "both")
DRIVING_USES = {"general", "transit", "freight", "tram_shared", "bike"}
VERSIONED_ENTITY = re.compile(r"[1-9][0-9]*:[1-9][0-9]*")


def profile(key, name, slots, zoning_off, fallback, differences, *, width, trees="none", parking="none"):
    kinds = {kind for kind, _, _ in slots}
    return {
        "id": key, "name": name, "design_version": 1, "width_m": width, "slots_left_to_right": [
            {"use": kind, "direction": direction, "width_m": meters} for kind, direction, meters in slots
        ],
        "walking": "sidewalk" in kinds, "cycling": "bike" in kinds,
        "parking": parking, "surface": "asphalt", "trees": trees,
        "utilities_intent": {"water": "carry", "sewage": "carry", "electricity": "carry"},
        "zones_off": zoning_off, "side_reference": "from_to",
        "native_alternative": {"prefab": fallback, "differences": differences},
    }


WALK3 = ("sidewalk", "none", 3)
WALK4 = ("sidewalk", "none", 4)
PARK = ("parking", "none", 2)
BACK = ("general", "backward", 3)
FORWARD = ("general", "forward", 3)
BIKE_BACK = ("bike", "backward", 2)
BIKE_FORWARD = ("bike", "forward", 2)
PROFILES = [
    profile("residential", "居住慢街", [WALK3, PARK, BACK, FORWARD, PARK, WALK3], "none",
            "Small Road", ["车速、停车断面与树带须分别核实"], width=16, parking="both", trees="both"),
    profile("school", "学校街", [WALK3, BIKE_BACK, BACK, FORWARD, BIKE_FORWARD, WALK3], "both",
            "Small Road", ["保留人行与双向通行，自行车道和校门缓冲另作设计"], width=16, trees="both"),
    profile("commercial", "沿街商业", [WALK4, PARK, BACK, BACK, FORWARD, FORWARD, PARK, WALK4], "none",
            "Medium Road", ["不能假定相同的停车侧、步道净宽或树带"], width=24, parking="both", trees="both"),
    profile("transit", "公交走廊", [WALK3, ("transit", "backward", 3), BACK, BACK,
                                      FORWARD, FORWARD, ("transit", "forward", 3), WALK3], "both",
            "Medium Road", ["替代采用普通车道，另议已支持的 busLane 升级，不等效增加车道"], width=24),
    profile("freight", "港区重载", [("sidewalk", "none", 5), ("general", "backward", 4),
                                      ("general", "backward", 4), ("median", "none", 6),
                                      ("general", "forward", 4), ("general", "forward", 4),
                                      ("sidewalk", "none", 5)], "both",
            "Large Road Divided", ["有实体分隔的原生替代会改变转向、入口和车道数，非货车专属"], width=32),
    profile("waterfront", "滨水景观", [WALK4, BIKE_BACK, BACK, BACK, FORWARD, FORWARD, BIKE_FORWARD, WALK4],
            "right", "QuayMedium", ["设计将右侧作为水侧；替代的行人面、挡墙、高程和骑行各自核实"],
            width=24, trees="left"),
]


def flag_bits(value, names):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        options = [option.strip() for option in value.split(",")]
        if all(option in names for option in options):
            return sum(names[option] for option in set(options))
        if value.strip().isdecimal():
            return int(value)
    return None


def finite_number(value):
    return type(value) in (int, float) and isfinite(value)


def requested_width(options, key):
    value = options.get(key)
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+)?m", value):
        return None
    width = float(value[:-1])
    return width if isfinite(width) and width > 0 else None


def lane_from_config(lane, position):
    group, section = lane.get("GroupPrefabName") or None, lane.get("SectionPrefabName") or None
    options, invert = lane.get("GroupOptions"), lane.get("Invert")
    if (any(name is not None and not isinstance(name, str) for name in (group, section))
            or not (group or section) or not isinstance(options, dict) or type(invert) is not bool):
        raise ValueError(f"invalid lane slot {position}")
    if any(value is not None and not isinstance(value, str) for value in options.values()):
        raise ValueError(f"invalid GroupOptions in slot {position}")
    kind, width, direction = None, None, None
    options_folded = {key.casefold(): value for key, value in options.items()}
    parking, cycling = None, None
    if not section and group == GROUP_PREFIX + "CarGroupPrefab":
        kind = {"": "general", "transport": "transit", "tram": "tram_shared"}.get(
            (options_folded.get("transport option") or "").casefold())
        width = requested_width(options_folded, "lane width")
        if kind:
            two_way = bool(options_folded.get("two-way")) and options_folded["two-way"] != "0"
            direction = "both" if two_way else "backward" if invert else "forward"
    if not section and group == GROUP_PREFIX + "SidewalkGroupPrefab":
        kind, width, direction = "sidewalk", requested_width(options_folded, "width"), "none"
        extras = (options_folded.get("parking") or "").upper()
        parking = (extras == "P") if extras in ("", "P", "B", "H") else None
        cycling = (extras == "B") if extras in ("", "P", "B", "H") else None
    if not section and group == GROUP_PREFIX + "ParkingGroupPrefab":
        kind, direction, parking = "parking", "none", True
    if not section and group == GROUP_PREFIX + "MedianGroupPrefab":
        kind, width, direction = "median", requested_width(options_folded, "median width"), "none"
    if not section and group in {GROUP_PREFIX + name for name in ("ShoulderGroupPrefab", "EmptyGroupPrefab")}:
        kind = "shoulder" if group.endswith("ShoulderGroupPrefab") else "empty"
        width, direction = requested_width(options_folded, "lane width"), "none"
    return {"position": position, "section_prefab": section, "group_prefab": group, "options": options,
            "invert": invert, "use": kind, "direction": direction, "requested_width_m": width,
            "parking": parking, "cycling": cycling}


def road_builder_config(raw):
    if not isinstance(raw, dict) or raw.get("Type") != "RoadConfig":
        raise ValueError("expected Road Builder RoadConfig")
    if raw.get("Version") != 5 or type(raw.get("Version")) is not int:
        raise ValueError("RoadConfig version other than the verified local format 5")
    if any(not isinstance(raw.get(key), str) or not raw[key].strip() for key in ("ID", "Name")):
        raise ValueError("RoadConfig requires ID and Name")
    rows = raw.get("Lanes")
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("RoadConfig requires a non-empty Lanes array")
    addons = flag_bits(raw.get("Addons"), ADDON_BITS)
    category = flag_bits(raw.get("Category"), ROAD_CATEGORIES)
    slots = [lane_from_config(row, i) for i, row in enumerate(rows, 1)]
    return {
        "id": raw["ID"], "name": raw["Name"], "original_id": raw.get("OriginalID"), "version": raw["Version"],
        "speed_limit_config": raw.get("SpeedLimit"), "max_slope_steepness_config": raw.get("MaxSlopeSteepness"),
        "category_config": raw.get("Category"), "addons_config": raw.get("Addons"),
        "category_mask": category, "addons_mask": addons, "slots": slots,
        "pavement_config": {0: "asphalt", 32: "gravel", 64: "tiled"}.get(category),
        "utility_configuration": None if addons is None else {
            "underground_water_pipes": bool(addons & ADDON_BITS["HasUndergroundWaterPipes"]),
            "underground_electricity_cable": bool(addons & ADDON_BITS["HasUndergroundElectricityCable"]),
            "electricity_requires_upgrade": bool(addons & ADDON_BITS["RequiresUpgradeForElectricity"]),
            "sewage_connectivity": None,
        },
        "zones_generated": None if addons is None else bool(addons & ADDON_BITS["GeneratesZoningBlocks"]),
        "trees_config": None if addons is None else [
            side for side in ("left", "right", "center") if addons & ADDON_BITS[f"Trees{side.title()}"]
        ],
    }


def read_catalogue(path):
    paths = sorted(path.glob("*.json")) if path.is_dir() else [path]
    entries, errors, excluded = [], [], []
    for file in paths:
        try:
            raw = load_json(str(file))
            if isinstance(raw, dict) and raw.get("Type") in ("TrackConfig", "PathConfig", "FenceConfig"):
                excluded.append({"file": file.name, "type": raw["Type"]})
                continue
            entries.append({**road_builder_config(raw), "file": file.name})
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append({"file": file.name, "error": str(exc)})
    id_counts = Counter(row["id"] for row in entries)
    repeats = {key for key, count in id_counts.items() if count > 1}
    errors.extend({"file": entry["file"], "error": "duplicate RoadConfig ID"}
                  for entry in entries if entry["id"] in repeats)
    return [entry for entry in entries if entry["id"] not in repeats], errors, excluded


def compare_config(profile_row, config, prefab):
    """Compare configured slots separately from the resulting in-game road width."""
    design, configured = profile_row["slots_left_to_right"], config["slots"]
    differences, unknown = [], []
    if len(design) != len(configured):
        differences.append("slot_count")
    for expected, actual in zip(design, configured):
        for field, found in (("use", actual["use"]), ("direction", actual["direction"]),
                             ("width_m", actual["requested_width_m"])):
            ref = f"slot_{actual['position']}.{field}"
            if found is None:
                unknown.append(ref)
            elif expected[field] != found:
                differences.append(ref)
    network = prefab.get("network") or {}
    width = network.get("width") if prefab.get("name") == config["id"] else None
    if not finite_number(width) or width <= 0:
        unknown.append("resolved_road_width_m")
    elif abs(profile_row["width_m"] - width) > .01:
        differences.append("resolved_road_width_m")
    if config["pavement_config"] is None:
        unknown.append("pavement_config")
    elif profile_row["surface"] != config["pavement_config"]:
        differences.append("pavement_config")
    status = "CONFIG_MISMATCH" if differences else "CONFIG_UNRESOLVED" if unknown else "SECTION_COMPARISON_MATCH"
    return {"id": config["id"], "name": config["name"], "status": status,
            "differences": differences, "unknown": unknown}


def catalogue(cards, configs, prefabs):
    result = []
    for card in cards:
        row = {**card, "native_alternative": dict(card["native_alternative"])}
        native = row["native_alternative"]
        exact = prefabs.get(native["prefab"], {})
        width = (exact.get("network") or {}).get("width") if exact.get("name") == native["prefab"] else None
        native["reported_width_m"] = width if finite_number(width) and width > 0 else None
        native["status"] = "PREFAB_WIDTH_READ" if native["reported_width_m"] is not None else "CATALOGUE_SUGGESTION"
        candidates = [compare_config(row, config, prefabs.get(config["id"], {})) for config in configs]
        row["road_builder_matches"] = sorted(candidates, key=lambda entry: (
            len(entry["differences"]), len(entry["unknown"]), entry["name"], entry["id"]))
        result.append(row)
    return result


def token(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid {field}")
    return value


def entity(value, field):
    if not VERSIONED_ENTITY.fullmatch(token(value, field)):
        raise ValueError(f"{field} requires index:version")
    return value


def row_list(container, field):
    rows = container.get(field, [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{field} must be an array of objects")
    return rows


def indexed(rows, label):
    index = {token(row.get("id"), label): row for row in rows}
    if len(index) != len(rows):
        raise ValueError(f"duplicate {label}")
    return index


def approach_rows(data):
    approaches = indexed(row_list(data, "approaches"), "approach id")
    for key, row in approaches.items():
        if not finite_number(row.get("bearing")) or not 0 <= row["bearing"] < 360:
            raise ValueError(f"invalid bearing for {key}")
        entity(row.get("road"), f"road on {key}")
        for field in ("incoming", "outgoing"):
            lanes = row.get(field)
            if not isinstance(lanes, list) or any(not isinstance(use, str) or use not in DRIVING_USES for use in lanes):
                raise ValueError(f"invalid ordered {field} lanes on {key}")
    return approaches


def lane_key(ref, approaches, direction):
    if not isinstance(ref, dict) or not isinstance(ref.get("approach"), str):
        raise ValueError(f"missing {direction} approach")
    leg_id, ordinal, use = ref["approach"], ref.get("lane"), ref.get("use")
    lanes = approaches.get(leg_id, {}).get(direction, [])
    if type(ordinal) is not int or not 1 <= ordinal <= len(lanes) or use != lanes[ordinal - 1]:
        raise ValueError(f"unresolved {direction} lane on {leg_id}")
    return leg_id, ordinal, use


def movement_key(movement, approaches):
    if movement.get("kind") == "crosswalk":
        leg = movement.get("approach")
        if not isinstance(leg, str) or leg not in approaches:
            raise ValueError("unresolved crosswalk")
        return ("crosswalk", leg)
    if movement.get("kind") != "vehicle":
        raise ValueError("unknown movement kind")
    inbound = lane_key(movement.get("from"), approaches, "incoming")
    outbound = lane_key(movement.get("to"), approaches, "outgoing")
    if inbound[0] == outbound[0]:
        raise ValueError("U-turn needs a separate design")
    if inbound[2] != outbound[2] and {inbound[2], outbound[2]} - {"general", "transit", "freight", "tram_shared"}:
        raise ValueError("incompatible lane uses")
    return ("vehicle", inbound, outbound)


def turn_direction(key, approaches):
    if key[0] == "crosswalk":
        return "crosswalk"
    inbound, outbound = approaches[key[1][0]]["bearing"], approaches[key[2][0]]["bearing"]
    # Bearings point away from the junction. Reverse the entry leg to get driver heading.
    angle = (outbound - inbound) % 360 - 180
    if abs(angle) > 150:
        return "reverse_or_acute"
    if abs(angle) <= 30:
        return "straight"
    return "right" if angle > 0 else "left"


def paths_conflict(a, b):
    if not a or not b:
        return None
    # Treat a touch or shared section as a conflict as well as a proper crossing.
    def on_segment(point, start, end):
        cross = (point[0] - start[0]) * (end[1] - start[1]) - (point[1] - start[1]) * (end[0] - start[0])
        return abs(cross) < 1e-8 and all(min(x, y) <= p <= max(x, y) for p, x, y in zip(point, start, end))

    return any(segments_intersect(p, q, r, s) or on_segment(p, r, s) or on_segment(q, r, s)
               or on_segment(r, p, q) or on_segment(s, p, q)
               for p, q in pairwise(a) for r, s in pairwise(b))


def conflict_kind(left, right, left_key, right_key):
    if left_key[0] == right_key[0] == "vehicle" and left_key[2] == right_key[2]:
        return "SAME_EXIT_LANE"
    result = paths_conflict(left.get("path"), right.get("path"))
    return "PATH_CONFLICT" if result else "PATH_UNVERIFIED" if result is None else None


def phase_rows(phases, movements):
    for phase_id, phase in phases.items():
        serves = phase.get("serves")
        if (not isinstance(serves, list) or not serves
                or any(not isinstance(ref, str) or ref not in movements for ref in serves)
                or len(serves) != len(set(serves))):
            raise ValueError(f"unresolved or repeated movement in phase {phase_id}")
        if any(not finite_number(phase.get(field)) or phase[field] <= 0 for field in ("green_s", "clearance_s")):
            raise ValueError(f"invalid design timing for {phase_id}")
        yield phase_id, serves, phase["green_s"], phase["clearance_s"]


def phase_status(movements, keys, phases):
    findings = []
    covered = set()
    for phase_id, serves, _, _ in phase_rows(phases, movements):
        covered.update(serves)
        for left, right in combinations(serves, 2):
            reason = conflict_kind(movements[left], movements[right], keys[left], keys[right])
            if reason:
                findings.append({"phase": phase_id, "movements": [left, right], "reason": reason})
    return findings, sorted(movements.keys() - covered)


def same_scope(design, readback):
    scope = ("save_id", "load_generation", "network_revision", "node")
    return all(type(readback.get(field)) is type(design[field]) and readback[field] == design[field] for field in scope)


def compare_readback(design, approaches, keys, phases, readback):
    if readback is None:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["normalised Traffic/TLE export"]}
    if not same_scope(design, readback) or approach_rows(readback) != approaches:
        return {"status": "TOPOLOGY_CHANGED_OR_UNBOUND"}
    if (readback.get("source") not in ("export", "manual") or readback.get("scope_complete") is not True
            or not city_plan._is_text(readback.get("source_ref")) or type(readback.get("observed_frame")) is not int
            or readback["observed_frame"] < 0):
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["provenance, frame or complete local export"]}
    if "movements" not in readback:
        return {"status": "UNOBSERVABLE_MANUAL_CHECK", "missing": ["movement inventory"]}
    observed = indexed(row_list(readback, "movements"), "readback movement id")
    observed_keys = {key: movement_key(movement, approaches) for key, movement in observed.items()}
    actual = set(observed_keys.values())
    if len(actual) != len(observed_keys):
        raise ValueError("duplicate semantic readback movement")
    observed_phases = indexed(row_list(readback, "phases"), "readback phase id")
    planned = set(keys.values())
    missing, extra = planned - actual, actual - planned

    # Compare ordered phases by semantic movements, independent of temporary entity or export IDs.
    def phases_by_movement(index, mapping):
        return [(frozenset(mapping[item] for item in serves), green, clearance)
                for _, serves, green, clearance in phase_rows(index, mapping)]

    phases_differ = phases_by_movement(phases, keys) != phases_by_movement(observed_phases, observed_keys)
    return {"status": "DESIGN_DIFFERS" if missing or extra or phases_differ else "DESIGN_MATCH",
            "traffic_missing": sorted(key for key in missing if key[0] == "vehicle"),
            "traffic_extra": sorted(key for key in extra if key[0] == "vehicle"),
            "crosswalk_missing": sorted(key[1] for key in missing if key[0] == "crosswalk"),
            "crosswalk_extra": sorted(key[1] for key in extra if key[0] == "crosswalk"),
            "tle_phases_differ": phases_differ}


def native_upgrades(design):
    rows = row_list(design, "zones_off")
    output = []
    for key, row in indexed(rows, "zonesOff id").items():
        segments, side, phase = row.get("segments"), row.get("side"), row.get("phase")
        if (side not in SIDES or type(phase) is not int or phase <= 0 or not city_plan._is_segments(segments)
                or any(seg["from"] == seg["to"] for seg in segments)):
            raise ValueError(f"invalid existing-road zonesOff proposal {key}")
        retained = row.get("include_upgrades", [])
        names = {*city_plan.UPGRADE_NAMES, *city_plan.UPGRADE_NAMES_NEW} - {"zonesOff"}
        if (not isinstance(retained, list) or any(not isinstance(name, str) or name not in names for name in retained)
                or len(retained) != len(set(retained))):
            raise ValueError(f"invalid companion upgrades for {key}")
        output.append({"id": key, "phase": phase, "segments": [
            {field: seg[field] for field in ("prefab", "from", "to", "controls", "y", "native") if field in seg}
            for seg in segments], "upgrades": ["zonesOff", *retained], "side": side})
    return output


def design_report(design, readback):
    upgrades = native_upgrades(design)
    result = {"native_plan_fragment": {"upgrades": upgrades, "junctions": []}, "junction_design": None}
    junction = design.get("junction")
    if junction is None:
        if readback is not None:
            raise ValueError("readback requires a junction design")
        return result
    for field in ("save_id", "network_revision"):
        token(junction.get(field), field)
    entity(junction.get("node"), "node")
    if type(junction.get("load_generation")) is not int or junction["load_generation"] < 1:
        raise ValueError("invalid load_generation")
    approaches = approach_rows(junction)
    if len(approaches) < 3 or len({row["road"] for row in approaches.values()}) != len(approaches):
        raise ValueError("junction requires at least three distinct roads")
    if len({row["bearing"] for row in approaches.values()}) != len(approaches):
        raise ValueError("junction approaches must have distinct bearings")
    movements = indexed(row_list(junction, "movements"), "movement id")
    keys = {key: movement_key(movement, approaches) for key, movement in movements.items()}
    if len(set(keys.values())) != len(keys):
        raise ValueError("duplicate semantic movement")
    for movement in movements.values():
        path = movement.get("path")
        if path is not None and (not isinstance(path, list) or len(path) < 2 or not all(map(city_plan._is_xz, path))
                                 or any(a == b for a, b in pairwise(path))):
            raise ValueError(f"invalid path for {movement['id']}")
    phases = indexed(row_list(junction, "phases"), "phase id")
    mods = junction.get("mods", [])
    if not isinstance(mods, list) or any(mod not in ("Traffic", "TLE", "TTE") for mod in mods):
        raise ValueError("unknown mod in design")
    custom_lanes = "Traffic" in mods
    if "TLE" in mods and "TTE" in mods:
        raise ValueError("TLE and TTE both own signals")
    if phases and "TLE" not in mods:
        raise ValueError("custom phases require TLE as the signal owner")
    native = junction.get("native")
    if native is not None:
        if not isinstance(native, dict):
            raise ValueError("native junction proposal requires an object")
        native_id, phase, mode, control = native.get("id"), native.get("phase"), native.get("mode"), native.get("approaches")
        if (not city_plan._is_xz(junction.get("at")) or type(phase) is not int or phase <= 0
                or mode not in (None, *city_plan.JUNCTION_MODES) or (control is not None and not city_plan._is_approaches(control))
                or (mode is None and control is None)):
            raise ValueError("invalid native junction proposal")
        if mode is not None and ("TLE" in mods or "TTE" in mods):
            raise ValueError("native and custom signals both requested on the junction")
        if custom_lanes and any(row.get("ban") is not None for row in control or []):
            raise ValueError("native turn bans and Traffic both requested on the junction")
        crosswalk_legs = {key[1] for key in keys.values() if key[0] == "crosswalk"}
        for row in control or []:
            matching = [leg for leg, approach in approaches.items()
                        if city_plan._off(row["bearing"], approach["bearing"]) <= city_plan.APPROACH_DEG]
            if len(matching) != 1:
                raise ValueError("native control does not identify a unique approach")
            if row.get("crosswalk") == "remove" and matching[0] in crosswalk_legs:
                raise ValueError("native removal conflicts with a crossing in the design")
        if control and any(city_plan._off(a["bearing"], b["bearing"]) <= city_plan.APPROACH_DEG
                           for a, b in combinations(control, 2)):
            raise ValueError("native junction control lists duplicate approaches")
        result["native_plan_fragment"]["junctions"].append({
            "id": token(native_id, "native junction id"), "phase": phase, "at": junction["at"],
            **({"mode": mode} if mode is not None else {}),
            **({"approaches": control} if control is not None else {}),
        })
    conflicts, uncovered = phase_status(movements, keys, phases)
    result["junction_design"] = {
        "integration": "DESIGN_ONLY",
        "traffic_lane_intent": [{**row, "turn": turn_direction(keys[key], approaches)}
                                for key, row in movements.items() if custom_lanes and keys[key][0] == "vehicle"],
        "pedestrian_intent": [row for key, row in movements.items() if keys[key][0] == "crosswalk"],
        "tle_phase_intent": list(phases.values()), "phase_findings": conflicts,
        "paths_unverified": [key for key, movement in movements.items() if movement.get("path") is None],
        "unserved_movements": uncovered if phases else [],
        "readback": compare_readback(junction, approaches, keys, phases, readback),
    }
    return result


def demo_design():
    return {"junction": {
        "save_id": "demo", "load_generation": 1, "network_revision": "demo-network", "node": "1:1",
        "mods": ["Traffic", "TLE"],
        "approaches": [
            {"id": leg, "road": f"{index}:1", "bearing": bearing, "incoming": ["general"], "outgoing": ["general"]}
            for index, (leg, bearing) in enumerate((("N", 0), ("E", 90), ("S", 180), ("W", 270)), 2)
        ],
        "movements": [
            {"id": f"{source}{target}", "kind": "vehicle", "from": {"approach": source, "lane": 1, "use": "general"},
             "to": {"approach": target, "lane": 1, "use": "general"}, "path": path}
            for source, target, path in (("N", "S", [[-1, 5], [-1, -5]]), ("S", "N", [[1, -5], [1, 5]]),
                                         ("E", "W", [[5, 1], [-5, 1]]), ("W", "E", [[-5, -1], [5, -1]]),
                                         ("N", "E", [[-1, 5], [-1, 2], [1, -1], [5, -1]]))
        ] + [{"id": "walkN", "kind": "crosswalk", "approach": "N", "path": [[-3, 4], [3, 4]]}],
        "phases": [{"id": "NS", "serves": ["NS", "SN"], "green_s": 18, "clearance_s": 3},
                   {"id": "EW", "serves": ["EW", "WE"], "green_s": 18, "clearance_s": 3},
                   {"id": "protected_N_left", "serves": ["NE"], "green_s": 9, "clearance_s": 3},
                   {"id": "pedestrian", "serves": ["walkN"], "green_s": 12, "clearance_s": 3}],
    }}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--demo", action="store_true", help="include a synthetic Traffic/TLE design")
    parser.add_argument("--road-builder", type=Path, help="Road Builder exported JSON file or copied configuration directory")
    parser.add_argument("--prefabs", type=Path, help="saved prefab_info output")
    parser.add_argument("--design", type=Path, help="offline design JSON")
    parser.add_argument("--readback", type=Path, help="normalised offline Traffic/TLE evidence")
    parser.add_argument("--out", type=Path, required=True, help="new report JSON file")
    args = parser.parse_args(argv)
    if args.demo and args.design:
        parser.error("--demo and --design are alternatives")
    try:
        if args.road_builder and args.road_builder.is_dir() and args.out.resolve().is_relative_to(args.road_builder.resolve()):
            raise ValueError("place the report outside the Road Builder input directory")
        configs, errors, excluded = read_catalogue(args.road_builder) if args.road_builder else ([], [], [])
        prefabs = load_json(str(args.prefabs)) if args.prefabs else {}
        design = demo_design() if args.demo else load_json(str(args.design)) if args.design else {}
        readback = load_json(str(args.readback)) if args.readback else None
        if (not isinstance(design, dict) or (readback is not None and not isinstance(readback, dict))
                or not isinstance(prefabs, dict) or any(not isinstance(value, dict)
                                                       for value in prefabs.values())):
            raise ValueError("design, readback and prefab evidence require JSON objects")
        report = {"schema_version": 1, "scope": "OFFLINE_PLANNING", "synthetic_demo": args.demo,
                  "profiles": catalogue(PROFILES, configs, prefabs),
                  "road_builder_catalogue": configs, "road_builder_errors": errors, "excluded_configs": excluded,
                  **design_report(design, readback)}
        with args.out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except (OSError, UnicodeError, ValueError, AttributeError) as exc:
        parser.exit(2, f"{exc}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
