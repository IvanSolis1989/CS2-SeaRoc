#!/usr/bin/env python3
"""city_plan.py — 全城总规文件：校验、对比、出图输入、批准登记，以及按期展开成施工步骤。

文件：logs/plans/<proposal_id>.json 与同目录的 <proposal_id>.approval.json；演练放 logs/demo/plans/。
完整样例见 docs/examples/city-plan.sample.json。

约定
  - 坐标是世界坐标，单位米，x 向东，z 向北。nodes[].elev 与 z_layer 是相对地形的抬升；水中节点的正抬升从水面起算，
    跨水桥给几米到十几米即可，不用加上水深。
  - links[].control 是二次贝塞尔控制点，曲线不经过它，中点在 (起点 + 2×控制点 + 终点)/4。要更自由的线形就改用
    controls: [[x, z], [x, z]]，即三次贝塞尔的两个控制点；两者只能写一个。桥目前只收二次控制点，展开时拆成
    与原曲线相差不超过 0.5 m 的二次小段，每段一个编号，检查和统计用的都是拆后的线。
  - links[].splits 只配合 controls 使用：拆段接头沿 link 长度的比例，从小到大，不写就自动定。接头离别的路不到 8 m 会被桥
    吸过去，这时 validate 报 JOINT_WOULD_SNAP 并给出算好的 splits，原样填进这条 link 即可；改了线形就删掉它重算。
  - links[].ramp 标明这条单行路是匝道，可以与快速路平接。Highway Oneway - 1 lane 和名字里带 ramp、匝道的预制件
    不用标。
  - links[].changed_to（可选）是预制件名列表：这条路在方案之外换过的路型，如治堵单把 Large Road 换成 Large Road Asymmetric。
    换过就要登记，只换了半截、几段换成不同的也写在同一个列表里，并把 /prefabs/info 放进 prefabs。它只用来认“这条路已建成”；
    没建的路照样按 prefab 铺。没登记的，validate 报 ROAD_TYPE_CHANGED，编本期工单时停下。
    凭它认作已建的合列一条 CHANGED_TO_ACCEPTED，逐条核对。快速路与普通路、单行与双向之间不收：前者不是换型，后者用 roadworks 补登。
  - 环岛：游戏挂在节点上的环岛物件桥建不了。要几何环岛就用 8 条 45° 单行弧拼（links 用 Small Road Oneway，control 放在
    圆心沿弧中角 R/cos22.5° 处，R 不小于 31 m），四条腿接在 0、90、180、270° 节点，腿节点各写一条 mode=nolights 的 junctions；
    右侧通行按 (x, z) 角度递增方向画，左侧通行反过来。游戏不把它当环岛（不保证环内优先），预制件名和车行方向须实机核对。
  - grids[] 以 origin 为原点，xs/zs 是旋转前的局部坐标，angle_deg 从东向北（逆时针）为正。
    major_x/major_z 列出用 major 预制件的线，取值必须出现在 xs/zs 里。每段边的编号是
    <网格id>/x<列>/<段> 或 <网格id>/z<行>/<段>，从 0 起；设施的 link 可以引用它。与 link 或前面网格的边完全重合的边
    只修一次，按 link 或前一个网格的预制件修，不用自己避开。
  - grids[].water_edges 记录过水的边：{"x0/3": [入水处, 出水处]}，单位是沿边的米数。validate 会按快照
    算好并给出可直接填入的值。water=skip 时这些边不修，water=bridge 时按桥 /build/grid 的规则拆成
    上坡、桥、下坡三段。写进方案是为了让展开结果只由已批准的文件决定。
  - prefabs 存各预制件的 /prefabs/info 响应原文，键为预制件名，方案用到的（含管线、步道、立交）都要有。缺字段报
    DATA_MISSING，不估算。预制立交的占地取响应里的 geometry.size；旧桥查不到立交，须换用能查的候选桥，不要手填。
  - facilities[].place：roadside（link + side + t）、shoreline（x, z）、free 或 interchange
    （x, z, rotation，rotation 必填）、stop（路边公交或有轨站牌，link + side + t，service 填 bus 或 tram）。
    side 按 link 从起点到终点的方向看；t 是沿 link 长度的比例。
  - facilities[].service：发电、变电、储能写 electricity，取水写 water，排污和污水处理写 sewage。这三类先于检查点施工，
    须有对应的能力读数；其余类别用词不限。
  - zones[].density 须与区划名里的 High、Medium、Low 一致。high 须先有 TIA 准入；高密住宅另受街坊数和人口增量限制，
    一期放不下就拆期。
  - extractions[] 是资源开采区：id、phase、type（agriculture、forestry、ore、oil、fish）、variant（/build/specialized-area/list
    里占位建筑的全名）、link + side + t（占位建筑挂在哪条路哪一侧，桥只收路段加侧）和 polygon（开采区多边形，3–64 角）。
    variant 的 /prefabs/info 放进 prefabs（要 building.lotMeters）。
  - resource_use[] 写五类资源怎么用：id、type、use（develop 开发、hold 留给以后、none 不开发），none 须写 reason，可另写 phase。
  - category_use[]（可选）写必查清单里不做的类别：id、type、use（hold、none）、reason，可另写 phase；清单和 type 见
    plan_completeness.py。缺类别、缺理由只警告。
    另写 name 的一条是点名的一条线路或一个项目（不代表整类），用来给只定了走向、还没编施工图的轨道和公交线路留名：
    type 写 transit，use 写 hold，排了期写 phase，先不建写 reason；编出施工图时用同一个 name 写进 transit[]。
  - reserves[] 的走廊和留地（kind=corridor）可另写去向：排在哪一期建写 phase，先不建写 use（hold、none）和 reason。
    它只是记录，不放宽留白：编出施工图时删掉这条留地。大范围总规里没写去向、又看不出已被用掉（同层的道路、轨道顺着走，地面走廊
    还算放了设施）的走廊，和没排期的点名线路，合成一条 NOT_SCHEDULED 警告；用了这些字段时，stats.unscheduled 另列出全部还没编出施工图的条目，带期次或原因。
  - widens[]（可选）是进口道加宽：id、phase、at（路口坐标）、bearing（该进口腿离开路口的方位角，0 为 +z、90 为 +x）、prefab
    （ASYM 里的不对称道路，须与原路同宽）和 length（8 的倍数，至少 24 m）。路与本条同期的，在距路口 length 处切开，路口一侧换成
    不对称道路并朝路口画（多出的车道在顺向，只支持右侧通行）；更早分期的路和现状道路只能整段替换紧挨路口的那一段。
  - junctions[]（可选）是路口控制：id、phase、at、mode（lights、nolights、stop、default）和 approaches
    [{bearing, ban: ["left"|"right"|"straight"], crosswalk: "add"|"remove"}]，mode 与 approaches 至少给一个。ban 是该进口要禁的
    全部方向，空数组表示解除。原版逐车道手工连线做不到，不在总规里。

建成后设置和删除（都可选）
  - settings[]：id、phase、kind（tax、resource_tax、budget、fee、policy）、key、value、reason。key 依次是区划名（Residential 等，
    桥没有总税率接口）、资源名、服务名、收费项名、政策名；value 依次是税率、税率、预算百分比（50–150）、收费、true/false。
    带滑块的政策开启时另写 adjustment。贷款不写进方案。同一项多期都写时按最后一期的值核对。收费超过现值（后面分期超过前一期目标）5 倍按写错拦下。
  - transit[] 的 type 是 bus、tram、metro、train、airplane、ship、ferry；货运写 cargo: true（只限 train、airplane、ship）。
    stops 写设施编号，airplane、train、ship、ferry 还可写 "@x,z"：该处的外部连接（快照 outside_connections 里 50 m 内同类型的）。
    airplane 和货运线走 /transit/routes/create，机场、货运站、港口本体照常用 facilities 建；客运 ship、ferry 要带
    transitShipFerry 能力的桥。渔业、油轮航线和航道桥做不了。
  - transit[] 可另写 vehicle（车型预制件名）、carriage（车厢）、vehicle_adjustment（车辆数滑块原始值，不是辆数）、
    schedule（day、night、day_night）和 fare（整数，0 为免费），建线后各出一步。
  - dezones[]（可选）退区：id、phase、rect [x0, z0, x1, z1]、from（框内允许清掉的区划名），可另写 demolish
    [{prefab, at: [x, z]}]（照抄快照 buildings）。默认只清空地：框内长出的建筑须全部列进 demolish 先拆；自长建筑不用另外报批。
    换类型 = dezones 加同期或以后的 zones。一次不超过 15 ha。
  - removals[]：id、phase、kind（line、district、building、stop、tree、net）、name，删线、拆站牌另写 type。同期先删后建；改线写删旧线
    加同期建新线。building、stop、tree 另写 at（name 是预制件名，两样都照抄现场），拆设施再写 service；net 写 net（pipe、power、path）
    和 segments（同 roadworks）。拆设施和水电管线要在 approve --t0 里点名（不用对比图），自长建筑不用；地标另写 player_built。
  - relocations[]（可选）搬迁：id、phase、service、from {prefab, at}、to {place: roadside、free 或 shoreline，加对应的位置，可换 prefab}、
    leave（可选，旧址上带不过去、同意不要或以后重装的加建件）。先建新的，验收过才拆旧的；全城只能放一座的先拆后建，
    批准时另用 --gap 点名。线路站点可以写本条编号。
  - roundabouts[]（可选）环岛：id、phase、at、radius（31–120 m）、prefab（单行路）、control（默认 nolights）、legs（validate 会给出，原样填）、
    left_hand、reason（两条主干路相交时必写）。以上三种的展开见 plan_rework.py，例子见 docs/manual/01 §3.6、08 §3.5。
  - districts[] 写了 existing（现名）即改现有行政区：rename 改名，polygon 改界。
  - roadworks[]（可选）改现状道路：id、phase、action（replace、demolish）、segments [{prefab, from, to, controls?, y?, native?}]（照抄
    road_graph，首尾相接，可用 segments 命令取；y 是两端高程，上下叠路时靠它分层）。replace 另写目标 prefab，from→to 是改后的
    行车方向，翻向即同名对调。可写 with（同期配套新路，做一半不放开模拟；拆除线位上铺新路、或要靠本期新路接通时必写）和
    net（road、track）。同一段只能改一次；一期只动一处快速路或主干路。
  - upgrades[]（可选）是道路升级件：id、phase、upgrades、side（left、right、both，相对 from→to），目标写 links（方案新路）或
    segments（现状路）。可用件见 UPGRADE_NAMES；UPGRADE_NAMES_NEW 那几种要带 roadUpgradeEdit 能力的桥。现装桥覆盖写，
    一段路的升级写在一条里。tram 是给道路加电车轨，side 写 both 是双线，单侧是一股、方向同那一侧的车流；能加的路型和
    电车线路要满足什么见 plan_tram.py。
  - 拆除、改建快速路和主干路（改前或改后是这两级）属 T0：approve 用 --t0 点名并用 --compare
    附新旧两张对比图（png、jpg，同一编号写两次）。
  - target（可选，开局的大范围总规必填）：规模依据和本图最多能住的人口、岗位，由 mayor_brief.py target 生成；同目录要有
    市长意向书 <proposal_id>.brief.json。
  - tiles[]：id、phase、tiles [[x, z], ...]（地块内任一点，单条最多 50 个），排在该期最前面。
  次序：买地 → 删线删区和退区（先拆楼后退区） → 原有各步（行政区改名改界同行政区步骤，线路设置紧跟建线）→ settings。

validate 的几何检查（阈值和出处见下面各常量的注释）
  - 快速路与其他道路同层相接：匝道、首尾相接、两幅单行高速并成一条照常放行，其余报错。
  - 轨道与道路同层相交：有轨电车放行；火车轨道与普通道路只警告，与快速路、主干路报错；地铁轨道一律报错。
  - 上下层净空不足：游戏能自动抬高或压低凑够的只警告，凑不够的报错。
  - 弯道急到游戏会拒绝、轨道在节点处折得太急而接不通：报错；节点处说不准能不能接通的警告。
  - 现有轨道读快照的可选块 rail_graph，没有时只提示查不了；新轨道接到现有同类轨道上不算叠置或贴近。
  - 弯道会让车减速、途中有陡坡、与别的路贴得太近、节点太密：警告。
  - 分区框离同期及更早的公园占地不到 8 m：报错并给出让开后的矩形（别的设施同样给矩形，只警告）。地下水泵脚下没有
    地下水、设施压现有市政建筑：报错；含水量偏低、井打在已受污染的水体上、设施压已长出的房屋、岸边设施正面离路远、
    次干路灯控路口过密：警告。
  - 道路、轨道（隧道段除外）、设施、分区压到地图遗迹占地：报错；不足 24 m：警告。桥墩落点离线推不出来，不查。
  - 污染缓冲、下风向与取水口退界：直接用体检（audit_city_systems）判断，critical 报错，high 警告；风向只认对过表的读数。
  - 以上几条新增的报错，给了 --phase 时更早分期只作警告（已经建成，报错会让后续分期编不出工单）。
  - 按实测密度估每期户数、人口、岗位和劳动力（stats.phases[].estimate）；累计岗位远多于劳动力时警告。估算用能用的面积：
    扣掉离可划区道路路边超过 48 m 的部分，重叠的部分只算给先建的框；zone_ha 仍是名义框面积，另给 zone_usable_ha、
    zone_off_road_ha、zone_overlap_ha。这两类面积多到有实际意义时另报 ZONE_OFF_ROAD、ZONE_OVERLAP。
  - 还没建的道路路面压到现有建筑（ROAD_ON_BUILDING）或方案里还没建的设施（ROAD_ON_FACILITY）：警告；高架、隧道段不算。
  - stats.phases[].dead_ends 列出该期建完后主干路、次干路的断头和接通它的分期；全部建完仍断头的报 ROAD_DEAD_END，
    隔 3 期以上才接通的主干路报 ROAD_WAITS_LINK。
  - 本期新建的主干路、快速路（匝道除外）和跨水桥隧，在那一期建完的路网上，没有任何一对起讫点（对外路口、分区和现有房屋
    聚集处）的最快路线经过时报 ROAD_UNUSED；后面某期接通后才有车走的，写明是哪一期。给了 --phase 只查该期，不给时逐期查
    还没建的。按行驶时间估算，不算路口等候、拥堵和公交；车速先用快照 city_facts 里的限速，读不到按分级车速。未实机验证。
  - 开采区：占位建筑按沿路设施参与占地类检查；另查名称与半径（清单在快照 specialized_areas）、资源够不够、水面、陡坡，以及
    与分区、道路、设施、其他开采区、现有建筑和留白的重叠。已经建成的开采区只再查与分区的重叠（资源会采减）。
  - 分区压住富集的沃土、矿石、石油给警告；全案分区 100 ha 以上、某类富集资源没写用法也没画开采区的给警告。
    stats.resources 是逐类对账：富集、可建、方案开发、被分区压住和还空着的公顷数。
  - 步道、天桥、地道（net=path，见 plan_footpath.py）：跨路、跨轨净空不够，平着穿过快速路和铁路，坡度超限，抬起的节点离路中线
    不到 8 m：报错；平着穿过主干路或带灯的路型、端头没接上、地道太浅、桥墩可能落在路上、连上下坡比平面过街绕太多：警告。压到设施、从设施上下穿过同道路。
  - 路口控制：找不到节点、不足三条腿、高速路口设灯或停车、同期重复、进口找不到、禁转把某个进口或出口堵死，报错。进口加宽：
    预制件不对、长度不是 8 的倍数或超过进口链、两头重叠，报错；过短、出口车道变少、整段替换，警告。四车道以上的灯控路口
    进口道没有加宽的合并给一条 APPROACH_NOT_WIDENED 警告。

  - building_upgrades、building_settings、transit[].existing 的字段、离线检查和展开见 plan_buildings.py；building_upgrades 的 remove
    与改建主干路一样要 approve --t0 点名（不要对比图）。upgrades[].remove=true 拆升级件。

phase_steps 返回的步骤：{seq, op_id, source, route, params, expect}
  - params 的键就是候选桥该路由读取的查询参数。路段用 <id>#<序号> 编号，长路会拆成多段。
  - roadside 设施输出 /build/place 加算好的坐标与朝向：桥的 /build/place/roadside 也是用同一公式算出位置后
    走同一放置流程，而它要的路段编号在施工中会变。
  - 分区政策另带 resolve：{"kind": "district", "polygon", "into": ["index", "version"]}。执行时用
    /districts 与 /districts/detail 按多边形找到分区，把编号补进 params。
  - 检查点步骤的 route 为 null：revision 加一、重采，full 体检为 NORMAL 才往下走。
  - expect.kind：net（from、to、mid）、building（at、rotation；岸边设施另有 tolerance_m）、interchange、
    transit_stop、transit_line、district、district_policy、zone、extractor、extractor_area、sim、checkpoint、approach、junction、
    tiles、line_removed、district_removed、district_shape、district_renamed、line_setting、setting、dezone_demolish、dezone、
    removal，以及只看现场、route 为 null 的 ring_ready、relocation_ready、rework_closed（见 plan_rework.py）。
  - 航线步骤 resolve.kind=route_stops：按现场认出各站的实体号补进 stops。
  - 改建步骤一段现状路一步（<id>、<id>#2…，kind=roadwork_replace 或 roadwork_demolish），resolve.kind=cover 按现场
    补路段编号，一步可能分几次发。次序：新路 → 换型 → 拆除 → 升级 → 路口控制；同期新路叠在待拆段上的，该段最先拆。
  - 同期新路的加宽不另出步骤：路段本身换成不对称预制件，expect.toward 写路口坐标（终点须朝它）。整段替换是 approach 步骤
    （/build/road/replace，resolve.kind=approach 补 roads 与 invert）。路口控制是 junction 步骤（mode 一步 <id>，进口一步 <id>#2，
    resolve.kind=junction 补路口和进口路段编号），排在本期道路全部修完、检查点之前。
  - 开采区分两步：<id> 放占位建筑（resolve.kind=lot_road，执行时按现场路段补 road、side、t），<id>#area 按多边形重画
    （resolve.kind=extractor，补 building）。
  - 道路步骤另带 joins_to：[起点一端, 终点一端]，各是一个列表，写明这一端要接上时应当接到谁。元素是前期或本期更早
    步骤里同层道路的 op_id，或 "existing"（外部接入点、立交路端，以及方案里没有路可接、只可能接现有路的情形）。
    这里不看快照，某一端该不该接由执行器按快照判断。

用法
  city_plan.py validate --plan P --snapshot S [--phase N 或 38,58,89-99] [--out F]
  city_plan.py compare --plans A B C [--snapshot S] [--out F]
  city_plan.py render-input --plan P --snapshot S [--only 改建或退区编号 --side old|new] [--out F]
  city_plan.py segments --snapshot S --from x,z --to x,z [--out F]
  city_plan.py approve --plan P --phases 1 --approved-by 市长 --evidence "……" [--t0 编号 --compare 编号=图片]
  city_plan.py check-built --plan P --base 已批准方案 --phases 1 2 [--approval F] [--out F]
      核对已开工各期在新方案里逐字未变，列出差异；有差异返回码 2。changed_to 的变化单列，不算差异。
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import heapq
import json
import math
import operator
import os
import re
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_city_systems  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import city_facts  # noqa: E402
import plan_buildings  # noqa: E402
import plan_clearance  # noqa: E402
import plan_completeness  # noqa: E402
import plan_footpath  # noqa: E402
import plan_piers  # noqa: E402
import plan_review  # noqa: E402
import plan_rework  # noqa: E402
import plan_tram  # noqa: E402
import source_contract as sc  # noqa: E402
import consultation
from _common import (CELL_M, CLASS_CN, CLASS_ORDER, clean_id, dist, dump_json, identity_of, load_json, norm_class, now_iso,  # noqa: E402
                     point_in_polygon, polyline_length, r1, validate_identity)
from audit_city_systems import (POLLUTION_BUFFER, TIA_DEFAULT_BOOTSTRAP_MAX_POP, TIA_DEFAULT_HARD_PCT,  # noqa: E402
                                TIA_DEFAULT_MAX_BLOCKS, WATER_INTAKE_UPSTREAM_M)
from find_buildable_zone import _map_tiles, _slope_grid  # noqa: E402

Point = tuple[float, float]
# 起点、控制点、终点。控制点：直线为 None，二次曲线是一个点，三次曲线是两个点。
Path3 = tuple[Point, Any, Point]

# 以下数值取自候选桥 RequestHandlers.Roads.cs 的 ConnectRoad。
SNAP_M = 8.0            # 默认吸附距离，只看平面距离
MIN_SEGMENT_M = 4.0
MAX_SEGMENT_M = 1500.0 - 2 * SNAP_M  # 桥按吸附后的长度判 1500 m，两端各留一个吸附距离
ELEVATION_RANGE_M = (-30.0, 60.0)
# RequestHandlers.Grid.cs 的过水规则。
WATER_DEPTH_M = 0.05
WATER_APPROACH_M, WATER_END_M, WATER_BRIDGE_ELEV_M = 45.0, 20.0, 5.0
SIM_RUN_MAX_HOURS = 96.0  # RequestHandlers.Meta.cs 的 SimRun
MAX_POLYGON_CORNERS = 32  # RequestHandlers.Meta.cs 的 CreateDistrict
SHORE_FALL = 0.015  # 岸边水面每米落差超过这么多，按平均水位定高的岸边建筑容易被淹；单城样本，初值，待市长确认
SHORELINE_DEPTH_M = 0.2   # RequestHandlers.Placement.cs 的 PlaceShoreline
ROAD_ACCESS_M = 8.4       # 游戏 RoadConnectionSystem：建筑正面中点到路边超过它就接不上路

PORTAL_BEND_M = 48.0  # 隧道口、桥头游戏自己调坡，建成后与方案对不上的长度上限；单城三段是 5、17、43 m，初值，待市长确认
LEVEL_GAP_M = 5.0  # z_layer 每层相差 10 m，高差小于一半算同层
# 认现状路时的分层高差：快照实测路段中间节点偏离两端连线最多约 7 m，再大才算另一层。
DECK_APART_M = 8.0
# 同一段路叠在一起须超过较短者的这一比例或这么长；实测共节点的两段互相伸出最长 59 m、占较短者 54%。
RUNS_INTO_SHARE, RUNS_INTO_M = 0.6, 70.0
COMPARE_SUFFIXES = (".png", ".jpg", ".jpeg")
BUILT_OFFSET_M = 3.0  # 快照里的同名道路中段偏离不超过它，才算方案路段已建成；与 plan_executor 的回读容差一致
ZONE_REACH_M = 6 * CELL_M - CELL_M  # 地块最深 6 格；路离矩形再远就没有整格落进去

CUBIC_TOLERANCE_M = 0.5  # 三次曲线拆成二次小段的最大偏差；执行器回读中段的容差是 3 m
SMOOTH_COS = math.cos(math.radians(1.0))  # 合并小段时，端头切线偏离原曲线不超过 1 度
# 以下几何依据读自游戏（Steam build 26983845）的 Game.dll 反编译结果和 resources.assets 里的原版预制件。
# 各类路网的竖向占用（NetPiecePrefab.m_HeightRange 按构造求并集，即 NetGeometryData.m_DefaultHeightRange、
# m_ElevatedHeightRange）：(地面底, 高架底, 隧道底, 车辆或行人顶, 隧道顶)。/prefabs/info 不返回它，模组预制件按同类取值。
# 高差不够上层底减下层顶时，CourseSplitSystem 的 IsOver/IsUnder 看还差多少：差得比现有高差少，仍按立体交叉处理，再由
# ApplyLimitRange 把新路抬高或压低到够为止（受坡度限制，做不到时预演失败）；差得更多就并成路口或报碰撞。每段起点、终点的标高先定死，
# 端头附近让不动 [实测: 单城，地铁的分段节点挨着地缆，差 3.8 m、要 4 m，单段和成批预演都报 OverlapExisting]。
NET_HEIGHTS_M = {"road": (-0.4, -2.0, -2.0, 5.0, 6.0), "tram": (-0.4, -2.0, -2.0, 5.0, 6.0),
                 "subway": (-0.4, -2.0, -1.7, 4.5, 5.0), "train": (-0.4, -2.5, -2.0, 6.5, 7.0),
                 "path": (-0.2, -1.0, -1.0, 2.0, 3.0),
                 # 地缆的管身高出线位：高压 1–5 m（宽 8 m），低压 6–7 m。它按隧道算，只和地下的路、轨道互相碰。水管、污水管走同一套判断，高度另算，没有查。
                 "cable": (1.0, 1.0, 1.0, 5.0, 5.0), "cable_low": (6.0, 6.0, 6.0, 7.0, 7.0)}
CABLE_SPARE_M = 2.0  # 快照读不到地缆的高程，按方案的埋深推：净空只多出这么点就提醒。初值，待市长确认
DECK_BLUR_M = 0.5    # _deck 与实测高程的误差中位数上限；凑不凑得够差在这以内的不报错
DEEP_DECK_M = {"DrawBridge01": -4.0, "DrawBridge02": -3.7, "DrawBridge03": -6.7}  # 桥身更厚的原版桥
WET_DEPTH_M = 0.2        # CourseSplitSystem.CourseHeightData：水深到这么多，抬起的路要高出水面两倍 ELEVATION_LIMIT_M
ELEVATION_LIMIT_M = 4.0  # NetGeometryData.m_ElevationLimit：离地达到它才是高架或隧道
# 轨道最急弯：ValidationHelpers.ValidateLane 在 TrackLane.m_Curviness > TrackLaneData.m_MaxCurviness 时报 TightCurve。
# 原版车道的 m_MaxCurviness 为火车 1.8、地铁 2.5、有轨电车 10（度/米），半径下限是它的倒数。
TRACK_MAX_CURVINESS = {"train": 1.8, "subway": 2.5, "tram": 10.0}
TRACK_EDGE_M = 300.0  # NetInitializeSystem：轨道单段最长 200×1.5 m；曲率按段的四等分点计算
DOUBLE_TRACK_OFFSET_M = 2.0  # 双线轨道的内侧线偏离中线 2 m，半径更小
# 节点两侧的轨道能否接通：LaneSystem.CreateNodeTrackLanes 用 CalculateCurviness（2·sin(转角/2)/两侧车道端距）与同一个
# m_MaxCurviness 比，超过就不生成连接轨道，也不报错。车道端头从节点往回退多少由 GeometrySystem.CalculateCornerOffset 定：
# 不是直着穿过时至少退 m_MinNodeOffset，NetInitializeSystem 对火车、地铁、有轨电车分别取 10、9、8 m。
TRACK_NODE_OFFSET_M = {"train": 10.0, "subway": 9.0, "tram": 8.0}
# 退到自己的边线与对方边线外扩后的交点还更远时，以交点为准。外扩量是 NetPiecePrefab.m_NodeOffset（原版轨道构件 0.5 到 6 m）
# 加上坡度带来的不到 1 m；实际取哪个构件没有逐一核对，按最大值算出端头最多退多少，连这样都接不上才报错。
TRACK_NODE_SPREAD_M = 7.0
# 道路没有 TightCurve；ValidationHelpers.CheckSegmentShape 在路缘自己折回来时报 InvalidShape，即半径小于半宽。
# 更大的弯按 VehicleUtils.GetMaxDriveSpeed 只影响车速：快速路 240 km/h 时轿车约 154 m、主干路 100 km/h 时
# 公交车约 40 m 以内开始减速。
SLOW_CURVE_M = {"expressway": 150.0, "arterial": 40.0}
# ValidationHelpers.Intersect(Edge, Edge) 不比较共用一个节点的那两个半段；单段最长 200 m，按离接点 100 m 以内算。
SHARED_NODE_M = 100.0
STEEP_WINDOW_M = 50.0  # 途中坡度按这个长度量；地形采样格更大时用格宽
# 经验值，未在本机版本复测：IMPORT_SCHEMA.md（thedevdavid/cities-skylines-2-mcp@6b880489）记录新路落在现有路面内
# 会被游戏无提示丢弃，两侧半宽之和再加 4 m 才可靠。
PARALLEL_CLEAR_M = 4.0
ZERO_EDGE_M = 1.0  # 路缘离坐标零线不到这么远算压上，初值。单城样本：离 2 m 的 5 段都建成
PARALLEL_COS = math.cos(math.radians(20.0))  # 夹角 20 度以内算并行
PARALLEL_MIN_M = 32.0  # 并行不到这么长的，是路口附近的正常情形
# 经验值：CONTRACT.md（333william333/cs2-map-builder@f420321d）记录约 22 m 内的节点会被合并，要求至少 24 m。
# 路更宽时按 CourseSplitSystem.MergePositions 取两处横路的半宽之和：路口范围重叠就并成一个节点。
NODE_SPACING_M = 24.0
# 原版立交（ObjectSubNets）的开放路端几乎都是高速，只有这两座另有两个普通路端。桥的 netEnds 只给坐标，据此认出它们；
# 坐标相对中心、未旋转。
HUB_STREET_ENDS = {
    "Intersection 6 Highway Teardrop Roundabout": ("Small Road Asymmetric", ((103.8, -0.1), (-100.0, 0.2))),
    "Intersection 7 Single-Point Interchange": ("Large Road", ((-83.8, -16.0), (84.2, -16.0)))}
WEAVE_COS = math.cos(math.radians(10.0))  # 匝道与快速路的夹角在 10 度以内，是并入或驶出，不算横穿
# 道路线形（docs/manual/01 §3.2、§3.3）。3 度和窄缝为项目口径，70 度取自 CJJ 37-2012 7.2.3 的平交口交角。
KINK_DEG = 3.0
# 两条单车道匝道的合流、分流口：中心线拉开 12 m 之前，高差或离地超过这两个数，游戏多半按路面重叠拒绝。
# 特拉普 2026-12-24 平地预演，71 组有结论：39 组被拒的都超线，32 组通过的有 8 组也超线。样本的口子离地 1.1–2.2 m、夹角 0–10 度。
THROAT_M, THROAT_RISE_M, THROAT_HEIGHT_M = 12.0, 0.45, 4.1
THROAT_ANGLE_COS = math.cos(math.radians(30.0))  # 夹角更大的是两条路对着或拐着接，不是并排合流
THROAT_SLACK_M = 0.5  # 快照地形几十米一格，坡地上算出的高差有误差，最多放宽这么多
SHARP_DEG = 70.0
STRIP_M = 6 * CELL_M  # 两条平行路之间放不下一排 6 格深的地块，就是窄缝
STRIP_MIN_M = 48.0    # 平行不到这么长的不算
# RoadPrefab.m_HighwayRules 为真、但名字里没有 highway 的原版桥。
HIGHWAY_BRIDGES = ("extradosedbridge01", "liftbridge03", "suspensionbridge02", "golden gate", "grand bridge")

# 分区框要离设施占地一格：压到占地的分区预演是 needs_approval，执行器带批准也不放行（实测 accept02 第三期）。
ZONE_CLEAR_M = CELL_M
ZONE_SPLITS_MAX = 4
SAME_BUILDING_M = 16.0  # 与 plan_executor.BUILDING_NEAR_M 一致：同名建筑比这还近，只能是同一座
# 岸边设施正面离路缘：实测（searoc-accept-02）5 m 能接上水电、8 m 接不上，落点还会相对请求点漂约 13 m。已建成、接得上的
# 两座按本脚本的量法是 5.1 和 5.3 m，告警线取在两个实测值之间。
SHORE_FRONT_GAP_M = 6.0
# 地下水泵脚下的含水量（快照 gridmaps.groundWater 的读数）。实测（searoc-accept-02）脚下为 0 预演直接拒；400–800 能建，
# 产能只有 3.4–4.0 万，3000 以上约 8.7–8.9 万。4000 是项目选址口径（logs/plans/accept02-planner-notes.md §10.3）。
GROUNDWATER_SITE_MIN = 4000.0
# 次干路、支路的灯控路口宜相隔 150 m 以上（docs/manual/01 §3.3）；主干路由路网体检按 400 m 查。
SIGNAL_SPACING_M = 150.0
# 以下密度是单城实测（searoc-accept-02，游戏 1.7.0f1；logs/plans/accept02-planner-notes.md §8、§10 与交接单），按区划框面积算，
# 读数带区间。换城市、换区划资产要重测。没实测过的（高密、混合、低租金、高密商办）不估，单列面积。
HOMES_PER_HA = {"medium": (181.0, 293.0), "low": (9.0, 14.0)}  # 首日口径，建筑升满级约翻倍
PERSONS_PER_HOME = (1.73, 1.93)
JOBS_PER_HA = {("industrial", "low"): (110.0, 126.0), ("industrial", "medium"): (110.0, 126.0),
               ("commercial", "low"): (60.0, 66.0), ("office", "low"): (90.0, 104.0)}
LABOR_SHARE = (0.34, 0.37)  # 劳动力占人口
JOBS_FILLED_MIN = 0.7  # 与 city_facts 的 JOBS_UNFILLED 同一门槛：在岗率不到七成
PAIR_APART_M = 1e5  # 借体检判污染退界时，把各对源与受体隔开的距离
# 地图自带的遗迹、奇石、地标按预制件名认（searoc-accept-02 的 33 处都以 Ruins 开头）。市长 2026-12-24 定：留作景观，
# 道路和建筑让开；24 m（3 格）是项目口径。
SCENERY_PREFIX = "ruins"
SCENERY_CLEAR_M = 3 * CELL_M
# 不对称道路：(顺向车道, 逆向车道, 宽 m)，顺向=从起点到终点。右侧通行存档的 city_facts.roadTypes 实测，宽度与同级对称路相同。
ASYM = {"Small Road Asymmetric": (2, 1, 16.0), "Medium Road Asymmetric": (3, 2, 24.0), "Large Road Asymmetric": (4, 3, 32.0),
        "Large Road Asymmetric - 2+4 lanes": (4, 2, 32.0), "Large Road Asymmetric - 2+5 lanes": (5, 2, 32.0)}
LANES_PER_SIDE = {16.0: 1, 24.0: 2, 32.0: 3}  # 同宽对称路每向车道数
APPROACH_DEG = 30.0   # 进口腿方位角的匹配容差
WIDEN_MIN_M = 24.0    # 加宽段最短长度，也是同一条链两头加宽之间须留的最短长度
# 加宽段宜有的最小长度（docs/manual/15 §2.2）：(一般, 与主干路相交)。
WIDEN_LENGTH_M = {"local": (32.0, 40.0), "collector": (56.0, 72.0), "arterial": (72.0, 96.0)}
TURNS = ("left", "right", "straight")
JUNCTION_MODES = ("lights", "nolights", "stop", "default")
# 道路路面是中线两侧各半个预制件宽度。修到这条路时还悬空的路端按圆头多算半宽；接着别的路、且端头外侧有对方路面
# 盖住的（直着接出去，或两侧都有路拐开）只算到节点为止。两条路拐角相接时外角没有别的路段盖住，两端仍按圆头算。
# 压进占地超过下面这个数才报：建筑正面贴着路边量出来是 0，留 1 m 给坐标与曲线折线的误差。
ROAD_PRESS_TOLERANCE_M = 1.0
END_REACH_M = 32.0  # 离接着别的路的端点这么近的小段才受上一条限制；更远的小段本来就够不到端点外面
# 拆了须重放的关键设施（水、电、排污、医院、消防、学校、车站车库）；与 plan_executor.CRITICAL_WORDS 逐项一致。
CRITICAL_WORDS = ("pumpingstation", "watertower", "powerplant", "powerstation", "windturbine", "transformer", "substation",
                  "sewage", "wastewater", "hospital", "clinic", "firehouse", "firestation", "school", "college",
                  "university", "busdepot", "tramdepot", "subwayyard", "trainyard", "busstation", "tramstation",
                  "subwaystation", "trainstation")
# 最大可生长地块 6×6 格，分区沿路两侧按 6 格深估（docs/manual/05 §0.5）；离路边更远的部分划了也长不出房。
ZONE_DEPTH_M = 6 * CELL_M
# 一期里用不上的面积到 1 公顷（约 4 块最大地块）才报；重叠到 0.25 公顷（一块最大地块）才报。项目口径。
ZONE_OFF_ROAD_MIN_HA = 1.0
ZONE_OVERLAP_MIN_HA = 0.25
DEAD_END_CLASSES = ("arterial", "collector")  # 支路、步行街尽端是正常的
LINK_WAIT_PHASES = 3  # 主干路的一头隔这么多期才接通就提醒，初值
# 以下用于 ROAD_UNUSED，都是初值，待市长确认
CLASS_KMH = {"expressway": 80.0, "arterial": 50.0, "collector": 40.0}  # 读不到限速时按分级取，偏低；其余 30
OD_REACH_M = 400.0  # 住宅和就业地点离路口超过它，当作还没通路，不算起讫点
ROUTE_SLACK = 0.05  # 走这条路比最快路线多花不到 5%，也算有车走

NETS = ("road", "track", "power", "pipe", "path")
UNPHASED = ("phases", "nodes", "reserves", "resource_use", "category_use")  # 不按分期建的部分
PLACES = ("roadside", "shoreline", "free", "interchange", "stop")
LINE_TYPES = ("bus", "tram", "metro", "train", "airplane", "ship", "ferry")
ROUTE_ONLY_TYPES = ("airplane", "ship", "ferry")  # 现装桥的列表端点未必认这些类型名，回读时不带 type 过滤
OUTSIDE_TYPES = {"airplane": "Air", "ship": "Ship", "ferry": "Ship", "train": "Train"}  # 能接外部连接的线路 → 连接类型
OUTSIDE_MATCH_M = 50.0
STATION_REACH_M = 2 * CELL_M  # 站点设施按这个半径认现场建筑
DEZONE_MAX_HA = 15.0  # 一次退区的上限，同 build_campaign.BATCH_HA
GROWABLE_KINDS = ("residential", "commercial", "industrial", "office")  # 快照 buildings 的 kind
# 地图自带的遗迹、奇石和地标拆了还不回去，按预制件名认。
PROTECTED_PREFIXES = ("ruins",)
PROTECTED_WORDS = ("landmark", "monument", "signature")
ROADWORK_ACTIONS = ("replace", "demolish")
ROADWORK_KINDS = ("roadwork_replace", "roadwork_demolish")
UPGRADE_NAMES = ("grass", "trees", "wideSidewalk", "soundBarrier", "parking", "lighting", "medianGrass", "medianTrees", "tram")
UPGRADE_NAMES_NEW = ("busLane", "bikeLane", "forbidBicycles", "zonesOff")  # 要带 roadUpgradeEdit 能力的桥
UPGRADE_GENERAL = ("lighting", "medianGrass", "medianTrees")  # 整段一位，不分左右
T0_CLASSES = ("expressway", "arterial")  # 这两级的拆除、降级，以及动地图自带的，批准时要点名
STOP_ON_ROAD_M = 16.0  # 公交站离路段中线这么近，算在这段路上
NOISE_REACH_M = 50.0   # 快速路旁这个距离内有住宅分区，宜装隔音屏（docs/manual/09）
# 建成后设置和删除。贷款不在此列：每次由市长单独定。
SETTING_KINDS = ("tax", "resource_tax", "budget", "fee", "policy")  # 也是发送次序：资源税按工业税的差额存，须排在税率后面
REMOVAL_KINDS = ("line", "district", *plan_rework.OBJECT_KINDS, "net")
BUDGET_RANGE = (50, 150)  # RequestHandlers.Economy.cs 的 HandleSetServiceBudget 钳到这个范围
FEE_MAX_TIMES = 5  # 本项目的防写错上限，不是游戏上限：收费的滑块范围读不到，桥也不钳制
TILES_MAX = 50  # RequestHandlers.MapTiles.cs 的单次购买上限
SCHEDULES = {"day": "Day", "night": "Night", "day_night": "DayAndNight"}  # 方案写法 → /transit/lines 回读的 schedule
LINE_SETTINGS = ("vehicle", "vehicle_adjustment", "schedule", "fare")  # transit[] 的可选字段，建线后各出一步
UTILITY_READINGS = {"electricity": ("electricityMw", "transformerMw", "batteryMwh"), "water": ("waterCapacity",),
                    "sewage": ("sewageCapacity",)}
UTILITY_SERVICES = tuple(UTILITY_READINGS)
# 垃圾焚烧厂也发电；有这些读数的设施按本职归类，不要求写成 electricity。
OTHER_DUTY_KEYS = ("garbageCapacity", "garbageProcessing", "studentCapacity", "patientCapacity")
BLOCK_M2 = 160.0 * 160.0  # 网格外没有围合道路可数，按 160 m 见方估算街坊
CAPACITY_KEYS = ("electricityMw", "transformerMw", "batteryMwh", "waterCapacity", "sewageCapacity",
                 "studentCapacity", "patientCapacity", "ambulances", "garbageCapacity", "garbageProcessing",
                 "garbageTrucks", "maxWorkers", "upkeep")

# 资源开采区（docs/manual/11 §1.1、§3.1）。类型 → 快照里的资源图层：ore 是必需块 resources，其余在可选块 resource_maps。
RESOURCE_TYPES = {"agriculture": "fertility", "forestry": "forest", "ore": "ore", "oil": "oil", "fish": "fish"}
RESOURCE_LABELS = {"agriculture": "沃土", "forestry": "森林", "ore": "矿石", "oil": "石油", "fish": "鱼类水域"}
RESOURCE_USES = ("develop", "hold", "none")
UNDER_ZONE_TYPES = ("agriculture", "ore", "oil")  # 分区压住这几类给警告
# 以下阈值是项目初值，待市长确认。
RICH_SHARE = 0.25  # 读数达到该图层最大值的这个比例算富集
COVER_ERROR, COVER_WARN = 0.30, 0.60  # 开采区多边形里富集部分的占比
STEEP_PCT, STEEP_SHARE, WET_SHARE = 12.0, 0.20, 0.05
UNDER_ZONE_MIN_HA, UNPLANNED_MIN_HA = 2.0, 20.0
AREA_MAX_CORNERS = 64  # RequestHandlers.SpecializedArea.cs 的 ReshapeSpecializedArea
AREA_MIN_M2 = 1000.0
AREA_STEP_M = 16.0  # 开采区多边形按这个间距取样
EXTRACTOR_ROUTE = "/build/specialized-area"
EXTRACTOR_TOLERANCE_M = 8.0  # 占位建筑落点与方案的偏差，执行器回读和预演用同一个
EXTRACTOR_REACH_M = 500.0    # 清单读不到最大半径时，角点超过它就不放行；项目初值，待市长定

# 施工顺序。车站先于轨道：connect 靠吸附到车站自带的轨道端头接通。
# 先加宽后控制：换路会丢掉进口上的禁转。
R_TILES, R_REMOVE, R_SETTINGS = -2, -1, 100  # 买地最先，删除和退区其次，设置放在每期最后
R_DEMOLISH_FIRST = -0.5  # 同期新路叠在待拆段上：买地、删除之后，铺路之前
(R_INTERCHANGE, R_GATEWAY, R_TRUNK, R_GRID_MAJOR, R_STREET, R_GRID_MINOR, R_UTILITY, R_UTILITY_NET, R_WIDEN, R_CONTROL,
 R_CHECKPOINT, R_PUBLIC, R_STATION, R_DEPOT, R_TRACK, R_LINE, R_DISTRICT, R_ZONE, R_GROWTH) = range(19)


class DataMissing(ValueError):
    """方案里没有这项预制件数据；不估算。"""

    def __init__(self, field: str, prefab: str) -> None:
        super().__init__(f"DATA_MISSING: {field}")
        self.field, self.prefab = field, prefab


@dataclass(frozen=True)
class Piece:
    """一次 /build/road/connect 对应的路段。"""
    op_id: str
    base: str      # 拆段前的编号
    source: str
    phase: int
    net: str
    prefab: str
    road_class: str
    rank: int
    path: Path3
    e1: float
    e2: float
    toward: Point | None = None   # 不对称进口段：终点须朝向的路口
    alt: tuple[str, ...] = ()     # 现场可能已换成的预制件（links[].changed_to，或之后的整段替换），换过仍认作本段已建

    @property
    def prefabs(self) -> tuple[str, ...]:
        """现场认作本段的预制件名，已转小写。"""
        return tuple(name.casefold() for name in (self.prefab, *self.alt))

    @functools.cached_property
    def points(self) -> list[Point]:
        return _polyline(self.path)

    def elevation(self, fraction: float) -> float:
        return self.e1 + (self.e2 - self.e1) * fraction


# ------------------------------------------------------------------ 几何

def _hull(path: Path3) -> list[Point]:
    """贝塞尔的全部控制点，含两端。"""
    a, c, b = path
    return [a, b] if c is None else [a, *c, b] if isinstance(c[0], tuple) else [a, c, b]


def _blossom(points: list[Point], params: list[float]) -> Point:
    """极形式：逐层插值。参数全相同时就是曲线上的点。"""
    for t in params:
        points = [(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t) for p, q in zip(points, points[1:])]
    return points[0]


def _bezier(path: Path3, t: float) -> Point:
    a, c, b = path
    if c is None:
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
    if isinstance(c[0], tuple):
        return _blossom(_hull(path), [t] * 3)
    u = 1.0 - t
    return (u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1])


def _polyline(path: Path3) -> list[Point]:
    return [path[0], path[2]] if path[1] is None else [_bezier(path, i / 64) for i in range(65)]


def _length(path: Path3) -> float:
    return polyline_length(_polyline(path))


def _param(path: Path3, fraction: float) -> float:
    """沿长度的比例 → 贝塞尔参数。"""
    if path[1] is None:
        return fraction
    pts = _polyline(path)
    target, walked = fraction * polyline_length(pts), 0.0
    for i in range(64):
        step = dist(pts[i], pts[i + 1])
        if walked + step >= target:
            return (i + ((target - walked) / step if step else 0.0)) / 64
        walked += step
    return 1.0


def _subpath(path: Path3, t0: float, t1: float) -> Path3:
    """德卡斯特里奥细分：取 [t0, t1] 一段，次数不变，拼接处位置与切线不变。"""
    hull = _hull(path)
    n = len(hull) - 1
    inner = [_blossom(hull, [t0] * (n - k) + [t1] * k) for k in range(1, n)]
    return _bezier(path, t0), None if n == 1 else inner[0] if n == 2 else tuple(inner), _bezier(path, t1)


def _tangent(path: Path3, t: float) -> Point:
    """参数 t 处的单位切线。"""
    hull = _hull(path)
    steps = [(q[0] - p[0], q[1] - p[1]) for p, q in zip(hull, hull[1:])]
    dx, dz = _blossom(steps, [t] * (len(steps) - 1))
    size = math.hypot(dx, dz) or 1.0
    return dx / size, dz / size


def _frame(path: Path3, fraction: float) -> tuple[Point, Point]:
    """某处的位置和单位切线（沿起点到终点方向）。"""
    t = _param(path, fraction)
    return _bezier(path, t), _tangent(path, t)


def _quadratic(path: Path3, t0: float, t1: float) -> tuple[Path3, bool, bool]:
    """三次曲线的 [t0, t1] 一段换成二次曲线：(二次小段, 偏差是否合格, 两端切线是否与原曲线一致)。"""
    part = _subpath(path, t0, t1)
    start, (c1, c2), end = part
    u, v = _tangent(path, t0), _tangent(path, t1)
    turn = u[0] * v[1] - u[1] * v[0]
    gap = end[0] - start[0], end[1] - start[1]
    along = back = -1.0
    if abs(turn) > 1e-6:
        along, back = (gap[0] * v[1] - gap[1] * v[0]) / turn, (u[0] * gap[1] - u[1] * gap[0]) / turn
    # 控制点取两端切线的交点；切线几乎平行时取最接近的二次曲线。
    control = ((start[0] + u[0] * along, start[1] + u[1] * along) if along > 0 and back > 0 else
               tuple((3 * (m + n) - a - b) / 4 for a, m, n, b in zip(start, c1, c2, end)))
    quad = start, control, end
    line = _polyline(quad)
    touching = all(m[0] * n[0] + m[1] * n[1] >= SMOOTH_COS for m, n in ((_tangent(quad, 0.0), u), (_tangent(quad, 1.0), v)))
    return quad, all(_nearest(line, _bezier(part, i / 16))[0] <= CUBIC_TOLERANCE_M for i in range(1, 16)), touching


def _whole(path: Path3, t0: float, t1: float, tightest: float) -> bool:
    """[t0, t1] 能不能只用一个二次小段。偏差合格的二次曲线也可能在一头拐得更急，不许急过 tightest。"""
    quad, close, touching = _quadratic(path, t0, t1)
    return close and touching and _tightest_radius(quad, 16) >= tightest


def _loosest(path: Path3) -> float:
    """拆段后允许的最小半径：最多比原曲线最急处再急两成。"""
    return 0.8 * _tightest_radius(path, 64)


def _splits_fit(path: Path3, splits: list[float]) -> bool:
    """按方案写的比例拆段，每段是否都合格、长度桥都肯收。"""
    marks, tightest, total = [0.0, *splits, 1.0], _loosest(path), _length(path)
    return all(MIN_SEGMENT_M <= (f1 - f0) * total <= MAX_SEGMENT_M and _whole(path, _param(path, f0), _param(path, f1), tightest)
               for f0, f1 in zip(marks, marks[1:]))


def _find_splits(path: Path3, clear: Any) -> list[float] | None:
    """给三次曲线找一组接头，每个都满足 clear(点)，段数最少。找不到返回 None。"""
    steps, tightest, total = 64, _loosest(path), _length(path)
    spots = [i / steps for i in range(steps + 1)]
    params = [_param(path, f) for f in spots]
    free = [i for i in range(1, steps) if clear(_bezier(path, params[i]))] + [steps]
    for shortest in (NODE_SPACING_M, SNAP_M):  # 段太短，路口会并到一起
        came: dict[int, int] = {0: 0}
        ends = [0]
        while ends and steps not in came:
            following = []
            for j in free:
                host = next((i for i in ends if i < j and shortest <= (spots[j] - spots[i]) * total <= MAX_SEGMENT_M
                             and _whole(path, params[i], params[j], tightest)), None) if j not in came else None
                if host is not None:
                    came[j] = host
                    following.append(j)
            ends = following
        if steps in came:
            chain = [came[steps]]
            while chain[-1]:
                chain.append(came[chain[-1]])
            return [spots[i] for i in reversed(chain[:-1])]
    return None


def _quadratics(path: Path3, splits: list[float] | None = None) -> list[Path3]:
    """三次曲线拆成二次小段：接头在原曲线上、切线连续，偏差不超过 CUBIC_TOLERANCE_M。其他曲线原样返回。"""
    if len(_hull(path)) < 4:
        return [path]
    if splits is not None:
        given = [0.0, *(_param(path, f) for f in splits), 1.0]
        return [_quadratic(path, t0, t1)[0] for t0, t1 in zip(given, given[1:])]
    (ax, az), (bx, bz), (cx, cz), (dx, dz) = _hull(path)
    # 二次曲线不会反向弯，先在拐点（一阶与二阶导数平行处）断开。
    p, q, s = (bx - ax, bz - az), (cx - 2 * bx + ax, cz - 2 * bz + az), (dx - 3 * cx + 3 * bx - ax, dz - 3 * cz + 3 * bz - az)
    k0, k1, k2 = p[0] * q[1] - p[1] * q[0], p[0] * s[1] - p[1] * s[0], q[0] * s[1] - q[1] * s[0]
    scale = max(abs(k0), abs(k1), abs(k2))
    if abs(k2) > 1e-9 * scale:
        root = k1 * k1 - 4 * k0 * k2
        turns = [(-k1 + sign * math.sqrt(root)) / (2 * k2) for sign in (-1, 1)] if root > 0 else []
    else:
        turns = [-k0 / k1] if abs(k1) > 1e-9 * scale else []

    def cuts(t0: float, t1: float, depth: int) -> list[float]:
        if depth == 0 or _quadratic(path, t0, t1)[1]:
            return [t1]
        half = (t0 + t1) / 2
        return cuts(t0, half, depth - 1) + cuts(half, t1, depth - 1)

    marks = [0.0, *sorted(t for t in turns if 0 < t < 1), 1.0]
    marks = [0.0, *(t for t0, t1 in zip(marks, marks[1:]) for t in cuts(t0, t1, 6))]

    def size(t0: float, t1: float) -> float:
        return _length(_subpath(path, t0, t1))

    def whole(t0: float, t1: float) -> bool:
        return _whole(path, t0, t1, tightest)

    tightest = _loosest(path)
    # 接头越少、离两端越远越好：短于 4 m 的段桥不收，离起讫处的路不到 8 m 的接头会被桥吸过去。
    i = 1
    while i < len(marks) - 1:
        if whole(marks[i - 1], marks[i + 1]):
            del marks[i]
        else:
            i += 1
    for end, joint, beyond in ((0, 1, 2), (-1, -2, -3)):
        if len(marks) > 2:
            near, far = marks[joint], marks[beyond]
            for _ in range(5):
                middle = (near + far) / 2
                outer, inner = sorted((marks[end], middle)), sorted((middle, marks[beyond]))
                near, far = (middle, far) if size(*inner) >= max(NODE_SPACING_M, size(*outer) / 3) \
                    and whole(*outer) and whole(*inner) else (near, middle)
            marks[joint] = near
    return [_quadratic(path, t0, t1)[0] for t0, t1 in zip(marks, marks[1:])]


def _tightest_radius(path: Path3, steps: int) -> float:
    """最急处的半径。按游戏 NetUtils.CalculateCurviness 的式子，用相邻两点的切线夹角和弦长计算。"""
    worst = 0.0
    for i in range(steps):
        t0, t1 = i / steps, (i + 1) / steps
        u, v = _tangent(path, t0), _tangent(path, t1)
        turn = math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))
        chord = dist(_bezier(path, t0), _bezier(path, t1))
        worst = max(worst, 2 * math.sin(turn / 2) / chord if chord > 1e-6 else math.inf)
    return 1 / worst if worst else math.inf


def _samples(points: list[Point], step: float) -> Iterator[tuple[Point, float]]:
    """沿折线不超过 step 取点，给出 (点, 长度比例)。"""
    total, walked = polyline_length(points) or 1.0, 0.0
    yield points[0], 0.0
    for p, q in zip(points, points[1:]):
        size = dist(p, q)
        n = max(1, math.ceil(size / step))
        for i in range(1, n + 1):
            yield (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n), (walked + size * i / n) / total
        walked += size


def _nearest(points: list[Point], p: Point) -> tuple[float, float]:
    """点到折线的距离，以及最近处的长度比例。"""
    walked, best, reached = 0.0, math.inf, 0.0
    for a, b in zip(points, points[1:]):
        dx, dz = b[0] - a[0], b[1] - a[1]
        sq = dx * dx + dz * dz
        t = 0.0 if sq == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / sq))
        gap = math.hypot(a[0] + dx * t - p[0], a[1] + dz * t - p[1])
        size = math.sqrt(sq)
        if gap < best:
            best, reached = gap, walked + size * t
        walked += size
    return best, reached / (walked or 1.0)


def _hits_rect(a: Point, b: Point, rect: tuple[float, float, float, float]) -> bool:
    """线段与矩形（含边）是否相交。"""
    lo, hi = 0.0, 1.0
    for start, end, low, high in ((a[0], b[0], rect[0], rect[2]), (a[1], b[1], rect[1], rect[3])):
        delta = end - start
        if delta == 0:
            if not low <= start <= high:
                return False
            continue
        t0, t1 = sorted(((low - start) / delta, (high - start) / delta))
        lo, hi = max(lo, t0), min(hi, t1)
    return lo <= hi


def _cross(a: Point, b: Point, c: Point, d: Point) -> tuple[float, float] | None:
    """两线段交点在各自上的比例；平行或不相交返回 None。"""
    rx, rz, sx, sz = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    turn = rx * sz - rz * sx
    if abs(turn) <= 1e-9 * math.hypot(rx, rz) * math.hypot(sx, sz):  # 斜向共线的两段，舍入后叉积不会正好是 0
        return None
    qx, qz = c[0] - a[0], c[1] - a[1]
    t, u = (qx * sz - qz * sx) / turn, (qx * rz - qz * rx) / turn
    return (t, u) if 0 <= t <= 1 and 0 <= u <= 1 else None


def _clipped_area(polygon: list[Point], rect: tuple[float, float, float, float]) -> float:
    """凸多边形落在轴对齐矩形内的面积。"""
    for axis, limit, sign in ((0, rect[0], 1), (0, rect[2], -1), (1, rect[1], 1), (1, rect[3], -1)):
        kept: list[Point] = []
        for p, q in zip(polygon, polygon[1:] + polygon[:1]):
            inside, following = sign * (p[axis] - limit), sign * (q[axis] - limit)
            if inside >= 0:
                kept.append(p)
            if inside * following < 0:
                t = inside / (inside - following)
                kept.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        polygon = kept
    return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def _rect(values: list[float]) -> tuple[float, float, float, float]:
    x0, z0, x1, z1 = map(float, values)
    return min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1)


def _bbox(points: list[Point]) -> tuple[float, float, float, float]:
    xs, zs = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(zs), max(xs), max(zs)


def _xz(value: Any) -> Point:
    return float(value[0]), float(value[1])


def _r(value: float) -> float:
    return round(float(value), 3) + 0.0


# ------------------------------------------------------------------ 读取与格式检查

def load_plan(path: str | Path) -> dict[str, Any]:
    plan = load_json(str(path))
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        raise ValueError("BAD_PLAN: 总规文件须为 JSON 对象，且 schema_version=1")
    return plan


def plan_sha256(plan: dict[str, Any]) -> str:
    """方案内容指纹；run_id 与 revision 随重采变化，不计入。"""
    body = {k: v for k, v in plan_rework.raw(plan).items() if k not in ("run_id", "revision")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _snapshot_sha256(snapshot: dict[str, Any]) -> str:
    # 与 capture_snapshot.write_snapshot 落盘的字节一致。
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _is_xz(v: Any) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(map(_is_num, v))


def _is_polygon(v: Any) -> bool:
    return isinstance(v, list) and len(v) >= 3 and all(map(_is_xz, v))


def _is_axis(v: Any) -> bool:
    return (isinstance(v, list) and len(v) >= 2 and all(map(_is_num, v))
            and all(a < b for a, b in zip(v, v[1:])))


def _is_share(v: Any) -> bool:
    return _is_num(v) and 0 <= v <= 1


def _one_of(*allowed: str) -> Any:
    return lambda v: isinstance(v, str) and v in allowed


def _is_policies(v: Any) -> bool:
    return isinstance(v, list) and all(
        isinstance(p, dict) and _is_text(p.get("name")) and isinstance(p.get("active", True), bool)
        and _is_num(p.get("adjustment", 0)) for p in v)


def _named_density(zone: str) -> str | None:
    """区划名里写明的密度。LowRent（低租金住房）里的 Low 不是密度。"""
    if "high" in zone.lower():
        return "high"
    found = re.search(r"(?<![a-z])(low|medium)(?![a-z]|\s*rent)", zone.lower())
    return found[1] if found else None


def _is_dense_housing(zone: dict[str, Any]) -> bool:
    """商业、办公、工业高密不受住宅的街坊和人口上限约束；认不出类别的按住宅从严。"""
    name = zone["zone"].lower()
    return zone["density"] == "high" and (any(word in name for word in ("residential", "housing", "mixed"))
                                          or not any(word in name for word in ("commercial", "office", "industrial")))


def _line_stops(line: dict[str, Any]) -> list[str]:
    """桥会去掉末尾重复的首站。"""
    stops = line["stops"]
    return stops[:-1] if len(stops) >= 3 and stops[0] == stops[-1] else stops


def outside_point(ref: str) -> Point | None:
    """"@x,z" 指该处的外部连接；写法不对返回 None。"""
    try:
        x, z = (float(v) for v in ref.removeprefix("@").split(","))
    except ValueError:
        return None
    return (x, z) if ref.startswith("@") and math.isfinite(x) and math.isfinite(z) else None


def is_route(line: dict[str, Any]) -> bool:
    """航空线和货运线走 /transit/routes/create，其余走 /transit/lines/create。"""
    return line["type"] == "airplane" or bool(line.get("cargo"))


def is_protected(prefab: Any) -> bool:
    name = str(prefab).casefold()
    return name.startswith(PROTECTED_PREFIXES) or any(word in name for word in PROTECTED_WORDS)


def is_growable(prefab: Any, kind: Any) -> bool:
    """划了住宅、商业、工业、办公区以后自己长出来的楼：施工要用地就直接拆，不报批、不还（市长 2026-12-25）。

    标志性建筑和地标不算。长出来的楼名字都以地块尺寸结尾（如 _5x6）；不带的按设施对待：开采区主楼在桥里也报
    industrial，有的标志性建筑（如 CN_SkylinePalace）名字里认不出来。
    """
    return (kind in GROWABLE_KINDS and not is_protected(prefab)
            and re.search(r"_\d+x\d+$", str(prefab)) is not None)


def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """两个轴向矩形有没有公共面积；贴边不算。"""
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _is_demolish(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(e, dict) and _is_text(e.get("prefab")) and _is_xz(e.get("at")) for e in v)


def _is_rect(v: Any) -> bool:
    return (isinstance(v, list) and len(v) == 4 and all(map(_is_num, v))
            and abs(v[2] - v[0]) >= CELL_M and abs(v[3] - v[1]) >= CELL_M)


def _is_segments(v: Any) -> bool:
    """现状路段清单：照抄 road_graph 的 prefab、start、end、controls。"""
    return isinstance(v, list) and bool(v) and all(
        isinstance(s, dict) and _is_text(s.get("prefab")) and _is_xz(s.get("from")) and _is_xz(s.get("to"))
        and (s.get("controls") is None or isinstance(s["controls"], list) and len(s["controls"]) == 2
             and all(map(_is_xz, s["controls"])))
        and isinstance(s.get("native", False), bool)
        and (s.get("y") is None or isinstance(s["y"], list) and len(s["y"]) == 2 and all(map(_is_num, s["y"]))) for s in v)


def _is_texts(v: Any) -> bool:
    return isinstance(v, list) and bool(v) and all(map(_is_text, v))


def _is_water_edges(v: Any) -> bool:
    return isinstance(v, dict) and all(_is_xz(span) and span[0] <= span[1] for span in v.values())


def _is_place(v: Any) -> bool:
    return isinstance(v, dict) and v.get("place") in ("roadside", "free", "shoreline") and (v.get("prefab") is None or _is_text(v["prefab"]))


def _is_approaches(v: Any) -> bool:
    return isinstance(v, list) and bool(v) and all(
        isinstance(a, dict) and _is_num(a.get("bearing"))
        and (a.get("ban") is None or isinstance(a["ban"], list) and all(t in TURNS for t in a["ban"]))
        and a.get("crosswalk") in (None, "add", "remove") and (a.get("ban") is not None or a.get("crosswalk") is not None)
        for a in v)


def _bearing(u: Point) -> float:
    """单位向量的方位角：0 为 +z，90 为 +x。"""
    return math.degrees(math.atan2(u[0], u[1])) % 360


def _off(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


_REQUIRED = {
    "phases": {"no": _is_int},
    "nodes": {"x": _is_num, "z": _is_num},
    "links": {"net": _one_of(*NETS), "prefab": _is_text, "from": _is_text, "to": _is_text},
    "grids": {"origin": _is_xz, "xs": _is_axis, "zs": _is_axis, "minor": _is_text},
    "facilities": {"service": _is_text, "place": _one_of(*PLACES)},
    "transit": {"type": _one_of(*LINE_TYPES), "stops": lambda v: isinstance(v, list) and all(map(_is_text, v))},
    "districts": {"polygon": lambda v: _is_polygon(v) and len(v) <= MAX_POLYGON_CORNERS},
    "zones": {"zone": _is_text, "density": _one_of("low", "medium", "high"), "rect": _is_rect},
    "reserves": {"kind": _one_of("waterfront", "green", "corridor"), "polygon": _is_polygon},
    "extractions": {"type": _one_of(*RESOURCE_TYPES), "variant": _is_text, "link": _is_text, "side": _one_of("left", "right"),
                    "t": _is_share, "polygon": lambda v: _is_polygon(v) and len(v) <= AREA_MAX_CORNERS},
    "resource_use": {"type": _one_of(*RESOURCE_TYPES), "use": _one_of(*RESOURCE_USES)},
    "category_use": {"type": _one_of(*plan_completeness.CATEGORIES), "use": _one_of(*plan_completeness.USES)},
    "widens": {"at": _is_xz, "bearing": _is_num, "prefab": _is_text, "length": _is_num},
    "junctions": {"at": _is_xz},
    "settings": {"kind": _is_text, "key": _is_text, "value": lambda v: v is not None, "reason": _is_text},
    "removals": {"kind": _one_of(*REMOVAL_KINDS), "name": _is_text},
    "tiles": {"tiles": lambda v: isinstance(v, list) and 0 < len(v) <= TILES_MAX and all(map(_is_xz, v))},
    "roadworks": {"action": _one_of(*ROADWORK_ACTIONS), "segments": _is_segments},
    "upgrades": {"upgrades": lambda v: _is_texts(v) and len(set(v)) == len(v)
                 and set(v) <= {*UPGRADE_NAMES, *UPGRADE_NAMES_NEW}},
    "dezones": {"rect": _is_rect, "from": _is_texts},
    "relocations": {"service": _is_text, "from": lambda v: plan_rework._is_spot(v, _is_xz), "to": _is_place},
    "roundabouts": {"at": _is_xz, "radius": _is_num, "prefab": _is_text},
    **plan_buildings.REQUIRED,
}
PHASED = frozenset(_REQUIRED) - set(UNPHASED)  # 条目都写 phase 的部分
_OPTIONAL = {
    "phases": {"population_add_max": lambda v: type(v) is int and v >= 0,
               "growth_window_hours": lambda v: _is_num(v) and v >= 0},
    "nodes": {"elev": lambda v: _is_num(v) and ELEVATION_RANGE_M[0] <= v <= ELEVATION_RANGE_M[1], "gateway": _is_text},
    "links": {"control": _is_xz, "controls": lambda v: isinstance(v, list) and len(v) == 2 and all(map(_is_xz, v)),
              "splits": lambda v: isinstance(v, list) and all(_is_num(f) and 0 < f < 1 for f in v) and all(a < b for a, b in zip(v, v[1:])),
              "ramp": lambda v: isinstance(v, bool), "z_layer": lambda v: v in sc.Z_LAYER_OFFSETS_M,
              "class": _one_of("expressway", "arterial", "collector", "local"), "changed_to": _is_texts},
    "grids": {"angle_deg": _is_num, "major": _is_text, "water": _one_of("skip", "bridge"),
              "water_edges": _is_water_edges,
              "major_x": lambda v: isinstance(v, list) and all(map(_is_num, v)),
              "major_z": lambda v: isinstance(v, list) and all(map(_is_num, v))},
    "facilities": {"rotation": _is_num, "prefab": _is_text, "link": _is_text},
    "transit": {"depot": _is_text, "name": lambda v: _is_text(v) and len(v) <= 64,
                "fare": lambda v: type(v) is int and v >= 0, "schedule": _one_of(*SCHEDULES), "vehicle": _is_text,
                "carriage": _is_text, "vehicle_adjustment": _is_num, "cargo": lambda v: isinstance(v, bool),
                "existing": _is_text, "suspended": lambda v: isinstance(v, bool)},
    "districts": {"policies": _is_policies, "existing": _is_text, "rename": lambda v: _is_text(v) and len(v) <= 64},
    "settings": {"adjustment": _is_num},
    "removals": {"type": _one_of(*LINE_TYPES), "at": _is_xz, "service": _is_text, "player_built": _is_text},
    "relocations": {"leave": lambda v: isinstance(v, list) and all(map(_is_text, v)), "player_built": _is_text},
    "roundabouts": {"control": _one_of(*plan_rework.RING_CONTROLS), "legs": _is_segments,
                    "left_hand": lambda v: isinstance(v, bool), "reason": _is_text},
    "reserves": {"z_layer": lambda v: v in sc.Z_LAYER_OFFSETS_M, "phase": _is_int,
                 "use": _one_of(*plan_completeness.USES), "reason": lambda v: isinstance(v, str)},
    "resource_use": {"phase": _is_int, "reason": _is_text},
    "category_use": {"phase": _is_int, "reason": lambda v: isinstance(v, str),
                     "name": lambda v: _is_text(v) and len(v) <= 64},
    "junctions": {"mode": _one_of(*JUNCTION_MODES), "approaches": _is_approaches},
    "roadworks": {"prefab": _is_text, "with": _is_texts, "net": _one_of("road", "track")},
    "upgrades": {"side": _one_of("left", "right", "both"), "links": _is_texts, "segments": _is_segments,
                 "remove": lambda v: isinstance(v, bool)},
    "dezones": {"demolish": _is_demolish},
    **plan_buildings.OPTIONAL,
}


def _format_errors(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """字段、编号和引用检查。几何展开以这里通过为前提。"""
    plan, errors = plan_rework.raw(plan), []

    def bad(code: str, message: str, item: Any = None) -> None:
        errors.append({"code": code, "ids": [item] if item is not None else [], "phase": None, "message": message})

    if "_expanded" in plan:
        bad("BAD_FIELD", "_expanded 由程序展开施工步骤时生成，不能写进总规文件")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(plan.get("proposal_id") or "")):
        bad("BAD_FIELD", "proposal_id 会用作文件名，只能含字母、数字、点、下划线和连字符")
    for code in validate_identity(identity_of(plan)):
        bad("BAD_FIELD", f"方案身份不完整：{code}")
    target = plan.get("target")
    if target is not None and not (
            isinstance(target, dict) and target.get("basis") in ("capacity", "population")
            and all(isinstance(target.get(k), list) and len(target[k]) == 3 and all(map(_is_num, target[k]))
                    for k in ("max_population", "max_jobs"))
            and isinstance(target.get("computed_from"), dict) and _is_text(target["computed_from"].get("snapshot_sha256"))
            and _is_text(target.get("mayor"))
            and (target["basis"] == "capacity" or _is_num(target.get("population")) and target["population"] > 0)):
        bad("BAD_FIELD", "target 须由 mayor_brief.py target 生成：basis、max_population、max_jobs（各三个数）、"
            "computed_from、mayor，指定人口时另有 population")
    prefabs = plan.get("prefabs", {})
    if not isinstance(prefabs, dict) or not all(isinstance(info, dict) for info in prefabs.values()):
        bad("BAD_FIELD", "prefabs 须为对象：预制件名 → /prefabs/info 响应")
        return errors
    for name in _REQUIRED:
        items = plan.get(name, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            bad("BAD_FIELD", f"{name} 须为对象数组")
    if errors:
        return errors

    phases = [p.get("no") for p in plan.get("phases", [])]
    if not phases or phases != list(range(1, len(phases) + 1)):
        bad("BAD_FIELD", "phases[].no 须从 1 起连续编号")
    seen: set[str] = set()
    for name, required in _REQUIRED.items():
        for i, item in enumerate(plan.get(name, [])):
            label = item.get("id") if name != "phases" else f"phase:{item.get('no')}"
            if not _is_text(label) or "#" in label or "/" in label:
                bad("BAD_FIELD", f"{name}[{i}].id 不能为空，也不能含 # 或 /")
                continue
            if label in seen:
                bad("DUPLICATE_ID", f"编号 {label} 重复", label)
            seen.add(label)
            for field, valid in required.items():
                if field == "polygon" and name == "districts" and item.get("existing") and item.get(field) is None:
                    continue  # 只改名的现有行政区不用给框
                if not valid(item.get(field)):
                    bad("BAD_FIELD", f"{label}.{field} 缺失或取值无效：{item.get(field)!r}", label)
            for field, valid in _OPTIONAL.get(name, {}).items():
                if item.get(field) is not None and not valid(item[field]):
                    bad("BAD_FIELD", f"{label}.{field} 取值无效：{item[field]!r}", label)
            if name not in UNPHASED and item.get("phase") not in phases:
                bad("BAD_FIELD", f"{label}.phase 不在 phases 里：{item.get('phase')!r}", label)
    if errors:
        return errors
    plan_rework.format_errors(plan, sys.modules[__name__], bad)
    if errors:
        return errors

    plan = plan_rework.expanded(plan)
    nodes = {n["id"] for n in plan.get("nodes", [])}
    for link in plan.get("links", []):
        for end in ("from", "to"):
            if link[end] not in nodes:
                bad("UNKNOWN_REF", f"{link['id']}.{end} 引用的节点 {link[end]} 不存在", link["id"])
        if link.get("control") and link.get("controls"):
            bad("BAD_FIELD", f"{link['id']} 的 control 与 controls 只能写一个", link["id"])
        if link.get("ramp") and not (link["net"] == "road" and (_is_oneway(link["prefab"]) or _is_ramp(link["prefab"]))):
            bad("BAD_FIELD", f"{link['id']}.ramp 只能用在单行路上，{link['prefab']} 不是", link["id"])
        for name in link.get("changed_to") or []:
            layers = ((prefabs.get(name) or {}).get("network") or {}).get("layers")
            why = ("只能用在道路上" if link["net"] != "road" else
                   f"的 {name} 不在 prefabs 里，把它的 cs2_prefab_info 响应填进去" if name not in prefabs else
                   f"的 {name} 不是道路（{layers}）" if layers and "Road" not in re.split(r"[,\s]+", str(layers)) else
                   f"的 {name} 与 {link['prefab']} 一个单行、一个双向，changed_to 不收；" + _BY_REPLACE if _one_way(name) != _one_way(link["prefab"]) else
                   f"的 {name} 与 {link['prefab']} 一个是快速路、一个不是，不会是换的型；要在旧路上新建，改写 roadworks 的 replace 或先拆"
                   if _is_expressway(name) != _is_expressway(link["prefab"]) else "")
            if why:
                bad("BAD_FIELD", f"{link['id']}.changed_to {why}", link["id"])
        if link.get("splits") is not None and {link["from"], link["to"]} <= nodes and not (
                link.get("controls") and _splits_fit(_link_path(plan, link)[0], link["splits"])):
            bad("BAD_FIELD", f"{link['id']}.splits 与线形对不上：它只配合 controls 使用，拆出的每段还要贴合原曲线。删掉它再跑 validate，需要时会给出新值",
                link["id"])
    edges = {link["id"]: link["net"] for link in plan.get("links", [])}
    for grid in plan.get("grids", []):
        keys = [key for key, *_ in _grid_edges(grid)]
        edges.update({f"{grid['id']}/{key}": "road" for key in keys})
        for axis, field in (("xs", "major_x"), ("zs", "major_z")):
            for value in grid.get(field) or []:
                if value not in grid[axis]:
                    bad("BAD_FIELD", f"{grid['id']}.{field} 的 {value} 不在 {axis} 里", grid["id"])
        if (grid.get("major_x") or grid.get("major_z")) and not grid.get("major"):
            bad("BAD_FIELD", f"{grid['id']} 列了 major_x/major_z，但没有 major 预制件", grid["id"])
        for key in set(grid.get("water_edges") or {}) - set(keys):
            bad("UNKNOWN_REF", f"{grid['id']}.water_edges 的 {key} 不是这个网格的边", grid["id"])
    facilities = {f["id"]: f for f in plan.get("facilities", [])}
    for f in facilities.values():
        beside = f["place"] in ("roadside", "stop")
        if beside and (f.get("side") not in ("left", "right") or not _is_share(f.get("t")) or not f.get("link")):
            bad("BAD_FIELD", f"{f['id']} 沿路放置，须给 link、side（left/right）和 t（0–1）", f["id"])
        if not beside and not (_is_num(f.get("x")) and _is_num(f.get("z"))):
            bad("BAD_FIELD", f"{f['id']} 须给 x、z", f["id"])
        if f["place"] in ("free", "interchange") and not _is_num(f.get("rotation")):
            bad("BAD_FIELD", f"{f['id']} 须给 rotation：正面朝向，0 朝北（+z），90 朝东（+x）", f["id"])
        if f["place"] == "stop" and f["service"] not in ("bus", "tram"):
            bad("BAD_FIELD", f"{f['id']} 是路边站牌，service 须为 bus 或 tram", f["id"])
        if f["place"] != "stop" and not f.get("prefab"):
            bad("BAD_FIELD", f"{f['id']}.prefab 缺失", f["id"])
        if f.get("link") is not None and edges.get(f["link"]) != "road":
            bad("UNKNOWN_REF", f"{f['id']}.link 引用的道路 {f['link']} 不存在", f["id"])
    for item in plan.get("extractions", []):
        if edges.get(item["link"]) != "road":
            bad("UNKNOWN_REF", f"{item['id']}.link 引用的道路 {item['link']} 不存在", item["id"])
    for item in plan.get("junctions", []):
        if item.get("mode") is None and item.get("approaches") is None:
            bad("BAD_FIELD", f"{item['id']} 的 mode 和 approaches 至少给一个", item["id"])
        bearings = [a["bearing"] for a in item.get("approaches") or []]
        if any(_off(a, b) <= APPROACH_DEG for i, a in enumerate(bearings) for b in bearings[i + 1:]):
            bad("BAD_FIELD", f"{item['id']}.approaches 有两条的方位角相差不到 {APPROACH_DEG:.0f} 度，是同一个进口", item["id"])
    used: set[str] = set()
    for item in plan.get("resource_use", []):
        if item["type"] in used:
            bad("BAD_FIELD", f"resource_use 里 {item['type']} 写了两条，每类只写一条", item["id"])
        used.add(item["type"])
        if item["use"] == "none" and not _is_text(item.get("reason")):
            bad("BAD_FIELD", f"{item['id']}.use 为 none 时须写 reason：为什么不开发", item["id"])
    for line in plan.get("transit", []):
        for ref in [*(r for r in line["stops"] if not r.startswith("@")), *([line["depot"]] if line.get("depot") else [])]:
            if ref not in facilities:
                bad("UNKNOWN_REF", f"{line['id']} 引用的设施 {ref} 不存在", line["id"])
        for ref in (r for r in line["stops"] if r.startswith("@")):
            if outside_point(ref) is None:
                bad("BAD_FIELD", f"{line['id']} 的站点 {ref} 须写成 @x,z", line["id"])
            elif line["type"] not in OUTSIDE_TYPES:
                bad("BAD_FIELD", f"{line['id']} 是 {line['type']} 线，不能接外部连接 {ref}", line["id"])
        if line.get("cargo") and line["type"] not in ("train", "airplane", "ship"):
            bad("BAD_FIELD", f"{line['id']}：{line['type']} 线没有货运，cargo 只用于 train、airplane、ship", line["id"])
        stops = _line_stops(line)
        if line.get("existing") is not None:
            continue  # 不重画线，见 plan_buildings
        if not 2 <= len(stops) <= 100:
            bad("BAD_FIELD", f"{line['id']} 须有 2–100 个站", line["id"])
        elif any(a == b for a, b in zip(stops, stops[1:] + stops[:1])):
            bad("BAD_FIELD", f"{line['id']} 的相邻两站（含首尾）不能是同一站，桥会拒绝", line["id"])
        for ref in line["stops"]:
            stop = facilities.get(ref, {})
            if stop.get("place") == "stop" and stop["service"] != line["type"]:
                bad("BAD_FIELD", f"{line['id']} 是 {line['type']} 线，不能停 {stop['service']} 站牌 {ref}", line["id"])
    for zone in plan.get("zones", []):
        named = _named_density(zone["zone"])
        if named and named != zone["density"]:
            bad("ZONE_DENSITY_MISMATCH", f"{zone['id']} 的区划名 {zone['zone']} 是 {named} 密度，density 却写 {zone['density']}",
                zone["id"])
    _check_change_fields(plan, bad)
    plan_buildings.check_fields(plan, bad)
    _check_roadwork_fields(plan, bad)
    _check_dezone_fields(plan, bad)
    return errors


def _check_dezone_fields(plan: dict[str, Any], bad: Any) -> None:
    for item in plan.get("dezones", []):
        rect, cleared = _rect(item["rect"]), {name.casefold() for name in item["from"]}
        x0, z0, x1, z1 = rect
        near = x0 - ZONE_DEPTH_M, z0 - ZONE_DEPTH_M, x1 + ZONE_DEPTH_M, z1 + ZONE_DEPTH_M
        for entry in item.get("demolish") or []:
            x, z = _xz(entry["at"])
            if not (near[0] <= x <= near[2] and near[1] <= z <= near[3]):
                bad("BAD_FIELD", f"{item['id']}.demolish 的 {entry['prefab']} 离退区框超过 {ZONE_DEPTH_M:.0f} m，不归这次退区",
                    item["id"])
        for zone in plan.get("zones", []):
            if zone["phase"] >= item["phase"] and zone["zone"].casefold() in cleared and _rects_overlap(rect, _rect(zone["rect"])):
                bad("BAD_FIELD", f"{zone['id']} 在 {item['id']} 退区后又划回 {zone['zone']}，回读分不清退没退；换区划或缩小框",
                    item["id"])


def _check_roadwork_fields(plan: dict[str, Any], bad: Any) -> None:
    links = {link["id"]: link for link in plan.get("links", [])}
    grids = {grid["id"]: grid for grid in plan.get("grids", [])}
    for item in plan.get("roadworks", []):
        name, segments = item["id"], item["segments"]
        if item["action"] == "replace" and not item.get("prefab"):
            bad("BAD_FIELD", f"{name} 改建须写目标 prefab", name)
        if "/" not in name and any(dist(_xz(a["to"]), _xz(b["from"])) > SNAP_M for a, b in zip(segments, segments[1:])):  # 环岛的几条腿不相接
            bad("BAD_FIELD", f"{name}.segments 须首尾相接：上一段的 to 就是下一段的 from", name)
        for ref in item.get("with") or []:
            road = links.get(ref) or grids.get(ref)
            if road is None or road["phase"] != item["phase"]:
                bad("UNKNOWN_REF", f"{name}.with 的 {ref} 须是同一期的新路（links 或 grids）", name)
    for item in plan.get("upgrades", []):
        name = item["id"]
        if bool(item.get("links")) == bool(item.get("segments")):
            bad("BAD_FIELD", f"{name} 的 links（方案新路）和 segments（现状路）须写一种", name)
        for ref in item.get("links") or []:
            link = links.get(ref)
            if link is None or link["net"] != "road" or link["phase"] > item["phase"]:
                bad("BAD_FIELD", f"{name}.links 的 {ref} 须是本期或更早的道路", name)


def _check_change_fields(plan: dict[str, Any], bad: Any) -> None:
    """建成后设置、删除和改现有行政区的字段组合。"""
    knobs: set[tuple[Any, ...]] = set()
    for item in plan.get("settings", []):
        item_id, kind, value = item["id"], item["kind"], item["value"]
        if kind == "loan":
            bad("LOAN_NOT_ALLOWED", f"{item_id}：贷款不写进方案，每次由市长单独定", item_id)
            continue
        if kind not in SETTING_KINDS:
            bad("BAD_FIELD", f"{item_id}.kind 只能是 {'、'.join(SETTING_KINDS)}", item_id)
            continue
        fits = isinstance(value, bool) if kind == "policy" else _is_num(value) and value >= 0 if kind == "fee" else _is_int(value)
        if not fits:
            bad("BAD_FIELD", f"{item_id}.value 取值无效：{value!r}（政策写 true/false，收费写非负数，其余写整数）", item_id)
        if item.get("adjustment") is not None and (kind != "policy" or value is not True):
            bad("BAD_FIELD", f"{item_id}.adjustment 只用于开启带滑块的政策", item_id)
        knob = (item["phase"], kind, item["key"].casefold())
        if knob in knobs:
            bad("DUPLICATE_SETTING", f"{item_id}：第 {item['phase']} 期把 {kind} {item['key']} 写了两次", item_id)
        knobs.add(knob)
    removed: set[tuple[Any, ...]] = set()
    for item in plan.get("removals", []):
        if item["kind"] == "line" and not item.get("type"):
            bad("BAD_FIELD", f"{item['id']} 删线路须写 type", item["id"])
        if item["kind"] not in ("line", "district"):
            continue
        target = (item["phase"], item["kind"], item.get("type") if item["kind"] == "line" else None, item["name"])
        if target in removed:
            bad("BAD_FIELD", f"{item['id']}：第 {item['phase']} 期把 {item['name']} 删了两次", item["id"])
        removed.add(target)
    for line in plan.get("transit", []):
        if line.get("carriage") and not line.get("vehicle"):
            bad("BAD_FIELD", f"{line['id']}.carriage 须和 vehicle 一起写", line["id"])
        if line.get("vehicles") is not None:
            bad("BAD_FIELD", f"{line['id']}.vehicles：桥不能按辆数设置车辆，只能写车辆数滑块的原始值 vehicle_adjustment", line["id"])
        name = line.get("name") or line["id"]
        if any(phase < line["phase"] and kind == "line" and (of, was) == (line["type"], name) for phase, kind, of, was in removed):
            bad("BAD_FIELD", f"{line['id']} 与更早分期删掉的线路同名：改线须把删旧线和建新线放在同一期", line["id"])
    edited: set[tuple[int, str]] = set()
    for district in plan.get("districts", []):
        item_id, existing = district["id"], district.get("existing")
        if not existing:
            if district.get("rename") is not None:
                bad("BAD_FIELD", f"{item_id}.rename 只用于改现有行政区，须同时写 existing", item_id)
            continue
        if district.get("policies"):
            bad("BAD_FIELD", f"{item_id} 改现有行政区只支持改名和改界，不带 policies", item_id)
        if district.get("rename") is None and district.get("polygon") is None:
            bad("BAD_FIELD", f"{item_id} 须给 rename（改名）或 polygon（改界）", item_id)
        if district.get("rename") == existing:
            bad("BAD_FIELD", f"{item_id}.rename 与 existing 相同", item_id)
        if (district["phase"], existing) in edited:
            bad("BAD_FIELD", f"{item_id}：第 {district['phase']} 期把行政区 {existing} 改了两次", item_id)
        edited.add((district["phase"], existing))
        if any(phase <= district["phase"] and kind == "district" and was == existing for phase, kind, _, was in removed):
            bad("BAD_FIELD", f"{item_id} 要改的行政区 {existing} 在本期或更早已经删掉", item_id)


# ------------------------------------------------------------------ 展开

def _grid_edges(grid: dict[str, Any]) -> Iterator[tuple[str, bool, Point, Point]]:
    """逐边给出 (编号, 是否主线, 起点, 终点)，坐标已旋转平移到世界坐标。"""
    ox, oz = _xz(grid["origin"])
    angle = math.radians(float(grid.get("angle_deg") or 0))
    cos, sin = math.cos(angle), math.sin(angle)

    def world(x: float, z: float) -> Point:
        return _r(ox + x * cos - z * sin), _r(oz + x * sin + z * cos)

    xs, zs = grid["xs"], grid["zs"]
    for i, x in enumerate(xs):
        for j in range(len(zs) - 1):
            yield f"x{i}/{j}", x in (grid.get("major_x") or []), world(x, zs[j]), world(x, zs[j + 1])
    for i, z in enumerate(zs):
        for j in range(len(xs) - 1):
            yield f"z{i}/{j}", z in (grid.get("major_z") or []), world(xs[j], z), world(xs[j + 1], z)


def _bridge_marks(length: float, span: list[float]) -> tuple[float, float] | None:
    """桥 /build/grid 的规则：入水前 45 m 起坡，离两端至少 20 m；放不下返回 None。"""
    s1 = max(WATER_END_M, span[0] - WATER_APPROACH_M)
    s2 = min(length - WATER_END_M, span[1] + WATER_APPROACH_M)
    return (s1, s2) if s2 - s1 >= MIN_SEGMENT_M and length - s2 >= MIN_SEGMENT_M else None


def _link_path(plan: dict[str, Any], link: dict[str, Any]) -> tuple[Path3, float, float]:
    nodes = {n["id"]: n for n in plan["nodes"]}
    a, b = nodes[link["from"]], nodes[link["to"]]
    control: Any = _xz(link["control"]) if link.get("control") else None
    if link.get("controls"):
        control = tuple(map(_xz, link["controls"]))
    return ((float(a["x"]), float(a["z"])), control, (float(b["x"]), float(b["z"]))), \
        float(a.get("elev") or 0), float(b.get("elev") or 0)


def _expand(plan: dict[str, Any]) -> list[Piece]:
    """所有分期的路段，按 (分期, 施工顺序) 排列。"""
    return _network(plan)[0]


def _network(plan: dict[str, Any]) -> tuple[list[Piece], list[tuple[Piece, Piece]]]:
    """_base_network 再按 widens 改写进口道。"""
    pieces, carried = _base_network(plan)
    return _apply_widens(plan, pieces)[0], carried


def _base_network(plan: dict[str, Any]) -> tuple[list[Piece], list[tuple[Piece, Piece]]]:
    """返回 (要修的路段, [(省掉的网格边或其中一段, 替它的那条路)])。

    除了方案画的节点，还在这些地方切开，否则游戏里接不上：重合只到半截的网格边、两端接在同一段路上的路（游戏在两个节点之间
    只留一条路）、先修好的路端落在后修道路的中段。只因同期或前期的路而切，改后一期不会动到前一期已修的路段。
    """
    pieces = _all_pieces(plan)
    pieces = _split(pieces, _half_shared(pieces))
    shared = _shared_edges(pieces)
    kept = _split([piece for i, piece in enumerate(pieces) if i not in shared], {})
    kept = _split(kept, _crescents(kept))
    kept = _split(kept, _late_hosts(kept))
    # 后修的路在先修的月牙路两头断开以后，中间那段又与月牙路连着同一对节点。
    return _split(kept, _crescents(kept)), [(pieces[i], pieces[j]) for i, j in shared.items()]


def _split(pieces: list[Piece], cuts: dict[int, list[float]]) -> list[Piece]:
    """在给定的长度比例处切开，并给同一条路的各段重新编号。太短的不切。"""
    parts: list[Piece] = []
    for i, piece in enumerate(pieces):
        size, marks = _length(piece.path) if i in cuts else 0.0, [0.0]
        for at in sorted(cuts.get(i, ())):
            if (at - marks[-1]) * size >= SNAP_M and (1 - at) * size >= SNAP_M:
                marks.append(at)
        for a, b in zip(marks, [*marks[1:], 1.0]):
            parts.append(piece if len(marks) == 1 else replace(
                piece, path=_subpath(piece.path, _param(piece.path, a), _param(piece.path, b)), e1=piece.elevation(a), e2=piece.elevation(b)))
    count: dict[str, int] = defaultdict(int)
    out = []
    for piece in parts:
        count[piece.base] += 1
        out.append(replace(piece, op_id=f"{piece.base}#{count[piece.base]}"))
    return out


def _turned(piece: Piece, prefab: str, toward: Point, reverse: bool) -> Piece:
    """换成进口道预制件；reverse 时两端对调，控制点位置不动。"""
    if not reverse:
        return replace(piece, prefab=prefab, toward=toward)
    a, c, b = piece.path
    if c is not None and isinstance(c[0], tuple):
        c = c[::-1]
    return replace(piece, prefab=prefab, toward=toward, path=(b, c, a), e1=piece.e2, e2=piece.e1)


def _apply_widens(plan: dict[str, Any], pieces: list[Piece]) -> tuple[list[Piece], dict[str, dict[str, Any]]]:
    """按 widens 改写进口道。返回 (路段, 加宽编号 → {new, chain, length, original})。

    进口链从 at 沿 bearing 走同一条路的各段，到下一处有别的路相接为止。链与本条同期的是新路：在距 at length 米处切开，
    路口一侧换成不对称道路并朝路口画；剩下不足 8 m 就整链换。链在更早分期的，只给紧挨路口那段记 alt。链长和长度只按
    方案里的路算，方案里找不到这条腿（现状道路）时 new 为 False、其余为 None。
    """
    widens = plan.get("widens") or []
    if not widens:
        return pieces, {}
    lines, tips = _Nearby(), _Nearby()
    bases: dict[str, list[int]] = defaultdict(list)
    for i, piece in enumerate(pieces):
        if piece.net == "road":
            lines.add(i, piece.points)
            bases[piece.base].append(i)
            for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
                tips.add((i, end, elev), [end, end])

    def contacts(i: int, phase: int) -> list[tuple[float, str]]:
        """第 i 段上别的路接上来或穿过的位置：(长度比例, 那条路的编号)。"""
        piece, found = pieces[i], []
        for p, _ in _samples(piece.points, SNAP_M):
            for (j, end, elev), _, _ in tips.within(p, SNAP_M):
                if pieces[j].base != piece.base and pieces[j].phase <= phase:
                    at = _nearest(piece.points, end)[1]
                    if abs(piece.elevation(at) - elev) < LEVEL_GAP_M:
                        found.append((at, pieces[j].base))
        for j, mine, theirs in lines.crossings(piece.points):
            other = pieces[j]
            if other.base != piece.base and other.phase <= phase and abs(piece.elevation(mine) - other.elevation(theirs)) < LEVEL_GAP_M:
                found.append((mine, other.base))
        return found

    def across(i: int, way: int, phase: int, seen: set[int]) -> tuple[int, int] | None:
        """pieces[i] 走到头的那一端只接着另一条同期、同预制件的路时，返回那条的 (路段, 方向)。"""
        piece = pieces[i]
        tip, level = (piece.path[2], piece.e2) if way > 0 else (piece.path[0], piece.e1)
        met = [(j, end) for (j, end, elev), _, _ in tips.within(tip, SNAP_M) if j != i and pieces[j].phase <= phase
               and abs(elev - level) < LEVEL_GAP_M]
        if len(met) != 1:
            return None
        j, end = met[0]
        other = pieces[j]
        if j in seen or other.base == piece.base or (other.phase, other.prefab) != (piece.phase, piece.prefab) or dist(end, tip) >= 1.0:
            return None
        return j, 1 if dist(end, other.path[0]) < 1.0 else -1

    cuts: dict[int, set[float]] = defaultdict(set)
    sections: dict[int, list[tuple[float, float, dict[str, Any], bool]]] = defaultdict(list)
    alt: dict[int, list[str]] = defaultdict(list)
    found: dict[str, dict[str, Any]] = {}
    for widen in widens:
        at, want, phase = _xz(widen["at"]), float(widen["bearing"]), widen["phase"]
        starts = []
        for i, _, fraction in lines.within(at, SNAP_M):
            piece = pieces[i]
            if piece.phase > phase:
                continue
            options = [(0.0, 1)] if dist(at, piece.path[0]) < SNAP_M else [(1.0, -1)] if dist(at, piece.path[2]) < SNAP_M \
                else [(fraction, 1), (fraction, -1)]
            for f, way in options:
                u = _frame(piece.path, f)[1]
                gap = _off(_bearing((u[0] * way, u[1] * way)), want)
                if gap <= APPROACH_DEG:
                    starts.append((gap, i, f, way))
        if not starts:
            found[widen["id"]] = {"new": False, "chain": None, "length": None, "original": None}
            continue
        _, i, f, way = min(starts)
        run: list[tuple[int, float, float]] = []  # (路段, 起点比例, 终点比例)，从路口往外
        walked, seen = 0.0, set()
        joints: list[tuple[str, Point]] = []  # 链跨到下一条路的相接点，那里的接触不算路口
        while True:
            seen.add(i)
            piece, size = pieces[i], _length(pieces[i].path)
            tip = piece.path[2 if way > 0 else 0]
            onward = next(((j, side) for j in bases[piece.base] if j not in seen
                           for side, end in ((1, pieces[j].path[0]), (-1, pieces[j].path[2])) if dist(end, tip) < 1.0), None)
            if onward is None and (onward := across(i, way, phase, seen)):
                joints.append((pieces[onward[0]].base, tip))
            ahead = [s for s, base in contacts(i, phase) if (s - f) * way * size > 1e-6
                     and dist(spot := _along(piece.points, s), at) >= SNAP_M
                     and not any(base == joined and dist(spot, joint) < SNAP_M for joined, joint in joints)]
            to = min(ahead, key=lambda s: (s - f) * way) if ahead else 1.0 if way > 0 else 0.0
            run.append((i, f, to))
            walked += abs(to - f) * size
            if ahead or onward is None:
                break
            i, way = onward
            f = 0.0 if way > 0 else 1.0
        first = pieces[run[0][0]]
        record = found[widen["id"]] = {"new": first.phase == phase, "chain": walked, "length": None, "original": first.prefab,
                                       "parts": []}
        if not record["new"]:
            alt[run[0][0]].append(widen["prefab"])
            continue
        length = float(widen["length"])
        remaining = walked if length > walked - SNAP_M else length
        for i, f, to in run:
            size = _length(pieces[i].path)
            span = abs(to - f) * size
            if remaining <= 1e-6 or not span:
                break
            stop = to if remaining >= span else f + (to - f) * remaining / span
            cuts[i] |= {s for s in (f, stop) if 0 < s < 1}
            # 沿链往外走的方向与路段方向一致时，路口在它起点一侧，须反过来画。
            sections[i].append((min(f, stop), max(f, stop), {"id": widen["id"], "prefab": widen["prefab"], "at": at}, to > f))
            remaining -= span

    count: dict[str, int] = defaultdict(int)
    out: list[Piece] = []
    for i, piece in enumerate(pieces):
        if i in alt:
            piece = replace(piece, alt=tuple(dict.fromkeys([*piece.alt, *alt[i]])))
        for part in _split([piece], {0: cuts.get(i, set())}):
            if i in sections:
                middle = _nearest(piece.points, _bezier(part.path, 0.5))[1]
                hits = [s for s in sections[i] if s[0] - 1e-6 <= middle <= s[1] + 1e-6]
                for _, _, widen, _ in hits:
                    found[widen["id"]]["length"] = (found[widen["id"]]["length"] or 0.0) + _length(part.path)
                if hits:  # 两条重叠时按先写的那条画，重叠由 validate 报错
                    part = _turned(part, hits[0][2]["prefab"], hits[0][2]["at"], hits[0][3])
                    found[hits[0][2]["id"]]["parts"].append(part)
            count[part.base] += 1
            out.append(replace(part, op_id=f"{part.base}#{count[part.base]}"))
    return out, found


def _road_index(pieces: list[Piece]) -> _Nearby:
    roads = _Nearby()
    for i, piece in enumerate(pieces):
        if piece.net == "road":
            roads.add(i, piece.points)
    return roads


def _may_carry(pieces: list[Piece], j: int, i: int) -> bool:
    """第 j 段能不能替网格边 i：不晚于它修的 link，或排在前面的别的网格。"""
    other, piece = pieces[j], pieces[i]
    return "/" in piece.base and other.phase <= piece.phase and ("/" not in other.base or other.source != piece.source and j < i)


def _half_shared(pieces: list[Piece]) -> dict[int, list[float]]:
    """网格边只有一部分与别的路重合：在那条路的端头处切开。"""
    roads, cuts = _road_index(pieces), defaultdict(list)
    for j, other in enumerate(pieces):
        if other.net != "road":
            continue
        for end, elev in ((other.path[0], other.e1), (other.path[2], other.e2)):
            for i, gap, at in roads.close(end):
                piece = pieces[i]
                if gap < 1.0 and _may_carry(pieces, j, i) and abs(piece.elevation(at) - elev) < 1.0:
                    step = SNAP_M / (_length(piece.path) or 1.0)
                    if any(0 <= at + d <= 1 and _nearest(other.points, _along(piece.points, at + d))[0] < 1.0 for d in (-step, step)):
                        cuts[i].append(at)
    return cuts


def _shared_edges(pieces: list[Piece]) -> dict[int, int]:
    """与别的路完全重合的网格边：序号 → 替它的那条路的序号。

    主干路沿网格边线画、相邻网格共用一排边，都是同一条路写了两遍，只修一次。
    """
    roads = _road_index(pieces)
    shared: dict[int, int] = {}
    for i, piece in enumerate(pieces):
        if piece.net == "road" and "/" in piece.base:
            hosts = [{j for j, gap, at in roads.close(p) if gap < 1.0 and j not in shared and _may_carry(pieces, j, i)
                      and abs(pieces[j].elevation(at) - piece.elevation(f)) < 1.0}
                     for p, f in _samples(piece.points, min(16.0, _length(piece.path) / 4))]
            if all(hosts):
                shared[i] = min(hosts[len(hosts) // 2])
    return shared


def _crescents(pieces: list[Piece]) -> dict[int, list[float]]:
    """两端都接在同一段路上的路（月牙路、环形路的另一半）：从中间切开，多一个节点，游戏才不会把它丢掉。"""
    roads, cuts = _road_index(pieces), {}
    for i, piece in enumerate(pieces):
        if piece.net != "road" or _length(piece.path) < 2 * NODE_SPACING_M:
            continue
        a, b = ({j for j, _, at in roads.close(end) if abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M}
                for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)))
        for j in a & b:
            other = pieces[j]
            # 两条路互为对方的两端时只切后一条。
            twin = all(min(dist(end, e) for e in (piece.path[0], piece.path[2])) < SNAP_M for end in (other.path[0], other.path[2]))
            if other.base != piece.base and other.phase <= piece.phase and not (twin and j > i):
                cuts[i] = [0.5]
    return cuts


def _late_hosts(pieces: list[Piece]) -> dict[int, list[float]]:
    """先修好的路端落在后修道路的中段：桥只吸附端点，后修的路要在那里断开才接得上。"""
    roads, place, cuts = _road_index(pieces), _places(pieces), defaultdict(list)
    for i, piece in enumerate(pieces):
        if piece.net == "road":
            for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
                for j, at in _hosts(pieces, roads, i, end, elev):
                    if place[pieces[j].op_id] > place[piece.op_id]:
                        cuts[j].append(at)
    return cuts


def _all_pieces(plan: dict[str, Any]) -> list[Piece]:
    pieces: list[Piece] = []

    def cut(base: str, source: str, phase: int, net: str, prefab: str, road_class: str, rank: int,
            path: Path3, stations: list[tuple[float, float]], splits: list[float] | None = None, alt: Any = ()) -> None:
        """stations 是 (沿长度比例, 抬升) 的分界点；相邻两点之间再按长度上限等分。方案写了 splits 就只在那些地方拆。"""
        number, total = 0, _length(path)
        for (f0, e0), (f1, e1) in zip(stations, stations[1:]):
            n = 1 if splits is not None else max(1, math.ceil((f1 - f0) * total / MAX_SEGMENT_M - 1e-9))
            for k in range(n):
                g0, g1 = f0 + (f1 - f0) * k / n, f0 + (f1 - f0) * (k + 1) / n
                # 桥能直接收三次控制点以后，去掉这里的 _quadratics 就能原样传下去。
                parts = _quadratics(_subpath(path, _param(path, g0), _param(path, g1)), splits)
                sizes = [_length(part) if len(parts) > 1 else 1.0 for part in parts]
                walked = 0.0
                for part, size in zip(parts, sizes):
                    number += 1
                    at0, at1 = (k + walked / sum(sizes)) / n, (k + (walked + size) / sum(sizes)) / n
                    pieces.append(Piece(f"{base}#{number}", base, source, phase, net, prefab, road_class, rank, part,
                                        e0 + (e1 - e0) * at0, e0 + (e1 - e0) * at1, alt=tuple(alt)))
                    walked += size

    gateways = {n["id"] for n in plan.get("nodes", []) if n.get("gateway")}
    for link in plan.get("links", []):
        path, e1, e2 = _link_path(plan, link)
        road_class = link.get("class") or norm_class(link["prefab"])
        # 步道排在同期道路后面修：端头要接的人行道得先有。
        rank = {"track": R_TRACK, "power": R_UTILITY_NET, "pipe": R_UTILITY_NET, "path": R_UTILITY_NET}.get(link["net"], R_STREET)
        if link["net"] == "road" and gateways & {link["from"], link["to"]}:
            rank = R_GATEWAY
        elif link["net"] == "road" and road_class in ("expressway", "arterial"):
            rank = R_TRUNK
        cut(link["id"], link["id"], link["phase"], link["net"], link["prefab"], road_class, rank,
            path, [(0.0, e1), (1.0, e2)], link.get("splits"), link.get("changed_to") or ())
    for grid in plan.get("grids", []):
        wet = grid.get("water_edges") or {}
        for key, major, a, b in _grid_edges(grid):
            prefab = grid["major"] if major else grid["minor"]
            road_class = norm_class(prefab)
            if road_class == "unknown":
                road_class = "arterial" if major else "local"
            stations = [(0.0, 0.0), (1.0, 0.0)]
            if key in wet:
                if grid.get("water", "skip") == "skip":
                    continue
                length = dist(a, b)
                marks = _bridge_marks(length, wet[key])
                if marks:  # 放不下时保持平路，由 validate 报错
                    stations[1:1] = [(s / length, WATER_BRIDGE_ELEV_M) for s in marks]
            cut(f"{grid['id']}/{key}", grid["id"], grid["phase"], "road", prefab, road_class,
                R_GRID_MAJOR if major else R_GRID_MINOR, (a, None, b), stations)
    return sorted(pieces, key=lambda p: (p.phase, p.rank))


class _Nearby:
    """按 256 m 方格登记折线，查某点吸附距离内的条目。"""
    BUCKET = 256.0

    def __init__(self) -> None:
        self._lines: list[tuple[Any, list[Point], list[float], tuple[float, float, float, float]]] = []
        self._buckets: dict[tuple[int, int], set[int]] = defaultdict(set)

    def add(self, key: Any, points: list[Point]) -> None:
        index = len(self._lines)
        marks = [0.0]
        for a, b in zip(points, points[1:]):
            marks.append(marks[-1] + dist(a, b))
        self._lines.append((key, points, marks, _bbox(points)))
        for a, b in zip(points, points[1:]):
            for bucket in self._cells(a, b):
                self._buckets[bucket].add(index)

    def items(self) -> list[tuple[Any, list[Point], list[float], tuple[float, float, float, float]]]:
        return self._lines

    def _cell(self, value: float) -> int:
        return math.floor(value / self.BUCKET)

    def _cells(self, a: Point, b: Point) -> Iterator[tuple[int, int]]:
        x0, z0, x1, z1 = _bbox([a, b])
        for i in range(self._cell(x0 - SNAP_M), self._cell(x1 + SNAP_M) + 1):
            for j in range(self._cell(z0 - SNAP_M), self._cell(z1 + SNAP_M) + 1):
                yield i, j

    def close(self, p: Point, select: Callable[[Any], bool] | None = None) -> list[tuple[Any, float, float]]:
        """返回 [(条目, 距离, 最近处的长度比例)]。"""
        return self._measure(self._buckets.get((self._cell(p[0]), self._cell(p[1])), ()), p, SNAP_M, select)

    def within(self, p: Point, reach: float) -> list[tuple[Any, float, float]]:
        """同 close，但距离上限由调用方给。"""
        x0, x1, z0, z1 = (self._cell(v) for v in (p[0] - reach, p[0] + reach, p[1] - reach, p[1] + reach))
        return self._measure(set().union(*(self._buckets.get((i, j), ()) for i in range(x0, x1 + 1) for j in range(z0, z1 + 1))),
                             p, reach)

    def _measure(self, indexes: Any, p: Point, reach: float, select: Callable[[Any], bool] | None = None) -> list[tuple[Any, float, float]]:
        found = []
        for index in sorted(indexes):
            key, points, _, box = self._lines[index]
            if (box[0] - reach < p[0] < box[2] + reach and box[1] - reach < p[1] < box[3] + reach
                    and (select is None or select(key))):
                gap, fraction = _nearest(points, p)
                if gap < reach:
                    found.append((key, gap, fraction))
        return found

    def at(self, p: Point) -> list[tuple[Any, float]]:
        """返回 [(条目, 最近处的长度比例)]。"""
        return [(key, fraction) for key, _, fraction in self.close(p)]

    def neighbors(self, points: list[Point]) -> set[Any]:
        """与这条折线共用索引格的候选，包括相交或端点可能吸附的条目。"""
        return {self._lines[i][0] for a, b in zip(points, points[1:])
                for cell in self._cells(a, b) for i in self._buckets.get(cell, ())}

    def crossings(self, points: list[Point], select: Callable[[Any], bool] | None = None) -> list[tuple[Any, float, float]]:
        """与折线平面相交的条目：[(条目, 交点在折线上的长度比例, 在条目上的长度比例)]。"""
        found, walked, total = [], 0.0, polyline_length(points) or 1.0
        for a, b in zip(points, points[1:]):
            size, box = dist(a, b), _bbox([a, b])
            for index in sorted(set().union(*(self._buckets.get(cell, ()) for cell in self._cells(a, b)))):
                key, line, marks, around = self._lines[index]
                if around[2] < box[0] or around[0] > box[2] or around[3] < box[1] or around[1] > box[3]:
                    continue
                if select is not None and not select(key):
                    continue
                for c, d, passed, reached in zip(line, line[1:], marks, marks[1:]):
                    if (max(c[0], d[0]) >= box[0] and min(c[0], d[0]) <= box[2]
                            and max(c[1], d[1]) >= box[1] and min(c[1], d[1]) <= box[3]):
                        hit = _cross(a, b, c, d)
                        if hit:
                            found.append((key, (walked + size * hit[0]) / total,
                                          (passed + (reached - passed) * hit[1]) / (marks[-1] or 1.0)))
            walked += size
        return found


def _hosts(pieces: list[Piece], nearby: _Nearby, i: int, end: Point, elev: float,
           matches: list[tuple[int, float, float]] | None = None) -> list[tuple[int, float]]:
    """路段 i 的这一端要接到哪些同层道路的中段：[(路段, 在它上面的长度比例)]。"""
    near = [(j, gap, at) for j, gap, at in (nearby.close(end) if matches is None else matches)
            if abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M]
    through = [(j, gap, at) for j, gap, at in near if min(dist(end, e) for e in (pieces[j].path[0], pieces[j].path[2])) >= SNAP_M]
    if not through:
        return []
    # 本路段，以及在这一端与它首尾相连的路段。
    road = [pieces[i].points, *(pieces[j].points for j, _, _ in near if j != i and all(j != k for k, _, _ in through))]

    def forked(j: int, at: float) -> bool:
        """从本路岔出去的支路，到这里还没有走远：是它接本路，不是本路接它。"""
        line = pieces[j].points
        return any(all(min(_nearest(points, _along(line, side + (at - side) * k / 8))[0] for points in road) < SNAP_M for k in range(9))
                   for side in (0.0, 1.0))
    return [(j, at) for j, gap, at in through if j != i and (gap < 1.0 or not forked(j, at))]


def _build_order(pieces: list[Piece]) -> list[Piece]:
    """端点落在另一条同层的路中段的，要等那条路先修好才能接上。
    步道先修抬得最高、埋得最深的一段：坡道先单独建成，悬空的那头朝着路，会被游戏接到旁边人行道上，跨越段再接就报 SteepSlope。"""
    nearby: dict[str, _Nearby] = defaultdict(_Nearby)
    for i, piece in enumerate(pieces):
        nearby[piece.net].add(i, piece.points)
    done: set[int] = set()
    order: list[Piece] = []

    def lift(i: int) -> float:
        return min(abs(pieces[i].e1), abs(pieces[i].e2))

    def emit(i: int) -> None:
        if i in done:
            return
        done.add(i)
        for end, elev in ((pieces[i].path[0], pieces[i].e1), (pieces[i].path[2], pieces[i].e2)):
            for host, _ in _hosts(pieces, nearby[pieces[i].net], i, end, elev):
                emit(host)
            if pieces[i].net == "path":
                for j, _, at in nearby["path"].close(end):
                    if (lift(j) > lift(i) and abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M
                            and min(dist(end, e) for e in (pieces[j].path[0], pieces[j].path[2])) < SNAP_M):
                        emit(j)
        order.append(pieces[i])

    for i in range(len(pieces)):
        emit(i)
    return order


def _places(pieces: list[Piece]) -> dict[str, int]:
    """各路段的实际施工次序，跨期连续编号。"""
    order = [piece for phase in sorted({p.phase for p in pieces}) for piece in _build_order([p for p in pieces if p.phase == phase])]
    return {piece.op_id: n for n, piece in enumerate(order)}


def _built_before(pieces: list[Piece]) -> Any:
    """返回 before(j, i)：第 j 段是不是先于第 i 段修，或按类别分不出先后。"""
    place = _places(pieces)

    def before(j: int, i: int) -> bool:
        a, b = pieces[j], pieces[i]
        return a.phase < b.phase or a.phase == b.phase and (a.rank <= b.rank or place[a.op_id] < place[b.op_id])
    return before


def _prefab_number(plan: dict[str, Any], name: str, *keys: str) -> float:
    value: Any = plan.get("prefabs", {}).get(name)
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    # 占地、宽度、最大坡度都不可能是 0；读到 0 等同没读到。
    if not _is_num(value) or value <= 0:
        raise DataMissing(f"prefabs[{name}].{'.'.join(keys)}", name)
    return float(value)


@dataclass(frozen=True)
class Site:
    at: Point
    rotation: float
    size: tuple[float, float]  # 宽（沿正面）、深

    @property
    def front(self) -> Point:
        turn = math.radians(self.rotation)
        return self.at[0] + math.sin(turn) * self.size[1] / 2, self.at[1] + math.cos(turn) * self.size[1] / 2

    @functools.cached_property
    def cells(self) -> list[Point]:
        """占地内按不超过 8 m 取点，含四角。"""
        turn, out = math.radians(self.rotation), []
        nx, nz = (max(1, math.ceil(side / CELL_M)) for side in self.size)
        for i in range(nx + 1):
            for j in range(nz + 1):
                u, v = self.size[0] * (i / nx - 0.5), self.size[1] * (j / nz - 0.5)
                out.append((self.at[0] + u * math.cos(turn) + v * math.sin(turn),
                            self.at[1] - u * math.sin(turn) + v * math.cos(turn)))
        return out


def _roads_by_id(plan: dict[str, Any], carried: list[tuple[Piece, Piece]] | None = None) -> dict[str, tuple[int, str, Path3, list[tuple[Piece, Piece]]]]:
    """设施可以引用的道路：整条 link 或网格的一段边 → (分期, 预制件, 路径, 其中由别的路代修的部分)。

    carried 是 _network 给的省掉的网格边，已经算过就传进来。
    """
    out: dict[str, Any] = {link["id"]: (link["phase"], link["prefab"], _link_path(plan, link)[0], []) for link in plan.get("links", [])}
    spared = defaultdict(list)
    for piece, other in _network(plan)[1] if carried is None else carried:
        spared[piece.base].append((piece, other))
    for grid in plan.get("grids", []):
        for key, major, a, b in _grid_edges(grid):
            edge = f"{grid['id']}/{key}"
            out[edge] = (grid["phase"], grid["major"] if major else grid["minor"], (a, None, b), spared[edge])
    return out


def road_beside(roads: dict[str, tuple[int, str, Path3, list[tuple[Piece, Piece]]]], facility: dict[str, Any]) -> tuple[str, str]:
    """沿路设施实际挨着的路：(编号, 预制件)。挂在重合的网格边上时，是替它的那条路。"""
    _, prefab, path, spared = roads[facility["link"]]
    p = _frame(path, float(facility["t"]))[0]
    return next(((other.base, other.prefab) for piece, other in spared if _nearest(piece.points, p)[0] < 1.0), (facility["link"], prefab))


def _site(plan: dict[str, Any], facility: dict[str, Any], roads: dict[str, tuple[int, str, Path3, list[tuple[Piece, Piece]]]]) -> Site:
    """设施中心、朝向与占地。沿路位置按桥 PlaceRoadside 的公式计算。"""
    place, prefab = facility["place"], facility.get("prefab")
    size = (0.0, 0.0)
    if place == "interchange":
        size = _prefab_number(plan, prefab, "geometry", "size", "x"), _prefab_number(plan, prefab, "geometry", "size", "z")
    elif place != "stop":
        lot = ("building", "lotMeters")
        size = _prefab_number(plan, prefab, *lot, "width"), _prefab_number(plan, prefab, *lot, "depth")
    if place not in ("roadside", "stop"):
        # 岸边设施的朝向由桥按岸线算，这里的 0 只是占位。
        return Site((float(facility["x"]), float(facility["z"])), float(facility.get("rotation") or 0), size)
    path, road_prefab = roads[facility["link"]][2], road_beside(roads, facility)[1]
    (x, z), (tx, tz) = _frame(path, float(facility["t"]))
    nx, nz = (-tz, tx) if facility["side"] == "left" else (tz, -tx)
    gap = _prefab_number(plan, road_prefab, "network", "width") / 2 + size[1] / 2
    return Site((x + nx * gap, z + nz * gap), math.degrees(math.atan2(-nx, -nz)), size)


def extraction_lots(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """开采区要放的占位建筑，写成沿路设施的样子，占地类检查、展开和 zone_fill 共用。"""
    return [{"id": e["id"], "phase": e["phase"], "service": "extraction", "place": "roadside", "link": e["link"],
             "side": e["side"], "t": e["t"], "prefab": e["variant"], "extraction": True} for e in plan.get("extractions", [])]


def _counterclockwise(points: list[Any]) -> list[list[float]]:
    """桥要求多边形逆时针。"""
    polygon = [[_r(x), _r(z)] for x, z in points]
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1])) < 0:
        polygon.reverse()
    return polygon


def _extraction_steps(plan: dict[str, Any], lot: dict[str, Any], item: dict[str, Any],
                      roads: dict[str, tuple[int, str, Path3, list[tuple[Piece, Piece]]]], pieces: list[Piece]) -> list[dict[str, Any]]:
    """先放占位建筑，再按多边形重画。路段编号和侧别要看现场，留给执行器补。"""
    site = _site(plan, lot, roads)
    point = _frame(roads[lot["link"]][2], float(lot["t"]))[0]
    at = [_r(site.at[0]), _r(site.at[1])]
    turn = math.radians(site.rotation)
    wide, deep = site.size
    corners = _corners(((site.at), (math.cos(turn), -math.sin(turn)), wide / 2, deep / 2))
    x0, z0, x1, z1 = _bbox(corners)
    polygon = _counterclockwise(item["polygon"])
    base = {"source": item["id"], "route": EXTRACTOR_ROUTE}
    # 加宽会换掉挂点那段路的预制件：同期的切开另画，更晚分期的整段替换（piece.alt），现场是哪一个都认。
    carrier, prefab = road_beside(roads, lot)
    names = list(dict.fromkeys(name for piece in pieces if piece.base == carrier and _nearest(piece.points, point)[0] < 1.0
                               for name in (piece.prefab, *piece.alt))) or [prefab]
    return [
        {"op_id": item["id"], **base, "params": {"type": item["type"], "variant": item["variant"]},
         "expect": {"kind": "extractor", "prefab": item["variant"], "at": at, "tolerance_m": EXTRACTOR_TOLERANCE_M,
                    "rect": [_r(x0), _r(z0), _r(x1), _r(z1)]},
         "resolve": {"kind": "lot_road", "at": [_r(point[0]), _r(point[1])], "prefab": names[0],
                     **({"alt": names[1:]} if names[1:] else {})}},
        {"op_id": f"{item['id']}#area", **base, "params": {"points": ";".join(f"{x},{z}" for x, z in polygon)},
         "expect": {"kind": "extractor_area", "prefab": item["variant"], "at": at, "polygon": polygon,
                    "rect": [_r(v) for v in _bbox([_xz(p) for p in polygon])]},
         "resolve": {"kind": "extractor"}},
    ]


def _facility_rank(plan: dict[str, Any], facility: dict[str, Any]) -> float:
    if facility.get("late"):
        return plan_rework.late_rank(plan, facility["id"])
    if facility["place"] == "interchange":
        return R_INTERCHANGE
    if facility["service"] in UTILITY_SERVICES:
        return R_UTILITY
    if facility["place"] == "stop" or any(facility["id"] in line["stops"] for line in plan.get("transit", [])):
        return R_STATION
    if any(facility["id"] == line.get("depot") for line in plan.get("transit", [])):
        return R_DEPOT
    return R_PUBLIC


def _route_stop(plan: dict[str, Any], ref: str, sites: dict[str, Site]) -> dict[str, Any]:
    """执行器认这一站用的资料：外部连接只给位置，站点设施另给预制件和认建筑的半径。"""
    if ref.startswith("@"):
        return {"at": [_r(v) for v in outside_point(ref)]}
    facility = next(f for f in plan["facilities"] if f["id"] == ref)
    reach = STATION_REACH_M
    if facility["place"] == "shoreline":
        reach = max(reach, r1(_shore_reach(plan, facility["prefab"], sites[ref])))
    return {"at": [_r(v) for v in sites[ref].at], "prefab": facility.get("prefab"), "reach": reach}


def _dezone_steps(plan: dict[str, Any], item: dict[str, Any]) -> list[tuple[float, dict[str, Any]]]:
    """清单里的楼一栋一步先拆，再整框退区。"""
    x0, z0, x1, z1 = map(_r, _rect(item["rect"]))
    out = [{"op_id": f"{item['id']}#{i}", "source": item["id"], "route": "/build/demolish", "params": {},
            "expect": {"kind": "dezone_demolish", "prefab": entry["prefab"], "at": [_r(v) for v in entry["at"]]},
            "resolve": {"kind": "building"}} for i, entry in enumerate(item.get("demolish") or [], 1)]
    out.append({"op_id": item["id"], "source": item["id"], "route": "/build/zone",
                "params": {"zone": "None", "x1": x0, "z1": z0, "x2": x1, "z2": z1},  # None 须照原样写，小写守卫按划区处理
                "expect": {"kind": "dezone", "rect": [x0, z0, x1, z1], "from": item["from"]}, "resolve": {"kind": "dezone"}})
    return [(R_REMOVE, step) for step in out]


def _net_step(piece: Piece) -> dict[str, Any]:
    (x1, z1), control, (x2, z2) = piece.path
    params: dict[str, Any] = {"prefab": piece.prefab, "x1": _r(x1), "z1": _r(z1), "x2": _r(x2), "z2": _r(z2)}
    if control:
        params.update(cx=_r(control[0]), cz=_r(control[1]))
    if piece.e1 or piece.e2:
        params.update(e1=_r(piece.e1), e2=_r(piece.e2))
    chord = dist(piece.path[0], piece.path[2])
    if chord <= SNAP_M:  # 默认吸附会把两端吸到同一个路口，桥直接拒绝
        params["snap"] = _r(chord / 2)
    mid = _bezier(piece.path, 0.5)
    expect = {"kind": "net", "prefab": piece.prefab, "from": [_r(x1), _r(z1)], "to": [_r(x2), _r(z2)],
              "mid": [_r(mid[0]), _r(mid[1])]}
    if piece.toward:
        expect["toward"] = [_r(piece.toward[0]), _r(piece.toward[1])]
    if piece.alt:
        expect["alt"] = list(piece.alt)
    return {"op_id": piece.op_id, "source": piece.source, "route": "/build/road/connect", "params": params, "expect": expect}


def _planned_legs(pieces: list[Piece], at: Point, phase: int) -> int:
    """方案里到这一期为止接到 at 的道路腿数；同一处上下分层的只数有端点的那一层。"""
    met: list[tuple[float, int]] = []  # (高程, 腿数)
    for piece in pieces:
        if piece.net != "road" or piece.phase > phase:
            continue
        ends = [elev for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)) if dist(end, at) < SNAP_M]
        if ends:
            met.append((ends[0], len(ends)))
        else:
            gap, f = _nearest(piece.points, at)
            if gap < SNAP_M:
                met.append((piece.elevation(f), 2))
    if not met:
        return 0
    level = next((elev for elev, n in met if n == 1), met[0][0])
    return sum(n for elev, n in met if abs(elev - level) < LEVEL_GAP_M)


def _shore_reach(plan: dict[str, Any], prefab: str, site: Site) -> float:
    """岸边设施的落点离请求点最多多远：桥在半对角线范围内找岸线，再加预制件自带的前后偏移。"""
    offset = ((plan["prefabs"][prefab].get("placement") or {}).get("offset") or {}).get("z") or 0
    return math.hypot(*site.size) / 2 + abs(offset)


def _facility_step(plan: dict[str, Any], facility: dict[str, Any], site: Site) -> dict[str, Any]:
    place, prefab = facility["place"], facility.get("prefab")
    at = [_r(site.at[0]), _r(site.at[1])]
    params: dict[str, Any] = {"x": at[0], "z": at[1]}
    if prefab:
        params["prefab"] = prefab
    if place == "stop":
        route, params["type"] = "/transit/stops/place", facility["service"]
        expect = {"kind": "transit_stop", "type": facility["service"], "at": at}
    elif place == "shoreline":
        route = "/build/place/shoreline"
        expect = {"kind": "building", "prefab": prefab, "at": at, "tolerance_m": r1(_shore_reach(plan, prefab, site))}
    else:
        route, params["rotation"] = "/build/place", _r(site.rotation)
        expect = {"kind": "interchange" if place == "interchange" else "building", "prefab": prefab, "at": at,
                  "rotation": params["rotation"]}
    return {"op_id": facility["id"], "source": facility["id"], "route": route, "params": params, "expect": expect}


def _join_targets(plan: dict[str, Any], phase: int, pieces: list[Piece], order: list[Piece],
                  sites: dict[str, Site]) -> dict[str, list[list[str]]]:
    """本期各段道路的 joins_to。order 是本期的施工次序，只认先修好的路。"""
    laid = _Nearby()
    for piece in pieces:
        if piece.net == "road" and piece.phase < phase:
            laid.add(piece, piece.points)
    spots = [((float(n["x"]), float(n["z"])), SNAP_M) for n in plan.get("nodes", []) if n.get("gateway")]
    for f in plan.get("facilities", []):
        if f["place"] == "interchange" and f["phase"] <= phase:
            site = sites[f["id"]]
            # 读不出路端的立交按占地估计，与执行器一致。
            spots += [(end, SNAP_M) for end in _hub_ends(plan, f, site)] or [(site.at, math.hypot(*site.size) / 2)]
    out = {}
    for piece in order:
        if piece.net == "road":
            out[piece.op_id] = []
            for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
                roads = [other.op_id for other, at in laid.at(end) if abs(other.elevation(at) - elev) < LEVEL_GAP_M]
                fixed = not roads or any(dist(end, spot) < reach for spot, reach in spots)
                out[piece.op_id].append(["existing"] * fixed + roads)
            laid.add(piece, piece.points)
    return out


def _setting_params(item: dict[str, Any]) -> dict[str, Any]:
    kind, key, value = item["kind"], item["key"], item["value"]
    if kind == "policy":
        return {"name": key, "active": value, **({"adjustment": item["adjustment"]} if item.get("adjustment") is not None else {})}
    name, field = {"tax": ("area", "rate"), "resource_tax": ("resource", "rate"), "budget": ("service", "percentage"),
                   "fee": ("resource", "fee")}[kind]
    return {name: key, field: value}


_SETTING_ROUTES = {"tax": "/city/taxes/set", "resource_tax": "/city/taxes/resource", "budget": "/city/service-budgets/set",
                   "fee": "/city/fees/set", "policy": "/city/policies/set"}


def upto(plan: dict[str, Any], last: int) -> dict[str, Any]:
    """只留到第 last 期为止要建的内容。留白照留：现在压上去，以后就建不成了。没有路用到的节点一并去掉。"""
    plan = plan_rework.raw(plan)
    kept = {key: [item for item in value if item["phase"] <= last] if key in PHASED else value for key, value in plan.items()}
    used = {link[end] for link in kept.get("links", []) for end in ("from", "to")}
    return {**kept, "phases": [spec for spec in plan["phases"] if spec["no"] <= last],
            "nodes": [node for node in plan.get("nodes", []) if node["id"] in used]}


def layout(plan: dict[str, Any]) -> tuple[list[Piece], dict[str, Any], dict[str, Any], dict[str, Site]]:
    """展开步骤时各期共用的部分：整张路网、进口加宽、设施可引用的路、设施落点。大方案算一遍要几秒，逐期展开时只算一次。"""
    errors = _format_errors(plan)
    if errors:
        raise ValueError(f"BAD_PLAN: {errors[0]['message']}（共 {len(errors)} 处）")
    plan = plan_rework.expanded(plan)
    pieces, carried = _base_network(plan)
    pieces, widened = _apply_widens(plan, pieces)
    roads = _roads_by_id(plan, carried)
    return pieces, widened, roads, {f["id"]: _site(plan, f, roads) for f in plan.get("facilities", [])}


def phase_steps(plan: dict[str, Any], phase: int, laid: tuple[Any, ...] | None = None) -> list[dict[str, Any]]:
    """把一期展开成有序步骤。只依赖方案文件，同一份批准过的方案每次展开结果相同。laid 是同一份方案的 layout。"""
    pieces, widened, roads, sites = laid or layout(plan)
    plan = plan_rework.expanded(plan)
    spec = next((p for p in plan["phases"] if p["no"] == phase), None)
    if spec is None:
        raise ValueError(f"UNKNOWN_PHASE: 方案里没有第 {phase} 期")

    def mine(name: str) -> list[dict[str, Any]]:
        return [item for item in plan.get(name, []) if item["phase"] == phase]

    ranked: list[tuple[int, dict[str, Any]]] = []
    top = 0
    order = _build_order([p for p in pieces if p.phase == phase])
    joins = _join_targets(plan, phase, pieces, order, sites)
    for piece in order:
        # 为接入点提前的路段沿用当前位置的次序，稳定排序不会再把它挪回去。
        top = max(top, piece.rank)
        step = _net_step(piece)
        if piece.op_id in joins:
            step["joins_to"] = joins[piece.op_id]
        ranked.append((top, step))
    for widen in mine("widens"):
        if not widened[widen["id"]]["new"]:  # 同期新路的加宽已经写进路段步骤
            ranked.append((R_WIDEN, {
                "op_id": widen["id"], "source": widen["id"], "route": "/build/road/replace",
                "params": {"prefab": widen["prefab"]},
                "expect": {"kind": "approach", "at": [_r(v) for v in widen["at"]], "bearing": _r(widen["bearing"]),
                           "prefab": widen["prefab"]},
                "resolve": {"kind": "approach"}}))
    meeting = plan_rework.trimmed(plan, pieces, sys.modules[__name__], phase)
    for junction in mine("junctions"):
        expect = {"kind": "junction", "at": [_r(v) for v in junction["at"]],
                  "legs": _planned_legs(meeting, _xz(junction["at"]), phase)}
        params = {"mode": junction["mode"]} if junction.get("mode") else {}
        for op_id, field in ((junction["id"], "mode"), (f"{junction['id']}#2", "approaches")):
            if junction.get(field):
                ranked.append((R_CONTROL, {
                    "op_id": op_id, "source": junction["id"], "route": "/build/junction", "params": dict(params),
                    "expect": {**expect, field: junction[field]}, "resolve": {"kind": "junction"}}))
    for item in mine("roadworks"):
        ranked += _roadwork_steps(plan, item, order)
    for item in mine("upgrades"):
        ranked += [(R_WIDEN + 0.6, step) for step in _upgrade_steps(plan, item, pieces)]
    for item in mine("dezones"):
        ranked += _dezone_steps(plan, item)
    for facility in mine("facilities"):
        ranked.append((_facility_rank(plan, facility), {**_facility_step(plan, facility, sites[facility["id"]]),
                                                        **({"late": True} if facility.get("late") else {})}))
    for line in mine("transit"):
        if line.get("existing") is not None:
            ranked += [(R_LINE, step) for step in plan_buildings.line_steps(line)]
            continue
        spots = [outside_point(ref) or sites[ref].at for ref in _line_stops(line)]
        stops = [[_r(x), _r(z)] for x, z in spots]
        name = line.get("name") or line["id"]
        expect = {"kind": "transit_line", "type": line["type"], "name": name, "stops": stops}
        if is_route(line):  # 桥只收实体号，站点由执行器按现场认
            cargo = {"cargo": bool(line.get("cargo"))}
            step = {"route": "/transit/routes/create", "params": {"type": line["type"], **cargo, "name": name},
                    "expect": {**expect, **cargo},
                    "resolve": {"kind": "route_stops",
                                "stops": [_route_stop(plan, ref, sites) for ref in _line_stops(line)]}}
        else:
            cargo = {}
            params = {"type": line["type"], "name": name, "stops": ";".join(f"{x},{z}" for x, z in stops)}
            reach = max((math.hypot(*sites[ref].size) / 2 for ref in line["stops"] if not ref.startswith("@")), default=0.0)
            if reach > 60:  # 桥默认在 60 m 内找站台，大车站的站台可能更远
                params["snapRadius"] = math.ceil(reach)
            step = {"route": "/transit/lines/create", "params": params, "expect": expect}
            if line["type"] in ("ship", "ferry"):
                step["resolve"] = {"kind": "capability", "name": "transitShipFerry"}
        ranked.append((R_LINE, {"op_id": line["id"], "source": line["id"], **step}))
        for field in LINE_SETTINGS:
            if line.get(field) is None:
                continue
            expect = {"kind": "line_setting", "type": line["type"], "name": name, "setting": field, "value": line[field], **cargo}
            if field == "vehicle" and line.get("carriage"):
                expect["carriage"] = line["carriage"]
            route = "/transit/lines/vehicles/set" if field == "vehicle" else "/transit/lines/policies/set"
            ranked.append((R_LINE, {"op_id": f"{line['id']}#{field}", "source": line["id"], "route": route,
                                    "params": {}, "expect": expect}))
    for district in mine("districts"):
        if existing := district.get("existing"):
            item_id, rename = district["id"], district.get("rename")
            if district.get("polygon"):  # 先改界后改名：改界时两个名字都认
                polygon = _counterclockwise(district["polygon"])
                ranked.append((R_DISTRICT, {
                    "op_id": f"{item_id}#shape", "source": item_id, "route": "/build/district/reshape",
                    "params": {"points": ";".join(f"{x},{z}" for x, z in polygon)},
                    "expect": {"kind": "district_shape", "names": [existing, *([rename] if rename else [])], "polygon": polygon}}))
            if rename:
                ranked.append((R_DISTRICT, {
                    "op_id": item_id, "source": item_id, "route": "/build/district/rename", "params": {"name": rename},
                    "expect": {"kind": "district_renamed", "existing": existing, "name": rename}}))
            continue
        polygon = _counterclockwise(district["polygon"])
        ranked.append((R_DISTRICT, {
            "op_id": district["id"], "source": district["id"], "route": "/build/district",
            "params": {"nodes": ";".join(f"{x},{z}" for x, z in polygon)},
            "expect": {"kind": "district", "polygon": polygon}}))
        for i, policy in enumerate(district.get("policies") or [], 1):
            params = {"name": policy["name"], "active": policy.get("active", True)}
            if "adjustment" in policy:
                params["adjustment"] = policy["adjustment"]
            ranked.append((R_DISTRICT, {
                "op_id": f"{district['id']}#{i}", "source": district["id"], "route": "/district/policies/set",
                "params": params, "expect": {"kind": "district_policy", "polygon": polygon, **params},
                "resolve": {"kind": "district", "polygon": polygon, "into": ["index", "version"]}}))
    for zone in mine("zones"):
        x1, z1, x2, z2 = map(_r, _rect(zone["rect"]))
        ranked.append((R_ZONE, {
            "op_id": zone["id"], "source": zone["id"], "route": "/build/zone",
            "params": {"zone": zone["zone"], "x1": x1, "z1": z1, "x2": x2, "z2": z2},
            "expect": {"kind": "zone", "zone": zone["zone"], "rect": [x1, z1, x2, z2]}}))
    # 开采区和工业分区同一阶段：道路之后。
    lots = {lot["id"]: lot for lot in extraction_lots(plan)}
    for item in mine("extractions"):
        ranked += [(R_ZONE, step) for step in _extraction_steps(plan, lots[item["id"]], item, roads, pieces)]
    for item in mine("tiles"):
        points = [[_r(x), _r(z)] for x, z in item["tiles"]]
        ranked.append((R_TILES, {"op_id": item["id"], "source": item["id"], "route": "/city/tiles/buy",
                                 "params": {"tiles": ";".join(f"{x},{z}" for x, z in points)},
                                 "expect": {"kind": "tiles", "points": points}}))
    ranked += plan_rework.steps(plan, phase)
    for item in mine("removals"):
        if item["kind"] not in ("line", "district"):
            continue
        expect = {"kind": f"{item['kind']}_removed", "name": item["name"]}
        if item["kind"] == "line":
            expect["type"] = item["type"]
        route = "/transit/lines/delete" if item["kind"] == "line" else "/build/district/delete"
        ranked.append((R_REMOVE, {"op_id": item["id"], "source": item["id"], "route": route, "params": {}, "expect": expect}))
    for item in mine("building_upgrades"):
        # 拆加建件和删线一样排在前面（先拆后装）；装在设施和车场之后、轨道和线路之前。主体要先拆后建的，跟在它的新址后面。
        rank, step = R_REMOVE if plan_buildings.action(item) == "remove" else R_DEPOT + 0.5, plan_buildings.upgrade_steps(item)
        late = next((f["id"] for f in mine("facilities") if f.get("late") and plan_buildings._same_place(
            {"prefab": str(f.get("prefab")), "at": sites[f["id"]].at}, item["host"])), None)
        if late and rank != R_REMOVE:
            rank, step = plan_rework.late_rank(plan, late) + 0.1, {**step, "late": True}
        ranked.append((rank, step))
    for item in mine("building_settings"):
        ranked += [(R_SETTINGS, step) for step in plan_buildings.setting_steps(plan, item, sites)]
    for item in sorted(mine("settings"), key=lambda s: SETTING_KINDS.index(s["kind"])):
        expect = {"kind": "setting", "setting": item["kind"], "key": item["key"], "value": item["value"]}
        if item.get("adjustment") is not None:
            expect["adjustment"] = item["adjustment"]
        ranked.append((R_SETTINGS, {"op_id": item["id"], "source": item["id"], "route": _SETTING_ROUTES[item["kind"]],
                                    "params": _setting_params(item), "expect": expect}))
    hours, k = float(spec.get("growth_window_hours") or 0), 0
    while hours > 1e-9:
        run, k = min(hours, SIM_RUN_MAX_HOURS), k + 1
        ranked.append((R_GROWTH, {"op_id": f"growth#{k}", "source": f"phase:{phase}", "route": "/sim/run",
                                  "params": {"hours": _r(run)}, "expect": {"kind": "sim", "hours": _r(run)}}))
        hours -= run
    if any(R_CHECKPOINT < rank < plan_rework.RANK_AFTER for rank, _ in ranked):
        ranked.append((R_CHECKPOINT, {"op_id": "checkpoint", "source": f"phase:{phase}", "route": None, "params": {},
                                      "expect": {"kind": "checkpoint", "build_scope": "NORMAL"}}))
    ranked.sort(key=lambda item: item[0])
    return [{"seq": i, **step} for i, (_, step) in enumerate(ranked, 1)]


def high_density_blocks(plan: dict[str, Any], phase: int) -> int:
    """本期高密住宅覆盖的街坊数。

    网格内每个被盖到的单元算 1 个，只盖到四周路面的不算；网格外没有围合道路可数，按面积除以 160 m×160 m 向上取整估算。
    """
    def half(grid: dict[str, Any], major: bool) -> float:
        try:
            return _prefab_number(plan, grid["major"] if major else grid["minor"], "network", "width") / 2
        except DataMissing:
            return 0.0  # 缺宽度由 validate 报错；按路中线算只会多数，不会少数

    cells: set[tuple[str, int, int]] = set()
    loose = 0
    for zone in plan.get("zones", []):
        if zone["phase"] != phase or not _is_dense_housing(zone):
            continue
        x0, z0, x1, z1 = _rect(zone["rect"])
        rest = (x1 - x0) * (z1 - z0)
        for grid in plan.get("grids", []):
            if grid["phase"] > phase:
                continue
            (ox, oz), turn = _xz(grid["origin"]), math.radians(float(grid.get("angle_deg") or 0))
            corners = [((x - ox) * math.cos(turn) + (z - oz) * math.sin(turn),
                        (z - oz) * math.cos(turn) - (x - ox) * math.sin(turn))
                       for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
            xs = [(x, half(grid, x in (grid.get("major_x") or []))) for x in grid["xs"]]
            zs = [(z, half(grid, z in (grid.get("major_z") or []))) for z in grid["zs"]]
            rest -= _clipped_area(corners, (xs[0][0] - xs[0][1], zs[0][0] - zs[0][1],
                                            xs[-1][0] + xs[-1][1], zs[-1][0] + zs[-1][1]))
            for i, ((west, w), (east, e)) in enumerate(zip(xs, xs[1:])):
                for j, ((south, s), (north, n)) in enumerate(zip(zs, zs[1:])):
                    if (west + w < east - e and south + s < north - n and
                            _clipped_area(corners, (west + w, south + s, east - e, north - n)) >= CELL_M ** 2):
                        cells.add((grid["id"], i, j))
        if rest >= CELL_M ** 2:
            loose += math.ceil(rest / BLOCK_M2)
    return len(cells) + loose


# ------------------------------------------------------------------ 校验

class _Report:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.downgraded: list[dict[str, Any]] = []  # warnings 里本来是错误、只因分期早于所核分期才降级的那几条
        self.razed: dict[tuple[str, float, float], int] = {}  # 会被拆掉的自长建筑 → 最早哪一期拆

    def raze(self, building: dict[str, Any], phase: int) -> None:
        """自长建筑给施工让位直接拆，不报错也不警告，只在 stats 里报每期几栋。"""
        key = str(building.get("prefab")), r1(building["position"]["x"]), r1(building["position"]["z"])
        self.razed[key] = min(phase, self.razed.get(key, phase))

    @staticmethod
    def _entry(code: str, message: str, ids: Any, phase: int | None, extra: dict[str, Any]) -> dict[str, Any]:
        return {"code": code, "ids": list(dict.fromkeys(ids)), "phase": phase, "message": message, **extra}

    def error(self, code: str, message: str, ids: Any = (), phase: int | None = None, **extra: Any) -> None:
        self.errors.append(self._entry(code, message, ids, phase, extra))

    def warn(self, code: str, message: str, ids: Any = (), phase: int | None = None, **extra: Any) -> None:
        self.warnings.append(self._entry(code, message, ids, phase, extra))

    def downgrade(self, code: str, message: str, ids: Any = (), phase: int | None = None, **extra: Any) -> None:
        self.warn(code, message, ids, phase, **extra)
        self.downgraded.append(self.warnings[-1])


def _water_depth(terrain: dict[str, Any], p: Point) -> float:
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    col, row = (min(res - 1, max(0, int((v - low) / cell))) for v in p)
    return float(terrain["waterDepths"][row * res + col] or 0)


def _surface(terrain: dict[str, Any], p: Point, elev: float) -> float | None:
    """路端的绝对高程。没有吸附且抬升大于 0 的端点从水面起算（游戏 CourseHeightData.InitializeCoursePos）。"""
    ground = sc._terrain_height_at(terrain, *p)[0]
    return None if ground is None else ground + elev + (_water_depth(terrain, p) if elev > 0 else 0.0)


def _shore_cells(terrain: dict[str, Any], p: Point, radius: float) -> set[bool]:
    """p 周围 radius 米内的采样格有哪几种：True 是水，False 是陆。"""
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    spans = [range(max(0, math.floor((v - radius - low) / cell)), min(res - 1, math.floor((v + radius - low) / cell)) + 1)
             for v in p]
    found = set()
    for row in spans[1]:
        for col in spans[0]:
            gaps = [max(low + i * cell - v, v - low - (i + 1) * cell, 0.0) for i, v in ((col, p[0]), (row, p[1]))]
            if math.hypot(*gaps) < radius:
                found.add(float(terrain["waterDepths"][row * res + col]) > SHORELINE_DEPTH_M)
    return found


def _shore_fall(terrain: dict[str, Any], p: Point) -> float:
    """p 旁边的水面每米落差多少：周围 3×3 格里相邻两格深水的水面高差。"""
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    col, row = (min(res - 1, max(0, int((v - low) / cell))) for v in p)
    level = {}
    for i in range(max(0, col - 1), min(res, col + 2)):
        for j in range(max(0, row - 1), min(res, row + 2)):
            depth = float(terrain["waterDepths"][j * res + i])
            if depth > 1:  # 浅滩的水面跟着地面走，不算
                level[i, j] = float(terrain["heights"][j * res + i]) + depth
    return max((abs(y - level[near]) for (i, j), y in level.items() for near in ((i + 1, j), (i, j + 1)) if near in level), default=0.0) / cell


def _usable_terrain(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    terrain = snapshot.get("terrain")
    if not isinstance(terrain, dict):
        return None
    res = terrain.get("resolution")
    complete = (_is_int(res) and all(isinstance(terrain.get(k), list) and len(terrain[k]) == res * res
                                     and all(map(_is_num, terrain[k])) for k in ("heights", "waterDepths"))
                and all(_is_num(terrain.get(k)) for k in ("worldMin", "cellSize")) and terrain["cellSize"] > 0)
    return terrain if complete else None


def _wet_span(terrain: dict[str, Any], a: Point, b: Point) -> list[int] | None:
    """沿直线入水和出水的位置（米）。"""
    length = dist(a, b)
    wet = [f * length for p, f in _samples([a, b], 4.0) if _water_depth(terrain, p) > WATER_DEPTH_M]
    return [math.floor(wet[0]), math.ceil(wet[-1])] if wet else None


def _graph_edges(snapshot: dict[str, Any], block: str) -> list[dict[str, Any]] | None:
    graph = snapshot.get(block)
    edges = graph.get("roads") if isinstance(graph, dict) else None
    return [e for e in edges if isinstance(e, dict)] if isinstance(edges, list) else None


def _existing_roads(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    """road_graph 里的现有道路。rail_graph 认定是铁路或地铁轨道的同一段不算道路。"""
    roads = _graph_edges(snapshot, "road_graph")
    if roads is None:
        return None
    # rail_graph 按名字里的 Track 取，带有轨电车轨道的道路也在里面，那些仍是道路。
    rails = {_road_name(t) for t in _graph_edges(snapshot, sc.RAIL_GRAPH_BLOCK) or []
             if _net_kind({}, "track", str(t.get("prefab"))) != "tram"}
    return [road for road in roads if _road_name(road) not in rails]


def _road_points(road: dict[str, Any]) -> list[Point]:
    points = sc.road_curve_points(road) or [[road[end]["x"], road[end]["z"]] for end in ("start", "end")]
    return [_xz(p) for p in points]


def _existing_tracks(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    """rail_graph 里的现有轨道，不含已按道路算的。快照没有这个块返回 None。"""
    tracks = _graph_edges(snapshot, sc.RAIL_GRAPH_BLOCK)
    if tracks is None:
        return None
    roads = {_road_name(road) for road in _existing_roads(snapshot) or []}
    return [track for track in tracks if _road_name(track) not in roads]


class _Groups:
    """并查集。"""

    def __init__(self) -> None:
        self._parent: dict[Any, Any] = {}

    def find(self, key: Any) -> Any:
        parent = self._parent
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(self, a: Any, b: Any) -> None:
        self._parent[self.find(a)] = self.find(b)


def _road_height(road: dict[str, Any], fraction: float) -> float | None:
    """现有道路某处的路面高程。快照只有两端的，中间按直线算。"""
    a, b = (road[end].get("y") for end in ("start", "end"))
    return a + (b - a) * fraction if _is_num(a) and _is_num(b) else None


def _relief(terrain: dict[str, Any], p: Point) -> float:
    """地面高程的误差：地形采样有几十米宽，取邻格起伏的一半。"""
    cell = float(terrain["cellSize"])
    around = [h for dx in (-cell, 0.0, cell) for dz in (-cell, 0.0, cell)
              if (h := sc._terrain_height_at(terrain, p[0] + dx, p[1] + dz)[0]) is not None]
    return (max(around) - min(around)) / 2


def _deck(terrain: dict[str, Any] | None, piece: Piece, fraction: float, p: Point) -> float | None:
    """方案路段完工后的路面高程，开工前后都用它算。

    取自 CourseSplitSystem.CourseHeightData，与长短无关：
      - 贴地的沿地面走。
      - 抬起的在两端路面之间走直线；地面高过这条直线，或直线离水面不到 8 m 时，跟着地面或水面以上 8 m 走。
      - 两端都在地下的，按较浅一头的埋深跟着地面走，不高于两端连线。
      - 一端贴地、一端下沉的沿地面走，不高于两端连线。
    [实测: 单城 4000 多个已建取样点，误差中位 0.2–0.5 m] 没有算：只抬一头又不足 4 m 时，游戏会降得更快；坡度上限带来的抬高。
    """
    ground = None if terrain is None else _surface(terrain, p, piece.elevation(fraction))
    if ground is None or max(abs(piece.e1), abs(piece.e2)) <= 1:
        return ground
    a, b = _surface(terrain, piece.path[0], piece.e1), _surface(terrain, piece.path[2], piece.e2)
    if a is None or b is None:
        return ground
    line, bare, high = a + (b - a) * fraction, _surface(terrain, p, 0.0), max(piece.e1, piece.e2)
    if high <= 1:
        return min(bare + high if high < -1 else bare, line)
    if min(piece.e1, piece.e2) < -1:
        return line
    depth = _water_depth(terrain, p)
    return max(line, bare + depth + 2 * ELEVATION_LIMIT_M if depth >= WET_DEPTH_M else bare)


def _rise(terrain: dict[str, Any] | None, a: Piece, at: float, b: Piece, theirs: float, p: Point) -> float:
    """两条方案路在 p 处交叉时，b 的路面比 a 高多少。缺地形时按 elev 相减。"""
    low, high = _deck(terrain, a, at, p), _deck(terrain, b, theirs, p)
    return b.elevation(theirs) - a.elevation(at) if low is None or high is None else high - low


def _above(terrain: dict[str, Any] | None, road: dict[str, Any], fraction: float, p: Point,
           piece: Piece, at: float) -> tuple[float, float] | None:
    """现有道路比方案路段高多少（可为负），以及误差。缺高程返回 None。"""
    mine, theirs = _deck(terrain, piece, at, p), _road_height(road, fraction)
    return None if mine is None or theirs is None else (theirs - mine, _relief(terrain, p))


def _apart(terrain: dict[str, Any] | None, road: dict[str, Any], fraction: float, p: Point,
           piece: Piece, at: float, twin: Piece | None = None) -> tuple[float, float]:
    """现有道路与方案路段在该处的高差，以及算作不同层的下限。

    现有道路就是本方案已修好的 twin 时，按方案里的抬升比，端点该不该相接才会开工前后结论一致。
    """
    if twin:
        return abs(twin.elevation(_nearest(twin.points, p)[1]) - piece.elevation(at)), LEVEL_GAP_M
    found, elev = _above(terrain, road, fraction, p, piece, at), piece.elevation(at)
    if found is None:
        return 0.0, LEVEL_GAP_M
    # 坡地误差大。方案这里离地半层以上，现有道路却更靠近地面，就不必再留误差：误差对两者是同一个数。
    grounded = abs(elev) >= LEVEL_GAP_M and found[0] * elev < 0 and abs(found[0]) > abs(elev) / 2
    return abs(found[0]), LEVEL_GAP_M + (0.0 if grounded else found[1])


def _built(pieces: list[Piece], net: str, existing: list[dict[str, Any]], terrain: dict[str, Any] | None,
           known: dict[int, set[int]] | None = None, tight: bool = False) -> dict[int, set[int]]:
    """现场已按方案修好的路段序号 → 对应的现有路段序号。施工途中重编工单时，它们会同时出现在快照里。known 是已经认出来的，不再重认；tight 时高差不放宽地形误差。见 changed_roads。"""
    twins: dict[str, _Nearby] = defaultdict(_Nearby)
    geometry = []
    for k, road in enumerate(existing):
        geometry.append(_road_points(road))
        twins[str(road.get("prefab")).casefold()].add(k, geometry[k])
    # 平面上沿途都有同名道路的，记下各取样点的候选：(取样点, 长度比例, [(现有路段, 在它上面的比例)])。
    along: dict[int, list[tuple[Point, float, list[tuple[int, float]]]]] = {}
    for i, piece in enumerate(pieces):
        line, twin = piece.points, [twins[name] for name in piece.prefabs if name in twins]
        if piece.net != net or not twin or known and i in known:
            continue
        spots, back = [], functools.cache(lambda k, line=line, piece=piece: turned_back(
            line, geometry[k], str(existing[k].get("prefab")), piece.prefab))
        for p, f in _samples(line, max(1.0, min(16.0, _length(piece.path) / 4))):
            reach = SNAP_M if min(dist(p, line[0]), dist(p, line[-1])) < SNAP_M else BUILT_OFFSET_M
            hits = [(k, at) for index in twin for k, gap, at in index.close(p) if gap <= reach and not back(k)]
            if not hits:
                break
            spots.append((p, f, hits))
        else:
            along[i] = spots

    def height(k: int, at: float) -> float:
        y = _road_height(existing[k], at)
        return math.nan if y is None else y

    def same(piece: Piece, spots: list[tuple[Point, float, list[tuple[int, float]]]], heights: list[list[float]]) -> bool:
        """沿途高度是否对得上：按 _deck 算，或按两端高程连成的直线算（快照只有两端高程）。"""
        seen: list[tuple[float, int, float, float]] = []  # 抬升处各取样点：(长度比例, 现有路段, 离方案高度, 离地面)
        for p, f, hits in spots:
            deck, found = _deck(terrain, piece, f, p), []
            for k, y in ((k, height(k, at)) for k, at in hits):
                if deck is None or math.isnan(y):
                    break
                found.append((min(abs(y - want) for want in (deck, *(a + (b - a) * f for a in heights[0] for b in heights[1]))), k, y))
            else:
                gap, k, y = min(found)
                if gap >= LEVEL_GAP_M + (0.0 if tight else _relief(terrain, p)):
                    return False
                if abs(piece.elevation(f)) >= LEVEL_GAP_M:
                    seen.append((f, k, gap, abs(y - _surface(terrain, p, 0.0))))
        def fits(rows: list[tuple[float, int, float, float]]) -> bool:
            planned, ground = (sum(row[n] for row in rows) for n in (2, 3))
            return planned < ground or planned == ground == 0

        # 坡地误差大，正下方贴着地面的老街也可能在误差内：抬升处要更像方案的高度，而不是更像地面。整段和每条现有路段都要比：
        # 只建了一半时，另一半的老街会被建好的那半盖过去。隧道口、桥头游戏会自己调坡，只有贴地那一头可以有一小截更像地面。
        if not fits(seen):
            return False
        odd = {k for k in {row[1] for row in seen} if not fits([row for row in seen if row[1] == k])}
        off, on = [row[0] for row in seen if row[1] in odd], [row[0] for row in seen if row[1] not in odd]
        return not off or bool(on) and (max(off) - min(off)) * _length(piece.path) <= PORTAL_BEND_M and (
            abs(piece.e1) < LEVEL_GAP_M and max(off) < min(on) or abs(piece.e2) < LEVEL_GAP_M and min(off) > max(on))

    def mine(line: list[Point], k: int) -> bool:
        """两端附近和交叉处也会碰到同名的别的路：中点落在方案线上、走向又一致的才是它自己。"""
        points = geometry[k]
        gap, at = _nearest(line, _along(points, 0.5))
        u, v = _heading(points, 0.5), _heading(line, at)
        return gap <= BUILT_OFFSET_M and abs(u[0] * v[0] + u[1] * v[1]) >= PARALLEL_COS

    built: dict[int, set[int]] = dict(known or {})
    planned = _Nearby()
    for i in built:
        planned.add(i, pieces[i].points)
    fresh = True
    while fresh:  # 接在已建高架上的路，端头高度跟着高架走，要等高架认出来以后再认
        fresh = False
        for i in [i for i in along if i not in built]:
            piece, line = pieces[i], pieces[i].points
            heights = []
            for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
                ground = None if terrain is None else _surface(terrain, end, elev)
                heights.append([] if ground is None else [ground])
                for j, at in planned.at(end):
                    if abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M:
                        k = min(built[j], key=lambda k: _nearest(geometry[k], end)[0])
                        heights[-1].append(height(k, _nearest(geometry[k], end)[1]))
            if not same(piece, along[i], heights):
                continue
            near = {k for p, _ in _samples(line, SNAP_M) for name in piece.prefabs if name in twins
                    for k, _, _ in twins[name].close(p)}
            built[i] = {k for k in near if mine(line, k) and not turned_back(
                line, geometry[k], str(existing[k].get("prefab")), piece.prefab)}
            if built[i]:
                planned.add(i, line)
                fresh = True
    return built


def turned_back(line: list[Point], points: list[Point], name: str, prefab: str) -> bool:
    """方案和现场都是单行路、路型不同，方向又相反：不是同一条路换的型。"""
    return (name.casefold() != prefab.casefold() and _one_way(name) and _one_way(prefab)
            and _aligned(line, points, _nearest(line, _along(points, 0.5))[1]) < 0)


@dataclass(frozen=True)
class Changed:
    """没认成已建，但整条线位上已有同层现有道路、只是路型不同的方案路段。前三项是 路段序号 → 现有路段序号。"""
    built: dict[int, set[int]]  # 各项检查按已建看的：同是快速路或同是普通路，以及 roadworks 已登记的
    loose: dict[int, set[int]]  # 没登记的（只列路型不同的那几段），编本期工单时停
    maybe: dict[int, set[int]]  # 高差或原生节点接续未证实，只提醒
    existing: list[dict[str, Any]]


def changed_roads(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], terrain: dict[str, Any] | None,
                  built: dict[int, set[int]]) -> Changed:
    """以后的 roadworks 会把它换成现场这种路型的，算已登记。已认作别的方案路的、立交自带的，不算它换的型。"""
    names = tuple(dict.fromkeys(str(road.get("prefab")) for road in existing if not road.get("partOfBuilding")))
    taken = {k for i, roads in built.items() if pieces[i].net == "road" for k in roads}
    here = {i for i, piece in enumerate(pieces) if piece.net == "road" and i not in built}
    works = [(work, _polyline(_segment_path(seg))) for work in plan.get("roadworks") or []
             if work["action"] == "replace" and work.get("net", "road") == "road" for seg in work["segments"]]
    out, index = Changed({}, {}, {}, existing), _Nearby()
    geometry = [_road_points(road) for road in existing]
    for k, line in enumerate(geometry):
        index.add(k, line)

    def beyond(piece: Piece, own: set[int]) -> dict[int, str]:
        """在方案线位上重合一段、又伸出线外的候选。合段后的中点有时不在方案线上。"""
        length: dict[int, float] = defaultdict(float)
        step = 4.0
        for p, f in _samples(piece.points, step):
            for k, gap, at in index.close(p):
                if k not in own and gap <= BUILT_OFFSET_M and not existing[k].get("partOfBuilding") and _aligned(piece.points, geometry[k], f, at):
                    length[k] += step
        return {k: name for k, size in length.items() if size > 2 * SNAP_M
                and not turned_back(piece.points, geometry[k], name := str(existing[k].get("prefab")), piece.prefab)}

    @functools.cache
    def readback() -> Any:
        # 与放地对账共用原生曲线、高度和唯一通路核验，只在确有候选换型时建立索引。
        from zoning_road_readback import Readback

        return Readback(pieces, existing, terrain, lambda _: False)

    def continuous(piece: Piece, own: dict[int, str]) -> set[int]:
        if terrain is None:
            return set()
        reader = readback()
        aliases = set(own)
        matches = [reader.find(piece, aliases)]
        if not _one_way(piece.prefab) and not piece.toward and any(map(_one_way, own.values())):
            start, controls, end = piece.path
            reverse = (end, controls[::-1] if controls and isinstance(controls[0], tuple) else controls, start)
            matches.append(reader.find(replace(piece, path=reverse, e1=piece.e2, e2=piece.e1), aliases))
        if any(match.reason == "AMBIGUOUS_CURRENT_PATH" for match in matches):
            return set()
        routes = {frozenset(match.roads) for match in matches if match.roads and set(match.roads) <= aliases}
        return set(routes.pop()) if len(routes) == 1 else set()
    wide = [replace(piece, alt=names) if i in here else piece for i, piece in enumerate(pieces)]
    known = {i: roads for i, roads in built.items() if pieces[i].net == "road"}
    for tight in (True, False):
        for i, roads in _built(wide, "road", existing, terrain, {**known, **out.built, **out.loose}, tight).items():
            if i not in here or i in out.built or i in out.loose:
                continue
            piece = pieces[i]
            own = {k: str(existing[k].get("prefab")) for k in roads if not existing[k].get("partOfBuilding")}
            reach = min(SNAP_M, _length(piece.path) / 4)
            if not covers_line(piece.points, [_road_points(existing[k]) for k in own], reach):
                own.update(beyond(piece, set(own)))
            own = {k: name for k, name in own.items() if name.casefold() in piece.prefabs or k not in taken}
            other = {k for k, name in own.items() if name.casefold() not in piece.prefabs}
            if not other or not covers_line(piece.points, [geometry[k] for k in own], reach):
                continue
            matched = continuous(piece, own) if tight else set()
            left = {k for k in other & (matched or other) if not any(
                work["phase"] >= piece.phase and work["prefab"].casefold() == own[k].casefold()
                and road_along(line, geometry[k]) for work, line in works)}
            if not tight or not matched:
                if left:
                    out.maybe[i] = left
                continue
            if left:
                out.loose[i] = left
            if all(_fast(piece) == _is_expressway(own[k]) for k in left):
                out.built[i] = matched & roads
    return out


def _fast(piece: Piece) -> bool:
    return piece.road_class == "expressway" or _is_expressway(piece.prefab)


def _spots(pieces: list[Piece], existing: list[dict[str, Any]], found: dict[int, set[int]]) -> dict[str, list[dict[str, Any]]]:
    """路的编号 → 现场那几段路的路型和起讫（单行路就是行车方向）。"""
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for i, roads in found.items():
        piece = pieces[i]
        for k in sorted(roads):
            line, name = _road_points(existing[k]), str(existing[k].get("prefab"))
            rows[piece.base].append({
                "link": piece.base, "planned": piece.prefab, "prefab": name, "road": _road_name(existing[k]),
                "from": [r1(v) for v in line[0]], "to": [r1(v) for v in line[-1]],
                "why": "expressway" if _fast(piece) != _is_expressway(name) else "oneway" if _one_way(piece.prefab) != _one_way(name)
                else "grid" if "/" in piece.base else "type"})
    return rows


def _spots_text(rows: dict[str, list[dict[str, Any]]]) -> str:
    return "；".join(f"{base}（方案 {spots[0]['planned']}）现场 " + "、".join(
        f"{s['prefab']} ({s['from'][0]:g}, {s['from'][1]:g})–({s['to'][0]:g}, {s['to'][1]:g})" for s in spots[:3])
        + (f" 等 {len(spots)} 段" if len(spots) > 3 else "") for base, spots in list(rows.items())[:6]) + (" 等" if len(rows) > 6 else "")


# 换型没登记时各种情形的处理办法。单双向和网格的写法都经执行器回读试过：那一期不发请求，认作已换。
_BY_REPLACE = ("在以后的一期写 roadworks 的 replace 补登：segments 用 segments 命令按现场行车方向取，每段的 prefab 改回方案原路型，"
               "目标 prefab 写现场路型；先跑完那一期（只核对，不会再换），再重编本期")
CHANGED_HOW = {
    "type": "治堵单换过型的，把现场路型登记进这条 link 的 changed_to",
    "oneway": "单双向变了的，changed_to 不收，" + _BY_REPLACE,
    "grid": "网格的边没有 changed_to，" + _BY_REPLACE,
    "expressway": "一个是快速路、一个不是的，不会是治堵换的型，按没建检查"}


def changed_notes(pieces: list[Piece], changed: Changed) -> list[dict[str, Any]]:
    """没登记的换型，每期写成一条提醒；说不准的另写一条。"""
    out = []
    for code, found in (("ROAD_TYPE_CHANGED", changed.loose), ("ROAD_TYPE_MAYBE_CHANGED", changed.maybe)):
        for phase in sorted({pieces[i].phase for i in found}):
            rows = _spots(pieces, changed.existing, {i: roads for i, roads in found.items() if pieces[i].phase == phase})
            spots = [spot for group in rows.values() for spot in group]
            sure = code == "ROAD_TYPE_CHANGED"
            how = "；".join(text for why, text in CHANGED_HOW.items() if any(spot["why"] == why for spot in spots))
            out.append({"code": code, "phase": phase, "ids": [base.split("/")[0] for base in rows], "message": (
                f"第 {phase} 期 {len(rows)} 条路的线位上" + ("已有路，只是路型不同：" if sure else "可能已有路、只是路型不同（同层或原生节点接续尚未证实）：")
                + f"{_spots_text(rows)}。{how}。本来就打算把旧路换成新路型的，改写 roadworks 的 replace，不再画这条线；要另建的先拆旧路或改线。"
                + (f"处理前第 {phase} 期工单编不出来，免得在原路上再铺一遍" if sure else "先到现场核对；不处理，施工到这里可能停在 DEVIATED")),
                "changed": spots})
    return out


def _accepted_note(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], built: dict[int, set[int]]) -> dict[str, Any] | None:
    """凭 changed_to 认作已建的路，合成一条。程序分不清是治堵换的型，还是本来要新建、却把旧路填了进去。"""
    listed = {link["id"]: {name.casefold() for name in link["changed_to"]} for link in plan.get("links", []) if link.get("changed_to")}
    found = {}
    for i, roads in built.items():
        names, own = listed.get(pieces[i].source, set()), pieces[i].prefab.casefold()
        if pieces[i].net == "road" and (hit := {k for k in roads if str(existing[k].get("prefab")).casefold() in names - {own}}):
            found[i] = hit
    if not found:
        return None
    rows = _spots(pieces, existing, found)
    return {"code": "CHANGED_TO_ACCEPTED", "ids": list(rows), "message": (
        f"{len(rows)} 条路凭 changed_to 认作已建，施工不会再铺：{_spots_text(rows)}。逐条核对确实是修好以后换的型；"
        "本来要在旧路上新建的不能这样登记，新路会一直没建"), "changed": [spot for spots in rows.values() for spot in spots]}


def unregistered_changes(plan: dict[str, Any], pieces: list[Piece], snapshot: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """编第 phase 期工单前用：到这一期为止没登记的换型，每期一条。只看到这一期为止的方案和改建。"""
    pieces, terrain = [piece for piece in pieces if piece.phase <= phase], _usable_terrain(snapshot)
    existing = after_roadworks(plan, _existing_roads(snapshot) or [], phase)
    changed = changed_roads(plan, pieces, existing, terrain, _built(pieces, "road", existing, terrain))
    return [note for note in changed_notes(pieces, changed) if note["code"] == "ROAD_TYPE_CHANGED"]


def _twins(pieces: list[Piece], built: dict[int, set[int]], net: str) -> dict[int, Piece]:
    """现有路段序号 → 它对应的方案路段。"""
    return {k: pieces[i] for i, roads in built.items() if pieces[i].net == net for k in roads}


def _ramps(plan: dict[str, Any], pieces: list[Piece], built: dict[int, set[int]]) -> tuple[set[str], set[int]]:
    """标了 ramp 的 link，以及它们已经建成的那些现有路段；快照里的路不带这个标记。"""
    bases = {link["id"] for link in plan.get("links", []) if link.get("ramp")}
    # 名字就是匝道的（单车道单行高速）换成多车道以后仍是匝道。
    return bases, {k for i, roads in built.items() if pieces[i].net == "road" and (pieces[i].base in bases or _is_ramp(pieces[i].prefab)) for k in roads}


# 两条路的相接处：(路段或现有道路的键, 长度比例)，键为 ("piece", 序号) 或 ("road", 序号)。
Contact = tuple[tuple[tuple[str, int], float], tuple[tuple[str, int], float]]


def _check_network(plan: dict[str, Any], pieces: list[Piece], snapshot: dict[str, Any], sites: dict[str, Site],
                   terrain: dict[str, Any] | None, report: _Report) -> tuple[list[Contact], dict[int, set[int]]] | None:
    """道路接入外部连接，以及吸附只看平面距离造成的误接。

    返回道路相接处和现场已建成的路段（见 _built）；快照缺现状路网或外部连接时返回 None。
    """
    groups = _Groups()
    find, join = groups.find, groups.join
    contacts: list[Contact] = []

    outside_block = snapshot.get("outside_connections")
    outside = outside_block.get("items") if isinstance(outside_block, dict) else None
    existing = _existing_roads(snapshot)
    for field, value in (("snapshot.outside_connections", outside), ("snapshot.road_graph.roads", existing)):
        if not isinstance(value, list):
            report.error("DATA_MISSING", f"快照缺 {field.removeprefix('snapshot.')}，无法判断道路是否接入外部连接",
                         field=field)
    known = isinstance(outside, list) and existing is not None

    def apart(k: int, fraction: float, p: Point, piece: Piece, at: float) -> tuple[float, float]:
        return _apart(terrain, existing[k], fraction, p, piece, at, twins.get(k))

    present, planned = _Nearby(), {net: _Nearby() for net in NETS}
    built: dict[int, set[int]] = {}
    twins: dict[int, Piece] = {}
    if known:
        for k, road in enumerate(existing):
            join(("node", road["startNode"]), ("node", road["endNode"]))
            join(("road", k), ("node", road["startNode"]))
            present.add(k, _road_points(road))
        built = _built(pieces, "road", existing, terrain)
        # 换过型的也是现场的路，下面各项检查按已建看，否则它会和自己平交、贴近。快速路和普通路之间的不算换型，照没建查。
        changed = changed_roads(plan, pieces, existing, terrain, built)
        for note in filter(None, [*changed_notes(pieces, changed), _accepted_note(plan, pieces, existing, built)]):
            report.warn(**note)
        absent = {piece.source for i, piece in enumerate(pieces) if not any(i in found for found in (built, changed.built, changed.loose, changed.maybe))}
        for link in plan.get("links", []):
            if link.get("changed_to") and link["id"] in absent:
                report.warn("CHANGED_TO_NOT_FOUND", f"{link['id']} 写了 changed_to，现场线位上却没有整段对得上的 {link['prefab']} 或 "
                            f"{'、'.join(link['changed_to'])}（单行路方向相反的也不算）；写错了就改，还没建就删掉它", [link["id"]], link["phase"])
        built.update(changed.built)
        twins = _twins(pieces, built, "road")
        for item in outside:
            if "Road" not in (item.get("types") or []):
                continue
            place, node = item["position"], item.get("node")
            join("outside", ("node", node["index"]) if node else ("gate", place["x"], place["z"]))
            for k, _ in present.at((place["x"], place["z"])):
                join("outside", ("road", k))
        types = {kind for item in outside for kind in item.get("types") or []}
        for node in plan.get("nodes", []):
            if node.get("gateway") and node["gateway"] not in types:
                report.error("GATEWAY_NOT_FOUND", f"{node['id']} 标为 {node['gateway']} 外部接入点，快照里没有这类外部连接",
                             [node["id"]])
    gates = [(("gate", i["position"]["x"], i["position"]["z"]), (i["position"]["x"], i["position"]["z"]))
             for i in outside or [] if "Road" in (i.get("types") or [])]
    hubs = [(f["id"], f["phase"], sites[f["id"]], _hub_ends(plan, f, sites[f["id"]])) for f in plan.get("facilities", [])
            if f["place"] == "interchange" and f["id"] in sites]

    conflicts: dict[tuple[str, str], int] = {}
    misfit: dict[tuple[str, int], dict[str, float]] = defaultdict(dict)
    unsure: dict[int, list[str]] = defaultdict(list)
    pulled: dict[tuple[str, int, str], Point] = {}

    def joint(i: int, side: float) -> bool:
        """这一端是不是三次曲线拆段的接头。"""
        j = i + (1 if side else -1)
        return (0 <= j < len(pieces) and pieces[i].path[1] is not None and pieces[j].base == pieces[i].base
                and dist(pieces[i].path[2 if side else 0], pieces[j].path[0 if side else 2]) < 1e-6)

    def passing(i: int, side: float, line: list[Point]) -> bool:
        """曲线本来就在接头附近与 line 相接：接头被吸过去也还是那个路口。"""
        end, other = pieces[i].path[2 if side else 0], _Nearby()
        other.add(0, line)
        near = [_along(points, at) for points in (pieces[i].points, pieces[i + (1 if side else -1)].points)
                for _, at, _ in other.crossings(points)] + [line[0], line[-1]]
        return any(dist(end, p) < 2 * SNAP_M for p in near)

    before = _built_before(pieces)
    on_road: dict[int, dict[float, dict[int, float]]] = defaultdict(dict)  # 路段 → 端 → {所接的现有道路: 在它上面的比例}
    in_hub: dict[tuple[str, int], list[str]] = defaultdict(list)
    off_hub: dict[tuple[str, int], list[str]] = defaultdict(list)
    for spec in plan["phases"]:
        current = [(i, p) for i, p in enumerate(pieces) if p.phase == spec["no"]]
        for i, piece in current:
            planned[piece.net].add(i, piece.points)
        for i, piece in current:
            me = "piece", i
            for side, end, elev in ((0.0, piece.path[0], piece.e1), (1.0, piece.path[2], piece.e2)):
                for host, fraction in planned[piece.net].at(end):
                    other = pieces[host]
                    if abs(other.elevation(fraction) - elev) < LEVEL_GAP_M:
                        if (piece.net == "road" and other.base != piece.base and joint(i, side)
                                and before(host, i) and not passing(i, side, other.points)):
                            pulled[piece.source, piece.phase, other.source] = end
                            continue
                        join(me, ("piece", host))
                        if piece.net == "road" and host != i:
                            contacts.append(((me, side), (("piece", host), fraction)))
                    # 后修的高架从已有端点上方经过不会吸附，只看先修或分不出先后的路。
                    elif before(host, i):
                        if joint(i, side):
                            pulled[piece.source, piece.phase, other.source] = end
                        else:
                            conflicts.setdefault((piece.source, other.source), piece.phase)
                if piece.net != "road" or not known:
                    continue
                for k, fraction in present.at(end):
                    gap, limit = (0.0, LEVEL_GAP_M) if i in built else apart(k, fraction, end, piece, side)
                    if gap >= limit:
                        if joint(i, side):
                            pulled[piece.source, piece.phase, _road_name(existing[k])] = end
                        else:
                            misfit[piece.source, piece.phase][_road_name(existing[k])] = r1(gap)
                        continue
                    if gap >= LEVEL_GAP_M:
                        unsure[piece.phase].append(piece.source)
                    if i not in built and joint(i, side) and not passing(i, side, _road_points(existing[k])):
                        pulled[piece.source, piece.phase, _road_name(existing[k])] = end
                        continue
                    join(me, ("road", k))
                    contacts.append(((me, side), (("road", k), fraction)))
                    if i not in built and k not in twins:
                        on_road[i].setdefault(side, {})[k] = fraction
                for key, place in gates:
                    if dist(end, place) < SNAP_M:
                        join(me, key)
                        join("outside", key)
                for hub, phase, site, ends in hubs:
                    if phase > piece.phase or dist(end, site.at) > math.hypot(*site.size) / 2:
                        continue
                    if not ends:  # 模组立交可能读不出路端
                        in_hub[hub, piece.phase].append(piece.source)
                    elif min(dist(end, spot) for spot in ends) >= SNAP_M:
                        off_hub[hub, piece.phase].append(piece.source)
                        continue
                    join(me, ("hub", hub))
            if piece.net != "road":
                continue
            # 同层道路在中段十字相交时，游戏会自动断开成路口。
            for host, mine, theirs in planned["road"].crossings(piece.points):
                if host != i and abs(_rise(terrain, piece, mine, pieces[host], theirs, _along(piece.points, mine))) < LEVEL_GAP_M:
                    join(me, ("piece", host))
                    contacts.append(((me, mine), (("piece", host), theirs)))
            for k, mine, theirs in present.crossings(piece.points) if known else ():
                p, twin = _along(piece.points, mine), twins.get(k)
                gap = (abs(_rise(terrain, piece, mine, twin, _nearest(twin.points, p)[1], p)) if twin else
                       _apart(terrain, existing[k], theirs, p, piece, mine)[0])
                if i in built or gap < LEVEL_GAP_M:
                    join(me, ("road", k))
                    contacts.append(((me, mine), (("road", k), theirs)))
        # 段号后的 @ 是环岛切开的旧路，靠更晚分期的环接通，断没断由 _check_torn_down 查。
        loose = [p.source for i, p in current if known and p.net == "road"
                 and "@" not in p.op_id.partition("#")[2] and find(("piece", i)) != find("outside")]
        if loose:
            report.error("PHASE_NOT_CONNECTED", f"第 {spec['no']} 期有道路没有接到任何外部连接", loose, spec["no"])
    cut_at: dict[int, list[tuple[int, float]]] = defaultdict(list)  # 现有道路 → 会在哪里被方案道路切开
    for ((_, i), _), ((what, k), fraction) in contacts:
        if what == "road":
            cut_at[k].append((i, fraction))
    for i, sides in on_road.items():
        for k in set(sides.get(0.0, ())) & set(sides.get(1.0, ())):
            low, high = sorted((sides[0.0][k], sides[1.0][k]))
            u, line = _heading(_road_points(existing[k]), 0.5), pieces[i].points
            gap, at = _nearest(line, _along(_road_points(existing[k]), (low + high) / 2))
            v, tips = _heading(line, at), (line[0], line[-1])
            own = str(existing[k].get("prefab")).casefold() in pieces[i].prefabs and all(
                min(dist(p, tip) for tip in tips) < SNAP_M for p in (_road_points(existing[k])[0], _road_points(existing[k])[-1]))
            if (own  # 多半就是它自己：快照没带曲线时，已修的弯路看起来是直的
                    or gap < SNAP_M and abs(u[0] * v[0] + u[1] * v[1]) >= PARALLEL_COS  # 顺着现有道路铺的另有检查
                    or any(j != i and low < f < high and before(j, i) for j, f in cut_at[k])):
                continue
            report.error("SAME_ENDS", f"{pieces[i].source} 的两端接在同一段现有道路 {_road_name(existing[k])} 上，中间没有别的路口：游戏在两个节点之间只留一条路，"
                         "桥会拒绝。请在这条路中间加一个节点，分成两条 link", [pieces[i].source], pieces[i].phase, existing=[_road_name(existing[k])],
                         at=[r1(v) for v in pieces[i].path[0]])
    for (source, host), phase in conflicts.items():
        report.error("SNAP_CONFLICT", f"{source} 的端点与 {host} 平面相距不到 {SNAP_M:.0f} m 但不同层；桥的吸附不看高度，"
                     "会错接到一起，请移动节点", [source, host], phase)
    for (source, phase), gaps in misfit.items():
        report.error("SNAP_CONFLICT", f"{source} 的端点与现有道路平面相距不到 {SNAP_M:.0f} m，高差却有 {max(gaps.values()):.0f} m；"
                     "桥的吸附不看高度，会错接上去。要接它就把节点 elev 改成它离地的高度，不接就移开节点", [source], phase,
                     existing_height_gap_m=gaps)
    sources = {piece.source for piece in pieces}
    splits = {source: _clear_splits(plan, source, pieces, planned, present, twins, before) for source in {key[0] for key in pulled}}
    for (source, phase, host), p in pulled.items():
        found = splits[source]
        report.error("JOINT_WOULD_SNAP", f"{source} 的三次曲线要拆成几段修，拆段接头离 {host} 不到 {SNAP_M:.0f} m，施工时会被桥吸过去接错；" + (
                         f"把 splits: {json.dumps(found)} 填进 {source}，换个地方拆就行，不用动节点和控制点" if found is not None else
                         f"换了拆法也避不开，请调整控制点，让曲线更快离开那条路，或把它拆成两条 link，接头放到 {SNAP_M:.0f} m 以外"),
                     [source, *([host] if host in sources else [])], phase, at=[r1(v) for v in p],
                     **({} if host in sources else {"existing": [host]}), **({} if found is None else {"splits": found}))
    for phase, ids in unsure.items():
        report.warn("SNAP_CONFLICT", "端点与现有道路的高差超过半层，但仍在地形采样误差内；施工前看预演返回的高度", ids, phase)
    for (hub, phase), ids in in_hub.items():
        report.warn("INTERCHANGE_ENDS_UNVERIFIED", f"这些路段的端点落在立交 {hub} 的范围内，暂按接通计算；桥只在 {SNAP_M:.0f} m 内吸附，"
                    "立交建成后须按回执的 newNetEnds 核对端头坐标", ids, phase, interchange=hub)
    for (hub, phase), ids in off_hub.items():
        ends = next([[r1(x), r1(z)] for x, z in spots] for name, _, _, spots in hubs if name == hub)
        report.warn("INTERCHANGE_END_MISSED", f"这些路段的端点落在立交 {hub} 的范围内，但离它的每个路端都有 {SNAP_M:.0f} m 以上，"
                    "不算接通；要接立交就把端点改到路端坐标", ids, phase, interchange=hub, ends=ends)
    return (contacts, built) if known else None


def _clear_splits(plan: dict[str, Any], source: str, pieces: list[Piece], planned: dict[str, _Nearby], present: _Nearby,
                  twins: dict[int, Piece], before: Any) -> list[float] | None:
    """这条三次曲线换一组拆段接头，离现有道路和方案里的其他道路都在吸附距离以外；多留 0.5 m。"""
    link = next(link for link in plan["links"] if link["id"] == source)
    mine = [i for i, piece in enumerate(pieces) if piece.base == source]
    net, phase = pieces[mine[0]].net, pieces[mine[0]].phase

    def clear(p: Point, everyone: bool) -> bool:
        hosts = [j for j, _, _ in planned[net].within(p, SNAP_M + 0.5) if pieces[j].base != source and pieces[j].phase <= phase]
        roads = present.within(p, SNAP_M + 0.5) if net == "road" else ()
        return not (any(everyone or any(before(j, i) for i in mine) for j in hosts)
                    or any(k not in twins or twins[k].base != source for k, _, _ in roads))

    path = _link_path(plan, link)[0]
    # 换了接头，同期各路的先后可能跟着变，先试着避开同期全部的路。
    return _find_splits(path, lambda p: clear(p, True)) or _find_splits(path, lambda p: clear(p, False))


def _hub_ends(plan: dict[str, Any], facility: dict[str, Any], site: Site) -> list[Point]:
    """立交各路端的世界坐标。netEnds 相对中心、未旋转。"""
    turn = math.radians(site.rotation)
    return [(site.at[0] + e["x"] * math.cos(turn) + e["z"] * math.sin(turn), site.at[1] - e["x"] * math.sin(turn) + e["z"] * math.cos(turn))
            for e in plan["prefabs"][facility["prefab"]].get("netEnds") or []]


def tia_zones(plan: dict[str, Any], phase: int) -> list[dict[str, Any]]:
    """本期须先过 TIA 的高密分区。"""
    return [zone for zone in plan.get("zones", []) if zone["phase"] == phase and zone["density"] == "high"]


def _road_name(road: dict[str, Any]) -> str:
    entity = road.get("road") or {}
    return f"{entity.get('index')}:{entity.get('version')}"


def _merged_graph(pieces: list[Piece], existing: list[dict[str, Any]], contacts: list[Contact],
                  built: dict[int, set[int]]) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, tuple[str, set[int]]],
                                            dict[str, set[int]]]:
    """现状路网接上规划路段，在相接处断开。编号与体检输出一致。

    返回 (路段, 新路段编号 → 规划路段序号, 被切开的现有路段编号 → (原编号, 切它的规划路段), 节点编号 → 规划路段序号)。
    """
    groups = _Groups()
    lines: dict[tuple[str, int], list[Point]] = {("road", k): _road_points(r) for k, r in enumerate(existing)}
    lines.update({("piece", i): p.points for i, p in enumerate(pieces) if p.net == "road" and i not in built})
    size = {key: polyline_length(points) for key, points in lines.items()}
    cuts: dict[tuple[str, int], list[tuple[float, Any]]] = {}
    for key in lines:
        kind, k = key
        ends = [("node", existing[k][end]) for end in ("startNode", "endNode")] if kind == "road" else [(*key, 0), (*key, 1)]
        cuts[key] = [(0.0, ends[0]), (size[key], ends[1])]

    def station(key: tuple[str, int], fraction: float) -> Any:
        at = fraction * size[key]
        gap, node = min(((abs(at - s), name) for s, name in cuts[key]), key=lambda item: item[0])
        if gap >= SNAP_M:
            node = (*key, "cut", len(cuts[key]))
            cuts[key].append((at, node))
        return node

    for (a, fa), (b, fb) in contacts:
        if a in lines and b in lines:
            groups.join(station(a, fa), station(b, fb))

    names: dict[Any, Any] = {}
    # 合并后的节点沿用现有编号，才对得上快照里的路口属性。
    for node in sorted((node for marks in cuts.values() for _, node in marks), key=lambda node: node[0] != "node"):
        names.setdefault(groups.find(node), node[1] if node[0] == "node" else f"plan{len(names)}")
    by_node: dict[str, set[int]] = defaultdict(set)
    for (kind, i), marks in cuts.items():
        if kind == "piece":
            for _, node in marks:
                by_node[f"n{names[groups.find(node)]}"].add(i)

    roads, new, split = [], {}, {}
    for (kind, k), marks in cuts.items():
        points, total = lines[kind, k], size[kind, k] or 1.0
        marks.sort(key=lambda mark: mark[0])
        for part, ((s0, a), (s1, b)) in enumerate(zip(marks, marks[1:]), 1):
            start, end = names[groups.find(a)], names[groups.find(b)]
            whole = kind == "road" and len(marks) == 2
            if start == end and not whole:
                continue
            road = dict(existing[k]) if kind == "road" else {"prefab": pieces[k].prefab}
            road.update(startNode=start, endNode=end)
            if not whole:
                (x0, z0), (x1, z1) = _along(points, s0 / total), _along(points, s1 / total)
                label = _road_name(existing[k]) if kind == "road" else pieces[k].op_id
                road.update(road={"index": f"{label}~{part}" if len(marks) > 2 else label, "version": "plan"},
                            start={"x": x0, "z": z0}, end={"x": x1, "z": z1}, length=s1 - s0, controls=None)
                edge = f"road:{road['road']['index']}:plan"
                if kind == "piece":
                    new[edge] = k
                else:
                    split[edge] = f"road:{label}", by_node[f"n{start}"] | by_node[f"n{end}"]
            roads.append(road)
    return roads, new, split, by_node


def _along(points: list[Point], fraction: float) -> Point:
    left = fraction * polyline_length(points)
    for p, q in zip(points, points[1:]):
        step = dist(p, q)
        if left <= step and step:
            return p[0] + (q[0] - p[0]) * left / step, p[1] + (q[1] - p[1]) * left / step
        left -= step
    return points[-1]


def _is_oneway(prefab: Any) -> bool:
    return any(word in str(prefab).lower() for word in ("oneway", "one-way", "单行"))


def _one_way(prefab: Any) -> bool:
    return _is_oneway(prefab) or _is_ramp(prefab)


def _is_ramp(prefab: Any) -> bool:
    """游戏没有单独的匝道预制件，匝道就用单车道单行高速。"""
    return any(word in str(prefab).lower() for word in ("ramp", "匝道", "highway oneway - 1 lane"))


def _is_expressway(prefab: Any) -> bool:
    return norm_class(prefab) == "expressway" or str(prefab).lower().startswith(HIGHWAY_BRIDGES)


@dataclass(frozen=True)
class _Leg:
    """路口的一条腿。"""
    owner: str     # 同一条路穿过路口时，两条腿的 owner 相同
    role: str      # expressway、ramp 或 road
    oneway: bool
    away: Point    # 离开路口的方向，单位向量
    at: Point
    piece: Piece | None  # 现有道路为 None
    leaves: bool | None  # 单行路在这里是驶离还是驶入路口，双向路为 None；桥给的单行路也是从起点驶向终点


def _crosses(fast: list[_Leg], ramps: list[_Leg]) -> bool:
    """匝道从快速路上横穿过去，不是并入或驶出：有两条匝道腿分居贯通的快速路两侧，方向大致相对。

    两条都驶入或都驶离的不会有车横过去；两条都是现有道路的不归方案管。
    """
    def turn(a: _Leg, b: _Leg) -> float:
        return math.atan2(a.away[0] * b.away[1] - a.away[1] * b.away[0], a.away[0] * b.away[0] + a.away[1] * b.away[1]) % (2 * math.pi)

    def dot(a: _Leg, b: _Leg) -> float:
        return a.away[0] * b.away[0] + a.away[1] * b.away[1]

    for i, f in enumerate(fast):
        for g in (g for g in fast[i + 1:] if dot(f, g) < 0):
            for j, a in enumerate(ramps):
                for b in ramps[j + 1:]:
                    if not (a.piece or b.piece) or a.leaves is not None and a.leaves == b.leaves:
                        continue
                    # 同一条匝道穿过去的，角度再小也是横穿；两条匝道贴着快速路一进一出，是正常的交织。
                    clear = a.owner == b.owner or all(abs(dot(leg, f)) < WEAVE_COS for leg in (a, b))
                    if clear and dot(a, b) < 0 and (turn(f, a) < turn(f, g)) != (turn(f, b) < turn(f, g)):
                        return True
    return False


def _check_expressways(pieces: list[Piece], existing: list[dict[str, Any]], graph: Any, ramps: tuple[set[str], set[int]],
                       report: _Report) -> None:
    """快速路只能经匝道与其他道路相接。只查有方案路段参与的路口。"""
    roads, new, split, _ = graph
    marked = ramps[0] | {f"road:{_road_name(existing[k])}" for k in ramps[1]}
    known = {f"road:{_road_name(road)}": road for road in existing}
    legs: dict[Any, list[_Leg]] = defaultdict(list)
    for road in roads:
        edge = f"road:{_road_name(road)}"
        piece = pieces[new[edge]] if edge in new else None
        if piece:
            owner, prefab, fast = piece.base, piece.prefab, piece.road_class == "expressway" or _is_expressway(piece.prefab)
        else:
            owner = split[edge][0] if edge in split else edge
            prefab = known[owner].get("prefab")
            fast = _is_expressway(prefab)
            if known[owner].get("partOfBuilding") and edge not in split:
                continue  # 立交自带的路端
        role = "ramp" if owner in marked or _is_ramp(prefab) else "expressway" if fast else "road"
        points = _road_points(road)
        for node, (p, q), leaves in ((road["startNode"], points[:2], True), (road["endNode"], points[:-3:-1], False)):
            size, oneway = dist(p, q) or 1.0, _is_oneway(prefab)
            legs[node].append(_Leg(owner, role, oneway, ((q[0] - p[0]) / size, (q[1] - p[1]) / size), p, piece,
                                   leaves if oneway else None))

    flat: dict[tuple[str, int, bool], list[list[_Leg]]] = defaultdict(list)
    for meeting in legs.values():
        fast, main = ([leg for leg in meeting if leg.role in roles] for roles in (("expressway",), ("expressway", "road")))
        crossed = _crosses(fast, [leg for leg in meeting if leg.role == "ramp"])
        if not fast:
            continue
        # 两幅单行高速朝同一侧离开，说明它们在这里并成一条。
        pair = any(a.oneway and b.oneway and a.owner != b.owner and a.away[0] * b.away[0] + a.away[1] * b.away[1] > 0
                   for i, a in enumerate(fast) for b in fast[i + 1:])
        level_main = any(leg.piece for leg in main) and not (len(main) <= 2 or pair and len(main) == 3)
        if not crossed and not level_main:
            continue
        phase = max(leg.piece.phase for leg in meeting if leg.piece)
        # 高速尽头早就接着普通道路的，不是方案造成的平交。
        before = {leg.role for leg in main if not leg.piece and sum(x.owner == leg.owner for x in main) == 1}
        old = before == {"expressway", "road"} and (len(fast) == 1 or pair and len(fast) == 2)
        flat["warn" if old else "error", phase, not level_main].append(meeting)
    for (level, phase, only_ramps), found in sorted(flat.items(), key=lambda item: item[0]):
        ids = [leg.piece.source for meeting in found for leg in meeting if leg.piece]
        extra = {"count": len(found), "at": [[r1(v) for v in meeting[0].at] for meeting in found[:10]],
                 "existing": sorted({leg.owner.removeprefix("road:") for meeting in found for leg in meeting if not leg.piece})}
        if level == "warn":
            report.warn("EXPRESSWAY_AT_GRADE", "高速尽头已经接着普通道路，方案又接入一条；建议把新路口移到离高速尽头远一些的地方", ids, phase, **extra)
        elif only_ramps:
            report.error("EXPRESSWAY_AT_GRADE", f"匝道在同一处接上快速路的两侧，等于平着横穿过去，共 {len(found)} 处。把匝道改为上跨或下穿"
                         "（给节点设 elev）；本来是两条互不相干的匝道，就把接点沿快速路错开", ids, phase, **extra)
        else:
            report.error("EXPRESSWAY_AT_GRADE", f"快速路与其他道路同层平交，共 {len(found)} 处。改为上跨或下穿（给节点设 elev），"
                         "或用立交、匝道相接；多车道的单行匝道请标 ramp: true", ids, phase, **extra)


def _check_road_shape(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], graph: Any, built: dict[int, set[int]],
                      ramps: tuple[set[str], set[int]], terrain: dict[str, Any] | None, report: _Report) -> None:
    """折角、尖角和窄缝：都能修能通车，但不好看，也不利于行车和分区。只查有未建方案路段参与的地方，只警告。

    合并路网里拆开的路段只留弦线，走向一律回到原曲线上取。快照没带曲线控制点的现有道路看不出走向，不判。
    """
    roads, new, split, _ = graph
    known = {f"road:{_road_name(road)}": k for k, road in enumerate(existing)}
    twins = _twins(pieces, built, "road")

    def curve(road: dict[str, Any]) -> Path3 | None:
        if sc.road_curve_points(road) is None:
            return None
        c, (a, b) = road["controls"], ((road[end]["x"], road[end]["z"]) for end in ("start", "end"))
        return a, ((c[0], c[2]), (c[3], c[5])), b

    meetings: dict[Any, list[tuple[_Leg, bool, Any]]] = defaultdict(list)  # 腿、走向可信、另一端节点
    for road in roads:
        edge = f"road:{_road_name(road)}"
        piece = pieces[new[edge]] if edge in new else None
        if piece:
            owner, path, prefab, level, marked = piece.base, piece.path, piece.prefab, piece.road_class, piece.base in ramps[0]
        else:
            owner = split[edge][0] if edge in split else edge
            k = known[owner]
            path = None if existing[k].get("partOfBuilding") else curve(existing[k])
            prefab, marked = existing[k].get("prefab"), k in ramps[1]
            level = twins[k].road_class if k in twins else norm_class(prefab)
        role = "ramp" if marked or _is_ramp(prefab) else "expressway" if level == "expressway" or _is_expressway(prefab) else \
            "main" if level in ("arterial", "collector") else "local"
        nodes, oneway = (road["startNode"], road["endNode"]), _is_oneway(prefab)
        for side, sign in ((0, 1.0), (1, -1.0)):
            spot, x, z = tuple(road[("start", "end")[side]][axis] for axis in "xz"), 0.0, 0.0
            if path:
                at = _nearest(_polyline(path), spot)[1]
                x, z = _frame(path, at)[1]
                if not (x or z):  # 控制点与端点重合，切线取不到
                    x, z = _heading(_polyline(path), at)
            meetings[nodes[side]].append((_Leg(owner, role, oneway, (x * sign, z * sign), spot, piece, side == 0 if oneway else None),
                                          bool(x or z), nodes[1 - side]))

    def between(a: _Leg, b: _Leg) -> float:
        return math.degrees(math.acos(max(-1.0, min(1.0, a.away[0] * b.away[0] + a.away[1] * b.away[1]))))

    def twin(a: _Leg, b: _Leg) -> bool:
        """一进一出、朝同一侧离开的两条单行路，是双幅道路在这里分开或并拢。"""
        return a.oneway and b.oneway and a.leaves != b.leaves and between(a, b) < SHARP_DEG

    def swerve(ramp: _Leg, main: _Leg) -> float:
        """匝道与主线的夹角；都是单行时按行驶方向比，掉头甩出去的不能算顺着分出。"""
        angle = between(ramp, main)
        if ramp.oneway and main.oneway:
            return angle if ramp.leaves == main.leaves else 180.0 - angle
        return min(angle, 180.0 - angle)

    Found = dict[int, list[tuple[float, _Leg, _Leg]]]
    kinks: Found = defaultdict(list)
    sharp: Found = defaultdict(list)

    def note(found: Found, angle: float, a: _Leg, b: _Leg) -> None:
        if a.piece or b.piece:
            found[max(leg.piece.phase for leg in (a, b) if leg.piece)].append((angle, a, b))

    for meeting in meetings.values():
        beyond = {id(leg): far for leg, _, far in meeting}
        blind = {leg.role for leg, sure, _ in meeting if not sure}
        legs = [leg for leg, sure, _ in meeting if sure]
        side, fast = ([leg for leg in legs if leg.role == role] for role in ("ramp", "expressway"))
        for group, roles in (([leg for leg in legs if leg.role in ("expressway", "main")], {"expressway", "main"}),
                             (side if len(side) == len(meeting) else [], {"ramp"})):
            left = [] if blind & roles else list(group)  # 有一条腿看不出走向时，配对会配错
            while left:  # 先配方向最接近相反的一对；剩下单独一条的是丁字口支腿
                pairs = [(180.0 - between(a, b), i, j) for i, a in enumerate(left) for j, b in enumerate(left[:i])
                         if not twin(a, b) and beyond[id(a)] != beyond[id(b)]]  # 两头都相同的是叠在一起的路，另有检查
                if not pairs:
                    break
                bend, i, j = min(pairs)
                if bend > KINK_DEG:
                    note(kinks, bend, left[i], left[j])
                left = [leg for n, leg in enumerate(left) if n not in (i, j)]
        for ramp in side if fast else ():
            off, main = min(((swerve(ramp, f), f) for f in fast), key=lambda item: item[0])
            if math.cos(math.radians(off)) < WEAVE_COS:
                note(kinks, off, ramp, main)
        streets = [leg for leg in legs if leg.role in ("main", "local")] if len(meeting) > 2 else []
        for i, a in enumerate(streets):
            for b in streets[:i]:
                if between(a, b) < SHARP_DEG and not twin(a, b):
                    note(sharp, between(a, b), a, b)

    def tell(code: str, found: Found, text: str) -> None:
        for phase, items in sorted(found.items()):
            items.sort(key=lambda item: -item[0] if code == "ROAD_KINK" else item[0])
            report.warn(code, f"第 {phase} 期有 {len(items)} 处" + text.format(worst=items[0][0]),
                        list(dict.fromkeys(leg.piece.source for _, *legs in items for leg in legs if leg.piece)), phase, count=len(items),
                        spots=[{"at": [r1(v) for v in a.at], "angle_deg": r1(angle),
                                "roads": [leg.piece.op_id if leg.piece else leg.owner for leg in (a, b)]} for angle, a, b in items[:30]])

    tell("ROAD_KINK", kinks, "道路折角，最大 {worst:.0f} 度。转向处改成与两侧相切的弧线；匝道顺着主线行车方向分出或并入。"
                             "次干路沿街区外圈转的直角、车速 40 km/h 及以下落在路口内的转角可以保留")
    tell("ROAD_SHARP_ANGLE", sharp, "路口交角小于 70 度，最小 {worst:.0f} 度。把支路末端转正后再接；两片格网之间不要用短斜路补缝，"
                                    "对齐行列后直接贯通")

    def half(prefab: Any) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M

    lanes: list[tuple[str, Any, list[Point]]] = [
        (piece.prefab, piece, piece.points) for i, piece in enumerate(pieces)
        if piece.net == "road" and i not in built and piece.base not in ramps[0] and piece.road_class != "expressway"]
    lanes += [(str(road.get("prefab")), k, _road_points(road)) for k, road in enumerate(existing) if not road.get("partOfBuilding") and k not in ramps[1]]
    lanes = [lane for lane in lanes if not (_is_ramp(lane[0]) or _is_expressway(lane[0]))]
    near = _Nearby()
    for n, (_, _, points) in enumerate(lanes):
        near.add(n, points)
    beside: dict[int, list[tuple[Point, float, float, str, str]]] = defaultdict(list)  # 分期 → 位置、中线距离、代表的长度、本路、邻路
    for m, (prefab, mine, points) in enumerate(lanes):
        if not isinstance(mine, Piece):
            continue
        size = polyline_length(points)
        n = max(2, math.ceil(size / 16.0))
        for f in ((i + 0.5) / n for i in range(n)):
            p, u, found = _along(points, f), _heading(points, f), []
            for other, gap, at in near.within(p, STRIP_M + half(prefab) + 3 * CELL_M):
                name, theirs, line = lanes[other]
                planned = isinstance(theirs, Piece)
                if planned and (theirs.base == mine.base or theirs.phase > mine.phase or theirs.phase == mine.phase and other <= m):
                    continue
                v, wide = _heading(line, at), half(prefab) + half(name)
                if not (wide <= gap < STRIP_M + wide and 0.0 < at < 1.0 and abs(u[0] * v[0] + u[1] * v[1]) >= PARALLEL_COS) \
                        or _is_oneway(prefab) and _is_oneway(name):
                    continue
                apart = abs(theirs.elevation(at) - mine.elevation(f)) if planned else _apart(terrain, existing[theirs], at, p, mine, f, twins.get(theirs))[0]
                if apart < LEVEL_GAP_M:
                    found.append((gap, theirs.source if planned else _road_name(existing[theirs])))
            if found:
                gap, name = min(found)
                beside[mine.phase].append((p, gap, size / n, mine.source, name))
    for phase, spots in sorted(beside.items()):
        groups, cells = _Groups(), defaultdict(list)  # 挨着的取样点连成一条缝；路是几段拼的也算一条
        for i, (p, *_) in enumerate(spots):
            cell = math.floor(p[0] / 32), math.floor(p[1] / 32)
            for j in (j for dx in (-1, 0, 1) for dz in (-1, 0, 1) for j in cells[cell[0] + dx, cell[1] + dz]):
                if dist(p, spots[j][0]) <= 32.0:
                    groups.join(i, j)
            cells[cell].append(i)
        strips = defaultdict(list)
        for i, spot in enumerate(spots):
            strips[groups.find(i)].append(spot)
        items = sorted((min(strip, key=lambda s: s[1]) for strip in strips.values() if sum(s[2] for s in strip) >= STRIP_MIN_M), key=lambda s: s[1])
        if items:
            report.warn("ROADS_LEAVE_STRIP", f"第 {phase} 期有 {len(items)} 处平行道路之间放不下一排地块，最近的中线相距 {items[0][1]:.0f} m。"
                        "合并成一条，或拉开到放得下一排地块；中间是绿带、河道的写明用途", list(dict.fromkeys(s[3] for s in items)), phase, count=len(items),
                        spots=[{"at": [r1(v) for v in p], "gap_m": r1(gap), "roads": [a, b]} for p, gap, _, a, b in items[:30]])


def _check_ramp_throats(pieces: list[Piece], built: dict[int, set[int]], terrain: dict[str, Any] | None, report: _Report) -> None:
    """两条单车道匝道并成一条，或从一条分出：口子附近一高一低，路面会互相切到，施工时整批被拒。只警告。"""
    ends: dict[tuple[Point, bool], list[int]] = defaultdict(list)  # 端点、是不是从这里出发 → 匝道
    for i, piece in enumerate(pieces):
        if piece.net == "road" and _is_ramp(piece.prefab) and _is_oneway(piece.prefab):
            for end, leaves in ((0, True), (2, False)):
                ends[(r1(piece.path[end][0]), r1(piece.path[end][1])), leaves].append(i)

    def follow(i: int, leaves: bool) -> list[tuple[Point, float, float]]:
        """从口子沿匝道往外每 2 m 取一点：位置、路面高程、离地高度。走到下一个分合流口为止。"""
        found: list[tuple[Point, float, float]] = []
        while len(found) < 100:
            piece = pieces[i]
            n = max(1, math.ceil(polyline_length(piece.points) / 2.0))
            for f in (k / n if leaves else 1 - k / n for k in range(n + 1)):
                p = _bezier(piece.path, f)  # 抬升按曲线参数渐变，不按弧长
                deck, ground = _deck(terrain, piece, f, p), terrain and sc._terrain_height_at(terrain, *p)[0]
                rise = piece.elevation(f) if deck is None or ground is None else deck - ground
                found.append((p, rise if deck is None else deck, rise))
            far = piece.path[2 if leaves else 0]
            onward = ends[(r1(far[0]), r1(far[1])), leaves]
            if len(onward) != 1:
                break
            i = onward[0]
        return found

    throats: dict[tuple[int, Point], list[tuple[float, float, Piece, Piece]]] = defaultdict(list)
    for (at, leaves), legs in list(ends.items()):
        for a, b in ((a, b) for n, a in enumerate(legs) for b in legs[:n] if a not in built or b not in built):
            u, v = (_heading(pieces[i].points, 0.0 if leaves else 1.0) for i in (a, b))
            if u[0] * v[0] + u[1] * v[1] < THROAT_ANGLE_COS:
                continue
            lines, rise, height = (follow(a, leaves), follow(b, leaves)), 0.0, 0.0
            for mine, other in (lines, lines[::-1]):  # 一直一弯时，从哪条量到哪条结果不同，取大的
                for p, deck, above in mine:
                    q, theirs, over = min(other, key=lambda sample: dist(p, sample[0]))
                    if dist(p, q) > THROAT_M:
                        break
                    rise, height = max(rise, abs(deck - theirs)), max(height, above, over)
            slack = 0.0 if terrain is None else min(THROAT_SLACK_M, _relief(terrain, at))
            aloft = lines[0][0][2] > THROAT_HEIGHT_M  # 口子本来就在高架上的没有样本，只看高差
            if rise > THROAT_RISE_M + slack or height > THROAT_HEIGHT_M + slack and not aloft:
                throats[max(pieces[a].phase, pieces[b].phase), at].append((rise, height, pieces[b], pieces[a]))
    phases = defaultdict(list)
    for (phase, at), pairs in throats.items():
        phases[phase].append((at, pairs))
    for phase, items in sorted(phases.items()):
        report.warn("RAMP_THROAT", f"第 {phase} 期有 {len(items)} 处单车道匝道的合流或分流口，两条匝道中心线拉开 {THROAT_M:.0f} m 之前就一高一低，"
                    f"或已抬得太高，游戏多半按路面重叠拒绝。先并排走一段同高同坡的路（高差不超过 {THROAT_RISE_M} m，离地不超过 {THROAT_HEIGHT_M} m），"
                    "拉开后再爬升，见 01 册 §3.3；动工前以预演为准",
                    list(dict.fromkeys(piece.source for _, pairs in items for *_, a, b in pairs for piece in (a, b))), phase, count=len(items),
                    spots=[{"at": list(at), "rise_m": round(max(p[0] for p in pairs), 2), "height_m": round(max(p[1] for p in pairs), 2),
                            "roads": list(dict.fromkeys(piece.op_id for *_, a, b in pairs for piece in (a, b)))} for at, pairs in items[:30]])


def _net_kind(plan: dict[str, Any], net: str, prefab: str) -> str:
    """road、path、cable、cable_low、tram、subway 或 train。轨道先看 /prefabs/info 的 network.layers，没有才按名字认，认不出按火车从严。"""
    if net in ("road", "path"):
        return net
    if net == "power":
        return "cable_low" if "low-voltage" in prefab.lower() else "cable"
    layers = str(((plan.get("prefabs", {}).get(prefab) or {}).get("network") or {}).get("layers") or "").lower()
    for text in (layers, prefab.lower()):
        for kind, words in (("train", ("traintrack", "train")), ("subway", ("subway", "metro", "地铁")), ("tram", ("tram", "有轨"))):
            if any(word in text for word in words):
                return kind
    return "train"


def _clearance(lower: tuple[str, float, str], upper: tuple[str, float, str]) -> float:
    """上下两层路面至少要差多少米。参数是 (类别, 抬升, 预制件)。"""
    _, _, _, top, tunnel_top = NET_HEIGHTS_M[lower[0]]
    ground, deck, tunnel, _, _ = NET_HEIGHTS_M[upper[0]]
    bottom = deck if upper[1] > 0 else tunnel if upper[1] <= -ELEVATION_LIMIT_M else ground
    if upper[1] > 0:
        bottom = min(bottom, DEEP_DECK_M.get(upper[2], 0.0))
    return (tunnel_top if lower[1] <= -ELEVATION_LIMIT_M else top) - bottom


@dataclass(frozen=True)
class _Other:
    """与某段路相遇的另一条路，以相遇处为准。"""
    name: str
    prefab: str
    kind: str
    fast: bool      # 快速路或主干路
    ramp: bool
    phase: int
    above: float    # 比本路段高多少
    blur: float
    elev: float
    height: float | None = None  # 现有道路的路面高程
    host: tuple[Piece, float] | None = None  # 对方是方案里的路时，它和相遇处的长度比例


def _check_layers(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]],
                  tracks: list[dict[str, Any]] | None, cables: list[dict[str, Any]], terrain: dict[str, Any] | None,
                  contacts: list[Contact], built: dict[int, set[int]], ramps: tuple[set[str], set[int]], sites: dict[str, Site],
                  phase: int | None, report: _Report, raised: dict[str, Piece] | None = None) -> None:
    """路网之间的净空、轨道平交，轨道在节点处能否接通，新路与别的路贴得太近，以及地下的路、轨道与地缆的净空。

    tracks 是现有轨道，None 表示快照里没有；cables 是现有地缆，快照不带高程，埋深按方案里对应的那一段算；
    raised 是线头标高可能不按方案的地缆，见 plan_piers.raised_cables。
    """
    def half(prefab: Any) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M / 2 if "ground cable" in str(prefab).casefold() else CELL_M  # 现有道路的宽度不在方案里，按 16 m 宽估算

    current = {"road": existing, "rail": tracks or []}
    built = {**built, **_built(pieces, "track", current["rail"], terrain)}
    twins = {"road": _twins(pieces, built, "road"), "rail": _twins(pieces, built, "track")}
    mine = [i for i, p in enumerate(pieces) if p.net in ("road", "track") and i not in built]
    if tracks is None and mine:
        report.warn("RAIL_NOT_CHECKED", "快照没有 rail_graph（现有轨道），与现有轨道的平交、净空和贴近没有检查；"
                    "重新采集快照，或施工前在游戏里目视核对", field="snapshot.rail_graph")
    lines = _Nearby()
    for i in mine:
        lines.add(("piece", i), pieces[i].points)
    for what, items in current.items():
        for k, road in enumerate(items):
            lines.add((what, k), _road_points(road))
    widest = max((half(prefab) for prefab in {pieces[i].prefab for i in mine}
                  | {r.get("prefab") for items in current.values() for r in items}), default=0.0)
    # 地缆单独登记：它不和路、轨道相接，也不并成路口，只查上下够不够。
    cabled = _built(pieces, "power", cables, None)
    current["cable"], twins["cable"] = cables, _twins(pieces, cabled, "power")
    laying = [i for i, p in enumerate(pieces) if p.net == "power" and p.prefab.casefold().endswith("voltage ground cable") and i not in cabled]
    wires = _Nearby()
    for i in laying:
        wires.add(("piece", i), pieces[i].points)
    for k, wire in enumerate(cables):
        wires.add(("cable", k), _road_points(wire))

    def look(piece: Piece, key: tuple[str, int], fraction: float, p: Point, mine: float) -> _Other | None:
        what, k = key
        elev = piece.elevation(mine)
        if what == "piece":
            other = pieces[k]
            e = other.elevation(fraction)
            return None if other.base == piece.base else _Other(
                other.source, other.prefab, _net_kind(plan, other.net, other.prefab),
                other.road_class in ("expressway", "arterial") or _is_expressway(other.prefab),
                other.base in ramps[0] or _is_ramp(other.prefab), max(other.phase, piece.phase), e - elev, 0.0, e, host=(other, fraction))
        road, twin = current[what][k], twins[what].get(k)
        found = _above(terrain, road, fraction, p, piece, mine)
        host = (twin, _nearest(twin.points, p)[1]) if twin else None
        if host:  # 自己修的路仍按方案算，开工前后结论才一致
            found = host[0].elevation(host[1]) - elev, 0.0
        if found is None or twin and twin.base == piece.base:
            return None
        prefab = str(road.get("prefab"))
        name = twin.source if what == "cable" and twin else _road_name(road)
        return _Other(name, prefab, _net_kind(plan, {"rail": "track", "cable": "power"}.get(what, what), prefab),
                      _is_expressway(prefab) or norm_class(prefab) == "arterial",
                      _is_ramp(prefab) or what == "road" and k in ramps[1],
                      piece.phase, found[0], found[1], elev + found[0], _road_height(road, fraction), host)

    cached = {key: points for key, points, *_ in lines.items()}

    def line_of(key: tuple[str, int]) -> list[Point]:
        return cached.get(key) or (pieces[key[1]].points if key[0] == "piece" else _road_points(current[key[0]][key[1]]))

    def joined(piece: Piece, key: tuple[str, int], p: Point) -> bool:
        """两条路是否在 p 附近同层相接。"""
        a, b = piece.points, line_of(key)
        meets = [(*_nearest(b, end), side, end) for side, end in ((0.0, a[0]), (1.0, a[-1]))]
        meets += [(gap, side, at, end) for side, end in ((0.0, b[0]), (1.0, b[-1])) for gap, at in [_nearest(a, end)]]
        # 接现有轨道时高差算上地形误差，与道路接现有道路同一口径。
        slack = piece.net == "track" and key[0] == "rail"
        return any(gap < SNAP_M and dist(end, p) < SHARED_NODE_M and (other := look(piece, key, theirs, end, at))
                   and abs(other.above) < LEVEL_GAP_M + (other.blur if slack else 0.0) for gap, theirs, at, end in meets)

    def linked(piece: Piece, kind: str, key: tuple[str, int], other: _Other, p: Point) -> bool:
        """新轨道与现有同类轨道在 p 附近接轨：游戏不比较共用节点的两个半段，不按叠置或贴近算。"""
        return key[0] == "rail" and other.kind == kind and joined(piece, key, p)

    def level_crossing(piece: Piece, kind: str, fast: bool, other: _Other, p: Point) -> None:
        """轨道与道路同层相交。"""
        if (kind == "road") != (other.kind == "road") and "tram" not in (kind, other.kind):
            why = ("地铁轨道不能与道路共面" if "subway" in (kind, other.kind) else
                   "快速路和主干路不设平交道口" if (fast if kind == "road" else other.fast) else "")
            where = pair(piece, other)
            if why or where not in rail:
                rail[where] = why, p

    def maybe_level(piece: Piece, kind: str, elev: float, other: _Other, p: Point) -> None:
        """贴地的新路与现有道路、铁路的高差读得出一层，但没超出地形采样误差：可能其实是平交。"""
        if abs(elev) >= ELEVATION_LIMIT_M or not other.blur or abs(other.above) >= LEVEL_GAP_M + other.blur:
            return
        if (kind == "road") != (other.kind == "road"):
            code = "" if "tram" in (kind, other.kind) else "RAIL_CROSSES_ROAD"
        else:
            # 端点落在对方身上的按接入处理，见 _check_network。
            ends = min(dist(p, piece.path[0]), dist(p, piece.path[2])) < SNAP_M
            fast = piece.road_class == "expressway" or _is_expressway(piece.prefab) or _is_expressway(other.prefab)
            code = "EXPRESSWAY_AT_GRADE" if kind == "road" and fast and not ends else ""
        if code:
            maybe[(code, *pair(piece, other))] = abs(other.above), other.blur, p

    maybe: dict[tuple[str, str, str, int], tuple[float, float, Point]] = {}
    low: dict[tuple[str, str, int], tuple[float, float, str, Point, float]] = {}
    crossed: dict[tuple[str, str, int], tuple[int, float, tuple[str, int], float, _Other]] = {}  # low 里交叉的两条路和交点
    rail: dict[tuple[str, str, int], tuple[str, Point]] = {}
    skewed: dict[tuple[str, str, int], tuple[float, Point]] = {}
    planned = {piece.source for piece in pieces}

    def pair(piece: Piece, other: _Other) -> tuple[str, str, int]:
        """两条路从哪边查到都记在同一个键下；现有道路放后面。"""
        a, b = piece.source, other.name
        return (min(a, b), max(a, b), other.phase) if b in planned else (a, b, other.phase)

    beside: dict[tuple[str, str, int], float] = {}
    inside: dict[tuple[str, str, int], Point] = {}

    def stacked(piece: Piece, kind: str, at: float, other: _Other, p: Point, where: tuple[Any, ...] | None = None) -> None:
        """方案里不同层：高差够不够净空。按 elev 相减和按完工后的路面高程各算一次，取小的。"""
        me, it = (kind, piece.elevation(at), piece.prefab), (other.kind, other.elev, other.prefab)
        above, blur = other.above, other.blur
        if terrain is not None:
            mine, theirs = _deck(terrain, piece, at, p), _deck(terrain, *other.host, p) if other.host else other.height
            if mine is not None and theirs is not None and abs(theirs - mine) < abs(above) - 1e-6:
                above, blur = theirs - mine, _relief(terrain, p)
        need, gap = _clearance(me, it) if above > 0 else _clearance(it, me), abs(above)
        if gap >= need:
            return
        # 差的比现有高差少，游戏会自己把新路抬高或压低到够，见 NET_HEIGHTS_M 的说明；但差不到半层的，成片接口会并成路口。
        level = "warn" if need - gap < gap + blur and gap + blur >= LEVEL_GAP_M else "error"
        key = pair(piece, other)
        if where:  # 真正交叉的才谈得上凑坡度，只贴着并行的不算
            crossed.setdefault(key, (*where, other))
        if key not in low or (level, -gap) < (low[key][2], -low[key][0]):
            low[key] = gap, need, level, p, abs(other.above)

    def past(j: int) -> bool:
        return phase is not None and pieces[j].phase < phase

    # 与地缆有关的，每对只留最差的一处：(能否报错误, 差多少, 高差, 至少要多少, 位置, 平面离开多远就不碰, 错误的原因, 地缆浅了以后的高差)。
    wired: dict[tuple[str, str, int], tuple[bool, float, float, float, Point, float, str, float | None]] = {}
    unread: dict[int, dict[str, Point]] = defaultdict(dict)  # 分期 → 碰到不知道埋深的地缆的路和轨道

    def fixed(rows: list[tuple[int, float]], lack: float) -> bool:
        """离段端头太近，按坡度凑不出 lack 米。每段两头的标高动工时就写死了，紧挨端头的一点都让不动。"""
        last = max(pieces[j].phase for j, _ in rows)  # 分属两期时后建的来让，与 stuck 同
        moving = [(j, f) for j, f in rows if not past(j) and pieces[j].phase == last]
        def room(j: int, f: float) -> float:
            try:
                return _prefab_number(plan, pieces[j].prefab, "network", "maxSlope") * min(f, 1 - f) * _length(pieces[j].path)
            except DataMissing:
                return math.inf  # 缺坡度上限由 validate 统一报
        return bool(moving) and all(lack > room(j, f) + 0.05 for j, f in moving)

    def by_cable(i: int, kind: str, at: float, key: tuple[str, int], theirs: float, p: Point, apart: float) -> None:
        """路、轨道与地缆在平面上重叠。地缆在隧道状态时只碰地下的，地面路和高架不算。

        只按完工后的高程比：坡地上 elev 一样，实际可以差几十米。线头标高说不准的地缆，按方案埋深和按线头贴地各算一次，
        两种都不够才报错误。
        """
        piece = pieces[i]
        other = look(piece, key, theirs, p, at)
        if other is None:
            if key[0] == "cable" and key[1] not in twins["cable"] and piece.elevation(at) < -1:
                unread[piece.phase].setdefault(piece.source, p)
            return
        if apart >= half(piece.prefab) + half(other.prefab):
            return
        mine = kind.startswith("cable")
        wire = piece if mine else other.host[0] if other.host else None
        deep = wire is None or min(wire.e1, wire.e2) <= -ELEVATION_LIMIT_M
        elev, ground, deck = piece.elevation(at), None if terrain is None else _surface(terrain, p, 0.0), _deck(terrain, piece, at, p)
        if mine:
            elev = min(other.elev, other.height - ground) + other.blur if None not in (other.height, ground) else other.elev
        elif deck is not None:
            elev = min(elev, deck - ground)
        if deep and elev >= -1:
            return
        far = other.height if other.height is not None else _deck(terrain, *other.host, p) if other.host else None
        above = other.above if deck is None or far is None else far - deck
        loose, lifted = (raised or {}).get(wire.op_id) if wire and (mine or other.height is None) else None, None
        if loose and None not in (deck, far):
            lift = _deck(terrain, loose, at if mine else other.host[1], p) - (deck if mine else far)
            if lift > DECK_BLUR_M:
                lifted = above + (-lift if mine else lift)
        me, it = (kind, piece.elevation(at), piece.prefab), (other.kind, other.elev, other.prefab)
        rows = [(need - abs(gap), abs(gap), need) for gap in (above, lifted) if gap is not None
                for need in [_clearance(me, it) if gap > 0 else _clearance(it, me)]]
        lack, gap, need = min(rows)
        worst = math.inf if lifted is not None and above * lifted < 0 else max(rows)[0]
        if worst <= -CABLE_SPARE_M:
            return
        why = ""
        if deep and "cable" in (kind, other.kind) and lack > 0:  # 低压地缆没有实机样本，只提醒
            if lack > gap + max(other.blur, DECK_BLUR_M):
                why = "差得太多，预演会报 OverlapExisting"
            elif fixed([(i, at), *([(key[1], theirs)] if key[0] == "piece" else [])], lack):
                why = "这里紧挨着路段的端头，端头标高是写死的，游戏让不动，预演会报 OverlapExisting"
        row = (bool(why), worst, rows[0][1], rows[0][2], p, half(piece.prefab) + half(other.prefab), why,
               None if lifted is None else 0.0 if above * lifted < 0 else abs(lifted))
        where = pair(piece, other)
        if where not in wired or row[:2] > wired[where][:2]:
            wired[where] = row

    bridged: dict[int, list[tuple[float, Point, Point]]] = defaultdict(list)
    for ((what, i), at), (host, theirs) in contacts:
        if what == "piece" and at in (0.0, 1.0):
            end = pieces[i].path[2 if at else 0]
            meet = _along(line_of(host), theirs)
            if dist(end, meet) > 0.01:
                bridged[i].append((at, end, meet))

    for i in mine:
        piece, points = pieces[i], pieces[i].points
        kind, width = _net_kind(plan, piece.net, piece.prefab), half(piece.prefab)
        fast = piece.road_class in ("expressway", "arterial") or _is_expressway(piece.prefab)
        ramp = piece.base in ramps[0] or _is_ramp(piece.prefab)
        for key, at, theirs in lines.crossings(points):
            if key[0] == "piece" and key[1] < i:
                continue  # 两条路互查一次就够
            p, elev = _along(points, at), piece.elevation(at)
            other = look(piece, key, theirs, p, at)
            if other is None or linked(piece, kind, key, other, p):
                continue
            if abs(other.above) >= LEVEL_GAP_M:
                stacked(piece, kind, at, other, p, (i, at, key, theirs))
                if key[0] != "piece":
                    maybe_level(piece, kind, elev, other, p)
            elif other.host and abs(rise := _rise(terrain, piece, at, *other.host, p)) >= LEVEL_GAP_M:
                # 端头接在对方中段的照样能接上，只有中段十字相交的接不上。
                if min(dist(p, end) for road in (piece, other.host[0]) for end in (road.path[0], road.path[2])) >= SNAP_M:
                    skewed.setdefault(pair(piece, other), (abs(rise), p))
            else:
                level_crossing(piece, kind, fast, other, p)
        # 两条路的端点隔着轨道，桥会把它们吸到一起，接上的那一截就横在轨道上。
        for at, end, meet in bridged[i]:
            for key, _, theirs in lines.crossings([end, meet]):
                other = look(piece, key, theirs, end, at)
                if other and other.kind != "road" and abs(other.above) < LEVEL_GAP_M:
                    level_crossing(piece, kind, fast, other, end)

        run: dict[tuple[str, str, int], float] = defaultdict(float)
        size = _length(piece.path)
        n = max(1, math.ceil(size / 16.0))
        for p, at in ((_along(points, i / n), i / n) for i in range(n + 1)):
            elev = piece.elevation(at)
            for key, gap, theirs in lines.within(p, width + widest + PARALLEL_CLEAR_M):
                if key == ("piece", i) or not 1e-9 < theirs < 1 - 1e-9:
                    continue  # 最近处是对方端头：首尾相接，不是并行
                other = look(piece, key, theirs, p, at)
                if other is None or gap >= width + half(other.prefab) + PARALLEL_CLEAR_M or linked(piece, kind, key, other, p):
                    continue
                if abs(other.above) >= LEVEL_GAP_M:
                    if gap < width + half(other.prefab) and not joined(piece, key, p):
                        stacked(piece, kind, at, other, p)
                elif not (ramp or other.ramp or "tram" in (kind, other.kind)):
                    u, v = _heading(points, at), _heading(line_of(key), theirs)
                    if abs(u[0] * v[0] + u[1] * v[1]) >= PARALLEL_COS:
                        run[pair(piece, other)] += size / n
        for key, length in run.items():
            beside[key] = max(beside.get(key, 0.0), length)

        if piece.net == "road":
            for side, end in ((0.0, piece.path[0]), (1.0, piece.path[2])):
                close = [(gap, other) for key, gap, theirs in lines.within(end, widest) if key != ("piece", i)
                         and (other := look(piece, key, theirs, end, side)) and other.kind == "road"
                         and abs(other.above) < LEVEL_GAP_M]
                if not close or min(gap for gap, _ in close) < SNAP_M:
                    continue  # 已经接上
                for gap, other in close:
                    if gap < half(other.prefab):
                        inside[piece.source, other.name, other.phase] = end

    for i in [*mine, *laying]:
        piece, points = pieces[i], pieces[i].points
        kind, width, index = _net_kind(plan, piece.net, piece.prefab), half(piece.prefab), wires if piece.net != "power" else lines
        rows = [(key, _along(points, at), at, theirs, 0.0) for key, at, theirs in index.crossings(points)]
        n = max(1, math.ceil(_length(piece.path) / 4.0))
        rows += [(key, p, k / n, theirs, gap) for k in range(n + 1) for p in [_along(points, k / n)]
                 for key, gap, theirs in index.within(p, width + (widest if index is lines else CELL_M))]
        for key, p, at, theirs, gap in rows:
            if index is wires or key[0] != "piece":  # 方案里没建的路、轨道从它们那边查，不用再查一次
                by_cable(i, kind, at, key, theirs, p, gap)

    def spot(p: Point) -> list[float]:
        return [r1(p[0]), r1(p[1])]

    def ids(a: str, b: str) -> tuple[list[str], dict[str, Any]]:
        return ([a, b], {}) if b in planned else ([a], {"existing": [b]})

    def same_level(j: int, side: float, key: tuple[str, int], fraction: float) -> bool:
        other = look(pieces[j], key, fraction, pieces[j].path[2 if side else 0], side)
        return key[0] == "piece" and pieces[key[1]].base == pieces[j].base or bool(other) and abs(other.above) < LEVEL_GAP_M

    def stuck(key: tuple[str, str, int]) -> tuple[bool, str, int]:
        """净空差的这一点，两条路凑不凑得出来：(都凑不出, 说明, 归哪一期)。已建成的那条不会再动。"""
        gap, need = low[key][:2]
        i, at, (what, k), theirs, other = crossed[key]
        rows = [(i, at, other.above < 0, half(other.prefab))]
        rows += [(k, theirs, other.above > 0, half(pieces[i].prefab))] if what == "piece" else []
        # 先建的那条动工时另一条还不在，游戏不会替它让，建完就定死：分属两期时只看后建的凑不凑得出。
        last = max(pieces[row[0]].phase for row in rows)
        moving = [row for row in rows if not past(row[0]) and pieces[row[0]].phase == last]
        found = {j: plan_clearance.short_of_run(plan, pieces, lines, sites, terrain, same_level,
                                                lambda m, n: past(m) or pieces[m].phase < pieces[n].phase,
                                                j, f, (need - gap) * (1 if up else -1), wide) for j, f, up, wide in moving}
        why = {pieces[j].source: text for j, text in found.items() if text}
        note = "；".join(f"{name} {text}" for name, text in why.items())
        if why and (early := [pieces[row[0]].source for row in rows if not past(row[0]) and pieces[row[0]].phase < last]):
            note += f"。{early[0]} 先建，动工前改它的 elev 最省事"
        return bool(moving) and len(why) == len(found), note, max((pieces[j].phase for j in found), default=key[2])

    for (a, b, no), (gap, need, level, p, told) in low.items():
        who, extra = ids(a, b)
        hard, note = level != "warn", ""
        if not hard and (a, b, no) in crossed:
            hard, note, no = stuck((a, b, no))
            if hard:
                level = "stuck"
                extra["why"] = note
        (_judge(report, phase, no) if level == "stuck" else report.error if hard else report.warn)(
            "CLEARANCE_TOO_LOW", f"{a} 与 {b} 上下层只差 {gap:.1f} m，净空至少要 {need:.1f} m（按原版预制件的桥身和车辆高度）；"
            + (f"按 elev 算差 {told:.1f} m，但抬起的路中段走直线，两端都在地下的按较浅一头的埋深走，请在相交处附近加节点写明 elev；" if told - gap > 1 else "")
            + (f"凑不够：{note}。挪站、改线，或把交点移远" if level == "stuck" else
               "游戏会自动抬高或压低新路来凑够，坡度不够时预演会失败；想省事就把 elev 调到够"
               + (f"。{note}，只能靠另一条路让" if note else "") if level == "warn" else
               "差得太多，游戏会把两条路并成路口或拒绝。请调整 elev，整层相差 10 m 最稳妥"),
            who, no, gap_m=r1(gap), need_m=r1(need), at=spot(p), **extra)
    for (a, b, no), (hard, _, gap, need, p, reach, why, lifted) in wired.items():
        who, extra = ids(a, b)
        if lifted is not None:
            extra["raised_gap_m"] = r1(lifted)
        text = why if hard else (f"够了，但余量不到 {CABLE_SPARE_M:g} m（初值，待市长确认），以预演为准" if gap < need + CABLE_SPARE_M else "按方案的埋深够了") if gap >= need \
            else "按方案的埋深不够" if lifted is not None else "差得不多，后修的一方在段中间也许会自动让够（读自游戏程序，未实机验证），以预演为准"
        (_judge(report, phase, no) if hard else report.warn)(
            "CLEARANCE_TOO_LOW", f"{a} 与 {b} 在地下上下只差 {gap:.1f} m（按轨面、路面和地缆线位算，埋深按方案推，快照读不到地缆高程），至少要 {need:.1f} m；{text}"
            + ("" if lifted is None else f"。这条地缆的线头接在电厂、变电站或架空线上，标高可能跟着变浅，浅到贴地时这里"
               + (f"上下差 {lifted:.1f} m" if lifted else "会从对方高度穿过") + "，先读现场高程")
            + f"。在相交处附近加节点写明 elev，错开到 {need + CABLE_SPARE_M:.1f} m 以上，或中线平面离开 {math.ceil(reach)} m 以上",
            who, no, gap_m=r1(gap), need_m=r1(need), at=spot(p), **extra)
    for no, spots in sorted(unread.items()):
        report.warn("CABLE_DEPTH_UNKNOWN", f"第 {no} 期有 {len(spots)} 条地下的路或轨道碰到方案里没有的现有地缆，读不到它埋多深，净空没有核："
                    + "、".join(f"{name}({p[0]:.0f}, {p[1]:.0f})" for name, p in list(spots.items())[:6]) + "。以预演为准", list(spots), no, count=len(spots))
    for (a, b, no), (gap, p) in skewed.items():
        who, extra = ids(a, b)
        report.warn("NOT_LEVEL_HERE", f"{a} 与 {b} 在相交处写的 elev 差不到半层，路面却差约 {gap:.0f} m（抬起的路中段走直线，两端都在地下的按较浅一头的埋深走），不会在这里相接；"
                    "要相接就在相交处给两条路加同一个节点", who, no, gap_m=r1(gap), at=spot(p), **extra)
    for (a, b, no), (why, p) in rail.items():
        who, extra = ids(a, b)
        if why:
            report.error("RAIL_CROSSES_ROAD", f"{a} 与 {b} 同层相交，{why}；请改为上跨或下穿", who, no, at=spot(p), **extra)
        else:
            report.warn("RAIL_CROSSES_ROAD", f"{a} 与 {b} 同层相交，游戏会建成平交道口，过车时道路中断；车流大就改为立体交叉",
                        who, no, at=spot(p), **extra)
    for (code, a, b, no), (gap, blur, p) in maybe.items():
        who, extra = ids(a, b)
        report.warn(code, f"{a} 贴着地面与现有的 {b} 相交，读出的高差 {gap:.0f} m 没有超出地形采样误差（约 {blur:.0f} m），可能其实在同一层，会建成平交；"
                    "施工前用预演确认该处不是路口，拿不准就给节点设 elev 上跨或下穿", who, no, gap_m=r1(gap), blur_m=r1(blur),
                    at=spot(p), **extra)
    for (a, b, no), length in beside.items():
        if length < PARALLEL_MIN_M:
            continue
        who, extra = ids(a, b)
        report.warn("PARALLEL_TOO_CLOSE", f"{a} 有约 {length:.0f} m 贴着 {b} 并行，净距不到 {PARALLEL_CLEAR_M:.0f} m；"
                    "落在对方路面内的路段会被游戏丢弃且不报错。请拉开距离，或只留一条", who, no, length_m=r1(length), **extra)
    for (a, b, no), p in inside.items():
        who, extra = ids(a, b)
        report.warn("END_INSIDE_ROAD", f"{a} 的端点落在 {b} 的路面里，却离中线超过 {SNAP_M:.0f} m，桥不会把它接上；要接就把端点移到中线上",
                    who, no, at=spot(p), **extra)


def _check_same_ends(pieces: list[Piece], report: _Report) -> None:
    """两条路连同一对节点：游戏的 GenerateEdges 会放弃后一条（ConnectionExists），或拿它顶掉前一条（FindOriginalEdge），都不报错。"""
    starts: dict[tuple[str, str], _Nearby] = defaultdict(_Nearby)
    found: dict[tuple[str, str, int], Point] = {}
    for i, piece in enumerate(pieces):
        ends = (piece.path[0], piece.e1), (piece.path[2], piece.e2)
        near = starts[piece.net, "" if piece.net == "road" else piece.prefab.casefold()]
        reach = min(SNAP_M, dist(ends[0][0], ends[1][0]) / 2)
        a, b = ({(k, side) for (k, side, height), gap, _ in near.close(p) if gap < reach and abs(height - elev) < LEVEL_GAP_M} for p, elev in ends)
        for k, side in a:
            if (k, 1 - side) in b and pieces[k].base != piece.base:
                first, second = sorted((pieces[k], piece), key=lambda p: p.phase)
                found.setdefault((second.source, first.source, second.phase), piece.path[0])
        for side, (p, elev) in enumerate(ends):
            near.add((i, side, elev), [p, p])  # 长度为零的折线，只用来按位置查端点
    for (source, other, phase), p in found.items():
        report.error("SAME_ENDS", f"{source} 有一段与 {other} 连的是同一对节点：游戏在两个节点之间只留一条路，后修的不建，或者顶掉先修的，都不报错。"
                     "删掉多余的一条，或在其中一条中间加一个节点", [source, other], phase, at=[r1(v) for v in p])


def _check_zero_edges(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], built: dict[int, set[int]],
                      contacts: list[Contact], report: _Report) -> None:
    """平行坐标轴的直路，一侧路缘压在 x=0 或 z=0 上，建它或往它上面接路时游戏可能报 InvalidShape，与线形好坏无关。

    单城归纳出的规律，触发机理没有查明；只有小路 z=8 的样本，别的宽度和 x 方向按半宽推算。
    """
    def on_zero(points: list[Point], prefab: str) -> bool:
        try:
            half = _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return False
        return any(max(p[k] for p in points) - min(p[k] for p in points) < 0.1 and abs(abs(points[0][k]) - half) < ZERO_EDGE_M
                   for k in (0, 1))

    old = {k for k, road in enumerate(existing) if on_zero(_road_points(road), str(road.get("prefab")))}
    joined: dict[int, int] = {}  # 路段 → 它在同一层碰到的压零线的现有路
    for (((a, i), _), ((b, k), _)) in contacts:
        if a == "piece" and b == "road" and k in old:
            joined.setdefault(i, k)
    found: dict[int, dict[str, str]] = defaultdict(dict)
    for i, piece in enumerate(pieces):
        if piece.net != "road" or i in built:
            continue
        if on_zero(piece.points, piece.prefab):
            found[piece.phase][piece.source] = piece.source
        elif i in joined:
            found[piece.phase].setdefault(piece.source, f"{piece.source}（碰到现有的 {_road_name(existing[joined[i]])}）")
    for phase, rows in sorted(found.items()):
        report.warn("ROAD_EDGE_ON_ZERO", f"第 {phase} 期有 {len(rows)} 条直路的路缘正好压在坐标零线（x=0 或 z=0）上，或要接到这样的现有路："
                    + "、".join(list(rows.values())[:6]) + "。这种位置游戏可能报 InvalidShape 建不成（单城归纳）；"
                    "把中线挪开一格（8 m），接现有路的换个位置接", list(rows), phase, count=len(rows))


def _check_covered(pieces: list[Piece], report: _Report) -> None:
    """整段都贴着先修的路。执行器回读时按平面位置认路，会以为那里已经有路而停在 DEVIATED。"""
    place, roads = _places(pieces), _Nearby()
    for i, piece in enumerate(pieces):
        if piece.net == "road":
            roads.add(i, piece.points)
    found: dict[tuple[str, int], tuple[set[str], Point]] = {}
    for i, piece in enumerate(pieces):
        if piece.net != "road":
            continue
        reach, hosts = min(SNAP_M, dist(piece.path[0], piece.path[2]) / 4), set()
        for p, f in _samples(piece.points, min(16.0, _length(piece.path) / 4)):
            near = {pieces[j].source for j, gap, _ in roads.close(p) if gap <= reach and place[pieces[j].op_id] < place[piece.op_id]}
            if not near:
                break
            hosts |= near if 0.25 <= f <= 0.75 else set()  # 两头碰到的可能只是相接的路
        else:
            found.setdefault((piece.source, piece.phase), (set(), piece.path[0]))[0].update(hosts)
    for (source, phase), (hosts, p) in found.items():
        others = sorted(hosts - {source}) or [source]
        report.error("COVERED_BY_ROAD", f"{source} 有一段全程离先修的 {'、'.join(others)} 不到 {SNAP_M:.0f} m，路面叠在一起，施工时会被当成已有的路而停工；"
                     "请拉开距离，或删掉这一段", [source, *(o for o in others if o != source)], phase, at=[r1(v) for v in p])


class _JointContext(tuple):
    """只在同一份快照和方案的各期之间复用空间索引，保留 joint_base 的四项。"""

    @functools.cached_property
    def planned(self) -> _Nearby:
        return _road_index(self[0])

    @functools.cached_property
    def by_phase(self) -> dict[int, list[int]]:
        by_phase = defaultdict(list)
        for i, piece in enumerate(self[0]):
            if piece.net == "road":
                by_phase[piece.phase].append(i)
        return by_phase

    @functools.cached_property
    def present_lines(self) -> dict[int, list[Point]]:
        return {k: _road_points(road) for k, road in enumerate(self[1]) if k not in self[3]}

    @functools.cached_property
    def present(self) -> _Nearby:
        present = _Nearby()
        for k, points in self.present_lines.items():
            present.add(k, points)
        return present

    @functools.cached_property
    def claimed_since(self) -> Callable[[int], float]:
        """被吸附带偏的既有段，也从第一次符合原认路条件的那期开始算自有路。"""
        pieces, existing, _, _ = self
        present_lines, planned = self.present_lines, self.planned

        @functools.cache
        def first(k: int) -> float:
            points, name = present_lines[k], str(existing[k].get("prefab")).casefold()
            u = _heading(points, 0.5)
            at_mid = [(pieces[i].phase, _heading(pieces[i].points, at))
                      for i, _, at in planned.close(_along(points, 0.5)) if name in pieces[i].prefabs]
            parallel = min((no for no, v in at_mid if abs(u[0] * v[0] + u[1] * v[1]) >= PARALLEL_COS), default=math.inf)
            if not at_mid or polyline_length(points) >= 3 * SNAP_M:
                return parallel
            # 短段方向可能带偏。两端和中点都已靠近同型路时，沿用原先忽略方向的判定。
            ends = [min((pieces[i].phase for i, _, _ in planned.close(p) if name in pieces[i].prefabs), default=math.inf)
                    for p in (points[0], points[-1])]
            return min(parallel, max(min(no for no, _ in at_mid), *ends))

        return first


def joint_context(pieces: list[Piece], existing: list[dict[str, Any]], terrain: dict[str, Any] | None,
                  twins: dict[int, Piece]) -> tuple[Any, ...]:
    """用已展开的同一份方案和快照准备多期接合核对。"""
    return _JointContext((pieces, existing, terrain, twins))


def joint_base(plan: dict[str, Any], snapshot: dict[str, Any], pieces: list[Piece] | None = None) -> tuple[Any, ...]:
    """road_joints 各期共用的底图。已展开同一方案的道路时可复用，现状道路和地形仍从本次快照读取。"""
    if pieces is None:
        pieces = _expand(plan)
    existing, terrain = _existing_roads(snapshot) or [], _usable_terrain(snapshot)
    return joint_context(pieces, existing, terrain, _twins(pieces, _built(pieces, "road", existing, terrain), "road"))


def road_joints(plan: dict[str, Any], snapshot: dict[str, Any], phase: int,
                base: tuple[Any, ...] | None = None) -> dict[str, list[dict[str, Any]]]:
    """完工后要到现场核对的地方，只列有本期道路参与的，高差离半层不到 1 m、说不准是同层还是分层的不列。

    meet 是方案认定两条路相接、必须共用路口的地方；apart 是一条从另一条上方或下方越过、不能共用路口的地方。other 是对方的
    路段编号，现有道路为 None。base 来自同一份方案和快照的 joint_base 或 joint_context。
    """
    base = base or joint_base(plan, snapshot)
    context = base if isinstance(base, _JointContext) else _JointContext(base)
    pieces, existing, terrain, _ = context
    phase_roads = context.by_phase.get(phase, ())
    if not phase_roads:
        return {"meet": [], "apart": []}
    planned, present = context.planned, context.present
    claimed_since = context.claimed_since
    candidates = set(phase_roads)
    # 先修道路也可能与本期相交或以端点接入本期道路。保留原扫描次序，才能保留去重时的首个坐标。
    for i in phase_roads:
        candidates.update(j for j in planned.neighbors(pieces[i].points) if pieces[j].phase < phase)
    out: dict[str, dict[Any, dict[str, Any]]] = {"meet": {}, "apart": {}}
    near, far = LEVEL_GAP_M - 1.0, LEVEL_GAP_M + 1.0

    def note(kind: str, i: int, j: int | None, prefab: Any, p: Point) -> None:
        if j is not None and pieces[i].phase < phase:
            i, j = j, i
        if pieces[i].phase == phase:
            other = None if j is None else pieces[j].op_id
            key = (kind, frozenset((pieces[i].op_id, other)), round(p[0] / SNAP_M), round(p[1] / SNAP_M))
            prefab = prefab if j is None else pieces[j].prefab
            out[kind].setdefault(key, {"op": pieces[i].op_id, "other": other, "prefab": str(prefab), "at": [_r(p[0]), _r(p[1])]})

    def active(j: int) -> bool:
        return pieces[j].phase <= phase

    def other_road(k: int) -> bool:
        return phase < claimed_since(k)

    for i in sorted(candidates):
        piece = pieces[i]
        current = piece.phase == phase

        def pair(j: int) -> bool:
            return j > i and (active(j) if current else pieces[j].phase == phase)

        for side, end, elev in ((0.0, piece.path[0], piece.e1), (1.0, piece.path[2], piece.e2)):
            matches = planned.close(end, active)
            for j, _, at in matches:
                if pair(j) and abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M and min(dist(end, e) for e in (pieces[j].path[0], pieces[j].path[2])) < SNAP_M:
                    note("meet", i, j, None, end)
            if current or any(pieces[j].phase == phase for j, _, _ in matches):
                for j, _ in _hosts(pieces, planned, i, end, elev, matches):
                    if current or pieces[j].phase == phase:
                        note("meet", i, j, None, end)
            if current:
                for k, _, at in sorted(present.close(end, other_road), key=lambda item: item[1])[:1]:
                    if _apart(terrain, existing[k], at, end, piece, side)[0] < near:
                        note("meet", i, None, existing[k].get("prefab"), end)
        for j, mine, theirs in planned.crossings(piece.points, pair):
            p = _along(piece.points, mine)
            if min(dist(p, e) for q in (piece, pieces[j]) for e in (q.path[0], q.path[2])) < SNAP_M and pieces[j].base == piece.base:
                continue
            told, real = abs(pieces[j].elevation(theirs) - piece.elevation(mine)), abs(_rise(terrain, piece, mine, pieces[j], theirs, p))
            if max(told, real) < near:
                note("meet", i, j, None, p)
            elif min(told, real) >= far:
                note("apart", i, j, None, p)
        if current:
            for k, mine, theirs in present.crossings(piece.points, other_road):
                p = _along(piece.points, mine)
                gap, limit = _apart(terrain, existing[k], theirs, p, piece, mine)
                if gap < near or gap >= max(limit, far):
                    note("meet" if gap < near else "apart", i, None, existing[k].get("prefab"), p)
    return {kind: list(items.values()) for kind, items in out.items()}


def _check_track_nodes(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], tracks: list[dict[str, Any]],
                       sites: dict[str, Site], terrain: dict[str, Any] | None, built: dict[int, set[int]], report: _Report) -> None:
    """轨道在节点处折得太急，游戏就不生成连接轨道，也不报错。每个端点至少要能通到一个方向，道岔的其余方向不要求。"""
    def half(prefab: str) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M / 2

    def legs(points: list[Point], fraction: float) -> list[list[Point]]:
        """从相接处向外走的折线；相接处在中段时有两条。"""
        total, here, walked = polyline_length(points), _along(points, fraction), 0.0
        back, ahead = [], [here]
        for p, q in zip([points[0], *points], points):
            walked += dist(p, q)
            (back if walked < fraction * total else ahead).append(q)
        sides = ([here, *reversed(back)], fraction * total), (ahead, total - fraction * total)
        return [leg for leg, size in sides if size >= min(SNAP_M, total / 2)]

    built = {**built, **_built(pieces, "track", tracks, terrain)}
    twins = {"road": _twins(pieces, built, "road"), "rail": _twins(pieces, built, "track")}
    lines, streets = _Nearby(), _Nearby()
    for i, piece in enumerate(pieces):
        if i not in built and piece.net in ("road", "track"):
            (lines if piece.net == "track" else streets).add(("piece", i), piece.points)
    for k, track in enumerate(tracks):
        lines.add(("rail", k), _road_points(track))
    for k, road in enumerate(existing):
        streets.add(("road", k), _road_points(road))

    def level(key: tuple[str, int], fraction: float, p: Point, piece: Piece, at: float) -> bool:
        what, k = key
        if what == "piece":
            return abs(pieces[k].elevation(fraction) - piece.elevation(at)) < LEVEL_GAP_M
        return operator.lt(*_apart(terrain, (tracks if what == "rail" else existing)[k], fraction, p, piece, at, twins[what].get(k)))

    sharp: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for i, piece in enumerate(pieces):
        if piece.net != "track" or i in built:
            continue
        kind = _net_kind(plan, piece.net, piece.prefab)
        limit, least, wide = math.radians(TRACK_MAX_CURVINESS[kind]), TRACK_NODE_OFFSET_M[kind], half(piece.prefab)
        inner = DOUBLE_TRACK_OFFSET_M if "double" in piece.prefab.lower() else 0.0
        for side, end in ((0.0, piece.path[0]), (1.0, piece.path[2])):
            others = [leg for key, _, at in lines.close(end) if key != ("piece", i) and level(key, at, end, piece, side)
                      and (key[0] == "rail" or pieces[key[1]].phase <= piece.phase)
                      and kind == _net_kind(plan, "track", pieces[key[1]].prefab if key[0] == "piece" else str(tracks[key[1]].get("prefab")))
                      for leg in legs(pieces[key[1]].points if key[0] == "piece" else _road_points(tracks[key[1]]), at)]
            # 车站自带的轨道不在方案里，接到车站的端点不能只看方案里的别的轨道。
            if not others or any(dist(end, site.at) < math.hypot(*site.size) / 2 + SNAP_M for site in sites.values()):
                continue
            crowd = any(level(key, at, end, piece, side) for key, _, at in streets.close(end))
            if crowd and kind == "tram":
                continue  # 街道路口的路面宽，端头退得远，直角也接得上
            fan = [piece.points if side == 0.0 else piece.points[::-1], *others]
            headings = [_heading(leg, 0.0) for leg in fan]

            def setback(n: int, most: bool) -> float:
                reach = least
                for m, (x, z) in enumerate(headings):
                    if m == n:
                        continue
                    # 两腿的夹角；180 度是直着穿过。
                    cos = max(-1.0, min(1.0, x * headings[n][0] + z * headings[n][1]))
                    sin = math.sqrt(1 - cos * cos)
                    spread = wide + (TRACK_NODE_SPREAD_M if most else 0.0)
                    edge = (spread + wide * cos) / sin if sin > 1e-6 else 0.0 if cos < 0 else math.inf
                    if cos < 0:  # 对方在节点背后只有一个封头，边线交点再远也超不出它
                        edge = min(edge, (max(spread - wide, max(spread, 2 * wide) * (1 + cos)) + wide * sin) / -cos)
                    reach = max(reach, edge)
                return min(reach, polyline_length(fan[n]) / (1 if most else 2))

            def bend(m: int, most: bool) -> float:
                """连接轨道的曲率；内侧线端头之间更近。"""
                spots = []
                for n in (0, m):
                    size = polyline_length(fan[n]) or 1.0
                    at, origin = setback(n, most) / size, fan[n][0]
                    p = _along(fan[n], at)
                    spots.append(((p[0] - origin[0], p[1] - origin[1]), _heading(fan[n], at)))
                (p, u), (q, v) = spots
                turn = math.acos(max(-1.0, min(1.0, -u[0] * v[0] - u[1] * v[1])))
                return 2 * math.sin(turn / 2) / max(1.0, dist(p, q) - 2 * inner * math.sin(turn / 2))

            if min(bend(m, False) for m in range(1, len(fan))) <= limit:
                continue
            angle = min(math.degrees(math.acos(max(-1.0, min(1.0, -headings[0][0] * x - headings[0][1] * z)))) for x, z in headings[1:])
            hopeless = not crowd and min(bend(m, True) for m in range(1, len(fan))) > limit
            sharp[piece.phase, "error" if hopeless else "warn"].append(
                {"op_id": piece.op_id, "source": piece.source, "at": [r1(end[0]), r1(end[1])], "angle_deg": r1(angle)})
    for (phase, severity), ops in sharp.items():
        worst = max(op["angle_deg"] for op in ops)
        (report.error if severity == "error" else report.warn)(
            "CURVE_TOO_TIGHT", f"轨道在节点处折了 {worst:.0f} 度，" + (
                "游戏不会生成连接轨道，也不报错，修好了车也过不去" if severity == "error" else
                "能不能接通取决于节点处路面退让多少，说不准；施工后要确认线路寻得到路")
            + "。轨道拐弯请写成带控制点的曲线，并与相邻一段切线对齐", [op.pop("source") for op in ops], phase, ops=ops)


def _heading(points: list[Point], fraction: float) -> Point:
    """折线某处的方向。"""
    left = fraction * polyline_length(points)
    for p, q in zip(points, points[1:]):
        size = dist(p, q)
        if size and left <= size + 1e-9:
            return (q[0] - p[0]) / size, (q[1] - p[1]) / size
        left -= size
    size = dist(points[-2], points[-1]) or 1.0
    return (points[-1][0] - points[-2][0]) / size, (points[-1][1] - points[-2][1]) / size


def _check_node_spacing(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], graph: Any,
                        report: _Report) -> None:
    """方案造成的过短路段：两个路口的范围重叠时，游戏会并成一个节点。"""
    roads, new, split, by_node = graph

    def half(prefab: Any) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M

    across: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for road in roads:
        edge = f"road:{_road_name(road)}"
        owner = pieces[new[edge]].base if edge in new else split[edge][0] if edge in split else edge
        for node in (road["startNode"], road["endNode"]):
            across[f"n{node}"].append((owner, half(road.get("prefab"))))
    found: dict[int, list[tuple[float, float, set[str], Point]]] = defaultdict(list)
    for road in roads:
        edge, ends = f"road:{_road_name(road)}", [f"n{road[end]}" for end in ("startNode", "endNode")]
        causes = {new[edge]} if edge in new else split[edge][1] if edge in split else set()
        if not causes:
            continue
        owner = pieces[new[edge]].base if edge in new else split[edge][0]
        need = max(NODE_SPACING_M, sum(max((w for name, w in across[end] if name != owner), default=0.0) for end in ends))
        length = road["length"]
        if length < need:
            found[max(pieces[i].phase for i in causes)].append((length, need, {pieces[i].source for i in causes}, _road_points(road)[0]))
    for phase, items in sorted(found.items()):
        length, need, _, _ = min(items, key=lambda item: item[0])
        report.warn("NODES_TOO_CLOSE", f"第 {phase} 期有 {len(items)} 处相邻节点太近，最短 {length:.0f} m，该处至少要 {need:.0f} m；"
                    f"不到 {SNAP_M:.0f} m 会被桥吸成一个，再远些也可能被游戏合并。请合并路口或拉开间距",
                    sorted(set().union(*(sources for _, _, sources, _ in items))), phase, count=len(items), min_m=r1(length),
                    at=[[r1(p[0]), r1(p[1])] for *_, p in items[:10]])


def _hub_stubs(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], graph: Any) -> list[dict[str, Any]]:
    """方案道路接到立交路端的地方，补上立交自己的那段路。立交建成后它才进快照，不补就查不出等级不符。"""
    roads, new, _, _ = graph
    joints = [(road[f"{side}Node"], (road[side]["x"], road[side]["z"]), pieces[new[edge]].phase)
              for road in roads if (edge := f"road:{_road_name(road)}") in new for side in ("start", "end")]
    out = []
    for f in plan.get("facilities", []):
        if f["place"] != "interchange" or f["id"] not in sites:
            continue
        center = sites[f["id"]].at
        street, places = HUB_STREET_ENDS.get(f["prefab"], ("", ()))
        for end, spot in zip(plan["prefabs"][f["prefab"]].get("netEnds") or [], _hub_ends(plan, f, sites[f["id"]])):
            prefab = street if any(dist((end["x"], end["z"]), place) < SNAP_M for place in places) else "Highway Oneway - 2 lanes"
            for node in dict.fromkeys(node for node, p, phase in joints if phase >= f["phase"] and dist(p, spot) < SNAP_M):
                out.append({"road": {"index": f"{f['id']}~{len(out)}", "version": "hub"}, "prefab": prefab, "partOfBuilding": True,
                            "startNode": node, "endNode": f"hub{len(out)}", "length": max(dist(spot, center), 1.0),
                            "start": {"x": spot[0], "z": spot[1]}, "end": {"x": center[0], "z": center[1]}})
    return out


def _check_hierarchy(pieces: list[Piece], existing: list[dict[str, Any]], built: dict[int, set[int]], graph: Any,
                     stubs: list[dict[str, Any]], snapshot: dict[str, Any], report: _Report) -> None:
    """用施工后体检的同一套规则预查现状加方案的路网，只报由方案路段引起的问题。

    输入字段与体检一致，不额外提供分区范围：快照没有分区多边形，这里提供了会与检查点的结论不同。
    """
    if not any(p.net == "road" and i not in built for i, p in enumerate(pieces)):
        return
    roads, new, split, by_node = graph

    def issues(graph: list[dict[str, Any]]) -> list[dict[str, Any]]:
        data = {key: snapshot[key] for key in ("schema_version", "state", "coverage", "coverage_scope", "coverage_complete")
                if key in snapshot}
        data["road_graph"] = {"roads": graph, "junctions": snapshot["road_graph"].get("junctions") or []}
        # 只用它的问题清单，空间句法的抽样减到最少。
        found = audit_road_hierarchy.audit(data, max_issues=len(graph) * 20 + 1000, syntax_samples=1)["issues"]
        return [issue for issue in found if issue["severity"] in ("critical", "high")]

    def mark(issue: dict[str, Any]) -> tuple[str, str, str]:
        edge = str(issue["entities"].get("edge_id"))
        return issue["code"], split[edge][0] if edge in split else edge, str(issue["entities"].get("node"))

    before: set[tuple[str, str, str]] | None = None
    grouped: dict[tuple[str, str, int], list[tuple[set[int], dict[str, Any]]]] = defaultdict(list)
    for issue in issues(roads + stubs):
        seen = issue["entities"]
        edges = [str(e) for e in (seen.get("edge_id"), *(seen.get("path_edges") or []), *(seen.get("openings") or []))]
        causes = {new[e] for e in edges if e in new}
        if not causes:
            causes = set().union(*(split[e][1] for e in edges if e in split),
                                 *(by_node.get(str(seen.get(field)), ()) for field in ("node", "from", "to")))
            if causes and before is None:
                before = {mark(old) for old in issues(existing)}
            if causes and mark(issue) in before:
                continue  # 现状就有，不是方案引起的
        if causes:
            grouped[issue["severity"], issue["code"], max(pieces[i].phase for i in causes)].append((causes, issue))
    for (severity, code, phase), found in sorted(grouped.items()):
        ops = sorted({pieces[i].op_id for causes, _ in found for i in causes})
        (report.error if severity == "critical" else report.warn)(
            code, f"建成后路网体检会报 {severity}，共 {len(found)} 处，例如：{found[0][1]['detail']}。{found[0][1]['fix']}",
            [pieces[i].source for causes, _ in found for i in sorted(causes)], phase, count=len(found), ops=ops[:20])


def _curve_limit(plan: dict[str, Any], piece: Piece) -> tuple[str, float, float]:
    """(不满足时的级别, 最急处半径, 要求的半径)。"""
    if piece.net == "track":
        limit = 1 / math.radians(TRACK_MAX_CURVINESS[_net_kind(plan, piece.net, piece.prefab)])
        if "double" in piece.prefab.lower():
            limit += DOUBLE_TRACK_OFFSET_M
        return "error", _tightest_radius(piece.path, 4 * math.ceil(_length(piece.path) / TRACK_EDGE_M)), limit
    radius = _tightest_radius(piece.path, 64)
    try:
        half = _prefab_number(plan, piece.prefab, "network", "width") / 2
    except DataMissing:
        half = 0.0  # 缺宽度由 validate 统一报
    if radius < half:
        return "error", radius, half
    fast = "expressway" if _is_expressway(piece.prefab) else piece.road_class
    return "warn", radius, 0.0 if _is_ramp(piece.prefab) else SLOW_CURVE_M.get(fast, 0.0)


def _steepest(terrain: dict[str, Any], piece: Piece, ends: list[float]) -> float:
    """途中最陡一段的坡度。高架和隧道两端之间是直坡，高架遇到更高的地面时贴着地面走。"""
    size = _length(piece.path)
    n = int(size // max(STEEP_WINDOW_M, float(terrain["cellSize"])))
    if n < 2:
        return 0.0
    heights = []
    for i in range(n + 1):
        p, straight = _bezier(piece.path, _param(piece.path, i / n)), ends[0] + (ends[1] - ends[0]) * i / n
        surface = _surface(terrain, p, piece.elevation(i / n))
        if surface is None:
            return 0.0
        if max(piece.e1, piece.e2) <= -ELEVATION_LIMIT_M:
            surface = straight
        elif min(piece.e1, piece.e2) >= ELEVATION_LIMIT_M:
            surface = max(straight, surface - piece.elevation(i / n))
        heights.append(surface)
    return max(abs(b - a) for a, b in zip(heights, heights[1:])) / (size / n)


def _check_pieces(plan: dict[str, Any], pieces: list[Piece], terrain: dict[str, Any] | None, report: _Report) -> None:
    short: dict[tuple[str, int], list[str]] = defaultdict(list)
    steep: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    drowned: dict[tuple[str, int], list[str]] = defaultdict(list)
    low: dict[tuple[str, int], list[str]] = defaultdict(list)
    tight: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    bumpy: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    wanted = {link["id"]: (link["z_layer"], link["phase"]) for link in plan.get("links", []) if link.get("z_layer")}
    span: dict[str, list[float]] = defaultdict(list)
    for piece in pieces:
        key = piece.source, piece.phase
        span[piece.source] += [piece.e1, piece.e2]
        if dist(piece.path[0], piece.path[2]) < MIN_SEGMENT_M:
            short[key].append(piece.op_id)
        if piece.path[1] and piece.net in ("road", "track"):
            level, radius, least = _curve_limit(plan, piece)
            if radius < least:
                tight[(*key, level)].append({"op_id": piece.op_id, "radius_m": r1(radius), "min_m": r1(least)})
        if terrain is None or piece.net not in ("road", "track", "path"):
            continue
        ends = (piece.path[0], piece.e1), (piece.path[2], piece.e2)
        if any(-LEVEL_GAP_M < e <= 0 and _water_depth(terrain, p) > WATER_DEPTH_M for p, e in ends):
            drowned[key].append(piece.op_id)
        elif piece.e1 == piece.e2 == 0 and any(_water_depth(terrain, p) > WATER_DEPTH_M
                                               for p, _ in _samples(piece.points, 16.0)):
            low[key].append(piece.op_id)
        heights = [_surface(terrain, p, e) for p, e in ends]
        if None in heights:
            continue  # 图外的点由地块检查报出
        try:
            limit = _prefab_number(plan, piece.prefab, "network", "maxSlope")
        except DataMissing:
            continue  # 缺数由 validate 统一报
        slope = abs(heights[1] - heights[0]) / max(_length(piece.path), 1e-6)
        if slope > limit:
            steep[key].append({"op_id": piece.op_id, "slope": round(slope, 4), "max_slope": limit})
        elif (worst := _steepest(terrain, piece, heights)) > limit:
            bumpy[key].append({"op_id": piece.op_id, "slope": round(worst, 4), "max_slope": limit})
    for (source, phase), ops in short.items():
        report.error("SEGMENT_TOO_SHORT", f"{source} 有路段短于 {MIN_SEGMENT_M:.0f} m，桥会拒绝；三次曲线拆出的短段请调整控制点", [source], phase, ops=ops)
    for (source, phase), ops in steep.items():
        report.error("SLOPE_EXCEEDED", f"{source} 的坡度超过预制件上限", [source], phase, ops=ops)
    for (source, phase), ops in bumpy.items():
        report.warn("SLOPE_INSIDE", f"{source} 两端之间的平均坡度合格，但途中地形更陡，最陡处 {max(op['slope'] for op in ops):.0%}；"
                    "游戏会填成路堤或挖成路堑把坡压到上限以内，嫌土方大就绕行或拆成几段", [source], phase, ops=ops)
    for (source, phase, level), ops in tight.items():
        if level == "error":
            report.error("CURVE_TOO_TIGHT", f"{source} 的弯太急，游戏会拒绝：最小半径 {min(op['radius_m'] for op in ops)} m；"
                         "请放宽控制点", [source], phase, ops=ops)
        else:
            report.warn("CURVE_SLOWS_TRAFFIC", f"{source} 的弯能修，但最小半径只有 {min(op['radius_m'] for op in ops)} m，车辆会减速",
                        [source], phase, ops=ops)
    for (source, phase), ops in drowned.items():
        report.error("NODE_IN_WATER", f"{source} 有端点或拆段接头落在水里而没有抬升；给两端节点设正的 elev，水中接头从水面起算",
                     [source], phase, ops=ops)
    for (source, phase), ops in low.items():
        report.warn("WATER_CROSSING_AT_GRADE", f"{source} 以地面高度过水；跨水桥请给两岸节点设抬升", [source], phase, ops=ops)
    for link, (layer, no) in wanted.items():
        offset = sc.Z_LAYER_OFFSETS_M[layer]
        if not min(span[link]) - LEVEL_GAP_M < offset < max(span[link]) + LEVEL_GAP_M:
            report.error("Z_LAYER_MISMATCH", f"{link} 标为 {layer}，但两端节点的 elev 不在这一层；施工按 elev 执行", [link], no)


def _check_grid_water(plan: dict[str, Any], terrain: dict[str, Any], report: _Report) -> None:
    for grid in plan.get("grids", []):
        recorded, unmarked, tight = grid.get("water_edges") or {}, {}, []
        for key, _, a, b in _grid_edges(grid):
            wet, noted = _wet_span(terrain, a, b), recorded.get(key)
            bridged = grid.get("water") == "bridge"
            if wet and (noted is None or bridged and (noted[0] > wet[0] or noted[1] < wet[1])):
                unmarked[key] = wet
            elif noted is not None and bridged and _bridge_marks(dist(a, b), noted) is None:
                tight.append(f"{grid['id']}/{key}")
        if unmarked:
            report.error("GRID_CROSSES_WATER", f"{grid['id']} 有边过水但没有记入 water_edges，把 water_edges 的值并入方案即可",
                         [grid["id"]], grid["phase"], water_edges=unmarked)
        if tight:
            report.error("GRID_BRIDGE_NO_ROOM", f"{grid['id']} 的过水段离路口太近，放不下引桥；改用 skip 或调整网格",
                         [grid["id"]], grid["phase"], edges=tight)


def _check_reserves(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], report: _Report) -> None:
    @functools.cache
    def half_width(prefab: str) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return 0.0  # 道路缺宽度已单独报错；管线、步道没有宽度时按中心线判断

    for reserve in plan.get("reserves", []):
        polygon = [_xz(p) for p in reserve["polygon"]]
        outline, box = polygon + polygon[:1], _bbox(polygon)
        level = sc.Z_LAYER_OFFSETS_M[reserve.get("z_layer") or "0m"]
        hits: dict[int, list[str]] = defaultdict(list)

        def touches(p: Point, margin: float = 0.0) -> bool:
            if not (box[0] - margin < p[0] < box[2] + margin and box[1] - margin < p[1] < box[3] + margin):
                return False
            return point_in_polygon(p, polygon) or margin > 0 and _nearest(outline, p)[0] < margin

        for piece in pieces:
            half = half_width(piece.prefab)
            if any(abs(piece.elevation(f) - level) < LEVEL_GAP_M and touches(p, half)
                   for p, f in _samples(piece.points, CELL_M)):
                hits[piece.phase].append(piece.source)
        if abs(level) < LEVEL_GAP_M:
            for facility in plan.get("facilities", []):
                site = sites.get(facility["id"])
                if site is None or facility["place"] == "stop":
                    continue
                # 岸边设施的朝向由岸线决定，只用任何朝向都会占到的内切圆判断。
                if (touches(site.at, min(site.size) / 2) if facility["place"] == "shoreline"
                        else any(map(touches, site.cells))):
                    hits[facility["phase"]].append(facility["id"])
            for zone in plan.get("zones", []):
                x0, z0, x1, z1 = _rect(zone["rect"])
                xs = range(int((x1 - x0) // CELL_M))
                if any(touches((x0 + (i + 0.5) * CELL_M, z0 + (j + 0.5) * CELL_M))
                       for i in xs if box[0] <= x0 + (i + 0.5) * CELL_M <= box[2]
                       for j in range(int((z1 - z0) // CELL_M))):
                    hits[zone["phase"]].append(zone["id"])
        for phase, ids in hits.items():
            report.error("RESERVE_CONFLICT", f"占用了留白 {reserve['id']}（{reserve['kind']}）", ids, phase,
                         reserve=reserve["id"])


def tile_at(tiles: list[dict[str, Any]], p: Point) -> dict[str, Any] | None:
    """这一点所在的地块。交界线上的点不认：桥按点买地会认到哪一块说不准。"""
    return next((t for t in tiles
                 if t["bounds"]["minX"] < p[0] < t["bounds"]["maxX"] and t["bounds"]["minZ"] < p[1] < t["bounds"]["maxZ"]), None)


def _check_changes(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None, report: _Report) -> None:
    """设置、删除、改行政区和买地对得上快照。线路的车辆、车型和票价范围快照里没有，施工时按现场核对。"""

    def block(name: str, key: str, item: dict[str, Any]) -> Any:
        found = snapshot.get(name)
        found = found.get(key) if isinstance(found, dict) else None
        if found is None:
            report.error("DATA_MISSING", f"快照缺 {name}，无法核对 {item['id']}", [item["id"]], item["phase"], field=f"snapshot.{name}")
        return found

    for item in plan.get("settings", []):
        item_id, kind, key, value = item["id"], item["kind"], item["key"], item["value"]

        def judge(code: str, message: str, level: str = "error") -> None:
            getattr(report, level)(code, f"{item_id}：{message}", [item_id], item["phase"])

        if kind == "tax" and key.casefold() in ("total", "总税率"):
            judge("UNKNOWN_SETTING", "桥没有总税率写接口，只能分 Residential、Commercial、Industrial、Office 设")
            continue
        source = {"tax": ("taxes", "taxRates"), "resource_tax": ("production", "resources"),
                  "budget": ("service_budgets", "services"), "fee": ("fees", "fees"), "policy": ("policies", "policies")}[kind]
        listed = block(*source, item)
        if listed is None:
            continue
        rows = {str(name).casefold(): row for name, row in (
            listed.items() if isinstance(listed, dict) else
            ((r.get("resource" if kind == "resource_tax" else "name"), r) for r in listed))}
        row = rows.get(key.casefold())
        if row is None:
            judge("UNKNOWN_SETTING", f"快照的 {source[0]} 里没有 {key}")
            continue
        limits = None
        if kind in ("tax", "resource_tax"):
            allowed = block("taxes", "allowedRange", item)
            limits = allowed and (allowed.get("min"), allowed.get("max"))
        elif kind == "budget":
            limits = BUDGET_RANGE
        elif kind == "fee":
            # 分期逐级调的对照前一期的目标（免费那期不当基数）；更早分期的已经做过，不再拦。
            steps = [s for s in plan["settings"] if s["kind"] == kind and s["key"].casefold() == key.casefold()
                     and s["phase"] < item["phase"] and s["value"]]
            last = max(steps, key=lambda s: s["phase"], default=None)
            base, label = (last["value"], f"第 {last['phase']} 期目标") if last else (row.get("fee"), "现值")
            past = phase is not None and item["phase"] < phase
            if not past and base and value > base * FEE_MAX_TIMES:
                judge("SETTING_OUT_OF_RANGE", f"{key} 的值 {value} 超过{label} {base:g} 的 {FEE_MAX_TIMES} 倍，按写错拦下；"
                                              f"确要调这么高，分几期逐级调（每期不超过上一期的 {FEE_MAX_TIMES} 倍）或请市长在经济面板手工设")
            judge("FEE_MAX_UNVERIFIED", "收费上限快照和桥都读不到，桥也不钳制；请对着经济面板的滑块核对", "warn")
        else:
            if row.get("locked"):
                judge("POLICY_LOCKED", f"政策 {key} 还没解锁，施工时桥会拒绝", "warn")
            slider = row.get("hasSlider")
            if value and slider and item.get("adjustment") is None:
                judge("BAD_FIELD", f"政策 {key} 带滑块，开启时须写 adjustment（不写桥会把滑块置 0）")
            elif item.get("adjustment") is not None:
                if not slider:
                    judge("BAD_FIELD", f"政策 {key} 没有滑块，不能写 adjustment")
                else:
                    judge("SLIDER_RANGE_UNVERIFIED", "政策滑块的范围快照里没有，请对着面板核对", "warn")
        if limits and limits[0] is not None and limits[1] is not None and not limits[0] <= value <= limits[1]:
            judge("SETTING_OUT_OF_RANGE", f"{key} 的值 {value} 超出 {limits[0]}–{limits[1]}")
        if kind == "resource_tax":
            if row.get("tradable") is False or row.get("unit") == "count":
                judge("RESOURCE_TAX_MAY_NOT_APPLY", f"{key} 是商业或办公类资源，桥只写工业税率，可能不起作用；"
                                                    "对照经济面板的工业税滑块核对", "warn")
            later = [s["id"] for s in plan["settings"] if s["kind"] == "tax" and s["key"].casefold() == "industrial"
                     and s["phase"] > item["phase"]]
            if later:
                judge("RESOURCE_TAX_SHIFTS", f"更晚分期改工业税（{'、'.join(later)}）会把这项资源税一起平移，须在那一期重写", "warn")
    for item in plan.get("removals", []):
        item_id = item["id"]
        if item["kind"] != "line":
            continue
        lines = block("transit_lines", "lines", item)
        if lines is None:
            continue
        count = sum(line.get("name") == item["name"] and line.get("type") == item["type"] for line in lines)
        if count > 1:
            report.error("AMBIGUOUS_TARGET", f"{item_id}：有 {count} 条叫 {item['name']} 的 {item['type']} 线，分不清删哪条；先在游戏里改名",
                         [item_id], item["phase"])
        elif not count:
            report.warn("TARGET_NOT_FOUND", f"{item_id}：快照里没有 {item['type']} 线 {item['name']}；若不是本工单已删掉或更早分期才建，施工时会停",
                        [item_id], item["phase"])
    present = {(line.get("type"), line.get("name")) for line in (snapshot.get("transit_lines") or {}).get("lines") or []}
    replaced = {(i.get("type"), i["name"]) for i in plan.get("removals", []) if i["kind"] == "line"}
    for line in plan.get("transit", []):
        key = line["type"], line.get("name") or line["id"]
        if line.get("existing") is None and any(line.get(field) is not None for field in LINE_SETTINGS) and key in present - replaced:
            report.warn("LINE_NAME_EXISTS", f"{line['id']}：快照里已有同名线路，建线步会认成已建；站点对不上时线路设置会停，要换线就加删线条目",
                        [line["id"]], line["phase"])
    by_name = [(i, "removals") for i in plan.get("removals", []) if i["kind"] == "district"]
    by_name += [(i, "districts") for i in plan.get("districts", []) if i.get("existing")]
    seen = [item for item, _ in by_name if block("districts", "districts", item) is not None]
    if seen:
        report.warn("DISTRICT_NAMES_UNVERIFIED", "快照里没有行政区名字，施工时按现场名字核对，找不到或重名会停",
                    [item["id"] for item in seen])
    if plan.get("tiles"):
        tiles = _map_tiles(snapshot)
        if tiles is None:
            return  # _check_tiles 报 DATA_MISSING
        for item in plan["tiles"]:
            found = [(p, tile_at(tiles, (p[0], p[1]))) for p in item["tiles"]]
            if outside := [p for p, tile in found if tile is None]:
                report.error("OUT_OF_MAP", f"{item['id']}：{outside} 不在任何地块里面（地图外或正好在交界线上）", [item["id"]], item["phase"])
            if owned := [p for p, tile in found if tile and tile["owned"]]:
                report.warn("TILE_ALREADY_OWNED", f"{item['id']}：{owned} 所在地块已经买过，不会重复买", [item["id"]], item["phase"])


def _check_tiles(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                 phase: int | None, report: _Report) -> None:
    tiles = _map_tiles(snapshot)
    if tiles is None:
        report.error("DATA_MISSING", "快照缺完整的地块清单 map_tiles，无法确认用地已购", field="snapshot.map_tiles")
        return
    def name(tile: dict[str, Any]) -> str:
        entity = tile.get("entity") or {}
        return f"{entity.get('index')}:{entity.get('version')}"

    bought: dict[str, int] = {}  # 方案要买的地块 → 最早买它的分期；那一期起算已购
    for item in sorted(plan.get("tiles", []), key=lambda i: i["phase"]):
        for x, z in item["tiles"]:
            if tile := tile_at(tiles, (x, z)):
                bought.setdefault(name(tile), item["phase"])

    def owned(tile: dict[str, Any], element_phase: int) -> bool:
        return tile["owned"] or name(tile) in bought and bought[name(tile)] <= element_phase

    # 已购的排前面：落在交界线上的点算已购。
    ordered = sorted(tiles, key=lambda t: (not t["owned"], name(t) not in bought))
    edges = sorted({tile["bounds"][key] for tile in ordered for key in ("minX", "maxX")
                    if _is_num(tile["bounds"][key])})

    @functools.cache
    def column(i: int) -> list[dict[str, Any]]:
        # 每列只筛掉肯定不相交的地块。保留共边和原优先级，use 再按精确坐标检查。
        west = edges[i - 1] if i else -math.inf
        east = edges[i] if i < len(edges) else math.inf
        return [tile for tile in ordered if tile["bounds"]["minX"] <= east and tile["bounds"]["maxX"] >= west]

    unowned: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    outside: dict[int, list[str]] = defaultdict(list)

    def use(p: Point, element: str, element_phase: int) -> None:
        for tile in column(bisect_left(edges, p[0])):
            b = tile["bounds"]
            if b["minX"] <= p[0] <= b["maxX"] and b["minZ"] <= p[1] <= b["maxZ"]:
                if not owned(tile, element_phase):
                    unowned[element_phase][name(tile)].add(element)
                return
        outside[element_phase].append(element)

    for piece in pieces:
        for p, _ in _samples(piece.points, 32.0):
            use(p, piece.source, piece.phase)
    for facility in plan.get("facilities", []):
        if facility["id"] in sites:
            for p in sites[facility["id"]].cells:
                use(p, facility["id"], facility["phase"])
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = _rect(zone["rect"])
        for tile in tiles:
            b = tile["bounds"]
            if not owned(tile, zone["phase"]) and b["minX"] < x1 and b["maxX"] > x0 and b["minZ"] < z1 and b["maxZ"] > z0:
                unowned[zone["phase"]][name(tile)].add(zone["id"])
        for p in ((x0, z0), (x1, z0), (x0, z1), (x1, z1)):
            if not any(t["bounds"]["minX"] <= p[0] <= t["bounds"]["maxX"]
                       and t["bounds"]["minZ"] <= p[1] <= t["bounds"]["maxZ"] for t in tiles):
                outside[zone["phase"]].append(zone["id"])
    for item in plan.get("extractions", []):
        polygon = [_xz(p) for p in item["polygon"]]
        for p in [*polygon, *_area_points(polygon)]:
            use(p, item["id"], item["phase"])
    for no, by_tile in sorted(unowned.items()):
        add = report.warn if phase is not None and no > phase else report.error
        add("TILE_NOT_OWNED", f"第 {no} 期有要素落在未购地块，须先购入 {len(by_tile)} 块",
            sorted(set().union(*by_tile.values())), no, tiles=sorted(by_tile))
    for no, ids in sorted(outside.items()):
        report.error("OUT_OF_MAP", f"第 {no} 期有要素超出地图", ids, no)


def _check_zones(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                 report: _Report) -> None:
    existing = [_road_points(r) for r in _existing_roads(snapshot) or []
                if not r.get("partOfBuilding") and sc._class_guess(r.get("prefab")) != "expressway"]
    lines = [(0, pts) for pts in existing] + [(p.phase, p.points) for p in pieces if p.net == "road" and p.e1 == p.e2 == 0
                                              and p.road_class != "expressway"]
    lines = [(no, pts, [pick(p[k] for p in pts) for k in (0, 1) for pick in (min, max)]) for no, pts in lines]
    lots = [(f, sites[f["id"]].cells) for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop"]
    lots = [(f, cells, [pick(p[k] for p in cells) for k in (0, 1) for pick in (min, max)]) for f, cells in lots]
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = rect = _rect(zone["rect"])
        near = x0 - ZONE_REACH_M, z0 - ZONE_REACH_M, x1 + ZONE_REACH_M, z1 + ZONE_REACH_M
        # 高架、隧道和高速公路两侧不产生可划区的地块。
        if not any(no <= zone["phase"] and west <= near[2] and east >= near[0] and south <= near[3] and north >= near[1]
                   and any(_hits_rect(a, b, near) for a, b in zip(pts, pts[1:])) for no, pts, (west, east, south, north) in lines):
            report.error("ZONE_WITHOUT_ROAD", f"{zone['id']} 范围内没有同期或更早的地面道路，划不出地块",
                         [zone["id"]], zone["phase"])
        for facility, cells, (west, east, south, north) in lots:
            if (facility["phase"] > zone["phase"] and west < x1 and east > x0 and south < z1 and north > z0
                    and any(x0 < x < x1 and z0 < z < z1 for x, z in cells)):
                report.warn("FACILITY_ON_ZONED_LAND", f"{facility['id']} 落在更早一期的分区 {zone['id']} 内，到时地块可能已长出建筑",
                            [facility["id"], zone["id"]], facility["phase"])


def _check_tia(plan: dict[str, Any], population: float | None, phase: int | None, report: _Report) -> None:
    """高密分区要有准入回执；高密住宅按现行上限预判会不会被拒。

    每期的现有人口按“当前人口 + 前面各期的新增上限”取，这是最乐观的情形，超出就必然被拒。给了 phase 时认为更早的分期
    已经计入当前人口。population 为 None 时只核对街坊数。
    """
    base = population
    for spec in plan["phases"]:
        no, add = spec["no"], spec.get("population_add_max")
        if phase is not None and no < phase:
            continue
        dense = [z for z in plan.get("zones", []) if z["phase"] == no and z["density"] == "high"]
        housing = [z["id"] for z in dense if _is_dense_housing(z)]
        if dense:
            report.warn("TIA_REQUIRED", f"第 {no} 期含高密分区，施工前须取得 TIA 准入回执", [z["id"] for z in dense], no)
        if housing:
            blocks, reasons = high_density_blocks(plan, no), []
            allowed = None if base is None else TIA_DEFAULT_BOOTSTRAP_MAX_POP if base <= 0 else base * TIA_DEFAULT_HARD_PCT
            if blocks > TIA_DEFAULT_MAX_BLOCKS:
                reasons.append(f"覆盖约 {blocks} 个街坊，上限 {TIA_DEFAULT_MAX_BLOCKS} 个")
            if allowed is not None and add is not None and add > allowed:
                reasons.append(f"本期新增人口上限 {add:.0f}，按届时最多 {base:.0f} 人只准新增 {allowed:.0f}")
            if reasons:
                report.warn("TIA_WILL_DENY", f"第 {no} 期的高密住宅拿不到 TIA 准入：{'；'.join(reasons)}。请缩小本期范围或拆成多期，"
                            "施工后再改会使已有批准作废", housing, no, blocks=blocks, max_blocks=TIA_DEFAULT_MAX_BLOCKS,
                            population_add_max=add, allowed_population_add=None if allowed is None else math.floor(allowed))
            if add is None:
                report.error("DATA_MISSING", f"第 {no} 期含高密住宅，须写 population_add_max；TIA 要按它核对人口增量", housing, no,
                            field=f"phases[{no}].population_add_max")
        base = None if base is None else base + (add or 0)


def _overlaps(a: tuple[Point, Point, float, float], b: tuple[Point, Point, float, float]) -> bool:
    """两个矩形 (中心, 沿宽方向的单位向量, 半宽, 半深) 重叠是否超过 0.5 m；贴边不算。"""
    axes = [u for _, (ux, uz), *_ in (a, b) for u in ((ux, uz), (-uz, ux))]
    gap = b[0][0] - a[0][0], b[0][1] - a[0][1]
    for x, z in axes:
        reach = sum(half_w * abs(ux * x + uz * z) + half_d * abs(-uz * x + ux * z) for _, (ux, uz), half_w, half_d in (a, b))
        if abs(gap[0] * x + gap[1] * z) >= reach - 0.5:
            return False
    return True


# 占地框：(中心, 沿宽方向的单位向量, 半宽, 半深)，_overlaps 比较的就是它。
Box = tuple[Point, Point, float, float]


def _box(at: Point, rotation: float, wide: float, deep: float) -> Box:
    turn = math.radians(rotation)
    return at, (math.cos(turn), -math.sin(turn)), wide / 2, deep / 2


def _lot_box(facility: dict[str, Any], site: Site) -> Box:
    wide, deep = site.size
    if facility["place"] == "shoreline":
        wide = deep = min(site.size) / math.sqrt(2)  # 朝向由岸线决定，只取任何朝向都占得到的范围
    return _box(site.at, site.rotation, wide, deep)


def _check_facilities(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                      terrain: dict[str, Any] | None, built: dict[str, dict[str, Any]], phase: int | None,
                      report: _Report) -> set[tuple[str, str]]:
    """设施与水岸、道路和管线的关系，以及方案内部的占地重叠。返回已按占地重叠报过错的 (设施, 道路)。"""
    pressed: set[tuple[str, str]] = set()
    ground = [p for p in pieces if p.net == "road" and p.road_class != "expressway"
              and max(abs(p.e1), abs(p.e2)) < LEVEL_GAP_M]
    access = [(0, _road_points(r), r.get("prefab")) for r in _existing_roads(snapshot) or []
              if not r.get("partOfBuilding") and sc._class_guess(r.get("prefab")) != "expressway"]
    access += [(p.phase, p.points, p.prefab) for p in ground]
    approaches = _Nearby()
    rings = []  # 每条路的外接圆：量距离前先排除够不着的
    for i, (_, points, _) in enumerate(access):
        approaches.add(i, points)
        west, east, south, north = (pick(p[k] for p in points) for k in (0, 1) for pick in (min, max))
        rings.append(((west + east) / 2, (south + north) / 2, math.hypot(east - west, north - south) / 2))

    @functools.cache
    def half(prefab: Any) -> float:
        try:
            return _prefab_number(plan, prefab, "network", "width") / 2
        except DataMissing:
            return CELL_M  # 现有道路的宽度不在方案里，按 16 m 宽估算

    access_width = max((half(prefab) for _, _, prefab in access), default=0.0)
    # 每条地面路逐小段的占地框，和框的外接圆半径。
    strips = [(piece, [(box, math.hypot(box[2], box[3])) for a, b in zip(piece.points, piece.points[1:]) if (size := dist(a, b))
                       for box in [(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), ((b[0] - a[0]) / size, (b[1] - a[1]) / size), size / 2,
                                    half(piece.prefab))]]) for piece in ground]
    occupied = _Nearby()
    for i, (piece, _) in enumerate(strips):
        x0, z0, x1, z1 = _bbox(piece.points)
        margin = abs(half(piece.prefab))
        occupied.add(i, [(x0 - margin, z0 - margin), (x1 + margin, z1 + margin)])
    boxes: dict[str, Box] = {}
    placed = [f for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop"]
    steep: dict[int, dict[str, float]] = defaultdict(dict)
    for f in placed if terrain is not None else ():
        if f["place"] == "shoreline" and (fall := _shore_fall(terrain, sites[f["id"]].at)) >= SHORE_FALL:
            steep[f["phase"]][f["id"]] = fall
    for no, falls in sorted(steep.items()):
        report.warn("SHORE_FLOOD_RISK", f"第 {no} 期 {'、'.join(falls)} 旁边的水面很陡（每 100 m 落差约 {max(falls.values()) * 100:.1f} m）。游戏把岸边建筑的地基"
                    "定在周围水面的平均高度，水面再高出 0.5 m 就开始淹毁，水位自己也会涨落。换到水面平缓的岸段，或改用不靠这处水体的设施；"
                    "已经建的每轮看有没有 Water damage", list(falls), no, fall_per_100m=r1(max(falls.values()) * 100))
    for f in placed:
        site, reach = sites[f["id"]], math.hypot(*sites[f["id"]].size) / 2
        boxes[f["id"]] = _lot_box(f, site)

        if terrain is not None and f["place"] in ("roadside", "free"):
            if _water_depth(terrain, site.at) > WATER_DEPTH_M:
                report.error("FACILITY_IN_WATER", f"{f['id']} 落在水里", [f["id"]], f["phase"])
            elif any(_water_depth(terrain, p) > WATER_DEPTH_M for p in site.cells):
                report.warn("FACILITY_IN_WATER", f"{f['id']} 的占地有一部分在水里；地形采样较粗，请用预演复核或后移", [f["id"]], f["phase"])
        if terrain is not None and f["place"] == "shoreline" and len(_shore_cells(terrain, site.at, reach)) < 2:
            blur = float(terrain["cellSize"]) * math.sqrt(2)
            if len(_shore_cells(terrain, site.at, reach + blur)) < 2:
                report.error("SHORELINE_NOT_FOUND", f"{f['id']} 周围 {reach:.0f} m 内没有同时出现水和陆地，桥会拒绝；请移到岸线上",
                             [f["id"]], f["phase"])
            else:
                report.warn("SHORELINE_NOT_FOUND", f"{f['id']} 离岸线较远，在地形采样误差内；施工前用 dryRun 复核", [f["id"]], f["phase"])

        info = plan["prefabs"].get(f["prefab"]) or {}
        if f["place"] == "interchange" or "NoRoadConnection" in str((info.get("building") or {}).get("flags")):
            continue
        if f["place"] == "shoreline":
            # 已建成的按快照里的实际落点和朝向量；没建的只能按请求点、假设正面朝路，是最乐观的估计。
            own = built.get(f["id"])
            if own:
                turn, depth = math.radians(float(own.get("facingDegrees") or 0)), site.size[1] / 2
                front, back = (own["position"]["x"] + math.sin(turn) * depth, own["position"]["z"] + math.cos(turn) * depth), 0.0
            else:
                front, back = site.at, site.size[1] / 2
            gaps = [_nearest(points, front)[0] - half(prefab) - back for no, points, prefab in access if no <= f["phase"]]
            if gaps and min(gaps) > SHORE_FRONT_GAP_M:
                basis = "按快照里的实际落点" if own else "按方案请求点"
                report.warn("SHORELINE_ROAD_GAP", f"{f['id']} {basis}量，正面离路缘约 {min(gaps):.0f} m；实测 5 m 能接上水电、8 m 接不上，"
                            "落点还会漂约 13 m。以预演回读的实际坐标为准，接不上就换岸段或把路靠过去", [f["id"]], f["phase"],
                            gap_m=r1(min(gaps)))
        # 岸边设施的正面朝向未知，按离中心最远的情形放宽。
        point, slack = (site.at, reach) if f["place"] == "shoreline" else (site.front, 0.0)
        x, z = point
        margin = max(0.0, slack + access_width + ROAD_ACCESS_M)
        roadside = []
        for i in sorted(approaches.neighbors([(x - margin, z - margin), (x + margin, z + margin)])):
            no, points, prefab = access[i]
            cx, cz, radius = rings[i]
            limit = slack + half(prefab) + ROAD_ACCESS_M
            if math.hypot(x - cx, z - cz) - radius <= limit + 0.01 and _nearest(points, point)[0] <= limit:
                roadside.append(no)
        beside = any(no <= f["phase"] for no in roadside)
        if f["service"] in UTILITY_SERVICES:
            net = "power" if f["service"] == "electricity" else "pipe"
            if not beside and not any(p.net == net and p.phase <= f["phase"] and _nearest(p.points, site.at)[0] <= reach + SNAP_M
                                      for p in pieces):
                report.warn("UTILITY_NOT_CONNECTED", f"{f['id']}（{f['service']}）没有挨着地面道路，方案里也没有 {net} 线接到它；"
                            "地面道路自带低压电和水管，接不上就不供应", [f["id"]], f["phase"])
        elif not beside:
            must = "RequireRoad" in str((info.get("building") or {}).get("flags")) and f["id"] not in built
            (_judge(report, phase, f["phase"]) if must else report.warn)(
                "FACILITY_NO_ROAD", f"{f['id']} 的正面 {ROAD_ACCESS_M} m 内没有同期或更早的地面道路，请核对 rotation 或补路"
                + ("；这种设施必须接路，建成也用不了" if must else "") + (f"。门口的路排在第 {min(roadside)} 期" if roadside else ""),
                [f["id"]], f["phase"])

    for n, f in enumerate(placed):
        for other in placed[n + 1:]:
            if _overlaps(boxes[f["id"]], boxes[other["id"]]):
                # 立交的占地是外接矩形，匝道之间的空地可以放东西。
                add = report.warn if "interchange" in (f["place"], other["place"]) else report.error
                add("FACILITY_OVERLAP", f"{f['id']} 与 {other['id']} 的占地重叠", [f["id"], other["id"]],
                    max(f["phase"], other["phase"]))
        if f["place"] == "interchange":
            continue
        lot = boxes[f["id"]]
        reach = math.hypot(lot[2], lot[3])
        x0, z0, x1, z1 = _bbox(_corners(lot))
        for i in sorted(occupied.neighbors([(x0, z0), (x1, z1)])):
            piece, strip = strips[i]
            # 沿路设施与所依道路的位置由放置公式保证贴边。外接圆碰不到的不用细比。
            if piece.base != f.get("link") and any(
                    math.hypot(box[0][0] - lot[0][0], box[0][1] - lot[0][1]) < reach + radius and _overlaps(lot, box)
                    for box, radius in strip):
                report.error("FACILITY_OVERLAP", f"{f['id']} 的占地压在规划道路 {piece.op_id} 上", [f["id"], piece.source],
                             max(f["phase"], piece.phase))
                pressed.add((f["id"], piece.source))
    return pressed


# ------------------------------------------------------------------ 占地、水体与污染

def _judge(report: _Report, current: int | None, at_phase: int) -> Any:
    """给了分期时，更早分期已经建成，下面这几项新检查对它们只作警告。"""
    return report.error if current is None or at_phase >= current else report.downgrade


def _corners(box: Box) -> list[Point]:
    (x, z), (ux, uz), wide, deep = box
    return [(x + a * wide * ux - b * deep * uz, z + a * wide * uz + b * deep * ux) for a in (-1, 1) for b in (-1, 1)]


def _point_gap(box: Box, p: Point) -> float:
    """点到占地框的距离，框内为 0。"""
    (x, z), (ux, uz), wide, deep = box
    dx, dz = p[0] - x, p[1] - z
    return math.hypot(max(0.0, abs(dx * ux + dz * uz) - wide), max(0.0, abs(dz * ux - dx * uz) - deep))


def _check_scenery(plan: dict[str, Any], pieces: list[Piece], sites: dict[str, Site], snapshot: dict[str, Any],
                   terrain: dict[str, Any] | None, laid: dict[int, set[int]], built_sites: dict[str, dict[str, Any]], phase: int | None,
                   report: _Report) -> None:
    """还没建的道路、轨道、设施和分区离地图自带的遗迹、奇石、地标有多远。埋深够的隧道段不算；山谷里写得深、实际露头的照样算。"""
    def covered(piece: Piece, f: float, p: Point) -> bool:
        deck = _deck(terrain, piece, f, p)
        return max(piece.elevation(f), -math.inf if deck is None else deck - _surface(terrain, p, 0.0)) <= -LEVEL_GAP_M

    block = snapshot.get("buildings")
    items = block.get("buildings") if isinstance(block, dict) else None
    if not isinstance(items, list):
        report.warn("DATA_MISSING", "快照缺建筑清单，没有核对道路、设施和分区离地图遗迹的距离", field="snapshot.buildings")
        return
    ruins: list[tuple[str, Box, float, bool]] = []  # 名字(坐标)、占地框、外接圆半径、占地尺寸是否已知
    for item in items:
        if not str(item.get("prefab")).casefold().startswith(SCENERY_PREFIX):
            continue
        position, lot = item.get("position") or {}, item.get("lotMeters") or {}
        x, z, wide, deep = position.get("x"), position.get("z"), lot.get("width"), lot.get("depth")
        if not (_is_num(x) and _is_num(z)):
            continue
        # 缺占地尺寸的按中心点量，只能提示。
        known = _is_num(wide) and _is_num(deep)
        if not known:
            wide = deep = 0.0
        ruins.append((f"{item['prefab']}({x:.0f}, {z:.0f}){'' if known else '（缺占地尺寸，按中心点量）'}",
                      _box((x, z), float(item.get("facingDegrees") or 0), wide, deep), math.hypot(wide, deep) / 2, known))
    if not ruins:
        return

    zones = {zone["id"] for zone in plan.get("zones", [])}
    # (编号, 遗迹) → (净距, 分期, 能否报错)；一条路拆出的多段只记最近的一次。
    near: dict[tuple[str, int], tuple[float, int, bool]] = {}

    def note(item_id: str, n: int, gap: float, at_phase: int, hard: bool = True) -> None:
        if gap < SCENERY_CLEAR_M and gap < near.get((item_id, n), (math.inf,))[0]:
            near[item_id, n] = gap, at_phase, hard and ruins[n][3]

    for i, piece in enumerate(pieces):
        if piece.net not in ("road", "track", "path") or i in laid:
            continue
        try:
            half = _prefab_number(plan, piece.prefab, "network", "width") / 2
        except DataMissing:
            half = 0.0  # 缺宽度由 validate 统一报
        for n, (_, box, radius, _) in enumerate(ruins):
            if _nearest(piece.points, box[0])[0] < radius + half + SCENERY_CLEAR_M:
                gaps = [_point_gap(box, p) - half for p, f in _samples(piece.points, 2.0) if not covered(piece, f, p)]
                gap = min(gaps, default=math.inf)
                if piece.net != "path" or gap < -0.5:  # 步道本来就是去看遗迹的，挨近不算，压到占地才报
                    note(piece.source, n, gap, piece.phase)

    areas = [(f["id"], f["phase"], _lot_box(f, sites[f["id"]]), f["place"] != "interchange")
             for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop" and f["id"] not in built_sites]
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = _rect(zone["rect"])
        areas.append((zone["id"], zone["phase"], (((x0 + x1) / 2, (z0 + z1) / 2), (1.0, 0.0), (x1 - x0) / 2, (z1 - z0) / 2), True))
    for item_id, at_phase, area, hard in areas:
        for n, (_, box, radius, _) in enumerate(ruins):
            if dist(area[0], box[0]) >= math.hypot(area[2], area[3]) + radius + SCENERY_CLEAR_M:
                continue
            if _overlaps(area, box):
                note(item_id, n, -1.0, at_phase, hard)
            else:
                note(item_id, n, min([_point_gap(box, p) for p in _corners(area)] + [_point_gap(area, p) for p in _corners(box)]),
                     at_phase, hard)

    found: dict[tuple[str, int, bool], list[tuple[float, str, str]]] = defaultdict(list)
    for (item_id, n), (gap, at_phase, hard) in near.items():
        # 与占地重叠超过 0.5 m 才算压上，口径同 _overlaps；立交占地是外接矩形，只能提示。
        over = gap < -0.5 and hard
        found["RUINS_OVERLAP" if over else "RUINS_TOO_CLOSE", at_phase,
              over or item_id not in zones and plan_clearance.near_ruin(gap, hard)].append((max(0.0, gap), item_id, ruins[n][0]))
    for (code, at_phase, bad), rows in sorted(found.items()):
        rows.sort()
        add = _judge(report, phase, at_phase) if bad else report.warn
        text = "压到地图遗迹的占地" if code == "RUINS_OVERLAP" else (
            f"离地图遗迹不足 {CELL_M:.0f} m（一格，报错的初值，待市长确认）" if bad else f"离地图遗迹不足 {SCENERY_CLEAR_M:.0f} m")
        gap, item_id, ruin = rows[0]
        add(code, f"第 {at_phase} 期有 {len(rows)} 处道路、设施或分区{text}，例如 {item_id} 对 {ruin}。遗迹留作景观："
            "改线或挪点让开，或在 reserves 里给它留白", list(dict.fromkeys(row[1] for row in rows)), at_phase, count=len(rows),
            spots=[{"id": i, "ruin": r, "gap_m": r1(g)} for g, i, r in rows[:30]])


def _standing(plan: dict[str, Any], sites: dict[str, Site],
              snapshot: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]] | None]:
    """(已经建成的方案设施 → 它在快照里的那座建筑, 其余现有建筑)；快照没有建筑清单时后者为 None。"""
    block = snapshot.get("buildings")
    items = block.get("buildings") if isinstance(block, dict) else None
    if not isinstance(items, list):
        return {}, None
    found: list[dict[str, Any]] = []
    named: dict[str, list[tuple[int, Point]]] = defaultdict(list)
    for item in items:
        position = item.get("position") if isinstance(item, dict) else None
        if isinstance(position, dict) and _is_num(position.get("x")) and _is_num(position.get("z")):
            named[str(item.get("prefab")).casefold()].append((len(found), (position["x"], position["z"])))
            found.append(item)
    pairs = []
    for f in plan.get("facilities", []):
        if f["id"] not in sites or f["place"] in ("stop", "interchange"):
            continue
        site = sites[f["id"]]
        reach = max(SAME_BUILDING_M, _shore_reach(plan, f["prefab"], site) if f["place"] == "shoreline" else 0.0)
        pairs += [(gap, f["id"], n) for n, at in named[str(f["prefab"]).casefold()] if (gap := dist(site.at, at)) <= reach]
    built: dict[str, dict[str, Any]] = {}
    taken: set[int] = set()
    for _, facility, n in sorted(pairs):
        if facility not in built and n not in taken:
            built[facility] = found[n]
            taken.add(n)
    return built, [item for n, item in enumerate(found) if n not in taken]


def _free_rects(rect: tuple[float, float, float, float], keepout: list[Box]) -> list[list[float]]:
    """矩形按 8 m 格划开（末格不足 8 m 按实际宽），去掉与 keepout 重叠的格，从大到小取几块整矩形。"""
    x0, z0, x1, z1 = rect
    xs = [min(x1, x0 + i * CELL_M) for i in range(math.ceil((x1 - x0) / CELL_M) + 1)]
    zs = [min(z1, z0 + j * CELL_M) for j in range(math.ceil((z1 - z0) / CELL_M) + 1)]
    nx, nz = len(xs) - 1, len(zs) - 1
    free = {(i, j) for i in range(nx) for j in range(nz)
            if not any(_overlaps((((xs[i] + xs[i + 1]) / 2, (zs[j] + zs[j + 1]) / 2), (1.0, 0.0),
                                  (xs[i + 1] - xs[i]) / 2, (zs[j + 1] - zs[j]) / 2), box) for box in keepout)}
    out: list[list[float]] = []
    while free and len(out) < ZONE_SPLITS_MAX:
        best, height = (0, 0, 0, 0, 0), [0] * nx
        for j in range(nz):
            height = [h + 1 if (i, j) in free else 0 for i, h in enumerate(height)]
            for i in range(nx):
                low = height[i]
                for k in range(i, -1, -1):
                    low = min(low, height[k])
                    if not low:
                        break
                    best = max(best, (low * (i - k + 1), k, j - low + 1, i + 1, j + 1))
        _, i0, j0, i1, j1 = best
        free -= {(i, j) for i in range(i0, i1) for j in range(j0, j1)}
        out.append([_r(xs[i0]), _r(zs[j0]), _r(xs[i1]), _r(zs[j1])])
    # 短于一格的边角不能单独成区。
    return [r for r in out if r[2] - r[0] >= CELL_M and r[3] - r[1] >= CELL_M]


def _check_zone_facilities(plan: dict[str, Any], sites: dict[str, Site], phase: int | None, report: _Report) -> None:
    keep = []
    occupied = _Nearby()
    for f in plan.get("facilities", []):
        if f["id"] in sites and f["place"] != "stop":
            lot = at, axis, wide, deep = _lot_box(f, sites[f["id"]])
            clear = at, axis, wide + ZONE_CLEAR_M, deep + ZONE_CLEAR_M
            x0, z0, x1, z1 = _bbox(_corners(clear))
            occupied.add(len(keep), [(x0, z0), (x1, z1)])
            keep.append((f, lot, clear))
    for zone in plan.get("zones", []):
        x0, z0, x1, z1 = rect = _rect(zone["rect"])
        own = ((x0 + x1) / 2, (z0 + z1) / 2), (1.0, 0.0), (x1 - x0) / 2, (z1 - z0) / 2
        near = [(f, lot, box) for i in sorted(occupied.neighbors([(x0, z0), (x1, z1)]))
                for f, lot, box in (keep[i],) if f["phase"] <= zone["phase"] and _overlaps(own, box)]
        if not near:
            continue
        ids = [f["id"] for f, _, _ in near]
        # 实测（searoc-accept-02）只有公园占的格算"已占用"、预演停机；紧贴公园的分区框和整座盖在框里的诊所都照常放行。
        # 所以只有分区框压住公园占地才报错，贴近公园和别的设施只提醒。
        on_park = [f["id"] for f, lot, _ in near if f["service"] == "park" and _overlaps(own, lot)]
        add = _judge(report, phase, zone["phase"]) if on_park else report.warn
        if on_park:
            fact = f"{zone['id']} 压住公园 {'、'.join(on_park[:5])} 的占地，划区预演会停在 needs_approval"
        else:
            fact = (f"{zone['id']} 离设施 {'、'.join(ids[:5])} 的占地不到 {ZONE_CLEAR_M:.0f} m；实测只有公园占的格会让划区停机，"
                    "贴着公园或压着别的设施有照常放行的，以划区预演为准")
        rects = _free_rects(rect, [box for _, _, box in near])
        remedy = (f"{'改用' if on_park else '要让开就改用'} rects 里的矩形（每块单独编号，是否临路未核对）" if rects
                  else "让开后剩不下整格，移走或删掉该分区")
        add("ZONE_ON_FACILITY", f"{fact}。{remedy}", [zone["id"], *ids], zone["phase"], rects=rects)


def _gridmap(snapshot: dict[str, Any], name: str) -> Any:
    """快照 gridmaps 的一层：返回 (点 → 格号, 边长, 读数)；缺或不完整返回 None。"""
    layer = (snapshot.get("gridmaps") or {}).get(name)
    if not isinstance(layer, dict):
        return None
    size, low, cell, values = (layer.get(k) for k in ("textureSize", "worldMin", "cellSize", "values"))
    if not (_is_int(size) and _is_num(low) and _is_num(cell) and cell > 0 and isinstance(values, list)
            and len(values) == size * size and all(map(_is_num, values))):
        return None

    def index(p: Point) -> int:
        col, row = (min(size - 1, max(0, int((v - low) // cell))) for v in p)
        return row * size + col
    return index, size, values


def _water_source(plan: dict[str, Any], facility: dict[str, Any]) -> str | None:
    """取水设施的水源：岸边放置的取地表水，其余取地下水；不是取水设施返回 None。"""
    info = plan.get("prefabs", {}).get(facility.get("prefab")) or {}
    capacity = (info.get("service") or {}).get("waterCapacity")
    if not (_is_num(capacity) and capacity > 0):
        return None
    # 水塔也带 waterCapacity，但淡水靠外部输入、不抽地下水；/prefabs/info 不给取水类型，只能按预制件名排除。
    if str(facility.get("prefab")).casefold().startswith("watertower"):
        return None
    return "surface" if "Shoreline" in str((info.get("placement") or {}).get("flags")) else "ground"


def _check_groundwater(plan: dict[str, Any], sites: dict[str, Site], snapshot: dict[str, Any],
                       built: dict[str, dict[str, Any]], phase: int | None, report: _Report) -> None:
    """还没建的地下水泵：脚下有没有水、水量够不够、连着的水体有没有被污染。"""
    pumps = [f for f in plan.get("facilities", [])
             if f["id"] in sites and f["id"] not in built and _water_source(plan, f) == "ground"]
    if not pumps:
        return
    water, dirty = (_gridmap(snapshot, name) for name in ("groundWater", "groundWaterPollution"))
    if water is None:
        report.warn("DATA_MISSING", "快照缺地下水图层，泵址没有核对", [f["id"] for f in pumps],
                    field="snapshot.gridmaps.groundWater")
        return
    # 缺污染层只跳过污染判断：脚下有没有水、水量够不够照查。
    if dirty is None:
        report.warn("DATA_MISSING", "快照缺地下水污染图层，泵址的水体污染没有核对", [f["id"] for f in pumps],
                    field="snapshot.gridmaps.groundWaterPollution")
    index, size, values = water
    for f in pumps:
        site = sites[f["id"]]
        wet = [n for n in {index(p) for p in (site.at, *site.cells)} if values[n] > 0]
        if not wet:
            _judge(report, phase, f["phase"])("NO_GROUNDWATER", f"{f['id']} 的占地下面没有地下水，预演会拒绝；请移到含水区",
                                              [f["id"]], f["phase"])
            continue
        here = values[index(site.at)]
        if here < GROUNDWATER_SITE_MIN:
            report.warn("GROUNDWATER_LOW", f"{f['id']} 脚下含水量 {here:.0f}，低于选址口径 {GROUNDWATER_SITE_MIN:.0f}，"
                        "建得出来但产能会打折", [f["id"]], f["phase"], amount=r1(here))
        if dirty is None:
            continue
        # 同一水体：含水格四邻连通。污染会在其中扩散是按栅格推断的，引擎里没有实证。
        body, queue = set(wet), list(wet)
        while queue:
            n = queue.pop()
            for m in (n - size, n + size, n - 1 if n % size else -1, n + 1 if (n + 1) % size else -1):
                if 0 <= m < size * size and m not in body and values[m] > 0:
                    body.add(m)
                    queue.append(m)
        spoiled = sum(dirty[2][n] > 0 for n in body)
        if spoiled:
            report.warn("GROUNDWATER_POLLUTED", f"{f['id']} 所在的连通水体有 {spoiled}/{len(body)} 格已受污染，抽水会把污染抽过来；"
                        "请换一处水体", [f["id"]], f["phase"], polluted_cells=spoiled, body_cells=len(body))


def _check_collisions(plan: dict[str, Any], sites: dict[str, Site], built: dict[str, dict[str, Any]],
                      others: list[dict[str, Any]] | None, phase: int | None, report: _Report) -> None:
    """还没建的设施与快照里的现有建筑。地图遗迹另由 _check_scenery 查。"""
    wanted = [f for f in plan.get("facilities", []) if f["id"] in sites and f["place"] != "stop" and f["id"] not in built]
    if others is None:
        if wanted:
            report.warn("DATA_MISSING", "快照缺建筑清单，没有核对设施是否压到现有建筑", field="snapshot.buildings")
        return
    standing = []
    for item in others:
        if str(item.get("prefab")).casefold().startswith(SCENERY_PREFIX):
            continue
        lot = item.get("lotMeters") or {}
        at = item["position"]["x"], item["position"]["z"]
        known = _is_num(lot.get("width")) and _is_num(lot.get("depth"))
        wide, deep = (lot["width"], lot["depth"]) if known else (0.0, 0.0)
        standing.append((item, known, math.hypot(wide, deep) / 2,
                         _box(at, float(item.get("facingDegrees") or 0), wide, deep)))
    for f in wanted:
        box, reach = _lot_box(f, sites[f["id"]]), math.hypot(*sites[f["id"]].size) / 2
        hits: dict[str, list[str]] = defaultdict(list)
        for item, known, radius, lot_box in standing:
            if dist(box[0], lot_box[0]) > reach + radius or not _overlaps(box, lot_box):
                continue
            if is_growable(item.get("prefab"), item.get("kind")):
                report.raze(item, f["phase"])
                continue
            name = f"{item.get('prefab')}({lot_box[0][0]:.0f}, {lot_box[0][1]:.0f})"
            # 立交占地是外接矩形、缺尺寸的只知道中心点，都只能提示。
            hard = known and f["place"] != "interchange"
            hits["FACILITY_ON_BUILDING" if hard else "FACILITY_MAY_HIT_BUILDING"].append(name)
        for code, names in hits.items():
            text = {"FACILITY_ON_BUILDING": "压在现有设施上，预演会拒绝",
                    "FACILITY_MAY_HIT_BUILDING": "可能压到现有建筑（占地只知道大概范围，只能提示），请用预演复核"}[code]
            add = _judge(report, phase, f["phase"]) if code == "FACILITY_ON_BUILDING" else report.warn
            add(code, f"{f['id']} {text}：{'、'.join(names[:5])}", [f["id"]], f["phase"], count=len(names))


def _pollution_ends(plan: dict[str, Any], sites: dict[str, Site]) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """（污染源, 受体）：污染源是（编号, 期, 类别, 只有噪声, 矩形），受体是（编号, 期, 类别, 取水来源, 矩形）。"""
    sources: list[tuple[str, int, str, bool, tuple[float, float, float, float]]] = []
    receptors: list[tuple[str, int, str, str | None, tuple[float, float, float, float]]] = []
    for f in plan.get("facilities", []):
        if f["id"] not in sites or f["place"] in ("stop", "interchange"):
            continue
        (x, z), readings = sites[f["id"]].at, plan.get("prefabs", {}).get(f["prefab"], {}).get("service") or {}
        here = x, z, x, z
        ground, air, noise = (readings.get(f"{key}PollutionRaw") or 0 for key in ("ground", "air", "noise"))
        if not readings or ground or air or noise:
            kind = city_facts._polluter_kind({"category": "cityService", "prefab": f["prefab"], "ground": ground, "air": air})
            if kind:
                sources.append((f["id"], f["phase"], kind, bool(readings) and not (ground or air), here))
        water = _water_source(plan, f)
        if water:
            receptors.append((f["id"], f["phase"], "water_intake", water, here))
        for key, role in (("studentCapacity", "school"), ("patientCapacity", "hospital")):
            if readings.get(key):
                receptors.append((f["id"], f["phase"], role, None, here))
    for zone in plan.get("zones", []):
        name = zone["zone"].lower()
        if "industrial" in name:
            sources.append((zone["id"], zone["phase"], "industry", False, _rect(zone["rect"])))
        elif any(word in name for word in ("residential", "housing", "mixed")):
            receptors.append((zone["id"], zone["phase"], "residential", None, _rect(zone["rect"])))
    return sources, receptors


def _rect_gap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> tuple[Point, Point]:
    """两个矩形上相距最近的两点；设施是退化成一点的矩形。"""
    (ax0, az0, ax1, az1), (bx0, bz0, bx1, bz1) = a, b
    ax, bx = (ax1, bx0) if ax1 < bx0 else (ax0, bx1) if bx1 < ax0 else (max(ax0, bx0),) * 2
    az, bz = (az1, bz0) if az1 < bz0 else (az0, bz1) if bz1 < az0 else (max(az0, bz0),) * 2
    return (ax, az), (bx, bz)


def _confirmed_climate(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    """人对过表的气象读数；没对过表（或没给快照）就是 None，按风向未知处理。"""
    if snapshot is None or "climate" not in city_facts.confirmed_sections(snapshot):
        return None
    return city_facts.sections(snapshot).get("climate")


def _unknown_wind_pairs(plan: dict[str, Any], sources: list[tuple[Any, ...]], receptors: list[tuple[Any, ...]],
                        climate: dict[str, Any] | None) -> dict[int, list[tuple[float, str, str]]]:
    """风向没有可信读数时，离住宅、学校、医院不足 1000 m 的空气污染源（05、09 册）。按完工期分组，近的在前。

    矿石和石油开采区按地块外框算进来（11 册：有地面和空气污染）。
    """
    mines = [(e["id"], e["phase"], "industry", False,
              (min(x for x, _ in e["polygon"]), min(z for _, z in e["polygon"]),
               max(x for x, _ in e["polygon"]), max(z for _, z in e["polygon"])))
             for e in plan.get("extractions", []) if e.get("type") in ("ore", "oil") and e.get("polygon")]
    found: dict[int, list[tuple[float, str, str]]] = defaultdict(list)
    for source in [*sources, *mines]:
        if source[2] not in audit_city_systems.AIR_KINDS or source[3]:
            continue
        for receptor in receptors:
            if receptor[2] == "water_intake":
                continue
            a, b = _rect_gap(source[4], receptor[4])
            distance = math.dist(a, b)
            if distance < audit_city_systems.WIND_UNKNOWN_BUFFER_M and (
                    climate is None or city_facts._local_wind(climate, *a) is None):
                found[max(source[1], receptor[1])].append((r1(distance), source[0], receptor[0]))
    return {no: sorted(rows) for no, rows in sorted(found.items())}


def wind_setbacks(plan: dict[str, Any], snapshot: dict[str, Any] | None = None) -> dict[int, list[tuple[float, str, str]]]:
    """不做整套校验，只算 _unknown_wind_pairs，会诊清单用。缺数据放不下的设施由 validate 报错，这里跳过。"""
    lots = [f for f in plan.get("facilities", []) if f["place"] not in ("stop", "interchange")]
    roads, sites = _roads_by_id(plan) if lots else {}, {}
    for facility in lots:
        try:
            sites[facility["id"]] = _site(plan, facility, roads)
        except (DataMissing, KeyError):
            continue
    return _unknown_wind_pairs(plan, *_pollution_ends(plan, sites), _confirmed_climate(snapshot))


def _check_pollution(plan: dict[str, Any], sites: dict[str, Site], snapshot: dict[str, Any], phase: int | None,
                     report: _Report, done: set[int] | frozenset[int] = frozenset()) -> None:
    """方案里的污染源对住宅、学校、医院和取水口的退界。判断交给体检，缓冲、下风向和取水口的数值只有那一份。

    设施按中心点（与体检的建筑坐标一致），分区框按最近的一点。
    """
    sources, receptors = _pollution_ends(plan, sites)
    pairs = []
    for source in sources:
        # 只是预筛：比体检最远可能用到的距离还宽。
        reach = max(2 * POLLUTION_BUFFER.get(source[2], 400.0), WATER_INTAKE_UPSTREAM_M)
        for receptor in receptors:
            a, b = _rect_gap(source[4], receptor[4])
            if math.dist(a, b) < reach:
                pairs.append((source, receptor, a, b))

    climate = _confirmed_climate(snapshot)
    found: dict[tuple[str, str, int], list[tuple[float, float, str, str]]] = defaultdict(list)
    for start in range(0, len(pairs), 200):  # 体检是源与受体全配对，分批并隔开，只有成对的那个会命中
        chunk = pairs[start:start + 200]
        data: dict[str, Any] = {"pollution": {"sources": []}, "receptors": []}
        for n, (source, receptor, a, b) in enumerate(chunk):
            x = n * PAIR_APART_M
            data["pollution"]["sources"].append(
                {"id": str(n), "x": x, "z": 0.0, "kind": source[2], "noise_only": source[3],
                 **({"downwind_deg": city_facts._local_wind(climate, *a)} if climate else {})})
            data["receptors"].append({"id": str(n), "x": x + b[0] - a[0], "z": b[1] - a[1], "kind": receptor[2],
                                      "intake_source": receptor[3]})
        for issue in audit_city_systems.audit(data, city_log=os.devnull)["issues"]:
            if issue["code"] not in ("POLLUTION_BUFFER_VIOLATION", "DOWNWIND_POLLUTION_RISK", "WATER_INTAKE_CONTAMINATION_RISK"):
                continue
            seen = issue["entities"]
            source, receptor, _, _ = chunk[int(seen["receptor"])]
            limit = seen.get("buffer_m") or seen.get("downwind_buffer_m") or audit_city_systems.WATER_INTAKE_BUFFER_M
            found[issue["severity"], issue["code"], max(source[1], receptor[1])].append(
                (seen["distance_m"], limit, source[0], receptor[0]))
    wind = "" if climate else "。风向没有对过表，按体检口径用保守缓冲"
    for (severity, code, at_phase), rows in sorted(found.items()):
        rows.sort()
        distance, limit, source, receptor = rows[0]
        add = _judge(report, phase, at_phase) if severity == "critical" else report.warn
        add(code, f"{len(rows)} 对污染源离受体太近，最近的是 {source} 对 {receptor}：{distance:.0f} m < {limit:.0f} m{wind}",
            [item for row in rows for item in row[2:]], at_phase, count=len(rows),
            pairs=[{"source": s, "receptor": t, "distance_m": d, "min_m": m} for d, m, s, t in rows[:20]])
    # 上面按类别分条；这里每期再合成一条要市长定的事，consultation.py 的清单用同一份算法。
    near = _unknown_wind_pairs(plan, sources, receptors, climate)
    if old := {no: near.pop(no) for no in sorted(near) if no in done}:  # 已开工或已过的期只汇总成一条
        (distance, source, receptor), count = min(row for rows in old.values() for row in rows), sum(map(len, old.values()))
        report.warn("WIND_SETBACK_UNCONFIRMED",
                    f"风向没有可信读数：已开工或已过的第 {'、'.join(map(str, old))} 期里，污染源与住宅、学校、医院最近 "
                    f"{distance:.0f} m（{source} 对 {receptor}），共 {count} 对不足 1000 m。要市长认可或读风向面板",
                    [source, receptor], count=count, nearest_m=distance, phases=list(old))
    for at_phase, rows in near.items():
        distance, source, receptor = rows[0]
        report.warn("WIND_SETBACK_UNCONFIRMED",
                    f"风向没有可信读数：污染源与住宅、学校、医院最近 {distance:.0f} m（{source} 对 {receptor}），"
                    f"共 {len(rows)} 对不足 1000 m。手册要求风向未知按 1000 m 退界，要市长认可或读风向面板",
                    [source, receptor], at_phase, count=len(rows), nearest_m=distance)


def _check_signal_spacing(graph: Any, pieces: list[Piece], report: _Report, lit: dict[Any, bool]) -> None:
    """次干路上相邻灯控路口过近。实测（searoc-accept-02，1.7.0f1）三条以上路相接且含中型或大型路的路口全装灯。

    两端之间全是主干路的不在这里报，路网体检按 400 m 查过了。
    """
    roads, new, split, _ = graph
    links: dict[Any, list[tuple[int, Any]]] = defaultdict(list)
    main: list[str] = []
    for k, road in enumerate(roads):
        main.append(norm_class(road.get("prefab")))
        if not road.get("partOfBuilding"):
            links[road["startNode"]].append((k, road["endNode"]))
            links[road["endNode"]].append((k, road["startNode"]))
    signals = {node for node, at in links.items()
               if len(at) >= 3 and any(main[k] in ("arterial", "collector") for k, _ in at)}
    # 方案写明了控制方式的节点按方案算。
    signals = (signals | {node for node, on in lit.items() if on and node in links}) - {node for node, on in lit.items() if not on}
    found: dict[int, list[tuple[float, set[str], Point]]] = defaultdict(list)
    seen: set[frozenset[int]] = set()
    for node in sorted(signals, key=str):
        for k, other in links[node]:
            path, length = [k], roads[k]["length"]
            while other not in signals and len(links[other]) == 2 and length < SIGNAL_SPACING_M:
                k, other = next(((j, n) for j, n in links[other] if j != path[-1]), (path[-1], node))
                if k == path[-1]:
                    break
                path.append(k)
                length += roads[k]["length"]
            if (other not in signals or other == node or length >= SIGNAL_SPACING_M or frozenset(path) in seen
                    or any(main[j] not in ("arterial", "collector") for j in path) or all(main[j] == "arterial" for j in path)):
                continue
            seen.add(frozenset(path))
            edges = [f"road:{_road_name(roads[j])}" for j in path]
            causes = {new[e] for e in edges if e in new} or set().union(*(split[e][1] for e in edges if e in split))
            if causes:
                found[max(pieces[i].phase for i in causes)].append(
                    (length, {pieces[i].source for i in causes}, _road_points(roads[path[0]])[0]))
    for phase, items in sorted(found.items()):
        shortest = min(length for length, _, _ in items)
        report.warn("SIGNAL_SPACING_LOW", f"第 {phase} 期有 {len(items)} 对次干路灯控路口相距不足 {SIGNAL_SPACING_M:.0f} m，"
                    f"最短 {shortest:.0f} m，车流会逐段卡灯。先把街区中间的次干路降成支路，"
                    "剩下的建成后设成不装灯、主路先行；不要为清掉警告切断道路，断头和绕行更伤路网", sorted(set().union(*(s for _, s, _ in items))), phase,
                    count=len(items), min_m=r1(shortest), at=[[r1(p[0]), r1(p[1])] for _, _, p in items[:10]])


# ------------------------------------------------------------------ 路口控制与进口加宽

@dataclass(frozen=True)
class _Arm:
    """接在一个节点上的一条道路腿。"""
    prefab: str
    bearing: float        # 离开路口的方位角
    enter: bool           # 车能从这条腿开进路口
    leave: bool           # 车能从这条腿开出去
    other: Any            # 另一端节点
    length: float
    edge: str
    piece: Piece | None   # 现有道路为 None


JunctionMap = tuple[dict[Any, Point], dict[Any, list[_Arm]]]  # (节点 → 坐标, 节点 → 腿)


def _junction_map(graph: Any, pieces: list[Piece], existing: list[dict[str, Any]]) -> JunctionMap:
    roads, new, split, _ = graph
    known = {f"road:{_road_name(road)}": road for road in existing}
    spots: dict[Any, Point] = {}
    arms: dict[Any, list[_Arm]] = defaultdict(list)
    for road in roads:
        edge = f"road:{_road_name(road)}"
        piece = pieces[new[edge]] if edge in new else None
        if piece:
            prefab, line = piece.prefab, piece.points
        else:
            whole = known[split[edge][0] if edge in split else edge]
            prefab, line = str(whole.get("prefab")), _road_points(whole)
        chord, oneway = _road_points(road), _is_oneway(prefab)
        for node, at, toward, other, starting in ((road["startNode"], chord[0], chord[-1], road["endNode"], True),
                                                  (road["endNode"], chord[-1], chord[0], road["startNode"], False)):
            want = toward[0] - at[0], toward[1] - at[1]
            # 走向取原线在这一头的切线；方向反了（很短的段两头都在吸附距离内）就退回弦向。
            u = max(_leaving(line, at), key=lambda v: v[0] * want[0] + v[1] * want[1], default=want)
            if u[0] * want[0] + u[1] * want[1] < 0:
                u = want
            spots.setdefault(node, at)
            arms[node].append(_Arm(prefab, _bearing(u), not oneway or not starting, not oneway or starting, other,
                                   float(road.get("length") or dist(chord[0], chord[-1])), edge, piece))
    return spots, arms


def _node_near(junctions: JunctionMap, at: Point) -> Any:
    """8 m 内的节点；上下层叠着时取腿最多的。没有返回 None。"""
    spots, arms = junctions
    near = [(-len(arms[node]), gap, n, node) for n, (node, p) in enumerate(spots.items()) if (gap := dist(p, at)) <= SNAP_M]
    return min(near)[3] if near else None


def _arm_at(arms: list[_Arm], bearing: float) -> _Arm | None:
    best = min(arms, key=lambda arm: _off(arm.bearing, bearing), default=None)
    return best if best and _off(best.bearing, bearing) <= APPROACH_DEG else None


def _walk(junctions: JunctionMap, arm: _Arm) -> tuple[float, Any]:
    """从这条腿往外走到下一个不是只接两段路的节点：(总长, 那个节点)。"""
    arms = junctions[1]
    total, edge, node, seen = arm.length, arm.edge, arm.other, {arm.edge}
    while len(arms[node]) == 2:
        onward = next((a for a in arms[node] if a.edge != edge), None)
        if onward is None or onward.edge in seen:
            break
        total, edge, node = total + onward.length, onward.edge, onward.other
        seen.add(edge)
    return total, node


# 游戏 NetUtils.IsTurn：偏离直行约 21 度以上就算转向（含缓转），左右禁转管得到。桥的 JunctionRules 用同一阈值。
GAME_STRAIGHT_DEG = 21.0


def _turn_kind(entry: _Arm, out: _Arm, straight_deg: float = 45) -> str:
    """从 entry 开进来、拐上 out 是直行、左转还是右转。"""
    turn = (out.bearing - entry.bearing) % 360 - 180
    return "straight" if abs(turn) <= straight_deg else "right" if turn > 0 else "left"


def _signal_overrides(plan: dict[str, Any], junctions: JunctionMap) -> dict[Any, bool]:
    """方案写明控制方式的节点 → 是否红绿灯；同一节点取分期最晚的一条，default 按游戏缺省。"""
    out: dict[Any, bool] = {}
    for item in sorted(plan.get("junctions") or [], key=lambda j: j["phase"]):
        if item.get("mode") and (node := _node_near(junctions, _xz(item["at"]))) is not None:
            if item["mode"] == "default":
                out.pop(node, None)
            else:
                out[node] = item["mode"] == "lights"
    return out


def _check_junctions(plan: dict[str, Any], full: JunctionMap, graph_at: Any, phase: int | None, report: _Report) -> None:
    entries = sorted(plan.get("junctions") or [], key=lambda j: j["phase"])
    if not entries:
        return
    nodes = {item["id"]: _node_near(full, _xz(item["at"])) for item in entries}
    widens = [(w["phase"], _node_near(full, _xz(w["at"]))) for w in plan.get("widens") or []]
    taken: dict[tuple[int, Any], str] = {}
    # 节点 → [(进口方位角, 禁转)]。桥只改点名的进口，前面分期的禁令一直有效。
    history: dict[Any, list[tuple[float, set[str]]]] = defaultdict(list)
    for item in entries:
        name, no, whole, ids = item["id"], item["phase"], nodes[item["id"]], [item["id"]]
        bad = _judge(report, phase, no)
        if whole is None:
            bad("JUNCTION_NOT_FOUND", f"{name} 的 at 处 {SNAP_M:.0f} m 内没有道路节点", ids, no)
            continue
        now = graph_at(no)
        node = _node_near(now, _xz(item["at"]))
        arms = now[1][node] if node is not None else []
        if len(full[1][whole]) < 3:
            bad("JUNCTION_TOO_FEW_LEGS", f"{name} 处只有 {len(full[1][whole])} 条腿，不是路口；桥只收三条腿以上", ids, no)
            continue
        if len(arms) < 3:
            bad("JUNCTION_PHASE_EARLY", f"{name} 排在第 {no} 期，到那时这里只有 {len(arms)} 条腿，改到接齐以后的分期", ids, no)
            continue
        if (no, whole) in taken:
            bad("JUNCTION_DUPLICATE", f"{name} 与 {taken[no, whole]} 在同一期控制同一个路口，合成一条", [taken[no, whole], name], no)
        taken[no, whole] = name
        if item.get("mode") in ("lights", "stop") and any(_is_expressway(a.prefab) or _is_ramp(a.prefab) for a in arms):
            bad("JUNCTION_BAD_ROAD", f"{name} 有快速路或匝道接入，不能设红绿灯或停车让行", ids, no)

        given: list[_Arm] = []  # 本条写了禁转的进口
        for spec in item.get("approaches") or []:
            arm = _arm_at(arms, spec["bearing"])
            if arm is None:
                later = _arm_at(full[1][whole], spec["bearing"])
                bad("JUNCTION_PHASE_EARLY" if later else "APPROACH_NOT_FOUND",
                    f"{name} 的方位角 {spec['bearing']:g} 处" + ("那条路排在更晚的分期" if later else "没有进口腿"), ids, no)
                continue
            if spec.get("ban") is None:  # 只改斑马线的沿用前面的禁转
                continue
            ban = set(spec["ban"])
            history[whole] = [(bearing, old) for bearing, old in history[whole] if _arm_at(arms, bearing) is not arm]
            if not ban:  # [] 是解除
                continue
            history[whole].append((arm.bearing, ban))
            given.append(arm)
        banned = {id(arm): ban for bearing, ban in history[whole] if (arm := _arm_at(arms, bearing))}
        for arm in given:
            ban = banned.get(id(arm))
            if ban is None:
                continue
            exits = [out for out in arms if out is not arm and out.leave] if arm.enter else []
            moves = {_turn_kind(arm, out) for out in exits}
            game = {_turn_kind(arm, out, GAME_STRAIGHT_DEG) for out in exits}
            if ban - game:
                report.warn("BAN_NO_EFFECT", f"{name} 方位角 {arm.bearing:.0f} 的进口本来就没有 {'、'.join(sorted(ban - game))} 转向", ids, no)
            if moves and not moves - ban:
                bad("BAN_ALL_MOVES", f"{name} 方位角 {arm.bearing:.0f} 的进口禁转后哪个方向都去不了", ids, no)
            elif game and not game - ban:  # 只按游戏口径才全禁的先警告，老方案不因此从 0 错误变成有错误
                report.warn("BAN_ALL_MOVES", f"{name} 方位角 {arm.bearing:.0f} 的进口禁转后，按游戏口径（偏直行约 21 度以上算转向）哪个方向都去不了", ids, no)
        for out in arms:
            entering = [a for a in arms if a is not out and a.enter]
            if not (out.leave and entering):
                continue
            if all(_turn_kind(a, out) in banned.get(id(a), ()) for a in entering):
                bad("BAN_EXIT_CUT", f"{name} 禁转后没有任何进口能开进方位角 {out.bearing:.0f} 的那条路", ids, no)
            elif all(_turn_kind(a, out, GAME_STRAIGHT_DEG) in banned.get(id(a), ()) for a in entering):
                report.warn("BAN_EXIT_CUT", f"{name} 禁转后，按游戏口径没有任何进口能开进方位角 {out.bearing:.0f} 的那条路", ids, no)

        later = {a.piece.phase for a in full[1][whole] if a.piece and a.piece.phase > no} \
            | {p for p, at_node in widens if p > no and at_node == whole}
        rewritten = [j["phase"] for j in entries if nodes[j["id"]] == whole]
        missed = sorted(p for p in later if not any(r >= p for r in rewritten))
        if missed:
            report.warn("JUNCTION_CHANGED_LATER", f"{name} 之后第 {'、'.join(map(str, missed))} 期又在这个路口接路或换进口段，"
                        "原有的控制和禁转可能丢失，须在那一期重写本条", ids, no)


def _road_width(plan: dict[str, Any], facts: dict[str, float], prefab: str) -> float | None:
    """预制件宽度：方案里的 prefabs，其次快照 city_facts.roadTypes，再次按原版名字。认不出返回 None。"""
    try:
        return _prefab_number(plan, prefab, "network", "width")
    except DataMissing:
        name = prefab.casefold()
        return facts.get(name) or next((w for key, w in (("small road", 16.0), ("medium road", 24.0), ("large road", 32.0))
                                        if key in name), None)


def _fact_widths(snapshot: dict[str, Any]) -> dict[str, float]:
    return {str(row.get("prefab")).casefold(): float(row["widthMeters"])
            for row in city_facts.sections(snapshot).get("roadTypes", {}).get("types") or [] if _is_num(row.get("widthMeters"))}


def _check_widens(plan: dict[str, Any], widened: dict[str, dict[str, Any]], full: JunctionMap, graph_at: Any,
                  snapshot: dict[str, Any], existing: list[dict[str, Any]], terrain: dict[str, Any] | None,
                  phase: int | None, report: _Report) -> None:
    widens = plan.get("widens") or []
    if not widens:
        return
    if city_facts.sections(snapshot).get("settings", {}).get("leftHandTraffic") is True:
        report.error("WIDEN_LEFT_HAND", "本城是左侧通行；不对称道路哪一侧车道多只按右侧通行核实过，加宽不支持",
                     [w["id"] for w in widens])
        return
    facts = _fact_widths(snapshot)
    taken: list[dict[str, Any]] = []
    for item in sorted(widens, key=lambda w: w["phase"]):
        name, no, prefab, length, ids = item["id"], item["phase"], item["prefab"], float(item["length"]), [item["id"]]
        bad = _judge(report, phase, no)
        info, now = widened[name], graph_at(no)
        node = _node_near(now, _xz(item["at"]))
        arm = None if node is None else _arm_at(now[1][node], float(item["bearing"]))
        if arm is None:
            bad("WIDEN_NO_APPROACH", f"{name} 的 at、bearing 处到第 {no} 期没有进口腿", ids, no)
            continue
        if len(now[1][node]) < 3:
            bad("WIDEN_NO_JUNCTION", f"{name} 的 at 处到第 {no} 期只有 {len(now[1][node])} 条腿，不是路口，没有要分的转向", ids, no)
        standing = _laid_otherwise(info.get("parts") or [], prefab, existing, terrain)
        if standing:
            bad("WIDEN_ALREADY_BUILT", f"{name} 的进口段现场已经修着 {standing}，与那条路同期的加宽只会在上面再建一段；"
                                       "改到比那条路更晚的分期，按整段替换做", ids, no)
        original, spec = info["original"] or arm.prefab, ASYM.get(prefab)
        width = _road_width(plan, facts, original)
        why = (f"{prefab} 不是可用的不对称道路（{'、'.join(ASYM)}）" if spec is None
               else f"原路 {original} 是单行、快速路或步行路，不能这样加宽"
               if _is_oneway(original) or _is_expressway(original) or _is_ramp(original) or "pedestrian" in original.casefold()
               else f"{prefab} 宽 {spec[2]:g} m，原路 {original} " + (f"宽 {width:g} m" if width else "读不到宽度") + "，只能换同宽的"
               if width != spec[2]
               else f"{prefab} 顺向 {spec[0]} 车道，不比原路每向 {LANES_PER_SIDE[width]} 车道多" if spec[0] <= LANES_PER_SIDE[width] else None)
        if why:
            bad("WIDEN_PREFAB", f"{name}：{why}", ids, no)
            continue
        if not info["new"] and prefab not in plan.get("prefabs", {}):
            report.error("DATA_MISSING", f"缺 prefabs[{prefab}]；请把 cs2_prefab_info 的响应填入方案的 prefabs", ids,
                         field=f"prefabs[{prefab}]")
        if length % CELL_M or length < WIDEN_MIN_M:
            bad("WIDEN_LENGTH", f"{name}.length 须是 {CELL_M:.0f} 的倍数且不小于 {WIDEN_MIN_M:.0f}，现为 {length:g}", ids, no)
        total, far = _walk(now, arm)
        chain = min(total, info["chain"]) if info["new"] else total
        actual = info["length"] if info["new"] else arm.length  # 整段替换只换紧挨路口那一段
        if length > chain + 0.5:
            # 按全部分期走还能往前，说明链停在只接两段路的地方，不是路口。
            entry = _arm_at(full[1][_node_near(full, _xz(item["at"]))], float(item["bearing"]))
            reach = ("进口链到分期或预制件不同的 link 为止、加宽跨不过去，最长" if info["new"] and chain < _walk(full, entry)[0] - 0.5
                     else "进口到下一个路口只有")
            bad("WIDEN_TOO_LONG", f"{name} 要加宽 {length:g} m，{reach} {chain:.0f} m", ids, no)
        else:
            cls = norm_class(original)
            crossing = any(a is not arm and 45 <= _off(a.bearing, arm.bearing) <= 135 and norm_class(a.prefab) == "arterial"
                           for a in now[1][node])
            need = WIDEN_LENGTH_M.get(cls, (0.0, 0.0))[crossing]
            if actual < need - 0.5:
                report.warn("WIDEN_SHORT", f"{name} 实际加宽 {actual:.0f} m，{CLASS_CN[cls]}进口宜不小于 {need:.0f} m", ids, no,
                            actual_m=r1(actual))
        if not info["new"]:
            report.warn("WIDEN_WHOLE_SEGMENT", f"{name} 是改造已有道路，只能整段替换：实际加宽 {actual:.0f} m，"
                        "这一段原有的路内停车等会一并换掉", ids, no, actual_m=r1(actual))
        if spec[1] < LANES_PER_SIDE[width]:
            report.warn("WIDEN_EXIT_NARROWER", f"{name} 的 {prefab} 出口方向只有 {spec[1]} 车道，原路是 {LANES_PER_SIDE[width]} 车道",
                        ids, no)

        here = {"id": name, "start": now[0][node], "end": now[0][far], "bearing": arm.bearing, "chain": chain, "used": actual,
                "new": info["new"], "whole": actual >= chain - 0.5}
        for other in taken:
            twice = dist(other["start"], here["start"]) <= SNAP_M and _off(other["bearing"], here["bearing"]) <= APPROACH_DEG
            facing = dist(other["start"], here["end"]) <= SNAP_M and dist(other["end"], here["start"]) <= SNAP_M
            left = min(other["chain"], here["chain"]) - other["used"] - here["used"]
            same_segment = not (other["new"] or here["new"]) and (other["whole"] or here["whole"])
            if twice or facing and (same_segment or left < -0.5 or 0.5 < left < WIDEN_MIN_M):
                bad("WIDEN_OVERLAP", f"{name} 与 {other['id']} " + ("加宽同一个进口" if twice else "落在同一现状路段" if same_segment
                    else f"从两头加宽同一段路，中间{'重叠' if left < 0 else f'只剩 {left:.0f} m'}"), [other["id"], name], no)
        taken.append(here)


def _laid_otherwise(parts: list[Piece], prefab: str, existing: list[dict[str, Any]], terrain: dict[str, Any] | None) -> str | None:
    """同期新画的进口段位置上，现场已经有别的预制件的路时返回它的名字。两端附近会碰到相接的路，不看。"""
    for part in parts:
        line = part.points
        for p, f in _samples(line, SNAP_M):
            if min(dist(p, line[0]), dist(p, line[-1])) < SNAP_M:
                continue
            u, deck = _heading(line, f), _deck(terrain, part, f, p)
            for road in existing:
                if str(road.get("prefab")).casefold() == prefab.casefold():
                    continue
                points = _road_points(road)
                gap, at = _nearest(points, p)
                v = _heading(points, at)
                if gap > BUILT_OFFSET_M or abs(u[0] * v[0] + u[1] * v[1]) < PARALLEL_COS:
                    continue
                y = _road_height(road, at)
                if deck is None or y is None or abs(y - deck) < LEVEL_GAP_M + _relief(terrain, p):
                    return str(road.get("prefab"))
    return None


def _check_unwidened(plan: dict[str, Any], pieces: list[Piece], full: JunctionMap, by_node: dict[str, set[int]],
                     lit: dict[Any, bool], snapshot: dict[str, Any], phase: int | None, report: _Report) -> None:
    """四车道以上道路相交又设灯、进口道没有加宽的路口；只看还有未建方案路段的，合并成一条警告。"""
    facts = _fact_widths(snapshot)
    spots, arms = full
    widens = [(_node_near(full, _xz(w["at"])), float(w["bearing"])) for w in plan.get("widens") or []]

    def wide(arm: _Arm) -> bool:
        name = arm.prefab.casefold()
        return (_road_width(plan, facts, arm.prefab) or 0) >= 24 and not (
            _is_expressway(name) or _is_ramp(name) or "pedestrian" in name or "path" in name)

    found: list[tuple[Point, set[str]]] = []
    for node, at_node in arms.items():
        members = by_node.get(f"n{node}")
        if not members or len(at_node) < 3 or lit.get(node) is False or (
                phase is not None and max(pieces[i].phase for i in members) < phase):
            continue
        big = [arm for arm in at_node if wide(arm)]
        if len(big) >= 3 and any(arm.enter and arm.leave and arm.prefab not in ASYM
                                 and not any(n == node and _off(b, arm.bearing) <= APPROACH_DEG for n, b in widens) for arm in big):
            found.append((spots[node], {pieces[i].source for i in members}))
    if found:
        report.warn("APPROACH_NOT_WIDENED", f"有 {len(found)} 个四车道以上道路相交的灯控路口，进口道没有加宽出转向车道（见 15 册 §2.2）",
                    sorted(set().union(*(ids for _, ids in found))), count=len(found),
                    at=[[r1(p[0]), r1(p[1])] for p, _ in found[:10]])


# ------------------------------------------------------------------ 道路压占、分区可用面积与断头路

def _is_critical(prefab: Any) -> bool:
    return any(word in str(prefab).casefold() for word in CRITICAL_WORDS)


def _half_width(plan: dict[str, Any], prefab: Any) -> float:
    try:
        return _prefab_number(plan, prefab, "network", "width") / 2
    except DataMissing:
        return CELL_M  # 现有道路的宽度不在方案里，按 16 m 宽估算


def _segment_gap(box: Box, a: Point, b: Point) -> float:
    """线段到占地框的距离，相交为 0。"""
    (x, z), (ux, uz), wide, deep = box
    p, q = (((px - x) * ux + (pz - z) * uz, (pz - z) * ux - (px - x) * uz) for px, pz in (a, b))
    if _hits_rect(p, q, (-wide, -deep, wide, deep)):
        return 0.0
    ends = [math.hypot(max(0.0, abs(u) - wide), max(0.0, abs(v) - deep)) for u, v in (p, q)]
    return min(ends + [_nearest([p, q], (i * wide, j * deep))[0] for i in (-1, 1) for j in (-1, 1)])


def _check_road_press(plan: dict[str, Any], pieces: list[Piece], roads: dict[str, Any], sites: dict[str, Site],
                      existing: list[dict[str, Any]], terrain: dict[str, Any] | None, built_roads: dict[int, set[int]],
                      built_sites: dict[str, dict[str, Any]], others: list[dict[str, Any]] | None, pressed: set[tuple[str, str]],
                      phase: int | None, report: _Report) -> None:
    """还没建的道路、步道路面压到现有建筑，或方案里还没建的设施占地。抬升或下沉满一层的部分不算。"""
    nearby, joined, half = _Nearby(), _Nearby(), {}
    for i, piece in enumerate(pieces):
        if piece.net not in ("road", "path"):
            continue
        if piece.net == "road":
            joined.add((i, None), piece.points)
        if i not in built_roads and (phase is None or piece.phase >= phase):
            nearby.add(i, piece.points)
            half[i] = _half_width(plan, piece.prefab)
    if not half:
        return
    widest = max(half.values())
    twins = {k for i, found in built_roads.items() if pieces[i].net == "road" for k in found}  # 就是方案路段自己
    for k, road in enumerate(existing):
        if k not in twins:
            joined.add((None, k), _road_points(road))

    def closed_ends(i: int) -> list[tuple[Point, Point]]:
        """修这一段时端头外侧已有别的路面的端：(端点, 向外的单位向量)。"""
        piece, out = pieces[i], []
        for side, end, elev, inner in ((0.0, piece.path[0], piece.e1, piece.points[1]),
                                       (1.0, piece.path[2], piece.e2, piece.points[-2])):
            size = dist(end, inner)
            if not size:
                continue
            ux, uz = (end[0] - inner[0]) / size, (end[1] - inner[1]) / size
            turns: list[float] = []  # 同层道路从这个端点接出去的方向，相对向外方向的夹角，两侧异号
            for (j, k), _, at in joined.close(end):
                if j is None:
                    gap, limit = _apart(terrain, existing[k], at, end, piece, side)
                    if gap >= limit:
                        continue
                    points = _road_points(existing[k])
                elif (j != i and (j in built_roads or pieces[j].phase <= piece.phase)
                        and abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M):
                    points = pieces[j].points
                else:
                    continue
                turns += [math.degrees(math.atan2(ux * vz - uz * vx, ux * vx + uz * vz)) for vx, vz in _leaving(points, end)]
            left, right = [t for t in turns if t > 0], [t for t in turns if t < 0]
            if any(abs(t) <= KINK_DEG for t in turns) or left and right and min(left) - max(right) <= 180 + KINK_DEG:
                out.append((end, (ux, uz)))
        return out

    closed = {i: closed_ends(i) for i in half}
    path_ends = plan_footpath.dead_ends(pieces)
    # 沿路设施与它所挂的路由放置公式保证贴边；挂在重合网格边上时，实际挨着的是替它的那条路。
    hung = {f["id"]: {f["link"], road_beside(roads, f)[0]} for f in plan.get("facilities", [])
            if f["id"] in sites and f["place"] in ("roadside", "stop")}

    def hits(box: Box, own: set[str], prefab: Any) -> dict[tuple[str, int], float]:
        """(道路, 分期) → 压进占地框的米数（半宽减中线到框的距离）。"""
        found: dict[tuple[str, int], float] = {}
        corners = _corners(box)
        for i, _, _ in nearby.within(box[0], math.hypot(box[2], box[3]) + widest):
            piece = pieces[i]
            if piece.base in own:
                continue
            doors = plan_footpath.station_doors(path_ends, prefab, box) if piece.net == "path" else []
            marks = list(_samples(piece.points, 16.0))
            # 整个占地都在某个有别的路面盖住的端点外侧时，靠近那一端的小段不算。
            beyond = [end for end, (ux, uz) in closed[i]
                      if all((x - end[0]) * ux + (z - end[1]) * uz > 0 for x, z in corners)]
            for (a, fa), (b, fb) in zip(marks, marks[1:]):
                if abs(piece.elevation((fa + fb) / 2)) >= LEVEL_GAP_M or any(
                        min(dist(a, end), dist(b, end)) < END_REACH_M for end in beyond) or any(
                        min(dist(a, end), dist(b, end)) < SNAP_M for end in doors):
                    continue
                depth = half[i] - _segment_gap(box, a, b)
                key = piece.source, piece.phase
                if depth > max(ROAD_PRESS_TOLERANCE_M, found.get(key, 0.0)):
                    found[key] = depth
        return found

    def tell(code: str, field: str, what: str, advice: str, found: dict[tuple[str, int], list[dict[str, Any]]]) -> None:
        for (source, no), rows in sorted(found.items(), key=lambda item: (item[0][1], item[0][0])):
            rows.sort(key=lambda row: (not row["critical"], -row["depth_m"]))
            critical = sum(row["critical"] for row in rows)
            names = "、".join(f"{row['prefab']}({row['at'][0]:.0f}, {row['at'][1]:.0f}) {row['depth_m']:.0f} m" for row in rows[:4])
            report.warn(code, f"第 {no} 期 {source} 的路面压到{what} {len(rows)} 处" + (f"（其中关键设施 {critical} 处）" if critical else "")
                        + f"：{names}。{advice}", [source, *(row["id"] for row in rows if "id" in row)], no, count=len(rows),
                        **{field: rows[:30]})

    built_ids = {id(item): facility for facility, item in built_sites.items()}
    found: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for item in [*(others or []), *built_sites.values()]:
        if str(item.get("prefab")).casefold().startswith(SCENERY_PREFIX):
            continue  # 遗迹另由 _check_scenery 查
        lot, position = item.get("lotMeters") or {}, item["position"]
        wide, deep = (lot.get("width"), lot.get("depth"))
        if not (_is_num(wide) and _is_num(deep)):
            wide = deep = 0.0  # 缺占地尺寸的按中心点量
        at = position["x"], position["z"]
        box = _box(at, float(item.get("facingDegrees") or 0), wide, deep)
        grown = is_growable(item.get("prefab"), item.get("kind"))
        for key, depth in hits(box, hung.get(built_ids.get(id(item)), set()), item.get("prefab")).items():
            if grown:
                report.raze(item, key[1])
                continue
            found[key].append({"prefab": item.get("prefab"), "at": [r1(at[0]), r1(at[1])], "depth_m": r1(depth),
                               "critical": _is_critical(item.get("prefab"))})
    tell("ROAD_ON_BUILDING", "buildings", "现有设施", "改线或挪节点让开；让不开就在方案说明里写明要拆哪几座，关键设施拆了要重放", found)

    found = defaultdict(list)
    for f in plan.get("facilities", []):
        # 立交占地是外接矩形，道路本来就要接进去。
        if f["id"] not in sites or f["id"] in built_sites or f["place"] in ("stop", "interchange"):
            continue
        site = sites[f["id"]]
        for (source, no), depth in hits(_lot_box(f, site), hung.get(f["id"], set()), f["prefab"]).items():
            if (f["id"], source) not in pressed:
                found[source, no].append({"id": f["id"], "prefab": f["prefab"], "at": [r1(site.at[0]), r1(site.at[1])],
                                          "depth_m": r1(depth), "facility_phase": f["phase"],
                                          "critical": f["service"] in UTILITY_SERVICES or _is_critical(f["prefab"])})
    tell("ROAD_ON_FACILITY", "facilities", "方案设施占地", "改线，或挪设施让开", found)


def _leaving(points: list[Point], end: Point) -> list[Point]:
    """从 end 沿这条折线能走出去的单位向量：端点接上来的给一个，中途穿过的给两个。"""
    if dist(end, points[0]) < SNAP_M:
        steps = [(points[0], points[1])]
    elif dist(end, points[-1]) < SNAP_M:
        steps = [(points[-1], points[-2])]
    else:
        a, b = min(zip(points, points[1:]), key=lambda ab: _nearest(list(ab), end)[0])
        steps = [(a, b), (b, a)]
    return [((b[0] - a[0]) / size, (b[1] - a[1]) / size) for a, b in steps if (size := dist(a, b))]


def _serves_lots(prefab: Any) -> bool:
    """这种路两侧能不能划出地块：快速路、匝道和桥梁不能。"""
    name = str(prefab).lower()
    return not (_is_expressway(prefab) or _is_ramp(prefab) or "bridge" in name or "桥" in name)


def _reach_span(a: Point, b: Point, reach: float, z: float) -> tuple[float, float] | None:
    """纬线 z 上离线段 ab 不超过 reach 的 x 范围。"""
    low, high = math.inf, -math.inf
    for x, pz in (a, b):
        if abs(z - pz) <= reach:
            half = math.sqrt(reach * reach - (z - pz) ** 2)
            low, high = min(low, x - half), max(high, x + half)
    size = dist(a, b)
    if size:
        ux, uz, dz = (b[0] - a[0]) / size, (b[1] - a[1]) / size, z - a[1]
        left, right = -math.inf, math.inf
        # 垂足落在线段上（0 ≤ 沿线距离 ≤ 长度），且垂距不超过 reach；两个条件对 x 都是一次式。
        for k, c, lo, hi in ((ux, dz * uz, 0.0, size), (-uz, dz * ux, -reach, reach)):
            if abs(k) < 1e-12:
                if not lo <= c <= hi:
                    break
                continue
            ends = sorted(((lo - c) / k, (hi - c) / k))
            left, right = max(left, ends[0]), min(right, ends[1])
        else:
            if left <= right:
                low, high = min(low, a[0] + left), max(high, a[0] + right)
    return (low, high) if low <= high else None


@dataclass(frozen=True)
class _Cover:
    """一个分区框的面积，公顷。usable = 名义面积里离路不远、又没被更早的框占掉的部分。"""
    ha: float
    off_road: float
    overlap: float  # 与更早的框（含同期排在前面的）重叠的部分
    usable: float


def _covered_m2(frame: tuple[float, float, float, float], others: list[tuple[float, float, float, float]]) -> float:
    """frame 里被 others 盖住的面积；几个框叠在同一处只算一次。"""
    x0, z0, x1, z1 = frame
    cuts = [(max(x0, a0), max(z0, b0), min(x1, a1), min(z1, b1)) for a0, b0, a1, b1 in others
            if a0 < x1 and a1 > x0 and b0 < z1 and b1 > z0]
    marks = sorted({x for cut in cuts for x in (cut[0], cut[2])})
    total = 0.0
    for a, b in zip(marks, marks[1:]):
        top = -math.inf
        for low, high in sorted((cut[1], cut[3]) for cut in cuts if cut[0] <= a and cut[2] >= b):
            total += (b - a) * max(0.0, high - max(low, top))
            top = max(top, high)
    return total


def _zone_cover(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]],
                built: dict[int, set[int]]) -> dict[str, _Cover]:
    """按 8 m 格统计每个分区框。格心离可划区道路（同期及更早）路边不超过 ZONE_DEPTH_M 才算能用。"""
    # 已按方案建成的路用方案里的那份，它带着抬升。
    twins = {k for i, roads in built.items() if pieces[i].net == "road" for k in roads}
    lines = [(0, _road_points(road), road.get("prefab")) for k, road in enumerate(existing)
             if k not in twins and not road.get("partOfBuilding")]
    for p in pieces:
        if p.net != "road" or p.road_class == "expressway":
            continue
        if max(abs(p.e1), abs(p.e2)) < ELEVATION_LIMIT_M:
            lines.append((p.phase, p.points, p.prefab))
        else:  # 只去掉离地够高或够深的部分，接坡的地面段照样临街
            marks = list(_samples(p.points, CELL_M))
            lines += [(p.phase, [a, b], p.prefab) for (a, fa), (b, fb) in zip(marks, marks[1:])
                      if abs(p.elevation((fa + fb) / 2)) < ELEVATION_LIMIT_M]
    served_by = []
    for no, points, prefab in lines:
        if _serves_lots(prefab):
            served_by.append((no, points, _half_width(plan, prefab) + ZONE_DEPTH_M, _bbox(points)))

    def cells(low: float, high: float) -> tuple[int, int]:
        """格心落在 [low, high) 里的格号范围，右端不含。"""
        return math.ceil(low / CELL_M - 0.5), math.ceil(high / CELL_M - 0.5)

    def bits(first: int, stop: int) -> int:
        return ((1 << (stop - first)) - 1) << (first + 4096) if stop > first else 0

    earlier: list[tuple[float, float, float, float]] = []
    claimed: dict[int, int] = defaultdict(int)  # 行号 → 更早的框能用掉的格
    out: dict[str, _Cover] = {}
    for zone in sorted(plan.get("zones", []), key=lambda z: z["phase"]):
        x0, z0, x1, z1 = _rect(zone["rect"])
        (i0, i1), (j0, j1) = cells(x0, x1), cells(z0, z1)
        full, total = bits(i0, i1), (i1 - i0) * (j1 - j0)
        segments = [(a, b, reach) for no, points, reach, box in served_by
                    if no <= zone["phase"] and box[0] - reach < x1 and box[2] + reach > x0
                    and box[1] - reach < z1 and box[3] + reach > z0
                    for a, b in zip(points, points[1:])
                    if min(a[1], b[1]) - reach < z1 and max(a[1], b[1]) + reach > z0
                    and min(a[0], b[0]) - reach < x1 and max(a[0], b[0]) + reach > x0]
        off = usable = 0
        for j in range(j0, j1):
            z, served = (j + 0.5) * CELL_M, 0
            for a, b, reach in segments:
                span = _reach_span(a, b, reach, z)
                if span:
                    served |= bits(max(i0, math.ceil(span[0] / CELL_M - 0.5)), min(i1, math.floor(span[1] / CELL_M - 0.5) + 1))
            off += (full & ~served).bit_count()
            usable += (served & ~claimed[j]).bit_count()
            claimed[j] |= served
        ha = (x1 - x0) * (z1 - z0) / 10000
        share = ha / total if total > 0 else 0.0
        out[zone["id"]] = _Cover(ha, off * share, _covered_m2((x0, z0, x1, z1), earlier) / 10000,
                                 usable * share if total > 0 else ha)
        earlier.append((x0, z0, x1, z1))
    return out


def _check_zone_cover(plan: dict[str, Any], cover: dict[str, _Cover], phase: int | None, report: _Report) -> None:
    zones = sorted(plan.get("zones", []), key=lambda z: z["phase"])
    for no in sorted({z["phase"] for z in zones}):
        if phase is not None and no < phase:
            continue
        mine = [z for z in zones if z["phase"] == no]
        ha, off, overlap = (sum(getattr(cover[z["id"]], field) for z in mine) for field in ("ha", "off_road", "overlap"))
        if off >= ZONE_OFF_ROAD_MIN_HA:
            worst = sorted(mine, key=lambda z: -cover[z["id"]].off_road)[:5]
            report.warn("ZONE_OFF_ROAD", f"第 {no} 期分区框 {ha:.1f} 公顷里有 {off:.1f} 公顷（{off / ha:.0%}）离同期及更早的可划区道路"
                        f"路边超过 {ZONE_DEPTH_M:.0f} m，划了也长不出房，估算已扣除；给这些框补一条街，或把框收到路边 "
                        f"{ZONE_DEPTH_M:.0f} m 以内。最差的是 {'、'.join(z['id'] for z in worst[:3])}", [z["id"] for z in worst], no,
                        zone_ha=round(ha, 2), off_road_ha=round(off, 2),
                        worst=[{"id": z["id"], "rect": list(_rect(z["rect"])), "zone_ha": round(cover[z["id"]].ha, 2),
                                "off_road_ha": round(cover[z["id"]].off_road, 2)} for z in worst])
        if overlap >= ZONE_OVERLAP_MIN_HA:
            pairs = []
            for later in mine:
                x0, z0, x1, z1 = _rect(later["rect"])
                for earlier in zones[:zones.index(later)]:
                    a0, b0, a1, b1 = _rect(earlier["rect"])
                    wide, deep = min(x1, a1) - max(x0, a0), min(z1, b1) - max(z0, b0)
                    if wide > 0 and deep > 0:
                        pairs.append((wide * deep / 10000, later["id"], earlier["id"], earlier["phase"]))
            pairs.sort(key=lambda pair: (-pair[0], pair[1], pair[2]))
            report.warn("ZONE_OVERLAP", f"第 {no} 期分区框有 {overlap:.1f} 公顷与同期或更早的框重叠，面积重复计（估算只算一次，"
                        "算给先建的框）；从后建的框里裁掉重叠部分，或删掉不再划的旧框。最大的是 "
                        + "、".join(f"{a} 对第 {p} 期 {b} {s:.2f} 公顷" for s, a, b, p in pairs[:3]),
                        [i for _, a, b, _ in pairs[:10] for i in (a, b)], no, overlap_ha=round(overlap, 2), pairs=len(pairs),
                        overlaps=[{"zones": [a, b], "earlier_phase": p, "ha": round(s, 2)} for s, a, b, p in pairs[:10]])


def _check_dead_ends(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], snapshot: dict[str, Any],
                     sites: dict[str, Site], terrain: dict[str, Any] | None, built: dict[int, set[int]],
                     stats: list[dict[str, Any]], phase: int | None, report: _Report) -> None:
    """方案里主干路、次干路的路端，到哪一期才接上别的路。逐期清单写进 stats[].dead_ends。
    只接着步行街不算接上：它只通步行和服务、配送等车辆（03 册 §4.3）。"""
    planned, present = _Nearby(), _Nearby()
    for i, piece in enumerate(pieces):
        if piece.net == "road" and "pedestrian" not in piece.prefab.lower():
            planned.add(i, piece.points)
    twins = {k for i, roads in built.items() if pieces[i].net == "road" for k in roads}  # 就是方案路段自己
    for k, road in enumerate(existing):
        if k not in twins and "pedestrian" not in str(road.get("prefab") or "").lower():
            present.add(k, _road_points(road))
    gates = [(i["position"]["x"], i["position"]["z"]) for i in (snapshot.get("outside_connections") or {}).get("items") or []
             if "Road" in (i.get("types") or [])]
    gates += [(float(n["x"]), float(n["z"])) for n in plan.get("nodes", []) if n.get("gateway")]
    hubs = [(f["phase"], sites[f["id"]], _hub_ends(plan, f, sites[f["id"]])) for f in plan.get("facilities", [])
            if f["place"] == "interchange" and f["id"] in sites]

    ends: list[tuple[int, Point, float]] = []  # (路段序号, 路端, 接通的分期)
    for i, piece in enumerate(pieces):
        if (piece.net != "road" or piece.road_class not in DEAD_END_CLASSES or _is_ramp(piece.prefab)
                or _is_expressway(piece.prefab)):
            continue
        for side, end, elev in ((0.0, piece.path[0], piece.e1), (1.0, piece.path[2], piece.e2)):
            if any(dist(end, gate) < SNAP_M for gate in gates):
                continue
            joins = [pieces[j].phase for j, _, at in planned.close(end)
                     if j != i and abs(pieces[j].elevation(at) - elev) < LEVEL_GAP_M]
            joins += [0 for k, _, at in present.close(end)
                      for gap, limit in [_apart(terrain, existing[k], at, end, piece, side)] if gap < limit]
            # 读不出路端的立交按占地估计，与 _join_targets 一致。
            joins += [no for no, site, spots in hubs
                      if (any(dist(end, spot) < SNAP_M for spot in spots) if spots
                          else dist(end, site.at) <= math.hypot(*site.size) / 2)]
            joined = min(joins, default=math.inf)
            # 已建成、方案里又没有别的路来接的端头是现状，不归方案管。
            if joined > piece.phase and not (i in built and joined == math.inf):
                ends.append((i, end, joined))

    for row in stats:
        row["dead_ends"] = [{"road": pieces[i].source, "at": [r1(p[0]), r1(p[1])],
                             "connected_phase": None if joined == math.inf else int(joined)}
                            for i, p, joined in ends if pieces[i].phase <= row["phase"] < joined]
    never: dict[int, list[tuple[str, Point]]] = defaultdict(list)
    for i, p, joined in ends:
        if joined == math.inf and (phase is None or pieces[i].phase >= phase):
            never[pieces[i].phase].append((pieces[i].source, p))
    for no, rows in sorted(never.items()):
        spots = "、".join(f"{source}({p[0]:.0f}, {p[1]:.0f})" for source, p in rows[:5])
        report.warn("ROAD_DEAD_END", f"第 {no} 期有 {len(rows)} 处主干路或次干路端头，全部分期建完仍是断头：{spots}。"
                    "接到别的路上、缩回到路口，或把接续路段排进某一期", [source for source, _ in rows], no, count=len(rows),
                    ends=[{"road": source, "at": [r1(p[0]), r1(p[1])]} for source, p in rows[:30]])
    # 特拉普第 52 期北桥：两头要等第 86、88 期，建成后没人走，核对却报“未接 0”。
    laid = {j for j in built if pieces[j].net == "road"}
    waits: dict[int, list[tuple[str, Point, int]]] = defaultdict(list)
    for i, p, joined in ends:
        no = pieces[i].phase
        if (pieces[i].road_class == "arterial" and joined != math.inf and joined - no >= LINK_WAIT_PHASES
                and (phase is None or no >= phase)
                and not any(pieces[j].phase == joined for j, _, _ in planned.close(p) if j != i and j in laid)):
            waits[no].append((pieces[i].source, p, int(joined)))
    for no, rows in sorted(waits.items()):
        spots = "、".join(f"{source}({p[0]:.0f}, {p[1]:.0f}) 到第 {joined} 期" for source, p, joined in rows[:5])
        report.warn("ROAD_WAITS_LINK", f"第 {no} 期有 {len(rows)} 处主干路端头要隔 {LINK_WAIT_PHASES} 期以上才接通：{spots}。"
                    "接通前这一头没有去处，车不会走，治不了堵；指望它分流的，把接续路段提前到同一期，否则这一期推后",
                    [source for source, _, _ in rows], no, count=len(rows),
                    ends=[{"road": source, "at": [r1(p[0]), r1(p[1])], "connected_phase": joined} for source, p, joined in rows[:30]])


def _fastest(arcs: dict[Any, list[tuple[Any, float, frozenset[Any]]]], seeds: dict[Any, float]) -> dict[Any, float]:
    """从 seeds（起点 → 起始耗时，可为负）出发到各节点的最短耗时。"""
    best = dict(seeds)
    queue = [(cost, i, node) for i, (node, cost) in enumerate(best.items())]
    heapq.heapify(queue)
    order = len(queue)
    while queue:
        cost, _, node = heapq.heappop(queue)
        if cost > best[node]:
            continue
        for other, seconds, _ in arcs.get(node, ()):
            if cost + seconds < best.get(other, math.inf):
                best[other] = cost + seconds
                order += 1
                heapq.heappush(queue, (cost + seconds, order, other))
    return best


def _unused_units(arcs: list[tuple[Any, Any, float, Any]], ends: set[Any], wanted: set[Any]) -> set[Any]:
    """wanted 里哪些路段单元，没有任何一对起讫点的最快路线经过。arcs 是单向的 (起, 止, 秒, 单元或 None)。"""
    out: dict[Any, list[tuple[Any, float, frozenset[Any]]]] = defaultdict(list)
    back: dict[Any, list[tuple[Any, float, frozenset[Any]]]] = defaultdict(list)
    near: dict[Any, set[Any]] = defaultdict(set)
    for a, b, seconds, unit in arcs:
        if a == b:
            continue
        units = frozenset() if unit is None else frozenset([unit])
        out[a].append((b, seconds, units))
        back[b].append((a, seconds, units))
        near[a].add(b)
        near[b].add(a)

    def drop(node: Any) -> None:
        for other in near.pop(node):
            near[other].discard(node)
            for table in (out, back):
                table[other] = [arc for arc in table[other] if arc[0] != node]
        out.pop(node, None)
        back.pop(node, None)

    # 尽头路上没有起讫点，不会有车进去又掉头出来；两头之间没有岔口的路并成一段，算得快。
    queue = list(near)
    while queue:
        node = queue.pop()
        if node in ends or node not in near or len(near[node]) > 2:
            continue
        others = list(near[node])
        if len(others) == 2:
            a, b = others
            through = [(x, y, s + t, u | v) for x, y in ((a, b), (b, a))
                       for p, s, u in back.get(node, ()) if p == x
                       for q, t, v in out.get(node, ()) if q == y]
            drop(node)
            for x, y, seconds, units in through:
                out[x].append((y, seconds, units))
                back[y].append((x, seconds, units))
                near[x].add(y)
                near[y].add(x)
        else:
            drop(node)
        queue += others
    pending = set(wanted) & {unit for a, b, _, unit in arcs if a != b}  # 路网里没画出来的不下结论
    for start in ends:
        if not pending:
            break
        there = _fastest(out, {start: 0.0})
        # 每个终点按“最快耗时放宽一点”记成负的起始值，倒着推一次：某段 起到它的耗时 + 本段 + 它的值 ≤ 0，就在某条路线上。
        spare = _fastest(back, {end: -there[end] * (1 + ROUTE_SLACK) for end in ends if end != start and end in there})
        for a, items in out.items():
            for b, seconds, units in items:
                if units & pending and a in there and b in spare and there[a] + seconds + spare[b] <= 1e-6:
                    pending -= units
    return pending


class _Nodes:
    """按方格找最近的节点。上下叠着的节点距离相同，按编号定，结果才不随集合顺序变。"""

    def __init__(self, at: dict[Any, Point], among: Iterable[Any]) -> None:
        self.at, self.cells = at, defaultdict(list)
        for node in among:
            self.cells[self._cell(at[node])].append(node)

    @staticmethod
    def _cell(p: Point) -> tuple[int, int]:
        return math.floor(p[0] / OD_REACH_M), math.floor(p[1] / OD_REACH_M)

    def closest(self, p: Point, reach: float) -> Any:
        """reach 不超过 OD_REACH_M，所以只看周围九格。"""
        x, z = self._cell(p)
        near = [node for i in (-1, 0, 1) for k in (-1, 0, 1) for node in self.cells.get((x + i, z + k), ())]
        found = min(near, key=lambda node: (dist(self.at[node], p), str(node)), default=None)
        return found if found is not None and dist(self.at[found], p) <= reach else None


def _check_unused(plan: dict[str, Any], pieces: list[Piece], existing: list[dict[str, Any]], snapshot: dict[str, Any],
                  sites: dict[str, Site], terrain: dict[str, Any] | None, contacts: list[Contact],
                  built: dict[int, set[int]], standing: dict[str, Any], ramps: set[str], phase: int | None,
                  report: _Report) -> None:
    """本期新建的主干路、快速路和跨水桥隧，建完这一期后有没有车会走；没有的再查以后哪一期接通后有。"""
    wanted: dict[int, dict[int, tuple[str, bool]]] = defaultdict(dict)  # 期 → 路段序号 → (方案条目, 是否跨水)
    for i, piece in enumerate(pieces):
        if (piece.net != "road" or i in built or piece.base in ramps or _is_ramp(piece.prefab)
                or "pedestrian" in piece.prefab.lower() or phase is not None and piece.phase != phase):
            continue
        wet = bool(terrain) and any(_water_depth(terrain, p) > WATER_DEPTH_M for p, _ in _samples(piece.points, CELL_M))
        if wet or piece.road_class in ("expressway", "arterial") or _is_expressway(piece.prefab):
            wanted[piece.phase][i] = piece.source, wet
    if not wanted:
        return
    types = ((city_facts.sections(snapshot) or {}).get("roadTypes") or {}).get("types") or []
    listed = {str(row.get("prefab")).casefold(): row for row in types}

    @functools.cache
    def driving(prefab: str) -> tuple[float, bool]:
        """(米每秒, 是否单行)。"""
        row = listed.get(prefab.casefold()) or {}
        kmh = row.get("speedLimitKmh")
        if not (_is_num(kmh) and kmh > 0):
            kmh = CLASS_KMH.get(_road_rank(prefab), 30.0)
        return kmh / 3.6, bool(row.get("oneWay")) or _is_oneway(prefab) or _is_ramp(prefab)

    homes = [(float(b["position"]["x"]), float(b["position"]["z"])) for b, _ in _buildings(snapshot)
             if b.get("kind") in GROWABLE_KINDS]
    gates = [(i["position"]["x"], i["position"]["z"]) for i in (snapshot.get("outside_connections") or {}).get("items") or []
             if "Road" in (i.get("types") or [])]
    gates += [(float(n["x"]), float(n["z"])) for n in plan.get("nodes", []) if n.get("gateway")]

    @functools.cache
    def network(no: int) -> tuple[list[tuple], set[Any], _Nodes, dict[Any, list]]:
        """第 no 期建完的路网：单向的 (起, 止, 秒, 路段序号或 None)、起讫点、节点和各节点接着的路。"""
        roads, new, _, _ = _merged_graph(pieces, existing, contacts,
                                         {**built, **{i: set() for i, p in enumerate(pieces) if p.phase > no}})
        at: dict[Any, Point] = {}
        local: set[Any] = set()  # 两边能进出房子的路上的节点
        arcs: list[tuple[Any, Any, float, Any]] = []
        meets: dict[Any, list[tuple[int | None, str]]] = defaultdict(list)
        for road in roads:
            prefab = str(road.get("prefab") or "")
            if "pedestrian" in prefab.lower():
                continue
            a, b = road["startNode"], road["endNode"]
            at[a], at[b] = (road["start"]["x"], road["start"]["z"]), (road["end"]["x"], road["end"]["z"])
            k = new.get(f"road:{road['road']['index']}:plan") if road["road"]["version"] == "plan" else None
            speed, oneway = driving(prefab)
            seconds = (road.get("length") or dist(at[a], at[b])) / speed
            arcs.append((a, b, seconds, k))
            if not oneway:
                arcs.append((b, a, seconds, k))
            if not (_is_expressway(prefab) or _is_ramp(prefab)):
                local |= {a, b}
            for node in (a, b):
                meets[node].append((k, prefab if k is None else f"{pieces[k].source}"))
        for f in plan.get("facilities", []):
            # 立交内部怎么走读不到：当作它的各路端两两走得通。
            if f["place"] != "interchange" or f["phase"] > no or f["id"] not in sites or f["id"] in standing:
                continue
            site = sites[f["id"]]
            spots = _hub_ends(plan, f, site)
            for node, p in list(at.items()):
                if (any(dist(p, spot) < SNAP_M for spot in spots) if spots else dist(p, site.at) <= math.hypot(*site.size) / 2):
                    seconds = dist(p, site.at) / (CLASS_KMH["expressway"] / 3.6)
                    arcs += [(node, f"hub:{f['id']}", seconds, None), (f"hub:{f['id']}", node, seconds, None)]

        grown = homes + [((x0 + x1) / 2, (z0 + z1) / 2) for z in plan.get("zones", []) if z["phase"] <= no
                         for x0, z0, x1, z1 in [_rect(z["rect"])]]
        # 每个地点都对到最近的路口，不先归并：归并得粗，会把有车走的路报成没人走。
        doors, nodes = _Nodes(at, local), _Nodes(at, at)
        ends = {doors.closest(p, OD_REACH_M) for p in grown} | {nodes.closest(p, 2 * SNAP_M) for p in gates}
        ends.discard(None)
        return arcs, ends, nodes, meets

    def idle_at(no: int, mine: dict[int, tuple[str, bool]]) -> set[Any] | None:
        """第 no 期建完时，mine 里没车走的单元。起讫点不够时返回 None。"""
        arcs, ends = network(no)[:2]
        if len(ends) < 2:
            return None  # 起讫点不够，下不了结论
        return _unused_units([(a, b, seconds, mine.get(k)) for a, b, seconds, k in arcs], ends, set(mine.values()))

    numbers = sorted(p["no"] for p in plan["phases"])
    for no, mine in sorted(wanted.items()):
        idle = idle_at(no, mine)
        if not idle:
            continue
        nodes, meets = network(no)[2:]

        def used_at(k: int, units: set[Any]) -> set[Any]:
            got = idle_at(numbers[k], {i: unit for i, unit in mine.items() if unit in units})
            return set() if got is None else units - got

        # 全部建完时走得到的，二分找是哪一期接通的（逐期查太慢）。
        opens: dict[Any, int] = {}
        later = used_at(len(numbers) - 1, idle) if no < numbers[-1] else set()
        while later:
            low, high, got = numbers.index(no), len(numbers) - 1, later
            while high - low > 1:
                mid = (low + high) // 2
                if now := used_at(mid, later):
                    high, got = mid, now
                else:
                    low = mid
            opens.update(dict.fromkeys(got, numbers[high]))
            later -= got
        # 首尾相连、同时接通的没人走路段合成一处，写两头接到哪里。
        groups = _Groups()
        left = [i for i, unit in mine.items() if unit in idle]
        tips = {i: [nodes.closest(pieces[i].path[side], 2 * SNAP_M) for side in (0, 2)] for i in left}
        for i in left:
            for node in tips[i]:
                if node is not None:
                    groups.join(("piece", i), ("node", node, opens.get(mine[i])))
        together: dict[Any, list[int]] = defaultdict(list)
        for i in left:
            together[groups.find(("piece", i))].append(i)
        rows = []
        for members in together.values():
            count = Counter(node for i in members for node in tips[i])
            outer = [(node, pieces[i].path[side]) for i in members
                     for node, side in zip(tips[i], (0, 2)) if count[node] == 1][:4]
            joins = [list(dict.fromkeys(name for k, name in meets.get(node, ()) if k not in members))[:3] for node, _ in outer]
            rows.append({"roads": list(dict.fromkeys(pieces[i].source for i in members)),
                         "over_water": any(mine[i][1] for i in members),
                         "ends": [[r1(p[0]), r1(p[1])] for _, p in outer], "joins": joins,
                         "used_from": opens.get(mine[members[0]])})
        rows.sort(key=lambda row: row["used_from"] is not None)  # 一直没车走的排在前面

        def told(row: dict[str, Any]) -> str:
            sides = "；".join(f"({p[0]:.0f}, {p[1]:.0f}) {'接 ' + '、'.join(names) if names else '是断头'}"
                             for p, names in zip(row["ends"], row["joins"]))
            more = len(row["roads"]) > 4
            text = "、".join(row["roads"][:4]) + (f" 等 {len(row['roads'])} 条" if more else "")
            text += "（跨水）" if row["over_water"] else ""
            text += f" [{'整段两头：' if more else ''}{sides}]" if sides else ""
            return text + (f"，到第 {row['used_from']} 期接通后才有车走，之前是空的" if row["used_from"] else "")

        advice = ""
        if rows[0]["used_from"] is None:
            advice += ("全部建完也没车走的，建成后多半没车走：把两头接到车要去的方向，或把接续路段排进同一期；"
                       "本来就是为以后预留的可以不理。")
        if rows[-1]["used_from"] is not None:
            advice += "以后才接通的不算白建，不想空着就把接续路段提前到同一期。"
        report.warn("ROAD_UNUSED", f"第 {no} 期建完时，有 {len(rows)} 处新建的主干路、快速路或跨水桥隧，没有任何一条最快路线经过："
                    f"{'；'.join(map(told, rows[:3]))}{' 等' if len(rows) > 3 else ''}。{advice}"
                    "按行驶时间估算（起讫点取对外路口和住宅、就业聚集处），不算路口等候、拥堵和公交，未实机验证",
                    list(dict.fromkeys(source for row in rows for source in row["roads"])), no, segments=rows[:30])


def _estimate(zones: list[tuple[dict[str, Any], float]], workers: float) -> dict[str, Any]:
    """一期的户数、人口、岗位和劳动力区间。zones 是 (分区, 能用的公顷数)，workers 是本期设施的编制岗位。"""
    homes, jobs, unknown = [0.0, 0.0], [workers, workers], defaultdict(float)
    for zone, ha in zones:
        name, density = zone["zone"].lower(), zone["density"]
        kind = next((k for k in ("mixed", "lowrent", "low rent", "residential", "housing", "commercial", "industrial", "office")
                     if k in name), None)
        if kind in ("residential", "housing"):
            total, rate = homes, HOMES_PER_HA.get(density)
        else:
            total, rate = jobs, JOBS_PER_HA.get((kind, density))
        if rate is None:
            unknown[zone["zone"]] += ha
            continue
        total[0] += ha * rate[0]
        total[1] += ha * rate[1]
    people = [homes[0] * PERSONS_PER_HOME[0], homes[1] * PERSONS_PER_HOME[1]]
    return {"households": [round(v) for v in homes], "population": [round(v) for v in people],
            "jobs": [round(v) for v in jobs], "labor": [round(people[0] * LABOR_SHARE[0]), round(people[1] * LABOR_SHARE[1])],
            "unestimated_zone_ha": {name: round(ha, 2) for name, ha in sorted(unknown.items())}}


def _city_slack(snapshot: dict[str, Any]) -> tuple[float, float] | None:
    """现状城市的 (空缺岗位, 失业人数)；快照读不到返回 None。

    /city/labor 不给失业人数，按失业率（百分数）和在岗人数反推。
    """
    block = snapshot.get("labor")
    if not isinstance(block, dict):
        return None
    jobs, employed, rate = block.get("jobs"), block.get("employed"), block.get("unemploymentRate")
    free = jobs.get("free") if isinstance(jobs, dict) else None
    if not (all(map(_is_num, (free, employed, rate))) and 0 <= rate < 100):
        return None
    return float(free), employed * rate / (100 - rate)


def _check_labor(plan: dict[str, Any], stats: list[dict[str, Any]], snapshot: dict[str, Any], phase: int | None,
                 report: _Report) -> None:
    """逐期累计，取最有利的一头（岗位按下限、劳动力按上限）仍缺工才提示。

    读得到现状时，以现状空缺和失业人数起算；给了分期时更早的期已经建成、算在现状里，不再重复累计。
    """
    slack = _city_slack(snapshot)
    jobs, labor = slack or (0.0, 0.0)
    added = 0.0  # 方案自己带来的岗位；一个都不加的方案不为现状空缺告警
    short = []
    for row in stats:
        if slack and phase is not None and row["phase"] < phase:
            continue
        added += row["estimate"]["jobs"][0]
        jobs += row["estimate"]["jobs"][0]
        labor += row["estimate"]["labor"][1]
        if (phase is None or row["phase"] >= phase) and added and jobs >= 100 and labor < jobs * JOBS_FILLED_MIN:
            short.append((row["phase"], round(jobs), round(labor)))
    if short:
        no, need, have = short[0]
        basis = f"含现状空缺 {slack[0]:.0f}、失业 {slack[1]:.0f}" if slack else "读不到快照 labor，没计现状城市"
        report.warn("LABOR_SHORT", f"到第 {no} 期累计至少 {need} 个岗位，劳动力最多 {have} 人（{basis}），在岗率会低于 {JOBS_FILLED_MIN:.0%}；"
                    "住宅先行，产业和商办先修路、缓划区", [z["id"] for z in plan.get("zones", []) if z["phase"] == no], no,
                    jobs=need, labor=have, phases=[row[0] for row in short])


def _check_dependencies(plan: dict[str, Any], roads: dict[str, tuple[int, str, Path3]], report: _Report) -> None:
    facilities = {f["id"]: f for f in plan.get("facilities", [])}
    for f in facilities.values():
        if f.get("link") and roads[f["link"]][0] > f["phase"]:
            report.error("DEPENDS_ON_LATER_PHASE", f"{f['id']} 排在第 {f['phase']} 期，所依的 {f['link']} 到第 "
                         f"{roads[f['link']][0]} 期才修", [f["id"], f["link"]], f["phase"])
    skipped = {f"{g['id']}/{key}" for g in plan.get("grids", []) if g.get("water", "skip") == "skip"
               for key in g.get("water_edges") or {}}
    for f in facilities.values():
        if f.get("link") in skipped:
            report.error("UNKNOWN_REF", f"{f['id']} 所依的 {f['link']} 过水不修", [f["id"]], f["phase"])
    for line in plan.get("transit", []):
        late = [ref for ref in [*line["stops"], line.get("depot")]
                if ref and not ref.startswith("@") and facilities[ref]["phase"] > line["phase"]]
        if late:
            report.error("DEPENDS_ON_LATER_PHASE", f"{line['id']} 用到的设施排在更晚的分期", [line["id"], *late], line["phase"])
        # 航空线和货船线不靠车辆段发车
        if not line.get("depot") and not (line["type"] == "airplane" or line["type"] == "ship" and line.get("cargo")):
            report.warn("NO_DEPOT", f"{line['id']} 没有指定车辆段；没有同类型车辆段就不会发车", [line["id"]], line["phase"])


def plan_stats(plan: dict[str, Any], pieces: list[Piece] | None = None,
               cover: dict[str, _Cover] | None = None) -> dict[str, Any]:
    """逐期统计，供 validate 与 compare 共用。设施能力只加总方案里已有的读数。

    cover 是 _zone_cover 的结果，要有现状路网才算得出；不给时估算按名义框面积。
    """
    pieces = _expand(plan) if pieces is None else pieces
    out = []
    for spec in plan["phases"]:
        no = spec["no"]
        km: dict[str, float] = defaultdict(float)
        for p in pieces:
            if p.phase == no:
                km[p.road_class if p.net == "road" else p.net] += _length(p.path) / 1000
        services: dict[str, int] = defaultdict(int)
        capacity: dict[str, float] = defaultdict(float)
        unread = []
        for f in plan.get("facilities", []):
            if f["phase"] == no:
                services[f["service"]] += 1
                readings = plan.get("prefabs", {}).get(f.get("prefab"), {}).get("service") or {}
                if not readings and f["place"] not in ("stop", "interchange"):
                    unread.append(f["id"])
                for key in CAPACITY_KEYS:
                    if _is_num(readings.get(key)):
                        capacity[key] += readings[key]
        area: dict[str, float] = defaultdict(float)
        usable: list[tuple[dict[str, Any], float]] = []
        for z in plan.get("zones", []):
            if z["phase"] == no:
                x0, z0, x1, z1 = _rect(z["rect"])
                area[z["density"]] += (x1 - x0) * (z1 - z0) / 10000
                usable.append((z, cover[z["id"]].usable if cover else (x1 - x0) * (z1 - z0) / 10000))
        rounded = {key: round(value, 2) for key, value in sorted(km.items())}
        workers = sum(w for f in plan.get("facilities", []) if f["phase"] == no
                      if _is_num(w := (plan.get("prefabs", {}).get(f.get("prefab"), {}).get("service") or {}).get("maxWorkers")))
        out.append({"phase": no, "name": spec.get("name"),
                    "estimate": _estimate(usable, workers),
                    "road_km": round(sum(v for k, v in km.items() if k not in NETS), 2), "net_km": rounded,
                    "facilities": sum(services.values()), "facilities_by_service": dict(sorted(services.items())),
                    "capacity": {key: r1(value) for key, value in capacity.items()}, "capacity_missing": unread,
                    "zone_ha": round(sum(area.values()), 2),
                    "zone_ha_by_density": {key: round(value, 2) for key, value in sorted(area.items())},
                    "high_density_blocks": high_density_blocks(plan, no),
                    "transit_lines": sum(t["phase"] == no for t in plan.get("transit", [])),
                    "population_add_max": spec.get("population_add_max"),
                    "growth_window_hours": spec.get("growth_window_hours")})
        if cover:
            out[-1].update({f"zone_{name}_ha": round(sum(getattr(cover[z["id"]], name) for z, _ in usable), 2)
                            for name in ("usable", "off_road", "overlap")})
    return {"phases": out}


def _check_prefab_data(plan: dict[str, Any], pieces: list[Piece], roads: dict[str, tuple[int, str, Path3]],
                       report: _Report) -> dict[str, Site]:
    missing: dict[str, list[str]] = defaultdict(list)
    known = plan.get("prefabs", {})
    for item in [*pieces, *plan.get("facilities", [])]:
        name, source = (item.prefab, item.source) if isinstance(item, Piece) else (item.get("prefab"), item["id"])
        if name and name not in known:
            missing[f"prefabs[{name}]"].append(source)
    for piece in pieces:
        if piece.net in ("road", "track", "path") and piece.prefab in known:
            for field in ("width", "maxSlope"):
                try:
                    _prefab_number(plan, piece.prefab, "network", field)
                except DataMissing as exc:
                    missing[exc.field].append(piece.source)
    sites, unread = {}, []
    for f in plan.get("facilities", []):
        try:
            sites[f["id"]] = _site(plan, f, roads)
        except DataMissing as exc:
            if exc.prefab in known:
                missing[exc.field].append(f["id"])
        info = known.get(f.get("prefab"), {})
        if f["place"] in ("roadside", "free") and "Shoreline" in str((info.get("placement") or {}).get("flags")):
            report.error("MUST_BE_SHORELINE", f"{f['id']} 的预制件必须放在岸边，请改用 place=shoreline", [f["id"]], f["phase"])
        if f["place"] == "interchange" and f["prefab"] in known and not isinstance(info.get("netEnds"), list):
            missing[f"prefabs[{f['prefab']}].netEnds"].append(f["id"])  # 只有立交才有这一项；没有就不能按修路放行
        if f["place"] in ("stop", "interchange") or f["prefab"] not in known or f.get("extraction"):
            continue
        readings = info.get("service") or {}
        found = [service for service, keys in UTILITY_READINGS.items()
                 if any(_is_num(readings.get(key)) and readings[key] > 0 for key in keys)]
        if f["service"] in UTILITY_SERVICES and not readings:
            # 没有读数就证明不了是生命线设施，不能让它排到检查点之前。
            missing[f"prefabs[{f['prefab']}].service"].append(f["id"])
        elif not readings:
            unread.append(f["id"])
        elif f["service"] in UTILITY_SERVICES and f["service"] not in found or (
                found and f["service"] not in found and not any(readings.get(key) for key in OTHER_DUTY_KEYS)):
            report.error("SERVICE_MISMATCH", f"{f['id']} 的 service 写 {f['service']}，但 {f['prefab']} 的读数"
                         + (f"属于 {'、'.join(found)}" if found else "里没有供电、供水或排污能力"), [f["id"]], f["phase"])
    for field, ids in missing.items():
        hint = "；预制立交须用能查立交的候选桥取这份响应" if ".geometry." in field or ".netEnds" in field else ""
        report.error("DATA_MISSING", f"缺 {field}；请把 cs2_prefab_info 的响应填入方案的 prefabs{hint}", ids, field=field)
    if unread:
        report.warn("DATA_MISSING", "这些设施的预制件没有能力读数（service），统计未计入", unread, field="prefabs[].service")
    used = {p.prefab for p in pieces} | {f.get("prefab") for f in plan.get("facilities", [])}
    locked = sorted(name for name, info in plan.get("prefabs", {}).items()
                    if name in used and isinstance(info, dict) and info.get("locked") is True)
    if locked:
        report.warn("PREFAB_LOCKED", "这些预制件尚未解锁，施工到相应分期前须达到里程碑", locked)
    return sites


# ------------------------------------------------------------------ 现状道路改建与升级

def segment_points(seg: dict[str, Any]) -> list[list[float]]:
    """现状路段清单里的一段 → [起点, (两个控制点,) 终点]。"""
    return [list(map(float, p)) for p in (seg["from"], *(seg.get("controls") or []), seg["to"])]


def points_path(points: list[list[float]]) -> Path3:
    control = tuple(map(_xz, points[1:-1])) if len(points) == 4 else None
    return _xz(points[0]), control, _xz(points[-1])


def _segment_path(seg: dict[str, Any]) -> Path3:
    return points_path(segment_points(seg))


def roadwork_expect(item: dict[str, Any], seg: dict[str, Any]) -> dict[str, Any]:
    out = {"kind": f"roadwork_{item['action']}", "path": segment_points(seg), "from_prefab": seg["prefab"],
           "net": item.get("net", "road"), **_level_of(seg)}
    return {**out, "prefab": item["prefab"]} if item["action"] == "replace" else out


def _level_of(seg: dict[str, Any]) -> dict[str, Any]:
    return {"y": seg["y"]} if seg.get("y") else {}


def level_with(y: list[float] | None, road: dict[str, Any]) -> Callable[[float, float], bool]:
    """segments 写了两端高程 y 时用来分层：线上 at 处和路上 f 处是不是同一层。缺高程就不分。"""
    def same(at: float, f: float) -> bool:
        have = _road_height(road, f)
        return y is None or have is None or abs(have - (y[0] + (y[1] - y[0]) * at)) < DECK_APART_M
    return same


def _off_level(terrain: dict[str, Any] | None, piece: Piece, seg: dict[str, Any], line: list[Point]) -> bool:
    """新路至少一端与待改的旧路上下错开 DECK_APART_M，回读能按高程分开两者。缺地形时把旧路当作贴地。"""
    if not seg.get("y"):
        return False
    low, high = seg["y"]
    for end, elev in ((piece.path[0], piece.e1), (piece.path[2], piece.e2)):
        mine = None if terrain is None else _surface(terrain, end, elev)
        gap = elev if mine is None else mine - (low + (high - low) * _nearest(line, end)[1])
        if abs(gap) >= DECK_APART_M:
            return True
    return False


def _stacked(a: list[float] | None, b: list[float] | None) -> bool:
    """两段现状路各写了高程且上下错开：不是同一段。"""
    return bool(a and b) and (min(a) - max(b) >= DECK_APART_M or min(b) - max(a) >= DECK_APART_M)


def _boxes_apart(a: list[Point], b: list[Point], pad: float) -> bool:
    """两条折线的外接框隔开超过 pad，不用逐点量了。"""
    return any(min(p[i] for p in a) - max(p[i] for p in b) > pad or min(p[i] for p in b) - max(p[i] for p in a) > pad
               for i in (0, 1))


def _aligned(line: list[Point], points: list[Point], at: float, own: float = 0.5) -> int:
    """points 在 own 处和 line 在 at 处的走向：同向 1，反向 -1，不平行 0。"""
    u, v = _heading(points, own), _heading(line, at)
    dot = u[0] * v[0] + u[1] * v[1]
    return 0 if abs(dot) < PARALLEL_COS else 1 if dot > 0 else -1


def _reach(at: float, ends: float) -> float:
    """线上 at 处的容差：两端 ends，线性收到中点的 3 m。"""
    return BUILT_OFFSET_M + (ends - BUILT_OFFSET_M) * abs(2 * at - 1)


def road_along(line: list[Point], points: list[Point], same: Callable[[float, float], bool] | None = None,
               ends: float = BUILT_OFFSET_M) -> int:
    """一段路整段落在线上 3 m 内：同向 1，反向 -1；不在线上 0。same 按高程分层；ends 放宽线两端的容差。"""
    if _boxes_apart(line, points, ends):
        return 0
    step = max(1.0, min(8.0, polyline_length(points) / 4))
    for p, f in _samples(points, step):
        gap, at = _nearest(line, p)
        if gap > _reach(at, ends) or same and not same(at, f):
            return 0
    middle = _nearest(line, _along(points, 0.5))[1]
    if ends > BUILT_OFFSET_M and not 0.0 < middle < 1.0:  # 放宽后整段在端头以外的短路不算
        return 0
    return _aligned(line, points, middle)


def covers_line(line: list[Point], roads: list[list[Point]], ends: float = BUILT_OFFSET_M) -> bool:
    """这些路合起来是否沿整条线都在 3 m 内。"""
    step = max(1.0, min(16.0, polyline_length(line) / 4))
    return all(any(_nearest(points, p)[0] <= _reach(f, ends) for points in roads) for p, f in _samples(line, step))


def runs_into(line: list[Point], points: list[Point], same: Callable[[float, float], bool] | None = None) -> bool:
    """points 这段路是否叠在线上。游戏里共节点的两段会顺着彼此伸出几十米，叠得不够长的不算。"""
    if _boxes_apart(line, points, BUILT_OFFSET_M):
        return False
    length = polyline_length(line)
    need = min(RUNS_INTO_SHARE * min(length, polyline_length(points)), RUNS_INTO_M)
    count, hits = max(8, math.ceil(length / 4)), 0
    for i in range(count):
        at = (i + 0.5) / count
        gap, f = _nearest(points, _along(line, at))
        if gap <= BUILT_OFFSET_M and _aligned(line, points, at, f):
            if same is not None and not same(at, f):  # 叠着的地方有一截在另一层：坡道或高架，不是原路
                return False
            hits += 1
    return hits * length / count > need


def direction_matters(from_prefab: str, prefab: str) -> bool:
    """换完以后行车方向有没有讲究：单行、匝道、不对称路，或同一种路翻向。"""
    return prefab == from_prefab or _is_oneway(prefab) or _is_ramp(prefab) or prefab in ASYM


def roadwork_state(expect: dict[str, Any], roads: list[dict[str, Any]]) -> tuple[str, list[Any], list[Any]]:
    """一段改建或拆除在这些现有路段上做到哪了：(状态, 已做的, 没做的)，后两项是 (路段, 同向 1 或反向 -1)。

    built 做完，missing 一点没做，partial 做了一部分，deviated 线上是别的路、没有路，或原路已并进更长的一段。
    游戏会在丁字接入处把原段切开，所以按“整段落在线上”认，可能对应多段。
    """
    line = _polyline(points_path(expect["path"]))
    replacing = expect["kind"] == "roadwork_replace"
    old, new = expect["from_prefab"].casefold(), str(expect.get("prefab") or "").casefold()
    strict = replacing and direction_matters(expect["from_prefab"], expect["prefab"])
    done, todo, lines = [], [], []
    other = longer = False
    for road in roads:
        points, name = _road_points(road), str(road.get("prefab")).casefold()
        same = level_with(expect.get("y"), road)  # 上下另一层的同名路不是这一段
        sign = road_along(line, points, same)
        if not sign:
            longer |= name == old and runs_into(line, points, same)
            continue
        if replacing and name == new and (sign > 0 or not strict):
            done.append((road, sign))
        elif name == old:
            todo.append((road, sign))
        else:
            other |= replacing
            continue
        lines.append(points)
    if not replacing:
        if longer:
            return "deviated", done, todo
        return "built" if not todo else "missing" if covers_line(line, lines) else "partial", done, todo
    if other or not covers_line(line, lines):
        return "deviated", done, todo
    return "built" if not todo else "partial" if done else "missing", done, todo


def sent_changes(plan: dict[str, Any], folder: str | Path, snapshot: dict[str, Any]) -> set[str]:
    """本存档工单里已经发出过的改建、退区编号：现场对不上原样是做过了。编单和校验都传给 validate。"""
    if not any(plan.get(name) for name in ("roadworks", "dezones", "removals", "relocations", "roundabouts")):
        return set()
    kinds = (*ROADWORK_KINDS, "dezone_demolish", "dezone", "removal")
    who, found = identity_of(snapshot), set()
    for file in Path(folder).glob(f"{plan.get('proposal_id')}-p*.json"):
        order = load_json(str(file))
        if (order.get("save_id"), order.get("synthetic")) == (who["save_id"], who["synthetic"]):
            found |= {s["source"] for s in order.get("steps") or []
                      if s["expect"]["kind"] in kinds and (s["state"] != "pending" or s.get("was_sent"))}
    return found


def demolished_lines(plan: dict[str, Any], phase: int) -> list[list[Point]]:
    """到第 phase 期为止要拆掉的现状道路线形。"""
    return [_polyline(_segment_path(seg)) for item in plan.get("roadworks") or []
            if item["action"] == "demolish" and item.get("net", "road") == "road" and item["phase"] <= phase
            for seg in item["segments"]]


def after_roadworks(plan: dict[str, Any], roads: list[dict[str, Any]], phase: int | None = None,
                    net: str = "road") -> list[dict[str, Any]]:
    """快照里的现有道路（或轨道）按 roadworks 改过以后的样子；给了 phase 只改到那一期。"""
    works = [w for w in plan.get("roadworks") or [] if w.get("net", "road") == net and (phase is None or w["phase"] <= phase)]
    if not works:
        return roads
    changed: dict[int, dict[str, Any] | None] = {}
    for item in works:
        for seg in item["segments"]:
            expect = roadwork_expect(item, seg)
            for road, sign in roadwork_state(expect, roads)[2]:
                if item["action"] == "demolish":
                    changed[id(road)] = None
                    continue
                after = {**road, "prefab": item["prefab"]}
                if sign < 0 and direction_matters(seg["prefab"], item["prefab"]):
                    for a, b in (("start", "end"), ("startNode", "endNode")):
                        if a in road and b in road:
                            after[a], after[b] = road[b], road[a]
                    c = road.get("controls")
                    if c and len(c) == 6:
                        after["controls"] = [*c[3:], *c[:3]]
                changed[id(road)] = after
    return [new for road in roads if (new := changed.get(id(road), road)) is not None]


def _snapshot_after(plan: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    snapshot = plan_rework.cleared(plan, snapshot, sys.modules[__name__])
    if not plan.get("roadworks"):
        return snapshot
    out = dict(snapshot)
    for block, net in (("road_graph", "road"), (sc.RAIL_GRAPH_BLOCK, "track")):
        graph = snapshot.get(block)
        if isinstance(graph, dict) and isinstance(graph.get("roads"), list):
            out[block] = {**graph, "roads": after_roadworks(plan, [r for r in graph["roads"] if isinstance(r, dict)], net=net)}
    return out


def _road_rank(prefab: Any) -> str:
    return "expressway" if _is_expressway(prefab) else norm_class(prefab)


def _is_major(item: dict[str, Any]) -> bool:
    """这条改建是否动到快速路或主干路（原来是，或改成是）。"""
    names = [seg["prefab"] for seg in item["segments"]] + ([item["prefab"]] if item["action"] == "replace" else [])
    return item.get("net", "road") == "road" and any(_road_rank(name) in T0_CLASSES for name in names)


def t0_items(plan: dict[str, Any]) -> list[tuple[str, int]]:
    """须市长逐条点名的条目：(编号, 分期)。

    拆除、改建快速路和主干路（改前或改后是这两级，含翻向和拓宽，环岛写原编号），另须附新旧对比图；拆加建件（拆现有设施的一部分）。
    退区拆的只能是自长建筑，不算。
    """
    return [(plan_rework.parent(item["id"]), item["phase"]) for item in plan_rework.expanded(plan).get("roadworks") or [] if _is_major(item)] + [
        (item["id"], item["phase"]) for item in plan.get("building_upgrades") or [] if plan_buildings.action(item) == "remove"]


def _t0_record(plan: dict[str, Any], named: list[str], images: dict[str, list[str]],
               earlier: dict[str, Any]) -> dict[str, Any]:
    """批准记录里的 T0 点名和对比图指纹；方案没有 T0 条目时不写这两项。拆设施和搬迁只点名，不要对比图。"""
    wanted = {item for item, _ in t0_items(plan)}
    pictured = wanted - {item["id"] for item in plan.get("building_upgrades") or []}  # 对比图只有道路改建要
    wanted |= {item for item, _ in plan_rework.named_items(plan)}
    if unknown := sorted({*named, *images} - wanted):
        raise ValueError(f"UNKNOWN_T0: {'、'.join(unknown)} 不是本方案的 T0 条目")
    if not wanted:
        return {}
    if odd := [file for files in images.values() for file in files if Path(file).suffix.lower() not in COMPARE_SUFFIXES]:
        raise ValueError(f"COMPARE_MISSING: 对比图须是 png 或 jpg，不收 {'、'.join(odd)}")
    shas = {item: [hashlib.sha256(Path(file).read_bytes()).hexdigest() for file in files] for item, files in images.items()}
    compare = {**(earlier.get("compare") or {}), **shas}
    if bare := [item for item in named if item in pictured and not _two_images(compare, item)]:
        raise ValueError(f"COMPARE_MISSING: {'、'.join(bare)} 须用 --compare 附新旧两张对比图（同一编号写两次）")
    return {"t0": sorted({*(earlier.get("t0") or []), *named}), "compare": compare}


def _two_images(compare: dict[str, Any], item: str) -> bool:
    """这一条有没有两张不同的图（新、旧）。"""
    return isinstance(compare.get(item), list) and len(set(compare[item])) >= 2


def _presses(plan: dict[str, Any], piece: Piece, line: list[Point], prefab: str) -> bool:
    """新路段是否顺着现状线叠上去（不先拆就铺不下）。横穿和首尾相接的不算。"""
    reach = _half_width(plan, piece.prefab) + _half_width(plan, prefab) - ROAD_PRESS_TOLERANCE_M
    hits, points = 0, piece.points
    for p, f in _samples(points, 4.0):
        gap, at = _nearest(line, p)
        if gap < reach and 0.001 < at < 0.999 and abs(piece.elevation(f)) < LEVEL_GAP_M and _aligned(line, points, at, f):
            hits += 1
    return hits >= 3


def _roadwork_steps(plan: dict[str, Any], item: dict[str, Any], order: list[Piece]) -> list[tuple[float, dict[str, Any]]]:
    """一段现状路一步；换型在前，拆除在后。同期新路叠在待拆段上的，那一段提到最前面拆。"""
    replacing, out = item["action"] == "replace", []
    for i, seg in enumerate(item["segments"], 1):
        rank, route = R_WIDEN, "/build/net/replace" if item.get("net") == "track" else "/build/road/replace"
        if not replacing:
            line = _polyline(_segment_path(seg))
            first = any(piece.net == item.get("net", "road").replace("track", "road") and _presses(plan, piece, line, seg["prefab"]) for piece in order)
            rank, route = R_DEMOLISH_FIRST if first else R_WIDEN + 0.3, "/build/demolish"
        out.append((rank, {"op_id": item["id"] if i == 1 else f"{item['id']}#{i}", "source": item["id"], "route": route,
                           "params": {"prefab": item["prefab"]} if replacing else {}, "expect": roadwork_expect(item, seg),
                           "resolve": {"kind": "cover"}}))
    return out


def upgrade_prefabs(plan: dict[str, Any], seg: dict[str, Any], phase: int | None) -> list[str]:
    """现状段升级时现场可能的预制件名：原样，或叠在它上面的换型目标。"""
    line = _polyline(_segment_path(seg))
    found = [seg["prefab"]]
    for item in plan.get("roadworks") or []:
        if item["action"] == "replace" and (phase is None or item["phase"] <= phase) \
                and any(runs_into(line, _polyline(_segment_path(other))) for other in item["segments"]):
            found.append(item["prefab"])
    return found


def _upgrade_steps(plan: dict[str, Any], item: dict[str, Any], pieces: list[Piece]) -> list[dict[str, Any]]:
    """每段路一步。新增的四种另出步骤：桥不支持时只有它们做不了。"""
    if item.get("links"):  # 新路端点可能被游戏吸到几米外，认路时两端按吸附距离放宽
        targets = [(p.path, [p.prefab, *p.alt], {"loose": True}) for p in pieces if p.source in item["links"]]
    else:
        targets = [(_segment_path(seg), upgrade_prefabs(plan, seg, item["phase"]), _level_of(seg)) for seg in item["segments"]]
    side, out = item.get("side", "both"), []
    key, extra_expect = ("remove", {"remove": True}) if item.get("remove") else ("upgrades", {})
    for group in (UPGRADE_NAMES, UPGRADE_NAMES_NEW):
        names = [name for name in item["upgrades"] if name in group]
        for path, prefabs, extra in targets if names else []:
            a, control, b = path
            corners = [] if control is None else control if isinstance(control[0], tuple) else [control]
            expect = {"kind": "upgrade", "path": [[_r(p[0]), _r(p[1])] for p in (a, *corners, b)], "prefabs": prefabs,
                      "upgrades": names, "side": side, **extra, **extra_expect}
            out.append({"op_id": f"{item['id']}#{len(out) + 1}" if out else item["id"], "source": item["id"],
                        "route": "/build/upgrade", "params": {key: ",".join(names), "side": side}, "expect": expect,
                        "resolve": {"kind": "cover"}})
    return out


def _outside_linked(roads: list[dict[str, Any]], pieces: list[Piece], outside: list[dict[str, Any]]) -> set[int]:
    """这些现有道路和新路里，接得到外部连接的现有道路（按对象认）。只看连通，不分方向和高低。"""
    groups = _Groups()
    present, planned = _Nearby(), _Nearby()
    for k, road in enumerate(roads):
        present.add(k, _road_points(road))
        groups.join(("road", k), ("node", road.get("startNode")))
        groups.join(("road", k), ("node", road.get("endNode")))
    for i, piece in enumerate(pieces):
        planned.add(i, piece.points)
    for i, piece in enumerate(pieces):
        for end in (piece.path[0], piece.path[2]):
            for k, _ in present.at(end):
                groups.join(("piece", i), ("road", k))
            for j, _ in planned.at(end):
                groups.join(("piece", i), ("piece", j))
    for k, road in enumerate(roads):
        points = _road_points(road)
        for end in (points[0], points[-1]):
            for i, _ in planned.at(end):
                groups.join(("road", k), ("piece", i))
    for item in outside:
        if "Road" in (item.get("types") or []):
            node, at = item.get("node"), item["position"]
            groups.join("outside", ("node", node["index"]) if node else ("gate", at["x"], at["z"]))
            for k, _ in present.at((at["x"], at["z"])):
                groups.join("outside", ("road", k))
    top = groups.find("outside")
    return {id(road) for k, road in enumerate(roads) if groups.find(("road", k)) == top}


def _buildings(snapshot: dict[str, Any]) -> list[tuple[dict[str, Any], Box]]:
    """现有建筑和它的占地框；缺占地尺寸的按中心点量。"""
    block, out = snapshot.get("buildings"), []
    for item in (block.get("buildings") or []) if isinstance(block, dict) else []:
        at = item.get("position") or {}
        if _is_num(at.get("x")) and _is_num(at.get("z")):
            lot = item.get("lotMeters") or {}
            wide, deep = lot.get("width"), lot.get("depth")
            wide, deep = (wide, deep) if _is_num(wide) and _is_num(deep) else (0.0, 0.0)
            out.append((item, _box((at["x"], at["z"]), float(item.get("facingDegrees") or 0), wide, deep)))
    return out


def _box_gap(box: Box, points: list[Point]) -> float:
    return min(_segment_gap(box, a, b) for a, b in zip(points, points[1:]))


def _check_roadworks(plan: dict[str, Any], pieces: list[Piece], snapshot: dict[str, Any], phase: int | None,
                     reworked: frozenset[str] | set[str], report: _Report) -> None:
    works = sorted(plan.get("roadworks") or [], key=lambda w: w["phase"])
    if not works:
        return
    found = {"road": _existing_roads(snapshot), "track": _existing_tracks(snapshot)}
    left_hand = city_facts.sections(snapshot).get("settings", {}).get("leftHandTraffic") is True
    stops = [(s["position"]["x"], s["position"]["z"]) for s in (snapshot.get("transit_stops") or {}).get("stops") or []
             if s.get("type") in ("bus", "tram", "taxi") and not s.get("outsideConnection")]
    lines: list[tuple[str, list[Point], list[float] | None, set[int]]] = []
    major: dict[int, list[str]] = defaultdict(list)
    # 快照里已经建成的方案路段：它们是现场的路，不是“还要铺在待拆段上”的新路。
    terrain = _usable_terrain(snapshot)
    built = _built(pieces, "road", found["road"] or [], terrain)
    for item in works:
        name, no, net = item["id"], item["phase"], item.get("net", "road")
        bad = _judge(report, phase, no)
        finished = name in reworked or phase is not None and no < phase
        if net not in found:  # 管线和步道不在快照里，plan_rework 另有提醒
            continue
        roads = found[net]
        if roads is None:
            field = "road_graph.roads" if net == "road" else f"{sc.RAIL_GRAPH_BLOCK}.roads"
            report.error("DATA_MISSING", f"快照缺 {field}，无法核对 {name}", [name], no, field=f"snapshot.{field}")
            continue
        if left_hand and item.get("prefab") in ASYM:
            bad("WIDEN_LEFT_HAND", f"{name} 换成不对称道路；本城是左侧通行，不支持", [name], no)
        if _is_major(item):
            major[no].append(name)
        unpaired: set[str] = set()  # 铺在拆除线上、却没写进 with 的本期新路
        for i, seg in enumerate(item["segments"], 1):
            label = f"{name} 第 {i} 段（{seg['prefab']} {seg['from']}→{seg['to']}）"
            line = _polyline(_segment_path(seg))
            state, done, todo = roadwork_state(roadwork_expect(item, seg), roads)
            mine = {id(road) for road, _ in (*done, *todo)}
            if clash := next((other for other, theirs, y, taken in lines if other != name
                              and (mine & taken or runs_into(line, theirs) and not _stacked(seg.get("y"), y))), None):
                bad("ROADWORK_CONFLICT", f"{label} 与 {clash} 改的是同一段路", [name, clash], no)
            lines.append((name, line, seg.get("y"), mine))
            # 同线位的同名新路：回读分不出哪条是旧路，除非 segments 写了 y 且新路在另一层。
            # 更早分期贴地铺的那一条就是这段路本身（先建后改），不算。
            names = {seg["prefab"].casefold(), *([item["prefab"].casefold()] if item["action"] == "replace" else [])}
            if twins := sorted({(p.source, p.phase) for p in pieces if p.net == net and names & {x.casefold() for x in p.prefabs}
                                and (p.phase >= no or max(abs(p.e1), abs(p.e2)) >= LEVEL_GAP_M) and runs_into(line, p.points)
                                and not _off_level(terrain, p, seg, line)}):
                last = max(no, min(at for _, at in twins))  # 归两样里后做的那一期，由它来拦
                _judge(report, phase, last)(
                    "ROADWORK_CONFLICT", f"{label} 的线位上另有同名新路 {'、'.join(source for source, _ in twins[:6])}，认不出哪条是旧路；新路换一种预制件。"
                    f"新旧不在同一层的，segments 写 y（两端高程，segments 命令会带上），且新路每一节至少一端与旧路上下差 {DECK_APART_M:.0f} m 以上",
                    [name, *(source for source, _ in twins[:6])], last)
            old = seg["prefab"]
            if item["action"] == "replace" and (_is_oneway(old) or _is_ramp(old) or old in ASYM) \
                    and direction_matters(old, item["prefab"]) and any(sign < 0 for _, sign in todo):
                report.warn("ROADWORK_REVERSES", f"{label} 的 from→to 与现状行车方向相反，换完会翻向", [name], no)
            hit = [road for road, _ in (*done, *todo)]
            if any(road.get("partOfBuilding") for road in hit):
                bad("ROADWORK_OWNED", f"{label} 属于建筑或立交，桥不让单独改", [name], no)
            points = [_road_points(road) for road in hit]
            if any(runs_into(a, b) for k, a in enumerate(points) for b in points[k + 1:]):
                bad("ROADWORK_AMBIGUOUS", f"{label} 在快照里叠着两段路，认不出改哪一段；补上 controls 或换个取法，"
                                          "上下两层的补 y（segments 命令会带上）", [name], no)
            elif not finished:
                if item["action"] == "replace" and seg["prefab"] == item["prefab"] and state == "built":
                    bad("ROADWORK_SAME", f"{label} 的预制件和方向都没变；翻向要把 from、to 对调", [name], no)
                elif state == "deviated" or item["action"] == "demolish" and state in ("built", "partial"):
                    bad("ROADWORK_NOT_FOUND", f"{label} 在快照里找不到整段对得上的路", [name], no)
            if net == "road" and _road_rank(seg["prefab"]) in T0_CLASSES and not seg.get("native") \
                    and any(road.get("native") for road, _ in todo):
                bad("ROADWORK_NATIVE_UNMARKED", f"{label} 是地图自带的快速路或主干路，segments 里须写 native: true", [name], no)
            demolishing = item["action"] == "demolish"
            stopless = demolishing or _is_expressway(item["prefab"]) or "pedestrian" in item["prefab"].casefold()
            if stopless and any(_nearest(_road_points(road), p)[0] <= STOP_ON_ROAD_M for road, _ in todo for p in stops):
                bad("ROADWORK_HAS_STOP", f"{label} 上有现状公交站；先改线撤站，否则"
                    f"{'拆后' if demolishing else '换成 ' + item['prefab'] + ' 后'}线路丢站", [name], no)
            if demolishing:
                unpaired |= {p.source for p in pieces
                             if p.net == net and p.phase == no and p.source not in (item.get("with") or [])
                             and (runs_into(line, p.points) or net == "road" and _presses(plan, p, line, seg["prefab"]))}
                for k, piece in enumerate(pieces):
                    if k not in built and piece.net == "road" and piece.phase < no and _presses(plan, piece, line, seg["prefab"]):
                        _judge(report, phase, piece.phase)(
                            "DEPENDS_ON_LATER_PHASE", f"第 {piece.phase} 期的 {piece.source} 压在第 {no} 期才拆的 {name} 上",
                            [piece.source, name], piece.phase)
                        break
        for widen in plan.get("widens") or []:
            for seg in item["segments"]:
                line = _polyline(_segment_path(seg))
                for end, way in ((line[0], _heading(line, 0.0)), (line[-1], _heading(line, 1.0))):
                    out = way if end == line[0] else (-way[0], -way[1])
                    if dist(_xz(widen["at"]), end) <= SNAP_M and _off(_bearing(out), float(widen["bearing"])) <= APPROACH_DEG:
                        last = max(no, widen["phase"])
                        _judge(report, phase, last)("ROADWORK_CONFLICT", f"{name} 改的路段又被 {widen['id']} 加宽", [name, widen["id"]], last)
        if unpaired:
            bad("ROADWORK_WITH_MISSING", f"{name} 拆掉后原线位上铺 {'、'.join(sorted(unpaired)[:8])}，须写进 {name}.with"
                                         "（成组，只做一半不放开模拟）", [name, *sorted(unpaired)[:8]], no)
    for no, names in major.items():
        if len(set(names)) > 1:
            _judge(report, phase, no)("ROADWORK_ONE_AT_A_TIME",
                                      f"第 {no} 期有 {len(set(names))} 处快速路或主干路改建；改建立交和主干路一次一座", names, no)
    if found["road"] is not None:
        _check_torn_down(plan, pieces, built, snapshot, found["road"], phase, report)
        _check_replaced_width(plan, snapshot, works, phase, report)


def _check_torn_down(plan: dict[str, Any], pieces: list[Piece], twins: dict[int, set[int]], snapshot: dict[str, Any],
                     roads: list[dict[str, Any]], phase: int | None, report: _Report) -> None:
    """拆路以后：原来接得到外部连接的路不能断，建筑不能没了唯一挨着的路。按每个拆路的分期分别看。"""
    works = [w for w in plan.get("roadworks") or [] if w["action"] == "demolish" and w.get("net", "road") == "road"]
    if not works:
        return
    outside = (snapshot.get("outside_connections") or {}).get("items") or []
    before = _outside_linked(roads, [], outside)
    facts = _fact_widths(snapshot)

    def half(prefab: Any) -> float:
        return (_road_width(plan, facts, str(prefab)) or 2 * CELL_M) / 2

    gone: set[int] = set()
    buildings = _buildings(snapshot)
    for no in sorted({w["phase"] for w in works}):
        names = [w["id"] for w in works if w["phase"] == no]
        newly = {id(road): road for item in works if item["phase"] == no for seg in item["segments"]
                 for road, _ in roadwork_state(roadwork_expect(item, seg), roads)[2]}
        gone |= set(newly)
        left = [road for road in roads if id(road) not in gone]
        # 已建成、本身又被拆掉的方案路段不能再当作替代的路。
        built = [p for k, p in enumerate(pieces) if p.net == "road" and p.phase <= no
                 and not (k in twins and all(id(roads[j]) in gone for j in twins[k]))]
        removed = [(_road_points(r), half(r.get("prefab")) + ROAD_ACCESS_M) for r in newly.values()]

        def harm(extra: list[Piece]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            """只靠 extra 这些新路接替时：(和外部连接断开的路, 没有挨着的路的建筑)。"""
            after = _outside_linked(left, extra, outside)
            lost = [road for road in left if id(road) in before and id(road) not in after]
            nearby, lines, reach = _Nearby(), {}, {}
            for key, points, width in [*((("road", k), _road_points(r), half(r.get("prefab"))) for k, r in enumerate(left)),
                                       *((("piece", i), p.points, half(p.prefab)) for i, p in enumerate(extra))]:
                nearby.add(key, points)
                lines[key], reach[key] = points, width + ROAD_ACCESS_M
            widest = max(reach.values(), default=0.0)
            stranded = []
            for item, box in buildings:
                if not any(not _boxes_apart(points, [box[0]], limit + math.hypot(box[2], box[3]))
                           and _box_gap(box, points) <= limit for points, limit in removed):
                    continue
                around = nearby.within(box[0], math.hypot(box[2], box[3]) + widest)
                if not any(_box_gap(box, lines[key]) <= reach[key] for key, *_ in around):
                    stranded.append(item)
            return lost, stranded

        bad = _judge(report, phase, no)
        lost, stranded = harm(built)
        if lost:
            at = _along(_road_points(lost[0]), 0.5)
            bad("ROADWORK_DISCONNECTS", f"拆掉 {'、'.join(names)} 后有 {len(lost)} 段路与外部连接断开，如 {lost[0].get('prefab')}"
                                        f"（{at[0]:.0f}, {at[1]:.0f}）；同期补上连通的新路", names, no, count=len(lost))
        listed = {ref for w in works if w["phase"] == no for ref in w.get("with") or []}
        paired = [p for p in built if p.phase < no or p.source in listed]
        if len(paired) < len(built):  # 靠本期新路接替的，这些路须写进 with
            worse = [{id(x) for x in after} - {id(x) for x in now} for after, now in zip(harm(paired), (lost, stranded))]
            if any(worse):
                extra = sorted({p.source for p in built if p.phase == no and p.source not in listed})
                bad("ROADWORK_WITH_MISSING", f"拆掉 {'、'.join(names)} 后要靠本期新路接替，with 里列的不够；"
                                             f"把接替的新路写进 with，可选 {'、'.join(extra[:8])}", names, no)
        for public in (True, False):
            rows = [b for b in stranded if is_growable(b.get("prefab"), b.get("kind")) != public]
            if rows:
                text = "、".join(f"{b.get('prefab')}({b['position']['x']:.0f}, {b['position']['z']:.0f})" for b in rows[:4])
                (bad if public else report.warn)(
                    "ROADWORK_STRANDS_BUILDINGS", f"拆掉 {'、'.join(names)} 后 {len(rows)} 座{'公共设施' if public else '自长建筑'}"
                    f"没有挨着的路了：{text}", names, no, count=len(rows))


def _check_replaced_width(plan: dict[str, Any], snapshot: dict[str, Any], works: list[dict[str, Any]], phase: int | None,
                          report: _Report) -> None:
    """换成更宽的路会压到两旁的现有设施：每条改建一条，写清是哪几座、在哪、压进几米。自长建筑只计数。

    路口进口加宽（widens）只准换同宽的路，不会多压到东西，不在这里查。
    """
    facts, buildings, unknown = _fact_widths(snapshot), _buildings(snapshot), []
    for item in works:
        if item["action"] != "replace" or item.get("net") == "track" or phase is not None and item["phase"] < phase:
            continue
        new, pressed = _road_width(plan, facts, item["prefab"]), {}
        for seg in item["segments"]:
            old = _road_width(plan, facts, seg["prefab"])
            if new is None or old is None:
                unknown.append(item["id"])
                break
            if new <= old:
                continue
            line = _polyline(_segment_path(seg))
            for building, box in buildings:
                if not _boxes_apart(line, [box[0]], new / 2 + math.hypot(box[2], box[3])) \
                        and _box_gap(box, line) < new / 2 - ROAD_PRESS_TOLERANCE_M:
                    if is_growable(building.get("prefab"), building.get("kind")):
                        report.raze(building, item["phase"])
                        continue
                    row = pressed.setdefault(id(building), {
                        "prefab": building.get("prefab"), "at": [r1(box[0][0]), r1(box[0][1])], "depth_m": 0.0,
                        "critical": _is_critical(building.get("prefab"))})
                    row["depth_m"] = max(row["depth_m"], r1(new / 2 - _box_gap(box, line)))
        if pressed:
            rows = sorted(pressed.values(), key=lambda row: (not row["critical"], -row["depth_m"]))
            critical = sum(row["critical"] for row in rows)
            listed = "、".join(f"{row['prefab']}({row['at'][0]:.0f}, {row['at'][1]:.0f}) {row['depth_m']:.0f} m" for row in rows[:6])
            report.warn("ROADWORK_PRESSES_BUILDINGS",
                        f"{item['id']} 拓宽会压到现有设施 {len(rows)} 座" + (f"（其中关键设施 {critical} 座）" if critical else "")
                        + f"：{listed}{' 等' if len(rows) > 6 else ''}。能让就改线或换同宽的路；一般设施随改建拆除、不用还回去，"
                        "关键设施先在别处建好或拆后重放，遗迹地标不许拆", [item["id"]], item["phase"], count=len(rows), buildings=rows[:30])
    if unknown:
        report.warn("ROADWORK_WIDTH_UNKNOWN", f"{'、'.join(dict.fromkeys(unknown))} 缺路宽数据，没法数两旁会压到几座建筑",
                    list(dict.fromkeys(unknown)), phase)


def _check_upgrades(plan: dict[str, Any], pieces: list[Piece], snapshot: dict[str, Any], phase: int | None,
                    report: _Report) -> None:
    """现装桥的升级是覆盖写：整段路的升级、禁转和斑马线一起重写，所以按覆盖写来查次序和重叠。"""
    if "upgrades" not in plan:
        return
    roads = _existing_roads(snapshot) or []
    entries: list[tuple[str, int, list[tuple[list[Point], list[float] | None]], set[int]]] = []
    for item in sorted(plan["upgrades"], key=lambda u: u["phase"]):
        name, no = item["id"], item["phase"]
        bad = _judge(report, phase, no)
        taken: set[int] = set()  # 认到的现状路：两条升级认到同一段就是重叠
        if item.get("links"):
            spans = [(p.points, None) for p in pieces if p.source in item["links"]]
        else:
            spans = []
            for seg in item["segments"]:
                line, y = _polyline(_segment_path(seg)), seg.get("y")
                names = {p.casefold() for p in upgrade_prefabs(plan, seg, None)}
                hits = [(road, points) for road in roads if str(road.get("prefab")).casefold() in names
                        and road_along(line, points := _road_points(road), level_with(y, road))]
                taken |= {id(road) for road, _ in hits}
                found = [points for _, points in hits]
                if not (found and covers_line(line, found)) and not (phase is not None and no < phase):
                    bad("BAD_FIELD", f"{name}.segments 的 {seg['prefab']} {seg['from']}→{seg['to']} 在快照里找不到", [name], no)
                if any(runs_into(line, _polyline(_segment_path(torn))) and not _stacked(y, torn.get("y"))
                       for work in plan.get("roadworks") or []
                       if work["action"] == "demolish" and work.get("net", "road") == "road" and work["phase"] <= no
                       for torn in work["segments"]):
                    bad("BAD_FIELD", f"{name} 升级的路段到第 {no} 期已经拆掉", [name], no)
                spans.append((line, y))
        removing = {u["id"] for u in plan["upgrades"] if u.get("remove")}  # 拆和装同一段是改，不是覆盖
        if clash := next((other for other, _, theirs, held in entries if (other in removing) == (name in removing) and (taken & held
                          or any(runs_into(a, b) and not _stacked(y, z) for a, y in spans for b, z in theirs))), None):
            bad("UPGRADE_OVERLAP", f"{name} 与 {clash} 升级同一段路；现装桥覆盖写，后一条会抹掉前一条，合成一条", [name, clash], no)
        entries.append((name, no, spans, taken))
        lines = [line for line, _ in spans]
        ends = [end for line in lines for end in (line[0], line[-1])]
        redone = [_xz(j["at"]) for j in plan.get("junctions") or [] if j["phase"] == no and j.get("approaches")]
        for junction in plan.get("junctions") or []:
            at = _xz(junction["at"])
            if junction["phase"] < no and junction.get("approaches") and any(dist(at, end) <= SNAP_M for end in ends) \
                    and not any(dist(at, other) <= SNAP_M for other in redone):
                bad("UPGRADE_AFTER_JUNCTION", f"{name} 会抹掉 {junction['id']} 在第 {junction['phase']} 期设的禁转和斑马线；"
                                              "本期补一条同一路口的 junctions 重设", [name, junction["id"]], no)
        for work in plan.get("roadworks") or []:
            if work["action"] == "replace" and work["phase"] > no and any(
                    runs_into(line, _polyline(_segment_path(seg))) for line in lines for seg in work["segments"]):
                report.warn("UPGRADE_BEFORE_REPLACE", f"{name} 升级的路段在第 {work['phase']} 期被 {work['id']} 换型，"
                                                      "升级可能保不住", [name, work["id"]], no)
    if newer := [u["id"] for u in plan["upgrades"] if set(u["upgrades"]) & set(UPGRADE_NAMES_NEW) or u.get("remove")]:
        report.warn("UPGRADE_NEEDS_BRIDGE", f"{'、'.join(newer)} 含 {'、'.join(UPGRADE_NAMES_NEW)} 或要拆升级件，"
                                            "现装桥不支持，施工时记下不做", newer)
    if tram := [u["id"] for u in plan["upgrades"] if u.get("remove") and "tram" in u["upgrades"]]:
        report.warn("UPGRADE_REMOVES_TRAM", f"{'、'.join(tram)} 拆电车轨：离线不查现有电车线还通不通，到运输总览核对", tram)
    quiet = {ref for u in plan["upgrades"] if "soundBarrier" in u["upgrades"] and not u.get("remove") for ref in u.get("links") or []}
    homes = [_rect(z["rect"]) for z in plan.get("zones") or [] if "residential" in str(z["zone"]).lower()]
    loud = []
    for piece in pieces:
        if piece.net != "road" or piece.road_class != "expressway" or piece.source in quiet \
                or phase is not None and piece.phase < phase:
            continue
        for x0, z0, x1, z1 in homes:
            box = ((x0 + x1) / 2, (z0 + z1) / 2), (1.0, 0.0), (x1 - x0) / 2, (z1 - z0) / 2
            if _box_gap(box, piece.points) < NOISE_REACH_M:
                loud.append(piece.source)
                break
    if loud:
        loud = list(dict.fromkeys(loud))
        report.warn("NOISE_BARRIER_MISSING", f"快速路 {'、'.join(loud)} {NOISE_REACH_M:.0f} m 内有住宅分区，没有配 soundBarrier",
                    loud)


def existing_segments(snapshot: dict[str, Any], start: Point, end: Point) -> list[dict[str, Any]]:
    """沿现状路网从 start 走到 end 的最短路段串，朝行进方向排好，直接填进 segments。"""
    leaving: dict[Any, list[tuple[Any, dict[str, Any], bool]]] = defaultdict(list)
    places: dict[Any, Point] = {}
    for road in _existing_roads(snapshot) or []:
        points = _road_points(road)
        a, b = road["startNode"], road["endNode"]
        places[a], places[b] = points[0], points[-1]
        leaving[a].append((b, road, False))
        leaving[b].append((a, road, True))
    if not places:
        raise ValueError("DATA_MISSING: 快照缺 road_graph.roads")
    first, last = (min(places, key=lambda n: dist(places[n], p)) for p in (start, end))
    queue, seen, order = [(0.0, 0, first, [])], set(), 0
    while queue:
        cost, _, node, path = heapq.heappop(queue)
        if node == last:
            break
        if node in seen:
            continue
        seen.add(node)
        for other, road, back in leaving[node]:
            order += 1
            heapq.heappush(queue, (cost + polyline_length(_road_points(road)), order, other, [*path, (road, back)]))
    else:
        path = []
    if not path:
        raise ValueError("NOT_FOUND: 这两点之间沿现状道路走不通")
    if against := [road["prefab"] for road, back in path if back and (_is_oneway(road["prefab"]) or _is_ramp(road["prefab"]))]:
        raise ValueError(f"ONEWAY_REVERSED: --from 到 --to 逆着单行方向（{against[0]} 等 {len(against)} 段）；对调 --from、--to "
                         "再取，要翻向再把各段的 from、to 对调；两个方向混着的分开取")
    out = []
    for road, back in path:
        a, b = (road["end"], road["start"]) if back else (road["start"], road["end"])
        seg = {"prefab": road["prefab"], "from": [_r(a["x"]), _r(a["z"])], "to": [_r(b["x"]), _r(b["z"])]}
        if c := road.get("controls"):
            corners = [[_r(c[0]), _r(c[2])], [_r(c[3]), _r(c[5])]]
            seg["controls"] = corners[::-1] if back else corners
        if _is_num(a.get("y")) and _is_num(b.get("y")):
            seg["y"] = [_r(a["y"]), _r(b["y"])]
        if road.get("native"):
            seg["native"] = True
        out.append(seg)
    return out


def built_items(plan: dict[str, Any], snapshot: dict[str, Any]) -> set[str]:
    """快照里已经对得上现状路、轨道或建筑的方案条目编号（零散工单建的没有按期工单文件，只能这样认）。"""
    plan = plan_rework.expanded(plan)
    pieces, carried = _network(plan)
    terrain, found = _usable_terrain(snapshot), set()
    for net, existing in (("road", _existing_roads(snapshot)), ("track", _existing_tracks(snapshot))):
        if existing:
            found |= {pieces[i].source for i in _built(pieces, net, existing, terrain)}
    lots = extraction_lots(plan)
    view = {**plan, "facilities": [*plan.get("facilities", []), *lots]} if lots else plan
    placed = _check_prefab_data(view, pieces, _roads_by_id(plan, carried), _Report())
    for item in plan.get("roadworks") or []:
        roads = {"track": _existing_tracks, "road": _existing_roads}.get(item.get("net", "road"), lambda _: None)(snapshot)
        if roads is not None and all(roadwork_state(roadwork_expect(item, seg), roads)[0] == "built" for seg in item["segments"]):
            found.add(item["id"])
    return found | set(_standing(view, placed, snapshot)[0]) | _built_extractions(plan, placed, snapshot)


def _check_routes(plan: dict[str, Any], snapshot: dict[str, Any], report: _Report) -> None:
    """外部连接站点在不在，以及现装桥建不了的线路。"""
    listed = (snapshot.get("outside_connections") or {}).get("items") or []
    for line in plan.get("transit", []):
        name, no = line["id"], line["phase"]
        if line["type"] in ("ship", "ferry") and not line.get("cargo") and line.get("existing") is None:
            report.warn("LINE_NEEDS_BRIDGE", f"{name} 是客运 {line['type']} 线，要带 transitShipFerry 能力的桥才建得了；"
                        "没有这项能力时施工会跳过并写明", [name], no)
        for ref in (r for r in line["stops"] if r.startswith("@")):
            wanted, at = OUTSIDE_TYPES[line["type"]], outside_point(ref)
            if not any(wanted in (item.get("types") or []) and dist(at, (item["position"]["x"], item["position"]["z"]))
                       <= OUTSIDE_MATCH_M for item in listed):
                report.error("OUTSIDE_NOT_FOUND", f"{name}：快照里 {ref} 处 {OUTSIDE_MATCH_M:.0f} m 内没有 {wanted} 类型的外部连接",
                             [name], no)


def same_building(entry: dict[str, Any], building: dict[str, Any]) -> bool:
    """dezones.demolish 里的一条说的是不是快照里这座建筑：预制件同名、位置差不超过 1 m。"""
    at = building["position"]
    return (entry["prefab"].casefold() == str(building.get("prefab")).casefold()
            and dist(_xz(entry["at"]), (at["x"], at["z"])) <= 1.0)


def _check_dezones(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None,
                   reworked: frozenset[str] | set[str], report: _Report) -> None:
    dezones = plan.get("dezones") or []
    block = snapshot.get("buildings")
    listed_known = isinstance(block, dict) and isinstance(block.get("buildings"), list)
    buildings = _buildings(snapshot) if dezones else []


    for i, item in enumerate(dezones):
        name, no, rect = item["id"], item["phase"], _rect(item["rect"])
        x0, z0, x1, z1 = rect
        bad = _judge(report, phase, no)
        if (x1 - x0) * (z1 - z0) > DEZONE_MAX_HA * 1e4:
            bad("DEZONE_TOO_LARGE", f"{name} 有 {(x1 - x0) * (z1 - z0) / 1e4:.1f} ha，一次最多退 {DEZONE_MAX_HA:g} ha；拆成几条",
                [name], no)
        for other in dezones[:i]:
            if other["phase"] == no and _rects_overlap(rect, _rect(other["rect"])):
                bad("DEZONE_OVERLAP", f"{name} 与同期的 {other['id']} 退区框重叠", [name, other["id"]], no)
        for zone in plan.get("zones", []):
            # 连续施工先做各期退区再放地，更早分期还没放的地会盖掉退区结果。给了 phase 时更早分期已经放过。
            if zone["phase"] < no and (phase is None or zone["phase"] >= phase) and _rects_overlap(rect, _rect(zone["rect"])):
                bad("DEZONE_OVERLAP", f"{name} 要退的是更早分期 {zone['id']} 还没放的地；直接改 {zone['id']}，或 --phase 到它建成之后",
                    [name, zone["id"]], no)
        entries = item.get("demolish") or []
        if fixed := [e["prefab"] for e in entries if is_protected(e["prefab"])]:
            report.error("DEMOLISH_PROTECTED", f"{name}.demolish 里有地图自带的遗迹或地标 {'、'.join(fixed)}，拆了还不回去", [name], no)
        if name in reworked or phase is not None and no < phase:
            continue  # 已经拆过、退过：框里现在的楼是后长的
        if not listed_known:
            report.error("DATA_MISSING", f"快照缺 buildings，无法核对 {name} 框内的建筑", [name], no, field="snapshot.buildings")
            continue
        other = [e["prefab"] for e in entries if _is_critical(e["prefab"])
                 or any(same_building(e, b) and not is_growable(b.get("prefab"), b.get("kind")) for b, _ in buildings)]
        if other:
            report.error("DEZONE_NOT_GROWABLE", f"{name}.demolish 只能列长出来的住宅、商业、工业和办公建筑，不能列 {'、'.join(other)}",
                         [name], no)
        for b, _ in buildings:
            if is_growable(b.get("prefab"), b.get("kind")) and any(same_building(e, b) for e in entries):
                report.raze(b, no)
        area = ((x0 + x1) / 2, (z0 + z1) / 2), (1.0, 0.0), (x1 - x0) / 2, (z1 - z0) / 2
        inside = [b for b, box in buildings if b.get("kind") in GROWABLE_KINDS and not is_protected(b.get("prefab"))
                  and _overlaps(box, area) and not any(same_building(e, b) for e in entries)]
        # 更晚分期的框里，城市走着还会长楼和升级；轮到那一期再卡。
        add = report.warn if phase is not None and no > phase else report.error
        if fixed := [b for b in inside if not is_growable(b.get("prefab"), b.get("kind"))]:
            add("DEZONE_BUILDINGS", f"{name} 框内有设施（{', '.join(str(b['prefab']) for b in fixed[:3])}"
                f"{' 等' if len(fixed) > 3 else ''}），请缩小框", [name], no,
                buildings=[{"prefab": b.get("prefab"), "at": [b["position"]["x"], b["position"]["z"]]} for b in fixed])
        if left := [b for b in inside if b not in fixed]:
            found = [{"prefab": b.get("prefab"), "at": [b["position"]["x"], b["position"]["z"]]} for b in left]
            add("DEZONE_BUILDINGS", f"{name} 框内有 {len(left)} 栋建筑没列进 demolish（{', '.join(str(b['prefab']) for b in found[:3])}"
                f"{' 等' if len(found) > 3 else ''}）；退区默认只清空地，要拆就列进去（自长建筑不用另外报批），否则缩小框", [name], no, buildings=found)


def validate(plan: dict[str, Any], snapshot: dict[str, Any], phase: int | None = None,
             reworked: frozenset[str] | set[str] = frozenset(),
             done: frozenset[int] | set[int] = frozenset(), plan_path: str | Path | None = None) -> dict[str, Any]:
    """离线检查总规。返回 {ok, review_first[], others{}, downgraded, errors[], warnings[], stats}，errors 为空才算通过。

    review_first 是要先看的条目，others 是其余按代码的计数，见 plan_review.py。
    给了 phase 时，更早分期当作已经建成，本来是错误的降成警告并记进 downgraded；更晚分期用到的未购地块只作警告（以后再买），
    其余检查仍覆盖全部分期。phase 也可以是 plan_review.Phases，一次严查几期。
    不查的事：原版整座立交的匝道与周边的碰撞、特种桥的桥墩落点、公交寻路、长出的地块互相重叠、步道穿过分区框，这些由游戏在预演和施工时判定。道路与现有的
    自长建筑只按平面占地查，坡地上的挖填波及不到。

    reworked 是工单里已经发出过的 roadworks、dezones 编号：现场对不上原样是做过了，不算找不到。
    done 是已开工或已过的期号，它们的风向退界提醒合成一条。
    给了 plan_path 时另查市长意向书和 target（开局的大范围总规缺了报错，已在施工的只警告），和目标是按本图最大时的“以后加密要拆”。
    """
    report = _Report()
    report.errors += _format_errors(plan)
    if report.errors:
        return plan_review.result(report, None, phase)
    ours, theirs = identity_of(plan), identity_of(snapshot)
    if (ours["save_id"], ours["synthetic"]) != (theirs["save_id"], theirs["synthetic"]):
        report.error("IDENTITY_MISMATCH", f"方案属于 {ours['save_id']}（synthetic={ours['synthetic']}），快照属于 "
                     f"{theirs['save_id']}（synthetic={theirs['synthetic']}）")
    if plan.get("base_snapshot_sha256") and plan["base_snapshot_sha256"] != _snapshot_sha256(snapshot):
        report.warn("BASE_SNAPSHOT_CHANGED", "校验用的快照不是编制方案时的那一份")

    plan = plan_rework.expanded(plan)
    snapshot = plan_rework.prepared(plan, snapshot, sys.modules[__name__])
    pieces, carried = _base_network(plan)
    pieces, widened = _apply_widens(plan, pieces)
    roads = _roads_by_id(plan, carried)
    pieces = plan_rework.trimmed(plan, pieces, sys.modules[__name__])
    _check_roadworks(plan, pieces, snapshot, phase, reworked, report)
    _check_upgrades(plan, pieces, snapshot, phase, report)
    plan_tram.check_upgrades(plan, pieces, phase, report)
    _check_routes(plan, snapshot, report)
    _check_dezones(plan, snapshot, phase, reworked, report)
    listed = snapshot.get("road_graph") or {}
    clipped = (listed.get("roadsMatched") or 0) > len(listed.get("roads") or [])  # 现状路网没读全，绕行路线算不准
    today, snapshot = snapshot, _snapshot_after(plan, snapshot)  # 以下净空、接合、平交和压占都在改后的路网上查
    # 开采区的占位建筑并进设施清单参与占地类检查（view、placed）；已经建成的不再查现场。其余检查仍只看方案设施。
    lots = extraction_lots(plan)
    view = {**plan, "facilities": [*plan.get("facilities", []), *lots]} if lots else plan
    placed = _check_prefab_data(view, pieces, roads, report)
    sites = {key: site for key, site in placed.items() if key not in {lot["id"] for lot in lots}}
    plan_rework.check(plan, today, phase, reworked, pieces, sites, sys.modules[__name__], report)
    whole = plan, sites
    if moved := plan_rework.outlived(plan, sites, sys.modules[__name__]):
        plan, view = ({**p, "facilities": [f for f in p["facilities"] if f["id"] not in moved]} for p in (plan, view))
        placed, sites = ({key: site for key, site in s.items() if key not in moved} for s in (placed, sites))
    standing = _built_extractions(plan, placed, snapshot)
    if lots:
        view = {**plan, "facilities": [*plan.get("facilities", []), *(f for f in lots if f["id"] not in standing)],
                "extractions": [e for e in plan["extractions"] if e["id"] not in standing]}
    terrain = _usable_terrain(snapshot)
    if terrain is None:
        report.error("DATA_MISSING", "快照缺地形高程或水深，无法检查坡度与过水", field="snapshot.terrain")
    else:
        _check_grid_water(plan, terrain, report)
    built_sites, others = _standing(view, placed, snapshot)
    pressed = _check_facilities(view, pieces, placed, snapshot, terrain, built_sites, phase, report)
    _check_zone_facilities(plan, sites, phase, report)
    _check_groundwater(plan, sites, snapshot, built_sites, phase, report)
    _check_collisions(view, placed, built_sites, others, phase, report)
    _check_pollution(plan, sites, snapshot, phase, report, done)
    _check_pieces(plan, pieces, terrain, report)
    _check_dependencies(view, roads, report)
    joined = _check_network(plan, pieces, snapshot, sites, terrain, report)
    existing, tracks = _existing_roads(snapshot) or [], _existing_tracks(snapshot)
    contacts, built = joined or ([], {})
    ramps = _ramps(plan, pieces, built)
    if joined:
        graph = _merged_graph(pieces, existing, contacts, built)
        plan_tram.check_lines(plan, pieces, sites, roads, today, existing, tracks, graph, phase, report)
        _check_expressways(pieces, existing, graph, ramps, report)
        _check_node_spacing(plan, pieces, existing, graph, report)
        _check_road_shape(plan, pieces, existing, graph, built, ramps, terrain, report)
        _check_ramp_throats(pieces, built, terrain, report)
        _check_hierarchy(pieces, existing, built, graph, _hub_stubs(plan, pieces, sites, graph), snapshot, report)
        junction_map = _junction_map(graph, pieces, existing)
        lit = _signal_overrides(plan, junction_map)
        _check_signal_spacing(graph, pieces, report, lit)

        def graph_at(no: int) -> JunctionMap:
            """第 no 期建完时的路口：更晚分期的路当作还没有。"""
            later = {i: set() for i, piece in enumerate(pieces) if piece.phase > no}
            return junction_map if not later else _junction_map(
                _merged_graph(pieces, existing, contacts, {**built, **later}), pieces, existing)
        full_and_at = junction_map, functools.cache(graph_at)
        _check_junctions(plan, *full_and_at, phase, report)
        _check_widens(plan, widened, *full_and_at, snapshot, existing, terrain, phase, report)
        _check_unwidened(plan, pieces, junction_map, graph[3], lit, snapshot, phase, report)
    laid = {**built, **_built(pieces, "track", tracks or [], terrain)}  # 现场已按方案修好的路和轨道
    _check_scenery(view, pieces, placed, snapshot, terrain, laid, built_sites, phase, report)
    _check_road_press(view, pieces, roads, placed, existing, terrain, built, built_sites, others, pressed, phase, report)
    plan_clearance.check_over_facilities(view, pieces, placed, roads, existing, tracks, terrain, laid, built_sites, others, phase,
                                         report)
    plan_piers.check_piers(plan, pieces, existing, tracks, snapshot, terrain, laid, placed, built_sites, others, phase, report)
    plan_piers.check_power(view, pieces, snapshot, terrain, laid, placed, built_sites, others, phase, report)
    reached = plan_clearance.check_depot_ends(plan, pieces, sites, snapshot, tracks, laid, built_sites, phase, report)
    slope = _slope_at(terrain) if terrain else None
    _check_extractions(plan, view, placed, snapshot, terrain, slope, pieces, existing, others, phase, report)
    cables = plan_piers.power_edges(snapshot, "ground cable")
    raised = plan_piers.raised_cables(plan, pieces, snapshot, placed, built_sites, others)
    _check_layers(plan, pieces, existing, tracks, cables, terrain, contacts, built, ramps, sites, phase, report, raised)
    plan_clearance.check_station_cables(plan, pieces, sites, snapshot, tracks, cables, terrain, built_sites, phase, report, raised)
    _check_same_ends(pieces, report)
    _check_zero_edges(plan, pieces, existing, laid, contacts, report)
    _check_covered(pieces, report)
    doubled: dict[tuple[str, str], list[str]] = defaultdict(list)
    for piece, other in carried:
        doubled[piece.source, other.source].append(piece.base)
    for (grid, other), edges in doubled.items():
        edges = list(dict.fromkeys(edges))
        report.warn("EDGE_SHARED", f"{grid} 有 {len(edges)} 条边全部或部分与 {other} 重合，重合的部分只按 {other} 修一次", [grid, other], edges=edges)
    _check_track_nodes(plan, pieces, existing, tracks or [], sites, terrain, built, report)
    _check_zones(view, pieces, placed, snapshot, report)
    plan_buildings.check(whole[0], today, phase, report, pieces, whole[1], reworked)
    population = (snapshot.get("city_overview") or {}).get("population")
    _check_tia(plan, population if _is_num(population) else None, phase, report)
    _check_reserves(view, pieces, placed, report)
    _check_tiles(view, pieces, placed, snapshot, phase, report)
    _check_changes(plan, snapshot, phase, report)
    cover = _zone_cover(plan, pieces, existing, built)
    _check_zone_cover(plan, cover, phase, report)
    stats = plan_stats(plan, pieces, cover)
    if others is not None:  # 按快照数；施工时又长出来的以工单为准
        razed = Counter(report.razed.values())
        for row in stats["phases"]:
            row["growables_demolished"] = razed[row["phase"]]
    if joined:
        _check_dead_ends(plan, pieces, existing, snapshot, sites, terrain, built, stats["phases"], phase, report)
    _check_labor(plan, stats["phases"], snapshot, phase, report)
    resources = _check_resources(plan, snapshot, terrain, slope, report)
    if resources:
        stats["resources"] = resources
    plan_completeness.check(plan, snapshot, report, phase=phase, pieces=pieces, sites=sites, standing=built_sites,
                            graph=graph if joined else None, tracks=tracks, cover=cover, stats=stats["phases"],
                            estimate=_estimate, reached=reached)
    if plan_path is not None:
        _check_brief(plan, plan_path, snapshot, report)
    # 以下两项只添警告（和 stats.unscheduled），放在最后，不动前面的结论。
    waiting = plan_completeness.unscheduled(plan, report, phase=phase, pieces=pieces, sites=sites,
                                            level_gap=LEVEL_GAP_M)
    if waiting is not None:
        stats["unscheduled"] = waiting
    plan_footpath.check(plan, pieces, sites, existing, tracks, terrain, laid, others, ramps[0], junction_map if joined else None, phase, report)
    if joined and not clipped:
        _check_unused(plan, pieces, existing, snapshot, sites, terrain, contacts, built, built_sites, ramps[0], phase, report)
    return plan_review.result(report, stats, phase)


def _check_brief(plan: dict[str, Any], plan_path: str | Path, snapshot: dict[str, Any], report: _Report) -> None:
    import mayor_brief  # 放在这里：mayor_brief 也要用本模块
    if gap := mayor_brief.opening_gap(plan, plan_path):
        opening, missing = gap
        if opening:
            report.error("BRIEF_MISSING", f"开局总规先问市长意向书并写明目标，缺了不能登记。{missing}")
        else:
            report.warn("BRIEF_MISSING", f"这座城市已经有批准的分期，只提醒：{missing}。"
                        "下次改版时在新版方案里补，批准过的原件不要改")
    if ha := mayor_brief.densify_ha(plan, plan_path, snapshot):
        report.warn("DENSIFY_LATER", f"目标是按本图最大规模，但平地上还排了 {ha:.0f} ha 低密、中密住宅或低层商业办公，"
                    "以后加密要拆。市长要保留低密的片区在意向书里用 --keep-low 登记")
    if kept := mayor_brief.landscape_overlap(plan, plan_path):
        report.warn("KEEP_OVERLAP", "分区排进了市长要保留的景观框：" + "、".join(f"{i} 约 {ha:.0f} ha" for i, ha in kept.items())
                    + "。挪开分区，或请市长改框", list(kept))


# ------------------------------------------------------------------ 资源与开采区

def _area_points(polygon: list[Point], step: float = AREA_STEP_M) -> list[Point]:
    """多边形里按 step 对齐世界坐标取格心；小到一个格心都没有时取第一个角点。"""
    x0, z0, x1, z1 = _bbox(polygon)
    found = [p for i in range(math.floor(x0 / step), math.ceil(x1 / step))
             for j in range(math.floor(z0 / step), math.ceil(z1 / step))
             if point_in_polygon(p := ((i + 0.5) * step, (j + 0.5) * step), polygon)]
    return found or [polygon[0]]


def _slope_at(terrain: dict[str, Any]) -> Any:
    """点 → 坡度百分比，口径同 zone_fill。"""
    res, low, cell = terrain["resolution"], float(terrain["worldMin"]), float(terrain["cellSize"])
    grid = _slope_grid([terrain["heights"][n * res:(n + 1) * res] for n in range(res)], cell)

    def at(p: Point) -> float:
        col, row = (min(res - 1, max(0, int((v - low) / cell))) for v in p)
        return grid[row][col] or 0.0
    return at


def _resource_layer(snapshot: dict[str, Any], kind: str) -> tuple[Any, list[tuple[float, float, float, float]]] | None:
    """某类资源的富集判定和富集格矩形；图层缺或不完整返回 None。"""
    name = RESOURCE_TYPES[kind]
    grid = snapshot.get("resources") if name == "ore" else (snapshot.get("resource_maps") or {}).get(name)
    if not isinstance(grid, dict) or name == "ore" and grid.get("resource") != "ore":
        return None
    res, low, cell, values = (grid.get(k) for k in ("resolution", "worldMin", "cellSize", "values"))
    if not (_is_int(res) and res > 0 and _is_num(low) and _is_num(cell) and cell > 0 and isinstance(values, list)
            and len(values) == res * res and all(map(_is_num, values))):
        return None
    top = max(values)
    floor = RICH_SHARE * top if top > 0 else math.inf

    def rich(p: Point) -> bool:
        col, row = (int((v - low) // cell) for v in p)
        return 0 <= col < res and 0 <= row < res and values[row * res + col] >= floor

    cells = [(low + (n % res) * cell, low + (n // res) * cell, low + (n % res + 1) * cell, low + (n // res + 1) * cell)
             for n, value in enumerate(values) if value >= floor]
    return rich, cells


def _built_extractions(plan: dict[str, Any], sites: dict[str, Site], snapshot: dict[str, Any]) -> set[str]:
    """快照里同名占位建筑已经带着开采区、位置对得上的，就是建成了。"""
    block = snapshot.get("specialized_areas")
    owners = [(str(owner.get("prefab")).casefold(), (owner["position"]["x"], owner["position"]["z"]))
              for area in (block.get("existingAreas") or [] if isinstance(block, dict) else [])
              if isinstance(owner := area.get("owner"), dict) and isinstance(owner.get("position"), dict)]
    return {e["id"] for e in plan.get("extractions", []) if e["id"] in sites and any(
        name == e["variant"].casefold() and dist(at, sites[e["id"]].at) <= SAME_BUILDING_M for name, at in owners)}


def _bad_shape(polygon: list[Point]) -> str | None:
    n = len(polygon)
    edges = list(zip(polygon, polygon[1:] + polygon[:1]))
    if any(dist(a, b) < 1.0 for a, b in edges):
        return "有相邻两角不到 1 m"
    if any(_cross(*edges[i], *edges[j]) for i in range(n) for j in range(i + 2, n) if (i, j) != (0, n - 1)):
        return "边与边自交"
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in edges)) / 2
    return f"面积只有 {area / 1e4:.2f} ha，不足 {AREA_MIN_M2 / 1e4:g} ha" if area < AREA_MIN_M2 else None


def _check_extractions(plan: dict[str, Any], view: dict[str, Any], sites: dict[str, Site], snapshot: dict[str, Any],
                       terrain: dict[str, Any] | None, slope: Any, pieces: list[Piece], existing: list[dict[str, Any]],
                       others: list[dict[str, Any]] | None, phase: int | None, report: _Report) -> None:
    """开采区的形状与现场。view 里只有还没建的开采区；与分区的重叠对已建成的也查。"""
    if not plan.get("extractions"):
        return
    wanted = {e["id"] for e in view["extractions"]}
    block = snapshot.get("specialized_areas")
    block = block if isinstance(block, dict) else {}
    placeholders = block.get("placeholders")
    if wanted and not isinstance(placeholders, list):
        report.warn("DATA_MISSING", "快照缺开采区清单，没有核对占位建筑名称、解锁状态和最大半径；请用带开采区清单的桥重新采集",
                    sorted(wanted), field="snapshot.specialized_areas")
    unbounded: list[str] = []
    ground = [p for p in pieces if p.net == "road" and max(abs(p.e1), abs(p.e2)) < LEVEL_GAP_M]
    zones = [(z["id"], _rect(z["rect"])) for z in plan.get("zones", [])]
    when = {item["id"]: item["phase"] for name in ("zones", "facilities", "extractions") for item in plan.get(name, [])}
    when.update((piece.source, piece.phase) for piece in pieces)
    for n, item in enumerate(plan["extractions"]):
        item_id, no, kind = item["id"], item["phase"], item["type"]
        judge = _judge(report, phase, no)

        def clash(text: str, hits: dict[str, str]) -> None:
            """压住的东西各归各的期：两样里后建的那一期。"""
            parts: dict[int, dict[str, str]] = defaultdict(dict)
            for key, what in hits.items():
                parts[max(no, when.get(key, no))][key] = what
            for at, part in sorted(parts.items()):
                listed = "、".join(f"{what} {key}" for key, what in list(part.items())[:5])
                _judge(report, phase, at)("EXTRACTION_OVERLAP", f"{item_id}{text}的开采区压住 {len(part)} 处：{listed}。挪动或缩小多边形",
                                          [item_id, *(key for key, what in part.items() if what in ("分区", "设施", "开采区", "规划道路"))], at)

        polygon = [_xz(p) for p in item["polygon"]]
        outline, box = polygon + polygon[:1], _bbox(polygon)
        site = sites.get(item_id)
        lot = _lot_box(extraction_lots(plan)[n], site) if site else None
        hits: dict[str, str] = {}  # 被压住的编号或名字 → 叫法
        for zone_id, rect in zones:
            x0, z0, x1, z1 = rect
            if _clipped_area(polygon, rect) > 64.0 or lot and _overlaps(
                    lot, (((x0 + x1) / 2, (z0 + z1) / 2), (1.0, 0.0), (x1 - x0) / 2, (z1 - z0) / 2)):
                hits[zone_id] = "分区"
        if item_id not in wanted:
            if hits:
                clash("（已建成）", hits)
            continue

        match = None
        if isinstance(placeholders, list):
            found = [p for p in placeholders if isinstance(p, dict) and p.get("type") == kind
                     and item["variant"].casefold() in str(p.get("name")).casefold()]
            if len(found) == 1 and str(found[0].get("name")).casefold() == item["variant"].casefold():
                match = found[0]
                if match.get("locked"):
                    report.warn("VARIANT_LOCKED", f"{item_id} 的占位建筑 {item['variant']} 尚未解锁，施工到该期前须达到里程碑",
                                [item_id], no)
            else:
                names = [str(p.get("name")) for p in placeholders if isinstance(p, dict) and p.get("type") == kind]
                judge("UNKNOWN_VARIANT", f"{item_id} 的 variant {item['variant']!r} 须是清单里 {kind} 类唯一匹配的占位建筑全名；"
                      f"可选：{'、'.join(names) or '无'}", [item_id], no)
        shape = _bad_shape(polygon)
        if shape:
            judge("EXTRACTION_SHAPE", f"{item_id} 的开采区多边形{shape}，游戏会拒绝", [item_id], no)
            continue
        if site:
            radius = match.get("maxRadius") if match else None
            far = max(dist(site.at, p) for p in polygon)
            if _is_num(radius):
                if radius > 0 and far > radius:
                    judge("EXTRACTION_RADIUS", f"{item_id} 的角点离占位建筑最远 {far:.0f} m，{item['variant']} 只许 {radius:.0f} m 以内",
                          [item_id], no)
            elif far > EXTRACTOR_REACH_M:
                judge("EXTRACTION_RADIUS", f"{item_id} 的角点离占位建筑最远 {far:.0f} m，读不到最大半径时超过 {EXTRACTOR_REACH_M:g} m "
                                           "不放行：缩小多边形，或换清单带最大半径的桥重新采集", [item_id], no)
            elif match:
                unbounded.append(item_id)
        samples = _area_points(polygon)
        need, name = match.get("requireNaturalResource") if match else None, item["variant"].casefold()
        # 畜牧、采石不靠地图资源，桥对这两种也报 requireNaturalResource=true（特拉普 2026-12-25），以品种为准。
        exempt = need is False or "livestock" in name or "stone" in name or need is None and kind == "fish" and "inland" in name
        if not exempt:
            layer = _resource_layer(snapshot, kind)
            if layer is None:
                judge("DATA_MISSING", f"快照缺{RESOURCE_LABELS[kind]}图层，没法核对 {item_id} 的资源够不够", [item_id], no,
                      field=f"snapshot.resource:{RESOURCE_TYPES[kind]}")
            else:
                share = sum(map(layer[0], samples)) / len(samples)
                if share < COVER_ERROR:
                    judge("RESOURCE_MISSING", f"{item_id} 的开采区只有 {share:.0%} 落在富集的{RESOURCE_LABELS[kind]}上，建了采不到东西",
                          [item_id], no)
                elif share < COVER_WARN:
                    report.warn("RESOURCE_THIN", f"{item_id} 的开采区只有 {share:.0%} 落在富集的{RESOURCE_LABELS[kind]}上", [item_id], no)
        if terrain is not None:
            dry = [p for p in samples if _water_depth(terrain, p) <= WATER_DEPTH_M]
            # 靠鱼资源的渔业品种本来就画在水上。
            if not (kind == "fish" and not exempt) and len(samples) - len(dry) > WET_SHARE * len(samples):
                judge("AREA_IN_WATER", f"{item_id} 的开采区有 {1 - len(dry) / len(samples):.0%} 在水里", [item_id], no)
            if site and any(slope(p) > STEEP_PCT and _water_depth(terrain, p) <= WATER_DEPTH_M for p in site.cells):
                judge("EXTRACTION_STEEP", f"{item_id} 的占位建筑压在超过 {STEEP_PCT:g}% 的坡上", [item_id], no)
            steep = sum(slope(p) > STEEP_PCT for p in dry)
            if steep > STEEP_SHARE * len(samples):
                report.warn("EXTRACTION_STEEP", f"{item_id} 的开采区有 {steep / len(samples):.0%} 的坡度超过 {STEEP_PCT:g}%", [item_id], no)

        def within(area: Box) -> bool:
            return point_in_polygon(area[0], polygon) or any(_point_gap(area, p) == 0 for p in samples)

        for f in view["facilities"]:
            if f["id"] != item_id and f["id"] in sites and f["place"] != "stop" and within(_lot_box(f, sites[f["id"]])):
                hits[f["id"]] = "设施"
        for other in plan["extractions"][n + 1:]:
            theirs = [_xz(p) for p in other["polygon"]]
            if other["id"] in wanted and any(point_in_polygon(p, theirs) for p in samples):
                hits[other["id"]] = "开采区"
        for area in block.get("existingAreas") or []:
            nodes = [(p["x"], p["z"]) for p in area.get("nodes") or []]
            center = (area["center"]["x"], area["center"]["z"]) if area.get("center") else None
            if (nodes and any(point_in_polygon(p, nodes) for p in samples)) or (center and point_in_polygon(center, polygon)):
                hits[f"现有开采区({area.get('prefab')})"] = "开采区"
        for building in others or []:
            at = building["position"]["x"], building["position"]["z"]
            size = building.get("lotMeters") or {}
            wide, deep = size.get("width") or 0.0, size.get("depth") or 0.0
            reach = math.hypot(wide, deep) / 2
            if not (box[0] - reach <= at[0] <= box[2] + reach and box[1] - reach <= at[1] <= box[3] + reach):
                continue
            if lot and _point_gap(lot, at) == 0:  # 压在自己占地上的由占地碰撞检查报
                continue
            if within(_box(at, float(building.get("facingDegrees") or 0), wide, deep)):
                ruin = str(building.get("prefab")).casefold().startswith(SCENERY_PREFIX)
                hits[f"{building.get('prefab')}({at[0]:.0f}, {at[1]:.0f})"] = "地图遗迹" if ruin else "现有建筑"

        def covers(points: list[Point]) -> bool:
            """路的中线进了多边形，整个路面就伸进去超过半宽。"""
            return any(point_in_polygon(p, polygon) and _nearest(outline, p)[0] > ROAD_PRESS_TOLERANCE_M
                       for p, _ in _samples(points, CELL_M))

        for piece in ground:
            if covers(piece.points):
                hits[piece.source] = "规划道路"
        for road in existing:
            points = _road_points(road)
            x0, z0, x1, z1 = _bbox(points)
            if road.get("partOfBuilding") or x0 > box[2] or x1 < box[0] or z0 > box[3] or z1 < box[1] or not covers(points):
                continue
            middle = _along(points, 0.5)
            height = _road_height(road, 0.5)
            surface = sc._terrain_height_at(terrain, *middle)[0] if terrain else None
            if height is None or surface is None or abs(height - surface) < LEVEL_GAP_M + _relief(terrain, middle):
                hits[f"{road.get('prefab')}({middle[0]:.0f}, {middle[1]:.0f})"] = "现有道路"
        if hits:
            clash(" ", hits)
        for reserve in plan.get("reserves", []):
            if abs(sc.Z_LAYER_OFFSETS_M[reserve.get("z_layer") or "0m"]) < LEVEL_GAP_M:
                held = [_xz(p) for p in reserve["polygon"]]
                if any(point_in_polygon(p, held) for p in samples):
                    report.error("RESERVE_CONFLICT", f"{item_id} 的开采区占用了留白 {reserve['id']}（{reserve['kind']}）",
                                 [item_id], no, reserve=reserve["id"])
    if unbounded:
        report.warn("DATA_MISSING", "开采区清单没给最大半径，超半径要到放置之后重画时才会被桥拒绝", unbounded,
                    field="snapshot.specialized_areas.placeholders[].maxRadius")


def _check_resources(plan: dict[str, Any], snapshot: dict[str, Any], terrain: dict[str, Any] | None, slope: Any,
                     report: _Report) -> dict[str, dict[str, float]]:
    """逐类资源对账，警告分区压资源和大范围总规漏写用法。富集格按 4×4 子格取样。"""
    declared = {r["type"]: r for r in plan.get("resource_use", [])}
    zones = [(z["id"], _rect(z["rect"])) for z in plan.get("zones", [])]
    digs: dict[str, list[list[Point]]] = defaultdict(list)
    for item in plan.get("extractions", []):
        digs[item["type"]].append([_xz(p) for p in item["polygon"]])
    dug = [polygon for group in digs.values() for polygon in group]
    for kind, use in declared.items():
        if use["use"] == "develop" and not digs[kind]:
            report.warn("RESOURCE_USE_UNBUILT", f"{use['id']} 写了开发{RESOURCE_LABELS[kind]}，方案里却没有 {kind} 的开采区",
                        [use["id"]], field="resource_use", resource=kind)
    if terrain is None:
        return {}
    large = sum((x1 - x0) * (z1 - z0) for _, (x0, z0, x1, z1) in zones) / 1e4 >= consultation.LARGE_PLAN_HA
    tiles = _map_tiles(snapshot)
    owned = None if tiles is None else [(b["minX"], b["minZ"], b["maxX"], b["maxZ"]) for b in (t["bounds"] for t in tiles if t["owned"])]
    lots = []
    for building in (snapshot.get("buildings") or {}).get("buildings") or []:
        at, size = building.get("position") or {}, building.get("lotMeters") or {}
        if _is_num(at.get("x")) and _is_num(at.get("z")) and _is_num(size.get("width")) and _is_num(size.get("depth")):
            box = _box((at["x"], at["z"]), float(building.get("facingDegrees") or 0), size["width"], size["depth"])
            lots.append((_bbox(_corners(box)), box))

    def meets(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    def inside(at: dict[str, Any], rect: tuple[float, float, float, float]) -> bool:
        return rect[0] <= at.get("x", math.nan) <= rect[2] and rect[1] <= at.get("z", math.nan) <= rect[3]

    # 框里已经有房子的分区算已建：改不了，不该叫规划局移位。
    positions = [b.get("position") or {} for b in (snapshot.get("buildings") or {}).get("buildings") or []]
    positions = [at for at in positions if _is_num(at.get("x")) and _is_num(at.get("z"))]
    settled = {zone_id for zone_id, rect in zones if any(inside(at, rect) for at in positions)}

    out: dict[str, dict[str, float]] = {}
    for kind, label in RESOURCE_LABELS.items():
        layer = _resource_layer(snapshot, kind)
        if layer is None:
            continue
        count: dict[str, int] = defaultdict(int)
        spare: list[Point] = []  # 还能拿来开采的子格中心
        pressed: dict[str, float] = defaultdict(float)
        covered, built, share = 0.0, 0.0, 0.0
        for rect in layer[1]:
            step = (rect[2] - rect[0]) / 4
            share = step * step / 1e4
            near = [(zone_id, z) for zone_id, z in zones if meets(rect, z)]
            holes = [polygon for polygon in dug if meets(rect, _bbox(polygon))]
            if kind != "fish":
                if near:
                    covered += _covered_m2(rect, [z for _, z in near])
                    if kept := [z for zone_id, z in near if zone_id in settled]:
                        built += _covered_m2(rect, kept)
                    for zone_id, (x0, z0, x1, z1) in near:
                        pressed[zone_id] += max(0.0, min(x1, rect[2]) - max(x0, rect[0])) * max(0.0, min(z1, rect[3]) - max(z0, rect[1]))
                standing = [box for bounds, box in lots if meets(rect, bounds)]
            have = None if owned is None else [t for t in owned if meets(rect, t)]
            for i in range(4):
                for j in range(4):
                    p = rect[0] + (i + 0.5) * step, rect[1] + (j + 0.5) * step
                    count["rich"] += 1
                    mined = any(point_in_polygon(p, polygon) for polygon in holes)
                    count["developed"] += mined
                    wet = _water_depth(terrain, p) > WATER_DEPTH_M
                    if kind == "fish":
                        if wet and not mined and (have is None or any(t[0] <= p[0] <= t[2] and t[1] <= p[1] <= t[3] for t in have)):
                            spare.append(p)
                        continue
                    zoned = any(z[0] <= p[0] <= z[2] and z[1] <= p[1] <= z[3] for _, z in near)
                    count["zoned"] += zoned
                    if wet or slope(p) > STEEP_PCT or have is not None and not any(
                            t[0] <= p[0] <= t[2] and t[1] <= p[1] <= t[3] for t in have):
                        continue
                    count["buildable"] += 1
                    if not (zoned or mined or any(_point_gap(box, p) == 0 for box in standing)):
                        spare.append(p)
        columns = ("rich", "developed") if kind == "fish" else ("rich", "buildable", "developed", "zoned")
        out[kind] = {f"{name}_ha": round(count[name] * share, 1) for name in columns}
        if kind != "fish":
            out[kind]["free_ha"] = round(len(spare) * share, 1)
        if kind in UNDER_ZONE_TYPES and covered / 1e4 >= UNDER_ZONE_MIN_HA:
            over = [zone_id for zone_id in pressed if pressed[zone_id] > 0]
            worst = sorted((zone_id for zone_id in over if zone_id not in settled), key=lambda z: -pressed[z])
            movable, kept = (covered - built) / 1e4, built / 1e4
            report.warn("RESOURCE_UNDER_ZONE", f"分区压住富集的{label} {covered / 1e4:.0f} ha：未建可移位 {movable:.0f} ha（{len(worst)} 个分区"
                        + (f"，最多的是 {'、'.join(worst[:3])}" if worst else "")
                        + f"），已建 {kept:.0f} ha（{len(over) - len(worst)} 个分区，框里已有房子）。"
                        "资源不要压在城区下：未建的移位或先开采后转用，确需压占的在提案写明放弃的资源", worst[:3],
                        resource=kind, area_ha=round(covered / 1e4, 1), movable_ha=round(movable, 1), built_ha=round(kept, 1),
                        zones=len(over))
        free = len(spare) * share
        if large and kind not in declared and not digs[kind] and free >= UNPLANNED_MIN_HA:
            buckets: dict[tuple[int, int], list[Point]] = defaultdict(list)
            for p in spare:
                buckets[math.floor(p[0] / 1000), math.floor(p[1] / 1000)].append(p)
            spots = [[round(sum(p[0] for p in group) / len(group)), round(sum(p[1] for p in group) / len(group))]
                     for group in sorted(buckets.values(), key=len, reverse=True)[:2]]
            where = "、".join(f"({x}, {z})" for x, z in spots)
            what = f"已购地块内富集水面约 {free:.0f} ha" if kind == "fish" else f"富集、可建又没被占的约 {free:.0f} ha"
            report.warn("RESOURCE_USE_MISSING", f"大范围总规没写{label}怎么用：{what}，最集中在 {where}。"
                        f"在 resource_use 里写 develop、hold 或 none（附原因），或画开采区", field="resource_use", resource=kind,
                        area_ha=round(free, 1), spots=spots)
    return out


# ------------------------------------------------------------------ 对比、出图、批准

def compare(plans: list[dict[str, Any]], snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """同口径并排输出各方案的统计；给了快照就附上校验结论。"""
    owners = {(i["save_id"], i["synthetic"]) for i in map(identity_of, plans)}
    if len(owners) != 1:
        raise ValueError("IDENTITY_MISMATCH: 参与对比的方案不属于同一个存档")
    rows = []
    for plan in plans:
        errors = _format_errors(plan)
        if errors:
            raise ValueError(f"BAD_PLAN: {plan.get('proposal_id')}：{errors[0]['message']}")
        stats = plan_stats(plan)["phases"]
        total: dict[str, Any] = {key: round(sum(s[key] or 0 for s in stats), 2) for key in
                                 ("road_km", "facilities", "zone_ha", "transit_lines", "population_add_max")}
        for key in ("net_km", "facilities_by_service", "capacity", "zone_ha_by_density"):
            merged: dict[str, float] = defaultdict(float)
            for s in stats:
                for name, value in s[key].items():
                    merged[name] += value
            total[key] = {name: round(value, 2) for name, value in sorted(merged.items())}
        # 这些设施没有能力读数，capacity 比实际少，不能直接拿来比较。
        total["capacity_missing"] = [item for s in stats for item in s["capacity_missing"]]
        row = {"proposal_id": plan["proposal_id"], "title": plan.get("title"), "plan_sha256": plan_sha256(plan),
               "total": total, "phases": stats}
        if snapshot is not None:
            result = validate(plan, snapshot)
            row["valid"] = result["ok"]
            row["phases"] = result["stats"]["phases"]  # 有现状路网才算得出能用的分区面积
            row["error_codes"] = sorted({e["code"] for e in result["errors"]})
            row["warning_codes"] = sorted({w["code"] for w in result["warnings"]})
        rows.append(row)
    return {"plans": rows}


_ZONE_KINDS = ("residential", "commercial", "industrial", "office", "mixed")


def render_input(plan: dict[str, Any], snapshot: dict[str, Any], only: str | None = None,
                 side: str | None = None) -> dict[str, Any]:
    """现状快照叠加方案，转成 render_planning_map.py 的输入。

    给 only（roadworks 或 dezones 编号）和 side（old、new）时出这一处的对比图：同一范围，old 是现状，new 是改后加配套新路，
    退区的 new 是清掉以后加本期及以后划的区。
    """
    errors = _format_errors(plan)
    if errors:
        raise ValueError(f"BAD_PLAN: {errors[0]['message']}")
    ours, theirs = identity_of(plan), identity_of(snapshot)
    if (ours["save_id"], ours["synthetic"]) != (theirs["save_id"], theirs["synthetic"]):
        raise ValueError("IDENTITY_MISMATCH: 方案与快照不属于同一个存档")
    plan = plan_rework.expanded(plan)
    snapshot = plan_rework.prepared(plan, snapshot, sys.modules[__name__])
    work, cleared, label = None, None, "拟建／未施工"
    if only is None:
        snapshot = _snapshot_after(plan, snapshot)  # 拟建图上要拆的路不再画
    else:
        work = next((w for w in plan.get("roadworks") or [] if w["id"] in (only, f"{only}/cut")), None)
        cleared = next((d for d in plan.get("dezones") or [] if d["id"] == only), None)
        if work is None and cleared is None or side not in ("old", "new"):
            raise ValueError("UNKNOWN_REF: --only 须是 roadworks、roundabouts 或 dezones 编号，--side 须是 old 或 new")
        label = f"{only} {'现状' if side == 'old' else '改后（未施工）'}"
        links, zones = set(), []
        if side == "new" and work is not None:
            links = set(work.get("with") or [])
            snapshot = _snapshot_after({"roadworks": [work]}, snapshot)
        elif side == "new":
            zones = [z for z in plan.get("zones", []) if z["phase"] >= cleared["phase"]
                     and _rects_overlap(_rect(z["rect"]), _rect(cleared["rect"]))]
        plan = {**plan, "links": [link for link in plan.get("links", []) if link["id"] in links],
                **{name: [] for name in ("grids", "facilities", "transit", "reserves", "widens")}, "zones": zones}
    view = sc.render_view(snapshot)
    pieces, carried = _network(plan)
    roads = _roads_by_id(plan, carried)
    sites = {f["id"]: _site(plan, f, roads) for f in plan.get("facilities", [])}
    planned_roads = [{"id": p.op_id, "class": p.road_class, "points": p.points,
                      "geometry_fidelity": sc.GEOMETRY_FIDELITY_OBSERVED} for p in pieces if p.net == "road"]
    transit = view.get("transit") or {}
    lines = [{"type": "rail", "points": p.points} for p in pieces if p.net == "track"]
    lines += [{"type": "rail" if t["type"] == "train" else t["type"], "name": t.get("name") or t["id"],
               "points": [outside_point(ref) or sites[ref].at for ref in t["stops"]]} for t in plan.get("transit", [])
               if t.get("existing") is None]
    zones, notes = [], []
    for z in plan.get("zones", []):
        x0, z0, x1, z1 = _rect(z["rect"])
        zones.append({"kind": next((k for k in _ZONE_KINDS if k in z["zone"].lower()), "other"),
                      "polygon": [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]})
    for reserve in plan.get("reserves", []):
        zones.append({"kind": "other" if reserve["kind"] == "corridor" else "park", "polygon": reserve["polygon"]})
        x0, z0, x1, z1 = _bbox([_xz(p) for p in reserve["polygon"]])
        notes.append({"x": (x0 + x1) / 2, "z": (z0 + z1) / 2, "text": f"留白 {reserve['id']}"})
    stops = [{"type": f["service"], "name": f["id"], "x": sites[f["id"]].at[0], "z": sites[f["id"]].at[1]}
             for f in plan.get("facilities", []) if f["place"] == "stop"]
    notes += [{"x": sites[f["id"]].at[0], "z": sites[f["id"]].at[1], "text": f"拟建 {f['id']} {f['service']}·{f['phase']}期"}
              for f in plan.get("facilities", []) if f["place"] != "stop"]
    everything = [p for piece in pieces for p in piece.points] + [s.at for s in sites.values()] \
        + [_xz(p) for z in zones for p in z["polygon"]]
    if work is not None:
        lines = [_polyline(_segment_path(seg)) for seg in work["segments"]]
        everything = [p for line in lines for p in line]  # 两张图按同一组现状线取范围
        verb = "拆" if work["action"] == "demolish" else f"改为 {work['prefab']}"
        for seg, line in zip(work["segments"], lines):
            x, z = _along(line, 0.5)
            notes.append({"x": x, "z": z, "text": f"{only} {seg['prefab']} {verb}"})
        lines = []
    elif cleared is not None:
        x0, z0, x1, z1 = _rect(cleared["rect"])
        everything = [(x0, z0), (x1, z1)]  # 两张图按退区框取范围
        zones.append({"kind": "other", "polygon": [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]})
        listed = cleared.get("demolish") or []
        note = f"{only} 退区后" if side == "new" else f"{only} 现状，拆 {len(listed)} 栋" if listed else f"{only} 现状，只清空地"
        notes.append({"x": (x0 + x1) / 2, "z": z1 + 24, "text": note})
        if side == "old":  # 要拆的楼按占地画出来，编号同工单步骤
            for i, entry in enumerate(listed, 1):
                at = _xz(entry["at"])
                box = next((b for item, b in _buildings(snapshot) if dist(at, b[0]) <= 1.0
                            and str(item.get("prefab")).casefold() == entry["prefab"].casefold()), None)
                if box:
                    a, b, c, d = _corners(box)
                    zones.append({"kind": _ZONE_KINDS[0], "polygon": [list(a), list(b), list(d), list(c)]})
                notes.append({"x": at[0], "z": at[1], "text": f"拆{i}"})
    frame = None
    if everything:
        x0, z0, x1, z1 = _bbox(everything)
        frame = {"x0": x0 - 200, "z0": z0 - 200, "x1": x1 + 200, "z1": z1 + 200}
    stops = [*(transit.get("stops") or []), *stops]
    if only is not None:  # 范围外的站名不会被裁掉，会把对比图撑得很大
        stops = [s for s in stops if frame["x0"] <= s.get("x", math.inf) <= frame["x1"]
                 and frame["z0"] <= s.get("z", math.inf) <= frame["z1"]]
    return {
        # 不带 revision：出图脚本据此按参考图处理，驾驶舱不会把拟建图当成现状图。
        "save_id": ours["save_id"], "run_id": ours["run_id"], "synthetic": ours["synthetic"],
        "city": f"{plan.get('title') or plan['proposal_id']}（{label}）", "bounds": frame or view.get("bounds"),
        "terrain": view.get("terrain") or {}, "roads": [*(view.get("roads") or []), *planned_roads], "zones": zones,
        "transit": {"lines": [*(transit.get("lines") or []), *lines], "stops": stops},
        "annotations": notes,
    }


def approve(plan: dict[str, Any], phases: list[int], approved_by: str, evidence: str,
            previous: dict[str, Any] | None = None, t0: list[str] | None = None,
            compare_files: dict[str, list[str]] | None = None, gap: list[str] | None = None) -> dict[str, Any]:
    """登记市长已作出的批准。方案没变时并入之前批准的分期，变了就只认这一次。

    t0 是市长点名批的 T0 条目，compare_files 给每一条附新旧对比图，记文件指纹。gap 是同意先拆后建、中间停用的搬迁编号。
    """
    if not clean_id(approved_by) or not clean_id(evidence):
        raise ValueError("APPROVAL_INCOMPLETE: 须写明批准人和证据（市长原话或记录位置）")
    known = {p["no"] for p in plan["phases"]}
    if not phases or not set(phases) <= known:
        raise ValueError(f"UNKNOWN_PHASE: 方案的分期是 {sorted(known)}")
    sha = plan_sha256(plan)
    record = {"plan_sha256": sha, "phases": sorted(set(phases)), "approved_by": approved_by.strip(),
              "evidence": evidence.strip(), "approved_at": now_iso()}
    earlier = previous or {}
    same = earlier.get("plan_sha256") == sha
    kept = earlier.get("phases", []) if same else []
    named = _t0_record(plan, t0 or [], compare_files or {}, earlier if same else {})
    gaps = {item for item, _ in plan_rework.gap_items(plan)}
    if unknown := sorted(set(gap or []) - gaps):
        raise ValueError(f"UNKNOWN_GAP: {'、'.join(unknown)} 不是先拆后建的搬迁")
    if gaps:
        named["gap"] = sorted({*((earlier.get("gap") or []) if same else []), *(gap or [])})
    out = {"schema_version": 1, "proposal_id": plan["proposal_id"], "save_id": identity_of(plan)["save_id"],
           "synthetic": identity_of(plan)["synthetic"], **record, "phases": sorted({*kept, *record["phases"]}),
           "records": [*earlier.get("records", []), {**record, **named}], **named}
    # 市长另外定的放量口径和容许堵点不随加批丢掉；换了方案号、存档或演练标志的不带。
    if carried := {key: earlier[key] for key in ("zoning_release", "jam_tolerance") if key in earlier}:
        if all(earlier.get(key) == out[key] for key in ("proposal_id", "save_id", "synthetic")):
            out.update(carried)
        else:
            print(f"原批准文件是别的方案或存档的，{'、'.join(carried)} 没有带过来，市长要用须重新登记", file=sys.stderr)
    pilot = earlier.get("zoning_pilot")
    if (same and all(earlier.get(key) == out[key] for key in ("proposal_id", "save_id", "synthetic"))
            and earlier.get("synthetic") is out["synthetic"] is False
            and isinstance(pilot, dict) and _is_int(pilot.get("phase")) and pilot["phase"] in kept
            and pilot.get("plan_sha256") == sha):
        # 同版加批保留原授权原件。使用时仍由 zoning_pilot.scope 按实际清单确认全部范围。
        out["zoning_pilot"] = pilot
    return out


def check_approval(plan: dict[str, Any], approval: dict[str, Any] | None, phase: int) -> str | None:
    """本期是否可以施工；可以返回 None，否则返回以错误码开头的原因。"""
    if not isinstance(approval, dict):
        return "APPROVAL_MISSING: 没有批准文件"
    if approval.get("plan_sha256") != plan_sha256(plan):
        return "APPROVAL_STALE: 批准之后方案改过，须重新报批"
    if not all(isinstance(approval.get(k), str) and approval[k].strip() for k in ("approved_by", "evidence")):
        return "APPROVAL_INCOMPLETE: 批准文件缺批准人或证据"
    phases = approval.get("phases")
    if not isinstance(phases, list) or not _is_int(phase) or phase not in [p for p in phases if _is_int(p)]:
        return f"PHASE_NOT_APPROVED: 第 {phase} 期没有批准"
    wanted = [item for item, no in t0_items(plan) if no == phase]
    if wanted:
        named = approval.get("t0") if isinstance(approval.get("t0"), list) else []
        if unnamed := [item for item in wanted if item not in named]:
            return (f"T0_APPROVAL_MISSING: {'、'.join(unnamed)} 拆改快速路、主干路或现有设施的加建件，"
                    "批准文件须点名（approve --t0）")
        images = approval.get("compare") if isinstance(approval.get("compare"), dict) else {}
        parts = {item["id"] for item in plan.get("building_upgrades") or []}  # 同 _t0_record：只有拆加建件不要图，环岛写的是原编号
        if bare := [item for item in dict.fromkeys(wanted) if item not in parts and not _two_images(images, item)]:
            return f"COMPARE_MISSING: {'、'.join(bare)} 缺新旧两张对比图（approve --compare 编号=图片，旧、新各写一次）"
    listed = approval.get("t0") if isinstance(approval.get("t0"), list) else []
    if unnamed := [item for item, no in plan_rework.named_items(plan) if no == phase and item not in listed]:
        return f"DEMOLISH_NOT_NAMED: {'、'.join(unnamed)} 要拆现有设施或水电管线，批准文件须点名（approve --t0，不用对比图）"
    return plan_rework.gap_problem(plan, approval, phase)


def frozen_differences(base: dict[str, Any], plan: dict[str, Any], phases: list[int]) -> list[dict[str, Any]]:
    """已开工各期在两版方案里的差异。比的是方案原文，键顺序和数组顺序不计。"""
    wanted = set(phases)
    if not wanted <= {p["no"] for p in base["phases"]}:
        raise ValueError(f"UNKNOWN_PHASE: 已批准方案的分期是 {sorted(p['no'] for p in base['phases'])}")
    tables = {}
    for name in ("phases", "links", "grids", "facilities", "zones", "districts", "transit", "extractions", "widens", "junctions",
                 "settings", "removals", "tiles", "roadworks", "upgrades", "dezones", "relocations", "roundabouts", *plan_buildings.REQUIRED):
        key, at = ("no", "no") if name == "phases" else ("id", "phase")
        old, new = ({item[key]: item for item in side.get(name, [])} for side in (base, plan))
        ids = [i for i in dict.fromkeys([*old, *new]) if {old.get(i, {}).get(at), new.get(i, {}).get(at)} & wanted]
        tables[name] = old, new, ids
    # 节点不分期：取这几期道路用到的。
    old, new = ({n["id"]: n for n in side.get("nodes", [])} for side in (base, plan))
    links_old, links_new, links = tables["links"]
    used = [side[i][end] for i in links for side in (links_old, links_new) if i in side for end in ("from", "to")]
    tables["nodes"] = old, new, list(dict.fromkeys(used))

    def text(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    out = []
    for name, (old, new, ids) in tables.items():
        for item_id in ids:
            a, b = old.get(item_id), new.get(item_id)
            if a is None or b is None:
                out.append({"kind": name, "id": item_id, "change": "added" if a is None else "removed"})
            elif text(a := {**a, "changed_to": None}) != text(b := {**b, "changed_to": None}):  # changed_to 只登记现场换过的路型，不改要建什么
                out.append({"kind": name, "id": item_id, "change": "changed",
                            "fields": {k: [a.get(k), b.get(k)] for k in sorted({*a, *b}) if text(a.get(k)) != text(b.get(k))}})
    return out


def changed_to_differences(base: dict[str, Any], plan: dict[str, Any], phases: list[int]) -> list[dict[str, Any]]:
    """已开工各期里 changed_to 的变化。它不改要建什么，不算差异，但会让施工跳过这条路，单列给人看。"""
    old = {link["id"]: link.get("changed_to") or [] for link in base.get("links", [])}
    return [{"id": link["id"], "phase": link["phase"], "prefab": link["prefab"], "was": old.get(link["id"], []), "now": now}
            for link in plan.get("links", []) if link["phase"] in phases
            and (now := link.get("changed_to") or []) != old.get(link["id"], [])]


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    # 不认缩写选项：命令白名单按完整写法放行，--ou 这类缩写会绕过去。
    parser = argparse.ArgumentParser(description="全城总规：校验、对比、出图输入、批准登记", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate", allow_abbrev=False, help="离线校验")
    p.add_argument("--phase", type=plan_review.parse_phases, default=None,
                   help="准备施工的分期，可写几期（如 38,58,89-99），这些期都按没建严查；更早的其余分期当作已建，更晚分期的未购地块只作警告")
    r = sub.add_parser("render-input", allow_abbrev=False, help="转成 render_planning_map.py 的输入")
    for command in (p, r):
        command.add_argument("--plan", required=True)
        command.add_argument("--snapshot", required=True)
    r.add_argument("--only", help="只出这一处改建、环岛或退区（roadworks、roundabouts、dezones 编号）的对比图，配 --side")
    r.add_argument("--side", choices=("old", "new"), help="old 现状，new 改后")
    s = sub.add_parser("segments", allow_abbrev=False, help="沿现状路网取两点之间的路段，填进 roadworks 或 upgrades")
    s.add_argument("--snapshot", required=True)
    s.add_argument("--from", dest="start", required=True, help="x,z")
    s.add_argument("--to", dest="end", required=True, help="x,z")
    c = sub.add_parser("compare", allow_abbrev=False, help="并排对比多份方案")
    c.add_argument("--plans", nargs="+", required=True)
    c.add_argument("--snapshot", default=None, help="给了就附上各方案的校验结论")
    k = sub.add_parser("check-built", allow_abbrev=False, help="核对已开工各期与已批准方案逐字一致")
    k.add_argument("--plan", required=True)
    k.add_argument("--base", required=True, help="开工时依据的已批准方案")
    k.add_argument("--phases", type=int, nargs="+", required=True, help="已开工的分期")
    k.add_argument("--approval", default=None, help="批准文件（默认 --base 同目录的 <proposal_id>.approval.json）")
    for command in (p, r, c, k, s):
        command.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认标准输出）")
    a = sub.add_parser("approve", allow_abbrev=False, help="登记市长已作出的批准")
    a.add_argument("--plan", required=True)
    a.add_argument("--phases", type=int, nargs="+", required=True)
    a.add_argument("--approved-by", required=True)
    a.add_argument("--evidence", required=True)
    a.add_argument("--t0", nargs="+", default=[], metavar="编号", help="市长点名批准的 T0 条目，以及要拆的设施、水电管线和搬迁")
    a.add_argument("--gap", nargs="+", default=[], metavar="编号", help="市长同意先拆后建、中间停用的搬迁（全城只能放一座的）")
    a.add_argument("--compare", action="append", default=[], metavar="编号=图片", help="T0 条目的新旧对比图，可重复")
    a.add_argument("--base", help="上次批准的方案原件；内容没变的分期不追溯会诊")
    a.add_argument("--without-consultation", metavar="市长原话", help="市长明确免会诊时写原话，会记进批准文件；市长事项照查")
    a.add_argument("--snapshot", help="气象读数对过表时按读到的风向判退界；不给按风向未知算")
    args = parser.parse_args(argv)
    mayor: list[str] = []  # 要给市长看的清单，登记成不成都带出来
    said: list[str] = []  # 本次按市长已经答复放行的
    try:
        if args.command == "compare":
            dump_json(compare([load_plan(path) for path in args.plans],
                              load_json(args.snapshot) if args.snapshot else None), args.out)
            return 0
        if args.command == "segments":
            ends = [_xz([float(v) for v in text.split(",")]) for text in (args.start, args.end)]
            dump_json({"segments": existing_segments(load_json(args.snapshot), *ends)}, args.out)
            return 0
        plan = load_plan(args.plan)
        if args.command == "check-built":
            base = load_plan(args.base)
            approval = Path(args.approval or Path(args.base).with_name(f"{base.get('proposal_id')}.approval.json"))
            record = load_json(str(approval)) if approval.is_file() else {}
            sha = plan_sha256(base)
            matched = [r for r in (record, *(record.get("records") or [])) if r.get("plan_sha256") == sha]
            if not matched:
                raise ValueError(f"BASE_NOT_APPROVED: {args.base} 不在批准文件 {approval} 里")
            # 同一版方案可能分几次批，取这些记录的分期并集；没批过的期不能当作已开工的依据。
            unapproved = sorted(set(args.phases) - {no for r in matched for no in r.get("phases") or []})
            if unapproved:
                raise ValueError(f"PHASE_NOT_APPROVED: 批准文件 {approval} 里这一版方案没有批准第 {unapproved} 期")
            differences = frozen_differences(base, plan, args.phases)
            dump_json({"ok": not differences, "phases": sorted(set(args.phases)), "base_sha256": sha,
                       "plan_sha256": plan_sha256(plan), "differences": differences,
                       "changed_to": changed_to_differences(base, plan, args.phases)}, args.out)
            return 2 if differences else 0
        if args.command == "validate":
            snapshot = load_json(args.snapshot)
            orders = Path(args.plan).resolve().parent.parent / "work-orders"
            result = validate(plan, snapshot, args.phase, sent_changes(plan, orders, snapshot),
                              consultation.passed_phases(plan, args.plan), plan_path=args.plan)
            print(plan_review.text(result), file=sys.stderr)  # 标准输出留给 JSON
            dump_json({"proposal_id": plan.get("proposal_id"), "plan_sha256": plan_sha256(plan), **result}, args.out)
            return 0 if result["ok"] else 2
        if args.command == "render-input":
            dump_json(render_input(plan, load_json(args.snapshot), args.only, args.side), args.out)
            return 0
        errors = _format_errors(plan)
        if errors:
            raise ValueError(f"BAD_PLAN: {errors[0]['message']}")
        base = consultation.approved_base(load_json(args.base), args.plan, plan, plan_sha256) if args.base else None
        consulted = {"problems": [], "required": False}
        snapshot = None
        if not identity_of(plan)["synthetic"]:  # 演练方案不会诊
            snapshot = consultation.load_snapshot(args.snapshot, plan)
            import mayor_brief
            if (gap := mayor_brief.opening_gap(plan, args.plan)) and gap[0]:
                raise ValueError(f"BRIEF_MISSING: 开局总规先问市长意向书并写明目标。缺：{gap[1]}")
            if why := mayor_brief.unchecked_resources(plan, args.plan, snapshot, set(args.phases)):
                raise ValueError(f"BRIEF_RESOURCE_UNCHECKED: {why}。重采带资源图层的快照，用 --snapshot 带上")
            consulted = consultation.check(plan, args.phases, args.plan, base=base, snapshot=snapshot)
            mayor = consultation.pending(plan, args.plan, args.phases, snapshot)
            said = consultation.answered(plan, args.plan, consulted.get("phases", []))
        unsettled = consulted.get("mayor_problems") or []
        missing = [p for p in consulted["problems"] if p not in unsettled]
        waived = (args.without_consultation or "").strip()
        if unsettled or missing and not waived:  # 免会诊只免各局的会诊
            head = ("免会诊只免各局的会诊，市长事项照查。缺：" if waived else
                    f"要会诊（{'、'.join(consulted['major'])}）。其中已批过的内容，带 --base <上次批准的方案原件> 再登记。缺："
                    if consulted["major"] else "有要市长定的事没了结：")
            raise ValueError(f"CONSULTATION_INCOMPLETE: 第 {'、'.join(map(str, consulted['phases']))} 期" + head
                             + "；".join(unsettled if waived else consulted["problems"]))
        target = Path(args.plan).with_name(f"{plan['proposal_id']}.approval.json")
        previous = load_json(str(target)) if target.is_file() else None
        images: dict[str, list[str]] = defaultdict(list)
        for pair in args.compare:
            name, _, image = pair.partition("=")
            images[name].append(image)
        approval = approve(plan, args.phases, args.approved_by, args.evidence, previous, args.t0, images, args.gap)
        # 批过的各期内容指纹跨版本保留；没到会诊门槛的另记，以后和新期合起来算。
        passed = consultation.approved_digests(plan, args.plan, base)
        small = dict((previous or {}).get("below_threshold") or {})
        now = {str(no): consultation.phase_digest(plan, no) for no in args.phases}
        if not identity_of(plan)["synthetic"]:
            if consulted["required"]:
                small = {no: digest for no, digest in small.items() if int(no) not in consulted["phases"]}
            else:
                small.update({str(no): consultation.phase_digest(plan, no) for no in consulted["phases"]})
        approval.update(approved_phases={**passed, **now}, below_threshold=small)
        if waived and not identity_of(plan)["synthetic"]:
            approval["records"][-1]["consultation"] = {"waived": waived, "missing": missing}
        elif consulted["required"]:
            approval["records"][-1]["consultation"] = {"file": consulted["file"], "sha256": consulted["sha256"],
                                                       "agents": sorted(consulted["agents"])}
        if held := consultation.registered_holds(plan, args.plan, snapshot):
            approval["records"][-1]["mayor_hold"] = held
        dump_json(approval, str(target))
        outlook = _Report()
        _check_tia(plan, None, None, outlook)
        outlook.warnings = [w for w in outlook.warnings if w["phase"] in args.phases]
        roads = Counter(piece.phase for piece in _base_network(plan_rework.expanded(plan))[0] if piece.net == "road")
        for no in sorted(no for no in roads if no not in approval["phases"] and no < max(args.phases)):
            outlook.warn("EARLIER_PHASE_UNAPPROVED", f"第 {no} 期没有登记，却排着 {roads[no]} 段路：不先建完，后面各期都编不了单。"
                         "已经建成的不用管；不打算先建的，改到后面的期", (), no)
        dump_json({"ok": True, "file": str(target), "phases": approval["phases"], "plan_sha256": approval["plan_sha256"],
                   "warnings": outlook.warnings,
                   "mayor": {"count": len(mayor), "items": mayor, "answered": said}})
        return 0
    except (OSError, ValueError) as exc:
        dump_json({"ok": False, "error": str(exc), **({"mayor": {"count": len(mayor), "items": mayor}} if mayor else {})})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
