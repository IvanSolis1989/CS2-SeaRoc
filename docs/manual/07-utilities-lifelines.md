# 07 能源与市政生命线（utilities-grid-agent）

> 审核状态：**CS2 适配版（DRAFT / PENDING_REAUDIT）**。本稿只保留 CS2 原版真正模拟、可落到游戏面板/快照字段/`scripts/` 工具的机制；标准与论文只保留核心思想与经 `docs/standards/CS2_CONVERSION_MAP.md` 登记的概念/空间换算，不冒充游戏阈值。独立 `redteam-auditor` 五维复核 P0 清零前保持 DRAFT；`docs/manual/INDEX.md` 审核状态由主控维护。
> 尺度：**1 格 = 8 m**（m÷8=格；1 格²=64 m²）；最大可生长地块 6×6 格。
> 标签：`[机制]`=游戏真实机制/字段；`[工具:T4]`=本仓脚本常量/阈值；`[标准参考]`=经转换卡登记的概念/空间换算，非游戏硬判据；`[人工接管]`=需人工摆放/截图/面板核验；`UNOBSERVABLE_MANUAL_CHECK`=无快照字段，必须人工看面板/截图/覆盖图层，禁止按 0 或绿灯上报。
> 脚本常量以 `scripts/audit_city_systems.py`、`scripts/city_growth_check.py`、`scripts/forecast_trends.py`、`scripts/source_contract.py` 为准；证据来源与待复核项见 §8。

## 0. 核心思想

- **生命线是城市生存底线（T1）**：电力、给水、污水、垃圾、邮政、电信的覆盖与容量优先于新增高耗能产业/高密分区；40 MW 低压瓶颈、冬季峰值不足、饮用水源污染、垃圾积压二次污染属 T1 红线，不因 `unlimited` 或“快反射”豁免。
- **真冗余=空间与拓扑独立（标准概念）**：N-1 是常态可靠性起点，极端天气可触发 N-k/共因失效；两回线同走廊、同一变电站不同母线段不等于真冗余。重要用户（医院/水厂/消防/轨交/通信）备用电源应来自不同变电站或独立通道（GB/T 50293-2014 6.1.3 条文说明；论文 21/43 参考概念，CS2 不模拟 N-k 级联）。
- **拓扑关键 + 运行关键双视角（参考概念）**：既看割点/割边/环网连通性，也看负载率、40 MW 低压电缆瓶颈、备用余量；只看单一指标会误判（论文 43）。CS2 电力网络无公开图 JSON，拓扑结论须人工面板/截图 + 图论通道审计留证，不伪造图指标。
- **源头隔离与全链条闭环（标准概念）**：给水多水源/环网/调蓄冗余；取水口在城区与污水厂上游、污水厂/排污口在下游；垃圾“分类收集—转运—处理—防二次污染”闭环；CS2 只模拟覆盖、容量、流向（盲区）、污染与缓冲，不模拟管渠水力/水质工艺/焚烧工艺。
- **供需平衡与前馈**：供电/给水/污水/垃圾的容量与负载按 `≥80% 规划、≥85% 预警/施工、≥95% 立即投运或限载` 滚动管理；备用余量以实测为准（`power_reserve_pct`/`water_reserve_pct` 阈值 20% 为工具 T4）。
- **双轨模式与维护费（T3）**：`finite` 先算 CAPEX/OPEX/维护费与服务费，不提前建高维护费冗余；`unlimited` 可骨架先行（预留站址/走廊/双通道），但 T1/T4 红线、实测门槛与盲区纪律不豁免；模式未锁定不得派发建设。
- **CS2 适配底线**：标准/论文只提供概念与空间换算（1 格 = 8 m）；无游戏字段的现实工程参数与工程数值不得写入手册规则，统一列 §4 `excluded_non_cs2`。

## 1. CS2 实际机制与字段

### 1.1 快照字段、预算与盲区契约

| 数据块/字段 | CS2 真实含义与来源分类 | 口径与边界 |
|---|---|---|
| `services.electricity` / `cs2_city_services.electricity` | `production`/`consumption`/`fulfilledConsumption`/`batteryCharge`/`batteryCapacity`/`import`/`export`（source_direct）；归一化 `utilities.electricity{capacity_mw,consumption_mw}`，派生 `power_reserve_ratio` | 只有当前流量与电池/进出口；**无冬季峰值、太阳能占比、变电站列表、高压环网、40 MW 瓶颈字段**（blind `winter_peak_solar_split`、`substation_loads_hv_ring_40mw`） |
| `services.water` / `cs2_city_services.water` | `freshCapacity`/`freshConsumption`/`freshImport`/`freshExport`/`sewageCapacity`/`sewageConsumption`/`sewageExport`（source_direct）；归一化 `utilities.water/sewage`，派生水/污水负载率 | 覆盖与容量/流向进出口可算；**无取水口/排污口实体与管网流向字段**（blind `water_intake_sewage_flow`） |
| `services.garbage` | 仅 `accumulationRate`（source_direct） | **无处理能力/积压量/溢流字段**（blind `garbage_processing_backlog`）；`utilities.garbage` 故意不生成，禁止按 0 容量误报红/绿 |
| `gridmaps` / `terrain` | `gridmaps` 含地面/空气/水/噪声/地下水污染栅格；`terrain` 含 `waterDepths` 与高程；`waterDepths>0.05` 派生水域掩膜 | 污染源实体清单、风向/温度/季节无直读（blind `pollution_source_inventory`、`downwind_weather_temperature`）；栅格只作空间核验，不替代实体距离审计 |
| `budget` / `service_budgets` / `loan` / `fees` | `budget`：`totalIncome`/`totalExpenses`/`balance`/`income{}`/`expenses{}`；`service_budgets`：`services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`；贷款/费率可读 | 维护费无单列精确口径（blind `maintenance_cost_exact`，需人工看预算/服务预算面板）；服务费可调（见 §3.5） |
| 通用盲区 | `service_actual_coverage_capacity`（无实际服务覆盖/接纳能力字段）、`infrastructure_skeleton_flags`（无高压环网/变电站数量等骨架布尔）；`v/c`、排队米数、风速风向、温度等亦为 blind | 无字段一律输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/覆盖图层/截图；补录实测后按同一 revision 重跑；不得按 0 或空白放行 |

- **身份与重扫纪律**：快照/审计/地图/决策/时序统一绑定 `save_id`/`run_id`/`synthetic`/`revision`；人工改动道路、管线、变电站、地形或政策后必须递增 `revision` 全量重扫，旧 revision 的 audit、地图与 `spatial-registry` 空间项全部作废。[工具: run_audit.py / source_contract.py]
- **道路几何**：曲线道路仅有端点时 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，不得用弦线替代曲线做管线/噪声/缓冲结论，须 `carto-visual-inspector` 人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`。

### 1.2 电力（electricity / power / roads / budget）

- **电源与电网资产**：水电、风电、光伏、地热、火电、核电等电厂资产与升压/输电线、变电站、外部连接进出口。风电出力取决于选址与天气且不产生污染；光伏出力取决于日照/天气，阴天折减 −25%（v1.7 机制/脚本口径）；部分电源资产带电池储能（`batteryCharge`/`batteryCapacity`、出口/进口通道）。电厂容量/成本随资产与版本变化，不把资产表数值写成硬阈值。[机制: cities2-kb service-buildings / electricity]
- **道路自带电力（硬机制）**：普通道路（非高速、非桥）自带 **水管 + 污水管 + 40 MW 低压电缆**；高速不带 utility；桥只带低压电缆、不带水/污水管；独立 bus lane 需加照明升级（lighting）才输电（1.2.5）。[机制: cities2-kb roads / patch-1-2-x；机制研究 §10.6] → 先路后楼、随路预埋是本册与 01/15 联动的硬机制依据。
- **告警语义**：[机制] `Not enough electricity`（供电不足）、`Transformer overload`（变压器过载）、`Out of fuel`（电厂缺燃料）、`Electric Cable/Power Line not connected`（电缆/高压线未接）、`powerline disconnected low/high voltage`；断电/缺电以面板与 `electricity` 流量为准，不能只看已建电厂数量。
- **冬季峰值/季节门槛**：源对齐快照无实测 `winter_peak_demand_mw` 时，实测字段 `winter_peak_demand_mw`/`winter_reserve_pct`/`generation_reserve_pct` 必须为 `null` 且 `winter_peak_status=UNOBSERVABLE`（`ELECTRICITY_WINTER_PEAK_UNOBSERVABLE` advisory）；`estimated_winter_peak_demand_mw`（当前峰值 ×1.25）与 `estimated_winter_reserve_pct`/`estimated_generation_reserve_pct` 仅作诊断，不得据估算 <20% 或 <0 判红、也不得据估算 ≥20% 报绿；仅 legacy 旧夹具保留 `ESTIMATED` 旧行为且不得用于真机放行。[工具: audit_city_systems.py]
- **季节提示**：温度 ≤0 °C 或 ≥32 °C，或 `season=winter/summer/冬/夏` 时输出 `SEASONAL_PEAK_ALERT`（advisory），提示每周期复查电力负载；不替代实测冬季峰值判定；温度/季节字段本身是盲区，须人工查面板。[工具: audit_city_systems.py]
- **光伏阴天**：净装机 = 非光装机 + 光伏×0.75（`solar_capacity_mw` 有值或 `cloudy/weather=cloudy` 时计算 `solar_cloudy_effective_mw`）；有实测冬季峰值才判 `SOLAR_CLOUDY_WINTER_SHORTFALL`（净装机 < 冬季峰值 critical；否则备用 <20% high）；无实测仅出 `SOLAR_CLOUDY_WINTER_ESTIMATE_SHORTFALL` advisory。太阳能铭牌不等于可靠容量。[工具: audit_city_systems.py][机制: cities2-kb v1.7]
- **季节/峰值边界**：`winter_reserve <0` 或 `generation_reserve_pct <0` → `ELECTRICITY_WINTER_SHORTAGE` critical；实测 `winter_reserve <20%` → `ELECTRICITY_RESERVE_LOW`（<10% high、10%–20% medium）；`winter_peak_status=MEASURED` 仅当 `winter_peak_demand_mw` 为正数值。[工具: audit_city_systems.py]

### 1.3 给水与污水（water / sewage / gridmaps）

- **供水来源与设施**：地表水抽水站（从湖/河取水，取水水质受水体污染影响，可升级额外水泵）、高级抽水站（大功率地表水）、地下水抽水站（抽取地下含水层，可升级额外水泵/高级过滤降低进水中污染物）；水塔/小型水塔/多层高架水塔用于储水与配水（水塔维护费相对出力偏高但可任意放置）；`Water Pipe disconnected`/`No groundwater`/`Groundwater level too low`/`Surface water level low`/`Contaminated water pumped` 为游戏告警。[机制: cities2-kb service-buildings / notifications]
- **地下水与地表水污染**：地面污染接触地下水会迅速污染整个含水层；污染地下水被抽入城市管网会扩散；地表水取水口受水体污染（尤其污水排放口/污水厂附近）影响；地面污染靠近水体导致水污染。抽水站/水厂须远离工业、垃圾填埋/焚烧、污水设施与污染羽流，不得在污染羽流下游抽地下水。[机制: cities2-kb pollution / services]
- **污水处理与回用**：污水排放口（Sewage Outlet）把污水排入环境，可升级附加沉淀池/化学净化降低排出污染物；污水处理厂（Water Treatment Plant）处理并净化污水，**处理后的水回补到水网，去除的污染物变成垃圾需被收集**（联动 §3.3 垃圾链）；污水厂/排放口附近会产生地面/空气污染（水污染尤其明显）；`Sewage Pipe not connected`/`Backed up sewer`（污水倒灌）/`sewage overflow` 为告警。[机制: cities2-kb service-buildings / pollution / notifications]
- **容量与负载口径**：供水 `freshCapacity`/`freshConsumption`（含 `freshImport`/`freshExport`）；污水 `sewageCapacity`/`sewageConsumption`（含 `sewageExport`）；负载 ≥80% 规划、≥85% 高警、≥95% 立即扩容/限载，容量 ≤0 且有用量直接 critical（`UTILITY_WATER/SEWAGE_CRITICAL`）；`forecast_trends.py` 水备用阈值 `water_reserve_pct <20%`。[工具: city_growth_check.py / forecast_trends.py / source_contract.py]
- **电力依赖**：抽水站、水处理、污水厂/排放口必须同时有电力覆盖并留供电冗余（多电源/多线路、避免电力孤岛）；`power_reserve_pct <20%` 前先补电，不建在电力孤岛。[工具: audit_city_systems.py][标准: GB 55026-2022 概念]

### 1.4 垃圾与二次污染（garbage / services / pollution）

- **产生与收运**：每栋建筑都会随居住/工作/消费累积垃圾，受建筑/区划类型、建筑等级/规模、市民教育水平影响（高等级建筑与高教育市民产生更少）；垃圾由垃圾车从建筑收集并运回处理设施，垃圾车受道路拥堵影响。[机制: cities2-kb services / service-buildings]
- **处理设施差异**：[机制] `Landfill` 填埋场：垃圾车收运+缓慢处理，产生地面/空气污染，可升级垃圾车车库/危险废物收集点/废物回收单元（回收单元降低地面/空气污染）；`Incineration Plant` 焚烧厂：焚烧垃圾发电，减少垃圾积压但产生空气污染与地面污染（可升级垃圾车车库/额外焚烧炉/储存扩建）；`Recycling Center` 回收中心：收集分拣可回收物出售获利；`Industrial Waste Processing Site` 工业废物处理场：专门处理工业危险废物，降低全城工业地面污染。[机制: cities2-kb service-buildings]
- **积压与二次污染**：未清运垃圾长期堆积会使非污染建筑也产生地面/空气污染；垃圾面板显示总处理状态与填埋可用量，覆盖图层按绿-红显示垃圾设施/车辆/覆盖，建筑显示垃圾累积绿-红。脚本侧：`garbage.accumulationRate` source_direct；处理能力/积压/溢流 blind；若提供 `garbage_backlog.overflow=true`、`uncollected_tons > safe_storage_tons`、`garbage_secondary_pollution=true` 或垃圾 `consumption>capacity` → `GARBAGE_OVERFLOW_SECONDARY_POLLUTION`（显式 overflow critical，其余 high）。[机制: cities2-kb info-views / pollution][工具: audit_city_systems.py]
- **T1 前馈**：`forecast_trends.py` 将 `garbage_load_pct`/`garbage_overflow_pct` 列入 `T1_REDLINE_METRICS`（`garbage_load_pct >95%` 红线，冷却期也可 `T1_REDLINE_OVERRIDE` 立即处置）；`utilities.garbage` 有容量数据时按 80%/85%/95% 分级（无容量则保持盲区，不得虚构容量算红绿）。[工具: forecast_trends.py / city_growth_check.py / audit_city_systems.py]
- **政策耦合**：`高级工业污染治理` 政策减少工业空气/地面污染但**增加垃圾**；垃圾积压/溢流未解除前禁止启用，先扩容垃圾处理与清运、留余量，再由 09/10 评估政策。[机制: cities2-kb Policies/Zoning；11 分册]

### 1.5 邮政（post / services）

- **三级网络**：[机制] `Mailbox`（信箱，市民投递/邮车收取）→ `Post Office`（处理本地进出邮件，邮车从周边信箱收取，市民也可直接投递；可升级车库/仓储）→ `Post Sorting Facility`（处理并储存本地与城际邮件，城际邮件经外部连接货运；可升级自动分拣以减少卡车、仓储扩建、额外装卸坡道）。[机制: cities2-kb post / service-buildings]
- **影响链**：邮政服务不足使福祉/幸福度 `Mail` 因子为负（邮件累积在信息视图按绿-红显示、邮政设施/车辆/信箱有覆盖图层）；低福祉叠加高犯罪率会触发 `LOW_WELLBEING_CRIME_LINK`，先补邮政而非只靠警察局。[机制: cities2-kb post / info-views][工具: audit_city_systems.py]
- **布局与盲区**：每个建成片区应有邮局 + 足够信箱覆盖，分拣中心靠近高速/货运通道与就业可达处；派件能力/分拣能力/信箱覆盖率无快照字段（`service_actual_coverage_capacity` blind），必须用游戏邮政面板/覆盖图层/截图人工核验并标 `UNOBSERVABLE_MANUAL_CHECK`，不得写“已绿色”。[工具: source_contract.py]

### 1.6 电信、卫星上行站与数据中心（telecom / service-buildings）

- **网络机制**：电信为居民/企业/学生提供高速互联网；每位居民/员工/学生占用少量带宽（cities2-kb 记为 1 Gbit/s，细节以游戏面板/说明为准），每座电信建筑有带宽容量与服务半径；信号强度在源头附近最强并随距离衰减；良好覆盖通过休闲需求提升福祉，并提升商业销售；`info-views` 电信图层按绿-红显示建筑网络质量、地面按绿-白显示覆盖。[机制: cities2-kb services / service-buildings / info-views]
- **资产能力（cities2-kb v1.6 建筑表，数值随版本/平衡可能变，仅作选型线索）**：[机制] `Radio Mast` 半径约 1 km、3000 Gbit/s，可升级无线网络天线（+250 m 覆盖）与带宽（+1500 Gbit/s）；`Telecom Tower` 半径约 5 km、20000 Gbit/s；`Server Farm` 半径约 2 km、30000 Gbit/s（可穿地形），可升级光纤（+500 m）与服务器（+10000 Gbit/s）；`Satellite Uplink` 本体 0 m/0 Gbit/s 但**全城级**加成：`+50 Leisure Entertainment`、`+20% Telecom Network Capacity`、`+10% Tourism Attractiveness`（可穿地形）。[机制: cities2-kb service-buildings]
- **卫星上行站/数据中心规则**：上行站放在高教/办公/旅游片区，电力须先有高压环网 + 变电站/双回路冗余，并远离噪声/污染缓冲；旅游/娱乐加成让位于电力冗余。数据中心/服务器农场属高耗电高带宽资产，必须靠近高压环网与变电站、不得接入 40 MW 低压瓶颈区、接入前核对变电站负载 <85%。[工具: audit_city_systems.py][机制: cities2-kb]
- **盲区**：电信覆盖质量、带宽饱和度与服务器农场实际负载无快照直读字段（`service_actual_coverage_capacity` blind），按面板/覆盖图层/截图人工核验并标 `UNOBSERVABLE_MANUAL_CHECK`；旧稿中无脚本依据的覆盖率百分比不作为硬阈值（见 §8）。[工具: source_contract.py]

## 2. 标准/论文转换表（概念层 + 转换层，非游戏硬判据）

| 来源 | 核心概念/原文指标性质 | CS2 机制/字段 | 转换结果（动作/空间换算） | 定性 |
|---|---|---|---|---|
| GB 50282-2016 6.1.6/6.2.2–6.2.4；GB 55026-2022 2.1.1/2.2.2/3.2.3/4.0.3 | 多水源、环状管网、调蓄冗余、单一水源须有可切换备用水源、应急供水保基本生活 | `services.water`、抽水站/水塔/水处理设施、`water_reserve_pct` | 多抽水站/多水塔/环网连通、避免单一取水或单一设施断供；`water_reserve_pct` ≥20% 前馈；应急供水仅作韧性概念，不模拟水量比例 | 概念+机制+工具 T4 |
| GB 50282-2016 5.3/6.2.1/7.0.1；GB 55026-2022 2.2.12–2.2.13/7.1.3 | 水源地卫生防护、设施避低洼/洪水/污染区、不与非饮用水/毒物污染区连通 | `gridmaps` 水/地面污染、`terrain` 水体/坡度、`POLLUTION_BUFFER`/`WATER_RISK_KINDS` | 取水/水设施远离污染源与下游；按工具 T4 缓冲（见 §3.2）；避开低洼/水体边缘/陡坡；污染源不可见时标盲区不得宣称安全 | 概念+空间换算+工具 T4 |
| GB 50318-2017 4.4.2/4.4.4；GB 55027-2022 2.1.2/2.2.5/4.2.6/4.1.4 | 污水厂位于夏季最小频率风向上风侧、卫生防护分档（现实按规模分档）；雨污分流、工业废水单独处理 | `services.water.sewageCapacity/sewageConsumption`、`gridmaps` 水污染、`POLLUTION_BUFFER['sewage']=300 m→37.5 格` | CS2 无处理规模档字段，脚本统一取上限 300 m=37.5 格；污水厂/排污口置城区下游并远离住宅/学校/医院；雨污分流/管渠/工艺不作游戏判据 | 空间换算+工具 T4+概念 |
| GB 50318-2017 3.3–3.4/4.2–4.6；GB 55027-2022 2.1.5–2.1.6/3.2–3.4/4.1–4.4 | 海绵/绿蓝灰/蓄排结合、径流系数/重现期/积水深度/污泥与再生水工艺 | CS2 无管渠水力、内涝淹没、径流系数、污泥/再生水工艺字段；有 `services` 供排水容量与 `gridmaps` 绿地/水域 | 仅保留“关键设施避开低洼下穿、蓝绿开敞空间保留（归 09）”；雨洪/工艺参数全部 `excluded_non_cs2`，遇积水/内涝判断走 `UNOBSERVABLE_MANUAL_CHECK` | 概念/排除 |
| GB/T 50293-2014 5.2.2/6.1.1/6.1.3（条文说明）；论文 21、43 | 分层分区、多电源、双环网/N-1/N-1-1、重要用户备用电源；极端天气 N-k 共因失效；结构性关键 vs 运行性关键 | `services.electricity`、备用率、变电站负载、高压环网（部分 blind 需人工输入/面板核验） | 多电源/多变电站；>40 MW 前建高压环网 + 第 2 座变电站；关键负荷备用来自不同变电站/独立通道；拓扑与运行双视角人工核对；不移植电压等级/容载比/双环网数值 | 概念+工具 T4 |
| GB/T 50293-2014 7.2.4/7.2.6/7.2.7/7.6.3/7.6.7；5.1.5 | 变电站靠近负荷中心并避危险源/污染区；电源/风电布局；预留高压走廊 | `POLLUTION_BUFFER`/`NOISE_BUFFER`、`gridmaps` 污染、`spatial_registry.json` `reserved_corridors` | 电厂 800 m=100 格、变电站 100 m=12.5 格、风电 300 m=37.5 格（污染+噪声双口径）；走廊预留开敞、不密植高大乔木（论文 21 概念）；工程宽度/用地面积/选型全部排除 | 空间换算+工具 T4 |
| GB/T 50337-2018 1.0.3/2.0.2–2.0.5；GB 55012-2021 1.0.1/2.1.1–2.1.4/2.2.2；GB 55013-2021 2.0.1–2.0.6 | 环卫分类收集—转运—处理闭环、区域共享/集中集约、处理能力留余量、防二次污染、设施改造先建后补 | 垃圾服务链、`garbage_load_pct`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`gridmaps` 污染 | 处理能力匹配产生量并留余量、道路可达、监控积压与二次污染；负荷 >95% 前馈；缓冲按工具 T4（焚烧/填埋 1000 m=125 格、回收 300 m=37.5 格）；产量公式/t/d/用地/公厕/收集点/转运站工艺全部排除 | 概念+机制+工具 T4 |
| GB/T 50337-2018 6.2.1/6.3.1–6.3.2；GB 55012-2021 2.1.3 | 焚烧/填埋卫生防护与避让建成区/水源保护区/洪泛区/地质敏感区（国标距离为现实参考） | `POLLUTION_BUFFER`、`AIR_KINDS`/`WATER_RISK_KINDS`、`SENSITIVE_TYPES` | 脚本 T4 取更严：焚烧/填埋 1000 m=125 格、回收/污水 300 m=37.5 格、电厂/重工业 800 m=100 格；缓冲内禁住宅/学校/医院，只放绿地/道路/市政/停车；设施优先下风向/建成区外/避水源上游 | 空间换算+工具 T4 |
| GB 51080-2015；GB 50157-2013 | 消防/地铁专项给排水与供电工程条款（响应时间、辖区、专项给水构造等） | CS2 不模拟这些专项工程参数 | 不在本册落地；消防覆盖归 13，地铁归 02/13；本册仅保留“医院/水厂/消防/轨交/通信为重要用户，电力冗余与独立通道”概念；工程数值全部 `excluded_non_cs2` | 参考概念/排除 |
| 论文 21（2015）、43（2018） | 韧性四特征（抵御/资源调度/恢复/学习适应）；N-1→N-k；不确定性下按区间审备用；长期措施（储能/分布式/互联/走廊植被管理） | `power_reserve_pct`、`winter_peak_status`、`batteryCharge/Capacity`、`import/export` | 保留 ≥20% 预留并实测复核；负荷增长与参数不精确下保留余量、不得把单一估算当绿灯；储能/跨区互联/需求侧先于新增高耗能分区；EENS/LOLP/fragility/CEI/P-box/潮流/PR_l/天气故障概率全部排除 | 参考概念+工具 T4 |
| 论文 33、58 | 绿地降温依赖土壤水；绿地/蓝绿与排水协同、存在水—能权衡 | `services.water/sewage` 仅容量服务，非雨洪模型；`gridmaps` 绿地/水域 | 仅保留“绿地布局与水源/排水设施协同、旱季养护不挤占居民供水”概念；径流削减率/土壤湿度/温度收益/树冠覆盖率不作 07 硬规则 | 参考概念/排除 |

## 3. 电力/给排水/垃圾/邮政电信规则（含冗余与污染边界）

### 3.1 电力规则

- **40 MW 低压瓶颈（T1/T4）**：[工具:T4] 当总峰值 `peak_demand_mw > 40.0` 且（变电站数量 `<2` 或 `high_voltage_ring=false`）→ `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`（high）：高密度 CBD/工业区必须建高压环网 + 多点变电站分片降压，不能只靠道路内置低压电缆/单座变电站；总峰值不得超过变电站总容量 90%（>90% → `SUBSTATION_CAPACITY_SHORTAGE` critical）。
- **变电站负载（T4）**：逐座按 `load_mw/capacity_mw` 计算；`>85%` 黄灯（`SUBSTATION_PRESSURE` medium）、`>95%` 红灯（critical）；`capacity_mw=0` 而 `load_mw>0` 按 100% 计红灯；变电站应在负荷中心附近并预留扩容站址与高压进线走廊（仅预留空间概念，工程面积/走廊宽度见 §4）。[工具: audit_city_systems.py]
- **备用与冬季峰值（T1/T4）**：实测冬季峰值下，冬季备用/发电裕度 `<0` → critical；备用 `<20%` → medium/high（`<10%` high）；估算值只作 advisory，不得报红/绿；无实测保持 `UNOBSERVABLE_MANUAL_CHECK`，人工查游戏电力/冬季取暖面板并补录实测后复核。[工具: audit_city_systems.py]
- **光伏阴天与储能**：按 `非光装机 + 光伏×0.75` 计净装机；有实测冬季峰值才判 `SOLAR_CLOUDY_WINTER_SHORTFALL`；本地净装机不足时先建非光电源/储能/跨区购电互联，再谈新增高耗能分区；太阳能装机不等于可靠容量。[工具: audit_city_systems.py][机制: cities2-kb]
- **扩容节奏**：负载 ≥80% 启动规划、≥85% 施工、≥95% 立即投运/限载；`power_reserve_pct <20%` 触发前馈（`forecast_trends.py DEFAULT_TH`）。[工具:T4]
- **冗余与拓扑（标准概念 + 人工核验）**：多电源/多变电站/环网；重要用户（医院/水厂/消防/轨交/电信/数据中心）备用应独立（不同变电站或独立通道），避免同走廊双回线共因失效；关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区至少 2 条独立道路通道，先跑 `audit_road_hierarchy.py` 核割边/割点；CS2 电网无公开图 JSON，拓扑结论须人工面板/截图 + 空间锚点登记（`spatial_registry.json` 必须显式传 `--z-layer`，漏传默认 `0m` 无效）。[标准: GB/T 50293-2014 概念][工具: audit_road_hierarchy.py / spatial_registry.py][人工接管]
- **污染/噪声边界（T4）**：电厂 `800 m=100 格`、变电站 `100 m=12.5 格`、风电 `300 m=37.5 格`（同时按 `POLLUTION_BUFFER` 与 `NOISE_BUFFER`）距住宅/学校/医院；缓冲带只允许绿地/道路/市政走廊/停车；重污染电厂/风电优先远离建成区；走廊保持开敞不密植高大乔木（概念）。[工具: audit_city_systems.py]

### 3.2 给水与排水规则

- **容量/负载（T1/T4）**：供水按 `freshCapacity/freshConsumption`（含 `freshImport/freshExport`）、污水按 `sewageCapacity/sewageConsumption`（含 `sewageExport`）计算负载；≥80% 规划、≥85% 高警、≥95% critical，容量 ≤0 且有用量 critical；`water_reserve_pct <20%` 触发前馈。[工具: city_growth_check.py / forecast_trends.py]
- **多水源与设施冗余（T4 规划规则 + 标准概念）**：至少保留 2 处独立取水点或等效外部购水通道（`freshImport`），多抽水站/多水塔/管网成环连通、避免单一取水或单一水设施断供；关键水/污水设施须有电力覆盖与供电冗余（多电源/多线路，不放在电力孤岛）。[标准: GB 50282-2016 6.1.6/6.2.2–6.2.4；GB 55026-2022 概念][工具: source_contract.py]
- **流向与源头隔离（blind + T4 红线）**：取水口布置在城区/污水厂上游，污水厂/排污口布置在城区下游；CS2 无流向/实体字段（blind `water_intake_sewage_flow`），必须人工核对地形/水体流向/面板/截图，禁止仅凭平面距离猜上下游；任一 `WATER_RISK_KINDS`（工业/重工业/填埋/焚烧/污水/电厂）距取水口 `<500 m（62.5 格）` → `WATER_INTAKE_CONTAMINATION_RISK` critical（工具硬红线，优先于其他缓冲判定）。[工具: audit_city_systems.py][人工接管]
- **污染缓冲（T4）**：`POLLUTION_BUFFER`：污水/回收 `300 m=37.5 格`、电厂/重工业 `800 m=100 格`、填埋/焚烧 `1000 m=125 格`、一般工业 `400 m=50 格`、港口/货运 `500 m=62.5 格`、变电站 `100 m=12.5 格`、风电 `300 m=37.5 格`；距敏感受体（住宅/学校/医院）不得越线，缓冲带只放绿地/道路/市政/停车；风向已知时下风向 ±35° 且 `<1.25×基础缓冲` → `DOWNWIND_POLLUTION_RISK`；风向未知时对 `AIR_KINDS` 取 `max(基础缓冲, 1000 m=125 格)` 保守退界；风向与污染源清单为盲区时人工核验并留证。[工具: audit_city_systems.py]
- **给水—污水—垃圾耦合**：污水处理厂把处理后的水回补水网，同时把去除的污染物变成垃圾需垃圾清运覆盖；污水排放口/污水厂附近产生水/地面/空气污染，周边不划住宅/学校/医院；抽水站选址避免受污染地表水与受污染地下水（地面污染接触地下水会污染整个含水层）。[机制: cities2-kb pollution / service-buildings]
- **标准概念边界**：多水源/环网/调蓄冗余/应急备用水源为规划原则；现实用水指标、水质/管网/内涝水力、管道与厂站工程内容及雨污分流工程判据全部列入 §4，不作游戏判据。[标准参考]

### 3.3 垃圾规则

- **闭环链条**：垃圾产生 → 垃圾车收集 → 填埋/焚烧/回收/工业废物处理；焚烧发电但产空气/地面污染；填埋缓慢处理并产地面/空气污染；回收分拣产生可出售材料与收入；工业废物处理场降低全城工业地面污染；污水厂处理残渣进入垃圾链需垃圾清运承接。[机制: cities2-kb service-buildings / services]
- **处理能力与红线（T4）**：仅 `garbage.accumulationRate` 可直读；处理能力/积压/溢流 blind，必须查垃圾面板并标 `UNOBSERVABLE_MANUAL_CHECK`；若快照/工具提供积压或容量数据：`garbage_load_pct >95%` 触发 T1 前馈（`forecast_trends.py` T1_REDLINE_METRICS），80%/85%/95% 分级扩容/限载；`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 必须清零；溢流解除前不启用“高级工业污染治理”政策（该政策增加垃圾）。[工具: forecast_trends.py / audit_city_systems.py][机制: cities2-kb]
- **污染边界与选址（T4）**：回收/污水 `300 m=37.5 格`；焚烧/填埋 `1000 m=125 格`；距住宅/学校/医院不得越线；缓冲带只放绿地/道路/市政/停车；优先布置在建成区外/下风向/避开饮用水水源保护区、洪泛区、低洼与地质敏感区（GB 55012-2021 2.1.3 概念）；风向未知保守退界同 §3.2。[工具: audit_city_systems.py][标准参考]
- **覆盖面与可达性**：服务覆盖表 `garbage` 兜底半径 `1200 m=150 格`（`SCHOOL_RADIUS`，仅覆盖初筛，不是焚烧/填埋设计缓冲）；回收中心/焚烧/填埋实际覆盖以游戏垃圾覆盖图层与面板为准（旧稿 800 m 覆盖数字待复核，不作硬阈值）；清运路线避开拥堵主干路，垃圾车不可达会造成积压与二次污染，联动 15/01 查瓶颈与道路等级。[工具: audit_city_systems.py / check_service_coverage.py][机制: cities2-kb]

### 3.4 邮政/电信/卫星规则

- **邮政三级网络**：信箱 → 邮局 → 分拣中心；每个片区至少 1 处邮局 + 足够信箱（按游戏邮政覆盖图层核验），分拣中心靠近高速/货运站以减少长途邮车并提升覆盖；邮件累积/邮政不足使 `Mail` 因子为负，不得用警察替代；覆盖/分拣能力/信箱覆盖按面板与截图人工核验并标 `UNOBSERVABLE_MANUAL_CHECK`。[机制: cities2-kb post / services][工具: audit_city_systems.py]
- **电信覆盖**：高密度办公/商业区必须核查电信塔/网络覆盖与带宽（覆盖不足限制高密办公/商业与网络收益）；信号随距离衰减，优先在负荷中心布塔/服务器农场并升级带宽；住宅/工业区按需补覆盖；覆盖/带宽饱和度按 `info-views` 电信图层与面板人工核验并标盲区。[机制: cities2-kb service-buildings / services / info-views]
- **卫星上行站**：放在高教/办公/旅游片区以放大 `+50 娱乐/+20% 网络/+10% 旅游吸引力` 全城加成，但必须先满足高压环网/变电站电力冗余、远离噪声/污染缓冲；高建造/维护费须先过 06 财政评估；不能替代本地电信覆盖（本体无地面覆盖半径）。[机制: cities2-kb service-buildings][工具: audit_city_systems.py]
- **数据中心/服务器农场**：高带宽高耗电资产，靠近高压环网与变电站，接入前核对变电站负载 <85% 且不在 40 MW 低压瓶颈区，具备双回路/独立通道冗余；不得先建后补电。[机制: cities2-kb service-buildings][工具: audit_city_systems.py]
- **证据边界**：旧稿“邮局服务半径 ≤1000 m（125 格）、高密区每 2–3 km² 1 处、邮政/分拣能力 80% 提前扩容、高密办公/商业 ≥95%、住宅/工业 ≥85%”等数字无脚本常量/快照字段或现行转换卡 T4 依据，降级为规划参考，待独立复核确认（见 §8）；不得改写成脚本 T4 阈值。

### 3.5 预算、服务费与维护费（OPEX）

- **服务费机制**：电、水/污水、垃圾管理均向市民/企业收费（3 级解锁服务费面板）；cities2-kb 对水/污水费给出的面板口径：较 100% 每降低 1%，消耗 +0.2%、企业效率 +0.2%、市民幸福 +0.05；每提高 1%，消耗 −0.4%、企业效率 −0.4%、市民幸福 −0.1；电/垃圾等具体费率影响以游戏服务费面板为准。[机制: cities2-kb services]
- **预算字段**：`budget` 给月收入/支出/分类；`service_budgets` 给服务 `budgetPercent`/`efficiencyPercent`/`estimatedUpkeep`/`buildings`（source_direct）；单列维护费无精确口径（blind `maintenance_cost_exact`），需看预算/服务预算面板。[机制: cities2-kb][工具: source_contract.py]
- **冗余成本纪律**：`finite` 模式下水电/垃圾/变电站/卫星站等高维护费设施先算 CAPEX/OPEX 与现金流（月支出/收入 >85% 或现金 <0 时不得强上，具体阈值与 06 联动）；`unlimited` 可先留站址/走廊/备用通道，但不得提前空转高维护费资产；跨区购电/储能/互联优先于新增高耗能分区。[工具: audit_city_systems.py / forecast_trends.py][机制: T3 双轨纪律]

## 4. excluded_non_cs2 清单（禁止写入规则/硬阈值）

- **给水工程/指标**：管道埋深/管径/管材/阀门/防冻/综合管廊/水力平差、水压/最小服务水头、水质检验与 GB 5749 指标、消毒/药剂/水厂处理工艺、构筑物 2 系列、水泵扬程/水锤/防淹/备用水泵、漏损率、事故供水量/双管根数/调蓄比例、设计工作年限/抗震设防、供电负荷等级表、水厂/泵站用地与绿化带宽度、自备井/再生水管网、雨污分流管网构造；用水定额 L/(人·d)、供水保证率%、普及率/漏损率/再生水利用率%、应急供水定额、m³/d 规模档。
- **排水/污水工程**：雨污分流/合流制游戏判据、截流倍数、径流系数、暴雨强度/设计重现期、年径流总量控制率、路面积水深度/退水时间、雨水口放大倍数、管渠坡度/流速/检查井/倒虹管/事故排出口、排水泵站、污水处理工艺/排放标准/水质指标、污泥处理工艺、再生水处理与管网、臭气处理、在线监测、海绵城市源头设施构造、内涝淹没模拟。
- **电力工程/论文公式**：电压等级/220 kV/双环网几何、容载比表、负荷预测指标（kWh/(人·a)、W/m²、kW/hm² 等）、同时率/电力平衡公式、主变容量台数与选型、户内/半地下/地下变电站、变电站用地面积表、高压走廊宽度表、开关站/环网单元/配电室/电缆通道、导线/电缆埋深与垂直水平距离、防洪地面标高、电磁环境限值、发电机组/贮灰/输煤/水灰管线/充电站构造；潮流/AC-DC 级联/黑启动/微电网孤岛/fragility curve/EENS/LOLP/PR_l 阈值/CEI/P-box/天气致线路故障概率/80% 停电统计、线路树线故障模拟。
- **环卫工程**：垃圾产量预测公式、人均垃圾指标 kg/(人·d)、餐饮垃圾修正系数、t/d 设计规模/Q=Ks×Q 分级、转运站用地与分级表、收集点/收集站/废物箱服务半径、公厕密度/服务半径/厕位/与水池距离、洒水器/环卫作息点/水域保洁站、填埋使用年限/库容/防渗膜/场底坡度/防洪标准/封场、焚烧炉温/停留时间/年运行小时/烟气净化/飞灰炉渣、渗沥液/沼气/堆肥/餐厨/粪便/建筑垃圾工艺、除臭设备台数/气体监测/有限空间作业、绿化隔离带宽度、车辆数/万人/停车场 m²/辆、清扫频次/融雪/施工围挡/广告招牌/景观照明光污染/环境区域 EO–E4。
- **消防/地铁专项**：消防水压/水量/消火栓/消防水鹤/消防水池/消防车道宽度间距坡度荷载、消防站 5 min/辖区面积/用地与装备；地铁/隧道专项给排水、一级负荷双回/消防给水构造。消防服务覆盖归 13、轨交归 02/13，不在本册落地。
- **未固化/未确认数字**：邮政/电信旧稿服务半径、密度、负载百分比与覆盖百分比目标（1000 m/80%/≥95%/≥85% 等）无脚本常量/快照字段/转换卡 T4 证据，不作硬阈值，待独立复核；cities2-kb 资产表半径/容量/造价/维护费/卫星加成数值来自 v1.6 表，随版本平衡可能改动，仅作选型线索不作脚本阈值；v/c≤0.85 属 TIA 概念且为盲区，不属 07 阈值，必须 `UNOBSERVABLE_MANUAL_CHECK` 人工确认。
- **其他论文/生态指标**：树冠覆盖率 30%、绿视率、热浪死亡/降温℃/径流削减%、dB(A) 监测、土壤湿度等不进入 07 规则。

## 5. 提案卡字段与跨局联动（05/09/10/11/13/15）

### 5.1 20 行提案卡最小字段（≤20 行标准提案卡）

- 模式与身份：`finite/unlimited`（未锁定先暂停）+ `save_id`/`run_id`/`synthetic`/`revision` + `audit_summary` 同 revision 声明。
- 电力：实测峰值/实测冬季峰值（无实测写 `UNOBSERVABLE_MANUAL_CHECK`）、`estimated_*` 仅标诊断、净装机（含光伏×0.75）与备用 %、变电站总容量/逐座负载 %、高压环网/40 MW 缺口、季节预警、污染缓冲越线。
- 给排水：`freshCapacity/freshConsumption`（含进出口）、`sewageCapacity/sewageConsumption`（含 `sewageExport`）与负载 %、水源/流向 blind 状态、取水口 500 m 红线与污水/回收 37.5 格缓冲、电力覆盖状态。
- 垃圾/邮政/电信：`garbage.accumulationRate`、处理能力/积压/溢流 blind 状态（人工面板结论 + 截图时间）、回收/焚烧/填埋缓冲越线、邮政/电信覆盖与带宽 blind 状态、卫星/数据中心电力前置条件。
- 扩容与联动：建议扩容地点/容量/分期、跨册联动（05/09/10/11/13/15）与审批项、健康/福祉归口（`HEALTH_DEFICIT`/`WELLBEING_DEFICIT`/`LOW_WELLBEING_CRIME_LINK`）。
- 结论：`health_ok`/阻断项/需人类市长 T0 审批项；仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全、同 revision 才可给施工放行语义。

### 5.2 跨局联动表

| 联动对象 | 触发条件 | 先查工具/字段 | 否决/动作 |
|---|---|---|---|
| 05 用地住房 | 新片区总规、提高密度、TIA 准入、0 人口 bootstrap | `find_buildable_zone.py`、`audit_city_systems.py`（`tia_admission`）、`check_service_coverage.py` | TIA 硬门禁：单次高密住宅 ≤2 完整街坊、新增人口 ≤现有人口 10%–15%（10% 警戒、15% 上限）、0 人口 bootstrap ≤1200、周边 v/c ≤0.85 且**必须人工确认**（v/c 盲区标 `UNOBSERVABLE_MANUAL_CHECK`）；水电垃圾余量不足/冬季备用实测 <20%/变电站 >85%/水污垃圾 ≥85% 未扩容即否决，先水电后划区 |
| 09 生态韧性 | 污染源、取水口 500 m、垃圾积压、缓冲越线、高级工业污染治理政策、风向/污染层 | `audit_city_systems.py`、`find_buildable_zone.py`、`cs2_gridmap` | `WATER_INTAKE_CONTAMINATION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 或污染缓冲越线未清零即否决；高级工业污染治理先经本册核垃圾余量（政策增加垃圾）；风向/污染源 blind 人工核验 |
| 10 城市设计与政策 | 高级工业污染治理政策、税费/禁行组合、卫星上行站/数据中心/地标项目、高压走廊视觉 | `audit_city_systems.py`、`forecast_trends.py`、`run_audit.py --profile full` | 政策/冷却（调税/票价 2 月、新轨交/立交 3 月、小学/大学 6 月）内仅 T1 红线（停电/缺水/垃圾溢流）可 `T1_REDLINE_OVERRIDE`；卫星站/数据中心必须电力冗余前置并进 10 地标审批清单；走廊保持开敞不密植高大乔木 |
| 11 工业资源 | 新增大耗能工业/重工业/工业园区、工业废物处理 | `audit_city_systems.py`、`gridmaps` 污染、`source_contract.py` | 工业/重工业按 50/100 格缓冲、避开取水口 500 m 与水系上游；工业废物处理场降低工业地面污染需垃圾/电力支撑；高耗能工业先核 40 MW/变电站余量 |
| 13 公共安全 | 医院/消防/应急避难/关键生命线双通道 | `audit_road_hierarchy.py`、`audit_city_systems.py` | 关键生命线每片区 ≥2 条独立道路通道、割边/割点清零；重要用户电力冗余概念；消防覆盖 187.5 格归 13，消防工程数值不在本册 |
| 15 交通控制 | 道路改型/单行/禁行/公交专用道/拥堵治理；清运与工程车通行 | `audit_road_hierarchy.py`、`cs2_road_graph`、`traffic`、`vehicles` | 道路带水/污/40 MW 低压电缆，改路即改生命线拓扑：手改后递增 `revision` 全量重扫、旧产物作废；独立 bus lane 需照明升级才输电；垃圾车/服务车路线避开拥堵主干路；曲线仅有端点时标 `ENDPOINTS_ONLY/UNOBSERVABLE` 并人工截图复核 |

- **联动执行序**：05 定用地/密度/人口增量 → 07 核水电垃圾余量与扩容 → 09 核污染/红线 → 01 验道路/管位/生命线双通道 → 06 核现金流/OPEX → 主控汇总提交 T0 审批；任一否决项未清零不得派 `builder-ops`（另联动 01 路网、02 轨交、06 财政、08 公共服务、14 港口机场）。
- **跨册证据一致性**：07 输出的 `winter_peak_status`、`estimated_*`、`UNOBSERVABLE_MANUAL_CHECK` 必须原样带入 09/10/11/13 提案卡，不得改写成绿灯；所有工具输出同一 `save_id`/`run_id`/`synthetic`/`revision`。

## 6. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

- **严禁把 `estimated_winter_reserve_pct ≥20%` 当冬季实测绿灯** → 取暖峰值击穿装机触发 T1 停电/断供 → 仅实测 `winter_peak_demand_mw` 或人工面板读数才解除 `UNOBSERVABLE`，保持 ≥20% 实测备用。[工具: audit_city_systems.py]
- **严禁把光伏铭牌当可靠容量或忽略阴天 −25%** → 冬季阴天净装机不足、备用跌破 20% → 按 `非光 + 光伏×0.75` 重算，补非光电源/储能/跨区互联。[机制: cities2-kb v1.7][工具]
- **严禁总峰值 >40 MW 仍只靠道路低压电缆或单座变电站** → 触发 `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`/`SUBSTATION_PRESSURE` 连锁过载 → 先建高压环网 + ≥2 座变电站分片降压，峰值 ≤变电站总容量 90%。[工具: audit_city_systems.py]
- **严禁把同走廊双回线/同一变电站两段母线当“真冗余”** → N-k 共因失效或单点故障击穿关键负荷 → 关键负荷备用来自不同变电站/独立通道，拓扑（割点/割边）与运行（负载率/40 MW/备用）双视角人工复核。[论文 21/43 概念][工具: audit_road_hierarchy.py]
- **严禁先划高密住宅/工业/数据中心再补水电与变电站** → 入住即缺服务、被迫在建成区重度施工、触发搬家潮 → 先核电力/给排水/垃圾/邮政余量，按 80/85/95 分级扩容达标后再派分区工单。[工具: audit_city_systems.py][机制: cities2-kb]
- **严禁垃圾积压/溢流时启用“高级工业污染治理”** → 政策抬高垃圾处理需求，余量被挤占触发二次污染红灯 → 先扩容垃圾处理与清运、解除 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 并留余量，再由 09/10 评估政策。[机制: cities2-kb][工具]
- **严禁取水口与污水厂同岸同向、或在取水口 500 m 内布工业/污水/垃圾/电厂** → `WATER_INTAKE_CONTAMINATION_RISK` 饮用水污染 → 查地形/流向，取水口置上游、污水厂/排污口置下游；取水口 500 m（62.5 格）禁 `WATER_RISK_KINDS`；污水厂 37.5 格缓冲内不划住宅/学校/医院。[工具][人工接管]
- **严禁在污染羽流下游抽地下水或忽略受污染地表水** → 地面污染迅速污染整个含水层/抽入管网扩散 → 查 `gridmaps` 水/地面污染与 `terrain` 水体，抽水站远离工业/填埋/污水并置上游；污染源 blind 时人工核验，不宣称安全。[机制: cities2-kb pollution]
- **严禁用警察局替代邮政或用无字段宣称邮政/电信已绿色** → `Mail` 因子为负推高福祉缺口与犯罪风险，高密办公/商业与网络收益受限 → 按信箱→邮局→分拣中心补邮政、按覆盖图层/面板补电信塔与带宽，盲区标 `UNOBSERVABLE_MANUAL_CHECK`。[机制: cities2-kb][工具: audit_city_systems.py]
- **严禁卫星上行站/数据中心接入 40 MW 低压瓶颈区或单回路** → 高耗电叠加过载拉垮片区供电 → 靠近高压环网与变电站、双回路/独立通道、变电站负载 <85% 且备用充足后接入；卫星旅游加成让位于电力冗余。[机制: cities2-kb][工具]
- **严禁用加公园/商业/娱乐掩盖健康负分** → `HEALTH_DEFICIT` 仍在（污染/给排水问题持续）→ 先治污染源与给排水，再按需补医疗/休闲。[工具: audit_city_systems.py]
- **严禁把 `garbage` 1200 m 兜底覆盖当焚烧/填埋设计缓冲，或忽略垃圾清运干线拥堵** → 敏感建筑贴邻污染设施/垃圾积压 → 设计缓冲取回收 37.5 格、焚烧/填埋 125 格（T4），回收/污水同样 37.5 格；清运绕开拥堵主干路并查 `audit_road_hierarchy.py`；覆盖表 150 格仅初筛。[工具][机制: cities2-kb]
- **严禁人工改道路/管线/变电站/地形/政策后沿用旧 revision 的 audit/地图/spatial 结论，或用弦线判曲线噪声/缓冲** → 旧结论与实际错位误放行 → 递增 `revision` 全量重扫、旧产物作废；`ENDPOINTS_ONLY/UNOBSERVABLE` 必须人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`。[工具: source_contract.py][人工接管]
- **严禁把缺字段按 0/空白当正常，或把旧稿无依据数字（邮政 1000 m/80%/95%/85% 等）当硬阈值** → 掩盖供水/污水/垃圾/邮政/电信缺口或误判 → 输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/截图，补录实测后重跑；未固化数字降级参考待复核。[工具: source_contract.py]
- **严禁 `finite` 模式提前建高维护费冗余或无视服务费/维护费权衡** → 现金流击穿/服务费扭曲消费与效率 → 先算 CAPEX/OPEX 与预算面板，只建当期必要容量；`unlimited` 预留站址/走廊但不空转高维护费资产；服务费调整按面板影响评估。[机制: T3 双轨][工具: city_growth_check.py]

## 7. 冷启动 0–5000 人（开荒与人机接力）

- **前置**：先读 `logs/lessons-learned.md`、`logs/save-profile.json` 锁定 `finite`/`unlimited`（`detect_game_mode.py`），确认 `revision` 与既有 `audit_summary.json`；画像按 `save_id`+`synthetic` 持久可跨 revision 复用，但 current audit/地图/timeseries 必须同 revision，旧 revision 产物作废。[工具: detect_game_mode.py / run_audit.py]
- **选址与规模**：0–5000 人首轮开发优先 ≤6% 坡度核心平地（`terrain_grades.core_flat`），首次 TIA 扩区按 bootstrap 固定上限 ≤1200 人核对；按 ≥80% 规划、≥85% 施工、≥95% 立即投运滚动扩容，不一次铺满全部管网与站址。[工具: find_buildable_zone.py / audit_city_systems.py]
- **电力先行**：首期以非光可靠电源为主，光伏按 ×0.75 净装机核对，预留 ≥20% 备用（工具 T4）；在总峰值接近 40 MW 前先落高压环网与第 2 座变电站并预留站址/进线走廊（40 MW/2 座/环网为 T4 规则）；冬季无实测峰值时提案卡保留 `UNOBSERVABLE_MANUAL_CHECK` 与人工面板复核项，不因人口少跳过；季节/温度触发提示每周期复查负载。[工具: audit_city_systems.py]
- **给排水先行**：抽水站取清洁地表水/地下水并置城区与污水厂上游（地下水避开污染羽流下游），污水厂/排污口置下游；至少 2 处独立取水点或等效外部购水（T4 冗余规则），多抽水站/水塔避免单点；取水口 500 m（62.5 格）红线、污水厂 300 m=37.5 格缓冲内不划住宅/学校/医院；流向 blind 人工查地形/面板/截图；水/污水设施同步保电力覆盖与冗余；起步先选污水排放口还是污水处理厂按预算与服务目标定（污水厂回补水网、残渣进入垃圾链需垃圾清运）。[工具: audit_city_systems.py / source_contract.py][人工接管]
- **环卫/邮政/电信同步**：首期落垃圾去向（填埋/回收/焚烧按预算与污染缓冲选型，焚烧/填埋距敏感 125 格、回收 37.5 格）、信箱 + 邮局，再按覆盖补分拣中心；监控 `garbage.accumulationRate`，处理能力/积压/溢流 blind 人工查垃圾面板；高密办公/商业区查电信覆盖与带宽（面板/覆盖图层人工核验）；卫星上行站/服务器农场只在电力双回路/环网与 06 财政到位后接入。[机制: cities2-kb][工具: source_contract.py]
- **道路/管线协同**：普通道路自带水管/污水管/40 MW 低压电缆，高速不带 utility，桥不带水/污水，独立 bus lane 需照明升级才输电；先路后楼、随路预埋；施工前查 `cs2_gridmap`（地下水/污染层）与 `cs2_terrain`（水体/标高）；关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区 2 条独立道路通道并预留跨河/跨铁路第二通道；管线冲突与复杂节点标 `[人工接管]`；`spatial_registry.json` 登记必须显式 `--z-layer`。[机制: cities2-kb roads；机制研究 §10.6][工具: spatial_registry.py][人工接管]
- **门禁 A（0–5000 人）**：先落可靠电源、抽水站、污水出口、垃圾去向、邮政信箱/邮局与随路管线，逐项标实测或 `UNOBSERVABLE_MANUAL_CHECK`；未完成前只做低密小片区，不划高耗能工业/高密住宅。[工具: audit_city_systems.py / find_buildable_zone.py]
- **门禁 B（接近 40 MW 或负载 ≥80%）**：总峰值接近 40 MW 前落高压环网 + 第 2 座变电站与预留站址；水/污水/垃圾/邮政负载 ≥80% 启动扩容规划并冻结新增高耗能/高密分区，≥85% 先施工扩容，≥95% 立即投运/限载；实测冬季备用跌破 20% 暂停高耗能新分区并补非光电源/跨区购电/储能；实测变电站负载 >85% 先分流/新建变电站。[工具: audit_city_systems.py（40 MW/80-85-95%/20% 为 T4 工具阈值）]
- **门禁 C（人机接力）**：人类市长/操作者只需自然语言提出目标或手改设施，禁止要求其手写 `.py` 脚本名或技术参数；人类手改道路、管线、变电站、地形或政策前先存基准槽；手改后先同步 `save-profile` 的 revision 与身份字段并全量重扫，对比前后 KPI 与实测面板，恶化则按滚动基准槽回滚，不沿用旧图旧审计。[工具: run_audit.py / source_contract.py][人工接管]

## 8. 来源与待独立复核

- **全本阅读笔记**：`docs/standards/reading-notes/07-09-13-municipal-eco-safety.md`（GB 50282-2016、GB 50318-2017、GB/T 50293-2014、GB/T 50337-2018、GB 51080-2015 等全本已读；GB 55026/55027/55012/55013/55014-2021/2022 项目规范补读 complete；GB/T 50293 与 55026/55027/55012/55013 为 OCR，表值未视觉复核，本册不引用其工程数值）；`docs/papers/reading-notes/07-ecology-climate-energy.md`（论文 21/43/33/58 仅概念参考）；转换总表 `docs/standards/CS2_CONVERSION_MAP.md` §3.4。
- **CS2 机制证据**：`docs/research/cs2-traffic-mechanics.md` §10.6（普通道路水/污/40 MW 低压电缆；高速无 utility；桥不带水/污；独立 bus lane 照明升级输电 1.2.5）；`cities2-kb`：`cities2-docs:roads`（道路资产 40.0 MW 低压线、水污管）、`services`（水/污水/垃圾/邮政/电信/服务费）、`pollution`（污水/地下水/未清运垃圾/地面空气污染）、`service-buildings`（建筑表 v1.6：电厂/抽水站/水塔/污水厂/垃圾设施/邮政/电信/服务器农场/卫星上行站）、`post`、`info-views`、`notifications`、`climate`；`docs/research/cs2-simulation-inventory.md` 当前不存在（未使用）。
- **脚本真值**：`scripts/audit_city_systems.py`（40 MW/变电站 85%/95%/90%、冬季实测与估算、光伏 ×0.75、季节提示、`POLLUTION_BUFFER`/`NOISE_BUFFER`/`WATER_RISK_KINDS`/`SCHOOL_RADIUS`（含 garbage 1200 m）、取水口 500 m、下风向 1.25×、风向未知 1000 m 保守、垃圾溢流）；`scripts/city_growth_check.py`（80/85/95 与容量 0 critical）；`scripts/forecast_trends.py`（`power_reserve_pct`/`water_reserve_pct` <20、`garbage_load_pct` >95、T1_REDLINE_METRICS）；`scripts/source_contract.py`（`winter_peak_solar_split`、`substation_loads_hv_ring_40mw`、`water_intake_sewage_flow`、`garbage_processing_backlog`、`downwind_weather_temperature`、`pollution_source_inventory`、`service_actual_coverage_capacity`、`maintenance_cost_exact`、`infrastructure_skeleton_flags` 等盲区项）；`scripts/check_service_coverage.py`（`RULES_M` 服务覆盖半径，不含垃圾；垃圾覆盖兜底在 `SCHOOL_RADIUS['garbage']`）。
- **待独立复核 / 已知缺口**：
  1. **盲区人工证据**：冬季峰值、变电站负载/高压环网/40 MW、取水口/排污口与流向、垃圾处理能力/积压/溢流、邮政/电信覆盖率与带宽、风向/温度/污染源清单均无快照直读字段，必须附游戏面板/覆盖图层/截图 + 时间 + revision；禁止按 0/绿灯放行或据估算值判定。
  2. **邮政/电信旧数字**：旧稿的邮局 1000 m（125 格）、高密区每 2–3 km² 1 处、80% 扩容、高密办公/商业 ≥95%、住宅/工业 ≥85% 等缺少脚本字段/转换卡 T4 证据，当前仅作规划参考、不设 T4 脚本阈值，也不写入转换卡作为已证实标准口径；不得当硬阈值。
  3. **垃圾 800 m 回收覆盖**：旧稿 800 m=100 格覆盖未纳入脚本常量，当前以游戏垃圾覆盖图层与 `SCHOOL_RADIUS['garbage']=1200 m` 覆盖初筛为准，待复核。
  4. **资产表数值漂移**：cities2-kb 建筑表（v1.6）的无线电/电信塔/服务器农场范围与带宽、卫星上行站加成、电厂/垃圾设施产能与维护费随补丁/平衡可能变动，只作选型与面板核验线索，不写死为脚本阈值。
  5. **未视觉复核标准表**：GB/T 50293-2014、GB 55026/55027/55012/55013 的 OCR 表格与部分数值未视觉复核；本册仅用其概念与原则，未引用表内数值，后续如需引用须原图复核。
  6. **验收门禁**：本册为 DRAFT/PENDING_REAUDIT；须经独立 `redteam-auditor` 五维复核（溯源、能力边界、跨册冲突、Doc-Code Parity、轻量模型可执行性）P0 清零，并运行 `python scripts/sync_agents.py --check` 与全量 `unittest` 后由主控更新状态；本稿未改其他手册、脚本、台账或 git。
