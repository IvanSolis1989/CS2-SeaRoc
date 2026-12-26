#!/usr/bin/env python3
"""rework_run.py — 拆设施、搬迁、环岛在现场怎么认、怎么放行、怎么核对。由 plan_executor 调用，字段和展开见 plan_rework.py。

守住的几条
  - 编号读档会变，一律按预制件名加坐标现查；查不到或读不出就停，不猜。
  - 拆之前现读：是不是批准点过名的、是不是地图自带的、有没有线路在用、拆了会不会断供。
  - 搬迁先建新的，#ready 验收过才发拆旧的请求，发之前再验一次。先拆后建的，拆之前先预演新址（只容许“已有一座”这一条），
    并在工单 restore 里记一条 swap：新的没建成之前不推进、不放开、不许跳过，进程断了也还在。
  - 环岛的环铺完、接上，才拆环内短段；#ready 核对每条腿都接着环、公交线没断。
"""
from __future__ import annotations

import math
import sys
from collections import Counter
from typing import Any

import plan_rework

NEAR_M = 2.0  # 站牌、树按位置认的容差，工程初值
SPOT_M = 0.5  # 拆之前记下位置以后，只认这么近的；隔这么近还有第二个同名的就认不准，工程初值
LIFE_SECTIONS = "water,electricity,garbage,education,healthcare,safety"
USERS_REACH_M = 700.0  # 站点离建筑中心最远多远：机场占地 1136 m，取一半多一点


def _pe(thing: Any) -> Any:
    """调用方用的那个 plan_executor。它直接当脚本跑时模块名是 __main__，重新导入会得到另一套 Halt；只预演的子类在别的模块，沿父类找。"""
    for cls in type(thing).__mro__:
        if hasattr(module := sys.modules[cls.__module__], "_was_sent"):
            return module
    return _pe(thing.site)


def _step(order: dict[str, Any], op_id: str) -> dict[str, Any]:
    return next(s for s in order["steps"] if s["op_id"] == op_id)


def _at(place: dict[str, Any]) -> tuple[float, float]:
    return float(place["position"]["x"]), float(place["position"]["z"])


# ------------------------------------------------------------------ 认对象

def _same_named(site: Any, what: str, prefab: str, at: Any, kind: str | None = None) -> list[dict[str, Any]]:
    """原处的同名对象，由近到远。自长建筑升级后换了名字，仍是这一栋。"""
    pe = _pe(site)
    if what == "building":
        found = site.buildings_at(at, prefab, pe.DEMOLISH_MATCH_M)
        if not found and plan_rework.looks_grown(prefab):
            return [b for b in _on_spot(site, at) if pe.city_plan.is_growable(b.get("prefab"), b.get("kind"))]
    elif what == "stop":
        found = site.bridge.read("/transit/stops", type=kind, x=at[0], z=at[1], radius=NEAR_M)["stops"]
    else:
        found = site.bridge.read("/city/objects", query=prefab, x=at[0], z=at[1], radius=NEAR_M, limit=500)["objects"]
    same = [item for item in found if str(item.get("prefab")).casefold() == prefab.casefold()]
    return sorted(same, key=lambda item: math.dist(_at(item), at))


def standing(site: Any, what: str, prefab: str, at: Any, kind: str | None = None) -> dict[str, Any] | None:
    """原处还在的那一个；没有返回 None。"""
    return next(iter(_same_named(site, what, prefab, at, kind)), None)


def _on_spot(site: Any, at: Any) -> list[dict[str, Any]]:
    """正好在这个位置上的建筑，不管叫什么。"""
    near = site.bridge.read("/city/buildings/near", x=at[0], z=at[1], radius=NEAR_M, limit=50)["buildings"]
    return [b for b in near if math.dist(_at(b), at) <= _pe(site).DEMOLISH_MATCH_M]


def _memory(site: Any, step: dict[str, Any]) -> dict[str, Any] | None:
    """本工单发过这一条的拆除没有：拆的是哪一个、在哪、哪一帧发的、确认拆掉没有（gone）。没发过返回 None。

    拆的是哪一个记在工单的 removed 里（发送前落盘）；方案改版、步骤对不上时只剩它还在。
    """
    expect, result = step["expect"], step["result"]
    mine = next((r for r in reversed(site.order.get("removed") or []) if r["op"] == step["op_id"] and math.dist(r["at"], expect["at"]) <= NEAR_M
                 and (not expect.get("named") or r["prefab"].casefold() == expect["prefab"].casefold())), None)
    if mine is None and not result.get("gone") and not _pe(site)._was_sent(step):
        return None
    return {**(mine or {}), **{key: result[key] for key in ("gone", "sent_frame", "sent_revision") if key in result}}


def _undone(site: Any, memory: dict[str, Any]) -> bool:
    """发出拆除以后读回过旧档：拆掉的会原样回来，该再拆。"""
    frame, floor = site.clock_floor()
    return memory.get("sent_frame", 0) > frame or bool(floor) and memory.get("sent_revision", 0) < floor


def find(site: Any, step: dict[str, Any]) -> str | None:
    """built 拆掉了，missing 还没拆，deviated 原处是别的东西：别的建筑，或拆掉以后又建的同名设施。"""
    expect = step["expect"]
    if expect["kind"] != "removal":
        return None  # 核对步骤没有建出东西
    memory, building = _memory(site, step), expect["what"] == "building"
    grown, gone = building and not expect.get("named"), bool(memory and memory.get("gone"))
    here = _same_named(site, expect["what"], expect["prefab"], expect["at"], expect.get("type"))
    if not building and memory and "at" in memory:  # 旁边的同名树不是拆的那一棵
        here = [item for item in here if math.dist(_at(item), memory["at"]) <= SPOT_M]
    if here:
        if not gone or _undone(site, memory):
            return "missing"
        return "built" if grown else "deviated"  # 自长建筑没退区会再长出来，不算没拆
    if building and not gone and _on_spot(site, expect["at"]):
        return "deviated"  # 原处是别的建筑：不是方案说的那座，不能当作拆过了
    # 没发过请求又找不到，多半是坐标或名字写错。自长建筑编单时已在快照里核对过，后来自己没了，地空着就行。
    return "built" if memory or grown else "missing"


def net_state(site: Any, step: dict[str, Any], state: str) -> str:
    """拆管道、电线、步道：快照里没有，离线核对不了，同样只有发过请求的才能把“线上没有”当作拆掉了。"""
    expect, result = step["expect"], step["result"]
    if state == "built":
        cp = _pe(site).city_plan
        line = cp._polyline(cp.points_path(expect["path"]))
        sent = result.get("gone") or _pe(site)._was_sent(step) or any(
            str(r["prefab"]).casefold() == expect["from_prefab"].casefold() and cp._nearest(line, tuple(r["at"]))[0] <= cp.BUILT_OFFSET_M
            for r in site.order.get("removed") or [])
        return "built" if sent else "missing"
    return "deviated" if result.get("gone") and not _undone(site, result) else state


def _rebuilt(run: Any, step: dict[str, Any]) -> Exception:
    name = step["expect"].get("prefab") or step["expect"].get("from_prefab")
    return _pe(run).Halt("REMOVAL_REBUILT", {"op": step["op_id"], "prefab": name, "message": (
        f"{step['op_id']} 已经拆掉 {name}，原处又有了同名的，游戏帧号也没有倒退；分不清是重建的还是读回了旧档，没有再拆。"
        "要留着就从方案里去掉这一条；确要再拆，换一个新编号重新报批")})


def check_rebuilt(run: Any) -> None:
    """开工先看：确认拆掉的，原处有没有又冒出同名的。"""
    for step in run.order["steps"]:
        if step["result"].get("gone") and run.site.find(step) == "deviated":
            raise _rebuilt(run, step)


def forget_undone(order: dict[str, Any]) -> None:
    """重编用的快照比发出拆除那一刻还早：读回过旧档，“确认拆掉”不再算数。"""
    frame = order.get("snapshot_frame")
    for note in [*(step["result"] for step in order["steps"]), *(order.get("removed") or [])]:
        if type(frame) is int and note.get("gone") and note.get("sent_frame", 0) > frame:
            del note["gone"]


def _target(run: Any, step: dict[str, Any]) -> dict[str, Any]:
    """这次要拆的那一个。找不到、是重建的、分不清是哪一个，都停。"""
    pe, expect, op = _pe(run), step["expect"], step["op_id"]
    memory = _memory(run.site, step) or {}
    here = _same_named(run.site, expect["what"], expect["prefab"], expect["at"], expect.get("type"))
    base = memory.get("at") or expect["at"]
    if expect["what"] != "building" and "at" in memory:
        here = [item for item in here if math.dist(_at(item), base) <= SPOT_M]
    if not here:
        raise pe.Halt("REMOVAL_TARGET_NOT_FOUND", f"现场 {expect['at']} 没有 {expect['prefab']}，{op} 没有拆；名字和位置照抄现场")
    if memory.get("gone") and not _undone(run.site, memory):
        raise _rebuilt(run, step)
    first = min(here, key=lambda item: math.dist(_at(item), base))
    if expect["what"] != "building" and any(
            item is not first and (math.dist(_at(first), base) > SPOT_M or math.dist(_at(item), _at(first)) <= SPOT_M) for item in here):
        raise pe.Halt("REMOVAL_AMBIGUOUS", {"op": op, "found": [[round(v, 2) for v in _at(item)] for item in here], "message": (
            f"{expect['at']} 附近 {NEAR_M:g} m 内有几个 {expect['prefab']}，认不准是哪一个，没有拆；at 照抄要拆的那一个的位置")})
    return first


def taken_away(site: Any, step: dict[str, Any]) -> bool:
    """这座设施被更晚分期拆掉或搬走了：早先那期不再要求它在。"""
    expect = step["expect"]
    return any(later["expect"]["prefab"].casefold() == expect["prefab"].casefold()
               and math.dist(later["expect"]["at"], expect["at"]) <= _pe(site)._tolerance(expect) for later in site.later_changes(("removal",)))


def waiting(order: dict[str, Any], step: dict[str, Any]) -> str | None:
    """要等同一条里哪一步先做成。"""
    kind, source = step["expect"]["kind"], step["source"]
    if kind == "removal" and step["expect"].get("relocation"):
        needed = [f"{source}#ready"]
    elif kind == "building" and step.get("late"):
        needed = [f"{source}#old"]
    elif kind == "rework_closed":
        needed = [s["op_id"] for s in order["steps"] if s["source"] == source and s is not step]
    elif kind == "ring_ready":
        needed = [s["op_id"] for s in order["steps"] if plan_rework.parent(s["source"]) == source and s is not step]
    elif kind == "relocation_ready" and not step["expect"]["first"]:
        needed = [source]
    else:
        return None
    states = {s["op_id"]: s["state"] for s in order["steps"]}
    return next((op for op in needed if states[op] != "ok"), None)


# ------------------------------------------------------------------ 拆之前

def _note_outages(run: Any, op: str) -> None:
    """动第一处之前记下缺水、缺电、倒灌，拆完核对要和它比。一处都没动过的重读，不用上次停工前的旧数。"""
    pe, order = _pe(run), run.order
    if any(pe._was_sent(s) for s in order["steps"] if s["expect"].get("named") or s["expect"]["kind"] == "roadwork_demolish"
           and s["expect"].get("net") in plan_rework.SUPPLY_NETS):
        return
    now = pe._outages(run.bridge)
    if any(type(value) is not int for value in now.values()):
        raise pe.Halt("REMOVAL_UNREADABLE", {"op": op, "reading": now, "message": f"拆之前读不到缺水、缺电、倒灌的楼数，拆完没法比，{op} 没有拆"})
    order["outages_before"] = now


def before_net(run: Any, step: dict[str, Any], roads: list[dict[str, Any]]) -> None:
    """拆管道、电线、步道之前：现场是道路就不拆；会影响水电的先记基数。"""
    net, op = step["expect"].get("net"), step["op_id"]
    if net not in plan_rework.NET_KINDS:
        return
    if wrong := sorted({str(road.get("prefab")) for road in roads if road.get("flowPercent") is not None}):
        raise _pe(run).Halt("REMOVAL_KIND_MISMATCH", f"{op} 写的是 {net}，现场的 {'、'.join(wrong)} 是道路，没有拆；拆路写进 roadworks，主干路和快速路要市长点名")
    if net in plan_rework.SUPPLY_NETS:
        _note_outages(run, op)


def check_ring(steps: list[dict[str, Any]], records: list[dict[str, Any]], halt: Any) -> None:
    """环岛铺环、拆短段会带倒设施的，拆之前停下：原处多半已被环占住，拆了还不回去。"""
    ring = {step["op_id"] for step in steps if plan_rework.parent(step["source"]) != step["source"]}
    if hit := [{key: r[key] for key in ("op", "prefab", "at")} for r in records if r["op"] in ring and r["kind"] in ("facility", "critical")]:
        raise halt("RING_COLLATERAL", {"facilities": hit, "message": (
            "做环岛会连带拆掉这些设施，没有拆。先用 relocations 搬走或 removals 点名拆掉，或缩小半径、换位置，改方案复批后再做")})


def check_moving(run: Any, records: list[dict[str, Any]]) -> None:
    """有搬迁旧址或后期才点名拆的设施挡着，按现场预演停下。"""
    if not records:
        return
    pe = _pe(run)
    works = {work["id"]: work["phase"] for work in run.plan.get("roadworks") or []
             if work["action"] == "replace" and work.get("net", "road") == "road"}
    moves = []
    for old, phase, moving, name in plan_rework.torn_buildings(run.plan):
        for record in records:
            if record["prefab"].casefold() != old["prefab"].casefold() or math.dist(record["at"], old["at"]) > pe.DEMOLISH_MATCH_M:
                continue
            op = record["op"]
            if moving:
                moves.append({**{k: record[k] for k in ("op", "kind", "prefab", "at")}, "relocation": name, "phase": phase})
            elif record["kind"] in ("facility", "critical") and works:
                source = next((step["source"] for step in run.order["steps"] if step["op_id"] == op), None)
                if source in works and works[source] < phase:
                    raise pe.Halt("DEPENDS_ON_LATER_PHASE", {"op": op, "prefab": record["prefab"], "at": record["at"], "message": (
                        f"第 {works[source]} 期的 {op} 会先拆掉第 {phase} 期才点名拆的 {name}（{record['prefab']}），没有发。"
                        f"把 {op} 排到第 {phase} 期或更晚再复批")})
    if moves:
        first = moves[0]
        raise pe.Halt("RELOCATION_PENDING", {**first, "moves": moves, "message": (
            f"{first['op']} 会连带拆掉 {first['relocation']} 要搬的旧址，新址还没验收、旧的还没拆，没有发。"
            f"等第 {first['phase']} 期的 {first['relocation']} 搬完再做；排在同一期或更早的，改到后面的分期再复批")})


def _read_supply(site: Any, building: dict[str, Any], op: str, *, utility_only: bool = False) -> list[tuple[str, str]]:
    pe = _pe(site)
    sections = "water,electricity,garbage" if utility_only else LIFE_SECTIONS
    status, body = site.bridge.call("GET", "/city/facts", {"lists": True, "limit": 5000, "sections": sections})
    facts = pe.city_facts.sections({pe.city_facts.BLOCK: body}) if status == 200 else {}
    short, missing = plan_rework.shortfalls(facts, building, utility_only=utility_only)
    if missing:
        raise pe.Halt("REMOVAL_UNREADABLE", f"{op} 没有发：缺少{'、'.join(missing)}的完整设施清单、用量或有效能力，不能核实减容后的供给")
    return short


def check_reduction(site: Any, building: dict[str, Any], op: str, *, part: str | None = None) -> None:
    """停用主体或减掉在用加建件时，复用拆除的市政保供规则。"""
    short = _read_supply(site, building, op, utility_only=True)
    if short:
        details = "；".join(why for _, why in short)
        if part:
            raise _pe(site).Halt("REMOVAL_UNREADABLE", f"{op} 没有发：读不到减掉 {part} 后主体剩余的实效能力，"
                                                        f"其余设施也无法证明能独立覆盖当前需求（{details}）")
        raise _pe(site).Halt("REMOVAL_LAST_ONE", f"{op} 没有发：停用后会影响供给（{details}）")


def _supply(run: Any, step: dict[str, Any], building: dict[str, Any]) -> None:
    """拆了会不会让全城断供，并检查车辆段服务的线路。"""
    pe, prefab = _pe(run), step["expect"]["prefab"]
    short = _read_supply(run, building, step["op_id"])
    for word in {word for word in plan_rework.DEPOTS.values() if word in prefab.casefold()}:
        listed = run.bridge.read("/city/buildings", query=word, limit=500)["buildings"]
        others = [b for b in listed if b.get("entity") != building.get("entity")]
        if depot := plan_rework.last_depot(prefab, others, [line.get("type") for line in run.bridge.read("/transit/lines", limit=200)["lines"]]):
            short.append(("车辆段", depot))
    if short:
        raise pe.Halt("REMOVAL_LAST_ONE", f"{step['op_id']} 没有拆：{'；'.join(why for _, why in short)}。先建好替代，走过模拟再拆")


def _users(run: Any, step: dict[str, Any], thing: dict[str, Any]) -> None:
    """还有线路停在这里就不拆。"""
    pe, what = _pe(run), step["expect"]["what"]
    stops = [thing] if what == "stop" else [
        s for s in run.bridge.read("/transit/stops", x=step["expect"]["at"][0], z=step["expect"]["at"][1], radius=USERS_REACH_M, limit=500)["stops"]
        if thing.get("entity") and (s.get("station") or {}).get("index") == thing["entity"]["index"]]
    if names := sorted({str(line.get("name")) for s in stops for line in s.get("lines") or []}):
        raise pe.Halt("REMOVAL_IN_USE", f"线路 {'、'.join(names)} 还停在 {step['expect']['prefab']}，{step['op_id']} 没有拆；"
                                        "先用 removals kind=line 删线，要保留的在 transit 里改用别的站重建")


def check_historical(site: Any, building: dict[str, Any]) -> None:
    """候选桥能读历史锁定时，核对同一个实体；锁定或读不清时禁止拆楼。"""
    if not site.capable("buildingHistorical"):
        return
    pe, path = _pe(site), "/buildings/policies"
    if not (entity := building.get("entity")):
        raise pe.Halt("DEMOLISH_UNREADABLE", {"prefab": building.get("prefab"), "message": "读不出建筑实体，无法核对历史锁定，没有拆"})
    body = site.bridge.read(path, **entity)
    state = body.get("historical") if isinstance(body, dict) else None
    locked = state.get("value") if isinstance(state, dict) else None
    if type(locked) is not bool:
        raise pe.Halt("BRIDGE_READ_FAILED", {"path": path, "entity": entity, "body": body})
    if locked:
        raise pe.Halt("DEMOLISH_PROTECTED", {"entity": entity, "prefab": building.get("prefab"), "message": "建筑已历史锁定，没有拆"})


def preview(run: Any, step: dict[str, Any], params: dict[str, Any]) -> bool:
    """放行才返回。拆除接口不用带 allowDemolish，恒返回 False。"""
    pe, expect, op = _pe(run), step["expect"], step["op_id"]
    cp, prefab, what = pe.city_plan, expect["prefab"], expect["what"]
    thing = _target(run, step)
    record = {"op": op, "prefab": thing.get("prefab") or prefab, "at": [round(v, 2) for v in _at(thing)], "entity": thing.get("entity"), "kind": "other", "removed": True}
    if what != "building" and cp.is_protected(record["prefab"]):
        raise pe.Halt("DEMOLISH_PROTECTED", {**record, "message": "这是受保护的遗迹或地标，没有拆"})
    if what == "building":
        kind = thing.get("kind")
        grown = cp.is_growable(thing.get("prefab"), kind)
        record["kind"] = "growable" if grown else "critical" if pe._is_critical(prefab) else "facility"
        landmark = cp.is_protected(prefab) or kind in cp.GROWABLE_KINDS and kind != "industrial" and not grown
        if prefab.casefold().startswith(cp.PROTECTED_PREFIXES) or landmark and not expect.get("player_built"):
            raise pe.Halt("DEMOLISH_PROTECTED", {**record, "message": "这是地图自带的遗迹，或没写明是自己建的地标，没有拆"})
        if not grown and not expect.get("named"):
            raise pe.Halt("REMOVAL_NOT_NAMED", f"{prefab} 在现场不是自长建筑（种类 {kind}），批准里没有点名，{op} 没有拆")
        if grown:
            check_historical(run.site, thing)
        else:
            _users(run, step, thing)
            if expect.get("relocation"):
                check_ready(run, _step(run.order, f"{expect['relocation']}#ready"))  # 拆旧之前再读一次现场
            if not expect.get("first"):
                _supply(run, step, thing)
            _note_outages(run, op)
    elif what == "stop":
        if not expect.get("named"):
            raise pe.Halt("DEMOLISH_NOT_NAMED", f"{op} 要拆现有站牌，批准文件须点名，没有拆")
        if thing.get("station"):
            raise pe.Halt("REMOVAL_STOP_OWNED", f"{op} 是设施的附属站点，按设施办理审批和拆迁，没有拆")
        _users(run, step, thing)
    path = "/build/preview/demolish"
    status, body = run.dry_call(path, params)
    if status == 400 and "refusing to delete" in str((body or {}).get("error") if isinstance(body, dict) else body):
        raise pe.Halt("BRIDGE_UNSUPPORTED", f"当前桥的拆除接口不收{'站牌' if what == 'stop' else prefab}，{op} 没有做")
    if pe._no_preview(status, body):
        raise pe.Halt("PREVIEW_UNAVAILABLE", f"拆现有设施须先预演看会不会连带别的；当前桥没有 {path}")
    verdict = body.get("verdict") if status == 200 and isinstance(body, dict) else None
    step["result"]["preview"] = {"verdict": verdict}
    if verdict not in ("pass", "needs_approval"):
        raise pe.Halt("PREVIEW_BLOCKED" if verdict == "blocked" else "PREVIEW_FAILED", {"path": path, "status": status, "body": body})
    target = (int(params["index"]), int(params["version"]))
    run.pending = [record]
    for item in pe._demolished(body)[0]:
        if (item.get("index"), item.get("version")) == target:
            continue
        also = {"op": op, "prefab": item.get("prefab"), "entity": {key: item[key] for key in ("index", "version") if key in item}}
        try:
            also["at"] = [round(v, 2) for v in _at(item)]
        except (TypeError, KeyError, ValueError):
            raise pe.Halt("DEMOLISH_UNREADABLE", {"item": item, "message": "读不出会连带拆掉什么，没有拆"}) from None
        if item.get("building") and also["prefab"]:
            run.identify_building(also, item)
        if also.get("kind") != "growable":
            run.pending = []
            raise pe.Halt("REMOVAL_COLLATERAL", {"op": op, "item": also, "message": "会连带拆掉批准里没有的东西，没有拆"})
        run.pending.append({**also, "removed": True})
    run.note_before()
    if expect.get("first"):
        new = _step(run.order, expect["relocation"])["expect"]
        owed = {"op": op, "kind": "swap", "prefab": new["prefab"], "at": new["at"], "old": {"prefab": prefab, "at": expect["at"]}}
        listed = run.order.setdefault("restore", [])
        if owed not in listed:  # 随“已发出”一起落盘
            listed.append(owed)
    return False


def resolve(run: Any, step: dict[str, Any]) -> dict[str, Any]:
    thing = _target(run, step)
    run.targets = {(thing["entity"]["index"], thing["entity"]["version"])}
    return {key: thing["entity"][key] for key in ("index", "version")}


# ------------------------------------------------------------------ 半截的搬迁

def swap_problem(site: Any, order: dict[str, Any], record: dict[str, Any]) -> str | None:
    """先拆后建的那一处：新的在，或旧的还在，都不算半截。改版换了新址的按现在的工单认。"""
    pe, old = _pe(site), record["old"]
    if new := next((s["expect"] for s in order["steps"] if s["op_id"] == record["op"].split("#")[0] and s["expect"]["kind"] == "building"), None):
        record.update(prefab=new["prefab"], at=new["at"])
    if site.buildings_at(record["at"], record["prefab"], pe.BUILDING_TOLERANCE_M) or site.buildings_at(old["at"], old["prefab"], pe.DEMOLISH_MATCH_M):
        return None
    return f"旧址 {old['at']} 已拆，新址还没建成"


def note_done(order: dict[str, Any], step: dict[str, Any]) -> None:
    """确认拆掉了：重编、改版以后也要认得。"""
    expect, result = step["expect"], step["result"]
    if expect["kind"] != "removal" and not (expect["kind"] == "roadwork_demolish" and expect.get("net") in plan_rework.NET_KINDS):
        return
    result["gone"] = True
    for record in order.get("removed") or []:
        if record["op"] == step["op_id"]:
            record.update(gone=True, **{key: result[key] for key in ("sent_frame", "sent_revision") if key in result})
    for record in order.get("restore") or []:
        if record.get("kind") == "swap" and record["op"] == step["op_id"]:
            record["torn"] = True


def _gone_before(run: Any, old: dict[str, Any]) -> bool:
    """旧的是本工单早先拆掉的，不是本来就没有。"""
    return _memory(run.site, old) is not None and run.site.find(old) == "built"


def half_open(order: dict[str, Any]) -> list[str]:
    """工单里旧的已经发出拆除、新的还没记成建成的搬迁。只看工单，不访问游戏。"""
    out = []
    for record in order.get("restore") or []:
        if record.get("kind") != "swap" or record.get("ok"):
            continue
        source = record["op"].split("#")[0]
        steps = {s["op_id"]: s for s in order["steps"]}
        old, new = steps.get(record["op"]), steps.get(source)
        torn = record.get("torn") or old is None or old["state"] != "pending" or old.get("was_sent")
        if torn and (new is None or new["state"] != "ok"):
            out.append(source)
    return out


def open_note(order: dict[str, Any]) -> dict[str, Any]:
    """回执、状态和核对都带上这一条。"""
    if not (names := half_open(order)):
        return {}
    return {"relocation_open": {"ids": names, "message": "旧的已拆（或正在拆）、新的还没建成。保持暂停，处理掉停工原因后再跑一次接着建；"
                                                         "建不成就用 rollback_slots.py 回到开工前的基准档"}}


# ------------------------------------------------------------------ 验收与核对

def _not_working(run: Any, source: str) -> list[str]:
    """新址建成没有、接上路水电没有、出不出力。空表示能用。"""
    pe, new = _pe(run), _step(run.order, source)
    if run.site.find(new) != "built":
        return ["新址现场没有建成"]
    seen = pe._functions(run.site, run.order, {source})
    return [why for item in seen["not_working"] for why in item["reasons"]] + [item["reason"] for item in seen["function_unjudged"]]


def _pair(run: Any, gate: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    old, new = gate["expect"]["old"], _step(run.order, gate["source"])
    here = standing(run.site, "building", old["prefab"], old["at"])
    there = None if gate["expect"]["first"] else min(
        run.site.buildings_at(new["result"].get("placed_at") or new["expect"]["at"], new["expect"]["prefab"], _pe(run)._tolerance(new["expect"])),
        key=lambda b: math.dist(_at(b), new["result"].get("placed_at") or new["expect"]["at"]), default=None)
    return here, there


def _carried(run: Any, gate: dict[str, Any]) -> dict[str, Any]:
    """旧址带着什么、哪些没带过去。加建件缺了又没写进 leave 就停；服务区照搬；开关只列出来。"""
    pe, leave = _pe(run), gate["expect"]["leave"]
    here, there = _pair(run, gate)
    if here is None:
        raise pe.Halt("REMOVAL_TARGET_NOT_FOUND", f"现场 {gate['expect']['old']['at']} 没有 {gate['expect']['old']['prefab']}，{gate['source']} 没有动")

    def read(path: str, building: dict[str, Any], needed: bool = True) -> dict[str, Any] | None:
        """桥没有这条路由才返回 None，只列出来；别的读取失败就停：旧楼拆掉以后再也读不到。"""
        try:
            status, body = run.bridge.call("GET", path, dict(building["entity"]))
        except pe.bridge_guard.BridgeTransportError as exc:
            raise pe.Halt("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
        if status == 200 and isinstance(body, dict):
            return body
        if needed and not pe._no_preview(status, body):
            raise pe.Halt("RELOCATION_UNREADABLE", {"path": path, "status": status, "body": body, "message": (
                f"读不到旧址带着什么，{gate['source']} 没有拆旧的；桥恢复后再运行")})
        return None

    upgrades = [read("/buildings/upgrades", b, "*" not in leave) if b else {"installed": []} for b in (here, there)]
    out: dict[str, Any] = {"not_carried": []}
    if None in upgrades:
        if "*" not in leave:
            raise pe.Halt("RELOCATION_UNREADABLE", f"当前桥读不到加建件，{gate['source']} 没有拆旧的；到游戏里看过、确认都不要，在 leave 里写 \"*\"")
        out["not_carried"].append("加建件没有读到（leave 写了 *）")
    else:
        have, now = (Counter(u["prefab"] for u in body.get("installed") or [] if u.get("removable") is not False) for body in upgrades)
        lost = have - now
        if "*" not in leave and (bare := sorted((lost - Counter({name: lost[name] for name in leave})).elements())):
            raise pe.Halt("RELOCATION_NOT_CARRIED", {"op": gate["op_id"], "upgrades": bare, "message": (
                f"旧址上的加建件 {'、'.join(bare)} 新址没有，旧的没有拆。先在新址装上，或在 leave 里写明不要（以后重装的也写）")})
        out["not_carried"] += [f"加建件 {name}" for name in sorted(lost.elements())]
    served = read("/buildings/service-districts", here)
    out["districts"] = [f"{d['entity']['index']}:{d['entity']['version']}" for d in (served or {}).get("districts") or []]
    if served is None:
        out["not_carried"].append("服务哪些行政区没有读到，拆后在新址核对")
    options = read("/buildings/policies", here)
    out["not_carried"] += [f"开关 {o['option']}" for o in (options or {}).get("options") or [] if o.get("active")]
    if options is None:
        out["not_carried"].append("停用、停车收费等开关没有读到")
    if there is not None:
        _serve(run, there, out["districts"])
    return out


def _serve(run: Any, building: dict[str, Any], districts: list[str]) -> None:
    """新址照旧址的服务区设；已经一样的不发。"""
    if not districts:
        return
    pe, entity = _pe(run), dict(building["entity"])

    def now() -> set[str]:
        body = run.bridge.read("/buildings/service-districts", **entity)
        return {f"{d['entity']['index']}:{d['entity']['version']}" for d in body.get("districts") or []}
    if now() == set(districts):
        return
    try:
        status, body = run.bridge.call("POST", "/buildings/service-districts/set", {**entity, "districts": ",".join(districts)})
    except pe.bridge_guard.BridgeTransportError as exc:
        status, body = 0, str(exc)
    run.sent += 1
    if now() != set(districts):
        raise pe.Halt("RELOCATION_NOT_CARRIED", {"districts": districts, "response": {"status": status, "body": body},
                                                 "message": "服务区没有设到新址上，旧的没有拆"})


def check_ready(run: Any, gate: dict[str, Any]) -> dict[str, Any]:
    """能不能拆旧的。不能就停，旧的原样留着。"""
    pe, source = _pe(run), gate["source"]
    if gate["expect"]["first"]:
        new = _step(run.order, source)
        run.ask_mayor(new)
        run.allow(new)
        path = pe._preview_path(new)
        status, body = run.dry_call(path, new["params"])
        if pe._no_preview(status, body) or status != 200 or not isinstance(body, dict):
            raise pe.Halt("RELOCATION_NEW_BLOCKED", {"path": path, "status": status, "body": body, "message": "拆旧之前没法预演新址，旧的没有拆"})
        errors = [e.get("type") if isinstance(e, dict) else str(e) for e in body.get("errors") or []]
        if body.get("verdict") not in ("pass", "needs_approval", "blocked") or set(errors) - {plan_rework.ALREADY_THERE} \
                or (body.get("errorCount") or 0) > len(errors) or body.get("verdict") == "blocked" and not errors:
            raise pe.Halt("RELOCATION_NEW_BLOCKED", {"path": path, "errors": errors, "body": body,
                                                     "message": "新址除了“已有一座”以外还有别的问题，旧的没有拆；改新址后复批"})
    elif why := _not_working(run, source):
        raise pe.Halt("RELOCATION_NOT_READY", {"op": gate["op_id"], "reasons": why, "message": (
            f"{source} 的新址还没验收通过，旧的没有拆。接上路、水、电，走过模拟后再运行")})
    return _carried(run, gate)


def gate(run: Any, step: dict[str, Any]) -> None:
    """只看现场的步骤：过了记完成，不过就停。"""
    pe, expect, order = _pe(run), step["expect"], run.order
    if blocked := waiting(order, step):
        return run.set_back(step, "DEPENDENCY_PENDING", f"{blocked} 还没做成")
    if expect["kind"] == "relocation_ready":
        old = _step(order, f"{step['source']}#old")
        if _gone_before(run, old):  # 重编以后：旧的早已拆掉
            return run.done(step)
        step["result"]["carry"] = check_ready(run, step)
        return run.done(step)
    if expect["kind"] == "ring_ready":
        loose = []
        for end in expect["ends"]:
            node, legs = run.site.junction(end)
            if node is None or node.get("roadsConnected", len(legs)) < 3:
                loose.append(end)
        if loose:
            raise pe.Halt("RING_INCOMPLETE", {"op": step["op_id"], "ends": loose,
                                              "message": "这几条腿没有接在环上，保持暂停；人工接通后再续办"})
        pe._require_restored(run.site, order)
        step["result"]["watch"] = "游戏不保证环内优先：恢复运行后观察 1 个游戏日，环上排队就改灯控或改回"
        return run.done(step)
    _closed(run, step)


def _closed(run: Any, step: dict[str, Any]) -> None:
    """拆完走过模拟：没有断水、断电、断路、断线，搬迁的新址照常能用。"""
    pe, order, expect = _pe(run), run.order, step["expect"]
    pe._require_restored(run.site, order)
    now, before = pe._outages(run.bridge), order.get("outages_before") or {}
    if any(type(value) is not int for value in now.values()):
        raise pe.Halt("REMOVAL_UNVERIFIED", {"reading": now, "message": "拆完以后读不到缺水、缺电、倒灌，按没核实处理，保持暂停"})
    if unknown := {key: value for key, value in now.items() if value and type(before.get(key)) is not int}:
        raise pe.Halt("REMOVAL_UNVERIFIED", {"op": step["op_id"], "reading": unknown, "message": (
            "工单里没有拆之前的缺水、缺电、倒灌数，分不清现在这些是不是拆出来的，按没核实处理，保持暂停。处理到读数为 0 再续办，或回到基准档")})
    if worse := {key: [before.get(key), value] for key, value in now.items() if value > before.get(key, 0)}:
        raise pe.Halt("REMOVAL_BROKE", {"op": step["op_id"], "worse": worse, "message": (
            "拆完以后缺水、缺电或倒灌的楼变多了，保持暂停。先接回管线或补设施，救不回来就回到基准档")})
    if source := expect.get("relocation"):
        if why := _not_working(run, source):
            raise pe.Halt("RELOCATION_BROKE", {"op": step["op_id"], "reasons": why, "message": "旧的已拆，新址却不能正常用，保持暂停"})
        ready, old = _step(order, f"{source}#ready"), _step(order, f"{source}#old")
        carry = ready["result"].get("carry") or {}
        if ready["expect"]["first"]:
            new = _step(order, source)
            there = run.site.buildings_at(new["result"].get("placed_at") or new["expect"]["at"], new["expect"]["prefab"], pe._tolerance(new["expect"]))
            _serve(run, there[0], carry.get("districts") or [])
            if "sent_frame" in old["result"]:
                step["result"]["gap_hours"] = round((run.clock - old["result"]["sent_frame"]) / pe.FRAMES_PER_HOUR, 1)
        step["result"]["not_carried"] = carry.get("not_carried") or []
    step["result"]["outages"] = now
    run.done(step)


def summary(order: dict[str, Any]) -> list[dict[str, Any]]:
    """回执里每处搬迁一条：做到哪、中间停用多久、什么没带过去。"""
    steps, out = {s["op_id"]: s for s in order["steps"]}, []
    for step in order["steps"]:
        if step["expect"]["kind"] != "relocation_ready":
            continue
        source, closed = step["source"], steps[f"{step['source']}#closed"]
        old, new = steps[f"{source}#old"]["state"] == "ok", steps[source]["state"] == "ok"
        text = ("新址能用，旧址已拆" if closed["state"] == "ok" else "旧址已拆，新址已建，还没核对完" if old and new else
                "旧址已拆，新址还没建成" if old else "新址已建，旧址还在" if new else "还没动")
        row = {"id": source, "text": text}
        if step["expect"]["first"]:
            hours = closed["result"].get("gap_hours")
            row["gap_hours"] = hours
            row["text"] += f"；中间停用不超过 {hours:g} 游戏小时" if hours is not None else "；先拆后建，中间会停用"
        if lost := closed["result"].get("not_carried") or (step["result"].get("carry") or {}).get("not_carried"):
            row["not_carried"] = lost
        out.append(row)
    return out
