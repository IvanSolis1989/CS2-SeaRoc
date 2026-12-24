# 06 经济与财政（economy-fiscal-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。2026-12-20 的封板记录适用于当时版本，本轮修订按 `AGENTS.md` §7 重新验收。
> 主责边界：本册负责预算、建设费和维护费、贷款、分类税率与服务费、线路票价的财政影响、公司经营、需求和就业。产业资源与供应链归 11，公园经营与旅游归 12，住房、租金和地价诊断归 05。现实地价税研究见 §6 的档案。
> 前置：先锁定 `finite`/`unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式画像按 `save_id`+`synthetic` 跨 revision 复用，`profile.revision` 仅记录最近一次确认；current 审计/地图/时序/决策必须同 revision，旧 revision 产物失效。 [工具: detect_game_mode.py][工具: run_audit.py]
> 定性标签：`[机制: cities2-kb]` 游戏真实机制；`[工具:T4]` 脚本/项目常量（不得冒充国标）；`[论文概念]` 仅核心思想/转换后概念，注明作者和年份；`[标准参考]` 法规与指南的做法或数值，只作复核线，不替换脚本常量；`[人工接管]` 人类市长或面板确认；`[规划纪律]` 项目双轨/分期规则。
> 标准原文与阅读证据：`docs/standards/sources.json`、`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/research/cs2-simulation-inventory.md`；论文阅读笔记见 `docs/papers/reading-notes/06-industry-tourism-economy.md`、`docs/papers/reading-notes/05-landuse-housing-commuting.md`、`docs/papers/reading-notes/04-transit-active-tod.md`，新增法规、指南和论文见两个 `reading-notes` 目录下的 `2026-12-economy-industry.md`。本册的告警和冻结阈值来自游戏机制或脚本 T4；法规与指南数值只标 `[标准参考]`。 [工具: source_contract.py]
> 版本依据：本机 Steam Build 26983845（1.7.0f1）本地百科、[1.7.0f1 更新公告](https://store.steampowered.com/news/app/949230/view/704412002724873322)和当前锁定 CS2MCP 源码。以下按免费更新与付费内容说明；当前存档未进行实机验收。

## 0. 核心思想

- **双轨财政（T3）**：`finite` 以正现金流、OPEX/CAPEX 可负担和税基可持续为先，现金储备、OPEX 与维护费红线优先于扩张；`unlimited` 解除国库破产拦截、走骨架先行，但**不解除** T0 人类审批、T1 生命线/污染红线、T2 已转换的国标规则与微观告警（高租金/地价失衡、进口依赖、失业/技能错配、公用容量、公交满载）。未锁定模式前不得给财政/分区结论。 [机制: cities2-kb][工具: detect_game_mode.py][工具: city_growth_check.py]
- **公共品与使用者付费**：公共服务由税基（住宅按工资、商业/工业/办公按利润）与使用者付费（电、水、医疗、垃圾、教育、道路停车、交通票价等）共同支撑；服务预算百分比影响效率与容量，不能靠击穿水/电/医疗/消防/垃圾最低预算换盈余。 [机制: cities2-kb][工具: run_audit.py]
- **地价和财政**：按 §5 对照同一片区的地价图层、租金告警与分区税收变化，市政资产项目同时核 OPEX 和居民供给。
- **财政可持续与税基多元**：1.1.5 起自动政府补贴移除，市政收入更依赖多元税基、服务费与就业。按项目口径，财政激励优先投交通可达性、供应链与教育等共享条件，不长期补贴低效产能，不依赖单一资源税基。中国制造业研究只说明投入品共享和知识溢出有利于集聚、地方保护不利于集聚，没有论证上述投向。贷款量力借还，用途见 §3.3。 [机制: cities2-kb v1.1.5][规划纪律][论文概念: Lu & Tao 2008 MPRA 工作稿][工具: city_growth_check.py]
- **交通干预预算**：道路扩容与轨交方案同步核当前公交班次、客流、票价、月度成本和通行表现。将收益与财政成本放在同一基线和复测期比较。

## 1. CS2 实际机制与字段

- **1.7 公园账**：免费更新在总预算和 Parks & Recreation 服务预算展示休闲收支。只有装有 Park Adventures 的存档可使用 Park District 票价、人员与养护预算。分区门票收入、维护费分别查 Park Fees 和 Park District Upkeep，分区维护成本与面积、地价相关。核具体园区要看 Manage Park 的 Economy 与 Statistics，并分开记录总预算月率和园区实读；锁定桥未承诺逐园区收支或访客字段。确认项目时以现金流、实际维护支出和客流复测为据。
- **生产和资源账**：`cs2_production.resources[]` 的 `balance=production−consumption` 反映资源供需差。`consumption` 包括公司投入、服务养护与终端消费。短缺用于定位供应疑点，不能直接当进口量、商家利润或场馆访客。自然资源图层和生产链面板分别核可开采资源位置与加工/消费依赖，产业决策交 11。

### 1.1 财政、税费、服务费、贷款、地图格与公司经济

| 模块 | 游戏内真实机制/字段 | 使用边界 |
|---|---|---|
| 预算与收支 | `cs2_budget` 返回 `totalIncome,totalExpenses,totalTaxIncome,balance,moneyDelta,income{},expenses{}`；`cs2_city_overview.money` 为现金余额 | 锁定桥源码说明收支按月率表示，按游戏时钟逐小时更新，费用为正数。OPEX、维护费和周跑道按 §3 计算。`moneyDelta` 单列，不能替代月结余。费用分类按有据项目汇总。 |
| CAPEX/OPEX | 建筑/道路/升级有一次性 `Cost` 与月度 `Upkeep`；服务预算 `cs2_service_budgets: services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`，可调 50%–150%，影响效率/车辆/容量与部分覆盖；地图格维护费（1.1.5）、外联服务进口费、贷款月利息、Park District upkeep（1.7 DLC）计入支出 | `service_budgets_state` 为 source_direct；source-aligned 严格拒绝旧字典形态（legacy 字典仅展示且 UNVERIFIED）；缺字段按契约阻断，不静默补 0。 [机制: cities2-kb v1.1.5/v1.7][工具: validate_snapshot_schema.py] |
| 税率 | 游戏财政税收页可调整住宅、商业、工业和办公四大类。展开可按住宅教育等级或适用的商业、工业、办公产品分类调整，以当前面板列出的类目为准。负税率由城市支出补贴。 | 锁定的 `cs2_get_taxes` 返回四大类的 `rate/effectiveRateSpan`、`allowedRange` 和 `stalenessWarning`，`cs2_set_tax` 写大类。`cs2_resource_tax` 另支持工业资源税率。面板和工具都没有按企业、规模或租金筛选的税率。 |
| 服务费 `cs2_get_fees` | 可收费：道路（停车）、电力、给水、医疗、垃圾、教育、交通票价（逐线设置）；返回 `fees{<resource>:{fee,estimatedMonthlyIncome,sliderRange{min,max,defaultValue}}}`；政策收费：区 `Roadside Parking Fee` ₡1–50、建筑 `Parking Fee` ₡1–50、城市 `Taxi Minimum Fare`；1.1.5 新增 `Import City Services`（外联派服务车，费用随人口规模计，默认关闭） | 具体默认费率/旧 Wiki 弹性随版本敏感，只查当前 `sliderRange` 与面板；服务费高低会影响消耗、公司效率与幸福度（方向性机制），不把旧弹性精确数值当硬阈值。 [机制: cities2-kb services/economy/policies v1.1.5][工具: source_contract.py] |
| 贷款 `cs2_get_loan` | `currentLoan.amount` 为本金，`dailyInterestRate` 和 `dailyPayment` 为日口径，`creditworthiness` 为当前额度。按本机 `loans` 百科，月度经常性费用是利息，本金须主动偿还 | 月利息成本直接核游戏贷款面板；贷款余额、日口径和月预算分别记录，未读到面板时保留 `UNOBSERVABLE_MANUAL_CHECK`，不直接把日值当月值。 |
| 地图格 `cs2_tiles_info` / `cs2_list_map_tiles` | 购相连地块需要钱与扩张许可。本地百科 `maptiles` 说明新增格的维护费取决于格价和已购数量。桥返回 `totalTiles,ownedTiles,availableToPurchase,upkeepEnabled,upkeepCostMultiplier`，格清单返回许可余额、资金和候选地块 | 补采格清单，确认当前设置、相邻性和购买后月支出。1.7.0f1 修复重开面板可购格消失的问题，旧界面症状不等同于许可不足。 |
| 土地/租金/建筑等级 | 地价沿道路扩散，受服务、可达性、污染、需求影响；Economy 2.0 移除虚拟房东：租客共担 upkeep，租金由地价、区划类型、建筑等级、地块面积与空间系数决定；付足 upkeep→建筑状况/等级上升，付不起→下降、弃置/坍塌；等级 1–5 提高容量/效率并提高维护/租金；高租金通知按收入而非现金 | 租金/住房/无家可归细则归 05；本册只取地价/租金对财政、公司成本与税基的影响。 [机制: cities2-kb Economy 2.0][05 分册] |
| 需求 `cs2_demand` | `residential{householdDemand,buildingDemand{lowDensity,mediumDensity,highDensity},factors}`、`commercial`、`industrial`、`office`、`storage`。需求反映家庭、就业、税收、企业、空置和服务等因素；本版调整了商业需求。 | 叠加 `cash_ok`、生命线及分期约束；先按 05 认定实际方案类型，再核适用的 TIA。 [机制: cities2-kb Zoning Demand + 补丁] |
| 公司与效率 | Commercial/Industrial/Office 由具名/品牌公司入驻；公司购买投入、付工资/租金/税、销售产出；本地销售利润高于出口（出口越远利润越低、市场会过饱和）；效率默认 100%，受员工幸福、员工数量、城市生产专门化、签名建筑加成、电价、水费、邮递、教育匹配、生病/受伤缺勤等影响；Company Profitability InfoView 仅可人工看平均利润 | MCP 无逐企业盈利/租金/投诉字段（`company_rent_profit_complaints` blind）；公司税按利润逐月征收，可按产品/资源类别差异化；生产链/进出口细则归 11。 [机制: cities2-kb Economy/Production][工具: source_contract.py] |
| 劳动力与工资 `cs2_labor` | `employed,unemploymentRate,homelessCitizens,homelessnessRate,jobs{total,free,totalByEducation,freeByEducation},ageStructure{children,teens,adults,seniors,totalCitizens}`；工资按教育等级分档；外联通勤工不在本市缴税、不入住、不列入人口/工作地信息；家庭儿童/养老/失业补助为游戏外部转移、不扣市政账 | 工资金额、补助金额与税率起征点为旧快照/版本敏感，不写成规则数值；缺失时 `UNOBSERVABLE_MANUAL_CHECK` 查劳动力/就业面板。 [机制: cities2-kb Citizens][工具: source_contract.py] |

### 1.2 数据分层、脚本 T4 与盲区速查

| 指标/字段 | 分类 | 口径与缺失处置 | 人工面板 |
|---|---|---|---|
| `budget_totals` / `tax_rates` / `service_budgets_state` / `map_tiles_and_money` / `loan_and_fees` / `production_resources` / `natural_resource_maps` | source_direct | 可直接采信，但须校验 schema、身份与时效（`stalenessWarning`） | — |
| `budget_expense_categories` | derived | 由 `expenses{}` 分类归并；只有总额时不能断言维护费最高项 | 预算/服务预算分类明细 |
| `maintenance_cost_exact` | blind | 快照无单列维护费保证；`maintenance_known=false` 时维护费比输出 `null`，标 `UNOBSERVABLE_MANUAL_CHECK`，严禁按 0 算绿；脚本仅按 `expenses` 键名含 maintenance/upkeep 汇总作代理 | 预算/服务预算面板费用分项 |
| `company_rent_profit_complaints` | blind | 无企业级租金负担/利润率/投诉；高租金/低利润集群须人工核验，代理输入仅用于预警。候选桥对过表后，由读数给出各行业亏损占比与高租金住宅占比 | 经济/企业面板（租金负担、利润率、投诉） |
| `import_dependence_exact_share` | blind | `production.importExport` 是仓储贸易净额；用 `production.resources` 的 `balance/consumption` 赤字代理只能作预警，不得当 source_direct 绿灯或对外宣称闭环达标。候选桥对过表后，进口占比与外部连接面板同一算法（需求减产量，市政按满额维护量计，可能偏高），只用于依赖预警 | 生产/进口资源面板 |
| `game_economy_mode_unlock_all` | blind | 无法判定 `finite`/`unlimited` → 禁止建设类派单与财政放行结论 | 选项/难度面板 |
| 关联盲区（跨册） | blind | `transit_daily_riders_capacity`、`leisure_venue_capacity_visitors`、`nonrenewable_remaining_depletion`、`building_occupancy_households`、`service_actual_coverage_capacity` 等仅可人工面板核验，不得按 0/正常填报 | 公交/旅游/资源/住房/服务面板 |

- 统一纪律：凡 blind 字段未取得实测值一律输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` + `manual_check_hint`；`run_audit.py` 存在未人工清理的 UNOBSERVABLE 阻断项时 `build_allowed=false`；人工清理只对当次 `save_id/run_id/synthetic/revision` 生效，换档、改地形或新 revision 必须重扫。 [工具: run_audit.py][人工接管]

## 2. 游戏指标与档案索引

| 复核问题 | 当前游戏证据 | 操作 |
|---|---|---|
| 财政与服务负担 | `budget`、`service_budgets`、税费与贷款面板 | 按相同周期核月收支和 OPEX，按 §3 核现金跑道 |
| 劳动力与税基变化 | `labor`、`demand`、`production` | 确认岗位、就业、生产与需求后决定税费和分区干预 |
| 公园、住房与商业 | 场馆面板、地价栅格、租金告警、Park District 的 Economy 与 Statistics（如已装 DLC） | 05/06/12 共同核经营支出与新增需求走向 |
| 购置地块与生产位置 | 购地图格面板、资源图层、生产链 | 预先确认许可、维护成本、资源供给和运力 |

旧文献的研究方法、对照和转换出处索引见 §6。

## 3. 预算 / CAPEX / OPEX / 贷款与双轨纪律

### 3.1 双轨纪律（T3）

- **模式锁定**：`/state` 无 `economy_mode/unlimited_money/unlock_all`，必须由 `detect_game_mode.py`/`logs/save-profile.json` 锁定；无法确认时输出 `UNOBSERVABLE_MANUAL_CHECK`，请人类市长查看游戏内『选项/难度』面板后 `--confirm finite|unlimited --save`；模式未知时不得给财政/分区放行结论、不得派建设类工单。 [工具: detect_game_mode.py][人工接管]
- **finite 国库与跑道**：默认现金储备为 **100,000**（`--reserve` 可调）。`money<0` → `CASH_NEGATIVE`（critical），停非必要 CAPEX 并核查现金缺口与支出。`money<reserve` → `CASH_RESERVE_LOW`（high），冻结高维护费新项目。月结余为负且现金为正时，源对齐预算采用 `weeks_to_bankruptcy = cash / |monthly balance| × 4.345`，两项审计的源对齐输入回退计算使用同一换算。`city_growth_check.py` 的 `weekly_balance` 为月结余 ÷ 4.345。旧版独立输入仍按周率解释，手抄月率须先转换为周率，或明确提供 `weeks_to_bankruptcy`。按未舍入跑道判档，报告显示值接近阈值时仍以实际值为准。跑道 **<4 周** 触发 `BANKRUPTCY_RISK`（critical），**4 至不足 8 周** 触发 `CASH_RUNWAY_LOW`（high）。[工具: source_contract.py / city_growth_check.py / audit_city_systems.py]
- **cash_ok 与扩张条件**：`cash_ok(money,reserve,runway,balance)` 要求 `money≥reserve`、`runway≥8`（若存在）、且当 `balance<0` 时 `money≥2×reserve`；只有 `cash_ok` 且无 utility critical 时，RCI 单项 ≥60 才可作“小批量分区”候选，先按实际方案判定 TIA 类型。高密住宅核街坊、人口与逐路口证据，地标、枢纽和商业加密核逐路口证据（v/c ≤0.85 或市长签字的路口通畅核实），其余普通方案记录 `NOT_APPLICABLE`。需求读数仅用于选候选。 [工具: city_growth_check.py][05 分册]
- **T1 民生例外**：现金低于红线或跑道 <8 周时只冻结高维护费项目；供水/供电/垃圾/医疗等 T1 生命线扩容不冻结，但须在提案卡写明例外依据；现金 <100,000 但供水负载 92% 时先保 T1 供水扩容、同时冻结地铁/地标/大学大医院等高维护费项目。 [工具: city_growth_check.py][机制: 本手册 T1]
- **储备先补后用（finite）**：有盈余时先把现金补到脚本储备线 100,000，再谈扩张。灾害、停电等突发支出先动用储备，不够再调整其他项目，并在提案卡写明理由。编支出预算时可按支出额另留 1%–3% 作预备额；游戏没有单列科目，只能人工记账，也不能替代储备线。 [标准参考: 预算法（2018）第四十条、第六十六条、第六十九条][工具: city_growth_check.py]
- **unlimited 骨架先行**：仅解除国库现金与 OPEX 破产拦截；`city_growth_check.py` 骨架清单为：外环/绕城高速 → 地下/高架主干（全立交立体主干） → 高压环网 + ≥2 处变电站 → 轨交骨架 → P+R 预埋；骨架字段属 `infrastructure_skeleton_flags` blind（source-aligned 的 `rail_skeleton` 亦按 unknown），须人工/面板确认，不得把“线路存在”当骨架完成。不得把骨架先行套用到 finite。 [工具: city_growth_check.py][工具: source_contract.py]
- **unlimited 仍保留的微观纪律**：T0 人类审批、T1 生命线/污染红线、T2 已转换的国标规则全部保留；高租金/地价失衡、进口依赖、失业≥10% 或技能错配、公用负载、公交满载 >90% 仍告警；政策工具限于按可核实类别评估税率、公交低票价/免票 + 加密班次、地价/租金税收调控（概念）、保障房供给（05），**禁止全城零税率或放弃服务预算绩效**。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **存档与 revision**：切换存档须重新匹配 `save_id`+`synthetic` 画像；同一 `save_id`+`synthetic` 的 `economy_mode` 跨 revision 复用，`profile.revision` 仅最近确认、不因与 summary revision 不同而阻断；current snapshot/audit_summary/map/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫并归档旧 revision 时序，旧 revision 产物作废不得接力。 [工具: run_audit.py][人工接管]

### 3.2 OPEX、维护费与服务预算红线

- **finite OPEX 警戒**：源对齐预算按同周期月支出 ÷ 月收入，使用未舍入的比例比较，报告显示值可四舍五入。`>70%` 观察，`>85%` 触发高警，限制新增高维护费设施；支出 >0 且超过收入时按净亏触发 critical 并冻结扩张性支出。收入为零且有支出时同时报净亏与比例不可计算。`cash<0` 时另停非必要 CAPEX 并查贷款、税率和服务预算。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **维护费警戒（维护费/收入）**：`>35%` 黄灯（`MAINTENANCE_RATIO_HIGH` medium / `FINITE_MAINTENANCE_HIGH` medium；新增项目必须先算 OPEX，优先低成本分期）；`>50%` 红灯（`MAINTENANCE_RATIO_CRITICAL` high；关停/精简低效高维护设施，避免 OPEX 反噬）。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **维护费口径边界**：`maintenance` 非数值或无 maintenance/upkeep 费用键时 `maintenance_known=false`、维护费比输出 `null`，必须标 `UNOBSERVABLE_MANUAL_CHECK` 并请人类查『预算/服务预算』面板费用分项，严禁按 0 算绿；仅拿到总额（balance/income/expenses）而无费用分类时不能断言“哪项维护费最高”。 [工具: city_growth_check.py][工具: source_contract.py][人工接管]
- **服务预算绩效**：读 `cs2_service_budgets.services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`，优先处理“预算高、效率低、建筑分散”的服务；削减/精简不得击穿水/电/医疗/消防/垃圾清运最低服务预算；先砍/并低效与空置重复设施（重叠公交线路、空置高 OPEX 场馆），不得为凑盈余牺牲 T1。 [工具: run_audit.py][工具: source_contract.py]
- **市政余量联动**：水/电/污水/垃圾负载 ≥80% 规划扩容、≥85% 高优先、≥95% 或已提供的容量 ≤0 为 `utility critical`；utility critical 时冻结新增住宅/工业分区（07 主责）。 [工具: city_growth_check.py][07 分册]
- **轨交财政复核**：地铁、电车等高维护费方案按已解锁资产、当前走廊客流与换乘需求、建造费、维护费和 finite 现金跑道判断。当前证据不足时先保留站址或扩容既有服务，并复测后再选型。轨交适用的 T0 审批与 TIA 准入按 02/05。[工具: city_growth_check.py][02/05 分册]
- **预算不可观测**：桥接离线、预算字段缺失或 `service_budgets` 非 source-aligned 数组时，不得用旧快照推算当前 OPEX；保持 `UNOBSERVABLE_MANUAL_CHECK` 并冻结高维护费新项目。 [工具: run_audit.py][人工接管]

### 3.3 CAPEX、贷款与地图格

- **先算 OPEX 再谈 CAPEX**：维护费/收入 >35% 时，新增设施先算 OPEX 并分期，>50% 先精简低效设施再谈新增（§3.2）；优先诊所/小学/小游园/中型公用设施，避免早期大医院/大体育场/地标（08/07/12 主责）；大型地标/体育场/机场/港口/新片区属 T0，须先出 2 个备选方案、基准槽/回滚槽，人类市长批准后才可出施工单。 [工具: city_growth_check.py][人工接管]
- **贷款**：借款额度随里程碑变化，月利息持续计入支出。贷款本金维持至主动归还，借款与归还本金按一次性资金变化记录。用 `cs2_get_loan` 核日口径与本金，用贷款面板核实际月利息与可借额度，按同一月率计入扩张评估。现金低于储备或跑道不足 8 周时按项目纪律冻结以借款支撑的高维护费项目。
- **借款用途与归还计划**：借款只用于建设，不用来填月结余亏空。提案卡写清建什么、每月利息由哪项经常性收入承担、本金何时用哪笔钱归还；游戏每月只收利息，本金不会自动归还。月结余为负时先治经常性亏损，T1 生命线例外按 §3.1。 [标准参考: 预算法（2018）第三十五条、第四十八条（七）][机制: cities2-kb loans]
- **借款投向次序**：先保证已开工的分期完工，再投供排水、电网、垃圾处理、货运枢纽等能收费或能扩大税基的设施。地标、雕塑、景观亮化和主题公园用盈余建，不借钱建。学校、医院不在原文禁止清单内，但仍要过 §3.2 的 OPEX 门槛。游戏不限制贷款用途，这是项目纪律。 [标准参考: 国办发〔2024〕52号 一（一）、四（九）、附件1][规划纪律]
- **借款上限复核**：借款后月利息超过月收入的 15% 时，提案卡单列提醒，由市长决定是否加借。原文的 15% 是还本付息占净收入的比例，游戏里只有利息，同样的数值更宽松，低于 15% 不等于安全，仍按现金跑道和 OPEX 判断。 [标准参考: World Bank 88878（2014）Table 7.6][工具: city_growth_check.py]
- **造价偏差重新报批**：要换址，或明显改变规模和内容时，先重新报批再施工。实际造价比批准的估算高出 10% 以上时，先报告市长，说明原因和资金来源，由市长决定继续、缩减还是重新报批。T1 生命线抢修可以边报告边施工。工具没有返回造价时，用资产面板单价估算并注明。原文的 10% 比较的是初步设计概算与可研估算，这里借作复核线。 [标准参考: 国务院令第712号 第十二条、第十三条（四）、第二十一条、第二十三条][规划纪律]
- **按全寿命费用比选**：同类设施比较“建造费 + 月维护费 × 预计使用月数”，不只看建造费。累计维护费很快超过建造费的设施，先审长期负担。维护费随服务预算变化，用面板当期值。原书华盛顿特区样例中，50 年运维费为重置成本的 338%–1,117%，只说明量级。 [标准参考: World Bank 88878（2014）Table 6.8]
- **地图格维护费（Tile Upkeep）**：购买前用地图格面板核相连地块、资金、扩张许可和维护成本，按本地 `upkeepEnabled/upkeepCostMultiplier` 与同周期预算评估。资源型开拓由 11 对照自然资源图层与生产链，结合已明确的开发和运输时序购地。项目财政门槛按 §3.2。
- **开新片区前先看存量**：购地或开下一期前，由 `snapshot-analyst` 用 `cs2_zoning` 的 `x/z/radius` 查上一期范围内的 `occupied/empty`；快照里的 `zoning.byZone` 和 `labor` 是全城合计，只作背景，不能当作片区数。上一期大部分空格还没长成建筑，或全城人口和岗位没有跟上，就不开下一期；工业区按 11 册 §3.3 的 50% 占用复核线。地价上涨不能单独证明新区成功：17 个国家级新区（2007–2020 年地块出让数据）的地价溢价集中在商住用地，土地开发超过实际需求时出现与资本、人口的错配，多见于区位弱、经济基础差、政府干预强的地区。 [论文概念: 曹友斌、郭峰 2025 中国工业经济][规划纪律][工具: cs2_zoning]
- **预算与服务费/补贴边界**：服务预算百分比与税费/服务费调整必须留痕；存在 `stalenessWarning` 的税率/费用快照不得用于新提案；任何超出现有机制的“自动政府补贴/财政转移支付”不得写进方案。 [工具: source_contract.py]

### 3.4 每期财政复核顺序（操作速查）

1. 身份与模式：核对 `save_id/run_id/synthetic/revision`、模式画像与 `profile.revision` 政策；模式未知先暂停。 [工具: run_audit.py][人工接管]
2. 现金流：记录 `money`、月收入、月支出、月结余、维护费、贷款月利息；按 `budget` 月率计算 OPEX% 与维护费%，对无正收入的支出保留金额和净亏状态，比例留空；另算周跑道并按 §3.2 标黄/红。 [工具: city_growth_check.py][工具: audit_city_systems.py]
3. 服务预算绩效：查 `budgetPercent/efficiencyPercent/estimatedUpkeep/buildings`，优先处理高预算低效率，削减不得击穿 T1。 [工具: source_contract.py]
4. 税率与服务费核对：查 `cs2_get_taxes` 的 `allowedRange/stalenessWarning` 与 `cs2_get_fees` 的 `sliderRange`，越界/过期先人工复核面板。 [工具: source_contract.py]
5. 市政余量与土地：查水/电/污水/垃圾负载、地图格 `ownedTiles/permitsRemaining/upkeepEnabled/upkeepCostMultiplier` 与已购未开发时序。 [工具: city_growth_check.py][工具: cs2_tiles_info]
6. 公司/就业与需求：区分 source_direct 与盲区，查失业、技能错配、高租金/低利润企业（缺实测则人工面板），先记录风险并核实类别及净财政影响，再判断是否提出分类税率方案。 [工具: audit_city_systems.py][人工接管]
7. 冷却与时序：把调税/票价、轨交/立交、学校等干预写入 `timeseries.jsonl` 的 `interventions` 并记录基准槽；按 `forecast_trends.py` 判 `IN_COOLDOWN`/T1 覆盖。扩张或调税后，用同口径月率逐项比对预计值与实际值，偏差超过 ±10% 的项目写明原因再推进下一期；冷却期内只记录，不反向调整。 [工具: forecast_trends.py][标准参考: World Bank 88878（2014）第5章 Variance Analysis]
8. 提案卡：按 §7 输出 ≤20 行提案卡，必附模式、UNOBSERVABLE 清单、人工审批项与基准/回滚槽。 [工具: render_dashboard.py]

## 4. 税费 / 服务费 / 补贴 / 票价、冷却与公司经济

- **税率可改范围**：大类及游戏面板列出的教育等级/产品类适用于该分类全部符合对象。自动化仅按 §1.1 列出的已确认能力执行。工业资源工具处理工业资源类税率，其他面板细类需要人工复核和操作。
- **税率方案核对**：受高租金冲击的小企业、低利润集群和失业是查因线索。先核租金、需求、岗位、供应与可达性，按症结转 05/11 处理。若提出分类税率方案，须写明调整入口、完整受影响分类与当前税率，说明该类所有符合对象都受影响，列出预计净财政影响和估算依据。上线前由人类核对游戏税收面板的类目、量程与收支预览，并走工单审批。没有这些证据时只报告风险。
- **企业税分两类估算**：外销为主、容易搬迁、用工多的行业，比主要做本地生意的商业更容易因加税流失场所和岗位，两类分开估算、分开调整。每次小步调，冷却期满再看就业和税收；大幅调税的影响约一半在当年出现、其余在次年，不按调税当月读数下结论。游戏的外部城市不参与税率竞争，这里只取方向，不套用论文弹性。 [论文概念: Giroud & Rauh 2019 JPE，2017 年工作稿，美国 1977–2011 年跨州企业][工具: forecast_trends.py]
- **调高住宅高教育档税率**：把居民迁出列为观察项，先改善服务、环境和岗位再动高档税率，并按同一教育等级复测入住和税收。欧美综述中，反应强的是高收入者、发明家等特定人群和外来人口，本地居民小得多，普通人群还缺系统证据。游戏按教育等级分档，不按收入分档，只能近似对应。 [论文概念: Kleven 等 2020 JEP 接受稿][机制: cities2-kb taxation]
- **1.1.5 补贴口径**：自动“政府补贴”已随 Economy 2.0 移除，不得再写为当前兜底机制；现存支持手段是适用类别的负税率与预算内服务/线路投入。 [机制: cities2-kb v1.1.5]
- **服务费使用**：电/水/医疗/垃圾/教育等服务费按 `cs2_get_fees` 已返回项目查看 `sliderRange` 与 `estimatedMonthlyIncome`，停车费看对应政策面板，票价查线路面板。调整前核服务容量、公司效率和财政影响；不能靠把服务费拉满或削减水/电/医疗/消防/垃圾最低预算来凑盈余；先精简低效重复设施与空置高 OPEX 资产，再评估收费与预算百分比（预算 50%–150% 影响效率/容量）。 [机制: cities2-kb services/economy][工具: source_contract.py]
- **供水亏损先看产能利用**：实际供水量低于产能的 65% 时，先查是否设施超建，比较停用多余设施、下调服务预算和调水费三种做法；停用前保留备用水源和增长余量。达到 65% 仍亏，再评估水费。65% 是国内核定水价的折算线，不改变 07 册的 80%/85%/95% 扩容线。 [标准参考: 国家发展改革委、住房城乡建设部令第46号（2021）第十一条]
- **线路票价与公交补贴**：按线路面板逐线降价或设为免费，逐线核可用选项和收支；本版可用票价动作按线路执行，换乘优惠与联票无原生可配置项。`finite` 低票价或免票须以财政可承受为前提（`money<reserve`/跑道 <8 周冻结高维护费新增；周跑道 <4 周脚本 `BANKRUPTCY_RISK` 直接阻断 `build_toll_free_transit`，不得新增免费线路；`OPEX/收入 >85%` 停止新增高维护费设施）；`unlimited` 可低票价/零票价，但满载 >90% 必须先加车/扩站，低票价不是无限运能；冷门接驳线仅按 02/既有 T4 口径处理。 [工具: city_growth_check.py][02 分册]
- **D-T 联审概念**：新增/扩建道路容量、立交或轨道时，01/02/06 必须把道路扩容与公交服务、票价、补贴、预算作为一个干预包评估；禁止“公路扩容后公交客流下降就顺势减车/提价保盈亏”的反射操作；若扩容后小汽车拥堵（`traffic`）未改善且公交使用/服务双降，判 D-T 式反噬风险，优先回滚道路方案或补公交运力、补贴与路权。两篇论文都是单走廊理论模型：要求收支平衡的公交运营者会出现反噬，追求利润的运营者会主动改善服务，反噬不出现；补贴给运营者或给乘客都可以，政府出资时要超过公交的固定成本（含设施建设、车辆和固定维护）才有效。CS2 不作这项计算，也不模拟时变路桥收费专款。 [论文概念: Zhang 2014 TR-A；Wang 2017 TR-A，均为作者接受稿][01/02 分册]
- **冷却与防震荡（`forecast_trends.py`）**：干预事件写入时序 `interventions`（或 `--timeseries` 每行含 `interventions`）；冷却窗口：`tax_fare` **2 月**（冻结影响域 `cash/land_value_index/high_rent_pct`）、`transit_grade` **3 月**（`land_value_index/high_rent_pct`）、`school` **6 月**（`elementary_saturation_pct`）；冷却期内受影响指标输出 `status:"IN_COOLDOWN"`、`rollback_blocked=true`，禁止因短期阵痛反向微调；`cooldown_months` 可覆盖默认窗口。 [工具: forecast_trends.py]
- **前馈击穿阈值（T4 默认）**：`land_value_index ≥150`、`high_rent_pct ≥35`、`cash ≤0`、`elementary_saturation_pct ≥100`、`power_reserve_pct/water_reserve_pct ≤20`、`garbage_load_pct ≥95`；预测到击穿进入前馈清单。T1 存亡红线（`power_reserve_pct/water_reserve_pct/electricity_reserve_pct/cash/garbage_load_pct/garbage_overflow_pct/pollution_index/air_pollution/water_pollution/ground_pollution/noise_pollution`）击穿时输出 `T1_REDLINE_OVERRIDE` 立即处置，优先于冷却限制。 [工具: forecast_trends.py]
- **公司经济与就业信号**：公司效率受员工幸福/数量、电价、水费、邮递、教育匹配、签名建筑等影响，故服务费与市政可靠性也是营商环境；本地销售优先、出口利润随距离衰减（细节归 11）；`company_rent_profit_complaints` 为 blind，不得编造企业利润/租金精确值。 [机制: cities2-kb Economy][工具: source_contract.py]
- **高租金/低利润集群与失业 T4**：`audit_city_systems.py` 对单企业按租金负担 ≥40% 或利润率 ≤0 计入风险，同片区 ≥3 家为 `high`、否则 `medium`，只输出最严重前 4 个片区（`company_rent_profit_complaints` 缺失时只能基于人工/代理输入预警）；`city_growth_check.py` 另以 `rent_burden_pct`/`high_rent_pct ≥35%` 或高租金投诉 ≥5 判 `MICRO_HIGH_RENT_RISK`；两套输入口径分别保留、不得混改阈值。失业率 ≥10% 或 `education_mismatch=true` → 高优先级，先查教育/技能匹配（08）并匹配岗位结构；高学历不足先补中学/大学与技能链路，不得先堆高端办公再补教育。 [工具: audit_city_systems.py][工具: city_growth_check.py][08 分册]
- **需求与税收/就业联动**：1.7.0f1 修正大城市家庭购买结构造成的商业需求下滑，商店更均匀分摊客源，线上购物在大城的性能也有调整。补丁为可放置的非签名建筑增加承载公司的支持，具体资产按面板核查，商业休闲场所仍受库存和当前来客影响。核商业时单看 `demand.commercial` 不足以判定商铺盈利。将需求、商业休闲图层、商家库存、生产平衡及岗位数据按同一时段比较。[1.7.0f1 免费更新](https://store.steampowered.com/news/app/949230/view/704412002724873322)
- **空缺多时先补人，再谈税**：`labor.jobs.free` 多于失业人数加在途劳动力时，产业、商业、办公只修路不划区（账本按 05 §3.5；项目口径，待市长确认）。刚开业又缺员的亏损，先补住宅再复测，不急着调税。缺员还会压低水泵和电厂出力；就业下降时失业率可能读 0，不单看它。 [实测: 特拉普，2026-12，桥 0.9.0-searoc.5，单城样本：工业空缺 707 时 34 家亏 25 家，住宅住满后亏损 0；另一阶段空缺 538，商业亏损由 5/28 变为 34/54，同期新店多，缺员只是推断原因之一]

总规里要随分期改的税费预算写 `settings[]`：`id`、`phase`、`kind`、`key`、`value`、`reason`，随方案批准。

| `kind` | `key` | `value` |
|---|---|---|
| `tax` | `Residential`、`Commercial`、`Industrial`、`Office` | 快照允许范围内的整数税率 |
| `resource_tax` | `production` 里的资源名 | 整数税率 |
| `budget` | 服务名 | 50–150 |
| `fee` | `fees` 里的收费项 | 非负数 |

- 现装桥没有总税率接口。改四类税率会平移该类资源税，需要保留的资源税在同一期重写。商业、办公类资源税是否生效未实机验证。
- 收费上限读不到，桥也不钳制：对着经济面板核对。超过现值或前一期目标 5 倍按写错拦下（初值，待市长确认）；现值为 0 的项没有这道拦截。
- 贷款不写进方案，每次由市长单独定。同一项多期都写时，以最后一期为准。

### 4.1 财政与企业问题的诊断顺序

1. **先确认现金压力的来源**。用同存档、同 revision 的 `city_overview.money` 和同一游戏月率的收入、支出、余额与分项。现金下降而月率仍盈余时，先对齐建设、购地图格、偿还本金或借款等一次性变动的时点。经常亏损则定位税基下降、服务/进口支出上升、贷款利息或 DLC 公园净支出，分别报周跑道与必要服务成本。每期分两行报：经常性结余（税费收入减服务、维护和利息）和一次性变动（借款、里程碑奖励、建造、购地）。经常性结余为负时，现金上涨不算好转；先压低效支出，再评估加税。 [标准参考: World Bank 88878（2014）第5章、Box 4.21]
2. **把税基、税率和经营条件分开**。工业生产和销售受投入物资、运输距离及员工匹配影响；商业还要查现有客源和库存。`production.resources[]` 用 `balance` 找供需缺口，并看 `tradable`、`importExport` 与 `stored`，缺量时保留贸易未知。岗位总空缺与分教育等级的空缺同时高时，不能仅凭总体失业低推断技能充足。住宅高租金通知首先反映收入负担，不能从地价格网直接反推出企业租金或利润。[Paradox：Economy & Production](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/economy-production) · [Economy 2.0](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/dev-diary-economy-part-two)
3. **先对可逆动作做对照**。有欠供、堵车或明示库存短缺，且分类税率未明显变化，先与 07/04/11 修服务或供应条件。某类费率改变后同类别的净收支和就业都恶化，核面板量程与整类暴露，再评审单一小步税率候选。一次性现金下跌而经常盈余的场景先查付款时点和储备，不因余额一项调高税。
4. **验收时点**。动作后先确认目标类别与实际税率/服务费，记录产生一次性支出的项目和回执；在同口径预算更新后复核实收、月结余、维护费与周跑道。税率/票价干预按本册与脚本冷却，仅在对应观察周期内检查就业、需求、企业告警与相关服务负荷，后置长期结构调整。分项或面板缺证时列待核与阻断范围。

## 5. 地价、租金与财政联动（05/11/12）

- 使用地价栅格、租金告警、住宅供应和无家可归数据核对财政措施对片区的影响。地价、租金报表与实际出现的企业成本或居民缴款分开记录；当前合同无独立土地税、短租税或企业租金利润明细。
- 1.7.0f1 修复土地价值图层里平均地价与地图不一致的问题。复测使用同版本、同片区和同单位，城市平均值与片区网格值分开比较。
- 公园或旅游项目扩建时，由 05 核住宅供给与高租金受体，由 12 核游客、酒店和分区运营，由 06 核城市预算与财政负担。现实 LVT/ELVT 模型与旅游购房研究回查 §6 和转换卡。

## 6. 离线来源与适用边界

- 实际可用的财政证据是游戏预算、税费、贷款、企业经营面板及当前审计摘要。LVT/ELVT、产业集聚、旅游住房、企业税和公交财政研究只用于提出假设、选择复测指标。财政法规和指南提供流程与复核线，不改变脚本判定。
- 原始税率、模型系数、弹性、回归样本及不同版本的面板数值保存在 [论文阅读笔记](../papers/reading-notes/06-industry-tourism-economy.md)、[2026-12 论文笔记](../papers/reading-notes/2026-12-economy-industry.md)、[2026-12 法规笔记](../standards/reading-notes/2026-12-economy-industry.md) 和 [转换卡](../standards/CS2_CONVERSION_MAP.md)。实操只使用当前工具量程、预算实读和游戏面板。

## 7. 提案卡字段与跨局联动

### 7.1 06 提案卡字段（≤20 行）

- `[依据]` 本分册条款与工具脚本（含 identity：`save_id`/`run_id`/`synthetic`/`revision`）；引用摘要与脚本输出，不粘贴原始大 JSON。 [工具: run_audit.py]
- `[模式]` 当前模式（`finite`/`unlimited`）与来源（`logs/save-profile.json`/人工确认）；未锁定标 `UNOBSERVABLE_MANUAL_CHECK` 不出财政建议。 [工具: detect_game_mode.py]
- `[财政诊断]` `money`、月收入/支出/结余、OPEX%、维护费%（注明 `maintenance_known`/blind）、周跑道、贷款本金、日利息与额度（`dailyPayment`/`creditworthiness`）、游戏面板月利息（缺失标 `UNOBSERVABLE_MANUAL_CHECK`）、服务预算高预算低效率项、地图格 `ownedTiles/permitsRemaining/upkeepEnabled`；经常性结余与一次性变动分两行。拟借款时另列用途、利息来源、还本时点和月利息占月收入比例。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- `[税费/费用]` 当前税率、`allowedRange`/`stalenessWarning`、拟调整入口、完整受影响类别、净财政估算、数据时点及人工复核状态。高租金、企业利润或失业作为观测线索单独记录。服务费如属提案范围，另列当前面板及 `sliderRange`。
- `[补贴/票价]` 负税率/服务预算/线路票价与频次方案；是否涉及 D-T 联审（道路扩容与公交服务/票价/补贴/预算同包）；是否属 2 月冷却范围。 [论文概念: Zhang 2014; Wang 2017][工具: forecast_trends.py]
- `[冷却与回滚]` 拟写入 `timeseries.interventions` 的类型/月份、基准槽与回滚槽、受影响指标（`cash`/`land_value_index`/`high_rent_pct`/`elementary_saturation_pct`）与复测时点。 [工具: forecast_trends.py]
- `[冲突仲裁]` 冲突 T 级（T0–T5 裁决依据）与受影响分册；`[风险/审批]` T0 人类审批项、`[人工接管]` 项、`UNOBSERVABLE_MANUAL_CHECK` 项与面板读数/截图留存；未批不出施工单。 [人工接管]
- `[施工/回执]` 批复后仅由主控派 `builder-ops` 持 `work-order.lock` 施工；回执 ≤15 行含 `wo_id`、`revision`、实际税率/预算/费用/票价或购格动作、现金/OPEX/服务预算变化、失败/熔断与已更新 `logs/city-log.md`/`logs/spatial-registry.json`；主控复测，不把提案目标当交付。 [工具: work_order_lock.py][人工接管]

### 7.2 跨局联动（命中触发才唤醒；只传稀疏摘要与缺口状态）

| 联动局 | 触发条件（06 侧） | 06 输出/联审要求 | 溯源 |
|---|---|---|---|
| 01 路网 | 新增/改线主干路、外环高速、立交，或提出道路扩容影响公交客流/地价 | 先交财政余量、OPEX 与公交补贴/票价/预算同包评估（D-T 概念）；01 做路网容量/交通体检/TIA，v/c 盲区标 UNOBSERVABLE 人工查道路面板；扩容后复测 `traffic` 与公交使用/服务，恶化则回滚或补运力 | [论文概念: Zhang 2014; Wang 2017][工具: city_growth_check.py][人工接管] |
| 02 轨交/公交 | 票价调整、零票价/低票价、补贴、满载 >90%、冷门线缩编、新地铁/轻轨/有轨预算 | 移交票价/补贴方案与 OPEX 影响；`finite` 轨道纪律按 02 §4.2（客流与候车证据、OPEX 和现金，没有人口门槛），`OPEX/收入 >85%` 不新建地铁/有轨；调票价 2 月、新轨交 3 月冷却；低票价/免票须同步加车扩站，低票价不当无限运能 | [工具: forecast_trends.py][02 分册] |
| 04 货运/港口陆侧 | 进口依赖 >50%/>75%、资源枯竭后重构货运走廊、仓储/货运铁路/货运站投资 | 06 交进口依赖风险（精确或代理状态）、财政补贴/税基影响与货运走廊预算；货运路由/重卡禁行/站场选址由 04 与 11 主导；外部运价梯度/仓储细节归 04/11，不写成精确费率阈值 | [工具: audit_city_systems.py][11/04 分册] |
| 05 用地/住房 | 高租金/地价预警、`HIGH_RENT_LOW_PROFIT_CLUSTER`、无家可归上升、拟调土地/住房相关税费或补贴 | 05 主责住房供给/小地块/地价与租金监测/TIA；06 提供允许范围内税率/服务费/补贴组合与冷却提醒；分类税率方案先核对受影响类别及净财政影响；政策后复测 `land_value_index`/`high_rent_pct`/无家可归 | [论文概念: Walker 2024 Land 模拟模型][规划纪律][工具: forecast_trends.py][05 分册] |
| 07 市政生命线 | 水/电/污水/垃圾负载 80%/85%/95%、utility critical、拟调电/水/垃圾服务费或服务预算 | 07 主责容量与 T1；06 核 OPEX/服务预算与费用 `sliderRange`；utility critical 时冻结新增住宅/工业分区；T1 民生扩容不因现金红线冻结；不得削减水/电/医疗/消防/垃圾最低服务预算凑盈余 | [工具: city_growth_check.py][07 分册] |
| 08 教育/医疗/福祉 | 拟调教育/医疗/福祉预算、学校干预、办公需求与高学历不足、失业/技能错配、无家可归福利兜底 | 08 主责教育/医疗/福祉容量与覆盖；06 核 OPEX 与服务预算绩效（不替 08 判学位绿灯）；学校干预 6 月冷却（`elementary_saturation_pct`）；高学历不足先补教育链路再扩办公 | [工具: forecast_trends.py][08 分册] |
| 09 生态/污染 | 拟上高污染产业/高级工业污染治理、生态价值保护/修复补贴、污染 T1 红线 | 09 主责污染/生态/噪声缓冲；高级工业污染治理须先核垃圾处理余量（07/11）；06 只核财政成本与生态价值概念（ELVT 不作税率公式）；污染 T1 指标出 `T1_REDLINE_OVERRIDE` 立即处置 | [机制: cities2-kb Policies][论文概念: ELVT 2024][09 分册] |
| 10 设计/政策/大项目 | `gridmaps.landValue` 片区诊断、分类财政政策联审、大型地标、滨水与天际线项目 | 10 根据 `aesthetic_redlines` 复核风貌并组织 T0 审批；06 核分类政策的影响范围与净财政影响，以及项目建造费、维护费与现金流。地价栅格用于方案比较。大型项目保留基准档和 2D 视觉复核。 | [工具: source_contract.py][10 分册] |
| 11 产业/资源/供应链 | 产业扩区、进口依赖、资源枯竭 <25%/<10%、工业资源分类和住宅教育等级税率复核、产业税基与转型预算 | 11 主责资源/生产链/供应链/布局；06 主责税率、负税补贴、预算与 OPEX；枯竭预警触发财政转型与税基多元化；工业资源税率作用于该资源类别的符合企业；复核分类净收支与就业 | [工具: audit_city_systems.py][11 分册] |
| 12 旅游/休闲 | 旅游/酒店/景点扩张、Park Adventures 门票/公园经营、旅游地价/租金外溢、旅游补贴/票价、大型旅游项目 | 12 主责旅游/酒店/景点/营收与承载；06 核预算/OPEX/补贴/服务费与冷却，不长期补贴空置设施；旅游升温伴随地价、租金或无家可归恶化时，与 05 联动控地价、增住宅供给（项目口径；克罗地亚市镇研究只涉及购房购地，没有检验租金和无家可归）；Park Adventures 门票/员工/维护细节归 12 | [论文概念: Barbić 2024 Economies][规划纪律][工具: forecast_trends.py][12 分册] |
| 14 航空/水运 | 机场/港口/轮渡 CAPEX/OPEX、外部服务进口、进出口与旅游/货运对税基影响 | 14 主责选址/岸线/航道/噪声/集疏运；06 核大型项目建造/维护费、现金跑道与 OPEX 余量，T0 未批不出方案；`Import City Services` 等外部服务费用按人口规模计，不写精确外部运价/服务贸易价 | [机制: cities2-kb v1.1.5][人工接管][14 分册] |

## 8. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

| 严禁 | 连锁后果 | 正确替代 |
|---|---|---|
| 未锁定 `finite`/`unlimited` 就做财政或分区放行 | finite 误用骨架先行导致 OPEX >100% 与破产；unlimited 误用冻结错失骨架窗口 | 先锁定模式画像；未知标 `UNOBSERVABLE_MANUAL_CHECK` 并请人类查选项/难度面板后再分流。 [工具: detect_game_mode.py][人工接管] |
| 现金 <100,000 或跑道 <8 周仍上地铁/地标/大学大医院 | 维护费/收入 >35%–50%、跑道 <4 周触发破产倒计时 | 冻结高 OPEX 大项目，只做 T1 水/电/垃圾/医疗扩容与低成本分期；T1 例外须写明。 [工具: city_growth_check.py] |
| `OPEX/收入 >85%` 仍买新地图格或飞地跳建 | 地图格维护费与贷款月利息吞噬预算、未开发购地空转 | 只买与已建区相邻且 1–2 期内可开发地块并附时序；`OPEX/收入 >85%` 禁止购新地；先核 `upkeepCostMultiplier` 与许可。 [机制: cities2-kb Map tiles][规划纪律] |
| 借款填补月结余亏空，或借钱建地标、景观和主题公园 | 月利息长期占用预算，本金没有归还来源 | 按 §3.3 写明用途、利息来源和还本时点；先压低效支出，地标和景观用盈余建。 [标准参考: 预算法（2018）第三十五条][规划纪律] |
| 把缺失维护费/企业利润/进口占比/税率快照当 0 或绿灯 | 误判预算健康与本地闭环、拒绝必要补贴或掩盖高价进口/过期税率 | 标 `UNOBSERVABLE_MANUAL_CHECK` + 面板提示（预算/服务预算、经济/企业、生产/进口、税率面板）；代理只作预警；带 `stalenessWarning` 先人工复核。 [工具: source_contract.py][人工接管] |
| 把企业规模、租金或单店经营状况当成税率筛选项 | 误把全类税率调整估成少数企业受益，漏算净财政影响 | 企业风险单列。拟调税须核游戏面板可用类别、整类影响、预计净收支和回检指标，再进入审批。 |
| 把 LVT/ELVT 当成游戏可直接设定的税种或对全部住房/改良普加税 | 抑制改良与供给、误解机制；忽略绿色绅士化与地价上涨挤出原住民 | 只作概念：税土地非改良、抑投机促内填；与增加住房/商业用地供给、小地块/紧凑分区、05 可负担住房供给与地价监测、08 福利兜底联动；政策后复测地价/租金/无家可归。 [论文概念: Walker 2024 Land 模拟模型][规划纪律][05/08 分册] |
| 把“修路”孤立评价，或公路扩容后顺势给公交减车/提价保盈亏 | D-T 式双输：小汽车更堵、公交客流与服务双降、财政支出效益恶化 | 01/02/06 把道路扩容与公交服务/票价/补贴/预算同包评估；保留/加密公交、必要时补贴兜底；低票价+高频+路权组合；扩容后复测，恶化回滚或补运力。 [论文概念: Zhang 2014; Wang 2017] |
| 为凑盈余拉满服务费或削减水/电/医疗/消防/垃圾最低预算 | 居民福祉/健康下降、公司效率下降、T1 风险上升，长期税基受损 | 先精简/合并低效重复设施与空置高 OPEX 资产，按服务预算绩效与 `sliderRange`/`allowedRange` 适度调整；T1 生命线预算不击穿。 [机制: cities2-kb services][工具: source_contract.py] |
| 冷却期内因短期波动反复调税/改票价/撤线或加税减税震荡 | 政策震荡、预测失真、不可逆回滚、企业/居民预期受损 | 把干预写入 `timeseries.interventions`，冷却期标 `IN_COOLDOWN`/`rollback_blocked=true` 不反向微调；仅 T1 红线允许 `T1_REDLINE_OVERRIDE` 立即处置。 [工具: forecast_trends.py] |
| 用无限金钱放任高租金、失业、进口依赖与公交满载 | 微观失衡累积成绅士化、技能错配、站台爆满与税基空心化 | unlimited 仍保留微观告警：按可核实类别评估税率 + 住房/商业用地供给 + 低票价/免票且满载 >90% 先加车；不放弃服务预算绩效。 [工具: audit_city_systems.py][工具: city_growth_check.py] |
| 按少数高风险企业估算全类负税，或过度依赖单一资源税基 | 漏算补贴支出，资源波动威胁就业与税收 | 税率方案按受影响全类估算收支和就业。用运输、供给与教育措施解决已证实的约束，资源预警按 11 评估产业转型。 |
| 把单期需求高或单一总指标当政策效果证明、按 0 伪造未观测值 | 假绿灯、错误放行或错误加税，实际企业/居民行为已恶化 | 结合 `budget`、就业、企业面板、地价/租金时序与盲区清单判断；代理/估计值注明“估计/待人工核验”；不编造企业利润/租金/税率精确值。 [机制: cities2-kb][工具: source_contract.py][人工接管] |

## 9. 冷启动 0–5000 人（财政/就业）

> 0–5000 人用于冷启动期间的分阶段观察。新增高密住宅才适用单次两街坊、正人口时 10% 警戒与 15% 上限、零人口时 1200 人上限。普通低密分期先核实际 TIA 类型，再按第 05 册及水电垃圾、OPEX 约束安排。1.1.5 起自动政府补贴移除、里程碑现金奖励下调，优先低成本分期。 [工具: audit_city_systems.py][机制: cities2-kb v1.1.5]

| 阶段 | 财政动作 | 就业/税基动作 | 联动 08/05 服务分诊 |
|---|---|---|---|
| P0 0 人口白纸 | 锁模式；以现金 ≥100,000、跑道 ≥8 周为扩张前提（不足先守低成本与 T1 底线）；暂缓购买新地图格并核当前维护费设置；不建高 OPEX 大项目；服务预算保持基本覆盖 | 首块低密住宅 bootstrap 单次 ≤1 完整街坊；沿已通水电道路预留小规模本地特产原料→加工点（11），不宣称进口闭环达标；不急于贷款 | 0 人口且无需求点覆盖体检为 `BOOTSTRAP/NOT_APPLICABLE`（不得伪造 100%）；预留小学/诊所/小游园/公交站用地 |
| P1 首批入住至约 1200 人 | 首块入住后重跑预算/OPEX/维护费；维护费未知先查『预算/服务预算』面板；跑道 <8 周或现金 <红线冻结高维护费项目 | RCI 单项 ≥60 且 `cash_ok`、无 utility critical 才小批量分区（批量与停手见 05 §3.6）；小企业经营与技能错配先查风险成因，税率决策按分类核实范围与净收支；职住就近+技能匹配（05） | 需求点出现后重检覆盖，缺小学/诊所/小游园/公交站先补齐；Health 负分先治污染/给排水/医疗（08） |
| P2 约 1200–5000 人 | `OPEX/收入 ≤85%`（>70% 即观察；无正收入有支出按净亏红灯）；维护费/收入 ≤35%；现金 <红线或跑道 <8 周冻结高维护费项目、不得新增贷款；不买无时序地块 | 扩加工/商业/办公就业但办公须匹配受教育人口（08/11）；本地供应/进口依赖按 11 工具口径与精确/代理状态（代理只作预警）；失业 ≥10% 或技能错配介入；不依赖单一税基 | 新增住宅片区同步核查小学、基层医疗、公园和地面公交服务（08/05）；学校干预 6 月冷却；Health vs Well-being 分诊先治健康红线 |

- **人机手操接力（不对人类提脚本名）**：触发暂停 = 模式未知、关键字段 `UNOBSERVABLE_MANUAL_CHECK`、桥接离线、T0 人类审批（拆改/主干路立交/滨水/水坝海岸/地形平整/新片区总规）或 CS2MCP 不支持的复杂操作；人类只需自然语言说明目标或报读面板数值/截图，不需输入脚本名或技术参数；人类财政/就业侧核对面板：①选项/难度确认 `finite/unlimited`；②预算/服务预算维护费分项；③税率/服务费面板当前值与可调范围；④贷款面板；⑤企业与生产/进口统计。回传格式：“面板名 + 读数/截图 + 游戏内日期 + 是否改动存档”，主控按 `save_id/run_id/synthetic/revision` 绑定，旧 revision 读数不复用；人工补数后只清对应 UNOBSERVABLE 并重跑体检，若仍有未清盲区或 T0 未批保持 `build_allowed=false`；每次只推进一个可逆小步并复测现金/OPEX/失业/覆盖 KPI。 [工具: run_audit.py][人工接管]

## 10. 来源与复核记录

阅读程度按 `docs/standards/READING_LEDGER.json`：全读指有关章节读完，选读指只读了支撑本册的章节。

- **法规与指南**：预算法（2018）、国务院令第712号《政府投资条例》、国办发〔2024〕52号、国家发展改革委与住房城乡建设部令第46号（2021）全读；World Bank 88878（2014）《Municipal Finances》选读，本册只用第 4 至第 7 章的相关段落。本册不引用 GB 国标条文。
- **论文，全读**：Kleven 等 2020 JEP（接受稿）；曹友斌、郭峰 2025 中国工业经济。参考文献和英文摘要为扫读。
- **论文，选读**：Giroud & Rauh 2019 JPE（2017 年 12 月工作稿）；Lu & Tao 2008 MPRA 工作稿第 6597 号；Barbić 2024 Economies；Walker 2024 Land；Zhang 2014 TR-A 与 Wang 2017 TR-A（均为作者接受稿）。后五篇读的主要是结论部分，只用来说明方向，不支撑数值规则。
- **机制与工具**：本机百科 `loans`、`taxation`、`maptiles`、`milestones` 等条目；`scripts/source_contract.py`、`detect_game_mode.py`、`city_growth_check.py`、`audit_city_systems.py`、`forecast_trends.py`、`run_audit.py`、`validate_snapshot_schema.py`、`work_order_lock.py`、`render_dashboard.py`。阈值、阻断码与字段名以当前脚本为准，不一致时回写本册并重跑回归。
- **转换登记**：`docs/standards/CS2_CONVERSION_MAP.md`；机制清单见 `docs/research/cs2-simulation-inventory.md` 和 `docs/capability-truth-matrix.md`。模型系数、弹性和回归数值不作游戏参数。
- **复核状态**：2026-12-20 的版本通过独立五维复核并封板；其后的财政口径和来源修订须按 `AGENTS.md` §7 重新验收。
