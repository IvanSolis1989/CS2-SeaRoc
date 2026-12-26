"""验收一次已确认发送的局部治堵，补录同一暂停现场的三项市政接续证明。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import bridge_guard
import local_traffic_admission as admission
import local_traffic_run as execution
import plan_executor as pe
import road_utility_evidence
import work_order_lock


EVIDENCE_KIND = "local_traffic_utility_postcheck"
# The analyst sees the road independently. Builder-only response fields and manual
# continuity judgments are validated through the trace and named postcheck instead.
ANALYST_READBACK_FIELDS = (
    "identity", "session", "observed_road", "old_entity", "junctions", "protected_readback", "stop_lines",
    "bridge_version", "game_version", "edits_since_checkpoint",
)
READBACK_FIELDS = (
    "observed_road", "old_entity", "junctions", "protected_readback", "stop_lines",
    "bridge_version", "game_version", "continuity", "edits_since_checkpoint", "response_status",
)


def _load(paths: tuple[Path, ...]) -> tuple[dict, ...]:
    return tuple(admission._obj(admission._read_json(str(path)), "LOCAL_INPUT_INVALID", str(path))
                 for path in paths)


def _trace(order: dict, accepted: dict, evidence: dict) -> dict:
    step, = order["steps"]
    stop = admission._obj(order.get("last_stop"), "LOCAL_FINALIZE_NOT_PENDING", "上次工单停手记录")
    if step["state"] != "unknown" or type(step.get("attempts")) is not int or step["attempts"] != 1:
        raise pe.Halt("LOCAL_FINALIZE_NOT_PENDING", "须是已正式发送一次、结果待市政回读的局部工单")
    if stop.get("code") != "UTILITY_POSTCHECK_REQUIRED":
        raise pe.Halt("LOCAL_FINALIZE_NOT_PENDING", {"last_stop": stop})
    result = step["result"]
    code = "LOCAL_FINALIZE_TRACE_INVALID"
    admission._require(isinstance(result, dict) and "utility_postcheck" not in result
                       and all(key in result for key in execution.TRACE_FIELDS), code, "正式发送与回读记录不完整")
    admission._require(result.get("trace_sha256") == execution.trace_digest(result), code, "正式发送与回读记录指纹不符")
    trace = admission._obj(result["local_traffic"], code, "局部执行原始记录")
    target, session = accepted["target"], accepted["session"]
    admission._require(type(result["sent_revision"]) is int and result["sent_revision"] == order["revision"]
                       and type(result["sent_frame"]) is int and result["sent_frame"] == session["frame"]
                       and admission._text(result["sent_at"]) and trace.get("admission_sha256") == accepted["sha256"]
                       and admission._digest(trace.get("session")) == admission._digest(session)
                       and admission._digest(trace.get("params")) == admission._digest(admission.replacement_params(target)),
                       code, "正式动作的回执、方向或暂停现场不符")
    baseline = admission._obj(trace.get("baseline"), code, "基准档回执")
    admission._require(baseline.get("ok") is True and baseline.get("code") == "SAVED"
                       and work_order_lock.is_rollback_slot(baseline.get("slot"))
                       and type(baseline.get("frame")) is int and baseline["frame"] == session["frame"],
                       code, "正式基准档回执缺失或与施工帧不符")
    for label, after in (("before", False), ("after", True)):
        observation = admission._obj(trace.get(label), code, label)
        admission._require(observation.get("status") == "OBSERVED" and observation.get("same_frame") is True
                           and observation.get("after") is after and observation.get("issues") == []
                           and admission._digest(observation.get("identity")) == admission._digest(accepted["identity"])
                           and all(observation.get(key) == accepted[key] for key in ("bridge_version", "game_version"))
                           and admission._digest(observation.get("target")) == admission._digest(target)
                           and admission._digest(observation.get("session")) == admission._digest(session)
                           and admission._int(observation.get("edits_since_checkpoint")),
                           code, f"{label} 须是同次现场的完整暂停回读")
        admission.check_stop_lines(observation.get("stop_lines"))
    before, after = trace["before"], trace["after"]
    admission._preview(trace.get("preview"), target, session, before["edits_since_checkpoint"],
                       accepted.get("native_utility_road"), bridge_version=accepted["bridge_version"])
    execution._match_evidence(before, accepted, evidence, saved=True)
    execution._check_after(before, after, target)
    response = admission._obj(result["response"], code, "正式桥响应")
    response_status = after.get("response_status")
    acknowledged = response_status == "ACKNOWLEDGED" and execution._confirmed(response, after["observed_road"], target)
    readback_only = (response_status == "NO_ACKNOWLEDGEMENT_SITE_CONFIRMED"
                     and execution.acknowledgement_lost(response)
                     and after["edits_since_checkpoint"] == before["edits_since_checkpoint"] + 1)
    admission._require((acknowledged or readback_only) and after["continuity"] == stop.get("reason")
                       and not execution.utilities_confirmed(after),
                       code, "正式桥响应、换型后的道路实体或待核项不符")
    return result


def _scope(order: dict, accepted: dict, result: dict) -> dict:
    trace = result["local_traffic"]
    target = accepted["target"]
    return {
        **{name: order[name] for name in ("wo_id", "proposal_id", "plan_sha256")},
        "identity": accepted["identity"],
        "session": trace["session"],
        "sent_at": result["sent_at"],
        "trace_sha256": result["trace_sha256"],
        "road_before": target["road"],
        "road_after": trace["after"]["observed_road"]["road"],
        "path": target["path"],
        "from_prefab": target["from_prefab"],
        "prefab": target["prefab"],
        "invert": target["invert"],
        "edits_since_checkpoint": trace["after"]["edits_since_checkpoint"],
        "response_status": trace["after"]["response_status"],
    }


def _template(scope: dict, pre_evidence: dict) -> dict:
    template = {"kind": EVIDENCE_KIND, "schema_version": 1, "scope": scope, "checks": {
        name: {"network": name, "scope_sha256": admission._digest(scope), "continuous": None, "preserved": None,
               "source": {"kind": "manual", "checked_by": "", "reference": ""},
               "proof": {"connections": pre_evidence["continuity"][name]["proof"]["connections"], "detail": ""}}
        for name in admission.NETWORKS
    }}
    if pre_evidence["bridge_version"] in road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSIONS:
        for name, check in template["checks"].items():
            check["proof"]["attachments"] = [
                {"kind": row["kind"], "entity": row["entity"], "current_entity": dict(row["entity"]),
                 "status": None, "reference": "", "detail": ""}
                for row in pre_evidence["continuity"][name]["proof"].get("attachments", [])
            ]
    return template


def _utility_input(accepted: dict, result: dict, evidence: dict) -> dict:
    before_road = result["local_traffic"]["before"]["observed_road"]
    return {"identity": accepted["identity"],
            "target": {**accepted["target"], "start": before_road["start"], "end": before_road["end"]},
            "protected": evidence["protected"]["objects"]}


def _prove_bridge(observation: dict, expected_input: dict, result: dict) -> dict:
    code = "UTILITY_POSTCHECK_READBACK_INVALID"
    admission.check_stop_lines(observation.get("stop_lines"))
    admission._require(observation.get("kind") == "local_traffic_observation"
                       and observation.get("status") == "OBSERVED" and observation.get("same_frame") is True
                       and observation.get("after") is True and observation.get("issues") == [],
                       code, "须提交换型后同一暂停帧的完整道路三网观测")
    after = result["local_traffic"]["after"]
    changed = [key for key in ANALYST_READBACK_FIELDS
               if admission._digest(observation.get(key)) != admission._digest(after[key])]
    if admission._digest(observation.get("target")) != admission._digest(expected_input["target"]):
        changed.append("target")
    native_session = admission._obj(observation.get("scene_before"), code, "原生读档会话").get("identity")
    if admission._digest(native_session) != admission._digest(after["scene_before"]["identity"]):
        changed.append("scene_before.identity")
    if changed:
        raise pe.Halt(code, {"fields": changed, "reason": "采集范围与本次实际换型记录不符"})
    native = admission._obj(observation.get("road_utility_observation"), code, "换型后的原生三网回执")
    try:
        road_utility_evidence.validate_readback(native, observation)
    except ValueError as exc:
        raise pe.Halt(code, str(exc)) from exc
    target_prefab = result["local_traffic"]["preview"]["body"]["roadUtilityStructure"]["targetPrefab"]
    admission._require(native["road"]["prefabEntity"] == target_prefab
                       and admission._local_length(native["road"]["nativeCurveLengthM"]), code,
                       "现有路段的原生预制件实体须与本次目标预演一致，原生长度须在批准范围内")
    findings = {name: {key: native["networks"][name].get(key) for key in ("status", "reason")}
                for name in admission.NETWORKS if native["networks"][name]["status"] != "CONNECTED"}
    if findings:
        raise pe.Halt("UTILITY_POSTCHECK_NETWORK_UNCONFIRMED", findings)
    try:
        for name in admission.NETWORKS:
            admission.validate_connected_utility(native["networks"][name], name)
    except admission.Denied as exc:
        raise pe.Halt(code, exc.detail) from exc
    return native


def _prove(proof: dict, scope: dict, pre_evidence: dict) -> None:
    code = "UTILITY_POSTCHECK_EVIDENCE_INVALID"
    admission._require(proof.get("kind") == EVIDENCE_KIND and type(proof.get("schema_version")) is int
                       and proof["schema_version"] == 1
                       and admission._digest(proof.get("scope")) == admission._digest(scope),
                       code, "市政验收证明须绑定本次正式发送、实际新路段和换型后的同一暂停现场")
    checks = admission._obj(proof.get("checks"), code, "三项市政验收")
    admission._require(checks.keys() == set(admission.NETWORKS), code, "须各自核对供电、供水和排污接续")
    scope_sha256 = admission._digest(scope)
    prior_refs = {
        pre_evidence["continuity"][network][kind]["reference"].strip().casefold()
        for network in admission.NETWORKS for kind in ("source", "proof")
    }
    used_refs = set()
    for network in admission.NETWORKS:
        check = admission._obj(checks[network], code, network)
        primary = admission._obj(check.get("proof"), code, f"{network} 换型后接续原证")
        joins = primary.get("connections")
        expected = pre_evidence["continuity"][network]["proof"]["connections"]
        admission._require(check.get("network") == network and check.get("scope_sha256") == scope_sha256
                           and check.get("continuous") is True and check.get("preserved") is True
                           and isinstance(joins, list) and len(joins) == 2 and all(admission._text(ref) for ref in joins)
                           and [ref.strip().casefold() for ref in joins] == [ref.strip().casefold() for ref in expected]
                           and admission._text(primary.get("detail")), code,
                           f"{network} 须针对本次换型写明原有两个市政接点、实际核对方法和看到的结果")
        admission._source(check.get("source"), f"{network} 换型后现场证据", manual_only=True)
        reference = check["source"]["reference"].strip().casefold()
        admission._require(reference not in prior_refs and reference not in used_refs, code,
                           f"{network} 须引用该项独立的现场后验证据，原文件可用具体页、图或记录号定位")
        used_refs.add(reference)


def _prove_attachments(proof: dict, pre_evidence: dict, native: dict) -> None:
    code = "UTILITY_POSTCHECK_EVIDENCE_INVALID"
    post_refs = admission.utility_attachment_refs(native, code="UTILITY_POSTCHECK_READBACK_INVALID")
    actual = {(kind, admission._entity_key(entity)) for kind, values in post_refs.items() for entity in values}
    before_checks = {network: pre_evidence["continuity"][network] for network in admission.NETWORKS}
    unusable_refs = {
        document["reference"].strip().casefold()
        for check in before_checks.values()
        for document in (check["source"], check["proof"], *check["proof"].get("attachments", []))
    }
    unusable_refs.update(check["source"]["reference"].strip().casefold() for check in proof["checks"].values())
    shared_mapping = None
    for network, check in proof["checks"].items():
        expected = {(row["kind"], admission._entity_key(row["entity"])): row["status"]
                    for row in before_checks[network]["proof"].get("attachments", [])}
        rows = check["proof"].get("attachments")
        admission._require(isinstance(rows, list) and len(rows) == len(expected), code,
                           f"{network} 须逐项核对施工前的直接接入对象，确认无接入时也须提供空列表")
        mapping = {}
        for item in rows:
            row = admission._obj(item, code, f"{network} 直接接入后验记录")
            kind, original, current = row.get("kind"), row.get("entity"), row.get("current_entity")
            admission._require(isinstance(kind, str) and kind in post_refs
                               and admission._entity(original) and admission._entity(current), code,
                               f"{network} 直接接入对象须指定种类和实际施工前后实体及版本")
            old_key = (kind, admission._entity_key(original))
            new_key = (kind, admission._entity_key(current))
            admission._require(old_key in expected and old_key not in mapping and new_key in actual
                               and (new_key == old_key or (kind == "roadPhysicalTaps" and old_key not in actual))
                               and row.get("status") == expected[old_key], code,
                               f"{network} 接入 {original} 须沿用原判项并命中实际同类接入；直连建筑须原号保留")
            reference = row.get("reference")
            admission._require(admission._text(reference) and admission._text(row.get("detail"))
                               and reference.strip().casefold() not in unusable_refs, code,
                               f"{network} 接入 {original} 须引用针对本对象的独立施工后实证")
            mapping[old_key] = new_key
        admission._require(set(mapping.values()) == actual and len(mapping) == len(actual), code,
                           f"{network} 施工前后每个接入对象须一一对应，不得漏项或重复匹配")
        admission._require(shared_mapping is None or shared_mapping == mapping, code,
                           "三网须引用同一份实体对应关系")
        shared_mapping = mapping


def _validate(inputs: tuple[dict, ...], *, synthetic_ok: bool) -> tuple[dict, dict]:
    order, receipt, tia, evidence = inputs[:4]
    accepted = execution._validate(order, receipt, tia, evidence, synthetic_ok=synthetic_ok, after=True)
    admission._require(accepted["bridge_version"] in execution.ASSET_BRIDGE_VERSIONS,
                       "LOCAL_VERSION_UNSUPPORTED", "结案只支持已核对的桥版本")
    result = _trace(order, accepted, evidence)
    scope = _scope(order, accepted, result)
    if len(inputs) > 4:
        _prove(inputs[4], scope, evidence)
        if accepted["bridge_version"] in road_utility_evidence.NATIVE_BRIDGE_VERSIONS:
            admission._require(len(inputs) == 6, "UTILITY_POSTCHECK_READBACK_REQUIRED",
                               "须提交采数专员用 --road-utilities --after 保存的原始观测 JSON")
            native = _prove_bridge(inputs[5], _utility_input(accepted, result, evidence), result)
            if accepted["bridge_version"] in road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSIONS:
                _prove_attachments(inputs[4], evidence, native)
        else:
            admission._require(len(inputs) == 5, "UTILITY_POSTCHECK_READBACK_INVALID",
                               "本工单的桥版本不支持原生三网后验回执")
    return accepted, scope


def finalize(order_path: str | Path, receipt_path: str | Path, tia_path: str | Path, evidence_path: str | Path,
             post_evidence_path: str | Path | None, *, utility_observation_path: str | Path | None = None,
             transport: Callable[..., Any] | None = None) -> dict:
    """未提供后验证据时输出待填模板。提供时持锁只读回核验，再原子封存原工单。"""
    lock_path = bridge_guard.DEFAULT_LOCK_PATH
    paths = tuple(Path(path) for path in (order_path, receipt_path, tia_path, evidence_path))
    if post_evidence_path is not None:
        paths += (Path(post_evidence_path),)
    try:
        if utility_observation_path is not None:
            admission._require(post_evidence_path is not None, "UTILITY_POSTCHECK_EVIDENCE_INVALID",
                               "原生三网回执须随三项独立现场后验证据提交")
            paths += (Path(utility_observation_path),)
        inputs = _load(paths)
        accepted, scope = _validate(inputs, synthetic_ok=transport is not None)
        order, _, _, evidence = inputs[:4]
        if post_evidence_path is None:
            description = {"ok": True, "code": "UTILITY_POSTCHECK_TEMPLATE",
                           "evidence_template": _template(scope, evidence)}
            if accepted["bridge_version"] in road_utility_evidence.NATIVE_BRIDGE_VERSIONS:
                step, = order["steps"]
                description["utility_observation_input"] = _utility_input(accepted, step["result"], evidence)
            return description
        temporary = paths[0].with_suffix(".tmp").resolve()
        source_paths = (*paths, Path(order["plan"]), Path(order["approval"]))
        if temporary in {path.resolve() for path in source_paths}:
            raise pe.Halt("LOCAL_INPUT_OUTPUT_COLLISION", "工单原子写入的临时路径与输入重合")
        execution._mode(order, lock_path)
        lock = work_order_lock.acquire(owner=bridge_guard.WRITER_ROLE, wo_id=order["wo_id"], lock_path=lock_path,
                                       local_traffic_fix=admission.replacement_params(accepted["target"]),
                                       **accepted["identity"])
        token = lock["token"]
        try:
            if admission._digest(_load(paths)) != admission._digest(inputs):
                raise pe.Halt("LOCAL_INPUT_CHANGED", "持锁后原工单、回执或证据已变化")
            accepted, _ = _validate(inputs, synthetic_ok=transport is not None)
            step, = order["steps"]
            result = step["result"]
            original = result["local_traffic"]
            # 暴露给施工回读的只有守卫保护的 GET 方法。
            bridge = SimpleNamespace(read=pe._Bridge(bridge_guard.WRITER_ROLE, token, transport).read)
            current = execution.verify_after(bridge, order, accepted, evidence,
                                             before=original["before"], response=result["response"])
            changed = [key for key in READBACK_FIELDS
                       if admission._digest(current[key]) != admission._digest(original["after"][key])]
            if changed:
                raise pe.Halt("LOCAL_POSTCHECK_SITE_CHANGED", {"fields": changed})
            if utility_observation_path is not None:
                execution._check_native_identity(original["after"], current, saved=False)
            execution._state(bridge, order, accepted, edits=current["edits_since_checkpoint"])
            if admission._digest(_load(paths)) != admission._digest(inputs):
                raise pe.Halt("LOCAL_INPUT_CHANGED", "回读后原工单、回执或证据已变化")
            _validate(inputs, synthetic_ok=transport is not None)
            execution._mode(order, lock_path)
            result["utility_postcheck"] = {"evidence": inputs[4], "after": current, "verified_at": pe.now_iso()}
            if utility_observation_path is not None:
                result["utility_postcheck"]["utility_observation"] = inputs[5]
            step["state"] = "ok"
            stop = {"code": "LOCAL_TRAFFIC_DONE", "reason": "同一暂停现场的道路回读、四项停手线与三项市政接续已验收"}
            order["last_stop"] = stop
            pe._save(paths[0], order)
            return {"ok": True, **stop, "wo_id": order["wo_id"], "step_state": "ok",
                    "baseline": original["baseline"]["slot"], "paused": True,
                    "response_status": current["response_status"]}
        finally:
            work_order_lock.release(token, lock_path=lock_path, owner=bridge_guard.WRITER_ROLE)
    except (pe.Halt, admission.Denied, bridge_guard.BridgeGuardError, work_order_lock.LockError,
            OSError, ValueError, KeyError, TypeError, KeyboardInterrupt) as exc:
        return {"ok": False, **execution._problem(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--order", required=True, help="正式发送后等待市政回读的原工单")
    parser.add_argument("--admission", required=True, help="本次正式局部准入回执")
    parser.add_argument("--tia-receipt", required=True, help="本工单的原 TIA 回执")
    parser.add_argument("--evidence", required=True, help="正式准入用的原局部证据")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--describe", action="store_true", help="离线输出本次动作的三项后验证据模板")
    action.add_argument("--post-evidence", help="具名的三项市政现场证据 JSON")
    parser.add_argument("--utility-observation", help="采数专员用 --road-utilities --after 保存的原生三网观测 JSON")
    args = parser.parse_args(argv)
    result = finalize(args.order, args.admission, args.tia_receipt, args.evidence, args.post_evidence,
                      utility_observation_path=args.utility_observation)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
