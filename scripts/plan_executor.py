#!/usr/bin/env python3
"""plan_executor.py — 把市长批准的一期总规编成工单，逐步施工、逐步核对，中断后可续办。

文件：方案在 <目录>/plans/ 下时，工单固定写到 <目录>/work-orders/<proposal_id>-p<分期>.json。每期只有一张工单。
同一张工单同一时间只能跑一个进程；工单锁由 builder-ops 用 work_order_lock.py 取得和释放，本脚本只核对。

步骤状态：pending → sent → ok | failed | unknown
  - 发请求前先把 sent 写盘。重启时看到 sent 或 unknown，先等桥工具空闲，再按坐标回读，之后才决定补发。
  - failed 停在原位，不再自动重试：失败满 2 次，或游戏回报成功而现场对不上。
  - 实体编号读档后会变，所以步骤里不存编号，一律按坐标现查。

一次编几期（compile --phases）：整城校验和各期共用的计算只做一遍。整城校验不过一期都不写；单期编不成（没批准、revision 没加一等）
不影响其余。编完给一张清单，写明每期能不能开工、被什么挡、谁来解、下一步跑什么。相邻设施、地基路段和待还清单取自前面各期的工单，
编单时填一次，每次开工取锁后再填一次。清单的 list 是给人看的，不放行任何东西。

换方案版本（refresh）：没变的期沿用旧工单，只换方案指纹；变了、没动过工的当场重编；动过工的列为“须升版”，照旧 revision 加一、重采再编。
“没变”按新方案重算的步骤和接头逐项比，另要快照、存档、revision、程序指纹（compile_tools.py）、批准和整城校验都对得上。

分轮续办：遇到检查点、failed 或读回旧档时，revision 加一、重新采集并跑 full 体检，再用新快照对同一期重新 compile。
现场已有的步骤回读后直接记 ok，不会重复建造。方案改过后不再需要的旧成果列在工单的 orphaned，verify 查它们是否还在。
编制后续分期时，前面各期的道路须已在快照里。

连续的道路步骤会一次预演、一次建成（/build/network，全有或全无），每步仍各记各的状态。桥没有这个接口、步骤带
demolish_approval，或加了 --no-batch 时逐段修。整批被拦时一段都不建，reason.by_step 写明是哪几步。
整批预演里有端点没接到该接的路时不停工，这一批自动改走逐段；逐段仍接不上才报 NOT_JOINED。轨道的端点没接上站口或该接的
轨道时直接停在 NOT_JOINED，改端点标高；连续施工时只把点到的几段改逐段。体检有红灯时照样成片，
每步仍要过逐单批准；预演要拆东西的段退回逐段。连续多期施工用 build_campaign.py。

每步先走真预演，verdict 为 pass 或下述可放行的 needs_approval 才发正式请求。

自长建筑（划区后自己长出来的楼，判法见 city_plan.is_growable）挡了施工就直接拆：不停工、不报批、不用还，明细记进工单的
removed，回执只报拆了几栋。预演被挡（blocked）而挡路的全是自长建筑时，先逐栋拆掉、重新预演，再照常施工，成片施工一次拆完再整批
重预演；重预演仍不过就停，不再拆第二轮。清单里有一项是设施、受保护、认不出或清单不全，一栋都不拆，照旧停在 PREVIEW_BLOCKED。
修路拆掉或切开的道路、快速路和设施（预演的 result.deleted、willDemolish）记进工单的 restore 清单，不停工，恢复运行前还回去。
只有两种当场停：拆到地图自带的遗迹、地标（DEMOLISH_PROTECTED）；拆到水、电、排污、医院、消防、学校、车站车库而预制件查不到
（DEMOLISH_UNREPLAYABLE）。清单看不全、读不出拆了什么也停。needs_approval 只含道路和建筑时按这条规则自动放行并记账；
含管线、轨道等其他对象，仍要在工单的该步骤里加
  "demolish_approval": {"approved_by": "市长", "evidence": "……", "items": 预演 willDemolish.items 原样照抄}
划区的预演只因框里有占用格才是 needs_approval、什么都不拆时直接放行：改分区后游戏只清分区不符的自长建筑，设施、标志性建筑、地标、
电杆都不受影响。正式请求不带 allowDemolish，预演以后才冒出来的拆除仍会被桥拒绝。随后会被清掉的自长建筑记进该步骤的
result.zoned_over，并入回执的栋数，和已经拆掉的分开写。zones 里把区划写成 None 或 Unzoned 等于退区，不走这条，照旧停。
推进模拟（growth、observe、检查点之后）和本期收尾前核对有没有还回去，没有就保持暂停、停在 RESTORE_PENDING。体检只许补缺口时不拆。

航空线和货运线走 /transit/routes/create，发前按现场认各站实体号（外部连接查 /transit/stops，设施查同名建筑）；客运 ship、
ferry 要带 transitShipFerry 能力的桥，没有就记 BRIDGE_UNSUPPORTED 跳过。
退区（dezones）：清单里的楼一栋一步先拆（记进 removed，不用还回去），再整框发 zone=None。发前框内有 from 以外的区划停在
DEZONE_MISMATCH；占用格靠预演拦（NEEDS_APPROVAL），没有真预演不发。

现状道路改建和拆除（roadworks）是永久改动：本来要改的路段和连带拆到的自长建筑、一般设施记进工单的 removed 清单，不用还回去；
关键设施、别的道路仍按上面的规则。一步按现场对应几段路，分几次发（回读 partial）；改建和配套新路做一半时保持暂停。
道路升级（upgrades）：带 roadUpgradeEdit 能力的桥增量写；现装桥整段覆盖写，发前看两端禁转、斑马线。读得回升级标志才按现场认定，
读不回只认回执（result.verified=receipt_only，验收时到游戏里看）。桥说升级做不出效果的（预演或回执 effective=false，读回里
该项不在路型掩码内）停在 UPGRADE_NOT_EFFECTIVE，不记为建成。电车轨（tram）另看读回的 lanes.hasTram，标志在、轨没长出来也不算。

预演带接不上路、轨道、港口或取不到水的警告时停在 PREVIEW_WARNING；核实过可以接受的，在该步骤里加 "accept_warnings": ["警告码"]。
推进模拟每段不超过 1 游戏小时，每段之后按步骤的 stop_lines 读停手线，触线停在 STOP_LINE。批与批、步之间帧号或暂停状态变了停在
SIM_ADVANCED。人口上限在续跑时从“现在的人口减去本期已带来的人”算起，见 settle_growth；回执 population_quota 写明用了多少。

--baseline 须是本城、在本次 compile 之后保存的存档。新桥（/state 有 session）还要求它由 rollback_slots.py save
存下，并在回滚台账里登记为本工单、本 revision；旧桥也用 rollback_slots.py save 存，但不登记，仍只看城名和时间。

城里有 5,000 人以上时，划区前先看一眼：有瓶颈、死锁或读不到路况停在 ZONING_BUSY，游戏时间 0 点到 8 点划住宅停在 ZONING_HOUR（迁入潮会叠上早高峰）。
确有理由要划的用 --zone-anyway 写依据，对本次运行的划区都有效，会记进步骤；有死锁时不许破例。白天平峰的连续读数和其余放量条件仍由人看（05 册 §3.6）。

拆设施、搬迁、环岛（removals 的 building、stop、tree、net，relocations，roundabouts）见 plan_rework.py、rework_run.py：拆之前现查点名、线路、
断供；搬迁先建新、验收过才拆旧，先拆后建的记进 restore（kind=swap），新的没建成不推进、不放开；回执的 relocations 写做到哪、停用多久、
什么没带过去，relocation_open 非空就是旧的拆了新的没建成。

买地、删线删区、改现有行政区和建成后设置（CHANGE_KINDS）不修东西：发送前读现值记进步骤的 result.before（删除记
result.removed），已是目标记完成不发，回读相等才算完成。它们没有预演，须 --without-preview。税率和收费（2 个月）、删线（3 个月）
还在冷却期的记 IN_COOLDOWN 跳过、不停整期；做成的在回执 interventions 里给出 record_metrics.py --intervention 参数串，
下次采集时照抄登记。同一旋钮更晚分期已经设过的，早期步骤不再发旧值，verify 按最后应生效的值核对。

资源开采区分两步：先放占位建筑（route 同为 /build/specialized-area，路段编号、侧别和 t 按现场认），再按多边形重画。两步都用
开采区清单回读。预演走 /build/preview/specialized-area，没有这条路由的桥只回 404，不会改城市。这时放置那步退回原端点带 dryRun，
只算落点不建；重画那步旧桥会忽略 dryRun 直接改，不发，改走 --without-preview。体检没放行时两步都不发，预演也不发。

--without-preview 写市长批准免预演的依据。桥没有某类预演时才会用到：旧桥，以及分区政策。

短暂停（--brief）：游戏尽量一直跑。run 离线核对都过了才自己停下；每次停下后先按停手线读数；停得久了在两个施工单元
之间放开一会儿再停；结束时放开（放开见 sim_hold.py，到时自动停）。有没了结的步骤、拆了没还回去、快速路匝道立交或改建这一组
只做了一部分、城里没居民时不放开；补缺口单和治堵单带着红灯施工，不查停手线、中途不放开，额度用完时保持暂停等续办；推进到一半额度用完时放开
不超过 1 游戏小时，下次续办先停下读停手线；结果未定、回读不符、停手线等停工也保持暂停。回执和 last_stop 的 simulation 写明
放开了没有。现场比编工单用的快照晚超过 12 游戏小时（本工单推进走过的不算）停在 SNAPSHOT_STALE。observe --brief 同样自己停下，看完放开。

用法
  plan_executor.py compile --plan P --phases 14,16,105-112 --snapshot S [--approval A]   （只编一期写 --phase N）
  plan_executor.py refresh --plan P [--phases …] [--approval A] [--snapshot S]
  plan_executor.py run --wo W --lock-token T --baseline pre_wo_slot_1 [--max-ops 40] [--max-seconds 90]
                       [--without-preview "依据"] [--tia-receipt R] [--gap-fill-approval G] [--no-batch]
                       [--skip 步骤编号 … --skip-reason 原因] [--zone-anyway "依据"] [--brief]
 plan_executor.py observe --wo W --lock-token T --hours H --out F [--interval 1.0] [--max-seconds 90] [--population-add-max N] [--stop-on-faults | --keep-observing-faults]
                           [--brief]
  plan_executor.py verify --wo W (--role snapshot-analyst | --lock-token T) [--snapshot 施工前快照]
  plan_executor.py status --wo W
  plan_executor.py preview --plan P (--phase N | --ids … | --draft D) [--vary V] --out F   只预演、可试多个变体，见 plan_preview.py
"""
from __future__ import annotations

import argparse
import copy
import functools
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_capacity  # noqa: E402
import city_facts  # noqa: E402
import local_traffic_observe  # noqa: E402
import city_plan  # noqa: E402
import plan_buildings  # noqa: E402
import popups  # noqa: E402
import compile_tools  # noqa: E402
import consultation  # noqa: E402
import deadlock_recheck  # noqa: E402
import forecast_trends  # noqa: E402
import jam_tolerance  # noqa: E402
import order_list  # noqa: E402
import plan_clearance  # noqa: E402
import plan_review  # noqa: E402
import plan_rework  # noqa: E402
import record_metrics  # noqa: E402
import repair_incidents  # noqa: E402
import rework_run  # noqa: E402
import sim_hold  # noqa: E402
import source_contract as sc  # noqa: E402
import work_order_lock  # noqa: E402
import zoning_road_readback  # noqa: E402
from _common import dist, dump_json, identity_of, load_json, now_iso  # noqa: E402
from gap_fill import LIFELINES  # noqa: E402
from zoning_grid import Grid  # noqa: E402

MAX_ATTEMPTS = 2
TIMEOUT_S = 15.0  # 桥自己最多等主线程 10 秒，留余量好收到它的 503
BATCH_TIMEOUT_S = 35.0  # 成片路网桥最多等 30 秒
BATCH_ID_MAX = 80  # 成片路网接口的段编号上限；更长的步骤逐段修
BATCH_MAX, BATCH_SPAN_M = 60, 2000.0  # 一批的段数和包围盒对角线，工程初值，待实机校准；比桥的上限小，失败时牵连的步骤少些
FRAMES_PER_HOUR = 262144 / 24  # RequestHandlers.Meta.cs 的 kFramesPerHour
TOOL_WAIT_TRIES, TOOL_WAIT_S = 10, 0.5
REPLACE_WAITS_S = (0.05, 0.1, 0.2, 0.4, 0.8)  # 存盘被占用时每次重试前等多久，合计不到 2 秒
SIM_POLL_S = 1.0
SIM_SLACK_FRAMES = 64  # 桥把小时换算成帧时会舍去零头

# 短暂停
HOLD_S, BREATH_S = 20.0, 15.0  # 停满 HOLD_S 秒又允许放开时，放开 BREATH_S 秒再停
RED_RUN_ON_H = 2.0  # 补缺口、治堵做完后先走这么久，看缺口和堵点消没消（同 SETTLE 的 1–2 游戏小时）
SNAPSHOT_STALE_H = 12.0  # 现场比编工单用的快照晚这么多游戏小时就要重采，项目初值
# 拆除、搬迁没有动手就挡下的：旧的还在。
REWORK_KEPT = ("REMOVAL_TARGET_NOT_FOUND", "REMOVAL_NOT_NAMED", "REMOVAL_IN_USE", "REMOVAL_LAST_ONE", "REMOVAL_UNREADABLE", "REMOVAL_COLLATERAL",
               "REMOVAL_REBUILT", "REMOVAL_AMBIGUOUS", "REMOVAL_KIND_MISMATCH",
               "RELOCATION_PENDING", "RELOCATION_NOT_READY", "RELOCATION_NEW_BLOCKED", "RELOCATION_NOT_CARRIED", "RELOCATION_UNREADABLE")
# 停在这些代码时，_why_hold 查过没有半截工程才放开；不在其中的一律保持暂停。
RELEASE_CODES = frozenset({
    "PHASE_DONE", "LIMIT_REACHED", "CHECKPOINT",
    # 以下是没建成任何东西就挡下的。体检和批准不放行：
    "AUDIT_BLOCKED", "GAP_FILL_ONLY", "TRAFFIC_FIX_ONLY", "LIFELINES_FIRST", "GAP_FILL_APPROVAL_REQUIRED",
    "TRAFFIC_FIX_APPROVAL_REQUIRED", "TIA_REQUIRED", "TIA_IDENTITY_MISMATCH", "TIA_PLAN_MISMATCH", "TIA_DENIED",
    "TIA_HOUSING_MISMATCH", "TIA_SITE_MISMATCH", "JAM_TOLERANCE_INVALID",
    # 预演挡下。NEEDS_APPROVAL 也可能是正式请求被桥整个拒绝（步骤退回待办）；NOT_JOINED 在建成后出现时步骤记 failed，
    # _why_hold 会拦住。
    "ZONING_BUSY", "ZONING_HOUR", "PREVIEW_BLOCKED", "PREVIEW_WARNING", "PREVIEW_UNAVAILABLE", "NEEDS_APPROVAL", "NOT_JOINED", "STOP_OFF_TARGET",
    "STOPS_COLLAPSED", "LINE_NO_DEPOT", "LOT_ROAD_NOT_FOUND", "LOT_OFF_TARGET", "EXTRACTOR_NOT_FOUND",
    "LINE_NOT_FOUND", "LINE_AMBIGUOUS", "LINE_POLICY_UNKNOWN", "SCHEDULE_UNSUPPORTED", "VEHICLE_UNKNOWN", "SETTING_UNKNOWN",
    "SETTING_OUT_OF_RANGE", "REQUEST_REFUSED",
    "JUNCTION_UNSUPPORTED", "JUNCTION_INCOMPLETE", "APPROACH_NOT_FOUND",
    "BRIDGE_UNSUPPORTED", "UPGRADE_WOULD_ERASE", "UPGRADE_NOT_EFFECTIVE", "UPGRADE_TARGET_NOT_FOUND", "ROADWORK_TARGET_NOT_FOUND",
    "ROUTE_STOP_NOT_FOUND", "DEZONE_MISMATCH", "DEZONE_TARGET_NOT_FOUND",
    # 拆除清单不许拆或看不清
    "DEMOLISH_PROTECTED", "DEMOLISH_UNREPLAYABLE", "DEMOLISH_TRUNCATED", "DEMOLISH_UNREADABLE",
    "GROWABLE_NOT_DEMOLISHED",  # 回读确认楼还在、路没有发出
    "FACILITY_UNAVAILABLE", "FACILITY_UNVERIFIED",
    *REWORK_KEPT, "RING_COLLATERAL",
    "NOTHING_GENERATED",  # 划区预演说一格都不会变，没有发出
})
MAYOR_HOLD = "MAYOR_HOLD"  # 会诊记录扣着、市长还没放行的步骤：不发，其余照做
# 开工核对停在这些代码时，现场没有异常，恢复成停下前的样子。
RESTORE_CODES = frozenset({"BASELINE_NOT_FOUND", "BASELINE_STALE", "BASELINE_NOT_REGISTERED", "SNAPSHOT_STALE",
                           "SKIP_INVALID"})
# keep_going 时可以记下跳过的停工：请求没有发出，或结果已经确知。另有 TIA_*、*_APPROVAL_REQUIRED，见 _skippable。
SKIP_CODES = frozenset({
    "PREVIEW_BLOCKED", "PREVIEW_WARNING", "PREVIEW_UNAVAILABLE", "NEEDS_APPROVAL", "NOT_JOINED", "STOP_OFF_TARGET",
    "STOPS_COLLAPSED", "LINE_NO_DEPOT", "DEMOLISH_PROTECTED", "DEMOLISH_UNREPLAYABLE", "DEMOLISH_TRUNCATED",
    "DEMOLISH_UNREADABLE", "DEVIATED", "STEP_FAILED", "RETRY_LIMIT", "DISTRICT_NOT_FOUND", "AUDIT_BLOCKED",
    "GAP_FILL_ONLY", "TRAFFIC_FIX_ONLY", "LIFELINES_FIRST", "LOT_ROAD_NOT_FOUND", "LOT_OFF_TARGET", "EXTRACTOR_NOT_FOUND",
    "JUNCTION_UNSUPPORTED", "JUNCTION_INCOMPLETE", "APPROACH_NOT_FOUND",
    "BRIDGE_UNSUPPORTED", "UPGRADE_WOULD_ERASE", "UPGRADE_NOT_EFFECTIVE", "UPGRADE_TARGET_NOT_FOUND", "ROADWORK_TARGET_NOT_FOUND",
    "ROUTE_STOP_NOT_FOUND", "DEZONE_MISMATCH", "DEZONE_TARGET_NOT_FOUND",
    "GROWABLE_NOT_DEMOLISHED",  # 回读确认楼还在、这一步没发出
    "FACILITY_UNAVAILABLE", "FACILITY_UNVERIFIED",
    *REWORK_KEPT,
    "NOTHING_GENERATED",
})
SKIP_CODES |= plan_buildings.HALT_CODES
RELEASE_CODES |= plan_buildings.HALT_CODES
UNSUPPORTED_CODES = ("JUNCTION_UNSUPPORTED", "BRIDGE_UNSUPPORTED")  # 当前桥做不了：记下绕过，不算失败
PERMANENT_KINDS = city_plan.ROADWORK_KINDS  # 永久改动：连带拆到的自长建筑和一般设施只记账，不用还回去
REPLACE_MAX = 50  # RequestHandlers.Roads.cs：一次换路的段数上限
NET_REPLACE_MAX = 30  # RequestHandlers.NetReplace.cs：一次换轨道的段数上限
PARTS_MAX = 50    # 一步分多次发的次数上限

# 回读容差，工程初值，待实机校准。道路端点用桥的吸附距离。
MID_TOLERANCE_M = 3.0
BUILDING_TOLERANCE_M = 4.0
BLOCKED_ERRORS_MAX = 20  # 跳过一步时最多留下这么多条预演报错
UNZONED_NAMES = ("none", "unzoned")  # 划成这两个名字等于退区：桥的 None 和区划目录里 areaType 为 None 的 Unzoned
ZONE_LOT_REACH_M = 100.0  # 划区找框内建筑时，搜索圆在框外多放的距离：大设施的中心可能在框外
BUILDING_NEAR_M = 16.0  # 最小地块 2 格；同名建筑比这还近，只能是同一座放偏了
STOP_TOLERANCE_M = 8.0
CORNER_TOLERANCE_M = 4.0
EDGE_HALF_M = 150.0  # 桥按路段中点筛选，查询范围要多留半段路
MEET_REACH_M = 50.0  # 两条路该相接处附近这么远以内有共用路口就算接上；小夹角相交时，路口会落在几何交点之外十几米
LOT_ROAD_M = 2.0  # 现场路段离方案里的挂点不超过它，才认作占位建筑要挂的那段
LOT_SEARCH_M = 600.0

# 预演带这些警告，说明建了也接不上路、轨道、港口或取不到水。其余（NoBicycleAccess、TightCurve、SteepSlope、ShortDistance、
# OverlapExisting 等）只记进步骤的 preview，不停工。水电污接没接上预演不给警告，由推进中的停手线和 verify 查。
BLOCKING_WARNINGS = frozenset({"NoRoadAccess", "NoCarAccess", "NoPedestrianAccess", "NoTrainAccess", "NoTrackAccess",
                               "NoCargoAccess", "NoPortAccess", "NoWater", "NoGroundWater", "BlocksConnection"})

_DEFINITION_CORE_ROUTES = frozenset({"/build/place", "/build/place/roadside", "/build/place/shoreline", "/build/zone"})
_DEFINITION_TOOL_GROUP = {
    **dict.fromkeys(("/build/road", "/build/junction", "/build/upgrade", "/build/demolish", "/build/district",
                      "/build/building-upgrade", "/build/rebuild"), "scopedStableForeignDefinitions"),
    "/build/road/connect": "scopedRoadDefinitions", "/build/network": "scopedRoadDefinitions",
    "/build/road/replace": "scopedRoadDefinitions", "/build/net/replace": "scopedRoadDefinitions",
    "/build/specialized-area": "scopedAreaDefinitions",
    "/transit/stops/place": "scopedTransitDefinitions", "/transit/lines/create": "scopedTransitDefinitions",
    "/transit/routes/create": "scopedTransitDefinitions", "/transit/work-routes/create": "scopedTransitDefinitions",
}

# 拆除放行（市长 2026-12-24）。地图自带的遗迹、奇石和地标按 city_plan.is_protected 认。
# 水、电、排污、医院、消防、学校、车站车库。拆了须重放，预制件查不到就停。
CRITICAL_WORDS = ("pumpingstation", "watertower", "powerplant", "powerstation", "windturbine", "transformer", "substation",
                  "sewage", "wastewater", "hospital", "clinic", "firehouse", "firestation", "school", "college",
                  "university", "busdepot", "tramdepot", "subwayyard", "trainyard", "busstation", "tramstation",
                  "subwaystation", "trainstation")
DEMOLISH_MATCH_M = 1.0  # 退区拆楼按预制件名和位置认，清单照抄快照
REPLAY_RADIUS_M = 200.0  # 重放的关键设施算“原位附近”的范围，工程初值
RECONNECT_MARGIN_M = 400.0  # 查两端是否仍连通时，在两端外扩多远，绕得更远的不算接回

GROWTH_SEGMENT_H = 1.0
# 放地把关，docs/manual/05-zoning-and-housing.md §3.6。特拉普 2026-12-24 单城两批：划住宅后约 2 小时起堵，6–8 小时散完，
# 凌晨 4 点放的一批正好叠上早高峰。冷启动城市车少，不查。单城初值。
ZONE_CHECK_POPULATION, ZONE_CLOSED_HOURS = 5000, (0, 8)
# 推进模拟的停手线缺省值，工单 sim 步骤的 stop_lines 可改；人口上限和比例只许收紧。
# 瓶颈两项出自 docs/manual/05-zoning-and-housing.md §3.6（单城项目初值）：迁入潮里的瓶颈多在数小时内自行消退，
# 只有连续这么多游戏小时都不少于这么多处、且没有减少才停。
GROWTH_STOP_LINES = {"population_ratio": 0.8, "bottlenecks_min": 8, "bottlenecks_hours": 4, "deadlocks_max": 0,
                     "no_water_max": 0, "sewage_backup_max": 0, "no_power_max": 0}
# 续跑时估本期自己带来多少人（docs/manual/05-zoning-and-housing.md §3.5）：户数 ∝ 地块格数×[1+0.25×(等级−1)]，低密一栋一户；每格几户
# 按本存档快照现算，不用别城的数。户均人数取本存档的，不低于 2.1（单城实测的上界，初值，待市长确认）。
GROWN_HOME = re.compile(r"Residential(Low|Medium)\d*_L([1-5])_(\d+)x(\d+)")
PERSONS_MIN = 2.1
OUTAGE_ICONS = {"no_water": "Water Notification", "sewage_backup": "Sewage Notification", "no_power": "Electricity Notification"}
# 设施头上的这些图标说明它没挂接上路、水、电、污。
FAULT_ICONS = re.compile(r"Not Connected$|^No (Road|Car|Pedestrian|Train|Track) Access$|^(Electricity|Water|Sewage) Notification$")

BASELINE_SLOT = re.compile(r"pre_wo_slot_[1-5]")
LIFELINE_WORK = {"road", "path", "power", "pipe", *city_plan.UTILITY_SERVICES}
PLACE_ROUTES = ("/build/place", "/build/place/shoreline", "/transit/stops/place")
HINTS = ("ends", "placed_at", "sent_frame", "sent_at", "sent_revision", "zone_anyway", "before", "removed", "done", "zoned_over",
         "installed_before", "aim", "carry", "gone", "parking_dispatched", "parking_readback",
         "order_scope_preview_diagnostic", "order_scope_preview_diagnostic_first_failure",
         "construction_preview_refusal")  # 诊断只随未变步骤留档，不作新验收
# 买地、删除、改现有行政区和建成后设置：不修东西，发送前读现值，回读相等才算完成。
CHANGE_KINDS = ("tiles", "line_removed", "district_removed", "district_shape", "district_renamed", "line_setting", "setting",
                *plan_buildings.DRY_KINDS)
TICKET_POLICY, COUNT_POLICY = "Route Ticket Price", "Route Vehicle Count"  # 线路面板的票价和车辆数滑块
SUSPEND_POLICY = "Route Out of Service"  # 停运开关（RouteOption.Inactive）；预制件名未实机核对
SETTLE = "水电统计在暂停时不更新：先让模拟走 1–2 游戏小时，再暂停、重新采集"
TIA_SAMPLING = ("取样顺序（做过的不用重来）：本期道路修完、停在检查点时做首次路口取样；让模拟再走至少 1 游戏日，期间不改这些路口的道路；"
                "然后 revision 加一、重新采集体检并 compile，用新工单的 run_id 和 revision 追加第二次取样；"
                "再出核对单请市长签字，生成写有本方案 plan_sha256 的回执，用 --tia-receipt 续办")


class Halt(Exception):
    """停在原位。reason 原样写给主控：桥的响应不改写。"""

    def __init__(self, code: str, reason: Any) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


plan_buildings.Halt = Halt


def _blocked_errors(halt: Halt, op_id: str) -> dict[str, Any]:
    """预演拒绝这一步的全部报错，精简后随跳过原因存进工单：reason 只留得下第一条。没有报错清单的返回空。"""
    reason = halt.reason if isinstance(halt.reason, dict) else {}
    by_step, body = reason.get("by_step"), reason.get("body")
    if isinstance(by_step, dict):
        found, total = by_step.get(op_id), 0
    else:
        body = body if isinstance(body, dict) else {}
        found = [e for key in ("errors", "batchErrors") for e in body.get(key) or []]
        total = body.get("errorCount") if type(body.get("errorCount")) is int else 0
    if not isinstance(found, list) or not found:
        return {}
    rows = []
    for error in found[:BLOCKED_ERRORS_MAX]:
        if not isinstance(error, dict):
            rows.append({"type": str(error)[:80]})
            continue
        at, entity = error.get("position"), error.get("entity")
        rows.append({"type": error.get("type"),
                     "position": [round(at[k], 2) if isinstance(at.get(k), (int, float)) else None for k in "xyz"] if isinstance(at, dict) else None,
                     "entity": entity.get("index") if isinstance(entity, dict) else None,
                     **({"hits": entity["prefab"]} if isinstance(entity, dict) and entity.get("prefab") else {}),
                     "previewPrefab": error.get("previewPrefab")})
    return {"errors": rows, "error_count": max(total, len(found))}


class _Cleared(Exception):
    """挡路的自长建筑刚拆掉，这一步要重新预演。"""


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ------------------------------------------------------------------ 编制工单

def _tia_kind(zone: dict[str, Any]) -> str | None:
    """区划名与 density 对不上的，validate 已经拒绝。"""
    if zone["density"] != "high":
        return None
    return "high_density_housing" if city_plan._is_dense_housing(zone) else "commercial_intensification"


def _token(prefab: str | None, kind: str) -> str:
    """补缺口清单里的称呼。站牌可以不写预制件，这时按类型认。"""
    return prefab or f"stop:{kind}"


_EXPANDED: dict[tuple[str, int], str] = {}  # (方案指纹, 分期) → 展开结果
_LAID: dict[str, Any] = {}  # 方案指纹 → city_plan.layout，只留最近一份


def _plan_steps(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """本期步骤，加上放行判断要用的工程类别。run 会重算一遍，核对工单没有偏离批准的方案。每次返回新副本。"""
    plan = plan_rework.expanded(plan)
    key = city_plan.plan_sha256(plan), phase
    if key not in _EXPANDED:
        _EXPANDED[key] = json.dumps(_expand(plan, phase, _layout(plan)))
    return json.loads(_EXPANDED[key])


def _layout(plan: dict[str, Any]) -> tuple[Any, ...]:
    key = city_plan.plan_sha256(plan)
    if key not in _LAID:
        _LAID.clear()
        _LAID[key] = city_plan.layout(plan)
    return _LAID[key]


def _expand(plan: dict[str, Any], phase: int, laid: tuple[Any, ...]) -> list[dict[str, Any]]:
    work = {link["id"]: link["net"] for link in plan.get("links", [])}
    work.update({grid["id"]: "road" for grid in plan.get("grids", [])})
    work.update({item["id"]: "extraction" for item in plan.get("extractions", [])})  # 水电污没配齐、体检红灯时照样拦住
    work.update({item["id"]: "road" for name in ("widens", "junctions", "upgrades") for item in plan.get(name, [])})
    work.update({item["id"]: item.get("net", "road") for item in plan.get("roadworks", [])})
    work.update({item["id"]: "dezone" for item in plan.get("dezones", [])})
    hosts, roads = defaultdict(list), laid[2]
    for f in plan.get("facilities", []):
        work[f["id"]] = "road" if f["place"] == "interchange" else f["service"]
        if f["phase"] == phase and f["place"] in ("roadside", "stop"):
            hosts[city_plan.road_beside(roads, f)[0]].append(_token(f.get("prefab"), f["service"]))
    kinds = {f["id"]: _token(f.get("prefab"), f["service"]) for f in plan.get("facilities", [])}
    for line in plan.get("transit", []):
        hosts[line["id"]] = [kinds[ref] for ref in line["stops"] if ref in kinds]  # 线路靠它停的站牌判断是不是在补缺口
    tia = {zone["id"]: _tia_kind(zone) for zone in plan.get("zones", [])}
    return [{**step, "work": work.get(step["source"], step["expect"]["kind"]), "tia": tia.get(step["source"]),
             "hosts": hosts.get(step["op_id"].split("#")[0], [])} for step in city_plan.phase_steps(plan, phase, laid)]


# 后面分期加上这些，不会让前面分期的错误消失。
_HARMLESS = ("zone", "sim", "checkpoint", "junction", "line_setting", "setting", "district", "district_policy")
_SITES = ("building", "transit_stop", "transit_line", "line_removed", "district_removed", "district_shape", "district_renamed",
          "extractor", "extractor_area")  # 设施和线路；其余（路、轨道、管线、立交、改建、退区、买地）算路网


def _unfinished(plan: dict[str, Any], snapshot: dict[str, Any]) -> tuple[set[int], set[int]]:
    """(还有路网没出现在快照里的分期, 还有设施或线路没出现的分期)。立交、改建、开采区这类认不出建没建的，都算没建。"""
    pieces, _, _, sites = _layout(plan)
    terrain, done = city_plan._usable_terrain(snapshot), set(city_plan._standing(plan, sites, snapshot)[0])
    for net, existing in (("road", city_plan._existing_roads), ("track", city_plan._existing_tracks)):
        done |= {pieces[i].op_id for i in city_plan._built(pieces, net, existing(snapshot) or [], terrain)}
    others: dict[str, _Lines] = defaultdict(_Lines)
    for edge in (snapshot.get("roads") or {}).get("roads") or []:
        others[str(edge.get("prefab")).casefold()].add([_xz(edge["start"]), _xz(edge["end"])])
    stops = [(stop.get("type"), _xz(stop["position"])) for stop in (snapshot.get("transit_stops") or {}).get("stops") or []]
    lines = {(line.get("type"), line.get("name")) for line in (snapshot.get("transit_lines") or {}).get("lines") or []}

    def stands(step: dict[str, Any]) -> bool:
        expect = step["expect"]
        if expect["kind"] == "net":
            return step["op_id"] in done or step["work"] not in ("road", "track") and others[
                expect["prefab"].casefold()].cover(_path(step), city_plan.SNAP_M, MID_TOLERANCE_M)
        if expect["kind"] == "transit_stop":
            return any(kind == expect["type"] and dist(at, tuple(expect["at"])) <= STOP_TOLERANCE_M for kind, at in stops)
        if expect["kind"] == "transit_line":
            return (expect["type"], expect["name"]) in lines
        return expect["kind"] in _HARMLESS or expect["kind"] == "building" and step["source"] in done

    left = {spec["no"]: {step["expect"]["kind"] in _SITES for step in _plan_steps(plan, spec["no"]) if not stands(step)} for spec in plan["phases"]}
    return {no for no, kinds in left.items() if False in kinds}, {no for no, kinds in left.items() if True in kinds}


def checked_plan(plan: dict[str, Any], plan_file: Path, snapshot: dict[str, Any], phase: int,
                 seen: dict[Any, dict[str, Any]] | None = None) -> dict[str, Any]:
    """整份校验。有拦第 phase 期（可以是 plan_review.Phases）的错误就停；返回值的 errors 只剩不在这次范围里的。

    拦不拦看裁到所编那一期的方案：同一个路口后来又接进一条路时，整份校验会把本期的错误记到后面那期去；反过来，只有后面
    几期的东西才有错时，裁完就没有它。但早先的分期引用了更晚的东西时，裁完格式不过，仍会拦。
    一次编几期时每期各裁一次，“单独看有错、后一期接上才好”的照样拦得住。两种情形和后一期共用一次：两期之间（没选的期也算）的
    路网、设施都已经在现场，或只是划区，不会再出现只有前一期的样子；两期之间只剩设施没建、前一期自己的路又都已经在现场。
    旧错误不拦，那几期没建完由 check_earlier 管。要同时满足：期号早于某个所选期，又不是所选期；裁到那个所选期之前的方案里
    也有；没有牵涉任何所选期的内容。拿不准的仍拦。
    this_phase 是错误里属于这次要建的编号：建完就只能改另一头。登记不看校验错误，要靠审核员在登记前清掉。
    seen 由调用方保管，同一次命令里同样的输入不重复校验。
    """
    chosen, reworked = sorted(getattr(phase, "wanted", {phase})), city_plan.sent_changes(plan, plan_file.parent.parent / "work-orders", snapshot)
    done, seen = consultation.passed_phases(plan, plan_file), {} if seen is None else seen
    given = city_plan._snapshot_sha256(snapshot), frozenset(reworked), frozenset(done)

    def check(part: dict[str, Any], until: int) -> dict[str, Any]:
        """不晚于 until 的所选期当作正要建，和逐期编单时一样。"""
        picked = [no for no in chosen if no <= until]
        key = city_plan.plan_sha256(part), *given, tuple(picked)
        if key not in seen:
            seen[key] = city_plan.validate(part, snapshot, plan_review.Phases(picked) if len(picked) > 1 else picked[0], reworked, done)
        return seen[key]

    key = lambda e: (e["code"], e["phase"], tuple(e["ids"]))
    result = check(plan, chosen[-1])
    works = [item["phase"] for item in plan.get("roadworks") or []]
    # 后面分期还要改建现有的路时，整份校验看的是改完的路网，本期的错误可能被盖住，没错误也要裁了再看。
    if not result["errors"] and not any(no > chosen[0] for no in works):
        return result
    if result["stats"] is None:  # 格式没过，别的检查都没做
        raise Halt("PLAN_INVALID", result["errors"])
    cuts = chosen[-1:]
    if len(chosen) > 1:
        roads, sites = _unfinished(plan, snapshot)
        for no in reversed(chosen[:-1]):
            if any(no < other <= cuts[0] for other in (roads | sites if no in roads else roads)):
                cuts.insert(0, no)
    phase_of = {item["id"]: item["phase"] for name in city_plan.PHASED for item in plan.get(name) or []}
    phase_of.update((piece.source, piece.phase) for piece in city_plan._base_network(plan)[0])

    def old(e: dict[str, Any]) -> bool:
        no = e["phase"] or 0
        after = next((c for c in chosen if c > no), None)
        if after is None or no in chosen or e["code"] in ("IDENTITY_MISMATCH", "DATA_MISSING") or any(
                phase_of.get(part) in chosen for i in map(str, e["ids"]) for part in (i, i.split("#")[0], i.split("/")[0])):
            return False
        before = check(city_plan.upto(plan, after - 1), after)
        return before["stats"] is not None and key(e) in set(map(key, before["errors"]))

    stopping: dict[Any, dict[str, Any]] = {}
    whole = set(map(key, result["errors"]))
    for last in cuts:
        if not result["errors"] and not any(no > last for no in works):
            continue
        cut = check(city_plan.upto(plan, last), last)
        if cut["stats"] is None:  # 这次用到了更晚分期的东西，裁完格式就不过
            found = [e for e in result["errors"] if e["phase"] is None or e["phase"] <= last] or cut["errors"]
            stopping.update((key(e), e) for e in found)
            continue
        # 主体早被更晚分期拆掉的加建件和开关：裁掉那一期就看不出来，以整份的结论为准。
        cut = {**cut, "errors": [e for e in cut["errors"] if e["code"] != "BUILDING_NOT_FOUND" or key(e) in whole]}
        found = cut["errors"] + [e for e in result["errors"] if key(e) not in set(map(key, cut["errors"])) and (
            e["code"] == "DATA_MISSING" and e["phase"] is None  # 编工单要展开全部分期，后面的设施缺占地尺寸也编不了
            or e["code"] in ("DEPENDS_ON_LATER_PHASE", "JUNCTION_PHASE_EARLY") and e["phase"] <= last)]
        stopping.update((key(e), e) for e in found if not old(e))
    if stopping:
        halt = Halt("PLAN_INVALID", list(stopping.values()))
        halt.checked = result  # 编单清单还要用里面的警告
        raise halt
    return {**result, "errors": [{**e, "this_phase": [i for i in e["ids"] if phase_of.get(i) in chosen]} for e in result["errors"]]}


def _only_zoning(steps: list[dict[str, Any]]) -> bool:
    """展开后只有划区、推进模拟和检查点的分期，没有接头要算。"""
    return all(step["expect"]["kind"] in ("zone", "sim", "checkpoint") for step in steps)


class _Batch:
    """一次编几期。方案、整城校验、各期步骤、现场路网这些共用的只算一遍；一期编不成不影响其余。

    campaign_from：连续施工从这一期开始，它和之后分期的路不要求已在快照里（跳过的步骤另有清单）。again 见 _carry_over。
    """

    def __init__(self, plan_path: str | Path, approval_path: str | Path | None, phases: Iterable[int], snapshot: dict[str, Any], *,
                 campaign_from: int | None = None, campaign_to: int | None = None, again: bool = False,
                 seen: dict[Any, dict[str, Any]] | None = None) -> None:
        self.plan_file = Path(plan_path).resolve()
        if self.plan_file.parent.name != "plans":
            raise Halt("PLAN_LOCATION", "方案须放在 plans/ 目录下，工单会写到它旁边的 work-orders/")
        self.plan = city_plan.load_plan(self.plan_file)
        self.sha = city_plan.plan_sha256(self.plan)
        self.approval_file = Path(approval_path).resolve() if approval_path else self.plan_file.with_name(
            f"{self.plan.get('proposal_id')}.approval.json")
        self.approval = load_json(str(self.approval_file)) if self.approval_file.is_file() else None
        self.folder = self.plan_file.parent.parent / "work-orders"
        self.phases, self.snapshot, self.who = sorted(set(phases)), snapshot, identity_of(snapshot)
        self.taken = snapshot  # 采到的原样，算指纹用
        if not city_plan._format_errors(self.plan):  # 格式不过的由 check 报
            self.plan = plan_rework.expanded(self.plan)
            self.snapshot = plan_rework.prepared(self.plan, snapshot, city_plan)
        self.changed: dict[int, list[dict[str, Any]]] = {}  # 到各期为止没登记的换路型
        self.swaps: dict[int, list[dict[str, Any]]] = {}  # 同上，按最近一个有路的期存
        self.campaign_from, self.campaign_to, self.again = campaign_from, campaign_to, again
        self.seen = {} if seen is None else seen
        self.tool_sha = compile_tools.sha256()  # 一开始就取：校验要几分钟，这中间脚本文件可能被换掉
        self.checked: dict[str, Any] | None = None
        self.invalid: Halt | None = None  # 整城校验没过，一期都没写
        self.done: list[int] = []  # 编好的
        self.halts: dict[int, Halt] = {}

    def check(self, phases: Iterable[int]) -> None:
        """这几期一起核。没批准的不带进来：它们有错也不该拦住别的期。"""
        if errors := city_plan._format_errors(self.plan):
            raise Halt("PLAN_INVALID", errors)
        asked = list(phases)
        wanted = [no for no in asked if not city_plan.check_approval(self.plan, self.approval, no)] or asked
        self.checked = checked_plan(self.plan, self.plan_file, self.snapshot,
                                    plan_review.Phases(wanted) if len(wanted) > 1 else wanted[0], self.seen)

    @functools.cached_property
    def steps(self) -> dict[int, list[dict[str, Any]]]:
        """全部分期的步骤。只读，要改的用 mine 取副本。"""
        laid = _layout(self.plan)
        for spec in self.plan["phases"]:
            if (key := (self.sha, spec["no"])) not in _EXPANDED:
                _EXPANDED[key] = json.dumps(_expand(self.plan, spec["no"], laid))
        return {spec["no"]: json.loads(_EXPANDED[self.sha, spec["no"]]) for spec in self.plan["phases"]}

    def mine(self, phase: int) -> list[dict[str, Any]]:
        self.steps
        return json.loads(_EXPANDED[self.sha, phase])

    @functools.cached_property
    def everything(self) -> list[dict[str, Any]]:
        return [step for steps in self.steps.values() for step in steps]

    @functools.cached_property
    def base(self) -> tuple[Any, ...]:
        return city_plan.joint_base(self.plan, self.snapshot, _layout(self.plan)[0])

    @functools.cached_property
    def rate(self) -> dict[str, float]:
        return _growth_rate(self.snapshot)

    @functools.cached_property
    def snapshot_sha(self) -> str:
        return city_plan._snapshot_sha256(self.taken)

    @functools.cached_property
    def orders(self) -> dict[int, dict[str, Any]]:
        """到最后一期为止已有的工单；编好一期就换成新的。"""
        return _earlier_orders(self.folder, self.plan["proposal_id"], self.phases[-1] + 1)

    @functools.cached_property
    def revision_floor(self) -> int:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH)) or {"cities": {}}
        city = work_order_lock.city_key(self.who["save_id"], self.who["synthetic"])
        return (ledger["cities"].get(city) or {}).get("revision_floor", 0)

    @functools.cached_property
    def missing(self) -> list[tuple[int, dict[str, Any]]]:
        """最后一期之前、快照里没有的路。"""
        return _missing_roads(((no, step) for no in sorted(self.steps) if no < self.phases[-1] for step in filter(_is_road, self.steps[no])),
                              [city_plan._road_points(road) for road in city_plan._existing_roads(self.snapshot) or []])

    def first(self, phase: int) -> int:
        return phase if self.campaign_from is None else min(self.campaign_from, phase)

    def allow(self, phase: int) -> None:
        """这一期自己的条件：批准、身份、前面分期的路。"""
        if refused := city_plan.check_approval(self.plan, self.approval, phase):
            raise Halt(*refused.split(": ", 1))
        revision = str(self.who["revision"] or "")
        if not self.who["run_id"] or not revision.isdecimal() or int(revision) < 1:
            raise Halt("IDENTITY_REQUIRED", "快照须有 run_id 和正整数 revision")
        # 不停在这里，就会给原路再编一步铺路，要到现场回读才报 DEVIATED；连续施工也会白停一次。
        pieces = _layout(self.plan)[0]
        roads = {piece.phase for piece in pieces} | {work["phase"] for work in self.plan.get("roadworks") or []}
        last = max((no for no in roads if no <= phase), default=0)  # 从那期到本期没有新路和改建，结果一样
        if last not in self.swaps:
            self.swaps[last] = city_plan.unregistered_changes(self.plan, pieces, self.snapshot, last)
        self.changed[phase] = self.swaps[last]
        if mine := [note for note in self.changed[phase] if note["phase"] == phase]:
            raise Halt("PLAN_INVALID", mine)
        check_earlier(self.plan, self.snapshot, self.first(phase), max(phase, self.campaign_to or 0), self.missing)

    def joined(self, phase: int) -> list[dict[str, Any]]:
        """本期步骤，写好施工时哪几端该接上。"""
        steps = self.mine(phase)
        if not _only_zoning(steps):
            _add_joins(self.plan, phase, [step for no in range(1, phase) for step in self.steps.get(no, [])], steps, self.snapshot)
        return json.loads(json.dumps(steps))

    def joints(self, phase: int) -> dict[str, list[dict[str, Any]]]:
        """verify 到现场逐处核对该接的接了、不该接的没接。"""
        return {"meet": [], "apart": []} if _only_zoning(self.steps[phase]) else json.loads(json.dumps(
            city_plan.road_joints(self.plan, self.snapshot, phase, self.base)))

    @functools.cached_property
    def road_texts(self) -> list[tuple[int, str]]:
        return [(piece.phase, repr(piece)) for piece in self.base[0] if piece.net == "road"]

    def roads_sha(self, phase: int) -> str:
        """接合处从哪来：到本期为止的全部方案路段，加上现有道路里哪些算本方案的。同一份快照上它没变，接合处就没变。"""
        return _sha256([[text for no, text in self.road_texts if no <= phase], sorted(self.base[3])])

    def make(self, phase: int) -> dict[str, Any]:
        steps, joints, first = self.joined(phase), self.joints(phase), self.first(phase)
        state, gone = self.snapshot.get("state") or {}, city_plan.demolished_lines(self.plan, phase)
        required = [step for no in range(1, first) for step in self.steps.get(no, [])]
        order = {
            "schema_version": 1, "wo_id": f"{self.plan['proposal_id']}-p{phase}", "proposal_id": self.plan["proposal_id"], "phase": phase,
            "plan": str(self.plan_file), "approval": str(self.approval_file), "plan_sha256": self.sha,
            "save_id": self.who["save_id"], "run_id": self.who["run_id"], "synthetic": self.who["synthetic"], "revision": int(self.who["revision"]),
            "city_name": state.get("cityName"), "compiled_at": now_iso(), "last_stop": None,
            "snapshot_frame": (state.get("simulation") or {}).get("frameIndex"),
            "snapshot_sha256": self.snapshot_sha, "tool_sha256": self.tool_sha, "campaign_from": first,
            # 续办会把旧工单的接合处和 under 并进来，换方案时要拿没并过的比，所以另记指纹。
            # steps 是步骤的全部内容，连续施工靠它认出设施、站牌、线路变过，施工中写回来的不算在内。
            "laid_sha256": {"steps": _sha256(steps), "roads": self.roads_sha(phase), "joints": _sha256(joints), "under": _sha256(_under(steps))},
            "steps": [{**step, "state": "pending", "attempts": 0, "result": {}} for step in steps], "orphaned": [],
            "joints": joints,
            "foundation": next(({**s, "result": {}} for s in reversed(required) if _is_road(s) and not _runs_into(s, gone)), None),
            "growth_rate": self.rate,
        }
        _inherit(order, {no: old for no, old in self.orders.items() if no < phase}, gone)
        for step in order["steps"]:
            if step["expect"]["kind"] == "sim":
                # 不写人口上限：它由 _stop_lines 现读方案，写进工单会在重编时沿用旧值，盖掉市长复批的新上限。
                step["stop_lines"] = dict(GROWTH_STOP_LINES)
        return order

    def compile(self, phase: int) -> None:
        """编好这一期并存盘，编不成的记进 halts。整城校验须已经过了。"""
        try:
            self.allow(phase)
            order = self.make(phase)
            if phase in self.orders:
                _carry_over(self.orders[phase], order, self.everything, self.again, revision_floor=self.revision_floor)
                _inherit_debts(order, [old for no, old in self.orders.items() if no < phase])  # 旧工单带来的可能已经核清
        except Halt as halt:
            self.halts[phase] = halt
            return
        except (OSError, ValueError) as exc:
            self.halts[phase] = Halt("BAD_INPUT", str(exc))
            return
        self.save(order)
        self.done.append(phase)

    def save(self, order: dict[str, Any]) -> None:
        _save(self.folder / f"{order['wo_id']}.json", order)
        self.orders[order["phase"]] = json.loads(json.dumps(order))


def _under(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """立交下原有的道路。"""
    return {step["op_id"]: step["under"] for step in steps if "under" in step}


def _sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def compile_orders(plan_path: str | Path, approval_path: str | Path | None, phases: Iterable[int],
                   snapshot: dict[str, Any], **options: Any) -> _Batch:
    """一次编几期，按期号从早到晚。结果看 done、halts 和 invalid。"""
    batch = _Batch(plan_path, approval_path, phases, snapshot, **options)
    try:
        batch.check(batch.phases)
    except Halt as halt:
        batch.invalid = halt
        return batch
    for phase in batch.phases:
        batch.compile(phase)
    return batch


def compile_order(plan_path: str | Path, approval_path: str | Path | None, phase: int,
                  snapshot: dict[str, Any], **options: Any) -> dict[str, Any]:
    batch = compile_orders(plan_path, approval_path, [phase], snapshot, **options)
    if halt := batch.invalid or batch.halts.get(phase):
        raise halt
    return _receipt(batch, phase)


# 以下是给人看的回执和清单，不写进工单，所以放在 _Batch 外面：改了它们不必重编（compile_tools.py 从 _Batch 找起）。

def _receipt(batch: _Batch, phase: int) -> dict[str, Any]:
    order, later = batch.orders[phase], batch.checked["errors"]
    before = {no: old["steps"] for no, old in batch.orders.items() if no < phase}
    return {"ok": True, "file": str(batch.folder / f"{order['wo_id']}.json"), "phase": phase,
            **({"later_errors": later} if later else {}),  # 不拦这一期，轮到那一期前要改好方案
            "warnings": batch.checked["warnings"] + _compile_warnings(batch.plan, phase, order, before, batch.changed[phase]),
            **{key: order[key] for key in ("wo_id", "save_id", "run_id", "synthetic", "revision")},
            "steps": len(order["steps"]), "without_preview": sorted(
                {s["route"] for s in order["steps"] if s["route"] not in (None, "/sim/run") and not _preview_path(s)
                 and s["expect"]["kind"] not in plan_buildings.DRY_KINDS}),
            "tia_required": [s["op_id"] for s in order["steps"] if s["tia"]],
            "orphaned": [s["op_id"] for s in order["orphaned"]]}


def rows(batch: _Batch, phases: Iterable[int] | None = None) -> list[dict[str, Any]]:
    """各期能不能开工的清单，见 order_list.py。"""
    if errors := city_plan._format_errors(batch.plan):  # 方案格式不过，展不开步骤
        raise Halt("PLAN_INVALID", errors)
    checked = batch.checked or getattr(batch.invalid, "checked", None) or {}
    return order_list.build(batch.plan, batch.plan_file, batch.approval, batch.snapshot, batch.phases if phases is None else list(phases),
                            _layout(batch.plan), batch.base, batch.steps, batch.orders, {**batch.halts, None: batch.invalid},
                            checked.get("review_first") or [])


def told(batch: _Batch) -> dict[str, Any]:
    """compile --phases 的输出。"""
    listed = rows(batch)
    return {"ok": len(batch.done) == len(batch.phases), **order_list.summary(listed), "compiled": batch.done,
            "not_compiled": {no: halt.code for no, halt in sorted(batch.halts.items())},
            **({"code": batch.invalid.code, "reason": f"整城校验没过，一期都没写。{order_list.errors_text(batch.invalid.reason)}"} if batch.invalid else {}),
            "work_orders": str(batch.folder / f"{batch.plan.get('proposal_id')}-p<分期>.json"),
            **({"later_errors": batch.checked["errors"]} if batch.checked and batch.checked["errors"] else {}), "list": listed}


# 换方案时旧工单怎么办
KEEP, REDO, RAISE, STOP = "沿用", "重编", "须升版", "停下"


def _unlocked() -> None:
    if lock := work_order_lock.read_lock(bridge_guard.DEFAULT_LOCK_PATH):
        raise Halt("LOCK_HELD", f"工单锁在 {lock.get('wo_id')} 手里，施工还在用旧工单，现在改会互相覆盖。等它收工、锁释放后再跑同一条命令")


def refresh(plan_path: str | Path, approval_path: str | Path | None, phases: Iterable[int] | None, snapshot: dict[str, Any],
            *, taken: Path | None = None, **options: Any) -> dict[str, Any]:
    """换了方案版本以后逐期定：没变的沿用旧工单，变了、没动过工的当场重编，动过工的要升版。

    “没变”六条都要满足：按新方案重算的步骤和接头逐项相等；接合处没变；快照、存档、revision 相同；程序指纹相同；
    本期在新批准里；新方案对这几期的整城校验通过。缺快照指纹或程序指纹的旧工单不算没变。
    沿用只改方案指纹、文件路径和 orphaned，步骤状态、回执、停手线、增长起点、compiled_at 都不动。TIA 回执绑着方案指纹，新版要重做。
    taken 只给连续施工：各期不是同一次编的，这个目录按指纹存着当时的快照，每期和编它时的那份比；整城校验和重编用 snapshot。
    """
    _unlocked()
    batch = _Batch(plan_path, approval_path, phases or [1], snapshot, **options)
    if phases is None:
        prefix = f"{batch.plan.get('proposal_id')}-p"
        found = {int(file.stem[len(prefix):]): load_json(str(file)) for file in batch.folder.glob(f"{prefix}*.json")
                 if file.stem[len(prefix):].isdecimal()}
        newest = max((old["revision"] for old in found.values()), default=0)
        batch.phases = sorted(no for no, old in found.items() if old["revision"] == newest)
        if not batch.phases:
            raise Halt("BAD_INPUT", f"{batch.folder} 里没有这个方案的工单；先用 compile --phases 编")
    if errors := city_plan._format_errors(batch.plan):
        raise Halt("PLAN_INVALID", errors)
    ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH)) or {"cities": {}}
    floor = (ledger["cities"].get(work_order_lock.city_key(batch.who["save_id"], batch.who["synthetic"])) or {}).get("revision_floor", 0)
    then = batch
    verdicts = {}
    for no in batch.phases:
        then = _when_compiled(batch, batch.orders.get(no), taken, then)
        verdicts[no] = _verdict(batch, no, floor, then)
    ready = [no for no, (action, _) in verdicts.items() if action in (KEEP, REDO)]
    if ready:
        try:
            batch.check(ready)
        except Halt as halt:
            batch.invalid = halt
    if ready and not batch.invalid:
        _unlocked()  # 校验要几分钟，写之前再看一次
        for no in ready:
            if verdicts[no][0] == REDO:
                batch.compile(no)
            else:
                _keep(batch, no)
    names = {KEEP: "kept", REDO: "recompiled", RAISE: "needs_revision", STOP: "stopped"}
    facts = {row["phase"]: row for row in rows(batch)}
    listed = [{"phase": no, "action": STOP if batch.invalid and action in (KEEP, REDO) or no in batch.halts else action, "why": why,
               "zoning_only": _only_zoning(batch.steps[no]) if no in batch.steps else False,
               **{key: value for key, value in facts[no].items() if key != "phase"}} for no, (action, why) in verdicts.items()]
    groups = {name: [row["phase"] for row in listed if row["action"] == action] for action, name in names.items()}
    return {"ok": not batch.invalid and not groups["stopped"] and not groups["needs_revision"], **groups,
            **({"code": batch.invalid.code, "reason": "整城校验没过，工单都没动。" + order_list.errors_text(batch.invalid.reason)} if batch.invalid else {}),
            **({"next": f"revision 加一、重新采集并跑 full 体检后：python scripts/plan_executor.py compile --plan {order_list._shown(batch.plan_file)} "
                        f"--phases {','.join(map(str, groups['needs_revision']))} --snapshot <新快照>"} if groups["needs_revision"] else {}),
            "note": "TIA 回执绑着旧方案，要用的期按新工单重做" if groups["kept"] or groups["recompiled"] else "", "list": listed}


def _when_compiled(batch: _Batch, old: dict[str, Any] | None, taken: Path | None, last: _Batch) -> _Batch:
    """换成编这张旧工单时的快照；没存就还用手上这份。一份快照好几兆，只留最近用过的 last。"""
    sha = (old or {}).get("snapshot_sha256")
    if taken is None or not sha or sha == batch.snapshot_sha or not (file := taken / f"{sha}.json").is_file():
        return batch
    return last if sha == last.snapshot_sha else _Batch(batch.plan_file, batch.approval_file, batch.phases, load_json(str(file)))


def _verdict(batch: _Batch, no: int, floor: int, then: _Batch) -> tuple[str, str]:
    """(怎么办, 为什么)。步骤和接头在 then 的快照上算，其余看 batch。"""
    old, who = batch.orders.get(no), batch.who
    try:
        batch.allow(no)
    except Halt as halt:
        batch.halts[no] = halt
        return STOP, f"{halt.code}：{halt.reason}"
    if old is None:
        return REDO, "还没有工单"
    if (old["save_id"], old["synthetic"]) != (who["save_id"], who["synthetic"]):
        return STOP, f"旧工单属于存档 {old['save_id']}（synthetic={old['synthetic']}），和快照不是同一座城"
    revision, why = int(who["revision"]), []
    if revision < old["revision"]:
        return STOP, f"快照是 revision {revision}，旧工单已经是 {old['revision']}；换用编旧工单的那份快照，或重新采集"
    if floor > revision:
        return RAISE, f"读过旧档，台账要求 revision 不低于 {floor}"
    if revision != old["revision"]:
        why.append(f"快照的 revision 从 {old['revision']} 变成 {revision}")
    elif not old.get("snapshot_sha256") or not old.get("tool_sha256"):
        why.append("旧工单没记快照指纹和程序指纹")
    elif old["snapshot_sha256"] != then.snapshot_sha:
        why.append("不是编旧工单用的那份快照")
    if old.get("tool_sha256") and old["tool_sha256"] != batch.tool_sha:
        why.append("编单程序改过")
    steps = then.joined(no)
    if changed := _changed_steps(old["steps"], steps):
        why.append(f"步骤或接头变了 {len(changed)} 处：{'、'.join(changed[:5])}{' 等' if len(changed) > 5 else ''}")
    elif not why and not _only_zoning(steps) and ((laid := old["laid_sha256"])["under"] != _sha256(_under(steps))
                      or laid["roads"] != then.roads_sha(no) and laid["joints"] != _sha256(then.joints(no))):
        why.append("和别的路相接、相越的地方变了")
    if not why:
        return KEEP, "六条都没变"
    if _started(old) and revision <= old["revision"]:
        return RAISE, "；".join(why) + "；这一期动过工，要 revision 加一、重新采集体检再编"
    return REDO, "；".join(why)


def _changed_steps(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    """按次序逐步、逐项比：新算出来的每一项都要和工单里的一样，工单里也不能多出接头。under 另用 laid_sha256 比。"""
    laid = ("joins", "at_sites", "approaches", "joins_to", "resolve")
    changed = [b["op_id"] for a, b in zip(old, new) if any(a.get(key) != value for key, value in b.items() if key != "under")
               or any(key in a and key not in b for key in laid)]
    return changed + [step["op_id"] for step in (old[len(new):] or new[len(old):])]


def _keep(batch: _Batch, no: int) -> None:
    order = batch.orders[no]
    now = {"plan": str(batch.plan_file), "approval": str(batch.approval_file), "plan_sha256": batch.sha}
    if all(order[key] == value for key, value in now.items()):
        return
    was = order["plan_sha256"]
    order.update(now, orphaned=[step for step in order["orphaned"]
                               if _local_traffic_unsettled(step) or not _still_planned(step, batch.everything)],
                 refreshed_from=[*order.get("refreshed_from", []), was], refreshed_at=now_iso())
    batch.save(order)


def _is_road(step: dict[str, Any]) -> bool:
    return step["expect"]["kind"] == "net" and step["work"] == "road"


def _missing_roads(steps: Iterable[tuple[int, dict[str, Any]]], lines: Iterable[list[city_plan.Point]]) -> list[tuple[int, dict[str, Any]]]:
    """[(分期, 修路步骤)] 里没有被这些线整条盖住的。"""
    present, out = _Lines(lines), []
    for no, step in steps:
        path = _path(step)
        loose = min(city_plan.SNAP_M, dist(path[0], path[2]) / 4)
        if not present.cover(path, loose, loose):
            out.append((no, step))
    return out


def check_earlier(plan: dict[str, Any], snapshot: dict[str, Any], first: int, phase: int | None = None,
                  missing: list[tuple[int, dict[str, Any]]] | None = None) -> None:
    """后一期接在前一期的路上：第 first 期之前有路没修，就会建出悬空的路网。路后来升级过、到第 phase 期为止改建要拆掉的，都算在。

    missing 是同一份快照上已经比过一遍、还没找到的（没算改建拆掉的），一次编几期时不用每期重比。
    """
    existing = [city_plan._road_points(road) for road in city_plan._existing_roads(snapshot) or []]
    if missing is None:
        missing = _missing_roads(((no, step) for no in sorted(spec["no"] for spec in plan["phases"] if spec["no"] < first)
                                  for step in filter(_is_road, _plan_steps(plan, no))), existing)
    left = [(no, step) for no, step in missing if no < first]
    if left and (gone := city_plan.demolished_lines(plan, phase or first)):
        left = _missing_roads(left, [*existing, *gone])
    if left:
        absent: dict[int, list[str]] = defaultdict(list)
        for no, step in left:
            absent[no].append(step["op_id"])
        raise Halt("EARLIER_PHASE_INCOMPLETE", f"前面分期有 {sum(map(len, absent.values()))} 段路不在快照里：先建完并重新采集，"
                   "或把现在不打算建的改到后面的期再登记。"
                   + "；".join(f"第 {no} 期 {len(ops)} 段（{', '.join(ops[:5])}）" for no, ops in absent.items()))


def _zoning_order(folder: Path | None, proposal: str, no: int, who: dict[str, Any]) -> dict[str, Any]:
    wo_id = f"{proposal}-p{no}"
    path = folder / f"{wo_id}.json" if folder else None
    if path is None or not path.is_file():
        return {}
    order = load_json(str(path))
    if not isinstance(order, dict):
        raise ValueError(f"第 {no} 期道路回读工单不是对象")
    ours = who["save_id"] is not None and who["synthetic"] is not None and all(order.get(k) == who[k] for k in ("save_id", "synthetic"))
    return order if ours and order.get("wo_id") == wo_id and order.get("phase") == no else {}


def _zoning_road_receipt(order: dict[str, Any], op: str, route: str, expect: dict[str, Any], frame: Any,
                         revision: int, floor: int, *, carried: bool = False) -> dict[str, Any]:
    """工单状态、步骤身份和发送时刻都与当前可用的快照相符。"""
    for step in order.get("steps", ()):
        if (step.get("op_id"), step.get("route"), step.get("expect")) != (op, route, expect):
            continue
        result = step.get("result") or {}
        at, sent = result.get("sent_frame"), result.get("sent_revision")
        if (type(frame) is int and type(at) is int and 0 <= at <= frame and type(sent) is int and max(1, floor) <= sent <= revision
                and (step.get("state") == "ok" or carried and step.get("was_built") is True)):
            return step
    return {}


def _zoning_demolition_done(order: dict[str, Any], step: dict[str, Any], roads: list[dict[str, Any]]) -> bool:
    """只认真实发过的拆除；仅因目标不在场而记 ok 不算。"""
    if not step:
        return False
    if _acknowledged(step):
        return True
    # 重编会保留发送身份及拆过的实体，普通完工步骤的桥回应不会继承。
    expect = step["expect"]
    line = city_plan._polyline(city_plan.points_path(expect["path"]))
    return any(r.get("op") == step["op_id"] and r.get("kind") in ("road", "expressway")
               and r.get("prefab") == expect["from_prefab"] and {"index", "version"} <= (r.get("entity") or {}).keys()
               and city_plan._nearest(line, tuple(r["at"]))[0] <= city_plan.SNAP_M and all(r["entity"] != road["road"] for road in roads)
               for r in order.get("removed", ()))


def _zoning_road_changes(plan: dict[str, Any], approval: Any, roads: list[dict[str, Any]], last: int,
                         pieces: list[city_plan.Piece], terrain: Any, read_order: Callable[[int], dict[str, Any]],
                         frame: Any, revision: int, revision_floor: int) -> tuple[dict[int, list[str]], list[Any]]:
    """换型看现状，拆除同时核对同存档时间线的完工记录。"""
    incomplete, finished = defaultdict(list), []
    for item in plan.get("roadworks") or []:
        no = item["phase"]
        if item.get("net", "road") != "road" or city_plan.check_approval(plan, approval, no):
            continue
        for i, seg in enumerate(item["segments"], 1):
            expect = city_plan.roadwork_expect(item, seg)
            demolish = expect["kind"] == "roadwork_demolish"
            if demolish and no > last and not any(_zoning_road_removed(p, expect, terrain) for p in pieces):
                continue
            state, changed, _ = city_plan.roadwork_state(expect, roads)
            op = item["id"] if i == 1 else f"{item['id']}#{i}"
            ready = state == "built"
            if ready and demolish:
                order = read_order(no)
                step = _zoning_road_receipt(order, op, "/build/demolish", expect, frame, revision, revision_floor, carried=True)
                ready = _zoning_demolition_done(order, step, roads)
            if ready:
                finished.append((no, expect, changed))
            elif no <= last:
                incomplete[no].append(op)
    return incomplete, finished


def _zoning_covering_roads(no: int, step: dict[str, Any], roads: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """只返回实际覆盖整段的连通分量，附近不连通的候选不能拼在一起。"""
    groups = city_plan._Groups()
    for road in roads:
        groups.join(road["startNode"], road["endNode"])
    components: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for road in roads:
        components[groups.find(road["startNode"])].append(road)
    return [component for component in components.values()
            if not _missing_roads([(no, step)], map(city_plan._road_points, component))]


def _zoning_road_covered(no: int, step: dict[str, Any], roads: list[dict[str, Any]]) -> bool:
    return bool(_zoning_covering_roads(no, step, roads))


def _zoning_capture_state(snapshot: dict[str, Any], frame: Any) -> tuple[bool, bool]:
    """已知采集冲突拦全部证法。新的拓扑证明还要求已提供的采集身份足以验证。"""
    coverage = snapshot.get("coverage") or {}
    if not isinstance(coverage, dict):
        return False, False
    clocks = [coverage[key] for key in ("start_frame", "end_frame") if key in coverage]
    known_clocks = {clock for clock in [frame, *clocks] if type(clock) is int}
    if len(known_clocks) > 1:
        return True, False
    if isinstance(problems := coverage.get("problems"), list) and any(
            isinstance(problem, str) and any(reason in problem for reason in (
                "采集期间城市被改动", "采集中途换了城市", "采集期间模拟在推进", "无法复核采集期间是否施工"))
            for problem in problems):
        return True, False
    session_keys = ("session_start", "session_end")
    if not any(key in coverage for key in session_keys):
        return False, all(type(clock) is int and clock == frame for clock in clocks)
    before, after = [coverage.get(key) for key in session_keys]
    verified, changes = sc.compare_capture_sessions(before, after)
    state = (snapshot.get("state") or {}).get("session")
    conflict = changes or sc.compare_capture_sessions(before, state)[1] or sc.compare_capture_sessions(after, state)[1]
    return bool(conflict), verified and not conflict and all(type(clock) is int and clock == frame for clock in clocks)


def _zoning_road_removed(piece: city_plan.Piece, expect: dict[str, Any], terrain: dict[str, Any]) -> list[city_plan.Point]:
    points = city_plan._polyline(city_plan.points_path(expect["path"]))
    elevation = expect.get("y")

    def same(at: float, fraction: float) -> bool:
        if elevation is None:
            return max(abs(piece.e1), abs(piece.e2)) < city_plan.LEVEL_GAP_M
        deck = city_plan._deck(terrain, piece, at, city_plan._along(piece.points, at))
        return deck is not None and abs(deck - (elevation[0] + (elevation[1] - elevation[0]) * fraction)) < city_plan.DECK_APART_M

    return points if city_plan.runs_into(piece.points, points, same) else []


def _interchange_end_state(ends: Iterable[Any], nodes: Iterable[city_plan.Point]) -> str:
    positions = list(nodes)
    there = [any(dist(_xz(end), node) <= MID_TOLERANCE_M for node in positions) for end in ends]
    return "built" if all(there) else "deviated" if any(there) else "missing"


def check_zoning_roads(plan: dict[str, Any], snapshot: dict[str, Any], phases: Iterable[int], *, approval: Any = None,
                       order_folder: Path | None = None, revision_floor: int = 0,
                       road_evidence: list[dict[str, Any]] | None = None) -> dict[int, Halt]:
    """按清单划区前核对到所选期为止的骨架，可另收逐操作的现状证据。"""
    wanted = sorted(set(phases))
    if not wanted:
        return {}
    last = wanted[-1]
    pieces = [p for p in _layout(plan)[0] if p.net == "road" and p.phase <= last]
    graph = snapshot.get("road_graph") or {}
    terrain = city_plan._usable_terrain(snapshot)

    def incomplete(code: str, reason: str) -> dict[int, Halt]:
        if road_evidence is not None:
            road_evidence.extend({"phase": p.phase, "op_id": p.op_id, "status": "UNKNOWN", "reason": code, "road_refs": []}
                                 for p in pieces)
        return {no: Halt("ROAD_READBACK_INCOMPLETE", reason) for no in wanted}

    coverage = snapshot.get("coverage")
    scopes = [coverage[key] for key in ("scope", "coverage_scope") if key in coverage] if isinstance(coverage, dict) else []
    if "coverage_scope" in snapshot:
        scopes.append(snapshot["coverage_scope"])
    if ((isinstance(graph, dict) and graph.get("area") is not None)
            or any(not isinstance(scope, str) or scope.strip().casefold() != "full" for scope in scopes)):
        return incomplete("ROAD_GRAPH_PARTIAL_SCOPE", "快照声明只覆盖局部或样本，须用全城路网复核骨架再放地")

    raw_roads = graph.get("roads") if isinstance(graph, dict) else None
    matched = graph.get("roadsMatched") if isinstance(graph, dict) else None
    if (not isinstance(raw_roads, list) or matched is not None and (type(matched) is not int or not 0 <= matched <= len(raw_roads))
            or graph.get("complete") is False or graph.get("stalenessWarning") or (pieces and terrain is None)):
        return incomplete("ROAD_GRAPH_INCOMPLETE", "快照道路或地形数据不全，无法复核骨架，重新采集再放地")

    def fields(road: Any) -> bool:
        return (isinstance(road, dict) and isinstance(road.get("road"), dict) and type(road["road"].get("index")) is int
                and isinstance(road.get("prefab"), str)
                and all(type(road.get(end + "Node")) is int and isinstance(road.get(end), dict)
                        and all(city_plan._is_num(road[end].get(axis)) for axis in ("x", "y", "z")) for end in ("start", "end")))

    if any(not fields(road) for road in raw_roads):
        return incomplete("ROAD_FIELDS_UNAVAILABLE", "快照缺道路实体、节点或高程，重新采集再放地")
    if len({road["road"]["index"] for road in raw_roads}) != len(raw_roads):
        return incomplete("ROAD_ENTITY_CONFLICT", "快照中同一道路编号出现多次，重新采集再放地")
    roads = city_plan._existing_roads(snapshot) or []

    who = identity_of(snapshot)
    frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
    revision = int(who["revision"]) if (who["revision"] or "").isdecimal() else 0
    changed_during_capture, session_verified = _zoning_capture_state(snapshot, frame)
    if changed_during_capture:
        return incomplete("CAPTURE_IDENTITY_UNVERIFIED", "快照记录采集期间发生施工、换帧或换档，重新采集再放地")

    @functools.cache
    def read_order(no: int) -> dict[str, Any]:
        return _zoning_order(order_folder, plan["proposal_id"], no, who)

    missing, changes = _zoning_road_changes(plan, approval, roads, last, pieces, terrain, read_order, frame, revision, revision_floor)
    curve_unread: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for road in roads:
        if sc.road_curve_points(road) is None:
            curve_unread[road["prefab"].casefold()].append(road)
    uncertain: dict[int, list[str]] = defaultdict(list)
    aliases = [(no, {**road, "prefab": expect["from_prefab"]}) for no, expect, changed in changes for road, _ in changed]
    seen = {road["road"]["index"]: road for road in roads}
    road_index = {road["road"]["index"]: k for k, road in enumerate(roads)}
    like = [*roads, *(alias for _, alias in aliases)]
    built = city_plan._built(pieces, "road", like, terrain)
    twins = city_plan._twins(pieces, {i: {k for k in hits if k < len(roads)} for i, hits in built.items()}, "road")
    completed: dict[int, list[dict[str, Any]]] = defaultdict(list)
    phase_read: dict[int, set[int]] = defaultdict(set)
    torn: dict[int, list[list[city_plan.Point]]] = defaultdict(list)
    strict_ops: dict[int, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    evidence: dict[tuple[int, str], dict[str, Any]] = {}

    @functools.cache
    def approved(no: int) -> bool:
        return not city_plan.check_approval(plan, approval, no)

    @functools.cache
    def current_roads() -> zoning_road_readback.Readback:
        return zoning_road_readback.Readback(pieces, roads, terrain, approved)

    def note(no: int, op: str, status: str, reason: str, actual: Iterable[dict[str, Any]] = (),
             candidates: Iterable[dict[str, Any]] = ()) -> None:
        if road_evidence is None:
            return

        def refs(rows: Iterable[dict[str, Any]]) -> list[dict[str, int]]:
            observed = {ref for row in rows if (ref := zoning_road_readback.road_ref(row))}
            return [{"index": i, "version": v} for i, v in sorted(observed)]

        one = {"phase": no, "op_id": op, "status": status, "reason": reason, "road_refs": refs(actual)}
        if possible := refs(candidates):
            one["candidate_refs"] = possible
        evidence[no, op] = one

    same_capture = (matched == len(raw_roads)
                    and type(frame) is int and frame >= 0 and who["save_id"] and who["synthetic"] is not None
                    and revision >= max(1, revision_floor) and session_verified)
    for i, piece in enumerate(pieces):
        no, path = piece.phase, piece.points
        step = {**city_plan._net_step(piece), "work": "road", "result": {}}
        here, alt = [], set()
        for k in built.get(i, ()):
            read = like[k]
            live = seen[read["road"]["index"]]
            if k >= len(roads) and aliases[k - len(roads)][0] <= no:
                continue  # 同期先拆换原路的记录不能抵充随后要新铺的路。
            line = city_plan._road_points(live)
            p = city_plan._along(line, 0.5)
            level = live
            if isinstance(controls := live.get("controls"), list) and len(controls) == 6 and all(map(city_plan._is_num, controls)):
                p = city_plan._bezier(_road_curve(live), 0.5)
                y = (live["start"]["y"] + 3 * (controls[1] + controls[4]) + live["end"]["y"]) / 8
                level = {"start": {"y": y}, "end": {"y": y}}  # 只把该处实测曲线高程交给既有分层判定
            _, at = city_plan._nearest(path, p)
            gap, limit = city_plan._apart(terrain, level, 0.5, p, piece, at)
            if gap >= limit:
                continue
            if k < len(roads):
                if (city_plan._is_oneway(live["prefab"]) or city_plan._is_ramp(live["prefab"])) and city_plan._aligned(path, line, at) < 1:
                    continue
                if piece.toward and dist(line[0], piece.toward) < dist(line[-1], piece.toward):
                    continue
            else:
                alt.add(live["prefab"])
                twins[road_index[live["road"]["index"]]] = piece
            here.append(live)
        op = step["op_id"]
        here = list({r["road"]["index"]: r for r in here}.values())
        # 浅弯可能被一根弦线蒙混通过。只有完整实测曲线才可证明方案弯段。
        coverage_roads = [r for r in here if piece.path[1] is None or sc.road_curve_points(r) is not None]
        components = _zoning_covering_roads(no, step, coverage_roads)
        competing = set()
        if len(components) > 1 or components and zoning_road_readback.legacy_overlap(piece, components[0]):
            competing = {road_index[r["road"]["index"]] for group in components for r in group}
        if components and not competing:
            covering = components[0]
            if alt:
                step["expect"]["alt"] = sorted(alt.union(step["expect"].get("alt", ())))
            completed[no].append(step)
            phase_read[no].update(r["road"]["index"] for r in covering)
            note(no, op, "BUILT", "APPROVED_REPLACEMENT" if any(r["prefab"] in alt for r in covering) else "MATCHED", covering)
            continue
        match = None
        if same_capture and approved(no):
            eligible_aliases = {road_index[alias["road"]["index"]] for changed_at, alias in aliases
                                if changed_at > no and alias["prefab"].casefold() in piece.prefabs}
            readback = current_roads()
            match = readback.find(piece, eligible_aliases, competing=competing)
            route = [roads[k] for k in match.roads]
            if (route and _zoning_road_covered(no, step, route)
                    and (not competing or readback.proves_forks(piece, match.roads, competing))):
                extra = {r["prefab"] for r in route if r["prefab"].casefold() not in piece.prefabs}
                if extra:
                    step["expect"]["alt"] = sorted(extra.union(step["expect"].get("alt", ())))
                for k in match.roads:
                    index = roads[k]["road"]["index"]
                    strict_ops[no][index].add(op)
                    phase_read[no].add(index)
                    twins.setdefault(k, piece)
                completed[no].append(step)
                note(no, op, "BUILT", "FORK_PATH_VERIFIED" if competing else match.reason, route)
                continue
        if competing:
            missing[no].append(op)
            if match:
                competing.update(match.candidates)
                competing.update(match.roads)
            note(no, op, "UNKNOWN", "AMBIGUOUS_CURRENT_PATH", candidates=(roads[k] for k in competing))
            continue
        pulled = [points for changed_at, expect, _ in changes if changed_at > no and expect["kind"] == "roadwork_demolish"
                  if (points := _zoning_road_removed(piece, expect, terrain))]
        if pulled and not _missing_roads([(no, step)], [*pulled, *map(city_plan._road_points, coverage_roads)]):
            torn[no].extend(pulled)
            note(no, op, "BUILT", "APPROVED_DEMOLITION", coverage_roads)
        elif piece.path[1] is not None and any(
                all(min(dist(p, _xz(road[end])) for end in ("start", "end")) <= city_plan.SNAP_M for p in (path[0], path[-1]))
                for prefab in piece.prefabs for road in curve_unread[prefab]):
            uncertain[no].append(op)
            note(no, op, "UNKNOWN", "GEOMETRY_UNAVAILABLE",
                 candidates=(roads[k] for k in match.candidates) if match else here)
        else:
            missing[no].append(op)
            reason = ("CAPTURE_IDENTITY_UNVERIFIED" if not same_capture else "ORIGINAL_APPROVAL_UNVERIFIED" if not approved(no)
                      else match.reason if match and not match.roads else "NO_VERIFIED_CONTINUOUS_PATH")
            note(no, op, "MISSING" if reason == "NO_COMPATIBLE_ROAD" else "UNKNOWN", reason,
                 candidates=(roads[k] for k in match.candidates) if match else here)

    nodes = {j["node"]["index"]: j for j in graph.get("junctions") or [] if "node" in j}
    touching: dict[Any, list[int]] = defaultdict(list)
    short = city_plan._Groups()
    ends = {}
    for index, road in seen.items():
        if city_plan.polyline_length(city_plan._road_points(road)) < 2 * city_plan.SNAP_M:
            short.join(road["startNode"], road["endNode"])
        for end in ("start", "end"):
            node = road[end + "Node"]
            touching[node].append(index)
            ends[node] = road[end]
    outside = {item["node"]["index"] for item in (snapshot.get("outside_connections") or {}).get("items", [])
               if item.get("node") and "Road" in item.get("types", [])}
    for node, position in ends.items():
        nodes[node] = {"position": position, "roadsConnected": len(touching[node]), **nodes.get(node, {}),
                       "outsideConnection": node in outside or nodes.get(node, {}).get("outsideConnection")}
    hub_unread: dict[int, list[str]] = defaultdict(list)
    hub_phases = {f["phase"] for f in plan.get("facilities", ()) if f["place"] == "interchange" and f["phase"] <= last}
    for no in sorted(hub_phases):
        order = read_order(no)
        for planned in _plan_steps(plan, no):
            expect, op = planned["expect"], planned["op_id"]
            if expect["kind"] != "interchange":
                continue
            step = _zoning_road_receipt(order, op, planned["route"], expect, frame, revision, revision_floor)
            if not step:
                missing[no].append(op)
                continue
            response = (step["result"].get("response") or {}).get("body")
            real_ends = response.get("newNetEnds") if isinstance(response, dict) else None
            if not real_ends:
                hub_unread[no].append(op)
            elif _interchange_end_state(real_ends, (_xz(nodes[node]["position"]) for node in ends)) != "built":
                missing[no].append(op)
    around: dict[Any, set[int]] = defaultdict(set)
    for node, indexes in touching.items():
        around[short.find(node)].update(indexes)
    base = city_plan.joint_context(pieces, roads, terrain, twins)
    joint_paths = {p.op_id: p.points for p in pieces} if strict_ops else {}
    for no, steps in completed.items():
        if missing[no] or uncertain[no]:
            # 既有快路径仍沿用原先整期齐备后才查接点的规则。补证路线若能查先查，缺的接合也不能标已证。
            if not strict_ops[no]:
                continue
        order = {"steps": steps, "joints": city_plan.road_joints(plan, snapshot, no, base)}
        near = set().union(*(around[short.find(seen[k][end])] for k in phase_read[no] for end in ("startNode", "endNode")))
        wrong = _wrong_joints(order, {s["op_id"] for s in steps}, {k: seen[k] for k in near}, nodes, torn=torn[no],
                              road_ops=strict_ops[no], joint_paths=joint_paths)
        failed = list(dict.fromkeys([*wrong["islands"], *(item["op"] for kind in ("unmet", "crossed") for item in wrong[kind])]))
        missing[no].extend(failed)
        for op in failed:
            if row := evidence.get((no, op)):
                row.update(status="UNKNOWN", reason="JOINT_CHECK_FAILED", candidate_refs=row["road_refs"], road_refs=[])

    if road_evidence is not None:
        road_evidence.extend(evidence.values())
    blocked = {}
    for no in wanted:
        details = [f"第 {phase} 期 {len(ops)} 段（{'、'.join(ops[:5])}）" for phase, ops in sorted(missing.items()) if phase <= no and ops]
        curves = [f"第 {phase} 期 {'、'.join(ops[:5])}" for phase, ops in sorted(uncertain.items()) if phase <= no and ops]
        evidence = ("快照只读到弯路端点，缺曲线控制点：" + "；".join(curves) + "。先由支持道路曲线回读的桥补采，再核对是否已经建成。") if curves else ""
        hubs = [f"第 {phase} 期 {'、'.join(ops[:5])}" for phase, ops in sorted(hub_unread.items()) if phase <= no and ops]
        if hubs:
            evidence += "立交工单缺实际道路端点：" + "；".join(hubs) + "。施工员补查立交路端及其连接，再采集。"
        if details:
            code = "EARLIER_PHASE_INCOMPLETE" if any(phase < no and ops for phase, ops in missing.items()) else "ROAD_PHASE_INCOMPLETE"
            blocked[no] = Halt(code, "快照中未核实道路建成或接通：" + "；".join(details)
                               + "。核对缺路；已有获批拆除的补齐完工记录，再重新采集。" + evidence)
        elif evidence:
            blocked[no] = Halt("ROAD_READBACK_INCOMPLETE", evidence)
    return blocked


def _earlier_orders(folder: Path, proposal: str, phase: int) -> dict[int, dict[str, Any]]:
    files = {no: folder / f"{proposal}-p{no}.json" for no in range(1, phase)}
    return {no: load_json(str(file)) for no, file in files.items() if file.is_file()}


def _inherit(order: dict[str, Any], orders: dict[int, dict[str, Any]], gone: list[list[city_plan.Point]]) -> None:
    """接续前面各期工单的现状：相邻的同名设施、认旧档用的地基路段、拆了还没还的东西。

    编单时填一次，每次开工取锁后再填一次：一次编几期时，编单那会儿前面的期可能还没建，或还没还清。
    """
    # 前面分期的设施：相邻的同名设施不能互相冒充。
    order["neighbours"] = [s for old in orders.values() for s in old["steps"] if s["expect"]["kind"] == "building" and _was_sent(s)]
    # 读回旧档靠它认出来，所以连续施工里只能拿确实建成过的路。
    first = order.get("campaign_from", order["phase"])
    road = next((s for no in sorted(orders, reverse=True) if no >= first for s in reversed(orders[no]["steps"])
                 if s["state"] == "ok" and _is_road(s) and not _runs_into(s, gone)), None)
    if road:
        order["foundation"] = {**road, "result": {}}
    _inherit_debts(order, list(orders.values()))


def _inherit_debts(order: dict[str, Any], orders: list[dict[str, Any]]) -> None:
    """前面分期拆了还没还的，连同开工前的基数带到本期；每次按现状重算。

    带来的条目记 inherited，带来的基数记在 inherited_before。原工单已核清的从本期去掉，再没有带来的条目时基数也去掉：
    还清之后市长自己改线与拆路无关。本期自己拆的、自己记的基数不动。
    """
    def cleared(record: dict[str, Any]) -> bool:
        """每一期都会带上再前面几期的，只看原件；找不到原件，或那张工单的公交线路还没核对过，都不算核清。"""
        own = [r.get("ok") and "lines_before" not in old for old in orders for r in old.get("restore", [])
               if _record_key(r) == _record_key(record) and not r.get("inherited")]
        return bool(own) and all(own)

    was = order.get("restore", [])
    kept = [record for record in was if not (record.get("inherited") and cleared(record))]
    have = {_record_key(record) for record in kept}
    owed = {_record_key(record): record for old in orders for record in old.get("restore", []) if not record.get("ok") and not cleared(record)}
    added = [{**record, "inherited": True} for key, record in owed.items() if key not in have]
    if was or added:
        order["restore"] = kept + added
    left = any(record.get("inherited") for record in kept + added)
    if left and not added and len(kept) == len(was):
        return
    before = {key: order.pop(key) for key in order.pop("inherited_before", []) if key in order}
    for key in ("outside_before", "lines_before") if added else before if left else ():  # 核对通过的工单会丢掉线路基数，两项分开找；先找原件
        found = next((old[key] for old in sorted(orders, key=lambda old: key in old.get("inherited_before", [])) if key in old), before.get(key))
        if found is not None and key not in order:
            order[key] = found
            order["inherited_before"] = [*order.get("inherited_before", []), key]


def _runs_into(step: dict[str, Any], gone: list[list[city_plan.Point]]) -> bool:
    return any(city_plan.runs_into(city_plan._polyline(_path(step)), line) for line in gone)


def _add_joins(plan: dict[str, Any], phase: int, earlier: list[dict[str, Any]], steps: list[dict[str, Any]],
               snapshot: dict[str, Any]) -> None:
    """给每段路记下施工时哪几端应当接上已有的东西（0 起点，1 终点），给立交记下要接到它身上的路端。"""
    hubs = []
    for f in plan.get("facilities", []):
        if f["place"] == "interchange" and f["phase"] <= phase:
            size = plan["prefabs"][f["prefab"]]["geometry"]["size"]
            at = float(f["x"]), float(f["z"])
            # 知道真实路端就按桥的吸附距离判断；读不出路端的立交才按占地估计。
            ends = city_plan._hub_ends(plan, f, city_plan.Site(at, float(f["rotation"]), (0.0, 0.0)))
            hubs.append((f["id"], ends or [at], city_plan.SNAP_M if ends else math.hypot(size["x"], size["z"]) / 2))
    # 各种道路都能互接；管线、电力线、轨道分水污、高低压和制式，同名才算接得上。
    def layer(step: dict[str, Any]) -> tuple[str, str]:
        return step["work"], "" if step["work"] == "road" else step["expect"]["prefab"]

    # 键是两端抬升；现有道路为 None，它与方案是否同层由 validate 按实际高度查过。
    laid: dict[tuple[str, str], Any] = defaultdict(city_plan._Nearby)

    def lay(step: dict[str, Any]) -> None:
        laid[layer(step)].add((step["params"].get("e1", 0), step["params"].get("e2", 0)), city_plan._polyline(_path(step)))

    def meets(step: dict[str, Any], end: tuple[float, float], elev: float) -> bool:
        """已修好的同类路里，有没有与这一端同层、又在吸附距离内的。"""
        return any(ends is None or abs(ends[0] + (ends[1] - ends[0]) * at - elev) < city_plan.LEVEL_GAP_M
                   for ends, _, at in laid[layer(step)].within(end, step["params"].get("snap", city_plan.SNAP_M)))

    gone = _Lines(city_plan.demolished_lines(plan, phase))  # 要拆掉的路不能拿来当接头
    for step in earlier:
        if step["expect"]["kind"] == "net" and gone.gap(_middle(city_plan._polyline(_path(step)))) > MID_TOLERANCE_M:
            lay(step)
    ours = _Lines(city_plan._polyline(_path(step)) for step in filter(_is_road, [*earlier, *steps]))
    for road in city_plan._existing_roads(snapshot) or []:
        line = city_plan._road_points(road)
        # 续办时本方案自己的路也在快照里，不能拿来证明自己接上了
        if ours.gap(_middle(line)) == math.inf and gone.gap(_middle(line)) > MID_TOLERANCE_M:
            laid["road", ""].add(None, line)
    # 轨道还要接上车站和车辆段自带的股道。更晚分期才建的站现在没有，不算。
    ports: dict[str, dict[int, str]] = {}
    if any(step["work"] == "track" for step in steps):
        pieces, _, _, sites = _layout(plan)
        here = {f["id"] for f in plan.get("facilities", []) if f["phase"] <= phase}
        ports = {op: {i: site for i, site in ends.items() if site in here}
                 for op, ends in plan_clearance.station_ends(plan, [p for p in pieces if p.net == "track"], sites).items()}
    approaches: dict[str, list[Any]] = defaultdict(list)
    for step in steps:
        if step["expect"]["kind"] != "net":
            continue
        path = _path(step)
        step["joins"], at_sites = [], ports.get(step["op_id"], {})
        if at_sites:
            step["at_sites"] = {str(i): site for i, site in at_sites.items()}  # 工单存成 JSON，键只能是字符串
        for i, end in enumerate((path[0], path[2])):
            near = [hub for hub, spots, reach in hubs if step["work"] == "road" and min(dist(end, at) for at in spots) < reach]
            for hub in near:
                approaches[hub].append([step["op_id"], *end])
            if near or i in at_sites or meets(step, end, step["params"].get(f"e{i + 1}", 0)):
                step["joins"].append(i)
        lay(step)
    for step in steps:
        if step["expect"]["kind"] == "interchange":
            step["approaches"] = approaches[step["op_id"]]
            # 立交放下以后就是一组普通道路；记住它范围内原有的路，核对时才分得清。
            at, size = tuple(step["expect"]["at"]), plan["prefabs"][step["expect"]["prefab"]]["geometry"]["size"]
            lines = [city_plan._road_points(road) for road in city_plan._existing_roads(snapshot) or []]
            step["under"] = [[list(p) for p in line] for line in lines
                             if city_plan._nearest(line, at)[0] <= math.hypot(size["x"], size["z"]) / 2 + city_plan.SNAP_M]


def _compile_warnings(plan: dict[str, Any], phase: int, order: dict[str, Any],
                      before: dict[int, list[dict[str, Any]]], changed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []

    def warn(code: str, ids: list[str], message: str) -> None:
        if ids:
            out.append({"code": code, "ids": ids, "phase": phase, "message": message})

    for no, steps in before.items():
        warn("EARLIER_PHASE_UNFINISHED", [s["op_id"] for s in steps if s["state"] != "ok"], f"第 {no} 期工单还有步骤没有记为完成")
    for note in changed:
        warn("EARLIER_ROAD_TYPE_CHANGED", note["ids"], f"第 {note['phase']} 期有路在现场换过型、没登记，不影响本期，重编第 {note['phase']} 期前要登记，"
                                                       "办法见 ROAD_TYPE_CHANGED")
    waiting = consultation.tia_rulings(plan, order["plan"], consultation.tia_due(plan, order["plan"], [phase]))[1]
    warn("TIA_APPLICABILITY", list(waiting), "车站、码头、机场、货运站、大学或大医院，须由对口规划局认定是否要做 TIA；没有有效的“不适用”认定，连续施工会推迟，单独施工要附 TIA 回执。"
                                             + consultation.by_reason(waiting))
    warn("UPGRADE_OVERWRITES", [u["id"] for u in plan.get("upgrades", []) if u["phase"] == phase and u.get("segments")],
         "现装桥的道路升级是覆盖写：现状路段上人工设过的禁转、斑马线和已有升级会丢；带 roadUpgradeEdit 能力的桥按增量写")
    warn("ORPHANED", [s["op_id"] for s in order["orphaned"]],
         "已建成但现行方案不再包含，施工不会拆它们；须市长决定去留")
    return out


def _started(order: dict[str, Any], *, since: bool = False) -> bool:
    """这张工单动过工没有。since 只看编出来以后：重编带过来、还没重新核对的状态不算。"""
    return any((step["state"] != "pending" or step["attempts"]) and not (since and step.get("recheck")) for step in order["steps"])


def _carry_over(old: dict[str, Any], new: dict[str, Any], everything: list[dict[str, Any]], again: bool = False,
                *, revision_floor: int = 0) -> None:
    """续办：已建的靠回读重新认定，只带过来回读认不出的状态、桥给过的实际位置和市长的拆除批准。

    again 只给连续施工：同一版里又采了更晚的快照、这一期编好后还没碰过的，可以照新快照再编一次。
    """
    if (old["save_id"], old["synthetic"]) != (new["save_id"], new["synthetic"]):
        raise Halt("IDENTITY_MISMATCH", f"已有的工单属于存档 {old['save_id']}")
    newer = again and new["revision"] == old["revision"] and (new["snapshot_frame"] or 0) > (old.get("snapshot_frame") or 0)
    if _started(old, since=newer) and new["revision"] <= old["revision"]:
        raise Halt("REVISION_NOT_ADVANCED", f"工单已在 revision {old['revision']} 开工，须加一、重新采集后再编制")
    if old.get("removed"):
        new["removed"] = old["removed"]
    left = {step["op_id"]: step for step in old["steps"]}
    sent, same = set(), {step["op_id"] for step in everything} - set(left)  # same：没变的路段，含前面分期的
    for step in new["steps"]:
        prior = left.get(step["op_id"])
        if (prior is None or any(prior.get(key) != step.get(key) for key in ("route", "params"))
                or _without_alt(prior.get("expect")) != _without_alt(step.get("expect"))):
            continue
        del left[step["op_id"]]
        for key in ("demolish_approval", "accept_warnings", "stop_lines"):  # 人在工单里写的和停手线跟着步骤走
            if prior.get(key):
                step[key] = prior[key]
        step["was_sent"] = _was_sent(prior)
        same.add(step["op_id"])
        if step["was_sent"]:
            sent.add(step["op_id"])
        if prior["state"] in ("sent", "unknown") or (
                prior["state"] == "ok" and step["expect"]["kind"] in ("interchange", "sim", "junction")):  # 旧桥靠回执认路口控制
            step.update({key: prior[key] for key in ("state", "attempts", "result", "under") if key in prior}, recheck=True)
        else:
            if prior["state"] == "ok" or prior["state"] == "failed" and _acknowledged(prior) or prior.get("was_built"):
                step["was_built"] = True  # 重编前算已建，还没回读过：合版时（plan_parts._sources）仍按已建，不许改掉
            step["result"] = {key: prior["result"][key] for key in HINTS if key in prior["result"]}
            why = prior["result"].get("blocked") or prior["result"].get("last_blocked")
            if why and prior["state"] != "ok":  # 跳过原因跟着走，免得重编后停在补建之前时清单漏报
                step["result"]["last_blocked"] = why
    # 拆了什么、开工前有什么，重编后现场已看不出来。
    for key in ("outside_before", "lines_before", "outages_before", "growth_base", "growth_own", "bottleneck_streak"):
        if key in old:
            new[key] = old[key]
    if old["revision"] < revision_floor:
        if _city_growth_started(old) or any(key in old for key in (CITY_GROWTH_BASE, "growth_base", "growth_own")):
            new[CITY_GROWTH_BASE] = {"reset_revision": new["revision"]}  # 台账证实已换时间线
    elif CITY_GROWTH_BASE in old or (seed := _city_growth_seed(old)):
        new[CITY_GROWTH_BASE] = old[CITY_GROWTH_BASE] if CITY_GROWTH_BASE in old else seed
    rework_run.forget_undone(new)
    if inherited := [key for key in new.pop("inherited_before", []) if key not in old] + old.get("inherited_before", []):
        new["inherited_before"] = inherited
    if not new["growth_rate"]:  # 这份快照算不出户数口径，沿用上次算的
        new["growth_rate"] = old.get("growth_rate", {})
    if "restore" in old:  # 前面分期后来又记下的也要留着
        have = {_record_key(record) for record in old["restore"]}
        new["restore"] = old["restore"] + [r for r in new.get("restore", []) if _record_key(r) not in have]
    # 接错以后现场高度会变，重算就看不出来了：两条路都没改、本路已修的，沿用原来的要求。
    for kind, spots in new["joints"].items():
        spots += [spot for spot in old.get("joints", {}).get(kind, []) if spot["op"] in sent and (spot["other"] is None or spot["other"] in same)
                  and not any((spot["op"], spot["other"]) == (s["op"], s["other"]) and dist(tuple(spot["at"]), tuple(s["at"])) < city_plan.SNAP_M
                              for s in spots)]
    gone = [{**step, "op_id": f"{step['op_id']}@r{old['revision']}"} for step in left.values() if _was_sent(step)]
    # 退区和拆楼不在现场留下东西，改版删掉了也不算遗留。
    new["orphaned"] = [step for step in [*old.get("orphaned", []), *gone]
                       if _local_traffic_unsettled(step) or (
                           step["expect"]["kind"] not in ("sim", "checkpoint", "dezone", "dezone_demolish", *CHANGE_KINDS, *plan_rework.KINDS)
                           and not _still_planned(step, everything))]


def _without_alt(value: Any) -> Any:
    """expect.alt 只说现场还可能是什么路型；登记换型以后，这一步仍是原来那一步。"""
    return {key: v for key, v in value.items() if key != "alt"} if isinstance(value, dict) else value


def _was_sent(step: dict[str, Any]) -> bool:
    return step["state"] != "pending" or bool(step.get("was_sent"))


def _acknowledged(step: dict[str, Any]) -> bool:
    """桥对这一步回过成功。"""
    return 200 <= ((step["result"].get("response") or {}).get("status") or 0) < 300


def _lost(step: dict[str, Any]) -> bool:
    """发出过、桥没回过成功：现场对不上时认不出做没做成。"""
    return step["state"] in ("sent", "unknown") and not _acknowledged(step)


def _local_traffic_unsettled(step: dict[str, Any]) -> bool:
    return step.get("state") in ("sent", "unknown") and "local_traffic" in (step.get("result") or {})


def _require_local_traffic_settled(order: dict[str, Any]) -> None:
    """局部换路已可能落地，普通回读不足以确认它的保护项。"""
    for step in (*order["steps"], *order.get("orphaned", [])):
        if _local_traffic_unsettled(step):
            raise Halt("LOCAL_TRAFFIC_UNSETTLED", {
                "op_id": step["op_id"], "state": step["state"],
                "message": "局部治堵的结果尚未确认，保持暂停。先用 verify 只读核对道路，再核信号、过街、邻路、设施和水电污。",
            })


def reopen(order: dict[str, Any], bridge: _Bridge) -> bool:
    """连续施工再次运行时，上次跳过的步骤重新放开，原因另存 last_blocked。返回有没有改动。

    已记 failed 的，只有现场确认没建、桥也没回过成功才退回待办；其余保持原状，仍按原规则停下或跳过。
    """
    _require_local_traffic_settled(order)
    site, changed = _Site(bridge, order), False
    for step in order["steps"]:
        blocked = step["result"].pop("blocked", None)
        if blocked is None:
            continue
        changed = True
        if step["state"] == "failed" and not _acknowledged(step) and site.absent(step):
            step.update(state="pending", attempts=0,
                        result={key: step["result"][key] for key in HINTS if key in step["result"]})
        step["result"]["last_blocked"] = blocked
    return changed


def _still_planned(step: dict[str, Any], steps: list[dict[str, Any]]) -> bool:
    """现行方案的某一步会在原地留下同样的东西，就不算遗留。"""
    expect = step["expect"]
    same = [s for s in steps if s["expect"]["kind"] == expect["kind"]
            and all(s["expect"].get(key) == expect.get(key)
                    for key in ("prefab", "type", "name", "zone", "polygon", "bearing", "mode", "approaches"))]
    if expect["kind"] == "building_upgrade":
        return any(plan_buildings.same_upgrade(expect, s["expect"]) for s in same)
    if expect["kind"] == "net":
        return _Lines(city_plan._polyline(_path(s)) for s in same).cover(_path(step), city_plan.SNAP_M, MID_TOLERANCE_M)
    if "at" in expect:
        near = STOP_TOLERANCE_M if expect["kind"] == "transit_stop" else _tolerance(expect)
        return any(dist(tuple(s["expect"]["at"]), tuple(expect["at"])) <= near for s in same)
    if expect["kind"] == "zone":
        x0, z0, x1, z1 = expect["rect"]
        return any(a <= x0 and b <= z0 and c >= x1 and d >= z1 for a, b, c, d in (s["expect"]["rect"] for s in same))
    return bool(same)


def _save(path: Path, order: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(order, ensure_ascii=False, separators=(",", ":")))
        handle.flush()
        os.fsync(handle.fileno())
    for wait in (*REPLACE_WAITS_S, None):
        try:
            return os.replace(temp, path)
        except PermissionError:  # Windows 上别的进程正读着这个文件时换不了，读完就好
            if wait is None:
                raise
            time.sleep(wait)


# ------------------------------------------------------------------ 放行判断

def _audit_summary(order: dict[str, Any]) -> dict[str, Any]:
    try:
        summary = json.loads(work_order_lock.DEFAULT_AUDIT_SUMMARY.read_text(encoding="utf-8"))
        same = (summary["save_id"], str(summary["revision"]), summary["synthetic"]) == (
            order["save_id"], str(order["revision"]), order["synthetic"])
    except (OSError, ValueError, KeyError, TypeError):
        same = False
    if not same or summary.get("audit_scope") != "full":
        raise Halt("AUDIT_MISMATCH", f"没有存档 {order['save_id']}、revision {order['revision']} 的 full 体检摘要")
    # 工单按分期收窄市长容许条件；连续施工开工核对只给了身份，看全城结论。
    return jam_tolerance.narrow(summary, order) if "approval" in order else summary


def _facility_audit_summary(order: dict[str, Any]) -> dict[str, Any]:
    """An optional citywide report only supplements an individually approved facility."""
    try:
        summary = load_json(str(work_order_lock.DEFAULT_AUDIT_SUMMARY))
        actual, expected = identity_of(summary), identity_of(order)
        if all(actual[key] == expected[key] and expected[key] is not None for key in ("save_id", "revision", "synthetic")):
            return summary
    except (OSError, ValueError, TypeError):
        pass
    return {"build_allowed": False, "build_blockers": [], "health_blockers": [], "audit_status": "UNAVAILABLE"}


def _why_blocked(summary: dict[str, Any]) -> str:
    if summary.get("build_allowed") is True and summary.get("build_scope") == "LIFELINES_FIRST":
        return (f"体检仍显示缺 {', '.join(map(str, summary.get('bootstrap_requirements') or []))}。设施没建就先建；"
                f"建好了还显示缺，是{SETTLE}")
    steps = summary.get("critical_steps") or (summary.get("summary") or {}).get("critical_steps") or []
    return (f"体检不允许施工。拦截原因：{', '.join(map(str, summary.get('build_blockers') or [])) or '未写明'}；"
            f"有严重问题的体检项：{', '.join(map(str, steps)) or '无'}")


def _gap_items(summary: dict[str, Any], step: dict[str, Any]) -> list[dict[str, Any]]:
    """补缺口清单里允许这一步的条目：清单内设施、它挂靠的路、停清单内站牌的公交线，以及水电污缺口的电力线和管线。

    零居民、水电污还没配齐时，水电污条目另放行修路，立交除外。
    """
    if summary.get("gap_fill_allowed") is not True:
        return []
    connect, work = step["route"] == "/build/road/connect", step["work"]
    first_works = LIFELINE_WORK if connect else set(city_plan.UTILITY_SERVICES)
    found = []
    for item in summary.get("gap_fill") or []:
        kinds, names = set(item.get("facilities") or []), set(item.get("prefabs") or [])
        if "bus_stop" in kinds:
            names.add(_token(None, "bus"))
        if (step["route"] in PLACE_ROUTES and _token(step["params"].get("prefab"), step["params"].get("type")) in names
                or step["route"] == "/transit/lines/create" and step.get("hosts") and names >= set(step["hosts"])
                or connect and work == "road" and names & set(step.get("hosts") or [])
                or kinds & set(LIFELINES) and (connect and work in ("power", "pipe")
                                               or summary.get("build_scope") == "LIFELINES_FIRST" and work in first_works)):
            found.append(item)
    return found


def _is_traffic_fix(summary: dict[str, Any], step: dict[str, Any], approval: Any = None) -> bool:
    """按治堵处理的修路或放立交。同一条路也在补缺口范围内时，市长按治堵点了名才算治堵。"""
    if not (summary.get("build_allowed") is not True and summary.get("traffic_fix_allowed") is True and step["work"] == "road"):
        return False
    given = approval if isinstance(approval, dict) else {}
    keys = {item.get("key") for item in summary.get("traffic_fix") or []}
    named = {step["op_id"], step["source"]} & set(given.get("steps") or []) and keys & set(given.get("codes") or [])
    return bool(named) or not _gap_items(summary, step)


def _red_light_approval_block(order: dict[str, Any], summary: dict[str, Any], step: dict[str, Any],
                              approval: Any) -> tuple[str, Any] | None:
    """分期批准不包括体检有严重问题时的施工，每轮补缺口、治堵都要市长另行批准，写明针对哪些问题；治堵还要点名修哪几条路。"""
    traffic = _is_traffic_fix(summary, step, approval)
    items = summary["traffic_fix"] if traffic else _gap_items(summary, step)
    codes = sorted({str(item.get("key")) for item in items})
    given = approval if isinstance(approval, dict) else {}
    if traffic and not {step["op_id"], step["source"]} & set(given.get("steps") or []):
        given = {}
    if ((given.get("save_id"), given.get("revision")) == (order["save_id"], order["revision"])
            and all(_text(given.get(key)) for key in ("approved_by", "evidence"))
            and set(codes) & set(given.get("codes") or [])
            and (summary.get("gap_fill_finance_check") is not True or _text(given.get("cost_note")))):
        return None
    cost = "、cost_note（造价和维护费）" if summary.get("gap_fill_finance_check") is True else ""
    if traffic:
        waiting = dict.fromkeys(s["source"] for s in order["steps"] if s["work"] == "road" and s["state"] != "ok")
        return "TRAFFIC_FIX_APPROVAL_REQUIRED", {"codes": codes, "roads": list(waiting), "message": (
            "体检有路网红灯，治堵要市长逐单批准。把市长的决定写成 JSON，用 --gap-fill-approval 附上："
            f"save_id、revision（须是本轮）、codes（traffic_fix 条目的 key）、steps（准修的方案要素 ID）、approved_by、evidence{cost}。"
            "施工按顺序进行，要修的路前面还有没点名的路时，把要修的路加进已完成的一期再报批")}
    return "GAP_FILL_APPROVAL_REQUIRED", {"codes": codes, "message": (
        "体检有严重问题，补缺口要市长逐单批准。把市长的决定写成 JSON，用 --gap-fill-approval 附上："
        f"save_id、revision（须是本轮）、codes（清单条目的 key）、approved_by、evidence{cost}。"
        + ("批准任一水电污条目，也就放行本期全部道路，立交除外" if summary.get("build_scope") == "LIFELINES_FIRST" else ""))}


def _scope_block(summary: dict[str, Any], step: dict[str, Any]) -> tuple[str, str] | None:
    """体检摘要是否允许这一步，不允许时给出 (错误码, 原因)。"""
    scope, work = summary.get("build_scope"), step["work"]
    if summary.get("build_allowed") is not True:
        if _gap_items(summary, step) or _is_traffic_fix(summary, step):
            return None
        if summary.get("gap_fill_allowed") is not True:
            if summary.get("traffic_fix_allowed") is True:
                return "TRAFFIC_FIX_ONLY", ("体检有路网红灯，只许按市长批准修路治堵；红灯消除、重新体检后才能继续别的步骤。"
                                            "要修的路排在后面时，把它加进已完成的一期，重新报批、revision 加一后 compile 续办")
            return "AUDIT_BLOCKED", _why_blocked(summary)
        items = summary.get("gap_fill") or []
        kinds = {kind for item in items for kind in item.get("facilities") or []}
        listed = {name for item in items for name in item.get("prefabs") or []}
        return "GAP_FILL_ONLY", (f"体检有严重问题，只许补建清单内的设施（{', '.join(sorted(kinds))}：{', '.join(sorted(listed))}）、"
                                 "它们挂靠的路，以及清单含水电污时的电力线和管线。所需设施不在本期或排在别的步骤后面时，"
                                 "把它加进已完成的一期，重新报批、revision 加一后 compile 续办")
    # 买地不建东西、不带人口，拦下会让含买地的分期一步都建不了；红灯时仍按上面拦。
    if scope == "LIFELINES_FIRST" and work not in (*LIFELINE_WORK, "tiles"):
        return "LIFELINES_FIRST", "水电污还没配齐，本轮只许修路和建供电、供水、排污设施"
    if scope not in ("NORMAL", "LIFELINES_FIRST"):
        return "AUDIT_BLOCKED", f"体检摘要的 build_scope 无法识别：{scope!r}"
    return None


def _site_covers(site: dict[str, Any], rect: list[float]) -> bool:
    """路口取样的地块是否盖住整块分区；地块边线上容 1 m 舍入。"""
    x0, x1 = sorted((rect[0], rect[2]))
    z0, z1 = sorted((rect[1], rect[3]))
    if "radius" in site:
        return all(dist(corner, (site["x"], site["z"])) <= site["radius"] + 1 for corner in ((x0, z0), (x1, z0), (x1, z1), (x0, z1)))
    # 比面积才看得出凹形地块在分区中间留的缺口。
    inside = (x0 + 1, z0 + 1, x1 - 1, z1 - 1)
    area = (inside[2] - inside[0]) * (inside[3] - inside[1])
    return any(city_plan._clipped_area([tuple(p) for p in polygon], inside) >= area - 1
               for polygon in site.get("polygons") or [site["polygon"]])


def _tia_block(order: dict[str, Any], receipt: Any, kind: str, population: Any, blocks: int, added: Any,
               zones: list[dict[str, Any]]) -> tuple[str, str] | None:
    """kind 是这块分区要求的准入类型；population 取体检摘要；blocks、added、zones 是本期的高密街坊数、人口增量上限和高密分区。"""
    if not isinstance(receipt, dict):
        return "TIA_REQUIRED", f"高密分区，以及没有“不适用”认定的车站、码头、机场、货运站、大学、大医院，须用 --tia-receipt 附本工单的 TIA 准入回执。{TIA_SAMPLING}"
    expected = {"wo_id": order["wo_id"], "proposal_id": order["proposal_id"],
                "identity": {key: order[key] for key in ("save_id", "run_id", "synthetic", "revision")}}
    if any(receipt.get(key) != value for key, value in expected.items()):
        return "TIA_IDENTITY_MISMATCH", f"TIA 回执不属于当前工单、方案或 revision。{TIA_SAMPLING}"
    if receipt.get("plan_sha256") != order["plan_sha256"]:
        return "TIA_PLAN_MISMATCH", "TIA 回执的 plan_sha256 与批准的方案不一致；方案改过就要重做 TIA"
    if receipt.get("admission") != "ALLOW" or kind not in (receipt.get("proposal_types") or []):
        return "TIA_DENIED", f"TIA 判定为 {receipt.get('admission')}，类型 {receipt.get('proposal_types')}，这一步需要 {kind}"
    if kind == "high_density_housing":
        housing = receipt.get("housing") or {}
        if type(population) is not int or housing.get("population") != population:
            return "TIA_HOUSING_MISMATCH", f"回执写现有人口 {housing.get('population')}，本轮体检摘要是 {population}"
        if type(housing.get("blocks")) is not int or housing["blocks"] < blocks:
            return "TIA_HOUSING_MISMATCH", f"回执写 {housing.get('blocks')} 个街坊，本期高密住宅实际覆盖 {blocks} 个"
        if type(added) is not int or type(housing.get("population_increment")) is not int or housing["population_increment"] < added:
            return "TIA_HOUSING_MISMATCH", (f"回执写新增 {housing.get('population_increment')} 人，方案本期的 population_add_max 是 {added}；"
                                            "回执不得少于方案，方案没写就补上")
    site = receipt.get("junction_site")
    if not site:
        return "TIA_SITE_MISMATCH", "回执没有附路口取样，看不出核对的是哪些路口；用 junction_review.py sample 取样后重出回执（高密分区的地块用 --plan 取；车站、机场这类设施用 --site x,z,半径 或 --site-polygon，盖住整座占地）"
    outside = [zone["id"] for zone in zones if not _site_covers(site, zone["rect"])]
    if outside:
        return "TIA_SITE_MISMATCH", f"路口取样的地块没有盖住 {'、'.join(outside)}；用 junction_review.py sample 重做：高密分区的地块用 --plan 取，车站、机场这类设施用 --site x,z,半径 或 --site-polygon 盖住整座占地"
    return None


def _demolition_approved(step: dict[str, Any], preview: dict[str, Any]) -> bool:
    """只放行市长按清单批准过的拆除；预演清单被截断、多出对象或还动了别的，一律不放。"""
    approval, planned, result = step.get("demolish_approval"), preview.get("willDemolish") or {}, preview.get("result") or {}
    if not (isinstance(approval, dict) and _text(approval.get("approved_by")) and _text(approval.get("evidence"))
            and isinstance(approval.get("items"), list) and (preview.get("zoning") or {}).get("occupiedCells") == 0):
        return False
    items, deleted = planned.get("items") or [], result.get("deleted") or []
    if (not items or planned.get("count") != len(items) or result.get("deletedCount", 0) != len(deleted)
            or any(item.get("building") for item in deleted)):
        return False
    left = list(approval["items"])
    for item in items:
        match = next((i for i, ok in enumerate(left) if _same_object(ok, item)), None)
        if match is None:
            return False
        del left[match]
    return True


def _only_occupied(preview: dict[str, Any]) -> int:
    """划区预演要请示的唯一原因是占用格时返回格数，否则返回 0。预演带错误，或要拆的清单缺项、不为空、被截断，都不算。"""
    doomed, result = preview.get("willDemolish") or {}, preview.get("result") or {}
    taken = (preview.get("zoning") or {}).get("occupiedCells")
    if (preview.get("verdict") != "needs_approval" or type(taken) is not int or preview.get("errors") or preview.get("errorCount")
            or doomed.get("count") != 0 or doomed.get("items") or doomed.get("truncated")
            or result.get("deletedCount") != 0 or result.get("deleted") or result.get("deletedTruncated")):
        return 0
    return max(taken, 0)


def _nothing_to_zone(preview: dict[str, Any]) -> bool:
    """划区预演没有报错，只是一格都不会变：框里没有可划的格子。桥回 ok=false、verdict=nothing_generated、errors 空。"""
    return (preview.get("verdict") == "nothing_generated" and not preview.get("errors") and not preview.get("errorCount")
            and (preview.get("zoning") or {}).get("changedCells", 0) == 0)


def _lot_cells(building: dict[str, Any]) -> list[tuple[float, float]]:
    """建筑地块每一格的中心。游戏也是逐格核对地块下的分区（ZoneCheckSystem）。读不到地块尺寸时只取建筑位置。"""
    at, size = _xz(building["position"]), building.get("lotMeters") or {}
    wide, deep = (max(1, round((size.get(key) or 0) / city_plan.CELL_M)) for key in ("width", "depth"))
    (x, z), (ux, uz), _, _ = city_plan._box(at, building.get("facingDegrees") or 0, 0, 0)
    steps = [((i - (wide - 1) / 2) * city_plan.CELL_M, (j - (deep - 1) / 2) * city_plan.CELL_M) for i in range(wide) for j in range(deep)]
    return [(x + a * ux - b * uz, z + a * uz + b * ux) for a, b in steps]


def _same_object(a: Any, b: Any) -> bool:
    try:
        return a["prefab"].casefold() == b["prefab"].casefold() and dist(_xz(a["position"]), _xz(b["position"])) <= 1.0
    except (TypeError, KeyError, AttributeError, ValueError):
        return False  # 预演没给名字或位置，就认不出是不是同一个


def _preview_path(step: dict[str, Any]) -> str | None:
    # 路口和开采区的预演要看桥的回读和回执（preview_junction、preview_lot），现装桥没有；守卫放行了路由也不算有预演。
    if step["route"] in ("/build/junction", city_plan.EXTRACTOR_ROUTE):
        return None
    path = "/build/preview/" + step["route"].removeprefix("/build/").removeprefix("/")
    return path if path in bridge_guard.PREVIEW_POST_PATHS else None


def _side_on(side: str, sign: int) -> str:
    """方案按自己的线说左右；现场路段走向相反就对调。"""
    return side if side == "both" or sign > 0 else {"left": "right", "right": "left"}[side]


def _unchanged(status: int, body: Any) -> bool:
    """增量升级桥说这段路已经是这样（RequestHandlers.RoadUpgrades.cs）。"""
    return status == 409 and isinstance(body, dict) and str(body.get("error")).startswith("no_change")


def _ineffective(readback: dict[str, Any], names: list[str]) -> list[str]:
    """读回里不在路型掩码内的请求项：桥对这种升级回 effective=false（RoadUpgradeRules.Unlisted）。"""
    unlisted = {o.get("name") for o in readback.get("options") or [] if o.get("inPrefabMask") is False}
    return [name for name in names if name in unlisted]


def _not_effective(step: dict[str, Any], found: str, detail: Any) -> Halt:
    return Halt("UPGRADE_NOT_EFFECTIVE", {"op": step["op_id"], "upgrades": step["expect"]["upgrades"], "detail": detail,
                                          "message": f"桥回报这项升级在这种路上做不出效果，{found}；不记为建成。"
                                                     "改方案换路型或去掉这项后复批"})


def _no_preview(status: int, body: Any) -> bool:
    """桥没有这条预演路由。预制件找不到之类的 404 不算。"""
    return status == 404 and isinstance(body, dict) and str(body.get("error")).startswith(
        ("unknown endpoint", "no game-validated preview"))


# ------------------------------------------------------------------ 拆除清单

def _is_critical(prefab: str) -> bool:
    return any(word in prefab.casefold() for word in CRITICAL_WORDS)


def _demolished(preview: dict[str, Any], pieces: Iterable[dict[str, Any]] = ()) -> tuple[list[dict[str, Any]], int]:
    """预演要删掉的对象（按实体去重）和合并产生的临时段个数（result.deleted 里的 null）。清单看不全就停。

    pieces 是成片预演里各段自己的回执，它们的 willDemolish 是清单本身。
    """
    result, planned = preview.get("result") or {}, preview.get("willDemolish") or {}
    deleted, items = result.get("deleted") or [], planned.get("items") or []
    short = (result.get("deletedCount", 0) > len(deleted) or result.get("deletedTruncated")
             or planned.get("count", 0) > len(items) or planned.get("truncated")
             or (preview.get("demolition") or {}).get("truncated"))
    for piece in pieces:
        listed = piece.get("willDemolish") or []
        short = short or piece.get("willDemolishCount", 0) > len(listed)
        items = [*items, *listed]
    if short:
        raise Halt("DEMOLISH_TRUNCATED", {"result": result, "willDemolish": planned,
                                          "message": "要拆的对象超过回执能列出的上限，看不全拆了什么；须把这一步拆小，成片施工加 --no-batch 逐段修"})
    found: dict[Any, dict[str, Any]] = {}
    for item in [*deleted, *items]:
        if item is None:
            continue
        key = (item.get("index"), item.get("version")) if "index" in item else (item.get("prefab"), str(item.get("position")))
        found.setdefault(key, item)
    return list(found.values()), sum(item is None for item in deleted)


def zoned_over(steps: Iterable[dict[str, Any]], torn: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """已划好的框里游戏随后会清掉的自长建筑（跨框的只算一次，torn 里已经拆掉的不算），和没数出来的步骤。"""
    seen, found, uncounted = {str(r.get("entity")) for r in torn}, [], []
    for step in steps:
        over = step["result"].get("zoned_over") if step["state"] == "ok" else None
        if not over:
            continue
        if "uncounted" in over:
            uncounted.append(step["op_id"])
        for record in over.get("growables", []):
            if str(record["entity"]) not in seen:
                seen.add(str(record["entity"]))
                found.append(record)
    return found, uncounted


def grown_text(torn: int, later: int, uncounted: list[str]) -> str:
    """回执里说自长建筑的那句：已经拆掉的、改划后等游戏清掉的、没数出来的分开写。"""
    parts = [f"自长建筑 {torn + later} 栋" + (f"（已拆 {torn} 栋，改分区后游戏随后会清掉 {later} 栋）" if later else "")] if torn or later else []
    if uncounted:
        parts.append(f"{'、'.join(uncounted[:4])}{f' 等 {len(uncounted)} 框' if len(uncounted) > 4 else ''} 改分区，受影响的自长建筑没数出来")
    return "；".join(parts)


def _demolished_brief(records: list[dict[str, Any]], zoned: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """回执里的拆除清单：自长建筑只报总数，明细在工单的 removed 里；其余逐项列出。zoned 是这次划好的步骤。"""
    grown = [r for r in records if r["kind"] == "growable"]
    later, uncounted = zoned_over(zoned, grown)
    out = [{key: r[key] for key in ("op", "kind", "prefab", "at")} for r in records if r["kind"] != "growable"]
    if grown or later or uncounted:
        homes = [r["households"] for r in [*grown, *later] if "households" in r]
        out.append({"kind": "growable", **({"count": len(grown) + len(later)} if grown or later else {}),
                    **({"will_clear": len(later)} if later else {}), **({"uncounted": uncounted} if uncounted else {}),
                    **({"households": sum(homes)} if homes else {}),
                    "note": grown_text(len(grown), len(later), uncounted) + (f"，读到 {sum(homes)} 户" if homes else "")})
    return out


def _zoned_note(over: dict[str, Any]) -> str:
    """一个框改划有占用格的地：清掉几栋、列出哪些不受影响。"""
    parts = [f"占用格 {over['occupied_cells']} 格，按常规放行",
             f"受影响的自长建筑没数出来（{str(over['uncounted'])[:120]}）" if "uncounted" in over else
             f"游戏随后会清掉自长建筑 {len(over['growables'])} 栋（还没拆）"]
    if safe := over.get("unaffected"):
        parts.append(f"{'、'.join(safe)}不受影响")
    if unknown := over.get("unknown"):
        parts.append(f"{'、'.join(unknown)}认不出种类，是自长建筑才会被清掉，别的不受影响")
    return "；".join(parts)


def _excuse_growables(order: dict[str, Any]) -> None:
    """早先的工单把自长建筑也记在 restore 里：挪到 removed，不用还。"""
    grown = [r for r in order.get("restore", []) if r["kind"] == "growable"]
    if grown:
        order["removed"] = [*order.get("removed", []), *grown]
        order["restore"] = [r for r in order["restore"] if r["kind"] != "growable"]


def _record_key(record: dict[str, Any]) -> tuple[Any, ...]:
    return record["prefab"], tuple(record["at"]), str(record.get("entity"))


def _at_grade(graph: dict[str, Any]) -> list[list[float]]:
    """普通道路与快速路同层接成路口的节点位置；匝道和立交自带的路不算。判法与 city_plan 一致，只是查现场。"""
    roles: dict[Any, set[str]] = defaultdict(set)
    for road in graph["roads"]:
        if road.get("flowPercent") is None or road.get("partOfBuilding"):
            continue
        prefab = road.get("prefab")
        role = "ramp" if city_plan._is_ramp(prefab) else "expressway" if city_plan._is_expressway(prefab) else "road"
        for end in ("startNode", "endNode"):
            roles[road[end]].add(role)
    at = {j["node"]["index"]: _xz(j["position"]) for j in graph["junctions"] if "node" in j}
    return [list(at[node]) for node, found in roles.items() if {"expressway", "road"} <= found and node in at]


def _linked(roads: list[dict[str, Any]], a: city_plan.Point, b: city_plan.Point, *, directed: bool) -> bool:
    """沿这些路段能否从 a 走到 b；directed 时单行路只能顺行，对向车道不能顶替。"""
    lines = [city_plan._road_points(road) for road in roads]
    oneway = [directed and city_plan._is_oneway(road.get("prefab")) for road in roads]
    from_a, to_b = ([city_plan._nearest(line, p) for line in lines] for p in (a, b))
    starts = [i for i, (gap, _) in enumerate(from_a) if gap <= MID_TOLERANCE_M]
    goals = {i for i, (gap, _) in enumerate(to_b) if gap <= MID_TOLERANCE_M}
    for i in starts:
        # 一条单行路同时经过两端时，顺行方向上先到 a 才算走得通。
        if i in goals and (not oneway[i] or from_a[i][1] <= to_b[i][1]):
            return True
    leaving: dict[Any, list[int]] = defaultdict(list)
    for i, road in enumerate(roads):
        leaving[road["startNode"]].append(i)
        if not oneway[i]:
            leaving[road["endNode"]].append(i)
    seen, todo = set(starts), list(starts)
    while todo:
        i = todo.pop()
        for end in ("endNode",) if oneway[i] else ("startNode", "endNode"):
            for j in leaving[roads[i][end]]:
                if j in goals and j not in starts:
                    return True
                if j not in seen:
                    seen.add(j)
                    todo.append(j)
    return False


def _road_outside(bridge: _Bridge) -> int:
    items = bridge.read("/city/outside-connections")["items"]
    return sum("Road" in (item.get("types") or []) for item in items)


def _transit_lines(bridge: _Bridge) -> list[list[Any]]:
    lines = bridge.read("/transit/lines", limit=200)["lines"]
    return [[line.get("name"), line.get("type"), line.get("stops")] for line in lines]


def _restore_problem(site: _Site, order: dict[str, Any], record: dict[str, Any]) -> str | None:
    """这一条还回去没有；没有就返回缺什么。"""
    if record["kind"] == "swap":
        return rework_run.swap_problem(site, order, record)
    at = tuple(record["at"])
    if record["kind"] == "critical":
        if len(site.buildings_at(at, record["prefab"], REPLAY_RADIUS_M)) >= record["nearby"]:
            return None
        replaced = any(s["state"] == "ok" and s["expect"]["kind"] == "building"
                       and s["expect"]["prefab"].casefold() == record["prefab"].casefold()
                       and dist(tuple(s["expect"]["at"]), at) > BUILDING_NEAR_M and site.find(s) == "built" for s in order["steps"])
        return None if replaced else "关键设施没有重放"
    line = [tuple(p) for p in record["line"]]
    graph = site.around(line)
    if not graph["complete"]:
        raise Halt("READBACK_INCOMPLETE", "周边路段超过桥单次返回上限")
    if record["kind"] == "net":
        roads = [r for r in graph["roads"] if str(r.get("prefab")).casefold() == record["prefab"].casefold()]
    else:
        roads = [r for r in graph["roads"] if r.get("flowPercent") is not None
                 and (record["kind"] != "expressway" or city_plan._is_expressway(r.get("prefab")))]
    if not _linked(roads, line[0], line[-1], directed=record["kind"] == "expressway"):
        return "快速路主线没有贯通" if record["kind"] == "expressway" else "拆掉的路两端连不通"
    # 只看落在原线形上的路口：周边别处的平交与这次拆改无关，归方案校验和体检。拆之前就有的不算；方案本来就要在这里接、
    # 已经建成的也不算（匝道汇入用普通道路做的地下快速路，编工单时校验放行过，现场只看预制件名分不出来）。
    known = [*record.get("at_grade", []), *(spot for old in _orders_until(order) for spot in _ramp_joins(old))]
    if record["kind"] != "net" and any(city_plan._nearest(line, tuple(spot))[0] <= MEET_REACH_M
                                       and all(dist(tuple(spot), tuple(old)) > city_plan.SNAP_M for old in known)
                                       for spot in _at_grade(graph)):
        return "接回后普通道路与快速路同层平交"
    return None


def _ramp_joins(order: dict[str, Any]) -> list[list[float]]:
    """这张工单里已经建成、方案登记过的“匝道或快速路接普通道路”的接头。普通路接普通路的不算：那里后来接进快速路仍是平交。"""
    fast = {step["op_id"]: city_plan._is_expressway(step["expect"]["prefab"]) for step in order["steps"]
            if step["state"] == "ok" and step["expect"]["kind"] == "net"}
    return [spot["at"] for spot in order.get("joints", {}).get("meet", [])
            if spot["op"] in fast and fast[spot["op"]] != city_plan._is_expressway(spot["prefab"])]


def _orders_until(order: dict[str, Any]) -> list[dict[str, Any]]:
    """本单和同一存档前面各期的工单。没还清的条目会带到后面的期，切开它的那一步和它的接头还记在前面那张工单里。"""
    folder = Path(order["plan"]).parent.parent / "work-orders" if order.get("plan") else None
    files = [folder / f"{order['proposal_id']}-p{no}.json" for no in range(1, int(order["phase"]))] if folder else []
    earlier = [load_json(str(file)) for file in files if file.is_file()]
    return [order, *(old for old in earlier if (old["save_id"], old["synthetic"]) == (order["save_id"], order["synthetic"]))]


def _restore_gaps(site: _Site, order: dict[str, Any]) -> list[dict[str, Any]]:
    """还没还回去的东西。读不到的记 unverified，同样算没还。核对过的条目记 ok，供后续分期不再带着。"""
    _excuse_growables(order)
    if order.get("inherited_before") or any(record.get("inherited") for record in order.get("restore", [])):
        _inherit_debts(order, _orders_until(order)[1:])  # 前面的期可能刚核清
    if order.get("restore"):  # 早先的工单里同一条会重复好几份
        order["restore"] = list({_record_key(record): record for record in order["restore"]}.values())
    gaps: list[dict[str, Any]] = []

    def judge(what: dict[str, Any], problem: Callable[[], str | None]) -> bool:
        try:
            found = problem()
        except Halt as halt:
            gaps.append({**what, "unverified": True, "problem": f"未核实：{halt.code} {halt.reason}"})
            return False
        if found:
            gaps.append({**what, "problem": found})
        return not found

    for record in order.get("restore", []):
        if record["kind"] in ("expressway", "road", "net", "critical", "swap"):
            what = {key: record[key] for key in ("op", "kind", "prefab", "at")}
            record["ok"] = judge(what, lambda: _restore_problem(site, order, record))
        else:
            record["ok"] = True  # 一般设施只列出
    def outside() -> str | None:
        now, before = _road_outside(site.bridge), order.get("outside_before", 0)
        return f"道路外部连接从 {before} 个变成 {now} 个" if now < before else None

    def transit() -> str | None:
        now = {(name, kind): stops for name, kind, stops in _transit_lines(site.bridge)}
        broken = [name for name, kind, stops in order.get("lines_before", []) if now.get((name, kind), -1) < (stops or 0)]
        return f"公交线路断了或丢站：{'、'.join(map(str, broken))}" if broken else None

    if order.get("restore") or "lines_before" in order:
        judge({"kind": "outside_connections"}, outside)
        judge({"kind": "transit_lines"}, transit)
    return gaps


def _require_restored(site: _Site, order: dict[str, Any]) -> None:
    """推进模拟和收尾之前调用：没还回去就停，游戏在跑先暂停。"""
    if not order.get("restore") and "lines_before" not in order:
        return
    gaps = _restore_gaps(site, order)
    if not gaps:
        # 这批拆改已经还清：之后市长自己改线与拆路无关，不再拿旧线路基数比；下次再拆时重记。
        order.pop("lines_before", None)
        return
    if not _game_state(site.bridge, order)["simulation"]["paused"]:
        _sim(site.bridge, cancel=True)
    listed = [{key: r[key] for key in ("op", "kind", "prefab", "at")} for r in order.get("restore", [])
              if r["kind"] in ("facility", "other")]
    raise Halt("RESTORE_PENDING", {"missing": gaps, "listed": listed, "message": (
        "保持暂停：这些拆掉或切开的东西还没还回去。按 at 接回道路、重放设施后再运行本命令；没接回之前不要推进模拟")})


# ------------------------------------------------------------------ 推进与停手线

def _sim(bridge: _Bridge, **params: Any) -> None:
    try:
        status, body = bridge.call("POST", "/sim/run", params)
    except bridge_guard.BridgeTransportError as exc:
        raise Halt("SIM_UNKNOWN", f"推进模拟的请求没有回音（{exc}）；请看游戏是否在运行，续办会按帧号接上") from exc
    if status != 200:
        raise Halt("SIM_FAILED", {"status": status, "body": body})


def _outages(bridge: _Bridge, *, sources: dict[str, Any] | None = None, native_zero_required: bool = False) -> dict[str, Any]:
    """缺水、污水倒灌、缺电的楼数。城市事实分区读不到（旧桥、读档后旧值）就数告警图标；仍读不到记 None。"""
    try:
        status, body = bridge.call("GET", "/city/facts", {"sections": "water,electricity"})
    except bridge_guard.BridgeTransportError:
        status, body = 0, None
    facts = city_facts.sections({city_facts.BLOCK: body}) if status == 200 else {}
    fields = repair_incidents.UTILITY_FIELDS
    out = {key: (facts.get(section) or {}).get(field) for key, (section, field, _) in fields.items()}
    if sources is not None:
        if isinstance(body, dict) and (stale := body.get("stalenessWarning")):
            sources.update({key: {"endpoint": "/city/facts", "staleness_warning": stale} for key in fields})
            return out
        missing = []
        for key, (section, field, _) in fields.items():
            if type(out[key]) is int and out[key] >= 0:
                sources[key] = {"endpoint": "/city/facts", "field": f"{section}.{field}", "unit": "buildings",
                                "native_frame": body.get("frameIndex")}
            else:
                missing.append(key)
                out[key] = None
        if missing:
            try:
                notes = bridge.read("/city/notifications", limit=1000)
            except Halt as halt:
                sources.update({key: {"endpoint": "/city/notifications", "read_error": halt.reason} for key in missing})
            else:
                counts, evidence = repair_incidents.notification_counts(notes, missing)
                out.update({key: value for key, value in counts.items() if value > 0 or not native_zero_required})
                sources.update(evidence)
        return out
    if any(type(value) is not int for value in out.values()):
        notes = bridge.read("/city/notifications", limit=1000)
        rows = notes.get("notifications")
        if isinstance(rows, list) and notes.get("total", len(rows)) <= len(rows):
            for key, icon in OUTAGE_ICONS.items():
                if type(out[key]) is not int:
                    out[key] = len({str(row.get("target")) for row in rows if row.get("type") == icon})
    return out


def _deadlock_places(vehicles: dict[str, Any]) -> list[dict[str, Any]]:
    """死锁卡在哪几段路，最多三圈；停手时要直接告诉施工员去哪处理。"""
    block = vehicles.get("deadlocks")
    rows = block.get("items") if isinstance(block, dict) else None
    places = []
    for loop in rows[:3] if isinstance(rows, list) else []:
        if not isinstance(loop, dict):
            continue
        locations = loop.get("locations")
        nearby = [{key: where.get(key) for key in ("kind", "prefab", "position", "entity")}
                  for where in (locations[:4] if isinstance(locations, list) else []) if isinstance(where, dict)]
        places.append({"vehicles": loop.get("vehiclesQueued"), "vehicles_in_loop": loop.get("vehiclesInLoop"), "at": nearby})
    return places


def _deadlock_text(reading: dict[str, Any]) -> str:
    spots = [f"{where.get('prefab') or '道路'} ({where['position']['x']:.0f}, {where['position']['z']:.0f})"
             for loop in reading.get("deadlock_places") or [] for where in loop["at"] if where.get("position")]
    return f"，在 {'、'.join(dict.fromkeys(spots))}" if spots else ""


def _city_readings(bridge: _Bridge, *, vehicles: dict | None = None, outages: dict | None = None,
                   incident_sources: bool = False, repair_observe: bool = False) -> dict[str, Any]:
    """推进中暂停下来读的一组数。排队记录可能没有实体编号。"""
    errors = {}
    sources = {} if incident_sources else None

    def read(path: str, **params: Any) -> dict[str, Any]:
        try:
            return bridge.read(path, **params)
        except Halt as halt:
            if not repair_observe and not (incident_sources and path == "/city/vehicles"):
                raise
            errors[path] = halt.reason
            return {}

    if repair_observe:
        if vehicles is None:
            vehicles = read("/city/vehicles", limit=20)
        if outages is None:
            outages = _outages(bridge, sources=sources, native_zero_required=True)
    overview = read("/city/overview")
    traffic = read("/city/traffic", limit=20)
    if vehicles is None:
        vehicles = read("/city/vehicles", limit=20)
    queues = []
    # 05 §3.6：低于 25% 且排队不少于 10 辆的路段。
    slow = {road["road"]["index"] for road in traffic.get("worstRoads") or [] if road.get("flowPercent", 100) < 25}
    slow |= {item["owner"]["index"] for item in (traffic.get("bottlenecks") or {}).get("items") or [] if item.get("flowPercent", 100) < 25}
    for head in vehicles.get("queueHeads") or []:
        where = head.get("location") or {}
        queues.append({"vehiclesQueued": head.get("vehiclesQueued") or 0,
                       **{key: where.get(key) for key in ("kind", "prefab", "position", "entity")}})
    stuck = [q["entity"]["index"] for q in queues if q["vehiclesQueued"] >= 10 and (q["entity"] or {}).get("index") in slow]
    deadlocks = vehicles.get("deadlocks")
    places = _deadlock_places(vehicles)
    if sources is not None:
        sources["deadlocks"] = {"endpoint": "/city/vehicles", "field": "deadlocks.count", "unit": "reported_loops",
                                "native_frame": vehicles.get("frameIndex"), "locations_reported": places}
        if "/city/vehicles" in errors:
            sources["deadlocks"]["read_error"] = errors["/city/vehicles"]
    return {"at": now_iso(), "game_time": overview.get("gameDateTime"), "population": overview.get("population"),
            "population_with_move_in": overview.get("populationWithMoveIn"),
            "bottlenecks": (traffic.get("bottlenecks") or {}).get("count"),
            "deadlocks": deadlocks.get("count") if isinstance(deadlocks, dict) else None, "deadlock_places": places,
            "traffic_flow_percent": traffic.get("cityTrafficFlowPercent"), "stopped_vehicles": vehicles.get("stoppedVehicles"),
            "driving_vehicles": vehicles.get("drivingVehicles"),
            "slow_queues": len(stuck), "slow_places": sorted(set(stuck)),  # 路段编号，用来认两次读数是不是同一处
            "queues": sorted(queues, key=lambda q: -q["vehiclesQueued"])[:10],
            **(_outages(bridge, sources=sources) if outages is None else outages),
            **({"incident_sources": sources} if sources is not None else {}),
            **({"read_errors": errors} if errors else {})}


def _stop_lines(plan: dict[str, Any], phase: int, written: dict[str, Any] | None,
                jam: dict[str, Any] | None = None) -> dict[str, Any]:
    """jam 是本期生效的市长容许条件（jam_tolerance.of_order），只影响瓶颈处数。"""
    lines = {**GROWTH_STOP_LINES, **(written or {})}
    lines.pop(jam_tolerance.FIELD, None)  # 只认批准文件里的
    if jam:
        lines[jam_tolerance.FIELD] = jam
    approved = next(p for p in plan["phases"] if p["no"] == phase).get("population_add_max")
    caps = [cap for cap in (approved, lines.get("population_add_max")) if cap is not None]
    lines["population_add_max"] = min(caps) if caps else None
    lines["population_ratio"] = min(lines["population_ratio"], GROWTH_STOP_LINES["population_ratio"])
    return lines


def _written_lines(order: dict[str, Any], cap: int | None = None) -> dict[str, Any]:
    """工单各推进步骤写的停手线，加命令行人口上限。各项都是越小越严，取最小。"""
    written: dict[str, Any] = {}
    for given in [step.get("stop_lines") for step in order["steps"] if step["expect"]["kind"] == "sim"] + [
            {"population_add_max": cap}]:
        for key, value in (given or {}).items():
            if value is not None:
                written[key] = min(value, written.get(key, value))
    return written


def _stuck(streak: list[list[int]], frame: int, count: int, lines: dict[str, Any]) -> bool:
    """手册 05 §3.6：连续 bottlenecks_hours 游戏小时的读数都不少于 bottlenecks_min 处，且最后一次不比这段第一次少。

    streak 是跨批次落盘的 [[帧, 处数], ...]，只留不少于停手处数的连续读数，原地改。
    """
    while streak and streak[-1][0] > frame:  # 读过旧档
        streak.pop()
    # 一次回落、或中间隔了两段以上没读数（游戏自己跑过一阵），都不能算“连续”。
    if count < lines["bottlenecks_min"] or streak and frame - streak[-1][0] > 2 * GROWTH_SEGMENT_H * FRAMES_PER_HOUR:
        streak.clear()
    if count < lines["bottlenecks_min"]:
        return False
    streak.append([frame, count])
    since = frame - lines["bottlenecks_hours"] * FRAMES_PER_HOUR + SIM_SLACK_FRAMES  # 这段最晚的起点
    start = next((i for i in reversed(range(len(streak))) if streak[i][0] <= since), None)
    if start is None:
        return False
    del streak[:start]
    return count >= streak[0][1]


def _breaches(reading: dict[str, Any], base: dict[str, Any], lines: dict[str, Any], streak: list[list[int]], *,
              stop_on_faults: bool = True) -> list[str]:
    """触到的停手线。读不到的项按触线算，不当正常。"""
    cap = lines["population_add_max"]
    needed = ["bottlenecks", "deadlocks", "no_water", "sewage_backup", "no_power"]
    needed += ["population_with_move_in"] if cap is not None else []
    unread = [key for key in needed if type(reading.get(key)) is not int or reading[key] < 0]
    if cap is not None and type(base.get("population")) is not int:
        unread.append("开始时的 population")
    if unread:
        faults = _hard_stop_breaches(reading, lines) if stop_on_faults else []
        return [*faults, f"读不到 {'、'.join(unread)}，按未核实处理"]
    found = []
    if jam := lines.get(jam_tolerance.FIELD):  # 体检容许到几处，停手线就从超过几处起算；人工收紧过的不放宽
        limit = jam_tolerance.cap(jam, reading.get("population_with_move_in"))
        if limit is not None and lines["bottlenecks_min"] >= GROWTH_STOP_LINES["bottlenecks_min"]:
            lines = {**lines, "bottlenecks_min": max(lines["bottlenecks_min"], limit + 1)}
    if reason := _population_breach(reading, base, lines):
        found.append(reason)
    if _stuck(streak, reading["frame"], reading["bottlenecks"], lines):
        found.append(f"瓶颈 {reading['bottlenecks']} 处，已连续 {lines['bottlenecks_hours']} 游戏小时不少于 "
                     f"{lines['bottlenecks_min']} 处且没有减少")
    if stop_on_faults:
        found.extend(_hard_stop_breaches(reading, lines))
    return found


def _hard_stop_breaches(reading: dict[str, Any], lines: dict[str, Any]) -> list[str]:
    found = []
    for key, what in (("deadlocks", deadlock_recheck.LINE), ("no_water", "缺水建筑"), ("sewage_backup", "污水倒灌建筑"), ("no_power", "缺电建筑")):
        limit = lines[f"{key}_max"]
        if type(reading.get(key)) is int and reading[key] > limit:
            found.append(f"{what} {reading[key]}，停手线 {limit}" + (_deadlock_text(reading) if key == "deadlocks" else ""))
    return found


def _population_breach(reading: dict[str, Any], base: dict[str, Any], lines: dict[str, Any]) -> str | None:
    cap, now, before = lines["population_add_max"], reading.get("population_with_move_in"), base.get("population")
    if cap is None or type(now) is not int or type(before) is not int:
        return None
    added, own = now - before, base.get("own", 0)
    if added > 0 and added >= cap * lines["population_ratio"]:
        return f"全城含迁入中人口已增加 {added}，到了上限 {cap} 的 {lines['population_ratio']:.0%}；" + (
            f"其中 {own} 是续跑前本期已带来的（估算），其余含全城自然增长" if own else
            "这个数含全城自然增长，不都是本期带来的")
    return None


def _reading(bridge: _Bridge, order: dict[str, Any]) -> dict[str, Any]:
    return {**_city_readings(bridge), "frame": _game_state(bridge, order)["simulation"]["frameIndex"]}


def _recheck_gear(bridge: _Bridge, order: dict[str, Any], book: dict[str, Any], made: list[dict[str, Any]],
                  save: Callable[[], None], params: dict[str, Any] | None = None) -> deadlock_recheck.Gear:
    """死锁重读要用的读写通道；只发推进、暂停和关弹窗。"""
    return deadlock_recheck.Gear(
        state=lambda: _game_state(bridge, order)["simulation"], read=lambda: _reading(bridge, order),
        run=lambda **given: _sim(bridge, **given, **({} if "cancel" in given else params or {})),
        where=_deadlock_text, save=save, book=book, made=made, errors=(Halt, bridge_guard.BridgeGuardError, sim_hold.HoldError),
        frames_per_hour=FRAMES_PER_HOUR, slack=SIM_SLACK_FRAMES, clear=lambda sim, still: popups.clear(bridge, keep_paused=still, sim=sim))


def _bounded_observe_hours(frames: int, segment_h: float) -> float:
    """桥向下取整到帧，选择不越过目标的毫游戏小时数。"""
    hours = math.floor(min((frames + 1) / FRAMES_PER_HOUR, segment_h) * 1000) / 1000
    return (round(hours - 0.001, 3) if int(hours * FRAMES_PER_HOUR) > frames else hours)


def _advance(bridge: _Bridge, order: dict[str, Any], clock: dict[str, Any], segment_h: float, spent: Callable[[], bool],
             watch: Callable[[], list[str]], params: dict[str, Any] | None = None, *,
             list_recheck: bool = False, preserve_observe_pause: bool = False) -> tuple[bool, list[str]]:
    """把模拟推进到 clock 的目标帧，每段不超过 segment_h；每次暂停下来先读停手线。返回 (到时没有, 触到的停手线)。

    到时、额度用完或被游戏卡住都先暂停再退出；目标帧由调用方落盘，续办只补剩下的时间。
    游戏在跑而跑的不是本次发出的这一段（市长取消了暂停，或上次没停下来），先暂停读停手线，不能任它一路跑到目标帧。
    """
    segment_end = None  # 本次自己发出的那一段停在哪一帧
    while True:
        sim = _game_state(bridge, order)["simulation"]
        if list_recheck and popups.clear(bridge, keep_paused=False, sim=sim):  # 清单任务续用原停止帧
            continue
        left = clock["target_frame"] - sim["frameIndex"]
        if sim["frameIndex"] < clock["start_frame"]:
            raise Halt("SAVE_ROLLED_BACK", "游戏帧号比推进开始时还小，说明读回了旧档")
        if preserve_observe_pause and sim.get("forcedPause"):
            if sim["paused"] is True and (found := watch()):
                return False, found
            raise Halt("SIM_HELD", {"forced_pause": sim["forcedPause"], "message": "保持游戏界面和原停止帧"})
        if not list_recheck and popups.held(sim):
            # 关弹窗可能恢复原来那段推进，先判停手线，死锁照旧立即停。
            if found := watch():
                return left <= SIM_SLACK_FRAMES, found
            popups.clear(bridge, keep_paused=segment_end is None or left <= SIM_SLACK_FRAMES or spent(), sim=sim)
            continue
        if left <= SIM_SLACK_FRAMES or spent() or sim.get("forcedPause"):
            if not sim["paused"]:
                _sim(bridge, cancel=True)
            if left <= SIM_SLACK_FRAMES:
                return True, watch()
            if sim.get("forcedPause"):
                # 不发 cancel：那会清掉本段的停止帧，解除后游戏反而没有停下的时候。
                raise Halt("SIM_HELD", (
                    f"游戏被 {sim['forcedPause']} 卡住（弹窗或窗口失焦），推进还没有真正停下：解除后游戏会自行继续，"
                    f"跑完本段（最多 {segment_h:g} 游戏小时）就停，离走完还差 {left / FRAMES_PER_HOUR:.1f} 游戏小时。"
                    "不想让它跑就在解除后手动暂停；要走完剩余时间就再次运行，会按帧号接上。停下之前不要做别的施工"))
            raise Halt("LIMIT_REACHED", f"模拟已暂停，还差 {left / FRAMES_PER_HOUR:.1f} 游戏小时")
        if sim["paused"]:
            found = watch()
            if found:
                return False, found
            if preserve_observe_pause and spent():
                raise Halt("LIMIT_REACHED", {"observed": True, "message": "读数后已到本次时间上限，保持暂停"})
            if list_recheck:
                sim = _game_state(bridge, order)["simulation"]  # 死锁重读会多走几帧
                left = clock["target_frame"] - sim["frameIndex"]
                if left <= SIM_SLACK_FRAMES:
                    return True, []
            remaining = min(left / FRAMES_PER_HOUR, segment_h)
            if preserve_observe_pause:
                hours = _bounded_observe_hours(left, segment_h)
                if hours < 0.1:
                    raise Halt("OBSERVE_WINDOW_BELOW_MIN", {"remaining_frames": left, "message": "余量不足原生最短 0.1 游戏小时，保持暂停"})
            else:
                hours = round(max(0.1, remaining), 3)
            _sim(bridge, hours=hours, **(params or {}))  # 不给倍速时桥用 4 倍
            segment_end = sim["frameIndex"] + int(hours * FRAMES_PER_HOUR)
        elif segment_end is None or sim["frameIndex"] > segment_end + SIM_SLACK_FRAMES:
            _sim(bridge, cancel=True)
            segment_end = None
        time.sleep(SIM_POLL_S)


# ------------------------------------------------------------------ 成片路网

def _segment(step: dict[str, Any]) -> dict[str, Any]:
    """/build/road/connect 的参数换成 /build/network 的一段。"""
    p = step["params"]
    ends = [{"x": p[f"x{i}"], "z": p[f"z{i}"], **({"elev": p[f"e{i}"]} if f"e{i}" in p else {})} for i in (1, 2)]
    return {"id": step["op_id"], "prefab": p["prefab"], "start": ends[0], "end": ends[1],
            **({"controls": [{"x": p["cx"], "z": p["cz"]}]} if "cx" in p else {}), **({"snap": p["snap"]} if "snap" in p else {})}


def _pieces(body: Any, batch: list[dict[str, Any]]) -> dict[str, dict[str, Any]] | None:
    """回执里每一步自己的那段；和发出的不是一一对应时返回 None。"""
    try:
        found = [(piece["id"], piece) for piece in body["segments"]]
        return dict(found) if sorted(op for op, _ in found) == sorted(step["op_id"] for step in batch) else None
    except (TypeError, KeyError):
        return None


def _piece_ends(piece: dict[str, Any]) -> list[dict[str, Any]]:
    return [piece.get(end) or {} for end in ("start", "end")]


def _beyond(road: dict[str, Any], at: tuple[float, float], line: list[city_plan.Point], reach: float = 3 * city_plan.SNAP_M,
            ) -> tuple[float, float] | None:
    """这段路从 at 中间穿过去、只有一侧落在 line 上时，返回另一侧往外不超过 reach 的一点；否则 None。

    两段同名、共线、同高的路接起来，游戏会合成一段再另行切分，方案里的接点就没有路口了（特拉普 2026-12-24，江城中桥 BRM3、BRM4）。
    """
    points, d = city_plan._road_points(road), city_plan.SNAP_M
    size = city_plan.polyline_length(points)
    gap, f = city_plan._nearest(points, at)
    if gap > MID_TOLERANCE_M or not d <= f * size <= size - d:
        return None
    out = [side for side in (-1, 1) if city_plan._nearest(line, city_plan._along(points, f + side * d / size))[0] > MID_TOLERANCE_M]
    if len(out) != 1:
        return None
    room = f * size if out[0] < 0 else size - f * size  # 取远一点，小夹角岔开的路才分得清
    return city_plan._along(points, f + out[0] * min(max(reach, d), room) / size)


def _leads_to(road: dict[str, Any], at: tuple[float, float], line: list[city_plan.Point], target: list[city_plan.Point]) -> bool:
    """这段路从 line 穿过 at 以后，走的就是 target 那条。target 很短时取样不越过它的另一头。"""
    spot = _beyond(road, at, line, min(3 * city_plan.SNAP_M, city_plan.polyline_length(target)))
    return spot is not None and city_plan._nearest(target, spot)[0] <= MID_TOLERANCE_M


def _loose_end_near(at: tuple[float, float], nodes: Iterable[dict[str, Any]], roads: Iterable[dict[str, Any]]) -> bool:
    """接点旁边有同名道路的断头，说明真没接上：上方有同名高架穿过、旁边有共线的路并过来，都不算。管线和别的路的断头不管。"""
    ends = {road[end] for road in roads for end in ("startNode", "endNode")}
    return any(j.get("segmentsConnected") == 1 and (j.get("node") or {}).get("index") in ends
               and dist(_xz(j["position"]), at) <= city_plan.SNAP_M for j in nodes)


def _mates(step: dict[str, Any], i: int, batch: list[dict[str, Any]]) -> list[str]:
    """第 i 端该接的对象。轨道的工单没写 joins_to：同批里有从这里同层经过的就该接它，没有就是空的，必须接到现有的轨道或站口。

    接车站的那一端只认站口：几段轨道都停在同一个站口时，彼此接上了也不算。
    """
    if "joins_to" in step:
        return step["joins_to"][i]
    if str(i) in step.get("at_sites", {}):
        return []
    end, elev = _path(step)[2 * i], step["params"].get(f"e{i + 1}", 0)

    def level(mate: dict[str, Any], at: float) -> float:
        e1, e2 = (mate["params"].get(key, 0) for key in ("e1", "e2"))
        return e1 + (e2 - e1) * at
    return [mate["op_id"] for mate in batch if mate is not step
            for gap, at in [city_plan._nearest(city_plan._polyline(_path(mate)), end)]
            if gap < city_plan.SNAP_M and abs(level(mate, at) - elev) < city_plan.LEVEL_GAP_M]


def _joined(end: dict[str, Any], targets: list[str], batch: set[str]) -> bool:
    """端点是否接到了该接的对象。同批的路互相接上时 joined 也为真，却可能整组都没接到现有路，所以还要看接的是谁。"""
    snapped = end.get("snappedTo") or {}
    if not end.get("joined"):
        return False
    return snapped.get("kind") in ("junction", "segment (split)") or (
        snapped.get("kind") == "batch" and batch.issuperset(targets) and not set(targets).isdisjoint(snapped.get("ids") or []))


# ------------------------------------------------------------------ 读写桥

class _Bridge:
    def __init__(self, role: str, token: str | None, transport: Callable[..., Any] | None) -> None:
        self.role, self.token, self.transport = role, token, transport
        self.popups: list[dict[str, Any]] = []  # 本次关掉的弹窗，并进回执

    def call(self, method: str, path: str, params: dict[str, Any], *, body: Any = None,
             timeout: float = TIMEOUT_S) -> tuple[int, Any]:
        query = urlencode({k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()})
        reply = bridge_guard.guarded_request(
            method, f"{path}?{query}" if query else path, role=self.role, lock_token=self.token, body=body, timeout=timeout,
            transport=self.transport, return_http_error=True)
        body = reply.get("body")
        try:
            body = json.loads(body)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], body

    def read(self, path: str, **params: Any) -> dict[str, Any]:
        try:
            status, body = self.call("GET", path, params)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
        if status != 200 or not isinstance(body, dict):
            raise Halt("BRIDGE_READ_FAILED", {"path": path, "status": status, "body": body})
        return body


# ------------------------------------------------------------------ 按坐标回读

def _xz(place: dict[str, Any]) -> tuple[float, float]:
    return float(place["x"]), float(place["z"])


def _path(step: dict[str, Any], ends: Any = None) -> city_plan.Path3:
    """路段的平面线形；给了 ends 就用桥吸附后的两端。"""
    p = step["params"]
    a, b = ends or ((p["x1"], p["z1"]), (p["x2"], p["z2"]))
    return tuple(a), (p["cx"], p["cz"]) if "cx" in p else None, tuple(b)


def _meet(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """两段路在平面上相接或相交；跨线桥也算，宁可留到同一批。"""
    one, two = (city_plan._polyline(_path(step)) for step in (a, b))
    if any(city_plan._nearest(line, end)[0] < city_plan.SNAP_M for line, other in ((one, two), (two, one)) for end in (other[0], other[-1])):
        return True
    return any(city_plan._cross(p, q, r, s) for p, q in zip(one, one[1:]) for r, s in zip(two, two[1:]))


def _goes_on(a: dict[str, Any], b: dict[str, Any]) -> city_plan.Point | None:
    """同名、首尾相接、方向一致（偏差约 8 度以内）的两段，返回接点。"""
    if a["params"]["prefab"] != b["params"]["prefab"]:
        return None
    one, two = (city_plan._polyline(_path(step)) for step in (a, b))
    for line in (one, one[::-1]):
        for other in (two, two[::-1]):
            (p, p1), (q, q1) = line[:2], other[:2]  # 都从接点往外看，方向相反才是接着往前走
            u, v = (p1[0] - p[0], p1[1] - p[1]), (q1[0] - q[0], q1[1] - q[1])
            if dist(p, q) < city_plan.SNAP_M and u[0] * v[0] + u[1] * v[1] < -0.99 * math.hypot(*u) * math.hypot(*v):
                return p
    return None


def _middle(line: list[city_plan.Point]) -> city_plan.Point:
    return next(p for p, fraction in city_plan._samples(line, max(city_plan.polyline_length(line) / 8, 1.0))
                if fraction >= 0.5 - 1e-9)


def _tolerance(expect: dict[str, Any]) -> float:
    return max(expect.get("tolerance_m") or 0, BUILDING_TOLERANCE_M)


class _Lines:
    """一组折线，查某点离它们多远（超过吸附距离算无穷远），以及是否盖住整条线。"""

    def __init__(self, lines: Iterable[list[city_plan.Point]] = ()) -> None:
        self.lines: list[list[city_plan.Point]] = []
        self.index = city_plan._Nearby()
        for line in lines:
            self.add(line)

    def add(self, line: list[city_plan.Point]) -> None:
        self.index.add(len(self.lines), line)
        self.lines.append(line)

    def gap(self, p: city_plan.Point) -> float:
        return min((city_plan._nearest(self.lines[i], p)[0] for i, _ in self.index.at(p)), default=math.inf)

    def runs_along(self, line: list[city_plan.Point]) -> bool:
        """某条路的中点是否落在这些线上，而且走向一致。"""
        u, p = city_plan._heading(line, 0.5), city_plan._along(line, 0.5)
        return any(gap <= MID_TOLERANCE_M and abs(u[0] * v[0] + u[1] * v[1]) >= city_plan.PARALLEL_COS for i, gap, at in self.index.close(p)
                   for v in [city_plan._heading(self.lines[i], at)])

    def cover(self, path: city_plan.Path3, ends: float, middle: float) -> bool:
        """这些线合起来是否沿整条路都在容差内；容差从两端的 ends 线性收到中点的 middle。"""
        # 至少分四段取点：只看两端的话，左右相邻的路就能冒充中间没建的一段。
        return all(self.gap(p) <= middle + (ends - middle) * abs(2 * fraction - 1)
                   for p, fraction in city_plan._samples(city_plan._polyline(path), min(16.0, city_plan._length(path) / 4)))


def _road_lines(roads: Iterable[dict[str, Any]]) -> _Lines:
    return _Lines(map(city_plan._road_points, roads))


def _polyline_of(step: dict[str, Any]) -> list[city_plan.Point]:
    return city_plan._polyline(_path(step, step["result"].get("ends")))


def _road_curve(road: dict[str, Any]) -> city_plan.Path3:
    """现场路段的贝塞尔曲线，方向是它自己的起点到终点。"""
    a, d, c = _xz(road["start"]), _xz(road["end"]), road.get("controls")
    return a, ((c[0], c[2]), (c[3], c[5])) if isinstance(c, list) and len(c) == 6 else None, d


def _closest_t(path: city_plan.Path3, p: city_plan.Point) -> float:
    """曲线上离 p 最近处的贝塞尔参数（不是弧长比例），桥按参数放占位建筑。"""
    low, high = 0.0, 1.0
    for _ in range(3):
        step = (high - low) / 100
        best = min((low + step * i for i in range(101)), key=lambda t: dist(city_plan._bezier(path, t), p))
        low, high = max(0.0, best - step), min(1.0, best + step)
    return best


def _by_bearing(items: list[tuple[float, Any]], bearing: float) -> Any:
    """[(方位角, 条目)] 里离 bearing 最近、又在进口匹配容差内的条目；没有返回 None。"""
    gap, _, found = min(((city_plan._off(b, bearing), n, item) for n, (b, item) in enumerate(items)), default=(math.inf, 0, None))
    return found if gap <= city_plan.APPROACH_DEG else None


def _approach_done(entry: dict[str, Any] | None, spec: dict[str, Any]) -> bool:
    """路口回读里这个进口的禁转和斑马线是不是方案要的。"""
    if entry is None:
        return False
    if spec.get("ban") is not None and set(entry.get("ban") or []) != set(spec["ban"]):
        return False
    want, setting = spec.get("crosswalk"), entry.get("crosswalkSetting")
    # 游戏会丢掉与缺省相同的设置，这时看实际有没有斑马线。
    return not want or setting == want or setting == "default" and entry.get("crosswalk") is (want == "add")


def _approach_entry(node: dict[str, Any], bearing: float) -> dict[str, Any] | None:
    return _by_bearing([(a["bearing"], a) for a in node["approaches"]], bearing)


def _same_corners(nodes: list[tuple[float, float]], polygon: list[Any]) -> bool:
    return len(nodes) == len(polygon) and all(any(dist(tuple(c), n) <= CORNER_TOLERANCE_M for n in nodes) for c in polygon)


def _stops_of(line: dict[str, Any]) -> list[list[float]]:
    return [list(_xz(stop["position"])) for stop in line.get("stopList") or [] if stop.get("isStop", True)]


def _same_stops(ours: list[Any], theirs: list[Any]) -> bool:
    return len(ours) == len(theirs) and all(any(dist(tuple(a), tuple(b)) <= STOP_TOLERANCE_M for b in theirs) for a in ours)


def _is_line(line: dict[str, Any], kind: str, name: str, cargo: bool | None) -> bool:
    """客运和货运火车类型同名，靠 isCargo 分；cargo 为 None 不分。"""
    return (line.get("name") == name and line.get("type", kind) == kind
            and (cargo is None or bool(line.get("isCargo")) == cargo))


def _inside(x: float, z: float, rect: Any, margin: float = 0.0) -> bool:
    x0, z0, x1, z1 = rect
    return x0 + margin <= x <= x1 - margin and z0 + margin <= z <= z1 - margin


def _meets(current: Any, expect: dict[str, Any]) -> bool:
    """现值是不是已经等于设置目标。收费是单精度浮点，留一点相对误差。"""
    if expect["setting"] == "policy":
        return current["active"] == expect["value"] and (
            "adjustment" not in expect or abs(current["adjustment"] - expect["adjustment"]) < 0.01)
    return math.isclose(current, expect["value"], rel_tol=1e-6, abs_tol=1e-6)


def _covers(later: dict[str, Any], step: dict[str, Any]) -> bool:
    """更晚分期做过的 later，是不是接管了 step 的对象或旋钮。"""
    a, b = step["expect"], later["expect"]
    if (taken := plan_buildings.covers(later, step)) is not None:
        return taken
    if b["kind"] == "setting" and a["kind"] == "setting":
        knob = b["setting"], b["key"].casefold()
        # 资源税按工业税的差额存，后来改工业税会把它平移。
        return knob == (a["setting"], a["key"].casefold()) or a["setting"] == "resource_tax" and knob == ("tax", "industrial")
    if b["kind"] == "line_removed":
        return a["kind"] in ("transit_line", "line_setting") and (a["type"], a["name"]) == (b["type"], b["name"])
    if a["kind"] == "district_renamed":
        return b["kind"] == "district_removed" and b["name"] == a["name"] or b["kind"] == "district_renamed" and b["existing"] == a["name"]
    if a["kind"] == "district_shape":
        return (b["kind"] == "district_removed" and b["name"] in a["names"]
                or b["kind"] == "district_shape" and bool(set(a["names"]) & set(b["names"])))
    if a["kind"] in ("district", "district_policy") and b["kind"] in ("district_removed", "district_shape"):
        old = later["result"].get("removed" if b["kind"] == "district_removed" else "before") or {}
        return _same_corners([tuple(p) for p in old.get("nodes") or []], a["polygon"])
    return False


def _same_shape(area: dict[str, Any], expect: dict[str, Any]) -> bool:
    """开采区是不是方案画的那个多边形。桥给角点就比角点；现用桥只给面积和中心。"""
    polygon = [tuple(p) for p in expect["polygon"]]
    if area.get("nodes"):
        nodes = [_xz(n) for n in area["nodes"]]
        return len(nodes) == len(polygon) and all(any(dist(corner, n) <= CORNER_TOLERANCE_M for n in nodes) for corner in polygon)
    wanted = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1]))) / 2
    x0, z0, x1, z1 = expect["rect"]
    x, z = _xz(area["center"])
    return abs(area["surfaceArea"] - wanted) <= max(0.02 * wanted, 100.0) and x0 <= x <= x1 and z0 <= z <= z1


class _Site:
    """现场核对。每种 find 返回 built、deviated、missing；认不出返回 None。"""

    _building_upgrade = plan_buildings.find_upgrade
    _building_upgrade_removed = plan_buildings.find_removed
    _building_option = plan_buildings.find_option
    _building_districts = plan_buildings.find_districts
    _building_historical = plan_buildings.find_historical

    def __init__(self, bridge: _Bridge, order: dict[str, Any]) -> None:
        self.bridge, self.order = bridge, order
        self.taken_over: list[dict[str, Any]] | None = None  # 更晚分期做过的删改和设置步骤，用到时才读
        self.buildings = [s for s in [*order["neighbours"], *order["steps"]] if s["expect"]["kind"] == "building"]
        self.facility_states: dict[str, dict[str, Any]] = {}
        self.water_damage_alerts: tuple[tuple[Any, ...], list[dict[str, Any]]] | None = None
        self.steps = [s for s in order["steps"] if s["expect"]["kind"] == "net"]
        self.loose: dict[str, list[list[float]]] = {}  # 已建成的路段里，应当接上却没有接上的端点
        self.seen: dict[int, dict[str, Any]] = {}  # 回读时见过的道路，verify 用来找多出来的路和孤立的路
        self.nodes: dict[int, dict[str, Any]] = {}  # 回读时见过的路口
        self.blind: list[str] = []  # 周边路段超过桥单次返回上限、接合没法核对的步骤
        self.torn: list[list[city_plan.Point]] | None = None  # 更晚分期改建、拆掉的现状线形，用到时才读
        self.capabilities: set[str] | None = None  # /ping 的能力名，用到时才读
        self.upgrade_readback: bool | None = None  # 能不能读回路段升级
        self.dezoned: list[list[float]] | None = None  # 更晚分期退过区的框，用到时才读
        self.cells: dict[str, Any] = {"zones": [], "cells": []}  # 最近一次读到的分区格
        self.grid: dict[str, Any] | None = None  # 按清单放地时整批只读一次的分区格，有它就不逐框现读
        self.verify_grid: Grid | None = None  # 仅 verify 这次调用内共享，施工回读仍走现场

    def find(self, step: dict[str, Any]) -> str | None:
        if later := self.covering(step):
            # 同一旋钮在更晚分期又设过：只按最后应生效的值核对。对象已删或改掉的，不再算这一步偏离。
            a, b = step["expect"], later["expect"]
            if a["kind"] == b["kind"] == "setting" and (a["setting"], a["key"].casefold()) == (b["setting"], b["key"].casefold()):
                return self._setting(later, b)
            return "built"
        if step["expect"]["kind"] in plan_rework.KINDS:
            return rework_run.find(self, step)
        found = getattr(self, f"_{step['expect']['kind']}")(step, step["expect"])
        if found == "missing" and step["expect"]["kind"] == "building" and rework_run.taken_away(self, step):
            return "built"  # 更晚分期拆掉或搬走了
        return found

    def covering(self, step: dict[str, Any]) -> dict[str, Any] | None:
        """最后一个接管了本步的更晚分期步骤；只认做成过或发出过的。加建件和设施开关的主体已经拆掉或搬走的，由那一步拆除接管。"""
        if step["expect"]["kind"] not in ("transit_line", "district", "district_policy", "district_renamed", "district_shape",
                                          "line_setting", "setting", *plan_buildings.UPGRADE_KINDS, *plan_buildings.SETTING_KINDS):
            return None
        return next((s for s in reversed(self.later()) if _covers(s, step)), None) or plan_buildings.host_gone(self, step)

    def later(self) -> list[dict[str, Any]]:
        """更晚分期里能接管本期的步骤。道路升级不整步接管，在 upgrade_groups 里按件扣。"""
        if self.taken_over is None:
            self.taken_over = []  # 下面读回旧档时的现场核对会再进来
            try:
                self.taken_over = self.later_changes((*CHANGE_KINDS, "upgrade", "building_upgrade", "removal"))
            except Halt:
                self.taken_over = None  # 没读成，下次照样停，不能当作没有接管
                raise
        return self.taken_over

    def later_changes(self, kinds: tuple[str, ...] = CHANGE_KINDS) -> list[dict[str, Any]]:
        """更晚分期里仍算数的删改和设置步骤（或给定种类的步骤），按分期排。

        别的存档或演练的工单、现行方案已经不含的步骤、发出帧晚于现在（读回了旧档）的，都不算。
        经台账回过档的城市，回档前发出的步骤要现场还看得到效果才算（游戏停着时帧号分不出先后）。
        """
        later = []
        folder = Path(self.order["plan"]).parent.parent / "work-orders"
        for file in folder.glob(f"{self.order['proposal_id']}-p*.json"):
            no = file.stem.removeprefix(f"{self.order['proposal_id']}-p")
            if not no.isdecimal() or int(no) <= self.order["phase"]:
                continue
            try:
                other = load_json(str(file))
                steps = [s for s in other["steps"] if s["expect"]["kind"] in kinds
                         and (s["state"] == "ok" or s.get("was_sent"))]
                ours = (other["save_id"], other["synthetic"]) == (self.order["save_id"], self.order["synthetic"])
            except (OSError, ValueError, KeyError) as exc:
                raise Halt("WORK_ORDER_STALE", f"读不出更晚分期的工单 {file.name}：{exc}") from exc
            if steps and ours:
                later.append((int(no), steps))
        if not later:
            return []
        plan = city_plan.load_plan(self.order["plan"])
        phases = {p["no"] for p in plan["phases"]}
        frame, floor = self.clock_floor()

        def stands(s: dict[str, Any]) -> bool:
            if s["result"].get("sent_frame", 0) > frame:
                return False
            if not floor or s["result"].get("sent_revision", 0) >= floor:
                return True
            return (rework_run.find(self, s) if s["expect"]["kind"] in plan_rework.KINDS else
                    getattr(self, f"_{s['expect']['kind']}")(s, s["expect"])) == "built"

        out = []
        for no, steps in sorted(later, key=lambda item: item[0]):
            planned = {s["op_id"]: s["expect"] for s in _plan_steps(plan, no)} if no in phases else {}
            out += [s for s in steps if planned.get(s["op_id"]) == s["expect"] and stands(s)]
        return out

    def clock_floor(self) -> tuple[int, int]:
        """(现在的帧号, 台账记的回档 revision 下限)：认回执之前用它看有没有读回过旧档。"""
        frame = self.bridge.read("/state")["simulation"]["frameIndex"]
        try:
            ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH))
        except work_order_lock.LockError as exc:
            raise Halt("BASELINE_NOT_REGISTERED", str(exc)) from exc
        city = work_order_lock.city_key(self.order["save_id"], self.order["synthetic"])
        return frame, ((ledger or {}).get("cities", {}).get(city) or {}).get("revision_floor", 0)

    def reworked(self) -> list[list[city_plan.Point]]:
        """更晚分期已经改建或拆掉的现状线形：更早分期在这些地方对不上是应当的。"""
        if self.torn is None:
            self.torn = [city_plan._polyline(city_plan.points_path(s["expect"]["path"]))
                         for s in self.later_changes(city_plan.ROADWORK_KINDS)]
        return self.torn

    def capable(self, name: str) -> bool:
        if self.capabilities is None:
            self.capabilities = set(self.bridge.read("/ping").get("capabilities") or [])
        return name in self.capabilities

    def cover_roads(self, expect: dict[str, Any]) -> list[dict[str, Any]]:
        """这条现状线周边能改的路段。查询不完整就按预制件名分开查。"""
        line = city_plan._polyline(city_plan.points_path(expect["path"]))
        names = expect.get("prefabs") or [p for p in (expect["from_prefab"], expect.get("prefab")) if p]
        graph = self.graph(line)
        roads = graph["roads"]
        if not graph["complete"]:
            found: dict[int, dict[str, Any]] = {}
            for name in names:
                part = self.graph(line, query=name)
                if not part["complete"]:
                    raise Halt("READBACK_INCOMPLETE", f"现状线 {expect['path'][0]}→{expect['path'][-1]} 周边路段超过桥单次返回上限")
                found.update({r["road"]["index"]: r for r in part["roads"]})
            roads = list(found.values())
        if expect.get("net", "road") != "road":
            wanted = {name.casefold() for name in names}
            return [r for r in roads if str(r.get("prefab")).casefold() in wanted and not r.get("partOfBuilding")]
        return [r for r in roads if r.get("flowPercent") is not None and not r.get("partOfBuilding")]

    def _roadwork_replace(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return city_plan.roadwork_state(expect, self.cover_roads(expect))[0]

    def _roadwork_demolish(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        state = self._roadwork_replace(step, expect)
        return rework_run.net_state(self, step, state) if expect.get("net") in plan_rework.NET_KINDS else state

    def road_upgrades(self, road: dict[str, Any]) -> dict[str, Any] | None:
        """这段路的升级读回；桥或守卫读不了返回 None，只能认回执。"""
        if self.upgrade_readback is None:
            self.upgrade_readback = self.capable("roadUpgradeEdit")
        if not self.upgrade_readback:
            return None
        try:
            body = self.bridge.read("/city/road-upgrades", **road["road"])
        except bridge_guard.BridgePathError:  # 守卫的只读清单里还没有这条路由
            self.upgrade_readback = False
            return None
        return body

    def upgrade_groups(self, step: dict[str, Any], road: dict[str, Any], sign: int) -> list[tuple[list[str], str, str | None]]:
        """这段路上本步要管的分组 (件名, 左右, 回执记号)。后面分期没扣掉什么时就是方案原样，记号为 None。"""
        expect = step["expect"]
        cut = plan_buildings.road_groups(expect, road, sign, [s for s in self.later() if s["expect"]["kind"] == "upgrade"])
        if cut is None:
            return [(expect["upgrades"], _side_on(expect["side"], sign), None)]
        return [(names, side, f"{','.join(names)}|{side}") for names, side in cut]

    def owed(self, step: dict[str, Any], road: dict[str, Any], sign: int) -> list[tuple[list[str], str, str | None]]:
        """还没做到的分组。"""
        groups = self.upgrade_groups(step, road, sign)
        if not groups:
            return []
        have = self.road_upgrades(road)
        if have is None:
            result = step["result"]
            if result.get("done"):  # 发出以后读回过旧档的回执作废
                frame, floor = self.clock_floor()
                if result.get("sent_frame", 0) > frame or floor and result.get("sent_revision", 0) < floor:
                    del result["done"]
            key, done = f"{road['road']['index']}:{road['road']['version']}", result.get("done", [])
            return [] if key in done else [g for g in groups if f"{key}|{g[2]}" not in done]
        return [g for g in groups if not self.upgraded(step["expect"], have, g[0], g[1])]

    def upgraded(self, expect: dict[str, Any], have: dict[str, Any], upgrades: list[str], side: str) -> bool:
        """读回里这些件在这一侧是不是已经是要的样子。"""
        remove = expect.get("remove")
        if _ineffective(have, upgrades) and not remove:  # 标志写进去了也不算建成
            return False
        if "tram" in upgrades and not remove and (have.get("lanes") or {}).get("hasTram") is False:  # 标志在、轨没长出来
            return False
        have = have.get("upgrades") or {}
        sides = ("left", "right") if side == "both" else (side,)
        if remove:
            return not any(name in (have.get(s) or []) for name in upgrades
                           for s in (("general",) if name in city_plan.UPGRADE_GENERAL else sides))
        return all(name in (have.get("general") or []) if name in city_plan.UPGRADE_GENERAL
                   else all(name in (have.get(s) or []) for s in sides) for name in upgrades)

    def upgrade_targets(self, step: dict[str, Any]) -> tuple[str, list[tuple[dict[str, Any], int]]]:
        """(状态, 还没升级的路段和它相对方案线的走向)。"""
        expect = step["expect"]
        line = city_plan._polyline(city_plan.points_path(expect["path"]))
        names = {name.casefold() for name in expect["prefabs"]}
        # 方案新路的端点可能被吸到节点上，两端按吸附距离认，中段仍按 3 m。
        ends = plan_buildings.line_ends(expect, line)
        found = [(r, sign) for r in self.cover_roads(expect) if str(r.get("prefab")).casefold() in names
                 and (sign := city_plan.road_along(line, city_plan._road_points(r),
                                                   city_plan.level_with(expect.get("y"), r), ends))]
        if not found:
            return "missing", []
        if not city_plan.covers_line(line, [city_plan._road_points(r) for r, _ in found], ends):
            return "deviated", []
        todo, begun = [], False  # begun：某段分两组发的已经做了一组
        for r, sign in found:
            if left := self.owed(step, r, sign):
                todo.append((r, sign))
                begun = begun or len(left) < len(self.upgrade_groups(step, r, sign))
        return "built" if not todo else "partial" if begun or len(todo) < len(found) else "missing", todo

    def _upgrade(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        state = self.upgrade_targets(step)[0]
        line = city_plan._polyline(city_plan.points_path(expect["path"]))
        if state != "built" and any(city_plan.runs_into(line, torn) for torn in self.reworked()):
            return "built"  # 更晚分期已经改建或拆掉，这段升级不再核对
        if state == "built" and not self.upgrade_readback:
            step["result"]["verified"] = "receipt_only"
        return state

    def built_here(self, step: dict[str, Any]) -> bool:
        """这条线是不是本工单的建线步实际发过请求建的。"""
        return any(s["source"] == step["source"] and s["expect"]["kind"] == "transit_line" and "sent_frame" in s["result"]
                   for s in self.order["steps"])

    def own_line(self, step: dict[str, Any], line: dict[str, Any]) -> bool:
        """认成已建的同名线，站点须和方案一致才许改它的设置。"""
        if step["expect"].get("existing"):  # transit[].existing：市长批的就是这条现有线，按名字认且只有一条
            return True
        return self.built_here(step) or any(
            s["source"] == step["source"] and s["expect"]["kind"] == "transit_line"
            and _same_stops(s["expect"]["stops"], _stops_of(line)) for s in self.order["steps"])

    def renamed_here(self, source: str) -> bool:
        """本工单发过这个区的改名请求，现场叫新名字的才认作它。"""
        return any(s["source"] == source and s["expect"]["kind"] == "district_renamed" and "sent_frame" in s["result"]
                   for s in self.order["steps"])

    def shape_names(self, step: dict[str, Any]) -> list[str]:
        names = step["expect"]["names"]
        return names if self.renamed_here(step["source"]) else names[:1]

    def absent(self, step: dict[str, Any]) -> bool:
        """现场确认没有这一步的东西。读不出不算。"""
        try:
            return self.find(step) == "missing"
        except Halt:
            return False

    def graph(self, points: list[tuple[float, float]], **query: Any) -> dict[str, Any]:
        x0, z0, x1, z1 = city_plan._bbox(points)
        center = (x0 + x1) / 2, (z0 + z1) / 2
        radius = max(dist(center, p) for p in points) + EDGE_HALF_M
        graph = self.bridge.read("/city/road-graph", x=round(center[0], 3), z=round(center[1], 3), radius=math.ceil(radius),
                                 limit=3000, curves=True, **{"nets": "all", **query})
        roads, curves = graph["roads"], graph.get("curves")
        if isinstance(curves, list) and len(curves) == len(roads):
            for road, controls in zip(roads, curves):
                road["controls"] = controls
        graph["complete"] = graph["roadsMatched"] <= len(roads)
        return graph

    def note(self, graph: dict[str, Any]) -> None:
        """记下回读见到的道路和路口。"""
        self.seen.update({r["road"]["index"]: r for r in graph["roads"] if r.get("flowPercent") is not None})
        self.nodes.update({j["node"]["index"]: j for j in graph["junctions"] if "node" in j})

    def _net(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        path, snap = _path(step, step["result"].get("ends")), step["params"].get("snap", city_plan.SNAP_M)
        line = city_plan._polyline(path)
        graph = self.graph(line)
        if graph["complete"]:
            if step["work"] == "road":
                self.note(graph)
        else:
            if step["work"] == "road":
                parts = [self.graph([p]) for p, _ in city_plan._samples(line, EDGE_HALF_M)]
                for part in parts:
                    self.note(part)
                if not all(part["complete"] for part in parts):
                    self.blind.append(step["op_id"])
            found = [self.graph(line, query=name) for name in (expect["prefab"], *expect.get("alt", []))]
            if not all(part["complete"] for part in found):
                raise Halt("READBACK_INCOMPLETE", f"{step['op_id']} 周边路段超过桥单次返回上限，无法核对")
            graph = {"roads": list({r["road"]["index"]: r for part in found for r in part["roads"]}.values()),
                     "junctions": [j for part in found for j in part["junctions"]]}
        names = {name.casefold() for name in (expect["prefab"], *expect.get("alt", []))}
        same = [r for r in graph["roads"] if str(r.get("prefab")).casefold() in names
                and not city_plan.turned_back(line, city_plan._road_points(r), str(r.get("prefab")), expect["prefab"])]
        quarter = dist(path[0], path[2]) / 4
        laid, planned = _road_lines(same), _path(step)
        # 回执的端点可能是路口中心，实路从路口边起、和方案一致（特拉普第 56 期，差 7.9 m）；沿方案线形建成的也算。
        # 端点一并改回方案的，后面认路段归属、核对接合都用它；回执原文仍在 response 里。
        if not laid.cover(path, snap, min(MID_TOLERANCE_M, quarter)) and laid.cover(planned, snap, min(MID_TOLERANCE_M, quarter)):
            path, line = planned, city_plan._polyline(planned)
            step["result"]["ends"] = [list(planned[0]), list(planned[2])]
        if laid.cover(path, snap, min(MID_TOLERANCE_M, quarter)):
            # 轨道只认轨道自己的节点：正上方的路口、水管接头也有两条以上，不能当成接上了。
            mine = {r[end] for r in same for end in ("startNode", "endNode")} if step["work"] == "track" else None
            if toward := expect.get("toward"):  # 不对称进口段：画反了多出的车道在出口侧
                here = _Lines([line])
                if any(here.runs_along(city_plan._road_points(r))
                       and dist(_xz(r["start"]), tuple(toward)) < dist(_xz(r["end"]), tuple(toward)) for r in same):
                    return "deviated"
            joined = [_xz(j["position"]) for j in graph["junctions"] if j.get("segmentsConnected", 2) >= 2
                      and (mine is None or "node" not in j or j["node"]["index"] in mine)]
            self.loose[step["op_id"]] = [list(end) for i, end in enumerate((path[0], path[2])) if i in step.get("joins", [])
                                         and not any(dist(end, node) <= snap for node in joined)
                                         and not self.carries_on(step, i, line, tuple(end), same, graph["junctions"])]
            return "built"
        if torn := [other for other in self.reworked() if city_plan.runs_into(line, other)]:
            if _Lines([*map(city_plan._road_points, same), *torn]).cover(path, snap, min(MID_TOLERANCE_M, quarter)):
                return "built"
        # 吸附距离以内还有一条走向相同的路，说明建偏了或预制件不对。桥只给道路报流量，管线不能和道路混比。
        rivals = [r for r in graph["roads"] if r.get("flowPercent") is not None] if step["work"] == "road" else same
        loose = min(city_plan.SNAP_M, quarter)
        return "deviated" if _road_lines(rivals).cover(path, loose, loose) else "missing"

    def carries_on(self, step: dict[str, Any], i: int, line: list[city_plan.Point], end: tuple[float, float],
                   same: list[dict[str, Any]], junctions: list[dict[str, Any]]) -> bool:
        """端点上没有路口，但有一整段路从这里穿过去：一侧是本段，另一侧是它该接的那条，也算接上。"""
        if _loose_end_near(end, junctions, same):
            return False
        targets = set((step.get("joins_to") or [[], []])[i])
        others = [_polyline_of(s) for s in self.steps if s["op_id"] in targets and s is not step]
        # 轨道、管线没有 joins_to；道路要接的是以前修的或原有的路时，工单里没有它的线形。都只看路确实往外延伸。
        known = bool(targets) and len(others) == len(targets)
        return any(_beyond(road, end, line) for road in same) if not known else any(_leads_to(road, end, line, o) for road in same for o in others)

    def _owns(self, step: dict[str, Any], spot: tuple[float, float]) -> bool:
        """同名设施挨得近时，这座建筑归离它最近的那一步，一座不能顶两座。还没发出过的步骤不参与认领。"""
        def claim(s: dict[str, Any]) -> tuple[float, str]:
            return dist(spot, tuple(s["result"].get("placed_at") or s["expect"]["at"])), s["op_id"]
        return all(claim(step) <= claim(s) for s in self.buildings if s is not step and _was_sent(s)
                   and s["expect"]["prefab"].casefold() == step["expect"]["prefab"].casefold())

    def buildings_at(self, at: Any, prefab: str, radius: float) -> list[dict[str, Any]]:
        found = self.bridge.read("/city/buildings/near", x=at[0], z=at[1], limit=300, query=prefab,
                                 radius=math.ceil(radius))["buildings"]
        return [b for b in found if str(b.get("prefab")).casefold() == prefab.casefold()]

    def spots(self, expect: dict[str, Any]) -> list[tuple[float, float]]:
        """预期位置附近的同名建筑。"""
        found = self.buildings_at(expect["at"], expect["prefab"], max(_tolerance(expect), BUILDING_NEAR_M))
        return [_xz(b["position"]) for b in found]

    def around(self, line: list[city_plan.Point]) -> dict[str, Any]:
        """一段路两端外扩一圈的路网。"""
        x0, z0, x1, z1 = city_plan._bbox(line)
        m = RECONNECT_MARGIN_M
        return self.graph([*line, (x0 - m, z0 - m), (x1 + m, z1 + m)])

    def _building(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        others = step["result"].get("others")
        at = tuple(expect["at"])
        nearby = self.buildings_at(at, expect["prefab"], max(_tolerance(expect), BUILDING_NEAR_M))
        locations = ((_xz(b["position"]), b) for b in nearby)
        mine = [(spot, b) for spot, b in locations if (
            self._owns(step, spot) if others is None else all(dist(spot, tuple(o)) > 1.0 for o in others))]
        spot, building = min(mine, key=lambda pair: (dist(pair[0], at), pair[0]), default=(None, None))
        gap = math.inf if spot is None else dist(spot, at)
        self.facility_states.pop(step["op_id"], None)
        if gap <= _tolerance(expect):
            evidence = self.facility_states[step["op_id"]] = self._facility_state(building)
            if evidence["state"] == "unknown":
                return None
            if evidence["state"] != "standing":
                return "deviated"
            step["result"]["placed_at"] = list(spot)
            return "built"
        return "deviated" if gap < BUILDING_NEAR_M else "missing"

    def _facility_state(self, building: dict[str, Any]) -> dict[str, Any]:
        """位置识别和运行状态分开，告警只有对上实体版本才能用于本设施。"""
        entity = building.get("entity")
        evidence = {"entity": entity, "prefab": building["prefab"], "position": building["position"]}
        unknown = {**evidence, "state": "unknown", "message": "原位有同款设施，但原生实体状态待核"}
        if not isinstance(entity, dict) or not all(type(entity.get(k)) is int and entity[k] > 0 for k in ("index", "version")):
            return unknown
        ref = {k: entity[k] for k in ("index", "version")}
        try:
            before = self.bridge.read("/state")
            info = self.bridge.read("/entity/inspect", **ref)
        except Halt as halt:
            return {**unknown, "read_error": halt.reason}
        flags = info.get("flags")
        if (info.get("entity") != ref or str(info.get("prefab")).casefold() != building["prefab"].casefold()
                or not isinstance(flags, list) or "building" not in flags or any(not isinstance(f, str) for f in flags)):
            return unknown
        try:
            if not dist(_xz(info["position"]), _xz(building["position"])) <= 0.01:
                return unknown
        except (KeyError, TypeError, ValueError):
            return unknown
        evidence.update(source="/entity/inspect", flags=flags)
        sim = before.get("simulation") or {}
        scene = _paused_scene(before)
        rows = []
        standing = {**evidence, "state": "standing", "damage": "unverified"}
        inspect_damage = sim.get("paused") is True and not {"destroyed", "condemned", "abandoned"}.intersection(flags)
        try:
            if inspect_damage:
                rows = self._water_damage_alerts(scene)
        except Halt as halt:
            standing["damage_read_error"] = halt.reason
            inspect_damage = False
        try:
            after = self.bridge.read("/state")
        except Halt as halt:
            return {**unknown, "read_error": halt.reason}
        if self._facility_scene_changed(before, after):
            return {**unknown, "message": "核对设施时载入、暂停帧或编辑计数变化，须重新核对"}
        if "destroyed" in flags:
            return {**evidence, "state": "destroyed", "message": "原位设施已毁、不可用；恢复或另址须另按授权处理"}
        if {"condemned", "abandoned"}.intersection(flags):
            return {**evidence, "state": "unavailable", "message": "原位设施已废弃或判危；须先核实设施状态"}
        if inspect_damage and scene is not None and scene == _paused_scene(after):
            self.water_damage_alerts = scene, rows
        # 图标可只列前一部分。只认本设施的正证，缺图标不证明无损或已经运行。
        water_damage = None
        for row in rows:
            if not isinstance(target := row.get("target"), dict) or any(
                    type(target.get(key)) is not int or target[key] != value for key, value in ref.items()):
                continue
            if row.get("type") == "Water Destroyed":
                return {**unknown, "flags": flags, "notification": row, "message": "已毁图标与原生实体状态不同，须复核"}
            if row.get("type") == "Water Damage":
                water_damage = row
        if water_damage:
            return {**evidence, "state": "damaged", "source": "/city/notifications", "notification": water_damage,
                    "message": "原位设施有同版本水损告警；须先核实受损与运行情况"}
        return standing

    @staticmethod
    def _facility_scene_changed(before: dict[str, Any], after: dict[str, Any]) -> bool:
        a, b = before.get("simulation") or {}, after.get("simulation") or {}
        old, new = before.get("session") or {}, after.get("session") or {}
        return (any(state.get("cityLoaded") is not True or state.get("isLoading") is not False for state in (before, after))
                or before.get("cityName") != after.get("cityName")
                or _loaded_identity(before) != _loaded_identity(after)
                or old.get("editsSinceCheckpoint") != new.get("editsSinceCheckpoint")
                or a.get("paused") != b.get("paused")
                or a.get("paused") is True and a.get("frameIndex") != b.get("frameIndex"))

    def _water_damage_alerts(self, scene: tuple[Any, ...] | None) -> list[dict[str, Any]]:
        if self.water_damage_alerts is not None and scene == self.water_damage_alerts[0]:
            return self.water_damage_alerts[1]
        rows = self.bridge.read("/city/notifications", limit=500).get("notifications")
        if not isinstance(rows, list):
            raise Halt("BRIDGE_READ_FAILED", {"path": "/city/notifications", "missing": "notifications"})
        return [row for row in rows if isinstance(row, dict) and row.get("type") in ("Water Damage", "Water Destroyed")]

    def facility_obstacle(self, step: dict[str, Any]) -> Halt | None:
        state = self.facility_states.get(step["op_id"])
        if state and state["state"] != "standing":
            return Halt("FACILITY_UNVERIFIED" if state["state"] == "unknown" else "FACILITY_UNAVAILABLE", state)
        return None

    def nets_near(self, at: list[float]) -> int:
        return self.graph([tuple(at)])["roadsMatched"]

    def _interchange(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        """立交没有建筑实体：回执给了路端就核对路端，否则比较发送前后的路段数。"""
        response = (step["result"].get("response") or {}).get("body")
        ends = response.get("newNetEnds") if isinstance(response, dict) else None
        if ends:
            graph = self.graph([tuple(expect["at"]), *map(_xz, ends)])
            self.note(graph)
            return _interchange_end_state(ends, (_xz(j["position"]) for j in graph["junctions"]))
        before = step["result"].get("nets_before")
        return None if before is None else "built" if self.nets_near(expect["at"]) > before else "missing"

    def junction(self, at: Any) -> tuple[dict[str, Any] | None, list[tuple[float, dict[str, Any]]]]:
        """at 处的现场节点和接在它上面的道路 [(离开路口的方位角, 路段)]。没有节点返回 (None, [])。"""
        x, z = at
        graph = self.graph([(x - LOT_SEARCH_M, z), (x + LOT_SEARCH_M, z)], nets="roads")  # 长路段的中点离路口很远
        if not graph["complete"]:
            raise Halt("READBACK_INCOMPLETE", f"{list(at)} 周边道路超过桥单次返回上限，认不出路口")
        near = [(-j.get("segmentsConnected", 0), gap, n, j) for n, j in enumerate(graph["junctions"])
                if (gap := dist(_xz(j["position"]), (x, z))) <= city_plan.SNAP_M]
        if not near:
            return None, []
        node = min(near)[3]
        legs = []
        for road in graph["roads"]:
            line = city_plan._road_points(road)
            for end, a, b in (("startNode", line[0], line[1]), ("endNode", line[-1], line[-2])):
                if road[end] == node["node"]["index"]:
                    size = dist(a, b) or 1.0
                    legs.append((city_plan._bearing(((b[0] - a[0]) / size, (b[1] - a[1]) / size)), road))
        return node, legs

    def _approach(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        node, legs = self.junction(expect["at"])
        road = _by_bearing(legs, expect["bearing"])
        if road is None or str(road.get("prefab")).casefold() != expect["prefab"].casefold():
            return "missing"
        return "built" if road["endNode"] == node["node"]["index"] else "deviated"

    def _junction(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        node, legs = self.junction(expect["at"])
        if node is None or node.get("roadsConnected", len(legs)) < max(3, expect["legs"]):
            return "missing"
        if "approaches" in expect:
            done = "approaches" in node and all(_approach_done(_approach_entry(node, a["bearing"]), a) for a in expect["approaches"])
            return "built" if done else "missing"
        mode, control, lights = expect["mode"], node.get("control"), bool(node.get("trafficLights"))
        if control is None:  # 旧桥只报有没有红绿灯，没发成功过的一律算没做，否则现状无灯会被当成已设
            done = _acknowledged(step) and (mode == "default" or lights == (mode == "lights"))
        elif mode in ("lights", "nolights"):
            done = lights == (mode == "lights") and control in (mode, "default")
        else:
            done = control == mode
        return "built" if done else "missing"

    def _transit_stop(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        stops = self.bridge.read("/transit/stops", type=expect["type"], x=expect["at"][0], z=expect["at"][1],
                                 radius=STOP_TOLERANCE_M)["stops"]
        return "built" if stops else "missing"

    def transit_lines(self, kind: str, name: str, **query: Any) -> list[dict[str, Any]]:
        if kind not in city_plan.ROUTE_ONLY_TYPES:
            query = {"type": kind, **query}
        return self.bridge.read("/transit/lines", query=name, limit=200, **query)["lines"]

    def _transit_line(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        kind, name, cargo = expect["type"], expect["name"], bool(expect.get("cargo"))
        return "built" if any(_is_line(line, kind, name, cargo) for line in self.transit_lines(kind, name)) else "missing"

    def district(self, polygon: list[list[float]]) -> dict[str, Any] | None:
        for item in self.bridge.read("/districts")["districts"]:
            if item["polygonNodes"] != len(polygon):
                continue
            nodes = list(map(_xz, self.bridge.read("/districts/detail", **item["entity"])["nodes"]))
            if all(any(dist(tuple(corner), n) <= CORNER_TOLERANCE_M for n in nodes) for corner in polygon):
                return item["entity"]
        return None

    def _district(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return "built" if self.district(expect["polygon"]) else "missing"

    def _district_policy(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        entity = self.district(expect["polygon"])
        policies = self.bridge.read("/district/policies", **entity)["policies"] if entity else []
        return "built" if any(
            str(p["name"]).casefold() == expect["name"].casefold() and p["active"] == expect["active"]
            and abs(p["adjustment"] - expect.get("adjustment", p["adjustment"])) < 0.01 for p in policies) else "missing"

    def lines_named(self, kind: str, name: str, cargo: bool | None = None) -> list[dict[str, Any]]:
        return [line for line in self.transit_lines(kind, name, includeStops=True) if _is_line(line, kind, name, cargo)]

    def districts_named(self, *names: str) -> list[dict[str, Any]]:
        """按名字找行政区。/districts 清单不带名字，逐个读详情。"""
        found = []
        for item in self.bridge.read("/districts")["districts"]:
            detail = self.bridge.read("/districts/detail", **item["entity"])
            if detail.get("name") in names:
                found.append({"ref": f"{item['entity']['index']}:{item['entity']['version']}", "name": detail["name"],
                              "prefab": detail.get("prefab"), "nodes": [list(_xz(n)) for n in detail["nodes"]],
                              "policies": detail.get("activePolicies") or []})
        return found

    def unowned(self, points: list[Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """（地块清单回执, 还没买的地块 → 其中一个方案点）。"""
        body = self.bridge.read("/city/tiles/list", limit=1000, features=False)
        if len(body["tiles"]) < body.get("totalMatches", 0):
            raise Halt("BRIDGE_READ_FAILED", "地块清单超过单次返回上限，认不全")
        wanted = {}
        for point in points:
            tile = city_plan.tile_at(body["tiles"], tuple(point))
            if tile is None:
                raise Halt("TILE_UNKNOWN", f"{point} 不在任何地块里面，没有买地")
            if not tile["owned"]:
                wanted.setdefault(f"{tile['entity']['index']}:{tile['entity']['version']}", point)
        return body, wanted

    def setting_value(self, expect: dict[str, Any]) -> Any:
        """现场现值；资源税只有带锁的 POST 能读，只读角色返回 None。"""
        kind, key = expect["setting"], expect["key"]
        if kind == "resource_tax":
            if self.bridge.role != bridge_guard.WRITER_ROLE:
                return None
            path = "/city/taxes/resource"
            try:
                status, body = self.bridge.call("POST", path, {"resource": key})
            except bridge_guard.BridgeTransportError as exc:
                raise Halt("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
            if status != 200:
                raise Halt("BRIDGE_READ_FAILED", {"path": path, "status": status, "body": body})
            return body["rate"]
        path, block, field = {"tax": ("/city/taxes", "taxRates", "rate"), "fee": ("/city/fees", "fees", "fee"),
                              "budget": ("/city/service-budgets", "services", "budgetPercent"),
                              "policy": ("/city/policies", "policies", None)}[kind]
        listed = self.bridge.read(path)[block]
        rows = {str(name).casefold(): row for name, row in (
            listed.items() if isinstance(listed, dict) else ((row["name"], row) for row in listed))}
        row = rows.get(key.casefold())
        if row is None:
            raise Halt("SETTING_UNKNOWN", f"现场 {path} 里没有 {key}")
        return row[field] if field else {"active": row["active"], "adjustment": row["adjustment"]}

    def line_setting(self, line: dict[str, Any], expect: dict[str, Any]
                     ) -> tuple[Any, list[tuple[str, dict[str, Any]]] | None, tuple[str, str] | None]:
        """（现值, 要发的请求, 发不了的原因）。已是目标时请求为空。"""
        entity, field, value = line["entity"], expect["setting"], expect["value"]
        if field == "vehicle":
            body = self.bridge.read("/transit/lines/vehicles", **entity)
            want = value.casefold(), (expect.get("carriage") or "").casefold()
            before = body["selected"]
            if [((s["primary"] or "").casefold(), (s["secondary"] or "").casefold()) for s in before] == [want]:
                return before, [], None
            usable = {c["name"].casefold(): c.get("role") for c in body["candidates"] if not c.get("locked")}
            if usable.get(want[0]) in (None, "carriage") or want[1] and usable.get(want[1]) != "carriage":
                return before, None, ("VEHICLE_UNKNOWN", f"车型不在可选清单里、未解锁或机车车厢配错；可选：{'、'.join(c['name'] for c in body['candidates'])}")
            params = {**entity, "primary": value, **({"secondary": expect["carriage"]} if want[1] else {})}
            return before, [("/transit/lines/vehicles/set", params)], None
        if field == "schedule" and line.get("schedule") == city_plan.SCHEDULES[value]:
            return line["schedule"], [], None
        policies = self.bridge.read("/transit/lines/policies", **entity)["policies"]

        def send(name: str, active: bool, adjustment: float = 0) -> tuple[str, dict[str, Any]]:
            return "/transit/lines/policies/set", {**entity, "name": name, "active": active, "adjustment": adjustment}

        if field == "schedule":
            toggles = [p["name"] for p in policies if not p.get("slider")]
            night = [name for name in toggles if "night" in name.casefold()]
            day = [name for name in toggles if "day" in name.casefold() and name not in night]
            if len(night) != 1 or len(day) != 1:
                return line.get("schedule"), None, ("SCHEDULE_UNSUPPORTED", f"认不出昼夜时段的两项线路政策：{'、'.join(toggles)}")
            flips = {"day": [(night, False), (day, True)], "night": [(day, False), (night, True)],
                     "day_night": [(night, False), (day, False)]}[value]  # 与线路面板 ScheduleSection 的次序一致
            return line.get("schedule"), [send(name[0], active) for name, active in flips], None
        if field == "suspended":
            policy = next((p for p in policies if p["name"].casefold() == SUSPEND_POLICY.casefold()), None)
            if policy is None:
                return None, None, ("LINE_POLICY_UNKNOWN", f"这条线没有 {SUSPEND_POLICY} 政策")
            before = {"active": policy["active"]}
            return before, [] if policy["active"] == value else [send(policy["name"], value)], None
        wanted = TICKET_POLICY if field == "fare" else COUNT_POLICY
        policy = next((p for p in policies if p["name"].casefold() == wanted.casefold()), None)
        if policy is None:
            return None, None, ("LINE_POLICY_UNKNOWN", f"这条线没有 {wanted} 政策")
        before = {"active": policy["active"], "adjustment": policy["adjustment"]}
        active = not (field == "fare" and value == 0)
        if policy["active"] == active and (not active or abs(policy["adjustment"] - value) < 0.01):
            return before, [], None
        slider = policy.get("slider") or {}
        if active and not slider.get("min", -math.inf) <= value <= slider.get("max", math.inf):
            return before, None, ("SETTING_OUT_OF_RANGE", f"{field}={value} 超出滑块范围 {slider.get('min')}–{slider.get('max')}")
        return before, [send(policy["name"], active, value if active else 0)], None

    def prepare(self, step: dict[str, Any]) -> tuple[Any, list[tuple[str, dict[str, Any]]]]:
        """发送前读现值。返回（现值, 要发的请求），已是目标时请求为空；对象找不到或认不准就在这里停。"""
        expect, route = step["expect"], step["route"]
        kind = expect["kind"]
        if kind in plan_buildings.DRY_KINDS:
            return plan_buildings.prepare(self, step)
        if kind == "setting":
            before = self.setting_value(expect)
            return before, [] if _meets(before, expect) else [(route, step["params"])]
        if kind == "tiles":
            body, wanted = self.unowned(expect["points"])
            before = {"money": body.get("money"), "permitsRemaining": body.get("permitsRemaining"), "unowned": sorted(wanted)}
            return before, [(route, {"tiles": ";".join(f"{x},{z}" for x, z in wanted.values())})] if wanted else []
        if kind == "line_setting":
            lines = self.lines_named(expect["type"], expect["name"], bool(expect.get("cargo")))
            if len(lines) != 1:
                raise Halt("LINE_AMBIGUOUS" if lines else "LINE_NOT_FOUND",
                           f"现场叫 {expect['name']} 的 {expect['type']} 线有 {len(lines)} 条，没有设置")
            if not self.own_line(step, lines[0]):
                raise Halt("LINE_AMBIGUOUS", f"现场叫 {expect['name']} 的 {expect['type']} 线站点和方案不一致，不是本工单建的，"
                                             "没有设置；改名分清，要换线就加删线条目")
            before, requests, problem = self.line_setting(lines[0], expect)
            if requests is None:
                raise Halt(*problem)
            return before, requests
        if kind == "district_renamed":
            found = self.districts_named(expect["existing"], expect["name"])
            old = [d for d in found if d["name"] == expect["existing"]]
            if not old and len(found) == 1 and "sent_frame" in step["result"]:
                return {"name": expect["name"]}, []
            if len(found) != 1 or not old:  # 没找到、重名，或新名字已被别的区占着
                raise Halt("AMBIGUOUS_TARGET" if len(found) > 1 else "DISTRICT_NOT_FOUND",
                           f"现场叫 {expect['existing']} 的行政区有 {len(old)} 个、叫 {expect['name']} 的有 {len(found) - len(old)} 个，没有改名")
            return {"name": expect["existing"]}, [(route, {"district": old[0]["ref"], **step["params"]})]
        if kind == "district_shape":
            names = self.shape_names(step)
            found = self.districts_named(*names)
            if len(found) != 1:
                raise Halt("AMBIGUOUS_TARGET" if found else "DISTRICT_NOT_FOUND",
                           f"现场叫 {'或 '.join(names)} 的行政区有 {len(found)} 个，没有改界")
            before = {"name": found[0]["name"], "nodes": found[0]["nodes"]}
            done = _same_corners([tuple(n) for n in found[0]["nodes"]], expect["polygon"])
            return before, [] if done else [(route, {"district": found[0]["ref"], **step["params"]})]
        # 删除：按名字认对象，只删与发送前记下的信息对得上的那一个。
        record = step["result"].get("removed")
        if record is not None and self.find(step) == "built":
            return record, []
        line = kind == "line_removed"
        named = self.lines_named(expect["type"], expect["name"]) if line else self.districts_named(expect["name"])
        if record is not None:
            named = [item for item in named if (_same_stops(record["stops"], _stops_of(item)) if line else
                                                _same_corners([tuple(n) for n in item["nodes"]], record["nodes"]))]
        if len(named) != 1:
            raise Halt("AMBIGUOUS_TARGET" if named else "REMOVAL_TARGET_NOT_FOUND", (
                f"现场叫 {expect['name']} 的{expect.get('type', '')}{'线' if line else '行政区'}有 {len(named)} 个，没有删。"
                + ("先在游戏里改名分清" if named else "本工单没有删过它，核对名字或改方案")))
        if not line:
            found = named[0]
            return {key: found[key] for key in ("name", "prefab", "nodes", "policies")}, [(route, {"district": found["ref"]})]
        item, entity = named[0], named[0]["entity"]
        record = {**{key: item.get(key) for key in ("name", "type", "number", "color", "prefab", "schedule", "vehicles")},
                  "stops": _stops_of(item),
                  "policies": [{"name": p["name"], "adjustment": p["adjustment"]}
                               for p in self.bridge.read("/transit/lines/policies", **entity)["policies"] if p["active"]],
                  "vehicle_models": self.bridge.read("/transit/lines/vehicles", **entity)["selected"]}
        return record, [(route, dict(entity))]

    def _tiles(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return "missing" if self.unowned(expect["points"])[1] else "built"

    def _setting(self, _: dict[str, Any], expect: dict[str, Any]) -> str | None:
        current = self.setting_value(expect)
        return None if current is None else "built" if _meets(current, expect) else "missing"

    def _line_setting(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        lines = self.lines_named(expect["type"], expect["name"], bool(expect.get("cargo")))
        if len(lines) != 1 or not self.own_line(step, lines[0]):
            return None
        return "built" if self.line_setting(lines[0], expect)[1] == [] else "missing"

    def _line_removed(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        lines, record = self.lines_named(expect["type"], expect["name"]), step["result"].get("removed")
        if not lines:  # 本工单没删过却找不到，可能名字写错或对象改了名
            return "built" if record is not None else None
        if record is None:
            return "missing"
        if not any(_same_stops(record["stops"], _stops_of(line)) for line in lines):
            return None if _lost(step) else "built"  # 删成过：现场同名的是另一条线
        # 同期新线和旧线站位一样时分不出来，只能看新线发出过没有。
        twin = any(s["expect"]["kind"] == "transit_line" and (s["expect"]["type"], s["expect"]["name"]) == (expect["type"], expect["name"])
                   and _was_sent(s) and _same_stops(record["stops"], s["expect"]["stops"]) for s in self.order["steps"])
        return "built" if twin else "missing"

    def _district_removed(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        found, record = self.districts_named(expect["name"]), step["result"].get("removed")
        if not found:
            return "built" if record is not None else None
        if record is None:
            return "missing"
        if any(_same_corners([tuple(n) for n in d["nodes"]], record["nodes"]) for d in found):
            return "missing"
        return None if _lost(step) else "built"

    def _district_renamed(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        names = {d["name"] for d in self.districts_named(expect["existing"], expect["name"])}
        if expect["existing"] in names:
            return "deviated" if expect["name"] in names else "missing"
        return "built" if names and "sent_frame" in step["result"] else None

    def _district_shape(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        found = self.districts_named(*self.shape_names(step))
        if len(found) != 1:
            return "deviated" if found else None
        return "built" if _same_corners([tuple(n) for n in found[0]["nodes"]], expect["polygon"]) else "missing"

    def _zoning_cells(self, rect: Any) -> dict[str, Any]:
        if self.verify_grid is not None:
            return self.verify_grid.around(rect)
        return self.bridge.read("/city/zoning/cells")

    def _zone(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        """只看整格落在矩形内的格子。已长出建筑的格子不会被重新划区，不算偏差。"""
        data = self.cells = self.grid or self._zoning_cells(expect["rect"])
        wanted = expect["zone"].casefold()  # 桥按不分大小写找区划，回来的是游戏里的写法
        inside = [(x, z, (data["zones"][zone] or "").casefold() if zone >= 0 else None, occupied)
                  for x, z, zone, occupied in data["cells"] if _inside(x, z, expect["rect"], 4)]
        if self.dezoned is None:
            self.dezoned = [s["expect"]["rect"] for s in self.later_changes(("dezone",))]
        kept = [cell for cell in inside if not any(_inside(cell[0], cell[1], rect) for rect in self.dezoned)]
        if inside and not kept:
            return "built"  # 更晚分期整个退掉了，不再核对
        right = [name == wanted for _, _, name, occupied in kept if name == wanted or not occupied]
        return "built" if right and all(right) else "deviated" if any(right) else "missing"

    def _dezone_demolish(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return "missing" if self.buildings_at(expect["at"], expect["prefab"], DEMOLISH_MATCH_M) else "built"

    def _dezone(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        """整格落在框内的格子都没区划才算退完。本期及以后在框里新划的区不算没退掉。"""
        plan = city_plan.load_plan(self.order["plan"])
        since = next((d["phase"] for d in plan.get("dezones", []) if d["id"] == step["source"]), math.inf)
        again = [(city_plan._rect(z["rect"]), z["zone"].casefold()) for z in plan.get("zones", []) if z["phase"] >= since]
        data = self._zoning_cells(expect["rect"])
        left = [zone >= 0 and not any(_inside(x, z, rect) and str(data["zones"][zone]).casefold() == name for rect, name in again)
                for x, z, zone, _ in data["cells"] if _inside(x, z, expect["rect"], 4)]
        if not any(left):
            return "built"
        return "missing" if all(left) else "partial"

    def lot_areas(self, expect: dict[str, Any]) -> list[tuple[float, dict[str, Any]]]:
        """同一种占位建筑名下、离方案位置近的开采区，按远近排。"""
        listed = self.bridge.read("/build/specialized-area/list")["existingAreas"]
        found = [(dist(_xz(owner["position"]), tuple(expect["at"])), area) for area in listed
                 if (owner := area.get("owner")) and owner.get("position")
                 and str(owner.get("prefab")).casefold() == expect["prefab"].casefold()]
        return sorted((pair for pair in found if pair[0] < BUILDING_NEAR_M), key=lambda pair: pair[0])

    def _extractor(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        found = self.lot_areas(expect)
        if any(gap <= _tolerance(expect) and not area["owner"].get("broken") for gap, area in found):
            return "built"
        # 建偏了、没带开采建筑、或只有占位建筑没有开采区：都不能再放一座。
        return "deviated" if found or self.spots(expect) else "missing"

    def _extractor_area(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        found = [area for gap, area in self.lot_areas(expect) if gap <= city_plan.EXTRACTOR_TOLERANCE_M]
        if not found:
            return "missing"
        return "built" if any(_same_shape(area, expect) for area in found) else "deviated"

    def lot_road(self, step: dict[str, Any]) -> dict[str, Any]:
        """占位建筑要挂的路段、侧别和 t。路在施工中会被切开，方向也可能和方案相反，只能现场认。"""
        at, lot = tuple(step["resolve"]["at"]), tuple(step["expect"]["at"])
        best = None
        # 桥按路段中点筛选；长桥、长直路的单段可能很长，放宽范围并只取这种路。
        around = [(at[0] - LOT_SEARCH_M, at[1]), (at[0] + LOT_SEARCH_M, at[1])]
        names = [step["resolve"]["prefab"], *step["resolve"].get("alt", [])]
        for name, road in ((name, road) for name in names for road in self.graph(around, query=name)["roads"]):
            if str(road.get("prefab")).casefold() != name.casefold():
                continue
            path = _road_curve(road)
            t = _closest_t(path, at)
            (x, z), (tx, tz) = city_plan._bezier(path, t), city_plan._tangent(path, t)
            if dist((x, z), at) > LOT_ROAD_M:
                continue
            side = "left" if (lot[0] - x) * -tz + (lot[1] - z) * tx > 0 else "right"
            nx, nz = (-tz, tx) if side == "left" else (tz, -tx)
            reach = dist(at, lot)
            # 路口处横穿的同名路也在 2 m 内：按它放出来的建筑位置对不上方案，靠这一项区分。
            score = dist((x, z), at) + dist((x + nx * reach, z + nz * reach), lot)
            if best is None or score < best[0]:
                best = score, road["road"], side, t
        if best is None:
            raise Halt("LOT_ROAD_NOT_FOUND", f"现场没有离 {list(at)} 不到 {LOT_ROAD_M:g} m 的 {'、'.join(names)}，"
                                             f"{step['op_id']} 没地方挂；先核对这段路建成没有")
        _, entity, side, t = best
        return {"road": f"{entity['index']}:{entity['version']}", "side": side, "t": round(t, 4)}


# ------------------------------------------------------------------ 施工

class _Run:
    def __init__(self, path: Path, order: dict[str, Any], bridge: _Bridge, ready: _Ready, *, max_ops: int,
                 max_seconds: float, without_preview: str | None, receipt: Any, gap_approval: Any, no_batch: bool,
                 skip: Iterable[str] = (), skip_reason: str | None = None, hold: sim_hold.Hold | None = None,
                 zone_anyway: str | None = None, bottlenecks_max: int = 0, keep_going: bool = False,
                 wanted: Callable[[dict[str, Any]], bool] | None = None, sim_params: dict[str, Any] | None = None,
                 settle: bool = True, housing_night: str | None = None, park_water: dict[str, Any] | None = None,
                 parking_step: str | None = None, parking_window_baseline: str | None = None) -> None:
        self.path, self.order, self.bridge, self.settling = path, order, bridge, settle
        self.housing_night = housing_night  # 市长准许 0–8 点放住宅的原话，没有就照旧不放
        self.keep_going, self.wanted, self.sim_params = keep_going, wanted, sim_params
        self.hold, self.held_sent = hold, 0  # 短暂停；held_sent 是这次停下时已发出的请求数
        # 带着红灯施工：要治的正是停手线上那些毛病。只是盲区没核、TIA 或模式没确认而不放行的不算。
        self.red = ready.summary.get("build_allowed") is not True and (
            ready.summary.get("gap_fill_allowed") is True or ready.summary.get("traffic_fix_allowed") is True)
        self.summary, self.frame, self.plan, self.held = ready.summary, ready.frame, ready.plan, ready.held
        self.site = _Site(bridge, order)
        self.max_ops, self.deadline = max_ops, time.monotonic() + max_seconds
        self.without_preview, self.receipt, self.gap_approval = without_preview, receipt, gap_approval
        self.no_batch = no_batch or not ready.registered  # 成片接口比 /state 的 session 晚出，没有 session 就不必去试
        self.sent = 0
        self.at: str | None = None
        self.skip, self.skip_reason = set(skip), skip_reason
        self.skipped: list[str] = []
        self.pending: list[dict[str, Any]] = []  # 预演认出的拆除，确定要发送时才记账
        self.demolished: list[dict[str, Any]] = []  # 本次记账的
        self.zoned: list[dict[str, Any]] = []  # 本次划好、框里原有占用格的步骤
        self.clock = ready.frame  # 模拟应当停着的帧
        self.zone_anyway, self.bottlenecks_max = zone_anyway, bottlenecks_max
        self.traffic: tuple[int, dict[str, Any]] | None = None  # 划区前读过的帧和读数，同一帧不重读
        self.unsupported: set[str] = set()  # 桥做不了、本次记下绕过的步骤
        self.junction_dry = False  # 当前路口步骤能不能带 dryRun
        self.lanes: dict[str, tuple[Any, Any] | None] = {}  # 预制件 → (顺向, 逆向) 车道数
        self.targets: set[tuple[Any, Any]] = set()  # 当前步骤本来就要改掉的实体
        self.unchanged = False  # 升级预演说现场已经是这样
        self.cleared: set[tuple[str, ...]] = set()  # 已替它们拆过挡路自长建筑的步骤组合，不拆第二轮
        self.kept: dict[tuple[str, ...], str] = {}  # 挡路的有楼却一栋没拆时，是哪一条、哪一栋
        self.interventions: list[str] = []  # 本次做成、须登记冷却期的干预，record_metrics.py --intervention 的参数
        self.urgent: set[str] = set()  # 旧的已拆、新的没建成的搬迁
        self.park_scope: dict[str, Any] | None = None
        self.placement_definition: dict[str, Any] | None = None
        self.placement_bridge: dict[str, Any] | None = None
        self.park_water = park_water
        self.parking_step = parking_step
        self.parking_window_baseline = parking_window_baseline

    def save(self) -> None:
        _save(self.path, self.order)

    def spent(self) -> bool:
        return self.sent >= self.max_ops or time.monotonic() >= self.deadline

    def recheck(self) -> None:
        """重编带过来的立交和推进模拟先按现场重新认定：读回旧档后已经不在的，清掉记录重做。"""
        for step in self.order["steps"]:
            if not step.get("recheck"):
                continue
            if step["expect"]["kind"] == "sim":
                gone = self.frame < step["result"]["start_frame"]
                if self.frame < step["result"]["target_frame"] - SIM_SLACK_FRAMES:
                    step["state"] = "sent"  # 旧档落在增长窗口中间，只补剩下的时间
            else:
                gone = step["state"] == "ok" and self.site.find(step) == "missing"
            if gone:
                step.update(state="pending", attempts=0, result={})
            del step["recheck"]
        self.save()

    def rolled_back(self) -> str | None:
        """找出一个记为完成、现场却已不在的步骤。存档只会整体退回，看最后一项和帧号就够。"""
        steps = self.order["steps"]
        for step in steps:
            if step["expect"]["kind"] == "sim" and step["state"] != "pending":
                floor = "start_frame" if step["state"] == "sent" else "target_frame"
                if self.frame < step["result"][floor] - SIM_SLACK_FRAMES * (step["state"] == "ok"):
                    return step["op_id"]
        # 路口控制不作旧档判据：之后接路或换路时游戏会改掉它。
        # 设置值（含设施开关）之后可能有意改过，同样不作旧档判据。
        # 道路升级多半只认回执，也不作判据。
        built = [s for s in steps if s["state"] == "ok" and s["route"] not in (None, "/sim/run", "/build/junction")
                 and s["expect"]["kind"] not in ("setting", "line_setting", "upgrade", *plan_buildings.SETTING_KINDS)]
        # 成批修路会先建排在后面的几段，次序上的最后一项和最后发出的一项都要看。
        lasts = [built[-1], max(built, key=lambda s: str(s["result"].get("sent_at") or ""))] if built else [self.order.get("foundation")]
        return next((s["op_id"] for s in lasts if s and self.site.find(s) == "missing"), None)

    def check_hubs(self) -> None:
        """立交真实路端要建成后才知道。方案的连接线够不着时停下，不去修一条悬空的路。"""
        for step in self.order["steps"]:
            body = (step["result"].get("response") or {}).get("body")
            ends = body.get("newNetEnds") if step["state"] == "ok" and isinstance(body, dict) else None
            far = [a for a in step.get("approaches", []) if ends and min(dist((a[1], a[2]), _xz(e)) for e in ends) >= city_plan.SNAP_M]
            if far:
                raise Halt("INTERCHANGE_GAP", {"interchange": step["op_id"], "too_far": far, "real_ends": ends, "message": (
                    f"连接线端点离立交真实路端都不小于 {city_plan.SNAP_M:.0f} m，接不上。把端点改到 real_ends 上，重新报批后续办")})

    def go(self) -> None:
        if self.parking_step is not None:
            return self.place_parking()
        self.recheck()
        self.settle_clearing()
        lost = self.rolled_back()
        if lost:
            raise Halt("SAVE_ROLLED_BACK", f"上次完成的 {lost} 现场已不存在，可能读回了旧档；"
                                           "请先用 verify 核对，再 revision 加一、重新采集并 compile")
        rework_run.check_rebuilt(self)
        self.urgent = set(rework_run.half_open(self.order))  # 已经拆除、尚未恢复的搬迁先做。
        if self.urgent:
            destinations = {step["op_id"] for step in self.order["steps"] if step["expect"]["kind"] == "building"
                            and step["op_id"] == step["source"]}
            if unresolved := sorted(self.urgent - destinations):
                raise Halt("RESTORE_PENDING", {"missing": [{"op": op, "kind": "swap"} for op in unresolved],
                                              "unresolved_restoration": unresolved,
                                              "message": "当前工单缺半途搬迁的新址恢复步骤，保持暂停"})
        if self.wanted is not None or self.skip:
            unselected = [step["op_id"] for step in self.order["steps"] if step["source"] in self.urgent
                          and step["expect"]["kind"] != "rework_closed" and step["state"] != "ok"
                          and (step["op_id"] in self.skip or self.wanted is not None and not self.wanted(step))]
            if unselected:
                raise Halt("RESTORE_PENDING", {"missing": [{"op": op, "kind": "swap"} for op in unselected],
                                              "unselected_restoration": unselected,
                                              "message": "本次点名未包含半途搬迁的待恢复步骤，保持暂停，未发送其它步骤"})
        if self.settling:
            settle_growth(self.bridge, self.order)
            self.save()
        if self.hold and not self.red:
            self.check_lines()
        self.keep_for_mayor()
        for step in sorted(self.order["steps"], key=lambda s: s["source"] not in self.urgent or s["expect"]["kind"] == "rework_closed"):
            if step["state"] == "ok" and step["result"].get("isolated_zone_dispatch"):
                self.at = step["op_id"]
                self.complete_isolated_zone_settlement(step)
            if step["op_id"] in self.skip and step["state"] == "pending":
                step["result"]["skipped"] = {"reason": self.skip_reason, "at": now_iso()}
                self.skipped.append(step["op_id"])
                self.save()
                continue
            while step["state"] != "ok" and not self.passed(step):  # 整批没建成要重试，或改走逐段时，才会转第二圈
                self.at = step["op_id"]
                try:
                    self.advance_step(step)
                except Halt as halt:
                    if halt.code == "NOT_JOINED" and self.held:
                        self.name_held(halt)
                    if halt.code == MAYOR_HOLD or halt.code in UNSUPPORTED_CODES and not self.keep_going:  # 扣着的、桥做不了的不算失败
                        self.note_blocked([step], halt)
                        self.unsupported.add(step["op_id"])
                    elif not (self.keep_going and self.set_aside(step, halt)):
                        raise
        self.at = None
        self.check_clock()
        _require_restored(self.site, self.order)

    def place_parking(self) -> None:
        import order_scope

        self.at = self.parking_step
        try:
            step = order_scope.parking_pending(self.order, self.parking_step)
            self.ask_mayor(step)
            if (rework_run.half_open(self.order) or self.order.get("restore") or
                    any(s["state"] in ("sent", "unknown") for s in self.order["steps"])):
                raise Halt("ORDER_SCOPE_WORK", "有拆改未还或已发未定步骤，须先确认现场")
            window = ({"latest_frame": _parking_latest_frame(self.order), "baseline": self.parking_window_baseline}
                      if self.parking_window_baseline else {})
            self.park_scope = order_scope.parking_evidence(self.summary, self.order, step, self.plan,
                                                           self.bridge.read, self.park_water, **window)
            self.build(step)
            if self.sent != 1 or step["state"] != "ok":
                raise Halt("PARKING_READBACK_UNVERIFIED", "只在本次唯一正式请求读回建成后确认完成")
        except order_scope.ScopeRejected as exc:
            raise Halt(exc.code, exc.reason) from exc

    def keep_for_mayor(self) -> None:
        """开工前一次记下全部扣着的步骤，成批修路时也不会带上。市长原话补进记录后，下次运行照常发。"""
        for step in self.order["steps"]:
            why = self.held.get(step["source"])
            if why and step["state"] in ("pending", "failed"):
                self.set_back(step, MAYOR_HOLD, why)
            elif (step["result"].get("blocked") or {}).get("code") == MAYOR_HOLD:
                del step["result"]["blocked"]
        self.save()

    def ask_mayor(self, step: dict[str, Any]) -> None:
        """正式发送前查扣留：此前发过、回读确认没建成的，被扣住也不再发。"""
        if why := self.held.get(step["source"]):
            raise Halt(MAYOR_HOLD, why)

    def name_held(self, halt: Halt) -> None:
        """接不上可能是因为上游被扣着：原因里先写扣了哪些、等市长定什么。"""
        steps = {step["source"] for step in self.order["steps"]}
        waiting: dict[str, list[str]] = defaultdict(list)
        for item, why in sorted(self.held.items(), key=lambda pair: (pair[0] not in steps, pair[0])):  # 本期的排前面
            waiting[why].append(item)
        note = "；".join(f"{'、'.join(ids[:6])}{f' 等{len(ids)}项' if len(ids) > 6 else ''}（{why}）" for why, ids in waiting.items())
        note = f"有项目扣着等市长：{note}"
        halt.reason = {"mayor_hold": note, **halt.reason} if isinstance(halt.reason, dict) else f"{note}；{halt.reason}"

    def passed(self, step: dict[str, Any]) -> bool:
        """这一遍不做的步骤：调用方没点它，或连续施工时已经记下跳过。"""
        if self.wanted is not None and not self.wanted(step):
            return True
        if step["source"] in self.urgent and step["expect"]["kind"] != "rework_closed":
            return step["op_id"] in self.unsupported
        return step["op_id"] in self.unsupported or self.keep_going and "blocked" in step["result"]

    def advance_step(self, step: dict[str, Any]) -> None:
        self.check_hubs()
        if self.spent():
            raise Halt("LIMIT_REACHED", "本次额度已用完，再次运行会从这一步继续")
        if self.hold:
            self.breathe()
        kind = step["expect"]["kind"]
        if kind != "sim":
            self.check_clock()
        if kind == "checkpoint":
            self.checkpoint(step)
        elif kind in plan_rework.GATES:
            rework_run.gate(self, step)
        elif kind == "sim":
            self.allow(step)
            if self.hold:
                self.hold.lap()
            try:
                self.grow(step)
            finally:
                if self.hold:
                    self.hold.since = time.monotonic()  # 推进中游戏走过，不算停着，停下的时长从这里重新算
        elif step["state"] in ("sent", "unknown") and "batch" in step["result"]:
            self.settle_batch([s for s in self.order["steps"] if s["state"] in ("sent", "unknown")
                               and s["result"].get("batch") == step["result"]["batch"]], confirmed=False)
        elif kind in CHANGE_KINDS:
            self.change(step)
        elif len(batch := self.batch_from(step)) > 1:
            self.build_batch(batch)
        elif step["state"] != "ok":
            self.build(step)

    def set_aside(self, step: dict[str, Any], halt: Halt) -> bool:
        """把没建成、现场也没变的步骤记下跳过；说不清或不许跳过时返回 False，照常停工。"""
        if step["source"] in rework_run.half_open(self.order):  # 旧的拆了、新的没建成
            return False
        named = halt.reason.get("by_step") if isinstance(halt.reason, dict) else None
        targets = [s for s in self.order["steps"] if s["op_id"] in (named or [step["op_id"]])]
        if step["state"] != "ok" and step not in targets:
            return False
        for target in targets:
            kind = target["expect"]["kind"]
            if target["state"] not in ("pending", "failed") or kind in ("sim", "checkpoint") or not _skippable(halt, kind):
                return False
            # 游戏回报成功而现场对不上，重跑时只看得到 STEP_FAILED，仍要停下由人查。
            if halt.code in ("STEP_FAILED", "RETRY_LIMIT") and kind != "zone" and _acknowledged(target):
                return False
            # 发出过的只有现场确认没建才能跳过：建成没接上、建偏了都是现场变了。划区可以重划，不拦。
            if kind != "zone" and _was_sent(target) and not self.site.absent(target):
                return False
        self.note_blocked(targets, halt)
        return True

    def note_blocked(self, targets: list[dict[str, Any]], halt: Halt) -> None:
        for target in targets:
            before = str(target["result"].get("one_by_one") or "")  # 改逐段的原因常是真正的病根，逐段的报错反而看不出
            before = f"{before}；" if "没接上" in before else ""
            target["result"]["blocked"] = {"code": halt.code, "reason": before + str(halt.reason)[:300], "at": now_iso(),
                                           **_blocked_errors(halt, target["op_id"])}
        self.save()

    def check_clock(self) -> None:
        """执行器自己没推进过，帧号和暂停状态就不该变；变了说明有别的操作让模拟走过，停下查清。"""
        state = _game_state(self.bridge, self.order)
        sim = state["simulation"]
        if sim["paused"] is not True or sim["frameIndex"] != self.clock:
            raise Halt("SIM_ADVANCED", {"expected_frame": self.clock, "frame": sim["frameIndex"], "paused": sim["paused"],
                                        "message": "两步之间模拟自己走过或没有暂停。先暂停并查明是谁推进的，再次运行会按当前现场继续"})
        self.placement_scene = state

    def check_zoning(self, step: dict[str, Any]) -> None:
        """放地前看路况和钟点。只拦明显不该放的，白天平峰的连续读数仍由人看。"""
        if self.traffic is None or self.traffic[0] != self.clock:
            self.traffic = self.clock, _city_readings(self.bridge)
        seen = self.traffic[1]
        population, hour = seen["population"], re.search(r"[ T](\d{1,2}):\d{2}", str(seen["game_time"]))
        if type(population) is int and population < ZONE_CHECK_POPULATION:
            return
        code, why = None, ""
        limit, jam = self.bottlenecks_max, jam_tolerance.of_order(self.order)
        if jam and (tolerated := jam_tolerance.cap(jam, seen.get("population_with_move_in"))) is not None:
            limit = max(limit, tolerated)
        first, last = ZONE_CLOSED_HOURS
        if type(seen["bottlenecks"]) is not int or type(seen["deadlocks"]) is not int:
            code, why = "ZONING_BUSY", "读不到瓶颈或死锁，没法核实路况"
        elif seen["deadlocks"] or seen["bottlenecks"] > limit:
            code, why = "ZONING_BUSY", f"瓶颈 {seen['bottlenecks']} 处、死锁 {seen['deadlocks']} 处，先推进到散了再放地"
        elif "residential" in step["expect"].get("zone", "").lower() and (not hour or first <= int(hour[1]) < last):
            if hour and self.housing_night:
                step["result"]["housing_night"] = {"basis": self.housing_night, "game_time": seen["game_time"]}
                return
            code, why = "ZONING_HOUR", (f"游戏时间 {seen['game_time']}：{first} 点到 {last} 点放住宅，迁入潮会叠上早高峰；"
                                        "改在晚高峰散了以后放，并以当天 12:00–16:00 的读数为依据")
        if code and (seen["deadlocks"] or not self.zone_anyway):
            raise Halt(code, {"message": why + ("。有死锁时不许破例" if seen["deadlocks"] else "。确有理由现在放，用 --zone-anyway 写明依据"),
                              "population": population,
                              **{key: seen[key] for key in ("game_time", "bottlenecks", "deadlocks", "stopped_vehicles")}})
        if code:
            step["result"]["zone_anyway"] = {"code": code, "reason": self.zone_anyway, "game_time": seen["game_time"]}

    def check_lines(self) -> None:
        """短暂停时城市在两次停下之间自己走过：每次停下后、动手之前按本期停手线读一次。"""
        lines = _stop_lines(self.plan, self.order["phase"], _written_lines(self.order), jam_tolerance.of_order(self.order))
        # 帧号现读：推进到一半时 self.clock 还是开工那一帧，用它会把瓶颈的连续读数当成读过旧档清掉。
        reading = {**_city_readings(self.bridge), "frame": _game_state(self.bridge, self.order)["simulation"]["frameIndex"]}
        own = self.order.get("growth_own")
        if self.order.get("growth_base") or (own or {}).get("people"):  # 起点拿掉了还没重定的，本期已带来的照样算
            base = _phase_growth_base(self.order, reading, own=own)
        else:  # 还没推进过，没有开工人口可比；也不在这里记
            base, lines["population_add_max"] = {}, None
        found = _breaches(reading, base, lines, self.order.setdefault("bottleneck_streak", []))
        self.save()
        if found:
            raise Halt("STOP_LINE", {"reasons": found, "stop_lines": lines, "last": reading,
                                     "message": "停下后的读数触到停手线，没有接着施工，保持暂停；处理掉原因后再次运行"})

    def breathe(self) -> None:
        """停得够久、又允许放开时让城市走一会儿再停下，只在两个施工单元之间调用。

        这次停下还没发出过请求时不换气，剩下的额度不够放开一次时也不换，免得额度花在换气上。
        """
        now = time.monotonic()
        if (not self.hold.was_running or self.red or self.sent == self.held_sent
                or now - self.hold.since < HOLD_S or now + BREATH_S >= self.deadline):
            return
        self.check_clock()  # 放开前先确认这次停下期间没有别人推进过
        if _why_hold(self.bridge, self.order, self.plan, self.skip) is not None:
            return
        self.hold.release()
        time.sleep(BREATH_S)
        self.hold.pause()
        frame = _game_state(self.bridge, self.order)["simulation"]["frameIndex"]
        if frame < self.clock:
            raise Halt("SAVE_ROLLED_BACK", "换气后游戏帧号比停下时还小，说明读回了旧档")
        self.clock, self.held_sent = frame, self.sent
        self.check_lines()

    def done(self, step: dict[str, Any]) -> None:
        loose = self.site.loose.get(step["op_id"])
        if loose:
            step["state"] = "failed"
            self.save()
            raise Halt("NOT_JOINED", {"ends": loose, "response": step["result"].get("response"),
                                      "message": "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办"})
        kind = step["expect"]["kind"]
        if step["expect"].get("toward") or kind == "approach" or (
                kind == "roadwork_replace" and step["expect"]["prefab"] in city_plan.ASYM):
            self.check_lanes(step)
        rework_run.note_done(self.order, step)
        step["state"] = "ok"
        step.pop("was_built", None)
        step["result"].pop("blocked", None)
        self.save()

    def check_lanes(self, step: dict[str, Any]) -> None:
        """不对称道路多出的车道在不在顺向（进口侧），每种预制件读一次现场车道数。读不到记 unverified。"""
        prefab = step["expect"]["prefab"]
        if prefab not in self.lanes:
            path = "/city/facts"
            try:
                status, body = self.bridge.call("GET", path, {"sections": "roadTypes"})
            except bridge_guard.BridgeTransportError as exc:
                raise Halt("BRIDGE_READ_FAILED", {"path": path, "error": str(exc)}) from exc
            if status not in (200, 404):
                raise Halt("BRIDGE_READ_FAILED", {"path": path, "status": status, "body": body})
            section = (body.get("sections") or {}).get("roadTypes") if status == 200 and isinstance(body, dict) else None
            row = next((r for r in ((section or {}).get("data") or {}).get("types") or []
                        if str(r.get("prefab")).casefold() == prefab.casefold()), {})
            lanes = row.get("carLanesForward"), row.get("carLanesBackward")
            self.lanes[prefab] = lanes if all(type(n) is int for n in lanes) else None
        lanes = self.lanes[prefab]
        if lanes is None:
            step["result"]["lanes"] = "unverified"
        elif lanes[0] < lanes[1]:
            step["state"] = "failed"  # 留在失败状态，游戏保持暂停
            self.save()
            raise Halt("WIDEN_DIRECTION", f"{prefab} 在本城顺向 {lanes[0]}、逆向 {lanes[1]} 车道，多出的车道朝出口方向；"
                                          f"{step['op_id']} 已建成，须先核对行车方向并处理，再改方案")

    def _local_audit_candidate(self, step: dict[str, Any]) -> bool:
        """Check a supported operation within the ordinary work-order lock."""
        import order_scope

        if not order_scope.park_candidate(self.summary, self.order, step, self.skip):
            return False
        try:
            if self.park_scope and self.park_scope["report"]["step"] == step["op_id"]:
                order_scope.confirm_park_scene(self.park_scope, self.bridge.read)
            else:
                self.park_scope = order_scope.prepare_park(
                    self.summary, self.order, step, self.plan, _layout(self.plan), self.bridge.read, self.park_water,
                    self.skip, lambda s: self.site._building(s, s["expect"]))
        except order_scope.ScopeRejected as exc:
            raise Halt(exc.code, exc.reason) from exc
        return True

    def allow(self, step: dict[str, Any]) -> None:
        self.ask_mayor(step)
        if step.get("result", {}).get("parking_dispatched"):
            raise Halt("ORDER_SCOPE_WORK", "此停车场已发过单项施工，须独立核现场，不能重发")
        if step["expect"]["kind"] in ("zone", "dezone"):
            import zoning_pilot  # noqa: PLC0415  只在划区发送前读单框试放记录

            try:
                fenced = zoning_pilot.step_fenced(bridge_guard.DEFAULT_LOCK_PATH, self.order, self.order["proposal_id"], step)
            except (OSError, ValueError) as exc:
                raise Halt("PILOT_REVIEW_REQUIRED", str(exc)) from exc
            if fenced:
                raise Halt("PILOT_REVIEW_REQUIRED", "该框有待独立回读的原生发送或单框试放围栏，禁止再次发送")
        red = self.summary.get("build_allowed") is not True
        parking_step = getattr(self, "parking_step", None)
        scoped = (parking_step == step["op_id"] and self.park_scope is not None
                  if parking_step else red and self._local_audit_candidate(step))
        blocked = None if scoped else _scope_block(self.summary, step)
        if not blocked and red and not scoped:
            blocked = _red_light_approval_block(self.order, self.summary, step, self.gap_approval)
        if not blocked and step["tia"]:
            blocks = city_plan.high_density_blocks(self.plan, self.order["phase"])
            phase = next(p for p in self.plan["phases"] if p["no"] == self.order["phase"])
            blocked = _tia_block(self.order, self.receipt, step["tia"], self.summary.get("population"), blocks,
                                 phase.get("population_add_max"), city_plan.tia_zones(self.plan, self.order["phase"]))
        if not blocked and (why := self.tia_waiting.get(step["source"])):
            types = self.receipt.get("proposal_types") or [] if isinstance(self.receipt, dict) else []
            facility = consultation.tia_items(self.plan)[step["source"]]
            rect = plan_buildings.tia_rect(self.site, step["expect"]) if facility.get("upgrade") else \
                city_plan._bbox(city_plan._site(self.plan, facility, consultation.tia_roads(self.plan)).cells)
            blocked = _tia_block(self.order, self.receipt, "landmark" if "landmark" in types else "hub", None, 0, None,
                                 [{"id": step["source"], "rect": rect}])
            if blocked:
                blocked = blocked[0], f"{step['source']} {why}。没有有效的“不适用”认定，就要附 TIA 回执。{blocked[1]}"
        if blocked:
            raise Halt(*blocked)

    @functools.cached_property
    def tia_waiting(self) -> dict[str, str]:
        """本期没有有效“不适用”认定的车站、大学这类设施 → 原因。"""
        path = self.order["plan"]
        return consultation.tia_rulings(self.plan, path, consultation.tia_due(self.plan, path, [self.order["phase"]]))[1]

    def checkpoint(self, step: dict[str, Any]) -> None:
        _require_restored(self.site, self.order)  # 停在检查点后就要让模拟走
        # 先补建完的搬迁本来就排在检查点之后，不算这一段的施工。
        fresh = not any(s["result"].get("sent_revision") == self.order["revision"] for s in self.order["steps"] if s["source"] not in self.urgent)
        healthy = self.summary.get("build_scope") == "NORMAL" and (
            self.summary.get("build_allowed") is True or self.summary.get("gap_fill_allowed") is True)
        if not fresh:
            raise Halt("CHECKPOINT", f"道路与水电污这一段已完成。{SETTLE}（revision 加一），跑 full 体检，build_scope 为 NORMAL 后，"
                                     "用新快照重新 compile 本期，换新锁再续办"
                       + (f"。本期含高密分区，须做 TIA。{TIA_SAMPLING}" if any(s["tia"] for s in self.order["steps"]) else ""))
        if not healthy:
            import order_scope

            park = next((pending for pending in self.order["steps"]
                         if order_scope.park_candidate(self.summary, self.order, pending, self.skip)), None)
            if park is not None:
                self.ask_mayor(park)
            if park is None or not self._local_audit_candidate(park):
                scope = self.summary.get("build_scope")
                raise Halt("AUDIT_BLOCKED", f"本轮重采后的体检仍不能过检查点，build_scope 为 {scope}。{_why_blocked(self.summary)}。"
                                            "先解决这些问题；只把 revision 加一不会放行")
        self.done(step)

    def waiting_on(self, step: dict[str, Any]) -> str | None:
        """改线要先删掉旧线，线路设置要先建好线，改建、拆路要等排在前面的配套新路。返回还没做成的那一步。"""
        expect = step["expect"]
        if blocker := plan_buildings.waiting(self.order, step):
            return blocker
        if blocked := rework_run.waiting(self.order, step):
            return blocked
        if expect["kind"] in city_plan.ROADWORK_KINDS:  # 为新路让位而排在新路前面的拆除不等
            paired = {ref for item in self.plan.get("roadworks") or [] if item["id"] == step["source"]
                      for ref in item.get("with") or []}
            ahead = self.order["steps"][:self.order["steps"].index(step)]
            return next((other["op_id"] for other in ahead if other["source"] in paired and other["state"] != "ok"), None)
        if expect["kind"] not in ("transit_line", "line_setting"):
            return None
        for other in self.order["steps"]:
            theirs = other["expect"]
            if other["state"] != "ok" and (
                    expect["kind"] == "transit_line" and theirs["kind"] == "line_removed"
                    and (theirs["type"], theirs["name"]) == (expect["type"], expect["name"])
                    or expect["kind"] == "line_setting" and theirs["kind"] == "transit_line" and other["source"] == step["source"]):
                return other["op_id"]
        return None

    def set_back(self, step: dict[str, Any], code: str, reason: str) -> None:
        """这次做不了、也不必停下整期的步骤：记下原因跳过。"""
        self.note_blocked([step], Halt(code, reason))
        self.unsupported.add(step["op_id"])

    def settled_elsewhere(self, step: dict[str, Any]) -> bool:
        """还没发出的步骤：更晚分期已经接管的不再发旧值；要等别的步骤的先记下。"""
        if step["state"] != "pending":
            return False
        if later := self.site.covering(step):
            step["result"]["superseded_by"] = later["op_id"]
            self.done(step)
        elif waiting := self.waiting_on(step):
            self.set_back(step, "DEPENDENCY_PENDING", f"{waiting} 还没做成")
        else:
            return False
        return True

    def cooling(self, category: str) -> dict[str, Any] | None:
        """时序里同类干预是否还在冷却期。"""
        path = record_metrics.DEMO if self.order["synthetic"] else record_metrics.LIVE
        try:
            rows = [row for row in record_metrics._read_rows(path)
                    if (row.get("save_id"), row.get("synthetic")) == (self.order["save_id"], self.order["synthetic"])]
        except (OSError, ValueError) as exc:
            raise Halt("METRICS_UNREADABLE", f"时序读不出，没法核对冷却期：{exc}") from exc
        if not rows:
            return None
        today = {"t": self.bridge.read("/city/overview").get("gameDateTime"),
                 "frame": _game_state(self.bridge, self.order)["simulation"]["frameIndex"]}
        return next((c for c in forecast_trends._active_cooldowns([*rows, today], None) if c["category"] == category), None)

    def change(self, step: dict[str, Any]) -> None:
        """买地、删除、改行政区和设置：发送前读现值记下，已是目标记完成不发；回读相等才算完成。"""
        expect = step["expect"]
        if step["state"] in ("sent", "unknown") and self.settle(step, confirmed=False):
            return self.note_intervention(step)
        if step["state"] == "failed":
            raise Halt("STEP_FAILED", {"attempts": step["attempts"], **step["result"]})
        if self.settled_elsewhere(step):
            return
        category = self.cooldown_category(step)
        removal = expect["kind"] in ("line_removed", "district_removed", "building_upgrade_removed")
        while True:
            if step["attempts"] >= MAX_ATTEMPTS and step["source"] not in self.held:  # 扣着的记扣留，不记超次
                step["state"] = "failed"
                self.save()
                raise Halt("RETRY_LIMIT", {"attempts": step["attempts"], **step["result"]})
            if self.spent():
                raise Halt("LIMIT_REACHED", "本次额度已用完，再次运行会从这一步继续")
            before, requests = self.site.prepare(step)
            if not removal and ("sent_frame" not in step["result"] or "before" not in step["result"]):
                step["result"]["before"] = before  # 发出过的保留首次值，没发出过的按现值重记
            if not requests:
                return self.done(step)
            self.ask_mayor(step)
            if category and (cooling := self.cooling(category)):
                return self.set_back(step, "IN_COOLDOWN", f"{category} 干预 {cooling['name']}（{cooling['started_t']}）"
                                                          f"还在冷却期，剩 {cooling['remaining_steps']} 个月，本次没有发")
            self.allow(step)
            if not any(self.is_definition_tool_route(path) and self.definition_route_mode(path) == "scoped" for path, _ in requests):
                self.preview(step, {})  # 旧接口仍按原免预演依据；隔离的正式参数在 send_change 内预演
            if removal:
                step["result"]["removed"] = before  # 删了就读不到了，随“已发出”一起落盘；没发出的不记
            if self.send_change(step, requests):
                return self.note_intervention(step)

    def send_change(self, step: dict[str, Any], requests: list[tuple[str, dict[str, Any]]]) -> bool:
        for path, params in requests:
            if not self.is_definition_tool_route(path):
                continue
            mode = self.definition_route_mode(path)
            if mode == "zero_only":
                self.native_zero_definition_baseline(path)
            elif mode == "scoped":
                if len(requests) != 1 or path != step["route"]:
                    raise Halt("ORDER_SCOPE_DEFINITIONS", {"route": path, "reason": "组合变更没有单一已批准的隔离预演入口"})
                approved = self.preview(step, params)
                return self.send(step, {**params, **({"allowDemolish": True} if approved else {})})
        result = step["result"]
        result.pop("response", None)
        result.update(sent_revision=self.order["revision"], sent_at=now_iso(), sent_frame=self.clock)
        step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed, refused = True, None
        for i, (path, params) in enumerate(requests):
            try:
                status, body = self.bridge.call("POST", path, params)
            except bridge_guard.BridgeTransportError as exc:
                result["response"], confirmed = {"error": exc.code, "detail": str(exc)}, False
                break
            except bridge_guard.BridgeGuardError:
                if not i:
                    self.not_sent(step)
                raise
            result["response"] = {"status": status, "body": body}
            if not 200 <= status < 300:
                confirmed, refused = False, result["response"] if 400 <= status < 500 else None
                break
        self.sent += 1
        if self.settle(step, confirmed):
            return True
        if refused:  # 明确拒绝（余额不足、未解锁等），重发结果一样
            raise Halt("TILES_REFUSED" if step["expect"]["kind"] == "tiles" else "REQUEST_REFUSED", refused)
        return False

    def cooldown_category(self, step: dict[str, Any]) -> str | None:
        """这一步按哪类干预查冷却期、登记干预；None 不查。本工单新建线路的首次设置是建线的一部分。"""
        expect = step["expect"]
        if expect["kind"] == "line_removed":
            return "transit_grade"
        if expect["kind"] == "setting":
            return "tax_fare" if expect["setting"] in ("tax", "resource_tax", "fee") else None
        if expect["kind"] == "line_setting" and not self.site.built_here(step):
            return "tax_fare" if expect["setting"] == "fare" else "transit_grade"
        return None

    def note_intervention(self, step: dict[str, Any]) -> None:
        expect, result, category = step["expect"], step["result"], self.cooldown_category(step)
        if not category:
            return
        if expect["kind"] == "line_removed":
            text = f"{category}:删除 {expect['type']} 线 {expect['name']}"
        elif expect["kind"] == "setting":
            text = f"{category}:{expect['setting']} {expect['key']} {result.get('before')}→{expect['value']}"
        else:
            text = f"{category}:{expect['setting']} {expect['type']} 线 {expect['name']}→{expect['value']}"
        result["intervention"] = text
        self.interventions.append(text)
        self.save()

    def build(self, step: dict[str, Any]) -> None:
        if step["result"].get("parking_dispatched") and not step["result"].get("parking_readback"):
            raise Halt("PARKING_READBACK_UNVERIFIED", "停车场先前已发送但缺独立落地回读，禁止再次派发")
        if self.settled_elsewhere(step):
            return
        solid = step["expect"]["kind"] in ("net", "building", "extractor", "upgrade", "building_upgrade", *city_plan.ROADWORK_KINDS)
        if step["state"] in ("sent", "unknown"):
            if self.settle(step, confirmed=False):
                return self.note_zoned(step)
        else:
            found = self.site.find(step)
            if obstacle := self.site.facility_obstacle(step):
                raise obstacle
            if found == "built":
                if self.parking_step:
                    raise Halt("ORDER_SCOPE_WORK", "停车场已在场，本次没有发出正式施工")
                return self.done(step)
            if found == "missing":
                step.pop("was_built", None)
            if step["state"] == "failed":
                raise Halt("STEP_FAILED", {"attempts": step["attempts"], **step["result"]})
            if found == "deviated" and step["expect"]["kind"] == "building_upgrade":
                raise plan_buildings.elsewhere(step)
            if found == "deviated" and solid:
                raise Halt("DEVIATED", f"{step['op_id']} 的位置已有相近但不一致的道路或同名建筑，继续会重复建造；须先处理或改方案复批"
                           if step["expect"]["kind"] in ("net", "building", "extractor") else
                           f"{step['op_id']} 的现状线上是别的路、没有路，或原路段已并进更长的一段；重新采集核对后改方案复批")
        while True:
            if step["attempts"] >= MAX_ATTEMPTS and step["source"] not in self.held:  # 扣着的记扣留，不记超次
                step["state"] = "failed"
                self.save()
                raise Halt("RETRY_LIMIT", {"attempts": step["attempts"], **step["result"]})
            if self.spent():
                raise Halt("LIMIT_REACHED", "本次额度已用完，再次运行会从这一步继续")
            self.allow(step)
            if step["expect"]["kind"] in ("zone", "extractor"):  # 确定要发送时才查：已经建好的不拦，断掉后重发的也要查
                self.check_zoning(step)
            params = dict(step["params"])
            self.targets, self.unchanged = set(), False
            if step.get("resolve"):
                params.update(self.resolved(step))
            try:
                if self.preview(step, params):
                    params["allowDemolish"] = True
            except _Cleared:
                continue
            if self.unchanged:  # 桥确认这段路已经是要的样子
                self.mark_upgraded(step, params)
                if self.settle(step, confirmed=True):
                    return
            elif self.send(step, params):
                return self.note_zoned(step)

    def note_zoned(self, step: dict[str, Any]) -> None:
        if "zoned_over" in step["result"]:
            self.zoned.append(step)

    def resolved_approach(self, step: dict[str, Any]) -> dict[str, Any]:
        expect = step["expect"]
        node, legs = self.site.junction(expect["at"])
        road = _by_bearing(legs, expect["bearing"])
        if road is None:
            raise Halt("APPROACH_NOT_FOUND", f"现场 {expect['at']} 处方位角 {expect['bearing']:g} 没有进口路段，"
                                             f"{step['op_id']} 没有替换；核对这段路建成没有")
        entity = road["road"]
        # 路段从路口出发时翻转，让路口在终点一侧。
        return {"roads": f"{entity['index']}:{entity['version']}", "invert": road["startNode"] == node["node"]["index"]}

    def resolved_junction(self, step: dict[str, Any]) -> dict[str, Any]:
        expect = step["expect"]
        node, legs = self.site.junction(expect["at"])
        count = 0 if node is None else node.get("roadsConnected", len(legs))
        if count < max(3, expect["legs"]):
            raise Halt("JUNCTION_INCOMPLETE", f"{step['op_id']} 处现场只接了 {count} 条路，须 {max(3, expect['legs'])} 条；"
                                              "没有设置，先核对这些路建成没有")
        self.junction_dry = "approaches" in node
        params: dict[str, Any] = {"index": node["node"]["index"], "version": node["node"]["version"]}
        if "approaches" not in expect:
            return params
        if "approaches" not in node:
            raise Halt("JUNCTION_UNSUPPORTED", f"当前桥不支持禁转和斑马线，{step['op_id']} 没有做；换桥后再运行，或请市长手工设置")
        bans, walks = [], []
        for spec in expect["approaches"]:
            entry = _approach_entry(node, spec["bearing"])
            if entry is None:
                raise Halt("APPROACH_NOT_FOUND", f"现场路口在方位角 {spec['bearing']:g} 处没有进口路段，{step['op_id']} 没有设置")
            road = f"{entry['road']['index']}:{entry['road']['version']}"
            if spec.get("ban") is not None:
                bans += [f"{road}:{turn}" for turn in spec["ban"] or ["none"]]
            if spec.get("crosswalk"):
                walks.append(f"{road}:{spec['crosswalk']}")
        return {**params, **({"bans": ",".join(bans)} if bans else {}), **({"crosswalks": ",".join(walks)} if walks else {})}

    def resolved_roadwork(self, step: dict[str, Any]) -> dict[str, Any]:
        """按现场认出这一步还没做的路段：改建按朝向分批发，拆除一次一段。"""
        expect = step["expect"]
        todo = city_plan.roadwork_state(expect, self.site.cover_roads(expect))[2]
        if not todo:
            raise Halt("ROADWORK_TARGET_NOT_FOUND", f"{step['op_id']} 的现状线上没有认得出的 {expect['from_prefab']}，没有施工")
        if expect["kind"] == "roadwork_demolish":
            rework_run.before_net(self, step, [road for road, _ in todo])
            entity = todo[0][0]["road"]
            self.targets = {(entity["index"], entity["version"])}
            return dict(entity)
        strict = city_plan.direction_matters(expect["from_prefab"], expect["prefab"])
        group = ([t for t in todo if t[1] > 0] if strict else todo) or todo
        invert = strict and group[0][1] < 0
        group = group[:NET_REPLACE_MAX if expect["net"] == "track" else REPLACE_MAX]
        self.targets = {(r["road"]["index"], r["road"]["version"]) for r, _ in group}
        return {"nets" if expect["net"] == "track" else "roads":
                ";".join(f"{r['road']['index']}:{r['road']['version']}" for r, _ in group), "invert": invert}

    def resolved_upgrade(self, step: dict[str, Any]) -> dict[str, Any]:
        expect = step["expect"]
        edits = self.site.capable("roadUpgradeEdit")
        if not edits and (newer := [n for n in expect["upgrades"] if n in city_plan.UPGRADE_NAMES_NEW]):
            raise Halt("BRIDGE_UNSUPPORTED", f"现装桥不支持 {'、'.join(newer)}，{step['op_id']} 没有做；换桥后再运行")
        if expect.get("remove") and not edits:
            raise Halt("BRIDGE_UNSUPPORTED", f"现装桥拆不了道路升级件，{step['op_id']} 没有做；换带 roadUpgradeEdit 的桥后再运行")
        todo = self.site.upgrade_targets(step)[1]
        if not todo:
            raise Halt("UPGRADE_TARGET_NOT_FOUND", f"{step['op_id']} 的位置现场没有要升级的路，没有施工")
        road, sign = todo[0]
        names, side, mark = self.site.owed(step, road, sign)[0]
        if not edits:
            self.check_erase(step, road)
        elif not expect.get("remove") and (have := self.site.road_upgrades(road)) and (bad := _ineffective(have, names)):
            raise _not_effective(step, "没有施工", {"road": road["road"], "notInPrefabMask": bad})
        step["result"].pop("group", None)
        if not mark:
            return {**road["road"], "side": side}
        step["result"]["group"] = mark  # 后面分期扣掉了一部分，只发还归本步的
        return {**road["road"], "side": side, "remove" if expect.get("remove") else "upgrades": ",".join(names)}

    def check_erase(self, step: dict[str, Any], road: dict[str, Any]) -> None:
        """覆盖写会把这段路两端进口的禁转、斑马线抹掉。桥读得到时，本期不重设的就不发。"""
        redone = [tuple(s["expect"]["at"]) for s in self.order["steps"]
                  if s["expect"]["kind"] == "junction" and "approaches" in s["expect"]]
        for junction in self.site.graph(city_plan._road_points(road))["junctions"]:
            for entry in junction.get("approaches") or []:
                if (entry.get("road") == road["road"]
                        and (entry.get("ban") or entry.get("crosswalkSetting", "default") != "default")
                        and not any(dist(_xz(junction["position"]), at) <= city_plan.SNAP_M for at in redone)):
                    raise Halt("UPGRADE_WOULD_ERASE", {"op": step["op_id"], "road": road["road"],
                                                       "at": junction["position"], "approach": entry,
                                                       "message": "现装桥覆盖写会抹掉这个进口的禁转或斑马线设置，没有升级；"
                                                                  "本期加一条同一路口的 junctions 重设，或换带 roadUpgradeEdit 的桥"})

    def mark_upgraded(self, step: dict[str, Any], params: dict[str, Any]) -> None:
        key = f"{params['index']}:{params['version']}"
        if group := step["result"].get("group"):
            key = f"{key}|{group}"
        done = step["result"].get("done", [])
        step["result"]["done"] = done if key in done else [*done, key]

    def resolved_route(self, step: dict[str, Any]) -> dict[str, Any]:
        """航线接口只收实体号：外部连接按同类型、同客货取最近的站点，设施取它那座建筑（桥在建筑里找站点）。"""
        expect, found = step["expect"], []
        for stop in step["resolve"]["stops"]:
            at = tuple(stop["at"])
            if "prefab" in stop:
                near = self.site.buildings_at(at, stop["prefab"], stop["reach"])
            else:
                use = "cargo" if expect["cargo"] else "passenger"
                near = [s for s in self.bridge.read("/transit/stops", x=at[0], z=at[1], radius=city_plan.OUTSIDE_MATCH_M,
                                                    limit=500)["stops"]
                        if s.get("outsideConnection") and s.get("type") == expect["type"] and s.get(use)]
            if not near:
                raise Halt("ROUTE_STOP_NOT_FOUND", f"现场 {list(at)} 处没有 {stop.get('prefab') or '可用的外部连接'}，"
                                                   f"{step['op_id']} 没有建线")
            entity = min(near, key=lambda item: dist(_xz(item["position"]), at))["entity"]
            found.append(f"{entity['index']}:{entity['version']}")
        return {"stops": ";".join(found)}

    def resolved_building(self, step: dict[str, Any]) -> dict[str, Any]:
        expect = step["expect"]
        found = self.site.buildings_at(expect["at"], expect["prefab"], DEMOLISH_MATCH_M)
        if not found:
            raise Halt("DEZONE_TARGET_NOT_FOUND", f"现场 {expect['at']} 没有 {expect['prefab']}，{step['op_id']} 没有拆")
        rework_run.check_historical(self.site, found[0])
        entity = found[0]["entity"]
        self.targets = {(entity["index"], entity["version"])}
        return dict(entity)

    def resolved_dezone(self, step: dict[str, Any]) -> dict[str, Any]:
        """退区是整框清：框里有清单外的区划就不发。"""
        expect = step["expect"]
        data = self.bridge.read("/city/zoning/cells")
        listed = {name.casefold() for name in expect["from"]}
        other = sorted({str(data["zones"][zone]) for x, z, zone, _ in data["cells"]
                        if zone >= 0 and _inside(x, z, expect["rect"]) and str(data["zones"][zone]).casefold() not in listed})
        if other:
            raise Halt("DEZONE_MISMATCH", f"{step['op_id']} 框内还有 {'、'.join(other)}，不在 from 里，没有退区；缩小框或把它写进 from")
        return {}

    def resolved(self, step: dict[str, Any]) -> dict[str, Any]:
        """要看现场才知道的参数。"""
        kind = step["resolve"]["kind"]
        if kind == "building_host":
            return plan_buildings.resolve_host(self, step)
        if kind == "capability":
            if not self.site.capable(step["resolve"]["name"]):
                raise Halt("BRIDGE_UNSUPPORTED", f"现装桥建不了客运 {step['expect']['type']} 线，{step['op_id']} 没有建；"
                                                 "换带 transitShipFerry 的桥后再运行")
            return {}
        if kind == "route_stops":
            return self.resolved_route(step)
        if kind == "building":
            return self.resolved_building(step)
        if kind == "removal":
            return rework_run.resolve(self, step)
        if kind == "dezone":
            return self.resolved_dezone(step)
        if kind == "cover":
            return self.resolved_upgrade(step) if step["expect"]["kind"] == "upgrade" else self.resolved_roadwork(step)
        if kind == "approach":
            return self.resolved_approach(step)
        if kind == "junction":
            return self.resolved_junction(step)
        if kind == "lot_road":
            return self.site.lot_road(step)
        if kind == "extractor":
            found = [area["owner"] for gap, area in self.site.lot_areas(step["expect"])
                     if gap <= city_plan.EXTRACTOR_TOLERANCE_M and not area["owner"].get("broken")]
            if not found:
                raise Halt("EXTRACTOR_NOT_FOUND", f"现场找不到 {step['source']} 的占位建筑和它的开采区，没有重画；"
                                                  "先建成放置那一步")
            return {"building": f"{found[0]['index']}:{found[0]['version']}"}
        entity = self.site.district(step["resolve"]["polygon"])
        if entity is None:
            raise Halt("DISTRICT_NOT_FOUND", "现场找不到这个分区，无法设置政策")
        return {key: entity[key] for key in step["resolve"]["into"]}

    def inspect_demolition(self, preview: dict[str, Any], steps: list[dict[str, Any]],
                           pieces: Iterable[dict[str, Any]] = (), *, classified: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """认出预演要拆的每个对象，拆到不许拆的当场停。返回待记账条目，确定发送时才写进工单。"""
        objects, temps = _demolished(preview, pieces)
        if temps:
            steps[0]["result"].setdefault("preview", {})["deleted_temp"] = temps
        records = [] if classified is None else classified
        for item in objects:
            prefab = item.get("prefab")
            try:
                at = _xz(item["position"])
            except (TypeError, KeyError, ValueError):
                at = None
            if not prefab or at is None:
                raise Halt("DEMOLISH_UNREADABLE", {"item": item, "message": "读不出要拆的是什么或在哪里，没有施工"})
            record = {"op": self.nearest(steps, at), "prefab": prefab, "at": [round(at[0], 2), round(at[1], 2)],
                      "entity": {key: item[key] for key in ("index", "version") if key in item}}
            if city_plan.is_protected(prefab):
                raise Halt("DEMOLISH_PROTECTED", {**record, "message": "会拆到地图自带的遗迹或地标，拆了还不回去；没有施工，须改线"})
            target = (item.get("index"), item.get("version")) in self.targets
            if item.get("building"):
                if classified is not None:
                    self.identify_building(record, item, exact_entity=True)
                else:
                    self.identify_building(record, item)
            elif target:
                record["kind"] = "expressway" if city_plan._is_expressway(prefab) else "road"
            else:
                self.identify_net(record)
            # 自长建筑、本来就要改掉的，和永久改动连带拆到的一般设施，记账但不用还回去。
            permanent = steps[0]["expect"]["kind"] in PERMANENT_KINDS
            if permanent and not target and record.get("line"):  # 整段在本方案要拆的线上的别的路段，也不用还
                gone = _Lines(city_plan.demolished_lines(self.plan, self.order["phase"]))
                target = all(gone.gap(tuple(p)) <= MID_TOLERANCE_M for p in record["line"])
            if target or record["kind"] == "growable" or permanent and record["kind"] == "facility":
                record["removed"] = True
            records.append(record)
        rework_run.check_ring(steps, records, Halt)
        rework_run.check_moving(self, records)
        return records

    @staticmethod
    def nearest(steps: list[dict[str, Any]], at: city_plan.Point) -> str:
        return (steps[0] if len(steps) == 1 else min(steps, key=lambda s: city_plan._nearest(
            city_plan._polyline(_path(s)), at)[0]))["op_id"]

    def clearable(self, info: dict[str, Any], steps: list[dict[str, Any]],
                  pieces: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
        """挡路的全是自长建筑时返回要拆的清单；有一项是设施、受保护、认不出，或清单不全，返回空，一栋都不拆。只读和预演。

        预演是因为要拆楼才没过、又决定不拆时，原因记在 kept 里，停工说明带出来。
        """
        pieces = list(pieces)
        ops = tuple(s["op_id"] for s in steps)
        if ops in self.cleared or any(s["expect"]["kind"] in ("zone", "dezone") for s in steps):
            return []
        self.kept.pop(ops, None)
        errors = [e for part in (info, *pieces) for e in [*(part.get("errors") or []), *(part.get("batchErrors") or [])]]
        types = [e.get("type") if isinstance(e, dict) else repr(e) for e in errors]

        def keep(why: str) -> list[dict[str, Any]]:
            if "WouldDemolishBuildings" in types:
                self.kept[ops] = f"挡路的楼一栋没拆：{why}。"
            return []
        if self.summary.get("build_allowed") is not True and not all(
                _is_traffic_fix(self.summary, step, self.gap_approval) for step in steps):
            return keep("体检有严重问题，补缺口不含拆改")
        for part in (info, *pieces):
            if part.get("problems"):
                return keep(f"预演另有问题 {part['problems']}")
            if (part.get("errorCount") or 0) > len(part.get("errors") or []) + len(part.get("batchErrors") or []):
                return keep("预演的错误清单不全")
        if others := [t for t in types if t != "WouldDemolishBuildings"]:
            return keep(f"预演另有错误 {', '.join(map(str, others))}")
        if info.get("verdict") == "blocked" and not errors:
            return []
        try:
            blocking = _demolished({"willDemolish": info.get("willDemolish")}, pieces)[0]
            # 预演还会删掉的别的建筑同样要认得出，不能拆完自长建筑才发现动到设施。
            listed = [*blocking, *(item for item in _demolished(info)[0] if item.get("building"))]
        except Halt:
            return keep("要拆的清单不全")
        if not blocking or any(type(e.get("count")) is int and e["count"] > len(blocking) for e in errors):
            return keep("要拆的清单不全")
        records: dict[tuple[Any, Any], dict[str, Any]] = {}
        for item in listed:
            try:
                at, prefab, key = _xz(item["position"]), item["prefab"], (item["index"], item["version"])
            except (TypeError, KeyError, ValueError):
                return keep(f"清单里有一项读不出是什么或在哪里：{item}")
            where = f"{prefab}（{at[0]:.0f}, {at[1]:.0f}）"
            if item.get("building") is not True:
                return keep(f"清单里的 {where}不是建筑")
            entity = {"index": key[0], "version": key[1]}
            found = next((b for b in self.site.buildings_at(at, prefab, BUILDING_NEAR_M) if b.get("entity") == entity), None)
            if found is None:
                return keep(f"{where}现场读不到，认不出种类")
            if not city_plan.is_growable(prefab, found.get("kind")):
                return keep(f"{where}不是自长建筑（现场种类 {found.get('kind')}），按设施对待")
            rework_run.check_historical(self.site, found)
            records[key] = {"op": self.nearest(steps, at), "prefab": prefab, "at": [round(at[0], 2), round(at[1], 2)],
                            "entity": entity, "kind": "growable",
                            **({"households": found["households"]} if type(found.get("households")) is int else {})}
        for record in records.values():  # 全部预演过了才动手，免得拆到一半发现有一栋会带倒别的
            status, body = self.dry_call("/build/preview/demolish", dict(record["entity"]))
            verdict = body.get("verdict") if isinstance(body, dict) else None
            if status != 200 or verdict not in ("pass", "needs_approval"):
                return keep(f"{record['prefab']} 的拆除预演没有通过（状态 {status}，结论 {verdict}）")
            try:
                also = _demolished(body)[0]
            except Halt:
                return keep(f"{record['prefab']} 的拆除预演清单不全")
            if dragged := [item for item in also if (item.get("index"), item.get("version")) not in records]:
                return keep(f"拆 {record['prefab']} 会连带带倒 {', '.join(str(item.get('prefab')) for item in dragged[:3])}")
        return list(records.values())

    def tear_down(self, records: list[dict[str, Any]], steps: list[dict[str, Any]]) -> None:
        """逐栋拆掉挡路的自长建筑，拆完由调用方重新预演。额度用完就停，续办时重新预演只剩还在的那几栋。"""
        self.note_before()
        booked = self.order.setdefault("removed", [])
        for i, record in enumerate(records):
            if i and self.spent():
                raise Halt("LIMIT_REACHED", f"正在拆挡路的自长建筑，拆了 {i}/{len(records)} 栋；再次运行会接着拆，再重新预演")
            params = {**record["entity"], "allowDemolish": True}
            route = "/build/demolish"
            mode = self.definition_route_mode(route)
            definition = None
            if mode == "zero_only":
                self.native_zero_definition_baseline(route)
            if mode == "scoped":
                import order_scope

                owner = next(step for step in steps if step["op_id"] == record["op"])
                self.placement_definition = None
                self.prepare_placement_definition(owner, params, route=route)
                status, body = self.dry_call("/build/preview/demolish", params)
                self.verify_placement_definition(status, body)
                definition = self.placement_definition
                changed = _demolished(body)[0] if status == 200 and isinstance(body, dict) else []
                if (definition is None or "preview_verified" not in definition or not changed
                        or any(item.get("index") != record["entity"]["index"] or item.get("version") != record["entity"]["version"]
                               for item in changed)):
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "保全定义的拆除预演未逐项限定在原批准自长实体")
                try:
                    params = {**params, **order_scope.definition_apply_param(definition, self.bridge.read)}
                except order_scope.ScopeRejected as exc:
                    raise Halt(exc.code, exc.reason) from exc
            booked[:] = [r for r in booked if _record_key(r) != _record_key(record)]
            booked.append({**record, "unconfirmed": True})  # 发送前落盘，断在中途由 settle_clearing 按现场认定
            if definition is not None:
                booked[-1]["placement_definition_baseline"] = definition["preview_verified"]
            for attempt in range(1, MAX_ATTEMPTS + 1):
                self.save()
                try:
                    status, body = self.bridge.call("POST", route, params)
                    reply: Any = {"status": status, "body": body}
                except bridge_guard.BridgeTransportError as exc:
                    status, reply = 0, {"error": exc.code, "detail": str(exc)}
                self.sent += 1
                if not self.tools_idle():
                    raise Halt("STEP_UNKNOWN", {"why": "拆自长建筑后桥工具一直没有空闲", "building": record, "response": reply})
                if definition is not None:
                    import order_scope

                    booked[-1]["response"] = reply
                    self.save()
                    try:
                        if not 200 <= status < 300:
                            raise Halt("ORDER_SCOPE_DEFINITIONS", "自长拆除未获原生确认")
                        booked[-1]["placement_definition_readback"] = order_scope.retest_definition_apply(definition, body, self.bridge.read)
                        if self.standing(record, strict=True):
                            raise Halt("ORDER_SCOPE_APPLY_EVIDENCE", "原版本化自长建筑仍在")
                    except (Halt, order_scope.ScopeRejected) as exc:
                        self.save()
                        raise Halt("STEP_UNKNOWN", {"why": exc.reason, "building": record, "response": reply}) from exc
                    break
                if not self.standing(record):
                    break
                if 200 <= status < 300 or attempt == MAX_ATTEMPTS:
                    booked.pop()
                    self.save()
                    raise Halt("GROWABLE_NOT_DEMOLISHED", {"op": record["op"], "building": record, "response": reply, "message": (
                        f"挡路的自长建筑没拆掉，拆了 {i}/{len(records)} 栋；路或设施还没有施工，请到游戏里看这一栋")})
            booked[-1].pop("unconfirmed")
            self.demolished.append(record)
        for step in steps:
            step["result"]["cleared_growables"] = sum(r["op"] == step["op_id"] for r in records)
        self.cleared.add(tuple(s["op_id"] for s in steps))
        self.save()

    def standing(self, record: dict[str, Any], *, strict: bool = False) -> bool:
        """这栋楼还在不在。只认实体号：自长建筑升级后预制件名会变。"""
        at = record["at"]
        near = self.bridge.read("/city/buildings/near", x=at[0], z=at[1], radius=math.ceil(BUILDING_NEAR_M), limit=300)
        if strict and (type(near.get("matched")) is not int or not isinstance(near.get("buildings"), list)
                       or len(near["buildings"]) != near["matched"]):
            raise Halt("ORDER_SCOPE_APPLY_EVIDENCE", "原生近处建筑列表不完整，不能证明此版本已移除")
        return any(b.get("entity") == record["entity"] for b in near["buildings"])

    def settle_clearing(self) -> None:
        """上次断在拆自长建筑的请求上：现场已经没有的算拆了，还在的撤掉记账，由重新预演决定。"""
        waiting = [r for r in self.order.get("removed", []) if r.get("unconfirmed")]
        if not waiting:
            return
        if not self.tools_idle():
            raise Halt("STEP_UNKNOWN", {"why": "桥工具一直没有空闲，看不出上次那栋自长建筑拆掉没有", "buildings": waiting})
        for record in waiting:
            if record.get("placement_definition_baseline") and not record.get("placement_definition_readback"):
                raise Halt("STEP_UNKNOWN", {"why": "自长建筑拆除缺原生隔离回执，禁止重发", "building": record})
            if self.standing(record):
                self.order["removed"].remove(record)
            else:
                del record["unconfirmed"]
                self.demolished.append(record)
        self.save()

    def still_blocked(self, steps: list[dict[str, Any]]) -> str:
        """停工原因里关于自长建筑的那句：拆过一轮仍被挡，或为什么一栋没拆。"""
        ops = tuple(s["op_id"] for s in steps)
        if ops not in self.cleared:
            return self.kept.get(ops, "")
        count = sum(s["result"].get("cleared_growables", 0) for s in steps)
        return f"已先拆掉挡路的自长建筑 {count} 栋，重新预演仍不过，没有再拆。"

    def identify_building(self, record: dict[str, Any], item: dict[str, Any], *, exact_entity: bool = False) -> None:
        prefab, at = record["prefab"], tuple(record["at"])
        found = self.site.buildings_at(at, prefab, BUILDING_NEAR_M)
        if exact_entity:
            ref = sc.voltage_edge_key(record.get("entity"))
            matches = [b for b in found if ref is not None and sc.voltage_edge_key(b.get("entity")) == ref]
            if len(matches) != 1:
                raise Halt("DEMOLISH_UNREADABLE", {**record, "message": "没有读回唯一同版本的受影响建筑；没有建拆"})
            info = matches[0]
            for placement in self.site.buildings:
                prior = placement["expect"]
                if not _was_sent(placement) or prior.get("prefab") != prefab:
                    continue
                placed_at = placement["result"].get("placed_at")
                if dist(at, tuple(placed_at if placed_at is not None else prior["at"])) <= (1.0 if placed_at else _tolerance(prior)):
                    raise Halt("DEMOLISH_PROTECTED", {**record, "placed_by": placement["op_id"],
                                                     "message": "原工单已登记人工放置此建筑，不能按自长建筑拆除"})
        else:
            info = next((b for b in found if (b.get("entity") or {}).get("index") == item.get("index")),
                        found[0] if found else {})
        if "facingDegrees" in info:
            record["rotation"] = info["facingDegrees"]
        if type(info.get("households")) is int:
            record["households"] = info["households"]
        # The scoped path still has to reconcile the bridge's versioned native
        # prefab and instance protections before a formal placement can send.
        grown = info.get("kind") in city_plan.GROWABLE_KINDS if exact_entity else city_plan.is_growable(prefab, info.get("kind"))
        if grown:
            rework_run.check_historical(self.site, record)
            record["kind"] = "growable"
        elif info.get("kind") in city_plan.GROWABLE_KINDS and info["kind"] != "industrial":
            # 住宅、商业、办公类却不带地块尺寸：是标志性建筑，名字里不一定有字样（如 CN_SkylinePalace）。工业类还有开采区主楼。
            raise Halt("DEMOLISH_PROTECTED", {**record, "message": "会拆到标志性建筑，拆了不一定放得回来；没有施工，须改线"})
        elif not _is_critical(prefab):
            record["kind"] = "facility"
        else:
            try:
                status, body = self.bridge.call("GET", "/prefabs/info", {"name": prefab})
            except bridge_guard.BridgeTransportError as exc:
                raise Halt("BRIDGE_READ_FAILED", {"path": "/prefabs/info", "error": str(exc)}) from exc
            if status == 404:
                raise Halt("DEMOLISH_UNREPLAYABLE", {**record, "message": "会拆到关键设施，而它的预制件查不到，没法重放；没有施工"})
            if status != 200:
                raise Halt("BRIDGE_READ_FAILED", {"path": "/prefabs/info", "status": status, "body": body})
            record.update(kind="critical", nearby=len(self.site.buildings_at(at, prefab, REPLAY_RADIUS_M)))

    def identify_net(self, record: dict[str, Any]) -> None:
        """按实体编号在路网图里找到要删的那段，记下线形和周边原有的平交口；不是路段的只列出。"""
        at, entity = tuple(record["at"]), record["entity"]
        for query in ({}, {"query": record["prefab"]}):
            graph = self.site.graph([at], **query)
            match = next((r for r in graph["roads"] if r["road"] == entity), None)
            if match or graph["complete"]:
                break
        if match is None:
            if not graph["complete"]:
                raise Halt("DEMOLISH_UNREADABLE", {**record, "message": "周边路段超过桥单次返回上限，读不出要删的这段路"})
            record["kind"] = "other"
            return
        line = city_plan._road_points(match)
        record["line"] = [[round(x, 2), round(z, 2)] for x, z in line]
        if match.get("flowPercent") is None:
            record["kind"] = "net"
            return
        record["kind"] = "expressway" if city_plan._is_expressway(record["prefab"]) else "road"
        record["at_grade"] = _at_grade(self.site.around(line))

    def auto_demolition(self, preview: dict[str, Any], records: list[dict[str, Any]]) -> bool:
        """needs_approval 里只有道路和建筑时，按同一条拆除规则放行（两种停工情形认对象时已经停了），管线和其他对象仍走批准。

        没拆任何建筑却改了有建筑的分区格子，也仍要请示；划区另按 _only_occupied 放行。
        """
        buildings = ("growable", "facility", "critical")
        if not records or any(r["kind"] not in ("expressway", "road", *buildings) for r in records):
            return False
        return (preview.get("zoning") or {}).get("occupiedCells") == 0 or any(r["kind"] in buildings for r in records)

    def zone_over(self, step: dict[str, Any], taken: int) -> dict[str, Any]:
        """改划有占用格的框：数出游戏随后会清掉的自长建筑，列出别的建筑。只为回执报数，读不到也不停工。

        放行依据是游戏程序：分区格变了以后，ZoneCheckSystem 只把分区不符的自长建筑标成待拆，CondemnedBuildingSystem 再按概率删；
        标志性建筑（PlaceableZonedBuildingData）和没有 SpawnableBuildingData 的设施、地标、电杆都不检查。未实机验证。
        """
        rect, wanted = step["expect"]["rect"], step["expect"]["zone"].casefold()
        x0, z0, x1, z1 = rect
        over: dict[str, Any] = {"occupied_cells": taken}
        try:
            near = self.bridge.read("/city/buildings/near", x=(x0 + x1) / 2, z=(z0 + z1) / 2, limit=300,
                                    radius=math.ceil(math.hypot(x1 - x0, z1 - z0) / 2 + ZONE_LOT_REACH_M))
            listed = [(b, cells) for b in near["buildings"]
                      if (cells := [p for p in _lot_cells(b) if _inside(*p, rect)])]
            short = near["matched"] - len(near["buildings"])
        except Halt as halt:
            return {**over, "uncounted": f"周边建筑读取失败：{halt.reason}"}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            return {**over, "uncounted": f"周边建筑清单读不懂：{exc!r}"}
        names, grid = self.site.cells["zones"], self.site.cells["cells"]
        ground = [(x, z, str(names[zone]).casefold() if zone >= 0 else None) for x, z, zone, _ in grid if _inside(x, z, rect)]
        growables, safe, unknown = [], [], []
        for b, cells in listed:
            prefab, at = b.get("prefab"), _xz(b["position"])
            where = f"{prefab or '读不出名字的建筑'}（{at[0]:.0f}, {at[1]:.0f}）"
            if city_plan.is_growable(prefab, b.get("kind")):
                now = {zone for x, z, zone in ground if any(max(abs(x - p), abs(z - q)) < city_plan.CELL_M / 2 for p, q in cells)}
                if not now:
                    unknown.append(where)
                elif now != {wanted}:
                    growables.append({"op": step["op_id"], "kind": "growable", "prefab": prefab,
                                      "at": [round(at[0], 2), round(at[1], 2)], "entity": b.get("entity"),
                                      **({"households": b["households"]} if type(b.get("households")) is int else {})})
            elif prefab and (city_plan.is_protected(prefab) or b.get("kind") not in (None, *city_plan.GROWABLE_KINDS)):
                safe.append(where)
            else:
                unknown.append(where)
        if short > 0:
            over["uncounted"] = f"周边建筑清单被截断，少 {short} 栋"
        else:
            over["growables"] = growables
        return {**over, **({"unaffected": safe} if safe else {}), **({"unknown": unknown} if unknown else {})}

    def note_before(self) -> None:
        """动手拆之前记下道路外部连接和公交线路，恢复运行前核对有没有断。前面分期带来的基数从此也算本期的。"""
        self.order.pop("inherited_before", None)
        if "outside_before" not in self.order:
            self.order["outside_before"] = _road_outside(self.bridge)
        if "lines_before" not in self.order:
            self.order["lines_before"] = _transit_lines(self.bridge)

    def note_demolished(self) -> None:
        """发送前记账。第一次记账时连同开工前的道路外部连接和公交线路一起记下。"""
        records, self.pending = self.pending, []
        if not records:
            return
        groups: dict[str, list[dict[str, Any]]] = {"restore": [], "removed": []}
        for record in records:
            groups["removed" if record.pop("removed", False) else "restore"].append(record)
        if groups["restore"] or any(r["kind"] == "growable" for r in groups["removed"]):
            self.note_before()
        for name, group in groups.items():
            if group:
                listed = self.order.setdefault(name, [])
                now = {_record_key(record) for record in group}
                for record in listed:
                    if _record_key(record) in now:  # 前面带来的这一条，本期又拆了
                        record.pop("inherited", None)
                have = {_record_key(record) for record in listed}
                fresh = [record for record in group if _record_key(record) not in have]
                listed.extend(fresh)
                self.demolished.extend(fresh)
        self.save()

    def check_warnings(self, info: dict[str, Any], steps: list[dict[str, Any]], path: str, *, reconciled: bool = False) -> None:
        listed = info.get("warnings") or []
        refused: dict[str, list[Any]] = defaultdict(list)
        for warning in listed:
            if not isinstance(warning, dict) or warning.get("type") not in BLOCKING_WARNINGS:
                continue
            step, position = steps[0], warning.get("position")
            if len(steps) > 1 and position:
                step = min(steps, key=lambda s: city_plan._nearest(city_plan._polyline(_path(s)), _xz(position))[0])
            if warning["type"] not in (step.get("accept_warnings") or []):
                refused[step["op_id"]].append(warning)
        if refused or (not reconciled and info.get("warningCount", 0) > len(listed)):
            raise Halt("PREVIEW_WARNING", {"path": path, "by_step": refused, "warningCount": info.get("warningCount"), "message": (
                "预演能建，但建了接不上路或取不到水，没有施工。改方案复批；核实过可以接受的，在工单该步骤里写 "
                "accept_warnings（警告码列表）。警告超过回执能列出的上限时须拆小")})

    def preview(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """通过才返回；返回 True 表示要带上 allowDemolish。"""
        self.pending = []
        self.placement_definition = None
        self.last_definition_preview = None
        route = step["route"]
        definition_route = self.is_definition_tool_route(route)
        if definition_route:
            self.prepare_placement_definition(step, params)
        if step["expect"]["kind"] in plan_buildings.DRY_KINDS:
            return False  # 这几个接口自带 dryRun，prepare 里已经让桥判过
        if step["route"] == city_plan.EXTRACTOR_ROUTE:
            return self.preview_lot(step, params)
        if step["expect"]["kind"] == "junction":
            return self.preview_junction(step, params)
        if step["expect"]["kind"] == "removal":
            permission = rework_run.preview(self, step, params)
            if self.placement_definition is not None:
                receipt = self.last_definition_preview
                if receipt is None or receipt[0] != "/build/preview/demolish":
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "未取得批准拆除步骤的原生隔离预演")
                self.verify_placement_definition(receipt[1], receipt[2])
            return permission
        path = _preview_path(step)
        if path:
            ordinary_place = path == "/build/preview/place" and step["route"] == "/build/place" and step["expect"]["kind"] == "building"
            if self.park_scope and self.park_scope["report"]["step"] == step["op_id"]:
                return self.preview_scoped_park(step, path, params)
            status, body = self.dry_call(path, params)
            if status == 409 and self.placement_definition and route in ("/build/place", "/build/place/roadside", "/build/place/shoreline"):
                import order_scope

                stage = self.placement_definition
                if order_scope.definition_evidence.supports_construction_scope(stage.get("handshake")):
                    failure = self.construction_preview_refusal(body, stage)
                    step["result"]["construction_preview_refusal"] = {"http_status": status, "response": order_scope._bounded_diagnostic(body),
                                                                      "native_failure": failure}
                    self.save()
                    raise Halt("ORDER_SCOPE_PREVIEW", {"http_status": status, "native_failure": failure})
            if step["expect"]["kind"] == "upgrade" and _unchanged(status, body):
                self.unchanged = True
                return False
            if definition_route:
                self.verify_placement_definition(status, body)
            construction = (self.placement_definition or {}).get("construction_scope")
            four_check_facility = construction is not None and "roadTopology" in construction and step["expect"]["kind"] == "building"
            if ordinary_place or four_check_facility:
                import order_scope

                # A separately approved demolition keeps its established path.
                existing_effects = order_scope.placement_has_existing_effects(body, construction=construction)
                protected_scope = existing_effects and (four_check_facility or not _demolition_approved(step, body))
                if protected_scope:
                    if body.get("verdict") == "blocked":
                        raise Halt("PREVIEW_BLOCKED", {"path": path, "http_status": status,
                                   "message": "原生设施预演未证实可放置，不能先单独清除影响对象",
                                   "preview": order_scope._bounded_diagnostic(body)})
                    if not four_check_facility and not isinstance(body.get("buildingPreviewImpact"), dict):
                        raise Halt("ORDER_SCOPE_NATIVE_IMPACT", {"path": path, "http_status": status,
                                   "message": "无单独拆改批准，且桥未返回逐个已有实体的原生保护证据，不能发送拆除许可",
                                   "preview": order_scope._bounded_diagnostic(body)})
                    try:
                        self.park_scope = order_scope.ordinary_placement_scope(
                            self.order, step, getattr(self, "placement_scene", None), self.bridge.read)
                    except order_scope.ScopeRejected as exc:
                        raise Halt(exc.code, {"reason": exc.reason, "http_status": status,
                                             "preview": order_scope._bounded_diagnostic(body)}) from exc
                    return self.preview_scoped_park(step, path, params, received=(status, body))
            if self.parking_step or not _no_preview(status, body):
                return self.judge(step, path, status, body)
        if path and step["route"].startswith("/build/") and self.summary.get("build_allowed") is not True:
            raise Halt("PREVIEW_UNAVAILABLE", "体检有严重问题时，补缺口和治堵都须先预演；当前桥没有真预演，可能直接拆掉现有建筑，须换桥或人工接管")
        if step["expect"]["kind"] == "dezone":  # 框里有没有建筑只有预演看得出
            raise Halt("PREVIEW_UNAVAILABLE", "退区须先预演核对框里有没有建筑；当前桥没有 /build/preview/zone，须换桥或人工退区")
        return self.unpreviewed(step)

    def uses_placement_definitions(self, *, require_known_version: bool = False) -> bool:
        import definition_evidence

        if self.placement_bridge is None:
            self.placement_bridge = self.bridge.read("/ping")
        version = self.placement_bridge.get("version")
        if require_known_version and (not isinstance(version, str) or not version.strip()):
            raise Halt("ORDER_SCOPE_DEFINITIONS", "未核到当前分区桥版本，不能回退到旧写入路径")
        reported = self.placement_bridge.get("capabilities")
        if reported is not None and not isinstance(reported, list):
            raise Halt("ORDER_SCOPE_DEFINITIONS", "当前桥能力声明格式不明，不能回退到旧写入路径")
        capabilities = reported if isinstance(reported, list) else []
        declared = any(cap in capabilities for cap in (*definition_evidence.CAPABILITIES, *_DEFINITION_TOOL_GROUP.values()))
        scoped_report = (self.park_scope or {}).get("report") or {}
        frozen_fields = (scoped_report.get("bridge_version"), self.frozen_placement_bridge)
        if ((declared or any(value in definition_evidence.BRIDGE_VERSIONS for value in (version, *frozen_fields)))
                and any(frozen and version != frozen for frozen in frozen_fields)):
            raise Halt("ORDER_SCOPE_DEFINITIONS", "当前桥握手与本单冻结的原生事实版本不一致")
        if version not in definition_evidence.BRIDGE_VERSIONS:
            if declared:
                raise Halt("ORDER_SCOPE_DEFINITIONS", "定义所有权能力与桥版本不一致")
            if (isinstance(version, str) and version.startswith("0.9.0-searoc.")
                    and version not in tuple(f"0.9.0-searoc.{n}" for n in range(1, 15))):
                raise Halt("ORDER_SCOPE_DEFINITIONS", "未识别的桥版本不能回退到旧写入路径")
            return False
        if not definition_evidence.supports_definitions(self.placement_bridge):
            raise Halt("ORDER_SCOPE_DEFINITIONS", "当前桥未声明本版原生定义所有权复核能力")
        return True

    @functools.cached_property
    def frozen_placement_bridge(self) -> str | None:
        source = self.summary.get("input")
        if not isinstance(source, str) or not Path(source).is_file():
            return None
        try:
            snapshot = load_json(source)
            facts = snapshot.get(sc.CITY_FACTS_BLOCK) or {}
            frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
            version = facts.get("bridgeVersion")
            if type(frame) is int and facts.get("frameIndex") == frame and isinstance(version, str) and version:
                identity, expected = identity_of(snapshot), identity_of(self.order)
                if all(identity.get(k) == expected.get(k) for k in ("save_id", "synthetic", "revision")):
                    return version
        except (AttributeError, OSError, TypeError, ValueError):
            return None
        return None

    @functools.cached_property
    def construction_frontage_snapshot(self) -> dict | None:
        source = self.summary.get("input")
        if not isinstance(source, str) or not source:
            return None
        try:
            snapshot = load_json(source)
            actual, expected = identity_of(snapshot), identity_of(self.order)
            if (all(actual[key] == expected[key] for key in ("save_id", "run_id", "revision", "synthetic"))
                    and city_plan._snapshot_sha256(snapshot) == self.order.get("snapshot_sha256")):
                return snapshot
        except (AttributeError, OSError, TypeError, ValueError):
            pass  # No trusted frontage exception. A placement with no new attachment retains its usual scope checks.
        return None

    @staticmethod
    def is_definition_tool_route(route: Any) -> bool:
        return isinstance(route, str) and (route.startswith("/build/") or route in _DEFINITION_TOOL_GROUP)

    def definition_route_mode(self, route: str) -> str | None:
        if not self.uses_placement_definitions(require_known_version=route in ("/build/zone", "/build/place/shoreline")):
            return None
        if route in _DEFINITION_CORE_ROUTES or _DEFINITION_TOOL_GROUP.get(route) in self.placement_bridge["capabilities"]:
            return "scoped"
        return "zero_only"

    def native_zero_definition_baseline(self, route: str) -> None:
        import order_scope

        scene = local_traffic_observe._scene(_game_state(self.bridge, self.order))
        try:
            baseline = order_scope.placement_definition_baseline(self.bridge.read, scene, handshake=self.placement_bridge)
        except order_scope.ScopeRejected as exc:
            raise Halt(exc.code, exc.reason) from exc
        if baseline["count"] != 0 or baseline.get("isolationVariant") is not None:
            raise Halt("ORDER_SCOPE_DEFINITIONS", {"route": route, "count": baseline["count"],
                       "reason": "当前桥未声明此路由支持原生隔离，只有同场真零定义才能走原入口"})

    def prepare_placement_definition(self, step: dict[str, Any], params: dict[str, Any], *,
                                     route: str | None = None, request_body: dict | None = None) -> None:
        import order_scope

        route = route or step["route"]
        mode = self.definition_route_mode(route)
        if mode == "zero_only":
            self.native_zero_definition_baseline(route)
        if mode != "scoped":
            return
        try:
            if self.park_scope and self.park_scope["report"]["step"] == step["op_id"]:
                scene = self.park_scope["scene"]
                if self.park_scope["report"].get("bridge_version") != self.placement_bridge["version"]:
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "本单现场证据与定义所有权桥版本不一致")
            else:
                scene = local_traffic_observe._scene(_game_state(self.bridge, self.order))
            initial = order_scope.placement_definition_baseline(self.bridge.read, scene, handshake=self.placement_bridge)
            if self.park_scope and self.park_scope["report"].get("definition_baseline") is not None:
                import definition_evidence

                if not definition_evidence.same_baseline(self.park_scope["report"]["definition_baseline"], initial):
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "施工帧三网核验后原生定义基线已变")
            self.placement_definition = {"step": step["op_id"], "scene": scene, "baseline": initial, "handshake": self.placement_bridge,
                                         "route": route, "request_body": copy.deepcopy(request_body),
                                         "binding": order_scope._park_binding(self.order, step), "params": dict(params)}
            if order_scope.definition_evidence.supports_construction_scope(self.placement_bridge) and route in order_scope._SCOPED_BUILDING_OPERATIONS:
                if not order_scope.definition_evidence.supports_construction_four_checks(self.placement_bridge):
                    raise Halt("ORDER_SCOPE_APPLY_UNAVAILABLE", "当前桥缺市长批准的原生四项施工检查能力")
                self.placement_definition["construction_cover_context"] = lambda: order_scope.construction_cover_context(
                    self.plan, self.order, step, lambda: _layout(self.plan))
            if order_scope.definition_evidence.supports_construction_attachment(self.placement_bridge) and route in order_scope._SCOPED_BUILDING_OPERATIONS:
                try:
                    access = order_scope.construction_access_authority(self.plan, self.order, step, params, scene,
                        lambda: _layout(self.plan), self.bridge.read, local_scope=self.park_scope,
                        snapshot=lambda: self.construction_frontage_snapshot,
                        four_checks=order_scope.definition_evidence.supports_construction_four_checks(self.placement_bridge))
                    if access is not None:
                        self.placement_definition["construction_access_authority"] = access
                except order_scope.ScopeRejected as exc:
                    self.placement_definition["construction_access_refusal"] = exc.reason
        except order_scope.ScopeRejected as exc:
            raise Halt(exc.code, exc.reason) from exc

    def verify_placement_definition(self, status: int, body: Any) -> None:
        stage = getattr(self, "placement_definition", None)
        if stage is None and isinstance(body, dict) and any(key in body for key in
                ("definitionScope", "isolationVariant", "nativeToolHandoffVerified", "constructionScope")):
            raise Halt("ORDER_SCOPE_DEFINITIONS", "原生回执声称定义隔离，但本路由没有同一桥握手和本单基线")
        if stage is None or status != 200 or not isinstance(body, dict):
            return
        import order_scope

        if (not stage["baseline"].get("isolationVariant") and body.get("verdict") not in ("pass", "needs_approval")
                and not (stage.get("route") in order_scope._SCOPED_BUILDING_OPERATIONS
                         and order_scope.definition_evidence.supports_construction_scope(stage.get("handshake")))):
            return
        try:
            order_scope.confirm_definition_preview(body, stage)
        except order_scope.ScopeRejected as exc:
            raise Halt(exc.code, {"reason": exc.reason, "preview": order_scope._bounded_diagnostic(body)}) from exc

    def preview_scoped_park(self, step: dict[str, Any], path: str, params: dict[str, Any], *, received: tuple[int, Any] | None = None) -> bool:
        import order_scope

        scope = ((getattr(self, "placement_definition", None) or {}).get("construction_scope") or {})
        authorized_alias = received is not None and "roadTopology" in scope and step["route"] in order_scope._SCOPED_BUILDING_OPERATIONS
        if path != "/build/preview/place" and (not authorized_alias or path != _preview_path(step)):
            raise Halt("ORDER_SCOPE_PREVIEW", "公园局部核验只支持原生放置预演")
        if received is None and self.parking_step and "audit_frame" in self.park_scope["report"]:
            try:
                order_scope.parking_idle(self.bridge.read, scene=self.park_scope["scene"],
                                         bridge_version=self.park_scope["report"].get("bridge_version"), prepare=True, strict=True)
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc
        diagnostic = order_scope.park_preview_diagnostic(self.park_scope, path)
        result, key = step["result"], order_scope.PARK_PREVIEW_DIAGNOSTIC
        previous = result.get(key)
        if isinstance(previous, dict) and previous.get("state") == "REJECTED":
            result.setdefault(f"{key}_first_failure", previous)
        result[key] = diagnostic
        self.save()
        body = None
        try:
            status, body = self.dry_call(path, params) if received is None else received
            order_scope.park_preview_received(diagnostic, status, body)
            self.save()  # Keep the only native response before making further evidence reads.
            if status == 409 and isinstance(body, dict) and body.get("error") in (
                    "scoped_creation_definitions_refused", "scoped_building_impact_refused"):
                raise Halt("ORDER_SCOPE_PREVIEW", {"http_status": status, "diagnostic": f"step.result.{key}"})
            if _no_preview(status, body):
                raise Halt("PREVIEW_UNAVAILABLE", "当前桥未返回原生公园预演；没有施工")
            self.verify_placement_definition(status, body)
            allowed_demolition = self.judge(step, path, status, body, diagnostic=diagnostic)
            diagnostic["state"] = "CHECKED"
            return allowed_demolition
        except (Halt, bridge_guard.BridgeGuardError) as exc:
            diagnostic["state"] = "REJECTED"
            reason = getattr(exc, "reason", str(exc))
            diagnostic["failure"] = order_scope._bounded_diagnostic({"code": exc.code, "reason": reason})
            self.save()
            failure = self.park_preview_failure_readback(diagnostic, response=body)
            if isinstance(exc, Halt) and failure is not None:
                exc.reason = {"native_failure": failure, "reason": reason}
                diagnostic["failure"] = order_scope._bounded_diagnostic({"code": exc.code, "reason": exc.reason})
            raise
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError) as exc:
            diagnostic["state"] = "REJECTED"
            reason = {"error": str(exc), "diagnostic": f"step.result.{order_scope.PARK_PREVIEW_DIAGNOSTIC}"}
            diagnostic["failure"] = order_scope._bounded_diagnostic(reason)
            self.save()
            self.park_preview_failure_readback(diagnostic, response=body)
            raise Halt("ORDER_SCOPE_PREVIEW", reason) from exc
        finally:
            classified = diagnostic["classified_objects"]
            diagnostic["classified_objects"] = order_scope._bounded_diagnostic(classified)
            if diagnostic["state"] in ("REQUESTED", "RECEIVED"):
                diagnostic["state"] = "INTERRUPTED"
            self.save()

    def park_preview_failure_readback(self, diagnostic: dict, *, response=None) -> dict | None:
        import order_scope

        after = diagnostic["failure_readback"] = {"reads": {}, "errors": []}
        tools = None

        def retain(path: str, **params: Any) -> dict:
            response = self.bridge.read(path, **params)
            after["reads"][path] = order_scope._bounded_diagnostic(response)
            return response

        for label, verify in (("tools", lambda: retain("/build/tools/status")),
                              ("scene_and_stop_lines", lambda: order_scope.confirm_park_scene(self.park_scope, retain))):
            try:
                observed = verify()
                if label == "tools":
                    tools = observed
                after[label] = "READ" if label == "tools" else "VERIFIED"
            except (Halt, order_scope.ScopeRejected, bridge_guard.BridgeGuardError, AttributeError,
                    IndexError, OSError, ValueError, KeyError, TypeError) as exc:
                after["errors"].append(order_scope._bounded_diagnostic({"read": label, "code": getattr(exc, "code", type(exc).__name__),
                                       "reason": getattr(exc, "reason", str(exc))}))
        stage = getattr(self, "placement_definition", None)
        failure = self.construction_preview_refusal(response, stage, tools=tools, scene=diagnostic.get("expected_scene"))
        if diagnostic.get("formal_blockers") is not None:
            failure["formal_blockers"] = diagnostic["formal_blockers"]
        if failure["cause"] is not None or failure["recovery"]["fenced"] or failure.get("formal_blockers") is not None:
            diagnostic["native_failure"] = failure
            return failure
        return None

    def construction_preview_refusal(self, body, stage: dict | None, *, tools=None, scene=None) -> dict:
        import order_scope

        cleanup_verified = False
        failed_sample = None
        if stage is not None:
            scene = stage["scene"]
            try:
                cleanup_verified = order_scope.confirm_construction_preview_refusal_clean(body, stage, self.bridge.read)
            except (Halt, order_scope.ScopeRejected, bridge_guard.BridgeGuardError) as exc:
                failed_sample = {"code": exc.code, "reason": getattr(exc, "reason", str(exc))}
        failure = order_scope.native_building_failure(body, tools, scene, cleanup_verified=cleanup_verified)
        if stage is not None and "construction_access_refusal" in stage:
            failure["approval_frontage_refusal"] = stage["construction_access_refusal"]
        if failed_sample is not None:
            failure["cleanup_read_error"] = order_scope._bounded_diagnostic(failed_sample)
        return failure

    def park_apply_refusal_readback(self, definition: dict | None = None, *, response=None) -> dict[str, Any]:
        import order_scope

        report: dict[str, Any] = {"cleanup_verified": False, "tools_idle": None, "reads": {}, "errors": []}

        def retain(path: str, **params: Any) -> dict:
            response = self.bridge.read(path, **params)
            report["reads"][path] = order_scope._bounded_diagnostic(response)
            return response

        def check(label: str, read: Callable[[], Any]) -> Any:
            try:
                return read()
            except (Halt, order_scope.ScopeRejected, bridge_guard.BridgeGuardError, AttributeError,
                    IndexError, OSError, ValueError, KeyError, TypeError) as exc:
                report["errors"].append(order_scope._bounded_diagnostic({"read": label, "code": getattr(exc, "code", type(exc).__name__),
                                        "reason": getattr(exc, "reason", str(exc))}))
                return None

        def idle_status() -> dict:
            for attempt in range(TOOL_WAIT_TRIES):
                if attempt:
                    time.sleep(TOOL_WAIT_S)
                status = retain("/build/tools/status", **({"sample": "cleanup"} if definition else {}))
                tools = status.get("tools")
                if not isinstance(tools, list) or not tools or any(not isinstance(tool, dict) or not tool.get("stage") for tool in tools):
                    raise Halt("TOOL_STATUS_UNVERIFIED", "原生工具状态缺失或不完整")
                report["tools_idle"] = all(tool["stage"] == "Idle" for tool in tools)
                if report["tools_idle"]:
                    return status
            raise Halt("TOOL_STATUS_UNVERIFIED", "拒绝后工具仍未确认 Idle")

        def verify_scene() -> dict:
            current = retain("/state")
            expected = definition["scene"] if definition else self.park_scope["scene"]
            return order_scope.park_apply_refused_scene(expected, current)

        before = check("scene_before", verify_scene)
        status = check("tools", idle_status)
        diagnostic_status = (check("tools_diagnostic", lambda: retain("/build/tools/status"))
                             if status is None and definition is not None and response is not None else status)
        report["scene_before"] = before
        report["native_residue"] = status.get("residue") if status is not None else None
        if definition and before is not None and status is not None:
            import definition_evidence

            observed = definition_evidence.tool_baseline(status, state=before, handshake=definition.get("handshake"))
            edit_delta = before["identity"]["editsSinceCheckpoint"] - definition["baseline"]["editsSinceCheckpoint"]
            report["tools_clear"] = definition_evidence.same_baseline(definition["baseline"], observed, edit_delta=edit_delta)
        else:
            report["tools_clear"] = definition is None and status is not None and sim_hold.tools_clear(status)
        if not report["tools_clear"]:
            report["errors"].append({"code": "PREVIEW_CLEANUP_UNVERIFIED", "reason": "未读到工具 Idle 且全部原生预演残留为零"})
        if before is not None:
            incident = (self.park_scope or {}).get("parking_incident")
            stops = check("stop_lines", lambda: order_scope._read_checked(retain, before, **({"incident": incident} if incident else {})))
            after = check("scene_after", verify_scene)
            report["scene_after"] = after
            if stops is not None:
                report["stop_lines"] = stops["stop_lines"]
            report["cleanup_verified"] = bool(report["tools_clear"] and stops is not None and before == after)
            if after is not None and before != after:
                report["errors"].append({"code": "ORDER_SCOPE_SCENE", "reason": "拒绝后的独立读取期间场景或编辑计数变化"})
        if response is not None:
            if definition is not None and definition.get("construction_scope") is not None:
                report["cleanup_verified"] = (report["cleanup_verified"]
                    and order_scope.construction_refusal_clean_envelope(response, definition, phase="apply"))
            report["native_failure"] = order_scope.native_building_failure(response, diagnostic_status, before,
                                                                          cleanup_verified=report["cleanup_verified"])
        return report

    def park_preview_only(self) -> None:
        """Use the normal scoped approval and live checks without entering the apply loop."""
        import order_scope

        park = next((step for step in self.order["steps"]
                     if order_scope.park_candidate(self.summary, self.order, step, self.skip)), None)
        if park is None:
            raise Halt("ORDER_SCOPE_PREVIEW", "当前工单没有可做单次局部预演诊断的公园步骤")
        self.at = park["op_id"]
        self.check_clock()
        if (self.order.get("restore") or "lines_before" in self.order) and (gaps := _restore_gaps(self.site, self.order)):
            raise Halt("RESTORE_PENDING", {"missing": gaps})
        self.allow(park)
        if not self.park_scope or self.park_scope["report"]["step"] != park["op_id"]:
            raise Halt("ORDER_SCOPE_PREVIEW", "局部核验未完成；没有发送预演")
        self.preview(park, dict(park["params"]))
        if self.placement_definition is not None:
            try:
                order_scope.definition_apply_param(self.placement_definition, self.bridge.read)
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc

    def dry_call(self, path: str, params: dict[str, Any]) -> tuple[int, Any]:
        try:
            stage = getattr(self, "placement_definition", None) or {}
            access = stage.get("construction_access_authority")
            if access is not None and path == stage["route"].replace("/build/", "/build/preview/", 1):
                import order_scope

                if not order_scope.definition_evidence.supports_construction_attachment(stage.get("handshake")):
                    raise Halt("ORDER_SCOPE_ACCESS", "原生桥没有声明设施入口接入能力")
                params = {**params, "approvedConstructionFrontage": ":".join(map(str, access["frontage"][0]))}
            status, body = self.bridge.call("POST", path, params)
            self.last_definition_preview = (path, status, body)
            return status, body
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc

    def judge(self, step: dict[str, Any], path: str, status: int, body: Any, *, diagnostic: dict | None = None) -> bool:
        """按预演回执放行或停下；返回 True 表示要带上 allowDemolish。"""
        info = body if isinstance(body, dict) else {}
        verdict = info.get("verdict") if status == 200 else None
        retained = diagnostic["response"].get("body") if diagnostic is not None else info
        retained = retained if isinstance(retained, dict) else {}
        step["result"]["preview"] = {"verdict": verdict, **{
            key: retained[key] for key in ("warnings", "willDemolish", "cost", "line", "stop") if retained.get(key)}}
        step["result"].pop("zoned_over", None)
        definition = getattr(self, "placement_definition", None) or {}
        construction = definition.get("construction_scope") if definition.get("step") == step["op_id"] else None
        if construction is not None and construction.get("formalStatus") == "BLOCKED":
            import order_scope

            raise Halt("ORDER_SCOPE_APPLY_EVIDENCE", {"reason": "原生预演已清场，正式影响未获放行",
                                                      "native_scope": order_scope._bounded_diagnostic(construction),
                                                      "native_failure": self.construction_preview_refusal(body, definition)})
        painting = step["expect"]["kind"] == "zone" and step["expect"]["zone"].casefold() not in UNZONED_NAMES
        taken = _only_occupied(info) if status == 200 and painting else 0
        if step["expect"]["kind"] == "upgrade" and verdict in ("pass", "needs_approval"):
            changes = (info.get("input") or {}).get("changes") or {}
            if changes.get("effective") is False:
                raise _not_effective(step, "没有施工", {"notInPrefabMask": changes.get("notInPrefabMask")})
        if verdict in ("pass", "needs_approval"):
            if construction is not None and "roadTopology" in construction:
                import order_scope

                records = order_scope.inspect_construction_demolition(self, step, construction,
                    [] if diagnostic is None else diagnostic["classified_objects"])
            else:
                records = (self.inspect_demolition(info, [step]) if diagnostic is None else
                           self.inspect_demolition(info, [step], classified=diagnostic["classified_objects"]))
        else:
            records = []
        authorized_growables = False
        if self.park_scope and self.park_scope["report"]["step"] == step["op_id"]:
            import order_scope

            # Classify through the ordinary reader first and stop before any
            # clearing operation if the result contains other changes.
            regeneration = definition.get("building_regeneration") if definition.get("step") == step["op_id"] else None
            scoped_options = {key: value for key, value in (("regeneration", regeneration), ("construction", construction)) if value is not None}
            try:
                if self.parking_step:
                    authorized_growables = order_scope.finish_parking(self.park_scope, status, info, self.bridge.read, records, diagnostic, **scoped_options)
                else:
                    authorized_growables = order_scope.finish_park(self.park_scope, status, info, self.bridge.read, records, diagnostic, **scoped_options)
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc
            self.park_scope["report"]["growable_removals"] = len(records)
        four_checks = construction is not None and "roadTopology" in construction
        approved = verdict == "needs_approval" and (authorized_growables or not four_checks and (
            taken > 0 or self.auto_demolition(info, records) or _demolition_approved(step, info)))
        if approved and self.summary.get("build_allowed") is not True and not authorized_growables and not _is_traffic_fix(
                self.summary, step, self.gap_approval):
            raise Halt("GAP_FILL_ONLY", "体检有严重问题，补缺口不含拆改；体检恢复后再按批准的清单拆除")
        construction_allowed = (four_checks and verdict == "needs_approval"
                                and not records and construction.get("formalStatus") == "ELIGIBLE")
        if verdict == "pass" or approved or construction_allowed:
            self.check_snap(step, info.get("input"))
            self.check_transit(step, info)
            if construction is None or "roadTopology" not in construction:
                self.check_warnings(info, [step], path, reconciled=bool(diagnostic and diagnostic.get("native_impact_reconciled")))
            self.pending = records
            if taken:  # 不带 allowDemolish：桥只在真要拆东西时才要它，不带才能拦住预演以后新冒出来的拆除
                step["result"]["zoned_over"] = self.zone_over(step, taken)
                return False
            return approved or authorized_growables
        if verdict == "blocked" and (construction is None or "roadTopology" not in construction) and (blocking := self.clearable(info, [step])):
            self.check_snap(step, info.get("input"))  # 反正建不成的，先停下，不白拆
            self.check_warnings(info, [step], path)
            self.tear_down(blocking, [step])
            raise _Cleared
        if painting and status == 200 and _nothing_to_zone(info):
            raise Halt("NOTHING_GENERATED", {"path": path, "verdict": verdict, "message": (
                "框里一格都划不出来：旁边没有路、格子被路或设施占了，或已经是这种分区。没有发出，跳过；要划就请用地局改框")})
        codes = {"needs_approval": "NEEDS_APPROVAL", "blocked": "PREVIEW_BLOCKED"}
        note = self.still_blocked([step])
        raise Halt(codes.get(verdict, "PREVIEW_FAILED"), {**({"message": note} if note else {}), "path": path, "status": status, "body": body})

    def preview_lot(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """先走单独的预演路由：有它的桥，放置和重画都是真预演；没有的桥只回 404。

        退回原路由带 dryRun 只用于放置，各版桥都只算不建；重画时旧桥不认 dryRun、会直接改，绝不能带。
        """
        path, placing = "/build/preview/specialized-area", step["expect"]["kind"] == "extractor"
        status, body = self.dry_call(path, params)
        if _no_preview(status, body):
            if self.placement_definition is not None:
                raise Halt("ORDER_SCOPE_DEFINITIONS", {"path": path, "status": status, "body": body})
            if not placing:
                return self.unpreviewed(step)
            path = step["route"]
            status, body = self.dry_call(path, {**params, "dryRun": "true"})
        info = body if isinstance(body, dict) else {}
        verdict = info.get("verdict") if status == 200 else None
        # 放置的预演只有回了 dryRun 才算没建；现用桥不给 verdict，只给算出来的落点。
        if not verdict and not (placing and status == 200 and info.get("dryRun") is True and info.get("position")):
            raise Halt("PREVIEW_FAILED", {"path": path, "status": status, "body": body})
        computed = info.get("position")
        if not computed and isinstance(info.get("input"), dict):  # 补丁桥的预演回执把落点放在 input 里
            computed = info["input"].get("position")
        if placing:  # 两处都读不到落点就没法核对偏差，_xz 报错后按预演失败停下，不能放行
            try:
                at = _xz(computed)
            except (TypeError, KeyError, ValueError) as exc:
                raise Halt("PREVIEW_FAILED", {"path": path, "status": status, "body": body}) from exc
            if dist(at, tuple(step["expect"]["at"])) > city_plan.EXTRACTOR_TOLERANCE_M:
                raise Halt("LOT_OFF_TARGET", {"planned": step["expect"]["at"], "computed": list(at), "message": (
                    f"桥算出的落点离方案超过 {city_plan.EXTRACTOR_TOLERANCE_M:g} m，没有放置；核对 prefabs 里的占地尺寸和挂点")})
        self.verify_placement_definition(status, body)
        return self.judge(step, path, status, body) if verdict else self.unpreviewed(step)

    def preview_junction(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """路口控制没有单独的预演端点。回读里有 approaches 的桥才认 dryRun；原版忽略它并直接改，绝不能带。

        旧桥没有预演，和别的没有预演的步骤一样：须单独授权，体检红灯时不放行。
        """
        if self.placement_definition is not None:
            path = "/build/preview/junction"
            status, body = self.dry_call(path, params)
            self.verify_placement_definition(status, body)
            return self.judge(step, path, status, body)
        if not self.junction_dry:
            if self.summary.get("build_allowed") is not True:
                raise Halt("PREVIEW_UNAVAILABLE", "体检有严重问题时，补缺口和治堵都须先预演；当前桥的路口控制没有预演，须换桥或人工设置")
            return self.unpreviewed(step)
        status, body = self.dry_call(step["route"], {**params, "dryRun": "true"})
        if status != 200:
            raise Halt("PREVIEW_BLOCKED", {"path": step["route"], "status": status, "body": body})
        self.verify_placement_definition(status, body)
        return self.judge(step, step["route"], status, body)

    def unpreviewed(self, step: dict[str, Any]) -> bool:
        if not self.without_preview:
            raise Halt("PREVIEW_UNAVAILABLE", f"当前桥没有 {step['route']} 的真预演。市长批准免预演后，用 --without-preview 写明依据")
        step["result"]["without_preview"] = self.without_preview
        return False

    def check_snap(self, step: dict[str, Any], snapped: Any) -> None:
        """记下桥吸附后的两端供回读；该接上却没有吸附到任何东西的，不建。"""
        if step["expect"]["kind"] != "net" or not isinstance(snapped, dict) or "start" not in snapped:
            return
        self.keep_ends(step, snapped["start"], snapped.get("end"))
        planned = _path(step)
        loose = [list(planned[2 * i]) for i in step.get("joins", []) if not snapped.get(("startSnappedTo", "endSnappedTo")[i])]
        if loose:
            raise Halt("NOT_JOINED", {"ends": loose, "message": "这些端点应当接上已有的路或立交，预演显示附近没有可接的端点或路段；"
                                                                "没有施工，须改方案或先接通"})

    def check_transit(self, step: dict[str, Any], info: dict[str, Any]) -> None:
        """站牌和线路预演通过后，再看桥认出的位置、站点和车辆段是不是方案要的。"""
        expect = step["expect"]
        try:
            if expect["kind"] == "transit_stop":
                spot = _xz(info["stop"]["position"])
            elif expect["kind"] == "transit_line":
                depots = info["line"]["depotsOfThisType"]
                found = [(stop["stop"]["index"], stop["stop"]["version"]) for stop in info["input"]["stops"]]
                if type(depots) is not int or len(found) != len(expect["stops"]):
                    raise ValueError("车辆段数量不是整数，或站数和方案不同")
            else:
                return
        except (TypeError, KeyError, ValueError) as exc:
            raise Halt("PREVIEW_FAILED", {"message": "预演回执缺少站牌或线路的核对内容，不能当作通过", "error": repr(exc), "body": info}) from exc
        if expect["kind"] == "transit_stop":
            if dist(spot, tuple(expect["at"])) > STOP_TOLERANCE_M:
                raise Halt("STOP_OFF_TARGET", {"planned": expect["at"], "snapped": list(spot), "message": (
                    f"桥把站牌挪到了离方案位置超过 {STOP_TOLERANCE_M:.0f} m 的地方，建了也对不上方案。没有施工，须改方案里的位置")})
            return
        places = defaultdict(list)
        for entity, at in zip(found, expect["stops"]):
            if at not in places[entity]:
                places[entity].append(at)
        merged = [spots for spots in places.values() if len(spots) > 1]
        if merged:
            raise Halt("STOPS_COLLAPSED", {"stops": merged, "message": "方案里的不同站点被认成了现场同一个站。没有施工，须核对这些站是否都已建成、离得是否太近"})
        depot = next(line for line in self.plan["transit"] if line["id"] == step["source"]).get("depot")
        if depot and not depots:
            raise Halt("LINE_NO_DEPOT", f"方案给这条线指定了车辆段 {depot}，现场却没有同类型车辆段，建了也不发车；先查 {depot} 是否建成")

    @staticmethod
    def keep_ends(step: dict[str, Any], *ends: Any) -> None:
        path = _path(step)
        try:
            spots = [_xz(end) for end in ends]
        except (TypeError, KeyError, ValueError):
            return
        if all(dist(spot, end) < city_plan.SNAP_M for spot, end in zip(spots, (path[0], path[2]))):
            step["result"]["ends"] = spots

    def send(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        result = step["result"]
        park_apply: dict[str, str] | None = None
        scoped = self.park_scope and self.park_scope["report"]["step"] == step["op_id"]
        definition = getattr(self, "placement_definition", None)
        if definition and (definition["step"] != step["op_id"] or definition["route"] != step["route"]):
            definition = None
        zone_route = step["route"] == "/build/zone" and not getattr(self, "pilot_claim", None)
        ordinary_zone = zone_route and step["expect"]["kind"] in ("zone", "dezone")
        access_proof = None
        if self.is_definition_tool_route(step["route"]) and (step["route"] != "/build/zone" or zone_route):
            mode = self.definition_route_mode(step["route"])
            if mode == "scoped" and definition is None:
                raise Halt("ORDER_SCOPE_DEFINITIONS", "缺本步骤原生隔离预演，禁止发出正式请求")
            if mode == "zero_only":
                self.native_zero_definition_baseline(step["route"])
        isolated_zone = ordinary_zone and definition is not None
        if step["expect"]["kind"] == "zone":
            lines = _stop_lines(self.plan, self.order["phase"], _written_lines(self.order))
            if lines["population_add_max"] is not None:
                _keep_city_growth(self.order, self.traffic[1], start=_city_growth_may_start(self.order))
        elif step["expect"]["kind"] == "interchange":
            result["nets_before"] = self.site.nets_near(step["expect"]["at"])
        elif step["expect"]["kind"] == "building" and "others" not in result:
            result["others"] = self.site.spots(step["expect"])  # 发出后多出来的那座才是这一步的
        if scoped:
            import order_scope

            _check_lock(self.order, self.bridge)
            _, latest_held = _check_order(self.order)
            if why := latest_held.get(step["source"]):
                raise Halt(MAYOR_HOLD, why)
            expected_params = step["params"] | ({"allowDemolish": True} if self.park_scope["report"]["growable_removals"] else {})
            facility_audit = "facility_audit_scope" in self.park_scope["report"]
            current_audit = _facility_audit_summary(self.order) if facility_audit else _audit_summary(self.order)
            if (not facility_audit and current_audit != self.summary or params != expected_params
                    or order_scope._park_binding(self.order, step) != self.park_scope["binding"]):
                raise Halt("ORDER_SCOPE_CHANGED", "局部核验后正式批准、体检或发送参数已变化")
            try:
                if facility_audit:
                    self.park_scope["report"].update(order_scope.confirm_assessment_source(current_audit, self.order,
                        self.park_scope["report"], parking=bool(self.parking_step)))
                order_scope.confirm_parking_window(self.order, step, self.park_scope, self.bridge.read)
                if params.get("allowDemolish") is True:
                    if (self.park_scope["report"].get("bridge_version") not in order_scope.GROWABLE_BRIDGE_VERSIONS
                            or not self.site.capable(order_scope.PARK_APPLY_CAPABILITY)
                            or not self.site.capable(order_scope.GROWABLE_PROTECTION_CAPABILITY)):
                        raise Halt("ORDER_SCOPE_APPLY_UNAVAILABLE", "当前桥未声明原生自长保护和名单复核，不能发出带拆除许可的放置")
                    park_apply = order_scope.park_apply_params(self.park_scope, self.pending)
                order_scope.confirm_park_scene(self.park_scope, self.bridge.read)
                if self.parking_step:
                    if definition is None:
                        order_scope.parking_idle(self.bridge.read, scene=self.park_scope["scene"],
                                                 bridge_version=self.park_scope["report"].get("bridge_version"),
                                                 strict="audit_frame" in self.park_scope["report"])
                    order_scope.parking_building(step, self.bridge.read)
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc
            result["order_scope"] = self.park_scope["report"]
            if park_apply is not None:
                params = {**params, **park_apply}
                result["order_scope"]["native_apply"] = park_apply
        if definition is not None:
            import order_scope

            if not scoped:
                _check_lock(getattr(self, "definition_lock_order", self.order), self.bridge)
                _, latest_held = _check_order(self.order)
                if why := latest_held.get(step["source"]):
                    raise Halt(MAYOR_HOLD, why)
                if _audit_summary(self.order) != self.summary:
                    raise Halt("ORDER_SCOPE_CHANGED", "正式设施定义核验后体检已变化")
            expected = {**definition["params"], **(park_apply or {})}
            if params.get("allowDemolish") is True:
                expected["allowDemolish"] = True
            if params != expected or order_scope._park_binding(self.order, step) != definition["binding"]:
                raise Halt("ORDER_SCOPE_DEFINITIONS", "定义预演后设施发送参数或批准身份已变化")
            if ordinary_zone and step["expect"]["kind"] == "dezone":
                self.resolved_dezone(step)
            try:
                regeneration = definition.get("building_regeneration")
                construction = definition.get("construction_scope")
                if park_apply is not None and construction is not None and self.park_scope["apply_impact"].get(
                        "construction_scope_sha256") != construction["sceneSha256"]:
                    raise Halt("ORDER_SCOPE_APPLY_EVIDENCE", "原批准自长拆除未绑定当前原生施工范围")
                frontage_proof = construction if construction is not None else regeneration
                if frontage_proof is not None and scoped and (self.parking_step or self.park_scope["report"].get("frontage_roads")):
                    order_scope.confirm_regeneration_frontage(self.park_scope, frontage_proof)
                    access_proof = self.park_scope
                params = {**params, **order_scope.definition_apply_param(definition, self.bridge.read)}
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc
            result["placement_definition_baseline"] = definition["preview_verified"]
            if regeneration is not None:
                result["placement_regeneration"] = regeneration
            else:
                result.pop("placement_regeneration", None)
            if construction is not None:
                result["placement_construction"] = construction
            else:
                result.pop("placement_construction", None)
            result.pop("placement_definition_readback", None)
            if isolated_zone:
                result["isolated_zone_dispatch"] = True
        accounting_keys = ("restore", "removed", "inherited_before", "outside_before", "lines_before")
        if park_apply is not None:
            previous_accounting = {k: copy.deepcopy(self.order[k]) for k in accounting_keys if k in self.order}
            previous_demolished = len(self.demolished)

        def undo_park_accounting() -> None:
            # Called only for an explicit refusal before Apply. A lost response
            # instead retains the prospective demolition records for readback.
            for key in accounting_keys:
                if key in previous_accounting:
                    self.order[key] = previous_accounting[key]
                else:
                    self.order.pop(key, None)
            del self.demolished[previous_demolished:]

        planned_removals = ("planned_construction_removals" if definition is not None and
                            "roadTopology" in (definition.get("construction_scope") or {}) else "planned_growable_removals")
        if park_apply is not None:
            # Keep prospective removals distinct until the actual versions have been read back.
            self.note_before()
            result[planned_removals] = copy.deepcopy(self.pending)
        else:
            self.note_demolished()
        if step["expect"]["kind"] in city_plan.ROADWORK_KINDS:
            self.order.pop("inherited_before", None)
            if "lines_before" not in self.order:
                self.order["lines_before"] = _transit_lines(self.bridge)  # 换型可能撤掉路边站，收尾核对
        result.pop("response", None)
        result.pop("batch", None)
        result.update(sent_revision=self.order["revision"], sent_at=now_iso(), sent_frame=self.clock)
        if self.parking_step:
            result["parking_dispatched"] = True
            step["was_sent"] = True
        step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed = False
        try:
            dispatch = (bridge_guard._isolated_zone_dispatch(
                self.bridge.token, self.order, step, params, baseline=definition["preview_verified"], summary=self.summary,
                lock_order=getattr(self, "definition_lock_order", self.order),
                **({"read": self.bridge.read} if step["expect"]["kind"] == "dezone" else {})) if isolated_zone else nullcontext())
            with dispatch:
                status, body = self.bridge.call("POST", step["route"], params)
        except bridge_guard.BridgeTransportError as exc:
            result["response"] = {"error": exc.code, "detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            if self.parking_step:
                result.pop("parking_dispatched", None)
                step["was_sent"] = False
            if park_apply is not None:
                undo_park_accounting()
            self.not_sent(step)  # 守卫没有放行，请求没有发出
            raise
        else:
            retained_body = body
            if isinstance(body, dict) and "nativeMaterialReport" in body and step["expect"]["kind"] == "building":
                import order_scope

                retained_body = order_scope.retain_building_response(body)
            result["response"] = {"status": status, "body": retained_body}
            confirmed = 200 <= status < 300
            if step["expect"]["kind"] == "upgrade" and confirmed and isinstance(body, dict) and body.get("effective") is False:
                self.sent += 1
                self.save()
                raise _not_effective(step, "请求已经发出、路段已重建（到游戏里看这段路）",
                                     {"notInPrefabMask": body.get("notInPrefabMask")})
            if step["expect"]["kind"] == "upgrade" and (confirmed or _unchanged(status, body)):
                self.mark_upgraded(step, params)
                confirmed = True
            if confirmed and isinstance(body, dict) and step["expect"]["kind"] == "net":
                self.keep_ends(step, *((body.get(end) or {}).get("position") for end in ("start", "end")))
            exact_refusal = isinstance(body, dict) and status == 409 and body.get("applied") is False
            impact_refusal = exact_refusal and park_apply is not None and body.get("error") == "scoped_building_impact_refused"
            definition_refusal = exact_refusal and definition is not None and (
                body.get("error") == "scoped_creation_definitions_refused" or definition.get("construction_scope") is not None)
            if impact_refusal or definition_refusal:
                if park_apply is not None:
                    undo_park_accounting()
                attempted = step["attempts"]
                sent_fields = {key: result[key] for key in ("sent_at", "sent_revision", "sent_frame") if key in result}
                building_attempt = definition is not None and step["expect"]["kind"] == "building"
                result["scope_apply_readback"] = self.park_apply_refusal_readback(definition, **({"response": body} if building_attempt else {}))
                if building_attempt and not result["scope_apply_readback"]["cleanup_verified"]:
                    self.sent += 1
                    step.update(state="unknown", was_sent=True)
                    self.save()
                    raise Halt("STEP_UNKNOWN", {"native_failure": result["scope_apply_readback"]["native_failure"],
                                                "readback": "step.result.scope_apply_readback", "response": result["response"]})
                self.not_sent(step)
                self.save()
                if isolated_zone:
                    try:
                        archived = bridge_guard.refuse_isolated_zone(
                            self.order, step, read=self.bridge.read, handshake=definition["handshake"],
                            lock_order=getattr(self, "definition_lock_order", self.order))
                    except (bridge_guard.BridgeGuardError, work_order_lock.LockError) as exc:
                        archived = False
                        result["isolated_zone_refusal_archive"] = {"code": exc.code, "reason": getattr(exc, "reason", str(exc))}
                    if not archived:
                        step.update(state="unknown", was_sent=True, attempts=attempted)
                        result.update(sent_fields)
                        self.save()
                        raise Halt("STEP_UNKNOWN", {"why": "原生拒绝已保留，独立清场或围栏归档未核实，禁止重发",
                                                    "response": result["response"]})
                construction_attempt = building_attempt and definition.get("construction_scope") is not None
                raise Halt("ORDER_SCOPE_APPLY_REFUSED" if impact_refusal or construction_attempt else "ORDER_SCOPE_DEFINITIONS",
                           {**result["response"], "readback": "step.result.scope_apply_readback",
                            "cleanup_verified": result["scope_apply_readback"]["cleanup_verified"],
                            **({"native_failure": result["scope_apply_readback"]["native_failure"]} if building_attempt else {})})
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                if self.parking_step:
                    self.sent += 1
                    step["state"] = "failed"
                    self.save()
                    raise Halt("NEEDS_APPROVAL", result["response"])
                if park_apply is not None:
                    undo_park_accounting()
                self.not_sent(step)
                raise Halt("NEEDS_APPROVAL", result["response"])
        self.sent += 1
        if definition is not None:
            import order_scope

            self.save()
            try:
                if not confirmed or (definition.get("construction_scope") is None and not self.tools_idle()):
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "正式请求未得到原生成功结果或工具未空闲")
                incident = self.park_scope.get("parking_incident") if scoped else None
                result["placement_definition_readback"] = order_scope.retest_definition_apply(
                    definition, body, self.bridge.read, **({"incident": incident} if incident is not None else {}),
                    **({"access_proof": access_proof} if access_proof is not None else {}))
            except (Halt, order_scope.ScopeRejected) as exc:
                step["state"] = "unknown"
                response = result.get("response") or {}
                native_failure = {}
                if step["expect"]["kind"] == "building":
                    readback = self.park_apply_refusal_readback(definition, response=response.get("body") or {})
                    result["scope_apply_readback"] = readback
                    native_failure["native_failure"] = readback["native_failure"]
                self.save()
                raise Halt("STEP_UNKNOWN", {"readback": {"code": exc.code, "reason": exc.reason},
                                            "response": result.get("response"), **native_failure}) from exc
        if park_apply is not None:
            import order_scope

            try:
                if not confirmed or not self.tools_idle():
                    raise Halt("ORDER_SCOPE_APPLY_EVIDENCE", "正式放置未获原生确认或工具未 Idle，不能记实拆")
                result["scoped_demolition_readback"] = order_scope.scoped_demolition_readback(body, result[planned_removals])
                self.note_demolished()
            except (Halt, order_scope.ScopeRejected) as exc:
                step["state"] = "unknown"
                self.save()
                raise Halt("STEP_UNKNOWN", {"readback": {"code": exc.code, "reason": exc.reason},
                                            "response": result.get("response")}) from exc
        return self.settle(step, confirmed)

    def not_sent(self, *steps: dict[str, Any]) -> None:
        for step in steps:
            for key in ("sent_revision", "sent_at", "batch", "removed"):
                step["result"].pop(key, None)
            step.update(state="pending", attempts=step["attempts"] - 1)
            if not step["attempts"] and not step.get("was_sent"):
                step["result"].pop("sent_frame", None)
        self.save()

    def batch_from(self, first: dict[str, Any]) -> list[dict[str, Any]]:
        """从 first 起按顺序收可以一次建成的道路，或一次铺成的轨道；两种不混在一批，不同制式的轨道也不混（桥回 mixed_networks）。

        碰到太远的就到此为止，只再带上后面跟本批共线相接、接点上没有第三条路、又不碰那些留下路段的，跨度超了也带：
        这样的两段隔到两批，游戏会把后一段并进前一段，预演报没有生成（特拉普 2026-12-24，EB2e2 和 EB2e3）。
        排在后面、现场已有的只跳过，轮到它时再记完成：它要接的路可能就在这一批里，现在去看会误报没接上；
        提前记完成还会让 rolled_back 拿它当最后一项，看不出前面的路已随旧档退回。
        """
        if self.no_batch:
            return []
        batch: list[dict[str, Any]] = []
        points: list[city_plan.Point] = []
        far: list[dict[str, Any]] = []  # 太远而留下的
        roads = [s for s in self.order["steps"] if s["route"] == "/build/road/connect"]

        def kind(step: dict[str, Any]) -> str:
            return city_plan._net_kind(self.plan, "track", step["params"]["prefab"])

        def merges(step: dict[str, Any], mate: dict[str, Any]) -> bool:
            at = _goes_on(step, mate)
            return at is not None and not any(city_plan._nearest(city_plan._polyline(_path(s)), at)[0] < city_plan.SNAP_M
                                              for s in roads if s is not step and s is not mate)

        for step in self.order["steps"][self.order["steps"].index(first):]:
            if step["state"] == "ok" or self.passed(step):
                continue
            if (step["route"] != "/build/road/connect" or step["work"] not in ("road", "track") or step["work"] != first["work"]
                    or step["state"] != "pending"
                    or step["work"] == "track" and kind(step) != kind(first)
                    or step["attempts"] >= MAX_ATTEMPTS or step.get("demolish_approval") or len(batch) >= BATCH_MAX
                    or step["expect"].get("toward")  # 方向要紧的进口段单独接，不赌成片接口保方向
                    or "one_by_one" in step["result"]
                    or len(step["op_id"]) > BATCH_ID_MAX or batch and self.spent()):
                break
            around = points + [p for p in _path(step) if p]
            x0, z0, x1, z1 = city_plan._bbox(around)
            wide = math.hypot(x1 - x0, z1 - z0) > BATCH_SPAN_M
            if wide and not batch:
                break
            if (wide or far) and (any(_meet(step, other) for other in far) or not any(merges(step, mate) for mate in batch)):
                far.append(step)
                continue
            try:
                found = self.site.find(step)
                if found == "missing":
                    self.allow(step)
            except Halt:
                if step is first:
                    raise
                break  # 前面的先建，轮到它排第一时会原样报出
            if found == "built":
                if step is first:
                    self.done(step)
                    break
                continue
            if found != "missing":
                break
            step.pop("was_built", None)
            batch.append(step)
            points = around
        return batch

    def build_batch(self, batch: list[dict[str, Any]]) -> None:
        self.targets = set()
        """整批一次预演、一次发送，各步一起落盘。桥没有成片接口，或合批接不上时一段都不建，由 go 改走逐段。

        连续施工时整批被挡、一段没建的不停工：出问题的段改走逐段，由逐段那条路定位和记录。
        """
        try:
            self.send_batch(batch)
        except Halt as halt:
            if not (self.keep_going and all(s["state"] == "pending" for s in batch) and _skippable(halt, "net")):
                raise
            reason = halt.reason if isinstance(halt.reason, dict) else {}
            named = set(reason.get("by_step") or [reason.get("op")])
            for step in [s for s in batch if s["op_id"] in named] or batch:
                step["result"]["one_by_one"] = f"成批 {halt.code}，逐段定位"
                if halt.code == "NOT_JOINED" and (ends := (reason.get("by_step") or {}).get(step["op_id"])):
                    sites = "、".join((reason.get("stations") or {}).get(step["op_id"]) or [])
                    step["result"]["one_by_one"] += f"：{ends} 没接上{sites or '该接的轨道'}，标高多半差 5 m 以上，先回读那一头的高程改方案"
            self.save()

    def send_batch(self, batch: list[dict[str, Any]]) -> None:
        if not self.preview_batch(batch):
            return
        first = batch[0]
        path = "/build/network"
        payload = {"segments": list(map(_segment, batch))}
        params: dict[str, Any] = {}
        definition = self.placement_definition
        mode = self.definition_route_mode(path)
        if mode == "zero_only":
            self.native_zero_definition_baseline(path)
        if mode == "scoped":
            import order_scope

            if not definition or definition["route"] != path or definition["request_body"] != payload:
                raise Halt("ORDER_SCOPE_DEFINITIONS", "成片请求缺同一批准步骤和原生定义预演")
            _check_lock(self.order, self.bridge)
            _, held = _check_order(self.order)
            for step in batch:
                if why := held.get(step["source"]):
                    raise Halt(MAYOR_HOLD, why)
            if (_audit_summary(self.order) != self.summary or definition["binding"] != order_scope._park_binding(self.order, first)):
                raise Halt("ORDER_SCOPE_CHANGED", "批量预演后正式批准、体检或工单已变化")
            try:
                params = order_scope.definition_apply_param(definition, self.bridge.read)
            except order_scope.ScopeRejected as exc:
                raise Halt(exc.code, exc.reason) from exc
        name = f"{self.order['wo_id']}@r{self.order['revision']}/{first['op_id']}/{first['attempts'] + 1}"
        self.note_demolished()
        for step in batch:
            step["result"].pop("response", None)
            step["result"].update(batch={"id": name, "size": len(batch)}, sent_revision=self.order["revision"], sent_at=now_iso(),
                                  sent_frame=self.clock)
            if definition is not None:
                step["result"]["placement_definition_baseline"] = definition["preview_verified"]
                step["result"].pop("placement_definition_readback", None)
            step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed, pieces = False, None
        try:
            status, body = self.bridge.call("POST", path, params, body=payload, timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            shared, whole = {"error": exc.code}, {"detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            self.not_sent(*batch)
            raise
        else:
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                self.not_sent(*batch)
                raise Halt("NEEDS_APPROVAL", {"status": status, "body": body})
            confirmed = 200 <= status < 300
            pieces = _pieces(body, batch) if confirmed else None
            shared = {"status": status}
            whole = {"overall": {k: v for k, v in body.items() if k != "segments"}} if pieces else {"body": body}
        for step in batch:
            piece = (pieces or {}).get(step["op_id"])
            step["result"]["response"] = {**shared, **({"body": piece} if piece else {"batch": name}), **(whole if step is first else {})}
            if piece:
                self.keep_ends(step, *(end.get("position") for end in _piece_ends(piece)))
        self.sent += 1
        if definition is not None:
            import order_scope

            self.save()
            try:
                if not confirmed or not self.tools_idle():
                    raise Halt("ORDER_SCOPE_DEFINITIONS", "整批正式请求未得到原生成功结果或工具未 Idle")
                readback = order_scope.retest_definition_apply(definition, body, self.bridge.read)
            except (Halt, order_scope.ScopeRejected) as exc:
                for step in batch:
                    step["state"] = "unknown"
                self.save()
                raise Halt("STEP_UNKNOWN", {"readback": {"code": exc.code, "reason": exc.reason}, "steps": len(batch),
                                            "response": first["result"].get("response")}) from exc
            for step in batch:
                step["result"]["placement_definition_readback"] = readback
        self.settle_batch(batch, confirmed)

    def preview_batch(self, batch: list[dict[str, Any]]) -> bool:
        """通过返回 True；桥没有成片接口，或有路端没接到该接的对象，返回 False；其余停工，一段不建。轨道端没接上也停工。"""
        self.pending = []
        self.placement_definition = None
        track = batch[0]["work"] == "track"
        path = "/build/preview/network"
        payload = {"segments": list(map(_segment, batch))}
        self.prepare_placement_definition(batch[0], {}, route="/build/network", request_body=payload)
        try:
            status, body = self.bridge.call("POST", path, {}, body=payload, timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc
        if _no_preview(status, body):
            if self.placement_definition is not None:
                raise Halt("ORDER_SCOPE_DEFINITIONS", {"path": path, "status": status, "body": body})
            self.no_batch = True
            return False
        self.verify_placement_definition(status, body)
        pieces = _pieces(body, batch) if status == 200 else None
        verdict = body.get("verdict") if pieces else None
        if verdict not in ("pass", "needs_approval", "blocked"):
            raise Halt("PREVIEW_FAILED", {"path": path, "status": status, "body": body,
                                          "message": "这一批没有施工" + ("" if track else "；可用 --no-batch 逐段修")})
        whole = {k: v for k, v in body.items() if k not in ("segments", "input", "coverage")}
        for step in batch:
            step["result"].pop("preview", None)
        if verdict != "pass" and (blocking := self.clearable(body, batch, pieces.values())):
            self.check_warnings(body, batch, path)
            self.tear_down(blocking, batch)  # 一次拆完，整批重新预演
            return self.preview_batch(batch)
        records = self.inspect_demolition(body, batch, pieces.values()) if verdict != "blocked" else []
        if self.summary.get("build_allowed") is not True and (records or verdict == "needs_approval"):
            # 红灯下“补缺口不含拆改”等规则在逐段预演里，要拆东西的段交给它判。
            for step in [s for s in batch if pieces[s["op_id"]].get("willDemolish")] or batch:
                step["result"]["one_by_one"] = "红灯下要拆东西，逐段预演"
            self.save()
            return False
        if verdict == "needs_approval":
            if self.auto_demolition(body, records):
                # 只含道路和建筑：要拆东西的段改走逐段，各自预演记账。
                for step in [s for s in batch if pieces[s["op_id"]].get("willDemolish")] or batch:
                    step["result"]["one_by_one"] = "要拆道路或建筑，逐段预演记账"
                self.save()
                return False
            raise Halt("NEEDS_APPROVAL", {**whole, "path": path, "by_step": {
                op: {"count": piece.get("willDemolishCount", len(piece["willDemolish"])), "items": piece["willDemolish"]}
                for op, piece in pieces.items() if piece.get("willDemolish")},
                "message": "一段都没有建。市长按步批准后，把 items 写进对应步骤的 demolish_approval，这些步骤会单独修，其余仍成片修"})
        if verdict == "blocked":
            raise Halt("PREVIEW_BLOCKED", {**whole, "path": path, "by_step": {
                op: found for op, piece in pieces.items() if (found := [*(piece.get("errors") or []), *(piece.get("problems") or [])])},
                "message": f"{self.still_blocked(batch)}一段都没有建。" + (
                    "改方案复批。轨道不要改用 --no-batch：接着刚铺的那段往下铺，容易并成一段又被拒" if track
                    else "改方案复批，或用 --no-batch 逐段修，先建没问题的部分")})
        loose, ops = {}, {step["op_id"] for step in batch}
        for step in batch:
            planned, ends = _path(step), _piece_ends(pieces[step["op_id"]])
            apart = [list(planned[2 * i]) for i in step.get("joins", []) if not _joined(ends[i], _mates(step, i, batch), ops)]
            if apart:
                loose[step["op_id"]] = apart
        if loose and track:
            # 不退回逐段：逐段会接到差一层的轨道上，接着刚铺的往下铺又容易被拒。连续施工时由 build_batch 只把点到的几段改逐段。
            sites = {step["op_id"]: list(ends.values()) for step in batch if step["op_id"] in loose and (ends := {
                i: site for i, site in step.get("at_sites", {}).items() if list(_path(step)[2 * int(i)]) in loose[step["op_id"]]})}
            raise Halt("NOT_JOINED", {"path": path, "by_step": loose, "stations": sites, "message": (
                "一段都没有建。by_step 的端点在成片预演里没接上该接的轨道或站口（stations 写明是哪座站），多半是标高差了 5 m 以上。"
                "回读 rail_graph 里站口（车站自带轨道的端头）或所接轨道的高程，改方案里这几个端点的标高后复批")})
        if loose:
            # 成片接口按高度挑可接的路，逐段接口不看高度，常能接上。记进工单，续办时不再为这一批重试合批。
            for step in batch:
                step["result"]["one_by_one"] = loose
            self.save()
            return False
        self.check_warnings(body, batch, path)
        for step in batch:
            self.keep_ends(step, *(end.get("position") for end in _piece_ends(pieces[step["op_id"]])))
            step["result"].setdefault("preview", {}).update(
                {"verdict": verdict, **({key: body[key] for key in ("warnings", "cost") if body.get(key)} if step is batch[0] else {})})
        self.pending = records
        return True

    def settle_batch(self, batch: list[dict[str, Any]], confirmed: bool) -> None:
        """逐步回读判定，全部步骤一次落盘。整批都没建就退回待办，由 go 重新收批。"""
        if any(s["result"].get("placement_definition_baseline") and not s["result"].get("placement_definition_readback") for s in batch):
            for step in batch:
                step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "整批正式放置缺同一请求的原生定义复测，禁止重发", "steps": len(batch),
                                        "response": batch[0]["result"].get("response")})
        found, why = None, "桥工具一直没有空闲"
        try:
            if self.tools_idle():
                found = [self.site.find(step) for step in batch]
        except Halt as halt:
            why = {"code": halt.code, "reason": halt.reason}
        response = batch[0]["result"].get("response")
        if found is None:
            for step in batch:
                step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": why, "steps": len(batch), "response": response})
        if not confirmed and set(found) == {"missing"}:
            for step in batch:
                step["state"] = "pending"
            self.save()
            return
        wrong, loose = {}, {}
        for step, seen in zip(batch, found):
            op = step["op_id"]
            if seen != "built":
                wrong[op] = seen
            elif self.site.loose.get(op):
                loose[op] = self.site.loose[op]
            step["state"] = "failed" if op in wrong or op in loose else "ok"
        self.save()
        if wrong:
            raise Halt("READBACK_MISMATCH", {"by_step": wrong, "unjoined": loose, "response": response, "message": (
                "成片路网本应全有或全无，现场却只有一部分或一段都没有，可能被别的操作动过；没建成的步骤已停下")})
        if loose:
            raise Halt("NOT_JOINED", {"by_step": loose, "response": response,
                                      "message": "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办"})

    def tools_idle(self) -> bool:
        """空闲时返回 True。请求按先后处理，所以能读到状态就说明之前的写请求已经离开队列。"""
        for attempt in range(TOOL_WAIT_TRIES):
            if attempt:
                time.sleep(TOOL_WAIT_S)
            tools = self.bridge.read("/build/tools/status").get("tools")
            if isinstance(tools, list) and tools and all(tool.get("stage") == "Idle" for tool in tools):
                return True
        return False

    def settle(self, step: dict[str, Any], confirmed: bool) -> bool:
        """判定已发出的一步：建成返回 True，确认没建返回 False，说不清就停工。"""
        result = step["result"]
        if result.get("placement_definition_baseline") and not result.get("placement_definition_readback"):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "正式放置缺少同一请求的原生定义复测，禁止重发", "response": result.get("response")})
        if (result.get("order_scope") or {}).get("native_apply") and not result.get("scoped_demolition_readback"):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "原批准自长建筑的实际删除未完全证实，禁止重发或记实拆", "response": result.get("response")})
        obstacle = None
        try:
            idle = self.tools_idle()
            found = self.site.find(step) if idle else None
            if idle and found in (None, "deviated"):
                obstacle = self.site.facility_obstacle(step)
            why: Any = "桥工具一直没有空闲，或回读认不出这一步"
        except Halt as halt:
            found, why = None, {"code": halt.code, "reason": halt.reason}
        placement_readback = result.get("placement_definition_readback") or {}
        native_placement = placement_readback.get("construction") or placement_readback.get("regeneration")
        if native_placement is not None and (found != "built" or sc.voltage_edge_key(native_placement.get("root")) != sc.voltage_edge_key(
                self.site.facility_states.get(step["op_id"], {}).get("entity"))):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "原位建筑未独立对回本次原生再生成施工的实体，禁止重发",
                                        "found": found, "response": result.get("response")})
        if found is None:
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": obstacle.reason if obstacle else why, "response": result.get("response")})
        if found == "built":
            if self.parking_step:
                import order_scope

                try:
                    step["result"]["parking_readback"] = order_scope.retest_parking(self.park_scope, step, self.bridge.read,
                        **({"services": placement_readback["frontage_utilities"]} if "frontage_utilities" in placement_readback else {}))
                except order_scope.ScopeRejected as exc:
                    step["state"] = "unknown"
                    self.save()
                    raise Halt(exc.code, exc.reason) from exc
            self.done(step)
            if result.get("isolated_zone_dispatch"):
                self.complete_isolated_zone_settlement(step)
            return True
        if result.get("isolated_zone_dispatch"):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "原生隔离划改回读未证实整框完成，禁止重发",
                                        "found": found, "response": result.get("response")})
        if not self.parking_step and not confirmed and (step["result"].get("order_scope") or {}).get("native_apply"):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "公园限定名单请求结果未定，现场未证实已建，须独立核对，禁止重发",
                                        "found": found, "facility_state": obstacle.reason if obstacle else None,
                                        "response": result.get("response")})
        if obstacle:
            step["state"] = "failed"
            self.save()
            raise Halt("READBACK_MISMATCH", {"found": found, "facility_state": obstacle.reason, "response": result.get("response")})
        if found == "partial":  # 一步分几次发：做了一部分，剩下的接着发
            parts = step["result"]["parts"] = step["result"].get("parts", 0) + 1
            step.update(state="pending", was_sent=True)
            if confirmed:
                step["attempts"] = 0
            if parts > PARTS_MAX:
                step["state"] = "failed"
                self.save()
                raise Halt("RETRY_LIMIT", {"attempts": parts, **step["result"]})
            self.save()
            return False
        if step["expect"]["kind"] in (*CHANGE_KINDS, "transit_line"):
            step["result"].pop("removed", None)  # 现场确认没生效，之后不能当作删过、改过或建过
            if not step.get("was_sent"):
                step["result"].pop("sent_frame", None)
        if confirmed or (found == "deviated" and step["expect"]["kind"] in ("net", "building", "extractor", "upgrade", "building_upgrade",
                                                                            *city_plan.ROADWORK_KINDS)):
            step["state"] = "failed"
            self.save()
            raise Halt("READBACK_MISMATCH", {"found": found, "response": step["result"].get("response")})
        step["state"] = "pending"
        self.save()
        return False

    def complete_isolated_zone_settlement(self, step: dict[str, Any]) -> None:
        """Finish the separate durable fence from this order's saved native/grid receipt."""
        try:
            if bridge_guard.complete_isolated_zone(self.order, step, read=self.bridge.read,
                                                    lock_order=getattr(self, "definition_lock_order", self.order)):
                return
        except (bridge_guard.BridgeGuardError, work_order_lock.LockError) as exc:
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": "划区隔离围栏归档未确认，禁止重发",
                                       "code": exc.code, "reason": getattr(exc, "reason", str(exc))}) from exc
        step["state"] = "unknown"
        self.save()
        raise Halt("STEP_UNKNOWN", "现场划区已读回，但原生隔离围栏未完成独立归档，禁止重发")

    def grow(self, step: dict[str, Any]) -> None:
        """推进模拟，每段不超过 1 游戏小时，段间读停手线。目标帧落盘，续办只补剩下的时间。"""
        result = step["result"]
        _require_restored(self.site, self.order)
        lines = _stop_lines(self.plan, self.order["phase"], step.get("stop_lines"), jam_tolerance.of_order(self.order))
        if "target_frame" not in result:
            frame = _game_state(self.bridge, self.order)["simulation"]["frameIndex"]
            if lines["population_add_max"] is not None and not _city_growth_seed(self.order) and _city_growth_may_start(self.order):
                population = self.bridge.read("/city/overview").get("populationWithMoveIn")
                _keep_city_growth(self.order, {"population_with_move_in": population}, start=True)
            result.update(start_frame=frame, sent_revision=self.order["revision"], sent_at=now_iso(),
                          target_frame=frame + int(step["params"]["hours"] * FRAMES_PER_HOUR))
            step["state"] = "sent"
            self.save()
        def watch() -> list[str]:
            reading = {**_city_readings(self.bridge), "frame": _game_state(self.bridge, self.order)["simulation"]["frameIndex"]}
            base = _phase_growth_base(self.order, reading, own=self.order.get("growth_own"))
            result["readings"] = [*result.get("readings", []), {k: v for k, v in reading.items() if k != "queues"}][-100:]
            found = _breaches(reading, base, lines, self.order.setdefault("bottleneck_streak", []))
            self.save()
            return found

        finished, reasons = _advance(self.bridge, self.order, result, GROWTH_SEGMENT_H, self.spent, watch, self.sim_params)
        if finished:
            self.clock = _game_state(self.bridge, self.order)["simulation"]["frameIndex"]
            self.done(step)
        if reasons:
            raise Halt("STOP_LINE", {"reasons": reasons, "stop_lines": lines, "last": result["readings"][-1], "message": (
                "触到停手线，模拟已暂停。" + ("本步时间已走完" if finished else "本步没走完；处理掉原因后再次运行才会继续"))})


def _skippable(halt: Halt, kind: str) -> bool:
    """这个停工能不能记下跳过。预演没回音、回执缺内容、回读对不上的道路和建筑都不行。"""
    if kind == "tiles":  # 地买不到，后面的东西会落在未购地块上
        return False
    if halt.code == "PREVIEW_FAILED":
        return isinstance(halt.reason, dict) and 400 <= (halt.reason.get("status") or 0) < 500
    if halt.code == "READBACK_MISMATCH":
        return kind == "zone"
    return halt.code in SKIP_CODES or halt.code.startswith("TIA_") or halt.code.endswith("_APPROVAL_REQUIRED")


CITY_GROWTH_BASE = "city_growth_base"


def _rebased_growth(order: dict[str, Any]) -> bool:
    """旧工单中普通施工改过人口起点的证据。"""
    legacy = order.get("growth_base") or {}
    return "own" in legacy or legacy.get("rebased") is True or (order.get("growth_own") or {}).get("estimated") is True


def _city_growth_seed(order: dict[str, Any]) -> dict[str, Any]:
    """取全城实测起点。旧工单有估算痕迹时，旧起点不再可用。"""
    if CITY_GROWTH_BASE in order:
        base = order[CITY_GROWTH_BASE]
        return base if type(base.get("population")) is int else {}
    legacy = order.get("growth_base") or {}
    return {"population": legacy["population"]} if type(legacy.get("population")) is int and not _rebased_growth(order) else {}


def _city_growth_started(order: dict[str, Any]) -> bool:
    return any(step["expect"]["kind"] in ("zone", "sim") and (_was_sent(step) or step.get("was_built"))
               for step in order["steps"] + order.get("orphaned", []))


def _city_growth_may_start(order: dict[str, Any]) -> bool:
    reset = (order.get(CITY_GROWTH_BASE) or {}).get("reset_revision")
    if type(reset) is int and 0 < reset <= order["revision"]:
        return True
    return not _city_growth_started(order) and not (order.get("growth_base") and _rebased_growth(order))


def _keep_city_growth(order: dict[str, Any], reading: dict[str, Any], *, start: bool = False) -> dict[str, Any]:
    seed = _city_growth_seed(order)
    return _growth_base(order, CITY_GROWTH_BASE, reading, seed=seed) if seed or start else {}


def _phase_growth_base(order: dict[str, Any], reading: dict[str, Any], *, own: dict[str, Any] | None) -> dict[str, Any]:
    _keep_city_growth(order, reading, start=_city_growth_may_start(order))
    return _growth_base(order, "growth_base", reading, own=own)


def _growth_base(holder: dict[str, Any], key: str, reading: dict[str, Any], seed: dict[str, Any] | None = None,
                 own: dict[str, Any] | None = None) -> dict[str, Any]:
    """本期人口上限从哪个人口数算起，和停手线用同一口径（含迁入中），否则原有的在途人口会被算成新增。

    等于当时的人口减去本期已带来的人（own，见 settle_growth）。读到整数才落盘：把读不到写进去，之后读数恢复了也永远按“读不到”停。
    人口掉到起点以下时起点跟着降，免得掉下去的那部分变成多出来的额度。
    """
    base, now, people = holder.get(key) or seed, reading["population_with_move_in"], (own or {}).get("people", 0)
    start = now - people if type(now) is int else now
    if not base or type(base.get("population")) is not int:
        base = {"population": start, **({"own": people} if people else {})}
    elif type(start) is int and start < base["population"]:
        base = {**base, "population": start}
    if type(base["population"]) is int:
        holder[key] = base
    if own and "frame" in reading:
        own["frame"] = reading["frame"]  # 看着走过的时间照常算数，下次从这一帧之后才算断开过
    return base


def _growth_rate(snapshot: dict[str, Any]) -> dict[str, float]:
    """本存档的户数口径：中密每格（折到 1 级）、低密每栋几户，和户均人数（含迁入中）。快照读不到的不给。"""
    housing = city_facts.sections(snapshot).get("housing") or {}
    block = snapshot.get("buildings")
    size: dict[str, float] = defaultdict(float)
    for item in (block.get("buildings") if isinstance(block, dict) else None) or []:
        if item.get("kind") == "residential" and (found := GROWN_HOME.search(str(item.get("prefab")))):
            size[found[1].lower()] += _home_size(found)
    homes = {kind: ((housing.get("byDensity") or {}).get(kind) or {}).get("homes") for kind in size}
    out = {kind: homes[kind] / size[kind] for kind in size if homes[kind]}
    households = (housing.get("total") or {}).get("households")
    people = (snapshot.get("city_overview") or {}).get("populationWithMoveIn")
    return {**out, "persons": max(PERSONS_MIN, people / households)} if out and households and type(people) is int else {}


def _home_size(found: re.Match[str]) -> float:
    level = 1 + city_capacity.PER_LEVEL * (int(found[2]) - 1)
    return 1.0 if found[1] == "Low" else int(found[3]) * int(found[4]) * level


def _own_people(bridge: _Bridge, order: dict[str, Any]) -> tuple[int | None, str]:
    """(本期住宅分区里已长出的住宅住满约多少人, 怎么估的)；估不出时人数为 None，后一项写原因。

    方案改掉、现场还在的旧分区也算。按现有等级算，升级增加的户也是本期的。
    """
    zones = [s for s in [*order["steps"], *order["orphaned"]]
             if s["expect"]["kind"] == "zone" and "residential" in s["expect"]["zone"].lower()]
    if any(s.get("tia") for s in zones):
        return None, "本期含高密住宅，没有实测的户数口径"
    rate, seen, homes = order.get("growth_rate") or {}, set(), 0.0
    for x0, z0, x1, z1 in {tuple(s["expect"]["rect"]) for s in zones}:
        radius = math.ceil(dist((x0, z0), (x1, z1)) / 2)
        near = bridge.read("/city/buildings/near", x=(x0 + x1) / 2, z=(z0 + z1) / 2, radius=radius, limit=300)
        if radius > 1000 or near.get("matched", 0) > len(near["buildings"]):  # 桥一次最多查 1000 m、列 300 栋
            return None, "有分区太大或楼太多，现场的楼没列全"
        for item in near["buildings"]:
            entity = item["entity"]["index"], item["entity"]["version"]
            if item.get("kind") != "residential" or entity in seen or not _inside(*_xz(item["position"]), (x0, z0, x1, z1)):
                continue
            seen.add(entity)
            found = GROWN_HOME.search(str(item["prefab"]))
            if not found or found[1].lower() not in rate:
                return None, (f"{item['prefab']} 认不出户数" if not found else
                              "工单没有本存档的户数口径（旧程序编的，或快照缺住房统计），重新采集并 compile 后再估")
            homes += rate[found[1].lower()] * _home_size(found)
    if not seen:
        return 0, "本期分区里还没长出住宅"
    return math.ceil(homes * rate["persons"]), f"本期分区里 {len(seen)} 栋住宅约 {homes:.0f} 户，每户 {rate['persons']:.2f} 人"


def _still_watched(last: int | None, frame: int) -> bool:
    """离上次读停手线不超过一段推进：被打断、额度用完或放开后剩下的那一段会自己走完，仍算看着走的。"""
    return last is not None and -SIM_SLACK_FRAMES <= frame - last <= GROWTH_SEGMENT_H * FRAMES_PER_HOUR + SIM_SLACK_FRAMES


def settle_growth(bridge: _Bridge, order: dict[str, Any], *, counting: bool = True) -> None:
    """续跑时把人口上限的起点换成“现在的人口减去本期已经带来的人”，别的分期这段时间带来的不算进来。只改 order，由调用方存盘。

    本期带来的人（growth_own）按现场已长出的住宅估，只增不减，反复停、重编、换批次都清不掉。只有上次读停手线以后城市自己走过
    （超过一段推进，见 _still_watched）才换起点；看着走过的时间仍按全城增量算，停下立刻再跑起点不动。估不出、读不到人口的，
    起点不动，等于仍按旧口径从严。读回旧档的按现场重估。counting 为假时先不定起点，等放地或推进时再定，等待的时间就不算本期的。
    """
    known = order.get("growth_own") or {}
    frame, last = _game_state(bridge, order)["simulation"]["frameIndex"], known.get("frame")
    if "growth_base" in order and "unknown" not in known and _still_watched(last, frame):
        return
    now = bridge.read("/city/overview").get("populationWithMoveIn")
    if type(now) is not int:
        return
    people, basis = _own_people(bridge, order)
    kept = known.get("people", 0)
    if people is None:
        order["growth_own"] = {**known, "people": kept, "frame": frame, "unknown": basis}
        return
    if kept > people and frame >= (last or 0):
        people, basis = kept, known["basis"]
    _keep_city_growth(order, {"population_with_move_in": now})
    order["growth_own"] = {"people": people, "frame": frame, "estimated": True, "basis": basis}
    started = order.pop("growth_base", None) is not None or people > 0
    if counting and started:
        _growth_base(order, "growth_base", {"population_with_move_in": now}, own=order["growth_own"])


def growth_note(order: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """回执里的人口额度：方案上限、本期已带来多少、怎么估的。没有上限或没续跑过的不写。"""
    own, cap = order.get("growth_own"), next(p for p in plan["phases"] if p["no"] == order["phase"]).get("population_add_max")
    if not own or cap is None or not (own["people"] or "growth_base" in order or "unknown" in own):
        return {}
    basis = f"估不出本期自己带来多少人，仍从原来的开工人口算起：{own['unknown']}" if "unknown" in own else f"估算：{own['basis']}"
    return {"population_quota": {"cap": cap, "own": own["people"], "left": max(0, cap - own["people"]), "basis": basis}}


def _game_state(bridge: _Bridge, order: dict[str, Any]) -> dict[str, Any]:
    state = bridge.read("/state")
    if state.get("cityLoaded") is not True or state.get("isLoading") is not False:
        raise Halt("CITY_NOT_READY", state)
    if order["city_name"] and state.get("cityName") != order["city_name"]:
        raise Halt("CITY_MISMATCH", f"工单属于 {order['city_name']}，游戏里是 {state.get('cityName')}")
    return state


def _in_group(step: dict[str, Any], links: dict[str, Any]) -> bool:
    """快速路、匝道和预制立交要成组建完，城市不能带着半套走。"""
    expect = step["expect"]
    if expect["kind"] != "net" or step["work"] != "road":
        return expect["kind"] == "interchange"
    link = links.get(step["source"], {})
    return bool(link.get("ramp") or link.get("class") == "expressway"
                or city_plan._is_ramp(expect["prefab"]) or city_plan._is_expressway(expect["prefab"]))


def _half_roadworks(steps: list[dict[str, Any]], plan: dict[str, Any], skip: set[str]) -> str | None:
    """改建和它配套的新路、退区和它的拆楼，要么都做完，要么都没动。"""
    groups = [(f"改建 {item['id']}", {item["id"], *(item.get("with") or [])}) for item in plan.get("roadworks") or []]
    groups += [(f"退区 {item['id']}", {item["id"]}) for item in plan.get("dezones") or []]
    for name, ids in groups:
        group = [s for s in steps if s["source"] in ids and s["op_id"] not in skip]
        done = sum(s["state"] == "ok" for s in group)
        if done < len(group) and any(map(_was_sent, group)):
            return f"{name} 这一组只做了 {done}/{len(group)}"
    return None


def _why_hold(bridge: _Bridge, order: dict[str, Any], plan: dict[str, Any], skip: set[str], growing: str | None = None) -> str | None:
    """城市现在能不能放开走：能返回 None，不能返回是哪一条。只读，不改工单，不发控制请求。growing 是走到一半的推进步骤。"""
    unsettled = [step["op_id"] for step in order["steps"] if step["state"] in ("sent", "unknown", "failed") and step["op_id"] != growing]
    if unsettled:
        return f"还有没了结的步骤：{'、'.join(unsettled[:10])}"
    links = {link["id"]: link for link in plan.get("links", [])}
    group = [step for step in order["steps"] if step["op_id"] not in skip and _in_group(step, links)]
    done = sum(step["state"] == "ok" for step in group)
    # 重编后步骤都回到待办，发出过的（was_sent）说明现场可能已经动了这一组。
    if done < len(group) and any(map(_was_sent, group)):
        return f"快速路、匝道和立交这一组只建了 {done}/{len(group)}"
    if half := _half_roadworks(order["steps"], plan, skip):
        return half
    if order.get("restore") or "lines_before" in order:
        trial = copy.deepcopy(order)  # 核对会改清单条目和步骤结果，只在副本上做
        gaps = _restore_gaps(_Site(bridge, trial), trial)
        if gaps:
            return "拆掉或切开的还没还回去：" + "；".join(str(gap["problem"]) for gap in gaps[:5])
    population = bridge.read("/city/overview").get("population")
    if type(population) is not int or population <= 0:
        return f"城里还没有居民（人口读数 {population}），放开会让设施缺员减产"
    return None


def _forced_note(sim: dict[str, Any]) -> dict[str, Any]:
    """界面按住的暂停不算停住：它记着原来在跑，解除后自己恢复速度，/sim/control 清不掉这个记忆。"""
    reason = sim.get("forcedPause")
    return {"forced_pause": reason, "note": (
        f"游戏正被 {reason} 按住（弹窗或窗口失焦），解除后可能自己恢复运行，而且没有停止帧；解除后看一眼，在跑就手动暂停")
    } if reason else {}


def _hand_back(hold: sim_hold.Hold, code: str, blocked: Callable[[], str | None] | None, stopped: bool,
               hours: Callable[[], float] = lambda: sim_hold.RUN_ON_H, *, restore_original: bool = False, keep_original_pause: bool = False,
               release_deadline: float | None = None) -> dict[str, Any]:
    """短暂停的收尾，返回回执里的 simulation。blocked 为 None 表示这个停工代码须保持暂停。

    这里出的错只记在返回值里，不盖掉原来的停工代码。
    """
    try:
        if not stopped:
            return {"released": False, "why": "没有停下过游戏，或发了暂停却没停稳"}
        why = f"{code} 须保持暂停"
        if blocked is not None:
            why = blocked()
            if why is None:
                if keep_original_pause:
                    sim = hold.simulation()
                    if sim.get("forcedPause") or sim["paused"] is not True:
                        return {"released": False, "why": "游戏暂停状态已变化，交由现场确认", **_forced_note(sim)}
                    if not hold.was_running:
                        return {"released": False, "why": "开始前游戏已暂停", **hold.restore()}
                if restore_original or not hold.was_running:
                    result = hold.restore()
                    return {"released": hold.was_running and result["paused"] is False, **result}
                duration = hours()
                if release_deadline is not None and time.monotonic() >= release_deadline:
                    return {"released": False, "why": "已到本次观察时间上限"}
                return {"released": True, **hold.release(duration)}
        if restore_original:
            return {"released": False, "why": why}
        # 别人取消了暂停、或推进中途读写失败时游戏可能还在跑。SIM_HELD 不动：本段的停止帧要等解除后走完。
        keep = code in ("SIM_HELD", "POPUP_NEEDS_MAYOR")  # 再发暂停会清掉本段停止帧
        return {"released": False, "why": why, **({} if keep else _forced_note(hold.pause()))}
    except (sim_hold.HoldError, Halt, bridge_guard.BridgeGuardError) as exc:
        stop = {"stop_line": exc.reason} if isinstance(exc, Halt) and exc.code == "STOP_LINE" else {}
        return {"released": False, "why": "放开条件未通过，或控速指令没有确认", "error": str(exc), **stop}


def _half_grown(job: _Run) -> dict[str, Any] | None:
    """额度用完时正停在走到一半的那个推进步骤。"""
    return next((s for s in job.order["steps"] if s["op_id"] == job.at and s["expect"]["kind"] == "sim" and s["state"] == "sent"), None)


def _segment_left(clock: dict[str, Any], bridge: _Bridge, order: dict[str, Any]) -> float:
    """推进到一半放开时最多走一段，也不越过目标帧；下次续办先停下读停手线再接着走。"""
    left = clock["target_frame"] - _game_state(bridge, order)["simulation"]["frameIndex"]
    return round(max(0.1, min(left / FRAMES_PER_HOUR, GROWTH_SEGMENT_H)), 3)


def _loaded_identity(state: dict[str, Any] | None) -> tuple[Any, ...] | None:
    state = state or {}
    session = state.get("session")
    if not isinstance(session, dict):
        return None
    city, guid, generation = state.get("cityName"), session.get("sessionGuid"), session.get("loadGeneration")
    if (state.get("cityLoaded") is True and state.get("isLoading") is False and isinstance(city, str) and city
            and isinstance(guid, str) and guid.strip("0- \t\n\r") and type(generation) is int and generation >= 0):
        return city, guid, generation
    return None


def _paused_scene(state: dict[str, Any] | None, *, settled_speed: bool = True) -> tuple[Any, ...] | None:
    identity = _loaded_identity(state)
    if identity is None:
        return None
    sim, session = state.get("simulation"), state["session"]
    if not isinstance(sim, dict):
        return None
    frame, edits = sim.get("frameIndex"), session.get("editsSinceCheckpoint")
    speeds = (sim.get("selectedSpeed"), sim.get("effectiveSpeed")) if settled_speed else (sim.get("selectedSpeed"),)
    if (sim.get("paused") is True and sim.get("forcedPause") is None and type(frame) is int and frame >= 0
            and type(edits) is int and edits >= 0 and all(type(speed) in (int, float) and speed == 0 for speed in speeds)):
        return *identity, frame, edits
    return None


def _native_pause_speed(observation: dict[str, Any] | None, scene: tuple[Any, ...], state: dict[str, Any]) -> float | None:
    """只采信桥在同一原生 POST 内证明的运行转暂停，以及独立 GET 的停稳读回。"""
    if not observation or observation.get("transition") != "ACTIVE_TO_SELECTED_PAUSE":
        return None
    before = local_traffic_observe._dict(observation.get("before"))
    after = local_traffic_observe._dict(observation.get("after"))
    live = state["simulation"]

    def no_timer_or_interface_pause(sim: dict[str, Any]) -> bool:
        timer = sim.get("autoPauseTargetFrame")
        return (type(timer) is int and timer == 0 and sim.get("forcedPauseKnown") is True
                and "forcedPause" in sim and sim["forcedPause"] is None)

    if not all(no_timer_or_interface_pause(row) for row in (before, after, live)):
        return None
    clock = {"sessionGuid": scene[1], "loadGeneration": scene[2], "frameIndex": scene[3], "editsSinceCheckpoint": scene[4]}
    if any(type(row.get(field)) is not type(expected) or row[field] != expected
           for row in (before, after) for field, expected in clock.items()):
        return None
    selected, effective = before.get("selectedSpeed"), before.get("effectiveSpeed")
    after_selected, after_effective = after.get("selectedSpeed"), after.get("effectiveSpeed")
    if (type(selected) not in (int, float) or not 0 < selected <= 8
            or type(effective) not in (int, float) or not 0 < effective <= 8
            or type(after_selected) not in (int, float) or after_selected != 0
            or type(after_effective) not in (int, float) or not 0 <= after_effective <= 8
            or "pausedFrame" not in observation):
        return None
    paused_frame = observation["pausedFrame"]
    if (after_effective == 0 and (type(paused_frame) is not int or paused_frame != scene[3])
            or after_effective > 0 and paused_frame is not None):
        return None
    return float(selected)


def _require_safe_paused_scene(bridge: _Bridge, order: dict[str, Any],
                               scene: tuple[Any, ...] | None, *, bridge_version: str | None = None,
                               handshake: dict | None = None) -> tuple[dict[str, Any], str]:
    """锁内核对当前停稳、清场、四线，并返回读数后的状态与事实来源桥版本。"""
    import definition_evidence

    initial_state = _game_state(bridge, order)
    if scene is None or _paused_scene(initial_state) != scene:
        raise Halt("PAUSE_SCENE_CHANGED", "暂停期间场景或载入已变化，或暂停速度未稳定")
    if handshake is None and bridge_version in (None, *definition_evidence.BRIDGE_VERSIONS):
        handshake = bridge.read("/ping")
    if bridge_version is None:
        bridge_version = (handshake or {}).get("version")
    scoped_definitions = bridge_version in definition_evidence.BRIDGE_VERSIONS
    if scoped_definitions and (handshake or {}).get("version") != bridge_version:
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "原生定义桥握手与交还版本不符")
    initial_tools = bridge.read("/build/tools/status", **({"sample": "cleanup"} if scoped_definitions else {}))
    if not sim_hold.tools_clear(initial_tools, bridge_version=bridge_version, state=initial_state, handshake=handshake):
        raise Halt("TOOLS_BUSY", "尚未确认所有施工工具空闲且无残留")
    stops = {"stop_lines": dict.fromkeys(local_traffic_observe.STOP_FIELDS), "issues": []}

    def read_stop(path: str, **params: Any) -> dict[str, Any]:
        raw = bridge.read(path, **params)
        if path == "/city/vehicles":
            deadlocks = raw.get("deadlocks")
            count = deadlocks.get("count") if isinstance(deadlocks, dict) else None
            if type(count) is int and count > 0:
                raise Halt("STOP_LINE", {"deadlocks": count, "sample": deadlocks.get("items")})
            if (type(count) is not int or count != 0 or deadlocks.get("items") != [] or "area" not in raw or raw["area"] is not None
                    or "frameIndex" in raw and (type(raw["frameIndex"]) is not int or raw["frameIndex"] != scene[-2])):
                raise Halt("STOP_LINES_UNVERIFIED", "缺少完整的同帧全城死锁读数")
        return raw

    if not local_traffic_observe._read_stop_lines(read_stop, {"city_name": scene[0], "frame": scene[-2]}, stops):
        positive = any(type(value) is int and value > 0 for value in stops["stop_lines"].values())
        raise Halt("STOP_LINE" if positive else "STOP_LINES_UNVERIFIED", stops)
    if scoped_definitions and stops["bridge_version"] != bridge_version:
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "原生定义握手与同帧停手线的桥版本不同")
    final_tools = bridge.read("/build/tools/status", sample="cleanup") if scoped_definitions else None
    final_state = _game_state(bridge, order)
    if _paused_scene(final_state) != scene:
        raise Halt("PAUSE_SCENE_CHANGED", "安全检查期间场景或载入已变化")
    if scoped_definitions:
        sim = final_state["simulation"]
        timer = sim.get("autoPauseTargetFrame")
        if (sim.get("forcedPauseKnown") is not True or "forcedPause" not in sim or sim["forcedPause"] is not None
                or type(timer) is not int or timer != 0):
            raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "清场后没有确认原生暂停来源和定时停止状态")
        baseline = definition_evidence.tool_baseline(initial_tools, state=initial_state, handshake=handshake)
        if (baseline is None or not definition_evidence.newer_sample(initial_tools, final_tools)
                or not sim_hold.tools_clear(final_tools, bridge_version=bridge_version, state=final_state, baseline=baseline, handshake=handshake)):
            raise Halt("PAUSE_DEFINITIONS_UNVERIFIED", "交还前未读到同一暂停帧的新清场样本和不变的原生定义基线")
    elif stops["bridge_version"] in definition_evidence.BRIDGE_VERSIONS:
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "定义桥版本未在暂停交还前对齐")
    return final_state, stops["bridge_version"]


def _require_safe_pause_handoff(bridge: _Bridge, order: dict[str, Any], hold: sim_hold.Hold, frame: int, *,
                                bridge_version: str | None = None) -> None:
    """核对同一停稳现场和本轮暂停归属，再交还原速度。"""
    running = hold.running_state or {}
    before = local_traffic_observe._dict(running.get("simulation"))
    before_edits = local_traffic_observe._dict(running.get("session")).get("editsSinceCheckpoint")
    selected, effective = before.get("selectedSpeed"), before.get("effectiveSpeed")
    scene = _paused_scene(hold.paused_state, settled_speed=False)
    if scene is None or scene[:3] != _loaded_identity(hold.first_state) or scene[-2] != frame:
        raise Halt("PAUSE_SCENE_CHANGED", "暂停期间场景或载入已变化，或暂停速度未稳定")
    handshake = None
    if bridge_version is None:
        handshake = bridge.read("/ping")
        bridge_version = handshake.get("version")
    final_state, facts_version = _require_safe_paused_scene(bridge, order, scene, bridge_version=bridge_version, handshake=handshake)
    if bridge_version is not None and bridge_version != facts_version:
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "暂停握手与同帧原生事实的桥版本不一致")
    bridge_version = facts_version
    if bridge_version in sim_hold.NATIVE_PAUSE_VERSIONS:
        speed = _native_pause_speed(hold.pause_observation, scene, final_state)
        if speed is None:
            raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "原生暂停归属、双零速或定时器状态未核实")
        hold.speed = speed
        return
    if bridge_version != "0.9.0-searoc.12" or hold.pause_observation is not None or "autoPauseTargetFrame" in final_state["simulation"]:
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "桥版本与暂停证据不一致，无法确认交还条件")
    # 定时器在处理 /state 请求前检查是否到期；同帧交接不会跨过未来的停止帧。
    if (scene[:3] != _loaded_identity(running) or before.get("frameIndex") != frame
            or type(before_edits) is not int or before_edits != scene[-1]
            or type(selected) not in (int, float) or not 0 < selected <= 8 or selected != hold.speed
            or type(effective) not in (int, float) or not effective > 0
            or before.get("paused") is not False or before.get("forcedPause") is not None):
        raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "没有同一载入、同一原生帧的运行到暂停证据，无法排除定时器先到点")


def _partial_pause_problem(hold: sim_hold.Hold, job: _Run) -> str | None:
    """部分结束只在本轮没发送、原场景未变且完成原生安全核对时恢复原速度。"""
    if hold.origin != "running" or not hold.was_running:
        return "接单前已暂停，保留原暂停状态"
    if job.red or job.sent:
        return "本轮有正式操作或属红灯专项，保持暂停"
    if why := _why_hold(job.bridge, job.order, job.plan, job.skip):
        return why
    _require_safe_pause_handoff(job.bridge, job.order, hold, job.clock)
    return None


def _close_run(hold: sim_hold.Hold, job: _Run | None, code: str, *,
               bridge: _Bridge | None = None, order: dict[str, Any] | None = None) -> dict[str, Any]:
    if job:
        if code == "PHASE_PARTIAL":
            return _hand_back(hold, code, lambda: _partial_pause_problem(hold, job), hold.since is not None, restore_original=True)
        growing = _half_grown(job) if code == "LIMIT_REACHED" else None

        def blocked() -> str | None:
            if job.red and code == "LIMIT_REACHED" and any(map(_was_sent, job.order["steps"])):
                return "补缺口单或治堵单还没做完，接着续办"
            return _why_hold(job.bridge, job.order, job.plan, job.skip, growing and growing["op_id"])

        return _hand_back(hold, code, blocked if code in RELEASE_CODES else None, True, lambda: (
            _segment_left(growing["result"], job.bridge, job.order) if growing else RED_RUN_ON_H if job.red else sim_hold.RUN_ON_H))
    if hold.since is None or code not in RESTORE_CODES:
        return _hand_back(hold, code, None, hold.since is not None)
    try:
        if hold.was_running:
            if bridge is None or order is None:
                raise Halt("PAUSE_OWNERSHIP_UNVERIFIED", "没有持锁的预检回读上下文")
            version = bridge.read("/ping").get("version")
            paused = local_traffic_observe._dict((hold.paused_state or {}).get("simulation"))
            if version in sim_hold.NATIVE_PAUSE_VERSIONS or hold.pause_observation is not None or "autoPauseTargetFrame" in paused:
                _require_safe_pause_handoff(bridge, order, hold, paused.get("frameIndex"), bridge_version=version)
        back = hold.restore()
        if back["paused"]:
            return {"released": False, "why": back.get("note") or "发了恢复指令，游戏仍停着", **back,
                    **_forced_note(hold.simulation())}
    except Halt as exc:
        return {"released": False, "why": "未达到恢复原状的条件", "handoff_guard": {"code": exc.code, "reason": exc.reason}}
    except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
        return {"released": False, "why": "恢复原状的指令没有确认", "error": str(exc)}
    return {"released": True, **back}


class _Ready(NamedTuple):
    summary: dict[str, Any]  # 体检摘要
    frame: int
    plan: dict[str, Any]
    registered: bool  # 基准档已在回滚台账登记，可以用脚本读回
    held: dict[str, str]  # 项目编号 → 等市长定什么


def _check_baseline(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]]) -> None:
    """同名旧档或别的城市的档不能当回滚基准。"""
    named = [save for save in saves if save.get("name") == baseline]
    if not named:
        raise Halt("BASELINE_NOT_FOUND", f"存档列表里没有 {baseline}；请暂停游戏，用 rollback_slots.py save 存基准档，再以它给出的槽名运行")
    for save in named:
        # C# 的 "o" 格式有 7 位小数。
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(save.get("lastModified")))
        try:
            fresh = datetime.fromisoformat(text).astimezone() >= datetime.fromisoformat(order["compiled_at"])
        except ValueError:
            fresh = False
        if fresh and order["city_name"] in (None, save.get("cityName")):
            return
    raise Halt("BASELINE_STALE", {"required": {"cityName": order["city_name"], "saved_after": order["compiled_at"]}, "found": named,
                                  "message": f"{baseline} 不是本城在本次 compile 之后存的档；请暂停游戏，用 rollback_slots.py save 重新存，再以它给出的槽名运行"})


def _check_registered(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]], lock_path: str,
                      session: dict[str, Any]) -> None:
    """只看城名和时间会放过同名的另一座城市、别的工单的基准，也看不出这个槽后来被快速存档盖过。"""
    try:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(lock_path)) or {"slots": {}}
    except work_order_lock.LockError as exc:
        raise Halt("BASELINE_NOT_REGISTERED", str(exc)) from exc
    slot = ledger["slots"].get(baseline, {})
    if slot.get("session_guid") != session.get("sessionGuid") or any(
            slot.get(key) != order[key] for key in ("save_id", "synthetic", "wo_id", "revision")) or not any(
            save.get("name") == baseline and save.get("local") is True and save.get("lastModified") == slot.get("saved_at")
            for save in saves):
        raise Halt("BASELINE_NOT_REGISTERED", f"{baseline} 没有登记为本工单 revision {order['revision']} 的基准，登记的不是游戏里这座城市，或登记后存档又变过；"
                                              "请暂停游戏，用 rollback_slots.py save --lock-token … 存基准档，再以它给出的槽名运行")


def _check_lock(order: dict[str, Any], bridge: _Bridge) -> dict[str, Any]:
    lock = bridge_guard.validate_work_order_lock(bridge.token)
    wrong = [key for key in ("save_id", "run_id", "wo_id", "synthetic", "revision") if lock[key] != order[key]]
    if wrong:
        raise Halt("LOCK_MISMATCH", f"锁与工单的 {', '.join(wrong)} 不一致")
    return lock


def _check_skip(order: dict[str, Any], plan: dict[str, Any], skip: set[str], reason: str | None) -> None:
    """只许跳过别的步骤不依赖的划区和设施步骤。"""
    if not skip:
        return
    if not _text(reason):
        raise Halt("SKIP_INVALID", "--skip 须同时用 --skip-reason 写明原因")
    needed = {ref for line in plan.get("transit", []) for ref in [*city_plan._line_stops(line), line.get("depot")]}
    needed |= {item["id"] for item in plan.get("relocations") or []}
    steps = {step["op_id"]: step for step in order["steps"]}
    bad = sorted(op for op in skip if op not in steps or steps[op]["state"] != "pending" or op in needed or not (
        steps[op]["route"] == "/build/zone"
        or steps[op]["route"] in PLACE_ROUTES and steps[op]["expect"]["kind"] in ("building", "transit_stop")))
    if bad:
        raise Halt("SKIP_INVALID", f"这些步骤不能跳过：{', '.join(bad)}。只有尚未发出、没有线路依赖的划区和设施步骤可以点名跳过")


def _check_snapshot_age(order: dict[str, Any], frame: int) -> None:
    """短暂停时城市在两轮之间自己走，编工单用的快照太旧就不能照着建。本工单推进走过的不算。"""
    taken = order["snapshot_frame"]
    if frame < taken:
        raise Halt("SAVE_ROLLED_BACK", "游戏帧号比编工单用的快照还小，说明读回了旧档；"
                                       "请先用 verify 核对，再 revision 加一、重新采集并 compile")
    grown = []
    for step in order["steps"]:
        result = step["result"]
        if step["expect"]["kind"] != "sim":
            continue
        if step["state"] == "ok":
            grown.append(result["target_frame"])
        elif result.get("readings"):  # 没走完的算到最后一次读数那一帧（最多差一段），之后别人推进的照算
            grown.append(min(result["readings"][-1]["frame"], result["target_frame"]))
    hours = (frame - max([taken, *grown])) / FRAMES_PER_HOUR
    if hours > SNAPSHOT_STALE_H:
        raise Halt("SNAPSHOT_STALE", f"现场比编工单用的快照（或本工单推进走到的位置）晚了 {hours:.1f} 游戏小时，超过 "
                                     f"{SNAPSHOT_STALE_H:g}；须 revision 加一、重新采集并跑 full 体检，再 compile 本期")


def _parking_latest_frame(order: dict[str, Any]) -> int:
    frame = order.get("snapshot_frame")
    if type(frame) is not int or frame < 0:
        raise Halt("WORK_ORDER_STALE", "停车场分窗只能使用具备原生帧的正式工单快照")
    return frame + int(SNAPSHOT_STALE_H * FRAMES_PER_HOUR)


def _check_order(order: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """一张工单的离线核对：批准、容许条件、会诊扣留、步骤和方案一致。返回 (方案, 扣着的项目 → 等市长定什么)。"""
    plan = city_plan.load_plan(order["plan"])
    if "_expanded" in plan:
        raise Halt("PLAN_INVALID", "方案原文含程序保留字段 _expanded，须用原方案重新编单")
    plan = plan_rework.expanded(plan)
    approval = Path(order["approval"])
    approved = load_json(str(approval)) if approval.is_file() else None
    refused = city_plan.check_approval(plan, approved, order["phase"])
    if refused:
        raise Halt(*refused.split(": ", 1))
    if wrong := jam_tolerance.read(approved)[1]:  # 写错了不能悄悄当没写
        raise Halt("JAM_TOLERANCE_INVALID", "批准文件的 jam_tolerance：" + "；".join(wrong))
    try:
        held = consultation.active_holds(plan, order["plan"], order["phase"], approved)
        held = {child: why for name, why in held.items() for child in plan_rework.with_children(plan, [name])}
    except (OSError, ValueError) as exc:  # 记录读不懂就不知道该扣什么，不开工
        raise Halt("HOLD_UNREADABLE", str(exc)) from exc
    fixed = _plan_steps(plan, order["phase"])
    if (order["plan_sha256"] != city_plan.plan_sha256(plan) or len(fixed) != len(order["steps"])
            or any(ours.get(key) != value for ours, theirs in zip(order["steps"], fixed) for key, value in theirs.items())):
        raise Halt("WORK_ORDER_STALE", "工单步骤与批准的方案不一致，须重新 compile")
    return plan, held


def _settle_initial_popup(bridge: _Bridge, order: dict[str, Any], hold: sim_hold.Hold | None, *,
                          allow_popup_dismiss: bool = True) -> dict[str, Any]:
    """核对当前城市，按原授权处理能识别的弹窗，然后读回模拟状态。"""
    state = _game_state(bridge, order)
    sim = state["simulation"]
    if popups.held(sim):
        if hold and not allow_popup_dismiss:
            hold.origin, hold.forced_by, hold.first_state = "interface_paused", sim.get("forcedPause"), state
            raise Halt("POPUP_NEEDS_MAYOR", "接单前界面已按住模拟，未关闭界面或改变倍速")
        popups.clear_then_pause(bridge, hold)
    elif hold:
        hold.pause(sim, state=state)
    else:
        return state
    return _game_state(bridge, order)


def _preflight(order: dict[str, Any], bridge: _Bridge, baseline: str, skip: set[str] = frozenset(),
               hold: sim_hold.Hold | None = None, skip_reason: str | None = None, *, parking: bool = False,
               park_preview_only: bool = False, facility_scope: bool = False) -> _Ready:
    """开工前逐项核对，缺一即停。先查离线项，都通过才访问游戏；给了 hold（短暂停）就在这时自己停下。"""
    _require_local_traffic_settled(order)
    plan, held = _check_order(order)
    _check_skip(order, plan, skip, skip_reason)
    lock = _check_lock(order, bridge)
    summary = _facility_audit_summary(order) if parking or park_preview_only or facility_scope else _audit_summary(order)
    if not BASELINE_SLOT.fullmatch(baseline):
        raise Halt("BASELINE_INVALID", "基准档须为 pre_wo_slot_1 至 pre_wo_slot_5")
    if hold and type(order.get("snapshot_frame")) is not int:
        raise Halt("WORK_ORDER_STALE", "工单没有记快照帧号（旧版工单，或快照里没有 state.simulation），"
                                       "短暂停须重新采集、体检并 compile")

    if parking or park_preview_only:
        state = _game_state(bridge, order)
        if parking and popups.held(state["simulation"]):
            raise Halt("POPUP_NEEDS_MAYOR", "停车场单项施工需要普通暂停，保持现有界面和倍速")
    else:
        state = _settle_initial_popup(bridge, order, hold, allow_popup_dismiss=False)
    sim = state["simulation"]
    growing = next((s for s in order["steps"] if s["state"] != "ok" and s["op_id"] not in skip), {}).get("route") == "/sim/run"
    if sim["paused"] is not True and (park_preview_only or not growing):
        raise Halt("GAME_NOT_PAUSED", "须先暂停游戏再施工")
    saves = bridge.read("/game/saves")["saves"]
    _check_baseline(order, baseline, saves)
    if state.get("session"):
        _check_registered(order, baseline, saves, lock["lock_path"], state["session"])
    if hold:
        _check_snapshot_age(order, sim["frameIndex"])
    return _Ready(summary, sim["frameIndex"], plan, bool(state.get("session")), held)


def run(wo_path: str | Path, lock_token: str, baseline: str, *, max_ops: int = 40, max_seconds: float = 90.0,
        without_preview: str | None = None, tia_receipt: Any = None, gap_fill_approval: Any = None, no_batch: bool = False,
        skip: Iterable[str] = (), skip_reason: str | None = None, brief: bool = False, zone_anyway: str | None = None,
        keep_going: bool = False, wanted: Callable[[dict[str, Any]], bool] | None = None, bottlenecks_max: int = 0,
        sim_params: dict[str, Any] | None = None, settle: bool = True, housing_night: str | None = None,
        park_water: dict[str, Any] | None = None, park_preview_only: bool = False, parking_step: str | None = None,
        parking_utilities: dict[str, Any] | None = None, parking_short_window: bool = False,
        transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """keep_going、wanted、sim_params、bottlenecks_max 供 build_campaign.py 连续施工：没建成且现场没变的步骤记 result.blocked
    后继续；wanted 返回假的步骤这次不做；sim_params 并进推进模拟的请求；bottlenecks_max 是放地时容许的瓶颈数（死锁仍须为 0）；
    settle 为假时人口上限的起点由连续施工自己定（settle_growth）；housing_night 是市长准许夜里放住宅的原话。
    """
    path = Path(wo_path)
    order = load_json(str(path))
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    hold = sim_hold.Hold(bridge.call) if brief else None
    job = None
    try:
        if order["synthetic"] and transport is None:
            raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能对着真实游戏施工")
        if park_preview_only and (hold or not park_water):
            raise Halt("ORDER_SCOPE_PREVIEW", "公园诊断要求已暂停及本单供水证据，不能使用 --brief")
        skip = set(skip)
        parking = parking_step is not None
        if parking or parking_utilities is not None or parking_short_window:
            if (not _text(parking_step) or not isinstance(parking_utilities, dict) or
                    max_ops < 1 or any((brief, skip, skip_reason, without_preview, gap_fill_approval, zone_anyway,
                                        keep_going, wanted, park_water, park_preview_only, sim_params, housing_night))):
                raise Halt("ORDER_SCOPE_WORK", "须点名一个停车场并附局部三网回执；保持已经暂停的现场，不能混用免预演或其他施工选项")
        earlier = {} if parking else _earlier_orders(path.parent, order["proposal_id"], order["phase"])
        ready = _preflight(order, bridge, baseline, skip, hold, skip_reason, parking=parking, park_preview_only=park_preview_only,
                           **({"facility_scope": True} if park_water is not None else {}))
        if not parking:
            _inherit(order, earlier, city_plan.demolished_lines(ready.plan, order["phase"]))
        job = _Run(path, order, bridge, ready, max_ops=min(1, max_ops) if parking else max_ops, max_seconds=max_seconds,
                   without_preview=without_preview if _text(without_preview) else None, receipt=tia_receipt,
                   gap_approval=plan_rework.approved_steps(ready.plan, gap_fill_approval), no_batch=no_batch, skip=skip, skip_reason=skip_reason, hold=hold,
                   zone_anyway=zone_anyway if _text(zone_anyway) else None, bottlenecks_max=bottlenecks_max,
                   keep_going=keep_going, wanted=wanted,
                   sim_params=sim_params, settle=settle, housing_night=housing_night,
                   park_water=parking_utilities if parking else park_water, parking_step=parking_step,
                   parking_window_baseline=baseline if parking_short_window else None)
        if park_preview_only:
            job.park_preview_only()
            stop = {"code": "PARK_PREVIEW_ONLY", "reason": "原生预演诊断已留证，未建拆"}
        else:
            job.go()
            stop = {"code": "PARKING_STEP_DONE", "reason": "只完成并回读点名停车场，其他步骤留在原工单"} if parking else {"code": "PHASE_DONE",
                    "reason": "除点名跳过的步骤外，本期步骤全部完成" if job.skipped else "本期步骤全部完成"}
            # 连续施工会记下没建成的、略过这次不做的，这种工单不能写成完工。
            if (keep_going or wanted) and (left := [s for s in order["steps"] if s["state"] != "ok" and s["op_id"] not in job.skipped]):
                codes = Counter(s["result"]["blocked"]["code"] for s in left if "blocked" in s["result"])
                stop = {"code": "PHASE_PARTIAL", "reason": f"本期还有 {len(left)} 步没建成："
                        f"跳过 {sum(codes.values())} 步{dict(codes) if codes else ''}，这次不做 {len(left) - sum(codes.values())} 步"}
    except Halt as halt:
        stop = {"code": halt.code, "reason": halt.reason}
        native_failure = halt.reason.get("native_failure") if isinstance(halt.reason, dict) else None
        recovery = native_failure.get("recovery", {}) if isinstance(native_failure, dict) else {}
        if recovery.get("action") == "REGISTERED_BASELINE_REVIEW" and job and ready.registered:
            stop["rollback"] = (f"以 rollback_slots.py restore --slot {baseline} --lock-token … 只读预览回滚影响。"
                                "原生写入围栏未解时，桥也拒绝读档；经市长批准后由市长载入已核的登记基准，再用新载入重采和编单。")
        elif halt.code in ("STEP_FAILED", "READBACK_MISMATCH", "RETRY_LIMIT") and ready.registered:
            stop["rollback"] = (f"现场不能补救时，可回到本工单的基准档：rollback_slots.py restore --slot {baseline} --lock-token …，"
                                "先看它列出会丢弃什么，再加 --execute。执行器不会自己读档；读回后按它给的新 revision 重新采集并 compile")
    except sim_hold.HoldError as exc:
        stop = {"code": exc.code, "reason": exc.reason}
    except bridge_guard.BridgeGuardError as exc:
        stop = {"code": exc.code, "reason": str(exc)}
    if hold and job and stop["code"] == "LIMIT_REACHED" and _half_grown(job):
        try:
            job.check_lines()  # 放开前再读一次停手线，免得上次读数之后已经出了事
        except Halt as halt:
            stop = {"code": halt.code, "reason": halt.reason}
        except bridge_guard.BridgeGuardError as exc:
            stop = {"code": exc.code, "reason": str(exc)}
    blocked = {step["op_id"]: step["result"]["blocked"]["code"] for step in order["steps"] if "blocked" in step["result"]}
    waiting: dict[str, list[str]] = defaultdict(list)  # 等市长定什么 → 扣着的步骤
    for step in order["steps"]:
        if blocked.get(step["op_id"]) == MAYOR_HOLD:
            waiting[step["result"]["blocked"]["reason"]].append(step["op_id"])
    if blocked and stop["code"] == "PHASE_DONE":
        stop["reason"] = "除列出步骤外，本期步骤全部完成" + ("；有步骤扣着等市长，见 mayor_hold" if waiting else "")
    pause_observation = hold.pause_observation if hold else None
    held = {"simulation": {**_close_run(hold, job, stop["code"], bridge=bridge, order=order), "paused_seconds": hold.seconds()},
            "simulation_pause_origin": hold.origin} if hold else {}
    if pause_observation is not None:
        held["simulation_pause_observation"] = pause_observation
    if hold and "stop_line" in held["simulation"]:
        stop = {"code": "STOP_LINE", "reason": held["simulation"]["stop_line"]}
    local_report = ((getattr(job, "park_scope", None) or {}).get("report") or {})
    audit_findings = {key: local_report[key] for key in ("full_blockers", "full_health_blockers", "full_audit_steps", "audit_status", "outside_work_order_health",
                                                       "outside_work_order_manual", "site_power_check") if key in local_report}
    assessment_receipt = {"order_assessment": audit_findings} if "full_health_blockers" in audit_findings else {}
    if job:
        order["last_stop"] = {**stop, **held, **popups.receipt(bridge), **rework_run.open_note(order), **assessment_receipt,
                              "op_id": job.at, "at": now_iso()}
        job.save()
    return {"ok": stop["code"] in ("PHASE_DONE", "PARKING_STEP_DONE", "LIMIT_REACHED", "PARK_PREVIEW_ONLY"), "wo_id": order["wo_id"], **stop,
            "op_id": job and job.at, "sent": job.sent if job else 0, "states": _states(order),
            "skipped": job.skipped if job else [], **held, **popups.receipt(bridge), **assessment_receipt,
            **({"interventions": job.interventions} if job and job.interventions else {}),
            **({"blocked": blocked} if keep_going or blocked else {}),
            **({"mayor_hold": dict(waiting)} if waiting else {}),
            **({"parking_readback": next(s["result"]["parking_readback"] for s in order["steps"] if s["op_id"] == parking_step)}
               if stop["code"] == "PARKING_STEP_DONE" else {}),
            **(growth_note(order, job.plan) if job else {}), **rework_run.open_note(order),
            **({"relocations": moved} if (moved := rework_run.summary(order)) else {}),
            "demolished": _demolished_brief(job.demolished, job.zoned) if job else [],
            **({"zoned_over": {step["op_id"]: _zoned_note(step["result"]["zoned_over"]) for step in job.zoned}}
               if job and job.zoned else {}),
            "orphaned": [step["op_id"] for step in order["orphaned"]]}


# ------------------------------------------------------------------ 只观察

def observe(wo_path: str | Path, lock_token: str, out_path: str | Path, *, hours: float, interval: float = GROWTH_SEGMENT_H,
            max_seconds: float = 90.0, population_add_max: int | None = None, brief: bool = False,
            sim_params: dict[str, Any] | None = None, settle: bool = True, stop_on_faults: bool = True,
            handoff_on_faults: bool = False, preserve_pause: bool = False,
            transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """持锁按规定时间观察，不施工。额度用完时用同一个 out 再跑会接着走。

    独立命令默认把新增阳性立即交回给调用方。同一 out 续办时沿用原目标帧；已在报告中的持续阳性不反复交回。
    施工调用方默认仍按四项触线停止，缺读始终停。
    人口上限的起点以工单为准：工单里有起点的，每次读数都把起点和读到哪一帧写回工单，下次不管是谁接着跑都从这里算；
    没有起点的（还没放地，或在等放量条件）只记在 out 里，不写回。
    """
    order, out = load_json(str(wo_path)), Path(out_path)
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    log = load_json(str(out)) if out.is_file() else {}
    identity = {key: order[key] for key in ("save_id", "run_id", "synthetic", "revision")}
    if log.get("wo_id") != order["wo_id"] or preserve_pause and log.get("work_order_identity") != identity:
        log = {}
    if not log or log.get("finished"):  # 接连几次短观察也要能凑满瓶颈的连续时段
        streak = log.get("bottleneck_streak", order.get("bottleneck_streak", []))
        log = {"wo_id": order["wo_id"], "hours": hours, "readings": [], "bottleneck_streak": list(streak)}
    if preserve_pause:
        log["work_order_identity"] = identity
    log["fault_handling"] = ("STOP_ON_FAULTS" if stop_on_faults else
                             "REPORT_AND_HANDOFF" if handoff_on_faults else "REPORT_AND_OBSERVE")
    deadline = time.monotonic() + max_seconds
    hold = sim_hold.Hold(bridge.call) if brief else None
    try:
        if order["synthetic"] and transport is None:
            raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能推进真实游戏")
        if not hours > 0 or not interval > 0:
            raise Halt("BAD_INPUT", "--hours 和 --interval 须大于 0")
        if preserve_pause and (not math.isfinite(hours) or not math.isfinite(interval) or min(hours, interval) < 0.1):
            raise Halt("BAD_INPUT", "--hours 和 --interval 须为有限值且不少于原生最短 0.1 游戏小时")
        if preserve_pause and (not math.isfinite(max_seconds) or max_seconds < 0):
            raise Halt("BAD_INPUT", "--max-seconds 须为非负有限值")
        _check_lock(order, bridge)
        if preserve_pause:
            sim = _game_state(bridge, order)["simulation"]
            if hold and not sim.get("forcedPause"):
                sim = hold.pause(sim)
        else:
            sim = _settle_initial_popup(bridge, order, hold)["simulation"]
        if "target_frame" not in log:
            if sim["paused"] is not True:
                raise Halt("GAME_NOT_PAUSED", "须先暂停游戏再开始观察")
            log.update(start_frame=sim["frameIndex"], target_frame=sim["frameIndex"] + int(hours * FRAMES_PER_HOUR))
        _require_restored(_Site(bridge, order), order)
        # 工单里收紧过的停手线对观察同样有效。
        plan = city_plan.load_plan(order["plan"])
        lines = _stop_lines(plan, order["phase"], _written_lines(order, population_add_max), jam_tolerance.of_order(order))
        log["stop_lines"] = lines
        # 没走完的读数文件里的起点，只有工单里没有、且紧接着那次观察时才用；隔了一阵再来的，那是别的分期带人之前的数。
        if "growth_base" in order or not (log["readings"] and _still_watched(log["readings"][-1]["frame"], sim["frameIndex"])):
            log.pop("base", None)
        settle_before_base = settle and "base" not in log
        if settle_before_base and not preserve_pause:
            settle_growth(bridge, order)
        log["growth_own"] = order.get("growth_own")

        def watch() -> list[str]:
            nonlocal settle_before_base
            reading = _city_readings(bridge, incident_sources=True, repair_observe=preserve_pause)
            sim = _game_state(bridge, order)["simulation"]
            reading["frame"] = sim["frameIndex"]
            prior = log["readings"][-1] if log["readings"] else {}
            log["readings"].append(reading)
            incidents = repair_incidents.observed(reading)
            log.setdefault("last_positive_incidents", {}).update(incidents)
            if preserve_pause and settle_before_base:
                try:
                    settle_growth(bridge, order)
                except (Halt, bridge_guard.BridgeGuardError):
                    _save(out, log)
                    raise
                log["growth_own"] = order.get("growth_own")
                settle_before_base = False
            base = _growth_base(log, "base", reading, order.get("growth_base"), log["growth_own"])
            found = _breaches(reading, base, lines, log.setdefault("bottleneck_streak", []), stop_on_faults=stop_on_faults)
            _save(out, log)
            city_base = _keep_city_growth(order, reading)
            saved = {CITY_GROWTH_BASE: city_base} if city_base else {}
            if "growth_base" in order and type(base["population"]) is int:
                saved.update(growth_base=base, growth_own=log["growth_own"] or {})
            if saved:
                _save(Path(wo_path), {**load_json(str(wo_path)), **saved})
            if handoff_on_faults and not found and not sim.get("forcedPause"):
                new = [key for key in incidents if type(prior.get(key)) is not int or prior[key] <= 0]
                if new:
                    raise Halt("REPAIR_INCIDENT", {"new": new, "message": "已记录故障和处置方向，交回安排抢修与独立工单"})
            return found

        params = sim_params
        if preserve_pause and hold and hold.was_running:
            params = {**(sim_params or {}), "speed": hold.speed}
        _, reasons = _advance(bridge, order, log, min(interval, GROWTH_SEGMENT_H), lambda: time.monotonic() >= deadline,
                              watch, params, preserve_observe_pause=preserve_pause)
        stop = {"code": "STOP_LINE", "reason": reasons} if reasons else {"code": "OBSERVE_DONE", "reason": "观察时间走完"}
    except (Halt, sim_hold.HoldError) as halt:
        stop = {"code": halt.code, "reason": halt.reason}
    except bridge_guard.BridgeGuardError as exc:
        stop = {"code": exc.code, "reason": str(exc)}
    held = {}
    if hold:
        try:
            already_read = isinstance(stop["reason"], dict) and stop["reason"].get("observed") is True
            if stop["code"] == "LIMIT_REACHED" and not already_read and (found := watch()):
                stop = {"code": "STOP_LINE", "reason": found}
        except Halt as halt:
            stop = {"code": halt.code, "reason": halt.reason}
        except bridge_guard.BridgeGuardError as exc:
            stop = {"code": exc.code, "reason": str(exc)}
        release_hours = sim_hold.RUN_ON_H

        def can_release() -> str | None:
            nonlocal release_hours
            if preserve_pause and stop["code"] == "OBSERVE_DONE":
                return "已到原观察目标帧"
            if preserve_pause and time.monotonic() >= deadline:
                return "已到本次观察时间上限"
            if preserve_pause and hold.was_running:
                frame = _game_state(bridge, order)["simulation"]["frameIndex"]
                release_hours = _bounded_observe_hours(log["target_frame"] - frame, min(interval, GROWTH_SEGMENT_H))
                if release_hours < 0.1:
                    return "原观察窗口已到或余量不足 0.1 游戏小时"
            elif stop["code"] == "LIMIT_REACHED":
                release_hours = _segment_left(log, bridge, order)
            return None

        free = can_release if stop["code"] in ("OBSERVE_DONE", "LIMIT_REACHED", "REPAIR_INCIDENT") else None
        held["simulation"] = _hand_back(hold, stop["code"], free, hold.since is not None, lambda: release_hours,
                                        keep_original_pause=preserve_pause,
                                        release_deadline=deadline if preserve_pause else None)
        held["simulation_pause_origin"] = hold.origin
    if bridge.popups:
        log["popups"] = [*log.get("popups", []), *bridge.popups]
    finished = stop["code"] in ("OBSERVE_DONE", "STOP_LINE") or (
        stop["code"] == "REPAIR_INCIDENT" and log["readings"][-1]["frame"] >= log["target_frame"] - SIM_SLACK_FRAMES)
    log.update(stop=stop, finished=finished)
    _save(out, log)
    return {"ok": stop["code"] in ("OBSERVE_DONE", "LIMIT_REACHED", "REPAIR_INCIDENT"), "wo_id": order["wo_id"], **stop, "out": str(out),
            "fault_handling": log["fault_handling"], "last_positive_incidents": log.get("last_positive_incidents", {}),
            **(growth_note(order, plan) if "growth_own" in log else {}),
            "readings": len(log["readings"]), "last": log["readings"][-1] if log["readings"] else None, **held, **popups.receipt(bridge)}


# ------------------------------------------------------------------ 核对与状态

def _states(order: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for step in order["steps"]:
        counts[step["state"]] = counts.get(step["state"], 0) + 1
    return counts


def status(order: dict[str, Any]) -> dict[str, Any]:
    following = next((s for s in order["steps"] if s["state"] != "ok"), None)
    return {**{key: order[key] for key in ("wo_id", "phase", "save_id", "run_id", "synthetic", "revision", "last_stop")},
            "steps": len(order["steps"]), "states": _states(order), **rework_run.open_note(order),
            "next": following and {key: following[key] for key in ("seq", "op_id", "route", "state", "attempts")}}


VERIFY_ZONE_KINDS = ("zone", "dezone")


class _VerifyGrid:
    """一次 verify 的分区读数、进度和前后现场证据。"""

    def __init__(self, site: _Site, total: int, progress: Callable[[int, int], None] | None) -> None:
        self.site, self.progress = site, progress
        self.started = time.monotonic()
        order = site.order
        self.identity = {key: order.get(key) for key in ("wo_id", "save_id", "run_id", "synthetic", "revision", "snapshot_sha256")}
        # 有些逐项回读会记实际坐标，摘要应当标识核对前交进来的那份工单。
        canonical = json.dumps(order, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.identity["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.stats: dict[str, Any] = {"status": "unverifiable", "before": None, "after": None, "final": None,
                                      "reads": 0, "state_reads": 0, "cells": None, "checked": 0, "total": total, "read_seconds": 0.0}

    def _state(self, when: str) -> dict[str, Any]:
        self.stats["state_reads"] += 1
        state = self.site.bridge.read("/state")
        sim = state.get("simulation")
        sim = sim if isinstance(sim, dict) else {}
        session = state.get("session")
        facts = session if isinstance(session, dict) else {}
        point = self.stats[when] = {"city_name": state.get("cityName"), "city_loaded": state.get("cityLoaded"),
                                    "is_loading": state.get("isLoading"), "frame": sim.get("frameIndex"), "paused": sim.get("paused"),
                                    "session_present": session is not None, "session_guid": facts.get("sessionGuid"),
                                    "load_generation": facts.get("loadGeneration"), "instigator_guid": facts.get("instigatorGuid"),
                                    "loaded_frame": facts.get("loadedFrameIndex"), "edits_since_checkpoint": facts.get("editsSinceCheckpoint")}
        return point

    def _same_state(self, when: str) -> None:
        point = self._state(when)
        changed = [name for name, before in self.stats["before"].items() if type(point[name]) is not type(before) or point[name] != before]
        if changed:
            raise Halt("VERIFY_STATE_CHANGED", {"message": "核对期间现场发生变化，请重新暂停并核对", "changed": changed, "when": when})

    def capture(self) -> None:
        if self.progress is not None:
            self.progress(0, self.stats["total"])
        before = self._state("before")
        if before["city_loaded"] is not True or before["is_loading"] is not False:
            raise Halt("CITY_NOT_READY", "请等游戏完整读档后重跑核对")
        city = before["city_name"]
        if not _text(city) or self.site.order.get("city_name") not in (None, city):
            raise Halt("CITY_MISMATCH", {"work_order_city": self.site.order.get("city_name"), "found": city})
        if before["paused"] is not True or type(before["frame"]) is not int or before["frame"] < 0:
            raise Halt("VERIFY_PAUSED_FRAME_REQUIRED", "请暂停游戏，并在核对期间保持暂停")
        if before["session_present"]:
            guid = before["session_guid"]
            generation = before["load_generation"]
            if not _text(guid) or not guid.strip("0- ") or type(generation) is not int or generation < 0:
                raise Halt("VERIFY_SESSION_UNAVAILABLE", "桥没有返回可核对的存档会话和加载代次")
            try:
                book = work_order_lock.read_ledger(work_order_lock.ledger_path(bridge_guard.DEFAULT_LOCK_PATH))
            except work_order_lock.LockError as exc:
                raise Halt("BASELINE_NOT_REGISTERED", str(exc)) from exc
            key = work_order_lock.city_key(self.site.order["save_id"], self.site.order["synthetic"])
            bound = ((book or {}).get("cities") or {}).get(key)
            if bound and bound.get("session_guid") != guid:
                raise Halt("CITY_MISMATCH", {"save_id": self.site.order["save_id"], "expected_session_guid": bound.get("session_guid")})
        self.stats["reads"] += 1
        read_started = time.monotonic()
        try:
            cells = self.site.bridge.read("/city/zoning/cells")
        finally:
            self.stats["read_seconds"] = round(time.monotonic() - read_started, 3)
        if isinstance(cells.get("cells"), list):
            self.stats["cells"] = len(cells["cells"])
        self._same_state("after")
        try:
            self.site.verify_grid = Grid(cells, validate=True)
        except ValueError as exc:
            raise Halt("VERIFY_GRID_UNAVAILABLE", str(exc)) from exc

    def counted(self, step: dict[str, Any]) -> None:
        if step["expect"]["kind"] in VERIFY_ZONE_KINDS:
            self.stats["checked"] += 1
            count, total = self.stats["checked"], self.stats["total"]
            if self.progress is not None and (count == total or count % 50 == 0):
                self.progress(count, total)

    def finish(self) -> None:
        self._same_state("final")
        self.stats["status"] = "verified" if self.stats["before"]["session_present"] else "legacy_city_name_and_frame"

    def evidence(self) -> dict[str, Any]:
        self.stats["elapsed_seconds"] = round(time.monotonic() - self.started, 3)
        return {"work_order": self.identity, "checked_at": datetime.now().astimezone().isoformat(timespec="microseconds"), "zoning_grid": self.stats}


def verify_park_water(order: dict[str, Any], op_id: str, role: str, snapshot: str | None = None,
                      lock_token: str | None = None, transport: Callable[..., Any] | None = None, *,
                      parking: bool = False, parking_short_window: bool = False) -> dict[str, Any]:
    """Use the existing read-only verifier's role and the compiled facility geometry."""
    import order_scope

    if role != "snapshot-analyst" or snapshot or lock_token or (parking_short_window and not parking):
        raise Halt("ORDER_SCOPE_ROLE", "设施管网由采数席按正式工单只读取证，不带 --snapshot 或施工锁")
    plan, held = _check_order(order)
    summary = _facility_audit_summary(order)
    step = next((s for s in order["steps"] if s["op_id"] == op_id), None)
    if step is None or step["source"] in held or not (parking or order_scope.park_candidate(summary, order, step, set())):
        raise Halt("ORDER_SCOPE_WORK", "只可采集已批准且未发送的单独公园步骤；其它同工单待办须先核清")
    bridge = _Bridge(role, None, transport)
    try:
        if parking:
            order_scope.parking_pending(order, op_id)
            window = {"latest_frame": _parking_latest_frame(order)} if parking_short_window else {}
            return order_scope.parking_evidence(summary, order, step, plan, bridge.read, **window)
        return order_scope.capture_park_water(summary, order, step, plan, _layout(plan), bridge.read)
    except order_scope.ScopeRejected as exc:
        raise Halt(exc.code, exc.reason) from exc


def verify_facility_services(order: dict[str, Any], op_id: str, role: str, transport: Callable[..., Any] | None = None) -> dict:
    import order_scope

    if role != "snapshot-analyst":
        raise Halt("ORDER_SCOPE_ROLE", "正式设施后续三网由采数席只读取证")
    step = next((s for s in order["steps"] if s["op_id"] == op_id and s.get("expect", {}).get("kind") == "building"), None)
    if step is None:
        raise Halt("ORDER_SCOPE_WORK", "没有符合核销范围的原工单设施步骤")
    try:
        evidence = order_scope.readback_construction_facility_services(step, _Bridge(role, None, transport).read)
    except order_scope.ScopeRejected as exc:
        raise Halt(exc.code, exc.reason) from exc
    return {"ok": True, "kind": "construction_facility_services", "binding": order_scope._park_binding(order, step), "evidence": evidence}


def parking_short_window_template(order: dict[str, Any], op_id: str, *, approved_by: str | None = None,
                                  evidence: str | None = None) -> dict[str, Any]:
    import order_scope

    _, held = _check_order(order)
    if op_id in held:
        raise Halt(MAYOR_HOLD, held[op_id])
    try:
        template = order_scope.parking_short_window_template(order, order_scope.parking_pending(order, op_id))
        if approved_by is not None or evidence is not None:
            if not _text(approved_by) or not _text(evidence):
                raise Halt("ORDER_SCOPE_AUTHORIZATION", "须同时提供已获授权的批准人和原话或授权证据")
            template.update(approved_by=approved_by, evidence=evidence)
        return template
    except order_scope.ScopeRejected as exc:
        raise Halt(exc.code, exc.reason) from exc


def verify(order: dict[str, Any], *, role: str, lock_token: str | None = None, baseline: dict[str, Any] | None = None,
           transport: Callable[..., Any] | None = None, include: Callable[[dict[str, Any]], bool] | None = None,
           progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """逐项比对现场与工单，只读，不改工单。给了施工前快照才判断多出来的路。
    include 仅筛选验收项，现场回读仍可用完整工单判断搬迁后的旧址。

    unjoined 是建成了却没有接上的路端，unmet 是方案里两条路该相接、现场却没有共用路口的地方，crossed 是方案里上下分层、现场
    却接成路口的地方，islands 是只互相接通、没接到本期以外任何道路的路段，unchecked 是周边路段太多、接合没核对成的步骤，
    orphaned 是方案改过后仍留在现场的旧成果。有一项不空都不算完成。

    not_working 是建成了却挂接不上路、水、电、污，或应出力而出力为 0 的设施，不空也不算完成。function_unjudged 是还判断不了的
    （建成后模拟没走满 1 游戏小时，或读不到）；function 为 unjudged 时 complete 只说明建到了，不说明能用。

    有划区/退区就保持同一暂停帧。旧桥只能核对城市名和帧，不能证明加载代次。
    """
    site = _Site(_Bridge(role, lock_token, transport), order)
    if include is not None:
        order = {**order, "steps": [step for step in order["steps"] if include(step)]}
    steps = [step for step in order["steps"] if step["route"] not in (None, "/sim/run")]
    total = sum(step["expect"]["kind"] in VERIFY_ZONE_KINDS for step in (*steps, *order["orphaned"]))
    if not total:
        return _verify_site(site, order, steps, baseline)
    grid = _VerifyGrid(site, total, progress)
    try:
        grid.capture()
        out = _verify_site(site, order, steps, baseline, grid)
        grid.finish()
    except (Halt, bridge_guard.BridgeGuardError) as exc:
        out = {"wo_id": order["wo_id"], "complete": False, "code": exc.code, "reason": getattr(exc, "reason", str(exc)),
               "built": [], "missing": [], "deviated": [], "unverifiable": [step["op_id"] for step in steps],
               "recorded_ok_but_missing": [], "orphaned": [step["op_id"] for step in order["orphaned"]],
               "unjoined": {}, "unmet": [], "crossed": [], "islands": [], "unchecked": [], "extra": None,
               "function": "unjudged", "not_working": [], "function_unjudged": []}
    return {**out, "verification": grid.evidence()}


def _verify_site(site: _Site, order: dict[str, Any], steps: list[dict[str, Any]], baseline: dict[str, Any] | None,
                 grid: _VerifyGrid | None = None) -> dict[str, Any]:
    found: dict[str, list[str]] = {"built": [], "missing": [], "deviated": [], "unverifiable": []}
    lost = []
    for step in steps:
        verdict = site.find(step) or "unverifiable"
        if verdict == "partial":  # 退区只退了一部分，验收结果记为偏差
            verdict = "deviated"
        found[verdict].append(step["op_id"])
        if verdict == "missing" and step["state"] == "ok":
            lost.append(step["op_id"])
        if grid is not None:
            grid.counted(step)
    unjoined = {op: ends for op, ends in site.loose.items() if ends}
    joints = _wrong_joints(order, set(found["built"]), site.seen, site.nodes, site.blind, site.reworked())
    facility_states = dict(site.facility_states)
    left = []
    for step in order["orphaned"]:
        if site.find(step) in ("built", None) or site.facility_obstacle(step):
            left.append(step["op_id"])
        if grid is not None:
            grid.counted(step)
    working = _functions(site, order, set(found["built"]))
    known = set(found["deviated"])
    for op, state in facility_states.items():
        if op in known:
            working["not_working"].append({"op_id": op, "prefab": state["prefab"], "reasons": [state["message"]]})
    if working["not_working"]:
        working["function"] = "not_working"
    out = {"wo_id": order["wo_id"],
           "complete": not (found["missing"] or found["deviated"] or found["unverifiable"] or unjoined or any(joints.values()) or left
                            or working["not_working"]),
           **found, "unjoined": unjoined, **joints, "orphaned": left, "recorded_ok_but_missing": lost, "extra": None, **working}
    if facility_states:
        out["facility_states"] = facility_states
    if opened := rework_run.open_note(site.order):
        out.update(opened, complete=False)
    if receipts := [s["op_id"] for s in order["steps"] if s["result"].get("verified") == "receipt_only"]:
        out["receipt_only"] = receipts  # 桥读不回升级标志，只认回执，验收时到游戏里看
    if baseline is not None:
        out["extra"] = _extra_roads(order, site, baseline)
        out["complete"] = out["complete"] and not out["extra"]
    return out


def _facility_readings(node: Any, section: str) -> Iterable[tuple[str, dict[str, Any]]]:
    """城市事实分区里各设施自己的读数条目（带 entity 的对象）。"""
    if isinstance(node, dict):
        if isinstance(node.get("entity"), dict):
            yield section, node
        else:
            for value in node.values():
                yield from _facility_readings(value, section)
    elif isinstance(node, list):
        for value in node:
            yield from _facility_readings(value, section)


def _no_output(prefab: str, section: str, item: dict[str, Any], totals: dict[str, Any]) -> str | None:
    """应出力而出力为 0。电厂按调度出力，闲着是正常的，只看发电能力；太阳能和风电还看天气，不判能力。

    totals 是该分区的全城合计：没人用水、没有污水时，泵和排污口出力为 0 是正常的。
    """
    # 夜间太阳能、无风的风机效率和能力都是 0，是正常的；没接线由告警图标抓。
    if section == "electricity" and any(word in prefab.casefold() for word in ("solar", "wind")):
        return None
    if item.get("efficiencyPercent") == 0:
        return "运行效率为 0"
    if section not in ("water", "electricity"):
        return None
    for key, what, demand in (("capacity", "能力", None), ("lastProduction", "出力", "freshConsumption"),
                              ("lastProcessed", "处理量", "sewageConsumption")):
        if key == "capacity" and item.get("type") == "garbage":
            continue  # 焚烧发电的能力随待烧垃圾量变化，暂时没垃圾就是 0
        if (demand is None or section == "water" and totals.get(demand) != 0) and item.get(key) == 0:
            return f"{what}为 0"
    return None


def _functions(site: _Site, order: dict[str, Any], built: set[str]) -> dict[str, Any]:
    """已建成的设施能不能用。图标和出力只在模拟走过之后更新。"""
    steps = [s for s in order["steps"] if s["op_id"] in built and s["expect"]["kind"] == "building"]
    broken: list[dict[str, Any]] = []
    unjudged: list[dict[str, Any]] = []
    if not steps:
        return {"function": "none", "not_working": broken, "function_unjudged": unjudged}
    try:
        state = site.bridge.read("/state")
        frame = state["simulation"]["frameIndex"]
        notes = site.bridge.read("/city/notifications", limit=1000)
        rows = notes["notifications"]
        wanted = ("water", "electricity", "garbage", "education", "healthcare", "safety")
        try:
            status, body = site.bridge.call("GET", "/city/facts", {"lists": True, "limit": 5000, "sections": ",".join(wanted)})
        except bridge_guard.BridgeTransportError:
            status, body = 0, None
        facts = city_facts.sections({city_facts.BLOCK: body}) if status == 200 else {}
        partial = any(name not in facts for name in wanted)  # 旧桥、报错、读档后旧值、分区失败
        readings = [pair for name, data in facts.items() for pair in _facility_readings(data, name)]
        for step in steps:
            expect, op, prefab = step["expect"], step["op_id"], step["expect"]["prefab"]
            spot = tuple(step["result"].get("placed_at") or expect["at"])
            found = site.buildings_at(spot, prefab, max(_tolerance(expect), BUILDING_NEAR_M))
            entity = min(found, key=lambda b: dist(_xz(b["position"]), spot), default={}).get("entity")
            if not entity:
                unjudged.append({"op_id": op, "reason": "读不到这座设施的实体编号"})
                continue

            def same(other: Any) -> bool:
                return isinstance(other, dict) and (other.get("index"), other.get("version")) == (
                    entity.get("index"), entity.get("version"))

            reasons = sorted({row["type"] for row in rows if same(row.get("target")) and FAULT_ICONS.search(str(row.get("type")))})
            sent = step["result"].get("sent_frame")
            fresh = sent is not None and frame - sent < FRAMES_PER_HOUR
            if not fresh:
                reasons += sorted({why for section, item in readings if same(item.get("entity"))
                                   for why in [_no_output(prefab, section, item, facts[section])] if why})
            if reasons:
                broken.append({"op_id": op, "prefab": prefab, "reasons": reasons})
            elif fresh:
                unjudged.append({"op_id": op, "reason": "刚建完，模拟还没走满 1 游戏小时，尚未能判断"})
            # 水电污设施本该有自己的读数条目，没有就是出力没读过，不能算能用。
            elif partial or step.get("work") in city_plan.UTILITY_SERVICES and not any(
                    same(item.get("entity")) for _, item in readings):
                unjudged.append({"op_id": op, "reason": "读不到出力，未核实"})
            elif notes.get("total", len(rows)) > len(rows):
                unjudged.append({"op_id": op, "reason": "告警图标超过一次能列出的数量"})
    except (Halt, KeyError, TypeError) as exc:
        done = {item["op_id"] for item in broken + unjudged}
        unjudged += [{"op_id": s["op_id"], "reason": f"读取失败：{exc}"} for s in steps if s["op_id"] not in done]
    verdict = "not_working" if broken else "unjudged" if unjudged else "ok"
    return {"function": verdict, "not_working": broken, "function_unjudged": unjudged}


def _wrong_joints(order: dict[str, Any], built: set[str], seen: dict[int, dict[str, Any]], nodes: dict[int, dict[str, Any]],
                  blind: Iterable[str] = (), torn: Iterable[list[city_plan.Point]] = (),
                  road_ops: dict[int, set[str]] | None = None,
                  joint_paths: dict[str, list[city_plan.Point]] | None = None) -> dict[str, list[Any]]:
    """按路网节点逐处核对接合，各项含义见 verify。

    逐个端点核对只看得出附近有路口，看不出接的是谁；上下层认错时，几条新路会自成一片，或与越过的路接到一起。
    """
    steps = [step for step in order["steps"] if step["op_id"] in built and _is_road(step)]
    lines = _Lines(city_plan._polyline(_path(step, step["result"].get("ends"))) for step in steps)
    hubs = _hubs(order)
    step_index = {step["op_id"]: i for i, step in enumerate(steps)} if road_ops else {}
    # 本轮已证实体负责对应步骤的接点。被排除的岔路不能凭几何邻近替它作证。
    strict_ops = set().union(*(road_ops or {}).values())
    groups, own = city_plan._Groups(), {}  # own：本期修出来的现场路段 → 它属于哪几步，立交自带的为空
    meeting: dict[int, list[tuple[set[str], str]]] = defaultdict(list)  # 路口 → 接在上面的各路段
    for index, road in seen.items():
        points = city_plan._road_points(road)
        inner = min(0.25, city_plan.SNAP_M / (city_plan.polyline_length(points) or 1.0))
        mapped = road_ops.get(index, set()) if road_ops else set()
        near = [{steps[i]["op_id"] for i, gap, _ in lines.index.close(city_plan._along(points, at)) if gap <= MID_TOLERANCE_M
                 and (steps[i]["op_id"] not in strict_ops or steps[i]["op_id"] in mapped)
                 and str(road.get("prefab")).casefold() in {name.casefold() for name in (
                     steps[i]["expect"]["prefab"], *steps[i]["expect"].get("alt", []))}} for at in (0.25, 0.5, 0.75, inner, 1 - inner)]
        ops = (near[1] if all(near[:3]) else set()) | mapped
        if ops or any(dist(_middle(points), at) <= reach and not under.runs_along(points) for at, reach, under in hubs):
            own[index] = ops
            groups.join(road["startNode"], road["endNode"])
        for end, at_end, p in (("startNode", near[3], points[0]), ("endNode", near[4], points[-1])):
            # 合段证据只在现场实体端头确实靠近方案该步时，才能拿它证路口接合。
            mapped_at_end = {op for op in mapped if city_plan._nearest(lines.lines[step_index[op]], p)[0] <= city_plan.SNAP_M}
            meeting[road[end]].append(((ops - mapped) | at_end | mapped_at_end if ops else ops, str(road.get("prefab"))))
    # 路口上接的路比本期的多，就是接到了别的路；回读里没有这个路口时不下结论。
    ends: dict[int, int] = defaultdict(int)
    for index in own:
        for end in ("startNode", "endNode"):
            ends[seen[index][end]] += 1
    out = {groups.find(node) for node, count in ends.items()
           if node not in nodes or nodes[node]["roadsConnected"] > count or nodes[node].get("outsideConnection")}
    islands = sorted({op for index, ops in own.items() if groups.find(seen[index]["startNode"]) not in out for op in ops})

    ours = {step["op_id"] for step in steps}

    def share(spot: dict[str, Any], reach: float, group: Callable[[int], Any], strict: bool) -> bool:
        """这一处附近有没有两条路共用的路口。对方不是本期的路时按预制件认；strict 为假就不看预制件，它可能已被玩家升级。"""
        def theirs(ops: set[str], prefab: str) -> bool:
            return spot["other"] in ops if spot["other"] in ours else not ops and (not strict or prefab.casefold() == spot["prefab"].casefold())
        spots: dict[Any, list[int]] = defaultdict(list)
        for node in meeting:
            if node in nodes:
                spots[group(node)].append(node)
        for group_nodes in spots.values():
            roads = [road for node in group_nodes for road in meeting[node]]
            if (min(dist(_xz(nodes[node]["position"]), tuple(spot["at"])) for node in group_nodes) < reach and any(spot["op"] in ops for ops, _ in roads)
                    and (any(theirs(ops - {spot["op"]}, prefab) for ops, prefab in roads if ops != {spot["op"]})
                         or spot["other"] not in ours and sum(nodes[node]["roadsConnected"] for node in group_nodes) > len(roads))):  # 还有没读到的路接在这里
                return True
        return False

    paths = {step["op_id"]: _polyline_of(step) for step in steps}
    proved: dict[str, set[int]] = defaultdict(set)
    for index, ops in (road_ops or {}).items():
        for op in ops:
            proved[op].add(index)

    def through(spot: dict[str, Any]) -> bool:
        """接点上没有路口，但有一整段路从本段穿到对方那条。"""
        op, other = spot["op"], spot["other"]
        at, mine, theirs = tuple(spot["at"]), paths[op], paths.get(other)
        same = [road for road in seen.values() if str(road.get("prefab")).casefold() == spot["prefab"].casefold()]
        if op in proved or other in proved:
            # 有本轮实体证据时只查已证路线。它可以是批准换型后的实体，不能用别处同名道路代替。
            indexes = proved[op] & proved[other] if op in proved and other in proved else proved[op] | proved[other]
            route = [seen[index] for index in indexes]
            if not route:
                return False
            if theirs is None and joint_paths:
                theirs = joint_paths.get(other)
            names = {road["prefab"].casefold() for road in route}
            same = [road for road in seen.values() if road["prefab"].casefold() in names or road in same]
        else:
            route = same
        return not _loose_end_near(at, nodes.values(), same) and any(
            _beyond(road, at, mine) if theirs is None else _leads_to(road, at, mine, theirs) for road in route)

    close = city_plan._Groups()  # 只隔一小截路的路口算一处
    for road in seen.values():
        if city_plan.polyline_length(city_plan._road_points(road)) < 2 * city_plan.SNAP_M:
            close.join(road["startNode"], road["endNode"])
    joints = {kind: [spot for spot in order.get("joints", {}).get(kind, []) if spot["op"] in ours - set(blind)
                     and (spot["other"] in ours or spot["other"] not in {s["op_id"] for s in order["steps"]})
                     and not any(city_plan._nearest(line, tuple(spot["at"]))[0] <= city_plan.SNAP_M for line in torn)]
              for kind in ("meet", "apart")}
    return {"unmet": [spot for spot in joints["meet"] if not share(spot, MEET_REACH_M, close.find, False) and not through(spot)],
            "crossed": [spot for spot in joints["apart"] if share(spot, city_plan.SNAP_M, lambda node: node, True)], "islands": islands,
            # 早先编的工单没有接合清单，重新 compile 才能核对。
            "unchecked": sorted(blind if "joints" in order else ours)}


def _hubs(order: dict[str, Any]) -> list[tuple[tuple[float, float], float, _Lines]]:
    """本期立交的中心、范围，以及范围内原有的道路。"""
    hubs = []
    for step in order["steps"]:
        if step["expect"]["kind"] == "interchange":
            body = (step["result"].get("response") or {}).get("body")
            ends = body.get("newNetEnds") if isinstance(body, dict) else None
            at = tuple(step["expect"]["at"])
            hubs.append((at, max((dist(at, _xz(end)) for end in ends or []), default=0.0) + city_plan.SNAP_M,
                         _Lines([tuple(p) for p in line] for line in step.get("under", []))))
    return hubs


def _extra_roads(order: dict[str, Any], site: _Site, baseline: dict[str, Any]) -> list[dict[str, Any]]:
    """施工范围内既不在工单里、施工前也没有的道路。"""
    known, hubs = _road_lines((baseline.get("road_graph") or {}).get("roads") or []), _hubs(order)
    for step in order["steps"]:
        if step["expect"]["kind"] == "net":
            known.add(city_plan._polyline(_path(step)))
        elif step["expect"]["kind"] == "roadwork_replace":
            known.add(city_plan._polyline(city_plan.points_path(step["expect"]["path"])))
    extra = []
    for road in site.seen.values():
        line = city_plan._road_points(road)
        middle = _middle(line)
        if not (road.get("partOfBuilding") or known.gap(middle) < math.inf or any(dist(middle, at) <= reach for at, reach, _ in hubs)):
            extra.append({"road": road["road"], "prefab": road.get("prefab"), "at": [round(middle[0], 1), round(middle[1], 1)]})
    return extra


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="总规施工：编制工单、逐步施工、核对、查看进度")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compile", help="把批准的一期编成工单；revision 加一后对同一期再跑一次即为续办")
    c.add_argument("--plan", required=True)
    c.add_argument("--approval", default=None, help="默认取方案同目录的 <proposal_id>.approval.json")
    which = c.add_mutually_exclusive_group(required=True)
    which.add_argument("--phase", type=int)
    which.add_argument("--phases", type=plan_review.parse_phases, help="一次编几期，如 14,16,105-112")
    c.add_argument("--snapshot", required=True, help="当前 revision 的快照")
    f = sub.add_parser("refresh", help="换了方案版本：没变的期沿用旧工单，变了的重编，动过工的列出来升版")
    f.add_argument("--plan", required=True)
    f.add_argument("--approval", default=None, help="默认取方案同目录的 <proposal_id>.approval.json")
    f.add_argument("--phases", type=plan_review.parse_phases, default=None, help="默认取本方案最近一版的全部工单")
    f.add_argument("--snapshot", default=None, help="编旧工单用的那份快照，默认 logs/snapshot/raw_latest.json")
    r = sub.add_parser("run", help="施工，限时限量，可续跑")
    r.add_argument("--lock-token", required=True)
    r.add_argument("--baseline", required=True, help="本次开工前保存的基准档名")
    r.add_argument("--max-ops", type=int, default=40, help="最多发出几次正式请求")
    r.add_argument("--max-seconds", type=float, default=90.0)
    r.add_argument("--without-preview", default=None, metavar="依据", help="市长批准免预演的依据")
    r.add_argument("--tia-receipt", default=None, help="高密分区的 TIA 准入回执")
    r.add_argument("--gap-fill-approval", default=None, help="体检有严重问题时，市长对本轮补缺口或治堵的批准（JSON）")
    r.add_argument("--park-water-evidence", default=None, help="沿路小公园局部核验的采数席原生供水回执（JSON）")
    r.add_argument("--parking-step", default=None, help="原批准工单中本次唯一施工的停车场步骤编号")
    r.add_argument("--parking-utilities-evidence", default=None, help="采数席核验停车场正面道路三网的同帧回执（JSON）")
    r.add_argument("--parking-short-window", action="store_true", help="持其专用授权的停车场：用本帧基准和新取局部证据")
    r.add_argument("--park-preview-only", action="store_true", help="已暂停的公园局部单次原生预演诊断，不建拆或恢复模拟")
    r.add_argument("--no-batch", action="store_true", help="道路逐段修，不成片修")
    r.add_argument("--skip", action="append", default=[], metavar="步骤编号", help="本次点名跳过的划区或设施步骤，可重复")
    r.add_argument("--skip-reason", default=None, help="跳过的原因，记进工单")
    r.add_argument("--brief", action="store_true", help="短暂停：自己停下游戏，做完马上放开")
    r.add_argument("--zone-anyway", default=None, metavar="依据", help="有瓶颈、读不到路况或在 0–8 点仍要划区的依据，对本次运行都有效；有死锁时无效")
    o = sub.add_parser("observe", help="持锁按时观察，不施工；报告死锁及水电污故障，其他停手线照常生效")
    o.add_argument("--lock-token", required=True)
    o.add_argument("--hours", type=float, required=True, help="游戏小时")
    o.add_argument("--out", required=True, help="读数写到这个文件；故障交回或额度用完后可用同一个文件续办")
    o.add_argument("--interval", type=float, default=GROWTH_SEGMENT_H, help="每段游戏小时数，不超过 1")
    o.add_argument("--max-seconds", type=float, default=90.0)
    o.add_argument("--population-add-max", type=int, default=None, help="人口增量上限，只能比方案的更严")
    o.add_argument("--brief", action="store_true", help="可从运行中接管观察；原本运行时提前交回最多恢复一段，到点暂停")
    faults = o.add_mutually_exclusive_group()
    faults.add_argument("--stop-on-faults", action="store_true", help="要求死锁及水电污故障也按工单停手线停止")
    faults.add_argument("--keep-observing-faults", action="store_true", help="记录故障后继续本次定时观察；默认新故障立即交回")
    v = sub.add_parser("verify", help="按坐标核对现场，只读；核对划区时须保持暂停")
    v.add_argument("--role", choices=("builder-ops", "snapshot-analyst"), default="builder-ops")
    v.add_argument("--lock-token", default=None, help="builder-ops 必填")
    v.add_argument("--snapshot", default=None, help="施工前的快照，用来找多出来的路")
    facility_evidence = v.add_mutually_exclusive_group()
    facility_evidence.add_argument("--park-water", metavar="步骤编号", help="采数席只读核对同暂停帧的沿路公园供水证据")
    facility_evidence.add_argument("--parking-utilities", metavar="步骤编号", help="采数席只读核对同暂停帧的停车场正面水电污接续")
    facility_evidence.add_argument("--facility-services", metavar="步骤编号", help="采数席只读核销已发送设施的物理水电污接续")
    v.add_argument("--parking-short-window", action="store_true", help="与 --parking-utilities 同用，核对获分窗授权的停车场")
    s = sub.add_parser("status", help="查看进度，不访问游戏")
    s.add_argument("--parking-short-window-template", metavar="步骤编号", help="只读打印分窗授权模板，不能代签或写入")
    s.add_argument("--approved-by", help="分窗已有授权的批准人")
    s.add_argument("--evidence", help="分窗已有授权的原话或可查依据")
    sub.add_parser("preview", help="只预演、不落地，可试多个变体；选项见 preview --help", add_help=False)
    for command in (r, o, v, s):
        command.add_argument("--wo", required=True)
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["preview"]:  # 选项和输出都由 plan_preview.py 管
        import plan_preview
        return plan_preview.main(argv[1:])
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            snapshot = load_json(args.snapshot)
            if args.phase is not None:
                batch = compile_orders(args.plan, args.approval, [args.phase], snapshot)
                halt = batch.invalid or batch.halts.get(args.phase)
                result = {**({"ok": False, "code": halt.code, "reason": halt.reason} if halt else _receipt(batch, args.phase)), "list": rows(batch)}
            else:
                result = told(compile_orders(args.plan, args.approval, sorted(getattr(args.phases, "wanted", {args.phases})), snapshot))
        elif args.command == "refresh":
            source = args.snapshot or str(work_order_lock.DEFAULT_AUDIT_SUMMARY.with_name("raw_latest.json"))
            result = refresh(args.plan, args.approval, args.phases and sorted(getattr(args.phases, "wanted", {args.phases})), load_json(source))
        elif args.command == "run":
            result = run(args.wo, args.lock_token, args.baseline, max_ops=args.max_ops, max_seconds=args.max_seconds,
                         without_preview=args.without_preview,
                         tia_receipt=load_json(args.tia_receipt) if args.tia_receipt else None,
                         gap_fill_approval=load_json(args.gap_fill_approval) if args.gap_fill_approval else None,
                         park_water=load_json(args.park_water_evidence) if args.park_water_evidence else None,
                         parking_step=args.parking_step,
                         parking_utilities=load_json(args.parking_utilities_evidence) if args.parking_utilities_evidence else None,
                         parking_short_window=args.parking_short_window,
                         park_preview_only=args.park_preview_only,
                         no_batch=args.no_batch, skip=args.skip, skip_reason=args.skip_reason, brief=args.brief, zone_anyway=args.zone_anyway)
        elif args.command == "observe":
            result = observe(args.wo, args.lock_token, args.out, hours=args.hours, interval=args.interval,
                             max_seconds=args.max_seconds, population_add_max=args.population_add_max, brief=args.brief,
                             stop_on_faults=args.stop_on_faults, handoff_on_faults=not (args.stop_on_faults or args.keep_observing_faults),
                             preserve_pause=True)
        elif args.command == "verify":
            if args.facility_services:
                if args.lock_token or args.snapshot or args.parking_short_window:
                    raise Halt("ORDER_SCOPE_ROLE", "后续三网核销只读本工单和真实场景，不带施工状态参数")
                result = verify_facility_services(load_json(args.wo), args.facility_services, args.role)
            elif args.park_water or args.parking_utilities or args.parking_short_window:
                result = verify_park_water(load_json(args.wo), args.park_water or args.parking_utilities, args.role,
                                           args.snapshot, args.lock_token, parking=bool(args.parking_utilities),
                                           parking_short_window=args.parking_short_window)
            else:
                result = verify(load_json(args.wo), role=args.role, lock_token=args.lock_token,
                                baseline=load_json(args.snapshot) if args.snapshot else None,
                                progress=lambda checked, total: print(f"分区核对 {checked}/{total} 框", file=sys.stderr, flush=True))
        else:
            order = load_json(args.wo)
            if not args.parking_short_window_template and (args.approved_by is not None or args.evidence is not None):
                raise Halt("ORDER_SCOPE_AUTHORIZATION", "分窗授权字段须与 --parking-short-window-template 一起使用")
            result = (parking_short_window_template(order, args.parking_short_window_template,
                                                    approved_by=args.approved_by, evidence=args.evidence)
                      if args.parking_short_window_template else status(order))
    except (Halt, bridge_guard.BridgeGuardError) as exc:
        result = {"ok": False, "code": exc.code, "reason": getattr(exc, "reason", str(exc))}
    except (OSError, ValueError) as exc:
        result = {"ok": False, "code": "BAD_INPUT", "reason": str(exc)}
    dump_json(result)
    return 0 if result.get("ok", result.get("complete", True)) else 2


if __name__ == "__main__":
    raise SystemExit(main())
