#!/usr/bin/env python3
"""consultation.py — 大规模新期登记批准前，核对对口规划局有没有按自己的分册会诊过。

记录放在方案旁边：<目录>/plans/<proposal_id>.consultation.json。每个局写至少两条依据：分册小节号，加该节里的一句原文。
脚本到它绑定的分册（docs/agents/REGISTRY.json）那一节里找这句话，找不到就不算查过。每个局还要写 agent_id（派单时返回的编号），
脚本到本机的派单记录里核对两件事：派出去的是不是这个角色，它的工具结果里有没有出现过这句原文。
Claude Code、Codex、OpenCode 的记录都认，编号写法见 agent_runs.py；记录读不出来时报“找不到派单记录”，不放行。
会诊改完以后先过方案审核员（review），再过红队（redteam），两份报告都要写 agent_id，阻断项和 P0 清零才行。
同一份方案陆续加新期，条目和两份报告都按 phases 追加，旧的留着不动。

哪些期要会诊：本次登记的分期里，没开工的合起来新划区 20 ha 以上、新路 3 km 以上，或含快速路、匝道、立交、轨道、高密分区。
已开工的各期不追溯，按工单里的步骤和方案对得上来认；用零散工单建的没有工单文件，给出 --base（上次批准的方案原件），
内容逐字没变的也不追溯。市长明确免会诊的，由 city_plan.py approve --without-consultation 写原话。
登记时把批过的各期内容指纹记进批准文件（approved_phases），原样重登、续登记和以后改版时没动过的分期不再会诊。
没到门槛就登记的分期另记在 below_threshold，开工前和以后的新期合起来算门槛，免得逐期分开登记绕过会诊。

用法
  consultation.py template --plan P --phases 27 28 …   生成或补全记录：要请哪些局、为什么、各期内容指纹。已填的内容不动
  consultation.py check --plan P --phases 27 28 … [--base 上次批准的方案]   核对记录，列出还缺什么
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

import agent_runs
from _common import dump_json, load_json

ROOT = Path(__file__).resolve().parents[1]
MAJOR_ZONE_HA, MAJOR_ROAD_KM = 20.0, 3.0  # 项目初值，待市长确认
LARGE_PLAN_HA = 100.0  # 全案分区到这么大算大范围总规（约 2.6 个地块）：city_plan 据此要求写资源用法，这里据此点名产业局
MIN_BASIS, MIN_QUOTE = 2, 12  # 每个局至少几条依据；一句原文至少多少字，不计空白和标记
VERDICTS = ("同意", "有条件同意", "反对")
# 会诊之后的两道审：记录里的键 → （角色，叫法，必须清零的字段，叫法）
CHECKS = {"review": ("plan-reviewer", "方案审核", "blockers", "阻断项"), "redteam": ("redteam-auditor", "红队压测", "p0", "P0")}
RAIL = re.compile(r"^(subway|metro|tram|train|rail)")
RAIL_LINES = ("tram", "metro", "subway", "train")  # removals 里算轨道的线路类型
PORT = re.compile(r"airport|airfield|harbou?r|ferry|seaport|cruise", re.I)
TOURISM = re.compile(r"hotel|resort|tourist|marina", re.I)
POLLUTION = re.compile(r"pollution|combustion|heavy traffic|garbage|recycl|sound|noise", re.I)  # 污染类全城政策


def _items(plan: dict[str, Any], phases: set[int]) -> dict[str, list[dict[str, Any]]]:
    items = {key: [item for item in plan.get(key) or [] if item.get("phase") in phases]
             for key in ("links", "grids", "facilities", "transit", "zones", "districts")}
    # 下面几类只在有的时候才进：phase_digest 取这份内容，多一个空键会让批过的老分期被当成新的。
    for key in ("extractions", "widens", "junctions", "settings", "removals", "tiles", "roadworks", "upgrades", "dezones"):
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
    items = {key: sorted(group, key=lambda item: str(item.get("id"))) for key, group in _items(plan, {no}).items()}
    used = {link.get(end) for link in items["links"] for end in ("from", "to")}
    nodes = sorted((node for node in plan.get("nodes") or [] if node["id"] in used), key=lambda node: str(node["id"]))
    text = json.dumps([items, nodes], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
        metro = {no for no in owed if any(line.get("type") == "metro" for line in _items(plan, {no})["transit"])}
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
    zones, facilities, links = items["zones"], items["facilities"], items["links"]
    names = [str(zone.get("zone")) for zone in zones]
    kinds = {str(f.get("service")) for f in facilities} | {str(line.get("type")) for line in items["transit"]}
    prefabs = [str(f.get("prefab")) for f in facilities]
    ha, km = _zone_ha(zones), _road_km(plan, items)
    fast = any(link.get("ramp") or link.get("class") == "expressway" for link in links) or any(
        f.get("place") == "interchange" for f in facilities)
    rail = any(map(RAIL.match, kinds)) or any(RAIL.match(str(link.get("net"))) or link.get("net") == "track" for link in links)
    # 删轨道骨干和新建一样算大规模。
    rail = rail or any(r.get("kind") == "line" and r.get("type") in RAIL_LINES for r in items.get("removals", []))
    works = items.get("roadworks", [])
    rail = rail or any(w.get("net") == "track" for w in works)
    torn = any(w.get("action") == "demolish" for w in works)
    dense = any(zone.get("density") == "high" for zone in zones)
    homes = any("residential" in name.lower() for name in names)
    industry = any("industrial" in name.lower() for name in names)
    cargo = any(line.get("cargo") for line in items["transit"])
    port = any(map(PORT.search, [*prefabs, *kinds])) or any(line.get("type") in ("airplane", "ship") for line in items["transit"])
    dezones = items.get("dezones", [])
    cleared = any(d.get("demolish") for d in dezones)  # 退区带拆楼
    dug = bool(items.get("extractions"))
    # 大范围总规放分区时，资源留不留、压不压要产业局看过。登记批准时没有快照，“图上有资源”只能用规模代理。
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
        (bool(works), "含现状道路改建或拆除"), (cleared, "含退区拆楼")) if flag]
    roads = bool(items["grids"]) or any(link.get("net") == "road" for link in links)
    utilities = kinds & {"electricity", "water", "sewage", "garbage", "telecom"}
    wanted = {agent: why for agent, flag, why in (
        ("road-network-agent", roads or bool(works) or bool(items.get("upgrades")),
         "有新路" if roads else "改建现状道路" if works else "有道路升级"),
        ("traffic-control-agent", roads or bool(works), "有新路口" if roads else "现状路口有改动"),
        ("transit-rail-agent", rail or dropped or any(kind.startswith("bus") for kind in kinds), "有公交或轨道"),
        ("landuse-housing-agent", bool(zones) or tiles or bool(dezones), "有新分区" if zones else "退区" if dezones else "要买地"),
        ("utilities-grid-agent", bool(utilities or zones), "有市政设施或新增用量"),
        ("public-services-agent", homes or bool(kinds & {"education", "healthcare", "deathcare", "post"}), "有新住宅或公共服务设施"),
        ("economy-fiscal-agent", bool(zones) or money or torn or cleared,
         "有新增居民、岗位和运营支出" if zones else "改税率、预算或收费" if money else "拆除现状道路" if torn else "拆除现状建筑"),
        ("industry-resources-agent", industry or dug or large,
         "有工业" if industry else "有资源开采区" if dug else "大范围总规，资源用地要核对"),
        ("freight-logistics-agent", industry or port or cargo, "有工业或港口货流"),
        ("active-parking-agent", homes or rail, "有新住宅或车站接驳"),
        ("eco-resilience-agent", industry or bool(utilities) or dirty,
         "有工业或市政污染源、取排水" if industry or utilities else "改污染类政策"),
        ("public-safety-agent", homes or bool(kinds & {"fire", "police"}), "有新住宅或消防警务设施"),
        ("urban-design-perf-agent", fast or dense or ha >= MAJOR_ZONE_HA or bool(policies),
         "影响城市形态" if fast or dense or ha >= MAJOR_ZONE_HA else "改全城政策"),
        ("tourism-leisure-agent", port or large or any(map(TOURISM.search, prefabs)),
         "有旅游或客运门户" if port or any(map(TOURISM.search, prefabs)) else "大范围总规，旅游区须写明建在哪里或为什么不建"),
        ("aviation-maritime-agent", port or large,
         "有机场、港口或轮渡" if port else "大范围总规，机场、海港须写明建在哪里或为什么不建")) if flag}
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
    conditions = entry.get("conditions") or []
    if entry.get("verdict") in VERDICTS[1:] and not conditions:
        problems.append(f"{agent}：结论是{entry['verdict']}，却没有列出条件或反对的理由")
    problems += [f"{agent}：conditions 里这一条还没写怎么处理（每条写 {{'text': 条件, 'resolved': 怎么处理的}}）：{str(c.get('text') if isinstance(c, dict) else c)[:40]}" for c in conditions
                 if not isinstance(c, dict) or not _text(c.get("resolved"))]
    return problems


def check(plan: dict[str, Any], phases: list[int], plan_path: str | Path, root: Path = ROOT,
          base: dict[str, Any] | None = None, home: Path | None = None) -> dict[str, Any]:
    """返回 {required, major, agents, problems, …}。problems 为空才算过；不是大规模的 required 为 False。"""
    fresh = set(fresh_phases(plan, phases, plan_path, base))
    major, wanted = needs(plan, fresh)
    file = record_path(plan, plan_path)
    out = {"required": bool(major), "major": major, "phases": sorted(fresh), "agents": wanted, "file": str(file), "problems": []}
    if not major:
        return out
    problems = out["problems"]
    if not file.is_file():
        problems.append("没有会诊记录；用 consultation.py template 生成")
        return out
    record = load_json(str(file))
    if record.get("proposal_id") != plan.get("proposal_id"):
        problems.append("会诊记录不是这份方案的")
    books = {name: agent["book"] for name, agent in load_json(str(root / "docs" / "agents" / "REGISTRY.json"))["agents"].items()}
    entries = [e for e in record.get("entries") or [] if isinstance(e, dict) and e.get("agent") in books]
    for agent in wanted:
        # 每一期只问跟它有关的局，不拿住宅期去问工业局；以前各期的条目不重查。
        due = {no for no in fresh if agent in needs(plan, {no})[1]} or fresh
        latest = {no: e for e in entries if e["agent"] == agent for no in due & set(e.get("phases") or [])}  # 重新会诊过就看后一条
        mine = [e for e in entries if any(e is kept for kept in latest.values())]
        missed = due - set(latest)
        if missed:
            problems.append(f"{agent} 没有会诊第 {'、'.join(map(str, sorted(missed)))} 期（{wanted[agent]}）")
        for entry in mine:
            problems += _check_entry(entry, books[agent], root, home)
    seen, changed = record.get("phase_sha256") or {}, record.get("changes_since") or {}
    for no in sorted(fresh):
        if not seen.get(str(no)):
            problems.append(f"第 {no} 期没有记会诊时的内容指纹；用 consultation.py template 补")
        elif seen[str(no)] != phase_digest(plan, no) and not _text(changed.get(str(no))):
            problems.append(f"第 {no} 期会诊以后改过，changes_since 里没有写改了什么、请谁复看过")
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
    out["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    return out


def record_path(plan: dict[str, Any], plan_path: str | Path) -> Path:
    return Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.consultation.json")


def template(plan: dict[str, Any], phases: list[int], plan_path: str | Path, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """补全记录：缺的局加空条目，缺的指纹填上。已经填过的一律不动，方案改过也不刷新指纹。"""
    fresh = fresh_phases(plan, phases, plan_path, base)
    file = record_path(plan, plan_path)
    record = load_json(str(file)) if file.is_file() else {}
    record.setdefault("proposal_id", plan.get("proposal_id"))
    seen = record.setdefault("phase_sha256", {})
    for no in fresh:
        seen.setdefault(str(no), phase_digest(plan, no))
    entries = record.setdefault("entries", [])
    for agent, why in needs(plan, set(fresh))[1].items():
        covered = {no for e in entries if e.get("agent") == agent for no in e.get("phases") or []}
        due = [no for no in fresh if agent in needs(plan, {no})[1] and no not in covered]
        if due:
            entries.append({"agent": agent, "agent_id": "", "why": why, "phases": due, "basis": [{"section": "", "quote": ""} for _ in range(MIN_BASIS)],
                            "verdict": "", "conditions": [], "card": ""})
    record.setdefault("changes_since", {})
    for key, (_, _, count, _) in CHECKS.items():
        reports = record.setdefault(key, [])
        due = [no for no in fresh if no not in {n for r in reports for n in r.get("phases") or []}]
        if due:
            reports.append({"phases": due, "agent_id": "", "report": "", count: None, "notes": ""})
    dump_json(record, str(file))
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="大规模新期登记批准前的会诊记录", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("template", "生成或补全会诊记录"), ("check", "核对会诊记录")):
        p = sub.add_parser(name, help=text, allow_abbrev=False)
        p.add_argument("--plan", required=True)
        p.add_argument("--phases", type=int, nargs="+", required=True)
        p.add_argument("--base", help="上次批准的方案原件；内容没变的分期不追溯")
    args = parser.parse_args(argv)
    try:
        plan = load_json(args.plan)
        base = None
        if args.base:
            import city_plan  # 放在这里：city_plan 也要用本模块
            base = approved_base(load_json(args.base), args.plan, plan, city_plan.plan_sha256)
        if args.command == "template":
            template(plan, args.phases, args.plan, base)
        result = check(plan, args.phases, args.plan, base=base)
    except (OSError, ValueError, KeyError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    dump_json({"ok": not result["problems"], **result})
    return 0 if args.command == "template" or not result["problems"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
