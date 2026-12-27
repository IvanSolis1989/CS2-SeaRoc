#!/usr/bin/env python3
"""build_campaign.py — 市长批准后运行一次，把所选各期连续施工完。编单、施工、回读、推进都用 plan_executor。

顺序
  1. 骨架：各期除划区、推进、检查点和建成后设置以外的步骤按期号连着建，不换 revision，每期存一次基准档。
     买地、删线删区、改行政区和线路设置也在这一段；settings 放在每期划区和推进之后。
     没建成且现场没变的步骤记下跳过；说不清时停工。
     车站、码头、机场、货运站、大学、大医院：对口局登记过“不用做 TIA”的直接建，其余推迟（登记见 docs/tia-admission.md）。
     车站或车辆段没建成时，接到它的那一段轨道和要走这段的线路一起推迟；站建成后用同一条命令接着铺。
     后面分期压着搬迁旧址的路和换宽，等旧址拆完、走到那一期再做。
  2. 结算：核对拆改、快速路成组、接合，走 2 游戏小时，revision 加一，重新采集体检。
  3. 划区：逐期采集体检、过检查点、补一次跳过项，再按批放地。放量条件不满足就快进等待。

停下后用同一条命令接着做，已建成的不重建，上次跳过的再试一次；需要换版重采时程序自己做。
编单：所选各期一次编完，整城校验只做一遍（plan_executor.compile_orders）。划区时现场比编单快照晚超过 12 游戏小时，就用刚采的快照把
还没动的各期整批重编一次。换了方案版本先跑 plan_executor.refresh，每期和编它时的那份快照比（snapshots/ 按指纹存着）：全部沿用，
或变的只是没动过工的纯划区期，就接着原来的进度做，否则从骨架重新核对。含路或设施的期只要在上次骨架之后被重编过，不管是谁、
哪一次编的，都从骨架重来。每次编完把各期能不能开工、被什么挡写进 checklist.json。
有步骤没建成、延后或核对出问题时结果是 CAMPAIGN_PARTIAL（不算完工，开工前基准档继续固定）；只有没核成的项另列“未核实”。
骨架跳过太多（多半是同一个原因）时停在 TOO_MANY_SKIPPED，游戏保持暂停。
停在 NEEDS_MANUAL_CHECK 时填好核对表再运行。
只用于 unlimited；finite 按原流程逐期施工。进程要跑几个小时，须后台启动或在终端里运行。

放地节奏和放量门槛写在批准文件的 zoning_release，键和含义见 docs/manual/05-zoning-and-housing.md §3.6。

文件在 logs/campaign/<proposal_id>/：state.json、progress.txt（进度）、checklist.json（各期能不能开工）、failures.json（跳过、延后、核对问题和未核实清单，另列按 TIA 登记放行的，代码 TIA_CLEARED）、
demolished.json（拆除清单）。

用法
  build_campaign.py estimate --plan P --phases 28-50 [--approval A] [--interval-hours N --batch-ha N --housing-ha N]
  build_campaign.py run --plan P --approval A --phases 28-50 [--gap-fill-approval G] [--without-preview "依据"]
按一张清单跨分期放分区（逻辑在 zone_release.py，说明见 05 册 §3.6）
  build_campaign.py check  --plan P --approval A --zones 清单 [--batch 编号] [--snapshot 快照]
  build_campaign.py run    --plan P --approval A --zones 清单 [--batch 编号] [--until 07:00] [--max-ha 300] [--stop-on-deadlock]
  build_campaign.py status --plan P --approval A --zones 清单
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import capture_snapshot  # noqa: E402
import city_facts  # noqa: E402
import city_growth_check  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import plan_clearance  # noqa: E402
import plan_buildings  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_review  # noqa: E402
import plan_rework  # noqa: E402
import record_metrics  # noqa: E402
import rework_run  # noqa: E402
import rollback_slots  # noqa: E402
import run_audit  # noqa: E402
import jam_tolerance  # noqa: E402
import sim_hold  # noqa: E402
import work_order_lock  # noqa: E402
from _common import dump_json, identity_of, load_json, now_iso  # noqa: E402

FPH = pe.FRAMES_PER_HOUR
NO_LIMIT = 10 ** 9
SIM_PARAMS = {"speed": 8, "dismissPopups": True}  # 桥接受 0.5–8；停手线在暂停时读，倍速不影响读数
SETTLE_H, AFTER_BATCH_H = 2.0, 2.0
AUDIT_WAIT_H, RELEASE_WAIT_H = 24.0, 48.0  # 等体检放行、等放量条件最多走几个游戏小时
HELD_TRIES, HELD_S = 60, 10.0  # 游戏被弹窗或失焦按住时等多久

# 放量口径，docs/manual/05-zoning-and-housing.md §3.6。行驶车辆默认上限 800，可按市长批准调整。
DRIVING_VEHICLES_MAX = 800
# zoning_release 认的键：(类型, 下限, 上限)，另有 evening_only（真假值）和说明依据的 basis。范围是初值，待市长确认。
# 瓶颈上限总低于停手线的处数：放地门槛放宽了，推进中的停手线不动。死锁、缺水缺电、倒灌、失业率没有可改的键。
# 继续识别历史批准中的停驶字段，现场停驶数据仅供观察。
RELEASE_BOUNDS = {
    "batch_ha": (float, 1, city_growth_check.BATCH_HA_MAX), "housing_ha": (float, 1, city_growth_check.BATCH_HA_MAX), "interval_hours": (float, 1, 24),
    "bottlenecks_max": (int, 0, pe.GROWTH_STOP_LINES["bottlenecks_min"] - 1),
    "driving_per_1000": (float, 1, 200), "stopped_per_1000": (float, 1, 50),
    "driving_vehicles_max": (int, 1, 50000), "stopped_vehicles_max": (int, 1, 10000),
    "unemployment_max": (float, 1, 10)}  # 只许比 JOBLESS_PERCENT 更严
RELEASE_SWITCHES = ("evening_only", "housing_night")  # 真假值；housing_night 为真是市长准许 0–8 点放住宅，死锁时照样不放
# 写了其中任何一项算新节奏：另按小学学位收住宅，低速长排队要同一处连续两次读到才算。只写车辆绝对值的老批准文件行为不变。
PACE_KEYS = ("batch_ha", "housing_ha", "interval_hours", "evening_only", "bottlenecks_max",
             "driving_per_1000", "stopped_per_1000")
SCHOOL_FILL_H = 6.0  # 划下去约 6 游戏小时住满（05 §3.5 实测）；这段时间里刚放的住宅按仍要占学位算
DAY_HOURS, EVENING_HOUR = (12, 16), 19  # 依据白天平峰读数，晚高峰后、午夜前放
JOBLESS_PERCENT, JOBLESS_H = 10.0, 12.0  # 失业率超线持续半个游戏日，不再放住宅
BATCH_HA, HOUSING_HA = city_growth_check.BATCH_HA, city_growth_check.HOUSING_HA
ISLAND_MARGIN_M = 56.0  # 分区离孤立路段这么近就先不划：进深 48 m 加半个路宽
NOT_CHECKED = "需求、空置、中学学位、水电余量、垃圾、高压线退距"  # §3.6 里程序没查的放量条件

# 停在这些代码、且现场没有半截工程时放开游戏；其余保持暂停。
RELEASABLE = pe.RELEASE_CODES | pe.RESTORE_CODES | {
    "CAMPAIGN_DONE", "CAMPAIGN_PARTIAL", "NEEDS_MANUAL_CHECK", "RELEASE_WAIT", "PLAN_INVALID", "CAPTURE_INCOMPLETE",
    "ZONING_RELEASE_INVALID", "JAM_TOLERANCE_INVALID"}
# 骨架跳过到这个数量且超过试过步数的这个比例（过半），按共同原因停工（项目初值）。
SKIP_HALT_MIN, SKIP_HALT_SHARE = 10, 0.5

# 预计时长的依据
STEP_S, BATCH_S, PHASE_S = 2.6, 20.0, 30.0  # 历史均值一步 2.6 秒；成片一批和每期固定开销是假设
HOUR_S = (23.0, 52.0)  # 一游戏小时：8 倍速名义值、4 倍速实测
COMPILE_S = (240.0, 1.5)  # 编单：整城校验（方案里有旧错误要裁开看时；没有时约 100 秒）、每期（34 期实测共 283 秒）


def _made(order: dict[str, Any]) -> Any:
    """这张工单是哪一次编的；内容变了重编过就不同（laid_sha256 含全部步骤），沿用不变。纯划区的期重编不影响骨架，都算一样。"""
    return "zoning" if pe._only_zoning(order["steps"]) else [order.get(key) for key in ("revision", "snapshot_sha256", "tool_sha256", "laid_sha256")]


def _kind(step: dict[str, Any]) -> str:
    return step["expect"]["kind"]


# 开采区和划区一样分批放：不增加居民，但会引来企业和货车，须在路网接通、体检绿、游戏推进时逐个放、放完看一段。
ZONING = ("zone", "extractor", "extractor_area")


def _skeleton(step: dict[str, Any]) -> bool:
    # 设置放每期末尾，随本期推进步骤一起跑；late 是搬迁里要等走过模拟才能做的几步，也在那时做。
    return _kind(step) not in (*ZONING, "sim", "checkpoint", "setting", *plan_buildings.SETTING_KINDS) and not step.get("late")


def _area_ha(step: dict[str, Any]) -> float:
    x0, z0, x1, z1 = step["expect"]["rect"]
    return abs((x1 - x0) * (z1 - z0)) / 1e4


def _is_housing(step: dict[str, Any]) -> bool:
    return "residential" in step["expect"].get("zone", "").lower()


def release_rules(given: Any) -> dict[str, Any]:
    """核对批准文件的 zoning_release，返回其中改动的项（不含 basis）；没写返回空。任一项不合格就停。"""
    if given is None:
        return {}
    if not isinstance(given, dict):
        raise pe.Halt("ZONING_RELEASE_INVALID", "zoning_release 须是一组键值")
    rules = {key: value for key, value in given.items() if key != "basis"}
    wrong = []
    for key, value in rules.items():
        if key in RELEASE_SWITCHES:
            if type(value) is not bool:
                wrong.append(f"{key} 须是 true 或 false，现在是 {value!r}")
        elif key not in RELEASE_BOUNDS:
            wrong.append(f"不认识的键 {key}")
        else:
            kind, low, high = RELEASE_BOUNDS[key]
            if type(value) not in ((int,) if kind is int else (int, float)) or not low <= value <= high:
                wrong.append(f"{key} 须是 {low}–{high} 的{'整数' if kind is int else '数'}，现在是 {value!r}")
    if not wrong and rules.get("housing_ha", 0) > rules.get("batch_ha", BATCH_HA):
        wrong.append(f"housing_ha 不能大于每批总量 {rules.get('batch_ha', BATCH_HA):g} ha")
    basis = given.get("basis")
    if rules and not (isinstance(basis, str) and basis.strip()):
        wrong.append("改了放量口径须写非空的 basis（市长原话或记录位置）")
    if wrong:
        raise pe.Halt("ZONING_RELEASE_INVALID", "批准文件的 zoning_release：" + "；".join(wrong))
    return rules


def night_basis(approval: Any) -> str | None:
    """市长准许夜里放住宅的原话；没写 housing_night 或写了 false 返回 None，照旧不放。"""
    given = approval.get("zoning_release") if isinstance(approval, dict) else None
    return str(given["basis"]) if release_rules(given).get("housing_night") else None


def _paced(rules: dict[str, Any]) -> bool:
    return any(key in rules for key in PACE_KEYS)


def _release_lines(rules: dict[str, Any], population: Any) -> dict[str, float]:
    """核本次行驶车辆上限。5,000 人以下只用绝对值，有比率时人口读不到按不合格。"""
    small = type(population) is int and population < pe.ZONE_CHECK_POPULATION
    caps = [rules["driving_vehicles_max"]] if "driving_vehicles_max" in rules else []
    if "driving_per_1000" in rules and not small:
        caps.append(round(rules["driving_per_1000"] * population / 1000, 1) if type(population) is int else 0)
    return {"driving_vehicles_max": min(caps) if caps else DRIVING_VEHICLES_MAX}


def zone_batches(steps: list[dict[str, Any]], batch_ha: float | None = None,
                 housing_ha: float | None = None, *, office_last: bool = True) -> list[list[dict[str, Any]]]:
    """按方案顺序分批，办公排最后（office_last 为假时次序照给的来）。默认每批合计不超过 15 ha、住宅不超过 6 ha；单块超限的自成一批。"""
    batch_ha, housing_ha = batch_ha or BATCH_HA, housing_ha or HOUSING_HA
    out: list[list[dict[str, Any]]] = []
    total = housing = 0.0
    for step in sorted(steps, key=lambda s: office_last and "office" in s["expect"]["zone"].lower()):
        area = _area_ha(step)
        homes = area if _is_housing(step) else 0.0
        if not out or total + area > batch_ha or homes and housing + homes > housing_ha:
            out.append([])
            total = housing = 0.0
        out[-1].append(step)
        total, housing = total + area, housing + homes
    return out


def _span(seconds: float) -> str:
    return f"{seconds / 60:.0f} 分钟" if seconds < 5400 else f"{seconds / 3600:.1f} 小时"


def _batch_homes(steps: list[dict[str, Any]], rules: dict[str, Any]) -> list[bool]:
    """每批含不含住宅：分区批，加上开采区（每个开采区单独放一次）。"""
    zones = zone_batches([s for s in steps if _kind(s) == "zone" and not s["tia"]],
                         rules.get("batch_ha"), rules.get("housing_ha"))
    lots = {s["source"] for s in steps if _kind(s) in ZONING and _kind(s) != "zone"}
    return [any(map(_is_housing, batch)) for batch in zones] + [False] * len(lots)


def _grown_hours(steps: list[dict[str, Any]]) -> float:
    return sum(s["params"]["hours"] for s in steps if _kind(s) == "sim")


def _zoning_hours(groups: list[tuple[list[bool], float]], rules: dict[str, Any]) -> float:
    """划区段要走几个游戏小时。groups 是每期 (各批含不含住宅, 推进步骤的小时数)。

    没写 interval_hours 时一批约一个游戏日。写了就按钟点排一遍：从早上 8 点起，两批至少隔这么久；放完推进
    AFTER_BATCH_H 再读两次数，所以最快约 3 小时一批。放量条件达不到、学位不够的等待没算。
    """
    gap = rules.get("interval_hours")
    if gap is None:
        return sum(len(homes) * 24 + grown for homes, grown in groups)
    now, last = 8.0, None
    for batches, grown in groups:
        for homes in batches:
            at = now + 1 if last is None else max(now + 1, last + gap)
            if rules.get("evening_only"):
                at += max(0, EVENING_HOUR - at % 24)
            elif homes:
                at += max(0, pe.ZONE_CLOSED_HOURS[1] - at % 24)
            last, now = at, at + AFTER_BATCH_H
        now += grown
    return now - 8.0


def _zoning_seconds(groups: list[tuple[list[bool], float]], rules: dict[str, Any]) -> tuple[float, float]:
    hours = _zoning_hours(groups, rules)
    return hours * HOUR_S[0], hours * HOUR_S[1]


def _pace_note(rules: dict[str, Any]) -> str:
    gap = rules.get("interval_hours")
    if gap is None:
        when = "晚高峰后放" if rules.get("evening_only", True) else "第二次合格读数就放"
        return f"放量只看白天读数、{when}，约一游戏日一批"
    when = "只在 19 点后放" if rules.get("evening_only") else "住宅避开 0–8 点"
    return f"两批至少隔 {gap:g} 游戏小时，{when}"


def estimate(plan: dict[str, Any], phases: list[int], rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """步骤数和预计时长，只读方案。rules 是 release_rules 核过的放量改动项。"""
    rules = rules or {}
    by_phase = {no: pe._plan_steps(plan, no) for no in phases}
    steps = [s for group in by_phase.values() for s in group]
    roads = sum(s["route"] == "/build/road/connect" and s["work"] == "road" for s in steps)
    others = sum(_kind(s) not in (*ZONING, "sim", "checkpoint") for s in steps) - roads  # 耗时上设置也算一步
    groups = [(_batch_homes(group, rules), _grown_hours(group)) for group in by_phase.values()]
    batches = sum(len(homes) for homes, _ in groups)
    skeleton = (math.ceil(roads / pe.BATCH_MAX) * BATCH_S + others * STEP_S + len(phases) * PHASE_S,
                (roads + others) * STEP_S + len(phases) * PHASE_S)
    zoning = _zoning_seconds(groups, rules)
    compiling = COMPILE_S[0] + COMPILE_S[1] * (len(phases) - 1)
    return {"phases": len(phases), "steps": len(steps), "kinds": dict(Counter(map(_kind, steps))), "roads": roads,
            "other_skeleton": others, "zone_batches": batches, "skeleton_seconds": skeleton, "zoning_seconds": zoning,
            "compile_seconds": compiling,
            **({"release": rules, "zoning_hours": round(_zoning_hours(groups, rules), 1)} if rules else {}),
            "text": [
                f"预计：道路和设施 {_span(skeleton[0])}–{_span(skeleton[1])}（{roads} 段路、{others} 个其他步骤；"
                f"历史均值一步 {STEP_S} 秒，成片一批按 {BATCH_S:.0f} 秒假设）",
                f"编单另需约 {_span(compiling)}（各期一起编；结算后、以及快照旧了以后要整批再编）；道路和设施阶段从开工到结算游戏一直停着，含编单",
                f"划区另需 {_span(zoning[0])}–{_span(zoning[1])}（{batches} 批，{_pace_note(rules)}；"
                f"一游戏小时按 {HOUR_S[0]:.0f}–{HOUR_S[1]:.0f} 秒，8 倍速未实测；放量条件长期达不到会停）",
            ]}


class ReleaseGate:
    """放量条件：一次次读数喂进来，够条件时 feed 返回真。连续施工和按清单放地共用。

    没写 interval_hours：上一批之后要有同一天白天相隔约 1 小时的两次合格读数，到晚上读数仍合格才放
    （evening_only 为 false 时第二次合格就放）。写了：离上一批够间隔后，相隔约 1 小时的连续两次读数合格就放，钟点不限
    （evening_only 为 true 时只在 19 点后放）；含住宅的批仍避开执行器不放住宅的 0–8 点，市长准许的除外。
    """

    def __init__(self, frame: int, released_at: int | None = None) -> None:
        self.start, self.released_at = frame, released_at
        self.noon: list[tuple[Any, int]] = []  # 当天连续合格读数的（日期, 帧）
        self.ok_from: int | None = None  # 按间隔放时，连续合格读数从哪一帧起
        self.stuck: dict[Any, int] = {}  # 低速长排队的路段 -> 从哪一帧起每次都读到
        self.refused: list[str] = []  # 最近一次读数没过的项，供等候和停工说明
        self.busy: list[str] = []  # 最近一次读数超线的项，不管钟点；放到一半换气后看这个
        self.lines: dict[str, float] = {}
        self.closed = False  # 只差钟点

    def due(self, rules: dict[str, Any]) -> int:
        """间隔到期的帧。"""
        gap = rules.get("interval_hours")
        if gap is None or self.released_at is None:
            return self.start
        return max(self.start, self.released_at + (gap - 0.1) * FPH)

    def feed(self, seen: dict[str, Any], frame: int, rules: dict[str, Any], homes: bool, base_cap: int, tolerated: int | None) -> bool:
        """seen 是 pe._city_readings 的读数；base_cap 是批准文件容许的瓶颈数，tolerated 是市长容许条件算出的处数。"""
        paced, gap = _paced(rules), rules.get("interval_hours")
        evening = rules.get("evening_only", gap is None)
        clock = re.search(r"(\S+)[ T](\d{1,2}):\d{2}", str(seen["game_time"]))
        day, hour = (clock[1], int(clock[2])) if clock else (None, -1)
        lines = _release_lines(rules, seen["population_with_move_in"])
        cap = base_cap if tolerated is None else max(base_cap, tolerated)
        self.lines = {**lines, **({"bottlenecks_max": cap} if paced or tolerated is not None else {})}
        calm = type(seen["bottlenecks"]) is int and seen["bottlenecks"] <= cap and seen["deadlocks"] == 0
        if paced:  # 同一处隔半小时以上两次都堵才算
            self.stuck = {place: self.stuck.get(place, frame) for place in seen["slow_places"]}
            jammed = any(frame - since >= 0.5 * FPH - pe.SIM_SLACK_FRAMES for since in self.stuck.values())
        else:
            jammed = seen["slow_queues"] != 0
        jammed = jammed and tolerated is None  # 容许瓶颈时，低流畅长排队一并容许
        busy = [name for name, ok in (
            ("瓶颈或死锁", calm), ("低速长排队", not jammed),
            ("行驶车辆", type(seen["driving_vehicles"]) is int and seen["driving_vehicles"] < lines["driving_vehicles_max"]),
        ) if not ok]
        self.busy, self.closed = busy, False
        self.refused = busy
        if gap is None:
            if DAY_HOURS[0] <= hour < DAY_HOURS[1]:
                if busy:
                    self.noon = []
                elif not self.noon or self.noon[-1][0] != day:
                    self.noon = [(day, frame)]
                elif frame - self.noon[-1][1] >= 0.9 * FPH:
                    self.noon.append((day, frame))
            enough = len(self.noon) >= 2 and self.noon[-1][0] == day and not busy
            self.closed = enough and evening and hour < EVENING_HOUR
            return enough and not self.closed
        self.ok_from = None if busy else frame if self.ok_from is None else self.ok_from
        if evening:
            closed = hour < EVENING_HOUR
        else:  # 和执行器的 ZONING_HOUR 同一条件，免得发出去才被拦
            small = type(seen["population"]) is int and seen["population"] < pe.ZONE_CHECK_POPULATION
            closed = homes and not small and hour < pe.ZONE_CLOSED_HOURS[1] and not (rules.get("housing_night") and hour >= 0)
        enough = self.ok_from is not None and frame - self.ok_from >= 0.9 * FPH and frame >= self.due(rules)
        self.closed = enough and closed
        return enough and not closed


class Campaign:
    pins = True  # 第一份基准档要不要固定到整场结束

    def __init__(self, plan_path: str | Path, approval_path: str | Path, phases: list[int], gap_approval: Any = None,
                 without_preview: str | None = None, transport: Callable[..., Any] | None = None) -> None:
        self.plan_path, self.approval_path = Path(plan_path).resolve(), Path(approval_path).resolve()
        self.phases, self.gap_approval, self.transport = sorted(set(phases)), gap_approval, transport
        self.without_preview = without_preview
        if self.plan_path.parent.name != "plans":
            raise pe.Halt("PLAN_LOCATION", "方案须放在 plans/ 目录下")
        if not self.phases or self.phases != list(range(self.phases[0], self.phases[-1] + 1)):
            raise pe.Halt("BAD_INPUT", "--phases 须是连续的分期")
        self.plan = city_plan.load_plan(self.plan_path)
        if not city_plan._format_errors(self.plan):
            self.plan = plan_rework.expanded(self.plan)
        self.proposal = self.plan["proposal_id"]
        self.campaign_id = f"campaign-{self.proposal}"
        self.orders = self.plan_path.parent.parent / "work-orders"
        self.home = self.plan_path.parent.parent / "campaign" / self.proposal
        self.later_errors: list[dict[str, Any]] = []
        self.checks: dict[Any, dict[str, Any]] = {}  # 本进程里已经做过的整城校验，开工核对和编单共用
        self.together = True  # 整批编不过就改回逐期编
        self.raw = work_order_lock.DEFAULT_AUDIT_SUMMARY.with_name("raw_latest.json")
        self.bridge = pe._Bridge(bridge_guard.WRITER_ROLE, None, transport)
        self.hold = sim_hold.Hold(self.bridge.call)
        self.state: dict[str, Any] = {}
        self.frame = 0
        self.observed_frame: int | None = None
        self.total = 0
        self.rules: dict[str, Any] = {}  # 批准文件 zoning_release 里改动的项
        self.cleared: dict[str, str] = {}  # 按登记放行、不用做 TIA 的设施 → 依据
        self.review: dict[str, str] = {}  # 还不能放行的车站、码头、机场、货运站、大学、大医院 → 原因
        self.snapshot: dict[str, Any] = {}  # 开工或续办时的快照，认本次以前就建好的设施和轨道
        self._standing: tuple[set[str] | None, set[str] | None] | None = None
        self._moves: dict[str, str] | None = None  # 要等搬迁拆掉旧址才能做的路和改建 → 哪一处搬迁
        self._rails: tuple[dict[str, str], dict[str, int], dict[str, set[str]], dict[str, set[str]]] | None = None

    # ------------------------------------------------------------ 状态、锁、进度

    def save_state(self) -> None:
        pe._save(self.home / "state.json", self.state)

    @contextmanager
    def locked(self, who: dict[str, Any]) -> Iterator[str]:
        """取工单锁，退出时释放。token 先落盘，进程被杀后下次认得出是自己遗留的锁。"""
        token = uuid.uuid4().hex
        self.state["lock_token"] = token
        self.save_state()
        work_order_lock.acquire(**{key: who[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")},
                                token=token, lock_path=bridge_guard.DEFAULT_LOCK_PATH)
        outer, self.bridge.token = self.bridge.token, token
        try:
            if "steps" in who:
                self.settle_growth(who["phase"])
            yield token
        finally:
            self.bridge.token = outer
            work_order_lock.release(token, lock_path=bridge_guard.DEFAULT_LOCK_PATH)

    def campaign_lock(self, revision: int) -> Any:
        return self.locked({"save_id": self.state["save_id"], "synthetic": self.state["synthetic"], "revision": revision,
                            "wo_id": self.campaign_id, "run_id": self.run_id()})

    def run_id(self) -> str:
        return f"campaign-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"

    def reclaim_lock(self) -> None:
        lock = work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH)
        if lock is None:
            return
        if lock.get("token") != self.state.get("lock_token"):
            raise pe.Halt("LOCK_BUSY", {key: lock.get(key) for key in work_order_lock.PUBLIC_FIELDS})
        work_order_lock.release(lock["token"], lock_path=bridge_guard.DEFAULT_LOCK_PATH)

    def sync(self) -> None:
        """自己推进过之后记下帧号。"""
        self.frame = self.bridge.read("/state")["simulation"]["frameIndex"]
        self.state["last_frame"] = self.frame
        self.save_state()

    def still(self) -> None:
        """两段之间程序一直停着游戏，帧号变了说明有别的操作。"""
        sim = self.bridge.read("/state")["simulation"]
        if sim["frameIndex"] < self.frame:
            raise pe.Halt("SAVE_ROLLED_BACK", "游戏帧号变小了，说明读回了旧档")
        if sim["frameIndex"] != self.frame or sim["paused"] is not True:
            raise pe.Halt("SIM_ADVANCED", {"expected_frame": self.frame, "frame": sim["frameIndex"], "paused": sim["paused"]})

    def pause_for_work(self, who: dict[str, Any]) -> dict[str, Any]:
        """沿用本次实际运行状态；界面原先按住时保持原样。"""
        state = pe._game_state(self.bridge, who)
        if reason := state["simulation"].get("forcedPause"):
            raise pe.Halt("POPUP_NEEDS_MAYOR" if reason == "popup" else "SIM_HELD",
                          f"开工前模拟已被 {reason} 按住，保持界面和倍速")
        return self.hold.pause(state=state)

    def order_path(self, phase: int) -> Path:
        return self.orders / f"{self.proposal}-p{phase}.json"

    def built_orders(self) -> list[dict[str, Any]]:
        return [load_json(str(path)) for path in map(self.order_path, self.phases) if path.is_file()]

    def built(self) -> set[str]:
        """建成过的步骤（期号:步骤号）。重编后步骤回到待办，要回读过才记 ok，所以累计记在 state 里。"""
        since = self.state.get("since", 0)  # 更早版本的工单可能来自读档前的时间线
        return set(self.state.get("built", [])) | {
            f"{order['phase']}:{step['op_id']}" for order in self.built_orders() if order["revision"] >= since
            for step in order["steps"] if step["state"] == "ok"}

    def failures(self) -> list[dict[str, Any]]:
        """跳过、延后和核对出问题的步骤，每个步骤一条。"""
        done = {key.split(":", 1)[1] for key in self.built()}
        postponed_but_built = self.review.keys() - self.unbuilt(self.review)  # 人单独建好的
        found: list[dict[str, Any]] = []
        for order in self.built_orders():
            for step in order["steps"]:
                why = step["result"].get("blocked") or step["result"].get("last_blocked")  # last_blocked 是还没轮到再试的
                if why and step["state"] != "ok":
                    found.append({"phase": order["phase"], "op_id": step["op_id"], "code": why["code"], "reason": why["reason"]})
        found += [{"op_id": op, "code": "POSTPONED", "reason": why}
                  for op, why in self.state.get("postponed", {}).items() if op not in done | postponed_but_built]
        found += [{"op_id": op, "code": "VERIFY", "reason": why}
                  for key in ("findings", "unusable") for op, why in self.state.get(key, {}).items()]
        found += [{"op_id": op, "code": "UNVERIFIED", "reason": why}
                  for key in ("unchecked", "unjudged") for op, why in self.state.get(key, {}).items()]
        merged: dict[str, dict[str, Any]] = {}
        for item in found:
            first = merged.setdefault(item["op_id"], item)
            if first is not item:
                first["reason"] += f"；另 {item['code']}：{item['reason']}"
        return list(merged.values())

    def list_failures(self, failures: list[dict[str, Any]]) -> None:
        cleared = [{"op_id": item, "code": "TIA_CLEARED", "reason": f"按登记放行：{why}"} for item, why in self.cleared.items()]
        dump_json(failures + cleared, str(self.home / "failures.json"))

    def remaining(self) -> str:
        """划区阶段按没划完的期估算。"""
        left: list[list[dict[str, Any]]] = []
        phases = [no for no in self.phases if no not in self.state.get("done", [])]
        for no in phases:
            path = self.order_path(no)
            steps = load_json(str(path))["steps"] if path.is_file() else pe._plan_steps(self.plan, no)
            left.append([s for s in steps if s.get("state") != "ok"])
        if self.rules.get("interval_hours") is None:  # 一批一个游戏日时合起来估
            left = [[s for group in left for s in group]]
        groups = [(_batch_homes(group, self.rules), _grown_hours(group)) for group in left]
        low, high = _zoning_seconds(groups, self.rules)
        return f"划区约 {_span(low)}–{_span(high)}（{len(phases)} 期、{sum(len(homes) for homes, _ in groups)} 批）"

    def progress(self, what: str) -> None:
        built, failures = self.built(), self.failures()
        done = {key.split(":", 1)[1] for key in built}
        left = self.total - len(built) - sum(f["op_id"] not in done for f in failures)
        skipped = [f for f in failures if f["code"] != "UNVERIFIED"]
        remain = f"道路和设施约 {_span(left * STEP_S)}" if self.state.get("stage") == "skeleton" else self.remaining()
        text = f"{now_iso()}\n{what}\n已建 {len(built)}/{self.total}，跳过或延后 {len(skipped)}，剩余：{remain}\n"
        (self.home / "progress.txt").write_text(text, encoding="utf-8")
        self.list_failures(failures)
        print(what, f"| 已建 {len(built)}/{self.total}", file=sys.stderr, flush=True)

    # ------------------------------------------------------------ 调用执行器

    def usable(self, order: dict[str, Any], snapshot: dict[str, Any], revision: int) -> bool:
        """这张工单是不是现在就能用：本方案、本版编的；还没碰过的，编单快照不能比现场旧太多。"""
        if (order["plan_sha256"], order["revision"], order["save_id"]) != (city_plan.plan_sha256(self.plan), revision, self.state["save_id"]):
            return False
        now, taken = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex"), order.get("snapshot_frame")
        return pe._started(order, since=True) or type(now) is not int or type(taken) is not int or (now - taken) / FPH <= pe.SNAPSHOT_STALE_H

    def compile(self, phase: int, snapshot: dict[str, Any], revision: int) -> dict[str, Any]:
        """本版已经编过的工单直接用，步骤进度以它为准。要编就把后面还不能用的各期一起编好。"""
        def ready(no: int) -> bool:
            return (path := self.order_path(no)).is_file() and self.usable(load_json(str(path)), snapshot, revision)

        if ready(phase):
            return self.accept(phase, snapshot, revision)
        self.state["built"] = sorted(self.built())  # 重编会把 ok 清回待办
        self.save_state()
        self.keep_snapshot(snapshot)
        batch = self.compile_batch([no for no in self.phases if no == phase or no > phase and self.together
                                    and no not in self.state.get("done", []) and not ready(no)], snapshot)
        if batch.invalid and len(batch.phases) > 1 and self.state["stage"] == "zoning":  # 后面某期有错，不该拦住这一期：轮到它时再停
            self.together = False
            batch = self.compile_batch([phase], snapshot)
        if halt := batch.invalid or batch.halts.get(phase):
            raise halt
        return self.accept(phase, snapshot, revision)

    def accept(self, phase: int, snapshot: dict[str, Any], revision: int) -> dict[str, Any]:
        """这一期照这张工单做。state 的 laid 记着各期用的是哪一次编的，换方案后据此认出含路或设施的期有没有被重编过。"""
        order = load_json(str(self.order_path(phase)))
        if self.state.setdefault("laid", {}).get(str(phase)) != _made(order):
            self.keep_snapshot(snapshot)
            self.state["laid"].update((str(o["phase"]), _made(o)) for o in self.built_orders() if self.usable(o, snapshot, revision))
            self.save_state()
        return order

    def keep_snapshot(self, snapshot: dict[str, Any]) -> None:
        """编单用的快照按指纹各存一份，写工单之前存；没有工单再用的删掉。"""
        folder, sha = self.home / "snapshots", city_plan._snapshot_sha256(snapshot)
        if not (file := folder / f"{sha}.json").is_file():
            pe._save(file, snapshot)
        used = {sha, *(order.get("snapshot_sha256") for order in self.built_orders())}
        for old in folder.glob("*.json"):
            if old.stem not in used:
                old.unlink()

    def compile_batch(self, phases: list[int], snapshot: dict[str, Any]) -> Any:
        batch = pe.compile_orders(self.plan_path, self.approval_path, phases, snapshot, campaign_from=self.phases[0],
                                  campaign_to=self.phases[-1], again=True, seen=self.checks)
        listed = pe.rows(batch)
        dump_json(listed, str(self.home / "checklist.json"))
        print(f"编好第 {plan_review.label(plan_review.Phases(batch.done or phases))} 期" if batch.done else "没编成",
              f"| {pe.order_list.summary(listed)['summary']}，见 {self.home / 'checklist.json'}", file=sys.stderr, flush=True)
        return batch

    def carried_on(self, snapshot: dict[str, Any]) -> bool:
        """换了方案版本：旧工单都能沿用，或变的只是没动过工的纯划区期（已当场重编），就不用从骨架重来。

        不能只看这一次是沿用还是重编：上次重编完就停下、或人先手工跑过 refresh 的，这次全是沿用。所以拿 state 的 laid 比；
        从骨架重来的新进度存盘之前 laid 不变，中间停几次结论都一样。
        """
        self.keep_snapshot(snapshot)
        try:
            told = pe.refresh(self.plan_path, self.approval_path, self.phases, snapshot, taken=self.home / "snapshots",
                              campaign_from=self.phases[0], campaign_to=self.phases[-1], seen=self.checks)
        except pe.Halt as halt:
            print(f"旧工单没有沿用：{halt.code} {halt.reason}", file=sys.stderr, flush=True)
            return False
        dump_json(told["list"], str(self.home / "checklist.json"))
        print("换方案：" + "；".join(f"第 {row['phase']} 期{row['action']}（{row['why']}）" for row in told["list"] if row["action"] != pe.KEEP)
              + f"；其余 {len(told['kept'])} 期沿用", file=sys.stderr, flush=True)
        laid = self.state.get("laid", {})
        redone = [order["phase"] for order in self.built_orders() if laid.get(str(order["phase"])) != _made(order)]
        if told["ok"] and redone:
            print(f"第 {plan_review.label(plan_review.Phases(redone))} 期含路或设施，上次骨架之后重编过：从骨架重新核对", file=sys.stderr, flush=True)
        return told["ok"] and not redone

    def standing(self) -> tuple[set[str] | None, set[str] | None]:
        """快照里已经建好的（设施, 轨道段）；快照没有这类清单的一项为 None。"""
        if self._standing is None:
            pieces, _, _, sites = pe._layout(self.plan)
            tracks = [p for p in pieces if p.net == "track"]
            facilities, others = city_plan._standing(self.plan, sites, self.snapshot)
            existing = city_plan._existing_tracks(self.snapshot)
            laid = city_plan._built(tracks, "track", existing or [], city_plan._usable_terrain(self.snapshot))
            self._standing = (None if others is None else set(facilities), None if existing is None else {tracks[i].op_id for i in laid})
        return self._standing

    def unbuilt(self, items: Any, *, tracks: bool = False) -> set[str]:
        """这些设施（或轨道段）里到现在还没建成的：本次以来的工单按当时的实际结果，更早的看快照。"""
        items = set(items)
        if not items:
            return set()
        if tracks:
            phases = {op: self.rails()[1][op] for op in items}
        else:
            phases = {f["id"]: f["phase"] for f in [*self.plan.get("facilities", []), *self.plan.get("building_upgrades", [])]
                      if f["id"] in items}  # 按登记推迟的还有扩建（加建件）
        seen = self.standing()[tracks]
        earlier = {key.split(":", 1)[1] for key in self.state.get("built", [])}
        built: set[str] = set()
        for no in set(phases.values()):
            path = self.order_path(no)
            order = load_json(str(path)) if path.is_file() else {"steps": [], "revision": 0}
            steps = {s["op_id"]: s for s in order["steps"] if s["op_id"] in items}
            recent = order["revision"] >= self.state.get("since", 0)  # 更早的可能来自读档前的时间线，以快照为准
            for item in (item for item, at in phases.items() if at == no):
                step = steps.get(item, {"state": None, "result": {}})
                if step["state"] == "ok" and (recent or seen is None):
                    built.add(item)
                elif not (recent and "blocked" in step["result"]) and (item in earlier or item in (seen or ())):
                    built.add(item)
        return items - built

    def rails(self) -> tuple[dict[str, str], dict[str, int], dict[str, set[str]], dict[str, set[str]]]:
        """(轨道车站和车辆段, 到本次最后一期为止的轨道段 → 期, 相接的轨道段, 端点接着的车站和车辆段)。"""
        if self._rails is None:
            pieces, _, _, sites = pe._layout(self.plan)
            tracks = [p for p in pieces if p.net == "track" and p.phase <= self.phases[-1]]
            self._rails = (plan_clearance.rail_sites(self.plan), {p.op_id: p.phase for p in tracks},
                           *plan_clearance.track_ends(self.plan, tracks, sites))
        return self._rails

    def rail_runs(self, start: str | None = None) -> list[tuple[set[str], set[str]]]:
        """还没铺的轨道按首尾相接分成段，到车站为止：[(段里的步骤, 两头接的车站和车辆段)]。给了 start 只要它所在的那一段。"""
        _, phases, joined, touching = self.rails()
        left, runs = self.unbuilt(phases, tracks=True), []
        for first in sorted(left) if start is None else [start]:
            if any(first in run for run, _ in runs):
                continue
            run, queue = {first}, [first]
            while queue:
                more = joined[queue.pop()] & left - run
                run |= more
                queue += more
            runs.append((run, set().union(*(touching[op] for op in run))))
        return runs

    def named(self, sites: set[str]) -> str:
        """缺的车站和车辆段；不在本次分期里的写明第几期。"""
        phases = {f["id"]: f["phase"] for f in self.plan.get("facilities", [])}
        return "、".join(f"{s}{'' if phases[s] in self.phases else f'（第 {phases[s]} 期，不在本次）'}" for s in sorted(sites))

    def excluded(self, step: dict[str, Any]) -> str | None:
        """这次不做、交给人的步骤。"""
        if why := self.review.get(step["source"]):
            return f"车站、码头、机场、货运站、大学或大医院，{why}。登记“不适用”后用同一条命令接着做；要做 TIA 的取得回执后用 plan_executor.py 单独建"
        if move := self.waits_move(step):
            return f"压着 {move} 要搬的旧址，等它搬完、旧的拆掉再做；没搬成的先处理，再用同一条命令接着做"
        if (_kind(step) == "net" and step["work"] == "track" and step["op_id"] in self.rails()[1]  # 旧工单里现方案已没有的不归这条管
                and self.unbuilt([step["op_id"]], tracks=True)):  # 铺好的不管
            if absent := self.unbuilt(self.rail_runs(step["op_id"])[0][1]):
                return f"这一段轨道先不铺，在等 {self.named(absent)} 建成；建成后用同一条命令接着铺"
        if _kind(step) == "zone" and step["tia"]:
            return "高密分区缺 TIA 回执，取得后用 plan_executor.py --tia-receipt 单独划"
        if _kind(step) == "transit_line" and (
                line := next((line for line in self.plan.get("transit", []) if line["id"] == step["source"]), None)):
            refs = {*city_plan._line_stops(line), line.get("depot")}
            absent = refs & {s["source"] for order in self.built_orders() for s in order["steps"] if "blocked" in s["result"]}
            absent |= self.unbuilt(refs & {*self.review, *plan_clearance.rail_sites(self.plan)})
            if absent:
                return f"依赖的站点或车辆段没建成：{self.named(absent)}"
            if line["type"] in ("tram", "metro", "train"):  # 连着本线两座以上车站的轨道还在等别的站
                for _, ends in self.rail_runs():
                    if len(ends & refs) > 1 and (absent := self.unbuilt(ends)):
                        return f"要走的轨道还没铺，在等 {self.named(absent)} 建成"
        return None

    def waits_move(self, step: dict[str, Any]) -> str | None:
        """这一步压着哪一处还没拆的搬迁旧址。旧址拆没拆看工单，本次以前拆的看快照。"""
        if self._moves is None:
            moves = self.plan.get("relocations") and plan_rework.after_moves(self.plan, self.snapshot, pe._layout(self.plan)[0], city_plan)
            self._moves = moves or {}
        move = self._moves.get(step["op_id"]) or self._moves.get(step["source"])
        if move and any(key.endswith(f":{move}#old") for key in self.built()):
            return None
        return move

    def wanted(self, base: Callable[[dict[str, Any]], bool]) -> Callable[[dict[str, Any]], bool]:
        def judge(step: dict[str, Any]) -> bool:
            if not base(step):
                return False
            if why := self.excluded(step):
                self.state.setdefault("postponed", {})[step["op_id"]] = why
                return False
            self.state.get("postponed", {}).pop(step["op_id"], None)
            return True
        return judge

    def baseline(self, token: str, order: dict[str, Any]) -> str:
        """存回滚基准档；第一份固定住，整场结束才解除，免得五个槽轮换盖掉开工前的档。"""
        saver = rollback_slots.Rollback(token, transport=self.transport)
        done = saver.save()
        if done["exit_code"] == 3:
            done = saver.wait()
        if not done["ok"] or "slot" not in done:
            reason = {key: done.get(key) for key in ("code", "reason", "pending")}
            if done.get("pending"):
                reason = {"next": "看游戏里有没有这个存档，经市长批准后运行 rollback_slots.py resolve --approved-by 市长 "
                                  "--evidence \"看到的情况\"，再用同一条命令接着做", **reason}
            raise pe.Halt("BASELINE_FAILED", reason)
        if done["code"] == "SAVED" and self.pins and not self.state.get("pinned_slot") and saver.pin(done["slot"], self.campaign_id)["ok"]:
            self.state["pinned_slot"] = done["slot"]
            self.save_state()
        return done["slot"]

    def run_steps(self, order: dict[str, Any], slot: str, base: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        """对这一期跑一遍。停在划区把关时返回给调用方等，其余停工照原样抛出。"""
        result = self.unheld(partial(
            pe.run, self.order_path(order["phase"]), self.bridge.token, slot, max_ops=NO_LIMIT, max_seconds=NO_LIMIT,
            gap_fill_approval=self.gap_approval, without_preview=self.without_preview, keep_going=True, wanted=self.wanted(base), sim_params=SIM_PARAMS,
            bottlenecks_max=self.bottleneck_cap(order), settle=False,
            housing_night=night_basis(load_json(str(self.approval_path))), transport=self.transport))
        if made := result.get("interventions"):  # 下次采集时一起登记冷却期
            self.state.setdefault("interventions_from", self.frame)  # 此后时序里的同名记录算已登记
            self.state.setdefault("interventions", []).extend(made)
            self.save_state()
        if result["code"] in ("PHASE_DONE", "PHASE_PARTIAL", "ZONING_BUSY", "ZONING_HOUR"):
            self.sync()
            return result
        # 骨架期间拆改还没接回可以先往下建，结算前必须还清；关键设施没重放立刻停。
        if result["code"] == "RESTORE_PENDING" and self.state["stage"] == "skeleton" and not any(
                gap.get("kind") in ("critical", "swap") for gap in result["reason"]["missing"]):
            self.sync()
            return result
        raise pe.Halt(result["code"], result["reason"])

    def recover_half_open(self, order: dict[str, Any], slot: str) -> dict[str, Any]:
        sources = set(rework_run.half_open(order))
        if not sources:
            return order
        self.run_steps(order, slot, lambda step: step["source"] in sources and _kind(step) != "rework_closed")
        current = load_json(str(self.order_path(order["phase"])))
        if remaining := rework_run.half_open(current):
            raise pe.Halt("RESTORE_PENDING", {"missing": [{"op": op, "kind": "swap"} for op in remaining],
                                              "message": "点名恢复后仍有半途搬迁，保持暂停"})
        return current

    @staticmethod
    def unheld(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """游戏被弹窗或失焦按住时过一会儿再接着做。"""
        for _ in range(HELD_TRIES):
            result = call()
            if result["code"] != "SIM_HELD":
                break
            time.sleep(HELD_S)
        return result

    def note_popups(self, result: dict[str, Any]) -> None:
        """施工和观察时关掉的弹窗，记进连续施工的状态和回执。"""
        if closed := result.get("popups"):
            self.state.setdefault("popups", []).extend(closed)
            self.save_state()

    def note_deadlocks(self, order: dict[str, Any]) -> None:
        """重读过的死锁记进施工状态，散了的写一条进度。"""
        for entry in self.rechecks.pop("log", []):
            self.state.setdefault("deadlocks", []).append({"phase": order["phase"], **entry})
            self.save_state()
            if entry["cleared"]:
                self.progress(f"第 {order['phase']} 期：{entry['note']}，走约 10 游戏分钟后散了，接着做")

    def watch(self, order: dict[str, Any], hours: float) -> None:
        """推进 hours 游戏小时，每小时读一次停手线。"""
        before = self.frame
        out = self.home / f"p{order['phase']}-watch.json"
        result = self.unheld(partial(pe.observe, self.order_path(order["phase"]), self.bridge.token, out, hours=hours,
                                     max_seconds=NO_LIMIT, sim_params=SIM_PARAMS, settle=False, transport=self.transport))
        if result["code"] != "OBSERVE_DONE":
            raise pe.Halt(result["code"], result["reason"])
        self.sync()
        self.observed_frame = self.frame if self.frame > before and (result.get("last") or {}).get("frame") == self.frame else None

    # ------------------------------------------------------------ 采集体检

    def table(self, revision: int) -> Path:
        return self.plan_path.parent / f"{self.proposal}-manual-check-rev{revision}.json"

    def refresh(self, revision: int, interventions: list[dict[str, Any]] | None = None,
                ) -> tuple[dict[str, Any], dict[str, Any]]:
        """采集、登记时序、跑 full 体检并写摘要。须持锁、游戏停着。"""
        snapshot = self.take(revision)
        self.keep(snapshot, interventions)
        table = self.table(revision)
        return snapshot, self.audit(snapshot, revision, load_json(str(table)) if run_audit._manual_file_filled(table) else None)

    def take(self, revision: int, *, run_id: str | None = None) -> dict[str, Any]:
        """采一份全城快照，还不落盘。"""
        fetch = partial(capture_snapshot.guarded_fetch, role=bridge_guard.WRITER_ROLE, lock_token=self.bridge.token)
        try:
            snapshot, receipt = capture_snapshot.capture(save_id=self.state["save_id"], run_id=self.run_id() if run_id is None else run_id,
                                                         revision=str(revision), fetch=fetch)
        except (capture_snapshot.BridgeUnavailable, ValueError) as exc:
            raise pe.Halt("CAPTURE_INCOMPLETE", str(exc)) from exc
        if not receipt["ok"]:
            raise pe.Halt("CAPTURE_INCOMPLETE", receipt["problems"])
        return snapshot

    def keep(self, snapshot: dict[str, Any], interventions: list[dict[str, Any]] | None = None) -> None:
        """快照落盘并登记时序。"""
        try:
            capture_snapshot.write_snapshot(snapshot, self.raw)
            record_metrics.record(snapshot, interventions=interventions)
        except (capture_snapshot.BridgeUnavailable, ValueError) as exc:
            raise pe.Halt("CAPTURE_INCOMPLETE", str(exc)) from exc
        if interventions:  # 已写进时序，后面体检出错也不能再登一遍
            self.registered()

    def audit(self, snapshot: dict[str, Any], revision: int, table: Any) -> dict[str, Any]:
        """跑 full 体检并写摘要，不碰游戏。table 是核对表，或在体检里现填的函数（run_audit 的 manual_check_file）。"""
        summary = run_audit.run(data=snapshot, suite="full", save_id=self.state["save_id"], synthetic=False,
                                revision=str(revision), input_label=str(self.raw), out_dir=self.raw.parent,
                                approval=self.approval_path, manual_check_file=table)
        dump_json(summary, str(work_order_lock.DEFAULT_AUDIT_SUMMARY))
        land = summary.get("zoning_land") or {}  # 地放得太少时，进度和回执带上体检的这句话
        self.state["zoning_land"] = f"{land['message']}。{land['advice']}" if land.get("message") else None
        return summary

    def recapture(self, revision: int, *, settle: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        """重采重检。开始前记下版本，做到一半断了，下次照此重做。须持锁、游戏停着。"""
        city = self.bridge.read("/state").get("cityName")
        if self.state.get("city_name") not in (None, city):
            raise pe.Halt("CITY_MISMATCH", f"本次施工的城市是 {self.state['city_name']}，游戏里是 {city}")
        self.state["refreshing"] = {"revision": revision, "settle": settle}
        self.save_state()
        name = f"连续施工第 {self.phases[0]}–{self.phases[-1]} 期"
        events = [{"type": kind, "name": name} for kind in self.built_categories()] if settle else []
        events += self.unregistered()
        done = self.refresh(revision, events or None)
        self.checks.clear()  # 换了快照，旧的校验结果用不上了
        del self.state["refreshing"]
        self.registered()
        return done

    def unregistered(self) -> list[dict[str, str]]:
        """还没写进时序的干预；停工后照回执手工登记过的不再登。"""
        made = [record_metrics._intervention(text) for text in self.state.get("interventions", [])]
        if not made:
            return []
        since = self.state.get("interventions_from", self.frame)
        path = record_metrics.DEMO if self.state["synthetic"] else record_metrics.LIVE
        logged = {(event.get("type"), event.get("name")) for row in record_metrics._read_rows(path)
                  if (row.get("save_id"), row.get("synthetic")) == (self.state["save_id"], self.state["synthetic"])
                  for event in row.get("interventions") or [] if (event.get("frame") or 0) >= since}
        return [event for event in made if (event["type"], event["name"]) not in logged]

    def registered(self) -> None:
        for key in ("interventions", "interventions_from"):
            self.state.pop(key, None)
        self.save_state()

    def register_command(self, made: list[str]) -> str:
        """停工后不接着做时，照这条命令登记。快照另存，不动施工要用的那份。"""
        out = "logs/snapshot/raw_register.json"
        events = " ".join(f'--intervention "{text}"' for text in made)
        command = (f'python scripts/capture_snapshot.py --save-id "{self.state["save_id"]}" --run-id {self.run_id()} '
                   f'--revision {self.state.get("revision")} --out {out} && '
                   f'python scripts/record_metrics.py --input {out} {events}')
        (self.home / "register.txt").write_text(command + "\n", encoding="utf-8")
        return command

    def built_categories(self) -> list[str]:
        """真建成了哪几类：冷却期按它拦回滚，一条路都没建就不能登记道路。"""
        built = self.built()
        kinds = {_kind(s) for order in self.built_orders() for s in order["steps"] if f"{order['phase']}:{s['op_id']}" in built}
        return [name for name, has in (("road_grade", kinds & {"net", "interchange"}), ("facility", kinds & {"building"})) if has]

    def settled(self, revision: int, summary: dict[str, Any]) -> None:
        """结算换版完成，进入划区。"""
        self.state.update(stage="zoning", revision=revision)
        self.save_state()
        self.check_blind(revision, summary)

    def check_blind(self, revision: int, summary: dict[str, Any]) -> None:
        if not summary.get("unobservable_blocking"):
            return
        table = self.table(revision)
        if not run_audit._manual_file_filled(table):
            dump_json(run_audit.manual_check_template(summary), str(table))
        raise pe.Halt("NEEDS_MANUAL_CHECK", f"本版体检还有盲区没核对。填好 {table} 后用同一条命令接着做")

    # ------------------------------------------------------------ 第一段：骨架和结算

    def skeleton(self, snapshot: dict[str, Any], revision: int) -> None:
        for phase in self.phases:
            order = self.compile(phase, snapshot, revision)
            judge = self.wanted(_skeleton)
            if not any(s["state"] != "ok" and "blocked" not in s["result"] and judge(s) for s in order["steps"]) \
                    and not rework_run.half_open(order):
                continue
            self.progress(f"第 {phase} 期：建道路和设施")
            with self.locked(order) as token:
                self.still()
                slot = self.baseline(token, order)
                self.run_steps(self.recover_half_open(order, slot), slot, _skeleton)
            self.check_skips()
        self.settle(revision)

    def check_skips(self) -> None:
        """骨架跳过太多多半是同一个原因（没买地块、桥回退），再往下建没有意义。"""
        tried = [s for order in self.built_orders() for s in order["steps"]  # 扣着等市长的不算试过
                 if _skeleton(s) and (s["state"] == "ok" or "blocked" in s["result"] and s["result"]["blocked"]["code"] != pe.MAYOR_HOLD)]
        codes = Counter(s["result"]["blocked"]["code"] for s in tried if "blocked" in s["result"])
        skipped = sum(codes.values())
        if skipped >= SKIP_HALT_MIN and skipped > SKIP_HALT_SHARE * len(tried):
            raise pe.Halt("TOO_MANY_SKIPPED", f"道路和设施试了 {len(tried)} 步，跳过 {skipped} 步（{dict(codes)}），保持暂停。"
                                              "先查共同原因（见 failures.json），排除后用同一条命令接着做")

    def settle(self, revision: int) -> None:
        """全部建完再查一遍：拆改还清、快速路成组、接合、设施能不能用。"""
        orders = self.built_orders()
        self.progress("结算：核对拆改和接合，推进两游戏小时")
        with self.locked(orders[-1]):
            self.still()
            for order in orders:
                pe._require_restored(pe._Site(self.bridge, order), order)
                pe._save(self.order_path(order["phase"]), order)
            self.check_group(orders)
            self.verify(orders)
            self.watch(orders[-1], SETTLE_H)
            self.check_facilities(orders)  # 水电污出力要走过模拟才看得出
        with self.campaign_lock(revision + 1):
            self.still()
            _, summary = self.recapture(revision + 1, settle=True)
        self.settled(revision + 1, summary)

    def check_group(self, orders: list[dict[str, Any]]) -> None:
        """快速路、匝道和立交只建了一部分时不推进。"""
        links = {link["id"]: link for link in self.plan.get("links", [])}
        group = []
        for order in orders:
            fast = [s for s in order["steps"] if pe._in_group(s, links)]
            if not all((s["result"].get("blocked") or {}).get("code") == pe.MAYOR_HOLD for s in fast):  # 整组扣着等市长的期不算
                group += [s for s in fast if not self.excluded(s)]
        done = sum(s["state"] == "ok" for s in group)
        if done < len(group) and any(map(pe._was_sent, group)):
            raise pe.Halt("GROUP_INCOMPLETE", f"快速路、匝道和立交这一组只建了 {done}/{len(group)}，没有推进，保持暂停；"
                                              "失败清单见 failures.json")
        steps = [s for order in orders for s in order["steps"]]
        if half := pe._half_roadworks(steps, self.plan, {s["op_id"] for s in steps if self.excluded(s)}):
            raise pe.Halt("GROUP_INCOMPLETE", f"{half}，没有推进，保持暂停；失败清单见 failures.json")

    def verify(self, orders: list[dict[str, Any]]) -> None:
        findings: dict[str, str] = {}
        islands: list[str] = []
        seen_all: list[dict[str, Any]] = []

        def part(step: dict[str, Any]) -> bool:
            return _kind(step) not in (*ZONING, *pe.CHANGE_KINDS) and not step.get("late")

        for order in orders:
            seen = pe.verify(order, role=bridge_guard.WRITER_ROLE, lock_token=self.bridge.token, transport=self.transport, include=part)
            seen_all.append(seen)
            islands += seen["islands"]
            findings.update({op: "这段路没有接到本期以外的路网" for op in seen["islands"]})
            findings.update({op: f"端点没接上 {ends}" for op, ends in seen["unjoined"].items()})
            findings.update({spot["op"]: f"该相接处没有路口：{spot['at']}" for spot in seen["unmet"]})
            findings.update({spot["op"]: f"上下分层处接成了路口：{spot['at']}" for spot in seen["crossed"]})
            findings.update({op: "记为建成，现场却没有" for op in seen["recorded_ok_but_missing"]})
        self.state.update(findings=findings, islands=islands,
                          unchecked={op: "周边路段太多，接合没核对成" for order in seen_all for op in order["unchecked"]})
        self.save_state()

    def check_facilities(self, orders: list[dict[str, Any]]) -> None:
        unusable: dict[str, str] = {}
        unjudged: dict[str, str] = {}
        for order in orders:
            built = {s["op_id"] for s in order["steps"] if s["state"] == "ok"}
            seen = pe._functions(pe._Site(self.bridge, order), order, built)
            unusable.update({item["op_id"]: f"设施不能用：{'、'.join(item['reasons'])}" for item in seen["not_working"]})
            unjudged.update({item["op_id"]: f"设施能不能用没核成：{item['reason']}" for item in seen["function_unjudged"]})
        self.state.update(unusable=unusable, unjudged=unjudged)
        self.save_state()

    # ------------------------------------------------------------ 第二段：划区

    def island_lines(self) -> list[list[city_plan.Point]]:
        return [pe._polyline_of(s) for order in self.built_orders() for s in order["steps"]
                if s["op_id"] in self.state.get("islands", [])]

    @staticmethod
    def near(step: dict[str, Any], lines: list[list[city_plan.Point]]) -> bool:
        x0, z0, x1, z1 = step["expect"]["rect"]
        return any(x0 - ISLAND_MARGIN_M <= x <= x1 + ISLAND_MARGIN_M and z0 - ISLAND_MARGIN_M <= z <= z1 + ISLAND_MARGIN_M
                   for line in lines for (x, z), _ in city_plan._samples(line, 8.0))

    def jobs_running(self) -> bool:
        """商业、工业或办公区里已经有建筑。"""
        data = self.bridge.read("/city/zoning/cells")
        return any(zone >= 0 and occupied and re.search("commercial|industrial|office", str(data["zones"][zone]), re.I)
                   for _, _, zone, occupied in data["cells"])

    def jobless(self) -> bool:
        """失业率超线已持续半个游戏日。首批岗位区投产前不看这条线（05 册 §3.6）。"""
        rate = self.bridge.read("/city/labor").get("unemploymentRate")
        if not isinstance(rate, (int, float)) or rate <= self.jobless_percent() or not self.jobs_running():
            self.state.pop("jobless_since", None)
            return False
        return self.frame - self.state.setdefault("jobless_since", self.frame) >= JOBLESS_H * FPH

    def jobless_percent(self) -> float:
        return self.rules.get("unemployment_max", JOBLESS_PERCENT)

    def without_jobless_homes(self, phase: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self.jobless():
            return batch
        for step in filter(_is_housing, batch):
            self.state.setdefault("postponed", {})[step["op_id"]] = f"失业率超过 {self.jobless_percent():g}%，暂不放住宅"
            self.state.setdefault("held", {})[str(phase)] = None  # 这一期还欠住宅
        return [s for s in batch if not _is_housing(s)]

    def release(self) -> dict[str, Any]:
        """放量口径每次现读批准文件，续办时改了值下一批起生效。"""
        self.rules = release_rules(load_json(str(self.approval_path)).get("zoning_release"))
        return self.rules

    def bottleneck_cap(self, order: dict[str, Any]) -> int:
        """放地时容许几处瓶颈：批准文件的 bottlenecks_max，且总低于本期停手线的处数，免得放完就停手。"""
        stop = pe._stop_lines(self.plan, order["phase"], pe._written_lines(order))["bottlenecks_min"]
        return max(0, min(self.rules.get("bottlenecks_max", 0), stop - 1))

    def wait_release(self, order: dict[str, Any], batch: list[dict[str, Any]]) -> None:
        """等到可以放这一批，不够就每次推进 1 游戏小时。条件见 ReleaseGate。"""
        rules = self.release()
        homes, base_cap = any(map(_is_housing, batch)), self.bottleneck_cap(order)
        gate = ReleaseGate(self.frame, self.state.get("released_at"))
        while True:
            seen = pe._city_readings(self.bridge)
            self.jobless()
            tolerance = jam_tolerance.of_order(order)  # 每次现读，市长收回下一次读数就不算
            if gate.feed(seen, self.frame, rules, homes, base_cap,
                         tolerance and jam_tolerance.cap(tolerance, seen["population_with_move_in"])):
                return
            if self.frame - gate.due(rules) >= RELEASE_WAIT_H * FPH:
                raise pe.Halt("RELEASE_WAIT", {"waited_hours": RELEASE_WAIT_H, "not_met": gate.refused, "lines": gate.lines, "last": {
                    k: seen[k] for k in ("game_time", "bottlenecks", "driving_vehicles", "stopped_vehicles", "slow_queues")},
                    "message": "放量条件等到上限仍不满足。先治堵，或请市长改口径后写进批准文件的 zoning_release"})
            self.progress(f"第 {order['phase']} 期：等放量条件（游戏时间 {seen['game_time']}）")
            self.watch(order, 1.0)

    # ------------------------------------------------------------ 小学学位

    def school_room(self, batch: set[str] = frozenset(), level: str = "elementary") -> tuple[float, float] | None:
        """(小学还能收几个学生, 每个居民带几个适龄小学生)；读不到返回 None。刚放、还没住满的住宅先扣掉。level 是哪一级学校。"""
        try:
            status, body = self.bridge.call("GET", "/city/facts", {"sections": "education"})
        except bridge_guard.BridgeTransportError:
            return None
        facts = city_facts.sections({city_facts.BLOCK: body}) if status == 200 else {}
        row = next((r for r in (facts.get("education") or {}).get("levels") or [] if r.get("level") == level), {})
        population = self.bridge.read("/city/overview").get("population")
        if not all(map(city_facts._num, (row.get("eligible"), row.get("capacity"), population))) or population <= 0 \
                or row["eligible"] <= 0:  # 还没有适龄小学生，推不出每个居民带几个
            return None
        coming = sum(count for op, (frame, count) in self.state.get("school_pending", {}).items()
                     if op not in batch and self.frame - frame < SCHOOL_FILL_H * FPH)
        return row["capacity"] - row["eligible"] - coming, row["eligible"] / population

    def students(self, step: dict[str, Any], ratio: float) -> float | None:
        """一块住宅首日大约带来几个小学生：方案同一套户密度和户均人数的上界。没有实测密度的返回 None。"""
        zone = next((z for z in self.plan.get("zones", []) if z["id"] == step["source"]), None)
        if zone is None:
            return None
        guess = city_plan._estimate([(zone, _area_ha(step))], 0)
        return None if guess["unestimated_zone_ha"] else guess["population"][1] * ratio

    def within_school_seats(self, phase: int, batch: list[dict[str, Any]],
                            ) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """只在新节奏下按小学余量收住宅，装不下的块和失业率一样顺延。返回 (本批, 各住宅步骤估的学生数)。"""
        homes = list(filter(_is_housing, batch))
        if not homes or not _paced(self.rules):
            return batch, {}
        seen = self.school_room({s["op_id"] for s in homes})
        counts = {s["op_id"]: self.students(s, seen[1]) for s in homes} if seen else {}
        if not seen or None in counts.values():
            self.state["school_unchecked"] = self.state.get("school_unchecked", 0) + 1
            self.progress(f"第 {phase} 期：{'有住宅没有实测密度' if seen else '小学学位读不到'}，这部分按原节奏放（学位没核）")
        if not seen:
            return batch, {}
        taken: dict[str, float] = {}
        held = []
        for op, count in counts.items():
            if count is None:
                continue
            if sum(taken.values()) + count <= seen[0]:
                taken[op] = count
            else:
                held.append(op)
        for op in held:
            self.state.setdefault("postponed", {})[op] = "小学学位余量不够，暂不放住宅"
            self.state.setdefault("held", {})[str(phase)] = None
        if held:
            self.progress(f"第 {phase} 期：小学学位余量约 {max(0, seen[0]):.0f}，{len(held)} 块住宅顺延")
        return [s for s in batch if s["op_id"] not in held], taken

    def seats_short(self, phase: int) -> bool:
        """这一期欠着的住宅连最小的一块也装不下。"""
        if not _paced(self.rules) or not (seen := self.school_room()):
            return False
        islands = self.island_lines()
        counts = [self.students(s, seen[1]) for s in load_json(str(self.order_path(phase)))["steps"]
                  if _kind(s) == "zone" and _is_housing(s) and s["state"] != "ok" and "blocked" not in s["result"]
                  and not self.excluded(s) and not self.near(s, islands)]
        return bool(counts) and None not in counts and min(counts) > seen[0]

    def settle_growth(self, phase: int) -> None:
        """回到推进过的期：起点换成“现在的人口减去本期已带来的人”（pe.settle_growth），到放第一批时再定，等待的时间不算本期的。"""
        order = load_json(str(self.order_path(phase)))
        if "growth_base" in order or "growth_own" in order:
            pe.settle_growth(self.bridge, order, counting=False)
            pe._save(self.order_path(phase), order)

    def mark_growth_base(self, phase: int) -> None:
        """本期人口上限从放第一批之前算起；等放量条件时走掉的时间不算进去。工单丢了重编的，已长出的住宅仍算本期的。"""
        current = load_json(str(self.order_path(phase)))
        if "growth_base" not in current:
            pe.settle_growth(self.bridge, current, counting=False)
            if "growth_base" not in current:
                pe._phase_growth_base(current, pe._city_readings(self.bridge), own=current.get("growth_own"))
            pe._save(self.order_path(phase), current)

    @staticmethod
    def healthy(summary: dict[str, Any]) -> bool:
        return summary.get("build_allowed") is True and summary.get("build_scope") == "NORMAL"

    def wait_healthy(self, order: dict[str, Any], revision: int, summary: dict[str, Any]) -> None:
        """体检不放行时每推进 1 游戏小时重采一次。须持本期工单锁。"""
        waited = 0.0
        while not self.healthy(jam_tolerance.narrow(summary, order)):
            if waited >= AUDIT_WAIT_H:
                raise pe.Halt("AUDIT_BLOCKED", {"waited_hours": waited,
                                                "blockers": jam_tolerance.narrow(summary, order).get("build_blockers"),
                                                "build_scope": summary.get("build_scope")})
            self.progress(f"第 {order['phase']} 期：体检没放行，推进 1 小时后重采")
            self.watch(order, 1.0)
            waited += 1.0
            _, summary = self.recapture(revision)
            self.check_blind(revision, summary)

    def zone(self, order: dict[str, Any], slot: str, revision: int) -> None:
        def open_zone(step: dict[str, Any]) -> bool:
            if _kind(step) not in ZONING or step["state"] == "ok" or "blocked" in step["result"]:
                return False
            if why := self.excluded(step) or ("旁边的路没有接到路网" if self.near(step, islands) else None):
                self.state.setdefault("postponed", {})[step["op_id"]] = why
                return False
            return True

        islands = self.island_lines()
        steps = [s for s in order["steps"] if open_zone(s)]
        if not steps:
            return
        lots: dict[str, list[dict[str, Any]]] = {}  # 开采区的放置和重画两步一起放
        for step in steps:
            if _kind(step) != "zone":
                lots.setdefault(step["source"], []).append(step)
        rules = self.release()
        zones = zone_batches([s for s in steps if _kind(s) == "zone"], rules.get("batch_ha"), rules.get("housing_ha"))
        for batch in [*zones, *lots.values()]:
            for _ in range(3):
                batch = self.without_jobless_homes(order["phase"], batch)
                if not batch:
                    break
                self.wait_release(order, batch)
                batch = self.without_jobless_homes(order["phase"], batch)
                if not batch:
                    break
                # 上一批和等待期间水电污、体检可能变了，放地前重采重检。
                _, summary = self.recapture(revision)
                self.check_blind(revision, summary)
                if jam_tolerance.awaits_reading(summary):  # 等到晚上才放地，上一次读数已过期；就地补一份，不回去再等一晚
                    self.progress(f"第 {order['phase']} 期：体检只差一份可比读数，推进 1 小时后重采")
                    self.watch(order, 1.0)
                    _, summary = self.recapture(revision)
                    self.check_blind(revision, summary)
                if not self.healthy(jam_tolerance.narrow(summary, order)):
                    self.wait_healthy(order, revision, summary)
                    continue
                batch, students = self.within_school_seats(order["phase"], batch)
                if not batch:
                    break
                self.mark_growth_base(order["phase"])
                ops = {s["op_id"] for s in batch}
                what = f"开采区 {batch[0]['source']}" if _kind(batch[0]) != "zone" else f"划区 {len(batch)} 块"
                self.progress(f"第 {order['phase']} 期：{what}")
                # 发出前就记，发到一半停下也不会把这批学位再用一次。
                if students:
                    self.state.setdefault("school_pending", {}).update({op: [self.frame, n] for op, n in students.items()})
                previous, self.state["released_at"] = self.state.get("released_at"), self.frame
                self.save_state()
                if self.run_steps(order, slot, lambda s: s["op_id"] in ops)["code"] in ("PHASE_DONE", "PHASE_PARTIAL"):
                    self.state["released_at"] = self.frame
                    self.save_state()
                    self.watch(order, AFTER_BATCH_H)
                    if land := self.state.get("zoning_land"):
                        self.progress(f"第 {order['phase']} 期：这批放完。放地前体检：{land}")
                    break
                # 被划区把关退回、一块都没发出：间隔仍从更早那批算。
                if not any(s["op_id"] in ops and pe._was_sent(s)
                           for s in load_json(str(self.order_path(order["phase"])))["steps"]):
                    if previous is None:
                        del self.state["released_at"]
                    else:
                        self.state["released_at"] = previous
                    self.save_state()
            else:
                raise pe.Halt("RELEASE_WAIT", "放量条件反复在发出前失效，没有划区")

    def phase_zoning(self, phase: int, revision: int) -> None:
        with self.campaign_lock(revision):
            self.still()
            snapshot, summary = self.recapture(revision)
        self.check_blind(revision, summary)
        order = self.compile(phase, snapshot, revision)
        left = list(filter(self.wanted(lambda s: s["state"] != "ok"), order["steps"]))
        restoring = bool(rework_run.half_open(order))
        if not left and not restoring:
            return
        with self.locked(order) as token:
            if restoring:  # 上次停在旧的已拆、新的没建成：体检和推进之前先建完
                order = self.recover_half_open(order, self.baseline(token, order))
                left = list(filter(self.wanted(lambda s: s["state"] != "ok"), order["steps"]))
                if not left:
                    return
            if any(_kind(s) in (*ZONING, "sim", "checkpoint") for s in left):
                self.wait_healthy(order, revision, summary)
            slot = self.baseline(token, order)
            # 检查点要在本版没有施工时过，所以放在补建之前。
            if any(_kind(s) == "checkpoint" for s in left):
                self.run_steps(order, slot, lambda s: _kind(s) == "checkpoint")
            before = self.built()
            self.run_steps(order, slot, _skeleton)
            added = self.built() - before
            if added:  # 补建上的同样要成组
                self.check_group(self.built_orders())
            if added or self.state.get("islands"):  # 补建上了就不再算孤立
                self.verify(self.built_orders())
            self.zone(load_json(str(self.order_path(phase))), slot, revision)
            self.run_steps(order, slot, lambda s: _kind(s) not in ZONING)  # 本期的推进步骤；划区和开采区只走上面的分批
            if added:
                self.check_facilities(self.built_orders())

    def rebase(self, phase: int, grown: int | None) -> None:
        """回头补住宅时，本期人口上限只接着本期自己长过的算，别的分期带来的人不算进来。

        上一遍看着长过的已并进 growth_own（见 walk）；估不出的期没有这个数，才用 grown。
        """
        population = pe._city_readings(self.bridge)["population_with_move_in"]
        if grown is None or type(population) is not int:
            return
        order = load_json(str(self.order_path(phase)))
        own = order.get("growth_own")
        if own and "unknown" not in own:
            grown = own["people"]
        pe._keep_city_growth(order, {"population_with_move_in": population})
        order["growth_base"] = {"population": population - grown, "rebased": True}
        pe._save(self.order_path(phase), order)

    def walk(self, phase: int, revision: int) -> None:
        """走一期。失业率或学位挡下住宅的期不记完成。"""
        held = self.state.setdefault("held", {})
        if (grown := held.pop(str(phase), None)) is not None:
            with self.campaign_lock(revision):
                self.rebase(phase, grown)
        self.phase_zoning(phase, revision)
        if str(phase) not in held:
            self.state["done"] = [*self.state.get("done", []), phase]
        else:
            order = load_json(str(self.order_path(phase)))
            base, own = order.get("growth_base", {}).get("population"), order.get("growth_own")
            with self.campaign_lock(revision):
                population = pe._city_readings(self.bridge)["population_with_move_in"]
                grown = held[str(phase)] = max(0, population - base) if type(base) is int and type(population) is int else None
                # 并进本期已带来的人，回头补住宅前按楼重估也不低于它。估不出的期起点一直没换过，差额里有别的分期的人，不并。
                if grown is not None and own and "unknown" not in own and grown > own["people"]:
                    own.update(people=grown, basis=f"上一遍看着走的时候全城增加 {grown} 人，比按楼估的多，按它算")
                    pe._save(self.order_path(phase), order)
        self.save_state()

    def lay_waiting(self, revision: int) -> None:
        """前面的期等后面的期建车站而推迟的轨道和线路，站已建成的回头把那一期再走一遍。"""
        for phase in self.phases:
            if any(s["state"] != "ok" and s["op_id"] in self.state.get("postponed", {}) and not self.excluded(s)
                   and (_kind(s) == "transit_line" or _kind(s) == "net" and s["work"] == "track")
                   for s in load_json(str(self.order_path(phase)))["steps"]):
                self.state["done"] = [no for no in self.state.get("done", []) if no != phase]
                self.walk(phase, revision)

    def fill_homes(self, revision: int) -> None:
        """各期岗位区都放过以后回头补住宅；失业率或学位等到上限仍不过才停。"""
        waited = 0.0
        while phases := [no for no in self.phases if str(no) in self.state.get("held", {})]:
            order = load_json(str(self.order_path(phases[0])))
            with self.locked(order):
                self.release()
                while why := "失业率" if self.jobless() else "小学学位" if self.seats_short(phases[0]) else None:
                    if waited >= RELEASE_WAIT_H:
                        stuck = ("失业率仍超线，住宅没有放；增加岗位后" if why == "失业率"
                                 else "小学学位仍不够，住宅没有放；加建或扩建小学后")
                        raise pe.Halt("RELEASE_WAIT", {"waited_hours": waited, "not_met": [why], "held_phases": phases,
                                                       "message": f"其他分区已放完，{stuck}用同一条命令接着做"})
                    self.progress(f"住宅等失业率降到 {self.jobless_percent():g}% 以下" if why == "失业率" else "住宅等小学学位够了再放")
                    self.rebase(phases[0], self.state["held"][str(phases[0])])  # 等待期间的增长不归某一期
                    self.watch(order, 1.0)
                    waited += 1.0
            for phase in phases:
                self.walk(phase, revision)

    # ------------------------------------------------------------ 主流程

    def preflight(self) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """开工核对，任一不过就停，什么都不写。返回 (当前快照, 体检摘要)。"""
        approval = load_json(str(self.approval_path)) if self.approval_path.is_file() else None
        for phase in self.phases:
            if phase not in [p["no"] for p in self.plan["phases"]]:
                raise pe.Halt("BAD_INPUT", f"方案里没有第 {phase} 期")
            if refused := city_plan.check_approval(self.plan, approval, phase):
                raise pe.Halt(*refused.split(": ", 1))
        self.rules = release_rules(approval.get("zoning_release"))
        if wrong := jam_tolerance.read(approval)[1]:
            raise pe.Halt("JAM_TOLERANCE_INVALID", "批准文件的 jam_tolerance：" + "；".join(wrong))
        if not self.raw.is_file():
            raise pe.Halt("SNAPSHOT_STALE", f"没有 {self.raw}；先采集并跑 full 体检")
        snapshot = load_json(str(self.raw))
        who = identity_of(snapshot)
        if who["synthetic"] and self.transport is None:
            raise pe.Halt("SYNTHETIC_WORK_ORDER", "演练快照不能对着真实游戏施工")
        for phase in range(1, self.phases[-1] + 1):
            path = self.order_path(phase)
            if path.is_file():
                old = load_json(str(path))
                if (old["save_id"], old["synthetic"]) != (who["save_id"], who["synthetic"]):
                    raise pe.Halt("IDENTITY_MISMATCH", f"{path} 是{'演练' if old['synthetic'] else '正式'}工单，存档 "
                                                       f"{old['save_id']}；本次快照身份不同，移走旧工单后再运行")
        saved = load_json(str(self.home / "state.json")) if (self.home / "state.json").is_file() else {}
        if saved.get("refreshing") and (saved.get("save_id"), saved.get("synthetic")) == (who["save_id"], who["synthetic"]):
            return snapshot, None  # 上次换版做到一半，摘要可能还是旧版；取锁后重采重检
        summary = pe._audit_summary(who)
        self.check_mode(summary)
        pe.check_earlier(self.plan, snapshot, self.phases[0], self.phases[-1])
        # 所选各期一起先核：等轮到那一期编工单才停，前面几期已经建了一半，整场要重来。
        self.later_errors = pe.checked_plan(self.plan, self.plan_path, snapshot, plan_review.Phases(self.phases), self.checks)["errors"]
        if self.later_errors:
            print(_later_text(self.later_errors), file=sys.stderr, flush=True)
        return snapshot, summary

    @staticmethod
    def check_mode(summary: dict[str, Any]) -> None:
        mode = summary.get("mode")
        if mode != "unlimited":
            raise pe.Halt("FINITE_MODE" if mode == "finite" else "MODE_UNCONFIRMED",
                          "连续施工只用于 unlimited。finite 要守现金纪律，不做骨架先行，用 plan_executor.py 按原流程逐期编单施工")

    def run(self) -> dict[str, Any]:
        stop = {"code": "CAMPAIGN_DONE", "reason": "所选各期已走完"}
        simulation: dict[str, Any] = {"released": False, "why": "没有停下过游戏"}
        try:
            snapshot, summary = self.preflight()
            guess = estimate(self.plan, self.phases, self.rules)
            self.total = guess["steps"]
            print("\n".join(guess["text"]), file=sys.stderr, flush=True)
            with rollback_slots._alone(self.home):
                try:
                    self.work(snapshot, summary)
                    if left := [f for f in self.failures() if f["code"] != "UNVERIFIED"]:
                        stop = {"code": "CAMPAIGN_PARTIAL", "reason": f"所选各期走过了，但有 {len(left)} 步没建成、延后或核对出问题，"
                                                                      "不算完工；清单见 failures.json"}
                except (pe.Halt, sim_hold.HoldError) as halt:
                    stop = {"code": halt.code, "reason": halt.reason}
                except (bridge_guard.BridgeGuardError, work_order_lock.LockError) as exc:
                    stop = {"code": getattr(exc, "code", "LOCK_ERROR"), "reason": str(exc)}
                except (OSError, ValueError) as exc:
                    stop = {"code": "BAD_INPUT", "reason": str(exc)}
                simulation = self.finish(stop["code"])
                if "stop_line" in simulation:
                    stop = {"code": "STOP_LINE", "reason": simulation["stop_line"]}
        except pe.Halt as halt:
            stop = {"code": halt.code, "reason": halt.reason}
        except rollback_slots.Stop as halt:
            stop = {"code": halt.code, "reason": "另一个 build_campaign.py 正在跑这个方案"}
        except (OSError, ValueError, work_order_lock.LockError) as exc:
            stop = {"code": "BAD_INPUT", "reason": str(exc)}
        later = {"later_errors": self.later_errors} if self.later_errors else {}  # 所选各期之后的，不拦这一场
        return {"ok": stop["code"] == "CAMPAIGN_DONE", **stop, "simulation": simulation, **self.summary_of(), **later}

    def outdated(self, revision: int) -> int:
        """方案改过、旧工单已在本版开工时返回它的版本号（须换版才能重编），否则 0。"""
        sha = city_plan.plan_sha256(self.plan)
        return max((o["revision"] for o in self.built_orders() if o["plan_sha256"] != sha and o["revision"] >= revision
                    and any(s["state"] != "pending" or s["attempts"] for s in o["steps"])), default=0)

    def retry_skipped(self) -> None:
        """上次跳过的这次再试，有没建项的期重新走。建成与否仍以现场回读为准。"""
        for order in self.built_orders():
            if pe.reopen(order, self.bridge):
                pe._save(self.order_path(order["phase"]), order)
        self.state["done"] = [no for no in self.state.get("done", [])
                              if all(s["state"] == "ok" for s in load_json(str(self.order_path(no)))["steps"])]

    def work(self, snapshot: dict[str, Any], summary: dict[str, Any] | None) -> None:
        state_file, sha = self.home / "state.json", city_plan.plan_sha256(self.plan)
        self.state = load_json(str(state_file)) if state_file.is_file() else {}
        self.state.pop("paused_by_us", None)  # 上次命令的状态不能决定本次是否复速
        self.reclaim_lock()
        who = identity_of(snapshot)
        key = work_order_lock.city_key(who["save_id"], who["synthetic"])
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH)) or {"cities": {}}
        floor = (ledger["cities"].get(key) or {}).get("revision_floor", 0)
        rolled = floor > self.state.get("revision", floor)
        revision = int(who["revision"])
        city = who["save_id"], who["synthetic"]
        same_run = not rolled and (self.state.get("phases"), self.state.get("save_id"), self.state.get("synthetic")) == (self.phases, *city)
        # 改了方案、停下，又改回来的，进度里的指纹对得上，工单却已经换过。
        changed = self.state.get("plan_sha256") != sha or self.state.get("stage") == "zoning" and any(
            order["plan_sha256"] != sha for order in self.built_orders())
        if same_run and changed and not self.state.get("refreshing") and self.carried_on(snapshot):
            self.state["plan_sha256"], changed = sha, False
        # 换了方案、分期或存档，或经台账回过档：从骨架重新核对一遍。
        if not same_run or changed:
            same = (self.state.get("save_id"), self.state.get("synthetic")) == city  # 别的城市、演练的固定槽不沿用
            kept = ("pinned_slot", "interventions", "interventions_from",
                    *(() if rolled else ("released_at", "school_pending")))  # 没回过档：刚放的地照样算间隔和学位
            self.state = {k: self.state[k] for k in ("lock_token", *(kept if same else ())) if k in self.state}
            self.state.update(plan_sha256=sha, phases=self.phases, save_id=who["save_id"], synthetic=who["synthetic"],
                              city_name=(snapshot.get("state") or {}).get("cityName"), since=revision, stage="skeleton")
        pending = self.state.get("refreshing")
        if self.state["stage"] != "skeleton":
            revision = max(self.state["revision"], revision)
        elif summary is not None and self.scoped(summary).get("build_allowed") is not True:
            if not jam_tolerance.awaits_reading(summary):  # 只差可比读数的，取锁后推进再判
                self.check_red_light(revision, self.scoped(summary))
        self.state["revision"] = revision
        self.cleared, self.review = consultation.tia_rulings(
            self.plan, self.plan_path, consultation.tia_due(self.plan, self.plan_path, self.phases))
        self.snapshot = snapshot

        with self.campaign_lock(revision):
            sim = self.pause_for_work(self.state)
            self.frame = sim["frameIndex"]
            last = self.state.get("last_frame")
            if last is not None and self.frame < last:
                raise pe.Halt("SAVE_ROLLED_BACK", "游戏帧号比上次停下时小，说明读回了旧档；"
                                                  f"先用 verify 核对，确认要接着建就删掉 {state_file} 再运行")
            renew = None  # 须重采重检的版本
            if pending or summary is None:
                renew = (pending or {}).get("revision", revision)
            elif self.state["stage"] == "skeleton":
                taken = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
                if type(taken) is not int or self.frame < taken:
                    raise pe.Halt("SNAPSHOT_STALE", "快照没有帧号，或游戏帧号比快照还小；核对存档后重新采集并跑 full 体检")
                if (self.frame - taken) / FPH > pe.SNAPSHOT_STALE_H:
                    renew = revision + 1
            if self.state["stage"] == "skeleton" and (newest := self.outdated(renew or revision)):
                renew = newest + 1
            if renew is not None:
                settle = bool(pending and pending["settle"])
                snapshot, summary = self.recapture(renew, settle=settle)
                self.snapshot, self._moves = snapshot, None
                revision = self.state["revision"] = renew
                self.check_mode(summary)
                if settle:
                    self.settled(revision, summary)
                elif self.state["stage"] == "skeleton":
                    if summary.get("unobservable_blocking"):  # 填好核对表后，下次运行要重检
                        self.state["refreshing"] = {"revision": revision, "settle": False}
                        self.save_state()
                        self.check_blind(revision, summary)
                    if (self.scoped(summary).get("build_allowed") is not True
                            and not jam_tolerance.awaits_reading(summary)):
                        self.check_red_light(revision, self.scoped(summary))
            if last is not None and self.frame > last and (orders := self.built_orders()):
                self.check_lines(orders[-1])  # 停工期间游戏走过
            self.sync()
            self.retry_skipped()
            self.save_state()

        if self.state["stage"] == "skeleton":
            if summary is not None and jam_tolerance.awaits_reading(summary):
                snapshot = self.take_reading(snapshot, summary, revision)
            self.skeleton(snapshot, revision)
            revision = self.state["revision"]
        for phase in self.phases:
            if phase not in self.state.get("done", []):
                self.walk(phase, revision)
        self.lay_waiting(revision)
        self.fill_homes(revision)
        if self.state.get("interventions"):  # 最后一批设置后面没有采集了，收工前补登记
            with self.campaign_lock(revision):
                self.still()
                self.recapture(revision)

    def scoped(self, summary: dict[str, Any]) -> dict[str, Any]:
        """靠市长容许条件放行的摘要，本次有没走完的期不在适用范围时按原结论看。"""
        for phase in self.phases:
            if phase in self.state.get("done", []):
                continue
            narrowed = jam_tolerance.narrow(summary, {"approval": str(self.approval_path), "phase": phase,
                                                      "proposal_id": self.proposal, "save_id": self.state["save_id"],
                                                      "synthetic": self.state["synthetic"]})
            if narrowed is not summary:
                return narrowed
        return summary

    def take_reading(self, snapshot: dict[str, Any], summary: dict[str, Any], revision: int) -> dict[str, Any]:
        """骨架开工前的红灯只差一份可比读数时，推进 1 游戏小时重采再判。

        停工隔得久，旧读数超过 6 小时用不上，原样重跑只会一直停在这里。最多两轮，仍不放行按原规矩停。
        """
        left = [no for no in self.phases if no not in self.state.get("done", [])]
        for _ in range(2):
            if not (left and jam_tolerance.awaits_reading(summary)):
                break
            order = self.compile(left[0], snapshot, revision)
            self.progress(f"第 {left[0]} 期：体检只差一份可比读数，推进 1 小时后重采")
            with self.locked(order):
                self.still()
                self.watch(order, 1.0)
            with self.campaign_lock(revision):
                self.still()
                snapshot, summary = self.recapture(revision)
                if summary.get("unobservable_blocking"):  # 停下填表的话，续办时要重新体检
                    self.state["refreshing"] = {"revision": revision, "settle": False}
                    self.save_state()
                self.check_blind(revision, summary)
        if self.scoped(summary).get("build_allowed") is not True:
            self.check_red_light(revision, self.scoped(summary))
        return snapshot

    def check_red_light(self, revision: int, summary: dict[str, Any]) -> None:
        """体检有红灯时，须有市长对本版的批准才能开工。"""
        given = self.gap_approval if isinstance(self.gap_approval, dict) else {}
        if (given.get("save_id"), given.get("revision")) != (self.state["save_id"], revision):
            raise pe.Halt("AUDIT_BLOCKED", pe._why_blocked(summary))

    def check_lines(self, order: dict[str, Any]) -> None:
        lines = pe._stop_lines(self.plan, order["phase"], pe._written_lines(order), jam_tolerance.of_order(order))
        lines["population_add_max"] = None  # 停工期间的增长不归某一期
        reading = {**pe._city_readings(self.bridge), "frame": self.frame}
        if found := pe._breaches(reading, {}, lines, order.get("bottleneck_streak", [])):
            raise pe.Halt("STOP_LINE", {"reasons": found, "last": reading})

    def hand_back(self, code: str, who: dict[str, Any], state: dict[str, Any],
                  blocked: Callable[[], str | None] | None, *, complete: bool, deadline: bool = False) -> dict[str, Any]:
        """保持原先暂停；仅将本轮短暂停交给已经核实的当前场景。"""
        sim = state["simulation"]
        if sim.get("forcedPause"):
            return {"released": False, "paused": sim["paused"], **pe._forced_note(sim)}
        if not self.hold.was_running:
            return {"released": False, **self.hold.restore()}
        if blocked is None:
            return pe._hand_back(self.hold, code, None, True)
        if sim["paused"] is False:
            return {"released": False, "paused": False, "why": "模拟已在运行，维持当前倍速"}
        if deadline:
            return {"released": False, "paused": True, "why": "保留本单指定的模拟截止时刻"}
        # 等待条件时若本轮已正式走完观察，使用正常有界交还，不冒充原帧失败回退。
        observed = self.observed_frame == sim["frameIndex"] and code in ("NEEDS_MANUAL_CHECK", "RELEASE_WAIT", "AUDIT_BLOCKED")
        bounded = complete or observed

        def safe() -> str | None:
            if self.hold.origin != "running":
                return "接单前已暂停，保留原暂停状态"
            if why := blocked():
                return why
            if bounded:
                scene = pe._paused_scene(state)
                if scene is None or scene[:3] != pe._loaded_identity(self.hold.first_state):
                    raise pe.Halt("PAUSE_SCENE_CHANGED", "收工时没有同一载入的停稳场景")
                pe._require_safe_paused_scene(self.bridge, who, scene)
            else:
                pe._require_safe_pause_handoff(self.bridge, who, self.hold, sim["frameIndex"])
            return None

        return pe._hand_back(self.hold, code, safe, True, restore_original=not bounded)

    def finish(self, code: str) -> dict[str, Any]:
        """放开或保持暂停。原来就停着的保持停着。"""
        if self.hold.since is None:
            return {"released": False, "why": "没有停下过游戏"}

        def blocked() -> str | None:
            for order in self.built_orders():
                skipped = {s["op_id"] for s in order["steps"] if self.excluded(s)}
                if why := pe._why_hold(self.bridge, order, self.plan, skipped):
                    return why
            return None

        try:
            with self.campaign_lock(self.state.get("revision") or 1):
                state = pe._game_state(self.bridge, self.state)
                now = state["simulation"]["frameIndex"]
                self.state["last_frame"] = max(now, self.state.get("last_frame", now))  # 读回旧档时保留原值
                self.save_state()
                if code == "CAMPAIGN_DONE" and self.state.get("pinned_slot"):
                    saver = rollback_slots.Rollback(self.bridge.token, transport=self.transport)
                    if saver.unpin(self.state["pinned_slot"], self.campaign_id)["ok"]:
                        del self.state["pinned_slot"]
                        self.save_state()
                return self.hand_back(code, self.state, state, blocked if code in RELEASABLE else None,
                                      complete=code in ("CAMPAIGN_DONE", "CAMPAIGN_PARTIAL"))
        except (pe.Halt, sim_hold.HoldError, bridge_guard.BridgeGuardError, work_order_lock.LockError) as exc:
            return {"released": False, "why": f"收尾时出错，请到游戏里查看是否停着：{exc}"}

    def summary_of(self) -> dict[str, Any]:
        if not self.state:
            return {}
        failures = self.failures()
        demolished = {pe._record_key(r): {k: r[k] for k in ("op", "kind", "prefab", "at")}
                      for order in self.built_orders() for r in [*order.get("restore", []), *order.get("removed", [])] if r["kind"] != "swap"}
        torn = [r for order in self.built_orders() for r in order.get("removed", []) if r["kind"] == "growable"]
        later, uncounted = pe.zoned_over((step for order in self.built_orders() for step in order["steps"]), torn)
        kinds = Counter(r["kind"] for r in demolished.values()) + Counter(growable=len(later))
        if self.home.is_dir():
            self.list_failures(failures)
            dump_json([*demolished.values(), *({**{k: r[k] for k in ("op", "kind", "prefab", "at")}, "will_clear": True} for r in later)],
                      str(self.home / "demolished.json"))
        waiting: dict[str, list[str]] = {}  # 等市长定什么 → 扣着的步骤
        for order in self.built_orders():
            for step in order["steps"]:
                if (step["result"].get("blocked") or {}).get("code") == pe.MAYOR_HOLD:
                    waiting.setdefault(step["result"]["blocked"]["reason"], []).append(step["op_id"])
        moved = [row for order in self.built_orders() for row in rework_run.summary(order)]
        opened = {k: v for order in self.built_orders() for k, v in rework_run.open_note(order).items()}
        return {"built": len(self.built()), "steps": self.total, **({"relocations": moved} if moved else {}), **opened,
                **({"mayor_hold": waiting} if waiting else {}),
                "tia_cleared": sorted(self.cleared),
                "tia_waiting": {item: why for item, why in self.review.items() if item in self.unbuilt(self.review)},
                "tia_built": {item: why for item, why in self.review.items() if item not in self.unbuilt(self.review)},
                "skipped": dict(Counter(f["code"] for f in failures if f["code"] != "UNVERIFIED")), "stage": self.state.get("stage"),
                "unverified": len({*self.state.get("unchecked", {}), *self.state.get("unjudged", {})}),
                "population_quota": {order["phase"]: note["population_quota"] for order in self.built_orders()
                                     if (note := pe.growth_note(order, self.plan))},
                "school_unchecked": self.state.get("school_unchecked", 0), "zoning_land": self.state.get("zoning_land"),
                "demolished": dict(kinds),
                **({"growables_will_clear": len(later)} if later else {}),
                **({"growables_uncounted": uncounted} if uncounted else {}),
                "demolished_list": str(self.home / "demolished.json"),
                "revision": self.state.get("revision"), "failures": str(self.home / "failures.json"),
                "pinned_slot": self.state.get("pinned_slot"),
                **({"interventions": made, "register": self.register_command(made)}
                   if (made := self.state.get("interventions")) else {})}


def _errors_text(errors: list[dict[str, Any]], most: int = 6) -> str:
    """校验错误各一短句；全文用 city_plan.py validate 看 review_first。"""
    return "；".join(f"{'全局' if e['phase'] is None else '第 %s 期' % e['phase']} {e['code']}（{'、'.join(map(str, e['ids'][:3])) or '-'}）"
                    for e in errors[:most]) + (f"；共 {len(errors)} 条" if len(errors) > most else "")


def _later_text(errors: list[dict[str, Any]]) -> str:
    ours = sorted({i for e in errors for i in e["this_phase"]})
    return (f"不在这次范围的方案错误 {len(errors)} 条，不拦这一场，交主控转对口局改：{_errors_text(errors)}"
            + (f"。其中牵到这次要建的 {'、'.join(ours[:6])}：建完就只能改另一头，先问主控要不要现在改" if ours else ""))


def _quota_text(quota: dict[int, dict[str, Any]]) -> str:
    """各期人口额度里本期已带来多少，都是估的；没带来人的不写。"""
    rows = [f"第 {no} 期{'估不出，仍按原起点算' if '估不出' in q['basis'] else ' %s/上限 %s' % (q['own'], q['cap'])}"
            for no, q in quota.items() if q["own"] or "估不出" in q["basis"]]
    return f"。续跑各期自己已带来的人（按已长出的住宅估）：{'、'.join(rows[:6])}{f' 等 {len(rows)} 期' if len(rows) > 6 else ''}" if rows else ""


def receipt(result: dict[str, Any]) -> list[str]:
    """给主控的回执，不超过 15 行。"""
    reason = result["reason"] if isinstance(result["reason"], str) else json.dumps(result["reason"], ensure_ascii=False)
    if result["code"] == "PLAN_INVALID" and isinstance(result["reason"], list):
        first = result["reason"][0]["message"] if result["reason"] else ""
        reason = f"方案有错误，先改好再施工：{_errors_text(result['reason'])}。第一条：{first[:150]}"
    sim = result["simulation"]
    mode = "（unlimited 连续施工）" if "built" in result else ""  # 走到读状态这一步才算认定过模式
    lines = [f"结果：{result['code']}{mode}", f"原因：{reason[:400]}",
             f"游戏：{'已放开' if sim.get('released') else '保持暂停'}{'，' + str(sim['why']) if sim.get('why') else ''}"]
    if "built" in result:
        lines += [f"建成：{result['built']}/{result['steps']}，阶段 {result['stage']}，revision {result['revision']}",
                  f"跳过或延后：{result['skipped'] or '无'}", f"清单：{result['failures']}"]
        if opened := result.get("relocation_open"):
            lines.append(f"旧的已拆、新的没建成：{'、'.join(opened['ids'])}。{opened['message']}")
        if moved := result.get("relocations"):
            text = "；".join(f"{m['id']} {m['text']}" + (f"（没带过去：{'、'.join(m['not_carried'])}）" if m.get("not_carried") else "") for m in moved)
            lines.append(f"搬迁：{text if len(text) <= 400 else text[:399] + '…'}")
        if waiting := result.get("mayor_hold"):
            text = "；".join(f"{why}（{'、'.join(ops[:4])}{f' 等 {len(ops)} 步' if len(ops) > 4 else ''}）" for why, ops in waiting.items())
            lines.append(f"扣着等市长：{text if len(text) <= 300 else text[:299] + '…'}。全部见 consultation.py pending")
        if ahead := result.get("tia_built"):
            text = consultation.by_reason(ahead)
            lines.append(f"登记没放行、已经建成 {len(ahead)} 座，拿不出 TIA 回执的报市长：{text if len(text) <= 300 else text[:299] + '…'}")
        if (cleared := result.get("tia_cleared")) or result.get("tia_waiting"):
            text = "；".join(filter(None, (
                f"按登记放行 {len(cleared)} 座（{'、'.join(cleared)}）" if cleared else "",
                f"还推迟 {len(result['tia_waiting'])} 座（{consultation.by_reason(result['tia_waiting'])}）" if result["tia_waiting"] else "")))
            lines.append(f"TIA 认定：{text if len(text) <= 400 else text[:399] + '…'}")
        if result.get("later_errors"):
            lines.append(_later_text(result["later_errors"]))
        if result["unverified"]:
            lines.append(f"未核实 {result['unverified']} 项（接合或设施能不能用没核成，见清单里的 UNVERIFIED）")
        if result["demolished"] or result.get("growables_uncounted"):
            kinds, later = dict(result["demolished"]), result.get("growables_will_clear", 0)
            grown = pe.grown_text(kinds.pop("growable", 0) - later, later, result.get("growables_uncounted", []))
            told = "，".join([*([grown] if grown else []), *([str(kinds)] if kinds else [])])
            lines.append(f"拆除记账：{told}，清单 {result['demolished_list']}")
        if result["pinned_slot"]:
            lines.append(f"开工前的基准档固定在 {result['pinned_slot']}")
        if made := result.get("interventions"):
            text = "；".join(made)
            if len(text) > 300:  # 截断会丢条目，超长只指向状态文件
                text = f"共 {len(made)} 条，全文见 {Path(result['failures']).with_name('state.json')} 的 interventions"
            lines.append(f"待登记干预（还没进时序。同一条命令接着做会自动登记；不接着做就现在登记，登过的不会重复登）：{text}")
            if command := result.get("register"):
                lines.append(f"登记命令（交 snapshot-analyst 运行）：{command}" if len(command) <= 600
                             else f"登记命令（交 snapshot-analyst 运行）：见 {Path(result['failures']).with_name('register.txt')}")
        if result["skipped"].get("IN_COOLDOWN"):
            lines.append("冷却期跳过的设置没有发，最终值停在上一次；同一场里跨期改同类税费只生效第一次，"
                         "满冷却期后用同一命令再运行补发")
        if result["stage"] == "zoning":
            batches = result.get("school_unchecked")
            land = result.get("zoning_land")  # 和上一句并成一行，回执有行数上限
            lines.append(f"放量时程序没查：{NOT_CHECKED}" + (f"；另有 {batches} 批的小学学位没核成" if batches else "")
                         + (f"。末次体检：{land}" if land else "") + _quota_text(result.get("population_quota") or {}))
    return lines


def parse_phases(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        out += range(int(first), int(last or first) + 1)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按已批准的总规连续施工")
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("estimate", help="只读方案，打印步骤数和预计时长")
    r = sub.add_parser("run", help="施工到完工或停工；同一条命令续办。给 --phases 是连续施工，给 --zones 是按清单放地")
    c = sub.add_parser("check", help="按清单放地：开工前把会拦的事一次列全，不改游戏")
    s = sub.add_parser("status", help="按清单放地：看做到哪、停在哪")
    for command in (e, r, c, s):
        command.add_argument("--plan", required=True)
    e.add_argument("--phases", required=True, type=parse_phases, help="连续的分期，如 28-50")
    which = r.add_mutually_exclusive_group(required=True)
    which.add_argument("--phases", type=parse_phases, help="连续的分期，如 28-50")
    which.add_argument("--zones", help="放地清单（JSON），格式见 zone_release.py")
    for command in (c, s):
        command.add_argument("--zones", required=True, help="放地清单（JSON）")
        command.add_argument("--approval", required=True)
    for command in (r, c, s):
        command.add_argument("--batch", default=None, help="只做清单里这一批")
    r.add_argument("--until", default=None, help="到这个游戏钟点就不再开新的一批，如 07:00")
    r.add_argument("--max-ha", type=float, default=None, help="这次最多放多少公顷")
    r.add_argument("--stop-on-deadlock", action="store_true", help="按清单放地时读到死锁立即保持暂停，不推进复查")
    c.add_argument("--snapshot", default=None, help="只看这份快照，不联机")
    r.add_argument("--snapshot", default=None, help="单框试放使用的同帧全城快照")
    for command in (r, c):
        command.add_argument("--pilot", metavar="局部证据", help="正式批准首批单框的局部证据，须提供 --batch 和 --snapshot；已批低密住宅首框局部体检仍须持锁核验")
        command.add_argument("--pilot-previous", metavar="前次快照", help="单框试放前一份满足其余放量条件的同载入快照")
    c.add_argument("--pilot-retest", action="store_true", help="离线核独立复测回执，用同一批准与清单，不产生下一框批准")
    c.add_argument("--pilot-template", action="store_true", help="只读打印原清单首批唯一框的专项授权登记模板")
    e.add_argument("--approval", default=None, help="按这个批准文件的 zoning_release 估时")
    e.add_argument("--snapshot", default=None, help="给出快照时，顺带核前面各期的路是不是都建了；没建完的编不了单")
    for flag in ("--interval-hours", "--batch-ha", "--housing-ha"):
        e.add_argument(flag, type=float, default=None, help="试算用，盖过批准文件里的同名键")
    r.add_argument("--approval", required=True)
    r.add_argument("--gap-fill-approval", default=None, help="体检有红灯时，市长对本轮补缺口或治堵的批准（JSON）")
    r.add_argument("--without-preview", default=None, metavar="依据", help="市长批准免预演的依据（分区政策没有预演）")
    args = parser.parse_args(argv)
    if args.command in ("run", "check"):
        pilot = bool(args.pilot)
        retest = getattr(args, "pilot_retest", False)
        if getattr(args, "pilot_template", False) and (args.batch is None or pilot):
            parser.error("--pilot-template 要指定 --batch，且不随 --pilot 使用")
        if pilot and not (args.zones and args.batch and args.snapshot and (args.pilot_previous or retest)):
            parser.error("--pilot 仅随 --zones、--batch、--snapshot 和 --pilot-previous 或 --pilot-retest 使用")
        if (not pilot and (args.pilot_previous or retest or args.command == "run" and args.snapshot)
                or retest and args.pilot_previous):
            parser.error("试放前次快照和复测参数只在相应 --pilot 路径使用")
    if getattr(args, "zones", None):
        import zone_release  # noqa: PLC0415  它反过来用本文件的 Campaign
        return zone_release.command(args)
    if args.command == "run" and (args.batch or args.until or args.max_ha is not None or args.stop_on_deadlock):
        parser.error("--batch、--until、--max-ha、--stop-on-deadlock 只和 --zones 一起用")
    try:
        if args.command == "estimate":
            rules = release_rules(load_json(args.approval).get("zoning_release") if args.approval else None)
            tried = {key: value for key in ("interval_hours", "batch_ha", "housing_ha")
                     if (value := getattr(args, key)) is not None}
            if tried:
                rules = release_rules({**rules, **tried, "basis": "命令行试算"})
            plan = city_plan.load_plan(args.plan)
            guess = estimate(plan, args.phases, rules)
            if args.snapshot:
                try:
                    pe.check_earlier(plan, load_json(args.snapshot), args.phases[0], args.phases[-1])
                except pe.Halt as halt:
                    guess = {"blocked": {"code": halt.code, "reason": halt.reason}, **guess}
            dump_json(guess)
            return 2 if "blocked" in guess else 0
        job = Campaign(args.plan, args.approval, args.phases,
                       load_json(args.gap_fill_approval) if args.gap_fill_approval else None, args.without_preview)
    except pe.Halt as halt:
        print(f"结果：{halt.code}\n原因：{halt.reason}")
        return 2
    except (OSError, ValueError) as exc:
        print(f"结果：BAD_INPUT\n原因：{exc}")
        return 2
    result = job.run()
    print("\n".join(receipt(result)))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
