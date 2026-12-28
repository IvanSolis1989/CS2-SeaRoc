#!/usr/bin/env python3
"""jam_tolerance.py — 市长容许的堵点：写在批准文件的 jam_tolerance，能不能放行都在这里判。

用法（登记、撤销、查看；只改 jam_tolerance 一项，不动批准内容）：
  python scripts/jam_tolerance.py set --approval A --quote "市长原话" --date YYYY-MM-DD \\
      [--max N] [--per-1000 X] [--rise R] [--phases 56-69]
  python scripts/jam_tolerance.py revoke --approval A
  python scripts/jam_tolerance.py show --approval A
键：bottlenecks_max（瓶颈处数上限）、bottlenecks_per_1000（每千人几处，人口含迁入中），两个都写取更严的；
rise_ratio_max（两次可比读数之间最多涨到几倍，默认 2）；quote、date；phases（不写就是已批的全部分期）。
phases 里现在没有一期是批过的（方案换版后只批了别的分期）算不适用，不算写错。
只容许瓶颈和低流畅长排队；死锁、缺水缺电、污水倒灌、垃圾、盲区、TIA 等照拦。没有这一项时各脚本行为不变。
"""
from __future__ import annotations
import argparse, json, math, os, re, sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import consultation  # noqa: E402
import source_contract  # noqa: E402
from _common import REPO_ROOT, load_json  # noqa: E402

FIELD = "jam_tolerance"
TOLERATED = "MAYOR_TOLERATED"  # 不是正常，也不算盲区
NOT_APPLIED, INVALID = "JAM_TOLERANCE_NOT_APPLIED", "JAM_TOLERANCE_INVALID"
# 键 -> (类型, 下限, 上限)。范围和默认涨幅是初值，待市长确认。
BOUNDS = {"bottlenecks_max": (int, 1, 200), "bottlenecks_per_1000": (float, 0.01, 2.0),
          "rise_ratio_max": (float, 1.0, 3.0)}
RISE_DEFAULT = 2.0
RISE_FLOOR = 0.10  # 处数不超过容许上限的一成（至少 1 处）时不比涨幅：基数很小，多一处就是好几倍。初值，待市长确认


def read(doc: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """批准文件 -> (容许条件, 写错在哪)。没写这一项返回 (None, [])。

    返回的 phases 是空的，表示写法没错但对现在批过的任何一期都不适用。
    """
    if not isinstance(doc, dict) or FIELD not in doc:
        return None, []
    given, approved = doc[FIELD], doc.get("phases")
    if not (all(isinstance(doc.get(k), str) and doc[k].strip() for k in ("proposal_id", "save_id", "approved_by", "evidence"))
            and type(doc.get("synthetic")) is bool and isinstance(approved, list) and approved
            and all(type(no) is int for no in approved)):
        return None, ["这不是有效的批准文件（要有 proposal_id、save_id、synthetic、phases、approved_by、evidence）"]
    if not isinstance(given, dict):
        return None, [f"{FIELD} 须是一组键值"]
    wrong = [f"不认识的键 {key}" for key in given if key not in (*BOUNDS, "quote", "date", "phases")]
    if not {"bottlenecks_max", "bottlenecks_per_1000"} & set(given):
        wrong.append("bottlenecks_max 和 bottlenecks_per_1000 至少写一个")
    for key, (kind, low, high) in BOUNDS.items():
        value = given.get(key)
        if key in given and (type(value) not in ((int,) if kind is int else (int, float)) or not low <= value <= high):
            wrong.append(f"{key} 须是 {low}–{high} 的{'整数' if kind is int else '数'}，现在是 {value!r}")
    quote, dated = given.get("quote"), False
    if why := consultation._not_said(quote) if isinstance(quote, str) else "没有原话":
        wrong.append(f"quote 要写市长原话：{why}")
    try:
        dated = date.fromisoformat(str(given.get("date"))) <= date.today()
    except ValueError:
        pass
    if not dated:
        wrong.append("date 须写 YYYY-MM-DD，且不晚于今天")
    phases = given.get("phases", approved)
    if not (isinstance(phases, list) and phases and all(type(no) is int for no in phases)):
        wrong.append("phases 须是分期号列表")
    if wrong:
        return None, wrong
    return {"proposal_id": doc["proposal_id"], **given, "rise_ratio_max": given.get("rise_ratio_max", RISE_DEFAULT),
            "phases": sorted(set(phases) & set(approved))}, []


def find(save_id: str, synthetic: bool, approval: str | Path | None = None,
         plans_dir: str | Path | None = None) -> dict[str, Any] | None:
    """体检要用哪一份：给了 approval 只看它，否则看方案目录里的批准文件。

    都没写这一项返回 None；写了但用不上的，返回里带 errors（写错）或 notes（不适用），不悄悄略过。
    """
    folder = Path(plans_dir) if plans_dir else REPO_ROOT / "logs" / ("demo/plans" if synthetic else "plans")
    hits: list[tuple[str, dict[str, Any]]] = []
    errors: list[str] = []
    notes: list[str] = []
    for path in [Path(approval)] if approval else sorted(folder.glob("*.approval.json")):
        text = ""
        try:
            text = path.read_text(encoding="utf-8-sig")
            doc = json.loads(text)
        except (OSError, ValueError) as exc:
            if approval or FIELD in text:
                errors.append(f"{path.name} 读不出：{exc}")
            continue
        if not isinstance(doc, dict) or FIELD not in doc:
            continue
        if (doc.get("save_id"), doc.get("synthetic")) != (save_id, synthetic):
            errors.append(f"{path.name} 是别的存档（save_id={doc.get('save_id')}，synthetic={doc.get('synthetic')}）的批准文件")
            continue
        tolerance, wrong = read(doc)
        if tolerance and tolerance["phases"]:
            hits.append((str(path.resolve()), tolerance))
        elif tolerance:
            notes.append(f"{path.name}：phases 里写的第 {_ranges(sorted(set(doc[FIELD]['phases'])))} 期现在没有一期是批过的"
                         f"（批过第 {_ranges(sorted(set(doc['phases'])))} 期），对哪一期都不适用")
        errors += [f"{path.name}：{why}" for why in wrong]
    if len(hits) > 1:
        errors.append(f"这个存档有 {len(hits)} 份批准文件写了容许条件（{'、'.join(Path(p).name for p, _ in hits)}），"
                      "不知道用哪份，都不用；用 run_audit.py --approval 指定")
        hits = []
    if not (hits or errors or notes):
        return None
    path, tolerance = hits[0] if hits else (None, None)
    return {"approval": path, "tolerance": tolerance, "errors": errors, "notes": notes}


def cap(tolerance: dict[str, Any], population: Any) -> int | None:
    """容许几处瓶颈；按每千人写了而人口读不到时返回 None。population 是含迁入中的人口。"""
    found = [tolerance["bottlenecks_max"]] if "bottlenecks_max" in tolerance else []
    if "bottlenecks_per_1000" in tolerance:
        if type(population) is not int or population < 0:
            return None
        found.append(math.floor(tolerance["bottlenecks_per_1000"] * population / 1000 + 1e-9))
    return min(found)


def over(tolerance: dict[str, Any], jam: dict[str, Any], population: Any,
         previous: dict[str, Any] | None) -> list[str]:
    """评估已有读数，供全城体检记录。缺少历史样本只影响涨幅可判性。"""
    dead = jam["deadlocks"]
    wrong = []
    if not source_contract._finite_num(dead):
        wrong.append("死锁数没读到")
    elif dead:
        wrong.append(f"死锁 {dead} 处")
    return wrong + _bottleneck_reasons(tolerance, jam["bottlenecks"], population, previous)


def _bottleneck_reasons(tolerance: dict[str, Any], count: Any, population: Any,
                        previous: dict[str, Any] | None) -> list[str]:
    finite = source_contract._finite_num
    limit = cap(tolerance, population)
    before = previous.get("bottlenecks") if previous else None
    wrong = []
    if limit is None:
        wrong.append("含迁入中的人口没读到，按每千人写的上限算不出来")
    if not finite(count):
        wrong.append("瓶颈数没读到")
        return wrong
    if limit is not None and count > limit:
        wrong.append(f"瓶颈 {count} 处，超过容许上限 {limit} 处")
    if finite(before) and _surged(tolerance, count, before, limit):
        wrong.append(f"瓶颈从 {before} 处涨到 {count} 处，超过容许涨幅（不超过 {tolerance['rise_ratio_max']:g} 倍）")
    return wrong


def _surged(tolerance: dict[str, Any], count: int, before: int, limit: int | None) -> bool:
    return count > max(1, (limit or 0) * RISE_FLOOR) and count > before * tolerance["rise_ratio_max"]


def baseline(tolerance: dict[str, Any], count: int, population: Any, previous: dict[str, Any] | None) -> int:
    """记给下一次比涨幅的处数。涨过头时仍记原来的，否则停一小时处数不变又会放行；从 0 涨起来的没有倍数可比，记本次。"""
    before = previous.get("bottlenecks") if previous else None
    return before if before and _surged(tolerance, count, before, cap(tolerance, population)) else count


def _ranges(phases: list[int]) -> str:
    spans: list[list[int]] = []
    for no in phases:
        if spans and no == spans[-1][1] + 1:
            spans[-1][1] = no
        else:
            spans.append([no, no])
    return "、".join(str(a) if a == b else f"{a}–{b}" for a, b in spans)


def section(found: dict[str, Any], jam: dict[str, Any], population: Any, previous: dict[str, Any] | None,
            *, read_jam: bool, by_person: bool, others: list[str], unpowered: int,
            comparable_for_city: bool) -> dict[str, Any]:
    """体检摘要里的 jam_tolerance。read_jam 是本次由快照读数认定堵；others 是堵点以外的拦截项。

    unpowered 是缺电建筑数。体检不把它单独算拦截项，容许条件和停手线一样要求它是 0。
    """
    tolerance = found["tolerance"]
    before = previous.get("bottlenecks") if previous else None
    out = {"applied": False, "approval": found["approval"], "tolerance": tolerance, "errors": found["errors"],
           "bottlenecks": jam["bottlenecks"], "cap": cap(tolerance, population) if tolerance else None,
           "previous_bottlenecks": before, "deadlocks": jam["deadlocks"],
           "low_flow_queues": jam["low_flow_queues"], "population_with_move_in": population,
           "buildings_without_power": unpowered, "reasons": [],
           "rise_observed": source_contract._finite_num(before)}
    if not tolerance:
        if found["errors"]:
            out["message"] = "容许条件没生效：" + "；".join(found["errors"])
        else:
            out.update(reasons=found["notes"], message="市长容许条件本次不适用：" + "；".join(found["notes"]))
        return out
    if not (read_jam or by_person):
        out["message"] = "本次没有要容许的堵点（快照没认定堵，或交通项没评估）"
        return out
    reasons = ["有人把交通登记为异常（容许条件只管快照读数认定的堵点）"] if by_person else []
    reasons += over(tolerance, jam, population, previous)
    if unpowered:
        reasons.append(f"缺电建筑 {unpowered} 栋")
    if others:
        reasons.append("还有别的拦截项：" + "、".join(others))
    if reasons:
        out.update(reasons=reasons, message="市长容许条件本次不适用，照旧拦：" + "；".join(reasons))
        return out
    queues = "没读到" if jam["low_flow_queues"] is None else f"{jam['low_flow_queues']} 处"
    basis = ("；尚无同载入的较早读数可比较涨幅，已批适用工单可按当前上限核验"
             if not out["rise_observed"] else "")
    out.update(applied=comparable_for_city, message=(
        f"市长容许（不算正常）：瓶颈 {jam['bottlenecks']} 处（上限 {out['cap']} 处），死锁 0，低流畅长排队 {queues}；"
        f"依据 {tolerance['date']} 市长原话「{tolerance['quote']}」（{tolerance['proposal_id']} 第 {_ranges(tolerance['phases'])} 期）{basis}"))
    return out


def of_doc(doc: Any, order: dict[str, Any]) -> dict[str, Any] | None:
    """这份批准文件对这张工单生效的条件；没写、写错、别的存档或别的方案、不在适用分期都是 None。"""
    tolerance, _ = read(doc)
    if (not tolerance or (doc["save_id"], doc["synthetic"], doc["proposal_id"])
            != (order.get("save_id"), order.get("synthetic"), order.get("proposal_id"))
            or order.get("phase") not in tolerance["phases"]):
        return None
    return tolerance


def _approval_of(order: dict[str, Any]) -> Any:
    try:
        return load_json(str(order["approval"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def of_order(order: dict[str, Any]) -> dict[str, Any] | None:
    """现读工单记的批准文件，撤销了下一次读就不算。"""
    return of_doc(_approval_of(order), order)


def terms(tolerance: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in tolerance.items() if key != "phases"}


def order_reasons(summary: dict[str, Any], order: dict[str, Any]) -> list[str]:
    """沿用已批分期的堵点上限和有历史证据的涨幅。现场四项按工单原入口处理。"""
    current = of_order(order)
    measured = summary.get("traffic_readings")
    audited = summary.get(FIELD)
    if not current or not isinstance(measured, dict):
        return []
    previous = None
    population = measured.get("population_with_move_in")
    if isinstance(audited, dict) and isinstance(audited.get("tolerance"), dict):
        if population is None:
            population = audited.get("population_with_move_in")
        if terms(current) == terms(audited["tolerance"]):
            previous = {"bottlenecks": audited.get("previous_bottlenecks")}
    return _bottleneck_reasons(current, measured.get("bottlenecks"), population, previous)


def narrow(summary: dict[str, Any], order: dict[str, Any]) -> dict[str, Any]:
    """靠容许条件放行的摘要，对不适用的工单还原成没有容许条件时的结论。"""
    given = summary.get(FIELD)
    if not (isinstance(given, dict) and given.get("applied")):
        return summary
    doc = _approval_of(order)
    current, audited = of_doc(doc, order), given.get("tolerance") or {}

    if current and terms(current) == terms(audited):
        return summary
    if not isinstance(doc, dict) or FIELD not in doc:
        why = "批准文件里的容许条件已撤销或读不到"
    elif order.get("phase") not in (audited.get("phases") or []):
        why = f"第 {order.get('phase')} 期不在容许条件的适用分期"
    else:
        why = "容许条件在体检之后改过或对不上本工单，须重新体检"
    otherwise = given["otherwise"]
    return {**summary, **otherwise, "build_blockers": [*otherwise["build_blockers"], f"{NOT_APPLIED}:{why}"]}


# ------------------------------------------------------------------ 登记和撤销

def _write(path: Path, doc: dict[str, Any], text: str) -> None:
    """沿用原文件的缩进和换行。"""
    indent = re.match(r"\ufeff?\{\r?\n( +)", text)
    body = json.dumps(doc, ensure_ascii=False, indent=len(indent[1]) if indent else None,
                      separators=None if indent else (",", ":")) + "\n"
    if "\r\n" in text:
        body = body.replace("\n", "\r\n")
    staged = path.with_name(path.name + ".tmp")
    staged.write_bytes(body.encode("utf-8"))
    os.replace(staged, path)


def _phases(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        out += range(int(first), int(last or first) + 1)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="登记、撤销市长容许的堵点（批准文件的 jam_tolerance）", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("set", "市长说了容许条件后写进批准文件"), ("revoke", "市长收回"), ("show", "看现在生效的是什么")):
        command = sub.add_parser(name, help=text, allow_abbrev=False)
        command.add_argument("--approval", required=True)
        if name == "set":
            command.add_argument("--quote", required=True, help="市长原话")
            command.add_argument("--date", required=True, help="YYYY-MM-DD")
            command.add_argument("--max", type=int, dest="bottlenecks_max", help="瓶颈处数上限")
            command.add_argument("--per-1000", type=float, dest="bottlenecks_per_1000", help="每千人几处（人口含迁入中）")
            command.add_argument("--rise", type=float, dest="rise_ratio_max", help="两次可比读数之间最多涨到几倍，默认 2")
            command.add_argument("--phases", type=_phases, help="如 56-69；不写就是已批的全部分期")
    args = parser.parse_args(argv)
    path = Path(args.approval)
    try:
        text = path.read_bytes().decode("utf-8")
        doc = json.loads(text.lstrip("\ufeff"))
        if not isinstance(doc, dict):
            raise ValueError("批准文件须是一组键值")
        if args.command == "set":
            given = {key: value for key in (*BOUNDS, "quote", "date", "phases")
                     if (value := getattr(args, key)) is not None}
            unapproved = sorted(set(given.get("phases") or []) - set(doc.get("phases") or []))
            tolerance, wrong = read({**doc, FIELD: given})
            if unapproved:
                wrong = [*wrong, f"第 {_ranges(unapproved)} 期没有批准过"]
            if wrong:
                raise ValueError("没有写入：" + "；".join(wrong))
            _write(path, {**doc, FIELD: given}, text)
            result: dict[str, Any] = {"ok": True, "tolerance": tolerance}
            if FIELD in doc:  # 整项换掉，上次写过、这次没写的限制不再有效
                result.update(replaced=doc[FIELD], dropped=sorted(set(doc[FIELD]) - set(given)))
        elif args.command == "revoke":
            had = FIELD in doc
            if had:
                _write(path, {key: value for key, value in doc.items() if key != FIELD}, text)
            result = {"ok": True, "revoked": had}
        else:
            tolerance, wrong = read(doc)
            result = {"ok": not wrong, "written": FIELD in doc, "tolerance": tolerance, "errors": wrong}
    except (OSError, ValueError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
