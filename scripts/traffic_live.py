"""Prepare Traffic/TLE work offline: find junctions by position, suggest a recipe, then draft work orders.

Entity numbers change with every load. The recipe therefore names junctions, lanes and exits by coordinates and
this script looks up today's numbers in saved native readings. It never contacts the game.
"""
from __future__ import annotations

import argparse
import json
from math import atan2, degrees, dist
from pathlib import Path
from typing import Any

import city_plan
import plan_parts
import traffic_control_draft
import traffic_execute as traffic
from _common import dump_json, identity_of, load_json

HERE = Path(__file__).resolve().parents[1]
RECIPE = HERE / "docs" / "examples" / "traffic-direct-write.json"
TOLERANCE_M = 0.25  # 只容读数误差，不把相邻路口或相邻车道认成同一个
AT_M = 8.0  # --at 给的坐标落在路口一格内就行，配方记路口自己的坐标
CAR_USES = ("general", "tram_shared")  # 社会车辆能进的出口车道
GOALS = {"protected_left": "保护左转", "exclusive_pedestrian": "独立行人", "yield": "进口让行", "stop": "进口停车",
         "right_only": "车道只留右转", "left_only": "车道只留左转", "protected_left_off": "关闭保护左转",
         "pedestrian_off": "关闭独立行人", "priority_default": "进口让行停车恢复默认", "drop_turn": "去掉一个转向"}
# 只动红绿灯的改回目标：阶段、步骤名、桥的操作、读数里的字段、开着时的值
SIGNAL_OFF = {"protected_left_off": ("protected_off", "SIG-PROT-OFF", "protectedTurn", "pattern", "ProtectedTurns"),
              "pedestrian_off": ("pedestrian_off", "SIG-PED-OFF", "exclusivePedestrian", "pedestrianMode", "Exclusive")}
SIGNAL_GOALS = ("protected_left", "exclusive_pedestrian", *SIGNAL_OFF)
TURN_NAMES = {"left": "左转", "straight": "直行", "right": "右转", "uturn": "掉头"}
PRIORITY_NAMES = {"yield": "让行", "stop": "停车", "default": "默认（不让行不停车）", "right_of_way": "优先通行"}
STAGE_NAMES = {"lanes": "车道：左转专用，右转只进最外侧出口车道", "initialize": "信号路口初始化为许可左转",
               "pedestrian": "信号路口独立行人相位", "protected": "信号路口保护左转",
               "protected_off": "信号路口关闭保护左转", "pedestrian_off": "信号路口关闭独立行人",
               "priority": "进口让行、停车或恢复默认", "turn": "车道只留一个转向", "drop_turn": "车道去掉指定转向"}
# 报批清单里给市长看的话：信号阶段的说明和代价，以及某项已经到位时的叫法
SIGNAL_TEXT = {"initialize": "先让这个灯口由模组接管，左转让行通过",
               "pedestrian": "行人单独一段绿灯，车全停，周期会变长",
               "protected": "左转单独放行：左转有自己的绿灯，和它冲突的车流这时停着",
               "protected_off": "取消左转单独放行，左转回到让行通过",
               "pedestrian_off": "取消行人单独绿灯，行人回到和车辆一起过街"}
DONE_NAMES = {"lanes": "车道", "pedestrian": "行人单独一段绿灯", "protected": "左转单独放行"}
WRONG_BRIDGE = "现在装的桥不能写交通设置，要换成主城交通桥并重启游戏"


class LiveError(ValueError):
    pass


def need(condition: Any, reason: str) -> None:
    if not condition:
        raise LiveError(reason)


def only(rows: list[Any], reason: str) -> Any:
    need(len(rows) == 1, f"{reason}（找到 {len(rows)} 个）")
    return rows[0]


def near(point: Any, target: list[float]) -> bool:
    return dist(tuple(map(float, point)), tuple(target)) <= TOLERANCE_M


def locate(recipe: dict[str, Any], graph: dict[str, Any]) -> dict[str, str]:
    """Today's node number of each recipe junction, by position and number of road arms."""
    found = {}
    for name, spot in recipe["junctions"].items():
        rows = [row for row in graph["junctions"]
                if near((row["position"]["x"], row["position"]["z"]), spot["position"]) and row["roadsConnected"] == spot["arms"]]
        found[name] = traffic._entity_key(only(rows, f"坐标 {spot['position']} 处没有唯一的 {spot['arms']} 岔路口 {name}")["node"])
    return found


def _lane_change(case: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    rows = [row for row in data["connections"] if row["forbidden"] is False]
    starting = [row for row in rows if near(row["path"][0], case["from"])]
    source = only(sorted({(row["from"]["edge"], row["from"]["lane"]) for row in starting}), f"{case['id']} 的来源车道认不出")
    exits = [row for row in rows if (row["from"]["edge"], row["from"]["lane"]) == source]
    if case["action"] == "priority":
        return {"kind": "priority", "edge": source[0], "lane": source[1], "priority": case["priority"]}
    if case["action"] == "remove":
        row = only([row for row in exits if near(row["path"][-1], case["to"]) and row["turn"] == case["turn"]],
                   f"{case['id']} 要去掉的去向认不出")
        if case.get("neighbour_keeps_turn"):
            need(any(other["from"]["edge"] == source[0] and other["from"]["lane"] != source[1] and other["turn"] == case["turn"]
                     for other in rows), f"{case['id']}：同一进口没有别的车道保留 {case['turn']}")
        return {"kind": "connection", "fromEdge": source[0], "fromLane": source[1],
                "toEdge": row["to"]["edge"], "toLane": row["to"]["lane"], "enabled": False}
    need(case["action"] == "keep_only", f"{case['id']} 的动作不认识")
    kept = [only([row for row in exits if near(row["path"][-1], want["to"]) and row["turn"] == want["turn"]],
                 f"{case['id']} 要保留的去向认不出") for want in case["keep"]]
    return {"kind": "rows", "edge": source[0], "lane": source[1], "targets": [
        {**row["to"], "methods": row["pathMethodMask"], "unsafe": row["unsafeConnection"]} for row in kept]}


def junction_at(graph: dict[str, Any], point: list[float]) -> tuple[str, dict[str, Any]]:
    """The single junction at a coordinate, and the name its readings are saved under."""
    rows = [row for row in graph["junctions"] if dist((row["position"]["x"], row["position"]["z"]), point) <= AT_M]
    row = only(rows, f"坐标 {point} 周围 {AT_M:.0f} 米内没有唯一路口")
    return f"j{round(row['position']['x'])}_{round(row['position']['z'])}", row


def _point(words: list[str], what: str) -> list[float]:
    parts = ",".join(words).split(",")
    need(len(parts) == 2, f"{what} 要写成 x,z")
    return [float(part) for part in parts]


def _bearing(centre: list[float], point: list[float]) -> float:
    return degrees(atan2(point[0] - centre[0], point[1] - centre[1])) % 360  # 0 是北（+z），90 是东（+x）


def _arms(data: dict[str, Any]) -> dict[str, tuple[str, float]]:
    """Each road arm of a lanes reading: its compass letter (numbered when two share one) and bearing."""
    rows = sorted(data.get("approaches") or [], key=lambda row: row["bearing"])
    need(rows, "车道读数里没有各进口的方位")
    letters = ["NESW"[round(row["bearing"] / 90) % 4] for row in rows]
    return {row["edge"]: (letter if letters.count(letter) == 1 else f"{letter}{letters[:number + 1].count(letter)}",
                          row["bearing"]) for number, (row, letter) in enumerate(zip(rows, letters))}


def _approach(data: dict[str, Any], words: list[str], centre: list[float]) -> tuple[str, str]:
    arms = _arms(data)
    if len(words) == 1 and words[0].upper()[:1] in "NESW" and "," not in words[0]:
        rows = [(edge, name) for edge, (name, _) in arms.items() if name == words[0].upper()]
        return only(rows, f"进口 {words[0]} 认不出，可用的有 {'、'.join(name for name, _ in arms.values())}，或给进口坐标")
    heading = _bearing(centre, _point(words, "--approach"))
    rows = [(edge, name) for edge, (name, bearing) in arms.items() if abs((bearing - heading + 180) % 360 - 180) < 45]
    return only(rows, "进口坐标对不上唯一的进口")


def _road_lanes(data: dict[str, Any], edge: str) -> list[dict[str, Any]]:
    """Incoming car lanes of one arm that lead somewhere, left to right in the travel direction."""
    rows = [row for row in data["lanes"] if row["edge"] == edge and row["incoming"] and not row["outgoing"]
            and row["pathMethodMask"] & traffic.ROAD_PATH and _exits(data, row)]
    need(all(type(row.get("lateralOrderIncoming")) is int for row in rows), "读数没有车道左右次序，认不出最左最右车道")
    return sorted(rows, key=lambda row: row["lateralOrderIncoming"])


def _exits(data: dict[str, Any], lane: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in data["connections"] if row["forbidden"] is False
            and (row["from"]["edge"], row["from"]["lane"]) == (lane["edge"], lane["lane"])]


def _turns(rows: list[dict[str, Any]]) -> set[str]:
    return {row["turn"] for row in rows}


def _end(row: dict[str, Any]) -> tuple[str, int]:
    return row["to"]["edge"], row["to"]["lane"]


def _social_ends(data: dict[str, Any]) -> set[tuple[str, int]]:
    """Exit lanes ordinary traffic may enter. A bus-only exit does not count as keeping a turn."""
    return {(row["edge"], row["lane"]) for row in data["lanes"] if row["outgoing"] and row["use"] in CAR_USES}


def _social_turns(rows: list[dict[str, Any]], ends: set[tuple[str, int]]) -> set[str]:
    return {row["turn"] for row in rows if _end(row) in ends}


def _social_lanes(lanes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in lanes if row["use"] in CAR_USES]


def _outer_end(data: dict[str, Any], road: str) -> tuple[str, int]:
    used = {row["to"]["lane"] for row in data["connections"] if row["forbidden"] is False and row["to"]["edge"] == road}
    targets = [row for row in data["lanes"] if row["edge"] == road and row["outgoing"]
               and row["use"] in CAR_USES and row["lane"] in used]  # 路口没有任何去向到达的车道不算
    need(targets and all(type(row.get("lateralOrderOutgoing")) is int for row in targets),
         "读数没有出口车道次序，认不出最外侧出口车道")
    return road, max(targets, key=lambda row: row["lateralOrderOutgoing"])["lane"]


def _keep(case_id: str, junction: str, rows: list[dict[str, Any]], kept: list[dict[str, Any]],
          elsewhere: set[str]) -> dict[str, Any] | None:
    """A recipe case that leaves one lane exactly the observed exits in `kept`."""
    removed = [row for row in rows if row not in kept]
    if not removed:
        return None
    need(kept, f"{case_id}：这条车道会一个去向都不剩")
    case = {"id": case_id, "kind": "lanes", "junction": junction, "from": rows[0]["path"][0]}
    if len(removed) == 1 and not removed[0]["unsafeConnection"]:  # 桥不许单删标记为不安全的连接
        case.update(action="remove", to=removed[0]["path"][-1], turn=removed[0]["turn"])
        return {**case, "neighbour_keeps_turn": True} if removed[0]["turn"] in elsewhere else case
    return {**case, "action": "keep_only", "keep": [{"to": row["path"][-1], "turn": row["turn"]} for row in kept]}


def _left_and_kerb(junction: str, data: dict[str, Any], warnings: list[str]) -> list[dict[str, Any]]:
    """One stage for both turns: dedicated left lanes, then right turns only into the outermost exit lane.

    One case per source lane. Only what ordinary traffic can use counts: a bus lane or a bus-only exit never
    takes over a turn that a car lane gives up.
    """
    left, kerb, reasons, lefts, ends = [], [], [], False, _social_ends(data)
    for edge, (name, _) in _arms(data).items():
        every = _road_lanes(data, edge)
        lanes = _social_lanes(every)
        if not lanes:
            continue
        exits = [_exits(data, row) for row in lanes]
        turns = [_social_turns(rows, ends) for rows in exits]
        kept, dedicated = list(exits), False
        if any("left" in group for group in turns):
            lefts = True
            others = set().union(*turns[1:])
            if lanes[0] is not every[0]:
                warnings.append(f"{name} 进口最左是公交专用或限行车道，左转按社会车道里最靠左的一条办")
            if "left" not in turns[0]:
                reasons.append(f"{name} 进口：左转不在最左车道")
            elif "straight" in turns[0] and "straight" not in others:
                reasons.append(f"{name} 进口：没有别的车道保留直行，做不了左转专用车道")
            else:
                kept[0] = [row for row in exits[0] if row["turn"] not in {"straight", "right"} & others]
                dedicated = len(kept[0]) < len(exits[0])
                if "right" in turns[0] and "right" not in others:
                    warnings.append(f"{name} 进口最左车道还要右转，没有别的车道接手，保留右转")
                if any({"left", "straight"} <= _turns(_exits(data, row)) for row in every if row is not lanes[0]):
                    warnings.append(f"{name} 进口还有左转直行共用的车道，方案没改它，保护左转可能判不过")
        rights = [number for number, group in enumerate(turns) if "right" in group]
        if rights and lanes[-1] is not every[-1]:
            warnings.append(f"{name} 进口最右是公交专用或限行车道，右转按社会车道里最靠右的一条办")
        for number in reversed(rights):  # 最靠右的一条先定，内侧的右转车道跟着收
            rows = kept[number]  # 单车道进口接着左转那步往下收
            if "right" not in _turns(rows):
                continue
            outer = {_outer_end(data, road) for road in sorted({row["to"]["edge"] for row in rows if row["turn"] == "right"})}
            into = [row for row in rows if row["turn"] != "right" or _end(row) in outer]
            if number == rights[-1]:
                if outer - {_end(row) for row in into if row["turn"] == "right"}:
                    reasons.append(f"{name} 进口：最靠右的右转车道不通最外侧出口车道，读数里没有的去向添不上")
                kept[number] = into
            elif _social_turns(rows, ends) & {"left", "straight"}:
                kept[number] = [row for row in rows if row["turn"] != "right"]
                warnings.append(f"{name} 进口左起第 {every.index(lanes[number]) + 1} 条车道去掉右转，右转只走最靠右的那条")
            elif "right" in _turns(into):
                kept[number] = into
                warnings.append(f"{name} 进口有两条车道右转进同一条出口车道，会在出口汇合")
            else:
                reasons.append(f"{name} 进口：内侧右转车道只能右转，又没有通最外侧出口车道的去向，收不了")

        def served(groups):
            return {(row["turn"], row["to"]["edge"]) for rows in groups for row in rows if _end(row) in ends}

        for turn, _ in sorted(served(exits) - served(kept)):
            reasons.append(f"{name} 进口：改完社会车辆会丢掉一条路的{TURN_NAMES.get(turn, turn)}")
        for number, rows in enumerate(exits):
            if len(kept[number]) == len(rows):
                continue
            first = number == 0 and dedicated
            case_id = f"LEFT-{name}" if first else f"KERB-{name}" + ("" if number == rights[-1] else f"-{number + 1}")
            elsewhere = set().union(*(_social_turns(group, ends) for other, group in enumerate(kept) if other != number))
            case = _keep(case_id, junction, rows, kept[number], elsewhere)
            (left if first else kerb).append(case)
    need(lefts, "这个路口没有左转车流")
    need(not reasons, "保护左转做不成（只要独立行人用 --goal exclusive_pedestrian）：" + "；".join(dict.fromkeys(reasons)))
    return left + kerb  # 先左后右：右转车道收窄时，直行已经由别的车道接手


def _signal_stages(junction: str, observation: dict[str, Any], data: dict[str, Any], protected: bool,
                   pedestrian: bool) -> dict[str, list[dict[str, Any]]]:
    node, signals = observation["node"], observation["data"]
    need(signals.get("coordination") is None, "这个路口已在信号编组里，TLE 的相位设置做不了")
    stages: dict[str, list[dict[str, Any]]] = {}

    def add(stage, case_id, control):
        stages[stage] = [{"id": case_id, "kind": "signals", "junction": junction, "changes": control}]

    config = signals.get("phaseConfiguration")
    bootstrap = signals.get("configuration") is None and config is None
    if bootstrap:
        control = {"operation": traffic.TLE_BOOTSTRAP}
        offer = signals.get("bootstrapProposal")
        need(isinstance(offer, dict) and traffic.valid_signal_test_difference(offer, node, control),
             f"TLE 还没有这个路口的配置，读数也没有可用的初始化提案：{signals.get('bootstrapRefusal')}")
        config = offer["proposed"]
        add("initialize", "SIG-INIT", control)
    need(isinstance(config, dict), "读数里没有现在的相位配置")
    if pedestrian:
        need(data.get("crosswalks") or not data.get("crosswalkInventoryComplete"), "这个路口没有人行横道")
    for stage, case_id, operation, asked, done in (
            ("pedestrian", "SIG-PED", "exclusivePedestrian", pedestrian, config["pedestrianMode"] == "Exclusive"),
            ("protected", "SIG-PROT", "protectedTurn", protected, config["pattern"] == "ProtectedTurns")):
        if not asked:
            continue
        if done:
            stages[stage] = []  # 报批清单要写明已经到位，配方里不留这一阶段
            continue
        control = {"operation": operation, "enabled": True}
        # 还没初始化的路口要等写完、重新读数后才有这两项的提案
        need(bootstrap or traffic.signal_test_proposal(observation, node, control) is not None,
             f"读数没有给出{STAGE_NAMES[stage]}的提案")
        add(stage, case_id, control)
    return stages


def _signal_off(junction: str, observation: dict[str, Any], goal: str) -> dict[str, list[dict[str, Any]]]:
    """Turn one TLE phase option back off. Nothing to do when the reading says it is not on."""
    stage, case_id, operation, field, active = SIGNAL_OFF[goal]
    signals = observation["data"]
    need(signals.get("coordination") is None, "这个路口已在信号编组里，TLE 的相位设置做不了")
    config = signals.get("phaseConfiguration")
    if not isinstance(config, dict) or config.get(field) != active:
        return {}
    control = {"operation": operation, "enabled": False}
    need(traffic.signal_test_proposal(observation, observation["node"], control) is not None,
         f"读数没有给出{STAGE_NAMES[stage]}的提案")
    return {stage: [{"id": case_id, "kind": "signals", "junction": junction, "changes": control}]}


def _drop_turn(junction: str, data: dict[str, Any], edge: str, side: str, turn: str, lane: int | None,
               warnings: list[str]) -> list[dict[str, Any]]:
    """Take one turn away from one lane, or from every lane of the approach that has it."""
    every = _road_lanes(data, edge)
    need(every, f"{side} 进口没有驶入车道")
    need(lane is None or 1 <= lane <= len(every), f"{side} 进口只有 {len(every)} 条车道，--lane 从左起第 1 条数")
    exits = [_exits(data, row) for row in every]
    name = TURN_NAMES[turn]
    hit = [number for number in (range(len(every)) if lane is None else [lane - 1]) if turn in _turns(exits[number])]
    need(hit, f"已经是这样，不用改：{side} 进口{'' if lane is None else f'左起第 {lane} 条车道'}没有{name}")
    kept = [[row for row in rows if row["turn"] != turn] if number in hit else rows for number, rows in enumerate(exits)]
    ends = _social_ends(data)
    for number in hit:
        social = every[number]["use"] in CAR_USES  # 社会车道只剩公交专用出口，普通车一样没路走
        need(any(not social or _end(row) in ends for row in kept[number]),
             f"{side} 进口左起第 {number + 1} 条车道去掉{name}后没有任何去向，办不了")
        if not social:
            warnings.append(f"{side} 进口左起第 {number + 1} 条是公交专用或限行车道，它的{name}也一起去掉")

    def served(groups):
        return {(row["turn"], row["to"]["edge"]) for lane_row, rows in zip(every, groups)
                if lane_row["use"] in CAR_USES for row in rows if _end(row) in ends}

    if served(exits) - served(kept):
        still = any(found == turn for found, _ in served(kept))
        warnings.append(f"改完这个进口的{name}到不了其中一条路" if still else f"改完这个进口不能再{name}")
    return [_keep(f"DROP-{turn.upper()}-{side}-{number + 1}", junction, exits[number], kept[number],
                  set().union(*(_social_turns(rows, ends) for other, rows in enumerate(kept) if other != number)))
            for number in hit]


def _draftable(cases: list[dict[str, Any]], data: dict[str, Any],
               done: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Run each lane case through the checks `draft` will apply; what is already in place goes to `done`."""
    wanted = []
    for case in cases:
        change = _lane_change(case, data)
        need(traffic.isolated_change("lanes", change) and traffic.lane_test_proposal(data, change) is not None,
             f"{case['id']}：保留的去向里没有可用的安全汽车去向")
        state = traffic._lane(data, change)
        need(state is not None, f"{case['id']}：车道读数不完整")
        if state != "built":
            wanted.append(case)
        elif done is not None:
            done.append(case)
    return wanted


def _lane_place(data: dict[str, Any], change: dict[str, Any]) -> str:
    edge, lane = traffic.lane_source(change)
    order = [row["lane"] for row in _road_lanes(data, edge)]
    return f"{_arms(data)[edge][0]} 进口左起第 {order.index(lane) + 1} 条车道（共 {len(order)} 条）"


def _outer_only(data: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    try:
        return all(_end(row) == _outer_end(data, row["to"]["edge"]) for row in rows)
    except LiveError:  # 读数认不出最外侧就不这么写
        return False


def _ways(data: dict[str, Any], rows: list[dict[str, Any]], gone: list[dict[str, Any]]) -> str:
    """One lane's change in plain words: each turn with the number of exit lanes it reaches."""
    kept, dropped = [], []
    stay = [row for row in rows if row not in gone]
    for turn, name in TURN_NAMES.items():
        left = [row for row in stay if row["turn"] == turn]
        if left:
            outer = "只进最外侧出口车道，" if turn == "right" and _outer_only(data, left) else ""
            kept.append(f"{name}（{outer}通 {len(left)} 条出口车道）")
        number = sum(row["turn"] == turn for row in gone)
        if number:
            dropped.append(f"{name}里的另外 {number} 条出口车道" if left else f"{name}（{number} 条出口车道）")
    return f"保留 {'、'.join(kept)}；去掉 {'、'.join(dropped)}"


def _report(head: str, sentences: dict[str, str], stages: dict[str, list[dict[str, Any]]], data: dict[str, Any],
            done: list[dict[str, Any]]) -> list[str]:
    """What the mayor approves for this junction: every stage in plain words, and what each lane loses and keeps."""
    lines, step = [head], 0
    for stage, cases in stages.items():
        if not cases:
            lines.append(f"{DONE_NAMES[stage]}：已经是这样，不用改")
            continue
        step += 1
        lines.append(f"第 {step} 步，{sentences[stage]}")
        if cases[0]["kind"] != "lanes":
            continue
        for case in cases:
            change = _lane_change(case, data)
            where = _lane_place(data, change)
            if change["kind"] == "priority":
                lines.append(f"  {where}：改为{PRIORITY_NAMES[change['priority']]}")
                continue
            edge, lane = traffic.lane_source(change)
            rows = _exits(data, {"edge": edge, "lane": lane})
            ends = ({(change["toEdge"], change["toLane"])} if change["kind"] == "connection"
                    else {(row["edge"], row["lane"]) for row in change["targets"]})
            gone = [row for row in rows if (_end(row) in ends) == (change["kind"] == "connection")]
            lines.append(f"  {where}：{_ways(data, rows, gone)}")
        lines += [f"  {_lane_place(data, _lane_change(case, data))}：已经是这样，不用改" for case in done]
    if any(case["kind"] == "lanes" and case["action"] != "priority" for cases in stages.values() for case in cases):
        lines.append("车道说明：共用车道去掉的去向，自行车也一起失去。车道去向只能在写入的那次载入里撤销，重开游戏后没有现成的一键恢复。")
    return lines


def _complete(data: dict[str, Any], name: str) -> None:
    """The bridge answers OK with a partial connection table when it cannot place a native road connection."""
    need(data.get("roadConnectionsComplete", True) is True,
         f"{name} 的读数不完整：有连接归不清，不能当完整读数用：{json.dumps(data.get('unresolvedRoadConnections'), ensure_ascii=False)}")


def suggest(graph: dict[str, Any], observations: Path, point: list[float], goal: str,
            approach: list[str] | None = None, pedestrian: bool = False, revision: Any = 0,
            turn: str | None = None, lane: int | None = None) -> tuple[dict[str, Any], list[str]]:
    """One recipe for one junction, from saved readings. The game's readback after writing still decides."""
    need(turn if goal == "drop_turn" else turn is None and lane is None,
         "--goal drop_turn 要用 --turn left|right|straight|uturn" if goal == "drop_turn"
         else "--turn 和 --lane 只用于 --goal drop_turn")
    name, row = junction_at(graph, point)
    node, centre = traffic._entity_key(row["node"]), [row["position"]["x"], row["position"]["z"]]
    x, z = map(round, centre)
    need(goal not in SIGNAL_GOALS or row["trafficLights"], "这个路口没有红绿灯，做不了保护左转和独立行人，也没有可关的相位")

    def reading(kind):
        file = observations / f"{kind}-{name}.json"
        need(file.is_file(), f"没有读数 {file.name}：先跑 traffic_live.py locate --at={x},{z}，再逐条运行它列出的读数命令")
        body = json.loads(file.read_bytes())
        need(body.get("node") == node and body.get("status") == "OK",
             f"{file.name} 不是现在的路口 {node} 的成功读数，重新读数")
        _complete(body["data"], file.name)
        return body

    warnings: list[str] = []
    done: list[dict[str, Any]] = []
    sentences = dict(SIGNAL_TEXT)
    side, label = "", GOALS[goal]
    data = reading("lanes")["data"]
    if goal in SIGNAL_OFF:
        stages = _signal_off(name, reading("signals"), goal)
        if goal == "protected_left_off":
            warnings.append("只关保护左转相位，左转专用车道和右转去向仍保留；车道去向没有现成的一键恢复")
    elif goal in SIGNAL_GOALS:
        signals = reading("signals")
        stages = {}
        if goal == "protected_left":
            need(signals["data"].get("leftHandTraffic") is False, "靠左行驶的城市不支持保护左转")
            stages = {"lanes": _draftable(_left_and_kerb(name, data, warnings), data, done)}
            sentences["lanes"] = "车道：左转车道专门左转，右转只进最外侧出口车道（出口车道指开出路口后进的那条车道）"
        stages.update(_signal_stages(name, signals, data, goal == "protected_left",
                                     pedestrian or goal == "exclusive_pedestrian"))
        label = "独立行人（行人单独过街）" if goal == "exclusive_pedestrian" else (
            "保护左转（左转单独放行）" + ("和独立行人（行人单独过街）" if pedestrian else ""))
    else:
        need(approach, f"--goal {goal} 要用 --approach 指定进口（N/E/S/W 或进口坐标）")
        edge, side = _approach(data, approach, centre)
        every = _road_lanes(data, edge)
        if goal == "drop_turn":
            stages = {"drop_turn": _draftable(_drop_turn(name, data, edge, side, turn, lane, warnings), data, done)}
            which = "" if lane is None else f"左起第 {lane} 条车道"
            label = f"{side} 进口{which}禁{TURN_NAMES[turn]}"
            sentences["drop_turn"] = (f"车道：{side} 进口凡是能{TURN_NAMES[turn]}的车道都去掉{TURN_NAMES[turn]}" if lane is None
                                      else f"车道：{side} 进口{which}去掉{TURN_NAMES[turn]}")
        elif goal in ("yield", "stop", "priority_default"):
            exits = [_exits(data, row_) for row_ in every]
            need(any(exits), f"{side} 进口没有驶入车道")
            priority = "default" if goal == "priority_default" else goal
            need(priority == "default" or not any(move["hasTrafficSignal"] for rows in exits for move in rows),
                 f"{side} 进口受红绿灯控制，让行和停车不会生效")
            cases = [{"id": f"{priority.upper()}-{side}-{number}", "kind": "lanes", "junction": name, "action": "priority",
                      "from": rows[0]["path"][0], "priority": priority} for number, rows in enumerate(exits, 1) if rows]
            stages = {"priority": _draftable(cases, data, done)}
            label = {"yield": f"{side} 进口让行", "stop": f"{side} 进口停车",
                     "priority_default": f"{side} 进口让行停车恢复默认"}[goal]
            sentences["priority"] = {"yield": f"让行：{side} 进口的车要先让别的方向走",
                                     "stop": f"停车：{side} 进口的车到路口要先停一下，再让别的方向走",
                                     "default": f"恢复默认：{side} 进口不再单独要求让行或停车"}[priority]
        else:
            lanes = _social_lanes(every)
            need(lanes, f"{side} 进口没有社会车辆能走的车道")
            exits = [_exits(data, lane) for lane in lanes]
            keep = goal.split("_")[0]
            word = "右" if keep == "right" else "左"
            number = len(lanes) - 1 if keep == "right" else 0
            where = f"{side} 进口最{word}的社会车道"
            if lanes[number] is not every[-1 if keep == "right" else 0]:
                warnings.append(f"{side} 进口最{word}是公交专用或限行车道，改的是社会车道里最靠{word}的一条")
            rows, ends = exits[number], _social_ends(data)
            own = _social_turns(rows, ends)
            need(keep in own, f"{where}没有{TURN_NAMES[keep]}")
            others = set().union(*(_social_turns(group, ends) for other, group in enumerate(exits) if other != number))
            need("straight" not in own or "straight" in others, f"{where}是唯一的直行车道，不能只留{TURN_NAMES[keep]}")
            for lost in sorted(own - others - {keep, "uturn"}):
                warnings.append(f"改完这个进口不能再{TURN_NAMES[lost]}")
            case = _keep(f"ONLY-{keep.upper()}-{side}", name, rows, [move for move in rows if move["turn"] == keep], others)
            stages = {"turn": _draftable([case] if case else [], data)}
            label = f"{side} 进口最{word}车道只留{TURN_NAMES[keep]}"
            sentences["turn"] = f"车道：{side} 进口最{word}的社会车道只留{TURN_NAMES[keep]}"
    need(any(stages.values()), "已经是这样，不用改（读数显示已经是目标状态）")
    report = _report(f"路口({x}, {z})，目标：{label}", sentences, stages, data, done)
    stages = {stage: cases for stage, cases in stages.items() if cases}
    for cases in stages.values():
        for case in cases:  # 执行器按步骤编号认同一项改动：别的路口、换过载入的新草稿都要换号
            case["id"] = f"TL-{x}_{z}-r{revision}-{case['id']}"
    warnings = list(dict.fromkeys(warnings))
    prefix = (f"traffic-drop-{turn}-{x}_{z}-{side}" + ("" if lane is None else f"-lane{lane}") if goal == "drop_turn"
              else f"traffic-{goal.replace('_', '-')}-{x}_{z}" + (f"-{side}" if side else ""))
    recipe = {"schema_version": 1, "title": f"路口({x}, {z}) {label if goal == 'drop_turn' else GOALS[goal]}",
              "note": "按保存的读数生成，只记坐标；能否生效以写后读回为准。市长按整份配方批一次，各阶段的批准引同一句原话。",
              "proposal_prefix": prefix,
              "junctions": {name: {"position": centre, "arms": row["roadsConnected"]}},
              "stage_names": {stage: STAGE_NAMES[stage] for stage in stages}, "stages": stages,
              "report": report, "warnings": warnings}
    return recipe, warnings


def commands_to_read(recipe: dict[str, Any], stage: str | None, nodes: dict[str, str], scene: str, folder: Path) -> list[str]:
    """Exact read-only commands for the snapshot-analyst. One native file per junction."""
    wanted = {(case["kind"], case["junction"]) for name, cases in recipe["stages"].items()
              for case in cases if stage in (None, name)}
    if stage is None:  # evidence for the reload check needs the road arms of every junction as well
        wanted |= {("lanes", junction) for _, junction in wanted}
    return [f"python -X utf8 scripts/next_feed.py {kind} --live --node {nodes[junction]} --scene {scene} > '{(folder / f'{kind}-{junction}.json').as_posix()}'"
            for kind, junction in sorted(wanted)]


def evidence_commands(recipe: dict[str, Any], folder: Path, prefix: str = "") -> list[str]:
    """State before and after, saves and the road arms around every recipe junction."""
    points = [spot["position"] for spot in recipe["junctions"].values()]
    centre = [round((min(axis) + max(axis)) / 2) for axis in zip(*points)]
    radius = round(max(dist(point, centre) for point in points)) + 300
    routes = {"state_before": "/state", "saves": "/game/saves", "state_after": "/state",
              "road_graph": f"/city/road-graph?x={centre[0]}&z={centre[1]}&radius={radius}&limit=3000"}
    return [f"{prefix}python -X utf8 scripts/bridge_guard.py --role snapshot-analyst --method GET --path '{route}' --execute "
            f"> '{(folder / f'{name}.json').as_posix()}'" for name, route in routes.items()]


def draft(recipe: dict[str, Any], stage: str, snapshot: dict[str, Any], observations: Path, out: Path,
          proposal: str) -> dict[str, Any]:
    """Write one new base plan, the traffic bureau's part and the review sheet for one stage."""
    who = identity_of(snapshot)
    need(all(who[key] for key in ("save_id", "run_id", "revision")) and who["synthetic"] is False, "快照缺存档身份或是演练快照")
    nodes = locate(recipe, snapshot["road_graph"])
    session = (snapshot.get("state") or {}).get("session") or {}
    built, ready = (("只改交通测试档内点名的路口设置。", "已载入绑定的交通测试档并暂停。")
                    if session.get("trafficRuntimeProfile") == traffic.ISOLATED_PROFILE
                    else ("只改点名路口的车道和信号设置。", "载入的是本方案绑定的城市。"))
    plan = {"schema_version": 1, "proposal_id": proposal, "title": recipe["title"], "save_id": who["save_id"],
            "run_id": who["run_id"], "synthetic": False, "revision": int(who["revision"]),
            "phases": [{"no": 1, "name": recipe["stage_names"][stage], "built_state": built, "prerequisites": ready}],
            "nodes": [], "links": [], "facilities": [], "zones": [], "traffic_controls": []}
    rows = []
    for case in recipe["stages"][stage]:
        file = (observations / f"{case['kind']}-{case['junction']}.json").resolve()
        need(file.is_file(), f"没有读数 {file.name}：先跑 traffic_live.py locate --recipe <配方> --stage {stage}，再逐条运行它列出的读数命令")
        body = json.loads(file.read_bytes())
        node = nodes[case["junction"]]
        need(body.get("node") == node and body.get("status") == "OK", f"{file.name} 不是现在的路口 {node} 的成功读数")
        _complete(body["data"], file.name)
        rows.append({"id": case["id"], "phase": 1, "node": node, "observation": str(file),
                     "changes": case.get("changes") or _lane_change(case, body["data"])})
    out.mkdir(parents=True, exist_ok=True)
    base = out / f"{proposal}-base.json"
    cases = out / f"{proposal}.cases.json"
    made = traffic_control_draft.make_draft(plan, base, {"schema_version": 1, "cases": rows}, cases)
    part = out / f"{proposal}.parts" / f"{plan_parts.TRAFFIC}.json"
    part.parent.mkdir(exist_ok=True)
    for path, value in ((base, plan), (cases, {"schema_version": 1, "cases": rows}), (part, made["part"]),
                        (out / f"{proposal}.review.json", made)):
        with path.open("x", encoding="utf-8", newline="\n") as stream:  # 已有的草稿不覆盖
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    return {"ok": True, "status": "REVIEW_REQUIRED", "base": str(base), "part": str(part), "plan": str(out / f"{proposal}.json"),
            "work_order": str(out.parent / "work-orders" / f"{proposal}-p1.json"),
            "changes": [{key: row[key] for key in ("id", "node", "changes")} for row in rows]}


def _quoted(path: Any) -> str:
    """A path as one Bash word, relative to the repository root when it is inside it."""
    path = Path(path)
    if path.is_absolute() and path.is_relative_to(HERE):
        path = path.relative_to(HERE)
    return f"'{path.as_posix()}'"


def draft_command(snapshot: Path, observations: Path, recipe: Path, stage: str, plans: Path) -> str:
    return (f"python -X utf8 scripts/traffic_live.py draft --snapshot {_quoted(snapshot)} "
            f"--observations {_quoted(observations)} --recipe {_quoted(recipe)} --stage {stage} --out {_quoted(plans)}")


def follow_ups(recipe: dict[str, Any], stage: str, made: dict[str, Any], snapshot: dict[str, Any], files: dict[str, Path]
               ) -> dict[str, list[str]]:
    """Bash commands for the rest of this stage, grouped by who runs them. Only the mayor's words stay open:
    with MAYOR left empty, Bash stops before approve runs."""
    who, run = identity_of(snapshot), "python -X utf8 scripts/"
    plan, order = _quoted(made["plan"]), _quoted(made["work_order"])
    ids = [row["id"] for row in made["changes"]]
    lock = ("T=$(python -c 'import uuid;print(uuid.uuid4().hex)'); "
            f"{run}work_order_lock.py acquire --save-id '{who['save_id']}' --run-id '{who['run_id']}' "
            f"--wo-id '{Path(made['work_order']).stem}' --synthetic false --revision {int(who['revision'])} --token $T")
    release = f"; {run}work_order_lock.py release --token $T"  # 前面失败也要放锁
    act = f"{run}plan_executor.py"
    builder = [f"{act} compile --plan {plan} --phase 1 --snapshot {_quoted(files['snapshot'])}"]
    if any(case["kind"] == "lanes" for case in recipe["stages"][stage]):
        builder.append(f"{lock} && {act} traffic-refresh --wo {order} --op {ids[0]} --lock-token $T{release}")
    builder.append(f"{run}release-tools/z3/run.py 1 {' '.join(ids)} --wo {order} --stop-on-refusal")
    commands = {
        "离线（主控或采数员）": [
            f"{run}plan_parts.py merge --plan {_quoted(made['base'])} --snapshot {_quoted(files['snapshot'])} --out {plan}",
            f"MAYOR=''; {run}city_plan.py approve --plan {plan} --phases 1 --approved-by '市长' "
            f"--evidence \"${{MAYOR:?请先填市长批这个路口的原话}}\"'（配方 {files['recipe'].name}）'"],
        "施工员（游戏停着时按顺序跑）": builder,
        "施工员撤销（只在要改回时，只在本次载入有效；没发出的步骤回 TRAFFIC_NOT_DISPATCHED，不用管）": [
            f"{lock} && for op in {' '.join(reversed(ids))}; do {act} traffic-undo --wo {order} --op $op "
            f"--lock-token $T; done{release}"]}
    later = list(recipe["stages"])[list(recipe["stages"]).index(stage) + 1:]
    if later:
        session = (snapshot.get("state") or {}).get("session") or {}
        reads = commands_to_read(recipe, later[0], locate(recipe, snapshot["road_graph"]),
                                 session.get("nextTrafficScene"), files["observations"])
        commands["本阶段写成后，采数员重新读数（即 locate --stage 列的命令）"] = reads
        commands["读数后，采数员或主控出下一阶段草稿"] = [
            draft_command(files["snapshot"], files["observations"], files["recipe"], later[0], Path(made["plan"]).parent)]
    return commands


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("locate", allow_abbrev=False, help="按坐标认出本次载入的路口，列出要跑的只读命令")
    make = sub.add_parser("draft", allow_abbrev=False, help="用保存的读数生成一个阶段的方案草稿和分块")
    idea = sub.add_parser("suggest", allow_abbrev=False, help="按路口坐标和目标，用保存的读数生成一份配方")
    for command in (find, make, idea):
        command.add_argument("--snapshot", required=True, type=Path, help="本次载入后采的快照")
        command.add_argument("--observations", required=True, type=Path, help="原生读数存放的文件夹")
    for command in (find, make):
        command.add_argument("--recipe", type=Path, default=RECIPE)
    find.add_argument("--at", nargs="+", help="不用配方，只按路口坐标 x,z 认路口（负数写成 --at=x,z）")
    idea.add_argument("--at", nargs="+", required=True, help="路口坐标 x,z")
    idea.add_argument("--goal", required=True, choices=tuple(GOALS))
    idea.add_argument("--approach", nargs="+", help="让行、停车、只右转、只左转、去掉转向要指定的进口：N/E/S/W 或进口坐标 x,z")
    idea.add_argument("--turn", choices=tuple(TURN_NAMES), help="drop_turn 要去掉的转向")
    idea.add_argument("--lane", type=int, help="drop_turn 只改左起第几条车道；不给就改该进口全部含这个转向的车道")
    idea.add_argument("--pedestrian", action="store_true", help="保护左转同时做独立行人")
    idea.add_argument("--out", required=True, type=Path, help="新的配方文件，已有的不覆盖")
    find.add_argument("--stage", help="只列这个阶段要读的；不给就列重载对照要的全部证据")
    make.add_argument("--stage", required=True)
    make.add_argument("--out", required=True, type=Path, help="plans 文件夹")
    make.add_argument("--proposal", help="方案编号，默认 <配方前缀或 traffic-direct>-r<revision>-<阶段>")
    args = parser.parse_args(argv)
    try:
        snapshot = load_json(str(args.snapshot))
        session = (snapshot.get("state") or {}).get("session") or {}
        need(session.get("trafficRuntimeProfile") in (traffic.ISOLATED_PROFILE, traffic.CITY_PROFILE)
             or session.get("trafficIsolationMode") == traffic.SAME_ROOT_ISOLATION, WRONG_BRIDGE)  # 测试档重载核对时只有后者
        city = session.get("trafficRuntimeProfile") == traffic.CITY_PROFILE
        if args.command == "suggest":
            recipe, warnings = suggest(snapshot["road_graph"], args.observations, _point(args.at, "--at"), args.goal,
                                       args.approach, args.pedestrian, identity_of(snapshot)["revision"],
                                       args.turn, args.lane)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(recipe, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
            result = {"ok": True, "recipe": str(args.out), "report": recipe["report"], "warnings": warnings,
                      "stages": {stage: [case["id"] for case in cases] for stage, cases in recipe["stages"].items()},
                      "next": [draft_command(args.snapshot, args.observations, args.out, next(iter(recipe["stages"])),
                                             Path("logs/plans"))]}
            dump_json(result)
            return 0
        if args.command == "locate" and args.at:
            name, row = junction_at(snapshot["road_graph"], _point(args.at, "--at"))
            node, scene = traffic._entity_key(row["node"]), session.get("nextTrafficScene")
            kinds = ["lanes", "signals"] if row["trafficLights"] else ["lanes"]
            wanted = {"stages": {"at": [{"kind": kind, "junction": name} for kind in kinds]}}
            args.observations.mkdir(parents=True, exist_ok=True)  # 列出的命令靠重定向落盘
            dump_json({"ok": True, "scene": scene, "runtime_profile": session.get("trafficRuntimeProfile"),
                       "junction": {"name": name, "node": node, "position": [row["position"]["x"], row["position"]["z"]],
                                    "arms": row["roadsConnected"], "traffic_lights": row["trafficLights"],
                                    "approaches": [{"direction": "NESW"[round(arm["bearing"] / 90) % 4],
                                                    **{key: arm.get(key) for key in ("bearing", "lanesIn", "turns")}}
                                                   for arm in row.get("approaches") or []]},
                       "read": commands_to_read(wanted, "at", {name: node}, scene, args.observations)})
            return 0
        recipe = load_json(str(args.recipe))
        need(args.stage is None or args.stage in recipe["stages"], f"阶段只有 {'、'.join(recipe['stages'])}")
        if args.command == "locate":
            nodes = locate(recipe, snapshot["road_graph"])
            reads = commands_to_read(recipe, args.stage, nodes, session.get("nextTrafficScene"), args.observations)
            args.observations.mkdir(parents=True, exist_ok=True)
            if args.stage is None:
                # 主城的会话只有 Bash，Git Bash 会改写以 / 开头的参数
                before, saves, after, graph = evidence_commands(recipe, args.observations,
                                                                "MSYS_NO_PATHCONV=1 " if city else "")
                reads = [before, saves, graph, *reads, after]
            result = {"ok": True, "scene": session.get("nextTrafficScene"), "runtime_profile": session.get("trafficRuntimeProfile"),
                      "isolation_mode": session.get("trafficIsolationMode"), "junctions": nodes, "read": reads}
        else:
            need(args.out.resolve().name == "plans", "--out 须是 plans 文件夹，工单会写到它旁边的 work-orders")
            prefix = recipe.get("proposal_prefix") or "traffic-direct"
            proposal = args.proposal or f"{prefix}-r{identity_of(snapshot)['revision']}-{args.stage}"
            result = draft(recipe, args.stage, snapshot, args.observations, args.out.resolve(), proposal)
            if city:  # 测试档的锁和基准另有参数，照 docs/traffic-next.md 那一节办
                result = {"ok": True, "status": result["status"], "steps": [row["id"] for row in result["changes"]],
                          "review": str(args.out.resolve() / f"{proposal}.review.json"),  # 改动全文在里面，输出太长会被截断
                          "commands": follow_ups(recipe, args.stage, result, snapshot, {
                              "snapshot": args.snapshot, "observations": args.observations, "recipe": args.recipe})}
    except FileExistsError as exc:
        result = {"ok": False, "code": "TRAFFIC_LIVE_DRAFT_FAILED",
                  "detail": f"{exc.filename} 已经有了，不覆盖：suggest 换一个 --out 文件名，draft 加 --proposal 换个编号"}
    except (KeyError, OSError, TypeError, ValueError) as exc:
        result = {"ok": False, "code": "TRAFFIC_LIVE_DRAFT_FAILED", "detail": f"{type(exc).__name__}: {exc}"}
    dump_json(result)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
