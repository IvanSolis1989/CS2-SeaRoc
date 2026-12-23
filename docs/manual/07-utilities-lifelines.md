# 07 能源与市政生命线（utilities-grid-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。2026-12-20 的封板记录适用于当时版本，本轮修订按 `AGENTS.md` §7 重新验收。
> 尺度：**1 格 = 8 m**（m÷8=格；1 格²=64 m²）；最大可生长地块 6×6 格。
> 标签：`[机制]`=游戏真实机制/字段；`[工具:T4]`=本仓脚本常量/阈值；`[标准参考]`=经转换卡登记的概念/空间换算，非游戏硬判据；`[人工接管]`=需人工摆放/截图/面板核验；`UNOBSERVABLE_MANUAL_CHECK`=无快照字段，必须人工看面板/截图/覆盖图层，禁止按 0 或绿灯上报。
> 脚本常量以 `scripts/audit_city_systems.py`、`scripts/city_growth_check.py`、`scripts/forecast_trends.py`、`scripts/source_contract.py` 为准；证据来源与复核/局限记录见 §8。
> 版本依据：本机 Steam Build 26983845（1.7.0f1）本地百科、[1.7.0f1 更新公告](https://store.steampowered.com/news/app/949230/view/704412002724873322)和当前锁定 CS2MCP 源码。以下按免费更新与付费内容说明；当前存档未进行实机验收。

## 0. 核心思想

- **生命线是城市生存底线（T1）**：电力、给水、污水、垃圾、邮政、电信的覆盖与容量优先于新增高耗能产业/高密分区；40 MW 低压瓶颈、冬季峰值不足、饮用水源污染、垃圾积压二次污染属 T1 红线，不因 `unlimited` 或“快反射”豁免。
- **冗余看空间与拓扑是否独立**：N-1 只是常态可靠性起点，极端天气会让多处同时停运，倒一座塔就能让同塔双回线一起停（Panteli 2015 EPSR §3.6），所以同走廊双回线不算独立备用。重要用户（医院/水厂/消防/轨交/通信）应有备用电源，标准认可来自不同变电站，也认可来自同一变电站的不同母线段（GB/T 50293-2014 6.1.3 条文说明）。CS2 没有母线段可查，本项目从严按不同变电站或独立通道核对；这是项目口径，不是标准要求。
- **拓扑关键 + 运行关键双视角（参考概念）**：既看割点/割边/环网连通性，也看负载率、40 MW 低压电缆瓶颈、备用余量；两类指标排出的薄弱环节明显不同，不能只看一类（Rocchetta 2018 IJEPES，IEEE 24 节点算例）。CS2 电力网络无公开图 JSON，拓扑结论须人工面板/截图 + 图论通道审计留证，不伪造图指标。
- **源头隔离与全链条闭环**：给水用多水源、环网和调蓄（GB 50282-2016 6.1.6、6.2.3–6.2.4）；污水厂选址符合水源防护要求并与居住、公共服务用地保持防护距离（GB 50318-2017 4.4.2），排污口放在下游并远离取水口（本机百科 sewageoutlet）；垃圾按“分类收集—转运—处理”成链（GB/T 50337-2018 2.0.2）。CS2 只模拟覆盖、容量、流向（盲区）、污染与缓冲，不模拟管渠水力/水质工艺/焚烧工艺。[标准参考]
- **供需平衡与前馈**：供电/给水/污水/垃圾的容量与负载按 `≥80% 规划、≥85% 预警/施工、≥95% 立即投运或限载` 滚动管理；备用余量以实测为准（`power_reserve_pct`/`water_reserve_pct` 阈值 20% 为工具 T4）。
- **双轨模式与维护费（T3）**：`finite` 先算 CAPEX/OPEX/维护费与服务费，不提前建高维护费冗余；`unlimited` 可骨架先行（预留站址/走廊/双通道），但 T1/T4 红线、实测门槛与盲区纪律不豁免；模式未锁定不得派发建设。
- **CS2 适配底线**：标准/论文只提供概念与空间换算（1 格 = 8 m）；无游戏字段的现实工程参数与工程数值不得写入手册规则，统一列 §4 `excluded_non_cs2`。

## 1. CS2 实际机制与字段

### 1.1 快照字段、预算与盲区契约

| 数据块/字段 | CS2 真实含义与来源分类 | 口径与边界 |
|---|---|---|
| `services.electricity` / `cs2_city_services.electricity` | `production`、`consumption`、`fulfilledConsumption`、`batteryCharge`、`batteryCapacity`、`import`、`export` 均为当前读数 | 已满足用量小于需求时，增长体检报当前欠供，核受影响片区、输配与外联。进口、出口和当期生产单列解释。已有外部供电且需求完全满足时可确认当前交付，同时查外部连接依赖和备用。装机、峰值和拓扑另查面板。 |
| `services.water` / `cs2_city_services.water` | `freshCapacity`/`freshConsumption`/`freshImport`/`freshExport`/`sewageCapacity`/`sewageConsumption`/`sewageExport`（source_direct）；归一化 `utilities.water/sewage`，派生水/污水负载率 | 容量与用量可读，进出口单列；**无取水口/排污口实体与管网流向字段**（blind `water_intake_sewage_flow`） |
| `services.garbage` | 仅 `accumulationRate`（source_direct） | **无处理能力/积压量/溢流字段**（blind `garbage_processing_backlog`）；`utilities.garbage` 故意不生成，禁止按 0 容量误报红/绿 |
| `gridmaps` / `terrain` | `gridmaps` 暴露地面、空气、噪声、地下水及地下水污染栅格；`terrain` 含 `waterDepths` 与高程；`waterDepths>0.05` 派生水域掩膜 | 污染源实体清单、风向/温度/季节无直读（blind `pollution_source_inventory`、`downwind_weather_temperature`）；栅格只作空间核验，不替代实体距离审计 |
| `budget` / `service_budgets` / `loan` / `fees` | `budget`：`totalIncome`/`totalExpenses`/`balance`/`income{}`/`expenses{}`；`service_budgets`：`services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`；贷款/费率可读 | 维护费无单列精确口径（blind `maintenance_cost_exact`，需人工看预算/服务预算面板）；服务费可调（见 §3.5） |
| 通用盲区 | `service_actual_coverage_capacity`（无实际服务覆盖/接纳能力字段）、`infrastructure_skeleton_flags`（无高压环网/变电站数量等骨架布尔）；`v/c`、排队米数、风速风向、温度等亦为 blind | 无字段一律输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/覆盖图层/截图；实测留在同 revision 附件，按可核证据重跑；不得按 0 或空白放行 |

- **固定字段完整性**：正式服务块包含上表电力、给水及污水、垃圾三组原生字段，均须为有限数值。真实零值参与健康判断；缺块或缺字段由快照校验报错。垃圾处理能力继续按面板核验。 [工具: validate_snapshot_schema.py]
- **身份与重扫纪律**：快照/审计/地图/决策/时序统一绑定 `save_id`/`run_id`/`synthetic`/`revision`；人工改动道路、管线、变电站、地形或政策后必须递增 `revision` 全量重扫，旧 revision 的 audit、地图与 `spatial-registry` 空间项全部作废。[工具: run_audit.py / source_contract.py]
- **道路几何**：曲线道路仅有端点时 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，不得用弦线替代曲线做管线/噪声/缓冲结论，须 `carto-visual-inspector` 人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`。

### 1.2 电力（electricity / power / roads / budget）

- **电源与电网资产**：水电、风电、光伏、地热、火电、核电等电厂资产与升压/输电线、变电站、外部连接进出口。风电出力取决于选址和天气，风机有噪声，需布在远离敏感受体处；光伏出力取决于日照/天气，出力随日照变化。阴天压力情景按脚本折减 25%；部分电源资产带电池储能（`batteryCharge`/`batteryCapacity`、出口/进口通道）。电厂容量/成本随资产与版本变化，不把资产表数值写成硬阈值。[机制: cities2-kb service-buildings / electricity]
- **道路设施和低压瓶颈**：本机百科说明多数道路带低压电缆。供电、给水与污水需核所选道路资产说明和连接面板，尤其是高速、跨水与专用道路。项目 `40 MW` 瓶颈检查在 §3.1。[机制: cities2-kb roads / patch-1-2-x；机制研究 §10.6] → 先路后楼、随路预埋是本册与 01/15 联动的硬机制依据。
- **告警语义**：[机制] `Not enough electricity`（供电不足）、`Transformer overload`（变压器过载）、`Out of fuel`（电厂缺燃料）、`Electric Cable/Power Line not connected`（电缆/高压线未接）、`powerline disconnected low/high voltage`；断电/缺电以面板与 `electricity` 流量为准，不能只看已建电厂数量。
- **冬季峰值/季节门槛**：源对齐快照无实测 `winter_peak_demand_mw` 时，实测字段 `winter_peak_demand_mw`/`winter_reserve_pct`/`generation_reserve_pct` 必须为 `null` 且 `winter_peak_status=UNOBSERVABLE`（`ELECTRICITY_WINTER_PEAK_UNOBSERVABLE` advisory）；`estimated_winter_peak_demand_mw`（当前峰值 ×1.25）与 `estimated_winter_reserve_pct`/`estimated_generation_reserve_pct` 仅作诊断，不得据估算 <20% 或 <0 判红、也不得据估算 ≥20% 报绿；仅 legacy 旧夹具保留 `ESTIMATED` 旧行为且不得用于真机放行。[工具: audit_city_systems.py]
- **季节提示**：温度 ≤0 °C 或 ≥32 °C，或 `season=winter/summer/冬/夏` 时输出 `SEASONAL_PEAK_ALERT`（advisory），提示每周期复查电力负载；不替代实测冬季峰值判定；温度/季节字段本身是盲区，须人工查面板。[工具: audit_city_systems.py]
- **光伏阴天压力情景（工具估算）**：净装机 = 非光装机 + 光伏×0.75（`solar_capacity_mw` 有值或 `cloudy/weather=cloudy` 时计算 `solar_cloudy_effective_mw`）；有实测冬季峰值才判 `SOLAR_CLOUDY_WINTER_SHORTFALL`（净装机 < 冬季峰值 critical；否则备用 <20% high）；无实测仅出 `SOLAR_CLOUDY_WINTER_ESTIMATE_SHORTFALL` advisory。太阳能铭牌不等于可靠容量。[工具: audit_city_systems.py][机制: cities2-kb v1.7]
- **季节/峰值边界**：`winter_reserve <0` 或 `generation_reserve_pct <0` → `ELECTRICITY_WINTER_SHORTAGE` critical；实测 `winter_reserve <20%` → `ELECTRICITY_RESERVE_LOW`（<10% high、10%–20% medium）；`winter_peak_status=MEASURED` 仅当 `winter_peak_demand_mw` 为正数值。[工具: audit_city_systems.py]

### 1.3 给水与污水（water / sewage / gridmaps）

- **供水来源与设施**：地表水抽水站从湖河取水，地下水抽水站取地下水，均需核对水源、产能及污染。水塔类资产可独立提供有限且不受水源污染影响的水量，适合缺少可用取水点时补供。可用资产、供水量与维护费以当前存档面板为准；水管断连或污染等告警须回查实际供水和连通。 [官方供水机制](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/electricity-water)
- **地下水与地表水污染**：地面污染接触地下水会迅速污染整个含水层；污染地下水被抽入城市管网会扩散；地表水取水口受水体污染（尤其污水排放口/污水厂附近）影响；地面污染靠近水体导致水污染。抽水站/水厂须远离工业、垃圾填埋/焚烧、污水设施与污染羽流，不得在污染羽流下游抽地下水。[机制: cities2-kb pollution / services]
- **污水处理与回用**：污水排放口（Sewage Outlet）把污水排入环境，可升级附加沉淀池/化学净化降低排出污染物；污水处理厂（Water Treatment Plant）处理并净化污水，**处理后的水回补到水网，去除的污染物变成垃圾需被收集**（联动 §3.3 垃圾链）；污水厂/排放口附近会产生地面/空气污染（水污染尤其明显）；`Sewage Pipe not connected`/`Backed up sewer`（污水倒灌）/`sewage overflow` 为告警。[机制: cities2-kb service-buildings / pollution / notifications]
- **容量与负载口径**：供水使用 `freshConsumption / freshCapacity`，污水使用 `sewageConsumption / sewageCapacity`。对应的 `freshImport`、`freshExport` 和 `sewageExport` 单列用于核对外部依赖。负载 ≥80% 计划、≥85% 高警、≥95% 立即扩容或限载。已提供的容量 ≤0 直接 critical（`UTILITY_WATER_CRITICAL` / `UTILITY_SEWAGE_CRITICAL`）。`forecast_trends.py` 供水备用指标在 `water_reserve_pct ≤20%` 时判击穿。[工具: city_growth_check.py / forecast_trends.py / source_contract.py]
- **电力依赖**：抽水站、水处理、污水厂/排放口必须同时有电力覆盖并留供电冗余（多电源/多线路、避免电力孤岛）；`power_reserve_pct <20%` 前先补电，不建在电力孤岛。[工具: audit_city_systems.py][标准: GB 55026-2022 概念]

### 1.4 垃圾与二次污染（garbage / services / pollution）

- **产生与收运**：每栋建筑都会随居住/工作/消费累积垃圾，受建筑/区划类型、建筑等级/规模、市民教育水平影响（高等级建筑与高教育市民产生更少）；垃圾由垃圾车从建筑收集并运回处理设施，垃圾车受道路拥堵影响。[机制: cities2-kb services / service-buildings]
- **处理设施差异**：[机制] `Landfill` 填埋场：垃圾车收运+缓慢处理，产生地面/空气污染，可升级垃圾车车库/危险废物收集点/废物回收单元（回收单元降低地面/空气污染）；`Incineration Plant` 焚烧厂：焚烧垃圾发电，减少垃圾积压但产生空气污染与地面污染（可升级垃圾车车库/额外焚烧炉/储存扩建）；`Recycling Center` 回收中心：收集分拣可回收物出售获利；`Industrial Waste Processing Site` 工业废物处理场：专门处理工业危险废物，降低全城工业地面污染。[机制: cities2-kb service-buildings]
- **积压与二次污染**：未清运垃圾长期堆积会使非污染建筑也产生地面/空气污染；垃圾面板显示总处理状态与填埋可用量，覆盖图层按绿-红显示垃圾设施/车辆/覆盖，建筑显示垃圾累积绿-红。脚本侧：`garbage.accumulationRate` source_direct；处理能力/积压/溢流 blind；若提供 `garbage_backlog.overflow=true`、`uncollected_tons > safe_storage_tons`、`garbage_secondary_pollution=true` 或垃圾 `consumption>capacity` → `GARBAGE_OVERFLOW_SECONDARY_POLLUTION`（显式 overflow critical，其余 high）。[机制: cities2-kb info-views / pollution][工具: audit_city_systems.py]
- **T1 前馈**：`forecast_trends.py` 将 `garbage_load_pct`/`garbage_overflow_pct` 列入 `T1_REDLINE_METRICS`（`garbage_load_pct >95%` 红线，冷却期也可 `T1_REDLINE_OVERRIDE` 立即处置）；`utilities.garbage` 有容量数据时按 80%/85%/95% 分级（无容量则保持盲区，不得虚构容量算红绿）。[工具: forecast_trends.py / city_growth_check.py / audit_city_systems.py]
- **政策耦合**：`高级工业污染治理` 政策减少工业空气/地面污染但**增加垃圾**；垃圾积压/溢流未解除前禁止启用，先扩容垃圾处理与清运、留余量，再由 09/10 评估政策。[机制: cities2-kb Policies/Zoning；11 分册]

### 1.5 邮政（post / services）

- **三级网络**：[机制] `Mailbox`（信箱，市民投递/邮车收取）→ `Post Office`（处理本地进出邮件，邮车从周边信箱收取，市民也可直接投递；可升级车库/仓储）→ `Post Sorting Facility`（处理并储存本地与城际邮件，城际邮件经外部连接货运；可升级自动分拣以减少卡车、仓储扩建、额外装卸坡道）。[机制: cities2-kb post / service-buildings]
- **影响链**：邮政服务不足使福祉/幸福度 `Mail` 因子为负（邮件累积在信息视图按绿-红显示、邮政设施/车辆/信箱有覆盖图层）；低福祉叠加高犯罪率会触发 `LOW_WELLBEING_CRIME_LINK`，此时先看 `Mail` 因子和邮政覆盖，证实短缺才补邮政，其余按 13 §3.5 核。[机制: cities2-kb post / info-views][工具: audit_city_systems.py]
- **布局与盲区**：1.7.0f1 起居民倾向使用更靠近平时路线的信箱。按实际道路和步行路线核信箱、邮局服务范围，并从游戏邮政信息视图查未再改善的邮件积累。分拣能力、派件能力和实际覆盖率继续标 `UNOBSERVABLE_MANUAL_CHECK`，不能用信箱个数或路侧建筑坐标报绿。[1.7.0f1 更新公告 / source_contract.py]

- **休闲设施的市政依赖**：1.7.0f1 的公园养护车辆沿道路运行，养护站可绑定行政分区。该运维覆盖归 08，07 核共享道路通行与水、电、垃圾实际余量。付费公园设施的具体用量和运转状态从当前资产面板读取。编辑器的 Optional Electricity 是特定资产能力，不能外推到所有服务建筑。

### 1.6 电信、卫星上行站与数据中心（telecom / service-buildings）

- **网络机制**：电信设施为居民、企业和学生提供网络，覆盖与带宽容量由各资产与升级决定。用游戏电信信息视图查盲区与网络质量，核对新增用户集中的街区和可升级的现有设施。[机制: cities2-kb telecom / info-views]
- **资产选型**：无线电桅杆与电信塔用于改善覆盖，服务器农场用于补带宽，卫星上行站的城市级效果单独看资产说明。选型时读取游戏当前资产面板的范围、带宽、用电、成本与维护费。[机制: cities2-kb service-buildings]
- **卫星上行站/数据中心规则**：上行站按供电条件与选址约束布置，电力须先有高压环网 + 变电站/双回路冗余，并远离噪声/污染缓冲；旅游/娱乐加成让位于电力冗余。数据中心/服务器农场属高耗电高带宽资产，必须靠近高压环网与变电站、不得接入 40 MW 低压瓶颈区、接入前核对变电站负载 <85%。[工具: audit_city_systems.py][机制: cities2-kb]
- **盲区**：电信覆盖质量、带宽饱和度与服务器农场实际负载无快照直读字段（`service_actual_coverage_capacity` blind），按面板/覆盖图层/截图人工核验并标 `UNOBSERVABLE_MANUAL_CHECK`；旧稿中无脚本依据的覆盖率百分比不作为硬阈值（见 §8）。[工具: source_contract.py]

## 2. 标准/论文转换表（概念层 + 转换层，非游戏硬判据）

| 来源 | 核心概念/原文指标性质 | CS2 机制/字段 | 转换结果（动作/空间换算） | 定性 |
|---|---|---|---|---|
| GB 50282-2016 5.2.3/6.1.6/6.2.2–6.2.4/9.0.1；GB 55026-2022 2.1.1/2.2.2/3.2.3/4.0.3/4.0.5/7.2.7；生态环境法典（2026）第三百二十四条 | 多水源、环状管网、调蓄冗余、单一水源须有可切换备用水源、应急供水保基本生活 | `services.water`、抽水站/水塔/水处理设施、`water_reserve_pct` | 多抽水站/多水塔/环网连通、避免单一取水或单一设施断供；`water_reserve_pct` ≥20% 前馈；单点停运与地下水抽取按 §3.2 人工核对 | 概念+机制+工具 T4 |
| GB 50282-2016 5.3/6.2.1/7.0.1；GB 55026-2022 2.2.12–2.2.13/7.1.3 | 水源地卫生防护、设施避低洼/洪水/污染区、不与非饮用水/毒物污染区连通 | `gridmaps` 水/地面污染、`terrain` 水体/坡度、`POLLUTION_BUFFER`/`WATER_RISK_KINDS` | 取水/水设施远离污染源与下游；按工具 T4 缓冲（见 §3.2）；避开低洼/水体边缘/陡坡；污染源不可见时标盲区不得宣称安全 | 概念+空间换算+工具 T4 |
| HJ 338-2018 4.1.2/5.1–5.2/6.2.1；生态环境法典（2026）第三百一十七至三百二十一条 | 在用、备用和规划水源都要划保护区；河流型水源上游比下游划得远；保护区内不得设排污口 | 地表水抽水站、`terrain` 水体、`WATER_INTAKE_CONTAMINATION_RISK` | 脚本 500 m=62.5 格不分上下游，照旧执行；上游再按 §3.2 的分圈人工多核一段 | 标准参考+工具 T4 |
| GB 50318-2017 4.4.2/4.4.4；GB 55027-2022 2.1.2/2.2.5/4.2.6/4.1.4 | 污水厂位于夏季最小频率风向上风侧、卫生防护分档（现实按规模分档）；雨污分流、工业废水单独处理 | `services.water.sewageCapacity/sewageConsumption`、`gridmaps` 水污染、`POLLUTION_BUFFER['sewage']=300 m→37.5 格` | CS2 无处理规模档字段，脚本统一取上限 300 m=37.5 格；排污口置城区下游，污水厂和排污口都远离住宅/学校/医院；雨污分流/管渠/工艺不作游戏判据 | 空间换算+工具 T4+概念 |
| GB 50318-2017 3.3–3.4/4.2–4.6；GB 55027-2022 2.1.5–2.1.6/3.2–3.4/4.1–4.4 | 海绵/绿蓝灰/蓄排结合、径流系数/重现期/积水深度/污泥与再生水工艺 | CS2 无管渠水力、内涝淹没、径流系数、污泥/再生水工艺字段；有 `services` 供排水容量与 `gridmaps` 绿地/水域 | 仅保留“关键设施避开低洼下穿、蓝绿开敞空间保留（归 09）”；雨洪/工艺参数全部 `excluded_non_cs2`，遇积水/内涝判断走 `UNOBSERVABLE_MANUAL_CHECK` | 概念/排除 |
| GB/T 50293-2014 5.2.2/6.1.1/6.1.3（条文说明）；Panteli 2015 EPSR（论文 21）；Rocchetta 2018 IJEPES（论文 43） | 分层分区、多电源、双环网/N-1/N-1-1、重要用户备用电源；极端天气 N-k 共因失效；结构性关键 vs 运行性关键 | `services.electricity`、备用率、变电站负载、高压环网（部分 blind 需人工输入/面板核验） | 多电源/多变电站；>40 MW 前建高压环网 + 第 2 座变电站；关键负荷备用：标准认可不同变电站或同站不同母线段，本项目从严只按不同变电站/独立通道核对（项目口径）；拓扑与运行双视角人工核对；不移植电压等级/容载比/双环网数值 | 概念+工具 T4 |
| GB/T 50293-2014 7.2.4/7.2.6/7.2.7/7.6.2/7.6.3/7.6.7；5.1.5 | 变电站靠近负荷中心并避危险源/污染区，用地按最终规模预留；电源/风电布局；预留高压走廊，市中心和密集区宜用地下电缆 | `POLLUTION_BUFFER`/`NOISE_BUFFER`、`gridmaps` 污染、`spatial_registry.json` `reserved_corridors` | 电厂 800 m=100 格、变电站 100 m=12.5 格、风电 300 m=37.5 格（污染+噪声双口径）；走廊预留开敞、不密植高大乔木（论文 21 概念）；工程宽度/用地面积/选型全部排除 | 空间换算+工具 T4 |
| GB/T 50337-2018 1.0.3/2.0.2–2.0.5；GB 55012-2021 1.0.1/2.1.1–2.1.4/2.2.2；GB 55013-2021 2.0.1–2.0.6/8.4.6 | 环卫分类收集—转运—处理闭环、区域共享/集中集约、处理能力留余量、防二次污染；替代设施交付前不停用、不拆旧设施（先建后拆，8.4.6） | 垃圾服务链、`garbage_load_pct`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`gridmaps` 污染 | 处理能力匹配产生量并留余量、道路可达、监控积压与二次污染；负荷 >95% 前馈；缓冲按工具 T4（焚烧/填埋 1000 m=125 格、回收 300 m=37.5 格）；产量公式/t/d/用地/公厕/收集点/转运站工艺全部排除 | 概念+机制+工具 T4 |
| GB/T 50337-2018 6.1.3/6.2.1/6.3.1–6.3.2；GB 16889-2024 4.3/4.5；GB 18485-2014 4.2；环办环评〔2018〕20号 第十三条；GB 55012-2021 2.1.3 | 填埋、焚烧两部污染控制标准不给固定距离，由环评确定；焚烧厂厂界外不小于 300 m；填埋场距规划建成区：20 万人以上城市不宜小于 5 km、以下不宜小于 2 km；工艺提高且环评通过时可适当压缩 | `POLLUTION_BUFFER`、`AIR_KINDS`/`WATER_RISK_KINDS`、`SENSITIVE_TYPES` | 脚本 1000 m=125 格是初筛线：对焚烧厂比 300 m=37.5 格严，对填埋场比 2 km=250 格、5 km=625 格宽松得多，过了 125 格不等于达到国标建议。回收/污水 300 m=37.5 格、电厂/重工业 800 m=100 格是工具口径，不出自左列条文；缓冲内禁住宅/学校/医院，只放绿地/道路/市政/停车 | 标准参考+工具 T4 |
| GB 51080-2015；GB 50157-2013 | 消防/地铁专项给排水与供电工程条款（响应时间、辖区、专项给水构造等） | CS2 不模拟这些专项工程参数 | 不在本册落地；消防覆盖归 13，地铁归 02/13；本册仅保留“医院/水厂/消防/轨交/通信为重要用户，电力冗余与独立通道”概念；工程数值全部 `excluded_non_cs2` | 参考概念/排除 |
| Panteli 2015 EPSR（论文 21）；Rocchetta 2018 IJEPES（论文 43） | 韧性四特征（抵御/资源调度/恢复/学习适应）；N-1→N-k；不确定性下按区间审备用；长期措施（储能/分布式/互联/走廊植被管理） | `power_reserve_pct`、`winter_peak_status`、`batteryCharge/Capacity`、`import/export` | 保留 ≥20% 预留并实测复核；负荷增长与参数不精确下保留余量、不得把单一估算当绿灯；储能/跨区互联/需求侧先于新增高耗能分区；EENS/LOLP/fragility/CEI/P-box/潮流/PR_l/天气故障概率全部排除 | 参考概念+工具 T4 |
| Endreny 2025 npj Urban Sustain（论文 33，意大利 10 城）；Pace 2025 Sci Rep（论文 58，德国卡尔斯鲁厄模型） | 树木降温受土壤水限制；绿地/蓝绿与排水协同、存在水—能权衡 | `services.water/sewage` 仅容量服务，非雨洪模型；`gridmaps` 绿地/水域 | 仅保留“绿地布局与水源/排水设施协同、旱季养护不挤占居民供水”概念；径流削减率/土壤湿度/温度收益/树冠覆盖率不作 07 硬规则 | 参考概念/排除 |

## 3. 电力/给排水/垃圾/邮政电信规则（含冗余与污染边界）

### 3.1 电力规则

- **40 MW 低压瓶颈（T1/T4）**：按同存档面板核受影响低压回路、实际峰值、变电站数量/负载和高压环网。总峰值 >40 MW 且证实少于两座变电站或缺高压环网时，按项目线安排分片降压与补高压环网；实测峰值超过变电站总容量 90% 按容量不足处置。拓扑或峰值缺证时标 `UNOBSERVABLE_MANUAL_CHECK`，安排人工核查。全城当期需求以及缺失的站数、环网字段无法证明低压 T1 瓶颈。
- **变电站负载（T4）**：逐座按 `load_mw/capacity_mw` 计算；`>85%` 黄灯（`SUBSTATION_PRESSURE` medium）、`>95%` 红灯（critical）；`capacity_mw=0` 而 `load_mw>0` 按 100% 计红灯；变电站应在负荷中心附近并预留扩容站址与高压进线走廊（走廊宽度不作判据）。[工具: audit_city_systems.py]
- **厂站留扩建地**：CS2 的部分升级是主楼旁的子建筑，只能放在标示区域内（本机百科 subbuildingarea）。变电站、取水、污水和垃圾厂站落位时，按打算加装的全部升级留出空地，周边先不划区；没有扩建余地的站址降级。标准同样要求变电站用地按最终规模预留、污水厂有扩建可能。[标准参考: GB/T 50293-2014 7.2.7；GB 50318-2017 4.4.2]
- **备用与冬季峰值（T1/T4）**：实测冬季峰值下，冬季备用/发电裕度 `<0` → critical；备用 `<20%` → medium/high（`<10%` high）；估算值只作 advisory，不得报红/绿；无实测保持 `UNOBSERVABLE_MANUAL_CHECK`，人工查游戏电力/冬季取暖面板，按 §6 在工单附件留证后复核。[工具: audit_city_systems.py]
- **光伏阴天与储能**：按工具压力情景 `非光装机 + 光伏×0.75` 计净装机；有实测冬季峰值才判 `SOLAR_CLOUDY_WINTER_SHORTFALL`；本地净装机不足时先建非光电源/储能/跨区购电互联，再谈新增高耗能分区；太阳能装机不等于可靠容量。[工具: audit_city_systems.py][机制: cities2-kb]
- **风光为主也要留可调电源**：42 国 39 年气象数据推算，风光年发电量等于年需求且没有储能时，即使按各国最可靠的配比（风电占 65%–85%），也只能满足约 72%–91% 的小时，加 12 小时储能为 83%–94%（Tong 2021 Nat Commun，假设输电无限制）。加州电网模拟中，光伏占比越高，新增光伏被弃的比例越大（NREL/TP-6A20-65023，2015）。加下一座光伏或风机前看午间 `production`、`consumption`、`export` 与 `batteryCharge`：电池已满又送不出去时，改投电池、外联线或可调电源；全城至少留一条可调电源或外联通道。百分比不作阈值。[标准参考]
- **补缺口次序（T1）**：先补水电污，再补学校、诊所、公园和公交；发电有余仍欠供时补变电站和线路，不建电厂；冬季缺电不列光伏。finite 财政红灯时只补水电污，现金不大于 0 时都不放。[工具: gap_fill.py]
- **候选桥电力读数（T1/T4，对过表后；外购保障与变电站分级两处由市长 2026-12-22 裁定同意）**：冬季峰值取游戏的温度—用电曲线，可用出力取 `非光 + 光伏额定×0.75`，不随采集时刻变化。足额净购电且 `可用出力 + 净购电 ≥ 峰值×1.2` 时只提示外购依赖；凑不出两成余量时报 `ELECTRICITY_WINTER_IMPORT_UNPROVEN` high，盲区留给人工核外联线路容量。`非光 + 净购电` 盖不住冬夜峰值时盲区同样保留，人工核储能一夜的放电量。用电倍率没有面板可比，体检在 `derived_inputs` 单列；验证办法是同一城市换季各采一次，用电与倍率应同比变化。变电站 `>95%` 且游戏标出瓶颈为 critical，满载未标瓶颈为 high（以上为市长裁定）；升压外售的站满载且未标瓶颈时只提示 `SUBSTATION_EXPORT_FULL`；`substation_loads_hv_ring_40mw` 仍逐项人工核对。[工具: city_facts.py / audit_city_systems.py]
- **扩容节奏**：负载 ≥80% 启动规划、≥85% 施工、≥95% 立即投运/限载；`power_reserve_pct ≤20%` 触发前馈（`forecast_trends.py DEFAULT_TH`）。[工具:T4]
- **冗余与拓扑（标准参考 + 人工核验）**：多电源/多变电站/环网；重要用户（医院/水厂/消防/轨交/电信/数据中心）备用按 §0 从严取不同变电站或独立通道，避免同走廊双回线一起停；关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区至少 2 条独立道路通道（通往每个防灾分区的应急通道不应少于 2 条，GB/T 51327-2018 5.3.3），先跑 `audit_road_hierarchy.py` 核割边/割点；CS2 电网无公开图 JSON，拓扑结论须人工面板/截图 + 空间锚点登记（`spatial_registry.json` 必须显式传 `--z-layer`，漏传默认 `0m` 无效）。[标准参考: 供电部分 GB/T 50293-2014 6.1.3][工具: audit_road_hierarchy.py / spatial_registry.py][人工接管]
- **污染/噪声边界（T4）**：电厂 `800 m=100 格`、变电站 `100 m=12.5 格`、风电 `300 m=37.5 格`（同时按 `POLLUTION_BUFFER` 与 `NOISE_BUFFER`）距住宅/学校/医院；缓冲带只允许绿地/道路/市政走廊/停车；重污染电厂/风电优先远离建成区；走廊保持开敞不密植高大乔木（概念）。[工具: audit_city_systems.py]
- **高压线走向**：高压线降低高程就成为地下电缆（本机百科 connectingoutsidepower）。郊区走架空；穿密集街区、滨水和地标段改地下，避免切割街坊。标准同样不建议 35 kV 以上架空线穿市中心和中心景观区，市中心、人口密集区和市区主干路宜用地下电缆。[标准参考: GB/T 50293-2014 7.6.2、7.6.7]

### 3.2 给水与排水规则

- **容量/负载（T1/T4）**：沿 §1.3 的容量与用量口径计算。处理外部进出口与本地设施状态时，逐项核对服务面板和外部连接。垃圾处理容量或邮政负载缺证时用 `UNOBSERVABLE_MANUAL_CHECK`，不能套用供水或污水负载作为替代。
- **多水源与设施冗余（T4 规划规则 + 标准概念）**：至少保留 2 处独立取水点或等效外部购水通道（`freshImport`），多抽水站/多水塔/管网成环连通、避免单一取水或单一水设施断供；全城只有一处取水时先补第二水源再扩新区，第二处不与第一处共用同一河段下游、同一含水层或同一条供电线路（项目口径）；关键水/污水设施须有电力覆盖与供电冗余（多电源/多线路，不放在电力孤岛）。[标准参考: GB 50282-2016 6.1.6/6.2.2–6.2.4；GB 55026-2022 4.0.3；生态环境法典第三百二十四条][工具: source_contract.py]
- **单点停运核对**：假设产能最大的取水点停了，剩余产能加可用外购仍应达到当期 `freshConsumption` 的 70%；达不到就补第二水源或外联水管。70% 借自输配水事故供水量要求（按设计水量计），单站产能看设施面板；不替换 80%/85%/95% 分级。[标准参考: GB 55026-2022 7.2.7]
- **地下水不超采**：含水层按固定速率回补，用量过大会暂时抽干（cities2-kb natural-resources）。加泵前看自然资源图层的回补速率和泵站面板产量；产量在降就先减抽，改用地表水或外购，不在同一含水层继续加泵。回补速率没有快照字段，标 `UNOBSERVABLE_MANUAL_CHECK`。[标准参考: GB 50282-2016 5.2.3；GB 55026-2022 4.0.5]
- **流向与源头隔离（blind + T4 红线）**：取水口布置在城区/排污口上游，排污口布置在城区下游，污水处理厂不按上下游选址，按下文留 300 m/500 m 退界；CS2 无流向/实体字段（blind `water_intake_sewage_flow`），必须人工核对地形/水体流向/面板/截图，禁止仅凭平面距离猜上下游；任一 `WATER_RISK_KINDS`（工业/重工业/填埋/焚烧/污水/电厂）距取水口 `<500 m（62.5 格）` → `WATER_INTAKE_CONTAMINATION_RISK` critical（工具硬红线，不分上下游，优先于其他缓冲判定）。候选桥能读到取水口处的水流方向时，脚本另在 `advisories` 里用 `WATER_INTAKE_UPSTREAM_SOURCE` 提示水流来向一侧 500–1000 m（62.5–125 格）内的污染源；读不到方向时提示 `WATER_INTAKE_FLOW_UNKNOWN`，由人看。两者都不拦施工。单点流向不代表整条河的走向，河道拐弯、湖库和近静水时仍要人工核。[工具: audit_city_systems.py][人工接管]
- **取水口分圈（人工核上下游）**：非潮汐河流的一级区为取水口上游 1000 m=125 格、下游 100 m=12.5 格、沿岸纵深 50 m=6.25 格，只留供水设施和绿地；二级区由一级区再向上游延伸 2000 m=250 格、向下游延伸 200 m=25 格、沿岸纵深 1000 m=125 格，不放工业、垃圾和污水设施。湖库一级区半径：小型湖、中型水库 300 m=37.5 格，大中型湖、大型水库 500 m=62.5 格；小型水库和只供水的湖库为全部水面。以上是标准参考，不是游戏红线；脚本 500 m 圆照旧判定，圆外 500–1000 m 由脚本按水流来向提示；圆外落在一级、二级区的工业、垃圾、污水设施人工标出，在提案卡写明取舍，由市长定。[标准参考: HJ 338-2018 5.1–5.2、6.2.1；生态环境法典第三百一十八至三百二十条]
- **处理后的出水仍算污染源**：美国 8 座大型污水厂实测，有机氟最大去除率不到 25%，含深度处理的厂也一样；全国稀释模型估计出水会影响下游水源（Ruyle 2025 PNAS，只涉及这一类污染物）。CS2 里加了沉淀池或化学净化升级的排污口仍向水体排污，一律放在取水口下游，不因升级而上移。污水处理厂不同：它把净化后的水回补水网，去除的污染物变成垃圾（见 §1.3），不必沿河找下游岸线；但厂区仍是污染源，照脚本与住宅、学校、医院留 300 m=37.5 格，与取水口留 500 m=62.5 格。[标准参考][机制: 本机百科 sewageoutlet / waterpollution；cities2-kb service-buildings]
- **先通后住、先建后拆**：总规每一期先列本期污水设施、排放位置和投运时点，新区污水管接通并核过容量余量后再划区入住（城镇排水与污水处理条例第十二、十四条）。拆改取水点、水塔、污水设施或其所在道路前，先让替代设施和另一条连通路径投用（项目口径；供水条例第三十一条要求拆改供水设施前先定方案，并采取措施保障安全稳定供水）；影响消防供水的片区另由 13 核覆盖。[标准参考]
- **片区供水看最差的重要用户**：医院、学校、工业用户中只要有一处到水源的独立路径少或绕得远，就按这一处给片区评级，不取平均（Herrera 2016 Water Resour Manage，配水管网图论方法）。用 `audit_road_hierarchy.py` 查它们是否只靠一条路接水；水管多随路铺设，单独铺的水管另人工核。[标准参考]
- **候选桥水务读数（T1，对过表后）**：取水超标的泵站为 critical；喝到脏水、污水倒灌或缺水的楼达到全城 1%（至少 5 栋）为 critical，更少为 high。只要同时有地表取水口和带排放点的排污口，`water_intake_sewage_flow` 就留给人工核上下游，读数只给出最近一对的位置和流向作提示。泵站或排污口已建、还没人用水时同样要核。本地缺口由外部管道足额补上时报外接依赖 high，不判停水。[工具: city_facts.py]
- **污染缓冲（T4）**：`POLLUTION_BUFFER`：污水/回收 `300 m=37.5 格`、电厂/重工业 `800 m=100 格`、填埋/焚烧 `1000 m=125 格`、一般工业 `400 m=50 格`、港口/货运 `500 m=62.5 格`、变电站 `100 m=12.5 格`、风电 `300 m=37.5 格`；距敏感受体（住宅/学校/医院）不得越线，缓冲带只放绿地/道路/市政/停车；风向已知时下风向 ±35° 且 `<1.25×基础缓冲` → `DOWNWIND_POLLUTION_RISK`；风向未知时对 `AIR_KINDS` 取 `max(基础缓冲, 1000 m=125 格)` 保守退界；风向与污染源清单为盲区时人工核验并留证。[工具: audit_city_systems.py]
- **给水—污水—垃圾耦合**：污水处理厂把处理后的水回补水网，同时把去除的污染物变成垃圾需垃圾清运覆盖；污水排放口/污水厂附近产生水/地面/空气污染，周边不划住宅/学校/医院；抽水站选址避免受污染地表水与受污染地下水（地面污染接触地下水会污染整个含水层）。[机制: cities2-kb pollution / service-buildings]
- **标准概念边界**：多水源/环网/调蓄冗余/应急备用水源为规划原则（GB 50282-2016 6.1.6、6.2.3–6.2.4、9.0.1）；现实用水指标、水质/管网/内涝水力、管道与厂站工程内容及雨污分流工程判据全部列入 §4，不作游戏判据。[标准参考]

### 3.3 垃圾规则

- **闭环链条**：垃圾产生 → 垃圾车收集 → 填埋/焚烧/回收/工业废物处理；焚烧发电但产空气/地面污染；填埋缓慢处理并产地面/空气污染；回收分拣产生可出售材料与收入；工业废物处理场降低全城工业地面污染；污水厂处理残渣进入垃圾链需垃圾清运承接。[机制: cities2-kb service-buildings / services]
- **处理能力与红线（T4）**：仅 `garbage.accumulationRate` 可直读；处理能力/积压/溢流 blind，必须查垃圾面板并标 `UNOBSERVABLE_MANUAL_CHECK`；若快照/工具提供积压或容量数据：`garbage_load_pct >95%` 触发 T1 前馈（`forecast_trends.py` T1_REDLINE_METRICS），80%/85%/95% 分级扩容/限载；`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 必须清零；溢流解除前不启用“高级工业污染治理”政策（该政策增加垃圾）。[工具: forecast_trends.py / audit_city_systems.py][机制: cities2-kb]
- **候选桥垃圾读数（对过表后）**：填埋余量不足 3 个月产量且已有处理设施时，按 `产生量/处理能力` 计负载并套用上面的 80%/85%/95% 分级和 `garbage_load_pct` 前馈；余量更多时按填埋判断，不登记负载。处理能力不足、填埋不到 1 个月且积压的楼达到全城 1%（至少 5 栋）为溢流 critical，没有大面积积压为 high。危废处理场只收工业垃圾，大面积积压时不计入处理能力。[工具: city_facts.py / record_metrics.py]
- **污染边界与选址（T4）**：回收/污水 `300 m=37.5 格`；焚烧/填埋 `1000 m=125 格`；距住宅/学校/医院不得越线；缓冲带只放绿地/道路/市政/停车；选址时另作标准参考（不是放行条件）：避开取水口与水源保护圈（§3.2）、按 09 采样水深认定的易淹地和矿产高丰度格，填埋场放在建成区外（GB 55012-2021 2.1.3；GB/T 50337-2018 6.3.1；GB 16889-2024 4.3）；岩溶、文物古迹区和设计洪水位游戏没有对应数据，不核；优先下风向是项目口径；风向未知保守退界同 §3.2。[工具: audit_city_systems.py][标准参考]
- **填埋场离城距离**：125 格只是脚本初筛线。规划时尽量做到距规划建成区：20 万人以上城市 5 km=625 格，20 万人以下 2 km=250 格，也不放在城市主要扩张方向和下一、二期用地上。地块放不下时按 125 格放行并记录取舍，落成后复测垃圾车收运。[标准参考: GB/T 50337-2018 6.3.2]
- **焚烧厂周边**：厂界外 300 m=37.5 格内不规划住宅、学校、医院、行政办公和科研，做绿化；优先紧邻现有垃圾设施成园布置，并留扩建地；不放在水源保护区。脚本 125 格更严，放行按脚本。[标准参考: 环办环评〔2018〕20号 第四、十三条（试行）；GB/T 50337-2018 6.2.1]
- **填埋场旧址再用**：填埋场清空拆除后，先看地面污染和地下水污染图层；热区没消退前只做绿地、道路或停车，不划住宅、学校、公园。消退程度没有阈值，人工核验留证。[标准参考: GB 16889-2024 8.8 再开发前先调查和评估风险]
- **覆盖面与可达性**：服务覆盖表 `garbage` 兜底半径 `1200 m=150 格`（`SCHOOL_RADIUS`，仅覆盖初筛，不是焚烧/填埋设计缓冲）；回收中心/焚烧/填埋实际覆盖以游戏垃圾覆盖图层与面板为准（旧稿 800 m 覆盖数字未经脚本/转换卡证据，不作硬阈值）；清运路线避开拥堵主干路，垃圾车不可达会造成积压与二次污染，联动 15/01 查瓶颈与道路等级。[工具: audit_city_systems.py / check_service_coverage.py][机制: cities2-kb]

### 3.4 邮政/电信/卫星规则

- **邮政三级网络**：信箱 → 邮局 → 分拣中心；按邮政覆盖图层核验片区并在缺口布置邮局或信箱，分拣中心靠近高速/货运站以减少长途邮车并提升覆盖；邮件累积/邮政不足使 `Mail` 因子为负，不得用警察替代；覆盖/分拣能力/信箱覆盖按面板与截图人工核验并标 `UNOBSERVABLE_MANUAL_CHECK`。[机制: cities2-kb post / services][工具: audit_city_systems.py]
- **电信覆盖**：高密度办公/商业区必须核查电信塔/网络覆盖与带宽（覆盖不足限制高密办公/商业与网络收益）；信号随距离衰减，优先在负荷中心布塔/服务器农场并升级带宽；住宅/工业区按需补覆盖；覆盖/带宽饱和度按 `info-views` 电信图层与面板人工核验并标盲区。[机制: cities2-kb service-buildings / services / info-views]
- **卫星上行站**：按供电与选址条件布置，城市级娱乐、电信和旅游加成查当前资产面板，但必须先满足高压环网/变电站电力冗余、远离噪声/污染缓冲；高建造/维护费须先过 06 财政评估；不能替代本地电信覆盖（本体无地面覆盖半径）。[机制: cities2-kb service-buildings][工具: audit_city_systems.py]
- **数据中心/服务器农场**：高带宽高耗电资产，靠近高压环网与变电站，接入前核对变电站负载 <85% 且不在 40 MW 低压瓶颈区，具备双回路/独立通道冗余；不得先建后补电。[机制: cities2-kb service-buildings][工具: audit_city_systems.py]
- **证据边界**：邮政和电信覆盖按游戏图层、站点面板和未服务需求判断。旧项目数值只留来源档案。

### 3.5 预算、服务费与维护费（OPEX）

- **服务费机制**：依照游戏当前电、水、垃圾服务费面板及 `cs2_get_fees` 的 `sliderRange` 进行小步调整。用相同观察周期比较用量、公司经营、福祉及预算影响。[机制: cities2-kb][工具: source_contract.py]
- **涨水费只用来争取时间**：美国城市居民水价涨 10%，用水短期约降 3%–4%，长期约降 6%，高收入户反应弱（Olmstead 2009 WRR，据 2008 年工作稿）。供水紧张时可小幅上调水费，但同时启动扩容；调价后冷却 2 个月，再按同一口径复测用水量、水费收入、福祉和公司效率，冷却期内不反复改价。水费是全市统一滑块，照顾不到低收入户；弹性不作游戏参数。[标准参考]
- **预算字段**：`budget` 给月收入/支出/分类；`service_budgets` 给服务 `budgetPercent`/`efficiencyPercent`/`estimatedUpkeep`/`buildings`（source_direct）；单列维护费无精确口径（blind `maintenance_cost_exact`），需看预算/服务预算面板。[机制: cities2-kb][工具: source_contract.py]
- **冗余成本纪律**：`finite` 模式下，水电、垃圾、变电站和卫星站等高维护费设施先核建造费、维护费与现金跑道。OPEX 比率使用同一期间的支出与收入，当前源码对齐预算使用月率。比率 >85% 或现金 <0 时按 06 复核高维护费项目与 T1 例外。`unlimited` 可先留站址、走廊或备用通道，按负荷投放资产。跨区购电、储能与互联优先于新增高耗能分区。[工具: audit_city_systems.py / forecast_trends.py][机制: T3 双轨纪律]

### 3.6 生命线异常先核供给、交付与接入

| 常见现象 | 最小区分证据 | 先做的动作以及后续选项 |
|---|---|---|
| 全城生产不低，局部仍停电 | 同时记录 `production / consumption / fulfilledConsumption`、进出口、电池当前充电与容量，并查停电片区低压线、变电站和外部线悬停的流量、容量及流向 | 若负荷集中在瓶颈后方，优先找可补接的替代连接；评估在瓶颈负荷侧增加接入的变电站与高压旁路。全图多片同时欠供才优先核可靠电源与进口余量 |
| 夜间/寒热时段重复欠供或长期靠进口 | 用同一时段的历史面板区分当前生产、本地装机、受天气影响的出力、电池电量和外部线路；电池容量不能代替当时存量 | 先减低风险非必要负荷和排查外联；长期结构方案比较非光电源、储能或独立外部通道，并由 06 核购电与维护费 |
| 缺水、污水倒灌或居民饮水致病 | 先看 `freshCapacity/freshConsumption` 与 `sewageCapacity/sewageConsumption`，再分别核进出口、设施是否得电、管网是否连通、取排水点和地表水流向。水深栅格不提供流向或水质 | 管网断点先修局部连通；供水够但污染则先隔离污水源、改取水点或用已独立核验的清洁备用源。有容量缺口才扩建。缺水期间先暂停新增工业、商业和高密分区，保住生活用水（供水条例第三十八条概念） |
| 垃圾积压或服务车不达 | `accumulationRate` 只证明市级产生速度；处理能力、储存量、现场溢流和服务车派送须查面板及道路通行 | 有处理余量但收运不足先处理线路和车队派送；处理/储存用尽再扩设施。联审 09 污染与 15 通行，先阻断新增污染来源 |

- 外部电力通过地图外联电力线交易，水/污水贸易需要管道连到地图边缘。按本机百科和 [Paradox：Electricity & Water](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/electricity-water) 核具体外联，独立记录进出口，不把外部服务有车驶入当作供电或供水通道。
- 工单后先核原欠供建筑、瓶颈或给排水告警，再在同一需求条件下复测已满足用量、贸易流、站端及源端证据。瞬时恢复只证明当期交付；涉及冬季或储能的承诺留到匹配天气与峰值再次取证。

## 4. 离线来源与适用边界

- 市政规范的冗余、源头隔离与连续供给原则转为本册的资产布局、面板和快照检查。工程设计指标、设备规格、论文模型与旧版资产表留在[市政标准阅读笔记](../standards/reading-notes/07-09-13-municipal-eco-safety.md)、[生态与能源研究笔记](../papers/reading-notes/07-ecology-climate-energy.md)、2026-12 新增的[市政标准笔记](../standards/reading-notes/2026-12-utilities.md)和[市政论文笔记](../papers/reading-notes/2026-12-utilities.md)及[转换卡](../standards/CS2_CONVERSION_MAP.md)。
- 给排水、垃圾与电力数值只使用脚本已知口径或当前面板实读。邮政与电信现场检查使用覆盖图层和设施面板，随版本变化的资产数值在游戏内核对。

## 5. 提案卡字段与跨局联动（05/09/10/11/13/15）

### 5.1 20 行提案卡最小字段（≤20 行标准提案卡）

- 模式与身份：`finite/unlimited`（未锁定先暂停）+ `save_id`/`run_id`/`synthetic`/`revision` + `audit_summary` 同 revision 声明。
- 电力：当前需求、已满足用量、当期生产和进出口分别列示；实测峰值/实测冬季峰值（无实测写 `UNOBSERVABLE_MANUAL_CHECK`）、`estimated_*` 仅标诊断、净装机（含光伏×0.75）与备用 %、变电站总容量/逐座负载 %、高压环网/40 MW 缺口、季节预警、污染缓冲越线。
- 给排水：`freshCapacity/freshConsumption`（含进出口）、`sewageCapacity/sewageConsumption`，`sewageExport` 单列与负载 %、水源/流向 blind 状态、取水口 500 m 红线与污水/回收 37.5 格缓冲、电力覆盖状态。
- 垃圾/邮政/电信：`garbage.accumulationRate`、处理能力/积压/溢流 blind 状态（人工面板结论 + 截图时间）、回收/焚烧/填埋缓冲越线、邮政/电信覆盖与带宽 blind 状态、卫星/数据中心电力前置条件。
- 扩容与联动：建议扩容地点/容量/分期、跨册联动（05/09/10/11/13/15）与审批项、健康/福祉归口（`HEALTH_DEFICIT`/`WELLBEING_DEFICIT`/`LOW_WELLBEING_CRIME_LINK`）。
- 结论：`health_ok`/阻断项/需人类市长 T0 审批项；仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全、同 revision 才可给施工放行语义。

### 5.2 跨局联动表

| 联动对象 | 触发条件 | 先查工具/字段 | 否决/动作 |
|---|---|---|---|
| 05 用地住房 | 新片区总规、提高密度、TIA 准入、0 人口 bootstrap | `find_buildable_zone.py`、`audit_city_systems.py`（`tia_admission`）、`check_service_coverage.py` | TIA 硬门禁：单次高密住宅 ≤2 完整街坊、新增人口 ≤现有人口 10%–15%（10% 警戒、15% 上限）、0 人口 bootstrap ≤1200、周边路口 v/c ≤0.85 或完成路口通畅核实，且**必须人工确认**（v/c 盲区标 `UNOBSERVABLE_MANUAL_CHECK`）；水电垃圾余量不足/冬季备用实测 <20%/变电站 >85%/水污垃圾 ≥85% 未扩容即否决，先水电后划区 |
| 09 生态韧性 | 污染源、取水口 500 m、垃圾积压、缓冲越线、高级工业污染治理政策、风向/污染层 | `audit_city_systems.py`、`find_buildable_zone.py`、`cs2_gridmap` | `WATER_INTAKE_CONTAMINATION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 或污染缓冲越线未清零即否决；高级工业污染治理先经本册核垃圾余量（政策增加垃圾）；风向/污染源 blind 人工核验 |
| 10 城市设计与政策 | 高级工业污染治理政策、税费/禁行组合、卫星上行站/数据中心/地标项目、高压走廊视觉 | `audit_city_systems.py`、`forecast_trends.py`、`run_audit.py --profile full` | 政策/冷却（调税/票价 2 月、新轨交/立交 3 月、小学/大学 6 月）内仅 T1 红线（停电/缺水/垃圾溢流）可 `T1_REDLINE_OVERRIDE`；卫星站/数据中心必须电力冗余前置并进 10 地标审批清单；走廊保持开敞不密植高大乔木 |
| 11 工业资源 | 新增大耗能工业/重工业/工业园区、工业废物处理 | `audit_city_systems.py`、`gridmaps` 污染、`source_contract.py` | 工业/重工业按 50/100 格缓冲、避开取水口 500 m 与水系上游；工业废物处理场降低工业地面污染需垃圾/电力支撑；高耗能工业先核 40 MW/变电站余量 |
| 13 公共安全 | 医院/消防/应急避难/关键生命线双通道 | `audit_road_hierarchy.py`、`audit_city_systems.py` | 关键生命线每片区 ≥2 条独立道路通道、割边/割点清零；重要用户电力冗余概念；消防覆盖 187.5 格归 13，消防工程数值不在本册 |
| 15 交通控制 | 道路改型/单行/禁行/公交专用道/拥堵治理；清运与工程车通行 | `audit_road_hierarchy.py`、`cs2_road_graph`、`traffic`、`vehicles` | 改路前按实际资产核水、污水、低压连接和 40 MW 项目检查：手改后递增 `revision` 全量重扫、旧产物作废；同时核专用道路的照明、线网与通行条件；垃圾车/服务车路线避开拥堵主干路；曲线仅有端点时标 `ENDPOINTS_ONLY/UNOBSERVABLE` 并人工截图复核 |

- **联动执行序**：05 定用地/密度/人口增量 → 07 核水电垃圾余量与扩容 → 09 核污染/红线 → 01 验道路/管位/生命线双通道 → 06 核现金流/OPEX → 主控汇总提交 T0 审批；任一否决项未清零不得派 `builder-ops`（另联动 01 路网、02 轨交、06 财政、08 公共服务、14 港口机场）。
- **跨册证据一致性**：07 输出的 `winter_peak_status`、`estimated_*`、`UNOBSERVABLE_MANUAL_CHECK` 必须原样带入 09/10/11/13 提案卡，不得改写成绿灯；所有工具输出同一 `save_id`/`run_id`/`synthetic`/`revision`。

## 6. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

- **冬峰核验**：取暖峰值与可用出力按同存档、同一冬季比较，项目目标为实测备用 ≥20%。将面板读数、单位、日期、范围和判定留在工单附件；当前快照无冬峰字段，不往原始快照补键。能证实供电不足时按 T1 停止，面板缺同口径数据时保留 `UNOBSERVABLE`。公式估算仅用于安排复测。[工具: audit_city_systems.py]
- **严禁把光伏铭牌当可靠容量** → 冬季阴天净装机不足、备用跌破 20% → 按工具压力情景 `非光 + 光伏×0.75` 重算，补非光电源/储能/跨区互联。[机制: cities2-kb v1.7][工具]
- **低压与变电站风险**：逐回路核证超过 40 MW 的负荷，按实际进线、变电站容量和环网安排分片降压。任何缺失的拓扑读数继续记录为人工待核。
- **严禁把同走廊双回线当独立备用** → 一处倒塔两回同停（Panteli 2015 EPSR §3.6）→ 关键负荷备用另走通道，拓扑（割点/割边）与运行（负载率/40 MW/备用）双视角人工复核。同一变电站的不同母线段为 GB/T 50293-2014 6.1.3 条文说明所认可，本项目仍从严改用不同变电站（项目口径）。[工具: audit_road_hierarchy.py]
- **严禁先划高密住宅/工业/数据中心再补水电与变电站** → 入住即缺服务、被迫在建成区重度施工、触发搬家潮 → 先核电力/给排水/垃圾/邮政余量，按 80/85/95 分级扩容达标后再派分区工单。[工具: audit_city_systems.py][机制: cities2-kb]
- **严禁垃圾积压/溢流时启用“高级工业污染治理”** → 政策抬高垃圾处理需求，余量被挤占触发二次污染红灯 → 先扩容垃圾处理与清运、解除 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 并留余量，再由 09/10 评估政策。[机制: cities2-kb][工具]
- **严禁取水口与污水厂同岸同向、或在取水口 500 m 内布工业/污水/垃圾/电厂** → `WATER_INTAKE_CONTAMINATION_RISK` 饮用水污染 → 查地形/流向，取水口置上游、排污口置下游；取水口 500 m（62.5 格）禁 `WATER_RISK_KINDS`；污水厂 37.5 格缓冲内不划住宅/学校/医院。[工具][人工接管]
- **严禁在污染羽流下游抽地下水或忽略受污染地表水** → 地面污染迅速污染整个含水层/抽入管网扩散 → 查 `gridmaps` 水/地面污染与 `terrain` 水体，抽水站远离工业/填埋/污水并置上游；污染源 blind 时人工核验，不宣称安全。[机制: cities2-kb pollution]
- **严禁用警察局替代邮政或用无字段宣称邮政/电信已绿色** → `Mail` 因子为负推高福祉缺口与犯罪风险，高密办公/商业与网络收益受限 → 按信箱→邮局→分拣中心补邮政、按覆盖图层/面板补电信塔与带宽，盲区标 `UNOBSERVABLE_MANUAL_CHECK`。[机制: cities2-kb][工具: audit_city_systems.py]
- **严禁卫星上行站/数据中心接入 40 MW 低压瓶颈区或单回路** → 高耗电叠加过载拉垮片区供电 → 靠近高压环网与变电站、双回路/独立通道、变电站负载 <85% 且备用充足后接入；卫星旅游加成让位于电力冗余。[机制: cities2-kb][工具]
- **严禁用加公园/商业/娱乐掩盖健康负分** → `HEALTH_DEFICIT` 仍在（污染/给排水问题持续）→ 先治污染源与给排水，再按需补医疗/休闲。[工具: audit_city_systems.py]
- **严禁把 `garbage` 1200 m 兜底覆盖当焚烧/填埋设计缓冲，或忽略垃圾清运干线拥堵** → 敏感建筑贴邻污染设施/垃圾积压 → 设计缓冲取回收 37.5 格、焚烧/填埋 125 格（T4），回收/污水同样 37.5 格；清运绕开拥堵主干路并查 `audit_road_hierarchy.py`；覆盖表 150 格仅初筛。[工具][机制: cities2-kb]
- **严禁人工改道路/管线/变电站/地形/政策后沿用旧 revision 的 audit/地图/spatial 结论，或用弦线判曲线噪声/缓冲** → 旧结论与实际错位误放行 → 递增 `revision` 全量重扫、旧产物作废；`ENDPOINTS_ONLY/UNOBSERVABLE` 必须人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`。[工具: source_contract.py][人工接管]
- **严禁把缺字段按 0/空白当正常，或把旧稿中缺少依据的邮政覆盖数字当硬阈值** → 掩盖供水/污水/垃圾/邮政/电信缺口或误判 → 输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/截图，补录实测后重跑；未固化数字仅作参考、不设阈值。[工具: source_contract.py]
- **严禁 `finite` 模式提前建高维护费冗余或无视服务费/维护费权衡** → 现金流击穿/服务费扭曲消费与效率 → 先算 CAPEX/OPEX 与预算面板，只建当期必要容量；`unlimited` 预留站址/走廊但不空转高维护费资产；服务费调整按面板影响评估。[机制: T3 双轨][工具: city_growth_check.py]

## 7. 冷启动 0–5000 人（开荒与人机接力）

- **前置**：先读 `logs/lessons-learned.md`、`logs/save-profile.json` 锁定 `finite`/`unlimited`（`detect_game_mode.py`），确认 `revision` 与既有 `audit_summary.json`；画像按 `save_id`+`synthetic` 持久可跨 revision 复用，但 current audit/地图/timeseries 必须同 revision，旧 revision 产物作废。[工具: detect_game_mode.py / run_audit.py]
- **选址与规模**：0–5000 人首轮开发优先 ≤6% 坡度核心平地（`terrain_grades.core_flat`），仅现有人口为 0 的高密住宅方案按 TIA bootstrap 固定上限 ≤1200 人核对，其余按 05 判定；按 ≥80% 规划、≥85% 施工、≥95% 立即投运滚动扩容，不一次铺满全部管网与站址。[工具: find_buildable_zone.py / audit_city_systems.py]
- **扩容预估用本城数据**：按分区类型记下一片区划长满前后 `electricity.consumption`、`freshConsumption`、`sewageConsumption` 的差值，同季节比较，再推算下一片要多少；没有样本就先小批开发。标准也按用地类别分别预测再用别的方法校核，但其指标值是现实城市数据，不搬进游戏。[标准参考: GB/T 50293-2014 4.2.3、4.3.3；GB 50282-2016 4.0.2]
- **电力先行**：首期以非光可靠电源为主，用光伏 ×0.75 做工具压力情景估算，预留 ≥20% 备用（工具 T4）；在总峰值接近 40 MW 前先落高压环网与第 2 座变电站并预留站址/进线走廊（40 MW/2 座/环网为 T4 规则）；冬季无实测峰值时提案卡保留 `UNOBSERVABLE_MANUAL_CHECK` 与人工面板复核项，不因人口少跳过；季节/温度触发提示每周期复查负载。[工具: audit_city_systems.py]
- **给排水先行**：抽水站取清洁地表水/地下水并置城区与排污口上游（地下水避开污染羽流下游），排污口置下游；至少 2 处独立取水点或等效外部购水（T4 冗余规则），多抽水站/水塔避免单点；取水口 500 m（62.5 格）红线、污水厂 300 m=37.5 格缓冲内不划住宅/学校/医院；流向 blind 人工查地形/面板/截图；水/污水设施同步保电力覆盖与冗余；起步先选污水排放口还是污水处理厂按预算与服务目标定（污水厂回补水网、残渣进入垃圾链需垃圾清运）。[工具: audit_city_systems.py / source_contract.py][人工接管]
- **环卫/邮政/电信同步**：首期落垃圾去向（填埋/回收/焚烧按预算与污染缓冲选型，焚烧/填埋距敏感 125 格、回收 37.5 格）、信箱 + 邮局，再按覆盖补分拣中心；监控 `garbage.accumulationRate`，处理能力/积压/溢流 blind 人工查垃圾面板；高密办公/商业区查电信覆盖与带宽（面板/覆盖图层人工核验）；卫星上行站/服务器农场只在电力双回路/环网与 06 财政到位后接入。[机制: cities2-kb][工具: source_contract.py]
- **道路/管线协同**：多数道路带低压电缆，跨水、高速和公交专用道路须逐资产核管线和低压连接；先路后楼、随路预埋；施工前查 `cs2_gridmap`（地下水/污染层）与 `cs2_terrain`（水体/标高）；关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区 2 条独立道路通道并预留跨河/跨铁路第二通道；管线冲突与复杂节点标 `[人工接管]`；`spatial_registry.json` 登记必须显式 `--z-layer`。[机制: cities2-kb roads；机制研究 §10.6][工具: spatial_registry.py][人工接管]
- **门禁 A（0–5000 人）**：已核实零人口、零需求点只豁免服务几何覆盖。缺可靠供电（既无实际供电也无外部供电）或给水、污水容量为零时，即使没有居民也触发生命线健康阻断，禁止据此派发首期自动施工。需要时由市长在游戏 UI 落实基础电、水、污水接入和必要配套，按新 revision 重采、重跑 full 审计并核其他门禁，再评估首批低密。 [工具: city_growth_check.py / check_service_coverage.py / run_audit.py][人工接管]
- **门禁 B（接近 40 MW 或负载 ≥80%）**：总峰值接近 40 MW 前落高压环网 + 第 2 座变电站与预留站址；水/污水/垃圾（已测得容量时）负载 ≥80% 启动扩容规划并冻结新增高耗能/高密分区，≥85% 先施工扩容，≥95% 立即投运/限载；实测冬季备用跌破 20% 暂停高耗能新分区并补非光电源/跨区购电/储能；实测变电站负载 >85% 先分流/新建变电站。[工具: audit_city_systems.py（40 MW/80-85-95%/20% 为 T4 工具阈值）]
- **门禁 C（人机接力）**：人类市长/操作者只需自然语言提出目标或手改设施，禁止要求其手写 `.py` 脚本名或技术参数；人类手改道路、管线、变电站、地形或政策前先存基准槽；手改后先同步 `save-profile` 的 revision 与身份字段并全量重扫，对比前后 KPI 与实测面板，恶化则按滚动基准槽回滚，不沿用旧图旧审计。[工具: run_audit.py / source_contract.py][人工接管]

## 8. 来源、复核与封板记录

- **标准与法规**（阅读程度按 `docs/standards/READING_LEDGER.json`，没读的章节不作依据）：
  - 有关章节全读：GB 50282-2016、GB 50318-2017、GB/T 50293-2014、GB/T 50337-2018、GB 51080-2015、GB 55026-2022、GB 55027-2022、GB 55012-2021、GB 55013-2021、GB 18485-2014、环办环评〔2018〕20号（试行）、供水条例（2025）、城镇排水与污水处理条例（2026 修订）、NREL/TP-6A20-65023。
  - 选读：GB/T 51327-2018、HJ 338-2018、GB 16889-2024、生态环境法典（2026，2026-08-15 起施行）、GB 50157-2013（仅用来划定排除范围）。
- **论文**：有关章节全读 Olmstead 2009、Tong 2021、Herrera 2016、Ruyle 2025；选读 Panteli 2015（论文 21，用到 §3.6 与 §4.2）、Rocchetta 2018（论文 43，用到摘要与结论）、Endreny 2025（论文 33）、Pace 2025（论文 58），后四篇只作概念。
- **笔记与转换卡**：`docs/standards/reading-notes/07-09-13-municipal-eco-safety.md`、`docs/standards/reading-notes/2026-12-utilities.md`、`docs/papers/reading-notes/07-ecology-climate-energy.md`、`docs/papers/reading-notes/2026-12-utilities.md`、`docs/standards/CS2_CONVERSION_MAP.md` §3.4。
- **CS2 机制证据**：`docs/research/cs2-traffic-mechanics.md` §10.6（普通道路水/污/40 MW 低压电缆；高速无 utility；桥不带水/污；独立 bus lane 照明升级输电 1.2.5）；`cities2-kb`：`cities2-docs:roads`（道路资产 40.0 MW 低压线、水污管）、`services`（水/污水/垃圾/邮政/电信/服务费）、`pollution`（污水/地下水/未清运垃圾/地面空气污染）、`service-buildings`（建筑表 v1.6：电厂/抽水站/水塔/污水厂/垃圾设施/邮政/电信/服务器农场/卫星上行站）、`post`、`info-views`、`notifications`、`climate`；`docs/research/cs2-simulation-inventory.md` 已归档（全系统库存与版本差异研究）。
- **脚本真值**：`scripts/audit_city_systems.py`（40 MW/变电站 85%/95%/90%、冬季实测与估算、光伏 ×0.75、季节提示、`POLLUTION_BUFFER`/`NOISE_BUFFER`/`WATER_RISK_KINDS`/`SCHOOL_RADIUS`（含 garbage 1200 m）、取水口 500 m、下风向 1.25×、风向未知 1000 m 保守、垃圾溢流）；`scripts/city_growth_check.py`（80/85/95 与容量 0 critical）；`scripts/forecast_trends.py`（`power_reserve_pct`/`water_reserve_pct` ≤20、`garbage_load_pct` ≥95、T1_REDLINE_METRICS）；`scripts/source_contract.py`（`winter_peak_solar_split`、`substation_loads_hv_ring_40mw`、`water_intake_sewage_flow`、`garbage_processing_backlog`、`downwind_weather_temperature`、`pollution_source_inventory`、`service_actual_coverage_capacity`、`maintenance_cost_exact`、`infrastructure_skeleton_flags` 等盲区项）；`scripts/check_service_coverage.py`（`RULES_M` 服务覆盖半径，不含垃圾；垃圾覆盖兜底在 `SCHOOL_RADIUS['garbage']`）。
- **复核与已知缺口记录**：
  1. **盲区人工证据**：冬季峰值、变电站负载/高压环网/40 MW、取水口/排污口与流向、垃圾处理能力/积压/溢流、邮政/电信覆盖率与带宽、风向/温度/污染源清单均无快照直读字段，必须附游戏面板/覆盖图层/截图 + 时间 + revision；禁止按 0/绿灯放行或据估算值判定。
  2. **邮政/电信旧数字**：旧稿的邮局 1000 m（125 格）、高密区每 2–3 km² 1 处、80% 扩容、高密办公/商业 ≥95%、住宅/工业 ≥85% 等缺少脚本字段/转换卡 T4 证据，当前仅作规划参考、不设 T4 脚本阈值，也不写入转换卡作为已证实标准口径；不得当硬阈值。
  3. **垃圾 800 m 回收覆盖**：旧稿 800 m=100 格覆盖未纳入脚本常量，当前以游戏垃圾覆盖图层与 `SCHOOL_RADIUS['garbage']=1200 m` 覆盖初筛为准，不作额外硬阈值。
  4. **资产表数值漂移**：cities2-kb 建筑表（v1.6）的无线电/电信塔/服务器农场范围与带宽、卫星上行站加成、电厂/垃圾设施产能与维护费随补丁/平衡可能变动，只作选型与面板核验线索，不写死为脚本阈值。
  5. **扫描件表格**：GB/T 50293-2014、GB 55026/55027/55012/55013 为扫描识别文本，表格数值没有逐一对图，本册不引用这些表内数值。
  6. **封板记录**：2026-12-20 的版本曾随 INDEX 封板，此后的修订须重新触发五维审计。
