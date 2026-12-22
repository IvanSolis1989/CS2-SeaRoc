# 01 高速、高架与路网骨架（road-network-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。本机 Steam build `26983845`，对应 [1.7.0f1 官方补丁](https://store.steampowered.com/news/app/949230/view/704412002724873322)。2026-12-20 的封板适用当时版本。
> 生效模式：全模式（finite / unlimited）；每次回报首行声明当前锁定模式，模式未锁定前不得派发建设类提案。
> 尺度与边界：1 格 = 8 m，1 格² = 64 m²，最大可生长地块 6×6 格；本册只管路网功能分级/几何骨架/立交匝道/曲线保真/Z 轴分层/连通冗余。信号与路口控制、单行/车道/限速政策、事故养护归 15；停车/慢行运营归 03；公交轨道归 02；陆路货运归 04；港口机场与船舶飞机归 14；生态韧性归 09；应急响应归 13。
> 加载纪律：仅本册 + `INDEX.md` 仲裁金字塔；标准/论文只按 §2 转换卡定性使用；工程构造与无字段指标一律按 §6 排除。

## 0. 核心思想

- **功能分级—接入连续谱**：道路等级由“网络地位 + 交通功能 + 沿线服务功能”决定；等级越高机动性/连续流越高、沿线开口越少，等级越低可达性与沿街服务越强。快速路控出入、主干路保通过少开口、次干路集散、支路到发；接入管理是道路等级、沿街用地与出入口层级的系统匹配，不是单点禁开口。[概念参考: FHWA HFC 2023 §2.2.1；国标概念: CJJ 37-2012 3.1.1]
- **网络连续性**：快速路接同级或主干集散，支路优先接次干路或本地网。先用 `road_graph` 核连接，再用实际方向和替代路径核可驶性。
- **分合流与回堵**：复核主线、匝道和辅路是否保持实际可驶方向、是否在同一入口过密叠加分合流；用 `traffic` 瓶颈和 `vehicles.queueHeads` 查主线回堵与转移后的新瓶颈。
- **慢行接续**：在实际道路和 `pathways` 上核对人行道、过街、自行车道和公交站点。保持地面接续，路口改造后查既有步行和服务车路径是否仍通。
- **线形视觉连续**：线形应顺适、均衡、少极限组合，避免急弯接陡坡、短直线反复转向、隧道洞口内外突变；现实半径/视距/纵坡数值不是 CS2 字段，真实曲线线形必须截图复核。[概念参考: CJJ 129-2009 6 章；CJJ 221-2015 5–6 章；机制: ENDPOINTS_ONLY]
- **地下道路系统观**：地下道路是城市路网与地下空间体系的一部分，不是独立“快通道”；洞口/匝道必须与地面路网层级衔接、避开交叉口功能区与排队回溢，并按层位与周边地下设施协调。CS2 只模拟隧道资产、Z 轴与洞口拓扑，不模拟通风/防灾/管线工程。[概念参考: CJJ 221-2015 3.2/6 章；机制: Z 轴 + 人工接管]
- **冗余**：通过 `audit_road_hierarchy.py` 定位割边和割点。应急和跨河通道按项目 T1 检查独立替代路径，确认真实车辆方向。
- **Braess / 伪悖论 / 回溢**：并非所有加路、加匝道或开捷径都改善系统；新增通道可能诱导需求或把瓶颈推移，短路段与下游供给不足会把排队反压上游甚至锁死路口。先存基准档。工具支持且适用才做 `dryRun`，需预演但工具不支持的步骤标 `[人工接管]`。改后同口径复测，按项目回滚规则处理恶化。[概念参考: 论文 #01/#07/#22/#30；机制: traffic/vehicles]
- **T0/T1 优先与规划公平**：拆改建成区、主干路、立交、桥隧、滨水/地形与开启桥属 T0 人类市长审批；消防、救护、垃圾清运、公交、服务车与生命线通道优先于小汽车效率，避免把拥堵转移到居住区或弱势片区。[规则: INDEX 仲裁金字塔；机制: cities2-kb]

## 1. CS2 实际机制与字段

### 1.1 路网快照与字段真值

- `cs2_road_graph` 的道路段直读 `start`/`end` 的 `x,y,z`、`startNode`/`endNode`、`prefab`、`length`、`flowPercent` 和 `volume`；路口读 `roadsConnected`、`trafficLights`、`roundabout` 等。`allNets=true` 可单独抽查轨道和步道网络；`cs2_list_roads` 的 x/z 降级路径无高程。道路等级、匝道属性和局部可驶方向须结合资产和图上走向。 [源码: `RequestHandlers.Vehicles.cs` 的 road graph 响应；`mcp-server/src/index.ts` 的 `cs2_road_graph`]
- 快照块：`roads`、`road_graph`、`traffic`、`vehicles`、`terrain`、`gridmaps`、`zoning`、`buildings` 等；体检必须 `--profile full` 且 19 个必选块齐全、计数一致；缺块或自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`，不放行。[工具: validate_snapshot_schema.py；run_audit.py]
- 观测口径：`traffic` 提供全城 flow、低流量道路、每路流量/四时段与游戏标记的瓶颈车道；`vehicles` 提供按车型统计、等待原因（Signal/Crossing/Oncoming 等）、`queueHeads`、`deadlocks`；`road_graph` 提供拓扑与是否有信号灯/环岛。[机制: cities2-kb Traffic；研究: §8]
- **盲区**：v/c、米制排队长度、逐车道通行限制、道路/轨道磨损或维护量、信号相位和配时不在 `road_graph`/`traffic`/`vehicles` 的已锁定响应中。需要数值时记 `UNOBSERVABLE_MANUAL_CHECK`；只有面板或其他可核来源实际展示的数据才可补证。

### 1.2 道路资产族与可操作附件

- **道路选型**：原版含普通、单向、不对称、分隔、步行街及高速等资产族，速度和车道以选定资产与面板为准。既有资料里的速度档和 `Highway rules` 不能替代 1.7.0f1 的具体资产核对；锁定路网接口无逐段限速字段。 [本机百科: Roads、Road Types]
- **路口**：`cs2_set_junction_control` 按节点执行可用模式，不能设置相位或逐车道限速。交通灯、环岛逐点读 `trafficLights` 与 `roundabout`，从实际资产和节点确认适用性。1.7 编辑器的 `Car Lane` 车辆类型限制与 `Net Object Restrictions` 供资产创建使用。 [本机百科: Traffic Lights；官方补丁 Editor]
- **编辑与替换**：1.7.0f1 原版新增平行副本网侧切换、定向道路的反向和 Replace 中的翻转/反向。锁定 MCP `cs2_replace_road` 的 `invert` 仅翻转绘制方向；替换会重建车道和区划格，拓宽可能碰到既有建筑。手改或施工后复核转向、出入口、人行接续、分区格与受影响线路。 [官方补丁；`mcp-server/src/index.ts`: cs2_replace_road]
- 地形与坡度：`cs2_terrain` 提供高程插值与坡度基础；`find_buildable_zone.py` 默认 `core_slope_pct=6`、`terrace_slope_pct=12`、`max_slope_pct=12`、最短边 320 m、`top_k=5`；旧参数 `min_side_cells` 仍按采样格计。整城快照的采样格宽 56 m，看不出陡坎，候选进总规前用 `--review-live` 做 8 m 复核。快照带地块归属时，默认候选只含已购地块，需购地的在 `purchase_candidates`。脚本只剔除输入里显式给出的走廊，不读注册表。[工具: find_buildable_zone.py；机制: terrain]

### 1.3 立体、曲线与 Z 轴机制

- 几何保真：`cs2_road_graph` 的道路端点含 `x,y,z` 与真实长度，但未提供 Bezier 控制点 b/c；`road_centerline_geometry=ENDPOINTS_ONLY` 仅缺曲线控制点，不是缺 y（`cs2_list_roads` 仅 x/z 属降级）；无几何数据时 `UNOBSERVABLE`。端点弦线可验证拓扑与真实长度，不得用于曲线线形、视距、噪声距离、货运穿区或视觉合规判断。[机制: cities2-kb；工具: source_contract.py]
- Z 轴基准：`z_offset = road.y − terrain_height(x,z)`，起终点分别计算；`source_contract.z_layer_from_road_y` 按 ±2.0 m 容差映射最近语义层，输出 `OK`/`AMBIGUOUS_LAYER`/`OUT_OF_TOLERANCE`/`UNKNOWN`；缺地形或标高记 `UNKNOWN`，不得用绝对海拔或中点代替。[工具: source_contract.py；研究: cs2-traffic-mechanics]
- 游戏可建高程实用边界约相对地形 -30..+60 m（随版本/地形变化、无脚本常量，以游戏面板实测为准）；越界或连续大坡/大填大挖属 `[人工接管]`；`z_layer` 仍只取六层：+20 m/+10 m/0 m/-10 m/-20 m/-30 m。[研究: cs2-traffic-mechanics；工具: spatial_registry.py]
- `spatial_registry.py`：anchors/corridors/districts 登记与 `check X Z [--z-layer]`；登记时必须给 `--z-layer`，漏填即拒绝写入；`check` 缺 `--z-layer` 或走廊没记高度层时，对 XY 相交走廊保守阻断；两种结果都不能替代实测标高与显式分层登记。[工具: spatial_registry.py]

### 1.4 工具、身份与审批边界

- `audit_road_hierarchy.py` 读取归一化的 `nodes`/`edges`、开口、用地和外部连接。原生道路图的 `road_graph.roads[]`、`junctions[]` 经契约归一化。可选的 `v_c`、实测 `queue_m` 和货运流需另有取证。由 v/c 估出的 `estimated_queue_m` 仅作诊断。`right_in_right_out`、`signalized`、`opening` 等标记须与资产/实景对照。[工具: audit_road_hierarchy.py]
- 身份/版本：显式 `--save-id`/`--run-id`/`--synthetic`/`--revision`；人类手改曲线、立交、隧道、桥、地形或开启桥后必须递增 `revision` 并全量重扫，旧 revision 的 audit、2D 地图与 `spatial-registry` 空间项失效，不得增量拼接；模式画像跨 revision 持久，但 current 产物必须同 revision。[规则: 身份契约；工具: run_audit.py]
- 角色边界：road-network-agent 只出几何方案、≤20 行提案卡与审计解读；施工由 builder-ops 持工单锁执行；出图与多模态复核由 carto-visual-inspector；重大争议与新标准由 redteam-auditor 独立复核；规划局与主控不得直接调用 CS2 写工具。[规则: AGENTS §0–§1]

## 2. 核验依据与来源索引

- **本机证据**：本机百科 `roads`、`roadtypes`、`roadzones`、`trafficlights`、`roadmaintenancedepot`、`pathways`，及锁定 `cs2_road_graph`/`cs2_replace_road` 响应和工具定义。
- 道路、节点和匝道的标准与论文 [道路几何阅读笔记](../standards/reading-notes/01-road-geometry.md)、[交通流与路网论文](../papers/reading-notes/01-traffic-flow-networks.md)、[转换卡](../standards/CS2_CONVERSION_MAP.md)。
- **维护**：本机百科的 Road Maintenance Depot 负责道路维修、除雪与清除残骸，需保持车辆可达。1.7 官方说明里的轨道道砟、路面磨损图样与道路边纹为视觉更新；园区养护车辆改走道路，园区效率和出车阈值由 12 册核对。锁定接口只可按车辆类型、等候和路段交通做诊断，不能推断轨面磨损或道路修复量。
- **工具检查**：公交/出租车停靠与路侧设施要在同一断面核查；1.7.0f1 会阻止挡住道路或步道连接的站点及挡在现有站点处的新接入。提示出现时移站位或改接入，复核真实网络连通。 [官方补丁 Gameplay]
- 工具常量与施工审批采用项目政策；门禁本身不改变原版游戏，也不证明具体资产能落地。

## 3. 路网分级、几何、立交匝道与接入规则

### 3.1 四级功能分级与 CS2 资产映射（概念/国标参考）

| 层级 | CS2 资产近似 | 功能与接入原则 | 规划参考/工具T4 | 禁止与审批 |
|---|---|---|---|---|
| 快速路 | Highways 类资产、桥隧、高架、匝道 | 连续通过，主线经立交和匝道转换 | `min_expressway_opening=1000 m` 为工具 T4 开口筛查；核查同走廊与能否顺向并入 | 禁止主线平交、支路直连、高密沿街开口、公交停靠和路内停车；核心道路改拆走 T0/System 2 |
| 主干路 | 多车道/分隔道路 | 连接主要片区，兼顾通过和必要集散；支路优先经次干路接入 | T4 `min_arterial_spacing=400 m`、`min_arterial_opening=150 m`；按 15 复核信号、转向与过街 | 支路直连即记 `LOCAL_DIRECTLY_CONNECTS_ARTERIAL`；已实施右进右出仍需人工例外审批；避免路内停车和高密沿街开口 |
| 次干路 | 集散道路、公交车道或不对称道路 | 连接主干与支路；承接沿线进出、站点及服务车辆 | 站点、地块出入口与过街衔接按 02/03/15 核查 | 不直连快速路；避免站点、开口或排队压住路口和人行横道 |
| 支路 | Pedestrian Street、Alley、Two-Lane Road 等低速资产 | 主要服务到发、居住和配送；优先成环/网格，核查尽端是否仍可通达 | T4 `short_link_max_m=80 m` 参与回堵筛查；限速以道路资产或区政策实际效果核查 | 防止穿行捷径；不直连快速路，接主干路须人工例外审批 |

### 3.2 平面交叉口、线形与渠化边界

- 平交优先选简洁、清晰的接驳，避开错位、畸形及多叉集中节点。在 `road_graph` 查节点连接与方向，用截图复核可用转向、过街和路肩；快速路与穿越道路采用桥隧分层。交角及规范几何分类留档。 [概念参考: CJJ 37-2012 7.2.3；GB 55011-2021 4.0.3]
- 路口选型归 15：按实际道路、可行驶转向和过街选择信号、停牌、禁转或兼容环岛资产。锁定 `cs2_set_junction_control` 只接受 `lights`、`nolights`、`stop`、`default`，且要求至少三条 `Road` 边；这是 MCP 验证条件。1.7 扩展新增装饰型中/大环岛，应凭资产与连接验证，不给不同外观预设容量。 [官方补丁；`RequestHandlers.Junctions.cs`]
- 环岛与让行不得写现实容量或优先顺序：pcu/h 容量、进口流量阈值、完整让行优先顺序均无 CS2 字段或未确认；以 `road_graph.roundabout`、`traffic` 瓶颈/流量与人工观察复核，需要容量结论时输出 `UNOBSERVABLE_MANUAL_CHECK`。[研究: §2.4/§8]
- 几何细节（车道宽、渠化岛、缘石半径、展宽段、视距三角、纵坡/净高）不进入规则；只保留“进口道车道数匹配、分合流不突变、视距/视觉连续”概念（§6 排除）。[规则: COLLATION_RULES §7]
- 过境捷径：外部出入口对最短路若穿越市中心（`center_radius_m=600`）且比绕行外环短 ≥3% 或没有绕行路径，且中心范围内含非快速路路段，输出 `THROUGH_TRAFFIC_SHORTCUT`（high；工具T4，非论文阈值）；没有分区也没有给市中心时不适用；需外环/提高中心区阻力/绕行组合；缺 `external_connections`/gateways 时注明不完整并人工核实。[工具: audit_road_hierarchy.py]

### 3.3 立交、匝道、主辅路与交织

- 立交选型按道路功能和实际交通关系确定：高速互接需核对双向匝道；高速与主干集散核入口和出口回堵；仅跨越的次干路或支路可用分离式桥隧，核对层位和既有连通。 [概念参考: CJJ 37-2012 表 7.3.2；CJJ 193-2012 9.3.1–9.3.2；GB 55011-2021 4.0.3]
- 匝道间距先用脚本开口间距筛查，再结合实际连续入口、出口、主辅路拓扑和交通方向逐点复核；发现交织时评估并线空间、辅路或合并开口。规范中按设计速度分型的间距和加减速段要求见原文及阅读笔记。 [概念参考: CJJ 129-2009 表 7.2.2、7.3.2、7.4.1；CJJ 193-2012 9.3.3]
- 主辅路：主线保持连续通行，只经指定匝道/立交转换；辅路承担集散、沿线进出及必要公交停靠，选资产后核车辆流线和单行方向。 [概念参考: CJJ 129-2009 3.0.3/5.1.3/7.5；CJJ 37-2012 3.2.2]
- 匝道落点：避开地面路口及其紧邻过街点，使出口队列能在进入主线前被识别和处置。用 `traffic` 瓶颈与 `vehicles.queueHeads` 定位回堵，并从截图核对是否压主线；无米制排队证据时标 `UNOBSERVABLE_MANUAL_CHECK`。 [概念参考: CJJ 129-2009 8.5.3；CJJ 152-2010 4.2.19]
- 车道衔接：复核可用 prefab 的并入、分出与延续车道，在游戏画面验证是否出现临近分流点才被迫换道的情况。车道数平衡工程公式留在原始来源。 [概念参考: CJJ 129-2009 7.4.2；CJJ 37-2012 7.3.3；CJJ 193-2012 9.3.10]
- FHWA 匝道/交织研究用于辨识合流紊乱、出口排队溢回和关闭匝道后的绕行。按同一交通时段比较 `traffic` 瓶颈、`vehicles` 等待原因及截图，尤其检查瓶颈是否移到相邻出入口。 [概念参考: FHWA-OP-04-003 §1.5/5.4–5.6；FHWA-HOP-06-001 §5.3/6.3.1]
- 平交与上下净空（`city_plan.py validate`，工具 T4）：两层整层相差 10 m 最稳妥；高差 5 m 以内按同层算，超过后公路跨公路至少 7 m、火车跨公路 7.5 m、公路跨火车 8.5 m。略有不足时游戏会自动抬高或压低新路，只警告，坡度不够仍会在预演时失败；缺口比现有高差还大，或实际差不到半层，才报错。两端都抬升的路中段走直线、不随地面起伏，跨谷跨丘时要在相交处附近加节点写明 `elev`。快速路与其他道路平交、匝道在同一处接上快速路两侧、快速路或主干路与火车轨道平交、地铁轨道与道路共面均报错；普通道路与火车平交只警告，有轨电车放行。新路贴地穿过现有快速路或铁路、读出的高差又在地形采样误差以内时，只警告“可能平交”，施工前用预演确认。 [游戏机制: 本机 build 26983845 的路网切分与相交层规则]

### 3.4 接入管理与交叉口功能区

- 接入管理原则：干路减少开口，支路优先接次干路，建筑进出优先靠支路和内部道路。用路网层级、沿街分区、右进右出/禁转、单行和分隔资产组织真实车辆流线。 [概念参考: FHWA Access SA-10-002 §1–2；机制: roads/road_graph]
- 交叉口功能区以实际出入口、过街点、停车和等待位置一起检查。现有工具不读取停止线外延、视距或地块 driveway 几何；复核开口是否把支路车流或回堵直接推入路口冲突区。 [概念参考: FHWA Access SA-10-002 §1.2；CJJ 152-2010 4.2.17；GB 50647-2011 3.4.1]
- 开口冲突检查：`LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY` critical；`LOCAL_DIRECTLY_CONNECTS_ARTERIAL` medium（已标右进右出）/high（其余）；`EXPRESSWAY_OPENING_TOO_CLOSE` high（<1000 m，T4）/`ARTERIAL_OPENING_TOO_CLOSE` medium（<150 m，T4）；`DEAD_END_ROAD` low（external/cul_de_sac_allowed 豁免）。`right_in_right_out` 只是标记，不替代实地/截图与人工例外审批；能改接次干路则改接。[工具: audit_road_hierarchy.py；国标概念: CJJ 37-2012 7.2.3(4)/CJJ 193-2012 6.7.2]
- 大型吸引源（学校/医院/商场/枢纽）出入口优先次干路/支路，不直插主干路或快速路；公交站、过街设施不设快速路主线，按 02/03/08/15 联审；学校/医院周边过街与降速按 GB55011/15 概念落地。[国标概念: GB 55011-2021 9.3.2；机制: cities2-kb]

## 4. 曲线保真、Z 轴分层、地下环道与开桥禁区

### 4.1 曲线道路几何保真（ENDPOINTS_ONLY/UNOBSERVABLE）

- `cs2_road_graph` 仅提供道路 `start`/`end` 含 `x,y,z` 与真实长度，未提供 Bezier 控制点 b/c；`road_centerline_geometry=ENDPOINTS_ONLY` 仅缺曲线控制点，不是缺 y；无几何数据为 `UNOBSERVABLE`。端点弦线只可确认拓扑与真实长度，不得用于证明曲线线形、噪声距离、货运穿区、视距或 2D 视觉合规。[机制: cities2-kb；工具: source_contract.py]
- 曲线/隧道/立交线形结论必须由 carto-visual-inspector 读取游戏截图/多模态复核，并在 `run_audit.py` 单独传 `--manual-check-confirm road_centerline_geometry`（不能由其他指标清单替代）；确认前保持 `geometry_unverified=true`/`manual_review_required=true`，严禁“弦线绿灯”。[工具: run_audit.py；人工接管]
- 曲线规划概念：避免小半径急弯、连续 S 弯、短直线反复转向与洞口内外线形突变；论文 #12 的半径/转角/横纵加速度/视距实验值不是 CS2 字段，只可作规划参考，不设“R<60 m 自动红灯”等伪阈值（数值见 §6 排除）。[概念参考: 论文 #12；研究: cs2-traffic-mechanics]
- 人类或 AI 手改曲线、立交、匝道、桥梁/隧道端口、地形或开启桥后，必须递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫；旧 revision 的 audit、2D 地图与 `spatial-registry` 空间项一律失效作废，禁止增量拼接或复用旧结论。[规则: 身份契约；人工接管]

### 4.2 Z 轴标高分层红线

- 基准：`z_layer` 指相对地形抬升米数（`z_offset = road.y − terrain_height(x,z)`），不是绝对海拔；起终点分别减同位置地形高程，`source_contract.z_layer_from_road_y` 按 ±2.0 m 容差映射；跨层（`AMBIGUOUS_LAYER`）、超差（`OUT_OF_TOLERANCE`）或缺地形/标高（`UNKNOWN`）不得硬贴层标签，转人工核对。[工具: source_contract.py；机制: cities2-kb]
- 六层红线：`+20m` 跨水桥与高架主线；`+10m` 跨水桥引桥/高架匝道/轻量立体连廊；`0m` 地面道路/超级街区/地面轻轨/有轨电车；`-10m` 地下连廊/车行环道/地下停车联络；`-20m` 常规地铁区间与地下站厅；`-30m` 快轨/城际/货运铁路隧道与深层市政干线。[工具: spatial_registry.py；与 02/03 同口径]
- 跨层检查：`spatial_registry.py check X Z --z-layer <层>` 必做并同时报告同层命中与 `cross_layer_corridors`；跨层冲突不得静默放行，须列明层间关系、先过 TIA 并报人类市长审批；未传 `--z-layer` 时工具默认写 `0m` 或保守阻断，均不得当有效登记；跨层/越界工程（约超出 -30..+60 m 或特殊结构）标 `[人工接管]`。[工具: spatial_registry.py；人工接管]

### 4.3 高架、隧道、地下环道与地形坡度

- 高架切换条件：跨水桥、跨既有主干路/铁路、生态敏感带、地面须保留连续慢行或建成区无法拓宽时可选高架；主跨/高架主线登记 `+20m`，引桥/匝道 `+10m`；高架不得压在 >12% 生态禁建陡坡、滨水天际线留白或居住/学校前排，重大定位先过 T0 调研审批。[国标概念: CJJ 129-2009 8 章；工具: spatial_registry.py]
- 隧道切换条件：穿越已建成核心、既有铁路/主干路，或需保留地面连续慢行/滨水公共空间时选隧道；`-10m` 为地下连廊/车行环道，`-20m` 为常规地铁，`-30m` 为快轨与货运隧道；快轨/货运隧道不得与慢行或地下车库混行，不同系统必须分层登记。[国标概念: CJJ 221-2015；工具: spatial_registry.py]
- CS2 能力边界：地下/高架用隧道/桥梁资产近似；不设净高、纵坡、设计速度、通风、防灾、排水硬门槛（CS2 不模拟这些参数，数值见 §6 排除）；可判项为洞口/匝道与地面路网顺接、出入口不落交叉口功能区/人行横道上游、排队不溢主干路、端点 `z_offset` 与 `z_layer` 登记；复杂非节点立交、大规模地形平整、真实地下环道工程 = `[人工接管]`，AI 只出方案与 dryRun 坐标。[机制: cities2-kb；研究: cs2-traffic-mechanics §3.1；人工接管]
- 地下环道防回堵：核对地面接续、洞口之间的连续分合流与出口去向；排队若已压回洞口或地面主干路，先调整地面节点、出入口或绕行。用 `traffic` 瓶颈、`vehicles.queueHeads` 和截图验收。出入口端部、鼻端、停车视距及车库联络道工程尺寸留档。 [概念参考: CJJ 221-2015 6.2.2/6.2.4/6.2.5/6.3.5/6.5.1]
- 地形分级（`find_buildable_zone.py`）：`≤6%` 为 `core_flat`，可布置常规密度、主干路与公交走廊；`6%–12%` 仅 `terrace_low_density` 顺坡低密台地（低速支路、尽端回车场或单向小环，禁止大开挖、宽断面主干路、高密住宅与大型公建）；`>12%` 为 `ecological_no_build`，不划建设用地、不布机动车网格、不做大规模地形平整，保留生态与排水廊道；确需管线/应急维护通道走 09 生态与 T0 审定，禁止削坡后复测“变合格”。[工具: find_buildable_zone.py；国标概念: GB/T 51328-2018]
- 既有建成区例外：拆改主干路/立交、跨河桥隧、滨水道路、地形平整属 T0，须先暂停并请示人类市长（给 2 个备选）；不满足新指标的既有路口先用合并开口、右进右出、禁左绕行、单行配对、信号/标线优化降冲突（15），提案卡如实标注遗留缺口，不得用新指标给旧设施假装达标。[人工接管]

### 4.4 开启桥/升降桥禁区

- CS2 实际机制：Drawbridge/Lift bridge 在船舶通过（跨 Seaway/Boatway）时桥面抬升或开启，陆路交通（升降桥含轨道）等待至桥面复位，形成临时性单点中断；不是静态桥梁外观。[机制: cities2-kb drawbridges/liftbridges；研究: cs2-traffic-mechanics §2.4/§6]
- 禁区规则：承担快速路/主干路功能的主通道、唯一跨河/跨铁路通道、脚本 Top-N 高穿行度动脉（默认 N=5，可 `--syntax-top-n` 调整）禁止设置开启桥/升降桥；开启桥仅可作支路/慢行/景观地标，且必须人类市长 T0 批准、保留 ≥2 条独立对外通道/应急绕行、先存基准槽；高穿行度动脉禁止沿街高密商业/住宅开口与临时施工/封路（路侧停车归 03/15）。[机制: cities2-kb；概念参考: 论文 #47；工具: audit_road_hierarchy.py]
- 跨河、跨铁路、跨生态廊道均需检查受影响片区是否有独立绕行。固定桥/隧道也可能成为割边；登记 `z_layer` 并在规划图上复核中断后服务车辆与应急可达。水坝、海岸、河道和地形平整走 T0 及 09/14 联审。 [工具: spatial_registry.py][人工接管]

## 5. 网络冗余、连通、割边与跨册联动

### 5.1 图论筛查与 `audit_road_hierarchy.py`（工具T4）

- 默认常量：`min_arterial_spacing=400 m`（50 格）、`min_expressway_opening=1000 m`（125 格）、`min_arterial_opening=150 m`（19 格）、`short_link_max_m=80 m`（10 格）、`center_radius_m=600 m`、`min_saving_pct=3.0%`、`min_isolated_nodes=3`、`syntax_top_n=5`、`syntax_samples=200`、`max_issues=40`；全部为 `[工具T4]`，不得冒充国标；`min_arterial_spacing` 仅检查两端均为主干节点（≥2 条主干或信号化）且无匝道的 `arterial` 路段，不等于全城街区尺度。[工具: audit_road_hierarchy.py]
- 主要问题码：`ARTERIAL_INTERSECTION_SPACING_LOW`（high）；`LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY`（critical）/`LOCAL_DIRECTLY_CONNECTS_ARTERIAL`（右进右出 medium、否则 high）；`DEAD_END_ROAD`（low，external/cul_de_sac_allowed 豁免）；`EXPRESSWAY_OPENING_TOO_CLOSE`（high）/`ARTERIAL_OPENING_TOO_CLOSE`（medium）；`SINGLE_POINT_OF_FAILURE_BRIDGE`（完整图中仅一侧有已知外联且断边隔离另一侧的片区为 critical，其余符合片区或至少 3 个节点触发条件的割边为 high，含仅拓扑筛查）；`ARTICULATION_POINT_RISK`（跨片区 high、否则 medium）；`THROUGH_TRAFFIC_SHORTCUT`（high）；涉及路段全是地图自带（`native=true`）的结构问题最高为 high；`FREIGHT_THROUGH_RESIDENTIAL`（high，可选工业流线≥50 辆/日穿居住片区）。`health_ok=false` 条件为存在 critical 或 T1 项。[工具: audit_road_hierarchy.py]
- 短路段回溢脚本默认口径为 `short = length < 80 m`、`queue_over = 实测 queue_m > 0.8 × length`、`high_vc = v_c ≥ 0.85`。短段且邻接干路或 v/c 偏高、实测排队超过 0.8 倍段长且邻接干路、或 v/c 偏高且段长不足 120 m，任一成立即触发。触发后只有实测队列达到段长才是 critical；短段（不足 80 m）、v/c 偏高或队列排满为 high，其余为 medium。候选桥的 `queueMeters` 是单帧快照，等一次红灯也会排满，只标 `SINGLE_FRAME` 作提示，不判 critical。缺实测时 `queue_m=null`、`queue_status=UNOBSERVABLE_MANUAL_CHECK`，有合格 v/c 时可另列 `estimated_queue_m=min(240, max(0,(v_c−0.7)×500))` 作为诊断线索。人工查路段实景和可用面板，对照 `traffic`（flowPercent/volume/bottleneck）与 `vehicles`（等待原因/queueHeads/deadlocks）。[工具: audit_road_hierarchy.py；研究: §8]
- 空间句法口径：脚本 `_space_syntax` 为 primal 图上的长度加权边介数（Brandes，按 `syntax_samples` 采样近似）+ 加权接近中心性（整合度），输出 `high_betweenness_arteries`/`high_integration_centers`，不是 Depthmap 轴线 ASA（后者需转角/长度/度量半径加权）；正文统一写“Top-N 高穿行度动脉（默认 N=5）”。高穿行度动脉禁高密沿街开口/临时施工/开启桥，优先立体分流或公交专用道；高整合度中心优先轨交枢纽/CBD/公交枢纽选址，避免重污染或纯低密住宅。[工具: audit_road_hierarchy.py；概念参考: 论文 #17/#50]

### 5.2 连通、冗余与韧性规则

- 排查独立通道与割边/割点。覆盖完整且有已知外联时，`KNOWN_GATEWAYS_IN_GRAPH` 取断开后失去已知外联的一侧，即使它节点更多；两侧各有外联则不报这一网关隔离。覆盖不全或无已知外联时，`TOPOLOGY_ONLY` 只标较小一侧供筛查。`ARTICULATION_POINT_RISK` 同样用于定位潜在隔离。应急通行须另核单行、禁转、车辆可驶方向与实际替代路线。修复可选补第二通道、跨接、环路或应急绕行，涉及拆改立交、桥隧走 System 2 + T0。[工具: audit_road_hierarchy.py]
- 鲁棒性五要素：预防、冗余、分区隔离、恢复、灵活性；鲁棒性不是可靠性。低 `flowPercent` 可能是已锁死/无备用容量，不是“有余量可分流”；验收看 `traffic` 瓶颈空间分布与 `vehicles` deadlocks/queueHeads/等待原因的多时段变化，不能只看全城均值。[概念参考: 论文 #15/#38；机制: traffic/vehicles]
- 过境捷径核对：外部出入口对最短路穿越市中心（`city_center_m` 或片区质心，半径 600 m；两者都没有时不适用）且比绕行外环短 ≥3% 或无绕行路径 → `THROUGH_TRAFFIC_SHORTCUT`；治理用外环绕城 + 中心区阻力（信号/单行/禁转/限速档/重卡禁行由 15/04 执行，停车费归 03）；缺 `external_connections`/gateways 时说明外部通道判断不完整，须补采或人工标注后复算。[工具: audit_road_hierarchy.py；工具T4]
- **路网改造复测**：改线、扩建或新增捷径后，比对改造前后路段与下游节点的 `traffic`、`vehicles`，核是否把瓶颈移到相邻入口。按项目规定保存基准档、执行适用预演与回滚，跨对应时段复测。

### 5.3 跨册联动（15 / 02 / 04 / 14 / 09 / 13）

| 联动册/触发 | 联审证据/机制 | 否决/停线/口径 |
|---|---|---|
| 15 交通组织/信号/车道 | 几何方案涉及路口控制、单行、禁转、限速政策及事故清理；直读 `road_graph.trafficLights`/`roundabout`，对照 `traffic` 与 `vehicles` 障碍标记 | `cs2_set_junction_control` 的四种模式与三路门槛适用于锁定写接口；独立查路口兼容、真实过街与服务路径。相位、配时、逐路段任意限速和道路/轨面维护量属能力边界 |
| 02 轨道/公交 | 站点、公交/电车专用路权、P+R 与主干路接驳：核道路与站口连通、站点几何筛查、线路运行及停靠占道，详见 02 | 接驳断开、公交回堵和受影响路口须先复核；公交/电车信号优先不写成施工步骤 |
| 04 陆路货运/物流 | 工业区/货运通道/重卡禁行：`FREIGHT_THROUGH_RESIDENTIAL`（工业流线≥50 辆/日穿居住片区 high）；`Heavy Traffic Ban` 区政策高速不受影响、`Combustion Engine Ban` 仅燃油；无货车专用路（Bus lane 非货车专用，Car Lane 车型限制仅 Editor 资产设置）；`vehicles` delivery/cargo truck 统计为代理 | 重卡禁行/燃油禁行/货运改线前必须有 04 替代货运走廊与配送可行性（服务车绕行风险）；货运线路穿居住区未治理不批；货运主廊道放外侧高速、工业区不得被禁行区卡死；港口/机场集疏运接 14/04 |
| 14 航空水运/港口机场 | 港口/机场/轮渡陆侧接口与可动桥：Drawbridge/Lift bridge 船优先临时中断道路/轨道；港口/货运噪声缓冲 150 m=18.75 格（T4）；港口/机场本体、航道、泊位、飞机噪声归 14；`NOISE_BUFFER` 与客货流线接 09/04 | 禁止在唯一跨河/进港通道或高穿行度主干上设开启桥；港口/机场重车不得穿住区且需 04 替代走廊；不计算桥高/航道净空；涉水坝/海岸/岸线变更 T0 + 09/14 联审 |
| 09 生态韧性 | 坡度 `find_buildable_zone` ≤6% core/6–12% low-density terrace/>12% no-build；噪声缓冲 T4：快速路/主干/铁路 50 m=6.25 格、次干 30 m=3.75 格、支路 20 m=2.5 格、工业 100 m=12.5 格、港口/货运 150 m=18.75 格；`gridmaps` 污染/空气/水/噪声层；滨水/绿地/通风廊道 | >12% 陡坡、生态禁建、陡坡削山填谷、污染/噪声缓冲越线不批；开启桥/水坝/海岸/地形平整 T0 + `[人工接管]`；保留 `reserved_corridors` 未登记须先补注册表再选线；污染/噪声 `NOISE_GEOMETRY_ENDPOINTS_ONLY` 需人工截图复核 |
| 13 公共安全/应急 | 事故/消防/警力/应急：`SCHOOL_RADIUS` fire/police/healthcare 1500 m=187.5 格、clinic 800 m=100 格、garbage 1200 m=150 格；事故由路况/照明/天气/灾害触发并阻塞车道；应急车辆可冒险寻路但 2026-05 AMA 称让行/优先仍是短板，不承诺稳定优先；灾害/可动桥断路影响救援可达 | 每片区/设施保留 ≥2 独立应急通道，不得设单点割边/开启桥卡死生命线；灾害/事故封路、消防/救护/清运通道不可被占道/立交改造切断；T1 生命线红线优先；应急信号优先/让行不写成可编程承诺 |

### 5.4 路口受阻、下游回堵与过境捷径

- **先分路径与现场驾驶。** 原版在寻路时比较时间、舒适、费用和行为代价；车辆在行程中还会因转向冲突、前车或事故减速、换道乃至重选路线。道路图显示节点相接，只能证明网段拓扑。检查关键方向时，还要确认道路资产的单向朝向、禁转、上下层是否同节点，以及车辆能否实际驶到出入口。 [Paradox Traffic AI](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/traffic-ai)
- **先找队首，再看堵在哪。** 锁定 `RequestHandlers.Vehicles.cs` 的 `queueHeads` 沿相互阻挡链找队首，返回 `location`、`headWaitingFor`、`headVehicleTypes` 与 `vehiclesQueued`；列表受请求上限限制，车辆数无米制长度。若队首多次落在同一转向处且原因是 `Crossing` 或 `Oncoming`，同时下游可以驶出，优先交 15 核转向冲突。若上游连续出现 `Continuing`，而队首在下一路口或下游出口，扩上游可能只会更快填满短段；先核下游排空。单次 `Signal` 可能是正常红灯，跨信号周期观察后判断。
- **排除空路与断路。** 流量与停驶同时下降，可能来自改善，也可能来自单向错接、站点挡住接入或服务车绕行。若预期下游、相邻路段没有接住车流，或设施入口仍不可达，撤回“治堵”的判断，查 `road_graph`、站位/装卸入口与实际驶向。在少量关键锚点用图和截图排除高架跨越却无匝道、路段相邻却无共同节点两种假连通。
- **过境捷径要看外部口与替代路。** `THROUGH_TRAFFIC_SHORTCUT` 比较脚本图中外部口之间经过中心与绕开中心的长度，不能识别真实 OD。原版确有外部口之间的过境行程；若改造后中心路段改善但外围入口、平行支路或出口队首变坏，先记瓶颈转移。若住区入口和商店/设施仍有持续到发，不能只因干路流量高就归为过境。按同一游戏时段对照原段、队首上下游、替代支路与外部口，记录各走廊结果。 [Paradox Traffic AI](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/traffic-ai)
- **试点顺序与边界。** 先考虑解除占道、修复接入或调整局部转向，再评估集散道路与桥隧。新节点或主干改拆走 T0/System 2；可动桥、付费道路资产和当前存档可用性另核。把路段/节点 ID、方向、层位、失败观测和替代走廊交给 15、02 或 04；复扫保持同一存档及范围，记录改造前后 revision、交通时段和车辆队首；`flowByPeriod` 仅使用 `traffic.worstRoads` 中入榜的对应路段 ID，并比较相同游戏日时段槽。如果实际路径证据缺失，标 `UNOBSERVABLE_MANUAL_CHECK`。

- **受控回放的路网取证。** 正常单次交通审计仍用于定位异常；需要核干预效果时，按 [交通回放模板](../traffic-replay-template.md) 以同一冻结基准实际还原 A1、A2 与 B1，先做空操作对照；样例 B1 经批准后只给同一线路增加一辆车，路网侧只取证。登记真实游戏日期与时刻、路段 ID/方向、相同范围和稳定观察窗；记录出口、下游、备选支路的 `flowPercent`/`volume` 与上游队首、回堵和死锁。未入榜路段在同游戏时段用可读流量和队首复扫，缺证标盲区。A1/A2 波动只供描述性对照，随机种子未知时不作显著性结论。

## 6. excluded_non_cs2 清单

- **工程构造与几何尺寸（禁止进入正文硬规则）**：车行道/进口道宽度、路缘石/缘石半径、渠化岛/导流线/展宽段/渐变段/加速减速车道长度、匝道几何构造、建筑限界/净高、纵坡/坡长/竖曲线/超高/合成坡度、停车视距/视距三角/横净距、路面结构/设计工作年限/路基模数、桥隧结构/通风/烟控/防灾/排水/供电/照明、标志灯具尺寸安装高度/标线宽度/箭头绘制算法、地块开口喉部/出入口角度/消防通道构造等；仅保留核心概念或人工核验。[规则: COLLATION_RULES §7；阅读笔记 01/15 excluded]
- **设计速度表与运行速度数值**：现实四级设计速度表、运行速度差/V85/加速度/视距阈值不移植为游戏字段；CS2 只可读道路资产速度档 20/30/40/50/60/80/100/120 km/h，速度管理政策由 15 负责。[研究: cs2-traffic-mechanics §3；笔记 01 §1.6/§3.5]
- **容量/服务/交通流模型**：pcu/h 容量、v/c 直接阈值、HCM 延误/LOS/排队长度/存储长度公式、MFD/LWR/密度/波速/需求供给、OD 矩阵、Wardrop/ICWE 均衡、Braess 系数/弹性、渗流 q_c/τ、平均度/meshness/chokepoint 阈值、事故概率/天气/雨雾系数、AMF/事故统计百分比；需要时统一 `UNOBSERVABLE_MANUAL_CHECK` 或仅概念参考，不设伪字段阈值。[规则: COLLATION_RULES §7；论文 01/02 §9.4]
- **信号与运营细节（归 15/02/03/04）**：信号相位/周期/绿信比/黄灯/全红/绿波/协调秒数、检测器/感应阈值、公交/电车/自行车/应急信号优先、逐路段任意 km/h 输入、可变限速/潮汐车道/分时停车/拥堵费/低排放区收费、装卸货专用泊位、分时匝道关闭/自动闸门/路障等；原版无确认工具或机制，不写入 01。[研究: cs2-traffic-mechanics §2–7/§11]
- **旧稿错误/未核实归属（已删除或降为参考）**：FHWA 无 150 m/300 m 米制硬阈值且自述非标准规范；CJJ129 不存在“相邻出入口统一≥1000 m/互通1500–2500 m/交织<300 m/150 m 落点”条款；300 m 系 BRT 隔离长度；主干路断口对象是两侧分隔带而非中央分隔带；环岛 2000–3000 pcu/h 未获原文核验且 pcu 无字段；旧稿平行间距/交叉口最小间距/地块开口 50–80 m 与 80–150 m 等无本范围原文出处，不再冒充国标；详见 §10。[阅读笔记 01 §7；阅读笔记 15 §7.3；说明: 已随 INDEX 2026-12-20 封板 AUDITED]
- **行政/程序与模型表述**：FHWA/州 DOT/MPO/HPMS/Census 城市边界、联邦资助资格、10 年更新/24 月流程、公众宣传/执法/机构编制流程排除；论文 MFD/LWR/Braess/渗流公式与单一城市实证系数只作概念背景，不作 CS2 公式或效果承诺。[概念参考: FHWA HFC 2023 §4/§6；论文 01/02 §9.4]

## 7. 提案卡字段与审批清单（≤20 行，road-network-agent 出卡）

- 首行：当前模式 `finite`/`unlimited` + 提案编号 + 基线 `save_id`/`run_id`/`synthetic`/`revision` + 证据缺口与 `UNOBSERVABLE_MANUAL_CHECK` 清单。
- 几何与身份：节点/路段 ID、8 m 对齐坐标 (x,z)、道路等级/车道/CS2 资产 prefab 与速度档、长度与间距、是否右进右出/单行/开口（运营动作列 15 联审）。
- 立体与地形：`z_layer`（六层之一）与起终点 `z_offset`/状态（`OK`/`AMBIGUOUS_LAYER`/`OUT_OF_TOLERANCE`/`UNKNOWN`）、坡度分级（≤6%/6–12%/>12%）、是否高架/隧道/地下环道/开桥；复杂工程标 `[人工接管]` + 2 个备选方案。
- 体检证据：`audit_road_hierarchy` 触发的割边/割点/过境捷径/主干间距/开口间距/短段溢出/几何保真状态（`ENDPOINTS_ONLY` 或 `UNOBSERVABLE` 必须列人工截图复核）；`traffic` flowPercent/volume/bottleneck 车道、`vehicles` 等待原因/queueHeads/deadlocks；v/c、米制排队、pcu 容量、事故率等盲区不得填 0，列 `UNOBSERVABLE_MANUAL_CHECK` 与道路面板人工核对项。
- 跨册联审项：15（信号/单行/禁转/限速/事故养护）、02（公交轨道接驳/TOD）、04（重卡/替代货运走廊）、14（港口机场/可动桥船优先）、09（坡度/噪声/污染/蓝绿）、13（消防应急通道/事故响应），以及 05（TIA）、07（40 MW 低压/垃圾）、08（学校/医疗覆盖）、06（财政模式/预算与冷却）；缺任一项不得放行。
- 审批与验收：T0 人类市长审批项（拆改建成区/主干路/立交/桥隧/滨水天际线/绿地留白/地形平整/水坝海岸/开片区/开启桥，须给 2 个备选）；T1 生命线红线。先存基准槽，按工具能力逐步判断 `dryRun`；需预演但无对应能力的步骤交 `[人工接管]`。施工后同口径 KPI 复测（`traffic`/`vehicles`/公交/财政/福祉），按项目回滚规则处理恶化。冷却期：调税/票价 2 月、新轨交/立交 3 月、小学/大学 6 月（`forecast_trends.py`）。

### 审批硬检查清单

- [ ] 模式已由 `detect_game_mode`/`save-profile.json` 锁定并首行声明；仅 `--profile full` 且 19 个必选块齐全、计数一致、无 `health_ok=false` 专项；身份 `save_id`/`run_id`/`synthetic`/`revision` 完整且 current 审计/地图/时序/决策同 revision。
- [ ] 高密住宅、地标、枢纽或商业加密按 [施工前 TIA 准入](../tia-admission.md) 核查。逐一核实受影响路口同地点、同方向及同一游戏时段的实际流量和通行容量，保留可核的 v/c 原件或同口径计算依据，各处 v/c 均须 ≤0.85。游戏面板没有 v/c，拿不到可信依据时改做市长签字的路口通畅核实；两者都没有则标 `UNOBSERVABLE_MANUAL_CHECK`，TIA 拒绝准入。`flowPercent`、队首或截图中的拥堵外观只能辅助诊断。高密住宅另查街坊和人口，搬家潮指标用于事后监测。
- [ ] 07 电力：总峰值 >40 MW 且变电站 <2 座或无高压环网触发 `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`；变电站负载 >85% 黄灯/>95% 红灯；垃圾积压/未清运触发 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 时不得扩大工业或用高级工业污染治理政策；应急/清运/消防通道不被封堵。[工具: audit_city_systems.py]
- [ ] 08 公共服务：核 `check_service_coverage.py` 的设施点几何缺口，并查实际步行连通与游戏面板容量。明确零居民且无需求点才是 `BOOTSTRAP`；已有居民却无需求点或人口缺证见 `DATA_MISSING`。 [工具: check_service_coverage.py]
- [ ] 06 经济财政与 10 设计治理：按 06 核预算/月支出收入/维护费与模式财政约束，按 10 核滨水天际线/景观/形态 T0；重大或跨册争议先交 `redteam-auditor` 压测；施工必须由 builder-ops 持 `logs/work-order.lock`（完整身份、revision 正整数）Single-Writer 执行，01-agent 不直接施工。[规则: AGENTS §0–§2]

## 8. Anti-Patterns（严禁→连锁后果→正确替代）

- 严禁用绝对海拔、中点或漏传 `--z-layer` 的默认 `0m` 当 `z_layer` → 高架/隧道/地铁错层重叠，洞口与匝道标高失配 → 起终点分别 `road.y − terrain_height(x,z)`，±2 m 容差外记 `OUT_OF_TOLERANCE`/`AMBIGUOUS_LAYER`/`UNKNOWN`，显式传层并跨层检查。[工具: source_contract.py/spatial_registry.py]
- 严禁在 6%–12% 台地划高密住宅/宽断面主干路，或对 >12% 陡坡削山填谷 → 滑坡、排水破坏、路网不可持续 → 用 `find_buildable_zone.py` 选 ≤6% 核心平地；台地仅低密顺坡；>12% 生态禁建，特殊工程报市长。[工具: find_buildable_zone.py；国标: CJJ 193-2012]
- 严禁主干路频繁开口、支路左进左出或匝道出口紧贴信号/交叉口功能区 → 冲突叠加、排队回溢、事故风险 → 合并/共享开口、支路改接次干路、例外仅右进右出并避功能区，匝道落点按 CJJ129 8.5.3 参考与人工复核。[国标: CJJ 129-2009；CJJ 37-2012]
- 拓宽或新增通道前记录下游入口和备用通路；改后同口径复测瓶颈与等候，变化较差按项目回滚规则处理。
- 严禁把 `Highway rules` 等同现实全封闭高速、在快速路资产上平交或直接接支路 → 冲突与单点排队锁死 → 立交/匝道转换，主辅路分离，脚本 `LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY` critical 必须清零；`Highway rules` 语义未确认前以实机面板核对。[机制: cities2-kb；研究: §3.2]
- v/c、pcu/h、米制排队、HCM LOS 和事故系数无原生快照直读。原生观察使用 `traffic`、`vehicles`、`road_graph`。需数值时另取可核原件，缺证标 `UNOBSERVABLE_MANUAL_CHECK`；回溢估算记在 `estimated_queue_m`，实测另列 `queue_m`，TIA 核可独立验证的 v/c。[规则: COLLATION_RULES §7；研究: §8–9]
- 严禁在 `ENDPOINTS_ONLY`/`UNOBSERVABLE` 下用端点弦线判断弯道线形、视距、噪声距离或视觉合规 → 实际曲线穿敏感区却放行 → carto-visual-inspector 截图 + `run_audit.py --manual-check-confirm road_centerline_geometry`，确认前保持人工复核标记。[工具: run_audit.py/source_contract.py]
- 严禁在 Top-N 高穿行度动脉或唯一跨河通道上设开启桥、高密沿街开口或临时施工 → 船舶通过/事故/封路造成片区隔离 → 开启桥仅支路慢行景观并经 T0；每片区/跨河通道 ≥2 条独立通道；高穿行度动脉优先立体分流/信号与开口管控（15）。[机制: cities2-kb；工具: audit_road_hierarchy.py]
- 用现实互通、分隔带开口和匝道设计值给 CS2 判绿会掩盖实际冲突。按 §3.3、§3.4 用同走廊几何、资产可用转向、回堵位置和替代通道验收；来源条文见转换表。
- 严禁写“把某路调到 30 km/h”“用限速/单行/禁货提高小汽车 Time 权重” → 原版无逐路段限速与权重编辑工具，误导施工 → 选 30 km/h 巷道/40 km/h 两车道资产、20 km/h 步行街仅服务车，或用 15 册 `Speed Bumps`/`High-Speed Highways` 政策；单行/禁转/重卡禁行由 15/04 执行，四维权重不公开不写死。[机制: cities2-kb；研究: §3.2/§5]
- 严禁单行不成对、改路/封匝道/重卡禁行不查替代走廊与服务车绕行 → 消防、垃圾、邮政、配送、公交无法逆行或绕死 → 查 15/04/02/13 联审；保持服务车与应急通道；需求侧调整先于拆改既有匝道，改立交/匝道走 System 2 + T0 + 基准槽。[概念参考: FHWA-HOP-06-001 §5.4；机制: cities2-kb]
- 严禁只看全城平均 `flowPercent` 或把低流量当备用容量 → 隐藏死锁/路网碎片化，误批新增吸引源 → 查 `vehicles` deadlocks/queueHeads/等待原因与 `traffic` 瓶颈空间分布、多时段复测；低流量先核是否锁死。[概念参考: 论文 #15/#38；机制: traffic/vehicles]
- 严禁人类手改曲线、立交或地形后沿用旧 revision 的 audit/地图/`spatial-registry` → 跨层冲突与结论错位被漏掉 → 递增 `revision` 全量重扫并作废旧产物，施工后用同口径 KPI 复测；复杂非节点立交、大规模地形平整、真实地下环道、开启桥/水坝/海岸不硬搓，标 `[人工接管]` 并给 2 个备选。[规则: 身份契约；人工接管]

## 9. 冷启动 0–5000 人（road-network-agent 开荒骨架）

- 前置：先读 `logs/lessons-learned.md`，主控锁定并声明 `finite`/`unlimited`；按 `save_id`/`run_id`/`synthetic`/`revision` 完整身份采样；模式未锁定或快照块不全不进入建设提案；禁止要求人类市长在提示词里写脚本名/技术参数。[规则: AGENTS §5–§6]
- 首期选址：由 snapshot-analyst 内部跑 `find_buildable_zone.py`（`core_slope_pct=6`、`terrace_slope_pct=12`、默认最小边 12 个地形采样格、`top_k=5`），按 `grid.cell_m` 和候选米制坐标核实际尺度。优先 `core_flat`，避开 >12% 陡坡、水域、生态禁建与已登记保留走廊；先把未来主干路/轨交/管线走廊显式登记 `spatial_registry.json`（每条写 `z_layer`），未登记走廊不会被工具自动剔除。[工具: find_buildable_zone.py；spatial_registry.py]
- 先路后楼：首期用地面集散和支路形成可达街坊，保留独立绕行；用道路层级/开口/短路段工具筛查并复核真实平交转向、过街和尽端可达性。 [工具: audit_road_hierarchy.py]
- 首期防回堵：`short_link_max_m=80 m` 是短路段筛查值，结合 `traffic` 和 `vehicles.queueHeads` 查是否回溢至主干路；出入口避开过街和堵点，改转向归 15，弯道和洞口由截图验收。 [工具: audit_road_hierarchy.py]
- 首期不碰高难工程：0–5000 人不主动上复杂非节点立交、定向匝道、大规模地形平整、真实地下环道、开启桥；确需跨河/跨铁路先做 2 个备选（桥/绕行）并交人类市长 T0，AI 只出 dryRun 坐标与缓冲范围；开启桥仅支路慢行景观且 T0。[机制: cities2-kb；人工接管]
- 首次分区/加密：适用的方案先过 [施工前 TIA 准入](../tia-admission.md)，并核实际学校、医疗、公园、公交、排污和电力承载、垃圾清运及必要的审批。
- 增量节奏：单期住宅新增不得逼近 `max(1200,20% 人口)` 预警线，严禁达到 `max(2400,35% 人口)` 危机线（仅是搬家潮告警，不是准入绿灯）；小批量分期开发，每期后复测 `traffic`/`vehicles`、公交覆盖、学位/电力/垃圾，避免一次性铺满导致搬家潮与拥堵；涉及工业/货运先联审 07 垃圾余量与 04 替代货运走廊，重卡不得穿住区。[工具: audit_city_systems.py；机制: cities2-kb]
- 人机面板接力：人类市长只需看游戏内面板并给自然语言指令/审批（道路饱和度、拥堵视图、选项难度、道路面板），不要求用户手写 `.py` 脚本名或参数；v/c、米制排队、pcu 容量、事故率等盲区在提案卡保留 `UNOBSERVABLE_MANUAL_CHECK` 与人工面板核对项；手改几何/地形后递增 revision 全量重扫。[规则: AGENTS §5；工具: run_audit.py]

## 10. 来源、修正记录与封板复核

- 已读来源：`docs/standards/reading-notes/01-road-geometry.md`（CJJ 37-2012 原版+2016 OCR、CJJ 129-2009、CJJ 193-2012、CJJ 221-2015、GB 55011-2021）；`15-intersections-traffic-org.md`（CJJ 152-2010、GB 50647-2011、GB/T 36670-2018、GB/T 33171-2016、FHWA HFC 2023、FHWA Access SA-10-002）；`15-fhwa-freeway-ramp.md`（FHWA-OP-04-003、FHWA-HOP-06-001）；`docs/papers/reading-notes/01-traffic-flow-networks.md` 与 `02-network-form-geometry.md`（#01/#07/#14/#15/#22/#30/#34/#38、#06/#12/#17/#18/#46/#47/#48/#50）；`docs/research/cs2-traffic-mechanics.md`；`scripts/audit_road_hierarchy.py`、`source_contract.py`、`spatial_registry.py`、`find_buildable_zone.py`、`audit_city_systems.py`、`check_service_coverage.py`。
- **已删除/修正的非 CS2 与错误项**：
  1. 删除 FHWA 150 m/交织<300 m 硬阈值及 `[国标: FHWA]` 标注；FHWA 两手册自述非标准规范，仅作立交/匝道/接入管理概念参考，原文未给该类米制阈值。
  2. CJJ 129-2009 表 7.2.2、7.4.1、8.5.3 及 CJJ 193-2012 9.3.3 的出入口分型表、辅助车道和坡脚距离按原文存档，游戏依据为 §3 的回堵、拓扑和开口筛查。
  3. 按 CJJ 37-2012 6.2.8 及 CJJ 193-2012 6.7 保留分隔带断口管理概念，游戏侧对照实际断面、出入口和可行驶转向。
  4. 修正车道数守恒引用为 CJJ129 7.4.2 式 7.4.2 + CJJ37 7.3.3 + CJJ193 9.3.10（旧引 7.2.6/7.3.3 错位）；修正快速路-次干/支路“不相交/禁止”为“不得平交、按等级立体交叉/立交选型（GB55011 4.0.3、CJJ193 9.3.1–9.3.2）”；修正主辅路“只许平行/定向”的绝对表述。
  5. 删除设计速度表、进口道宽度（3.25/3.0/2.80 m 等）、出口道宽度、匝道设计速度表、缘石半径、视距三角、纵坡/净高、路面结构、桥隧机电工程值等非 CS2 工程细节，统一归 §6 排除；只在 §1/§3 保留游戏资产速度档与概念。
  6. 删除“20–30 km/h 生活街坊”原生可设表述；修正为 20 km/h Pedestrian Street（仅服务/配送）、30 km/h 巷道/砂石、40 km/h 两车道，`Speed Bumps` 降幅未公开；并将“用限速/单行/禁货提高 Time 权重”降为概念，实际只能选速度档资产或 15 册政策。
  7. CJJ 193-2012 9.2.3/3.0.1 与 CJJ 152-2010 4.2.17 的国标条文留于原文和转换卡，主干间距/开口以各自脚本阈值筛查。
  8. 环岛的逐资产尺寸、实际通行和等待以当前版本资产和本轮图上观察为准。已锁接口可读 `road_graph.roundabout`，无容量或逐次让行统计。
  9. 修正“Top-10 高穿行度”为脚本默认 Top-N=5（可 `--syntax-top-n`）；更正方法为 primal 长度加权 Brandes 边介数+加权接近中心性（采样近似），非 Depthmap 轴线 ASA；3% 过境捷径归脚本 T4（`min_saving_pct=3.0`）而非论文 #46/#47；明确图论割边（bridge edge）≠跨河实体桥，≥3 节点/≥2 通道为项目 T4。
  10. 新增已核验 CS2 机制与边界：`cs2_road_graph` 端点含 `x,y,z`（不是缺 y）但缺 Bezier 控制点（`ENDPOINTS_ONLY`/`UNOBSERVABLE`，须 `--manual-check-confirm road_centerline_geometry`）；`z_offset` ±2.0 m 容差、六层与状态机；`spatial_registry` 登记必须给 `--z-layer`；游戏可建高程约 -30..+60 m（版本敏感）；`Highway rules` 语义未确认；可动桥船优先中断道路；公交/电车/自行车道与停车位替换；四维寻路权重不公开；事故/天气/养护只作定性；`traffic`/`vehicles`/`road_graph` 观测口径与 v/c/米制排队/pcu 盲区。
- **已封板复核记录（AUDITED，2026-12-20）**：① 全本阅读状态已登记 `docs/standards/READING_LEDGER.json`（`full_read=complete`），本册来源转换卡见 `CS2_CONVERSION_MAP.md` §3.1/§6；② 按 `AGENTS.md` §7 交独立只读 `redteam-auditor` 五维审计（溯源防幻觉/引擎-MCP 能力边界/跨分册冲突/Doc-Code Parity/轻量模型可执行性），P0 清零前不得改为 AUDITED；③ OCR 待原图复核页：CJJ129 表 4.2.3/6.2.5/6.3.2/7.3.1、CJJ37 2016 表 3.2.1 等、GB55011 表 3.1.2 等、CJJ221 表 3.3.1/4.3.1/5.2.2/6.3.5 等；④ 原文冲突/核验保留：CJJ129 表 4.2.3 与 CJJ37 表 4.2.2 通行能力差异需原图复核；GB 50647-2011/GBT51328/GB50180 已有 OCR 全文与阅读笔记，但表格/低置信页以原图或已验证转写为准；GB 50137-2011 表 4.4.1 与 4.3.3 用人均口径不同已注明；CJJ 37-2012 2016 电子版差异与 GB 50157-2013 工程数值仅概念/不引用 OCR 未复核数字；⑤ 实机/只读复核：两车道及一车道路口能否强制开灯、`Highway rules` 精确影响、逐进口 Stop/让行顺序、无信号路口完整优先权、公交道允许车型、匝道/隧道资产与 Replace 兼容性、-30..+60 m 实用高程边界与 Speed Bumps 降幅；⑥ 数据缺口：HCM 7 完整版为付费/缺失，仅官方 7.1 替换章节可参考，不将缺失章节公式包装为完整 HCM 依据；⑦ 独立复核前本册不得改状态、不得引用为已审定硬规则；后续修订先更新转换卡并同步 `scripts/sync_agents.py --check` 与全量 `unittest` 证据。[规则: AGENTS §7；COLLATION_RULES §7–§8]
