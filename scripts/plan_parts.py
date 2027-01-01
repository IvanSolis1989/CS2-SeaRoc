#!/usr/bin/env python3
"""plan_parts.py — 总规分块：各规划局只编自己专业的条目，程序拼成方案，再把校验问题分回各局。

每个局写一份 <方案目录>/<proposal_id>.parts/<agent>.json：
  {"agent": 局名, "base_sha256": 编制时依据的方案指纹,
   "set": {集合: [完整条目…], "prefabs": {名: /prefabs/info 响应}},   编号已有就整条替换，没有就新增
   "remove": {集合: [编号…]},
   "zone_fill": [{"id", "phase", "zone", "density", "rect": [x0, z0, x1, z1], "from": 选填}],   只给用地和产业两局
   "mayor": [{"text", "phases": [期号…], "state": "等答复"或"未到时候", "hold"/"until"…}],
            要市长定的事，字段同会诊记录的条件（见 consultation.py 文件头）。分块只能提问，市长的答复在会诊记录里填
   "tia": [{"facilities": [设施编号…], "result": "NOT_APPLICABLE" 或 "APPLICABLE", "basis": 为什么}…],
          本局的车站、码头、机场、货运站、大学、大医院要不要做 TIA（见 docs/tia-admission.md）。只交认定、不改方案也行
   "notes": 给审核员看的说明}
集合是 nodes、links、grids、facilities、transit、zones、districts、reserves、extractions、resource_use、junctions、widens、roadworks、upgrades、dezones、
building_upgrades、terrains、settings、removals、tiles、category_use（必查清单里不做的类别及理由，归属见 plan_completeness.py）。哪个条目归
哪个局见下面的归属表。junctions 是路口控制（红绿灯、停车让行、禁转、斑马线），widens 是进口道加宽；逐车道手工连线做不到。
roadworks 是现状道路的改建、翻向和拆除，upgrades 是隔音屏、行道树这类道路升级件，dezones 是退区，building_upgrades 是给
现有设施加装附属楼，按主体预制件名归局；terrains 是地形整平，每处要市长按编号批准。
已开工分期里的条目，以及工单里发出过步骤的条目，分块不能改、删；批过的分期里、快照已经对得上现状路或建筑的条目同样不能改、删。

zone_fill 把 rect 里能长房子的地划成 8 m 网格对齐的分区框，编号 <id>-1、<id>-2……
带 from（一个分区名或分区名数组）是改划：只覆盖快照 zoned_empty 里格心在 rect 内、现在划着这些分区的空格，改成 zone，
别的地一格不划，长了楼的不动。框按这些格子自己的网格拼，至少 2×2 格；不落进别的分区的空格，让开现有建筑、设施、遗迹、
预留地、开采区和方案里别的分区。不再按路边范围、坡度、水面、道路筛；只有校验会报 ZONE_WITHOUT_ROAD 的框照样去掉。
斜路上的格子和拼不成框的零碎格舍去，面积照报。

用法
  plan_parts.py brief --plan P --agent A [--phases …] [--snapshot S]   这个局的摘要；S 默认取 P 旁的 ../snapshot/raw_latest.json
  plan_parts.py brief --plan P --agent A --ids 编号…                   这些编号的本局条目全文（线带两端节点）
  plan_parts.py brief --plan P --agent A --jams                        现场哪里在排队，从重到轻，每处附离高速多远和建议的框
  plan_parts.py brief --plan P --agent A --highways                    全图高速的口子：分合流、接地面路、通城外，各通到哪里、隔多远
  plan_parts.py brief --plan P --agent A --box X0 Z0 X1 Z1             框内现状：路段、节点高程、可接高速的点、排队、轨道、占地建筑、地面高程
  plan_parts.py brief --plan P --agent A --along X0 Z0 X1 Z1           沿现状路从一点到另一点的 segments，填进 roadworks 或 upgrades
                                                                     这四种都要 --snapshot，每页 4 KB，--page N 翻页；格式见 plan_site.py
  plan_parts.py check --plan P --part F --snapshot S [--phases …]      连同 F 同目录的其他分块试拼，只列本局的问题，不写文件；
                                                                     本局分块被拒绝返回码 2
  plan_parts.py merge --plan P --snapshot S --out NEW [--agent-id 局=派单编号 …]
                                                                     合并全部分块写出新方案；有冲突或格式错误返回码 2，不写。
                                                                     各局的问题全文写到 <proposal_id>.parts/<局>.problems.json

merge 成功后自动做两件事，不用人填：
  <proposal_id>.parts/merges.jsonl 追加每个局一行：派单编号、改了哪些期和编号、方案和各期内容指纹。consultation.py 凭它认“编过就算会诊过”。
    派单编号从本机派单记录里认（哪次派单写过这份分块或对它跑过 check，并且分块最后一次改动之后它还有记录）；认不出的列在 unmatched，
    用 --agent-id 写明（角色要对得上，而且那次派单做过这份方案）。
  分块里的 mayor 并进 <proposal_id>.consultation.json（"from": "part"），别局被拒时也照记；了结在那里写，分块以后改版或删掉都不撤销。
    记录里的 hold 点名了新方案里没有的编号时，列在结果的 mayor_stale。
  分块里的 tia 并进同一份记录的 "tia"，记下局名、派单编号、时间和设施的内容指纹；设施以后改了，认定自动失效。
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_runs  # noqa: E402
import city_plan as cp  # noqa: E402
import consultation  # noqa: E402
import plan_completeness  # noqa: E402
import plan_site  # noqa: E402
from _common import CELL_M, dump_json, load_json, point_in_polygon  # noqa: E402
from find_buildable_zone import _map_tiles, _slope_grid  # noqa: E402

# ------------------------------------------------------------------ 归属表

ROAD, TRAFFIC, TRANSIT = "road-network-agent", "traffic-control-agent", "transit-rail-agent"
PARKING, FREIGHT, LANDUSE = "active-parking-agent", "freight-logistics-agent", "landuse-housing-agent"
ECONOMY, UTILITY, PUBLIC = "economy-fiscal-agent", "utilities-grid-agent", "public-services-agent"
ECO, URBAN, INDUSTRY = "eco-resilience-agent", "urban-design-perf-agent", "industry-resources-agent"
TOURISM, SAFETY, AVIATION = "tourism-leisure-agent", "public-safety-agent", "aviation-maritime-agent"

# 每个局能编什么，brief 里照抄给它。
AGENTS = {
    ROAD: "net=road 的 links、grids、place=interchange 的设施、kind=corridor 的 reserves、进口道加宽（widens）、现状道路改建与拆除（roadworks）、道路升级件（upgrades，含 tram 的归轨道公交局）",
    TRAFFIC: "道路养护设施、路口控制（junctions）；要加宽进口道写 notes 交路网局",
    TRANSIT: "transit 里的公交和客运轨道线（含车型、车辆数、时段、票价）、net=track 的 links、给道路加电车轨（upgrades 里含 tram 的）、公交轨道出租的站点和场站、删线（removals）",
    PARKING: "net=path 的 links、停车设施",
    FREIGHT: "货运站场、货运铁路设施和货运火车线（transit 里 cargo 的 train）",
    LANDUSE: "居住、商业、办公分区（zones、zone_fill）、退区（dezones）、买地（tiles）",
    ECONOMY: "settings 里的税率、资源税、服务预算和收费；没有要设的只写 notes",
    UTILITY: "供电、供水、排污、垃圾、通信、邮政设施，net=power/pipe 的 links",
    PUBLIC: "教育、医疗、殡葬、公园、公园养护、福利设施",
    ECO: "kind=waterfront、green 的 reserves、地形整平（terrains）",
    URBAN: "districts（含分区政策、改名改界）、删行政区（removals）、全城政策（settings）和其余 reserves",
    INDUSTRY: "工业分区（zones、zone_fill）、资源开采区（extractions）、五类资源怎么用（resource_use）和资源开采设施",
    TOURISM: "酒店、景点、地标",
    SAFETY: "消防、警务、避难和应急设施",
    AVIATION: "机场、港口、轮渡、net=seaway 的 links（航道），以及 transit 里的航空和水运线（airplane、ship、ferry）",
}
for _agent in (TRAFFIC, TRANSIT, PARKING, FREIGHT, UTILITY, PUBLIC, INDUSTRY, SAFETY, AVIATION):
    AGENTS[_agent] += "；本局管的现有设施的加建件（building_upgrades，按主体归局）"
NET_OWNERS = {"road": ROAD, "track": TRANSIT, "path": PARKING, "power": UTILITY, "pipe": UTILITY, "seaway": AVIATION}
TYPE_NETS = {"RoadPrefab": "road", "TrackPrefab": "track", "WaterwayPrefab": "seaway"}  # /prefabs/info 的 type 定得了 net，归属认 net，两者须一致
WHOLE_OWNERS = {"grids": ROAD, "transit": TRANSIT, "districts": URBAN, "extractions": INDUSTRY, "resource_use": INDUSTRY,
                "junctions": TRAFFIC, "traffic_controls": TRAFFIC, "widens": ROAD, "tiles": LANDUSE, "roadworks": ROAD, "upgrades": ROAD, "dezones": LANDUSE,
                "terrains": ECO}
RESERVE_OWNERS = {"corridor": ROAD, "waterfront": ECO, "green": ECO}  # 其余归 URBAN
ZONE_OWNERS = ((r"industr", INDUSTRY), (r"residential|housing|mixed|commercial|office", LANDUSE))
# 设施：先按 service 或预制件名里的字样认（同一个 service 下的机场、货运、停车另有归属），认不出再按 service 全词认。
NAMED_OWNERS = ((consultation.PORT, AVIATION), (re.compile(r"cargo|freight", re.I), FREIGHT),
                (re.compile(r"parking", re.I), PARKING), (consultation.TOURISM, TOURISM))
SERVICE_OWNERS = (
    (r"road_maintenance", TRAFFIC),
    (r"(bus|tram|subway|metro|train|taxi|monorail|transit|transport)(_\w+)?", TRANSIT),
    (r"(industry|extraction|resource|agriculture|farming|forestry|mining|oil)(_\w+)?", INDUSTRY),
    (r"electricity|water|sewage|garbage|telecom|post", UTILITY),
    (r"education|healthcare|deathcare|park|park_maintenance|welfare", PUBLIC),
    (r"(fire|police|shelter|emergency|disaster)(_\w+)?", SAFETY),
    (r"tourism|attraction|landmark", TOURISM),
)

# 加建件按主体预制件名归局：先认 NAMED_OWNERS，再认这里；都认不出的归公共服务（学校、医院、公园、殡葬）。
HOST_OWNERS = tuple((re.compile(pattern, re.I), agent) for pattern, agent in (
    (r"park ?maintenance", PUBLIC), (r"battery", UTILITY), (r"placeholder", INDUSTRY),
    (r"police|prison|fire|shelter|disaster|emergency|warning", SAFETY),
    (r"power|wind|solar|water|sewage|garbage|landfill|incinerat|recycl|transformer|telecom|radio|server|post", UTILITY),
    (r"road ?maintenance", TRAFFIC), (r"depot|station|tram|subway|bus|train|taxi|transport", TRANSIT),
    (r"industr|farm|forest|oil|mine|quarry", INDUSTRY)))

COLLECTIONS = ("nodes", "links", "grids", "facilities", "transit", "zones", "districts", "reserves", "extractions",
               "resource_use", "category_use", "junctions", "traffic_controls", "widens", "settings", "removals", "tiles",
               "roadworks", "upgrades", "dezones", "building_upgrades", "terrains")
PART_KEYS = {"agent", "base_sha256", "set", "remove", "zone_fill", "mayor", "tia", "notes"}
MASTER_KEYS = {"schema_version", "proposal_id", "save_id", "run_id", "synthetic", "revision", "title", "note",
               "base_snapshot_sha256", "phases", "prefabs", "target"}


def owner(kind: str, item: dict[str, Any]) -> str | None:
    """这个条目归哪个局；归属表里认不出返回 None。节点不在这里，它跟着用它的线走。"""
    if kind == "category_use":
        return plan_completeness.owner(item.get("type"))
    if kind == "transit":
        if item.get("type") in ("airplane", "ship", "ferry"):
            return AVIATION
        if item.get("cargo"):
            return FREIGHT
    if kind == "upgrades" and "tram" in (item.get("upgrades") or []):
        return TRANSIT
    if kind in WHOLE_OWNERS:
        return WHOLE_OWNERS[kind]
    if kind == "links":
        return NET_OWNERS.get(str(item.get("net")))
    if kind == "settings":
        return URBAN if item.get("kind") == "policy" else ECONOMY
    if kind == "removals":
        return {"line": TRANSIT, "district": URBAN}.get(str(item.get("kind")))
    if kind == "reserves":
        return RESERVE_OWNERS.get(str(item.get("kind")), URBAN)
    if kind == "zones":
        name = str(item.get("zone")).lower()
        return next((agent for pattern, agent in ZONE_OWNERS if re.search(pattern, name)), None)
    if kind == "building_upgrades":
        host = item.get("host")
        prefab = str(host.get("prefab")) if isinstance(host, dict) else ""
        return next((agent for pattern, agent in (*NAMED_OWNERS, *HOST_OWNERS) if pattern.search(prefab)), PUBLIC)
    if item.get("place") == "interchange":
        return ROAD
    service, prefab = str(item.get("service")), str(item.get("prefab"))
    for pattern, agent in NAMED_OWNERS:
        if pattern.search(service) or pattern.search(prefab):
            return agent
    return next((agent for pattern, agent in SERVICE_OWNERS if re.fullmatch(pattern, service)), None)


def _node_users(plan: dict[str, Any]) -> dict[Any, list[dict[str, Any]]]:
    users: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for link in plan.get("links") or []:
        for end in ("from", "to"):
            users[str(link.get(end))].append(link)
    return users


# ------------------------------------------------------------------ 合并

def load_part(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        part = load_json(str(path))
    except ValueError as exc:
        raise ValueError(f"BAD_PART: {path.name} 不是合法的 JSON（{exc}）：由 {path.stem} 改好这一份") from exc
    if not isinstance(part, dict) or part.get("agent") not in AGENTS or part["agent"] != path.stem:
        raise ValueError(f"BAD_PART: {path.name} 的 agent 须是局名，且与文件名一致")
    return part


class _Refusals(list):
    def add(self, agents: Iterable[str], item: str | None, text: str) -> None:
        names = sorted(agents)
        self.append({"agents": names, "item": item, "message": f"{'、'.join(names)}：{item or '分块'} {text}"})


def _operations(agent: str, part: dict[str, Any], refused: _Refusals) -> list[tuple[str, str, str, Any]]:
    """分块里的 (动作, 集合, 编号, 条目)；格式不对的记进 refused。"""
    for key in sorted(set(part) - PART_KEYS):
        why = ("是公共字段，归主控，从分块里删掉" if key in MASTER_KEYS else
               "用不上：改动写在 set、remove 里，路口控制是 junctions、进口道加宽是 widens" if key == "patch" else "不认识，删掉")
        refused.add([agent], key, why)
    out: list[tuple[str, str, str, Any]] = []
    for action in ("set", "remove"):
        block = part.get(action) or {}
        if not isinstance(block, dict):
            refused.add([agent], action, "须是 {集合: [...]}")
            continue
        for kind, entries in block.items():
            if action == "set" and kind == "prefabs":
                continue
            if kind not in COLLECTIONS:
                why = "是公共字段，归主控" if kind in MASTER_KEYS else "不是可编的集合"
                refused.add([agent], f"{action}.{kind}", f"{why}，从分块里删掉")
                continue
            for entry in entries if isinstance(entries, list) else [entries]:
                item_id = entry.get("id") if action == "set" and isinstance(entry, dict) else entry
                if not isinstance(item_id, str) or not item_id:
                    refused.add([agent], f"{action}.{kind}",
                                "set 里每条须是带 id 的完整条目，remove 里每条须是编号字符串")
                    continue
                if action == "set" and "phase" in entry and not cp._is_int(entry["phase"]):
                    refused.add([agent], item_id, f"的 phase={entry['phase']!r} 不是整数：写成分期号，如 2")
                    continue
                out.append((action, kind, item_id, entry if action == "set" else None))
    return out


def _sources(plan: dict[str, Any], plan_path: str | Path) -> tuple[set[str], set[str]]:
    """（工单里已经建成或说不清建没建成的条目编号，编进工单却确知没建成的条目编号）。

    改版后期号会挪，consultation.started 可能认不出，这里只认编号。没建成的要由对应的局改了再建，所以分开列。
    """
    folder = Path(plan_path).resolve().parent.parent / "work-orders"
    name = re.compile(re.escape(str(plan.get("proposal_id"))) + r"-p\d+\.json")
    built: set[str] = set()
    listed: set[str] = set()
    for file in folder.glob("*.json"):
        if not name.fullmatch(file.name):
            continue
        order = load_json(str(file))
        for step in [*(order.get("steps") or []), *(order.get("orphaned") or [])]:
            status = ((step.get("result") or {}).get("response") or {}).get("status")
            names = {str(step.get("source")), str(step.get("source")).split("/")[0]}
            listed |= names
            state = step.get("state")
            if step.get("was_sent") is True or state in ("ok", "sent", "unknown") or state == "failed" and status == 200:
                built |= names
    return built, listed - built


def combine(plan: dict[str, Any], parts: dict[str, dict[str, Any]], plan_path: str | Path,
            snapshot: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, tuple[str, str]], list[dict[str, Any]], set[str], _Refusals]:
    """把各局的 set、remove 并进方案，核对归属、撞车、开工和节点。

    返回（新方案, 编号 → (局, 动作), zone_fill 条目, 已发条目编号, 拒绝理由）。内容没变的条目不算动过。
    """
    sha = cp.plan_sha256(plan)
    started = {p["no"] for p in plan["phases"] if consultation.started(plan, p["no"], plan_path, plan_sha=sha)}
    sent, unbuilt = _sources(plan, plan_path)
    old = {item["id"]: (kind, item) for kind in COLLECTIONS for item in plan.get(kind) or []}
    # 零散工单建的没有按期工单文件：批过的分期里，快照已经对得上现状路或建筑的，同样按已建冻结。
    approved = consultation.approved_numbers(plan, plan_path) if snapshot else set()
    standing = {i for i in cp.built_items(plan, snapshot) if i in old and old[i][1].get("phase") in approved} if approved else set()
    refused = _Refusals()
    wanted: dict[str, list[tuple[str, str, str, Any]]] = defaultdict(list)  # 编号 → [(局, 动作, 集合, 条目)]
    prefabs: dict[str, dict[str, Any]] = defaultdict(dict)
    for agent, part in sorted(parts.items()):
        if part.get("base_sha256") != sha:
            refused.add([agent], "base_sha256", f"对不上当前方案（{sha}）：重跑 brief，照现在的方案改过分块再填新指纹")
        for action, kind, item_id, entry in _operations(agent, part, refused):
            wanted[item_id].append((agent, action, kind, entry))
        given = (part.get("set") or {}).get("prefabs") if isinstance(part.get("set"), dict) else None
        if given is not None and not (isinstance(given, dict) and all(isinstance(v, dict) for v in given.values())):
            refused.add([agent], "set.prefabs", "须是 {预制件名: /prefabs/info 响应}")
            given = None
        for name, info in (given or {}).items():
            prefabs[name][agent] = info

    changes: dict[str, tuple[str, str]] = {}
    new: dict[str, dict[str, Any]] = {kind: {} for kind in COLLECTIONS}
    gone: set[str] = set()
    for item_id, asks in wanted.items():
        was = old.get(item_id)
        asks = [a for a in asks if not (a[1] == "set" and was == (a[2], a[3]))]
        if not asks:
            continue
        if len(asks) > 1:
            names = {a[0] for a in asks}
            refused.add(names, item_id, "被两个局同时动：只留归属局的那一处" if len(names) > 1 else "在分块里出现两次，只留一处")
            continue
        agent, action, kind, entry = asks[0]
        if action == "remove" and (was is None or was[0] != kind):
            refused.add([agent], item_id, f"不在 {kind} 里，没法删：从 remove 里去掉")
            continue
        if was is not None and was[0] != kind:
            refused.add([agent], item_id, f"这个编号已被 {was[0]} 占用：换一个编号")
            continue
        things = [thing for thing in (was and was[1], entry) if thing]
        if was is not None and item_id in standing:
            refused.add([agent], item_id, "在快照里已经建成（批过的分期、现状路或建筑对得上），按已建冻结，不许改、删：从本局分块里去掉，要动它写进 notes 交主控")
            continue
        if kind != "nodes":
            owners = {owner(kind, thing): thing for thing in things}  # 改前改后各归谁
            for who, thing in owners.items():
                if who is None:
                    keys = {"facilities": ("service", "prefab"), "zones": ("zone",), "links": ("net",), "removals": ("kind",)}.get(kind, ())
                    refused.add([agent], item_id, f"无法归类（{'，'.join(f'{k}={thing.get(k)}' for k in keys)}）：在 plan_parts.py 的归属表里加一行")
                elif who != agent:
                    refused.add([agent], item_id, f"归 {who}：从本局分块里删掉，意见写进 notes")
            phases = {thing.get("phase") for thing in things}
            busy = sorted(started & phases)
            if was is not None and busy and not (item_id in unbuilt and len(phases) == 1):
                refused.add([agent], item_id, f"在已开工的第 {'、'.join(map(str, busy))} 期，除了确知没建成的条目，不许改、删")
            elif item_id in sent:
                refused.add([agent], item_id, "的施工步骤已经在工单里发出过，不许改、删或复用编号：从本局分块里去掉，要动它写进 notes 交主控")
        changes[item_id] = agent, "removed" if action == "remove" else "replaced" if was else "added"
        if action == "remove":
            gone.add(item_id)
        else:
            new[kind][item_id] = entry

    merged = dict(plan)
    for kind in COLLECTIONS:
        if not new[kind] and not any(old[i][0] == kind for i in gone):
            continue
        items = [new[kind].get(item["id"], item) for item in plan.get(kind) or [] if item["id"] not in gone]
        merged[kind] = items + [entry for item_id, entry in new[kind].items() if item_id not in old]

    before, after = _node_users(plan), _node_users(merged)
    for item_id, (agent, action) in changes.items():
        if (old[item_id][0] if item_id in old else None) == "nodes":
            others = {owner("links", link) for link in before[item_id] + after[item_id]} - {agent}
            if others:
                refused.add([agent], item_id, f"是节点，还被 {'、'.join(sorted(map(str, others)))} 的线用着：只有用它的线全归本局才能挪或删，另起一个新节点")
            if any(link["id"] in sent | standing or link.get("phase") in started and link["id"] not in unbuilt for link in before[item_id]):
                refused.add([agent], item_id, "是已开工道路或轨道用着的节点，不许挪删：另起一个新节点")
        elif item_id in new["nodes"] and not any(owner("links", link) == agent for link in after[item_id]):
            refused.add([agent], item_id, "是新节点，但本局没有线用它：删掉，或把用它的线一起交来")

    for name, given in prefabs.items():
        known = (plan.get("prefabs") or {}).get(name)
        differ = [agent for agent, info in given.items() if known is not None and info != known]
        if differ:
            refused.add(differ, f"prefabs.{name}", "与方案里已有的内容不同：从分块里删掉，沿用方案里的")
        elif known is None and any(info != next(iter(given.values())) for info in given.values()):
            refused.add(given, f"prefabs.{name}", "两个局给的内容不一样：核对 cs2_prefab_info 后只留一份")
        elif known is None:
            merged["prefabs"] = {**(merged.get("prefabs") or {}), name: next(iter(given.values()))}

    for item_id, link in new["links"].items():
        info = (merged.get("prefabs") or {}).get(str(link.get("prefab"))) or {}
        net = TYPE_NETS.get(str(info.get("type")))
        if net and link.get("net") != net:
            refused.add([changes[item_id][0]], item_id,
                        f"的预制件 {link.get('prefab')} 是 {info['type']}，net 只能是 {net}（归 {NET_OWNERS[net]}）："
                        f"换成 {link.get('net')} 用的预制件，或从本局分块里删掉")

    fills: list[dict[str, Any]] = []
    numbers = {p["no"] for p in plan["phases"]}
    for agent, part in sorted(parts.items()):
        entries = part.get("zone_fill") or []
        if not isinstance(entries, list):
            refused.add([agent], "zone_fill", "须是数组")
            continue
        if entries and agent not in (LANDUSE, INDUSTRY):
            refused.add([agent], "zone_fill", "只给用地和产业两局用，删掉")
            continue
        for entry in entries:
            entry = entry if isinstance(entry, dict) else {}
            item_id, rect = entry.get("id"), entry.get("rect")
            if not (cp._is_text(item_id) and "/" not in item_id and "#" not in item_id and cp._is_int(entry.get("phase"))
                    and entry.get("phase") in numbers and cp._is_text(entry.get("zone"))
                    and entry.get("density") in ("low", "medium", "high") and isinstance(rect, list) and len(rect) == 4
                    and all(map(cp._is_num, rect))):
                refused.add([agent], f"zone_fill {item_id}", "须有 id、方案里的 phase、zone、density（low/medium/high）和 rect [x0, z0, x1, z1]")
                continue
            if owner("zones", entry) != agent:
                refused.add([agent], item_id, f"的区划 {entry['zone']} 归 {owner('zones', entry) or '（归属表认不出）'}：从本局分块里删掉")
            if cp._named_density(entry["zone"]) not in (None, entry["density"]):
                refused.add([agent], item_id, f"的区划名 {entry['zone']} 与 density={entry['density']} 对不上：两个改成一致")
            if "from" in entry and (why := _from_error(entry["from"], snapshot)):
                refused.add([agent], item_id, why)
            twin = next((f["agent"] for f in fills if f["id"] == item_id), None)
            if twin:
                refused.add({agent, twin}, item_id, "这个 zone_fill 编号用了两次：换一个")
            fills.append({**entry, "agent": agent})
    return merged, changes, fills, sent, refused


def assemble(plan: dict[str, Any], parts: dict[str, dict[str, Any]], plan_path: str | Path,
             snapshot: dict[str, Any]) -> tuple[dict[str, Any], dict[str, tuple[str, str]], dict[str, Any], list[dict[str, Any]]]:
    """并好分块、查过格式和引用、展开 zone_fill。返回（新方案, 改动, zone_fill 结果, 拒绝理由）。"""
    errors = cp._format_errors(plan)
    if errors:
        raise ValueError(f"BAD_PLAN: {errors[0]['message']}")
    merged, changes, fills, sent, refused = combine(plan, parts, plan_path, snapshot)
    if not refused:
        items = {str(item.get("id")): item for kind in COLLECTIONS for item in merged.get(kind) or []}
        for error in cp._format_errors(merged):
            named = [str(i) for i in (*error["ids"], *(word.split("/")[0] for word in error["message"].split()))]
            # 出错条目引用的节点、路段、站点被谁动过，也算谁的。
            for item in [items[i] for i in named if i in items]:
                stops = item.get("stops") if isinstance(item.get("stops"), list) else []
                named += [str(item[key]) for key in ("from", "to", "link", "depot") if key in item] + list(map(str, stops))
            agents = {changes[i][0] for i in named if i in changes}  # 引用方和被删改的一方都点名
            refused.add(agents or parts, error["ids"][0] if error["ids"] else None,
                        f"合并后不合格：{error['message']}。改本局分块里这一条，或它引用、被引用的条目")
    summary: dict[str, Any] = {}
    zones: list[tuple[dict[str, Any], str]] = []
    if fills and not refused:
        try:
            zones, summary = fill_zones(merged, fills, snapshot)
        except _Unfillable as exc:
            for label, agents, source, why in exc.rows:
                refused.add(agents | ({changes[source][0]} if source in changes else set()), label, why)
    if zones:
        taken = {item["id"] for kind in COLLECTIONS for item in merged.get(kind) or []}
        for zone, agent in zones:
            if zone["id"] in taken:
                refused.add([agent], zone["id"], "是 zone_fill 展开出的编号，方案里已经有了：换 zone_fill 的 id")
            elif zone["id"] in sent:
                refused.add([agent], zone["id"], "是 zone_fill 展开出的编号，工单已经发出过：换 zone_fill 的 id")
            changes[zone["id"]] = agent, "zone_fill"
        merged = {**merged, "zones": [*(merged.get("zones") or []), *(zone for zone, _ in zones)]}
    if not refused:  # 放在最后：hold 可以点名本次新增的和 zone_fill 展开出的编号
        for agent, part in sorted(parts.items()):
            _check_mayor(agent, part, merged, refused)
            _check_tia(agent, part, merged, refused, plan_path)
    return merged, changes, summary, list(refused)


ASK_STATES = ("等答复", "未到时候")  # 分块只能提问
ANSWER_KEYS = ("quote", "date", "release", "delegation")


def _mayor_errors(item: Any, merged: dict[str, Any]) -> list[str]:
    """只查格式；扣没扣对由 consultation.py 在登记批准时核。"""
    if not (isinstance(item, dict) and cp._is_text(item.get("text"))):
        return ["须是带 text 的对象"]
    errors = []
    phases = consultation._phase_list(item.get("phases"))
    if not phases or set(phases) - {p["no"] for p in merged["phases"]}:
        errors.append("要写 phases：方案里的期号列表")
    if any(one.get("state") not in ASK_STATES for one, _ in consultation._split(item)):
        errors.append(f"要写 state，只能是{'或'.join(ASK_STATES)}")
    parts = item.get("parts") if isinstance(item.get("parts"), list) else []
    if answered := [key for key in ANSWER_KEYS if any(isinstance(one, dict) and key in one for one in (item, *parts))]:
        errors.append(f"不能带 {'、'.join(answered)}：市长的答复只在会诊记录里填")
    for k, (one, _) in enumerate(consultation._split(item), 1):
        if "hold" in one and (bad := consultation._targets(merged, one["hold"])[1]):
            errors.append(f"{f'第 {k} 项' if parts else ''}的 hold 认不出：{'、'.join(bad)}")
    return errors


def _check_mayor(agent: str, part: dict[str, Any], merged: dict[str, Any], refused: _Refusals) -> None:
    items = part.get("mayor") or []
    if not isinstance(items, list):
        refused.add([agent], "mayor", "须是数组")
        return
    for n, item in enumerate(items, 1):
        for message in _mayor_errors(item, merged):
            refused.add([agent], f"mayor 第 {n} 条", message)


def _check_tia(agent: str, part: dict[str, Any], merged: dict[str, Any], refused: _Refusals, plan_path: str | Path) -> None:
    items = part.get("tia") or []
    if not isinstance(items, list):
        refused.add([agent], "tia", "须是数组")
        return
    facilities, asked = {f["id"]: f for f in merged.get("facilities") or []}, set(consultation.tia_facilities(merged))
    asked |= {row.get("facility") for row in consultation.tia_rows(merged, plan_path)}  # 登记过的，改成别的设施后也要能改认定
    seen: set[str] = set()
    for n, item in enumerate(items, 1):
        label, ids = f"tia 第 {n} 条", item.get("facilities") if isinstance(item, dict) else None
        if not (isinstance(ids, list) and ids and all(map(cp._is_text, ids)) and cp._is_text(item.get("basis"))
                and item.get("result") in consultation.TIA_RESULTS):
            refused.add([agent], label, f"须有 facilities（设施编号列表）、result（{'或'.join(consultation.TIA_RESULTS)}）和 basis（为什么）")
            continue
        for item_id in ids:
            if item_id not in asked:
                refused.add([agent], label, f"的 {item_id} {'不在这里认定' if item_id in facilities else '方案里没有'}：只收车站、码头、机场、货运站、大学、大医院，"
                                            "高密分区、商业加密和地标照旧走 TIA")
            elif (who := owner("facilities", facilities[item_id])) != agent:
                refused.add([agent], label, f"的 {item_id} 归 {who or '（归属表认不出）'} 认定，写在这里不算：从本局分块里删掉")
            elif item_id in seen:
                refused.add([agent], label, f"的 {item_id} 在分块里认定了两次：只留一处")
            seen.add(item_id)


# ------------------------------------------------------------------ zone_fill

MIN_SIDE_CELLS = 2  # 实测快照里长出的住宅、商业、工业建筑最小占地 16×16 m，比它窄的框长不出房
SLOPE_MAX_PCT = {"low": 12.0, "medium": 6.0, "high": 6.0}  # AGENTS.md §5：6% 以内是平地，6–12% 只做低密，更陡禁建
GROWN_KINDS = ("residential", "commercial", "industrial", "office")  # 长出来的房子只让开占地，别的现有建筑按设施让 8 m
REASONS = ("未购或图外", "离路远", "水面", "陡坡", "道路轨道", "设施", "现有建筑", "遗迹", "预留地", "开采区", "已有分区", "已划空格",
           "别类空格", "斜网格", "太碎")


class _Grid:
    """一块矩形里的 8 m 格，与世界坐标对齐；每行用一个整数的各个位表示各列。"""

    def __init__(self, rect: tuple[float, float, float, float]) -> None:
        x0, z0, x1, z1 = rect
        self.i0, self.j0 = math.ceil(x0 / CELL_M), math.ceil(z0 / CELL_M)
        self.wide = max(0, math.floor(x1 / CELL_M) - self.i0)
        self.deep = max(0, math.floor(z1 / CELL_M) - self.j0)
        self.box = self.i0 * CELL_M, self.j0 * CELL_M, (self.i0 + self.wide) * CELL_M, (self.j0 + self.deep) * CELL_M

    def x(self, i: int) -> float:
        return (self.i0 + i + 0.5) * CELL_M

    def z(self, j: int) -> float:
        return (self.j0 + j + 0.5) * CELL_M

    def rows(self) -> list[int]:
        return [0] * self.deep

    def span(self, low: int, high: int, limit: int) -> range:
        return range(max(0, low), min(limit, high))

    def bits(self, i0: int, i1: int) -> int:
        """世界列号 [i0, i1) 在本块里的位。"""
        a, b = max(0, i0 - self.i0), min(self.wide, i1 - self.i0)
        return ((1 << (b - a)) - 1) << a if b > a else 0

    def touches(self, box: tuple[float, float, float, float]) -> bool:
        return box[0] < self.box[2] and box[2] > self.box[0] and box[1] < self.box[3] and box[3] > self.box[1]

    def strip(self, mask: list[int], a: cp.Point, b: cp.Point, reach: float) -> None:
        """格心离线段 ab 不超过 reach 的格子。"""
        if not self.touches((min(a[0], b[0]) - reach, min(a[1], b[1]) - reach, max(a[0], b[0]) + reach, max(a[1], b[1]) + reach)):
            return
        for j in self.span(math.floor((min(a[1], b[1]) - reach) / CELL_M) - self.j0,
                           math.ceil((max(a[1], b[1]) + reach) / CELL_M) - self.j0 + 1, self.deep):
            found = cp._reach_span(a, b, reach, self.z(j))
            if found:
                mask[j] |= self.bits(math.ceil(found[0] / CELL_M - 0.5), math.floor(found[1] / CELL_M - 0.5) + 1)

    def rect(self, mask: list[int], x0: float, z0: float, x1: float, z1: float) -> None:
        """与矩形重叠超过 0.5 m 的格子。"""
        bits = self.bits(math.floor((x0 + 0.5) / CELL_M), math.ceil((x1 - 0.5) / CELL_M))
        for j in self.span(math.floor((z0 + 0.5) / CELL_M) - self.j0, math.ceil((z1 - 0.5) / CELL_M) - self.j0, self.deep):
            mask[j] |= bits

    def polygon(self, mask: list[int], polygon: list[cp.Point]) -> None:
        """与多边形重叠超过 0.5 m 的格子：格心在里面的，加上被边压到的。"""
        for i, j in self.cells(cp._bbox(polygon)):
            if point_in_polygon((self.x(i), self.z(j)), polygon):
                mask[j] |= 1 << i
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            size = math.dist(a, b)
            if size:
                lean = (abs(a[0] - b[0]) + abs(a[1] - b[1])) / size
                self.strip(mask, a, b, CELL_M / 2 * lean - 0.5)

    def cells(self, box: tuple[float, float, float, float]) -> Iterable[tuple[int, int]]:
        for j in self.span(math.floor(box[1] / CELL_M) - self.j0, math.ceil(box[3] / CELL_M) - self.j0, self.deep):
            for i in self.span(math.floor(box[0] / CELL_M) - self.i0, math.ceil(box[2] / CELL_M) - self.i0, self.wide):
                yield i, j

    def lot(self, mask: list[int], lot: cp.Box) -> None:
        """与可能转了角度的占地框重叠的格子。"""
        box = cp._bbox(cp._corners(lot))
        if not self.touches(box):
            return
        for i, j in self.cells(box):
            if cp._overlaps(((self.x(i), self.z(j)), (1.0, 0.0), CELL_M / 2, CELL_M / 2), lot):
                mask[j] |= 1 << i


def _pack(free: list[int]) -> list[tuple[int, int, int, int]]:
    """把空格从大到小切成整矩形 (列, 行, 宽, 深)，两边都至少 MIN_SIDE_CELLS 格。free 里留下没切走的格。"""
    low = MIN_SIDE_CELLS

    def run(row: int, i: int) -> int:
        rest = ~(row >> i)
        return (rest & -rest).bit_length() - 1

    def best(i: int, j: int) -> tuple[int, int, int, int, int] | None:
        """以 (i, j) 为左下角的最大矩形。"""
        width, area, found = run(free[j], i), 0, None
        for k in range(j, len(free)):
            width = min(width, run(free[k], i))
            if width < low:
                break
            deep = k - j + 1
            if deep >= low and width * deep > area:
                area, found = width * deep, (-width * deep, j, i, width, deep)
            if width * (len(free) - j) <= area:
                break
        return found

    out: list[tuple[int, int, int, int]] = []
    for edges_only in (True, False):  # 先从左边或下边靠着障碍的格起切，够用且快；第二遍收剩下的
        heap = []
        for j in range(len(free) - low + 1):
            block = free[j]
            for k in range(1, low):
                block &= free[j + k]
            for k in range(1, low):
                block &= block >> 1
            if edges_only and j:
                block &= ~(free[j] << 1) | ~free[j - 1]
            while block:
                bit = block & -block
                block ^= bit
                found = best(bit.bit_length() - 1, j)
                if found:
                    heap.append(found)
        heapq.heapify(heap)
        while heap:
            _, j, i, width, deep = heapq.heappop(heap)
            block = ((1 << width) - 1) << i
            if all(free[k] & block == block for k in range(j, j + deep)):
                for k in range(j, j + deep):
                    free[k] &= ~block
                out.append((i, j, width, deep))
            else:
                found = best(i, j)
                if found:
                    heapq.heappush(heap, found)
    return out


def _from_names(value: Any) -> set[str]:
    return {name.casefold() for name in ([value] if isinstance(value, str) else value)}


def _from_error(value: Any, snapshot: dict[str, Any] | None) -> str | None:
    names = [value] if isinstance(value, str) else value
    if not (isinstance(names, list) and names and all(map(cp._is_text, names))):
        return "的 from 须是一个分区名或分区名数组"
    if snapshot is None:
        return None
    block = snapshot.get(cp.sc.ZONED_EMPTY_BLOCK)
    if not (isinstance(block, dict) and isinstance(block.get("zones"), list) and isinstance(block.get("cells"), list)):
        return "带了 from，但这份快照没有 zoned_empty（已划还空着的格子位置）：重采快照再展开"
    known = {str(name).casefold() for name in block["zones"]}
    if missing := [name for name in names if name.casefold() not in known]:
        return f"的 from 里有快照没有的分区名 {'、'.join(missing)}：快照里有 {'、'.join(map(str, block['zones']))}"
    return None


class _Unfillable(ValueError):
    """zone_fill 展不开。rows 是 [(编号, 用 zone_fill 的局, 缺数据的条目或 None, 原因)]。"""

    def __init__(self, rows: list[tuple[str, set[str], str | None, str]]) -> None:
        super().__init__("；".join(f"{label} {why}" for label, _, _, why in rows))
        self.rows = rows


def fill_zones(plan: dict[str, Any], fills: list[dict[str, Any]],
               snapshot: dict[str, Any]) -> tuple[list[tuple[dict[str, Any], str]], dict[str, Any]]:
    """把 zone_fill 展开成分区框。返回（[(分区, 局)], {id: 框数、公顷、各种原因去掉的公顷}）。

    按（分期, 编号）的顺序展开，先展开的占掉的地后面的不再划。
    """
    terrain, tiles = cp._usable_terrain(snapshot), _map_tiles(snapshot)
    buildings = (snapshot.get("buildings") or {}).get("buildings")
    if terrain is None or tiles is None or not isinstance(buildings, list) or cp._existing_roads(snapshot) is None:
        raise ValueError("DATA_MISSING: zone_fill 要快照里的 terrain、map_tiles、buildings 和 road_graph 才能避让")

    low, res, cell = float(terrain["worldMin"]), terrain["resolution"], float(terrain["cellSize"])
    high = low + res * cell
    stuck: list[tuple[str, set[str], str | None, str]] = [
        (f["id"], {f["agent"]}, None, f"的 rect 超出地图（x、z 须在 {low:.0f} 到 {high:.0f} 之间）：改成图内的米坐标")
        for f in fills if not all(low <= v <= high for v in f["rect"])]
    users = {f["agent"] for f in fills}

    def unknown(source: str, exc: Exception) -> None:
        why = f"缺数据，zone_fill 让不开它（{exc}）：在它所属分块的 set.prefabs 里附上 cs2_prefab_info 响应"
        stuck.append((source, users, source, why))

    pieces, carried = cp._network(plan)
    roads = cp._roads_by_id(plan, carried)
    sites = {}
    lots = cp.extraction_lots(plan)  # 开采区的占位建筑
    for f in [*(plan.get("facilities") or []), *lots]:
        try:
            sites[f["id"]] = cp._site(plan, f, roads)
        except cp.DataMissing as exc:
            if f["place"] != "stop":
                unknown(f["id"], exc)
    for source, prefab in {p.source: p.prefab for p in pieces if p.net in ("road", "track")}.items():
        try:
            cp._prefab_number(plan, prefab, "network", "width")
        except cp.DataMissing as exc:
            unknown(source, exc)
    if stuck:
        raise _Unfillable(stuck)
    joined = cp._check_network(plan, pieces, snapshot, sites, terrain, cp._Report())
    built = joined[1] if joined else {}
    existing = cp._existing_roads(snapshot) or []

    # 能给地块供路的线，口径同 city_plan._zone_cover。
    twins = {k for i, found in built.items() if pieces[i].net == "road" for k in found}
    lines = [(0, cp._road_points(road), road.get("prefab")) for k, road in enumerate(existing)
             if k not in twins and not road.get("partOfBuilding")]
    paved = [(cp._road_points(road), cp._half_width(plan, road.get("prefab")))
             for road in [*existing, *(cp._existing_tracks(snapshot) or [])]]
    for p in pieces:
        if p.net not in ("road", "track"):
            continue
        marks = list(cp._samples(p.points, CELL_M))
        spans = [([p.points[n], p.points[n + 1]], 0.0) for n in range(len(p.points) - 1)] if p.e1 == p.e2 == 0 else [
            ([a, b], p.elevation((fa + fb) / 2)) for (a, fa), (b, fb) in zip(marks, marks[1:])]
        half = cp._half_width(plan, p.prefab)
        paved += [(points, half) for points, height in spans if abs(height) < cp.LEVEL_GAP_M]
        if p.net == "road" and p.road_class != "expressway":
            lines += [(p.phase, points, p.prefab) for points, height in spans if abs(height) < cp.ELEVATION_LIMIT_M]
    serving = [(no, points, cp._half_width(plan, prefab) + cp.ZONE_DEPTH_M)
               for no, points, prefab in lines if cp._serves_lots(prefab)]

    slopes = _slope_grid([terrain["heights"][n * res:(n + 1) * res] for n in range(res)], cell)

    def sample(value: float) -> int:
        return min(res - 1, max(0, int((value - low) / cell)))

    done = [(cp._rect(z["rect"]), str(z.get("zone")).casefold()) for z in plan.get("zones") or []]
    zones: list[tuple[dict[str, Any], str]] = []
    summary: dict[str, Any] = {}

    def guard(grid: _Grid, phase: int, take: Any, dx: float = 0.0, dz: float = 0.0) -> None:
        """让开设施、现有建筑、遗迹、预留地和开采区。grid 的坐标是世界坐标减 (dx, dz)。"""
        def lot_at(box: cp.Box, clear: float) -> cp.Box:
            (x, z), axis, wide, deep = box
            return (x - dx, z - dz), axis, wide + clear, deep + clear

        def outline(polygon: list[Any]) -> list[cp.Point]:
            return [(x - dx, z - dz) for x, z in map(cp._xz, polygon)]

        mask = grid.rows()
        for f in plan.get("facilities") or []:
            if f["id"] in sites and f["place"] != "stop":
                grid.lot(mask, lot_at(cp._lot_box(f, sites[f["id"]]), cp.ZONE_CLEAR_M))
        take("设施", mask)

        standing, ruins = grid.rows(), grid.rows()
        # 本期和更早退区清单里的楼会先拆掉，这块地照样划。
        leaving = [entry for item in plan.get("dezones") or [] if item["phase"] <= phase
                   for entry in item.get("demolish") or []]
        for item in buildings:
            position, lot = item.get("position") or {}, item.get("lotMeters") or {}
            if not (cp._is_num(position.get("x")) and cp._is_num(position.get("z"))) \
                    or any(cp.same_building(entry, item) for entry in leaving):
                continue
            ruin = str(item.get("prefab")).casefold().startswith(cp.SCENERY_PREFIX)
            clear = cp.SCENERY_CLEAR_M if ruin else 0.0 if item.get("kind") in GROWN_KINDS and lot else cp.ZONE_CLEAR_M
            box = cp._box((position["x"], position["z"]), float(item.get("facingDegrees") or 0),
                          lot.get("width") or 0.0, lot.get("depth") or 0.0)
            grid.lot(ruins if ruin else standing, lot_at(box, clear))
        take("现有建筑", standing)
        take("遗迹", ruins)

        mask = grid.rows()
        for reserve in plan.get("reserves") or []:
            if abs(cp.sc.Z_LAYER_OFFSETS_M[reserve.get("z_layer") or "0m"]) >= cp.LEVEL_GAP_M:
                continue
            grid.polygon(mask, outline(reserve["polygon"]))
        take("预留地", mask)

        mask = grid.rows()
        for item in plan.get("extractions") or []:
            grid.polygon(mask, outline(item["polygon"]))
        for lot in lots:
            if lot["id"] in sites:
                grid.lot(mask, lot_at(cp._lot_box(lot, sites[lot["id"]]), cp.ZONE_CLEAR_M))
        take("开采区", mask)

    def rezone(fill: dict[str, Any], removed: dict[str, int]) -> list[list[float]]:
        """带 from 的条目：只把 from 里那些分区的空格拼成框。每套网格偏移单独拼。"""
        names, block = _from_names(fill["from"]), snapshot[cp.sc.ZONED_EMPTY_BLOCK]
        listed = [str(name).casefold() for name in block["zones"]]
        x0, z0, x1, z1 = cp._rect(fill["rect"])
        grids: dict[tuple[float, float], set[tuple[float, float]]] = defaultdict(set)
        others: list[tuple[float, float]] = []
        for x, z, k, *_ in block["cells"]:
            if listed[k] not in names:
                others.append((x, z))
            elif x0 <= x <= x1 and z0 <= z <= z1:
                grids[x % CELL_M, z % CELL_M].add((x, z))

        rects: list[list[float]] = []
        for (ox, oz), cells in sorted(grids.items(), key=lambda g: (-len(g[1]), g[0])):
            if not {ox, oz} <= {0, CELL_M / 2}:
                removed["斜网格"] += len(cells)
                continue
            dx, dz = ox - CELL_M / 2, oz - CELL_M / 2  # 平移后这套格子与 _Grid 对齐
            cells = [(x - dx, z - dz) for x, z in cells
                     if not any(a < x < c and b < z < d for a, b, c, d in rects)]  # 另一套网格的框已经划到的不重复出
            if not cells:
                continue
            half = CELL_M / 2
            grid = _Grid((min(x for x, _ in cells) - half, min(z for _, z in cells) - half,
                          max(x for x, _ in cells) + half, max(z for _, z in cells) + half))
            free = grid.rows()
            for x, z in cells:
                free[math.floor(z / CELL_M) - grid.j0] |= 1 << (math.floor(x / CELL_M) - grid.i0)

            def take(reason: str, mask: list[int]) -> None:
                for j, bits in enumerate(mask):
                    removed[reason] += (free[j] & bits).bit_count()
                    free[j] &= ~bits

            guard(grid, fill["phase"], take, dx, dz)
            mask = grid.rows()
            for (a, b, c, d), zone in done:
                if zone not in names:  # from 那几类的旧框正是要改划的地
                    grid.rect(mask, a - dx, b - dz, c - dx, d - dz)
            take("已有分区", mask)
            mask = grid.rows()
            for x, z in others:  # 格心放宽 1 m，口径同下面的“已划空格”
                grid.rect(mask, x - dx - 1.5, z - dz - 1.5, x - dx + 1.5, z - dz + 1.5)
            take("别类空格", mask)

            rects += [[(grid.i0 + i) * CELL_M + dx, (grid.j0 + j) * CELL_M + dz,
                       (grid.i0 + i + width) * CELL_M + dx, (grid.j0 + j + deep) * CELL_M + dz]
                      for i, j, width, deep in _pack(free)]
            removed["太碎"] += sum(bits.bit_count() for bits in free)
        return sorted(rects, key=lambda r: (r[1], r[0]))

    def emit(fill: dict[str, Any], rects: list[list[float]], removed: dict[str, int]) -> None:
        # validate 另要求框四周 ZONE_REACH_M 内有路中线：宽路外侧最远的小框过不了，直接用它的检查筛掉。
        report = cp._Report()
        cp._check_zones({"zones": [{"id": str(n), "phase": fill["phase"], "rect": rect} for n, rect in enumerate(rects)]},
                        pieces, {}, snapshot, report)
        far = {int(e["ids"][0]) for e in report.errors}
        removed["离路远"] += sum(round((x1 - x0) * (z1 - z0) / CELL_M ** 2) for x0, z0, x1, z1 in (rects[n] for n in far))
        kept = [rect for n, rect in enumerate(rects) if n not in far]
        for n, rect in enumerate(kept, 1):
            zones.append(({"id": f"{fill['id']}-{n}", "phase": fill["phase"], "zone": fill["zone"],
                           "density": fill["density"], "rect": rect}, fill["agent"]))
            done.append((tuple(rect), fill["zone"].casefold()))
        hectares = CELL_M * CELL_M / 10000
        summary[fill["id"]] = {"rects": len(kept), "ha": round(sum((x1 - x0) * (z1 - z0) for x0, z0, x1, z1 in kept) / 10000, 2),
                               "removed_ha": {k: round(removed[k] * hectares, 2) for k in REASONS if removed[k]}}

    for fill in sorted(fills, key=lambda f: (f["phase"], f["id"])):
        if "from" in fill:
            removed = Counter()
            emit(fill, rezone(fill, removed), removed)
            continue
        grid = _Grid(cp._rect(fill["rect"]))
        everything = grid.bits(grid.i0, grid.i0 + grid.wide)
        free = [everything] * grid.deep
        removed: dict[str, int] = Counter()

        def take(reason: str, mask: list[int]) -> None:
            for j, bits in enumerate(mask):
                removed[reason] += (free[j] & bits).bit_count()
                free[j] &= ~bits

        owned, closed = grid.rows(), grid.rows()
        for tile in tiles:
            b = tile["bounds"]
            grid.rect(owned if tile["owned"] else closed, b["minX"], b["minZ"], b["maxX"], b["maxZ"])
        take("未购或图外", [everything & (~have | shut) for have, shut in zip(owned, closed)])

        near = grid.rows()
        for no, points, reach in serving:
            if no <= fill["phase"]:
                for a, b in zip(points, points[1:]):
                    grid.strip(near, a, b, reach)
        take("离路远", [everything & ~bits for bits in near])

        wet, steep = grid.rows(), grid.rows()
        limit = SLOPE_MAX_PCT[fill["density"]]
        for j in range(grid.deep):
            row = sample(grid.z(j))
            for i in range(grid.wide):
                col = sample(grid.x(i))
                if terrain["waterDepths"][row * res + col] > cp.WATER_DEPTH_M:
                    wet[j] |= 1 << i
                elif slopes[row][col] > limit:
                    steep[j] |= 1 << i
        take("水面", wet)
        take("陡坡", steep)

        mask = grid.rows()
        for points, half in paved:
            for a, b in zip(points, points[1:]):
                size = math.dist(a, b)
                if size:
                    # 格子沿路的法线方向探出多远，重叠超过 0.5 m 才算压到路面。
                    lean = (abs(a[0] - b[0]) + abs(a[1] - b[1])) / size
                    grid.strip(mask, a, b, half + CELL_M / 2 * lean - 0.5)
        take("道路轨道", mask)

        guard(grid, fill["phase"], take)
        mask = grid.rows()
        for rect, _ in done:
            grid.rect(mask, *rect)
        take("已有分区", mask)

        # 划了区还空着的格子也让开，不然会被改成别的区。游戏按格心在不在框里决定划不划，坐标取过整，放宽 1 m。
        cleared = [cp._rect(item["rect"]) for item in plan.get("dezones") or [] if item["phase"] <= fill["phase"]]
        mask = grid.rows()
        for x, z, *_ in (snapshot.get(cp.sc.ZONED_EMPTY_BLOCK) or {}).get("cells") or []:
            if not any(x0 < x < x1 and z0 < z < z1 for x0, z0, x1, z1 in cleared):
                grid.rect(mask, x - 1.5, z - 1.5, x + 1.5, z + 1.5)
        take("已划空格", mask)

        rects = [[float((grid.i0 + i) * CELL_M), float((grid.j0 + j) * CELL_M),
                  float((grid.i0 + i + width) * CELL_M), float((grid.j0 + j + deep) * CELL_M)]
                 for i, j, width, deep in sorted(_pack(free), key=lambda r: (r[1], r[0]))]
        removed["太碎"] = sum(bits.bit_count() for bits in free)
        emit(fill, rects, removed)
    # 两个局圈到同一片时点名对方：地归先展开的一方。
    boxes = [(f, cp._rect(f["rect"])) for f in fills]
    for fill, (x0, z0, x1, z1) in boxes:
        shared = [{"agent": f["agent"], "id": f["id"], "takes_first": (f["phase"], f["id"]) < (fill["phase"], fill["id"])}
                  for f, (a0, b0, a1, b1) in boxes
                  if f["agent"] != fill["agent"] and a0 < x1 and x0 < a1 and b0 < z1 and z0 < b1]
        if shared:
            summary[fill["id"]]["contested"] = shared
        if not isinstance(snapshot.get(cp.sc.ZONED_EMPTY_BLOCK), dict):
            summary[fill["id"]]["note"] = "这份快照没存已划空格的位置，没有让开它们，可能把空着的别类分区改掉；重采快照再展开"
    return zones, summary


# ------------------------------------------------------------------ 问题分发与命令

def distribute(plan: dict[str, Any], result: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """validate 的错误和警告按 ids、reserve 分给各局；涉及几个局就各发一份，找不到归属的归 main。

    ids 是预制件名时发给用它的局；要改 phases 的另发一份给 main。
    """
    owners: dict[str, set[str]] = defaultdict(set)
    uses: dict[str, set[str]] = defaultdict(set)  # 预制件名 → 用它的局
    for kind in COLLECTIONS:
        if kind != "nodes":
            for item in plan.get(kind) or []:
                who = owner(kind, item) or "main"
                owners[item["id"]].add(who)
                for key in ("prefab", "minor", "major", "variant"):
                    if item.get(key):
                        uses[str(item[key])].add(who)
    for node, links in _node_users(plan).items():
        if node not in owners:
            owners[node] = {owner("links", link) or "main" for link in links}
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for level in ("errors", "warnings"):
        for found in result[level]:
            names: set[str] = set()
            for i in map(str, found["ids"]):
                # 拆段编号是 <link>#<序号>，网格边是 <网格>/x0/1。
                names |= owners.get(i) or owners.get(re.split(r"[#/]", i)[0]) or uses.get(i) or set()
            names |= owners.get(str(found.get("reserve")), set())
            if found.get("field") == "resource_use":  # 缺资源用法的没有条目可认，归产业局
                names.add(INDUSTRY)
            if found.get("agent"):  # 缺整类的没有条目可认，结论里写明归哪个局
                names.add(found["agent"])
            if str(found.get("field")).startswith("phases["):
                names.add("main")
            row = {"level": level[:-1], **{k: found[k] for k in ("code", "ids", "phase", "message")}}
            for name in sorted(names) or ["main"]:
                out[name].append(row)
    return dict(out)


def _in_phases(found: dict[str, Any], phases: list[int] | None) -> bool:
    return not phases or found["phase"] is None or found["phase"] in phases


def _counts(changes: dict[str, tuple[str, str]]) -> dict[str, dict[str, int]]:
    out: dict[str, Counter] = defaultdict(Counter)
    for agent, action in changes.values():
        out[agent][action] += 1
    return {agent: dict(out[agent]) for agent in sorted(out)}


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


BRIEF_BYTES = 4096


def entries(plan: dict[str, Any], agent: str, ids: list[str]) -> dict[str, Any]:
    """按编号给本局条目的全文，线带上两端节点（节点本身不分归属）。超长的列在 omitted，下次再要。"""
    nodes = {node["id"]: node for node in plan.get("nodes") or []}
    found = {item["id"]: (kind, item) for kind in COLLECTIONS for item in plan.get(kind) or []
             if kind == "nodes" or owner(kind, item) == agent}
    out: dict[str, Any] = {"agent": agent, "base_sha256": cp.plan_sha256(plan), "items": [],
                           "missing": [i for i in ids if i not in found], "omitted": []}
    for item_id in [i for i in ids if i in found]:
        kind, item = found[item_id]
        row = {"kind": kind, "entry": item}
        if ends := [nodes[item[end]] for end in ("from", "to") if item.get(end) in nodes]:
            row["nodes"] = ends
        out["items"].append(row)
        if _size(out) > BRIEF_BYTES and len(out["items"]) > 1:
            out["items"].pop()
            out["omitted"].append(item_id)
    return out


def _validate(plan: dict[str, Any], snapshot: dict[str, Any], plan_path: str | Path,
              base: dict[str, Any] | None = None) -> dict[str, Any]:
    """和编单同一口径：工单里发出过的改建、退区不按没做过的报。base 是并入分块前的总规。"""
    folder = Path(plan_path).resolve().parent.parent / "work-orders"
    reworked = cp.sent_changes(plan, folder, snapshot) | (cp.sent_changes(base, folder, snapshot) if base else set())
    return cp.validate(plan, snapshot, reworked=reworked, done=consultation.passed_phases(plan, plan_path),
                       plan_path=plan_path)


def _categories(plan: dict[str, Any], snapshot: dict[str, Any], agent: str) -> dict[str, Any]:
    """这个局该回答的必查类别和现在的状态；没有该回答的就不带这一项。"""
    found = plan_completeness.status(plan, snapshot, agent, cp.RESOURCE_LABELS)
    if not found:
        return {}
    out: dict[str, Any] = {"categories": found}
    if "缺" in found.values():
        out["categories_how"] = ("缺的补上设施或线路；不做就写 category_use {id,type,use:none|hold,reason}，type 是括号里的词"
                                 + ("；资源仍写 resource_use" if agent == INDUSTRY else ""))
        ha = consultation._zone_ha(plan.get("zones") or [])
        if ha < consultation.LARGE_PLAN_HA:  # validate 只查大范围总规，小改动不用为这张清单改总规、重新报批
            out["categories_how"] = (f"现在分区 {ha:.0f} ha，不到 {consultation.LARGE_PLAN_HA:.0f} ha，清单不强制，"
                                     f"小改动不用补。编大范围总规时：{out['categories_how']}")
    return out


def brief(plan: dict[str, Any], agent: str, plan_path: str | Path, snapshot: dict[str, Any] | None,
          phases: list[int] | None = None) -> dict[str, Any]:
    """给一个局看的摘要，压在 BRIEF_BYTES 以内。"""
    items: dict[str, Any] = {}
    mine: set[str] = set()
    for kind in COLLECTIONS:
        if kind == "nodes":
            continue
        owned = [item for item in plan.get(kind) or [] if owner(kind, item) == agent
                 and (not phases or item.get("phase") in (None, *phases))]
        if not owned:
            continue
        spread = Counter(item.get("phase") for item in owned if item.get("phase") is not None)
        items[kind] = {"count": len(owned), "phases": {str(no): spread[no] for no in sorted(spread)}}
        mine |= {str(item[key]) for item in owned for key in ("prefab", "minor", "major", "variant") if item.get(key)}
    sha = cp.plan_sha256(plan)
    out = {"agent": agent, "proposal_id": plan.get("proposal_id"), "base_sha256": sha, "scope": AGENTS[agent],
           "started_phases": [p["no"] for p in plan["phases"] if consultation.started(plan, p["no"], plan_path, plan_sha=sha)],
           "items": items, "prefabs": {"mine": sorted(mine), "other": sorted(set(plan.get("prefabs") or {}) - mine)},
           "problems": [], **_categories(plan, snapshot or {}, agent)}
    if snapshot is None:
        out["problems_note"] = "没有快照，没跑校验；用 --snapshot 指定"
        return out
    found = [row for row in distribute(plan, _validate(plan, snapshot, plan_path)).get(agent, []) if _in_phases(row, phases)]
    out["problem_counts"] = dict(Counter(f"{row['level']}:{row['code']}" for row in found))
    out["omitted_problems"] = len(found)
    def trim() -> None:  # 超长先砍别局的预制件名，还超才少列问题
        while _size(out) > BRIEF_BYTES and out["prefabs"]["other"]:
            out["prefabs"]["other"].pop()
            out["prefabs"]["omitted"] = out["prefabs"].get("omitted", 0) + 1

    # 每类问题先出一条（没开工分期的优先），余下的位置再按没开工优先填满；一类问题不能整类看不见。
    started = set(out["started_phases"])
    queue = sorted(found, key=lambda row: row["phase"] in started)
    firsts = list({(row["level"], row["code"]): row for row in reversed(queue)}.values())[::-1]
    firsts.sort(key=lambda row: (row["level"] != "error", row["phase"] in started))
    for chars, ids in ((100, 4), (60, 2), (30, 1)):  # 种类多就把每条写短
        short = lambda row: {**row, "ids": row["ids"][:ids], "message": row["message"][:chars]}
        out["problems"] = [short(row) for row in firsts]
        trim()
        if _size(out) <= BRIEF_BYTES:
            break
    shown = {id(row) for row in firsts}
    for row in (row for row in queue if id(row) not in shown):
        out["problems"].append(short(row))
        trim()
        if _size(out) > BRIEF_BYTES:
            out["problems"].pop()
            break
    while _size(out) > BRIEF_BYTES and out["problems"]:
        out["problems"].pop()
    out["omitted_problems"] = len(found) - len(out["problems"])
    if out["omitted_problems"]:
        out["problems_note"] = "只列了一部分；完整清单用 check 看，合并后看分块目录的 <局>.problems.json"
    trim()
    while _size(out) > BRIEF_BYTES and out["problems"]:  # 上面那句说明本身也占字节
        out["problems"].pop()
        out["omitted_problems"] += 1
    return out


def check(plan: dict[str, Any], part_path: str | Path, plan_path: str | Path, snapshot: dict[str, Any],
          phases: list[int] | None = None) -> dict[str, Any]:
    """试拼这一份和同目录的其他分块。别的局有问题的分块先拿掉（列在 skipped 里），不挡本局自查。"""
    part = load_part(part_path)
    agent = part["agent"]
    parts, skipped = {agent: part}, {}
    for path in sorted(Path(part_path).parent.glob("*.json")):
        if path.stem in AGENTS and path.stem != agent:
            try:
                parts[path.stem] = load_part(path)
            except (OSError, ValueError) as exc:
                skipped[path.stem] = [str(exc)]
    while True:
        merged, changes, fills, refused = assemble(plan, parts, plan_path, snapshot)
        mine = [r for r in refused if agent in r["agents"]]
        others = {name for r in refused for name in r["agents"]} - {agent}
        if mine or not others:
            break
        for name in others:
            skipped[name] = [r["message"] for r in refused if name in r["agents"]]
            del parts[name]
    if mine:
        return {"ok": False, "agent": agent, "rejected": mine, "skipped": skipped}
    by_agent = distribute(merged, _validate(merged, snapshot, plan_path, plan))
    own = [row for row in by_agent.get(agent, []) if _in_phases(row, phases)]
    seen = {id(row) for row in by_agent.get(agent, [])}
    rest = {id(row) for name, rows in by_agent.items() if name != agent for row in rows} - seen
    return {"ok": True, "agent": agent, "base_sha256": cp.plan_sha256(plan), "with": sorted(set(parts) - {agent}),
            **_categories(merged, snapshot, agent),
            "changes": _counts(changes).get(agent, {}),
            "zone_fill": {f["id"]: fills[f["id"]] for f in part.get("zone_fill") or []}, "problems": own, "others": len(rest),
            "skipped": skipped}


def _guard_out(plan: dict[str, Any], plan_path: Path, out: Path) -> None:
    """--out 已经存在时只许盖总规方案，且不许是批准过的原件。"""
    if not out.is_file():
        return
    existing = load_json(str(out))
    phases = existing.get("phases") if isinstance(existing, dict) else None
    if not (isinstance(phases, list) and phases and all(isinstance(p, dict) for p in phases)):
        raise ValueError(f"OUT_NOT_PLAN: {out} 已经存在且不是总规方案，--out 换一个文件名")
    file = plan_path.with_name(f"{plan.get('proposal_id')}.approval.json")
    if not file.is_file():
        return
    approval = load_json(str(file))
    approved = {r.get("plan_sha256") for r in (approval, *(approval.get("records") or []))}
    target = plan if out.samefile(plan_path) else existing
    if cp.plan_sha256(target) in approved:
        raise ValueError(f"OUT_IS_APPROVED: {out} 是批准过的方案原件，--out 换一个文件名")


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _touched_by(plan: dict[str, Any], merged: dict[str, Any], changes: dict[str, tuple[str, str]]) -> dict[str, dict[str, Any]]:
    """{局: {set: [编号], removed: {编号: [原来的期]}, phases: [动到的期]}}；节点的期随用它的线。"""
    where: list[dict[str, set[int]]] = []
    for doc in (plan, merged):
        found: dict[str, set[int]] = defaultdict(set)
        for kind in COLLECTIONS:
            for item in doc.get(kind) or []:
                if cp._is_int(item.get("phase")):
                    found[item["id"]].add(item["phase"])
        for node, links in _node_users(doc).items():
            found[node] |= {link["phase"] for link in links}
        where.append(found)
    before, after = where
    out: dict[str, dict[str, Any]] = {}
    for item_id, (agent, action) in changes.items():
        mine = out.setdefault(agent, {"set": [], "removed": {}, "phases": set()})
        if action == "removed":
            mine["removed"][item_id] = sorted(before.get(item_id, ()))
        else:
            mine["set"].append(item_id)
        mine["phases"] |= before.get(item_id, set()) | after.get(item_id, set())
    return {agent: {**mine, "phases": sorted(mine["phases"])} for agent, mine in out.items()}


def _agent_ids(plan: dict[str, Any], plan_path: Path, folder: Path, agents: list[str], given: dict[str, str],
               home: Path | None) -> tuple[dict[str, str], dict[str, str]]:
    """（{局: 派单编号，认不出为空}，{局: 分块内容指纹}）。写明的优先，分块一字没改的沿用上次，其余从派单记录里认。"""
    for agent, agent_id in given.items():
        if agent not in AGENTS or not (folder / f"{agent}.json").is_file():
            raise ValueError(f"BAD_AGENT_ID: --agent-id 的 {agent} 没有分块")
        run = agent_runs.read(agent_id, home)
        if not run or run[0] != agent:
            raise ValueError(f"BAD_AGENT_ID: 派单 {agent_id} " + (f"实际派的是 {run[0]}，不是 {agent}" if run else "找不到记录"))
        if not agent_runs.worked_on(run[1], plan.get("proposal_id"), agent):
            raise ValueError(f"BAD_AGENT_ID: 派单 {agent_id} 没写过也没 check 过本局这份分块 {folder.name}/{agent}.json")
    digests = {agent: hashlib.sha256((folder / f"{agent}.json").read_bytes()).hexdigest() for agent in agents}
    last = {row["agent"]: row for row in consultation.merge_log(plan, plan_path) if row.get("agent_id")}
    ids = {agent: given.get(agent) or (last[agent]["agent_id"] if last.get(agent, {}).get("part_sha256") == digests[agent] else "")
           for agent in agents}
    missing = [agent for agent, agent_id in ids.items() if not agent_id]
    if missing:
        ids.update(agent_runs.authors({agent: folder / f"{agent}.json" for agent in missing}, home))
    return ids, digests


def _add_mayor_items(plan: dict[str, Any], plan_path: Path, merged: dict[str, Any],
                     parts: dict[str, dict[str, Any]], write: bool = True) -> list[str]:
    """分块里格式合格的市长事项并进会诊记录；同一局同一条原样交过的不重复加，记录里填过的答复不动。

    返回记录里原来没有的各条；write=False 只列不写（合并被拒收时，hold 可能指向进不了方案的编号）。
    """
    asked = {agent: [item for item in part["mayor"] if not _mayor_errors(item, merged)]
             for agent, part in parts.items() if isinstance(part.get("mayor"), list)}
    if not any(asked.values()):
        return []
    file = consultation.record_path(plan, plan_path)
    record = load_json(str(file)) if file.is_file() else {"proposal_id": plan.get("proposal_id")}
    entries = record.setdefault("entries", [])
    known = {c.get("part_key") for e in entries if isinstance(e, dict) for c in e.get("conditions") or [] if isinstance(c, dict)}
    added: list[str] = []
    for agent, items in sorted(asked.items()):
        for item in items:
            key = hashlib.sha256(json.dumps([agent, item], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            if key in known:
                continue
            known.add(key)
            entries.append({"agent": agent, "from": "part", "phases": item["phases"],
                            "conditions": [{**{k: v for k, v in item.items() if k != "phases"}, "part_key": key}]})
            added.append(consultation._short(agent, item))
    if added and write:
        dump_json(record, str(file))
    return added


def _add_tia(plan: dict[str, Any], plan_path: Path, merged: dict[str, Any], parts: dict[str, dict[str, Any]],
             ids: dict[str, str], now: str) -> tuple[int, set[str]]:
    """分块里的 TIA 认定逐座追加进会诊记录，一字没变的不重复记。返回（新记几座, 登记后仍认不出派单的局）。"""
    asked = [(agent, item, item_id) for agent, part in sorted(parts.items()) for item in part.get("tia") or []
             for item_id in item["facilities"]]
    if not asked:
        return 0, set()
    file = consultation.record_path(plan, plan_path)
    record = load_json(str(file)) if file.is_file() else {"proposal_id": plan.get("proposal_id")}
    rows = record.setdefault("tia", [])
    # 设施取合并后的（别局改不了）；路取合并前的，别局同时改了路也认得出来，只有这次新修的路才取合并后的。
    facilities = {f["id"]: f for f in merged.get("facilities") or []}
    roads = {**consultation.tia_roads(merged), **consultation.tia_roads(plan)}
    added, unknown = 0, set()
    for agent, item, item_id in asked:
        row = {"facility": item_id, "result": item["result"], "basis": item["basis"], "agent": agent, "agent_id": ids.get(agent, ""),
               "date": now, "facility_sha256": consultation.facility_digest(merged, facilities[item_id], roads)}
        last = next((r for r in reversed(rows) if (r.get("facility"), r.get("agent")) == (item_id, agent)), {})
        if any(last.get(key) != row[key] for key in ("result", "basis", "facility_sha256")) \
                or row["agent_id"] not in ("", last.get("agent_id")):
            rows.append(row)
            last, added = row, added + 1
        if not last.get("agent_id"):
            unknown.add(agent)
    if added:
        dump_json(record, str(file))
    return added, unknown


def _stale_holds(plan_path: Path, merged: dict[str, Any]) -> list[str]:
    """会诊记录里 hold 点名、新方案里却没有的编号：不改记录，这一期登记和施工都会被拦。"""
    file = consultation.record_path(merged, plan_path)
    if not file.is_file():
        return []
    return [f"{consultation._short(agent, item)}｜hold 认不出 {'、'.join(bad)}"
            for agent, item, *_ in consultation._mayor_items(merged, load_json(str(file)))
            if "hold" in item and (bad := consultation._targets(merged, item["hold"])[1])]


def merge(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any], out: str | Path,
          agent_ids: dict[str, str] | None = None, home: Path | None = None) -> dict[str, Any]:
    plan_path, out = Path(plan_path).resolve(), Path(out).resolve()
    _guard_out(plan, plan_path, out)
    folder = plan_path.parent / f"{plan.get('proposal_id')}.parts"
    parts = {path.stem: load_part(path) for path in sorted(folder.glob("*.json")) if not path.name.endswith(".problems.json")}
    if not parts:
        raise ValueError(f"NO_PARTS: {folder} 里没有分块")
    merged, changes, fills, refused = assemble(plan, parts, plan_path, snapshot)
    if refused:
        waiting = _add_mayor_items(plan, plan_path, merged, parts, write=False)
        return {"ok": False, "rejected": refused,
                **({"mayor_unrecorded": f"还没记下：{'；'.join(waiting)}。合并成功时再记"} if waiting else {})}
    before, after = _validate(plan, snapshot, plan_path), _validate(merged, snapshot, plan_path, plan)
    touched = _touched_by(plan, merged, changes)
    ids, digests = _agent_ids(plan, plan_path, folder, sorted({*touched, *(agent for agent, part in parts.items() if part.get("tia"))}),
                             agent_ids or {}, home)
    _write(out, merged)  # 按行缩进写出，各局和主控能分段读
    problems = distribute(merged, after)
    for stale in folder.glob("*.problems.json"):
        problems.setdefault(stale.name.removesuffix(".problems.json"), [])
    for name, rows in problems.items():
        _write(folder / f"{name}.problems.json", rows)
    # 要市长定的事先落盘，再记谁编过：中途出错时宁可少认一次会诊。
    mayor = len(_add_mayor_items(plan, plan_path, merged, parts))
    stale = _stale_holds(plan_path, merged)
    now = datetime.now().isoformat(timespec="seconds")
    judged, unknown = _add_tia(plan, plan_path, merged, parts, ids, now)
    with (folder / consultation.MERGE_LOG).open("a", encoding="utf-8") as log:
        for agent, mine in sorted(touched.items()):
            log.write(json.dumps({
                "time": now, "agent": agent, "agent_id": ids.get(agent, ""), "part_sha256": digests[agent],
                "base_sha256": cp.plan_sha256(plan), "plan_sha256": cp.plan_sha256(merged), **mine,
                "phase_sha256": {str(no): [consultation.phase_digest(plan, no), consultation.phase_digest(merged, no)]
                                 for no in mine["phases"]}}, ensure_ascii=False, separators=(",", ":")) + "\n")
    unmatched = sorted({agent for agent in touched if not ids.get(agent)} | unknown)
    return {"ok": True, "agent_ids": ids, "mayor_added": mayor, **({"tia_added": judged} if judged else {}),
            **({"mayor_stale": stale, "mayor_stale_how": "在会诊记录里把这些 hold 改成现在的编号，或删掉并写明结论"} if stale else {}),
            **({"unmatched": unmatched, "unmatched_how": "采用新方案前重跑 merge，带 --agent-id 局=派单编号；报 OUT_IS_APPROVED 时 --out 换个文件名"} if unmatched else {}), "out": str(out), "base_sha256": cp.plan_sha256(plan), "plan_sha256": cp.plan_sha256(merged),
            "changes": _counts(changes), "zone_fill": fills,
            "before": {level: len(before[level]) for level in ("errors", "warnings")},
            "after": {level: len(after[level]) for level in ("errors", "warnings")},
            "notes": {agent: part["notes"] for agent, part in parts.items() if part.get("notes")},
            "problems": {name: len(rows) for name, rows in problems.items()}, "problem_files": str(folder)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="总规分块：各局编自己的条目，合并并分发校验问题", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("brief", allow_abbrev=False, help="给一个局看的摘要")
    b.add_argument("--agent", required=True, choices=list(AGENTS))
    b.add_argument("--snapshot", help="默认取方案目录旁的 snapshot/raw_latest.json")
    b.add_argument("--ids", nargs="+", help="只给这些编号的条目全文")
    look = b.add_mutually_exclusive_group()
    look.add_argument("--jams", action="store_true", help="现场排队位置清单")
    look.add_argument("--highways", action="store_true", help="全图高速的口子")
    look.add_argument("--box", type=float, nargs=4, metavar=("X0", "Z0", "X1", "Z1"), help="框内现状路网、建筑和地形")
    look.add_argument("--along", type=float, nargs=4, metavar=("X0", "Z0", "X1", "Z1"), help="沿现状路取两点之间的 segments")
    b.add_argument("--page", type=int, help="--jams、--highways、--box、--along 的第几页")
    c = sub.add_parser("check", allow_abbrev=False, help="试拼一份分块，只列本局的问题")
    c.add_argument("--part", required=True)
    m = sub.add_parser("merge", allow_abbrev=False, help="合并全部分块，写出新方案")
    m.add_argument("--out", required=True)
    m.add_argument("--agent-id", action="append", default=[], metavar="局=派单编号", help="派单记录里认不出时写明")
    for p in (b, c, m):
        p.add_argument("--plan", required=True)
    for p in (b, c):
        p.add_argument("--phases", type=int, nargs="+")
    for p in (c, m):
        p.add_argument("--snapshot", required=True)
    args = parser.parse_args(argv)
    try:
        plan = cp.load_plan(args.plan)
        looking = args.command == "brief" and (args.jams or args.highways or args.box or args.along)
        if args.command == "brief" and (looking and args.ids or args.page is not None and not looking):
            raise ValueError("BAD_ARGS: --ids 不和看现场的参数一起用；--page 只给 --jams、--highways、--box、--along 用")
        if args.command == "brief" and args.ids:
            result = entries(plan, args.agent, args.ids)
        elif looking:
            if not args.snapshot:
                raise ValueError("SNAPSHOT_MISSING: 看现场要用 --snapshot 指定完整快照")
            snapshot = load_json(args.snapshot)
            if [cp.identity_of(plan)[k] for k in ("save_id", "synthetic")] != [cp.identity_of(snapshot)[k] for k in ("save_id", "synthetic")]:
                raise ValueError("IDENTITY_MISMATCH: 方案与快照不属于同一个存档")
            page = 1 if args.page is None else args.page
            result = (plan_site.jams(snapshot, page) if args.jams else plan_site.highways(snapshot, page) if args.highways
                      else plan_site.site(snapshot, args.box, page) if args.box
                      else plan_site.along(snapshot, args.along[:2], args.along[2:], page))
        elif args.command == "brief":
            path = Path(args.snapshot or Path(args.plan).resolve().parent.parent / "snapshot" / "raw_latest.json")
            snapshot = load_json(str(path)) if args.snapshot or path.is_file() else None
            result = brief(plan, args.agent, args.plan, snapshot, args.phases)
        elif args.command == "check":
            result = check(plan, args.part, args.plan, load_json(args.snapshot), args.phases)
        else:
            given = dict(pair.partition("=")[::2] for pair in args.agent_id)
            result = merge(plan, args.plan, load_json(args.snapshot), args.out, given)
    except (OSError, ValueError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json(result)
    return 0 if result.get("ok", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
