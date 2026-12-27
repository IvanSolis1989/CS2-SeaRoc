#!/usr/bin/env python3
"""order_list.py — 编单结束时的清单：每期能不能开工、被什么挡、谁来解、下一步跑什么。

只把别处已经判好的结论收到一起，供 plan_executor.py 的 compile 和 refresh 输出；不放行、不拦截，开工时各项照旧再核一遍。
方案里要先看的警告取自 plan_review 的 review_first；TIA 认定、市长扣留和施工时用的是同一个判断。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import city_plan  # noqa: E402
import consultation  # noqa: E402
import plan_clearance  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
IDS_MAX = 6
READY, PARTLY, NOT_READY = "可以开工", "能开工，有步骤做不成", "不能开工"
MAYOR, DIRECTOR, ANALYST = "市长定，主控登记", "主控", "snapshot-analyst"
APPROVE = 'python scripts/city_plan.py approve --plan {plan} --phases {no} --approved-by 市长 --evidence "市长原话"'
COMPILE = "python scripts/plan_executor.py compile --plan {plan} --phases {no} --snapshot <快照>"
# 编不成的原因 → (谁来解, 怎么解, 下一步的命令)
WAYS = {
    "PHASE_NOT_APPROVED": (MAYOR, "问市长批不批这一期；批了登记，再编这一期", APPROVE),
    "APPROVAL_STALE": (MAYOR, "批准之后方案又改过：把改了什么报市长，重新登记后再编", APPROVE),
    "APPROVAL_MISSING": (MAYOR, "还没有批准文件：市长批准后登记，再编", APPROVE),
    "APPROVAL_INCOMPLETE": (MAYOR, "批准文件缺批准人或证据，重新登记", APPROVE),
    "T0_APPROVAL_MISSING": (MAYOR, "要拆改快速路或主干路，市长须点名批准，登记时加 --t0 编号", APPROVE + " --t0 <编号>"),
    "COMPARE_MISSING": (MAYOR, "出新旧两张对比图给市长看过，登记时用 --compare 编号=图片 附上", APPROVE + " --t0 <编号> --compare <编号>=<图片>"),
    "IDENTITY_REQUIRED": (ANALYST, "快照没有 run_id 或 revision，重新采集", COMPILE),
    "IDENTITY_MISMATCH": (DIRECTOR, "旧工单或方案属于另一座城市：核对存档，确认后移走旧工单", COMPILE),
    "REVISION_NOT_ADVANCED": (ANALYST, "这一期动过工：revision 加一，重新采集并跑 full 体检，用新快照再编", COMPILE),
    "EARLIER_PHASE_INCOMPLETE": (DIRECTOR, "先把前面几期的路建完并重新采集；现在不打算建的，改到后面的期重新报批", COMPILE),
    "PLAN_INVALID": (DIRECTOR, "方案有错：交对口局改，重新报批后再编", "python scripts/city_plan.py validate --plan {plan} --snapshot <快照> --phase {no}"),
    "BAD_INPUT": (DIRECTOR, "有文件读不出，按原因修好后再编", COMPILE),
}
OTHER_WAY = (DIRECTOR, "按原因处理后再编这一期", COMPILE)
# 方案警告里不归对口局改方案的几类：代码结尾 → (谁来解, 怎么解)
WARNED = (("NEEDS_BRIDGE", DIRECTOR, "换用带这项能力的桥；不换的话这几步会跳过，其余照做"),
          ("_LOCKED", DIRECTOR, "到里程碑解锁后再建，这几步先跳过"),
          (("_MISSING", "_UNKNOWN", "_NOT_CHECKED", "_UNVERIFIED"), ANALYST, "补采缺的数据再核一遍；没核之前当作可能有问题"))


def _shown(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def _short(text: Any, most: int = 200) -> str:
    text = str(text)
    return text if len(text) <= most else text[:most - 1] + "…"


def errors_text(errors: Any, most: int = 6) -> str:
    """校验错误各一短句。"""
    if not isinstance(errors, list):
        return _short(errors, 300)
    return "；".join(f"{'全局' if e['phase'] is None else '第 %s 期' % e['phase']} {e['code']}（{'、'.join(map(str, e['ids'][:3])) or '-'}）：{_short(e['message'], 100)}"
                    for e in errors[:most]) + (f"；共 {len(errors)} 条" if len(errors) > most else "")


def _problem(code: str, ids: Any, what: str, who: str, do: str, command: str | None = None) -> dict[str, Any]:
    ids = list(dict.fromkeys(map(str, ids)))
    return {"code": code, "ids": ids[:IDS_MAX] + ([f"共 {len(ids)} 个"] if len(ids) > IDS_MAX else []), "what": what, "who": who, "do": do,
            **({"next": command} if command else {})}


def _issue_key(issue: dict[str, Any]) -> tuple[str, frozenset[str]]:
    return issue["code"], frozenset(map(str, issue["ids"]))


def _changed_roads(plan: dict[str, Any], approval: Any, base: tuple[Any, ...], phases: set[int]) -> dict[int, dict[str, str]]:
    """分期 → {方案路段: 现场现在的路型}：过半取样点与异型路重合，仅供提示。确定换型由正式编单给出。"""
    pieces, existing, terrain, twins = base
    registered = {link["id"]: {str(name).casefold() for name in link.get("changed_to") or []}
                  for link in plan.get("links") or []}
    built = {piece.op_id for k, piece in twins.items() if str(existing[k].get("prefab")).casefold() in
             {piece.prefab.casefold(), *registered.get(piece.source, ())}}
    replaced: dict[int, int] = {}
    for work in plan.get("roadworks") or []:
        phase = work["phase"]
        if work["action"] != "replace" or work.get("net", "road") != "road" or city_plan.check_approval(plan, approval, phase):
            continue
        for segment in work["segments"]:
            state, changed, _ = city_plan.roadwork_state(city_plan.roadwork_expect(work, segment), existing)
            if state == "built":
                for road, _ in changed:
                    replaced[id(road)] = max(phase, replaced.get(id(road), 0))
    index = city_plan._Nearby()
    points = [city_plan._road_points(road) for road in existing]
    for k, line in enumerate(points):
        index.add(k, line)
    out: dict[int, dict[str, str]] = defaultdict(dict)
    for piece in pieces:
        if piece.net != "road" or piece.phase not in phases or piece.op_id in built:
            continue
        line, names, spots = piece.points, {piece.prefab.casefold(), *registered.get(piece.source, ())}, 0
        seen: Counter[str] = Counter()
        for p, f in city_plan._samples(line, city_plan.SNAP_M):
            if min(city_plan.dist(p, line[0]), city_plan.dist(p, line[-1])) < city_plan.SNAP_M:  # 两端会碰到相接的路
                continue
            spots += 1
            u, deck = city_plan._heading(line, f), city_plan._deck(terrain, piece, f, p)
            for k, gap, at in index.close(p):
                v, y = city_plan._heading(points[k], at), city_plan._road_height(existing[k], at)
                if (gap <= city_plan.BUILT_OFFSET_M and abs(u[0] * v[0] + u[1] * v[1]) >= city_plan.PARALLEL_COS
                        and (deck is None or y is None or abs(y - deck) < city_plan.LEVEL_GAP_M + city_plan._relief(terrain, p))):
                    if replaced.get(id(existing[k]), 0) < piece.phase:
                        seen[str(existing[k].get("prefab"))] += 1
                    break
        if seen and (top := seen.most_common(1)[0])[0].casefold() not in names and 2 * top[1] > spots:
            out[piece.phase][piece.op_id] = top[0]
    return out


def build(plan: dict[str, Any], plan_file: Path, approval: Any, snapshot: dict[str, Any], phases: list[int], laid: tuple[Any, ...],
          base: tuple[Any, ...], steps: dict[int, list[dict[str, Any]]], orders: dict[int, dict[str, Any]],
          halts: dict[int | None, Any], review: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每期一行：{phase, ready, problems[]}。halts 是编不成的原因（键 None 是整批没过）。"""
    import plan_parts  # 放在这里：归属表在那里，plan_parts 也要用本模块依赖的模块
    known, shown = [no for no in phases if no in steps], _shown(plan_file)
    pieces, _, _, sites = laid
    items = {item["id"]: (name, item) for name in city_plan.PHASED for item in plan.get(name) or []}
    items.update({grid["id"]: ("grids", grid) for grid in plan.get("grids") or []})
    facilities = {f["id"]: f for f in plan.get("facilities") or []}
    there = set(city_plan._standing(plan, sites, snapshot)[0])
    there |= {s["source"] for order in orders.values() for s in order["steps"] if s["state"] == "ok" and s["expect"]["kind"] in ("building", "transit_stop")}
    finished = {no: {s["op_id"] for s in orders[no]["steps"] if s["state"] == "ok"} if no in orders else set() for no in known}

    def owner(item: Any) -> str:
        name, entry = items.get(str(item).split("#")[0].split("/")[0], (None, None))
        return entry and plan_parts.owner(name, entry) or DIRECTOR

    # 没有有效认定的车站、码头、大学这类设施，连同这几期线路要停的别期站点。
    lines = {line["id"]: (line, {*city_plan._line_stops(line), line.get("depot")} & facilities.keys()) for line in plan.get("transit") or []}
    near = {*known, *(facilities[ref]["phase"] for line, refs in lines.values() if line["phase"] in known for ref in refs)}
    waiting = consultation.tia_rulings(plan, plan_file, [i for i in consultation.tia_due(plan, plan_file, near) if i not in there])[1]
    rails = plan_clearance.rail_sites(plan)
    tracks = [p for p in pieces if p.net == "track" and p.phase in known]
    touching = plan_clearance.track_ends(plan, tracks, sites)[1] if tracks and waiting.keys() & rails.keys() else {}
    held: dict[str, str] = {}
    unread: dict[int, str] = {}
    for no in known:
        try:
            if held:
                consultation._kept(plan, plan_file, approval or {}, no)
            else:
                held = consultation.active_holds(plan, plan_file, no, approval or {})
        except (OSError, ValueError) as exc:  # 施工时停在 HOLD_UNREADABLE
            unread[no] = str(exc)
    relaid = _changed_roads(plan, approval, base, set(known))
    invalid = halts.get(None)
    errors = [e for e in (invalid.reason if invalid is not None and isinstance(invalid.reason, list) else [])]

    def problems(no: int) -> tuple[bool, list[dict[str, Any]]]:
        """(编不成, 各项)。"""
        found: list[dict[str, Any]] = []
        halt = halts.get(no)
        if halt is None and no not in steps:
            halt = type("Refused", (), {"code": "PHASE_NOT_APPROVED", "reason": f"方案里没有第 {no} 期"})
        if halt is None and (refused := city_plan.check_approval(plan, approval, no)):
            code, reason = refused.split(": ", 1)
            halt = type("Refused", (), {"code": code, "reason": reason})
        mine = [e for e in errors if e["phase"] == no]
        if halt is not None and isinstance(halt.reason, list):  # 只属于这一期的方案错误，逐条列
            mine += halt.reason
        elif halt is not None:
            who, do, command = WAYS.get(halt.code, OTHER_WAY)
            found.append(_problem(halt.code, [], _short(halt.reason), who, do, command.format(plan=shown, no=no)))
        listed: set[tuple[str, frozenset[str]]] = set()
        for e in mine:
            key = _issue_key(e)
            if key in listed:
                continue
            listed.add(key)
            who = owner(e["ids"][0]) if e["ids"] else DIRECTOR
            found.append(_problem(e["code"], e["ids"], _short(e["message"]), who, "改方案，重新报批后再编", WAYS["PLAN_INVALID"][2].format(plan=shown, no=no)))
        if invalid is not None and halt is None and not mine:
            bad = sorted({e["phase"] for e in errors if e["phase"] in phases})
            rest = ",".join(str(n) for n in phases if n not in bad and not city_plan.check_approval(plan, approval, n))
            found.append(_problem("BATCH_BLOCKED", [], f"这一期自己没有方案错误，被同批的{'第 ' + '、'.join(map(str, bad)) + ' 期' if bad else '别处错误'}拦住：{invalid.code}",
                                  DIRECTOR, "先编没有错误的期" if bad else "错误不在所选各期，先改方案",
                                  COMPILE.format(plan=shown, no=rest) if bad and rest else None))
        stuck = halt is not None or invalid is not None or no in unread
        if no in unread:
            found.append(_problem("HOLD_UNREADABLE", [], _short(unread[no]), DIRECTOR, "会诊记录读不懂就不知道该扣什么，改好记录再开工"))
        todo = [s for s in steps.get(no, []) if s["op_id"] not in finished.get(no, ()) and s["source"] not in there]
        sources = {s["source"] for s in todo}

        # 会停在 TIA 的，和跟着做不成的
        reasons: dict[str, list[str]] = defaultdict(list)
        for item in sorted(sources & waiting.keys()):
            reasons[waiting[item]].append(item)
        for why, ids in reasons.items():
            found.append(_problem("TIA_REQUIRED", ids, f"施工时会停在这几座：{why}", owner(ids[0]),
                                  "登记有效的“不用做 TIA”认定，或取得 TIA 回执（docs/tia-admission.md）。认定登记后不用重编，直接续跑"))
        if zones := [s["op_id"] for s in todo if s["tia"]]:
            found.append(_problem("TIA_REQUIRED", zones, "高密分区没有 TIA 回执不放行", ANALYST,
                                  "按 docs/tia-admission.md 做 TIA，用 run --tia-receipt 附本工单的回执；连续施工会推迟这几块"))
        blocked = set(waiting) | held.keys()
        follow: dict[str, list[str]] = {}
        for name, (line, refs) in lines.items():
            if name not in sources:
                continue
            if lost := sorted(ref for ref in refs if ref in blocked):
                follow[name] = [f"{ref} 建不了" for ref in lost]
            elif lost := sorted(ref for ref in refs if ref not in there and facilities[ref]["place"] != "stop"
                                and facilities[ref]["phase"] < no and facilities[ref]["phase"] not in phases):
                follow[name] = [f"第 {facilities[ref]['phase']} 期的 {ref} 还没建" for ref in lost]
        for op, ends in touching.items():
            if op in {s["op_id"] for s in todo} and (lost := sorted(ends & waiting.keys())):
                follow[op] = [f"{ref} 建不了" for ref in lost]
        for why, ids in _grouped({name: "、".join(whys[:4]) for name, whys in follow.items()}):
            found.append(_problem("DEPENDS_ON_BLOCKED", ids, f"跟着做不成：{why}", DIRECTOR, "等上面那几座能建了再续跑，不用单独处理"))
        for why, ids in _grouped({item: held[item] for item in sorted(sources & held.keys())}):
            found.append(_problem("MAYOR_HOLD", ids, f"扣着等市长：{why}", "市长", "市长答复写进会诊记录后续跑，其余步骤照做",
                                  f"python scripts/consultation.py pending --plan {shown}"))
        change_codes = {"ROAD_TYPE_CHANGED", "ROAD_TYPE_MAYBE_CHANGED"}
        classified = {str(item) for entry in (*mine, *review)
                      if entry["code"] in change_codes and entry["phase"] == no for item in entry["ids"]}
        overlap = {op: name for op, name in relaid.get(no, {}).items()
                   if op not in finished.get(no, ()) and op.split("#", 1)[0].split("/", 1)[0] not in classified}
        if overlap:
            found.append({**_problem("ROAD_OVERLAP_UNVERIFIED", overlap,
                                    f"现场这些方案路段过半线位与其他路型重合（{'、'.join(dict.fromkeys(overlap.values()))}），尚未证实整段同层接续",
                                    owner(next(iter(overlap))), "先核对原生路段及接续；确需改建的走原审批和预演"),
                          "level": "warning"})
        for row in review:
            code, ids = row["code"], row["ids"]
            if row["phase"] != no or row["level"] != "warning" or code.startswith("TIA_") or (ids and set(ids) <= there):
                continue
            key = _issue_key(row)
            if key in listed:
                continue
            listed.add(key)
            if code == "REMOVAL_WAITS_REPLACEMENT":
                earlier = sorted({facilities[ref]["phase"] for ref in ids[1:]})
                when = "、".join(f"第 {phase} 期" for phase in earlier)
                found.append(_problem(code, ids, _short(row["text"]), DIRECTOR,
                                      f"先建成{when}的替代设施并重采，施工时核实后再拆"))
                continue
            who, do = next(((who, do) for ends, who, do in WARNED if code.endswith(ends)), (
                owner(ids[0]) if ids else DIRECTOR, "改方案重新报批；不改就开工的，这几步会停下，或建成不能用"))
            problem = _problem(code, ids, _short(f"{row['why']}。{row['text']}"), who, do)
            if code == "ROAD_TYPE_MAYBE_CHANGED":
                problem["level"] = "warning"
            found.append(problem)
        return stuck, found

    out = []
    for no in phases:
        stuck, found = problems(no)
        blocked_step = any(problem.get("level") != "warning" for problem in found)
        out.append({"phase": no, "ready": NOT_READY if stuck else PARTLY if blocked_step else READY, "problems": found})
    return out


def _grouped(reasons: dict[str, str]) -> list[tuple[str, list[str]]]:
    groups: dict[str, list[str]] = {}
    for item, why in reasons.items():
        groups.setdefault(why, []).append(item)
    return list(groups.items())


def summary(rows: list[dict[str, Any]]) -> dict[str, str]:
    count = Counter(row["ready"] for row in rows)
    return {"summary": f"{len(rows)} 期：" + "，".join(f"{name} {count[name]}" for name in (READY, PARTLY, NOT_READY) if count[name])}
