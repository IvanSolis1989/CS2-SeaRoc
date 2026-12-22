#!/usr/bin/env python3
"""plan_executor.py — 把市长批准的一期总规编成工单，逐步施工、逐步核对，中断后可续办。

文件：方案在 <目录>/plans/ 下时，工单固定写到 <目录>/work-orders/<proposal_id>-p<分期>.json。每期只有一张工单。
同一张工单同一时间只能跑一个进程；工单锁由 builder-ops 用 work_order_lock.py 取得和释放，本脚本只核对。

步骤状态：pending → sent → ok | failed | unknown
  - 发请求前先把 sent 写盘。重启时看到 sent 或 unknown，先等桥工具空闲，再按坐标回读，之后才决定补发。
  - failed 停在原位，不再自动重试：失败满 2 次，或游戏回报成功而现场对不上。
  - 实体编号读档后会变，所以步骤里不存编号，一律按坐标现查。

分轮续办：遇到检查点、failed 或读回旧档时，revision 加一、重新采集并跑 full 体检，再用新快照对同一期重新 compile。
现场已有的步骤回读后直接记 ok，不会重复建造。方案改过后不再需要的旧成果列在工单的 orphaned，verify 查它们是否还在。
编制后续分期时，前面各期的道路须已在快照里。

连续的道路步骤会一次预演、一次建成（/build/network，全有或全无），每步仍各记各的状态。体检有严重问题、桥没有这个接口、
步骤带 demolish_approval，或加了 --no-batch 时逐段修。整批被拦时一段都不建，reason.by_step 写明是哪几步。
整批预演里有端点没接到该接的路时不停工，这一批自动改走逐段；逐段仍接不上才报 NOT_JOINED。

每步先走真预演，verdict 为 pass 才发正式请求。市长批准拆除时，在工单的该步骤里加
  "demolish_approval": {"approved_by": "市长", "evidence": "……", "items": 预演 willDemolish.items 原样照抄}
正式发送前再预演一次，要拆的对象不在清单内、清单被截断、改动已有建筑的分区格子，或体检只许补缺口时，都会停下。

--baseline 须是本城、在本次 compile 之后保存的存档。新桥（/state 有 session）还要求它由 rollback_slots.py save
存下，并在回滚台账里登记为本工单、本 revision；旧桥也用 rollback_slots.py save 存，但不登记，仍只看城名和时间。

--without-preview 写市长批准免预演的依据。桥没有某类预演时才会用到：旧桥，以及分区政策。

用法
  plan_executor.py compile --plan P --phase N --snapshot S [--approval A]
  plan_executor.py run --wo W --lock-token T --baseline pre_wo_slot_1 [--max-ops 40] [--max-seconds 90]
                       [--without-preview "依据"] [--tia-receipt R] [--gap-fill-approval G] [--no-batch]
  plan_executor.py verify --wo W (--role snapshot-analyst | --lock-token T) [--snapshot 施工前快照]
  plan_executor.py status --wo W
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_plan  # noqa: E402
import source_contract as sc  # noqa: E402
import work_order_lock  # noqa: E402
from _common import dist, dump_json, identity_of, load_json, now_iso  # noqa: E402
from gap_fill import LIFELINES, PREFABS  # noqa: E402

MAX_ATTEMPTS = 2
TIMEOUT_S = 15.0  # 桥自己最多等主线程 10 秒，留余量好收到它的 503
BATCH_TIMEOUT_S = 35.0  # 成片路网桥最多等 30 秒
BATCH_ID_MAX = 80  # 成片路网接口的段编号上限；更长的步骤逐段修
BATCH_MAX, BATCH_SPAN_M = 60, 2000.0  # 一批的段数和包围盒对角线，工程初值，待实机校准；比桥的上限小，失败时牵连的步骤少些
FRAMES_PER_HOUR = 262144 / 24  # RequestHandlers.Meta.cs 的 kFramesPerHour
TOOL_WAIT_TRIES, TOOL_WAIT_S = 10, 0.5
SIM_POLL_S = 1.0
SIM_SLACK_FRAMES = 64  # 桥把小时换算成帧时会舍去零头

# 回读容差，工程初值，待实机校准。道路端点用桥的吸附距离。
MID_TOLERANCE_M = 3.0
BUILDING_TOLERANCE_M = 4.0
BUILDING_NEAR_M = 16.0  # 最小地块 2 格；同名建筑比这还近，只能是同一座放偏了
STOP_TOLERANCE_M = 8.0
CORNER_TOLERANCE_M = 4.0
EDGE_HALF_M = 150.0  # 桥按路段中点筛选，查询范围要多留半段路
MEET_REACH_M = 50.0  # 两条路该相接处附近这么远以内有共用路口就算接上；小夹角相交时，路口会落在几何交点之外十几米

BASELINE_SLOT = re.compile(r"pre_wo_slot_[1-5]")
LIFELINE_WORK = {"road", "path", "power", "pipe", *city_plan.UTILITY_SERVICES}
PLACE_ROUTES = ("/build/place", "/build/place/shoreline", "/transit/stops/place")
HINTS = ("ends", "placed_at")  # 桥吸附后的实际位置，重编时要带过来，回读才对得上
SETTLE = "水电统计在暂停时不更新：先让模拟走 1–2 游戏小时，再暂停、重新采集"
TIA_SAMPLING = ("取样顺序（做过的不用重来）：本期道路修完、停在检查点时做首次路口取样；让模拟再走至少 1 游戏日，期间不改这些路口的道路；"
                "然后 revision 加一、重新采集体检并 compile，用新工单的 run_id 和 revision 追加第二次取样；"
                "再出核对单请市长签字，生成写有本方案 plan_sha256 的回执，用 --tia-receipt 续办")


class Halt(Exception):
    """停在原位。reason 原样写给主控：桥的响应不改写。"""

    def __init__(self, code: str, reason: Any) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ------------------------------------------------------------------ 编制工单

def _tia_kind(zone: dict[str, Any]) -> str | None:
    """区划名与 density 对不上的，validate 已经拒绝。"""
    if zone["density"] != "high":
        return None
    return "high_density_housing" if city_plan._is_dense_housing(zone) else "commercial_intensification"


def _token(prefab: str | None, kind: str) -> str:
    """补缺口清单里的称呼。站牌可以不写预制件，这时按类型认。"""
    return prefab or f"stop:{kind}"


def _plan_steps(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """本期步骤，加上放行判断要用的工程类别。run 会重算一遍，核对工单没有偏离批准的方案。"""
    work = {link["id"]: link["net"] for link in plan.get("links", [])}
    work.update({grid["id"]: "road" for grid in plan.get("grids", [])})
    hosts, roads = defaultdict(list), city_plan._roads_by_id(plan)
    for f in plan.get("facilities", []):
        work[f["id"]] = "road" if f["place"] == "interchange" else f["service"]
        if f["phase"] == phase and f["place"] in ("roadside", "stop"):
            hosts[city_plan.road_beside(roads, f)[0]].append(_token(f.get("prefab"), f["service"]))
    kinds = {f["id"]: _token(f.get("prefab"), f["service"]) for f in plan.get("facilities", [])}
    for line in plan.get("transit", []):
        hosts[line["id"]] = [kinds[ref] for ref in line["stops"]]  # 线路靠它停的站牌判断是不是在补缺口
    tia = {zone["id"]: _tia_kind(zone) for zone in plan.get("zones", [])}
    steps = [{**step, "work": work.get(step["source"], step["expect"]["kind"]), "tia": tia.get(step["source"]),
              "hosts": hosts.get(step["op_id"].split("#")[0], [])} for step in city_plan.phase_steps(plan, phase)]
    return json.loads(json.dumps(steps))


def compile_order(plan_path: str | Path, approval_path: str | Path | None, phase: int,
                  snapshot: dict[str, Any]) -> dict[str, Any]:
    plan_file = Path(plan_path).resolve()
    if plan_file.parent.name != "plans":
        raise Halt("PLAN_LOCATION", "方案须放在 plans/ 目录下，工单会写到它旁边的 work-orders/")
    plan = city_plan.load_plan(plan_file)
    approval_file = Path(approval_path).resolve() if approval_path else plan_file.with_name(
        f"{plan.get('proposal_id')}.approval.json")
    result = city_plan.validate(plan, snapshot, phase)
    if not result["ok"]:
        raise Halt("PLAN_INVALID", result["errors"])
    refused = city_plan.check_approval(plan, load_json(str(approval_file)) if approval_file.is_file() else None, phase)
    if refused:
        raise Halt(*refused.split(": ", 1))
    who = identity_of(snapshot)
    revision = str(who["revision"] or "")
    if not who["run_id"] or not revision.isdecimal() or int(revision) < 1:
        raise Halt("IDENTITY_REQUIRED", "快照须有 run_id 和正整数 revision")
    by_phase = {spec["no"]: _plan_steps(plan, spec["no"]) for spec in plan["phases"]}
    everything = [step for steps in by_phase.values() for step in steps]
    earlier = [step for no in range(1, phase) for step in by_phase[no]]
    _check_earlier(earlier, snapshot)
    steps = by_phase[phase]
    _add_joins(plan, phase, earlier, steps, snapshot)

    wo_id = f"{plan['proposal_id']}-p{phase}"
    folder = plan_file.parent.parent / "work-orders"
    files = {no: folder / f"{plan['proposal_id']}-p{no}.json" for no in range(1, phase)}
    before = {no: load_json(str(file))["steps"] for no, file in files.items() if file.is_file()}
    target = folder / f"{wo_id}.json"
    order = {
        "schema_version": 1, "wo_id": wo_id, "proposal_id": plan["proposal_id"], "phase": phase,
        "plan": str(plan_file), "approval": str(approval_file), "plan_sha256": city_plan.plan_sha256(plan),
        "save_id": who["save_id"], "run_id": who["run_id"], "synthetic": who["synthetic"], "revision": int(revision),
        "city_name": (snapshot.get("state") or {}).get("cityName"), "compiled_at": now_iso(), "last_stop": None,
        "steps": [{**step, "state": "pending", "attempts": 0, "result": {}} for step in steps], "orphaned": [],
        "joints": city_plan.road_joints(plan, snapshot, phase),  # verify 到现场逐处核对该接的接了、不该接的没接
        # 前面分期的设施：相邻的同名设施不能互相冒充。
        "neighbours": [s for group in before.values() for s in group if s["expect"]["kind"] == "building" and _was_sent(s)],
        "foundation": next(({**s, "result": {}} for s in reversed(earlier) if _is_road(s)), None),
    }
    if target.is_file():
        _carry_over(load_json(str(target)), order, everything)
    _save(target, order)
    return {"ok": True, "file": str(target), "phase": phase,
            "warnings": result["warnings"] + _compile_warnings(plan, phase, order, before),
            **{key: order[key] for key in ("wo_id", "save_id", "run_id", "synthetic", "revision")},
            "steps": len(order["steps"]), "without_preview": sorted(
                {s["route"] for s in order["steps"] if s["route"] not in (None, "/sim/run") and not _preview_path(s)}),
            "tia_required": [s["op_id"] for s in order["steps"] if s["tia"]],
            "orphaned": [s["op_id"] for s in order["orphaned"]]}


def _is_road(step: dict[str, Any]) -> bool:
    return step["expect"]["kind"] == "net" and step["work"] == "road"


def _check_earlier(earlier: list[dict[str, Any]], snapshot: dict[str, Any]) -> None:
    """后一期接在前一期的路上：前一期没修，本期会建出悬空的路网。路后来升级过也算在。"""
    present = _Lines(city_plan._road_points(road) for road in city_plan._existing_roads(snapshot) or [])
    absent = []
    for step in filter(_is_road, earlier):
        path = _path(step)
        loose = min(city_plan.SNAP_M, dist(path[0], path[2]) / 4)
        if not present.cover(path, loose, loose):
            absent.append(step["op_id"])
    if absent:
        raise Halt("EARLIER_PHASE_INCOMPLETE", f"前面分期有 {len(absent)} 段路不在快照里，须先建完并重新采集："
                                               f"{', '.join(absent[:10])}")


def _add_joins(plan: dict[str, Any], phase: int, earlier: list[dict[str, Any]], steps: list[dict[str, Any]],
               snapshot: dict[str, Any]) -> None:
    """给每段路记下施工时哪几端应当接上已有的东西（0 起点，1 终点），给立交记下要接到它身上的路端。"""
    hubs = []
    for f in plan.get("facilities", []):
        if f["place"] == "interchange" and f["phase"] <= phase:
            size = plan["prefabs"][f["prefab"]]["geometry"]["size"]
            at = float(f["x"]), float(f["z"])
            # 知道真实路端就按桥的吸附距离判断；读不出路端的立交才按占地估计。
            ends = city_plan._hub_ends(plan, f, city_plan.Site(at, float(f["rotation"]), (0.0, 0.0)))
            hubs.append((f["id"], ends or [at], city_plan.SNAP_M if ends else math.hypot(size["x"], size["z"]) / 2))
    # 各种道路都能互接；管线、电力线、轨道分水污、高低压和制式，同名才算接得上。
    def layer(step: dict[str, Any]) -> tuple[str, str]:
        return step["work"], "" if step["work"] == "road" else step["expect"]["prefab"]

    # 键是两端抬升；现有道路为 None，它与方案是否同层由 validate 按实际高度查过。
    laid: dict[tuple[str, str], Any] = defaultdict(city_plan._Nearby)

    def lay(step: dict[str, Any]) -> None:
        laid[layer(step)].add((step["params"].get("e1", 0), step["params"].get("e2", 0)), city_plan._polyline(_path(step)))

    def meets(step: dict[str, Any], end: tuple[float, float], elev: float) -> bool:
        """已修好的同类路里，有没有与这一端同层、又在吸附距离内的。"""
        return any(ends is None or abs(ends[0] + (ends[1] - ends[0]) * at - elev) < city_plan.LEVEL_GAP_M
                   for ends, _, at in laid[layer(step)].within(end, step["params"].get("snap", city_plan.SNAP_M)))

    for step in earlier:
        if step["expect"]["kind"] == "net":
            lay(step)
    ours = _Lines(city_plan._polyline(_path(step)) for step in filter(_is_road, [*earlier, *steps]))
    for road in city_plan._existing_roads(snapshot) or []:
        line = city_plan._road_points(road)
        if ours.gap(_middle(line)) == math.inf:  # 续办时本方案自己的路也在快照里，不能拿来证明自己接上了
            laid["road", ""].add(None, line)
    approaches: dict[str, list[Any]] = defaultdict(list)
    for step in steps:
        if step["expect"]["kind"] != "net":
            continue
        path = _path(step)
        step["joins"] = []
        for i, end in enumerate((path[0], path[2])):
            near = [hub for hub, spots, reach in hubs if step["work"] == "road" and min(dist(end, at) for at in spots) < reach]
            for hub in near:
                approaches[hub].append([step["op_id"], *end])
            if near or meets(step, end, step["params"].get(f"e{i + 1}", 0)):
                step["joins"].append(i)
        lay(step)
    for step in steps:
        if step["expect"]["kind"] == "interchange":
            step["approaches"] = approaches[step["op_id"]]
            # 立交放下以后就是一组普通道路；记住它范围内原有的路，核对时才分得清。
            at, size = tuple(step["expect"]["at"]), plan["prefabs"][step["expect"]["prefab"]]["geometry"]["size"]
            lines = [city_plan._road_points(road) for road in city_plan._existing_roads(snapshot) or []]
            step["under"] = [[list(p) for p in line] for line in lines
                             if city_plan._nearest(line, at)[0] <= math.hypot(size["x"], size["z"]) / 2 + city_plan.SNAP_M]


def _compile_warnings(plan: dict[str, Any], phase: int, order: dict[str, Any],
                      before: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out = []

    def warn(code: str, ids: list[str], message: str) -> None:
        if ids:
            out.append({"code": code, "ids": ids, "phase": phase, "message": message})

    for no, steps in before.items():
        warn("EARLIER_PHASE_UNFINISHED", [s["op_id"] for s in steps if s["state"] != "ok"], f"第 {no} 期工单还有步骤没有记为完成")
    stations = {ref for line in plan.get("transit", []) for ref in line["stops"]}
    large = []
    for f in plan.get("facilities", []):
        duty = plan.get("prefabs", {}).get(f.get("prefab"), {}).get("service") or {}
        if f["phase"] == phase and (f["place"] != "stop" and f["id"] in stations or (duty.get("educationLevel") or 0) >= 3
                                    or duty.get("patientCapacity") and f["prefab"] not in PREFABS["clinic"]):
            large.append(f["id"])
    warn("TIA_APPLICABILITY", large,
         "车站、大学或大医院，须由对口规划局认定是否要做 TIA；执行器不拦这些步骤")
    warn("ORPHANED", [s["op_id"] for s in order["orphaned"]],
         "已建成但现行方案不再包含，施工不会拆它们；须市长决定去留")
    return out


def _carry_over(old: dict[str, Any], new: dict[str, Any], everything: list[dict[str, Any]]) -> None:
    """续办：已建的靠回读重新认定，只带过来回读认不出的状态、桥给过的实际位置和市长的拆除批准。"""
    if (old["save_id"], old["synthetic"]) != (new["save_id"], new["synthetic"]):
        raise Halt("IDENTITY_MISMATCH", f"已有的工单属于存档 {old['save_id']}")
    started = any(step["state"] != "pending" or step["attempts"] for step in old["steps"])
    if started and new["revision"] <= old["revision"]:
        raise Halt("REVISION_NOT_ADVANCED", f"工单已在 revision {old['revision']} 开工，须加一、重新采集后再编制")
    left = {step["op_id"]: step for step in old["steps"]}
    sent, same = set(), {step["op_id"] for step in everything} - set(left)  # same：没变的路段，含前面分期的
    for step in new["steps"]:
        prior = left.get(step["op_id"])
        if prior is None or any(prior.get(key) != step.get(key) for key in ("route", "params", "expect")):
            continue
        del left[step["op_id"]]
        if prior.get("demolish_approval"):
            step["demolish_approval"] = prior["demolish_approval"]
        step["was_sent"] = _was_sent(prior)
        same.add(step["op_id"])
        if step["was_sent"]:
            sent.add(step["op_id"])
        if prior["state"] in ("sent", "unknown") or (
                prior["state"] == "ok" and step["expect"]["kind"] in ("interchange", "sim")):
            step.update({key: prior[key] for key in ("state", "attempts", "result", "under") if key in prior}, recheck=True)
        else:
            step["result"] = {key: prior["result"][key] for key in HINTS if key in prior["result"]}
    # 接错以后现场高度会变，重算就看不出来了：两条路都没改、本路已修的，沿用原来的要求。
    for kind, spots in new["joints"].items():
        spots += [spot for spot in old.get("joints", {}).get(kind, []) if spot["op"] in sent and (spot["other"] is None or spot["other"] in same)
                  and not any((spot["op"], spot["other"]) == (s["op"], s["other"]) and dist(tuple(spot["at"]), tuple(s["at"])) < city_plan.SNAP_M
                              for s in spots)]
    gone = [{**step, "op_id": f"{step['op_id']}@r{old['revision']}"} for step in left.values() if _was_sent(step)]
    new["orphaned"] = [step for step in [*old.get("orphaned", []), *gone]
                       if step["expect"]["kind"] not in ("sim", "checkpoint") and not _still_planned(step, everything)]


def _was_sent(step: dict[str, Any]) -> bool:
    return step["state"] != "pending" or bool(step.get("was_sent"))


def _still_planned(step: dict[str, Any], steps: list[dict[str, Any]]) -> bool:
    """现行方案的某一步会在原地留下同样的东西，就不算遗留。"""
    expect = step["expect"]
    same = [s for s in steps if s["expect"]["kind"] == expect["kind"]
            and all(s["expect"].get(key) == expect.get(key) for key in ("prefab", "type", "name", "zone", "polygon"))]
    if expect["kind"] == "net":
        return _Lines(city_plan._polyline(_path(s)) for s in same).cover(_path(step), city_plan.SNAP_M, MID_TOLERANCE_M)
    if "at" in expect:
        near = STOP_TOLERANCE_M if expect["kind"] == "transit_stop" else _tolerance(expect)
        return any(dist(tuple(s["expect"]["at"]), tuple(expect["at"])) <= near for s in same)
    if expect["kind"] == "zone":
        x0, z0, x1, z1 = expect["rect"]
        return any(a <= x0 and b <= z0 and c >= x1 and d >= z1 for a, b, c, d in (s["expect"]["rect"] for s in same))
    return bool(same)


def _save(path: Path, order: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(order, ensure_ascii=False, separators=(",", ":")))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


# ------------------------------------------------------------------ 放行判断

def _audit_summary(order: dict[str, Any]) -> dict[str, Any]:
    try:
        summary = json.loads(work_order_lock.DEFAULT_AUDIT_SUMMARY.read_text(encoding="utf-8"))
        same = (summary["save_id"], str(summary["revision"]), summary["synthetic"]) == (
            order["save_id"], str(order["revision"]), order["synthetic"])
    except (OSError, ValueError, KeyError, TypeError):
        same = False
    if not same or summary.get("audit_scope") != "full":
        raise Halt("AUDIT_MISMATCH", f"没有存档 {order['save_id']}、revision {order['revision']} 的 full 体检摘要")
    return summary


def _why_blocked(summary: dict[str, Any]) -> str:
    if summary.get("build_allowed") is True and summary.get("build_scope") == "LIFELINES_FIRST":
        return (f"体检仍显示缺 {', '.join(map(str, summary.get('bootstrap_requirements') or []))}。设施没建就先建；"
                f"建好了还显示缺，是{SETTLE}")
    steps = summary.get("critical_steps") or (summary.get("summary") or {}).get("critical_steps") or []
    return (f"体检不允许施工。拦截原因：{', '.join(map(str, summary.get('build_blockers') or [])) or '未写明'}；"
            f"有严重问题的体检项：{', '.join(map(str, steps)) or '无'}")


def _gap_items(summary: dict[str, Any], step: dict[str, Any]) -> list[dict[str, Any]]:
    """补缺口清单里允许这一步的条目：清单内设施、它挂靠的路、停清单内站牌的公交线，以及水电污缺口的电力线和管线。

    零居民、水电污还没配齐时，水电污条目另放行修路，立交除外。
    """
    if summary.get("gap_fill_allowed") is not True:
        return []
    connect, work = step["route"] == "/build/road/connect", step["work"]
    first_works = LIFELINE_WORK if connect else set(city_plan.UTILITY_SERVICES)
    found = []
    for item in summary.get("gap_fill") or []:
        kinds, names = set(item.get("facilities") or []), set(item.get("prefabs") or [])
        if "bus_stop" in kinds:
            names.add(_token(None, "bus"))
        if (step["route"] in PLACE_ROUTES and _token(step["params"].get("prefab"), step["params"].get("type")) in names
                or step["route"] == "/transit/lines/create" and step.get("hosts") and names >= set(step["hosts"])
                or connect and work == "road" and names & set(step.get("hosts") or [])
                or kinds & set(LIFELINES) and (connect and work in ("power", "pipe")
                                               or summary.get("build_scope") == "LIFELINES_FIRST" and work in first_works)):
            found.append(item)
    return found


def _is_traffic_fix(summary: dict[str, Any], step: dict[str, Any], approval: Any = None) -> bool:
    """按治堵处理的修路或放立交。同一条路也在补缺口范围内时，市长按治堵点了名才算治堵。"""
    if not (summary.get("build_allowed") is not True and summary.get("traffic_fix_allowed") is True and step["work"] == "road"):
        return False
    given = approval if isinstance(approval, dict) else {}
    keys = {item.get("key") for item in summary.get("traffic_fix") or []}
    named = {step["op_id"], step["source"]} & set(given.get("steps") or []) and keys & set(given.get("codes") or [])
    return bool(named) or not _gap_items(summary, step)


def _red_light_approval_block(order: dict[str, Any], summary: dict[str, Any], step: dict[str, Any],
                              approval: Any) -> tuple[str, Any] | None:
    """分期批准不包括体检有严重问题时的施工，每轮补缺口、治堵都要市长另行批准，写明针对哪些问题；治堵还要点名修哪几条路。"""
    traffic = _is_traffic_fix(summary, step, approval)
    items = summary["traffic_fix"] if traffic else _gap_items(summary, step)
    codes = sorted({str(item.get("key")) for item in items})
    given = approval if isinstance(approval, dict) else {}
    if traffic and not {step["op_id"], step["source"]} & set(given.get("steps") or []):
        given = {}
    if ((given.get("save_id"), given.get("revision")) == (order["save_id"], order["revision"])
            and all(_text(given.get(key)) for key in ("approved_by", "evidence"))
            and set(codes) & set(given.get("codes") or [])
            and (summary.get("gap_fill_finance_check") is not True or _text(given.get("cost_note")))):
        return None
    cost = "、cost_note（造价和维护费）" if summary.get("gap_fill_finance_check") is True else ""
    if traffic:
        waiting = dict.fromkeys(s["source"] for s in order["steps"] if s["work"] == "road" and s["state"] != "ok")
        return "TRAFFIC_FIX_APPROVAL_REQUIRED", {"codes": codes, "roads": list(waiting), "message": (
            "体检有路网红灯，治堵要市长逐单批准。把市长的决定写成 JSON，用 --gap-fill-approval 附上："
            f"save_id、revision（须是本轮）、codes（traffic_fix 条目的 key）、steps（准修的方案要素 ID）、approved_by、evidence{cost}。"
            "施工按顺序进行，要修的路前面还有没点名的路时，把要修的路加进已完成的一期再报批")}
    return "GAP_FILL_APPROVAL_REQUIRED", {"codes": codes, "message": (
        "体检有严重问题，补缺口要市长逐单批准。把市长的决定写成 JSON，用 --gap-fill-approval 附上："
        f"save_id、revision（须是本轮）、codes（清单条目的 key）、approved_by、evidence{cost}。"
        + ("批准任一水电污条目，也就放行本期全部道路，立交除外" if summary.get("build_scope") == "LIFELINES_FIRST" else ""))}


def _scope_block(summary: dict[str, Any], step: dict[str, Any]) -> tuple[str, str] | None:
    """体检摘要是否允许这一步，不允许时给出 (错误码, 原因)。"""
    scope, work = summary.get("build_scope"), step["work"]
    if summary.get("build_allowed") is not True:
        if _gap_items(summary, step) or _is_traffic_fix(summary, step):
            return None
        if summary.get("gap_fill_allowed") is not True:
            if summary.get("traffic_fix_allowed") is True:
                return "TRAFFIC_FIX_ONLY", ("体检有路网红灯，只许按市长批准修路治堵；红灯消除、重新体检后才能继续别的步骤。"
                                            "要修的路排在后面时，把它加进已完成的一期，重新报批、revision 加一后 compile 续办")
            return "AUDIT_BLOCKED", _why_blocked(summary)
        items = summary.get("gap_fill") or []
        kinds = {kind for item in items for kind in item.get("facilities") or []}
        listed = {name for item in items for name in item.get("prefabs") or []}
        return "GAP_FILL_ONLY", (f"体检有严重问题，只许补建清单内的设施（{', '.join(sorted(kinds))}：{', '.join(sorted(listed))}）、"
                                 "它们挂靠的路，以及清单含水电污时的电力线和管线。所需设施不在本期或排在别的步骤后面时，"
                                 "把它加进已完成的一期，重新报批、revision 加一后 compile 续办")
    if scope == "LIFELINES_FIRST" and work not in LIFELINE_WORK:
        return "LIFELINES_FIRST", "水电污还没配齐，本轮只许修路和建供电、供水、排污设施"
    if scope not in ("NORMAL", "LIFELINES_FIRST"):
        return "AUDIT_BLOCKED", f"体检摘要的 build_scope 无法识别：{scope!r}"
    return None


def _site_covers(site: dict[str, Any], rect: list[float]) -> bool:
    """路口取样的地块是否盖住整块分区；地块边线上容 1 m 舍入。"""
    x0, x1 = sorted((rect[0], rect[2]))
    z0, z1 = sorted((rect[1], rect[3]))
    if "radius" in site:
        return all(dist(corner, (site["x"], site["z"])) <= site["radius"] + 1 for corner in ((x0, z0), (x1, z0), (x1, z1), (x0, z1)))
    # 比面积才看得出凹形地块在分区中间留的缺口。
    inside = (x0 + 1, z0 + 1, x1 - 1, z1 - 1)
    area = (inside[2] - inside[0]) * (inside[3] - inside[1])
    return any(city_plan._clipped_area([tuple(p) for p in polygon], inside) >= area - 1
               for polygon in site.get("polygons") or [site["polygon"]])


def _tia_block(order: dict[str, Any], receipt: Any, kind: str, population: Any, blocks: int, added: Any,
               zones: list[dict[str, Any]]) -> tuple[str, str] | None:
    """kind 是这块分区要求的准入类型；population 取体检摘要；blocks、added、zones 是本期的高密街坊数、人口增量上限和高密分区。"""
    if not isinstance(receipt, dict):
        return "TIA_REQUIRED", f"高密分区须用 --tia-receipt 附本工单的 TIA 准入回执。{TIA_SAMPLING}"
    expected = {"wo_id": order["wo_id"], "proposal_id": order["proposal_id"],
                "identity": {key: order[key] for key in ("save_id", "run_id", "synthetic", "revision")}}
    if any(receipt.get(key) != value for key, value in expected.items()):
        return "TIA_IDENTITY_MISMATCH", f"TIA 回执不属于当前工单、方案或 revision。{TIA_SAMPLING}"
    if receipt.get("plan_sha256") != order["plan_sha256"]:
        return "TIA_PLAN_MISMATCH", "TIA 回执的 plan_sha256 与批准的方案不一致；方案改过就要重做 TIA"
    if receipt.get("admission") != "ALLOW" or kind not in (receipt.get("proposal_types") or []):
        return "TIA_DENIED", f"TIA 判定为 {receipt.get('admission')}，类型 {receipt.get('proposal_types')}，这块分区需要 {kind}"
    if kind == "high_density_housing":
        housing = receipt.get("housing") or {}
        if type(population) is not int or housing.get("population") != population:
            return "TIA_HOUSING_MISMATCH", f"回执写现有人口 {housing.get('population')}，本轮体检摘要是 {population}"
        if type(housing.get("blocks")) is not int or housing["blocks"] < blocks:
            return "TIA_HOUSING_MISMATCH", f"回执写 {housing.get('blocks')} 个街坊，本期高密住宅实际覆盖 {blocks} 个"
        if type(added) is not int or type(housing.get("population_increment")) is not int or housing["population_increment"] < added:
            return "TIA_HOUSING_MISMATCH", (f"回执写新增 {housing.get('population_increment')} 人，方案本期的 population_add_max 是 {added}；"
                                            "回执不得少于方案，方案没写就补上")
    site = receipt.get("junction_site")
    if not site:
        return "TIA_SITE_MISMATCH", "回执没有附路口取样，看不出核对的是哪些路口；用 junction_review.py sample --plan 取样后重出回执"
    outside = [zone["id"] for zone in zones if not _site_covers(site, zone["rect"])]
    if outside:
        return "TIA_SITE_MISMATCH", f"路口取样的地块没有盖住高密分区 {'、'.join(outside)}；用 junction_review.py sample --plan 按方案取地块重做"
    return None


def _demolition_approved(step: dict[str, Any], preview: dict[str, Any]) -> bool:
    """只放行市长按清单批准过的拆除；预演清单被截断、多出对象或还动了别的，一律不放。"""
    approval, planned, result = step.get("demolish_approval"), preview.get("willDemolish") or {}, preview.get("result") or {}
    if not (isinstance(approval, dict) and _text(approval.get("approved_by")) and _text(approval.get("evidence"))
            and isinstance(approval.get("items"), list) and (preview.get("zoning") or {}).get("occupiedCells") == 0):
        return False
    items, deleted = planned.get("items") or [], result.get("deleted") or []
    if (not items or planned.get("count") != len(items) or result.get("deletedCount", 0) != len(deleted)
            or any(item.get("building") for item in deleted)):
        return False
    left = list(approval["items"])
    for item in items:
        match = next((i for i, ok in enumerate(left) if _same_object(ok, item)), None)
        if match is None:
            return False
        del left[match]
    return True


def _same_object(a: Any, b: Any) -> bool:
    try:
        return a["prefab"].casefold() == b["prefab"].casefold() and dist(_xz(a["position"]), _xz(b["position"])) <= 1.0
    except (TypeError, KeyError, AttributeError, ValueError):
        return False  # 预演没给名字或位置，就认不出是不是同一个


def _preview_path(step: dict[str, Any]) -> str | None:
    path = "/build/preview/" + step["route"].removeprefix("/build/").removeprefix("/")
    return path if path in bridge_guard.PREVIEW_POST_PATHS else None


def _no_preview(status: int, body: Any) -> bool:
    """桥没有这条预演路由。预制件找不到之类的 404 不算。"""
    return status == 404 and isinstance(body, dict) and str(body.get("error")).startswith(
        ("unknown endpoint", "no game-validated preview"))


# ------------------------------------------------------------------ 成片路网

def _segment(step: dict[str, Any]) -> dict[str, Any]:
    """/build/road/connect 的参数换成 /build/network 的一段。"""
    p = step["params"]
    ends = [{"x": p[f"x{i}"], "z": p[f"z{i}"], **({"elev": p[f"e{i}"]} if f"e{i}" in p else {})} for i in (1, 2)]
    return {"id": step["op_id"], "prefab": p["prefab"], "start": ends[0], "end": ends[1],
            **({"controls": [{"x": p["cx"], "z": p["cz"]}]} if "cx" in p else {}), **({"snap": p["snap"]} if "snap" in p else {})}


def _pieces(body: Any, batch: list[dict[str, Any]]) -> dict[str, dict[str, Any]] | None:
    """回执里每一步自己的那段；和发出的不是一一对应时返回 None。"""
    try:
        found = [(piece["id"], piece) for piece in body["segments"]]
        return dict(found) if sorted(op for op, _ in found) == sorted(step["op_id"] for step in batch) else None
    except (TypeError, KeyError):
        return None


def _piece_ends(piece: dict[str, Any]) -> list[dict[str, Any]]:
    return [piece.get(end) or {} for end in ("start", "end")]


def _joined(end: dict[str, Any], targets: list[str], batch: set[str]) -> bool:
    """端点是否接到了该接的对象。同批的路互相接上时 joined 也为真，却可能整组都没接到现有路，所以还要看接的是谁。"""
    snapped = end.get("snappedTo") or {}
    if not end.get("joined"):
        return False
    return snapped.get("kind") in ("junction", "segment (split)") or (
        snapped.get("kind") == "batch" and batch.issuperset(targets) and not set(targets).isdisjoint(snapped.get("ids") or []))


# ------------------------------------------------------------------ 读写桥

class _Bridge:
    def __init__(self, role: str, token: str | None, transport: Callable[..., Any] | None) -> None:
        self.role, self.token, self.transport = role, token, transport

    def call(self, method: str, path: str, params: dict[str, Any], *, body: Any = None,
             timeout: float = TIMEOUT_S) -> tuple[int, Any]:
        query = urlencode({k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()})
        reply = bridge_guard.guarded_request(
            method, f"{path}?{query}" if query else path, role=self.role, lock_token=self.token, body=body, timeout=timeout,
            transport=self.transport, return_http_error=True)
        body = reply.get("body")
        try:
            body = json.loads(body)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], body

    def read(self, path: str, **params: Any) -> dict[str, Any]:
        try:
            status, body = self.call("GET", path, params)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
        if status != 200 or not isinstance(body, dict):
            raise Halt("BRIDGE_READ_FAILED", {"path": path, "status": status, "body": body})
        return body


# ------------------------------------------------------------------ 按坐标回读

def _xz(place: dict[str, Any]) -> tuple[float, float]:
    return float(place["x"]), float(place["z"])


def _path(step: dict[str, Any], ends: Any = None) -> city_plan.Path3:
    """路段的平面线形；给了 ends 就用桥吸附后的两端。"""
    p = step["params"]
    a, b = ends or ((p["x1"], p["z1"]), (p["x2"], p["z2"]))
    return tuple(a), (p["cx"], p["cz"]) if "cx" in p else None, tuple(b)


def _middle(line: list[city_plan.Point]) -> city_plan.Point:
    return next(p for p, fraction in city_plan._samples(line, max(city_plan.polyline_length(line) / 8, 1.0))
                if fraction >= 0.5 - 1e-9)


def _tolerance(expect: dict[str, Any]) -> float:
    return max(expect.get("tolerance_m") or 0, BUILDING_TOLERANCE_M)


class _Lines:
    """一组折线，查某点离它们多远（超过吸附距离算无穷远），以及是否盖住整条线。"""

    def __init__(self, lines: Iterable[list[city_plan.Point]] = ()) -> None:
        self.lines: list[list[city_plan.Point]] = []
        self.index = city_plan._Nearby()
        for line in lines:
            self.add(line)

    def add(self, line: list[city_plan.Point]) -> None:
        self.index.add(len(self.lines), line)
        self.lines.append(line)

    def gap(self, p: city_plan.Point) -> float:
        return min((city_plan._nearest(self.lines[i], p)[0] for i, _ in self.index.at(p)), default=math.inf)

    def runs_along(self, line: list[city_plan.Point]) -> bool:
        """某条路的中点是否落在这些线上，而且走向一致。"""
        u, p = city_plan._heading(line, 0.5), city_plan._along(line, 0.5)
        return any(gap <= MID_TOLERANCE_M and abs(u[0] * v[0] + u[1] * v[1]) >= city_plan.PARALLEL_COS for i, gap, at in self.index.close(p)
                   for v in [city_plan._heading(self.lines[i], at)])

    def cover(self, path: city_plan.Path3, ends: float, middle: float) -> bool:
        """这些线合起来是否沿整条路都在容差内；容差从两端的 ends 线性收到中点的 middle。"""
        # 至少分四段取点：只看两端的话，左右相邻的路就能冒充中间没建的一段。
        return all(self.gap(p) <= middle + (ends - middle) * abs(2 * fraction - 1)
                   for p, fraction in city_plan._samples(city_plan._polyline(path), min(16.0, city_plan._length(path) / 4)))


def _road_lines(roads: Iterable[dict[str, Any]]) -> _Lines:
    return _Lines(map(city_plan._road_points, roads))


class _Site:
    """现场核对。每种 find 返回 built、deviated、missing；认不出返回 None。"""

    def __init__(self, bridge: _Bridge, order: dict[str, Any]) -> None:
        self.bridge = bridge
        self.buildings = [s for s in [*order["neighbours"], *order["steps"]] if s["expect"]["kind"] == "building"]
        self.loose: dict[str, list[list[float]]] = {}  # 已建成的路段里，应当接上却没有接上的端点
        self.seen: dict[int, dict[str, Any]] = {}  # 回读时见过的道路，verify 用来找多出来的路和孤立的路
        self.nodes: dict[int, dict[str, Any]] = {}  # 回读时见过的路口
        self.blind: list[str] = []  # 周边路段超过桥单次返回上限、接合没法核对的步骤

    def find(self, step: dict[str, Any]) -> str | None:
        return getattr(self, f"_{step['expect']['kind']}")(step, step["expect"])

    def graph(self, points: list[tuple[float, float]], **query: Any) -> dict[str, Any]:
        x0, z0, x1, z1 = city_plan._bbox(points)
        center = (x0 + x1) / 2, (z0 + z1) / 2
        radius = max(dist(center, p) for p in points) + EDGE_HALF_M
        graph = self.bridge.read("/city/road-graph", x=round(center[0], 3), z=round(center[1], 3), radius=math.ceil(radius),
                                 limit=3000, curves=True, nets="all", **query)
        roads, curves = graph["roads"], graph.get("curves")
        if isinstance(curves, list) and len(curves) == len(roads):
            for road, controls in zip(roads, curves):
                road["controls"] = controls
        graph["complete"] = graph["roadsMatched"] <= len(roads)
        return graph

    def note(self, graph: dict[str, Any]) -> None:
        """记下回读见到的道路和路口。"""
        self.seen.update({r["road"]["index"]: r for r in graph["roads"] if r.get("flowPercent") is not None})
        self.nodes.update({j["node"]["index"]: j for j in graph["junctions"] if "node" in j})

    def _net(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        path, snap = _path(step, step["result"].get("ends")), step["params"].get("snap", city_plan.SNAP_M)
        line = city_plan._polyline(path)
        graph = self.graph(line)
        if graph["complete"]:
            if step["work"] == "road":
                self.note(graph)
        else:
            if step["work"] == "road":
                parts = [self.graph([p]) for p, _ in city_plan._samples(line, EDGE_HALF_M)]
                for part in parts:
                    self.note(part)
                if not all(part["complete"] for part in parts):
                    self.blind.append(step["op_id"])
            graph = self.graph(line, query=expect["prefab"])
            if not graph["complete"]:
                raise Halt("READBACK_INCOMPLETE", f"{step['op_id']} 周边路段超过桥单次返回上限，无法核对")
        same = [r for r in graph["roads"] if str(r.get("prefab")).casefold() == expect["prefab"].casefold()]
        quarter = dist(path[0], path[2]) / 4
        if _road_lines(same).cover(path, snap, min(MID_TOLERANCE_M, quarter)):
            joined = [_xz(j["position"]) for j in graph["junctions"] if j.get("segmentsConnected", 2) >= 2]
            self.loose[step["op_id"]] = [list(end) for i, end in enumerate((path[0], path[2])) if i in step.get("joins", [])
                                         and not any(dist(end, node) <= snap for node in joined)]
            return "built"
        # 吸附距离以内还有一条走向相同的路，说明建偏了或预制件不对。桥只给道路报流量，管线不能和道路混比。
        rivals = [r for r in graph["roads"] if r.get("flowPercent") is not None] if step["work"] == "road" else same
        loose = min(city_plan.SNAP_M, quarter)
        return "deviated" if _road_lines(rivals).cover(path, loose, loose) else "missing"

    def _owns(self, step: dict[str, Any], spot: tuple[float, float]) -> bool:
        """同名设施挨得近时，这座建筑归离它最近的那一步，一座不能顶两座。还没发出过的步骤不参与认领。"""
        def claim(s: dict[str, Any]) -> tuple[float, str]:
            return dist(spot, tuple(s["result"].get("placed_at") or s["expect"]["at"])), s["op_id"]
        return all(claim(step) <= claim(s) for s in self.buildings if s is not step and _was_sent(s)
                   and s["expect"]["prefab"].casefold() == step["expect"]["prefab"].casefold())

    def spots(self, expect: dict[str, Any]) -> list[tuple[float, float]]:
        """预期位置附近的同名建筑。"""
        found = self.bridge.read("/city/buildings/near", x=expect["at"][0], z=expect["at"][1], limit=300, query=expect["prefab"],
                                 radius=math.ceil(max(_tolerance(expect), BUILDING_NEAR_M)))["buildings"]
        return [_xz(b["position"]) for b in found if str(b.get("prefab")).casefold() == expect["prefab"].casefold()]

    def _building(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        others = step["result"].get("others")
        mine = [spot for spot in self.spots(expect) if (
            self._owns(step, spot) if others is None else all(dist(spot, tuple(o)) > 1.0 for o in others))]
        gap, spot = min(((dist(spot, tuple(expect["at"])), spot) for spot in mine), default=(math.inf, None))
        if gap <= _tolerance(expect):
            step["result"]["placed_at"] = list(spot)
            return "built"
        return "deviated" if gap < BUILDING_NEAR_M else "missing"

    def nets_near(self, at: list[float]) -> int:
        return self.graph([tuple(at)])["roadsMatched"]

    def _interchange(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        """立交没有建筑实体：回执给了路端就核对路端，否则比较发送前后的路段数。"""
        response = (step["result"].get("response") or {}).get("body")
        ends = response.get("newNetEnds") if isinstance(response, dict) else None
        if ends:
            graph = self.graph([tuple(expect["at"]), *map(_xz, ends)])
            self.note(graph)
            nodes = [_xz(j["position"]) for j in graph["junctions"]]
            there = [any(dist(_xz(end), n) <= MID_TOLERANCE_M for n in nodes) for end in ends]
            return "built" if all(there) else "deviated" if any(there) else "missing"  # 还剩一部分就不能当作没建过
        before = step["result"].get("nets_before")
        return None if before is None else "built" if self.nets_near(expect["at"]) > before else "missing"

    def _transit_stop(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        stops = self.bridge.read("/transit/stops", type=expect["type"], x=expect["at"][0], z=expect["at"][1],
                                 radius=STOP_TOLERANCE_M)["stops"]
        return "built" if stops else "missing"

    def _transit_line(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        lines = self.bridge.read("/transit/lines", type=expect["type"], query=expect["name"], limit=200)["lines"]
        return "built" if any(line.get("name") == expect["name"] for line in lines) else "missing"

    def district(self, polygon: list[list[float]]) -> dict[str, Any] | None:
        for item in self.bridge.read("/districts")["districts"]:
            if item["polygonNodes"] != len(polygon):
                continue
            nodes = list(map(_xz, self.bridge.read("/districts/detail", **item["entity"])["nodes"]))
            if all(any(dist(tuple(corner), n) <= CORNER_TOLERANCE_M for n in nodes) for corner in polygon):
                return item["entity"]
        return None

    def _district(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return "built" if self.district(expect["polygon"]) else "missing"

    def _district_policy(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        entity = self.district(expect["polygon"])
        policies = self.bridge.read("/district/policies", **entity)["policies"] if entity else []
        return "built" if any(
            str(p["name"]).casefold() == expect["name"].casefold() and p["active"] == expect["active"]
            and abs(p["adjustment"] - expect.get("adjustment", p["adjustment"])) < 0.01 for p in policies) else "missing"

    def _zone(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        """只看整格落在矩形内的格子。已长出建筑的格子不会被重新划区，不算偏差。"""
        data = self.bridge.read("/city/zoning/cells")
        x0, z0, x1, z1 = expect["rect"]
        wanted = expect["zone"].casefold()  # 桥按不分大小写找区划，回来的是游戏里的写法
        inside = [((data["zones"][zone] or "").casefold() if zone >= 0 else None, occupied) for x, z, zone, occupied in data["cells"]
                  if x0 + 4 <= x <= x1 - 4 and z0 + 4 <= z <= z1 - 4]
        right = [name == wanted for name, occupied in inside if name == wanted or not occupied]
        return "built" if right and all(right) else "deviated" if any(right) else "missing"


# ------------------------------------------------------------------ 施工

class _Run:
    def __init__(self, path: Path, order: dict[str, Any], bridge: _Bridge, ready: _Ready, *, max_ops: int,
                 max_seconds: float, without_preview: str | None, receipt: Any, gap_approval: Any, no_batch: bool) -> None:
        self.path, self.order, self.bridge = path, order, bridge
        self.summary, self.frame, self.plan = ready.summary, ready.frame, ready.plan
        self.site = _Site(bridge, order)
        self.max_ops, self.deadline = max_ops, time.monotonic() + max_seconds
        self.without_preview, self.receipt, self.gap_approval = without_preview, receipt, gap_approval
        self.no_batch = no_batch or not ready.registered  # 成片接口比 /state 的 session 晚出，没有 session 就不必去试
        self.sent = 0
        self.at: str | None = None

    def save(self) -> None:
        _save(self.path, self.order)

    def spent(self) -> bool:
        return self.sent >= self.max_ops or time.monotonic() >= self.deadline

    def recheck(self) -> None:
        """重编带过来的立交和推进模拟先按现场重新认定：读回旧档后已经不在的，清掉记录重做。"""
        for step in self.order["steps"]:
            if not step.get("recheck"):
                continue
            if step["expect"]["kind"] == "sim":
                gone = self.frame < step["result"]["start_frame"]
                if self.frame < step["result"]["target_frame"] - SIM_SLACK_FRAMES:
                    step["state"] = "sent"  # 旧档落在增长窗口中间，只补剩下的时间
            else:
                gone = step["state"] == "ok" and self.site.find(step) == "missing"
            if gone:
                step.update(state="pending", attempts=0, result={})
            del step["recheck"]
        self.save()

    def rolled_back(self) -> str | None:
        """找出一个记为完成、现场却已不在的步骤。存档只会整体退回，看最后一项和帧号就够。"""
        steps = self.order["steps"]
        for step in steps:
            if step["expect"]["kind"] == "sim" and step["state"] != "pending":
                floor = "start_frame" if step["state"] == "sent" else "target_frame"
                if self.frame < step["result"][floor] - SIM_SLACK_FRAMES * (step["state"] == "ok"):
                    return step["op_id"]
        built = [s for s in steps if s["state"] == "ok" and s["route"] not in (None, "/sim/run")]
        last = built[-1] if built else self.order.get("foundation")
        return last["op_id"] if last and self.site.find(last) == "missing" else None

    def check_hubs(self) -> None:
        """立交真实路端要建成后才知道。方案的连接线够不着时停下，不去修一条悬空的路。"""
        for step in self.order["steps"]:
            body = (step["result"].get("response") or {}).get("body")
            ends = body.get("newNetEnds") if step["state"] == "ok" and isinstance(body, dict) else None
            far = [a for a in step.get("approaches", []) if ends and min(dist((a[1], a[2]), _xz(e)) for e in ends) >= city_plan.SNAP_M]
            if far:
                raise Halt("INTERCHANGE_GAP", {"interchange": step["op_id"], "too_far": far, "real_ends": ends, "message": (
                    f"连接线端点离立交真实路端都不小于 {city_plan.SNAP_M:.0f} m，接不上。把端点改到 real_ends 上，重新报批后续办")})

    def go(self) -> None:
        self.recheck()
        lost = self.rolled_back()
        if lost:
            raise Halt("SAVE_ROLLED_BACK", f"上次完成的 {lost} 现场已不存在，可能读回了旧档；"
                                           "请先用 verify 核对，再 revision 加一、重新采集并 compile")
        for step in self.order["steps"]:
            while step["state"] != "ok":  # 整批没建成要重试，或改走逐段时，才会转第二圈
                self.at = step["op_id"]
                self.check_hubs()
                if self.spent():
                    raise Halt("LIMIT_REACHED", "本次额度已用完，再次运行会从这一步继续")
                kind = step["expect"]["kind"]
                if kind == "checkpoint":
                    self.checkpoint(step)
                elif kind == "sim":
                    self.allow(step)
                    self.grow(step)
                elif step["state"] in ("sent", "unknown") and "batch" in step["result"]:
                    self.settle_batch([s for s in self.order["steps"] if s["state"] in ("sent", "unknown")
                                       and s["result"].get("batch") == step["result"]["batch"]], confirmed=False)
                elif len(batch := self.batch_from(step)) > 1:
                    self.build_batch(batch)
                elif step["state"] != "ok":
                    self.build(step)
        self.at = None

    def done(self, step: dict[str, Any]) -> None:
        loose = self.site.loose.get(step["op_id"])
        if loose:
            step["state"] = "failed"
            self.save()
            raise Halt("NOT_JOINED", {"ends": loose, "response": step["result"].get("response"),
                                      "message": "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办"})
        step["state"] = "ok"
        self.save()

    def allow(self, step: dict[str, Any]) -> None:
        blocked = _scope_block(self.summary, step)
        if not blocked and self.summary.get("build_allowed") is not True:
            blocked = _red_light_approval_block(self.order, self.summary, step, self.gap_approval)
        if not blocked and step["tia"]:
            blocks = city_plan.high_density_blocks(self.plan, self.order["phase"])
            phase = next(p for p in self.plan["phases"] if p["no"] == self.order["phase"])
            blocked = _tia_block(self.order, self.receipt, step["tia"], self.summary.get("population"), blocks,
                                 phase.get("population_add_max"), city_plan.tia_zones(self.plan, self.order["phase"]))
        if blocked:
            raise Halt(*blocked)

    def checkpoint(self, step: dict[str, Any]) -> None:
        fresh = not any(s["result"].get("sent_revision") == self.order["revision"] for s in self.order["steps"])
        healthy = self.summary.get("build_scope") == "NORMAL" and (
            self.summary.get("build_allowed") is True or self.summary.get("gap_fill_allowed") is True)
        if not fresh:
            raise Halt("CHECKPOINT", f"道路与水电污这一段已完成。{SETTLE}（revision 加一），跑 full 体检，build_scope 为 NORMAL 后，"
                                     "用新快照重新 compile 本期，换新锁再续办"
                       + (f"。本期含高密分区，须做 TIA。{TIA_SAMPLING}" if any(s["tia"] for s in self.order["steps"]) else ""))
        if not healthy:
            scope = self.summary.get("build_scope")
            raise Halt("AUDIT_BLOCKED", f"本轮重采后的体检仍不能过检查点，build_scope 为 {scope}。{_why_blocked(self.summary)}。"
                                        "先解决这些问题；只把 revision 加一不会放行")
        self.done(step)

    def build(self, step: dict[str, Any]) -> None:
        solid = step["expect"]["kind"] in ("net", "building")
        if step["state"] in ("sent", "unknown"):
            if self.settle(step, confirmed=False):
                return
        else:
            found = self.site.find(step)
            if found == "built":
                return self.done(step)
            if step["state"] == "failed":
                raise Halt("STEP_FAILED", {"attempts": step["attempts"], **step["result"]})
            if found == "deviated" and solid:
                raise Halt("DEVIATED", f"{step['op_id']} 的位置已有相近但不一致的道路或同名建筑，继续会重复建造；须先处理或改方案复批")
        while True:
            if step["attempts"] >= MAX_ATTEMPTS:
                step["state"] = "failed"
                self.save()
                raise Halt("RETRY_LIMIT", {"attempts": step["attempts"], **step["result"]})
            if self.spent():
                raise Halt("LIMIT_REACHED", "本次额度已用完，再次运行会从这一步继续")
            self.allow(step)
            params = dict(step["params"])
            if step.get("resolve"):
                entity = self.site.district(step["resolve"]["polygon"])
                if entity is None:
                    raise Halt("DISTRICT_NOT_FOUND", "现场找不到这个分区，无法设置政策")
                params.update({key: entity[key] for key in step["resolve"]["into"]})
            if self.preview(step, params):
                params["allowDemolish"] = True
            if self.send(step, params):
                return

    def preview(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """通过才返回；返回 True 表示要带上市长批准的拆除。"""
        path = _preview_path(step)
        if path:
            try:
                status, body = self.bridge.call("POST", path, params)
            except bridge_guard.BridgeTransportError as exc:
                raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc
            info = body if isinstance(body, dict) else {}
            if not _no_preview(status, body):
                verdict = info.get("verdict") if status == 200 else None
                step["result"]["preview"] = {"verdict": verdict, **{
                    key: info.get(key) for key in ("warnings", "willDemolish", "cost", "line", "stop") if info.get(key)}}
                approved = verdict == "needs_approval" and _demolition_approved(step, info)
                if approved and self.summary.get("build_allowed") is not True and not _is_traffic_fix(
                        self.summary, step, self.gap_approval):
                    raise Halt("GAP_FILL_ONLY", "体检有严重问题，补缺口不含拆改；体检恢复后再按批准的清单拆除")
                if verdict == "pass" or approved:
                    self.check_snap(step, info.get("input"))
                    self.check_transit(step, info)
                    return approved
                codes = {"needs_approval": "NEEDS_APPROVAL", "blocked": "PREVIEW_BLOCKED"}
                raise Halt(codes.get(verdict, "PREVIEW_FAILED"), {"path": path, "status": status, "body": body})
        if path and step["route"].startswith("/build/") and self.summary.get("build_allowed") is not True:
            raise Halt("PREVIEW_UNAVAILABLE", "体检有严重问题时，补缺口和治堵都须先预演；当前桥没有真预演，可能直接拆掉现有建筑，须换桥或人工接管")
        if not self.without_preview:
            raise Halt("PREVIEW_UNAVAILABLE", f"当前桥没有 {step['route']} 的真预演。市长批准免预演后，用 --without-preview 写明依据")
        step["result"]["without_preview"] = self.without_preview
        return False

    def check_snap(self, step: dict[str, Any], snapped: Any) -> None:
        """记下桥吸附后的两端供回读；该接上却没有吸附到任何东西的，不建。"""
        if step["expect"]["kind"] != "net" or not isinstance(snapped, dict) or "start" not in snapped:
            return
        self.keep_ends(step, snapped["start"], snapped.get("end"))
        planned = _path(step)
        loose = [list(planned[2 * i]) for i in step.get("joins", []) if not snapped.get(("startSnappedTo", "endSnappedTo")[i])]
        if loose:
            raise Halt("NOT_JOINED", {"ends": loose, "message": "这些端点应当接上已有的路或立交，预演显示附近没有可接的端点或路段；"
                                                                "没有施工，须改方案或先接通"})

    def check_transit(self, step: dict[str, Any], info: dict[str, Any]) -> None:
        """站牌和线路预演通过后，再看桥认出的位置、站点和车辆段是不是方案要的。"""
        expect = step["expect"]
        try:
            if expect["kind"] == "transit_stop":
                spot = _xz(info["stop"]["position"])
            elif expect["kind"] == "transit_line":
                depots = info["line"]["depotsOfThisType"]
                found = [(stop["stop"]["index"], stop["stop"]["version"]) for stop in info["input"]["stops"]]
                if type(depots) is not int or len(found) != len(expect["stops"]):
                    raise ValueError("车辆段数量不是整数，或站数和方案不同")
            else:
                return
        except (TypeError, KeyError, ValueError) as exc:
            raise Halt("PREVIEW_FAILED", {"message": "预演回执缺少站牌或线路的核对内容，不能当作通过", "error": repr(exc), "body": info}) from exc
        if expect["kind"] == "transit_stop":
            if dist(spot, tuple(expect["at"])) > STOP_TOLERANCE_M:
                raise Halt("STOP_OFF_TARGET", {"planned": expect["at"], "snapped": list(spot), "message": (
                    f"桥把站牌挪到了离方案位置超过 {STOP_TOLERANCE_M:.0f} m 的地方，建了也对不上方案。没有施工，须改方案里的位置")})
            return
        places = defaultdict(list)
        for entity, at in zip(found, expect["stops"]):
            if at not in places[entity]:
                places[entity].append(at)
        merged = [spots for spots in places.values() if len(spots) > 1]
        if merged:
            raise Halt("STOPS_COLLAPSED", {"stops": merged, "message": "方案里的不同站点被认成了现场同一个站。没有施工，须核对这些站是否都已建成、离得是否太近"})
        depot = next(line for line in self.plan["transit"] if line["id"] == step["source"]).get("depot")
        if depot and not depots:
            raise Halt("LINE_NO_DEPOT", f"方案给这条线指定了车辆段 {depot}，现场却没有同类型车辆段，建了也不发车；先查 {depot} 是否建成")

    @staticmethod
    def keep_ends(step: dict[str, Any], *ends: Any) -> None:
        path = _path(step)
        try:
            spots = [_xz(end) for end in ends]
        except (TypeError, KeyError, ValueError):
            return
        if all(dist(spot, end) < city_plan.SNAP_M for spot, end in zip(spots, (path[0], path[2]))):
            step["result"]["ends"] = spots

    def send(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        result = step["result"]
        if step["expect"]["kind"] == "interchange":
            result["nets_before"] = self.site.nets_near(step["expect"]["at"])
        elif step["expect"]["kind"] == "building" and "others" not in result:
            result["others"] = self.site.spots(step["expect"])  # 发出后多出来的那座才是这一步的
        result.pop("response", None)
        result.pop("batch", None)
        result.update(sent_revision=self.order["revision"], sent_at=now_iso())
        step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed = False
        try:
            status, body = self.bridge.call("POST", step["route"], params)
        except bridge_guard.BridgeTransportError as exc:
            result["response"] = {"error": exc.code, "detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            self.not_sent(step)  # 守卫没有放行，请求没有发出
            raise
        else:
            result["response"] = {"status": status, "body": body}
            confirmed = 200 <= status < 300
            if confirmed and isinstance(body, dict) and step["expect"]["kind"] == "net":
                self.keep_ends(step, *((body.get(end) or {}).get("position") for end in ("start", "end")))
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                self.not_sent(step)
                raise Halt("NEEDS_APPROVAL", result["response"])
        self.sent += 1
        return self.settle(step, confirmed)

    def not_sent(self, *steps: dict[str, Any]) -> None:
        for step in steps:
            for key in ("sent_revision", "sent_at", "batch"):
                step["result"].pop(key, None)
            step.update(state="pending", attempts=step["attempts"] - 1)
        self.save()

    def batch_from(self, first: dict[str, Any]) -> list[dict[str, Any]]:
        """从 first 起按顺序收可以一次建成的道路。

        排在后面、现场已有的只跳过，轮到它时再记完成：它要接的路可能就在这一批里，现在去看会误报没接上；
        提前记完成还会让 rolled_back 拿它当最后一项，看不出前面的路已随旧档退回。
        """
        if self.no_batch or self.summary.get("build_allowed") is not True:
            return []
        batch: list[dict[str, Any]] = []
        points: list[city_plan.Point] = []
        for step in self.order["steps"][self.order["steps"].index(first):]:
            if step["state"] == "ok":
                continue
            if (step["route"] != "/build/road/connect" or step["work"] != "road" or step["state"] != "pending"
                    or step["attempts"] >= MAX_ATTEMPTS or step.get("demolish_approval") or len(batch) >= BATCH_MAX
                    or "one_by_one" in step["result"]
                    or len(step["op_id"]) > BATCH_ID_MAX or batch and self.spent()):
                break
            around = points + [p for p in _path(step) if p]
            x0, z0, x1, z1 = city_plan._bbox(around)
            if math.hypot(x1 - x0, z1 - z0) > BATCH_SPAN_M:
                break
            try:
                found = self.site.find(step)
                if found == "missing":
                    self.allow(step)
            except Halt:
                if step is first:
                    raise
                break  # 前面的先建，轮到它排第一时会原样报出
            if found == "built":
                if step is first:
                    self.done(step)
                    break
                continue
            if found != "missing":
                break
            batch.append(step)
            points = around
        return batch

    def build_batch(self, batch: list[dict[str, Any]]) -> None:
        """整批一次预演、一次发送，各步一起落盘。桥没有成片接口，或合批接不上时一段都不建，由 go 改走逐段。"""
        if not self.preview_batch(batch):
            return
        first = batch[0]
        name = f"{self.order['wo_id']}@r{self.order['revision']}/{first['op_id']}/{first['attempts'] + 1}"
        for step in batch:
            step["result"].pop("response", None)
            step["result"].update(batch={"id": name, "size": len(batch)}, sent_revision=self.order["revision"], sent_at=now_iso())
            step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed, pieces = False, None
        try:
            status, body = self.bridge.call("POST", "/build/network", {}, body={"segments": list(map(_segment, batch))},
                                            timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            shared, whole = {"error": exc.code}, {"detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            self.not_sent(*batch)
            raise
        else:
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                self.not_sent(*batch)
                raise Halt("NEEDS_APPROVAL", {"status": status, "body": body})
            confirmed = 200 <= status < 300
            pieces = _pieces(body, batch) if confirmed else None
            shared = {"status": status}
            whole = {"overall": {k: v for k, v in body.items() if k != "segments"}} if pieces else {"body": body}
        for step in batch:
            piece = (pieces or {}).get(step["op_id"])
            step["result"]["response"] = {**shared, **({"body": piece} if piece else {"batch": name}), **(whole if step is first else {})}
            if piece:
                self.keep_ends(step, *(end.get("position") for end in _piece_ends(piece)))
        self.sent += 1
        self.settle_batch(batch, confirmed)

    def preview_batch(self, batch: list[dict[str, Any]]) -> bool:
        """通过返回 True；桥没有成片接口，或有端点没接到该接的对象，返回 False；其余停工，一段不建。"""
        path = "/build/preview/network"
        try:
            status, body = self.bridge.call("POST", path, {}, body={"segments": list(map(_segment, batch))}, timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc
        if _no_preview(status, body):
            self.no_batch = True
            return False
        pieces = _pieces(body, batch) if status == 200 else None
        verdict = body.get("verdict") if pieces else None
        if verdict not in ("pass", "needs_approval", "blocked"):
            raise Halt("PREVIEW_FAILED", {"path": path, "status": status, "body": body, "message": "这一批没有施工；可用 --no-batch 逐段修"})
        whole = {k: v for k, v in body.items() if k not in ("segments", "input", "coverage")}
        if verdict == "needs_approval":
            raise Halt("NEEDS_APPROVAL", {**whole, "path": path, "by_step": {
                op: {"count": piece.get("willDemolishCount", len(piece["willDemolish"])), "items": piece["willDemolish"]}
                for op, piece in pieces.items() if piece.get("willDemolish")},
                "message": "一段都没有建。市长按步批准后，把 items 写进对应步骤的 demolish_approval，这些步骤会单独修，其余仍成片修"})
        if verdict == "blocked":
            raise Halt("PREVIEW_BLOCKED", {**whole, "path": path, "by_step": {
                op: found for op, piece in pieces.items() if (found := [*(piece.get("errors") or []), *(piece.get("problems") or [])])},
                "message": "一段都没有建。改方案复批，或用 --no-batch 逐段修，先建没问题的部分"})
        loose, ops = {}, {step["op_id"] for step in batch}
        for step in batch:
            planned, ends = _path(step), _piece_ends(pieces[step["op_id"]])
            apart = [list(planned[2 * i]) for i in step.get("joins", []) if not _joined(ends[i], step["joins_to"][i], ops)]
            if apart:
                loose[step["op_id"]] = apart
        if loose:
            # 成片接口按高度挑可接的路，逐段接口不看高度，常能接上。记进工单，续办时不再为这一批重试合批。
            for step in batch:
                step["result"]["one_by_one"] = loose
            self.save()
            return False
        for step in batch:
            self.keep_ends(step, *(end.get("position") for end in _piece_ends(pieces[step["op_id"]])))
            step["result"]["preview"] = {"verdict": verdict, **({key: body[key] for key in ("warnings", "cost") if body.get(key)}
                                                                if step is batch[0] else {})}
        return True

    def settle_batch(self, batch: list[dict[str, Any]], confirmed: bool) -> None:
        """逐步回读判定，全部步骤一次落盘。整批都没建就退回待办，由 go 重新收批。"""
        found, why = None, "桥工具一直没有空闲"
        try:
            if self.tools_idle():
                found = [self.site.find(step) for step in batch]
        except Halt as halt:
            why = {"code": halt.code, "reason": halt.reason}
        response = batch[0]["result"].get("response")
        if found is None:
            for step in batch:
                step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": why, "steps": len(batch), "response": response})
        if not confirmed and set(found) == {"missing"}:
            for step in batch:
                step["state"] = "pending"
            self.save()
            return
        wrong, loose = {}, {}
        for step, seen in zip(batch, found):
            op = step["op_id"]
            if seen != "built":
                wrong[op] = seen
            elif self.site.loose.get(op):
                loose[op] = self.site.loose[op]
            step["state"] = "failed" if op in wrong or op in loose else "ok"
        self.save()
        if wrong:
            raise Halt("READBACK_MISMATCH", {"by_step": wrong, "unjoined": loose, "response": response, "message": (
                "成片路网本应全有或全无，现场却只有一部分或一段都没有，可能被别的操作动过；没建成的步骤已停下")})
        if loose:
            raise Halt("NOT_JOINED", {"by_step": loose, "response": response,
                                      "message": "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办"})

    def tools_idle(self) -> bool:
        """空闲时返回 True。请求按先后处理，所以能读到状态就说明之前的写请求已经离开队列。"""
        for attempt in range(TOOL_WAIT_TRIES):
            if attempt:
                time.sleep(TOOL_WAIT_S)
            tools = self.bridge.read("/build/tools/status").get("tools")
            if isinstance(tools, list) and tools and all(tool.get("stage") == "Idle" for tool in tools):
                return True
        return False

    def settle(self, step: dict[str, Any], confirmed: bool) -> bool:
        """判定已发出的一步：建成返回 True，确认没建返回 False，说不清就停工。"""
        try:
            found = self.site.find(step) if self.tools_idle() else None
            why: Any = "桥工具一直没有空闲，或回读认不出这一步"
        except Halt as halt:
            found, why = None, {"code": halt.code, "reason": halt.reason}
        if found is None:
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": why, "response": step["result"].get("response")})
        if found == "built":
            self.done(step)
            return True
        if confirmed or (found == "deviated" and step["expect"]["kind"] in ("net", "building")):
            step["state"] = "failed"
            self.save()
            raise Halt("READBACK_MISMATCH", {"found": found, "response": step["result"].get("response")})
        step["state"] = "pending"
        self.save()
        return False

    def grow(self, step: dict[str, Any]) -> None:
        """推进模拟。到时、额度用完或被游戏卡住都先暂停再退出；目标帧落盘，续办只补剩下的时间。"""
        result = step["result"]
        while True:
            sim = _game_state(self.bridge, self.order)["simulation"]
            if "target_frame" not in result:
                result.update(start_frame=sim["frameIndex"], sent_revision=self.order["revision"], sent_at=now_iso(),
                              target_frame=sim["frameIndex"] + int(step["params"]["hours"] * FRAMES_PER_HOUR))
                step["state"] = "sent"
                self.save()
            left = result["target_frame"] - sim["frameIndex"]
            if sim["frameIndex"] < result["start_frame"]:
                raise Halt("SAVE_ROLLED_BACK", "游戏帧号比推进开始时还小，说明读回了旧档")
            if left <= SIM_SLACK_FRAMES or self.spent() or sim.get("forcedPause"):
                if not sim["paused"]:
                    self.sim(cancel=True)
                if left <= SIM_SLACK_FRAMES:
                    return self.done(step)
                if sim.get("forcedPause"):
                    # 不发 cancel：那会清掉目标帧，解除后游戏反而没有停下的时候。
                    raise Halt("SIM_HELD", (
                        f"游戏被 {sim['forcedPause']} 卡住（弹窗或窗口失焦），推进还没有真正停下：解除后游戏会自行继续，"
                        f"一直跑到第 {result['target_frame']} 帧才停，还差 {left / FRAMES_PER_HOUR:.1f} 游戏小时。"
                        "不想让它跑就在解除后手动暂停；要继续就在解除后再次运行，会按帧号接上。停下之前不要做别的施工"))
                raise Halt("LIMIT_REACHED", f"模拟已暂停，还差 {left / FRAMES_PER_HOUR:.1f} 游戏小时")
            if sim["paused"]:
                self.sim(hours=round(max(0.1, left / FRAMES_PER_HOUR), 3))
            time.sleep(SIM_POLL_S)

    def sim(self, **params: Any) -> None:
        try:
            status, body = self.bridge.call("POST", "/sim/run", params)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("SIM_UNKNOWN", f"推进模拟的请求没有回音（{exc}）；请看游戏是否在运行，续办会按帧号接上") from exc
        if status != 200:
            raise Halt("SIM_FAILED", {"status": status, "body": body})


def _game_state(bridge: _Bridge, order: dict[str, Any]) -> dict[str, Any]:
    state = bridge.read("/state")
    if state.get("cityLoaded") is not True or state.get("isLoading") is not False:
        raise Halt("CITY_NOT_READY", state)
    if order["city_name"] and state.get("cityName") != order["city_name"]:
        raise Halt("CITY_MISMATCH", f"工单属于 {order['city_name']}，游戏里是 {state.get('cityName')}")
    return state


class _Ready(NamedTuple):
    summary: dict[str, Any]  # 体检摘要
    frame: int
    plan: dict[str, Any]
    registered: bool  # 基准档已在回滚台账登记，可以用脚本读回


def _check_baseline(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]]) -> None:
    """同名旧档或别的城市的档不能当回滚基准。"""
    named = [save for save in saves if save.get("name") == baseline]
    if not named:
        raise Halt("BASELINE_NOT_FOUND", f"存档列表里没有 {baseline}；请暂停游戏，用 rollback_slots.py save 存基准档，再以它给出的槽名运行")
    for save in named:
        # C# 的 "o" 格式有 7 位小数。
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(save.get("lastModified")))
        try:
            fresh = datetime.fromisoformat(text).astimezone() >= datetime.fromisoformat(order["compiled_at"])
        except ValueError:
            fresh = False
        if fresh and order["city_name"] in (None, save.get("cityName")):
            return
    raise Halt("BASELINE_STALE", {"required": {"cityName": order["city_name"], "saved_after": order["compiled_at"]}, "found": named,
                                  "message": f"{baseline} 不是本城在本次 compile 之后存的档；请暂停游戏，用 rollback_slots.py save 重新存，再以它给出的槽名运行"})


def _check_registered(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]], lock_path: str,
                      session: dict[str, Any]) -> None:
    """只看城名和时间会放过同名的另一座城市、别的工单的基准，也看不出这个槽后来被快速存档盖过。"""
    try:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(lock_path)) or {"slots": {}}
    except work_order_lock.LockError as exc:
        raise Halt("BASELINE_NOT_REGISTERED", str(exc)) from exc
    slot = ledger["slots"].get(baseline, {})
    if slot.get("session_guid") != session.get("sessionGuid") or any(
            slot.get(key) != order[key] for key in ("save_id", "synthetic", "wo_id", "revision")) or not any(
            save.get("name") == baseline and save.get("local") is True and save.get("lastModified") == slot.get("saved_at")
            for save in saves):
        raise Halt("BASELINE_NOT_REGISTERED", f"{baseline} 没有登记为本工单 revision {order['revision']} 的基准，登记的不是游戏里这座城市，或登记后存档又变过；"
                                              "请暂停游戏，用 rollback_slots.py save --lock-token … 存基准档，再以它给出的槽名运行")


def _preflight(order: dict[str, Any], bridge: _Bridge, baseline: str) -> _Ready:
    """开工前逐项核对，缺一即停。先查离线项，都通过才访问游戏。"""
    plan = city_plan.load_plan(order["plan"])
    approval = Path(order["approval"])
    refused = city_plan.check_approval(plan, load_json(str(approval)) if approval.is_file() else None, order["phase"])
    if refused:
        raise Halt(*refused.split(": ", 1))
    fixed = _plan_steps(plan, order["phase"])
    if (order["plan_sha256"] != city_plan.plan_sha256(plan) or len(fixed) != len(order["steps"])
            or any(ours.get(key) != value for ours, theirs in zip(order["steps"], fixed) for key, value in theirs.items())):
        raise Halt("WORK_ORDER_STALE", "工单步骤与批准的方案不一致，须重新 compile")
    lock = bridge_guard.validate_work_order_lock(bridge.token)
    wrong = [key for key in ("save_id", "run_id", "wo_id", "synthetic", "revision") if lock[key] != order[key]]
    if wrong:
        raise Halt("LOCK_MISMATCH", f"锁与工单的 {', '.join(wrong)} 不一致")
    summary = _audit_summary(order)
    if not BASELINE_SLOT.fullmatch(baseline):
        raise Halt("BASELINE_INVALID", "基准档须为 pre_wo_slot_1 至 pre_wo_slot_5")

    state = _game_state(bridge, order)
    sim = state["simulation"]
    growing = next((s for s in order["steps"] if s["state"] != "ok"), {}).get("route") == "/sim/run"
    if sim["paused"] is not True and not growing:
        raise Halt("GAME_NOT_PAUSED", "须先暂停游戏再施工")
    saves = bridge.read("/game/saves")["saves"]
    _check_baseline(order, baseline, saves)
    if state.get("session"):
        _check_registered(order, baseline, saves, lock["lock_path"], state["session"])
    return _Ready(summary, sim["frameIndex"], plan, bool(state.get("session")))


def run(wo_path: str | Path, lock_token: str, baseline: str, *, max_ops: int = 40, max_seconds: float = 90.0,
        without_preview: str | None = None, tia_receipt: Any = None, gap_fill_approval: Any = None, no_batch: bool = False,
        transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    path = Path(wo_path)
    order = load_json(str(path))
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    job = None
    try:
        if order["synthetic"] and transport is None:
            raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能对着真实游戏施工")
        ready = _preflight(order, bridge, baseline)
        job = _Run(path, order, bridge, ready, max_ops=max_ops, max_seconds=max_seconds,
                   without_preview=without_preview if _text(without_preview) else None, receipt=tia_receipt,
                   gap_approval=gap_fill_approval, no_batch=no_batch)
        job.go()
        stop = {"code": "PHASE_DONE", "reason": "本期步骤全部完成"}
    except Halt as halt:
        stop = {"code": halt.code, "reason": halt.reason}
        if halt.code in ("STEP_FAILED", "READBACK_MISMATCH", "RETRY_LIMIT") and ready.registered:
            stop["rollback"] = (f"现场不能补救时，可回到本工单的基准档：rollback_slots.py restore --slot {baseline} --lock-token …，"
                                "先看它列出会丢弃什么，再加 --execute。执行器不会自己读档；读回后按它给的新 revision 重新采集并 compile")
    except bridge_guard.BridgeGuardError as exc:
        stop = {"code": exc.code, "reason": str(exc)}
    if job:
        order["last_stop"] = {**stop, "op_id": job.at, "at": now_iso()}
        job.save()
    return {"ok": stop["code"] in ("PHASE_DONE", "LIMIT_REACHED"), "wo_id": order["wo_id"], **stop,
            "op_id": job and job.at, "sent": job.sent if job else 0, "states": _states(order),
            "orphaned": [step["op_id"] for step in order["orphaned"]]}


# ------------------------------------------------------------------ 核对与状态

def _states(order: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for step in order["steps"]:
        counts[step["state"]] = counts.get(step["state"], 0) + 1
    return counts


def status(order: dict[str, Any]) -> dict[str, Any]:
    following = next((s for s in order["steps"] if s["state"] != "ok"), None)
    return {**{key: order[key] for key in ("wo_id", "phase", "save_id", "run_id", "synthetic", "revision", "last_stop")},
            "steps": len(order["steps"]), "states": _states(order),
            "next": following and {key: following[key] for key in ("seq", "op_id", "route", "state", "attempts")}}


def verify(order: dict[str, Any], *, role: str, lock_token: str | None = None, baseline: dict[str, Any] | None = None,
           transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """逐项比对现场与工单，只读，不改工单。给了施工前快照才判断多出来的路。

    unjoined 是建成了却没有接上的路端，unmet 是方案里两条路该相接、现场却没有共用路口的地方，crossed 是方案里上下分层、现场
    却接成路口的地方，islands 是只互相接通、没接到本期以外任何道路的路段，unchecked 是周边路段太多、接合没核对成的步骤，
    orphaned 是方案改过后仍留在现场的旧成果。有一项不空都不算完成。
    """
    site = _Site(_Bridge(role, lock_token, transport), order)
    found: dict[str, list[str]] = {"built": [], "missing": [], "deviated": [], "unverifiable": []}
    lost = []
    for step in order["steps"]:
        if step["route"] in (None, "/sim/run"):
            continue
        verdict = site.find(step) or "unverifiable"
        found[verdict].append(step["op_id"])
        if verdict == "missing" and step["state"] == "ok":
            lost.append(step["op_id"])
    unjoined = {op: ends for op, ends in site.loose.items() if ends}
    joints = _wrong_joints(site, order, set(found["built"]))
    left = [step["op_id"] for step in order["orphaned"] if site.find(step) in ("built", None)]
    out = {"wo_id": order["wo_id"],
           "complete": not (found["missing"] or found["deviated"] or found["unverifiable"] or unjoined or any(joints.values()) or left),
           **found, "unjoined": unjoined, **joints, "orphaned": left, "recorded_ok_but_missing": lost, "extra": None}
    if baseline is not None:
        out["extra"] = _extra_roads(order, site, baseline)
        out["complete"] = out["complete"] and not out["extra"]
    return out


def _wrong_joints(site: _Site, order: dict[str, Any], built: set[str]) -> dict[str, list[Any]]:
    """按路网节点逐处核对接合，各项含义见 verify。

    逐个端点核对只看得出附近有路口，看不出接的是谁；上下层认错时，几条新路会自成一片，或与越过的路接到一起。
    """
    steps = [step for step in order["steps"] if step["op_id"] in built and _is_road(step)]
    lines = _Lines(city_plan._polyline(_path(step, step["result"].get("ends"))) for step in steps)
    hubs = _hubs(order)
    groups, own = city_plan._Groups(), {}  # own：本期修出来的现场路段 → 它属于哪几步，立交自带的为空
    meeting: dict[int, list[tuple[set[str], str]]] = defaultdict(list)  # 路口 → 接在上面的各路段
    for index, road in site.seen.items():
        points = city_plan._road_points(road)
        near = [{i for i, gap, _ in lines.index.close(city_plan._along(points, at)) if gap <= MID_TOLERANCE_M
                 and steps[i]["expect"]["prefab"].casefold() == str(road.get("prefab")).casefold()} for at in (0.25, 0.5, 0.75)]
        ops = {steps[i]["op_id"] for i in near[1]} if all(near) else set()
        if ops or any(dist(_middle(points), at) <= reach and not under.runs_along(points) for at, reach, under in hubs):
            own[index] = ops
            groups.join(road["startNode"], road["endNode"])
        for end in ("startNode", "endNode"):
            meeting[road[end]].append((ops, str(road.get("prefab"))))
    # 路口上接的路比本期的多，就是接到了别的路；回读里没有这个路口时不下结论。
    ends: dict[int, int] = defaultdict(int)
    for index in own:
        for end in ("startNode", "endNode"):
            ends[site.seen[index][end]] += 1
    out = {groups.find(node) for node, count in ends.items()
           if node not in site.nodes or site.nodes[node]["roadsConnected"] > count or site.nodes[node].get("outsideConnection")}
    islands = sorted({op for index, ops in own.items() if groups.find(site.seen[index]["startNode"]) not in out for op in ops})

    ours = {step["op_id"] for step in steps}

    def share(spot: dict[str, Any], reach: float, group: Callable[[int], Any], strict: bool) -> bool:
        """这一处附近有没有两条路共用的路口。对方不是本期的路时按预制件认；strict 为假就不看预制件，它可能已被玩家升级。"""
        def theirs(ops: set[str], prefab: str) -> bool:
            return spot["other"] in ops if spot["other"] in ours else not ops and (not strict or prefab.casefold() == spot["prefab"].casefold())
        spots: dict[Any, list[int]] = defaultdict(list)
        for node in meeting:
            if node in site.nodes:
                spots[group(node)].append(node)
        for nodes in spots.values():
            roads = [road for node in nodes for road in meeting[node]]
            if (min(dist(_xz(site.nodes[node]["position"]), tuple(spot["at"])) for node in nodes) < reach and any(spot["op"] in ops for ops, _ in roads)
                    and (any(theirs(ops - {spot["op"]}, prefab) for ops, prefab in roads if ops != {spot["op"]})
                         or spot["other"] not in ours and sum(site.nodes[node]["roadsConnected"] for node in nodes) > len(roads))):  # 还有没读到的路接在这里
                return True
        return False

    close = city_plan._Groups()  # 只隔一小截路的路口算一处
    for road in site.seen.values():
        if city_plan.polyline_length(city_plan._road_points(road)) < 2 * city_plan.SNAP_M:
            close.join(road["startNode"], road["endNode"])
    joints = {kind: [spot for spot in order.get("joints", {}).get(kind, []) if spot["op"] in ours - set(site.blind)
                     and (spot["other"] in ours or spot["other"] not in {s["op_id"] for s in order["steps"]})] for kind in ("meet", "apart")}
    return {"unmet": [spot for spot in joints["meet"] if not share(spot, MEET_REACH_M, close.find, False)],
            "crossed": [spot for spot in joints["apart"] if share(spot, city_plan.SNAP_M, lambda node: node, True)], "islands": islands,
            # 早先编的工单没有接合清单，重新 compile 才能核对。
            "unchecked": sorted(site.blind if "joints" in order else ours)}


def _hubs(order: dict[str, Any]) -> list[tuple[tuple[float, float], float, _Lines]]:
    """本期立交的中心、范围，以及范围内原有的道路。"""
    hubs = []
    for step in order["steps"]:
        if step["expect"]["kind"] == "interchange":
            body = (step["result"].get("response") or {}).get("body")
            ends = body.get("newNetEnds") if isinstance(body, dict) else None
            at = tuple(step["expect"]["at"])
            hubs.append((at, max((dist(at, _xz(end)) for end in ends or []), default=0.0) + city_plan.SNAP_M,
                         _Lines([tuple(p) for p in line] for line in step.get("under", []))))
    return hubs


def _extra_roads(order: dict[str, Any], site: _Site, baseline: dict[str, Any]) -> list[dict[str, Any]]:
    """施工范围内既不在工单里、施工前也没有的道路。"""
    known, hubs = _road_lines((baseline.get("road_graph") or {}).get("roads") or []), _hubs(order)
    for step in order["steps"]:
        if step["expect"]["kind"] == "net":
            known.add(city_plan._polyline(_path(step)))
    extra = []
    for road in site.seen.values():
        line = city_plan._road_points(road)
        middle = _middle(line)
        if not (road.get("partOfBuilding") or known.gap(middle) < math.inf or any(dist(middle, at) <= reach for at, reach, _ in hubs)):
            extra.append({"road": road["road"], "prefab": road.get("prefab"), "at": [round(middle[0], 1), round(middle[1], 1)]})
    return extra


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="总规施工：编制工单、逐步施工、核对、查看进度")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compile", help="把批准的一期编成工单；revision 加一后对同一期再跑一次即为续办")
    c.add_argument("--plan", required=True)
    c.add_argument("--approval", default=None, help="默认取方案同目录的 <proposal_id>.approval.json")
    c.add_argument("--phase", type=int, required=True)
    c.add_argument("--snapshot", required=True, help="当前 revision 的快照")
    r = sub.add_parser("run", help="施工，限时限量，可续跑")
    r.add_argument("--lock-token", required=True)
    r.add_argument("--baseline", required=True, help="本次开工前保存的基准档名")
    r.add_argument("--max-ops", type=int, default=40, help="最多发出几次正式请求")
    r.add_argument("--max-seconds", type=float, default=90.0)
    r.add_argument("--without-preview", default=None, metavar="依据", help="市长批准免预演的依据")
    r.add_argument("--tia-receipt", default=None, help="高密分区的 TIA 准入回执")
    r.add_argument("--gap-fill-approval", default=None, help="体检有严重问题时，市长对本轮补缺口或治堵的批准（JSON）")
    r.add_argument("--no-batch", action="store_true", help="道路逐段修，不成片修")
    v = sub.add_parser("verify", help="按坐标核对现场，只读")
    v.add_argument("--role", choices=("builder-ops", "snapshot-analyst"), default="builder-ops")
    v.add_argument("--lock-token", default=None, help="builder-ops 必填")
    v.add_argument("--snapshot", default=None, help="施工前的快照，用来找多出来的路")
    s = sub.add_parser("status", help="查看进度，不访问游戏")
    for command in (r, v, s):
        command.add_argument("--wo", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            result = compile_order(args.plan, args.approval, args.phase, load_json(args.snapshot))
        elif args.command == "run":
            result = run(args.wo, args.lock_token, args.baseline, max_ops=args.max_ops, max_seconds=args.max_seconds,
                         without_preview=args.without_preview,
                         tia_receipt=load_json(args.tia_receipt) if args.tia_receipt else None,
                         gap_fill_approval=load_json(args.gap_fill_approval) if args.gap_fill_approval else None,
                         no_batch=args.no_batch)
        elif args.command == "verify":
            result = verify(load_json(args.wo), role=args.role, lock_token=args.lock_token,
                            baseline=load_json(args.snapshot) if args.snapshot else None)
        else:
            result = status(load_json(args.wo))
    except (Halt, bridge_guard.BridgeGuardError) as exc:
        result = {"ok": False, "code": exc.code, "reason": getattr(exc, "reason", str(exc))}
    except (OSError, ValueError) as exc:
        result = {"ok": False, "code": "BAD_INPUT", "reason": str(exc)}
    dump_json(result)
    return 0 if result.get("ok", result.get("complete", True)) else 2


if __name__ == "__main__":
    raise SystemExit(main())
