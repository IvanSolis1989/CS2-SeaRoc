#!/usr/bin/env python3
"""登记市长已经明确批准的原清单首批唯一框授权。默认只读预检。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

import build_campaign
import city_plan
import jam_tolerance
import plan_executor
import work_order_lock
import zone_release
import zoning_pilot as zp
from _common import dump_json


def _strict_object(raw: bytes) -> dict:
    def members(pairs: list[tuple]) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 存在重复键")
        return result

    result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=members)
    if not isinstance(result, dict):
        raise ValueError("JSON 须为对象")
    return result


def _source_evidence(args: argparse.Namespace, sources: dict[Path, bytes], grant: dict, save_id: str) -> str:
    path = args.delegation.resolve()
    lines = sources[path].decode("utf-8-sig").splitlines()
    if not 1 <= args.line <= len(lines) or not args.quote.strip() or not args.approved_by.strip():
        raise zp.Rejected("PILOT_DELEGATION", "委托行号、批准人和原话须真实有效")
    line = lines[args.line - 1].strip()
    attribution = r"^-\s+" + re.escape(args.approved_by) + r"\s+\d{4}-\d{2}-\d{2}\b"
    origin = re.match(attribution + r"[^「]*直接(?:要求|回复|答复|批准)\s*「([^」]+)」", line)
    if not origin or origin[1] != args.quote:
        raise zp.Rejected("PILOT_DELEGATION", "委托原件指定行的批准人及首段原话须逐字相符")
    recorded_scope = line[origin.end():]
    batch_and_step = re.escape(grant["batch_id"]) + r"\s*/\s*" + re.escape(grant["step_id"])
    fingerprints = re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", recorded_scope.casefold())
    if (not re.search(r"存档\s*" + "`" + re.escape(save_id) + "`", recorded_scope)
            or not re.search("`" + batch_and_step + "`", recorded_scope)
            or not re.search(r"第\s*" + str(grant["phase"]) + r"\s*期", recorded_scope)
            or any(grant[key] not in fingerprints for key in ("plan_sha256", "list_sha256"))):
        raise zp.Rejected("PILOT_DELEGATION", "原话后的委托范围须明确绑定存档、分期、首批唯一框及两份指纹")
    relative = path.relative_to(path.parent.parent.parent).as_posix()
    line_sha = hashlib.sha256(lines[args.line - 1].encode("utf-8")).hexdigest()
    return f"{relative}:{args.line} (行 SHA-256 {line_sha}) 「{args.quote}」"


def _assert_idle(lock: Path) -> None:
    try:
        lock.lstat()
    except FileNotFoundError:
        return
    raise zp.Rejected("PILOT_LOCK", "工单锁仍存在，等待现场观察或施工完结后再登记")


def _unchanged(sources: dict[Path, bytes], lock: Path) -> None:
    if any(path.read_bytes() != original for path, original in sources.items()):
        raise zp.Rejected("PILOT_SOURCE_CHANGED", "预检期间有原件变化，须重新核对")
    _assert_idle(lock)


def _with_grant(raw: bytes, grant: dict) -> bytes:
    """只插入顶层授权字段，所有原字段、排版和历史记录保留原始字节。"""
    ending = raw.rfind(b"}")
    before = raw[:ending].rstrip()
    encoded = json.dumps({zp.APPROVAL_FIELD: grant}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return before + b"," + encoded[1:-1] + raw[len(before):]


def _publish(path: Path, approval: dict, grant: dict, sources: dict[Path, bytes], lock: Path) -> bytes:
    body = _with_grant(sources[path], grant)
    expected = {**approval, zp.APPROVAL_FIELD: grant}
    if _strict_object(body) != expected:
        raise zp.Rejected("PILOT_WRITE_CHECK", "无法保留原批准及所有既有字段")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".pilot-register.tmp")
    stage = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(stage, stat.S_IMODE(path.stat().st_mode))
        try:
            with work_order_lock.acquisition_guard(lock):
                # 其他审批写者仍按总控安装窗口约定串行。
                _unchanged(sources, lock)
                os.replace(stage, path)
                if path.read_bytes() != body:
                    raise zp.Rejected("PILOT_WRITE_CHECK", "登记后原件读回不一致，由总控核对")
        except work_order_lock.LockBusyError as exc:
            raise zp.Rejected("PILOT_LOCK", str(exc)) from exc
    finally:
        stage.unlink(missing_ok=True)
    return body


def register(args: argparse.Namespace) -> dict:
    plan_path, path, zones, delegation = (x.resolve() for x in (args.plan, args.approval, args.zones, args.delegation))
    if (len({plan_path, path, zones, delegation}) != 4 or args.approval.is_symlink()
            or path.parent != plan_path.parent or delegation.parent != plan_path.parent or delegation.suffix.lower() != ".md"):
        raise zp.Rejected("PILOT_INPUT", "须使用彼此独立的方案、同目录正式批准和委托原件及原清单")
    lock = plan_path.parent.parent / work_order_lock.DEFAULT_LOCK_PATH.name
    _assert_idle(lock)
    sources = {x: x.read_bytes() for x in (plan_path, path, zones, delegation)}
    _strict_object(sources[plan_path])
    _strict_object(sources[zones])
    approval = _strict_object(sources[path])

    def offline_only(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("登记禁止访问实时桥")
    job = zone_release.ZoneRelease(plan_path, path, zones, batch=args.batch, transport=offline_only)
    template = job.pilot_template()
    grant = template[zp.APPROVAL_FIELD]
    if (Path(template["approval"]) != path or grant["step_id"] != args.step
            or grant["plan_sha256"] != args.plan_sha256.lower() or grant["list_sha256"] != args.list_sha256.lower()):
        raise zp.Rejected("PILOT_AUTHORITY", "必须是同目录正式批准和原清单首批唯一框，方案及清单指纹须相符")
    save_id = job.plan.get("save_id")
    if (type(approval.get("schema_version")) is not int or approval["schema_version"] != 1
            or approval.get("proposal_id") != job.proposal or not isinstance(save_id, str) or not save_id.strip()
            or approval.get("save_id") != save_id or approval.get("synthetic") is not False
            or job.plan.get("synthetic") is not False):
        raise zp.Rejected("PILOT_AUTHORITY", "批准与正式方案须绑定同一真实存档和方案")
    if reason := city_plan.check_approval(job.plan, approval, grant["phase"]):
        raise zp.Rejected("PILOT_AUTHORITY", reason)
    if errors := jam_tolerance.read(approval)[1]:
        raise zp.Rejected("JAM_TOLERANCE_INVALID", "；".join(errors))
    if build_campaign.release_rules(approval.get("zoning_release")).get("stopped_per_1000") != 4:
        raise zp.Rejected("PILOT_AUTHORITY", "现行正式批准的每千含迁入停驶线须为 4")
    grant.update(approved_by=args.approved_by, evidence=_source_evidence(args, sources, grant, save_id))
    zp.scope({**approval, zp.APPROVAL_FIELD: grant}, approval_path=path, proposal=job.proposal,
             first=next(iter(job.listed.items())), phase=grant["phase"], plan_sha=job.sha, list_sha=job.list_sha)
    original = sources[path]
    if zp.APPROVAL_FIELD in approval:
        existing = approval[zp.APPROVAL_FIELD]
        if json.dumps(existing, sort_keys=True) != json.dumps(grant, sort_keys=True):
            raise zp.Rejected("PILOT_GRANT_CONFLICT", "已有不同的专项授权，原件保持原样")
        _unchanged(sources, lock)
        status, actual = "ALREADY_REGISTERED", original
    elif args.confirm:
        actual = _publish(path, approval, grant, sources, lock)
        status = "REGISTERED"
    else:
        _unchanged(sources, lock)
        status, actual = "PRECHECK", original
    return {"ok": True, "status": status, "approval": str(path), "save_id": save_id,
            "approval_sha256_before": hashlib.sha256(original).hexdigest(),
            "approval_sha256_after": hashlib.sha256(actual).hexdigest(), zp.APPROVAL_FIELD: grant}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("plan", "approval", "zones", "delegation"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--line", required=True, type=int, help="委托原件中的授权范围记录行号，从 1 开始")
    parser.add_argument("--approved-by", required=True)
    parser.add_argument("--quote", required=True, help="该委托行的首段市长原话，不包含外层引号「」")
    parser.add_argument("--plan-sha256", required=True, help="正式方案内容指纹")
    parser.add_argument("--list-sha256", required=True, help="冻结清单文件 SHA-256")
    parser.add_argument("--batch", required=True)
    parser.add_argument("--step", required=True)
    parser.add_argument("--confirm", action="store_true", help="总控在锁空窗口确认登记，默认只读")
    try:
        result = register(parser.parse_args(argv))
    except (zp.Rejected, plan_executor.Halt) as exc:
        result = {"ok": False, "status": "DENIED", "code": exc.code, "reason": str(exc)}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result = {"ok": False, "status": "DENIED", "code": "PILOT_INPUT", "reason": str(exc)}
    dump_json(result)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
