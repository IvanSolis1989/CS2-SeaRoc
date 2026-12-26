"""加建件（building_upgrades[]）和设施开关（building_settings[]），加上已有线路的设置步骤（transit[].existing）。

city_plan.py 用它做字段校验、离线检查和展开步骤；plan_executor.py 用它回读现场、组发送参数。
加建件能装在哪座主体上查 building_upgrades.json（从游戏文件离线枚举），现场能不能装以桥的 /buildings/upgrades 为准。
未实机验证。
"""
from __future__ import annotations

import functools
import json
import math
from pathlib import Path
from typing import Any

from _common import dist
from rework_run import check_reduction

CATALOG = Path(__file__).with_name("building_upgrades.json")
HOST_MATCH_M = 16.0    # 按“预制件名+坐标”认主体，同 plan_executor.BUILDING_NEAR_M
PLACED_MATCH_M = 4.0   # 加建件落点和方案偏移的容差
SAME_UPGRADE_M = 1.0
# 设施开关认现有建筑的容差，同 plan_executor.DEMOLISH_MATCH_M：联排楼只隔 8 m，放宽就写到隔壁了。
# 本方案新放的设施会被吸附挪动，仍按 HOST_MATCH_M。
TARGET_MATCH_M = 1.0

OPTION_FIELDS = {"out_of_service": "outOfService", "emptying": "emptying", "parking_fee": "paidParking"}
SETTING_FIELDS = (*OPTION_FIELDS, "service_districts", "historical")
LINE_FIELDS = ("vehicle", "vehicle_adjustment", "schedule", "fare", "suspended")

UPGRADE_KINDS = ("building_upgrade", "building_upgrade_removed")
SETTING_KINDS = ("building_option", "building_districts", "building_historical")
DRY_KINDS = ("building_upgrade_removed", *SETTING_KINDS)  # 发前用桥自带的 dryRun 核对
CAPABILITY = {"building_upgrade": "buildingUpgrades", "building_upgrade_removed": "buildingUpgrades",
              "building_option": "buildingPolicies", "building_districts": "serviceDistricts",
              "building_historical": "buildingHistorical"}
# 这些停工都是什么也没发就挡下的：连续施工记下跳过，短暂停照常放开。
HALT_CODES = frozenset({"BUILDING_NOT_FOUND", "UPGRADE_REFUSED", "UPGRADE_NEEDS_OFFSET", "UPGRADE_FIXED_POSITION",
                        "UPGRADE_NOT_INSTALLED", "UPGRADE_ELSEWHERE", "BUILDING_OPTION_UNSUPPORTED", "BUILDING_SETTING_REFUSED"})

Halt: Any = None  # plan_executor 导入时填上。反过来导入它，命令行运行时会得到两个不同的 Halt


@functools.cache
def catalog() -> dict[str, dict[str, Any]]:
    rows = json.loads(CATALOG.read_text(encoding="utf-8"))["upgrades"]
    return {name.casefold(): {**row, "name": name} for name, row in rows.items()}


# ------------------------------------------------------------------ 字段

def _text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _xz_pair(v: Any) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(map(_num, v))


def _ref(v: Any) -> bool:
    return isinstance(v, dict) and set(v) == {"prefab", "at"} and _text(v["prefab"]) and _xz_pair(v["at"])


def _flag(v: Any) -> bool:
    return isinstance(v, bool)


REQUIRED = {"building_upgrades": {"host": _ref, "upgrade": _text}, "building_settings": {"target": _ref}}
OPTIONAL = {
    "building_upgrades": {"action": lambda v: v in ("add", "remove"), "offset": _xz_pair, "rotation": _num},
    "building_settings": {"upgrade": _text, "out_of_service": _flag, "emptying": _flag, "historical": _flag,
                          "parking_fee": lambda v: _num(v) and v >= 0,
                          "service_districts": lambda v: isinstance(v, list) and all(map(_text, v)) and len(set(v)) == len(v)},
}


def action(item: dict[str, Any]) -> str:
    return item.get("action") or "add"


def _same_place(a: dict[str, Any], b: dict[str, Any], reach: float = HOST_MATCH_M) -> bool:
    return a["prefab"].casefold() == b["prefab"].casefold() and dist(tuple(a["at"]), tuple(b["at"])) <= reach


def _reach(expect: dict[str, Any]) -> float:
    return HOST_MATCH_M if expect.get("placed") else TARGET_MATCH_M


def same_upgrade(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """两步装的是不是同一件：主体、加建件名，写了 offset 的连位置。"""
    return a["upgrade"].casefold() == b["upgrade"].casefold() and _same_place(a["host"], b["host"]) \
        and ("offset" in a) == ("offset" in b) and ("offset" not in a or dist(a["offset"], b["offset"]) <= PLACED_MATCH_M)


def _takes_over(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """一装一拆、同一主体同名：除非两边都写了 offset、明显是两件（可装多件的），就是同一件。"""
    return a["upgrade"].casefold() == b["upgrade"].casefold() and _same_place(a["host"], b["host"]) \
        and bool(a.get("one") or b.get("one") or "offset" not in a or "offset" not in b
                 or dist(a["offset"], b["offset"]) <= PLACED_MATCH_M)


def check_fields(plan: dict[str, Any], bad: Any) -> None:
    """格式通过以后的字段组合。"""
    for item in plan.get("building_upgrades", []):
        if action(item) == "remove" and item.get("rotation") is not None:
            bad("BAD_FIELD", f"{item['id']} 是拆加建件，不写 rotation（offset 只用来在同名的几件里认出要拆哪件）", item["id"])
    seen: list[tuple[int, dict[str, Any], str, str]] = []
    districts = {d["id"]: d for d in plan.get("districts", [])}
    for item in plan.get("building_settings", []):
        item_id = item["id"]
        fields = [f for f in SETTING_FIELDS if item.get(f) is not None]
        if not fields:
            bad("BAD_FIELD", f"{item_id} 至少写一项：{'、'.join(SETTING_FIELDS)}", item_id)
        if item.get("upgrade") and fields != ["out_of_service"]:
            bad("BAD_FIELD", f"{item_id} 写了 upgrade（停用或启用某个加建件）时只写 out_of_service", item_id)
        part = str(item.get("upgrade") or "").casefold()
        for field in fields:
            if any(no == item["phase"] and f == field and p == part and _same_place(t, item["target"], TARGET_MATCH_M)
                   for no, t, p, f in seen):
                bad("DUPLICATE_SETTING", f"{item_id}：第 {item['phase']} 期把同一座设施的 {field} 写了两次", item_id)
            seen.append((item["phase"], item["target"], part, field))
        for name in item.get("service_districts") or []:
            district = districts.get(name)
            if district and not district.get("existing") and district["phase"] > item["phase"]:
                bad("BAD_FIELD", f"{item_id}.service_districts 的 {name} 排在更晚的分期", item_id)
    _check_existing_lines(plan, bad)


def _check_existing_lines(plan: dict[str, Any], bad: Any) -> None:
    lines = plan.get("transit", [])
    removed = [(r["phase"], r.get("type"), r["name"]) for r in plan.get("removals", []) if r["kind"] == "line"]
    seen: set[tuple[Any, ...]] = set()
    for line in lines:
        item_id = line["id"]
        if line.get("existing") is None:
            if line.get("suspended") is not None:
                bad("BAD_FIELD", f"{item_id}.suspended（停运）只用于已有线路，须同时写 existing", item_id)
            continue
        key = line["type"], line["existing"]
        if line["stops"]:
            bad("BAD_FIELD", f"{item_id} 改已有线路不重画线，stops 写 []；要改走向就删旧线、建新线", item_id)
        if extra := [f for f in ("name", "depot") if line.get(f) is not None]:
            bad("BAD_FIELD", f"{item_id} 改已有线路不能写 {'、'.join(extra)}（桥改不了线名和车场）", item_id)
        fields = [f for f in LINE_FIELDS if line.get(f) is not None]
        if not fields:
            bad("BAD_FIELD", f"{item_id} 改已有线路至少写一项：{'、'.join(LINE_FIELDS)}", item_id)
        for field in fields:
            if (line["phase"], *key, field) in seen:
                bad("DUPLICATE_SETTING", f"{item_id}：第 {line['phase']} 期把线路 {line['existing']} 的 {field} 写了两次", item_id)
            seen.add((line["phase"], *key, field))
        if any(no <= line["phase"] and (of, name) == key for no, of, name in removed):
            bad("BAD_FIELD", f"{item_id} 要改的线路 {line['existing']} 在本期或更早已经删掉", item_id)
        if any(o.get("existing") is None and o["phase"] == line["phase"] and (o["type"], o.get("name") or o["id"]) == key
               for o in lines):
            bad("BAD_FIELD", f"{item_id}：同一期新建的线路，设置直接写在那条建线条目上", item_id)


# ------------------------------------------------------------------ 离线检查

def world(at: Any, facing: float, offset: Any) -> tuple[float, float]:
    """主体本地偏移（x 右、z 正面方向）→ 世界坐标。facing 同方案的朝向：0 朝北，90 朝东。"""
    turn, (x, z) = math.radians(facing), offset
    return at[0] + x * math.cos(turn) + z * math.sin(turn), at[1] - x * math.sin(turn) + z * math.cos(turn)


def check(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None, report: Any, pieces: list[Any],
          sites: dict[str, Any], reworked: Any = ()) -> None:
    """离线查得出的错：名字、主体对不对、主体在不在、装没装、能不能装多个、占地、解锁。

    snapshot 是改动前的快照，方案要拆、要搬的建筑按期次看还在不在；reworked 是工单里已经发出过的编号。
    """
    upgrades, settings = plan.get("building_upgrades") or [], plan.get("building_settings") or []
    existing = [line for line in plan.get("transit") or [] if line.get("existing") is not None]
    if existing:
        _check_line_targets(plan, existing, snapshot, phase, report)
    if not (upgrades or settings):
        return
    import city_plan as cp  # 放在这里：city_plan 也要用本模块
    import plan_rework
    block = snapshot.get("buildings")
    if not isinstance(block, dict) or not isinstance(block.get("buildings"), list):
        report.error("DATA_MISSING", "快照缺建筑清单，认不出加建件和设施开关的主体", field="snapshot.buildings")
        return
    standing = cp._buildings(snapshot)

    def judge(no: int) -> Any:
        return cp._judge(report, phase, no)

    # (预制件, 坐标, 拆在什么时候, 编号)。搬迁到期末才拆旧的，记成那一期再加 0.5：同期装件时还在，改开关（排在期末）时已经不在。
    torn = [(old["prefab"].casefold(), tuple(old["at"]), when + 0.5 * at_end, name) for old, when, at_end, name in plan_rework.torn_buildings(plan)]
    done = {plan_rework.parent(name) for name in reworked}

    def until(prefab: Any, at: Any, since: float = -math.inf) -> float:
        """这座建筑到什么时候拆；不拆是 inf。since 是方案自己放它的分期。"""
        reach = 1.0 if since == -math.inf else cp.SAME_BUILDING_M
        return min((when for name, spot, when, _ in torn if name == str(prefab).casefold() and when > since and dist(spot, tuple(at)) <= reach),
                   default=math.inf)

    ends = {n: until(item.get("prefab"), box[0]) for n, (item, box) in enumerate(standing)}
    lasts = {f["id"]: until(f.get("prefab"), sites[f["id"]].at, f["phase"]) for f in plan.get("facilities", []) if f["id"] in sites}

    def find_host(ref: dict[str, Any], no: float, reach: float = HOST_MATCH_M) -> tuple[Any, float, Any, float] | None:
        """(坐标, 朝向, 占地框, 到什么时候拆)：先认现场建筑（reach 米内），再认方案里同期或更早要建的设施。"""
        near = [(dist(tuple(ref["at"]), box[0]), n) for n, (item, box) in enumerate(standing)
                if str(item.get("prefab")).casefold() == ref["prefab"].casefold() and no < ends[n]]
        if near and min(near)[0] <= reach:
            item, box = standing[min(near)[1]]
            return box[0], float(item.get("facingDegrees") or 0), box, ends[min(near)[1]]
        for f in plan.get("facilities", []):
            if f["phase"] <= no < lasts.get(f["id"], -math.inf) and str(f.get("prefab")).casefold() == ref["prefab"].casefold() \
                    and dist(tuple(ref["at"]), sites[f["id"]].at) <= HOST_MATCH_M:
                return sites[f["id"]].at, sites[f["id"]].rotation, cp._lot_box(f, sites[f["id"]]), lasts[f["id"]]
        return None

    def taken(ref: dict[str, Any], no: float, reach: float = HOST_MATCH_M) -> bool:
        """主体后来已经拆掉或搬走了（工单发过）：前面这条算被接管，不再查。"""
        return any(name in done and when > no and prefab == ref["prefab"].casefold() and dist(at, tuple(ref["at"])) <= reach
                   for prefab, at, when, name in torn)

    widths, now = cp._fact_widths(snapshot), cp._existing_roads(snapshot) or []

    @functools.cache
    def roads_at(end: float) -> list[dict[str, Any]]:
        """主体拆掉以前的现状道路：再往后的改建和它无关。"""
        return cp.after_roadworks(plan, now, None if end == math.inf else math.ceil(end) - 1)

    def strips(no: int, end: float) -> Any:
        """(编号, 分期, 中线取样, 半宽)：现状道路，和加建件那一期之后也算上的全部新路、新轨，到主体拆掉为止。"""
        for road in roads_at(end):
            half = (cp._road_width(plan, widths, str(road.get("prefab"))) or 16.0) / 2
            yield "现状道路", no, [p for p, _ in cp._samples(cp._road_points(road), 2.0)], half
        for piece in pieces:
            if piece.net not in ("road", "track") or piece.phase >= end:
                continue
            half = (cp._road_width(plan, widths, piece.prefab) or 8.0) / 2
            spots = [p for p, f in cp._samples(piece.points, 2.0) if abs(piece.elevation(f)) < cp.LEVEL_GAP_M]
            yield piece.source, max(no, piece.phase), spots, half

    placed: list[tuple[str, int, Any, float]] = []  # 本方案里前面已经放下的加建件占地，和主体到什么时候拆
    added: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for item in sorted(upgrades, key=lambda u: (u["phase"], action(u) != "remove")):
        item_id, no, ref = item["id"], item["phase"], item["host"]
        bad = judge(no)
        row = catalog().get(item["upgrade"].casefold())
        if row is None:
            bad("UPGRADE_UNKNOWN", f"{item_id}：加建件目录里没有 {item['upgrade']}，核对预制件名", [item_id], no)
            continue
        if ref["prefab"].casefold() not in {h.casefold() for h in row["hosts"]}:
            bad("UPGRADE_HOST_MISMATCH", f"{item_id}：{row['name']} 装不到 {ref['prefab']} 上，只能装在 "
                f"{'、'.join(row['hosts']) or '（目录没有登记主体）'}", [item_id], no)
            continue
        if row["kind"] == "net":
            bad("UPGRADE_UNSUPPORTED", f"{item_id}：{row['name']} 是网络类加建件（栈桥、油管），桥装不了", [item_id], no)
            continue
        host = find_host(ref, no)
        if host is None:
            if taken(ref, no):
                continue
            bad("BUILDING_NOT_FOUND", f"{item_id}：{ref['at']} 附近 {HOST_MATCH_M:.0f} m 内没有 {ref['prefab']}，"
                "方案里同期或更早也没有放它", [item_id], no)
            continue
        at, facing, host_box, end = host
        same = [(u, i) for u, i in added.get(row["name"], []) if _same_place(u, ref)]
        if action(item) == "remove":
            if cp.is_protected(ref["prefab"]) or cp.is_protected(row["name"]):
                report.error("DEMOLISH_PROTECTED", f"{item_id}：地图自带的遗迹和地标不拆", [item_id], no)
            reach = math.hypot(host_box[2], host_box[3]) + row.get("max_m", 0) + math.hypot(*row.get("lot_m") or (0, 0))
            if row["kind"] == "lot" and not same and not any(
                    str(b.get("prefab")).casefold() == row["name"].casefold() and dist(box[0], at) <= reach for b, box in standing):
                report.warn("UPGRADE_NOT_FOUND", f"{item_id}：快照里这座主体旁没有 {row['name']}；施工时现场没装会停",
                            [item_id], no)
            added.get(row["name"], [])[:] =[(u, i) for u, i in added.get(row["name"], []) if not _same_place(u, ref)]
            continue
        if same and row["one"]:
            bad("UPGRADE_DUPLICATE", f"{item_id}：{row['name']} 每座主体只能装一个，{same[0][1]} 已经给它装过", [item_id, same[0][1]], no)
        added.setdefault(row["name"], []).append((ref, item_id))
        info = (plan.get("prefabs") or {}).get(row["name"])
        if isinstance(info, dict) and info.get("locked") is True:
            report.warn("UPGRADE_LOCKED", f"{item_id}：{row['name']} 尚未解锁，施工到这一期前须解锁", [item_id], no)
        elif row.get("unlock") and not isinstance(info, dict):
            report.warn("UPGRADE_LOCK_UNVERIFIED", f"{item_id}：{row['name']} 有解锁条件，离线判不出本城解没解锁；"
                        "施工时以 /buildings/upgrades 为准", [item_id], no)
        if row["kind"] == "extension":
            if item.get("offset") is not None or item.get("rotation") is not None:
                bad("BAD_FIELD", f"{item_id}：{row['name']} 位置固定，不写 offset 和 rotation", [item_id], no)
            continue
        if item.get("offset") is None:
            bad("BAD_FIELD", f"{item_id}：{row['name']} 要另外占地，须写 offset（主体本地坐标 [右, 前]，米）", [item_id], no)
            continue
        spot = world(at, facing, item["offset"])
        reach = math.hypot(*row["lot_m"]) / 2 + math.hypot(host_box[2], host_box[3]) + row.get("max_m", 0)
        if row["one"] and any(str(b.get("prefab")).casefold() == row["name"].casefold() and dist(box[0], at) <= reach
                              for b, box in standing):
            report.warn("UPGRADE_INSTALLED", f"{item_id}：快照里这座主体旁已经有 {row['name']}；施工时按现场已装清单核对，"
                        "位置对得上 offset 才记完成，对不上停 UPGRADE_ELSEWHERE", [item_id], no)
            continue
        box = cp._box(spot, (facing + (item.get("rotation") or 0)) % 360, *row["lot_m"])
        circle = math.hypot(box[2], box[3])
        for name, at_no, spots, half in strips(no, end):
            if any(dist(p, spot) < circle + half and cp._point_gap(box, p) < half - 0.5 for p in spots):
                judge(at_no)("UPGRADE_OVERLAP", f"{item_id}：{row['name']} 的占地压在道路或轨道上（{name}），改 offset", [item_id], at_no)
                break
        if cp._overlaps(box, host_box):
            report.warn("UPGRADE_ON_HOST", f"{item_id}：按 offset 算出的占地和主体重叠，游戏多半不收；对照候选落点核对",
                        [item_id], no)
        for other, at_no, theirs, last in [*((f["id"], f["phase"], cp._lot_box(f, sites[f["id"]]), lasts[f["id"]]) for f in plan.get("facilities", [])
                                       if f["id"] in sites and f["place"] != "stop"
                                       and not _same_place({"prefab": str(f.get("prefab")), "at": list(sites[f["id"]].at)}, ref)),
                                     *placed]:
            if at_no < end and no < last and cp._overlaps(box, theirs):
                judge(max(no, at_no))("UPGRADE_OVERLAP", f"{item_id}：{row['name']} 的占地压在 {other} 上", [item_id, other],
                                      max(no, at_no))
        for n, (building, theirs) in enumerate(standing):
            prefab = str(building.get("prefab"))
            if no >= ends[n] or dist(theirs[0], at) <= 1.0 or prefab.casefold() == row["name"].casefold() or not cp._overlaps(box, theirs):
                continue
            where = f"{prefab}（{theirs[0][0]:.0f}, {theirs[0][1]:.0f}）"
            if cp.is_protected(prefab):
                bad("UPGRADE_OVERLAP", f"{item_id}：占地压在地图自带的 {where} 上，改 offset", [item_id], no)
            elif building.get("kind") in cp.GROWABLE_KINDS:
                report.warn("UPGRADE_RAZES_GROWABLE", f"{item_id}：占地上有自长建筑 {where}，施工时照拆", [item_id], no)
            elif ends[n] < math.inf:
                bad("DEPENDS_ON_LATER_PHASE", f"第 {no} 期的 {item_id} 占地压在第 {int(ends[n])} 期{'末' if ends[n] % 1 else ''}才拆的 {where} 上；"
                    "放到它拆掉以后的分期，或改 offset", [item_id], no)
            else:
                bad("UPGRADE_OVERLAP", f"{item_id}：占地压在现有设施 {where} 上，改 offset", [item_id], no)
        placed.append((item_id, no, box, end))

    for item in settings:
        item_id, no, ref = item["id"], item["phase"], item["target"]
        bad = judge(no)
        if find_host(ref, no + 0.5, TARGET_MATCH_M) is None and not taken(ref, no + 0.5, TARGET_MATCH_M):
            bad("BUILDING_NOT_FOUND", f"{item_id}：{ref['at']} 处（现有建筑按 {TARGET_MATCH_M:.0f} m、本方案新放的按 "
                f"{HOST_MATCH_M:.0f} m 认）没有 {ref['prefab']}；坐标照抄快照", [item_id], no)
        if part := item.get("upgrade"):
            row = catalog().get(part.casefold())
            if row is None or ref["prefab"].casefold() not in {h.casefold() for h in row["hosts"]}:
                bad("UPGRADE_HOST_MISMATCH", f"{item_id}：{part} 不是 {ref['prefab']} 的加建件", [item_id], no)
        if item.get("historical") is not None and any(
                str(b.get("prefab")).casefold() == ref["prefab"].casefold() and dist(box[0], tuple(ref["at"])) <= TARGET_MATCH_M
                and b.get("kind") not in cp.GROWABLE_KINDS for b, box in standing):
            bad("BAD_FIELD", f"{item_id}：历史锁定只用于划区长出来的建筑，{ref['prefab']} 不是", [item_id], no)
        known = {d["id"] for d in plan.get("districts", [])}
        if names := [n for n in item.get("service_districts") or [] if n not in known]:
            report.warn("DISTRICT_NAMES_UNVERIFIED", f"{item_id}：快照里没有行政区名字，{'、'.join(names)} 施工时按现场名字核对",
                        [item_id], no)


def _check_line_targets(plan: dict[str, Any], items: list[dict[str, Any]], snapshot: dict[str, Any], phase: int | None,
                        report: Any) -> None:
    import city_plan as cp
    block = snapshot.get("transit_lines")
    listed = block.get("lines") if isinstance(block, dict) else None
    if not isinstance(listed, list):
        report.error("DATA_MISSING", "快照缺线路清单，认不出要改的已有线路", field="snapshot.transit_lines")
        return
    for line in items:
        item_id, no, name = line["id"], line["phase"], line["existing"]
        count = sum(x.get("name") == name and x.get("type") == line["type"]
                    and ("isCargo" not in x or bool(x["isCargo"]) == bool(line.get("cargo"))) for x in listed)
        planned = any(o.get("existing") is None and o["phase"] < no and (o["type"], o.get("name") or o["id"]) == (line["type"], name)
                      for o in plan.get("transit", []))
        if count > 1:
            cp._judge(report, phase, no)("AMBIGUOUS_TARGET", f"{item_id}：现场有 {count} 条叫 {name} 的 {line['type']} 线，"
                                         "先在游戏里改名分清", [item_id], no)
        elif not count and not planned:
            cp._judge(report, phase, no)("TARGET_NOT_FOUND", f"{item_id}：快照里没有 {line['type']} 线 {name}，"
                                         "更早分期也没有建它", [item_id], no)


# ------------------------------------------------------------------ 展开

def upgrade_steps(item: dict[str, Any]) -> dict[str, Any]:
    host = {"prefab": item["host"]["prefab"], "at": [round(float(v), 2) for v in item["host"]["at"]]}
    row = catalog().get(item["upgrade"].casefold()) or {}
    expect = {"host": host, "upgrade": item["upgrade"],
              **{key: item[key] for key in ("offset", "rotation") if item.get(key) is not None}}
    base = {"op_id": item["id"], "source": item["id"]}
    if action(item) == "remove":
        return {**base, "route": "/build/building-upgrade/remove", "params": {},
                "expect": {"kind": "building_upgrade_removed", **expect}}
    return {**base, "route": "/build/building-upgrade", "params": {"upgrade": item["upgrade"]},
            "expect": {"kind": "building_upgrade", **expect, "one": bool(row.get("one"))},
            "resolve": {"kind": "building_host"}}


def setting_steps(plan: dict[str, Any], item: dict[str, Any], sites: dict[str, Any]) -> list[dict[str, Any]]:
    """每一项一步。placed：对象是本方案放的设施，认它时按 HOST_MATCH_M。"""
    target = {"prefab": item["target"]["prefab"], "at": [round(float(v), 2) for v in item["target"]["at"]]}
    placed = any(f["phase"] <= item["phase"] and f["id"] in sites
                 and _same_place({"prefab": str(f.get("prefab")), "at": list(sites[f["id"]].at)}, target)
                 for f in plan.get("facilities", []))
    base = {"target": target, **({"upgrade": item["upgrade"]} if item.get("upgrade") else {}),
            **({"placed": True} if placed else {})}
    out = []
    for field in SETTING_FIELDS:
        value = item.get(field)
        if value is None:
            continue
        if field in OPTION_FIELDS:
            route = "/buildings/policies/set"
            expect = {"kind": "building_option", **base, "option": OPTION_FIELDS[field], "active": bool(value),
                      **({"adjustment": value} if field == "parking_fee" and value else {})}
        elif field == "historical":
            route, expect = "/buildings/historical/set", {"kind": "building_historical", **base, "historical": value}
        else:
            planned = {d["id"]: d for d in plan.get("districts", []) if not d.get("existing")}
            route = "/buildings/service-districts/set"
            expect = {"kind": "building_districts", **base, "districts": [
                {"id": name, "polygon": planned[name]["polygon"]} if name in planned else {"name": name} for name in value]}
        out.append({"op_id": f"{item['id']}#{field}", "source": item["id"], "route": route, "params": {}, "expect": expect})
    return out


def line_steps(line: dict[str, Any]) -> list[dict[str, Any]]:
    """已有线路只出设置步骤。"""
    out = []
    for field in LINE_FIELDS:
        if line.get(field) is None:
            continue
        expect = {"kind": "line_setting", "type": line["type"], "name": line["existing"], "setting": field,
                  "value": line[field], "existing": True, **({"cargo": True} if line.get("cargo") else {})}
        if field == "vehicle" and line.get("carriage"):
            expect["carriage"] = line["carriage"]
        route = "/transit/lines/vehicles/set" if field == "vehicle" else "/transit/lines/policies/set"
        out.append({"op_id": f"{line['id']}#{field}", "source": line["id"], "route": route, "params": {}, "expect": expect})
    return out


# ------------------------------------------------------------------ 现场

def _need(site: Any, kind: str) -> None:
    if not site.capable(CAPABILITY[kind]):
        raise Halt("BRIDGE_UNSUPPORTED", f"现装桥没有 {CAPABILITY[kind]} 能力，这一步没有做；换桥后再运行")


def _locate(site: Any, ref: dict[str, Any], reach: float = HOST_MATCH_M) -> dict[str, Any] | None:
    found = site.buildings_at(ref["at"], ref["prefab"], reach)
    best = min(found, key=lambda b: dist((b["position"]["x"], b["position"]["z"]), tuple(ref["at"])), default=None)
    if best is None or dist((best["position"]["x"], best["position"]["z"]), tuple(ref["at"])) > reach:
        return None
    return best


def _require(site: Any, ref: dict[str, Any], reach: float = HOST_MATCH_M) -> dict[str, Any]:
    if (found := _locate(site, ref, reach)) is None:
        raise Halt("BUILDING_NOT_FOUND", f"现场 {ref['at']} 处 {reach:.0f} m 内没有 {ref['prefab']}，没有发")
    return found


def _xz_of(upgrade: dict[str, Any]) -> list[float] | None:
    at = upgrade.get("position")
    return [at["x"], at["z"]] if at else None


def _upgrades_of(site: Any, host: dict[str, Any]) -> dict[str, Any]:
    body = site.bridge.read("/buildings/upgrades", **host["entity"])
    if not isinstance(body.get("installed"), list) or not isinstance(body.get("available"), list):
        raise Halt("BRIDGE_READ_FAILED", {"path": "/buildings/upgrades", "body": body})
    return body


def _installed(body: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [u for u in body["installed"] if str(u.get("prefab")).casefold() == name.casefold()]


def _gap(upgrade: dict[str, Any], spot: tuple[float, float]) -> float:
    at = upgrade.get("position")
    return math.inf if not at else dist((at["x"], at["z"]), spot)


def _spot(host: dict[str, Any], offset: Any) -> tuple[float, float]:
    return world((host["position"]["x"], host["position"]["z"]), float(host.get("facingDegrees") or 0), offset)


def resolve_host(run: Any, step: dict[str, Any]) -> dict[str, Any]:
    """装加建件要看现场才知道的参数：主体编号、世界坐标和朝向；现场清单说装不了就停。"""
    expect = step["expect"]
    _need(run.site, expect["kind"])
    host = _require(run.site, expect["host"])
    body = _upgrades_of(run.site, host)
    name = expect["upgrade"]
    option = next((o for o in body["available"] if str(o.get("prefab")).casefold() == name.casefold()), None)
    if option is None or option.get("installable") is not True:
        why = "这座主体的可装清单里没有它" if option is None else option.get("reason")
        raise Halt("UPGRADE_REFUSED", f"{step['op_id']}：{name} 装不上（{why}），没有发")
    params: dict[str, Any] = dict(host["entity"])
    if option.get("placement") == "free":
        if "offset" not in expect:
            raise Halt("UPGRADE_NEEDS_OFFSET", {"message": f"{name} 要给位置，方案没写 offset",
                                                "candidates": option.get("candidatePositions")})
        x, z = _spot(host, expect["offset"])
        params.update(x=round(x, 2), z=round(z, 2),
                      rotation=round((float(host.get("facingDegrees") or 0) + expect.get("rotation", 0)) % 360, 2))
    elif "offset" in expect:
        raise Halt("UPGRADE_FIXED_POSITION", f"{step['op_id']}：现场说 {name} 位置固定，方案里的 offset 要去掉")
    if "sent_frame" not in step["result"]:  # 发送前就在的同名件，事后不算本步骤装偏
        step["result"]["installed_before"] = [_xz_of(u) for u in _installed(body, name)]
    return params


def find_upgrade(site: Any, step: dict[str, Any], expect: dict[str, Any]) -> str:
    _need(site, expect["kind"])
    host = _locate(site, expect["host"])
    if host is None:
        return "missing"
    mine = _installed(_upgrades_of(site, host), expect["upgrade"])
    before = step["result"].get("installed_before")
    if "offset" not in expect:
        if expect["one"]:
            return "built" if mine else "missing"
        return "built" if before is not None and len(mine) > len(before) else "missing"
    spot = _spot(host, expect["offset"])
    if any(_gap(u, spot) <= PLACED_MATCH_M for u in mine):
        return "built"
    if not expect["one"]:  # 可装多件：只看发出后新多出来的，发送前就在的、归别的步骤的不算
        others = [_spot(host, other["expect"]["offset"]) for other in site.order["steps"]
                  if other["op_id"] != step["op_id"] and other["expect"]["kind"] == "building_upgrade"
                  and "offset" in other["expect"] and other["expect"]["upgrade"].casefold() == expect["upgrade"].casefold()
                  and _same_place(other["expect"]["host"], expect["host"])]
        mine = [u for u in mine if "sent_frame" in step["result"] and _gap(u, spot) < HOST_MATCH_M
                and not any(at and _gap(u, at) <= SAME_UPGRADE_M for at in before or [])
                and not any(_gap(u, at) <= PLACED_MATCH_M for at in others)]
    if not mine:
        return "missing"
    step["result"]["installed_at"] = [_xz_of(u) for u in mine]
    return "deviated"


def elsewhere(step: dict[str, Any]) -> Exception:
    """现场那件不在批准的位置上：不记完成、不重装，写明实际位置。"""
    where = "、".join(f"（{x:.0f}, {z:.0f}）" for x, z in filter(None, step["result"].get("installed_at") or [])) or "未知位置"
    return Halt("UPGRADE_ELSEWHERE", f"{step['op_id']}：现场的 {step['expect']['upgrade']} 在 {where}，"
                                     f"不在批准的 offset {step['expect']['offset']} 处，没有发；认这一件就改 offset 重新报批，要搬就先拆")


def find_removed(site: Any, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
    _need(site, expect["kind"])
    host, record = _locate(site, expect["host"]), step["result"].get("removed")
    if host is None:
        return "built" if record else None
    mine = _installed(_upgrades_of(site, host), expect["upgrade"])
    if record is None:
        return "missing" if mine else None  # 本工单没拆过却找不到，可能名字写错
    at = record.get("position")
    still = any(u.get("entity") == record["entity"] or at and _gap(u, (at["x"], at["z"])) <= SAME_UPGRADE_M for u in mine)
    return "missing" if still else "built"


def _entity(site: Any, expect: dict[str, Any]) -> dict[str, Any] | None:
    """设施开关作用的实体：主体，或它名下那一个指定的加建件。认不出返回 None。"""
    host = _locate(site, expect["target"], _reach(expect))
    if host is None or "upgrade" not in expect:
        return host and host["entity"]
    _need(site, "building_upgrade")
    mine = _installed(_upgrades_of(site, host), expect["upgrade"])
    return mine[0]["entity"] if len(mine) == 1 else None


def _option(site: Any, expect: dict[str, Any], entity: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    body = site.bridge.read("/buildings/policies", **entity)
    rows = body.get("options") or []
    return next((o for o in rows if o.get("option") == expect["option"]), None), [o.get("option") for o in rows]


def _option_done(row: dict[str, Any], expect: dict[str, Any]) -> bool:
    return row.get("active") is expect["active"] and (
        "adjustment" not in expect or abs((row.get("adjustment") or 0) - expect["adjustment"]) < 0.5)


def find_option(site: Any, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
    _need(site, expect["kind"])
    if (entity := _entity(site, expect)) is None:
        return None
    row, _ = _option(site, expect, entity)
    return None if row is None else "built" if _option_done(row, expect) else "missing"


def _ref_of(entity: dict[str, Any]) -> str:
    return f"{entity['index']}:{entity['version']}"


def _wanted_districts(site: Any, expect: dict[str, Any]) -> list[str]:
    refs = []
    for district in expect["districts"]:
        if "polygon" in district:
            if (entity := site.district(district["polygon"])) is None:
                raise Halt("DISTRICT_NOT_FOUND", f"现场找不到方案里的行政区 {district['id']}，先建成它")
            refs.append(_ref_of(entity))
        else:
            found = site.districts_named(district["name"])
            if len(found) != 1:
                raise Halt("AMBIGUOUS_TARGET" if found else "DISTRICT_NOT_FOUND",
                           f"现场叫 {district['name']} 的行政区有 {len(found)} 个，没有设置服务范围")
            refs.append(found[0]["ref"])
    return refs


def _service(site: Any, entity: dict[str, Any]) -> dict[str, Any]:
    body = site.bridge.read("/buildings/service-districts", **entity)
    if body.get("supported") is not True:
        raise Halt("BUILDING_OPTION_UNSUPPORTED", "这座设施没有服务行政区的设置")
    return body


def find_districts(site: Any, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
    _need(site, expect["kind"])
    if (entity := _entity(site, expect)) is None:
        return None
    current = {_ref_of(d["entity"]) for d in _service(site, entity)["districts"]}
    return "built" if current == set(_wanted_districts(site, expect)) else "missing"


def find_historical(site: Any, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
    _need(site, expect["kind"])
    if (entity := _entity(site, expect)) is None:
        return None
    state = site.bridge.read("/buildings/policies", **entity).get("historical") or {}
    return None if "value" not in state else "built" if state["value"] is expect["historical"] else "missing"


def _dry(site: Any, route: str, params: dict[str, Any]) -> None:
    """发前让桥自己判一遍；没回 dryRun 回执的不敢再发。"""
    status, body = site.bridge.call("POST", route, {**params, "dryRun": True})
    if status != 200 or not isinstance(body, dict) or body.get("dryRun") is not True:
        raise Halt("PREVIEW_FAILED", {"path": route, "status": status, "body": body})
    if body.get("valid") is not True:
        raise Halt("BUILDING_SETTING_REFUSED", f"桥说不能这样改：{body.get('reason')}")


def prepare(site: Any, step: dict[str, Any]) -> tuple[Any, list[tuple[str, dict[str, Any]]]]:
    """发送前读现值并 dryRun。返回（现值, 要发的请求），已是目标时请求为空。"""
    expect, route = step["expect"], step["route"]
    kind = expect["kind"]
    _need(site, kind)
    if kind == "building_upgrade_removed":
        record = step["result"].get("removed")
        if record is not None and find_removed(site, step, expect) == "built":
            return record, []
        host = _require(site, expect["host"])
        mine = every = _installed(_upgrades_of(site, host), expect["upgrade"])
        if "offset" in expect:  # 写了 offset 就按位置认，只剩一件同名的也一样
            mine = [u for u in mine if _gap(u, _spot(host, expect["offset"])) <= PLACED_MATCH_M]
        aim = step["result"].get("aim") if step["attempts"] or step.get("was_sent") else None
        if aim:  # 发过拆除请求：只认那一次要拆的那件，不换一件拆
            at = aim.get("position")
            mine = [u for u in every if u.get("entity") == aim["entity"] or at and _gap(u, (at["x"], at["z"])) <= SAME_UPGRADE_M]
            if not mine:
                step["result"]["removed"] = aim
                return aim, []
        if not mine:
            where = "、".join(f"（{x:.0f}, {z:.0f}）" for x, z in filter(None, map(_xz_of, every)))
            raise Halt("UPGRADE_NOT_INSTALLED", f"现场这座主体{'的 offset 处' if where else ''}没有装 {expect['upgrade']}，"
                       f"本工单也没拆过它{f'；同名的在 {where}' if where else ''}；核对名字、offset 或改方案")
        if len(mine) > 1:
            raise Halt("AMBIGUOUS_TARGET", f"现场装了 {len(mine)} 件 {expect['upgrade']}，用 offset 指明拆哪件")
        if mine[0].get("enabled") is not False:
            check_reduction(site, host, step["op_id"], part=expect["upgrade"])
        params = dict(mine[0]["entity"])
        _dry(site, route, params)
        step["result"]["aim"] = {"entity": mine[0]["entity"], "prefab": mine[0]["prefab"],
                                 "position": mine[0].get("position"), "host": host["entity"]}
        return step["result"]["aim"], [(route, params)]
    host = _require(site, expect["target"], _reach(expect))
    if (entity := _entity(site, expect)) is None:
        raise Halt("UPGRADE_NOT_INSTALLED", f"现场这座主体上认不出唯一的 {expect['upgrade']}，没有发")
    params: dict[str, Any] = dict(entity)
    if kind == "building_option":
        row, offered = _option(site, expect, entity)
        if row is None:
            raise Halt("BUILDING_OPTION_UNSUPPORTED",
                       f"这座设施没有 {expect['option']} 开关（有：{'、'.join(map(str, offered)) or '无'}）")
        before: Any = {"active": row.get("active"), "adjustment": row.get("adjustment")}
        if _option_done(row, expect):
            return before, []
        if expect["option"] == "outOfService" and expect["active"] is True:
            check_reduction(site, host, step["op_id"], part=expect.get("upgrade"))
        params.update(option=expect["option"], active=expect["active"])
        if "adjustment" in expect:
            params["adjustment"] = expect["adjustment"]
    elif kind == "building_districts":
        current = sorted(_ref_of(d["entity"]) for d in _service(site, entity)["districts"])
        wanted = _wanted_districts(site, expect)
        before = {"districts": current}
        if set(current) == set(wanted):
            return before, []
        params["districts"] = ",".join(wanted) or "none"
    else:
        state = site.bridge.read("/buildings/policies", **entity).get("historical") or {}
        if state.get("supported") is not True:
            raise Halt("BUILDING_OPTION_UNSUPPORTED", f"这座建筑不能做历史锁定：{state.get('reason')}")
        before = {"historical": state.get("value")}
        if state.get("value") is expect["historical"]:
            return before, []
        params["historical"] = expect["historical"]
    _dry(site, route, params)
    return before, [(route, params)]


def tia_rect(site: Any, expect: dict[str, Any]) -> tuple[float, float, float, float]:
    """加建件做 TIA 时要盖住的地块：现场主体的占地，加上加建件另占的地。读不到占地就停。"""
    import city_plan as cp
    host = _require(site, expect["host"])
    lot = host.get("lotMeters") or {}
    if not lot.get("width") or not lot.get("depth"):
        raise Halt("BRIDGE_READ_FAILED", {"path": "/city/buildings/near", "missing": "lotMeters", "prefab": host.get("prefab")})
    facing = float(host.get("facingDegrees") or 0)
    corners = cp._corners(cp._box((host["position"]["x"], host["position"]["z"]), facing, lot["width"], lot["depth"]))
    lot_m = (catalog().get(expect["upgrade"].casefold()) or {}).get("lot_m")
    if "offset" in expect and lot_m:
        turn = (facing + expect.get("rotation", 0)) % 360
        corners += cp._corners(cp._box(_spot(host, expect["offset"]), turn, *lot_m))
    return cp._bbox(corners)


# ------------------------------------------------------------------ 步骤之间

def waiting(order: dict[str, Any], step: dict[str, Any]) -> str | None:
    """本工单里要先做成的那一步：放主体、装要停用的加建件、建要指定的行政区。没有返回 None。"""
    expect = step["expect"]
    ref = expect.get("host") or expect.get("target")
    if expect["kind"] not in (*UPGRADE_KINDS, *SETTING_KINDS):
        return None
    for other in order["steps"]:
        theirs = other["expect"]
        if other is step or other["state"] == "ok":
            continue
        if theirs["kind"] == "building" and _same_place({"prefab": theirs["prefab"], "at": theirs["at"]}, ref) \
                or theirs["kind"] == "building_upgrade" and str(expect.get("upgrade")).casefold() == theirs["upgrade"].casefold() \
                and expect["kind"] == "building_option" and _same_place(theirs["host"], ref) \
                or theirs["kind"] == "building_upgrade_removed" and expect["kind"] == "building_upgrade" \
                and expect["upgrade"].casefold() == theirs["upgrade"].casefold() and _same_place(theirs["host"], ref) \
                or theirs["kind"] == "district" and any(d.get("polygon") and other["source"] == d["id"]
                                                        for d in expect.get("districts") or []):
            return other["op_id"]
    return None


def covers(later: dict[str, Any], step: dict[str, Any]) -> bool | None:
    """更晚分期做过的 later 是不是接管了 step；不归本模块判的返回 None。"""
    a, b = step["expect"], later["expect"]
    kind = a["kind"]
    if kind in UPGRADE_KINDS:  # 后期拆掉的不再要求装着；后期装回来的，前期的拆除不再做
        return b["kind"] == UPGRADE_KINDS[1 - UPGRADE_KINDS.index(kind)] and _takes_over(a, b)
    if kind in SETTING_KINDS:
        if b["kind"] == "building_upgrade_removed":
            return str(a.get("upgrade")).casefold() == b["upgrade"].casefold() and _same_place(a["target"], b["host"])
        return b["kind"] == kind and _same_place(a["target"], b["target"], max(_reach(a), _reach(b))) \
            and (a.get("upgrade"), a.get("option")) == (b.get("upgrade"), b.get("option"))
    if kind == "line_setting" and b["kind"] == "line_setting":
        return (a["type"], a["name"], a["setting"]) == (b["type"], b["name"], b["setting"])
    if kind == "district_policy" and b["kind"] == "district_policy":
        same = a.get("polygon") == b.get("polygon") if "polygon" in a else bool(set(a["names"]) & set(b.get("names") or []))
        return same and a["name"].casefold() == b["name"].casefold()
    if kind == "district_policy" and "names" in a:
        return b["kind"] == "district_removed" and b["name"] in a["names"]
    return None


def host_gone(site: Any, step: dict[str, Any]) -> dict[str, Any] | None:
    """主体已被更晚分期（或同期末的搬迁）拆掉时，返回做成的那一步拆除。旁边还有更近的同名建筑的不算。"""
    expect = step["expect"]
    if expect["kind"] not in (*UPGRADE_KINDS, *SETTING_KINDS):
        return None
    ref, reach = (expect["host"], HOST_MATCH_M) if "host" in expect else (expect["target"], _reach(expect))
    ours = [s for s in site.order["steps"] if s["expect"].get("relocation") and (s["state"] == "ok" or s["result"].get("gone"))]
    torn = [s for s in [*ours, *site.later()] if s["expect"]["kind"] == "removal" and s["expect"]["what"] == "building"
            and _same_place(s["expect"], ref, reach)]
    if not torn:
        return None
    last = min(torn, key=lambda s: dist(tuple(s["expect"]["at"]), tuple(ref["at"])))
    near = _locate(site, ref, reach)
    gap = math.inf if near is None else dist((near["position"]["x"], near["position"]["z"]), tuple(ref["at"]))
    return last if dist(tuple(last["expect"]["at"]), tuple(ref["at"])) < gap else None


# ------------------------------------------------------------------ 道路升级：后面分期拆掉（装回）的部分

def line_ends(expect: dict[str, Any], line: list[Any]) -> float:
    """升级步骤认路时两端的容差：方案新路的端点可能被吸到节点上，按吸附距离认，中段仍按 3 m。"""
    import city_plan as cp
    return max(cp.BUILT_OFFSET_M, min(cp.SNAP_M, cp.polyline_length(line) / 4)) if expect.get("loose") else cp.BUILT_OFFSET_M


def _sides(side: str, sign: int) -> set[str]:
    """方案线的左右换成现场路段自己的左右。"""
    both = ("left", "right")
    return set(both) if side == "both" else {side if sign > 0 else both[1 - both.index(side)]}


def road_groups(expect: dict[str, Any], road: dict[str, Any], sign: int,
                later: list[dict[str, Any]]) -> list[tuple[list[str], str]] | None:
    """后面分期反向做过的升级件从这段路上本步的要求里扣掉，按件名、左右、路段逐项扣。

    返回还归本步管的分组 (件名, 路段上的左右)，一组一次请求发得出；一项没扣返回 None。
    路段认法和后面那一步发送时相同（整段落在它的线上、预制件在它的清单里），它动不了的路段不扣。
    """
    import city_plan as cp
    general = set(cp.UPGRADE_GENERAL)  # 整段一位，不分左右
    owed = {name: {""} if name in general else _sides(expect["side"], sign) for name in expect["upgrades"]}
    whole = {name: set(sides) for name, sides in owed.items()}
    for step in later:
        b = step["expect"]
        if b["kind"] != "upgrade" or bool(b.get("remove")) == bool(expect.get("remove")) \
                or str(road.get("prefab")).casefold() not in {p.casefold() for p in b["prefabs"]}:
            continue
        line = cp._polyline(cp.points_path(b["path"]))
        theirs = cp.road_along(line, cp._road_points(road), cp.level_with(b.get("y"), road), line_ends(b, line))
        if not theirs:
            continue
        for name in set(owed) & set(b["upgrades"]):
            owed[name] -= {""} if name in general else _sides(b["side"], theirs)
    if owed == whole:
        return None
    by_side: dict[tuple[str, ...], list[str]] = {}
    for name, sides in owed.items():
        if sides and name not in general:
            by_side.setdefault(tuple(sorted(sides)), []).append(name)
    groups = [(names, "both" if len(sides) == 2 else sides[0]) for sides, names in by_side.items()]
    if rest := [name for name in expect["upgrades"] if name in general and owed[name]]:
        names, side = groups[0] if groups else ([], "both")  # 整段件不看左右，跟第一组一起发
        groups[:1] = [([name for name in expect["upgrades"] if name in names or name in rest], side)]
    return groups
