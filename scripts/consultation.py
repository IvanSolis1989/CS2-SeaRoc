#!/usr/bin/env python3
"""consultation.py — 大规模新期登记批准前，核对对口规划局有没有按自己的分册会诊过。

编过就算会诊过：plan_parts.py merge 在 <proposal_id>.parts/merges.jsonl 里记下哪次派单编了什么。某局在某期有编的内容（方案里还看得到），
那次派单的角色对得上、又打开过它绑定的分册（docs/agents/REGISTRY.json 的 book），这一期就不用它再交条目。
没编过、又要请的局才写条目，记录放在方案旁边：<目录>/plans/<proposal_id>.consultation.json。条目里写至少两条依据：分册小节号，加该节里的
一句原文。脚本到那一节里找这句话，找不到就不算查过。每个局还要写 agent_id（派单时返回的编号），
脚本到本机的派单记录里核对两件事：派出去的是不是这个角色，它的工具结果里有没有出现过这句原文。
Claude Code、Codex、OpenCode 的记录都认，编号写法见 agent_runs.py；记录读不出来时报“找不到派单记录”，不放行。
市长意向书（mayor_brief.py，<proposal_id>.brief.json）里要市长定、而分期要用到的重大事项，当场并进同样的市长事项：
state“等答复”加 hold 扣住相关项目；市长答了以后按 release 放行或继续扣。没有意向书的方案不受影响。
合并以后不经 merge 改过的期（主控裁剪、后处理脚本，包括把条目挪到别的期），同样在 changes_since 里写改了什么、请谁复看过。
分块改过又合并、认不出派单的，不盖掉原来认出的派单，该期也在 changes_since 里写。
某局编过某期以后，别的局又往这一期并进新内容，不回头再请它：局与局对不对得上由方案审核员核。
分块里的 tia（车站、码头、机场、货运站、大学、大医院要不要做 TIA 的认定）由 merge 并进记录的 "tia"，一座设施一行，连同局名、派单编号、时间和设施的内容指纹；
哪些算数见 tia_rulings，施工程序只放行算数的“不适用”。写法见 docs/tia-admission.md。
分块里的 mayor（要市长定的事）由 merge 并进记录（"from": "part"），和条件一样核对；分块改版、删掉都不撤销，了结在记录里写。
会诊改完以后先过方案审核员（review），再过红队（redteam），两份报告都要写 agent_id，阻断项和 P0 清零才行。
同一份方案陆续加新期，条目和两份报告都按 phases 追加，旧的留着不动。

哪些期要会诊：本次登记的分期里，没开工的合起来新划区 20 ha 以上、新路 3 km 以上，或含快速路、匝道、立交、轨道、高密分区。
已开工的各期不追溯，按工单里的步骤和方案对得上来认；用零散工单建的没有工单文件，给出 --base（上次批准的方案原件），
内容逐字没变的也不追溯。市长明确免会诊的，由 city_plan.py approve --without-consultation 写原话。
登记时把批过的各期内容指纹记进批准文件（approved_phases），原样重登、续登记和以后改版时没动过的分期不再会诊。
没到门槛就登记的分期另记在 below_threshold，开工前和以后的新期合起来算门槛，免得逐期分开登记绕过会诊。

条件了没了结只看 state，不看 resolved 里写了什么。每条 conditions 除 text、resolved 外写：
  "state": "已处理"      和市长无关，已经办了
           "已答复"      加 "quote": 市长原话, "date": "YYYY-MM-DD", "release": true（同意，可以建）或 false（不同意，还要写 hold）
           "等答复"      要扣住项目才能登记："hold": ["zones:43", "F-WWT"]（整类加期号，或方案里的编号）
           "未到时候"    加 "until": 期号或期号列表；登记其中任一期时必须改成已答复，或等答复加 hold
           "不用问"      加 "reason"
  原文、问题（ask）、处理栏（resolved）里任一处出现“市长”，写已处理或不用问的都要写 reason，清单里照样列出。
  一条里混着几件事的，写 "parts": [{"text": …, "state": …}, …]，逐项记，任一项没了结就不算了结。
  给市长看的短问题写 "ask"，不定的后果写 "effect"，都可省。
按总授权代办的已答复再加 "delegation": "x-delegation.md"：quote 要和那份委托书里某段“市长原话「…」”整句一致；
委托书要是本方案（或总案号）的，或写着同一存档。退界和委托书不许代办的事项只认市长本人答复。
市长事项和“应请哪些局”分开核对：不分大小期、不分局，覆盖本次新期的都查；免会诊也照查。
扣住的步骤 plan_executor.py 不发，只靠扣着的路供路的分区、路口、加宽、升级和开采区跟着扣；快速路、匝道和立交同一期的要整组扣。
扣着的只有带原话的 release=true 能放行：批准文件记过的扣留，方案改版后对还在的编号照样有效。
风向没对过表时，污染源离住宅、学校、医院不足 1000 m 的期由程序列为要市长定的事：template 在记录的 setbacks 里建条目
（{"phases": [43], "nearest_m": 508, "text": …, "state": "等答复"}），只能填已答复，或等答复加扣住冲突一侧的 hold。

用法
  consultation.py template --plan P --phases 27 28 … [--snapshot S]   生成或补全记录：要请哪些局、为什么、各期内容指纹。已填的内容不动
  consultation.py check --plan P --phases 27 28 … [--base 上次批准的方案] [--snapshot S]   核对记录，列出还缺什么
  consultation.py pending --plan P [--phases …] [--snapshot S]   给市长看的清单：没答复的、扣着的、要核一下的
不给 --snapshot，或快照的气象读数没对过表，一律按风向未知算。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable

import agent_runs
import plan_buildings
import plan_rework
from _common import dump_json, identity_of, load_json
from gap_fill import PREFABS

ROOT = Path(__file__).resolve().parents[1]
MAJOR_ZONE_HA, MAJOR_ROAD_KM = 20.0, 3.0  # 项目初值，待市长确认
LARGE_PLAN_HA = 100.0  # 全案分区到这么大算大范围总规（约 2.6 个地块）：city_plan 据此要求写资源用法，这里据此点名旅游局
MERGE_LOG = "merges.jsonl"  # 在分块目录里，只追加
MIN_BASIS, MIN_QUOTE = 2, 12  # 每个局至少几条依据；一句原文至少多少字，不计空白和标记
VERDICTS = ("同意", "有条件同意", "反对")
# 会诊之后的两道审：记录里的键 → （角色，叫法，必须清零的字段，叫法）
CHECKS = {"review": ("plan-reviewer", "方案审核", "blockers", "阻断项"), "redteam": ("redteam-auditor", "红队压测", "p0", "P0")}
RAIL = re.compile(r"^(subway|metro|tram|train|rail)")
RAIL_LINES = ("tram", "metro", "subway", "train")  # removals 里算轨道的线路类型
PORT = re.compile(r"airport|airfield|harbou?r|ferry|seaport|cruise", re.I)
TOURISM = re.compile(r"hotel|resort|tourist|marina", re.I)
POLLUTION = re.compile(r"pollution|combustion|heavy traffic|garbage|recycl|sound|noise", re.I)  # 污染类全城政策
STATES = ("已处理", "已答复", "等答复", "未到时候", "不用问")
# 只用来要求“写成和市长无关的交代理由”，条件了没了结仍看 state
MAYOR_WORDS = re.compile(r"市长|T0(?!\d)|人类|用户(?:定|批|拍板|审批|决定|同意|确认)")
# 委托书不许代办的事项（退界，加 AGENTS.md「市长委托」列的）；沾边就要问市长本人
NOT_DELEGABLE = re.compile(r"退界|TIA|签字|拆[^，。；]{0,8}(?:遗迹|奇石|地标|关键设施)|(?:遗迹|奇石|地标|关键设施)[^，。；]{0,8}拆|"
                           r"(?:取消|改走)[^，。；]{0,8}(?:高速|主干)|(?:高速|主干路?)[^，。；]{0,8}(?:取消|改走)|"
                           r"其他存档|换\s*DLL|提交[、和并]?推送|\bgit\b|T0\s*(?:事项|审批)")
# 明显不是市长说的话：以处理说法开头的整句，和占位符。初值，待市长确认
HANDLING = ("已列", "已告知", "已上报", "已请示", "已报", "已答复", "已处理", "待答复", "待回复", "待确认", "待批", "待定",
            "未答", "未回", "未定", "还没", "还未", "暂未", "尚未", "尚无", "没有回", "等答复", "等回复", "默认")
PLACEHOLDERS = ("todo", "tbd", "无", "略", "暂无", "none", "null")
HOLD_KINDS = {"links": "道路", "grids": "路网", "facilities": "设施", "transit": "线路", "zones": "分区", "districts": "行政区",
              "extractions": "开采区", "widens": "进口加宽", "junctions": "路口", "settings": "设置", "removals": "删除项",
              "tiles": "买地", "roadworks": "道路改建", "upgrades": "道路升级", "dezones": "退区", "relocations": "搬迁",
              "roundabouts": "环岛", "building_upgrades": "设施加建件", "building_settings": "设施开关"}
BUREAUS = {f"{key}-agent": name for key, name in (
    ("road-network", "路网局"), ("transit-rail", "轨交公交局"), ("active-parking", "慢行停车局"), ("freight-logistics", "货运局"),
    ("landuse-housing", "用地住房局"), ("economy-fiscal", "经济财政局"), ("utilities-grid", "市政局"), ("public-services", "公服局"),
    ("eco-resilience", "生态局"), ("urban-design-perf", "城市设计局"), ("industry-resources", "产业局"), ("tourism-leisure", "旅游局"),
    ("public-safety", "公安应急局"), ("aviation-maritime", "航空水运局"), ("traffic-control", "交通组织局"))}


def _items(plan: dict[str, Any], phases: set[int]) -> dict[str, list[dict[str, Any]]]:
    plan = plan_rework.raw(plan)  # 指纹和归属按方案原文算
    items = {key: [item for item in plan.get(key) or [] if item.get("phase") in phases]
             for key in ("links", "grids", "facilities", "transit", "zones", "districts")}
    # 下面几类只在有的时候才进：phase_digest 取这份内容，多一个空键会让批过的老分期被当成新的。
    for key in ("extractions", "widens", "junctions", "settings", "removals", "tiles", "roadworks", "upgrades", "dezones",
                "relocations", "roundabouts", "building_upgrades", "building_settings"):
        if found := [item for item in plan.get(key) or [] if item.get("phase") in phases]:
            items[key] = found
    return items


def _zone_ha(zones: list[dict[str, Any]]) -> float:
    def area(zone: dict[str, Any]) -> float:
        x0, z0, x1, z1 = zone.get("rect") or (0, 0, 0, 0)
        return abs((x1 - x0) * (z1 - z0))
    return sum(map(area, zones)) / 1e4


def _road_km(plan: dict[str, Any], items: dict[str, list[dict[str, Any]]]) -> float:
    nodes = {node["id"]: (node["x"], node["z"]) for node in plan.get("nodes") or []}
    links = sum(math.dist(nodes[link["from"]], nodes[link["to"]]) for link in items["links"]
                if link.get("net") == "road" and link.get("from") in nodes and link.get("to") in nodes)
    grids = sum(len(g["xs"]) * (max(g["zs"]) - min(g["zs"])) + len(g["zs"]) * (max(g["xs"]) - min(g["xs"])) for g in items["grids"])
    return (links + grids) / 1000


def phase_digest(plan: dict[str, Any], no: int) -> str:
    """一期内容的指纹，连同它用到的节点坐标；别的期改了不影响它。"""
    # 条目和节点按编号排：方案里的先后顺序不是内容。
    plan = plan_rework.raw(plan)
    items = {key: sorted(group, key=lambda item: str(item.get("id"))) for key, group in _items(plan, {no}).items()}
    used = {link.get(end) for link in items["links"] for end in ("from", "to")}
    nodes = sorted((node for node in plan.get("nodes") or [] if node["id"] in used), key=lambda node: str(node["id"]))
    text = json.dumps([items, nodes], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ TIA 适用性认定

TIA_RESULTS = ("NOT_APPLICABLE", "APPLICABLE")


RIDE = r"(bus|tram|subway|metro|train|rail(way|road)?|monorail)"
STATION = re.compile(rf"({RIDE}|transport)[\w .-]*(station|terminal|hub)|{PORT.pattern}", re.I)
CAMPUS = re.compile(r"university|college|hospital", re.I)  # 读数缺了也认得出
DEPOT = re.compile(r"depot|yard|garage|maintenance|workshop", re.I)


def _is_station(facility: dict[str, Any], stops: set[str], depots: set[str]) -> bool:
    """车站、码头、机场、货运站。先看预制件，它决定建出来的是什么；类别、线路停不停、是不是哪条线的车辆段都是方案里自己填的，
    只能多认，不能免掉。"""
    service, prefab = str(facility.get("service")), str(facility.get("prefab"))
    if facility["place"] == "interchange":
        return False
    if STATION.search(prefab) and not DEPOT.search(prefab):
        return True
    if facility["place"] == "stop":
        return False
    if facility["id"] in stops:
        return True
    return not (facility["id"] in depots or DEPOT.search(service) or DEPOT.search(prefab)) and bool(
        STATION.search(service) or re.fullmatch(rf"({RIDE}|transit)(_\w+)?", service, re.I))


def _with_moves(plan: dict[str, Any]) -> dict[str, Any]:
    """搬迁的新址也是要建的设施，编号同搬迁条目。格式不过的方案原样返回，由校验去报。"""
    if not plan.get("relocations") or "_expanded" in plan:
        return plan
    from city_plan import _format_errors  # 放在这里：city_plan 也要用本模块
    return plan if _format_errors(plan) else plan_rework.expanded(plan)


def tia_items(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """认定的对象 {编号: 按设施写法的一条}：设施，加上装到设施上的加建件（扩建）。

    加建件按主体认：主体是本方案的设施就沿用它的类别和位置，是现有建筑就按主体预制件名认。搬迁的新址也算设施。
    """
    plan = _with_moves(plan)
    facilities = plan.get("facilities") or []
    items = {f["id"]: f for f in facilities}
    roads: dict[str, Any] | None = None

    def stands_at(facility: dict[str, Any], at: Any) -> bool:
        nonlocal roads
        from city_plan import _site  # 放在这里：city_plan 也要用本模块
        roads = tia_roads(plan) if roads is None else roads
        try:
            spot = _site(plan, facility, roads).at
        except (KeyError, TypeError, ValueError):  # 这条设施写错了，由方案校验报；扩建按主体预制件名认
            return False
        return math.dist(spot, at) <= plan_buildings.HOST_MATCH_M

    for up in plan.get("building_upgrades") or []:
        if plan_buildings.action(up) != "add":
            continue
        prefab, at = up["host"]["prefab"], up["host"]["at"]
        planned = next((f for f in facilities if f["phase"] <= up["phase"]
                        and str(f.get("prefab")).casefold() == prefab.casefold() and stands_at(f, at)), None)
        items[up["id"]] = {**(planned or {"prefab": prefab, "place": "upgrade", "x": at[0], "z": at[1]}),
                           "id": up["id"], "phase": up["phase"], "host": planned and planned["id"],
                           "upgrade": up["upgrade"], "offset": up.get("offset"), "turn": up.get("rotation")}
    return items


def tia_owner(item: dict[str, Any]) -> str | None:
    """认定归哪个局。"""
    import plan_parts  # 放在这里：归属表在那里，plan_parts 也要用本模块
    if item.get("upgrade"):
        return plan_parts.owner("building_upgrades", {"host": {"prefab": item["prefab"]}})
    return plan_parts.owner("facilities", item)


def tia_facilities(plan: dict[str, Any], phase: int | None = None) -> list[str]:
    """要不要做 TIA 须由对口规划局认定的设施和扩建：车站、码头、机场、货运站、大学、大医院。给了 phase 只看那一期。"""
    plan = _with_moves(plan)
    lines = plan.get("transit") or []
    stops, depots = {ref for line in lines for ref in line["stops"]}, {line["depot"] for line in lines if line.get("depot")}
    large = []
    for item_id, f in tia_items(plan).items():
        host = f.get("host")  # 扩建本方案的车站时，停站表里写的是车站的编号
        duty = (plan.get("prefabs") or {}).get(f.get("prefab"), {}).get("service") or {}
        if phase in (None, f["phase"]) and (_is_station({**f, "id": host or item_id}, stops, depots)
                                            or CAMPUS.search(str(f.get("prefab"))) or (duty.get("educationLevel") or 0) >= 3
                                            or duty.get("patientCapacity") and f["prefab"] not in PREFABS["clinic"]):
            large.append(item_id)
    return large


def tia_rows(plan: dict[str, Any], plan_path: str | Path) -> list[dict[str, Any]]:
    file = record_path(plan, plan_path)
    return [row for row in _as_list(load_json(str(file)).get("tia") if file.is_file() else None) if isinstance(row, dict)]


def tia_due(plan: dict[str, Any], plan_path: str | Path, phases: Iterable[int]) -> list[str]:
    """这几期里没有有效认定就不能建的设施：按类别认出来的，加上登记里提到过的（认不出类别的也不漏）。"""
    plan = _with_moves(plan)
    wanted, noted = {*tia_facilities(plan)}, {row.get("facility") for row in tia_rows(plan, plan_path)}
    phases = set(phases)
    return [item for item, f in tia_items(plan).items() if f["phase"] in phases and (item in wanted or item in noted)]


def facility_digest(plan: dict[str, Any], facility: dict[str, Any], roads: dict[str, Any] | None = None) -> str:
    """认定所依据的设施内容：预制件、位置、朝向、挂的路（换路型或挪了线都算变）。只挪期次不算变。roads 是 tia_roads 的结果。"""
    keys = ("service", "prefab", "place", "x", "z", "rotation", "link", "side", "t")
    road = (tia_roads(plan) if roads is None else roads).get(facility.get("link"))
    content = [[facility.get(key) for key in keys], road and road[1:3]]
    if facility.get("upgrade"):  # 只有扩建多这一项，设施原有的指纹不变
        content.append([facility["upgrade"], facility.get("offset"), facility.get("turn")])
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tia_roads(plan: dict[str, Any]) -> dict[str, Any]:
    from city_plan import _roads_by_id  # 放在这里：city_plan 也要用本模块
    return _roads_by_id(plan, [])


def _recorded_at(row: dict[str, Any]) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(row.get("date")))
    except ValueError:
        return None
    return at if at.tzinfo is None and at <= datetime.now() else None


def tia_rulings(plan: dict[str, Any], plan_path: str | Path, ids: list[str],
                home: Path | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """（{编号: 按哪条登记放行}, {编号: 为什么还不能放行}）。只有对口局登记、认得出派单、设施没改过的“不适用”才放行。"""
    cleared: dict[str, str] = {}
    waiting: dict[str, str] = {}
    if not ids:
        return cleared, waiting
    plan = _with_moves(plan)
    rows = tia_rows(plan, plan_path)
    facilities, roads = tia_items(plan), tia_roads(plan)
    runs: dict[str, tuple[str, agent_runs.Calls] | None] = {}

    def judge(item: str, who: str | None) -> str:
        """不能放行的原因；放行返回空，依据写进 cleared。"""
        if who is None:
            return "归属表认不出该由哪个局认定，在 plan_parts.py 的归属表里加一行"
        given = [row for row in rows if row.get("facility") == item]
        mine = [row for row in given if row.get("agent") == who]
        if not mine:
            others = "、".join(sorted({str(row.get("agent")) for row in given}))
            return f"登记的是 {others}，不是对口局，不算；由 {who} 认定" if given else f"还没登记 TIA 认定，由 {who} 写进它的方案分块"
        times = [_recorded_at(row) for row in mine]
        newest = mine if None in times else [row for row, at in zip(mine, times) if at == max(times)]
        if len({str(row.get("result")) for row in newest}) > 1:
            return f"{who} 前后认定矛盾，分不出先后，须重新认定"
        row = newest[-1]
        if row.get("result") not in TIA_RESULTS or not _text(row.get("basis")) or _recorded_at(row) is None:
            return "登记的认定缺 result、basis 或日期，不算"
        if row.get("facility_sha256") != facility_digest(plan, facilities[item], roads):
            return f"认定以后设施改过（预制件、位置、朝向或挂的路），由 {who} 重新认定"
        if row["result"] == "APPLICABLE":
            return f"{who} 认定要做 TIA，须先取得 TIA 回执"
        agent_id = str(row.get("agent_id") or "")
        if agent_id not in runs:
            runs[agent_id] = agent_runs.read(agent_id, home) if agent_id else None
        run = runs[agent_id]
        if not run or run[0] != who:
            return (f"登记的派单 {agent_id} 实际派的是 {run[0]}，不算" if run else
                    f"认不出登记的派单{f' {agent_id}，本机找不到记录' if agent_id else ''}；重跑 merge，用 --agent-id 写明")
        if not agent_runs.worked_on(run[1], plan.get("proposal_id"), who):
            return f"登记的派单 {agent_id} 没写过也没 check 过 {who} 在本方案的分块，不算；重跑 merge，用 --agent-id 写明"
        cleared[item] = f"{who} 认定不用做 TIA：{row['basis'].strip()}（派单 {agent_id}，{str(row['date'])[:10]}）"
        return ""

    for item in ids:
        if why := judge(item, tia_owner(facilities[item])):
            waiting[item] = why
    return cleared, waiting


def by_reason(reasons: dict[str, str]) -> str:
    """{编号: 原因} 按原因合并成一句。"""
    groups: dict[str, list[str]] = {}
    for item, why in reasons.items():
        groups.setdefault(why, []).append(item)
    return "；".join(f"{'、'.join(ids)}：{why}" for why, ids in groups.items())


def started(plan: dict[str, Any], no: int, plan_path: str | Path) -> bool:
    """这一期是不是已经动工。方案改版后期号可能挪给别的内容，所以还要工单的步骤对得上这一期。"""
    file = Path(plan_path).resolve().parent.parent / "work-orders" / f"{plan.get('proposal_id')}-p{no}.json"
    if not file.is_file():
        return False
    steps = load_json(str(file)).get("steps") or []
    if not any(step.get("was_sent") or step.get("state") in ("ok", "sent", "unknown", "failed") for step in steps):
        return False
    sources = {step["source"] for step in steps if step.get("route") not in (None, "/sim/run")}
    ours = {item.get("id") for group in _items(plan, {no}).values() for item in group}
    kept = sum(source in ours or source.split("/")[0] in ours for source in sources)
    return kept >= 0.8 * len(sources)


def approval_of(plan: dict[str, Any], plan_path: str | Path) -> dict[str, Any]:
    file = Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.approval.json")
    return load_json(str(file)) if file.is_file() else {}


def approved_numbers(plan: dict[str, Any], plan_path: str | Path) -> set[int]:
    """批准文件里批过的所有期号，历次登记都算。"""
    approval = approval_of(plan, plan_path)
    return {no for r in (approval, *(approval.get("records") or [])) for no in r.get("phases") or []} \
        | {int(no) for no in approval.get("approved_phases") or {}}


def approved_digests(plan: dict[str, Any], plan_path: str | Path, base: dict[str, Any] | None = None) -> dict[str, str]:
    """批过的各期内容指纹：登记时记下的、同一版方案批过的、--base 里没改过的。"""
    from city_plan import plan_sha256  # 放在这里：city_plan 也要用本模块
    approval, sha = approval_of(plan, plan_path), plan_sha256(plan)
    digests = dict(approval.get("approved_phases") or {})
    same = [no for r in (approval, *(approval.get("records") or [])) if r.get("plan_sha256") == sha for no in r.get("phases") or []]
    same += [p["no"] for p in (base or {}).get("phases") or [] if phase_digest(base, p["no"]) == phase_digest(plan, p["no"])]
    digests.update({str(no): phase_digest(plan, no) for no in same})
    return digests


def fresh_phases(plan: dict[str, Any], phases: list[int], plan_path: str | Path, base: dict[str, Any] | None = None) -> list[int]:
    """要登记的分期里没开工、内容也没批过的那些，加上此前没到门槛就登记、还没开工的期。base 是不是原件由调用方核对。"""
    approved = approved_digests(plan, plan_path, base)
    fresh = {no for no in phases if approved.get(str(no)) != phase_digest(plan, no) and not started(plan, no, plan_path)}
    if fresh:
        small = approval_of(plan, plan_path).get("below_threshold") or {}
        owed = {int(no) for no, digest in small.items()
                if digest == phase_digest(plan, int(no)) and not started(plan, int(no), plan_path)} - fresh
        # 地铁以前不算轨道，批过的地铁期可能挂在这里：只因它才算大规模的，不重新追溯。
        metro = {no for no in owed if any(line.get("type") == "metro" and line.get("existing") is None
                                          for line in _items(plan, {no})["transit"])}
        total = _items(plan, fresh | owed)
        if (not needs(plan, fresh | (owed - metro))[0]
                and _zone_ha(total["zones"]) < MAJOR_ZONE_HA and _road_km(plan, total) < MAJOR_ROAD_KM):
            owed -= metro
        fresh |= owed
    return sorted(fresh)


def approved_base(base: dict[str, Any], plan_path: str | Path, plan: dict[str, Any], digest: Callable[[dict[str, Any]], str]) -> dict[str, Any]:
    """base 须是批准文件认的那一份，并只留下批准过的分期。"""
    file = Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.approval.json")
    approval = load_json(str(file)) if file.is_file() else {}
    if approval.get("plan_sha256") != digest(base):
        raise ValueError("BASE_NOT_APPROVED: --base 不是批准文件登记的那份方案，内容指纹对不上")
    return {**base, "phases": [p for p in base["phases"] if p["no"] in (approval.get("phases") or [])]}


def needs(plan: dict[str, Any], phases: set[int]) -> tuple[list[str], dict[str, str]]:
    """（为什么算大规模，要请的局 → 理由）。前一项为空就不强制会诊。"""
    items = _items(plan, phases)
    moves, tearing = items.get("relocations", []), [r for r in items.get("removals", []) if r.get("kind") not in ("line", "district")]
    items = {**items, "transit": [line for line in items["transit"] if line.get("existing") is None]}  # 改已有线路不算新建
    zones, links = items["zones"], items["links"]
    facilities = [*items["facilities"], *({**m["to"], "service": m["service"], "prefab": m["to"].get("prefab") or m["from"]["prefab"]} for m in moves)]
    names = [str(zone.get("zone")) for zone in zones]
    kinds = {str(f.get("service")) for f in facilities} | {str(line.get("type")) for line in items["transit"]}
    prefabs = [str(f.get("prefab")) for f in facilities]
    ha, km = _zone_ha(zones), _road_km(plan, items)
    fast = any(link.get("ramp") or link.get("class") == "expressway" for link in links) or any(
        f.get("place") == "interchange" for f in facilities)
    rail = any(map(RAIL.match, kinds)) or any(RAIL.match(str(link.get("net"))) or link.get("net") == "track" for link in links)
    # 删轨道骨干和新建一样算大规模。
    rail = rail or any(r.get("kind") == "line" and r.get("type") in RAIL_LINES for r in items.get("removals", []))
    works, upgrades = [*items.get("roadworks", []), *items.get("roundabouts", [])], items.get("upgrades", [])
    torn_down = {str(r.get("service")) for r in tearing}
    laid = [u for u in upgrades if "tram" in (u.get("upgrades") or [])]  # 给道路加电车轨归轨道公交局
    rail = rail or bool(laid)
    rail = rail or any(w.get("net") == "track" for w in works)
    torn = any(w.get("action") == "demolish" for w in works)
    dense = any(zone.get("density") == "high" for zone in zones)
    homes = any("residential" in name.lower() for name in names)
    industry = any("industrial" in name.lower() for name in names)
    estate = any("industrial" not in name.lower() for name in names)  # 工业区是产业局编的，其余归用地局
    cargo = any(line.get("cargo") for line in items["transit"]) or any(re.search(r"cargo|freight", p, re.I) for p in prefabs)
    port = any(map(PORT.search, [*prefabs, *kinds])) or any(line.get("type") in ("airplane", "ship") for line in items["transit"])
    dezones = items.get("dezones", [])
    dug = bool(items.get("extractions"))
    # 大范围总规的旅游区建在哪里，程序的必查清单不查。资源、机场、海港由 city_plan 按清单报缺，不另请人。
    large = bool(zones) and _zone_ha(plan.get("zones") or []) >= LARGE_PLAN_HA
    settings = items.get("settings", [])
    money = any(s.get("kind") != "policy" for s in settings)
    policies = [str(s.get("key")) for s in settings if s.get("kind") == "policy"]
    dirty = any(map(POLLUTION.search, policies))
    dropped = any(r.get("kind") == "line" for r in items.get("removals", []))
    tiles = bool(items.get("tiles"))

    major = [text for flag, text in (
        (ha >= MAJOR_ZONE_HA, f"新划区 {ha:.0f} ha"), (km >= MAJOR_ROAD_KM, f"新路 {km:.1f} km"),
        (fast, "含快速路、匝道或立交"), (rail, "含轨道"), (dense, "含高密分区"), (port, "含机场、港口或轮渡"), (dug, "含资源开采区"),
        (bool(works), "含现状道路改建或拆除"), (bool(moves or plan_rework.named_items({"removals": tearing})), "含拆现有设施或搬迁")) if flag]
    roads = bool(items["grids"]) or any(link.get("net") == "road" for link in links)
    kinds |= torn_down | {str(r.get("net")) for r in tearing if r.get("net") in ("pipe", "power")}  # 拆的也要对口局看
    utilities = kinds & {"electricity", "water", "sewage", "garbage", "telecom", "pipe", "power"}
    # 只请查得出具体问题的：没编过这一期内容的局才要交意见（见 authored），理由就是要它查什么。
    wanted = {agent: why for agent, flag, why in (
        ("road-network-agent", roads or bool(works) or len(upgrades) > len(laid),
         "有新路" if roads else "改建现状道路" if works else "有道路升级"),
        ("traffic-control-agent", roads or bool(works), "新路口的控制和间距" if roads else "现状路口有改动"),
        ("transit-rail-agent", rail or dropped or any(kind.startswith("bus") for kind in kinds), "有公交或轨道"),
        ("landuse-housing-agent", estate or tiles or bool(dezones), "有新分区" if estate else "退区" if dezones else "要买地"),
        ("utilities-grid-agent", bool(utilities or zones), "新分区的用电、用水、排污、垃圾够不够" if zones else "有市政设施"),
        ("public-services-agent", homes or bool(kinds & {"education", "healthcare", "deathcare", "post"}),
         "新住宅的学位、医疗、殡葬够不够" if homes else "有公共服务设施"),
        ("economy-fiscal-agent", bool(zones) or money, "新分区的开支和需求撑不撑得住" if zones else "改税率、预算或收费"),
        ("industry-resources-agent", industry or dug, "有工业" if industry else "有资源开采区"),
        ("freight-logistics-agent", industry or cargo, "货车出口和货运站场接驳"),
        ("active-parking-agent", rail or dense and homes, "车站步行接驳和换乘停车" if rail else "高密住宅停车"),
        ("eco-resilience-agent", industry or bool(utilities - {"telecom"}) or dirty,
         "污染源和取排水对住宅、水源的影响" if industry or utilities - {"telecom"} else "改污染类政策"),
        ("public-safety-agent", homes or bool(kinds & {"fire", "police"}),
         "新住宅的消防、警务覆盖" if homes else "有消防警务设施"),
        ("urban-design-perf-agent", fast or dense or bool(policies),
         "快速路、高密区对天际线和滨水的影响" if fast or dense else "改全城政策"),
        ("tourism-leisure-agent", large or any(map(TOURISM.search, prefabs)),
         "有旅游设施" if any(map(TOURISM.search, prefabs)) else "大范围总规，旅游区须写明建在哪里或为什么不建"),
        ("aviation-maritime-agent", port, "有机场、港口或轮渡")) if flag}
    return major, wanted


def _plain(text: str) -> str:
    return re.sub(r"[\s*`]+", "", text)


def _sections(book: Path) -> Callable[[str], str | None]:
    """按小节号取那一节的文字，含下级小节，不含标题行；没有这一节返回 None。"""
    lines = book.read_text(encoding="utf-8").splitlines()
    heads = [(n, len(m[1]), m[2]) for n, line in enumerate(lines) if (m := re.match(r"(#{2,5})\s*(\d+(?:\.\d+)*)", line))]

    def pick(number: str) -> str | None:
        wanted = number.strip().lstrip("§").strip().rstrip(".")
        for i, (start, level, found) in enumerate(heads):
            if found == wanted:
                stop = next((n for n, deeper, _ in heads[i + 1:] if deeper <= level), len(lines))
                return _plain("\n".join(line for line in lines[start:stop] if not re.match(r"#{1,6}\s", line)))
        return None
    return pick


def merge_log(plan: dict[str, Any], plan_path: str | Path) -> list[dict[str, Any]]:
    """plan_parts.py merge 按局追加的记录，早的在前。"""
    file = Path(plan_path).resolve().parent / f"{plan.get('proposal_id')}.parts" / MERGE_LOG
    if not file.is_file():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]


def authored(plan: dict[str, Any], rows: list[dict[str, Any]],
             kept: set[tuple[str, int]] | None = None) -> dict[str, dict[int, str]]:
    """{局: {期: 派单编号}}：只算现在方案里还看得到的改动；同一局同一期认最后一次认出派单的。节点算到用它的线上。

    后来又合并、认不出派单的行不盖掉前面认出的；这样沿用的（局, 期）记进 kept。
    """
    present: dict[str, set[int]] = {}
    for items in plan.values():
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and "id" in item:
                present[item["id"]] = {item["phase"]} if type(item.get("phase")) is int else set()
    for link in plan.get("links") or []:
        for end in ("from", "to"):
            if link.get(end) in present:
                present[link[end]].add(link["phase"])
    out: dict[str, dict[int, str]] = {}
    for row in rows:
        phases = {no for item in row.get("set") or [] for no in present.get(item, ())}
        phases |= {no for item, was in (row.get("removed") or {}).items() if item not in present for no in was}
        mine, agent_id = out.setdefault(row["agent"], {}), str(row.get("agent_id") or "")
        for no in phases:
            carried = not agent_id and bool(mine.get(no))
            if not carried:
                mine[no] = agent_id
            if kept is not None:
                (kept.add if carried else kept.discard)((row["agent"], no))
    return out


def _drifted(plan: dict[str, Any], rows: list[dict[str, Any]], no: int) -> bool:
    """这一期在合并以后（或两次合并之间）是不是不经 merge 改过。合并没写过、里面也没有合并进来的条目的期不算。"""
    seen: set[str] = set()
    last, gap = None, False
    for row in rows:
        if digests := (row.get("phase_sha256") or {}).get(str(no)):
            before, last = digests
            gap = gap or bool(seen) and before not in seen
            seen |= {before, last}
    if last is None:  # 合并没写过这一期，里面却有合并进来的条目：是后来挪进来的
        return any(no in phases for phases in authored(plan, rows).values())
    return gap or last != phase_digest(plan, no)


def _read_book(shown: agent_runs.Calls, book: Path) -> bool:
    """打开过分册：点名这本分册的调用里，看到过它第 1 节起至少两行正文。开头说明和第 0 节核心思想不算，只翻开头几行不算打开。"""
    text = book.read_text(encoding="utf-8").splitlines()
    start = next((n for n, line in enumerate(text) if re.match(r"#{2,5}\s*[1-9]", line)), len(text))
    lines = {line for raw in text[start:] if not re.match(r"#{1,6}\s", raw) and len(line := _plain(raw)) >= MIN_QUOTE}
    seen: set[str] = set()
    for asked, text in shown:
        if book.name in asked:
            asked, text = _plain(asked), _plain(text)
            seen |= {line for line in lines if line in text and line not in asked}
    return len(seen) >= MIN_BASIS


def _credit(plan: dict[str, Any], plan_path: str | Path, phases: set[int], root: Path,
            home: Path | None) -> tuple[dict[str, set[int]], dict[str, dict[int, str]]]:
    """（{局: 编过且核对通过的期}，{局: {期: 为什么编过也不算}}）。"""
    found = authored(plan, merge_log(plan, plan_path))
    done: dict[str, set[int]] = {}
    failed: dict[str, dict[int, str]] = {}
    if not found:
        return done, failed
    books = {name: agent["book"] for name, agent in load_json(str(root / "docs" / "agents" / "REGISTRY.json"))["agents"].items()}
    verdicts: dict[tuple[str, str], str] = {}
    for agent, by_phase in found.items():
        for no, agent_id in by_phase.items():
            if no not in phases or agent not in books:
                continue
            if (agent, agent_id) not in verdicts:
                run = agent_runs.read(agent_id, home) if agent_id else None
                verdicts[agent, agent_id] = (
                    "合并记录里认不出派单" if not agent_id else f"找不到派单记录 {agent_id}" if run is None else
                    f"派单 {agent_id} 实际派的是 {run[0]}" if run[0] != agent else
                    "" if _read_book(run[1], root / "docs" / "manual" / books[agent]) else
                    f"派单 {agent_id} 没打开过它的分册 {books[agent]}")
            if why := verdicts[agent, agent_id]:
                failed.setdefault(agent, {})[no] = why
            else:
                done.setdefault(agent, set()).add(no)
    return done, failed


def _opinion(entry: Any) -> bool:
    """是会诊意见，不是分块并进来的市长事项。"""
    return isinstance(entry, dict) and entry.get("from") != "part"


def _blank(entry: dict[str, Any]) -> bool:
    """template 生成后没人填过的空条目。"""
    return not (entry.get("agent_id") or entry.get("verdict") or entry.get("conditions")
                or any(_text(b.get("quote")) for b in entry.get("basis") or [] if isinstance(b, dict)))


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _same_line(lines: list[str], a: str, b: str) -> bool:
    """两句引文是不是出自分册的同一行（一条要点就是一行）；跨行的引文沾到同一行也算。"""
    def covers(quote: str) -> set[int]:
        whole, spans = "", []
        for n, line in enumerate(lines):
            spans.append((len(whole), len(whole) + len(line), n))
            whole += line
        at = whole.find(quote)
        return {n for start, stop, n in spans if at >= 0 and start < at + len(quote) and at < stop}
    return bool(covers(a) & covers(b))


def _written(value: Any, root: Path, folder: str) -> bool:
    file, folder = (root / value).resolve() if _text(value) else None, root / folder
    return bool(file and file.is_file() and file.is_relative_to(folder.resolve()))


def _words(item: dict[str, Any], *keys: str) -> str:
    return " ".join(str(item.get(key) or "") for key in keys or ("text", "ask"))


def _not_said(quote: str) -> str:
    """这句话为什么不能当市长原话；能当就返回空。"""
    bare = re.sub(r"[\W_]+", "", quote)
    if len(bare) < 2:
        return "没有原话，或只有标点、不足 2 个字"
    if bare.lower() in PLACEHOLDERS or bare.lower().startswith("todo"):
        return f"「{quote[:20]}」是占位符"
    if "市长" in quote:
        return "原话里自称“市长”，是转述或处理记录，不是市长本人说的话"
    if head := next((word for word in HANDLING if bare.startswith(word)), None):
        return f"整句以“{head}”开头，是处理说法，不是市长答复"
    return ""


def _quote_problems(item: dict[str, Any], plan: dict[str, Any], folder: Path) -> list[str]:
    """“已答复”要有原话和日期；按委托代办的要和委托书里的一段市长原话整句一致，且是能代办的事。"""
    out, quote = [], str(item.get("quote") or "")
    try:
        dated = date.fromisoformat(str(item.get("date"))) <= date.today()
    except ValueError:
        dated = False
    if why := "；".join(filter(None, (_not_said(quote), "" if dated else "日期没写、写错或晚于今天"))):
        out.append(f"写了已答复，要附市长原话 quote 和日期 date（YYYY-MM-DD，不晚于今天）。拒收原因：{why}")
    if "delegation" in item:
        name = Path(str(item["delegation"])).name
        file = folder / name
        written = file.read_text(encoding="utf-8") if name.endswith("-delegation.md") and file.is_file() else ""
        pid, save = str(plan.get("proposal_id")), str(plan.get("save_id") or "")
        ours = name.removesuffix("-delegation.md") in (pid, pid.rsplit("-", 1)[0]) \
            or bool(save) and re.search(rf"(?<![\w-]){re.escape(save)}(?![\w-])", written)
        said = re.findall(r"市长[^「\n]{0,12}原话[^「\n]{0,6}「([^」]+)」", written) if ours else []
        if _plain(quote) not in {_plain(words) for words in said}:
            out.append(f"代办的要指到委托书原文：{name} 要是本方案或同一存档的委托书，quote 要和其中一段市长原话整句一致")
        if "nearest_m" in item or NOT_DELEGABLE.search(_words(item)):
            out.append("这类事项委托书不能代办，要问市长本人")
    return out


def _released(item: dict[str, Any], plan: dict[str, Any], folder: Path) -> bool:
    return item.get("state") == "已答复" and item.get("release") is True and not _quote_problems(item, plan, folder)


def _targets(plan: dict[str, Any], refs: Any) -> tuple[set[str], list[str]]:
    """hold 点名的项目编号；方案里认不出的写法另列。整类写法带的期号里要真有这一类。"""
    if not isinstance(refs, list) or not refs:
        return set(), [str(refs)]
    ids: set[str] = set()
    bad = []
    for ref in refs:
        kind, sep, no = str(ref).partition(":")
        if sep:
            found = [i for i in plan.get(kind) or [] if str(i.get("phase")) == no] if kind in HOLD_KINDS else []
        else:
            found = [i for key in HOLD_KINDS for i in plan.get(key) or [] if i.get("id") == ref]
        ids.update(i["id"] for i in found)
        if not found:
            bad.append(str(ref))
    return ids, bad


def _spread(plan: dict[str, Any], held: dict[str, str]) -> dict[str, str]:
    """扣一项连带扣住离了它建不成的：沿这条路的设施、停这些站的线路、要和它一起做完的改建和新路、只靠它供路的。"""
    if not held:
        return held
    import city_plan  # 放在这里：city_plan 也要用本模块
    beside = [f for f in plan.get("facilities") or [] if f.get("place") in ("roadside", "stop")]
    roads = city_plan._roads_by_id(plan) if beside else {}
    links = [(f["id"], [city_plan.road_beside(roads, f)[0].split("/")[0]]) for f in beside if f.get("link") in roads]
    links += [(line["id"], [*city_plan._line_stops(line), line.get("depot")]) for line in plan.get("transit") or []]
    groups = [[item["id"], *(item.get("with") or [])] for item in plan.get("roadworks") or []]
    links += [(member, group) for group in groups for member in group]
    out, before = dict(held), -1
    while len(out) != before:
        before = len(out)
        for item, needs_ids in links:
            if why := next((out[ref] for ref in needs_ids if ref in out), None):
                out.setdefault(item, why)
    return _road_bound(plan, out)


def _road_bound(plan: dict[str, Any], held: dict[str, str]) -> dict[str, str]:
    """再扣上离了扣着的路就做不成的：只靠它供路的分区、它经过的路口、它上面的加宽和升级、挂在它上面的开采区。"""
    roads = {x["id"] for x in [*(plan.get("links") or []), *(plan.get("grids") or [])] if x.get("net", "road") == "road"} & set(held)
    if not roads:
        return held
    import city_plan  # 放在这里：city_plan 也要用本模块
    pieces = [p for p in city_plan._base_network(plan)[0] if p.net == "road"]
    lost, kept = ([p for p in pieces if (p.source in roads) is flag] for flag in (True, False))
    why = held[sorted(roads)[0]]

    def served(group: list[Any]) -> set[str]:
        cover = city_plan._zone_cover(plan, group, [], {})
        return {name for name, c in cover.items() if c.ha - c.off_road > 1e-6}

    found = served(lost) - served(kept)
    for junction in plan.get("junctions") or []:
        at = city_plan._xz(junction["at"])
        if any(p.phase <= junction["phase"] and city_plan._nearest(p.points, at)[0] < city_plan.SNAP_M for p in lost):
            found.add(junction["id"])
    found |= {name for name, info in city_plan._apply_widens(plan, lost)[1].items() if info["chain"] is not None}
    for kind, refs in (("upgrades", "links"), ("extractions", "link")):
        for item in plan.get(kind) or []:
            named = item.get(refs) or []
            if roads & {str(ref).split("/")[0] for ref in (named if isinstance(named, list) else [named])}:
                found.add(item["id"])
    return {**dict.fromkeys(sorted(found), why), **held}


def _fast_groups(plan: dict[str, Any]) -> dict[int, set[str]]:
    """每一期要一起建完的快速路、匝道和立交（和 plan_executor 的成组规矩一致）。"""
    import city_plan
    groups: dict[int, set[str]] = {}
    for link in plan.get("links") or []:
        if link.get("net") == "road" and (link.get("ramp") or link.get("class") == "expressway"
                                          or city_plan._is_ramp(link.get("prefab")) or city_plan._is_expressway(link.get("prefab"))):
            groups.setdefault(link["phase"], set()).add(link["id"])
    for facility in plan.get("facilities") or []:
        if facility.get("place") == "interchange":
            groups.setdefault(facility["phase"], set()).add(facility["id"])
    return groups


def _as_list(value: Any) -> list[Any]:
    """该写成列表却没写成的，整个当一项，别丢。"""
    return value if isinstance(value, list) else [] if value in (None, "", {}) else [value]


def _phase_list(value: Any) -> list[int]:
    """非空整数列表才算写了分期。"""
    return value if isinstance(value, list) and value and all(type(no) is int for no in value) else []


def _split(condition: Any, bad: str = "") -> list[tuple[dict[str, Any], bool]]:
    """一条条件拆成要记状态的各项；第二个值是“文字里提到市长”。整条文字提到的，每一项都算。

    格式不合格的（bad）按没写 state 处理：state 去掉、hold 照扣；提到市长或带 hold 的要拦。
    """
    def mentions(item: dict[str, Any]) -> bool:
        return bool(MAYOR_WORDS.search(_words(item, "text", "ask", "resolved")))

    if not isinstance(condition, dict):
        condition, bad = {"text": str(condition)}, bad or "条件要写成对象"
    parts = condition.get("parts")
    good = [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []
    wrong = "parts" in condition and not (good and len(good) == len(parts))
    if wrong:
        bad = bad or "parts 要是一组带 text、state 的项"
    own = "state" in condition or "hold" in condition  # 条件本身也写了状态的，不因拆了项就丢掉
    items = good if "parts" in condition and not wrong and not own else [condition, *good]
    if bad:
        said = bool(MAYOR_WORDS.search(json.dumps(condition, ensure_ascii=False)))
        return [({**{k: v for k, v in item.items() if k != "state"}, "_bad": bad}, said or "hold" in item) for item in items]
    return [(item, mentions(condition) or mentions(item)) for item in items]


def _mayor_items(plan: dict[str, Any], record: dict[str, Any]) -> list[tuple[str, dict[str, Any], list[int], bool, str]]:
    """记录里的各项：（哪个局, 条目, 分期, 提到市长, 报错时怎么称呼）。程序列的退界条目不属于哪个局。

    同一局重新会诊追加了条目，旧条目里的项照样算，只有改它本身的状态才算了结。
    没写对分期的按全部分期算。
    """
    every = [p["no"] for p in plan.get("phases") or []]
    out = []
    for entry in _as_list(record.get("entries")):
        if not isinstance(entry, dict):
            entry = {"agent": "记录", "phases": every, "conditions": [entry]}
        agent, phases = str(entry.get("agent") or "记录"), _phase_list(entry.get("phases"))
        wrong = "" if phases else "条目的 phases 要是非空的期号列表"
        for n, condition in enumerate(_as_list(entry.get("conditions")), 1):
            text = condition.get("text") if isinstance(condition, dict) else condition
            label = f"{agent}：第 {n} 条条件「{str(text)[:30]}」"
            split = isinstance(condition, dict) and "parts" in condition
            out += [(agent, item, phases or every, flagged, label + (f"第 {k} 项" if split else ""))
                    for k, (item, flagged) in enumerate(_split(condition, wrong), 1)]
    for item in _as_list(record.get("brief")):  # 意向书里的重大事项，_with_brief 并进来的
        out.append(("意向书", item, _phase_list(item.get("phases")), False, "意向书"))
    for item in _as_list(record.get("setbacks")):
        phases = _phase_list(item.get("phases")) if isinstance(item, dict) else []
        if phases:  # 退界条目即使删了 nearest_m 也认得出是退界，不许代办
            out.append(("", {"nearest_m": None, **item}, phases, True, "退界"))
        else:
            out += [("", one, every, flagged, "退界") for one, flagged in _split(item, "退界条目的 phases 要是非空的期号列表")]
    return out


def _with_brief(plan: dict[str, Any], plan_path: str | Path, record: dict[str, Any] | None = None,
                snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """记录（不给就读文件）加上意向书里的重大事项。只用来读，不写回记录。"""
    if record is None:
        file = record_path(plan, plan_path)
        record = load_json(str(file)) if file.is_file() else {}
    if not Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.brief.json").is_file():
        return record
    import mayor_brief  # 放在这里：mayor_brief 也要用本模块
    return {**record, "brief": mayor_brief.open_items(plan, plan_path, snapshot)}


def _short(agent: str, item: dict[str, Any]) -> str:
    ask, text = str(item.get("ask") or "").strip(), str(item.get("text") or "").strip()
    return f"{BUREAUS.get(agent, agent or '退界')}：{ask or (text if len(text) <= 60 else text[:59] + '…')}"


def _holds(plan: dict[str, Any], record: dict[str, Any], folder: Path,
           phase: int | None = None) -> tuple[dict[str, str], set[str], dict[str, set[str]]]:
    """（还扣着的编号 → 等市长定什么, 会诊放行的编号, 意向书各话题放行的编号）。
    phase 那一期相关的 hold 认不出就报错，别让它悄悄落空。
    意向书的话题各算各的：一项被几个话题扣住时理由全部保留，放行一个不带走别的。
    """
    held: dict[str, str] = {}
    released: set[str] = set()
    briefed: dict[str, set[str]] = {}
    asked: dict[str, list[str]] = {}  # 意向书扣着的编号 → 理由
    for agent, item, phases, _, _ in _mayor_items(plan, record):
        if "hold" not in item:
            continue
        ids, bad = _targets(plan, item["hold"])
        if bad and phase in phases:
            raise ValueError(f"HOLD_INVALID: 会诊记录的 hold 认不出 {'、'.join(bad)}（{_short(agent, item)}）")
        if _released(item, plan, folder):
            if agent == "意向书":
                briefed.setdefault(str(item.get("ask")).split("：")[0], set()).update(ids)
            else:
                released |= ids
        elif agent == "意向书":
            for one in sorted(ids):
                asked.setdefault(one, []).append(_short(agent, item))
        else:
            held.update(dict.fromkeys(sorted(ids), _short(agent, item)))
    for one, reasons in asked.items():
        held[one] = "；".join([held[one], *reasons] if one in held else reasons)
    return held, released, briefed


def _discharged(item: str, why: str, released: set[str], briefed: dict[str, set[str]]) -> bool:
    """批准文件记过的扣留现在算不算放行：理由里提到的意向书话题要逐个放行，会诊的理由要会诊放行。"""
    topics = re.findall(r"意向书：([^：；]+)", why)
    other = not why.startswith("意向书：")  # 会诊的理由排在意向书的前面
    return all(item in briefed.get(topic, ()) for topic in topics) and (not other or item in released)


def _kept(plan: dict[str, Any], plan_path: str | Path, approval: dict[str, Any], phase: int | None = None,
          snapshot: dict[str, Any] | None = None) -> dict[str, str]:
    """记录里扣着的，加批准文件历次记过、方案里还在、又没有放行的。"""
    file = record_path(plan, plan_path)
    held, released, briefed = _holds(plan, _with_brief(plan, plan_path, snapshot=snapshot), file.parent, phase)
    known = {item.get("id") for key in HOLD_KINDS for item in plan.get(key) or []}
    for one in approval.get("records") or []:
        for item, why in (one.get("mayor_hold") or {}).items():
            if item in known and not _discharged(item, str(why), released, briefed):
                held.setdefault(item, why)
    return held


def _dropped(plan: dict[str, Any], plan_path: str | Path) -> list[tuple[int, str]]:
    """批准文件记过扣着、记录里已没有 hold 点名、也没放行的：（分期, 说明）。施工仍扣着，不能无声。"""
    file = record_path(plan, plan_path)
    held = _holds(plan, _with_brief(plan, plan_path), file.parent)[0]
    missing = {item: why for item, why in _kept(plan, plan_path, approval_of(plan, plan_path)).items() if item not in held}
    named = _spread(plan, held) if missing else {}  # 连带扣住也算点到了；展开一次要几秒，用得着才算
    lost: dict[str, list[str]] = {}
    for item, why in missing.items():
        if item not in named:
            lost.setdefault(why, []).append(item)
    rows = []
    for why, ids in lost.items():
        phases = [i["phase"] for key in HOLD_KINDS for i in plan.get(key) or [] if i.get("id") in ids]
        rows.append((min(phases), f"{_span(phases)} 曾扣住 {'、'.join(sorted(ids))}（{why}）｜"
                                  "原条目要保留 hold 并写 release=true 才放行"))
    return rows


def active_holds(plan: dict[str, Any], plan_path: str | Path, phase: int, approval: dict[str, Any]) -> dict[str, str]:
    """施工时不许发的项目编号 → 等市长定什么。"""
    return _spread(plan, _kept(plan, plan_path, approval, phase))


def registered_holds(plan: dict[str, Any], plan_path: str | Path,
                     snapshot: dict[str, Any] | None = None) -> dict[str, str]:
    """登记批准时写进批准文件的扣留项，连同以前记过还没放行的：以后改记录文字或删掉 hold 都不放行。"""
    return _kept(plan, plan_path, approval_of(plan, plan_path), snapshot=snapshot)


def _until(item: dict[str, Any]) -> list[Any]:
    until = item.get("until")
    return until if isinstance(until, list) else [] if until is None else [until]


def _late(item: dict[str, Any], covered: list[int]) -> int | None:
    """“未到时候”写到了本条覆盖的各期之后：返回推到第几期。"""
    until = [no for no in _until(item) if type(no) is int]
    return min(until) if item.get("state") == "未到时候" and until and covered and min(until) > max(covered) else None


def _state_problems(item: dict[str, Any], plan: dict[str, Any], plan_path: str | Path, flagged: bool,
                    covered: list[int] | None = None, fresh: set[int] | None = None) -> list[str]:
    state, out = item.get("state"), []
    folder = record_path(plan, plan_path).parent
    if state not in STATES:
        bad = item.get("_bad")
        return [f"格式不合格（{bad}），按没写 state 处理" if bad else f"没写 state（{'、'.join(STATES)}）"]
    if state == "已答复":
        out += _quote_problems(item, plan, folder)
        if not isinstance(item.get("release"), bool):
            out.append("已答复要写 release：市长同意、可以建写 true，不同意写 false 并用 hold 扣住")
        elif item["release"] is False and "hold" not in item:
            out.append("市长没同意，要写 hold 扣住相关项目")
    if state == "等答复" and "hold" not in item:
        out.append("还没答复：补市长原话改成已答复，或写 hold 扣住相关项目，否则不能登记")
    numbers = [p["no"] for p in plan.get("phases") or []]
    if state == "未到时候" and not (_until(item) and all(no in numbers for no in _until(item))):
        out.append("未到时候要写 until：到哪一期登记时问（方案里的期号，可写列表）")
    if (late := _late(item, covered or [])) and not _text(item.get("reason")):
        out.append(f"推迟到第 {late} 期，比本条覆盖的期晚，要写 reason")
    if (state == "不用问" or state == "已处理" and flagged) and not _text(item.get("reason")):
        out.append(f"写成{state}{'，文字里却提到市长' if flagged else ''}，要写 reason")
    if "hold" not in item:
        return out
    if state in ("已处理", "不用问"):
        return [*out, f"{state}的条目不该有 hold"]
    ids, bad = _targets(plan, item["hold"])
    if bad:
        out.append(f"hold 里认不出（方案对应分期里没有）：{'、'.join(bad)}")
    if not ids or _released(item, plan, folder):
        return out
    held = set(_spread(plan, dict.fromkeys(ids, "")))
    if fresh and not bad and state in ("等答复", "已答复"):
        # 要扣到本次登记的，或本条管着还没登记过的期。以前登记时已经扣上的照旧算数，市长答“不建”后不妨碍登记别的期。
        done = approved_numbers(plan, plan_path)
        live = fresh | {no for no in covered or () if no not in done and not started(plan, no, plan_path)}
        before = {i for one in approval_of(plan, plan_path).get("records") or [] for i in one.get("mayor_hold") or {}}
        if not ids & before and not any(i.get("phase") in live and i.get("id") in held
                                        for key in HOLD_KINDS for i in plan.get(key) or []):
            out.append(f"hold 没扣到本次登记的新期或本条管的后期（第 {'、'.join(map(str, sorted(live)))} 期）里任何项目，等于没扣；"
                       "这事到以后某期才要定的，改用未到时候并写 until 到哪一期")
    for no, group in sorted(_fast_groups(plan).items()):
        if group & held and group - held:
            out.append(f"第 {no} 期的快速路、匝道和立交要整组扣，hold 里还缺 {'、'.join(sorted(group - held))}")
    return out


def _setback_problems(plan: dict[str, Any], no: int, rows: list[tuple[float, str, str]], record: dict[str, Any],
                      plan_path: str | Path) -> list[str]:
    nearest, label = rows[0][0], f"第 {no} 期退界"
    covering = [item for item in _as_list(record.get("setbacks"))
                if isinstance(item, dict) and no in _phase_list(item.get("phases"))]
    if not covering:
        return [f"{label}：污染源与住宅、学校、医院最近 {nearest:.0f} m（{rows[0][1]} 对 {rows[0][2]}），风向没对过表。"
                "这要市长定：consultation.py template 生成条目，再填市长原话或 hold"]
    item = covering[-1]
    if item.get("state") not in ("已答复", "等答复"):
        return [f"{label}：这是要市长定的事，只能写已答复，或等答复加 hold"]
    out = [f"{label}：{p}" for p in _state_problems(item, plan, plan_path, True)]
    asked = item.get("nearest_m")
    if not isinstance(asked, (int, float)) or nearest < asked - 1:
        out.append(f"{label}：现在最近 {nearest:.0f} m，条目里的 nearest_m 是 {asked}，比问市长时近了或没记，要重新问")
    if "hold" in item and not _released(item, plan, record_path(plan, plan_path).parent):
        held = set(_spread(plan, dict.fromkeys(_targets(plan, item["hold"])[0], "")))
        this = {i["id"] for key in HOLD_KINDS for i in plan.get(key) or [] if i.get("phase") == no}
        if loose := [(a, b) for _, a, b in rows if not {a, b} & this & held]:
            out.append(f"{label}：hold 没扣住本期一侧的 {len(loose)} 对（如 {loose[0][0]} 对 {loose[0][1]}），扣着的不够，不能登记")
    return out


def _setback_ask(rows: list[tuple[float, str, str]]) -> str:
    distance, source, receptor = rows[0]
    return f"污染源离住宅、学校、医院最近 {distance:.0f} m（{source} 对 {receptor}），风向没对过表，认可照建还是先读风向面板"


def _span(phases: list[int]) -> str:
    numbers = sorted(set(phases))
    if len(numbers) <= 5:
        return f"第{'、'.join(map(str, numbers))}期"
    return f"第{numbers[0]}–{numbers[-1]}期"


def answered(plan: dict[str, Any], plan_path: str | Path, phases: Any) -> list[str]:
    """本次登记里按市长已经答复放行的项，带原话和日期，让市长看得到。"""
    file = record_path(plan, plan_path)
    record = _with_brief(plan, plan_path)
    return [f"{_span(list(set(covered) & set(phases)))} {_short(agent, item)}｜市长原话「{item['quote']}」"
            f"（{item['date']}{'，按委托代办' if 'delegation' in item else ''}）"
            for agent, item, covered, _, _ in _mayor_items(plan, record)
            if set(covered) & set(phases) and _released(item, plan, file.parent)]


def passed_phases(plan: dict[str, Any], plan_path: str | Path) -> set[int]:
    """已开工的期，加批过、期号排在最靠后的已开工期之前的。"""
    done = {p["no"] for p in plan.get("phases") or [] if started(plan, p["no"], plan_path)}
    return done | {no for no in approved_numbers(plan, plan_path) if done and no < max(done)}


def pending(plan: dict[str, Any], plan_path: str | Path, phases: Any = (), snapshot: dict[str, Any] | None = None) -> list[str]:
    """给市长看的清单，一事一行：没答复的、市长没同意还扣着的、主控认定不用问要核的、还没登记各期的退界。"""
    import city_plan
    file = record_path(plan, plan_path)
    record = _with_brief(plan, plan_path, snapshot=snapshot)
    approved = approved_numbers(plan, plan_path)
    rows: list[tuple[int, str]] = _dropped(plan, plan_path)
    old = 0
    for agent, item, covered, flagged, _ in _mayor_items(plan, record):
        state = item.get("state")
        refs = item.get("hold") if isinstance(item.get("hold"), list) else []
        names = [f"第{n}期全部{HOLD_KINDS.get(kind, kind)}" if sep else kind for ref in refs for kind, sep, n in [str(ref).partition(":")]]
        holding = f"扣着：{'、'.join(names[:6]) or '无'}{f' 等{len(names)}项' if len(names) > 6 else ''}"
        if state not in STATES:  # 旧记录：分期都登记过的合成一句，其余逐条列；格式不合格的一律逐条列
            left = [n for n in covered if n not in approved and not started(plan, n, plan_path)]
            if flagged and (bad := item.get("_bad")):
                rows.append((min(left or covered or [0]),
                             f"{_span(left or covered or [0])} {_short(agent, item)}｜格式不合格（{bad}）｜{holding}"))
            elif flagged and left:
                rows.append((min(left), f"{_span(left)} {_short(agent, item)}｜旧记录，未记状态{f'｜{holding}' if refs else ''}"))
            else:
                old += flagged
            continue
        if state == "已处理" and not flagged or _released(item, plan, file.parent):
            continue
        no = [int(n) for ref in refs for _, sep, n in [str(ref).partition(":")] if sep and n.isdecimal()]
        no += [i["phase"] for ref in refs for key in HOLD_KINDS for i in plan.get(key) or [] if i.get("id") == ref]
        if state == "未到时候" and _until(item):
            no = _until(item)
            effect = f"第{'、'.join(map(str, no))}期登记前要有答复"
        elif state in ("已处理", "不用问"):
            effect = f"主控认定不用问（{item.get('reason') or '没写理由'}），请核"
        elif state == "已答复":
            effect = "市长没同意放行，一直扣着" if item.get("release") is False else "答复没填合格，不能放行"
        else:
            effect = "扣着的不建，其余照做" if refs else "相关分期登记不了"
        where = [n for n in no if isinstance(n, int)] or covered or [0]
        later = f"｜推迟到第{late}期：{item.get('reason') or '没写理由'}" if (late := _late(item, covered)) else ""
        rows.append((min(where), f"{_span(where)} {_short(agent, item)}｜{holding}｜不定：{item.get('effect') or effect}{later}"))
    wanted = set(phases) | {p["no"] for p in plan.get("phases") or []
                            if p["no"] not in approved and not started(plan, p["no"], plan_path)}
    asked = {no for item in _as_list(record.get("setbacks")) if isinstance(item, dict) for no in _phase_list(item.get("phases"))}
    for no, pairs in city_plan.wind_setbacks(plan, snapshot).items():
        if no in wanted and no not in asked:
            rows.append((no, f"第{no}期 退界：{_setback_ask(pairs)}｜扣着：无｜不定：这一期登记不了"))
    lines = [line for _, line in sorted(rows, key=lambda row: row[0])]
    if Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.brief.json").is_file():
        import mayor_brief
        lines += [f"意向书：{note}" for note in mayor_brief.reminders(plan, plan_path, snapshot)]
    if old:
        lines.append(f"另有 {old} 项旧记录提到市长、没写 state，分期都已登记：不追溯")
    return lines


def _check_entry(entry: dict[str, Any], book: str, root: Path, home: Path | None) -> list[str]:
    agent, problems = entry["agent"], []
    basis = [b for b in entry.get("basis") or [] if isinstance(b, dict)]
    pick, good = _sections(root / "docs" / "manual" / book), []
    lines = [_plain(line) for line in (root / "docs" / "manual" / book).read_text(encoding="utf-8").splitlines()]
    agent_id = str(entry.get("agent_id") or "")
    run = agent_runs.read(agent_id, home) if agent_id else None
    # 只认读这本分册的调用；参数里自己写了这句话再打印出来的（如 echo）不算读过。
    reads = [(_plain(asked), _plain(text)) for asked, text in run[1] if book in asked] if run else []
    if run is None:
        problems.append(f"{agent}：找不到派单记录 {agent_id or '（没有写 agent_id）'}")
    elif run[0] != agent:
        problems.append(f"{agent}：派单 {agent_id} 实际派的是 {run[0]}")
    for item in basis:
        section, quote = str(item.get("section") or ""), _plain(str(item.get("quote") or ""))
        text = pick(section)
        if text is None:
            problems.append(f"{agent}：{book} 里没有小节 {section or '（空）'}")
        elif len(quote) < MIN_QUOTE:
            problems.append(f"{agent}：§{section} 的原文不足 {MIN_QUOTE} 个字")
        elif quote not in text:
            problems.append(f"{agent}：在 {book} §{section} 里找不到这句原文「{quote[:24]}…」")
        elif run and quote not in "\n".join(text for asked, text in reads if quote not in asked):
            problems.append(f"{agent}：派单 {agent_id} 没有从 {book} 里读到过这句原文「{quote[:24]}…」（要写完整文件名打开分册，不能用通配符）")
        elif any(_same_line(lines, quote, other) for other in good):
            problems.append(f"{agent}：两条依据出自分册的同一条「{quote[:24]}…」，请换另一条")
        else:
            good.append(quote)
    if len(good) < MIN_BASIS:
        problems.append(f"{agent}：能核对上的依据只有 {len(good)} 条，至少要 {MIN_BASIS} 条不同的")
    if entry.get("verdict") not in VERDICTS:
        problems.append(f"{agent}：没有写结论（{'、'.join(VERDICTS)}）")
    if not _written(entry.get("card"), root, "logs/plans"):
        problems.append(f"{agent}：logs/plans/ 下没有这份提案卡：{entry.get('card') or '（空）'}")
    return problems + _condition_problems(entry)


def _condition_problems(entry: dict[str, Any]) -> list[str]:
    agent, problems = entry["agent"], []
    conditions = entry.get("conditions") or []
    if entry.get("verdict") in VERDICTS[1:] and not conditions:
        problems.append(f"{agent}：结论是{entry['verdict']}，却没有列出条件或反对的理由")
    for n, c in enumerate(_as_list(conditions), 1):
        label = f"{agent}：第 {n} 条条件「{str(c.get('text') if isinstance(c, dict) else c)[:30]}」"
        if not isinstance(c, dict) or not _text(c.get("resolved")):
            problems.append(f"{label}还没写怎么处理（每条写 text、resolved、state）")
            continue
        parts = c.get("parts")
        if "parts" in c and not (isinstance(parts, list) and parts and all(isinstance(p, dict) and _text(p.get("text")) for p in parts)):
            problems.append(f"{label}的 parts 要是一组带 text、state 的项")
            continue
        # 写了 state 或提到市长的项由 check 统一核对
        problems += [f"{label}{f'第 {k} 项' if 'parts' in c else ''}没写 state（{'、'.join(STATES)}）"
                     for k, (item, flagged) in enumerate(_split(c), 1) if not flagged and "state" not in item]
    return problems


def check(plan: dict[str, Any], phases: list[int], plan_path: str | Path, root: Path = ROOT,
          base: dict[str, Any] | None = None, home: Path | None = None,
          snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """返回 {required, major, agents, authored, problems, mayor_problems, …}。problems 为空才算过；不是大规模的 required 为 False。

    mayor_problems 是其中市长事项的那部分：不分大小期、不分局都查，免会诊也不免。
    """
    fresh = set(fresh_phases(plan, phases, plan_path, base))
    major, wanted = needs(plan, fresh)
    file = record_path(plan, plan_path)
    record = load_json(str(file)) if file.is_file() else None
    mayor: list[str] = []
    out = {"required": bool(major), "major": major, "phases": sorted(fresh), "agents": wanted, "file": str(file),
           "problems": mayor, "mayor_problems": mayor}
    setbacks = {}
    if fresh:
        import city_plan
        setbacks = {no: rows for no, rows in city_plan.wind_setbacks(plan, snapshot).items() if no in fresh}
    for no, rows in setbacks.items():
        mayor += _setback_problems(plan, no, rows, record or {}, plan_path)
    approved = approved_numbers(plan, plan_path)
    for agent, item, covered, flagged, label in _mayor_items(plan, _with_brief(plan, plan_path, record or {}, snapshot)):
        due = set(_until(item)) if item.get("state") == "未到时候" else set()
        if fresh and due and (due & fresh or due <= approved):  # 点名的期在本次登记里，或早就登记过了
            mayor.append(f"{_short(agent, item)}：原来写到第 {'、'.join(sorted(map(str, due)))} 期再问，现在到了，改成已答复，或等答复加 hold")
        # 写对了的退界条目上面核过了
        if (agent or "_bad" in item) and fresh & set(covered) and (flagged or "state" in item):
            mayor += [f"{label}{p}" for p in _state_problems(item, plan, plan_path, flagged, covered, fresh)]
    mayor += [line for _, line in _dropped(plan, plan_path)]
    if not major:
        return out
    problems: list[str] = []
    out["problems"] = problems
    if record is None:
        out["problems"] = [*mayor, "没有会诊记录；用 consultation.py template 生成"]
        return out
    if record.get("proposal_id") != plan.get("proposal_id"):
        problems.append("会诊记录不是这份方案的")
    books = {name: agent["book"] for name, agent in load_json(str(root / "docs" / "agents" / "REGISTRY.json"))["agents"].items()}
    entries = [e for e in record.get("entries") or [] if _opinion(e) and e.get("agent") in books]
    done, failed = _credit(plan, plan_path, fresh, root, home)
    out["authored"] = {agent: sorted(done[agent]) for agent in sorted(done)}
    for agent in wanted:
        # 每一期只问跟它有关的局，不拿住宅期去问工业局；以前各期的条目不重查。
        due = {no for no in fresh if agent in needs(plan, {no})[1]} or fresh
        wrote, unread = due & done.get(agent, set()), failed.get(agent, {})
        for entry in entries:  # 编过的期不用条目；写了意见、提了条件的照样要有处理
            covered = due & set(_phase_list(entry.get("phases")))
            if entry["agent"] == agent and covered and covered <= wrote and not _blank(entry):
                problems += _condition_problems(entry)
        due -= wrote
        latest = {no: e for e in entries if e["agent"] == agent and not (unread and _blank(e))
                  for no in due & set(_phase_list(e.get("phases")))}  # 重新会诊过就看后一条
        mine = [e for e in entries if any(e is kept for kept in latest.values())]
        missed = due - set(latest)
        for why in sorted({unread[no] for no in missed if no in unread}):
            nos = "、".join(str(no) for no in sorted(missed) if unread.get(no) == why)
            problems.append(f"{agent} 编过第 {nos} 期，但{why}：给它补一条会诊条目（agent_id 加 {MIN_BASIS} 条分册原文依据）")
        if missed - set(unread):
            problems.append(f"{agent} 没有会诊第 {'、'.join(map(str, sorted(missed - set(unread))))} 期（{wanted[agent]}）")
        for entry in mine:
            problems += _check_entry(entry, books[agent], root, home)
    seen, changed = record.get("phase_sha256") or {}, record.get("changes_since") or {}
    rows = merge_log(plan, plan_path)
    carried: set[tuple[str, int]] = set()
    authored(plan, rows, carried)
    for no in sorted(fresh):
        if not seen.get(str(no)):
            problems.append(f"第 {no} 期没有记会诊时的内容指纹；用 consultation.py template 补")
        elif seen[str(no)] != phase_digest(plan, no) and not _text(changed.get(str(no))):
            problems.append(f"第 {no} 期会诊以后改过，changes_since 里没有写改了什么、请谁复看过")
        elif not _text(changed.get(str(no))) and _drifted(plan, rows, no):
            problems.append(f"第 {no} 期合并以后不经 merge 改过，changes_since 里没有写改了什么、请谁复看过")
        elif not _text(changed.get(str(no))) and (who := sorted(agent for agent, n in carried if n == no)):
            problems.append(f"第 {no} 期 {'、'.join(who)} 的分块改过又合并、认不出派单，changes_since 里没有写改了什么、请谁复看过")
    for key, (role, name, count, what) in CHECKS.items():
        reports = [r for r in record.get(key) or [] if isinstance(r, dict) and fresh & set(r.get("phases") or [])]
        missed = fresh - {no for r in reports for no in r["phases"]}
        if missed:
            problems.append(f"第 {'、'.join(map(str, sorted(missed)))} 期没有{name}报告")
        for report in reports:
            if not _written(report.get("report"), root, "logs"):
                problems.append(f"logs/ 下没有这份{name}报告：{report.get('report') or '（空）'}")
            run = agent_runs.read(str(report.get("agent_id") or ""), home)
            if not run or run[0] != role:
                problems.append(f"{name}报告的派单 {report.get('agent_id') or '（没有写 agent_id）'} "
                                + (f"实际派的是 {run[0]}" if run else "找不到记录"))
            if report.get(count) != 0:
                problems.append(f"{name}报告的{what}没有清零：{report.get(count)}")
            if report.get("p1") and not _text(report.get("notes")):
                problems.append(f"{name}报告有 P1，notes 里没有写怎么处理")
    out["problems"] = [*mayor, *problems]
    out["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    return out


def record_path(plan: dict[str, Any], plan_path: str | Path) -> Path:
    return Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.consultation.json")


def template(plan: dict[str, Any], phases: list[int], plan_path: str | Path, base: dict[str, Any] | None = None,
             snapshot: dict[str, Any] | None = None, root: Path = ROOT, home: Path | None = None) -> dict[str, Any]:
    """补全记录：缺的局和缺的退界条目加空条目，缺的指纹填上。已经填过的一律不动，方案改过也不刷新指纹。"""
    import city_plan
    fresh = fresh_phases(plan, phases, plan_path, base)
    file = record_path(plan, plan_path)
    record = load_json(str(file)) if file.is_file() else {}
    record.setdefault("proposal_id", plan.get("proposal_id"))
    seen = record.setdefault("phase_sha256", {})
    for no in fresh:
        seen.setdefault(str(no), phase_digest(plan, no))
    entries = record.setdefault("entries", [])
    done, _ = _credit(plan, plan_path, set(fresh), root, home)
    for agent, why in needs(plan, set(fresh))[1].items():
        covered = {no for e in entries if _opinion(e) and e.get("agent") == agent for no in e.get("phases") or []}
        covered |= done.get(agent, set())
        due = [no for no in fresh if agent in needs(plan, {no})[1] and no not in covered]
        if due:
            entries.append({"agent": agent, "agent_id": "", "why": why, "phases": due, "basis": [{"section": "", "quote": ""} for _ in range(MIN_BASIS)],
                            "verdict": "", "conditions": [], "card": ""})
    covered = {no for item in record.get("setbacks") or [] for no in item.get("phases") or []}
    for no, rows in city_plan.wind_setbacks(plan, snapshot).items():
        if no in fresh and no not in covered:
            record.setdefault("setbacks", []).append({
                "phases": [no], "nearest_m": rows[0][0], "state": "等答复", "ask": _setback_ask(rows),
                "text": f"第 {no} 期有 {len(rows)} 对污染源与住宅、学校、医院不足 1000 m；手册要求风向未知按 1000 m 退界"})
    record.setdefault("changes_since", {})
    for key, (_, _, count, _) in CHECKS.items():
        reports = record.setdefault(key, [])
        due = [no for no in fresh if no not in {n for r in reports for n in r.get("phases") or []}]
        if due:
            reports.append({"phases": due, "agent_id": "", "report": "", count: None, "notes": ""})
    dump_json(record, str(file))
    return record


def load_snapshot(path: str | None, plan: dict[str, Any]) -> dict[str, Any] | None:
    if not path:
        return None
    snapshot = load_json(path)
    if identity_of(snapshot)["save_id"] != identity_of(plan)["save_id"]:
        raise ValueError("IDENTITY_MISMATCH: --snapshot 不是这份方案的存档")
    return snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="大规模新期登记批准前的会诊记录", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("template", "生成或补全会诊记录"), ("check", "核对会诊记录"), ("pending", "列出还没答复的事项")):
        p = sub.add_parser(name, help=text, allow_abbrev=False)
        p.add_argument("--plan", required=True)
        p.add_argument("--phases", type=int, nargs="+", required=name != "pending", default=[])
        p.add_argument("--snapshot", help="气象读数对过表时，按读到的风向判退界")
        if name != "pending":
            p.add_argument("--base", help="上次批准的方案原件；内容没变的分期不追溯")
    args = parser.parse_args(argv)
    try:
        plan = load_json(args.plan)
        snapshot = load_snapshot(args.snapshot, plan)
        if args.command == "pending":
            lines = pending(plan, args.plan, args.phases, snapshot)
            print("\n".join([f"还没答复或要核的事项 {len(lines)} 条", *(f"{n}. {line}" for n, line in enumerate(lines, 1))]))
            return 0
        base = None
        if args.base:
            import city_plan  # 放在这里：city_plan 也要用本模块
            base = approved_base(load_json(args.base), args.plan, plan, city_plan.plan_sha256)
        if args.command == "template":
            template(plan, args.phases, args.plan, base, snapshot)
        result = check(plan, args.phases, args.plan, base=base, snapshot=snapshot)
    except (OSError, ValueError, KeyError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json({"ok": not result["problems"], **result})
    return 0 if args.command == "template" or not result["problems"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
