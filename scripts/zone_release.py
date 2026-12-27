#!/usr/bin/env python3
"""zone_release.py — 按一张清单跨分期放分区。入口在 build_campaign.py：check|run|status 加 --zones 清单。口径见 05 册 §3.6。

清单（JSON）：{"note", "basis", "batches": [{"no", "zones": [分区编号…], "phases", "ha", "defer", "near"}]}
zones 的次序就是放地次序；phases、ha 只用来核对，以方案为准。可选 defer（区划名里的字样，如 ["Office"]，这批里排最后）、
near（[[x, z]…]，离这些点近的先放）。只许有划区的框，混进别的整张清单都不收。

各期工单 work-orders/<方案>-pN.json 仍是唯一记录，清单只决定发哪些步骤、按什么次序。一批取一次锁（wo_id 是批号，各期工单另按本批身份核对），
存一次基准档，核一次开工条件；每框结果写回它所属那期的工单，人口上限、会诊扣留、TIA、容许堵点都按所属的期核。

一轮：停下采数、读一遍全城分区格 → 放开走 1 游戏小时，同时体检、填核对表、补编过期的工单 → 停下读第二次数，过线后存基准档
→ 逐框预演、发送，整批只对一次账 → 走 2 游戏小时看停手线，这两次读数也算下一轮的。
批准文件的 batch_ha、housing_ha 比一批小时，按它拆成几轮。

文件在 logs/campaign/<方案>/zones/：looked.json（人看过的结论）、cells.json（最近一次分区格）；<清单名>/ 下是 state.json、progress.txt、
frames.json（每框眼下的状态和原因）、manual-check-rev<N>.json（这一轮填好的核对表）。主控的结论写在 plans/<方案>-verdicts.json，格式见 check_table.py。

单框试放：check --pilot-template --batch 批号给主控一份只读登记模板。授权登记在方案同目录原批准的 zoning_pilot 项，
approved_by 和 evidence 按本次明确授权记，保留原批准与放量口径。先以 check --snapshot 当前快照 --pilot 局部证据
--pilot-previous 前次合格快照核对，报告内 pilot.bindings 用于生成绑定真实工单的证据。run 同参数只接收已暂停场景，不替人复速。
发出一笔后，以至少两游戏小时以后、同一载入的独立快照与同框局部证据跑 check --pilot-retest，不附 --pilot-previous。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager, nullcontext
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple

import bridge_guard
import build_campaign as bc
import capture_snapshot
import check_table
import city_facts
import city_plan
import consultation
import deadlock_recheck
import definition_evidence as definitions
import jam_tolerance
import local_traffic_observe
import order_scope
import plan_executor as pe
import plan_rework
import rollback_slots
import sim_hold
import source_contract as sc
import work_order_lock
import zoning_pilot as zp
from _common import dump_json, identity_of, load_json, now_iso, raw_identity_values, validate_identity
from zoning_grid import Grid

FPH = pe.FRAMES_PER_HOUR
CHECK_FRAMES, CHECK_S = 50, 30.0  # 发送中每这么多框或每这么多秒读一次停手线
HOLD_MAX_S, BREATH_H = 120.0, 0.5  # 一批连续停住的上限，到时对完账放开走一会儿
AUDIT_FRESH_H = 2.1  # 体检比现场旧过这么久，放地前重采重检
PROGRESS_S = 30.0

RELEASABLE = bc.RELEASABLE | {"LIST_DONE", "LIST_PARTIAL", "UNTIL_REACHED", "MAX_HA_REACHED", "NOTHING_TO_SEND", "LAYOUT_CHANGED"}

# 停工码 → (意思, 谁来解, 下一步)。施工员只看这里，不用翻程序。{again} 换成续跑命令。
AGAIN = "处理完原样再跑：{again}"
LOCK_LOST = ("发送中途工单锁不见了或换了人，没有接着发", "施工员",
             "先跑 status 看锁：有人占着就等它放开；没人占着就原样再跑，会先对账，不会重发：{again}。又出现就把回执交主控，查是谁动了锁文件")
HELP: dict[str, tuple[str, str, str]] = {
    "LIST_DONE": ("清单里能放的都放完了", "-", "交主控验收"),
    "LIST_PARTIAL": ("清单走完了，但有框没放", "主控", "按 frames.json 里每框的原因处理，再原样跑一次：{again}"),
    "NOTHING_TO_SEND": ("这张清单眼下一框也放不了", "主控", "先跑 check 看是什么拦着，解掉后再跑：{again}"),
    "UNTIL_REACHED": ("到了 --until 的钟点，不再开新的一批", "主控", "下次要放时再跑，--until 写新的钟点，不改就是下一次到这个钟点：{again}"),
    "MAX_HA_REACHED": ("这次放满了 --max-ha", "主控", "要接着放就原样再跑：{again}"),
    "LIST_INVALID": ("清单写错了，或混进了不是划区的东西；一框都没发", "用地局改清单", AGAIN),
    "NEEDS_MANUAL_CHECK": ("有几项要人看面板，程序不能替人下结论", "主控", "照上面列的面板看，把结论写进 verdicts.json（revision 写本轮的）。" + AGAIN),
    "RELEASE_WAIT": ("等车流、钟点或学位等满了上限还是不够", "主控安排治堵，或报市长改口径", "车流降下来后原样再跑：{again}"),
    "STOP_LINE": ("碰到停手线，停在已发完的框", "主控安排处理；死锁、断水断电、倒灌谁都不能放宽",
                  "先处理原因里写的那处，读数回到线内再跑：{again}。死锁已经走 10 游戏分钟重读过，没散就要改那一处的路或灯"),
    "AUDIT_BLOCKED": ("体检有红灯，等了一天也没转好", "主控：能补的先补缺口、治堵", "跑 build_campaign.py check --zones 看是哪几条，红灯灭了再跑：{again}"),
    "BASELINE_FAILED": ("回滚用的基准档没存成，一框都没发", "施工员按原因里的 next 做", AGAIN),
    "LOCK_BUSY": ("别的施工正占着工单锁", "主控", "等那边施工完、锁放开了再跑：{again}。不许删锁文件"),
    "LOCK_LEFTOVER": ("上一条命令中途断了，锁还留着，原来的进程已经不在", "施工员", "先照原因里那条命令把它接着跑完（会自己对账、放锁），再跑：{again}。不许删锁文件"),
    "LOCK_ERROR": LOCK_LOST, "BRIDGE_LOCK_NOT_HELD": LOCK_LOST, "BRIDGE_LOCK_INVALID": LOCK_LOST, "BRIDGE_LOCK_TOKEN_MISMATCH": LOCK_LOST,
    "LOCK_MISMATCH": ("锁和工单对不上，没有发送", "开发会话", "把回执原文交主控，不要再跑"),
    "BUSY": ("另一个进程正在跑这个方案", "施工员", "先看 status，等它走完；不要同时跑两个"),
    "SAVE_ROLLED_BACK": ("游戏里读回了旧档，进度对不上", "主控", "采一份新快照并把 revision 加一、跑 full 体检，再跑：{again}"),
    "SIM_ADVANCED": ("发送时有人动过游戏的暂停", "施工员", "确认没人在手动操作后再跑：{again}"),
    "POPUP_NEEDS_MAYOR": ("有个要人选的弹窗按住了游戏，程序没有替市长选", "市长", "在游戏里处理掉那个弹窗，再跑：{again}"),
    "SIM_HELD": ("游戏被弹窗或窗口失焦按住了", "施工员", "关掉弹窗、让游戏窗口回到前台，再跑：{again}"),
    "GAME_NOT_PAUSED": ("发了暂停，游戏没停稳", "施工员", "在游戏里手动暂停后再跑：{again}"),
    "STEP_UNKNOWN": ("发出去的框没有回音，也没读清楚划上没有；保持暂停", "施工员", "游戏恢复响应后原样再跑，会先对账再决定补不补：{again}"),
    "PREVIEW_FAILED": ("预演没有正常回话", "施工员", "确认游戏没卡住后再跑一次：{again}；还是这样就交主控"),
    "BRIDGE_READ_FAILED": ("读游戏数据失败", "施工员", "确认游戏开着、城市已载入，再跑：{again}"),
    "CAPTURE_INCOMPLETE": ("快照没采全", "施工员", "确认游戏开着、没人在同时施工，再跑：{again}"),
    "LAYOUT_CHANGED": ("采数以后路或设施又变了，工单不能照旧用", "主控查是谁在改", "确认没人在改路以后再跑：{again}"),
    "CITY_MISMATCH": ("游戏里开的不是这座城市", "施工员", "读入本方案的存档后再跑：{again}"),
    "CITY_NOT_READY": ("城市没有载入完", "施工员", "等载入完再跑：{again}"),
    "SNAPSHOT_STALE": ("缺本城的快照", "主控派 snapshot-analyst", "采集并跑 full 体检后再跑：{again}"),
    "IDENTITY_MISMATCH": ("快照、批准文件和工单不是同一个存档", "主控", "换对存档或文件后再跑：{again}"),
    "APPROVAL_MISSING": ("没有批准文件", "主控报市长", AGAIN),
    "APPROVAL_STALE": ("批准之后方案又改过，指纹对不上，一框都没发", "主控重新登记批准", AGAIN),
    "PLAN_INVALID": ("方案有校验错误，工单编不出来", "对口局改方案", AGAIN),
    "ZONING_RELEASE_INVALID": ("批准文件的 zoning_release 写错了", "主控改批准文件", AGAIN),
    "JAM_TOLERANCE_INVALID": ("批准文件的 jam_tolerance 写错了", "主控改批准文件", AGAIN),
    "FINITE_MODE": ("这条命令只用于 unlimited", "主控", "finite 用 plan_executor.py 逐期放"),
    "MODE_UNCONFIRMED": ("经济模式没锁定", "市长", "确认模式后再跑：{again}"),
    "BAD_INPUT": ("文件读不出来或参数不对", "主控", "按原因改好文件后再跑：{again}"),
    "RESTORE_PENDING": ("有拆掉的路或设施还没接回去，不能放开游戏；保持暂停", "施工员", "先用原来的施工命令把它接回去，再跑：{again}"),
    "ZONING_BUSY": ("临发送时瓶颈或死锁又超线了", "主控", "等降下来再跑：{again}"),
    "ZONING_HOUR": ("临发送时进了 0–8 点，住宅不放", "主控", "等到 8 点后再跑：{again}；要夜里放须有市长原话"),
    "BASELINE_NOT_FOUND": ("存档列表里没有刚存的基准档", "施工员", "确认游戏能存档后再跑：{again}"),
    "BASELINE_STALE": ("基准档不是这次存的", "施工员", "再跑一次会重新存：{again}"),
    "BASELINE_NOT_REGISTERED": ("基准档没登记成这一批的", "施工员", "再跑一次会重新存：{again}；还不行交主控"),
    "BRIDGE_ROLLBACK_BLOCKED": ("上一次存档或读档没有结果，写操作都拦着", "施工员", "先跑 rollback_slots.py wait，再跑：{again}"),
    "BRIDGE_UNREACHABLE": ("连不上游戏", "施工员", "确认游戏和桥开着，再跑：{again}"),
    "BRIDGE_TIMEOUT": ("游戏长时间没有回话", "施工员", "确认游戏没卡住，再跑：{again}"),
    "SIM_UNKNOWN": ("让游戏走的请求没有回音", "施工员", "看游戏在不在走，停稳后再跑：{again}"),
    "SIM_FAILED": ("游戏不肯走", "施工员", "关掉弹窗后再跑：{again}"),
    "SIM_CONTROL_FAILED": ("暂停或放开的请求被拒", "施工员", "在游戏里手动暂停后再跑：{again}"),
    "AUDIT_MISMATCH": ("体检摘要无法对回本轮快照或工单", "主控", "核对存档、修订和快照指纹，需要时用本轮快照重跑 full 再检查"),
}
# 单框没放的原因 → 怎么办，写进 frames.json。
HELP.update({
    "PILOT_DEFINITION_SCOPE": ("同场原生定义基线未证实或已失效", "施工员与主控",
                               "保持暂停，核对桥版本、同帧清场和定义回执；取得新的同场原生基线后再检查，已有发送记录只独立对账"),
    "PILOT_LOCK": ("正式工单锁无法核实或与试放身份不符", "施工员与主控",
                   "用 status 核对锁持有人和本单身份；原持锁进程确认收尾后再按正式指令办理，勿删锁或重发"),
    "PILOT_HISTORY_INVALID": ("继承发送标记与旧完工原件无法对账", "施工员与主控",
                              "只读核对原完工归档、指纹和现工单回执；证据补齐后重新检查原框，保留历史"),
    "BRIDGE_PILOT_SCOPE": ("正式请求未通过单框守卫", "施工员与主控",
                           "核对预演、工单和一次性发送凭据；已有发送记录只独立对账，不重发"),
    "BRIDGE_ZONE_SCOPE": ("普通分区未通过隔离请求守卫", "施工员与主控",
                         "核对本轮已放行体检、原批框线、原生预演和原子锁；有未定记录的框只独立对账"),
    "ORDER_SCOPE_DEFINITIONS": ("原生定义基线或预演隔离未证实", "施工员",
                                 "在当前暂停现场补原生读回，保持工单原参数；已发请求先对账"),
    "PILOT_EVIDENCE": ("首框局部证据无法读取或验证", "采数员与主控", "按回执补齐本次原框、同帧快照和正式证据包，再检查"),
    "PILOT_STOP_LINES": ("四条原生停手线证据不全或已触线", "施工员与主控",
                         "保持暂停，核对实际读数并处理触线原因，四项同帧读清后再检查"),
    "ORDER_SCOPE_STOP_LINES": ("现场四条原生停手线缺可用读数", "施工员与主控",
                               "保持暂停，核实死锁、缺水、缺电和污水倒灌四项的原生同帧结果"),
    "PILOT_SPILLBACK": ("原框相关道路出现回溢或原生堵塞", "路网局与主控",
                        "按回执复核进出路及下游堵点，待局部证据符合准入要求后再检查"),
    "PILOT_SPILLBACK_UNRESOLVED": ("下游相连路段存在排队，回溢未判清", "采数员与路网局",
                                   "补同帧逐进口、队首等待原因及相连路段队列读数后再检查"),
    "PILOT_EVIDENCE_IDENTITY": ("首框证据与本次计划、工单或暂停帧对不上", "采数员与主控", "以同一正式工单和原生载入重新核对证据身份"),
    "PILOT_EVIDENCE_SCOPE": ("局部证据范围和原批框线不一致", "采数员与主控", "按原批准矩形补同帧证据，不改框线"),
    "PILOT_EVIDENCE_UNVERIFIED": ("首框证据包缺字段或格式无效", "采数员", "用原始快照和逐进口回执重新打包，再检查"),
    "PILOT_CELLS_ALREADY_USED": ("原框有已划或被占用的格", "用地局与主控", "核对目标区与占用状态，已有目标格先对账，异种或占用不强划"),
    "PILOT_TRAFFIC_UNVERIFIED": ("本框逐进口和排队证据不完整", "采数员与路网局", "补同帧逐进口和排队原始读数，再核对本框通行"),
    "PILOT_ACCESS_UNVERIFIED": ("未证实本框道路可进可出", "路网局", "在实际车道、允许转向和下游完整路网上补接入证据"),
    "PILOT_FRONTAGE_UNVERIFIED": ("原框临街和地面道路未核齐", "采数员与路网局", "补实际道路资产宽度、高度和格面临街证据"),
    "PILOT_ROADS_UNVERIFIED": ("原生路图范围或实体未核完整", "采数员", "补同帧完整道路图，核对点位、端点和实体版本"),
    "PILOT_LIVE_ROADS_UNVERIFIED": ("发送前原生局部路图缺证", "施工员与采数员", "按原框重新核实局部范围、路段与路口的回读"),
    "PILOT_LIVE_ROADS_CHANGED": ("发送前道路或信控已变", "施工员与路网局", "重新核对实际接入和下游，再取本轮同帧证据"),
    "PILOT_LIVE_EVIDENCE_UNVERIFIED": ("发送前局部道路或交通回读不完整", "施工员与采数员", "补可复核的同帧路网及交通读数再检查"),
    "ORDER_SCOPE_AUDIT": ("完整体检中的相关阻断尚未解决", "主控", "按回执核本工单关联的具体体检及盲区证据，再检查"),
    "ORDER_SCOPE_IDENTITY": ("局部证据与当前正式工单身份不符", "施工员与主控", "用同一存档、修订和已批工单重新核对证据"),
    "ORDER_SCOPE_SCENE": ("局部读回现场已变化或缺同帧证明", "施工员与采数员", "保持暂停，重新确认同载入、原生帧和编辑计数"),
    "ORDER_SCOPE_TRAFFIC": ("本框受已报交通影响或影响范围未证实", "路网局与主控", "核实际报警对象与进出路、下游是否相交，缺证先补"),
    "ORDER_SCOPE_UNVERIFIED": ("局部准入证据无法完整回读", "施工员与采数员", "按回执补正确的原始数据和同帧读回，再检查"),
    "PILOT_AUTHORITY": ("缺原框专项授权", "主控", "用只读模板核对正式批准后登记已取得的市长授权"),
    "PILOT_SCENE": ("现场帧或编单前提已变", "施工员", "保持停帧，从当前载入重新取得同帧证据"),
    "PILOT_ORDER_STALE": ("专项证据与当前期工单不符", "施工员", "按正常编单及现场证据核对流程处理"),
    "PILOT_ORDER_USED": ("框已有执行记录", "施工员", "只独立对账，不再次发送"),
    "PILOT_PRIOR": ("前次读数不适用", "采数员", "查找更早、同载入且满足其余放量门槛的合法样本"),
    "PILOT_PREVIEW": ("试放预演未确认空格变化与清理", "施工员", "核对本次原生预演，先不发送"),
    "PREVIEW_UNAVAILABLE": ("缺正常预演能力", "施工员", "核对桥版本及原生预演入口"),
    "PILOT_CELLS_UNVERIFIED": ("未证实可划格", "采数员", "同帧核对原框临街格与实际占用"),
    "PILOT_READBACK_UNVERIFIED": ("本框发出后现场或正式结果未确认", "施工员", "保持暂停，独立核对原框、原生回执和发送记录，勿重发"),
    "PILOT_REVIEW_REQUIRED": ("试放额度已占用或待确认", "主控", "核对原工单、原框和独立复测证据"),
    "PILOT_SENT_RETEST_REQUIRED": ("已完成单框回读，待独立复测", "主控", "取同载入新样本复测后再按现行门槛逐批检查"),
})

FRAME_HELP = {
    "NOTHING_GENERATED": "转用地局挪框或从清单去掉", "TIA_REQUIRED": "按 docs/tia-admission.md 取回执，再用 plan_executor.py --tia-receipt 单独划",
    pe.MAYOR_HOLD: "把 why 里等市长定的事问市长，答复补进会诊记录", "PHASE_NOT_APPROVED": "报市长批这一期，或从清单去掉",
    "POPULATION_CAP": "先放别的期，或报市长改这一期的人口上限", "JOBLESS": "多放工业商业，失业率降下来再跑",
    "POPULATION_BASE_UNVERIFIED": "查找同一存档、同一时间线的开工人口记录，交主控核实",
    "JOBLESS_UNREAD": "看就业面板有没有数，确认游戏开着、城市已载入后再跑；还读不到就交主控", "SCHOOL_FULL": "加建小学后再跑",
    "AUDIT_BLOCKED": "体检对这一期没放行，先解红灯", "PREVIEW_BLOCKED": "看 why 里的报错，转用地局改框", "NEEDS_APPROVAL": "划区会拆到东西，转主控",
    "READBACK_MISMATCH": "发了两次格子都没变，转主控；要再试须在新 revision 重编", "EARLIER_PHASE_INCOMPLETE": "先把前面分期的路建完",
    "ROAD_PHASE_INCOMPLETE": "先完成本期道路骨架并重新采集", "ROAD_READBACK_INCOMPLETE": "重新采集完整道路和地形快照",
    "RETRY_LIMIT": "桥两次都没回成功、格子也没变，看 why 转主控", "PLAN_INVALID": "对口局改方案", "WAITING": "还没轮到，再跑就会放",
}


def explain(code: str, again: str) -> tuple[str, str, str]:
    what, who, then = HELP.get(code) or (f"程序没有收录这个停工码（{code}）", "开发会话", "把回执原文交主控，先不要再跑")
    return what, who, then.replace("{again}", again)


# ------------------------------------------------------------------ 分区格

def _snapshot_cells(snapshot: dict[str, Any], revision_floor: int) -> tuple[Grid, tuple[float, float]]:
    """把同帧全城的逐格响应对到同源统计，防止区域查询、只读已划格或截断数据被当成全图。"""
    who = identity_of(snapshot)
    if (snapshot.get("source") != "cs2mcp-bridge" or snapshot.get("collector") != "capture_snapshot.py"
            or validate_identity(who, require_revision=True) or who["synthetic"] is not False
            or not re.fullmatch(r"[1-9][0-9]*", who["revision"])):
        raise ValueError("缺少本时间线的正式快照来源或存档身份")
    if int(who["revision"]) < revision_floor:
        raise ValueError(f"逐格快照 r{who['revision']} 只供历史核对；本清单已知版本为 r{revision_floor}")
    for key in ("save_id", "run_id", "revision", "synthetic"):
        for field, value in raw_identity_values(snapshot, key):
            actual = str(value).strip() if key == "revision" and type(value) in (str, int) else value
            if actual != who[key] or key == "synthetic" and type(value) is not bool:
                raise ValueError(f"快照身份矛盾：{field}")

    coverage = snapshot.get("coverage")
    if (not isinstance(coverage, dict) or coverage.get("scope") != "full" or coverage.get("complete") is not True
            or coverage.get("problems") != []):
        raise ValueError("快照未证明全城覆盖完整")
    state = snapshot["state"]
    simulation = state["simulation"]
    frame = simulation["frameIndex"]
    if (state.get("cityLoaded") is not True or state.get("isLoading") is not False
            or not all(value is True for value in (simulation.get("paused"), coverage.get("start_paused"), coverage.get("end_paused")))
            or not all(type(value) is int and value >= 0 and value == frame
                       for value in (frame, coverage.get("start_frame"), coverage.get("end_frame")))):
        raise ValueError("快照未证明采集首尾为同一暂停帧")
    native = state.get("session")
    for end in (coverage.get("session_start"), coverage.get("session_end")):
        verified, _ = sc.compare_capture_sessions(native, end)
        if (not verified or type(native.get("editsSinceCheckpoint")) is not int
                or type(end.get("editsSinceCheckpoint")) is not int
                or native["editsSinceCheckpoint"] < 0 or native["editsSinceCheckpoint"] != end["editsSinceCheckpoint"]):
            raise ValueError("快照未证明首尾同一载入且无施工计数变化")
    if not sc.compare_capture_sessions(coverage["session_start"], coverage["session_end"])[0]:
        raise ValueError("快照首尾原生载入字段冲突")

    data, zoning = snapshot[sc.ZONING_CELLS_BLOCK], snapshot.get("zoning")
    if (not isinstance(data, dict) or type(data.get("cellSize")) not in (int, float) or data["cellSize"] != 8
            or data.get("stalenessWarning")):
        raise ValueError("逐格响应缺少有效的 8 米网格")
    if (not isinstance(zoning, dict) or zoning.get("scope") != "whole city" or zoning.get("stalenessWarning")
            or type(zoning.get("zonableCells")) is not int or zoning["zonableCells"] != data.get("count")):
        raise ValueError("逐格回执总数与全城可划格统计不符")
    grid = Grid(data, validate=True)
    counts: Counter[str] = Counter()
    occupied: Counter[str] = Counter()
    for x, z, zone, used in data["cells"]:
        if type(x) is not int or type(z) is not int:
            raise ValueError("逐格坐标不是原生响应的整数米")
        if zone >= 0:
            name = grid.names[zone]
            if not name.strip():
                raise ValueError("逐格响应缺少分区类型名称")
            counts[name] += 1
            occupied[name] += int(used)
    expected = {name: {"cells": count, "occupied": occupied[name], "empty": count - occupied[name]} for name, count in counts.items()}
    summary = zoning.get("byZone")
    if (type(zoning.get("zonedCells")) is not int or zoning["zonedCells"] != sum(counts.values())
            or summary != expected or any(type(value) is not int for values in summary.values() for value in values.values())):
        raise ValueError("逐格分类型划区和占用量与全城统计不符")

    terrain = snapshot.get("terrain")
    if not isinstance(terrain, dict):
        raise ValueError("快照缺少地图世界坐标范围")
    bounds = terrain.get("worldMin"), terrain.get("worldMax")
    if not all(type(value) is int or type(value) is float and math.isfinite(value) for value in bounds) or bounds[0] >= bounds[1]:
        raise ValueError("快照的地图世界坐标范围无效")
    return grid, bounds


_OCCUPIED_PARTIAL = "TARGET_AND_OTHER_OCCUPIED"


def _snapshot_frame_cells(grid: Grid, bounds: tuple[float, float], expect: dict[str, Any],
                          dezoned: list[list[float]]) -> dict[str, Any]:
    """现场查格只覆盖游戏实际暴露的街面格，坐标精度不足的框保留未证。"""
    rect = expect["rect"]
    if not all(bounds[0] <= coordinate <= bounds[1] for coordinate in rect):
        return {"status": "UNKNOWN", "reason": "OUTSIDE_MAP_BOUNDS", "cells": None}
    return _frame_cell_readback(grid.inside(rect), grid.names, expect, dezoned)


def _frame_cell_readback(rows: list, names: list, expect: dict[str, Any], dezoned: list[list[float]]) -> dict[str, Any]:
    rect, wanted = expect["rect"], expect["zone"].casefold()
    locations: dict[tuple[int, int], tuple[str | None, bool]] = {}
    boundary: dict[tuple[int, int], tuple[str | None, bool]] = {}
    excluded = set()
    for x, z, zone, used in rows:
        # 沿用逐框回读的 4 米边距，再扣除原生整数米坐标误差（最多半米）。
        if not pe._inside(x, z, rect, 3.5):
            continue
        inside = pe._inside(x, z, rect, 4.5)
        if any(pe._inside(x, z, removed, 0.5) for removed in dezoned):
            if inside:
                excluded.add((x, z))
            continue
        inside = inside and not any(pe._inside(x, z, removed, -0.5) for removed in dezoned)
        label = names[zone] if zone >= 0 else None
        if zone >= 0 and (not isinstance(label, str) or label.casefold().startswith("<index ")):
            return {"status": "UNKNOWN", "reason": "ZONE_TYPE_UNRESOLVED", "cells": None}
        name = label.casefold() if label is not None else None
        observed = name, bool(used)
        positions = locations if inside else boundary
        if positions.setdefault((x, z), observed) != observed:
            return {"status": "UNKNOWN", "reason": "CONFLICTING_CELL_POSITION", "cells": None}
    if not locations:
        if excluded and not boundary:
            return {"status": "BUILT", "reason": "LATER_DEZONE_IN_EFFECT", "cells": {"excluded_by_dezone": len(excluded)}}
        return {"status": "UNKNOWN", "reason": "ROUNDED_RECT_BOUNDARY" if boundary else "NO_STREET_FRONTAGE_CELLS", "cells": None}
    target = sum(name == wanted for name, _ in locations.values())
    pending = sum(name != wanted and not used for name, used in locations.values())
    other_occupied = len(locations) - target - pending
    cells = {"visible_locations": len(locations), "target": target, "other_unoccupied": pending,
             "occupied": sum(used for _, used in locations.values()), "other_occupied": other_occupied,
             "boundary_locations": len(boundary), "excluded_by_dezone": len(excluded)}
    if target and other_occupied and not pending:
        return {"status": "PARTIAL", "reason": _OCCUPIED_PARTIAL, "cells": cells}
    boundary_occupied = sum(name != wanted and occupied for name, occupied in boundary.values())
    if target and not pending and boundary_occupied:
        return {"status": "UNKNOWN", "reason": "ROUNDED_RECT_BOUNDARY",
                "cells": {**cells, "boundary_other_occupied": boundary_occupied}}
    possibly_target = any(name == wanted for name, _ in boundary.values())
    possibly_pending = any(name != wanted and not used for name, used in boundary.values())
    if (not target and possibly_target) or (not pending and possibly_pending):
        return {"status": "UNKNOWN", "reason": "ROUNDED_RECT_BOUNDARY", "cells": None}
    if target and pending:
        return {"status": "PARTIAL", "reason": "TARGET_AND_OTHER_UNOCCUPIED", "cells": cells}
    if target:
        return {"status": "BUILT", "reason": "TARGET_ZONED", "cells": cells}
    if pending:
        return {"status": "MISSING", "reason": "TARGET_ABSENT_ON_VISIBLE_CELLS", "cells": cells}
    return {"status": "UNKNOWN", "reason": "ONLY_OTHER_OCCUPIED_CELLS", "cells": cells}


class _ListSite(pe._Site):
    """逐框核对用整批只读一次的分区格。"""
    sheet: Grid | None = None

    def __init__(self, bridge: pe._Bridge, order: dict[str, Any], plan: dict[str, Any],
                 incomplete_readbacks: dict[str, dict[str, Any]]) -> None:
        super().__init__(bridge, order)
        self.incomplete_readbacks = incomplete_readbacks
        self.unverified_dezones: list[list[float]] = []
        if not plan.get("dezones"):  # 没有退区就不用翻更晚分期的工单
            self.dezoned = []

    def _zone(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        self.grid = self.sheet.around(expect["rect"]) if self.sheet else None
        found = super()._zone(step, expect)
        op = step["op_id"]
        self.incomplete_readbacks.pop(op, None)
        if found == "built":
            evidence = _frame_cell_readback(self.cells["cells"], self.cells["zones"], expect, self.dezoned)
            if evidence["reason"] == _OCCUPIED_PARTIAL or (evidence["cells"] or {}).get("boundary_other_occupied"):
                self.incomplete_readbacks[op] = evidence
        return found  # 原防重发、工单记账和模拟推进仍按可改划格面判定。


class _ListRun(pe._Run):
    """一期工单在这一批里的部分。桥回成功的先记着，整批发完只读一次分区格对账；没回音的当场读格子核对。"""

    def __init__(self, path: Path, order: dict[str, Any], bridge: pe._Bridge, ready: pe._Ready,
                 *, dispatches: dict[str, dict[str, int]], incomplete_readbacks: dict[str, dict[str, Any]],
                 pilot_claim: Callable[..., AbstractContextManager] | None = None,
                 scoped_pilot: dict[str, Any] | None = None, pilot_tools: Callable[..., dict] | None = None,
                 definition_lock_order: dict[str, Any] | None = None, **options: Any) -> None:
        super().__init__(path, order, bridge, ready, max_ops=bc.NO_LIMIT, max_seconds=bc.NO_LIMIT, without_preview=None, receipt=None,
                         gap_approval=None, no_batch=True, keep_going=True, settle=False, **options)
        self.site: _ListSite = _ListSite(bridge, order, ready.plan, incomplete_readbacks)
        self.dispatches = dispatches
        self.pilot_claim = pilot_claim
        self.scoped_pilot = scoped_pilot
        self.pilot_tools = pilot_tools
        self.definition_lock_order = definition_lock_order if definition_lock_order is not None else order
        self.definition_baseline: dict | None = None
        self.sending, self.quiet = False, False

    def _local_audit_candidate(self, step: dict[str, Any]) -> bool:
        target = self.scoped_pilot
        return (self.pilot_claim is not None and target is not None
                and step["op_id"] == target["op_id"] and step["route"] == "/build/zone"
                and step["work"] == "zone" and step["expect"] == target["expect"])

    def save(self) -> None:
        if not self.quiet:
            super().save()

    def send(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        response_before = step["result"].get("response")
        attempted_before = step["attempts"] > 0
        self.sending = True
        try:
            before = self.definition_baseline
            if self.pilot_claim:
                dispatch = self.pilot_claim(step, params, definition_baseline=before)
            else:
                dispatch = nullcontext()
            request = {**params, "overwrite": False} if self.pilot_claim else params
            if before is not None:
                request[bridge_guard.ZONE_DEFINITION_PARAM] = before["sha256"]
            with dispatch:
                sent = super().send(step, request)
            if before is not None:
                self.confirm_definition_apply(step, before)
            if self.pilot_claim and not sent:
                step.update(state="unknown", was_sent=True)
                self.save()
                raise pe.Halt("STEP_UNKNOWN", "试放已经请求，格面回读未确认；冻结额度，禁止重发")
            return sent
        finally:
            self.sending = False
            # 新响应来自正式发送，包括桥拒绝和传输异常。守卫拒绝时没有新响应。
            response = step["result"].get("response")
            if response is not None and response is not response_before:
                count = self.dispatches.setdefault(step["op_id"], {"sends": 0, "retries": 0})
                count["retries"] += bool(count["sends"] or attempted_before)
                count["sends"] += 1

    def confirm_definition_apply(self, step: dict[str, Any], before: dict) -> None:
        response = step["result"].get("response")
        try:
            after = self.pilot_tools(after_send=True)
        except (pe.Halt, bridge_guard.BridgeGuardError) as exc:
            after = None
            step["result"]["definition_scope_error"] = getattr(exc, "reason", str(exc))
        step["result"]["definition_scope_after"] = after
        if not zp.definition_applied(response, before, after, step["expect"]):
            step.update(state="unknown", was_sent=True)
            self.save()
            raise pe.Halt("STEP_UNKNOWN", "本框正式请求的原生结果或独立读回未确认，保留发送围栏")
        self.save()

    def preview(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        if not self.pilot_claim:
            return super().preview(step, params)
        path = pe._preview_path(step)
        if path != "/build/preview/zone":
            raise pe.Halt("PREVIEW_UNAVAILABLE", "试放须使用原生分区预演")
        self.definition_baseline = None
        before = self.pilot_tools() if self.pilot_tools is not None else None
        status, body = self.dry_call(path, {**params, "overwrite": False})
        if not zp.preview_passed(status, body, before=before):
            raise pe.Halt("PILOT_PREVIEW", {"status": status, "body": body})
        if before is not None:
            after = self.pilot_tools()
            if not definitions.same_baseline(before, after) or not definitions.newer_sample(before, after):
                raise pe.Halt("PILOT_DEFINITION_SCOPE", "预演后缺新鲜同帧且未变的原生定义基线")
            self.definition_baseline = after
        self.pending = []
        approved_demolition = self.judge(step, path, status, body)
        fields = ("zoning", "coverage", "unchanged", "definitionScope") if before is not None else ("zoning", "coverage", "unchanged")
        step["result"]["preview"].update({k: body[k] for k in fields})
        return approved_demolition

    def settle(self, step: dict[str, Any], confirmed: bool) -> bool:
        if self.sending and (confirmed or self.pilot_claim):
            return True  # 盘上仍是 sent，等整批对账；这时断了，下次读格子认得出
        sheet = self.site.sheet
        if self.sending:
            self.site.sheet = None  # 没回音的：等桥工具空闲后再现读格子，先读会把还在做的当成没划上
        try:
            return super().settle(step, confirmed)
        finally:
            self.site.sheet = sheet

    def place(self, step: dict[str, Any]) -> None:
        """预演、发送一框；能跳过的记下原因返回，不能跳过的照原样抛出。"""
        self.at = step["op_id"]
        try:
            self.check_clock()
            self.build(step)
        except pe.Halt as halt:
            if halt.code == pe.MAYOR_HOLD:
                self.note_blocked([step], halt)
            elif not self.set_aside(step, halt):
                raise


class _Restart(Exception):
    """这一轮的前提变了，换新的 revision 或重采后重来。"""

    def __init__(self, why: str, revision: int | None = None, *, layout: list[str | None] | None = None) -> None:
        super().__init__(why)
        self.why, self.revision, self.layout = why, revision, layout


class _ManualReview(NamedTuple):
    snapshot: dict[str, Any]
    now: check_table.Now
    missing: list[dict[str, str]]
    failed: dict[int, tuple[str, Any]]


def compile_phases(plan_path: Path, approval_path: Path, phases: list[int], snapshot: dict[str, Any]) -> dict[int, tuple[str, Any]]:
    """编这几期的工单，返回编不出的期 → (错误码, 原因)。

    先一起编，快。整城校验不过时，错误记在哪几期就把哪几期单独再编：一起核时，后一期的内容会让错误记到前一期头上，
    单编才知道是不是它自己的。其余的照旧一起编。
    """
    failed: dict[int, tuple[str, Any]] = {}
    seen: dict[Any, dict[str, Any]] = {}
    groups = [sorted(set(phases))]
    while groups:
        group = groups.pop()
        batch = pe.compile_orders(plan_path, approval_path, group, snapshot, seen=seen)
        failed.update({no: (halt.code, halt.reason) for no, halt in batch.halts.items()})
        if (why := batch.invalid) is None:
            continue
        if len(group) == 1:
            failed[group[0]] = why.code, why.reason
            continue
        named = {e["phase"] for e in why.reason} if isinstance(why.reason, list) else set()
        alone = [no for no in group if no in named] or group  # 错误记在没选的期上时，看不出牵涉哪一期，都单编
        rest = [no for no in group if no not in alone]
        groups = sorted([*groups, *([no] for no in alone), *([rest] if rest else [])], reverse=True)  # 早的期先编
    return failed


def _ha(steps: Any) -> float:
    """汇总展示保留一位小数，只有会显示为零的非零面积才用原值。"""
    area = sum(map(_budget_area, steps))
    rounded = round(area, 1)
    return float(area if rounded == 0 else rounded)


def _budget_area(step: dict[str, Any]) -> Decimal:
    """编单坐标已保留至毫米，按十进制比较 --max-ha 的额度。"""
    x0, z0, x1, z1 = (Decimal(str(value)) for value in step["expect"]["rect"])
    return abs((x1 - x0) * (z1 - z0)) / 10_000


KINDS = (("住宅", "residential"), ("商业", "commercial"), ("工业", "industrial"), ("办公", "office"))


def _by_kind(steps: list[dict[str, Any]]) -> str:
    rows = [(name, _ha(s for s in steps if word in s["expect"]["zone"].casefold())) for name, word in KINDS]
    return "、".join(f"{name} {ha:g}" for name, ha in rows if ha) or "0"


def _reason_text(why: Any, most: int = 160) -> str:
    text = why.get("message") if isinstance(why, dict) and isinstance(why.get("message"), str) else why
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    return text if len(text) <= most else text[:most - 1] + "…"


# ------------------------------------------------------------------ 放地

class ZoneRelease(bc.Campaign):
    pins = False  # 划区可以重划，不占固定的回滚槽

    def __init__(self, plan_path: str | Path, approval_path: str | Path, zones_path: str | Path, *, batch: str | None = None,
                 until: str | None = None, max_ha: float | None = None, stop_on_deadlock: bool = False,
                 pilot: str | None = None, pilot_previous: str | None = None,
                 pilot_snapshot: str | None = None, pilot_retest: bool = False,
                 transport: Callable[..., Any] | None = None) -> None:
        super().__init__(plan_path, approval_path, [1], transport=transport)
        self.zones_path = Path(zones_path).resolve()
        self.campaign_home, self.shared = self.home, self.home / "zones"
        self.home = self.shared / self.zones_path.stem
        self.campaign_id = f"zones-{self.proposal}"
        self.only = batch
        self.pilot = Path(pilot).resolve() if pilot else None
        self.pilot_previous = Path(pilot_previous).resolve() if pilot_previous else None
        self.pilot_retest = pilot_retest
        self.pilot_world: dict[str, Any] = {}
        self.pilot_handshake: dict[str, Any] | None = None
        self.pilot_proof: dict[str, Any] | None = None
        self.pilot_proof_sha: str | None = None
        self.pilot_history: dict | None = None
        self.pilot_audit: dict | None = None
        self.pilot_attempt_was_scoped = False
        self.pilot_retest_scope: dict | None = None
        self.pilot_binding: dict[str, Any] = {}
        self.pilot_live_edit: int | None = None
        self.pilot_slot: str | None = None
        if self.pilot:
            if not batch or not pilot_snapshot or (self.pilot_previous is None) == (not pilot_retest):
                raise pe.Halt("BAD_INPUT", "单框试放要指定批号、同帧快照和前次快照或复测")
            self.raw = Path(pilot_snapshot).resolve()
        self.max_ha = Decimal(str(max_ha)) if max_ha is not None else None
        if self.max_ha is not None and not self.max_ha.is_finite():
            raise pe.Halt("BAD_INPUT", "--max-ha 须是有限的数字")
        self.stop_on_deadlock = stop_on_deadlock or bool(self.pilot)
        self.first_stop: dict[str, Any] | None = None
        if until is not None and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", until):
            raise pe.Halt("BAD_INPUT", "--until 写成 07:00 这样的游戏钟点")
        self.until, self.until_frame, self.until_kept = until and until.zfill(5), None, False
        self.again = (f'python scripts/build_campaign.py run --plan "{plan_path}" --approval "{approval_path}" --zones "{zones_path}"'
                      + (f" --batch {batch}" if batch else "") + (f" --until {until}" if until else "")
                      + (f" --max-ha {self.max_ha:f}" if self.max_ha is not None else "")
                      + (" --stop-on-deadlock" if stop_on_deadlock else ""))
        if self.pilot:
            self.again += f' --pilot "{self.pilot}" --snapshot "{self.raw}"'
            if self.pilot_previous:
                self.again += f' --pilot-previous "{self.pilot_previous}"'
        self.sha = city_plan.plan_sha256(self.plan)
        self.audit_path = work_order_lock.DEFAULT_AUDIT_SUMMARY
        self.phase_no: dict[str, int] = {}      # 框 → 期
        self.batches: list[tuple[str, list[dict[str, Any]]]] = []
        self.list_errors, self.list_notes = [], []
        self.approval: dict[str, Any] = {}
        self.who: dict[str, Any] = {}           # 这一批的身份：save_id、synthetic、revision、run_id、wo_id
        self.orders_of: dict[int, dict[str, Any]] = {}  # 本批各期的工单，发送时以内存里的为准
        self.held: dict[str, tuple[str, str]] = {}      # 这一轮不放的框 → (代码, 原因)
        self.members: list[int] = []
        self.gate: bc.ReleaseGate | None = None
        self.gate_open, self.homes = False, False
        self.fed: tuple[Any, int] | None = None  # 哪个放量条件喂过哪一帧，同一帧不喂两次
        self.popups_noted = 0
        self.rechecks: dict[str, Any] = {}
        self.seen: dict[str, Any] = {}
        self.sheet: Grid | None = None
        self.sent_ha, self.sent_ops, self.log = Decimal(0), [], []
        self.reading0: dict[str, Any] | None = None
        self.told = 0.0
        self.jobs: dict[int, _ListRun] = {}
        self.sites: dict[int, _ListSite] = {}
        self.look: list[dict[str, str]] = []
        self.verdicts: check_table.Verdicts | None = None
        self.mode: str | None = None
        self.unmatched: list[str] | None = None
        self.since, self.raw_frame, self.refusals = 0, 0, 0  # 这一轮从哪个 revision、哪一帧开始；临发送被拦的次数
        self.found: list[dict[str, Any]] = []   # check 查出的事
        self.background = False                 # 后台正在体检、编工单
        self.tried: set[str] = set()            # 这次运行里发过或试过的框，不在同一次里反复试
        self.index: dict[int, dict[str, dict[str, Any]]] = {}
        self.checked: tuple[str, dict[int, tuple[Any, Any]]] = ("", {})  # (方案、批准、会诊记录的指纹, 各期离线核对结果)
        self.revision = 1
        self.growth_floor = 0
        self.planned = {z["id"]: z["phase"] for z in self.plan.get("zones", [])}
        self.listed: dict[str, dict[str, list[float]]] = {}  # 批 → 框 → 矩形，整张清单
        self.own: dict[str, list[tuple[int, list[float]]]] = defaultdict(list)  # 批 → 这次运行自己放的工业（发出的帧, 矩形）
        self.unseated = 0                # 这次放住宅时没核小学学位的框数
        self.read_list()

    # -------------------------------------------------- 清单

    def read_list(self) -> None:
        """清单 → 各批的步骤。错误攒进 list_errors，一次列全。"""
        source = self.zones_path.read_bytes()
        self.list_sha = hashlib.sha256(source).hexdigest()
        doc = json.loads(source.decode("utf-8-sig"))
        rows = doc.get("batches") if isinstance(doc, dict) else None
        if not isinstance(rows, list) or not rows or not all(isinstance(b, dict) and isinstance(b.get("zones"), list) and b.get("no") not in (None, "") for b in rows):
            raise pe.Halt("LIST_INVALID", "清单须有 batches，每批写 no 和 zones")
        zones = {z["id"]: z for z in self.plan.get("zones", [])}
        other = {item["id"]: name for name in city_plan.PHASED if name != "zones" for item in self.plan.get(name) or [] if "id" in item}
        seen: Counter[str] = Counter()
        numbers = [str(b["no"]) for b in rows]
        if len(set(numbers)) != len(numbers):
            self.list_errors.append("批号重复")
        for row in rows:
            no, steps = str(row["no"]), []
            chosen = self.only in (None, no)
            wrong = [str(i) for i in row["zones"] if i not in zones]
            foreign = [i for i in wrong if i in other]
            if foreign:
                self.list_errors.append(f"第 {no} 批混进了不是划区的 {'、'.join(f'{i}（{other[i]}）' for i in foreign[:5])}")
            if lost := [i for i in wrong if i not in other]:
                text = f"第 {no} 批有 {len(lost)} 框不在现行方案里：{'、'.join(lost[:6])}{'…' if len(lost) > 6 else ''}"
                (self.list_errors if chosen else self.list_notes).append(text)
            for op in row["zones"]:
                if op not in zones:
                    continue
                seen[op] += 1
                zone = zones[op]
                self.phase_no[op] = zone["phase"]
                steps.append({"op_id": op, "source": op, "tia": pe._tia_kind(zone), "expect": {
                    "kind": "zone", "zone": zone["zone"], "rect": list(city_plan._rect(zone["rect"]))}})
            phases, listed = {self.phase_no[s["op_id"]] for s in steps}, row.get("phases")
            if isinstance(listed, list) and set(listed) != phases:
                self.list_notes.append(f"第 {no} 批写的分期和方案不一致，以方案为准：{'、'.join(map(str, sorted(phases)))}")
            if isinstance(row.get("near"), list) and row["near"]:
                steps.sort(key=lambda s: min(math.dist(((s["expect"]["rect"][0] + s["expect"]["rect"][2]) / 2,
                                                        (s["expect"]["rect"][1] + s["expect"]["rect"][3]) / 2), at) for at in row["near"]))
            if isinstance(row.get("defer"), list):
                steps.sort(key=lambda s: any(str(word).casefold() in s["expect"]["zone"].casefold() for word in row["defer"]))
            self.listed[no] = self.rects(steps)
            if chosen:
                self.batches.append((no, steps))
        if twice := [op for op, count in seen.items() if count > 1]:
            self.list_errors.append(f"有 {len(twice)} 框写了不止一次：{'、'.join(twice[:6])}")
        if self.only is not None and not self.batches:
            self.list_errors.append(f"清单里没有第 {self.only} 批，只有 {'、'.join(numbers)}")

    # -------------------------------------------------- 开工前的离线核对

    def offline(self) -> dict[str, Any]:
        """不碰游戏的核对，返回盘上的快照。整张清单都做不了的在这里停。"""
        if self.list_errors:
            raise pe.Halt("LIST_INVALID", "；".join(self.list_errors))
        if not self.approval_path.is_file():
            raise pe.Halt("APPROVAL_MISSING", f"没有 {self.approval_path}")
        self.release()
        if self.approval.get("plan_sha256") != self.sha:
            raise pe.Halt("APPROVAL_STALE", "批准之后方案改过，指纹不一致，须重新登记")
        if wrong := jam_tolerance.read(self.approval)[1]:
            raise pe.Halt("JAM_TOLERANCE_INVALID", "；".join(wrong))
        if not self.raw.is_file():
            raise pe.Halt("SNAPSHOT_STALE", f"没有 {self.raw}")
        snapshot = load_json(str(self.raw))
        who = identity_of(snapshot)
        if who["synthetic"] and self.transport is None:
            raise pe.Halt("IDENTITY_MISMATCH", "盘上是演练快照，不能对着真实游戏放地")
        if (who["save_id"], who["synthetic"]) != (self.approval.get("save_id"), self.approval.get("synthetic")):
            raise pe.Halt("IDENTITY_MISMATCH", f"快照是 {who['save_id']}，批准文件是 {self.approval.get('save_id')}")
        self.who = {"save_id": who["save_id"], "synthetic": who["synthetic"], "city_name": (snapshot.get("state") or {}).get("cityName")}
        self.judge_phases()
        self.check_pilot_fence()
        return snapshot

    def release(self) -> dict[str, Any]:
        self.approval = load_json(str(self.approval_path))
        return super().release()

    def pilot_path(self) -> Path:
        return zp.fence_path(bridge_guard.DEFAULT_LOCK_PATH, self.who, self.proposal)

    def pilot_template(self) -> dict:
        no, ops = next(iter(self.listed.items()))
        if self.list_errors or no != self.only or len(ops) != 1:
            raise pe.Halt("PILOT_AUTHORITY", "登记模板只适用于原清单首批唯一框")
        step = next(iter(ops))
        return {"approval": str(self.plan_path.with_name(f"{self.proposal}.approval.json")),
                zp.APPROVAL_FIELD: {"schema_version": 1, "plan_sha256": self.sha, "list_sha256": self.list_sha,
                                    "batch_id": no, "phase": self.phase_of(step), "step_id": step, "exception": zp.EXCEPTION,
                                    "approved_by": "", "evidence": ""}}

    def check_pilot_fence(self) -> None:
        try:
            path = self.pilot_path()
            attempt = zp.read_attempt(path)
            same_list = attempt and attempt["bindings"].get("list_sha256") == self.list_sha
            if attempt and (self.pilot and not self.pilot_retest or not self.pilot and same_list and not zp.verified_retest(path, attempt)):
                raise zp.Rejected("PILOT_REVIEW_REQUIRED", f"单框试放额度已占用；先独立回读与复测（{path}）")
        except (zp.Rejected, OSError, ValueError) as exc:
            raise pe.Halt(getattr(exc, "code", "PILOT_REVIEW_REQUIRED"), str(exc)) from exc

    def pilot_evidence(self, snapshot: dict[str, Any]) -> None:
        """读取正式点名授权和当前局部实证，调用者输入只能提供证据。"""
        from pilot_evidence import validate

        no, ops = next(iter(self.listed.items()))
        if self.only != no or len(ops) != 1:
            raise pe.Halt("PILOT_AUTHORITY", "试放只准原清单第一批，并且整批必须仅有一框")
        step = self.batches[0][1][0]
        op, phase = step["op_id"], self.phase_of(step["op_id"])
        try:
            if self.approval_path.parent != self.plan_path.parent:
                raise zp.Rejected("PILOT_AUTHORITY", "专项授权须登记在方案同目录同名的正式批准原件")
            approval_raw = self.approval_path.read_bytes()
            approval = json.loads(approval_raw.decode("utf-8-sig"))
            if approval != self.approval:
                raise zp.Rejected("PILOT_AUTHORITY", "核对期间正式批准已换版")
            zp.scope(approval, approval_path=self.approval_path, proposal=self.proposal, first=(no, ops),
                     phase=phase, plan_sha=self.sha, list_sha=self.list_sha)
            if self.who["synthetic"] is not False or not self.approval_path.is_file() or zp.sha(self.zones_path) != self.list_sha:
                raise zp.Rejected("PILOT_AUTHORITY", "试放须用正式真实存档及原清单")
            stamp = zp.native_snapshot(snapshot)
            who = identity_of(snapshot)
            if int(who["revision"]) != self.revision:
                raise zp.Rejected("PILOT_SCENE", "快照早于当前工单数据版本，须重新取证")
            self.pilot_world = snapshot
            self.pilot_live_edit = stamp["edit_count"]
            wo_id = f"{self.proposal}-zones-{self.zones_path.stem}-{no}"
            record = zp.read_attempt(self.pilot_path()) if self.pilot_retest else None
            layout = [check_table.roads_digest(snapshot), check_table.facilities_digest(snapshot)]
            stale, revision, prior_run = self.rebuild_from([phase], stamp["frame"], layout)
            if not self.pilot_retest and revision != self.revision:
                raise zp.Rejected("PILOT_ORDER_STALE", "目标期需按现行流程升 revision 重编，当前试放证据不能沿用")
            run_id = who["run_id"] if stale else prior_run
            if record:
                run_id, wo_id = (record["bindings"].get(k) for k in ("run_id", "wo_id"))
            self.pilot_binding = {
                **stamp, "save_id": who["save_id"], "synthetic": who["synthetic"], "revision": self.revision,
                "run_id": run_id, "snapshot_run_id": who["run_id"], "wo_id": wo_id,
                "plan_sha256": self.sha, "approval_sha256": hashlib.sha256(approval_raw).hexdigest(),
                "list_sha256": self.list_sha, "batch_id": no, "step_id": op,
                "snapshot_sha256": check_table.snapshot_id(snapshot),
            }
            if not self.pilot_retest:
                artifact = load_json(str(self.pilot))
                self.pilot_history = artifact.get(zp.HISTORY_FIELD) if isinstance(artifact, dict) else None
                if (boxed := self.order_state(op)) is not None:
                    zp.require_pilot_step(boxed, self.orders_of[phase], step, self.pilot_binding, approval,
                                          self.pilot_history, archive_root=self.plan_path.parent.parent)
                elif self.pilot_history is not None:
                    raise zp.Rejected("PILOT_HISTORY_INVALID", "当前工单没有可对账的历史发送标记")
            self.pilot_proof_sha = zp.sha(self.pilot)
            self.pilot_proof = validate(self.pilot, self.pilot_binding, snapshot, step, plan=self.plan, after=self.pilot_retest)
            if self.pilot_proof.get("status") != "VERIFIED":
                raise zp.Rejected("PILOT_EVIDENCE", "局部证据未验证")
            if self.pilot_retest:
                self.verify_pilot_retest(record, step)
        except (OSError, ValueError) as exc:
            raise pe.Halt(getattr(exc, "code", "PILOT_EVIDENCE"), str(exc)) from exc

    def pilot_full_matches(self, summary: dict[str, Any]) -> bool:
        bound = self.pilot_binding
        required = {"save_id": bound["save_id"], "synthetic": False, "run_id": bound["snapshot_run_id"],
                    "audit_scope": "full", "coverage_complete": True,
                    "source_snapshot_sha256": bound["snapshot_sha256"]}
        return (all(type(summary.get(k)) is type(v) and summary[k] == v for k, v in required.items())
                and str(summary.get("revision")) == str(bound["revision"])
                and isinstance(summary.get("input"), str) and Path(summary["input"]).resolve() == self.raw)

    def pilot_scope_candidate(self, summary: dict[str, Any]) -> bool:
        """市长本次点名的首框。这里只判能否取证，临发送才作专项裁决。"""
        if (not self.pilot or self.pilot_proof is None
                or self.pilot_retest and not self.pilot_attempt_was_scoped):
            return False
        bound = self.pilot_binding
        step = self.batches[0][1][0]
        return (step["op_id"] == bound["step_id"] and step["expect"]["zone"].casefold().endswith("residential low")
                and self.pilot_full_matches(summary)
                and order_scope.zone_candidate(summary, {**bound, "run_id": bound["snapshot_run_id"]}))

    def pilot_gate(self, current: dict[str, Any]) -> bc.ReleaseGate:
        """用可比前样与本次真实读数核同一组放量条件，仍需满足间隔及钟点。"""
        frame = self.pilot_binding["frame"]
        try:
            prior = load_json(str(self.pilot_previous))
            before = zp.native_snapshot(prior)
            who = identity_of(prior)
            current_version = (self.pilot_world.get(sc.CITY_FACTS_BLOCK) or {}).get("bridgeVersion")
            prior_version = (prior.get(sc.CITY_FACTS_BLOCK) or {}).get("bridgeVersion")
            if any(version in definitions.BRIDGE_VERSIONS for version in (current_version, prior_version)) and current_version != prior_version:
                raise zp.Rejected("PILOT_PRIOR", "前样和本次快照须采用同一原生定义桥版本")
            if (who["save_id"] != self.who["save_id"] or who["synthetic"] is not False
                    or who["revision"] != str(self.revision)
                    or any(before[k] != self.pilot_binding[k] for k in ("session_id", "load_generation", "edit_count"))
                    or not 0 < frame - before["frame"] <= AUDIT_FRESH_H * FPH
                    or any(digest(prior) is None or digest(prior) != digest(self.pilot_world)
                           for digest in (check_table.roads_digest, check_table.facilities_digest))):
                raise zp.Rejected("PILOT_PRIOR", "前次读数须为同存档、修订、载入与布局，时间早于且可比于本次停帧")
            prior_bridge = _SnapshotBridge(prior)
            stops, vehicles = self.pilot_native_stops(prior_bridge.read, before["frame"], live=False)
            initial = pe._city_readings(prior_bridge, vehicles=vehicles, outages=stops)
            if not zp.clean_stop_lines(initial):
                raise zp.Rejected("PILOT_PRIOR", "前次四条停手线有触线或未知")
            if not zp.clean_stop_lines(current):
                raise zp.Rejected("STOP_LINE", "本次四条停手线有触线或未知，立即停止试放")
            keys = ("driving_vehicles", "bottlenecks", "population_with_move_in")
            if any(type(seen.get(k)) is not int or seen[k] < 0 for seen in (initial, current) for k in keys):
                raise zp.Rejected("PILOT_TRAFFIC_UNVERIFIED", "前后行驶车辆、瓶颈或含迁入人口缺有效原生读数")
            released_at = self.gate.released_at if self.gate is not None else self.state.get("released_at")
            gate = bc.ReleaseGate(before["frame"], released_at)
            gate.feed(initial, before["frame"], self.rules, self.homes, *self.caps(initial))
            if gate.busy:
                raise zp.Rejected("PILOT_PRIOR", "前次放量门槛未满足：" + "、".join(gate.busy))
            self.gate_open = gate.feed(current, frame, self.rules, self.homes, *self.caps(current))
            return gate
        except (OSError, ValueError) as exc:
            raise pe.Halt(getattr(exc, "code", "PILOT_PRIOR"), str(exc)) from exc

    def pilot_scene(self, *, after_save: str | None = None, after_send: bool = False,
                    state: dict[str, Any] | None = None) -> dict[str, Any]:
        """锁内拒绝帧、载入、暂停状态或意外编辑变化；存基准档的清零须有原生完成结果。"""
        if state is None:
            state = pe._game_state(self.bridge, self.who)
        try:
            stamp = zp.paused_stamp(state)
        except zp.Rejected as exc:
            raise pe.Halt(exc.code, str(exc)) from exc
        expected = {k: self.pilot_binding[k] for k in ("frame", "session_id", "load_generation")}
        if any(stamp[k] != v for k, v in expected.items()):
            raise pe.Halt("PILOT_SCENE", {"expected": expected, "found": stamp})
        if after_save is not None and stamp["edit_count"] == 0:
            last = state["session"].get("lastSave") or {}
            if (last.get("status"), last.get("name"), last.get("frameIndex")) == ("completed", after_save, expected["frame"]):
                self.pilot_live_edit = stamp["edit_count"]
        if not after_send and stamp["edit_count"] != self.pilot_live_edit:
            raise pe.Halt("PILOT_SCENE", "编辑计数变化且没有同帧基准档完成记录")
        return stamp

    def pilot_uses_definition_scope(self) -> bool:
        handshake = self.bridge.read("/ping")
        caps = handshake.get("capabilities")
        claims_isolation = isinstance(caps, list) and any(cap in caps for cap in definitions.CAPABILITIES)
        version = handshake.get("version")
        captured = (self.pilot_world.get(sc.CITY_FACTS_BLOCK) or {}).get("bridgeVersion")
        if version in definitions.BRIDGE_VERSIONS or captured in definitions.BRIDGE_VERSIONS or claims_isolation:
            if version != captured or not definitions.supports_definitions(handshake):
                raise pe.Halt("PILOT_DEFINITION_SCOPE", "桥版本、快照和原生定义范围能力须一致")
            self.pilot_handshake = handshake
            return True
        return False

    def pilot_tool_baseline(self, *, after_send: bool = False) -> dict:
        state = pe._game_state(self.bridge, self.who)
        self.pilot_scene(after_send=after_send, state=state)
        tools = self.bridge.read("/build/tools/status", sample="cleanup")
        evidence = definitions.tool_baseline(tools, state=state, handshake=self.pilot_handshake)
        if zp.approved_definition_baseline(evidence):
            return {**evidence, "updateSequence": tools["updateSequence"]}
        reason = "原生定义基线未证可用、空闲或同场"
        window = definitions.tool_window_proof(tools)
        raise pe.Halt("PILOT_DEFINITION_SCOPE", {"reason": reason, "native_window_proof": window} if window else reason)

    def pilot_sample(self, *, after_send: bool = False) -> None:
        head = self.pilot_scene(after_send=after_send)
        observed = self.read_city()
        tail = self.pilot_scene(after_send=after_send)
        if head != tail or observed["frame"] != head["frame"] or not zp.clean_stop_lines(observed):
            raise pe.Halt("STOP_LINE", "四条停手线未由同帧同载入的完整读数核为 0")

    def pilot_native_stops(self, read: Callable[..., dict], frame: int, *, live: bool) -> tuple[dict, dict]:
        report = {"stop_lines": dict.fromkeys(zp.STOP_KEYS), "issues": []}
        vehicles = {}

        def read_native(path: str, **params: Any) -> dict:
            nonlocal vehicles
            if path == "/city/vehicles":
                vehicles = read(path, limit=20)
                return vehicles
            return read(path, **params)

        try:
            local_traffic_observe._read_stop_lines(read_native, {"frame": frame, "city_name": self.who["city_name"]}, report)
        except (pe.Halt, bridge_guard.BridgeGuardError) as halt:
            raise pe.Halt("STOP_LINE", {"source": "原生全城停手线读取失败", "detail": str(halt), **report}) from halt
        stops = report["stop_lines"]
        if live and any(type(value) is int and value > 0 for value in stops.values()):
            deadlocks = {"deadlocks": {"items": report.get("deadlock_sample")}}
            self.immediate_stop({**stops, "frame": frame, "deadlock_places": pe._deadlock_places(deadlocks)},
                                "原生四条停手线")
        if not zp.clean_stop_lines(stops):
            raise pe.Halt("STOP_LINE", {"source": "原生四条停手线", "frame": frame, **report})
        return stops, vehicles

    def pilot_cells(self, step: dict, *, after_send: bool = False) -> None:
        """发送前重新读取原框格；发送后核销同批格的位置与目标分区。"""
        rect, target = step["expect"]["rect"], step["expect"]["zone"].casefold()

        def local(data: dict) -> dict:
            if data.get("cellSize") != 8 or data.get("stalenessWarning"):
                raise pe.Halt("PILOT_CELLS_UNVERIFIED", "现场逐格没有可信的 8 米格")
            grid = Grid(data, validate=True)
            found = {}
            for x, z, zone, used in grid.inside(rect):
                if pe._inside(x, z, rect, 3.5):
                    entry = grid.names[zone].casefold() if zone >= 0 else None, bool(used)
                    if found.setdefault((x, z), entry) != entry:
                        raise pe.Halt("PILOT_CELLS_UNVERIFIED", "同一个原框格的现场状态冲突")
            return found

        head = self.pilot_scene(after_send=after_send)
        live = local(self.bridge.read("/city/zoning/cells"))
        if (not live or head != self.pilot_scene(after_send=after_send)
                or (before := local(self.pilot_world[sc.ZONING_CELLS_BLOCK])).keys() != live.keys()
                or (any(name != target or used for name, used in live.values()) if after_send else before != live)):
            raise pe.Halt("PILOT_READBACK_UNVERIFIED" if after_send else "PILOT_CELLS_UNVERIFIED",
                          "原框格面在同帧回读时改变、缺失或未全划为目标类型")

    def verify_pilot_retest(self, record: dict | None, step: dict) -> None:
        """按独立新快照复测，保留试放发送凭据与原额度的只试一次状态。"""
        if not record:
            raise zp.Rejected("PILOT_REVIEW_REQUIRED", "没有一笔正式试放供复测")
        old = record["bindings"]
        current = self.pilot_binding
        keys = ("save_id", "synthetic", "session_id", "load_generation", "run_id", "wo_id",
                "plan_sha256", "approval_sha256", "list_sha256", "batch_id", "step_id")
        order = self.order_state(step["op_id"]) or {}
        receipt = order.get("result") or {}
        if (any(old.get(k) != current[k] for k in keys) or current["revision"] < old["revision"]
                or current["snapshot_run_id"] == old.get("snapshot_run_id")
                or current["frame"] - old["frame"] < bc.AFTER_BATCH_H * FPH
                or order.get("state") != "ok" or receipt.get("sent_frame") != old["frame"]
                or receipt.get("sent_revision") != old["revision"] or not receipt.get("sent_at")):
            raise zp.Rejected("PILOT_REVIEW_REQUIRED", "复测缺同载入、原工单已回读及放地后至少两游戏小时的新证据")

        baseline = record.get("definition_baseline")
        facts = self.pilot_world.get(sc.CITY_FACTS_BLOCK) or {}
        if (baseline is not None or facts.get("bridgeVersion") in definitions.BRIDGE_VERSIONS) and (
                baseline is None or not self.pilot_path().with_suffix(".sent").is_file()
                or not zp.definition_applied(receipt.get("response"), baseline, receipt.get("definition_scope_after"), step["expect"])):
            raise zp.Rejected("PILOT_REVIEW_REQUIRED", "原发送缺可信的原生与独立定义读回")

        scope = record.get("order_scope")
        self.pilot_attempt_was_scoped = (isinstance(scope, dict) and scope.get("step") == old["step_id"]
                                        and type(scope.get("frame")) is int and scope["frame"] == old["frame"]
                                        and self.pilot_path().with_suffix(".sent").is_file())

    def judge_phases(self) -> None:
        """批准、会诊扣留和 TIA：不能放的框记进 held。每轮现读，市长补了原话下一轮就放。"""
        self.held = {}
        for phase in sorted(set(self.phase_no.values())):
            ops = [s for _, steps in self.batches for s in steps if self.phase_no[s["op_id"]] == phase]
            if refused := city_plan.check_approval(self.plan, self.approval, phase):
                self.held.update({s["op_id"]: tuple(refused.split(": ", 1)) for s in ops})
                continue
            try:
                kept = consultation.active_holds(self.plan, self.plan_path, phase, self.approval)
            except (OSError, ValueError) as exc:
                self.held.update({s["op_id"]: ("HOLD_UNREADABLE", f"会诊记录读不懂：{exc}") for s in ops})
                continue
            for s in ops:
                if s["tia"]:
                    self.held[s["op_id"]] = "TIA_REQUIRED", "高密分区要 TIA 回执和市长签字，不随清单放；取得后用 plan_executor.py --tia-receipt 单独划"
                elif s["op_id"] in kept:
                    self.held[s["op_id"]] = pe.MAYOR_HOLD, f"会诊扣着，等市长定：{kept[s['op_id']]}"

    def floor(self) -> int:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH)) or {"cities": {}}
        return (ledger["cities"].get(work_order_lock.city_key(self.who["save_id"], self.who["synthetic"])) or {}).get("revision_floor", 0)

    def load_verdicts(self, readonly: bool = False, snapshot: dict[str, Any] | None = None) -> check_table.Verdicts:
        """给了快照时，比它早几版、时刻却比它晚的结论先作废：市长在界面里读过旧档，程序当时没在看。"""
        book = check_table.Verdicts(self.plan_path.with_name(f"{self.proposal}-verdicts.json"), self.shared / "looked.json", self.floor(), readonly)
        if snapshot is not None:
            who = pe.identity_of(snapshot)
            book.rolled_back((who["save_id"], who["synthetic"]), snapshot["state"]["simulation"]["frameIndex"], int(who["revision"]))
        return book

    def witness(self, frame: int) -> None:
        """每次读到现场走到哪，都把时刻比它还晚的结论作废，见 Verdicts.rolled_back。"""
        (self.verdicts or self.load_verdicts()).rolled_back((self.who["save_id"], self.who["synthetic"]), frame)

    def conditions(self, snapshot: dict[str, Any], cells: dict[str, Any] | None, no: str, steps: list[dict[str, Any]], since: int | None = None) -> check_table.Now:
        return check_table.conditions(snapshot, cells, no, self.rects(steps), since, zones=self.zones_path.name, listed=self.listed, own=self.own[no])

    def saved_cells(self, snapshot: dict[str, Any]) -> dict[str, Any] | None:
        """盘上的分区格，只有和这份快照同一存档、时刻相近时才当成它的。"""
        path, taken = self.shared / "cells.json", snapshot["state"]["simulation"]["frameIndex"]
        if not path.is_file():
            return None
        data = load_json(str(path))
        same = (data.get("save_id"), data.get("synthetic")) == (self.who["save_id"], self.who["synthetic"])
        return data if same and 0 <= data["frame"] - taken <= pe.SNAPSHOT_STALE_H * FPH else None

    def rects(self, steps: list[dict[str, Any]]) -> dict[str, list[float]]:
        return {s["op_id"]: s["expect"]["rect"] for s in steps}

    # -------------------------------------------------- 工单

    def phase_of(self, op: str) -> int:
        return self.phase_no.get(op) or self.planned.get(op, 0)

    def order_state(self, op: str) -> dict[str, Any] | None:
        order = self.orders_of.get(self.phase_of(op))
        if order is None:
            return None
        if id(order) not in self.index:
            self.index[id(order)] = {s["op_id"]: s for s in order["steps"]}
        return self.index[id(order)].get(op)

    def load_orders(self, phases: list[int]) -> None:
        self.index.clear()
        self.orders_of = {no: load_json(str(self.order_path(no))) for no in phases if self.order_path(no).is_file()}

    def outdated_order(self, phase: int, frame: int, layout: list[str | None] | None, floor: int) -> str | None:
        """这一期的工单为什么要重编；能用返回 None。路网和设施的指纹在编单时记下，说不清是按哪份路网编的也重编。

        layout 为 None 是还没采数，先不看路网。
        """
        order = self.orders_of.get(phase)
        if order is None:
            return "没有工单"
        if order["plan_sha256"] != self.sha:
            return "方案改过"
        if (order["save_id"], order["synthetic"]) != (self.who["save_id"], self.who["synthetic"]):
            return "是别的存档的工单"
        if order["revision"] < floor:
            return "回过档，工单属于放弃的时间线"
        if order["revision"] != self.revision:
            return "工单与当前 revision 不同"
        if type(order.get("snapshot_frame")) is not int or not 0 <= frame - order["snapshot_frame"] <= pe.SNAPSHOT_STALE_H * FPH:
            return f"编单用的快照超过 {pe.SNAPSHOT_STALE_H:g} 游戏小时"
        known = self.state.get("layouts", {}).get(str(phase), {})
        keys = ("run_id", "revision", "compiled_at", "snapshot_sha256")
        if not all(key in order and known.get(key) == order[key] for key in keys):
            return "没有本清单的编单来源记录"
        if layout is not None and (None in layout or known.get("layout") != layout):
            return "路网或设施变过"
        return None

    @staticmethod
    def started(order: dict[str, Any]) -> bool:
        return any(s["state"] != "pending" or s["attempts"] for s in order["steps"])

    def pending_steps(self, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """这一批还要管的：没划上、没被挡住的，和发出后还没对上账的。"""
        out = []
        for s in steps:
            now = (self.order_state(s["op_id"]) or {}).get("state")
            if now not in ("ok", "failed") and s["op_id"] not in self.held and s["op_id"] not in self.state["skips"] and s["op_id"] not in self.tried:
                out.append(s)
        return out

    def rebuild_from(self, phases: list[int], frame: int, layout: list[str | None] | None) -> tuple[dict[int, str], int, str | None]:
        """整批共用一份编单身份。开过工的工单只能在更新的 revision 上重编。"""
        floor = self.floor()
        stale = {p: why for p in phases if (why := self.outdated_order(p, frame, layout, floor))}
        if not stale:
            runs = {self.orders_of[p]["run_id"] for p in phases}
            if len(runs) == 1:
                return {}, self.revision, runs.pop()
        stale = {p: stale.get(p, "须和本批其他工单一起编") for p in phases}
        opened = [self.orders_of[p]["revision"] for p in stale if p in self.orders_of and self.started(self.orders_of[p])
                  and all(self.orders_of[p][k] == self.who[k] for k in ("save_id", "synthetic"))]
        return stale, max([self.revision, *(revision + 1 for revision in opened)]), None

    # -------------------------------------------------- 主流程

    def run(self) -> dict[str, Any]:
        simulation: dict[str, Any] = {"released": False, "untouched": True}
        try:
            snapshot = self.offline()
            with rollback_slots._alone(self.campaign_home):  # 和连续施工共用一把进程锁
                try:
                    stop = self.work(snapshot)
                except (pe.Halt, sim_hold.HoldError) as halt:
                    stop = {"code": halt.code, "reason": halt.reason}
                except work_order_lock.LockBusyError as exc:
                    stop = {"code": "LOCK_BUSY", "reason": str(exc)}
                except (bridge_guard.BridgeGuardError, work_order_lock.LockError) as exc:
                    stop = {"code": getattr(exc, "code", "LOCK_ERROR"), "reason": str(exc)}
                except (OSError, ValueError) as exc:
                    stop = {"code": "BAD_INPUT", "reason": str(exc)}
                if self.state:
                    if self.first_stop is not None:
                        if stop["reason"] is not self.first_stop:
                            self.first_stop["settlement_error"] = stop
                        stop = {"code": "STOP_LINE", "reason": self.first_stop}
                    simulation = self.finish(stop["code"])
                    if self.first_stop is not None:
                        stop.update(simulation=simulation, work_order_lock=self.lock_after_stop())
                    elif "stop_line" in simulation:
                        stop = {"code": "STOP_LINE", "reason": simulation["stop_line"]}
                    if stop["code"] in ("UNTIL_REACHED", "MAX_HA_REACHED", "LIST_DONE"):  # 正常结束，下次重新算截止时刻
                        self.state.pop("until", None)
                    self.state["stop"] = {**stop, "at": now_iso()}
                    self.state["dispatches_complete"] = True
                    self.write_frames()
                    self.save_state()
        except pe.Halt as halt:
            stop = {"code": halt.code, "reason": halt.reason}
        except rollback_slots.Stop as halt:
            stop = {"code": halt.code, "reason": "另一个 build_campaign.py 正在跑这个方案"}
        except (OSError, ValueError, work_order_lock.LockError) as exc:
            stop = {"code": "BAD_INPUT", "reason": str(exc)}
        dispatches = self.state.get("dispatches", {}).values()
        result = {"ok": stop["code"] in ("LIST_DONE", "UNTIL_REACHED", "MAX_HA_REACHED", "PILOT_SENT_RETEST_REQUIRED"), **stop, "simulation": simulation,
                  "sends": sum(d["sends"] for d in dispatches), "retries": sum(d["retries"] for d in dispatches)}
        if self.state.get("incomplete_zone_readbacks") and (incomplete := [row for row in self.frames() if "zone_readback" in row]):
            status = "PARTIAL" if any(row["zone_readback"]["status"] == "PARTIAL" for row in incomplete) else "UNKNOWN"
            result["zone_readback"] = {"status": status, "frames": incomplete}
        if self.state and self.home.is_dir():
            (self.home / "progress.txt").write_text("\n".join([now_iso(), *self.receipt(result)]) + "\n", encoding="utf-8")
        return result

    def begin(self, snapshot: dict[str, Any]) -> int:
        """接上次的状态，返回这次从哪个 revision 起。"""
        file = self.home / "state.json"
        old = load_json(str(file)) if file.is_file() else {}
        floor, city = self.floor(), (self.who["save_id"], self.who["synthetic"])
        same = (old.get("save_id"), old.get("synthetic")) == city and old.get("revision", floor) >= floor
        self.since = int(snapshot["revision"])
        if old.get("revision", 0) < self.since:  # 之后另采过快照：时刻以快照为准，读回旧档后重采的也从这里算起
            old = {k: v for k, v in old.items() if k not in ("last_frame", "released_at", "school_pending", "jobless_since")}
        self.state = {**({"lock_token": old["lock_token"]} if "lock_token" in old else {}), "again": self.again,
                      "save_id": city[0], "synthetic": city[1], "city_name": self.who["city_name"], "zones": str(self.zones_path),
                      **({k: v for k, v in old.items() if k not in ("again", "city_name", "zones", "stop", "skips", "paused_by_us")} if same else {})}
        for key, empty in (("layouts", {}), ("streaks", {}), ("timing", []), ("zoning_land", None), ("rounds", []), ("last_ok", [])):
            self.state.setdefault(key, empty)
        self.state["skips"] = {}  # 上次划不出格的这次再看一遍
        self.state["dispatches"] = {}
        self.state["dispatches_complete"] = False
        self.state["reconciled"] = []  # 上次中断前划上、这次才对清的框
        self.state["incomplete_zone_readbacks"] = {}  # 每次以这次的实际格面读回为准
        if self.until is None or (old.get("stop") or {}).get("code") == "MAX_HA_REACHED":
            self.state.pop("until", None)
        self.reclaim_lock()
        return max(int(snapshot["revision"]), self.state.get("revision", 0), floor, 1)

    def work(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.revision, self.raw_frame = self.begin(snapshot), snapshot["state"]["simulation"]["frameIndex"]
        self.save_state()  # 开始新一轮，若硬中断，status 不能把缺失的发送记录当成零
        self.growth_floor = self.floor()
        summary = load_json(str(self.audit_path)) if self.audit_path.is_file() else {}
        self.mode = summary.get("mode") if (summary.get("save_id"), summary.get("synthetic")) == (self.who["save_id"], self.who["synthetic"]) else None
        self.load_orders(sorted(set(self.phase_no.values())))
        self.recent_zones(snapshot)
        self.verdicts, self.frame = self.load_verdicts(snapshot=snapshot), self.raw_frame
        self.who.update(revision=self.revision, run_id=self.run_id(), wo_id=f"{self.proposal}-zones-{self.zones_path.stem}-check")
        if self.pilot:
            self.pilot_evidence(snapshot)
        saved = self.saved_cells(snapshot)  # 上次 check 读的那份，离人看面板的时刻最近
        if (live := self.look_live(settle=True)) is None:  # 上次发出没对账的，读完格子先对清，再看这次能不能放
            raise pe.Halt(self.found[-1]["code"], self.found[-1]["what"])
        self.state["skips"].update(self.growth_evidence_blocks())
        self.log_late()
        self.past_until()  # 一开跑就定下截止时刻，后面停在哪都算数
        left = [(no, self.pending_steps(steps)) for no, steps in self.batches]
        left = [(no, steps) for no, steps in left if steps]
        if not left:
            return self.wrap_up()
        live_frame = self.seen["frame"]
        if "manual_wait" not in self.state and int(snapshot["revision"]) == self.revision and self.fresh(self.raw_frame, live_frame):
            # 只有 C 组的结论能在重采后用。其余等本轮 full 确定要核对的快照。
            now = self.conditions(snapshot, saved if saved and saved["frame"] <= live["frame"] else live, *left[0])
            self.verdicts.absorb(now, (live_frame, str(self.seen["game_time"])))
            now = now._replace(frame=live_frame)
            self.look = [item for item in check_table.to_look(snapshot, now, self.verdicts) if item["metric"] in check_table.PEOPLE]
            if self.look:
                raise self.need_people(now)
        for no, steps in left:
            while steps:
                if self.max_ha is not None and self.sent_ha + _budget_area(steps[0]) > self.max_ha:
                    return {"code": "MAX_HA_REACHED", "reason": f"这次放了 {self.sent_ha.normalize():f} ha，--max-ha 是 {self.max_ha:f}，再放一框就超"}
                if self.past_until():
                    self.finish_watch()  # 上次中断前放的那批还没看完停手线的，停之前补看
                    return {"code": "UNTIL_REACHED", "reason": f"游戏时间 {self.seen.get('game_time')}，--until {self.until}"
                            + ("。这是上次定下的截止时刻，中断或停工后续跑不顺延；下次再跑才按新的一天算" if self.until_kept else "")}
                self.round(no, steps)
                if self.pilot and self.sent_ops:
                    return {"code": "PILOT_SENT_RETEST_REQUIRED", "reason": "已独立读回一框。保持暂停，待另取复测证据"}
                steps = self.pending_steps(steps)
        return self.wrap_up()

    def recheck_done(self) -> None:
        """工单记着划好的框，现场格子一格都不是，就退回待办：读回过旧档，或那里的路重建过。"""
        for order in self.orders_of.values():
            lost = [s for s in order["steps"] if s["op_id"] in self.phase_no and s["state"] == "ok" and self.on_sheet(s) == "missing"]
            for step in lost:
                step.update(state="pending", attempts=0, was_sent=True)
                step.pop("was_built", None)
            if lost:
                pe._save(self.order_path(order["phase"]), order)

    def log_late(self) -> None:
        """上次发到一半断了：对清以后划上的，施工日志还没记就补一行。"""
        last = self.state.get("round")
        if not last or last["logged"]:
            return
        done = [step for op in last["ops"] if (step := self.order_state(op)) and step["state"] == "ok"]
        if not done:
            del self.state["round"]  # 一框都没划上，没有要记、要看的
        else:
            last["frame"] = max([last["frame"], *(s["result"].get("sent_frame", 0) for s in done)])
            self.state["reconciled"] = self.state["last_ok"] = [s["op_id"] for s in done]
            self.log_round(last, done, "（上次中断前划上，续跑时补记）")
        self.save_state()

    def finish_watch(self) -> None:
        """最后放的那一批还没走满 2 小时就断了或停了：补走剩下的时间，至少读一次停手线。"""
        if self.pilot or not (last := self.state.get("round")):
            return
        self.members = sorted({self.phase_of(op) for op in last["ops"]} & self.orders_of.keys())
        self.state["timing"] = [*self.state["timing"][-49:], {"batch": last["batch"], "at": now_iso(), "frames": 0}]
        with self.batch_lock(last["batch"], self.revision):
            self.start_clock()
            self.may_run()
            self.read_city()
            if found := self.stop_lines():
                raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
            left = (last["frame"] - self.frame) / FPH + bc.AFTER_BATCH_H
            if 0.05 < left <= bc.AFTER_BATCH_H:
                self.advance(left, f"第 {last['batch']} 批上次没看完停手线，再走 {left:.1f} 游戏小时")
        del self.state["round"]

    def wrap_up(self) -> dict[str, Any]:
        self.finish_watch()
        rows = self.frames()
        recorded = [r for r in rows if r["state"] == "已划"]
        done = len(recorded)
        unverified = sum("zone_readback" in r for r in recorded)
        accounting = f"已记账 {done}/{len(rows)} 框，其中 {unverified} 框未通过整框格面验收，勿重发整框"
        if done == len(rows):
            return {"code": "LIST_DONE", "reason": accounting if unverified else f"{done} 框都划好了"}
        why = Counter(r["code"] for r in rows if r["state"] != "已划")
        text = "、".join(f"{code} {count} 框" for code, count in why.most_common())
        summary = accounting if unverified else f"划好 {done}/{len(rows)} 框"
        return {"code": "LIST_PARTIAL" if self.sent_ops or done else "NOTHING_TO_SEND", "reason": f"{summary}，没放的：{text}"}

    def need_people(self, now: check_table.Now) -> pe.Halt:
        if any(i["metric"] == check_table.RESOURCES for i in self.look):
            self.verdicts.ask(now.zones, {now.batch: now.rects})
        errors = f"；{'；'.join(self.verdicts.errors)}" if self.verdicts and self.verdicts.errors else ""
        return pe.Halt("NEEDS_MANUAL_CHECK", self.verdict_instructions(now, self.look[0]["metric"])
                       + "。待核：" + "；".join(f"{i['name']}（{i['metric']}，看{i['where']}）：{i['why']}" for i in self.look) + errors)

    def verdict_instructions(self, now: check_table.Now, metric: str) -> str:
        path = self.plan_path.with_name(self.proposal + "-verdicts.json")
        row = {"metric": metric, "revision": str(now.revision), "snapshot_id": now.snapshot_id, "conclusion": "未核",
               "basis": "", "checked_by": "", "proxy": False}
        empty = json.dumps({"save_id": now.save_id, "items": []}, ensure_ascii=False, separators=(",", ":"))
        return (f"在 {path.name} 的 items 逐项添加。文件格式 {empty}。"
                "按实况改为「已确认」或「异常」，填实际面板依据和核对人，代核写 proxy=true。"
                f"模板 {json.dumps(row, ensure_ascii=False, separators=(',', ':'))}")

    def past_until(self) -> bool:
        if self.until is None or not self.seen:
            return False
        kept = self.state.get("until")
        if self.until_frame is None and kept and kept["clock"] == self.until and kept["frame"] - self.seen["frame"] <= check_table.DAY_FRAMES:
            self.until_frame, self.until_kept = kept["frame"], True  # 中断或停工后照原样再跑：仍按上次定的时刻，不顺延一天
        if self.until_frame is None:
            clock = re.search(r"[ T](\d{1,2}):(\d{2})", str(self.seen["game_time"]))
            if not clock:
                raise pe.Halt("BRIDGE_READ_FAILED", f"游戏时间认不出：{self.seen['game_time']}，没法按 --until 停")
            want = [int(v) for v in self.until.split(":")]
            minutes = ((want[0] - int(clock[1])) * 60 + want[1] - int(clock[2])) % (24 * 60) or 24 * 60  # 正好是这个钟点，按下一次算
            self.until_frame = self.seen["frame"] + round(minutes / 60 * FPH)
            self.state["until"] = {"clock": self.until, "frame": self.until_frame}
            self.save_state()
        return max(self.frame, self.seen["frame"]) >= self.until_frame  # 刚开跑时 self.frame 还是快照的时刻

    # -------------------------------------------------- 锁、时钟、读数

    @contextmanager
    def batch_lock(self, no: str, revision: int, run_id: str | None = None) -> Iterator[str]:
        self.who.update(revision=revision, wo_id=f"{self.proposal}-zones-{self.zones_path.stem}-{no}", run_id=run_id or self.run_id())
        self.state["revision"] = self.revision = revision
        with self.locked(self.who) as token:
            yield token

    @contextmanager
    def timed(self, what: str) -> Iterator[None]:
        started = time.monotonic()
        try:
            yield
        finally:
            spent = self.state["timing"][-1]
            spent[what] = round(spent.get(what, 0) + time.monotonic() - started, 2)

    def tell(self, what: str, *, force: bool = True) -> None:
        """进度每 30 秒写一次，别的会话看得出有没有卡住。"""
        if not force and time.monotonic() - self.told < PROGRESS_S:
            return
        self.told = time.monotonic()
        self.home.mkdir(parents=True, exist_ok=True)
        text = f"{what} | 这次已划 {len(self.sent_ops)} 框 {self.sent_ha.normalize():f} ha"
        (self.home / "progress.txt").write_text(f"{now_iso()}\n{text}\n", encoding="utf-8")
        print(text, file=sys.stderr, flush=True)

    def progress(self, what: str) -> None:
        self.tell(what)

    def member_like(self, phase: int) -> dict[str, Any]:
        return {"approval": str(self.approval_path), "phase": phase, "proposal_id": self.proposal,
                "save_id": self.who["save_id"], "synthetic": self.who["synthetic"]}

    def lines(self, phase: int) -> dict[str, Any]:
        order = self.orders_of.get(phase)
        return pe._stop_lines(self.plan, phase, pe._written_lines(order) if order else {}, jam_tolerance.of_order(self.member_like(phase)))

    def caps(self, seen: dict[str, Any]) -> tuple[int, int | None]:
        """放量时容许几处瓶颈：各期取最严的；有一期没有市长容许条件，就按没有算。"""
        base = [max(0, min(self.rules.get("bottlenecks_max", 0), self.lines(no)["bottlenecks_min"] - 1)) for no in self.members]
        given = [jam_tolerance.of_order(self.member_like(no)) for no in self.members]
        tolerated = [jam_tolerance.cap(t, seen["population_with_move_in"]) if t else None for t in given]
        return min(base), None if None in tolerated else min(tolerated)

    def read_city(self, source: str = "运行中现场读数") -> dict[str, Any]:
        """读一次数，存下来写回执。放量条件由 stop_lines 喂。"""
        self.frame = pe._game_state(self.bridge, self.who)["simulation"]["frameIndex"]
        self.witness(self.frame)
        if self.pilot:
            stops, vehicles = self.pilot_native_stops(self.bridge.read, self.frame, live=True)
            reading = pe._city_readings(self.bridge, vehicles=vehicles, outages=stops)
        else:
            reading = pe._city_readings(self.bridge)
        self.seen = {**reading, "frame": self.frame}
        self.reading0 = self.reading0 or self.seen
        self.immediate_stop(self.seen, source)
        self.jobless()  # 失业率超线持续多久要连着读
        self.past_until()
        return self.seen

    def immediate_stop(self, seen: dict[str, Any], source: str) -> None:
        """显式开启时，在第一次确认死锁或生命线超限的读数上停住。"""
        if not self.stop_on_deadlock:
            return
        if self.first_stop is None:
            found = []
            count = seen.get("deadlocks")
            if type(count) is int and count > 0:
                found.append(f"死锁 {count}，停手线 0" + pe._deadlock_text(seen))
            phases = self.members or sorted(set(self.phase_no.values()))
            lines = [self.lines(phase) for phase in phases] or [pe.GROWTH_STOP_LINES]
            for key, label in (("no_water", "缺水建筑"), ("sewage_backup", "污水倒灌建筑"), ("no_power", "缺电建筑")):
                limit = 0 if self.pilot else min(line[f"{key}_max"] for line in lines)
                value = seen.get(key)
                if type(value) is int and value > limit:
                    found.append(f"{label} {value}，停手线 {limit}")
            if not found:
                return
            self.first_stop = {"reasons": found, "source": source,
                               "last": {**self.brief(seen), "frame": seen["frame"], "at": seen.get("at")}}
            try:
                self.pause_for_immediate_stop()
            except (pe.Halt, sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
                self.first_stop["pause_error"] = str(exc)
        raise pe.Halt("STOP_LINE", self.first_stop)

    def usable_growth_order(self, order: dict[str, Any]) -> bool:
        return order["revision"] >= self.growth_floor and all(order[key] == self.who[key] for key in ("save_id", "synthetic"))

    def growth_evidence_blocks(self) -> dict[str, tuple[str, str]]:
        """已划或已推进、且没有全城实测起点可恢复的期，暂停放本期的框。"""
        blocked = {}
        for phase, order in self.orders_of.items():
            if (not self.usable_growth_order(order) or self.lines(phase)["population_add_max"] is None
                    or pe._city_growth_seed(order) or pe._city_growth_may_start(order)):
                continue
            blocked[phase] = ("POPULATION_BASE_UNVERIFIED", "本期已放地或已推进，缺少开工时的全城含迁入人口记录")
        return {op: blocked[phase] for op, phase in self.phase_no.items() if phase in blocked
                and (self.order_state(op) or {}).get("state") != "ok"}

    def breaches(self, seen: dict[str, Any]) -> list[str]:
        """按本批各期的停手线核一次读数。"""
        found: dict[str, list[int]] = {}
        for phase in self.members:
            lines, order, base = self.lines(phase), self.orders_of.get(phase), {}
            if lines["population_add_max"] is not None and order and self.usable_growth_order(order) and pe._city_growth_seed(order):
                base = self.growth(phase, order, seen)
            else:
                lines["population_add_max"] = None  # 这一期还没放过，没有开工人口可比
            streak = self.state["streaks"].setdefault(str(phase), list((order or {}).get("bottleneck_streak", [])))
            for why in pe._breaches(seen, base, lines, streak):
                found.setdefault(why, []).append(phase)
        return [why if len(phases) == len(self.members) else f"第 {'、'.join(map(str, phases))} 期：{why}" for why, phases in found.items()]

    def stop_lines(self) -> list[str]:
        """按停手线核刚读的数，再喂给放量条件。只有死锁一条时什么都不建，走约 10 游戏分钟再读一次；走过的帧接到 self.frame，
        放量条件只算散了以后那次。"""
        if self.stop_on_deadlock:
            self.immediate_stop(self.seen, "运行中现场读数")
            found = self.breaches(self.seen)
        else:
            self.seen, found = deadlock_recheck.watch(
                self.seen, self.breaches,
                pe._recheck_gear(self.bridge, self.who, self.rechecks, [], self.save_state, bc.SIM_PARAMS), self.why_waiting)
            if self.seen["frame"] != self.frame:
                self.frame = self.seen["frame"]
                self.witness(self.frame)
            self.note_deadlocks({"phase": "、".join(map(str, self.members)) or "—"})
        if self.gate and self.members and self.fed != (self.gate, self.frame):
            self.fed = self.gate, self.frame
            self.gate_open = self.gate.feed(self.seen, self.frame, self.rules, self.homes, *self.caps(self.seen))
        return found

    def why_waiting(self) -> str | None:
        """重读死锁前，城市现在能不能走。"""
        if strays := self.strays():
            return f"有 {len(strays)} 框已发、还没对清账"
        try:
            self.may_run()
        except pe.Halt as halt:
            return str(halt.reason)
        return None

    def growth(self, phase: int, order: dict[str, Any], seen: dict[str, Any]) -> dict[str, Any]:
        """用本期工单开工以来的全城人口增量（含迁入中）核停手线。"""
        before = order.get(pe.CITY_GROWTH_BASE)
        base = pe._keep_city_growth(order, seen)
        if not self.background and order.get(pe.CITY_GROWTH_BASE) != before:
            pe._save(self.order_path(phase), order)
        return base

    def keep_growth(self, before: dict[int, Any]) -> None:
        """编单写完后，把期间读到的较低人口基线补到同一存档的磁盘工单。"""
        for phase, original in before.items():
            prior = self.orders_of[phase]
            base = prior.get(pe.CITY_GROWTH_BASE)
            if base == original or prior["revision"] < self.floor():
                continue
            path = self.order_path(phase)
            order = load_json(str(path))
            if all(order[key] == prior[key] for key in ("save_id", "synthetic", "wo_id")):
                stored = order.get(pe.CITY_GROWTH_BASE)
                pe._keep_city_growth(order, {"population_with_move_in": base["population"]}, start=True)
                if order.get(pe.CITY_GROWTH_BASE) != stored:
                    pe._save(path, order)

    def advance(self, hours: float, what: str) -> None:
        """放开走 hours 游戏小时，每小时停下读一次停手线。"""
        if self.pilot:
            raise pe.Halt("PILOT_SCENE", "试放不推进模拟；须独立取得符合原时间窗的现场读数")
        self.tell(what)
        before = self.frame
        clock = {"start_frame": before, "target_frame": before + int(hours * FPH)}

        def watch() -> list[str]:
            seen = self.read_city(what)
            self.tell(f"{what}（游戏时间 {seen['game_time']}）", force=False)
            return self.stop_lines()

        def go() -> dict[str, Any]:
            try:
                return {"code": "OK", "found": pe._advance(self.bridge, self.who, clock, pe.GROWTH_SEGMENT_H, lambda: False, watch, bc.SIM_PARAMS, list_recheck=True)[1]}
            except pe.Halt as halt:
                return {"code": halt.code, "reason": halt.reason}
        with self.timed("走游戏"):
            done = self.unheld(go)
        self.keep_popups()
        if done["code"] != "OK":
            raise pe.Halt(done["code"], done["reason"])
        self.sync()
        if done["found"]:
            raise pe.Halt("STOP_LINE", {"reasons": done["found"], "last": self.brief(self.seen)})
        self.observed_frame = self.frame if self.frame > before and self.seen["frame"] == self.frame else None

    def keep_popups(self) -> None:
        """这次关掉的弹窗记进状态，记过的不再记。"""
        fresh, self.popups_noted = self.bridge.popups[self.popups_noted:], len(self.bridge.popups)
        self.note_popups({"popups": fresh})

    @staticmethod
    def brief(seen: dict[str, Any]) -> dict[str, Any]:
        return {k: seen.get(k) for k in ("game_time", "population_with_move_in", "bottlenecks", "deadlocks", "deadlock_places", "driving_vehicles",
                                         "stopped_vehicles", "no_water", "sewage_backup", "no_power")}

    # -------------------------------------------------- 一轮

    @staticmethod
    def fresh(taken: int, frame: int) -> bool:
        return 0 <= frame - taken <= AUDIT_FRESH_H * FPH

    def review_context(self, no: str, chosen: list[dict[str, Any]]) -> dict[str, Any]:
        orders = [self.order_path(phase) for phase in sorted({self.phase_no[s["op_id"]] for s in chosen})]
        return {"save_id": self.who["save_id"], "synthetic": self.who["synthetic"], "revision": self.revision, "batch": no,
                "ops": [s["op_id"] for s in chosen], "papers": self.papers(),
                "list": hashlib.sha256(self.zones_path.read_bytes()).hexdigest(),
                "orders": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None for p in orders}}

    def review_snapshot(self, pending: dict[str, Any], no: str, chosen: list[dict[str, Any]]) -> dict[str, Any] | None:
        if (not self.fresh(pending["frame"], self.seen["frame"]) or pending["context"] != self.review_context(no, chosen)
                or pending["gate"]["released_at"] != self.state.get("released_at")):
            return None
        snapshot = load_json(str(self.raw))
        who = identity_of(snapshot)
        identity = {k: who[k] for k in ("save_id", "synthetic", "revision", "run_id")}
        if identity != pending["snapshot_identity"]:
            return None
        if self.revision != int(who["revision"]) or check_table.snapshot_id(snapshot) != pending["snapshot_id"]:
            return None
        return snapshot

    def stop_for_review(self, no: str, chosen: list[dict[str, Any]], review: _ManualReview) -> None:
        snapshot, now, self.look, failed = review
        gate, who = self.gate, identity_of(snapshot)
        self.state["manual_wait"] = {
            "context": self.review_context(no, chosen), "frame": self.taken_frame, "snapshot_id": now.snapshot_id,
            "snapshot_identity": {k: who[k] for k in ("save_id", "synthetic", "run_id", "revision")},
            "layout": self.layout, "run_id": self.who["run_id"], "wo_id": self.who["wo_id"], "failed": failed,
            "metrics": self.look,
            "gate": {"start": gate.start, "released_at": gate.released_at, "noon": gate.noon,
                     "ok_from": gate.ok_from, "stuck": list(gate.stuck.items())},
        }
        # 记下提出人工请求的现场时刻，后来写入的结论从这一刻计算有效期。
        self.verdicts.absorb(now, (self.frame, str(self.seen["game_time"])))
        self.save_state()
        raise self.need_people(now)

    def resume_gate(self, data: dict[str, Any]) -> None:
        gate = bc.ReleaseGate(data["start"], data["released_at"])
        gate.noon, gate.ok_from, gate.stuck = data["noon"], data["ok_from"], dict(data["stuck"])
        self.gate, self.gate_open = gate, False

    def round(self, no: str, steps: list[dict[str, Any]]) -> None:
        """放一轮：steps 是这一批还没放的，按批准的每批上限取前面一截。"""
        layout = None
        refresh_review = False
        for attempt in range(4):
            self.release()
            self.judge_phases()
            steps = self.pending_steps(steps)
            if not steps:
                return
            if not (chosen := self.take_round(steps)):
                return
            pending = self.state.get("manual_wait")
            scope = pending["context"]["ops"] if pending else []
            waiting = chosen[:len(scope)]
            snapshot = self.review_snapshot(pending, no, waiting) if waiting and [s["op_id"] for s in waiting] == scope else None
            if snapshot is not None:
                chosen = waiting
            self.members = sorted({self.phase_no[s["op_id"]] for s in chosen})
            self.homes = any(map(bc._is_housing, chosen))
            self.state["timing"] = [*self.state["timing"][-49:], {"batch": no, "at": now_iso(), "frames": len(chosen)}]
            stale, revision, run_id = self.rebuild_from(self.members, max(self.frame, self.seen["frame"]), layout)
            if self.pilot:
                if revision != self.pilot_binding["revision"] or (run_id and run_id != self.pilot_binding["run_id"]):
                    raise pe.Halt("PILOT_ORDER_STALE", "期工单身份变化；当前试放证据失效")
                run_id = self.pilot_binding["run_id"]
            if snapshot is not None:
                revision, run_id = self.revision, pending["run_id"]
            try:
                with self.batch_lock(no, revision, run_id) as token:
                    self.state.pop("manual_wait", None)
                    if snapshot is not None and (pending["wo_id"] != self.who["wo_id"] or self.review_snapshot(pending, no, chosen) is None):
                        raise _Restart("等待人工核验时快照或工单变过")
                    if self.pilot:
                        self.frame = self.pilot_binding["frame"]
                        self.pilot_sample()
                        self.gate = self.pilot_gate(self.seen)
                        self.fed = self.gate, self.frame
                    else:
                        self.start_clock()
                    summary, review = self.prepare(no, chosen, stale, pending, snapshot, refresh_review)
                    if self.pilot:
                        for s in chosen:
                            if denied := self.held.get(s["op_id"]) or self.state["skips"].get(s["op_id"]):
                                raise pe.Halt(*denied)
                    if self.pilot or review is not None or self.pending_steps(chosen):
                        self.wait_gate(no)
                    if review is not None and snapshot is None and not refresh_review and self.frame - self.taken_frame > FPH + pe.SIM_SLACK_FRAMES:
                        # 已等到放量窗口，换一份当场采集的数据给人看，保留这一轮的合格读数。
                        refresh_review = True
                        raise _Restart("放量条件已满足，重新采集留足人工核验时间")
                    if not self.fresh(self.taken_frame, self.frame):
                        raise _Restart("等放量条件等久了，体检旧了")
                    if review is not None:
                        self.same_layout()
                        self.stop_for_review(no, chosen, review)
                    self.send_round(no, chosen, summary, token)
                return
            except _Restart as again:
                if self.pilot:
                    raise pe.Halt("PILOT_SCENE", again.why) from again
                self.revision = again.revision or self.revision
                layout = again.layout
                self.tell(f"第 {no} 批：{again.why}，重来")
        raise pe.Halt("LAYOUT_CHANGED", "连着四次都发现前提变了，已发的都对过账，剩下的没有发")

    def take_round(self, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        first = bc.zone_batches(steps, self.rules.get("batch_ha"), self.rules.get("housing_ha"), office_last=False)[0]
        if self.max_ha is None:
            return first
        out, total = [], self.sent_ha
        for s in first:
            area = _budget_area(s)
            if total + area > self.max_ha:
                break
            out.append(s)
            total += area
        return out

    def start_clock(self) -> None:
        """停下游戏，核对没有读回旧档。"""
        sim = self.pause_for_work(self.who)
        self.frame, last = sim["frameIndex"], self.state.get("last_frame", 0)
        state = pe._game_state(self.bridge, self.who)
        self.witness(self.frame)
        sent = max((s["result"].get("sent_frame", 0) for order in self.orders_of.values() for s in order["steps"]
                    if s["result"].get("sent_revision", 0) >= self.since), default=0)
        if self.frame < (known := max(last, sent, self.raw_frame)):
            raise pe.Halt("SAVE_ROLLED_BACK", f"游戏帧号 {self.frame} 比快照和上次做到的 {known} 还小，说明读回了旧档（{state.get('cityName')}）")
        self.state["last_frame"] = self.frame
        self.save_state()
        if self.gate is None:
            self.gate = bc.ReleaseGate(self.frame, self.state.get("released_at"))

    def read_grid(self) -> dict[str, Any]:
        """读一遍全城分区格，本批各期都用这一份。"""
        with self.timed("读格子"):
            data = self.bridge.read("/city/zoning/cells")
            self.sheet = Grid(data)
        for job in self.jobs.values():
            job.site.sheet = self.sheet
        return data

    def prepare(self, no: str, chosen: list[dict[str, Any]], stale: dict[int, str],
                pending: dict[str, Any] | None = None, saved: dict[str, Any] | None = None, refresh_review: bool = False,
                ) -> tuple[dict[str, Any], _ManualReview | None]:
        """停下采数、读格子，再放开走 1 小时；同时体检、填表、补编工单。体检没放行就接着走，最多一天。"""
        waited = 0.0
        held: dict[int, Any] = {}
        while True:
            reuse = saved is not None and not self.pilot
            if self.pilot:
                snapshot = self.pilot_world
            elif reuse:
                snapshot, saved = saved, None
                self.tell(f"第 {no} 批：核对待人工确认的快照")
                self.check_review_session(snapshot)
                live = self.live_layout()
                if None in live or live != pending["layout"] or not self.fresh(pending["frame"], self.frame):
                    raise _Restart("等待人工核验时现场布局变了或快照已过期", layout=live)
                held = {int(phase): item for phase, item in pending["failed"].items()}
                for phase, (code, reason) in held.items():
                    self.hold_phase(phase, code, reason, chosen)
                stale = {}
                self.resume_gate(pending["gate"])
            else:
                self.tell(f"第 {no} 批：停下采数")
                with self.timed("采数"):
                    # 编单沿用所持锁的身份。之后只补体检时保留新的采集编号。
                    snapshot = self.take(self.revision, run_id=self.who["run_id"] if stale else None)
            if stale:
                who = identity_of(snapshot)
                expected = {**self.who, "revision": str(self.revision)}
                if any(who[key] != expected[key] for key in ("save_id", "synthetic", "run_id", "revision")):
                    raise pe.Halt("LOCK_MISMATCH", "编单快照和清单批次的存档、run_id 或 revision 不符")
            if self.stop_on_deadlock and not reuse:
                taken = snapshot["state"]["simulation"]["frameIndex"]
                self.immediate_stop({**pe._city_readings(_SnapshotBridge(snapshot)), "frame": taken}, "本轮刚采的快照")
            if (strays := self.strays()) and not self.idle():
                raise pe.Halt("STEP_UNKNOWN", f"上次发出的 {len(strays)} 框还没做完，桥工具一直没有空闲")
            cells = self.read_grid()
            self.taken_frame = snapshot["state"]["simulation"]["frameIndex"]
            layout = [check_table.roads_digest(snapshot), check_table.facilities_digest(snapshot)]
            active = [phase for phase in self.members if phase not in held]
            changed, revision, _ = self.rebuild_from(active, self.frame if reuse else self.taken_frame, layout)
            if not waited and changed and (not stale or revision > self.revision):
                raise _Restart(f"第 {'、'.join(map(str, changed))} 期工单要重编（{next(iter(changed.values()))}），revision 用 {revision}",
                               revision, layout=layout)
            if not reuse and not self.pilot:
                self.keep(snapshot)
            pe._save(self.shared / "cells.json", {**{k: self.who[k] for k in ("save_id", "synthetic")}, **cells, "frame": self.frame if reuse else self.taken_frame})
            self.sort_frames(chosen)
            for phase in self.members:  # 工单记的批准文件可能换了名：内容开头已核过，路径以这次给的为准
                if (order := self.orders_of.get(phase)) and phase not in stale and order["approval"] != str(self.approval_path):
                    order["approval"] = str(self.approval_path)
                    pe._save(self.order_path(phase), order)
                self.site_of(phase)
            whole = self.pending_steps(dict(self.batches)[no])  # 拆成几轮放的也按整批看，免得每轮都来问一次
            now = self.conditions(snapshot, cells, no, whole, self.since)
            self.audit_snapshot = now.snapshot_id
            self.verdicts = self.load_verdicts(snapshot=snapshot)
            self.verdicts.absorb(now, (self.frame, str(self.seen["game_time"])))
            now = now._replace(frame=max(now.frame, self.frame))
            filler = check_table.Filler(snapshot, now, self.verdicts, str(self.mode), self.unmatched, len(self.state["last_ok"]))

            def heavy() -> tuple[dict[str, Any], dict[int, tuple[str, Any]], tuple[str, dict[int, tuple[Any, Any]]]]:
                with self.timed("体检"):
                    summary = self.audit(snapshot, self.revision, filler)
                if filler.table:
                    dump_json(filler.table, str(self.home / f"manual-check-rev{self.revision}.json"))
                with self.timed("核道路骨架"):
                    failed = {phase: (halt.code, halt.reason) for phase, halt in
                              pe.check_zoning_roads(self.plan, snapshot, active, approval=self.approval,
                                                    order_folder=self.orders, revision_floor=self.floor()).items()}
                with self.timed("编单"):
                    if compile_now := stale.keys() - failed.keys():
                        failed.update(compile_phases(self.plan_path, self.approval_path, sorted(compile_now), snapshot))
                        compiled_sha = city_plan._snapshot_sha256(snapshot)
                        for phase in compile_now - failed.keys():  # 重编把划好的也清回待办，趁还没人停下先认回来
                            order = load_json(str(self.order_path(phase)))
                            self.check_batch_order(phase, order)
                            if order["snapshot_sha256"] != compiled_sha:
                                raise pe.Halt("LOCK_MISMATCH", f"第 {phase} 期工单的快照指纹与本轮编单快照不符")
                            self.match_sheet(order)
                    papers, checked = self.papers(), {}
                    for phase in self.members:  # 离线核对也在这时做，发送前只看文件变没变
                        if phase not in failed and phase not in held:
                            try:
                                checked[phase] = pe._check_order(load_json(str(self.order_path(phase))))
                            except pe.Halt as halt:
                                failed[phase] = halt.code, halt.reason
                return summary, failed, (papers, checked)

            self.may_run()
            already_sampled = reuse or refresh_review and self.gate_open
            if already_sampled:
                self.read_city()
                if found := self.stop_lines():
                    raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
            growth_before = {phase: self.orders_of[phase].get(pe.CITY_GROWTH_BASE) for phase in self.orders_of.keys() & set(self.members)}
            self.background = True
            try:
                if self.pilot:
                    summary, failed, self.checked = heavy()
                    self.pilot_sample()
                elif already_sampled:
                    # 上次已走、已记时序。按原速度等本次 full 做完，再现读一次停手线。
                    if self.hold.was_running:
                        self.hold.restore()
                    try:
                        summary, failed, self.checked = heavy()
                    finally:
                        self.hold.pause()
                    if reuse:
                        self.check_review_session(snapshot)
                    self.read_city()
                    if found := self.stop_lines():
                        raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
                else:
                    with ThreadPoolExecutor(1) as pool:  # 体检、编单不碰游戏，和游戏走 1 小时并行
                        job = pool.submit(heavy)
                        self.advance(1.0, f"第 {no} 批：走 1 游戏小时，同时体检" + (f"、编 {len(stale)} 期工单" if stale else ""))
                        self.tell(f"第 {no} 批：等体检" + ("和编单" if stale else ""))
                        summary, failed, self.checked = job.result()
            finally:
                self.background = False
                self.keep_growth(growth_before)
            for phase in self.orders_of.keys() & (set(active) - stale.keys()):
                pe._save(self.order_path(phase), self.orders_of[phase])
            if not already_sampled:
                waited += 1.0
            refresh_review = False
            self.mode = summary.get("mode")
            self.check_mode(summary)
            for phase, (code, reason) in failed.items():
                self.hold_phase(phase, code, reason, chosen)
            held.update(failed)
            for phase in stale.keys() - failed.keys():
                order = self.orders_of[phase] = load_json(str(self.order_path(phase)))
                self.index.clear()
                self.state["layouts"][str(phase)] = {**{key: order[key] for key in ("run_id", "revision", "compiled_at", "snapshot_sha256")},
                                                       "layout": layout}
            stale = {}
            self.save_state()
            self.layout = layout
            if not self.pending_steps(chosen):
                return summary, None
            if not self.pilot_retest and self.pilot_scope_candidate(summary):
                return summary, None
            if filler.missing:
                return summary, _ManualReview(snapshot, now, filler.missing, held)
            red = [p for p in self.members if not self.healthy(jam_tolerance.narrow(summary, self.member_like(p)))]
            if len(red) < len(self.members):
                if waited > 1 and changed:
                    raise _Restart(f"等体检放行期间工单要重编（{next(iter(changed.values()))}）", revision, layout=layout)
                for phase in red:
                    self.hold_phase(phase, "AUDIT_BLOCKED", pe._why_blocked(jam_tolerance.narrow(summary, self.member_like(phase))), chosen)
                return summary, None
            if self.pilot or waited >= bc.AUDIT_WAIT_H:
                raise pe.Halt("AUDIT_BLOCKED", pe._why_blocked(jam_tolerance.narrow(summary, self.member_like(self.members[0]))))
            self.tell(f"第 {no} 批：体检没放行，重采再检")

    def check_review_session(self, snapshot: dict[str, Any]) -> None:
        """能读到加载会话时，识别同城同帧重新读档。"""
        session = snapshot["state"].get("session")
        if session and pe._game_state(self.bridge, self.who).get("session") != session:
            raise _Restart("等待人工核验时游戏加载过存档")

    def papers(self) -> str:
        """方案、批准和会诊记录这三份文件的指纹。"""
        files = (self.plan_path, self.approval_path, consultation.record_path(self.plan, self.plan_path))
        return hashlib.sha256(b"".join(hashlib.sha256(f.read_bytes() if f.is_file() else b"").digest() for f in files)).hexdigest()

    def hold_phase(self, phase: int, code: str, reason: Any, chosen: list[dict[str, Any]]) -> None:
        self.state["skips"].update({s["op_id"]: [code, _reason_text(reason)] for s in chosen if self.phase_no[s["op_id"]] == phase})

    def sort_frames(self, chosen: list[dict[str, Any]]) -> None:
        """划不出格的框不发，先挑出来；各期工单先按格子对清。"""
        for order in self.orders_of.values():
            self.match_sheet(order)
        for s in chosen:
            if (self.order_state(s["op_id"]) or {}).get("state") not in ("ok", "sent", "unknown") and not self.sheet.inside(s["expect"]["rect"]):
                self.state["skips"][s["op_id"]] = ["NOTHING_GENERATED", "框里没有可划的格子：旁边没有路，或被路和设施占了"]
        checked = {s["op_id"]: s for order in self.orders_of.values() for s in order["steps"] if s["op_id"] in set(self.state["last_ok"])}
        self.unmatched = [op for op, s in checked.items() if s["state"] == "ok" and self.on_sheet(s) == "missing"]

    def strays(self) -> list[dict[str, Any]]:
        """发出去还没对上账的框，不限这张清单。"""
        return [s for order in self.orders_of.values() for s in order["steps"] if s["expect"]["kind"] == "zone" and s["state"] in ("sent", "unknown")]

    def match_sheet(self, order: dict[str, Any]) -> None:
        """按整批的格子把一期工单里的划区步骤对清，不限这张清单。发出过没了结的要在桥工具空闲后读的格子上对。

        格子已经是这种分区的认成已划（重编后回到待办，或别的命令划过）；发出过、格子没变的退回待办，留着 was_sent。
        """
        changed = False
        resolved = []
        for step in order["steps"]:
            if step["expect"]["kind"] != "zone":
                continue
            loose = step["state"] in ("sent", "unknown")
            fenced = zp.isolated_zone_fenced(bridge_guard.DEFAULT_LOCK_PATH, order, self.proposal, step)
            if not (fenced or loose or step["state"] == "pending" and (pe._was_sent(step) or step["op_id"] in self.phase_no)):
                continue
            found = self.on_sheet(step, order["phase"])
            if fenced and (found != "built" or not step["result"].get("placement_definition_readback")):
                step.update(state="unknown", was_sent=True)
                self.state.setdefault("skips", {})[step["op_id"]] = (
                    "STEP_UNKNOWN", "原生隔离划区仍待独立对账，禁止重发")
                changed = True
                continue
            if found == "built":
                if fenced:
                    resolved.append(step)
                step["state"], changed = "ok", True
                step["result"].pop("blocked", None)
                step.pop("was_built", None)
            elif loose or found == "missing" and "was_built" in step:
                step.update(state="pending", was_sent=True)
                step.pop("was_built", None)
                changed = True
        if changed:
            pe._save(self.order_path(order["phase"]), order)
        for step in resolved:
            if not bridge_guard.complete_isolated_zone(order, step, read=self.bridge.read, lock_order=self.who):
                step.update(state="unknown", was_sent=True)
                pe._save(self.order_path(order["phase"]), order)
                raise pe.Halt("STEP_UNKNOWN", "原生隔离划区仍待独立对账，禁止重发")

    def idle(self) -> bool:
        return pe._Run.tools_idle(self)  # 只用到 bridge

    def site_of(self, phase: int, *, verify_grid: Grid | None = None) -> _ListSite:
        """这一期的现场核对。更晚分期退过区的框当场读好，后台对账时就不用再碰桥。"""
        if phase not in self.sites or verify_grid is not None:
            site = self.sites[phase] = _ListSite(self.bridge, {**self.who, "plan": str(self.plan_path), "proposal_id": self.proposal, "phase": phase,
                                                                "neighbours": [], "steps": []}, self.plan,
                                                self.state.setdefault("incomplete_zone_readbacks", {}))
            site.verify_grid = verify_grid
            if site.dezoned is None:
                site.dezoned = []
                for step in site.later_changes(("dezone",)):
                    rect = step["expect"]["rect"]
                    if verify_grid is None:
                        site.dezoned.append(rect)
                        continue
                    sent_frame, sent_revision = (step["result"].get(key) for key in ("sent_frame", "sent_revision"))
                    if (step["state"] != "ok" or type(sent_frame) is not int or not 0 <= sent_frame <= self.frame
                            or type(sent_revision) is not int or not max(1, self.growth_floor) <= sent_revision <= self.revision):
                        site.unverified_dezones.append(rect)
                    elif site._dezone(step, step["expect"]) == "built":
                        site.dezoned.append(rect)
        return self.sites[phase]

    def on_sheet(self, step: dict[str, Any], phase: int | None = None) -> str:
        """按整批的格子看一框划上没有，口径和逐框回读相同。"""
        site = self.site_of(phase or self.phase_of(step["op_id"]))
        site.sheet = self.sheet
        return site._zone(step, step["expect"])

    def recent_zones(self, snapshot: dict[str, Any]) -> None:
        """从各期工单认出最近放过的地：间隔、学位和已划用地对账都从这里算，别的命令放的也算。"""
        floor, rows, taken = self.floor(), [], max(snapshot["state"]["simulation"]["frameIndex"], self.state.get("last_frame", 0))
        for path in self.orders.glob(f"{self.proposal}-p*.json"):
            if path.stem.removeprefix(f"{self.proposal}-p").isdecimal():
                order = load_json(str(path))
                if (order["save_id"], order["synthetic"]) == (self.who["save_id"], self.who["synthetic"]) and order["revision"] >= floor:
                    self.orders_of.setdefault(order["phase"], order)
                    rows += [s for s in order["steps"] if s["expect"]["kind"] == "zone" and s["state"] == "ok"
                             and (s["result"].get("sent_frame") or math.inf) <= taken]
        if not rows:
            self.unmatched = []
            return
        newest = max(s["result"]["sent_frame"] for s in rows)
        self.state["released_at"] = max(newest, self.state.get("released_at") or 0)
        self.state["last_ok"] = [s["op_id"] for s in rows if newest - s["result"]["sent_frame"] <= FPH]
        seats = self.state.setdefault("school_pending", {})
        population, eligible = (snapshot.get("city_overview") or {}).get("population"), next(
            (r.get("eligible") for r in (city_facts.sections(snapshot).get("education") or {}).get("levels") or [] if r.get("level") == "elementary"), None)
        if population and city_facts._num(eligible):
            for s in filter(bc._is_housing, rows):
                if newest - s["result"]["sent_frame"] < bc.SCHOOL_FILL_H * FPH and (count := self.students(s, eligible / population)) is not None:
                    seats.setdefault(s["op_id"], [s["result"]["sent_frame"], count])

    def may_run(self) -> None:
        """放开前看各期有没有半截工程：没了结的道路设施、拆了没还的、只建了一半的快速路组。"""
        for phase, order in self.orders_of.items():
            loose = [s["op_id"] for s in order["steps"] if s["expect"]["kind"] not in ("zone", "sim", "checkpoint") and s["state"] in ("sent", "unknown")]
            if loose:
                raise pe.Halt("STEP_UNKNOWN", f"第 {phase} 期还有没了结的 {'、'.join(loose[:5])}，先用原来的命令把它做完再放地")
            if order.get("restore") or "lines_before" in order:
                pe._require_restored(pe._Site(self.bridge, order), order)

    def wait_gate(self, no: str) -> None:
        """等车流、间隔和钟点都够。等待时放开走，每小时读停手线。"""
        while not self.gate_open:
            if self.pilot:
                raise pe.Halt("RELEASE_WAIT", self.waiting_for())
            if self.past_until():
                raise pe.Halt("UNTIL_REACHED", f"游戏时间 {self.seen['game_time']}，--until {self.until}；在等：{self.waiting_for()}")
            waited = (self.frame - self.gate.due(self.rules)) / FPH
            if waited >= bc.RELEASE_WAIT_H:
                raise pe.Halt("RELEASE_WAIT", {"waited_hours": round(waited, 1), "not_met": self.gate.refused, "lines": self.gate.lines, "last": self.brief(self.seen),
                                               "message": f"等了 {waited:.0f} 游戏小时，还差：{self.waiting_for()}"})
            self.advance(1.0, f"第 {no} 批：等{self.waiting_for()}，最多再等 {bc.RELEASE_WAIT_H - waited:.0f} 游戏小时")

    def waiting_for(self) -> str:
        if self.gate.refused:
            seen, lines = self.seen, self.gate.lines
            return (f"{'、'.join(self.gate.refused)}降到线内（行驶 {seen['driving_vehicles']}/{lines['driving_vehicles_max']:g}、"
                    f"瓶颈 {seen['bottlenecks']}、死锁 {seen['deadlocks']}）")
        if self.gate.closed:
            return "19 点以后" if self.rules.get("evening_only") else "8 点以后（没有市长准许夜里放住宅的原话）"
        return "第二次合格读数或两批间隔"

    # -------------------------------------------------- 发送

    def live_layout(self) -> list[str | None]:
        """现场的路和设施指纹。"""
        fetch = partial(capture_snapshot.guarded_fetch, role=bridge_guard.WRITER_ROLE, lock_token=self.bridge.token)
        try:
            live = capture_snapshot.layout(fetch)
        except (capture_snapshot.CaptureError, capture_snapshot.BridgeUnavailable) as exc:
            raise pe.Halt("BRIDGE_READ_FAILED", f"发送前没读全现场的路和设施：{exc}") from exc
        return [check_table.roads_digest(live), check_table.facilities_digest(live)]

    def choose(self, no: str, chosen: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """去掉眼下不能放的：划不出格、期被挡、失业率超线、学位不够、人口上限不够。"""
        self.state["skips"].update(self.growth_evidence_blocks())
        batch = [s for s in chosen if s["op_id"] not in self.state["skips"] and s["op_id"] not in self.held and self.order_state(s["op_id"])["state"] != "ok"]
        if not self.rate_read():
            kept = [s for s in batch if not bc._is_housing(s)]
            self.skip(batch, kept, "JOBLESS_UNREAD", "失业率没读到，住宅先不放，工业商业照放")
            batch = kept
        kept = self.without_jobless_homes(0, batch)
        self.skip(batch, kept, "JOBLESS", f"失业率超过 {self.jobless_percent():g}%，住宅先不放，工业商业照放")
        kept, students = self.within_school_seats(0, batch := kept)
        self.skip(batch, kept, "SCHOOL_FULL", "小学学位不够，住宅先不放")
        over = self.over_caps(kept)
        self.state["skips"].update({op: ["POPULATION_CAP", why] for op, why in over.items()})
        kept = [s for s in kept if s["op_id"] not in over]
        self.unseated += sum(bc._is_housing(s) and s["op_id"] not in students for s in kept)
        self.state.setdefault("school_pending", {}).update({op: [self.frame, n] for op, n in students.items() if op in {s["op_id"] for s in kept}})
        return kept

    def rate_read(self) -> bool:
        return city_facts._num(self.bridge.read("/city/labor").get("unemploymentRate"))

    def jobless(self) -> bool:
        """没读到不算降到线内：超线多久接着原来的算。"""
        if self.rate_read():
            return super().jobless()
        return "jobless_since" in self.state and self.frame - self.state["jobless_since"] >= bc.JOBLESS_H * FPH

    def skip(self, before: list[dict[str, Any]], after: list[dict[str, Any]], code: str, why: str) -> None:
        left = {s["op_id"] for s in after}
        self.state["skips"].update({s["op_id"]: [code, why] for s in before if s["op_id"] not in left})

    def cap_room(self, phase: int) -> tuple[float, int, float] | None:
        """(到人口停手线还能带几个人, 上限, 已用和预留的额度)，没有上限返回 None。

        全城实测增量加上还没长楼的格子按首日密度预留的额度。
        总数至少按本期全部已划住宅的首日密度估算，覆盖已划但尚未迁入的住宅。
        """
        lines, order = self.lines(phase), self.orders_of.get(phase) or {}
        if (cap := lines["population_add_max"]) is None:
            return None
        homes = [s for s in order.get("steps", []) if s["expect"]["kind"] == "zone" and s["state"] == "ok" and bc._is_housing(s)]
        vacant = sum((self.people(s) or 0) * self.vacancy(s) for s in homes) if self.sheet else 0
        now = self.seen.get("population_with_move_in")
        base = pe._city_growth_seed(order).get("population") if order and self.usable_growth_order(order) else None
        measured = max(0, now - base) if type(now) is type(base) is int else 0
        taken = max(sum(self.people(s) or 0 for s in homes), measured + vacant)
        return cap * lines["population_ratio"] - taken, cap, taken

    def vacancy(self, step: dict[str, Any]) -> float:
        """框里还没长出楼的格占几成。"""
        cells = self.sheet.inside(step["expect"]["rect"])
        return sum(not cell[3] for cell in cells) / len(cells) if cells else 1.0

    def people(self, step: dict[str, Any]) -> float | None:
        """一框住宅首日至少带来几个人；没有实测密度的返回 None。按万倍面积估再折回，小框不被取整吃掉。"""
        zone = next((z for z in self.plan["zones"] if z["id"] == step["op_id"]), None)
        if zone is None:  # 旧方案编的工单
            return None
        guess = city_plan._estimate([(zone, bc._area_ha(step) * 1e4)], 0)
        return None if guess["unestimated_zone_ha"] else guess["population"][0] / 1e4

    def over_caps(self, steps: list[dict[str, Any]]) -> dict[str, str]:
        """按次序放，哪些住宅会让所属的期超过人口上限 → 原因。"""
        out, rooms, used = {}, {}, Counter()
        for s in filter(bc._is_housing, steps):
            phase = self.phase_no[s["op_id"]]
            if phase not in rooms:
                rooms[phase] = self.cap_room(phase)
            if rooms[phase] is None:
                continue
            room, cap, taken = rooms[phase]
            people = self.people(s)
            if people is None or round(used[phase] + people - room, 3) >= 0:
                out[s["op_id"]] = (f"第 {phase} 期人口上限 {cap}，按全城增量和住宅预留计入约 {taken:.0f} 人，到停手线还能带约 {max(0, room):.0f} 人，"
                                   "这框放不下；先放别的期，或报市长改上限")
            else:
                used[phase] += people
        return out

    def check_batch_order(self, phase: int, order: dict[str, Any]) -> None:
        """清单批次和期工单编号各自校对。普通执行器只接受同号工单锁。"""
        expected = {k: self.who[k] for k in ("save_id", "synthetic", "run_id", "revision")}
        expected.update(proposal_id=self.proposal, phase=phase, wo_id=f"{self.proposal}-p{phase}", plan_sha256=self.sha)
        if wrong := [key for key, value in expected.items() if order.get(key) != value]:
            raise pe.Halt("LOCK_MISMATCH", f"第 {phase} 期工单和清单批次的 {', '.join(wrong)} 不符")

    def ready_jobs(self, batch: list[dict[str, Any]], summary: dict[str, Any], slot: str, token: str) -> None:
        """整批开工核对一次：每期核方案、批准、扣留和成员资格，基准档只核一次。"""
        phases = sorted({self.phase_no[s["op_id"]] for s in batch})
        pe._check_lock(self.who, self.bridge)
        if token != self.bridge.token:
            raise pe.Halt("LOCK_MISMATCH", "当前分区批次的锁 token 已改变")
        saves, state = self.bridge.read("/game/saves")["saves"], pe._game_state(self.bridge, self.who)
        whole = {**self.who, "compiled_at": max(self.orders_of[p]["compiled_at"] for p in phases)}
        pe._check_baseline(whole, slot, saves)
        if state.get("session"):
            pe._check_registered(whole, slot, saves, str(bridge_guard.DEFAULT_LOCK_PATH), state["session"])
        self.jobs = {}
        if self.checked[0] != self.papers():
            raise _Restart("方案、批准或会诊记录刚改过")
        if not self.raw.is_file() or hashlib.sha256(self.raw.read_bytes()).hexdigest() != self.audit_snapshot:
            raise _Restart("体检后盘上换过快照")
        current = pe._audit_summary(self.who)
        if json.dumps(current, sort_keys=True) != json.dumps(summary, sort_keys=True):
            raise pe.Halt("AUDIT_MISMATCH", "盘上的 full 体检摘要和本轮结果不一致")
        if self.pilot:
            if not self.pilot_full_matches(current):
                raise pe.Halt("AUDIT_MISMATCH", "体检与本次试放快照的来源指纹不符")
            self.pilot_audit = current
        scoped_pilot = batch[0] if len(batch) == 1 and not self.pilot_retest and self.pilot_scope_candidate(current) else None
        pilot_tools = self.pilot_tool_baseline if self.pilot and self.pilot_uses_definition_scope() else None
        for phase in phases:
            order = self.orders_of[phase]
            plan, held = self.checked[1][phase]
            self.check_batch_order(phase, order)
            ready = pe._Ready(jam_tolerance.narrow(current, order), self.frame, plan, bool(state.get("session")), held)
            job = self.jobs[phase] = _ListRun(self.order_path(phase), order, self.bridge, ready,
                                              dispatches=self.state["dispatches"],
                                              incomplete_readbacks=self.state["incomplete_zone_readbacks"],
                                              pilot_claim=partial(self.claim_pilot, token) if self.pilot else None,
                                              scoped_pilot=scoped_pilot, pilot_tools=pilot_tools,
                                              definition_lock_order=self.who.copy(),
                                              bottlenecks_max=self.bottleneck_cap(order), housing_night=bc.night_basis(self.approval))
            job.site.sheet = self.sheet
            if lost := job.rolled_back():
                raise pe.Halt("SAVE_ROLLED_BACK", f"第 {phase} 期上次完成的 {lost} 现场已不在，可能读回了旧档")
            job.traffic = self.frame, self.seen

    def claim_pilot(self, token: str, step: dict[str, Any], params: dict[str, Any],
                    *, definition_baseline: dict | None = None) -> AbstractContextManager:
        from pilot_evidence import revalidate_live

        bound = self.pilot_binding

        def read_scene(path: str, **params: Any) -> dict:
            response = self.bridge.read(path, **params)
            if path == "/city/vehicles" and response.get("area") is None and "area" in response:
                count = (response.get("deadlocks") or {}).get("count")
                if type(count) is int and count > 0:
                    self.immediate_stop({"deadlocks": count, "frame": self.frame, "deadlock_places": pe._deadlock_places(response)},
                                        "临发送原生路口核对")
            return response

        try:
            if self.pilot_history is None:
                zp.require_unused(step)
            if (step["op_id"] != bound["step_id"] or step["route"] != "/build/zone"
                    or step["expect"] != self.batches[0][1][0]["expect"] or params != step["params"]
                    or zp.sha(self.approval_path) != bound["approval_sha256"] or zp.sha(self.zones_path) != bound["list_sha256"]
                    or zp.sha(self.raw) != self.audit_snapshot or zp.sha(self.pilot) != self.pilot_proof_sha
                    or city_plan.plan_sha256(plan_rework.expanded(city_plan.load_plan(str(self.plan_path)))) != bound["plan_sha256"]):
                raise zp.Rejected("PILOT_AUTHORITY", "发送对象、参数或批准原件已变化")
            self.pilot_sample()
            self.pilot_cells(step)
            full = pe._audit_summary(self.who)
            if full != self.pilot_audit or not self.pilot_full_matches(full):
                raise zp.Rejected("AUDIT_MISMATCH", "发送前 full 与本单采集或准备时的体检不符")
            phase = self.members[0]
            admission = None
            if self.healthy(jam_tolerance.narrow(full, self.member_like(phase))):
                revalidate_live(read_scene, self.pilot_proof, self.pilot_world)
            else:
                if self.pilot_retest or not self.pilot_scope_candidate(full):
                    raise zp.Rejected("AUDIT_BLOCKED", pe._why_blocked(full))
                admission = order_scope.admit_zone(
                    full, self.orders_of[phase], step, self.pilot_world, self.pilot_proof, read_scene,
                    binding=bound, live_edit_count=self.pilot_live_edit, history=self.pilot_history,
                    planned=self.batches[0][1][0], approval=self.approval)
            self.pilot_sample()
            if pe._audit_summary(self.who) != full:
                raise zp.Rejected("AUDIT_MISMATCH", "局部核验期间 full 体检已变化")
            if found := self.breaches(self.seen):
                raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
            gate = self.pilot_gate(self.seen)
            if not self.gate_open:
                raise zp.Rejected("RELEASE_WAIT", "临发送未达到原放量时窗或仍有其他交通超线：" + "、".join(gate.busy))
            historical = {}
            if self.pilot_history is not None:
                zp.require_pilot_step(step, self.orders_of[phase], self.batches[0][1][0], bound, self.approval,
                                      self.pilot_history, archive_root=self.plan_path.parent.parent)
                historical[zp.HISTORY_FIELD] = self.pilot_history
            details = {"baseline_slot": self.pilot_slot, "rect": step["expect"]["rect"], "zone": step["expect"]["zone"],
                       "proof_sha256": self.pilot_proof_sha, "native_send_stamp": self.pilot_scene(), **historical}
            if definition_baseline is not None:
                live_baseline = self.pilot_tool_baseline()
                if (not definitions.same_baseline(definition_baseline, live_baseline)
                        or not definitions.newer_sample(definition_baseline, live_baseline)):
                    raise zp.Rejected("PILOT_DEFINITION_SCOPE", "临发送时原生定义基线已变")
                details["definition_baseline"] = definition_baseline
            _, held = pe._check_order(self.orders_of[phase])
            if why := held.get(step["source"]):
                raise pe.Halt(pe.MAYOR_HOLD, why)
            if admission is not None or definition_baseline is not None:
                return bridge_guard._scoped_zoning_dispatch(
                    token, bound, details, full, self.plan_path, self.approval_path, self.zones_path,
                    admission=admission)
            zp.claim(self.pilot_path(), bridge_guard.DEFAULT_LOCK_PATH, token, bound, details)
            return nullcontext()
        except work_order_lock.LockError as exc:
            raise pe.Halt("PILOT_LOCK", str(exc)) from exc
        except order_scope.ScopeRejected as exc:
            if exc.code == "STOP_LINE" and isinstance(exc.reason, dict):
                stops = exc.reason["stop_lines"]
                sample = {"deadlocks": {"items": exc.reason.get("deadlock_sample")}}
                self.immediate_stop({**stops, "frame": self.frame, "deadlock_places": pe._deadlock_places(sample)},
                                    "首框局部核验原生四条停手线")
            raise pe.Halt(exc.code, exc.reason) from exc
        except ValueError as exc:
            raise pe.Halt(getattr(exc, "code", "PILOT_EVIDENCE"), str(exc)) from exc

    def send_round(self, no: str, chosen: list[dict[str, Any]], summary: dict[str, Any], token: str) -> None:
        if found := self.stop_lines():
            raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
        self.read_grid()  # 走过一小时，格子现读
        self.sort_frames(chosen)
        self.same_layout()
        batch = self.choose(no, chosen)
        if not batch:
            self.jobs = {}
            return
        self.tell(f"第 {no} 批：存基准档")
        with self.timed("存档"):
            slot = self.baseline(token, self.who)
        if self.pilot:
            self.pilot_slot = slot
            self.pilot_scene(after_save=slot)
            self.pilot_sample()
            self.same_layout()
        self.still()
        self.ready_jobs(batch, summary, slot, token)
        for phase, job in self.jobs.items():
            if self.lines(phase)["population_add_max"] is not None:
                base = pe._keep_city_growth(job.order, self.seen, start=True)
                if type(base["population"]) is int:
                    job.order.setdefault("growth_base", base)
        previous, self.state["released_at"] = self.state.get("released_at"), self.frame
        watched, self.state["round"] = self.state.get("round"), {"id": self.run_id(), "batch": no, "ops": [s["op_id"] for s in batch],
                                                                 "started_at": self.seen["game_time"], "frame": self.frame, "logged": False}
        self.save_state()
        try:
            with self.timed("发送"):
                self.send_all(no, batch)
                if self.pilot and self.pilot_path().exists():
                    if not self.idle():
                        raise pe.Halt("STEP_UNKNOWN", "试放请求已发送，桥工具未返回空闲，等待独立对账")
                    self.pilot_sample(after_send=True)
                    self.pilot_cells(batch[0], after_send=True)
                self.reconcile(batch, retry=not self.pilot)
                if self.pilot and self.pilot_path().exists():
                    self.pilot_sample(after_send=True)
                    if self.order_state(batch[0]["op_id"])["state"] != "ok":
                        job, step = self.step_of(batch[0])
                        step.update(state="unknown", was_sent=True)
                        job.save()
                        raise pe.Halt("STEP_UNKNOWN", "独立格面回读未确认划上，禁止重发")
        except (pe.Halt, bridge_guard.BridgeGuardError, sim_hold.HoldError, _Restart) as halt:
            code = getattr(halt, "code", "")
            with self.timed("对账"):  # 停在已发完的框，把它们的账对清
                if code != "STEP_UNKNOWN" and not self.pilot:
                    self.reconcile(batch, retry=False)
            sent = self.close_round(batch, watched)
            if self.pilot:
                raise
            refused, restart = code in ("ZONING_HOUR", "ZONING_BUSY"), isinstance(halt, _Restart)
            if not (refused or restart or code == "RELEASE_WAIT") or refused and self.refusals >= 3:
                raise
            self.refusals += refused  # 发到一半过了钟点、又堵上或路变了：剩下的回去等、重采，不停工
            self.tried -= {s["op_id"] for s in batch if self.order_state(s["op_id"])["state"] == "pending" and "blocked" not in self.order_state(s["op_id"])["result"]}
            self.gate, self.gate_open = bc.ReleaseGate(self.frame, self.frame if sent else previous), False
            self.state["released_at"] = self.frame if sent else previous
            if restart:
                raise
            return
        if not self.close_round(batch, watched):
            self.state["released_at"] = previous
            self.save_state()
            return
        self.gate, self.gate_open = bc.ReleaseGate(self.frame, self.frame), False
        if self.pilot:
            return
        self.advance(bc.AFTER_BATCH_H, f"第 {no} 批放完，走 {bc.AFTER_BATCH_H:g} 游戏小时看停手线")
        del self.state["round"]  # 走满才算看完；中途断了或停了，下次先补看
        self.save_state()

    def same_layout(self) -> None:
        """现场的路和设施要和采数时一样，变了就重采重编。"""
        with self.timed("核路和设施"):
            if None in (live := self.live_layout()) or live != self.layout:
                raise _Restart("现场的路或设施和采数时不一样")

    def step_of(self, s: dict[str, Any]) -> tuple[_ListRun, dict[str, Any]]:
        return self.jobs[self.phase_no[s["op_id"]]], self.order_state(s["op_id"])

    def send_all(self, no: str, batch: list[dict[str, Any]]) -> None:
        held_since = checked = time.monotonic()
        spans: list[float] = []
        for count, s in enumerate(batch, 1):
            job, step = self.step_of(s)
            if step["state"] == "pending" and "blocked" in step["result"]:  # 上次跳过的这次再试
                step["result"]["last_blocked"] = step["result"].pop("blocked")
            started = time.monotonic()
            self.tried.add(s["op_id"])
            job.place(step)
            now = time.monotonic()
            spans.append(now - started)
            self.tell(f"第 {no} 批：发到 {count}/{len(batch)} 框", force=False)
            if count == len(batch):
                break
            if now - held_since > HOLD_MAX_S:  # 停太久了，对完账放开一会儿
                self.tried.difference_update(self.reconcile(batch[:count], retry=False))  # 确认没划上的留给后续一轮
                self.advance(BREATH_H, f"第 {no} 批：停满 {HOLD_MAX_S:.0f} 秒，放开走一会儿")
                self.hold.pause()
                self.look_again()
                held_since = checked = time.monotonic()
            elif count % CHECK_FRAMES == 0 or now - checked > CHECK_S:
                found, frame = self.breaches(self.read_city(f"第 {no} 批逐框发送至第 {count} 框")), self.frame
                if not self.stop_on_deadlock and deadlock_recheck.only(found):  # 只有死锁：已发的先对清账，再走 10 游戏分钟重读
                    self.tried.difference_update(self.reconcile(batch[:count], retry=False))
                    found = self.stop_lines()
                if found:
                    raise pe.Halt("STOP_LINE", {"reasons": found, "last": self.brief(self.seen)})
                if self.frame != frame:
                    self.look_again()
                    held_since = time.monotonic()
                checked = time.monotonic()
        spent = self.state["timing"][-1]
        spent["每框秒"] = {"框": len(spans), "平均": round(sum(spans) / len(spans), 3), "最长": round(max(spans), 2)}

    def look_again(self) -> None:
        """放到一半城市走过一段（换气，或死锁重读）：时钟和车流换新的，超线就等，路、设施和格子重核。"""
        for job in self.jobs.values():
            job.clock, job.traffic = self.frame, (self.frame, self.seen)
        if self.gate.busy:
            raise pe.Halt("RELEASE_WAIT", f"放到一半{'、'.join(self.gate.busy)}超线，剩下的等降下来再放")
        self.same_layout()
        self.read_grid()

    def reconcile(self, batch: list[dict[str, Any]], *, retry: bool) -> set[str]:
        """只读一次格子逐框对账。返回已确认没划成、还可重发的框号。"""
        waiting = [(job, step) for job, step in map(self.step_of, batch) if step["state"] in ("sent", "unknown")]
        if not waiting:
            return set()
        if not waiting[0][0].tools_idle():
            raise pe.Halt("STEP_UNKNOWN", f"有 {len(waiting)} 框发出去了，桥工具一直没有空闲，还不知道划上没有")
        self.read_grid()
        retryable, resolved, unresolved = [], [], []
        for job, step in waiting:
            job.quiet = True
            found = job.site.find(step)
            isolated = step["result"].get("isolated_zone_dispatch")
            if isolated and (found != "built" or not step["result"].get("placement_definition_readback")):
                step.update(state="unknown", was_sent=True)
                unresolved.append(step["op_id"])
            elif found == "built":
                job.done(step)
                if isolated:
                    resolved.append((job, step))
            elif step["attempts"] >= pe.MAX_ATTEMPTS:
                step.update(state="failed", was_sent=True)
                job.note_blocked([step], pe.Halt("READBACK_MISMATCH", f"桥回了成功，格子却没全变成 {step['expect']['zone']}（{found}），发过 {step['attempts']} 次"))
            else:
                step.update(state="pending", was_sent=True)
                retryable.append((job, step))
        for job in self.jobs.values():
            job.quiet = False
            job.save()
        for job, step in resolved:
            if not bridge_guard.complete_isolated_zone(job.order, step, read=self.bridge.read, lock_order=self.who):
                step.update(state="unknown", was_sent=True)
                job.save()
                unresolved.append(step["op_id"])
        if unresolved:
            raise pe.Halt("STEP_UNKNOWN", {"isolated_zones": unresolved, "message": "原生隔离划区仍待独立对账，禁止重发"})
        if retry and retryable:
            if self.stop_on_deadlock:
                self.read_city()
            for job, step in retryable:
                job.place(step)
            return self.reconcile(batch, retry=False)
        return {step["op_id"] for _, step in retryable}

    def close_round(self, batch: list[dict[str, Any]], watched: dict[str, Any] | None) -> int:
        """记这一轮的结果，往施工日志追加一行。返回划上几框。watched 是上一批的记录，这一轮一框都没划上时留着它，停手线照旧补看。"""
        done = [step for s in batch if (step := self.order_state(s["op_id"]))["state"] == "ok"]  # 已经划好的在发送前就挑走了
        loose = [s["op_id"] for s in batch if self.order_state(s["op_id"])["state"] in ("sent", "unknown")]
        now = self.state["round"]
        now["frame"] = self.frame
        if done:
            self.sent_ops += [s["op_id"] for s in done]
            self.sent_ha += sum(map(_budget_area, done))
            self.state["last_ok"] = [s["op_id"] for s in done]
            self.own[now["batch"]] += [(s["result"]["sent_frame"], s["expect"]["rect"]) for s in done if "industrial" in s["expect"]["zone"].casefold()]
            self.log_round(now, done)
        if loose:  # 还没对上账的，下次对清了另记一行
            now.update(ops=loose, id=now["id"] + "-2", logged=False)
        elif not done:
            self.state.pop("round")
            if watched:
                self.state["round"] = watched
        self.save_state()
        self.write_frames()
        return len(done)

    def log_round(self, last: dict[str, Any], done: list[dict[str, Any]], note: str = "") -> None:
        """往施工日志追加一行。行里带编号，写完日志、没来得及存状态就断了的，续跑时不会再记一遍。"""
        zones = {z["id"]: z for z in self.plan["zones"]}
        homes = city_plan._estimate([(zones[s["op_id"]], bc._area_ha(s)) for s in done if bc._is_housing(s)], 0)["households"]
        phases = sorted({self.phase_of(s["op_id"]) for s in done})
        seen = self.seen
        line = (f"- 按清单放地 {self.zones_path.stem} 第 {last['batch']} 批{note}（第 {'、'.join(map(str, phases))} 期，r{self.revision}，save {self.who['save_id']}，"
                f"编号 {last['id']}）：游戏 {last['started_at']}，"
                f"划上 {len(done)}/{len(last['ops'])} 框 {_ha(done):g} ha（{_by_kind(done)}）；人口 {seen.get('population_with_move_in')}（含迁入）、"
                f"瓶颈 {seen.get('bottlenecks')}、死锁 {seen.get('deadlocks')}；residential_added={round(sum(homes) / 2)}（户，按首日密度估）。")
        unverified = [s["op_id"] for s in done if s["op_id"] in self.state.get("incomplete_zone_readbacks", {})]
        if unverified:
            line += f" 上述记账含 {len(unverified)} 框未通过整框格面验收（{'、'.join(unverified)}）；保留非目标占用格，勿重发整框。"
        path = self.orders.parent / "city-log.md"
        old = path.read_bytes() if path.is_file() else b""
        end = b"\r\n" if b"\r\n" in old else b"\n"
        if f"编号 {last['id']}）".encode() not in old:
            with open(path, "ab") as handle:
                handle.write((b"" if not old or old.endswith(b"\n") else end) + line.encode() + end)
        last["logged"] = True
        self.state["rounds"].append({"batch": last["batch"], "at": now_iso(), "game_time": last["started_at"], "frames": len(done), "ha": _ha(done),
                                     "ops": [s["op_id"] for s in done]})

    # -------------------------------------------------- 收尾、状态和回执

    def finish(self, code: str) -> dict[str, Any]:
        """仅交还本次短暂停，停手或结果未定时保留暂停。"""
        if self.pilot:
            return {"released": False, "untouched": self.first_stop is None,
                    "why": "试放停帧模式；不自动复速、关弹窗或推进复查"}
        if self.first_stop is None and self.hold.since is None:
            return {"released": False, "untouched": True}

        def blocked() -> str | None:
            loose = [s["op_id"] for order in self.orders_of.values() for s in order["steps"] if s["state"] in ("sent", "unknown")]
            if loose:
                return f"还有没对上账的：{'、'.join(loose[:5])}"
            try:
                self.may_run()
            except pe.Halt as halt:
                return _reason_text(halt.reason)
            if cut := [f"{name} {self.seen[key]}" for name, key in (("死锁", "deadlocks"), ("缺水", "no_water"), ("倒灌", "sewage_backup"), ("缺电", "no_power")) if self.seen.get(key)]:
                return "、".join(cut)
            population = self.bridge.read("/city/overview").get("population")
            return None if type(population) is int and population > 0 else "城里还没有居民"
        try:
            if not self.orders_of:
                self.load_orders(sorted(set(self.phase_no.values())))
            with self.campaign_lock(self.revision):
                state = pe._game_state(self.bridge, self.who)
                now = state["simulation"]["frameIndex"]  # 别的城市的时刻不能拿来作废本城的结论
                self.witness(now)
                self.state["last_frame"] = max(now, self.state.get("last_frame", now))
                if self.first_stop is not None:
                    return self.keep_immediate_stop()
                self.keep_popups()
                return self.hand_back(code, self.who, state, blocked if code in RELEASABLE else None,
                                      complete=code in ("LIST_DONE", "LIST_PARTIAL", "MAX_HA_REACHED"),
                                      deadline=code == "UNTIL_REACHED" or self.until_frame is not None and now >= self.until_frame)
        except (pe.Halt, sim_hold.HoldError, bridge_guard.BridgeGuardError, work_order_lock.LockError, OSError, ValueError) as exc:
            return {"released": False, "why": f"收尾时出错，请到游戏里看是否停着：{exc}"}

    def pause_for_immediate_stop(self) -> dict[str, Any]:
        """持当前锁停稳，不关闭可能放开游戏的弹窗。"""
        sim = self.hold.simulation()
        if sim.get("forcedPause") and sim.get("selectedSpeed"):
            pe._sim(self.bridge, cancel=True)  # 弹窗压住时也取消自动继续，禁止关弹窗放开
        return self.hold.pause()

    def keep_immediate_stop(self) -> dict[str, Any]:
        """持锁确认暂停。只对账和落盘，既不补发，也不放开模拟。"""
        sim = self.pause_for_immediate_stop()
        self.state["last_frame"] = max(self.state["last_frame"], sim["frameIndex"])
        try:
            if (strays := self.strays()):
                if not self.idle():
                    raise pe.Halt("STEP_UNKNOWN", f"桥未空闲，{len(strays)} 框还没对清")
                self.read_grid()
                for order in self.orders_of.values():
                    self.match_sheet(order)
            self.log_late()
        except (pe.Halt, bridge_guard.BridgeGuardError, OSError, ValueError) as exc:
            self.first_stop["settlement_error"] = {"code": getattr(exc, "code", "BAD_INPUT"),
                                                    "reason": exc.reason if isinstance(exc, pe.Halt) else str(exc)}
        forced = pe._forced_note(sim)
        return {"released": False, "paused": sim["paused"], "frame": sim["frameIndex"], **forced,
                "why": forced.get("note", "立即停手，保持暂停")}

    @staticmethod
    def lock_after_stop() -> dict[str, Any]:
        try:
            lock = work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH)
        except work_order_lock.LockError as exc:
            return {"state": "unknown", "error": str(exc)}
        return {"state": "held", "wo_id": lock["wo_id"]} if lock else {"state": "released"}

    def frames(self) -> list[dict[str, Any]]:
        """每框眼下的状态：已划、已发未对账、划不出格、挡住、待发。以各期工单为准。"""
        rows = []
        dispatches = self.state.get("dispatches") if self.state.get("dispatches_complete") is not False else None
        reconciled = set(self.state.get("reconciled", []))
        incomplete_readbacks = self.state.get("incomplete_zone_readbacks", {})
        for no, steps in self.batches:
            for s in steps:
                op, step = s["op_id"], self.order_state(s["op_id"]) or {"state": "pending", "result": {}}
                code, why = self.held.get(op) or self.state.get("skips", {}).get(op) or ("", "")
                blocked = step["result"].get("blocked")
                if not code and blocked:
                    code, why = blocked["code"], blocked["reason"]
                state = ("已划" if step["state"] == "ok" else "已发未对账" if step["state"] in ("sent", "unknown") else "划不出格" if code == "NOTHING_GENERATED"
                         else "挡住" if code else "待发")
                counts = dispatches.get(op, {"sends": 0, "retries": 0}) if dispatches is not None else {"sends": None, "retries": None}
                outcome = state
                if state == "已划" and dispatches is not None:
                    if counts["sends"]:
                        outcome = "本次划上"
                    else:
                        outcome = "上次发送本次对清" if op in reconciled else "已在场未发"
                elif state in ("挡住", "划不出格"):
                    outcome = "回读仍缺" if code == "READBACK_MISMATCH" else "拦截"
                elif state == "待发":
                    outcome = "仍缺"
                rows.append({"batch": no, "op": op, "phase": self.phase_no[op], "ha": round(bc._area_ha(s), 2), "state": state,
                             "outcome": outcome, **counts, "order_attempts": step.get("attempts"),
                             **({"zone_readback": incomplete_readbacks[op]} if op in incomplete_readbacks else {}),
                             **({"code": "", "why": "", "fix": ""} if state == "已划" else {
                                 "code": (code := code or "WAITING"), "why": why, "fix": FRAME_HELP.get(code, "把 why 原文交主控")})})
        return rows

    def write_frames(self) -> None:
        dump_json(self.frames(), str(self.home / "frames.json"))

    def status(self) -> list[str]:
        file, progress = self.home / "state.json", self.home / "progress.txt"
        if not file.is_file():
            return [f"清单 {self.zones_path.name} 还没有跑过"]
        self.state = load_json(str(file))
        self.load_orders(sorted(set(self.phase_no.values())))
        if self.approval_path.is_file():
            self.approval = load_json(str(self.approval_path))
        rows, lines = self.frames(), []
        for no, steps in self.batches:
            mine = [r for r in rows if r["batch"] == no]
            done = {r["op"] for r in mine if r["state"] == "已划"}
            completed_ha = _ha(s for s in steps if s["op_id"] in done)
            area = f"{completed_ha:g}" if 0 < completed_ha < 0.1 else f"{completed_ha:.1f}"
            outcomes = "、".join(f"{k} {v}" for k, v in Counter(r["outcome"] for r in mine).items())
            sent = (f"实际发送 {sum(r['sends'] for r in mine)} 次（重试 {sum(r['retries'] for r in mine)} 次）"
                    if all(r["sends"] is not None for r in mine) else "实际发送次数未知，逐框以原工单回读为准")
            if unverified := sum("zone_readback" in r for r in mine):
                lines.append(f"第 {no} 批：{outcomes}，累计记账 {len(done)} 框 {area} ha，其中 {unverified} 框未通过整框格面验收，{sent}")
            else:
                lines.append(f"第 {no} 批：{outcomes}，累计已划 {len(done)} 框，已划 {area} ha，{sent}")
        stop = self.state.get("stop")
        try:
            lock = work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH)
        except work_order_lock.LockError as exc:
            lock = {"wo_id": f"锁文件读不出：{exc}"}
        lines.append(f"锁：{lock['wo_id'] if lock else '没有人占着'}")
        lines.append(f"上次停在：{stop['code']}，{_reason_text(stop['reason'], 300)}（{stop['at']}）" if stop else "正在跑，或上次被中断")
        if self.state.get("timing"):
            lines.append(f"最近一轮用时（秒）：{json.dumps(self.state['timing'][-1], ensure_ascii=False)}")
        if progress.is_file():
            lines.append("最近进度：" + " | ".join(progress.read_text(encoding="utf-8").splitlines()[:3]))
        return lines

    def receipt(self, result: dict[str, Any]) -> list[str]:
        """不超过 12 行。"""
        isolated_unknown = result["code"] == "STEP_UNKNOWN" and (
            self.pilot or any(step["state"] == "unknown" and step["result"].get("isolated_zone_dispatch")
                              for order in self.orders_of.values() for step in order["steps"]))
        help_code = "PILOT_READBACK_UNVERIFIED" if isolated_unknown else result["code"]
        what, who, then = explain(help_code, self.again)
        if result.get("zone_readback") and help_code in ("LIST_DONE", "LIST_PARTIAL"):
            what = "放地调度已结束，有框未通过整框格面验收"
            then = "按 frames.json 核对边界和占用；勿重发已有目标格的整框，按各自原因处理其余未发框"
        sim, reason = result["simulation"], result["reason"]
        closed = sum(p["milestones"] + p["signature_unlocks"] for p in self.bridge.popups)
        if self.stop_on_deadlock and result["code"] == "STOP_LINE":
            then = f"先处理触线原因，读数回到线内再跑：{self.again}"
        if isinstance(reason, dict) and isinstance(reason.get("reasons"), list):
            first = reason.get("last") or {}
            detail = f"，帧 {first['frame']}，{reason['source']}" if "source" in reason else ""
            reason = "；".join(reason["reasons"]) + f"（游戏时间 {first.get('game_time')}{detail}）"
        lines = [f"结果：{result['code']}（{self.mode or '模式未读到'}，按清单放地）：{what}",
                 f"原因：{_reason_text(reason, 700)}",
                 "游戏：" + "，".join(filter(None, ["已放开" if sim.get("released") else "这次没有动过暂停状态" if sim.get("untouched") else
                                                "在走" if sim.get("paused") is False else "停着" if sim.get("paused") is True else "暂停状态未核实", str(sim.get("why") or sim.get("note") or ""),
                                                f"自动关掉 {closed} 个弹窗" if closed else ""]))]
        if lock := result.get("work_order_lock"):
            label = {"released": "已释放", "held": "仍占用", "unknown": "状态未核实"}[lock["state"]]
            lines[2] += f"；工单锁 {label}" + (f"（{lock['wo_id']}）" if lock.get("wo_id") else "")
        dispatches = f"实际发送 {result['sends']} 次（重试 {result['retries']} 次）"
        if self.state:
            rows = self.frames()
            steps = {s["op_id"]: s for _, batch in self.batches for s in batch}
            sent = [steps[r["op"]] for r in rows if r["outcome"] == "本次划上"]
            grown, _ = pe.zoned_over((step for s in sent if (step := self.order_state(s["op_id"]))), [])
            done = [steps[r["op"]] for r in rows if r["state"] == "已划"]
            outcomes = Counter(r["outcome"] for r in rows)
            partial = sum("zone_readback" in r for r in rows)
            current_label = "这次成功记账" if partial else "这次划上"
            lines.append(f"{current_label} {len(sent)} 框 {_ha(sent):g} ha（{_by_kind(sent)}）；已在场未发 {outcomes['已在场未发']} 框；"
                         f"{dispatches}；清单累计 {len(done)}/{len(rows)} 框 {_ha(done):g} ha"
                         + (f"；其中 {partial} 框未通过整框格面验收" if partial else "")
                         + (f"；另有上次中断前划上、这次才对清的 {outcomes['上次发送本次对清']} 框" if outcomes['上次发送本次对清'] else "")
                         + (f"；改划后会被清掉的自长建筑 {len(grown)} 栋" if grown else "")
                         + (f"；{self.unseated} 框住宅没核小学学位（学位读不到、没有实测密度，或批准文件没写放量节奏）" if self.unseated else ""))
            left = Counter((r["state"], r["code"]) for r in rows if r["state"] != "已划")
            lines.append("没放的：" + ("、".join(f"{state}（{code}）{count} 框" for (state, code), count in left.most_common(6)) or "无")
                         + (f"；其中本次未发 {sum(r['sends'] == 0 and r['state'] != '已划' for r in rows)} 框" if self.first_stop is not None else ""))
            if self.reading0 and self.seen:
                old, new = self.reading0, self.seen
                lines.append("前后：" + "，".join(f"{name} {old.get(key)}→{new.get(key)}" for name, key in (
                    ("人口含迁入", "population_with_move_in"), ("行驶", "driving_vehicles"), ("停驶", "stopped_vehicles"), ("瓶颈", "bottlenecks"), ("死锁", "deadlocks"))))
                lines.append(f"游戏时间 {new.get('game_time')}" + (f"；在等：{self.waiting_for()}" if self.gate and not self.gate_open and self.gate.lines and result["code"] in ("RELEASE_WAIT", "UNTIL_REACHED", "MAX_HA_REACHED") else ""))
            ask = [r for r in rows if r["code"] in (pe.MAYOR_HOLD, "TIA_REQUIRED", "PHASE_NOT_APPROVED", "POPULATION_CAP")]
            if ask:
                lines.append("要市长定：" + "；".join(f"{why[:90]}（{count} 框）" for why, count in Counter(r["why"] for r in ask).most_common(2)))
            timing = self.state["timing"][-1] if self.state.get("timing") else {}
            if "每框秒" in timing:
                lines.append(f"用时：每框平均 {timing['每框秒']['平均']} 秒，发送 {timing.get('发送')} 秒，采数 {timing.get('采数')} 秒，体检 {timing.get('体检')} 秒")
            lines.append(f"明细：{self.home / 'frames.json'}；断点 {self.home / 'state.json'}")
        else:
            lines.append(dispatches)
        lines.append(f"谁来解：{who}。下一步：{then}")
        return lines[:12]

    # -------------------------------------------------- 开工前一次列全

    def check(self, snapshot_path: str | Path | None = None) -> dict[str, Any]:
        """把会拦的事一次列全，不在第一条就停，也不改游戏。给了快照就只看文件；没给就短暂取锁现读分区格和路况。

        每条：when（现在 | 第几批 | 提醒）、code、what、ops、ha、fix、who。推算只用本城这一轮的读数，都是估的。
        """
        self.found = []
        self.pilot_retest_scope = None
        for text in self.list_errors:
            self.note("现在", "LIST_INVALID", text, fix="转用地局改清单", who="用地局")
        for text in self.list_notes:
            self.note("提醒", "LIST_NOTE", text, fix="run 不带 --batch 或跑到那一批时会被拦；转用地局改清单" if "不在现行方案" in text else "不用改，程序以方案为准", who="用地局")
        path = Path(snapshot_path) if snapshot_path else self.raw
        self.audit_path = path.with_name("audit_summary.json")
        self.approval = load_json(str(self.approval_path)) if self.approval_path.is_file() else {}
        try:
            self.rules = bc.release_rules(self.approval.get("zoning_release"))
        except pe.Halt as halt:
            self.note("现在", halt.code, str(halt.reason), fix=HELP[halt.code][1], who="主控")
        if wrong := jam_tolerance.read(self.approval)[1] if self.approval else ["没有批准文件"]:
            self.note("现在", "JAM_TOLERANCE_INVALID" if self.approval else "APPROVAL_MISSING", "；".join(wrong), fix="改批准文件", who="主控")
        if self.approval and self.approval.get("plan_sha256") != self.sha:
            self.note("现在", "APPROVAL_STALE", "批准之后方案改过，指纹不一致", fix="主控重新登记批准", who="主控")
        if not path.is_file():
            self.note("现在", "SNAPSHOT_STALE", f"没有快照 {path}", fix="派 snapshot-analyst 采集并跑 full 体检", who="主控")
            return self.report(None)
        snapshot = load_json(str(path))
        who = identity_of(snapshot)
        self.who = {"save_id": who["save_id"], "synthetic": who["synthetic"], "city_name": (snapshot.get("state") or {}).get("cityName"),
                    "revision": int(who["revision"]), "run_id": who["run_id"], "wo_id": f"{self.proposal}-zones-{self.zones_path.stem}-check"}
        if self.approval and (who["save_id"], who["synthetic"]) != (self.approval.get("save_id"), self.approval.get("synthetic")):
            self.note("现在", "IDENTITY_MISMATCH", f"快照是 {who['save_id']}，批准文件是 {self.approval.get('save_id')}", fix="换对文件", who="主控")
        self.judge_phases()
        try:
            self.check_pilot_fence()
        except pe.Halt as halt:
            self.note("现在", halt.code, str(halt.reason), fix="用独立同载入快照复测原框", who="主控")
        file = self.home / "state.json"
        self.state = load_json(str(file)) if file.is_file() else {}
        for key, empty in (("layouts", {}), ("streaks", {}), ("last_ok", [])):
            self.state.setdefault(key, empty)
        self.state["skips"] = {}
        self.load_orders(sorted(set(self.phase_no.values())))
        self.recent_zones(snapshot)
        self.frame = snapshot["state"]["simulation"]["frameIndex"]
        self.growth_floor = self.floor()
        self.revision = max(int(who["revision"]), self.state.get("revision", 0), self.growth_floor)
        for op, blocked in self.growth_evidence_blocks().items():
            self.held.setdefault(op, blocked)
        self.members = sorted(set(self.phase_no.values()))
        cells = None
        embedded = snapshot_path is not None and sc.ZONING_CELLS_BLOCK in snapshot
        stale_grid = embedded and int(who["revision"]) < self.revision
        grid_evidence, grid_error = None, None
        bridge, watching = self.bridge, False
        if embedded:
            try:
                if self.approval and (who["save_id"], who["synthetic"]) != (self.approval.get("save_id"), self.approval.get("synthetic")):
                    raise ValueError("快照和批准文件的存档身份不同")
                grid_evidence = _snapshot_cells(snapshot, self.revision)
                cells = grid_evidence[0].data
            except ValueError as exc:
                grid_error = str(exc)
        elif snapshot_path is None:
            try:
                with rollback_slots._alone(self.campaign_home):  # 拿到进程锁才说明没有放地在跑，留下的锁才算遗留
                    cells = self.look_live()
            except rollback_slots.Stop:
                watching = True
                self.note("现在", "LOCK_BUSY", "这个方案的放地或连续施工正在跑，这次没有现读，下面只按盘上的数据列", fix="用 status 看做到哪，等它走完再跑 check", who="施工员")
        if not embedded and cells is None:
            cells = self.saved_cells(snapshot)
        if cells is None:
            self.note("现在" if embedded else "提醒", "SNAPSHOT_STALE" if stale_grid else "CELLS_UNREAD",
                      grid_error or "没读到全城分区格：哪些框已划好、哪些划不出格没查",
                      fix="提供采集时带 --zoning-cells 的完整暂停快照" if embedded else "持锁联机再跑一次 check",
                      who="snapshot-analyst" if embedded else "施工员")
        road_evidence = self.check_roads(snapshot)
        zone_evidence = None
        self.bridge = _SnapshotBridge(snapshot)
        try:
            source = "snapshot.zoning_cells" if embedded else "shared/cells.json" if cells is not None else None
            zone_evidence = self.check_snapshot_frames(grid_evidence, grid_error, source, stale=stale_grid) if snapshot_path is not None else None
            if not self.seen:
                self.seen = {**pe._city_readings(self.bridge), "frame": self.frame}
            self.check_frames(None if embedded else cells)
            # 与现场回执保持同一工业分区指纹。某类型无法识别时不签发行业条件。
            people_cells = None if grid_evidence and any(name.startswith("<index ") for name in grid_evidence[0].names) else cells
            self.check_people(snapshot, people_cells, watching or snapshot_path is not None)
            if self.pilot:
                self.check_pilot(snapshot)
            self.check_audit(snapshot)
            self.check_traffic()
            self.check_growth(snapshot)
            self.check_program(snapshot)
        except pe.Halt as halt:  # 快照缺块，后面几项没法查
            self.note("现在", halt.code, f"快照不全，后面的没查完：{_reason_text(halt.reason)}", fix="重新采集", who="主控")
        finally:
            self.bridge = bridge
        if self.pilot_retest and self.pilot_proof is not None and not any(note["when"] == "现在" for note in self.found):
            path = self.pilot_path()
            pe._save(zp.retest_path(path), {"status": "VERIFIED", "attempt_sha256": zp.sha(path), "at": now_iso(),
                                           "snapshot_sha256": check_table.snapshot_id(snapshot),
                                           "evidence_sha256": zp.sha(self.pilot), "proof": self.pilot_proof})
            self.note("提醒", "PILOT_RETEST_VERIFIED", "原框复测通过，试放额度已用完",
                      fix="其余框按现有正式门槛单独检查", who="主控")
        return self.report(snapshot, road_evidence, zone_evidence)

    def check_pilot(self, snapshot: dict[str, Any]) -> None:
        try:
            self.pilot_evidence(snapshot)
            stops, _ = self.pilot_native_stops(self.bridge.read, self.frame, live=False)
            self.seen.update(stops)
            if not self.pilot_retest:
                self.members = [self.phase_of(self.pilot_binding["step_id"])]
                self.homes = bc._is_housing(self.batches[0][1][0])
                self.gate = self.pilot_gate(self.seen)
                if not self.gate_open:
                    raise pe.Halt("RELEASE_WAIT", self.waiting_for())
            summary = load_json(str(self.audit_path)) if self.audit_path.is_file() else {}
            if not self.pilot_full_matches(summary):
                raise pe.Halt("AUDIT_MISMATCH", "须用本份试放快照重跑 full 体检，并核对存档、覆盖和输入指纹")
            if self.healthy(jam_tolerance.narrow(summary, self.member_like(self.phase_of(self.pilot_binding["step_id"])))):
                return
            if not self.pilot_scope_candidate(summary):
                raise pe.Halt("AUDIT_BLOCKED", pe._why_blocked(summary))
            if self.pilot_retest:
                try:
                    self.pilot_retest_scope = order_scope.retest_zone(summary, snapshot, self.pilot_proof)
                except order_scope.ScopeRejected as exc:
                    raise pe.Halt(exc.code, exc.reason) from exc
                return
            self.note("现在", "PILOT_SCOPED_LIVE_REQUIRED", "可进入首框局部核验，发送前仍须持锁读回局部接入、下游和四条停手线",
                      ops=(self.pilot_binding["step_id"],), fix="用同一原帧证据走已批首框 run", who="施工员")
        except pe.Halt as halt:
            if self.pilot_retest:
                self.pilot_proof = None
            self.note("现在", halt.code, _reason_text(halt.reason), fix="按正式试放证据或现行门禁补齐", who="主控")

    def note(self, when: str, code: str, what: str, *, ops: Any = (), fix: str = "", who: str = "") -> None:
        ops = list(ops)
        sizes = {s["op_id"]: bc._area_ha(s) for _, steps in self.batches for s in steps}
        self.found.append({"when": when, "code": code, "what": what, "frames": len(ops), "ha": round(sum(sizes.get(op, 0) for op in ops), 1),
                           "ops": ops, "fix": fix, "who": who})

    def left_by(self, lock: dict[str, Any]) -> str | None:
        """这把锁是哪条命令断在半路留下的，返回接着跑它的命令；认不出返回 None。调用时已拿到方案的进程锁，原进程一定不在了。"""
        for file in (self.campaign_home / "state.json", *sorted(self.shared.glob("*/state.json"))):
            left = load_json(str(file)) if file.is_file() else {}
            if left.get("lock_token") == lock["token"]:
                name = f"清单 {file.parent.name} 放地时" if file.parent != self.campaign_home else "连续施工时"
                return f"{lock['wo_id']} 这把锁是{name}断在半路留下的。先接着跑：{left.get('again') or '原来那条 build_campaign.py run 命令'}"
        return None

    def reclaim_lock(self) -> None:
        lock = work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH)
        if lock and lock["token"] != self.state.get("lock_token") and (left := self.left_by(lock)):
            raise pe.Halt("LOCK_LEFTOVER", left)
        super().reclaim_lock()

    def look_live(self, settle: bool = False) -> dict[str, Any] | None:
        """取一次锁现读分区格和路况，不停游戏、不发任何写请求。读不成就用盘上的。须已拿到方案的进程锁。settle：读完顺便把各期工单对清。"""
        token, file = hashlib.sha256(f"{now_iso()}{time.monotonic()}".encode()).hexdigest()[:32], self.home / "state.json"
        try:
            held, saved = work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH), load_json(str(file)) if file.is_file() else {}
            if held and held["token"] != saved.get("lock_token"):
                if left := self.left_by(held):
                    self.note("现在", "LOCK_LEFTOVER", f"{left}。这次没有现读", fix="照那条命令跑，会自己放锁；不许删锁文件", who="施工员")
                else:
                    self.note("现在", "LOCK_BUSY", f"{held['wo_id']} 正占着工单锁，这次没有现读", fix="等那边施工完", who="主控")
                return None
            if held:
                work_order_lock.release(held["token"], lock_path=bridge_guard.DEFAULT_LOCK_PATH)
            self.state["lock_token"] = token
            again = self.again if settle else self.again.replace("build_campaign.py run", "build_campaign.py check", 1)  # 检查断了只须再检查一次
            pe._save(file, {**saved, "lock_token": token, "again": again})
            work_order_lock.acquire(**{k: self.who[k] for k in ("save_id", "run_id", "wo_id", "synthetic")}, revision=self.revision, token=token,
                                    lock_path=bridge_guard.DEFAULT_LOCK_PATH)
        except work_order_lock.LockError as exc:
            self.note("现在", "LOCK_BUSY", f"工单锁取不到（{exc}），这次没有现读", fix="等锁放开；读回过旧档的先采新快照", who="主控")
            return None
        self.bridge.token = token
        try:
            state = pe._game_state(self.bridge, self.who)
            if self.pilot:
                self.pilot_scene()
            frame = state["simulation"]["frameIndex"]
            if self.pilot:
                stops, vehicles = self.pilot_native_stops(self.bridge.read, frame, live=True)
            self.witness(frame)
            if frame < self.frame:
                self.note("现在", "SAVE_ROLLED_BACK", "游戏时刻比快照还早，读回过旧档", fix="重新采集，revision 加一", who="主控")
                return None
            if settle and (strays := self.strays()) and not self.idle():
                self.note("现在", "STEP_UNKNOWN", f"上次发出的 {len(strays)} 框还没做完，桥工具一直没有空闲", fix="等游戏恢复响应", who="施工员")
                return None
            cells = {**{k: self.who[k] for k in ("save_id", "synthetic")}, "frame": frame, **self.bridge.read("/city/zoning/cells")}
            pe._save(self.shared / "cells.json", cells)
            reading = pe._city_readings(self.bridge, vehicles=vehicles, outages=stops) if self.pilot else pe._city_readings(self.bridge)
            self.seen = {**reading, "frame": frame}
            if settle:
                self.immediate_stop(self.seen, "开工前现场读数")
                if self.pilot:
                    self.pilot_scene()
                self.sheet = Grid(cells)
                for order in self.orders_of.values():
                    self.match_sheet(order)
                self.recheck_done()
            return cells
        except (pe.Halt, bridge_guard.BridgeGuardError) as exc:
            if self.first_stop is not None:
                raise
            self.note("现在", getattr(exc, "code", "BRIDGE_READ_FAILED"), f"没有现读成：{exc}"[:200], fix="确认游戏开着、城市已载入", who="施工员")
            return None
        finally:
            self.bridge.token = None
            work_order_lock.release(token, lock_path=bridge_guard.DEFAULT_LOCK_PATH)

    def left_in(self, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [s for s in steps if s["op_id"] not in self.held and s["op_id"] not in self.state["skips"]
                and (self.order_state(s["op_id"]) or {}).get("state") != "ok"]

    def check_snapshot_frames(self, grid_evidence: tuple[Grid, tuple[float, float]] | None, error: str | None,
                              source: str | None, *, stale: bool = False) -> dict[str, Any]:
        """只回读现地状态并更新本次检查的内存筛选，工单和放地进度不写盘。"""
        frames = []
        statuses: dict[str, list[str]] = defaultdict(list)
        occupied, partial_occupied, boundary_occupied, retired, conflicts, uncertain_dezone = [], [], [], [], [], []
        phases: dict[int, _ListSite | str] = {}
        if grid_evidence:
            for phase in self.members:
                try:
                    phases[phase] = self.site_of(phase, verify_grid=grid_evidence[0])
                except pe.Halt as halt:
                    phases[phase] = str(halt.reason)
                except (KeyError, TypeError) as exc:
                    phases[phase] = f"后续退区回执字段无效：{exc}"
        unproven_reason = {
            "snapshot.zoning_cells": "SNAPSHOT_CELLS_STALE" if stale else "SNAPSHOT_CELLS_INVALID",
            "shared/cells.json": "LEGACY_CACHE_NOT_SAME_CAPTURE",
            None: "SNAPSHOT_CELLS_NOT_CAPTURED",
        }[source]
        for batch, steps in self.batches:
            for step in steps:
                op, expect = step["op_id"], step["expect"]
                phase = self.phase_no[op]
                site = phases.get(phase)
                if isinstance(site, str):
                    future = (city_plan._rect(item["rect"]) for item in self.plan.get("dezones", []) if item["phase"] > phase)
                    if any(city_plan._rects_overlap(expect["rect"], rect) for rect in future):
                        evidence = {"status": "UNKNOWN", "reason": "LATER_DEZONE_UNVERIFIED", "cells": None, "detail": site}
                    else:
                        evidence = _snapshot_frame_cells(*grid_evidence, expect, [])
                elif site and any(city_plan._rects_overlap(expect["rect"], rect) for rect in site.unverified_dezones):
                    evidence = {"status": "UNKNOWN", "reason": "LATER_DEZONE_RECEIPT_UNVERIFIED", "cells": None}
                elif grid_evidence and site:
                    evidence = _snapshot_frame_cells(*grid_evidence, expect, site.dezoned)
                else:
                    evidence = {"status": "UNKNOWN", "reason": unproven_reason, "cells": None}
                status, cells = evidence["status"], evidence["cells"]
                statuses[status].append(op)
                partial = evidence["reason"] == _OCCUPIED_PARTIAL
                boundary = cells and cells.get("boundary_other_occupied")
                if evidence["reason"] == "LATER_DEZONE_IN_EFFECT":
                    retired.append(op)
                elif partial:
                    partial_occupied.append(op)
                elif boundary:
                    boundary_occupied.append(op)
                dezone_check = evidence["reason"] in ("LATER_DEZONE_UNVERIFIED", "LATER_DEZONE_RECEIPT_UNVERIFIED")
                order_state = (self.order_state(op) or {}).get("state")
                needs_reconciliation = source == "snapshot.zoning_cells" and order_state == "ok" and status != "BUILT"
                if dezone_check:
                    uncertain_dezone.append(op)
                elif needs_reconciliation:
                    conflicts.append(op)
                if not (partial or boundary) and status != "BUILT" and cells and 2 * cells["occupied"] >= cells["visible_locations"] + cells["boundary_locations"]:
                    occupied.append(op)
                frames.append({"batch": batch, "phase": phase, "op_id": op, "rect": expect["rect"], "zone": expect["zone"],
                               "order_state": order_state, "needs_reconciliation": partial or bool(boundary) or dezone_check or needs_reconciliation, **evidence})
        if done := statuses["BUILT"]:
            self.state["skips"].update({op: ["ALREADY_ZONED", "快照已核到目标分区或后续已退区"] for op in done})
            if still_zoned := [op for op in done if op not in retired]:
                self.note("提醒", "ALREADY_ZONED", "快照已核到目标分区", ops=still_zoned, fix="不用处理", who="-")
        if retired:
            self.note("提醒", "LATER_DEZONE_IN_EFFECT", "有效的后续退区已覆盖这些框的街面格", ops=retired, fix="不用处理", who="-")
        self.note_partial_occupied(partial_occupied)
        self.note_boundary_occupied(boundary_occupied)
        if conflicts:
            self.note("现在", "ZONE_RECONCILE_REQUIRED", "工单已记完工，当前快照未能证实目标状态；已保留防重发状态",
                      ops=conflicts, fix="按工单和现场逐框对账", who="施工员")
        if uncertain_dezone:
            self.note("现在", "LATER_DEZONE_RECONCILE_REQUIRED", "这些框与后续退区范围重叠，后续完工回执未核实",
                      ops=uncertain_dezone, fix="核对原退区工单、发送帧和现场，再确认是否需要补划", who="施工员")
        reported = set(uncertain_dezone) | set(boundary_occupied)
        if grid_evidence and (unverified := [op for op in statuses["UNKNOWN"] if op not in reported]):
            self.note("现在", "ZONE_CELLS_UNVERIFIED", "这些框的街面格、位置或状态不足以确认；各框原因见逐格回读",
                      ops=unverified, fix="按框核对实际临街和原生预演", who="施工员")
        if occupied:
            self.note("提醒", "OCCUPIED", "一半以上已核格子上已有建筑，改划后不符的自长建筑会被游戏清掉", ops=occupied,
                      fix="不用处理；设施不受影响", who="-")
        counts = {status: len(statuses[status]) for status in ("BUILT", "MISSING", "PARTIAL", "UNKNOWN")}
        return {"source": source, "same_frame_verified": grid_evidence is not None, "error": error,
                "total_frames": len(frames), "verifiable_frames": len(frames) - counts["UNKNOWN"], "counts": counts, "frames": frames}

    def note_partial_occupied(self, ops: list[str]) -> None:
        if ops:
            why = "现场同时有目标分区和非目标占用格，整框未通过格面验收"
            self.state["skips"].update({op: ["ZONE_OCCUPIED_PARTIAL", why] for op in ops})
            self.note("现在", "ZONE_OCCUPIED_PARTIAL", why, ops=ops,
                      fix="保留已在场格和占用格，按工单及现场对账，勿重发整框", who="施工员")

    def note_boundary_occupied(self, ops: list[str]) -> None:
        if ops:
            self.note("现在", "ZONE_CELLS_UNVERIFIED", "原生坐标精度不足，框边非目标占用格是否在框内未证",
                      ops=ops, fix="核对实际边界和占用，勿重发整框", who="施工员")

    def check_frames(self, cells: dict[str, Any] | None) -> None:
        """批准、扣留、TIA、占用和划不出格。"""
        for (code, why), group in _grouped(self.held).items():
            phases = "、".join(map(str, sorted({self.phase_no[op] for op in group})))
            who = "市长" if code in (pe.MAYOR_HOLD, "TIA_REQUIRED", "PHASE_NOT_APPROVED") else "主控"
            self.note("现在", code, f"第 {phases} 期：{why}", ops=group, who=who, fix={
                "TIA_REQUIRED": "按 docs/tia-admission.md 取样、报市长签字；其余框照放", "PHASE_NOT_APPROVED": "报市长批这一期，或转用地局改清单",
                pe.MAYOR_HOLD: "把原因里要定的事原话问市长，答复补进会诊记录"}.get(code,
                    FRAME_HELP[code] if code == "POPULATION_BASE_UNVERIFIED" else "主控改批准文件或会诊记录"))
        if cells is None:
            return
        self.sheet = Grid(cells)
        done, partial, boundary, empty, taken = [], [], [], [], []
        for _, steps in self.batches:
            for s in steps:
                step = {**s, "result": {}, "state": "pending"}
                inside = self.sheet.inside(s["expect"]["rect"])
                if self.on_sheet(step) == "built":
                    proof = self.state["incomplete_zone_readbacks"].get(s["op_id"])
                    group = done if proof is None else partial if proof["status"] == "PARTIAL" else boundary
                    group.append(s["op_id"])
                    if order := self.order_state(s["op_id"]):
                        order["state"] = "ok"
                elif not inside:
                    empty.append(s["op_id"])
                elif sum(bool(cell[3]) for cell in inside) >= len(inside) / 2:
                    taken.append(s["op_id"])
        self.state["skips"].update({op: ["NOTHING_GENERATED", "框里没有可划的格子"] for op in empty})
        if done:
            self.note("提醒", "ALREADY_ZONED", "格子已经是这种分区，不再发", ops=done, fix="不用处理", who="-")
        self.note_partial_occupied(partial)
        self.note_boundary_occupied(boundary)
        if empty:
            self.note("现在", "NOTHING_GENERATED", "框里一格都没有（旁边没有路，或被路和设施占了），run 会跳过：" + "、".join(empty), ops=empty,
                      fix="转用地局挪框或去掉；不影响别的框", who="用地局")
        if taken:
            self.note("提醒", "OCCUPIED", "一半以上格子上已有建筑，改划后不符的自长建筑会被游戏清掉", ops=taken, fix="不用处理；设施不受影响", who="-")

    def check_people(self, snapshot: dict[str, Any], cells: dict[str, Any] | None, watching: bool) -> None:
        """核对表里要人看的几项，逐批看条件变没变。watching：正有放地在跑，账本归它写。"""
        self.verdicts = self.load_verdicts(readonly=watching, snapshot=snapshot)
        live = (self.seen["frame"], str(self.seen["game_time"]))
        left = [(no, self.left_in(steps)) for no, steps in self.batches]
        left = [(no, steps) for no, steps in left if steps]
        pending = self.state.get("manual_wait")
        asked: dict[tuple[str, str], list[str]] = {}
        industry = None
        if not self.fresh(snapshot["state"]["simulation"]["frameIndex"], live[0]) or int(snapshot["revision"]) != self.revision:
            self.note("提醒", "AUDIT_OLD", "盘上的快照不适合提前填核验结论", fix="run 会重采并报告实际待核的快照", who="-")
            return
        for i, (no, steps) in enumerate(left):
            now = self.conditions(snapshot, cells, no, steps)
            if not i:
                self.verdicts.absorb(now, live)
            now = now._replace(frame=max(now.frame, live[0], *self.verdicts.times(now)))  # 快照可能是几天前的，时限按现场算
            need = check_table.to_look(snapshot, now, self.verdicts)
            chosen = self.take_round(steps)
            scope = pending["context"]["ops"] if pending else []
            if scope and pending["snapshot_id"] == now.snapshot_id and pending["context"] == self.review_context(no, chosen[:len(scope)]):
                listed = {item["metric"] for item in need}
                need += [item for item in pending["metrics"] if item["metric"] not in listed
                         and self.verdicts.answer(item["metric"], now)[0] is None]
            for item in need:
                asked.setdefault((item["metric"], f"{item['name']}：{item['why']}。看{item['where']}"), []).append(no)
            if industry is None and i + 1 < len(left) and any("industrial" in s["expect"]["zone"].casefold() for s in steps):
                industry = no
        first = left[0][0] if left else None
        if on := [no for (metric, _), numbers in asked.items() if metric == check_table.RESOURCES for no in numbers]:
            self.verdicts.ask(self.zones_path.name, {no: self.rects(steps) for no, steps in left if no in on})
        for (metric, text), numbers in asked.items():
            when = "现在" if first in numbers else f"第 {numbers[0]} 批"
            self.note(when, "NEEDS_MANUAL_CHECK", f"{text}（{'每批都要' if len(numbers) == len(left) else '第 ' + '、'.join(numbers) + ' 批要'}，指标 {metric}）", who="主控",
                      fix=self.verdict_instructions(now, metric) + (
                          "，batches 写看过哪几批" if metric == check_table.RESOURCES else
                          "。此结论只用于这份快照，run 重采后须核对新快照" if metric not in check_table.PEOPLE else ""))
        if industry:
            self.note(f"第 {industry} 批", "NEEDS_MANUAL_CHECK", f"第 {industry} 批含工业，放完以后工业分区就变了，下一批前要重看货运走哪条路", fix="提前安排人看", who="主控")
        for text in self.verdicts.errors:
            self.note("现在", "NEEDS_MANUAL_CHECK", text, fix="改 verdicts.json 里这一条", who="主控")

    def check_audit(self, snapshot: dict[str, Any]) -> None:
        """体检红灯，分清是哪一类。盲区不算，run 会现填。"""
        file = self.audit_path
        summary = load_json(str(file)) if file.is_file() else {}
        if tuple(str(summary.get(k)) for k in ("save_id", "revision")) != (str(self.who["save_id"]), str(self.who["revision"])):
            self.note("提醒", "AUDIT_OLD", f"体检摘要是 r{summary.get('revision')}，快照是 r{self.who['revision']}：红灯没核", fix="run 会重新体检", who="-")
            return
        self.mode = summary.get("mode")
        try:
            self.check_mode(summary)
        except pe.Halt as halt:
            self.note("现在", halt.code, str(halt.reason), fix=HELP[halt.code][2].replace("{again}", "run"), who="主控")
        red = [p for p in self.members if not self.healthy(jam_tolerance.narrow(summary, self.member_like(p)))]
        ignored = ("UNOBSERVABLE_MANUAL_CHECK", "MANUAL_CLEARANCE_INVALID", "MANUAL_FILE_", "UNKNOWN_BLIND", "NOT_BLIND")
        whole = jam_tolerance.narrow(summary, self.member_like(red[0])) if red else summary
        why = [b for b in whole.get("build_blockers") or [] if not str(b).startswith(ignored)]
        if red and why:
            can = "、".join(name for name, ok in (("补缺口", summary.get("gap_fill_allowed")), ("治堵", summary.get("traffic_fix_allowed"))) if ok is True) or "补缺口和治堵也不行"
            scoped_candidate = (self.pilot_retest_scope is not None
                                or any(item["code"] == "PILOT_SCOPED_LIVE_REQUIRED" for item in self.found))
            self.note("提醒" if scoped_candidate else "现在", "AUDIT_BLOCKED",
                      f"全城体检有红灯：{'、'.join(map(str, why[:8]))}。现在能做的：{can}",
                      ops=[op for op in self.phase_no if self.phase_no[op] in red], fix="先把红灯那几条处理掉；run 会重新体检，转好了就接着放", who="主控")

    def check_traffic(self) -> None:
        """堵点、车流、钟点。"""
        seen = self.seen
        base, tolerated = self.caps(seen) if self.members else (0, None)
        gate = bc.ReleaseGate(self.frame, self.state.get("released_at"))
        left = [s for _, steps in self.batches for s in self.left_in(steps)]
        homes = any(map(bc._is_housing, left))
        gate.feed(seen, self.frame, self.rules, homes, base, tolerated)

        def rate(key: str) -> str:
            count, population = seen.get(key), seen["population_with_move_in"]
            if type(count) is not int or count < 0:
                return "没读到"
            if type(population) is int and population > 0:
                return f"{count}（每千人 {1000 * count / population:.1f}）"
            return f"{count}（每千人未知）"

        text = (f"游戏 {seen['game_time']}：瓶颈 {seen['bottlenecks']}/{base if tolerated is None else max(base, tolerated)}、死锁 {seen['deadlocks']}、"
                f"行驶 {rate('driving_vehicles')}/{gate.lines['driving_vehicles_max']:g}、停驶 {rate('stopped_vehicles')}（观察）")
        deadlocks = seen["deadlocks"]
        deadlock_unread = type(deadlocks) is not int or deadlocks < 0
        if deadlock_unread or deadlocks:
            reading = "死锁读数未核实" if deadlock_unread else f"有死锁{pe._deadlock_text(seen) or ' ' + str(deadlocks)}"
            self.note("现在", "STOP_LINE", f"{reading}。{text}", ops=[s["op_id"] for s in left],
                      fix="先恢复死锁读数" if deadlock_unread else "首读即停，保持暂停" if self.pilot else "仅死锁触线时，run 会停止施工，走约 10 游戏分钟重读，散了且放量条件合格才能发", who="主控")
        out = {k: seen[k] for k in ("no_water", "sewage_backup", "no_power")}
        if any(type(v) is not int or v > 0 for v in out.values()):
            self.note("现在", "STOP_LINE", f"缺水 {out['no_water']}、倒灌 {out['sewage_backup']}、缺电 {out['no_power']} 栋（None 是没读到，按没过算）", fix="先修水电污", who="主控")
        if busy := gate.busy or gate.refused:
            worst = "；最堵的：" + "、".join(f"({q['position']['x']:.0f}, {q['position']['z']:.0f}) 排 {q['vehiclesQueued']} 辆" for q in seen["queues"][:3] if q.get("position")) if seen["queues"] else ""
            self.note("现在", "RELEASE_WAIT", f"{'、'.join(busy)}超线，要等降下来。{text}{worst}", fix="run 会放开游戏等，最多两天；等不来就先治堵", who="主控")
        elif not deadlock_unread and deadlocks == 0:
            self.note("提醒", "TRAFFIC_OK", text, fix="run 还要隔约 1 小时再读一次合格才放", who="-")
        if homes and not self.rules.get("housing_night") and not self.rules.get("evening_only"):
            self.note("提醒", "ZONING_HOUR", "0–8 点不放住宅：批准文件没有市长准许夜里放住宅的原话", fix="要夜里放，把市长原话写进 zoning_release 的 housing_night 和 basis", who="市长")

    def check_growth(self, snapshot: dict[str, Any]) -> None:
        """人口上限、学位、水电污、垃圾、病床和失业，按这张清单往前推。"""
        zones = {z["id"]: z for z in self.plan.get("zones", [])}
        facts, overview = city_facts.sections(snapshot), snapshot.get("city_overview") or {}
        population = overview.get("population")
        guess = lambda steps: city_plan._estimate([(zones[s["op_id"]], bc._area_ha(s)) for s in steps], 0)
        left = [(no, self.left_in(steps)) for no, steps in self.batches]
        for phase in sorted(set(self.phase_no.values())):
            pending = [s for _, steps in left for s in steps if self.phase_no[s["op_id"]] == phase]
            order = self.orders_of.get(phase)
            if pending and order and self.usable_growth_order(order):
                if reason := pe._population_breach(self.seen, pe._city_growth_seed(order), self.lines(phase)):
                    self.note("现在", "POPULATION_CAP", f"第 {phase} 期：{reason}", ops=(s["op_id"] for s in pending),
                              fix=FRAME_HELP["POPULATION_CAP"], who="市长")
                    continue
            homes = [s for s in pending if bc._is_housing(s)]
            if over := self.over_caps(homes):
                (room, cap, taken), people = self.cap_room(phase), guess(homes)["population"]
                self.note("现在", "POPULATION_CAP", f"第 {phase} 期人口上限 {cap}，按全城增量和住宅预留计入约 {taken:.0f} 人，到停手线还能带约 {max(0, room):.0f} 人；"
                          f"清单里还有 {len(homes)} 框住宅估 {people[0]}–{people[1]} 人，其中 {len(over)} 框放不下", ops=over, fix="先放别的期，或报市长改这一期上限", who="市长")
        total = guess([s for _, steps in left for s in steps])
        text = f"清单剩下的住宅估 {total['population'][0]}–{total['population'][1]} 人、岗位 {total['jobs'][0]}–{total['jobs'][1]}"
        unknown = total["unestimated_zone_ha"]
        self.note("提醒", "FORECAST", text + (f"；估不出的 {'、'.join(f'{k} {v:g} ha' for k, v in unknown.items())}" if unknown else ""), fix="按首日密度估，没算升级", who="-")
        for level, name in (("elementary", "小学"), ("highSchool", "中学")):
            seats = self.school_room(level=level)
            if seats is None:
                self.note("提醒", "SCHOOL_UNKNOWN", f"{name}学位：不知道（读不到）", fix="看教育信息视图", who="主控")
                continue
            used = 0.0
            for no, steps in left:
                used += guess([s for s in steps if bc._is_housing(s)])["population"][1] * seats[1]
                if used > seats[0]:
                    self.note(f"第 {no} 批", "SCHOOL_FULL", f"{name}学位还能收约 {max(0, seats[0]):.0f} 人，放到第 {no} 批时估要 {used:.0f} 人", fix=f"第 {no} 批前加建{name}" + (
                        "；不够时 run 自动扣下装不下的住宅" if level == "elementary" else "（run 不按中学拦）"), who="主控")
                    break
            else:
                self.note("提醒", "FORECAST", f"{name}学位还能收约 {seats[0]:.0f} 人，清单放完估要 {used:.0f} 人，够", fix="估算", who="-")
        water, garbage, health = (facts.get(k) or {} for k in ("water", "garbage", "healthcare"))
        winter = city_facts.winter_supply(facts.get("electricity"), facts.get("climate")) or {}
        added, parts = total["population"][1], []
        for name, used, room in (("供水", water.get("freshConsumption"), water.get("freshCapacity")), ("排污", water.get("sewageConsumption"), water.get("sewageCapacity")),
                                 ("冬季用电 MW", winter.get("demand"), winter.get("available")), ("垃圾", garbage.get("accumulationRate"), garbage.get("processingRate")),
                                 ("病床", health.get("sick"), health.get("patientCapacity"))):
            if not (population and city_facts._num(used) and city_facts._num(room)):
                parts.append(f"{name} 不知道")
                continue
            after = used * (population + added) / population
            broke = f"，约 {population * room / used:.0f} 人破线" if used > 0 else ""
            parts.append(f"{name} {used:.0f}→{after:.0f}/{room:.0f}{broke}")
            if after > room:
                self.note("提醒", "CAPACITY", f"{name}放完后估要 {after:.0f}，能力 {room:.0f}{broke}", fix="放到线之前先补设施", who="主控")
        self.note("提醒", "FORECAST", f"按每人用量推（没算工业）：{'；'.join(parts)}；公园 不知道", fix="估算，只供排序", who="-")
        slack, employed = city_plan._city_slack(snapshot), (snapshot.get("labor") or {}).get("employed")
        if slack and city_facts._num(employed):
            idle = max(0.0, slack[1] + total["labor"][1] - slack[0] - total["jobs"][0])
            rate = 100 * idle / (employed + slack[1] + total["labor"][1])
            self.note("提醒", "JOBLESS", f"放完后失业率估不超过 {rate:.1f}%，线是 {self.jobless_percent():g}%（现空缺岗位 {slack[0]:.0f}）",
                      fix="超线就把工业、商业排到住宅前面" if rate > self.jobless_percent() else "不用处理", who="主控" if rate > self.jobless_percent() else "-")
        else:
            self.note("提醒", "JOBLESS", "失业率和空缺岗位：不知道（读不到）。发送前失业率还读不到，run 会扣下住宅，只放工业商业", fix="看就业面板", who="主控")

    def check_roads(self, snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
        """只按快照核对未划分区的道路骨架，不依赖交通或人口读数。"""
        pending: dict[int, list[str]] = defaultdict(list)
        for _, steps in self.batches:
            for step in self.left_in(steps):
                pending[self.phase_no[step["op_id"]]].append(step["op_id"])
        if not pending:
            return None
        evidence: list[dict[str, Any]] = []
        checked = pe.check_zoning_roads(self.plan, snapshot, pending, approval=self.approval,
                                        order_folder=self.orders, revision_floor=self.floor(), road_evidence=evidence)
        for phase, halt in checked.items():
            self.note("现在", halt.code, halt.reason, ops=pending[phase], fix=FRAME_HELP[halt.code],
                      who="snapshot-analyst" if halt.code == "ROAD_READBACK_INCOMPLETE" else "施工员")
        return evidence

    def check_program(self, snapshot: dict[str, Any]) -> None:
        """工单、存档和桥。"""
        layout = [check_table.roads_digest(snapshot), check_table.facilities_digest(snapshot)]
        stale, revision, _ = self.rebuild_from(self.members, self.seen["frame"], layout)
        if stale:
            why = Counter(stale.values())
            self.note("提醒", "ORDERS_STALE", f"{len(stale)} 期工单要重编（{'、'.join(f'{k} {v} 期' for k, v in why.items())}），run 会自己编，每期约 20 秒"
                      + (f"；会用 revision {revision}" if revision > int(self.who["revision"]) else ""), fix="不用处理", who="-")
        for phase, order in self.orders_of.items():
            loose = [s["op_id"] for s in order["steps"] if s["expect"]["kind"] not in ("zone", "sim", "checkpoint") and s["state"] in ("sent", "unknown")]
            owed = [r for r in order.get("restore", []) if not r.get("ok")]
            if loose or owed:
                self.note("现在", "STEP_UNKNOWN", f"第 {phase} 期还有没了结的 {'、'.join(loose[:5]) or '拆掉没还的 ' + '、'.join(r['prefab'] for r in owed[:3])}",
                          fix="先用原来的施工命令做完这一期", who="施工员")
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH))
        if ledger and ledger["pending"]:
            self.note("现在", "BASELINE_FAILED", f"上一次存档或读档还没有结果（{ledger['pending']['slot']}）", fix="先跑 rollback_slots.py wait", who="施工员")
        version = city_facts.versions(snapshot)
        self.note("提醒", "VERSION", f"游戏 {version[0]}、桥 {version[1]}" if version else "桥版本：不知道", fix="不用处理", who="-")

    def report(self, snapshot: dict[str, Any] | None, road_evidence: list[dict[str, Any]] | None = None,
               zone_evidence: dict[str, Any] | None = None) -> dict[str, Any]:
        current = [item for item in self.found if item["when"] == "现在"]
        blocked = {op for item in current for op in item["ops"]}
        globally_blocked = any(not item["ops"] for item in current)
        out = {"ok": not current, "at": now_iso(), "zones": str(self.zones_path),
               "revision": snapshot and str(snapshot.get("revision")), "snapshot_id": snapshot and check_table.snapshot_id(snapshot),
               "game_time": self.seen.get("game_time"), "problems": self.found,
               "batches": [{"no": no, "frames": len(steps), "ha": _ha(steps), "kinds": _by_kind(steps),
                            "can_send": len(left := [s for s in self.left_in(steps) if s["op_id"] not in blocked] if self.state and not globally_blocked else []),
                            "can_send_ha": _ha(left)}
                           for no, steps in self.batches]}
        if road_evidence is not None:
            counts = Counter(item["status"] for item in road_evidence)
            out["road_readback"] = {"counts": {k: counts[k] for k in ("BUILT", "MISSING", "UNKNOWN")}, "segments": road_evidence}
        if zone_evidence is not None:
            out["zone_readback"] = zone_evidence
        if self.pilot:
            out["pilot"] = {"bindings": self.pilot_binding, "proof": self.pilot_proof, "retest": self.pilot_retest,
                            **({"retest_order_scope": self.pilot_retest_scope} if self.pilot_retest_scope else {})}
        dump_json(out, str(self.home / "check.json"))
        return out

    def check_text(self, out: dict[str, Any]) -> list[str]:
        now = [i for i in out["problems"] if i["when"] == "现在"]
        lines = [f"开工前检查：{self.zones_path.name}，快照 r{out['revision']}，游戏 {out['game_time']}（{self.mode or '模式未读到'}）。现在就挡的 {len(now)} 条，一次列全"]
        if out["snapshot_id"]:
            lines.append(f"snapshot_id {out['snapshot_id']}")
        if readback := out.get("road_readback"):
            counts, segments = readback["counts"], readback["segments"]
            if segments:
                lines.append(f"快照道路核对已证 {counts['BUILT']} 段、缺失 {counts['MISSING']} 段、未证 {counts['UNKNOWN']} 段")
                proven = [row for row in segments if row["status"] == "BUILT" and row["reason"] != "MATCHED"]
                if proven:
                    examples = "、".join(f"第 {row['phase']} 期 {row['op_id']}（{row['reason']}）" for row in proven[:4])
                    lines.append(f"换型、复接等已证 {len(proven)} 段，包括 {examples}{'…' if len(proven) > 4 else ''}")
        if readback := out.get("zone_readback"):
            counts = readback["counts"]
            lines.append(f"快照逐格可核 {readback['verifiable_frames']}/{readback['total_frames']} 框，"
                         f"已划 {counts['BUILT']}、确缺 {counts['MISSING']}、部分 {counts['PARTIAL']}、未证 {counts['UNKNOWN']}")
        lines += [f"第 {b['no']} 批：{b['frames']} 框 {b['ha']:g} ha（{b['kinds']}），能放 {b['can_send']} 框 {b['can_send_ha']:g} ha" for b in out["batches"]]
        order = {"现在": 0, "提醒": 2}
        for number, item in enumerate(sorted(out["problems"], key=lambda i: order.get(i["when"], 1)), 1):
            size = f"（{item['frames']} 框 {item['ha']:g} ha）" if item["frames"] else ""
            tail = f"。改法：{item['fix']}；谁定：{item['who']}" if item["who"] != "-" else ""
            lines.append(f"{number}. [{item['when']}] {item['code']}{size} {item['what'] if len(item['what']) <= 420 else item['what'][:419] + '…'}{tail}")
        detail = "全部框号和道路结果" if "road_readback" in out else "全部框号"
        lines.append(f"明细（含{detail}）：{self.home / 'check.json'}")
        lines.append(f"下一步：{'先解掉 [现在] 的几条，再' if now else ''}跑 {self.again}")
        return lines


def _grouped(held: dict[str, tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
    out: dict[tuple[str, str], list[str]] = {}
    for op, (code, why) in held.items():
        out.setdefault((code, why), []).append(op)
    return out


class _SnapshotBridge:
    """离线检查时拿快照当桥读，读法和现场同一套。"""
    BLOCKS = {"/city/overview": "city_overview", "/city/traffic": "traffic", "/city/vehicles": "vehicles", "/city/labor": "labor",
              "/city/notifications": "notifications", "/state": "state", "/city/facts": city_facts.BLOCK}

    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot

    def read(self, path: str, **_: Any) -> dict[str, Any]:
        block = self.snapshot.get(self.BLOCKS.get(path, ""))
        if not isinstance(block, dict):
            raise pe.Halt("BRIDGE_READ_FAILED", f"快照里没有 {path}")
        return block

    def call(self, method: str, path: str, params: dict[str, Any], **_: Any) -> tuple[int, Any]:
        block = self.snapshot.get(city_facts.BLOCK)
        return (200, block) if path == "/city/facts" and isinstance(block, dict) else (404, None)


def command(args: Any, transport: Callable[..., Any] | None = None) -> int:
    """build_campaign.py 的 check、run、status 带 --zones 时走这里。"""
    try:
        job = ZoneRelease(args.plan, args.approval, args.zones, batch=args.batch, until=getattr(args, "until", None),
                          max_ha=getattr(args, "max_ha", None), stop_on_deadlock=getattr(args, "stop_on_deadlock", False),
                          pilot=getattr(args, "pilot", None), pilot_previous=getattr(args, "pilot_previous", None),
                          pilot_snapshot=getattr(args, "snapshot", None), pilot_retest=getattr(args, "pilot_retest", False),
                          transport=transport)
        if args.command == "check":
            if getattr(args, "pilot_template", False):
                dump_json(job.pilot_template())
                return 0
            out = job.check(args.snapshot)
            print("\n".join(job.check_text(out)))
            return 0 if out["ok"] else 2
        if args.command == "status":
            print("\n".join(job.status()))
            return 0
        result = job.run()
    except pe.Halt as halt:
        what, who, then = explain(halt.code, "原来那条命令")
        print(f"结果：{halt.code}：{what}\n原因：{_reason_text(halt.reason, 700)}\n谁来解：{who}。下一步：{then}")
        return 2
    except work_order_lock.LockError as exc:
        print(f"结果：PILOT_LOCK：无法核对正式工单锁或回滚台账\n原因：{exc}")
        return 2
    except (OSError, ValueError) as exc:
        print(f"结果：BAD_INPUT：{HELP['BAD_INPUT'][0]}\n原因：{exc}\n谁来解：主控。下一步：改好文件后再跑")
        return 2
    print("\n".join(job.receipt(result)))
    return 0 if result["ok"] else 2
