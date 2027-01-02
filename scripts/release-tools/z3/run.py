"""Run explicitly named steps from one compiled work order."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent.parent / "z2")]

import bridge_guard  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import drv  # noqa: E402
import plan_executor as pe  # noqa: E402
import rollback_slots  # noqa: E402
import traffic_execute  # noqa: E402
import work_order_lock  # noqa: E402
from _common import load_json  # noqa: E402


def _order_path(phase, op_ids, proposal, wo):
    folder = ROOT / "logs" / "work-orders"
    if wo is not None:
        return wo.resolve()
    if proposal is not None:
        if not proposal or proposal != Path(proposal).name or ":" in proposal or "\\" in proposal:
            raise ValueError("--proposal 须为方案编号；指定文件路径请用 --wo")
        return folder / f"{proposal}-p{phase}.json"
    matches = []
    for path in sorted(folder.glob(f"*-p{phase}.json")):
        order = load_json(str(path))
        if order["phase"] == phase and set(op_ids) <= {step["op_id"] for step in order["steps"]}:
            matches.append(path)
    if len(matches) != 1:
        raise ValueError(f"第 {phase} 期包含所列步骤的工单有 {len(matches)} 张，请明确 --proposal 或 --wo")
    return matches[0]


def _target(order, phase, op_id):
    if type(order["phase"]) is not int or order["phase"] != phase:
        raise ValueError(f"工单期次与命令中的第 {phase} 期不符")
    matches = [step for step in order["steps"] if step["op_id"] == op_id]
    if len(matches) != 1:
        raise ValueError(f"工单内 {op_id} 须恰好出现一次，实际 {len(matches)} 次")
    return matches[0]


def _unsent(step):
    recorded_send = step.get("was_sent") or any(key in step["result"] for key in ("sent_at", "sent_frame", "sent_revision"))
    return step["state"] == "pending" and step["attempts"] == 0 and not recorded_send


def _in_wave(step):
    """随整波发出、还没结清的步骤：执行器先问桥那一批做到哪，桥确认没开始的才会再发。"""
    return step["state"] in ("sent", "unknown") and "job" in step["result"]


def _read_back_only(step):
    """已经发过、没记成完成的加建件：只回读认账，不重发。"""
    return step["expect"]["kind"] == "building_upgrade" and step["state"] != "ok" and not _unsent(step) and not _in_wave(step)


def _outcome_known(step):
    """桥的回复本身说得清的步骤：划区回过成功，或游戏校验没过、桥写明什么都没动。成片铺路一批一起结，不在内。"""
    return "batch" not in step["result"] and (
        step["expect"]["kind"] == "zone" and pe._acknowledged(step) or pe._definite_refusal(step["result"].get("response")))


def _to_settle(step):
    """发过、还没结的这类步骤：执行器先读回，做成了记完成，没做成记没生效，这一次不重发。"""
    return step["state"] in ("sent", "unknown") and _outcome_known(step) or _in_wave(step)


def _half_levelled(step):
    """刷过几轮、还没到容差的地形整平：上几轮都已读回，接着刷。"""
    return step["expect"]["kind"] == "terrain" and step["state"] == "pending"


def _pending_target(step):
    if step["state"] == "ok":
        return False
    if step["state"] == "failed" and not _read_back_only(step):
        raise ValueError(f"{step['op_id']} 上次没做成，或现场对不上；先核对现场，这一批点名时去掉它，要重做先改方案再重编")
    if not _unsent(step) and not _read_back_only(step) and not _to_settle(step) and not _half_levelled(step):
        raise ValueError(f"{step['op_id']} 的工单记录不是未发送的待办；请回读上次结果，勿重发")
    return True


def _traffic_baseline_order(path, steps):
    """测试档的交通步骤要用测试档自己的锁和基准；主城的（live_city）照普通步骤办，返回 None。"""
    selected = [step for step in steps if traffic_execute.isolated_save_required(step)]
    if any(traffic_execute.write_profile(step.get("expect") or {}) != traffic_execute.ISOLATED_PROFILE for step in selected):
        raise ValueError("TRAFFIC_BASELINE_ORDER_MISMATCH: the isolated test marker is missing")
    return path if selected else None


def _save_baseline(token, traffic_order=None):
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "rollback_slots.py"), "save", "--lock-token", token]
    if traffic_order is not None:
        command += ["--isolated-traffic-order", str(traffic_order)]
    completed = subprocess.run(
        command,
        cwd=ROOT, capture_output=True, encoding="utf-8", check=False,
    )
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"code": "BASELINE_NO_RECEIPT", "exit_code": completed.returncode}
    if not isinstance(result, dict):
        return {"code": "BASELINE_NO_RECEIPT", "exit_code": completed.returncode}
    if result.get("code") == "SAVED" and (completed.returncode or not result.get("slot")):
        return {"code": "BASELINE_NOT_CONFIRMED", "exit_code": completed.returncode}
    return result


def _run_step(path, token, slot, op_id, tia_receipt=None):
    return pe.run(path, token, slot, max_ops=1, max_seconds=10**9, tia_receipt=tia_receipt,
                  wanted=lambda item: item["op_id"] == op_id and item["state"] != "ok", brief=False)


def _mayor_holds(order):
    try:
        return pe.mayor_holds(city_plan.load_plan(order["plan"]), order, load_json(order["approval"]))
    except (OSError, ValueError):
        return True  # 读不懂就逐框办，由执行器开工前照常报


def _rule(step):
    """放行规矩：相同的才能合成一组。普通设施点名时不等全城体检，和别的混在一组就会丢掉这一条。None 是永远单独办。"""
    kind = step["expect"]["kind"]
    if kind in ("sim", "checkpoint", traffic_execute.KIND) or not (_unsent(step) or _in_wave(step)):
        return None
    return ("zone" if kind == "zone" else "facility" if pe.plain_facility(step) else "other",
            bridge_guard._plan_zone_step(step), bridge_guard._audited_zone_step(step))


def _groups(order, pending, one_by_one=False):
    """连着点名、工单里也依次往后排、放行规矩相同的步骤合成一组，一次办完。

    有步骤扣着等市长，或拆过的东西还没还，就逐步办：这两样要在每步前后停。one_by_one 时只有划区合组，组里仍逐框停。
    """
    if order.get("restore") or "lines_before" in order or _mayor_holds(order):
        return [[op_id] for op_id in pending]
    place = {step["op_id"]: index for index, step in enumerate(order["steps"])}
    rules = {step["op_id"]: _rule(step) for step in order["steps"] if not one_by_one or step["expect"]["kind"] == "zone"}
    groups = []
    for op_id in pending:
        if (groups and rules.get(op_id) and rules.get(groups[-1][-1]) == rules[op_id]
                and place[op_id] > place[groups[-1][-1]]):
            groups[-1].append(op_id)
        else:
            groups.append([op_id])
    return groups


def _fit(group, kinds, room):
    """从头取到再多一座设施就跨过该另存进度的地方为止。"""
    count = 0
    for i, op_id in enumerate(group):
        count += kinds[op_id] in pe.FACILITY_KINDS
        if count > room:
            return group[:i]
    return group


def _attempts(path, token, slot, phase, order, pending, one_by_one=False, room=lambda: pe.FACILITIES_PER_SAVE, tia_receipt=None):
    """逐步交回 (步骤, 这一步的结果, 后面还没交回、但已随同一次请求发出的各步)。一组在执行器里一次准备、连着做，
    先预演、发送后逐步读回；执行器停在哪一步，就从那一步之后还没发过的重新起一次，和逐步运行时一样。
    one_by_one：一步没成就要停住后面的，不用整批请求。room：还能放几座设施就该另存进度。"""
    kinds = {step["op_id"]: step["expect"]["kind"] for step in order["steps"]}
    for whole in _groups(order, pending, one_by_one):
        while whole:
            group = _fit(whole, kinds, room())
            rest = whole[len(group):]
            before = {step["op_id"]: step for step in load_json(str(path))["steps"]}
            if settled := [op_id for op_id in group if before[op_id]["state"] == "ok"]:  # 续办时随同一波先读回认定了
                for op_id in settled:
                    yield op_id, {"ok": True, "code": "PHASE_PARTIAL", "op_id": None, "sent": 0, "reason": "随同一波读回，已记完成"}, []
                whole = [op_id for op_id in whole if op_id not in settled]
                continue
            if len(group) == 1:
                yield group[0], _run_step(path, token, slot, group[0], tia_receipt), []
                whole = rest
                continue
            names = frozenset(group)
            result = pe.run(path, token, slot, max_ops=len(group), max_seconds=10**9, tia_receipt=tia_receipt,
                            wanted=lambda item: item["op_id"] in names and item["state"] != "ok", brief=False, no_batch=one_by_one)
            steps = {step["op_id"]: step for step in load_json(str(path))["steps"]}
            clean = result["code"] in ("PHASE_DONE", "PHASE_PARTIAL")
            left = [op_id for op_id in group if steps[op_id]["state"] != "ok"]
            # 停在组外（开工前核对、收尾核对）时记在第一步没做成的头上；都做成了就记在最后一步。
            at = None if clean else result["op_id"] if result["op_id"] in names else (left or group)[0 if left else -1]
            # 桥做不了的那一步记下跳过以后，执行器没有往下做。
            stuck = next((op_id for op_id in left if (result.get("blocked") or {}).get(op_id) in pe.UNSUPPORTED_CODES), None) if clean else at
            cut = group.index(stuck) + 1 if stuck else len(group)
            tried = [op_id for i, op_id in enumerate(group) if i < cut or not _unsent(steps[op_id])]
            whole = [op_id for op_id in group[cut:] if _unsent(steps[op_id])] + rest
            wrong = (result["reason"].get("by_step") or {}) if result["code"] in ("READBACK_MISMATCH", "STEP_UNKNOWN") else {}
            # 这次发过的；上次整波留下、这次只读回的不算。
            sent = {op_id for op_id in tried if steps[op_id]["result"].get("sent_at")
                    and any(steps[op_id]["result"].get(key) != before[op_id]["result"].get(key) for key in ("sent_at", "job"))}
            # 拆挡路的自长建筑也算发送：停在哪一步就算在哪一步头上，逐步运行时它因此不能当作没发过。
            extra = max(0, result["sent"] - len(sent))
            rows = []
            for op_id in tried:
                step = steps[op_id]
                own = {**result, "sent": int(op_id in sent) + (extra if op_id == (at or tried[-1]) else 0),
                       "demolished": result.get("demolished", []) if op_id == tried[-1] else []}  # 整组合计，只记在末一步
                if op_id != tried[-1]:
                    own.pop("interventions", None)
                if over := (result.get("zoned_over") or {}).get(op_id):
                    own["zoned_over"] = {op_id: over}
                else:
                    own.pop("zoned_over", None)
                if op_id != at and step["state"] == "ok":
                    own.update(ok=True, code="PHASE_PARTIAL", op_id=None, reason="和同组的步骤一次办完")
                elif op_id in wrong:  # 整批里可能不止一步没做成，各记各的读回
                    own.update(op_id=op_id, reason={"found": wrong[op_id], "response": step["result"].get("response")})
                elif op_id != at:
                    own["op_id"] = op_id
                rows.append((op_id, own))
            for i, (op_id, own) in enumerate(rows):
                yield op_id, own, rows[i + 1:]


def _receipt(phase, result, *, traffic_test=False):
    base = work_order_lock.traffic_root(bridge_guard.DEFAULT_LOCK_PATH) if traffic_test else ROOT / "logs"
    folder = base / "release-tools" / "z3"
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", prefix=f"r{phase}_", suffix=".json", dir=folder,
                            encoding="utf-8", delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, default=str)
        stream.write("\n")
        return Path(stream.name)


# 主工单和隔离副本里必须一致的身份。run_id 和 revision 每次采集都变，另按先后核。
SAME_ORDER = ("wo_id", "proposal_id", "phase", "save_id", "synthetic", "city_name", "plan_sha256")


def _same_run(receipt, source_path, result):
    """这份回执是不是这份副本跑出来的：回执记着工单路径就比路径；旧回执没记，比发送那一帧和随后的存档。"""
    if ran := receipt.get("work_order"):
        return Path(ran).resolve() == source_path
    if not result.get("sent_at") or type(result.get("sent_frame")) is not int:
        return False
    when = rollback_slots._when
    return any(archive.get("frame") == result["sent_frame"] and when(result["sent_at"]) <= when(archive.get("saved_at"))
               for archive in receipt.get("archives") or [])


def _record_elsewhere(path, phase, op_ids, source_path, receipt_path, proposal=None):
    """把别处那份工单做成的步骤写回主工单，只改账、不碰游戏。有一步对不上就整批不写。"""
    source, receipt = load_json(str(source_path)), load_json(str(receipt_path))
    rows = {row.get("requested_op_id"): row for row in receipt.get("steps") or [receipt]}
    order = load_json(str(path))
    _check_proposal(order, proposal)
    token = drv.take(source)  # 免得写账时另有人在用这张工单；做成以后读回过旧档的，取锁时就会被台账拦下
    try:
        order = load_json(str(path))
        if wrong := [key for key in SAME_ORDER if order.get(key) != source.get(key)]:
            raise ValueError(f"两份工单的 {'、'.join(wrong)} 不一致，不是同一张工单")
        if source["revision"] < order["revision"]:
            raise ValueError(f"做成的那份是 revision {source['revision']}，主工单已按 {order['revision']} 重编；直接点名运行，执行器会按现场认账")
        recorded = []
        for op_id in op_ids:
            ours, theirs, row = _target(order, phase, op_id), _target(source, phase, op_id), rows.get(op_id)
            if ours["state"] == "ok":
                continue
            if not _unsent(ours):
                raise ValueError(f"{op_id} 在主工单里已有发送记录，须先回读那一次")
            if any(ours.get(key) != theirs.get(key) for key in ("source", "route", "params", "expect")):
                raise ValueError(f"{op_id} 在两份工单里的内容不同")
            if row is None or row.get("wo_id") != order["wo_id"] or row.get("step_state") != "ok" or theirs["state"] != "ok":
                raise ValueError(f"{op_id} 没有已读回完成的回执")
            if not _same_run(receipt, source_path, theirs["result"]):
                raise ValueError(f"{op_id}：这份回执不是这份副本跑出来的（工单路径或发送帧、存档时间对不上），请核对是不是拿了演练的文件")
            ours.update(state="ok", attempts=theirs["attempts"], result={**theirs["result"], "recorded_from": {
                "work_order": str(source_path), "receipt": str(receipt_path), "run_id": source["run_id"], "revision": source["revision"]}})
            recorded.append(op_id)
        for key in ("removed", "restore"):  # 这几步拆过的东西跟着过来，还没还的照样欠着
            have = {pe._record_key(record) for record in order.get(key, [])}
            if moved := [r for r in source.get(key, []) if r["op"] in recorded and pe._record_key(r) not in have]:
                order[key] = [*order.get(key, []), *moved]
                order.update({k: source[k] for k in ("outside_before", "lines_before") if k in source and k not in order})
        if recorded:
            pe._save(path, order)
        already = [op_id for op_id in op_ids if op_id not in recorded]
        done = _receipt(phase, {"code": "RECORDED", "sent": 0, "work_order": str(path), "recorded": recorded, "already_complete": already,
                                "from_work_order": str(source_path), "from_receipt": str(receipt_path)})
        print(f"{phase} RECORDED sent=0 写回={'、'.join(recorded) or '无'} 原已完成={'、'.join(already) or '无'} 回执={done}")
        return 0
    finally:
        drv.drop(token)


def _run(path, phase, op_id, proposal=None, tia_receipt=None):
    order = load_json(str(path))
    _check_proposal(order, proposal)
    selected = _target(order, phase, op_id)
    if not _pending_target(selected):
        print(f"ALREADY_COMPLETE {op_id} sent=0（工单已记完成）")
        return 0

    isolated_order = _traffic_baseline_order(path, [selected])
    mode = (order.get("construction_snapshot") or {}).get("traffic_isolation_mode")
    scoped = isolated_order is not None and mode == traffic_execute.SAME_ROOT_ISOLATION
    receipt_scope = {"traffic_test": True} if scoped else {}
    token = drv.take(order, traffic_test=True) if scoped else drv.take(order)
    try:
        if load_json(str(path)) != order:
            raise ValueError("取得工单锁时工单已经变化；请重新核对目标及身份")
        baseline = _save_baseline(token, traffic_order=isolated_order) if isolated_order is not None else _save_baseline(token)
        if baseline.get("code") != "SAVED":
            final = {**baseline, "sent": 0, "requested_op_id": op_id}
            receipt = _receipt(phase, final, **receipt_scope)
            print(f"{phase} {final.get('code')} sent=0 op={op_id} 回执={receipt}")
            return 1
        result = _run_step(path, token, baseline["slot"], op_id, tia_receipt)
        step = _target(load_json(str(path)), phase, op_id)
        final = {"work_order": str(path), "baseline_slot": baseline["slot"], **_step_record(path, phase, op_id, result)}
        receipt = _receipt(phase, final, **receipt_scope)
        print(f"{phase} {result['code']} sent={result['sent']} op={op_id} state={step['state']} 回执={receipt}{_traffic_note(step, result)}")
        return 0 if result["code"] in ("PHASE_DONE", "PHASE_PARTIAL") and step["state"] == "ok" else 1
    finally:
        drv.drop(token)


def _preview_only(path, phase, op_ids, proposal=None):
    """只预演点名步骤，写回执。不存基准、不发送、不改工单。"""
    if len(set(op_ids)) != len(op_ids):
        raise ValueError("同一批点名步骤不可重复")
    order = load_json(str(path))
    _check_proposal(order, proposal)
    if done := [op_id for op_id in op_ids if _target(order, phase, op_id)["state"] in ("ok", "sent", "unknown")]:
        raise ValueError(f"{'、'.join(done)} 已建成或发送过，不用预演")
    token = drv.take(order)
    try:
        result = {"work_order": str(path), "requested_op_ids": op_ids, **pe.preview_steps(path, token, op_ids)}
    except pe.Halt as halt:
        result = {"work_order": str(path), "requested_op_ids": op_ids, "code": halt.code, "reason": halt.reason, "sent": 0, "previews": []}
    except bridge_guard.BridgeGuardError as exc:
        result = {"work_order": str(path), "requested_op_ids": op_ids, "code": exc.code, "reason": str(exc), "sent": 0, "previews": []}
    finally:
        drv.drop(token)
    receipt = _receipt(phase, result)
    print(f"{phase} {result['code']} sent=0 只预演（没看审批、体检和路口签字）回执={receipt}")
    if result.get("reason"):
        print(f"  {json.dumps(result['reason'], ensure_ascii=False)[:300]}")
    for row in (row for row in result["previews"] if not row.get("whole")):
        more = f" 等 {len(row['ops'])} 步" if len(row["ops"]) > 6 else ""
        word = {"ok": "能建", "refused": "会被拒", "later": "现在看不出"}[row["result"]]
        errors = [f"{e.get('type')}({(e.get('position') or {}).get('x')},{(e.get('position') or {}).get('z')})"
                  for reply in row["previews"] if isinstance(reply.get("body"), dict) for e in reply["body"].get("errors") or [] if isinstance(e, dict)]
        why = f"，{row['code']} {'；'.join(errors[:4]) or json.dumps(row.get('reason'), ensure_ascii=False)[:200]}" if "code" in row else ""
        print(f"  {'、'.join(row['ops'][:6])}{more}：{word}{'，' + row['note'] if row.get('note') else ''}{why}".replace("\n", " "))
    return 0 if result["code"] == "PREVIEW_PASSED" else 1


def _check_proposal(order, proposal):
    if proposal is not None and order.get("proposal_id") != proposal:
        raise ValueError(f"命令指定方案 {proposal}，工单内登记方案为 {order.get('proposal_id')!r}，请核对工单")


def _batch_receipt(phase, result, **scope):
    grown = [c for row in result["steps"] if (c := row.get("capacity")) and None not in (c["before"], c["after"])]
    if grown:
        result = {**result, "capacity_added": sum(c["after"] - c["before"] for c in grown)}
    receipt = _receipt(phase, result, **scope)
    note = f" 新增容量={result['capacity_added']}（{len(grown)} 座读到装前装后）" if grown else ""
    print(f"{phase} {result['code']} sent={result['sent']}{note} 回执={receipt}")
    return 0 if result["code"] == "BATCH_COMPLETE" else 1


def _preview_cleared(preview):
    if not isinstance(preview, dict) or preview.get("preview") is not True or preview.get("applied") is not False:
        return False
    unchanged = preview.get("unchanged") or {}
    if not isinstance(unchanged, dict):
        return False
    residue = unchanged.get("residue") or {}
    return (unchanged.get("status") == "PASS" and unchanged.get("changed") == []
            and isinstance(residue, dict)
            and all(type(residue.get(key)) is int and residue[key] == 0 for key in ("temp", "errorMarkers", "definitions")))


def _can_continue(result, step):
    if pe.traffic_not_written(step, result["code"]):
        return True  # 主城交通步骤没写进去，或已读回原样。结果说不清的是 STEP_UNKNOWN，不在内。
    if step["state"] == "failed" and _outcome_known(step) and (
            result["code"] == "REQUEST_REFUSED" or result["code"] == "READBACK_MISMATCH" and step["expect"]["kind"] == "zone"):
        return True  # 已读回：游戏拒绝、现场没建，或划区没划上、只划上一部分。别的步骤读回对不上仍要停。
    if step["expect"]["kind"] == "building_upgrade" and _in_wave(step) and result["code"] == "STEP_UNKNOWN" and not result["sent"]:
        return True  # 上次整波里结果不明的加建件：这次只读回，没有重发，同 confirm_sent 读不到的那一所，别的照常。
    if _half_levelled(step) and not result["sent"] and result.get("blocked", {}).get(step["op_id"]) in (pe.MAYOR_HOLD, "BRIDGE_UNSUPPORTED"):
        return True  # 地形整平没按编号批准，或桥没打开地形写入：只停这一处，别的照做。
    if result["sent"] or not _unsent(step):
        return False
    if result["code"] == "DEPENDENCY_PENDING" or (
            result["code"] == "PHASE_PARTIAL" and result.get("blocked", {}).get(step["op_id"]) in ("DEPENDENCY_PENDING", pe.TRAFFIC_STALE, pe.TRAFFIC_WRONG_BRIDGE)):
        return True  # 原执行器在预演前就根据工单依赖拒绝本步，或主城交通步骤的读数作废了、桥不对。
    if result["code"] in ("BUILDING_NOT_FOUND", "UPGRADE_REFUSED"):
        return True  # 加建件在预演前认主体、读可装清单时就停下了，桥的原话在回执的 reason 里。
    reason = result.get("reason") or {}
    if not isinstance(reason, dict):
        return False
    if result["code"] == "PREVIEW_FAILED":
        return pe._skippable(pe.Halt(result["code"], reason), step["expect"]["kind"])
    recorded = step["result"]
    if result["code"] == "STOP_LINE":
        related = reason.get("related")
        return (reason.get("op") == step["op_id"] and isinstance(related, list) and bool(related)
                and not recorded.get("cleared_growables")
                and ("preview" not in recorded or _preview_cleared(recorded["preview"])))
    if result["code"] == "DEMOLISH_PROTECTED" and step["expect"]["kind"] == "zone":
        return _preview_cleared(recorded.get("preview"))  # 这一框压着受保护的地块，预演后就停了、没有发送。
    if result["code"] not in ("PREVIEW_BLOCKED", "NEEDS_APPROVAL", "PREVIEW_WARNING"):
        return False
    preview = reason.get("body") if reason.get("status") == 200 else recorded.get("preview")
    return _preview_cleared(preview)


def _traffic_note(step, result):
    """主城交通步骤没做成时，停止码和说明直接印出来，不用去翻回执。"""
    if step["expect"].get("live_city") is not True or step["state"] == "ok":
        return ""
    code, reason = (result.get("blocked") or {}).get(step["op_id"], result["code"]), result.get("reason")
    note = (result.get("traffic_notes") or {}).get(step["op_id"]) or pe.traffic_note(code, reason)
    return f" {step['op_id']} {code}{f'：{note}' if note else ''}"


def _step_record(path, phase, op_id, result):
    """一步的回执。加建件另带主体装前装后的容量。"""
    step = _target(load_json(str(path)), phase, op_id)
    capacity = step["result"].get("capacity") if step["state"] == "ok" else None
    return {**result, "requested_op_id": op_id, "step_state": step["state"], **({"capacity": capacity} if capacity else {})}


def _archive(saver, progress, traffic_order=None):
    archive = saver.archive(traffic_order=traffic_order) if traffic_order is not None else saver.archive()
    progress["archives"].append(archive)
    return archive["ok"]


def _run_batch(path, phase, op_ids, proposal, *, stop_on_refusal=False, tia_receipt=None):
    if len(set(op_ids)) != len(op_ids):
        raise ValueError("同一批点名步骤不可重复")
    order = load_json(str(path))
    _check_proposal(order, proposal)
    selected = [_target(order, phase, op_id) for op_id in op_ids]
    pending = [step["op_id"] for step in selected if _pending_target(step)]
    sent_before = [step["op_id"] for step in selected if step["op_id"] in pending and _read_back_only(step)]
    progress = {"work_order": str(path), "requested_op_ids": op_ids, "already_complete": [op_id for op_id in op_ids if op_id not in pending],
                "steps": [], "refused": [], "archives": [], "sent": 0}
    isolated_order = _traffic_baseline_order(path, selected)
    if isolated_order is not None and any(not traffic_execute.isolated_save_required(step) for step in selected):
        raise ValueError("TRAFFIC_SCOPE_MIXED: the isolated batch can contain only traffic test operations")
    mode = (order.get("construction_snapshot") or {}).get("traffic_isolation_mode")
    scoped = isolated_order is not None and mode == traffic_execute.SAME_ROOT_ISOLATION
    receipt_scope = {"traffic_test": True} if scoped else {}
    if not pending:
        return _batch_receipt(phase, {**progress, "code": "BATCH_COMPLETE"}, **receipt_scope)

    token = drv.take(order, traffic_test=True) if scoped else drv.take(order)
    try:
        if load_json(str(path)) != order:
            raise ValueError("取得工单锁时工单已经变化；请重新核对目标及身份")
        for op_id in sent_before:
            result = pe.confirm_sent(path, token, op_id)
            progress["steps"].append(_step_record(path, phase, op_id, result))
            if result["code"] != "ALREADY_INSTALLED":
                progress["refused"].append(op_id)
        pending = [op_id for op_id in pending if op_id not in sent_before]
        if not pending or progress["refused"] and stop_on_refusal:
            return _batch_receipt(phase, {**progress, "code": "BATCH_PARTIAL" if progress["refused"] else "BATCH_COMPLETE"}, **receipt_scope)
        save_scope = {"traffic_order": isolated_order} if isolated_order is not None else {}
        baseline = _save_baseline(token, **save_scope)
        if baseline.get("code") != "SAVED":
            return _batch_receipt(phase, {**progress, **baseline}, **receipt_scope)
        slot = progress["baseline_slot"] = baseline["slot"]
        saver = rollback_slots.Rollback(token, traffic_test=True) if scoped else rollback_slots.Rollback(token)
        facilities = 0
        unsaved = False

        def sent_along(late):
            """批次停在前面一框时，同一次整批请求里已经发出的各框照实记进回执。"""
            for op_id, result in late:
                progress["steps"].append(_step_record(path, phase, op_id, result))
                progress["sent"] += result["sent"]
                if progress["steps"][-1]["step_state"] == "failed":
                    progress["refused"].append(op_id)

        for op_id, result, late in _attempts(path, token, slot, phase, order, pending, one_by_one=stop_on_refusal,
                                             room=lambda: pe.FACILITIES_PER_SAVE - facilities, tia_receipt=tia_receipt):
            step = _target(load_json(str(path)), phase, op_id)
            progress["steps"].append(_step_record(path, phase, op_id, result))
            progress["sent"] += result["sent"]
            if note := _traffic_note(step, result):
                print(f"{phase}{note}")
            if result["code"] not in ("PHASE_DONE", "PHASE_PARTIAL") or step["state"] != "ok":
                if _can_continue(result, step):
                    progress["refused"].append(op_id)
                    unsaved = unsaved or bool(result["sent"])
                    if stop_on_refusal:
                        progress.update(stopped_at=op_id, stop_code=result["code"])
                        break
                    continue
                sent_along(late)
                return _batch_receipt(phase, {**progress, "code": "BATCH_STOPPED", "stopped_at": op_id,
                                               "stop_code": result["code"]}, **receipt_scope)
            if result["sent"]:
                unsaved = True
                if step["expect"]["kind"] in pe.FACILITY_KINDS:
                    facilities += 1
            if facilities == pe.FACILITIES_PER_SAVE:
                if not _archive(saver, progress, **save_scope):
                    return _batch_receipt(phase, {**progress, "code": "BATCH_ARCHIVE_INCOMPLETE"}, **receipt_scope)
                facilities, unsaved = 0, False
        if unsaved and not _archive(saver, progress, **save_scope):
            return _batch_receipt(phase, {**progress, "code": "BATCH_ARCHIVE_INCOMPLETE"}, **receipt_scope)
        if progress["refused"]:
            return _batch_receipt(phase, {**progress, "code": "BATCH_PARTIAL"}, **receipt_scope)
        return _batch_receipt(phase, {**progress, "code": "BATCH_COMPLETE"}, **receipt_scope)
    finally:
        drv.drop(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description="在同一期已编工单内按顺序办理点名步骤。游戏须由获授权的施工席事先停稳。")
    parser.add_argument("phase", type=int, help="分期期次")
    parser.add_argument("op_id", nargs="+", help="同一张工单内的步骤编号，按给出的顺序办理")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--proposal", help="方案编号；默认查找相同期次、包含全部点名步骤的唯一工单")
    source.add_argument("--wo", type=Path, help="指定已编制的工单 JSON 路径")
    parser.add_argument("--stop-on-refusal", action="store_true", help="批次步骤未成功时停止后续步骤")
    parser.add_argument("--preview-only", action="store_true", help="只预演点名步骤并写回执：不存基准、不发送、不改工单")
    parser.add_argument("--record-from", type=Path, metavar="工单",
                        help="只改账不施工：把这份工单（同一张工单的隔离副本）里已读回完成的点名步骤写回 --wo 或 --proposal 指定的主工单")
    parser.add_argument("--receipt", type=Path, help="配合 --record-from：那次执行的 z3 回执")
    parser.add_argument("--tia-receipt", type=Path, help="本工单的 TIA 准入回执，原样交给执行器核对；高密住宅、商业加密等步骤要附")
    args = parser.parse_args(argv)
    if (args.record_from is None) != (args.receipt is None) or args.record_from and not (args.wo or args.proposal):
        parser.error("--record-from 和 --receipt 要一起给，并用 --wo 或 --proposal 指定主工单")
    if args.preview_only and (args.record_from or args.stop_on_refusal):
        parser.error("--preview-only 不和 --record-from、--stop-on-refusal 一起用")
    if args.tia_receipt and (args.preview_only or args.record_from):
        parser.error("--tia-receipt 只在施工时用，--preview-only 和 --record-from 不核对 TIA")
    try:
        path = _order_path(args.phase, args.op_id, args.proposal, args.wo)
        if args.preview_only:
            return _preview_only(path, args.phase, args.op_id, args.proposal)
        if args.record_from:
            return _record_elsewhere(path, args.phase, args.op_id, args.record_from.resolve(), args.receipt.resolve(), args.proposal)
        tia_receipt = load_json(str(args.tia_receipt)) if args.tia_receipt else None
        if len(args.op_id) == 1 and not _read_back_only(_target(load_json(str(path)), args.phase, args.op_id[0])):
            return _run(path, args.phase, args.op_id[0], args.proposal, tia_receipt)
        return _run_batch(path, args.phase, args.op_id, args.proposal, stop_on_refusal=args.stop_on_refusal, tia_receipt=tia_receipt)
    except (OSError, ValueError, KeyError, work_order_lock.LockError) as exc:
        print(f"工单未完成。{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
