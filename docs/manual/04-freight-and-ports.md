# 04 陆路货运与铁路物流（freight-logistics-agent）

> 状态：**AUDITED / 已封板**（2026-12-20 经独立 `redteam-auditor` 五维复核 P0=0/P1=0 并由人类市长验收批准封板；后续任何标准/脚本/分册变更须按 `AGENTS.md` §7 重新触发五维审计）。
> 范围：本册主责**陆路货运、货运铁路/物流园区/仓储、重卡与燃油车区政策、陆侧集疏运、末端配送规划概念**；**港口/码头/船舶/航道/岸线、机场/飞机/跑道/货运航空本体归 14 航空与水运局**，本册只写其陆侧道路/铁路/仓储接口；产业生产、资源与供应链主责归 11。
> 加载纪律：仅引用本册 + `docs/manual/INDEX.md` 仲裁金字塔；1 格 = 8 m，1 km = 125 格。标准/论文只作转换后的概念或工具口径，不得把现实工程细节写进本册。
> 前置：主控先锁定 `finite` / `unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式未锁定不得出建设类提案。[工具: detect_game_mode.py]

## 0. 核心思想（概念层优先）

- **客货分离、过境剥离**：货运主廊道与铁路/水运/航空接口应走城市外缘和对外通道，不穿越居住、学校、医院、步行商业核心；重卡集疏运与生活性客流走廊分离。CS2 没有独立货车专用道，落地靠道路等级/线形（01）、单行与路口组织（15）、区政策与替代走廊，而不是“画一条卡车专用道”。[理念参考][机制: cities2-kb Roads/Policies]
- **物流网络与多式联运**：货运站、仓储/物流园区、港口/机场陆侧换装点是“干线—末端”转换节点；铁路、水运、航空承担中长距离干线，货车/配送车承担末端集散。节点选址必须同时接入对外干线、陆侧货运道路与本地配送网络。[机制: cities2-kb Transportation]
- **外部性内化与末端配送概念**：末端配送是供应链中成本与外部性最高的环节之一（碎片化、低装载率、多路线）；外部性随总里程、载重/装载率、排放因子、平均速度与单位成本变化。规划上以“缩短运距、集中换装、减少穿行、保护敏感受体”内化外部性；CS2 不模拟 UCC、自提柜、配送时段、拥堵收费或电动车配送队。[论文: Ranieri et al. 2018][参考概念]
- **就近供给与运距成本**：CS2 中企业倾向就近购销，货物运距增加会提高运输成本；本地“资源/加工—商业/消费”闭环可减少长距离公路运输，铁路/水运连接可降低贸易运输成本并减少高速卡车流。但均无可直算的货运 OD/吨位字段，只能定性判断与代理观测。[机制: cities2-kb Economy/Traffic]
- **先隔离、先替代、后禁行**：先完成物理客货分离、污染/噪声缓冲与替代货运走廊，再启用区政策；Policy 不能替代选址隔离，也不能在切断服务/清运/应急通路的前提下启用。[规则: 本手册 §3.4、§4][INDEX T1]
- **设施—政策—运营组合**：单靠修路建站或单靠禁行都不能治本；按“选址缓冲（09）→ 路网与集散（01/15）→ 仓储/铁路换装（04/02）→ 区政策与复测（04/15/06）”顺序组合，先基准档后试点、可回滚。[规则: 本手册 §3–§4][机制: cities2-kb]

## 1. CS2 实际机制与字段（只写游戏真实存在项）

### 1.1 路网、车辆与货运观测字段

| 数据块/工具 | 真实可读内容 | 货运用途与边界 |
|---|---|---|
| `roads` / `road_graph` | `roads[].prefab/start/end/length`；`road_graph.roads[]` 含 `flowPercent/volume`，`junctions[]` 含 `roadsConnected/segmentsConnected/trafficLights/roundabout/outsideConnection` | 识别对外连接、道路等级（按 prefab 名间接推断）与货运路径拓扑；道路/轨道曲线仅端点，`ENDPOINTS_ONLY` 时端点弦线不得用于曲线穿区、噪声或接轨结论，须人工截图复核。[工具: source_contract.py] |
| `traffic` | `cityTrafficFlowPercent`（100%=畅通，越低越堵，与 v/c 反向）、`cityTrafficVolume`、`bottlenecks{count,lanes,items}`、`worstRoads{flowPercent,volume,worstPeriodFlowPercent,flowByPeriod}` | 监测货运走廊/货运站出入口/节点的拥堵与瓶颈车道；**无 v/c、无米制排队长度、无逐车型 OD/吨位**；v/c 若要使用必须 `UNOBSERVABLE_MANUAL_CHECK`（人工看道路面板与交通视图）。[工具: source_contract.py][机制: capability-truth-matrix §2.3] |
| `vehicles` | `drivingVehicles/stoppedVehicles/byType{}`、`inArea{byType,destinations,stoppedWaitingFor}`、`queueHeads[]`、`deadlocks{count,items}`；`byType` 键含 `deliveryTruck`（配送货车）、`cargoTruck`（货运卡车）、`garbageTruck`、`postVan`、`workVehicle` 等 | `deliveryTruck`/`cargoTruck` 是配送/货运卡车的**瞬时代理统计**；可看停驶等待原因、queueHeads、deadlocks；**不是日车次/吨位/OD**。需要货运吨位、车次 OD、企业运费时统一标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: CS2MCP RequestHandlers.Vehicles.cs:504-524] |
| `transit_stops` / `transit_lines` | stops: `type/passenger/cargo/outsideConnection/prefab/position/station/road/active/lines[]`；lines: `type/isCargo/prefab/active/stops/vehicles/usage/lengthMeters` | 用于识别货运站点、对外连接属性与在运营货运线路；`usage` 为瞬时值，不保存逐线日吞吐/吨位历史；无货运 OD。[工具: source_contract.py] |
| `production` / `resources` | `production.resources[]`: `resource/unit/tradable/production/consumption/balance/status/households/companies/breakdown/panelFinalConsumers/importExport/stored/maxProduction`；`topDeficits/topSurpluses`；`resources` 为自然资源栅格/聚类 | 看资源缺口、产出/消费平衡、进出口净额代理与企业数；`importExport` 为贸易/仓储净额代理，不是精确进口占比或企业运费；`resources` 栅格不是剩余储量。企业利润/运费/租金诉求均无直读字段，需要时人工面板核验。[工具: source_contract.py][机制: cities2-kb Production] |
| `policies` / `districts` | 区政策列表及 `activePolicies`、District 多边形节点/面积 | 核验 `Heavy Traffic Ban`、`Combustion Engine Ban` 是否生效、District 边界是否把工业/货运设施/敏感片区错误合并。[工具: cs2_district_policies/cs2_district_detail] |

**观测盲区契约**：`v/c`、货运吨位、车次 OD、逐企业运费/利润、日配送车次、货运站吞吐量、排队米数与道路设计速度均无直接字段，统一输出 `status: "UNOBSERVABLE_MANUAL_CHECK"` 并附人工面板提示（交通视图、道路面板、货运线路面板、经济/企业面板）；不得按 0 报正常或绿灯。

### 1.2 盲区与人工复核提示（`UNOBSERVABLE_MANUAL_CHECK`）

| 盲区 | 原生状态 | 人工核验入口/代理 |
|---|---|---|
| v/c、道路饱和度/服务水平、米制排队长度 | 无字段；`flowPercent` 不是 v/c，不能反向换算 | 游戏内道路信息面板/交通信息视图；`traffic` flowPercent/bottlenecks、`vehicles` queueHeads/deadlocks 仅作代理 |
| 货运吨位、车次 OD、日货车车次 | 无字段；`vehicles.byType` 仅瞬时计数 | 人工看货运线路/车辆面板；`transit_lines.isCargo/stops/usage`、`production` 平衡作代理 |
| 企业运费/利润、精确进口占比 | 无字段；`production.importExport` 为净额代理 | 经济/企业面板；用 `production.resources[]` 的 production/consumption/balance 估算并标注“代理/估算” |
| 货运站/港口/机场吞吐吨位、仓储占用率 | 无字段；线路 `usage` 为瞬时容量比 | 货运线路/站点面板与截图；仓储建筑信息面板人工记录 |
| 装卸泊位/路侧装卸时段、配送失败率 | 原版无专用泊位/时段机制字段 | 人工观察商业/工业缺货通知、`vehicles.stoppedWaitingFor` 与瓶颈；不得宣称已设专用装卸位 |
| 风向、污染源清单/半径、道路/轨道曲线真实几何 | 无风向/源实体/曲线控制点字段 | 09 人工看空气污染/天气视图；道路/轨道截图复核 `ENDPOINTS_ONLY` 曲线段 |

### 1.3 货运运输与设施机制

- **公路配送与就近购销**：企业通过配送货车/厢式车收发货；商业/工业建筑产生配送货车流；货运距离增加会提高企业运输成本，故企业倾向就近购销；城际过境车流会并入路网，外部连接间若修出更省成本捷径会把过境车引进来。[机制: cities2-kb Traffic/Transportation]
- **货运火车站（`Cargo Train Terminal` / `Cargo Transfer Station`）**：属于“铁路—卡车”换装/仓储节点。建成后企业即使**没有货运线路**也可把车站当进出货仓储点使用，功能类似配送中心；建立货运火车线路后，列车将来货运至车站储存，再由本地配送货车分送。企业把货物送到车站经铁路外运，比用卡车直运外部连接**更便宜、更快**（wiki 表述）。车站会生成大量货车流，必须优先保障道路连接与集散能力；可升级仓储与额外轨道；具体可用 prefab 以 `cs2_find_prefabs` 查得为准。[机制: cities2-kb Transportation]
- **多式联运接口（港口/机场分册归 14）**：`Cargo Harbor` 可升级铁路连接、额外吊机与仓储，`Cargo Plane`/机场货运航站属 14；港口/机场货运作业同样产生大量陆侧货车流。**04 只负责其陆侧道路/铁路接入、仓储缓冲与交通组织**；是否建、建在哪、岸线/航道/跑道/机型/泊位容量由 14 判定。[机制: cities2-kb Transportation/Service buildings][边界: 14 分册]
- **重卡禁行 `Heavy Traffic Ban`（District 政策）**：禁止卡车及其他重型车辆进入该 District，可降低噪声与空气污染、缓解拥堵；**高速公路不受该政策影响**。它是 District 级政策而非逐路段/逐车道禁货；**本地配送、服务车辆是否豁免未确认**，不得假设豁免，也不得假设工业/港区车辆自动有例外。[机制: cities2-kb Policies §District policies][研究: cs2-traffic-mechanics §10.5]
- **燃油车禁行 `Combustion Engine Ban`（District 政策）**：禁止燃油车辆进入，**District 内居民或企业所属车辆例外**；可降低区内噪声与空气污染。它不是电动车配送车队机制，也不等于重卡禁行；对外部配送/服务车辆的实际影响须实机或人工复核。[机制: cities2-kb Policies §District policies]
- **单行、步行街与服务车寻路**：服务车辆按总路径成本分派；单行道不可逆行，会让垃圾、邮政、消防、商业配送等服务车绕远甚至无法到达；道路/区政策/步行街改造后需复测服务车是否被切断。`Pedestrian Street`（20 km/h 档）按道路表仅允许步行及服务/配送等车辆通行，但具体接入与服务车绕行仍须结合 03/15 与实机核验。[机制: cities2-kb Roads/Traffic][研究: §3.1、§5]
- **无原版机制的常见误写**：无“逐路段禁货”、无“货车专用道”（公交专用道不能当货车专用道；车辆类型限制属 Editor 资产组件，不是玩家逐车道工具）；无拥堵费/区域定价/按距离定价、无配送时间窗、无装卸专用限时泊位、无 UCC/自提柜、无电动车/无人机配送车队、无 VRP 动态车队机制。[研究: §10.5；论文笔记 §5.4]

## 2. 标准/论文转换表（来源 → 概念/指标 → CS2 机制 → 边界/定性）

| 来源（原文入口） | 核心概念/原文数据 | CS2 机制/字段 | 本册落地与边界 | 定性 |
|---|---|---|---|---|
| Ranieri et al. (2018) *A Review of Last Mile Logistics Innovations in an Externalities Cost Reduction Vision*, Sustainability 10, 782（全文 18/18 页已读，见 `docs/papers/reading-notes/03-parking-freight-superblock.md` §5） | 末端配送是供应链低效/高成本环节（转引最高约 28% 交付总成本）；外部性框架 `EC=f(D总里程, M载重/装载率, E_i排放因子, v速度, c_k单位成本)`；五类创新：创新车辆、邻近站点/自提点、协作物流/UCC、运输管理与路径优化、公共政策与基础设施（时间窗、城市定价、流动性积分等） | 可用 `traffic` 瓶颈/flowPercent、`vehicles.byType(deliveryTruck/cargoTruck)`、`gridmaps` 污染/噪声、货运站/仓储布局与 `Heavy Traffic Ban` 作为规划代理；不能模拟装载率、VRP、排放因子或自提点 | 仅保留“缩短运距/集中换装/减少穿行/保护敏感受体”的规划概念与五类创新定性清单。**删除旧稿误归属**：论文未给出“外环1–2 km配送中心”“外部公路货运占比≤50%”“列车/货轮替代 OD”“电动车末端配送”条款；UCC/自提柜/时间窗/拥堵定价/EV/无人机/VRP 均不入原版机制。[论文笔记 §5.3–5.5、§9.7] | 参考概念（不可作硬阈值） |
| GB/T 36670-2018《城市道路交通组织设计规范》（经 01/15 转换卡，概念层） | 先整体后局部的区域交通组织、单行/禁行/限行/出入口与路内管理 | 道路资产与等级、单行、No Left/Right/Straight、环岛、District 政策、交通灯/停牌（15 操作）；评价用 `traffic`/`vehicles`/`road_graph` | 04 只借用“区域分流—走廊组织—节点控制—方案复测”的组织思想；**不把货运专用道/逐路段禁货写成游戏可设机制**，不移植设计速度/宽度/配时等工程数值。[机制: CS2_CONVERSION_MAP §3.1] | 概念+机制（经 15） |
| GB 3096-2008 声环境功能区、GB 50137-2011 用地分类（背景概念） | 噪声敏感建筑保护、工业/交通与居住用地分类及防护隔离思想 | `gridmaps.noisePollution/airPollution`、`NOISE_BUFFER_VIOLATION`、`POLLUTION_BUFFER_VIOLATION`、`zoning`/`buildings` 受体判定 | **不作 04 的数值依据**：两项标准原文均不含 400/500/800/1000 m 缓冲、500 m 货运站退界、150 m 货运禁行或 500/200 m 取水口条款；缓冲数值全部归 09 的脚本 T4 口径，dB(A) 不直写为游戏字段。[旧稿核对说明][工具 T4] | 概念参考（数值归 09 T4） |
| 机制研究：`docs/research/cs2-traffic-mechanics.md` §10.5 与 `cities2-kb` Policies/Transportation | Heavy Traffic Ban（高速不受影响；本地配送/服务车豁免未确认）；Combustion Engine Ban（区居民/企业车辆例外）；单行影响服务车；Cargo Train 缩短外运成本/时间并减少高速卡车流；货运距离成本 | 见 §1.1–§1.3 字段与政策 | 作为本册机制主依据；旧稿“逐路段禁货/卡车专用道/OD 替代/电动车配送”等更正为机制边界或 `excluded_non_cs2`。 | 机制（版本敏感项待实测） |
| `cities2-kb` Economy/Production 与供应链概念（11 分册接口） | 企业优先本地销售，出口越远利润越低/市场逐渐饱和；仓储可缓冲产销波动；本地加工延长供应链但无企业运费/利润直读字段 | `production.resources[]` 的 `production/consumption/balance/status/importExport/stored`、`demand.storage`、`companies/households`、`vehicles.byType` | 以本地“资源/加工—商业/消费”闭环缩短运距；仓储/物流园区靠近对外干线但不贴敏感受体；不得把 `importExport` 当精确进口占比，不得伪造吨位 OD；企业运费/利润标 `UNOBSERVABLE_MANUAL_CHECK`。[11 分册；机制 Economy/Zoning] | 机制+参考概念 |
| 选题 16「Freight MFD」来源缺口 | 未取得合法公开全文；原误名文件实为 Fuad et al. (2022) DQN 信号控制论文（20 页），已按实际题名 `Adaptive_Deep_Q_Network_Traffic_Control_Fuad_2022_Sustainability.pdf` 归档，**不是货运 MFD**，无货运 MFD 模型/数据 | 无 | **本册不引用**；Freight MFD 模型/数据保留为来源缺口，取得正确原文并全本阅读前不写 Freight MFD 规则。[论文笔记 §3.0] | 来源缺口 |

## 3. 货运分区 / 走廊 / 仓储 / 铁路陆侧 / 重卡禁行规则

### 3.1 货运分区与选址

- 工业、物流仓储、货运站宜集中布局在城市外缘或工业组团边缘，紧邻对外高速/快速路/铁路接口，形成独立货运出入口；**不把物流园区、仓储或大型货运站放进市中心、居住区、学校/医院集中区或步行商业核心**。
- 物流园区/仓储与敏感受体（住宅、学校、医院、取水口等）之间按 09 的 T4 缓冲隔离，具体距离见 §4；重污染工业的选址与缓冲以 11/09 为准。
- 大型货运枢纽、港口/机场陆侧总规、新片区或涉及既有主干路/立交/跨河桥隧/岸线/地形平整的货运方案，走 System 2 慢深思 + 人类市长 T0 审批（重大定位给 2 个备选）；不属于 System 1 快反射。
- 原版没有独立“城市配送中心”必选 prefab 或独立配送机制；可用货运火车站/货运转运站仓储、仓储类 prefab、工业/仓储分区或外环物流地块近似。落地前先由 snapshot-analyst 用 `cs2_find_prefabs` 核对实际可用 prefab/升级件，缺项时标 `[人工接管]`，不得编造资产。
- **选址核验顺序**：① 对外高速/铁路/港口机场接口可达性与道路等级（`road_graph.junctions[].outsideConnection`、`roads.prefab`）；② 既有/规划敏感受体（住宅/学校/医院/水源）与 09 缓冲；③ 可用连片地块、地形/坡度与市政容量（05/07）；④ 集散道路余量与 `traffic` 瓶颈；⑤ 预算/维护费与分期。任一关键项缺失时在提案卡标 `UNOBSERVABLE_MANUAL_CHECK` 或 `[人工接管]`，不按绿灯。
- **园区内部布局原则**：货运出入口独立设置并直接接入货运干路/对外连接，避免货车穿越办公/访客/步行主入口；仓储/站场与敏感受体之间留防护绿带/道路/市政走廊；内部道路与交通组织在 01/15 联审时复核（不写建筑尺度/装卸场工程尺寸）。
- **可用资产核验**：仓储/货运站/港口铁路连接/中转站等实际 prefab、解锁条件与升级项一律先 `cs2_find_prefabs`/`cs2_prefab_info` 查证；未解锁或不存在时降级为“外环工业仓储地块+对外公路连接”方案，不编造建筑。

### 3.2 货运走廊与客货分离

- 货运主廊道优先走对外高速/快速路—城市主干路—货运站/物流园区；**不让货运流穿行居住片区、学校/医院或步行商业核心**（旧稿无依据的 150 m 数值口径已删除，不设为数值红线）。
- 对外连接与工业区之间应有直接、连续的货运路径；避免货运通道与公交走廊、生活性支路共线穿越。道路等级、匝道/立交与开口位置由 01 控制，单行/禁转/信号/环岛由 15 控制。
- 工具 `audit_multimodal_transit.py`：`FREIGHT_THROUGH_RESIDENTIAL` 以日车次 ≥50（`--freight-threshold`，T4）判居住片区货运穿行冲突，但该判定需要人工/补充的 `industrial_flows`/`freight_flows` 或路段 `freight_flow`/`truck_volume` 数据；**CS2 原生快照不产出这些字段**，缺失时冲突判定应标 `UNOBSERVABLE_MANUAL_CHECK`，不得按 0 冲突放行。几何仅端点时同样标 `ENDPOINTS_ONLY`/人工截图复核。
- 同一脚本对快速路相邻出入口 <1000 m、主干路沿街开口 <150 m 记 `DENSE_HIGHWAY_OPENING`（T4 工具口径，非国标原文），用于提醒 01/04 避免货运开口过密、冲突点过多。
- **服务性配送与重卡的分离**：城市支路/居住街坊只承担末端配送轻型车流，重卡集疏运优先在快速路/主干路完成；若必须进入商业/工业服务点，设定短路径并从主路直接开口，避免借道居住支路。CS2 不能按车型定义道路（除 Editor 资产设置），所以只能靠路网拓扑、单行/转向与 District 政策引导，不能宣称“重卡禁止走这条路”。
- **跨区过境与捷径**：跨城/过境车流会利用更省成本的外部连接捷径并入路网（包括货运卡车）；新修货运连接或高速出入口前查 `road_graph` 连通性、`audit_road_hierarchy.py` 的 shortcut/高穿行度路段与 `traffic.worstRoads`，避免把过境重卡引入城区（01/15 联审）。

### 3.3 仓储与铁路陆侧

- **仓储/换装节点**：仓储/物流园区宜靠近对外货运走廊与工业组团，既服务本地配送，又避免配送车穿城；`demand.storage` 与 `production` 的缺口/盈余可作为仓储需求与布局的代理参考，最终以实际需求与预算复核。
- **铁路陆侧**：`Cargo Train Terminal` / `Cargo Transfer Station` 应设于工业区或物流园区边缘，独立于客运站，接入铁路干线与对外铁路连接，并以高等级道路接入货运走廊；车站会产生大量配送货车流，道路集散优先级应与站场同等重要，不能只接一条生活支路。
- **货运线路**：用 `transit_stops.cargo/outsideConnection` 与 `transit_lines.isCargo/active` 核对货运站点与运营线路；企业可无线路使用车站仓储，建立货运线后可接收来自外部连接的货运列车。车站仓储/线路可降低长途公路卡车流与贸易运输成本，但**不能伪造“每列/每艘替代多少卡车”或吨位 OD**；效果以 `vehicles.byType`、交通瓶颈、`production` 平衡与人工线路面板观察。
- **港口/机场陆侧接口**：14 选定港口/机场及其货运设施后，04 负责核验陆侧道路/铁路接入能力、仓储缓冲与集疏运组织；港口/机场货运入口与客运/游客集散入口分离，避免货车流直接穿过港区外的生活街坊或旅游核心。港区/机场本体、岸线、航道、泊位、跑道、码头外观与升级件由 14 提出，复杂接轨/外观/地形由人类手操 `[人工接管]`。
- **仓储功能与边界**：仓储/物流地块用于缓冲产销、集中收发货与换装，不应替代工业生产用地；工业/仓储分区边界与本地配送需求匹配，避免“先大建仓储、无货源”或“有货源无集散空间”。大型仓储/枢纽不得贴邻旅游/滨水公共空间，涉及 12/14 时先联审。
- **大型枢纽一体化**：货运站/港口/机场陆侧如配置铁路连接或仓储升级，须同步核验站场道路集散、轨道接入与 02/14 边界；货流高峰期不得把排队车辆溢到主干路/生活街坊；具体站场尺度/轨道几何由 01/02/14 与 `[人工接管]` 复核。

### 3.4 重卡禁行与燃油车禁行规则

- **`Heavy Traffic Ban` 启用前置（缺一不得启用）**：
  1. **已有替代货运走廊**：经 01/04 确认可经高速/外环或非禁行干线完成集疏运（高速不受该政策影响，但仍须能接入实际装卸点）；替代路径坐标/路段写入提案卡。
  2. **District 边界正确**：禁行 District 不包含工业区、物流园区、货运站、港口/机场货运大门等货源地与关键通道；居住/学校/医院/步行街等敏感片区优先纳入，但须与工业/货运点分属不同 District。District 混合居住与工业时先拆分边界或改路网，不能靠禁行硬切。
  3. **服务/清运/配送通路复核**：人工确认垃圾清运、回收、邮政、消防/急救、市政重型服务车与商业配送未被切断；**不得假设本地配送/服务车自动豁免**（原版机制未确认）。若唯一通道会被切断，先改 District 边界或修替代路。
  4. **启用前后复测**：核验 `FREIGHT_THROUGH_RESIDENTIAL`（有补录 flow 数据时）归零/不恶化、`vehicles.byType` 的 `deliveryTruck/cargoTruck` 与 `deadlocks`、`traffic` 瓶颈、`production` 缺货与商业/垃圾清运通知；至少观察 1 个游戏周期（人工复测口径，非脚本硬阈值），若配送失败/缺货/拥堵转移到相邻居住区，回滚政策。
- **边界与例外**：禁行不能替代物理客货分离与 09 缓冲，不得以“已开禁行”为由让货运走廊贴居住区走；工业/港区/货运站周边不设重卡禁行。垃圾清运、回收与消防/应急路线见 07/13。
- **`Combustion Engine Ban`**：仅按原版 District 政策使用（燃油车辆禁入，District 内居民/企业车辆例外）；不是电动车配送机制，也不替代公交/步行/轨道改善。启用前须联审 02/03/09/10/15 与 06 预算，确认外部配送/服务/应急车辆未被误伤；由人类审批并在启用后复测，不由 04 单独启用。
- **政策复测监控表（人工/代理口径）**：

| 监控项 | 数据/来源 | 判定与动作 |
|---|---|---|
| 重卡/配送车活动 | `vehicles.byType.deliveryTruck/cargoTruck`（瞬时代理） | 数量异常波动、停驶/绕行增加 → 人工查线路/配送面板，必要时回滚 |
| 拥堵与瓶颈 | `traffic.cityTrafficFlowPercent`、`bottlenecks`、`worstRoads` | flowPercent 下降、瓶颈扩散到相邻居住/工业入口 → 查替代路径 |
| 停驶/死锁 | `vehicles.queueHeads`、`deadlocks`、`stoppedWaitingFor` | 出现 deadlock/异常排队 → 优先查单行/禁转/禁行叠加 |
| 工业生产与供给 | `production.resources[].balance/status`、`topDeficits` | 缺货/缺口扩大且与政策时间相关 → 回滚或调整 District 边界 |
| 商业/清运/市政 | 游戏内通知、垃圾/清运面板、人工截图 | 配送失败/垃圾积压/服务车无法到达 → 回滚 |
| 污染/噪声 | `gridmaps` 与 09 工具复测（可选） | 热点未降或转移到邻区 → 联合 09 复核与调整缓冲 |

- **政策叠加顺序**：先物理隔离/替代走廊，再重卡禁行（如确需），最后才评估燃油禁行；不要同时启用多个 District 政策导致归因困难；每次仅改一项并留基准档/截图。
- **District 边界操作**：尽量以主干路/河流/铁路等天然屏障划分；每轮检查 `cs2_district_detail` 的 `nodes/polygonArea` 与政策列表，确保禁行边界不在工业地块或货运出入口上“切一刀”。

## 4. 污染 / 噪声 / 安全边界接口（引 09 / 13 / 15）

- **工具 T4 缓冲（非国标原文值；仅引用 `audit_city_systems.py` 常量，详细解释归 09）**：

| 源类型（`POLLUTION_BUFFER` / `NOISE_BUFFER` 键） | 污染缓冲（距最近敏感受体用地边界） | 噪声缓冲（距最近敏感受体） | 04/14 接口说明 |
|---|---|---|---|
| 货运站/物流园区/港口陆侧（`freight` / `port`） | 500 m = 62.5 格 | 150 m = 18.75 格 | 货运站与港口/机场陆侧共用接口口径；港口本体选址/岸线归 14，09 复核敏感受体 |
| 一般工业（`industry`） | 400 m = 50 格 | 100 m = 12.5 格 | 工业区与居住/学校/医院间按 09/11 留隔离缓冲 |
| 重污染工业（`heavy_industry`） | 800 m = 100 格 | 100 m = 12.5 格 | 工业选址与下风向/下游风险归 11/09，04 不重复设阈值 |
| 铁路线（`rail`/`railway`/`train`） | — | 50 m = 6.25 格 | 货运铁路曲线端点几何不得用于弦线噪声判定，须人工截图复核 |
| 快速路/高速/主干路（`expressway`/`highway`/`arterial`） | — | 50 m = 6.25 格；次干 30 m = 3.75 格；支路 20 m = 2.5 格 | 货运走廊选线按 09 噪声缓冲核验，树带仅辅助、不替代退界/声屏障 |
| 其他污染源（电厂、垃圾、回收/污水等） | 见 09/07：800/1000/300 m 等 | 见 09 | 04 不把环卫/污水/电厂距离条款写入货运规则；由 09/07 主责 |

- **判定边界**：缓冲从最近敏感受体用地边界起算，不从厂界/园区外缘起算；缓冲区只允许防护绿地、道路、市政走廊、停车等隔离性用途，不得划入居住/商业/学校/医院/养老院；无“绿化抵消污染”例外。风向/下游/水源与取水口风险、风向未知时的保守口径（`max(基础缓冲,1000 m)`）、污染源清单盲区均按 09 执行。
- **工具输出与几何**：`audit_city_systems.py` 输出 `POLLUTION_BUFFER_VIOLATION` / `DOWNWIND_POLLUTION_RISK` / `NOISE_BUFFER_VIOLATION` / `WATER_INTAKE_CONTAMINATION_RISK`；目标 critical/high 清零。风向、污染源类型/位置、道路/轨道曲线真实几何（`ENDPOINTS_ONLY`）无直读字段时必须 `UNOBSERVABLE_MANUAL_CHECK` + 人工截图，不得按 0/弦线放行。
- **安全/应急/服务接口（13/07/03/15）**：禁行 District、单行道、Pedestrian Street、路障/封路式改造不得切断消防/急救/警察（13）、垃圾/邮政/市政服务车（07）与商业配送（03/04）通路；大规模改造需保留服务车环路与应急替代路线。重型车辆通行噪声/振动问题按 09 噪声缓冲与 03/15 慢行街设计处理；学校/医院/步行街周边优先宁静化与分流，而不是只靠禁行。
- **与 09 的分工**：04 只把货运源头、线路、站场坐标和暴露距离交给 09；09 负责工具 T4 数值/风向/水体/污染源清单/复核裁决。04 不自行另设污染/噪声阈值，也不引用不存在的国标距离。[本手册 §2][09 分册]
- **与 13/15 的安全接口**：危险品/重货运输、学校/医院/步行街周边优先考虑降速/宁静化（15）与应急替代通道（13）；可动桥/灾害封路会中断货运/服务车通路，需保留备用路径并人工核验（15/09）。

## 5. excluded_non_cs2 清单（不写入手册操作或硬阈值）

- **迁往 14 分册**：港口/码头/泊位/航道/岸线/船舶/货船/油轮、机场/跑道/航站楼/飞机/货运航空、港区外观与海岸/填海/地形改造、港口/机场本体占地尺寸与工程升级件；04 仅保留陆侧接入接口。
- **工程与构造细部**：道路/铁路路基、轨道曲线半径、轨枕/道床/限界、站场配线工程、仓库结构与消防构造、道路宽度/缘石半径/视距三角、装卸机械型号等。
- **无游戏字段的物理量/标准误引**：dB(A) 直接限值、g/km 或 ton·km 排放、企业级排放因子；400/500/800/1000 m 或 150 m 作为国标原文的写法；GB 50137/GB 3096/CJJ 37/GB/T 50546 中并不存在的客货分离/货运站/退界条款；精确垃圾/污水设施国标距离（归 09/07）。
- **原版无机制**：逐路段/逐车道禁货；货车专用道（bus lane 不是货车专用道；Car Lane restricted vehicle types 是 Editor 资产设置）；拥堵费、区域/按距离定价、配送时段/时间窗、装卸专用限时泊位、UCC/自提柜/快递柜、电动车/无人机/货运自行车配送车队、VRP/动态路径/车队平台、按车型分配末端配送车队。
- **无字段数据与不可伪造指标**：v/c、HCM 服务水平、米制排队长度、货运吨位、车次 OD 矩阵、逐企业运费/利润、精确进口占比、日配送车次、车站吞吐吨位；`importExport`、`vehicles.byType`、`flowPercent` 只能作代理，不等同于这些指标。
- **论文纠偏与来源缺口**：删除 Ranieri 2018 未支持的“外环1–2 km配送中心/外部公路货运占比≤50%/每列货轮替代重卡 OD/电动车末端配送”全部归属与数值；原 Freight MFD 误名文件实为 Fuad et al. (2022) DQN 论文、已按实际题名归档，Freight MFD 原文列来源缺口，不得作为 04 依据；未取得完整原文或未完成全本阅读/转换卡的物流园区/货运枢纽国标数值不写入本册。
- **非 CS2 业务口径**：企业战略/税收优惠、物流企业运营 KPI、城市配送碳核算、道路货运年检/从业许可等，均不作规划院游戏内判据。
- **不得冒充 CS2 机制的标准概念**：货运枢纽分级/物流园区分类代码、仓储用地容积率/建筑系数、配送中心服务半径、共同配送组织模式等只可作规划背景，无游戏对应字段或资产时不得写成可执行规则；未取得完整原文或未完成全本台账的标准不引用数值。
- **版本敏感规则**：重卡/燃油禁行规则以当前 `cities2-kb` Policies 与实机为准；城市政策/补丁可能调整解锁里程碑、参数或豁免，旧稿数值不作永久承诺。

## 6. 提案卡字段与跨局联动（≤20 行提案卡）

- `[依据]` 本册 §1–§4 条目 + `cities2-kb` 机制/研究笔记 + 脚本证据；标注 `[工具:T4]` 与 `[论文/参考概念]` 定性。
- `[模式/身份]` `finite` / `unlimited`（未锁定先阻断）+ `save_id`/`run_id`/`synthetic`/`revision`。
- `[现状]` 现有货运站/仓储/港口机场陆侧位置、货运线路 `isCargo/active`、工业/仓储分区与需求、道路等级与对外连接、`traffic` 瓶颈/flowPercent、`vehicles.byType` 代理、`production` 缺口/进出口代理、最近敏感受体与 §4 边界、缺失数据清单与 `UNOBSERVABLE_MANUAL_CHECK`。
- `[提案]` 候选货运走廊坐标/路段/道路等级、仓储/货运站选址（重大项给 2 个方案）、铁路/陆侧接驳、District 边界与政策名单、替代货运路径、需 01/02/05/06/09/11/12/14/15 联审项、分期与回滚基准槽。
- `[冲突仲裁]` T0–T5 冲突与裁决；污染/噪声/水源/安全红线未清不得进入施工单。
- `[风险/审批]` `[人工接管]` 清单（复杂铁路接轨、港口/机场外观、地形/岸线、不可自动布局资产）、`UNOBSERVABLE_MANUAL_CHECK` 人工核验提示、预算/OPEX 风险与复测计划。
- 流程纪律：主控只读稀疏摘要和 ≤20 行提案卡；施工由 builder-ops 持 `work_order.lock` 串行执行（先路后楼、dryRun、失败 >2 次熔断）；builder 回执 ≤15 行；04 不直接调用 CS2 写工具。
- **联审纪律**：仅命中触发条件才唤醒对应局；未命中不打扰；输入缺失（缺 `audit_*.json`、缺补录 flow、缺风向/几何）先请 snapshot-analyst 补采摘要或请人类人工面板核验，不得按 0/绿灯假设。各局回执给 04：结论、改动/约束、证据定位（文件/条款/工具输出）与未消除风险。
- **回执与留痕**：政策启用/调整前后留存 `audit_*.json` 摘要、截图/面板时间与回滚基准槽；旧 revision 产物失效需新 run 重扫（INDEX 身份契约）。

| 联动局 | 触发条件（命中即联审） | 04 需提供给对方/需对方确认 | 依据 |
|---|---|---|---|
| 01 路网 | 货运走廊新增/改线、货运站或港口/机场陆侧出入口接主干路/立交/跨河桥隧；开口过密或存在 Braess/捷径风险 | 04 给廊道坐标、出入口、替代路径；01 确认道路等级、立交匝道/开口间距、过境剥离与路网冗余；曲线/桥隧/地形按 `[人工接管]` | `audit_road_hierarchy.py`；`audit_multimodal_transit.py` dense_openings |
| 02 轨交公交 | 拟建/调整货运铁路、货运转运站、港口铁路连接或货运线与客运/公交走廊交叉 | 04 给货运线路/站址与陆侧集疏运需求；02 确认客货分离、对接外部铁路、避免挤占客运站/公交走廊 | `transit_stops/transit_lines`；机制 Cities2-kb Transportation |
| 05 用地住房 | 新增工业/物流/仓储用地、货运设施影响居住/学校/医院/地价或需 TIA | 04 给选址与缓冲范围；05 确认区划、用地混合、TIA/系统 2 与住房/地价外溢 | INDEX 联审；05 分册 |
| 06 经济财政 | 新建货运站/仓储/港口陆侧或购置升级、生产缺口/进出口异常、`finite` 现金/OPEX 紧张 | 04 给投资/维护与贸易代理；06 核预算、现金储备红线、贷款与分期；`finite` 下优先低成本干路 | `budget`/`production`；`city_growth_check.py` |
| 09 生态韧性 | 货运走廊/站场/陆侧园区靠近敏感受体、水源/生态敏感区；风向未知或几何仅端点 | 04 给源点/廊道坐标与距离；09 判污染/噪声/水/下风向与 T4 边界，输出 `UNOBSERVABLE_MANUAL_CHECK` 项 | `audit_city_systems.py`；09 分册 |
| 11 产业资源 | 新增/扩建工业、资源开采加工、仓储需求、供应链缺口或进出口压力 | 04 给物流/仓储/陆侧接口建议；11 确认资源—加工—商业闭环、工业类型与污染边界，避免把高污染货流贴居住 | 11 分册；`production`/`resources` |
| 12 旅游休闲 | 货运走廊/仓储/港区靠近旅游景区、滨水地标、游客集散或步行街 | 04 给出入口与货车流线；12 确认不侵蚀旅游吸引力/滨水公共空间/游客安全，集散客货分离 | 12 分册；INDEX 联审 |
| 14 航空水运 | 港口/码头/机场/货运航站、岸线/航道/跑道或陆侧集疏运接口 | 14 决定门户选址/规模/水空设施与岸线约束；04 负责陆侧道路/铁路/仓储接入与缓冲；联合核验货车流与噪声污染 | 14 分册；`service-buildings`/`transit_stops` |
| 15 交通组织 | 单行/禁转/信号/环岛/限速/道路改型影响货运或服务车路线；Heavy Traffic Ban/Combustion Engine Ban 与路网组织叠加 | 04 给货运走廊与替代路径；15 确认单行配对、路口控制、慢行/公交冲突与服务车不为逆行绕死；政策启用后复测 `vehicles`/`traffic` | 15 分册；研究 §10.5 |
| 附：03/07/13 | 装卸/路侧停车/步行街改造、垃圾/邮政/市政清运、消防/急救通路受影响 | 03 核装卸与慢行冲突；07 核清运/服务车余量；13 核应急替代通路；任一受影响先改边界/路网再启用政策 | 03/07/13 分册 |

## 7. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|---|
| 在居住/学校/医院/步行街 District 启用 `Heavy Traffic Ban`，却没有替代货运走廊 | 货车绕行相邻居住区或配送失败、工业缺货、商业断供、清运异常、拥堵转移 | 先经 01/04 修通高速/外环—货运干路—货运站替代路径，确认边界不含工业/货运设施，复测 `FREIGHT_THROUGH_RESIDENTIAL` 与 `vehicles`/`traffic` 后再启用 | 机制 Policies；工具 `audit_multimodal_transit.py` |
| 把重卡禁行当物理隔离替代品，或假设本地配送/服务车自动豁免 | 服务车/垃圾/邮政/消防被卡、工业与商业断供；禁行区仍被污染/噪声包围 | 先做选址缓冲与客货分离；禁行仅作补充，人工核验所有服务/清运/应急路线，必要时改 District 边界或修替代路 | 机制 Policies/研究 §10.5；07/13 |
| 把货运主廊道、货运站或港口/机场出入口接进生活街坊、公交走廊或支路；误以为可设“卡车专用道”/逐路段禁货 | 重卡穿区、学生/医院高危、公交与慢行被挤压、瓶颈转移到下一个路口；规则无法落地 | 用对外高速/快速路/主干路组织货运，独立接入货运设施并优先保障站场集散；无专用道时用道路等级/单行/区政策组合，不伪造机制 | 机制 Roads/Traffic；研究 §10.5 |
| 忽略单行/步行街/禁转改造对服务车与配送车的绕行影响 | 垃圾/邮政/消防/商业配送绕远或无法到达，垃圾积压、建筑缺服务、商业订单失败 | 改造前查服务车路径与替代环路，改后复测 `vehicles.deadlocks/queueHeads`、交通瓶颈与服务覆盖；与 03/07/13/15 联审 | 机制 Roads §Directions/研究 §3.1 |
| 0–5000 人冷启动或 `finite` 现金紧张时抢建 `Cargo Harbor`/货运铁路终端/大型物流园 | 高 CAPEX/OPEX 拖垮现金流，路网未成形时大量货车流堵死集散区，占位与负担超需求 | 冷启动先用对外公路/铁路连接+工业货运干路；港口/机场门户由 14 按需提出；货运铁路/仓储待产业需求、预算、缓冲与审批成熟再建 | 机制 Transportation；06/14 分册 |
| 货运站只接支路、不接铁路干线与对外连接，或与客运站混设在同一走廊 | 货车排队溢出到生活支路，客货冲突、站场吞吐低、列车接发困难 | 站场独立设于工业/物流边缘，同接铁路干线/对外连接与高等级货运道路；02/01 复核接轨与道路集散，复杂接轨 `[人工接管]` | 机制 Transportation；02/01 |
| 把货运站/仓储/港口陆侧贴着住宅、学校、医院或水源，指望行道树/绿篱抵消污染噪声 | 空气/水/噪声污染与健康风险，地价下滑，T1 红线触发 | 按 §4 的 09 T4 缓冲与下风向/下游/水源规则隔离；缓冲带只放绿地/道路/市政走廊/停车，不建敏感受体 | `audit_city_systems.py`；09 分册 |
| 把 Ranieri 的 1–2 km 配送中心、≤50% 外部公路占比、列车货轮替代 OD、电动车配送等误归属写成游戏规则；伪造吨位/OD/v/c | 规划结论无依据、验收无法测、误导投资与政策 | 仅保留外部性与五类创新概念；CS2 只写可操作布局/政策/字段，盲区一律 `UNOBSERVABLE_MANUAL_CHECK`，来源纠偏见 §2/§9 | 论文笔记 §5/§9；本册 §5 |
| 用 `traffic.flowPercent` 高低或 `vehicles` 总计数直接宣称货运合规/无穿行，忽略 OD/吨位盲区 | 误判绿灯、漏掉货运穿行/缺货/拥堵 | 明示 `UNOBSERVABLE_MANUAL_CHECK`，用 `vehicles.byType`、瓶颈/死锁、补录 flow 与人工线路面板交叉核验，不把代理当硬证据 | 本册 §1.2；capability-truth-matrix |
| 把仓储/物流园区或货运入口贴近旅游景区/滨水公共空间且不做客货分离 | 游客安全/体验下降、滨水/公共空间被货车流侵蚀、与 12/10 冲突 | 仓储/货运入口避开旅游核心与滨水地标，游客集散与货运流线分离，与 12/10/14 联审 | 12 分册；INDEX 联审 |

## 8. 冷启动 0–5000 人（物流口径，非脚本硬阈值）

- **先锁模式与身份**：主控确认 `finite`/`unlimited` 与 `save_id/run_id/synthetic/revision`，未锁定不出建设提案；0–5000 人阶段以低成本、可逆的对外通道与工业区道路接入为主。
- **默认配置**：优先打通对外公路（地图已有对外高速/铁路连接视地图而定）—工业区货运干路—居住区隔离；不抢建港口/码头/机场（归 14）、不抢建大型货运铁路终端/大型仓储园。原版没有独立“配送中心”必选资产，小规模配送由商业/工业建筑生成的配送货车完成。
- **升级触发**：当工业/商业需求与 `production` 缺口/进出口压力出现、`vehicles.byType` 显示配送/货运卡车持续拥堵或 `traffic` 瓶颈重复出现在工业出入口、06 预算/现金储备可承受维护费、且 09 缓冲可达标时，再评估仓储/物流地块与 `Cargo Train Terminal`/`Cargo Transfer Station`（需有可用铁路接入与对外连接）。港口/机场由 14 主导，重大新片区/铁路干线/大型枢纽走 System 2 + 人类市长 T0 审批（给 2 个备选）。
- **冷启动验收底线**：`audit_multimodal_transit.py` 的 `freight_residential_conflicts=0`（仅有可靠补录 flow 数据时；否则 `UNOBSERVABLE_MANUAL_CHECK`）；`audit_city_systems.py` 无污染/噪声/水源 critical/high；货运走廊不穿市中心高穿行度主干；如确需 `Heavy Traffic Ban`，必须先有替代走廊并人工确认服务/清运/应急通路。
- **接力与回滚**：snapshot-analyst 只读采数并输出 `audit_*.json`；复杂港口/机场外观、铁路接轨、地形/岸线由人类 `[人工接管]`；施工只由 builder-ops 在人类批准与持锁后执行，施工前后存基准槽/复测，恶化即回滚；严禁 04/规划局直接写档或调用 CS2 写工具。

| 阶段 | 负责方与动作 | 验收/留痕 |
|---|---|---|
| 模式/身份 | 主控确认 `finite`/`unlimited` 并绑定身份；未锁定不派建设单 | `logs/save-profile.json`/`detect_game_mode.py`、`IDENTITY_*` |
| 采数与摘要 | snapshot-analyst 只读采数，运行 `audit_*.json`、`find_buildable_zone`、`city_growth_check` 摘要 | 缺数据标 `UNOBSERVABLE_MANUAL_CHECK`；04/主控不读 raw JSON |
| 提案与审批 | 04 出 ≤20 行提案卡；01/02/05/06/09/11/12/14/15 联审；重大项人类市长 T0/System 2 | 2 个备选、冲突仲裁、人工接管清单 |
| 施工 | 仅 builder-ops 持 `work-order.lock`（含 revision），0 倍速、基准槽、dryRun、先路后楼、失败 >2 次熔断 | builder 回执 ≤15 行；空闲无锁；按其流程更新台账/注册表 |
| 验收/回滚 | snapshot-analyst 复测；carto 出图；人类核验 `[人工接管]` 与盲区 | 对比前后 KPI/代理；恶化按基准槽回滚并记录 |

## 9. 来源与复核记录

- **已读取并用于本稿核对**：`AGENTS.md` §7、`docs/manual/INDEX.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/papers/reading-notes/03-parking-freight-superblock.md`（Ranieri 2018 全文 18/18 页；选取 16 档案错配记录）、`docs/research/cs2-traffic-mechanics.md` §10.5 及服务车/单行/道路/政策相关节、`docs/standards/reading-notes/03-active-parking-street.md`、`docs/standards/reading-notes/11-12-14-industry-tourism-transport.md`、`docs/capability-truth-matrix.md`、`scripts/audit_multimodal_transit.py`、`scripts/audit_city_systems.py`（`POLLUTION_BUFFER`/`NOISE_BUFFER` 常量）、`docs/manual/04-freight-and-ports.md` 旧稿；机制侧核查 `cities2-kb` Policies/Transportation/Service buildings 与 CS2MCP `RequestHandlers.Vehicles.cs`。
- **旧稿纠偏清单**：① 删除/迁移港口/码头/岸线/航道/货船/港口尺寸与海岸工程（归 14），04 只留陆侧接口；② 删除或降为概念：Ranieri 未支持的 1–2 km 配送中心、≤50% 外部公路占比、列车/货轮替代 OD、电动车末端配送等归属；③ 删除逐路段禁货、卡车专用道、拥堵费、配送时段、自提柜/UCC、电动配送车等原版无机制表述；④ 删除国标误引：CJJ 37/GB/T 50546/GB 50137/GB 3096 不含本册旧稿所称客货分离/货运站/退界条款，400/500/800/1000 m 与 150 m 等一律改标 09 工具 T4；⑤ 删除旧稿中大量重复清单与垃圾/污水/电厂国标细目（归 07/09）；⑥ 重卡禁行改为仅按 District `Heavy Traffic Ban`（高速不受影响；本地配送/服务车豁免未确认）与 `Combustion Engine Ban` 写机制，不假设豁免；⑦ `Cargo Train Terminal` 补充“无货运线也可作仓储/类似配送中心、建线后接收外部来货、货车流大需优先道路集散”等已核机制；⑧ 补充 `vehicles.byType(deliveryTruck/cargoTruck)`、`transit_stops.cargo/outsideConnection`、`transit_lines.isCargo`、`production`/`resources` 字段与 `UNOBSERVABLE_MANUAL_CHECK` 盲区。
- **来源缺口**：选题 16「Freight MFD」正确原文尚未取得合法公开全文（已在 `docs/papers/sources.json` `known_gaps` 与 `docs/papers/INDEX.md` 登记）；原误名的 `Freight_Macroscopic_Fundamental_Diagram_1.pdf` 实为 Fuad et al. (2022) DQN 信号控制论文，已于 2026-12-20 按实际题名 `Adaptive_Deep_Q_Network_Traffic_Control_Fuad_2022_Sustainability.pdf` 归档案（仍**不是 Freight MFD**）；本稿不引用任何 Freight MFD 规则。物流园区/货运枢纽标准（GB/T 21334、GB 51157 等）已全本阅读并登记台账，转换卡见 `CS2_CONVERSION_MAP.md` §6，仅取概念、不写工程数值规则。
- **待实机/人工复核**：`Heavy Traffic Ban` 对本地配送/服务车是否豁免、工业/商业内部是否有准入例外；`Combustion Engine Ban` 对外部配送/服务/应急车辆的实际影响；单行/步行街/禁行组合下服务车绕行与缺货风险；不同 District 边界与政策叠加的实际效果；`Cargo Train Terminal`/`Cargo Transfer Station`/仓储 prefab 可用性与接轨形态；`audit_multimodal_transit.py` 的货运冲突判定在补录 flow 数据下的表现；几何 `ENDPOINTS_ONLY` 曲线段需人工截图确认。
- **版本/工具常量**：`POLLUTION_BUFFER`/`NOISE_BUFFER`/`FREIGHT_THROUGH_RESIDENTIAL` 阈值等以脚本当前常量为准；脚本更新或上游 CS2MCP 变化须按 `docs/upstream-sync-sop.md` 与项目规则复审本册，手册不替代脚本常量。
- **台账与转换卡**：本册 Ranieri 概念、09 T4 接口、货运机制已登记到 `CS2_CONVERSION_MAP.md` §6；`READING_LEDGER.json` 对应标准/论文 `full_read=complete`；GB/T 21334 等物流园区标准仅取概念、不写数值规则。
- **状态与复核记录**：本文件已随 INDEX 于 2026-12-20 封板为 **AUDITED / 已封板**（独立 `redteam-auditor` 五维复核 P0=0/P1=0，人类市长批准）；后续变更须重新触发五维审计。
