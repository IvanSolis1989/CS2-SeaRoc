#!/usr/bin/env python3
"""Draft an existing TLE green-wave member offset from a saved bridge readback."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import city_plan
import consultation
import next_feed
import plan_parts
import traffic_execute


# TLE 1.2.0.0 SyncRoute.SecondsPerStep, read from the pinned release DLL.
TLE_VERSION = "1.2.0.0"
TIMING_SECONDS_PER_STEP = 1.0666667


class TimingDraftError(ValueError):
    """A saved observation or the requested draft scope cannot be used."""


def review_offset(observation: dict, node: str, offset_steps: int, observation_sha256: str) -> dict:
    """Build the human review from the same full-group diff the executor consumes."""
    if not isinstance(observation, dict):
        raise TimingDraftError("OBSERVATION_UNVERIFIED: expected a bridge JSON object")
    if observation.get("status") != "OK":
        raise TimingDraftError(f"OBSERVATION_UNVERIFIED: bridge status={observation.get('status')!r}")
    next_feed._header(observation, "OK", "frame")
    if not isinstance(observation.get("sessionGuid"), str) or not observation["sessionGuid"].strip():
        raise TimingDraftError("OBSERVATION_UNVERIFIED: missing or invalid native session identity")
    if not traffic_execute.entity(node) or observation.get("node") != node:
        raise TimingDraftError("TARGET_MISMATCH: observation must be for the requested versioned node")
    diff = traffic_execute.signal_proposal(observation, node, offset_steps)
    if diff is None:
        raise TimingDraftError("OFFSET_UNVERIFIED: incomplete group, unsupported member or invalid native offset")
    if diff["proposed"] == diff["before"]:
        raise TimingDraftError("NO_CHANGE: requested offset is already installed and locked")

    rows = []
    for before, after in zip(diff["before"]["members"], diff["proposed"]["members"], strict=True):
        rows.append({
            "node": before["node"], "configuration_changed": before != after,
            "before": {"offsetSteps": before["offsetSteps"], "offsetLocked": before["offsetLocked"]},
            "proposed": {"offsetSteps": after["offsetSteps"], "offsetLocked": after["offsetLocked"]},
        })
    return {
        "schema_version": 1, "kind": "traffic_timing_draft", "status": "REVIEW_REQUIRED",
        "offset_unit": "TLE steps", "target_node": node,
        "group_observation": {key: observation[key] for key in ("scene", "sessionGuid", "loadGeneration", "frame")},
        "source_sha256": observation_sha256,
        "members": rows, "configuration_diff": diff,
    }


def compare_model(model: dict, corridor_id: str, observation: dict, review: dict, plan: dict) -> dict:
    """Show a model conversion without selecting or changing the requested operation."""
    if not (isinstance(model, dict) and model.get("kind") == "traffic_optimization"
            and model.get("schema_version") == 1 and isinstance(model.get("identity"), dict)):
        raise TimingDraftError("MODEL_UNVERIFIED: expected a traffic optimizer report")
    identity = model["identity"]
    if (identity.get("save_id") != plan.get("save_id") or identity.get("synthetic") is not plan.get("synthetic")
            or identity.get("frame_index") != observation["frame"]
            or identity.get("load_generation") != observation["loadGeneration"]
            or identity.get("session_guid") != observation["sessionGuid"]):
        raise TimingDraftError("MODEL_SCOPE_MISMATCH: expected the same plan save and native observation")
    if (observation.get("data") or {}).get("tleVersion") != TLE_VERSION:
        raise TimingDraftError("MODEL_UNIT_UNVERIFIED: timing conversion applies to the pinned TLE version only")

    def rows(value):
        return value if isinstance(value, list) and all(isinstance(row, dict) for row in value) else []

    corridors = [row for row in rows(model.get("corridors")) if row.get("id") == corridor_id]
    if len(corridors) != 1 or corridors[0].get("status") != "MODELLED_ONE_DIRECTION":
        raise TimingDraftError("MODEL_UNVERIFIED: requested corridor has no unique modelled coordination")
    [corridor] = corridors
    target = review["target_node"]
    names = {row.get("id") for row in rows(model.get("intersections"))
             if row.get("node") == target and isinstance(row.get("id"), str)}
    stops = [row for row in rows(corridor.get("stops"))
             if isinstance(row.get("junction_id"), str) and row["junction_id"] in names]
    stop = stops[0] if len(stops) == 1 else None
    cycle = corridor.get("cycle_s")
    offset = stop.get("offset_s") if stop is not None else None
    if (type(cycle) not in (int, float) or type(offset) not in (int, float)
            or not all(math.isfinite(value) for value in (cycle, offset)) or not 0 <= offset < cycle):
        raise TimingDraftError("MODEL_UNVERIFIED: missing or invalid target model cycle and offset")

    near = round(offset / TIMING_SECONDS_PER_STEP)
    native_cycle = review["configuration_diff"]["before"]["cycle"]
    feasible = traffic_execute.signal_proposal(observation, review["target_node"], near) is not None
    effective = near * TIMING_SECONDS_PER_STEP
    chosen, = (row["proposed"]["offsetSteps"] for row in review["members"] if row["configuration_changed"])
    return {
        "corridor": corridor_id, "model_cycle_s": cycle, "model_offset_s": offset,
        "timing_seconds_per_step": TIMING_SECONDS_PER_STEP, "model_cycle_step_equivalent": cycle / TIMING_SECONDS_PER_STEP,
        "native_cycle_steps": native_cycle, "nearest_step": near, "nearest_step_in_native_range": feasible,
        "nearest_step_timing_s": effective, "nearest_step_error_s": effective - offset,
        "requested_offset_steps": chosen, "requested_offset_timing_s": chosen * TIMING_SECONDS_PER_STEP,
        "status": "MODEL_REFERENCE_ONLY",
        "scope": "unit_conversion_only",
    }


def make_part(review: dict, plan: dict, plan_path: Path, phase: int, item_id: str) -> dict:
    """Add one new draft item; do not reuse an approved phase or an existing item."""
    proposal_id = plan.get("proposal_id")
    if not isinstance(proposal_id, str) or not proposal_id or Path(proposal_id).name != proposal_id:
        raise TimingDraftError("BAD_PLAN: invalid proposal ID")
    phases = plan.get("phases")
    if (not isinstance(phases, list) or not any(isinstance(row, dict) and type(row.get("no")) is int
                                                and row["no"] == phase for row in phases)):
        raise TimingDraftError("PHASE_NOT_FOUND: have the planner designate a draft phase in the base plan")
    if phase in consultation.approved_numbers(plan, plan_path) or consultation.started(plan, phase, plan_path):
        raise TimingDraftError("PHASE_ALREADY_IN_USE: choose a designated unapproved and unstarted phase")
    if not item_id.strip() or "/" in item_id or "#" in item_id:
        raise TimingDraftError("BAD_ITEM_ID: expected a new plan item ID without / or #")
    if any(isinstance(row, dict) and row.get("id") == item_id
           for kind in plan_parts.COLLECTIONS for row in plan.get(kind) or []):
        raise TimingDraftError("ITEM_ID_IN_USE: expected a new plan item ID")

    [requested] = [row for row in review["members"] if row["configuration_changed"]]
    item = {
        "id": item_id, "phase": phase, "kind": "signals", "node": review["target_node"],
        "changes": {"operation": traffic_execute.MEMBER_OFFSET, "offsetSteps": requested["proposed"]["offsetSteps"]},
        "configuration_diff": review["configuration_diff"],
        "configuration_source": dict(review["group_observation"]),
    }
    return {"agent": plan_parts.TRAFFIC, "base_sha256": city_plan.plan_sha256(plan),
            "set": {"traffic_controls": [item]},
            "notes": f"既有绿波组单成员偏移草稿，审阅当前与拟改全组记录。桥读数 SHA-256 {review['source_sha256']}。"}


def _demo_observation() -> dict:
    leader = {"index": 101, "version": 1}
    members = [
        {"node": leader, "leader": None, "isLeader": True, "offsetSteps": 0,
         "offsetLocked": False, "fit": "Fits", "pinnedPhase": 0, "phaseCount": 2, "localCycleSteps": 56},
        {"node": {"index": 102, "version": 3}, "leader": leader, "isLeader": False, "offsetSteps": 12,
         "offsetLocked": False, "fit": "Fits", "pinnedPhase": 0, "phaseCount": 2, "localCycleSteps": 56},
    ]
    return {
        "schema": 1, "kind": "signals", "node": "102:3", "status": "OK", "scene": f"{'1' * 32}.2",
        "frame": 262144, "loadGeneration": 2, "sessionGuid": "00000000-0000-0000-0000-000000000001",
        "data": {"tleVersion": "1.2.0.0", "coordination": {
            "group": {"index": 201, "version": 1}, "cycle": 60.0, "autoCycle": False, "state": "Running",
            "direction": "Forward", "targetSpeedKmh": 50, "reference": 0, "route": None, "members": members}},
    }


def _read_observation(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig")), hashlib.sha256(raw).hexdigest()


def _save_part(part: dict, target: Path) -> None:
    if target.name != f"{plan_parts.TRAFFIC}.json":
        raise TimingDraftError(f"PART_FILE_NAME: expected {plan_parts.TRAFFIC}.json")
    encoded = json.dumps(part, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    with target.open("x", encoding="utf-8") as file:
        file.write(encoded)


def demo() -> dict:
    source = _demo_observation()
    digest = hashlib.sha256(json.dumps(source, sort_keys=True).encode("utf-8")).hexdigest()
    accepted = review_offset(source, "102:3", 21, digest)
    negatives = {}
    for case, value, target in (("unchanged", 12, "102:3"), ("wrong_version", 21, "102:4"),
                                ("out_of_cycle", 60, "102:3"), ("unobservable", 21, "102:3")):
        record = {**source, "status": "READBACK_UNVERIFIED"} if case == "unobservable" else source
        if case == "unchanged":
            record = _demo_observation()
            record["data"]["coordination"]["members"][1]["offsetLocked"] = True
        try:
            review_offset(record, target, value, digest)
        except ValueError as exc:
            negatives[case] = str(exc)
    return {"synthetic": True, "example": accepted, "refused": negatives}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--observation", type=Path, help="saved /next/traffic/signals GET envelope")
    parser.add_argument("--node", help="exact versioned target node")
    parser.add_argument("--offset-steps", type=int, help="proposed offset in native TLE steps")
    parser.add_argument("--plan", type=Path, help="base plan containing the designated draft phase")
    parser.add_argument("--phase", type=int)
    parser.add_argument("--id", dest="item_id")
    parser.add_argument("--part-out", type=Path, help="optional new traffic-control-agent.json in a staging directory")
    parser.add_argument("--optimizer", type=Path, help="display an optional model reference in the review")
    parser.add_argument("--corridor", help="ID of the modelled corridor to compare")
    args = parser.parse_args(argv)
    required = (args.observation, args.node, args.offset_steps, args.plan, args.phase, args.item_id)
    if args.demo and any(item is not None for item in (*required, args.part_out, args.optimizer, args.corridor)):
        parser.error("--demo accepts no input or output paths")
    if (args.optimizer is None) != (args.corridor is None):
        parser.error("--optimizer and --corridor must be supplied together")
    if not args.demo and any(item is None for item in required):
        parser.error("expected --observation, --node, --offset-steps, --plan, --phase and --id")

    try:
        if args.demo:
            result = demo()
        else:
            observation, digest = _read_observation(args.observation)
            plan = city_plan.load_plan(args.plan)
            result = review_offset(observation, args.node, args.offset_steps, digest)
            part = make_part(result, plan, args.plan, args.phase, args.item_id)
            if args.optimizer is not None:
                model, model_digest = _read_observation(args.optimizer)
                result["model_reference"] = {**compare_model(model, args.corridor, observation, result, plan),
                                             "source_sha256": model_digest}
            if args.part_out is not None:
                _save_part(part, args.part_out)
            result.update(synthetic=plan.get("synthetic"), part=part)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "DRAFT_UNAVAILABLE", "detail": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
