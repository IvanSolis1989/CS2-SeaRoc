"""Draft approved-plan candidates from saved Traffic/TLE observations of the test save or the live city."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import city_plan
import consultation
import plan_parts
import traffic_execute as traffic
from _common import dump_json


def _read(path: Path) -> tuple[Any, str]:
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def review(observation: Any, requested: dict[str, Any], source_hash: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Propose exactly the specified operation. Native impact is assessed by the bridge."""
    if not isinstance(observation, dict) or type(observation.get("schema")) is not int or observation["schema"] != 1:
        raise ValueError("OBSERVATION_UNVERIFIED: expected a native traffic envelope")
    # 读数来自哪种构建的桥，条目就写哪个身份标记。
    runtime, mode = observation.get("runtimeProfile"), observation.get("isolationMode")
    mark = next(({key: True} for key in traffic.PROFILE_MARKS if traffic.profile_matches({key: True}, runtime, mode)), None)
    if mark is None:
        raise ValueError(f"ISOLATED_OBSERVATION_REQUIRED: {traffic.WRONG_BRIDGE}（读数里的 runtimeProfile 是 {runtime!r}）")
    if observation.get("status") != "OK":
        raise ValueError(f"ISOLATED_OBSERVATION_REQUIRED: 这份读数没有读成（{observation.get('status')}），先重读这个路口")
    kind, node = observation.get("kind"), requested.get("node")
    control = requested.get("changes")
    if observation.get("node") != node or not traffic.entity(node) or not traffic.isolated_change(kind, control):
        raise ValueError("TARGET_OR_CHANGE_INVALID: specify the observed versioned node and a supported single operation")
    if "approvedUnsafeRemoval" in control and not traffic.full_scope(runtime, mode):
        raise ValueError("ISOLATED_OBSERVATION_REQUIRED: approved unsafe removal needs the named same-root test save or the live city")
    source = {key: observation.get(key) for key in ("scene", "sessionGuid", "loadGeneration", "frame")}
    if not traffic.valid_source(source):
        raise ValueError("OBSERVATION_UNVERIFIED: missing native scene, load or frame identity")
    candidate = {"id": requested["id"], "phase": requested["phase"], "kind": kind, "node": node,
                 "changes": control, **mark, "configuration_source": source}
    data = observation.get("data")
    if kind == "signals":
        difference = traffic.signal_test_proposal(observation, node, control)
        if difference is None:
            raise ValueError("SIGNAL_DIFFERENCE_UNVERIFIED: missing original configuration or affected scope")
        candidate["configuration_diff"] = difference
        if difference["before"] == difference["proposed"]:
            raise ValueError("NO_CHANGE: requested signal configuration is already present")
    else:
        difference = traffic.lane_test_proposal(data, control)
        if difference is None:
            raise ValueError("LANE_OBSERVATION_UNVERIFIED: missing effective connections, saved overrides or exact lane endpoint")
        if traffic.control_state(observation, traffic.plan_step(candidate)["expect"]) == "built":
            raise ValueError("NO_CHANGE: requested lane control is already present")
        if traffic.write_profile(candidate) == traffic.CITY_PROFILE:
            candidate["lane_evidence"] = traffic.lane_evidence(data, control)
            if candidate["lane_evidence"] is None:
                raise ValueError("LANE_OBSERVATION_UNVERIFIED: 读数里认不全相关道路的车道断面和去向位置，起草不了，先重读这个路口")
    return candidate, {"id": candidate["id"], "node": node, "source": source, "source_sha256": source_hash,
                       "difference": difference, "native_preview_verified": False, "send_authorized": False}


def make_draft(plan: dict[str, Any], plan_path: Path, cases: Any, cases_path: Path) -> dict[str, Any]:
    if not isinstance(cases, dict) or type(cases.get("schema_version")) is not int or cases["schema_version"] != 1:
        raise ValueError("BAD_CASES: expected schema_version=1 and a cases list")
    rows = cases.get("cases")
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("BAD_CASES: specify at least one case")
    excluded = consultation.approved_numbers(plan, plan_path)
    phases = {item["no"] for item in plan["phases"]}
    used = {item["id"] for group in plan_parts.COLLECTIONS for item in plan.get(group) or []}
    candidates, reviews, scopes = [], [], set()
    for row in rows:
        item, phase = row.get("id"), row.get("phase")
        if not isinstance(item, str) or not item.strip() or "#" in item or "/" in item or item in used:
            raise ValueError("ID_IN_USE_OR_INVALID: specify a new item ID")
        if type(phase) is not int or phase not in phases or phase in excluded or consultation.started(plan, phase, plan_path):
            raise ValueError(f"PHASE_ALREADY_IN_USE_OR_INVALID: 第 {phase} 期已经批过、开过工，或方案里没有这一期，不能再往里放。"
                             "要重做就另起一份方案：traffic_live.py draft 加 --proposal 新编号")
        if not isinstance(row.get("observation"), str) or not row["observation"]:
            raise ValueError("OBSERVATION_REQUIRED: give the saved native response path for each case")
        observation, digest = _read(cases_path.parent / row["observation"])
        candidate, evidence = review(observation, row, digest)
        source = candidate["configuration_source"]
        scopes.add((source["scene"], source["sessionGuid"], source["loadGeneration"]))
        candidates.append(candidate)
        reviews.append(evidence)
        used.add(item)
    if len(scopes) != 1:
        raise ValueError("SCENE_MISMATCH: each case must come from the same native load")
    part = {"agent": plan_parts.TRAFFIC, "base_sha256": city_plan.plan_sha256(plan),
            "set": {"traffic_controls": candidates}, "notes": "Traffic control candidates for review."}
    return {"schema_version": 1, "kind": "traffic_control_draft", "status": "REVIEW_REQUIRED",
            "cases": reviews, "part": part}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--plan", required=True, type=Path, help="existing draft plan")
    parser.add_argument("--cases", required=True, type=Path, help="case parameters and saved observations")
    parser.add_argument("--part-out", type=Path, help="optional new traffic-control-agent.json in staging")
    args = parser.parse_args(argv)
    try:
        plan_path, cases_path = args.plan.resolve(), args.cases.resolve()
        cases, _ = _read(cases_path)
        result = make_draft(city_plan.load_plan(plan_path), plan_path, cases, cases_path)
        if args.part_out:
            target = args.part_out.resolve()
            if target.name != f"{plan_parts.TRAFFIC}.json":
                raise ValueError("BAD_PART_PATH: write only a new traffic-control-agent.json staging file")
            with target.open("x", encoding="utf-8", newline="\n") as f:
                json.dump(result["part"], f, ensure_ascii=False, indent=2, allow_nan=False)
                f.write("\n")
        dump_json(result)
        return 0
    except (KeyError, OSError, TypeError, ValueError) as exc:
        dump_json({"ok": False, "code": "TRAFFIC_DRAFT_FAILED", "detail": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
