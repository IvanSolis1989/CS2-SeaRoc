#!/usr/bin/env python3
"""Small read-only city observations. No simulation control, full capture or admission."""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from functools import partial
from typing import Any, Callable

import bridge_guard
import city_facts
import source_contract as sc
from _common import dump_json, load_json
from capture_snapshot import CaptureError, guarded_fetch


KIND = "running_city_observation"
ROLE = "snapshot-analyst"
SECTIONS = ("weather", "traffic", "people", "utilities", "tools")
MAX_PRIOR = 8
NATIVE_FRAME_ENDPOINT = "/city/facts"  # The .13 bridge attaches a simulation frame to this response.

# Source fields and their types. Keep the bridge's field names and units.
FACTS = {
    "weather": ("climate", "temperature precipitation cloudiness season prevailingWind averageSurfaceWind"),
    "traffic": ("traffic", "drivingVehicles stoppedVehicles roadsWithQueue longestQueueMeters flowPercentByPeriod"),
    "people": ("population", "population movedIn movedAway"),
    "electricity": ("electricity", "production consumption fulfilledConsumption unitsPerMegawatt buildingsWithoutPower"),
    "water": ("water", "freshCapacity freshConsumption freshFulfilledConsumption sewageCapacity sewageConsumption "
                      "sewageFulfilledConsumption buildingsWithoutWater buildingsWithSewageBackup"),
}
FACT_OBSERVATIONS = {
    "weather": ("weather",), "traffic": ("traffic",), "people": ("people",),
    "utilities": ("electricity", "water"),
}
FACT_NOTES = {
    "weather": "Wind directions point toward the stated bearing. 0 = +z (north), 90 = +x (east).",
    "traffic": "Queue counts and lengths are current. The four flow values are the panel's daily time periods.",
    "people": "Moved-in/moved-away figures are the game's monthly population statistics. "
              "For an underway trip count, supply a versioned road or building.",
    "electricity": "Power values use the bridge's unitsPerMegawatt divisor.",
    "water": "Volumes are cubic metres per game month.",
}
FRACTIONAL_FIELDS = {"temperature", "precipitation", "cloudiness", "longestQueueMeters"}
TRAVELERS = ("pedestrian", "bicycle", "transitPassenger", "personalCar", "taxi", "deliveryTruck",
             "cargoTransport", "publicTransport", "serviceVehicle", "other")
TOOLS = ("BridgeToolSystem", "BridgeRoadToolSystem", "BridgeTransitToolSystem", "BridgeAreaToolSystem")
Fetch = Callable[[str, dict[str, Any]], dict[str, Any]]
fetch_observation = partial(guarded_fetch, role=ROLE)


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _text(value: Any, limit: int = 160) -> str | None:
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def _nat(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 2**63 - 1


def _number(value: Any) -> bool:
    return ((type(value) is int and -(2**63) <= value < 2**63)
            or (type(value) is float and math.isfinite(value)))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _scene(raw: dict) -> dict | None:
    simulation = _dict(raw.get("simulation"))
    session = _dict(raw.get("session"))
    identity = {key: session.get(key) for key in sc.CAPTURE_SESSION_FIELDS}
    verified, _ = sc.compare_capture_sessions(identity, identity)
    frame = simulation.get("frameIndex")
    city_name = raw.get("cityName")
    if (raw.get("cityLoaded") is not True or raw.get("isLoading") is not False
            or not isinstance(city_name, str) or not city_name.strip() or len(city_name) > 160 or not verified
            or not _nat(identity["editsSinceCheckpoint"]) or not _nat(frame)):
        return None
    return {"city_name": city_name, "identity": identity, "frame": frame,
            "game_time": _text(simulation.get("gameDateTime")),
            "paused": simulation["paused"] if type(simulation.get("paused")) is bool else None,
            "selected_speed": _fact_value("selectedSpeed", simulation.get("selectedSpeed")),
            "effective_speed": _fact_value("effectiveSpeed", simulation.get("effectiveSpeed")),
            "forced_pause": _text(simulation.get("forcedPause"))}


def _scene_issue(start: dict, end: dict) -> str | None:
    verified, different = sc.compare_capture_sessions(start["identity"], end["identity"])
    if start["city_name"] != end["city_name"] or not verified:
        return "CITY_OR_SESSION_CHANGED" if "editsSinceCheckpoint" not in different else "BRIDGE_EDITS_CHANGED"
    if end["frame"] < start["frame"]:
        return "FRAME_REGRESSED"
    return None


def _read(fetch: Fetch, path: str, **params: Any) -> tuple[dict, dict]:
    started = _utc_now()
    try:
        raw = fetch(path, params)
        error = None if isinstance(raw, dict) else "INVALID_RESPONSE"
    except bridge_guard.BridgeGuardError as exc:
        raw, error = {}, exc.code
    except (CaptureError, json.JSONDecodeError):
        raw, error = {}, "INVALID_RESPONSE"
    return _dict(raw), {"endpoint": path, "started_at": started, "finished_at": _utc_now(), "error": error}


def _source_clock(raw: dict, call: dict, start: dict, end: dict) -> dict:
    sample = {**call, "frame": None, "frame_interval": [start["frame"], end["frame"]]}
    if call["error"]:
        return sample
    if ("cityName" in raw and raw["cityName"] != start["city_name"]):
        sample["error"] = "SOURCE_CITY_MISMATCH"
    elif call["endpoint"] == NATIVE_FRAME_ENDPOINT:
        frame = raw.get("frameIndex")
        if _nat(frame) and start["frame"] <= frame <= end["frame"]:
            sample["frame"] = frame
        else:
            sample["error"] = "SOURCE_FRAME_OUTSIDE_WINDOW"
    return sample


def _fact_value(name: str, value: Any) -> Any:
    if name in {"prevailingWind", "averageSurfaceWind", "flowPercentByPeriod"}:
        keys = ("h0", "h6", "h12", "h18") if name == "flowPercentByPeriod" else ("x", "z", "speed", "towardDegrees")
        if not isinstance(value, dict):
            return None
        fields = {key: value[key] if _number(value.get(key)) else None for key in keys}
        return fields if any(part is not None for part in fields.values()) else None
    if name == "season":
        return _text(value)
    if name in FRACTIONAL_FIELDS or name in {"selectedSpeed", "effectiveSpeed"}:
        return value if _number(value) else None
    if name == "unitsPerMegawatt":
        return value if _nat(value) and value > 0 else None
    return value if _nat(value) else None


def _result(source: dict, metrics: dict, note: str, error: str | None = None) -> dict:
    failure = source["error"] or error
    if failure:
        metrics = dict.fromkeys(metrics)
    unknown = [key for key, value in metrics.items() if value is None]
    return {"status": "UNAVAILABLE" if failure or len(unknown) == len(metrics) else "PARTIAL" if unknown else "OBSERVED",
            "source": source, "metrics": metrics, "unknown_fields": unknown, "issue": failure, "note": note}


def _facts(raw: dict, source: dict, wanted: list[str], city_name: str) -> dict:
    # Validate the envelope separately so an invalid sibling cannot mask a good section.
    envelope = {**raw, "sections": {}}
    error = source["error"]
    if not error and (type(raw.get("schemaVersion")) is not int or city_facts.validate_block(envelope)
                      or raw.get("cityName") != city_name or not isinstance(raw.get("sections"), dict)):
        error = "FACTS_ENVELOPE_INVALID"
    if not error and ("stalenessWarning" not in raw or raw["stalenessWarning"] is not None):
        error = "FACTS_STALE_OR_FRESHNESS_UNKNOWN"
    source = {**source, "error": error, "game_version": _text(raw.get("gameVersion")),
              "bridge_version": _text(raw.get("bridgeVersion")), "game_time": _text(raw.get("gameDateTime")),
              "frames_since_load": _fact_value("framesSinceLoad", raw.get("framesSinceLoad"))}
    data = city_facts.sections({city_facts.BLOCK: raw}) if not error else {}
    results = {}
    for name in wanted:
        section, fields = FACTS[name]
        values = data.get(section, {})
        metrics = {field: _fact_value(field, values.get(field)) for field in fields.split()}
        issue = "FACTS_SECTION_UNAVAILABLE" if section not in data else None
        results[name] = _result({**source, "frame_interval": list(source["frame_interval"])},
                                metrics, FACT_NOTES[name], issue)
        native_error = _text(_dict(_dict(raw.get("sections")).get(section)).get("error"))
        if issue and not error and native_error is not None:
            results[name]["native_error"] = native_error
    return results


def _deadlocks(raw: dict, source: dict) -> dict:
    count = _dict(raw.get("deadlocks")).get("count")
    return _result(source, {"count": count if _nat(count) else None},
                   "Latest observed native loop count. A zero does not prove clearance in another frame.",
                   "VEHICLE_CENSUS_SCOPE_UNVERIFIED" if "area" not in raw or raw["area"] is not None else None)


def _tools(raw: dict, source: dict) -> dict:
    residue = _dict(raw.get("residue"))
    statuses = raw.get("tools")
    tools = None
    complete = False
    if isinstance(statuses, list) and statuses:
        rows = [_dict(row) for row in statuses[:len(TOOLS)]]
        tools = [{"tool": _text(row.get("tool")), "stage": _text(row.get("stage")),
                  "active": row["active"] if type(row.get("active")) is bool else None} for row in rows]
        complete = (len(statuses) == len(TOOLS) and {row["tool"] for row in tools} == set(TOOLS)
                    and all(row["stage"] is not None and row["active"] is not None for row in tools))
    metrics = {"activeTool": _text(raw.get("activeTool")), "tools": tools,
               **{key: _fact_value(key, residue.get(key)) for key in ("temp", "errorMarkers", "definitions")},
               **{key: raw[key] if type(raw.get(key)) is bool else None
                  for key in ("hubPreviewCleanupPending", "hubPreviewCleanupNeedsReload")}}
    result = _result(source, metrics, "Residue counts are world counts. This sample does not certify tool cleanup or ownership.")
    if not source["error"] and not complete:
        if result["status"] == "OBSERVED":
            result["status"] = "PARTIAL"
        if "tools" not in result["unknown_fields"]:
            result["unknown_fields"].append("tools")
        result["issue"] = "TOOL_LIST_INCOMPLETE"
    return result


def _target_ref(value: Any) -> bool:
    return (isinstance(value, dict) and set(value) == {"index", "version"}
            and all(type(n) is int and 0 < n <= 2147483647 for n in value.values()))


def _trips(raw: dict, source: dict, target: dict) -> dict:
    matched, scanned, kind = raw.get("matched"), raw.get("travelersScanned"), raw.get("kind")
    totals = raw.get("totals")
    groups = ("passing",) if kind == "road" else ("inbound", "outbound")
    error = None
    if (raw.get("target") != target or not _target_ref(raw.get("target")) or kind not in ("road", "building")
            or not _nat(matched) or not _nat(scanned) or matched > scanned or not isinstance(totals, dict)
            or not set(totals).issubset(groups)):
        error = "TRIP_TARGET_OR_TOTALS_UNVERIFIED"
    grouped = {}
    for key in groups if not error else ():
        # The native producer creates a group only when the first traveler is counted.
        raw_group = totals.get(key, {"count": 0, "byKind": {}})
        group = _dict(raw_group)
        counts = group.get("byKind")
        count = group.get("count")
        if (not _nat(count) or not isinstance(counts, dict) or any(not _nat(n) for n in counts.values())
                or sum(counts.values()) != count or not set(counts).issubset(TRAVELERS)):
            error = error or "TRIP_TOTALS_INCOMPLETE"
            break
        grouped[key] = {name: counts.get(name, 0) for name in TRAVELERS}
    if not error and sum(sum(group.values()) for group in grouped.values()) != matched:
        error = "TRIP_TOTALS_INCOMPLETE"
    on_it = raw.get("onItNow")
    if not error and kind == "road" and (not _nat(on_it) or on_it > matched):
        error = "TRIP_TOTALS_INCOMPLETE"
    metrics = {"kind": kind, "matched": matched, "travelersScanned": scanned}
    if not error:
        metrics.update({f"{key}_{name}": n for key, counts in grouped.items() for name, n in counts.items()})
    if kind == "road":
        metrics["onItNow"] = on_it
    return _result(source, metrics,
                   "Current trips involving the target; private-vehicle occupants count as the vehicle. "
                   "A building's outbound count follows the native home/employer/depot association.", error)


def _valid_source_window(source: dict, start_frame: int, end_frame: int) -> bool:
    interval = source.get("frame_interval")
    if (not isinstance(interval, list) or len(interval) != 2 or not all(_nat(n) for n in interval)
            or interval != [start_frame, end_frame] or "frame" not in source):
        return False
    frame = source["frame"]
    if source.get("endpoint") == NATIVE_FRAME_ENDPOINT:
        return _nat(frame) and start_frame <= frame <= end_frame
    return frame is None


def _comparison(previous: Any, report: dict) -> dict:
    reason = "PRIOR_OBSERVATION_UNVERIFIED"
    if not isinstance(previous, dict) or previous.get("kind") != KIND or previous.get("status") not in ("OBSERVED", "PARTIAL"):
        return {"status": reason}
    bounds = _dict(previous.get("window"))
    old_start, old_end = (_dict(bounds.get(key)) for key in ("start", "end"))
    start = report["window"]["start"]
    frame = old_end.get("frame")
    for scene in (old_start, old_end):
        if (not isinstance(scene.get("identity"), dict) or not _nat(scene["identity"].get("editsSinceCheckpoint"))
                or not _nat(scene.get("frame")) or "city_name" not in scene):
            return {"status": reason}
    if _scene_issue(old_start, old_end):
        return {"status": reason}
    old_versions, current_versions = previous.get("source_versions"), report["source_versions"]
    if any(not isinstance(versions, list) or len(versions) != 2 or not all(_text(version) for version in versions)
           for versions in (old_versions, current_versions)):
        return {"status": "SOURCE_VERSIONS_UNVERIFIED", "prior_end_frame": frame}
    if (previous.get("target") != report["target"]
            or _scene_issue(old_end, start) or frame >= start["frame"]
            or old_versions != current_versions):
        return {"status": "SEPARATE_OBSERVATION_WINDOW", "prior_end_frame": frame}
    deltas, unverified_sources = {}, []
    for name, sample in report["observations"].items():
        prior = _dict(_dict(previous.get("observations")).get(name))
        if prior.get("status") not in ("OBSERVED", "PARTIAL") or sample["status"] == "UNAVAILABLE":
            continue
        old_source, new_source = _dict(prior.get("source")), sample["source"]
        if old_source.get("endpoint") != new_source["endpoint"] or old_source.get("error") is not None:
            continue
        if not _valid_source_window(old_source, old_start["frame"], frame):
            unverified_sources.append(name)
            continue
        old_metrics = _dict(prior.get("metrics"))
        comparable = {key: value - old_metrics[key] for key, value in sample["metrics"].items()
                      if _number(value) and _number(old_metrics.get(key))}
        if comparable:
            deltas[name] = {"metrics": comparable,
                            "previous_frame": old_source.get("frame"), "current_frame": new_source["frame"],
                            "previous_frame_interval": [old_start["frame"], frame],
                            "current_frame_interval": new_source["frame_interval"]}
    status = ("PARTIAL" if unverified_sources else "COMPARED") if deltas else "NO_COMPARABLE_METRICS"
    return {"status": status, "prior_end_frame": frame, "deltas": deltas,
            "unverified_sources": unverified_sources}


def observe(*, sections: tuple[str, ...] = SECTIONS, target: dict | None = None,
            previous: tuple[dict, ...] = (), fetch: Fetch = fetch_observation) -> dict:
    """Read each selected source once, bounded by independent native state reads."""
    if not sections or not set(sections).issubset(SECTIONS):
        raise ValueError("Select one or more known observation sections.")
    if target is not None and not _target_ref(target):
        raise ValueError("Target requires positive integer index and version.")
    if len(previous) > MAX_PRIOR:
        raise ValueError(f"At most {MAX_PRIOR} prior observations are allowed.")
    report = {"kind": KIND, "status": "REJECTED", "admission_evidence": False, "target": target,
              "window": {}, "observations": {},
              "note": "Observation only. A window can span multiple frames. The bridge edit counter does not track manual edits."}
    raw, call = _read(fetch, "/state")
    start = _scene(raw) if not call["error"] else None
    if not start:
        return {**report, "issue": call["error"] or "START_STATE_UNVERIFIED"}
    wanted = [key for section in SECTIONS if section in sections for key in FACT_OBSERVATIONS.get(section, ())]
    packets = {}
    if wanted:
        packets["facts"] = _read(fetch, NATIVE_FRAME_ENDPOINT,
                                 sections=",".join(FACTS[key][0] for key in wanted), lists="false")
    if "traffic" in sections:
        packets["deadlocks"] = _read(fetch, "/city/vehicles", limit=1)
    if "tools" in sections:
        packets["tools"] = _read(fetch, "/build/tools/status")
    if target is not None:
        packets["trips"] = _read(fetch, "/city/traffic-routes", **target, limit=1)
    raw, call = _read(fetch, "/state")
    end = _scene(raw) if not call["error"] else None
    report["window"] = {"start": start, "end": end}
    issue = _scene_issue(start, end) if end else call["error"] or "END_STATE_UNVERIFIED"
    if issue:
        return {**report, "issue": issue}
    readings = report["observations"]
    for name, (raw, call) in packets.items():
        source = _source_clock(raw, call, start, end)
        if name == "facts":
            readings.update(_facts(raw, source, wanted, start["city_name"]))
        elif name == "deadlocks":
            readings[name] = _deadlocks(raw, source)
        elif name == "tools":
            readings[name] = _tools(raw, source)
        else:
            readings[name] = _trips(raw, source, target)
    facts = packets.get("facts")
    versions = (facts[0].get("gameVersion"), facts[0].get("bridgeVersion")) if facts is not None else (None, None)
    report["source_versions"] = [_text(value) for value in versions]
    statuses = {reading["status"] for reading in readings.values()}
    report["status"] = ("OBSERVED" if statuses == {"OBSERVED"} else
                        "UNAVAILABLE" if statuses == {"UNAVAILABLE"} else "PARTIAL")
    if previous:
        report["comparisons"] = [_comparison(prior, report) for prior in previous]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read current city signals without pausing or writing to the game.")
    parser.add_argument("--section", action="append", choices=SECTIONS, help="Repeat to select sections. Default: all.")
    parser.add_argument("--target-index", type=int, help="Optional native road or building entity index.")
    parser.add_argument("--target-version", type=int, help="Native version of the target entity.")
    parser.add_argument("--previous", action="append", default=[], metavar="PATH",
                        help=f"Optional earlier observation JSON for comparison (at most {MAX_PRIOR}).")
    args = parser.parse_args(argv)
    if (args.target_index is None) != (args.target_version is None):
        parser.error("--target-index and --target-version must be supplied together")
    target = {"index": args.target_index, "version": args.target_version} if args.target_index is not None else None
    try:
        if len(args.previous) > MAX_PRIOR:
            raise ValueError(f"At most {MAX_PRIOR} prior observations are allowed.")
        previous = tuple(load_json(path) for path in args.previous)
        report = observe(sections=tuple(args.section or SECTIONS), target=target, previous=previous)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    dump_json(report)
    return 0 if report["status"] in ("OBSERVED", "PARTIAL") else 1


if __name__ == "__main__":
    raise SystemExit(main())
