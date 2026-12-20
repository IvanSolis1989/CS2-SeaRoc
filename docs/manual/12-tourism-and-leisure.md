# 12 旅游、休闲与吸引力（tourism-leisure-agent）

> 状态：**DRAFT / 待复审**（以 2026-12-20 封板版为历史基线；本轮修订待独立五维复审与总索引验收）。
> 加载纪律：仅引用本册 + `docs/manual/INDEX.md` 仲裁金字塔；1 格 = 8 m，最大可生长地块 6×6 格；标准/论文须经 `docs/standards/CS2_CONVERSION_MAP.md` 转换；只写 CS2 实际模拟可落地的机制、字段与概念。
> 数据纪律：快照/面板缺失即 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板提示，禁止按 0 或“绿灯”处理；按 T0–T5 审查，触发适用类型时执行 TIA。

## 0. 核心思想

- **区分两种吸引力**：1.7 原版建筑和城市的 `Tourist Appeal` 是原 `Attractiveness` 指标，归口旅游。场馆的 `Appeal` 及城市 `Leisure Appeal` 信息视图反映市民休闲选择，受设施效率、拥挤及休闲类型影响。按对应面板分别留证。[本机 Base Locale: Appeal/AppealModifiers/LeisureVariety；官方 1.7]
- **旅游是“吸引力—住宿—休闲—交通—承载—居民外溢”链**：吸引力决定游客总体流入；酒店/Lodging 承接过夜；游客与居民共享商店、公园、体育场馆、地标等休闲目的地；交通决定游客如何进入与移动；承载与住房/地价决定旅游能否可持续。[机制: cities2-kb:Tourism; 国标: GB/T 18971-2025]
- **同一套休闲设施主客共享**：游客可获得与居民相同的休闲目的地与容量池，规划不得把旅游休闲做成脱离居民日常生活的封闭孤岛。[机制: cities2-kb]
- **主客共享、居民福祉优先**：公园/休闲设施首先是居民日常公共空间与福祉底盘，同时可转化为旅游吸引力；不得为游客或商业挤压居民日常休闲、避难绿地与公共空间。[国标: GB 55014-2021; 国标: GB 51192-2016; 论文: Crowding Perception Tulum 2022]
- **保护第一、生态与安全底线**：生态保育区、水源/湿地/行洪通道、防护绿地、污染/噪声敏感区不做高客流景点或酒店群；公园与景点开发先避让危险地形、水体与污染基址。[国标: CJJ/T 85-2017; 国标: GB 55014-2021; 机制: cities2-kb:Services/Pollution]
- **承载力是短板约束 + 多维校核**：同时看空间/设施/生态/心理/社会承载；容量由最紧的瓶颈设施决定（道路/停车/公交/场馆/水电/垃圾/住房/地价），不是单一面积除法。[国标: LB/T 034-2014; 理念参考]
- **早干预与分流**：用场馆当前访客/容量、`Too crowded` 通知及公交候车观察定位先堵哪里，再调接驳与分散目的地。Park Adventures 才可用园区票价和开闭；项目分流判断沿用本册审计口径。[官方 1.7；概念: LB/T 034-2014]
- **拥挤感知存在群体与热点差异**：游客可接受拥挤程度随人数增加而下降，且不同来源/类型游客标准不同；规划上转为热点容量监测、分散吸引物与公交分流，不做游客问卷或心理承载量化。[论文: Crowding Perception Tulum 2022; 概念参考]
- **旅游片区与住房供给**：并列记录已营业休闲场所的访客与容量、实际提供商业 `Lodging` 的场所、地价栅格及住宅/商业分区的占用和空余。地价代理与住房供给出现压力时，联 05 核住宅供给和用地安排，联 06 核财政影响。现实产权和租赁管制保留在论文档案。[机制: 1.7 休闲面板、`zoning`、`gridmaps.landValue`；论文概念: Tourism Activity & Urban Land Housing Market 2024]
- **季节/天气是旅游波动源**：季节改变游客量；舒适气温偏正向、酷热/严寒偏负向；规划需户外/室内休闲平衡与淡旺季弹性，不写具体温度系数。[机制: cities2-kb:Tourism; 机制: Patch 1.1.10f1; 未确认数值]
- **旅游规划成果链是检查表**：按“定位与目标—资源/吸引物—酒店/休闲设施—交通体系与游览线路—容量与分流—资源生态保护—居民与地价影响—分期投资”逐项举证；规划审批程序本身不进入游戏流程。[国标: GB/T 18971-2025; 参考概念]

## 1. CS2 实际机制与字段（services/tourism/hotel/land value/rent/traffic/budget）

### 1.1 核心机制（只写已核游戏机制）

| 机制 | CS2 实际对应 | 规划含义 |
|---|---|---|
| 旅游吸引力 `Tourist Appeal` | 原版 1.7 在建筑和城市面板用 `Tourist Appeal` 取代旧 `Attractiveness`。 | 以 Tourism 信息视图和建筑面板比较变化，配合住宿和交通检查。 |
| 酒店/Lodging | 住宿由商业 `Lodging` 供应，可出现在商业区或特定支持住宿的资产；1.7 修复游客无法抵达只可步行到达的酒店。 | 用商业租户/建筑与 Tourism 面板确认住宿，现场核步行连通。可放置商业资产允许企业入驻，仍需核实际资产是否提供 Lodging。 |
| 市民休闲选择 | 1.7 原版市民定期休闲，按空闲时间、场馆类型偏好、`Appeal` 与拥挤程度选择；场馆效率影响 `Appeal`，访客过多会降低吸引力。 | 分散不同类型和吸引力的场馆；对照 `Leisure Appeal`、`Commercial Leisure` 与设施面板的当前访客和容量。 |
| 景点 Attractions | 公园、体育、地标、娱乐和商业休闲资产的旅游/休闲作用分别看自身面板。 | 用实际候车、场馆拥挤和游客面板判断是否加强接驳或分流，避免把历史 Wiki 的选点优先级写成固定规则。 |
| 共享休闲容量 | 1.7 原版的休闲建筑及餐厅、商店等商业休闲场馆在建筑面板显示当前访客和容量。市民会降低对拥挤场馆的选择偏好。 | 同时记录场馆当前访客与容量，结合 `No visitors`、`Too crowded` 和 `Low maintenance` 区分需求、拥挤和维护问题。 |
| 季节/天气 | 季节影响旅游，游客量随天气变化；1.1.10f1 补丁说明：舒适气温正向、酷热/严寒负向。[机制: cities2-kb:Tourism; 机制: Patch 1.1.10f1] | 户外/室内休闲组合、淡旺季运力弹性；不编造温度/季节数值。 |
| 旅游交通 | 游客经道路、铁路、城际客船或飞机等外部连接到达。游客与居民共享道路及公共交通；启用 DLC 时可乘城内轮渡接驳。[机制: cities2-kb:Tourism; 机制: cities2-kb:PassengerTransportation] | 机场/港口/火车站/轮渡码头—公交/轨道—酒店—景点链；防游客车流灌入居住支路。 |
| 旅游消费/财政 | 游客在商业消费、支付公交票价；商业需求受 `Tourists` 因子影响；预算只给分类收支，不单列旅游收入。[机制: cities2-kb:Tourism; 工具: budget] | 旅游收益通过商业税基/费用/公交票款回流；OPEX/维护/淡季亏损要纳入财政评估。 |
| Park Adventures（已发布；存档授权待核） | 扩展包提供 `Park District`，可与普通行政区重叠；四类主题为城市公园、动物园、自然保护区、游乐园。`Manage Park` 面板提供 `Economy`、`Rating`、`Statistics`、`Unlocks`、`Policies`；可设票价、员工/维护预算与开闭。 | 在已启用 DLC 的存档核园区收支、访客到达方式、拥挤、维护与评级。园区费用/维护在预算面板列 `Park Fees`、`Park District Upkeep`；锁定 MCP 未专门登记这些字段。 |

- **原版公园维护（1.7.0f1）**：Parks & Recreation 在里程碑 2 解锁。维护影响设施效率，官方说明维护高于 75% 保持完整效率，低于 80% 会触发车辆派遣；维护库可分配服务区，车辆沿道路运行。看设施面板与 `Low maintenance` 再决定调度；脚本几何初筛独立于这些游戏阈值。

### 1.2 快照字段、代理与盲区

| 类别 | 字段/工具（直接可读） | 状态/边界 | 用法 |
|---|---|---|---|
| `services` | `services.electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}`；`services.water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}`；`services.garbage.accumulationRate`。[工具: source_contract.py/validate_snapshot_schema.py] | source_direct；`services` **无旅游/酒店/休闲字段**；说明写明医疗/教育覆盖等目前查 statistics，旅游专项不在服务块。 | 扩容景点/酒店群前先核水电/污水/垃圾余量；不是旅游 KPI。 |
| `tourism/leisure` | 快照无旅游/休闲专用块；`audit_city_systems.py` 从 `leisure`（venues/attractions/parks）计算使用率；采信须有显式 `visitors`/`visitor_count` 与正的 `capacity`。[工具: audit_city_systems.py] | `leisure_venue_capacity_visitors` 为 **blind**；正式 source-aligned 契约无该块，缺失时 `leisure_status=UNOBSERVABLE`、计数为 null；手动补录仅诊断、不得冒充 source_direct 绿灯。 | 人工查游戏内『公园/休闲/旅游』/City Statistics 面板；记录容量/访客/日期与 revision；缺失标 `UNOBSERVABLE_MANUAL_CHECK`。 |
| 使用率代理 | 有数据时：`visitors/capacity > 90%` 记 `LEISURE_OVERCROWDED`（medium）；`< 10%` 记 `LEISURE_UNDERUSED`（low）。[工具:T4 audit_city_systems.py] | 仅 **T4 代理**，不是 LB/T 034 国标值；无数据不得伪造；这两个值用于项目初筛，游戏自己的拥挤通知另行记录。 | >90% 分流/增容/增接驳；<10% 先查可达性/季节/票价/吸引力，不盲目新建同质景点。 |
| `hotel/Lodging` | 住宿企业属于商业；建筑 `prefab` 只能定位可识别的特定酒店资产，普通商业建筑的实际租户另核。 | 需要客房和入住信息时先查当前版本 Tourism/城市统计面板。价格、营收、完整酒店名录无已核 MCP 快照字段；面板也无对应项时保留盲区。 | 商业需求 `Tourists` 表示游客对需求的影响，不能当作酒店入住率；按同季节比较商业占用和游戏面板统计。 |
| 商业需求 | `demand.commercial.factors.Tourists`（游客因子）；`demand.commercial.companyDemand`（可超 255）与 `buildingDemand`（内部 0–255 标尺，勿混尺度）。[工具: source_contract.py; 机制: v1.7] | source_direct 因子；仅表示需求方向/强弱，不等于游客数或酒店入住率。 | 吸引力/游客起势时看 Tourists 因子是否转正并带动商业需求；无商业需求时先补吸引力/可达性，勿硬塞酒店。 |
| `zoning` | `zoning.scope/zonableCells/zonedCells/byZone{<zone>:{cells,occupied,empty}}`；`zone_types` 目录。[工具: cs2_zoning] | source_direct 格数统计；无地块多边形（blind）；支持 Commercial Low/High 等实际 zone key。 | 查商业区占用/空置、居住与商业配比；商业空地多先查需求/吸引力/道路，不缺酒店就先不扩商业。 |
| `land value` | `gridmaps.landValue` 为 source_direct 栅格：`layer/textureSize/worldMin/worldMax/cellSize/unit/values[]`；`gridmaps_summary.landValue` 给 max/mean/peak_xz/cells；`demand.residential.factors.lowDensity.LandValue` 为住宅低密需求因子。[工具: source_contract.py] | 原始地价栅格不是 0–100 指数；无逐地块实体归属；`land_value_index` 为时序/工具指标（默认预警 >150），仅在时序提供该 metric 时由 `forecast_trends.py` 判读。[工具:T4] | 同一片区比较同口径地价栅格和住宅需求因子；联 05 核分区供给，联 06 核分类税率及财政。 |
| `rent/可负担` | `forecast_trends.py` 默认阈值 `high_rent_pct > 35`、`land_value_index > 150`、`cash < 0`；`labor.homelessCitizens/homelessnessRate`、`city_overview.averageHappiness/averageHealth` 为 source_direct。[工具:T4] | `company_rent_profit_complaints`（企业租金/利润/投诉）与 `building_occupancy_households` 为 **blind**；`city_growth_check` 的 `micro.rent_burden_pct/high_rent_complaints` 属手动/诊断输入，不属 source_contract 直读指标，不得冒充 source_direct 绿灯。 | 旅游升温后持续看地价/租金/无家可归/幸福度；企业租金负担 ≥40% 或利润率 ≤0 同片区 ≥3 家触发 `HIGH_RENT_LOW_PROFIT_CLUSTER`；micro 口径 rent_burden ≥35% 或投诉 ≥5 为高租金风险（须人工面板核验）。 |
| `traffic` | `traffic.cityTrafficFlowPercent/cityTrafficVolume/cityRoadsAveraged/congestedRoads/bottlenecks{count,lanes,items}/worstRoads`；`transit_stops`（type/passenger/outsideConnection/position/lines 等）；`transit_lines`（线路/站点/车辆）。[工具: source_contract.py] | source_direct/derived；**无法从快照分离游客车流/公交流量**；`transit_daily_riders_capacity` 为 blind（无逐线日客流/日运力）；`v_c/排队米数` blind → 人工看道路面板。 | 用 flowPercent/bottlenecks/worstRoads 与公交线路利用率 >90%/<30%（`audit_multimodal_transit.py` 显式输入）监测旅游交通；无游客专属流量时人工观察+对比节假日/季节时序。 |
| `budget` | `budget.totalIncome/totalExpenses/totalTaxIncome/balance/moneyDelta/income{...}/expenses{...}`；`cs2_get_taxes`（allowedRange/stalenessWarning）；`service_budgets.services[]`（name/budgetPercent/efficiencyPercent/estimatedUpkeep/buildings）。[工具: source_contract.py] | source_direct；预算**无单列“旅游收入/景点维护”科目**，公园/地标维护费细分需人工看服务预算；启用 DLC 时另查园区 `Park Fees` 与 `Park District Upkeep`（主维护费 exact 为 blind）。 | 看商业税/费用/公交票款与 ServiceUpkeep/OPEX：>70% 观察、>85% 停新增高维护费、>100% 冻结扩张；`cash<0` 先停非必要 CAPEX；冷却期内只看不动。 |
| 季节/天气/风向 | `/state`、`city_overview` 只给 `gameYear/gameDateTime`；无温度/季节/风向字段（`downwind_weather_temperature` blind）。[工具: source_contract.py] | 不可直读；不能按 0 当“无影响”。 | 记录游戏日期；人工看天气/旅游面板并做同季节跨年对比；提案卡注明季节不确定性与室内/户外备份。 |

> 说明：`buildings` 仅给 entity/prefab/isSubBuilding/position，无入住率/酒店客房数/景点容量；`transit_lines` 不含日客流；`services` 不含旅游；`leisure` 为盲区代理——以上均按 `source_contract.py` / `docs/capability-truth-matrix.md` 口径，不得用估算值冒充 schema 直读。

### 1.3 快照采集与人工核验清单

- **必采 source_direct/derived**：`city_overview`（population/gameYear/gameDateTime/averageHappiness/averageHealth/money）、`demand`（commercial factors.Tourists；residential factors.lowDensity.LandValue；buildingDemand/companyDemand 分列）、`zoning.byZone` 商业 Low/High 占用与空置、`gridmaps.landValue` 与 `gridmaps_summary.landValue`、`budget`/`service_budgets`、`services` 水电污水垃圾、`traffic`（flowPercent/bottlenecks/worstRoads）、`transit_stops`/`transit_lines`、`buildings` prefab/position、`labor`（unemployed/homeless/jobs/ageStructure）、`statistics`（已有类型）。
- **必查人工面板（快照无直读字段）**：游戏内『旅游』面板/城市统计的酒店客房已用/可用与入住情况；『公园/休闲/旅游』面板的场馆容量、访客/使用率与拥挤；地价/地租图层与地块提示；季节/天气与游戏日期；企业租金负担/利润率/投诉；景点/酒店周边道路拥堵、噪声/污染视图；Park Adventures 公园盈亏/票价/员工/维护/评分（仅如拥有且实测）。
- **身份绑定**：人工面板数值须记录 `save_id`/`run_id`/`synthetic`/`revision`/游戏日期与核验人，来源标 `manual_game_panel`，不得写进 `raw_*.json` 冒充 `source_direct`，不得进入 `source_aligned` 正式绿灯证据链。
- **缺失处理**：任何关键字段缺失（酒店客房、休闲容量/访客、季节天气、企业租金利润等）在该项输出 `UNOBSERVABLE_MANUAL_CHECK` + `manual_check_hint`；禁止填 0、禁止以“未报问题”当作正常。
- **revision 纪律**：人工改造/施工/拆改或换存档后递增 `revision`，旧 revision 的地价/旅游/交通产物失效，须全量重扫并按新 revision 重跑审计；不得用旧地价或旧游客面板给新方案背书。
- **逐线公交数据**：`transit_lines.usage` 能驱动 >90%/<30% 的瞬时载荷提示。判断持续拥挤、低效与调整班次前须复核时段和候车；逐线日客流与日运力要另有同周期记录，证据不足时保持盲区。
- **`leisure` 数据来源**：仅当诊断输入显式提供 `venues/attractions/parks` 含 capacity 与 visitors 时才计算 T4 代理；正式 source-aligned 契约不含该块，`leisure_status=UNOBSERVABLE` 时计数 null 属预期，不是“0 个拥挤场所”，也不得把补录包装成 `source_direct` 绿灯。
- **酒店识别边界**：`buildings` 的 prefab 关键词只作间接线索，不等于官方酒店统计；酒店是否在商业区生成、是否提供 Lodging 住宿以及客房占用，须人工看旅游/商业面板与建筑信息确认，禁止用 prefab 计数冒充酒店客房数。
- **地价/租金指标**：`land_value_index` 与 `high_rent_pct` 是时序/预测阈值指标（默认 >150/>35），不是 `gridmaps.landValue` 原值或本地地价等级；缺少时序 metric 时不得声称阈值已过/未过，改人工记录并注明数据缺口。
- **季节/天气**：`/state` 无季节/温度/风向字段；只能以 `gameYear/gameDateTime` 记录日期、人工观察天气与旅游面板并做同季节对照，禁止自造季节系数或“冬季必然 -X%”结论。

## 2. 标准/论文转换表

| 来源（已归档/提取） | 核心思想/原文概念 | 转换到 CS2 规则/动作 | 定性 |
|---|---|---|---|
| GB/T 18971-2025《旅游规划通则》 | 总体原则：以人民为中心、保护第一、文旅融合、区域协同；旅游区总规/详规按最大承载量约束用地、道路、设施与建设规模；交通体系与游览线路、资源保护、分期投资；工业旅游专题。[国标: GB/T 18971-2025] | 提案卡按“定位目标—吸引物/资源—酒店/休闲—公交/慢行/停车—容量与分流—生态/居民/地价—分期预算”逐项核；大型景点/酒店群走 TIA/T0；工业旅游仅叠加在 11 既有产业外缘（避开污染/噪声缓冲与货运走廊），不替代主导产业。 | 概念参考（规划程序/图件/评审比例 excluded_non_cs2） |
| LB/T 034-2014《景区最大承载量核定工作导则》 | 最大承载量含空间/设施/生态/心理/社会五类，先算空间/设施基本值再用生态/心理/社会校核；瞬时与日承载；短板约束+多维校核；附录 B 的早干预建议只作定性参考（具体数值未经视觉复核，不在正文引用）。[国标: LB/T 034-2014] | 不移植公式/α 系数/附录 A 人均面积值；运行体检用 `LEISURE_OVERCROWDED`(>90%)/`LEISURE_UNDERUSED`(<10%) 仅作 T4 代理（有数据时）；早干预理念不写精确数值；提案卡必列瓶颈：道路/公交/停车/场馆/水电/污水/垃圾/噪声/居民地价住房；容量缺失标 `UNOBSERVABLE_MANUAL_CHECK` 人工看公园/休闲/旅游面板。 | 概念参考 + 工具 T4 代理（公式/票务/调查 excluded_non_cs2） |
| CJJ/T 85-2017《城市绿地分类标准》 | 按主导功能分级分类：综合/社区/专类/游园公园体系；防护绿地不宜游人进入；附属绿地不重复计；广场不等同公园；区域生态保育绿地通常不宜游憩；绿地是城乡统筹系统。[国标: CJJ/T 85-2017] | 用“公共公园—社区公园—小游园—专类公园—防护/附属/区域绿地”功能语言布局；防护绿带/工业附属绿地/生态保育区不计入居民日常公园供给，也不做高客流景点；公园景点布在公共服务覆盖圈而非孤立地标；默认按 300 m 做公园几何初筛；选用专项分级时才使用 300/500/1000 m（37.5/62.5/125 格）。 | 概念参考 + 空间换算（分类代码/绿地率/人均指标 excluded_non_cs2） |
| GB 51192-2016《公园设计规范》 | 公园是居民日常游憩福祉设施；游人容量约束设施规模；公园功能分区、慢行连续、安全无障碍、遮阴与生态保护；不应堆商业/住宅/大型娱乐侵占公共空间。[国标: GB 51192-2016] | 先保居民日常公园覆盖与公共性，再谈旅游吸引力；公园内不堆商业/住宅/大型娱乐；景点扩容前检查厕所/座椅/停车/垃圾等瓶颈（仅概念/人工面板）；大型公园/地标走 10 分册 T0 与 03 慢行、08 福祉联动。 | 概念参考（m²/人、设施配比、构造尺寸 excluded_non_cs2） |
| GB 55014-2021《园林绿化工程项目规范》 | 公园体系+绿道/线性绿地串联；服务覆盖均好、优先补盲区；公园公益性、生态与安全底线、防灾避险；避让湿地/水系/行洪通道/污染基址，保护古树名木。[国标: GB 55014-2021] | 用真实公园/绿道资产补服务盲区，不以立体绿化/防护带充数；景点/酒店不占生态保育区、水源、湿地、行洪通道与危险地形；大型公园/广场保留应急避难功能不被旅游商业挤占；绿道串联公园—社区—公交/滨水。 | 概念参考（8 m²/人、80%、65% 等比例/分档 excluded_non_cs2） |
| Crowding Perception Tulum 2022 (Land, DOI:10.3390/land11101651) | 游客可接受拥挤程度随人数上升而下降；不同来源/类型游客的拥挤标准不同（国际游客更严）；拥挤感知可作为容量与游客管理指标。[论文: Crowding Perception Tulum 2022] | 对应热点景点容量监测与分流：先保体验质量与资源保护，再按热点增设公交/分散景点/分时引导；不做游客问卷、心理承载分值或国别差异阈值；容量无字段时人工面板核验。 | 概念参考（问卷/规范量值 excluded_non_cs2） |
| Tourism Activity & Urban Land Housing Market 2024 (Economies, DOI:10.3390/economies12120337) | 旅游片区的住房和用地变化需要一并监测。 | 核场所访客/容量、商业 `Lodging`、住宅/商业分区供给及 `gridmaps.landValue`。有同周期输入时参考 `land_value_index`、`high_rent_pct` 和无家可归变化；由 05 评估分区与供给，由 06 核财政。 | 概念+现有面板/工具代理；产权、租赁管制和论文回归仅见档案 |
| [LVT/ELVT 研究档案（§27）](../papers/reading-notes/06-industry-tourism-economy.md#27-生态影响加权土地价值税elvt下的土地管护与开发行为land-2024) | 现实税制研究 | 游戏内观察 `gridmaps.landValue`、可建区和住宅/商业分区供给，并按 06 核对实际可调的分类税率及财政变化。 | LVT/ELVT 制度、效应及模型留档，`excluded_non_cs2` |

### 2.1 转换定性与跨标准冲突处理

- **公园底盘优先级**：公园/绿地保留公共性、避让敏感区、层级配置以 CJJ/T 85、GB 51192、GB 55014 为概念依据；公园面积/服务半径/覆盖阈值以 08 分册引用的 GB 50180 表 4.0.4/4.0.5 与 `check_service_coverage.py RULES_M` 为准，本册不另立更松或更严数值。[国标: GB 50180-2018; 工具:T4]
- **承载量定性**：LB/T 034 的“五类承载/短板约束/早干预”只吸收概念与规划早干预触发（具体百分比在视觉复核前不引用）；一切公式、人均面积、心理/社会承载量值不转成游戏数值；运行体检 >90%/<10% 只是项目 T4 代理，不能反向冒充 LB/T 034 原值。[国标: LB/T 034-2014; 理念参考; 工具:T4]
- **旅游规划定性**：GB/T 18971 仅提供提案卡成果链检查表与“承载量约束建设规模/交通—设施—保护协同”原则；规划评审、图件比例、投资估算模型不进入游戏流程。[国标: GB/T 18971-2025; 概念参考]
- **论文定性**：三篇论文只提供因果机制/规划原则/监测方向；回归系数、样本统计量、问卷分值、模型参数一律不移植；引用处保留 DOI 与“概念/理念参考”标签。[论文: 三篇 DOI 见 §8]
- **工具/脚本阈值冲突**：当标准参考值、游戏机制与脚本常量不一致时，以当前版本脚本常量为 T4 口径并在提案卡写明；不修改脚本、不把国标数值硬塞进脚本，也不把 T4 阈值写成国标条文。[规则: COLLATION_RULES §7; 工具:T4]
- **OCR 限制**：LB/T 034-2014、CJJ/T 85-2017、GB 55014-2021 为 OCR 提取；任何精确数字/表号在视觉复核前不引用，本册只使用阅读笔记已确认的概念与工具常量。[来源: READING_LEDGER; 概念]
- **与其他分册的边界**：公园/福祉/15 分钟以 08 为主；分区供给、住房和 TIA 以 05 为主；分类税率、预算与冷却以 06 为主；公交/接驳以 02 为主；停车/慢行以 03 为准；大型地标/滨水/视觉与性能以 10 为准；机场/港口/岸线以 14 为准；12 只负责旅游吸引力—酒店—景点—容量/地价外溢的组织与联动，不复制其他册硬阈值。

## 3. 旅游—酒店—景点—公交接驳—容量/地价监测规则

### 3.1 吸引力与公园/休闲底盘

- **三层吸引力体系**：居民日常层（小游园/社区公园/社区休闲）→ 城市休闲层（综合公园、体育场馆、商业/文化休闲）→ 区域磁极层（高吸引力景点、地标、标志性建筑）；先补居民层覆盖盲区，再按财政与交通余量上城市/区域层，不靠单一地标拉动全局。[机制: cities2-kb:Tourism; 国标: GB 55014-2021]
- **公园覆盖**：`check_service_coverage.py` 默认把已识别各级公园按 300 m（37.5 格）做几何初筛，兼容结果键为 `small_park`。分级专项才显式选 `small_park`、`community_park`、`district_park`，分别按 300/500/1000 m（37.5/62.5/125 格）筛查。资产是否可用、容量与拥挤按游戏面板验收。
- **覆盖判读**：单服务几何覆盖率 ≥90% 绿、70%–90% 黄、<70% 红；缺失服务记 `missing_service`；只是几何覆盖，不等于实际容量/拥挤度。[工具: check_service_coverage.py; 人工接管]
- **公园资产边界**：防护绿地、工业/交通附属绿地、广场用地、区域生态保育绿地不计入日常公园供给，也不做高客流景点；广场可作集散/活动场地但不冒充公园。[国标: CJJ/T 85-2017]
- **共享与居民优先**：公园/休闲设施先服务居民；旅游旺季不得挤占居民日常休憩、避难与儿童/老人活动空间；停车场/商业外摆/大型活动临时占用须有恢复与替代方案。[国标: GB 51192-2016; 国标: GB 55014-2021; 概念参考]
- **公园配套**：公园慢行连续、无障碍、遮阴与休息点、儿童/老人靠近服务设施但远离车行；水边/高差留安全缓冲；园路/护栏/树种/设施比例不写工程数值。[国标: GB 51192-2016; 概念参考]

### 3.2 酒店/Lodging 布局与培育

- **生成机制**：商业区可以出现提供 `Lodging` 的企业，特定可放置商业/地标资产也可能供应住宿。无专用酒店分区。按选中建筑的租户/资产、旅游视图和步行可达性核验，不预设每种商业密度或地标都可生成酒店。
- **布局原则**：酒店优先靠近公交/轨道站点、旅游集散节点与景点群，但避开重污染/高噪声工业、港口货运与高速/铁路强噪声带；居住核心区附近不引游客车流穿支路，酒店车行/落客通过次干路/集散点接入。[机制: cities2-kb:Tourism; 工具: 09 分册 NOISE_BUFFER/POLLUTION_BUFFER]
- **商业培育**：用 `zoning` 查 Commercial Low/High 的 occupied/empty；用 `demand.commercial.factors.Tourists` 与 `demand.commercial.buildingDemand` 判需求；吸引力不足先补公园/景点/可达性，商业区空置持续则先查需求/客流/道路，不盲目扩商业。[工具: source_contract.py]
- **地标/Lodging 风险**：部分标志性商业/地标建筑可提供住宿或高吸引力，但建造/维护费高、客流磁极强；须核对是否拥有对应内容包/建筑可用、所在片区交通容量与财政 OPEX，禁止只囤不建或把地标当免费收益。[机制: cities2-kb:Tourism; 工具: budget; 人工接管]
- **住宿供给与居民住房平衡**：旅游升温时，从建筑或租户面板核实 `Lodging` 经营，在同一片区比较商业占用、住房供给与地价栅格变化。用 05 的分区和住房方案、06 的财政复核处理有证据的压力。[本册 §1.2；本手册 05/06]

### 3.3 景点/地标与休闲目的地

- **景点优先获客**：Attractions 吸引力最高，游客倾向选择景点而非更近非景点休闲地；高吸引力景点必须配轨道/公交接驳、停车截流与集散空间，且不把游客车流灌入居住核心。[机制: cities2-kb:Tourism]
- **距离—吸引力权衡**：游客以酒店为锚点按距离与吸引力选休闲目的地；高吸引力可覆盖更远距离，因此景点—酒店—公交站点应成组布局，避免景点孤悬在无公交/无步行连接的远端。[机制: cities2-kb:Tourism]
- **客流磁极分散**：一个超大型地标或单一主题景点易形成拥堵峰值；优先“多景点/多入口/多时段”分散，并给热门景点配室内备份（博物馆/场馆/商业休闲）应对雨天/淡季。[机制: cities2-kb:Tourism; 国标: GB 51192-2016; 概念参考]
- **休闲类型匹配**：商店、公园、体育场馆、地标共同构成休闲供给；居民日常休闲缺失时先补社区/小游园与体育设施，不以游客导向的大型商业娱乐替代公共休闲。[机制: cities2-kb:Tourism; 国标: GB 55014-2021]
- **大型景点/地标审批**：占用滨水/天际线/历史风貌/大型公园/广场或需要拆改建成区、新建片区的新地标/景点/酒店群/旅游枢纽，先出 2 个备选方案并走人类市长 T0 审批、TIA 与 2D 视觉复核；未批不得施工。[人工接管][工具: audit_city_systems.py tia_admission]
- **TIA 施工前硬门禁**：按 `docs/tia-admission.md` 判定高密住宅、地标、枢纽、商业加密是否适用。每个受影响路口需有经人工确认的 v/c 且 ≤0.85，缺证或超限为 `DENY`。只有包含高密住宅的方案才核完整街坊、人口增量与零人口启动值；搬家潮告警独立于准入。

### 3.4 旅游交通接驳规则

- **门户—城市链**：机场、城际客港或火车站接城市公交、轨道与步行。启用 `Bridges & Ports` 时可加城内轮渡。用站点、路线和实走连通核游客能到酒店、景点及接驳节点，优先缩短换乘。[本机 PassengerTransportation；本手册 02/14]
- **公交/轨道接驳**：公交站覆盖 300/500 m（37.5/62.5 格）、地铁站 800 m（100 格）、公交枢纽 1000 m（125 格）。轨道接驳用 02 分册的 150 m 工具初筛，再查步行连通和站点等待。接驳线优先短直、频次以实际运力和候车复测为准；线路 >90%/<30% 审计可提示瞬时高低载，持续性用多时段候车和载荷验证；日利用率须独立提供同周期分子及分母。[工具: check_service_coverage.py / audit_multimodal_transit.py; 02 分册]
- **停车与慢行拦截**：景点/门户设停车与 P+R（03 分册），优先在枢纽/景点外围截流，不把大停车场贴进滨水/公园核心；酒店/景点/公交站之间连续步行与过街，避免游客穿越快速路或主干路。[工具: 03 分册; 概念参考]
- **游客车流治理**：旅游车流与居民/货运共路时，优先把游客导向快速路/主干路—集散点—公交/轨道，禁止旅游大巴穿居住支路；瓶颈路段用 `traffic.bottlenecks/worstRoads/flowPercent` 定位，不凭感觉拓宽。[工具: traffic; 01/15 分册]
- **冷门/空驶接驳**：公交/电车/轮渡单车空跑候选按 `audit_city_systems.py COLD_TRANSIT_SINGLE_VEHICLE_CANDIDATE` 复核，保留基本覆盖后缩编/合并；不得以旅游旺季为由长期保留全场空驶线路。[工具:T4 audit_city_systems.py]
- **门户与岸线约束**：机场/港口/轮渡涉及滨水岸线、航道、防洪、安全与噪声，归 14 与 09/10 T0 审批联动；不在生态保育岸线/水源/湿地布游客码头；不把港口/机场噪声缓冲带开发为高客流景点或酒店。[工具: 09 分册 NOISE_BUFFER; 14 分册]

### 3.5 容量/分流监测与地价/财政联动

- **容量监测口径**：仅当同一轮人工补录景点的显式访客值和正容量都有依据时，才使用 >90% 过载 / <10% 低效代理。脚本会把缺访客数默认成 0，因此缺任一字段时忽略对应使用率，标 `UNOBSERVABLE_MANUAL_CHECK` 并留游戏面板、日期与存档身份。
- **>90% 项目过载提示**：先用当前访客、容量和 `Too crowded` 通知确认持续拥挤，再试分散景点或补公交/轮渡运力；复核供水、垃圾、停车和道路瓶颈后决定扩容。
- **<10% 低效处置**：先查步行/公交可达性（公园项目几何覆盖，分级专项按 §3.1）、吸引力/类型错配、季节/天气（雨天/淡季）、维护/票价/开放状态与相邻污染/噪声；不盲目新建同质公园/景点；空置设施先提升可达性或改用途。[工具:T4 audit_city_systems.py]
- **早干预（项目做法）**：跨时段观察候乘和场馆拥挤，必要时先分散访客目的地和补接驳。LB/T 034 附录 B 的定量值未纳入；启用 Park Adventures 时另按园区面板核票价和开闭成效。
- **季节/天气响应**：户外公园/广场与室内场馆/商业休闲组合；有容量数据时仅用 >90%/<10% T4 代理；无数据时人工核验，不再写旧稿 85%/70% 阈值。天气/季节字段缺失时人工核验并记录同季节对比。[机制: cities2-kb:Tourism; 工具:T4 audit_city_systems.py; 人工接管]
- **瓶颈前置核验**：景点/酒店群/旅游枢纽扩容前逐项核 `services` 水电余量、污水/垃圾、道路与公交余量、停车、噪声/污染缓冲、公园/避难空间、居民住房与地价；任一关键项缺失或为负则暂停/缩小规模并人工核验，不得以“旅游正外部性”强行放行。[工具: services/traffic/budget; 国标: LB/T 034-2014 概念; 人工接管]
- **地价/租金外溢监测**：旅游升温后按同一 revision/run 跟踪 `gridmaps.landValue` max/mean/peak_xz、`demand.residential.factors.lowDensity.LandValue`、`land_value_index`（>150 预警）、`high_rent_pct`（>35 预警）、`labor.homelessCitizens/homelessnessRate`、企业 `HIGH_RENT_LOW_PROFIT_CLUSTER`（租金负担 ≥40% 或利润率 ≤0 同片区 ≥3 家）；`company_rent_profit_complaints` 等盲区人工查经济面板。[工具:T4 forecast_trends.py/audit_city_systems.py; 论文: Tourism Activity & Housing Market 2024 概念]
- **地价与分区复核**：地价变化或告警与同一片区的 `gridmaps.landValue`、可建区、住宅与商业分区占用和实际建成量交叉核验。05 据此评估分期补充住房或商业，06 核拟调的分类税率及全类别财政影响。按新 revision 复测，并遵守冷却期。[本手册 05/06；工具: source_contract.py / forecast_trends.py]
- **财政与冷却纪律**：预算看 `budget` 收支与 `service_budgets` 维护/效率；OPEX 月支出/收入 >70% 观察、>85% 停止新增高维护费设施、>100% 冻结扩张性支出、`cash<0` 先停非必要 CAPEX；调税/票价冷却 2 个月（影响 cash、land_value_index、high_rent_pct），新轨交/立交 3 个月（影响 land_value_index、high_rent_pct），冷却期标 `IN_COOLDOWN` 只观察（T1 存亡红线除外）。[工具:T4 forecast_trends.py/city_growth_check.py; 06 分册]
- **旅游财政复核**：用预算面板查看商业税、票款和维护费，和 06 一起复核分类税率及整体支出。按 05 核实际住房与商业供给，并在两种经济模式保留地价、交通和 OPEX 的项目告警。[本手册 05/06]

### 3.5.1 旅游热度与市民场馆使用的对照诊断

- **先选度量再解释变化**：用城市 `Tourist Appeal`、Tourism 面板及可核的 `TouristCount` 观察旅游侧，用场馆 `Appeal`、`Leisure Appeal` 视图、当前访客/容量、`Commercial Leisure` 与 `No visitors` 等通知观察休闲侧。来源于不同统计域的值分列。同一场馆当前访客可能混有市民与游客，“场馆人数增加”无法单独证明新增游客。[本机 Base Locale: Tourism、Leisure、Appeal；官方 1.7]
- **高吸引、低使用**：若城市旅游指标上升、某场馆访客仍少，检查实际开放与入口、下车后的步行通达、维护/效率、同类供给和季节。与同片区相近场馆的面板和通知对照，运营和接驳未见异常时再评估本地需求。特定酒店复核实际住客与 `Lodging` 经营；`Tourists` 需求因子只反映需求侧。
- **高使用、旅游平稳**：先检查 `Too crowded` 与多时段访客/容量；高值可能由市民本地休闲集中。优先对比沿线其他可达场馆的类型、效率与拥挤，再决定分流、维护或新增容量。公交满载与场馆拥挤同时出现也需查停靠站及排队，避免将全线瞬时载荷直接归因于该景点。
- **Park District 先核权属和面板**：只有实际启用 DLC 并可打开 `Manage Park` 的园区才评估其票价、员工/维护预算和开闭。将 `Rating` 的拥挤或便利性与 `Statistics` 的单设施状态、`Economy` 的到达方式和收支对照。城市公园、动物园和自然保护区若出现环境耐受警告，先看具体建筑提示及噪声、空气、地面污染，再考虑改入口或扩园。无 DLC 时只复核原版场馆与通达。[官方 1.7；本册 §1]
- **按对照验收**：与 02 保持同一班次和采样时段，向 05 提供同片区商业与住房实占变化，向 06 提供实际园区/全城预算范围。记录调整前后相同场馆的访客/容量、拥挤及通知，同时留一个未调整的可比场馆或邻站，避免把节令波动当成方案效果。

### 3.6 分级响应与验收判读

| 触发/状态 | 判读口径 | 处置动作与验收 |
|---|---|---|
| 关键数据缺失 | `UNOBSERVABLE_MANUAL_CHECK`（休闲容量/访客、酒店客房、季节天气、企业租金利润等） | 不得报绿；人工查面板并记录日期与 revision；提案卡列缺口，大型项目暂停放行直至补证。 |
| 休闲使用率 >90% | `LEISURE_OVERCROWDED`（medium，仅 `leisure` 数据存在时 T4 代理） | 先增公交/轮渡/轨道班次与停车截流、分散景点/入口/时段、增加同类休闲容量；同步查水电/垃圾/噪声/道路；新 revision 复测。 |
| 休闲使用率 <10% | `LEISURE_UNDERUSED`（low，仅数据存在时 T4 代理） | 先查公园覆盖（默认 300 m，分级专项按 §3.1）、公交接驳、景点类型错配、季节/雨天、票价/维护/开放状态；不新建同质设施；空置持续评估改用途。 |
| 旧稿户外/室内百分比 | 无脚本/国标依据，已删除 | 仅在有 `leisure` 数据时按 >90%/<10% T4 代理；无数据人工核验。 |
| 地价/租金预警 | `land_value_index >150` 或 `high_rent_pct >35`（`forecast_trends.py` 默认 T4，仅时序有该 metric 时） | 与地价栅格、住宅和商业分区供给交叉核验；拟调税率时由 06 核对应整个税类及财政影响。冷却期内记录 `IN_COOLDOWN`。 |
| 企业高租金/低利润集群 | `HIGH_RENT_LOW_PROFIT_CLUSTER`（租金负担 ≥40% 或利润率 ≤0；同片区 ≥3 家 high，否则 medium） | 先增住房/商业用地供给与可达性，对本地供应链精准减税/补贴；`company_rent_profit_complaints` 缺失时人工查经济面板后复核。 |
| 财政/预算告警 | OPEX 月支出/收入 >70%（观察）、>85%（停新增高维护费）、>100%（冻结扩张）；`cash<0` 为 T1 红线（`forecast_trends.py`） | 暂停新增地标/景点/酒店群等扩张性支出，优先保生命线/既有服务；T1 现金红线立即处置并回报；恢复后再按新 revision 复评。 |
| 季节/天气异常 | 无温度/季节字段，人工面板+同季节对照 | 记录日期与观察；比较同季节/恢复常态后的使用率与流量；不得据单月阴雨/酷热直接永久拆改或扩建。 |

### 3.7 实施与验收顺序（跨局）

- **前置**：锁定 `finite`/`unlimited` 模式画像；确认 `save_id`/`run_id`/`synthetic`/`revision`；full 快照 + schema 校验通过；`logs/lessons-learned.md` 已读；大型项目先跑 TIA 并通过人类市长 T0 审批与 2 个备选方案。[规则: AGENTS §2/§5; 工具: TIA]
- **基准与试点**：先存基准槽（重大改线/税制切换前必存）或记录基准快照指标；一次只试点小批次（新建/调整景点、酒店商业或接驳线），保留 `logs/city-log.md` 与空间注册表坐标/z_layer（不占 `reserved_corridors`）。
- **施工纪律**：仅 `builder-ops` 持 `logs/work-order.lock` 原子施工，暂停模拟、对支持的步骤预演、先路后楼；12 局只出提案与验收标准，不写游戏、不改脚本/预算。[规则: AGENTS §0/§6]
- **验收复测**：新 revision 重扫后复测：休闲 >90%/<10%（有数据时）/人工面板、`traffic` 流量/瓶颈、`gridmaps.landValue` 摘要、`budget` OPEX、`labor` 无家可归、`city_overview` 幸福度/健康、公园 15 分钟覆盖；恶化且超阈值按基准槽回滚或由主控仲裁。
- **冷却观察**：调税/票价 2 个月、新轨交/立交 3 个月、学校 6 个月；冷却期只观察与记录 `interventions`，除 T1 存亡红线外不得反向微调/误判回滚。[工具:T4 forecast_trends.py]

## 4. 边界、excluded_non_cs2 与不可模拟项

- **明确不写入手册/不设硬阈值（excluded_non_cs2）**：
  - 景区最大承载量公式、周转率取整/系数、设施去重系数、附录 A/B 人均面积数值（m²/人、人/栋等）与作为游戏容量计算；
  - 游客问卷、视觉法调查、心理承载力/社会承载力量表、游客满意度/国别差异分值；
  - 旅游规划立项/招标/评审程序、评审组构成/表决比例、图件比例（1:1000～1:10000 等）、规划文本格式、投资估算/收益测算模型；
  - GB/T 18971 的文旅推广/智慧旅游平台/科技赋能/营销与智慧景区系统；
  - CJJ/T 85、GB 51192、GB 55014 的绿地分类代码（G1/G2/G3/EG 等）、绿地率、人均绿地/公园 m²/人、绿化占地 65%/35%、服务覆盖率 80%、面积分档、园路宽度/护栏/水深/树种/土壤/灌溉/电气/水质/防雷/古树保护尺寸等工程与统计细则；
  - 门票预约/折扣通票/门禁一卡通/实时监控大屏/应急指挥中心/限时逗留/政府联动预案等票务与行政系统；
  - 现实住房产权、买卖及租赁管制，短租挂牌和长租政策，以及论文回归系数与房价降幅，见离线阅读笔记。
  - CS2 无字段的物理量：dB(A) 限值、污染物浓度、温度/季节系数、用水定额、管径/埋深/水压、道路红线/转弯半径/坡度、配筋/压实度等工程细部。
- **场所面板与快照边界**：原版 1.7 的场所面板显示当前访客和容量，含可接待访客的商业休闲场所。`Tourist Appeal` 表示旅游吸引力。锁定 MCP 快照缺少场所当前访客、容量和逐场所历史，也无法从场所访客或道路流量分离游客子群；人工读取同一时点的面板可用于当前容量核验。
- **其他锁定快照盲区**：酒店客房及入住情况、游客 OD、游客专属车流、`high_rent_pct` 原值、企业租金/利润率/投诉、建筑入住及岗位总量、逐线日客流和精确维护费分项。按已提供的游戏面板或其他证据核对，缺证标 `UNOBSERVABLE_MANUAL_CHECK`。
- **Park Adventures 边界（如拥有/未确认）**：基础版 12 分册规则不依赖该扩展包；如拥有且当前版本可用，才按实测记录票价/员工预算/维护/评分/园区盈亏；未拥有或未实测不得引用其建筑、票价、客流或盈亏数字，不得把 DLC 内容写成基础版硬要求。[机制: cities2-kb:Park Adventures; 未确认]
- **数据口径边界**：旧版/legacy 或人工补录 `leisure` 仅作诊断，不得冒充 source-aligned 直读；source-aligned 快照中 `leisure_status=UNOBSERVABLE` 时计数为 null，不是 0%；`gridmaps.landValue` 原值不等于 `land_value_index`；`demand.buildingDemand` 0–255 标尺不得与 `companyDemand` 或百分比混比；`transit_lines` 无日客流，不伪造 `daily_riders`。[工具: source_contract.py]
- **审批边界**：大型景点/地标/酒店群/旅游枢纽、滨水/天际线/历史风貌/大型公园占用、水坝/海岸/地形平整、新建片区总规、拆改建成区均属 T0/重大；不得以“快反射”绕过 TIA、T0 与 2D 视觉复核。

### 4.1 盲区替代测量矩阵（只用可核证据，不造字段）

| 现实指标/问题 | CS2 字段状态 | 可用替代证据 | 禁止做法 |
|---|---|---|---|
| 游客总量、季节波动、过夜天数 | 无直读 | 旅游/城市统计面板人工记录；`demand.commercial.factors.Tourists` 方向；商业占用/税基与 `landValue` 趋势；同季节人工对照 | 用商业需求数值反推游客人数、编造季节系数或过夜天数 |
| 景区/场馆容量、使用率、排队 | `leisure_venue_capacity_visitors` blind | 人工查公园/休闲/旅游面板、场馆实际拥挤与容量；有诊断 `leisure` 输入时 T4 代理 | 用公园面积÷人均指标算容量、把缺失当 0% 使用率 |
| 酒店客房数、入住率、房价、住宿收入 | 无 Schema 直读 | 人工查旅游/城市统计面板；`Tourists` 因子、商业占用/空置、`budget.income` 商业税/费用项（如 `TaxCommercial`/`Fees`，以实际快照键名为准）趋势 | 用 prefab 数量冒充酒店统计、用商业需求当入住率、编造客房/房价 |
| 旅游片区住宿、住房与地价 | 商业 `Lodging`、住宅/商业分区占用、地价栅格 | 联 05/06 查住房供给、租金或地价代理、实际商业租户与财政；产权和租赁政策留存离线档案 | 以酒店数量推定住房租赁结构或地价变化原因 |
| 游客专属车流、游客公交分担 | 无分离字段 | `traffic` 总流量/瓶颈、`transit_stops/lines`；人工看旅游/交通 overlay 与节假日/淡季对比 | 从 `cityTrafficFlowPercent` 编造游客车流或 v/c |
| 租金负担、企业利润、投诉 | `company_rent_profit_complaints` blind；`high_rent_pct` 仅时序输入 | 人工查经济/企业面板；`labor.homelessCitizens/homelessnessRate`、`gridmaps.landValue`、`HIGH_RENT_LOW_PROFIT_CLUSTER`（如有企业数据）；`city_growth_check.micro` 仅手动诊断 | 把手动 micro 输入当 source_direct 绿灯、把 `landValue` 原值当租金百分比 |
| 气温/季节/风向/降水 | `downwind_weather_temperature` blind | `gameYear/gameDateTime` + 人工看天气面板/截图；同季节跨年对照 | 编造温度阈值、季节折减系数或风向角度 |
| Park Adventures 园区客流/门票/员工/盈亏 | 仅如拥有且版本可用的人工面板 | 如拥有：逐园区记录实测票价/预算/维护/评分/盈亏；未拥有：按基础版公园规则 | 未确认拥有/内容就把 DLC 数值当硬规则、编造园区客流与利润 |
| 居民福祉/服务实际容量 | 仅 `averageHappiness/averageHealth` 可用；福祉因子/床位等 blind | 人工查 08 福祉/服务面板、`check_service_coverage.py` 几何覆盖、`labor` 就业/无家可归 | 用游客消费/商业税收替代居民福祉；把几何覆盖当实际接纳能力 |

## 5. 提案卡字段与跨局联动（02/03/05/06/08/10/14）

### 5.1 提案卡必填字段（≤20 行）

- `[依据]` 本册条款 + 快照证据：`demand.commercial.factors.Tourists`、`zoning` 商业占用、`gridmaps.landValue` 摘要、`budget`、`services` 余量、`traffic`/`transit_stops`/`transit_lines`、`labor` 无家可归/就业；或 `cities2-kb` 机制。注明模式（finite/unlimited）与数据缺口 `UNOBSERVABLE_MANUAL_CHECK`。
- `[现状]` save_id/run_id/synthetic/revision + 人口/游戏日期；吸引力设施/酒店/公园/景点坐标与数量；人工面板：酒店客房已用/可用、休闲场馆容量/访客/使用率、公园/旅游面板；`landValue` max/mean/peak_xz、`land_value_index`/`high_rent_pct`（若有）、无家可归/租金压力；`traffic` flowPercent/bottlenecks/worstRoads；`services` 水电/污水/垃圾余量；`budget` 收支与 OPEX 比例。
- `[提案]` 景点/地标/公园/酒店群/绿道坐标与格数（8 m 对齐）、吸引力层级与主客共享安排；公交/轨道/轮渡/接驳线/站点（300/500/800/1000 m→37.5/62.5/100/125 格）、线路走向、班次、换乘与停车/P+R；容量分流（>90% 增供/分流，<10% 先查可达性）、早干预理念（具体数值不引用）、室内/户外季节备份；噪声/污染缓冲与绿化/避难保留（m 与格双注）。
- `[冲突仲裁]` T0 滨水/天际线/历史风貌/生态保育/大型公园/拆改/新片区；T1 污染/噪声/水源/防洪/水电垃圾生命线；T2 转换后的国标强制概念；T3 finite 现金流/OPEX vs unlimited 骨架+微观告警；T4 脚本阈值/工具常量；T5 成本/体验/美观优化。
- `[风险/审批]` 对大型地标、景点、酒店群、旅游枢纽、商业加密、轨交、桥梁或滨水项目，分别核 TIA 适用类型和 T0 审批触发项；附同工单回执、所需备选方案、基准档和视觉复核，列盲区及人工核验项。

### 5.2 跨局联动

| 对象 | 联动内容 |
|---|---|
| 02 轨交公交 | 旅游集散枢纽及公交/轨道/轮渡接驳，核实际步行距离、换乘与班次。在可核的日客流/日运力或利用率数据上应用 02 的 >90%/<30% 诊断。 |
| 03 慢行停车 | 酒店/景点/公交站连续步行与过街、停车截流与 P+R、景区外围停车换乘、避免停车场挤占滨水/公园核心；15 分钟可达性；慢行/过街细则以 03 为准。 |
| 05 用地住房 | 核实际经营 `Lodging` 的商业用地、地价栅格、可建区及住宅/商业分区供给；按方案类型核 TIA。 |
| 06 经济财政 | 商业税基/费用/公交票款、`budget`/`service_budgets` OPEX 监控、游戏内税率、服务费、补贴及贷款、调税/票价与轨交冷却（2/3 月）、`land_value_index`/`high_rent_pct` 时序告警与 T1 红线优先；旅游补贴不得长期补贴空置设施。 |
| 08 社会服务 | 公园层级/服务覆盖/福祉、居民日常休闲优先、15 分钟生活圈、休闲拥挤与福祉/犯罪低福祉链路（旧稿 85%/70% 阈值已删除）、避难/开敞空间共用；公园容量与福祉细则以 08 为准。 |
| 10 设计政策性能 | 大型地标/滨水/天际线/历史风貌/地标形态走 T0 人类审批与 2D 视觉复核；城市设计留白/视线/绿量不能牺牲；大型景区/节庆峰值前评估算力/寻路性能红线（以 10 为准）。 |
| 14 航空水运 | 机场/港口/轮渡码头作为旅游门户：选址避居住/水源/生态敏感岸线、噪声/污染缓冲（工具 NOISE_BUFFER/POLLUTION_BUFFER）、陆侧公交/轨道/停车集散与岸线 T0；不在 12 复制机场/港口工程规则。 |
| 01/04/07/09/11/13 | 01 道路接入/集散；04 货运走廊不穿旅游核心；07 水电/污水/垃圾容量；09 污染/噪声缓冲与蓝绿/季节韧性；11 工业旅游仅外缘叠加；13 大型活动安全/应急通道。 |

### 5.3 方案交付与回滚要求

- 每个旅游方案至少给 **2 个备选方案**（例如“分散小景点+增公交” vs “集中地标+停车截流”），列出各自吸引力/交通/财政/居民影响对比；T0 项未批只做方案与基准测算，不派施工。
- 施工前必须具备：模式画像、完整快照与 schema 校验、TIA 判定结果、预算来源与 OPEX 测算、噪声/污染/住房/地价证据、坐标格数与 z_layer、人工/面板盲区清单。
- 施工前设基准槽并用 `logs/city-log.md` 记录 `residential_added=N`；完工后出 2D 审计图并刷新 `dashboard.html`，对比前后 KPI：休闲过载/闲置、游客/酒店面板人工记录、`traffic` 流量/瓶颈、地价摘要、OPEX/现金、居民福祉/无家可归。
- 恶化时先按冷却与阈值判断是否短期阵痛，再决定回滚/调整；超 2 次失败熔断，禁止继续加码；所有回滚/调整以新 revision 重新全量审计。

## 6. Anti-Patterns

- 只堆地标/景点不配酒店、公交与停车，或把景点孤立在无公交/无慢行连接的远端；高吸引力景点把游客车流灌进居住支路。
- 把“酒店”当独立分区直接画或挤占居住/社区商业；商业需求/吸引力不足时硬扩商业区并抱怨没有酒店；把 `Tourists` 因子或 `buildingDemand` 直接当游客数/酒店入住率。
- 用公园/广场/防护绿带/生态保育区/危险地形/水源/湿地/行洪通道换旅游客流；为游客商业挤压居民日常公园、避难绿地与社区休闲。
- 先定大型景点/地标规模再补承载力；只看空间面积或单一“人数上限”，不看道路/公交/停车/供水供电/垃圾/污水/噪音/住房短板。
- 数据缺失时把 `leisure`、酒店入住、游客量、季节天气按 0 报正常或伪造百分比；把 `leisure` 旧版/手动补录当 source-aligned 绿灯；把 `gridmaps.landValue` 当 0–100 指数或伪造 `land_value_index`。
- 把早干预理念或 >90%/<10% T4 代理写成“国标强制阈值/自动票务闸机”；把承载量公式、m²/人、绿化比例、游客问卷写进游戏硬规则。
- 只看游客或商业收益，漏查地价栅格、实际住宅/商业供给与维护费；用无限金钱掩盖 OPEX 风险。
- 无季节/室内备份，全押户外单一景点；雨天/淡季空置后又继续新建同质公园/景点，不先查可达性/票价/天气。
- 忽略冷却期，因短期波动在 2/3 月内反复调税/票价或拆建；把早干预概念或 `IN_COOLDOWN` 状态当不存在。
- 工业旅游侵入污染/噪声缓冲、货运走廊或替代主导产业；把园区防护绿带/生态保育区当旅游景点。
- 未确认版本/是否拥有 Park Adventures 就套用其园区/票价/员工预算/盈亏，或编造 DLC 客流与收益。
- 未经 TIA/人类市长 T0 就上大型地标/景点/酒店群/旅游枢纽/滨水项目，或只给 1 个方案无备选、无基准档、无视觉复核。
- 把“主客共享”写成“游客优先”：旺季/大型活动挤占居民公园、避难绿地、儿童/老人空间且无恢复与替代安排。
- 把 `city_overview` 幸福度/健康下降仅用“游客多、商业旺”掩盖，不查 08 福祉/服务与 09 污染/噪声根因。
- 用未验证的 `leisure` 补录值/手动 micro 租金值混入 source-aligned 正式审计，或用旧 revision 的游客/地价面板给新方案背书。

## 7. 冷启动（0–5000 人）

- **先居民、后游客**：早期以居民福祉型小游园/社区公园/体育休闲为主（项目默认几何初筛 300 m，分级专项按 §3.1），按 08 分册先补 15 分钟覆盖盲区与儿童/老人友好空间；居民公园同时为未来旅游吸引力打底。[工具: check_service_coverage.py; 国标: GB 55014-2021]
- **早期投资顺序（项目建议）**：优先复用既有道路、铁路与可用客运连接。大型景点、酒店群和空海门户按游戏解锁、实测需求、维护费和审批决定时机。
- **酒店随商业需求出现**：初期只按需求开低密度商业（居民日常商业优先），不预留大片商业地等酒店；当 `demand.commercial.factors.Tourists` 转正、吸引力公园/场馆开始吸引游客、商业占用稳定后再评估酒店/混合商业与公交接驳；不强行建高密商业/独立酒店区。[机制: cities2-kb:Tourism; 工具: demand/zoning]
- **基础生命线与交通先行**：任何景点/酒店/商业扩张前先核 `services` 水电/污水/垃圾余量与公交站/道路连接；小游园与公交站、诊所、小学同片区布置；慢行连通与停车不占公园/滨水核心。[工具: services/check_service_coverage.py; 08 分册]
- **小规模试点与观察**：一次只试点 1 处小型休闲/景点或 1 条接驳线，绑定 save_id/run_id/synthetic/revision 采基线；观察 `traffic`、商业占用、地价 `landValue` 摘要与人工公园/旅游面板；出现 >90% 拥挤先增班次/分流，出现 <10% 低效先查可达性，不追加同质项目。[工具:T4 audit_city_systems.py; 人工接管]
- **盲区与 bootstrap 纪律**：0–5000 人阶段 `leisure`/酒店客房/游客面板仍无快照直读，一律 `UNOBSERVABLE_MANUAL_CHECK`；`check_service_coverage` 无需求点仅人口 0–5000 且确无需求点才 `BOOTSTRAP`（不得当作 100% 覆盖绿灯）；其余缺需求点/人口缺失/超 5000 为 `DATA_MISSING` 并补采后重跑。[工具: check_service_coverage.py/source_contract.py]
- **升级触发**：按游戏里程碑和实际可用资产推进。比较 `Tourist Appeal`、商业需求、当前休闲使用、接驳负载与 OPEX；重大项目按适用 TIA 和 T0 审批，不以人口 5000 当游戏解锁条件。

### 7.1 0–5000 人阶段验收清单

- [ ] 模式画像已锁定，full 快照/schema 校验通过，`residential_added` 台账与 `logs/city-log.md`/空间注册表坐标可追溯。
- [ ] 居民公园/小游园覆盖与 15 分钟服务盲区按 08 分册先补齐；未用防护绿地、附属绿地或生态保育区充数，公园/避难空间未被商业/停车挤占。
- [ ] 未新建大型地标/景点群/酒店群/机场港口；若试点 1 处小型休闲/景点，已记录人工公园/旅游面板容量/访客与游戏日期，且无 >90% 过载/大面积闲置。
- [ ] 商业仅按真实需求与吸引力求开商业区；无酒店时已核实是 `Tourists` 因子/吸引力/可达性不足，而非把“没建酒店建筑”当问题。
- [ ] `services` 水电/垃圾/污水余量与 `budget` OPEX 不超过观察/停止线；`traffic` 无旅游/新增商业导致的新瓶颈；基础公交站/慢行连通已核对。
- [ ] 盲区项全部标 `UNOBSERVABLE_MANUAL_CHECK` 并附人工面板提示，未按 0/绿灯处理；未超 5000 人口误用 BOOTSTRAP 伪称覆盖达标。

## 8. 来源、阅读证据与已知边界

- 资料入口：`docs/standards/sources.json`、`docs/standards/READING_LEDGER.json`、`docs/papers/sources.json`、`docs/papers/INDEX.md`；标准/论文全本阅读笔记：`docs/standards/reading-notes/11-12-14-industry-tourism-transport.md`（本册引用其中 GB/T 18971-2025、LB/T 034-2014、CJJ/T 85-2017、GB 51192-2016、GB 55014-2021 五份）；转换总表：`docs/standards/CS2_CONVERSION_MAP.md` §3.3；整理规则：`docs/standards/COLLATION_RULES.md` §7–§8；索引：`docs/manual/INDEX.md`。
- 旅游研究：`Crowding_Perception_Tulum_Sustainable_Cultural_Tourism_2022_Land.pdf`（DOI:10.3390/land11101651）与 `Tourism_Activity_Urban_Land_Housing_Market_Croatia_2024_Economies.pdf`（DOI:10.3390/economies12120337）。现实税制研究见 §2 档案链接。
- 版本依据：本机 Steam build `26983845` 的 Base `Locale.cok` 已读取 `Leisure`、`Appeal`、`AppealModifiers`、`LeisureVariety` 与 `Tourism`；[官方 1.7.0f1 发布说明](https://store.steampowered.com/news/app/949230/view/704412002724873322)、[官方 Park Adventures 公告](https://www.paradoxinteractive.com/media/press-releases/paradox-interactive/park-adventures-the-new-expansion-for-cities-skylines-ii-is-available-today)。
- 游戏机制与字段证据：`cities2-kb`（`cities2-docs:tourism`、`cities2-docs:landmarks`、`cities2-docs:park-adventures`、`cities2-docs:info-views`、百科 `tourism`/`parksandrecreation`/`passengertransportation`/`commercialzones`、Patch 1.1.10f1 说明）；`docs/capability-truth-matrix.md`；`scripts/source_contract.py`、`validate_snapshot_schema.py`、`audit_city_systems.py`、`check_service_coverage.py`、`audit_multimodal_transit.py`、`audit_road_hierarchy.py`、`forecast_trends.py`、`city_growth_check.py`。
- 与相邻分册口径对齐：08 分册（公园服务及休闲容量代理）、05 分册（地价栅格、可建区、分区供给与 TIA）、06 分册（分类税率、预算/OPEX 与冷却）、02/03 分册（接驳/换乘/P+R）、10 分册（T0/视觉/性能）、14 分册（机场/港口噪声/缓冲/集疏运）。
- 阅读状态：相关标准与三篇论文的全本阅读笔记已登记，`READING_LEDGER.json` 对应条目 `full_read.status=complete`；转换卡已登记于 `CS2_CONVERSION_MAP.md` §3.3/§6，2026-12-20 为历史封板，本轮修订待复审。
- 复核与边界记录：
  - `READING_LEDGER.json` 已登记完整阅读覆盖与论文笔记 `docs/papers/reading-notes/06-industry-tourism-economy.md`；OCR 标准（LB/T 034、CJJ/T 85、GB 55014）仍仅使用概念、不引用未视觉复核的精确数值。
  - 转换卡已追加到 `CS2_CONVERSION_MAP.md` §3.3/§6；已通过独立红队五维复核（P0=0/P1=0）并封板，后续变更须重新审计。
  - 实机核验（按当前存档版本/DLC；盲区/版本敏感项，不阻断离线封板）：酒店在低/高密商业与 Signature 商业建筑中的实际生成/面板客房使用；Park Adventures 是否拥有及实际公园经济/票价/员工/维护/评分机制；`demand.commercial.factors.Tourists`、`gridmaps.landValue` 摘要、`leisure` 审计输入与 `land_value_index`/`high_rent_pct` 的产出链路；季节/天气对游客量与休闲使用的影响；锁定 MCP 将 `TouristCount` 列为 `cs2_statistics` 候选类型，有返回且口径明确再用 `current`/`values` 作为全城游客趋势，无返回保留人工面板；该总数不用于逐线路、逐场馆或酒店验收。
  - 后续变更分册/角色/技能后须重新运行 `python scripts/sync_agents.py`、`python scripts/sync_agents.py --check` 与全量 `unittest`，并由独立只读 `redteam-auditor` 复核后更新审核状态。

- **数据边界补充（`cs2_inspect`）**：逐实体 `cs2_inspect` 可读取部分租户/住户摘要（`renterCount`/`renters[]`/`employees`），但 list/快照仍无完整入住容量、入住率、总户数/总岗位；需同 revision 实体索引与人工核验，不得据此推断全城入住率/就业或报绿灯。
