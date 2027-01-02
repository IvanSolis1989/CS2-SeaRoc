#!/usr/bin/env python3
"""plan_executor.py — 把市长批准的一期总规编成工单，逐步施工、逐步核对，中断后可续办。

文件：方案在 <目录>/plans/ 下时，工单固定写到 <目录>/work-orders/<proposal_id>-p<分期>.json。每期只有一张工单。
同一张工单同一时间只能跑一个进程；工单锁由 builder-ops 用 work_order_lock.py 取得和释放，本脚本只核对。

步骤状态：pending → sent → ok | failed | unknown
  - 发请求前先把 sent 写盘。重启时看到 sent 或 unknown，先等桥工具空闲，再按坐标回读。结果不明仍保留原发送记录。
  - failed 停在原位，不再自动重试：失败满 2 次，或游戏回报成功而现场对不上。
  - 实体编号读档后会变，所以步骤里不存编号，一律按坐标现查。

分轮续办：遇到检查点、failed 或读回旧档时，revision 加一、重新采集并跑 full 体检，再用新快照对同一期重新 compile。
现场已有的步骤回读后直接记 ok，不会重复建造。方案改过后不再需要的旧成果列在工单的 orphaned，verify 查它们是否还在。
前期道路只按本工步直接依赖核对，未建的无关步骤可另办。

连续的道路步骤会一次预演、一次建成（/build/network，全有或全无），每步仍各记各的状态。桥没有这个接口、步骤带
demolish_approval，或加了 --no-batch 时逐段修。整批被拦时一段都不建，reason.by_step 写明是哪几步。
连着的已批划区框在桥有 zoneBatch 能力时也一次预演、一次发送、一次读回，每框各记各的状态；预演没过就退回逐框。
桥有 buildBatchV1 能力时，连着的、互不牵连的几件一波交给桥逐件连着做，收哪几种见 bridge_guard._BUILD_BATCH_STEPS（买地、立交和
开采区仍逐件）：发送前每件照单件的规矩核对和判断预演，桥遇到第一件没成就停，做完逐件读回、各记各的状态。过不了的那一件改走
单件，由单件流程照常报。一步要分几次发的改建、升级也走单件。
整批预演里有端点没接到该接的路时不停工，这一批自动改走逐段；逐段仍接不上才报 NOT_JOINED。轨道的端点没接上站口或该接的
轨道时直接停在 NOT_JOINED，改端点标高。点名治堵按逐单批准实施，涉及明确影响的段逐段预演。连续多期施工用 build_campaign.py。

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
推进模拟（growth、observe、检查点之后）和本期收尾前核对有没有还回去，没有就保持暂停、停在 RESTORE_PENDING。补缺口专项范围不含拆改。

航空线和货运线走 /transit/routes/create，发前按现场认各站实体号（外部连接查 /transit/stops，设施查同名建筑）；客运 ship、
ferry 要带 transitShipFerry 能力的桥，没有就记 BRIDGE_UNSUPPORTED 跳过。
退区（dezones）：清单里的楼一栋一步先拆（记进 removed，不用还回去），再整框发 zone=None。发前框内有 from 以外的区划停在
DEZONE_MISMATCH；占用格靠预演拦（NEEDS_APPROVAL），没有真预演不发。

现状道路改建和拆除（roadworks）是永久改动：本来要改的路段和连带拆到的自长建筑、一般设施记进工单的 removed 清单，不用还回去；
关键设施、别的道路仍按上面的规则。一步按现场对应几段路，分几次发（回读 partial）；改建和配套新路做一半时保持暂停。
道路升级（upgrades）：带 roadUpgradeEdit 能力的桥增量写；现装桥整段覆盖写，发前看两端禁转、斑马线。读得回升级标志才按现场认定，
读不回只认回执（result.verified=receipt_only，验收时到游戏里看）。桥说升级做不出效果的（预演或回执 effective=false，读回里
该项不在路型掩码内）停在 UPGRADE_NOT_EFFECTIVE，不记为建成。电车轨（tram）另看读回的 lanes.hasTram，标志在、轨没长出来也不算。

加建件（building_upgrades）：按预制件名和坐标认主体，走真预演后装；回读看桥的已装清单，装着就记完成，不重装。桥说这座装不了
（UPGRADE_REFUSED，原话在 reason）或现场没有主体（BUILDING_NOT_FOUND）时什么都没发，只停这一步。装前装后的主体容量从 /city/facts
读，记在 result.capacity；读不到写 null，不影响完成。发过而结果没记成的由 confirm_sent 只回读，不重发。

预演带接不上路、轨道、港口或取不到水的警告时停在 PREVIEW_WARNING；核实过可以接受的，在该步骤里加 "accept_warnings": ["警告码"]。
地形整平（terrains）：要市长按编号批准（批准文件的 t0），没点名的记 MAYOR_HOLD 跳过；桥没有整批施工能力或没打开地形写入
（/ping 的 terraformEnabled）记 BRIDGE_UNSUPPORTED 跳过，别的步骤照做。游戏没有地形预演：发前读现场算出挖填方和影响清单，桥只核参数
和刷点范围，回执 terrain 写明。刷一轮读回一次框内高程，没到容差再刷，最多 TERRAIN_ROUNDS 轮。没有撤销，只能读回基准档。
整平过的只有读回整平前的旧档才重做，
后来盖楼修路改了高程的由 verify 的 ground_changed 列出，不算没整平。

推进模拟每段不超过 1 游戏小时，每段之后按步骤的 stop_lines 读停手线，触线停在 STOP_LINE。批与批、步之间帧号或暂停状态变了停在
SIM_ADVANCED。人口上限在续跑时从“现在的人口减去本期已带来的人”算起，见 settle_growth；回执 population_quota 写明用了多少。

--baseline 须是本城、在该批首次 compile 之后保存的存档。新桥（/state 有 session）还要求它由 rollback_slots.py save
存下，并在回滚台账里登记为本工单、本 revision；旧桥也用 rollback_slots.py save 存，但不登记，仍只看城名和时间。

放地沿用已有路况读数和市长明确批准的放量条件。停驶和其他全城诊断随回执记录。原生可定位到本工步的四项故障触线即停。

买地、删线删区、改现有行政区和建成后设置（CHANGE_KINDS）不修东西：发送前读现值记进步骤的 result.before（删除记
result.removed），已是目标记完成不发，回读相等才算完成。它们没有预演，须 --without-preview。税率和收费（2 个月）、删线（3 个月）
还在冷却期的记 IN_COOLDOWN 跳过、不停整期；做成的在回执 interventions 里给出 record_metrics.py --intervention 参数串，
下次采集时照抄登记。同一旋钮更晚分期已经设过的，早期步骤不再发旧值，verify 按最后应生效的值核对。

资源开采区分两步：先放占位建筑（route 同为 /build/specialized-area，路段编号、侧别和 t 按现场认），再按多边形重画。两步都用
开采区清单回读。预演是同一端点带 dryRun：放置那步旧桥只算不建；重画那步只有桥写明支持、或放置的预演回了 verdict 才带，
否则桥会忽略 dryRun 直接改，改走 --without-preview。

--without-preview 写市长批准免预演的依据。桥没有某类预演时才会用到：旧桥，以及分区政策。

--tia-known-jam 附市长“知道路口堵着、仍要照建”的点名文件，格式见 docs/tia-admission.md。只放行点到名的车站、港口这类设施，
回执照实写路口未通畅；高密住宅和商业加密不适用。

短暂停（--brief）：游戏尽量一直跑。run 离线核对都过了才自己停下；每次停下后先按停手线读数；停得久了在两个施工单元
之间放开一会儿再停；结束时放开（放开见 sim_hold.py，到时自动停）。有没了结的步骤、拆了没还回去、快速路匝道立交或改建这一组
只做了一部分、城里没居民时保持暂停。专项未完、结果未定、回读不符或触本项停手线时保留现场。回执和 last_stop 的 simulation 写明原因。
observe --brief 按原模拟观察规则收尾。

用法
  plan_executor.py compile --plan P --phase N --snapshot S [--approval A]
  plan_executor.py run --wo W --lock-token T --baseline pre_wo_slot_1 [--max-ops 40] [--max-seconds 90]
                       [--without-preview "依据"] [--tia-receipt R | --tia-known-jam J] [--gap-fill-approval G] [--no-batch]
                       [--skip 步骤编号 … --skip-reason 原因] [--zone-anyway "依据"] [--brief]
  plan_executor.py observe --wo W --lock-token T --hours H --out F [--interval 1.0] [--max-seconds 90] [--population-add-max N]
                           [--brief]
  plan_executor.py verify --wo W (--role snapshot-analyst | --lock-token T) [--snapshot 施工前快照]
  plan_executor.py status --wo W
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import functools
import json
import math
import os
import re
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_capacity  # noqa: E402
import city_facts  # noqa: E402
import city_plan  # noqa: E402
import consultation  # noqa: E402
import forecast_trends  # noqa: E402
import jam_tolerance  # noqa: E402
import operation_faults  # noqa: E402
import plan_buildings  # noqa: E402
import plan_clearance  # noqa: E402
import plan_review  # noqa: E402
import record_metrics  # noqa: E402
import sim_hold  # noqa: E402
import source_contract as sc  # noqa: E402
import traffic_execute  # noqa: E402
import work_order_lock  # noqa: E402
from _common import dist, dump_json, identity_of, load_json, now_iso  # noqa: E402
from gap_fill import LIFELINES, TRAFFIC  # noqa: E402

MAX_ATTEMPTS = 2
TIMEOUT_S = 15.0  # 桥自己最多等主线程 10 秒，留余量好收到它的 503
BATCH_TIMEOUT_S = 35.0  # 成片路网桥最多等 30 秒
BATCH_ID_MAX = 80  # 成片路网接口的段编号上限；更长的步骤逐段修
BATCH_MAX, BATCH_SPAN_M = 60, 2000.0  # 一批的段数和包围盒对角线，工程初值，待实机校准；比桥的上限小，失败时牵连的步骤少些
FACILITIES_PER_SAVE = 30  # AGENTS.md §6：每波存一次（市长 2027-01-01），同 WAVE_MAX；逐座建的也按这个数另存。一波、点名合组都不跨过该存的那一座；改它须市长批准
FACILITY_KINDS = ("building", "building_upgrade")
WAVE_MAX = 30  # 一波最多几件，工程初值，实机校准后再放大：结果不明时整波都要人工对账
JOB_POLL_S = 0.3
JOB_QUIET = 150  # 查进度这么多次（约 45 秒，比桥等一件的 30 秒长）没有动静就取消；一次查不通抵 JOB_LOST 次
JOB_LOST = 15
FRAMES_PER_HOUR = 262144 / 24  # RequestHandlers.Meta.cs 的 kFramesPerHour
TOOL_WAIT_TRIES, TOOL_WAIT_S = 10, 0.5
REPLACE_WAITS_S = (0.05, 0.1, 0.2, 0.4, 0.8)  # 存盘被占用时每次重试前等多久，合计不到 2 秒
SIM_POLL_S = 1.0
SIM_SLACK_FRAMES = 64  # 桥把小时换算成帧时会舍去零头

# 短暂停
HOLD_S, BREATH_S = 20.0, 15.0  # 停满 HOLD_S 秒又允许放开时，放开 BREATH_S 秒再停
RED_RUN_ON_H = 2.0  # 补缺口、治堵做完后先走这么久，看缺口和堵点消没消（同 SETTLE 的 1–2 游戏小时）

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
    "BUILDING_NOT_FOUND", "UPGRADE_REFUSED",  # 加建件：发送前认主体、读可装清单时挡下
})
MAYOR_HOLD = "MAYOR_HOLD"  # 会诊记录扣着、市长还没放行的步骤：不发，其余照做
# 开工核对停在这些代码时，现场没有异常，恢复成停下前的样子。
RESTORE_CODES = frozenset({"BASELINE_NOT_FOUND", "BASELINE_STALE", "BASELINE_NOT_REGISTERED", "SNAPSHOT_STALE",
                           "SKIP_INVALID"})
NOTHING_TO_ZONE = "NOTHING_TO_ZONE"  # 整批划区时看出框里没有可划的空格
# keep_going 时可以记下跳过的停工：请求没有发出，或结果已经确知。另有 TIA_*、*_APPROVAL_REQUIRED，见 _skippable。
SKIP_CODES = frozenset({
    "PREVIEW_BLOCKED", "PREVIEW_WARNING", "PREVIEW_UNAVAILABLE", "NEEDS_APPROVAL", "NOT_JOINED", "STOP_OFF_TARGET",
    "STOPS_COLLAPSED", "LINE_NO_DEPOT", "DEMOLISH_PROTECTED", "DEMOLISH_UNREPLAYABLE", "DEMOLISH_TRUNCATED",
    "DEMOLISH_UNREADABLE", "DEVIATED", "STEP_FAILED", "RETRY_LIMIT", "DISTRICT_NOT_FOUND", "AUDIT_BLOCKED",
    "DEPENDENCY_PENDING", "ZONING_BUSY",
    "GAP_FILL_ONLY", "TRAFFIC_FIX_ONLY", "LIFELINES_FIRST", "LOT_ROAD_NOT_FOUND", "LOT_OFF_TARGET", "EXTRACTOR_NOT_FOUND",
    "JUNCTION_UNSUPPORTED", "JUNCTION_INCOMPLETE", "APPROACH_NOT_FOUND",
    "BRIDGE_UNSUPPORTED", "UPGRADE_WOULD_ERASE", "UPGRADE_NOT_EFFECTIVE", "UPGRADE_TARGET_NOT_FOUND", "ROADWORK_TARGET_NOT_FOUND",
    "ROUTE_STOP_NOT_FOUND", "DEZONE_MISMATCH", "DEZONE_TARGET_NOT_FOUND", NOTHING_TO_ZONE,
    "GROWABLE_NOT_DEMOLISHED",  # 回读确认楼还在、这一步没发出
    "BUILDING_NOT_FOUND", "UPGRADE_REFUSED",
})
UNSUPPORTED_CODES = ("JUNCTION_UNSUPPORTED", "BRIDGE_UNSUPPORTED")  # 当前桥做不了：记下绕过，不算失败
TRAFFIC_STALE = "TRAFFIC_CONFIGURATION_SCENE_MISMATCH"  # 交通步骤的读数不是这次载入的，或读数以后路口改过
TRAFFIC_WRONG_BRIDGE = "TRAFFIC_CITY_PROFILE_REQUIRED"  # 装的不是主城交通桥
# 主城交通步骤停在这些代码时设置没有写进去，或已读回原样。步骤仍是待办，不拖住后面的步骤。
TRAFFIC_NOT_WRITTEN = frozenset({"PREVIEW_UNAVAILABLE", "PREVIEW_FAILED", "REQUEST_REFUSED", "TRAFFIC_NOT_EFFECTIVE",
                                 TRAFFIC_STALE, TRAFFIC_WRONG_BRIDGE})
PERMANENT_KINDS = city_plan.ROADWORK_KINDS  # 永久改动：连带拆到的自长建筑和一般设施只记账，不用还回去
REPLACE_MAX = 50  # RequestHandlers.Roads.cs：一次换路的段数上限
NET_REPLACE_MAX = 30  # RequestHandlers.NetReplace.cs：一次换轨道的段数上限
PARTS_MAX = 50    # 一步分多次发的次数上限
TERRAIN_ROUNDS = 5  # 地形整平最多刷几轮
TERRAIN_CELL_M = 4.0  # 读回高程的格宽，游戏高程图约 3.5 m 一格
MAP_HALF_M = 7168.0  # RequestHandlers.cs 的 kWorldHalfSize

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
# 模拟推进保留已批准的人口上限和原生四项停手线。
GROWTH_STOP_LINES = {"population_ratio": 0.8, "deadlocks_max": 0,
                     "no_water_max": 0, "sewage_backup_max": 0, "no_power_max": 0}
# 续跑时估本期自己带来多少人（docs/manual/05-zoning-and-housing.md §3.5）：户数 ∝ 地块格数×[1+0.25×(等级−1)]，低密一栋一户；每格几户
# 按本存档快照现算，不用别城的数。户均人数取本存档的，不低于 2.1（单城实测的上界，初值，待市长确认）。
GROWN_HOME = re.compile(r"Residential(Low|Medium)\d*_L([1-5])_(\d+)x(\d+)")
PERSONS_MIN = 2.1
OUTAGE_ICONS = operation_faults.OUTAGE_ICONS
# 设施头上的这些图标说明它没挂接上路、水、电、污。
FAULT_ICONS = re.compile(r"Not Connected$|^No (Road|Car|Pedestrian|Train|Track) Access$|^(Electricity|Water|Sewage) Notification$")

BASELINE_SLOT = re.compile(r"pre_wo_slot_[1-5]")
TRAFFIC_BASELINE_SLOT = re.compile(r"pre_traffic_slot_[1-5]")
LIFELINE_WORK = {"road", "path", "power", "pipe", *city_plan.UTILITY_SERVICES}
PLACE_ROUTES = ("/build/place", "/build/place/shoreline", "/transit/stops/place")
HINTS = ("ends", "placed_at", "sent_frame", "sent_revision", "zone_anyway", "before", "removed", "done", "zoned_over",
         "installed_before", "capacity", "ground_before", "traffic_attempts", "traffic_refreshes", "tia")  # 桥吸附后的实际位置、发出时的帧号和 revision、破例依据、改前值、删掉对象和改划时框里建筑的信息，重编时要带过来
# 买地、删除、改现有行政区和建成后设置：不修东西，发送前读现值，回读相等才算完成。
CHANGE_KINDS = ("tiles", "line_removed", "district_removed", "district_shape", "district_renamed", "line_setting", "setting")
TICKET_POLICY, COUNT_POLICY = (bridge_guard.LINE_POLICIES[field] for field in ("fare", "vehicle_adjustment"))
# 整波里谁会碰到谁：占地的、动路的、线路、退区拆楼。没列的（行政区、设置）只看是不是同一个对象。
WAVE_PLACES = {**dict.fromkeys(("building", "building_upgrade", "transit_stop"), "site"),
               **dict.fromkeys(("junction", "upgrade", "approach", *city_plan.ROADWORK_KINDS), "road"),
               **dict.fromkeys(("transit_line", "line_removed", "line_setting"), "line"), "dezone_demolish": "clear"}
SETTLE = "水电统计在暂停时不更新：先让模拟走 1–2 游戏小时，再暂停、重新采集"
TIA_SAMPLING = ("按当前方案适用范围核对真实路口通行证据。需要市长签字时，生成写有本方案 plan_sha256 的回执，"
                "用 --tia-receipt 续办。")


class Halt(Exception):
    """停在原位。reason 原样写给主控：桥的响应不改写。"""

    def __init__(self, code: str, reason: Any) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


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


class _Piece(NamedTuple):
    """整波里的一件。"""
    step: dict[str, Any]
    before: dict[str, Any]  # 核对前的记录，退回单件时还原
    resolved: dict[str, Any]
    box: city_plan.Box | None = None  # 新占的地，四周各放半格；不新占地的为 None
    roads: tuple[dict[str, Any], ...] = ()  # 要动的路段；路口是接着它的各段
    targets: frozenset[tuple[Any, Any]] = frozenset()  # 本来就要改掉、拆掉的实体
    reading: Any = None  # 删除前的现值，随“已发出”一起落盘
    demolish: tuple[tuple[int, int], ...] = ()
    allow: bool = False
    records: tuple[dict[str, Any], ...] = ()  # 待记的拆除账

    def item(self) -> bridge_guard.BuildBatchItem:
        return bridge_guard.BuildBatchItem(self.step["op_id"], bridge_guard.query_pairs(self.resolved), self.demolish, self.allow)

    def nodes(self) -> set[Any]:
        return {road[end] for road in self.roads for end in ("startNode", "endNode")}


class _Cleared(Exception):
    """挡路的自长建筑刚拆掉，这一步要重新预演。"""


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ------------------------------------------------------------------ 编制工单

def _tia_kind(zone: dict[str, Any]) -> str | None:
    return city_plan.tia_zone_type(zone)


def _token(prefab: str | None, kind: str) -> str:
    """补缺口清单里的称呼。站牌可以不写预制件，这时按类型认。"""
    return prefab or f"stop:{kind}"


_EXPANDED: dict[tuple[str, int], str] = {}  # (方案指纹, 分期) → 展开结果
_LAID: dict[str, Any] = {}  # 方案指纹 → city_plan.layout，只留最近一份


def _plan_steps(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """本期步骤，加上放行判断要用的工程类别。run 会重算一遍，核对工单没有偏离批准的方案。每次返回新副本。"""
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
    work.update({item["id"]: "extraction" for item in plan.get("extractions", [])})
    work.update({item["id"]: "road" for name in ("widens", "junctions", "upgrades", "traffic_controls") for item in plan.get(name, [])})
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


def checked_plan(plan: dict[str, Any], plan_file: Path, snapshot: dict[str, Any], phase: int) -> dict[str, Any]:
    """整份校验。有拦第 phase 期（可以是 plan_review.Phases）的错误就停；返回值的 errors 只剩不在这次范围里的。

    拦不拦看裁到这次最后一期的方案：同一个路口后来又接进一条路时，整份校验会把本期的错误记到后面那期去；反过来，只有后面
    几期的东西才有错时，裁完就没有它。裁到这次之前的方案里也有的错误，和这次要建的无关，仅把本工程直接依赖的现状道路核对到相应工步；
    但早先的分期引用了更晚的东西时，裁完格式不过，仍会拦。
    this_phase 是错误里属于这次要建的编号：建完就只能改另一头。登记不看校验错误，要靠审核员在登记前清掉。
    """
    chosen, reworked = getattr(phase, "wanted", {phase}), city_plan.sent_changes(plan, plan_file.parent.parent / "work-orders", snapshot)
    done = consultation.passed_phases(plan, plan_file)
    check = lambda part: city_plan.validate(part, snapshot, phase, reworked, done)
    key = lambda e: (e["code"], e["phase"], tuple(e["ids"]))
    result = check(plan)
    # 后面分期还要改建现有的路时，整份校验看的是改完的路网，本期的错误可能被盖住，没错误也要裁了再看。
    if not result["errors"] and not any(item["phase"] > max(chosen) for item in plan.get("roadworks") or []):
        return result
    if result["stats"] is None:  # 格式没过，别的检查都没做
        raise Halt("PLAN_INVALID", result["errors"])
    cut = check(city_plan.upto(plan, max(chosen)))
    if cut["stats"] is None:  # 这次用到了更晚分期的东西，裁完格式就不过
        raise Halt("PLAN_INVALID", [e for e in result["errors"] if e["phase"] is None or e["phase"] <= max(chosen)] or cut["errors"])
    whole = set(map(key, result["errors"]))  # 门口的路编在后面一期时，裁完就看不见它，以整份校验为准
    cut["errors"] = [e for e in cut["errors"] if e["code"] != "FACILITY_NO_ROAD" or key(e) in whole]
    stopping = cut["errors"] + [e for e in result["errors"] if key(e) not in set(map(key, cut["errors"])) and (
        e["code"] == "DATA_MISSING" and e["phase"] is None  # 编工单要展开全部分期，后面的设施缺占地尺寸也编不了
        or e["code"] in ("DEPENDS_ON_LATER_PHASE", "JUNCTION_PHASE_EARLY") and e["phase"] <= max(chosen))]
    old = lambda e: e["code"] not in ("IDENTITY_MISMATCH", "DATA_MISSING") and (e["phase"] or 0) < min(chosen)
    if any(map(old, stopping)):
        before = check(city_plan.upto(plan, min(chosen) - 1))
        known = set(map(key, before["errors"])) if before["stats"] is not None else set()
        stopping = [e for e in stopping if not old(e) or key(e) not in known]
    if stopping:
        raise Halt("PLAN_INVALID", stopping)
    phase_of = {item["id"]: item["phase"] for name in city_plan.PHASED for item in plan.get(name) or []}
    phase_of.update((piece.source, piece.phase) for piece in city_plan._base_network(plan)[0])
    return {**result, "errors": [{**e, "this_phase": [i for i in e["ids"] if phase_of.get(i) in chosen]} for e in result["errors"]]}


def compile_order(plan_path: str | Path, approval_path: str | Path | None, phase: int,
                  snapshot: dict[str, Any], *, campaign_from: int | None = None,
                  campaign_to: int | None = None) -> dict[str, Any]:
    """campaign_from：连续施工从这一期开始，它和之后分期的路不要求已在快照里（跳过的步骤另有清单）。"""
    plan_file = Path(plan_path).resolve()
    if plan_file.parent.name != "plans":
        raise Halt("PLAN_LOCATION", "方案须放在 plans/ 目录下，工单会写到它旁边的 work-orders/")
    plan = city_plan.load_plan(plan_file)
    approval_file = Path(approval_path).resolve() if approval_path else plan_file.with_name(
        f"{plan.get('proposal_id')}.approval.json")
    result = checked_plan(plan, plan_file, snapshot, phase)
    refused = city_plan.check_approval(plan, load_json(str(approval_file)) if approval_file.is_file() else None, phase)
    if refused:
        raise Halt(*refused.split(": ", 1))
    who = identity_of(snapshot)
    revision = str(who["revision"] or "")
    if not who["run_id"] or not revision.isdecimal() or int(revision) < 1:
        raise Halt("IDENTITY_REQUIRED", "快照须有 run_id 和正整数 revision")
    by_phase = {spec["no"]: _plan_steps(plan, spec["no"]) for spec in plan["phases"]}
    everything = [step for steps in by_phase.values() for step in steps]
    earlier = [step for no in range(1, phase) for step in by_phase[no]]
    first = phase if campaign_from is None else min(campaign_from, phase)
    steps = by_phase[phase]
    target = plan_file.parent.parent / "work-orders" / f"{plan['proposal_id']}-p{phase}.json"
    if any("configuration_source" in step["expect"] for step in steps):
        state = snapshot.get("state") or {}
        session = state.get("session") or {}
        native, scene, stale, unfit = _native_scene(state), session.get("nextTrafficScene"), [], []
        for step in steps:
            source, city = step["expect"].get("configuration_source"), step["expect"].get("live_city") is True
            profile = session.get("trafficRuntimeProfile"), session.get("trafficIsolationMode")
            if city and not traffic_execute.profile_matches(step["expect"], *profile):
                if traffic_execute.foreign_profile(step["expect"], profile[0]):
                    raise Halt(TRAFFIC_WRONG_BRIDGE, {"op": step["op_id"], "runtime_profile": profile[0],
                                                      "message": traffic_execute.WRONG_BRIDGE})
                unfit.append(step)  # 普通桥：这一步做不了，同期别的步骤照常编
                continue
            if _traffic_stale(step, scene):
                stale.append(step)  # 主城常重开、回档：旧读数的步骤单独作废，同期别的步骤照常编
                continue
            if source is not None and not traffic_execute.same_source(source, native, scene, frames=not city):
                raise Halt(TRAFFIC_STALE, {"op": step["op_id"], "source": source})
            if not traffic_execute.profile_matches(step["expect"], *profile):
                raise Halt("TRAFFIC_ISOLATED_PROFILE_REQUIRED", {"op": step["op_id"], "runtime_profile": profile[0]})
        if (stale or unfit) and all(step["expect"]["kind"] == traffic_execute.KIND for step in steps):
            known = {step["op_id"]: step for step in load_json(str(target))["steps"] if _was_sent(step)} if target.is_file() else {}
            for found, code, message in ((unfit, TRAFFIC_WRONG_BRIDGE, traffic_execute.WRONG_BRIDGE), (stale, TRAFFIC_STALE, TRAFFIC_REDRAFT)):
                if unsent := [step["op_id"] for step in found if not _same_step(known.get(step["op_id"]), step)]:
                    raise Halt(code, {"ops": unsent, "scene": scene, "message": message})
    road_dependencies = check_earlier(plan, snapshot, first, phase)
    _add_joins(plan, phase, earlier, steps, snapshot)

    wo_id = f"{plan['proposal_id']}-p{phase}"
    folder = plan_file.parent.parent / "work-orders"
    files = {no: folder / f"{plan['proposal_id']}-p{no}.json" for no in range(1, phase)}
    orders = {no: load_json(str(file)) for no, file in files.items() if file.is_file()}
    before = {no: old["steps"] for no, old in orders.items()}
    order = {
        "schema_version": 1, "wo_id": wo_id, "proposal_id": plan["proposal_id"], "phase": phase,
        "plan": str(plan_file), "approval": str(approval_file), "plan_sha256": city_plan.plan_sha256(plan),
        "save_id": who["save_id"], "run_id": who["run_id"], "synthetic": who["synthetic"], "revision": int(revision),
        "city_name": (snapshot.get("state") or {}).get("cityName"), "compiled_at": now_iso(), "last_stop": None,
        "snapshot_frame": ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex"),
        "steps": [{**step, "state": "pending", "attempts": 0, "result": {}} for step in steps], "orphaned": [],
        "joints": city_plan.road_joints(plan, snapshot, phase),  # verify 到现场逐处核对该接的接了、不该接的没接
        # 前面分期的设施：相邻的同名设施不能互相冒充。
        "neighbours": [s for group in before.values() for s in group if s["expect"]["kind"] == "building" and _was_sent(s)],
        "unverified_road_dependencies": road_dependencies,
        "construction_snapshot": _construction_snapshot(snapshot, steps, plan),
        "growth_rate": _growth_rate(snapshot),
    }
    older_traffic = [prior for old in orders.values()
                     if (old.get("save_id"), old.get("synthetic")) == (order["save_id"], order["synthetic"])
                     for prior in (*old["steps"], *old.get("orphaned", []))
                     if prior["expect"]["kind"] == traffic_execute.KIND and prior["state"] in ("sent", "unknown")]
    for step in order["steps"]:
        if step["expect"]["kind"] == traffic_execute.KIND:
            if unresolved := [prior["op_id"] for prior in older_traffic
                              if _same_traffic_attempt(prior, step)]:
                order.setdefault("traffic_waiting_on", {})[step["op_id"]] = unresolved
        if step["expect"]["kind"] == "sim":
            # 不写人口上限：它由 _stop_lines 现读方案，写进工单会在重编时沿用旧值，盖掉市长复批的新上限。
            step["stop_lines"] = dict(GROWTH_STOP_LINES)
    # 每一期都会带上再前面几期的，同一条只留一份。
    owed = list({_record_key(record): record for old in orders.values() for record in old.get("restore", []) if not record.get("ok")}.values())
    if owed:  # 前面分期拆了还没核对过的，连同开工前的基数一起带到本期
        order["restore"] = owed
        for key in ("outside_before", "lines_before"):  # 核对通过的工单会丢掉线路基数，两项分开找
            found = next((old[key] for old in orders.values() if key in old), None)
            if found is not None:
                order[key] = found
    if target.is_file():
        previous = load_json(str(target))
        batch_fields = ("save_id", "run_id", "synthetic", "revision", "wo_id", "plan_sha256", "approval")
        if all(previous.get(key) == order[key] for key in batch_fields):
            order["baseline_not_before"] = previous.get("baseline_not_before", previous["compiled_at"])
        _carry_over(previous, order, everything)
    _void_reworked_traffic(order["steps"], snapshot)
    _save(target, order)
    return {"ok": True, "file": str(target), "phase": phase,
            **({"later_errors": result["errors"]} if result["errors"] else {}),  # 不拦这一期，轮到那一期前要改好方案
            "warnings": result["warnings"] + _compile_warnings(plan, phase, order, before),
            **{key: order[key] for key in ("wo_id", "save_id", "run_id", "synthetic", "revision")},
            "steps": len(order["steps"]), "without_preview": sorted(
                {s["route"] for s in order["steps"] if s["route"] not in (None, "/sim/run") and not _preview_path(s)}),
            "tia_required": [s["op_id"] for s in order["steps"] if s["tia"]],
            "orphaned": [s["op_id"] for s in order["orphaned"]]}



def _is_road(step: dict[str, Any]) -> bool:
    return step["expect"]["kind"] == "net" and step["work"] == "road"


def check_earlier(plan: dict[str, Any], snapshot: dict[str, Any], first: int,
                  phase: int | None = None) -> dict[str, list[str]]:
    """同一快照核对当前工程明指的早期道路。结果只关联相应步骤。"""
    if first <= 1:
        return {}
    steps = {spec["no"]: _plan_steps(plan, spec["no"]) for spec in plan["phases"] if spec["no"] <= (phase or first)}
    earlier = [step for no, group in steps.items() if no < first for step in group if _is_road(step)]
    planned_pieces, _, planned_roads, _ = _layout(plan)
    pieces = {piece.op_id: piece for piece in planned_pieces}
    paired = {item["id"]: [{name} for name in item["with"]]
              for item in plan.get("roadworks", []) if item.get("with")}
    by_base: dict[str, list[Any]] = defaultdict(list)
    for piece in planned_pieces:
        if piece.net == "road":
            by_base[piece.base].append(piece)
    for facility in [*plan.get("facilities", []), *city_plan.extraction_lots(plan)]:
        if facility["place"] not in ("roadside", "stop") or not facility.get("link"):
            continue
        host, _ = city_plan.road_beside(planned_roads, facility)
        at = city_plan._frame(planned_roads[facility["link"]][2], float(facility["t"]))[0]
        local = {piece.op_id for piece in by_base.get(host, []) if city_plan._nearest(piece.points, at)[0] < 1.0}
        paired[facility["id"]] = [local] if local else [{host}]
    dependencies = {
        step["op_id"]: [set(group) for group in step.get("joins_to", []) if group and "existing" not in group]
        + paired.get(step["source"], [])
        for no, group in steps.items() if no >= first for step in group
    }
    if not any(dependencies.values()):
        return {}
    # 每个接头可有多条批准道路，已证其中一条即可。只检查被依赖方，不能用附近另一条路代替。
    def aliases(step: dict[str, Any]) -> set[str]:
        return {step["op_id"], step["source"], step["op_id"].rsplit("#", 1)[0]}

    known = {name for step in earlier for name in aliases(step)}
    wanted = {name for groups in dependencies.values() for group in groups if group <= known for name in group}
    if not wanted:
        return {}
    live = [(road, city_plan._road_points(road)) for road in city_plan._existing_roads(snapshot) or []]
    terrain = city_plan._usable_terrain(snapshot)
    explicit = {name for groups in paired.values() for group in groups for name in group}
    parts: dict[tuple[str, bool], list[bool]] = defaultdict(list)
    for step in earlier:
        names = wanted.intersection(aliases(step))
        if not names:
            continue
        expect = step["expect"]
        path = _path(step)
        line = city_plan._polyline(path)
        piece = pieces[step["op_id"]]
        prefabs = {name.casefold() for name in (expect["prefab"], *expect.get("alt", []))}
        compatible, same_prefab = [], []
        for road, points in live:
            def same_level(ours: float, theirs: float) -> bool:
                gap, limit = city_plan._apart(terrain, road, theirs, city_plan._along(line, ours), piece, ours)
                return gap < limit

            sign = (city_plan.road_along(line, points, same_level)
                    or city_plan.road_along(points, line, lambda theirs, ours: same_level(ours, theirs)))
            if not sign or (sign < 0 and (city_plan._is_oneway(road.get("prefab")) or expect.get("toward"))):
                continue
            compatible.append((road, points))
            if str(road.get("prefab")).casefold() in prefabs:
                same_prefab.append((road, points))

        def present(aligned: list[Any]) -> bool:
            roads = [road for road, _ in aligned]
            nodes_known = all(end in road for road in roads for end in ("startNode", "endNode"))
            return (city_plan.covers_line(line, [points for _, points in aligned])
                    and (len(roads) == 1 or nodes_known and _linked(roads, path[0], path[2], directed=True)))

        for name in names:
            parts[name, False].append(present(compatible))
            if name in explicit:
                parts[name, True].append(present(same_prefab))
    missing = {}
    for no, group in steps.items():
        if no < first:
            continue
        for step in group:
            requested = paired.get(step["source"], [])
            for group in dependencies[step["op_id"]]:
                strict = group in requested
                if group <= wanted and not any(parts.get((name, strict)) and all(parts[name, strict]) for name in group):
                    by_path = {ref.rsplit("#", 1)[0] for ref in group} if strict else group
                    missing.setdefault(step["op_id"], set()).update(by_path)
    return {op: sorted(names) for op, names in missing.items()}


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
    # 各种道路都能互接，各种航道也是；管线、电力线、轨道分水污、高低压和制式，同名才算接得上。
    def layer(step: dict[str, Any]) -> tuple[str, str]:
        return step["work"], "" if step["work"] in ("road", "seaway") else step["expect"]["prefab"]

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
    _mark_seaway_ends(plan, phase, steps, snapshot)
    for step in steps:
        if step["expect"]["kind"] == "interchange":
            step["approaches"] = approaches[step["op_id"]]
            # 立交放下以后就是一组普通道路；记住它范围内原有的路，核对时才分得清。
            at, size = tuple(step["expect"]["at"]), plan["prefabs"][step["expect"]["prefab"]]["geometry"]["size"]
            lines = [city_plan._road_points(road) for road in city_plan._existing_roads(snapshot) or []]
            step["under"] = [[list(p) for p in line] for line in lines
                             if city_plan._nearest(line, at)[0] <= math.hypot(size["x"], size["z"]) / 2 + city_plan.SNAP_M]


def _mark_seaway_ends(plan: dict[str, Any], phase: int, steps: list[dict[str, Any]], snapshot: dict[str, Any]) -> None:
    """记下航道两头该接的港口编号或 existing（现有航道），只供建完回读核对，施工前不查。

    旁边有方案里别的航道也照记：几条航道汇到同一个接口时，彼此接上不等于接上了港口。港口排在更晚分期的，期号另记在 later。
    """
    mine = [step for step in steps if step["work"] == "seaway"]
    if not mine:
        return
    pieces, _, _, sites = _layout(plan)
    lanes = [p for p in pieces if p.net == "seaway"]
    ports = [(f, sites[f["id"]].at, city_plan._shore_reach(plan, f["prefab"], sites[f["id"]]))
             for f in plan.get("facilities", []) if f["place"] in ("shoreline", "free") and f["service"] not in city_plan.UTILITY_SERVICES]
    ours, existing = _Lines(p.points for p in lanes), _Lines()
    for road in (snapshot.get("roads") or {}).get("roads") or []:  # 航道不在 road_graph 里
        ends = [_xz(road["start"]), _xz(road["end"])] if "seaway" in str(road.get("prefab")).casefold() else []
        # 续办时本方案已建的航道、港口自带的航道也在快照里，都不算现有航道
        if ends and any(ours.gap(p) == math.inf for p in ends) and not any(all(dist(at, p) <= 2 * reach for p in ends) for _, at, reach in ports):
            existing.add(ends)
    for step in mine:
        step["outer"], step["later"] = {}, {}
        for i, end in enumerate(_path(step)[::2]):
            if existing.gap(end) < city_plan.SNAP_M:
                step["outer"][str(i)] = "existing"
                continue
            near = [p for p in lanes if city_plan._nearest(p.points, end)[0] < city_plan.SNAP_M]
            far = [p for lane in near for p in (lane.points[0], lane.points[-1]) if dist(p, end) >= city_plan.SNAP_M]
            through = any((a[0] - end[0]) * (b[0] - end[0]) + (a[1] - end[1]) * (b[1] - end[1]) < 0 for a in far for b in far)
            # 落点可偏开一个 reach，接口离中心最多又一个；航道从这里穿过去的只认一个，免得把路过的算进来。还能走得离港口更近的不是接口
            found = min(((gap, f["phase"], f["id"]) for f, at, reach in ports if (gap := dist(at, end)) <= (reach if through else 2 * reach)
                         and all(dist(at, p) > gap for p in far)), default=None)
            if found:
                step["outer"][str(i)] = found[2]
                if found[1] > phase:
                    step["later"][str(i)] = found[1]
            elif all(p.op_id == step["op_id"] for p in near):
                step["outer"][str(i)] = "existing"


def _compile_warnings(plan: dict[str, Any], phase: int, order: dict[str, Any],
                      before: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out = []

    def warn(code: str, ids: list[str], message: str) -> None:
        if ids:
            out.append({"code": code, "ids": ids, "phase": phase, "message": message})

    for no, steps in before.items():
        warn("EARLIER_PHASE_UNFINISHED", [s["op_id"] for s in steps if s["state"] != "ok"], f"第 {no} 期工单还有步骤没有记为完成")
    waiting = consultation.tia_rulings(plan, order["plan"], consultation.tia_due(plan, order["plan"], [phase]))[1]
    warn("TIA_APPLICABILITY", list(waiting), "车站、码头、机场、货运站、大学或大医院，须由对口规划局认定是否要做 TIA；没有有效的“不适用”认定，连续施工会推迟，单独施工要附 TIA 回执。"
                                             + consultation.by_reason(waiting))
    warn("UPGRADE_OVERWRITES", [u["id"] for u in plan.get("upgrades", []) if u["phase"] == phase and u.get("segments")],
         "现装桥的道路升级是覆盖写：现状路段上人工设过的禁转、斑马线和已有升级会丢；带 roadUpgradeEdit 能力的桥按增量写")
    warn("ORPHANED", [s["op_id"] for s in order["orphaned"]],
         "已建成但现行方案不再包含，施工不会拆它们；须市长决定去留")
    scene, loaded = _compiled_load(order)
    waiting_traffic = [s for s in order["steps"] if s["expect"].get("live_city") is True and not _was_sent(s)]
    if waiting_traffic and (order["construction_snapshot"] or {}).get("traffic_runtime_profile") != traffic_execute.CITY_PROFILE:
        warn(TRAFFIC_WRONG_BRIDGE, [s["op_id"] for s in waiting_traffic], f"{traffic_execute.WRONG_BRIDGE}。这几步没有发送，同期其他步骤照常")
    else:
        warn(TRAFFIC_STALE, [s["op_id"] for s in waiting_traffic if _traffic_stale(s, scene)], TRAFFIC_REDRAFT)
        for step in waiting_traffic:
            warn(TRAFFIC_STALE, [step["op_id"]] if "traffic_void" in step else [], step.get("traffic_void", ""))
    for op, note in _traffic_reloaded(order["steps"], scene, loaded).items():
        warn("TRAFFIC_RELOADED", [op], note)
    return out


def _same_step(prior: dict[str, Any] | None, step: dict[str, Any]) -> bool:
    return prior is not None and all(prior.get(key) == step.get(key) for key in ("route", "params", "expect"))


def _carry_over(old: dict[str, Any], new: dict[str, Any], everything: list[dict[str, Any]]) -> None:
    """续办：已建的靠回读重新认定，只带过来回读认不出的状态、桥给过的实际位置和市长的拆除批准。"""
    if (old["save_id"], old["synthetic"]) != (new["save_id"], new["synthetic"]):
        raise Halt("IDENTITY_MISMATCH", f"已有的工单属于存档 {old['save_id']}")
    started = any(step["state"] != "pending" or step["attempts"] for step in old["steps"])
    if started and new["revision"] <= old["revision"]:
        raise Halt("REVISION_NOT_ADVANCED", f"工单已在 revision {old['revision']} 开工，须加一、重新采集后再编制")
    if old.get("removed"):
        new["removed"] = old["removed"]
    left = {step["op_id"]: step for step in old["steps"]}
    sent, same = set(), {step["op_id"] for step in everything} - set(left)  # same：没变的路段，含前面分期的
    for step in new["steps"]:
        prior = left.get(step["op_id"])
        if not _same_step(prior, step):
            continue
        del left[step["op_id"]]
        for key in ("demolish_approval", "accept_warnings", "stop_lines"):  # 人在工单里写的和停手线跟着步骤走
            if prior.get(key):
                step[key] = prior[key]
        step["was_sent"] = _was_sent(prior)
        same.add(step["op_id"])
        if step["was_sent"]:
            sent.add(step["op_id"])
            if step["expect"]["kind"] == traffic_execute.KIND:
                step.update({key: prior[key] for key in ("state", "attempts", "result")})
                continue
        if prior["state"] in ("sent", "unknown") or (prior["state"] == "failed" and (
                _acknowledged(prior) or not _definite_refusal(prior["result"].get("response")))) or (
                prior["state"] == "ok" and step["expect"]["kind"] in ("interchange", "sim", "junction", "terrain")):
            # 旧桥靠回执认路口控制；整平过的地上后来修路、盖楼会改高程，见 _terrain
            step.update({key: prior[key] for key in ("state", "attempts", "result", "under") if key in prior}, recheck=True)
            if prior["state"] == "failed" and "ineffective" not in step["result"]:
                step["state"] = "unknown"
        else:
            step["result"] = {key: prior["result"][key] for key in HINTS if key in prior["result"]}
            why = prior["result"].get("blocked") or prior["result"].get("last_blocked")
            if why and prior["state"] != "ok":  # 跳过原因跟着走，免得重编后停在补建之前时清单漏报
                step["result"]["last_blocked"] = why
    # 拆了什么、开工前有什么，重编后现场已看不出来。
    for key in ("outside_before", "lines_before", "growth_base", "growth_own", "bottleneck_streak"):
        if key in old:
            new[key] = old[key]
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
                       if step["expect"]["kind"] not in ("sim", "checkpoint", "dezone", "dezone_demolish", "terrain", *CHANGE_KINDS)
                       and not _still_planned(step, everything)]


def _same_traffic_attempt(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    old, new = previous["expect"], current["expect"]
    if old["kind"] != traffic_execute.KIND or new["kind"] != traffic_execute.KIND:
        return False
    # Revision recompilation can detach an already sent step as OP@rN.
    # A different native entity version does not resolve that logical operation.
    logical = re.sub(r"@r[1-9][0-9]*$", "", previous["op_id"])
    if logical == current["op_id"]:
        return True
    # 主城重新载入后按新读数另批的步骤：上次没定的那一次已由新读数看清，不再拖住它。
    earlier = (old.get("configuration_source") or {}).get("scene")
    if new.get("live_city") is True and earlier and earlier != new["configuration_source"]["scene"]:
        return False
    return traffic_execute.same_control(old, new)


TRAFFIC_AGAIN = "重新读数、出草稿，换新编号放进未开工的分期重新登记；改法和已批配方相同就引原话，不用再问市长，超出才问"
TRAFFIC_REDRAFT = f"换过载入（重开游戏、读档或回档），这几步的读数作废，没有发送。要做就{TRAFFIC_AGAIN}。同期其他步骤照常"
TRAFFIC_REWORKED = f"这个路口的路改过（换路型、加宽、道路升级，或新接、拆了路），起草时的车道编号不作数了，没有发送。{TRAFFIC_AGAIN}。其他步骤照常"
TRAFFIC_ROADS_FIRST = ("这一步先不发送，其他步骤照常。先做完这些路，再重采快照、重新编单：路口的接线和车道没变就按原批准写，变了会在发送前停下，"
                       "那时再重新读数、起草")


def _void_reworked_traffic(steps: list[dict[str, Any]], snapshot: dict[str, Any]) -> None:
    """同期要改、要拆或要新接的路就在交通步骤的路口上：编单时先说明，这一步等路做完重编再写。漏掉的由发送前的车道比对拦下。"""
    lanes = [step for step in steps if step["expect"].get("live_city") is True and step["expect"]["control"] == "lanes" and not _was_sent(step)]
    works = [step for step in steps if step["expect"]["kind"] in ("approach", "upgrade", *city_plan.ROADWORK_KINDS) or _is_road(step)]
    if not lanes or not works:
        return
    roads = city_plan._existing_roads(snapshot) or []
    for step in lanes:
        node = int(step["expect"]["node"].split(":")[0])
        legs = [road for road in roads if node in (road.get("startNode"), road.get("endNode"))]
        if found := [work["op_id"] for work in works if _reworks_a_leg(work, node, legs)]:
            step["traffic_void"] = f"同期的 {'、'.join(found)} 要动接在这个路口上的路。{TRAFFIC_ROADS_FIRST}"


def _reworks_a_leg(work: dict[str, Any], node: int, legs: list[dict[str, Any]]) -> bool:
    """这一步还没做，而且要改、要拆的是 legs 里的路，或新路有一头落在这个路口。"""
    expect = work["expect"]
    ends = [city_plan._road_points(road)[0 if road.get("startNode") == node else -1] for road in legs]
    if expect["kind"] == "net":  # 发过的，或路口上已经有一段沿着它的，按做完算
        line = city_plan._polyline(_path(work))
        return (not _was_sent(work) and any(dist(a, b) <= city_plan.SNAP_M for a in (line[0], line[-1]) for b in ends)
                and not any(city_plan.road_along(line, city_plan._road_points(road)) for road in legs))
    if expect["kind"] in city_plan.ROADWORK_KINDS:
        return bool(city_plan.roadwork_state(expect, legs)[2])
    if expect["kind"] == "upgrade":  # 快照里读不到升级，发过的按做完算
        line, names = city_plan._polyline(city_plan.points_path(expect["path"])), {name.casefold() for name in expect["prefabs"]}
        return not _was_sent(work) and any(
            str(road.get("prefab")).casefold() in names
            and city_plan.road_along(line, city_plan._road_points(road), city_plan.level_with(expect.get("y"), road)) for road in legs)
    around = []
    for road in legs:
        line = city_plan._road_points(road)
        a, b = line[:2] if road.get("startNode") == node else (line[-1], line[-2])
        if dist(a, tuple(expect["at"])) <= city_plan.SNAP_M:
            size = dist(a, b) or 1.0
            around.append((city_plan._bearing(((b[0] - a[0]) / size, (b[1] - a[1]) / size)), road))
    road = _by_bearing(around, expect["bearing"])
    return road is not None and str(road.get("prefab")).casefold() != expect["prefab"].casefold()


def _traffic_stale(step: dict[str, Any], scene: Any) -> bool:
    """主城的交通步骤是按另一次载入的读数编的。实体编号可能已换，桥里也没有那次写入的记录。"""
    expect = step["expect"]
    return expect.get("live_city") is True and expect["configuration_source"]["scene"] != scene


def _compiled_load(order: dict[str, Any]) -> tuple[Any, Any]:
    """编工单时那次载入的场景号和起始帧。"""
    compiled = order.get("construction_snapshot") or {}
    return compiled.get("traffic_scene"), (compiled.get("scene") or [None, None])[-2]


def _traffic_reloaded(steps: list[dict[str, Any]], scene: Any, loaded: Any) -> dict[str, str]:
    """换过载入以前发过或做成的主城交通步骤 → 说明。不重发、不记成没建成，也不当作仍然有效。"""
    out = {}
    for step in steps:
        if _was_sent(step) and _traffic_stale(step, scene):
            result = step["result"]
            frame = result.get("sent_frame", (result.get("traffic_readback") or {}).get("frame"))
            out[step["op_id"]] = (
                "读回的存档比这次写入还早，这项设置已经不在了" if type(frame) is int and type(loaded) is int and loaded < frame
                else "换过载入，未核对：设置跟着存档走，若读回的是写入之前的存档就已经没了。用 traffic_reload.py 比对，或到路口看")
            out[step["op_id"]] += f"。不会自动重做，要再做就{TRAFFIC_AGAIN}"
    return out


TRAFFIC_UNLOCK = ("停下交通写入，修路、建筑、划区和存档照常。要解开交通写入口：先用 rollback_slots.py save --lock-token T 存下当前进度，再用 rollback_slots.py restore "
                  "--slot 它给的槽名 --lock-token T --execute 载入刚存的这份，施工不会丢；载入后重新读数，核对这个路口。只有决定放弃本批成果，才 restore 开工前的基准档，"
                  "那会丢掉它之后的全部施工")
TRAFFIC_LOCKED = f"这次载入里有一次交通写入结果未定，桥已锁交通写入口，等多久都不会放开，不要反复重试。{TRAFFIC_UNLOCK}"


def _traffic_dispatch_recorded(step: dict[str, Any]) -> bool:
    result = step["result"]
    return (step["attempts"] == 1 and type(result.get("sent_revision")) is int
            and type(result.get("sent_frame")) is int and bool(result.get("sent_at"))
            and isinstance(result.get("traffic_scene"), dict))


TRAFFIC_ATTEMPT_KEYS = ("traffic_preview", "traffic_scene", "sent_revision", "sent_at", "sent_frame", "response",
                        "traffic_verdict", "traffic_readback", "traffic_readback_error", "traffic_undo")


def _traffic_brief(reply: Any) -> dict[str, Any]:
    """回执原件很大（两份全路口读数），停工原因里只放结论，原件留在工单步骤里。"""
    reply = reply if isinstance(reply, dict) else {}
    body = reply.get("body") if isinstance(reply.get("body"), dict) else {}
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    return {"http": reply.get("status"), "status": body.get("status"), "reason": data.get("reason"),
            "error": reply.get("error") or body.get("error") or data.get("error")}


def traffic_note(code: str, reason: Any) -> str:
    """主城交通步骤没做成的原因，说成一句话。桥的回执原件留在工单步骤里。"""
    if not isinstance(reason, dict):
        return str(reason or "")
    if reason.get("message"):
        return str(reason["message"])
    if code == "STOP_LINE":
        return "这个路口或受影响的路上正有故障，没有发送。先按故障处理，解除后再写"
    if code not in TRAFFIC_NOT_WRITTEN:
        return f"停在 {code}，原件在工单这一步的 result 里"
    if traffic_execute.write_in_progress(reason.get("body")):
        return "没有发送：桥正在写另一次交通设置。等几秒再跑同一条命令"
    bridge = reason.get("bridge") or (_traffic_brief(reason) if "body" in reason else reason)
    if traffic_execute.writes_locked(bridge):
        return f"没有写进去，现在和写入前一样。{TRAFFIC_LOCKED}"
    said = [str(value) for value in (bridge.get("reason"), bridge.get("error"), bridge.get("status")) if type(value) in (str, int)]
    if reason.get("restored"):
        text = f"{'写进去以后核对没有通过' if reason.get('failures') else '没有写成'}，已读回确认现在和写入前一样"
        said = reason.get("failures") or said
    elif code == "REQUEST_REFUSED":
        text = "桥没有写入，设置没有变"
    else:
        text = {"NATIVE_PREVIEW_UNSUPPORTED": "桥只给了诊断，这一项写不了，没有发送",
                "TRAFFIC_NO_CHANGE": "桥说已经是要的设置，另读的一次却不是，没有发送",
                "TRAFFIC_BEFORE_OR_IMPACT_UNVERIFIED": "写入前的设置或受影响的路读不清，没有发送",
                "TRAFFIC_READBACK_SCENE_UNVERIFIED": "这个路口没有读成，或读数不是这次载入的，没有发送",
                }.get(str(reason.get("reason")), "预览没有通过，没有发送")
    return f"{text}。原因：{'；'.join(said[:4])}" if said else text


def traffic_not_written(step: dict[str, Any], code: str) -> bool:
    """主城的交通步骤确知没写进去，或已读回原样：仍是待办，后面的步骤可以继续。说不清写没写的不在内。"""
    return (step["expect"].get("live_city") is True and code in TRAFFIC_NOT_WRITTEN and not _was_sent(step) and step["attempts"] == 0
            and not any(key in step["result"] for key in ("sent_at", "sent_frame", "sent_revision")))


def _earthwork(expect: dict[str, Any], gaps: list[float]) -> dict[str, float]:
    """框内还要填多少、挖多少，最大高差多少。"""
    x0, z0, x1, z1 = expect["rect"]
    each = (x1 - x0) * (z1 - z0) / len(gaps)
    return {"fill_m3": round(sum(gap for gap in gaps if gap > 0) * each), "cut_m3": round(-sum(gap for gap in gaps if gap < 0) * each),
            "worst_m": round(max(map(abs, gaps)), 2)}


def _was_sent(step: dict[str, Any]) -> bool:
    return step["state"] != "pending" or bool(step.get("was_sent"))


def _acknowledged(step: dict[str, Any]) -> bool:
    """桥对这一步回过成功。"""
    return 200 <= ((step["result"].get("response") or {}).get("status") or 0) < 300


def _definite_refusal(response: Any) -> bool:
    status = response.get("status") if isinstance(response, dict) else None
    if status == 409:  # 409 多半说不清；只有游戏校验没过、桥清掉预演、写明什么都没动的这一句算数
        body = response.get("body")
        if isinstance(body, dict) and body.get("code") == "DECOR_NOT_APPLIED":  # 桥在应用前停下、临时对象已清
            return True
        # Placemaker 作业占着时桥整个不收别的写请求
        if isinstance(body, dict) and body.get("code") == "PLACEMAKER_BUSY" and body.get("applied") is False:
            return True
        error = body.get("error") if isinstance(body, dict) else None
        return isinstance(error, str) and " blocked by game validation (" in error and error.endswith("); nothing was changed")
    return type(status) is int and 400 <= status < 500 and status not in (408, 409, 425, 429, 499)


def _network_refused(status: int, body: Any) -> bool:
    """成片铺路在应用前被桥整批拒绝、一段没建：只认桥 RefusedNetwork 的这两个码，别的 409 仍算说不清。"""
    return (status == 409 and isinstance(body, dict) and body.get("error") in ("network_blocked", "network_incomplete")
            and body.get("applied") is False)


def _lost(step: dict[str, Any]) -> bool:
    """发出过、桥没回过成功：现场对不上时认不出做没做成。"""
    return step["state"] in ("sent", "unknown") and not _acknowledged(step)


def reopen(order: dict[str, Any], bridge: _Bridge) -> bool:
    """连续施工再次运行时，上次跳过的步骤重新放开，原因另存 last_blocked。返回有没有改动。

    已发送和失败步骤保留原状态，调度标记的移除不会触发重发。
    """
    changed = False
    for step in order["steps"]:
        blocked = step["result"].pop("blocked", None)
        if blocked is None:
            continue
        changed = True
        step["result"]["last_blocked"] = blocked
    return changed


def _still_planned(step: dict[str, Any], steps: list[dict[str, Any]]) -> bool:
    """现行方案的某一步会在原地留下同样的东西，就不算遗留。"""
    expect = step["expect"]
    if expect["kind"] == traffic_execute.KIND:
        return False  # A removed or rewritten control retains its dispatch history.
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

def _audit_summary(order: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    try:
        summary = json.loads((path or work_order_lock.DEFAULT_AUDIT_SUMMARY).read_text(encoding="utf-8"))
        same = (summary["save_id"], str(summary["revision"]), summary["synthetic"]) == (
            order["save_id"], str(order["revision"]), order["synthetic"])
    except (OSError, ValueError, KeyError, TypeError):
        same = False
    if not same or summary.get("audit_scope") != "full":
        raise Halt("AUDIT_MISMATCH", f"没有存档 {order['save_id']}、revision {order['revision']} 的 full 体检摘要")
    # 工单按分期收窄市长容许条件；连续施工开工核对只给了身份，看全城结论。
    return jam_tolerance.narrow(summary, order) if "approval" in order else summary


def _audit_input_ok(summary: dict[str, Any]) -> bool:
    """继续使用现有 full 的采集、覆盖及身份结果。健康和核对表只用于记录。"""
    return (summary.get("audit_scope") == summary.get("coverage_scope") == "full"
            and summary.get("coverage_status") == sc.COVERAGE_OK
            and all(summary.get(key) is True for key in ("coverage_complete", "pipeline_ok", "identity_ok"))
            and summary.get("mode") in ("finite", "unlimited")
            and summary.get("needs_user_confirmation") is False)


def _gap_items(summary: dict[str, Any], step: dict[str, Any]) -> list[dict[str, Any]]:
    """补缺口清单里允许这一步的条目：清单内设施、它挂靠的路、停清单内站牌的公交线，以及水电污缺口的电力线和管线。

    零居民、水电污还没配齐时，水电污条目另放行修路，立交除外。
    """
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


def _approved_tokens(items: Any) -> set[str]:
    return set(items) if isinstance(items, list) and all(_text(item) for item in items) else set()


def _is_traffic_fix(summary: dict[str, Any], step: dict[str, Any], approval: Any = None) -> bool:
    """明确的治堵专项以真实点名和批准项目为准，旧警报消失不会撤销批准。"""
    if step["work"] != "road" or not isinstance(approval, dict):
        return False
    given = _approved_tokens(approval.get("codes"))
    named = {step["op_id"], step["source"]} & _approved_tokens(approval.get("steps"))
    codes = {item.get("key") for item in summary.get("traffic_fix") or []}
    return bool(named and given & (codes or TRAFFIC.keys()))


def _red_light_approval_block(order: dict[str, Any], summary: dict[str, Any], step: dict[str, Any],
                              approval: Any) -> tuple[str, Any] | None:
    """显式专项的批准只覆盖它所列的工步和本次存档身份。"""
    if not isinstance(approval, dict):
        return "GAP_FILL_APPROVAL_REQUIRED", "缺本单的专项批准"
    steps, codes = approval.get("steps") or [], approval.get("codes")
    named = isinstance(steps, list) and (not steps or step["op_id"] in steps or step["source"] in steps)
    available = {item.get("key") for item in _gap_items(summary, step)}
    traffic = _is_traffic_fix(summary, step, approval)
    if (type(approval.get("revision")) is int
            and (approval.get("save_id"), approval["revision"]) == (order["save_id"], order["revision"])
            and all(_text(approval.get(key)) for key in ("approved_by", "evidence"))
            and _approved_tokens(codes) and named
            and (traffic or bool(_approved_tokens(codes) & available)
                 and (summary.get("gap_fill_finance_check") is not True or _text(approval.get("cost_note"))))):
        return None
    traffic_codes = {item.get("key") for item in summary.get("traffic_fix") or []} or TRAFFIC.keys()
    is_traffic = bool(steps) or bool(_approved_tokens(codes) & traffic_codes)
    return ("TRAFFIC_FIX_APPROVAL_REQUIRED" if is_traffic else "GAP_FILL_APPROVAL_REQUIRED",
            {"op": step["op_id"], "message": "专项批准须属于本轮，并点明可施工的问题和工步。"})


def _scope_block(summary: dict[str, Any], step: dict[str, Any], approval: Any = None) -> tuple[str, str] | None:
    """读同一份已有摘要核实输入；城市综合结果不否决已批准的独立步骤。"""
    del approval
    if not _audit_input_ok(summary):
        return "AUDIT_BLOCKED", "本轮 full 体检没有确认采集完整、身份一致和经济模式"
    if (step.get("expect") or {}).get("kind") in ("setting", "line_setting") and (
            summary.get("build_allowed") is not True or summary.get("build_scope") != "NORMAL"):
        return "AUDIT_BLOCKED", "全城设置沿用原城市级许可"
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
        return "TIA_REQUIRED", f"高密住宅、商业加密，以及没有“不适用”认定的车站、码头、机场、货运站、大学、大医院，须用 --tia-receipt 附本工单的 TIA 准入回执。{TIA_SAMPLING}"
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


def _known_jam(named: Any, order: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    """市长知道路口堵着、仍点名照建的记录，照实写未通畅，不当成 TIA 通过。只认本存档、本方案、点到名的设施。"""
    if not (isinstance(named, dict) and (named.get("save_id"), named.get("proposal_id")) == (order["save_id"], order["proposal_id"])
            and {step["op_id"], step["source"]} & _approved_tokens(named.get("steps"))):
        raise Halt("TIA_REQUIRED", f"--tia-known-jam 没有点名本存档、本方案的 {step['source']}；steps 和 jammed_intersection_ids 都写成字符串列表")
    missing = [key for key in ("approved_by", "evidence", "date") if not _text(named.get(key))]
    if not _approved_tokens(named.get("jammed_intersection_ids")):
        missing.append("jammed_intersection_ids")
    if missing:
        raise Halt("TIA_REQUIRED", f"--tia-known-jam 缺 {'、'.join(missing)}：写明市长原话、时间和已知堵着的路口")
    return {"status": "路口未通畅，市长知情照建", **{key: named[key] for key in
                                            ("jammed_intersection_ids", "approved_by", "evidence", "date")}}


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
    if (step.get("expect") or {}).get("kind") == traffic_execute.KIND:
        return traffic_execute.preview_path(step["expect"])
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
    if over.get("kept"):
        return f"占用格 {over['occupied_cells']} 格没有改，底下没有会被清掉的自长建筑；其余空格已划"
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
        if record["kind"] in ("expressway", "road", "net", "critical"):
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

def _sim(bridge: _Bridge, **params: Any) -> dict[str, Any]:
    try:
        status, body = bridge.call("POST", "/sim/run", params)
    except bridge_guard.BridgeTransportError as exc:
        raise Halt("SIM_UNKNOWN", f"推进模拟的请求没有回音（{exc}）；请看游戏是否在运行，续办会按帧号接上") from exc
    if status != 200:
        raise Halt("SIM_FAILED", {"status": status, "body": body})
    return body if isinstance(body, dict) else {}


def _native_scene(state: dict[str, Any]) -> tuple[Any, ...] | None:
    session, sim = state.get("session") or {}, state.get("simulation") or {}
    fields = (session.get("loadGeneration"), session.get("loadedFrameIndex"), sim.get("frameIndex"))
    if _text(city := session.get("sessionGuid")) and all(type(value) is int and value >= 0 for value in fields):
        return city, session.get("instigatorGuid"), *fields
    return None


def _construction_snapshot(snapshot: dict[str, Any], steps: list[dict[str, Any]],
                           plan: dict[str, Any]) -> dict[str, Any] | None:
    scene = _native_scene(snapshot.get("state") or {})
    if scene is None:
        return None
    deadlocks = (snapshot.get("vehicles") or {}).get("deadlocks") or {}
    notifications = (snapshot.get("notifications") or {}).get("notifications")
    targets = {key: [row for row in notifications if isinstance(row, dict) and row.get("type") == icon]
               for key, icon in OUTAGE_ICONS.items()} if isinstance(notifications, list) else {}
    frontage = operation_faults.frontage_ids(snapshot, steps, plan)
    traffic_steps = [step for step in steps if step["expect"]["kind"] == traffic_execute.KIND]
    if traffic_steps:
        roads = (snapshot.get("road_graph") or {}).get("roads") or []
        for step in traffic_steps:
            expect = step["expect"]
            nodes = {node[0] for node in traffic_execute.configuration_members(expect)}
            nodes.add(int(expect["node"].split(":")[0]))
            frontage[step["op_id"]] = [road["road"] for road in roads if road.get("road")
                                       and nodes.intersection((road.get("startNode"), road.get("endNode")))]
    session = snapshot["state"].get("session") or {}
    return {"scene": list(scene), "frontage": frontage,
            **({"traffic_scene": session.get("nextTrafficScene"),
                "traffic_runtime_profile": session.get("trafficRuntimeProfile"),
                "traffic_isolation_mode": session.get("trafficIsolationMode")} if traffic_steps else {}),
            "faults": {"deadlocks": deadlocks.get("count"),
                       "deadlock_items": deadlocks.get("items"), "outage_targets": targets}}


def _outages(bridge: _Bridge) -> dict[str, Any]:
    """缺水、污水倒灌、缺电的楼数。城市事实分区读不到（旧桥、读档后旧值）就数告警图标；仍读不到记 None。"""
    try:
        status, body = bridge.call("GET", "/city/facts", {"sections": "water,electricity"})
    except bridge_guard.BridgeTransportError:
        status, body = 0, None
    facts = city_facts.sections({city_facts.BLOCK: body}) if status == 200 else {}
    water, power = facts.get("water") or {}, facts.get("electricity") or {}
    out = {"no_water": water.get("buildingsWithoutWater"), "sewage_backup": water.get("buildingsWithSewageBackup"),
           "no_power": power.get("buildingsWithoutPower")}
    if any(type(value) is not int for value in out.values()):
        notes = bridge.read("/city/notifications", limit=1000)
        rows = notes.get("notifications")
        if isinstance(rows, list):
            targets = {key: [row for row in rows if row.get("type") == icon] for key, icon in OUTAGE_ICONS.items()}
            if notes.get("total", len(rows)) <= len(rows):
                for key, found in targets.items():
                    if type(out[key]) is not int:
                        out[key] = len({str(row.get("target")) for row in found})
            out["outage_targets"] = targets
    return out


def _city_readings(bridge: _Bridge) -> dict[str, Any]:
    """推进中暂停下来读的一组数。排队记录可能没有实体编号。"""
    overview = bridge.read("/city/overview")
    traffic = bridge.read("/city/traffic", limit=20)
    vehicles = bridge.read("/city/vehicles", limit=20)
    queues = []
    # 05 §3.6：低于 25% 且排队不少于 10 辆的路段。
    slow, observed, unread = set(), set(), set()
    flow_unread = []
    bottlenecks = traffic.get("bottlenecks") or {}
    for source, key, rows in (("worstRoads", "road", traffic.get("worstRoads") or []),
                              ("bottlenecks.items", "owner", bottlenecks.get("items") or [])):
        for row in rows:
            entity, flow = row.get(key), row.get("flowPercent")
            index = (entity or {}).get("index")
            if type(flow) not in (int, float):
                unread.add(index)
                flow_unread.append({"source": source, "entity": entity, "flowPercent": flow})
                continue
            observed.add(index)
            if flow < 25 and index is not None:
                slow.add(index)
    for head in vehicles.get("queueHeads") or []:
        where = head.get("location") or {}
        queues.append({"vehiclesQueued": head.get("vehiclesQueued") or 0,
                       **{key: where.get(key) for key in ("kind", "prefab", "position", "entity")}})
    long_queues = [(q["entity"] or {}).get("index") for q in queues if q["vehiclesQueued"] >= 10]
    stuck = [index for index in long_queues if index in slow]
    unknown = bool((unread - observed) & (set(long_queues) - {None}))
    return {"at": now_iso(), "game_time": overview.get("gameDateTime"), "population": overview.get("population"),
            "population_with_move_in": overview.get("populationWithMoveIn"),
            "bottlenecks": bottlenecks.get("count"),
            "deadlocks": (vehicles.get("deadlocks") or {}).get("count"),
            "deadlock_items": (vehicles.get("deadlocks") or {}).get("items"),
            "traffic_flow_percent": traffic.get("cityTrafficFlowPercent"), "stopped_vehicles": vehicles.get("stoppedVehicles"),
            "driving_vehicles": vehicles.get("drivingVehicles"),
            "slow_queues": None if unknown else len(stuck), "slow_places": sorted(set(stuck)),
            **({"flow_unread": flow_unread} if flow_unread else {}),
            **({"slow_queues_confirmed": len(stuck)} if unknown else {}),
            "queues": sorted(queues, key=lambda q: -q["vehiclesQueued"])[:10], **_outages(bridge)}


def _stop_lines(plan: dict[str, Any], phase: int, written: dict[str, Any] | None,
                jam: dict[str, Any] | None = None) -> dict[str, Any]:
    """jam 是本期生效的市长容许条件（jam_tolerance.of_order），只影响瓶颈处数。"""
    lines = {**GROWTH_STOP_LINES, **{key: value for key, value in (written or {}).items()
                                      if key in GROWTH_STOP_LINES or key == "population_add_max"}}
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




def _population_breaches(reading: dict[str, Any], base: dict[str, Any], lines: dict[str, Any]) -> list[str]:
    cap = lines["population_add_max"]
    if cap is None:
        return []
    population, start = reading.get("population_with_move_in"), base.get("population")
    if type(population) is not int or type(start) is not int:
        return ["读不到含迁入中人口或开始时的 population，按未核实处理"]
    added, own = population - start, base.get("own", 0)
    if added <= 0 or added < cap * lines["population_ratio"]:
        return []
    return [f"全城含迁入中人口已增加 {added}，到了上限 {cap} 的 {lines['population_ratio']:.0%}；" + (
        f"其中 {own} 是续跑前本期已带来的（估算），其余含全城自然增长" if own else
        "这个数含全城自然增长，不都是本期带来的")]


def _breaches(reading: dict[str, Any], base: dict[str, Any], lines: dict[str, Any], streak: list[list[int]]) -> list[str]:
    """显式推进及观察仍读原生四线，读不到的项保留未知。"""
    limits = {"deadlocks": "死锁", "no_water": "缺水建筑", "sewage_backup": "污水倒灌建筑", "no_power": "缺电建筑"}
    found = _population_breaches(reading, base, lines)
    unread = [key for key in limits if type(reading.get(key)) is not int]
    if unread:
        found.append(f"读不到 {'、'.join(unread)}，按未核实处理")
    found.extend(f"{what} {reading[key]}，停手线 {lines[f'{key}_max']}"
                 for key, what in limits.items() if key not in unread and reading[key] > lines[f"{key}_max"])
    return found


def _advance(bridge: _Bridge, order: dict[str, Any], clock: dict[str, Any], segment_h: float, spent: Callable[[], bool],
             watch: Callable[[], list[str]], params: dict[str, Any] | None = None,
             on_authorized_stop: Callable[[dict[str, Any]], None] | None = None) -> tuple[bool, list[str]]:
    """把模拟推进到 clock 的目标帧，每段不超过 segment_h；每次暂停下来先读停手线。返回 (到时没有, 触到的停手线)。

    到时、额度用完或被游戏卡住都先暂停再退出；目标帧由调用方落盘，续办只补剩下的时间。
    游戏在跑而跑的不是本次发出的这一段（市长取消了暂停，或上次没停下来），先暂停读停手线，不能任它一路跑到目标帧。
    """
    segment_end, native_stop = None, None
    while True:
        state = _game_state(bridge, order)
        sim = state["simulation"]
        if on_authorized_stop and native_stop is not None and sim["paused"] is True and sim["frameIndex"] == native_stop:
            on_authorized_stop(state)
            native_stop = None
        left = clock["target_frame"] - sim["frameIndex"]
        if sim["frameIndex"] < clock["start_frame"]:
            raise Halt("SAVE_ROLLED_BACK", "游戏帧号比推进开始时还小，说明读回了旧档")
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
            hours = round(max(0.1, min(left / FRAMES_PER_HOUR, segment_h)), 3)
            reply = _sim(bridge, hours=hours, **(params or {}))
            target = reply.get("targetFrame")
            native_stop = target if type(target) is int and target > sim["frameIndex"] else None
            segment_end = native_stop or sim["frameIndex"] + int(hours * FRAMES_PER_HOUR)
        elif segment_end is None or sim["frameIndex"] > segment_end + SIM_SLACK_FRAMES:
            _sim(bridge, cancel=True)
            segment_end = native_stop = None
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
        self.plan_zone_scope: bridge_guard._PlanZoneScope | None = None
        self.plan_traffic_scope: bridge_guard._PlanTrafficScope | None = None
        self.plan_batch_scope: bridge_guard._PlanBatchScope | None = None
        self.posts = 0  # 发过几次非只读请求（预演、模拟也算）

    def call(self, method: str, path: str, params: dict[str, Any], *, body: Any = None,
             timeout: float = TIMEOUT_S, zone_step: str | tuple[str, ...] | None = None,
             traffic_step: str | None = None, batch: tuple[bridge_guard.BuildBatchItem, ...] | None = None) -> tuple[int, Any]:
        query = urlencode({k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()})
        target = f"{path}?{query}" if query else path
        plan_zone = (bridge_guard._PlanZoneRequest(self.plan_zone_scope, zone_step, target)
                     if self.plan_zone_scope is not None and zone_step is not None else None)
        traffic_auth = ({"plan_traffic": bridge_guard._PlanTrafficRequest(self.plan_traffic_scope, traffic_step)}
                        if self.plan_traffic_scope is not None and traffic_step is not None else {})
        batch_auth = ({"plan_batch": bridge_guard._PlanBatchRequest(self.plan_batch_scope, batch)}
                      if self.plan_batch_scope is not None and batch is not None else {})
        self.posts += method != "GET"
        reply = bridge_guard.guarded_request(
            method, target, role=self.role, lock_token=self.token, body=body, timeout=timeout,
            transport=self.transport, return_http_error=True, plan_zone=plan_zone, **traffic_auth, **batch_auth)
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


def _named_upgrades(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [row for row in rows if str(row.get("prefab")).casefold() == name.casefold()]


def _upgrade_spot(host: dict[str, Any], expect: dict[str, Any]) -> city_plan.Point:
    return plan_buildings.world(_xz(host["position"]), float(host.get("facingDegrees") or 0), expect["offset"])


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


class _ZoneReadback:
    """一份不分页的全城分区格，按位置分桶。只读核对（verify）和整批划区用。"""

    BUCKET_M = 64

    def __init__(self, data: dict[str, Any]) -> None:
        self.zones, cells = data.get("zones"), data.get("cells")
        if (data.get("truncated") or data.get("hasMore") or data.get("nextCursor")
                or data.get("complete") is False):
            raise ValueError("分区格返回不完整")
        if not isinstance(self.zones, list) or not isinstance(cells, list):
            raise ValueError("缺分区格或名称清单")
        count = data.get("count")
        if count is None:
            raise ValueError("缺原生分区格总数")
        if type(count) is not int or count != len(cells):
            raise ValueError("分区格声明总数与实收不一致")
        if data.get("cellSize", 8) != 8:
            raise ValueError("分区格尺寸不是 8 米")
        if any(name is not None and not isinstance(name, str) for name in self.zones):
            raise ValueError("分区格名称清单不合法")
        self.buckets: dict[tuple[int, int], list[list[Any]]] = defaultdict(list)
        for cell in cells:
            if not isinstance(cell, (list, tuple)) or len(cell) != 4:
                raise ValueError("分区格缺少原生坐标、区划或占用值")
            x, z, zone, occupied = cell
            if (not all(type(p) in (int, float) and math.isfinite(p) for p in (x, z))
                    or type(zone) is not int or not -1 <= zone < len(self.zones) or occupied not in (0, 1)):
                raise ValueError("分区格坐标、区划索引或占用值不合法")
            # 桥返回的格心会取整。不同分区块可能有相同格心，保留每条原记录。
            self.buckets[self._bucket(x), self._bucket(z)].append(cell)

    @classmethod
    def _bucket(cls, coordinate: float) -> int:
        return math.floor(coordinate / cls.BUCKET_M)

    def inside(self, rect: list[float], margin: float = 4) -> Iterable[list[Any]]:
        x0, z0, x1, z1 = rect
        left, bottom, right, top = x0 + margin, z0 + margin, x1 - margin, z1 - margin
        if left > right or bottom > top:
            return
        bx0, bz0, bx1, bz1 = map(self._bucket, (left, bottom, right, top))
        if (bx1 - bx0 + 1) * (bz1 - bz0 + 1) > len(self.buckets):
            groups = (group for (x, z), group in self.buckets.items() if bx0 <= x <= bx1 and bz0 <= z <= bz1)
        else:
            groups = (self.buckets.get((x, z), ()) for x in range(bx0, bx1 + 1) for z in range(bz0, bz1 + 1))
        for group in groups:
            for cell in group:
                if _inside(cell[0], cell[1], rect, margin):
                    yield cell


class _Site:
    """现场核对。每种 find 返回 built、deviated、missing；认不出返回 None。"""

    def __init__(self, bridge: _Bridge, order: dict[str, Any], *, verify_zones: bool = False) -> None:
        self.bridge, self.order = bridge, order
        self.verify_zones = verify_zones
        self.zone_grid: _ZoneReadback | None = None
        self.zone_sample: dict[str, Any] | None = None
        self.taken_over: list[dict[str, Any]] | None = None  # 更晚分期做过的删改和设置步骤，用到时才读
        self.buildings = [s for s in [*order["neighbours"], *order["steps"]] if s["expect"]["kind"] == "building"]
        self.steps = [s for s in order["steps"] if s["expect"]["kind"] == "net"]
        self.loose: dict[str, list[list[float]]] = {}  # 已建成的路段里，应当接上却没有接上的端点
        self.seen: dict[int, dict[str, Any]] = {}  # 回读时见过的道路，verify 用来找多出来的路和孤立的路
        self.nodes: dict[int, dict[str, Any]] = {}  # 回读时见过的路口
        self.blind: list[str] = []  # 周边路段超过桥单次返回上限、接合没法核对的步骤
        self.seaways: dict[str, list[dict[str, Any]]] = {}  # 已建成的航道段各端接上了没有，见 seaway_ends
        self.torn: list[list[city_plan.Point]] | None = None  # 更晚分期改建、拆掉的现状线形，用到时才读
        self.ping: dict[str, Any] | None = None  # /ping，用到时才读
        self.upgrade_readback: bool | None = None  # 能不能读回路段升级
        self.dezoned: list[list[float]] | None = None  # 更晚分期退过区的框，用到时才读
        self.cells: dict[str, Any] = {"zones": [], "cells": []}  # 最近一次读到的分区格
        self.settled_cells: tuple[int, dict[str, Any]] | None = None  # 刚读回划好一框的那份，没再发过请求就给下一框用一次
        self.sheet: tuple[dict[str, Any], _ZoneReadback] | None = None  # 整批划区用的一份读数和按位置分好桶的它
        self.judging: _ZoneReadback | None = None  # 正按这一份逐框判定
        self.spotted: dict[str, list[tuple[float, float]]] = {}  # 最近一次核对各设施时附近的同名建筑，整波发送前不必再读

    def find(self, step: dict[str, Any]) -> str | None:
        if later := self.covering(step):
            # 同一旋钮在更晚分期又设过：只按最后应生效的值核对。对象已删或改掉的，不再算这一步偏离。
            a, b = step["expect"], later["expect"]
            if a["kind"] == b["kind"] == "setting" and (a["setting"], a["key"].casefold()) == (b["setting"], b["key"].casefold()):
                return self._setting(later, b)
            return "built"
        return getattr(self, f"_{step['expect']['kind']}")(step, step["expect"])

    def covering(self, step: dict[str, Any]) -> dict[str, Any] | None:
        """最后一个接管了本步的更晚分期步骤；只认做成过或发出过的。"""
        if step["expect"]["kind"] not in ("transit_line", "district", "district_policy", "district_renamed", "district_shape",
                                          "line_setting", "setting"):
            return None
        if self.taken_over is None:
            self.taken_over = self.later_changes()
        return next((s for s in reversed(self.taken_over) if _covers(s, step)), None)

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
            return getattr(self, f"_{s['expect']['kind']}")(s, s["expect"]) == "built"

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
        if self.ping is None:
            self.ping = self.bridge.read("/ping")
        return name in (self.ping.get("capabilities") or [])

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
        if expect.get("net") == "track":
            wanted = {name.casefold() for name in names}
            return [r for r in roads if str(r.get("prefab")).casefold() in wanted and not r.get("partOfBuilding")]
        return [r for r in roads if r.get("flowPercent") is not None and not r.get("partOfBuilding")]

    def _roadwork_replace(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return city_plan.roadwork_state(expect, self.cover_roads(expect))[0]

    _roadwork_demolish = _roadwork_replace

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

    def upgraded(self, step: dict[str, Any], road: dict[str, Any], sign: int) -> bool:
        have = self.road_upgrades(road)
        if have is None:
            result = step["result"]
            if result.get("done"):  # 发出以后读回过旧档的回执作废
                frame, floor = self.clock_floor()
                if result.get("sent_frame", 0) > frame or floor and result.get("sent_revision", 0) < floor:
                    del result["done"]
            return f"{road['road']['index']}:{road['road']['version']}" in result.get("done", [])
        expect = step["expect"]
        if _ineffective(have, expect["upgrades"]):  # 标志写进去了也不算建成
            return False
        if "tram" in expect["upgrades"] and (have.get("lanes") or {}).get("hasTram") is False:  # 标志在、轨没长出来
            return False
        have = have.get("upgrades") or {}
        side = _side_on(expect["side"], sign)
        sides = ("left", "right") if side == "both" else (side,)
        return all(name in (have.get("general") or []) if name in city_plan.UPGRADE_GENERAL
                   else all(name in (have.get(s) or []) for s in sides) for name in expect["upgrades"])

    def upgrade_targets(self, step: dict[str, Any]) -> tuple[str, list[tuple[dict[str, Any], int]]]:
        """(状态, 还没升级的路段和它相对方案线的走向)。"""
        expect = step["expect"]
        line = city_plan._polyline(city_plan.points_path(expect["path"]))
        names = {name.casefold() for name in expect["prefabs"]}
        # 方案新路的端点可能被吸到节点上，两端按吸附距离认，中段仍按 3 m。
        ends = max(city_plan.BUILT_OFFSET_M, min(city_plan.SNAP_M, city_plan.polyline_length(line) / 4)) \
            if expect.get("loose") else city_plan.BUILT_OFFSET_M
        found = [(r, sign) for r in self.cover_roads(expect) if str(r.get("prefab")).casefold() in names
                 and (sign := city_plan.road_along(line, city_plan._road_points(r),
                                                   city_plan.level_with(expect.get("y"), r), ends))]
        if not found:
            return "missing", []
        if not city_plan.covers_line(line, [city_plan._road_points(r) for r, _ in found], ends):
            return "deviated", []
        todo = [(r, sign) for r, sign in found if not self.upgraded(step, r, sign)]
        return "built" if not todo else "partial" if len(todo) < len(found) else "missing", todo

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
            graph = self.graph(line, query=expect["prefab"])
            if not graph["complete"]:
                raise Halt("READBACK_INCOMPLETE", f"{step['op_id']} 周边路段超过桥单次返回上限，无法核对")
        names = {name.casefold() for name in (expect["prefab"], *expect.get("alt", []))}
        same = [r for r in graph["roads"] if str(r.get("prefab")).casefold() in names]
        quarter = dist(path[0], path[2]) / 4
        laid, planned = _road_lines(same), _path(step)
        # 回执的端点可能是路口中心，实路从路口边起、和方案一致（特拉普第 56 期，差 7.9 m）；沿方案线形建成的也算。
        # 端点一并改回方案的，后面认路段归属、核对接合都用它；回执原文仍在 response 里。
        if not laid.cover(path, snap, min(MID_TOLERANCE_M, quarter)) and laid.cover(planned, snap, min(MID_TOLERANCE_M, quarter)):
            path, line = planned, city_plan._polyline(planned)
            step["result"]["ends"] = [list(planned[0]), list(planned[2])]
        if laid.cover(path, snap, min(MID_TOLERANCE_M, quarter)):
            if step["work"] == "seaway":  # 高度由游戏按水面定，不比
                rows = self.seaways[step["op_id"]] = self.seaway_ends(step, path, line, same, graph)
                self.loose[step["op_id"]] = [row["at"] for row in rows if row["status"] == "open"]
                return "built"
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

    def seaway_ends(self, step: dict[str, Any], path: city_plan.Path3, line: list[city_plan.Point], same: list[dict[str, Any]],
                    graph: dict[str, Any]) -> list[dict[str, Any]]:
        """航道段该接的各端：joined 接上了，open 没接上，unverified 读不出来。to 是该接的对象，港口写它的编号。

        只看本段自己的端头节点：现有航道的节点本来就连着两段，离得近不等于接上了。节点上全是本方案的航道，也不算接上了
        现有航道或港口。接港口的还要读到那个节点归建筑所有；港口排在更晚分期的，没接上只记未核实，phase 写它的期号。
        """
        here, snap = _Lines([line]), step["params"].get("snap", city_plan.SNAP_M)
        own = {r[end] for r in same if here.runs_along(city_plan._road_points(r)) for end in ("startNode", "endNode")}
        built_in = {r[end] for r in graph["roads"] if r.get("partOfBuilding") for end in ("startNode", "endNode")}
        shared = [other for s in self.steps if s["work"] == "seaway" and s is not step for other in [_polyline_of(s)]
                  if any(city_plan._nearest(other, path[2 * int(i)])[0] <= snap for i in step.get("outer", {}))]
        # 桥按路段中点筛选，汇到同一端的航道中点可能在本段范围外，要一起读
        roads = self.graph([p for one in (line, *shared) for p in one], query="Seaway")["roads"] if shared else graph["roads"]
        lanes = _Lines([line, *shared])
        ours = Counter(r[end] for r in roads for end in ("startNode", "endNode") if lanes.runs_along(city_plan._road_points(r)))
        rows = []
        for i, to in sorted({**{str(i): "seaway" for i in step.get("joins", [])}, **step.get("outer", {})}.items()):
            end = path[2 * int(i)]
            nodes = [j for j in graph["junctions"] if (j.get("node") or {}).get("index") in own and dist(_xz(j["position"]), end) <= snap]
            known = [j for j in nodes if type(j.get("segmentsConnected")) is int]
            met = [j for j in known if (j["segmentsConnected"] >= 2 or j.get("outsideConnection"))
                   and (to == "seaway" or ours[j["node"]["index"]] < j["segmentsConnected"])]
            if met and to not in ("seaway", "existing"):
                status = "joined" if any(j.get("partOfBuilding") or j["node"]["index"] in built_in for j in met) else "unverified"
            elif met or not nodes and to in ("seaway", "existing") and self.carries_on(step, int(i), line, end, same, graph["junctions"]):
                status = "joined"
            else:
                status = "open" if known and len(known) == len(nodes) and i not in step.get("later", {}) else "unverified"
            rows.append({"at": list(end), "to": to, "status": status, **({"phase": step["later"][i]} if i in step.get("later", {}) else {}),
                         **({"node": known[0]["node"], "segments": known[0]["segmentsConnected"]} if known else {})})
        return rows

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

    def _building(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        others, near = step["result"].get("others"), self.spots(expect)
        self.spotted[step["op_id"]] = near
        mine = [spot for spot in near if (
            self._owns(step, spot) if others is None else all(dist(spot, tuple(o)) > 1.0 for o in others))]
        gap, spot = min(((dist(spot, tuple(expect["at"])), spot) for spot in mine), default=(math.inf, None))
        if gap <= _tolerance(expect):
            step["result"]["placed_at"] = list(spot)
            return "built"
        return "deviated" if gap < BUILDING_NEAR_M else "missing"

    def upgrade_host(self, expect: dict[str, Any]) -> dict[str, Any] | None:
        """加建件的主体：方案坐标附近最近的那座同名建筑。"""
        at = tuple(expect["host"]["at"])
        near = [(gap, i, b) for i, b in enumerate(self.buildings_at(at, expect["host"]["prefab"], BUILDING_NEAR_M))
                if (gap := dist(_xz(b["position"]), at)) <= BUILDING_NEAR_M]
        return min(near)[2] if near else None

    def host_upgrades(self, host: dict[str, Any]) -> dict[str, Any]:
        """主体已装和可装的加建件（RequestHandlers.BuildingActions.cs 的 GetBuildingUpgrades）。"""
        body = self.bridge.read("/buildings/upgrades", **host["entity"])
        if not isinstance(body.get("installed"), list) or not isinstance(body.get("available"), list):
            raise Halt("BRIDGE_READ_FAILED", {"path": "/buildings/upgrades", "body": body})
        return body

    def _building_upgrade(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        """位置固定的每座只能装一件，认名字就够；另外占地的按落点认。发出后才多出来、又不在落点上的算装偏。"""
        host = self.upgrade_host(expect)
        if host is None:
            return "missing"
        mine = _named_upgrades(self.host_upgrades(host)["installed"], expect["upgrade"])
        if "offset" not in expect:
            return "built" if mine else "missing"
        spots, spot = [_xz(u["position"]) for u in mine if u.get("position")], _upgrade_spot(host, expect)
        if any(dist(at, spot) <= plan_buildings.PLACED_MATCH_M for at in spots):
            return "built"
        before = step["result"].get("installed_before") or []
        fresh = [at for at in spots if "sent_frame" in step["result"] and all(dist(at, tuple(old)) > 1.0 for old in before)]
        return "deviated" if any(dist(at, spot) < BUILDING_NEAR_M for at in fresh) else "missing"

    def host_capacity(self, expect: dict[str, Any]) -> int | None:
        """主体面板上的容量，含已启用的加建件（UpgradeUtils 合并后的值，不是统计数，刚读档时也准）。读不到返回 None。"""
        host = self.upgrade_host(expect)
        if host is None:
            return None
        for names in ("education", "healthcare,safety,garbage,electricity,water"):
            try:
                status, body = self.bridge.call("GET", "/city/facts", {"sections": names, "lists": True, "limit": 5000})
            except bridge_guard.BridgeTransportError:
                return None
            if status != 200 or not isinstance(body, dict):
                return None
            for section, data in city_facts.sections({city_facts.BLOCK: {**body, "stalenessWarning": None}}).items():
                for _, row in _facility_readings(data, section):
                    if row["entity"] == host["entity"] and type(row.get("capacity")) in (int, float):
                        return row["capacity"]
        return None

    def note_capacity(self, step: dict[str, Any]) -> None:
        """记完成时读一次装好后的容量；装前的在发送前记下，现场本来就装着的没有装前值。"""
        try:
            after = self.host_capacity(step["expect"])
        except Halt:
            after = None
        step["result"]["capacity"] = {"before": (step["result"].get("capacity") or {}).get("before"), "after": after}

    def nets_near(self, at: list[float]) -> int:
        return self.graph([tuple(at)])["roadsMatched"]

    def _interchange(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        """立交没有建筑实体：回执给了路端就核对路端，否则比较发送前后的路段数。"""
        response = (step["result"].get("response") or {}).get("body")
        ends = response.get("newNetEnds") if isinstance(response, dict) else None
        if ends:
            graph = self.graph([tuple(expect["at"]), *map(_xz, ends)])
            self.note(graph)
            nodes = [_xz(j["position"]) for j in graph["junctions"]]
            there = [any(dist(_xz(end), n) <= MID_TOLERANCE_M for n in nodes) for end in ends]
            return "built" if all(there) else "deviated" if any(there) else "missing"  # 还剩一部分就不能当作没建过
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

    def _traffic_control(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        try:
            status, body = self.bridge.call("GET", traffic_execute.read_path(expect), {"node": expect["node"]})
        except bridge_guard.BridgeTransportError:
            return None
        if not isinstance(body, dict) or type(body.get("frame")) is not int:
            return None
        compiled = self.order.get("construction_snapshot") or {}
        stored = compiled.get("scene") or []
        native = (*stored[:-1], body["frame"]) if len(stored) == 5 and body["frame"] >= stored[-1] else None
        scene = traffic_execute.observed_scene(status, body, expect, native)
        if (scene is not None and compiled.get("traffic_scene") == scene.token and not _traffic_stale(step, scene.token)
                and traffic_execute.profile_matches(expect, scene.runtime_profile, scene.isolation_mode)
                and (traffic_execute.write_profile(expect) is None
                     or scene.runtime_profile == compiled.get("traffic_runtime_profile")
                     and scene.isolation_mode == compiled.get("traffic_isolation_mode"))):
            if (expect.get("live_city") is True and expect["control"] == "lanes"
                    and traffic_execute.lane_evidence_failures(body.get("data"), expect.get("lane_evidence"), expect["changes"])):
                return None  # 路口后来改过，同一个编号已是另一条车道，核不了
            dispatched = _traffic_dispatch_recorded(step)
            preview = (step["result"].get("traffic_preview") or {}).get("body") if dispatched else None
            return traffic_execute.control_state(body, expect, preview=preview)
        return None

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

    def zone_data(self) -> dict[str, Any]:
        """整批划区用的全城分区格，没再发过请求就一直用同一份。"""
        kept = self.settled_cells
        self.cells = kept[1] if kept and kept[0] == self.bridge.posts else self.bridge.read("/city/zoning/cells")
        self.settled_cells = self.bridge.posts, self.cells
        return self.cells

    def zone_sheet(self) -> _ZoneReadback:
        """上面那份按位置分桶。读得不完整时抛 ValueError。"""
        data = self.zone_data()
        if self.sheet is None or self.sheet[0] is not data:
            self.sheet = data, _ZoneReadback(data)
        return self.sheet[1]

    def zones_found(self, steps: list[dict[str, Any]]) -> list[str | None]:
        """这些划区步骤各自划好没有：判法和逐框相同，只是共用一份分区格。"""
        self.judging = self.zone_sheet()
        try:
            return [self.find(step) for step in steps]
        finally:
            self.judging = None

    def _zone_cells_in(self, rect: list[float], *, remember: bool = False) -> tuple[list[Any], Iterable[list[Any]]] | None:
        if self.judging is not None:
            return self.judging.zones, self.judging.inside(rect)
        if not self.verify_zones:
            kept, self.settled_cells = self.settled_cells, None
            data = kept[1] if kept and kept[0] == self.bridge.posts else self.bridge.read("/city/zoning/cells")
            if remember:
                self.cells = data
            return data["zones"], (c for c in data["cells"] if _inside(c[0], c[1], rect, 4))

        if self.zone_sample is None:
            started = datetime.now().astimezone().isoformat()
            data = self.bridge.read("/city/zoning/cells")
            received = datetime.now().astimezone().isoformat()
            cells, native_count = data.get("cells"), data.get("count")
            self.zone_sample = {"path": "/city/zoning/cells", "scope": "first_read_of_verify",
                                "native_frame": None, "valid_after_write": False, "started_at": started,
                                "received_at": received, "count": len(cells) if isinstance(cells, list) else None,
                                "native_count": native_count if type(native_count) is int else None, "steps": {}}
            try:
                self.zone_grid = _ZoneReadback(data)
            except ValueError as exc:
                self.zone_sample.update(status="unverifiable", reason=str(exc))
            else:
                self.zone_sample["status"] = "observed"
        if self.zone_grid is None:
            return None
        return self.zone_grid.zones, self.zone_grid.inside(rect)

    def _zone(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        """只看整格落在矩形内的格子。已长出建筑的格子不会被重新划区，不算偏差。"""
        readback = self._zone_cells_in(expect["rect"], remember=True)
        if readback is None:
            return None
        names, cells = readback
        wanted = expect["zone"].casefold()  # 桥按不分大小写找区划，回来的是游戏里的写法
        inside = [(x, z, (names[zone] or "").casefold() if zone >= 0 else None, occupied)
                  for x, z, zone, occupied in cells]
        if self.dezoned is None:
            self.dezoned = [s["expect"]["rect"] for s in self.later_changes(("dezone",))]
        kept = [cell for cell in inside if not any(_inside(cell[0], cell[1], rect) for rect in self.dezoned)]
        right = [name == wanted for _, _, name, occupied in kept if name == wanted or not occupied]
        if self.zone_sample is not None:
            later_dezoned = len(inside) - len(kept)
            # 原放地验收按格心免核，退区自身按整格判定。把两种口径的差额单列。
            fully_inside_later_dezone = sum(any(_inside(x, z, rect, 4) for rect in self.dezoned)
                                           for x, z, _, _ in inside) if later_dezoned else 0
            self.zone_sample["steps"][step["op_id"]] = {
                "cells": len(inside), "target": sum(name == wanted for _, _, name, _ in inside),
                "later_dezoned": later_dezoned,
                "later_dezone_center_only": later_dezoned - fully_inside_later_dezone,
                "occupied_other": len(kept) - len(right), "mismatched_unoccupied": right.count(False),
            }
        if inside and not kept:
            return "built"  # 更晚分期整个退掉了，不再核对
        if right and all(right):
            self.settled_cells = None if self.verify_zones else (self.bridge.posts, self.cells)
            return "built"
        return "deviated" if any(right) else "missing"

    def ground(self, expect: dict[str, Any]) -> tuple[list[float], int]:
        """（框内各格离目标标高还差多少，正的要填；水深超过 5 cm 的格数）。桥只收边长至少 64 m 的正方形窗口。"""
        x0, z0, x1, z1 = expect["rect"]
        side = max(64.0, x1 - x0, z1 - z0)
        left, low = (max(-MAP_HALF_M, min(v, MAP_HALF_M - side)) for v in (x0, z0))
        data = self.bridge.read("/city/terrain", x0=left, z0=low, x1=left + side, z1=low + side,
                                resolution=min(256, math.ceil(side / TERRAIN_CELL_M)))
        res, cell = data["resolution"], data["cellSize"]
        if len(data["heights"]) != res * res or len(data["waterDepths"]) != res * res:
            raise Halt("READBACK_INCOMPLETE", f"地形读数不完整：{res}×{res} 格只有 {len(data['heights'])} 个高程")
        cells = [(city_plan.terrain_height(expect["rect"], expect["corners"], p) - height, depth)
                 for n, (height, depth) in enumerate(zip(data["heights"], data["waterDepths"]))
                 if _inside(*(p := (left + (n % res + 0.5) * cell, low + (n // res + 0.5) * cell)), expect["rect"])]
        return [gap for gap, _ in cells], sum(depth > city_plan.WATER_DEPTH_M for _, depth in cells)

    def _terrain(self, step: dict[str, Any], expect: dict[str, Any]) -> str:
        """框内每格都在容差内才算整平。

        整平过以后路和楼建上去，它们底下的高程会变，高差多大都不算没整平：只有读回了整平前的旧档才算。
        """
        gaps, wet = self.ground(expect)
        sizes, limit = sorted(map(abs, gaps)), expect["tolerance_m"]
        step["result"]["ground"] = {"cells": len(sizes), "off": sum(size > limit for size in sizes), "worst_m": round(sizes[-1], 2), "wet_cells": wet}
        if sizes[-1] <= limit:
            return "built"
        if step["result"].get("levelled"):
            rewound = (step["result"]["sent_frame"] > self.bridge.read("/state")["simulation"]["frameIndex"]
                       or _earthwork(expect, gaps) in step["result"].get("ground_before", []))  # 停着存的基准档帧号不变，认地面
            return "missing" if rewound else "built"
        return "partial" if "sent_frame" in step["result"] else "missing"

    def _dezone_demolish(self, _: dict[str, Any], expect: dict[str, Any]) -> str:
        return "missing" if self.buildings_at(expect["at"], expect["prefab"], DEMOLISH_MATCH_M) else "built"

    def _dezone(self, step: dict[str, Any], expect: dict[str, Any]) -> str | None:
        """整格落在框内的格子都没区划才算退完。本期及以后在框里新划的区不算没退掉。"""
        plan = city_plan.load_plan(self.order["plan"])
        since = next((d["phase"] for d in plan.get("dezones", []) if d["id"] == step["source"]), math.inf)
        again = [(city_plan._rect(z["rect"]), z["zone"].casefold()) for z in plan.get("zones", []) if z["phase"] >= since]
        readback = self._zone_cells_in(expect["rect"])
        if readback is None:
            return None
        names, cells = readback
        left = [zone >= 0 and not any(_inside(x, z, rect) and str(names[zone]).casefold() == name for rect, name in again)
                for x, z, zone, _ in cells]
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
                 settle: bool = True, single_facility: bool = False,
                 after_confirmed: Callable[[dict[str, Any]], None] | None = None,
                 on_authorized_stop: Callable[[dict[str, Any]], None] | None = None, known_jam: Any = None) -> None:
        self.path, self.order, self.bridge, self.settling = path, order, bridge, settle
        self.known_jam = known_jam
        self.keep_going, self.wanted, self.sim_params = keep_going, wanted, sim_params
        self.single_facility = single_facility
        self.hold, self.held_sent = hold, 0  # 短暂停；held_sent 是这次停下时已发出的请求数
        given_codes = gap_approval.get("codes") if isinstance(gap_approval, dict) else None
        self.red = bool(given_codes or isinstance(gap_approval, dict) and gap_approval.get("steps"))
        self.after_confirmed, self.sent_in_run = after_confirmed, set()
        self.on_authorized_stop = hold.record_authorized_stop if hold else on_authorized_stop
        self.summary, self.frame, self.plan, self.held = ready.summary, ready.frame, ready.plan, ready.held
        self.native_scene, self.traffic_scene = ready.scene, ready.traffic_scene
        self.traffic_runtime_profile, self.traffic_isolation_mode = ready.traffic_runtime_profile, ready.traffic_isolation_mode
        saved_scene = order.get("construction_snapshot") or {}
        self.snapshot_faults = (saved_scene.get("faults") if ready.scene is not None
                                and saved_scene.get("scene") == list(ready.scene) else None)
        same_load = ready.scene is not None and (saved_scene.get("scene") or [])[:-1] == list(ready.scene[:-1])
        self.frontage = saved_scene.get("frontage", {}) if same_load else {}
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
        self.approval = jam_tolerance._approval_of(order) or {}
        self.chosen = {s["op_id"] for s in order["steps"] if wanted is None or wanted(s)}
        self.traffic: tuple[int, dict[str, Any]] | None = None  # 划区前读过的帧和读数，同一帧不重读
        self.unsupported: set[str] = set()  # 桥做不了、本次记下绕过的步骤
        self.no_zone_batch = no_batch  # 点名不成批，或桥没有整批划区、分区格读不全
        self.zone_solo: set[str] = set()  # 整批没办成、本次改逐框的划区
        self.named = wanted is not None and not keep_going  # 点名施工：合成一组办时，停手位置与逐步运行相同
        self.no_wave = no_batch  # 点名不成批，或桥没有整波能力、这次用不了
        self.wave_solo: set[str] = set()  # 整波里过不了、本次改单件的步骤
        self.boot: dict[str, Any] = {}  # 桥受理整批作业时给的 bootId、loadGeneration
        self.together: list[dict[str, Any]] | None = None  # 整波记账：中间不落盘，做成的先攒着，收尾一起回报
        self.roads: list[dict[str, Any]] = []  # 当前步骤要动的路段，路口是接着它的各段
        self.more = False  # 当前步骤还有路段要留到下一次发
        self.junction_dry = False  # 当前路口步骤能不能带 dryRun
        self.lanes: dict[str, tuple[Any, Any] | None] = {}  # 预制件 → (顺向, 逆向) 车道数
        self.targets: set[tuple[Any, Any]] = set()  # 当前步骤本来就要改掉的实体
        self.unchanged = False  # 升级预演说现场已经是这样
        self.cleared: set[tuple[str, ...]] = set()  # 已替它们拆过挡路自长建筑的步骤组合，不拆第二轮
        self.kept: dict[tuple[str, ...], str] = {}  # 挡路的有楼却一栋没拆时，是哪一条、哪一栋
        self.interventions: list[str] = []  # 本次做成、须登记冷却期的干预，record_metrics.py --intervention 的参数

    def save(self) -> None:
        if self.together is None:
            _save(self.path, self.order)

    def spent(self) -> bool:
        return self.sent >= self.max_ops or time.monotonic() >= self.deadline

    def recheck(self) -> None:
        """重编带过来的立交和推进模拟先按现场重新认定：读回旧档后已经不在的，清掉记录重做。"""
        for step in self.order["steps"]:
            if not step.get("recheck") or step["op_id"] not in self.chosen:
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
        """用本工程执行帧识别读回旧档，相关道路仍由现场预演和回读校验。"""
        for step in self.order["steps"]:
            if step["op_id"] in self.chosen and step["expect"]["kind"] == "sim" and step["state"] in ("ok", "sent"):
                floor = "start_frame" if step["state"] == "sent" else "target_frame"
                if self.frame < step["result"][floor] - SIM_SLACK_FRAMES * (step["state"] == "ok"):
                    return step["op_id"]
        return None


    def check_hubs(self) -> None:
        """立交真实路端要建成后才知道。方案的连接线够不着时停下，不去修一条悬空的路。"""
        for step in self.order["steps"]:
            if not self.chosen.intersection(a[0] for a in step.get("approaches", [])):
                continue
            body = (step["result"].get("response") or {}).get("body")
            ends = body.get("newNetEnds") if step["state"] == "ok" and isinstance(body, dict) else None
            far = [a for a in step.get("approaches", []) if ends and min(dist((a[1], a[2]), _xz(e)) for e in ends) >= city_plan.SNAP_M]
            if far:
                raise Halt("INTERCHANGE_GAP", {"interchange": step["op_id"], "too_far": far, "real_ends": ends, "message": (
                    f"连接线端点离立交真实路端都不小于 {city_plan.SNAP_M:.0f} m，接不上。把端点改到 real_ends 上，重新报批后续办")})

    def go(self) -> None:
        self.recheck()
        self.settle_clearing()
        lost = self.rolled_back()
        if lost:
            raise Halt("SAVE_ROLLED_BACK", f"上次完成的 {lost} 现场已不存在，可能读回了旧档；"
                                           "请先用 verify 核对，再 revision 加一、重新采集并 compile")
        if self.settling:
            settle_growth(self.bridge, self.order)
            self.save()
        if self.hold and not self.red:
            self.traffic_reading()
        self.keep_for_mayor()
        for step in self.order["steps"]:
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
                    if (halt.code in (MAYOR_HOLD, TRAFFIC_STALE, TRAFFIC_WRONG_BRIDGE) or halt.code in UNSUPPORTED_CODES and not self.keep_going
                            or (self.keep_going or self.wanted is None) and traffic_not_written(step, halt.code)):  # 扣着的、桥做不了的不算失败
                        self.note_blocked([step], halt)
                        self.unsupported.add(step["op_id"])
                    elif not (self.keep_going and self.set_aside(step, halt)):
                        raise
                else:
                    if self.named and step["state"] == "ok" and (self.order.get("restore") or "lines_before" in self.order):
                        _require_restored(self.site, self.order)  # 合成一组以后，仍是拆改没还清就不往下做
            if self.named and step["op_id"] in self.unsupported and step["result"]["blocked"]["code"] in UNSUPPORTED_CODES:
                break
        self.at = None
        self.check_clock()
        _require_restored(self.site, self.order)

    def keep_for_mayor(self) -> None:
        """开工前一次记下全部扣着的步骤，成批修路时也不会带上。市长原话补进记录后，下次运行照常发。"""
        for step in self.order["steps"]:
            if step["op_id"] not in self.chosen:
                continue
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
        return (step["op_id"] in self.unsupported or self.wanted is not None and not self.wanted(step)
                or self.keep_going and "blocked" in step["result"])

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
        elif step["state"] in ("sent", "unknown") and "job" in step["result"]:
            self.settle_job(step)
        elif kind == traffic_execute.KIND:
            self.change_traffic(step)
        elif kind == "terrain":
            self.level(step)
        elif kind == "zone" and ((boxes := self.zones_from(step)) or self.passed(step)):  # 后者：空框这就记了跳过
            if boxes:
                self.build_zones(boxes)
        elif len(batch := self.batch_from(step)) > 1:
            self.build_batch(batch)
        elif len(wave := self.wave_from(step)) > 1:
            self.build_wave(wave)
        elif kind in CHANGE_KINDS:
            self.change(step)
        elif step["state"] != "ok":
            self.build(step)

    def set_aside(self, step: dict[str, Any], halt: Halt) -> bool:
        """把没建成、现场也没变的步骤记下跳过；说不清或不许跳过时返回 False，照常停工。"""
        if halt.code == "STOP_LINE":
            reason = halt.reason
            if (isinstance(reason, dict) and reason.get("op") == step["op_id"] and reason.get("related")
                    and not _was_sent(step) and not step["result"].get("cleared_growables")
                    and not any(step["op_id"] in batch for batch in self.cleared)):
                self.note_blocked([step], halt)
                return True
            return False
        named = halt.reason.get("by_step") if isinstance(halt.reason, dict) else None
        targets = [s for s in self.order["steps"] if s["op_id"] in (named or [step["op_id"]])]
        if step["state"] != "ok" and step not in targets and "blocked" not in step["result"]:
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
            if target["expect"].get("live_city") is True and (note := traffic_note(halt.code, halt.reason)):
                target["result"]["blocked"]["reason"] = note  # 给施工席照办的整句话，不截断
            if halt.code == "STOP_LINE" and isinstance(halt.reason, dict) and "related" in halt.reason:
                target["result"]["blocked"]["related"] = halt.reason["related"]
        self.save()

    def check_clock(self) -> None:
        """执行器自己没推进过，帧号和暂停状态就不该变；变了说明有别的操作让模拟走过，停下查清。"""
        sim = _game_state(self.bridge, self.order)["simulation"]
        if sim["paused"] is not True or sim["frameIndex"] != self.clock:
            raise Halt("SIM_ADVANCED", {"expected_frame": self.clock, "frame": sim["frameIndex"], "paused": sim["paused"],
                                        "message": "两步之间模拟自己走过或没有暂停。先暂停并查明是谁推进的，再次运行会按当前现场继续"})

    def traffic_reading(self) -> dict[str, Any]:
        if self.traffic is None or self.traffic[0] != self.clock:
            self.traffic = self.clock, _city_readings(self.bridge)
        return self.traffic[1]

    def check_related_faults(self, step: dict[str, Any], *, road_ids: Iterable[Any] = ()) -> None:
        reading = self.traffic[1] if self.traffic is not None and self.traffic[0] == self.clock else None
        if reading is None and self.clock == self.frame:
            reading = self.snapshot_faults
        relevant_roads = [*road_ids, *self.frontage.get(step["op_id"], [])]
        archived = self.snapshot_faults if self.clock == self.frame and reading is not self.snapshot_faults else None
        for known in (reading, archived):
            if known is not None and (found := operation_faults.related(known, step, road_ids=relevant_roads)):
                raise Halt("STOP_LINE", {"op": step["op_id"], "related": found, "last": known})

    def check_zoning(self, step: dict[str, Any]) -> None:
        """沿用原放地读数。只在连续放量中执行已批准的车流条件。"""
        seen = self.traffic_reading()
        step["result"]["traffic_observation"] = {key: seen.get(key) for key in
            ("game_time", "bottlenecks", "deadlocks", "stopped_vehicles", "driving_vehicles",
             "population_with_move_in", "no_water", "no_power", "sewage_backup")}
        self.check_related_faults(step)
        rules = self.approval.get("zoning_release") or {}
        if not isinstance(rules, dict):
            raise Halt("ZONING_RELEASE_INVALID", "zoning_release 须是一组键值")
        failures = []
        population, driving, count = seen.get("population_with_move_in"), seen.get("driving_vehicles"), seen.get("bottlenecks")
        tolerance = jam_tolerance.of_doc(self.approval, self.order)
        if tolerance and "bottlenecks_per_1000" in tolerance and (type(population) is not int or population < 0):
            failures.append("含迁入人口缺读，无法计算已批准的每千人堵点上限")
        limits = [limit for limit in (rules.get("bottlenecks_max"),
                  jam_tolerance.cap(tolerance, population) if tolerance else None) if limit is not None]
        if limits and any(type(limit) is not int or limit < 0 for limit in limits):
            raise Halt("ZONING_RELEASE_INVALID", "批准的堵点上限无效")
        if limits and tolerance:
            effective = {key: value for key, value in tolerance.items() if key != "bottlenecks_per_1000"}
            effective["bottlenecks_max"] = max(limits)
            jam = self.summary.get(jam_tolerance.FIELD) or {}
            before = {"bottlenecks": jam.get("previous_bottlenecks")} if (
                isinstance(jam.get("tolerance"), dict)
                and jam_tolerance.terms(jam["tolerance"]) == jam_tolerance.terms(tolerance)) else None
            failures.extend(jam_tolerance._bottleneck_reasons(effective, count, population, before))
        elif limits and (type(count) is not int or count > max(limits)):
            failures.append(f"实际堵点 {count}，批准上限 {max(limits)}")
        if self.keep_going and "driving_per_1000" in rules:
            limit = rules["driving_per_1000"]
            if not sc._finite_num(limit) or limit <= 0:
                raise Halt("ZONING_RELEASE_INVALID", "批准的每千人行驶上限无效")
            if type(population) is not int or population <= 0 or type(driving) is not int or driving < 0:
                failures.append("缺实际行驶数量或含迁入人口，无法核对批准的行驶上限")
            elif 1000 * driving > limit * population:
                failures.append(f"每千人实际行驶 {1000 * driving / population:.2f}，批准上限 {limit}")
        if failures:
            raise Halt("ZONING_BUSY", {"reasons": failures, "last": seen})

    def check_lines(self) -> None:
        """短暂停时城市在两次停下之间自己走过：每次停下后、动手之前按本期停手线读一次。"""
        lines = _stop_lines(self.plan, self.order["phase"], _written_lines(self.order), jam_tolerance.of_order(self.order))
        # 帧号现读：推进到一半时 self.clock 还是开工那一帧，用它会把瓶颈的连续读数当成读过旧档清掉。
        reading = {**_city_readings(self.bridge), "frame": _game_state(self.bridge, self.order)["simulation"]["frameIndex"]}
        own = self.order.get("growth_own")
        if self.order.get("growth_base") or (own or {}).get("people"):  # 起点拿掉了还没重定的，本期已带来的照样算
            base = _growth_base(self.order, "growth_base", reading, own=own)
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
        if self.red or self.sent == self.held_sent or now - self.hold.since < HOLD_S or now + BREATH_S >= self.deadline:
            return
        self.check_clock()  # 放开前先确认这次停下期间没有别人推进过
        if _why_hold(self.bridge, self.order, self.plan, self.skip) is not None:
            return
        self.hold.release()
        time.sleep(BREATH_S)
        frame = self.hold.pause()["frameIndex"]
        if frame < self.clock:
            raise Halt("SAVE_ROLLED_BACK", "换气后游戏帧号比停下时还小，说明读回了旧档")
        self.clock, self.held_sent = frame, self.sent
        self.traffic_reading()

    def done(self, step: dict[str, Any]) -> None:
        loose = self.site.loose.get(step["op_id"])
        if step["op_id"] in self.site.seaways:
            step["result"]["seaway_ends"] = self.site.seaways[step["op_id"]]
        if loose:
            step["state"] = "failed"
            self.save()
            raise Halt("NOT_JOINED", {"ends": loose, "response": step["result"].get("response"), "message": (
                "航道已建成，但这些端点没有接上现有航道、相邻的航道段或港口的水上接口；人工接通后再续办" if step["work"] == "seaway" else
                "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办")})
        kind = step["expect"]["kind"]
        if _one_sided(step):
            self.check_lanes(step)
        if kind == "building_upgrade":
            self.site.note_capacity(step)
        elif kind == "terrain":
            step["result"]["levelled"] = True
        step["state"] = "ok"
        step["result"].pop("blocked", None)
        self.save()
        if self.after_confirmed and step["op_id"] in self.sent_in_run:
            if self.together is None:
                self.after_confirmed(step)
            else:
                self.together.append(step)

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

    def allow(self, step: dict[str, Any]) -> None:
        self.ask_mayor(step)
        self.check_related_faults(step)
        blocked = None
        if not self.single_facility:
            blocked = _scope_block(self.summary, step, self.gap_approval)
        if not blocked and self.red:
            blocked = _red_light_approval_block(self.order, self.summary, step, self.gap_approval)
        if not blocked and (missing := self.order.get("unverified_road_dependencies", {}).get(step["op_id"])):
            blocked = "DEPENDENCY_PENDING", {"op": step["op_id"], "roads": missing}
        if not blocked and step["tia"]:
            blocks = city_plan.high_density_blocks(self.plan, self.order["phase"])
            phase = next(p for p in self.plan["phases"] if p["no"] == self.order["phase"])
            blocked = _tia_block(self.order, self.receipt, step["tia"], self.summary.get("population"), blocks,
                                 phase.get("population_add_max"), city_plan.tia_zones(self.plan, self.order["phase"]))
        jam = None
        if not blocked and self.known_jam is not None and step["source"] in self.tia_waiting:
            jam = _known_jam(self.known_jam, self.order, step)
        elif not blocked and (why := self.tia_waiting.get(step["source"])):
            types = self.receipt.get("proposal_types") or [] if isinstance(self.receipt, dict) else []
            facility = next(f for f in self.plan["facilities"] if f["id"] == step["source"])
            cells = city_plan._site(self.plan, facility, consultation.tia_roads(self.plan)).cells
            blocked = _tia_block(self.order, self.receipt, "landmark" if "landmark" in types else "hub", None, 0, None,
                                 [{"id": step["source"], "rect": city_plan._bbox(cells)}])
            if blocked:
                blocked = blocked[0], f"{step['source']} {why}。没有有效的“不适用”认定，就要附 TIA 回执。{blocked[1]}"
        if not blocked and (step["expect"]["kind"] == "zone"
                            and "residential" in step["expect"].get("zone", "").casefold()
                            and (self.order.get("growth_base") or self.order.get("growth_own"))):
            seen = self.traffic_reading()
            lines = _stop_lines(self.plan, self.order["phase"], _written_lines(self.order))
            base = _growth_base(self.order, "growth_base", seen, own=self.order.get("growth_own"))
            if findings := _population_breaches(seen, base, lines):
                blocked = "STOP_LINE", {"op": step["op_id"], "reasons": findings, "last": seen}
        if blocked:
            raise Halt(*blocked)
        step["result"].pop("tia", None)  # 这次凭别的依据放行，就不留上次的点名记录
        if jam:
            step["result"]["tia"] = jam

    @functools.cached_property
    def tia_waiting(self) -> dict[str, str]:
        """本期没有有效“不适用”认定的车站、大学这类设施 → 原因。"""
        path = self.order["plan"]
        return consultation.tia_rulings(self.plan, path, consultation.tia_due(self.plan, path, [self.order["phase"]]))[1]

    def checkpoint(self, step: dict[str, Any]) -> None:
        _require_restored(self.site, self.order)  # 停在检查点后就要让模拟走
        fresh = not any(s["result"].get("sent_revision") == self.order["revision"] for s in self.order["steps"])
        if not fresh:
            raise Halt("CHECKPOINT", "道路与水电污这一段已完成。按原检查点流程使用新的现场工单身份续办"
                       + (f"。本期有适用 TIA 的分区。{TIA_SAMPLING}" if any(s["tia"] for s in self.order["steps"]) else ""))
        self.done(step)

    def waiting_on(self, step: dict[str, Any]) -> str | None:
        """改线要先删掉旧线，线路设置要先建好线，改建、拆路要等排在前面的配套新路，航道接港口的那一段要等港口。返回还没做成的那一步。"""
        expect = step["expect"]
        if step.get("outer"):  # 水上接口随港口建成才有，先修这一段以后就接不上了
            ports = set(step["outer"].values())
            return next((other["op_id"] for other in self.order["steps"] if other["source"] in ports and other["state"] != "ok"), None)
        if expect["kind"] in city_plan.ROADWORK_KINDS:  # 为新路让位而排在新路前面的拆除不等
            paired = {ref for item in self.plan.get("roadworks") or [] if item["id"] == step["source"]
                      for ref in item.get("with") or []}
            ahead = self.order["steps"][:self.order["steps"].index(step)]
            return next((other["op_id"] for other in ahead if other["source"] in paired and other["state"] != "ok"), None)
        if expect["kind"] == "building_upgrade":  # 主体是本期才放的设施
            return next((other["op_id"] for other in self.order["steps"] if other["state"] != "ok" and other["expect"]["kind"] == "building"
                         and plan_buildings.same_place(other["expect"], expect["host"])), None)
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
        removal = expect["kind"] in ("line_removed", "district_removed")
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
            self.preview(step, {})  # 这些接口没有预演，沿用免预演授权
            if removal:
                step["result"]["removed"] = before  # 删了就读不到了，随“已发出”一起落盘；没发出的不记
            if self.send_change(step, requests):
                return self.note_intervention(step)

    def send_change(self, step: dict[str, Any], requests: list[tuple[str, dict[str, Any]]]) -> bool:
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
        self.sent_in_run.add(step["op_id"])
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

    def traffic_state(self, expect: dict[str, Any]) -> tuple[traffic_execute.Scene, dict[str, Any], tuple[Any, ...]]:
        status, body = self.bridge.call("GET", traffic_execute.read_path(expect), {"node": expect["node"]})
        native = (*self.native_scene[:-1], self.clock) if self.native_scene is not None else None
        scene = traffic_execute.observed_scene(status, body, expect, native)
        compiled = self.order.get("construction_snapshot") or {}
        source = expect.get("configuration_source")
        if (scene is None or list(native[:-1]) != (compiled.get("scene") or [])[:-1]
                or compiled.get("traffic_scene") != scene.token or scene.token != self.traffic_scene
                or source is not None and not traffic_execute.same_source(source, native, scene.token)
                or not traffic_execute.profile_matches(expect, scene.runtime_profile, scene.isolation_mode)
                or traffic_execute.write_profile(expect) is not None and not (
                    scene.runtime_profile == self.traffic_runtime_profile == compiled.get("traffic_runtime_profile")
                    and scene.isolation_mode == self.traffic_isolation_mode == compiled.get("traffic_isolation_mode"))):
            raise Halt("PREVIEW_UNAVAILABLE", {"status": status, "body": body, "reason": "TRAFFIC_READBACK_SCENE_UNVERIFIED"})
        return scene, body, native

    def settle_traffic(self, step: dict[str, Any], *, received: bool) -> None:
        """桥只报写了什么、读到什么。通不通过在这里判，不通过就当场撤销，读回原样后可以重新预览。"""
        result, expect = step["result"], step["expect"]
        if not traffic_execute.undoable(expect):
            return self.settle_member_offset(step, received=received)
        if not _traffic_dispatch_recorded(step):
            self.traffic_unknown(step, "没有完整的发送记录")
        body = (result.get("response") or {}).get("body")
        body = body if isinstance(body, dict) and (body.get("kind"), body.get("node")) == (expect["control"], expect["node"]) else {}
        status, data = body.get("status"), body.get("data")
        if status in traffic_execute.NOT_WRITTEN and body.get("applied") in (False, None):
            reply = _traffic_brief(result["response"])
            self.close_traffic_attempt(step, "refused")
            raise Halt("REQUEST_REFUSED", {"op": step["op_id"], **reply})
        if status == "APPLY_UNVERIFIED" or _traffic_brief(result.get("traffic_undo"))["status"] == "UNDO_UNVERIFIED":
            self.traffic_unknown(step, self.locked_note("桥自己也没能撤回", expect))
        if status == "APPLY_UNDONE":
            if not self.traffic_restored(step):
                self.traffic_unknown(step, "桥说已撤销，读回却和写入前不同")
            reply = _traffic_brief(result["response"])
            self.close_traffic_attempt(step, "undone")
            raise Halt("TRAFFIC_NOT_EFFECTIVE", {"op": step["op_id"], "restored": True, "bridge": reply})
        if status in ("APPLIED_OBSERVED", "NO_CHANGE"):
            try:
                scene, reading, _ = self.traffic_state(expect)
                if status == "NO_CHANGE":
                    built = traffic_execute.control_state(reading, expect) == "built"
                    judged = {"passed": built, "failures": [] if built else ["桥说已是目标值，读回不是"]}
                else:
                    judged = traffic_execute.verdict(data, reading.get("data"), (result.get("traffic_preview") or {}).get("body"), expect)
            except (Halt, bridge_guard.BridgeGuardError) as exc:
                judged = {"passed": False, "failures": [f"写入后读不到：{exc.code}"]}
            result["traffic_verdict"] = {**judged, "at": now_iso()}
            if judged["passed"]:
                result["traffic_readback"] = {"found": "built", "scene": scene.token, "frame": scene.frame,
                                              **({"applied_in_this_run": False} if status == "NO_CHANGE" else {})}
                self.done(step)
                return
        self.undo_failed_traffic(step)

    @staticmethod
    def locked_note(why: str, expect: dict[str, Any]) -> str:
        """测试档的办法接在原因后面；主城的由 traffic_unknown 统一给。"""
        return why if expect.get("live_city") is True else f"{why}，写入口已锁。从菜单载入交通测试原档重做，不要载入滚动槽"

    def traffic_unknown(self, step: dict[str, Any], why: str, *, undone: bool = False) -> None:
        result = step["result"]
        if step["expect"].get("live_city") is True:
            again = "" if undone else f"先点名撤销一次（plan_executor.py traffic-undo --wo {self.path} --lock-token T --op {step['op_id']}）。仍说不清，"
            why = f"{why}。{again}{TRAFFIC_UNLOCK}"
        step["state"] = "unknown"
        self.save()
        raise Halt("STEP_UNKNOWN", {"op": step["op_id"], "message": why, "response": _traffic_brief(result.get("response")),
                                    "verdict": result.get("traffic_verdict"), "undo": _traffic_brief(result.get("traffic_undo"))})

    def traffic_restored(self, step: dict[str, Any]) -> bool:
        """另读一次，和写入前比。没有写入前读数时比预览记下的保存值。"""
        result, body = step["result"], (step["result"].get("response") or {}).get("body")
        try:
            _, reading, _ = self.traffic_state(step["expect"])
        except (Halt, bridge_guard.BridgeGuardError):
            return False
        return traffic_execute.restored(reading.get("data"), body.get("data") if isinstance(body, dict) else None,
                                        (result.get("traffic_preview") or {}).get("body"), step["expect"])

    def send_traffic_undo(self, step: dict[str, Any]) -> tuple[str | None, bool]:
        """发一次撤销再读回。桥的回执丢了也以读回为准。"""
        result, expect = step["result"], step["expect"]
        payload = {"node": expect["node"], "scene": result["traffic_scene"]["scene"],
                   "undoId": ((result.get("traffic_preview") or {}).get("body") or {}).get("previewToken")}
        try:
            status, body = self.bridge.call("POST", traffic_execute.undo_path(expect), {}, body=payload, traffic_step=step["op_id"])
            result["traffic_undo"] = {"status": status, "body": body}
        except bridge_guard.BridgeTransportError as exc:
            result["traffic_undo"] = {"error": exc.code, "detail": str(exc)}
        self.save()
        if expect.get("live_city") is True and traffic_execute.write_in_progress(result["traffic_undo"].get("body")):
            self.traffic_unknown(step, "桥正在写另一次交通设置，没有处理这次撤销，现在读回的不算数，等几秒再办")
        said = _traffic_brief(result["traffic_undo"])["status"]
        return said, said != "UNDO_UNVERIFIED" and self.traffic_restored(step)

    def undo_failed_traffic(self, step: dict[str, Any]) -> None:
        step["state"] = "unknown"  # 撤销途中断了，下次先接着核对，不会重发写入
        self.save()
        said, restored = self.send_traffic_undo(step)
        if not restored:
            self.traffic_unknown(step, "写入没有通过，也没能确认撤回" if said != "UNDO_UNVERIFIED"
                                 else self.locked_note("撤销后读不回原保存值", step["expect"]))
        result = step["result"]
        reason = {"op": step["op_id"], "restored": True, "failures": (result.get("traffic_verdict") or {}).get("failures"),
                  "bridge": _traffic_brief(result.get("response")), "undo": said}
        self.close_traffic_attempt(step, "undone")
        raise Halt("TRAFFIC_NOT_EFFECTIVE", reason)

    def close_traffic_attempt(self, step: dict[str, Any], outcome: str) -> None:
        """现场确认没变或已复原：这次的原件归档，步骤退回待办，改好后可以重新预览。"""
        result = step["result"]
        record = {key: result.pop(key) for key in TRAFFIC_ATTEMPT_KEYS if key in result}
        result.setdefault("traffic_attempts", []).append({**record, "outcome": outcome, "at": now_iso()})
        step.update(state="pending", attempts=0)
        step.pop("was_sent", None)
        self.save()

    def undo_traffic(self, step: dict[str, Any]) -> dict[str, Any]:
        """施工席点名撤销一个已完成的步骤。桥没动现场时，原来的完成状态不变。"""
        if step["state"] not in ("ok", "sent", "unknown") or not _traffic_dispatch_recorded(step):
            raise Halt("TRAFFIC_NOT_DISPATCHED", f"{step['op_id']} 没有可撤销的写入")
        if not traffic_execute.undoable(step["expect"]):
            raise Halt("TRAFFIC_UNDO_UNSUPPORTED", "信号组偏移没有撤销入口")
        self.check_city_bridge(step)
        if _traffic_stale(step, self.traffic_scene):
            raise Halt(TRAFFIC_STALE, f"{step['op_id']} 写入后换过载入，桥里已没有它的撤销记录，没有发送。要改回就重新读数、出草稿")
        finished = step["state"] == "ok"
        said, restored = self.send_traffic_undo(step)
        reply = _traffic_brief(step["result"]["traffic_undo"])
        if restored:
            self.close_traffic_attempt(step, "undone")
            return {"ok": True, "code": "UNDONE", "op": step["op_id"], "step_state": step["state"], "undo": reply}
        if finished and said == "UNDO_REFUSED":
            return {"ok": False, "code": "UNDO_REFUSED", "op": step["op_id"], "step_state": step["state"], "undo": reply}
        self.traffic_unknown(step, "撤销后没有读回写入前的样子", undone=True)

    def refresh_traffic(self, step: dict[str, Any]) -> dict[str, Any]:
        """只让游戏重算这个路口的车道，不写设置。"""
        expect, op = step["expect"], step["op_id"]
        if expect["control"] != "lanes":
            raise Halt("TRAFFIC_REFRESH_UNSUPPORTED", "只有车道类步骤有刷新入口")
        self.check_city_bridge(step)
        scene, _, _ = self.traffic_state(expect)
        try:
            status, body = self.bridge.call("POST", traffic_execute.REFRESH_PATH, {}, traffic_step=op,
                                            body={"node": expect["node"], "scene": scene.token})
            reply = {"status": status, "body": body}
        except bridge_guard.BridgeTransportError as exc:
            reply = {"error": exc.code, "detail": str(exc)}
        step["result"].setdefault("traffic_refreshes", []).append({**reply, "at": now_iso()})
        self.save()
        brief = _traffic_brief(reply)
        data = (reply.get("body") or {}).get("data") if isinstance(reply.get("body"), dict) else None
        if traffic_execute.writes_locked(reply.get("body")):
            raise Halt("PREVIEW_UNAVAILABLE", {"op": op, "reason": "TRAFFIC_WRITES_LOCKED", "message": f"没有刷新。{TRAFFIC_LOCKED}"})
        return {"ok": brief["status"] == "REFRESHED", "code": brief["status"] or "REFRESH_UNVERIFIED", "op": op, "reply": brief,
                "refreshed_differences": data.get("refreshedDifferences") if isinstance(data, dict) else None}

    def settle_member_offset(self, step: dict[str, Any], *, received: bool) -> None:
        """已有信号组的偏移沿用原来的回执和读回核对，没有撤销。"""
        result, expect = step["result"], step["expect"]
        response = result.get("response") or {}
        try:
            if not _traffic_dispatch_recorded(step):
                raise Halt("STEP_UNKNOWN", "traffic dispatch evidence missing")
            if not self.tools_idle():
                raise Halt("STEP_UNKNOWN", "traffic tool cleanup unverified")
            scene, reading, native = self.traffic_state(expect)
            saved = result.get("traffic_scene") or {}
            if (saved.get("scene") != scene.token or saved.get("load") != list(native[:-1])
                    or saved.get("runtimeProfile") != scene.runtime_profile
                    or saved.get("isolationMode") != scene.isolation_mode):
                raise Halt("STEP_UNKNOWN", "traffic readback does not belong to the dispatched scene")
            found = traffic_execute.control_state(reading, expect)
        except (Halt, bridge_guard.BridgeGuardError) as exc:
            result["traffic_readback_error"] = {"code": exc.code, "detail": str(exc)}
            found = None
        else:
            result["traffic_readback"] = {"found": found, "scene": scene.token, "frame": scene.frame}
            body = response.get("body")
            dispatch_scene = traffic_execute.Scene(scene.token, result.get("sent_frame"), scene.load_generation,
                                                   scene.session_guid, scene.runtime_profile, scene.isolation_mode)
            bound = dispatch_scene.matches(body, expect)
            verified_reply = (bound and 200 <= response["status"] < 300 and body.get("cleanupVerified") is True and (
                body.get("status") == "APPLIED_VERIFIED" and body.get("applied") is True
                or body.get("status") == "NO_CHANGE" and body.get("applied") is False))
            if found == "built" and (verified_reply or not received and "status" not in response):
                result.pop("traffic_readback_error", None)
                self.done(step)
                return
            if (found == "missing" and bound and body.get("status") == "REFUSED"
                    and body.get("applied") is False and body.get("cleanupVerified") is True):
                step["state"] = "failed"
                self.save()
                raise Halt("REQUEST_REFUSED", response)
        step["state"] = "unknown"
        self.save()
        raise Halt("STEP_UNKNOWN", {"op": step["op_id"], "readback": found, "response": response})

    def check_city_bridge(self, step: dict[str, Any]) -> None:
        """换过桥一定换过载入，先看桥对不对，免得叫人白跑重读、重起草。"""
        if step["expect"].get("live_city") is True and self.traffic_runtime_profile != traffic_execute.CITY_PROFILE:
            raise Halt(TRAFFIC_WRONG_BRIDGE, f"{traffic_execute.WRONG_BRIDGE}。{step['op_id']} 没有发送，其他步骤照常")

    def change_traffic(self, step: dict[str, Any]) -> None:
        result, expect, op = step["result"], step["expect"], step["op_id"]
        self.check_city_bridge(step)
        if _traffic_stale(step, self.traffic_scene):
            raise Halt(TRAFFIC_STALE, TRAFFIC_REDRAFT if not _was_sent(step) else f"{op} 结果未定时换过载入，桥已放开交通写入口。没有重发，"
                                                                                  f"先看清现在的设置，要做就{TRAFFIC_AGAIN}")
        if step["state"] in ("sent", "unknown"):
            self.settle_traffic(step, received=False)
            return
        if (_was_sent(step) or step["attempts"] != 0
                or any(key in result for key in ("sent_at", "sent_frame", "sent_revision", "traffic_scene"))):
            raise Halt("STEP_FAILED", {"op": op, "reason": "TRAFFIC_ALREADY_DISPATCHED", **result})
        if "traffic_void" in step:
            raise Halt(TRAFFIC_STALE, step["traffic_void"])
        unresolved = [*self.order.get("traffic_waiting_on", {}).get(op, []),
                      *(s["op_id"] for s in (*self.order["steps"], *self.order["orphaned"])
                        if s["op_id"] != op and s["state"] in ("sent", "unknown")
                        and _same_traffic_attempt(s, step))]
        if unresolved:
            raise Halt("STEP_UNKNOWN", {"op": op, "previous_controls": unresolved})
        if self.snapshot_faults is None or self.clock != self.frame:
            self.traffic_reading()  # Reuse normal four-line observations after the compile frame has passed.
        self.allow(step)
        self.check_related_faults(step, road_ids=[*traffic_execute.configuration_members(expect),
                                                 tuple(map(int, expect["node"].split(":")))])
        scene, current, native = self.traffic_state(expect)
        if expect.get("live_city") is True and expect["control"] == "lanes" and (moved := traffic_execute.lane_evidence_failures(
                current.get("data"), expect.get("lane_evidence"), expect["changes"])):
            raise Halt(TRAFFIC_STALE, f"{op}：{'；'.join(moved[:4])}。{TRAFFIC_REWORKED}")
        before = traffic_execute.control_state(current, expect)
        if before == "built":
            result["traffic_readback"] = {"found": before, "scene": scene.token, "frame": scene.frame}
            # This is the current native state, not a verified effect of a send.
            # A sent/unknown step instead goes through the saved-preview scope above.
            result["traffic_readback"].update(found="observed_existing", applied_in_this_run=False)
            self.done(step)
            return
        payload = {**step["params"], "scene": scene.token}
        try:
            status, preview = self.bridge.call("POST", traffic_execute.preview_path(expect), {},
                                               body=payload, traffic_step=op)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"op": op, "error": exc.code, "detail": str(exc)}) from exc
        detail = {"op": op, "status": status, "body": preview}
        result["traffic_preview"] = detail
        self.save()
        if traffic_execute.writes_locked(preview):
            raise Halt("PREVIEW_UNAVAILABLE", {"op": op, "reason": "TRAFFIC_WRITES_LOCKED", "message": f"没有发送。{TRAFFIC_LOCKED}"})
        if traffic_execute.diagnostic_preview(status, preview, expect, scene):
            raise Halt("PREVIEW_UNAVAILABLE", {**detail, "reason": "NATIVE_PREVIEW_UNSUPPORTED"})
        if isinstance(preview, dict) and preview.get("status") == "NO_CHANGE":
            raise Halt("PREVIEW_UNAVAILABLE", {**detail, "reason": "TRAFFIC_NO_CHANGE"})
        preview_receipt_id = traffic_execute.preview_token(status, preview, expect, scene)
        if preview_receipt_id is None:
            raise Halt("PREVIEW_FAILED", detail)
        roads = (traffic_execute.configuration_members(expect) if expect["changes"].get("operation") == traffic_execute.MEMBER_OFFSET
                 else traffic_execute.affected_edges(preview))
        if before != "missing" or not roads:
            raise Halt("PREVIEW_UNAVAILABLE", {**detail, "reason": "TRAFFIC_BEFORE_OR_IMPACT_UNVERIFIED"})
        self.check_related_faults(step, road_ids=[*roads, tuple(map(int, expect["node"].split(":")))])
        state = _game_state(self.bridge, self.order)
        if (_native_scene(state) != native or state["simulation"]["paused"] is not True
                or state["session"].get("nextTrafficScene") != scene.token
                or traffic_execute.write_profile(expect) is not None
                and (state["session"].get("trafficRuntimeProfile") != scene.runtime_profile
                     or state["session"].get("trafficIsolationMode") != scene.isolation_mode)):
            raise Halt("SIM_ADVANCED", {"op": op, "reason": "traffic scene changed after preview", "message": (
                f"{op} 预览以后城市走过、没停住或换过载入，没有发送。确认游戏停住，重跑同一条命令")})
        result.update(sent_revision=self.order["revision"], sent_at=now_iso(), sent_frame=self.clock,
                      traffic_scene={"scene": scene.token, "load": list(native[:-1]), "runtimeProfile": scene.runtime_profile,
                                     "isolationMode": scene.isolation_mode})
        step.update(state="sent", attempts=1)
        self.save()
        received = False
        try:
            status, body = self.bridge.call("POST", step["route"], {}, body={**payload, "previewToken": preview_receipt_id},
                                            traffic_step=op)
        except bridge_guard.BridgeTransportError as exc:
            result["response"] = {"error": exc.code, "detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            result.pop("traffic_scene", None)
            self.not_sent(step)
            raise
        else:
            result["response"] = {"status": status, "body": body}
            received = True
        self.sent += 1
        self.sent_in_run.add(op)
        self.save()
        self.settle_traffic(step, received=received)

    def build(self, step: dict[str, Any]) -> None:
        if self.settled_elsewhere(step):
            return
        solid = step["expect"]["kind"] in ("net", "building", "extractor", "upgrade", "building_upgrade", *city_plan.ROADWORK_KINDS)
        if step["state"] in ("sent", "unknown"):
            if self.settle(step, confirmed=False):
                return self.note_zoned(step)
        else:
            found = self.site.find(step)
            if found == "built":
                return self.done(step)
            if step["state"] == "failed":
                if step["result"].get("ineffective"):
                    raise _not_effective(step, "上次已发送但原生证明没有生效", step["result"]["ineffective"])
                raise Halt("STEP_FAILED", {"attempts": step["attempts"], **step["result"]})
            if found == "deviated" and solid:
                raise Halt("DEVIATED", f"{step['op_id']} 的位置已有相近但不一致的道路或同名建筑，继续会重复建造；须先处理或改方案复批"
                           if step["expect"]["kind"] in ("net", "building", "extractor", "building_upgrade") else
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
                resolved = self.resolved(step)
                params.update(resolved)
                if step["route"] == city_plan.EXTRACTOR_ROUTE and self.bridge.plan_zone_scope is not None:
                    self.bridge.plan_zone_scope = bridge_guard._bind_plan_zone_resolution(
                        self.bridge.plan_zone_scope, step["op_id"], resolved)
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
        entity, self.roads = road["road"], [road]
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
        self.roads = [road for _, road in legs]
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
            entity, self.roads, self.more = todo[0][0]["road"], [todo[0][0]], len(todo) > 1
            self.targets = {(entity["index"], entity["version"])}
            return dict(entity)
        strict = city_plan.direction_matters(expect["from_prefab"], expect["prefab"])
        group = ([t for t in todo if t[1] > 0] if strict else todo) or todo
        invert = strict and group[0][1] < 0
        group = group[:NET_REPLACE_MAX if expect["net"] == "track" else REPLACE_MAX]
        self.targets, self.roads, self.more = {(r["road"]["index"], r["road"]["version"]) for r, _ in group}, [r for r, _ in group], len(group) < len(todo)
        return {"nets" if expect["net"] == "track" else "roads":
                ";".join(f"{r['road']['index']}:{r['road']['version']}" for r, _ in group), "invert": invert}

    def resolved_upgrade(self, step: dict[str, Any]) -> dict[str, Any]:
        expect = step["expect"]
        edits = self.site.capable("roadUpgradeEdit")
        if not edits and (newer := [n for n in expect["upgrades"] if n in city_plan.UPGRADE_NAMES_NEW]):
            raise Halt("BRIDGE_UNSUPPORTED", f"现装桥不支持 {'、'.join(newer)}，{step['op_id']} 没有做；换桥后再运行")
        todo = self.site.upgrade_targets(step)[1]
        if not todo:
            raise Halt("UPGRADE_TARGET_NOT_FOUND", f"{step['op_id']} 的位置现场没有要升级的路，没有施工")
        road, sign = todo[0]
        self.roads, self.more = [road], len(todo) > 1
        if not edits:
            self.check_erase(step, road)
        elif (have := self.site.road_upgrades(road)) and (bad := _ineffective(have, expect["upgrades"])):
            raise _not_effective(step, "没有施工", {"road": road["road"], "notInPrefabMask": bad})
        return {**road["road"], "side": _side_on(expect["side"], sign)}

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
        entity = found[0]["entity"]
        self.targets = {(entity["index"], entity["version"])}
        return dict(entity)

    def resolved_host(self, step: dict[str, Any]) -> dict[str, Any]:
        """加建件的主体编号和落点。桥的可装清单说这座装不了，就把它的原话带出来停在这一步。"""
        expect, name = step["expect"], step["expect"]["upgrade"]
        host = self.site.upgrade_host(expect)
        if host is None:
            raise Halt("BUILDING_NOT_FOUND", f"现场 {expect['host']['at']} 附近 {BUILDING_NEAR_M:.0f} m 内没有 "
                                             f"{expect['host']['prefab']}，{step['op_id']} 没有发")
        body = self.site.host_upgrades(host)
        option = next(iter(_named_upgrades(body["available"], name)), None)
        if option is None or option.get("installable") is not True:
            why = option.get("reason") if option else f"可装清单里没有它，有：{'、'.join(str(o.get('prefab')) for o in body['available'])}"
        elif (option.get("placement") == "free") != ("offset" in expect):
            why = "要另外占地，方案没写 offset" if "offset" not in expect else "位置固定，方案里的 offset 要去掉"
        else:
            why = None
        if why:
            raise Halt("UPGRADE_REFUSED", {"op": step["op_id"], "upgrade": name, "host": host["entity"], "refused": why, "option": option})
        if "sent_frame" not in step["result"]:  # 发出过的保留首次值
            step["result"]["installed_before"] = [list(_xz(u["position"])) for u in _named_upgrades(body["installed"], name) if u.get("position")]
            step["result"]["capacity"] = {"before": self.site.host_capacity(expect)}
        if "offset" not in expect:
            return dict(host["entity"])
        x, z = _upgrade_spot(host, expect)
        return {**host["entity"], "x": round(x, 2), "z": round(z, 2),
                "rotation": round((float(host.get("facingDegrees") or 0) + expect.get("rotation", 0)) % 360, 2)}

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
        if kind == "capability":
            if not self.site.capable(step["resolve"]["name"]):
                raise Halt("BRIDGE_UNSUPPORTED", f"现装桥建不了客运 {step['expect']['type']} 线，{step['op_id']} 没有建；"
                                                 "换带 transitShipFerry 的桥后再运行")
            return {}
        if kind == "route_stops":
            return self.resolved_route(step)
        if kind == "building":
            return self.resolved_building(step)
        if kind == "building_host":
            return self.resolved_host(step)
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
                           pieces: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
        """认出预演要拆的每个对象，拆到不许拆的当场停。返回待记账条目，确定发送时才写进工单。"""
        objects, temps = _demolished(preview, pieces)
        if temps:
            steps[0]["result"].setdefault("preview", {})["deleted_temp"] = temps
        if steps[0]["expect"]["kind"] == "building_upgrade":
            objects = self.without_host_parts(steps[0], preview, objects)
        records = []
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
        return records

    def without_host_parts(self, step: dict[str, Any], preview: dict[str, Any],
                           objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """去掉主体自带的附属面和内部小路：加装时游戏把它们连同主体重铺，不是拆除。

        这类对象桥只给名字，不给位置。预演的 deleted 是工具自己要删的，加装时只会来自主体；为让位拆掉的别人的东西在
        willDemolish 里，一律照旧查。对象现场有归属（hasOwner）才算附属，建筑和独立的路段没有归属。
        """
        forced = {(item.get("index"), item.get("version")) for item in (preview.get("willDemolish") or {}).get("items") or []}
        kept, parts = [], []
        for item in objects:
            if item.get("building") or "index" not in item or (item["index"], item.get("version")) in forced:
                kept.append(item)
                continue
            query = {"index": item["index"], "version": item.get("version")}
            try:
                status, body = self.bridge.call("GET", "/entity/inspect", query)
            except bridge_guard.BridgeTransportError as exc:
                raise Halt("BRIDGE_READ_FAILED", {"path": "/entity/inspect", "error": str(exc)}) from exc
            flags = body.get("flags") if status == 200 and isinstance(body, dict) and body.get("prefab") == item.get("prefab") else None
            owned = isinstance(flags, list) and "hasOwner" in flags and "building" not in flags
            (parts if owned else kept).append(item)
        if parts:
            step["result"]["preview"]["host_parts"] = [{key: item.get(key) for key in ("index", "version", "prefab")} for item in parts]
        return kept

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
        if (ops in self.cleared or any(s["expect"]["kind"] in ("zone", "dezone") for s in steps)
                or self.red and not all(_is_traffic_fix(self.summary, s, self.gap_approval) for s in steps)):
            return []
        self.kept.pop(ops, None)
        errors = [e for part in (info, *pieces) for e in [*(part.get("errors") or []), *(part.get("batchErrors") or [])]]
        types = [e.get("type") if isinstance(e, dict) else repr(e) for e in errors]

        def keep(why: str) -> list[dict[str, Any]]:
            if "WouldDemolishBuildings" in types:
                self.kept[ops] = f"挡路的楼一栋没拆：{why}。"
            return []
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
            booked[:] = [r for r in booked if _record_key(r) != _record_key(record)]
            booked.append({**record, "unconfirmed": True})  # 发送前落盘，断在中途由 settle_clearing 按现场认定
            self.save()
            try:
                status, body = self.bridge.call("POST", "/build/demolish", {**record["entity"], "allowDemolish": True})
                reply: Any = {"status": status, "body": body}
            except bridge_guard.BridgeTransportError as exc:
                reply = {"error": exc.code, "detail": str(exc)}
            self.sent += 1
            if not self.tools_idle():
                raise Halt("STEP_UNKNOWN", {"why": "拆自长建筑后桥工具一直没有空闲", "building": record, "response": reply})
            if self.standing(record):
                if _definite_refusal(reply) or reply.get("status") == 200:
                    booked.pop()
                    self.save()
                    raise Halt("GROWABLE_NOT_DEMOLISHED", {"op": record["op"], "building": record, "response": reply})
                booked[-1]["response"] = reply
                self.save()
                raise Halt("STEP_UNKNOWN", {"why": "拆除未确认且实体仍在，保留原发送记录", "building": record, "response": reply})
            booked[-1].pop("unconfirmed")
            self.demolished.append(record)
        for step in steps:
            step["result"]["cleared_growables"] = sum(r["op"] == step["op_id"] for r in records)
        self.cleared.add(tuple(s["op_id"] for s in steps))
        self.save()

    def standing(self, record: dict[str, Any]) -> bool:
        """这栋楼还在不在。只认实体号：自长建筑升级后预制件名会变。"""
        at = record["at"]
        near = self.bridge.read("/city/buildings/near", x=at[0], z=at[1], radius=math.ceil(BUILDING_NEAR_M), limit=300)
        return any(b.get("entity") == record["entity"] for b in near["buildings"])

    def settle_clearing(self) -> None:
        """上次断在拆自长建筑的请求上：现场已经没有的算拆了，还在的撤掉记账，由重新预演决定。"""
        waiting = [r for r in self.order.get("removed", []) if r.get("unconfirmed")]
        if not waiting:
            return
        if not self.tools_idle():
            raise Halt("STEP_UNKNOWN", {"why": "桥工具一直没有空闲，看不出上次那栋自长建筑拆掉没有", "buildings": waiting})
        for record in waiting:
            if self.standing(record):
                self.save()
                raise Halt("STEP_UNKNOWN", {"why": "上次已发且结果未明，不再发送同一拆除", "building": record})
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

    def identify_building(self, record: dict[str, Any], item: dict[str, Any]) -> None:
        prefab, at = record["prefab"], tuple(record["at"])
        found = self.site.buildings_at(at, prefab, BUILDING_NEAR_M)
        info = next((b for b in found if (b.get("entity") or {}).get("index") == item.get("index")),
                    found[0] if found else {})
        if "facingDegrees" in info:
            record["rotation"] = info["facingDegrees"]
        if type(info.get("households")) is int:
            record["households"] = info["households"]
        if city_plan.is_growable(prefab, info.get("kind")):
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

    def occupied_office(self, step: dict[str, Any]) -> bool:
        rect = step["expect"]["rect"]
        current = self.site.cells
        return any(occupied and type(zone) is int and 0 <= zone < len(current["zones"])
                   and _inside(x, z, rect) and "office" in str(current["zones"][zone]).casefold()
                   for x, z, zone, occupied in current["cells"])

    def zone_over(self, step: dict[str, Any], taken: int, seen: tuple[list[str], list[list[Any]]] | None = None) -> dict[str, Any]:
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
        names, grid = seen or (self.site.cells["zones"], self.site.cells["cells"])  # seen：整批划区已挑出框里的格子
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
        """动手拆之前记下道路外部连接和公交线路，恢复运行前核对有没有断。"""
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
                have = {_record_key(record) for record in listed}
                fresh = [record for record in group if _record_key(record) not in have]
                listed.extend(fresh)
                self.demolished.extend(fresh)
        self.save()

    def check_warnings(self, info: dict[str, Any], steps: list[dict[str, Any]], path: str) -> None:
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
        if refused or info.get("warningCount", 0) > len(listed):
            raise Halt("PREVIEW_WARNING", {"path": path, "by_step": refused, "warningCount": info.get("warningCount"), "message": (
                "预演能建，但建了接不上路或取不到水，没有施工。改方案复批；核实过可以接受的，在工单该步骤里写 "
                "accept_warnings（警告码列表）。警告超过回执能列出的上限时须拆小")})

    def preview(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """通过才返回；返回 True 表示要带上 allowDemolish。"""
        self.pending = []
        if step["route"] == city_plan.EXTRACTOR_ROUTE:
            return self.preview_lot(step, params)
        if step["expect"]["kind"] == "junction":
            return self.preview_junction(step, params)
        path = _preview_path(step)
        if path:
            status, body = self.dry_call(path, params)
            if step["expect"]["kind"] == "upgrade" and _unchanged(status, body):
                self.unchanged = True
                return False
            if not _no_preview(status, body):
                return self.judge(step, path, status, body)
        if self.red and path and step["route"].startswith("/build/"):
            raise Halt("PREVIEW_UNAVAILABLE", "已点名补缺或治堵须用原生真预演；现用桥无适用预演，须换桥或走已批准的人工入口")
        if step["expect"]["kind"] == "dezone":  # 框里有没有建筑只有预演看得出
            raise Halt("PREVIEW_UNAVAILABLE", "退区须先预演核对框里有没有建筑；当前桥没有 /build/preview/zone，须换桥或人工退区")
        return self.unpreviewed(step)

    def dry_call(self, path: str, params: dict[str, Any], *, zone_step: str | None = None) -> tuple[int, Any]:
        try:
            return self.bridge.call("POST", path, params, zone_step=zone_step) if zone_step else self.bridge.call("POST", path, params)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc

    def judge(self, step: dict[str, Any], path: str, status: int, body: Any) -> bool:
        """按预演回执放行或停下；返回 True 表示要带上 allowDemolish。"""
        info = body if isinstance(body, dict) else {}
        verdict = info.get("verdict") if status == 200 else None
        step["result"]["preview"] = {"verdict": verdict, **{
            key: info.get(key) for key in ("warnings", "willDemolish", "cost", "line", "stop") if info.get(key)},
            **{key: info[key] for key in ("preview", "applied", "unchanged") if key in info}}
        step["result"].pop("zoned_over", None)
        painting = step["expect"]["kind"] == "zone" and step["expect"]["zone"].casefold() not in UNZONED_NAMES
        taken = _only_occupied(info) if status == 200 and painting else 0
        if step["expect"]["kind"] == "upgrade" and verdict in ("pass", "needs_approval"):
            changes = (info.get("input") or {}).get("changes") or {}
            if changes.get("effective") is False:
                raise _not_effective(step, "没有施工", {"notInPrefabMask": changes.get("notInPrefabMask")})
        records = self.inspect_demolition(info, [step]) if verdict in ("pass", "needs_approval") else []
        approved = verdict == "needs_approval" and (
            taken > 0 or self.auto_demolition(info, records) or _demolition_approved(step, info))
        if (painting and verdict in ("pass", "needs_approval")
                and (self.occupied_office(step) or any("office" in str(record["prefab"]).casefold() for record in records))):
            raise Halt("DEMOLISH_PROTECTED", {"op": step["op_id"], "message": "原有在用办公地块或建筑受保护"})
        if self.red and (records or taken) and not _is_traffic_fix(self.summary, step, self.gap_approval):
            raise Halt("GAP_FILL_ONLY", {"op": step["op_id"], "message": "补缺口批准不含拆改"})
        if verdict == "pass" or approved:
            self.check_snap(step, info.get("input"))
            self.check_transit(step, info)
            self.check_warnings(info, [step], path)
            self.pending = records
            if taken:  # 不带 allowDemolish：桥只在真要拆东西时才要它，不带才能拦住预演以后新冒出来的拆除
                step["result"]["zoned_over"] = self.zone_over(step, taken)
                return False
            return approved
        if verdict == "blocked" and (blocking := self.clearable(info, [step])):
            self.check_snap(step, info.get("input"))  # 反正建不成的，先停下，不白拆
            self.check_warnings(info, [step], path)
            self.tear_down(blocking, [step])
            raise _Cleared
        codes = {"needs_approval": "NEEDS_APPROVAL", "blocked": "PREVIEW_BLOCKED"}
        note = self.still_blocked([step])
        raise Halt(codes.get(verdict, "PREVIEW_FAILED"), {**({"message": note} if note else {}), "path": path, "status": status, "body": body})

    def preview_lot(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """开采区没有单独的预演端点，是同一端点带 dryRun。旧桥放占位建筑时只算不建，重画分支不认 dryRun、会直接改；
        所以重画只在 /ping 写明支持（specializedAreaPreview），或本工单放置那步的预演回了 verdict 时才带。
        """
        path, placing = step["route"], step["expect"]["kind"] == "extractor"
        if not placing:
            lot = next((s for s in self.order["steps"] if s["op_id"] == step["source"]), None)
            if not (lot and (lot["result"].get("preview") or {}).get("verdict")) and not self.site.capable("specializedAreaPreview"):
                return self.unpreviewed(step)
        status, body = self.dry_call(path, {**params, "dryRun": "true"},
                                     zone_step=step["op_id"] if self.planned_zone_step(step) else None)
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
        return self.judge(step, path, status, body) if verdict else self.unpreviewed(step)

    def preview_junction(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        """路口控制没有单独的预演端点。回读里有 approaches 的桥才认 dryRun；原版忽略它并直接改，绝不能带。

        旧桥没有预演。普通步骤沿用单独免预演授权，专项仍核原生预演。
        """
        if not self.junction_dry:
            if self.red:
                raise Halt("PREVIEW_UNAVAILABLE", "专项工步须用原生真预演")
            return self.unpreviewed(step)
        status, body = self.dry_call(step["route"], {**params, "dryRun": "true"})
        if status != 200:
            raise Halt("PREVIEW_BLOCKED", {"path": step["route"], "status": status, "body": body})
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

    def planned_zone_step(self, step: dict[str, Any]) -> bool:
        scope = self.bridge.plan_zone_scope
        return scope is not None and any(bound.op_id == step["op_id"] for bound in scope.steps)

    def send(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        self.check_related_faults(step, road_ids=self.targets)
        result = step["result"]
        if step["expect"]["kind"] == "interchange":
            result["nets_before"] = self.site.nets_near(step["expect"]["at"])
        elif step["expect"]["kind"] == "building" and "others" not in result:
            result["others"] = self.site.spots(step["expect"])  # 发出后多出来的那座才是这一步的
        self.note_demolished()
        if step["expect"]["kind"] in city_plan.ROADWORK_KINDS and "lines_before" not in self.order:
            self.order["lines_before"] = _transit_lines(self.bridge)  # 换型可能撤掉路边站，收尾核对
        for key in ("response", "batch", "job"):
            result.pop(key, None)
        result.update(sent_revision=self.order["revision"], sent_at=now_iso(), sent_frame=self.clock)
        step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed = False
        try:
            if self.planned_zone_step(step):
                status, body = self.bridge.call("POST", step["route"], params, zone_step=step["op_id"])
            else:
                status, body = self.bridge.call("POST", step["route"], params)
        except bridge_guard.BridgeTransportError as exc:
            result["response"] = {"error": exc.code, "detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            self.not_sent(step)  # 守卫没有放行，请求没有发出
            raise
        else:
            result["response"] = {"status": status, "body": body}
            confirmed = 200 <= status < 300
            if step["expect"]["kind"] == "upgrade":
                try:
                    confirmed = self.upgrade_receipt(step, params, status, body)
                except Halt:
                    self.sent += 1
                    raise
            if confirmed and isinstance(body, dict) and step["expect"]["kind"] == "net":
                self.keep_ends(step, *((body.get(end) or {}).get("position") for end in ("start", "end")))
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                self.not_sent(step)
                raise Halt("NEEDS_APPROVAL", result["response"])
        self.sent += 1
        self.sent_in_run.add(step["op_id"])
        return self.settle(step, confirmed)

    def upgrade_receipt(self, step: dict[str, Any], entity: dict[str, Any], status: int, body: Any) -> bool:
        """道路升级的回执算不算成功：桥说已经是这样也算；说做不出效果的当场停。"""
        confirmed = 200 <= status < 300
        if confirmed and isinstance(body, dict) and body.get("effective") is False:
            step["state"] = "failed"
            step["result"]["ineffective"] = {"notInPrefabMask": body.get("notInPrefabMask")}
            self.save()
            raise _not_effective(step, "请求已经发出、路段已重建（到游戏里看这段路）", step["result"]["ineffective"])
        if confirmed or _unchanged(status, body):
            self.mark_upgraded(step, entity)
            return True
        return False

    def not_sent(self, *steps: dict[str, Any]) -> None:
        for step in steps:
            for key in ("sent_revision", "sent_at", "batch", "job", "removed"):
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
            batch.append(step)
            points = around
        return batch

    def build_batch(self, batch: list[dict[str, Any]]) -> None:
        self.targets = set()
        """整批一次预演、一次发送，各步一起落盘。桥没有成片接口，或合批接不上时一段都不建，由 go 改走逐段。

        连续施工和点名施工时整批被挡、一段没建的不停工：出问题的段改走逐段，由逐段那条路定位和记录。
        """
        try:
            self.send_batch(batch)
        except Halt as halt:
            # 点名施工原来逐段办：成片预演没做成也不在这里停，逐段预演再判断。
            if not (all(s["state"] == "pending" for s in batch) and (self.named and halt.code == "PREVIEW_FAILED"
                                                                     or (self.keep_going or self.named) and _skippable(halt, "net"))):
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
        name = f"{self.order['wo_id']}@r{self.order['revision']}/{first['op_id']}/{first['attempts'] + 1}"
        self.note_demolished()
        for step in batch:
            step["result"].pop("response", None)
            step["result"].update(batch={"id": name, "size": len(batch)}, sent_revision=self.order["revision"], sent_at=now_iso(),
                                  sent_frame=self.clock)
            step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed, pieces = False, None
        try:
            status, body = self.bridge.call("POST", "/build/network", {}, body={"segments": list(map(_segment, batch))},
                                            timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            shared, whole = {"error": exc.code}, {"detail": str(exc)}
        except bridge_guard.BridgeGuardError:
            self.not_sent(*batch)
            raise
        else:
            if status == 409 and isinstance(body, dict) and body.get("error") == "would_demolish":
                self.not_sent(*batch)
                raise Halt("NEEDS_APPROVAL", {"status": status, "body": body})
            if self.named and (_network_refused(status, body) or _definite_refusal({"status": status, "body": body})):
                # 一段都没建：桥点到的段改逐段，由逐段报出是哪一段被拒；没点到具体的段就全部逐段。
                self.not_sent(*batch)
                listed = body.get("segments") if isinstance(body, dict) else None
                bad = {row.get("id") for row in listed or [] if row.get("errors") or row.get("problems")}
                for step in [s for s in batch if s["op_id"] in bad] or batch:
                    step["result"]["one_by_one"] = f"成批被桥拒绝（{body.get('error') if isinstance(body, dict) else status}），逐段定位"
                self.save()
                self.tools_idle()
                return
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
        self.sent_in_run.update(step["op_id"] for step in batch)
        self.settle_batch(batch, confirmed)

    def preview_batch(self, batch: list[dict[str, Any]]) -> bool:
        """通过返回 True；桥没有成片接口，或有路端没接到该接的对象，返回 False；其余停工，一段不建。轨道端没接上也停工。"""
        self.pending = []
        track = batch[0]["work"] == "track"
        path = "/build/preview/network"
        try:
            status, body = self.bridge.call("POST", path, {}, body={"segments": list(map(_segment, batch))}, timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            raise Halt("PREVIEW_FAILED", {"path": path, "error": str(exc)}) from exc
        if _no_preview(status, body):
            self.no_batch = True
            return False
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
        if self.red and (records or verdict == "needs_approval"):
            for step in [s for s in batch if pieces[s["op_id"]].get("willDemolish")] or batch:
                step["result"]["one_by_one"] = "专项范围内的影响须由相关工步预演核对"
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
        unclear = not confirmed and not _definite_refusal(response)
        wrong, loose = {}, {}
        for step, seen in zip(batch, found):
            op = step["op_id"]
            if seen != "built":
                wrong[op] = seen
            elif self.site.loose.get(op):
                loose[op] = self.site.loose[op]
            step["state"] = "unknown" if unclear and op in wrong else "failed" if op in wrong or op in loose else "ok"
        self.save()
        if self.after_confirmed:
            for step in batch:
                if step["state"] == "ok" and step["op_id"] in self.sent_in_run:
                    self.after_confirmed(step)
        if bad := next((step["op_id"] for step in batch if step["op_id"] in wrong or step["op_id"] in loose), None):
            self.at = bad
        if wrong:
            raise Halt("STEP_UNKNOWN" if unclear else "READBACK_MISMATCH", {"by_step": wrong, "unjoined": loose, "response": response, "message": (
                "成片路网本应全有或全无，现场却只有一部分或一段都没有，可能被别的操作动过；没建成的步骤已停下")})
        if loose:
            raise Halt("NOT_JOINED", {"by_step": loose, "response": response,
                                      "message": "路已建成，但这些端点没有和相邻的路或立交接上；人工接通后再续办"})

    def zones_from(self, first: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """从 first 起按顺序收可以一次划完的框，返回 [(步骤, 核对前的记录)]；不到两框返回空，走逐框。

        每框先过和逐框相同的核对。遇到过不了的、要逐框才看得清的，就到此为止：它停下时，后面的框不能已经划掉。
        现场已划好的只跳过，轮到它时再记完成。框里有占用格的留在批内，占用格不改；改了会清掉自长建筑的仍逐框。
        连续施工时这种框不会让整单停下，就不挡后面的：空框和压着在用办公的框当场记跳过，要逐框的留到轮到它时办。
        """
        if self.no_zone_batch or first["op_id"] in self.zone_solo or self.bridge.plan_zone_scope is None:
            return []
        bound = {step.op_id for step in self.bridge.plan_zone_scope.steps}
        ahead: list[dict[str, Any]] = []
        for step in self.order["steps"][self.order["steps"].index(first):]:
            if step["state"] == "ok" or self.passed(step) or step["op_id"] in self.skip and step["state"] == "pending":
                continue
            if (step["route"] != "/build/zone" or step["state"] != "pending" or step["op_id"] not in bound
                    or step["op_id"] in self.zone_solo and not self.keep_going or step["attempts"] >= MAX_ATTEMPTS
                    or step.get("demolish_approval") or step.get("resolve")):
                break
            ahead.append(step)
        if len(ahead) < 2:
            return []
        try:
            self.no_zone_batch = not self.site.capable("zoneBatch")
            if self.no_zone_batch:
                return []
            sheet = self.site.zone_sheet()
        except (Halt, ValueError, KeyError, TypeError, IndexError):  # 读不到、读不全：由逐框那条路照原样报
            self.no_zone_batch = True
            return []
        names = [(name or "").casefold() for name in sheet.zones]
        batch: list[tuple[dict[str, Any], dict[str, Any]]] = []
        aside: dict[str, list[dict[str, Any]]] = {"empty": [], "office": []}
        taken: dict[int, str] = {}  # 前面的框占到的格子 → 要划成的分区
        self.targets = set()
        for step in ahead:
            if batch and (self.spent() or self.sent + len(batch) >= self.max_ops) or len(batch) >= bridge_guard.ZONE_BATCH_MAX:
                break
            rect, wanted = step["expect"]["rect"], step["expect"]["zone"].casefold()

            def other(cell: list[Any]) -> bool:
                return cell[2] < 0 or names[cell[2]] != wanted
            # 格心读数取整过，往外放 1 m，压在边线上的也算框里的。
            cells = list(sheet.inside(rect, -1))
            if any(taken.get(id(cell), wanted) != wanted for cell in cells):
                break  # 和前面的框抢同一格，要按先后各划一次
            mine = [(id(cell), wanted) for cell in cells]
            if step["op_id"] in self.zone_solo:
                taken.update(mine)
                continue
            if self.site.zones_found([step]) == ["built"]:
                if step is first:
                    break
                taken.update(mine)
                continue
            free = [cell for cell in cells if not cell[3] and other(cell)]
            held = [cell for cell in cells if cell[3] and other(cell)]
            office = any(cell[3] and cell[2] >= 0 and "office" in names[cell[2]] and _inside(cell[0], cell[1], rect) for cell in cells)
            if not free and not held:
                if not self.keep_going:
                    break  # 轮到它时要停下
                aside["empty"].append(step)
                continue
            if office and self.keep_going:
                aside["office"].append(step)
                continue
            # 没有一格要划，或前面的框会顺带划好。
            whole = [cell for cell in free if _inside(cell[0], cell[1], rect, 4)]
            covered = all(id(cell) in taken for cell in whole) and (bool(whole) or not self.keep_going)  # 只有压边的格子也照发，划没划上看读回
            over = None
            if not office and held and (free or self.keep_going) and not self.red:
                over = self.zone_over(step, len(held), (names, cells))
            # 改这些占用格会清掉自长建筑，或看不清会不会：整批接口不动占用格，只能逐框。空格全压在框边时，整批划完读回也认不出，同样逐框。
            solo = office or bool(held) and (over is None or "uncounted" in over or bool(over["growables"] or over.get("unknown"))
                                             or bool(free) and not whole)
            if solo:
                if step is first or not self.keep_going:
                    break
                self.zone_solo.add(step["op_id"])
                taken.update(mine)
                continue
            if not free:  # 占用格底下没有会受影响的自长建筑，改不改都长不出东西
                aside["empty"].append(step)
                continue
            if covered:
                if step is first or not self.keep_going:
                    break
                taken.update(mine)
                continue
            before = dict(step["result"])
            try:
                if self.site.covering(step) or self.waiting_on(step):
                    break
                self.allow(step)
                self.check_zoning(step)
            except Halt:  # 前面的先划，轮到它排第一时会原样报出
                step["result"] = before
                break
            step["result"].pop("zoned_over", None)
            if over:
                step["result"]["zoned_over"] = {**over, "kept": True}
            batch.append((step, before))
            taken.update(mine)
        if aside["empty"]:
            self.note_blocked(aside["empty"], Halt(NOTHING_TO_ZONE, "框里没有可划的空格：没有格子、都已是这个分区，或只有占用格"))
        if aside["office"]:
            self.note_blocked(aside["office"], Halt("DEMOLISH_PROTECTED", "原有在用办公地块或建筑受保护"))
        if len(batch) == 1:
            batch[0][0]["result"] = batch[0][1]
        return batch if len(batch) > 1 else []

    def build_zones(self, boxes: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
        """整批划区：一次预演、一次落盘、一次发送、一次读回，逐框记账。预演没过，或桥明确回绝、什么都没动时，退回逐框。"""
        batch = [step for step, _ in boxes]
        why, solo = self.preview_zones(batch)
        boxes = [(step, before) for step, before in boxes if not self.passed(step)]  # 桥说没有可划的，预演时已记跳过
        batch = [step for step, _ in boxes]
        if not batch:
            return
        if not why:
            why = self.send_zones(batch)
        if not why:
            return
        for step, before in boxes:
            step["result"] = before
        solo = solo or {step["op_id"] for step in batch}
        self.zone_solo |= solo
        next(step for step in batch if step["op_id"] in solo)["result"]["one_by_one"] = f"整批划区 {len(batch)} 框没办成，改逐框：{why}"[:300]
        self.save()

    def preview_zones(self, batch: list[dict[str, Any]]) -> tuple[str, set[str]]:
        """整批预演。通过返回空原因；否则返回原因和要改逐框的步骤，步骤为空就是全部。"""
        self.pending = []
        path = "/build/preview/zone/batch"
        try:
            status, body = self.bridge.call("POST", path, {}, body=bridge_guard.zone_batch_body(batch), timeout=BATCH_TIMEOUT_S)
        except bridge_guard.BridgeTransportError as exc:
            with contextlib.suppress(Halt):  # 那次预演可能还在跑，等它离开；现场有问题由逐框的预演报
                self.tools_idle()
            return f"预演没有回音 {exc}", set()
        except bridge_guard.BridgeGuardError as exc:
            return f"预演没有放行 {exc}", set()
        info = body if isinstance(body, dict) else {}
        verdict, rows = info.get("verdict") if status == 200 else None, _zone_rows(body, batch)
        doomed, result, warnings = info.get("willDemolish") or {}, info.get("result") or {}, info.get("warnings") or []
        if (verdict not in ("pass", "nothing_generated") or rows is None or info.get("errors") or info.get("errorCount")
                or doomed.get("count") or doomed.get("items") or doomed.get("truncated")
                or result.get("deleted") or result.get("deletedCount") or result.get("deletedTruncated")
                or info.get("warningCount", 0) > len(warnings)
                or any(isinstance(w, dict) and w.get("type") in BLOCKING_WARNINGS for w in warnings)
                or "unchanged" in info and not _preview_cleared(info)):
            self.no_zone_batch = _no_preview(status, body)
            return f"预演状态 {status}，结论 {verdict or info.get('error')}", {op for op in info.get("ops") or [] if type(op) is str} & {
                step["op_id"] for step in batch}
        # 桥跳过的占用格须是收框时看到并核过的；没有可划格子的框不会改动任何东西，连续施工时不必为它重做整批预演。
        if odd := {step["op_id"] for step in batch if rows[step["op_id"]].get("skippedOccupied") and "zoned_over" not in step["result"]
                   or not rows[step["op_id"]].get("cellsSubmitted") and not self.keep_going}:
            return f"{len(odd)} 框没有可划的格子，或有没核过的占用格", odd
        if hollow := [step for step in batch if not rows[step["op_id"]].get("cellsSubmitted")]:
            for step in hollow:
                step["result"].pop("zoned_over", None)
            self.note_blocked(hollow, Halt(NOTHING_TO_ZONE, "整批预演：桥在框里没有找到可划的格子"))
            batch = [step for step in batch if step not in hollow]
            if not batch:
                return "", set()
        if verdict != "pass":
            return f"预演结论 {verdict}", set()
        for step in batch:
            step["result"]["preview"] = {"verdict": verdict, **{key: info[key] for key in ("preview", "applied") if key in info},
                                         "cellsSubmitted": rows[step["op_id"]]["cellsSubmitted"]}
        batch[0]["result"]["preview"].update({key: info[key] for key in ("warnings", "cost", "unchanged") if info.get(key)})
        return "", set()

    def send_zones(self, batch: list[dict[str, Any]]) -> str:
        """发送并逐框读回。返回空串是已办完；桥明确回绝、没有动现场时撤掉发送记录，返回原因。"""
        ops = tuple(step["op_id"] for step in batch)
        for step in batch:
            step["result"].pop("response", None)
            step["result"].update(sent_revision=self.order["revision"], sent_at=now_iso(), sent_frame=self.clock)
            step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        confirmed, rows = False, None
        try:
            status, body = self.bridge.call("POST", bridge_guard.ZONE_BATCH_PATH, {}, body=bridge_guard.zone_batch_body(batch),
                                            timeout=BATCH_TIMEOUT_S, zone_step=ops)
        except bridge_guard.BridgeTransportError as exc:
            reply: dict[str, Any] = {"error": exc.code, "detail": str(exc)}
        except bridge_guard.BridgeGuardError as exc:
            self.not_sent(*batch)  # 守卫没有放行，请求没有发出
            return f"没有放行 {exc}"
        else:
            reply = {"status": status, "body": body}
            error = (body.get("code"), body.get("error")) if isinstance(body, dict) else ()
            # 桥说自己正忙的这一句，是在排进工具之前就回的。
            if _definite_refusal(reply) or status == 409 and not {"ZONE_BATCH_OVERLAP", "ZONE_BLOCK_ASSET_MISSING", "would_demolish",
                                                                  "another build operation is in progress, retry shortly"}.isdisjoint(error):
                self.not_sent(*batch)
                return f"桥回绝，状态 {status}，{error}"
            confirmed = 200 <= status < 300
            rows = _zone_rows(body, batch) or {step["op_id"]: {} for step in batch} if confirmed else None
        for step in batch:  # 回执原文只随第一框存一份，几百框不各抄一遍
            step["result"]["response"] = ({"status": reply["status"], "body": {"zoned": True, "batch": True, **rows[step["op_id"]]}} if rows
                                          else reply if step is batch[0] or "status" not in reply
                                          else {"status": reply["status"], "body": {"batch": True, "see": ops[0]}})
        self.sent += len(batch)
        self.sent_in_run.update(ops)
        self.settle_zones(batch, confirmed)
        return ""

    def settle_zones(self, batch: list[dict[str, Any]], confirmed: bool) -> None:
        """读回一次，逐框判定、一次落盘；一框没划上不影响同批别的框记完成。结果和停工码与逐框的 settle 相同。"""
        found, why = None, "桥工具一直没有空闲"
        try:
            if self.tools_idle():
                found = self.site.zones_found(batch)
        except Halt as halt:
            why = {"code": halt.code, "reason": halt.reason}
        except ValueError as exc:
            why = f"分区格读回不可用：{exc}"
        if found is None:
            for step in batch:
                step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": why, "steps": len(batch), "response": batch[0]["result"]["response"]})
        wrong = {step["op_id"]: seen for step, seen in zip(batch, found) if seen != "built"}
        for step in batch:
            step["state"] = "ok" if step["op_id"] not in wrong else "failed" if confirmed else "unknown"
            if step["state"] == "ok":
                step["result"].pop("blocked", None)
                self.note_zoned(step)
        self.save()
        if self.after_confirmed:
            for step in batch:
                if step["state"] == "ok":
                    self.after_confirmed(step)
        if wrong:
            bad = next(step for step in batch if step["op_id"] in wrong)
            self.at = bad["op_id"]
            raise Halt("READBACK_MISMATCH" if confirmed else "STEP_UNKNOWN",
                       {"found": wrong[self.at], "response": bad["result"]["response"], "by_step": wrong})

    # ---- 整波：桥逐件连着做（/build/batch，BuildBatchJobs.cs）

    def wave_from(self, first: dict[str, Any]) -> list[_Piece]:
        """从 first 起依次收可以一次交给桥连着做的步骤；不到两件返回空，走单件。

        每件先过和单件相同的核对。遇到过不了的、或和本波已收的互相牵连的就到此为止：它停下时，后面的不能已经建了。
        现场已有的只跳过，轮到它时再记完成。
        """
        scope = self.bridge.plan_batch_scope
        if self.no_wave or scope is None or first["op_id"] in self.wave_solo:
            return []
        bound = {step.op_id for step in scope.steps if not step.bodies}
        ahead: list[dict[str, Any]] = []
        for step in self.order["steps"][self.order["steps"].index(first):]:
            if step["state"] == "ok" or self.passed(step) or step["op_id"] in self.skip and step["state"] == "pending":
                continue
            if (step["op_id"] not in bound or step["state"] != "pending" or step["op_id"] in self.wave_solo
                    or step["attempts"] >= MAX_ATTEMPTS or step.get("demolish_approval") or len(ahead) >= WAVE_MAX):
                break
            ahead.append(step)
        if len(ahead) < 2:
            return []
        try:
            self.no_wave = not self.site.capable("buildBatchV1")
        except Halt:  # 读不到能力：由单件那条路照原样报
            self.no_wave = True
        if self.no_wave:
            return []
        wave: list[_Piece] = []
        for step in ahead:
            if wave and (self.spent() or self.sent + len(wave) >= self.max_ops or self.save_due([p.step for p in wave], step)):
                break
            before, found, piece = dict(step["result"]), None, None
            with contextlib.suppress(Halt, KeyError, TypeError, ValueError):  # 前面的先建，轮到它排第一时单件流程会原样报出
                found, piece = self.piece_of(step, before)
            if piece is None or any(self.entangled(piece, other) for other in wave):
                step["result"] = before
                if found == "built" and step is not first:
                    continue
                break
            wave.append(piece)
        if len(wave) == 1:
            wave[0].step["result"] = wave[0].before
        return wave if len(wave) > 1 else []

    def piece_of(self, step: dict[str, Any], before: dict[str, Any]) -> tuple[str | None, _Piece | None]:
        """（现场状态，整波里的这一件）。核对和单件相同；不是待做的、这次发不完的，后一项为 None。"""
        kind = step["expect"]["kind"]
        self.targets, self.unchanged, self.roads, self.more = set(), False, [], False
        if self.waiting_on(step):
            return None, None
        if kind in CHANGE_KINDS:
            return self.change_piece(step, before)
        found = self.site.find(step)
        if found != "missing":
            return found, None
        if _one_sided(step) and step["expect"]["prefab"] not in self.lanes:
            return found, None  # 这种路型本次还没核过多出的车道朝哪边：先单独做一条，朝错了就停在这一条
        self.allow(step)
        resolved = self.resolved(step) if step.get("resolve") else {}
        if self.more or kind == "junction" and not self.junction_dry:
            return found, None
        return found, _Piece(step, before, resolved, self.new_ground(step, resolved), tuple(self.roads), frozenset(self.targets))

    def change_piece(self, step: dict[str, Any], before: dict[str, Any]) -> tuple[str | None, _Piece | None]:
        """删除、改行政区和设置：同 change，发送前读现值。只收一次请求就做完、请求和已批步骤对得上的。"""
        if self.site.covering(step):
            return "built", None
        reading, requests = self.site.prepare(step)
        if not requests:
            return "built", None
        category = self.cooldown_category(step)
        if len(requests) > 1 or category and self.cooling(category):
            return None, None
        self.allow(step)
        bound = next(item for item in self.bridge.plan_batch_scope.steps if item.op_id == step["op_id"])
        route, params = requests[0]
        resolved = {key: value for key, value in params.items() if key in bound.resolve_keys}
        if (route, dict(bridge_guard.query_pairs(params))) != (bound.route, {**dict(bound.params), **dict(bridge_guard.query_pairs(resolved))}):
            return None, None
        removal = step["expect"]["kind"] in ("line_removed", "district_removed")
        if not removal and ("sent_frame" not in step["result"] or "before" not in step["result"]):
            step["result"]["before"] = reading
        return "missing", _Piece(step, before, resolved, reading=reading if removal else None)

    def save_due(self, wave: list[dict[str, Any]], step: dict[str, Any]) -> bool:
        """再收这一座就会跨过该另存进度的地方：一波的设施不超过 FACILITIES_PER_SAVE，本次建成的每满这么多座也要断开。"""
        kind = step["expect"]["kind"]
        placed = sum(s["expect"]["kind"] == "building" and s["state"] == "ok" and s["op_id"] in self.sent_in_run for s in self.order["steps"])
        return (kind in FACILITY_KINDS and sum(s["expect"]["kind"] in FACILITY_KINDS for s in wave) >= FACILITIES_PER_SAVE
                or kind == "building" and placed % FACILITIES_PER_SAVE + sum(s["expect"]["kind"] == "building" for s in wave) >= FACILITIES_PER_SAVE)

    def new_ground(self, step: dict[str, Any], resolved: dict[str, Any]) -> city_plan.Box | None:
        """这一件新占的地，四周各放半格。原地加装和路口不新占地。读不出占地抛 KeyError，那一件走单件。"""
        expect, at, size, turn = step["expect"], None, (0.0, 0.0), 0.0
        if expect["kind"] == "building":
            lot = self.plan["prefabs"][expect["prefab"]]["building"]["lotMeters"]
            at, size, turn = tuple(expect["at"]), (lot["width"], lot["depth"]), float(expect.get("rotation") or 0)
            if "tolerance_m" in expect:  # 岸边设施：朝向和落点由桥按岸线定，取它可能占到的最大范围
                size, turn = (2 * (math.hypot(*size) / 2 + _tolerance(expect)),) * 2, 0.0
        elif expect["kind"] == "transit_stop":
            at = tuple(expect["at"])
        elif expect["kind"] == "building_upgrade" and "offset" in expect:
            at, size = (resolved["x"], resolved["z"]), plan_buildings.catalog()[expect["upgrade"].casefold()]["lot_m"]
            turn = resolved["rotation"]
        return at and city_plan._box(at, turn, size[0] + city_plan.CELL_M, size[1] + city_plan.CELL_M)

    def entangled(self, a: _Piece, b: _Piece) -> bool:
        """两件不能同波：占地挨着、读回时分不清是谁的、装在同一座主体上、共用节点或路段、占地碰到要动的路、改的是同一个对象。

        线路要停的站、走的路，退区拆楼腾出的地，都不和别类的同波。
        """
        one, two = a.step["expect"], b.step["expect"]
        kinds = {one["kind"], two["kind"]}
        places = {WAVE_PLACES.get(kind) for kind in kinds} - {None}
        if places == {"site", "road"}:
            site, road = (a, b) if WAVE_PLACES[one["kind"]] == "site" else (b, a)
            return site.box is not None and any(
                city_plan._segment_gap(site.box, p, q) <= city_plan.ROAD_ACCESS_M + city_plan._half_width(self.plan, leg.get("prefab"))
                for leg in road.roads for line in [city_plan._road_points(leg)] for p, q in zip(line, line[1:]))
        if len(places) > 1 or _subjects(a.step) & _subjects(b.step) or {one.get("setting"), two.get("setting")} == {"tax", "resource_tax"}:
            return True  # 资源税按工业税的差额存，要等税率改完再读现值
        if places == {"road"}:
            same = {road["road"]["index"] for road in a.roads} & {road["road"]["index"] for road in b.roads}
            return bool(same) or kinds != {"junction"} and bool(a.nodes() & b.nodes())
        if kinds == {"building"} and one["prefab"].casefold() == two["prefab"].casefold() and dist(
                tuple(one["at"]), tuple(two["at"])) <= max(BUILDING_NEAR_M, _tolerance(one) + _tolerance(two)):
            return True
        if kinds == {"transit_stop"}:
            return one["type"] == two["type"] and dist(tuple(one["at"]), tuple(two["at"])) <= 2 * STOP_TOLERANCE_M
        if kinds == {"building_upgrade"} and plan_buildings.same_place(one["host"], two["host"]):
            return True
        return a.box is not None and b.box is not None and city_plan._overlaps(a.box, b.box)

    def build_wave(self, wave: list[_Piece]) -> None:
        """一次预演、逐件判断、一次落盘、一次发送、做完逐件读回。过不了的那一件改走单件，它后面的重新收波。"""
        rehearsed = [piece for piece in wave if _rehearsed(piece.step)]
        known, info = self.run_job(rehearsed, preview=True) if rehearsed else ("rows", {"items": []})
        ready = self.judge_wave(wave, info) if known == "rows" else []
        for piece in wave[len(ready):]:
            piece.step["result"] = piece.before
        if known != "rows":  # 没受理、没回音或报告丢了：预演没动现场，这次全部改单件，有问题由单件的预演报
            self.no_wave = True
        elif len(ready) < len(wave):
            self.wave_solo.add(wave[len(ready)].step["op_id"])
        if ready:
            self.send_wave(ready)

    def judge_wave(self, wave: list[_Piece], info: dict[str, Any]) -> list[_Piece]:
        """从头逐件按单件的规矩判断，返回能发的那一段。要先拆楼、要还回去、要请示的都截住，由单件流程办。"""
        rows, ready = {row["id"]: row for row in info["items"]}, []
        for piece in wave:
            step, row = piece.step, rows.get(piece.step["op_id"]) or {}
            body = row.get("body") if isinstance(row.get("body"), dict) else {}
            self.pending, self.targets, allow, doomed = [], set(piece.targets), False, ()
            try:
                if not _rehearsed(step):  # 这类接口没有预演，沿用单件的免预演授权
                    self.unpreviewed(step)
                elif row.get("state") != "ok" or row.get("status") != 200 or body.get("verdict") not in ("pass", "needs_approval"):
                    break
                else:
                    allow, doomed = self.judge(step, _preview_path(step) or step["route"], 200, body), _doomed_entities(body)
                self.check_related_faults(step, road_ids=piece.targets)
            except Halt:
                break
            records, self.pending = self.pending, []
            if allow and not doomed or any(not record.get("removed") for record in records):
                break
            ready.append(piece._replace(allow=allow, demolish=doomed, records=tuple(records)))
        return ready

    def send_wave(self, wave: list[_Piece]) -> tuple[str, dict[str, Any]]:
        steps, job = [piece.step for piece in wave], uuid.uuid4().hex
        for step in steps:
            if step["expect"]["kind"] == "building" and "others" not in step["result"]:
                step["result"]["others"] = self.site.spotted[step["op_id"]]  # 收波时读的，此后只预演过；发出后多出来的那座才是这一步的
        booked: dict[tuple[Any, ...], dict[str, Any]] = {}
        for piece in wave:
            for record in piece.records:  # 两件都挡在同一栋上时只拆一次，记在先做的那件
                booked.setdefault(_record_key(record), {**record, "job": job})
        self.pending = list(booked.values())
        self.note_demolished()
        if "lines_before" not in self.order and any(step["expect"]["kind"] in city_plan.ROADWORK_KINDS for step in steps):
            self.order["lines_before"] = _transit_lines(self.bridge)  # 同 send：换型可能撤掉路边站，收尾核对
        if not self.boot:  # 整波都没有预演：先用新编号问一次，桥回“没有这个编号”时带着 bootId，提交没有回音才分得出没收到和游戏重启
            _, info = self.job_call("GET", bridge_guard.BUILD_BATCH_STATUS_PATH, job, limit=1)
            self.boot = {"bootId": info["bootId"]} if info.get("bootId") else {}
        for piece in wave:
            step = piece.step
            step["result"].pop("response", None)
            if piece.reading is not None:
                step["result"]["removed"] = piece.reading
            entity = {"entity": {key: piece.resolved[key] for key in ("index", "version")}} if step["expect"]["kind"] == "upgrade" else {}
            step["result"].update(job={"id": job, **self.boot, "size": len(wave), **entity}, sent_revision=self.order["revision"],
                                  sent_at=now_iso(), sent_frame=self.clock)
            step.update(state="sent", attempts=step["attempts"] + 1)
        self.save()
        known, info = self.run_job(wave, preview=False, job=job)
        if known == "absent":  # 桥没受理：撤掉发送记录改单件，锁、帧号这类问题由单件流程照原样报
            self.no_wave = True
        self.settle_wave(steps, job, known, info, fresh=True)
        return known, info

    def job_call(self, method: str, path: str, job: str, **query: Any) -> tuple[int | None, dict[str, Any]]:
        try:
            status, body = self.bridge.call(method, path, {"job": job, **query})
        except bridge_guard.BridgeTransportError as exc:
            return None, {"error": exc.code, "detail": str(exc)}
        return status, body if isinstance(body, dict) else {"body": body}

    def run_job(self, wave: list[_Piece], *, preview: bool, job: str | None = None) -> tuple[str, dict[str, Any]]:
        """提交一批并等它停稳。返回 (rows, 逐件报告)、(absent, 原因) 表示桥确认没开始，或 (unclear, 原因)。"""
        job, scope = job or uuid.uuid4().hex, self.bridge.plan_batch_scope
        path = bridge_guard.BUILD_BATCH_PREVIEW_PATH if preview else bridge_guard.BUILD_BATCH_PATH
        items = tuple(piece.item() for piece in wave)
        try:
            try:
                status, body = self.bridge.call("POST", path, {}, body=bridge_guard.build_batch_body(job, self.clock, scope, items), batch=items)
            except bridge_guard.BridgeTransportError:
                status, body = None, None
            except bridge_guard.BridgeGuardError as exc:  # 守卫没有放行，请求没有发出
                return "absent", {"error": exc.code, "detail": str(exc)}
            info = body if isinstance(body, dict) else {}
            if info.get("accepted") is True:
                self.boot = {key: info.get(key) for key in ("bootId", "loadGeneration")}
            elif info.get("accepted") is False or _definite_refusal({"status": status}):
                return "absent", {"status": status, "body": body}
            return self.watch_job(job, self.boot.get("bootId"))
        except BaseException:
            self.call_off(job)  # 中途退出（含强行中断）：锁一放别人就能写，先让桥停下来
            raise

    def watch_job(self, job: str, boot: Any) -> tuple[str, dict[str, Any]]:
        """等这一批停稳。只有桥没重启过又查不到这个编号，才可能是没收到：先取消留下记号，迟到的也不会再做，再按没发出处理。

        boot 为空（第一次提交就没有回音）时一样先取消，但认不出桥有没有重启过，只能报说不清。
        """
        quiet, last, cancelled = 0, None, False
        while True:
            time.sleep(JOB_POLL_S)
            status, info = self.job_call("GET", bridge_guard.BUILD_BATCH_STATUS_PATH, job, limit=bridge_guard.BUILD_BATCH_MAX)
            if status == 200 and info.get("state") in ("done", "stopped", "cancelled"):
                return "rows", info
            if status == 410 or info.get("reportKept") is False:
                return "unclear", info
            if status == 404 and info.get("code") == "BATCH_JOB_UNKNOWN":
                if boot is not None and info.get("bootId") != boot:
                    return "unclear", info
                _, gone = self.job_call("POST", bridge_guard.BUILD_BATCH_CANCEL_PATH, job)
                if gone.get("known") is False and gone.get("bootId") == info.get("bootId"):
                    return "unclear" if boot is None else "absent", info
            now = status, info.get("state"), info.get("finished")
            quiet = 0 if status == 200 and now != last else quiet + (1 if status == 200 else JOB_LOST)
            last = now
            if quiet >= JOB_QUIET:
                if cancelled:
                    return "unclear", info
                self.job_call("POST", bridge_guard.BUILD_BATCH_CANCEL_PATH, job)
                quiet, cancelled = 0, True

    def call_off(self, job: str) -> None:
        """取消在途的批次并等它停稳。联系不上就算了：步骤留着已发送的记录，下次先查这一批再说。"""
        with contextlib.suppress(bridge_guard.BridgeGuardError):
            self.job_call("POST", bridge_guard.BUILD_BATCH_CANCEL_PATH, job)
            quiet = 0
            while quiet < JOB_QUIET:
                status, info = self.job_call("GET", bridge_guard.BUILD_BATCH_STATUS_PATH, job, limit=1)
                if info.get("state") not in ("queued", "running") and status in (200, 404, 410):
                    return
                quiet += 1 if status == 200 else JOB_LOST
                time.sleep(JOB_POLL_S)

    def settle_job(self, step: dict[str, Any]) -> None:
        """上次整波发出后没记完账：先问桥那一批做到哪，再读回。桥确认没开始的退回待办，别的绝不重发。"""
        job = step["result"]["job"]
        batch = [s for s in self.order["steps"] if s["state"] in ("sent", "unknown") and (s["result"].get("job") or {}).get("id") == job["id"]]
        try:
            known, info = self.watch_job(job["id"], job.get("bootId"))
        except BaseException:
            self.call_off(job["id"])  # 同 run_job：上次那一批可能还在做，先停稳再放锁
            raise
        self.settle_wave(batch, job["id"], known, info, fresh=False)

    def settle_wave(self, batch: list[dict[str, Any]], job: str, known: str, info: dict[str, Any], *, fresh: bool) -> None:
        """按桥的逐件回执和现场读回逐步记账，一次落盘。判定沿用单件的 settle；整波都记完，才照次序报第一件没成的。"""
        rows = {row["id"]: row for row in info["items"]} if known == "rows" else {}
        for step in batch:
            if step["expect"]["kind"] == "terrain" and (mine := [row for op, row in rows.items() if op.startswith(step["op_id"] + "/")]):
                worst = next((row for row in mine if row["state"] != "ok"), mine[-1])  # 一步分成几件，看第一件没成的
                rows[step["op_id"]] = mine[0] if worst["state"] == "not_started" else worst  # 前面几件刷过的，照刷了一部分读回
        back, bad, built, idle = set(), [], [], None
        self.together = []
        try:
            for step in batch:
                op, row = step["op_id"], rows.get(step["op_id"]) or {}
                late = row.get("lateReply") or {}
                status, body = row.get("status", late.get("status")), row.get("body", late.get("body"))
                error = body.get("error") if isinstance(body, dict) else None
                # 拆除清单对不上，或现场认好的实体号已经没有了：什么都没动，改单件重新认、重新预演。
                changed = row.get("state") == "refused" and (error in ("would_demolish", "demolish_changed") or status == 404 and bool(step.get("resolve")))
                if known == "absent" or row.get("state") == "not_started" or changed:
                    back.add(op)
                    self.not_sent(step)
                    if not step["attempts"] and not step.get("was_sent"):
                        step["result"].pop("others", None)  # 从没发出过：下次发送前重读附近的同名建筑，不沿用这一波的旧读数
                    if changed:
                        self.wave_solo.add(op)
                    continue
                step["result"]["response"] = ({"status": status, "body": body} if status is not None else
                                              {"error": row.get("code") or info.get("code") or info.get("error") or "NO_ANSWER"})
                if fresh:
                    self.sent += step["expect"]["kind"] != "terrain" or op not in self.sent_in_run  # 地形一处刷几轮只算一次额度
                    self.sent_in_run.add(op)
                if idle is None:
                    with contextlib.suppress(Halt):
                        idle = self.tools_idle()
                try:
                    confirmed = type(status) is int and 200 <= status < 300
                    if step["expect"]["kind"] == "upgrade" and type(status) is int:
                        confirmed = self.upgrade_receipt(step, step["result"]["job"]["entity"], status, body)
                    if self.settle(step, confirmed, idle):
                        built.append(step)
                except Halt as halt:
                    bad.append((step, halt))
            # 没做的那几件，发送前记的拆除账一并撤掉。
            gone = [r for r in self.order.get("removed", []) if r.get("job") == job and r["op"] in back]
            if gone:
                self.order["removed"] = [r for r in self.order["removed"] if r not in gone]
                self.demolished = [r for r in self.demolished if r not in gone]
            for record in self.order.get("removed", []):
                if record.get("job") == job:
                    del record["job"]
        finally:
            done, self.together = self.together, None
            self.save()
        for step in done:
            self.after_confirmed(step)
        for step in built:
            if step["expect"]["kind"] in CHANGE_KINDS:
                self.note_intervention(step)
        bad = [(step, halt) for step, halt in bad if step["op_id"] in self.chosen]  # 续办时别的步骤轮到自己再报
        if bad:
            self.at, halt = bad[0][0]["op_id"], bad[0][1]
            if isinstance(halt.reason, dict) and bad != [(batch[0], halt)]:  # 停的不是这一波第一件时，也要写明是哪一件
                halt.reason = {**halt.reason, "by_step": {
                    step["op_id"]: other.reason.get("found") if isinstance(other.reason, dict) else other.code for step, other in bad}}
            raise halt

    # ---- 地形整平

    def level(self, step: dict[str, Any]) -> None:
        """单独成批：刷一轮、读回，没到容差再刷。每轮正文相同，都把框内刷向同一个目标，多刷一遍不会刷过头。"""
        if step["state"] == "failed":
            raise Halt("STEP_FAILED", {"attempts": step["attempts"], **step["result"]})
        if self.site.find(step) == "built":
            return self.done(step)
        self.allow(step)
        if not self.site.capable("buildBatchV1") or self.site.ping.get("terraformEnabled") is not True:
            raise Halt("BRIDGE_UNSUPPORTED", f"现装桥没有整批施工能力，或没有打开地形写入（settings.json 的 terraformEnabled），{step['op_id']} "
                                             "没有整平；别的工程照做")
        survey, piece = self.survey(step), _Piece(step, dict(step["result"]), {})
        found, seen = {key: survey[key] for key in ("fill_m3", "cut_m3", "worst_m")}, step["result"].setdefault("ground_before", [])
        if found not in seen:  # 每次动手前的地面都记：中途存的档也要认得出
            seen.append(found)
        known, info = self.run_job([piece], preview=True)
        if known != "rows":
            raise Halt("PREVIEW_FAILED", {"op": step["op_id"], "known": known, **info})
        if bad := next((row for row in info["items"] if row["state"] != "ok"), None):
            raise Halt("BRIDGE_UNSUPPORTED" if bad.get("status") == 403 else "PREVIEW_BLOCKED", {"op": step["op_id"], **bad})
        step["result"].update(preview=survey, without_preview="市长按编号批准（批准文件的 t0）；游戏没有地形预演")
        while step["state"] != "ok":
            if time.monotonic() >= self.deadline:
                raise Halt("LIMIT_REACHED", "本次时限已到，再次运行会接着刷")
            self.check_clock()
            self.check_related_faults(step)
            known, info = self.send_wave([piece])
            if known == "absent":  # 桥没受理，已退回待办
                self.check_clock()
                raise Halt("REQUEST_REFUSED", {"op": step["op_id"], **info})

    def survey(self, step: dict[str, Any]) -> dict[str, Any]:
        """整平前读一遍现场：挖填多少、影响范围里有什么。只给人看，不拦；这不是游戏的原生预演。"""
        expect = step["expect"]
        gaps, wet = self.site.ground(expect)
        x0, z0, x1, z1 = expect["rect"]
        area = _brushed(step)
        out = {"native": False, "note": "不是游戏原生预演：桥只核了参数和刷点范围。没有撤销，只能读回基准档",
               "affected": [round(v, 2) for v in area], **_earthwork(expect, gaps), "wet_cells": wet}
        try:
            nets = [road for road in self.site.graph([area[:2], area[2:]])["roads"] if any(
                city_plan._hits_rect(a, b, area) for line in [city_plan._road_points(road)] for a, b in zip(line, line[1:]))]
            near = self.bridge.read("/city/buildings/near", x=(x0 + x1) / 2, z=(z0 + z1) / 2, limit=300,
                                    radius=math.ceil(math.dist(area[:2], area[2:]) / 2 + ZONE_LOT_REACH_M))["buildings"]
        except Halt as halt:
            return {**out, "unread": f"影响范围里有什么没读到：{halt.code}"}
        for name, found in (("nets", nets), ("buildings", [b for b in near if any(_inside(*p, area) for p in _lot_cells(b))])):
            out[name] = dict(Counter(str(item.get("prefab")) for item in found).most_common(20))
        return out

    def tools_idle(self) -> bool:
        """空闲时返回 True。请求按先后处理，所以能读到状态就说明之前的写请求已经离开队列。"""
        for attempt in range(TOOL_WAIT_TRIES):
            if attempt:
                time.sleep(TOOL_WAIT_S)
            tools = self.bridge.read("/build/tools/status").get("tools")
            if isinstance(tools, list) and tools and all(tool.get("stage") == "Idle" for tool in tools):
                return True
        return False

    def settle(self, step: dict[str, Any], confirmed: bool, idle: bool | None = None) -> bool:
        """判定已发出的一步：建成返回 True，确认没建返回 False，说不清就停工。idle 是整波已经读过的工具状态。"""
        try:
            found = self.site.find(step) if (self.tools_idle() if idle is None else idle) else None
            why: Any = "桥工具一直没有空闲，或回读认不出这一步"
        except Halt as halt:
            found, why = None, {"code": halt.code, "reason": halt.reason}
        if found is None:
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"why": why, "response": step["result"].get("response")})
        if found == "built":
            self.done(step)
            return True
        # 划区请求桥回过成功、工具已空闲、现场也读得出：没划上就是没生效，不算结果未定。
        confirmed = confirmed or step["expect"]["kind"] == "zone" and _acknowledged(step)
        if not confirmed and not _definite_refusal(step["result"].get("response")):
            step["state"] = "unknown"
            self.save()
            raise Halt("STEP_UNKNOWN", {"found": found, "response": step["result"].get("response")})
        if found == "partial" and confirmed:  # 成功且现场可核后，只办尚未做的对象
            parts = step["result"]["parts"] = step["result"].get("parts", 0) + 1
            step.update(state="pending", was_sent=True)
            if confirmed:
                step["attempts"] = 0
            if parts >= TERRAIN_ROUNDS if step["expect"]["kind"] == "terrain" else parts > PARTS_MAX:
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
        step["state"] = "failed"
        self.save()
        raise Halt("REQUEST_REFUSED", {"found": found, "response": step["result"].get("response")})

    def grow(self, step: dict[str, Any]) -> None:
        """推进模拟，每段不超过 1 游戏小时，段间读停手线。目标帧落盘，续办只补剩下的时间。"""
        result = step["result"]
        _require_restored(self.site, self.order)
        if "target_frame" not in result:
            frame = _game_state(self.bridge, self.order)["simulation"]["frameIndex"]
            result.update(start_frame=frame, sent_revision=self.order["revision"], sent_at=now_iso(),
                          target_frame=frame + int(step["params"]["hours"] * FRAMES_PER_HOUR))
            step["state"] = "sent"
            self.save()
        lines = _stop_lines(self.plan, self.order["phase"], step.get("stop_lines"), jam_tolerance.of_order(self.order))

        def watch() -> list[str]:
            reading = {**_city_readings(self.bridge), "frame": _game_state(self.bridge, self.order)["simulation"]["frameIndex"]}
            base = _growth_base(self.order, "growth_base", reading, own=self.order.get("growth_own"))
            result["readings"] = [*result.get("readings", []), {k: v for k, v in reading.items() if k != "queues"}][-100:]
            found = _breaches(reading, base, lines, self.order.setdefault("bottleneck_streak", []))
            self.save()
            return found

        finished, reasons = _advance(self.bridge, self.order, result, GROWTH_SEGMENT_H, self.spent, watch, self.sim_params,
                                     on_authorized_stop=self.on_authorized_stop)
        if finished:
            self.clock = _game_state(self.bridge, self.order)["simulation"]["frameIndex"]
            self.done(step)
        if reasons:
            raise Halt("STOP_LINE", {"reasons": reasons, "stop_lines": lines, "last": result["readings"][-1], "message": (
                "触到停手线，模拟已暂停。" + ("本步时间已走完" if finished else "本步没走完；处理掉原因后再次运行才会继续"))})


def _doomed_entities(body: dict[str, Any]) -> tuple[tuple[int, int], ...]:
    """预演列出的全部要拆的实体，正式施工时交给桥再核一次。口径同桥的 RefuseUnlisted，切开、换型重建的道路不算。"""
    sorted_out = body.get("demolition") or {}
    items = ([*(sorted_out.get("target") or []), *(sorted_out.get("collateral") or [])] if "collateral" in sorted_out else
             [*((body.get("willDemolish") or {}).get("items") or []), *((body.get("result") or {}).get("deleted") or [])])
    found = {(item.get("index"), item.get("version")) for item in items if item is not None}
    if any(type(n) is not int for entity in found for n in entity):
        raise Halt("DEMOLISH_UNREADABLE", {"items": items, "message": "读不出要拆的是哪个实体"})
    if sorted_out.get("truncated") or sorted_out.get("collateralCount", 0) > len(items) or len(found) > bridge_guard.BUILD_BATCH_DEMOLISH_MAX:
        raise Halt("DEMOLISH_TRUNCATED", {"demolition": sorted_out, "message": "要拆的对象超过回执能列出的上限"})
    return tuple(sorted(found))


def _one_sided(step: dict[str, Any]) -> bool:
    """两个方向车道数不同的路：建成后要核多出的车道朝哪边。"""
    expect = step["expect"]
    return bool(expect.get("toward")) or expect["kind"] == "approach" or (
        expect["kind"] == "roadwork_replace" and expect["prefab"] in city_plan.ASYM)


def _brushed(step: dict[str, Any]) -> tuple[float, float, float, float]:
    """地形整平刷得到的范围：框往外半个刷径。"""
    (x0, z0, x1, z1), reach = step["expect"]["rect"], step["params"]["size"] / 2
    return x0 - reach, z0 - reach, x1 + reach, z1 + reach


def _rehearsed(step: dict[str, Any]) -> bool:
    """整批预演里有没有这一步：路口的预演在原端点上，别的看有没有单独的预演路由。"""
    return step["expect"]["kind"] == "junction" or _preview_path(step) is not None


def _subjects(step: dict[str, Any]) -> set[tuple[Any, ...]]:
    """删除、改线路、改行政区和设置动的是哪个对象；同一个对象的两步不同波。"""
    expect = step["expect"]
    kind = expect["kind"]
    if WAVE_PLACES.get(kind) == "line":
        return {("line", expect["type"], expect["name"])}
    if kind == "setting":
        return {(expect["setting"], expect["key"].casefold())}
    if kind.startswith("district"):
        names = expect.get("names") or [expect[key] for key in ("existing", "name") if key in expect and kind != "district_policy"]
        return {("district", step["source"]), *(("district name", name) for name in names)}
    return set()


def mayor_holds(plan: dict[str, Any], order: dict[str, Any], approved: Any) -> dict[str, str]:
    """扣着等市长的项目编号 → 等市长定什么：会诊记录里扣的，和还没按编号批准的地形整平。"""
    return {**city_plan.unapproved_terrains(plan, approved, order["phase"]),
            **consultation.active_holds(plan, order["plan"], order["phase"], approved)}


def plain_facility(step: dict[str, Any]) -> bool:
    """普通设施：点名施工时不等全城体检，仍按已批工单和设施预演办理。"""
    return step["route"] in ("/build/place", "/build/place/shoreline") and step["expect"]["kind"] == "building"


def _zone_rows(body: Any, batch: list[dict[str, Any]]) -> dict[str, dict[str, Any]] | None:
    """整批划区回执里每框自己的那一行；和发出的框对不上时返回 None。"""
    rows = body.get("rects") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None
    found = {row.get("op"): row for row in rows}
    return found if len(rows) == len(batch) and found.keys() == {step["op_id"] for step in batch} else None


def _preview_cleared(body: Any) -> bool:
    if not isinstance(body, dict) or body.get("applied") is not False:
        return False
    unchanged = body.get("unchanged")
    if not isinstance(unchanged, dict):
        return False
    residue = unchanged.get("residue")
    return (unchanged.get("status") == "PASS" and unchanged.get("changed") == [] and isinstance(residue, dict)
            and all(type(residue.get(field)) is int and residue[field] == 0
                    for field in ("definitions", "temp", "errorMarkers")))


def _nothing_to_zone(reason: Any) -> bool:
    """划区预演正常跑完、现场没有残留，只是这一框一格都不会变：没有可划的格子，或已经是这个分区。"""
    body = reason.get("body") if isinstance(reason, dict) and reason.get("status") == 200 else None
    return (isinstance(body, dict) and body.get("verdict") == "nothing_generated" and body.get("errorCount") == 0
            and isinstance(body.get("zoning"), dict) and body["zoning"].get("changedCells") == 0 and _preview_cleared(body))


def _skippable(halt: Halt, kind: str) -> bool:
    """这个停工能不能记下跳过。预演没回音、回执缺内容、回读对不上的道路和建筑都不行。"""
    if kind == "tiles":  # 地买不到，后面的东西会落在未购地块上
        return False
    if halt.code == "PREVIEW_FAILED":
        reason = halt.reason
        if kind == "zone" and _nothing_to_zone(reason):
            return True
        if not isinstance(reason, dict) or type(status := reason.get("status")) is not int or not 400 <= status < 500:
            return False
        body = reason.get("body")
        if reason.get("error") or (body is not None and not isinstance(body, dict)):
            return False
        info = body or {}
        error = info.get("error")
        if (str(error or "").startswith("preview_interrupted")
                or any(key in info and info[key] is not False
                       for key in ("applied", "cleanupPending", "cleanupNeedsReload", "fenced"))
                or ("cleanup_verified" in info and info["cleanup_verified"] is not True)):
            return False
        if "residue" in info:
            residue = info["residue"]
            if not isinstance(residue, dict) or any(type(residue.get(key)) is not int or residue[key] != 0
                    for key in ("definitions", "temp", "errorMarkers")):
                return False
        if "unchanged" in info or info.get("preview") is True or info.get("started") is True:
            return _preview_cleared(info)
        if status == 404:
            return True  # 原生预演在载入资产、实体或路由时返回，此时没有启动工具。
        # 原岸线入口在构建/预演前计算岸线；这两个原生 409 发生在创建任何对象之前。
        if status == 409 and reason.get("path") == "/build/preview/place/shoreline":
            return isinstance(error, str) and (
                error == "could not work out which way the shore faces here; move the point along the coast"
                or error.startswith("no shoreline within ")
                and error.endswith(": both water and land must be in range; pick a point on the water's edge"))
        return False
    if halt.code == "READBACK_MISMATCH":
        return kind == "zone"
    return halt.code in SKIP_CODES or halt.code.startswith("TIA_") or halt.code.endswith("_APPROVAL_REQUIRED")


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
    # 换过载入并重编以后，主城上次没定的交通写入不会还在进行。
    unsettled = [step["op_id"] for step in order["steps"] if step["state"] in ("sent", "unknown", "failed") and step["op_id"] != growing
                 and not _traffic_stale(step, _compiled_load(order)[0])]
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
               hours: Callable[[], float] = lambda: sim_hold.RUN_ON_H) -> dict[str, Any]:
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
                return {"released": True, **hold.release(hours())}
        # 别人取消了暂停、或推进中途读写失败时游戏可能还在跑。SIM_HELD 不动：本段的停止帧要等解除后走完。
        return {"released": False, "why": why, **(_forced_note(hold.pause()) if code != "SIM_HELD" else {})}
    except (sim_hold.HoldError, Halt, bridge_guard.BridgeGuardError) as exc:
        return {"released": False, "why": "放开条件没读成，或放开、暂停的指令没有确认", "error": str(exc)}


def _half_grown(job: _Run) -> dict[str, Any] | None:
    """额度用完时正停在走到一半的那个推进步骤。"""
    return next((s for s in job.order["steps"] if s["op_id"] == job.at and s["expect"]["kind"] == "sim" and s["state"] == "sent"), None)


def _segment_left(clock: dict[str, Any], bridge: _Bridge, order: dict[str, Any]) -> float:
    """推进到一半放开时最多走一段，也不越过目标帧；下次续办先停下读停手线再接着走。"""
    left = clock["target_frame"] - _game_state(bridge, order)["simulation"]["frameIndex"]
    return round(max(0.1, min(left / FRAMES_PER_HOUR, GROWTH_SEGMENT_H)), 3)


def _close_run(hold: sim_hold.Hold, job: _Run | None, code: str) -> dict[str, Any]:
    if job:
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
        back = hold.restore()
        if back["paused"]:
            return {"released": False, "why": back.get("note") or "发了恢复指令，游戏仍停着", **back,
                    **_forced_note(hold.simulation())}
    except (Halt, sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
        return {"released": False, "why": "恢复原状的指令没有确认", "error": str(exc)}
    return {"released": True, **back}


class _Ready(NamedTuple):
    summary: dict[str, Any]  # 体检摘要
    frame: int
    plan: dict[str, Any]
    registered: bool  # 基准档已在回滚台账登记，可以用脚本读回
    held: dict[str, str]  # 项目编号 → 等市长定什么
    scene: tuple[Any, ...] | None = None
    traffic_scene: str | None = None
    traffic_runtime_profile: str | None = None
    traffic_isolation_mode: str | None = None


def _check_baseline(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]]) -> None:
    """同名旧档或别的城市的档不能当回滚基准。"""
    named = [save for save in saves if save.get("name") == baseline]
    if not named:
        raise Halt("BASELINE_NOT_FOUND", f"存档列表里没有 {baseline}；请暂停游戏，用 rollback_slots.py save 存基准档，再以它给出的槽名运行")
    since = order.get("baseline_not_before", order["compiled_at"])
    for save in named:
        # C# 的 "o" 格式有 7 位小数。
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(save.get("lastModified")))
        try:
            fresh = datetime.fromisoformat(text).astimezone() >= datetime.fromisoformat(since)
        except ValueError:
            fresh = False
        if fresh and order["city_name"] in (None, save.get("cityName")):
            return
    raise Halt("BASELINE_STALE", {"required": {"cityName": order["city_name"], "saved_after": since}, "found": named,
                                  "message": f"{baseline} 不是本城在本批首次编单之后保存的档；请暂停游戏，用 rollback_slots.py save 重新存，再以它给出的槽名运行"})


def _check_registered(order: dict[str, Any], baseline: str, saves: list[dict[str, Any]], lock_path: str,
                      session: dict[str, Any], *, traffic_test: bool = False) -> None:
    """只看城名和时间会放过同名的另一座城市、别的工单的基准，也看不出这个槽后来被快速存档盖过。"""
    try:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(lock_path, traffic_test=traffic_test)) or {"slots": {}}
    except work_order_lock.LockError as exc:
        raise Halt("BASELINE_NOT_REGISTERED", str(exc)) from exc
    slot = ledger["slots"].get(baseline, {})
    same_session = (traffic_execute.same_native_guid(slot.get("session_guid"), session.get("sessionGuid"))
                    if traffic_test else slot.get("session_guid") == session.get("sessionGuid"))
    if (not same_session or slot.get("abandoned") is True
            or slot.get("run_id", order["run_id"]) != order["run_id"]
            or any(slot.get(key) != order[key] for key in ("save_id", "synthetic", "wo_id", "revision"))
            or not any(
            save.get("name") == baseline and save.get("local") is True and save.get("lastModified") == slot.get("saved_at")
            and (not traffic_test or traffic_execute.same_native_guid(save.get("checkpointGuid"), slot.get("checkpoint_guid")))
            for save in saves)):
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
    steps = {step["op_id"]: step for step in order["steps"]}
    bad = sorted(op for op in skip if op not in steps or steps[op]["state"] != "pending" or op in needed or not (
        steps[op]["route"] == "/build/zone"
        or steps[op]["route"] in PLACE_ROUTES and steps[op]["expect"]["kind"] in ("building", "transit_stop")))
    if bad:
        raise Halt("SKIP_INVALID", f"这些步骤不能跳过：{', '.join(bad)}。只有尚未发出、没有线路依赖的划区和设施步骤可以点名跳过")


def _check_snapshot_age(order: dict[str, Any], frame: int) -> None:
    """保留旧档识别。模拟自然运行的时长不作为施工门槛。"""
    if type(taken := order.get("snapshot_frame")) is int and frame < taken:
        raise Halt("SAVE_ROLLED_BACK", "游戏帧号比编工单用的快照还小。请先用 verify 核对，再按原回档流程重编")


def _fixed_steps(order: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    fixed = _plan_steps(plan, order["phase"])
    if (order["plan_sha256"] != city_plan.plan_sha256(plan) or len(fixed) != len(order["steps"])
            or any(ours.get(key) != value for ours, theirs in zip(order["steps"], fixed) for key, value in theirs.items())):
        raise Halt("WORK_ORDER_STALE", "工单步骤与批准的方案不一致，须重新 compile")
    return fixed


def _traffic_lock_scope(order: dict[str, Any], lock: dict[str, Any], selected: list[dict[str, Any]]) -> bool:
    isolated = any(step["expect"].get("isolated_test") is True for step in selected)
    traffic_test = isolated and ((order.get("construction_snapshot") or {}).get("traffic_isolation_mode")
                                 == traffic_execute.SAME_ROOT_ISOLATION)
    if traffic_test != (lock.get("traffic_test") is True):
        raise Halt("TRAFFIC_LOCK_SCOPE_MISMATCH", "the work order and writer lock have different physical rollback scopes")
    return traffic_test


def _preflight(order: dict[str, Any], bridge: _Bridge, baseline: str, skip: set[str] = frozenset(),
               hold: sim_hold.Hold | None = None, *, single_facility: bool = False,
               zone_steps: frozenset[str] = frozenset(), traffic_steps: frozenset[str] = frozenset(),
               chosen: frozenset[str] = frozenset()) -> _Ready:
    """开工前逐项核对，缺一即停。先查离线项，都通过才访问游戏；给了 hold（短暂停）就在这时自己停下。"""
    plan = city_plan.load_plan(order["plan"])
    approval = Path(order["approval"])
    approved = load_json(str(approval)) if approval.is_file() else None
    refused = city_plan.check_approval(plan, approved, order["phase"])
    if refused:
        raise Halt(*refused.split(": ", 1))
    if wrong := jam_tolerance.read(approved)[1]:  # 写错了不能悄悄当没写
        raise Halt("JAM_TOLERANCE_INVALID", "批准文件的 jam_tolerance：" + "；".join(wrong))
    try:
        held = mayor_holds(plan, order, approved)
    except (OSError, ValueError) as exc:  # 记录读不懂就不知道该扣什么，不开工
        raise Halt("HOLD_UNREADABLE", str(exc)) from exc
    fixed = _fixed_steps(order, plan)
    lock = _check_lock(order, bridge)
    compiled_mode = (order.get("construction_snapshot") or {}).get("traffic_isolation_mode")
    selected = [step for step in fixed if step["op_id"] in traffic_steps and step["op_id"] not in skip]
    traffic_test = _traffic_lock_scope(order, lock, selected)
    audit_path = (work_order_lock.traffic_root(lock["lock_path"]) / "snapshot" / "audit_summary.json") if traffic_test else None
    summary = {} if single_facility else _audit_summary(order, audit_path) if traffic_test else _audit_summary(order)
    if not single_facility and (blocked := _scope_block(summary, {})):
        raise Halt(*blocked)
    if single_facility:
        try:
            summary = _audit_summary(order)
        except Halt:
            pass  # 已有点名入口继续允许没有这份综合体检。
    slot_pattern = TRAFFIC_BASELINE_SLOT if traffic_test else BASELINE_SLOT
    if not slot_pattern.fullmatch(baseline):
        raise Halt("BASELINE_INVALID", f"Expected a baseline in {slot_pattern.pattern}")
    def bound_state() -> dict[str, Any]:
        current = _game_state(bridge, order)
        session = current.get("session") or {}
        mode = session.get("trafficIsolationMode")
        if ((mode == traffic_execute.SAME_ROOT_ISOLATION) != traffic_test or traffic_test and mode != compiled_mode
                or any(traffic_execute.foreign_profile(step["expect"], session.get("trafficRuntimeProfile")) for step in selected)):
            raise Halt("TRAFFIC_TEST_SCOPE_ACTIVE", traffic_execute.WRONG_BRIDGE if any(step["expect"].get("live_city") is True for step in selected)
                       else "the live process and work order have different traffic test scopes")
        return current

    if hold:
        if type(order.get("snapshot_frame")) is not int:
            raise Halt("WORK_ORDER_STALE", "工单没有记快照帧号（旧版工单，或快照里没有 state.simulation），"
                                           "短暂停须重新采集、体检并 compile")
        hold.read_state = bound_state
        hold.pause()

    state = hold.state if hold else bound_state()
    sim = state["simulation"]
    growing = next((s for s in order["steps"] if s["state"] != "ok" and s["op_id"] not in skip), {}).get("route") == "/sim/run"
    if sim["paused"] is not True and not growing:
        raise Halt("GAME_NOT_PAUSED", "须先暂停游戏再施工")
    saves = bridge.read("/game/saves")["saves"]
    _check_baseline(order, baseline, saves)
    if state.get("session"):
        _check_registered(order, baseline, saves, lock["lock_path"], state["session"], traffic_test=traffic_test)
    _check_snapshot_age(order, sim["frameIndex"])
    if zone_steps:
        bridge.plan_zone_scope = bridge_guard._plan_zone_scope(lock, fixed, zone_steps, bridge.token)
    if traffic_steps:
        bridge.plan_traffic_scope = bridge_guard._plan_traffic_scope(lock, fixed, traffic_steps, bridge.token)
    unnamed = city_plan.unapproved_terrains(plan, approved, order["phase"])  # 没按编号批准的地形整平连绑定都不生成
    bridge.plan_batch_scope = bridge_guard._plan_batch_scope(
        lock, fixed, chosen - {step["op_id"] for step in fixed if step["source"] in unnamed}, bridge.token)
    session = state.get("session") or {}
    return _Ready(summary, sim["frameIndex"], plan, bool(session), held, _native_scene(state),
                  session.get("nextTrafficScene"), session.get("trafficRuntimeProfile"), session.get("trafficIsolationMode"))


def run(wo_path: str | Path, lock_token: str, baseline: str, *, max_ops: int = 40, max_seconds: float = 90.0,
        without_preview: str | None = None, tia_receipt: Any = None, gap_fill_approval: Any = None, no_batch: bool = False,
        skip: Iterable[str] = (), skip_reason: str | None = None, brief: bool = False, zone_anyway: str | None = None,
        keep_going: bool = False, wanted: Callable[[dict[str, Any]], bool] | None = None, bottlenecks_max: int = 0,
        sim_params: dict[str, Any] | None = None, settle: bool = True,
        transport: Callable[..., Any] | None = None,
        after_confirmed: Callable[[dict[str, Any]], None] | None = None,
        on_authorized_stop: Callable[[dict[str, Any]], None] | None = None, tia_known_jam: Any = None) -> dict[str, Any]:
    """keep_going、wanted、sim_params、bottlenecks_max 供 build_campaign.py 连续施工：没建成且现场没变的步骤记 result.blocked
    后继续；wanted 返回假的步骤这次不做；sim_params 并进推进模拟的请求；原批准中的堵点和放量条件仍适用；
    settle 为假时人口上限的起点由连续施工自己定（settle_growth）。
    wanted 点名的全是普通设施、额度等于件数且不连续施工时，这几件的发送独立于全城体检；仍按已批工单与设施预演办理。
    """
    path = Path(wo_path)
    order = load_json(str(path))
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    hold = sim_hold.Hold(bridge.call, read_state=lambda: _game_state(bridge, order)) if brief else None
    job = None
    try:
        if order["synthetic"] and transport is None:
            raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能对着真实游戏施工")
        skip = set(skip)
        chosen = [step for step in order["steps"] if wanted is None or wanted(step)]
        zone_steps = frozenset(step["op_id"] for step in chosen if bridge_guard._plan_zone_step(step))
        single_facility = (wanted is not None and not keep_going and bool(chosen) and max_ops == len(chosen)
                           and all(map(plain_facility, chosen)))
        # 高层办公和住宅只免 build_allowed，体检的采集和身份照旧核，不走点名划区的捷径。
        point_zone = (wanted is not None and not keep_going and bool(chosen) and len(zone_steps) == len(chosen)
                      and not any(map(bridge_guard._audited_zone_step, chosen)))
        if wanted is not None:
            chosen_ids = frozenset(step["op_id"] for step in chosen)
            wanted = lambda step: step["op_id"] in chosen_ids
        local = single_facility or point_zone
        traffic_steps = frozenset(step["op_id"] for step in chosen if step["expect"]["kind"] == traffic_execute.KIND)
        ready = _preflight(order, bridge, baseline, skip, hold, single_facility=local, zone_steps=zone_steps,
                           traffic_steps=traffic_steps, chosen=frozenset(step["op_id"] for step in chosen))
        _check_skip(order, ready.plan, skip, skip_reason)
        job = _Run(path, order, bridge, ready, max_ops=max_ops, max_seconds=max_seconds,
                   without_preview=without_preview if _text(without_preview) else None, receipt=tia_receipt,
                   gap_approval=gap_fill_approval, no_batch=no_batch, skip=skip, skip_reason=skip_reason, hold=hold,
                   zone_anyway=zone_anyway if _text(zone_anyway) else None, bottlenecks_max=bottlenecks_max,
                   keep_going=keep_going, wanted=wanted,
                   sim_params=sim_params, settle=settle, single_facility=local, after_confirmed=after_confirmed,
                   on_authorized_stop=on_authorized_stop, known_jam=tia_known_jam)
        job.go()
        stop = {"code": "PHASE_DONE",
                "reason": "除点名跳过的步骤外，本期步骤全部完成" if job.skipped else "本期步骤全部完成"}
        # 连续施工会记下没建成的、略过这次不做的，这种工单不能写成完工。
        if (keep_going or wanted) and (left := [s for s in order["steps"] if s["state"] != "ok" and s["op_id"] not in job.skipped]):
            codes = Counter(s["result"]["blocked"]["code"] for s in left if "blocked" in s["result"])
            stop = {"code": "PHASE_PARTIAL", "reason": f"本期还有 {len(left)} 步没建成："
                    f"跳过 {sum(codes.values())} 步{dict(codes) if codes else ''}，这次不做 {len(left) - sum(codes.values())} 步"}
    except Halt as halt:
        stop = {"code": halt.code, "reason": halt.reason}
        if halt.code in ("STEP_FAILED", "READBACK_MISMATCH", "RETRY_LIMIT") and ready.registered:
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
    ended = stop["code"]
    if ended == "PHASE_DONE" and (left := [step["op_id"] for step in order["steps"] if step["expect"].get("live_city") is True
                                           and step["state"] != "ok" and step["op_id"] not in job.skipped
                                           and blocked.get(step["op_id"]) in TRAFFIC_NOT_WRITTEN]):
        stop = {"code": "PHASE_PARTIAL", "reason": f"交通步骤 {'、'.join(left)} 没有做成，原因见 traffic_notes；{stop['reason']}"}
    # 后面的步骤都照常做完了，游戏放不放开仍按整期做完办。
    held = {"simulation": {**_close_run(hold, job, ended), "paused_seconds": hold.seconds()}} if hold else {}
    if job:
        order["last_stop"] = {**stop, **held, "op_id": job.at, "at": now_iso()}
        job.save()
    return {"ok": stop["code"] in ("PHASE_DONE", "LIMIT_REACHED"), "wo_id": order["wo_id"], **stop,
            "op_id": job and job.at, "sent": job.sent if job else 0, "states": _states(order),
            "skipped": job.skipped if job else [], **held,
            **({"interventions": job.interventions} if job and job.interventions else {}),
            **({"blocked": blocked} if keep_going or blocked else {}),
            **({"traffic_notes": notes} if (notes := {step["op_id"]: step["result"]["blocked"]["reason"] for step in order["steps"]
                                                      if step["op_id"] in blocked and step["expect"].get("live_city") is True}) else {}),
            **({"mayor_hold": dict(waiting)} if waiting else {}),
            **({"city_audit": {key: job.summary[key] for key in ("build_allowed", "build_blockers", "health_blockers",
                "unobservable_blocking", "manual_clearance_errors") if key in job.summary}} if job and job.summary else {}),
            **({"fault_evidence": {"same_scene_snapshot": job.snapshot_faults is not None,
                                  "read_during_order": job.traffic is not None}} if job else {}),
            **(growth_note(order, job.plan) if job else {}),
            "demolished": _demolished_brief(job.demolished, job.zoned) if job else [],
            **({"zoned_over": {step["op_id"]: _zoned_note(step["result"]["zoned_over"]) for step in job.zoned}}
               if job and job.zoned else {}),
            **({"seaway_ends": ends} if (ends := {step["op_id"]: step["result"]["seaway_ends"] for step in order["steps"]
                                                  if step["result"].get("seaway_ends")}) else {}),
            **({"terrain": ground} if (ground := {step["op_id"]: {**step["result"]["preview"], "after": step["result"]["ground"], "state": step["state"]}
                                                  for step in order["steps"] if step["expect"]["kind"] == "terrain"
                                                  and job and step["op_id"] in job.sent_in_run}) else {}),
            **({"tia_known_jam": jams} if (jams := {step["op_id"]: step["result"]["tia"] for step in order["steps"]
                                                    if step["state"] == "ok" and step["result"].get("tia")}) else {}),
            "orphaned": [step["op_id"] for step in order["orphaned"]]}


class _WouldSend(Exception):
    """只预演时走到了要正式发送的那一刻：预演和各道核对都过了。"""


LOOK_LATER = "LOOK_LATER"  # 只预演时看不出结论，要到正式施工才知道
# 前面的步骤还没建时常见的停工：同一批里有排在前面、没建的步骤，就不能断定正式施工也会被拒。
AFTER_OTHERS = frozenset({"NOT_JOINED", "PREVIEW_WARNING", "DEPENDENCY_PENDING", "UPGRADE_TARGET_NOT_FOUND", "BUILDING_NOT_FOUND",
                          "ROUTE_STOP_NOT_FOUND", "JUNCTION_INCOMPLETE", "APPROACH_NOT_FOUND", "LOT_ROAD_NOT_FOUND", "EXTRACTOR_NOT_FOUND"})


class _LookOnly(_Run):
    """只预演：走正式施工的同一条路，到真要发送时停下。除预演入口外一个写请求都发不出去，也不落盘。审批、体检和放量条件不看。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.replies: list[dict[str, Any]] = []  # 这一步的预演原文
        inner = self.bridge.call

        def call(method: str, path: str, params: dict[str, Any], **extra: Any) -> tuple[int, Any]:
            if method == "GET":
                return inner(method, path, params, **extra)
            if path not in bridge_guard.PREVIEW_POST_PATHS:
                raise Halt(LOOK_LATER, f"这一步要直接发到 {path}，没有单独的预演，正式施工时才看得出")
            try:
                status, body = inner(method, path, params, **extra)
            except bridge_guard.BridgeTransportError as exc:
                self.replies.append({"path": path, "error": str(exc)})
                raise
            self.replies.append({"path": path, "status": status, "body": body})
            return status, body
        self.bridge.call = call  # type: ignore[method-assign]

    def save(self) -> None:
        """工单原样，不落盘。"""

    def note_intervention(self, step: dict[str, Any]) -> None:
        """不记干预台账。"""

    def allow(self, step: dict[str, Any]) -> None:
        if missing := self.order.get("unverified_road_dependencies", {}).get(step["op_id"]):
            raise Halt("DEPENDENCY_PENDING", {"op": step["op_id"], "roads": missing})

    def check_zoning(self, step: dict[str, Any]) -> None:
        """放量条件不看。"""

    def send(self, step: dict[str, Any], params: dict[str, Any]) -> bool:
        raise _WouldSend

    def tear_down(self, records: list[dict[str, Any]], steps: list[dict[str, Any]]) -> None:
        raise Halt(LOOK_LATER, {"message": f"挡着 {len(records)} 栋自长建筑，正式施工时会先拆再重新预演；拆完能不能建现在看不出",
                                "buildings": [record.get("prefab") for record in records]})

    def clean(self) -> bool:
        """这几次预演有没有把现场收拾干净。没启动就被挡回的不算动过。"""
        for reply in self.replies:
            info, status = reply.get("body") if isinstance(reply.get("body"), dict) else {}, reply.get("status")
            started = "unchanged" in info or any(key in info for key in ("cleanupPending", "cleanupNeedsReload", "fenced"))
            refused = (type(status) is int and 400 <= status < 500 and not started
                       and not str(info.get("error") or "").startswith("preview_interrupted"))
            if not refused and not _preview_cleared(info):
                return False
        return True

    def rest(self, step: dict[str, Any]) -> int:
        """分几次发的步骤，除了这一次还剩几段没看。"""
        kind = step["expect"]["kind"]
        if kind in city_plan.ROADWORK_KINDS:
            return len(city_plan.roadwork_state(step["expect"], self.site.cover_roads(step["expect"]))[2]) - len(self.targets)
        return len(self.site.upgrade_targets(step)[1]) - 1 if kind == "upgrade" else 0

    def look(self, step: dict[str, Any], ahead: bool) -> dict[str, Any]:
        """一步的结论：ok 现在能建或已经建成，refused 会被拒，later 现在看不出。ahead：同一批前面还有没建的步骤。"""
        kind = step["expect"]["kind"]
        try:
            if step["route"] is None or kind in ("sim", "checkpoint"):
                raise Halt(LOOK_LATER, "不是施工步骤，没有可预演的")
            if kind == "terrain":
                raise Halt(LOOK_LATER, {"message": "地形没有游戏预演，下面是按现场高程算的", **self.survey(step)})
            if kind in ("junction", "extractor", "extractor_area", traffic_execute.KIND):
                raise Halt(LOOK_LATER, "这类步骤正式施工时随步预演，这里看不了")
            self.targets, self.unchanged = set(), False
            (self.change if kind in CHANGE_KINDS else self.build)(step)
            if step["state"] == "ok":
                return {"result": "ok", "note": "现场已经是要的样子"}
            blocked = step["result"].get("blocked") or {}
            raise Halt(blocked.get("code") or LOOK_LATER, blocked.get("reason") or "没有走到发送那一步")
        except _WouldSend:
            if left := self.rest(step):
                return {"result": "later", "code": LOOK_LATER, "reason": f"这一步分几次发：第一次能办，另外 {left} 段要等前一次办完才看得出"}
            return {"result": "ok"}
        except Halt as halt:
            later = halt.code in (LOOK_LATER, "PREVIEW_UNAVAILABLE") or ahead and halt.code in AFTER_OTHERS
            return {"result": "later" if later else "refused", "code": halt.code, "reason": halt.reason,
                    **({"note": "同一批前面还有没建的步骤，等它们建好再看"} if later and halt.code in AFTER_OTHERS else {})}


def preview_steps(wo_path: str | Path, lock_token: str, op_ids: list[str], *,
                  transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """只预演点名的步骤，不发正式请求，也不改工单。逐步走正式施工的预演和核对，结论见 _LookOnly.look。

    点到两段以上还没建的道路（或同一制式轨道）时先成片预演一次：整片能过就都算能建；有几段被挡，就点明这几段，其余再逐段看。
    预演没清干净就停，不接着预演。
    """
    path = Path(wo_path)
    order = load_json(str(path))
    if order["synthetic"] and transport is None:
        raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能对着真实游戏施工")
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    plan = city_plan.load_plan(order["plan"])
    _fixed_steps(order, plan)
    _check_lock(order, bridge)
    state = _game_state(bridge, order)
    if state["simulation"]["paused"] is not True:
        raise Halt("GAME_NOT_PAUSED", "须先暂停游戏再预演")
    ready = _Ready({}, state["simulation"]["frameIndex"], plan, bool(state.get("session")), {})
    job = _LookOnly(path, order, bridge, ready, max_ops=10**6, max_seconds=10**9, without_preview=None, receipt=None,
                    gap_approval=None, no_batch=False)
    steps = [next(step for step in order["steps"] if step["op_id"] == op_id) for op_id in op_ids]
    rows: list[dict[str, Any]] = []
    known: dict[str, dict[str, Any]] = {}  # 成片预演已经给出结论的步骤
    clean = True

    nets: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for step in steps:
        if step["route"] == "/build/road/connect" and step["state"] == "pending" and not step["expect"].get("toward"):
            nets[step["work"], step["work"] == "track" and city_plan._net_kind(plan, "track", step["params"]["prefab"])].append(step)
    for batch in nets.values():
        if not clean or not 1 < len(batch) <= BATCH_MAX or any(job.site.find(step) != "missing" for step in batch):
            continue
        job.replies, job.no_batch = [], False
        by_step: dict[str, Any] = {}
        try:
            if job.preview_batch(batch):
                known.update({step["op_id"]: {"result": "ok", "note": "成片预演"} for step in batch})
        except Halt as halt:
            if halt.code == "PREVIEW_BLOCKED" and isinstance(halt.reason, dict):
                by_step = halt.reason.get("by_step") or {}
        known.update({op: {"result": "refused", "code": "PREVIEW_BLOCKED", "reason": found, "note": "成片预演"} for op, found in by_step.items()})
        rows.append({"ops": [step["op_id"] for step in batch], "whole": True, "previews": job.replies})
        clean = job.clean()
    unbuilt = False
    for step in steps:
        if not clean:
            break
        job.replies = []
        row = known.get(step["op_id"]) or job.look(step, unbuilt)
        rows.append({"ops": [step["op_id"]], **row, "previews": job.replies})
        clean = job.clean()
        unbuilt = unbuilt or step["state"] != "ok"
    results = {row["result"] for row in rows if "result" in row}
    code = ("PREVIEW_NOT_CLEARED" if not clean else "PREVIEW_REFUSED" if "refused" in results
            else "PREVIEW_PARTIAL" if "later" in results else "PREVIEW_PASSED")
    return {"wo_id": order["wo_id"], "code": code, "sent": 0, "previews": rows}


def confirm_sent(wo_path: str | Path, lock_token: str, op_id: str, *, transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """已经发过、没记成完成的加建件只回读一次：现场装着就记完成；没有、读不出都不重发，步骤原样留着。"""
    path = Path(wo_path)
    order = load_json(str(path))
    site = _Site(_Bridge(bridge_guard.WRITER_ROLE, lock_token, transport), order)
    step = next(s for s in order["steps"] if s["op_id"] == op_id)
    out = {"wo_id": order["wo_id"], "op_id": op_id, "sent": 0}
    try:
        _check_lock(order, site.bridge)
        _game_state(site.bridge, order)  # 游戏里开着别的城或正在载入，读到的不是本单的现场
        found = site.find(step)
    except Halt as halt:
        return {**out, "code": halt.code, "reason": halt.reason}
    except bridge_guard.BridgeGuardError as exc:
        return {**out, "code": exc.code, "reason": str(exc)}
    if found != "built":
        return {**out, "code": "NOT_INSTALLED", "found": found, "response": step["result"].get("response"),
                "reason": "以前发过，现场读不到这件加建件；没有重发。确要再装，换一个编号写进方案复批"}
    site.note_capacity(step)
    step["state"] = "ok"
    step["result"].pop("blocked", None)
    _save(path, order)
    return {**out, "code": "ALREADY_INSTALLED"}


def traffic_action(wo_path: str | Path, lock_token: str, op_id: str, action: str, *,
                   transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """点名撤销或只刷新一个已批的交通步骤。沿用工单的批准、写锁、测试档和暂停核对，不另存基准档。"""
    path = Path(wo_path)
    order = load_json(str(path))
    if order["synthetic"] and transport is None:
        raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能对着真实游戏施工")
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    plan, approval = city_plan.load_plan(order["plan"]), Path(order["approval"])
    refused = city_plan.check_approval(plan, load_json(str(approval)) if approval.is_file() else None, order["phase"])
    if refused:
        raise Halt(*refused.split(": ", 1))
    fixed, lock = _fixed_steps(order, plan), _check_lock(order, bridge)
    step = next((step for step in order["steps"] if step["op_id"] == op_id), None)
    if step is None or step["expect"]["kind"] != traffic_execute.KIND:
        raise Halt("BAD_INPUT", f"工单里没有交通步骤 {op_id}")
    _traffic_lock_scope(order, lock, [step])
    state = _game_state(bridge, order)
    if state["simulation"]["paused"] is not True:
        raise Halt("GAME_NOT_PAUSED", "须先暂停游戏")
    bridge.plan_traffic_scope = bridge_guard._plan_traffic_scope(lock, fixed, frozenset({op_id}), lock_token)
    session = state.get("session") or {}
    if traffic_execute.foreign_profile(step["expect"], session.get("trafficRuntimeProfile")):
        raise Halt("TRAFFIC_TEST_SCOPE_ACTIVE", "the live process and work order have different traffic test scopes")
    ready = _Ready({}, state["simulation"]["frameIndex"], plan, bool(session), {}, _native_scene(state), session.get("nextTrafficScene"),
                   session.get("trafficRuntimeProfile"), session.get("trafficIsolationMode"))
    job = _Run(path, order, bridge, ready, max_ops=1, max_seconds=90, without_preview=None, receipt=None, gap_approval=None, no_batch=True)
    return {"wo_id": order["wo_id"], **(job.undo_traffic(step) if action == "undo" else job.refresh_traffic(step))}


# ------------------------------------------------------------------ 只观察

def observe(wo_path: str | Path, lock_token: str, out_path: str | Path, *, hours: float, interval: float = GROWTH_SEGMENT_H,
            max_seconds: float = 90.0, population_add_max: int | None = None, brief: bool = False,
            sim_params: dict[str, Any] | None = None, settle: bool = True,
            transport: Callable[..., Any] | None = None) -> dict[str, Any]:
    """持锁推进并按间隔读数，触线即停；读数写到 out。不施工。额度用完时用同一个 out 再跑会接着走。

    人口上限的起点以工单为准：工单里有起点的，每次读数都把起点和读到哪一帧写回工单，下次不管是谁接着跑都从这里算；
    没有起点的（还没放地，或在等放量条件）只记在 out 里，不写回。
    """
    order, out = load_json(str(wo_path)), Path(out_path)
    bridge = _Bridge(bridge_guard.WRITER_ROLE, lock_token, transport)
    log = load_json(str(out)) if out.is_file() else {}
    if log.get("wo_id") != order["wo_id"]:
        log = {}
    if not log or log.get("finished"):  # 接连几次短观察也要能凑满瓶颈的连续时段
        streak = log.get("bottleneck_streak", order.get("bottleneck_streak", []))
        log = {"wo_id": order["wo_id"], "hours": hours, "readings": [], "bottleneck_streak": list(streak)}
    deadline = time.monotonic() + max_seconds
    hold = sim_hold.Hold(bridge.call, read_state=lambda: _game_state(bridge, order)) if brief else None
    try:
        if order["synthetic"] and transport is None:
            raise Halt("SYNTHETIC_WORK_ORDER", "演练工单不能推进真实游戏")
        if not hours > 0 or not interval > 0:
            raise Halt("BAD_INPUT", "--hours 和 --interval 须大于 0")
        _check_lock(order, bridge)
        if hold:
            sim = hold.pause()
        else:
            sim = _game_state(bridge, order)["simulation"]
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
        if settle and "base" not in log:
            settle_growth(bridge, order)
        log["growth_own"] = order.get("growth_own")

        def watch() -> list[str]:
            reading = {**_city_readings(bridge), "frame": _game_state(bridge, order)["simulation"]["frameIndex"]}
            base = _growth_base(log, "base", reading, order.get("growth_base"), log["growth_own"])
            log["readings"].append(reading)
            found = _breaches(reading, base, lines, log.setdefault("bottleneck_streak", []))
            _save(out, log)
            if "growth_base" in order and type(base["population"]) is int:
                _save(Path(wo_path), {**load_json(str(wo_path)), "growth_base": base, "growth_own": log["growth_own"] or {}})
            return found

        _, reasons = _advance(bridge, order, log, min(interval, GROWTH_SEGMENT_H), lambda: time.monotonic() >= deadline,
                              watch, sim_params, on_authorized_stop=hold.record_authorized_stop if hold else None)
        stop = {"code": "STOP_LINE", "reason": reasons} if reasons else {"code": "OBSERVE_DONE", "reason": "观察时间走完"}
    except (Halt, sim_hold.HoldError) as halt:
        stop = {"code": halt.code, "reason": halt.reason}
    except bridge_guard.BridgeGuardError as exc:
        stop = {"code": exc.code, "reason": str(exc)}
    held = {}
    if hold:
        try:
            if stop["code"] == "LIMIT_REACHED" and (found := watch()):  # 看到一半，放开前再读一次停手线
                stop = {"code": "STOP_LINE", "reason": found}
        except Halt as halt:
            stop = {"code": halt.code, "reason": halt.reason}
        except bridge_guard.BridgeGuardError as exc:
            stop = {"code": exc.code, "reason": str(exc)}
        free = (lambda: None) if stop["code"] in ("OBSERVE_DONE", "LIMIT_REACHED") else None
        held["simulation"] = _hand_back(hold, stop["code"], free, hold.since is not None, lambda: (
            _segment_left(log, bridge, order) if stop["code"] == "LIMIT_REACHED" else sim_hold.RUN_ON_H))
    log.update(stop=stop, finished=stop["code"] in ("OBSERVE_DONE", "STOP_LINE"))
    _save(out, log)
    return {"ok": stop["code"] in ("OBSERVE_DONE", "LIMIT_REACHED"), "wo_id": order["wo_id"], **stop, "out": str(out),
            **(growth_note(order, plan) if "growth_own" in log else {}),
            "readings": len(log["readings"]), "last": log["readings"][-1] if log["readings"] else None, **held}


# ------------------------------------------------------------------ 核对与状态

def _states(order: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for step in order["steps"]:
        counts[step["state"]] = counts.get(step["state"], 0) + 1
    return counts


def status(order: dict[str, Any]) -> dict[str, Any]:
    following = next((s for s in order["steps"] if s["state"] != "ok"), None)
    reloaded = _traffic_reloaded(order["steps"], *_compiled_load(order))
    return {**({"traffic_reloaded": reloaded} if reloaded else {}), **{key: order[key] for key in ("wo_id", "phase", "save_id", "run_id", "synthetic", "revision", "last_stop")},
            "steps": len(order["steps"]), "states": _states(order),
            "next": following and {key: following[key] for key in ("seq", "op_id", "route", "state", "attempts")}}


def verify(order: dict[str, Any], *, role: str, lock_token: str | None = None, baseline: dict[str, Any] | None = None,
           transport: Callable[..., Any] | None = None, include_zone_sample_time: bool = False) -> dict[str, Any]:
    """逐项比对现场与工单，只读，不改工单。给了施工前快照才判断多出来的路。

    unjoined 是建成了却没有接上的路端，unmet 是方案里两条路该相接、现场却没有共用路口的地方，crossed 是方案里上下分层、现场
    却接成路口的地方，islands 是只互相接通、没接到本期以外任何道路的路段，unchecked 是周边路段太多、接合没核对成的步骤，
    orphaned 是方案改过后仍留在现场的旧成果。有一项不空都不算完成。

    not_working 是建成了却挂接不上路、水、电、污，或应出力而出力为 0 的设施，不空也不算完成。function_unjudged 是还判断不了的
    （建成后模拟没走满 1 游戏小时，或读不到）；function 为 unjudged 时 complete 只说明建到了，不说明能用。

    seaway_ends 是航道各端接上了没有（joined、open、unverified），读不出来的、港口在更晚分期还没接上的同时列进 unchecked。

    traffic_reloaded 是主城换过载入以前写的交通设置和各自的说明。它们列在 unverifiable，不算没建成。

    ground_changed 是整平过、现在框内大半格子又对不上标高的地形，多半是后来盖楼修路，不算没建成。
    """
    site = _Site(_Bridge(role, lock_token, transport), order, verify_zones=True)
    found: dict[str, list[str]] = {"built": [], "missing": [], "deviated": [], "unverifiable": []}
    partial = []
    lost = []
    for step in order["steps"]:
        if step["route"] in (None, "/sim/run"):
            continue
        verdict = site.find(step) or "unverifiable"
        if verdict == "partial":
            partial.append(step["op_id"])
            verdict = "deviated"
        found[verdict].append(step["op_id"])
        if verdict == "missing" and step["state"] == "ok":
            lost.append(step["op_id"])
    unjoined = {op: ends for op, ends in site.loose.items() if ends}
    joints = _wrong_joints(site, order, set(found["built"]))
    joints["unchecked"] += [op for op, rows in site.seaways.items() if any(row["status"] == "unverified" for row in rows)]
    left = [step["op_id"] for step in order["orphaned"] if site.find(step) in ("built", None)]
    working = _functions(site, order, set(found["built"]))
    out = {"wo_id": order["wo_id"],
           "complete": not (found["missing"] or found["deviated"] or found["unverifiable"] or unjoined or any(joints.values()) or left
                            or working["not_working"]),
           **found, "unjoined": unjoined, **joints, "orphaned": left, "recorded_ok_but_missing": lost, "extra": None, **working}
    if partial:
        out["partial"] = partial
    if moved := [step["op_id"] for step in order["steps"] if step["result"].get("levelled")
                 and (ground := step["result"]["ground"])["off"] * 2 > ground["cells"]]:
        out["ground_changed"] = moved  # 整平过、现在大半格子对不上标高：多半是后来盖楼修路，不算没整平，也不会自动重刷
    if site.seaways:
        out["seaway_ends"] = site.seaways
    if site.zone_sample is not None:
        out["zone_readback"] = (site.zone_sample if include_zone_sample_time else {
            key: value for key, value in site.zone_sample.items() if key not in ("started_at", "received_at")
        })
    if any(s["expect"].get("live_city") is True and _was_sent(s) for s in order["steps"]):
        session = site.bridge.read("/state").get("session") or {}
        if reloaded := _traffic_reloaded(order["steps"], session.get("nextTrafficScene"), session.get("loadedFrameIndex")):
            out["traffic_reloaded"] = reloaded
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


def _wrong_joints(site: _Site, order: dict[str, Any], built: set[str]) -> dict[str, list[Any]]:
    """按路网节点逐处核对接合，各项含义见 verify。

    逐个端点核对只看得出附近有路口，看不出接的是谁；上下层认错时，几条新路会自成一片，或与越过的路接到一起。
    """
    steps = [step for step in order["steps"] if step["op_id"] in built and _is_road(step)]
    lines = _Lines(city_plan._polyline(_path(step, step["result"].get("ends"))) for step in steps)
    hubs = _hubs(order)
    groups, own = city_plan._Groups(), {}  # own：本期修出来的现场路段 → 它属于哪几步，立交自带的为空
    meeting: dict[int, list[tuple[set[str], str]]] = defaultdict(list)  # 路口 → 接在上面的各路段
    for index, road in site.seen.items():
        points = city_plan._road_points(road)
        inner = min(0.25, city_plan.SNAP_M / (city_plan.polyline_length(points) or 1.0))
        near = [{steps[i]["op_id"] for i, gap, _ in lines.index.close(city_plan._along(points, at)) if gap <= MID_TOLERANCE_M
                 and str(road.get("prefab")).casefold() in {name.casefold() for name in (
                     steps[i]["expect"]["prefab"], *steps[i]["expect"].get("alt", []))}} for at in (0.25, 0.5, 0.75, inner, 1 - inner)]
        ops = near[1] if all(near[:3]) else set()
        if ops or any(dist(_middle(points), at) <= reach and not under.runs_along(points) for at, reach, under in hubs):
            own[index] = ops
            groups.join(road["startNode"], road["endNode"])
        for end, at_end in (("startNode", near[3]), ("endNode", near[4])):
            # 游戏把同名共线的几段合成一段时，端头那一截可能属于另一步。
            meeting[road[end]].append((ops | at_end if ops else ops, str(road.get("prefab"))))
    # 路口上接的路比本期的多，就是接到了别的路；回读里没有这个路口时不下结论。
    ends: dict[int, int] = defaultdict(int)
    for index in own:
        for end in ("startNode", "endNode"):
            ends[site.seen[index][end]] += 1
    out = {groups.find(node) for node, count in ends.items()
           if node not in site.nodes or site.nodes[node]["roadsConnected"] > count or site.nodes[node].get("outsideConnection")}
    islands = sorted({op for index, ops in own.items() if groups.find(site.seen[index]["startNode"]) not in out for op in ops})

    ours = {step["op_id"] for step in steps}

    def share(spot: dict[str, Any], reach: float, group: Callable[[int], Any], strict: bool) -> bool:
        """这一处附近有没有两条路共用的路口。对方不是本期的路时按预制件认；strict 为假就不看预制件，它可能已被玩家升级。"""
        def theirs(ops: set[str], prefab: str) -> bool:
            return spot["other"] in ops if spot["other"] in ours else not ops and (not strict or prefab.casefold() == spot["prefab"].casefold())
        spots: dict[Any, list[int]] = defaultdict(list)
        for node in meeting:
            if node in site.nodes:
                spots[group(node)].append(node)
        for nodes in spots.values():
            roads = [road for node in nodes for road in meeting[node]]
            if (min(dist(_xz(site.nodes[node]["position"]), tuple(spot["at"])) for node in nodes) < reach and any(spot["op"] in ops for ops, _ in roads)
                    and (any(theirs(ops - {spot["op"]}, prefab) for ops, prefab in roads if ops != {spot["op"]})
                         or spot["other"] not in ours and sum(site.nodes[node]["roadsConnected"] for node in nodes) > len(roads))):  # 还有没读到的路接在这里
                return True
        return False

    paths = {step["op_id"]: _polyline_of(step) for step in steps}

    def through(spot: dict[str, Any]) -> bool:
        """接点上没有路口，但有一整段路从本段穿到对方那条。"""
        at, mine, theirs = tuple(spot["at"]), paths[spot["op"]], paths.get(spot["other"])
        same = [road for road in site.seen.values() if str(road.get("prefab")).casefold() == spot["prefab"].casefold()]
        return not _loose_end_near(at, site.nodes.values(), same) and any(
            _beyond(road, at, mine) if theirs is None else _leads_to(road, at, mine, theirs) for road in same)

    close = city_plan._Groups()  # 只隔一小截路的路口算一处
    for road in site.seen.values():
        if city_plan.polyline_length(city_plan._road_points(road)) < 2 * city_plan.SNAP_M:
            close.join(road["startNode"], road["endNode"])
    torn = site.reworked()  # 更晚分期改建或拆掉的地方，这一期记的接点不再核对
    joints = {kind: [spot for spot in order.get("joints", {}).get(kind, []) if spot["op"] in ours - set(site.blind)
                     and (spot["other"] in ours or spot["other"] not in {s["op_id"] for s in order["steps"]})
                     and not any(city_plan._nearest(line, tuple(spot["at"]))[0] <= city_plan.SNAP_M for line in torn)]
              for kind in ("meet", "apart")}
    return {"unmet": [spot for spot in joints["meet"] if not share(spot, MEET_REACH_M, close.find, False) and not through(spot)],
            "crossed": [spot for spot in joints["apart"] if share(spot, city_plan.SNAP_M, lambda node: node, True)], "islands": islands,
            # 早先编的工单没有接合清单，重新 compile 才能核对。
            "unchecked": sorted(site.blind if "joints" in order else ours)}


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
    c.add_argument("--phase", type=int, required=True)
    c.add_argument("--snapshot", required=True, help="当前 revision 的快照")
    r = sub.add_parser("run", help="施工，限时限量，可续跑")
    r.add_argument("--lock-token", required=True)
    r.add_argument("--baseline", required=True, help="本次开工前保存的基准档名")
    r.add_argument("--max-ops", type=int, default=40, help="最多发出几次正式请求")
    r.add_argument("--max-seconds", type=float, default=90.0)
    r.add_argument("--without-preview", default=None, metavar="依据", help="市长批准免预演的依据")
    tia = r.add_mutually_exclusive_group()
    tia.add_argument("--tia-receipt", default=None, help="高密分区的 TIA 准入回执")
    tia.add_argument("--tia-known-jam", default=None, help="市长知道路口堵着、仍点名照建的记录（JSON），只用于车站、港口这类设施")
    r.add_argument("--gap-fill-approval", default=None, help="体检有严重问题时，市长对本轮补缺口或治堵的批准（JSON）")
    r.add_argument("--no-batch", action="store_true", help="道路逐段修、划区逐框划，不成批")
    r.add_argument("--skip", action="append", default=[], metavar="步骤编号", help="本次点名跳过的划区或设施步骤，可重复")
    r.add_argument("--skip-reason", default=None, help="跳过的原因，记进工单")
    r.add_argument("--brief", action="store_true", help="短暂停：自己停下游戏，做完马上放开")
    r.add_argument("--zone-anyway", default=None, metavar="依据", help="兼容旧调用；实际放量沿用市长批准条件")
    o = sub.add_parser("observe", help="持锁推进模拟并读数，触到停手线就停，不施工")
    o.add_argument("--lock-token", required=True)
    o.add_argument("--hours", type=float, required=True, help="游戏小时")
    o.add_argument("--out", required=True, help="读数写到这个文件；额度用完后用同一个文件续办")
    o.add_argument("--interval", type=float, default=GROWTH_SEGMENT_H, help="每段游戏小时数，不超过 1")
    o.add_argument("--max-seconds", type=float, default=90.0)
    o.add_argument("--population-add-max", type=int, default=None, help="人口增量上限，只能比方案的更严")
    o.add_argument("--brief", action="store_true", help="短暂停：自己停下游戏，看完放开")
    v = sub.add_parser("verify", help="按坐标核对现场，只读")
    v.add_argument("--role", choices=("builder-ops", "snapshot-analyst"), default="builder-ops")
    v.add_argument("--lock-token", default=None, help="builder-ops 必填")
    v.add_argument("--snapshot", default=None, help="施工前的快照，用来找多出来的路")
    s = sub.add_parser("status", help="查看进度，不访问游戏")
    traffic = {name: sub.add_parser(f"traffic-{name}", help=text) for name, text in (
        ("undo", "撤销一个已写入的交通步骤，读回原样后退回待办"), ("refresh", "只让游戏重算该步骤路口的车道，不写设置"))}
    for command in traffic.values():
        command.add_argument("--op", required=True, help="工单里的交通步骤编号")
        command.add_argument("--lock-token", required=True)
    for command in (r, o, v, s, *traffic.values()):
        command.add_argument("--wo", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            result = compile_order(args.plan, args.approval, args.phase, load_json(args.snapshot))
        elif args.command == "run":
            result = run(args.wo, args.lock_token, args.baseline, max_ops=args.max_ops, max_seconds=args.max_seconds,
                         without_preview=args.without_preview,
                         tia_receipt=load_json(args.tia_receipt) if args.tia_receipt else None,
                         tia_known_jam=load_json(args.tia_known_jam) if args.tia_known_jam else None,
                         gap_fill_approval=load_json(args.gap_fill_approval) if args.gap_fill_approval else None,
                         no_batch=args.no_batch, skip=args.skip, skip_reason=args.skip_reason, brief=args.brief, zone_anyway=args.zone_anyway)
        elif args.command == "observe":
            result = observe(args.wo, args.lock_token, args.out, hours=args.hours, interval=args.interval,
                             max_seconds=args.max_seconds, population_add_max=args.population_add_max, brief=args.brief)
        elif args.command in ("traffic-undo", "traffic-refresh"):
            result = traffic_action(args.wo, args.lock_token, args.op, args.command.removeprefix("traffic-"))
        elif args.command == "verify":
            result = verify(load_json(args.wo), role=args.role, lock_token=args.lock_token,
                            baseline=load_json(args.snapshot) if args.snapshot else None, include_zone_sample_time=True)
        else:
            result = status(load_json(args.wo))
    except (Halt, bridge_guard.BridgeGuardError) as exc:
        result = {"ok": False, "code": exc.code, "reason": getattr(exc, "reason", str(exc))}
    except (OSError, ValueError) as exc:
        result = {"ok": False, "code": "BAD_INPUT", "reason": str(exc)}
    dump_json(result)
    return 0 if result.get("ok", result.get("complete", True)) else 2


if __name__ == "__main__":
    raise SystemExit(main())
