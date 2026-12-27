#!/usr/bin/env python3
"""Prepare or validate the offline evidence for an approved first zoning frame."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import build_campaign
import check_table
import city_plan
import junction_review as jr
import pilot_continuity as pc
import pilot_evidence
import plan_executor as pe
import source_contract as sc
import work_order_lock
import zone_release
import zoning_pilot as zp
from _common import dump_json, identity_of, load_json, validate_identity


def _offline_only(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("试放证据封装禁止访问实时桥")


def _prepare(job: zone_release.ZoneRelease, snapshot: dict, approval_raw: bytes,
             history: dict | None) -> tuple[dict, list]:
    template = job.pilot_template()
    approved = template[zp.APPROVAL_FIELD]
    phase, op = approved["phase"], approved["step_id"]
    job.approval = json.loads(approval_raw.decode("utf-8-sig"))
    if Path(template["approval"]) != job.approval_path:
        raise zp.Rejected("PILOT_AUTHORITY", "须使用同目录同名正式批准原件")
    if reason := city_plan.check_approval(job.plan, job.approval, phase):
        raise zp.Rejected("PILOT_AUTHORITY", reason)
    zp.scope(job.approval, approval_path=job.approval_path, proposal=job.proposal,
             first=next(iter(job.listed.items())), phase=phase, plan_sha=job.sha, list_sha=job.list_sha)
    job.rules = build_campaign.release_rules(job.approval.get("zoning_release"))
    if job.rules.get("stopped_per_1000") != 4:
        raise zp.Rejected("PILOT_AUTHORITY", "正式批准未使用每千含迁入停驶 4 的口径")

    stamp = zp.native_snapshot(snapshot)
    who = identity_of(snapshot)
    if (validate_identity(who, require_revision=True) or who["synthetic"] is not False
            or who["save_id"] != job.plan.get("save_id") or who["save_id"] != job.approval.get("save_id")
            or job.plan.get("synthetic") is not False or job.approval.get("synthetic") is not False
            or job.approval.get("proposal_id") != job.proposal):
        raise zp.Rejected("PILOT_EVIDENCE_IDENTITY", "快照、方案与正式批准须属于同一个真实存档")
    job.who = {**who, "city_name": snapshot["state"].get("cityName")}
    job.state = load_json(str(path)) if (path := job.home / "state.json").is_file() else {}
    job.load_orders([phase])
    job.revision = int(who["revision"])
    if job.revision < max(1, job.floor(), job.state.get("revision", 0)):
        raise zp.Rejected("PILOT_SCENE", "快照早于当前工单数据版本")
    layout = [check_table.roads_digest(snapshot), check_table.facilities_digest(snapshot)]
    if None in layout:
        raise zp.Rejected("PILOT_SCENE", "快照未能计算道路和设施的完整布局指纹")
    job.pilot_native_stops(zone_release._SnapshotBridge(snapshot).read, stamp["frame"], live=False)
    stale, revision, prior_run = job.rebuild_from([phase], stamp["frame"], layout)
    if revision != job.revision:
        raise zp.Rejected("PILOT_ORDER_STALE", "目标期须按现行流程升 revision 重编")
    if zp.read_attempt(job.pilot_path()) is not None:
        raise zp.Rejected("PILOT_REVIEW_REQUIRED", "已存在试放发送记录，只能独立回读及复测")

    binding = {**stamp, "save_id": who["save_id"], "synthetic": False, "revision": revision,
               "run_id": who["run_id"] if stale else prior_run, "snapshot_run_id": who["run_id"],
               "wo_id": f"{job.proposal}-zones-{job.zones_path.stem}-{job.only}",
               "plan_sha256": job.sha, "approval_sha256": hashlib.sha256(approval_raw).hexdigest(),
               "list_sha256": job.list_sha, "batch_id": job.only, "step_id": op}
    if (step := job.order_state(op)) is not None:
        zp.require_pilot_step(step, job.orders_of[phase], job.batches[0][1][0], binding, job.approval, history,
                              archive_root=job.plan_path.parent.parent)
    elif history is not None:
        raise zp.Rejected("PILOT_HISTORY_INVALID", "当前工单没有可对账的历史发送标记")
    x0, z0, x1, z1 = job.listed[job.only][op]
    return binding, [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]


def _write_or_check(job: zone_release.ZoneRelease, snapshot: dict, payload: list | dict,
                    out: Path | None, *, request: bool) -> None:
    if request and out is None:
        return
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=out.parent if out else None, delete=False) as handle:
            temp = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
        if not request:
            job.pilot = temp
            job.pilot_evidence(snapshot)
        if out is not None:
            os.link(temp, out)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _request_junctions(snapshot: dict, cells: list[tuple[int, int]], plan: dict, polygon: list) -> dict:
    graph = snapshot["road_graph"]
    roads = jr._native_rows(graph["roads"], "road", "全城路网")
    refs = jr._native_rows(graph["junctions"], "node", "全城路网节点")
    nodes, edges = jr._index_graph(graph)
    if ("area" not in graph or graph["area"] is not None or type(graph.get("roadsMatched")) is not int
            or graph["roadsMatched"] != len(roads) or len(refs) != len(nodes)
            or len(roads) != len({index for index, _ in roads})):
        raise zp.Rejected("PILOT_ROADS_UNVERIFIED", "道路图不是完整的全城原生实体图")
    frontage = pilot_evidence._frontage(snapshot, cells, plan, edges, list(edges))
    names = {index: jr.junction_id(node["position"]) for index, node in nodes.items() if jr._is_junction(node)}
    paths, blocked, requested = [], [], set()
    continuity_nodes = set()
    use_continuity = pc.native_version(snapshot.get(sc.CITY_FACTS_BLOCK))

    def follow(edge: pc.Ref, index: int) -> tuple[int, list[pc.Ref]] | None:
        chain, visited = [], set()
        while index not in names and nodes.get(index, {}).get("outsideConnection") is not True:
            node, options = nodes.get(index, {}), edges.get(index, {})
            if not use_continuity or index in visited or not pc.eligible(node, options) or edge not in options:
                return None
            visited.add(index)
            chain.append(pc.entity(node["node"]))
            edge, = options.keys() - {edge}
            road = options[edge]
            index = road["endNode"] if road["startNode"] == index else road["startNode"]
        return index, chain

    for ref in sorted(frontage):
        road = roads[ref]
        ends = (road["startNode"], road["endNode"])
        candidates = []
        reason = []
        for index in ends:
            if index not in names:
                followed = follow(ref, index)
                if followed and followed[1]:
                    far, chain = followed
                    candidates.append({"continuity_chain": [pilot_evidence._ref_text(point) for point in chain],
                                       "next_junction": names.get(far),
                                       "native_external_node": nodes[far]["node"] if far not in names else None})
                    continuity_nodes.update(chain)
                    if far in names:
                        requested.add(names[far])
                    continue
                node = nodes.get(index)
                if node:
                    shown = f"{index}:{node['node']['version']}（roadsConnected={node['roadsConnected']}）"
                    if node["partOfBuilding"]:
                        shown += "为建筑内部节点"
                    elif node["outsideConnection"]:
                        shown += "为原生外联节点"
                else:
                    shown = f"{index}（缺节点实体）"
                reason.append(f"端点 {shown} 不在现装三岔以上逐进口采样范围")
                continue
            other_ends = []
            for next_ref, next_road in edges[index].items():
                if next_ref == ref:
                    continue
                far = next_road["endNode"] if next_road["startNode"] == index else next_road["startNode"]
                followed = follow(next_ref, far)
                chain = []
                if followed:
                    far, chain = followed
                node = nodes.get(far, {})
                if far not in names and node.get("outsideConnection") is not True:
                    other_ends.append(f"{far}（roadsConnected={node.get('roadsConnected')}）")
                    continue
                candidate = {"junction": names[index], "next_road": pilot_evidence._ref_text(next_ref),
                             "next_junction": names.get(far), "native_external_node": node["node"] if far not in names else None}
                if chain:
                    candidate["continuity_chain"] = [pilot_evidence._ref_text(point) for point in chain]
                    continuity_nodes.update(chain)
                candidates.append(candidate)
                requested.add(names[index])
                if far in names:
                    requested.add(names[far])
            if other_ends:
                reason.append(f"{names[index]} 的下一跳不可采且无原生外联：" + "、".join(other_ends))
        if candidates:
            paths.append({"frontage_road": pilot_evidence._ref_text(ref), "candidates": candidates})
        else:
            blocked.append(f"临街道路 {pilot_evidence._ref_text(ref)}：" + ("；".join(reason) or "没有可取证的下一跳"))
    if blocked:
        raise zp.Rejected("PILOT_ACCESS_UNVERIFIED", "。".join(blocked))

    site = {"polygon": polygon}
    baseline, _, ends = jr.affected_junctions(graph, site, route_nodes=set())
    if ends:
        raise zp.Rejected("PILOT_ROADS_UNVERIFIED", "影响范围存在未核路头：" + "、".join(ends))
    extra = sorted(requested - baseline.keys())
    jr._locate(nodes, requested)  # Keep the collector's ID uniqueness/lookup rule.
    return {"add_junction": extra, "continuity_node": [pilot_evidence._ref_text(ref) for ref in sorted(continuity_nodes)],
            "frontage_candidates": paths}


def pack(args: argparse.Namespace) -> dict:
    history_path = getattr(args, "pilot_history", None)
    history_sha = getattr(args, "pilot_history_sha256", None)
    if bool(history_path) != bool(history_sha):
        raise zp.Rejected("PILOT_HISTORY_INVALID", "--pilot-history 与 --pilot-history-sha256 须同时提供")
    history = {"path": str(history_path.resolve()), "sha256": history_sha.lower()} if history_path else None
    job = zone_release.ZoneRelease(args.plan, args.approval, args.zones, batch=args.batch, transport=_offline_only)
    snapshot = load_json(str(args.snapshot))
    binding, polygon = _prepare(job, snapshot, job.approval_path.read_bytes(), history)
    out = args.out.resolve() if args.out else None
    if out is not None:
        protected = (work_order_lock.ledger_path(work_order_lock.DEFAULT_LOCK_PATH), job.pilot_path(),
                     job.home / "state.json", job.order_path(job.phase_of(binding["step_id"])))
        if (args.out.is_symlink() or out.exists() or out.suffix.lower() != ".json"
                or out in {p.resolve() for p in protected}):
            raise zp.Rejected("PILOT_OUTPUT_CONFLICT", "输出须为新的普通 JSON 文件，不能覆盖原件或占用正式台账路径")

    if args.request:
        cells = pilot_evidence._cells(snapshot, job.batches[0][1][0]["expect"], binding["revision"], after=False)
        pilot_evidence._traffic_facts(snapshot)
        request = _request_junctions(snapshot, cells, job.plan, polygon)
        _write_or_check(job, snapshot, polygon, out, request=True)
        return {"status": "PILOT_REQUEST", "polygon": polygon, "proposal_id": job.proposal, "bindings": binding,
                "file": str(out) if out else None, "release_authorized": False, **request}

    review = load_json(str(args.junction_review))
    if not isinstance(review, dict) or review.get("proposal_id") != job.proposal:
        raise zp.Rejected("PILOT_EVIDENCE_IDENTITY", "路口前置须使用同一方案编号")
    payload = {"bindings": binding, "junction_review": review}
    if history is not None:
        payload[zp.HISTORY_FIELD] = history
    _write_or_check(job, snapshot, payload, out, request=False)
    return {"status": "PILOT_EVIDENCE_VERIFIED", "proof": job.pilot_proof, "file": str(out) if out else None,
            "release_authorized": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线封装同一暂停帧的原框快照与逐进口纯读证据。")
    for option in ("--plan", "--approval", "--zones", "--snapshot"):
        parser.add_argument(option, type=Path, required=True)
    parser.add_argument("--batch", required=True, help="正式登记的首批号")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request", action="store_true", help="预核可采路口，打印取样身份、原框多边形与需追加的路口编号")
    mode.add_argument("--junction-review", type=Path, help="原帧 --paused-read-only --preflight 的 JSON 原件")
    parser.add_argument("--pilot-history", type=Path, help="补划时的原已完成工单，仅供核对历史发送")
    parser.add_argument("--pilot-history-sha256", help="原已完成工单的归档 SHA-256")
    parser.add_argument("--out", type=Path, help="新 JSON 文件；请求模式写多边形，验证模式写 --pilot 证据，省略仅检查")
    try:
        dump_json(pack(parser.parse_args(argv)))
    except work_order_lock.LockError as exc:
        dump_json({"status": "DENY", "code": "PILOT_LOCK", "reason": str(exc), "release_authorized": False})
        return 2
    except (pe.Halt, AttributeError, OSError, ValueError, TypeError, KeyError) as exc:
        dump_json({"status": "DENY", "code": getattr(exc, "code", "PILOT_INPUT"),
                   "reason": getattr(exc, "reason", str(exc)), "release_authorized": False})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
