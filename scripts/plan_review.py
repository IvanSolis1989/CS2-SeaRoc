#!/usr/bin/env python3
"""plan_review.py — city_plan.validate 输出里“先看这些”的清单，以及一次核对多期。

review_first 只收不处理就会返工、建不成、建成不能用的条目：全部错误，加上下面 FIRST 里的警告；其余按代码计数，放进 others。
新加检查代码时在 FIRST 或 LATER 里选一边，两边都没有的照常计数，并列进 unsorted 提醒补表。
"""
from __future__ import annotations

import argparse
import re
from collections import Counter
from typing import Any

# 警告级也要先看的代码 → 不处理会怎样。错误一律先看，不用列。
FIRST = {
    # 建不成，或预演会被拒绝
    "CLEARANCE_TOO_LOW": "上下层净空不够，凑不出坡度预演就失败",
    "FACILITY_CLEARANCE_LOW": "高架离楼顶或隧道离地下室太近，后建的一头可能过不了预演",
    "FACILITY_HEIGHT_UNKNOWN": "高架从设施上过，够不够高没有核",
    "FACILITY_IN_WATER": "占地有一部分在水里",
    "FACILITY_MAY_HIT_BUILDING": "可能压到现有建筑",
    "PIER_ON_ROAD": "桥墩或墩顶横梁碰到桥下的路，预演拒绝",
    "PIER_LEFT_ON_ROAD": "前一段或旁边旧高架的墩压着路，可能挡住新的一段",
    "PIER_ON_FACILITY": "桥墩落在设施占地里，多半过不了预演",
    "PYLON_HIT": "压到现有高压铁塔，预演拒绝",
    "CABLE_SNAPS_TO_LINE": "地缆会接到架空线上，埋深作废，地面鼓起土棱",
    "CABLE_DEPTH_UNKNOWN": "碰到读不到埋深的地缆，净空没有核",
    "RAMP_THROAT": "匝道合流口多半被游戏按路面重叠拒绝",
    "ROAD_EDGE_ON_ZERO": "路缘压在坐标零线上，可能建不成",
    "PREFAB_LOCKED": "没解锁，建不了",
    "ZONE_LOCKED": "没解锁，划不了",
    "VARIANT_LOCKED": "没解锁，建不了",
    "POLICY_LOCKED": "没解锁，开不了",
    "TIA_WILL_DENY": "这期高密住宅拿不到放行",
    "REMOVAL_WAITS_REPLACEMENT": "拆除须等前期替代设施建成",
    "LINE_NEEDS_BRIDGE": "现装的桥建不了这条线",
    "TARGET_NOT_FOUND": "要改要删的行政区找不到",
    "UPGRADE_NEEDS_BRIDGE": "现装的桥做不了这项升级",
    "UPGRADE_REMOVES_TRAM": "拆电车轨，现有电车线可能断",
    "UPGRADE_LOCKED": "加建件没解锁，装不了",
    "UPGRADE_NOT_FOUND": "要拆的加建件快照里没有，施工会停",
    "UPGRADE_ON_HOST": "加建件和主体重叠，多半装不上",
    # 会错接、丢路或返工
    "SNAP_CONFLICT": "端点可能吸到另一层的路上",
    "INTERCHANGE_END_MISSED": "没接上立交的路端",
    "EXPRESSWAY_AT_GRADE": "快速路和别的路平着相交",
    "ROAD_TYPE_CHANGED": "现场的路换过型、方案没登记，本期工单编不出来",
    "ROAD_TYPE_MAYBE_CHANGED": "现场的路可能换过型、方案没登记",
    "CHANGED_TO_ACCEPTED": "凭登记认作已建、不再铺的路，要逐条核对",
    "CHANGED_TO_NOT_FOUND": "登记的换型和现场对不上，会当成没建",
    "PATH_AT_GRADE": "步道平着穿过快速路、铁路、主干路或带灯的路",
    "NOT_LEVEL_HERE": "两条路在这里接不上",
    "PARALLEL_TOO_CLOSE": "落在对方路面里的路会被游戏丢掉且不报错",
    "END_INSIDE_ROAD": "端点落在别的路面里，接不上",
    "NODES_TOO_CLOSE": "相邻路口会被并成一个",
    "WATER_CROSSING_AT_GRADE": "贴着水面过水",
    "DEPOT_PORT_UNKNOWN": "轨道接不接得上车辆段没有核",
    "ROAD_ON_FACILITY": "道路压到方案里的设施",
    "JUNCTION_CHANGED_LATER": "设好的路口控制会被后面的施工冲掉",
    "UPGRADE_AFTER_JUNCTION": "升级会冲掉已设的路口控制",
    "UPGRADE_BEFORE_REPLACE": "升级完又被换型冲掉",
    "LINE_NAME_EXISTS": "会认成已建，新线不建",
    "RESOURCE_TAX_SHIFTS": "设好的资源税会被后面改工业税带偏",
    "ROADWORK_REVERSES": "换完行车方向会翻过来",
    "BAN_ALL_MOVES": "禁转后这个进口哪里都去不了",
    "BAN_EXIT_CUT": "禁转后有一条路没人开得进去",
    "ROADWORK_STRANDS_BUILDINGS": "拆路后有建筑没有路",
    "ROADWORK_WIDTH_UNKNOWN": "拓宽压到几座建筑没有核",
    "KEEP_OVERLAP": "分区排进了市长要保留的景观",
    # 建成不能用
    "FACILITY_NO_ROAD": "门口没有路，建成用不了",
    "UTILITY_NOT_CONNECTED": "水电设施没接上管网",
    "SHORELINE_ROAD_GAP": "离路太远，水电接不上",
    "SHORE_FLOOD_RISK": "水面太陡，建成可能被淹毁",
    "GROUNDWATER_POLLUTED": "会抽到污染的水",
    "DEPOT_NO_TRACK": "没接轨，车进不去",
    "DEPOT_UNVERIFIED": "接不接得到轨道没有核",
    "NO_DEPOT": "没有车辆段，线路不发车",
    "TRAM_NO_TURNBACK": "电车掉不了头，线路多半建不成",
    "TRAM_STOP_FAR_SIDE": "电车站牌站在没有轨的一侧",
    "GATEWAY_FAR": "接不到外部连接",
    "PATH_END_LOOSE": "步道端头没接上，建成没人能走",
    "PATH_DETOUR": "天桥太绕，建成多半没人走",
    "PATH_TUNNEL_SHALLOW": "地道太浅，可能建成露天的沟",
    "PATH_PIER_ON_ROAD": "天桥一跨过不了路面，桥墩可能落在路上",
    "ROAD_DEAD_END": "干路建完是断头",
    "ROAD_UNUSED": "建完没有车走",
    # 数据缺，有检查没做：0 错误不等于没问题
    "DATA_MISSING": "缺数据，有检查没做",
    "TRAM_TRACK_UNKNOWN": "现状路有没有电车轨没有核",
    "UPGRADE_SUPPORT_UNKNOWN": "这种路加不加得了电车轨没有核",
    "RAIL_NOT_CHECKED": "缺现有轨道，相关检查没做",
    "PYLON_NOT_CHECKED": "缺现有架空线，铁塔和地缆检查没做",
}
# 只在这一条碰到关键设施时才先看；压到自长建筑照拆，不算。
IF_CRITICAL = {"ROAD_ON_BUILDING": "路面压到现有关键设施，拆了要重放", "ROADWORK_PRESSES_BUILDINGS": "拓宽压到现有关键设施，拆了要重放"}
# 看过、定为只计数的警告：施工时有人核、只影响效率或观感、或只是说明。
LATER = frozenset("""
APPROACH_NOT_WIDENED ARTERIAL_INTERSECTION_SPACING_LOW BAN_NO_EFFECT BASE_SNAPSHOT_CHANGED BRIEF_MISSING CABLE_SHALLOW CATEGORY_MISSING
CATEGORY_REASON_MISSING CURVE_SLOWS_TRAFFIC CURVE_TOO_TIGHT DENSIFY_LATER DEZONE_BUILDINGS DISTRICT_NAMES_UNVERIFIED
DISTRICT_POLICY_UNVERIFIED DOWNWIND_POLLUTION_RISK EDGE_SHARED ESTIMATE_MISSING EXTRACTION_STEEP FACILITY_ON_ZONED_LAND
FACILITY_OVERLAP FACILITY_REPLACES_BUILDING FEE_MAX_UNVERIFIED GROUNDWATER_LOW INTERCHANGE_ENDS_UNVERIFIED LABOR_SHORT
LOCAL_DIRECTLY_CONNECTS_ARTERIAL MOVABLE_BRIDGE_ONLY NOISE_BARRIER_MISSING NOT_SCHEDULED PIER_NOT_CHECKED POLLUTION_BUFFER_VIOLATION RAIL_CROSSES_ROAD
RESOURCE_TAX_MAY_NOT_APPLY
RESOURCE_THIN RESOURCE_UNDER_ZONE RESOURCE_USE_MISSING RESOURCE_USE_UNBUILT ROADS_LEAVE_STRIP ROADWORK_ONE_AT_A_TIME ROAD_KINK
ROAD_OVER_FACILITY ROAD_SHARP_ANGLE ROAD_WAITS_LINK RUINS_TOO_CLOSE SERVICE_FLOOR SHORELINE_NOT_FOUND SHORT_LINK_SPILLBACK_RISK
SIGNAL_SPACING_LOW SINGLE_POINT_OF_FAILURE_BRIDGE SLIDER_RANGE_UNVERIFIED SLOPE_INSIDE STATION_OVER_CABLE TIA_REQUIRED TILE_ALREADY_OWNED
TILE_NOT_OWNED UPGRADE_INSTALLED UPGRADE_LOCK_UNVERIFIED UPGRADE_RAZES_GROWABLE WATER_INTAKE_CONTAMINATION_RISK WIDEN_EXIT_NARROWER WIDEN_SHORT
WIDEN_WHOLE_SEGMENT WIND_SETBACK_UNCONFIRMED ZONE_OFF_ROAD
ZONED_SHARE_LOW ZONE_ON_FACILITY ZONE_OVERLAP ZONE_UNVERIFIED
""".split())
TEXT_MAX = 130  # 一句话说明的长度


class Phases(int):
    """一次核对的几期，用法同单个期号：列出的各期都算“正要建”，没列出的比最后一期早的算已建，更晚的算以后。

    校验里到处拿期号与 phase 比大小，写成 int 的子类，那些比较不用逐处改。
    """
    wanted: frozenset[int]

    def __new__(cls, wanted: Any) -> "Phases":
        self = super().__new__(cls, max(wanted))
        self.wanted = frozenset(wanted)
        return self

    def __eq__(self, no: object) -> bool:
        return no in self.wanted

    def __ne__(self, no: object) -> bool:
        return no not in self.wanted

    def __gt__(self, no: int) -> bool:
        return no not in self.wanted and int(self) > no

    def __lt__(self, no: int) -> bool:
        return no not in self.wanted and int(self) < no

    def __ge__(self, no: int) -> bool:
        return not self < no

    def __le__(self, no: int) -> bool:
        return not self > no

    __hash__ = int.__hash__


def parse_phases(text: str) -> int:
    """38、38,58、89-99 → 期号；多于一期时返回 Phases。"""
    wanted: set[int] = set()
    for part in text.split(","):
        found = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not found or int(found[2] or found[1]) < int(found[1]):
            raise argparse.ArgumentTypeError(f"分期写成 38 或 38,58,89-99，看不懂 {text!r}")
        wanted |= set(range(int(found[1]), int(found[2] or found[1]) + 1))
    return Phases(wanted) if len(wanted) > 1 else wanted.pop()


def label(phase: int) -> str:
    """38、58、89-99。"""
    runs: list[list[int]] = []
    for no in sorted(getattr(phase, "wanted", {phase})):
        if runs and no == runs[-1][1] + 1:
            runs[-1][1] = no
        else:
            runs.append([no, no])
    return "、".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _why(entry: dict[str, Any], level: str) -> str | None:
    """这一条要不要先看；要就返回理由。"""
    code = entry["code"]
    if level == "error":
        return FIRST.get(code, "校验不通过，不能开工")
    if code in IF_CRITICAL:
        rows = entry.get("buildings") or []
        return IF_CRITICAL[code] if any(isinstance(row, dict) and row.get("critical") for row in rows) else None
    return FIRST.get(code)


def result(report: Any, stats: dict[str, Any] | None, phase: int | None) -> dict[str, Any]:
    """validate 的返回值：先看的条目放最前，errors、warnings、stats 照旧。"""
    first, others = [], Counter()
    for level, entries in (("error", report.errors), ("warning", report.warnings)):
        for entry in entries:
            no = entry["phase"]
            # 早于所核分期的当作已建，单列在 downgraded，不再占先看的位置。
            why = None if level == "warning" and phase is not None and no is not None and no < phase else _why(entry, level)
            if why is None:
                others[entry["code"]] += 1
                continue
            text = entry["message"]
            if len(text) > TEXT_MAX:  # 一条合并了多处时，截掉的部分要让人知道还有几处
                tail = f"…（共 {entry['count']} 处）" if entry.get("count", 0) > 1 else "…"
                text = text[:TEXT_MAX - len(tail)] + tail
            first.append({"phase": no, "level": level, "code": entry["code"], "ids": entry["ids"][:6], "text": text, "why": why})
    first.sort(key=lambda row: (row["level"] != "error", row["phase"] is None, row["phase"] or 0))
    out: dict[str, Any] = {"ok": not report.errors, "review_first": first, "others": dict(others.most_common())}
    known = {entry["code"] for entry in report.downgraded}
    if unsorted := sorted(code for code in others if code not in known and code not in FIRST and code not in IF_CRITICAL and code not in LATER):
        out["unsorted"] = unsorted
    if phase is not None:
        rows = [{"phase": e["phase"], "code": e["code"], "ids": e["ids"][:6]} for e in report.downgraded]
        note = (f"按第 {label(phase)} 期严查，比第 {int(phase)} 期早的其余分期当作已建。" + (
            f"有 {len(rows)} 条本来是错误，只因分期更早才降成警告；这些期其实没建的话，要写进 --phase 重核" if rows else "没有因此降级的错误")
            + "。更早分期还有些检查直接跳过，没建的期不能据此当作没问题")
        out["downgraded"] = {"count": len(rows), "note": note, "items": rows}
    return {**out, "errors": report.errors, "warnings": report.warnings, "stats": stats}


def text(checked: dict[str, Any]) -> str:
    """给人看的版本。"""
    lines = [f"先看这些：{len(checked['review_first'])} 条（错误 {len(checked['errors'])} 条，警告共 {len(checked['warnings'])} 条）"]
    for row in checked["review_first"]:
        where = "全局" if row["phase"] is None else f"第 {row['phase']} 期"
        lines.append(f"  [{'错误' if row['level'] == 'error' else '警告'}] {where} {'、'.join(map(str, row['ids'])) or '-'} "
                     f"{row['code']}：{row['text']}")
    if checked["others"]:
        lines.append("其余只计数：" + "、".join(f"{code} {n}" for code, n in checked["others"].items()))
    if "unsorted" in checked:
        lines.append("还没归类的代码（补进 plan_review.py 的表）：" + "、".join(checked["unsorted"]))
    if "downgraded" in checked:
        lines.append("注意：" + checked["downgraded"]["note"])
        lines += [f"  本是错误：第 {row['phase']} 期 {'、'.join(map(str, row['ids'][:3]))} {row['code']}" for row in checked["downgraded"]["items"][:20]]
    return "\n".join(lines)
