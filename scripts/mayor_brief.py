#!/usr/bin/env python3
"""mayor_brief.py — 市长意向书：开局总规前一次问清取向和最终目标。

文件：logs/plans/<proposal_id>.brief.json（与方案放一起）。已经能从存档读到的先带出来，不再问。

用法
  mayor_brief.py new --snapshot S (--plan P | --proposal-id ID [--dir logs/plans]) [--profile F] [--force]
      生成意向书，打印给市长看的提问文本。
  mayor_brief.py ask --brief F [--batches]     重打提问文本；--batches 给提问工具分批弹出的结构（每批 4 题、每题 4 个选项以内）
  mayor_brief.py answer --brief F --quote "市长原话" --date YYYY-MM-DD [--set 题号=选项[,选项]] [--note 题号=文字]
      [--population N] [--keep-low x0,z0,x1,z1] [--keep-landscape x0,z0,x1,z1]
      登记答复。没有 --set 的题记“未答，按默认”；市长只回“都按默认”时不写 --set。
  mayor_brief.py check --brief F [--plan P]    核对意向书
  mayor_brief.py list --brief F                逐题列出选了什么
  mayor_brief.py target --brief F --snapshot S [--into P]
      按意向书现算承载力，给出方案的 target 字段；--into 直接写进方案。

经 consultation.py 进“等市长定”清单并扣住相关步骤的只有：压沃土、矿、油地的分区和开采；压在地下水上的污染项目（工业、
燃煤、垃圾填埋、污水）；市长明确说不要的设施或高楼；机场和港口的位置。默认没选的设施只提醒，抽地下水的水厂照常建。
在施工的城市（已有批准分期）没写 target 时不并入这些事项。答了以后用 answer 改这一题即可放行。
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import city_capacity  # noqa: E402
import city_facts  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
from _common import DEFAULT_PROFILE, dump_json, identity_of, load_json, load_profile, now_iso  # noqa: E402

DEFAULTED, ANSWERED = "未答，按默认", "答复"
GROUPS = ("最终目标", "定位与风貌", "居住与服务", "交通", "产业与环境", "做事方式")
STYLES = {"EU": "欧洲", "NA": "北美", "CN": "中国"}
MODES = {"finite": "有限资金", "unlimited": "无限资金"}
CONNECTIONS = {"Road": "公路", "Train": "铁路", "Ship": "水运", "Air": "航空", "ElectricityLine": "电力线",
               "WaterPipeConnection": "水管", "SewagePipeConnection": "污水管"}
DEFAULT_HINT = "回“都按默认”就行；要改的写题号加选项（比如“1B 5C”），要补充的话直接写在后面。带 * 的是默认。"
FACILITIES = {"A": "airport", "B": "cargo_port", "C": "passenger_port", "D": "rail_freight"}
# 重大事项：话题 → （题号, 清单上的叫法, 同意就能建的选项们, 明确不同意的选项）
MAJOR = {"resource": ("resource_use", "占不可恢复资源", "B", "C"),
         "skyline": ("housing", "高层天际线", "AC", "D"),
         "hubs": ("hub_site", "机场港口位置", "B", "D")}


def _q(qid: str, group: int, title: str, options: list[tuple[str, str]], default: str = "A", *,
       multi: bool = False, note: str = "") -> dict[str, Any]:
    return {"id": qid, "group": GROUPS[group], "title": title, "multi": multi, "note": note,
            "default": [key for key in default.split(",") if key],
            "options": [{"key": key, "label": label, "means": means} for key, (label, means) in zip("ABCD", options)]}


def _span(values: list[int]) -> str:
    return f"{values[0] / 1e4:.1f}–{values[2] / 1e4:.1f} 万（中值 {values[1] / 1e4:.1f}）"


def _scale_note(capacity: dict[str, Any]) -> str:
    if not capacity.get("ok"):
        return f"本图承载力算不了（{capacity.get('error')}）"
    note = (f"按本图粗算，住的人和岗位配得上时最多能住 {_span(capacity['population'])}，"
            f"岗位 {_span(capacity['jobs'])}")
    if any("本存档没有实测" in item for item in capacity.get("missing") or []):
        note += "；本城还没有实测，数是外推的，误差很大"
    elif capacity.get("extrapolated") or capacity.get("missing"):
        note += "；有些数本城没有实测或没读到，误差更大"
    return note


def questions(detected: dict[str, Any], capacity: dict[str, Any]) -> list[dict[str, Any]]:
    cell = (capacity.get("land") or {}).get("terrain_cell_m")
    band = (lambda n: f"约 {cell * n:.0f} 米宽") if cell else (lambda n: "窄" if n == 1 else "宽一倍")
    style = detected.get("style")
    outside = detected.get("outside") or {}
    needs = {"A": "Air", "B": "Ship", "C": "Ship", "D": "Train"}
    wanted = ",".join(key for key, kind in needs.items() if outside.get(kind))
    out = [
        _q("scale", 0, "最终规模", [("按本图最大", "走廊和场地按高值留，实际建设按中值推"),
                              ("指定人口", "按这个数留和建，以后超了要拆改；请写数")], note=_scale_note(capacity)),
        _q("pace", 0, "建设节奏和卡顿", [("分期接着建，明显卡顿时停下问我", ""), ("分期接着建，慢一点也建到目标", ""),
                                  ("先建起步区就停", "看过再定"), ("流畅优先", "一变慢就收手，可能到不了目标")]),
        _q("vision", 0, "一定要有或绝对不要的（可不答）", [("没有", ""), ("我写一句", "直接写在后面")]),
        _q("role", 1, "城市定位（可多选，按先后写）", [("综合", "住、商、工、办公均衡"), ("工业港口", "多留产业和货运用地"),
                                           ("旅游", "多留景观和景点场地"), ("大学科技", "多留高校和办公")], multi=True),
        (_q("style", 1, f"建筑风格（现在用的是{style}）",
            [(f"沿用{style}", ""), ("换一种或分片混用", "写哪种、哪片；已建的不改")])
         if style else
         _q("style", 1, "建筑风格", [("划第一批区前再问", "路网先做"), ("欧洲", ""), ("北美", ""), ("中国或混用", "写清哪片")])),
        _q("waterfront", 1, "水边公共绿带留多宽", [("留一条", band(1)), ("多留", f"{band(2)}，可建地变少"),
                                           ("只留步道", "以后难补绿地")]),
        _q("housing", 2, "住房和高楼", [("高楼为主，按总规选的位置起", "路和场地按最高密度留"),
                                   ("高楼为主，位置看图再定", "高楼分区先扣着"), ("保留部分低密片区", "写哪片"),
                                   ("矮房为主，不起高楼", "能住的人明显变少，以后加密要拆")]),
        _q("services", 2, "服务和税收（可多选）", [("服务配齐、收支平衡", "房价让多数人住得起"), ("服务够用、低税拉人口", ""),
                                          ("高税换更好服务", "增长慢一些"), ("不建大学", "不留大学场地")], multi=True),
        _q("mode_share", 3, "出行（可多选）", [("路和轨道都留", "高架、下穿按需做"), ("轨道和步行骑行优先", "停车少而集中"),
                                         ("开车为主", "停车管够，路要宽得多"), ("不要高架穿城", "可以下穿")], multi=True),
        _q("hubs", 3, "对外设施要哪些（可多选）",
           [(name, ("本图能接上" if outside.get(needs[key]) else "本图没读到对外接口"))
            for key, name in zip("ABCD", ("机场", "货运港", "客运港", "铁路货运站"))], wanted, multi=True),
        _q("hub_site", 3, "机场、港口放哪边", [("看位置图再定", "机场港口先扣着"), ("按总规选的位置建", ""),
                                       ("我指定方向", "写哪边；改好方案前扣着"), ("都不建", "铁路货运不受影响")]),
        _q("resource_use", 4, "沃土、矿、油地和地下水上方能不能占",
           [("用到时先问我", "压资源地的分区、采矿采油、压地下水的污染项目先扣着"), ("可以占", "按总规建"),
            ("不占", "可建地变少")]),
        _q("dirty", 4, "发电和垃圾处理", [("起步用燃煤和焚烧，以后换清洁的", "水和电可先外购"), ("哪个省事用哪个，长期用", "污染带要一直留"),
                                    ("不要燃煤和焚烧", "起步选择少")]),
        _q("ask_first", 5, "哪些事先问你", [("拆建成区、改主干路、动水边和绿地、开新片区", "其余按批过的总规做"),
                                     ("每期开工都问、都先看图", "慢一些"), ("批过的分期开工和小调整可代办", "要你另说一句原话"),
                                     ("我另写委托书", "按委托书范围")]),
    ]
    if not detected.get("economy_mode") or detected.get("disasters") is None:
        out.append(_q("switches", 5, "资金模式和灾害开关（存档没读全）",
                      [("有限资金、灾害开", ""), ("有限资金、灾害关", ""), ("无限资金、灾害开", ""), ("无限资金、灾害关", "")]))
    return out


def text(brief: dict[str, Any]) -> str:
    """给市长看的提问：按组排，每题一行，能一句话答完。题号固定为清单顺序。"""
    detected = brief["detected"]
    read = [MODES.get(detected.get("economy_mode"), "资金模式没读到"),
            {True: "灾害开", False: "灾害关", None: "灾害开关没读到"}[detected.get("disasters")],
            f"建筑风格{detected.get('style') or '还没划过区'}",
            "遗迹没读到" if detected.get("ruins") is None else f"地图遗迹 {len(detected['ruins'])} 处（保留，路和房子让开）",
            "对外连接没读到" if detected.get("outside") is None else
            "对外连接 " + ("、".join(f"{CONNECTIONS.get(k, '其他')} {n}" for k, n in detected["outside"].items()) or "无")]
    lines = [DEFAULT_HINT, f"意向书（{brief['proposal_id']}）。已从存档读到：" + "；".join(read)]
    group = None
    for number, question in enumerate(brief["questions"], 1):
        if question["group"] != group:
            group = question["group"]
            lines.append(f"【{group}】")
        options = "；".join(f"{o['key']} {o['label']}" + ("*" if o["key"] in question["default"] else "")
                           + (f"（{o['means']}）" if o["means"] else "") for o in question["options"])
        if question["note"]:  # 说明长的题，说明和选项分两行
            lines += [f"{number}. {question['title']}。{question['note']}。", f"   {options}"]
        else:
            lines.append(f"{number}. {question['title']}：{options}")
    capacity = brief.get("capacity") or {}
    if capacity.get("ok"):
        lines.append(f"{capacity['performance']} 承载力是按地形粗算的估计，系数待你确认。")
    return "\n".join(lines)


def batches(brief: dict[str, Any]) -> list[dict[str, Any]]:
    """提问工具用：每批 4 题以内，每题 4 个选项以内。"""
    rows = [{"id": q["id"], "number": n, "header": q["group"],
             "question": f"{q['title']}" + (f"（{q['note']}）" if q["note"] else ""), "multiSelect": q["multi"],
             "options": [{"label": o["label"] + ("（默认）" if o["key"] in q["default"] else ""), "key": o["key"],
                          "description": o["means"]} for o in q["options"]]}
            for n, q in enumerate(brief["questions"], 1)]
    return [{"batch": i // 4 + 1, **({} if i else {"hint": DEFAULT_HINT}), "questions": rows[i:i + 4]}
            for i in range(0, len(rows), 4)]


def detect(snapshot: dict[str, Any], profile_path: str | Path = DEFAULT_PROFILE) -> dict[str, Any]:
    """能从存档读到的：风格、资金模式、灾害开关、遗迹清单、外部连接。读不到为 None。"""
    facts = city_facts.sections(snapshot)
    settings = facts.get("settings") or {}
    used: dict[str, float] = {}
    for zone in (facts.get("landUse") or {}).get("zones") or []:
        prefix = str(zone.get("zone")).split(" ")[0]
        if prefix in STYLES and zone.get("occupiedCells"):
            used[STYLES[prefix]] = used.get(STYLES[prefix], 0) + zone["occupiedCells"]
    profile = load_profile(Path(profile_path)) if Path(profile_path).is_file() else {}
    entry = (profile.get("profiles") or {}).get(identity_of(snapshot)["save_id"]) or {}
    mode = entry.get("economy_mode") if entry.get("detection_layer") == "user_confirm" else None
    if not mode and isinstance(settings.get("unlimitedMoney"), bool):
        mode = "unlimited" if settings["unlimitedMoney"] else "finite"
    ruins = city_capacity.scenery(snapshot)
    return {"style": max(used, key=used.get) if used else None, "economy_mode": mode,
            "disasters": settings.get("naturalDisasters") if isinstance(settings.get("naturalDisasters"), bool) else None,
            "ruins": None if ruins is None else [
                {"prefab": r.get("prefab"), "x": round((r.get("position") or {}).get("x", 0)),
                 "z": round((r.get("position") or {}).get("z", 0))} for r in ruins],
            "outside": city_capacity.outside_types(snapshot)}


def new(snapshot: dict[str, Any], proposal_id: str, profile_path: str | Path = DEFAULT_PROFILE) -> dict[str, Any]:
    ident = identity_of(snapshot)
    detected = detect(snapshot, profile_path)
    capacity = city_capacity.compute(snapshot)
    return {"schema_version": 1, "proposal_id": proposal_id, "save_id": ident["save_id"], "synthetic": ident["synthetic"],
            "generated_at": now_iso(), "detected": detected,
            "capacity": {key: capacity.get(key) for key in ("ok", "error", "population", "jobs", "extrapolated",
                                                            "snapshot_sha256", "computed_at", "missing", "warnings",
                                                            "performance")},
            "questions": questions(detected, capacity), "answers": {}, "replies": [], "keep": [], "population": None}


def picked(brief: dict[str, Any], qid: str) -> list[str]:
    """这一题现在算选了什么：答了用答复，没答用默认。"""
    answer = (brief.get("answers") or {}).get(qid)
    if answer:
        return answer["choice"]
    return next((q["default"] for q in brief.get("questions") or [] if q["id"] == qid), [])


def choices(brief: dict[str, Any]) -> dict[str, Any]:
    """意向书里影响承载力的取向。"""
    no_ports = picked(brief, "hub_site") == ["D"]  # “都不建”说的是机场和港口，铁路货运不受影响
    facilities = {name: key in picked(brief, "hubs") and (key == "D" or not no_ports) for key, name in FACILITIES.items()}
    return {"waterfront_cells": {"A": 1, "B": 2, "C": 0}[(picked(brief, "waterfront") or ["A"])[0]],
            "keep_resources": picked(brief, "resource_use") == ["C"],
            "residential": "low_mid" if picked(brief, "housing") == ["D"] else "high",
            "keeps": brief.get("keep") or [], **facilities}


def _date_ok(value: Any) -> bool:
    try:
        return date.fromisoformat(str(value)) <= date.today()
    except ValueError:
        return False


def answer(brief: dict[str, Any], quote: str, day: str, picks: dict[str, str] | None = None,
           notes: dict[str, str] | None = None, population: int | None = None,
           keep: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if why := consultation._not_said(quote):
        raise ValueError(f"QUOTE_INVALID: {why}")
    if not _date_ok(day):
        raise ValueError("DATE_INVALID: 日期写 YYYY-MM-DD，不晚于今天")
    asked = {q["id"]: q for q in brief["questions"]}
    by_number = {str(n): q["id"] for n, q in enumerate(brief["questions"], 1)}
    answers = dict(brief.get("answers") or {})
    for ref, value in (picks or {}).items():
        qid = by_number.get(ref, ref)
        keys = [k.strip().upper() for k in value.split(",") if k.strip()]
        question = asked.get(qid)
        valid = {o["key"] for o in question["options"]} if question else set()
        if not question or not set(keys) <= valid or (not question["multi"] and len(keys) != 1):
            raise ValueError(f"ANSWER_INVALID: {ref}={value} 对不上题目和选项")
        answers[qid] = {"status": ANSWERED, "choice": keys, "quote": quote, "date": day}
    for ref, extra in (notes or {}).items():
        qid = by_number.get(ref, ref)
        if qid not in asked:
            raise ValueError(f"ANSWER_INVALID: 没有这一题 {ref}")
        answers[qid] = {**answers.get(qid, {"choice": asked[qid]["default"]}), "status": ANSWERED, "quote": quote,
                        "date": day, "note": extra}
    for qid, question in asked.items():
        answers.setdefault(qid, {"status": DEFAULTED, "choice": question["default"]})
    brief.update(answers=answers, replies=[*brief.get("replies", []), {"quote": quote, "date": day}])
    if population is not None:
        brief["population"] = population
    if keep:
        brief["keep"] = [*brief.get("keep", []), *keep]
    return brief


def check(brief: dict[str, Any], plan: dict[str, Any] | None = None) -> list[str]:
    problems: list[str] = []
    if brief.get("schema_version") != 1 or not isinstance(brief.get("questions"), list):
        return ["不是意向书文件"]
    if plan is not None:
        ours, theirs = identity_of(plan), identity_of(brief)
        if brief.get("proposal_id") != plan.get("proposal_id") or (ours["save_id"], ours["synthetic"]) != (
                theirs["save_id"], theirs["synthetic"]):
            problems.append("意向书不是这份方案和存档的")
    if not brief.get("replies"):
        problems.append("还没有市长的答复（用 answer 登记，只回“都按默认”也要记原话和日期）")
        return problems
    for reply in brief["replies"]:
        if consultation._not_said(str(reply.get("quote") or "")) or not _date_ok(reply.get("date")):
            problems.append(f"答复的原话或日期不合格：{reply}")
    answers = brief.get("answers") or {}
    for question in brief["questions"]:
        qid, got = question["id"], answers.get(question["id"])
        keys = {o["key"] for o in question["options"]}
        if not isinstance(got, dict) or got.get("status") not in (ANSWERED, DEFAULTED) or not isinstance(
                got.get("choice"), list) or not set(got["choice"]) <= keys:
            problems.append(f"{question['title']}：没有记录或选项不对")
        elif got["status"] == DEFAULTED and got["choice"] != question["default"]:
            problems.append(f"{question['title']}：记成未答，选的却不是默认")
        elif got["status"] == ANSWERED and (consultation._not_said(str(got.get("quote") or ""))
                                            or not _date_ok(got.get("date"))):
            problems.append(f"{question['title']}：答了的要记原话和日期")
    if picked(brief, "scale") == ["B"] and not (isinstance(brief.get("population"), int) and brief["population"] > 0):
        problems.append("最终规模选了指定人口，要用 --population 写数")
    if picked(brief, "housing") == ["C"] and not any(k.get("kind") == "low_density" for k in brief.get("keep") or []):
        problems.append("选了保留低密片区，要用 --keep-low 写是哪片")
    if picked(brief, "vision") == ["B"] and not (answers.get("vision") or {}).get("note"):
        problems.append("最终设想选了我写一句，要用 --note 写内容")
    return problems


def listing(brief: dict[str, Any]) -> list[str]:
    out = []
    for number, question in enumerate(brief["questions"], 1):
        got = (brief.get("answers") or {}).get(question["id"]) or {"status": "还没问", "choice": question["default"]}
        by_key = {o["key"]: o["label"] for o in question["options"]}
        labels = [by_key[key] for key in got["choice"] if key in by_key]  # 按市长说的先后
        said = f"｜原话「{got['quote']}」（{got['date']}）" if got.get("quote") else ""
        out.append(f"{number}. {question['title']}：{'、'.join(labels) or '无'}｜{got['status']}{said}"
                   + (f"｜{got['note']}" if got.get("note") else ""))
    capacity = brief.get("capacity") or {}
    if picked(brief, "scale") == ["B"] and capacity.get("population"):
        if over := _over(brief.get("population"), capacity["population"][2]):
            out.append(f"注意：{over}（按生成意向书时的默认取向算）")
    return out


def _over(wanted: Any, most: int) -> str | None:
    """指定人口超过本图高值时，说清放不下多少。"""
    if not isinstance(wanted, int) or wanted <= most:
        return None
    return (f"指定 {wanted / 1e4:.1f} 万人，超过本图最多能住的高值 {most / 1e4:.1f} 万，"
            f"约 {(wanted - most) / 1e4:.1f} 万人放不下")


def _said(brief: dict[str, Any]) -> str:
    got = (brief.get("answers") or {}).get("scale") or {}
    return f"原话「{got['quote']}」（{got['date']}）" if got.get("status") == ANSWERED else "按默认"


def target(brief: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """方案的 target 字段：规模依据、本图最多能住的人口和岗位、来自哪次计算、市长原话或按默认。"""
    taken = choices(brief)
    capacity = city_capacity.compute(snapshot, taken)
    if not capacity["ok"]:
        raise ValueError(capacity["error"])
    basis = "population" if picked(brief, "scale") == ["B"] else "capacity"
    # 不写计算时刻：输入不变时方案指纹不能变。
    out = {"basis": basis, "max_population": capacity["population"], "max_jobs": capacity["jobs"],
           "computed_from": {**{key: capacity[key] for key in ("snapshot_sha256", "captured_at")}, "choices": taken},
           "mayor": _said(brief)}
    warnings = list(capacity["warnings"])
    if basis == "population":
        out["population"] = brief.get("population")
        if over := _over(out["population"], capacity["population"][2]):
            warnings.append(over)
    if warnings:
        out["warnings"] = warnings
    return out


def _stale(target_field: Any, brief: dict[str, Any]) -> list[str]:
    """方案的 target 和现在的意向书哪里对不上。"""
    got = target_field if isinstance(target_field, dict) else {}
    basis = "population" if picked(brief, "scale") == ["B"] else "capacity"
    computed = got.get("computed_from")
    pairs = {"规模依据": got.get("basis") == basis,
             "指定人口": basis != "population" or got.get("population") == brief.get("population"),
             "市长原话": got.get("mayor") == _said(brief),
             "扣地和密度的取向": isinstance(computed, dict) and computed.get("choices") == choices(brief)}
    return [name for name, same in pairs.items() if not same]


def brief_path(plan: dict[str, Any], plan_path: str | Path) -> Path:
    return Path(plan_path).resolve().with_name(f"{plan.get('proposal_id')}.brief.json")


def load_for(plan: dict[str, Any], plan_path: str | Path) -> dict[str, Any] | None:
    file = brief_path(plan, plan_path)
    return load_json(str(file)) if file.is_file() else None


def _opening(plan: dict[str, Any], plan_path: str | Path) -> bool:
    """还没有批准过任何一期：本方案没有，同目录里同一存档的别的方案也没有。在施工的城市不算开局。"""
    if consultation.approved_numbers(plan, plan_path) or consultation.passed_phases(plan, plan_path):
        return False
    mine = identity_of(plan)
    others = (load_json(str(file)) for file in Path(plan_path).resolve().parent.glob("*.approval.json"))
    # 演练和实机各算各的；批准文件没记 synthetic 的按同一类。
    return not any(other.get("save_id") == mine["save_id"] and other.get("synthetic", mine["synthetic"]) == mine["synthetic"]
                   for other in others)


def opening_gap(plan: dict[str, Any], plan_path: str | Path) -> tuple[bool, str] | None:
    """大范围总规缺意向书或 target：（是不是开局, 说明）。开局的不给登记，已在施工的只提醒。"""
    if consultation._zone_ha(plan.get("zones") or []) < consultation.LARGE_PLAN_HA:
        return None
    brief = load_for(plan, plan_path)
    missing, problems = [], []
    if brief is None:
        missing.append(f"没有市长意向书 {brief_path(plan, plan_path).name}（mayor_brief.py new）")
    elif problems := check(brief, plan):
        missing.append(f"意向书没核对通过：{'；'.join(problems[:3])}")
    if not plan.get("target"):
        missing.append("方案没写 target（mayor_brief.py target --into）")
    elif brief is not None and not problems and (wrong := _stale(plan["target"], brief)):
        missing.append(f"target 和意向书对不上（{'、'.join(wrong)}），重跑 mayor_brief.py target --into")
    return (_opening(plan, plan_path), "；".join(missing)) if missing else None


def densify_ha(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any]) -> float:
    """目标是按本图最大时，平地上还排低密、中密住宅或低层商业办公的公顷数；市长要保留低密的地方不算。"""
    terrain = city_plan._usable_terrain(snapshot)
    if (plan.get("target") or {}).get("basis") != "capacity" or terrain is None:
        return 0.0
    keeps = [city_plan._rect(k["rect"]) for k in (load_for(plan, plan_path) or {}).get("keep") or []
             if k.get("kind") == "low_density"]
    slope = city_plan._slope_at(terrain)
    total = 0.0
    for zone in plan.get("zones") or []:
        name, density = str(zone.get("zone")).lower(), zone.get("density")
        housing = re.search(r"residential|housing|mixed", name)
        if not (density == "low" and (housing or re.search(r"commercial|office", name)) or density == "medium" and housing):
            continue
        x0, z0, x1, z1 = city_plan._rect(zone["rect"])
        step = city_plan.CELL_M
        for i in range(int((x1 - x0) // step)):
            for j in range(int((z1 - z0) // step)):
                p = (x0 + (i + 0.5) * step, z0 + (j + 0.5) * step)
                if (slope(p) <= city_capacity.CORE_SLOPE_PCT and city_plan._water_depth(terrain, p) <= city_plan.WATER_DEPTH_M
                        and not any(a <= p[0] <= c and b <= p[1] <= d for a, b, c, d in keeps)):
                    total += step * step / 1e4
    return total


def _asks(plan: dict[str, Any], plan_path: str | Path) -> bool:
    """这份方案要不要按意向书扣事项：在施工的城市（已有批准分期）没写 target 的不扣，生成过意向书也不扣。"""
    return bool(plan.get("target")) or _opening(plan, plan_path)


def landscape_overlap(plan: dict[str, Any], plan_path: str | Path) -> dict[str, float]:
    """分区编号 → 压进市长要保留景观框的公顷数。"""
    keeps = [city_plan._rect(k["rect"]) for k in (load_for(plan, plan_path) or {}).get("keep") or []
             if k.get("kind") == "landscape"]
    out: dict[str, float] = {}
    for zone in plan.get("zones") or []:
        x0, z0, x1, z1 = city_plan._rect(zone["rect"])
        ha = sum(max(0.0, min(x1, c) - max(x0, a)) * max(0.0, min(z1, d) - max(z0, b)) for a, b, c, d in keeps) / 1e4
        if ha > 0:
            out[zone["id"]] = ha
    return out


HUB_NAMES = {"A": "机场", "B": "货运港", "C": "客运港", "D": "铁路货运站"}
PORT_KEYS = {"A", "B", "C"}  # 位置要市长定的：机场和港口
RESOURCE_KINDS = ("agriculture", "ore", "oil")


def _hub_keys(item: dict[str, Any], line: bool) -> set[str]:
    """这一项属于 hubs 题里的哪类设施（选项字母）；轮渡是城内公交，不算对外设施。"""
    if line:
        kind, cargo = item.get("type"), bool(item.get("cargo"))
        if kind == "airplane":
            return {"A"}
        if kind == "ship":
            return {"B"} if cargo else {"C"}
        return {"D"} if kind == "train" and cargo else set()
    name = f"{item.get('service')} {item.get('prefab')}".lower()
    if re.search(r"airport|airfield", name):
        return {"A"}
    if re.search(r"harbou?r|seaport|cruise|cargoport", name) and not re.search(r"fish|ferry", name):
        if "cargo" in name:
            return {"B"}
        return {"C"} if re.search(r"passenger|cruise", name) else {"B", "C"}
    return {"D"} if re.search(r"train|rail", name) and re.search(r"cargo|freight", name) else set()


def unchecked_resources(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any] | None,
                        phases: Any = None) -> str | None:
    """市长没说可以占资源地、方案有分区、手上又查不了分区压没压资源地：返回说明。phases 不给按还没批的各期。"""
    brief = load_for(plan, plan_path)
    if brief is None or picked(brief, "resource_use") == ["B"] or not _asks(plan, plan_path):
        return None
    if phases is None:
        done = consultation.approved_numbers(plan, plan_path) | consultation.passed_phases(plan, plan_path)
        phases = {z.get("phase") for z in plan.get("zones") or []} - done
    if not any(z.get("phase") in phases for z in plan.get("zones") or []):
        return None
    if snapshot is not None and all(city_plan._resource_layer(snapshot, kind) for kind in RESOURCE_KINDS):
        return None
    return "分区压没压沃土、矿、油地没查（没带快照或快照缺资源图层）"


def open_items(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """意向书里和分期有关的重大事项，写成会诊记录同样的条目（state、ask、hold、quote、date、release）。

    只管还没批过的分期，和以前因为这件事扣下过的项目；没有意向书的方案什么都不加。
    """
    brief = load_for(plan, plan_path)
    if brief is None:
        return []
    before: dict[str, set[str]] = {}
    for record in consultation.approval_of(plan, plan_path).get("records") or []:
        for item, why in (record.get("mayor_hold") or {}).items():
            before.setdefault(str(why), set()).add(item)

    def held_before_as(label: str) -> set[str]:  # 一项被几个话题扣住时理由拼在一起，按包含找
        return {i for why, ids in before.items() if f"意向书：{label}" in why for i in ids}

    if not _asks(plan, plan_path) and not any("意向书：" in why for why in before):
        return []
    done = consultation.approved_numbers(plan, plan_path) | consultation.passed_phases(plan, plan_path)
    zones = plan.get("zones") or []
    used: dict[str, list[dict[str, Any]]] = {
        "resource": [e for e in plan.get("extractions") or [] if e.get("type") in ("ore", "oil")]
        + _on_groundwater(plan, snapshot)[0],
        "skyline": [z for z in zones if z.get("density") == "high"],
        "hubs": [f for f in plan.get("facilities") or [] if _hub_keys(f, False) & PORT_KEYS]
        + [line for line in plan.get("transit") or [] if _hub_keys(line, True) & PORT_KEYS],
    }
    if snapshot is not None:
        rich = [cell for kind in RESOURCE_KINDS
                if (layer := city_plan._resource_layer(snapshot, kind)) for cell in layer[1]]
        used["resource"] += [z for z in zones
                             if any(city_plan._rects_overlap(city_plan._rect(z["rect"]), cell) for cell in rich)]
    unchecked = unchecked_resources(plan, plan_path, snapshot)
    out = []
    for topic, (qid, label, yes, no) in MAJOR.items():
        held_before = held_before_as(label)
        items = {item["id"]: item["phase"] for item in used[topic] if item.get("phase") not in done}
        items.update({item["id"]: item["phase"] for key in consultation.HOLD_KINDS for item in plan.get(key) or []
                      if item.get("id") in held_before})
        if not items:
            continue
        got = (brief.get("answers") or {}).get(qid) or {}
        choice = got.get("choice") or []
        agreed = len(choice) == 1 and choice[0] in yes
        # 高楼不在默认扣留之列：只有市长明确选了看图再定或不要高楼才扣。
        if topic == "skyline" and not held_before and not (got.get("status") == ANSWERED and not agreed):
            continue
        row: dict[str, Any] = {"phases": sorted(set(items.values())), "hold": sorted(items), "state": "等答复",
                               "ask": f"{label}：市长还没定", "effect": "这些先扣着，其余照做"}
        if got.get("status") == ANSWERED and (agreed or choice == [no]):
            refusal = "不要高楼" if topic == "skyline" else "不同意"
            row.update(state="已答复", release=agreed, quote=got.get("quote"), date=got.get("date"),
                       ask=f"{label}：市长{'同意' if agreed else refusal}")
        if unchecked and topic == "resource":
            row["ask"] += f"（{unchecked}）"
        out.append(row)
    for label, qid, refuses in UNWANTED:
        out += _refused(brief, plan, done, held_before_as(label), label, qid, refuses)
    return out


def _named(item: dict[str, Any], service: str, word: str) -> bool:
    return item.get("service") == service and word in str(item.get("prefab")).lower()


def _not_picked_hub(item: dict[str, Any], line: bool, chosen: list[str]) -> bool:
    keys = _hub_keys(item, line)
    return bool(keys) and not keys & set(chosen)


# 市长明确说不要的设施：（清单上的叫法, 题号, (项目, 是不是线路, 市长选的) → 是不是不要的）。没答过的题不扣。
UNWANTED = (
    ("对外设施没选", "hubs", _not_picked_hub),
    ("市长不要燃煤和焚烧", "dirty", lambda item, line, chosen: chosen == ["C"] and not line
     and (_named(item, "electricity", "coal") or _named(item, "garbage", "incinerat"))),
    ("市长不建大学", "services", lambda item, line, chosen: "D" in chosen and not line
     and _named(item, "education", "university")),
)


def _refused(brief: dict[str, Any], plan: dict[str, Any], done: set[int], held_before: set[str], label: str, qid: str,
             refuses: Any) -> list[dict[str, Any]]:
    """市长明确不要、方案里还排了的：单独扣住，改选了才放行。"""
    got = (brief.get("answers") or {}).get(qid) or {}
    said = {"quote": got.get("quote"), "date": got.get("date")} if got.get("status") == ANSWERED else {}
    number = next((n for n, q in enumerate(brief["questions"], 1) if q["id"] == qid), 0)
    refused: dict[str, int] = {}
    freed: dict[str, int] = {}
    kinds: set[str] = set()
    for key in ("facilities", "transit"):
        for item in plan.get(key) or []:
            if said and refuses(item, key == "transit", got["choice"]) and (
                    item.get("phase") not in done or item["id"] in held_before):
                refused[item["id"]] = item["phase"]
                if qid == "hubs":
                    kinds |= _hub_keys(item, key == "transit")
            elif item["id"] in held_before:
                freed[item["id"]] = item["phase"]
    out = []
    if refused:
        names = f"{'、'.join(HUB_NAMES[k] for k in sorted(kinds))}，市长没要这个设施" if kinds else "方案里还排了"
        out.append({"phases": sorted(set(refused.values())), "hold": sorted(refused), "release": False,
                    "state": "已答复", **said, "effect": "这些先扣着，其余照做",
                    "ask": f"{label}：{names}（第 {number} 题改选后放行）"})
    if freed:
        out.append({"phases": sorted(set(freed.values())), "hold": sorted(freed), "release": bool(said),
                    "state": "已答复" if said else "等答复", **said, "effect": "这些先扣着，其余照做",
                    "ask": f"{label}：以前扣过（第 {number} 题答过才放行）"})
    return out


def _polluting_zone(zone: dict[str, Any]) -> bool:
    name = str(zone.get("zone")).lower()
    return "industrial" in name and "office" not in name and not any(w in name for w in city_capacity.EXTRACTIVE)


def _polluting_facility(item: dict[str, Any]) -> bool:
    return item.get("service") == "sewage" or _named(item, "electricity", "coal") or _named(item, "garbage", "landfill")


def _on_groundwater(plan: dict[str, Any], snapshot: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str | None]:
    """还没批的污染项目里压在地下水上的；第二项是没查成的原因（没有污染项目时为 None）。"""
    zones = [z for z in plan.get("zones") or [] if _polluting_zone(z)]
    facilities = [f for f in plan.get("facilities") or [] if _polluting_facility(f)]
    if not zones and not facilities:
        return [], None
    grid = None if snapshot is None else city_plan._gridmap(snapshot, "groundWater")
    if grid is None:
        return [], "污染项目压没压地下水：没查（没带快照或快照缺地下水图层）"
    index, _, values = grid
    step = float(snapshot["gridmaps"]["groundWater"]["cellSize"]) / 2

    def wet(points: Any) -> bool:
        return any(values[index(p)] > 0 for p in points)

    def along(low: float, high: float) -> list[float]:
        return [min(low + n * step, high) for n in range(int((high - low) // step) + 2)]

    found, unknown = [], []
    for zone in zones:
        x0, z0, x1, z1 = city_plan._rect(zone["rect"])
        if wet((x, z) for x in along(x0, x1) for z in along(z0, z1)):
            found.append(zone)
    try:
        roads = city_plan._roads_by_id(plan)
    except (ValueError, KeyError, TypeError):
        roads = {}
    for item in facilities:
        try:
            site = city_plan._site(plan, item, roads)
        except (city_plan.DataMissing, ValueError, KeyError, TypeError):
            unknown.append(item["id"])
            continue
        if wet((site.at, *site.cells())):
            found.append(item)
    return found, f"{'、'.join(unknown)} 压没压地下水：没查（算不出位置）" if unknown else None


def reminders(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any] | None = None) -> list[str]:
    """清单里只列、不扣的提醒：没查成的项目，和默认没选却排了的对外设施。"""
    brief = load_for(plan, plan_path)
    if brief is None or not _asks(plan, plan_path):
        return []
    out = []
    if note := unchecked_resources(plan, plan_path, snapshot):
        out.append(f"占不可恢复资源｜{note}")
    if picked(brief, "resource_use") != ["B"] and (note := _on_groundwater(plan, snapshot)[1]):
        out.append(f"占不可恢复资源｜{note}")
    if (brief.get("answers") or {}).get("hubs", {}).get("status") != ANSWERED:
        done = consultation.approved_numbers(plan, plan_path) | consultation.passed_phases(plan, plan_path)
        ids = [item["id"] for key in ("facilities", "transit") for item in plan.get(key) or []
               if item.get("phase") not in done and _not_picked_hub(item, key == "transit", picked(brief, "hubs"))]
        if ids:
            out.append(f"提醒（不扣）｜{'、'.join(ids)} 是默认没选的对外设施；不要的话在意向书“对外设施”那题改")
    return out


def _pairs(values: list[str] | None) -> dict[str, str]:
    out = {}
    for value in values or []:
        key, sep, rest = value.partition("=")
        if not sep:
            raise ValueError(f"ANSWER_INVALID: 写成 题号=选项，收到 {value}")
        out[key.strip()] = rest.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="市长意向书：生成、登记答复、核对、列出", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    add = {name: sub.add_parser(name, allow_abbrev=False) for name in ("new", "ask", "answer", "check", "list", "target")}
    for name, p in add.items():
        if name != "new":
            p.add_argument("--brief", required=True)
    n = add["new"]
    n.add_argument("--snapshot", required=True)
    who = n.add_mutually_exclusive_group(required=True)
    who.add_argument("--plan")
    who.add_argument("--proposal-id")
    n.add_argument("--dir", default="logs/plans")
    n.add_argument("--profile", default=str(DEFAULT_PROFILE))
    n.add_argument("--force", action="store_true", help="覆盖已有意向书（答复会丢）")
    add["ask"].add_argument("--batches", action="store_true")
    a = add["answer"]
    a.add_argument("--quote", required=True)
    a.add_argument("--date", required=True)
    a.add_argument("--set", action="append", dest="picks")
    a.add_argument("--note", action="append")
    a.add_argument("--population", type=int)
    for flag in ("--keep-low", "--keep-landscape"):
        a.add_argument(flag, action="append", help="x0,z0,x1,z1")
    add["check"].add_argument("--plan")
    add["target"].add_argument("--snapshot", required=True)
    add["target"].add_argument("--into", help="把 target 写进这份方案")
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            proposal = args.proposal_id or load_json(args.plan)["proposal_id"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(proposal)):
                raise ValueError("BAD_FIELD: proposal_id 只能含字母、数字、点、下划线和连字符")
            folder = Path(args.plan).resolve().parent if args.plan else Path(args.dir)
            file = folder / f"{proposal}.brief.json"
            if file.is_file() and not args.force:
                raise ValueError(f"BRIEF_EXISTS: {file} 已经有意向书；登记答复用 answer，重来加 --force")
            brief = new(load_json(args.snapshot), proposal, args.profile)
            dump_json(brief, str(file))
            print(f"{file}\n\n{text(brief)}")
            return 0
        brief = load_json(args.brief)
        if args.command == "ask":
            if args.batches:
                dump_json(batches(brief))
            else:
                print(text(brief))
        elif args.command == "answer":
            keep = [{"kind": kind, "rect": [float(v) for v in value.split(",")]}
                    for kind, values in (("low_density", args.keep_low), ("landscape", args.keep_landscape))
                    for value in values or []]
            if any(len(k["rect"]) != 4 for k in keep):
                raise ValueError("ANSWER_INVALID: 框写成 x0,z0,x1,z1")
            answer(brief, args.quote, args.date, _pairs(args.picks), _pairs(args.note), args.population, keep)
            dump_json(brief, args.brief)
            print("\n".join(listing(brief)))
        elif args.command == "check":
            problems = check(brief, load_json(args.plan) if args.plan else None)
            dump_json({"ok": not problems, "problems": problems})
            return 2 if problems else 0
        elif args.command == "list":
            print("\n".join(listing(brief)))
        else:
            if problems := check(brief):
                raise ValueError("BRIEF_INCOMPLETE: " + "；".join(problems))
            result = target(brief, load_json(args.snapshot))
            if args.into:
                plan = load_json(args.into)
                if wrong := check(brief, plan):
                    raise ValueError("BRIEF_INCOMPLETE: " + "；".join(wrong))
                import plan_parts
                try:
                    plan_parts._guard_out(plan, Path(args.into), Path(args.into))
                except ValueError as exc:
                    if not str(exc).startswith("OUT_IS_APPROVED"):
                        raise
                    raise ValueError(f"OUT_IS_APPROVED: {args.into} 是批准过的方案原件，改了批准就失效；"
                                     "下次改版时在新版方案里写 target") from exc
                if plan.get("target") != result:
                    plan_parts._write(Path(args.into), {**plan, "target": result})
            dump_json({"ok": True, "target": result})
    except (OSError, ValueError, KeyError) as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
